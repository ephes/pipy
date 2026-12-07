"""DE24e2b: executable registry tools under a product recovery catalog.

Pi durable 1.5.0 (pin ``f9a26365``) resolves every call among the agent's
executable registrations (``harness/tool.ts`` ``resolveTool``). A product
session (SDK, headless CLI, TUI, RPC) binds its run to the tool catalog it
captured, so a registry tool that runs itself (``executable_tool``, the MCP
and extension adapters) joins that catalog when the session is created or
opened with an agent source: the stored header's catalog identity then
covers its implementation, revision and replay, public resume compares it,
and the catalog-bound tool task runs it as the catalog captured it.

Product sessions are SQLite only; Memory coverage of the same resolution is
the scheduler-level ``test_tool_adapters`` and ``test_tool_mcp_extension``.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from test_inbox_boundaries import state
from test_product_session import isolated, profile  # noqa: F401
from test_tool_adapters import Probe, lines
from test_tool_mcp_extension import effects, mcp_port
from tool_support import CountedWire, database

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.tool_adapters import mcp_tool
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.sdk import DurableProductError

STORE = "product.sqlite"


def agent_for(root, *, replay="unsafe", description=None, probe=None, extra=()):
    """An ``mcp`` extension with the ``srv_echo`` tool (and ``extra`` MCP
    tools by exposure); with ``probe`` a safe probe tool calling those."""
    database(root)
    port = mcp_port(root, "echo", description=description)
    tools = [mcp_tool(port, replay=replay)]
    for name, exposure in extra:
        tools.append(mcp_tool(mcp_port(root, name, exposure=exposure), exposure))
    if probe is not None:
        tools.append(
            executable_tool(ToolRegistration(Probe(root, probe), "fixture.probe", "1"))
        )
    registry: Registry[DurableTool] = Registry()
    registry.install(Extension("mcp", tools=tuple(t for t in tools if t is not None)))
    return AgentSource(registry)


def tool_texts(seen):
    return [texts for _, kind, texts in seen["trace"] if kind == "pi.tool-result"]


async def create(root, agent, calls, tools=None):
    return await api.create_durable_product_session(
        root / STORE,
        workspace=root,
        profile=profile(root, CountedWire(root, calls)),
        tools={} if tools is None else tools,
        agent=agent,
    )


async def reopen(root, agent, calls):
    return await api.open_durable_product_session(
        root / STORE,
        workspace=root,
        profile=profile(root, CountedWire(root, calls)),
        tools={},
        agent=agent,
    )


def test_a_registry_mcp_tool_runs_under_a_product_catalog(tmp_path):
    """The model is offered the registry tool and its call runs once; the
    stored catalog names its implementation and revision."""
    agent = agent_for(tmp_path)

    async def scenario():
        async with await create(tmp_path, agent, ("srv_echo",)) as p:
            await p.submit("input")
            result = await p.resume()
            assert result.status == "terminal"
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            row = p._header()["tools"]["tools"]["srv_echo"]
        assert row["descriptor"]["implementation"] == "mcp.srv.echo"
        assert row["descriptor"]["revision"].startswith("sha256:")
        assert row["descriptor"]["replay"] == "unsafe"
        assert tool_texts(seen) == [("echo says {'x': 1}",)]

    asyncio.run(asyncio.wait_for(scenario(), 30))
    assert effects(tmp_path) == ["effect srv/echo {'x': 1}"]


def test_nested_calls_reach_registry_tools_by_exposure_under_a_product_catalog(
    tmp_path,
):
    """Pi ``harness-callers``: the probe reaches ``direct``, ``codemode``
    and ``deferred`` MCP tools; a ``hidden`` one is no tool."""
    names = ("srv_echo", "srv_coded", "srv_later", "srv_gone")
    agent = agent_for(
        tmp_path,
        probe=names,
        extra=(("coded", "codemode"), ("later", "deferred"), ("gone", "hidden")),
    )

    async def scenario():
        async with await create(tmp_path, agent, ("probe",)) as p:
            await p.submit("input")
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            catalog = p._header()["tools"]["tools"]
        assert sorted(catalog) == ["probe", "srv_coded", "srv_echo", "srv_later"]

    asyncio.run(asyncio.wait_for(scenario(), 30))
    probed = [line for line in lines(tmp_path) if not line.startswith("effect ")]
    assert probed[0] == "tools srv_echo,srv_coded,srv_later,probe"
    assert probed[1:4] == [
        "srv_echo:False:echo says {'x': 2}",
        "srv_coded:False:coded says {'x': 2}",
        "srv_later:False:later says {'x': 2}",
    ]
    assert probed[4].startswith("srv_gone:True:")
    assert "not available" in probed[4]


def test_construction_tools_keep_their_name_over_a_registry_tool(tmp_path):
    """A construction-time registration of the same name stays the
    catalog's; the registry tool, which declares another tool, does not run."""
    from test_product_session import tools as construction

    database(tmp_path)
    given = construction(tmp_path)
    port = mcp_port(tmp_path, "echo")
    other = executable_tool(
        ToolRegistration(
            type(given["keyed"].port)(tmp_path, "keyed"), "registry.keyed", "1"
        )
    )
    registry: Registry[DurableTool] = Registry()
    registry.install(Extension("mcp", tools=(mcp_tool(port), other)))

    async def scenario():
        async with await create(
            tmp_path, AgentSource(registry), ("keyed",), tools=given
        ) as p:
            row = p._header()["tools"]["tools"]["keyed"]
            assert row["descriptor"]["implementation"] == "fixture.keyed"
            await p.submit("input")
            result = await p.resume()
        # The registry's keyed has another implementation than the catalog's,
        # so the model-issued call is held, never run with either.
        assert result.status == "held"

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_redeclared_registry_tool_changes_the_catalog_and_refuses_a_fresh_run(
    tmp_path,
):
    """Catalog identity: reopening with the server's tool redeclared is a
    changed catalog, so a new input is refused (public resume); reopening
    with the same declaration runs it."""

    async def scenario():
        async with await create(tmp_path, agent_for(tmp_path), ("srv_echo",)) as p:
            await p.submit("first")
            assert (await p.resume()).inspection.outcome == "completed"
        changed = agent_for(tmp_path, description="the server changed the tool")
        async with await reopen(tmp_path, changed, ("srv_echo",)) as p:
            await p.submit("second")
            with pytest.raises(DurableProductError) as refused:
                await p.resume()
            assert refused.value.code == "incompatible"
        async with await reopen(tmp_path, agent_for(tmp_path), ("srv_echo",)) as p:
            result = await p.resume()
            assert result.inspection.outcome == "completed"

    asyncio.run(asyncio.wait_for(scenario(), 60))
    # The fixture wire calls tools only before any tool result is in the
    # request, so the queued second run answers without a call.
    assert effects(tmp_path) == ["effect srv/echo {'x': 1}"]


