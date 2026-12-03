"""DE27d: Session-level document history invariants.

Real Session commits over Memory, SQLite and the SQLite store reopened after
every commit, sync and async. Every commit appends an entry, so each commit
point is readable three ways: Storage at the entry's commit seq, the Session
as of the entry, and (right after the commit) the Session's current snapshot.
The invariants: the three agree under checkpoint policies and version
transitions; a failed migration stores nothing and fails only the call; a
migration that changes no value still writes its version base without
consulting the checkpoint predicate; documents no token can read (unknown
kinds, newer versions) keep their stored value and version through the
Session's retirements, migrations and forks. Plus process death around a
Session's migration base on SQLite.
"""

from __future__ import annotations

import os
import random
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from storage_contract_cases import backend as backend
from test_session_documents import commit, seed
from test_session_documents import mode as mode
from test_session_documents import rig as rig

from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.records import ConversationId, DocumentId, EntryId
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import (
    DocumentAddress,
    EntryQuery,
    StorageWrite,
    commit_writes,
)

BACKENDS = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)

PARENT = 7
OWNERLESS = {"kind": "ownerless"}


def never(*_):
    return False


def upgrade(value, from_version, to_version):
    """The test's migration: each version step appends its number."""
    return {
        **value,
        "steps": [*value.get("steps", []), *range(from_version + 1, to_version + 1)],
    }


def rewindable(kind, version=1, *, policy=never, migrate=None, initial=None):
    if migrate is None and version > 1:

        def migrate(old, from_version):
            return upgrade(old, from_version, version)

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


async def entry(r, change=None, conversation=PARENT):
    """Append an entry and run ``change`` in one commit; the entry's ID."""

    async def body(tx):
        appended = await tx.append_entry(conversation, {"kind": "note"})
        if change is not None:
            await change(tx)
        return appended.id

    return await commit(r, body)


async def as_of(r, spec, at, conversation=PARENT):
    if r.mode.sync:
        return r.session.snapshot_as_of(spec, conversation_id=conversation, at=at)
    return await r.session.asnapshot_as_of(spec, conversation_id=conversation, at=at)


async def current(r, spec, conversation=PARENT):
    if r.mode.sync:
        return r.session.snapshot(spec, conversation_id=conversation)
    return await r.session.asnapshot(spec, conversation_id=conversation)


async def unload(r):
    if r.mode.sync:
        r.session.unload_documents()
    else:
        await r.session.aunload_documents()


def commit_seq(store, at, conversation=PARENT):
    found = store.entry(EntryId(at), conversation_id=ConversationId(conversation))
    assert found is not None
    return found.commit_seq


def stored(store, document_id, at="current"):
    found = store.document(DocumentId(document_id), at)
    return None if found is None else found.to_tree()


def record_of(store, kind, conversation=PARENT, at="current"):
    found = store.find_document(
        DocumentAddress(
            {
                "kind": kind,
                "scope": {"kind": "conversation", "conversationId": conversation},
            }
        ),
        at,
    )
    return None if found is None else found.to_tree()


def writes_since(r, start):
    return [write.to_tree() for batch in r.store.commits[start:] for write in batch]


def every_third(_value, _ops, info):
    return info.deltas_since_base >= 2


def by_value(value, _ops, _info):
    return value.thaw()["count"] % 4 == 0


POLICIES = {
    "never": never,
    "always": lambda *_: True,
    "every-third": every_third,
    "by-value": by_value,
}


def plan_for(seed):
    """A seeded commit plan with two version transitions."""
    rng = random.Random(seed)
    plan = ["create"]
    for step in range(1, 40):
        if step in (13, 27):
            plan.append(rng.choice(["touch", "edit"]) + "-upgrade")
        else:
            plan.append(rng.choice(["edit", "edit", "edit", "root", "none", "unload"]))
    return plan


def migrated(state, version):
    """The tracked stored value as a token of ``version`` reads it."""
    if state["version"] == version:
        return state["value"]
    return upgrade(state["value"], state["version"], version)


