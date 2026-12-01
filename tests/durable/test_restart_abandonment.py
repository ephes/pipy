"""DE16n release 1.5 restart abandonment on the real reservation line."""

import asyncio
import json
from dataclasses import replace

import pytest
from ordinary_abort_support import ABORTED, mark
from ordinary_owned_live_support import reopen
from owned_completing_support import DONE, HELD, States, make_child
from restart_policy_live_support import owner
from task_migration_support import ObservedStorage, Rig, definition, observe_reservation

from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session_core import Session

ORPHAN = {
    "status": "terminal",
    "outcome": {"status": "orphaned", "reason": "missing_task"},
}


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def flagged(rig, task, parent=None):
    ownership = (
        {"kind": "conversation"}
        if parent is None
        else {"kind": "task", "taskId": parent}
    )
    return rig.session.commit(
        lambda tx: tx.create_task(
            task,
            None,
            ownership=ownership,
            conversation_id=rig.conversation,
            abandon_on_restart=True,
        )
    )


def work(calls):
    async def phase(row, runtime, _context):
        calls.append(("run", row["id"]))
        await runtime.commit(lambda _tx, _row: DONE)

    async def abort(row, runtime, _context):
        calls.append((row.get("abortReason", "request"), row["id"]))
        await runtime.commit(lambda _tx, _row: ABORTED)

    return replace(definition("abandon.work", phase=phase), abort=abort)


def rows(rig, *ids):
    return [rig.record(id) for id in ids]


def reopen_session(rig):
    if rig.backend == "sqlite":
        reopen(rig)
    else:
        # MemoryStorage.close ends the instance. Carry the immutable published
        # snapshot into a fresh in-process store; only SQLite reopens a file.
        snapshot = rig.snapshot()
        rig.close()
        inner = MemoryStorage()
        inner._state = snapshot
        rig.storage = ObservedStorage(inner)
        rig.session = Session(rig.storage)


def test_first_pass_only_marks_work_captured_at_open(rig, tmp_path):
    calls = []
    task = work(calls)
    old = flagged(rig, task)
    rig.change(old, lambda row: row.update(restarts=4))
    control = rig.create(task)
    scheduler = owner(rig, [task])
    fresh = flagged(rig, task)
    original = rows(rig, old, control, fresh)
    assert not any(row["abortRequested"] for row in original)
    _, _, passes = observe_reservation(scheduler)
    states = States(rig)
    scheduler.resume()
    states.wait(control, "terminal")
    asyncio.run(scheduler.apause())
    assert passes[0] is None
    assert states.rows[0] == {
        **{k: v for k, v in original[0].items() if k != "restarts"},
        "abortRequested": True,
        "abortReason": "restart",
    }
    scheduler.resume()
    states.wait(fresh, "terminal")
    asyncio.run(scheduler.apause())
    assert calls == [("restart", old), ("run", control), ("run", fresh)]
    (tmp_path / "native-first-pass.json").write_text(
        json.dumps(
            {
                "before": original,
                "publications": states.rows,
                "reservations": passes,
                "calls": calls,
            }
        )
    )


def test_upgrade_down_tree_holds_missing_child_across_reopen(rig, tmp_path):
    calls = []
    task = work(calls)
    owner(rig, [task])
    top = rig.create(task)
    middle = flagged(rig, task, top)
    leaf = make_child(rig, middle, definition("missing"))
    # Pi may enter the top's dormant phase. Hold it on its owned work on the
    # native single slot, so an unrelated normal reservation cannot block cleanup.
    rig.change(
        top,
        lambda row: row.update(
            state={
                "status": "waiting",
                "checkpoint": task.initial(None),
                "policy": "allSettled",
                "on": [middle],
            }
        ),
    )
    ids = top, middle, leaf
    before = rows(rig, *ids)
    reopen_session(rig)
    scheduler = owner(rig, [task])
    assert rows(rig, *ids) == before
    control = rig.create(task)
    states = States(rig)
    scheduler.resume()
    states.wait(control, "terminal")
    asyncio.run(scheduler.apause())
    marked = rows(rig, *ids)
    assert marked == [
        before[0],
        *(
            {**row, "abortRequested": True, "abortReason": "restart"}
            for row in before[1:]
        ),
    ]
    assert scheduler.inspect_task(leaf).reason == "definition_missing"
    reopen_session(rig)
    scheduler = owner(rig, [task])
    reopened = rows(rig, *ids)
    assert reopened == marked
    second_control = rig.create(task)
    states = States(rig)
    scheduler.resume()
    states.wait(second_control, "terminal")
    asyncio.run(scheduler.apause())
    assert rows(rig, *ids) == marked
    assert mark(scheduler, top) == "marked"
    requested = rows(rig, *ids)
    assert requested == [{**row, "abortRequested": True} for row in before]
    states = States(rig)
    scheduler.resume()
    states.wait(top, "terminal")
    final = rows(rig, *ids)
    assert [row["state"] for row in final] == [ABORTED, ABORTED, ORPHAN]
    assert calls == [
        ("run", control),
        ("run", second_control),
        ("request", middle),
        ("request", top),
    ]
    reopen_session(rig)
    owner(rig, [task])
    assert rows(rig, *ids) == final
    (tmp_path / "native-upgrade.json").write_text(
        json.dumps(
            {
                "before": before,
                "marked": marked,
                "second_open": reopened,
                "requested": requested,
                "final": final,
                "calls": calls,
            }
        )
    )


