"""DE31j: waits of a parked background run on its own or an ownerless
conversation.

Pi v1.5.0 (``scheduler.ts`` ``#invocations``) runs every reserved task side
by side, so a background task can wait for work in its own conversation or
in any ownerless one (``Submission.wait``, ``ConversationHandle.waitForIdle``,
``abortConversation``). Natively such a wait refused ``not_supported`` while
the invocation held the main slot (DE31c decision 15, DE31f decision 56).
A background invocation parks (DE31i) and the main drain runs that work
beside it. Over Memory and SQLite, with reopen and a SIGKILL cut (SQLite)
inside the request the main drain runs beside the parked run.
"""

from __future__ import annotations

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing

import pytest
from generation_support import Wire, definition
from task_migration_support import Rig
from test_conversation_drain import Flaky
from test_conversation_handles import ABORTED, DONE, history, reopen
from test_conversation_inputs import text_of
from test_product_session import isolated  # noqa: F401 - autouse fixture

from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.background_lane import parked
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.scheduler import InvocationEnded, TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tasks import define_task

MODEL = AgentChange(model=ModelRef("openai", "gpt-test"))
NO_RETRY = GenerationRetry(False, 0, 0)


async def cleanup(_row, runtime, _context):
    await runtime.commit(lambda _tx, _row: ABORTED)


