"""DE23c: document tokens with ``migrate`` (Pi 1.5 document migrations).

Pi ``session-checkpoints-migrations.test.ts`` ("Session document
migrations", "Session tracker cache across definition versions") over
Memory, SQLite and the reopening backend, sync and async facades.
"""

from __future__ import annotations

from contextlib import closing

import pytest
from storage_contract_cases import backend as backend
from test_session_deferred_commits import TEXT, TEXT_V2
from test_session_deferred_commits import Rig as DeferredRig
from test_session_documents import commit, docs, snapshot
from test_session_documents import mode as mode
from test_session_documents import rig as rig

from pipy_harness.native.durable.codec import JsonValueError, OwnedJson
from pipy_harness.native.durable.documents import define_doc, define_doc_family
from pipy_harness.native.durable.session_core import DEFERRED, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

BACKENDS = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)


def never(*_):
    return False


def doc(kind, version, initial, *, migrate=None, checkpoint_when=never):
    return define_doc(
        kind,
        version,
        "session",
        initial,
        checkpoint_when=checkpoint_when,
        migrate=migrate,
    )


async def unload(r):
    if r.mode.sync:
        r.session.unload_documents()
    else:
        await r.session.aunload_documents()


async def touch(r, spec, **options):
    async def acquire(tx):
        await tx.doc(spec, **options)

    await commit(r, acquire)


def writes(batch):
    return [
        w.to_tree()
        for w in batch
        if w.to_tree()["type"]
        in ("document.create", "document.change", "document.retire")
    ]


def stored(r, kind):
    from pipy_harness.native.durable.storage import DocumentAddress, DocumentId

    record = r.inner.find_document(
        DocumentAddress({"kind": kind, "scope": {"kind": "session"}})
    )
    found = r.inner.document(DocumentId(record.id))
    return found.to_tree()


@BACKENDS
def test_migrates_read_only_once_per_cold_load_copies_and_writes_nothing(rig):
    r = rig
    old = doc("migration.read-only", 1, lambda: {"count": 2})
    calls, retained = [], []

    def migrate(value, from_version):
        calls.append((value, from_version))
        result = {"count": value["count"], "labels": ["migrated"]}
        retained.append(result)
        value["count"] = 100  # a detached copy: nothing stored changes
        return result

    current = doc("migration.read-only", 3, lambda: {}, migrate=migrate)

    async def run():
        await touch(r, old)
        await unload(r)
        commits = len(r.store.commits)
        first = await snapshot(r, current)
        assert await snapshot(r, current) is first
        assert [c[1] for c in calls] == [1]
        assert first.version == 3 and first.stored_version == 1
        retained[0]["count"] = 99
        retained[0]["labels"].append("mutated")
        assert first.value == OwnedJson({"count": 2, "labels": ["migrated"]})
        assert len(r.store.commits) == commits

        await unload(r)
        second = await snapshot(r, current)
        assert second is not first and second.value == first.value
        assert len(calls) == 2
        assert len(r.store.commits) == commits
        assert stored(r, "migration.read-only")["version"] == 1

    r.mode.run(run)


@BACKENDS
def test_first_commit_stores_a_base_without_policy_publishes_it_then_deltas(rig):
    r = rig
    old = doc("migration.transition", 1, lambda: {"count": 4})
    checkpoints = []

    def policy(*_):
        checkpoints.append(True)
        return False

    current = doc(
        "migration.transition",
        3,
        lambda: {},
        migrate=lambda value, version: {"count": value["count"] + version - 1},
        checkpoint_when=policy,
    )

    async def run():
        await touch(r, old)
        await unload(r)
        before = await snapshot(r, current)
        assert before.value == OwnedJson({"count": 4})

        await touch(r, current)
        [write] = writes(r.store.commits[-1])
        assert write["type"] == "document.change"
        assert write["content"] == {"version": 3, "kind": "base", "value": {"count": 4}}
        assert checkpoints == []
        # The migration-only base is published whole at the new version, so
        # an observer of the older shape replaces its root.
        [change] = docs(r.publications[-1])
        assert change.version == 3 and change.value == OwnedJson({"count": 4})
        assert change.ops == OwnedJson([])
        after = await snapshot(r, current)
        assert after.value is change.value
        assert after.stored_version == 3 and after.deltas_since_base == 0

        async def edit(tx):
            (await tx.doc(current))["count"] = 7

        await commit(r, edit)
        [write] = writes(r.store.commits[-1])
        assert write["content"]["kind"] == "delta"
        assert write["content"]["version"] == 3
        assert checkpoints == [True]
        await unload(r)
        cold = await snapshot(r, current)
        assert cold.value == OwnedJson({"count": 7}) and cold.stored_version == 3
        with pytest.raises(RuntimeError, match="has newer version 3 than 1$"):
            await snapshot(r, old)

    r.mode.run(run)


