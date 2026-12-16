"""Pi 1.5 harness-sleep and U15 on the native Session/phase host."""

import asyncio
import json
import queue
import time
from pathlib import Path

import pytest
from de17_clock import Clock
from definition_publication_live_support import Passes
from test_de17_timers import abort, complete
from test_scheduler_pause import admit
from test_scheduler_pause import owner as owner  # noqa: PLC0414

from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/durable"
SLEEP = {"status": "sleeping", "until": 1500, "checkpoint": {"phase": "after"}}


class Timers(Clock):
    def __init__(self):
        super().__init__(1000)
        self.armed = queue.Queue()

    def set_timer(self, cb, delay):
        handle = self.arm(delay, cb)
        self.armed.put(handle)
        return handle.disarm


def nap(calls):
    async def start(record, runtime, ctx):
        await runtime.sleep_until(runtime.now() + 500, {"phase": "after"}, ctx)

    async def after(record, runtime, ctx):
        calls.put(runtime.now())
        await runtime.commit(lambda *_: complete(runtime.now()))

    return define_task(
        "nap", 1, lambda _: {"phase": "start"}, {"start": start, "after": after}, abort
    )


@pytest.mark.parametrize(("case", "fire_at"), [("due", 1500), ("late", 1550)])
def test_running_scheduler_matches_pi_clock_and_early_timer(owner, case, fire_at):
    clock, calls = Timers(), queue.Queue()
    task = nap(calls)
    id = admit(owner, task)
    scheduler = TaskScheduler(
        owner, [task], now=lambda: clock.now, set_timer=clock.set_timer
    )
    scheduler.open()
    scheduler.resume()
    timer = clock.armed.get(timeout=5)
    armed_at = timer.at
    samples = []
    for now in (1499, 1000):
        clock.advance_to(now)
        timer.late_fire()  # A monotonic timer can fire early after clock rollback.
        timer = clock.armed.get(timeout=5)
        assert timer.at == armed_at
        state = owner.commit(lambda tx: tx.task(id)).to_tree()["state"]
        assert state == SLEEP
        samples.append({"now": now, "until": state["until"], "calls": calls.qsize()})
    clock.advance_to(fire_at)
    timer.late_fire()
    timer.late_fire()
    resumed = calls.get(timeout=5)  # No wait_for_task/resume kick to mask a lost timer.
    assert asyncio.run(scheduler.await_task(id)).to_tree()["state"] == complete(resumed)
    assert calls.empty()
    expected = json.loads((FIXTURES / "de17-clock.json").read_text())[case]
    assert {"armedAt": armed_at, "samples": samples, "resumed": [resumed]} == expected


@pytest.mark.parametrize("end", ["abort", "close", "pause"])
def test_sleep_alarm_disarmed_and_queued_fire_fenced(owner, end):
    clock, calls = Timers(), queue.Queue()
    task = nap(calls)
    id = admit(owner, task)
    scheduler = TaskScheduler(
        owner, [task], now=lambda: clock.now, set_timer=clock.set_timer
    )
    scheduler.open()
    scheduler.resume()
    timer = clock.armed.get(timeout=5)
    if end == "close":
        owner.close()
    elif end == "pause":
        asyncio.run(scheduler.apause())
    else:
        asyncio.run(scheduler.aabort_leaf(id))
        assert (
            asyncio.run(scheduler.await_task(id)).to_tree()["state"]["outcome"][
                "status"
            ]
            == "aborted"
        )
        asyncio.run(scheduler.apause())
    assert not timer.armed
    clock.advance_to(1500)
    timer.late_fire()
    if end != "close":
        asyncio.run(scheduler.apause())
    assert calls.empty()
    if end == "pause":
        assert owner.commit(lambda tx: tx.task(id)).to_tree()["state"] == SLEEP
        scheduler.resume()
        assert calls.get(timeout=5) == 1500


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_reopen_before_and_after_deadline(tmp_path, backend, monkeypatch):
    path = str(tmp_path / "nap.db")
    clock, calls = Timers(), queue.Queue()
    task = nap(calls)
    memory = MemoryStorage()
    # Model replacement Session owners over a retained in-memory database.
    monkeypatch.setattr(memory, "close", lambda: None)
    for i, now in enumerate([1000, 1499, 900, 1550]):
        clock.advance_to(now)
        store = (
            memory
            if backend == "memory"
            else open_sqlite_storage(path, mode="open" if i else "create")
        )
        session = Session(store)
        try:
            if not i:
                id = admit(session, task)
            scheduler = TaskScheduler(
                session, [task], now=lambda: clock.now, set_timer=clock.set_timer
            )
            scheduler.open()
            if i:
                assert (
                    session.commit(lambda tx: tx.task(id)).to_tree()["state"] == SLEEP
                )
                assert scheduler.wake() == (
                    {"active": False, "at": 1500} if now < 1500 else {"active": True}
                )
            scheduler.resume()
            if now < 1500:
                timer = clock.armed.get(timeout=5)
                assert timer.at == 1500 and calls.empty()
            else:
                assert calls.get(timeout=5) == now
                assert asyncio.run(scheduler.await_task(id)).to_tree()[
                    "state"
                ] == complete(now)
        finally:
            session.close()
    assert len(clock.timers) == 3 and not any(t.armed for t in clock.timers)


