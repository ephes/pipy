"""DE28c: conversation view mounts (Pi 1.5 ``observeConversation``).

Ported from Pi durable 1.5.0 (f9a26365) ``harness-view.test.ts`` and the view
half of ``harness-observers.test.ts`` over Memory, SQLite and the SQLite store
reopened after every commit, sync and async, plus a reopened SQLite file and
SIGKILL cuts in a child process. Pi's cases go through ``conversation.watch``;
the watch is DE28d, so they run here through the observer the watch is built
on: one call per touching commit, which is what an unbusy watch delivers.
The ``pi.live`` run cases of ``harness-view-run.test.ts`` wait for a native
``pi.live`` (bridge U33).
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
import weakref
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlite_child_support import PRELUDE
from storage_contract_cases import backend as backend
from test_document_observers import _queued
from test_session_documents import mode as mode
from test_session_documents import seed
from test_session_tx_core import Store, Worker

from pipy_harness.native.agent.json_values import OwnedJson
from pipy_harness.native.durable.agent import AGENT_DOC
from pipy_harness.native.durable.conversation_views import (
    ConversationView,
    ConversationWindow,
    ViewValue,
)
from pipy_harness.native.durable.delta_ops import apply_operations
from pipy_harness.native.durable.document_observers import WatchEnd
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.generation import PROVIDER_DOC, USAGE_DOC
from pipy_harness.native.durable.inbox import INBOX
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
from pipy_harness.native.durable.storage import EntryQuery

WAIT = 10
ROOT, OTHER = 7, 8
HELD = DeferredPersistence(math.inf)
TOKENS = (AGENT_DOC, INBOX, PROVIDER_DOC, USAGE_DOC)
MOUNTED = ["pi.agent", "pi.inbox", "pi.provider", "pi.usage"]
NOT_MOUNTED = define_doc(
    "test.view.other",
    1,
    "conversation",
    lambda: {"n": 0},
    "latest",
    "initial",
    checkpoint_when=lambda *_: False,
)

BACKENDS = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)


@pytest.fixture
def make(backend, mode):
    """Rigs over one backend: conversations 7 and 8."""
    made = []

    def build():
        inner = backend.new()
        seed(
            inner,
            {"type": "conversation", "value": {"id": ROOT}},
            {"type": "conversation", "value": {"id": OTHER}},
        )
        store = Store(inner)
        reports: list[Report] = []
        session = Session(store, on_report=reports.append)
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
    """A view observer recording each call and end."""

    def __init__(self):
        self.calls: list[Any] = []
        self.ended = threading.Event()

    def advance(self, call, context):
        assert context is None and type(call) is ViewValue
        assert call.kind == "value" and call.retired is False
        self.calls.append(call)

    def end(self, end):
        self.calls.append(end)
        self.ended.set()

    @property
    def values(self) -> list[ConversationView]:
        return [c.value for c in self.calls if type(c) is ViewValue]


def mounts(r):
    views = getattr(r.session, "_conversation_views", None)
    return {} if views is None else views._mounts


def run(r, body):
    return r.mode.run(body)


async def observe(r, observer, conversation=ROOT, **kw):
    if r.mode.sync:
        return r.session.observe_conversation(conversation, observer, **kw)
    return await r.session.aobserve_conversation(conversation, observer, **kw)


async def fresh(r, conversation=ROOT, **kw) -> ConversationView:
    observation = await observe(r, Recorder(), conversation, **kw)
    observation.detach()
    return observation.value


async def commit(r, cb, **kw):
    return await r.mode.commit(r, cb, **kw)


async def notes(r, count, conversation=ROOT, kind="note"):
    written = []
    for index in range(count):

        async def change(tx, index=index):
            return await tx.append_entry(conversation, {"kind": kind, "data": index})

        written.append(await commit(r, change))
    return written


async def write(r, token, field, value, conversation=ROOT, **kw):
    async def change(tx):
        (await tx.doc(token, conversation_id=conversation))[field] = value

    await commit(r, change, **kw)


async def close(r):
    if r.mode.sync:
        r.session.close(timeout=WAIT)
    else:
        await asyncio.wait_for(r.session.aclose(), WAIT)


async def snapshot(r, token, conversation=ROOT):
    if r.mode.sync:
        return r.session.snapshot(token, conversation_id=conversation)
    return await r.session.asnapshot(token, conversation_id=conversation)


def ids(entries):
    return [entry.id for entry in entries]


def kinds(view):
    return [entry.to_tree()["kind"] for entry in view.entries]


def trees(entries):
    return [entry.to_tree() for entry in entries]


async def committed(r, conversation, size) -> dict[str, Any]:
    """The view committed state defines, read without any mount."""
    docs = {}
    for token in TOKENS:
        found = await snapshot(r, token, conversation)
        if found is not None:
            docs[token.kind] = found.value.thaw()
    page = r.inner.scan_entries(EntryQuery({"conversationId": conversation}), size + 1)
    newest = list(page.items)
    before = newest.pop().id if len(newest) > size else None
    newest.reverse()
    tree: dict[str, Any] = {
        "conversation": r.inner.conversation(conversation).to_tree(),
        "entries": trees(newest),
    }
    if before is not None:
        tree["before"] = before
    tree["docs"] = docs
    return tree


def replay(initial: ConversationView, calls) -> dict[str, Any]:
    """Replay every call's operations from ``initial``, checking each revision."""
    value = OwnedJson(initial.thaw())
    for call in calls:
        value = apply_operations(value, call.ops)
        assert value.thaw() == call.value.thaw()
    return cast(dict[str, Any], value.thaw())


