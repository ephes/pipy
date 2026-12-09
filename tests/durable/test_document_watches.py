"""DE28b: Session document watches (Pi 1.5 ``watchDoc``) and Chord ``PendingOps``.

Ported from Pi durable 1.5.0 (f9a26365) ``session-watches.test.ts``, the
watch cases of ``harness-observers.test.ts`` (task documents) and the
``TaskRuntime.watchDoc`` case of ``harness-tasks.test.ts``, over Memory, SQLite
and the SQLite store reopened after every commit, sync and async. A watch
attaches on the Session line like a DE28a observer; its listener gets one call
at a time, never inline, with the commits made meanwhile folded.
"""

from __future__ import annotations

import asyncio
import gc
import math
import threading
import time
import weakref
from typing import Any

import pytest
from storage_contract_cases import backend as backend
from test_document_observers import (
    BACKENDS,
    COUNTER,
    COUNTER_V2,
    FAMILY,
    OTHER,
    OTHER_KIND,
    PARENT,
    PROGRESS,
    WAIT,
    _queued,
    attached,
    bump,
    close,
    commit,
    documents,
    make,
    put,
    retire,
    run,
    snapshot,
    unload,
    wait_for,
)
from test_session_documents import mode as mode
from test_session_documents import task
from test_session_tx_core import Worker