def work(phase):
    return define_task(
        "waits.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    value.tmp = tmp_path
    value.session.commit(lambda tx: configure(tx, value.conversation, MODEL))
    try:
        yield value
    finally:
        value.close()


def ownerless(rig, model=True):
    cid = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    if model:
        rig.session.commit(lambda tx: configure(tx, cid, MODEL))
    return cid


def start(rig, phase, wire, *, background=True, **kwargs):
    task_def = work(phase)
    task = rig.session.commit(
        lambda tx: tx.create_task(
            task_def,
            None,
            ownership={"kind": "conversation"},
            conversation_id=rig.conversation,
            background=background,
        )
    )
    generation = definition(rig.tmp, wire, retry=kwargs.pop("retry", NO_RETRY))
    rig.scheduler = TaskScheduler(rig.session, [task_def, generation], **kwargs)
    rig.scheduler.open()
    return task


def run(rig, phase, wire, **kwargs):
    task = start(rig, phase, wire, **kwargs)
    record = asyncio.run(asyncio.wait_for(rig.scheduler.await_task(task), 20))
    return task, record.to_tree()["state"]


def runs(session, storage, cid):
    """Every generation task record of the conversation, terminal included."""

    def read():
        query = TaskQuery({"conversationId": cid, "kind": GENERATION_NAME})
        return [row.to_tree() for row in storage.scan_tasks(query, 100).items]

    return session.read_on_line(read)


def kinds(entries):
    return [entry["kind"] for entry in entries]


def parked_ids(scheduler):
    with scheduler._guard:
        return {invocation.task_id for invocation in parked(scheduler)}


def main_run(scheduler):
    with scheduler._guard:
        invocation = scheduler._invocation
    return None if invocation is None else invocation.task_id


async def refused(call):
    try:
        await call
    except DurableProductError as error:
        return error.code
    return "returned"


def held_beside(rig, task, wire):
    """Run until the provider request is in flight; record that it runs in
    the main slot while the task is parked, then release it."""
    scheduler = rig.scheduler
    seen = {}

    async def main():
        waiter = asyncio.ensure_future(scheduler.await_task(task))
        assert await asyncio.to_thread(wire.entered.wait, 10)
        current = main_run(scheduler)
        row = next(r.to_tree() for r in scheduler.inspect() if r.id == current)
        seen["main"] = row["kind"]
        seen["parked"] = task in parked_ids(scheduler)
        wire.release.set()
        return await asyncio.wait_for(waiter, 20)

    try:
        record = asyncio.run(main())
    finally:
        wire.release.set()
    return record.to_tree()["state"], seen


# -- waits on the task's own conversation ---------------------------------------


def test_a_parked_run_waits_for_an_input_in_its_own_conversation(rig):
    """A background task submits an input to its own conversation and waits
    for its answer, then for the conversation's idle: it parks, the main
    drain runs the conversation's generation beside it (the request in the
    main slot) and the wait settles ``done``; after reopen the history is
    the same."""
    seen = {}

    async def phase(_row, runtime, _context):
        own = await runtime.conversation(rig.conversation)
        submission = await own.submit(
            {"type": "input", "content": "own task", "requestId": "own"}
        )
        seen["settled"] = await submission.wait()
        await own.wait_for_idle()
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    wire.release.clear()
    task = start(rig, phase, wire)
    state, beside = held_beside(rig, task, wire)
    assert state == DONE
    assert beside == {"main": GENERATION_NAME, "parked": True}
    entries, rows = history(rig.session, rig.storage, rig.conversation)
    assert kinds(entries) == ["pi.user", "pi.assistant"]
    assert text_of(entries[1]) == "done" and len(wire.calls) == 1
    settled = seen["settled"]
    assert settled["status"] == "done" and settled["answer"] == entries[1]["id"]
    assert rows == {settled["id"]: settled}
    assert rig.session.failure is None
    session, storage = reopen(rig)
    try:
        assert history(session, storage, rig.conversation) == (entries, rows)
    finally:
        session.close(timeout=5)


def test_a_parked_run_waits_for_idle_of_its_own_conversation(rig):
    """An input the background task submits to its own conversation without
    waiting for it: the task's ``wait_for_idle`` parks it and returns once
    the main drain has answered the input."""
    seen = {}

    async def phase(_row, runtime, _context):
        own = await runtime.conversation(rig.conversation)
        await own.submit({"type": "input", "content": "own task"})
        await own.wait_for_idle()
        entries, _rows = await asyncio.to_thread(
            history, rig.session, rig.storage, rig.conversation
        )
        seen["kinds"] = kinds(entries)
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    _task, state = run(rig, phase, wire)
    assert state == DONE
    assert seen["kinds"] == ["pi.user", "pi.assistant"]
    assert len(wire.calls) == 1


# -- waits on an ownerless conversation -----------------------------------------


def test_a_parked_run_waits_on_an_ownerless_conversation(rig):
    """A background task waits for an input and a follow-up in another
    ownerless conversation (the second queued behind the first): both
    settle ``done`` on the main drain, and ``wait_for_idle`` returns."""
    other = ownerless(rig)
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(other)
        first = await handle.submit({"type": "input", "content": "first"})
        second = await handle.submit(
            {"type": "input", "content": "second", "whenBusy": "followUp"}
        )
        await handle.wait_for_idle()
        seen["settled"] = [(await s.wait())["status"] for s in (first, second)]
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    wire.release.clear()
    task = start(rig, phase, wire)
    state, beside = held_beside(rig, task, wire)
    assert state == DONE and beside == {"main": GENERATION_NAME, "parked": True}
    assert seen["settled"] == ["done", "done"]
    entries, _rows = history(rig.session, rig.storage, other)
    assert kinds(entries) == ["pi.user", "pi.assistant", "pi.user", "pi.assistant"]
    assert len(wire.calls) == 2
    session, storage = reopen(rig)
    try:
        assert kinds(history(session, storage, other)[0]) == kinds(entries)
    finally:
        session.close(timeout=5)


@pytest.mark.parametrize("target", ["own", "ownerless"])
def test_a_parked_run_aborts_ordinary_work_of_a_conversation(rig, target):
    """Pi ``abortConversation`` from a background task: an ordinary task of
    its own or of an ownerless conversation is marked in the task's commit,
    the main drain runs its abort handler beside the parked task, and the
    abort returns once the conversation is idle. The marked task's phase
    never runs."""
    cid = rig.conversation if target == "own" else ownerless(rig, model=False)
    seen = {"ran": []}

    async def phase(row, runtime, _context):
        if row["input"] == "victim":
            seen["ran"].append(row["id"])
            await runtime.commit(lambda _tx, _row: DONE)
            return
        await (await runtime.conversation(cid)).abort()
        seen["aborted"] = True
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = work(phase)

    def create(tx):
        waiter = tx.create_task(
            task_def,
            "waiter",
            ownership={"kind": "conversation"},
            conversation_id=rig.conversation,
            background=True,
        )
        victim = tx.create_task(
            task_def, "victim", ownership={"kind": "conversation"}, conversation_id=cid
        )
        return waiter, victim

    task, victim = rig.session.commit(create)
    wire = Wire()
    rig.scheduler = TaskScheduler(
        rig.session, [task_def, definition(rig.tmp, wire, retry=NO_RETRY)]
    )
    rig.scheduler.open()
    record = asyncio.run(asyncio.wait_for(rig.scheduler.await_task(task), 20))
    assert record.to_tree()["state"] == DONE
    assert seen == {"ran": [], "aborted": True}
    assert rig.record(victim)["state"] == ABORTED
    assert rig.session.failure is None
    session, storage = reopen(rig)
    try:
        states = session.read_on_line(
            lambda: [storage.task(id).to_tree()["state"] for id in (task, victim)]
        )
        assert states == [DONE, ABORTED]
    finally:
        session.close(timeout=5)


def test_a_parked_run_cannot_abort_an_ownerless_generation(rig):
    """As the host's abort (DE31h decision 44): a generation of an ownerless
    conversation has no cleanup authority from a plain mark, so the
    background task's abort refuses ``not_supported`` and marks nothing;
    its wait for the input then parks and the main drain answers it."""
    other = ownerless(rig)
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(other)
        submission = await handle.submit({"type": "input", "content": "keep"})
        seen["refused"] = await refused(handle.abort())
        seen["settled"] = (await submission.wait())["status"]
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    _task, state = run(rig, phase, wire)
    assert state == DONE
    assert seen == {"refused": "not_supported", "settled": "done"}
    (generation,) = runs(rig.session, rig.storage, other)
    assert generation["abortRequested"] is False
    assert generation["state"]["outcome"]["status"] == "completed"
    assert len(wire.calls) == 1


def test_a_background_abort_of_its_own_conversation_reaches_the_task(rig):
    """``abort(background=True)`` of the task's own conversation reaches
    the background task itself (Pi marks every task the walk reaches): its
    invocation ends and its abort handler runs."""
    seen = {}

    async def phase(_row, runtime, _context):
        own = await runtime.conversation(rig.conversation)
        try:
            await own.abort(background=True)
        except InvocationEnded as error:
            seen["error"] = error
            raise

    wire = Wire()
    _task, state = run(rig, phase, wire)
    assert state == ABORTED
    assert isinstance(seen["error"], InvocationEnded)
    assert wire.calls == [] and rig.session.failure is None


# -- a pause while a run is parked beside the main drain --------------------------


@pytest.mark.parametrize("held", ["request", "backoff"])
def test_a_pause_drains_the_work_a_parked_run_waits_for(rig, held):
    """``apause()`` (which the product calls before every admission) while a
    background task waits beside the main drain for its own conversation's
    answer: a pause retains the work an admitted invocation needs, so the
    paused main drain still runs the awaited request (or wakes the run
    sleeping for its retry backoff), the wait settles, the task completes
    and the pause returns; after ``resume`` nothing else is pending."""
    seen = {}

    async def phase(_row, runtime, _context):
        own = await runtime.conversation(rig.conversation)
        submission = await own.submit({"type": "input", "content": "own task"})
        seen["settled"] = (await submission.wait())["status"]
        await runtime.commit(lambda _tx, _row: DONE)

    if held == "request":
        wire, retry = Wire(), NO_RETRY
        wire.release.clear()
    else:
        wire, retry = Flaky(status=503), GenerationRetry(True, 1, 300)
    task = start(rig, phase, wire, retry=retry)
    scheduler = rig.scheduler

    def sleeping():
        return any(
            r.to_tree()["kind"] == GENERATION_NAME
            and r.to_tree()["state"]["status"] == "sleeping"
            for r in scheduler.inspect()
        )

    async def main():
        waiter = asyncio.ensure_future(scheduler.await_task(task))
        if held == "request":
            assert await asyncio.to_thread(wire.entered.wait, 10)
        else:
            # The failed first request (``Flaky`` answers it without
            # ``entered``) puts the run to sleep for its backoff.
            deadline = asyncio.get_running_loop().time() + 10
            while not sleeping():
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(0.01)
        assert task in parked_ids(scheduler)
        pause = asyncio.ensure_future(scheduler.apause())
        await asyncio.sleep(0.05)
        wire.release.set()
        await asyncio.wait_for(pause, 10)
        seen["after pause"] = (await asyncio.to_thread(rig.record, task))["state"]
        record = await asyncio.wait_for(waiter, 10)
        scheduler.resume()
        await asyncio.wait_for(scheduler.await_idle(rig.conversation), 10)
        return record

    try:
        record = asyncio.run(main())
    finally:
        wire.release.set()
    assert record.to_tree()["state"] == DONE
    assert seen == {"settled": "done", "after pause": DONE}
    assert len(wire.calls) == (1 if held == "request" else 2)
    assert rig.session.failure is None


def test_a_pause_faults_a_cut_off_task_a_parked_run_waits_for(rig):
    """A task of the parked task's own conversation at its restart limit:
    a pause that arrives before the background task parks still lets the
    main drain fault it (the cut-off), so the wait for idle returns, the
    task completes and the pause returns (review round 2)."""
    started, gate = threading.Event(), threading.Event()
    seen = {}

    async def phase(row, runtime, _context):
        if row["input"] == "cut":
            seen["cut ran"] = True
            await runtime.commit(lambda _tx, _row: DONE)
            return
        started.set()
        assert await asyncio.to_thread(gate.wait, 10)
        await (await runtime.conversation(rig.conversation)).wait_for_idle()
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = work(phase)

    def create(tx):
        waiter = tx.create_task(
            task_def,
            "waiter",
            ownership={"kind": "conversation"},
            conversation_id=rig.conversation,
            background=True,
        )
        cut = tx.create_task(
            task_def,
            "cut",
            ownership={"kind": "conversation"},
            conversation_id=rig.conversation,
        )
        return waiter, cut

    task, cut = rig.session.commit(create)
    rig.change(cut, lambda row: row.update(restarts=3))
    rig.scheduler = scheduler = TaskScheduler(
        rig.session,
        [task_def, definition(rig.tmp, Wire(), retry=NO_RETRY)],
        restart_limit=3,
    )
    scheduler.open()

    async def main():
        waiter = asyncio.ensure_future(scheduler.await_task(task))
        assert await asyncio.to_thread(started.wait, 10)
        pause = asyncio.ensure_future(scheduler.apause())
        await asyncio.sleep(0.05)
        gate.set()
        await asyncio.wait_for(pause, 10)
        record = await asyncio.wait_for(waiter, 10)
        scheduler.resume()
        return record

    try:
        record = asyncio.run(main())
    finally:
        gate.set()
    assert record.to_tree()["state"] == DONE
    assert "cut ran" not in seen
    faulted = rig.record(cut)
    assert faulted["state"]["outcome"]["status"] == "faulted"
    assert faulted["state"]["outcome"]["error"]["detail"] == {"reason": "restart_limit"}


# -- what still refuses ----------------------------------------------------------


def test_waits_the_main_drain_cannot_serve_still_refuse(rig):
    """A foreground task's wait on its own conversation refuses
    ``not_supported`` (its scope holds the task itself; DE31k serves its
    waits on an ownerless conversation, ``test_main_invocations.py``), and
    so does its abort of an ownerless conversation's generation (decision
    73), which marks nothing. A background task's wait on a conversation
    another conversation's task owns refuses too, and does not park."""
    other = ownerless(rig)
    seen = {}

    async def phase(_row, runtime, _context):
        busy = await runtime.conversation(other)
        own = await runtime.conversation(rig.conversation)
        await own.submit({"type": "input", "content": "own"})
        await busy.submit({"type": "input", "content": "elsewhere"})
        seen["refused"] = (
            await refused(own.wait_for_idle()),
            await refused(busy.abort()),
        )
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    _task, state = run(rig, phase, wire, background=False)
    assert state == DONE
    assert seen["refused"] == ("not_supported",) * 2
    # The refused abort marked nothing.
    (generation,) = runs(rig.session, rig.storage, other)
    assert generation["abortRequested"] is False


def test_a_background_wait_on_a_foreign_owned_conversation_refuses(rig):
    """A conversation owned by a task of another ownerless conversation is
    neither the task's own, nor ownerless, nor below its own: a busy wait
    there refuses ``not_supported`` without parking the task."""
    elsewhere = ownerless(rig, model=False)
    seen = {}

    async def phase(row, runtime, _context):
        if row["input"] == "holder":
            await runtime.commit(lambda _tx, _row: DONE)
            return
        handle = await runtime.conversation(foreign)
        await handle.submit({"type": "input", "content": "elsewhere"})
        seen["refused"] = await refused(handle.wait_for_idle())
        seen["parked"] = bool(parked_ids(rig.scheduler))
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = work(phase)

    def create(tx):
        holder = tx.create_task(
            task_def,
            "holder",
            ownership={"kind": "conversation"},
            conversation_id=elsewhere,
        )
        child = tx.create_conversation({"kind": "task", "taskId": holder}).id
        configure(tx, child, MODEL)
        waiter = tx.create_task(
            task_def,
            "waiter",
            ownership={"kind": "conversation"},
            conversation_id=rig.conversation,
            background=True,
        )
        return child, waiter

    foreign, task = rig.session.commit(create)
    wire = Wire()
    rig.scheduler = TaskScheduler(
        rig.session, [task_def, definition(rig.tmp, wire, retry=NO_RETRY)]
    )
    rig.scheduler.open()
    record = asyncio.run(asyncio.wait_for(rig.scheduler.await_task(task), 20))
    assert record.to_tree()["state"] == DONE
    assert seen == {"refused": "not_supported", "parked": False}


# -- process death beside the parked run ------------------------------------------

KILL_BESIDE = r"""
import os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from generation_support import Wire, definition
from pathlib import Path
from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.tasks import define_task
path = sys.argv[1]
session = Session(open_sqlite_storage(path, mode="create"))
own = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
session.commit(lambda tx: configure(tx, own, AgentChange(model=ModelRef("openai", "gpt-test"))))

class Killing(Wire):
    def post_json(self, url, **kwargs):
        # The request runs in the main slot while the task is parked.
        scheduler = holder["scheduler"]
        with scheduler._guard:
            assert scheduler._owned_invocations, "the waiting task is not parked"
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

async def abort(*args):
    raise AssertionError("abort must not dispatch")

async def phase(task, runtime, context):
    handle = await runtime.conversation(task["conversationId"])
    submission = await handle.submit({"type": "input", "content": "work", "requestId": "stable"})
    await submission.wait()
    raise AssertionError("answered before the kill")

definition_ = define_task("waits.work", 1, lambda _: {"phase": "start"}, {"start": phase}, abort)
session.commit(lambda tx: tx.create_task(definition_, None, ownership={"kind": "conversation"}, conversation_id=own, background=True))
holder = {}
generation = definition(Path(path).parent, Killing(), retry=GenerationRetry(False, 0, 0))
holder["scheduler"] = scheduler = TaskScheduler(session, [definition_, generation])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        storage = session._owner.storage
        (task,) = session.read_on_line(
            lambda: [
                r.to_tree()
                for r in storage.scan_tasks(TaskQuery({"kind": "waits.work"}), 10).items
            ]
        )
        cid = task["conversationId"]
        entries, rows = history(session, storage, cid)
        return (
            task["state"],
            kinds(entries),
            [(r["status"], r.get("requestId")) for r in rows.values()],
            [g["state"]["status"] for g in runs(session, storage, cid)],
            task["id"],
            cid,
        )
    finally:
        session.close(timeout=5)


def test_process_death_beside_a_parked_run_resubmits_once(tmp_path):
    """SIGKILL inside the provider request the main drain runs beside the
    parked task (SQLite; the hook blocks after the kill). Two reopens read
    the same state: the task ``running`` at its phase, one placed input and
    its generation ``running``. After the restart the task's keyed submit
    returns the same submission, the retried generation answers once and
    the task completes."""
    path = tmp_path / "waits.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", KILL_BESIDE, str(path), os.path.dirname(__file__)],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    first = read_cut(path)
    assert read_cut(path) == first
    state, entry_kinds, rows, runs, task, cid = first
    assert state == {"status": "running", "checkpoint": {"phase": "start"}}
    assert entry_kinds == ["pi.user"]
    assert rows == [("placed", "stable")]
    assert runs == ["running"]

    seen = {}

    async def phase(row, runtime, _context):
        handle = await runtime.conversation(row["conversationId"])
        draft = {"type": "input", "content": "work", "requestId": "stable"}
        seen["settled"] = await (await handle.submit(draft)).wait()
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = define_task(
        "waits.work",
        1,
        lambda _: pytest.fail("reinitialized"),
        {"start": phase},
        cleanup,
    )
    wire = Wire()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        retry = GenerationRetry(True, 1, 1)
        scheduler = TaskScheduler(
            session, [task_def, definition(tmp_path, wire, retry=retry)]
        )
        scheduler.open()
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 20))
        assert record.to_tree()["state"] == DONE
        entries, rows_after = history(session, session._owner.storage, cid)
        assert kinds(entries) == ["pi.user", "pi.assistant"]
        assert list(rows_after) == [seen["settled"]["id"]]
        assert seen["settled"]["status"] == "done" and len(wire.calls) == 1
    finally:
        session.close(timeout=5)
