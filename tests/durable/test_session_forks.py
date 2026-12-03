"""DE27c: Session conversation forks (Pi 1.5 ``forkConversation``).

Ported from Pi durable 1.5.0 ``session-forks.test.ts`` over Memory, SQLite
and the SQLite store reopened after every commit, sync and async; plus native
argument, definition-free copy, typed-access and reopened-Session checks.
"""

from __future__ import annotations

from contextlib import closing

import pytest
from storage_contract_cases import backend as backend
from test_session_documents import commit, seed, snapshot
from test_session_documents import mode as mode
from test_session_documents import rig as rig

from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.documents import define_doc, define_doc_family
from pipy_harness.native.durable.records import ConversationId, DocumentId
from pipy_harness.native.durable.session import SessionFailed
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import (
    DocumentAddress,
    EntryQuery,
    StorageRequestError,
    StorageWrite,
    commit_writes,
)
from pipy_harness.native.durable.tx import (
    DocumentChanged,
    DocumentCommitChange,
    DocumentCopied,
    DocumentRetired,
    ReadAfterWrite,
)

BACKENDS = pytest.mark.parametrize(
    "backend", ["memory", "sqlite", "reopen"], indirect=True
)

PARENT = 7
TASK = 20
OWNERLESS = {"kind": "ownerless"}


def never(*_):
    return False


def conv_doc(kind, history, fork, initial, *, version=1, migrate=None, policy=never):
    return define_doc(
        kind,
        version,
        "conversation",
        initial,
        history,
        fork,
        checkpoint_when=policy,
        migrate=migrate,
    )


def conv_family(kind, history, fork):
    return define_doc_family(
        kind,
        1,
        "conversation",
        lambda seed: {"value": seed},
        history,
        fork,
        checkpoint_when=never,
    )


def as_of_doc(kind, initial="initial"):
    return conv_doc(kind, "rewindable", "asOf", lambda: {"value": initial})


def current_doc(kind, initial="initial"):
    return conv_doc(kind, "latest", "current", lambda: {"value": initial})


async def value(r, spec, conversation, **options):
    found = await snapshot(r, spec, conversation_id=conversation, **options)
    return None if found is None else found.value.thaw()


async def fork(r, parent, at, ownership=OWNERLESS):
    async def body(tx):
        return await tx.fork_conversation(parent, at, ownership)

    return await commit(r, body)


async def entry(r, change=None, conversation=PARENT, kind="note"):
    """Append an entry and run ``change`` in one commit; the entry's ID."""

    async def body(tx):
        appended = await tx.append_entry(conversation, {"kind": kind})
        if change is not None:
            await change(tx)
        return appended.id

    return await commit(r, body)


def writes_since(r, start):
    """The writes of every batch Storage got since ``start``."""
    return [write.to_tree() for batch in r.store.commits[start:] for write in batch]


def copies(writes):
    return [write for write in writes if write["type"] == "document.copy"]


def document_changes(publication):
    return [c for c in publication.changes if isinstance(c, DocumentCommitChange)]


def find(r, kind, conversation, key=None):
    address = {
        "kind": kind,
        "scope": {"kind": "conversation", "conversationId": conversation},
    }
    if key is not None:
        address["key"] = key
    return r.inner.find_document(DocumentAddress(address))


