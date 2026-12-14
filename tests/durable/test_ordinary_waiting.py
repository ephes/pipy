"""Broad real-backend waits/candidate/FIFO/cold/fault/owned-lifetime witnesses.

Semantic wait refusals use the established UnsupportedTaskExecution family.
Private TaskTx._tx use below is explicitly a native-kernel candidate fixture,
not an added public task mutation API or historical producer claim.
"""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from definition_publication_live_support import (
    Passes as PublicationPasses,
)
from definition_publication_live_support import (
    Wakes,
    idle,
    successful_waking_install,
)
from ordinary_abort_support import ABORTED, mark
from ordinary_owned_live_support import reopen
from ordinary_waiting_support import (
    DONE,
    PhaseGate,
    States,
    WaitingCommitCut,
    definition,
    start,
    waiting,
)
from orphan_missing_definition_support import (
    GraphScans,
    sqlite_document_rows,
    unrelated_history,
)
from owned_completing_support import make_child
from restart_policy_live_support import Tickets, held_line
from sqlite_child_support import Child
from task_migration_support import Rig, opener, sqlite_rows

from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.ownership import StorageOwnershipError
from pipy_harness.native.durable.scheduler import UnsupportedTaskExecution
from pipy_harness.native.durable.sqlite import open_sqlite_storage


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path, monkeypatch):
    for key in (
        "HOME",
        "PIPY_AUTH_DIR",
        "PIPY_CONFIG_HOME",
        "XDG_STATE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "TMPDIR",
    ):
        path = tmp_path / key
        path.mkdir()
        monkeypatch.setenv(key, str(path))
    monkeypatch.setenv("PIPY_NATIVE_THEME_PATH", str(tmp_path / "theme.json"))
    monkeypatch.setenv("PIPY_THEME", "pi")
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.storage.before_commit = value.storage.after_commit = None
        value.close()


def task_doc(name="waiting.saved"):
    return define_doc(
        name, 1, "task", lambda: {"n": 1}, checkpoint_when=lambda *_: False
    )


async def forbidden(*args):
    raise AssertionError("An uninstalled target must not invoke user code")


@pytest.mark.parametrize("background", [False, True])
def test_deep_terminal_owned_conversation_cycle_and_background_neighbor(
    rig, monkeypatch, background
):
    gate = PhaseGate()
    targets = {}
    calls = []

    async def first(task, runtime, context):
        gate.entered.set()
        assert await asyncio.to_thread(gate.release.wait, 10)
        bad = targets["background"] if background else targets["owner"]
        # The candidate introduces the only cycle; the stored graph is valid.
        # Candidate cycles are refused with UnsupportedTaskExecution.
        with pytest.raises(UnsupportedTaskExecution):
            await runtime.commit(lambda tx, row: waiting(bad))
        gate.refused.set()
        assert await asyncio.to_thread(gate.continue_.wait, 10)
        await runtime.commit(lambda tx, row: waiting(targets["owner"]))

    async def finish(task, runtime, context):
        calls.append(task["state"]["checkpoint"])
        await runtime.commit(lambda tx, row: DONE)

    source = definition(
        "pi.user-wait.deep", first, phases={"start": first, "finish": finish}
    )
    unavailable = definition("waiting.deep.unavailable", forbidden)
    waiter = rig.create(source)

    def build(tx):
        owner = tx.create_task(
            unavailable,
            None,
            ownership={"kind": "conversation"},
            conversation_id=rig.conversation,
        )
        conversation = tx.create_conversation({"kind": "task", "taskId": owner})
        root = tx.create_task(
            unavailable,
            None,
            ownership={"kind": "conversation"},
            conversation_id=conversation.id,
            background=background,
        )
        bridges = [root]
        previous = root
        for _ in range(139):
            previous = tx.create_task(
                unavailable, None, ownership={"kind": "task", "taskId": previous}
            )
            bridges.append(previous)
        leaf = tx.create_task(
            unavailable, None, ownership={"kind": "task", "taskId": previous}
        )
        return owner, root, bridges, leaf

    owner, root, bridges, leaf = rig.session.commit(build)

    # Create the genuine chain while live, then terminalize existing bridges.
    # No newly created work is assembled under a terminal owner.
    def mark(tx):
        ending = bridges[1:] if background else bridges
        # Read every required actual record before the first staged write.
        originals = {
            target: tx.task(target).to_tree() for target in (*ending, leaf, root)
        }
        for target in ending:
            tx.set_task({**originals[target], "state": DONE})
        tx.set_task({**originals[leaf], "state": waiting(waiter)})
        if background:
            tx.set_task({**originals[root], "state": waiting(waiter)})

    rig.session.commit(mark)
    targets.update(owner=owner, background=root)
    scans = GraphScans(rig, monkeypatch)
    states = States(rig)
    scheduler, passes = start(rig, [source], monkeypatch)
    scheduler.resume()
    try:
        assert gate.entered.wait(10)
        before = rig.silence()
        scans.pages.clear()
        gate.release.set()
        assert gate.refused.wait(10)
        rig.assert_silent(before)
        # The refusal saw the whole retained graph, more than a scan page,
        # from the scheduler's record mirror without paging Storage (DE45g2).
        assert not [page for page in scans.pages if page[0] == "scan_tasks"]
        assert len(scheduler._index) > 128
        assert calls == [] and rig.record(waiter)["state"]["status"] == "running"
        if not background:
            rig.change(leaf, lambda row: row.update(state=DONE))
        gate.continue_.set()
        assert states.wait(waiter, "waiting")["state"] == waiting(owner)
        passes.idle()
        assert rig.record(owner)["state"]["status"] == "pending"
        # A background ownership cut does not erase an explicit on dependency:
        # waiting directly on root refused above; waiting on owner is legal.
        rig.change(owner, lambda row: row.update(state=DONE))
        scheduler.resume()
        states.wait(waiter, "terminal")
        passes.idle()
        assert calls == [{"phase": "finish", "receipt": "saved"}]
        if background:
            assert rig.record(root)["state"] == waiting(waiter)
    finally:
        gate.release.set()
        gate.continue_.set()
        states.unsubscribe()


