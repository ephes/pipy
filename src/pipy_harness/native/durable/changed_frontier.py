"""One changed-catalog frontier predicate for admission and resume (DE13e).

Under a changed catalog ``generation.tools`` would start an unstarted
sequential slot from the saved offer before it intersects the catalog, and the
run-end path after a ``terminate`` selects its hooks from the registry when
that phase starts. Neither can be bound by an admission check, so the
predicate refuses both before any write: every slot of the round must already
have a task or an entry, and no result of the round, recorded or projected
from a pending valid receipt, may carry ``terminate``. The maintenance
admission and the resume preflight call it alike; restoring the saved catalog
releases the hold.
"""

from __future__ import annotations

from typing import Any

from pipy_harness.native.agent.messages import AgentToolCall

from .inspection_read import peek_document, round_facts, terminate_index
from .recovery_catalog import RecoveryCatalog
from .storage import Storage
from .tool_execution import RECEIPT_DOC
from .tool_graph import started
from .tool_values import match_result, receipt, refuse

Tree = dict[str, Any]


def _projected_terminate(storage: Storage, child: Tree, call: AgentToolCall) -> bool:
    """Whether the child's pending valid receipt would terminate."""
    found = peek_document(
        storage, RECEIPT_DOC, child["conversationId"], child["id"], opaque=True
    )
    if found is None or found["version"] != RECEIPT_DOC.version:
        return False
    try:
        saved, outcome = receipt(found["value"])
        if saved["call"] != child["input"]:
            return False
        match_result(outcome.result, call)
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        return False  # Not a valid receipt; its own recovery holds it.
    return bool(outcome.result.terminate)


def changed_frontier(
    storage: Storage,
    parent: Tree,
    rows: list[Tree],
    catalog: RecoveryCatalog,
    target: int | None = None,
) -> None:
    """Refuse a changed-catalog frontier that could dispatch or end the run.

    The maintenance admission passes its ``target``: that child's receipt
    counts only once the classifier has found it a supported first winner.
    """
    if catalog.unchanged:
        return
    doc, assistant, _, by_id = round_facts(storage, parent, rows)
    value = doc["value"]
    if not all(started(slot) for slot in value["slots"]):
        refuse()
    if terminate_index(parent, value, assistant, rows, by_id) is not None:
        refuse()
    by_task = {row["id"]: row for row in rows}
    for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
        child = by_task.get(slot.get("taskId"))
        if (
            child is None
            or child["id"] == target
            or child["state"]["status"] == "terminal"
        ):
            continue
        if _projected_terminate(storage, child, call):
            refuse()