async def mounted_docs(r, conversation=ROOT):
    """Create every mounted document at its initial value."""

    async def change(tx):
        for token in TOKENS:
            await tx.doc(token, conversation_id=conversation)

    await commit(r, change)


# -- mount and publication ----------------------------------------------------------------


@BACKENDS
def test_hydrates_the_newest_entries_and_the_built_in_documents(make):
    r = make()

    async def body():
        empty = await fresh(r)
        assert empty.thaw() == {
            "conversation": {"id": ROOT},
            "entries": [],
            "docs": {},
        }
        written = await notes(r, 2)
        await mounted_docs(r)
        await write(r, NOT_MOUNTED, "n", 1)
        view = await fresh(r)
        assert view.conversation.to_tree() == {"id": ROOT}
        assert trees(view.entries) == trees(written)
        assert view.before is None and "before" not in view.thaw()
        assert list(view.docs) == MOUNTED
        assert view.docs["pi.inbox"].thaw() == {"items": []}
        assert view.docs["pi.provider"] is (await snapshot(r, PROVIDER_DOC)).value
        assert view.thaw() == await committed(r, ROOT, 2)

    run(r, body)


@BACKENDS
def test_one_call_per_touching_commit_whose_operations_rebuild_every_revision(make):
    r = make()

    async def body():
        await mounted_docs(r)
        recorder = Recorder()
        observation = await observe(r, recorder)
        stored: list[Any] = []
        r.session.observe_commits(CommitCallback(stored.append))
        await notes(r, 1, kind="pi.user")
        await write(r, AGENT_DOC, "thinkingLevel", "high")
        await write(r, PROVIDER_DOC, "sessionId", "s-1")
        await notes(r, 1, conversation=OTHER)
        await write(r, NOT_MOUNTED, "n", 2)
        await notes(r, 2)
        assert len(recorder.calls) == 5
        first = recorder.calls[0]
        assert first.ops.thaw() == [
            ["p", ["entries"], 0, 0, [recorder.values[0].entries[0].to_tree()]]
        ]
        # Document operations keep their exact shape under the mount path.
        assert recorder.calls[1].ops.thaw() == [
            ["s", ["docs", "pi.agent", "thinkingLevel"], "high"]
        ]
        last = replay(observation.value, recorder.calls)
        assert last == await committed(r, ROOT, 3)
        observation.detach()

    run(r, body)