def change_for(token, action, edit, index):
    """The transaction body of one planned commit."""

    async def change(tx):
        if action == "none":
            return
        draft = await tx.doc(token, conversation_id=PARENT)
        if edit is not None:
            if action == "root":
                # A reserved root key makes the tracker replace the root.
                draft["__proto__"] = {"step": index}
            draft["count"] = edit

    return change


class Tracked:
    """The document's stored state the test expects after each commit."""

    def __init__(self):
        self.state = {}

    def apply(self, action, writes, version, edit, index, decisions):
        if action == "create":
            self.created(writes)
        elif action == "none":
            assert writes == []
        elif action.endswith("-upgrade"):
            self.upgraded(writes, version, edit)
        else:
            root = {"step": index} if action == "root" else None
            self.edited(writes, edit, root, decisions[-1])

    def created(self, writes):
        (write,) = writes
        assert write["type"] == "document.create"
        self.state = {
            "id": write["record"]["id"],
            "value": write["content"]["value"],
            "version": 1,
            "deltas": 0,
        }

    def upgraded(self, writes, version, edit):
        # A version transition is a base at the token's version.
        (write,) = writes
        value = upgrade(self.state["value"], self.state["version"], version)
        if edit is not None:
            value = {**value, "count": edit}
        assert write["content"] == {"kind": "base", "version": version, "value": value}
        self.state.update(value=value, version=version, deltas=0)

    def edited(self, writes, count, root, decided):
        (write,) = writes
        value = {**self.state["value"], "count": count}
        if root is not None:
            value["__proto__"] = root
        if decided:
            assert write["content"]["kind"] == "base"
            assert write["content"]["value"] == value
            self.state.update(value=value, deltas=0)
            return
        assert write["content"]["kind"] == "delta"
        if root is not None:
            assert write["content"]["ops"][0][0] == "r"
        self.state.update(value=value, deltas=self.state["deltas"] + 1)


async def read_three_ways(r, token, at, then, *, now=True):
    """Storage at the entry's seq, the as-of read and (``now``) the current
    snapshot all show ``then`` as ``token`` reads it."""
    raw = stored(r.inner, then["id"], commit_seq(r.inner, at))
    assert raw is not None
    assert (raw["value"], raw["version"], raw["deltasSinceBase"]) == (
        then["value"],
        then["version"],
        then["deltas"],
    )
    expected = migrated(then, token.version)
    found = await as_of(r, token, at)
    assert found.value.thaw() == expected
    assert (found.version, found.stored_version) == (token.version, then["version"])
    assert found.deltas_since_base == then["deltas"]
    if now:
        snapshot = await current(r, token)
        assert snapshot.value.thaw() == expected
        assert snapshot.stored_version == then["version"]


@BACKENDS
@pytest.mark.parametrize("policy", sorted(POLICIES))
def test_every_commit_reads_back_the_same_value_three_ways(rig, policy):
    """A seeded run of edits, root replacements, untouched entries, unloads,
    migration-only and edited version transitions: after every commit the
    Session's current snapshot, its as-of read of the commit's entry and
    Storage at the commit seq agree with the tracked value, version and
    deltas since base; a version transition never consults the predicate.
    At the end every entry reads back again with every token that can read
    it."""
    r = rig
    decisions: list[bool] = []

    def recorded(value, ops, info):
        decisions.append(bool(POLICIES[policy](value, ops, info)))
        return decisions[-1]

    kind = f"invariants.equivalence.{policy}"
    tokens = {v: rewindable(kind, v, policy=recorded) for v in (1, 2, 3)}
    tracked = Tracked()
    history: list[tuple[int, dict]] = []

    async def step(index, action, version, count):
        """One commit; returns the edit count it wrote, or ``None``."""
        token = tokens[version]
        edit = None if action in ("none", "create", "touch-upgrade") else count + 1

        before, asked = len(r.store.commits), len(decisions)
        at = await entry(r, change_for(token, action, edit, index))
        writes = [
            w for w in writes_since(r, before) if w["type"].startswith("document.")
        ]
        asks = 1 if action in ("edit", "root") else 0
        assert len(decisions) == asked + asks
        tracked.apply(action, writes, version, edit, index, decisions)
        history.append((at, dict(tracked.state)))
        await read_three_ways(r, token, at, tracked.state)
        return edit

    async def run():
        version, count = 1, 0
        for index, action in enumerate(plan_for(f"de27d-{policy}")):
            if action == "unload":
                await unload(r)
                action = "none"
            if action.endswith("-upgrade"):
                version += 1
            edit = await step(index, action, version, count)
            count = count if edit is None else edit

        # Every entry reads back again with each token that can read it,
        # after the cache was dropped; the stored history is unchanged.
        await unload(r)
        for at, then in history:
            for readable in range(then["version"], 4):
                await read_three_ways(r, tokens[readable], at, then, now=False)
        assert r.session.failure is None

    r.mode.run(run)


