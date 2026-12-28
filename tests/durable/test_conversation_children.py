"""DE31c2: aborts and owned creation from a phase (Pi v1.5.0).

Pi: harness/harness.ts ``boundConversation`` (``abort``, a submission's
``abort``), harness/scheduler.ts ``abortConversation``,
harness/submissions.ts ``abort``; harness-ownership.test.ts ("rejects a
conversation created in the commit that ends its owner task", "aborts a
subagent run with its parent's conversation, rejecting the waiting tool",
"lets a running tool abort its owned child and continue", "lets a
background supervisor resubmit after a restart without submitting
twice"). The tasks are ordinary tasks; a tool's handle is DE31d.
"""

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from typing import Any

import pytest
from generation_support import Wire, definition
from task_migration_support import Rig
from test_conversation_drain import (
    MODEL,
    NO_RETRY,
    cleanup,
    header,
    kinds,
    live_tasks,
    owned_child,
    work,
)
from test_conversation_handles import ABORTED, DONE, history, reopen
from test_conversation_inputs import text_of
from test_product_session import isolated  # noqa: F401 - autouse fixture

from pipy_harness.native.durable import inbox
from pipy_harness.native.durable.agent import AGENT_DOC, configure
from pipy_harness.native.durable.conversation_children import withdraw
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.scheduler import InvocationEnded, TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import ConversationQuery, TaskQuery
from pipy_harness.native.durable.submissions import LIVE
from pipy_harness.native.durable.tasks import define_task

SLEEP = {"status": "sleeping", "checkpoint": {"phase": "start"}, "until": 1e15}


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    value.tmp = tmp_path
    try:
        yield value
    finally:
        value.close()


def start(rig, phase, wire, *, defs=(), retry=NO_RETRY, value=None):
    """An ordinary task in a conversation whose agent names the model: a
    conversation the task creates copies it (the DE30b creation hook of a
    harness Session)."""
    Conversations(rig.session)
    rig.session.commit(lambda tx: configure(tx, rig.conversation, MODEL))
    task_def = work(phase)
    task = rig.create(task_def) if value is None else rig.create(task_def, value)
    generation = definition(rig.tmp, wire, retry=retry)
    rig.scheduler = TaskScheduler(rig.session, [task_def, generation, *defs])
    rig.scheduler.open()
    return task


def finish(rig, task, *extra):
    async def main():
        return await asyncio.gather(
            asyncio.wait_for(rig.scheduler.await_task(task), 20), *extra
        )

    record, *_ = asyncio.run(main())
    return record.to_tree()["state"]


async def create_child(runtime):
    """The task's commit creates a conversation it owns; its ID."""
    created = []

    async def change(tx, _row):
        created.append((await tx.create_conversation()).id)

    await runtime.commit(change)
    return created[0]


def generations(session, storage, cid):
    """Every generation task record of the conversation."""

    def read():
        query = TaskQuery({"conversationId": cid, "kind": GENERATION_NAME})
        return [row.to_tree() for row in storage.scan_tasks(query, 100).items]

    return session.read_on_line(read)


def child_marked(scheduler):
    return any(
        r.to_tree()["kind"] == GENERATION_NAME and r.to_tree()["abortRequested"]
        for r in scheduler.inspect()
    )


async def release_when_marked(scheduler, wire):
    """Let the signalled child request return once its mark is published;
    the native transport joins its request thread."""
    while not child_marked(scheduler):
        await asyncio.sleep(0.01)
    wire.release.set()


def child_state(rig, child):
    def read():
        live = peek_document(rig.storage, LIVE, child)
        items = peek_document(rig.storage, INBOX, child)
        return (
            None if live is None else live["value"].get("runFailure"),
            [] if items is None else items["value"]["items"],
        )

    return rig.session.read_on_line(read)


# -- owned creation -------------------------------------------------------------


