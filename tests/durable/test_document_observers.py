"""DE28a: Session document observers (Pi 1.5 ``observeDoc``).

Ported from Pi durable 1.5.0 (f9a26365) ``session-observers.test.ts``,
``session-deferred-commits.test.ts`` ("publications"),
``session-document-retention.test.ts`` (watch pins) and
``harness-observers.test.ts`` (task documents) over Memory, SQLite and the
SQLite store reopened after every commit, sync and async, plus a reopened
SQLite file and SIGKILL cuts in a child process. An observer attaches on the
Session line, follows its address through stored commits at publication and
held commits when memory adopts them, and ends once.
"""

from __future__ import annotations

import asyncio
import gc
import json
import math
import signal
import subprocess
import sys
import threading
import time
import weakref
from types import SimpleNamespace
from typing import Any

import pytest
from sqlite_child_support import PRELUDE
from storage_contract_cases import backend as backend
from test_session_documents import mode as mode
from test_session_documents import seed, task
from test_session_tx_core import Store, Worker

from pipy_harness.native.durable import document_observers as observers_module
from pipy_harness.native.durable.document_observers import WatchEnd, WatchValue
from pipy_harness.native.durable.documents import define_doc, define_doc_family
from pipy_harness.native.durable.documents import resolve as resolve_address
from pipy_harness.native.durable.reports import Report
from pipy_harness.native.durable.session import (
    CancelLatch,
    SessionClosedError,
    SessionFailed,
    WaitCancelled,
)
from pipy_harness.native.durable.session_core import (
    CommitCallback,
    DeferredPersistence,
    Session,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tx import DocumentCommitChange

WAIT = 10
PARENT, OTHER = 7, 8


def never(*_):
    return False


COUNTER = define_doc(
    "test.observe.counter",
    1,
    "conversation",
    lambda: {"count": 0},
    "latest",
    "initial",
    checkpoint_when=never,
)
COUNTER_V2 = define_doc(
    "test.observe.counter",
    2,
    "conversation",
    lambda: {"count": 0, "v2": True},
    "latest",
    "initial",
    checkpoint_when=never,
    migrate=lambda value, _version: {**value, "v2": True},
)
OTHER_KIND = define_doc(
    "test.observe.other",
    1,
    "conversation",
    lambda: {"count": 0},
    "latest",
    "initial",
    checkpoint_when=never,
)
FAMILY: Any = define_doc_family(
    "test.observe.family",
    1,
    "conversation",
    lambda seed: {"seed": seed, "count": 0},
    "latest",
    "initial",
    checkpoint_when=never,
)
SESSION_COUNTER = define_doc(
    "test.observe.session-counter",
    1,
    "session",
    lambda: {"count": 0},
    checkpoint_when=never,
)
PROGRESS: Any = define_doc(
    "test.observe.progress",
    1,
    "task",
    lambda: {"lines": []},
    checkpoint_when=never,
)
HELD = DeferredPersistence(math.inf)

BACKENDS = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)


@pytest.fixture
def make(backend, mode):
    """Rigs over one backend: conversations 7 and 8 and task 20 in 7."""
    made = []

    def build(retention=math.inf):
        inner = backend.new()
        seed(
            inner,
            {"type": "conversation", "value": {"id": PARENT}},
            {"type": "conversation", "value": {"id": OTHER}},
            {"type": "task", "value": task()},
        )
        store = Store(inner)
        reports: list[Report] = []
        session = Session(
            store, on_report=reports.append, document_retention_ms=retention
        )
        r = SimpleNamespace(
            session=session, inner=inner, store=store, mode=mode, reports=reports
        )
        made.append(r)
        return r

    yield build
    for r in made:
        r.store.release_all()
        if r.session.end is None:
            try:
                r.session.close(timeout=WAIT)
            except Exception:  # noqa: BLE001, S110 - a failed rig already failed
                pass


class Recorder:
    """An observer recording each call and end; ``log`` records the order."""

    def __init__(self, log=None):
        self.calls: list[Any] = []
        self.log = log
        self.ended = threading.Event()

    def advance(self, call, context):
        assert context is None
        self.calls.append(call)
        if self.log is not None:
            self.log.append("observer")

    def end(self, end):
        self.calls.append(end)
        self.ended.set()