@BACKENDS
def test_older_tokens_read_history_written_before_the_transition(rig):
    """An as-of read follows the version stored at the entry, not the
    current one: the old token reads its entries and refuses later ones."""
    r = rig
    V1 = rewindable("invariants.older")
    V2 = rewindable("invariants.older", 2)

    async def edit(token, n):
        async def change(tx):
            (await tx.doc(token, conversation_id=PARENT))["count"] = n

        return change

    async def run():
        first = await entry(r, await edit(V1, 1))
        second = await entry(r, await edit(V1, 2))
        upgraded = await entry(r, await edit(V2, 3))
        assert (await as_of(r, V1, first)).value.thaw() == {"count": 1}
        assert (await as_of(r, V1, second)).value.thaw() == {"count": 2}
        with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
            await as_of(r, V1, upgraded)
        with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
            await current(r, V1)
        assert (await as_of(r, V2, first)).value.thaw() == {"count": 1, "steps": [2]}
        assert (await as_of(r, V2, upgraded)).value.thaw() == {
            "count": 3,
            "steps": [2],
        }
        assert r.session.failure is None

    r.mode.run(run)


@BACKENDS
def test_a_failed_migration_stores_nothing_and_fails_only_the_call(rig):
    """A raising migration refuses the current read, the transaction and the
    as-of reads it would serve; nothing is stored, the history and the
    Session stay intact, and a working migration later writes its base."""
    r = rig
    V1 = rewindable("invariants.failed")
    calls = []

    def picky(old, from_version):
        calls.append(old["count"])
        if old["count"] == 2:
            raise ValueError("cannot migrate two")
        return upgrade(old, from_version, 2)

    Picky = rewindable("invariants.failed", 2, migrate=picky)
    Good = rewindable("invariants.failed", 2)
    Other = rewindable("invariants.failed.other")

    async def edit(n):
        async def change(tx):
            (await tx.doc(V1, conversation_id=PARENT))["count"] = n

        return change

    async def run():
        entries = [await entry(r, await edit(n)) for n in (1, 2, 3, 2)]
        await unload(r)
        commits = len(r.store.commits)
        record = record_of(r.inner, "invariants.failed")
        raws = [
            stored(r.inner, record["id"], commit_seq(r.inner, at)) for at in entries
        ]

        with pytest.raises(ValueError, match="cannot migrate two"):
            await current(r, Picky)

        async def touch(tx):
            await tx.doc(Picky, conversation_id=PARENT)

        async def touch_and_other(tx):
            (await tx.doc(Other, conversation_id=PARENT))["count"] = 5
            await tx.doc(Picky, conversation_id=PARENT)

        with pytest.raises(ValueError, match="cannot migrate two"):
            await commit(r, touch)
        with pytest.raises(ValueError, match="cannot migrate two"):
            await commit(r, touch_and_other)
        assert len(r.store.commits) == commits
        assert record_of(r.inner, "invariants.failed.other") is None

        # As-of reads fail exactly where the migration fails.
        assert (await as_of(r, Picky, entries[0])).value.thaw() == {
            "count": 1,
            "steps": [2],
        }
        with pytest.raises(ValueError, match="cannot migrate two"):
            await as_of(r, Picky, entries[1])
        assert (await as_of(r, Picky, entries[2])).value.thaw() == {
            "count": 3,
            "steps": [2],
        }
        with pytest.raises(ValueError, match="cannot migrate two"):
            await as_of(r, Picky, entries[3])
        assert r.session.failure is None
        assert r.reports == []
        assert len(r.store.commits) == commits

        # Nothing changed: the old token reads every point as stored.
        assert [
            stored(r.inner, record["id"], commit_seq(r.inner, at)) for at in entries
        ] == raws
        assert [(await as_of(r, V1, at)).value.thaw()["count"] for at in entries] == [
            1,
            2,
            3,
            2,
        ]
        assert (await current(r, V1)).value.thaw() == {"count": 2}

        async def migrate_good(tx):
            await tx.doc(Good, conversation_id=PARENT)

        upgraded = await entry(r, migrate_good)
        (write,) = [
            w for w in writes_since(r, commits) if w["type"].startswith("document.")
        ]
        assert write["content"] == {
            "kind": "base",
            "version": 2,
            "value": {"count": 2, "steps": [2]},
        }
        assert (await as_of(r, Good, upgraded)).stored_version == 2
        for at, n in zip(entries, (1, 2, 3, 2), strict=True):
            found = await as_of(r, Good, at)
            assert found.value.thaw() == {"count": n, "steps": [2]}
            assert found.stored_version == 1

    r.mode.run(run)


