"""DE24e1: executable registry tools and execute-time tool resolution.

Pi durable 1.5.0 ``tool.ts`` (pin ``f9a26365``: ``resolveTool``,
``readCall``) and ``harness-callers``: with an agent source the tool task
resolves a model-issued call among the phase agent's offered tools and a
nested call among the tools other tools may call (``callable``); a tool that
does not resolve settles ``tool_unavailable``. A registry tool may carry its
own registration (``executable_tool``, the adapter for any native
``ToolPort``), so it runs without a construction-time registration, and
``execute`` recovery resolves it again. Hooks of a nested call see its
``parent``.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import admit, definition, seed
from test_tool_boundaries import isolated
from tool_support import CountedWire, Keyed, counts, database

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import AgentChange, ListEdit, configure
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.hooks import ToolHookParent
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}


def record(root, line):
    with open(root / "probe.txt", "a") as out:
        out.write(line + "\n")


def lines(root):
    path = root / "probe.txt"
    return path.read_text().splitlines() if path.exists() else []


def one_line(text):
    """A result's text on one probe line."""
    return text.replace("\n", "\\n")


def unavailable(name):
    """A ``tool_unavailable`` Harness result on one probe line (DE24e2d)."""
    return one_line(
        f"<harness>\n[error (tool_unavailable)] Tool {name} is not available\n"
        "</harness>"
    )


class Probe:
    """Calls each of ``names`` as a nested call and records what it got."""

    def __init__(self, root, names):
        self.root, self.names = root, names
        self.definition = ToolDefinition("probe", "probe", SCHEMA)

    def invoke(self, request, context):
        nested = context.nested_tools
        record(self.root, "tools " + ",".join(t.name for t in nested.tools()))
        for name in self.names:
            result = nested.execute(name, {"x": 2})
            record(self.root, f"{name}:{result.is_error}:{one_line(result.content)}")
        return ToolExecutionResult(
            request.tool_request_id,
            "probed",
            provider_correlation_id=request.provider_correlation_id,
        )


def ext(port, *, replay="safe", revision="1", callers=None):
    """A registry tool that runs ``port`` itself (no construction-time
    registration)."""
    name = port.definition.name
    return executable_tool(
        ToolRegistration(port, "fixture." + name, revision, replay),
        callers=callers,
    )


def setup(root, tools, *, calls=("probe",), hooks=None, construction=None):
    database(root)
    registry = Registry()
    registry.install(Extension("coding", tools=tuple(tools)))
    if hooks is not None:
        registry.install(Extension("audit", hooks=(Hook("pi.tool", dict(hooks)),)))
    source = AgentSource(registry)
    tool = define_tool_task(construction or {}, workspace_root=root)
    generation = definition(root, CountedWire(root, calls), agent=source)
    # The seed authorizes every tool's declaration (DE21c); the agent narrows.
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


def drain(session, definitions, source):
    scheduler = TaskScheduler(session, definitions, agent=source)
    idle = threading.Event()
    original = scheduler._reserve

    async def reserve(owner=None):
        result = await original(owner)
        if owner is None and result is None and not scheduler.wake()["active"]:
            idle.set()
        return result

    scheduler._reserve = reserve
    scheduler.open()
    scheduler.resume()
    assert idle.wait(20), (scheduler.inspect(), session.failure)
    return scheduler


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


def run(session, root, tools, *, change=None, **options):
    generation, tool, snapshot, source = setup(root, tools, **options)
    conversation, _, _ = admit(session, generation, snapshot)
    if change is not None:
        session.commit(lambda tx: configure(tx, conversation, change))
    scheduler = drain(session, [generation, tool], source)
    rows = [r.to_tree() for r in scheduler.inspect()]
    return conversation, rows


def tool_results(session, conversation):
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    return [
        decode_canonical(e.to_tree()["model"][0])
        for e in sorted(found, key=lambda e: e.id)
        if e.to_tree()["kind"] == "pi.tool-result"
    ]


def completed(rows):
    generation = next(r for r in rows if r["kind"] == "pi.generation")
    return generation["state"]["outcome"]["status"] == "completed"


