"""DE31k: several main invocations.

Pi v1.5.0 (``scheduler.ts`` ``#invocations``) runs every reserved task side
by side, so a foreground task waiting for its subagent does not stop other
conversations. Natively a foreground invocation that starts an awaited wait
now parks like a background one (DE31i): it leaves the main slot and the
main drain runs other conversations' work beside it, while its own
conversation's foreground work keeps its order. Its waits on an ownerless
conversation are served by the main drain (DE31j for foreground runs). A
published mark fences and an abort joins a run in whichever slot it runs.
Over Memory and SQLite, with reopen and a SIGKILL cut (SQLite) inside a
request the main drain runs beside the parked run.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing

import pytest
from generation_support import Wire, definition
from task_migration_support import Rig
from test_conversation_handles import ABORTED, DONE, history, reopen
from test_conversation_inputs import text_of
from test_product_session import isolated  # noqa: F401 - autouse fixture

from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.background_lane import parked
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tasks import define_task

MODEL = AgentChange(model=ModelRef("openai", "gpt-test"))
NO_RETRY = GenerationRetry(False, 0, 0)
CHILD = "child task"


class Split(Wire):
    """Holds the requests that carry the child's input until
    ``child_release``; answers every other request at once."""

    def __init__(self):
        super().__init__()
        self.child_entered = threading.Event()
        self.child_release = threading.Event()

    def post_json(self, url, **kwargs):
        if CHILD in json.dumps(kwargs, default=str):
            self.child_entered.set()
            assert self.child_release.wait(20)
        return super().post_json(url, **kwargs)


async def cleanup(_row, runtime, _context):
    await runtime.commit(lambda _tx, _row: ABORTED)


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    value.tmp = tmp_path
    value.session.commit(lambda tx: configure(tx, value.conversation, MODEL))
    value.wire = Split()
    try:
        yield value
    finally:
        value.wire.child_release.set()
        value.close()


def ownerless(rig):
    def change(tx):
        cid = tx.create_conversation({"kind": "ownerless"}).id
        configure(tx, cid, MODEL)
        return cid

    return rig.session.commit(change)


def owned_child(rig, task):
    def change(tx):
        cid = tx.create_conversation({"kind": "task", "taskId": task}).id
        configure(tx, cid, MODEL)
        return cid

    return rig.session.commit(change)


def create(rig, task_def, label, cid, *, background=False):
    return rig.session.commit(
        lambda tx: tx.create_task(
            task_def,
            label,
            ownership={"kind": "conversation"},
            conversation_id=cid,
            background=background,
        )
    )


def open_scheduler(rig, task_def, **kwargs):
    generation = definition(rig.tmp, rig.wire, retry=kwargs.pop("retry", NO_RETRY))
    rig.scheduler = TaskScheduler(rig.session, [task_def, generation], **kwargs)
    rig.scheduler.open()
    return rig.scheduler


def status(rig, task):
    return rig.record(task)["state"]["status"]


def parked_ids(scheduler):
    with scheduler._guard:
        return {invocation.task_id for invocation in parked(scheduler)}


def kinds(entries):
    return [entry["kind"] for entry in entries]


async def until(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not await asyncio.to_thread(check):
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


async def refused(call):
    try:
        await call
    except DurableProductError as error:
        return error.code
    return "returned"


# -- a waiting foreground run releases the main slot -----------------------------


def test_a_waiting_foreground_run_releases_the_main_slot(rig):
    """A foreground task waits for its owned child's held request: it parks,
    and the main drain runs another conversation's task and that
    conversation's generation beside it, while a second foreground task of
    the waiting task's own conversation stays pending until the waiter has
    ended. A reopen reads the same histories."""
    other = ownerless(rig)
    seen = {"order": []}

    async def phase(row, runtime, _context):
        label = row["input"]
        seen["order"].append(label)
        if label == "waiter":
            handle = await runtime.conversation(seen["child"])
            submission = await handle.submit(
                {"type": "input", "content": CHILD, "requestId": "child"}
            )
            seen["settled"] = await submission.wait()
        elif label == "beside":
            own = await runtime.conversation(other)
            await own.submit({"type": "input", "content": "beside"})
        await runtime.commit(lambda _tx, _row: DONE)
        seen["order"].append(f"{label} done")

    task_def = define_task(
        "lanes.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )
    waiter = create(rig, task_def, "waiter", rig.conversation)
    following = create(rig, task_def, "next", rig.conversation)
    beside = create(rig, task_def, "beside", other)
    seen["child"] = child = owned_child(rig, waiter)
    scheduler = open_scheduler(rig, task_def)

    def answered():
        entries, _rows = history(rig.session, rig.storage, other)
        return kinds(entries) == ["pi.user", "pi.assistant"]

    async def main():
        done = asyncio.ensure_future(scheduler.await_task(following))
        assert await asyncio.to_thread(rig.wire.child_entered.wait, 10)
        try:
            await until(lambda: status(rig, beside) == "terminal" and answered())
            seen["held"] = await asyncio.to_thread(
                lambda: (
                    waiter in parked_ids(scheduler),
                    status(rig, waiter),
                    status(rig, following),
                )
            )
        finally:
            rig.wire.child_release.set()
        return await asyncio.wait_for(done, 20)

    record = asyncio.run(main())
    assert record.to_tree()["state"] == DONE
    assert seen["held"] == (True, "running", "pending")
    assert seen["order"] == [
        "waiter",
        "beside",
        "beside done",
        "waiter done",
        "next",
        "next done",
    ]
    assert rig.record(waiter)["state"] == DONE
    assert seen["settled"]["status"] == "done"
    child_history = history(rig.session, rig.storage, child)
    other_history = history(rig.session, rig.storage, other)
    assert kinds(child_history[0]) == ["pi.user", "pi.assistant"]
    assert text_of(other_history[0][1]) == "done" and len(rig.wire.calls) == 2
    with scheduler._guard:
        assert parked(scheduler) == ()
    assert rig.session.failure is None
    session, storage = reopen(rig)
    try:
        assert history(session, storage, child) == child_history
        assert history(session, storage, other) == other_history
    finally:
        session.close(timeout=5)


# -- foreground waits beside the main drain ---------------------------------------


def test_a_foreground_run_waits_on_an_ownerless_conversation(rig):
    """A foreground task submits a keyed input to an ownerless conversation
    and waits for its answer and for its idle; it aborts that conversation
    with a pending ordinary task in it, whose abort handler runs. Its own
    conversation's idle still refuses ``not_supported`` (it holds that
    scope itself)."""
    other = ownerless(rig)
    seen = {}

    async def phase(row, runtime, _context):
        if row["input"] == "victim":
            seen["victim ran"] = True
            await runtime.commit(lambda _tx, _row: DONE)
            return
        handle = await runtime.conversation(other)
        await handle.abort()
        submission = await handle.submit(
            {"type": "input", "content": "elsewhere", "requestId": "beside"}
        )
        seen["settled"] = await submission.wait()
        await handle.wait_for_idle()
        own = await runtime.conversation(rig.conversation)
        seen["own"] = await refused(own.wait_for_idle())
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = define_task(
        "lanes.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )
    task = create(rig, task_def, "waiter", rig.conversation)
    seen["victim"] = create(rig, task_def, "victim", other)
    scheduler = open_scheduler(rig, task_def)
    record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 20))
    assert record.to_tree()["state"] == DONE
    assert seen["settled"]["status"] == "done" and seen["own"] == "not_supported"
    assert "victim ran" not in seen
    assert rig.record(seen["victim"])["state"] == ABORTED
    entries, rows = history(rig.session, rig.storage, other)
    assert kinds(entries) == ["pi.user", "pi.assistant"]
    assert rows == {seen["settled"]["id"]: seen["settled"]}
    assert rig.session.failure is None
    session, storage = reopen(rig)
    try:
        assert history(session, storage, other) == (entries, rows)
    finally:
        session.close(timeout=5)


# -- one fence and abort join for every slot --------------------------------------


def test_a_host_abort_joins_a_child_run_on_an_owned_drain(rig):
    """The host aborts an ordinary task of the child conversation while it
    runs on the waiting task's owned drain: the mark fences and signals that
    run, the abort joins its retirement (before, it returned without the
    join: the run was fenced by the awaited drain's listener only), its
    abort handler runs and the waiter's idle wait returns. A reopen reads
    the aborted child."""
    seen = {}
    started = threading.Event()

    async def phase(row, runtime, context):
        if row["input"] == "child":
            started.set()
            await context.signal.wait()
            # A join returns only after this run retired.
            await asyncio.sleep(0.3)
            seen["signalled"] = True
            return
        handle = await runtime.conversation(seen["child"])
        await handle.wait_for_idle()
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = define_task(
        "lanes.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )
    waiter = create(rig, task_def, "waiter", rig.conversation)
    seen["child"] = owned_child(rig, waiter)
    child_task = create(rig, task_def, "child", seen["child"])
    scheduler = open_scheduler(rig, task_def)

    async def main():
        done = asyncio.ensure_future(scheduler.await_task(waiter))
        assert await asyncio.to_thread(started.wait, 10)
        result = await asyncio.wait_for(scheduler.aabort_task(child_task), 10)
        seen["joined"] = seen.get("signalled", False)
        return result, await asyncio.wait_for(done, 20)

    result, record = asyncio.run(main())
    assert result == "marked"
    assert seen["signalled"] is True and seen["joined"] is True
    assert record.to_tree()["state"] == DONE
    assert rig.record(child_task)["state"] == ABORTED
    assert rig.session.failure is None
    session, storage = reopen(rig)
    try:
        aborted = session.read_on_line(lambda: storage.task(child_task).to_tree())
        assert aborted["state"] == ABORTED
    finally:
        session.close(timeout=5)


def test_a_pause_waits_for_a_parked_foreground_run(rig):
    """``apause()`` while a parked foreground task waits for its child's
    held request: the child's work still runs on its owned drain, the pause
    returns after the task completed, and a task of another conversation
    created while the pause waits stays pending until ``resume``."""
    other = ownerless(rig)

    async def phase(row, runtime, _context):
        if row["input"] == "waiter":
            handle = await runtime.conversation(child)
            submission = await handle.submit({"type": "input", "content": CHILD})
            await submission.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = define_task(
        "lanes.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )
    waiter = create(rig, task_def, "waiter", rig.conversation)
    child = owned_child(rig, waiter)
    scheduler = open_scheduler(rig, task_def)

    async def main():
        scheduler.resume()
        assert await asyncio.to_thread(rig.wire.child_entered.wait, 10)
        await until(lambda: waiter in parked_ids(scheduler))
        pause = asyncio.ensure_future(scheduler.apause())
        await asyncio.sleep(0)  # dispatch is off before the task exists
        later = await asyncio.to_thread(create, rig, task_def, "later", other)
        await asyncio.sleep(0.2)
        assert not pause.done()
        rig.wire.child_release.set()
        await asyncio.wait_for(pause, 20)
        seen = await asyncio.to_thread(
            lambda: (status(rig, waiter), status(rig, later))
        )
        scheduler.resume()
        await asyncio.wait_for(scheduler.await_task(later), 20)
        return seen

    assert asyncio.run(main()) == ("terminal", "pending")
    assert rig.session.failure is None


def test_a_parked_run_holds_only_its_own_schedulers_conversation(rig, tmp_path):
    """Two Sessions in one process number their conversations alike: a
    parked foreground run of the first holds its conversation in the first
    scheduler only, so the second scheduler runs a task of its conversation
    with the same ID while the first run waits (review round 1)."""
    seen = {}

    async def phase(row, runtime, _context):
        if row["input"] == "waiter":
            handle = await runtime.conversation(child)
            submission = await handle.submit({"type": "input", "content": CHILD})
            await submission.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = define_task(
        "lanes.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )
    waiter = create(rig, task_def, "waiter", rig.conversation)
    child = owned_child(rig, waiter)
    scheduler = open_scheduler(rig, task_def)
    (tmp_path / "second").mkdir()
    second = Rig(rig.backend, tmp_path / "second")
    try:
        assert second.conversation == rig.conversation
        task = create(second, task_def, "second", second.conversation)
        second.scheduler = TaskScheduler(second.session, [task_def])
        second.scheduler.open()

        async def main():
            done = asyncio.ensure_future(scheduler.await_task(waiter))
            assert await asyncio.to_thread(rig.wire.child_entered.wait, 10)
            await until(lambda: waiter in parked_ids(scheduler))
            try:
                record = await asyncio.wait_for(second.scheduler.await_task(task), 10)
                seen["second"] = record.to_tree()["state"]
                seen["waiter"] = await asyncio.to_thread(status, rig, waiter)
            finally:
                rig.wire.child_release.set()
            return await asyncio.wait_for(done, 20)

        record = asyncio.run(main())
    finally:
        second.close()
    assert seen == {"second": DONE, "waiter": "running"}
    assert record.to_tree()["state"] == DONE
    assert rig.session.failure is None


# -- process death beside the parked foreground run -------------------------------

KILL_BESIDE = r"""
import json, os, signal, sys, threading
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
MODEL = AgentChange(model=ModelRef("openai", "gpt-test"))
session = Session(open_sqlite_storage(path, mode="create"))
main = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
other = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
for cid in (main, other):
    session.commit(lambda tx: configure(tx, cid, MODEL))
held = threading.Event()

class Killing(Wire):
    def post_json(self, url, **kwargs):
        if "child task" in json.dumps(kwargs, default=str):
            held.wait(30)
            raise AssertionError("the child's request was released")
        scheduler = holder["scheduler"]
        with scheduler._guard:
            # The other conversation's request runs while the waiter is parked.
            assert scheduler._owned_invocations, "the waiting task is not parked"
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

async def abort(*args):
    raise AssertionError("abort must not dispatch")

async def phase(task, runtime, context):
    if task["input"] == "beside":
        handle = await runtime.conversation(task["conversationId"])
        await handle.submit({"type": "input", "content": "beside", "requestId": "beside"})
        await runtime.commit(lambda _tx, _row: {"status": "terminal", "outcome": {"status": "completed", "result": None}})
        return
    handle = await runtime.conversation(child)
    submission = await handle.submit({"type": "input", "content": "child task", "requestId": "child"})
    await submission.wait()
    raise AssertionError("answered before the kill")

definition_ = define_task("lanes.work", 1, lambda _: {"phase": "start"}, {"start": phase}, abort)
waiter = session.commit(lambda tx: tx.create_task(definition_, "waiter", ownership={"kind": "conversation"}, conversation_id=main))
def owned(tx):
    cid = tx.create_conversation({"kind": "task", "taskId": waiter}).id
    configure(tx, cid, MODEL)
    return cid
child = session.commit(owned)
session.commit(lambda tx: tx.create_task(definition_, "beside", ownership={"kind": "conversation"}, conversation_id=other))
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

        def read():
            rows = storage.scan_tasks(TaskQuery({}), 100).items
            return sorted((r.to_tree() for r in rows), key=lambda r: r["id"])

        rows = session.read_on_line(read)
        work = {r["input"]: r for r in rows if r["kind"] == "lanes.work"}
        generations = sorted(
            (r["conversationId"], r["state"]["status"])
            for r in rows
            if r["kind"] == GENERATION_NAME
        )
        histories = {}
        for cid in sorted({r["conversationId"] for r in rows}):
            entries, submitted = history(session, storage, cid)
            histories[cid] = (
                kinds(entries),
                [(s["status"], s.get("requestId")) for s in submitted.values()],
            )
        return (
            {label: row["state"] for label, row in work.items()},
            generations,
            histories,
            {label: (row["id"], row["conversationId"]) for label, row in work.items()},
        )
    finally:
        session.close(timeout=5)


def test_process_death_beside_a_parked_foreground_run(tmp_path):
    """SIGKILL inside another conversation's request the main drain runs
    beside the parked foreground waiter, whose child's request is held
    (SQLite; the hook blocks after the kill). Two reopens read the same
    state: the waiter ``running`` at its phase, both inputs placed and both
    generations ``running``. After the restart the waiter's keyed submit
    returns the same submission and each conversation is answered once."""
    path = tmp_path / "lanes.sqlite"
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
    states, generations, histories, ids = first
    start = {"status": "running", "checkpoint": {"phase": "start"}}
    assert states["waiter"] == start
    assert states["beside"] == DONE
    waiter, main = ids["waiter"]
    _beside, other = ids["beside"]
    child = next(cid for cid in histories if cid not in (main, other))
    assert [status for _cid, status in generations] == ["running", "running"]
    assert histories[child] == (["pi.user"], [("placed", "child")])
    assert histories[other] == (["pi.user"], [("placed", "beside")])

    seen = {}

    async def phase(row, runtime, _context):
        handle = await runtime.conversation(child)
        draft = {"type": "input", "content": CHILD, "requestId": "child"}
        seen["settled"] = await (await handle.submit(draft)).wait()
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = define_task(
        "lanes.work",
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

        async def main_():
            record = await scheduler.await_task(waiter)
            await scheduler.await_idle(other)
            return record

        record = asyncio.run(asyncio.wait_for(main_(), 20))
        assert record.to_tree()["state"] == DONE
        storage = session._owner.storage
        for cid in (child, other):
            entries, rows = history(session, storage, cid)
            assert kinds(entries) == ["pi.user", "pi.assistant"]
            assert [r["status"] for r in rows.values()] == ["done"]
        assert seen["settled"]["status"] == "done" and len(wire.calls) == 2
    finally:
        session.close(timeout=5)