@pytest.mark.parametrize(
    "outcome", [HELD["outcome"], {"status": "failed", "error": {"message": "saved"}}]
)
def test_flagged_holder_keeps_decision(rig, outcome):
    calls = []
    task = work(calls)
    holder = flagged(rig, task)
    child = make_child(rig, holder, task)
    rig.change(
        holder,
        lambda row: row.update(state={"status": "completing", "outcome": outcome}),
    )
    scheduler = owner(rig, [task])
    states = States(rig)
    scheduler.resume()
    terminal = states.wait(holder, "terminal")
    assert terminal.get("abortReason") == "restart"
    assert terminal["state"]["outcome"] == outcome
    assert calls == [
        ("restart" if outcome["status"] == "completed" else "request", child)
    ]
    assert rig.record(child)["state"] == ABORTED


def test_same_pass_failfast_overrides_inherited_restart(rig):
    task = definition()
    parent = flagged(rig, task)
    failed = make_child(rig, parent, task)
    sibling = make_child(rig, parent, task)
    other = make_child(rig, parent, task)
    rig.change(failed, lambda row: row.update(state=ABORTED))
    rig.change(
        parent,
        lambda row: row.update(
            state={
                "status": "waiting",
                "checkpoint": task.initial(None),
                "on": [failed, sibling],
                "policy": "failFast",
            }
        ),
    )
    scheduler = owner(rig, [])
    states = States(rig)
    scheduler.resume()
    assert states.wait(sibling, "terminal")["state"] == ORPHAN
    assert "abortReason" not in rig.record(sibling)
    assert all("abortReason" not in row for row in states.rows if row["id"] == sibling)
    assert rig.record(other)["abortReason"] == "restart"
    assert rig.record(parent)["abortReason"] == "restart"


def test_reopened_abort_cutoff_precedes_missing_definition(rig):
    target = flagged(rig, definition())
    rig.change(
        target,
        lambda row: row.update(
            abortRequested=True,
            abortReason="restart",
            restarts=1,
            state={**row["state"], "status": "running"},
        ),
    )
    scheduler = owner(rig, [], limit=2)
    assert rig.record(target)["restarts"] == 2
    _, _, passes = observe_reservation(scheduler)
    states = States(rig)
    scheduler.resume()
    terminal = states.wait(target, "terminal")
    assert passes[0] is None
    assert terminal["state"]["outcome"] == {
        "status": "faulted",
        "error": {
            "message": f"Abort handler of task {target} (migration.work) was cut off 2 times",
            "detail": {"reason": "restart_limit"},
        },
    }


def test_missing_definition_installed_after_restart(rig):
    calls = []
    task = work(calls)
    target = flagged(rig, task)
    control = work([])
    control = replace(control, name="independent")
    ready = rig.create(control)
    scheduler = owner(rig, [control])
    states = States(rig)
    scheduler.resume()
    states.wait(ready, "terminal")
    assert rig.record(target)["abortReason"] == "restart"
    assert scheduler.inspect_task(target).reason == "definition_missing"
    asyncio.run(scheduler.apause())
    assert scheduler.install_definition(task)
    scheduler.resume()
    assert states.wait(target, "terminal")["state"] == ABORTED
    assert calls == [("restart", target)]