@pytest.mark.parametrize("candidate", ["cycle", "settled"])
def test_native_kernel_current_replacement_overrides_captured_wait_facts(
    rig, monkeypatch, candidate
):
    gate = PhaseGate()
    target = []
    callback_reached = []
    calls = []
    token = task_doc("waiting.candidate.saved")

    async def first(task, runtime, context):
        gate.entered.set()
        assert await asyncio.to_thread(gate.release.wait, 10)

        async def change(scope, row):
            callback_reached.append("candidate")
            # Explicit native-kernel fixture through the actual admitted
            # TaskTx/AsyncTx, not a public raw replacement method.
            tx = scope._tx
            existing = (await tx.task(target[0])).to_tree()
            draft = await scope.doc(token)
            tx.set_task(
                {
                    **existing,
                    "state": waiting(task["id"]) if candidate == "cycle" else DONE,
                }
            )
            draft["n"] = 2
            return waiting(target[0])

        if candidate == "cycle":
            with pytest.raises(UnsupportedTaskExecution):
                await runtime.commit(change)
            gate.refused.set()
            await context.signal.wait()
        else:
            await runtime.commit(change)

    async def finish(task, runtime, context):
        calls.append(task["state"]["checkpoint"])
        await runtime.commit(lambda tx, row: DONE)

    source = definition(
        "waiting.candidate", first, phases={"start": first, "finish": finish}
    )
    waiter = rig.create(source)
    other = rig.create(definition("waiting.candidate.unavailable", forbidden))
    target.append(other)
    if candidate == "settled":
        # Captured B->A is replaced with a terminal candidate before A waits B.
        rig.change(other, lambda row: row.update(state=waiting(waiter)))
    rig.session.commit(lambda tx: tx.doc(token, task_id=waiter))
    states = States(rig)
    scheduler, passes = start(rig, [source], monkeypatch)
    scheduler.resume()
    try:
        assert gate.entered.wait(10)
        before = rig.silence()
        target_before = rig.record(other)
        gate.release.set()
        if candidate == "cycle":
            assert gate.refused.wait(10)
            rig.assert_silent(before)
            assert rig.record(other) == target_before
            assert rig.session.snapshot(token, task_id=waiter).value.thaw() == {"n": 1}
            assert calls == []
        else:
            states.wait(waiter, "terminal")
            passes.idle()
            assert rig.record(other)["state"] == DONE
            assert rig.session.snapshot(token, task_id=waiter) is None
            assert calls == [{"phase": "finish", "receipt": "saved"}]
        assert callback_reached == ["candidate"]
    finally:
        gate.release.set()
        states.unsubscribe()


