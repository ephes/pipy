"""DE25d: nested abandonment left by DE24.

Pi 1.5.0 ``tool.ts`` (pin ``f9a26365``: ``executeTool``,
``startNestedCall``, the tool ``abort`` handler, ``fromSlot``) and the
tests ``harness-nested-tools`` and ``harness-nested-tools-restart``: the
nested calls of a caller that cannot rerun carry ``abandonOnRestart``; a
nested call that ends without a receipt still writes its result into its
caller's document (``aborted``, ``interrupted`` or ``abandoned``, with the
details it reported); a caller marked while a nested call runs ends that
call; a call's own signal stops only the wait; and a caller owning ended
nested calls stays readable for recovery and adjudicable.
"""

from __future__ import annotations

import asyncio
import threading

import pytest
from generation_support import admit, agent_of
from test_product_session import profile
from test_tool_boundaries import isolated
from test_tool_nested import (
    PLANS,
    Caller,
    caller_lines,
    drain,
    nested_definitions,
    tool_results,
)
from test_tool_nested import killed as killed_once
from test_tool_nested_restart import killed, stored
from tool_support import CountedWire, Keyed, counts, database

from pipy_harness.native.durable.inspection import inspect_task
from pipy_harness.native.durable.inspection_values import InspectionSupport
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_nested import NestedWaitCancelled, returned
from pipy_harness.native.tools.base import (
    dispatch_tool_output,
)
from pipy_harness.sdk import create_durable_product_session


def nested_documents(session):
    """Every value the callers' ``pi.tool.nested-call`` documents took, by
    caller and key (task-scoped documents retire with their caller)."""
    seen = {}

    def observe(publication):
        for change in publication.changes:
            if type(change).__name__ != "DocumentChanged":
                continue
            record = change.record.to_tree()
            if record["kind"] == "pi.tool.nested-call":
                seen[(record["scope"]["taskId"], record["key"])] = change.value.thaw()

    session.observe_commits(CommitCallback(observe))
    return seen


def result_of(documents, caller, key="1"):
    """The stored result of a nested call, as its caller receives it."""
    stored_result = documents[(caller, key)]["result"]
    return returned(stored_result, f"call/{key}", {}, None)


def nested_rows(rows):
    return [
        r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"
    ]


def caller_row(rows):
    return next(
        r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "model"
    )


def reopened(root, *, plan="one", observe=True, **options):
    """Resume a killed store; the nested documents it wrote and the rows."""
    generation, tool, _ = nested_definitions(root, plan, **options)
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        documents = nested_documents(session) if observe else {}
        scheduler = drain(session, [generation, tool])
        rows = [r.to_tree() for r in scheduler.inspect()]
        conversation = next(
            r["conversationId"] for r in rows if r["kind"] == "pi.generation"
        )
        return rows, tool_results(session, conversation), documents
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize(
    ("cut", "code", "text"),
    [
        (
            "nested-call",
            "abandoned",
            "Tool detailed was not started: its caller ended with a restart",
        ),
        (
            "effect",
            "interrupted",
            "Tool detailed was interrupted by a restart and may have partially run",
        ),
    ],
)
def test_a_restart_abandons_an_unsafe_callers_calls_and_stores_their_results(
    tmp_path, monkeypatch, cut, code, text
):
    isolated(monkeypatch, tmp_path)
    # Replay-safe, so only the abandonment keeps it from running again.
    options = {"caller": "unsafe", "nested": "safe"}
    killed(tmp_path, cut, "first", plan="detailed", **options)
    effects = counts(tmp_path)["calls"]
    assert effects == (0 if cut == "nested-call" else 1)
    (before,) = nested_rows(stored(tmp_path))
    # Created with the flag, before any restart.
    assert before["abandonOnRestart"] is True
    assert before["abortRequested"] is False
    rows, (result,), documents = reopened(tmp_path, plan="detailed", **options)
    assert counts(tmp_path)["calls"] == effects
    assert caller_lines(tmp_path) == ["caller"]
    (nested,) = nested_rows(rows)
    assert nested["abandonOnRestart"] is True
    assert nested["abortRequested"] is True
    assert nested["abortReason"] == "restart"
    expected = {"status": "aborted", "result": {"kind": "nested"}}
    if cut == "effect":
        expected["reason"] = "interrupted"
    assert nested["state"]["outcome"] == expected
    # The caller's document holds the call's result: an error with the
    # Harness's code and the details the call reported before the cut.
    caller = caller_row(rows)
    ended = result_of(documents, caller["id"])
    assert ended.is_error is True
    assert f"[error ({code})] {text}" in ended.content
    if cut == "effect":
        assert ended.details == {"step": 1}
    # The caller cannot rerun: it reports its own interruption.
    assert result.is_error is True
    assert caller["state"]["outcome"]["status"] == "failed"


