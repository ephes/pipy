"""DE31j2: a pause while an owned drain runs the work its invocation awaits.

A pause retains the work an admitted owner needs (``_can_dispatch(owner)``),
so an owned drain keeps reserving while paused (DE31c, DE31i). Its per-row
rules must ask that same rule: a child task at its restart limit is faulted
(``_cut_off``) and a child of an older version is migrated (``_fit``), as when
enabled; otherwise the awaited child is skipped, the wait never returns, the
invocation never ends and ``apause()`` never returns. Over Memory and SQLite,
for a foreground invocation (it holds the main slot) and a background one
(it parks, DE31i), with a reopen that reads the settled child back.
"""

from __future__ import annotations

import asyncio
import threading

import pytest
from generation_support import Wire, definition
from task_migration_support import Rig
from test_conversation_handles import ABORTED, DONE, reopen

from pipy_harness.native.durable.background_lane import parked
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.tasks import define_task

NO_RETRY = GenerationRetry(False, 0, 0)


async def cleanup(_row, runtime, _context):
    await runtime.commit(lambda _tx, _row: ABORTED)


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    value.tmp = tmp_path
    try:
        yield value
    finally:
        value.close()


@pytest.mark.parametrize("background", [False, True], ids=["main", "parked"])
@pytest.mark.parametrize("rule", ["restart_limit", "migration", "abort"])
def test_a_pause_settles_an_awaited_child_on_the_owned_drain(rig, rule, background):
    """The invocation waits for idle of a conversation it owns, whose task
    is at its restart limit (or of an older version), or aborts it; the
    pause arrives before the wait. The owned drain faults the child
    (migrates and runs it, runs its abort handler), the wait returns, the
    invocation completes and the pause returns."""
    started, gate = threading.Event(), threading.Event()
    seen = {}

    async def waiter_phase(_row, runtime, _context):
        started.set()
        assert await asyncio.to_thread(gate.wait, 10)
        handle = await runtime.conversation(holder["child"])
        await (handle.abort() if rule == "abort" else handle.wait_for_idle())
        if background:
            seen["parked"] = _row["id"] in {i.task_id for i in parked(scheduler)}
        await runtime.commit(lambda _tx, _row: DONE)

    async def child_phase(_row, runtime, _context):
        seen["child ran"] = True
        await runtime.commit(lambda _tx, _row: DONE)

    waiter_def = define_task(
        "owned.waiter",
        1,
        lambda _: {"phase": "start"},
        {"start": waiter_phase},
        cleanup,
    )
    old_child = define_task(
        "owned.child", 1, lambda _: {"phase": "start"}, {"start": child_phase}, cleanup
    )
    child_def = define_task(
        "owned.child",
        2 if rule == "migration" else 1,
        lambda _: {"phase": "start"},
        {"start": child_phase},
        cleanup,
        migrate=lambda value, checkpoint, _version: {
            "input": value,
            "checkpoint": checkpoint,
        },
    )
    holder = {}

    def create(tx):
        waiter = tx.create_task(
            waiter_def,
            None,
            ownership={"kind": "conversation"},
            conversation_id=rig.conversation,
            background=background,
        )
        child = tx.create_conversation({"kind": "task", "taskId": waiter}).id
        cut = tx.create_task(
            old_child, None, ownership={"kind": "conversation"}, conversation_id=child
        )
        return waiter, child, cut

    task, holder["child"], cut = rig.session.commit(create)
    if rule == "restart_limit":
        rig.change(cut, lambda row: row.update(restarts=3))
    rig.scheduler = scheduler = TaskScheduler(
        rig.session,
        [waiter_def, child_def, definition(rig.tmp, Wire(), retry=NO_RETRY)],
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
    assert seen.get("parked", True)
    if rule != "migration":
        assert "child ran" not in seen
    else:
        assert seen["child ran"] is True
    assert rig.session.failure is None

    session, storage = reopen(rig)
    try:
        child = session.read_on_line(lambda: storage.task(cut).to_tree())
    finally:
        session.close(timeout=5)
        rig.scheduler = None
    if rule == "restart_limit":
        assert child["state"]["outcome"]["status"] == "faulted"
        assert child["state"]["outcome"]["error"]["detail"] == {
            "reason": "restart_limit"
        }
    elif rule == "abort":
        assert child["state"] == ABORTED
    else:
        assert child["version"] == 2
        assert child["state"] == DONE
