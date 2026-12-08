"""DE31a: invocation-bound conversation handles with write drafts (Pi v1.5.0).

Pi: harness/harness.ts ``boundConversation``, harness/types.ts
``ConversationHandle``; harness-ownership.test.ts ("gives a tool an
invocation-bound handle whose submissions stay durable after the call ends",
"runs a handle operation queued behind the abort mark before the mark's
publication…") and harness-submit-in-commit.test.ts ("admits atomically from
a tool's commit through its conversation handle", "admits inside a task's
terminal commit", "rejects through a handle once its invocation is aborted,
and once it ended"), with ``write`` drafts on an ordinary task; inputs come
with DE31b. Native runs the held-mark case on its D1 schedule.
"""

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from ordinary_abort_active_core_support import Active
from restart_policy_live_support import Tickets
from task_migration_support import Rig

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable import inbox
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.conversation_handles import admit_write
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.records import RecordError
from pipy_harness.native.durable.scheduler import (
    InvocationEnded,
    TaskScheduler,
    TaskTx,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery, SubmissionQuery
from pipy_harness.native.durable.submissions import ForeignTransaction
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.durable.tx import ReadAfterWrite

DONE = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
ABORTED = {"status": "terminal", "outcome": {"status": "aborted"}}
NOTE = {"type": "write", "entry": {"kind": "app.note", "data": {"n": 1}}}


class Boom(Exception):
    pass


def user(text):
    return encode_canonical(AgentUserMessage(ProductContent(text)))


def said(text, key=None):
    draft = {"type": "write", "entry": {"kind": "app.said", "model": [user(text)]}}
    return draft if key is None else {**draft, "requestId": key}


async def cleanup(_row, runtime, _context):
    await runtime.commit(lambda _tx, _row: ABORTED)


def work(phase):
    return define_task(
        "handle.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    value.child = value.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    try:
        yield value
    finally:
        value.close()


def run(rig, phase):
    """Run one ordinary task with ``phase`` to its terminal receipt."""
    definition = work(phase)
    task = rig.create(definition)
    rig.scheduler = TaskScheduler(rig.session, [definition])
    rig.scheduler.open()
    record = asyncio.run(asyncio.wait_for(rig.scheduler.await_task(task), 10))
    return task, record.to_tree()["state"]


def reopen(rig):
    """A fresh Session over the same state (the old one is closed)."""
    rig.close()
    if rig.backend == "sqlite":
        store = open_sqlite_storage(str(rig.path), mode="open")
    else:
        store = MemoryStorage()
        with rig.storage.inner._lock:
            store._state = rig.storage.inner._state
    return Session(store), store


def history(session, storage, cid):
    def read():
        entries = storage.scan_entries(EntryQuery({"conversationId": cid}), 100)
        rows = storage.scan_submissions(SubmissionQuery({"conversationId": cid}), 100)
        return (
            sorted((e.to_tree() for e in entries.items), key=lambda e: e["id"]),
            {r.id: r.to_tree() for r in sorted(rows.items, key=lambda r: r.id)},
        )

    return session.read_on_line(read)


def test_handle_writes_stay_durable_after_the_invocation(rig):
    seen = {}

    async def phase(_row, runtime, _context):
        seen["missing"] = await runtime.conversation(99_999)
        handle = seen["handle"] = await runtime.conversation(rig.child)
        submission = seen["submission"] = await handle.submit(said("child task", "k"))
        seen["status"] = await submission.status()
        seen["runtime"] = runtime
        await runtime.commit(lambda _tx, _row: DONE)

    task, state = run(rig, phase)
    assert state == DONE
    assert seen["missing"] is None and seen["handle"].id == rig.child
    status = seen["status"]
    assert status["status"] == "done" and status["type"] == "write"
    entries, rows = history(rig.session, rig.storage, rig.child)
    assert [e["kind"] for e in entries] == ["app.said"]
    assert entries[0]["byTaskId"] == task and status["entry"] == entries[0]["id"]
    # The invocation ended: every handle operation rejects and writes nothing.
    handle, submission = seen["handle"], seen["submission"]
    for late in (
        lambda: handle.submit(NOTE),
        lambda: rig.session.acommit(lambda tx: handle.submit_in(tx, NOTE)),
        lambda: submission.status(),
        lambda: seen["runtime"].conversation(rig.child),
    ):
        with pytest.raises(InvocationEnded):
            asyncio.run(late())
    assert history(rig.session, rig.storage, rig.child) == (entries, rows)
    session, storage = reopen(rig)
    try:
        assert history(session, storage, rig.child) == (entries, rows)
    finally:
        session.close(timeout=5)


def test_submit_in_shares_the_task_commit(rig):
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        task_id = runtime.task_id

        async def raising(tx, _current):
            seen["raised-id"] = await handle.submit_in(tx, said("lost"))
            raise Boom

        async def twice(tx, _current):
            await handle.submit_in(tx, said("first"))
            await handle.submit_in(tx, said("second"))

        async def after_write(tx, _current):
            await tx.append_entry({"kind": "app.own"})
            await handle.submit_in(tx, NOTE)

        async def foreign(tx, _current):
            other = TaskTx(tx._tx, runtime.conversation_id, task_id + 1_000)
            for wrong in (other, object(), None):
                with pytest.raises(ForeignTransaction):
                    await handle.submit_in(wrong, NOTE)
            seen["foreign"] = True

        for change, error in (
            (raising, Boom),
            (twice, ReadAfterWrite),
            (after_write, ReadAfterWrite),
        ):
            try:
                await runtime.commit(change)
            except error:
                seen.setdefault("refused", []).append(change.__name__)
        await runtime.commit(foreign)

        async def terminal(tx, _current):
            sid = await handle.submit_in(tx, said("kept", "t"))
            return {**DONE, "outcome": {"status": "completed", "result": sid}}

        await runtime.commit(terminal)

    task, state = run(rig, phase)
    assert state["outcome"]["status"] == "completed"
    assert seen["refused"] == ["raising", "twice", "after_write"]
    assert seen["foreign"]
    sid = state["outcome"]["result"]
    entries, rows = history(rig.session, rig.storage, rig.child)
    assert [e["kind"] for e in entries] == ["app.said"]
    assert entries[0]["byTaskId"] == task
    assert list(rows) == [sid] and rows[sid]["entry"] == entries[0]["id"]
    own, _ = history(rig.session, rig.storage, rig.conversation)
    assert own == []


def test_host_commit_admits_and_keys_replay_in_both_forms(rig):
    ready, release = threading.Event(), threading.Event()
    seen = {}

    async def phase(_row, runtime, _context):
        seen["handle"] = await runtime.conversation(rig.child)
        ready.set()
        assert await asyncio.to_thread(release.wait, 10)
        await runtime.commit(lambda _tx, _row: DONE)

    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(run, rig, phase)
        assert ready.wait(10)
        try:
            handle = seen["handle"]
            hosted = asyncio.run(
                rig.session.acommit(lambda tx: handle.submit_in(tx, said("a", "k")))
            )
            own = asyncio.run(handle.submit(said("b", "k")))
            assert own.id == hosted
            assert asyncio.run(own.status())["status"] == "done"
            note = asyncio.run(handle.submit(NOTE))
            assert note.id != hosted
        finally:
            release.set()
        assert running.result(10)[1] == DONE
    entries, rows = history(rig.session, rig.storage, rig.child)
    assert [e["kind"] for e in entries] == ["app.said", "app.note"]
    # A host commit carries no task.
    assert "byTaskId" not in entries[0]
    assert len(rows) == 2


def test_refusals_before_the_line(rig):
    seen = []

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        cases = [
            ("note", "invalid_request"),
            ({"type": "steer"}, "invalid_request"),
            ({"type": "write"}, "invalid_request"),
            ({**NOTE, "whenBusy": "steer"}, "invalid_request"),
            ({**NOTE, "requestId": 7}, "invalid_request"),
            # DE31b: the child's agent names no model to seed a run from.
            ({"type": "input", "content": "x"}, "not_supported"),
            ({"type": "continue"}, "not_supported"),
            ({"type": "write", "entry": {"kind": "pi.user"}}, "not_supported"),
            (
                {"type": "write", "entry": {"kind": "app.x", "edits": [{"op": 1}]}},
                RecordError,
            ),
        ]
        for draft, error in cases:
            for form in ("own", "in"):
                try:
                    if form == "own":
                        await handle.submit(draft)
                    else:
                        await runtime.commit(
                            lambda tx, _c, draft=draft: handle.submit_in(tx, draft)
                        )
                except DurableProductError as caught:
                    seen.append(caught.code == error)
                except RecordError:
                    seen.append(error is RecordError)
        for wrong in (0, "1", None, True):
            try:
                await runtime.conversation(wrong)
            except RecordError:
                seen.append(True)
        await runtime.commit(lambda _tx, _row: DONE)

    _task, state = run(rig, phase)
    assert state == DONE
    assert seen == [True] * 22
    assert history(rig.session, rig.storage, rig.child) == ([], {})


def test_rejects_once_the_invocation_is_aborted(rig):
    seen = {}
    ready, marked, release = threading.Event(), threading.Event(), threading.Event()

    async def phase(_row, runtime, context):
        seen["handle"] = await runtime.conversation(rig.child)
        ready.set()
        await context.signal.wait()
        marked.set()
        # The invocation still runs: its handle rejects once it is aborted.
        assert await asyncio.to_thread(release.wait, 10)

    definition = work(phase)
    task = rig.create(definition)
    scheduler = rig.scheduler = TaskScheduler(rig.session, [definition])
    scheduler.open()
    scheduler.resume()
    assert ready.wait(10)
    with ThreadPoolExecutor(max_workers=1) as pool:
        aborting = pool.submit(asyncio.run, scheduler.aabort_task(task))
        try:
            assert marked.wait(10)
            handle = seen["handle"]
            with pytest.raises(InvocationEnded):
                asyncio.run(handle.submit(NOTE))
            with pytest.raises(InvocationEnded):
                asyncio.run(rig.session.acommit(lambda tx: handle.submit_in(tx, NOTE)))
        finally:
            release.set()
        assert aborting.result(10) == "marked"
    record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 10))
    assert record.to_tree()["state"] == ABORTED
    with pytest.raises(InvocationEnded):
        asyncio.run(rig.session.acommit(lambda tx: handle.submit_in(tx, NOTE)))
    assert history(rig.session, rig.storage, rig.child) == ([], {})


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_held_mark_fences_a_queued_handle_submit(tmp_path, monkeypatch, backend):
    """Pi: "runs a handle operation queued behind the abort mark before the
    mark's publication, and the cascade aborts it". Native (D1) rejects the
    queued submit at grant: nothing reaches the destination."""
    rig = Rig(backend, tmp_path)
    handles = []
    ready = threading.Event()

    async def earlier(tx, _row):
        await tx.append_entry({"kind": "earlier"})

    async def body(_row, runtime, context):
        handles.append(await runtime.conversation(child))
        await runtime.commit(earlier)
        ready.set()
        await context.signal.wait()

    stored, release = threading.Event(), threading.Event()
    child = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    active = Active(rig, monkeypatch, body=body)

    def hold(writes):
        if not stored.is_set() and any(
            write.to_tree()["type"] == "task"
            and write.to_tree()["value"]["id"] == active.target
            and write.to_tree()["value"]["abortRequested"]
            for write in writes
        ):
            stored.set()
            assert release.wait(10)

    try:
        active.start()
        assert ready.wait(10)
        tickets = Tickets(rig.session, monkeypatch)
        rig.storage.before_commit = hold
        with ThreadPoolExecutor(max_workers=2) as pool:
            request = pool.submit(active.request)
            try:
                assert stored.wait(5)
                queued = pool.submit(asyncio.run, handles[0].submit(said("late")))
                tickets.wait(1)
                assert not active.marked.is_set()
                release.set()
                with pytest.raises(InvocationEnded):
                    queued.result(5)
                assert active.marked.is_set()
            finally:
                release.set()
                active.release()
            assert request.result(5) == "marked"
        active.done()
        earlier, _ = history(rig.session, rig.storage, rig.conversation)
        assert [e["kind"] for e in earlier] == ["earlier"]
        assert history(rig.session, rig.storage, child) == ([], {})
        rows = rig.storage.scan_submissions(SubmissionQuery({}), 10)
        assert not rows.items
    finally:
        release.set()
        active.release()
        rig.close()


