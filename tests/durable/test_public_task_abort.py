"""Public abort boundaries on the native Session FIFO and phase host."""

import asyncio
import json
import threading
from dataclasses import replace

import pytest
from ordinary_abort_active_core_support import Gate
from ordinary_abort_support import ABORTED
from ordinary_owned_live_support import reopen
from owned_completing_support import DONE, make_child
from restart_policy_live_support import owner
from task_migration_support import Rig, definition

from pipy_harness.native.durable.scheduler import InvocationEnded


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


async def reached(event):
    assert await asyncio.to_thread(event.wait, 5)


def receipt(scheduler, target):
    return asyncio.run(asyncio.wait_for(scheduler.await_task(target), 5)).to_tree()


def test_public_abort_joins_finally_but_not_abort_handler(rig, tmp_path):
    entered, finalizing, cleanup = threading.Event(), Gate(), Gate()
    events = []

    async def phase(_row, _runtime, context):
        entered.set()
        try:
            await context.signal.wait()
        finally:
            await finalizing.wait()
            events.append("run exited")

    async def abort(_row, runtime, _context):
        events.append("abort entered")
        await cleanup.wait()
        assert not runtime.signal.cancelled
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition(phase=phase), abort=abort)
    target = rig.create(task)
    rig.change(target, lambda row: row.update(background=True))
    scheduler = owner(rig, [task])

    async def exercise():
        with pytest.raises(ValueError, match="does not exist"):
            await scheduler.aabort_task(999999)
        scheduler.resume()
        await reached(entered)
        first = asyncio.create_task(scheduler.aabort_task(target))
        try:
            await reached(finalizing.entered)
            marked = await asyncio.to_thread(rig.record, target)
            assert marked["abortRequested"] and not first.done()
            second = asyncio.create_task(scheduler.aabort_task(target))
            finalizing.release.set()
            assert await asyncio.wait_for(first, 5) == "marked"
            await reached(cleanup.entered)
            assert await asyncio.wait_for(second, 5) == "marked"
            assert await scheduler.aabort_task(target) == "marked"
            held = await asyncio.to_thread(rig.record, target)
            assert held["state"]["status"] == "running"
            return marked, held
        finally:
            finalizing.release.set()
            cleanup.release.set()

    marked, held = asyncio.run(exercise())
    terminal = receipt(scheduler, target)
    assert terminal["state"] == ABORTED
    assert asyncio.run(scheduler.aabort_task(target)) == "terminal"
    assert events == ["run exited", "abort entered"]
    (tmp_path / "native-join.json").write_text(json.dumps([marked, held, terminal]))


@pytest.mark.parametrize(
    "reason",
    ["missing_task", "task_too_old", "no_migrate", "migration_failed", "migrated"],
)
def test_blocked_resolution_and_passive_reopen(rig, reason, tmp_path):
    calls = []

    def migrate(value, checkpoint, version):
        calls.append(version)
        if reason == "migration_failed":
            raise ValueError("fixture cannot migrate")
        return {"input": value, "checkpoint": {**checkpoint, "migrated": True}}

    async def abort(row, runtime, _ctx):
        assert row["state"]["checkpoint"]["migrated"]
        await runtime.commit(lambda _tx, _row: ABORTED)

    original = definition(version=2)
    target = rig.create(original)
    if rig.backend == "sqlite":
        reopen(rig)
    installed = replace(
        original,
        version=1 if reason == "task_too_old" else 3,
        migrate=None if reason == "no_migrate" else migrate,
        abort=abort,
    )
    scheduler = owner(rig, [] if reason == "missing_task" else [installed])
    assert asyncio.run(scheduler.aabort_task(target)) == "marked"
    marked = rig.record(target)
    if reason == "migrated":
        assert marked["abortRequested"] and marked["state"]["status"] == "pending"
    else:
        expected = "migration_failed" if reason == "no_migrate" else reason
        assert marked["state"] == {
            "status": "terminal",
            "outcome": {"status": "orphaned", "reason": expected},
        }
    if rig.backend == "sqlite":
        reopen(rig)
        scheduler = owner(rig, [installed])
        assert rig.record(target) == marked
    terminal = receipt(scheduler, target)
    assert terminal["state"] == (ABORTED if reason == "migrated" else marked["state"])
    assert calls == ([2] if reason in ("migration_failed", "migrated") else [])
    assert asyncio.run(scheduler.aabort_task(target)) == "terminal"
    (tmp_path / "native-resolution.json").write_text(json.dumps([marked, terminal]))