@BACKENDS
def test_shares_unchanged_parts_and_skips_commits_that_touch_nothing_mounted(make):
    r = make()

    async def body():
        await mounted_docs(r)
        recorder = Recorder()
        observation = await observe(r, recorder)
        initial = observation.value
        await notes(r, 1, conversation=OTHER)
        await write(r, AGENT_DOC, "thinkingLevel", "high")
        await notes(r, 1)
        first, second = recorder.values
        assert recorder.calls[0].ops.thaw() == [
            ["s", ["docs", "pi.agent", "thinkingLevel"], "high"]
        ]
        assert first.entries is initial.entries
        assert first.docs["pi.inbox"] is initial.docs["pi.inbox"]
        assert first.conversation is initial.conversation
        assert second.docs is first.docs
        # Entries that stay keep their identity across revisions.
        assert second.entries[: len(first.entries)] == first.entries
        observation.detach()

    run(r, body)


@BACKENDS
def test_keeps_head_markers_in_place(make):
    r = make()

    async def body():
        a, b, c = await notes(r, 3)
        recorder = Recorder()
        observation = await observe(r, recorder)

        async def summarize(tx):
            return await tx.append_entry(ROOT, {"kind": "summary", "head": b.id})

        summary = await commit(r, summarize)
        await notes(r, 1, kind="d")
        assert [kinds(v) for v in recorder.values] == [
            ["note", "note", "note", "summary"],
            ["note", "note", "note", "summary", "d"],
        ]
        assert recorder.calls[0].ops.thaw() == [
            ["p", ["entries"], 3, 0, [summary.to_tree()]]
        ]
        # The summary's head tells a renderer where the entries it summarizes end.
        assert recorder.values[0].entries[3].to_tree()["head"] == b.id
        assert replay(observation.value, recorder.calls) == await committed(r, ROOT, 5)
        observation.detach()

    run(r, body)


@BACKENDS
def test_shows_a_forks_inherited_entries_and_follows_only_its_own_commits(make):
    r = make()

    async def body():
        a, b = await notes(r, 2)

        async def fork(tx):
            return await tx.fork_conversation(ROOT, a.id, {"kind": "ownerless"})

        child = (await commit(r, fork)).id
        recorder = Recorder()
        observation = await observe(r, recorder, child)
        assert ids(observation.value.entries) == [a.id]
        assert observation.value.conversation.to_tree()["parent"] == {
            "conversationId": ROOT,
            "at": a.id,
        }
        await notes(r, 1, kind="parent")

        async def summarize(tx):
            return await tx.append_entry(child, {"kind": "summary", "head": a.id})

        await commit(r, summarize)
        assert [kinds(v) for v in recorder.values] == [["note", "summary"]]
        assert replay(observation.value, recorder.calls) == await committed(r, child, 2)
        observation.detach()

    run(r, body)


@BACKENDS
def test_unmounts_a_retired_document_and_mounts_its_recreation_whole(make):
    r = make()

    async def body():
        await mounted_docs(r)
        recorder = Recorder()
        observation = await observe(r, recorder)

        async def retire(tx):
            await tx.retire_doc(PROVIDER_DOC, conversation_id=ROOT)

        await commit(r, retire)
        await write(r, PROVIDER_DOC, "sessionId", "again")

        async def both(tx):
            await tx.retire_doc(PROVIDER_DOC, conversation_id=ROOT)
            (await tx.doc(PROVIDER_DOC, conversation_id=ROOT))["sessionId"] = "third"

        await commit(r, both)
        assert [c.ops.thaw() for c in recorder.calls] == [
            [["d", ["docs", "pi.provider"]]],
            [["s", ["docs", "pi.provider"], {"sessionId": "again"}]],
            [
                ["d", ["docs", "pi.provider"]],
                ["s", ["docs", "pi.provider"], {"sessionId": "third"}],
            ],
        ]
        assert "pi.provider" not in recorder.values[0].docs
        # The documents keep Pi's order after a recreation.
        assert list(recorder.values[1].docs) == MOUNTED
        assert replay(observation.value, recorder.calls) == await committed(r, ROOT, 0)
        observation.detach()

    run(r, body)


