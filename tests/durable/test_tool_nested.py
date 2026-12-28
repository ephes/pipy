"""DE24b: nested keyed tool calls of a running durable tool.

Pi 1.5.0 ``tool.ts`` (pin ``f9a26365``: ``executeTool``,
``startNestedCall``, ``NestedCallDoc``) and ``harness-nested-tools``: a
nested call is its own ``pi.tool`` task owned by its caller, its result goes
to the caller and not into the transcript, a key returns the call it already
names and refuses another tool or other arguments before any effect, and an
unsafe nested call interrupted after its intent gives its replay-safe caller
a stored ``interrupted`` error without running again.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import admit, agent_of, definition, seed
from report_routes import (
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_tool_boundaries import isolated
from tool_support import CountedWire, Keyed, counts, database

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable import tool_abort
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_nested import NestedCallRefused
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult


def record(root, line):
    with open(root / "caller-effects.txt", "a") as out:
        out.write(line + "\n")


def caller_lines(root):
    path = root / "caller-effects.txt"
    return path.read_text().splitlines() if path.exists() else []


def describe(result):
    flat = result.content.replace("\n", "\\n")
    return f"{result.tool_call_id}:{result.is_error}:{flat}"


PLANS = {
    # Two default-keyed calls.
    "two": lambda nested: [
        nested.execute("keyed", {"x": 2}),
        nested.execute("keyed", {"x": 3}),
    ],
    # One call, then its key again with the same and with other arguments.
    "reuse": lambda nested: [
        nested.execute("keyed", {"x": 2}, key="a"),
        nested.execute("keyed", {"x": 2}, key="a"),
        refused(lambda: nested.execute("keyed", {"x": 3}, key="a")),
        refused(lambda: nested.execute("later", {"x": 2}, key="a")),
    ],
    "unavailable": lambda nested: [nested.execute("missing", {"x": 1})],
    "stopper": lambda nested: [nested.execute("stopper", {"x": 1})],
    "one": lambda nested: [nested.execute("keyed", {"x": 2})],
    # A nested call of a tool that itself calls ``keyed``.
    "outer": lambda nested: [nested.execute("inner", {"x": 1})],
    "keys": lambda nested: [
        refused(lambda: nested.execute("keyed", {"x": 2}, key=bad))
        for bad in ("", "a/b", "__proto__", "7")
    ],
    # A call that reports details before its effect (DE25d).
    "detailed": lambda nested: [nested.execute("detailed", {"x": 1})],
}


# Plans that also read the caller's attempt count (its effect lines).
ROOTED = {
    # The first attempt makes a call under key "slow"; a rerun makes none.
    "first-only": lambda nested, root: (
        [nested.execute("keyed", {"x": 2}, key="slow")]
        if caller_lines(root).count("caller") == 1
        else []
    ),
}


def refused(call):
    try:
        call()
    except NestedCallRefused as error:
        return f"refused:{error}"
    return "accepted"


class Caller:
    """A tool that calls other tools through ``context.nested_tools``."""

    def __init__(self, root, plan):
        self.root, self.plan = root, plan
        self.definition = ToolDefinition(
            "caller",
            "caller",
            {"type": "object", "properties": {"x": {"type": "integer"}}},
        )

    def invoke(self, request, context):
        record(self.root, "caller")
        outcomes = (
            ROOTED[self.plan](context.nested_tools, self.root)
            if self.plan in ROOTED
            else PLANS[self.plan](context.nested_tools)
        )
        text = "\n".join(o if type(o) is str else describe(o) for o in outcomes)
        for o in outcomes:
            if type(o) is not str:
                # What a codemode script would learn of it (DE37b).
                record(
                    self.root,
                    "mapped " + json.dumps([o.disposition, *o.error_messages]),
                )
        record(self.root, "returned " + text)
        return ToolExecutionResult(
            request.tool_request_id,
            text,
            provider_correlation_id=request.provider_correlation_id,
        )


class Detailed(Keyed):
    """Reports ``{"step": 1}`` as its details, then reaches its effect."""

    def invoke(self, request, context):
        context.report_details({"step": 1})
        return super().invoke(request, context)


def nested_definitions(
    root,
    plan,
    *,
    caller="safe",
    nested="unsafe",
    barrier=None,
    cut="",
    hooks=(),
    extra=(),
    limits=None,
):
    database(root)
    keyed = Keyed(root, "keyed", barrier, cut)
    detailed = Detailed(root, "detailed", barrier, cut)
    later = Keyed(root, "later")
    stopper = Keyed(root, "stopper", terminate=True)
    port = Caller(root, plan)
    inner = Caller(root, "one")
    inner.definition = ToolDefinition("inner", "inner", port.definition.input_schema)
    tool = define_tool_task(
        {
            "caller": ToolRegistration(port, "fixture.caller", "1", caller),
            "keyed": ToolRegistration(
                keyed, "fixture.keyed", "1", nested, output_limits=limits
            ),
            "later": ToolRegistration(later, "fixture.later", "1", nested),
            "stopper": ToolRegistration(stopper, "fixture.stopper", "1", nested),
            "inner": ToolRegistration(inner, "fixture.inner", "1", nested),
            "detailed": ToolRegistration(detailed, "fixture.detailed", "1", nested),
            **{
                port.definition.name: ToolRegistration(
                    port, "fixture." + port.definition.name, "1", policy
                )
                for port, policy in extra
            },
        },
        workspace_root=root,
    )
    declared = (ToolDefinition("caller", "caller", port.definition.input_schema),)
    source = None
    if hooks:
        registry = Registry()
        # Nested calls resolve among the agent's callable tools (DE24e1):
        # the registry declares the nested fixture tools too, which run
        # their construction-time registrations.
        nested_tools = tuple(
            DurableTool(each.definition)
            for each in (keyed, later, stopper, inner, detailed)
        )
        registry.install(
            Extension("coding", tools=(DurableTool(declared[0]), *nested_tools))
        )
        registry.install(Extension("audit", hooks=(Hook("pi.tool", dict(hooks)),)))
        source = AgentSource(registry)
    generation = definition(root, CountedWire(root, ("caller",)), agent=source)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    return generation, tool, snapshot


def drain(session, definitions):
    """Open a scheduler and wait until its main drain finds nothing to run."""
    scheduler = TaskScheduler(session, definitions, agent=agent_of(definitions))
    idle = threading.Event()
    original = scheduler._reserve

    async def reserve(owner=None):
        result = await original(owner)
        # The first pass after a reopen only marks abandoned calls (DE25d).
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
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create"),
        on_report=route,
    )
    yield session
    session.close(timeout=10)


def run(session, root, plan, **options):
    generation, tool, snapshot = nested_definitions(root, plan, **options)
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = drain(session, [generation, tool])
    rows = [r.to_tree() for r in scheduler.inspect()]
    return conversation, rows


def tool_results(session, conversation):
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    return [
        decode_canonical(e.to_tree()["model"][0])
        for e in sorted(found, key=lambda e: e.id)
        if e.to_tree()["kind"] == "pi.tool-result"
    ]


def keyed_args(root):
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [
            (r[0], json.loads(r[1])) for r in db.execute("SELECT name, args FROM calls")
        ]


def test_a_nested_call_runs_as_its_own_task_and_returns_to_its_caller(
    session, tmp_path
):
    conversation, rows = run(session, tmp_path, "two")
    generation = next(r for r in rows if r["kind"] == "pi.generation")
    assert generation["state"]["outcome"]["status"] == "completed"
    tools = [r for r in rows if r["kind"] == "pi.tool"]
    caller = next(r for r in tools if r["input"]["kind"] == "model")
    nested = sorted(
        (r for r in tools if r["input"]["kind"] == "nested"), key=lambda r: r["id"]
    )
    call_id = caller["input"]["callId"]
    assert [r["input"]["call"]["id"] for r in nested] == [
        f"{call_id}/1",
        f"{call_id}/2",
    ]
    assert all(r["owner"] == caller["id"] for r in nested)
    assert all(r["input"]["parent"] == caller["id"] for r in nested)
    assert all(
        r["state"]["outcome"] == {"status": "completed", "result": {"kind": "nested"}}
        for r in nested
    )
    # Only the caller's result is in the transcript; the nested results went
    # to the caller.
    (result,) = tool_results(session, conversation)
    assert result.content.value == (
        f"{call_id}/1:False:actual fixture output\n"
        f"{call_id}/2:False:actual fixture output"
    )
    assert keyed_args(tmp_path) == [
        ("keyed", {"x": 2, "prepared": True}),
        ("keyed", {"x": 3, "prepared": True}),
    ]


def test_a_key_returns_its_call_and_refuses_another_before_any_effect(
    session, tmp_path
):
    conversation, rows = run(session, tmp_path, "reuse")
    (result,) = tool_results(session, conversation)
    lines = result.content.value.splitlines()
    call_id = next(r for r in rows if r["kind"] == "pi.tool")["input"]["callId"]
    assert lines[0] == lines[1] == f"{call_id}/a:False:actual fixture output"
    assert lines[2].startswith("refused:") and "already made" in lines[2]
    assert lines[3].startswith("refused:") and "already made" in lines[3]
    # One nested task and one effect: the reuse ran nothing.
    nested = [r for r in rows if r["kind"] == "pi.tool" and "parent" in r["input"]]
    assert len(nested) == 1
    assert keyed_args(tmp_path) == [("keyed", {"x": 2, "prepared": True})]


def test_explicit_keys_are_checked(session, tmp_path):
    conversation, rows = run(session, tmp_path, "keys")
    (result,) = tool_results(session, conversation)
    assert all(
        line.startswith("refused:Invalid nested call key")
        for line in result.content.value.splitlines()
    )
    assert not [r for r in rows if r["kind"] == "pi.tool" and "parent" in r["input"]]


def test_a_call_to_a_tool_that_is_not_available_returns_an_error(session, tmp_path):
    conversation, rows = run(session, tmp_path, "unavailable")
    (result,) = tool_results(session, conversation)
    assert result.content.value.endswith(
        ":True:<harness>\\n[error (tool_unavailable)] Tool missing is not available"
        "\\n</harness>"
    )
    assert keyed_args(tmp_path) == []


def test_a_nested_control_does_not_reach_the_caller(session, tmp_path):
    conversation, rows = run(session, tmp_path, "stopper")
    # The nested call asked to terminate; the caller's round went on to the
    # next provider request.
    assert counts(tmp_path)["providers"] == 2
    generation = next(r for r in rows if r["kind"] == "pi.generation")
    assert generation["state"]["outcome"]["status"] == "completed"


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, cut, step, plan = Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
from generation_support import admit, agent_of
from test_tool_nested import nested_definitions
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

def barrier(label):
    die()

def at(connection):
    rows = [sqlite._decode(r[0]) for r in connection.execute("SELECT record FROM tasks")]
    nested = [r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"]
    if cut == "deep-intent":
        ids = {r["id"] for r in nested}
        nested = [r for r in nested if r["input"]["parent"] in ids]
    if not nested:
        return
    state = nested[0]["state"]
    if cut in ("nested-intent", "deep-intent") and state.get("checkpoint", {}).get("phase") == "execute":
        die()
    if cut == "nested-terminal" and state["status"] == "terminal":
        die()

sqlite._after_commit = at
generation, tool, snapshot = nested_definitions(
    root, plan, barrier=barrier, cut="effect" if cut == "effect" else ""
)
mode = "create" if step == "first" else "open"
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode=mode))
if step == "first":
    admit(session, generation, snapshot)
scheduler = TaskScheduler(session, [generation, tool], agent=agent_of([generation]))
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""


def killed(root, cut, step, plan="one"):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(Path(__file__).parent),
            str(root),
            cut,
            step,
            plan,
        ],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL


def resumed(root, plan="one"):
    generation, tool, _ = nested_definitions(root, plan)
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        scheduler = drain(session, [generation, tool])
        rows = [r.to_tree() for r in scheduler.inspect()]
        conversation = next(
            r["conversationId"] for r in rows if r["kind"] == "pi.generation"
        )
        return rows, tool_results(session, conversation)
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("cut", ["nested-intent", "effect"])
def test_an_unsafe_nested_call_interrupted_gives_its_caller_a_stored_error(
    tmp_path, monkeypatch, cut
):
    isolated(monkeypatch, tmp_path)
    killed(tmp_path, cut, "first")
    effects = counts(tmp_path)["calls"]
    assert effects == (0 if cut == "nested-intent" else 1)
    assert caller_lines(tmp_path) == ["caller"]
    # A second process dies right after the nested call's interrupted result
    # was stored, before its caller settled.
    killed(tmp_path, "nested-terminal", "again")
    assert counts(tmp_path)["calls"] == effects
    rows, results = resumed(tmp_path)
    # The unsafe nested call never ran again. Its replay-safe caller ran on
    # each attempt: the second ended in the cut after the nested call stored
    # its interrupted error, the third got that stored error.
    assert counts(tmp_path)["calls"] == effects
    lines = caller_lines(tmp_path)
    assert lines[0] == "caller" and lines.count("caller") == 3
    returned = [line for line in lines if line.startswith("returned ")]
    assert len(returned) == 1 and ":True:" in returned[0]
    # A codemode script gets the interruption as the Harness's reason (DE37b).
    mapped = [line for line in lines if line.startswith("mapped ")]
    assert mapped[-1] == "mapped " + json.dumps(
        ["harness", "Tool execution interrupted; result is uncertain."]
    )
    assert "interrupted" in "\n".join(lines[lines.index(returned[0]) :])
    nested = next(
        r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"
    )
    assert nested["state"]["outcome"]["status"] == "failed"
    (result,) = results
    assert result.is_error is False
    assert "interrupted" in result.content.value
    generation = next(r for r in rows if r["kind"] == "pi.generation")
    assert generation["state"]["outcome"]["status"] == "completed"


def test_a_safe_caller_reattaches_to_a_settled_nested_call(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    killed(tmp_path, "nested-terminal", "first")
    assert counts(tmp_path)["calls"] == 1
    rows, (result,) = resumed(tmp_path)
    # The rerun found the stored result under the same key: no second effect.
    assert counts(tmp_path)["calls"] == 1
    assert caller_lines(tmp_path).count("caller") == 2
    assert result.content.value.endswith(":False:actual fixture output")
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        tasks = [_decode(r[0]) for r in db.execute("SELECT record FROM tasks")]
    assert len([t for t in tasks if t["input"].get("kind") == "nested"]) == 1


def test_the_tool_hooks_run_on_nested_calls(session, tmp_path):
    seen = []

    def before(call, api, context):
        seen.append(("before", call.id, call.arguments))
        if "/" in call.id:
            return {"block": "no nesting"}
        return None

    def after(call, result, api, context):
        seen.append(("after", call.id, call.code))

    conversation, rows = run(
        session,
        tmp_path,
        "one",
        hooks={"beforeTool": before, "afterTool": after}.items(),
    )
    call_id = next(r for r in rows if r["kind"] == "pi.tool")["input"]["callId"]
    assert seen == [
        ("before", call_id, {"x": 1}),
        ("before", f"{call_id}/1", {"x": 2, "prepared": True}),
        ("after", f"{call_id}/1", "blocked"),
        ("after", call_id, None),
    ]
    (result,) = tool_results(session, conversation)
    assert result.content.value == (
        f"{call_id}/1:True:<harness>\\n[error (blocked)] Tool call blocked: "
        "no nesting\\n</harness>"
    )
    # The reason, then the stored diagnostics (its own among them).
    reason = "Tool call blocked: no nesting"
    assert "mapped " + json.dumps(["harness", reason, reason]) in caller_lines(tmp_path)
    assert keyed_args(tmp_path) == []


def test_an_unsafe_nested_caller_abandons_its_own_nested_call(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    # caller (safe) -> inner (unsafe) -> keyed (unsafe), cut in keyed's intent.
    killed(tmp_path, "deep-intent", "first", "outer")
    saved = []
    real_store_nested = tool_abort._store_nested

    async def store_nested(tx, current, output, subject=None):
        saved.append(output["nativeToolOutput"])
        return await real_store_nested(tx, current, output, subject)

    monkeypatch.setattr(tool_abort, "_store_nested", store_nested)
    rows, (result,) = resumed(tmp_path, "outer")
    # keyed's result records why the Harness ended it, for a calling script
    # (DE37b); the model reads its diagnostic as before.
    assert {
        "code": "interrupted",
        "message": (
            "Tool keyed was interrupted by a restart and may have partially run"
        ),
    } in [output.get("ended") for output in saved]
    # inner cannot rerun: it abandons keyed (DE24c) and ends interrupted
    # instead of being held; its caller gets that error and the run completes.
    by_name = {
        r["input"]["call"]["name"]: r
        for r in rows
        if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"
    }
    assert by_name["inner"]["state"]["outcome"]["status"] == "failed"
    assert by_name["keyed"]["abortReason"] == "restart"
    assert by_name["keyed"]["state"]["outcome"] == {
        "status": "aborted",
        "reason": "interrupted",
        # Its result went to inner's document (DE25d).
        "result": {"kind": "nested"},
    }
    assert ":True:" in result.content.value
    assert "interrupted" in result.content.value
    generation = next(r for r in rows if r["kind"] == "pi.generation")
    assert generation["state"]["outcome"]["status"] == "completed"
    assert counts(tmp_path)["calls"] == 0