def test_a_task_creates_and_finds_its_owned_child(rig):
    """``TaskTx.create_conversation`` creates a conversation the task owns
    (the DE30b hook copies the owner's agent); ``scan_conversations`` finds
    it by owner, and the child answers while the task waits."""
    seen = {}

    async def phase(_row, runtime, _context):
        child = await create_child(runtime)

        async def scan(tx, _row):
            seen["mine"] = [r.id for r in await tx.scan_conversations()]
            seen["by_id"] = [r.id for r in await tx.scan_conversations(_row["id"])]
            seen["other"] = await tx.scan_conversations(child + 1_000)
            with pytest.raises(TypeError):
                await tx.scan_conversations("1")

        await runtime.commit(scan)
        handle = await runtime.conversation(child)
        submission = await handle.submit({"type": "input", "content": "child"})
        seen["settled"] = await submission.wait()
        seen["child"] = child
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    task = start(rig, phase, wire)
    assert finish(rig, task) == DONE
    child = seen["child"]
    assert seen["mine"] == seen["by_id"] == [child] and seen["other"] == ()
    assert seen["settled"]["status"] == "done" and len(wire.calls) == 1
    entries, _rows = history(rig.session, rig.storage, child)
    assert kinds(entries) == ["pi.user", "pi.assistant"]
    assert text_of(entries[1]) == "done"
    assert header(rig.session, rig.storage) is None
    session, storage = reopen(rig)
    try:

        def read():
            query = ConversationQuery({"ownerTaskId": task})
            (record,) = storage.scan_conversations(query, 10).items
            agent = peek_document(storage, AGENT_DOC, record.id)
            return record.to_tree()["owner"], agent["value"]["model"]

        owner, model = session.read_on_line(read)
        assert owner == {"taskId": task, "conversationId": rig.conversation}
        assert model == {"provider": "openai", "modelId": "gpt-test"}
    finally:
        session.close(timeout=5)


def test_a_conversation_created_in_the_ending_commit_is_refused(rig):
    """Pi "rejects a conversation created in the commit that ends its owner
    task": the commit is refused and the task faults; nothing is created."""

    async def phase(_row, runtime, _context):
        async def change(tx, _row):
            await tx.create_conversation()
            return DONE

        await runtime.commit(change)

    task = start(rig, phase, Wire())
    state = finish(rig, task)
    assert state["outcome"]["status"] == "faulted"
    message = state["outcome"]["error"]["message"]
    assert message == f"Conversation owner task {task} is terminal"

    def owned():
        query = ConversationQuery({"ownerTaskId": task})
        return rig.storage.scan_conversations(query, 10).items

    assert list(rig.session.read_on_line(owned)) == []


# -- a task aborts its child -----------------------------------------------------


def test_a_task_aborts_its_running_child_and_continues(rig):
    """Pi "lets a running tool abort its owned child and continue": while
    the child's request runs on the drain, ``handle.abort()`` marks and
    aborts it; the wait settles ``unanswered`` (``aborted``), the child is
    usable again and the task completes."""
    seen = {}

    async def phase(_row, runtime, _context):
        child = await create_child(runtime)
        handle = await runtime.conversation(child)
        submission = await handle.submit({"type": "input", "content": "child task"})
        waiting = asyncio.ensure_future(submission.wait())
        assert await asyncio.to_thread(wire.entered.wait, 10)
        await handle.abort()
        seen["settled"] = await waiting
        seen["withdrawn"] = await submission.abort()
        seen["failure"] = await child_failure(child)
        again = await handle.submit({"type": "input", "content": "again"})
        seen["again"] = await again.wait()
        seen["child"] = child
        await runtime.commit(lambda _tx, _row: DONE)

    async def child_failure(child):
        live = await rig.session.aread_on_line(
            lambda: peek_document(rig.storage, LIVE, child)
        )
        return live["value"]["runFailure"]

    wire = Wire()
    wire.release.clear()
    task = start(rig, phase, wire)
    try:
        state = finish(rig, task, release_when_marked(rig.scheduler, wire))
    finally:
        wire.release.set()
    assert state == DONE and rig.session.failure is None
    settled = seen["settled"]
    assert (settled["status"], settled["reason"]) == ("unanswered", "aborted")
    assert seen["withdrawn"] == "settled"
    assert seen["failure"]["reason"] == "aborted"
    assert seen["again"]["status"] == "done" and len(wire.calls) == 2
    child = seen["child"]
    outcomes = [
        g["state"]["outcome"]["status"]
        for g in generations(rig.session, rig.storage, child)
    ]
    assert sorted(outcomes) == ["aborted", "completed"]
    entries, _rows = history(rig.session, rig.storage, child)
    assert [text_of(e) for e in entries if e["kind"] == "pi.assistant"] == ["done"]
    assert child_state(rig, child) == (None, [])


