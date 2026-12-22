"""DE22b: ``beforeTool`` and ``afterTool`` in the durable tool task.

Real generations and tool tasks over Memory and SQLite with an agent source
(Pi 1.5.0 ``tool.ts``, ``harness-tool-hooks``, bridge U45): the hooks of the
selected extensions compose in order, ``afterTool`` runs before the commit
that stores the result on every result the tool task writes, and a crash in
a hook before that commit replays the hook with the first writer's memo.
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

import pytest
from generation_support import admit, agent_of, definition, seed
from report_routes import (
    listen,
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_tool_boundaries import isolated, run_idle
from test_tool_sqlite import cut_store
from tool_support import CountedWire, Keyed, counts, database

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.durable import round_lane
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.tools.base import ToolDefinition


def hooked(
    root,
    *extensions,
    replay="safe",
    reports=None,
    wire=None,
    schema=None,
    options=None,
    output=None,
    barrier=None,
    cut="",
    limits=None,
):
    """Generation and tool task sharing one agent source whose registry
    offers ``keyed`` and installs ``extensions`` after it."""

    database(root)
    port = Keyed(root, "keyed", barrier, cut, schema=schema, output=output)
    declared = ToolDefinition(
        port.definition.name, port.definition.description, port.definition.input_schema
    )
    registry = Registry()
    registry.install(Extension("coding", tools=(DurableTool(declared),)))
    for extension in extensions:
        registry.install(extension)
    if reports is not None:
        listen(
            lambda error, extension: reports.append((str(error), extension)),
            ("extension_error",),
        )
    source = AgentSource(registry)
    tool = define_tool_task(
        {
            "keyed": ToolRegistration(
                port, "fixture.keyed", "1", replay, output_limits=limits
            )
        },
        workspace_root=root,
    )
    wire = wire if wire is not None else CountedWire(root, ("keyed",))
    generation = definition(
        root, wire, agent=source, **({} if options is None else {"options": options})
    )
    snapshot = snapshot_provider_request(
        replace(seed(root).request, system_prompt="", available_tools=(declared,))
    )
    return generation, tool, snapshot


def harness(code, message):
    """A Harness result as the model reads it (DE24e2d)."""
    return f"<harness>\n[error ({code})] {message}\n</harness>"


def tool_hooks(name="audit", **handlers):
    return Extension(name, hooks=(Hook("pi.tool", handlers),))


@pytest.fixture(name="session", params=["memory", "sqlite"])
def session_fixture(tmp_path, monkeypatch, request):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create"),
        on_report=route,
    )
    yield session
    session.close(timeout=10)


def run(
    session, root, *extensions, replay="safe", reports=None, schema=None, output=None
):
    generation, tool, snapshot = hooked(
        root, *extensions, replay=replay, reports=reports, schema=schema, output=output
    )
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool])
    rows = {r.id: r.to_tree() for r in scheduler.inspect()}
    return conversation, rows[task], rows


def results(session, conversation):
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    return [
        e.to_tree()
        for e in sorted(found, key=lambda e: e.id)
        if e.to_tree()["kind"] == "pi.tool-result"
    ]


def model(entry):
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    return decode_canonical(entry["model"][0])


def provider_bodies(root):
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT body FROM providers")]


def sent_results(root):
    """The tool messages of the last provider request."""
    return [m for m in provider_bodies(root)[-1]["messages"] if m["role"] == "tool"]


def test_after_tool_composes_on_an_executed_result(session, tmp_path):
    reports, seen = [], []

    def first(call, result, api, context):
        seen.append((call.name, call.arguments, call.code, result.content.value))
        return ProductContent("first:" + result.content.value)

    def broken(call, result, api, context):
        raise ValueError("audit refused")

    async def last(call, result, api, context):
        return AgentToolResultTransform(
            ProductContent(result.content.value + ":last"),
            details={"task": api.task_id},
        )

    conversation, record, rows = run(
        session,
        tmp_path,
        tool_hooks("a", afterTool=first),
        tool_hooks("b", afterTool=broken),
        tool_hooks("c", afterTool=last),
        reports=reports,
    )
    assert record["state"]["outcome"]["status"] == "completed"
    (entry,) = results(session, conversation)
    message = model(entry)
    assert message.content.value == "first:actual fixture output:last"
    assert message.details == {"task": entry["byTaskId"]}
    assert seen == [
        ("keyed", {"x": 1, "prepared": True}, None, "actual fixture output")
    ]
    assert reports == [("audit refused", "b")]
    # The next request sends the stored, transformed result.
    assert sent_results(tmp_path)[0]["content"] == "first:actual fixture output:last"
    assert counts(tmp_path)["calls"] == 1


@pytest.mark.parametrize("how", ["block", "throw"])
def test_before_tool_blocks_with_the_first_block(session, tmp_path, how):
    seen, after = [], []

    def blocks(call, api, context):
        seen.append(("a", call.arguments))
        if how == "throw":
            raise RuntimeError("policy failed")
        return {"block": "not allowed"}

    def later(call, api, context):
        seen.append(("b", call.arguments))
        return {"block": "later"}

    def observe(call, result, api, context):
        after.append(
            (call.code, call.message, call.arguments, result.is_error, result.details)
        )

    reports = []
    conversation, record, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=blocks),
        tool_hooks("b", beforeTool=later, afterTool=observe),
        reports=reports,
    )
    reason = "policy failed" if how == "throw" else "not allowed"
    # A throwing beforeTool blocks; it is not reported (Pi).
    assert reports == []
    assert record["state"]["outcome"]["status"] == "completed"
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness(
        "blocked", f"Tool call blocked: {reason}"
    )
    assert model(entry).is_error is True
    assert seen == [("a", {"x": 1, "prepared": True})]
    assert after == [
        (
            "blocked",
            f"Tool call blocked: {reason}",
            {"x": 1, "prepared": True},
            True,
            NO_TOOL_DETAILS,
        )
    ]
    assert counts(tmp_path)["calls"] == 0


def test_before_tool_replaces_arguments_in_order(session, tmp_path):
    seen = []

    def widen(call, api, context):
        return {"arguments": {**call.arguments, "x": 2}}

    def check(call, api, context):
        seen.append(call.arguments)
        return None

    run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=widen),
        tool_hooks("b", beforeTool=check),
    )
    assert seen == [{"x": 2, "prepared": True}]
    with closing(sqlite3.connect(tmp_path / "effects.sqlite")) as db:
        args = [json.loads(r[0]) for r in db.execute("SELECT args FROM calls")]
    assert args == [{"x": 2, "prepared": True}]


@pytest.mark.parametrize(
    "bad",
    [
        {"x": "two"},
        "not a dict",
        {"other": 1},
        {},
        {"block": None},
        {"arguments": None},
        {"block": "x", "arguments": {}},
    ],
)
def test_invalid_replaced_arguments_settle_invalid_arguments(session, tmp_path, bad):
    after = []

    def replace_args(call, api, context):
        if bad in ("not a dict", {"x": "two"}):
            return {"arguments": bad}
        return bad  # a malformed decision is a throw: it blocks

    def observe(call, result, api, context):
        after.append((call.code, result.is_error))
        return ProductContent("seen:" + result.content.value)

    conversation, record, _ = run(
        session,
        tmp_path,
        tool_hooks("a", beforeTool=replace_args, afterTool=observe),
    )
    (entry,) = results(session, conversation)
    assert counts(tmp_path)["calls"] == 0
    assert model(entry).is_error is True
    assert model(entry).content.value.startswith("seen:")
    if bad == {"x": "two"}:
        assert after == [("invalid_arguments", True)]
    else:
        assert after == [("blocked", True)]
        assert "Tool call blocked:" in model(entry).content.value


def test_interrupted_result_passes_after_tool(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    cut_store(tmp_path, "effect", "unsafe")
    reports, seen = [], []

    def clears_error(call, result, api, context):
        seen.append(("a", call.code, call.arguments))
        # An interrupted ending keeps an error result: refused and reported.
        return AgentToolResultTransform(ProductContent("fine"), is_error=False)

    def annotate(call, result, api, context):
        seen.append(("b", call.code, result.is_error))
        return ProductContent("audited: " + result.content.value)

    # The cut round also holds a call of ``later``. Declared without a
    # registration, it stays held as before; a registry that does not list
    # it would settle it ``tool_unavailable`` through the hooks (DE24e1).
    later = Keyed(tmp_path, "later").definition
    generation, tool, _ = hooked(
        tmp_path,
        tool_hooks("a", afterTool=clears_error),
        tool_hooks("b", afterTool=annotate),
        Extension("later", tools=(DurableTool(later),)),
        replay="unsafe",
        reports=reports,
    )
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open"),
        on_report=route,
    )
    try:
        before = counts(tmp_path)
        scheduler = run_idle(session, [generation, tool])
        conversation = next(
            r.to_tree()["conversationId"]
            for r in scheduler.inspect()
            if r.to_tree()["kind"] == "pi.generation"
        )
        entries = results(session, conversation)
    finally:
        session.close(timeout=10)
    assert counts(tmp_path)["calls"] == before["calls"]
    assert seen == [
        ("a", "interrupted", {"x": 1, "prepared": True}),
        ("b", "interrupted", True),
    ]
    assert len(reports) == 1 and reports[0][1] == "a"
    interrupted = next(e for e in entries if e["byTaskId"] is not None)
    message = model(interrupted)
    assert message.is_error is True
    assert message.content.value.startswith("audited: ")
    output = interrupted["data"]["nativeToolReceipt"]["nativeToolOutput"]
    assert output["ending"] == "interrupted"


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from generation_support import admit, agent_of
from test_tool_hooks import hooked, tool_hooks
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

async def crash(call, result, api, context):
    winner = await api.memo("decision", "first")
    with open(root / "hook-effects.txt", "a") as effects:
        effects.write(f"child {winner}\n")
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay inside the hook until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

generation, tool, snapshot = hooked(root, tool_hooks(afterTool=crash))
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
admit(session, generation, snapshot)
scheduler = TaskScheduler(session, [generation, tool], agent=agent_of([generation]))
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the hook did not run")
"""