@BACKENDS
def test_one_call_for_a_commit_that_appends_entries_and_edits_a_document(make):
    r = make()

    async def body():
        await mounted_docs(r)
        recorder = Recorder()
        observation = await observe(r, recorder)

        async def change(tx):
            await tx.append_entry(ROOT, {"kind": "a"})
            (await tx.doc(INBOX, conversation_id=ROOT))["items"].append("x")
            await tx.append_entry(ROOT, {"kind": "b"})

        await commit(r, change)
        await write(r, NOT_MOUNTED, "n", 1)  # not mounted: nothing
        assert len(recorder.calls) == 1
        assert kinds(recorder.values[0]) == ["a", "b"]
        assert replay(observation.value, recorder.calls) == await committed(r, ROOT, 2)
        observation.detach()

    run(r, body)


@BACKENDS
def test_advances_the_mount_when_memory_adopts_a_held_commit(make):
    r = make()

    async def body():
        await mounted_docs(r)
        recorder = Recorder()
        observation = await observe(r, recorder)
        stored: list[Any] = []
        r.session.observe_commits(CommitCallback(stored.append))
        commits = len(r.store.commits)
        await write(r, INBOX, "items", ["held"], persistence=HELD)
        assert len(r.store.commits) == commits and stored == []
        assert recorder.calls[0].ops.thaw() == [
            ["s", ["docs", "pi.inbox", "items"], ["held"]]
        ]
        # A storing commit stores the held change with its own: the view gets
        # its own operations only, and nothing at a later store.
        await notes(r, 1)
        assert len(recorder.calls) == 2
        assert recorder.calls[1].ops.thaw()[0][0] == "p"
        await write(r, INBOX, "items", ["held", "more"], persistence=HELD)
        if r.mode.sync:
            r.session.unload_documents()
        else:
            await r.session.aunload_documents()
        assert len(recorder.calls) == 3
        assert replay(observation.value, recorder.calls) == await committed(r, ROOT, 1)
        observation.detach()

    run(r, body)


@BACKENDS
def test_keeps_observers_independent_and_remounts_after_the_last_detaches(make):
    r = make()

    async def body():
        kept_recorder, recorder = Recorder(), Recorder()
        kept = await observe(r, kept_recorder)
        other = await observe(r, recorder)
        assert other.value.docs is kept.value.docs
        await notes(r, 1, kind="one")
        other.detach()
        other.detach()  # idempotent
        await notes(r, 1, kind="two")
        assert len(recorder.calls) == 1
        last = kept_recorder.values[-1]
        assert kinds(last) == ["one", "two"]
        kept.detach()
        assert mounts(r) == {}
        rebuilt = await fresh(r)
        assert rebuilt.thaw() == last.thaw()
        assert rebuilt.docs is not last.docs or not last.docs
        assert rebuilt.entries[0] is not last.entries[0]

    run(r, body)


@BACKENDS
def test_gives_each_observer_its_own_window_over_one_mount(make):
    r = make()

    async def body():
        written = await notes(r, 6)
        narrow, wide = Recorder(), Recorder()
        small = await observe(r, narrow, window=ConversationWindow(min=2, max=3))
        large = await observe(r, wide, window=ConversationWindow(min=5))
        assert ids(small.value.entries) == ids(written[4:])
        assert ids(large.value.entries) == ids(written[1:])
        [following] = await notes(r, 1)
        assert ids(narrow.values[0].entries) == ids([*written[4:], following])
        assert ids(wide.values[0].entries) == ids([*written[1:], following])
        assert narrow.values[0].docs is wide.values[0].docs
        small.detach()
        large.detach()

    run(r, body)