@BACKENDS
def test_copies_as_of_and_current_bases_and_leaves_initial_documents_absent(rig):
    """Pi: "copies as-of and current singleton and family bases while leaving
    initial documents absent"."""
    r = rig
    AsOf = as_of_doc("fork.policies.as-of", "as-initial")
    Current = current_doc("fork.policies.current", "current-initial")
    Initial = conv_doc(
        "fork.policies.initial", "latest", "initial", lambda: {"value": "fresh"}
    )
    AsOfFamily = conv_family("fork.policies.as-of-family", "rewindable", "asOf")
    CurrentFamily = conv_family("fork.policies.current-family", "latest", "current")

    async def at_fork(tx):
        (await tx.doc(AsOf, conversation_id=PARENT))["value"] = "as-at-fork"
        (await tx.doc(Current, conversation_id=PARENT))["value"] = "current-at-fork"
        (await tx.doc(Initial, conversation_id=PARENT))["value"] = "parent-only"
        for key, text in (("a", "family-as-a"), ("b", "family-as-b")):
            member = await tx.doc(
                AsOfFamily, conversation_id=PARENT, key=key, seed="unused"
            )
            member["value"] = text
        member = await tx.doc(
            CurrentFamily, conversation_id=PARENT, key="a", seed="unused"
        )
        member["value"] = "family-current-a"

    async def after_fork(tx):
        (await tx.doc(AsOf, conversation_id=PARENT))["value"] = "as-after-fork"
        current = await tx.doc(Current, conversation_id=PARENT)
        current["value"] = "current-when-copied"
        member = await tx.doc(
            AsOfFamily, conversation_id=PARENT, key="a", seed="unused"
        )
        member["value"] = "family-as-after"
        member = await tx.doc(
            CurrentFamily, conversation_id=PARENT, key="a", seed="unused"
        )
        member["value"] = "family-current-when-copied"

    async def run():
        fork_at = await entry(r, at_fork, kind="fork-point")
        await commit(r, after_fork)
        reads, start = r.store.count("document"), len(r.store.commits)
        child = await fork(r, PARENT, fork_at)
        assert r.store.count("document") == reads
        assert child.to_tree() == {
            "id": child.id,
            "parent": {"conversationId": PARENT, "at": fork_at},
        }

        assert await value(r, AsOf, child.id) == {"value": "as-at-fork"}
        assert await value(r, Current, child.id) == {"value": "current-when-copied"}
        assert await value(r, Initial, child.id) is None
        assert await value(r, AsOfFamily, child.id, key="a") == {"value": "family-as-a"}
        assert await value(r, AsOfFamily, child.id, key="b") == {"value": "family-as-b"}
        assert await value(r, CurrentFamily, child.id, key="a") == {
            "value": "family-current-when-copied"
        }

        written = copies(writes_since(r, start))
        assert len(written) == 5
        assert all(
            write["record"]["scope"]
            == {"kind": "conversation", "conversationId": child.id}
            for write in written
        )
        publication = r.publications[-1]
        copied = [c for c in document_changes(publication) if type(c) is DocumentCopied]
        assert len(copied) == 5
        assert all(c.kind == "copy" for c in copied)
        for change in copied:
            tree = change.record.to_tree()
            assert tree["createdAt"] == publication.seq
            assert change.conversation_id == child.id
            write = next(w for w in written if w["record"]["id"] == tree["id"])
            assert change.source == write["source"]
            assert tree == {**write["record"], "createdAt": publication.seq}

        parent_record = find(r, AsOf.kind, PARENT)
        child_record = find(r, AsOf.kind, child.id)
        assert child_record.id != parent_record.id

        async def child_write(tx):
            (await tx.doc(AsOf, conversation_id=child.id))["value"] = (
                "child-independent"
            )

        await commit(r, child_write)
        assert await value(r, AsOf, PARENT) == {"value": "as-after-fork"}
        assert await value(r, AsOf, child.id) == {"value": "child-independent"}

        async def child_initial(tx):
            (await tx.doc(Initial, conversation_id=child.id))["value"] = "child-created"

        await commit(r, child_initial)
        assert await value(r, Initial, child.id) == {"value": "child-created"}

    r.mode.run(run)


@BACKENDS
def test_uses_final_state_of_the_fork_entry_commit_without_later_entries(rig):
    """Pi: "uses final document state from the fork entry commit while
    excluding later same-commit entries"."""
    r = rig
    Doc = as_of_doc("fork.same-commit")
    ids = {}

    async def body(tx):
        ids["at"] = (await tx.append_entry(PARENT, {"kind": "included"})).id
        (await tx.doc(Doc, conversation_id=PARENT))["value"] = "final-state-of-commit"
        ids["excluded"] = (await tx.append_entry(PARENT, {"kind": "excluded"})).id

    async def scan(tx):
        page = await tx.scan_entries(EntryQuery({"conversationId": child.id}), 10)
        return [item.id for item in page.items]

    async def run():
        nonlocal child
        await commit(r, body)
        child = await fork(r, PARENT, ids["at"])
        assert await value(r, Doc, child.id) == {"value": "final-state-of-commit"}
        visible = await commit(r, scan)
        assert ids["at"] in visible and ids["excluded"] not in visible

    child = None
    r.mode.run(run)