@pytest.mark.parametrize("order", ["wait-first", "terminal-first"])
def test_real_session_fifo_wait_and_target_settlement_have_no_lost_wake(
    rig, monkeypatch, order
):
    gate = PhaseGate()
    target = []
    line_order = []
    phases = []

    async def first(task, runtime, context):
        gate.entered.set()
        assert await asyncio.to_thread(gate.release.wait, 10)

        def commit(tx, row):
            line_order.append("wait")
            return waiting(target[0], receipt="fifo")

        await runtime.commit(commit)

    async def finish(task, runtime, context):
        phases.append(task["state"]["checkpoint"])
        await runtime.commit(lambda tx, row: DONE)

    source = definition(
        "waiting.fifo", first, phases={"start": first, "finish": finish}
    )
    waiter = rig.create(source)
    target.append(rig.create(definition("waiting.fifo.target", forbidden)))
    states = States(rig)
    scheduler, passes = start(rig, [source], monkeypatch)
    scheduler.resume()
    assert gate.entered.wait(10)
    tickets = Tickets(rig.session, monkeypatch)

    def settle():
        def change(tx):
            line_order.append("target")
            tx.set_task({**tx.task(target[0]).to_tree(), "state": DONE})

        return rig.session.commit(change)

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            with held_line(rig.session, pool):
                if order == "wait-first":
                    gate.release.set()
                    tickets.wait(1)
                    settlement = pool.submit(settle)
                else:
                    settlement = pool.submit(settle)
                    tickets.wait(1)
                    gate.release.set()
                actual = tickets.wait(2)
                assert actual[0][0] != actual[1][0]
            settlement.result(10)
        states.wait(waiter, "terminal")
        passes.idle()
        assert line_order == (
            ["wait", "target"] if order == "wait-first" else ["target", "wait"]
        )
        assert phases == [{"phase": "finish", "receipt": "fifo"}]
        assert rig.record(target[0])["state"] == DONE
    finally:
        gate.release.set()
        states.unsubscribe()


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_public_new_child_wait_is_cold_and_keeps_documents_and_checkpoint(
    rig, monkeypatch
):
    entered = threading.Event()
    children = []
    calls = []
    token = task_doc("waiting.cold.saved")

    async def child_start(task, runtime, context):
        calls.append("child-start")
        await runtime.commit(
            lambda tx, row: {"status": "running", "checkpoint": {"phase": "finish"}}
        )
        entered.set()
        await context.signal.wait()

    async def child_finish(task, runtime, context):
        calls.append("child-finish")
        await runtime.commit(lambda tx, row: DONE)

    child_source = definition(
        "waiting.cold.child",
        child_start,
        phases={"start": child_start, "finish": child_finish},
    )

    async def first(task, runtime, context):
        calls.append("parent-start")
        assert await runtime.memo("saved", {"v": 1}) == {"v": 1}

        async def create(tx, row):
            children.append(await tx.create_task(child_source, None))
            (await tx.doc(token))["n"] = 2
            return waiting(children[-1], receipt="cold")

        await runtime.commit(create)

    async def finish(task, runtime, context):
        calls.append(("parent-finish", task["state"]["checkpoint"]))
        await runtime.commit(lambda tx, row: DONE)

    source = definition(
        "waiting.cold.parent", first, phases={"start": first, "finish": finish}
    )
    waiter = rig.create(source)
    unrelated, unrelated_id = unrelated_history(rig)
    history = sqlite_document_rows(rig.path, {unrelated_id})
    scheduler, _ = start(rig, [source, child_source], monkeypatch)
    scheduler.resume()
    assert entered.wait(10)
    saved = rig.record(waiter)
    assert saved["state"] == waiting(children[0], receipt="cold")
    assert saved["memos"] == {"saved": {"v": 1}} and "restarts" not in saved
    assert rig.session.snapshot(token, task_id=waiter).value.thaw() == {"n": 2}
    rig.session.close(timeout=10)
    reopen(rig)
    assert rig.record(waiter) == saved
    states = States(rig)
    scheduler, passes = start(rig, [source, child_source], monkeypatch)
    assert calls == ["parent-start", "child-start"]
    assert rig.record(waiter) == saved
    scheduler.resume()
    states.wait(waiter, "terminal")
    passes.idle()
    assert calls == [
        "parent-start",
        "child-start",
        "child-finish",
        ("parent-finish", {"phase": "finish", "receipt": "cold"}),
    ]
    assert rig.session.snapshot(token, task_id=waiter) is None
    assert rig.session.snapshot(unrelated, conversation_id=rig.conversation) is not None
    assert sqlite_document_rows(rig.path, {unrelated_id}) == history
    states.unsubscribe()


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
@pytest.mark.parametrize("cut", ["before", "after"])
def test_waiting_real_sqlite_rollback_versus_commit_before_ack_loss(
    rig, monkeypatch, cut
):
    gate = PhaseGate()
    target = []
    calls = []
    token = task_doc("waiting.cut.saved")

    async def first(task, runtime, context):
        calls.append("start")
        gate.entered.set()
        assert await asyncio.to_thread(gate.release.wait, 10)

        async def change(tx, row):
            (await tx.doc(token))["n"] = 2
            return waiting(target[0], receipt="cut")

        await runtime.commit(change)

    async def finish(task, runtime, context):
        calls.append("finish")
        await runtime.commit(lambda tx, row: DONE)

    source = definition("waiting.cut", first, phases={"start": first, "finish": finish})
    waiter = rig.create(source)
    target.append(rig.create(definition("waiting.cut.target", forbidden)))
    rig.session.commit(lambda tx: tx.doc(token, task_id=waiter))
    scheduler, _ = start(rig, [source], monkeypatch)
    scheduler.resume()
    assert gate.entered.wait(10)
    fault = WaitingCommitCut(rig, waiter, cut)
    try:
        with monkeypatch.context() as patch:
            fault.install(patch)
            gate.release.set()
            assert rig.session.wait_closed(timeout=10).kind == "failed"
    finally:
        gate.release.set()
    assert rig.session.failure is fault.error and fault.fired == [cut == "before"]
    assert len(fault.before_rows) == 1 and not scheduler._thread.is_alive()
    if cut == "before":
        assert sqlite_rows(rig.path) == fault.before_rows[0]
    reopen(rig)
    persisted = rig.record(waiter)
    assert persisted["state"] == (
        waiting(target[0], receipt="cut")
        if cut == "after"
        else {"status": "running", "checkpoint": {"phase": "start"}}
    )
    assert rig.session.snapshot(token, task_id=waiter).value.thaw() == {
        "n": 2 if cut == "after" else 1
    }
    states = States(rig)
    scheduler, passes = start(rig, [source], monkeypatch)
    assert calls == ["start"]
    scheduler.resume()
    passes.idle()
    # After real ACK loss the wait already exists: readiness observation must
    # not require a fabricated second waiting publication.
    assert rig.record(waiter)["state"] == waiting(target[0], receipt="cut")
    assert calls == (["start", "start"] if cut == "before" else ["start"])
    rig.change(target[0], lambda row: row.update(state=DONE))
    scheduler.resume()
    states.wait(waiter, "terminal")
    passes.idle()
    assert calls[-1] == "finish" and calls.count("finish") == 1
    assert rig.session.snapshot(token, task_id=waiter) is None
    states.unsubscribe()


