"""Placing a conversation-owned compaction's summary (DE29b/DE29c).

Adapted from Pi durable ``harness/compaction.ts`` (``placeSummary``),
``harness/submissions.ts`` (``admitSubmission``) and ``harness/inbox.ts`` at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A summary is admitted as the write submission ``compaction:<taskId>`` in the
commit that classifies the summarizer's answer, through this internal path
(the host inbox refuses ``pi.*`` kinds, spec design decision 9):

- busy (a generation is live, or the product's latest run is still active):
  it queues in ``pi.inbox`` and the next ``postTools`` or ``final`` boundary
  places it, or settles it ``stale``, with every other queued write in ID
  order (DE29c);
- idle with queued items: it queues behind them and a ``final`` boundary
  runs in the same commit, placing the writes and starting a run with the
  users it selects, as Pi's idle admission does (DE29c);
- idle with an empty inbox: it is placed at once, or settles ``stale`` when
  its head is older than the newest placed head (DE29b).
"""

from __future__ import annotations

from typing import Any, cast

from pipy_harness.native.agent.messages import AgentUserMessage

from .canonical_codec import decode_canonical
from .compaction import (
    COMPACTION_ENTRY_KIND,
    COMPACTION_REASONS,
    SUMMARY_PREFIX,
    SUMMARY_SUFFIX,
)
from .generation_tasks import GENERATION_NAME
from .inbox import INBOX, QueueModes, apply_boundary, prepare_boundary, queue_modes
from .records import safe_integer
from .session_core import AsyncTx
from .storage import TaskQuery
from .submissions import RUN, doc_stored, request_key, same_type, start_successor

Tree = dict[str, Any]


def summary_write(entry: Tree) -> bool:
    """Whether a queued write is a summary draft this module admitted.

    Only :func:`admit_summary` queues ``pi.compaction`` writes; a boundary
    places one whose shape is exactly ``summary_entry``'s.
    """
    if entry.get("kind") != COMPACTION_ENTRY_KIND or set(entry) != {
        "kind",
        "head",
        "model",
        "data",
    }:
        return False
    head, model, data = entry["head"], entry["model"], entry["data"]
    if (
        type(head) is not int
        or type(data) is not dict
        or set(data) != {"reason"}
        or data["reason"] not in COMPACTION_REASONS
        or type(model) is not list
        or len(model) != 1
    ):
        return False
    try:
        safe_integer(head)
        message = decode_canonical(model[0])
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return False
    if type(message) is not AgentUserMessage:
        return False
    text = message.content.value
    return (
        type(text) is str
        and text.startswith(SUMMARY_PREFIX)
        and text.endswith(SUMMARY_SUFFIX)
    )


def summary_head(found: Any, cid: int) -> bool:
    """A summary's head is a committed entry of its own conversation."""
    return found is not None and found.to_tree()["conversationId"] == cid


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


async def admit_summary(
    tx: AsyncTx, cid: int, task_id: int, entry: Tree, modes: QueueModes
) -> int:
    """Admit the summary write ``compaction:<taskId>`` (Pi ``admitSubmission``).

    Every table read precedes the first table write. Returns the
    submission's ID; its status says whether it was placed, queued or
    settled ``stale``.
    """
    key = request_key(f"compaction:{task_id}")
    known = same_type(await tx.submission_by_request(cid, cast(str, key)), "write")
    if known is not None:
        return known.id
    fields = {"conversationId": cid, "type": "write", "requestId": key}
    items = (await tx.doc(INBOX, conversation_id=cid))["items"]
    binding = _binding(tx, cid)
    busy = await _generating(tx, cid) or (
        binding is not None and await _run_active(tx, cid, binding)
    )
    if busy or (items and binding is None):
        # A boundary of the live run places it. Without a product binding
        # nothing could start the run an idle boundary selects users for,
        # so the items stay for the next boundary (DE29b behaviour).
        row = await tx.create_submission({**fields, "status": "queued"})
        items.append({"id": row.id, "mode": "write", "entry": entry})
        return row.id
    if items:
        # Pi: idle with queued items, queue behind them, then a final
        # boundary; the users it selects start one run.
        boundary = await prepare_boundary(tx, cid, queue_modes(modes))
        row = await tx.create_submission({**fields, "status": "queued"})
        item = {"id": row.id, "mode": "write", "entry": entry}
        boundary.items.append(item)
        boundary.queued.append(item)
        placed = await apply_boundary(tx, boundary, "final")
        if placed.users:
            await start_successor(tx, cid, placed.users, placed.first)
        return row.id
    marker = await tx.latest_head_marker(cid)
    if marker is not None and entry["head"] < safe_integer(marker.to_tree()["head"]):
        stale = {"status": "unanswered", "reason": "stale"}
        return (await tx.create_submission({**fields, **stale})).id
    written = await tx.append_entry(cid, entry)
    done = {"status": "done", "entry": written.id}
    return (await tx.create_submission({**fields, **done})).id
