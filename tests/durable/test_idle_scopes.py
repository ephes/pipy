"""DE31g: scoped idle checks (Pi durable 1.5.0 ``harness-idle-scopes``).

Ported from Pi ``test/harness-idle-scopes.test.ts`` (pin ``f9a26365``) over
Memory and SQLite (reopen where Pi reopens). A task change settles only the
conversations above it (idle waiters and kept context ranges), expiry runs
oldest first from an ordered index, and every case checks the incremental
state against a full recompute (``idle_state``, Pi ``SCHEDULER_IDLE_STATE``).
The tasks sleep instead of holding their phase (``idle_scopes_support``).

Native differences (DE31g decisions in the DE31 work order): the scope
index is built once at open over every record (``fullIdleChecks`` stays at
that one build, where Pi counts none); a reopened scheduler knows every
chain at once, so Pi's "count work whose chain is not loaded yet as inside"
holds trivially and is checked as its observable outcome; kept ranges never
advance from publications (DE27f), so Pi's "an entry commit cannot extend
it" has no native counterpart.
"""

from __future__ import annotations

import asyncio
import random
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from idle_scopes_support import (
    DONE,
    WORK,
    Rig,
    read_event,
    reset,
    settled,
    storage,
)

from pipy_harness.native.durable.tasks import define_task

KINDS = pytest.mark.parametrize("kind", ["memory", "sqlite"])


@pytest.fixture(autouse=True)
def _gates() -> Iterator[None]:
    reset()
    yield
    reset()


@pytest.fixture
def rigs(tmp_path: Path) -> Iterator[list[Rig]]:
    made: list[Rig] = []
    yield made
    for rig in made:
        rig.close()


def make(rigs: list[Rig], kind: str, tmp_path: Path, **kwargs: Any) -> Rig:
    rig = Rig(storage(kind, tmp_path), **kwargs)
    rigs.append(rig)
    return rig


def owned(id: int) -> dict[str, Any]:
    return {"kind": "task", "taskId": id}


# -- idle waiters by scope ------------------------------------------------------