def test_unknown_live_target_waits_for_actual_enabled_definition_publication(
    rig, monkeypatch
):
    targets = []
    calls = []

    async def first(task, runtime, context):
        calls.append("wait")
        await runtime.commit(lambda tx, row: waiting(targets[0], receipt="publication"))

    async def finish(task, runtime, context):
        calls.append("finish")
        await runtime.commit(lambda tx, row: DONE)

    async def target_phase(task, runtime, context):
        calls.append("target")
        await runtime.commit(lambda tx, row: DONE)

    source = definition(
        "waiting.publication", first, phases={"start": first, "finish": finish}
    )
    target_source = definition("waiting.publication.target", target_phase)
    waiter = rig.create(source)
    targets.append(rig.create(target_source))
    states = States(rig)
    scheduler, _ = start(rig, [source], monkeypatch)
    passes = PublicationPasses(scheduler, monkeypatch)
    wakes = Wakes(scheduler, monkeypatch)
    before = passes.checkpoint()
    scheduler.resume()
    passes.retired_after(before)
    assert rig.record(waiter)["state"] == waiting(targets[0], receipt="publication")
    assert calls == ["wait"]
    idle(scheduler)
    silent = rig.silence()
    with scheduler._guard:
        assert scheduler._enabled is True
    rig.assert_silent(silent)
    successful_waking_install(scheduler, target_source, True, passes, wakes)
    states.wait(waiter, "terminal")
    idle(scheduler)
    assert calls == ["wait", "target", "finish"]
    states.unsubscribe()


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_cancelled_close_waiter_retains_wait_and_real_finalizer_path_lease(
    rig, monkeypatch, tmp_path
):
    entered, finalizing, release, finalized = (threading.Event() for _ in range(4))
    target = []

    async def child_phase(task, runtime, context):
        await runtime.commit(
            lambda tx, row: {"status": "running", "checkpoint": {"phase": "finish"}}
        )
        entered.set()
        try:
            await context.signal.wait()
        finally:
            finalizing.set()
            assert await asyncio.to_thread(release.wait, 10)
            finalized.set()

    child_source = definition("waiting.close.child", child_phase)

    async def first(task, runtime, context):
        async def create(tx, row):
            target.append(await tx.create_task(child_source, None))
            return waiting(target[0], receipt="close")

        await runtime.commit(create)

    source = definition(
        "waiting.close.parent", first, phases={"start": first, "finish": forbidden}
    )
    waiter = rig.create(source)
    scheduler, _ = start(rig, [source, child_source], monkeypatch)
    scheduler.resume()
    assert entered.wait(10)
    saved = rig.record(waiter)
    assert saved["state"] == waiting(target[0], receipt="close")

    async def close():
        first_waiter = asyncio.create_task(rig.session.aclose())
        assert await asyncio.to_thread(finalizing.wait, 10)
        first_waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first_waiter
        second_waiter = asyncio.create_task(rig.session.aclose())
        assert rig.session.end is None and not finalized.is_set()
        opener(rig.path, tmp_path, "ordinary-wait-finalizer", "refused")
        with pytest.raises(StorageOwnershipError):
            open_sqlite_storage(str(rig.path), mode="open")
        release.set()
        await asyncio.wait_for(second_waiter, 10)
        assert (await rig.session.await_closed()).kind == "closed"

    try:
        asyncio.run(close())
    finally:
        release.set()
    assert finalized.is_set() and not scheduler._thread.is_alive()
    opener(rig.path, tmp_path, "ordinary-wait-closed", "opened")
    cold = open_sqlite_storage(str(rig.path), mode="open")
    try:
        assert cold.task(waiter).to_tree() == saved
        assert cold.task(target[0]).to_tree()["state"] == {
            "status": "pending",
            "checkpoint": {"phase": "finish"},
        }
    finally:
        cold.close()


