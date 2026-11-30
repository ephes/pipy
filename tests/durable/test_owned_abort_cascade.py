"""DE16j foreground cascade, durable child receipts, and SQLite mark boundaries."""

import asyncio
import json
import signal
import threading
from dataclasses import replace

import pytest
from ordinary_abort_active_core_support import Gate
from ordinary_abort_support import ABORTED, mark
from ordinary_owned_live_support import reopen
from ordinary_waiting_support import waiting
from owned_completing_support import DONE, States, make_child
from restart_policy_live_support import owner
from sqlite_child_support import Child
from task_migration_support import Rig, definition, sqlite_rows

from pipy_harness.native.durable.scheduler import InvocationEnded
from pipy_harness.native.durable.session_core import CommitCallback
from pipy_harness.native.durable.storage import StorageWrite

FAILED = {"status": "failed", "error": {"message": "saved failure"}}


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def conversation(rig, parent):
    return rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": parent})
    ).id


def in_conversation(rig, conv, task, value=None, *, background=False):
    return rig.session.commit(
        lambda tx: tx.create_task(
            task,
            value,
            ownership={"kind": "conversation"},
            conversation_id=conv,
            background=background,
        )
    )


def publication_batch(commit):
    return [
        change.to_tree()
        if isinstance(change, StorageWrite)
        else {"type": "document." + change.kind, "value": change.record.to_tree()}
        for change in commit.changes
    ]


def trace(rig):
    batches = []
    rig.session.observe_commits(
        CommitCallback(
            lambda publication: batches.append(publication_batch(publication))
        )
    )
    return batches


def task_rows(batch):
    return {w["value"]["id"]: w["value"] for w in batch if w["type"] == "task"}


def test_cleanup_reads_terminal_child_receipts_across_both_edges(rig, tmp_path):
    children, entries = {}, []

    async def abort(row, runtime, _context):
        receipts = [
            (await asyncio.to_thread(rig.record, child))["state"]
            for child in children[row["id"]]
        ]
        entries.append((row["id"], receipts, row["state"]["checkpoint"]))
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("cascade.work"), abort=abort)
    absent = definition("independent.work")
    parent = rig.create(task)
    child = make_child(rig, parent, task)
    conv = conversation(rig, child)
    leaf = in_conversation(rig, conv, task)
    background = in_conversation(rig, conv, absent, background=True)
    bg_child = make_child(rig, background, absent)
    foreign = rig.create(absent)
    untouched = {id: rig.record(id) for id in (background, bg_child, foreign)}
    rig.change(parent, lambda r: r.update(state=waiting(foreign)))
    rig.change(child, lambda r: r.update(state=waiting(foreign)))
    children.update({parent: [child], child: [leaf], leaf: []})
    batches = trace(rig)
    scheduler = owner(rig, [task])
    states = States(rig)
    assert mark(scheduler, parent) == "marked"
    scheduler.resume()
    assert states.wait(parent, "terminal")["state"] == ABORTED
    asyncio.run(scheduler.apause())
    assert entries == [
        (leaf, [], task.initial(None)),
        (child, [ABORTED], waiting(foreign)["checkpoint"]),
        (parent, [ABORTED], waiting(foreign)["checkpoint"]),
    ]
    assert {id: rig.record(id) for id in untouched} == untouched
    (tmp_path / "native-cascade.json").write_text(
        json.dumps(dict(entries=entries, batches=batches))
    )


MARK_PROCESS = """
import asyncio, threading
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from task_migration_support import definition
path, target, cut = sys.argv[1:]
session = Session(sqlite.open_sqlite_storage(path, mode="open"))
scheduler = TaskScheduler(session, [definition("cut.work")])
scheduler.open()
def boundary(connection):
    say("mark", in_transaction=connection.in_transaction)
    assert threading.Event().wait(30)
setattr(sqlite, "_" + cut + "_commit", boundary)
asyncio.run(scheduler.aabort_leaf(int(target)))
"""


