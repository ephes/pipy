"""Compaction outcomes the scheduler writes itself (DE29d).

Adapted from Pi durable ``harness/live.ts`` (``settleSchedulerOutcome``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A ``pi.compaction`` task the scheduler ends ``faulted`` or ``orphaned`` gets
its ``pipy.live`` cleanup here, in the commit that writes the outcome: its
status is removed and the failure recorded as ``compactionFailure`` (the
fault's message, or the orphan reason). An abort handler faulted at the
restart limit only removes the status: the task was aborted, and an aborted
compaction is no failure. Every other kind is left alone, so this never
creates ``pipy.live`` elsewhere. The scheduler and the abort path call it at
their fault and orphan sites; the generation's run ending stays in
``submissions.prepare_failure``.
"""

from __future__ import annotations

from typing import Any

from .session_core import AsyncTx

Tree = dict[str, Any]

COMPACTION_NAME = "pi.compaction"


async def settle_compaction_outcome(tx: AsyncTx, row: Tree, outcome: Tree) -> None:
    """Pi ``settleSchedulerOutcome`` for a ``pi.compaction`` row: the
    ``faulted`` or ``orphaned`` ``outcome`` written for ``row`` in ``tx``."""
    if row["kind"] != COMPACTION_NAME:
        return
    from .compaction_task import fail_compaction_status, remove_compaction_status
    from .submissions import LIVE

    error: Tree = outcome.get("error") or {}
    detail = error.get("detail")
    cut_off = type(detail) is dict and detail.get("reason") == "restart_limit"
    live = await tx.doc(LIVE, conversation_id=row["conversationId"])
    if cut_off:
        remove_compaction_status(live, row["id"])
    else:
        text = error["message"] if outcome["status"] == "faulted" else outcome["reason"]
        fail_compaction_status(live, row["id"], text)


async def fault_ending(tx: AsyncTx, row: Tree, message: str) -> Any:
    """What a phase or abort handler fault of ``row`` ends, read before the
    fault is written: a generation's product run (``prepare_failure``), or,
    for a compaction, its status cleanup, applied here."""
    from .generation_tasks import GENERATION_NAME
    from .submissions import prepare_failure

    if row["kind"] == COMPACTION_NAME:
        fault = {"status": "faulted", "error": {"message": message}}
        await settle_compaction_outcome(tx, row, fault)
        return None
    if row["kind"] != GENERATION_NAME:
        return None
    return await prepare_failure(tx, row["conversationId"], row["id"], row=row)