def test_paused_wake_matches_post_adoption_pi_trace(owner):
    clock, calls, delivered = Timers(), queue.Queue(), queue.Queue()
    label = ["open"]
    adopted = ["open"]
    owner._follow_commits(lambda pub: adopted.__setitem__(0, label[0]))
    task = nap(calls)
    scheduler = TaskScheduler(
        owner,
        [task],
        now=lambda: clock.now,
        set_timer=clock.set_timer,
        on_wake=lambda wake: delivered.put((adopted[0], wake)),
    )
    scheduler.open()
    assert delivered.get(timeout=5) == ("open", {"active": False})
    expected = json.loads((FIXTURES / "de17-wake.json").read_text())
    label[0] = "create"
    cid = owner.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    def create(tx):
        return [
            tx.create_task(
                task, {}, ownership={"kind": "conversation"}, conversation_id=cid
            )
            for _ in range(2)
        ]

    ids = owner.commit(create)
    assert delivered.get(timeout=5) == ("create", {"active": True})
    for sample in expected["snapshots"]:
        label[0] = sample["name"]

        def apply(tx):
            rows = [tx.task(id).to_tree() for id in ids]
            for row, state in zip(rows, sample["states"], strict=True):
                if row["state"]["status"] != "terminal":
                    tx.set_task({**row, "state": state})

        owner.commit(apply)
        assert scheduler.wake() == sample["wake"]
        if sample["name"] != "same-wake":
            assert delivered.get(timeout=5) == (sample["name"], sample["wake"])
    assert clock.timers == [] and calls.empty() and delivered.empty()


def test_host_wake_reoffers_failure_and_owns_the_alarm(owner):
    clock, calls = Timers(), queue.Queue()
    reports, offers = queue.Queue(), queue.Queue()
    owner._reporter = lambda report: reports.put(report.error)
    failure = RuntimeError("alarm unavailable")
    failed = False

    def host(wake):
        nonlocal failed
        offers.put(wake.copy())
        if "at" in wake and not wake["active"]:
            if not failed:
                failed = True
                raise failure
            wake.clear()  # A host cannot mutate the deduplication snapshot.

    task = nap(calls)
    id = admit(owner, task)
    scheduler = TaskScheduler(
        owner, [task], now=lambda: clock.now, set_timer=clock.set_timer, on_wake=host
    )
    scheduler.open()
    scheduler.resume()
    assert reports.get(timeout=5) is failure
    scheduler.resume()
    expected = {"active": False, "at": 1500}
    count = 0
    while count < 2:
        count += offers.get(timeout=5) == expected
    assert clock.timers == []
    clock.advance_to(1500)
    scheduler.resume()
    assert calls.get(timeout=5) == 1500
    assert asyncio.run(scheduler.await_task(id)).to_tree()["state"] == complete(1500)


@pytest.mark.parametrize("resume_in_callback", [False, True])
def test_early_host_alarm_reoffers_deadline_until_due(owner, resume_in_callback):
    clock, calls, offers = Timers(), queue.Queue(), queue.Queue()

    def host(wake):
        if resume_in_callback and "at" in wake:
            scheduler.resume()  # A scheduling request while arming the alarm.
        offers.put((clock.now, wake))

    task = nap(calls)
    id = admit(owner, task)
    owner.commit(lambda tx: tx.set_task({**tx.task(id).to_tree(), "state": SLEEP}))
    scheduler = TaskScheduler(
        owner,
        [task],
        now=lambda: clock.now,
        set_timer=clock.set_timer,
        on_wake=host,
    )
    scheduler.open()
    for offered_at, fire_at in ((1000, 1499), (1499, 1000), (1000, 1500)):
        assert offers.get(timeout=5) == (offered_at, {"active": False, "at": 1500})
        (sleeper,) = scheduler.inspect()
        assert sleeper.to_tree()["state"] == SLEEP
        assert calls.empty()
        clock.advance_to(fire_at)
        scheduler.resume()  # The host consumed its one-shot alarm.
    assert calls.get(timeout=5) == 1500
    assert asyncio.run(scheduler.await_task(id)).to_tree()["state"] == complete(1500)
    assert calls.empty() and clock.timers == []