@BACKENDS
@pytest.mark.parametrize("retire", [False, True])
def test_a_migration_that_changes_no_value_still_writes_its_version_base(rig, retire):
    """A no-op migration (same value, newer version) writes a base at the
    new version on the first transaction that touches the document, without
    consulting the checkpoint predicate; the base reads back with zero
    deltas, earlier entries keep version 1, and a later untouched
    transaction writes nothing. Retired in the same transaction, the base
    comes before the retirement and the entry reads ``None``."""
    r = rig
    asked = []

    def predicate(*_):
        asked.append(True)
        return False

    V1 = rewindable("invariants.noop", policy=never)
    V2 = rewindable(
        "invariants.noop", 2, policy=predicate, migrate=lambda old, _v: dict(old)
    )

    async def edit(n):
        async def change(tx):
            (await tx.doc(V1, conversation_id=PARENT))["count"] = n

        return change

    async def touch(tx):
        await tx.doc(V2, conversation_id=PARENT)
        if retire:
            await tx.retire_doc(V2, conversation_id=PARENT)

    async def run():
        first = await entry(r, await edit(1))
        second = await entry(r, await edit(2))
        await unload(r)
        # The migration happens in memory: a current read writes nothing.
        commits = len(r.store.commits)
        assert (await current(r, V2)).value.thaw() == {"count": 2}
        assert len(r.store.commits) == commits

        based = await entry(r, touch)
        writes = [
            w for w in writes_since(r, commits) if w["type"].startswith("document.")
        ]
        assert writes[0]["type"] == "document.change"
        assert writes[0]["content"] == {
            "kind": "base",
            "version": 2,
            "value": {"count": 2},
        }
        assert [w["type"] for w in writes[1:]] == (
            ["document.retire"] if retire else []
        )
        assert asked == []
        record = record_of(r.inner, "invariants.noop", at=commit_seq(r.inner, second))
        seq = commit_seq(r.inner, based)
        if retire:
            assert await as_of(r, V2, based) is None
            assert stored(r.inner, record["id"], seq) is None
            assert stored(r.inner, record["id"], seq - 1)["version"] == 1
        else:
            found = await as_of(r, V2, based)
            assert (found.version, found.stored_version) == (2, 2)
            assert found.deltas_since_base == 0
            assert found.value.thaw() == {"count": 2}
            raw = stored(r.inner, record["id"], seq)
            assert (raw["version"], raw["deltasSinceBase"]) == (2, 0)
            with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
                await as_of(r, V1, based)

            # Touched again, the document is current: nothing to write.
            again = len(r.store.commits)

            async def touch_only(tx):
                await tx.doc(V2, conversation_id=PARENT)

            await commit(r, touch_only)
            assert len(r.store.commits) == again
            assert asked == []

        for at, n in ((first, 1), (second, 2)):
            old = await as_of(r, V2, at)
            assert old.value.thaw() == {"count": n}
            assert (old.version, old.stored_version) == (2, 1)
            assert (await as_of(r, V1, at)).value.thaw() == {"count": n}
        assert r.session.failure is None

    r.mode.run(run)