@pytest.mark.parametrize("replay", ["safe", "unsafe"])
def test_sigkill_in_after_tool_replays_the_hook_with_its_memo(
    tmp_path, monkeypatch, replay
):
    isolated(monkeypatch, tmp_path)
    program = CHILD.replace(
        "hooked(root, tool_hooks(afterTool=crash))",
        f'hooked(root, tool_hooks(afterTool=crash), replay="{replay}")',
    )
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).parent), str(tmp_path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    effects = tmp_path / "hook-effects.txt"
    assert effects.read_text() == "child first\n"
    # The hook ran; the commit that stores its result did not.
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        entries = [_decode(row[0]) for row in db.execute("SELECT record FROM entries")]
    assert not [e for e in entries if e["kind"] == "pi.tool-result"]
    assert counts(tmp_path)["calls"] == 1

    async def replayed(call, result, api, context):
        winner = await api.memo("decision", "second")
        with open(effects, "a") as out:
            out.write(f"parent {winner} {call.code}\n")
        return ProductContent(f"{winner}: {result.content.value}")

    generation, tool, _ = hooked(
        tmp_path, tool_hooks(afterTool=replayed), replay=replay
    )
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        scheduler = run_idle(session, [generation, tool])
        conversation = next(
            r.to_tree()["conversationId"]
            for r in scheduler.inspect()
            if r.to_tree()["kind"] == "pi.generation"
        )
        (entry,) = results(session, conversation)
    finally:
        session.close(timeout=10)
    # The hook ran again with the first writer's decision; its outside
    # effect happened twice: replay, not exactly-once.
    code = "None" if replay == "safe" else "interrupted"
    assert effects.read_text() == f"child first\nparent first {code}\n"
    message = model(entry)
    assert message.content.value.startswith("first: ")
    # A replay-safe tool runs again under its stable key (one application);
    # an unsafe one ends interrupted without running again.
    expected = {"safe": (2, 1), "unsafe": (1, 1)}[replay]
    assert (counts(tmp_path)["calls"], counts(tmp_path)["applications"]) == expected


def test_an_unadapted_tool_hook_never_runs_in_recovery(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    cut_store(tmp_path, "intent-after", "safe")
    ran = []
    generation, tool, _ = hooked(
        tmp_path,
        tool_hooks(
            "x", afterTool=lambda *a: ran.append(a), afterTools=lambda *a: ran.append(a)
        ),
    )
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        before = counts(tmp_path)
        scheduler = run_idle(session, [generation, tool])
        rows = [r.to_tree() for r in scheduler.inspect()]
    finally:
        session.close(timeout=10)
    child = next(r for r in rows if r["kind"] == "pi.tool")
    assert child["state"]["outcome"]["status"] == "faulted"
    assert child["state"]["outcome"]["error"]["message"] == (
        "Hook afterTools of extension x for pi.tool is not a hook of this task"
    )
    assert ran == []
    assert counts(tmp_path)["calls"] == before["calls"]


def test_a_tool_task_without_a_source_uses_the_running_generations(session, tmp_path):
    """The tool task runs the hooks of the generation the scheduler runs."""
    generation, _, snapshot = hooked(
        tmp_path,
        tool_hooks(beforeTool=lambda *a: {"block": "by generation"}),
    )
    port = Keyed(tmp_path, "keyed")
    tool = define_tool_task(
        {"keyed": ToolRegistration(port, "fixture.keyed", "1", "safe")},
        workspace_root=tmp_path,
    )
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool])
    record = next(r.to_tree() for r in scheduler.inspect() if r.id == task)
    assert record["state"]["outcome"]["status"] == "completed", record
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness(
        "blocked", "Tool call blocked: by generation"
    )
    assert counts(tmp_path)["calls"] == 0