def test_replacing_earliest_alarm_fences_old_handle(owner):
    clock, calls = Timers(), queue.Queue()
    task = nap(calls)
    id = admit(owner, task)
    scheduler = TaskScheduler(
        owner, [task], now=lambda: clock.now, set_timer=clock.set_timer
    )
    scheduler.open()
    scheduler.resume()
    old = clock.armed.get(timeout=5)

    def later(tx):
        row = tx.task(id).to_tree()
        tx.set_task({**row, "state": {**SLEEP, "until": 1800}})

    owner.commit(later)
    live = clock.armed.get(timeout=5)
    assert live.at == 1800 and not old.armed
    clock.advance_to(1500)
    old.late_fire()
    clock.advance_to(1800)
    live.late_fire()
    assert calls.get(timeout=5) == 1800
    asyncio.run(scheduler.apause())
    assert len(clock.timers) == 2 and calls.empty()


def test_invalid_deadline_rolls_back_and_abort_cannot_sleep(owner):
    calls = []

    async def phase(row, runtime, ctx):
        for bad in [True, -1, float("inf"), float("nan")]:
            with pytest.raises((TypeError, ValueError)):
                await runtime.sleep_until(bad, {"phase": "run"})
        await runtime.sleep_until(2000, {"phase": "run"})

    async def cleanup(row, runtime, ctx):
        with pytest.raises(RuntimeError, match="terminal outcome"):
            await runtime.sleep_until(2000, {"phase": "run"})
        calls.append("abort")
        await abort(row, runtime, ctx)

    clock = Timers()
    task = define_task(
        "invalid", 1, lambda _: {"phase": "run"}, {"run": phase}, cleanup
    )
    id = admit(owner, task)
    scheduler = TaskScheduler(
        owner, [task], now=lambda: clock.now, set_timer=clock.set_timer
    )
    scheduler.open()
    scheduler.resume()
    assert clock.armed.get(timeout=5).at == 2000
    asyncio.run(scheduler.aabort_leaf(id))
    assert (
        asyncio.run(scheduler.await_task(id)).to_tree()["state"]["outcome"]["status"]
        == "aborted"
    )
    assert calls == ["abort"]


def test_marked_builtin_owner_holds_due_foreground_sleep(owner, monkeypatch):
    calls = queue.Queue()
    child = nap(calls)
    parent = define_task("pi.generation", 1, lambda _: {"phase": "run"}, {}, abort)
    parent_id = admit(owner, parent)

    def seed(tx):
        row = tx.task(parent_id).to_tree()
        child_id = tx.create_task(
            child,
            {},
            ownership={"kind": "task", "taskId": parent_id},
            conversation_id=row["conversationId"],
        )
        return child_id

    child_id = owner.commit(seed)

    def sleep(tx):
        row = tx.task(child_id).to_tree()
        parent_row = tx.task(parent_id).to_tree()
        tx.set_task({**parent_row, "abortRequested": True})
        tx.set_task({**row, "state": SLEEP})

    owner.commit(sleep)
    scheduler = TaskScheduler(owner, [parent, child], now=lambda: 1500)
    scheduler.open()
    assert scheduler.wake() == {"active": False}
    passes = Passes(scheduler, monkeypatch)
    scheduler.resume()
    passes.retired_after(0)
    assert child_id in [id for _, id in passes.visits]
    assert calls.empty()
    assert owner.commit(lambda tx: tx.task(child_id)).to_tree()["state"] == SLEEP


def test_refused_model_tool_does_not_keep_host_active(owner):
    calls, offers = queue.Queue(), queue.Queue()

    async def forbidden(*args):
        calls.put(True)

    tool = define_task(
        "pi.tool", 1, lambda _: {"phase": "run"}, {"run": forbidden}, abort
    )
    admit(owner, tool)
    scheduler = TaskScheduler(owner, [tool], on_wake=offers.put)
    scheduler.open()
    scheduler.resume()
    while offers.get(timeout=5)["active"]:
        pass
    assert scheduler.wake() == {"active": False}
    assert calls.empty()