# -- window bounds -----------------------------------------------------------------------


@BACKENDS
def test_starts_with_the_newest_min_entries_and_the_entry_before_them(make):
    r = make()

    async def body():
        written = await notes(r, 10)
        view = await fresh(r, window=ConversationWindow(min=4))
        assert ids(view.entries) == ids(written[6:])
        assert view.before == written[5].id
        whole = await fresh(r)
        assert ids(whole.entries) == ids(written)
        assert whole.before is None and "before" not in whole.thaw()

    run(r, body)


@BACKENDS
def test_takes_appends_up_to_max_then_drops_its_oldest_down_to_min(make):
    r = make()

    async def body():
        written = await notes(r, 4)
        recorder = Recorder()
        observation = await observe(
            r, recorder, window=ConversationWindow(min=3, max=5)
        )
        initial = observation.value
        assert ids(initial.entries) == ids(written[1:])
        e5, e6, e7 = await notes(r, 3)
        assert [len(v.entries) for v in recorder.values] == [4, 5, 3]
        assert recorder.calls[0].ops.thaw() == [
            ["p", ["entries"], 3, 0, [e5.to_tree()]]
        ]
        assert recorder.calls[2].ops.thaw() == [
            ["p", ["entries"], 5, 0, [e7.to_tree()]],
            ["p", ["entries"], 0, 3, []],
            ["s", ["before"], written[3].id],
        ]
        assert ids(recorder.values[2].entries) == ids([e5, e6, e7])
        assert recorder.values[2].before == written[3].id
        assert replay(initial, recorder.calls) == await committed(r, ROOT, 3)
        # Entries that stay keep their identity: a splice moves them.
        assert recorder.values[2].entries[0] is recorder.values[1].entries[3]
        observation.detach()

    run(r, body)


@BACKENDS
def test_keeps_the_newest_min_of_a_commit_that_appends_more_than_max(make):
    r = make()

    async def body():
        await notes(r, 2)
        recorder = Recorder()
        observation = await observe(
            r, recorder, window=ConversationWindow(min=2, max=3)
        )

        async def burst(tx):
            return [await tx.append_entry(ROOT, {"kind": "burst"}) for _ in range(5)]

        written = await commit(r, burst)
        assert len(recorder.calls) == 1
        assert ids(recorder.values[0].entries) == ids(written[3:])
        assert recorder.values[0].before == written[2].id
        assert replay(observation.value, recorder.calls) == await committed(r, ROOT, 2)
        observation.detach()

    run(r, body)


@BACKENDS
def test_starts_at_from_when_the_entries_since_fit_in_max(make):
    r = make()

    async def body():
        written = await notes(r, 30)

        def window(start, **kw):
            return ConversationWindow(from_=start, **({"min": 5, "max": 10} | kw))

        within = await fresh(r, window=window(written[20].id))
        assert ids(within.entries) == ids(written[20:])
        assert within.before == written[19].id
        short = await fresh(r, window=window(written[28].id))
        assert ids(short.entries) == ids(written[28:])
        assert short.before == written[27].id
        resumed = await fresh(r, window=window(written[29].id + 1))
        assert resumed.entries == () and resumed.before == written[29].id
        # Eleven since ``from``: more than ``max``, so the newest ``min``.
        beyond = await fresh(r, window=window(written[19].id))
        assert ids(beyond.entries) == ids(written[25:])
        assert beyond.before == written[24].id
        whole = await fresh(r, window=ConversationWindow(from_=written[0].id, min=40))
        assert ids(whole.entries) == ids(written) and whole.before is None
        first = await fresh(r, window=ConversationWindow(from_=1, min=40))
        assert ids(first.entries) == ids(written) and first.before is None

    run(r, body)


