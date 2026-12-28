"""DE16l. Conversation mark admission, caller-local waits and durable scope."""

import asyncio
import json
import threading
from dataclasses import replace

import pytest
from ordinary_abort_active_core_support import Gate
from ordinary_abort_support import ABORTED, MarkCommitCut
from ordinary_owned_live_support import reopen
from owned_completing_support import DONE, HELD, make_child
from restart_policy_live_support import owner
from task_migration_support import Rig, definition, sqlite_rows


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def create(rig, conv, task, *, background=False):
    return rig.session.commit(
        lambda tx: tx.create_task(
            task,
            None,
            ownership={"kind": "conversation"},
            conversation_id=conv,
            background=background,
        )
    )


def nested(rig, parent):
    return rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": parent})
    ).id


def trace(rig, tmp_path, calls, **observations):
    batches = [[write.to_tree() for write in batch] for batch in rig.storage.commits]
    (tmp_path / "native-conversation-abort.json").write_text(
        json.dumps({"calls": calls, "batches": batches, **observations}, indent=2)
    )
    return [
        {
            w["value"]["id"]
            for w in batch
            if w["type"] == "task" and w["value"]["abortRequested"]
        }
        for batch in batches
    ]


def test_cancel_after_mark_while_foreground_cleanup_is_held(rig, tmp_path):
    gate = Gate()
    entered = threading.Event()
    calls = []

    async def run(row, _runtime, context):
        calls.append(("run", row["id"]))
        entered.set()
        await context.signal.wait()

    async def abort(row, runtime, _context):
        calls.append(("abort", row["id"]))
        await gate.wait()
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("scope.foreground", phase=run), abort=abort)
    held = rig.create(task)
    scope = nested(rig, held)
    leaf = create(rig, scope, task)
    rig.change(held, lambda row: row.update(state=HELD))
    absent = definition("scope.untouched")
    background = create(rig, rig.conversation, absent, background=True)
    below = create(rig, nested(rig, background), absent)
    outside = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    other = create(rig, outside, absent)
    preserved = {id: rig.record(id) for id in (background, below, other)}
    scheduler = owner(rig, [task])

    async def exercise():
        scheduler.resume()
        assert await asyncio.to_thread(entered.wait, 5)
        aborting = asyncio.create_task(scheduler.aabort_conversation(rig.conversation))
        try:
            assert await asyncio.to_thread(gate.entered.wait, 5)
            assert not aborting.done()
            survivor = asyncio.create_task(scheduler.await_idle(rig.conversation))
            await asyncio.sleep(0)
            await rig.session.aread_on_line(lambda: None)
            aborting.cancel("stop waiting")
            with pytest.raises(asyncio.CancelledError, match="stop waiting"):
                await aborting
            assert not survivor.done()
            assert (await asyncio.to_thread(rig.record, held))["abortRequested"]
        finally:
            gate.release.set()
        await asyncio.wait_for(survivor, 5)
        await scheduler.apause()

    asyncio.run(exercise())
    assert rig.record(leaf)["state"] == ABORTED
    assert rig.record(held)["state"] == DONE
    quiet = rig.silence()
    asyncio.run(scheduler.aabort_conversation(rig.conversation))
    rig.assert_silent(quiet)
    assert calls == [("run", leaf), ("abort", leaf)]
    assert {id: rig.record(id) for id in preserved} == preserved
    assert {held, leaf} in trace(
        rig,
        tmp_path,
        calls,
        preserved=preserved,
        receipts=[rig.record(leaf), rig.record(held)],
    )


def test_inclusive_wait_uses_admitted_background_and_current_foreground(rig, tmp_path):
    cleanup, foreground = Gate(), Gate()
    calls = []

    async def finish(row, runtime, _context):
        calls.append(("run", row["id"]))
        await foreground.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    async def abort(row, runtime, _context):
        calls.append(("abort", row["id"]))
        await cleanup.wait()
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("scope.inclusive", phase=finish), abort=abort)
    outside = rig.create(definition("scope.outside"))
    scope = nested(rig, outside)
    first = create(rig, scope, task, background=True)
    inner = create(rig, nested(rig, first), task)
    direct = make_child(rig, first, task)
    scheduler = owner(rig, [task])

    async def exercise():
        aborting = asyncio.create_task(
            scheduler.aabort_conversation(scope, background=True)
        )
        try:
            assert await asyncio.to_thread(cleanup.entered.wait, 5)
            assert not aborting.done()
            late = await asyncio.to_thread(
                create, rig, scope, definition("later"), background=True
            )
            normal = await asyncio.to_thread(create, rig, scope, task)
            cleanup.release.set()
            assert await asyncio.to_thread(foreground.entered.wait, 5)
            assert not aborting.done()
            foreground.release.set()
            await asyncio.wait_for(aborting, 5)
            return late, normal
        finally:
            cleanup.release.set()
            foreground.release.set()

    late, normal = asyncio.run(exercise())
    for id in (first, inner, direct):
        assert rig.record(id)["state"] == ABORTED
    for id in (outside, late):
        row = rig.record(id)
        assert not row["abortRequested"] and row["state"]["status"] == "pending"
    assert rig.record(normal)["state"] == DONE
    assert calls[-2:] == [("abort", first), ("run", normal)]
    assert {first, inner, direct} in trace(
        rig,
        tmp_path,
        calls,
        admitted=[first, inner, direct],
        late_background=rig.record(late),
        late_foreground=rig.record(normal),
    )