@BACKENDS
def test_rollback_keeps_the_migration_in_memory_and_one_base_follows(rig):
    r = rig
    old = doc("migration.rollback", 1, lambda: {"count": 1})
    migrations = []

    def migrate(value, _version):
        migrations.append(True)
        return {"count": value["count"], "migrated": True}

    current = doc("migration.rollback", 2, lambda: {}, migrate=migrate)

    async def run():
        await touch(r, old)
        await unload(r)
        commits = len(r.store.commits)

        async def fail(tx):
            (await tx.doc(current))["count"] = 8
            raise ValueError("rollback")

        with pytest.raises(ValueError, match="rollback"):
            await commit(r, fail)
        assert len(r.store.commits) == commits
        found = await snapshot(r, current)
        assert found.value == OwnedJson({"count": 1, "migrated": True})
        assert found.stored_version == 1
        assert len(migrations) == 1

        async def edit(tx):
            draft = await tx.doc(current)
            draft["count"] = 9
            draft["migrated"] = False

        await commit(r, edit)
        [write] = writes(r.store.commits[-1])
        assert write["content"] == {
            "version": 2,
            "kind": "base",
            "value": {"count": 9, "migrated": False},
        }
        [change] = docs(r.publications[-1])
        assert change.value is (await snapshot(r, current)).value
        assert len(change.ops.thaw()) > 0
        assert len(migrations) == 1

    r.mode.run(run)


@BACKENDS
@pytest.mark.parametrize(
    "result", [{"invalid": object()}, ["not", "an", "object"], None]
)
def test_rejected_or_raising_migration_caches_nothing_and_keeps_the_session(
    rig, result
):
    r = rig
    old = doc("migration.invalid", 1, lambda: {"count": 1})
    calls = []

    def migrate(_value, _version):
        calls.append(True)
        return result

    invalid = doc("migration.invalid", 2, lambda: {}, migrate=migrate)

    def boom(_value, _version):
        raise LookupError("migration failed")

    raising = doc("migration.invalid", 2, lambda: {}, migrate=boom)
    other = doc("migration.invalid.other", 1, lambda: {"ok": True})

    async def run():
        await touch(r, old)
        await unload(r)
        commits = len(r.store.commits)
        with pytest.raises(JsonValueError):
            await snapshot(r, invalid)
        with pytest.raises(JsonValueError):
            await touch(r, invalid)
        assert len(calls) == 2  # nothing was cached
        with pytest.raises(LookupError, match="migration failed"):
            await snapshot(r, raising)
        with pytest.raises(LookupError, match="migration failed"):
            await touch(r, raising)
        assert len(r.store.commits) == commits
        await touch(r, other)
        assert (await snapshot(r, other)).value == OwnedJson({"ok": True})
        assert (await snapshot(r, old)).value == OwnedJson({"count": 1})

    r.mode.run(run)


@BACKENDS
def test_refuses_newer_stored_and_older_without_migration(rig):
    r = rig
    v2 = doc("migration.compatibility", 2, lambda: {"count": 2})
    v1 = doc("migration.compatibility", 1, lambda: {"count": 1})
    v3 = doc("migration.compatibility", 3, lambda: {"count": 3})

    async def run():
        await touch(r, v2)
        await unload(r)
        commits = len(r.store.commits)
        with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
            await snapshot(r, v1)
        with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
            await touch(r, v1)
        with pytest.raises(RuntimeError, match="requires migration from version 2$"):
            await snapshot(r, v3)
        with pytest.raises(RuntimeError, match="requires migration from version 2$"):
            await touch(r, v3)
        assert len(r.store.commits) == commits

    r.mode.run(run)