class BigIntegerWire(CountedWire):
    """Sends a schema-invalid call with an integer beyond 2**53."""

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        for choice in response.body["choices"]:
            for call in choice["message"].get("tool_calls", ()):
                call["function"]["arguments"] = (
                    '{"x": 9007199254740993.5, "n": 9007199254740993}'
                )
        return response


def test_after_tool_sees_raw_arguments_outside_the_durable_json_domain(
    session, tmp_path
):
    seen = []

    def observe(call, result, api, context):
        seen.append((call.code, call.arguments))
        return ProductContent("seen")

    generation, tool, snapshot = hooked(
        tmp_path,
        tool_hooks(afterTool=observe),
        wire=BigIntegerWire(tmp_path, ("keyed",)),
    )
    conversation, _, _ = admit(session, generation, snapshot)
    run_idle(session, [generation, tool])
    (entry,) = results(session, conversation)
    assert model(entry).content.value.startswith(
        "seen\n<harness>\n[error (invalid_arguments)] "
    )
    assert seen == [
        ("invalid_arguments", {"x": 9007199254740993.5, "n": 9007199254740993})
    ]


def test_hooks_get_detached_arguments_and_results(session, tmp_path):
    reports, seen = [], []

    def mutate_arguments(call, result, api, context):
        call.arguments["x"] = 99
        return None

    def mutate_then_raise(call, result, api, context):
        result.details["key"] = "changed"
        raise ValueError("after mutating")

    def observe(call, result, api, context):
        seen.append((call.arguments, result.details["key"].startswith("pipy-tool-")))
        return ProductContent("kept: " + result.content.value)

    conversation, record, _ = run(
        session,
        tmp_path,
        tool_hooks("a", afterTool=mutate_arguments),
        tool_hooks("b", afterTool=mutate_then_raise),
        tool_hooks("c", afterTool=observe),
        replay="unsafe",
        reports=reports,
    )
    assert record["state"]["outcome"]["status"] == "completed", record
    (entry,) = results(session, conversation)
    assert model(entry).content.value == "kept: actual fixture output"
    assert model(entry).details["key"].startswith("pipy-tool-")
    assert seen == [({"x": 1, "prepared": True}, True)]
    assert reports == [("after mutating", "b")]
    assert counts(tmp_path)["applications"] == 1