@pytest.mark.parametrize("cut", ["before", "after"])
@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_atomic_owner_mark_reopens_passively_then_drains_once(rig, tmp_path, cut):
    calls = []

    async def abort(row, runtime, _ctx):
        calls.append(("abort", row["id"]))
        await runtime.commit(lambda _tx, _row: ABORTED)

    async def phase(row, runtime, _ctx):
        calls.append(("run", row["id"]))
        await runtime.commit(lambda _tx, _row: DONE)

    task = replace(definition("cut.work", phase=phase), abort=abort)
    parent = rig.create(task)
    child = make_child(rig, parent, task)
    leaf = in_conversation(rig, conversation(rig, child), task)
    other = rig.create(definition("unregistered"))
    original = {id: rig.record(id) for id in (parent, child, leaf, other)}
    before = sqlite_rows(rig.path)
    rig.close()
    with Child(MARK_PROCESS, str(rig.path), str(parent), cut, home=tmp_path) as process:
        assert process.expect("mark")["in_transaction"] is (cut == "before")
        process.kill_group()
        assert process.wait() == -signal.SIGKILL
        process.wait_stdout_eof()
        evidence = process.evidence()
    reopen(rig)
    expected = {
        id: {**row, "abortRequested": cut == "after" and id != other}
        for id, row in original.items()
    }
    assert {id: rig.record(id) for id in original} == expected
    if cut == "before":
        assert sqlite_rows(rig.path) == before
    batches = trace(rig)
    scheduler = owner(rig, [task])
    assert calls == [] and batches == []
    if cut == "after":
        states = States(rig)
        scheduler.resume()
        assert states.wait(parent, "terminal")["state"] == ABORTED
        asyncio.run(scheduler.apause())
        assert calls == [("abort", id) for id in (leaf, child, parent)]
        assert rig.record(other) == original[other]
        stable = sqlite_rows(rig.path)
        reopen(rig)
        owner(rig, [task])
        assert sqlite_rows(rig.path) == stable
    (tmp_path / "native-mark-cut.json").write_text(
        json.dumps(
            dict(
                cut=cut,
                process=evidence,
                original=original,
                reopened=expected,
                calls=calls,
                batches=batches,
            )
        )
    )


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_failed_derived_mark_retries_from_held_owner_on_reopen(rig, tmp_path):
    calls = []

    async def abort(row, runtime, _ctx):
        calls.append(row["id"])
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("failed.work"), abort=abort)
    parent = rig.create(task)
    conv = conversation(rig, parent)
    rig.change(
        parent,
        lambda row: row.update(state={"status": "completing", "outcome": FAILED}),
    )
    child = in_conversation(rig, conv, task)
    before = sqlite_rows(rig.path)
    error = RuntimeError("derived mark refused")

    def refuse(writes):
        rows = task_rows([w.to_tree() for w in writes])
        if child in rows and rows[child]["abortRequested"]:
            raise error

    scheduler = owner(rig, [task])
    rig.storage.before_commit = refuse
    scheduler.resume()
    assert rig.session.wait_closed(timeout=5).kind == "failed"
    assert rig.session.failure is error and calls == []
    reopen(rig)
    assert sqlite_rows(rig.path) == before
    batches = trace(rig)
    states = States(rig)
    scheduler = owner(rig, [task])
    assert batches == []
    scheduler.resume()
    assert states.wait(parent, "terminal")["state"]["outcome"] == FAILED
    asyncio.run(scheduler.apause())
    assert rig.record(child)["state"] == ABORTED and calls == [child]
    (tmp_path / "native-failed-cascade.json").write_text(
        json.dumps(dict(calls=calls, batches=batches))
    )


