"""DE27e: the Session's bounded document cache.

Ported from Pi durable 1.5.0 ``session-document-retention.test.ts``
(f9a26365) over Memory, SQLite and the SQLite store reopened after every
commit, sync and async. A cached document that is not pinned leaves the
cache once it was not used for ``document_retention_ms`` and loads again
from Storage with the same value, continuing the stored deltas and bases and
migrating again; documents with held changes, attached observers or in a
running transaction never leave. Eviction writes nothing, so no process
death cut applies.
"""

from __future__ import annotations

import asyncio
import math
import random
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from storage_contract_cases import backend as backend
from test_session_documents import commit, seed
from test_session_documents import mode as mode
from test_session_tx_core import Store

from pipy_harness.native.durable import document_retention as retention_module
from pipy_harness.native.durable.document_retention import (
    DEFAULT_DOCUMENT_RETENTION_MS,
    document_retention,
    set_default_document_retention,
)
from pipy_harness.native.durable.documents import define_doc, define_doc_family
from pipy_harness.native.durable.documents import resolve as resolve_address
from pipy_harness.native.durable.session_core import DeferredPersistence, Session

pytestmark = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)

PARENT = 7
OWNERLESS = {"kind": "ownerless"}


def never(*_):
    return False


COUNTER = define_doc(
    "test.retention.counter",
    1,
    "conversation",
    lambda: {"count": 0},
    "latest",
    "initial",
    checkpoint_when=never,
)
REWINDABLE = define_doc(
    "test.retention.rewindable",
    1,
    "conversation",
    lambda: {"count": 0},
    "rewindable",
    "asOf",
    checkpoint_when=never,
)
EVENT: Any = define_doc_family(
    "test.retention.event",
    1,
    "conversation",
    lambda seq: {"seq": seq},
    "latest",
    "initial",
    checkpoint_when=never,
)
SESSION_COUNTER = define_doc(
    "test.retention.session-counter",
    1,
    "session",
    lambda: {"count": 0},
    checkpoint_when=never,
)


def failing_checkpoint(*_):
    raise RuntimeError("checkpoint failed")


FAILING = define_doc(
    "test.retention.failing",
    1,
    "session",
    lambda: {"count": 0},
    checkpoint_when=failing_checkpoint,
)


class Timers:
    """A host ``set_timer`` over the test clock; fired from the test thread."""

    def __init__(self, clock):
        self.clock = clock
        self.armed: list[SimpleNamespace] = []

    def set_timer(self, callback, delay):
        timer = SimpleNamespace(
            callback=callback, at=self.clock.now + delay, disarmed=False, fired=False
        )
        self.armed.append(timer)

        def disarm():
            timer.disarmed = True

        return disarm

    def pending(self):
        return [t for t in self.armed if not t.disarmed and not t.fired]

    def fire_due(self):
        """Fire every due timer off any event loop, as a host timer thread does."""
        for timer in list(self.pending()):
            if timer.at <= self.clock.now:
                timer.fired = True
                timer.callback()


@pytest.fixture
def make(backend, mode):
    """Rigs over one backend: a Session with a test clock, timers and retention."""
    made = []

    def build(retention, *, inner=None, now=None):
        if inner is None:
            inner = backend.new()
            seed(inner, {"type": "conversation", "value": {"id": PARENT}})
        clock = SimpleNamespace(now=1_000.0)
        timers = Timers(clock)
        store = Store(inner)
        reports = []
        session = Session(
            store,
            on_report=reports.append,
            now=now or (lambda: clock.now),
            set_timer=timers.set_timer,
            document_retention_ms=retention,
        )
        r = SimpleNamespace(
            session=session,
            inner=inner,
            store=store,
            mode=mode,
            clock=clock,
            timers=timers,
            reports=reports,
        )
        made.append(r)
        return r

    yield build
    for r in made:
        if r.session.end is None:
            r.session.close()


def run(r, body):
    return r.mode.run(body)


def sizes(r):
    return r.session._cache.retention.sizes()


