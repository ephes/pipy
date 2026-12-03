"""DE27b: Session historical document reads (Pi 1.5 ``snapshotAsOf``).

Ported from Pi durable 1.5.0 ``session-checkpoints-migrations.test.ts``
("Session historical document snapshots") and the ``snapshotAsOf`` case of
``harness-storage-failure.test.ts`` over Memory, SQLite and the SQLite store
reopened after every commit, sync and async; plus native argument, version and
line checks and a reopened Session over one SQLite file.
"""

from __future__ import annotations

from contextlib import closing

import pytest
from storage_contract_cases import backend as backend
from test_session_documents import commit, seed
from test_session_documents import mode as mode
from test_session_documents import rig as rig

from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.documents import define_doc, define_doc_family
from pipy_harness.native.durable.records import DocumentId
from pipy_harness.native.durable.session import SessionClosedError
from pipy_harness.native.durable.session_core import ReentrantSessionCall, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import (
    DocumentAddress,
    StorageRequestError,
    StorageWrite,
    commit_writes,
)

BACKENDS = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)

PARENT = 7


def never(*_):
    return False


def rewindable(kind, version=1, initial=None, *, migrate=None, policy=never):
    return define_doc(
        kind,
        version,
        "conversation",
        initial or (lambda: {"count": 0}),
        "rewindable",
        "asOf",
        checkpoint_when=policy,
        migrate=migrate,
    )


async def as_of(r, spec, at, conversation=PARENT, **options):
    if r.mode.sync:
        return r.session.snapshot_as_of(
            spec, conversation_id=conversation, at=at, **options
        )
    return await r.session.asnapshot_as_of(
        spec, conversation_id=conversation, at=at, **options
    )


async def value(r, spec, at, conversation=PARENT, **options):
    found = await as_of(r, spec, at, conversation, **options)
    return None if found is None else found.value.thaw()


async def entry(r, change=None, conversation=PARENT, kind="note"):
    """Append an entry and run ``change`` in one commit; the entry's ID."""

    async def body(tx):
        appended = await tx.append_entry(conversation, {"kind": kind})
        if change is not None:
            await change(tx)
        return appended.id

    return await commit(r, body)


def fork(r, at, parent=PARENT):
    """A child conversation forked at ``at``, staged straight in Storage.

    Session forks are DE27c; reads only need the ancestry record.
    """
    child = r.inner.mint_id()
    seed(
        r.inner,
        {
            "type": "conversation",
            "value": {"id": child, "parent": {"conversationId": parent, "at": at}},
        },
    )
    return child


@BACKENDS
def test_migrates_current_and_historical_values_independently_and_follows_ancestry(
    rig,
):
    """Pi: "migrates current and historical rewindable values independently
    and follows fork ancestry"."""
    r = rig
    V1 = rewindable("history.migration")
    Family = define_doc_family(
        "history.family",
        1,
        "conversation",
        lambda seed: {"seed": seed, "count": 0},
        "rewindable",
        "asOf",
        checkpoint_when=never,
    )
    migrations = []

    def migrate(old, from_version):
        migrations.append(from_version)
        return {"count": old["count"], "version": 3}

    V3 = rewindable(
        "history.migration", 3, lambda: {"count": 0, "version": 3}, migrate=migrate
    )

    async def first_change(tx):
        (await tx.doc(V1, conversation_id=PARENT))["count"] = 1
        member = await tx.doc(Family, conversation_id=PARENT, key="member", seed="seed")
        member["count"] = 1

    async def second_change(tx):
        (await tx.doc(V1, conversation_id=PARENT))["count"] = 2

    async def touch_v3(tx):
        await tx.doc(V3, conversation_id=PARENT)

    async def run():
        first = await entry(r, first_change)
        second = await entry(r, second_change)
        if r.mode.sync:
            r.session.unload_documents()
        else:
            await r.session.aunload_documents()
        commits = len(r.store.commits)
        current = (
            r.session.snapshot(V3, conversation_id=PARENT)
            if r.mode.sync
            else await r.session.asnapshot(V3, conversation_id=PARENT)
        )
        assert current.value.thaw() == {"count": 2, "version": 3}
        assert migrations == [1]
        assert len(r.store.commits) == commits

        third = await entry(r, touch_v3)
        stored = [w.to_tree() for w in r.store.commits[-1]]
        assert any(
            w["type"] == "document.change"
            and w["content"]["kind"] == "base"
            and w["content"]["version"] == 3
            for w in stored
        )
        cached = r.session._cache.peek(V3, PARENT)
        commits = len(r.store.commits)

        assert await value(r, V3, first) == {"count": 1, "version": 3}
        assert await value(r, V3, second) == {"count": 2, "version": 3}
        assert await value(r, V3, third) == {"count": 2, "version": 3}
        assert migrations == [1, 1, 1]
        assert await value(r, Family, first, key="member") == {
            "seed": "seed",
            "count": 1,
        }
        # Historical reads write nothing and leave the current cache alone.
        assert len(r.store.commits) == commits
        assert r.session._cache.peek(V3, PARENT) is cached

        found = await as_of(r, V3, first)
        assert found.version == 3 and found.stored_version == 1
        assert found.deltas_since_base == 0
        assert (await as_of(r, V3, second)).deltas_since_base == 1

        child = fork(r, second)
        assert await value(r, V3, first, child) == {"count": 1, "version": 3}
        assert await value(r, V3, second, child) == {"count": 2, "version": 3}
        assert await value(r, Family, first, child, key="member") == {
            "seed": "seed",
            "count": 1,
        }
        with pytest.raises(
            RuntimeError, match=f"^Entry {third} is not visible from conversation"
        ):
            await as_of(r, V3, third, child)
        assert r.session.failure is None

    r.mode.run(run)