def points_of(store, doc_ids, seqs):
    """``(version, value)`` of each document at each seq, or ``None``."""
    found = {}
    for doc_id in doc_ids:
        points = [stored(store, doc_id, seq) for seq in seqs]
        found[doc_id] = [
            None if point is None else (point["version"], point["value"])
            for point in points
        ]
    return found


def unreadable_history(unknown_id, newer_id, seqs, retired_at=None):
    """The seeded history: created at ``seqs[0]``, changed at ``seqs[1]``
    and never written again, the newer one retired at ``retired_at``."""
    later = seqs[1:]
    return {
        unknown_id: [(4, {"opaque": 1})] + [(4, {"opaque": 2})] * len(later),
        newer_id: [(9, {"future": 1})]
        + [
            None if retired_at is not None and seq >= retired_at else (9, {"future": 2})
            for seq in later
        ],
    }


@BACKENDS
def test_unreadable_documents_survive_retirement_migration_and_forks(rig):
    """Documents no token can read (an unknown kind, a version newer than
    every token) keep their stored value and version at every point while
    the Session migrates, retires and forks around them; a fork copies them
    unchanged, and an older token can retire the newer one without reading
    it."""
    r = rig
    unknown_id, newer_id = r.inner.mint_id(), r.inner.mint_id()

    def create(doc_id, kind, version, value):
        return {
            "type": "document.create",
            "record": {
                "id": doc_id,
                "kind": kind,
                "scope": {"kind": "conversation", "conversationId": PARENT},
                "history": "rewindable",
                "fork": "asOf",
            },
            "content": {"kind": "base", "version": version, "value": value},
        }

    def delta(doc_id, version, ops):
        return {
            "type": "document.change",
            "id": doc_id,
            "content": {"kind": "delta", "version": version, "ops": ops},
        }

    created = seed(
        r.inner,
        create(unknown_id, "invariants.unknown", 4, {"opaque": 1}),
        create(newer_id, "invariants.newer", 9, {"future": 1}),
    )
    changed = seed(
        r.inner,
        delta(unknown_id, 4, [["s", ["opaque"], 2]]),
        delta(newer_id, 9, [["s", ["future"], 2]]),
    )
    Newer = rewindable("invariants.newer", 2)
    Known1 = rewindable("invariants.known")
    Known2 = rewindable("invariants.known", 2)

    async def known(tx):
        (await tx.doc(Known1, conversation_id=PARENT))["count"] = 1

    async def migrate(tx):
        (await tx.doc(Known2, conversation_id=PARENT))["count"] = 2

    ids = (unknown_id, newer_id)

    async def run():
        first = await entry(r, known)
        await unload(r)
        commits = len(r.store.commits)
        # A newer stored version refuses every read through an older token.
        with pytest.raises(RuntimeError, match="has newer version 9 than 2$"):
            await current(r, Newer)
        with pytest.raises(RuntimeError, match="has newer version 9 than 2$"):
            await as_of(r, Newer, first)
        assert len(r.store.commits) == commits

        migrated = await entry(r, migrate)
        writes = [
            w for w in writes_since(r, commits) if w["type"].startswith("document.")
        ]
        assert {w["id"] for w in writes if "id" in w} == {
            record_of(r.inner, "invariants.known")["id"]
        }
        seqs = [created, changed]
        seqs += [commit_seq(r.inner, at) for at in (first, migrated)]
        assert points_of(r.inner, ids, seqs) == unreadable_history(*ids, seqs)

        async def fork(tx):
            return (await tx.fork_conversation(PARENT, migrated, OWNERLESS)).id

        child = await commit(r, fork)
        for kind, version, value in (
            ("invariants.unknown", 4, {"opaque": 2}),
            ("invariants.newer", 9, {"future": 2}),
            ("invariants.known", 2, {"count": 2, "steps": [2]}),
        ):
            copy = record_of(r.inner, kind, child)
            assert copy is not None
            content = stored(r.inner, copy["id"])
            assert (content["version"], content["value"]) == (version, value)
            assert content["deltasSinceBase"] == 0
        seqs.append(record_of(r.inner, "invariants.unknown", child)["createdAt"])
        assert points_of(r.inner, ids, seqs) == unreadable_history(*ids, seqs)

        # An older token retires the newer document without reading it.
        async def retire(tx):
            await tx.retire_doc(Newer, conversation_id=PARENT)

        retired = await entry(r, retire)
        retired_seq = commit_seq(r.inner, retired)
        assert record_of(r.inner, "invariants.newer") is None
        assert stored(r.inner, newer_id, retired_seq) is None
        before = stored(r.inner, newer_id, retired_seq - 1)
        assert (before["version"], before["value"]) == (9, {"future": 2})
        seqs.append(retired_seq)
        assert points_of(r.inner, ids, seqs) == unreadable_history(
            *ids, seqs, retired_seq
        )
        assert record_of(r.inner, "invariants.unknown")["id"] == unknown_id
        # The Session never wrote the unreadable documents but to retire one.
        touched = [
            (w["type"], w.get("id"))
            for w in writes_since(r, 0)
            if w.get("id") in (unknown_id, newer_id)
            or w.get("record", {}).get("id") in (unknown_id, newer_id)
        ]
        assert touched == [("document.retire", newer_id)]
        # The child's copy is independent of the parent's retirement.
        copy = record_of(r.inner, "invariants.newer", child)
        assert stored(r.inner, copy["id"])["value"] == {"future": 2}
        with pytest.raises(RuntimeError, match="has newer version 9 than 2$"):
            await as_of(r, Newer, migrated)
        assert await as_of(r, Newer, retired) is None
        assert r.session.failure is None

    r.mode.run(run)