@pytest.mark.parametrize("cut", ["before", "after"])
@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_reopen_either_side_of_conversation_mark(rig, tmp_path, monkeypatch, cut):
    calls = []

    async def abort(row, runtime, _context):
        calls.append(row["id"])
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("scope.reopen"), abort=abort)
    parent = rig.create(task)
    leaf = create(rig, nested(rig, parent), task)
    other = create(rig, rig.conversation, definition("untouched"), background=True)
    original = {id: rig.record(id) for id in (parent, leaf, other)}
    scheduler = owner(rig, [task])
    hook = MarkCommitCut(rig, parent, cut)
    with monkeypatch.context() as patch:
        hook.install(patch)
        with pytest.raises(RuntimeError):
            asyncio.run(scheduler.aabort_conversation(rig.conversation))
    assert hook.fired == [cut == "before"]
    reopen(rig)
    scheduler = owner(rig, [task])
    assert calls == []
    recovered = {id: rig.record(id) for id in original}
    for id in original:
        expected = {**original[id], "abortRequested": cut == "after" and id != other}
        assert recovered[id] == expected
    if cut == "before":
        asyncio.run(
            asyncio.wait_for(scheduler.aabort_conversation(rig.conversation), 5)
        )
    else:
        asyncio.run(asyncio.wait_for(scheduler.await_idle(rig.conversation), 5))
    assert calls == [leaf, parent]
    assert all(rig.record(id)["state"] == ABORTED for id in (parent, leaf))
    assert rig.record(other) == original[other]
    trace(
        rig,
        tmp_path,
        calls,
        cut=cut,
        original=original,
        recovered=recovered,
        drained=[rig.record(parent), rig.record(leaf), rig.record(other)],
    )
    settled = sqlite_rows(rig.path)
    reopen(rig)
    scheduler = owner(rig, [task])
    asyncio.run(scheduler.aabort_conversation(rig.conversation))
    assert sqlite_rows(rig.path) == settled
    assert calls == [leaf, parent]


def test_foreground_admitted_between_empty_mark_and_idle_sample(rig, monkeypatch):
    from pipy_harness.native.durable import ordinary_abort

    marked, work = Gate(), Gate()
    mark = ordinary_abort.mark_conversation

    async def hold_return(*args):
        reached = await mark(*args)
        assert not reached[0]
        await marked.wait()
        return reached

    async def finish(_row, runtime, _context):
        await work.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    task = definition("scope.late", phase=finish)
    scheduler = owner(rig, [task])
    monkeypatch.setattr(ordinary_abort, "mark_conversation", hold_return)

    async def exercise():
        aborting = asyncio.create_task(scheduler.aabort_conversation(rig.conversation))
        try:
            assert await asyncio.to_thread(marked.entered.wait, 5)
            later = await asyncio.to_thread(rig.create, task)
            marked.release.set()
            assert await asyncio.to_thread(work.entered.wait, 5)
            assert not aborting.done()
            work.release.set()
            await asyncio.wait_for(aborting, 5)
            return later
        finally:
            work.release.set()
            marked.release.set()

    row = rig.record(asyncio.run(exercise()))
    assert not row["abortRequested"] and row["state"] == DONE


def test_caller_loop_exits_during_mark_without_stranding_cleanup(rig):
    from orphan_missing_definition_support import CommitHold
    from owned_completing_support import States

    async def abort(_row, runtime, _context):
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("scope.admitted"), abort=abort)
    target = rig.create(task)
    scheduler = owner(rig, [task])
    states = States(rig)
    hold = CommitHold(rig.storage, "after")

    async def exercise():
        caller = asyncio.create_task(scheduler.aabort_conversation(rig.conversation))
        assert await asyncio.to_thread(hold.entered.wait, 5)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller

    try:
        asyncio.run(exercise())
    finally:
        hold.release.set()
    assert states.wait(target, "terminal")["state"] == ABORTED
    states.unsubscribe()


def test_mark_in_owned_conversation_settles_missing_task(rig):
    absent = definition("scope.absent")
    parent = rig.create(absent)
    scope = nested(rig, parent)
    rig.change(parent, lambda row: row.update(state=DONE))
    target = create(rig, scope, absent)
    scheduler = owner(rig, [])
    asyncio.run(asyncio.wait_for(scheduler.aabort_conversation(scope), 5))
    assert rig.record(target)["state"]["outcome"] == {
        "status": "orphaned",
        "reason": "missing_task",
    }
    assert not rig.record(parent)["abortRequested"]


def test_unsupported_scope_rolls_back_siblings(rig):
    from pipy_harness.native.durable.scheduler import UnsupportedTaskExecution

    task = definition("scope.recognized")
    other = definition("scope.drift")
    rig.create(other)
    rig.create(task)
    scheduler = owner(rig, [task, replace(other, version=2)])
    quiet = rig.silence()
    with pytest.raises(UnsupportedTaskExecution):
        asyncio.run(scheduler.aabort_conversation(rig.conversation))
    rig.assert_silent(quiet)


def test_a_reserved_root_is_marked_and_cleaned_up_with_its_siblings(rig):
    """DE43c4: a reserved root of an ownerless conversation (before DE43c4
    refused with its siblings rolled back) is marked in the same commit and
    gets its cleanup authority from that plain mark."""
    task = definition("scope.recognized")
    reserved = definition("pi.generation")
    root = rig.create(reserved)
    sibling = rig.create(task)
    scheduler = owner(rig, [task, reserved])
    asyncio.run(asyncio.wait_for(scheduler.aabort_conversation(rig.conversation), 5))
    marks = [
        {
            w["value"]["id"]
            for w in (write.to_tree() for write in batch)
            if w["type"] == "task" and w["value"]["abortRequested"]
        }
        for batch in rig.storage.commits
    ]
    assert {root, sibling} in marks
    for id in (root, sibling):
        assert rig.record(id)["state"]["status"] == "terminal"