# -- the async write admission equals inbox.admit -------------------------------


def _scenario(session, admit):
    """Run admissions on one Session; ``admit(cid, payload, key)`` admits."""
    from pipy_harness.native.durable.generation_tasks import GENERATION_NAME

    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    first = session.commit(
        lambda tx: tx.append_entry(cid, {"kind": "pi.user", "model": [user("u")]})
    ).id
    generation = define_task(GENERATION_NAME, 1, lambda _: {"phase": "x"}, {}, cleanup)
    outcomes = []

    def step(payload, key=None):
        try:
            record = admit(cid, payload, key)
            outcomes.append(("ok", record.to_tree()))
        except DurableProductError as error:
            outcomes.append(("refused", error.code))

    reset = {"kind": "pi.reset", "head": "self"}
    step({"kind": "app.note", "data": 1})
    step({"kind": "app.said", "model": [user("a")]}, "a")
    step({"kind": "app.said", "model": [user("again")]}, "a")
    step(reset)
    step({"kind": "app.said", "head": first, "model": [user("stale")]})
    step({"kind": "app.said", "head": 999_999})
    step({"kind": "pi.user"})
    session.commit(
        lambda tx: tx.create_submission(
            {
                "conversationId": cid,
                "type": "input",
                "status": "unanswered",
                "reason": "aborted",
                "requestId": "c",
            }
        )
    )
    step({"kind": "app.note"}, "c")
    session.commit(
        lambda tx: tx.create_task(
            generation, None, ownership={"kind": "conversation"}, conversation_id=cid
        )
    )
    step({"kind": "app.note", "data": 2})
    step({"kind": "app.said", "model": [user("busy")]}, "b")
    step(reset)
    step({"kind": "app.note", "data": 3})
    step({"kind": "app.said", "model": [user("busy")]}, "b")

    def read():
        storage = session._owner.storage
        saved = peek_document(storage, inbox.INBOX, cid)
        entries = storage.scan_entries(EntryQuery({"conversationId": cid}), 100)
        return (
            saved["value"]["items"],
            [e.to_tree() for e in entries.items],
        )

    return outcomes, session.read_on_line(read)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_async_write_admission_equals_the_inbox(tmp_path, backend):
    def open_session(name):
        if backend == "memory":
            return Session(MemoryStorage())
        return Session(open_sqlite_storage(str(tmp_path / name), mode="create"))

    sync, port = open_session("sync.sqlite"), open_session("async.sqlite")
    try:
        expected = _scenario(
            sync,
            lambda cid, payload, key: sync.commit(
                lambda tx: inbox.admit(tx, cid, "write", payload, request_id=key)
            ),
        )
        actual = _scenario(
            port,
            lambda cid, payload, key: asyncio.run(
                port.acommit(lambda tx: admit_write(tx, cid, payload, key))
            ),
        )
    finally:
        sync.close(timeout=5)
        port.close(timeout=5)
    assert actual == expected
    statuses = [o[1] if o[0] == "refused" else o[1]["status"] for o in expected[0]]
    assert statuses == [
        "done",
        "done",
        "done",
        "done",
        "unanswered",
        "invalid_request",
        "not_supported",
        "conflict",
        "done",
        "queued",
        "queued",
        "queued",
        "queued",
    ]


