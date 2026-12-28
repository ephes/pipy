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
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from de17_clock import Clock
from generation_support import JsonResponse, Wire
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

from pipy_harness.native.agent.content import TextContent
from pipy_harness.native.agent.messages import AgentToolResultMessage
from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome
from pipy_harness.native.durable import round_lane
from pipy_harness.native.durable.completed_projection import observe_completed
from pipy_harness.native.durable.generation import unique_call_ids
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.resolution_values import ResolutionError
from pipy_harness.native.durable.round_lane import ROUND_CONCURRENCY
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.models import ProviderResult, ProviderToolCall
from pipy_harness.status import HarnessStatus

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


def _after_first(session: Session, count: int):
    """The ``one-committed`` hold: the first call's result is committed;
    the others applied their effects and wait for it. The kill waits until
    every later call is inside its hold (after its effect write)."""
    holding: set[str] = set()
    lock = threading.Lock()

    def first_terminal() -> bool:
        rows: list[Any] = session.commit(
            lambda tx: [
                t.to_tree()
                for t in tx.scan_tasks(TaskQuery({"kind": "pi.tool"}), 100).items
            ]
        )
        return any(
            t["input"]["callId"] == "call:0" and t["state"]["status"] == "terminal"
            for t in rows
        )

    def hold(call):
        if call == "call:0":
            return
        with lock:
            holding.add(call)
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            with lock:
                ready = len(holding) == count - 1
            if ready and first_terminal():
                _die()
            time.sleep(0.01)
        raise AssertionError("the first call never committed")

    return hold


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
        hold = _after_first(session, count)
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


def test_a_later_calls_nested_calls_show_while_an_earlier_call_runs():
    # Review round 1: the live view holds a later call behind an earlier
    # one's result, but a nested call of the later call ends with its
    # caller and a replay has none. The later call shows with its first
    # nested call, and stays shown.
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.events import (
        NestedToolCallStarted,
        ToolCallStarted,
        ToolCallUpdated,
    )
    from pipy_harness.native.agent.messages import AgentToolCall
    from pipy_harness.native.durable.codec import OwnedJson
    from pipy_harness.native.durable.completed_values import CompletedSnapshot
    from pipy_harness.native.durable.event_projection import (
        CommittedEventProjection,
    )
    from pipy_harness.native.durable.live_tools import (
        NestedToolSlot,
        ToolProgress,
        ToolSlot,
    )

    events: list[Any] = []

    class Sink:
        def emit(self, event):
            events.append(event)

    projection = CommittedEventProjection(1, Sink(), live=True)
    turns = {
        f"call:{i}": (1, AgentToolCall(f"call:{i}", "read", ProductContent("{}")))
        for i in range(2)
    }

    def snapshot(later, nested=()):
        tools = (ToolSlot(5, "call:0", "read", "running", task_id=10), later)
        return CompletedSnapshot(
            1, 1, 1, (), (), (), None, tools=tools, nested_tools=nested
        )

    nested = NestedToolSlot(
        "call:1/1", "read", "running", "call:1", 11, 20, OwnedJson({})
    )
    running = ToolSlot(5, "call:1", "read", "running", task_id=11)
    projection._follow(snapshot(running, (nested,)), turns, [])
    assert [type(e) for e in events] == [
        ToolCallStarted,
        ToolCallStarted,
        NestedToolCallStarted,
    ]
    # Its nested call ended: its progress still shows.
    progress = ToolProgress("out", 0, 0, None, OwnedJson({}))
    projection._follow(snapshot(replace(running, progress=progress)), turns, [])
    assert type(events[-1]) is ToolCallUpdated
    assert events[-1].call.provider_correlation_id == "call:1"


OTHER_TASK = "other conversation's task"
SECOND_TASK = "second conversation's task"


class AskWire(Wire):
    """The round's tool calls, then its answer; ``asked`` is set by the
    request of the conversation the watcher waits for (the second one with
    ``lanes``)."""

    def __init__(self, asked, lanes, names):
        super().__init__()
        self.asked, self.lanes, self.names = asked, lanes, names

    def post_json(self, url, **kwargs):
        import json

        messages = kwargs["body"]["messages"]
        if any(SECOND_TASK in json.dumps(m) for m in messages):
            self.asked.set()
            self.tool_calls = ()
        elif any(OTHER_TASK in json.dumps(m) for m in messages):
            if not self.lanes:
                self.asked.set()
            self.tool_calls = ()
        else:
            answered = any(m["role"] == "tool" for m in messages)
            self.tool_calls = () if answered else self.names
        return super().post_json(url, **kwargs)