def test_the_parent_abort_reaches_a_task_created_child(rig):
    """Pi "aborts a subagent run with its parent's conversation, rejecting
    the waiting tool", with the child the task's own commit created: the
    conversation abort rejects the wait, the child generation ends
    ``aborted``, its input settles ``unanswered`` and no queued input
    remains."""
    seen = {}

    async def phase(_row, runtime, _context):
        seen["child"] = await create_child(runtime)
        handle = await runtime.conversation(seen["child"])
        submission = await handle.submit({"type": "input", "content": "child"})
        try:
            await submission.wait()
        except InvocationEnded as error:
            seen["error"] = error
            raise

    wire = Wire()
    wire.release.clear()
    task = start(rig, phase, wire)
    scheduler = rig.scheduler

    async def main():
        waiter = asyncio.ensure_future(scheduler.await_task(task))
        assert await asyncio.to_thread(wire.entered.wait, 10)
        abort = asyncio.ensure_future(scheduler.aabort_conversation(rig.conversation))
        await asyncio.wait_for(release_when_marked(scheduler, wire), 10)
        await asyncio.wait_for(abort, 10)
        return await asyncio.wait_for(waiter, 10)

    try:
        record = asyncio.run(main())
    finally:
        wire.release.set()
    assert record.to_tree()["state"] == ABORTED
    assert isinstance(seen["error"], InvocationEnded)
    child = seen["child"]
    (generation,) = generations(rig.session, rig.storage, child)
    assert generation["state"]["outcome"]["status"] == "aborted"
    entries, rows = history(rig.session, rig.storage, child)
    assert kinds(entries) == ["pi.user"]
    (row,) = rows.values()
    assert (row["status"], row["reason"]) == ("unanswered", "aborted")
    failure, items = child_state(rig, child)
    assert failure["reason"] == "aborted" and items == []


def test_a_task_aborts_a_child_it_never_waited_for(rig):
    """A child run that never started (its generation pending) and a
    queued follow-up: ``abort()`` aborts the generation on the drain and
    withdraws the follow-up; no request is sent."""
    seen = {}

    async def phase(_row, runtime, _context):
        child = await create_child(runtime)
        handle = await runtime.conversation(child)
        first = await handle.submit({"type": "input", "content": "one"})
        second = await handle.submit(
            {"type": "input", "content": "two", "whenBusy": "followUp"}
        )
        seen["result"] = await handle.abort()
        seen["records"] = (await first.status(), await second.status())
        seen["child"] = child
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    task = start(rig, phase, wire)
    assert finish(rig, task) == DONE
    first, second = seen["records"]
    assert (first["status"], first["reason"]) == ("unanswered", "aborted")
    assert (second["status"], second["reason"]) == ("unanswered", "aborted")
    assert seen["result"].withdrawn == (
        {
            "conversationId": seen["child"],
            "id": second["id"],
            "mode": "followUp",
            "content": "two",
        },
    )
    assert wire.calls == []
    child = seen["child"]
    (generation,) = generations(rig.session, rig.storage, child)
    assert generation["state"]["outcome"]["status"] == "aborted"
    failure, items = child_state(rig, child)
    assert failure["reason"] == "aborted" and items == []
    assert live_tasks(rig.session, rig.storage, child) == []


def test_background_work_is_aborted_only_when_asked(rig):
    """``abort()`` keeps a background task of the child; ``abort(background=
    True)`` marks it, runs its cleanup on the drain and waits for it."""
    seen = {}

    async def sleep(_row, runtime, _context):
        await runtime.commit(lambda _tx, _row: SLEEP)

    background = define_task(
        "drain.background", 1, lambda _: {"phase": "start"}, {"start": sleep}, cleanup
    )

    async def phase(_row, runtime, _context):
        found = []

        async def scan(tx, _row):
            found.extend(r.id for r in await tx.scan_conversations())

        await runtime.commit(scan)
        handle = await runtime.conversation(found[0])
        with pytest.raises(TypeError):
            await handle.abort(background=1)
        await handle.abort()
        seen["kept"] = await status_of(seen["background"])
        await handle.abort(background=True)
        seen["aborted"] = await status_of(seen["background"])
        await runtime.commit(lambda _tx, _row: DONE)

    async def status_of(task_id):
        return await rig.session.aread_on_line(
            lambda: rig.storage.task(task_id).to_tree()["state"]
        )

    task = start(rig, phase, Wire(), defs=(background,))
    child = owned_child(rig.session, task)
    seen["background"] = rig.session.commit(
        lambda tx: tx.create_task(
            background,
            None,
            ownership={"kind": "conversation"},
            conversation_id=child,
            background=True,
        )
    )
    assert finish(rig, task) == DONE
    assert seen["kept"]["status"] == "pending"
    assert seen["aborted"] == ABORTED