@BACKENDS
def test_as_of_copies_follow_the_entry_owner_and_current_copies_the_parent(rig):
    """Pi: "selects the entry-owning ancestor for as-of copies and the
    immediate parent for current copies"."""
    r = rig
    AsOf = as_of_doc("fork.ancestry.as-of")
    Current = current_doc("fork.ancestry.current")

    def setter(conversation, as_of, current):
        async def change(tx):
            (await tx.doc(AsOf, conversation_id=conversation))["value"] = as_of
            (await tx.doc(Current, conversation_id=conversation))["value"] = current

        return change

    async def run():
        inherited = await entry(r, setter(PARENT, "root-at-entry", "root-current"))
        parent = await fork(r, PARENT, inherited)
        own = await entry(
            r,
            setter(parent.id, "parent-at-own-entry", "parent-current"),
            conversation=parent.id,
        )
        inherited_fork = await fork(r, parent.id, inherited)
        assert await value(r, AsOf, inherited_fork.id) == {"value": "root-at-entry"}
        assert await value(r, Current, inherited_fork.id) == {"value": "parent-current"}
        own_fork = await fork(r, parent.id, own)
        assert await value(r, AsOf, own_fork.id) == {"value": "parent-at-own-entry"}
        assert await value(r, Current, own_fork.id) == {"value": "parent-current"}

    r.mode.run(run)


@BACKENDS
def test_copies_the_stored_value_and_version_without_migrating(rig):
    """Pi: "copies the stored value and version without consulting migration
    definitions or migrated caches"."""
    r = rig
    V1 = conv_doc("fork.stored-version", "rewindable", "asOf", lambda: {"count": 1})
    migrations = []

    def migrate(old, from_version):
        assert from_version == 1
        migrations.append(from_version)
        return {"count": old["count"], "migrated": True}

    V3 = conv_doc(
        "fork.stored-version",
        "rewindable",
        "asOf",
        lambda: {"count": 0, "migrated": False},
        version=3,
        migrate=migrate,
    )

    async def touch(tx):
        await tx.doc(V1, conversation_id=PARENT)

    async def run():
        at = await entry(r, touch)
        if r.mode.sync:
            r.session.unload_documents()
        else:
            await r.session.aunload_documents()
        assert await value(r, V3, PARENT) == {"count": 1, "migrated": True}
        assert len(migrations) == 1
        child = await fork(r, PARENT, at)
        assert len(migrations) == 1
        record = find(r, V1.kind, child.id)
        stored = r.inner.document(DocumentId(record.id)).to_tree()
        assert stored["version"] == 1 and stored["value"] == {"count": 1}
        assert await value(r, V3, child.id) == {"count": 1, "migrated": True}
        assert len(migrations) == 2

    r.mode.run(run)


