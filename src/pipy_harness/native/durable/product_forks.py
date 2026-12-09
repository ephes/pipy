"""Fork, reset and tree on the durable product session (DE30f).

Adapted from Pi durable ``harness/harness.ts`` (``ConversationImpl.fork``,
``ConversationImpl.reset``) at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

The product binds one conversation in its header. A product fork creates
an ownerless child at a visible entry with the DE30b built-in documents
and rebinds the header to it in the same commit: the child starts without
inputs or runs of its own (its run documents, inbox and live state are
``initial`` fork copies), so the binding's run fields start empty. The
parent keeps its history and stays the fork's ancestor; the header check
accepts it (``product_binding._ancestors``). A reset is the DE30d
admission of Pi's ``pi.reset`` write in the bound conversation.

These helpers run inside the product's ``acommit()``; every table read
precedes the commit's first table write.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .conversation_tree import Children, ConversationTree
from .conversations import _abuiltins
from .inbox import INBOX
from .product_values import DurableProductError
from .records import SAFE_INTEGER, ConversationId, EntryId
from .recovery_catalog import HEADER
from .session_core import AsyncTx, Session
from .storage import EntryQuery, Storage
from .submissions import doc_stored

Tree = dict[str, Any]

# A tree page reads two visibility lookups per child (DE30e); the product
# default matches ``inspect()``.
DEFAULT_TREE_LIMIT = 128


def entry_id(value: object) -> int:
    """A fork entry: a positive safe integer, else ``invalid_request``."""
    if type(value) is not int or not 1 <= value <= SAFE_INTEGER:
        raise DurableProductError("invalid_request")
    return value


def handoff_text(value: object) -> str:
    if type(value) is not str:
        raise DurableProductError("invalid_request")
    return value


def seeded(value: Tree) -> None:
    """A migrated store (DE41) whose imported history is not the context
    yet: its first input seeds it, so a reset or fork would precede it."""
    if "legacy_import" in value and "legacy_seed" not in value:
        raise DurableProductError("imported_history")


def newest_entry(storage: Storage, cid: int) -> int | None:
    """The newest entry visible from ``cid`` (a clone's fork entry)."""
    page = storage.scan_entries(
        EntryQuery({"conversationId": cid, "order": "descending"}), 1
    )
    return page.items[0].id if page.items else None


def visible(storage: Storage, cid: int, at: int) -> None:
    if storage.entry(EntryId(at), conversation_id=ConversationId(cid)) is None:
        raise DurableProductError("invalid_request")


async def fork_binding(tx: AsyncTx, storage: Storage, value: Tree, at: int) -> int:
    """Fork the bound conversation at ``at`` and bind the fork (one commit).

    The caller has checked that the conversation is idle. Items a failed
    run kept would be left behind in the parent, so they make it busy.
    """
    cid = value["conversation"]
    visible(storage, cid, at)
    if "verification" in value:
        from .completed_values import ProjectionError, capture

        try:
            capture(storage, cid)
        except ProjectionError:
            raise DurableProductError("incompatible") from None
    if (
        doc_stored(tx, INBOX, cid)
        and (await tx.doc(INBOX, conversation_id=cid))["items"]
    ):
        raise DurableProductError("busy")
    record = await tx.fork_conversation(cid, at, {"kind": "ownerless"})
    # The DE30b built-ins: an empty inbox and usage, a fresh provider
    # session ID; ``pi.agent`` keeps its ``asOf`` copy.
    await _abuiltins(tx, record)
    binding = await tx.doc(HEADER)
    binding.update(
        {"conversation": record.id, "initial_entry": None, "initial_generation": None}
    )
    if "latest_generation" in binding:
        del binding["latest_generation"]
    return record.id


def tree_job(
    session: Session, cid: int, limit: object, order: object
) -> Callable[[], ConversationTree | None]:
    """The DE30e tree read of ``cid``; bad arguments are ``invalid_request``
    before the line."""
    from .conversation_tree import _tree_job

    try:
        return _tree_job(session, cid, limit, order)
    except (TypeError, ValueError):
        raise DurableProductError("invalid_request") from None


def children_job(
    session: Session, cid: object, limit: object, cursor: object, order: object
) -> Callable[[], Children | None]:
    """The DE30e children page; bad arguments are ``invalid_request``."""
    from .conversation_tree import _children_job

    try:
        return _children_job(session, cid, limit, cursor, order)
    except (TypeError, ValueError):
        raise DurableProductError("invalid_request") from None


def found_tree(value: ConversationTree | None) -> ConversationTree:
    # The bound conversation always exists while the product is open.
    if value is None:
        raise DurableProductError("incompatible")
    return value


def found_children(value: Children | None) -> Children:
    if value is None:
        raise DurableProductError("not_found")
    return value