def test_aborts_outside_the_owned_subtree_refuse_unless_idle(rig):
    """The task's own conversation and a busy ownerless conversation refuse
    ``not_supported`` and mark nothing; an idle ownerless conversation
    returns. After the task ended, the handle and its submission reject."""
    seen = {}

    async def phase(row, runtime, _context):
        busy = await runtime.conversation(row["input"]["busy"])
        await busy.submit({"type": "input", "content": "elsewhere"})
        refused = []
        for handle in (await runtime.conversation(rig.conversation), busy):
            with pytest.raises(DurableProductError) as caught:
                await handle.abort()
            refused.append(caught.value.code)
        seen["refused"] = refused
        seen["calls"] = len(wire.calls)
        await (await runtime.conversation(row["input"]["idle"])).abort()
        child = await create_child(runtime)
        seen["handle"] = await runtime.conversation(child)
        seen["submission"] = await seen["handle"].submit(
            {"type": "input", "content": "x"}
        )
        await runtime.commit(lambda _tx, _row: DONE)

    def conversations(tx):
        busy = tx.create_conversation({"kind": "ownerless"}).id
        idle = tx.create_conversation({"kind": "ownerless"}).id
        configure(tx, busy, MODEL)
        return busy, idle

    busy, idle = rig.session.commit(conversations)
    wire = Wire()
    task = start(rig, phase, wire, value={"busy": busy, "idle": idle})
    assert finish(rig, task) == DONE
    assert seen["refused"] == ["not_supported", "not_supported"]
    # Nothing was marked; the busy conversation answers once the slot frees.
    assert not child_marked(rig.scheduler) and seen["calls"] == 0

    async def after():
        with pytest.raises(InvocationEnded):
            await seen["handle"].abort()
        with pytest.raises(InvocationEnded):
            await seen["submission"].abort()

    asyncio.run(after())


# -- a bound submission's abort (withdraw) ---------------------------------------


def test_a_submission_abort_withdraws_only_a_queued_one(rig):
    """Pi ``Submission.abort``: a queued input is withdrawn (``aborted``) and
    its inbox item removed; a placed one is ``already_placed`` and a settled
    one ``settled``."""
    seen = {}

    async def phase(_row, runtime, _context):
        child = await create_child(runtime)
        handle = await runtime.conversation(child)
        first = await handle.submit({"type": "input", "content": "one"})
        second = await handle.submit(
            {"type": "input", "content": "two", "whenBusy": "followUp"}
        )
        seen["results"] = [await second.abort(), await first.abort()]
        seen["second"] = await second.status()
        seen["settled"] = await first.wait()
        seen["results"].append(await first.abort())
        seen["child"] = child
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    task = start(rig, phase, wire)
    assert finish(rig, task) == DONE
    assert seen["results"] == ["aborted", "already_placed", "settled"]
    second = seen["second"]
    assert (second["status"], second["reason"]) == ("unanswered", "aborted")
    assert seen["settled"]["status"] == "done" and len(wire.calls) == 1
    entries, _rows = history(rig.session, rig.storage, seen["child"])
    assert [text_of(e) for e in entries] == ["one", "done"]
    assert child_state(rig, seen["child"]) == (None, [])


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_async_withdraw_equals_the_inbox(tmp_path, backend):
    """The async withdraw gives ``inbox.withdraw``'s results and records on
    the same states."""

    def scenario(name, apply):
        if backend == "memory":
            session = Session(MemoryStorage())
        else:
            session = Session(open_sqlite_storage(str(tmp_path / name), mode="create"))
        try:

            def setup(tx):
                cid = tx.create_conversation({"kind": "ownerless"}).id
                other = tx.create_conversation({"kind": "ownerless"}).id
                ids = []
                for status in ("queued", "placed", "settled", "missing"):
                    row = tx.create_submission(
                        {"conversationId": cid, "type": "input", "status": "queued"}
                    )
                    ids.append(row.id)
                    if status == "queued":
                        item = {"id": row.id, "mode": "followUp", "content": "x"}
                        tx.doc(INBOX, conversation_id=cid)["items"].append(item)
                    elif status == "placed":
                        entry = tx.append_entry(cid, {"kind": "app.note", "data": {}})
                        tx.place_submission(row.id, entry.id)
                    elif status == "settled":
                        tx.settle_submission(
                            row.id, {"status": "unanswered", "reason": "stale"}
                        )
                return cid, other, ids

            cid, other, ids = session.commit(setup)
            results = []
            for target, sid in [
                *((cid, s) for s in ids),
                (cid, ids[0]),
                (other, ids[1]),
            ]:
                try:
                    results.append(apply(session, target, sid))
                except DurableProductError as error:
                    results.append(error.code)
            rows = session.read_on_line(
                lambda: [session._owner.storage.submission(s).to_tree() for s in ids]
            )
            items = session.read_on_line(
                lambda: peek_document(session._owner.storage, INBOX, cid)
            )["value"]["items"]
            return results, rows, items
        finally:
            session.close(timeout=5)

    expected = scenario(
        "sync.sqlite",
        lambda session, cid, sid: session.commit(
            lambda tx: inbox.withdraw(tx, cid, sid)
        ),
    )
    actual = scenario(
        "async.sqlite",
        lambda session, cid, sid: asyncio.run(
            session.acommit(lambda tx: withdraw(tx, sid, cid))
        ),
    )
    assert actual == expected
    assert expected[0] == [
        "aborted",
        "already_placed",
        "settled",
        "incompatible",
        "settled",
        "not_found",
    ]