FAILED = {
    "status": "terminal",
    "outcome": {"status": "failed", "error": {"message": "declined"}},
}


def fail_fast(*members):
    return {
        **waiting(*members),
        "policy": "failFast",
        "checkpoint": {"phase": "finish", "members": list(members)},
    }


async def finish_with_receipts(task, runtime, context):
    ids = task["state"]["checkpoint"]["members"]
    receipts = await runtime.outcomes(ids, context)
    await runtime.commit(
        lambda tx, row: {
            "status": "terminal",
            "outcome": {
                "status": "completed",
                "result": receipts,
            },
        }
    )


async def abort_member(task, runtime, _context):
    await runtime.commit(lambda tx, row: ABORTED)


def save_fail_fast_trace(path, rig, **observations):
    batches = [[write.to_tree() for write in batch] for batch in rig.storage.commits]
    path.write_text(json.dumps({**observations, "batches": batches}, indent=2))


def test_fail_fast_empty_wait_aborts_from_its_checkpoint(rig, monkeypatch):
    entries = []
    wait = fail_fast()

    async def abort(task, runtime, ctx):
        entries.append(task["state"]["checkpoint"])
        await abort_member(task, runtime, ctx)

    leaf = replace(definition("checkout", forbidden), abort=abort)
    id = rig.create(leaf)
    rig.change(id, lambda row: row.update(state=wait))
    scheduler, _ = start(rig, [leaf], monkeypatch)
    assert mark(scheduler, id) == "marked"
    if rig.backend == "sqlite":
        reopen(rig)
        scheduler, _ = start(rig, [leaf], monkeypatch)
    saved = rig.record(id)
    assert saved["state"] == wait and saved["abortRequested"]
    states = States(rig)
    scheduler.resume()
    assert states.wait(id, "terminal")["state"] == ABORTED
    assert entries == [wait["checkpoint"]]
    states.unsubscribe()