@BACKENDS
def test_coalesces_a_typed_migration_and_override_into_the_copied_creation_base(rig):
    """Pi: "coalesces a typed migration and override into the copied creation
    base"."""
    r = rig
    V1 = conv_doc("fork.override", "rewindable", "asOf", lambda: {"count": 2})
    checkpoints = []

    def policy(*_):
        checkpoints.append(1)
        return False

    V2 = conv_doc(
        "fork.override",
        "rewindable",
        "asOf",
        lambda: {"count": 0, "migrated": False},
        version=2,
        migrate=lambda old, _v: {"count": old["count"], "migrated": True},
        policy=policy,
    )

    async def touch(tx):
        await tx.doc(V1, conversation_id=PARENT)

    async def body(tx):
        created = await tx.fork_conversation(PARENT, at, OWNERLESS)
        (await tx.doc(V2, conversation_id=created.id))["count"] = 9
        return created

    async def run():
        nonlocal at
        at = await entry(r, touch)
        reads, start = r.store.count("document"), len(r.store.commits)
        child = await commit(r, body)
        assert r.store.count("document") == reads + 1
        written = writes_since(r, start)
        assert copies(written) == []
        creates = [w for w in written if w["type"] == "document.create"]
        assert len(creates) == 1
        assert creates[0]["content"] == {
            "version": 2,
            "kind": "base",
            "value": {"count": 9, "migrated": True},
        }
        assert checkpoints == []
        changes = document_changes(r.publications[-1])
        assert [type(c) for c in changes] == [DocumentChanged]
        assert changes[0].version == 2 and changes[0].conversation_id == child.id
        assert await value(r, V2, child.id) == {"count": 9, "migrated": True}
        parent = find(r, V1.kind, PARENT)
        assert r.inner.document(DocumentId(parent.id)).to_tree()["version"] == 1

    at = 0
    r.mode.run(run)


@BACKENDS
def test_copies_the_incarnation_alive_at_the_fork_point(rig):
    """Pi: "copies the incarnation alive at the fork point across retirement
    and recreation"."""
    r = rig
    Doc = as_of_doc("fork.incarnations")

    def set_to(text):
        async def change(tx):
            (await tx.doc(Doc, conversation_id=PARENT))["value"] = text

        return change

    async def retire(tx):
        await tx.retire_doc(Doc, conversation_id=PARENT)

    async def run():
        old_at = await entry(r, set_to("old"))
        retired_at = await entry(r, retire)
        new_at = await entry(r, set_to("new"))
        old_child = await fork(r, PARENT, old_at)
        empty_child = await fork(r, PARENT, retired_at)
        new_child = await fork(r, PARENT, new_at)
        assert await value(r, Doc, old_child.id) == {"value": "old"}
        assert await value(r, Doc, empty_child.id) is None
        assert await value(r, Doc, new_child.id) == {"value": "new"}

    r.mode.run(run)


@BACKENDS
def test_refuses_an_invisible_fork_point_before_admission(rig):
    """Pi: "rejects invisible fork points before admission and remains
    usable"."""
    r = rig
    ids = {}

    async def body(tx):
        ids["visible"] = (await tx.append_entry(PARENT, {"kind": "visible"})).id
        ids["hidden"] = (await tx.append_entry(PARENT, {"kind": "hidden"})).id

    async def independent(tx):
        return await tx.create_conversation(OWNERLESS)

    async def run():
        await commit(r, body)
        parent = await fork(r, PARENT, ids["visible"])
        commits, published = len(r.store.commits), len(r.publications)
        hidden = ids["hidden"]
        with pytest.raises(RuntimeError, match=f"Entry {hidden} is not visible"):
            await fork(r, parent.id, hidden)
        with pytest.raises(RuntimeError, match="Entry 0 is not visible"):
            await fork(r, parent.id, 0)
        assert len(r.store.commits) == commits
        assert len(r.publications) == published
        created = await commit(r, independent)
        assert r.inner.conversation(ConversationId(created.id)) == created

    r.mode.run(run)


@BACKENDS
def test_refuses_duplicate_selections_for_one_child_address(rig):
    """Pi: "rejects duplicate as-of and current selections for one child
    address before admission"."""
    r = rig
    AsOf = as_of_doc("fork.duplicate-policy", "as-of")
    Current = current_doc("fork.duplicate-policy", "current")

    async def touch(tx):
        await tx.doc(AsOf, conversation_id=PARENT)

    async def retire(tx):
        await tx.retire_doc(AsOf, conversation_id=PARENT)

    async def current(tx):
        await tx.doc(Current, conversation_id=PARENT)

    async def independent(tx):
        return await tx.create_conversation(OWNERLESS)

    async def run():
        old_at = await entry(r, touch)
        await commit(r, retire)
        await commit(r, current)
        commits = len(r.store.commits)
        with pytest.raises(
            RuntimeError, match="Fork selects multiple source documents for "
        ):
            await fork(r, PARENT, old_at)
        assert len(r.store.commits) == commits
        created = await commit(r, independent)
        assert r.inner.conversation(ConversationId(created.id)) == created

    r.mode.run(run)


