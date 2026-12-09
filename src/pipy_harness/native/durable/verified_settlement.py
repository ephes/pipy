"""Session-line staging and scheduler settlement of an original witness."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentToolCall
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .adjudication import document_identity, fingerprint
from .adjudication_policy import capture
from .codec import OwnedJson
from .generation import message_entry
from .generation_tasks import generation_row, tool_row
from .historical_evidence import (
    VERIFICATION,
    _unclaimed,
    competing_carriers,
    decisions,
    verify_graph,
)
from .inspection_read import peek_document, round_facts, tasks
from .records import EntryRecord, TaskRecord, shape
from .recovery_catalog import HEADER, RecoveryCatalog
from .resolution_policy import leaf
from .resolution_read import capture_facts
from .resolution_values import ResolutionError
from .scheduler import TaskTx
from .session_core import SyncTx
from .storage import Storage
from .tool_execution import RECEIPT_DOC
from .tool_values import checkpoint, refuse
from .verification_witness import Witness, _digest, bind_witness
from .verified_failure import (
    CARRIER,
    ERRORS,
    REFERENCE,
    entry_failure,
    failure,
    marked,
    needs_check,
    nonce,
    projection,
    verified_error,
)

Tree = dict[str, Any]


def stage_witness(
    tx: SyncTx,
    storage: Storage,
    facts: Tree,
    catalog: RecoveryCatalog,
    witness: Witness,
    reference: str,
) -> None:
    """Stage only on the committing line. Public admission and ACK belong to DE13g."""
    nonce(reference)
    row = facts["task"]
    cid = row["conversationId"]
    if peek_document(storage, VERIFICATION, cid, key=reference) is not None:
        raise ResolutionError("conflict")
    if OwnedJson(capture(storage, row["id"], facts["header"])) != OwnedJson(facts):
        raise ResolutionError("stale")
    decision = bind_witness(storage, facts, catalog, witness)
    original = cast(Tree, witness.attempt.thaw())
    retained = {"output": "", "details": {"present": False}, "diagnostics": []}
    progress = facts["progress"]
    if progress is not None and progress["value"]:
        retained = {k: progress["value"][k] for k in retained}
    fact = failure(
        {
            "version": 1,
            "decision": decision,
            "call": row["input"],
            "tool": original["tool"],
            "retained": retained,
        }
    )
    if REFERENCE in row.get("memos", {}):
        refuse()
    token = tx.doc(HEADER)
    if OwnedJson(token.snapshot().thaw()) != OwnedJson(facts["header"]):
        raise ResolutionError("stale")
    audit = tx.doc(VERIFICATION, conversation_id=cid, key=reference, seed=None)
    token["verification"] = 1
    audit.update(
        {
            "version": 1,
            "action": "verify",
            "nonce": reference,
            "proposal": {
                "task_id": row["id"],
                "witness": {
                    "source": witness.source,
                    "id": witness.record_id,
                    "digest": witness.digest,
                },
            },
            "source": row,
            "round": facts["round"]["value"],
            "decision": decision,
            "failure": fingerprint(fact),
            "receipt": _empty_identity(facts["receipt"]),
        }
    )
    tx.set_task(
        {
            **row,
            "memos": {**row.get("memos", {}), REFERENCE: reference},
            "state": {
                "status": "pending",
                "checkpoint": {
                    "version": 1,
                    "phase": "settle",
                    "nonce": reference,
                    "failure": fact,
                },
            },
        }
    )


def _empty_identity(found: Tree | None) -> Tree | None:
    if found is None:
        return None
    if found["version"] != RECEIPT_DOC.version or found["value"] != {}:
        refuse()
    return document_identity(found)


def bound_audit(storage: Storage, row: Tree, reference: str) -> Tree:
    cid = row["conversationId"]
    if not marked(storage):
        refuse()
    if decisions(storage, cid, row["id"]) != [(VERIFICATION.kind, reference)]:
        refuse()
    found = peek_document(storage, VERIFICATION, cid, key=nonce(reference))
    if found is None:
        refuse()
    audit = cast(
        Tree,
        shape(
            found["value"],
            {
                "version",
                "action",
                "proposal",
                "source",
                "round",
                "decision",
                "failure",
                "nonce",
                "receipt",
            },
        ),
    )
    source = cast(Tree, TaskRecord(audit["source"]).to_tree())
    witness = shape(audit["proposal"]["witness"], {"source", "id", "digest"})
    if type(witness["id"]) is not str or not witness["id"]:
        refuse()
    _digest(witness["digest"])
    frame = checkpoint(source["state"]["checkpoint"])
    if (
        type(audit["version"]) is not int
        or audit["version"] != 1
        or audit["action"] != "verify"
        or audit["nonce"] != reference
        or audit["decision"] not in ERRORS
        or witness["source"] not in ("journal", "effect")
        or witness["source"] == "journal"
        and audit["decision"] != "not_applied"
        or any(
            OwnedJson(source.get(k)) != OwnedJson(row.get(k))
            for k in ("id", "input", "kind", "owner", "conversationId")
        )
        or not tool_row(source)
        or not tool_row(row)
        or row["version"] != source["version"]
        and (source["version"], row["version"]) != (2, 3)
        or source["state"]["status"] != "pending"
        or frame["phase"] != "blocked"
        or frame["intent"] is not None
        or OwnedJson(frame["call"]) != OwnedJson(row["input"])
    ):
        refuse()
    return audit


def _aborting_call(storage: Storage, facts: Tree) -> AgentToolCall:
    """Check the decided leaf after abort has marked the parent and its children."""
    from .tool_graph import _parent_leaf_round

    row, rows = facts["task"], facts["tasks"]
    parent = next((r for r in rows if r["id"] == row["owner"]), None)
    if (
        parent is None
        or not parent["abortRequested"]
        or parent["background"]
        or parent.get("abandonOnRestart")
    ):
        refuse()
    leaf(facts, aborting=True)
    doc, assistant, snapshot, _ = round_facts(storage, parent, rows)
    value = doc["value"]
    if not _parent_leaf_round(parent, value, rows, facts["conversations"]):
        refuse()
    for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
        if slot.get("taskId") == row["id"] and snapshot.authorizes(call.tool_name):
            return call
    refuse()


def pending(storage: Storage, row: Tree) -> Tree:
    reference = row.get("memos", {}).get(REFERENCE)
    frame = checkpoint(row["state"]["checkpoint"])
    if (
        row["state"]["status"] not in ("pending", "running")
        or reference is None
        or frame.get("nonce") != reference
        or frame["phase"] != "settle"
    ):
        refuse()
    audit = bound_audit(storage, row, reference)
    fact = cast(Tree, frame["failure"])
    if (
        fingerprint(fact) != audit["failure"]
        or fact["decision"] != audit["decision"]
        or fact["call"] != row["input"]
        or OwnedJson({k: v for k, v in row["memos"].items() if k != REFERENCE})
        != OwnedJson(audit["source"].get("memos", {}))
        or _empty_identity(
            peek_document(storage, RECEIPT_DOC, row["conversationId"], row["id"])
        )
        != audit["receipt"]
    ):
        refuse()
    facts = capture_facts(storage, row["id"])
    facts["tasks"] = tasks(storage)
    if competing_carriers(storage, row, facts["tasks"])[RECEIPT_DOC.kind]:
        refuse()
    facts["task"] = {**row, "state": audit["source"]["state"]}
    if row["abortRequested"]:
        call = _aborting_call(storage, facts)
    else:
        call, _ = verify_graph(storage, facts)
    if (
        fact["tool"] != call.tool_name
        or OwnedJson(facts["round"]["value"]) != OwnedJson(audit["round"])
        or any(r.get("owner") == row["id"] for r in facts["tasks"])
    ):
        refuse()
    _unclaimed(facts, call)
    return fact


async def settle(tx: TaskTx, row: Tree) -> Tree:
    fact = pending(cast(Storage, tx._tx._core._storage), row)
    entry = await tx.append_entry(
        {**message_entry(projection(fact)), "data": {CARRIER: fact}}
    )
    return {
        "status": "terminal",
        "outcome": {
            "status": "failed",
            "error": verified_error(fact),
            "result": {"kind": "model", "entryId": entry.id},
        },
    }


def check_read(
    storage: Storage, row: Tree, rows: list[Tree], by_id: dict[int, EntryRecord]
) -> None:
    """Check the selected verified child using its actual entry or pending frame."""
    from .canonical_codec import decode_canonical
    from .tool_graph import _round_calls, child_result_id

    state = row["state"]
    if state["status"] != "terminal":
        pending(storage, row)
        return
    matches = decisions(storage, row["conversationId"], row["id"])
    if len(matches) != 1 or matches[0][0] != VERIFICATION.kind:
        refuse()
    audit = bound_audit(storage, row, matches[0][1])
    parent = next((r for r in rows if r["id"] == row.get("owner")), None)
    if parent is None or not generation_row(parent):
        refuse()
    assistant_id = row["input"]["assistant"]
    assistant = cast(Tree, by_id[assistant_id].to_tree())
    if (assistant.get("byTaskId"), assistant["conversationId"], assistant["kind"]) != (
        parent["id"],
        row["conversationId"],
        "pi.assistant",
    ) or audit["round"]["assistant"] != assistant_id:
        refuse()
    message = decode_canonical(assistant["model"][0])
    snapshot = decode_canonical(assistant["data"]["request"])
    if (
        type(message) is not AgentAssistantMessage
        or type(snapshot) is not AgentProviderRequestSnapshot
    ):
        refuse()
    _round_calls(audit["round"], message, snapshot)
    for call, slot in zip(message.tool_calls, audit["round"]["slots"], strict=True):
        if slot.get("taskId") != row["id"]:
            continue
        result = child_result_id(parent, assistant_id, call, slot, rows, by_id)
        if result is None:
            refuse()
        fact = entry_failure(by_id[result].to_tree()["data"])
        if (
            fact is None
            or fact["decision"] != audit["decision"]
            or fingerprint(fact) != audit["failure"]
        ):
            refuse()
        return
    refuse()


def inspect_verified(storage: Storage, row: Tree) -> None:
    # Metadata alone cannot distinguish a damaged terminal link from an
    # ordinary failure. On a marked product also consult this child's decision.
    if not needs_check(row):
        if not _witness_for(storage, row):
            return
        if (
            row["state"]["outcome"]["status"] == "faulted"
            and "result" not in row["state"]["outcome"]
        ):
            return
    from .inspection_read import entries

    cid = row["conversationId"]
    check_read(storage, row, tasks(storage, cid), entries(storage, cid))


def _witness_for(storage: Storage, row: Tree) -> bool:
    cid = row["conversationId"]
    for kind, reference in decisions(storage, cid, row["id"]):
        if kind == VERIFICATION.kind:
            doc = peek_document(storage, VERIFICATION, cid, key=reference)
            if doc is not None and doc["value"]["proposal"]["witness"] is not None:
                return True
    return False


def check_visible_results(storage: Storage, records: Sequence[EntryRecord]) -> None:
    """Check result claims in request/export history, including inherited entries."""
    checked: set[int] = set()
    by_id = {entry.id: entry for entry in records}
    rows_by_conversation: dict[int, list[Tree]] = {}
    for entry in records:
        tree = cast(Tree, entry.to_tree())
        if tree["kind"] != "pi.tool-result":
            continue
        cid, task_id = tree["conversationId"], tree.get("byTaskId")
        if cid not in rows_by_conversation:
            rows_by_conversation[cid] = tasks(storage, cid)
        rows = rows_by_conversation[cid]
        child = next((r for r in rows if r["id"] == task_id), None)
        data = tree.get("data")
        if not (type(data) is dict and CARRIER in data or child and needs_check(child)):
            continue
        if (
            type(task_id) is not int
            or child is None
            or task_id in checked
            or child["state"].get("outcome", {}).get("result", {}).get("entryId")
            != entry.id
        ):
            refuse()
        checked.add(task_id)
        check_read(storage, child, rows, by_id)