def shown(calls):
    return [
        ("value", c.value.thaw(), c.ops.thaw(), c.retired)
        if type(c) is WatchValue
        else ("end", c.kind, c.error)
        for c in calls
    ]


def run(r, body):
    return r.mode.run(body)


async def observe(r, spec, observer, **address):
    if spec.scope == "conversation" and "conversation_id" not in address:
        address["conversation_id"] = PARENT
    if r.mode.sync:
        return r.session.observe_doc(spec, observer, **address)
    return await r.session.aobserve_doc(spec, observer, **address)


async def commit(r, cb, **kw):
    return await r.mode.commit(r, cb, **kw)


async def bump(r, by=1, conversation=PARENT, spec=COUNTER, **kw):
    async def change(tx):
        (await tx.doc(spec, conversation_id=conversation))["count"] += by

    await commit(r, change, **kw)


async def put(r, count, conversation=PARENT):
    async def change(tx):
        (await tx.doc(COUNTER, conversation_id=conversation))["count"] = count

    await commit(r, change)


async def retire(r, conversation=PARENT, spec=COUNTER):
    async def change(tx):
        await tx.retire_doc(spec, conversation_id=conversation)

    await commit(r, change)


async def snapshot(r, spec=COUNTER, conversation=PARENT):
    if r.mode.sync:
        return r.session.snapshot(spec, conversation_id=conversation)
    return await r.session.asnapshot(spec, conversation_id=conversation)


async def unload(r):
    if r.mode.sync:
        r.session.unload_documents()
    else:
        await r.session.aunload_documents()


async def on_line(r):
    if r.mode.sync:
        r.session.read_on_line(lambda: None)
    else:
        await r.session.aread_on_line(lambda: None)


async def close(r):
    if r.mode.sync:
        r.session.close(timeout=WAIT)
    else:
        await asyncio.wait_for(r.session.aclose(), WAIT)


async def wait_for(r, event):
    if r.mode.sync:
        assert event.wait(WAIT)
    else:
        assert await asyncio.to_thread(event.wait, WAIT)


def attached(r):
    return r.session._cache.retention.sizes()["attached"]


def cached(r, spec=COUNTER, conversation=PARENT):
    found = resolve_address(spec, None if spec.scope == "session" else conversation)
    return r.session._cache._documents.get(found[0])


def documents(publication):
    return [c for c in publication.changes if isinstance(c, DocumentCommitChange)]


# -- attachment ------------------------------------------------------------------


@BACKENDS
def test_returns_none_for_an_absent_address_and_attaches_nothing(make):
    r = make()

    async def body():
        recorder = Recorder()
        assert await observe(r, COUNTER, recorder) is None
        assert await snapshot(r) is None  # acquisition never creates
        await bump(r)
        assert recorder.calls == [] and attached(r) == 0

    run(r, body)


@BACKENDS
def test_starts_at_the_committed_value_and_advances_at_each_publication(make):
    r = make()

    async def body():
        await bump(r)
        order: list[str] = []
        r.session.observe_commits(CommitCallback(lambda _: order.append("host")))
        recorder = Recorder(order)
        observation = await observe(r, COUNTER, recorder)
        assert observation.value.thaw() == {"count": 1}
        assert observation.value is (await snapshot(r)).value
        await bump(r, 2)
        assert shown(recorder.calls) == [
            ("value", {"count": 3}, [["s", ["count"], 3]], False)
        ]
        assert recorder.calls[0].value is (await snapshot(r)).value
        # The Session's own observers run before host commit observers.
        assert order == ["observer", "host"]
        observation.detach()

    run(r, body)


