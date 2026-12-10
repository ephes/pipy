"""DE28d: conversation watches (Pi 1.5 ``conversation.watch``) with the client transcript.

Ported from Pi durable 1.5.0 (f9a26365) the watch cases of
``harness-view.test.ts`` ("folds undelivered commits", "bounds an overflow
replacement by `max`", "lets a long-lived watch drop the entries", "ends
watches at close", cancelled acquisition) and the walkthrough of
``conversation-transcript.test.ts``, over Memory, SQLite and the SQLite store
reopened after every commit, sync and async; plus a reconnect over a reopened
SQLite file and SIGKILL cuts in a child process. A conversation watch is a
DE28b ``Watch`` over a DE28c view observer: one listener call at a time, the
commits made meanwhile folded, past 10,000 pending operations one root
replacement by the newest window.
"""

from __future__ import annotations

import asyncio
import dataclasses
import gc
import json
import signal
import subprocess
import sys
import threading
import time
import types
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlite_child_support import PRELUDE
from storage_contract_cases import backend as backend
from test_conversation_view import (
    BACKENDS,
    HELD,
    OTHER,
    ROOT,
    WAIT,
    Recorder,
    close,
    commit,
    committed,
    kinds,
    make,
    mounts,
    notes,
    observe,
    run,
    trees,
    write,
)
from test_document_observers import _queued
from test_session_documents import mode as mode
from test_session_tx_core import Worker