def test_fail_fast_held_failure_marks_only_the_wait_subset(rig, monkeypatch, tmp_path):
    ids = {}
    draining, release = threading.Event(), threading.Event()

    async def hold_cleanup(task, runtime, ctx):
        draining.set()
        assert await asyncio.to_thread(release.wait, 10)
        await abort_member(task, runtime, ctx)

    leaf = replace(definition("payment.leaf", forbidden), abort=hold_cleanup)
    sibling = replace(definition("payment.sibling", forbidden), abort=abort_member)
    outside = definition("payment.outside", forbidden)

    async def decline(task, runtime, ctx):
        async def change(tx, row):
            ids["leaf"] = await tx.create_task(leaf, None)
            return {"status": "running", "checkpoint": {"phase": "decide"}}

        await runtime.commit(change)

    async def decide(task, runtime, ctx):
        await runtime.commit(lambda tx, row: FAILED)

    payment = definition(
        "payment.declined", decline, phases={"start": decline, "decide": decide}
    )

    async def checkout(task, runtime, ctx):
        async def create(tx, row):
            for name, child in (
                ("failed", payment),
                ("sibling", sibling),
                ("second", sibling),
                ("outside", outside),
            ):
                ids[name] = await tx.create_task(child, None)
            return fail_fast(
                ids["second"], ids["failed"], ids["sibling"], ids["second"]
            )

        await runtime.commit(create)

    parent = definition(
        "checkout", checkout, phases={"start": checkout, "finish": finish_with_receipts}
    )
    root = rig.create(parent)
    states = States(rig)
    scheduler, _ = start(rig, [parent, payment, sibling, leaf], monkeypatch)
    scheduler.resume()
    try:
        assert draining.wait(10)
        barrier = {name: rig.record(id) for name, id in {"parent": root, **ids}.items()}
        assert barrier["failed"]["state"] == {**FAILED, "status": "completing"}
        assert barrier["sibling"]["state"] == barrier["second"]["state"] == ABORTED
        assert barrier["parent"]["state"] == fail_fast(
            ids["second"], ids["failed"], ids["sibling"], ids["second"]
        )
        assert {k for k, row in barrier.items() if row["abortRequested"]} == {
            "sibling",
            "second",
            "leaf",
        }
    finally:
        release.set()
    states.wait(root, "completing")
    result = [
        ABORTED["outcome"],
        FAILED["outcome"],
        ABORTED["outcome"],
        ABORTED["outcome"],
    ]
    held = rig.record(root)["state"]
    assert held == {
        "status": "completing",
        "outcome": {"status": "completed", "result": result},
    }
    assert rig.record(ids["outside"]) == barrier["outside"]
    rig.change(ids["outside"], lambda row: row.update(state=DONE))
    assert states.wait(root, "terminal")["state"] == {**held, "status": "terminal"}
    states.unsubscribe()
    save_fail_fast_trace(
        tmp_path / "native-held.json", rig, barrier=barrier, receipts=result
    )


