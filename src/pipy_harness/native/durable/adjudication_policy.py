"""Finite, noninvoking evidence for an explicit historical tool decision.

All storage reads run on the existing Session line. A preserved receipt is
selected before acquiring synthesis-only progress or restart dependencies.
The shared classifier (``historical_evidence``) decides the evidence class for
the preflight and again on the committing line; this module only maps it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor

from .codec import OwnedJson
from .historical_evidence import (
    INTERRUPTED,
    PRE_INTENT_RECEIPT,
    RECEIPT,
    REPAIR,
    classify,
    competing_carriers,
)
from .inspection_read import peek_document, tasks
from .recovery_catalog import RecoveryCatalog
from .resolution_read import capture_facts
from .resolution_values import ResolutionError
from .storage import Storage
from .tool_execution import PROGRESS_DOC, RECEIPT_DOC
from .tool_progress_values import detail_value
from .tool_values import checkpoint, native_tool_output, receipt

if TYPE_CHECKING:
    from .verification_witness import Witness

Tree = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Decision:
    facts: OwnedJson
    saved: OwnedJson | None
    decision: str
    witness: Witness | None = None


def capture(storage: Storage, task_id: int, header: Tree) -> Tree:
    facts = capture_facts(storage, task_id)
    facts["tasks"] = tasks(storage)
    facts["header"] = header
    facts["carriers"] = competing_carriers(storage, facts["task"], facts["tasks"])
    found = facts["receipt"]
    raw = {} if found is None else found["value"]
    # An unknown document version is classified (and held) after the graph.
    if (found is None or found["version"] == RECEIPT_DOC.version) and (
        type(raw) is dict and not raw
    ):
        # Read opaquely: the classifier checks the version only for a class
        # that needs the progress, after the frontier is routed.
        facts["progress"] = peek_document(
            storage,
            PROGRESS_DOC,
            facts["task"]["conversationId"],
            task_id,
            opaque=True,
        )
    else:
        # Irrelevant counter/progress changes cannot defeat the first winner.
        facts["task"].pop("restarts", None)
        for row in facts["tasks"]:
            if row["id"] == task_id:
                row.pop("restarts", None)
    return facts


def decide(
    storage: Storage, facts: Tree, catalog: RecoveryCatalog, action: str
) -> Decision:
    """Map the class for C2 (``interrupted``) or the verifier (``verify``)."""
    evidence = classify(storage, facts, catalog)
    row = facts["task"]
    migrated = (RECEIPT, PRE_INTENT_RECEIPT) if action == "verify" else (RECEIPT,)
    if evidence.action in migrated:
        # The actual first winner is preserved; nothing is synthesized.
        saved, _ = receipt(facts["receipt"]["value"])
        return Decision(OwnedJson(facts), OwnedJson(saved), "receipt")
    if action == "verify":
        if evidence.action == REPAIR:
            raise ResolutionError("receipt_held_needs_repair")
        # A decision replays by nonce; the interrupted class stays C2's, and
        # the witness class needs DE13f/g's verified evidence.
        raise ResolutionError("not_supported")
    if evidence.action in (REPAIR, PRE_INTENT_RECEIPT):
        # C2 records a prepared authority; a null-intent winner awaits DE13e.
        raise ResolutionError("receipt_held_needs_repair")
    if evidence.action != INTERRUPTED:
        # A decision replays by nonce; other routes and the witness class
        # are not this operation's.
        raise ResolutionError("not_supported")
    assert evidence.call is not None and evidence.recovery is not None
    call, recovery = evidence.call, evidence.recovery
    final = checkpoint(row["state"]["checkpoint"])["intent"]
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
