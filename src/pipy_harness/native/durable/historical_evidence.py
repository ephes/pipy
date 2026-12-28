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

from pipy_harness.native.agent.messages import AgentToolCall, AgentToolResultMessage
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from . import tool_recovery
from .canonical_codec import decode_canonical
from .changed_frontier import changed_frontier
from .codec import OwnedJson
from .documents import DocFamily, define_doc_family
from .generation_tasks import tool_row
from .inspection_read import conversations, round_facts
from .product_binding import owns_round
from .records import DocumentId, safe_integer, shape
from .recovery_catalog import RecoveryCatalog
from .resolution_policy import _prefix, leaf
from .resolution_values import ResolutionError
from .storage import DocumentQuery, Storage
from .tool_execution import PROGRESS_DOC, RECEIPT_DOC
from .tool_graph import _parent_leaf_round, nested_child
from .tool_progress_values import progress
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
# DE13e: the verifier's own private first-winner audit, keyed by nonce. A
# separate family, so C2's audit version stays readable; every decision
# fence consults both families (``decisions``).
VERIFICATION: DocFamily[None, Tree] = define_doc_family(
    "pipy.operator.verification",
    1,
    "conversation",
    lambda _: {},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)
FAMILIES = {AUDIT.kind: AUDIT, VERIFICATION.kind: VERIFICATION}
PROPOSALS = {AUDIT.kind: {"task_id"}, VERIFICATION.kind: {"task_id", "witness"}}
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
    # The validated interrupted synthesis inputs (``interrupted`` only).
    recovery: tool_recovery.Recovery | None = None

    def to_tree(self) -> Tree:
        return {"action": self.action, "detail": self.detail}


def decisions(storage: Storage, cid: int, task_id: int) -> list[tuple[str, str]]:
    """Every explicit decision audit of the conversation naming this task.

    Both decision families count: C2's adjudication and DE13e's verification,
    as ``(kind, nonce)``. An audit names a task by its proposal's integer
    ``task_id``; one naming another task is not this task's concern. An audit
    without a readable ``task_id`` may be this task's decision and refuses, as
    does one naming this task without an exact proposal and a nonce key.
    """
    found: list[tuple[str, str]] = []
    for kind, keys in PROPOSALS.items():
        cursor = None
        while True:
            page = storage.scan_documents(
                DocumentQuery(
                    {
                        "scope": {"kind": "conversation", "conversationId": cid},
                        "at": "current",
                        "kind": kind,
                    }
                ),
                128,
                cursor,
            )
            for row in page.items:
                record = row.to_tree()
                stored = storage.document(DocumentId(safe_integer(record["id"])))
                value = None if stored is None else stored.to_tree()["value"]
                proposal = value.get("proposal") if type(value) is dict else None
                named = None if type(proposal) is not dict else proposal.get("task_id")
                if type(named) is not int:
                    # Unreadable: it may be this task's decision, so it refuses.
                    raise ResolutionError("incompatible")
                if named != task_id:
                    continue
                shape(proposal, keys)
                nonce = record.get("key")
                if (
                    type(nonce) is not str
                    or re.fullmatch("[0-9a-f]{32}", nonce) is None
                ):
                    raise ResolutionError("incompatible")
                found.append((kind, nonce))
            cursor = page.next
            if cursor is None:
                break
    return found


def task_decisions(storage: Storage, row: Tree) -> list[tuple[str, str]]:
    """A surviving verified-settle memo requires its unique original audit."""
    from .verified_failure import REFERENCE

    found = decisions(storage, row["conversationId"], row["id"])
    memos = row.get("memos", {})
    if REFERENCE in memos and found != [(VERIFICATION.kind, memos[REFERENCE])]:
        raise ResolutionError("incompatible")
    return found


def _current(storage: Storage, scope: Tree, kind: str) -> list[Tree]:
    rows: list[Tree] = []
    cursor = None
    while True:
        page = storage.scan_documents(
            DocumentQuery({"scope": scope, "at": "current", "kind": kind}),
            128,
            cursor,
        )
        rows += [row.to_tree() for row in page.items]
        cursor = page.next
        if cursor is None:
            return rows


def _names_call(storage: Storage, record: Tree, task: Tree) -> bool:
    stored = storage.document(DocumentId(safe_integer(record["id"])))
    value = None if stored is None else stored.to_tree()["value"]
    call = value.get("call") if type(value) is dict else None
    return type(call) is dict and (call.get("assistant"), call.get("callId")) == (
        task["input"]["assistant"],
        task["input"]["callId"],
    )


