"""Placing a conversation-owned compaction's summary (DE29b/DE29c).

Adapted from Pi durable ``harness/compaction.ts`` (``placeSummary``),
``harness/submissions.ts`` (``admitSubmission``) and ``harness/inbox.ts`` at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A summary is admitted as the write submission ``compaction:<taskId>`` in the
commit that classifies the summarizer's answer, through the internal write
admission it shares with a conversation reset (``write_admission``; the host
inbox refuses ``pi.*`` kinds, spec design decision 9):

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
from .inbox import QueueModes
from .records import safe_integer
from .session_core import AsyncTx
from .submissions import LIVE, request_key, same_type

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


async def summary_landed(tx: AsyncTx, cid: int) -> None:
    """A placed summary ends the recorded failure and its count."""
    (await tx.doc(LIVE, conversation_id=cid)).pop("compactionFailure", None)


async def admit_summary(
    tx: AsyncTx, cid: int, task_id: int, entry: Tree, modes: QueueModes
) -> int:
    """Admit the summary write ``compaction:<taskId>`` (Pi ``admitSubmission``).

    Every table read precedes the first table write. Returns the
    submission's ID; its status says whether it was placed, queued or
    settled ``stale``.
    """
    from .write_admission import admit_write

    key = request_key(f"compaction:{task_id}")
    known = same_type(await tx.submission_by_request(cid, cast(str, key)), "write")
    if known is not None:
        return known.id
    fields = {"conversationId": cid, "type": "write", "requestId": key}
    row, _ = await admit_write(tx, cid, entry, fields, modes, check_head=True)
    if row.to_tree()["status"] == "done":
        await summary_landed(tx, cid)
    return row.id
