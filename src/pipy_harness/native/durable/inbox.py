"""Private conversation inbox admission and withdrawal (Pi durable v1.5.0).

Called inside a Session transaction. DE19b owns the boundary that consumes
these items and the product entry point for busy input.
"""

from __future__ import annotations

from typing import Any, Literal, cast

from .codec import OwnedJson
from .documents import Doc, define_doc
from .generation_tasks import GENERATION_NAME
from .product_values import DurableProductError
from .records import OMITTED, SubmissionRecord, entry_draft, safe_integer
from .session_core import SyncTx
from .storage import TaskQuery
from .submissions import request_key, same_type

Mode = Literal["steer", "followUp", "write"]
INBOX: Doc[dict[str, Any]] = define_doc(
    "pi.inbox",
    1,
    "conversation",
    lambda: {"items": []},
    "latest",
    "initial",
    checkpoint_when=lambda value, _ops, _info: (
        not cast(dict[str, Any], value.thaw())["items"]
    ),
)


def _busy(tx: SyncTx, cid: int) -> bool:
    query = TaskQuery(
        {"conversationId": cid, "kind": GENERATION_NAME, "order": "descending"}
    )
    cursor = None
    while True:
        page = tx.scan_tasks(query, 64, cursor)
        if any(
            cast(dict[str, Any], row.to_tree()["state"])["status"] != "terminal"
            for row in page.items
        ):
            return True
        cursor = page.next
        if cursor is None:
            return False


def _input_entry(mode: Mode, entry: object) -> dict[str, Any]:
    if entry is None:
        return {}
    if mode == "write" or type(entry) is not dict:
        raise DurableProductError("invalid_request")
    kind = entry.get("kind")
    if type(kind) is not str or not kind or kind.startswith("pi."):
        raise DurableProductError("invalid_request")
    # Only the application's kind and display data accompany a queued input.
    picked = {k: entry[k] for k in ("kind", "data") if k in entry}
    return {"entry": picked}


def admit(
    tx: SyncTx,
    cid: int,
    mode: Mode,
    payload: object,
    *,
    request_id: str | None = None,
    input_entry: object = None,
) -> SubmissionRecord:
    """Return a known submission or atomically append/queue one private draft."""
    if mode not in ("steer", "followUp", "write"):
        raise DurableProductError("invalid_request")
    extra = _input_entry(mode, input_entry)
    kind = "write" if mode == "write" else "input"
    key = request_key(request_id)
    if key is not None:
        known = same_type(tx.submission_by_request(cid, key), kind)
        if known is not None:
            return known
    extra = cast(dict[str, Any], OwnedJson(extra).thaw())
    payload = OwnedJson(payload).thaw()
    fields = {
        "conversationId": cid,
        "type": kind,
        "requestId": key if key is not None else OMITTED,
    }
    items = tx.doc(INBOX, conversation_id=cid)["items"]
    if mode == "write":
        entry = entry_draft(payload)
        reset_queued = any(
            item["mode"] == "write" and item["entry"].get("head") == "self"
            for item in items
        )
        display_only = not ({"model", "head", "edits"} & entry.keys())
        if (display_only and not reset_queued) or (not items and not _busy(tx, cid)):
            return _append_write(tx, cid, fields, entry)
    elif not items and not _busy(tx, cid):
        # Idle input needs DE18b's placement and run admission in its own commit.
        raise DurableProductError("not_supported")
    row = tx.create_submission({**fields, "status": "queued"})
    member = "entry" if kind == "write" else "content"
    items.append({"id": row.id, "mode": mode, member: payload, **extra})
    return row


def _append_write(
    tx: SyncTx, cid: int, fields: dict[str, Any], entry: dict[str, object]
) -> SubmissionRecord:
    head = entry.get("head")
    if type(head) is int:
        marker = tx.latest_head_marker(cid)
        if marker is not None and head < safe_integer(marker.to_tree()["head"]):
            return tx.create_submission(
                {**fields, "status": "unanswered", "reason": "stale"}
            )
    written = tx.append_entry(cid, entry)
    return tx.create_submission({**fields, "status": "done", "entry": written.id})


def withdraw(
    tx: SyncTx, cid: int, sid: int
) -> Literal["not_found", "already_placed", "settled", "aborted"]:
    record = tx.submission(sid)
    if record is None or record.to_tree()["conversationId"] != cid:
        return "not_found"
    status = record.to_tree()["status"]
    if status == "placed":
        return "already_placed"
    if status != "queued":
        return "settled"
    items = tx.doc(INBOX, conversation_id=cid)["items"]
    for i, item in enumerate(items):
        if item["id"] == sid:
            del items[i]
            tx.settle_submission(sid, {"status": "unanswered", "reason": "aborted"})
            return "aborted"
    raise DurableProductError("incompatible")
