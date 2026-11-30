"""Cancellation of a genuine allSettled wait through the private scheduler."""

import pytest
from ordinary_abort_active_core_support import Gate, isolated_rig
from ordinary_abort_support import ABORTED, mark
from ordinary_waiting_support import DONE, States, definition, waiting
from restart_policy_live_support import owner, pause

from pipy_harness.native.durable.tasks import define_task


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path, monkeypatch):
    value = isolated_rig(request, tmp_path, monkeypatch)
    try:
        yield value
    finally:
        value.close()


def test_abort_retired_waiter_while_target_is_pending(rig):
    calls = []
    unwind = Gate()

    async def finish(row, runtime, _context):
        calls.append(("finish", row["id"]))
        await runtime.commit(lambda _tx, _current: DONE)

    # Keep the target pending until its definition is installed after cleanup.
    target_task = definition("wait.target", finish)
    target = rig.create(target_task)
    wait_state = waiting(target)

    async def wait(row, runtime, _context):
        calls.append(("wait", row["id"]))
        await runtime.commit(lambda _tx, _current: wait_state)
        await unwind.wait()

    async def abort(row, runtime, _context):
        calls.append(("abort", row["id"]))
        assert row["state"]["checkpoint"] == wait_state["checkpoint"]
        await runtime.commit(lambda _tx, _current: ABORTED)

    waiter_task = define_task(
        "wait.leaf",
        1,
        lambda _: {"phase": "start"},
        {"start": wait, "finish": finish},
        abort,
    )
    waiter = rig.create(waiter_task)
    target_before = rig.record(target)
    states = States(rig)
    scheduler = owner(rig, [waiter_task])
    scheduler.resume()
    try:
        assert unwind.entered.wait(10)
        before = rig.record(waiter)
        assert before["state"] == wait_state
        # The wait is committed, but its invocation still occupies the run slot.
        with pytest.raises(RuntimeError):
            mark(scheduler, waiter)
        assert rig.record(waiter) == before
    finally:
        unwind.release.set()
    pause(scheduler)

    assert mark(scheduler, waiter) == "marked"
    assert rig.record(waiter) == {**before, "abortRequested": True}
    assert mark(scheduler, waiter) == "marked"
    scheduler.resume()
    assert states.wait(waiter, "terminal")["state"] == ABORTED
    pause(scheduler)
    assert calls == [("wait", waiter), ("abort", waiter)]
    assert rig.record(target) == target_before

    assert scheduler.install_definition(target_task)
    scheduler.resume()
    assert states.wait(target, "terminal")["state"] == DONE
    pause(scheduler)
    assert calls == [("wait", waiter), ("abort", waiter), ("finish", target)]