@pytest.mark.parametrize("session", ["memory", "sqlite"], indirect=True)
@pytest.mark.parametrize("policy", ["safe", "unsafe"])
def test_only_the_calls_of_a_caller_that_cannot_rerun_are_flagged(
    session, tmp_path, monkeypatch, policy
):
    generation, tool, snapshot = nested_definitions(tmp_path, "two", caller=policy)
    admit(session, generation, snapshot)
    scheduler = drain(session, [generation, tool])
    rows = [r.to_tree() for r in scheduler.inspect()]
    nested = nested_rows(rows)
    assert len(nested) == 2
    for row in nested:
        if policy == "safe":
            assert "abandonOnRestart" not in row
        else:
            assert row["abandonOnRestart"] is True
        assert row["state"]["outcome"] == {
            "status": "completed",
            "result": {"kind": "nested"},
        }


@pytest.fixture(name="session")
def session_fixture(tmp_path, monkeypatch, request):
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


def test_an_open_that_never_schedules_marks_nothing(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    options = {"caller": "unsafe", "nested": "safe"}
    killed(tmp_path, "effect", "first", plan="one", **options)
    generation, tool, _ = nested_definitions(tmp_path, "one", **options)
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        scheduler = TaskScheduler(
            session, [generation, tool], agent=agent_of([generation])
        )
        scheduler.open()
        (nested,) = nested_rows([r.to_tree() for r in scheduler.inspect()])
        assert nested["abandonOnRestart"] is True
        assert nested["abortRequested"] is False
    finally:
        session.close(timeout=10)
    (nested,) = nested_rows(stored(tmp_path))
    assert nested["abortRequested"] is False and "abortReason" not in nested


@pytest.mark.parametrize("session", ["memory", "sqlite"], indirect=True)
def test_a_caller_marked_during_a_nested_call_ends_it_with_an_aborted_result(
    session, tmp_path
):
    def mark_caller(_label):
        def mark(tx):
            rows = [tx.task(i) for i in range(1, 64)]
            caller = next(
                r.to_tree()
                for r in rows
                if r is not None
                and r.to_tree()["kind"] == "pi.tool"
                and r.to_tree()["input"]["kind"] == "model"
            )
            tx.set_task({**caller, "abortRequested": True})

        session.commit(mark)

    documents = nested_documents(session)
    generation, tool, snapshot = nested_definitions(
        tmp_path, "two", barrier=mark_caller, cut="effect"
    )
    admit(session, generation, snapshot)
    scheduler = drain(session, [generation, tool])
    rows = [r.to_tree() for r in scheduler.inspect()]
    # The first call ended with its caller; the second was never admitted.
    (nested,) = nested_rows(rows)
    assert nested["abortRequested"] is True and "abortReason" not in nested
    assert nested["state"]["status"] == "terminal"
    assert nested["state"]["outcome"]["status"] == "aborted"
    assert nested["state"]["outcome"]["result"] == {"kind": "nested"}
    caller = caller_row(rows)
    ended = result_of(documents, caller["id"])
    assert ended.is_error is True
    assert "[error (aborted)] Tool keyed was aborted" in ended.content
    # The plain mark gives the model-issued caller its cleanup authority
    # (DE43c4): its abort appends its ``aborted`` result (Pi's abort
    # handler, DE45c-R4), and the unmarked generation keeps waiting until
    # its own abort closes the round; nothing is left running.
    assert caller["abortRequested"] is True
    assert caller["state"]["status"] == "terminal"
    outcome = caller["state"]["outcome"]
    assert outcome["status"] == "aborted" and outcome["reason"] == "interrupted"
    assert outcome["result"]["kind"] == "model"
    (generation_row,) = [r for r in rows if r["kind"] == "pi.generation"]
    assert generation_row["state"]["status"] == "waiting"
    assert not [r for r in rows if r["state"]["status"] == "running"]
    assert counts(tmp_path)["calls"] == 1


# The slow tool starts, cancels its caller's wait and waits for a release.
CANCEL, RELEASE = threading.Event(), threading.Event()


class Slow(Keyed):
    def __init__(self, root):
        super().__init__(root, "slow")

    def invoke(self, request, context):
        CANCEL.set()
        RELEASE.wait(5)
        return super().invoke(request, context)


def cancel_plan(nested):
    attempts = []
    try:
        nested.execute("slow", {"x": 1}, signal=CANCEL, key="same")
        attempts.append("first done")
    except NestedWaitCancelled:
        attempts.append("first cancelled")
    RELEASE.set()
    retry = nested.execute("slow", {"x": 1}, key="same")
    return [*attempts, retry]


PLANS["cancel"] = cancel_plan


@pytest.mark.parametrize("session", ["memory", "sqlite"], indirect=True)
def test_a_cancelled_wait_leaves_the_call_running_and_its_key_returns_its_result(
    session, tmp_path
):
    CANCEL.clear()
    RELEASE.clear()
    generation, tool, snapshot = nested_definitions(
        tmp_path, "cancel", extra=((Slow(tmp_path), "unsafe"),)
    )
    conversation, _, _ = admit(session, generation, snapshot)
    scheduler = drain(session, [generation, tool])
    rows = [r.to_tree() for r in scheduler.inspect()]
    (result,) = tool_results(session, conversation)
    lines = result.content.value.splitlines()
    assert lines[0] == "first cancelled"
    assert lines[1].endswith("/same:False:actual fixture output")
    # One nested task and one effect: the retry reattached to the key.
    (nested,) = nested_rows(rows)
    assert nested["state"]["outcome"]["status"] == "completed"
    assert counts(tmp_path)["calls"] == 1


def test_a_cancelled_signal_admits_nothing(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    cancelled = threading.Event()
    cancelled.set()

    def plan(nested):
        try:
            nested.execute("keyed", {"x": 2}, signal=cancelled)
        except NestedWaitCancelled:
            return ["cancelled"]
        return ["ran"]

    PLANS["cancelled"] = plan
    session = Session(MemoryStorage())
    try:
        generation, tool, snapshot = nested_definitions(tmp_path, "cancelled")
        conversation, _, _ = admit(session, generation, snapshot)
        scheduler = drain(session, [generation, tool])
        rows = [r.to_tree() for r in scheduler.inspect()]
        (result,) = tool_results(session, conversation)
        assert result.content.value == "cancelled"
        assert nested_rows(rows) == []
        assert counts(tmp_path)["calls"] == 0
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("cut", ["nested-terminal", "nested-intent", "unsafe-effect"])
def test_read_only_recovery_reads_a_caller_and_its_nested_call(
    tmp_path, monkeypatch, cut
):
    isolated(monkeypatch, tmp_path)
    # Killed right after the nested call settled (the replay-safe caller is
    # still in its execute phase and owns the ended call), or right after
    # the nested call's intent (both are live), or, for a caller that cannot
    # rerun, in the flagged nested call's effect.
    options = {}
    if cut == "unsafe-effect":
        options = {"caller": "unsafe", "nested": "safe"}
        killed(tmp_path, "effect", "first", plan="one", **options)
    else:
        killed_once(tmp_path, cut, "first")
    generation, tool, _ = nested_definitions(tmp_path, "one", **options)
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        rows = stored(tmp_path)
        caller = caller_row(rows)
        assert caller["state"]["checkpoint"]["phase"] == "execute"
        (nested,) = nested_rows(rows)
        assert (nested["state"]["status"] == "terminal") == (cut == "nested-terminal")
        assert nested.get("abandonOnRestart", False) == (cut == "unsafe-effect")
        support = InspectionSupport((generation, tool))
        for row in (caller, nested):
            report = inspect_task(session, row["id"], support=support)
            if report.status == "terminal":
                continue
            assert report.compatibility != "unsupported", report
            assert report.reason is None, report
    finally:
        session.close(timeout=10)


class HoldingCaller(Caller):
    """Makes its nested call, then loses its reporting authority, so it is
    held ``invalid_result`` while it owns the ended call."""

    def invoke(self, request, context):
        result = super().invoke(request, context)
        if caller_lines(self.root).count("caller") == 1:

            def fault():
                raise RuntimeError("synthetic reporting infrastructure failure")

            dispatch_tool_output(context.output_sink, fault)
        return result


def holding_registry(root):
    database(root)
    port = HoldingCaller(root, "one")
    keyed = Keyed(root, "keyed")
    return {
        "caller": ToolRegistration(port, "fixture.caller", "1", "safe"),
        "keyed": ToolRegistration(keyed, "fixture.keyed", "1", "unsafe"),
    }


@pytest.mark.parametrize("decision", ["adjudicate", "retry"])
def test_a_held_caller_owning_an_ended_nested_call_is_resolved(tmp_path, decision):
    registry = holding_registry(tmp_path)
    wire = CountedWire(tmp_path, ("caller",))

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            page = await product.inspect()
            held = next(t for t in page.tasks if t.phase == "blocked")
            assert held.reason == "invalid_result"
            assert counts(tmp_path)["calls"] == 1
            if decision == "adjudicate":
                acknowledgement = await product.adjudicate_interrupted(
                    held.task_id, nonce="a" * 32
                )
                assert acknowledgement.decision == "interrupted"
            else:
                await product.authorize_retry(held.task_id, nonce="a" * 32)
            result = await product.resume()
            assert result.status == "terminal", result.inspection
            assert result.inspection.outcome == "completed"

    asyncio.run(asyncio.wait_for(scenario(), 30))
    # The adjudicated caller never ran again; the retried one ran once more
    # and made its nested call again under a new caller.
    expected = 1 if decision == "adjudicate" else 2
    assert caller_lines(tmp_path).count("caller") == expected
    assert counts(tmp_path)["calls"] == expected