def test_a_long_block_reason_is_bounded_and_settles(session, tmp_path):
    after = []

    def blocks(call, api, context):
        return {"block": "r" * 70_000}

    def observe(call, result, api, context):
        after.append(call.message)

    conversation, record, _ = run(
        session, tmp_path, tool_hooks(beforeTool=blocks, afterTool=observe)
    )
    (entry,) = results(session, conversation)
    (message,) = after
    assert message.startswith("Tool call blocked: rrr") and message.endswith("…")
    assert len(message) < 17_000
    assert model(entry).content.value == harness("blocked", message)
    assert counts(tmp_path)["calls"] == 0


class Slotted:
    """A callable phase without weak references or a hash."""

    __slots__ = ()
    __hash__ = None  # type: ignore[assignment]

    async def __call__(self, record, runtime, context):
        raise AssertionError("never dispatched")


class DeepWire(CountedWire):
    """Sends a schema-invalid call whose arguments nest 750 levels deep."""

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        for choice in response.body["choices"]:
            for call in choice["message"].get("tool_calls", ()):
                call["function"]["arguments"] = '{"x": ' + "[" * 750 + "]" * 750 + "}"
        return response


def test_after_tool_sees_deeply_nested_raw_arguments(session, tmp_path):
    seen = []

    def observe(call, result, api, context):
        depth, value = 0, call.arguments["x"]
        while value:
            depth, value = depth + 1, value[0]
        seen.append((call.code, depth))
        return ProductContent("seen")

    generation, tool, snapshot = hooked(
        tmp_path, tool_hooks(afterTool=observe), wire=DeepWire(tmp_path, ("keyed",))
    )
    conversation, _, _ = admit(session, generation, snapshot)
    run_idle(session, [generation, tool])
    (entry,) = results(session, conversation)
    assert model(entry).content.value.startswith(
        "seen\n<harness>\n[error (invalid_arguments)] "
    )
    assert seen == [("invalid_arguments", 749)]


