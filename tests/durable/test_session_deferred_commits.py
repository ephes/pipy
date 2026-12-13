"""DE26: Pi 1.5 deferred commits on the actual native Session (bridge U20).

What a deferred commit holds in memory, what stores it (the next writing
commit that reads or writes the document, the deadline, unload, close), what
Storage and host commit observers then see, and what a crash loses. Ported
from Pi 1.5.0 ``test/session-deferred-commits.test.ts`` (f9a26365) onto
Memory and SQLite; document observers seeing held commits are DE28a
(``test_document_observers.py``), and native has no migrations (DE27).
"""

from __future__ import annotations

import asyncio
import json
import math
import signal
import subprocess
import sys
from typing import Any

import pytest
from sqlite_child_support import PRELUDE

from pipy_harness.native.durable import tx as tx_module
from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.delta_ops import apply_operations
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import DocumentId
from pipy_harness.native.durable.reports import Report, safe_now
from pipy_harness.native.durable.session import FailedSessionEnd
from pipy_harness.native.durable.session_core import (
    DEFERRED,
    IMMEDIATE,
    CommitCallback,
    DeferredPersistence,
    Session,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tx import MAX_PENDING_OPS, DocumentChanged


def _checkpoint(value, _ops, _info):
    tree = value.thaw()
    if tree.get("explode"):
        raise RuntimeError("checkpoint failed")
    return tree.get("base") is True


TEXT = define_doc(
    "test.deferred.text",
    1,
    "conversation",
    lambda: {"text": ""},
    "latest",
    "initial",
    checkpoint_when=_checkpoint,
)
TEXT_V2 = define_doc(
    "test.deferred.text",
    2,
    "conversation",
    lambda: {"text": ""},
    "latest",
    "initial",
    checkpoint_when=lambda *_: False,
)
REWINDABLE = define_doc(
    "test.deferred.rewindable",
    1,
    "conversation",
    lambda: {"text": ""},
    "rewindable",
    "asOf",
    checkpoint_when=lambda *_: False,
)
CURRENT_FORK = define_doc(
    "test.deferred.current-fork",
    1,
    "conversation",
    lambda: {"text": ""},
    "latest",
    "current",
    checkpoint_when=lambda *_: False,
)
SESSION_TEXT = define_doc(
    "test.deferred.session",
    1,
    "session",
    lambda: {"text": ""},
    checkpoint_when=lambda *_: False,
)
TASK_TEXT = define_doc(
    "test.deferred.task",
    1,
    "task",
    lambda: {"text": ""},
    checkpoint_when=lambda *_: False,
)
TASK_PROGRESS = define_doc(
    "test.deferred.task-progress",
    1,
    "task",
    lambda: {"text": ""},
    checkpoint_when=lambda *_: False,
    deferrable=True,
)


def within(ms):
    return DeferredPersistence(ms)


class Recorder:
    """A delegating Storage that records batches and can refuse the next commit."""

    def __init__(self, inner, *, keep_open):
        self.inner = inner
        self.keep_open = keep_open
        self.commits: list[tuple[Any, ...]] = []
        self.fail_next: BaseException | None = None

    def commit(self, batches, on_stored):
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        result = self.inner.commit(batches, on_stored)
        self.commits.extend(batches)
        return result

    def close(self):
        if not self.keep_open:
            self.inner.close()

    def __getattr__(self, name):
        return getattr(self.inner, name)


class Armed:
    def __init__(self, callback, delay):
        self.callback, self.delay = callback, delay
        self.disarmed = self.fired = False

    def disarm(self):
        self.disarmed = True


class Rig:
    def __init__(self, kind, tmp_path, persist_within_ms=None):
        self.kind, self.path = kind, tmp_path / "store.sqlite"
        self.clock = 1000.0
        self.timers: list[Armed] = []
        inner = (
            MemoryStorage()
            if kind == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.storage = Recorder(inner, keep_open=kind == "memory")
        self.session = Session(
            self.storage,
            now=lambda: self.clock,
            set_timer=self.set_timer,
            persist_within_ms=persist_within_ms,
            document_retention_ms=math.inf,  # these timers are the held changes'
        )
        self.stored: list[Any] = []
        self.session.observe_commits(CommitCallback(self.stored.append))
        self.cid = self.conversation()
        self.session.commit(lambda tx: tx.doc(TEXT, conversation_id=self.cid))
        self.record_id = self.snapshot().record.id

    def set_timer(self, callback, delay):
        timer = Armed(callback, delay)
        self.timers.append(timer)
        return timer.disarm

    def armed(self):
        return [t.delay for t in self.timers if not t.disarmed and not t.fired]

    def fire(self):
        for timer in list(self.timers):
            if not timer.disarmed and not timer.fired:
                timer.fired = True
                timer.callback()

    def conversation(self):
        return self.session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id

    def append(self, text, persistence=DEFERRED, cid=None):
        cid = self.cid if cid is None else cid

        def change(tx):
            doc = tx.doc(TEXT, conversation_id=cid)
            doc["text"] += text

        self.session.commit(change, persistence=persistence)

    def snapshot(self, token=TEXT, cid=None):
        return self.session.snapshot(
            token, conversation_id=self.cid if cid is None else cid
        )

    def mark(self):
        start = len(self.storage.commits)
        return lambda: self.storage.commits[start:]

    def stored_value(self, record_id=None):
        found = self.storage.inner.document(
            DocumentId(self.record_id if record_id is None else record_id)
        )
        return None if found is None else found.to_tree()["value"]

    def reopened(self):
        """Storage after this Session closed or failed: a reopen of the file."""
        if self.kind == "memory":
            return self.storage.inner
        return open_sqlite_storage(str(self.path), mode="open")

    def close(self):
        try:
            self.session.close(timeout=10)
        except Exception:  # noqa: BLE001 - a test already closed or failed it
            pass


@pytest.fixture(params=["memory", "sqlite"])
def kind(request):
    return request.param


@pytest.fixture
def rig(kind, tmp_path):
    made = Rig(kind, tmp_path)
    yield made
    made.close()


def changes_of(batches):
    return [
        w.to_tree()
        for batch in batches
        for w in batch
        if w.to_tree()["type"] == "document.change"
    ]


def kinds_of(batch):
    return [w.to_tree()["type"] for w in batch]


# -- holding ---------------------------------------------------------------------


def test_holds_a_progress_only_commit_in_memory_unstored(rig):
    admitted, published = len(rig.storage.commits), len(rig.stored)
    rig.append("a")
    rig.append("b")
    assert len(rig.storage.commits) == admitted
    assert len(rig.stored) == published
    assert rig.snapshot().value.thaw() == {"text": "ab"}
    assert rig.stored_value() == {"text": ""}
    assert rig.session.held_documents == 1


def test_stores_a_deferred_commit_at_once_when_it_writes_anything_else(rig):
    cid = rig.cid
    task_id = rig.session.commit(
        lambda tx: tx.create_task(
            _probe_task(), None, ownership={"kind": "conversation"}, conversation_id=cid
        )
    )

    def stores(change):
        admitted = len(rig.storage.commits)
        rig.session.commit(change, persistence=DEFERRED)
        return len(rig.storage.commits) > admitted

    def entry_and_text(tx):
        tx.doc(TEXT, conversation_id=cid)["text"] += "x"
        tx.append_entry(cid, {"kind": "test.note"})

    def set_text(token, text, **ids):
        def change(tx):
            tx.doc(token, **ids)["text"] = text

        return change

    assert stores(entry_and_text)
    # Creation, then other document semantics.
    assert stores(lambda tx: tx.doc(REWINDABLE, conversation_id=cid))
    assert stores(set_text(REWINDABLE, "r", conversation_id=cid))
    assert stores(lambda tx: tx.doc(CURRENT_FORK, conversation_id=cid))
    assert stores(set_text(CURRENT_FORK, "c", conversation_id=cid))
    assert stores(lambda tx: tx.doc(SESSION_TEXT))
    assert stores(set_text(SESSION_TEXT, "s"))
    # A task document without the native opt-in.
    assert stores(lambda tx: tx.doc(TASK_TEXT, task_id=task_id))
    assert stores(set_text(TASK_TEXT, "t", task_id=task_id))

    # A held document next to an immediate one: the whole commit is stored.
    def mixed(tx):
        tx.doc(TEXT, conversation_id=cid)["text"] += "y"
        tx.doc(SESSION_TEXT)["text"] += "s"

    assert stores(mixed)
    assert stores(lambda tx: tx.retire_doc(CURRENT_FORK, conversation_id=cid))
    assert rig.session.held_documents == 0
    # The controls: the same change alone is held, as is an opted-in task one.
    assert not stores(set_text(TEXT, "z", conversation_id=cid))
    assert stores(lambda tx: tx.doc(TASK_PROGRESS, task_id=task_id))
    assert not stores(set_text(TASK_PROGRESS, "p", task_id=task_id))
    assert rig.session.held_documents == 2


def test_only_task_documents_opt_in():
    for scope, options in (
        ("conversation", {"history": "latest", "fork": "initial"}),
        ("session", {}),
    ):
        with pytest.raises(TypeError, match="Only task documents"):
            define_doc(
                "probe",
                1,
                scope,
                dict,
                **options,
                checkpoint_when=lambda *_: False,
                deferrable=True,
            )
    with pytest.raises(TypeError, match="exact bool"):
        define_doc("probe", 1, "task", dict, checkpoint_when=bool, deferrable=1)


def test_rejects_a_window_that_is_not_milliseconds_0_or_more(rig):
    for bad in (-1, math.nan, "1", True):
        with pytest.raises(TypeError):
            rig.append("a", within(bad))
    with pytest.raises(TypeError):
        rig.append("a", {"kind": "deferred"})
    rig.append("a", IMMEDIATE)
    assert rig.stored_value() == {"text": "a"}


# -- storing held changes ----------------------------------------------------------


def test_stores_them_first_folded_with_its_own_in_a_writing_commit(rig):
    rig.append("a")
    rig.append("b")
    batches = rig.mark()
    rig.append("c", IMMEDIATE)
    assert len(batches()) == 1
    # Python spelling: held operations are concatenated, not merged by Chord.
    assert [c["content"] for c in changes_of(batches())] == [
        {
            "version": 1,
            "kind": "delta",
            "ops": [["a", ["text"], "a"], ["a", ["text"], "b"], ["a", ["text"], "c"]],
        }
    ]
    assert rig.stored_value() == {"text": "abc"}
    assert rig.session.held_documents == 0
    stored = rig.snapshot()
    assert stored.deltas_since_base == 1  # a creation base, then one store


def test_stores_them_in_a_commit_that_only_reads_the_document(rig):
    rig.append("held")
    batches = rig.mark()

    def derive(tx):
        text = tx.doc(TEXT, conversation_id=rig.cid)["text"]
        tx.append_entry(rig.cid, {"kind": "test.derived", "data": text})

    rig.session.commit(derive)
    [batch] = batches()
    assert sorted(kinds_of(batch)) == ["document.change", "entry"]
    assert rig.stored_value() == {"text": "held"}
    assert rig.session.held_documents == 0


def test_leaves_them_held_through_unrelated_and_write_free_commits(rig):
    rig.append("held")
    batches = rig.mark()
    rig.session.commit(lambda tx: tx.append_entry(rig.cid, {"kind": "test.other"}))
    rig.session.commit(lambda tx: tx.doc(TEXT, conversation_id=rig.cid))
    assert changes_of(batches()) == []
    assert rig.session.held_documents == 1


def test_keeps_them_when_a_reading_commit_fails_before_storage(rig):
    rig.append("held")

    def fails(tx):
        tx.doc(TEXT, conversation_id=rig.cid)["text"] += "!"
        tx.append_entry(rig.cid, {"kind": "test.note"})
        raise RuntimeError("callback failed")

    with pytest.raises(RuntimeError, match="callback failed"):
        rig.session.commit(fails)

    def explode(tx):
        tx.doc(TEXT, conversation_id=rig.cid)["explode"] = True

    with pytest.raises(RuntimeError, match="checkpoint failed"):
        rig.session.commit(explode)
    assert rig.session.held_documents == 1
    rig.fire()
    assert rig.stored_value() == {"text": "held"}


def test_keeps_them_when_storage_refuses_a_closed_session_before_the_backend(rig):
    rig.append("held")
    batches = rig.mark()
    from pipy_harness.native.durable.session import SessionClosedError

    rig.storage.fail_next = SessionClosedError()
    with pytest.raises(SessionClosedError):
        rig.append("!", IMMEDIATE)
    assert batches() == []
    assert rig.session.failure is None
    assert rig.session.held_documents == 1
    rig.append("?", IMMEDIATE)
    assert rig.stored_value() == {"text": "held?"}


def test_deadline_stores_every_held_document_in_one_transaction(rig):
    other = rig.conversation()
    rig.session.commit(lambda tx: tx.doc(TEXT, conversation_id=other))
    rig.append("one")
    rig.append("two", cid=other)
    assert rig.armed() == [1000]
    published, batches = len(rig.stored), rig.mark()
    rig.fire()
    assert len(batches()) == 1
    assert len(changes_of(batches())) == 2
    assert len(rig.stored) == published + 1
    assert rig.session.held_documents == 0
    assert rig.armed() == []
    other_id = rig.snapshot(cid=other).record.id
    assert rig.stored_value(other_id) == {"text": "two"}
    # The store counts as one delta of each document.
    assert rig.snapshot().deltas_since_base == 1


def test_arms_the_earliest_deadline_each_with_its_window_or_the_default(kind, tmp_path):
    rig = Rig(kind, tmp_path, persist_within_ms=2000)
    try:
        rig.append("a")
        assert rig.armed() == [2000]
        rig.clock += 500
        rig.append("b", within(100))
        assert rig.armed() == [100]
        rig.append("c", within(60_000))
        assert rig.armed() == [100]
    finally:
        rig.close()


def test_no_timer_for_an_infinite_window_and_a_store_moves_the_timer_on(rig):
    rig.append("a", within(math.inf))
    assert rig.armed() == []
    assert rig.session.held_documents == 1
    rig.append("b")
    assert rig.armed() == [1000]
    rig.append("c", IMMEDIATE)
    assert rig.armed() == []
    assert rig.session.held_documents == 0


def test_a_late_fire_of_a_moved_timer_is_harmless(rig):
    rig.append("a")
    [first] = [t for t in rig.timers if not t.disarmed]
    rig.append("b", IMMEDIATE)
    assert first.disarmed
    batches = rig.mark()
    first.callback()  # a queued delivery of the disarmed timer
    assert batches() == []
    assert rig.stored_value() == {"text": "ab"}


def test_stores_them_at_close(rig):
    rig.append("held")
    rig.session.close(timeout=10)
    reopened = rig.reopened()
    try:
        tree = reopened.document(DocumentId(rig.record_id)).to_tree()
        assert tree["value"] == {"text": "held"}
    finally:
        if rig.kind != "memory":
            reopened.close()


def test_a_failing_store_at_close_fails_the_session(rig):
    rig.append("lost")
    failure = RuntimeError("disk gone")
    rig.storage.fail_next = failure
    rig.session.close(timeout=10)
    end = rig.session.end
    assert type(end) is FailedSessionEnd and end.error is failure
    reopened = rig.reopened()
    try:
        tree = reopened.document(DocumentId(rig.record_id)).to_tree()
        assert tree["value"] == {"text": ""}
    finally:
        if rig.kind != "memory":
            reopened.close()


def test_stores_nothing_once_the_session_failed(rig):
    rig.append("lost")
    batches = rig.mark()
    rig.session.fail(RuntimeError("crash"))
    rig.fire()
    rig.close()
    assert batches() == []
    reopened = rig.reopened()
    try:
        tree = reopened.document(DocumentId(rig.record_id)).to_tree()
        assert tree["value"] == {"text": ""}
    finally:
        if rig.kind != "memory":
            reopened.close()


def test_stores_them_before_unload_drops_the_cache(rig):
    rig.append("held")
    rig.session.unload_documents()
    assert rig.stored_value() == {"text": "held"}
    assert rig.session.held_documents == 0
    assert rig.snapshot().value.thaw() == {"text": "held"}


def test_async_unload_and_commit_hold_and_store_the_same(rig):
    async def run():
        async def change(tx):
            (await tx.doc(TEXT, conversation_id=rig.cid))["text"] += "async"

        await rig.session.acommit(change, persistence=DEFERRED)
        assert rig.session.held_documents == 1
        assert rig.stored_value() == {"text": ""}
        await rig.session.aunload_documents()

    asyncio.run(run())
    assert rig.stored_value() == {"text": "async"}


def test_a_token_of_another_version_refuses_and_keeps_them(rig):
    rig.append("held")
    with pytest.raises(RuntimeError, match="requires migration"):
        rig.snapshot(TEXT_V2)

    def other(tx):
        tx.doc(TEXT_V2, conversation_id=rig.cid)

    with pytest.raises(RuntimeError, match="requires migration"):
        rig.session.commit(other)
    assert rig.session.held_documents == 1
    assert rig.snapshot().value.thaw() == {"text": "held"}
    rig.fire()
    assert rig.stored_value() == {"text": "held"}


def test_stores_them_before_the_documents_retirement_in_the_retiring_commit(rig):
    rig.append("held")
    batches = rig.mark()
    rig.session.commit(lambda tx: tx.retire_doc(TEXT, conversation_id=rig.cid))
    [batch] = batches()
    assert kinds_of(batch) == ["document.change", "document.retire"]
    assert changes_of(batches())[0]["content"] == {
        "version": 1,
        "kind": "delta",
        "ops": [["a", ["text"], "held"]],
    }
    assert rig.session.held_documents == 0
    assert rig.snapshot() is None


def test_a_terminal_task_stores_held_task_progress_before_retiring_it(rig):
    cid = rig.cid
    task_id = rig.session.commit(
        lambda tx: tx.create_task(
            _probe_task(), None, ownership={"kind": "conversation"}, conversation_id=cid
        )
    )
    rig.session.commit(lambda tx: tx.doc(TASK_PROGRESS, task_id=task_id))

    def progress(tx):
        tx.doc(TASK_PROGRESS, task_id=task_id)["text"] += "partial"

    rig.session.commit(progress, persistence=DEFERRED)
    assert rig.session.held_documents == 1
    batches = rig.mark()

    def end(tx):
        record = tx.task(task_id).to_tree()
        state = {
            "status": "terminal",
            "outcome": {"status": "completed", "result": None},
        }
        tx.set_task({**record, "state": state})

    rig.session.commit(end)
    [batch] = batches()
    assert kinds_of(batch)[-2:] == ["document.change", "document.retire"]
    assert rig.session.held_documents == 0


# -- bases and overflow ---------------------------------------------------------------


def test_stores_a_base_when_a_held_commit_selected_one(rig):
    batches = rig.mark()

    def based(tx):
        doc = tx.doc(TEXT, conversation_id=rig.cid)
        doc["text"] = "x"
        doc["base"] = True

    rig.session.commit(based, persistence=DEFERRED)
    rig.append("y")
    rig.fire()
    assert [c["content"] for c in changes_of(batches())] == [
        {"version": 1, "kind": "base", "value": {"text": "xy", "base": True}}
    ]
    assert rig.snapshot().deltas_since_base == 0


def _overflow(rig, monkeypatch):
    # Chord's bound is 10,000 operations; a small one keeps the test fast.
    assert MAX_PENDING_OPS == 10_000
    monkeypatch.setattr(tx_module, "MAX_PENDING_OPS", 12)

    def keys(tx):
        tx.doc(TEXT, conversation_id=rig.cid)["keys"] = {}

    rig.session.commit(keys)
    for start in range(0, 13, 5):

        def many(tx, start=start):
            target = tx.doc(TEXT, conversation_id=rig.cid)["keys"]
            for index in range(start, start + 5):
                target[f"k{index}"] = index

        rig.session.commit(many, persistence=DEFERRED)


def test_stores_the_whole_value_once_more_than_max_pending_ops_are_held(
    rig, monkeypatch
):
    _overflow(rig, monkeypatch)
    batches = rig.mark()
    rig.fire()
    value = rig.snapshot().value.thaw()
    assert [c["content"] for c in changes_of(batches())] == [
        {"version": 1, "kind": "base", "value": value}
    ]
    [change] = rig.stored[-1].changes
    assert change.ops.thaw() == [["r", value]]


def test_stores_a_base_of_the_commits_own_value_for_an_overflowed_hold(
    rig, monkeypatch
):
    _overflow(rig, monkeypatch)
    rig.append("a")
    batches = rig.mark()
    rig.append("b", IMMEDIATE)
    value = rig.snapshot().value.thaw()
    assert value["text"] == "ab"
    assert [c["content"] for c in changes_of(batches())] == [
        {"version": 1, "kind": "base", "value": value}
    ]


# -- publications ---------------------------------------------------------------------


def test_host_observers_get_exactly_what_was_stored(rig):
    start, published = len(rig.storage.commits), len(rig.stored)
    rig.append("a")
    rig.append("b")
    rig.append("c", IMMEDIATE)
    rig.append("d")
    rig.fire()
    rig.append("e")

    def note(tx):
        tx.doc(TEXT, conversation_id=rig.cid)
        tx.append_entry(rig.cid, {"kind": "test.note"})

    rig.session.commit(note)
    rig.append("f")
    rig.session.close(timeout=10)
    batches = rig.storage.commits[start:]
    publications = rig.stored[published:]
    assert len(publications) == len(batches)
    from_storage = from_publications = OwnedJson({"text": ""})
    for batch, publication in zip(batches, publications, strict=True):
        [write] = [
            w.to_tree()
            for w in batch
            if w.to_tree()["type"] == "document.change"
            and w.to_tree()["id"] == rig.record_id
        ]
        [change] = [
            c
            for c in publication.changes
            if type(c) is DocumentChanged and c.record.id == rig.record_id
        ]
        content = write["content"]
        from_storage = (
            OwnedJson(content["value"])
            if content["kind"] == "base"
            else apply_operations(from_storage, OwnedJson(content["ops"]))
        )
        from_publications = apply_operations(from_publications, change.ops)
        assert from_publications == from_storage
        assert change.value == from_storage
    assert from_storage.thaw() == {"text": "abcdef"}
    assert [
        sorted(
            "document" if type(c) is DocumentChanged else c.to_tree()["type"]
            for c in p.changes
        )
        for p in publications
    ] == [["document"], ["document"], ["document", "entry"], ["document"]]


def test_internal_followers_see_only_their_own_operations(rig):
    followed = []
    rig.session._follow_commits(followed.append)
    rig.append("held")

    def note(tx):
        tx.doc(TEXT, conversation_id=rig.cid)
        tx.append_entry(rig.cid, {"kind": "test.note"})

    rig.session.commit(note)
    rig.append("x", IMMEDIATE)
    # The reading commit's store was not this follower's change; memory had it.
    assert [
        [c.ops.thaw() for c in p.changes if type(c) is DocumentChanged]
        for p in followed
    ] == [[], [[["a", ["text"], "x"]]]]


# -- crash ------------------------------------------------------------------------------


def test_a_failed_session_leaves_storage_at_the_last_stored_state(rig):
    rig.append("a")
    rig.fire()
    rig.append("b")
    rig.append("c")
    rig.session.fail(RuntimeError("crash"))
    rig.close()
    reopened = rig.reopened()
    try:
        session = Session(reopened if rig.kind != "memory" else MemoryWrapper(reopened))
        try:
            value = session.snapshot(TEXT, conversation_id=rig.cid)
            assert value.value.thaw() == {"text": "a"}
            assert session.held_documents == 0
        finally:
            session.close(timeout=10)
    finally:
        if rig.kind != "memory":
            reopened.close()


class MemoryWrapper(Recorder):
    def __init__(self, inner):
        super().__init__(inner, keep_open=True)


def _probe_task():
    from task_support import task_definition

    return task_definition("probe.task", 1, None)


CHILD = r"""
import threading, signal
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.session_core import DEFERRED, IMMEDIATE, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, cut = sys.argv[1], sys.argv[2]
TEXT = define_doc("test.deferred.text", 1, "conversation", lambda: {"text": ""},
                  "latest", "initial", checkpoint_when=lambda *_: False)
timers = []
session = Session(open_sqlite_storage(path, mode="create"),
                  set_timer=lambda callback, delay: timers.append(callback) or (lambda: None),
                  document_retention_ms=float("inf"))
cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
say("ids", cid=cid)

def append(text, persistence=DEFERRED):
    def change(tx):
        tx.doc(TEXT, conversation_id=cid)["text"] += text
    session.commit(change, persistence=persistence)

def die(_connection=None):
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

append("stored ", IMMEDIATE)
append("held ")
if cut == "held":
    die()
setattr(sqlite, "_" + cut + "_commit", die)
timers[0]()
"""


@pytest.mark.parametrize("cut", ["held", "before", "after"])
def test_sigkill_loses_only_the_unstored_window(tmp_path, cut):
    path = tmp_path / "store.sqlite"
    cid = kill_window(path, cut)
    recover_window_kill(path, cid, cut)


def kill_window(path, cut):
    """Run ``CHILD`` to its SIGKILL; return the conversation ID."""
    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(path), cut],
        capture_output=True,
        timeout=60,
        env={"HOME": str(path.parent), "PATH": "/usr/bin:/bin"},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    [line] = child.stdout.decode().splitlines()
    return json.loads(line)["cid"]


def recover_window_kill(path, cid, cut):
    """A reopen holds exactly the stored window (DE45e2 also in a fresh process)."""
    storage = open_sqlite_storage(str(path), mode="open")
    session = Session(storage)
    try:
        value = session.snapshot(TEXT, conversation_id=cid).value.thaw()
        expected = "stored held " if cut == "after" else "stored "
        assert value == {"text": expected}
        assert session.held_documents == 0
        return {"text": value["text"]}
    finally:
        session.close(timeout=10)


def test_held_store_on_a_real_timer_thread(kind, tmp_path):
    """Without a host timer the Session arms its own, off any event loop."""
    inner = (
        MemoryStorage()
        if kind == "memory"
        else open_sqlite_storage(str(tmp_path / "s.sqlite"), mode="create")
    )
    storage = Recorder(inner, keep_open=kind == "memory")
    session = Session(storage, persist_within_ms=0)
    stored = []
    session.observe_commits(CommitCallback(stored.append))
    try:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        session.commit(lambda tx: tx.doc(TEXT, conversation_id=cid))
        before = len(stored)

        async def run():
            async def change(tx):
                (await tx.doc(TEXT, conversation_id=cid))["text"] += "timer"

            await session.acommit(change, persistence=DEFERRED)

        asyncio.run(run())
        import time

        deadline = time.monotonic() + 10
        while len(stored) == before and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(stored) == before + 1
        assert session.held_documents == 0
        record_id = session.snapshot(TEXT, conversation_id=cid).record.id
        found = inner.document(DocumentId(record_id)).to_tree()
        assert found["value"] == {"text": "timer"}
    finally:
        session.close(timeout=10)


# -- review round 1 -------------------------------------------------------------------


def test_a_failing_clock_fails_only_the_deferred_commit(rig):
    rig.append("stored", IMMEDIATE)

    def broken():
        raise RuntimeError("clock")

    rig.session._now = broken
    with pytest.raises(RuntimeError, match="clock"):
        rig.append("lost")
    rig.session._now = lambda: rig.clock
    assert rig.session.failure is None
    assert rig.session.held_documents == 0
    assert rig.snapshot().value.thaw() == {"text": "stored"}
    rig.append("!", IMMEDIATE)
    assert rig.stored_value() == {"text": "stored!"}


def test_an_inline_host_timer_delivery_waits_for_the_line(kind, tmp_path):
    rig = Rig(kind, tmp_path, persist_within_ms=0)
    try:

        def inline(callback, delay):
            callback()  # delivered at once, inside the arming commit
            return lambda: None

        rig.session._set_timer = inline
        rig.append("held")
        assert rig.session.failure is None
        import time

        deadline = time.monotonic() + 10
        while rig.session.held_documents and time.monotonic() < deadline:
            time.sleep(0.01)
        assert rig.session.held_documents == 0
        assert rig.stored_value() == {"text": "held"}
    finally:
        rig.close()


def test_async_unload_and_aclose_store_held_changes_off_the_loop(kind, tmp_path):
    import threading

    rig = Rig(kind, tmp_path)
    threads = []
    original = rig.storage.commit

    def commit(batches, on_stored):
        threads.append(threading.get_ident())
        return original(batches, on_stored)

    rig.storage.commit = commit

    async def run():
        loop_thread = threading.get_ident()

        async def change(tx):
            (await tx.doc(TEXT, conversation_id=rig.cid))["text"] += "a"

        await rig.session.acommit(change, persistence=DEFERRED)
        await rig.session.aunload_documents()
        await rig.session.acommit(change, persistence=DEFERRED)
        await rig.session.aclose()
        return loop_thread

    loop_thread = asyncio.run(run())
    assert len(threads) == 2 and loop_thread not in threads
    reopened = rig.reopened()
    try:
        tree = reopened.document(DocumentId(rig.record_id)).to_tree()
        assert tree["value"] == {"text": "aa"}
    finally:
        if rig.kind != "memory":
            reopened.close()


def test_a_superseded_timer_stores_no_later_hold(rig):
    rig.append("a")
    [first] = [t for t in rig.timers if not t.disarmed]
    rig.append("b", IMMEDIATE)
    rig.append("c", within(math.inf))
    batches = rig.mark()
    first.callback()
    assert batches() == []
    assert rig.session.held_documents == 1


def test_a_deadline_batch_refused_before_the_backend_fails_the_session(rig):
    from pipy_harness.native.durable.session import SessionClosedError

    rig.append("held")
    rig.storage.fail_next = SessionClosedError()
    rig.fire()
    assert type(rig.session.failure) is SessionClosedError


def test_a_raising_host_disarm_still_ends_close_and_observers(rig):
    ended = []

    class Observer:
        def advance(self, publication, context):
            pass

        def end(self, end):
            ended.append(end)

    rig.session.observe_commits(Observer())

    def raising(callback, delay):
        def disarm():
            raise RuntimeError("disarm")

        return disarm

    rig.session._set_timer = raising
    rig.append("held")
    rig.session.close(timeout=10)
    assert rig.session.end is not None and rig.session.end.kind == "closed"
    assert [end.kind for end in ended] == ["failed"]  # ended by close cleanup
    reopened = rig.reopened()
    try:
        tree = reopened.document(DocumentId(rig.record_id)).to_tree()
        assert tree["value"] == {"text": "held"}
    finally:
        if rig.kind != "memory":
            reopened.close()


# -- review round 2 -------------------------------------------------------------------


def test_a_cancelled_async_unload_keeps_the_line_through_its_store(kind, tmp_path):
    import threading

    rig = Rig(kind, tmp_path)
    entered, release = threading.Event(), threading.Event()
    original = rig.storage.commit

    def gated(batches, on_stored):
        if not entered.is_set():
            entered.set()
            assert release.wait(10)
        return original(batches, on_stored)

    rig.append("a")

    async def run():
        rig.storage.commit = gated
        unload = asyncio.ensure_future(rig.session.aunload_documents())
        while not entered.is_set():
            await asyncio.sleep(0.01)
        unload.cancel()

        async def change(tx):
            (await tx.doc(TEXT, conversation_id=rig.cid))["text"] += "b"

        append = asyncio.ensure_future(rig.session.acommit(change))
        await asyncio.sleep(0.05)
        assert not append.done()  # the line is still the unload's
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await unload
        await append

    try:
        asyncio.run(run())
        assert rig.stored_value() == {"text": "ab"}
        assert rig.session.failure is None
    finally:
        release.set()
        rig.close()


def test_a_clock_failing_after_adoption_arms_the_timer_at_once(rig):
    calls = []

    def clock():
        calls.append(None)
        if len(calls) > 1:
            raise RuntimeError("second read")
        return rig.clock

    # DE39b: the Session wraps the host clock with ``safe_now``; a raising
    # clock is reported once (``host_error``, ``now``) and wall time serves,
    # which is past the fake clock's due time, so the timer arms at once.
    seen: list[Report] = []
    rig.session._now = safe_now(clock, seen.append)
    rig.append("held")
    assert rig.session.failure is None
    assert rig.armed() == [0]
    assert [(r.kind, r.callback, str(r.error)) for r in seen] == [
        ("host_error", "now", "second read")
    ]
    rig.session._now = lambda: rig.clock
    rig.fire()
    assert rig.stored_value() == {"text": "held"}


class Interrupt(BaseException):
    pass


def test_an_interrupting_clock_after_adoption_keeps_a_timer_and_fails(rig):
    calls = []

    def clock():
        calls.append(None)
        if len(calls) > 1:
            raise Interrupt()
        return rig.clock

    rig.session._now = clock
    with pytest.raises(Interrupt):
        rig.append("held")
    # The timer was armed before the interrupt propagated; the failed
    # Session then cleared it at close.
    assert [t.delay for t in rig.timers] == [0]
    assert type(rig.session.failure) is Interrupt


def test_an_overdue_hold_arms_its_timer_due(rig):
    reads = iter([1000.0, 1100.0])
    rig.session._now = lambda: next(reads)
    rig.append("held", within(50))
    assert rig.armed() == [0]


def test_a_close_drain_on_a_loop_needs_neither_the_loop_nor_its_executor(
    kind, tmp_path
):
    import threading

    rig = Rig(kind, tmp_path)
    threads = []
    original = rig.storage.commit

    def commit(batches, on_stored):
        threads.append(threading.get_ident())
        return original(batches, on_stored)

    async def run():
        loop = asyncio.get_running_loop()

        async def change(tx):
            (await tx.doc(TEXT, conversation_id=rig.cid))["text"] += "held"

        await rig.session.acommit(change, persistence=DEFERRED)
        await loop.shutdown_default_executor()
        rig.storage.commit = commit
        rig.session.request_close()  # drains at once; the loop then ends
        return threading.get_ident()

    loop_thread = asyncio.run(run())
    end = rig.session.wait_closed(timeout=10)
    assert end.kind == "closed"
    assert threads and loop_thread not in threads
    reopened = rig.reopened()
    try:
        tree = reopened.document(DocumentId(rig.record_id)).to_tree()
        assert tree["value"] == {"text": "held"}
    finally:
        if rig.kind != "memory":
            reopened.close()


def test_the_close_drain_stores_a_late_hold_off_the_loop(kind, tmp_path):
    import threading

    rig = Rig(kind, tmp_path)
    threads = []
    original = rig.storage.commit

    def commit(batches, on_stored):
        threads.append(threading.get_ident())
        return original(batches, on_stored)

    async def run():
        rig.storage.commit = commit
        inside, release = asyncio.Event(), asyncio.Event()

        async def change(tx):
            (await tx.doc(TEXT, conversation_id=rig.cid))["text"] += "late"
            inside.set()
            await release.wait()

        held = asyncio.ensure_future(rig.session.acommit(change, persistence=DEFERRED))
        await inside.wait()
        closing = asyncio.ensure_future(rig.session.aclose())
        await asyncio.sleep(0.05)
        release.set()
        await held
        await closing
        return threading.get_ident()

    loop_thread = asyncio.run(run())
    assert threads and loop_thread not in threads
    reopened = rig.reopened()
    try:
        tree = reopened.document(DocumentId(rig.record_id)).to_tree()
        assert tree["value"] == {"text": "late"}
    finally:
        if rig.kind != "memory":
            reopened.close()


def test_an_observer_of_an_async_held_store_cannot_reenter_the_line(rig):
    from pipy_harness.native.durable.session_core import ReentrantSessionCall

    seen = []

    class Observer:
        def advance(self, publication, context):
            try:
                rig.session.read_on_line(lambda: None)
            except BaseException as error:  # noqa: BLE001 - recorded
                seen.append(type(error))

        def end(self, end):
            pass

    rig.session.observe_commits(Observer())
    rig.append("held")

    async def run():
        await asyncio.wait_for(rig.session.aunload_documents(), 10)

    asyncio.run(run())
    assert seen == [ReentrantSessionCall]


def test_a_deferred_commit_reading_another_held_document_stores_with_it(rig):
    other = rig.conversation()
    rig.session.commit(lambda tx: tx.doc(TEXT, conversation_id=other))
    other_id = rig.snapshot(cid=other).record.id
    rig.append("a")

    def derive(tx):
        text = tx.doc(TEXT, conversation_id=rig.cid)["text"]
        tx.doc(TEXT, conversation_id=other)["text"] = "from " + text

    # It builds on the held document, so it stores, with the held text first.
    batches = rig.mark()
    rig.session.commit(derive, persistence=DEFERRED)
    assert len(batches()) == 1
    assert rig.session.held_documents == 0
    assert rig.stored_value(other_id) == {"text": "from a"}
    rig.session.fail(RuntimeError("crash"))
    assert reopened_texts(rig, rig.cid, other) == [{"text": "a"}, {"text": "from a"}]


def reopened_texts(rig, *cids):
    """What a reopen shows for each conversation's text after a failure."""
    rig.close()
    reopened = rig.reopened()
    try:
        session = Session(reopened if rig.kind != "memory" else MemoryWrapper(reopened))
        try:
            return [
                session.snapshot(TEXT, conversation_id=cid).value.thaw() for cid in cids
            ]
        finally:
            session.close(timeout=10)
    finally:
        if rig.kind != "memory":
            reopened.close()


def test_a_session_failing_during_the_hold_clock_read_refuses_the_commit(rig):
    from pipy_harness.native.durable.session import SessionFailed

    rig.append("stored", IMMEDIATE)

    def clock():
        rig.session.fail(RuntimeError("crash"))
        return rig.clock

    rig.session._now = clock
    with pytest.raises(SessionFailed):
        rig.append("lost")
    assert rig.session.held_documents == 0
    assert reopened_texts(rig, rig.cid) == [{"text": "stored"}]


def test_an_interrupted_host_disarm_still_installs_the_next_timer(rig):
    other = rig.conversation()
    rig.session.commit(lambda tx: tx.doc(TEXT, conversation_id=other))
    other_id = rig.snapshot(cid=other).record.id
    first = True

    def set_timer(callback, delay):
        nonlocal first
        timer = Armed(callback, delay)
        rig.timers.append(timer)
        if not first:
            return timer.disarm
        first = False

        def disarm():
            raise asyncio.CancelledError()

        return disarm

    rig.session._set_timer = set_timer
    rig.append("a", within(50))
    rig.append("b", within(100), cid=other)
    assert [t.delay for t in rig.timers] == [50]
    with pytest.raises(asyncio.CancelledError):
        rig.append("!", IMMEDIATE)
    assert rig.stored_value() == {"text": "a!"}
    assert [t.delay for t in rig.timers] == [50, 100]
    rig.timers[-1].callback()
    assert rig.stored_value(other_id) == {"text": "b"}
    assert rig.session.held_documents == 0


def test_an_own_timer_waits_for_a_window_beyond_the_thread_timeout(tmp_path):
    import threading

    errors = []
    previous = threading.excepthook
    threading.excepthook = errors.append
    session = Session(MemoryStorage())
    try:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        session.commit(lambda tx: tx.doc(TEXT, conversation_id=cid))

        def change(tx):
            tx.doc(TEXT, conversation_id=cid)["text"] += "held"

        session.commit(change, persistence=within(1e300))
        timer = session._hold_timer.disarm.__self__
        timer.join(0.5)
        assert timer.is_alive()
        assert errors == []
    finally:
        session.close(timeout=10)
        threading.excepthook = previous


def test_a_deferred_commit_writing_two_documents_stores_at_once(rig):
    other = rig.conversation()
    rig.session.commit(lambda tx: tx.doc(TEXT, conversation_id=other))
    other_id = rig.snapshot(cid=other).record.id

    def derive(tx):
        doc = tx.doc(TEXT, conversation_id=rig.cid)
        doc["text"] += "a"
        tx.doc(TEXT, conversation_id=other)["text"] = "from " + doc["text"]

    # No hold per document: the second write depends on the first.
    batches = rig.mark()
    rig.session.commit(derive, persistence=DEFERRED)
    assert len(batches()) == 1
    assert rig.session.held_documents == 0
    assert rig.stored_value() == {"text": "a"}
    assert rig.stored_value(other_id) == {"text": "from a"}
    # A later write to one of them leaves no derived value without its source.
    rig.append("!", IMMEDIATE, cid=other)
    rig.session.fail(RuntimeError("crash"))
    assert reopened_texts(rig, rig.cid, other) == [{"text": "a"}, {"text": "from a!"}]


def test_a_deferred_commit_writing_a_held_and_another_document_stores_both(rig):
    other = rig.conversation()
    rig.session.commit(lambda tx: tx.doc(TEXT, conversation_id=other))
    rig.append("a")

    def derive(tx):
        doc = tx.doc(TEXT, conversation_id=rig.cid)
        doc["text"] += "b"
        tx.doc(TEXT, conversation_id=other)["text"] = "from " + doc["text"]

    rig.session.commit(derive, persistence=DEFERRED)
    assert rig.session.held_documents == 0
    rig.append("!", IMMEDIATE, cid=other)
    rig.session.fail(RuntimeError("crash"))
    assert reopened_texts(rig, rig.cid, other) == [
        {"text": "ab"},
        {"text": "from ab!"},
    ]


def _own_timers(monkeypatch):
    """Record the Session's own timer threads as they are created."""
    import threading

    from pipy_harness.native.durable import session_core

    made: list[threading.Timer] = []

    class Recording(threading.Timer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(session_core.threading, "Timer", Recording)
    return made


def _until_stored(rig):
    import time

    deadline = time.monotonic() + 10
    while rig.session.held_documents and time.monotonic() < deadline:
        time.sleep(0.01)
    assert rig.session.held_documents == 0


def _held_pair(rig):
    other = rig.conversation()
    rig.session.commit(lambda tx: tx.doc(TEXT, conversation_id=other))
    return other, rig.snapshot(cid=other).record.id


def test_an_interrupted_replacement_arm_falls_back_to_an_own_timer(rig, monkeypatch):
    other, other_id = _held_pair(rig)
    own = _own_timers(monkeypatch)
    calls = 0

    def set_timer(callback, delay):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise asyncio.CancelledError()
        timer = Armed(callback, delay)
        rig.timers.append(timer)
        return timer.disarm

    rig.session._set_timer = set_timer
    rig.append("a", within(50))
    rig.append("b", within(100), cid=other)
    # The immediate commit stores the first hold; the replacement arm for the
    # second is interrupted, so the Session's own timer takes over.
    with pytest.raises(asyncio.CancelledError):
        rig.append("!", IMMEDIATE)
    assert rig.stored_value() == {"text": "a!"}
    assert calls == 2
    assert len(own) == 1
    _until_stored(rig)
    assert rig.stored_value(other_id) == {"text": "b"}
    rig.append("c", IMMEDIATE)
    assert rig.stored_value() == {"text": "a!c"}


def test_a_reporter_interrupting_a_failed_host_arm_keeps_an_own_timer(rig, monkeypatch):
    other, other_id = _held_pair(rig)
    own = _own_timers(monkeypatch)
    calls = 0

    def set_timer(callback, delay):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("host timer down")
        timer = Armed(callback, delay)
        rig.timers.append(timer)
        return timer.disarm

    def reporter(report):
        raise asyncio.CancelledError()

    rig.session._set_timer = set_timer
    rig.append("a", within(50))
    rig.append("b", within(100), cid=other)
    rig.session._reporter = reporter
    with pytest.raises(asyncio.CancelledError):
        rig.append("!", IMMEDIATE)
    assert rig.stored_value() == {"text": "a!"}
    assert len(own) == 1
    _until_stored(rig)
    assert rig.stored_value(other_id) == {"text": "b"}