CHILD = r"""
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, replay = Path(sys.argv[2]), sys.argv[3]
from test_product_registry_tools import agent_for, create
from pipy_harness.native.durable import sqlite

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

def at(connection):
    rows = [sqlite._decode(r[0]) for r in connection.execute("SELECT record FROM tasks")]
    for row in rows:
        if row["kind"] == "pi.tool" and row["state"].get("checkpoint", {}).get("phase") == "execute":
            die()

async def main():
    p = await create(root, agent_for(root, replay=replay), ("srv_echo",))
    await p.submit("input")
    sqlite._after_commit = at
    await p.resume()

asyncio.run(main())
raise AssertionError("the cut was not reached")
"""


@pytest.mark.parametrize(
    ("replay", "options", "runs"),
    [
        ("safe", {}, 1),
        ("unsafe", {}, 0),
        ("safe", {"description": "the server changed the tool"}, 0),
    ],
    ids=["safe", "unsafe", "redeclared"],
)
def test_a_product_registry_call_cut_after_its_intent_replays_only_unchanged_safe(
    tmp_path, replay, options, runs
):
    """SIGKILL right after the intent commit; a product reopen with the
    agent replays a safe registry tool whose catalog row is unchanged and
    settles ``interrupted`` otherwise (a redeclared tool narrows the catalog:
    recovery without running is the only admitted resume)."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(Path(__file__).parent),
            str(tmp_path),
            replay,
        ],
        timeout=90,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    assert effects(tmp_path) == []

    async def scenario():
        agent = agent_for(tmp_path, replay=replay, **options)
        async with await reopen(tmp_path, agent, ("srv_echo",)) as p:
            outcome = await p.resume()
            assert outcome.status == "terminal"
            return await state(p)

    seen = asyncio.run(asyncio.wait_for(scenario(), 60))
    assert len(effects(tmp_path)) == runs
    ((text,),) = tool_texts(seen)
    if runs:
        assert text == "echo says {'x': 1}"
    else:
        assert "interrupted" in text
