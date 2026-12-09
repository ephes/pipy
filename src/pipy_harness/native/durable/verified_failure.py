"""The closed DE13 verified failure and its single model projection."""

from __future__ import annotations

import re
from typing import Any, cast

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.identity import AGENT_TOOL_REQUEST_ID_PREFIX
from pipy_harness.native.agent.messages import AgentToolResultMessage

from .documents import resolve
from .generation_tasks import tool_input, tool_row
from .records import DocumentId, shape
from .storage import Storage
from .tool_output_window import within_bound
from .tool_progress_values import capture_json, detail_value, diagnostics

Tree = dict[str, Any]
CARRIER = "nativeVerifiedFailure"
REFERENCE = "pipy.verified-settle"
ERRORS = {
    "not_applied": "The operation was not applied.",
    "applied": "An effect was recorded. The original tool result is unavailable.",
}


def nonce(value: object) -> str:
    if type(value) is not str or re.fullmatch("[0-9a-f]{32}", value) is None:
        raise ValueError("Invalid verification reference")
    return value


def failure(value: object) -> Tree:
    row = cast(Tree, shape(value, {"version", "decision", "call", "tool", "retained"}))
    tool_input(row["call"])
    if (
        type(row["version"]) is not int
        or row["version"] != 1
        or type(row["decision"]) is not str
        or row["decision"] not in ERRORS
        or type(row["tool"]) is not str
        or not row["tool"]
    ):
        raise ValueError("Invalid verified failure")
    retained = shape(row["retained"], {"output", "details", "diagnostics"})
    capture_json(retained)
    output = retained["output"]
    if type(output) is not str or not within_bound(output):
        raise ValueError("Invalid verified output")
    detail_value(retained["details"])
    diagnostics(retained["diagnostics"], harness=True)
    return row


def verified_frame(value: Tree) -> None:
    shape(value, {"version", "phase", "nonce", "failure"})
    nonce(value["nonce"])
    failure(value["failure"])


def verified_error(row: Tree) -> Tree:
    return {
        "message": ERRORS[row["decision"]],
        "detail": {"reason": "verified", "decision": row["decision"]},
    }


def projection(row: Tree) -> AgentToolResultMessage:
    retained = row["retained"]
    notices = [d.render() for d in diagnostics(retained["diagnostics"], harness=True)]
    text = ERRORS[row["decision"]]
    if notices or retained["output"]:
        text = "\n".join(
            filter(
                None, (retained["output"], "<harness>", *notices, text, "</harness>")
            )
        )
    call_id = row["call"]["callId"]
    request_id = (
        f"{AGENT_TOOL_REQUEST_ID_PREFIX}verified-{row['call']['assistant']}-{call_id}"
    )
    return AgentToolResultMessage(
        request_id,
        row["tool"],
        ProductContent(text),
        call_id,
        is_error=True,
        details=detail_value(retained["details"]),
    )


def entry_failure(data: object) -> Tree | None:
    if type(data) is not dict or CARRIER not in data:
        return None
    shape(data, {CARRIER})
    return failure(data[CARRIER])


def marked(storage: Storage) -> bool:
    from .recovery_catalog import HEADER

    record = storage.find_document(resolve(HEADER)[1])
    stored = None if record is None else storage.document(DocumentId(record.id))
    if stored is None or record is None:
        return False
    document = stored.to_tree()
    if document["record"] != record.to_tree() or document["version"] != HEADER.version:
        return False
    marker = cast(Tree, document["value"]).get("verification")
    return type(marker) is int and marker == 1


def _verified_reason(error: Tree) -> bool:
    detail = error.get("detail")
    return type(detail) is dict and detail.get("reason") == "verified"


def needs_check(row: Tree) -> bool:
    if not tool_row(row):
        return False
    state = row["state"]
    frame = state.get("checkpoint")
    outcome = state.get("outcome", {})
    return (
        REFERENCE in row.get("memos", {})
        or type(frame) is dict
        and "failure" in frame
        and frame.get("phase") == "settle"
        or outcome.get("status") == "failed"
        and _verified_reason(outcome.get("error", {}))
    )