@BACKENDS
def test_refuses_source_writes_in_the_fork_transaction(rig):
    """Pi: "rejects current and as-of source writes in the fork transaction"."""
    r = rig
    Current = current_doc("fork.same-transaction-current", "committed")
    AsOf = as_of_doc("fork.same-transaction-as-of", "committed")
    CurrentNew = current_doc("fork.same-transaction-new")

    async def touch(tx):
        await tx.doc(Current, conversation_id=PARENT)
        await tx.doc(AsOf, conversation_id=PARENT)

    def body(spec, text, *, before):
        async def run(tx):
            if before:
                (await tx.doc(spec, conversation_id=PARENT))["value"] = text
            await tx.fork_conversation(PARENT, at, OWNERLESS)
            if not before:
                (await tx.doc(spec, conversation_id=PARENT))["value"] = text

        return run

    async def run():
        nonlocal at
        at = await entry(r, touch)
        commits = len(r.store.commits)
        source = "Cannot change fork source document .* in the fork transaction"
        for spec, text, before in (
            (Current, "before-fork", True),
            (Current, "after-fork", False),
            (AsOf, "as-of-write", True),
        ):
            with pytest.raises(RuntimeError, match=source):
                await commit(r, body(spec, text, before=before))
        with pytest.raises(
            RuntimeError,
            match=f"Cannot fork conversation {PARENT} while changing its "
            "current-policy documents",
        ):
            await commit(r, body(CurrentNew, "created", before=False))
        assert len(r.store.commits) == commits
        assert await value(r, Current, PARENT) == {"value": "committed"}
        child = await fork(r, PARENT, at)
        assert await value(r, Current, child.id) == {"value": "committed"}

    at = 0
    r.mode.run(run)


@BACKENDS
def test_rolls_every_copied_base_back_when_later_assembly_fails(rig):
    """Pi: "rolls every copied base back when later pre-admission assembly
    fails"."""
    r = rig
    Copied = as_of_doc("fork.rollback.copied", "copied")
    fail = [True]

    def failing(*_):
        if fail[0]:
            raise RuntimeError("checkpoint failed")
        return False

    Failure = define_doc(
        "fork.rollback.failure",
        1,
        "session",
        lambda: {"count": 0},
        checkpoint_when=failing,
    )
    child = {}

    async def touch(tx):
        await tx.doc(Copied, conversation_id=PARENT)
        await tx.doc(Failure)

    async def body(tx):
        child["id"] = (await tx.fork_conversation(PARENT, at, OWNERLESS)).id
        (await tx.doc(Failure))["count"] = 1

    async def bump(tx):
        (await tx.doc(Failure))["count"] = 2

    async def run():
        nonlocal at
        at = await entry(r, touch)
        commits, published = len(r.store.commits), len(r.publications)
        with pytest.raises(RuntimeError, match="checkpoint failed"):
            await commit(r, body)
        assert len(r.store.commits) == commits
        assert len(r.publications) == published
        assert r.inner.conversation(ConversationId(child["id"])) is None
        fail[0] = False
        await commit(r, bump)
        found = await snapshot(r, Failure)
        assert found.value.thaw() == {"count": 2}
        assert await value(r, Copied, PARENT) == {"value": "copied"}

    at = 0
    r.mode.run(run)


