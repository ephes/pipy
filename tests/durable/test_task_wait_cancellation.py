"""DE16g. Caller cancellation releases an observation of committed work."""

import asyncio
import json

import pytest
from ordinary_abort_active_core_support import Gate
from owned_completing_support import DONE, definition
from restart_policy_live_support import owner
from task_migration_support import Rig, unexpected_abort

from pipy_harness.native.durable.sqlite import open_sqlite_storage


def listener_counts(session):
    with session._owner._cond:
        return len(session._internal_listeners.copy()), len(
            session._close_listeners.copy()
        )


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("when", ["queued", "attached"])
@pytest.mark.parametrize("kind", ["task", "idle"])
def test_cancelling_one_wait_leaves_the_run_and_other_waiter(
    tmp_path, backend, when, kind
):
    rig = Rig(backend, tmp_path)
    work = Gate()
    runs = []

    async def phase(row, runtime, _context):
        runs.append(row["id"])
        await work.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    task = definition("wait.shared", phase)
    target = rig.create(task)
    scheduler = owner(rig, [task])
    session = rig.session
    trace = []

    async def exercise():
        base = listener_counts(session)
        survivor = asyncio.create_task(scheduler.await_task(target))
        await asyncio.sleep(0)
        await session.aread_on_line(lambda: None)
        attached = listener_counts(session)
        assert attached == (base[0] + 1, base[1] + 1)
        assert await asyncio.to_thread(work.entered.wait, 5)
        hold = asyncio.Event()
        entered = asyncio.Event()

        async def hold_line():
            entered.set()
            await hold.wait()

        blocker = asyncio.create_task(session.aread_on_line(hold_line))
        await entered.wait()
        other = asyncio.create_task(
            scheduler.await_task(target)
            if kind == "task"
            else scheduler.await_idle(rig.conversation)
        )
        try:
            await asyncio.sleep(0)
            if when == "queued":
                with session._owner._cond:
                    assert any(
                        other in ticket.tasks for ticket in session._owner._queue
                    )
                assert listener_counts(session) == attached
            else:
                hold.set()
                await session.aread_on_line(lambda: None)
                assert listener_counts(session) == (attached[0] + 1, attached[1] + 1)
            other.cancel("stop waiting")
            with pytest.raises(
                asyncio.CancelledError, match="stop waiting"
            ) as cancelled:
                await other
            trace.append(["cancelled", str(cancelled.value)])
            assert listener_counts(session) == attached
        finally:
            hold.set()
            await blocker
        assert not survivor.done()
        assert await asyncio.to_thread(work.entered.wait, 5)
        work.release.set()
        receipt = (await asyncio.wait_for(survivor, 5)).to_tree()
        assert receipt["state"] == DONE
        assert (await scheduler.await_task(target)).to_tree() == receipt
        await scheduler.await_idle()
        assert listener_counts(session) == base
        trace.append(["receipt", receipt])
        return receipt

    try:
        receipt = asyncio.run(exercise())
        assert runs == [target]
        rows = [write.to_tree() for batch in rig.storage.commits for write in batch]
        marks = [
            r for r in rows if r["type"] == "task" and r["value"]["abortRequested"]
        ]
        assert marks == []
        trace.append(["runs", runs, "marks", marks])
    finally:
        work.release.set()
        rig.close()
    if backend == "sqlite":
        reopened = open_sqlite_storage(str(rig.path), mode="open")
        try:
            row = reopened.task(target).to_tree()
            assert row == receipt
            trace.append(["reopened", row])
        finally:
            reopened.close()
    (tmp_path / "native-wait.json").write_text(json.dumps(trace, indent=2))


def test_idle_observes_ordinary_scope_and_task_wait_sees_completion_at_grant(tmp_path):
    rig = Rig("memory", tmp_path)
    scheduler = owner(rig, [])
    task = definition("absent", unexpected_abort)
    session = rig.session
    # The scheduler is already open when both the new conversation and its tasks publish.
    other = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    def add(tx):
        for background in (True, False):
            target = tx.create_task(
                task,
                None,
                ownership={"kind": "conversation"},
                conversation_id=other,
                background=background,
            )
        return target

    target = session.commit(add)

    async def run():
        await scheduler.await_idle(rig.conversation)
        with pytest.raises(ValueError, match="does not exist"):
            await scheduler.await_task(9999)
        all_idle = asyncio.create_task(scheduler.await_idle())
        scope_idle = asyncio.create_task(scheduler.await_idle(other))
        await asyncio.sleep(0)
        await session.aread_on_line(lambda: None)
        assert not all_idle.done() and not scope_idle.done()
        applied, release = asyncio.Event(), asyncio.Event()

        async def finish(tx):
            row = await tx.task(target)
            tx.set_task({**row.to_tree(), "state": DONE})
            applied.set()
            await release.wait()

        writer = asyncio.create_task(session.acommit(finish))
        await applied.wait()
        acquiring = asyncio.create_task(scheduler.await_task(target))
        await asyncio.sleep(0)
        release.set()
        receipt, _, _, _ = await asyncio.wait_for(
            asyncio.gather(acquiring, writer, all_idle, scope_idle), 5
        )
        assert receipt.to_tree()["state"] == DONE

    try:
        asyncio.run(run())
    finally:
        rig.close()
