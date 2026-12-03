"""Conversation fork document copies (DE27c, Pi 1.5 ``forkConversation``).

Adapted from Pi durable ``session/forks.ts`` (``prepareForkDocumentCopies``)
and ``session/transaction.ts`` (fork staging, ``#acquireForkCopy``,
``#rejectForkSourceWrites``) at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A fork selects, without any definition, every persisted conversation
document it copies into the child: the ``asOf`` documents alive at the fork
entry's commit in the conversation that owns the entry, then the
``current`` documents of the immediate parent. ``initial`` documents are not
copied; the child creates them on first access. Each copy is a definition-free
``document.copy`` write that Storage resolves inside the batch. Typed access
to a copy in the creating transaction reads the source once and turns the
copy into an ordinary creation of the (migrated, edited) value.

This module owns no transaction state: ``tx.py`` calls it with its own
``_Io`` so every Storage call stays one guarded backend call.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, TypeAlias, cast

from .documents import Key, address_key
from .records import (
    ConversationId,
    DocumentCreate,
    DocumentId,
    DocumentRecord,
    EntryId,
)
from .session import GuardedStorage
from .storage import DocumentQuery, StorageWrite

Tree: TypeAlias = dict[str, Any]
Point: TypeAlias = int | Literal["current"]
Io: TypeAlias = Callable[[Callable[[], Any]], Awaitable[Any]]

# Pi ``SCAN_PAGE_SIZE``.
SCAN_PAGE_SIZE = 256


@dataclass(frozen=True, slots=True)
class ForkCopy:
    """One definition-free copy staged with a forked conversation."""

    record: DocumentCreate
    source: Tree  # {"id": <source document>, "at": <point>}

    @property
    def key(self) -> Key:
        return address_key(cast(Tree, self.record.to_tree()))

    def write(self) -> StorageWrite:
        return StorageWrite(
            {
                "type": "document.copy",
                "record": self.record.to_tree(),
                "source": dict(self.source),
            }
        )


async def prepare_copies(
    io: Io,
    storage: GuardedStorage,
    parent: int,
    at: int,
    child: int,
    recheck: Callable[[], None],
) -> list[ForkCopy]:
    """Pi ``prepareForkDocumentCopies``: every copy one fork creates.

    A non-positive entry ID is no entry, as in ``snapshot_as_of`` (DE27b).
    Two sources selected for one child address refuse the fork.
    """
    found = (
        await io(
            partial(storage.entry, EntryId(at), conversation_id=ConversationId(parent))
        )
        if at >= 1
        else None
    )
    recheck()
    if found is None:
        raise RuntimeError(f"Entry {at} is not visible from conversation {parent}")
    copies: list[ForkCopy] = []
    seen: set[Key] = set()
    owner = found.entry.to_tree()["conversationId"]
    for scope, point, policy in (
        (owner, found.commit_seq, "asOf"),
        (parent, "current", "current"),
    ):
        cursor = None
        while True:
            query = DocumentQuery(
                {
                    "scope": {"kind": "conversation", "conversationId": scope},
                    "at": point,
                }
            )
            page = await io(
                partial(storage.scan_documents, query, SCAN_PAGE_SIZE, cursor)
            )
            recheck()
            for record in page.items:
                tree = cast(Tree, record.to_tree())
                if (
                    tree["scope"]["kind"] != "conversation"
                    or tree.get("fork") != policy
                ):
                    continue
                id = await io(storage.mint_id)
                recheck()
                create = {
                    "id": id,
                    "kind": tree["kind"],
                    "scope": {"kind": "conversation", "conversationId": child},
                    "history": tree["history"],
                    "fork": tree["fork"],
                }
                if "key" in tree:
                    create["key"] = tree["key"]
                copy = ForkCopy(DocumentCreate(create), {"id": tree["id"], "at": point})
                if copy.key in seen:
                    member = (
                        tree["kind"]
                        if "key" not in tree
                        else f"{tree['kind']}/{tree['key']}"
                    )
                    raise RuntimeError(
                        f"Fork selects multiple source documents for {member}"
                    )
                seen.add(copy.key)
                copies.append(copy)
            cursor = page.next
            if cursor is None:
                break
    return copies


async def read_source(io: Io, storage: GuardedStorage, copy: ForkCopy) -> Tree:
    """Pi ``#acquireForkCopy``'s read: the stored source, checked against the
    copied record. Returns the stored document tree (value and version)."""
    source = copy.source
    stored = await io(partial(storage.document, DocumentId(source["id"]), source["at"]))
    if stored is None:
        raise RuntimeError(f"Fork source document {source['id']} cannot be read")
    value = cast(Tree, stored.to_tree())
    found, target = value["record"], cast(Tree, copy.record.to_tree())
    if found["scope"]["kind"] != "conversation" or any(
        found.get(name) != target.get(name)
        for name in ("kind", "key", "history", "fork")
    ):
        raise RuntimeError(
            f"Fork source document {source['id']} does not match the copied record"
        )
    return value


def reject_source_writes(
    written: Iterable[DocumentCreate | DocumentRecord],
    sources: set[int],
    parents: set[int],
) -> None:
    """Pi ``#rejectForkSourceWrites``: a fork transaction may not create,
    change or retire a copied source, nor any current-policy document of a
    forked parent."""
    for record in written:
        tree = cast(Tree, record.to_tree())
        if tree["id"] in sources:
            raise RuntimeError(
                f"Cannot change fork source document {tree['id']} in the fork "
                "transaction"
            )
        scope = tree["scope"]
        if (
            scope["kind"] == "conversation"
            and scope["conversationId"] in parents
            and tree.get("fork") == "current"
        ):
            raise RuntimeError(
                f"Cannot fork conversation {scope['conversationId']} while "
                "changing its current-policy documents"
            )