@BACKENDS
def test_selects_the_incarnation_alive_at_the_entry_commit(rig):
    """Pi: "selects the incarnation alive at the entry commit across
    retirement and recreation"."""
    r = rig
    Doc = rewindable("history.incarnation", initial=lambda: {"value": "initial"})

    async def create(tx):
        (await tx.doc(Doc, conversation_id=PARENT))["value"] = "old"

    async def retire(tx):
        await tx.retire_doc(Doc, conversation_id=PARENT)

    async def recreate(tx):
        (await tx.doc(Doc, conversation_id=PARENT))["value"] = "new"

    async def run():
        before = await entry(r)
        created = await entry(r, create)
        retired = await entry(r, retire)
        recreated = await entry(r, recreate)

        assert await as_of(r, Doc, before) is None
        old = await as_of(r, Doc, created)
        assert old.value.thaw() == {"value": "old"}
        # The record is the one stored now: it carries its retirement.
        assert "retiredAt" in old.record.to_tree()
        assert await as_of(r, Doc, retired) is None
        new = await as_of(r, Doc, recreated)
        assert new.value.thaw() == {"value": "new"}
        assert new.record.id != old.record.id

        if r.mode.sync:
            r.session.close()
        else:
            await r.session.aclose()
        with pytest.raises(SessionClosedError, match="closed"):
            await as_of(r, Doc, recreated)

    r.mode.run(run)


@BACKENDS
def test_never_creates_initializes_or_caches_an_absent_document(rig):
    r = rig
    calls = []

    def initial():
        calls.append(True)
        return {"count": 0}

    Absent = rewindable("history.absent", initial=initial)

    async def run():
        at = await entry(r)
        commits, mints = len(r.store.commits), r.inner.mint_id()
        assert await as_of(r, Absent, at) is None
        assert calls == []
        assert len(r.store.commits) == commits
        assert r.session._cache.peek(Absent, PARENT) is None
        assert r.inner.mint_id() == mints + 1

    r.mode.run(run)


@BACKENDS
def test_storage_request_errors_fail_only_the_call(rig):
    """Pi harness-storage-failure: "fails only the call for an invalid
    request" (``pi.live`` keeps no history)."""
    r = rig
    Latest = define_doc(
        "history.latest",
        1,
        "conversation",
        lambda: {"count": 0},
        "latest",
        "initial",
        checkpoint_when=never,
    )
    Rewound = rewindable("history.rewound")
    # A rewindable record read through a latest token: semantics refuse it
    # (a latest record read through a rewindable token fails in Storage first).
    Mismatch = define_doc(
        "history.rewound",
        1,
        "conversation",
        lambda: {"count": 0},
        "latest",
        "initial",
        checkpoint_when=never,
    )

    async def create(tx):
        (await tx.doc(Latest, conversation_id=PARENT))["count"] = 1
        await tx.doc(Rewound, conversation_id=PARENT)

    async def run():
        at = await entry(r, create)
        with pytest.raises(
            StorageRequestError, match="does not retain historical content"
        ):
            await as_of(r, Latest, at)
        with pytest.raises(StorageRequestError, match="Unknown conversation"):
            await as_of(r, Latest, at, 999_999)
        with pytest.raises(TypeError, match="does not match the supplied definition"):
            await as_of(r, Mismatch, at)
        assert r.session.failure is None
        assert r.reports == []
        await entry(r)

    r.mode.run(run)