def test_open_snapshot_rereads_settled_and_explicitly_marked_rows(rig):
    calls = []
    task = work(calls)
    parent = rig.create(task)
    child = flagged(rig, task, parent)
    settled = flagged(rig, task)
    scheduler = owner(rig, [task])
    rig.change(settled, lambda row: row.update(state=DONE))
    assert mark(scheduler, parent) == "marked"
    rig.change(child, lambda row: row.update(restarts=1))
    original = rig.record(settled)
    _, _, passes = observe_reservation(scheduler)
    states = States(rig)
    scheduler.resume()
    assert states.wait(parent, "terminal")["state"] == ABORTED
    assert passes[0] is None
    assert rig.record(settled) == original
    assert calls == [("request", child), ("request", parent)]
    assert states.rows[0]["id"] == child
    assert states.rows[0]["state"]["status"] == "running"
    assert states.rows[0]["restarts"] == 1


def test_abort_owned_keeps_missing_child_waiting_for_cleanup(rig, monkeypatch):
    import threading

    from pipy_harness.native.durable import ordinary_abort

    # Observe the actual owner-bound mark decision on the line. An explicit
    # request queued afterwards must see the child's retained restart mark.
    owner_marked = threading.Event()
    original = ordinary_abort.public_mark

    async def observe(scheduler, tx, task_id, owner=None):
        result = await original(scheduler, tx, task_id, owner)
        if owner is not None:
            owner_marked.set()
        return result

    monkeypatch.setattr(ordinary_abort, "public_mark", observe)

    async def parent_phase(_row, runtime, _context):
        await runtime.abort_owned(child)
        await runtime.commit(lambda _tx, _row: DONE)

    parent_task = definition("owner", phase=parent_phase)
    parent = rig.create(parent_task)
    child = flagged(rig, definition("missing"), parent)
    scheduler = owner(rig, [parent_task])
    states = States(rig)
    scheduler.resume()
    assert owner_marked.wait(5)
    assert rig.record(child)["abortReason"] == "restart"
    assert rig.record(child)["state"]["status"] == "pending"
    assert asyncio.run(scheduler.aabort_task(child)) == "marked"
    assert states.wait(parent, "terminal")["state"] == DONE
    assert rig.record(child)["state"] == ORPHAN


@pytest.mark.parametrize("restart", [False, True])
def test_model_round_respects_open_boundary(rig, tmp_path, monkeypatch, restart):
    from generation_support import admit
    from tool_support import counts, definitions

    from pipy_harness.native.durable.session_core import AsyncTx

    generation, tool, snapshot = definitions(tmp_path)
    scheduler = owner(rig, [generation] if restart else [generation, tool])
    _, _, parent = admit(rig.session, generation, snapshot)
    rig.change(parent, lambda row: row.update(abandonOnRestart=True))
    if not restart:
        # Use the persistence option when the generation admits a real tool.
        # Leave the inherited children unflagged in the restart case.
        original = AsyncTx.create_task

        def create_flagged(tx, task, value, **options):
            return original(tx, task, value, **options, abandon_on_restart=True)

        monkeypatch.setattr(AsyncTx, "create_task", create_flagged)
    states = States(rig)
    scheduler.resume()
    if restart:
        children = states.wait(parent, "waiting")["state"]["on"]
        asyncio.run(scheduler.apause())
        assert children and counts(tmp_path)["providers"] == 1
        reopen_session(rig)
        scheduler = owner(rig, [generation, tool])
        assert all(not row["abortRequested"] for row in rows(rig, parent, *children))
        states = States(rig)
        scheduler.resume()
    states.wait(parent, "terminal")
    terminal = [r.to_tree() for r in scheduler.inspect()]
    assert len(terminal) == 3
    if restart:
        assert all(row["abortReason"] == "restart" for row in terminal)
        assert all(row["state"]["outcome"]["status"] == "aborted" for row in terminal)
        assert counts(tmp_path)["calls"] == 0
        assert counts(tmp_path)["providers"] == 1
    else:
        assert all(
            row["abandonOnRestart"] and not row["abortRequested"] for row in terminal
        )
        assert all(row["state"]["outcome"]["status"] == "completed" for row in terminal)
        assert counts(tmp_path)["calls"] == 2


def test_request_on_flagged_missing_root_upgrades_while_enabled(rig):
    calls = []
    task = work(calls)
    missing = flagged(rig, definition("missing"))
    control = rig.create(task)
    scheduler = owner(rig, [task])
    states = States(rig)
    scheduler.resume()
    states.wait(control, "terminal")
    assert rig.record(missing)["abortReason"] == "restart"
    assert mark(scheduler, missing) == "marked"
    terminal = states.wait(missing, "terminal")
    assert "abortReason" not in terminal
    assert terminal["state"] == ORPHAN
    assert calls == [("run", control)]