def test_running_owner_waits_for_direct_child_receipt(rig, tmp_path):
    calls, saved = [], []
    held = Gate()

    async def child_abort(row, runtime, _ctx):
        calls.append(row["id"])
        await held.wait()
        await runtime.commit(lambda _tx, _current: ABORTED)

    async def phase(_row, runtime, _ctx):
        saved.append(runtime)
        for target in (foreign, foreign_terminal, 999999):
            with pytest.raises(ValueError, match="not owned"):
                await runtime.abort_owned(target)
        await asyncio.gather(runtime.abort_owned(child), runtime.abort_owned(child))
        assert (await asyncio.to_thread(rig.record, child))["state"] == ABORTED
        await runtime.abort_owned(child)
        calls.append("owner continued")
        await runtime.commit(lambda _tx, _row: DONE)

    child_task = replace(definition("child"), abort=child_abort)
    parent_task = definition("parent", phase=phase)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    foreign = rig.create(definition("foreign"))
    foreign_terminal = rig.create(definition("foreign.receipt"))
    rig.change(foreign_terminal, lambda row: row.update(state=DONE))
    untouched = rig.record(foreign)
    scheduler = owner(rig, [parent_task, child_task])
    scheduler.resume()
    try:
        assert held.entered.wait(5), rig.record(parent)
        assert calls == [child] and rig.record(parent)["state"]["status"] == "running"
        assert asyncio.run(scheduler.aabort_task(child)) == "marked"
    finally:
        held.release.set()
    assert receipt(scheduler, parent)["state"] == DONE
    assert calls == [child, "owner continued"] and rig.record(foreign) == untouched
    with pytest.raises(InvocationEnded):
        asyncio.run(saved[0].abort_owned(child))
    rows = [rig.record(id) for id in (parent, child, foreign, foreign_terminal)]
    if rig.backend == "sqlite":
        reopen(rig)
        scheduler = owner(rig, [parent_task, child_task])
        assert asyncio.run(scheduler.aabort_task(child)) == "terminal"
        assert rows == [
            rig.record(id) for id in (parent, child, foreign, foreign_terminal)
        ]
    (tmp_path / "native-owned.json").write_text(
        json.dumps({"calls": calls, "rows": rows})
    )


@pytest.mark.parametrize("kind", ["child", "pi.generation", "pi.tool"])
def test_abort_owned_joins_restart_cleanup_bottom_up(rig, tmp_path, kind):
    held = Gate()
    events = []

    async def phase(_row, runtime, _ctx):
        await runtime.abort_owned(child)
        record = await asyncio.to_thread(rig.record, child)
        assert record["state"] == ABORTED and record["abortReason"] == "restart"
        events.append("owner continued")
        await runtime.commit(lambda _tx, _row: DONE)

    async def cleanup(row, runtime, _ctx):
        events.append((row["id"], row["abortReason"]))
        if row["id"] == leaf:
            await held.wait()
        await runtime.commit(lambda _tx, _row: ABORTED)

    parent_task = definition("parent", phase=phase)
    child_task = replace(definition(kind), abort=cleanup)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    leaf = make_child(rig, child, child_task)
    rig.change(child, lambda row: row.update(abandonOnRestart=True))
    if rig.backend == "sqlite":
        reopen(rig)
    scheduler = owner(rig, [parent_task, child_task])
    assert not rig.record(child)["abortRequested"]
    scheduler.resume()
    try:
        assert held.entered.wait(5)
        assert rig.record(parent)["state"]["status"] == "running"
        assert rig.record(child)["state"]["status"] == "pending"
    finally:
        held.release.set()
    assert receipt(scheduler, parent)["state"] == DONE
    assert events == [(leaf, "restart"), (child, "restart"), "owner continued"]
    records = [rig.record(id) for id in (parent, child, leaf)]
    if rig.backend == "sqlite":
        reopen(rig)
        assert records == [rig.record(id) for id in (parent, child, leaf)]
    (tmp_path / "native-owned-restart.json").write_text(json.dumps(records))