class Waiting:
    """A model tool running ``plan(api)`` (``asker``) or ``plan()``."""

    def __init__(self, name, plan):
        from pipy_harness.native.tools.base import ToolDefinition

        self.definition = ToolDefinition(
            name, name, {"type": "object", "properties": {"x": {"type": "integer"}}}
        )
        self.plan = plan

    def invoke(self, request, context):
        from pipy_harness.native.tools.base import ToolExecutionResult

        return ToolExecutionResult(
            request.tool_request_id,
            self.plan(context.api),
            provider_correlation_id=request.provider_correlation_id,
        )


@pytest.mark.parametrize("lanes", [False, True])
@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_parked_call_frees_the_main_drain_for_its_siblings_wait(
    tmp_path, monkeypatch, backend, lanes
):
    # Review round 1: one call of the round waits for an answer in an
    # ownerless conversation, which only the main drain runs (DE31j); its
    # sibling waits until that conversation's request is under way. The
    # lane leaves the main drain as soon as a call parks. Review round 2
    # (``lanes``): with a bound of 2, the first lane leaves the main drain
    # when its first call parks; the watcher starts in a second lane, and
    # only then does the first lane's other call (``relay``) park on a
    # second ownerless conversation, whose request the watcher waits for.
    # The second lane leaves the main drain too.
    from dataclasses import replace as replaced

    from generation_support import admit, definition, seed
    from test_tool_conversations import MODEL, drain, history

    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.durable.agent import configure
    from pipy_harness.native.durable.conversations import Conversations
    from pipy_harness.native.durable.memory import MemoryStorage

    isolated(monkeypatch, tmp_path)
    storage = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "s.sqlite"), mode="create")
    )
    session = Session(storage)
    Conversations(session)
    asked = threading.Event()
    seen: dict[str, str] = {}

    def ownerless():
        found = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        session.commit(lambda tx: configure(tx, found, MODEL))
        return found

    other, second = ownerless(), ownerless()

    def ask(api, name, cid, content):
        handle = api.conversation(cid)
        settled = handle.submit({"type": "input", "content": content}).wait()
        seen[name] = settled["status"]
        return settled["status"]

    def asker(api):
        return ask(api, "asker", other, OTHER_TASK)

    watching = threading.Event()

    def watcher(_api):
        watching.set()
        seen["watcher"] = "asked" if asked.wait(WAIT) else "timeout"
        return seen["watcher"]

    def relay(api):
        if not watching.wait(WAIT):
            seen["relay"] = "timeout"
            return "timeout"
        return ask(api, "relay", second, SECOND_TASK)

    plans = {"asker": asker, "relay": relay, "watcher": watcher}
    if lanes:
        monkeypatch.setattr(round_lane, "ROUND_CONCURRENCY", 2)
    else:
        del plans["relay"]
    ports = {name: Waiting(name, plan) for name, plan in plans.items()}
    tool = define_tool_task(
        {
            name: ToolRegistration(port, f"fixture.{name}", "1", "safe")
            for name, port in ports.items()
        },
        workspace_root=tmp_path,
    )
    wire = AskWire(asked, lanes, tuple(ports))
    generation = definition(tmp_path, wire)
    snapshot = snapshot_provider_request(
        replaced(
            seed(tmp_path).request,
            available_tools=tuple(p.definition for p in ports.values()),
        )
    )
    conversation, _source, _task = admit(session, generation, snapshot)
    session.commit(lambda tx: configure(tx, conversation, MODEL))
    try:
        drain(session, [generation, tool])
        expected = {"watcher": "asked", "asker": "done"}
        assert seen == ({**expected, "relay": "done"} if lanes else expected)
        entries, _rows = history(session, storage, conversation)
        assert entries[-1]["kind"] == "pi.assistant"
        assert len(wire.calls) == (4 if lanes else 3)
    finally:
        session.close(timeout=10)


class Timers(Clock):
    def __init__(self):
        super().__init__(1000)
        self.armed: queue.Queue[Any] = queue.Queue()

    def set_timer(self, cb, delay):
        handle = self.arm(delay, cb)
        self.armed.put(handle)
        return handle.disarm


