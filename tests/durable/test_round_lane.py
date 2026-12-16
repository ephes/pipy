"""DE25e: a parallel round's calls run beside each other (round lane).

Pi 1.5.0 (f9a26365) starts every runnable task at once (``scheduler.ts``
``#invocations``): a parallel round's calls overlap and complete in any
order, each appends its result as it settles, and the round reads them in
call order (``finishToolRound``, ``orderToolResults``). Native runs them in
a round lane of at most ``ROUND_CONCURRENCY`` calls, over Memory and
SQLite: overlap, out-of-order completion with the call-order view, the
bound, an abort and a close while calls run, SIGKILL at every
interleaving point of two and three concurrent calls, and a held call whose
siblings run beside it.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from test_tool_boundaries import isolated, run_idle
from test_tool_execution import KeyedTool
from test_tool_rounds import (
    Rig,
    record,
    results,
    sent,
    session_fixture,  # noqa: F401 - the Memory/SQLite fixture
    tool_rows,
    transcript,
)

from pipy_harness.native.agent.messages import AgentToolResultMessage
from pipy_harness.native.durable.completed_projection import observe_completed
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.round_lane import ROUND_CONCURRENCY
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)

WAIT = 5  # seconds a fixture tool waits for its round before giving up


class Concurrent(KeyedTool):
    """Counts the calls inside the tool at once; ``hold`` runs before it
    returns (with the call's ID)."""

    def __init__(self, name, calls, state):
        super().__init__(name, calls)
        self.state = state

    def invoke(self, request, context):
        state = self.state
        with state["lock"]:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
            state["entered"].append(request.provider_correlation_id)
        try:
            state["hold"](request.provider_correlation_id)
            result = super().invoke(request, context)
        finally:
            with state["lock"]:
                state["active"] -= 1
                state["ended"].append(request.provider_correlation_id)
        return result


def concurrent_rig(tmp_path, names, hold, **kwargs) -> tuple[Rig, dict[str, Any]]:
    state: dict[str, Any] = {
        "lock": threading.Lock(),
        "active": 0,
        "peak": 0,
        "entered": [],
        "ended": [],
        "hold": hold,
    }
    rig = Rig(tmp_path, (names, ()), **kwargs)
    for name in rig.ports:
        rig.ports[name] = Concurrent(name, rig.calls, state)
    rig.tool = define_tool_task(
        {
            name: ToolRegistration(port, "fixture", "1", "safe")
            for name, port in rig.ports.items()
        },
        workspace_root=tmp_path,
    )
    return rig, state


def test_a_parallel_rounds_calls_overlap(session, tmp_path):
    # Every call waits until all three are inside their tools: the round
    # completes only when they run at the same time.
    barrier = threading.Barrier(3, timeout=WAIT)
    rig, state = concurrent_rig(
        tmp_path, ("read", "bash", "edit"), lambda _: barrier.wait()
    )
    conversation, parent = rig.run(session)
    assert parent["state"]["outcome"]["status"] == "completed", parent
    assert state["peak"] == 3
    # Calls start in call order, one task each.
    assert state["entered"][0] == "call:0"
    assert sorted(state["entered"]) == ["call:0", "call:1", "call:2"]
    assert [m.content.value for _, m in results(session, conversation)] == [
        "actual:read",
        "actual:bash",
        "actual:edit",
    ]
    assert len(tool_rows(rig.scheduler)) == 3


def test_out_of_order_completions_keep_the_call_order_view(session, tmp_path):
    # The last call ends first, then the middle one, then the first.
    done = {f"call:{i}": threading.Event() for i in range(3)}
    entered = threading.Barrier(3, timeout=WAIT)

    def hold(call):
        entered.wait()
        later = {"call:0": "call:1", "call:1": "call:2"}.get(call)
        if later is not None:
            assert done[later].wait(WAIT)
            # Its result commit precedes this one's.
            time.sleep(0.05)

    def finish(call):
        done[call].set()

    rig, state = concurrent_rig(tmp_path, ("read", "bash", "edit"), hold)
    after = []

    def observe(call, result, api, context):
        after.append(call.name)
        finish({"read": "call:0", "bash": "call:1", "edit": "call:2"}[call.name])

    rig.registry.install(
        Extension("observer", hooks=(Hook("pi.tool", {"afterTool": observe}),))
    )
    conversation, parent = rig.run(session)
    assert parent["state"]["outcome"]["status"] == "completed", parent
    assert state["ended"] == ["call:2", "call:1", "call:0"]
    # afterTool runs in each call as it completes (Pi).
    assert after == ["edit", "bash", "read"]
    # The transcript holds the results in completion order ...
    assert [
        m.provider_correlation_id for _, m in transcript(session, conversation)
    ] == [
        "call:2",
        "call:1",
        "call:0",
    ]
    # ... and the round, the next request and the completed view read them
    # in call order.
    in_order = ["actual:read", "actual:bash", "actual:edit"]
    assert [m.content.value for _, m in results(session, conversation)] == in_order
    assert [content for _, content in sent(rig.wire, 1)] == in_order

    async def completed():
        watch = await observe_completed(session, conversation)
        try:
            return watch.snapshot
        finally:
            watch.stop()
            await watch.wait_closed()

    snapshot = asyncio.run(completed())
    values = [m.decode() for m in snapshot.messages]
    tool_results = [
        v.content.value for v in values if type(v) is AgentToolResultMessage
    ]
    assert tool_results == in_order
    (closed,) = snapshot.rounds
    ids = [row["id"] for row, _ in results(session, conversation)]
    assert list(closed.result_ids) == ids and ids != sorted(ids)


def test_a_round_runs_at_most_the_bound_at_once(session, tmp_path):
    calls = ROUND_CONCURRENCY + 2
    arrived = []
    first = threading.Barrier(ROUND_CONCURRENCY, timeout=WAIT)
    lock = threading.Lock()

    def hold(call):
        with lock:
            arrived.append(call)
            waits = len(arrived) <= ROUND_CONCURRENCY
        if waits:
            # The first eight are inside at once before any ends.
            first.wait()

    rig, state = concurrent_rig(tmp_path, ("read",) * calls, hold)
    conversation, parent = rig.run(session)
    assert parent["state"]["outcome"]["status"] == "completed", parent
    assert state["peak"] == ROUND_CONCURRENCY
    assert sorted(state["entered"]) == sorted(f"call:{i}" for i in range(calls))
    # Calls start in call order: the first eight before the other two.
    assert set(state["entered"][:ROUND_CONCURRENCY]) == {
        f"call:{i}" for i in range(ROUND_CONCURRENCY)
    }
    assert len(results(session, conversation)) == calls


def _blocked_rig(tmp_path, release):
    entered = threading.Barrier(4, timeout=WAIT)

    def hold(call):
        entered.wait()
        assert release.wait(WAIT)

    rig, state = concurrent_rig(tmp_path, ("read", "bash", "edit"), hold)
    return rig, state, entered


def _start(session, rig):
    conversation, task = rig.admit(session)
    scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=_agent(rig))
    runner = threading.Thread(
        target=lambda: run_idle(session, [], scheduler=scheduler), daemon=True
    )
    runner.start()
    return conversation, task, scheduler, runner