def test_pausing_owner_can_drain_an_incompatible_grandchild(rig):
    gate = Gate()
    seen = []

    async def parent_phase(_row, runtime, _context):
        await gate.wait()
        await runtime.abort_owned(child)
        seen.append((await asyncio.to_thread(rig.record, child))["state"])
        await runtime.commit(lambda _tx, _row: DONE)

    async def cleanup(_row, runtime, _context):
        seen.append((await asyncio.to_thread(rig.record, leaf))["state"]["outcome"])
        await runtime.commit(lambda _tx, _row: ABORTED)

    parent_task = definition("owner", phase=parent_phase)
    child_task = replace(definition("child"), abort=cleanup)
    old = definition("leaf")
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    leaf = make_child(rig, child, replace(old, version=2))
    scheduler = owner(rig, [parent_task, child_task, old])

    unrelated = rig.create(definition("unrelated"))
    other = make_child(rig, unrelated, definition("unrelated.child"))
    before = rig.record(other)

    async def exercise():
        scheduler.resume()
        await reached(gate.entered)
        await asyncio.to_thread(
            rig.change, unrelated, lambda r: r.update(abortRequested=True)
        )
        pause = asyncio.create_task(scheduler.apause())
        await asyncio.sleep(0)
        with scheduler._guard:
            assert not scheduler._enabled
        gate.release.set()
        await asyncio.wait_for(pause, 5)

    asyncio.run(exercise())
    assert seen == [{"status": "orphaned", "reason": "task_too_old"}, ABORTED]
    assert rig.record(parent)["state"] == DONE
    assert rig.record(other) == before


@pytest.mark.parametrize("background", [False, True])
def test_marked_parent_joins_its_run_while_child_cleanup_is_held(rig, background):
    cleaning = Gate()
    exited = threading.Event()

    async def run(_row, runtime, _ctx):
        try:
            await runtime.abort_owned(child)
        except InvocationEnded:
            exited.set()

    async def cleanup(_row, runtime, _ctx):
        await cleaning.wait()
        await runtime.commit(lambda _tx, _row: ABORTED)

    async def settle(_row, runtime, _ctx):
        await runtime.commit(lambda _tx, _row: ABORTED)

    parent_task = replace(definition("owner", phase=run), abort=settle)
    child_task = replace(definition("child"), abort=cleanup)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    if background:
        rig.change(child, lambda row: row.update(background=True))
    scheduler = owner(rig, [parent_task, child_task])
    scheduler.resume()
    try:
        assert cleaning.entered.wait(5)
        assert (
            asyncio.run(asyncio.wait_for(scheduler.aabort_task(parent), 5)) == "marked"
        )
        assert exited.is_set()
        assert rig.record(child)["state"]["status"] == "running"
        if background:
            assert receipt(scheduler, parent)["state"] == ABORTED
        else:
            assert rig.record(parent)["state"]["status"] == "pending"
    finally:
        cleaning.release.set()
    assert receipt(scheduler, parent)["state"] == ABORTED