class ArgumentsWire(CountedWire):
    def __init__(self, root, arguments):
        super().__init__(root, ("keyed",))
        self.arguments = arguments

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        for choice in response.body["choices"]:
            for call in choice["message"].get("tool_calls", ()):
                call["function"]["arguments"] = self.arguments
        return response


def test_a_blocked_call_with_a_big_integer_settles_through_after_tool(
    session, tmp_path
):
    seen = []

    def blocks(call, api, context):
        seen.append(("before", call.arguments))
        return {"block": "no"}

    def observe(call, result, api, context):
        seen.append((call.code, call.arguments))

    generation, tool, snapshot = hooked(
        tmp_path,
        tool_hooks(beforeTool=blocks, afterTool=observe),
        wire=ArgumentsWire(tmp_path, '{"x": 9007199254740993}'),
    )
    conversation, _, _ = admit(session, generation, snapshot)
    run_idle(session, [generation, tool])
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness("blocked", "Tool call blocked: no")
    big = {"x": 9007199254740993, "prepared": True}
    assert seen == [("before", big), ("blocked", big)]
    assert counts(tmp_path)["calls"] == 0


@pytest.mark.parametrize("hooks", [False, True])
def test_a_big_integer_argument_settles_invalid_and_is_never_rounded(
    session, tmp_path, hooks
):
    """9007199254740993 has no exact binary64 value, so the intent cannot
    store it. Without a ``beforeTool`` hook the task faulted there and the
    round waited for ever."""
    extensions = (tool_hooks(beforeTool=lambda *args: None),) if hooks else ()
    generation, tool, snapshot = hooked(
        tmp_path,
        *extensions,
        wire=ArgumentsWire(tmp_path, '{"x": 9007199254740993}'),
    )
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool])
    (parent,) = [r.to_tree() for r in scheduler.inspect() if r.id == task]
    assert parent["state"]["outcome"]["status"] == "completed", parent
    (entry,) = results(session, conversation)
    assert model(entry).is_error is True
    assert model(entry).content.value.startswith(
        "<harness>\n[error (invalid_arguments)] Tool arguments cannot be stored"
    )
    assert counts(tmp_path)["calls"] == 0