def sleeping_round(session, root, parent=None):
    """A round whose first call sleeps until 1500 once, while the second
    waits (up to ``WAIT``) for the first one to run again; ``parent`` is
    the stored generation of a reopened store."""
    from generation_support import admit as admit_generation
    from tool_support import definitions

    generation, tool, snapshot = definitions(root)
    if parent is None:
        _, _, parent = admit_generation(session, generation, snapshot)
    call = tool.phases["call"]
    woke = asyncio.Event()
    seen: dict[str, str] = {}

    async def delayed(row, runtime, ctx):
        if row["input"]["callId"] == "call:0":
            if runtime.now() < 1500:
                await runtime.sleep_until(1500, row["state"]["checkpoint"])
                return
            woke.set()
        else:
            try:
                await asyncio.wait_for(woke.wait(), WAIT)
                seen["call:1"] = "woke"
            except TimeoutError:
                seen["call:1"] = "timeout"
        await call(row, runtime, ctx)

    tool = replace(tool, phases={**tool.phases, "call": delayed})
    return parent, generation, tool, seen


def test_a_sleeping_call_rejoins_its_running_round(session, tmp_path):
    # Review round 1: the lane arms the next sleep deadline and wakes on it.
    # The first call sleeps; the second runs until the first one ran again.
    from tool_support import counts

    clock = Timers()
    parent, generation, tool, seen = sleeping_round(session, tmp_path)
    scheduler = TaskScheduler(
        session, [generation, tool], now=lambda: clock.now, set_timer=clock.set_timer
    )
    scheduler.open()
    scheduler.resume()
    timer = clock.armed.get(timeout=WAIT - 1)
    assert timer.at == 1500
    clock.advance_to(1500)
    timer.late_fire()
    outcome = asyncio.run(asyncio.wait_for(scheduler.await_task(parent), 10))
    assert outcome.to_tree()["state"]["outcome"]["status"] == "completed"
    assert seen == {"call:1": "woke"}
    assert counts(tmp_path)["applications"] == 2


def test_an_early_host_alarm_during_a_round_is_offered_again(session, tmp_path):
    # Review round 2: a host owns the alarm (``on_wake``). Its alarm fires
    # early while the round's other call runs: the scheduler offers the
    # deadline again during the round, not only after it.
    from tool_support import counts

    clock = Timers()
    offers: queue.Queue[Any] = queue.Queue()
    parent, generation, tool, seen = sleeping_round(session, tmp_path)
    scheduler = TaskScheduler(
        session,
        [generation, tool],
        now=lambda: clock.now,
        set_timer=clock.set_timer,
        on_wake=lambda wake: offers.put(wake.copy()),
    )

    def alarm(timeout):
        deadline = time.monotonic() + timeout
        while True:
            wake = offers.get(timeout=max(0.01, deadline - time.monotonic()))
            if wake.get("at") == 1500:
                return wake

    scheduler.open()
    scheduler.resume()
    alarm(WAIT - 1)
    clock.advance_to(1499)
    scheduler.resume()  # The host's one-shot alarm fired early.
    assert alarm(WAIT - 2)["active"] is True  # offered again during the round
    clock.advance_to(1500)
    scheduler.resume()
    outcome = asyncio.run(asyncio.wait_for(scheduler.await_task(parent), 10))
    assert outcome.to_tree()["state"]["outcome"]["status"] == "completed"
    assert seen == {"call:1": "woke"}
    assert counts(tmp_path)["applications"] == 2


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_retry_during_the_round_joins_its_running_siblings(
    tmp_path, monkeypatch, backend
):
    # Review round 2: an operator's retry replaces the held call with a new
    # task while a sibling runs; the lane starts it, and the sibling that
    # waits for it ends.
    from test_resolution import make_definitions
    from tool_support import InfrastructureFailureFirst, calls_of

    from pipy_harness.native.durable import tool_execution
    from pipy_harness.native.durable.generation_transport import owned_call
    from pipy_harness.native.durable.memory import MemoryStorage

    isolated(monkeypatch, tmp_path)
    seen: dict[str, str] = {}
    # The blocked row is committed before its run retires (the run still
    # holds its slot, ``test_resolution_races``): hold the run there, so the
    # operator's first retry deterministically meets that window.
    entered, release = threading.Event(), threading.Event()
    # The sibling inside its tool commits nothing more until the retry, so
    # the operator's target (which reads the whole round) stays current.
    waiting = threading.Event()
    block = tool_execution._Tool.block

    async def held_block(self, runtime, *args):
        await block(self, runtime, *args)
        entered.set()
        await owned_call(lambda: release.wait(WAIT))

    monkeypatch.setattr(tool_execution._Tool, "block", held_block)

    class WaitsForRetry(InfrastructureFailureFirst):
        def invoke(self, request, context):
            if self.definition.name == "later":
                waiting.set()
                deadline = time.monotonic() + WAIT
                while calls_of(self.root, "keyed") < 2:
                    if time.monotonic() > deadline:
                        seen["later"] = "timeout"
                        break
                    time.sleep(0.01)
                else:
                    seen["later"] = "retried"
            return super().invoke(request, context)

    generation, tool, snapshot = make_definitions(tmp_path, port_type=WaitsForRetry)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    try:
        from generation_support import admit as admit_generation

        _cid, _, parent = admit_generation(session, generation, snapshot)
        scheduler = TaskScheduler(session, [generation, tool])
        scheduler.open()
        scheduler.resume()

        def rows():
            return [
                r.to_tree()
                for r in scheduler.inspect()
                if r.to_tree()["kind"] == "pi.tool"
            ]

        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            by_call = {r["input"]["callId"]: r for r in rows()}
            held, later = by_call.get("call:0"), by_call.get("call:1")
            if (
                held is not None
                and later is not None
                and held["state"]["status"] == "pending"
                and held["state"].get("checkpoint", {}).get("phase") == "blocked"
                and later["state"]["status"] == "running"
            ):
                break
            time.sleep(0.01)
        else:
            raise AssertionError(rows())
        assert entered.wait(WAIT) and waiting.wait(WAIT)
        # An operator who sees the blocked row while its run still holds the
        # slot gets ``busy`` (nothing written) and retries.
        with pytest.raises(ResolutionError) as error:
            scheduler.resolve(scheduler.resolution_target(held["id"]), nonce="5" * 32)
        assert error.value.code == "busy"
        release.set()
        retry_when_free(scheduler, held["id"], nonce="5" * 32)
        outcome = asyncio.run(asyncio.wait_for(scheduler.await_task(parent), 10))
        assert outcome.to_tree()["state"]["outcome"]["status"] == "completed"
        assert seen == {"later": "retried"}
        assert calls_of(tmp_path, "keyed") == 2 and calls_of(tmp_path, "later") == 1
    finally:
        release.set()
        session.close(timeout=10)