# -- process death at a handle submit -------------------------------------------

CUT_CHILD = r"""
import asyncio, os, signal, sys, threading
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.tasks import define_task
path, cut = sys.argv[1:]
session = Session(open_sqlite_storage(path, mode="create"))
own = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
child = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

def stop(_connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

async def abort(*args):
    raise AssertionError("abort must not dispatch")

async def phase(task, runtime, context):
    handle = await runtime.conversation(child)
    setattr(sqlite, "_" + cut + "_commit", stop)
    await handle.submit({"type": "write", "entry": {"kind": "app.said", "data": 1}, "requestId": "once"})
    raise AssertionError("the cut did not stop the process")

definition = define_task("handle.work", 1, lambda _: {"phase": "start"}, {"start": phase}, abort)
session.commit(lambda tx: tx.create_task(definition, None, ownership={"kind": "conversation"}, conversation_id=own))
scheduler = TaskScheduler(session, [definition])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_a_handle_submit_commit(tmp_path, cut):
    path = tmp_path / "handle.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", CUT_CHILD, str(path), cut],
        timeout=30,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    stored = int(cut == "after")
    child = 3
    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            entries, rows = history(session, session._owner.storage, child)
            assert (len(entries), len(rows)) == (stored, stored)
        finally:
            session.close(timeout=5)

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(child)
        draft = {
            "type": "write",
            "entry": {"kind": "app.said", "data": 1},
            "requestId": "once",
        }
        submission = await handle.submit(draft)
        await runtime.commit(
            lambda _tx, _row: {
                **DONE,
                "outcome": {"status": "completed", "result": submission.id},
            }
        )

    definition = define_task(
        "handle.work",
        1,
        lambda _: pytest.fail("reinitialized"),
        {"start": phase},
        cleanup,
    )
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        scheduler = TaskScheduler(session, [definition])
        scheduler.open()
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(4), 10))
        state = record.to_tree()["state"]
        assert state["outcome"]["status"] == "completed"
        entries, rows = history(session, session._owner.storage, child)
        assert len(entries) == 1 and list(rows) == [state["outcome"]["result"]]
        assert rows[state["outcome"]["result"]]["entry"] == entries[0]["id"]
    finally:
        session.close(timeout=5)


def test_host_commit_runs_the_gate_checks_of_the_invocation(rig, monkeypatch):
    """Review round 1: a host transaction passes the same in-transaction checks
    as the invocation's gated commit (here an execution authority that ends,
    as an owner's cancellation intent does) before it admits."""
    ready, release = threading.Event(), threading.Event()
    seen = {}

    async def phase(_row, runtime, _context):
        seen["handle"] = await runtime.conversation(rig.child)
        ready.set()
        assert await asyncio.to_thread(release.wait, 10)
        await runtime.commit(lambda _tx, _row: DONE)

    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(run, rig, phase)
        assert ready.wait(10)
        try:
            calls = []

            async def refuses(*args):
                calls.append(args[1].task_id)
                raise InvocationEnded("Foreground owner cancellation intent")

            with monkeypatch.context() as patch:
                patch.setattr(rig.scheduler, "_require_execution_authority", refuses)
                with pytest.raises(InvocationEnded):
                    asyncio.run(
                        rig.session.acommit(
                            lambda tx: seen["handle"].submit_in(tx, NOTE)
                        )
                    )
            assert len(calls) == 1
        finally:
            release.set()
        assert running.result(10)[1] == DONE
    assert history(rig.session, rig.storage, rig.child) == ([], {})