@BACKENDS
def test_a_refused_fork_commit_fails_the_session_and_leaves_no_effect(rig):
    """Pi: "fails the Session on a rejected fork commit, which leaves no
    effect"."""
    r = rig
    Doc = as_of_doc("fork.storage-rejected", "source")
    rejection = RuntimeError("copy rejected")
    child = {}

    async def touch(tx):
        await tx.doc(Doc, conversation_id=PARENT)

    async def body(tx):
        child["id"] = (await tx.fork_conversation(PARENT, at, OWNERLESS)).id

    async def independent(tx):
        return await tx.create_conversation(OWNERLESS)

    async def run():
        nonlocal at
        at = await entry(r, touch)
        start = len(r.store.commits)
        r.store.fault("commit", rejection)
        with pytest.raises(RuntimeError) as raised:
            await commit(r, body)
        assert raised.value is rejection
        with pytest.raises(SessionFailed) as failed:
            await commit(r, independent)
        assert failed.value.__cause__ is rejection
        end = (
            r.session.wait_closed(timeout=10)
            if r.mode.sync
            else await r.session.await_closed()
        )
        assert end.kind == "failed" and end.error is rejection
        # Storage refused the whole batch: the child and its copies are absent.
        assert child["id"] and writes_since(r, start) == []

    at = 0
    r.mode.run(run)


@BACKENDS
def test_retires_a_copy_and_recreates_the_address_in_the_fork_transaction(rig):
    """Pi: "retires a copied document and can recreate the address in the fork
    transaction"."""
    r = rig
    Doc = as_of_doc("fork.retire-recreate", "fresh")

    async def touch(tx):
        (await tx.doc(Doc, conversation_id=PARENT))["value"] = "copied"

    async def body(tx):
        created = await tx.fork_conversation(PARENT, at, OWNERLESS)
        await tx.retire_doc(Doc, conversation_id=created.id)
        (await tx.doc(Doc, conversation_id=created.id))["value"] = "replacement"
        return created

    async def run():
        nonlocal at
        at = await entry(r, touch)
        start = len(r.store.commits)
        child = await commit(r, body)
        written = writes_since(r, start)
        kinds = [w["type"] for w in written if w["type"].startswith("document")]
        assert sorted(kinds) == ["document.copy", "document.create", "document.retire"]
        copy = copies(written)[0]
        retire = next(w for w in written if w["type"] == "document.retire")
        assert retire["id"] == copy["record"]["id"]
        changes = document_changes(r.publications[-1])
        assert [type(c) for c in changes] == [DocumentRetired, DocumentChanged]
        retired = changes[0].record.to_tree()
        assert retired["createdAt"] == retired["retiredAt"] == r.publications[-1].seq
        assert await value(r, Doc, child.id) == {"value": "replacement"}

    at = 0
    r.mode.run(run)


@BACKENDS
def test_copies_only_conversation_documents(rig):
    """Pi: "copies only conversation documents, leaving Session and task
    documents in their original scopes"."""
    r = rig
    Copied = current_doc("fork.scope.conversation", "conversation")
    SessionOnly = define_doc(
        "fork.scope.session",
        1,
        "session",
        lambda: {"value": "session"},
        checkpoint_when=never,
    )
    TaskOnly = define_doc(
        "fork.scope.task",
        1,
        "task",
        lambda: {"value": "task"},
        checkpoint_when=never,
    )

    async def touch(tx):
        await tx.doc(Copied, conversation_id=PARENT)
        await tx.doc(SessionOnly)
        await tx.doc(TaskOnly, task_id=TASK)

    async def run():
        at = await entry(r, touch)
        start = len(r.store.commits)
        child = await fork(r, PARENT, at)
        written = copies(writes_since(r, start))
        assert [w["record"]["kind"] for w in written] == [Copied.kind]
        changes = document_changes(r.publications[-1])
        assert [c.record.to_tree()["kind"] for c in changes] == [Copied.kind]
        assert await value(r, Copied, child.id) == {"value": "conversation"}
        assert (await snapshot(r, SessionOnly)).value.thaw() == {"value": "session"}
        found = await snapshot(r, TaskOnly, task_id=TASK)
        assert found.value.thaw() == {"value": "task"}

    r.mode.run(run)