def retry_when_free(scheduler: TaskScheduler, task_id: int, *, nonce: str) -> Any:
    """An operator's retry of a blocked task: ``resolve`` refuses ``busy``
    while the run that committed the blocked row still holds its slot, so
    retry (with the same nonce) until it retired."""
    deadline = time.monotonic() + WAIT
    while True:
        try:
            target = scheduler.resolution_target(task_id)
            return scheduler.resolve(target, nonce=nonce)
        except ResolutionError as error:
            if error.code != "busy" or time.monotonic() > deadline:
                raise
        time.sleep(0.01)


@pytest.mark.parametrize("case", ["slash", "explicit-key"])
def test_a_later_call_shows_only_with_a_nested_start_of_its_own(case):
    # Review round 2: a nested call finds its top-level call through the
    # stored parent task links (a provider call ID may contain "/"), and a
    # nested call that writes no events (an explicit key) releases nothing.
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.events import (
        NestedToolCallStarted,
        ToolCallStarted,
    )
    from pipy_harness.native.agent.messages import AgentToolCall
    from pipy_harness.native.durable.codec import OwnedJson
    from pipy_harness.native.durable.completed_values import CompletedSnapshot
    from pipy_harness.native.durable.event_projection import (
        CommittedEventProjection,
    )
    from pipy_harness.native.durable.live_tools import NestedToolSlot, ToolSlot

    events: list[Any] = []

    class Sink:
        def emit(self, event):
            events.append(event)

    later = "group/call" if case == "slash" else "call:1"
    nested_id = f"{later}/1" if case == "slash" else f"{later}/explicit"
    turns = {
        call_id: (1, AgentToolCall(call_id, "read", ProductContent("{}")))
        for call_id in ("call:0", later)
    }
    tools = (
        ToolSlot(5, "call:0", "read", "running", task_id=10),
        ToolSlot(5, later, "read", "running", task_id=11),
    )
    nested = NestedToolSlot(nested_id, "read", "running", later, 11, 20, OwnedJson({}))
    projection = CommittedEventProjection(1, Sink(), live=True)
    projection._follow(
        CompletedSnapshot(
            1, 1, 1, (), (), (), None, tools=tools, nested_tools=(nested,)
        ),
        turns,
        [],
    )
    if case == "slash":
        assert [type(e) for e in events] == [
            ToolCallStarted,
            ToolCallStarted,
            NestedToolCallStarted,
        ]
    else:
        # Only the earlier call shows; the later one waits for its result.
        assert [(type(e), e.call.provider_correlation_id) for e in events] == [
            (ToolCallStarted, "call:0")
        ]