@BACKENDS
def test_a_from_past_the_newest_entry_starts_empty_and_takes_every_append(make):
    r = make()

    async def body():
        written = await notes(r, 3)
        recorder = Recorder()
        observation = await observe(
            r, recorder, window=ConversationWindow(from_=written[2].id + 1000)
        )
        assert observation.value.entries == ()
        assert observation.value.before == written[2].id
        [following] = await notes(r, 1)
        assert following.id < written[2].id + 1000
        assert ids(recorder.values[-1].entries) == [following.id]
        assert recorder.values[-1].before == written[2].id
        assert replay(observation.value, recorder.calls) == recorder.values[-1].thaw()
        observation.detach()

    run(r, body)


@BACKENDS
def test_rejects_window_bounds_that_are_not_integers_or_put_max_below_min(make):
    r = make()

    async def body():
        for window in (
            ConversationWindow(min=0),
            ConversationWindow(min=1.5),  # type: ignore[arg-type]
            ConversationWindow(min=True),
            ConversationWindow(min=10, max=9),
            ConversationWindow(max=0),
            ConversationWindow(from_=math.nan),  # type: ignore[arg-type]
            ConversationWindow(from_=0),
        ):
            with pytest.raises(ValueError):
                await observe(r, Recorder(), window=window)
        await fresh(r, window=ConversationWindow(min=3, max=3))
        assert mounts(r) == {}

    run(r, body)


# -- ends, faults and attachment ---------------------------------------------------------


@BACKENDS
def test_ends_at_close_failed_and_refuses_later_attachment(make):
    r = make()

    async def body():
        recorder = Recorder()
        await observe(r, recorder)
        await close(r)
        [end] = recorder.calls
        assert end.kind == "failed" and type(end.error) is RuntimeError
        assert str(end.error) == "session closed"
        with pytest.raises(SessionClosedError):
            await observe(r, Recorder())

    run(r, body)


@BACKENDS
def test_ends_with_the_error_that_failed_the_session(make):
    r = make()

    class Refusing(Recorder):
        """A failure asks no observer how it ends."""

        @property
        def ends_ended_at_close(self):
            raise RuntimeError("asked")

    async def body():
        refusing, recorder = Refusing(), Recorder()
        await observe(r, refusing)
        await observe(r, recorder)
        failure = RuntimeError("disk gone")
        r.store.fault("commit", failure)
        with pytest.raises(RuntimeError, match="disk gone"):
            await notes(r, 1)
        assert refusing.calls == recorder.calls == [WatchEnd("failed", failure)]
        with pytest.raises(SessionFailed):
            await observe(r, Recorder())

    run(r, body)


@BACKENDS
def test_reports_a_throwing_observer_detaches_it_and_keeps_the_view_going(make):
    r = make()

    async def body():
        bug = RuntimeError("observer bug")
        ends = []

        class Throwing:
            def advance(self, call, context):
                raise bug

            def end(self, end):
                ends.append(end)

        await observe(r, Throwing())
        healthy = Recorder()
        await observe(r, healthy)
        await notes(r, 2)
        assert r.reports == [Report("listener_error", bug)]
        assert ends == [WatchEnd("listener_error", bug)]
        assert len(healthy.calls) == 2
        await close(r)
        assert len(ends) == 1 and r.session.failure is None

    run(r, body)


@BACKENDS
def test_reports_an_observer_whose_awaitable_raises(make):
    r = make()

    async def body():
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

        await observe(r, Rejecting())
        await notes(r, 1)
        if r.mode.sync:
            assert ended.wait(WAIT)
        else:
            assert await asyncio.to_thread(ended.wait, WAIT)
        await notes(r, 1)
        assert len(calls) == 1
        assert r.reports == [Report("listener_error", bug)]
        assert ends == [WatchEnd("listener_error", bug)]

    run(r, body)


class Interrupt(BaseException):
    """A process-control exception."""


@BACKENDS
def test_a_process_control_exception_fails_the_session(make):
    r = make()

    async def body():
        class Interrupting(Recorder):
            def advance(self, call, context):
                raise Interrupt

        await observe(r, Interrupting())
        with pytest.raises(Interrupt):
            await notes(r, 1)
        assert type(r.session.failure) is Interrupt

    run(r, body)