from pipy_harness.native.agent.json_values import OwnedJson
from pipy_harness.native.durable.conversation_transcript import (
    ConversationTranscript,
    TranscriptGap,
    entry_loader,
)
from pipy_harness.native.durable.conversation_views import (
    ConversationView,
    ConversationWindow,
    ViewValue,
)
from pipy_harness.native.durable.delta_ops import apply_operations
from pipy_harness.native.durable.document_observers import WatchEnd
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.pending_ops import MAX_PENDING_OPS
from pipy_harness.native.durable.reports import Report
from pipy_harness.native.durable.session import (
    CancelLatch,
    SessionClosedError,
    SessionFailed,
    WaitCancelled,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery

assert make is not None
STOPPED, ENDED, ABORTED = WatchEnd("stopped"), WatchEnd("ended"), WatchEnd("aborted")
# Inbox fields one overflow commit sets: one pending operation each.
FIELDS = 4000


class Listener:
    """A watch listener recording each call; the call numbered ``hold`` waits."""

    def __init__(self, hold: int | None = None, on_call=None):
        self.calls: list[ViewValue] = []
        self.hold = hold
        self.entered = threading.Event()
        self.release = threading.Event()
        self.on_call = on_call

    async def __call__(self, call, context):
        assert context is None and type(call) is ViewValue
        assert call.kind == "value" and call.retired is False
        self.calls.append(call)
        if self.on_call is not None:
            self.on_call(call)
        if len(self.calls) == self.hold:
            self.entered.set()
            await asyncio.to_thread(self.release.wait, WAIT)


async def acquire(r, conversation=ROOT, **kw):
    if r.mode.sync:
        return r.session.watch_conversation(conversation, **kw)
    return await r.session.awatch_conversation(conversation, **kw)


def _busy(watch):
    with watch._lock:
        return watch._end is None and (
            watch._scheduled or watch._running or (watch._started and watch._pending)
        )


async def flush(r, *watches):
    """Wait until each watch delivered what is pending."""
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


async def wait_event(r, event):
    if r.mode.sync:
        assert event.wait(WAIT)
    else:
        assert await asyncio.to_thread(event.wait, WAIT)


def replay(initial: ConversationView, calls) -> dict[str, Any]:
    """Replay every delivered batch from the acquisition value."""
    value = OwnedJson(initial.thaw())
    for call in calls:
        value = apply_operations(value, call.ops)
        assert value.thaw() == call.value.thaw()
    return cast(dict[str, Any], value.thaw())


def entry_ids(view) -> list[int]:
    return [item.entry.id for item in view.items if item.kind == "entry"]


def stored_ids(r, conversation=ROOT) -> list[int]:
    page = r.inner.scan_entries(
        EntryQuery({"conversationId": conversation, "order": "ascending"}), 10_000
    )
    return [entry.id for entry in page.items]


# -- folding and the window -----------------------------------------------------------


@BACKENDS
def test_folds_undelivered_commits_into_one_call_whose_ops_reach_the_newest_view(make):
    r = make()

    async def body():
        watch = await acquire(r)
        initial = watch.value
        assert type(initial) is ConversationView and initial.entries == ()
        await notes(r, 101)
        assert watch.value is initial
        listener = Listener()
        watch.start(listener)
        await flush(r, watch)
        [call] = listener.calls
        assert call.ops.thaw()[0][0] != "r"
        assert replay(initial, [call]) == call.value.thaw()
        # The default window took 100 appends, then dropped its oldest 51 at
        # the 101st, down to 50.
        assert call.value.thaw() == await committed(r, ROOT, 50)
        assert watch.value is call.value
        assert watch.stop() == STOPPED
        assert mounts(r) == {}

    run(r, body)


@BACKENDS
def test_serializes_calls_and_every_delivered_batch_replays(make):
    r = make()

    async def body():
        watch = await acquire(r, window=ConversationWindow(min=2, max=3))
        initial = watch.value
        listener = Listener(hold=1)
        watch.start(listener)
        await notes(r, 1)
        await wait_event(r, listener.entered)
        # The frame in flight never folds into the next call.
        await notes(r, 4)
        await write(r, INBOX, "items", ["x"])
        listener.release.set()
        await flush(r, watch)
        assert len(listener.calls) == 2
        last = replay(initial, listener.calls)
        # Five appends to a window of two to three: 1, 2, 3, then 2 and 3.
        assert len(last["entries"]) == 3
        assert last == await committed(r, ROOT, 3)
        assert last["docs"]["pi.inbox"] == {"items": ["x"]}
        watch.stop()

    run(r, body)


@BACKENDS
def test_bounds_an_overflow_replacement_by_max(make):
    r = make()

    async def body():
        watch = await acquire(r, window=ConversationWindow(min=5, max=6))
        # Past 10,000 pending operations the next call is one root
        # replacement. The appends fold first: an append per commit, and a
        # splice and a ``before`` every other commit (about 2 per commit),
        # never more than 3 per commit. The rest come from inbox commits, each
        # setting ``FIELDS`` objects (one operation per field, under the
        # draft's 4,096), and each with one more append. Few commits keep the
        # test independent of machine speed: 6,000 entry commits took 18 s of
        # ``run``'s 60 s on Memory (which rebuilt its indexes every commit
        # until DE-memidx) and ran out of it on a loaded machine.
        await notes(r, 101)
        await write(r, INBOX, "items", [])
        for index in range(-(-MAX_PENDING_OPS // FIELDS)):

            async def change(tx, index=index):
                inbox = await tx.doc(INBOX, conversation_id=ROOT)
                for field in range(FIELDS):
                    inbox[f"f{index}.{field}"] = {"n": field}
                await tx.append_entry(ROOT, {"kind": "note", "data": index})

            await commit(r, change)
        listener = Listener()
        watch.start(listener)
        await flush(r, watch)
        [call] = listener.calls
        assert call.ops.thaw() == [["r", call.value.thaw()]]
        assert len(call.value.entries) <= 6
        assert call.value.thaw() == await committed(r, ROOT, len(call.value.entries))
        watch.stop()

    run(r, body)


@BACKENDS
def test_lets_a_long_lived_watch_drop_the_entries_that_left_its_window(make):
    r = make()

    async def body():
        watch = await acquire(r, window=ConversationWindow(min=5, max=10))
        holder: list[Any] = []
        count = [0]

        def seen(call, context):
            # Keeps nothing of the call but the first entry it ever saw.
            count[0] = len(call.value.entries)
            if not holder and call.value.entries:
                holder.append(call.value.entries[0])

        watch.start(seen)
        await notes(r, 1)
        await flush(r, watch)
        assert holder
        await notes(r, 200)
        await flush(r, watch)
        assert count[0] <= 10
        gc.collect()
        # Only the test holds the first entry: not the watch, its pending
        # operations, the mount or the Session.
        first = holder[0]
        referrers = [
            ref
            for ref in gc.get_referrers(first)
            if type(ref) not in (types.FrameType, types.CoroutineType)
        ]
        assert referrers == [holder]
        watch.stop()

    run(r, body)


@BACKENDS
def test_shares_the_mount_with_observers_and_keeps_watches_independent(make):
    r = make()

    async def body():
        recorder = Recorder()
        observation = await observe(r, recorder)
        kept = await acquire(r)
        other = await acquire(r, window=ConversationWindow(min=1, max=1))
        assert kept.value.docs is observation.value.docs
        kept_calls, other_calls = Listener(), Listener()
        kept.start(kept_calls)
        other.start(other_calls)
        await notes(r, 1, kind="one")
        await flush(r, kept, other)
        assert other.stop() == STOPPED
        assert other.stop() == STOPPED  # idempotent
        await notes(r, 1, kind="two")
        await flush(r, kept)
        assert kinds(kept.value) == ["one", "two"]
        assert kinds(other.value) == ["one"]
        assert len(recorder.calls) == 2
        observation.detach()
        assert len(mounts(r)) == 1
        kept.stop()
        assert mounts(r) == {}

    run(r, body)


@BACKENDS
def test_sees_a_held_commit_when_memory_adopts_it(make):
    r = make()

    async def body():
        await write(r, INBOX, "items", [])
        watch = await acquire(r)
        listener = Listener()
        watch.start(listener)
        commits = len(r.store.commits)
        await write(r, INBOX, "items", ["held"], persistence=HELD)
        await flush(r, watch)
        assert len(r.store.commits) == commits
        assert listener.calls[0].ops.thaw() == [
            ["s", ["docs", "pi.inbox", "items"], ["held"]]
        ]
        assert watch.value.docs["pi.inbox"].thaw() == {"items": ["held"]}
        watch.stop()

    run(r, body)


@BACKENDS
def test_refuses_bad_window_bounds_and_a_missing_conversation(make):
    r = make()

    async def body():
        for bad in (
            ConversationWindow(min=0),
            ConversationWindow(min=2, max=1),
            ConversationWindow(min=True),
            ConversationWindow(from_=0),
        ):
            with pytest.raises(ValueError):
                await acquire(r, window=bad)
        with pytest.raises(TypeError):
            await acquire(r, window={"min": 1})
        with pytest.raises(TypeError):
            await acquire(r, "7")
        with pytest.raises(ValueError, match="does not exist"):
            await acquire(r, 99)
        assert mounts(r) == {}

    run(r, body)


# -- ends ------------------------------------------------------------------------------


@BACKENDS
def test_ends_ended_at_close_and_refuses_later_acquisition(make):
    r = make()

    async def body():
        idle = await acquire(r)
        started = await acquire(r)
        started.start(Listener())
        await close(r)
        assert await closed(r, idle) == ENDED
        assert await closed(r, started) == ENDED
        assert idle.value.entries == ()
        with pytest.raises(SessionClosedError):
            await acquire(r)

    run(r, body)


@BACKENDS
def test_close_ends_it_without_joining_a_running_call(make):
    r = make()

    async def body():
        watch = await acquire(r)
        listener = Listener(hold=1)
        watch.start(listener)
        await notes(r, 1)
        await wait_event(r, listener.entered)
        await notes(r, 1)
        await close(r)
        assert watch.end == ENDED
        listener.release.set()
        assert len(listener.calls) == 1

    run(r, body)


@BACKENDS
def test_fails_with_the_error_that_failed_the_session(make):
    r = make()

    async def body():
        watch = await acquire(r)
        failure = RuntimeError("disk gone")
        r.store.fault("commit", failure)
        with pytest.raises(RuntimeError, match="disk gone"):
            await notes(r, 1)
        assert await closed(r, watch) == WatchEnd("failed", failure)
        with pytest.raises(SessionFailed):
            await acquire(r)

    run(r, body)


@BACKENDS
def test_a_raising_listener_ends_only_its_own_watch(make):
    r = make()

    async def body():
        bug = RuntimeError("listener bug")

        def raising(call, context):
            raise bug

        failing = await acquire(r)
        failing.start(raising)
        healthy = await acquire(r)
        listener = Listener()
        healthy.start(listener)
        await notes(r, 2)
        assert await closed(r, failing) == WatchEnd("listener_error", bug)
        await flush(r, healthy)
        assert r.reports == [Report("listener_error", bug)]
        assert kinds(healthy.value) == ["note", "note"]
        assert r.session.failure is None
        healthy.stop()

    run(r, body)


@BACKENDS
def test_a_cancelled_acquisition_registers_nothing_and_a_later_cancel_aborts(make):
    r = make()

    async def body():
        latch = CancelLatch()
        latch.cancel()
        with pytest.raises(WaitCancelled):
            await acquire(r, cancel=latch.view())
        assert mounts(r) == {}
        # Cancelled while it waits for the line.
        gate = r.store.hold("commit")

        def change(tx):
            tx.append_entry(ROOT, {"kind": "queued"})

        committing = Worker("commit", lambda: r.session.commit(change))
        committing.thread.start()
        assert gate.entered.wait(WAIT)
        waiting = CancelLatch()
        if r.mode.sync:
            acquiring = Worker(
                "watch",
                lambda: r.session.watch_conversation(ROOT, cancel=waiting.view()),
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
        assert mounts(r) == {}
        # A later cancellation ends the watch ``aborted`` and drops the mount.
        later = CancelLatch()
        watch = await acquire(r, cancel=later.view())
        assert kinds(watch.value) == ["queued"]
        later.cancel()
        assert watch.end == ABORTED
        assert mounts(r) == {}

    run(r, body)


@BACKENDS
def test_a_stopped_watch_keeps_no_session_and_no_listener(make):
    r = make()

    async def body():
        watch = await acquire(r)
        watch.start(Listener())
        watch.stop()
        assert watch._detach is None and watch._listener is None
        assert watch._report is None
        await notes(r, 1)
        assert watch.value.entries == ()

    run(r, body)


# -- the client transcript over a Session ------------------------------------------------


async def loaded(r, make):
    """Await a transcript load; the sync mode has no loop, so it runs one."""
    if r.mode.sync:

        async def inner():
            return await make()

        return asyncio.run(inner())
    return await make()


async def complete(r, helper, view):
    """Fill every gap, then load every earlier page."""
    while (gap := next((i for i in view.items if i.kind == "gap"), None)) is not None:
        view = await loaded(r, lambda gap=gap: helper.fill_gap(gap))
    while view.items[0].kind == "earlier":
        view = await loaded(r, helper.load_earlier)
    return view


@BACKENDS
def test_follows_the_transcript_walkthrough(make):
    r = make()

    async def body():
        await notes(r, 120)
        helper = ConversationTranscript(entry_loader(r.session, ROOT))
        window = ConversationWindow(min=10, max=20)
        watch = await acquire(r, window=window)
        state = {"view": helper.merge(watch.value)}

        def merge(call):
            state["view"] = helper.merge(call.value)

        watch.start(Listener(on_call=merge))
        for _ in range(15):
            # A client that keeps up: it gets each commit before the next.
            await notes(r, 1)
            await flush(r, watch)
        view = state["view"]
        assert not any(item.kind == "gap" for item in view.items)
        assert len([i for i in view.items if i.kind == "entry"]) == 25
        # A drop: the client misses 40 entries, more than ``max``, and resumes
        # after the newest it has.
        watch.stop()
        await notes(r, 40)
        resume = helper.resume
        assert resume is not None and resume.from_ == helper.newest + 1
        resumed = await acquire(
            r, window=dataclasses.replace(window, from_=resume.from_)
        )
        view = helper.merge(resumed.value)
        assert len([i for i in view.items if i.kind == "gap"]) == 1
        view = await complete(r, helper, view)
        assert entry_ids(view) == stored_ids(r)
        # A short drop resumes without a gap.
        await notes(r, 3)
        again = await acquire(
            r, window=dataclasses.replace(window, from_=helper.resume.from_)
        )
        assert len(again.value.entries) == 3
        view = helper.merge(again.value)
        assert all(item.kind == "entry" for item in view.items)
        resumed.stop()
        again.stop()

    run(r, body)


@BACKENDS
def test_a_client_that_falls_behind_its_window_gets_a_gap_that_fill_gap_closes(make):
    r = make()

    async def body():
        helper = ConversationTranscript(entry_loader(r.session, ROOT), page_size=3)
        watch = await acquire(r, window=ConversationWindow(min=2, max=3))
        helper.merge(watch.value)
        listener = Listener(hold=1, on_call=lambda call: helper.merge(call.value))
        watch.start(listener)
        await notes(r, 1)
        await wait_event(r, listener.entered)
        # Ten commits fold while the listener is busy; the folded window
        # starts past the newest entry the client has.
        await notes(r, 10)
        listener.release.set()
        await flush(r, watch)
        assert len(listener.calls) == 2
        view = helper.merge(watch.value)
        [gap] = [item for item in view.items if item.kind == "gap"]
        assert gap.after == listener.calls[0].value.entries[-1].id
        view = await complete(r, helper, view)
        assert entry_ids(view) == stored_ids(r)
        watch.stop()

    run(r, body)


def test_reconnects_after_a_reopen_with_a_gap_that_fill_gap_closes(mode, tmp_path):
    path = str(tmp_path / "store.sqlite")
    first = Session(open_sqlite_storage(path, mode="create"))
    cid = first.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    window = ConversationWindow(min=5, max=10)

    async def body():
        r = SimpleNamespace(session=first, mode=mode)
        await notes(r, 12, conversation=cid)
        current = {"session": first}

        def load(query, limit, cancel):
            # The client reconnects its loader with its watch.
            return entry_loader(current["session"], cid)(query, limit, cancel)

        helper = ConversationTranscript(load, page_size=7)
        watch = await acquire(r, cid, window=window)
        helper.merge(watch.value)
        watch.start(Listener(on_call=lambda call: helper.merge(call.value)))
        await notes(r, 3, conversation=cid)
        await flush(r, watch)
        newest = helper.newest
        await close(r)
        assert watch.end == ENDED
        # The process goes away; another Session reopens the file and commits
        # more than the window holds before the client reconnects.
        second = Session(open_sqlite_storage(path, mode="open"))
        r = SimpleNamespace(session=second, mode=mode)
        await notes(r, 30, conversation=cid)
        current["session"] = second
        resume = helper.resume
        assert resume == ConversationWindow(from_=newest + 1)
        resumed = await acquire(
            r, cid, window=dataclasses.replace(window, from_=resume.from_)
        )
        view = helper.merge(resumed.value)
        [gap] = [item for item in view.items if item.kind == "gap"]
        assert type(gap) is TranscriptGap and gap.after == newest
        view = await complete(r, helper, view)
        page = await loaded(
            r, lambda: entry_loader(second, cid)({"order": "ascending"}, 1000, None)
        )
        assert entry_ids(view) == [entry.id for entry in page.items]
        assert len(entry_ids(view)) == 45
        resumed.stop()
        await close(r)

    mode.run(body)


CHILD = r"""
import threading, signal
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, at = sys.argv[1], sys.argv[2]
session = Session(open_sqlite_storage(path, mode="create"))
cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
for index in range(3):
    session.commit(lambda tx: tx.append_entry(cid, {"kind": "kept"}))
delivered = threading.Event()

def listener(call, context):
    say("call", ids=[entry.id for entry in call.value.entries])
    delivered.set()

watch = session.watch_conversation(cid)
say("watch", cid=cid, ids=[entry.id for entry in watch.value.entries],
    before=watch.value.before)
watch.start(listener)
session.commit(lambda tx: tx.append_entry(cid, {"kind": "seen"}))
assert delivered.wait(10)

def die(_connection=None):
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

setattr(sqlite, "_" + at + "_commit", die)
session.commit(lambda tx: tx.append_entry(cid, {"kind": "more"}))
"""


@pytest.mark.parametrize(("at", "more"), [("before", []), ("after", ["more"])])
def test_sigkill_around_a_store_resumes_the_transcript_at_storage(tmp_path, at, more):
    path = tmp_path / "store.sqlite"
    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(path), at],
        capture_output=True,
        timeout=60,
        env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    events = [json.loads(line) for line in child.stdout.decode().splitlines()]
    acquired, *calls = events
    cid = acquired["cid"]
    # The watch saw the stored "seen" commit at its publication and nothing of
    # the cut one, before or after COMMIT.
    assert [call["ids"] for call in calls] == [acquired["ids"] + [calls[0]["ids"][-1]]]
    seen = calls[-1]["ids"]
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        # The client's transcript, rebuilt from what its watch delivered.
        page = session.read_on_line(
            lambda: session._owner.storage.scan_entries(
                EntryQuery({"conversationId": cid, "order": "ascending"}), 100
            )
        )
        by_id = {entry.id: entry for entry in page.items}
        conversation = session.read_on_line(
            lambda: session._owner.storage.conversation(cid)
        )
        helper = ConversationTranscript(lambda *_: pytest.fail("no load needed"))
        helper.merge(
            ConversationView(conversation, tuple(by_id[i] for i in seen), None, {})
        )
        resume = helper.resume
        assert resume is not None
        watch = session.watch_conversation(cid, window=resume)
        view = helper.merge(watch.value)
        assert [item.entry.to_tree()["kind"] for item in view.items] == [
            "kept",
            "kept",
            "kept",
            "seen",
            *more,
        ]
        watch.stop()
    finally:
        session.close(timeout=WAIT)


assert trees is not None and OTHER is not None and commit is not None


@pytest.mark.parametrize("kind", ["conversation", "document"])
def test_a_close_beginning_while_the_watch_attaches_ends_it_ended(mode, kind):
    """Review round 1: close began between registration and the watch."""
    from test_conversation_view import _memory

    from pipy_harness.native.durable.conversation_watches import ConversationWatching
    from pipy_harness.native.durable.document_watches import DocumentWatching

    session = Session(_memory())
    r = SimpleNamespace(session=session, mode=mode)

    async def create(tx):
        await tx.doc(INBOX, conversation_id=ROOT)

    def close_now():
        # Another thread begins close while the attachment holds the line.
        closing = threading.Thread(target=session.request_close)
        closing.start()
        closing.join(WAIT)
        assert not closing.is_alive()

    owner: Any = ConversationWatching if kind == "conversation" else DocumentWatching
    name = "_attach_view" if kind == "conversation" else "_attach"
    original = getattr(owner, name)

    def attach(self, *args, **kw):
        observation = original(self, *args, **kw)
        close_now()
        return observation

    async def body():
        await commit(r, create)
        setattr(owner, name, attach)
        try:
            if kind == "conversation":
                watch = await acquire(r)
            elif r.mode.sync:
                watch = session.watch_doc(INBOX, conversation_id=ROOT)
            else:
                watch = await session.awatch_doc(INBOX, conversation_id=ROOT)
        finally:
            setattr(owner, name, original)
        assert watch.end == ENDED
        assert await closed(r, watch) == ENDED
        await close(r)

    run(r, body)