@BACKENDS
def test_copies_every_family_member_across_scan_pages(rig):
    """Pi: "copies every family member across storage scan pages"."""
    r = rig
    Family = define_doc_family(
        "fork.pagination",
        1,
        "conversation",
        lambda seed: {"value": seed},
        "latest",
        "current",
        checkpoint_when=never,
    )

    async def members(tx):
        for index in range(260):
            await tx.doc(
                Family, conversation_id=PARENT, key=f"member-{index}", seed=index
            )

    async def run():
        at = await entry(r)
        await commit(r, members)
        start = len(r.store.commits)
        child = await fork(r, PARENT, at)
        assert len(copies(writes_since(r, start))) == 260
        assert await value(r, Family, child.id, key="member-0") == {"value": 0}
        assert await value(r, Family, child.id, key="member-259") == {"value": 259}

    r.mode.run(run)


# -- native ------------------------------------------------------------------------


@BACKENDS
def test_copies_unknown_kinds_and_newer_versions_without_a_definition(rig):
    """A copy needs no definition: an unknown kind and a version newer than
    any token keep their stored value and version; typed access then refuses
    the newer version as a plain load does."""
    r = rig
    Newer = as_of_doc("fork.newer")

    async def run():
        at = await entry(r)
        ids = [r.inner.mint_id(), r.inner.mint_id()]
        seed(
            r.inner,
            *(
                {
                    "type": "document.create",
                    "record": {
                        "id": id,
                        "kind": kind,
                        "scope": {"kind": "conversation", "conversationId": PARENT},
                        "history": "rewindable",
                        "fork": "current",
                    },
                    "content": {"version": version, "kind": "base", "value": stored},
                }
                for id, kind, version, stored in (
                    (ids[0], "fork.unknown", 7, {"opaque": [1, 2]}),
                    (ids[1], "fork.unknown.two", 99, {"opaque": "x"}),
                )
            ),
        )
        child = await fork(r, PARENT, at)
        for kind, version, stored in (
            ("fork.unknown", 7, {"opaque": [1, 2]}),
            ("fork.unknown.two", 99, {"opaque": "x"}),
        ):
            record = find(r, kind, child.id)
            tree = r.inner.document(DocumentId(record.id)).to_tree()
            assert tree["version"] == version and tree["value"] == stored
            assert tree["record"]["fork"] == "current"

        # An as-of document stored at a newer version copies unchanged too.
        newer = r.inner.mint_id()
        seed(
            r.inner,
            {
                "type": "document.create",
                "record": {
                    "id": newer,
                    "kind": Newer.kind,
                    "scope": {"kind": "conversation", "conversationId": PARENT},
                    "history": "rewindable",
                    "fork": "asOf",
                },
                "content": {"version": 4, "kind": "base", "value": {"v": 4}},
            },
        )
        later = await entry(r)
        second = await fork(r, PARENT, later)

        async def typed(tx):
            await tx.doc(Newer, conversation_id=second.id)

        with pytest.raises(RuntimeError, match="has newer version 4 than 1"):
            await commit(r, typed)
        record = find(r, Newer.kind, second.id)
        assert r.inner.document(DocumentId(record.id)).to_tree()["version"] == 4

    r.mode.run(run)


@BACKENDS
def test_typed_access_to_a_copy_in_the_fork_transaction_checks_the_token(rig):
    """Lazy typed access in the creating transaction reads the source once,
    memoizes the draft, and refuses a token whose policy differs."""
    r = rig
    Doc = as_of_doc("fork.typed")
    Wrong = current_doc("fork.typed")

    async def touch(tx):
        (await tx.doc(Doc, conversation_id=PARENT))["value"] = "source"

    async def same(tx):
        created = await tx.fork_conversation(PARENT, at, OWNERLESS)
        first = await tx.doc(Doc, conversation_id=created.id)
        second = await tx.doc(Doc, conversation_id=created.id)
        assert first is second
        assert first["value"] == "source"
        return created

    async def wrong(tx):
        created = await tx.fork_conversation(PARENT, at, OWNERLESS)
        await tx.doc(Wrong, conversation_id=created.id)

    async def wrong_retire(tx):
        created = await tx.fork_conversation(PARENT, at, OWNERLESS)
        await tx.retire_doc(Wrong, conversation_id=created.id)

    async def run():
        nonlocal at
        at = await entry(r, touch)
        reads, start = r.store.count("document"), len(r.store.commits)
        child = await commit(r, same)
        assert r.store.count("document") == reads + 1
        # Read but unchanged: the copy is stored as a creation of its value.
        written = writes_since(r, start)
        assert [w["type"] for w in written if w["type"].startswith("document")] == [
            "document.create"
        ]
        assert await value(r, Doc, child.id) == {"value": "source"}
        commits = len(r.store.commits)
        for body in (wrong, wrong_retire):
            with pytest.raises(TypeError, match="does not match the supplied"):
                await commit(r, body)
        assert len(r.store.commits) == commits

    at = 0
    r.mode.run(run)