def competing_carriers(storage: Storage, task: Tree, rows: list[Tree]) -> Tree:
    """Receipt and progress documents that compete with the child's singleton.

    Any at the session or a conversation scope, any keyed (malformed) address
    or extra document under the child, and any under another task whose
    payload names the child's call. Captured with the facts, so a carrier that
    appears before the commit makes the decision ``stale``.
    """
    found: Tree = {RECEIPT_DOC.kind: [], PROGRESS_DOC.kind: []}
    if not tool_row(task) or task["input"].get("kind") != "model":
        return found  # Not a target; the classifier refuses it first.
    scopes = [{"kind": "session"}] + [
        {"kind": "conversation", "conversationId": c["id"]}
        for c in conversations(storage)
    ]
    for kind in (RECEIPT_DOC.kind, PROGRESS_DOC.kind):
        competing = [r for scope in scopes for r in _current(storage, scope, kind)]
        for other in rows:
            for record in _current(
                storage, {"kind": "task", "taskId": other["id"]}, kind
            ):
                if other["id"] == task["id"]:
                    if "key" in record:
                        competing.append(record)
                elif _names_call(storage, record, task):
                    competing.append(record)
        found[kind] = sorted(
            ({k: v for k, v in r.items() if k != "createdAt"} for r in competing),
            key=lambda r: r["id"],
        )
    return found


def _single(facts: Tree, kind: str) -> bool:
    return not facts["carriers"][kind]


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
    bound = frame["call"] if frame["intent"] is None else frame["intent"]["call"]
    if bound != row["input"]:
        raise ResolutionError("incompatible")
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
        # Stricter than the product's preflight on purpose: a sibling that is
        # parked, or would run again, is no settled evidence.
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
            catalog.validate_intent(
                frame["intent"], call.tool_name, woken="wake" in frame
            )
    # The shared changed-catalog frontier predicate (DE13e): no unstarted
    # slot and no recorded or projected ``terminate`` in the round.
    changed_frontier(storage, parent, facts["tasks"], catalog, row["id"])


def _memo(row: Tree) -> str | None:
    """The child's committed call key; a present malformed value refuses."""
    memos = row.get("memos", {})
    if type(memos) is not dict:
        raise ResolutionError("incompatible")
    if MEMO not in memos:
        return None
    memo = memos[MEMO]
    if type(memo) is not str or not memo:
        raise ResolutionError("incompatible")
    return memo


def claims_slot(entry: Tree, row: Tree) -> bool:
    """An entry names the original child or its exact assistant/call slot."""
    if entry.get("kind") != "pi.tool-result":
        return False
    if entry.get("byTaskId") == row["id"]:
        return True
    data = entry.get("data")
    if type(data) is not dict:
        return False
    slot = (row["input"]["assistant"], row["input"]["callId"])
    for carrier in (
        data,
        data.get("nativeToolReceipt"),
        data.get("nativeVerifiedFailure"),
    ):
        call = carrier.get("call") if type(carrier) is dict else None
        if type(call) is dict and (call.get("assistant"), call.get("callId")) == slot:
            return True
    return False


def _unclaimed(facts: Tree, call: AgentToolCall) -> None:
    """No result entry may already claim the blocked child's slot.

    A claim is the child's task, the slot's assistant and call ID in either
    carrier, or a result of this round correlated to the same call.
    """
    row = facts["task"]
    for entry in facts["entries"]:
        if entry.get("kind") != "pi.tool-result":
            continue
        if claims_slot(entry, row):
            raise ResolutionError("incompatible")
        if entry["id"] > row["input"]["assistant"]:
            # Only this leaf round's results follow its assistant entry.
            model = entry.get("model")
            message = (
                decode_canonical(model[0])
                if type(model) is list and len(model) == 1
                else None
            )
            if (
                type(message) is not AgentToolResultMessage
                or message.provider_correlation_id == call.provider_correlation_id
            ):
                raise ResolutionError("incompatible")


def _progress_doc(storage: Storage, facts: Tree) -> Tree | None:
    retained = facts.get("progress")
    if not _single(facts, PROGRESS_DOC.kind) or (
        retained is not None and retained["version"] != PROGRESS_DOC.version
    ):
        raise ResolutionError("incompatible")
    return cast(Tree | None, retained)


