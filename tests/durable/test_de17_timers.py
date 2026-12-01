"""Invocation timer ownership on the actual phase host."""

import asyncio
import threading

import pytest
from de17_clock import Clock
from test_scheduler_pause import admit
from test_scheduler_pause import owner as owner  # noqa: PLC0414

from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.tasks import define_task


def complete(value=None):
    return {"status": "terminal", "outcome": {"status": "completed", "result": value}}


async def abort(record, runtime, context):
    await runtime.commit(
        lambda *_: {"status": "terminal", "outcome": {"status": "aborted"}}
    )


@pytest.mark.parametrize("end", ["abort", "close", "complete"])
def test_disarm_and_late_fire(owner, end):
    clock = Clock(1000)
    armed, fired = threading.Event(), []
    runtimes = []

    async def phase(record, runtime, ctx):
        runtimes.append(runtime)
        runtime.set_timer(lambda: fired.append(runtime.now()), 60000)
        armed.set()
        if end == "complete":
            await runtime.commit(lambda *_: complete())
        else:
            await ctx.signal.wait()

    task = define_task("nap", 1, lambda _: {"phase": "run"}, {"run": phase}, abort)
    task_id = admit(owner, task)
    scheduler = TaskScheduler(
        owner,
        [task],
        now=lambda: clock.now,
        set_timer=lambda cb, ms: clock.arm(ms, cb).disarm,
    )
    scheduler.open()
    asyncio.run(scheduler.apause())
    assert clock.timers == []
    scheduler.resume()
    assert armed.wait(5)
    if end == "abort":
        asyncio.run(scheduler.aabort_leaf(task_id))
    if end != "close":
        asyncio.run(asyncio.wait_for(scheduler.await_task(task_id), 5))
        asyncio.run(scheduler.apause())
    else:
        owner.close()
    (timer,) = clock.timers
    assert timer.at == 61000 and not timer.armed
    timer.late_fire()
    if end != "close":
        asyncio.run(scheduler.apause())
    runtimes[0].set_timer(lambda: fired.append(-1), 0)()
    assert len(clock.timers) == 1 and fired == []


@pytest.mark.parametrize("failure", ["decline", "throw"])
def test_foreground_timer_falls_back_and_reports_once(owner, failure):
    attempts, reports = [], []
    owner._reporter = lambda report: reports.append(report.error)

    def broken(callback, delay):
        attempts.append(delay)
        if failure == "throw":
            raise ValueError("timer unavailable")

    async def phase(record, runtime, ctx):
        for _ in range(2):
            fired = asyncio.Event()
            runtime.set_timer(fired.set, 1)
            await asyncio.wait_for(fired.wait(), 2)
        await runtime.commit(lambda *_: complete())

    task = define_task("pace", 1, lambda _: {"phase": "run"}, {"run": phase}, abort)
    task_id = admit(owner, task)
    scheduler = TaskScheduler(owner, [task], set_timer=broken)
    scheduler.open()
    receipt = asyncio.run(asyncio.wait_for(scheduler.await_task(task_id), 5)).to_tree()
    assert receipt["state"] == complete()
    assert attempts == [1, 1] and len(reports) == 1
