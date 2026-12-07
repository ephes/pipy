"""Public conversation reset (DE30a, Pi 1.5 ``Conversation.reset``).

Adapted from Pi durable ``harness/harness.ts`` (``ConversationImpl.reset``)
and ``entries.ts`` (``ResetEntry``) at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A reset is a ``write`` submission whose entry is ``pi.reset`` with
``head: "self"``: it starts a new context, empty or opened by the handoff
text as a user message. It is admitted through the inbox like every write
(DE19): an idle conversation with an empty inbox appends it at once and
settles it ``done``; otherwise it queues, and the ``postTools`` and
``final`` boundaries place it ahead of the user items queued with it. The
entries before it stay in history and stay readable at their entries.

``areset`` (DE30b) is the async spelling: the inbox admits in a synchronous
transaction, so it runs ``reset`` on a worker thread.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage

from .canonical_codec import encode_canonical
from .records import SubmissionRecord
from .session_core import Session, SyncTx

# Pi ``ResetEntry.kind``.
RESET_KIND = "pi.reset"


def reset_entry(handoff: str | None = None) -> dict[str, Any]:
    """Pi's reset entry: ``head: "self"``, with ``handoff`` as its user
    message when given and no model otherwise."""
    if handoff is None:
        return {"kind": RESET_KIND, "head": "self"}
    if type(handoff) is not str:
        raise TypeError("A handoff is text")
    message = AgentUserMessage(ProductContent(handoff))
    return {"kind": RESET_KIND, "head": "self", "model": [encode_canonical(message)]}


def admit_reset(
    tx: SyncTx,
    conversation_id: int,
    handoff: str | None = None,
    *,
    request_id: str | None = None,
) -> SubmissionRecord:
    """Admit a reset inside the caller's transaction (Pi ``admitSubmission``
    with the reset's write draft)."""
    from .inbox import admit

    entry = reset_entry(handoff)
    return admit(tx, conversation_id, "write", entry, request_id=request_id)


def reset(
    session: Session,
    conversation_id: int,
    handoff: str | None = None,
    *,
    request_id: str | None = None,
) -> SubmissionRecord:
    """Pi ``Conversation.reset``: admit a reset in one commit and return its
    submission, ``done`` when appended at once and ``queued`` otherwise.

    A known ``request_id`` returns its submission without writing.
    """
    reset_entry(handoff)  # argument errors before the line
    return session.commit(
        lambda tx: admit_reset(tx, conversation_id, handoff, request_id=request_id)
    )


async def areset(
    session: Session,
    conversation_id: int,
    handoff: str | None = None,
    *,
    request_id: str | None = None,
) -> SubmissionRecord:
    """:func:`reset` from a task (DE30b).

    The commit runs on a worker thread; cancelling the await does not cancel
    a commit already started, so a caller retries with its ``request_id``.
    A call from the transaction holding the Session line is refused at once.
    """
    reset_entry(handoff)  # argument errors before the line
    session._refuse_reentry("reset")
    return await asyncio.to_thread(
        reset, session, conversation_id, handoff, request_id=request_id
    )
