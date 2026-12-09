"""Finite, noninvoking evidence for an explicit historical tool decision.

All storage reads run on the existing Session line. A preserved receipt is
selected before acquiring synthesis-only progress or restart dependencies.
The shared classifier (``historical_evidence``) decides the evidence class for
the preflight and again on the committing line; this module only maps it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, cast

from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor

from . import tool_recovery
from .codec import OwnedJson
from .historical_evidence import (
    INTERRUPTED,
    PRE_INTENT_RECEIPT,
    RECEIPT,
    REPAIR,
    classify,
)
from .inspection_read import peek_document, tasks
from .recovery_catalog import RecoveryCatalog
from .resolution_read import capture_facts
from .resolution_values import ResolutionError
from .storage import Storage
from .tool_execution import PROGRESS_DOC, RECEIPT_DOC
from .tool_graph import nested_child
from .tool_progress_values import detail_value
from .tool_values import checkpoint, native_tool_output, receipt

Tree = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Decision:
    facts: OwnedJson
    saved: OwnedJson
    decision: str


def capture(storage: Storage, task_id: int, header: Tree) -> Tree:
    facts = capture_facts(storage, task_id)
    facts["tasks"] = tasks(storage)
    facts["header"] = header
    found = facts["receipt"]
    raw = {} if found is None else found["value"]
    # An unknown document version is classified (and held) after the graph.
    if (found is None or found["version"] == RECEIPT_DOC.version) and (
        type(raw) is dict and not raw
    ):
        facts["progress"] = peek_document(
            storage,
            PROGRESS_DOC,
            facts["task"]["conversationId"],
            task_id,
        )
    else:
        # Irrelevant counter/progress changes cannot defeat the first winner.
        facts["task"].pop("restarts", None)
        for row in facts["tasks"]:
            if row["id"] == task_id:
                row.pop("restarts", None)
    return facts


def decide(storage: Storage, facts: Tree, catalog: RecoveryCatalog) -> Decision:
    evidence = classify(storage, facts, catalog)
    row = facts["task"]
    if evidence.action == RECEIPT:
        saved, _ = receipt(facts["receipt"]["value"])
        return Decision(OwnedJson(facts), OwnedJson(saved), "receipt")
    if evidence.action in (REPAIR, PRE_INTENT_RECEIPT):
        # C2 records a prepared authority; a null-intent winner awaits DE13e.
        raise ResolutionError("receipt_held_needs_repair")
    if evidence.action != INTERRUPTED:
        # A decision replays by nonce; other routes and the witness class
        # are not this operation's.
        raise ResolutionError("not_supported")
    assert evidence.call is not None and evidence.snapshot is not None
    call, snapshot = evidence.call, evidence.snapshot
    final = checkpoint(row["state"]["checkpoint"])["intent"]
    # Its ended nested calls stay owned by it; the interrupted result settles
    # without them (DE25d). Any other owned work is refused.
    if any(
        r.get("owner") == row["id"]
        and not (nested_child(r, row["id"]) and r["state"]["status"] == "terminal")
        for r in facts["tasks"]
    ) or any(
        c.get("owner", {}).get("taskId") == row["id"] for c in facts["conversations"]
    ):
        raise ResolutionError("incompatible")
    retained = facts["progress"]
    # Reuse C1's exact saved-intent/progress/counter validation. The temporary
    # phase projection is pure; no prepared intent is invented or persisted.
    recovering = {
        **row,
        "state": {
            "status": "pending",
            "checkpoint": {
                "phase": "execute",
                "version": 1,
                "intent": final,
            },
        },
    }
    recovery = tool_recovery.classify(
        recovering,
        call,
        snapshot,
        cast(Tree, catalog.current.thaw()),
        {},
        {} if retained is None else retained["value"],
    )
    assert recovery.retained is not None
    value = cast(Tree, recovery.retained.thaw())
    result = ToolExecutor({}).error_result(call, value["output"])
    outcome = ToolExecutionOutcome(
        replace(result, details=detail_value(value["details"])),
        execution_seconds=None,
    )
    saved = {
        "version": 2,
        "intent": final,
        "call": row["input"],
        "key": final["key"],
        "nativeToolOutput": native_tool_output(
            outcome,
            datetime.now(timezone.utc),
            diagnostics=value["diagnostics"],
            interrupted={
                "reason": "interrupted",
                "attempts": value["attempts"],
                "restarts": recovery.restarts,
            },
        ),
    }
    receipt(saved)
    return Decision(OwnedJson(facts), OwnedJson(saved), "interrupted")