def test_model_owned_sleeper_resumes_through_its_original_round(tmp_path, owner):
    from dataclasses import replace

    from generation_support import admit as admit_generation
    from tool_support import calls_of, counts, definitions

    clock = Timers()
    generation, tool, snapshot = definitions(tmp_path)
    _, _, parent = admit_generation(owner, generation, snapshot)
    call = tool.phases["call"]

    async def delayed(row, runtime, ctx):
        if row["input"]["callId"] == "call:0" and runtime.now() < 1500:
            await runtime.sleep_until(1500, row["state"]["checkpoint"])
            return
        await call(row, runtime, ctx)

    tool = replace(tool, phases={**tool.phases, "call": delayed})
    scheduler = TaskScheduler(
        owner, [generation, tool], now=lambda: clock.now, set_timer=clock.set_timer
    )
    scheduler.open()
    scheduler.resume()
    timer = clock.armed.get(timeout=5)
    # The sleeping call has not run; the round's other call may run beside
    # it (DE25e).
    # The lane arms the deadline while that call may still run.
    assert timer.at == 1500 and calls_of(tmp_path, "keyed") == 0
    deadline = time.monotonic() + 5
    while scheduler.wake()["active"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert scheduler.wake() == {"active": False, "at": 1500}
    clock.advance_to(1500)
    timer.late_fire()
    outcome = asyncio.run(asyncio.wait_for(scheduler.await_task(parent), 5)).to_tree()[
        "state"
    ]["outcome"]
    assert outcome["status"] == "completed" and counts(tmp_path)["applications"] == 2


def test_restart_limit_updates_paused_wake_without_dispatch(owner):
    task = nap(queue.Queue())
    id = admit(owner, task)
    owner.commit(
        lambda tx: tx.set_task({**tx.task(id).to_tree(), "restarts": 3, "state": SLEEP})
    )
    offers = queue.Queue()
    scheduler = TaskScheduler(owner, [], now=lambda: 1500, on_wake=offers.put)
    scheduler.open()
    assert offers.get(timeout=5) == {"active": False}
    assert scheduler.set_restart_limit(2)
    assert offers.get(timeout=5) == {"active": True}
    assert scheduler.set_restart_limit(5)
    assert offers.get(timeout=5) == {"active": False}
    assert owner.commit(lambda tx: tx.task(id)).to_tree()["state"] == SLEEP


def test_restart_abandonment_wake_follows_cleanup(owner):
    # DE16n restart intent: the unmarked sleeping child is reconcile work.
    calls = queue.Queue()
    child = nap(calls)
    parent = define_task("holder", 1, lambda _: {"phase": "run"}, {}, abort)
    parent_id = admit(owner, parent)

    def seed(tx):
        row = tx.task(parent_id).to_tree()
        child_id = tx.create_task(
            child,
            {},
            ownership={"kind": "task", "taskId": parent_id},
            conversation_id=row["conversationId"],
        )
        return child_id

    child_id = owner.commit(seed)

    def mark(tx):
        row, sleeper = (tx.task(id).to_tree() for id in (parent_id, child_id))
        tx.set_task({**row, "abortRequested": True, "abortReason": "restart"})
        tx.set_task({**sleeper, "state": {**SLEEP, "until": 3000}})

    owner.commit(mark)
    scheduler = TaskScheduler(owner, [parent, child], now=lambda: 1000)
    scheduler.open()
    assert scheduler.wake() == {"active": True, "at": 3000}
    scheduler.resume()
    for id in (child_id, parent_id):
        receipt = asyncio.run(asyncio.wait_for(scheduler.await_task(id), 5))
        assert receipt.to_tree()["state"]["outcome"]["status"] == "aborted"
    asyncio.run(scheduler.apause())
    assert scheduler.wake() == {"active": False}
    assert calls.empty()


def test_restart_marked_leaf_wakes_only_with_its_definition(owner):
    leaf = define_task("leaf", 1, lambda _: {"phase": "run"}, {}, abort)
    leaf_id = admit(owner, leaf)
    owner.commit(
        lambda tx: tx.set_task(
            {
                **tx.task(leaf_id).to_tree(),
                "abortRequested": True,
                "abortReason": "restart",
            }
        )
    )
    scheduler = TaskScheduler(owner, [], now=lambda: 1000)
    scheduler.open()
    assert scheduler.wake() == {"active": False}
    scheduler.install_definition(leaf)
    assert scheduler.wake() == {"active": True}
