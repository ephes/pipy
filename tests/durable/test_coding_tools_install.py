"""DE33g: installing Pi's coding tools (``create_coding_tools``).

Pi durable 1.5.0 (pin ``f9a26365``) ``src/tools/index.ts``: the
``coding-tools`` extension holds ``read``, ``write``, ``edit`` and ``bash``
and nothing installs it automatically; ``createPowerShellTool()`` adds
``powershell``. Here the extension is installed into an agent's registry
(DE24e1) and every tool runs on the conversation's environment (Memory and
SQLite, the SQLite transcript projected again after a reopen); a product
session created with that agent captures the tools into its catalog
(DE24e2b), so a reopen with another declaration (``read`` with an image
processor) is a changed catalog; and a call cut after its intent recovers
``interrupted`` without running, also when the registry now declares the
tool with another revision.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import generation_support
import pytest
from generation_support import admit, definition, seed
from test_inbox_boundaries import state
from test_product_session import isolated as product_isolated  # noqa: F401
from test_product_session import profile
from test_tool_adapters import completed, drain, tool_results
from test_tool_boundaries import isolated
from tool_support import CountedWire, database

from pipy_harness import durable_product_api as api
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable import sqlite as sqlite_store
from pipy_harness.native.durable.agent import AgentChange, configure
from pipy_harness.native.durable.coding_tools.bash import create_powershell_tool
from pipy_harness.native.durable.coding_tools.extension import (
    CODING_TOOLS,
    coding_tool,
    create_coding_tools,
)
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_adapters import declaration_revision
from pipy_harness.native.durable.tool_execution import define_tool_task
from pipy_harness.native.durable.tool_output_values import OutputLimits
from pipy_harness.native.tools.base import ToolDefinition
from pipy_harness.sdk import DurableProductError

SPEC = generation_support.SPEC
NAMES = ("read", "write", "edit", "bash")
ARGUMENTS = {
    "read": {"path": "a.txt"},
    "write": {"path": "new/b.txt", "content": "fresh\n"},
    "edit": {"path": "e.txt", "edits": [{"oldText": "beta", "newText": "BETA"}]},
    "bash": {"command": "printf 'hi\\n'"},
}


class Processor:
    """An image processor stand-in: only its presence matters (``read``
    then lists BMP), no image is read here."""

    def prepare(self, data, mime_type, limits):  # pragma: no cover - not called
        raise AssertionError("no image is read")


class NamedWire(CountedWire):
    """The fixture provider calling each tool of ``names`` with its own
    arguments from :data:`ARGUMENTS`."""

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        for call in response.body["choices"][0]["message"].get("tool_calls", ()):
            name = call["function"]["name"]
            call["function"]["arguments"] = json.dumps(ARGUMENTS[name])
        return response


def registry_of(*extensions: Extension[DurableTool]) -> Registry[DurableTool]:
    registry: Registry[DurableTool] = Registry()
    for extension in extensions:
        registry.install(extension)
    return registry


def declared(extension):
    return tuple(
        ToolDefinition(
            t.registration.port.definition.name,
            t.registration.port.definition.description,
            t.registration.port.definition.input_schema,
            schema_mode=t.registration.port.definition.schema_mode,
        )
        for t in extension.tools
    )


def work(root):
    folder = root / "work"
    folder.mkdir(exist_ok=True)
    (folder / "a.txt").write_text("hello\n")
    (folder / "e.txt").write_text("alpha\nbeta\n")
    return folder


def local(target):
    return LocalExecutionEnv(cwd=target.cwd or "/")


def setup(root, extension, calls):
    database(root)
    source = AgentSource(registry_of(extension))
    task = define_tool_task({}, workspace_root=root)
    generation = definition(root, NamedWire(root, calls), agent=source)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared(extension))
    )
    return generation, task, snapshot, source


def descriptors(value: Any) -> list[dict[str, Any]]:
    """Every stored tool descriptor (implementation, revision, replay)."""
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if "implementation" in value and "revision" in value:
            found.append(value)
        for each in value.values():
            found.extend(descriptors(each))
    elif isinstance(value, list):
        for each in value:
            found.extend(descriptors(each))
    return found


@pytest.fixture(name="session", params=["memory", "sqlite"])
def session_fixture(tmp_path, monkeypatch, request):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


def texts(results):
    return {
        r.tool_name: (
            r.is_error,
            r.content.value if hasattr(r.content, "value") else r.content,
        )
        for r in results
    }


# -- the extension ---------------------------------------------------------------


def test_the_extension_holds_pis_four_tools_as_unsafe_registry_tools():
    extension = create_coding_tools()
    assert extension.name == CODING_TOOLS == "coding-tools"
    assert [t.name for t in extension.tools] == list(NAMES)
    for tool in extension.tools:
        registration = tool.registration
        assert registration is not None
        definition_ = registration.port.definition
        assert registration.implementation == f"pi.coding.{tool.name}"
        assert registration.revision == declaration_revision(definition_)
        assert registration.revision.startswith("sha256:")
        assert registration.replay == "unsafe"
        assert registration.output_limits == (
            OutputLimits(retain="tail", pi=True)
            if tool.name == "bash"
            else OutputLimits(pi=True)
        )
        assert tool.callers is None and tool.deferred is False


def test_a_changed_declaration_is_another_revision():
    """``read`` with an image processor declares BMP, so its revision
    differs; the other tools keep theirs. Two builds agree."""
    plain = {t.name: t.registration.revision for t in create_coding_tools().tools}
    again = {t.name: t.registration.revision for t in create_coding_tools().tools}
    imaged = {
        t.name: t.registration.revision
        for t in create_coding_tools(Processor()).tools  # type: ignore[arg-type]
    }
    assert plain == again
    assert imaged["read"] != plain["read"]
    assert {k: v for k, v in imaged.items() if k != "read"} == {
        k: v for k, v in plain.items() if k != "read"
    }


def test_powershell_is_installed_beside_the_extension():
    """Pi ``createPowerShellTool()``: not in the extension, a registry tool
    of its own with the shell's tail limits."""
    tool = coding_tool(create_powershell_tool())
    registration = tool.registration
    assert tool.name == "powershell"
    assert registration.implementation == "pi.coding.powershell"
    assert registration.revision == declaration_revision(registration.port.definition)
    assert registration.replay == "unsafe"
    assert registration.output_limits == OutputLimits(retain="tail", pi=True)
    registry = registry_of(
        create_coding_tools(), Extension("powershell", tools=(tool,))
    )
    assert [t.name for _, t in registry.snapshot().tools()] == [*NAMES, "powershell"]


