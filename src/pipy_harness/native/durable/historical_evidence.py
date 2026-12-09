"""Pure, read-only classification of a historical blocked model-tool call.

DE13d: one classifier for the maintenance preflight and its commit. It reads
the persisted frontier, verifies the graph and then applies the stored-evidence
table of the DE13 work order in order. It never writes, invokes, resolves a
tool or consults anything outside the store; a broken graph raises the fixed
refusal codes instead of returning a class.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, cast

from pipy_harness.native.agent.messages import AgentToolCall
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .codec import OwnedJson
from .documents import DocFamily, define_doc_family
from .generation_tasks import tool_row
from .inspection_read import peek_document, round_facts
from .product_binding import owns_round
from .records import safe_integer, shape
from .recovery_catalog import RecoveryCatalog
from .resolution_policy import _prefix, leaf
from .resolution_values import ResolutionError
from .storage import DocumentQuery, Storage
from .tool_execution import RECEIPT_DOC
from .tool_graph import _parent_leaf_round
from .tool_recovery import committed
from .tool_values import checkpoint, match_result, receipt

Tree = dict[str, Any]
AUDIT: DocFamily[None, Tree] = define_doc_family(
    "pipy.operator.adjudication",
    1,
    "conversation",
    lambda _: {},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)
MEMO = "pi.tool.call-key"

# The stored-evidence classes, in the order the work order's table applies.
DECIDED = "decided"  # an explicit decision already exists: replay it by nonce
RECEIPT = "receipt"  # supported receipt with prepared intent: migrate as is
PRE_INTENT_RECEIPT = "pre_intent_receipt"  # null-intent receipt bound by memo
REPAIR = "receipt_held_needs_repair"  # other nonempty or unknown receipt
INTERRUPTED = "interrupted"  # absent/empty receipt, intact prepared intent
WITNESS = "witness"  # absent/empty receipt, no intent: needs independent proof
ROUTE = "route"  # not a blocked frontier; another recovery owns it


@dataclass(frozen=True, slots=True)
class BlockedEvidence:
    """One classification; ``detail`` names the route or the witness form."""

    action: str
    detail: str | None = None
    call: AgentToolCall | None = None
    snapshot: AgentProviderRequestSnapshot | None = None

    def to_tree(self) -> Tree:
        return {"action": self.action, "detail": self.detail}


def decision_nonces(storage: Storage, cid: int, task_id: int) -> list[str]:
    """Every explicit decision audit of the conversation naming this task."""
    found: list[str] = []
    cursor = None
    while True:
        page = storage.scan_documents(
            DocumentQuery(
                {
                    "scope": {"kind": "conversation", "conversationId": cid},
                    "at": "current",
                    "kind": AUDIT.kind,
                }
            ),
            128,
            cursor,
        )
        for row in page.items:
            nonce = row.to_tree().get("key")
            if type(nonce) is not str or re.fullmatch("[0-9a-f]{32}", nonce) is None:
                raise ResolutionError("incompatible")
            audit = peek_document(storage, AUDIT, cid, key=nonce)
            if audit is None or type(audit["value"]) is not dict:
                raise ResolutionError("incompatible")
            proposal = shape(audit["value"].get("proposal"), {"task_id"})
            if safe_integer(proposal["task_id"]) == task_id:
                found.append(nonce)
        cursor = page.next
        if cursor is None:
            return found


def verify_graph(
    storage: Storage, facts: Tree
) -> tuple[AgentToolCall, AgentProviderRequestSnapshot]:
    """The pending blocked child of a waiting leaf round, bound to its slot."""
    row = facts["task"]
    if not tool_row(row):
        raise ResolutionError("not_supported")
    if row["state"]["status"] != "pending":
        raise ResolutionError("not_supported")
    frame = checkpoint(row["state"]["checkpoint"])
    if frame["phase"] != "blocked":
        raise ResolutionError("not_supported")
    leaf(facts)
    parent = next((r for r in facts["tasks"] if r["id"] == row.get("owner")), None)
    if (
        parent is None
        or parent["state"]["status"] != "waiting"
        or parent["abortRequested"]
        or parent["background"]
        or parent.get("abandonOnRestart")
    ):
        raise ResolutionError("incompatible")
    doc, assistant, snapshot, entries = round_facts(storage, parent, facts["tasks"])
    if OwnedJson(doc) != OwnedJson(facts["round"]):
        raise ResolutionError("stale")
    value = doc["value"]
    if not _parent_leaf_round(parent, value, facts["tasks"], facts["conversations"]):
        raise ResolutionError("incompatible")
    call = _prefix(parent, value, assistant, facts["tasks"], entries, row["id"])
    if row["input"] != {
        "kind": "model",
        "assistant": value["assistant"],
        "callId": call.provider_correlation_id,
    } or not snapshot.authorizes(call.tool_name):
        raise ResolutionError("incompatible")
    return call, snapshot


def catalog_admission(storage: Storage, facts: Tree, catalog: RecoveryCatalog) -> None:
    row, header = facts["task"], facts["header"]
    parent = next(r for r in facts["tasks"] if r["id"] == row["owner"])
    if not owns_round(storage, header, parent["id"]):
        raise ResolutionError("incompatible")
    allowed = {parent["id"], *facts["round"]["value"]["tools"]}
    for child in facts["tasks"]:
        if child["state"]["status"] == "terminal":
            continue
        if (
            child["conversationId"] != row["conversationId"]
            or child["id"] not in allowed
        ):
            raise ResolutionError("incompatible")
        if child["id"] in (row["id"], parent["id"]) or catalog.unchanged:
            continue
        if (
            committed(storage, child, cast(Tree, catalog.current.thaw())).disposition
            == "replay"
        ):
            raise ResolutionError("incompatible")
        frame = child["state"]["checkpoint"]
        if frame["phase"] == "execute":
            _, assistant, _, _ = round_facts(storage, parent, facts["tasks"])
            call = next(
                c
                for c in assistant.tool_calls
                if c.provider_correlation_id == child["input"]["callId"]
            )
            catalog.validate_intent(frame["intent"], call.tool_name)


def _frontier(row: Tree) -> str | None:
    """The route of a frontier that is not a pending blocked checkpoint."""
    state = row["state"]
    if state["status"] not in ("pending", "running"):
        return "other"
    phase = (
        state["checkpoint"].get("phase") if type(state["checkpoint"]) is dict else None
    )
    if phase == "execute":
        return "c1"  # A failed block write leaves a running execute (C1).
    if phase == "settle":
        return "settle"  # A saved settle uses ordinary settlement.
    if phase != "blocked" or state["status"] != "pending":
        return "other"
    return None


def _receipt_class(
    raw: object, row: Tree, frame: Tree, call: AgentToolCall, catalog: RecoveryCatalog
) -> str:
    memo = row.get("memos", {}).get(MEMO)
    try:
        saved, outcome = receipt(raw)
        if saved["call"] != row["input"]:
            raise ValueError
        match_result(outcome.result, call)
        final = saved["intent"]
        if final is None:
            # A real pre-intent outcome: bound by the child's own committed
            # key, never alongside a prepared frame.
            if frame["intent"] is not None or type(memo) is not str:
                raise ValueError
            if memo != saved["key"]:
                raise ValueError
            return PRE_INTENT_RECEIPT
        if (
            frame["intent"] is not None
            and OwnedJson(frame["intent"]) != OwnedJson(final)
            or memo is not None
            and memo != saved["key"]
        ):
            raise ValueError
        catalog.validate_intent(final, call.tool_name)
    except (ValueError, TypeError, KeyError, IndexError):
        return REPAIR
    return RECEIPT


def classify(
    storage: Storage, facts: Tree, catalog: RecoveryCatalog
) -> BlockedEvidence:
    """Apply the stored-evidence table in order; read-only, no side effects.

    A broken or ambiguous graph refuses with a fixed code and is never a class.
    """
    try:
        return _classify(storage, facts, catalog)
    except ResolutionError:
        raise
    except (ValueError, TypeError, KeyError, IndexError, StopIteration):
        raise ResolutionError("incompatible") from None


def _classify(
    storage: Storage, facts: Tree, catalog: RecoveryCatalog
) -> BlockedEvidence:
    row = facts["task"]
    if not tool_row(row):
        raise ResolutionError("not_supported")
    if decision_nonces(storage, row["conversationId"], row["id"]):
        return BlockedEvidence(DECIDED)
    route = _frontier(row)
    if route is not None:
        return BlockedEvidence(ROUTE, route)
    call, snapshot = verify_graph(storage, facts)
    catalog.next_snapshot(facts["header"], row["conversationId"], snapshot)
    catalog_admission(storage, facts, catalog)
    frame = checkpoint(row["state"]["checkpoint"])
    found = facts["receipt"]
    if found is not None and found["version"] != RECEIPT_DOC.version:
        # An unknown document version, even with an empty value.
        return BlockedEvidence(REPAIR, None, call, snapshot)
    raw = {} if found is None else found["value"]
    if type(raw) is not dict or raw:
        action = _receipt_class(raw, row, frame, call, catalog)
        return BlockedEvidence(action, None, call, snapshot)
    final = frame["intent"]
    memo = row.get("memos", {}).get(MEMO)
    if memo is not None and (type(memo) is not str or not memo):
        raise ResolutionError("incompatible")
    if final is None:
        return BlockedEvidence(
            WITNESS, "keyless" if memo is None else "keyed", call, snapshot
        )
    if final["call"] != row["input"] or memo is not None and memo != final["key"]:
        raise ResolutionError("incompatible")
    catalog.validate_intent(final, call.tool_name)
    return BlockedEvidence(INTERRUPTED, None, call, snapshot)