def cached(r, spec, conversation=PARENT):
    """The cached incarnation at ``spec``'s address, without a use."""
    found = resolve_address(spec, None if spec.scope == "session" else conversation)
    return r.session._cache._documents.get(found[0])


async def snapshot(r, spec, conversation=PARENT, **options):
    if r.mode.sync:
        found = r.session.snapshot(spec, conversation_id=conversation, **options)
    else:
        found = await r.session.asnapshot(spec, conversation_id=conversation, **options)
    return None if found is None else found.value.thaw()


async def as_of(r, spec, at, conversation=PARENT):
    if r.mode.sync:
        found = r.session.snapshot_as_of(spec, conversation_id=conversation, at=at)
    else:
        found = await r.session.asnapshot_as_of(
            spec, conversation_id=conversation, at=at
        )
    return None if found is None else found.value.thaw()


async def on_line(r):
    """An empty line job; its exit sweeps."""
    if r.mode.sync:
        r.session.read_on_line(lambda: None)
    else:
        await r.session.aread_on_line(lambda: None)


async def fire(r):
    """Fire the due timers from a thread with no event loop; wait for their jobs."""
    if r.mode.sync:
        r.timers.fire_due()
    else:
        await asyncio.to_thread(r.timers.fire_due)


async def bump(r, by=1, conversation=PARENT, spec=COUNTER):
    async def change(tx):
        (await tx.doc(spec, conversation_id=conversation))["count"] += by

    await commit(r, change)


async def touch_session_counter(r):
    async def change(tx):
        await tx.doc(SESSION_COUNTER)

    await commit(r, change)


def reads(r):
    return r.store.count("document")


# -- eviction and reload --------------------------------------------------------


def test_evicts_an_idle_document_after_retention_and_reloads_the_same_value(make):
    r = make(60_000)

    async def body():
        await bump(r, 3)
        assert cached(r, COUNTER) is not None
        # Inside the retention period: still cached.
        r.clock.now += 59_000
        await bump(r, 0)
        await on_line(r)
        assert cached(r, COUNTER) is not None
        # Past it with no use since: the next line exit evicts it.
        r.clock.now += 61_000
        await commit(r, lambda tx: _nothing())
        await touch_session_counter(r)
        assert cached(r, COUNTER) is None
        assert cached(r, SESSION_COUNTER) is not None
        before = reads(r)
        assert await snapshot(r, COUNTER) == {"count": 3}
        assert reads(r) > before

    run(r, body)


async def _nothing():
    return None


def test_retention_zero_evicts_right_after_use_on_the_line(make):
    r = make(0)

    async def body():
        await bump(r)
        assert sizes(r)["cached"] == 0
        before = reads(r)
        assert await snapshot(r, COUNTER) == {"count": 1}
        assert reads(r) > before
        # The snapshot's load left with its line job.
        assert sizes(r)["cached"] == 0
        assert r.store.commits  # eviction never writes
        written = len(r.store.commits)
        await on_line(r)
        assert len(r.store.commits) == written

    run(r, body)


def test_an_attached_incarnation_never_leaves_until_its_last_observer_detaches(make):
    r = make(1_000)

    async def body():
        await bump(r)
        key = resolve_address(COUNTER, PARENT)[0]
        record_id = cached(r, COUNTER).record.id
        first = r.session._cache.retention.attach(key, record_id)
        second = r.session._cache.retention.attach(key, record_id)
        r.clock.now += 1_000_000
        await bump(r)
        await fire(r)
        await on_line(r)
        r.clock.now += 1_000_000
        await touch_session_counter(r)
        before = reads(r)
        assert await snapshot(r, COUNTER) == {"count": 2}
        assert reads(r) == before
        assert sizes(r)["attached"] == 1
        first()
        first()  # a release counts once
        r.clock.now += 1_000_000
        await touch_session_counter(r)
        assert cached(r, COUNTER) is not None
        second()
        r.clock.now += 1_000_000
        await touch_session_counter(r)
        assert cached(r, COUNTER) is None
        assert sizes(r)["attached"] == 0

    run(r, body)