@BACKENDS
def test_advances_when_memory_adopts_a_held_commit_and_never_again_at_its_store(
    make,
):
    r = make()

    async def body():
        await bump(r)
        stored: list[Any] = []
        r.session.observe_commits(CommitCallback(stored.append))
        recorder = Recorder()
        await observe(r, COUNTER, recorder)
        commits = len(r.store.commits)
        await bump(r, 4, persistence=HELD)
        assert len(r.store.commits) == commits and stored == []
        assert shown(recorder.calls) == [
            ("value", {"count": 5}, [["s", ["count"], 5]], False)
        ]
        # A storing commit stores the held operations with its own: the
        # observer gets its own, host observers what Storage got.
        await bump(r)
        assert shown(recorder.calls[1:]) == [
            ("value", {"count": 6}, [["s", ["count"], 6]], False)
        ]
        [publication] = stored
        [change] = documents(publication)
        assert change.ops.thaw() == [["s", ["count"], 5], ["s", ["count"], 6]]
        # Held again, then stored by unload: only host observers see the store.
        await bump(r, persistence=HELD)
        assert len(recorder.calls) == 3
        await unload(r)
        assert len(recorder.calls) == 3 and len(stored) == 2
        assert (await snapshot(r)).value.thaw() == {"count": 7}

    run(r, body)