@BACKENDS
def test_gets_nothing_of_the_commit_once_another_observers_call_detached_it(make):
    r = make()

    async def body():
        later = Recorder()
        holder: list[Any] = []

        class Detaching(Recorder):
            def advance(self, call, context):
                super().advance(call, context)
                holder[0].detach()

        first = Detaching()
        await observe(r, first)
        holder.append(await observe(r, later))
        await notes(r, 1)
        assert len(first.calls) == 1 and later.calls == []

    run(r, body)


@BACKENDS
def test_attaches_atomically_after_a_commit_holding_the_line(make):
    r = make()

    async def body():
        gate = r.store.hold("commit")

        def change(tx):
            tx.append_entry(ROOT, {"kind": "queued"})

        committing = Worker("commit", lambda: r.session.commit(change))
        committing.thread.start()
        assert gate.entered.wait(WAIT)
        recorder = Recorder()
        if r.mode.sync:
            attaching = Worker(
                "attach", lambda: r.session.observe_conversation(ROOT, recorder)
            )
            attaching.thread.start()
            _queued(r)
            gate.release.set()
            observation = attaching.value()
        else:
            pending = asyncio.ensure_future(observe(r, recorder))
            await asyncio.to_thread(_queued, r)
            gate.release.set()
            observation = await pending
        committing.value()
        assert kinds(observation.value) == ["queued"]
        assert recorder.calls == []

    run(r, body)


@BACKENDS
def test_a_cancelled_attachment_attaches_nothing(make):
    r = make()

    async def body():
        latch = CancelLatch()
        latch.cancel()
        with pytest.raises(WaitCancelled):
            await observe(r, Recorder(), cancel=latch.view())
        gate = r.store.hold("commit")

        def change(tx):
            tx.append_entry(ROOT, {"kind": "queued"})

        committing = Worker("commit", lambda: r.session.commit(change))
        committing.thread.start()
        assert gate.entered.wait(WAIT)
        waiting = CancelLatch()
        recorder = Recorder()
        if r.mode.sync:
            attaching = Worker(
                "attach",
                lambda: r.session.observe_conversation(
                    ROOT, recorder, cancel=waiting.view()
                ),
            )
            attaching.thread.start()
            _queued(r)
            waiting.cancel()
            gate.release.set()
            with pytest.raises(WaitCancelled):
                attaching.value()
        else:
            pending = asyncio.ensure_future(observe(r, recorder))
            await asyncio.to_thread(_queued, r)
            pending.cancel()
            gate.release.set()
            with pytest.raises(asyncio.CancelledError):
                await pending
        committing.value()
        await notes(r, 1)
        assert recorder.calls == []
        assert mounts(r) == {}

    run(r, body)


@BACKENDS
def test_refuses_a_bad_id_a_missing_conversation_a_bad_observer_and_a_closed_session(
    make,
):
    r = make()

    async def body():
        with pytest.raises(TypeError):
            await observe(r, Recorder(), "7")
        with pytest.raises(TypeError, match="advance and end"):
            await observe(r, object())
        with pytest.raises(TypeError):
            await observe(r, Recorder(), window={"min": 1})
        with pytest.raises(ValueError, match="does not exist"):
            await observe(r, Recorder(), 99)
        assert getattr(r.session, "_conversation_views", None) is None or (
            mounts(r) == {}
        )
        await close(r)
        with pytest.raises(SessionClosedError):
            await observe(r, Recorder())

    run(r, body)


@BACKENDS
def test_keeps_no_detached_observer_alive(make):
    r = make()

    async def body():
        async def attach():
            observer = Recorder()
            observation = await observe(r, observer)
            return observation, weakref.ref(observer)

        kept, kept_ref = await attach()
        detached, detached_ref = await attach()
        detached.detach()
        gc.collect()
        assert kept_ref() is not None  # control: an attached observer stays
        assert detached_ref() is None
        kept.detach()
        gc.collect()
        assert kept_ref() is None
        assert mounts(r) == {}

    run(r, body)