def test_an_attached_pin_is_per_incarnation_not_per_address(make):
    r = make(0)

    async def body():
        await bump(r)
        key = resolve_address(COUNTER, PARENT)[0]
        release = None

        async def load(tx):
            await tx.doc(COUNTER, conversation_id=PARENT)
            nonlocal release
            release = r.session._cache.retention.attach(
                key, cached(r, COUNTER).record.id
            )

        await commit(r, load)
        assert cached(r, COUNTER) is not None

        async def retire(tx):
            await tx.retire_doc(COUNTER, conversation_id=PARENT)

        await commit(r, retire)
        await bump(r, 5)
        # The new incarnation is not attached: it leaves at once.
        assert cached(r, COUNTER) is None
        assert release is not None
        release()
        assert await snapshot(r, COUNTER) == {"count": 5}

    run(r, body)


def test_a_stale_idle_entry_never_evicts_an_attached_incarnation(make):
    r = make(0)

    async def body():
        await bump(r)
        key = resolve_address(COUNTER, PARENT)[0]
        retention = r.session._cache.retention
        assert cached(r, COUNTER) is None
        record_id = (await snapshot_record(r)).record.id
        # A use reported off the line after the sweep evicted the document.
        retention.used(key, record_id, False)
        release = retention.attach(key, record_id)
        assert await snapshot(r, COUNTER) == {"count": 1}  # loads and installs
        r.clock.now += 1_000_000
        await on_line(r)
        assert cached(r, COUNTER) is not None
        release()
        await on_line(r)
        assert cached(r, COUNTER) is None

    run(r, body)


def test_a_late_use_of_an_older_incarnation_never_evicts_an_attached_one(make):
    r = make(0)

    async def body():
        await bump(r)
        key = resolve_address(COUNTER, PARENT)[0]
        retention = r.session._cache.retention
        old_id = (await snapshot_record(r)).record.id

        async def retire(tx):
            await tx.retire_doc(COUNTER, conversation_id=PARENT)

        await commit(r, retire)
        await bump(r, 5)
        new_id = (await snapshot_record(r)).record.id
        assert new_id != old_id and cached(r, COUNTER) is None
        release = retention.attach(key, new_id)
        assert await snapshot(r, COUNTER) == {"count": 5}  # attached reload
        # A use of the old incarnation reported late, off the line.
        retention.used(key, old_id, False)
        r.clock.now += 1_000_000
        await on_line(r)
        assert cached(r, COUNTER) is not None
        release()
        await on_line(r)
        assert cached(r, COUNTER) is None

    run(r, body)


async def snapshot_record(r):
    if r.mode.sync:
        return r.session.snapshot(COUNTER, conversation_id=PARENT)
    return await r.session.asnapshot(COUNTER, conversation_id=PARENT)


def test_a_transaction_never_loses_a_document_it_holds(make):
    r = make(0)

    async def body():
        await bump(r)
        inside = threading.Event()
        # A sweep timer fires from a host thread while a commit holds the line.
        firing = threading.Thread(target=lambda: (inside.wait(10), r.timers.fire_due()))
        firing.start()

        async def change(tx):
            draft = await tx.doc(COUNTER, conversation_id=PARENT)
            r.clock.now += 1_000_000
            inside.set()
            if r.mode.sync:
                time.sleep(0.1)
            else:
                await asyncio.sleep(0.1)
            # Its sweep job waits for the line behind this transaction.
            assert firing.is_alive()
            assert cached(r, COUNTER) is not None
            draft["count"] += 10

        await commit(r, change)
        firing.join(10)
        assert not firing.is_alive()
        assert sizes(r)["sweeps"] == 1
        assert await snapshot(r, COUNTER) == {"count": 11}
        await bump(r)
        assert await snapshot(r, COUNTER) == {"count": 12}

    run(r, body)