def drift_work(calls, version, migrate=None):
    async def abort(row, runtime, _context):
        calls.append((row.get("abortReason", "request"), row["id"]))
        await runtime.commit(lambda _tx, _row: ABORTED)

    return replace(definition("drift.work", version, migrate=migrate), abort=abort)


def failing_migration(calls):
    def migrate(_value, _checkpoint, _version):
        calls.append("migrate")
        raise RuntimeError("cannot migrate")

    return migrate


# (stored version, current definition, inspection reason, orphan reason).
DRIFT = {
    "task_too_old": (2, lambda calls: drift_work(calls, 1), "stored_version_newer"),
    "missing_migration": (1, lambda calls: drift_work(calls, 2), "migration_failed"),
    "migration_failed": (
        1,
        lambda calls: drift_work(calls, 2, failing_migration(calls)),
        "migration_failed",
    ),
}
ORPHAN_REASON = {
    "task_too_old": "task_too_old",
    "missing_migration": "migration_failed",
    "migration_failed": "migration_failed",
}


def drifted_child(rig, case, calls):
    """A waiting top owns a flagged child whose definition drifted on reopen."""
    task = work(calls)
    stored, current, reason = DRIFT[case]
    owner(rig, [task, drift_work(calls, stored)])
    top = rig.create(task)
    child = flagged(rig, drift_work(calls, stored), top)
    rig.change(
        top,
        lambda row: row.update(
            state={
                "status": "waiting",
                "checkpoint": task.initial(None),
                "policy": "allSettled",
                "on": [child],
            }
        ),
    )
    return task, current(calls), reason, top, child


@pytest.mark.parametrize("case", sorted(DRIFT))
def test_restart_mark_holds_drifted_definition_across_reopen(rig, case):
    calls = []
    task, current, reason, top, child = drifted_child(rig, case, calls)
    before = rows(rig, top, child)
    reopen_session(rig)
    scheduler = owner(rig, [task, current])
    control = rig.create(task)
    states = States(rig)
    scheduler.resume()
    states.wait(control, "terminal")
    asyncio.run(scheduler.apause())
    marked = rows(rig, top, child)
    # Pi 1.5.0 orphans only an unreasoned abort mark when its definition is
    # blocked. A restart mark waits, even with the owner waiting on it.
    assert marked == [
        before[0],
        {**before[1], "abortRequested": True, "abortReason": "restart"},
    ]
    assert scheduler.inspect_task(child).reason == reason
    migrations = calls.count("migrate")
    assert migrations == (1 if case == "migration_failed" else 0)
    reopen_session(rig)
    scheduler = owner(rig, [task, current])
    assert rows(rig, top, child) == marked
    second = rig.create(task)
    states = States(rig)
    scheduler.resume()
    states.wait(second, "terminal")
    asyncio.run(scheduler.apause())
    assert rows(rig, top, child) == marked
    assert scheduler.inspect_task(child).reason == reason
    # A failed migration is not retried for the same binding of one scheduler.
    assert calls.count("migrate") == 2 * migrations
    assert mark(scheduler, top) == "marked"
    states = States(rig)
    scheduler.resume()
    assert states.wait(top, "terminal")["state"] == ABORTED
    final = rows(rig, top, child)
    assert "abortReason" not in final[1]
    assert final[1]["state"] == {
        "status": "terminal",
        "outcome": {"status": "orphaned", "reason": ORPHAN_REASON[case]},
    }
    assert [c for c in calls if c != "migrate"] == [
        ("run", control),
        ("run", second),
        ("request", top),
    ]
    reopen_session(rig)
    owner(rig, [task, current])
    assert rows(rig, top, child) == final


def test_restart_mark_drift_released_by_migrating_definition(rig):
    calls = []
    task, current, reason, top, child = drifted_child(rig, "missing_migration", calls)
    reopen_session(rig)
    scheduler = owner(rig, [task, current])
    control = rig.create(task)
    states = States(rig)
    scheduler.resume()
    states.wait(control, "terminal")
    asyncio.run(scheduler.apause())
    assert rig.record(child)["abortReason"] == "restart"
    assert scheduler.inspect_task(child).reason == reason

    def migrate(value, checkpoint, _version):
        return {"input": value, "checkpoint": checkpoint}

    assert scheduler.install_definition(drift_work(calls, 2, migrate))
    scheduler.resume()
    assert states.wait(child, "terminal")["state"] == ABORTED
    assert states.wait(top, "terminal")["state"] == DONE
    assert rig.record(child)["version"] == 2
    assert calls == [("run", control), ("restart", child), ("run", top)]