@pytest.mark.parametrize("sent", ["9007199254740993", '"9007199254740993"'])
@pytest.mark.parametrize("type_", ["string", "integer"])
def test_a_big_integer_is_not_rounded_by_coercion(session, tmp_path, sent, type_):
    """A model sends an ID as a number where the schema wants text, or the
    other way round. JavaScript would round it to another ID."""
    properties = {"x": {"type": type_}, "prepared": {"type": "boolean"}}
    schema = {"type": "object", "properties": properties}
    seen = []

    def before(call, api, context):
        seen.append(call.arguments["x"])

    generation, tool, snapshot = hooked(
        tmp_path,
        tool_hooks(beforeTool=before),
        wire=ArgumentsWire(tmp_path, f'{{"x": {sent}}}'),
        schema=schema,
    )
    admit(session, generation, snapshot)
    run_idle(session, [generation, tool])
    assert seen == ["9007199254740993" if type_ == "string" else 9007199254740993]
    # Text can be stored; the number is refused.
    assert counts(tmp_path)["calls"] == (1 if type_ == "string" else 0)


def test_a_durable_hook_that_calls_sys_exit_is_a_failed_hook(session, tmp_path):
    """A hook of a registry extension runs on the scheduler's loop, which a
    ``SystemExit`` would end: nothing would ever settle."""

    async def leaves(call, api, context):
        sys.exit(3)

    conversation, parent, _ = run(session, tmp_path, tool_hooks(beforeTool=leaves))
    assert parent["state"]["outcome"]["status"] == "completed", parent
    (entry,) = results(session, conversation)
    assert model(entry).is_error is True
    assert "SystemExit: 3" in model(entry).content.value
    assert counts(tmp_path)["calls"] == 0


def test_arguments_nested_beyond_the_parser_settle_invalid(session, tmp_path):
    seen = []

    def observe(call, result, api, context):
        seen.append((call.code, type(call.arguments).__name__))

    deep = "[" * 200_000 + "]" * 200_000
    generation, tool, snapshot = hooked(
        tmp_path,
        tool_hooks(afterTool=observe),
        wire=ArgumentsWire(tmp_path, deep),
    )
    conversation, _, _ = admit(session, generation, snapshot)
    run_idle(session, [generation, tool])
    (entry,) = results(session, conversation)
    assert model(entry).is_error is True
    assert seen == [("invalid_arguments", "str")]


@pytest.mark.parametrize("kind", ["cycle", "unstorable"])
def test_unusable_replaced_arguments_settle_without_running(session, tmp_path, kind):
    seen = []

    def replace_args(call, api, context):
        if kind == "cycle":
            looped = dict(call.arguments)
            looped["self"] = looped
            return {"arguments": looped}
        return {"arguments": {**call.arguments, "x": 9007199254740993}}

    def observe(call, result, api, context):
        seen.append(call.code)

    conversation, record, _ = run(
        session, tmp_path, tool_hooks(beforeTool=replace_args, afterTool=observe)
    )
    assert record["state"]["outcome"]["status"] == "completed", record
    (entry,) = results(session, conversation)
    assert model(entry).is_error is True
    assert seen == ["blocked" if kind == "cycle" else "invalid_arguments"]
    assert counts(tmp_path)["calls"] == 0


class Unprintable(Exception):
    def __str__(self):
        raise RuntimeError("cannot format")


def test_a_before_tool_error_that_cannot_be_formatted_still_blocks(session, tmp_path):
    after = []

    def raises(call, api, context):
        raise Unprintable()

    def observe(call, result, api, context):
        after.append((call.code, call.message))

    conversation, record, _ = run(
        session, tmp_path, tool_hooks(beforeTool=raises, afterTool=observe)
    )
    assert record["state"]["outcome"]["status"] == "completed", record
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness(
        "blocked", "Tool call blocked: Unprintable"
    )
    assert after == [("blocked", "Tool call blocked: Unprintable")]
    assert counts(tmp_path)["calls"] == 0


class CancelledText(Exception):
    def __str__(self):
        raise asyncio.CancelledError