def _agent(rig):
    from generation_support import agent_of

    return agent_of([rig.generation, rig.tool])


def test_a_conversation_abort_ends_every_running_call(session, tmp_path):
    release = threading.Event()
    rig, state, entered = _blocked_rig(tmp_path, release)
    conversation, task, scheduler, runner = _start(session, rig)
    entered.wait()  # all three calls are inside their tools
    aborting = threading.Thread(
        target=lambda: asyncio.run(scheduler.aabort_conversation(conversation)),
        daemon=True,
    )
    aborting.start()
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        rows = tool_rows(scheduler)
        if all(r["abortRequested"] for r in rows):
            break
        time.sleep(0.01)
    release.set()
    aborting.join(WAIT)
    runner.join(WAIT)
    assert not aborting.is_alive() and not runner.is_alive()
    parent = record(scheduler, task)
    assert parent["state"]["outcome"]["status"] == "aborted", parent
    rows = tool_rows(scheduler)
    assert [r["state"]["outcome"]["status"] for r in rows] == ["aborted"] * 3
    # Each call ended once, and the round closed in call order without
    # another request.
    assert sorted(state["ended"]) == ["call:0", "call:1", "call:2"]
    found = results(session, conversation)
    assert [m.provider_correlation_id for _, m in found] == [
        "call:0",
        "call:1",
        "call:2",
    ]
    assert all(m.is_error for _, m in found)
    assert len(rig.wire.calls) == 1