# -- process death ---------------------------------------------------------------

SUPERVISOR = r"""
import asyncio, os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from generation_support import Wire, definition
from pathlib import Path
from test_conversation_children import supervisor
from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.scheduler import TaskScheduler
path = sys.argv[1]
session = Session(open_sqlite_storage(path, mode="create"))
Conversations(session)

class Killing(Wire):
    def post_json(self, url, **kwargs):
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain in the request until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

def create(tx):
    root = tx.create_conversation({"kind": "ownerless"}).id
    configure(tx, root, AgentChange(model=ModelRef("openai", "gpt-test")))
    task = tx.create_task(
        supervisor, None, ownership={"kind": "conversation"},
        conversation_id=root, background=True,
    )
    tx.create_conversation({"kind": "task", "taskId": task})

session.commit(create)
generation = definition(Path(path).parent, Killing(), retry=GenerationRetry(False, 0, 0))
scheduler = TaskScheduler(session, [supervisor, generation])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


async def supervise(_row, runtime, _context):
    """Pi's background supervisor: finds its child by owner, submits with a
    stable request ID and waits."""
    found = []

    async def scan(tx, _row):
        found.extend(r.id for r in await tx.scan_conversations())

    await runtime.commit(scan)
    child = await runtime.conversation(found[0])
    draft = {"type": "input", "content": "work", "requestId": "stable"}
    settled = await (await child.submit(draft)).wait()
    if settled["status"] != "done":
        raise RuntimeError(settled["status"])
    await runtime.commit(lambda _tx, _row: DONE)


supervisor: Any = define_task(
    "drain.supervisor", 1, lambda _: {"phase": "start"}, {"start": supervise}, cleanup
)


def located(session, kind):
    """The task of ``kind``, the conversation it runs in and its child."""

    def read():
        storage = session._owner.storage
        (task,) = storage.scan_tasks(TaskQuery({"kind": kind}), 10).items
        query = ConversationQuery({"ownerTaskId": task.id})
        (child,) = storage.scan_conversations(query, 10).items
        return task.id, task.to_tree()["conversationId"], child.id

    return session.read_on_line(read)


def run_program(program, path, *args):
    result = subprocess.run(
        [sys.executable, "-c", program, str(path), os.path.dirname(__file__), *args],
        timeout=60,
        env={**os.environ, "HOME": str(path.parent)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_a_background_supervisor_resubmits_once_after_a_restart(tmp_path):
    """Pi "lets a background supervisor resubmit after a restart without
    submitting twice": a SIGKILL inside the child's request; two reopens
    read one admitted input; the rerun supervisor finds its child by owner,
    resubmits with the same request ID and completes; the root's idle wait
    never waited for it."""
    path = tmp_path / "supervisor.sqlite"
    run_program(SUPERVISOR, path)
    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            task, root, child = located(session, "drain.supervisor")
            entries, rows = history(session, session._owner.storage, child)
            assert kinds(entries) == ["pi.user"] and len(rows) == 1
        finally:
            session.close(timeout=5)
    wire = Wire()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        retry = GenerationRetry(True, 1, 1)
        scheduler = TaskScheduler(
            session, [supervisor, definition(tmp_path, wire, retry=retry)]
        )
        scheduler.open()

        async def main():
            await asyncio.wait_for(scheduler.await_idle(root), 10)
            return await asyncio.wait_for(scheduler.await_task(task), 20)

        record = asyncio.run(main())
        assert record.to_tree()["state"] == DONE
        entries, rows = history(session, session._owner.storage, child)
        assert kinds(entries) == ["pi.user", "pi.assistant"]
        assert len(rows) == 1 and len(wire.calls) == 1
    finally:
        session.close(timeout=5)


ABORT_CUT = r"""
import asyncio, os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from generation_support import Wire, definition
from pathlib import Path
from test_conversation_children import aborting
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.scheduler import TaskScheduler
path, cut = sys.argv[1], sys.argv[3]
session = Session(open_sqlite_storage(path, mode="create"))
Conversations(session)