def test_writes_after_a_reload_continue_the_stored_deltas_and_bases(make):
    def every_third(_value, _ops, info):
        return info.deltas_since_base >= 2

    spec = define_doc(
        "test.retention.checkpointed",
        1,
        "conversation",
        lambda: {"count": 0},
        "latest",
        "initial",
        checkpoint_when=every_third,
    )

    def history(retention):
        r = make(retention)

        async def body():
            for _ in range(7):
                await bump(r, spec=spec)
                await on_line(r)
            assert await snapshot(r, spec) == {"count": 7}
            return [w.to_tree() for batch in r.store.commits for w in batch]

        return r, run(r, body)

    _, writes = history(0)
    _, kept = history(math.inf)
    assert writes == kept
    kinds = [w["content"]["kind"] for w in writes if w["type"] == "document.change"]
    assert "base" in kinds and "delta" in kinds
    creations = [w for w in writes if w["type"] == "document.create"]
    assert len(creations) == 1


def test_keeps_history_and_forks_of_rewindable_documents_after_eviction(make):
    r = make(0)

    async def body():
        async def at(count):
            async def change(tx):
                (await tx.doc(REWINDABLE, conversation_id=PARENT))["count"] = count
                return (await tx.append_entry(PARENT, {"kind": "note"})).id

            return await commit(r, change)

        first, second = await at(1), await at(2)
        assert sizes(r)["cached"] == 0
        assert await as_of(r, REWINDABLE, first) == {"count": 1}
        assert await as_of(r, REWINDABLE, second) == {"count": 2}

        async def fork(tx):
            return (await tx.fork_conversation(PARENT, first, OWNERLESS)).id

        child = await commit(r, fork)
        assert sizes(r)["cached"] == 0
        assert await snapshot(r, REWINDABLE, child) == {"count": 1}
        assert await snapshot(r, REWINDABLE) == {"count": 2}

    run(r, body)


def test_bounds_a_family_with_a_member_per_event(make):
    r = make(0)

    async def body():
        for seq in range(60):

            async def change(tx, seq=seq):
                await tx.doc(EVENT, conversation_id=PARENT, key=str(seq), seed=seq)

            await commit(r, change)
        assert sizes(r)["cached"] == 0
        assert await snapshot(r, EVENT, key="23") == {"seq": 23}

    run(r, body)


def test_keeps_the_cache_of_a_long_lived_session_bounded(make):
    r = make(10_000)

    async def body():
        for seq in range(120):

            async def change(tx, seq=seq):
                member = await tx.doc(
                    EVENT, conversation_id=PARENT, key=str(seq), seed=0
                )
                member["seq"] = seq

            await commit(r, change)
            r.clock.now += 1_000
        await on_line(r)
        # Only what was used in the last 10 s.
        assert sizes(r)["cached"] <= 11
        assert await snapshot(r, EVENT, key="5") == {"seq": 5}

    run(r, body)


def test_a_raising_clock_never_changes_a_commit_outcome(make):
    state = SimpleNamespace(fail=False, now=1_000.0)

    def now():
        if state.fail:
            raise RuntimeError("clock")
        return state.now

    r = make(0, now=now)

    async def body():
        state.fail = True
        await bump(r, 42)
        assert await snapshot(r, COUNTER) == {"count": 42}
        state.fail = False
        assert await snapshot(r, COUNTER) == {"count": 42}
        # DE39b (Pi safeNow): the first raise is reported once, wall time serves.
        assert [(x.kind, x.callback, str(x.error)) for x in r.reports] == [
            ("host_error", "now", "clock")
        ]

    run(r, body)


def test_evicts_after_a_commit_whose_settlement_fails(make):
    r = make(10_000)

    async def body():
        await bump(r)

        async def create(tx):
            await tx.doc(FAILING)

        await commit(r, create)

        async def change(tx):
            (await tx.doc(FAILING))["count"] += 1
            r.clock.now += 1_000_000

        with pytest.raises(RuntimeError, match="checkpoint failed"):
            await commit(r, change)
        assert sizes(r)["cached"] == 0
        assert r.session.failure is None

    run(r, body)


