"""Admitting an internal write draft (Pi ``admitSubmission``, DE29i).

Adapted from Pi durable ``harness/submissions.ts`` (``admitSubmission``)
and ``harness/inbox.ts`` at f9a26365568127461c47a07a37dcb42c140a3ac5, MIT
Copyright (c) 2025 Mario Zechner; see UPSTREAM-LICENSE.txt.

The one admission behind a compaction's summary (``admit_summary``,
DE29b/c) and a conversation reset (``admit_reset``, DE30d); the host inbox
keeps its own path and refuses ``pi.*`` kinds (DE29 decision 9):

- busy (a generation is live, or the product's latest run is still active):
  the write queues in ``pi.inbox`` and the next ``postTools`` or ``final``
  boundary places it, or settles it ``stale``, with every other queued
  write in ID order;
- idle with queued items: it queues behind them and a ``final`` boundary
  runs in the same commit, placing the writes and starting a run with the
  users it selects; without a product binding nothing could start that
  run, so the write stays queued for the next boundary;
- idle with an empty inbox: it is placed at once, or, with ``check_head``,
  settles ``unanswered``/``stale`` when its head is older than the newest
  placed head (a reset's head is itself and is never stale).

Every table read precedes the first table write.
"""

from __future__ import annotations

from typing import Any, cast

from .generation_tasks import GENERATION_NAME
from .inbox import (
    INBOX,
    BoundaryResult,
    QueueModes,
    apply_boundary,
    prepare_boundary,
    queue_modes,
)
from .records import SubmissionRecord, safe_integer
from .session_core import AsyncTx
from .storage import TaskQuery
from .submissions import RUN, doc_stored, start_successor

Tree = dict[str, Any]


async def _generating(tx: AsyncTx, cid: int) -> bool:
    query = TaskQuery(
        {"conversationId": cid, "kind": GENERATION_NAME, "order": "descending"}
    )
    cursor = None
    while True:
        page = await tx.scan_tasks(query, 64, cursor)
        if any(
            cast(Tree, row.to_tree()["state"])["status"] != "terminal"
            for row in page.items
        ):
            return True
        cursor = page.next
        if cursor is None:
            return False


def _binding(tx: AsyncTx, cid: int) -> Tree | None:
    """The product binding when ``cid`` is its conversation (read only).

    Only a product conversation has a run template, so only there can an
    idle admission start the run its boundary selects users for.
    """
    from .inspection_read import peek_document
    from .recovery_catalog import HEADER
    from .storage import Storage

    storage = cast(Storage, tx._core._storage)
    try:
        saved = peek_document(storage, HEADER, None)  # type: ignore[arg-type]
    except TypeError:
        return None
    if saved is None:
        return None
    value = saved["value"]
    if type(value) is not dict or value.get("conversation") != cid:
        return None
    return cast(Tree, value)


async def _run_active(tx: AsyncTx, cid: int, binding: Tree) -> bool:
    """Pi ``live.run``: the product's latest run has not ended, even while
    no generation is live (a run held for an operator retry)."""
    latest = binding.get("latest_generation")
    if type(latest) is not int or not doc_stored(tx, RUN, cid, str(latest)):
        return False
    run = await tx.doc(RUN, conversation_id=cid, key=str(latest), seed=None)
    return run["active"] is True


async def admit_write(
    tx: AsyncTx,
    cid: int,
    entry: Tree,
    fields: Tree,
    modes: QueueModes,
    *,
    check_head: bool,
) -> tuple[SubmissionRecord, BoundaryResult | None]:
    """Admit the write ``entry`` with the submission ``fields``
    (``conversationId``, ``type`` and ``requestId``).

    Returns the submission as created (``queued``, ``done`` or
    ``unanswered``/``stale``) and, when an idle admission ran a final
    boundary over queued items, that boundary's placement: the write is
    then placed or settled by it in the same commit.
    """
    items = (await tx.doc(INBOX, conversation_id=cid))["items"]
    binding = _binding(tx, cid)
    busy = await _generating(tx, cid) or (
        binding is not None and await _run_active(tx, cid, binding)
    )
    if busy or (items and binding is None):
        row = await tx.create_submission({**fields, "status": "queued"})
        items.append({"id": row.id, "mode": "write", "entry": entry})
        return row, None
    if items:
        boundary = await prepare_boundary(tx, cid, queue_modes(modes))
        row = await tx.create_submission({**fields, "status": "queued"})
        item = {"id": row.id, "mode": "write", "entry": entry}
        boundary.items.append(item)
        boundary.queued.append(item)
        placed = await apply_boundary(tx, boundary, "final")
        if placed.users:
            await start_successor(tx, cid, placed.users, placed.first)
        return row, placed
    if check_head:
        marker = await tx.latest_head_marker(cid)
        if marker is not None and entry["head"] < safe_integer(
            marker.to_tree()["head"]
        ):
            stale = {"status": "unanswered", "reason": "stale"}
            return await tx.create_submission({**fields, **stale}), None
    written = await tx.append_entry(cid, entry)
    done = {"status": "done", "entry": written.id}
    return await tx.create_submission({**fields, **done}), None