@KINDS
def test_waiters_resolve_through_owner_chains_and_ended_tasks_ignoring_background(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        conv = {"kind": "conversation"}
        p = tx.create_task(WORK, {"name": "p"}, ownership=conv, conversation_id=root)
        b = tx.create_task(
            WORK, {"name": "b"}, ownership=owned(p), conversation_id=root
        )
        a = tx.create_task(
            WORK, {"name": "a"}, ownership=owned(b), conversation_id=root
        )
        c = tx.create_conversation(owned(a)).id
        d = tx.create_task(WORK, {"name": "d"}, ownership=conv, conversation_id=c)
        g = tx.create_task(
            WORK, {"name": "g"}, ownership=conv, conversation_id=c, background=True
        )
        return {"p": p, "b": b, "a": a, "c": c, "d": d, "g": g}

    t = rig.commit(tree)
    rig.quiet()
    idle_c, idle_root, idle_all = rig.idle(t["c"]), rig.idle(root), rig.idle(None)
    # The owners A and B hold for D: live, though their phases ended.
    rig.open(("a", t["a"]), ("b", t["b"]))
    rig.eventually(lambda: rig.status(t["b"]) == "completing")
    assert [settled(idle_c), idle_root.done(), idle_all.done()] == [False] * 3
    # D ends: C is idle (G is background); A and B finalize; P holds the root.
    rig.end("d", t["d"])
    idle_c.result(10)
    rig.wait_task(t["b"])
    assert [settled(idle_root), idle_all.done()] == [False, False]
    rig.end("p", t["p"])
    idle_root.result(10)
    idle_all.result(10)
    assert rig.status(t["g"]) == "sleeping"
    assert rig.state()["idleMismatches"] == 0


def test_after_reopen_every_chain_counts_before_any_task_runs(
    tmp_path: Path, rigs: list[Rig]
) -> None:
    first = make(rigs, "sqlite", tmp_path)
    root = first.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        conv = {"kind": "conversation"}
        p = tx.create_task(WORK, {"name": "p"}, ownership=conv, conversation_id=root)
        c = tx.create_conversation(owned(p)).id
        d = tx.create_task(WORK, {"name": "d"}, ownership=conv, conversation_id=c)
        other = tx.create_conversation({"kind": "ownerless"}).id
        return {"p": p, "c": c, "d": d, "other": other}

    t = first.commit(tree)
    first.quiet()
    rigs.remove(first)
    first.close()
    # Reopened and not resumed: P and D count inside the root at once.
    second = make(rigs, "sqlite", tmp_path, resume=False)
    assert second.sizes() == {"live": 2, "busy": 2, "rooted": 2}
    second.idle(t["other"]).result(10)
    idle_root = second.idle(root)
    assert not settled(idle_root)
    second.end("d", t["d"])
    assert not settled(idle_root)
    second.end("p", t["p"])
    idle_root.result(10)
    assert second.sizes() == {"live": 0, "busy": 0, "rooted": 0}


@KINDS
def test_a_waiter_on_an_unrelated_conversation_does_not_settle_the_busy_one(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    busy, other = rig.conversation(0), rig.conversation(0)
    held = rig.work("held", busy)
    quick = rig.work("quick", other)
    rig.quiet()
    idle_busy, idle_other = rig.idle(busy), rig.idle(other)
    rig.end("quick", quick)
    idle_other.result(10)
    assert not settled(idle_busy)
    rig.end("held", held)
    idle_busy.result(10)


# -- kept context ranges --------------------------------------------------------


@KINDS
def test_a_run_end_that_drops_the_chain_settles_without_checking_every_scope(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        conv = {"kind": "conversation"}
        p = tx.create_task(WORK, {"name": "p"}, ownership=conv, conversation_id=root)
        t = tx.create_task(
            WORK, {"name": "t"}, ownership=owned(p), conversation_id=root
        )
        c = tx.create_conversation(owned(t)).id
        tx.append_entry(c, {"kind": "app.note"})
        return {"p": p, "t": t, "c": c}

    t = rig.commit(tree)
    d = rig.work("d", t["c"], t["c"])
    rig.open(("t", t["t"]))
    rig.eventually(lambda: rig.status(t["t"]) == "completing")
    rig.quiet()
    before = rig.state()
    assert before | {"fullIdleChecks": 0} == {
        "contexts": 1,
        "idleContexts": 0,
        "idleMismatches": 0,
        "fullIdleChecks": 0,
    }
    # D's end makes C idle and T finalizes: no check covers every scope.
    rig.end("d", d)
    rig.wait_task(t["t"])
    rig.quiet()
    assert rig.state() == {**before, "idleContexts": 1}
    rig.end("p", t["p"])


@KINDS
def test_a_task_change_that_makes_a_range_busy_again_drops_it_past_retention(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, retention=1_000)
    x, z = rig.conversation(), rig.conversation(0)
    rig.end("reader", rig.work("reader", z, x))
    assert rig.state() | {"fullIdleChecks": 0} == {
        "contexts": 1,
        "idleContexts": 1,
        "idleMismatches": 0,
        "fullIdleChecks": 0,
    }
    rig.clock = 2_500
    # No timer expired it; the task change that makes X busy expires first.
    busy = rig.work("busy", x)
    rig.quiet()
    assert {
        k: rig.state()[k] for k in ("contexts", "idleContexts", "idleMismatches")
    } == {
        "contexts": 0,
        "idleContexts": 0,
        "idleMismatches": 0,
    }
    rig.end("busy", busy)


@KINDS
def test_an_idle_wait_with_no_task_change_drops_a_range_past_retention(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, retention=1_000)
    x, z = rig.conversation(), rig.conversation(0)
    rig.end("reader", rig.work("reader", z, x))
    held = rig.work("held", z)
    rig.quiet()
    assert rig.state()["contexts"] == 1 and rig.state()["idleContexts"] == 1
    rig.clock = 2_500
    # A wait on busy Z changes no task; its sample drops what is due.
    idle = rig.idle(z)
    assert not settled(idle)
    assert rig.state()["contexts"] == 0 and rig.state()["idleMismatches"] == 0
    rig.end("held", held)
    idle.result(10)


@KINDS
def test_expires_in_idle_order_when_the_clock_goes_back(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, retention=1_000)
    a, b, z = rig.conversation(3), rig.conversation(5), rig.conversation(0)
    rig.end("read a", rig.work("read a", z, a))
    rig.clock = 500
    rig.end("read b", rig.work("read b", z, b))
    assert rig.state()["contexts"] == 2 and rig.state()["idleContexts"] == 2
    assert rig.state()["idleMismatches"] == 0
    # B went idle at 500 and expires first, though it went idle last.
    rig.clock = 1_600
    rig.end("unrelated", rig.work("unrelated", z))
    assert rig.state()["contexts"] == 1 and rig.state()["idleMismatches"] == 0
    assert rig.rows_of("again b", z, b) == 5
    assert rig.rows_of("again a", z, a) == 0


@KINDS
def test_zero_retention_drops_every_idle_range_also_one_idle_after_now(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, clock=2_000, retention=1_000)
    a, z = rig.conversation(), rig.conversation(0)
    rig.end("read", rig.work("read", z, a))
    assert rig.state()["contexts"] == 1 and rig.state()["idleContexts"] == 1
    rig.clock, rig.retention = 1_000, 0
    rig.end("unrelated", rig.work("unrelated", z))
    assert rig.state()["contexts"] == 0 and rig.state()["idleMismatches"] == 0


@KINDS
def test_a_new_read_keeps_an_idle_ranges_expiry(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, retention=1_000)
    a, b, z = rig.conversation(3), rig.conversation(5), rig.conversation(0)
    rig.end("read a", rig.work("read a", z, a))
    rig.clock = 1_500
    rig.end("read b", rig.work("read b", z, b))
    rig.clock = 1_800
    assert rig.rows_of("again a", z, a) == 0
    rig.clock = 2_100
    rig.end("unrelated", rig.work("unrelated", z))
    assert rig.state()["contexts"] == 1 and rig.state()["idleMismatches"] == 0
    assert rig.rows_of("late b", z, b) == 0


@KINDS
def test_an_entry_commit_drops_an_expired_idle_range(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, retention=1_000)
    a, z = rig.conversation(), rig.conversation(0)
    rig.end("read", rig.work("read", z, a))
    rig.clock = 2_500
    # An entry-only commit settles no idleness: the range is dropped there.
    rig.commit(lambda tx: tx.append_entry(a, {"kind": "app.note", "data": "late"}))
    state = rig.state()
    assert (state["contexts"], state["idleContexts"], state["idleMismatches"]) == (
        0,
        0,
        0,
    )


@KINDS
@pytest.mark.parametrize(("changed", "kept"), [(400, 0), (10_000, 1), (0, 0)])
def test_a_changed_retention_applies_to_idle_ranges_at_an_unrelated_commit(
    kind: str, tmp_path: Path, rigs: list[Rig], changed: float, kept: int
) -> None:
    rig = make(rigs, kind, tmp_path, retention=1_000)
    a, z = rig.conversation(), rig.conversation(0)
    rig.end("read", rig.work("read", z, a))
    rig.clock, rig.retention = 1_500, changed
    rig.end("unrelated", rig.work("unrelated", z))
    assert rig.state()["contexts"] == kept and rig.state()["idleMismatches"] == 0


@KINDS
def test_a_range_that_goes_idle_with_zero_retention_is_dropped(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, retention=0)
    a = rig.conversation()
    own = rig.work("own", a, a)
    rig.quiet()
    state = rig.state()
    assert (state["contexts"], state["idleContexts"], state["idleMismatches"]) == (
        1,
        0,
        0,
    )
    rig.end("own", own)
    rig.quiet()
    assert rig.state()["contexts"] == 0 and rig.state()["idleMismatches"] == 0


# -- incremental idle state ----------------------------------------------------


@KINDS
def test_the_incremental_state_equals_a_full_recompute_after_random_nested_work(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    draw = random.Random(42)
    root = rig.conversation(1)
    conversations = [root]
    live: dict[str, tuple[int, int]] = {}
    builds = rig.state()["fullIdleChecks"]
    steps = 120 if kind == "memory" else 60
    for step in range(steps):
        action = draw.random()
        name = f"t{step}"
        if action < 0.1:
            conversations.append(rig.conversation(1))
        elif action < 0.45 or not live:
            # A task in any conversation, also one whose owner chain ended.
            into = draw.choice(conversations)
            read = draw.choice(conversations) if draw.random() < 0.6 else None
            background = draw.random() < 0.15
            live[name] = (rig.work(name, into, read, background=background), into)
        elif action < 0.6:
            # Work a live task owns: a child task, or an owned conversation
            # with a task that reads it.
            owner_name, (owner, into) = draw.choice(sorted(live.items()))
            if rig.status(owner) in ("terminal", "completing"):
                del live[owner_name]
                continue
            if draw.random() < 0.5:
                child = rig.commit(
                    lambda tx, o=owner, c=into, n=name: tx.create_task(  # type: ignore[misc]
                        WORK, {"name": n}, ownership=owned(o), conversation_id=c
                    )
                )
                live[name] = (child, into)
            else:

                def create(tx: Any, o: int = owner, n: str = name) -> tuple[int, int]:
                    cid = tx.create_conversation(owned(o)).id
                    tx.append_entry(cid, {"kind": "app.note"})
                    task = tx.create_task(
                        WORK,
                        {"name": n, "read": cid},
                        ownership={"kind": "conversation"},
                        conversation_id=cid,
                    )
                    return task, cid

                task, cid = rig.commit(create)
                conversations.append(cid)
                live[name] = (task, cid)
                assert read_event(name).wait(10)
        else:
            ended = draw.choice(sorted(live))
            rig.open((ended, live.pop(ended)[0]))
        rig.quiet()
        assert rig.state()["idleMismatches"] == 0, f"step {step}"
    state = rig.state()
    assert state["contexts"] > 3
    assert 0 < state["idleContexts"] < state["contexts"]
    assert state["fullIdleChecks"] == builds


# -- wake() ---------------------------------------------------------------------

MISSING: Any = define_task(
    "test.idle.missing", 1, lambda _: {"phase": "run"}, {}, WORK.abort
)


def _sleeping(until: float) -> dict[str, Any]:
    return {"status": "sleeping", "checkpoint": {"phase": "run"}, "until": until}


def _seed(rig: Rig, specs: list[dict[str, Any]]) -> None:
    """Pi's seeded records: created, then set to their state in one commit."""
    root = rig.conversation(0)

    def create(tx: Any) -> dict[str, int]:
        ids: dict[str, int] = {}
        for spec in specs:
            owner = spec.get("owner")
            ids[spec["name"]] = tx.create_task(
                spec.get("task", WORK),
                {"name": spec["name"]},
                ownership={"kind": "conversation"}
                if owner is None
                else owned(ids[owner]),
                conversation_id=root,
            )
        return ids

    ids = rig.commit(create)

    def change(tx: Any) -> None:
        rows = {name: tx.task(id).to_tree() for name, id in ids.items()}
        for spec in specs:
            state = spec["state"]
            if state.get("status") == "waiting":
                state = {**state, "on": [ids[name] for name in state["on"]]}
            marked = spec.get("marked", False)
            tx.set_task(
                {**rows[spec["name"]], "state": state, "abortRequested": marked}
            )

    rig.commit(change)


SLEEPS = {"name": "sleeps", "state": _sleeping(5_000)}
WAKE_CASES: dict[str, Any] = {
    "a sleeping task": ([SLEEPS], {"active": False, "at": 5_000}),
    "an abort-marked sleeping task, which runs its handler": (
        [SLEEPS, {"name": "marked", "state": _sleeping(3_000), "marked": True}],
        {"active": True, "at": 5_000},
    ),
    "a sleeping task that is due": (
        [{"name": "due", "state": _sleeping(500)}],
        {"active": True},
    ),
    "a task waiting on a live one": (
        [
            SLEEPS,
            {
                "name": "waits",
                "state": {
                    "status": "waiting",
                    "checkpoint": {"phase": "run"},
                    "on": ["sleeps"],
                    "policy": "allSettled",
                },
            },
        ],
        {"active": False, "at": 5_000},
    ),
    "a completing task holding for a sleeping child": (
        [
            {
                "name": "holder",
                "state": {
                    "status": "completing",
                    "outcome": {"status": "completed", "result": None},
                },
            },
            {"name": "child", "owner": "holder", "state": _sleeping(5_000)},
        ],
        {"active": False, "at": 5_000},
    ),
    "a task no definition can take": (
        [
            SLEEPS,
            {
                "name": "missing",
                "task": MISSING,
                "state": {"status": "pending", "checkpoint": {"phase": "run"}},
            },
        ],
        {"active": False, "at": 5_000},
    ),
    "a pending task": (
        [
            SLEEPS,
            {
                "name": "pending",
                "state": {"status": "pending", "checkpoint": {"phase": "run"}},
            },
        ],
        {"active": True, "at": 5_000},
    ),
}


@KINDS
@pytest.mark.parametrize("case", sorted(WAKE_CASES))
def test_wake_with(kind: str, case: str, tmp_path: Path, rigs: list[Rig]) -> None:
    specs, expected = WAKE_CASES[case]
    rig = make(rigs, kind, tmp_path, resume=False)
    _seed(rig, specs)
    assert rig.scheduler.wake() == expected


@KINDS
def test_wake_with_an_invocation_running_is_active_and_finds_the_earliest_sleep(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    release = threading.Event()
    started = threading.Event()

    async def hold(_task: Any, runtime: Any, _context: Any) -> None:
        started.set()
        while not release.is_set():
            await asyncio.sleep(0.005)
        await runtime.commit(lambda _tx, _row: DONE)

    holding: Any = define_task(
        "test.idle.holding", 1, lambda _: {"phase": "run"}, {"run": hold}, WORK.abort
    )
    rig = make(rigs, kind, tmp_path, resume=False, defs=(holding,))
    _seed(rig, [SLEEPS])
    rig.scheduler.resume()
    root = rig.conversation(0)
    id = rig.commit(
        lambda tx: tx.create_task(
            holding, None, ownership={"kind": "conversation"}, conversation_id=root
        )
    )
    assert started.wait(10)
    assert rig.scheduler.wake() == {"active": True, "at": 5_000}
    release.set()
    rig.wait_task(id)
    rig.eventually(lambda: rig.scheduler.wake() == {"active": False, "at": 5_000})
