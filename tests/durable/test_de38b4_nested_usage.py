"""DE38b4: a nested call's execution usage is settled under its own key.

Pi durable 1.5.0 (pin ``f9a26365``) ``harness/tool.ts`` ``settle``: a
nested call's result (``nestedResult``, with the execution's ``usage``) is
written to its caller's ``NestedCallDoc`` and its usage is added to the
conversation's ``pi.usage.tools`` under the nested tool's name, in the same
commit. The caller's own result carries only its own spend; nothing is
added to the caller's result or to the chat (``models``) bucket. The pinned
``codemode-models.test.ts`` case "classifies through an internal tool: a
nested call with its usage" observes ``usage.tools[
"pi.codemode.models.classify"].cost.total == 0.0012`` (counted once, under
the internal tool, by the Harness); native runs that case below its hidden
child with the DE38b1 classify call (DE38b5 routes the guest to it).

Memory and SQLite in process; reopened SQLite after a SIGKILL right after
the child's receipt (before its publication) and right after the child's
settlement (before the caller's own settlement), each reopened twice. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b4).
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
from typing import Any

import pytest
from generation_support import admit, definition, seed
from test_tool_boundaries import isolated
from test_tool_nested import drain, tool_results
from tool_support import CountedWire, database

from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.agent.messages import AgentMessageUsage, AgentUsageCost
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_nested import NESTED_CALL_DOC
from pipy_harness.native.durable.tool_values import read_native_tool_output
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

# Every counter and cost component, both optional counters, fractional costs.
FIRST = AgentMessageUsage(
    input=10,
    output=2,
    cache_read=3,
    cache_write=4,
    total_tokens=19,
    cost=AgentUsageCost(0.001, 0.0002, 0.0003, 0.0004, 0.0019),
    reasoning=1,
    cache_write_1h=2,
)
PI_FIRST = {
    "input": 10,
    "output": 2,
    "cacheRead": 3,
    "cacheWrite": 4,
    "totalTokens": 19,
    "cost": {
        "input": 0.001,
        "output": 0.0002,
        "cacheRead": 0.0003,
        "cacheWrite": 0.0004,
        "total": 0.0019,
    },
    "reasoning": 1,
    "cacheWrite1h": 2,
}
# No optional counter, a billed total (the first record's flag stays).
SECOND = AgentMessageUsage(
    input=5,
    output=7,
    total_tokens=12,
    cost=AgentUsageCost(0.1, 0.2, 0, 0, 0.3, total_from_provider=True),
)
PI_SUM = {
    "input": 15,
    "output": 9,
    "cacheRead": 3,
    "cacheWrite": 4,
    "totalTokens": 31,
    "cost": {
        "input": 0.001 + 0.1,
        "output": 0.0002 + 0.2,
        "cacheRead": 0.0003 + 0,
        "cacheWrite": 0.0004 + 0,
        "total": 0.0019 + 0.3,
    },
    "reasoning": 1,
    "cacheWrite1h": 2,
}
ZERO = AgentMessageUsage()
# Nonzero in every field FIRST has, no optional counter and no flag, so a sum
# with FIRST is the same in either order and a skipped or doubled charge
# shows.
THIRD = AgentMessageUsage(
    input=7,
    output=1,
    cache_read=2,
    cache_write=5,
    total_tokens=15,
    cost=AgentUsageCost(0.01, 0.02, 0.03, 0.04, 0.1),
)
# ``harness-nested-tools.test.ts`` "records a nested call's usage under its
# tool": the paid tool's ``usage``.
PI_NESTED = AgentMessageUsage(
    input=1,
    output=2,
    total_tokens=3,
    cost=AgentUsageCost(0.1, 0.2, 0, 0, 0.3),
)
PI_NESTED_TREE = {
    "input": 1,
    "output": 2,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 3,
    "cost": {
        "input": 0.1,
        "output": 0.2,
        "cacheRead": 0,
        "cacheWrite": 0,
        "total": 0.3,
    },
}
PI_ZERO = {
    "input": 0,
    "output": 0,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 0,
    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0},
}
# The caller's own spend: charged under its own name, never with its calls'.
OWN = AgentMessageUsage(input=1, total_tokens=1, cost=AgentUsageCost(total=0.5))
PI_OWN = {
    "input": 1,
    "output": 0,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 1,
    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0.5},
}
# ``x`` selects what a paid call reports.
USAGES: dict[int, AgentMessageUsage | None] = {
    0: None,
    1: FIRST,
    2: SECOND,
    3: ZERO,
    4: PI_NESTED,
    5: THIRD,
}
# Pi's case: ``USAGE`` of ``codemode-models.test.ts``.
PI_CLASSIFY_TOTAL = 0.0012
CLASSIFY = "pi_codemode__models_classify"


def seen(root: Path) -> list[Any]:
    path = root / "seen.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _record(root: Path, value: Any) -> None:
    with open(root / "seen.jsonl", "a") as out:
        out.write(json.dumps(value) + "\n")


def calls(root: Path) -> list[tuple[str, Any]]:
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [
            (r[0], json.loads(r[1]))
            for r in db.execute("SELECT name, args FROM calls ORDER BY rowid")
        ]


class Paid:
    """A tool whose execution spends what ``x`` selects; ``fail`` makes the
    result an error that still reports its spend."""

    def __init__(self, root: Path, name: str = "paid") -> None:
        self.root = root
        self.definition = ToolDefinition(
            name,
            name,
            {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "fail": {"type": "boolean"},
                },
            },
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        args = json.dumps(request.arguments, sort_keys=True)
        with sqlite3.connect(self.root / "effects.sqlite") as db:
            db.execute(
                "INSERT INTO calls VALUES (?,?,?)",
                (request.tool_name, context.call_key, args),
            )
        x = request.arguments["x"]
        return ToolExecutionResult(
            request.tool_request_id,
            f"{request.tool_name} {x}",
            is_error=bool(request.arguments.get("fail")),
            provider_correlation_id=request.provider_correlation_id,
            usage=USAGES[x],
        )


class Classify:
    """The hidden child of ``models.classify`` (DE38b1's call with a fake
    classifier that reports Pi's ``USAGE``), as DE38b5 will register it."""

    # Pi ``createModelTools``: open parameters.
    definition = ToolDefinition(
        CLASSIFY,
        CLASSIFY,
        {
            "type": "object",
            "properties": {
                "model": {"type": "object", "additionalProperties": True},
                "context": {"type": "object", "additionalProperties": True},
            },
        },
    )

    def __init__(self, root: Path) -> None:
        self.root = root

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        from test_codemode_model_calls import setup

        from pipy_harness.native.durable.codemode_model_calls import classify_call
        from pipy_harness.native.model_operations import ModelCallOptions

        made = setup()
        result = classify_call(
            request.arguments["model"],
            request.arguments["context"],
            catalog=made.catalog,
            operations=made.operations,
            options=ModelCallOptions(),
        )
        with sqlite3.connect(self.root / "effects.sqlite") as db:
            db.execute(
                "INSERT INTO calls VALUES (?,?,?)",
                (CLASSIFY, context.call_key, str(len(made.classifier.calls))),
            )
        return replace(
            result.tool_result(request.tool_request_id),
            provider_correlation_id=request.provider_correlation_id,
        )


def _classify_args() -> dict[str, Any]:
    return {
        "model": {"provider": "test", "id": "judge"},
        "context": {
            "state": {"text": "hi"},
            "questions": {
                "good": {
                    "type": "bool",
                    "instructions": "Is it good?",
                    "criteria": {"true": "yes", "false": "no"},
                }
            },
        },
    }


PLANS: dict[str, Any] = {
    # Two different child keys under one tool name.
    "two": lambda n: [
        n.execute("paid", {"x": 1}, key="a"),
        n.execute("paid", {"x": 2}, key="b"),
    ],
    # Absent usage under one name, zero usage under another.
    "kinds": lambda n: [
        n.execute("paid", {"x": 0}, key="a"),
        n.execute("free", {"x": 3}, key="b"),
    ],
    # A failed call that reports its spend.
    "failed": lambda n: [n.execute("paid", {"x": 1, "fail": True}, key="a")],
    "one": lambda n: [n.execute("paid", {"x": 1}, key="a")],
    # Pi's ``batch``: one default-keyed call, no spend of its own.
    "batch": lambda n: [n.execute("paid", {"x": 4})],
    "none": lambda n: [n.execute("paid", {"x": 0}, key="a")],
    # A nested caller that itself calls ``paid``.
    "deep": lambda n: [n.execute("inner", {"x": 0}, key="a")],
    "classify": lambda n: [n.execute(CLASSIFY, _classify_args(), key="c1")],
}


def _parallel(nested: Any) -> list[Any]:
    """Two calls from two threads at once (each settles in its own
    commit)."""
    results: dict[str, Any] = {}
    start = threading.Barrier(2)

    def run(key: str, x: int) -> None:
        start.wait(10)
        results[key] = nested.execute("paid", {"x": x}, key=key)

    threads = [
        threading.Thread(target=run, args=("a", 1)),
        threading.Thread(target=run, args=("b", 5)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return [results["a"], results["b"]]


PLANS["parallel"] = _parallel


class Caller:
    """Calls the plan's nested tools, records what it gets back (id, error
    flag and usage), and reports ``own`` as its own spend."""

    def __init__(
        self, root: Path, plan: str, own: AgentMessageUsage | None, name: str
    ) -> None:
        self.root, self.plan, self.own = root, plan, own
        self.definition = ToolDefinition(
            name, name, {"type": "object", "properties": {"x": {"type": "integer"}}}
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        outcomes = PLANS[self.plan](context.nested_tools)
        for outcome in outcomes:
            _record(
                self.root,
                [
                    self.definition.name,
                    outcome.tool_call_id.rsplit("/", 1)[-1],
                    outcome.is_error,
                    None
                    if outcome.usage is None
                    else [outcome.usage.total_tokens, outcome.usage.cost.total],
                ],
            )
        return ToolExecutionResult(
            request.tool_request_id,
            "\n".join(o.content for o in outcomes),
            provider_correlation_id=request.provider_correlation_id,
            usage=self.own,
        )


def definitions(root: Path, plan: str, *, hooks: tuple[Any, ...] = ()) -> Any:
    database(root)
    caller = Caller(root, plan, None if plan == "batch" else OWN, "caller")
    inner = Caller(root, "one", None, "inner")
    paid, free, classify = Paid(root), Paid(root, "free"), Classify(root)
    tool = define_tool_task(
        {
            "caller": ToolRegistration(caller, "fixture.caller", "1", "safe"),
            "inner": ToolRegistration(inner, "fixture.inner", "1", "safe"),
            "paid": ToolRegistration(paid, "fixture.paid", "1", "unsafe"),
            "free": ToolRegistration(free, "fixture.free", "1", "unsafe"),
            CLASSIFY: ToolRegistration(classify, "fixture.classify", "1", "unsafe"),
        },
        workspace_root=root,
    )
    declared = (caller.definition,)
    source = None
    if hooks:
        registry: Registry[Any] = Registry()
        registry.install(
            Extension(
                "coding",
                tools=tuple(
                    DurableTool(each.definition)
                    for each in (caller, inner, paid, free, classify)
                ),
            )
        )
        registry.install(Extension("audit", hooks=(Hook("pi.tool", dict(hooks)),)))
        source = AgentSource(registry)
    generation = definition(root, CountedWire(root, ("caller",)), agent=source)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    return generation, tool, snapshot


def ledger(session: Session, conversation: int) -> Any:
    found = session.snapshot(USAGE_DOC, conversation_id=conversation)
    assert found is not None
    return found.value.thaw()


def nested_rows(rows: list[Any]) -> list[Any]:
    return sorted(
        (r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"),
        key=lambda r: r["id"],
    )


def stored_usage(session: Session, row: Any) -> Any:
    """The usage in the caller's document for one nested call (its
    receipt's full fact), or ``"unsettled"`` when it has no result."""
    found = session.snapshot(
        NESTED_CALL_DOC, task_id=row["input"]["parent"], key=row["input"]["key"]
    )
    state: Any = {} if found is None else found.value.thaw()
    if "result" not in state:
        return "unsettled"
    _, outcome = read_native_tool_output(state["result"]["output"])
    return outcome.result.usage


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request, monkeypatch, tmp_path):
    isolated(monkeypatch, tmp_path)
    return request.param


def run(root: Path, backend: str, plan: str, **options: Any) -> Any:
    path = root / "session.sqlite"
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(path), mode="create")
    )
    generation, tool, snapshot = definitions(root, plan, **options)
    conversation, _, _ = admit(session, generation, snapshot)
    scheduler = drain(session, [generation, tool])
    rows = [r.to_tree() for r in scheduler.inspect()]
    generation_row = next(r for r in rows if r["kind"] == "pi.generation")
    assert generation_row["state"]["outcome"]["status"] == "completed", rows
    return session, conversation, rows


def reopened(root: Path, conversation: int) -> Any:
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        return ledger(session, conversation)
    finally:
        session.close(timeout=10)


def test_pis_nested_call_usage_is_recorded_under_its_tool(backend, tmp_path):
    """``harness-nested-tools.test.ts``: "records a nested call's usage under
    its tool" (``batch`` calls ``paid``; ``tools == {paid: usage}``)."""
    session, conversation, _ = run(tmp_path, backend, "batch")
    try:
        assert ledger(session, conversation)["tools"] == {"paid": PI_NESTED_TREE}
    finally:
        session.close(timeout=10)


def test_two_child_keys_under_one_tool_name_add_up_once_each(backend, tmp_path):
    session, conversation, rows = run(tmp_path, backend, "two")
    try:
        found = ledger(session, conversation)
        assert found["tools"] == {"paid": PI_SUM, "caller": PI_OWN}
        assert found["tools"]["paid"]["cost"].get("totalFromProvider") is None
        # The chat bucket holds only the model's own answers.
        assert list(found["models"]) == ["openai/gpt-test"]
        assert len(nested_rows(rows)) == 2
        # The caller got each call's usage with its result (Pi
        # ``nestedResult.usage``); its own result carries only its own.
        assert seen(tmp_path) == [
            ["caller", "a", False, [19, 0.0019]],
            ["caller", "b", False, [12, 0.3]],
        ]
        (result,) = tool_results(session, conversation)
        assert result.usage == OWN
        assert [name for name, _ in calls(tmp_path)] == ["paid", "paid"]
    finally:
        session.close(timeout=10)
    if backend == "sqlite":
        # Repeated reopen after publication changes nothing.
        assert reopened(tmp_path, conversation) == found
        assert reopened(tmp_path, conversation) == found


def test_absent_usage_charges_nothing_and_zero_usage_is_a_record(backend, tmp_path):
    session, conversation, rows = run(tmp_path, backend, "kinds")
    try:
        found = ledger(session, conversation)
        assert found["tools"] == {"free": PI_ZERO, "caller": PI_OWN}
        assert [entry[3] for entry in seen(tmp_path)] == [None, [0, 0]]
    finally:
        session.close(timeout=10)


def test_a_failed_call_with_reported_usage_is_charged_to_its_own_key(backend, tmp_path):
    session, conversation, rows = run(tmp_path, backend, "failed")
    try:
        found = ledger(session, conversation)
        # Charged once under the nested tool; neither the caller's entry nor
        # the chat bucket takes it.
        assert found["tools"] == {"paid": PI_FIRST, "caller": PI_OWN}
        assert list(found["models"]) == ["openai/gpt-test"]
        assert seen(tmp_path) == [["caller", "a", True, [19, 0.0019]]]
    finally:
        session.close(timeout=10)


def test_the_chat_bucket_is_the_same_with_and_without_nested_spend(
    monkeypatch, tmp_path
):
    isolated(monkeypatch, tmp_path)
    buckets = []
    for plan in ("one", "none"):
        root = tmp_path / plan
        root.mkdir()
        session, conversation, _ = run(root, "memory", plan)
        try:
            buckets.append(ledger(session, conversation))
        finally:
            session.close(timeout=10)
    spent, free = buckets
    assert spent["models"] == free["models"]
    assert spent["tools"] == {"paid": PI_FIRST, "caller": PI_OWN}
    assert free["tools"] == {"caller": PI_OWN}


def test_calls_settling_at_the_same_time_are_each_charged(backend, tmp_path):
    session, conversation, rows = run(tmp_path, backend, "parallel")
    try:
        found = ledger(session, conversation)
        paid = found["tools"]["paid"]
        # FIRST + THIRD (float addition is commutative, so either order).
        assert paid == {
            "input": 17,
            "output": 3,
            "cacheRead": 5,
            "cacheWrite": 9,
            "totalTokens": 34,
            "cost": {
                "input": 0.001 + 0.01,
                "output": 0.0002 + 0.02,
                "cacheRead": 0.0003 + 0.03,
                "cacheWrite": 0.0004 + 0.04,
                "total": 0.0019 + 0.1,
            },
            "reasoning": 1,
            "cacheWrite1h": 2,
        }
        assert len(nested_rows(rows)) == 2 and len(calls(tmp_path)) == 2
    finally:
        session.close(timeout=10)


def test_the_charge_takes_the_calls_name_not_the_stored_results(monkeypatch, tmp_path):
    """A stored result that names another tool (a receipt the abort path
    publishes without the settle phase's identity check) is charged under
    the name the call was made with, as Pi's ``settle`` uses ``call.name``
    (review round 1)."""
    from pipy_harness.native.durable import tool_execution

    isolated(monkeypatch, tmp_path)
    real = tool_execution.read_native_tool_output

    def renamed(value):
        tree, outcome = real(value)
        result = replace(outcome.result, tool_name="free")
        return tree, replace(outcome, result=result)

    monkeypatch.setattr(tool_execution, "read_native_tool_output", renamed)
    session, conversation, _ = run(tmp_path, "memory", "one")
    try:
        tools = ledger(session, conversation)["tools"]
        assert tools == {"paid": PI_FIRST, "caller": PI_OWN}
    finally:
        session.close(timeout=10)


def test_a_nested_caller_does_not_take_its_calls_spend(backend, tmp_path):
    session, conversation, rows = run(tmp_path, backend, "deep")
    try:
        found = ledger(session, conversation)
        # ``paid`` (two levels down) once; ``inner`` reported nothing itself.
        assert found["tools"] == {"paid": PI_FIRST, "caller": PI_OWN}
        assert seen(tmp_path) == [
            ["inner", "a", False, [19, 0.0019]],
            ["caller", "a", False, None],
        ]
    finally:
        session.close(timeout=10)


def test_after_tool_replaces_a_nested_calls_usage(backend, tmp_path):
    replaced = AgentMessageUsage(input=5, total_tokens=5)

    def spend(call, result, api, context):
        if "/" in call.id:
            return AgentToolResultTransform(result.content, usage=replaced)
        return None

    session, conversation, rows = run(
        tmp_path, backend, "one", hooks=(("afterTool", spend),)
    )
    try:
        found = ledger(session, conversation)
        assert found["tools"]["paid"] == {**PI_ZERO, "input": 5, "totalTokens": 5}
        # The caller got the replaced usage, as the stored result holds it.
        assert seen(tmp_path) == [["caller", "a", False, [5, 0.0]]]
    finally:
        session.close(timeout=10)


def test_pis_hidden_classify_child_is_counted_once_under_its_name(backend, tmp_path):
    """``codemode-models.test.ts``: "classifies through an internal tool: a
    nested call with its usage" (the cost half; DE38b5/b6 add the guest)."""
    session, conversation, rows = run(tmp_path, backend, "classify")
    try:
        found = ledger(session, conversation)
        assert set(found["tools"]) == {CLASSIFY, "caller"}
        assert found["tools"][CLASSIFY]["cost"]["total"] == pytest.approx(
            PI_CLASSIFY_TOTAL
        )
        assert found["tools"][CLASSIFY]["totalTokens"] == 12
        assert calls(tmp_path) == [(CLASSIFY, 1)]
    finally:
        session.close(timeout=10)


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, cut, step, plan = Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
from generation_support import admit, agent_of
from test_de38b4_nested_usage import definitions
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
    nested = [r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"]
    if not nested:
        return
    state = nested[0]["state"]
    if cut == "receipt" and state["status"] != "terminal" and state.get("checkpoint", {}).get("phase") == "settle":
        die()
    if cut == "settled" and state["status"] == "terminal":
        die()

sqlite._after_commit = at
generation, tool, snapshot = definitions(root, plan)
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


def killed(root: Path, cut: str, plan: str) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(Path(__file__).parent),
            str(root),
            cut,
            "first",
            plan,
        ],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result


def tasks(root: Path) -> list[Any]:
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        return [_decode(r[0]) for r in db.execute("SELECT record FROM tasks")]


def at_cut(root: Path) -> tuple[Any, Any, Any, Any]:
    """What a fresh reader finds at the cut: the ledger, the nested call's
    stored usage and its live slot's summary (Pi ``summaryOf``)."""
    from pipy_harness.native.durable.completed_values import capture

    rows = tasks(root)
    conversation = next(
        r["conversationId"] for r in rows if r["kind"] == "pi.generation"
    )
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        (nested,) = nested_rows(rows)
        storage = session._owner.storage
        snapshot = session.read_on_line(lambda: capture(storage, conversation))
        (slot,) = snapshot.nested_tools
        return (
            conversation,
            ledger(session, conversation),
            stored_usage(session, nested),
            slot.summary,
        )
    finally:
        session.close(timeout=10)


def resume(root: Path, plan: str) -> tuple[Any, list[Any]]:
    generation, tool, _ = definitions(root, plan)
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        scheduler = drain(session, [generation, tool])
        rows = [r.to_tree() for r in scheduler.inspect()]
        conversation = next(
            r["conversationId"] for r in rows if r["kind"] == "pi.generation"
        )
        generation_row = next(r for r in rows if r["kind"] == "pi.generation")
        assert generation_row["state"]["outcome"]["status"] == "completed", rows
        return ledger(session, conversation), tool_results(session, conversation)
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize(("plan", "usage"), [("one", FIRST), ("none", None)])
def test_a_sigkill_after_the_receipt_publishes_it_and_charges_once(
    monkeypatch, tmp_path, plan, usage
):
    isolated(monkeypatch, tmp_path)
    killed(tmp_path, "receipt", plan)
    assert [name for name, _ in calls(tmp_path)] == ["paid"]
    # The receipt is stored; neither the result nor the charge is published.
    conversation, found, stored, summary = at_cut(tmp_path)
    assert stored == "unsettled" and found["tools"] == {} and summary is None
    (receipt,) = [
        r for r in tasks(tmp_path) if r["kind"] == "pi.tool" and "parent" in r["input"]
    ]
    assert receipt["state"]["checkpoint"]["phase"] == "settle"
    after, (result,) = resume(tmp_path, plan)
    # Published from the receipt: no second execution, one charge.
    assert [name for name, _ in calls(tmp_path)] == ["paid"]
    expected = {"caller": PI_OWN}
    if usage is not None:
        expected["paid"] = PI_FIRST
    assert after["tools"] == expected
    assert result.usage == OWN
    # The caller got the usage the receipt holds; a receipt without usage
    # reads as None and charges nothing.
    assert seen(tmp_path)[-1][3] == (None if usage is None else [19, 0.0019])
    assert reopened(tmp_path, conversation) == after
    assert reopened(tmp_path, conversation) == after


def test_a_sigkill_between_the_childs_settlement_and_the_callers_charges_once(
    monkeypatch, tmp_path
):
    isolated(monkeypatch, tmp_path)
    killed(tmp_path, "settled", "one")
    # The nested result and its charge were published together, the
    # caller's own charge not yet.
    conversation, found, stored, summary = at_cut(tmp_path)
    assert stored == FIRST
    # The caller's live slot shows the call with its usage (Pi
    # ``NestedToolSummary.usage``).
    assert summary is not None and summary.usage == FIRST
    assert found["tools"] == {"paid": PI_FIRST}
    after, (result,) = resume(tmp_path, "one")
    # The safe caller ran again and reattached to the settled call: no
    # second execution and no second charge.
    assert [name for name, _ in calls(tmp_path)] == ["paid"]
    assert after["tools"] == {"paid": PI_FIRST, "caller": PI_OWN}
    assert result.usage == OWN
    assert seen(tmp_path) == [["caller", "a", False, [19, 0.0019]]]
    assert reopened(tmp_path, conversation) == after
    assert reopened(tmp_path, conversation) == after


@pytest.mark.parametrize("usage", [FIRST, ZERO, None])
def test_the_ordinary_route_hands_a_nested_calls_usage_to_its_caller(usage):
    """The ordinary loop's nested result carries the call's usage too (Pi
    ``AgentToolCallOutcome.result.usage``); it is not added to the calling
    tool's own result there either (DEV-13)."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentToolCall,
        AgentToolResultMessage,
    )
    from pipy_harness.native.agent.nested_calls import (
        NestedCallStatus,
        NestedToolCallOutcome,
        nested_tool_result,
    )

    call = AgentToolCall("parent/1", "paid", ProductContent('{"x": 1}'))
    result = AgentToolResultMessage(
        "pipy-tool-request-1", "paid", ProductContent("paid 1"), "parent/1", usage=usage
    )
    outcome = NestedToolCallOutcome(call, result, NestedCallStatus.SETTLED)
    assert nested_tool_result(outcome).usage == usage


def test_a_nested_result_refuses_a_usage_of_another_kind():
    from pipy_harness.native.tools.base import NestedToolResult

    with pytest.raises(ValueError, match="NestedToolResult.usage"):
        NestedToolResult("x", usage=PI_FIRST)  # type: ignore[arg-type]