def test_evicts_promptly_once_the_retention_is_shortened(make):
    retention = SimpleNamespace(ms=600_000)
    r = make(lambda: retention.ms)

    async def body():
        await bump(r)
        assert [t.at for t in r.timers.pending()] == [601_000.0]
        retention.ms = 0
        r.clock.now += 2_000
        # A cache hit off the line: the pending sweep moves up.
        assert await snapshot(r, COUNTER) == {"count": 1}
        assert [t.at for t in r.timers.pending()] == [3_000.0]
        await fire(r)
        assert sizes(r)["cached"] == 0
        assert sizes(r)["sweeps"] == 1

    run(r, body)


def test_evicts_on_its_own_timer_without_a_commit(make):
    r = make(20)
    r.session._set_timer = None  # the daemon timer thread fallback

    async def body():
        await bump(r)
        r.clock.now += 1_000
        until = time.monotonic() + 5
        while sizes(r)["cached"] and time.monotonic() < until:
            if r.mode.sync:
                time.sleep(0.01)
            else:
                await asyncio.sleep(0.01)
        assert sizes(r)["cached"] == 0

    run(r, body)


def test_migrates_a_document_again_after_its_eviction(make):
    migrations = []
    v1 = define_doc(
        "test.retention.migrating",
        1,
        "session",
        lambda: {"count": 1},
        checkpoint_when=never,
    )

    def migrate(value, from_version):
        migrations.append(from_version)
        return {"count": value["count"], "migrated": True}

    v2 = define_doc(
        "test.retention.migrating",
        2,
        "session",
        lambda: {"count": 0, "migrated": True},
        checkpoint_when=never,
        migrate=migrate,
    )

    def run_with(retention):
        r = make(retention)

        async def body():
            async def create(tx):
                await tx.doc(v1)

            await commit(r, create)
            for _ in range(2):
                found = (
                    r.session.snapshot(v2)
                    if r.mode.sync
                    else await r.session.asnapshot(v2)
                )
                assert found.value.thaw() == {"count": 1, "migrated": True}
                await on_line(r)
            # Not written back: the stored document keeps version 1.
            stored = r.inner.find_document(resolve_address(v2)[1], "current")
            assert r.inner.document(stored.id, "current").to_tree()["version"] == 1

        run(r, body)

    run_with(0)
    assert len(migrations) == 2  # each cold load migrates again
    migrations.clear()
    run_with(math.inf)
    assert len(migrations) == 1


def test_held_changes_pin_their_document_until_stored(make):
    r = make(0)

    async def body():
        await bump(r)

        async def change(tx):
            (await tx.doc(COUNTER, conversation_id=PARENT))["count"] += 1

        await r.mode.commit(r, change, persistence=DeferredPersistence(60_000))
        # Due sweep timers fire; the hold's own deadline is not reached.
        r.clock.now += 1_000
        await fire(r)
        await on_line(r)
        assert cached(r, COUNTER) is not None
        assert sizes(r)["held"] == 1
        assert await snapshot(r, COUNTER) == {"count": 2}
        if r.mode.sync:
            r.session.unload_documents()
        else:
            await r.session.aunload_documents()
        assert sizes(r)["held"] == 0
        assert await snapshot(r, COUNTER) == {"count": 2}
        assert cached(r, COUNTER) is None

    run(r, body)


def test_one_sweep_job_per_burst_while_a_commit_holds_the_line(make):
    r = make(0)

    async def body():
        for seq in range(30):

            async def create(tx, seq=seq):
                await tx.doc(EVENT, conversation_id=PARENT, key=str(seq), seed=seq)

            await commit(r, create)
        assert sizes(r)["cached"] == 0
        before = len(r.timers.armed)

        async def many(tx):
            for seq in range(30):
                (await tx.doc(EVENT, conversation_id=PARENT, key=str(seq), seed=0))[
                    "seq"
                ] += 1

        await commit(r, many)
        assert sizes(r)["cached"] == 0
        assert len(r.timers.armed) - before <= 1

    run(r, body)