@BACKENDS
def test_a_child_reads_inherited_and_own_history_across_its_own_migration(rig):
    """After a fork, the child's own entries read its copy (stored at the
    parent's version at the fork entry), its inherited entries read the
    parent's history, and a version transition in the child writes the
    child's base without touching the parent; a migration failing inside the
    fork transaction refuses the fork and stores nothing."""
    r = rig
    V1 = rewindable("invariants.fork")
    V2 = rewindable("invariants.fork", 2)

    def broken(_old, _version):
        raise ValueError("migration broke")

    Broken = rewindable("invariants.fork", 2, migrate=broken)

    async def edit(token, n, conversation=PARENT):
        async def change(tx):
            (await tx.doc(token, conversation_id=conversation))["count"] = n

        return change

    async def run():
        first = await entry(r, await edit(V1, 1))
        forked_at = await entry(r, await edit(V1, 2))
        later = await entry(r, await edit(V1, 3))
        commits = len(r.store.commits)

        async def failing_fork(tx):
            child = await tx.fork_conversation(PARENT, forked_at, OWNERLESS)
            await tx.doc(Broken, conversation_id=child.id)

        with pytest.raises(ValueError, match="migration broke"):
            await commit(r, failing_fork)
        assert len(r.store.commits) == commits
        assert r.session.failure is None

        async def fork(tx):
            return (await tx.fork_conversation(PARENT, forked_at, OWNERLESS)).id

        child = await commit(r, fork)
        copy = record_of(r.inner, "invariants.fork", child)
        assert stored(r.inner, copy["id"])["version"] == 1
        own = await entry(r, None, child)
        assert (await as_of(r, V1, own, child)).value.thaw() == {"count": 2}

        upgraded = await entry(r, await edit(V2, 4, child), child)
        content = stored(r.inner, copy["id"], commit_seq(r.inner, upgraded, child))
        assert content["version"] == 2 and content["deltasSinceBase"] == 0
        assert content["value"] == {"count": 4, "steps": [2]}
        parent = stored(r.inner, record_of(r.inner, "invariants.fork")["id"])
        assert (parent["version"], parent["value"]) == (1, {"count": 3})

        for at, conversation, expected, version in (
            (first, child, {"count": 1}, 1),
            (forked_at, child, {"count": 2}, 1),
            (own, child, {"count": 2}, 1),
            (upgraded, child, {"count": 4, "steps": [2]}, 2),
            (later, PARENT, {"count": 3}, 1),
        ):
            found = await as_of(r, V2, at, conversation)
            assert found.stored_version == version
            migrated = expected if version == 2 else upgrade(expected, 1, 2)
            assert found.value.thaw() == migrated
        with pytest.raises(RuntimeError, match="is not visible"):
            await as_of(r, V2, later, child)
        with pytest.raises(RuntimeError, match="has newer version 2 than 1$"):
            await as_of(r, V1, upgraded, child)
        assert (await as_of(r, V1, later)).value.thaw() == {"count": 3}
        assert r.session.failure is None

    r.mode.run(run)