def test_an_early_host_alarm_that_starts_the_round_is_offered_again(
    tmp_path, monkeypatch
):
    # Review round 3: the early alarm's resume itself starts the pass that
    # runs the round (a reopened store: the first call sleeps, the second
    # is pending and waits for it). The lane offers the alarm again.
    from tool_support import counts

    from pipy_harness.native.durable import scheduler as scheduler_module

    # This fixture's sleep looks like a gate's, which a reopened session asks
    # again at once (B32); here the sleeper has to wait for its alarm.
    monkeypatch.setattr(scheduler_module, "wake_gates", lambda _scheduler: None)

    db = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(db, mode="create"))
    try:
        clock = Timers()
        parent, generation, tool, _ = sleeping_round(session, tmp_path)
        scheduler = TaskScheduler(
            session,
            [generation, tool],
            now=lambda: clock.now,
            set_timer=clock.set_timer,
        )
        scheduler.open()
        scheduler.resume()
        deadline = time.monotonic() + WAIT
        while {
            r.to_tree()["input"]["callId"]: r.to_tree()["state"]["status"]
            for r in scheduler.inspect()
            if r.to_tree()["kind"] == "pi.tool"
        } != {"call:0": "sleeping", "call:1": "running"}:
            assert time.monotonic() < deadline, scheduler.inspect()
            time.sleep(0.01)
    finally:
        session.close(timeout=10)  # the running call returns to pending

    session = Session(open_sqlite_storage(db, mode="open"))
    offers: queue.Queue[Any] = queue.Queue()
    _, generation, tool, seen = sleeping_round(session, tmp_path, parent)
    scheduler = TaskScheduler(
        session,
        [generation, tool],
        now=lambda: clock.now,
        set_timer=clock.set_timer,
        on_wake=lambda wake: offers.put(wake.copy()),
    )

    def alarm(timeout):
        deadline = time.monotonic() + timeout
        while True:
            wake = offers.get(timeout=max(0.01, deadline - time.monotonic()))
            if wake.get("at") == 1500:
                return wake

    try:
        scheduler.open()
        alarm(WAIT - 1)
        clock.advance_to(1499)
        scheduler.resume()  # The host's early alarm starts the pass.
        assert alarm(WAIT - 2)["active"] is True  # offered again in the round
        clock.advance_to(1500)
        scheduler.resume()
        outcome = asyncio.run(asyncio.wait_for(scheduler.await_task(parent), 10))
        assert outcome.to_tree()["state"]["outcome"]["status"] == "completed"
        assert seen == {"call:1": "woke"}
        assert counts(tmp_path)["applications"] == 2
    finally:
        session.close(timeout=10)


def test_an_answer_that_repeats_a_call_id_gets_unique_ones(session, tmp_path):
    """Each call's task and result are found by its ID. The repeated one
    ended the run and left the session unreadable."""
    rig = Rig(tmp_path, (("read", "bash", "edit"), ()))
    post = rig.wire.post_json

    def repeating(url, **kwargs):
        reply = json.loads(json.dumps(post(url, **kwargs).body))
        for choice in reply["choices"]:
            for call in choice["message"].get("tool_calls", ()):
                call["id"] = "same"
        return JsonResponse(200, reply)

    rig.wire.post_json = repeating
    conversation, parent = rig.run(session)
    assert parent["state"]["outcome"]["status"] == "completed", parent
    found = {
        m.provider_correlation_id: m.content.value
        for _, m in transcript(session, conversation)
    }
    assert found == {
        "same": "actual:read",
        "same_2": "actual:bash",
        "same_3": "actual:edit",
    }


@pytest.mark.parametrize(
    ("given", "unique"),
    [
        (("a", "b"), ("a", "b")),
        (("a", "a", "a"), ("a", "a_2", "a_3")),
        # An ID the answer uses elsewhere is not taken.
        (("a", "a", "a_2"), ("a", "a_3", "a_2")),
        (("a" * 256, "a" * 256), ("a" * 256, "a" * 254 + "_2")),
        # Responses IDs: the next request pairs a call by the first part.
        (("a|fc_1", "a|fc_2", "b|fc_3"), ("a|fc_1", "a_2", "b|fc_3")),
    ],
)
def test_unique_call_ids_keep_the_first_and_every_other_id(given, unique):
    calls = tuple(ProviderToolCall(id, "read", "{}") for id in given)
    now = datetime.now(timezone.utc)
    result = ProviderResult(
        HarnessStatus.SUCCEEDED,
        "fixture",
        "m",
        now,
        now,
        tool_calls=calls,
        content_blocks=(TextContent("text"), *calls),
    )
    renamed = unique_call_ids(ProviderTurnOutcome(result)).result
    assert renamed is not None
    assert tuple(c.provider_correlation_id for c in renamed.tool_calls) == unique
    # The ordered content names the same calls.
    assert renamed.content_blocks == (TextContent("text"), *renamed.tool_calls)