def test_a_registry_tool_runs_without_a_construction_registration(session, tmp_path):
    tools = [ext(Keyed(tmp_path, "ext"))]
    conversation, rows = run(session, tmp_path, tools, calls=("ext",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error is False
    assert result.content.value == "actual fixture output"
    assert counts(tmp_path)["calls"] == 1
    assert counts(tmp_path)["prepares"] == 1


def test_callers_decide_what_the_model_and_other_tools_may_call(session, tmp_path):
    tools = [
        ext(Keyed(tmp_path, "script"), callers=("model",)),
        ext(Keyed(tmp_path, "hidden"), callers=("tools",)),
        ext(Keyed(tmp_path, "both")),
        ext(Probe(tmp_path, ("script", "hidden", "both"))),
    ]
    conversation, rows = run(session, tmp_path, tools)
    assert completed(rows)
    assert lines(tmp_path) == [
        "tools hidden,both,probe",
        "script:True:" + unavailable("script"),
        "hidden:False:actual fixture output",
        "both:False:actual fixture output",
    ]
    # Only the offered tools reach the model: script, both and probe.
    (first, *_rest) = _requests(tmp_path)
    assert [t["function"]["name"] for t in first["tools"]] == [
        "script",
        "both",
        "probe",
    ]


def _requests(root):
    import json
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(r[0]) for r in db.execute("SELECT body FROM providers")]


def test_enabled_tools_bound_nested_calls_and_model_tools_do_not(session, tmp_path):
    tools = [
        ext(Keyed(tmp_path, "read")),
        ext(Keyed(tmp_path, "bash")),
        ext(Probe(tmp_path, ("read", "bash"))),
    ]
    change = AgentChange(tools=ListEdit(remove=["bash"]), model_tools=["probe"])
    conversation, rows = run(session, tmp_path, tools, change=change)
    assert completed(rows)
    assert lines(tmp_path) == [
        "tools read,probe",
        "read:False:actual fixture output",
        "bash:True:" + unavailable("bash"),
    ]


def test_hooks_of_a_nested_call_see_its_parent(session, tmp_path):
    seen = []

    def before(call, api, context):
        seen.append(("before", call.id, call.parent))

    def after(call, result, api, context):
        seen.append(("after", call.id, call.parent))

    tools = [ext(Keyed(tmp_path, "keyed")), ext(Probe(tmp_path, ("keyed",)))]
    conversation, rows = run(
        session,
        tmp_path,
        tools,
        hooks={"beforeTool": before, "afterTool": after},
    )
    caller = next(
        r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "model"
    )
    call_id = caller["input"]["callId"]
    parent = ToolHookParent(caller["id"], call_id)
    assert seen == [
        ("before", call_id, None),
        ("before", f"{call_id}/1", parent),
        ("after", f"{call_id}/1", parent),
        ("after", call_id, None),
    ]


def test_a_declaration_only_tool_runs_its_matching_construction_registration(
    session, tmp_path
):
    same = Keyed(tmp_path, "same")
    other = Keyed(tmp_path, "other")
    tools = [
        DurableTool(same.definition),
        # The registry declares another description than the tool task runs.
        DurableTool(
            ToolDefinition("other", "something else", other.definition.input_schema)
        ),
        ext(Probe(tmp_path, ("same", "other"))),
    ]
    construction = {
        "same": ToolRegistration(same, "fixture.same", "1", "unsafe"),
        "other": ToolRegistration(other, "fixture.other", "1", "unsafe"),
    }
    conversation, rows = run(session, tmp_path, tools, construction=construction)
    assert completed(rows)
    assert lines(tmp_path) == [
        "tools same,probe",
        "same:False:actual fixture output",
        "other:True:" + unavailable("other"),
    ]


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, replay = Path(sys.argv[2]), sys.argv[3]
from generation_support import admit
from test_tool_adapters import recovery_setup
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


def recovery_setup(root, replay, *, revision="1", installed=True):
    port = Keyed(root, "ext")
    tools = [ext(port, replay=replay, revision=revision)] if installed else []
    generation, tool, snapshot, source = setup(root, tools, calls=("ext",))
    if not installed:
        # The seed still authorizes the call the stored request made.
        declared = (ToolDefinition("ext", "ext", port.definition.input_schema),)
        snapshot = snapshot_provider_request(
            replace(seed(root).request, available_tools=declared)
        )
    return generation, tool, snapshot, source


def killed_after_intent(root, replay):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(Path(__file__).parent),
            str(root),
            replay,
        ],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL


