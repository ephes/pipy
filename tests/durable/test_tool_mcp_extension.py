"""DE24e2: MCP and extension tools as durable registry tools.

Pi durable 1.5.0 (pin ``f9a26365``) has no separate MCP or extension tool
type: an extension installs executable registrations, MCP tools behind code
mode are ``callers: ["tools"]`` and loaded tools are ``deferred``
(``harness/types.ts``, ``harness-callers``). ``tool_adapters.mcp_tool`` and
``extension_tool`` map a native MCP or extension ``ToolPort``'s exposure
onto a registry tool and give it an implementation and revision identity,
which ``execute`` recovery compares.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import admit, seed
from test_tool_adapters import (
    Probe,
    completed,
    drain,
    lines,
    one_line,
    record,
    session_fixture,  # noqa: F401 - the Memory and SQLite session fixture
    tool_results,
    unavailable,
)
from test_tool_adapters import setup as adapters_setup
from test_tool_boundaries import isolated

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_adapters import (
    declaration_revision,
    extension_tool,
    mcp_tool,
)
from pipy_harness.native.extension_types import (
    ExtensionTool,
    RegisteredTool,
    ToolResult,
)
from pipy_harness.native.mcp.tools import McpToolPort, mcp_tool_namespace
from pipy_harness.native.repl.execution_projections import (
    build_projected_extension_tool_port,
)
from pipy_harness.native.tools.base import ToolDefinition

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}


class Server:
    """A stand-in MCP connection: each call is one effect in ``probe.txt``."""

    def __init__(self, root, server="srv"):
        self.root, self.server = root, server

    def call_tool(self, name, arguments=None, options=None):
        record(self.root, f"effect {self.server}/{name} {dict(arguments or {})}")
        return {"content": [{"type": "text", "text": f"{name} says {arguments}"}]}


def mcp_port(root, tool, *, description=None, server="srv", exposure="direct"):
    listed = {"name": tool, "inputSchema": SCHEMA}
    if description is not None:
        listed["description"] = description
    caller = Server(root, server)
    return McpToolPort(
        server=server,
        tool=listed,
        name=f"{server}_{tool}",
        exposure=exposure,
        namespace=mcp_tool_namespace(server),
        timeout_ms=1000,
        get_caller=lambda: caller,
    )


def setup(root, tools, *, calls):
    """The DE24e1 setup with a seed that declares each tool as the registry
    does (MCP and extension tools check foreign schemas)."""
    generation, tool, _, source = adapters_setup(root, tools, calls=calls)
    declared = tuple(
        ToolDefinition(
            t.definition.name,
            t.definition.description,
            t.definition.input_schema,
            schema_mode=t.definition.schema_mode,
        )
        for t in tools
    )
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    return generation, tool, snapshot, source


def run(session, root, tools, *, calls):
    generation, tool, snapshot, source = setup(root, tools, calls=calls)
    admit(session, generation, snapshot)
    scheduler = drain(session, [generation, tool], source)
    rows = [r.to_tree() for r in scheduler.inspect()]
    conversation = next(
        r["conversationId"] for r in rows if r["kind"] == "pi.generation"
    )
    return conversation, rows


def effects(root):
    return [line for line in lines(root) if line.startswith("effect ")]


def nested(root):
    return [line for line in lines(root) if not line.startswith("effect ")]


def test_an_mcp_tool_runs_as_a_registry_tool(session, tmp_path):
    port = mcp_port(tmp_path, "echo")
    tool = mcp_tool(port)
    assert tool is not None
    assert tool.callers is None and tool.deferred is False
    assert tool.registration.implementation == "mcp.srv.echo"
    assert tool.registration.revision == declaration_revision(port.definition)
    assert tool.registration.replay == "unsafe"
    conversation, rows = run(session, tmp_path, [tool], calls=("srv_echo",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error is False
    assert result.content.value == "echo says {'x': 1}"
    assert effects(tmp_path) == ["effect srv/echo {'x': 1}"]
    intent = next(
        r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "model"
    )
    assert intent["state"]["outcome"]["status"] == "completed"


@pytest.mark.parametrize("nested", [False, True])
def test_a_result_the_store_cannot_hold_loses_only_its_structured_content(
    session, tmp_path, monkeypatch, nested
):
    """Message and account IDs are often beyond 2^53. The call succeeded: a
    failure (``invalid_result``) would make the model send it again."""
    content = [{"type": "text", "text": "sent 1234567890123456789"}]

    def answer(self, name, arguments=None, options=None):
        record(self.root, "effect")
        value = {"id": 1234567890123456789}
        return {"content": content, "structuredContent": value}

    monkeypatch.setattr(Server, "call_tool", answer)
    tool = mcp_tool(mcp_port(tmp_path, "echo"))
    tools, calls = [tool], ("srv_echo",)
    if nested:

        def script(ctx, arguments):
            found = ctx.execute_tool("srv_echo", {"x": 2}).result
            return ToolResult(json.dumps(found.structured_content))

        caller = extension_tool(*extension(tmp_path, "caller", "direct", script))
        tools, calls = [tool, caller], ("caller",)
    conversation, rows = run(session, tmp_path, tools, calls=calls)
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error is False
    if nested:
        # A script still gets the content blocks.
        assert json.loads(result.content.value) == {"content": content}
    else:
        assert result.content.value == content[0]["text"]


def test_mcp_exposures_decide_who_may_call_the_tool(session, tmp_path):
    exposures = ("direct", "codemode", "deferred", "hidden")
    ports = {e: mcp_port(tmp_path, e, exposure=e) for e in exposures}
    mapped = {e: mcp_tool(ports[e], e) for e in exposures}
    # A hidden MCP tool cannot be called: no registry tool.
    assert mapped["hidden"] is None
    assert mapped["codemode"].callers == ("tools",)
    assert mapped["deferred"].deferred is True
    # Without the MCP exposure the one the port was published with
    # (DE38c1): codemode stays reachable only from scripts.
    assert mcp_tool(ports["codemode"]).deferred is False
    assert mcp_tool(ports["codemode"]).callers == ("tools",)
    assert mcp_tool(ports["hidden"]) is None
    tools = [t for t in mapped.values() if t is not None]
    names = [f"srv_{e}" for e in exposures]
    tools.append(mcp_tool(McpProbe(tmp_path, names), "direct"))
    conversation, rows = run(session, tmp_path, tools, calls=("srv_probe",))
    assert completed(rows)
    assert nested(tmp_path) == [
        "tools srv_direct,srv_codemode,srv_deferred,srv_probe",
        "srv_direct:False:direct says {'x': 2}",
        "srv_codemode:False:codemode says {'x': 2}",
        "srv_deferred:False:deferred says {'x': 2}",
        "srv_hidden:True:" + unavailable("srv_hidden"),
    ]
    first = _first_request(tmp_path)
    # The model is offered the direct tool and the probe; the codemode tool
    # only to tools, the deferred one not until it is loaded.
    assert [t["function"]["name"] for t in first["tools"]] == [
        "srv_direct",
        "srv_probe",
    ]


class McpProbe(Probe):
    """A probe that looks like an MCP port (server ``srv``)."""

    server = "srv"
    tool = "probe"

    def __init__(self, root, names):
        super().__init__(root, names)
        self.definition = ToolDefinition("srv_probe", "probe", SCHEMA)


def _first_request(root):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return json.loads(db.execute("SELECT body FROM providers").fetchone()[0])


def extension(root, name, exposure, handler=None):
    def say(ctx, arguments):
        record(root, f"effect ext/{name} {arguments}")
        return ToolResult(f"{name} done")

    registered = RegisteredTool(
        ExtensionTool(name, f"{name} tool", SCHEMA, handler or say, exposure=exposure),
        "fixture-ext",
    )
    port = build_projected_extension_tool_port(
        registered,
        has_ui=False,
        notify_sink=lambda level, text: None,
        set_active_tools=lambda generation, names: False,
        get_all_tools=lambda: [],
        flags={},
        project_trusted=False,
    )
    return registered, port


def test_extension_tools_map_their_exposure(session, tmp_path):
    exposures = ("direct", "model-only", "codemode", "deferred", "hidden")
    built = {e: extension(tmp_path, e.replace("-", "_"), e) for e in exposures}
    mapped = {e: extension_tool(*built[e]) for e in exposures}
    assert mapped["hidden"] is None
    assert mapped["model-only"].callers == ("model",)
    assert mapped["codemode"].callers == ("tools",)
    assert mapped["deferred"].deferred is True
    direct = mapped["direct"].registration
    assert direct.implementation == "extension.fixture-ext.direct"
    assert direct.revision == declaration_revision(built["direct"][1].definition)

    def probe(ctx, arguments):
        record(tmp_path, "tools " + ",".join(t.name for t in ctx.tools))
        for name in ("direct", "model_only", "codemode", "deferred", "hidden"):
            result = ctx.execute_tool(name, {"x": 2}).result
            record(tmp_path, f"{name}:{result.is_error}:{one_line(result.content)}")
        return ToolResult("probed")

    probe_tool = extension_tool(*extension(tmp_path, "probe", "direct", probe))
    tools = [t for t in mapped.values() if t is not None] + [probe_tool]
    conversation, rows = run(session, tmp_path, tools, calls=("model_only", "probe"))
    assert completed(rows)
    assert nested(tmp_path) == [
        "tools direct,codemode,deferred,probe",
        "direct:False:direct done",
        "model_only:True:" + unavailable("model_only"),
        "codemode:False:codemode done",
        "deferred:False:deferred done",
        "hidden:True:" + unavailable("hidden"),
    ]
    assert effects(tmp_path) == [
        "effect ext/model_only {'x': 1}",
        "effect ext/direct {'x': 2}",
        "effect ext/codemode {'x': 2}",
        "effect ext/deferred {'x': 2}",
    ]
    first = _first_request(tmp_path)
    assert [t["function"]["name"] for t in first["tools"]] == [
        "direct",
        "model_only",
        "probe",
    ]
    results = tool_results(session, conversation)
    assert [r.content.value for r in results] == ["model_only done", "probed"]


def test_an_extension_port_must_declare_its_registered_tool(tmp_path):
    registered, _ = extension(tmp_path, "one", "direct")
    _, other = extension(tmp_path, "two", "direct")
    with pytest.raises(ValueError, match="declares another tool"):
        extension_tool(registered, other)
    with pytest.raises(ValueError, match="replay"):
        mcp_tool(mcp_port(tmp_path, "echo"), replay="maybe")
    with pytest.raises(ValueError, match="Unknown MCP exposure"):
        mcp_tool(mcp_port(tmp_path, "echo"), "model-only")


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, replay = Path(sys.argv[2]), sys.argv[3]
from generation_support import admit
from test_tool_mcp_extension import recovery_setup
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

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

sqlite._after_commit = at
generation, tool, snapshot, source = recovery_setup(root, replay)
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
admit(session, generation, snapshot)
scheduler = TaskScheduler(session, [generation, tool], agent=source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""


def recovery_setup(root, replay, *, description=None):
    port = mcp_port(root, "echo", description=description)
    tools = [mcp_tool(port, replay=replay)]
    generation, tool, snapshot, source = setup(root, tools, calls=("srv_echo",))
    # The seed authorizes the call the stored request made.
    first = mcp_port(root, "echo").definition
    declared = (
        ToolDefinition(
            first.name, first.description, first.input_schema, schema_mode="foreign"
        ),
    )
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    return generation, tool, snapshot, source


@pytest.mark.parametrize(
    ("replay", "options", "runs"),
    [
        ("safe", {}, 1),
        ("unsafe", {}, 0),
        ("safe", {"description": "the server changed the tool"}, 0),
    ],
    ids=["safe", "unsafe", "redeclared"],
)
def test_an_mcp_call_cut_after_its_intent_replays_only_an_unchanged_safe_tool(
    tmp_path, monkeypatch, replay, options, runs
):
    isolated(monkeypatch, tmp_path)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(Path(__file__).parent),
            str(tmp_path),
            replay,
        ],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    assert effects(tmp_path) == []
    generation, tool, _, source = recovery_setup(tmp_path, replay, **options)
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        scheduler = drain(session, [generation, tool], source)
        rows = [r.to_tree() for r in scheduler.inspect()]
        conversation = next(
            r["conversationId"] for r in rows if r["kind"] == "pi.generation"
        )
        results = tool_results(session, conversation)
    finally:
        session.close(timeout=10)
    assert completed(rows)
    assert len(effects(tmp_path)) == runs
    (only,) = results
    if runs:
        assert only.is_error is False
        assert only.content.value == "echo says {'x': 1}"
    else:
        assert only.is_error is True
        assert "interrupted" in only.content.value
