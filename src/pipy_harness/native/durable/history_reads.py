"""Session historical document reads (DE27b, Pi 1.5 ``snapshotAsOf``).

Adapted from Pi durable ``session/session.ts`` (``snapshotAsOf``) and
``documents.ts`` (``materializeDocument``) at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A read as of an entry resolves the entry from the conversation, fork
ancestry included, and reads the incarnation alive at the entry's commit in
the conversation that owns the entry. Storage replays the value at that
commit; an older stored version then migrates in memory. Nothing is cached,
stored or created: an absent document reads ``None``, never ``initial()``.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from functools import partial
from typing import Any, cast

from .codec import OwnedJson
from .documents import Doc, DocFamily, Token
from .documents import check_scope as _check_scope
from .documents import resolve as _resolve
from .records import (
    SAFE_INTEGER,
    ConversationId,
    DocumentId,
    DocumentRecord,
    EntryId,
    Seq,
)
from .session import GuardedStorage, SessionLifecycle
from .storage import DocumentAddress
from .tx import CommittedDocument, _check_version, _Io, _migrated

Read = Callable[[], Coroutine[Any, Any, CommittedDocument | None]]


def as_of_read(
    owner: SessionLifecycle,
    raw: Token,
    conversation_id: object,
    at: object,
    key: object,
) -> Read:
    """Check the arguments off the line; the returned body reads on it.

    Order: usable, a conversation document, the address, then the entry ID.
    Pi resolves the address first, but a session or task token takes no
    conversation ID there, so Pi refuses it as not a conversation document;
    native does so before its stricter address check. A non-positive ID is
    no entry of any conversation.
    """
    owner._assert_usable()
    if type(raw) in (Doc, DocFamily) and raw.scope != "conversation":
        raise TypeError("Session.snapshot_as_of() requires a conversation document")
    _, address = _resolve(raw, conversation_id, None, key)
    if type(at) is not int or not -SAFE_INTEGER <= at <= SAFE_INTEGER:
        raise TypeError("Session.snapshot_as_of() requires an entry ID")
    storage, conversation = owner.storage, cast(int, conversation_id)
    return partial(_read, storage, raw, address, conversation, at)


async def _read(
    storage: GuardedStorage,
    raw: Token,
    address: DocumentAddress,
    conversation_id: int,
    at: int,
) -> CommittedDocument | None:
    found = (
        await _Io(
            partial(
                storage.entry,
                EntryId(at),
                conversation_id=ConversationId(conversation_id),
            )
        )
        if at >= 1
        else None
    )
    if found is None:
        raise RuntimeError(
            f"Entry {at} is not visible from conversation {conversation_id}"
        )
    tree = cast(dict[str, Any], address.to_tree())
    owner = found.entry.to_tree()["conversationId"]
    scoped = DocumentAddress(
        {**tree, "scope": {"kind": "conversation", "conversationId": owner}}
    )
    seq: Seq = found.commit_seq
    record = await _Io(partial(storage.find_document, scoped, seq))
    if record is None:
        return None
    stored = await _Io(partial(storage.document, DocumentId(record.id), seq))
    if stored is None:
        found_tree = cast(dict[str, Any], record.to_tree())
        raise RuntimeError(
            f"Historical document {found_tree['id']} ({found_tree['kind']}) "
            "cannot be read"
        )
    value = cast(dict[str, Any], stored.to_tree())
    record, version = DocumentRecord(value["record"]), value["version"]
    _check_scope(raw, record)
    _check_version(raw, record, version)
    document = OwnedJson(value["value"])
    if version != raw.version:
        document = _migrated(raw, document, version)
    return CommittedDocument(
        record, raw.version, document, value["deltasSinceBase"], version
    )


def checked(raw: Token, loaded: CommittedDocument | None) -> CommittedDocument | None:
    """A cached or loaded current snapshot, checked against ``raw``."""
    if loaded is None:
        return None
    _check_scope(raw, loaded.record)
    _check_version(raw, loaded.record, loaded.stored_version)
    return loaded