def test_fail_fast_sequential_subsets(rig, monkeypatch, tmp_path):
    member = definition("payment.pending", forbidden)
    ids = []
    rounds = []

    async def checkout(task, runtime, ctx):
        async def create(tx, row):
            for _ in range(3):
                ids.append(await tx.create_task(member, None))
            return waiting(ids[0], phase="next")

        await runtime.commit(create)

    async def next_subset(task, runtime, ctx):
        rounds.append(task["state"]["checkpoint"])
        for unavailable in (ids[2], 10**9):
            with pytest.raises(ValueError, match="is not terminal"):
                await runtime.outcomes([ids[1], unavailable], ctx)
        detached = await runtime.outcomes([ids[1]], ctx)
        detached[0]["result"] = "local copy"
        await runtime.commit(lambda tx, row: fail_fast(ids[2], ids[1]))

    parent = definition(
        "checkout",
        checkout,
        phases={
            "start": checkout,
            "next": next_subset,
            "finish": finish_with_receipts,
        },
    )
    root = rig.create(parent)
    states = States(rig)
    scheduler, _ = start(rig, [parent], monkeypatch)
    scheduler.resume()
    states.wait(root, "waiting")

    # The second member finishes while only the first is awaited.
    def complete(index):
        rig.change(
            ids[index],
            lambda row: row.update(
                state={
                    "status": "terminal",
                    "outcome": {"status": "completed", "result": index},
                }
            ),
        )

    complete(1)
    assert rig.record(root)["state"] == waiting(ids[0], phase="next")
    complete(0)
    with states.condition:
        assert states.condition.wait_for(
            lambda: any(
                row["id"] == root and row["state"] == fail_fast(ids[2], ids[1])
                for row in states.rows
            ),
            10,
        )
    assert rig.record(root)["state"] == fail_fast(ids[2], ids[1])
    complete(2)
    states.wait(root, "terminal")
    states.unsubscribe()
    assert rounds == [waiting(phase="next")["checkpoint"]]
    result = rig.record(root)["state"]["outcome"]["result"]
    assert result == [{"status": "completed", "result": i} for i in (2, 1)]
    assert not any(rig.record(id)["abortRequested"] for id in (root, *ids))
    save_fail_fast_trace(tmp_path / "native-subsets.json", rig, receipts=result)


@pytest.mark.parametrize(
    "outcome",
    [
        FAILED["outcome"],
        {"status": "faulted", "error": {"message": "fault"}},
        {"status": "orphaned", "reason": "missing_task"},
        {"status": "aborted"},
    ],
    ids=["failed", "faulted", "orphaned", "aborted"],
)
def test_fail_fast_active_subset_member_receives_its_mark(
    rig, monkeypatch, tmp_path, outcome
):
    entered = threading.Event()
    signals = []

    async def active(task, runtime, ctx):
        entered.set()
        await ctx.signal.wait()
        signals.append(
            (await asyncio.to_thread(rig.record, task["id"]))["abortRequested"]
        )

    member = replace(definition("payment.running", active), abort=abort_member)
    absent = definition("payment.pending", forbidden)
    parent = definition("checkout", forbidden, phases={"finish": finish_with_receipts})
    root = rig.create(parent)
    first, second = (make_child(rig, root, source) for source in (member, absent))
    rig.change(root, lambda row: row.update(state=fail_fast(second, first)))
    scheduler, passes = start(rig, [parent, member], monkeypatch)
    scheduler.resume()
    assert entered.wait(10)
    rig.change(
        second, lambda row: row.update(state={"status": "terminal", "outcome": outcome})
    )
    passes.idle()
    assert signals == [True]
    result = rig.record(root)["state"]["outcome"]["result"]
    assert result == [outcome, ABORTED["outcome"]]
    save_fail_fast_trace(tmp_path / "native-active.json", rig, receipts=result)