@BACKENDS
def test_stores_the_migration_base_before_retirement_without_policy(rig):
    r = rig
    old = doc("migration.retire", 1, lambda: {"count": 1})

    def policy(*_):
        raise AssertionError("must not run")

    current = doc(
        "migration.retire",
        2,
        lambda: {},
        migrate=lambda value, _version: {"count": value["count"]},
        checkpoint_when=policy,
    )

    async def run():
        await touch(r, old)
        await unload(r)

        async def retire(tx):
            await tx.doc(current)
            await tx.retire_doc(current)

        await commit(r, retire)
        found = writes(r.store.commits[-1])
        assert [w["type"] for w in found] == ["document.change", "document.retire"]
        assert found[0]["content"] == {
            "version": 2,
            "kind": "base",
            "value": {"count": 1},
        }
        assert await snapshot(r, current) is None

    r.mode.run(run)


@BACKENDS
def test_leaves_unaccessed_older_documents_untouched(rig):
    r = rig
    first_v1 = doc("migration.lazy.first", 1, lambda: {"count": 1})
    second_v1 = doc("migration.lazy.second", 1, lambda: {"count": 2})
    second_migrations = []
    first_v2 = doc(
        "migration.lazy.first",
        2,
        lambda: {},
        migrate=lambda value, _version: {"count": value["count"]},
    )
    doc(
        "migration.lazy.second",
        2,
        lambda: {},
        migrate=lambda value, _version: second_migrations.append(True) or value,
    )

    async def run():
        async def both(tx):
            await tx.doc(first_v1)
            await tx.doc(second_v1)

        await commit(r, both)
        await unload(r)
        commits = len(r.store.commits)
        assert (await snapshot(r, first_v2)).value == OwnedJson({"count": 1})
        assert len(r.store.commits) == commits
        assert second_migrations == []
        assert stored(r, "migration.lazy.second")["version"] == 1

    r.mode.run(run)


@BACKENDS
@pytest.mark.parametrize("scope", ["conversation", "task"])
@pytest.mark.parametrize("family", [False, True])
def test_scoped_and_family_documents_migrate_and_store_a_base(rig, scope, family):
    r = rig
    owner = {"conversation_id": 7} if scope == "conversation" else {"task_id": 20}
    options = dict(owner, **({"key": "k"} if family else {}))
    semantics = ("latest", "initial") if scope == "conversation" else ()

    def make(version, migrate=None):
        if family:
            return define_doc_family(
                "migration.scoped",
                version,
                scope,
                lambda seed: {"seed": seed},
                *semantics,
                checkpoint_when=never,
                migrate=migrate,
            )
        return define_doc(
            "migration.scoped",
            version,
            scope,
            lambda: {"seed": None},
            *semantics,
            checkpoint_when=never,
            migrate=migrate,
        )

    old = make(1)
    current = make(2, lambda value, version: {"from": version, **value})
    seed = {"seed": "s"} if family else {}

    async def run():
        async def create(tx):
            await tx.doc(old, **options, **seed)

        await commit(r, create)
        await unload(r)
        expected = {"from": 1, "seed": "s" if family else None}
        assert (await snapshot(r, current, **options)).value == OwnedJson(expected)

        async def acquire(tx):
            await tx.doc(current, **options, **seed)

        await commit(r, acquire)
        [write] = writes(r.store.commits[-1])
        assert write["content"] == {"version": 2, "kind": "base", "value": expected}
        [change] = docs(r.publications[-1])
        assert change.version == 2

    r.mode.run(run)


V1 = doc("cache.versioned", 1, lambda: {"name": "first"})
V2 = doc(
    "cache.versioned",
    2,
    lambda: {"names": []},
    migrate=lambda value, _version: {"names": [value["name"]]},
)