def test_new_failure_reaches_running_child_waiting_for_signal(rig):
    entered = threading.Event()
    calls = []

    async def phase(row, runtime, context):
        entered.set()
        await context.signal.wait()
        with pytest.raises(InvocationEnded):
            await runtime.commit(lambda _tx, _row: calls.append("late write"))
        calls.append("signal")

    async def abort(_row, runtime, _ctx):
        calls.append("abort")
        await runtime.commit(lambda _tx, _row: ABORTED)

    parent_task = definition("waiting.owner")
    child_task = replace(definition("waiting.child", phase=phase), abort=abort)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    rig.change(
        parent,
        lambda row: row.update(
            state={"status": "completing", "outcome": DONE["outcome"]}
        ),
    )
    scheduler = owner(rig, [parent_task, child_task])
    states = States(rig)
    scheduler.resume()
    assert entered.wait(5)
    rig.change(
        parent,
        lambda row: row.update(state={"status": "completing", "outcome": FAILED}),
    )
    assert states.wait(parent, "terminal")["state"]["outcome"] == FAILED
    assert rig.record(child)["state"] == ABORTED and calls == ["signal", "abort"]


def test_reparented_active_run_observes_existing_failed_ancestor(rig):
    entered = threading.Event()

    async def hold(_row, _runtime, ctx):
        entered.set()
        await ctx.signal.wait()

    async def abort(_row, runtime, _ctx):
        await runtime.commit(lambda _tx, _row: ABORTED)

    scope = definition("reparent.owner")
    task = replace(definition("reparent.child", phase=hold), abort=abort)
    parent = rig.create(scope)
    # Exact-version drift holds this failed owner while an unrelated run starts.
    make_child(rig, parent, replace(scope, version=2))
    rig.change(
        parent,
        lambda row: row.update(state={"status": "completing", "outcome": FAILED}),
    )
    child = rig.create(task)
    scheduler = owner(rig, [scope, task])
    states = States(rig)
    scheduler.resume()
    assert entered.wait(5)
    rig.change(child, lambda row: row.update(owner=parent))
    assert states.wait(child, "terminal")["state"] == ABORTED
    assert rig.record(parent)["state"] == {"status": "completing", "outcome": FAILED}


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_passive_open_preserves_drained_and_late_completing_rows(rig):
    task = definition("reopen.work")
    parent = rig.create(task)
    conv = conversation(rig, parent)
    scheduler = owner(rig, [task])
    held = {"status": "completing", "outcome": DONE["outcome"]}
    rig.change(parent, lambda row: row.update(state=held))
    assert mark(scheduler, parent) == "marked"
    child = in_conversation(rig, conv, task)
    rig.change(child, lambda row: row.update(state=held))
    before = sqlite_rows(rig.path)
    reopen(rig)
    scheduler = owner(rig, [task])
    assert sqlite_rows(rig.path) == before
    states = States(rig)
    scheduler.resume()
    assert states.wait(parent, "terminal")["state"] == DONE
    assert rig.record(child)["abortRequested"] and rig.record(child)["state"] == DONE


def test_late_child_holds_an_already_entered_abort(rig):
    cleanup = Gate()
    seen = []

    async def abort(row, runtime, _ctx):
        seen.append(row["id"])
        if len(seen) == 1:
            await cleanup.wait()
            with pytest.raises(InvocationEnded):
                await runtime.commit(lambda _tx, _row: ABORTED)
        else:
            await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("late.work"), abort=abort)
    parent = rig.create(task)
    conv = conversation(rig, parent)
    scheduler = owner(rig, [task])
    states = States(rig)
    assert mark(scheduler, parent) == "marked"
    scheduler.resume()
    try:
        assert cleanup.entered.wait(5)
        child = in_conversation(rig, conv, task)
        assert not rig.record(child)["abortRequested"]
    finally:
        cleanup.release.set()
    assert states.wait(parent, "terminal")["state"] == ABORTED
    assert rig.record(child)["state"] == ABORTED and seen == [parent, child, parent]
