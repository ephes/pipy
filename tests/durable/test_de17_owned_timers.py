"""Timers armed by owned cleanup started through ``abort_owned``."""

import asyncio
import threading
from dataclasses import replace

import pytest
from de17_clock import Clock
from ordinary_abort_support import ABORTED
from owned_completing_support import DONE, make_child
from task_migration_support import Rig, definition

from pipy_harness.native.durable.scheduler import TaskScheduler


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def cleanup(end, armed, fired, runtimes):
    async def child_abort(_row, runtime, context):
        runtimes.append(runtime)
        delivered = asyncio.Event()

        def callback():
            fired.append(runtime.now())
            delivered.set()

        runtime.set_timer(callback, 1000)
        armed.set()
        if end == "fire":
            await delivered.wait()
        elif end == "close":
            await context.signal.wait()
            return
        await runtime.commit(lambda _tx, _row: ABORTED)

    return child_abort


@pytest.mark.parametrize("end", ["fire", "complete", "close"])
def test_owned_cleanup_timer_fires_and_ends_with_its_invocation(rig, end):
    clock = Clock(1000)
    armed, fired, runtimes = threading.Event(), [], []
    child_abort = cleanup(end, armed, fired, runtimes)

    async def parent_phase(_row, runtime, _context):
        await runtime.abort_owned(child)
        await runtime.commit(lambda _tx, _row: DONE)

    child_task = replace(definition("child"), abort=child_abort)
    parent_task = definition("parent", phase=parent_phase)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    scheduler = TaskScheduler(
        rig.session,
        [parent_task, child_task],
        now=lambda: clock.now,
        set_timer=lambda cb, ms: clock.arm(ms, cb).disarm,
    )
    rig.scheduler = scheduler
    scheduler.open()
    scheduler.resume()
    assert armed.wait(5)
    (timer,) = clock.timers
    assert timer.at == 2000 and timer.armed
    if end == "fire":
        clock.advance_to(2000)
        clock.fire_due()
    if end == "close":
        rig.session.close()
    else:
        final = asyncio.run(asyncio.wait_for(scheduler.await_task(parent), 5))
        assert final.to_tree()["state"] == DONE
        assert rig.record(child)["state"] == ABORTED
        asyncio.run(scheduler.apause())
    assert fired == ([2000] if end == "fire" else [])
    assert not timer.armed
    if end != "fire":
        timer.late_fire()
        if end != "close":
            asyncio.run(scheduler.apause())
        assert fired == []
    # An ended owned invocation cannot arm another timer.
    if end != "close":
        runtimes[0].set_timer(lambda: fired.append(-1), 0)()
    assert len(clock.timers) == 1