def stop(_connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

class Cutting(Wire):
    def post_json(self, url, **kwargs):
        # The child's request runs; the task's abort commit is cut.
        setattr(sqlite, "_" + cut + "_commit", stop)
        return super().post_json(url, **kwargs)

def create(tx):
    root = tx.create_conversation({"kind": "ownerless"}).id
    configure(tx, root, AgentChange(model=ModelRef("openai", "gpt-test")))
    tx.create_task(aborting, None, ownership={"kind": "conversation"}, conversation_id=root)

session.commit(create)
wire = Cutting()
wire.release.clear()
generation = definition(Path(path).parent, wire, retry=GenerationRetry(False, 0, 0))
scheduler = TaskScheduler(session, [aborting, generation])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


async def abort_child(_row, runtime, _context):
    """Create the child once, submit with a stable key; while its request
    runs, abort it; finish with the settled status."""
    found = []

    async def scan(tx, _row):
        found.extend(r.id for r in await tx.scan_conversations())
        if not found:
            found.append((await tx.create_conversation()).id)

    await runtime.commit(scan)
    handle = await runtime.conversation(found[0])
    draft = {"type": "input", "content": "work", "requestId": "stable"}
    submission = await handle.submit(draft)
    waiting = asyncio.ensure_future(submission.wait())
    done, _pending = await asyncio.wait({waiting}, timeout=0.5)
    if not done:
        await handle.abort()
    settled = await waiting
    result = {"status": settled["status"], "reason": settled.get("reason")}
    await runtime.commit(
        lambda _tx, _row: {
            "status": "terminal",
            "outcome": {"status": "completed", "result": result},
        }
    )


aborting: Any = define_task(
    "drain.aborting", 1, lambda _: {"phase": "start"}, {"start": abort_child}, cleanup
)


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_the_abort_commit(tmp_path, cut):
    """A SIGKILL before or after ``COMMIT`` of the task's abort mark, while
    the child's request runs: two reopens read the child unmarked or
    marked; the rerun phase finds the same child and submission. Before
    the cut's commit the retried child answers; after it the marked child
    is aborted and the input settles ``unanswered`` (``aborted``)."""
    path = tmp_path / "abort.sqlite"
    run_program(ABORT_CUT, path, cut)
    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            task, _root, child = located(session, "drain.aborting")
            (generation,) = generations(session, session._owner.storage, child)
            assert generation["abortRequested"] is (cut == "after")
        finally:
            session.close(timeout=5)
    wire = Wire()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        retry = GenerationRetry(True, 1, 1)
        scheduler = TaskScheduler(
            session, [aborting, definition(tmp_path, wire, retry=retry)]
        )
        scheduler.open()
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 20))
        result = record.to_tree()["state"]["outcome"]["result"]
        entries, rows = history(session, session._owner.storage, child)
        assert len(rows) == 1
        if cut == "before":
            assert result == {"status": "done", "reason": None}
            assert kinds(entries) == ["pi.user", "pi.assistant"]
        else:
            assert result == {"status": "unanswered", "reason": "aborted"}
            assert kinds(entries) == ["pi.user"] and wire.calls == []
        query = TaskQuery({"conversationId": child})
        live = session.read_on_line(
            lambda: [
                r.id
                for r in session._owner.storage.scan_tasks(query, 10).items
                if r.to_tree()["state"]["status"] != "terminal"
            ]
        )
        assert live == []
    finally:
        session.close(timeout=5)