def test_a_close_during_concurrent_calls_reopens_and_completes(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    db = str(tmp_path / "session.sqlite")
    release = threading.Event()
    rig, state, entered = _blocked_rig(tmp_path, release)
    first_calls = rig.calls
    session = Session(open_sqlite_storage(db, mode="create"))
    conversation, task, scheduler, runner = _start(session, rig)
    entered.wait()
    closing = threading.Thread(target=lambda: session.close(timeout=10), daemon=True)
    closing.start()
    time.sleep(0.1)
    release.set()  # the tools return; their sealed Session refuses the results
    closing.join(WAIT * 2)
    runner.join(WAIT)
    assert not closing.is_alive()
    session = Session(open_sqlite_storage(db, mode="open"))
    try:
        rig = Rig(tmp_path, ((),))
        rerun = run_idle(session, [rig.generation, rig.tool])
        parent = record(rerun, task)
        assert parent["state"]["outcome"]["status"] == "completed", parent
        # A safe call returned to pending by the close runs again under its
        # key, once; every call has one result, in call order.
        assert sorted(c[0] for c in rig.calls) == ["bash", "edit", "read"]
        assert [m.content.value for _, m in results(session, conversation)] == [
            "actual:read",
            "actual:bash",
            "actual:edit",
        ]
        assert {c[2] for c in rig.calls} == {c[2] for c in first_calls}
    finally:
        session.close(timeout=10)


# --- SIGKILL at every interleaving point -----------------------------------

CHILD = r"""
import sys
sys.path[:0] = [{tests!r}]
from pathlib import Path
from test_round_lane import kill_rig
kill_rig(Path({root!r}), {db!r}, {cut!r}, {count!r})
"""

NAMES = ("read", "bash", "edit")


def _die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")


class Effect(KeyedTool):
    """An unsafe tool that writes its effect, keyed, to a file per name."""

    def __init__(self, name, calls, root, hold=None, prepare=None):
        super().__init__(name, calls)
        self.root, self.hold, self.prepare = root, hold, prepare

    def prepare_arguments(self, raw):
        if self.prepare is not None:
            self.prepare(self.definition.name)
        return super().prepare_arguments(raw)

    def invoke(self, request, context):
        result = super().invoke(request, context)
        with open(self.root / ("effects-" + request.tool_name), "a") as out:
            out.write(context.call_key + "\n")
        if self.hold is not None:
            self.hold(request.provider_correlation_id)
        return result


def effect_rig(root, rounds, names, hold=None, prepare=None) -> Rig:
    rig = Rig(root, rounds)
    for name in names:
        rig.ports[name] = Effect(name, rig.calls, root, hold, prepare)
    rig.tool = define_tool_task(
        {
            name: ToolRegistration(port, "fixture", "1", "unsafe")
            for name, port in rig.ports.items()
        },
        workspace_root=root,
    )
    return rig


def kill_rig(root: Path, db: str, cut: str, count: int) -> None:
    """Run a parallel round of ``count`` calls; SIGKILL at ``cut``."""
    from pipy_harness.native.durable import generation

    names = NAMES[:count]
    session = Session(open_sqlite_storage(db, mode="open"))
    hold = prepare = None
    if cut == "before-start":
        # Every call is reserved and in its call phase; none recorded intent.
        barrier = threading.Barrier(count, action=_die, timeout=WAIT)
        prepare = lambda _: barrier.wait()  # noqa: E731
    elif cut == "all-running":
        # Every call applied its effect; none committed its result.
        barrier = threading.Barrier(count, action=_die, timeout=WAIT)
        hold = lambda _: barrier.wait()  # noqa: E731
    elif cut == "one-committed":
        # The first call's result is committed; the others applied their
        # effects and wait for it.
        def hold(call):
            if call == "call:0":
                return
            deadline = time.monotonic() + WAIT
            while time.monotonic() < deadline:
                rows = session.commit(
                    lambda tx: [
                        t.to_tree()
                        for t in tx.scan_tasks(
                            TaskQuery({"kind": "pi.tool"}), 100
                        ).items
                    ]
                )
                if any(
                    t["kind"] == "pi.tool"
                    and t["input"]["callId"] == "call:0"
                    and t["state"]["status"] == "terminal"
                    for t in rows
                ):
                    _die()
                time.sleep(0.01)
            raise AssertionError("the first call never committed")
    elif cut == "all-committed":
        # Every result is committed; the generation has not settled the
        # round.
        async def tools(self, record, runtime, context):
            _die()

        generation._Generation.tools = tools  # type: ignore[method-assign]
    rig = effect_rig(root, (names, ()), names, hold, prepare)
    try:
        run_idle(session, [rig.generation, rig.tool])
    finally:
        session.close(timeout=10)


def effects(root, name):
    path = root / ("effects-" + name)
    return path.read_text().splitlines() if path.exists() else []


EXPECTED = {
    # cut: (effects before the kill per call, result kind per call)
    "before-start": (0, "run"),
    "all-running": (1, "interrupted"),
    "all-committed": (1, "run"),
}


@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize(
    "cut", ["before-start", "all-running", "one-committed", "all-committed"]
)
def test_a_sigkill_at_every_interleaving_reopens_to_one_outcome(
    tmp_path, monkeypatch, cut, count
):
    isolated(monkeypatch, tmp_path)
    names = NAMES[:count]
    db = str(tmp_path / "session.sqlite")
    rig = effect_rig(tmp_path, (names, ()), names)
    session = Session(open_sqlite_storage(db, mode="create"))
    try:
        conversation, task = rig.admit(session)
    finally:
        session.close(timeout=10)
    tests = str(Path(__file__).parent)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD.format(tests=tests, root=str(tmp_path), db=db, cut=cut, count=count),
        ],
        env={**os.environ},
        timeout=60,
        capture_output=True,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()[-2000:]
    before = {name: effects(tmp_path, name) for name in names}
    if cut == "one-committed":
        # The first call committed; every other call applied its effect.
        expected_before = [1] * count
        kinds = ["run"] + ["interrupted"] * (count - 1)
    else:
        applied, kind = EXPECTED[cut]
        expected_before = [applied] * count
        kinds = [kind] * count
    assert [len(before[name]) for name in names] == expected_before

    def reopen():
        session = Session(open_sqlite_storage(db, mode="open"))
        try:
            # The first request was answered before the kill.
            rig = effect_rig(tmp_path, ((),), names)
            scheduler = run_idle(session, [rig.generation, rig.tool])
            parent = record(scheduler, task)
            found = [
                (m.provider_correlation_id, m.content.value, m.is_error)
                for _, m in results(session, conversation)
            ]
            rows = [
                (r["input"]["callId"], r["state"]["outcome"]["status"])
                for r in tool_rows(scheduler)
            ]
            return parent, found, rows, len(rig.wire.calls)
        finally:
            session.close(timeout=10)

    parent, found, rows, requests = reopen()
    assert parent["state"]["outcome"]["status"] == "completed", parent
    assert requests == 1  # the round's answer
    assert [call for call, _, _ in found] == [f"call:{i}" for i in range(count)]
    for (call, text, error), name, kind in zip(found, names, kinds, strict=True):
        if kind == "run":
            assert (text, error) == ("actual:" + name, False), call
        else:
            # An unsafe call cut after its effect is never run again.
            assert error and "interrupted" in text, (call, text)
    after = {name: effects(tmp_path, name) for name in names}
    # Each effect at most once: a committed or interrupted call never runs
    # again, a call cut before its intent runs once.
    assert [len(after[name]) for name in names] == [1] * count
    assert all(len(set(after[name])) == 1 for name in names)
    # A second reopen reads the same stored outcome and runs nothing.
    again, found_again, rows_again, requests_again = reopen()
    assert again["state"] == parent["state"]
    assert found_again == found and rows_again == rows and requests_again == 0
    assert {name: effects(tmp_path, name) for name in names} == after