def test_fail_fast_marks_during_unrelated_cleanup(rig, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    async def hold_cleanup(task, runtime, ctx):
        entered.set()
        assert await asyncio.to_thread(release.wait, 10)
        await abort_member(task, runtime, ctx)

    other = replace(definition("other", forbidden), abort=hold_cleanup)
    other_id = rig.create(other)
    rig.change(other_id, lambda row: row.update(abortRequested=True))
    member = replace(definition("payment", forbidden), abort=abort_member)
    parent = definition("checkout", forbidden, phases={"finish": finish_with_receipts})
    root = rig.create(parent)
    failed, sibling = (make_child(rig, root, member) for _ in range(2))
    rig.change(root, lambda row: row.update(state=fail_fast(sibling, failed)))
    states = States(rig)
    scheduler, _ = start(rig, [other, parent, member], monkeypatch)
    scheduler.resume()
    try:
        assert entered.wait(10)
        rig.change(failed, lambda row: row.update(state=FAILED))
        assert states.wait(sibling, "pending")["abortRequested"]
        assert rig.record(other_id)["state"]["status"] == "running"
    finally:
        release.set()
    assert states.wait(root, "terminal")["state"]["outcome"]["result"] == [
        ABORTED["outcome"],
        FAILED["outcome"],
    ]
    states.unsubscribe()


def test_fail_fast_background_member_keeps_its_mark_after_parent_cleanup(
    rig, monkeypatch
):
    entries = []

    async def abort(task, runtime, ctx):
        entries.append(task["id"])
        await abort_member(task, runtime, ctx)

    work = replace(definition("checkout.work", forbidden), abort=abort)
    parent = rig.create(work)
    failed, sibling = (make_child(rig, parent, work) for _ in range(2))
    # Task-owned background rows are representable by native record replacement.
    # An explicit wait names this member even though a parent abort cuts its edge.
    rig.change(sibling, lambda row: row.update(background=True))
    rig.change(parent, lambda row: row.update(state=fail_fast(failed, sibling)))
    rig.change(failed, lambda row: row.update(state=FAILED))
    scheduler, passes = start(rig, [work], monkeypatch)
    assert mark(scheduler, parent) == "marked"
    assert not rig.record(sibling)["abortRequested"]
    scheduler.resume()
    passes.idle()
    assert rig.record(parent)["state"] == ABORTED
    assert (
        rig.record(sibling)["abortRequested"]
        and rig.record(sibling)["state"] == ABORTED
    )
    assert entries == [parent, sibling]


FAILURE_CUT = """
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.session_core import Session
path, target, failed = sys.argv[1:]
session = Session(sqlite.open_sqlite_storage(path, mode="open"))
def stop(connection):
    say("committed", in_transaction=connection.in_transaction)
    os._exit(73)
sqlite._after_commit = stop
def change(tx):
    tx.set_task({**tx.task(int(target)).to_tree(), "state": json.loads(failed)})
session.commit(change)
"""


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_fail_fast_reopens_between_failure_and_sibling_mark(rig, monkeypatch, tmp_path):
    member = replace(definition("payment", forbidden), abort=abort_member)
    parent = definition("checkout", forbidden, phases={"finish": finish_with_receipts})
    root = rig.create(parent)
    first, second = (make_child(rig, root, member) for _ in range(2))
    wait = fail_fast(second, first)
    rig.change(root, lambda row: row.update(state=wait))
    rig.close()
    with Child(
        FAILURE_CUT, str(rig.path), str(first), json.dumps(FAILED), home=tmp_path
    ) as child:
        assert child.expect("committed")["in_transaction"] is False
        assert child.wait() == 73
        evidence = child.evidence()
    reopen(rig)
    scheduler, passes = start(rig, [parent, member], monkeypatch)
    saved = [rig.record(id) for id in (root, first, second)]
    assert [row["abortRequested"] for row in saved] == [False, False, False]
    assert [row["state"] for row in saved] == [
        wait,
        FAILED,
        {"status": "pending", "checkpoint": {"phase": "start"}},
    ]
    scheduler.resume()
    passes.idle()
    final = [rig.record(id) for id in (root, first, second)]
    assert [row["abortRequested"] for row in final] == [False, False, True]
    assert final[0]["state"]["outcome"]["result"] == [
        ABORTED["outcome"],
        FAILED["outcome"],
    ]
    assert final[1] == saved[1] and final[2]["state"] == ABORTED
    save_fail_fast_trace(
        tmp_path / "native-reopen.json", rig, process=evidence, saved=saved, final=final
    )
    stable = sqlite_rows(rig.path)
    reopen(rig)
    scheduler, passes = start(rig, [parent, member], monkeypatch)
    scheduler.resume()
    passes.idle()
    assert sqlite_rows(rig.path) == stable