@BACKENDS
def test_follows_its_address_through_retirement_and_recreation(make):
    r = make()

    async def body():
        await put(r, 2)
        recorder = Recorder()
        observation = await observe(r, COUNTER, recorder)
        await retire(r)
        # The address is absent now: a new attachment finds nothing.
        assert await observe(r, COUNTER, Recorder()) is None
        await put(r, 9)
        assert shown(recorder.calls) == [
            ("value", {"count": 2}, [], True),
            ("value", {"count": 9}, [["r", {"count": 9}]], False),
        ]
        assert recorder.calls[0].value is observation.value

        async def recreate(tx):
            await tx.retire_doc(COUNTER, conversation_id=PARENT)
            (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 4

        await commit(r, recreate)
        assert shown(recorder.calls[2:]) == [
            ("value", {"count": 9}, [], True),
            ("value", {"count": 4}, [["r", {"count": 4}]], False),
        ]

        async def change_and_retire(tx):
            (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 100
            await tx.retire_doc(COUNTER, conversation_id=PARENT)

        await commit(r, change_and_retire)
        assert shown(recorder.calls[4:]) == [("value", {"count": 4}, [], True)]
        # Another conversation, family key or kind is another address.
        await put(r, 1, OTHER)

        async def others(tx):
            (await tx.doc(FAMILY, conversation_id=PARENT, key="a", seed=1))["count"] = 1
            (await tx.doc(OTHER_KIND, conversation_id=PARENT))["count"] = 1

        await commit(r, others)
        assert len(recorder.calls) == 5
        family = Recorder()
        await observe(r, FAMILY, family, key="a")
        await bump(r, conversation=OTHER)
        await put(r, 3)
        assert family.calls == []
        assert shown(recorder.calls[5:]) == [
            ("value", {"count": 3}, [["r", {"count": 3}]], False)
        ]

    run(r, body)


@BACKENDS
def test_replaces_a_value_of_another_version_whole_and_skips_a_migration_base(make):
    r = make()

    async def body():
        await put(r, 1)
        old = Recorder()
        await observe(r, COUNTER, old)

        async def through_v2(tx):
            (await tx.doc(COUNTER_V2, conversation_id=PARENT))["count"] = 7

        await commit(r, through_v2)
        assert shown(old.calls) == [
            (
                "value",
                {"count": 7, "v2": True},
                [["r", {"count": 7, "v2": True}]],
                False,
            )
        ]
        # A v2 observer of a version 1 document: the base the next touch
        # writes migrates only, which changes nothing for it.
        await put(r, 5, OTHER)
        new = Recorder()
        observation = await observe(r, COUNTER_V2, new, conversation_id=OTHER)
        assert observation.value.thaw() == {"count": 5, "v2": True}
        writes = len(r.store.commits)

        async def touch(tx):
            await tx.doc(COUNTER_V2, conversation_id=OTHER)

        await commit(r, touch)
        [base] = [w.to_tree() for w in r.store.commits[writes]]
        assert base["content"]["kind"] == "base" and base["content"]["version"] == 2
        assert new.calls == []

        async def edit(tx):
            (await tx.doc(COUNTER_V2, conversation_id=OTHER))["count"] = 6

        await commit(r, edit)
        assert shown(new.calls) == [
            ("value", {"count": 6, "v2": True}, [["s", ["count"], 6]], False)
        ]

    run(r, body)


# -- detach -----------------------------------------------------------------------


@BACKENDS
def test_gets_nothing_after_detach_which_is_idempotent_and_unpins(make):
    r = make()

    async def body():
        await bump(r)
        recorder = Recorder()
        observation = await observe(r, COUNTER, recorder)
        assert attached(r) == 1
        observation.detach()
        observation.detach()
        assert attached(r) == 0
        await bump(r)
        await close(r)
        assert recorder.calls == []

    run(r, body)


async def _retiring(r):
    await put(r, 1)

    async def recreate(tx):
        await tx.retire_doc(COUNTER, conversation_id=PARENT)
        (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 2

    return lambda: commit(r, recreate)


@BACKENDS
def test_gets_nothing_more_of_the_commit_once_it_throws_on_the_retirement(make):
    r = make()

    async def body():
        recreate = await _retiring(r)
        bug = RuntimeError("observer bug")
        calls, ends = [], []

        class Throwing:
            def advance(self, call, context):
                calls.append(call)
                raise bug

            def end(self, end):
                ends.append(end)

        observation = await observe(r, COUNTER, Throwing())
        await recreate()
        assert shown(calls) == [("value", {"count": 1}, [], True)]
        assert calls[0].value is observation.value
        assert ends == [WatchEnd("listener_error", bug)]
        assert r.reports == [Report("listener_error", bug)]
        assert attached(r) == 0
        observation.detach()
        assert attached(r) == 0 and r.session.failure is None

    run(r, body)


@BACKENDS
def test_gets_nothing_more_of_the_commit_once_it_detaches_in_the_retirement_call(
    make,
):
    r = make()

    async def body():
        recreate = await _retiring(r)
        calls, ends = [], []
        observation = None

        class Detaching:
            def advance(self, call, context):
                calls.append(call)
                observation.detach()

            def end(self, end):
                ends.append(end)

        observation = await observe(r, COUNTER, Detaching())
        await recreate()
        assert shown(calls) == [("value", {"count": 1}, [], True)]
        assert attached(r) == 0
        await close(r)
        assert ends == []

    run(r, body)


@BACKENDS
def test_gets_nothing_of_the_commit_when_another_observer_detached_it_first(make):
    r = make()

    async def body():
        recreate = await _retiring(r)
        second = None

        class First:
            def advance(self, call, context):
                second.detach()

            def end(self, end):
                pass

        first = await observe(r, COUNTER, First())
        detached = Recorder()
        second = await observe(r, COUNTER, detached)
        await recreate()
        assert detached.calls == []
        # Only the first observer pins the new incarnation.
        assert attached(r) == 1
        first.detach()
        assert attached(r) == 0

    run(r, body)


@BACKENDS
def test_a_detach_on_another_thread_right_before_a_change_gives_no_call(
    make, monkeypatch
):
    """Review round 1: the detach lands after the dispatch's attached check."""
    r = make()

    async def body():
        await put(r, 1)
        recorder = Recorder()
        observation = await observe(r, COUNTER, recorder)
        step = observers_module._Followed.step

        def detached_first(followed, record_id, change):
            other = threading.Thread(target=observation.detach)
            other.start()
            other.join(WAIT)
            return step(followed, record_id, change)

        monkeypatch.setattr(observers_module._Followed, "step", detached_first)

        async def recreate(tx):
            await tx.retire_doc(COUNTER, conversation_id=PARENT)
            (await tx.doc(COUNTER, conversation_id=PARENT))["count"] = 2

        await commit(r, recreate)
        assert recorder.calls == [] and attached(r) == 0
        assert r.session.failure is None and r.reports == []
        assert (await snapshot(r)).value.thaw() == {"count": 2}

    run(r, body)


# -- ends and faults -----------------------------------------------------------------


@BACKENDS
def test_ends_once_at_close_failed_with_an_error_of_that_close(make):
    first, second = make(), make()

    async def body():
        errors = []
        for r in (first, second):
            await bump(r)
            recorder = Recorder()
            await observe(r, COUNTER, recorder)
            await close(r)
            [end] = recorder.calls
            assert end.kind == "failed" and type(end.error) is RuntimeError
            assert str(end.error) == "session closed"
            errors.append(end.error)
        assert errors[0] is not errors[1]

    run(first, body)


@BACKENDS
def test_ends_with_the_error_that_failed_the_session(make):
    r = make()

    async def body():
        await bump(r)
        recorder = Recorder()
        await observe(r, COUNTER, recorder)
        failure = RuntimeError("disk gone")
        r.store.fault("commit", failure)
        with pytest.raises(RuntimeError, match="disk gone"):
            await bump(r)
        assert recorder.calls == [WatchEnd("failed", failure)]
        with pytest.raises(SessionFailed):
            await observe(r, COUNTER, Recorder())

    run(r, body)


@BACKENDS
def test_reports_a_throwing_observer_and_the_commit_and_others_go_on(make):
    r = make()

    async def body():
        await bump(r)
        bug = RuntimeError("observer bug")
        ends = []

        class Throwing:
            def advance(self, call, context):
                raise bug

            def end(self, end):
                ends.append(end)

        await observe(r, COUNTER, Throwing())
        healthy = Recorder()
        await observe(r, COUNTER, healthy)
        await bump(r)
        await bump(r)
        assert r.reports == [Report("listener_error", bug)]
        assert ends == [WatchEnd("listener_error", bug)]
        assert len(healthy.calls) == 2
        assert (await snapshot(r)).value.thaw() == {"count": 3}
        await close(r)
        assert len(ends) == 1 and r.session.failure is None

    run(r, body)


@BACKENDS
def test_reports_an_observer_whose_awaitable_raises_and_an_end_that_raises(make):
    r = make()

    async def body():
        await bump(r)
        bug = RuntimeError("async observer bug")
        ended = threading.Event()
        calls, ends = [], []

        class Rejecting:
            async def advance(self, call, context):
                calls.append(call)
                raise bug

            def end(self, end):
                ends.append(end)
                ended.set()

        await observe(r, COUNTER, Rejecting())
        await bump(r)
        await wait_for(r, ended)
        await bump(r)
        assert len(calls) == 1
        assert r.reports == [Report("listener_error", bug)]
        assert ends == [WatchEnd("listener_error", bug)]

        broken = RuntimeError("end bug")

        class BrokenEnd(Recorder):
            def end(self, end):
                raise broken

        await observe(r, COUNTER, BrokenEnd())
        await close(r)
        assert r.reports[1:] == [Report("listener_error", broken)]
        assert len(ends) == 1

    run(r, body)


class Interrupt(BaseException):
    """A process-control exception that asyncio delivers like any other."""


@BACKENDS
def test_a_process_control_exception_fails_the_session(make):
    r = make()

    async def body():
        await bump(r)

        class Interrupting(Recorder):
            def advance(self, call, context):
                raise Interrupt

        await observe(r, COUNTER, Interrupting())
        with pytest.raises(Interrupt):
            await bump(r)
        assert type(r.session.failure) is Interrupt

    run(r, body)


# -- atomic attachment and refusals ---------------------------------------------------


def _queued(r, count=1):
    """Wait until ``count`` tickets wait for the line (no sleep orders it)."""
    deadline = time.monotonic() + WAIT
    while len(r.session._owner._queue) < count:
        assert time.monotonic() < deadline, "the attachment never queued"
        time.sleep(0.001)


@BACKENDS
def test_attaches_atomically_after_a_commit_holding_the_line(make):
    r = make()

    async def body():
        await bump(r)
        gate = r.store.hold("commit")

        def change(tx):
            tx.doc(COUNTER, conversation_id=PARENT)["count"] += 10

        committing = Worker("commit", lambda: r.session.commit(change))
        committing.thread.start()
        assert gate.entered.wait(WAIT)
        recorder = Recorder()
        if r.mode.sync:
            attaching = Worker(
                "attach",
                lambda: r.session.observe_doc(
                    COUNTER, recorder, conversation_id=PARENT
                ),
            )
            attaching.thread.start()
            _queued(r)
            gate.release.set()
            observation = attaching.value()
        else:
            pending = asyncio.ensure_future(observe(r, COUNTER, recorder))
            await asyncio.to_thread(_queued, r)
            gate.release.set()
            observation = await pending
        committing.value()
        assert observation.value.thaw() == {"count": 11}
        assert recorder.calls == []

    run(r, body)


@BACKENDS
def test_a_cancelled_attachment_attaches_nothing(make):
    r = make()

    async def body():
        await bump(r)
        latch = CancelLatch()
        latch.cancel()
        with pytest.raises(WaitCancelled):
            await observe(r, COUNTER, Recorder(), cancel=latch.view())
        assert attached(r) == 0
        # Cancelled while it waits for the line.
        gate = r.store.hold("commit")

        def change(tx):
            tx.doc(COUNTER, conversation_id=PARENT)["count"] += 1

        committing = Worker("commit", lambda: r.session.commit(change))
        committing.thread.start()
        assert gate.entered.wait(WAIT)
        waiting = CancelLatch()
        recorder = Recorder()
        if r.mode.sync:
            attaching = Worker(
                "attach",
                lambda: r.session.observe_doc(
                    COUNTER, recorder, conversation_id=PARENT, cancel=waiting.view()
                ),
            )
            attaching.thread.start()
            _queued(r)
            waiting.cancel()
            gate.release.set()
            with pytest.raises(WaitCancelled):
                attaching.value()
        else:
            pending = asyncio.ensure_future(observe(r, COUNTER, recorder))
            await asyncio.to_thread(_queued, r)
            pending.cancel()
            gate.release.set()
            with pytest.raises(asyncio.CancelledError):
                await pending
        committing.value()
        await bump(r)
        assert recorder.calls == [] and attached(r) == 0

    run(r, body)


@BACKENDS
def test_refuses_a_missing_scope_id_a_closed_session_and_a_bad_observer(make):
    r = make()

    async def body():
        with pytest.raises(TypeError):
            await observe(r, COUNTER, Recorder(), conversation_id=None)
        with pytest.raises(TypeError, match="advance and end"):
            await observe(r, SESSION_COUNTER, object())
        await close(r)
        with pytest.raises(SessionClosedError):
            await observe(r, SESSION_COUNTER, Recorder())

    run(r, body)


# -- task documents -------------------------------------------------------------------


@BACKENDS
def test_a_task_document_gets_its_retirement_then_ended_at_the_terminal_commit(make):
    r = make()

    async def body():
        async def start(tx):
            (await tx.doc(PROGRESS, task_id=20))["lines"].append("started")

        await commit(r, start)
        recorder = Recorder()
        observation = await observe(r, PROGRESS, recorder, task_id=20)
        assert attached(r) == 1

        async def finish(tx):
            tx.set_task(task(terminal=True))

        await commit(r, finish)
        assert shown(recorder.calls) == [
            ("value", {"lines": ["started"]}, [], True),
            ("end", "ended", None),
        ]
        assert recorder.calls[0].value is observation.value
        assert attached(r) == 0
        # The task is terminal: its address is absent for good.
        assert await observe(r, PROGRESS, Recorder(), task_id=20) is None
        observation.detach()
        await close(r)
        assert len(recorder.calls) == 2

    run(r, body)


# -- pins and retained references -----------------------------------------------------


@BACKENDS
def test_pins_only_the_incarnation_at_its_address(make):
    r = make(0)

    async def body():
        await put(r, 1)
        await on_line(r)
        assert cached(r) is None  # retention 0: nothing stays unobserved
        observation = await observe(r, COUNTER, Recorder())
        await bump(r)
        await on_line(r)
        assert cached(r) is not None and attached(r) == 1
        await retire(r)
        assert attached(r) == 0  # nothing pinned while the address is absent
        await put(r, 3)
        await on_line(r)
        assert attached(r) == 1 and cached(r).value.thaw() == {"count": 3}
        observation.detach()
        await on_line(r)
        assert attached(r) == 0 and cached(r) is None

    run(r, body)


@BACKENDS
def test_keeps_no_detached_observer_and_no_retired_value(make):
    r = make()

    async def body():
        await put(r, 1)

        async def attach():
            observer = Recorder()
            observation = await observe(r, COUNTER, observer)
            return observation, weakref.ref(observer)

        kept, kept_ref = await attach()
        detached, detached_ref = await attach()
        detached.detach()
        gc.collect()
        assert kept_ref() is not None  # control: an attached observer stays
        assert detached_ref() is None
        await retire(r)
        await unload(r)
        # Still attached, keeping no value of the retired document.
        [followed] = r.session._doc_observers._followed
        assert followed.value is None and followed.incarnation is None
        kept.detach()
        assert not r.session._doc_observers._followed

    run(r, body)


# -- reopen and process death ---------------------------------------------------------


def test_a_reopened_store_starts_its_observers_at_the_stored_value(mode, tmp_path):
    path = str(tmp_path / "store.sqlite")
    first = Session(open_sqlite_storage(path, mode="create"))
    cid = first.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

    def three(tx):
        tx.doc(COUNTER, conversation_id=cid)["count"] = 3

    first.commit(three)
    first.close(timeout=WAIT)
    r = SimpleNamespace(
        session=Session(open_sqlite_storage(path, mode="open")), mode=mode
    )

    async def body():
        recorder = Recorder()
        observation = await observe(r, COUNTER, recorder, conversation_id=cid)
        assert observation.value.thaw() == {"count": 3}
        await bump(r, conversation=cid)
        assert shown(recorder.calls) == [
            ("value", {"count": 4}, [["s", ["count"], 4]], False)
        ]
        await close(r)

    run(r, body)


CHILD = r"""
import threading, signal
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.session_core import DEFERRED, IMMEDIATE, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, cut = sys.argv[1], sys.argv[2]
TEXT = define_doc("test.observe.text", 1, "conversation", lambda: {"text": ""},
                  "latest", "initial", checkpoint_when=lambda *_: False)
timers = []
session = Session(open_sqlite_storage(path, mode="create"),
                  set_timer=lambda callback, delay: timers.append(callback) or (lambda: None),
                  document_retention_ms=float("inf"))
cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
say("ids", cid=cid)

def append(text, persistence):
    def change(tx):
        tx.doc(TEXT, conversation_id=cid)["text"] += text
    session.commit(change, persistence=persistence)

def die(_connection=None):
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

class Observer:
    def advance(self, call, context):
        say("advance", value=call.value.thaw())
    def end(self, end):
        say("end", kind=end.kind)

append("stored ", IMMEDIATE)
session.observe_doc(TEXT, Observer(), conversation_id=cid)
held, at = cut.split("-")
if held == "held":
    append("held ", DEFERRED)
    setattr(sqlite, "_" + at + "_commit", die)
    timers[0]()
else:
    setattr(sqlite, "_" + at + "_commit", die)
    append("more ", IMMEDIATE)
"""

TEXT = define_doc(
    "test.observe.text",
    1,
    "conversation",
    lambda: {"text": ""},
    "latest",
    "initial",
    checkpoint_when=never,
)


@pytest.mark.parametrize(
    ("cut", "seen", "stored"),
    [
        ("held-before", ["stored held "], "stored "),
        ("held-after", ["stored held "], "stored held "),
        ("immediate-before", [], "stored "),
        ("immediate-after", [], "stored more "),
    ],
)
def test_sigkill_around_a_store_leaves_the_reopened_observer_at_storage(
    tmp_path, cut, seen, stored
):
    path = tmp_path / "store.sqlite"
    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(path), cut],
        capture_output=True,
        timeout=60,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    events = [json.loads(line) for line in child.stdout.decode().splitlines()]
    cid = events[0]["cid"]
    # An observer sees a held commit at adoption and a stored one only at
    # its publication, after COMMIT: neither cut reached it.
    assert [e["value"]["text"] for e in events[1:]] == seen
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        recorder = Recorder()
        observation = session.observe_doc(TEXT, recorder, conversation_id=cid)
        assert observation.value.thaw() == {"text": stored}
        assert session.held_documents == 0
    finally:
        session.close(timeout=WAIT)