def test_a_detach_on_another_thread_between_dispatch_and_call_gives_no_call(
    mode, monkeypatch
):
    r = SimpleNamespace(session=Session(Store(_memory())), mode=mode)
    r.store = r.session._owner.storage

    async def body():
        recorder = Recorder()
        observation = await observe(r, recorder)
        views = r.session._conversation_views
        original = type(views)._step

        def step(self, *args):
            detaching = threading.Thread(target=observation.detach)
            detaching.start()
            detaching.join(WAIT)
            return original(self, *args)

        monkeypatch.setattr(type(views), "_step", step)
        await notes(r, 1)
        assert recorder.calls == [] and views._mounts == {}
        await close(r)

    run(r, body)


def _memory():
    from pipy_harness.native.durable.memory import MemoryStorage

    inner = MemoryStorage()
    seed(inner, {"type": "conversation", "value": {"id": ROOT}})
    return inner


# -- reopen and process death -------------------------------------------------------------


def test_a_reopened_store_starts_its_views_at_the_stored_value(mode, tmp_path):
    path = str(tmp_path / "store.sqlite")
    first = Session(open_sqlite_storage(path, mode="create"))
    cid = first.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    first.commit(lambda tx: tx.append_entry(cid, {"kind": "kept"}))

    def provider(tx):
        tx.doc(PROVIDER_DOC, conversation_id=cid)["sessionId"] = "stored"

    first.commit(provider)
    first.close(timeout=WAIT)
    r = SimpleNamespace(
        session=Session(open_sqlite_storage(path, mode="open")), mode=mode
    )

    async def body():
        recorder = Recorder()
        observation = await observe(r, recorder, cid)
        assert kinds(observation.value) == ["kept"]
        assert observation.value.docs["pi.provider"].thaw() == {"sessionId": "stored"}
        await notes(r, 1, conversation=cid)
        assert kinds(recorder.values[0]) == ["kept", "note"]
        await close(r)

    run(r, body)


CHILD = r"""
import threading, signal
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.session_core import DEFERRED, IMMEDIATE, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, cut = sys.argv[1], sys.argv[2]
timers = []
session = Session(open_sqlite_storage(path, mode="create"),
                  set_timer=lambda callback, delay: timers.append(callback) or (lambda: None),
                  document_retention_ms=float("inf"))
cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
say("ids", cid=cid)

def item(text, persistence):
    def change(tx):
        tx.doc(INBOX, conversation_id=cid)["items"].append(text)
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

item("stored", IMMEDIATE)
session.observe_conversation(cid, Observer())
held, at = cut.split("-")
if held == "held":
    item("held", DEFERRED)
    setattr(sqlite, "_" + at + "_commit", die)
    timers[0]()
else:
    setattr(sqlite, "_" + at + "_commit", die)
    session.commit(lambda tx: tx.append_entry(cid, {"kind": "more"}))
"""


@pytest.mark.parametrize(
    ("cut", "seen", "items", "entries"),
    [
        ("held-before", [["stored", "held"]], ["stored"], []),
        ("held-after", [["stored", "held"]], ["stored", "held"], []),
        ("immediate-before", [], ["stored"], []),
        ("immediate-after", [], ["stored"], ["more"]),
    ],
)
def test_sigkill_around_a_store_leaves_the_reopened_view_at_storage(
    tmp_path, cut, seen, items, entries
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
    # The view sees a held commit when memory adopts it and a stored one only
    # at its publication, after COMMIT: neither cut reached that.
    assert [e["value"]["docs"]["pi.inbox"]["items"] for e in events[1:]] == seen
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        observation = session.observe_conversation(cid, Recorder())
        assert observation.value.docs["pi.inbox"].thaw() == {"items": items}
        assert kinds(observation.value) == entries
        assert session.held_documents == 0
    finally:
        session.close(timeout=WAIT)