def test_a_before_tool_error_whose_text_raises_cancelled_error_still_blocks(
    session, tmp_path
):
    after = []

    def raises(call, api, context):
        raise CancelledText()

    def observe(call, result, api, context):
        after.append((call.code, call.message))

    conversation, record, _ = run(
        session, tmp_path, tool_hooks(beforeTool=raises, afterTool=observe)
    )
    assert record["state"]["outcome"]["status"] == "completed", record
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness(
        "blocked", "Tool call blocked: CancelledText"
    )
    assert after == [("blocked", "Tool call blocked: CancelledText")]
    assert counts(tmp_path)["calls"] == 0


def test_replaced_arguments_with_a_non_string_key_block(session, tmp_path):
    after = []

    def replace_args(call, api, context):
        return {"arguments": {**call.arguments, 1: "n", "zzz": 1}}

    def observe(call, result, api, context):
        after.append(call.code)

    conversation, record, _ = run(
        session, tmp_path, tool_hooks(beforeTool=replace_args, afterTool=observe)
    )
    assert record["state"]["outcome"]["status"] == "completed", record
    (entry,) = results(session, conversation)
    assert model(entry).is_error is True
    assert after == ["blocked"]
    assert counts(tmp_path)["calls"] == 0


def test_replaced_arguments_may_share_a_value(session, tmp_path):
    def replace_args(call, api, context):
        shared = [1, 2]
        return {"arguments": {**call.arguments, "a": shared, "b": shared}}

    numbers = {"type": "array", "items": {"type": "integer"}}
    schema = {
        "type": "object",
        "properties": {
            "x": {"type": "integer"},
            "prepared": {"type": "boolean"},
            "a": numbers,
            "b": numbers,
        },
    }
    conversation, record, _ = run(
        session, tmp_path, tool_hooks(beforeTool=replace_args), schema=schema
    )
    assert record["state"]["outcome"]["status"] == "completed", record
    (entry,) = results(session, conversation)
    assert model(entry).is_error is False, model(entry)
    with closing(sqlite3.connect(tmp_path / "effects.sqlite")) as db:
        args = [json.loads(r[0]) for r in db.execute("SELECT args FROM calls")]
    assert args == [{"x": 1, "prepared": True, "a": [1, 2], "b": [1, 2]}]


# DE23b: the tool task's hooks come from the scheduler's agent source.


def wrap(callback):
    async def wrapped(record, runtime, context):
        await callback(record, runtime, context)

    return wrapped


@pytest.mark.parametrize("change", ["wrapped phases", "slotted extra phase"])
def test_a_host_wrapped_generation_runs_the_schedulers_tool_hooks(
    session, tmp_path, change
):
    """A host may wrap the generation's phases (and its abort) or add one:
    the tool task still runs the hooks of the scheduler's source."""
    ran = []
    generation, tool, snapshot = hooked(
        tmp_path, tool_hooks(beforeTool=lambda *a: ran.append(a) or {"block": "x"})
    )
    source = agent_of([generation])
    if change == "wrapped phases":
        generation = replace(
            generation,
            phases={k: wrap(v) for k, v in generation.phases.items()},
            abort=wrap(generation.abort),
        )
    else:
        generation = replace(generation, phases={"aaa": Slotted(), **generation.phases})
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool], agent=source)
    rows = {r.id: r.to_tree() for r in scheduler.inspect()}
    assert rows[task]["state"]["outcome"]["status"] == "completed", rows[task]
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness("blocked", "Tool call blocked: x")
    assert len(ran) == 1 and counts(tmp_path)["calls"] == 0


def test_a_generation_refuses_a_scheduler_without_an_agent_source(session, tmp_path):
    """A generation reading an agent faults before any provider call on a
    scheduler without an agent source."""
    generation, tool, snapshot = hooked(
        tmp_path, tool_hooks(beforeTool=lambda *a: {"block": "x"})
    )
    _, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool], agent=None)
    rows = {r.id: r.to_tree() for r in scheduler.inspect()}
    assert rows[task]["state"]["outcome"]["error"]["message"] == (
        "The generation reads an agent source the scheduler is not bound to"
    )
    assert [r for r in rows.values() if r["kind"] == "pi.tool"] == []
    assert counts(tmp_path)["providers"] == 0