def test_a_held_call_keeps_its_siblings_running(tmp_path):
    """A call held for an operator does not stop the round's other calls:
    they run beside it and keep their results, and the retried call closes
    the round, whose next request answers both calls in call order."""
    import json
    import sqlite3
    from contextlib import closing

    from test_product_session import profile, tools
    from tool_support import CountedWire, InfrastructureFailureFirst, calls_of, counts

    from pipy_harness.sdk import create_durable_product_session

    registry = tools(tmp_path, port_type=InfrastructureFailureFirst)

    async def scenario():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            await product.submit("input")
            assert (await product.resume()).status == "held"
            # The sibling ran beside the held call, once; no request yet.
            assert calls_of(tmp_path, "keyed") == calls_of(tmp_path, "later") == 1
            assert counts(tmp_path)["providers"] == 1
            (held,) = [
                t for t in (await product.inspect()).tasks if t.phase == "blocked"
            ]
            await product.authorize_retry(held.task_id, nonce="a" * 32)
            finished = await product.resume()
            assert finished.inspection.outcome == "completed"
        # Only the held call ran again.
        assert calls_of(tmp_path, "keyed") == 2 and calls_of(tmp_path, "later") == 1
        with closing(sqlite3.connect(tmp_path / "effects.sqlite")) as db:
            bodies = [
                json.loads(b) for (b,) in db.execute("SELECT body FROM providers")
            ]
        assert len(bodies) == 2
        messages = bodies[-1]["messages"]
        assistant = [m for m in messages if m["role"] == "assistant"][-1]
        assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == [
            call["id"] for call in assistant["tool_calls"]
        ]

    asyncio.run(asyncio.wait_for(scenario(), 20))