def _bound_progress(storage: Storage, facts: Tree, memo: str | None) -> None:
    """Retained progress of an intent-less call must name its call and key."""
    retained = _progress_doc(storage, facts)
    if retained is None or retained["value"] == {}:
        return
    value = cast(Tree, progress(retained["value"]).thaw())
    if value["call"] != facts["task"]["input"] or value["key"] != memo:
        raise ResolutionError("incompatible")


def _owns_work(facts: Tree) -> bool:
    """Live owned work, other than its own ended nested calls (DE25d)."""
    row = facts["task"]
    return any(
        r.get("owner") == row["id"]
        and not (nested_child(r, row["id"]) and r["state"]["status"] == "terminal")
        for r in facts["tasks"]
    ) or any(
        c.get("owner", {}).get("taskId") == row["id"] for c in facts["conversations"]
    )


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
    memo = _memo(row)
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
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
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
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        StopIteration,
    ):
        raise ResolutionError("incompatible") from None


def _decided(storage: Storage, facts: Tree) -> bool:
    """A validated decision exists; an unvalidated audit refuses."""
    from .adjudication import winner

    row = facts["task"]
    found = task_decisions(storage, row)
    if len(found) > 1:
        raise ResolutionError("incompatible")  # an ambiguous winner
    for kind, nonce in found:
        if (
            winner(
                storage,
                facts["header"],
                row["id"],
                nonce,
                FAMILIES[kind],
                compare_proposal=False,
            )
            is None
        ):
            raise ResolutionError("incompatible")
    return bool(found)


def _stored_receipt(
    storage: Storage,
    facts: Tree,
    frame: Tree,
    call: AgentToolCall,
    catalog: RecoveryCatalog,
) -> str | None:
    """The class a stored receipt decides, or None for absent/exact ``{}``."""
    row, found = facts["task"], facts["receipt"]
    if not _single(facts, RECEIPT_DOC.kind):
        return REPAIR  # A malformed address or a competing carrier.
    if found is not None and found["version"] != RECEIPT_DOC.version:
        return REPAIR  # An unknown document version, even with ``{}``.
    raw = {} if found is None else found["value"]
    if type(raw) is not dict or raw:
        found = _receipt_class(raw, row, frame, call, catalog)
        # The frontier predicate's projection of the target's own supported
        # winner: under a changed catalog a ``terminate`` refuses (DE13e).
        if (
            found != REPAIR
            and not catalog.unchanged
            and receipt(raw)[1].result.terminate
        ):
            raise ResolutionError("incompatible")
        return found
    return None


def _classify(
    storage: Storage, facts: Tree, catalog: RecoveryCatalog
) -> BlockedEvidence:
    row = facts["task"]
    if not tool_row(row):
        raise ResolutionError("not_supported")
    if _decided(storage, facts):
        return BlockedEvidence(DECIDED)
    route = _frontier(row)
    if route is not None:
        return BlockedEvidence(ROUTE, route)
    call, snapshot = verify_graph(storage, facts)
    _unclaimed(facts, call)
    catalog.next_snapshot(facts["header"], row["conversationId"], snapshot)
    catalog_admission(storage, facts, catalog)
    frame = checkpoint(row["state"]["checkpoint"])
    memo = _memo(row)  # A malformed memo refuses before any receipt class.
    stored = _stored_receipt(storage, facts, frame, call, catalog)
    if stored is not None:
        return BlockedEvidence(stored, None, call, snapshot)
    final = frame["intent"]
    if final is None:
        _bound_progress(storage, facts, memo)
        return BlockedEvidence(
            WITNESS, "keyless" if memo is None else "keyed", call, snapshot
        )
    if memo is not None and memo != final["key"]:
        raise ResolutionError("incompatible")
    catalog.validate_intent(final, call.tool_name)
    if _owns_work(facts):
        raise ResolutionError("incompatible")
    # C1's exact saved-intent/progress/counter validation over a pure phase
    # projection: broken synthesis evidence refuses here, before any class.
    retained = _progress_doc(storage, facts)
    recovery = tool_recovery.classify(
        {
            **row,
            "state": {
                "status": "pending",
                "checkpoint": {"phase": "execute", "version": 1, "intent": final},
            },
        },
        call,
        snapshot,
        cast(Tree, catalog.current.thaw()),
        {},
        {} if retained is None else retained["value"],
    )
    if recovery.retained is None:
        raise ResolutionError("incompatible")
    return BlockedEvidence(INTERRUPTED, None, call, snapshot, recovery)