_CHILD = """
import os, signal, sys, threading
sys.path.insert(0, sys.argv[1])
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
store = open_sqlite_storage(sys.argv[2], mode="open")
def stop(connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay in the hook until the kernel delivers the signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")
setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
V2 = define_doc("invariants.cut", 2, "conversation", lambda: {"count": 0},
                "rewindable", "asOf", checkpoint_when=lambda *_: False,
                migrate=lambda old, _v: {**old, "steps": [2]})
session = Session(store)
def body(tx):
    at = tx.append_entry(7, {"kind": "note"}).id
    tx.doc(V2, conversation_id=7)
    return at
session.commit(body)
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_around_a_migration_base_keeps_the_history(tmp_path, cut):
    """SQLite: a Session killed before ``COMMIT`` of its migration base
    leaves the version 1 history and no entry, and the next Session writes
    the base; killed after it, the base and its entry are there. Every
    earlier entry reads back unchanged in both."""
    path = str(tmp_path / "cut.sqlite")
    V1 = rewindable("invariants.cut")
    V2 = rewindable("invariants.cut", 2)
    storage = open_sqlite_storage(path, mode="create")
    commit_writes(
        storage, (StorageWrite({"type": "conversation", "value": {"id": PARENT}}),)
    )
    entries = {}
    with closing(Session(storage)) as session:
        for n in (1, 2, 3):

            def body(tx, n=n):
                at = tx.append_entry(PARENT, {"kind": "note"}).id
                tx.doc(V1, conversation_id=PARENT)["count"] = n
                return at

            entries[session.commit(body)] = n
    tests = Path(__file__).resolve().parent
    result = subprocess.run(
        [sys.executable, "-I", "-c", _CHILD, str(tests.parents[1] / "src"), path, cut],
        timeout=30,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    storage = open_sqlite_storage(path, mode="open")
    with closing(Session(storage)) as session:
        record = record_of(storage, "invariants.cut")
        content = stored(storage, record["id"])
        page = storage.scan_entries(EntryQuery({"conversationId": PARENT}), 10)
        # Entries scan newest first.
        listed = sorted(item.id for item in page.items)
        if cut == "before":
            assert listed == list(entries)
            assert (content["version"], content["value"]) == (1, {"count": 3})

            def upgrade_base(tx):
                at = tx.append_entry(PARENT, {"kind": "note"}).id
                tx.doc(V2, conversation_id=PARENT)
                return at

            upgraded = session.commit(upgrade_base)
        else:
            assert listed[:-1] == list(entries)
            assert (content["version"], content["deltasSinceBase"]) == (2, 0)
            upgraded = listed[-1]
        found = session.snapshot_as_of(V2, conversation_id=PARENT, at=upgraded)
        assert found.value.thaw() == {"count": 3, "steps": [2]}
        assert found.stored_version == 2
        for at, n in entries.items():
            assert session.snapshot_as_of(
                V1, conversation_id=PARENT, at=at
            ).value.thaw() == {"count": n}
            old = session.snapshot_as_of(V2, conversation_id=PARENT, at=at)
            assert (old.value.thaw(), old.stored_version) == (
                {"count": n, "steps": [2]},
                1,
            )
