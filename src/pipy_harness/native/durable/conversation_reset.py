"""Public conversation reset (DE30a, Pi 1.5 ``Conversation.reset``).

Adapted from Pi durable ``harness/harness.ts`` (``ConversationImpl.reset``)
and ``entries.ts`` (``ResetEntry``) at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A reset is a ``write`` submission whose entry is ``pi.reset`` with
``head: "self"``: it starts a new context, empty or opened by the handoff
text as a user message. It is admitted like every write (DE19, Pi
``admitSubmission``): an idle conversation with an empty inbox appends it
at once and settles it ``done``; a busy one queues it, and the
``postTools`` and ``final`` boundaries place it ahead of the user items
queued with it; an idle one with queued items (kept by a failed run)
queues it behind them and runs a final boundary at once (DE30d). The
entries before it stay in history and stay readable at their entries.

The admission is an ``acommit()`` transaction: ``areset`` awaits it,
``reset`` runs it on a private event loop of the calling thread.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage

from ..telemetry import TelemetryContext
from .canonical_codec import encode_canonical
from .inbox import DEFAULT_QUEUE_MODES, QueueModes
from .records import OMITTED, SubmissionRecord
from .session_core import AsyncTx, Session
from .telemetry import Admission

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


async def admit_reset(
    tx: AsyncTx,
    conversation_id: int,
    handoff: str | None = None,
    *,
    request_id: str | None = None,
    queue_modes: QueueModes = DEFAULT_QUEUE_MODES,
) -> SubmissionRecord:
    """Admit a reset inside the caller's ``acommit()`` transaction (Pi
    ``admitSubmission`` with the reset's write draft, DE30d).

    Every table read precedes the first table write. A known request ID
    returns its submission. A busy conversation (a live generation, or the
    product's latest run still active: a run held for its after-run tasks
    or an operator retry, Pi ``live.run``) queues the reset. An idle one
    with queued items queues it behind them and runs a final boundary in
    the same commit: the writes land in ID order, the reset last, and the
    users the boundary selects start one run in the reset's context; the
    reset settles ``done``, as Pi reports it. Without a product binding
    nothing could start that run, so there the reset stays queued (as a
    summary does, DE29c). An idle conversation with an empty inbox appends
    it at once. The admission is the one a compaction's summary takes
    (``write_admission``), without the summary's head check.
    """
    from .inbox import queue_modes as checked_modes
    from .submissions import request_key, same_type
    from .write_admission import admit_write

    cid = conversation_id
    entry = reset_entry(handoff)
    modes = checked_modes(queue_modes)
    key = request_key(request_id)
    if key is not None:
        known = same_type(await tx.submission_by_request(cid, key), "write")
        if known is not None:
            return known
    fields = {
        "conversationId": cid,
        "type": "write",
        "requestId": key if key is not None else OMITTED,
    }
    row, placed = await admit_write(tx, cid, entry, fields, modes, check_head=False)
    if placed is None:
        return row
    # A reset is never stale (its head is itself): the boundary placed it.
    written = dict(placed.writes)[row.id]
    return SubmissionRecord({**row.to_tree(), "status": "done", "entry": written})


def reset(
    session: Session,
    conversation_id: int,
    handoff: str | None = None,
    *,
    request_id: str | None = None,
    queue_modes: QueueModes = DEFAULT_QUEUE_MODES,
    telemetry: TelemetryContext | None = None,
) -> SubmissionRecord:
    """Pi ``Conversation.reset``: admit a reset in one commit and return its
    submission, ``done`` when placed at once and ``queued`` otherwise.

    A known ``request_id`` returns its submission without writing.
    ``queue_modes`` select what a final boundary run by an idle admission
    places (Pi ``HarnessSettings`` steering and follow-up modes). The
    admission is an ``acommit()`` transaction (the boundary and run start
    are async), run to completion on a private event loop of the calling
    thread; a call from a running loop is refused, use :func:`areset`.
    """
    _arguments(handoff, request_id, queue_modes)  # errors before the line
    session._refuse_reentry("reset")
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("reset() would block the event loop; use areset()")
    return asyncio.run(
        _commit(session, conversation_id, handoff, request_id, queue_modes, telemetry)
    )


async def areset(
    session: Session,
    conversation_id: int,
    handoff: str | None = None,
    *,
    request_id: str | None = None,
    queue_modes: QueueModes = DEFAULT_QUEUE_MODES,
    telemetry: TelemetryContext | None = None,
) -> SubmissionRecord:
    """:func:`reset` from a task (DE30b).

    Cancelling the await does not cancel a commit already started, so a
    caller retries with its ``request_id``. A call from the transaction
    holding the Session line is refused at once.
    """
    _arguments(handoff, request_id, queue_modes)  # errors before the line
    session._refuse_reentry("reset")
    return await _commit(
        session, conversation_id, handoff, request_id, queue_modes, telemetry
    )


def _arguments(
    handoff: str | None, request_id: str | None, queue_modes: QueueModes
) -> None:
    from .inbox import queue_modes as checked_modes
    from .submissions import request_key

    reset_entry(handoff)
    request_key(request_id)
    checked_modes(queue_modes)


async def _commit(
    session: Session,
    conversation_id: int,
    handoff: str | None,
    request_id: str | None,
    queue_modes: QueueModes,
    telemetry: TelemetryContext | None,
) -> SubmissionRecord:
    with session._telemetry.submit_span(conversation_id, "write", telemetry) as scope:

        async def admit(tx: AsyncTx) -> SubmissionRecord:
            row = await admit_reset(
                tx,
                conversation_id,
                handoff,
                request_id=request_id,
                queue_modes=queue_modes,
            )
            scope.admission = Admission.from_record(row)
            trace = tx._core.trace_admission(row.id, scope.span)
            tx._core.submit_span = scope
            if trace is None:
                return row
            return SubmissionRecord({**row.to_tree(), "trace": trace})

        return await session.acommit(admit, telemetry=scope.span)