@BACKENDS
def test_arguments_are_checked_before_the_line(rig):
    r = rig
    Session_doc = define_doc(
        "history.session", 1, "session", dict, checkpoint_when=never
    )
    Task_doc = define_doc("history.task", 1, "task", dict, checkpoint_when=never)
    Doc = rewindable("history.arguments")

    async def run():
        at = await entry(r)
        other = await entry(r, conversation=1)
        for token in (Session_doc, Task_doc):
            with pytest.raises(TypeError, match="requires a conversation document"):
                await as_of(r, token, at)
        for bad in (True, "1", 1.0, None, 2**53):
            with pytest.raises(TypeError, match="requires an entry ID"):
                await as_of(r, Doc, bad)
        with pytest.raises(TypeError, match="requires a conversation ID"):
            await as_of(r, Doc, at, None)
        with pytest.raises(TypeError, match="Singleton document"):
            await as_of(r, Doc, at, key="k")
        with pytest.raises(TypeError, match="Expected a document token"):
            await as_of(r, object(), at)
        for missing in (0, -1, other, other + 1_000):
            with pytest.raises(
                RuntimeError,
                match=f"^Entry {missing} is not visible from conversation {PARENT}$",
            ):
                await as_of(r, Doc, missing)
        assert r.session.failure is None

    r.mode.run(run)


@BACKENDS
def test_version_checks_and_a_failing_migration_keep_the_session(rig):
    r = rig
    V2 = rewindable("history.versions", 2)
    V1 = rewindable("history.versions", 1)
    V3 = rewindable("history.versions", 3)

    def broken(_value, _version):
        raise ValueError("migration broke")

    Broken = rewindable("history.versions", 3, migrate=broken)

    async def create(tx):
        await tx.doc(V2, conversation_id=PARENT)

    async def run():
        at = await entry(r, create)
        with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
            await as_of(r, V1, at)
        with pytest.raises(RuntimeError, match="requires migration from version 2$"):
            await as_of(r, V3, at)
        with pytest.raises(ValueError, match="migration broke"):
            await as_of(r, Broken, at)
        assert r.session.failure is None
        assert (await as_of(r, V2, at)).value == OwnedJson({"count": 0})

    r.mode.run(run)


@BACKENDS
def test_a_read_inside_a_commit_is_refused(rig):
    r = rig
    Doc = rewindable("history.reentry")

    async def run():
        at = await entry(r)

        async def inside(_tx):
            with pytest.raises(ReentrantSessionCall, match="snapshot_as_of"):
                await as_of(r, Doc, at)

        await commit(r, inside)
        assert await as_of(r, Doc, at) is None

    r.mode.run(run)


def test_a_reopened_session_reads_history_through_bases_versions_and_forks(tmp_path):
    """Native: every entry reads back after the Session reopened the file;
    migration stays in memory."""
    path = str(tmp_path / "history.sqlite")
    V1 = rewindable(
        "history.reopen", policy=lambda value, _o, _i: value.thaw()["count"] % 3 == 0
    )
    calls = []

    def migrate(old, from_version):
        calls.append(from_version)
        return {"count": old["count"], "from": from_version}

    V2 = rewindable("history.reopen", 2, migrate=migrate)
    storage = open_sqlite_storage(path, mode="create")
    commit_writes(
        storage, (StorageWrite({"type": "conversation", "value": {"id": PARENT}}),)
    )
    expected: dict[int, int] = {}
    with closing(Session(storage)) as first:
        for count in range(1, 8):

            def body(tx, count=count):
                at = tx.append_entry(PARENT, {"kind": "note"}).id
                tx.doc(V1, conversation_id=PARENT)["count"] = count
                return at

            expected[first.commit(body)] = count
    at = sorted(expected)[3]
    storage = open_sqlite_storage(path, mode="open")
    child = storage.mint_id()
    commit_writes(
        storage,
        (
            StorageWrite(
                {
                    "type": "conversation",
                    "value": {
                        "id": child,
                        "parent": {"conversationId": PARENT, "at": at},
                    },
                }
            ),
        ),
    )
    with closing(Session(storage)) as second:
        for entry_id, count in expected.items():
            found = second.snapshot_as_of(V1, conversation_id=PARENT, at=entry_id)
            assert found.value == OwnedJson({"count": count})
            migrated = second.snapshot_as_of(V2, conversation_id=PARENT, at=entry_id)
            assert migrated.value == OwnedJson({"count": count, "from": 1})
            assert migrated.stored_version == 1
            if entry_id <= at:
                inherited = second.snapshot_as_of(
                    V1, conversation_id=child, at=entry_id
                )
                assert inherited.value == found.value
            else:
                with pytest.raises(RuntimeError, match="is not visible"):
                    second.snapshot_as_of(V1, conversation_id=child, at=entry_id)
        assert calls == [1] * len(expected)
    with closing(open_sqlite_storage(path, mode="open")) as raw:
        record = raw.find_document(
            DocumentAddress(
                {
                    "kind": "history.reopen",
                    "scope": {"kind": "conversation", "conversationId": PARENT},
                }
            )
        )
        stored = raw.document(DocumentId(record.id)).to_tree()
        assert stored["version"] == 1 and stored["value"] == {"count": 7}