def test_close_disarms_the_pending_sweep(make):
    r = make(60_000)

    async def body():
        await bump(r)
        assert len(r.timers.pending()) == 1

    run(r, body)
    if r.mode.sync:
        r.session.close()
    else:
        asyncio.run(r.session.aclose())
    assert r.timers.pending() == []
    assert sizes(r)["cached"] == 0


def test_unload_clears_the_order_and_the_pending_sweep(make):
    r = make(60_000)

    async def body():
        await bump(r)
        if r.mode.sync:
            r.session.unload_documents()
        else:
            await r.session.aunload_documents()
        assert r.timers.pending() == []
        assert sizes(r)["idle"] == 0
        assert await snapshot(r, COUNTER) == {"count": 1}
        assert sizes(r)["idle"] == 1

    run(r, body)


def test_same_values_and_writes_with_documents_evicted_at_once_as_kept(make):
    def workload(retention):
        r = make(retention)
        rng = random.Random(27)

        async def body():
            seen = []
            entries = []
            for step in range(40):
                choice = rng.randrange(4)
                if choice == 0:

                    async def edit(tx, step=step):
                        (await tx.doc(REWINDABLE, conversation_id=PARENT))["count"] = (
                            step
                        )
                        member = await tx.doc(
                            EVENT, conversation_id=PARENT, key=str(step % 5), seed=step
                        )
                        member["seq"] += 1
                        return (await tx.append_entry(PARENT, {"kind": "note"})).id

                    entries.append(await commit(r, edit))
                elif choice == 1:
                    await bump(r, step)
                elif choice == 2:
                    seen.append(await snapshot(r, COUNTER))
                    seen.append(await snapshot(r, EVENT, key=str(step % 5)))
                else:
                    r.clock.now += rng.choice([0, 500, 5_000])
                    await touch_session_counter(r)
            seen.extend([await as_of(r, REWINDABLE, at) for at in entries])
            seen.append(await snapshot(r, REWINDABLE))
            return seen, [w.to_tree() for batch in r.store.commits for w in batch]

        return run(r, body)

    assert workload(0) == workload(math.inf) == workload(1_000)


# -- settings ---------------------------------------------------------------------


@pytest.mark.parametrize("given", [None, math.nan, -5, "soon", True, object()])
def test_a_retention_that_is_not_milliseconds_is_the_default(make, given):
    assert document_retention(given) == DEFAULT_DOCUMENT_RETENTION_MS
    r = make(given)

    async def body():
        await bump(r)
        r.clock.now += 60_000
        await touch_session_counter(r)
        # The ten-minute default holds it.
        assert cached(r, COUNTER) is not None
        r.clock.now += 600_000
        await touch_session_counter(r)
        assert cached(r, COUNTER) is None

    run(r, body)


def test_infinity_keeps_documents_and_arms_no_timer(make):
    r = make(math.inf)

    async def body():
        await bump(r)
        r.clock.now += 1e15
        await touch_session_counter(r)
        assert cached(r, COUNTER) is not None
        assert r.timers.armed == []

    run(r, body)


def test_a_raising_retention_getter_is_the_default(make):
    def broken():
        raise RuntimeError("settings")

    r = make(broken)

    async def body():
        await bump(r)
        assert [t.at for t in r.timers.pending()] == [601_000.0]
        assert r.reports == []

    run(r, body)


def test_a_settings_getter_change_applies_at_the_next_use(make):
    settings = SimpleNamespace(document_retention_ms=None)
    r = make(lambda: settings.document_retention_ms)

    async def body():
        await bump(r)
        r.clock.now += 60_000
        await on_line(r)
        assert cached(r, COUNTER) is not None
        settings.document_retention_ms = 0
        await on_line(r)
        assert cached(r, COUNTER) is None

    run(r, body)


def test_the_default_retention_is_forceable_for_a_test_run(make, monkeypatch):
    monkeypatch.setattr(retention_module, "_default_retention", 600_000.0)
    r = make(None)

    async def body():
        await bump(r)
        assert cached(r, COUNTER) is not None
        set_default_document_retention(0)
        await on_line(r)
        assert cached(r, COUNTER) is None

    run(r, body)