def test_the_generation_and_its_tools_read_the_schedulers_one_source(session, tmp_path):
    """Run on a scheduler bound to another source, the generation and its
    tool tasks both use that source: its hooks block the call."""
    generation, tool, snapshot = hooked(
        tmp_path, tool_hooks(beforeTool=lambda *a: {"block": "built with"})
    )
    (tmp_path / "other").mkdir()
    other, _, _ = hooked(
        tmp_path / "other", tool_hooks(beforeTool=lambda *a: {"block": "scheduler"})
    )
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool], agent=agent_of([other]))
    rows = {r.id: r.to_tree() for r in scheduler.inspect()}
    assert rows[task]["state"]["outcome"]["status"] == "completed", rows[task]
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness(
        "blocked", "Tool call blocked: scheduler"
    )
    assert counts(tmp_path)["calls"] == 0


def test_a_reload_during_the_call_phases_first_read_applies_later(
    session, tmp_path, monkeypatch
):
    """The phase's registry snapshot is taken as it starts: removing a
    blocking ``beforeTool`` during the call phase's first read still blocks
    that call."""
    from pipy_harness.native.durable.scheduler import TaskRuntime

    generation, tool, snapshot = hooked(
        tmp_path, tool_hooks(beforeTool=lambda *a: {"block": "kept"})
    )
    registry = agent_of([generation]).registry
    original = TaskRuntime.commit
    reloaded = []

    async def commit(self, *args, **kwargs):
        if not reloaded and self._invocation.execution.definition.name == "pi.tool":
            reloaded.append(True)
            registry.install(Extension("audit"))
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(TaskRuntime, "commit", commit)
    conversation, _, task = admit(session, generation, snapshot)
    run_idle(session, [generation, tool])
    assert reloaded
    (entry,) = results(session, conversation)
    assert model(entry).content.value == harness("blocked", "Tool call blocked: kept")
    assert counts(tmp_path)["calls"] == 0


def test_a_recovered_tool_task_refuses_a_scheduler_without_the_source(
    tmp_path, monkeypatch
):
    """Recovered on a scheduler without an agent source, a tool task whose
    generation reads an agent faults instead of skipping its hooks."""
    isolated(monkeypatch, tmp_path)
    cut_store(tmp_path, "intent-after", "safe")
    ran = []
    generation, tool, _ = hooked(
        tmp_path, tool_hooks(afterTool=lambda *a: ran.append(a))
    )
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        before = counts(tmp_path)
        scheduler = run_idle(session, [generation, tool], agent=None)
        rows = [r.to_tree() for r in scheduler.inspect()]
    finally:
        session.close(timeout=10)
    child = next(r for r in rows if r["kind"] == "pi.tool")
    assert child["state"]["outcome"]["error"]["message"] == (
        "The running pi.generation reads an agent the scheduler is not bound to"
    )
    assert ran == []
    assert counts(tmp_path)["calls"] == before["calls"]


def test_a_reload_during_a_tool_phase_applies_from_the_next_phase(
    session, tmp_path, monkeypatch
):
    """A hook that reloads an extension mid-phase: the running phase keeps
    the snapshot it took (the old ``beforeTool`` and ``afterTool`` of that
    call still run), the next call's phase uses the new code."""
    # The next call's phase starts after this one: the round's calls run one
    # at a time (the concurrent round lane's bound is 1, DE25e).
    monkeypatch.setattr(round_lane, "ROUND_CONCURRENCY", 1)
    seen = []

    def version(tag):
        return tool_hooks(
            "versioned",
            beforeTool=lambda *a: seen.append((tag, "before")),
            afterTool=lambda *a: seen.append((tag, "after")),
        )

    def reload(*args):
        registry.install(version("v2"))

    generation, tool, snapshot = hooked(
        tmp_path,
        tool_hooks("reloader", beforeTool=reload),
        version("v1"),
        wire=CountedWire(tmp_path, ("keyed", "keyed")),
    )
    registry = agent_of([generation]).registry
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool])
    rows = {r.id: r.to_tree() for r in scheduler.inspect()}
    assert rows[task]["state"]["outcome"]["status"] == "completed", rows[task]
    assert seen == [
        ("v1", "before"),
        ("v1", "after"),
        ("v2", "before"),
        ("v2", "after"),
    ]