@BACKENDS
def test_a_newer_token_migrates_a_document_cached_by_an_older_one(rig):
    r = rig

    async def run():
        await touch(r, V1)
        assert (await snapshot(r, V1)).value == OwnedJson({"name": "first"})
        assert (await snapshot(r, V2)).value == OwnedJson({"names": ["first"]})

        async def push(tx):
            (await tx.doc(V2))["names"].append("second")

        await commit(r, push)
        [write] = writes(r.store.commits[-1])
        assert write["content"] == {
            "version": 2,
            "kind": "base",
            "value": {"names": ["first", "second"]},
        }
        [change] = docs(r.publications[-1])
        assert change.version == 2
        assert change.value == OwnedJson({"names": ["first", "second"]})
        with pytest.raises(RuntimeError, match="has newer version 2"):
            await snapshot(r, V1)

    r.mode.run(run)


@BACKENDS
def test_an_older_token_reads_storage_after_a_newer_one_migrated_in_memory(rig):
    r = rig

    async def run():
        await touch(r, V1)
        await unload(r)
        assert (await snapshot(r, V2)).value == OwnedJson({"names": ["first"]})
        assert (await snapshot(r, V1)).value == OwnedJson({"name": "first"})

        async def rename(tx):
            (await tx.doc(V1))["name"] = "renamed"

        await commit(r, rename)
        assert (await snapshot(r, V2)).value == OwnedJson({"names": ["renamed"]})

    r.mode.run(run)


@pytest.mark.parametrize("migrate", [1, "migrate", object()])
def test_migrate_must_be_callable_or_none(migrate):
    with pytest.raises(TypeError, match="migrate must be callable"):
        doc("migration.bad", 2, lambda: {}, migrate=migrate)
    with pytest.raises(TypeError, match="migrate must be callable"):
        define_doc_family(
            "migration.bad",
            2,
            "session",
            lambda _s: {},
            checkpoint_when=never,
            migrate=migrate,
        )


def test_a_reopened_session_migrates_lazily_and_then_reads_the_stored_base(tmp_path):
    path = str(tmp_path / "migration.sqlite")
    old = doc("migration.reopen", 1, lambda: {"count": 5})
    calls = []

    def migrate(value, version):
        calls.append(version)
        return {"total": value["count"]}

    current = doc("migration.reopen", 2, lambda: {}, migrate=migrate)
    with closing(Session(open_sqlite_storage(path, mode="create"))) as first:
        first.commit(lambda tx: tx.doc(old))
    with closing(Session(open_sqlite_storage(path, mode="open"))) as second:
        assert second.snapshot(current).value == OwnedJson({"total": 5})
        assert calls == [1]
    with closing(Session(open_sqlite_storage(path, mode="open"))) as third:
        # Nothing was written: the next process migrates again, then stores.
        third.commit(lambda tx: tx.doc(current))
        assert calls == [1, 1]
    with closing(Session(open_sqlite_storage(path, mode="open"))) as fourth:
        found = fourth.snapshot(current)
        assert found.value == OwnedJson({"total": 5}) and found.stored_version == 2
        assert calls == [1, 1]
        with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
            fourth.snapshot(old)


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_held_changes_refuse_another_version_until_stored(kind, tmp_path):
    """Native deviation: Pi stores the held changes before the reload."""
    rig = DeferredRig(kind, tmp_path)
    try:
        newer = define_doc(
            TEXT.kind,
            2,
            "conversation",
            lambda: {"text": ""},
            "latest",
            "initial",
            checkpoint_when=never,
            migrate=lambda value, _version: {"text": value["text"].upper()},
        )
        rig.append("held")
        with pytest.raises(RuntimeError, match="has held changes at version 1"):
            rig.snapshot(newer)

        def other(tx):
            tx.doc(newer, conversation_id=rig.cid)

        with pytest.raises(RuntimeError, match="has held changes at version 1"):
            rig.session.commit(other)
        # Without a migration the refusal is the version check's, as before.
        with pytest.raises(RuntimeError, match="requires migration"):
            rig.snapshot(TEXT_V2)
        assert rig.session.held_documents == 1
        rig.session.unload_documents()
        assert rig.stored_value() == {"text": "held"}
        assert rig.snapshot(newer).value == OwnedJson({"text": "HELD"})

        # A commit of the migrated document stores its base at once: never held.
        def edit(tx):
            tx.doc(newer, conversation_id=rig.cid)["text"] += "!"

        rig.session.commit(edit, persistence=DEFERRED)
        assert rig.session.held_documents == 0
        assert rig.stored_value() == {"text": "HELD!"}
    finally:
        rig.close()