def test_cancelling_owned_wait_during_storage_still_starts_cleanup(rig):
    in_storage, release = threading.Event(), threading.Event()
    cancelled, cleaned = threading.Event(), threading.Event()
    finish = Gate()

    async def phase(_row, runtime, _context):
        waiter = asyncio.create_task(runtime.abort_owned(child))
        await reached(in_storage)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        cancelled.set()
        await finish.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    async def cleanup(_row, runtime, _ctx):
        await runtime.commit(lambda _tx, _row: ABORTED)
        cleaned.set()

    parent_task = definition("owner", phase=phase)
    child_task = replace(definition("child"), abort=cleanup)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    scheduler = owner(rig, [parent_task, child_task])

    def hold_mark(writes):
        for write in writes:
            value = write.to_tree().get("value", {})
            if (
                value.get("id") == child
                and value.get("abortRequested")
                and not in_storage.is_set()
            ):
                in_storage.set()
                assert release.wait(5)

    rig.storage.before_commit = hold_mark
    scheduler.resume()
    try:
        assert cancelled.wait(5)
        release.set()
        assert cleaned.wait(5)
        assert rig.record(parent)["state"]["status"] == "running"
    finally:
        release.set()
        finish.release.set()
    assert receipt(scheduler, parent)["state"] == DONE


@pytest.mark.parametrize("replace_binding", [False, True])
def test_abort_uses_failed_migration_evidence_for_current_binding(
    rig, monkeypatch, replace_binding
):
    from orphan_failed_migration_support import observed_failure

    target, source, calls, scheduler, _, _ = observed_failure(rig, monkeypatch)
    before = calls.checkpoint()
    if replace_binding:
        scheduler.install_definition(replace(source, version=0))
    assert asyncio.run(scheduler.aabort_task(target)) == "marked"
    assert rig.record(target)["state"]["outcome"] == {
        "status": "orphaned",
        "reason": "task_too_old" if replace_binding else "migration_failed",
    }
    assert calls.checkpoint() == before


def test_close_joins_background_child_finalizer_after_parent_receipt(rig):
    held = Gate()
    close_started = threading.Event()

    async def run(_row, runtime, _ctx):
        await runtime.abort_owned(child)
        await runtime.commit(lambda _tx, _row: DONE)

    async def abort(_row, runtime, _ctx):
        await runtime.commit(lambda _tx, _row: ABORTED)
        await held.wait()

    parent_task = definition("owner", phase=run)
    child_task = replace(definition("child"), abort=abort)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    rig.change(child, lambda row: row.update(background=True))
    scheduler = owner(rig, [parent_task, child_task])
    rig.session.subscribe_close(close_started.set)

    async def exercise():
        scheduler.resume()
        await reached(held.entered)
        assert (await asyncio.wait_for(scheduler.await_task(parent), 5)).to_tree()[
            "state"
        ] == DONE
        closer = asyncio.create_task(rig.session.aclose())
        try:
            await reached(close_started)
            assert not closer.done() and not rig.storage.closed.is_set()
        finally:
            held.release.set()
        await asyncio.wait_for(closer, 5)

    asyncio.run(exercise())


def test_owned_cleanup_driver_start_failure_seals_session(rig):
    failed = threading.Event()
    error = RuntimeError("cleanup driver unavailable")

    async def phase(_row, runtime, _context):
        loop = asyncio.get_running_loop()
        previous = loop.get_task_factory()

        def factory(loop, work, **kwargs):
            if work.cr_code.co_name == "_drive_owned":
                raise error
            return asyncio.Task(work, loop=loop, **kwargs)

        loop.set_task_factory(factory)
        try:
            await runtime.abort_owned(child)
        finally:
            loop.set_task_factory(previous)

    task = definition("parent", phase=phase)
    parent = rig.create(task)
    child_task = definition("child")
    child = make_child(rig, parent, child_task)
    scheduler = owner(rig, [task, child_task])
    rig.session.subscribe_close(failed.set)
    scheduler.resume()
    assert failed.wait(5)
    rig.close()
    assert rig.session.failure is error