@pytest.mark.parametrize(
    ("first", "again", "options", "effects"),
    [
        ("safe", "safe", {}, 1),
        ("unsafe", "unsafe", {}, 0),
        ("safe", "safe", {"revision": "2"}, 0),
        ("safe", "safe", {"installed": False}, 0),
    ],
    ids=["safe", "unsafe", "revised", "uninstalled"],
)
def test_recovery_after_the_intent_resolves_the_registry_tool_again(
    tmp_path, monkeypatch, first, again, options, effects
):
    isolated(monkeypatch, tmp_path)
    killed_after_intent(tmp_path, first)
    assert counts(tmp_path)["calls"] == 0
    generation, tool, _, source = recovery_setup(tmp_path, again, **options)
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
    assert counts(tmp_path)["calls"] == effects
    (result,) = results
    if effects:
        assert result.is_error is False
        assert result.content.value == "actual fixture output"
    else:
        assert result.is_error is True
        assert "interrupted" in result.content.value


def test_a_ports_own_source_definition_attribute_names_nothing(session, tmp_path):
    """Only the host adapter's ``source_definition`` is a tool's own
    declaration: a port of ``alias`` that keeps a wrapped ``original`` under
    that attribute is listed, and called, as ``alias`` (DE44y review round
    2)."""
    alias = Keyed(tmp_path, "alias")
    alias.source_definition = ToolDefinition("original", "original", SCHEMA)  # type: ignore[attr-defined]
    tools = [ext(alias), ext(Probe(tmp_path, ("alias",)))]
    _conversation, rows = run(session, tmp_path, tools)
    assert completed(rows)
    assert lines(tmp_path) == [
        "tools alias,probe",
        "alias:False:actual fixture output",
    ]


def test_ctx_tools_lists_what_a_product_catalog_runs(tmp_path):
    """With a product catalog a call runs the registration captured at the
    open, never a reinstalled one; ``ctx.tools`` lists that registration's
    metadata too, also when the reinstall changed only annotations (DE44y
    review round 2)."""
    from types import SimpleNamespace

    from pipy_harness.native.durable.tool_adapters import mcp_resource_tool
    from pipy_harness.native.durable.tool_execution import _capture
    from pipy_harness.native.durable.tool_resolution import callable_infos
    from pipy_harness.native.tools.base import ToolAnnotations

    def tool(hint):
        port = Keyed(tmp_path, "lookup")
        port.definition = replace(
            port.definition, annotations=ToolAnnotations(read_only_hint=hint)
        )
        made = mcp_resource_tool(port, "direct", revision="1")
        assert made is not None and made.registration is not None
        return made

    opened, reinstalled = tool(False), tool(True)
    task = SimpleNamespace(
        registrations={"lookup": _capture("lookup", opened.registration)},
        catalog=object(),
    )
    agent = SimpleNamespace(callable=(reinstalled,))
    (listed,) = callable_infos(task, agent)  # type: ignore[arg-type]
    assert listed.annotations == ToolAnnotations(read_only_hint=False)


def test_ctx_tools_lists_the_schemas_as_captured(tmp_path):
    """The declaration ``ctx.tools`` lists is a snapshot taken with the
    registration that runs: after an equivalent reinstall, a change of the
    retired port's schema mappings does not show (DE44y review round 3)."""
    from types import SimpleNamespace

    from pipy_harness.native.durable.tool_adapters import mcp_resource_tool
    from pipy_harness.native.durable.tool_execution import _capture
    from pipy_harness.native.durable.tool_resolution import callable_infos

    def tool():
        port = Keyed(tmp_path, "lookup")
        port.definition = replace(
            port.definition,
            output_schema={"type": "object", "properties": {"x": {"type": "integer"}}},
        )
        made = mcp_resource_tool(port, "direct", revision="1")
        assert made is not None and made.registration is not None
        return port, made

    (retired, opened), (_, reinstalled) = tool(), tool()
    task = SimpleNamespace(
        registrations={"lookup": _capture("lookup", opened.registration)},
        catalog=object(),
    )
    agent = SimpleNamespace(callable=(reinstalled,))
    retired.definition.output_schema["properties"]["late"] = {"type": "string"}  # type: ignore[index]
    retired.definition.input_schema["properties"]["late"] = {"type": "string"}  # type: ignore[index]
    (listed,) = callable_infos(task, agent)  # type: ignore[arg-type]
    assert listed.output_schema == {
        "type": "object",
        "properties": {"x": {"type": "integer"}},
    }
    assert "late" not in listed.input_schema["properties"]