# -- installed into an agent's registry ------------------------------------------------


def test_every_tool_runs_from_the_agent_registry(session, tmp_path):
    """The model is offered the four tools and calls each once; each runs
    on the conversation's environment."""
    folder = work(tmp_path)
    extension = create_coding_tools()
    Conversations(session, env=local)
    generation, task, snapshot, source = setup(tmp_path, extension, NAMES)
    conversation, _, _ = admit(session, generation, snapshot)
    session.commit(lambda tx: configure(tx, conversation, AgentChange(cwd=str(folder))))
    scheduler = drain(session, [generation, task], source)
    rows = [r.to_tree() for r in scheduler.inspect()]
    assert completed(rows)
    seen = texts(tool_results(session, conversation))
    assert seen["read"] == (False, "hello\n")
    assert seen["write"] == (False, "Successfully wrote to new/b.txt")
    assert seen["edit"] == (False, "Successfully replaced 1 block(s) in e.txt.")
    assert seen["bash"] == (False, "hi\n")
    assert (folder / "new/b.txt").read_text() == "fresh\n"
    assert (folder / "e.txt").read_text() == "alpha\nBETA\n"


def test_a_sqlite_reopen_projects_the_same_results(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    folder = work(tmp_path)
    extension = create_coding_tools()
    path = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        Conversations(session, env=local)
        generation, task, snapshot, source = setup(tmp_path, extension, NAMES)
        conversation, _, _ = admit(session, generation, snapshot)
        session.commit(
            lambda tx: configure(tx, conversation, AgentChange(cwd=str(folder)))
        )
        drain(session, [generation, task], source)
        before = tool_results(session, conversation)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        after = tool_results(reopened, conversation)
    finally:
        reopened.close(timeout=10)
    assert after == before and len(after) == 4


# -- installed through a product catalog --------------------------------------------------

STORE = "product.sqlite"


def product_agent(images=None):
    return AgentSource(registry_of(create_coding_tools(images)))


async def product(root, agent, calls, *, create):
    opener = (
        api.create_durable_product_session
        if create
        else api.open_durable_product_session
    )
    return await opener(
        root / STORE,
        workspace=root,
        profile=profile(root, NamedWire(root, calls)),
        tools={},
        agent=agent,
    )


def tool_texts(seen):
    return [texts for _, kind, texts in seen["trace"] if kind == "pi.tool-result"]


def test_a_product_catalog_captures_the_coding_tools(tmp_path):
    """A product session created with the agent captures the four tools
    into its catalog with their implementations, revisions and replay; the
    model's ``read`` call runs as the catalog captured it. A product session
    builds no environment (decision 44), so the tool answers as Pi's does
    without one."""
    database(tmp_path)
    revisions = {t.name: t.registration.revision for t in create_coding_tools().tools}

    async def scenario():
        async with await product(
            tmp_path, product_agent(), ("read",), create=True
        ) as p:
            catalog = p._header()["tools"]["tools"]
            await p.submit("input")
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            return catalog, await state(p)

    catalog, seen = asyncio.run(asyncio.wait_for(scenario(), 30))
    assert sorted(catalog) == sorted(NAMES)
    for name in NAMES:
        descriptor = catalog[name]["descriptor"]
        assert descriptor["implementation"] == f"pi.coding.{name}"
        assert descriptor["revision"] == revisions[name]
        assert descriptor["replay"] == "unsafe"
    ((text,),) = tool_texts(seen)
    assert "No execution environment is configured" in text


def test_a_changed_revision_changes_the_product_catalog(tmp_path):
    """Reopening with ``read`` declared with an image processor (another
    revision) refuses a fresh run (``incompatible``); the same declaration
    runs it."""
    database(tmp_path)

    async def scenario():
        async with await product(
            tmp_path, product_agent(), ("read",), create=True
        ) as p:
            await p.submit("first")
            assert (await p.resume()).inspection.outcome == "completed"
        async with await product(
            tmp_path, product_agent(Processor()), ("read",), create=False
        ) as p:
            await p.submit("second")
            with pytest.raises(DurableProductError) as refused:
                await p.resume()
            assert refused.value.code == "incompatible"
        async with await product(
            tmp_path, product_agent(), ("read",), create=False
        ) as p:
            assert (await p.resume()).inspection.outcome == "completed"

    asyncio.run(asyncio.wait_for(scenario(), 60))


# -- recovery after the intent ------------------------------------------------------------

CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from generation_support import admit
from test_coding_tools_install import local, setup, work
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable import sqlite as sqlite_store
from pipy_harness.native.durable.agent import AgentChange, configure
from pipy_harness.native.durable.coding_tools.extension import create_coding_tools
from pipy_harness.native.durable.conversations import Conversations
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

folder = work(root)
generation, tool, snapshot, source = setup(root, create_coding_tools(), ("write",))
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
Conversations(session, env=local)
conversation, _, _ = admit(session, generation, snapshot)
session.commit(lambda tx: configure(tx, conversation, AgentChange(cwd=str(folder))))
sqlite._after_commit = at
scheduler = TaskScheduler(session, [generation, tool], agent=source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""


class RevisedWrite:
    """``write`` whose declaration says more: another revision."""

    def __init__(self):
        from pipy_harness.native.durable.coding_tools.file_tools import (
            create_write_tool,
        )

        self.port = create_write_tool()
        self.definition = replace(
            self.port.definition, description=self.port.definition.description + " v2"
        )

    def invoke(self, request, context):  # pragma: no cover - must not run
        raise AssertionError("an interrupted call never runs")


@pytest.mark.parametrize("revised", [False, True], ids=["same", "revised"])
def test_a_call_cut_after_its_intent_settles_interrupted(
    tmp_path, monkeypatch, revised
):
    """SIGKILL right after the ``write`` intent commit (SQLite, a child
    process): reopened with the same extension, or with ``write`` declared
    anew (another revision), the ``unsafe`` call settles ``interrupted``
    without writing, and the stored intent keeps the revision it ran under."""
    isolated(monkeypatch, tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path)],
        timeout=90,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    folder = tmp_path / "work"
    assert not (folder / "new").exists()
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        intents = descriptors(
            [sqlite_store._decode(r[0]) for r in db.execute("SELECT record FROM tasks")]
        )
    extension = create_coding_tools()
    original = {t.name: t.registration.revision for t in extension.tools}
    if revised:
        tools = tuple(
            coding_tool(RevisedWrite()) if t.name == "write" else t  # type: ignore[arg-type]
            for t in extension.tools
        )
        extension = Extension(CODING_TOOLS, tools=tools)
        assert extension.tools[1].registration.revision != original["write"]
    generation, task, _, source = setup(tmp_path, extension, ("write",))
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        Conversations(session, env=local)
        scheduler = drain(session, [generation, task], source)
        rows = [r.to_tree() for r in scheduler.inspect()]
        conversation = next(
            r["conversationId"] for r in rows if r["kind"] == "pi.generation"
        )
        results = tool_results(session, conversation)
    finally:
        session.close(timeout=10)
    assert completed(rows)
    (only,) = results
    assert only.is_error is True
    assert "interrupted" in only.content.value
    assert not (folder / "new").exists()
    # The intent names the implementation, the declaration revision it ran
    # under and ``unsafe`` replay.
    assert {(d["implementation"], d["revision"], d["replay"]) for d in intents} == {
        ("pi.coding.write", original["write"], "unsafe")
    }