@BACKENDS
def test_fork_arguments_ownership_and_the_table_phase(rig):
    """Argument errors raise ``TypeError``; a fork is a table write, so a
    later table read is ``ReadAfterWrite``; a task-owned fork names its
    owner; an unknown parent is not visible."""
    r = rig

    async def bad(tx, *args):
        await tx.fork_conversation(*args)

    async def after(tx):
        await tx.fork_conversation(PARENT, at, OWNERLESS)
        await tx.conversation(PARENT)

    async def owned(tx):
        return await tx.fork_conversation(PARENT, at, {"kind": "task", "taskId": TASK})

    async def run():
        nonlocal at
        at = await entry(r)
        commits = len(r.store.commits)
        for args in (
            ("7", at, OWNERLESS),
            (PARENT, "1", OWNERLESS),
            (PARENT, True, OWNERLESS),
            (PARENT, at, {"kind": "conversation"}),
        ):
            with pytest.raises(TypeError):
                await commit(r, lambda tx, args=args: bad(tx, *args))
        # An unknown parent fails the call in Storage, not the Session (DE27b).
        with pytest.raises(StorageRequestError, match="Unknown conversation"):
            await commit(r, lambda tx: bad(tx, 4242, at, OWNERLESS))
        with pytest.raises(ReadAfterWrite):
            await commit(r, after)
        assert len(r.store.commits) == commits
        child = await commit(r, owned)
        assert child.to_tree()["owner"] == {"conversationId": PARENT, "taskId": TASK}

    at = 0
    r.mode.run(run)


def test_a_reopened_session_reads_the_child_and_its_inherited_history(tmp_path):
    """Native: a fork committed through one Session reads back, current and
    as of inherited entries, after the SQLite file is reopened."""
    path = str(tmp_path / "forks.sqlite")
    Doc = as_of_doc("fork.reopen")
    Current = current_doc("fork.reopen.current")
    storage = open_sqlite_storage(path, mode="create")
    commit_writes(
        storage, (StorageWrite({"type": "conversation", "value": {"id": PARENT}}),)
    )
    entries = {}
    with closing(Session(storage)) as first:
        for text in ("one", "two", "three"):

            def body(tx, text=text):
                at = tx.append_entry(PARENT, {"kind": "note"}).id
                tx.doc(Doc, conversation_id=PARENT)["value"] = text
                tx.doc(Current, conversation_id=PARENT)["value"] = "current-" + text
                return at

            entries[text] = first.commit(body)
        child = first.commit(
            lambda tx: tx.fork_conversation(PARENT, entries["two"], OWNERLESS)
        )
    with closing(Session(open_sqlite_storage(path, mode="open"))) as second:
        found = second.snapshot(Doc, conversation_id=child.id)
        assert found.value == OwnedJson({"value": "two"})
        current = second.snapshot(Current, conversation_id=child.id)
        assert current.value == OwnedJson({"value": "current-three"})
        early = second.snapshot_as_of(Doc, conversation_id=child.id, at=entries["one"])
        assert early.value == OwnedJson({"value": "one"})
        with pytest.raises(RuntimeError, match="is not visible"):
            second.snapshot_as_of(Doc, conversation_id=child.id, at=entries["three"])