from pipy_harness.native.agent.json_values import OwnedJson
from pipy_harness.native.durable.delta_ops import apply_operations
from pipy_harness.native.durable.document_observers import WatchEnd, WatchValue
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.pending_ops import (
    MAX_PENDING_OPS,
    REPLACE,
    PendingOps,
)
from pipy_harness.native.durable.reports import Report
from pipy_harness.native.durable.scheduler import InvocationEnded, TaskScheduler
from pipy_harness.native.durable.session import (
    CancelLatch,
    WaitCancelled,
)
from pipy_harness.native.durable.session_core import (
    CommitCallback,
    DeferredPersistence,
    Session,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.durable.watches import Watch

assert make is not None and documents is not None

STOPPED, ENDED, ABORTED = WatchEnd("stopped"), WatchEnd("ended"), WatchEnd("aborted")


def never(*_):
    return False


STATE = define_doc(
    "test.watch.state",
    1,
    "session",
    lambda: {"value": 0, "items": ["a", "b"], "retained": {"label": "stable"}},
    checkpoint_when=never,
)
KEYS: Any = define_doc(
    "test.watch.keys", 1, "session", lambda: {"keys": {}}, checkpoint_when=never
)


class Listener:
    """A listener recording each call; calls numbered in ``hold`` wait for ``release``."""

    def __init__(self, *hold: int, on_call=None):
        self.calls: list[WatchValue] = []
        self.hold = set(hold)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.returned = threading.Event()
        self.active = self.max_active = 0
        self.inline: list[bool] = []
        self.caller: int | None = None
        self.on_call = on_call

    async def __call__(self, call, context):
        assert context is None
        self.inline.append(threading.get_ident() == self.caller)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.calls.append(call)
        try:
            if self.on_call is not None:
                await self.on_call(call)
            if len(self.calls) in self.hold:
                self.entered.set()
                await asyncio.to_thread(self.release.wait, WAIT)
        finally:
            self.active -= 1
        self.returned.set()

    def counts(self):
        return [c.value.thaw()["count"] for c in self.calls]


def start(watch, listener):
    listener.caller = threading.get_ident()
    try:
        watch.start(listener)
    finally:
        listener.caller = None


def shown(calls):
    return [(c.value.thaw(), c.ops.thaw(), c.retired) for c in calls]


async def acquire(r, spec=COUNTER, **address):
    if spec.scope == "conversation" and "conversation_id" not in address:
        address["conversation_id"] = PARENT
    if r.mode.sync:
        return r.session.watch_doc(spec, **address)
    return await r.session.awatch_doc(spec, **address)


def _busy(watch):
    with watch._lock:
        return watch._end is None and (
            watch._scheduled or watch._running or (watch._started and watch._pending)
        )


async def flush(r, *watches):
    """Wait until each watch delivered what is pending (none may be held)."""
    deadline = time.monotonic() + WAIT
    while any(_busy(w) for w in watches):
        assert time.monotonic() < deadline, "the watch never went idle"
        if r.mode.sync:
            time.sleep(0.001)
        else:
            await asyncio.sleep(0.001)


async def closed(r, watch):
    if r.mode.sync:
        return watch.wait_closed(timeout=WAIT)
    return await asyncio.wait_for(watch.await_closed(), WAIT)


async def create_state(r):
    async def change(tx):
        await tx.doc(STATE)

    await commit(r, change)


async def set_state(r, value):
    async def change(tx):
        (await tx.doc(STATE))["value"] = value

    await commit(r, change)


# -- acquisition and delivery ----------------------------------------------------------


@BACKENDS
def test_never_creates_an_absent_document(make):
    r = make()

    async def body():
        commits = len(r.store.commits)
        assert await acquire(r, STATE) is None
        assert await acquire(r) is None
        assert len(r.store.commits) == commits and attached(r) == 0

    run(r, body)


@BACKENDS
def test_keeps_the_acquisition_value_until_start_then_delivers_the_commits_since(
    make,
):
    r = make()

    async def body():
        await create_state(r)
        published: list[Any] = []
        r.session.observe_commits(CommitCallback(published.append))
        watch = await acquire(r, STATE)
        initial = watch.value
        await set_state(r, 1)
        [first] = documents(published[-1])
        await set_state(r, 2)
        [second] = documents(published[-1])
        assert watch.value is initial
        listener = Listener()
        start(watch, listener)
        await flush(r, watch)
        # Both commits set `value`: folded, the second set replaces the first.
        assert first.ops.thaw() == [["s", ["value"], 1]]
        assert shown(listener.calls) == [
            (second.value.thaw(), second.ops.thaw(), False)
        ]
        assert listener.calls[0].value is second.value is watch.value
        assert initial.thaw()["value"] == 0
        # A listener that keeps up gets each commit's operations as published.
        await set_state(r, 3)
        await flush(r, watch)
        [third] = documents(published[-1])
        assert len(listener.calls) == 2
        assert listener.calls[1].value is third.value
        assert listener.calls[1].ops is third.ops
        assert listener.inline == [False, False]  # never inline
        assert watch.stop() == STOPPED

    run(r, body)


@BACKENDS
def test_serializes_calls_and_folds_the_commits_made_while_one_runs(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        listener = Listener(1)
        start(watch, listener)
        await put(r, 1)
        await wait_for(r, listener.entered)
        for value in range(2, 21):
            await put(r, value)
        assert listener.counts() == [1]
        listener.release.set()
        await flush(r, watch)
        assert listener.max_active == 1
        assert listener.counts() == [1, 20]
        assert listener.calls[1].ops.thaw() == [["s", ["count"], 20]]
        watch.stop()

    run(r, body)


@BACKENDS
def test_a_listener_may_start_a_later_session_commit(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        done = threading.Event()

        async def follow_up(call):
            if call.value.thaw()["count"] == 1:

                async def two(tx):
                    (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 2

                await r.session.acommit(two)
            else:
                done.set()

        listener = Listener(on_call=follow_up)
        start(watch, listener)
        await put(r, 1)
        await wait_for(r, done)
        assert listener.counts() == [1, 2]
        watch.stop()

    run(r, body)


@BACKENDS
def test_folds_101_pending_commits_of_one_field_into_one_set(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        for value in range(1, 102):
            await put(r, value)
        listener = Listener()
        start(watch, listener)
        await flush(r, watch)
        assert shown(listener.calls) == [
            ({"count": 101}, [["s", ["count"], 101]], False)
        ]
        watch.stop()

    run(r, body)


@BACKENDS
def test_replaces_the_root_once_more_than_10000_operations_are_pending(make):
    r = make()

    async def body():
        async def create(tx):
            await tx.doc(KEYS)

        await commit(r, create)
        watch = await acquire(r, KEYS)
        # Sets of distinct keys: 4,000 + 4,000 + 2,001 pending operations.
        for low, high in ((0, 4_000), (4_000, 8_000), (8_000, 10_001)):

            async def change(tx, low=low, high=high):
                keys = (await tx.doc(KEYS))["keys"]
                for index in range(low, high):
                    keys[f"k{index}"] = index

            await commit(r, change)
        listener = Listener()
        start(watch, listener)
        await flush(r, watch)
        [call] = listener.calls
        assert call.value is watch.value
        assert call.ops.thaw() == [["r", watch.value.thaw()]]
        assert len(watch.value.thaw()["keys"]) == 10_001
        watch.stop()

    run(r, body)


@BACKENDS
def test_never_folds_the_frame_in_flight_into_the_next_call(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        listener = Listener(1)
        start(watch, listener)
        await put(r, 1)
        await wait_for(r, listener.entered)
        for value in range(2, 103):
            await put(r, value)
        listener.release.set()
        await flush(r, watch)
        assert shown(listener.calls) == [
            ({"count": 1}, [["s", ["count"], 1]], False),
            ({"count": 102}, [["s", ["count"], 102]], False),
        ]
        watch.stop()

    run(r, body)


@BACKENDS
def test_folds_a_retirement_into_the_pending_call_with_the_last_value_and_goes_on(
    make,
):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        for value in range(1, 101):
            await put(r, value)
        last = (await snapshot(r)).value
        await retire(r)
        listener = Listener()
        start(watch, listener)
        await flush(r, watch)
        assert shown(listener.calls) == [
            ({"count": 100}, [["s", ["count"], 100]], True)
        ]
        assert listener.calls[0].value is last and watch.value is last
        await put(r, 7)
        await flush(r, watch)
        assert shown(listener.calls[1:]) == [
            ({"count": 7}, [["r", {"count": 7}]], False)
        ]
        watch.stop()

    run(r, body)


@BACKENDS
def test_delivers_a_structural_no_op_commit(make):
    r = make()

    async def body():
        await create_state(r)
        watch = await acquire(r, STATE)
        initial = watch.value

        async def rotate(tx):
            items = (await tx.doc(STATE))["items"]
            items.insert(0, items.pop(0))

        await commit(r, rotate)
        newest = (await snapshot(r, STATE, None)).value
        assert newest is not initial and newest == initial
        listener = Listener()
        start(watch, listener)
        await flush(r, watch)
        [call] = listener.calls
        assert call.value is newest and call.ops.thaw()
        assert apply_operations(initial, call.ops) == newest
        watch.stop()

    run(r, body)


@BACKENDS
def test_keeps_earlier_revisions_stable(make):
    r = make()

    async def body():
        await create_state(r)
        watch = await acquire(r, STATE)
        initial = watch.value
        listener = Listener()
        start(watch, listener)
        await set_state(r, 1)
        await flush(r, watch)
        assert listener.calls[0].value is watch.value is not initial
        assert initial.thaw()["value"] == 0
        watch.stop()

    run(r, body)


@BACKENDS
def test_reports_a_change_and_a_retirement_in_one_commit_as_the_retirement(make):
    r = make()

    async def body():
        await put(r, 2)
        watch = await acquire(r)
        before = watch.value
        listener = Listener()
        start(watch, listener)

        async def change_and_retire(tx):
            (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 5
            await tx.retire_doc(COUNTER, conversation_id=PARENT)

        await commit(r, change_and_retire)
        await flush(r, watch)
        assert shown(listener.calls) == [({"count": 2}, [], True)]
        assert listener.calls[0].value is before
        watch.stop()

    run(r, body)


@BACKENDS
def test_follows_its_address_across_a_retirement_and_a_recreation_in_one_call(make):
    r = make()

    async def body():
        await put(r, 2)
        watch = await acquire(r)
        listener = Listener()
        start(watch, listener)

        async def recreate(tx):
            await tx.retire_doc(COUNTER, conversation_id=PARENT)
            (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 10

        await commit(r, recreate)
        await flush(r, watch)
        assert shown(listener.calls) == [({"count": 10}, [["r", {"count": 10}]], True)]
        await put(r, 11)
        await flush(r, watch)
        assert shown(listener.calls[1:]) == [
            ({"count": 11}, [["s", ["count"], 11]], False)
        ]
        assert watch.end is None
        watch.stop()

    run(r, body)


@BACKENDS
def test_sees_a_held_commit_when_memory_adopts_it(make):
    r = make()

    async def body():
        await put(r, 1)
        watch = await acquire(r)
        listener = Listener()
        start(watch, listener)
        commits = len(r.store.commits)
        await bump(r, 4, persistence=DeferredPersistence(math.inf))
        await flush(r, watch)
        assert len(r.store.commits) == commits
        assert shown(listener.calls) == [({"count": 5}, [["s", ["count"], 5]], False)]
        await unload(r)  # stores the held change: nothing more for the watch
        await flush(r, watch)
        assert len(listener.calls) == 1
        watch.stop()

    run(r, body)


# -- ends ------------------------------------------------------------------------------


@BACKENDS
def test_close_discards_a_retirement_pending_before_start(make):
    r = make()

    async def body():
        await put(r, 1)
        watch = await acquire(r)
        baseline = watch.value
        await retire(r)
        await close(r)
        assert await closed(r, watch) == ENDED
        assert watch.value is baseline
        with pytest.raises(RuntimeError, match="stopped"):
            watch.start(Listener())

    run(r, body)


@BACKENDS
def test_close_discards_a_retirement_behind_a_running_call(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        listener = Listener(1)
        start(watch, listener)
        await put(r, 1)
        await wait_for(r, listener.entered)
        await retire(r)
        await close(r)
        assert await closed(r, watch) == ENDED
        listener.release.set()
        await wait_for(r, listener.returned)
        assert listener.counts() == [1]

    run(r, body)


@BACKENDS
def test_stop_is_idempotent_and_a_repeated_or_late_start_is_refused(make):
    r = make()

    async def body():
        await put(r, 0)
        started = await acquire(r)
        started.start(Listener())
        with pytest.raises(RuntimeError, match="already started"):
            started.start(Listener())
        assert started.stop() == STOPPED and started.stop() == STOPPED
        assert await closed(r, started) == STOPPED
        stopped = await acquire(r)
        stopped.stop()
        with pytest.raises(RuntimeError, match="stopped"):
            stopped.start(Listener())
        with pytest.raises(TypeError, match="listener"):
            (await acquire(r)).start(object())

    run(r, body)


@BACKENDS
def test_a_cancelled_acquisition_registers_nothing(make):
    r = make()

    async def body():
        await put(r, 0)
        latch = CancelLatch()
        latch.cancel()
        with pytest.raises(WaitCancelled):
            if r.mode.sync:
                r.session.watch_doc(
                    COUNTER, conversation_id=PARENT, cancel=latch.view()
                )
            else:
                await r.session.awatch_doc(
                    COUNTER, conversation_id=PARENT, cancel=latch.view()
                )
        assert attached(r) == 0
        # Cancelled while it waits for the line.
        gate = r.store.hold("commit")

        def change(tx):
            tx.doc(COUNTER, conversation_id=PARENT)["count"] += 1

        committing = Worker("commit", lambda: r.session.commit(change))
        committing.thread.start()
        assert gate.entered.wait(WAIT)
        waiting = CancelLatch()
        if r.mode.sync:
            acquiring = Worker(
                "watch",
                lambda: r.session.watch_doc(
                    COUNTER, conversation_id=PARENT, cancel=waiting.view()
                ),
            )
            acquiring.thread.start()
            _queued(r)
            waiting.cancel()
            gate.release.set()
            with pytest.raises(WaitCancelled):
                acquiring.value()
        else:
            pending = asyncio.ensure_future(acquire(r))
            await asyncio.to_thread(_queued, r)
            pending.cancel()
            gate.release.set()
            with pytest.raises(asyncio.CancelledError):
                await pending
        committing.value()
        assert attached(r) == 0
        registry = getattr(r.session, "_doc_observers", None)
        assert registry is None or not registry._followed

    run(r, body)


@BACKENDS
def test_a_later_cancellation_ends_it_aborted_without_stopping_a_running_call(make):
    r = make()

    async def body():
        await put(r, 0)
        latch = CancelLatch()
        if r.mode.sync:
            watch = r.session.watch_doc(
                COUNTER, conversation_id=PARENT, cancel=latch.view()
            )
        else:
            watch = await r.session.awatch_doc(
                COUNTER, conversation_id=PARENT, cancel=latch.view()
            )
        listener = Listener(1)
        start(watch, listener)
        await put(r, 1)
        await wait_for(r, listener.entered)
        latch.cancel()
        assert await closed(r, watch) == ABORTED
        assert attached(r) == 0 and not latch._callbacks
        await put(r, 2)
        listener.release.set()
        await wait_for(r, listener.returned)
        assert listener.counts() == [1]

    run(r, body)


@BACKENDS
def test_close_ends_it_without_joining_a_running_call(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        listener = Listener(1)
        start(watch, listener)
        await put(r, 1)
        await wait_for(r, listener.entered)
        await close(r)
        assert await closed(r, watch) == ENDED
        assert not listener.returned.is_set()
        listener.release.set()
        await wait_for(r, listener.returned)

    run(r, body)


@BACKENDS
def test_a_failed_session_fails_its_watches(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        failure = RuntimeError("disk gone")
        r.store.fault("commit", failure)
        with pytest.raises(RuntimeError, match="disk gone"):
            await put(r, 1)
        assert await closed(r, watch) == WatchEnd("failed", failure)

    run(r, body)


@BACKENDS
def test_a_raising_listener_ends_only_its_own_watch(make):
    r = make()

    async def body():
        await put(r, 0)
        failed, healthy = await acquire(r), await acquire(r)
        bug = RuntimeError("listener failed")

        async def raising(call, context):
            raise bug

        failed.start(raising)
        listener = Listener()
        start(healthy, listener)
        await put(r, 1)
        assert await closed(r, failed) == WatchEnd("listener_error", bug)
        await flush(r, healthy)
        assert len(listener.calls) == 1
        assert r.reports == [Report("listener_error", bug)]
        await put(r, 2)
        await flush(r, healthy)
        assert len(listener.calls) == 2 and r.session.failure is None
        healthy.stop()

    run(r, body)


# -- versions, replay, cache and addresses ---------------------------------------------


@BACKENDS
def test_hydrates_a_migration_without_writing_and_then_sees_the_exact_edit(make):
    r = make()

    async def body():
        await put(r, 3)
        await unload(r)
        commits = len(r.store.commits)
        watch = await acquire(r, COUNTER_V2)
        assert watch.value.thaw() == {"count": 3, "v2": True}
        assert len(r.store.commits) == commits
        listener = Listener()
        start(watch, listener)

        async def touch(tx):
            await tx.doc(COUNTER_V2, conversation_id=PARENT)

        await commit(r, touch)
        await flush(r, watch)
        assert listener.calls == []

        async def edit(tx):
            (await tx.doc(COUNTER_V2, conversation_id=PARENT))["count"] = 4

        await commit(r, edit)
        await flush(r, watch)
        assert shown(listener.calls) == [
            ({"count": 4, "v2": True}, [["s", ["count"], 4]], False)
        ]
        watch.stop()

    run(r, body)


@BACKENDS
def test_every_delivered_batch_replays_from_the_acquisition_value(make):
    r = make()

    async def body():
        await create_state(r)
        watch = await acquire(r, STATE)
        replica = [watch.value]
        mismatches = []

        async def replay(call):
            replica[0] = apply_operations(replica[0], call.ops)
            if replica[0] != call.value:
                mismatches.append(call)

        listener = Listener(1, on_call=replay)
        start(watch, listener)

        async def edit(tx):
            state = await tx.doc(STATE)
            state["value"] = 3
            del state["items"][0]

        await commit(r, edit)
        await wait_for(r, listener.entered)
        for value in range(4, 8):

            async def more(tx, value=value):
                state = await tx.doc(STATE)
                state["value"] = value
                state["items"].append(f"i{value}")
                state["retained"]["label"] += "!"

            await commit(r, more)
        listener.release.set()
        await flush(r, watch)
        assert len(listener.calls) == 2 and mismatches == []
        assert replica[0] == watch.value
        watch.stop()

    run(r, body)


@BACKENDS
def test_goes_on_after_the_document_cache_unloads(make):
    r = make()

    async def body():
        await put(r, 1)
        watch = await acquire(r)
        baseline = watch.value
        await unload(r)
        assert (await snapshot(r)).value == baseline
        listener = Listener()
        start(watch, listener)
        await put(r, 7)
        await flush(r, watch)
        assert watch.value.thaw() == {"count": 7}
        watch.stop()

    run(r, body)


@BACKENDS
def test_ignores_the_same_kind_in_another_conversation_or_under_another_key(make):
    r = make()

    async def body():
        async def both(tx):
            (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 1
            (await tx.doc(FAMILY, conversation_id=PARENT, key="a", seed=1))["count"] = 1

        await commit(r, both)
        counter, member = await acquire(r), await acquire(r, FAMILY, key="a")
        listener = Listener()
        start(counter, listener)
        start(member, listener)

        async def others(tx):
            (await tx.doc(COUNTER, conversation_id=OTHER))["count"] = 5
            (await tx.doc(FAMILY, conversation_id=PARENT, key="b", seed=1))["count"] = 5
            (await tx.doc(OTHER_KIND, conversation_id=PARENT))["count"] = 5

        async def retire_others(tx):
            await tx.retire_doc(COUNTER, conversation_id=OTHER)
            await tx.retire_doc(FAMILY, conversation_id=PARENT, key="b")

        await commit(r, others)
        await commit(r, retire_others)
        await commit(r, others)
        await flush(r, counter, member)
        assert listener.calls == []
        assert attached(r) == 2
        counter.stop()
        member.stop()

    run(r, body)


@BACKENDS
def test_takes_the_version_of_a_recreation_by_a_newer_definition_then_its_ops(make):
    r = make()

    async def body():
        await put(r, 1)
        watch = await acquire(r)
        listener = Listener()
        start(watch, listener)

        async def recreate(tx):
            await tx.retire_doc(COUNTER_V2, conversation_id=PARENT)
            (await tx.doc(COUNTER_V2, conversation_id=PARENT))["count"] = 5

        await commit(r, recreate)
        await flush(r, watch)

        async def six(tx):
            (await tx.doc(COUNTER_V2, conversation_id=PARENT))["count"] = 6

        await commit(r, six)
        await flush(r, watch)
        v5, v6 = {"count": 5, "v2": True}, {"count": 6, "v2": True}
        assert shown(listener.calls) == [
            (v5, [["r", v5]], True),
            (v6, [["s", ["count"], 6]], False),
        ]
        watch.stop()

    run(r, body)


# -- retention ----------------------------------------------------------------------------


@BACKENDS
def test_keeps_a_retired_documents_watch_until_it_is_stopped_then_nothing_of_it(
    make,
):
    r = make()

    async def body():
        async def follow(stop):
            await put(r, 1)
            watch = await acquire(r)
            listener = Listener()
            start(watch, listener)
            await retire(r)
            await flush(r, watch)
            if stop:
                watch.stop()
            return weakref.ref(watch), weakref.ref(listener)

        forgotten, _ = await follow(False)
        gc.collect()
        assert forgotten() is not None  # a watch follows its address until stopped
        forgotten().stop()
        stopped, listener = await follow(True)
        gc.collect()
        assert stopped() is None and listener() is None

    run(r, body)


@BACKENDS
def test_a_stopped_watch_keeps_no_session_and_no_listener(make):
    r = make()

    async def body():
        await put(r, 0)
        watch = await acquire(r)
        listener = Listener()
        start(watch, listener)
        await put(r, 1)
        await flush(r, watch)
        assert watch._report is not None  # control: a running watch keeps its Session
        listener_ref = weakref.ref(listener)
        del listener
        watch.stop()
        gc.collect()
        assert listener_ref() is None
        assert watch._detach is watch._report is watch._listener is None
        assert not any(isinstance(o, Session) for o in gc.get_referents(watch))
        assert watch.value.thaw() == {"count": 1}  # what it delivered last stays
        assert watch.end == STOPPED
        assert not r.session._doc_observers._followed

    run(r, body)


# -- task documents -------------------------------------------------------------------


async def write_progress(r, line):
    async def change(tx):
        (await tx.doc(PROGRESS, task_id=20))["lines"].append(line)

    await commit(r, change)


async def finish_task(r):
    async def change(tx):
        tx.set_task(task(terminal=True))

    await commit(r, change)


@BACKENDS
def test_a_task_documents_watch_delivers_its_task_end_retirement_then_ends(make):
    r = make()

    async def body():
        await write_progress(r, "started")
        watch = await acquire(r, PROGRESS, task_id=20)
        assert watch.value.thaw() == {"lines": ["started"]}
        listener = Listener()
        start(watch, listener)
        await finish_task(r)
        assert await closed(r, watch) == ENDED
        assert shown(listener.calls) == [({"lines": ["started"]}, [], True)]
        assert listener.calls[0].value is watch.value
        assert attached(r) == 0 and not r.session._doc_observers._followed
        # The task is terminal: its address is absent for good.
        assert await acquire(r, PROGRESS, task_id=20) is None

    run(r, body)


@BACKENDS
def test_a_task_documents_watch_never_started_ends_with_the_close(make):
    r = make()

    async def body():
        await write_progress(r, "started")
        watch = await acquire(r, PROGRESS, task_id=20)
        await finish_task(r)
        # Its retirement is pending until a start that never comes: open.
        assert watch.end is None and attached(r) == 0
        await close(r)
        assert await closed(r, watch) == ENDED
        with pytest.raises(RuntimeError, match="Watch is stopped"):
            watch.start(Listener())

    run(r, body)


@BACKENDS
def test_a_task_documents_watch_never_started_fails_with_the_session(make):
    r = make()

    async def body():
        await write_progress(r, "started")
        watch = await acquire(r, PROGRESS, task_id=20)
        await finish_task(r)
        failure = RuntimeError("disk gone")
        r.store.fault("commit", failure)
        with pytest.raises(RuntimeError, match="disk gone"):
            await put(r, 1)
        assert await closed(r, watch) == WatchEnd("failed", failure)

    run(r, body)


@BACKENDS
def test_a_task_documents_busy_watch_fails_with_the_session_before_its_retirement(
    make,
):
    r = make()

    async def body():
        await write_progress(r, "started")
        watch = await acquire(r, PROGRESS, task_id=20)
        listener = Listener(1)
        start(watch, listener)
        await write_progress(r, "more")
        await wait_for(r, listener.entered)
        await finish_task(r)
        failure = RuntimeError("disk gone")
        r.store.fault("commit", failure)
        with pytest.raises(RuntimeError, match="disk gone"):
            await put(r, 1)
        assert await closed(r, watch) == WatchEnd("failed", failure)
        listener.release.set()
        await wait_for(r, listener.returned)
        assert [c.value.thaw() for c in listener.calls] == [
            {"lines": ["started", "more"]}
        ]

    run(r, body)


@BACKENDS
def test_a_task_documents_watch_ends_only_after_its_running_retirement_call(make):
    r = make()

    async def body():
        await write_progress(r, "started")
        watch = await acquire(r, PROGRESS, task_id=20)
        listener = Listener(1)
        start(watch, listener)

        async def retire_progress(tx):
            await tx.retire_doc(PROGRESS, task_id=20)

        await commit(r, retire_progress)
        await wait_for(r, listener.entered)
        await finish_task(r)
        assert watch.end is None
        listener.release.set()
        assert await closed(r, watch) == ENDED
        assert listener.returned.is_set()

    run(r, body)


@BACKENDS
def test_keeps_no_task_documents_watch_once_its_task_ended(make):
    r = make()

    async def body():
        await write_progress(r, "started")

        async def follow():
            watch = await acquire(r, PROGRESS, task_id=20)
            start(watch, Listener())
            return weakref.ref(watch)

        ref = await follow()
        gc.collect()
        assert ref() is not None  # control: it stays while its task runs
        await finish_task(r)
        deadline = time.monotonic() + WAIT
        while True:  # it ends once it delivered the retirement
            gc.collect()
            if ref() is None:
                break
            assert time.monotonic() < deadline, "the ended watch stayed alive"
            if r.mode.sync:
                time.sleep(0.001)
            else:
                await asyncio.sleep(0.001)
        assert attached(r) == 0 and not r.session._doc_observers._followed

    run(r, body)


# -- TaskRuntime.watch_doc ----------------------------------------------------------------


NOTES = define_doc(
    "test.watch.notes", 1, "session", lambda: {"text": ""}, checkpoint_when=never
)
ABSENT = define_doc(
    "test.watch.absent", 1, "session", lambda: {"text": ""}, checkpoint_when=never
)


async def _no_abort(*_args):
    raise AssertionError("not aborted")


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_a_tasks_watch_stops_when_its_invocation_ends(kind, tmp_path):
    store = (
        MemoryStorage()
        if kind == "memory"
        else open_sqlite_storage(str(tmp_path / "w.sqlite"), mode="create")
    )
    session = Session(store)
    seen: dict[str, Any] = {}
    done = threading.Event()
    delivered: list[str] = []

    async def listener(call, context):
        delivered.append(call.value.thaw()["text"])

    async def run_phase(task_record, runtime, context):
        seen["runtime"] = runtime
        seen["absent"] = await runtime.watch_doc(ABSENT)
        watch = await runtime.watch_doc(NOTES)
        seen["watch"] = watch
        seen["value"] = watch.value.thaw()
        watch.start(listener)
        await runtime.commit(
            lambda tx, current: {
                "status": "terminal",
                "outcome": {"status": "completed", "result": None},
            }
        )
        done.set()

    definition = define_task(
        "test.watcher", 1, lambda _: {"phase": "run"}, {"run": run_phase}, _no_abort
    )

    def notes(text):
        def change(tx):
            tx.doc(NOTES)["text"] = text

        session.commit(change)

    notes("hello")
    conversation = session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    session.commit(
        lambda tx: tx.create_task(
            definition,
            None,
            ownership={"kind": "conversation"},
            conversation_id=conversation,
        )
    )
    scheduler = TaskScheduler(session, [definition])
    scheduler.open()
    scheduler.resume()
    try:
        assert done.wait(WAIT)
        watch = seen["watch"]
        assert seen["absent"] is None and seen["value"] == {"text": "hello"}
        # The step after the phase ends the invocation, which stops the watch.
        assert watch.wait_closed(timeout=WAIT) == STOPPED
        notes("after")
        session.read_on_line(lambda: None)
        assert delivered == []
        with pytest.raises(InvocationEnded):
            asyncio.run(seen["runtime"].watch_doc(NOTES))
    finally:
        session.close(timeout=WAIT)


# -- PendingOps (pure) -------------------------------------------------------------------


def ops(*batch):
    return OwnedJson(list(batch))


def taken(pending):
    result = pending.take()
    return result if result is REPLACE else result.thaw()


def test_pending_ops_keep_one_batch_by_reference_and_fold_leaves():
    pending = PendingOps()
    assert taken(pending) == []
    lone = ops(["s", ["n"], 1])
    pending.push(ops())
    pending.push(lone)
    assert pending.size == 1 and pending.take() is lone
    for batch in (
        ops(["a", ["t"], "x"]),
        ops(["a", ["t"], "y"], ["s", ["n"], 1]),
        ops(["s", ["n"], 2], ["a", ["t"], "z"]),
    ):
        pending.push(batch)
    # Leaf operations on different paths commute: one per path.
    assert taken(pending) == [["a", ["t"], "xyz"], ["s", ["n"], 2]]
    pending.push(ops(["s", ["t"], "a"]))
    pending.push(ops(["a", ["t"], "b"]))
    pending.push(ops(["s", ["u"], 1], ["a", ["u"], "c"]))
    assert taken(pending) == [["s", ["t"], "ab"], ["s", ["u"], 1], ["a", ["u"], "c"]]


def test_pending_ops_clear_the_leaf_index_at_a_structural_operation():
    pending = PendingOps()
    pending.push(ops(["s", ["n"], 1]))
    pending.push(ops(["s", ["o"], {"k": 1}], ["s", ["n"], 2]))
    pending.push(ops(["d", ["x"]], ["s", ["n"], 3]))
    assert taken(pending) == [
        ["s", ["n"], 1],
        ["s", ["o"], {"k": 1}],
        ["s", ["n"], 2],
        ["d", ["x"]],
        ["s", ["n"], 3],
    ]
    # A path key is exact: ["a.b"] and ["a", "b"] never merge.
    pending.push(ops(["s", ["a.b"], 1]))
    pending.push(ops(["s", ["a", "b"], 2], ["s", ["a.b"], 3]))
    assert taken(pending) == [["s", ["a.b"], 3], ["s", ["a", "b"], 2]]


def test_pending_ops_drop_everything_before_a_root_replacement():
    pending = PendingOps()
    pending.push(ops(["s", ["n"], 1]))
    root = ops(["r", {"n": 9}])
    pending.push(root)
    assert pending.take() is root
    pending.push(ops(["s", ["n"], 1]))
    pending.push(ops(["s", ["m"], 1], ["r", {"n": 8}], ["s", ["n"], 2]))
    assert taken(pending) == [["r", {"n": 8}], ["s", ["n"], 2]]


def test_pending_ops_overflow_into_one_replacement_until_a_root_batch():
    pending = PendingOps()
    big = ops(*(["s", [f"k{i}"], i] for i in range(MAX_PENDING_OPS + 5)))
    pending.push(big)
    assert pending.size == MAX_PENDING_OPS + 5  # one batch counts as received
    pending.push(ops(["s", ["x"], 1]))
    assert pending.size == 1 and taken(pending) is REPLACE
    for half in range(3):
        pending.push(ops(*(["s", [f"h{half}-{i}"], i] for i in range(4_000))))
    assert taken(pending) is REPLACE
    pending.push(ops(*(["s", [f"k{i}"], i] for i in range(MAX_PENDING_OPS + 1))))
    pending.push(ops(["s", ["y"], 1]))
    root = ops(["r", {}])
    pending.push(root)
    assert pending.take() is root
    assert taken(pending) == []


def test_a_watch_has_the_pi_watch_handle_surface():
    assert {"value", "end", "start", "stop", "wait_closed", "await_closed"} <= set(
        dir(Watch)
    )
