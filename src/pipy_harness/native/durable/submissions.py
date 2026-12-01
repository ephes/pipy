"""Conversation-scoped submission identity and ordinary answer settlement.

Pi durable v1.5.0 (f9a26365), harness/submissions.ts, generation.ts and live.ts.
The first generation names a native run. Its conversation document outlives
the terminal task and retains the ordered input membership.
"""

from __future__ import annotations

from typing import Any

from .documents import DocFamily, define_doc_family
from .records import OMITTED, EntryRecord, SubmissionRecord
from .session_core import AsyncTx, SyncTx

Tree = dict[str, Any]
RUN: DocFamily[object, Tree] = define_doc_family(
    "pipy.run",
    1,
    "conversation",
    lambda _: {},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)


def same_type(record: SubmissionRecord | None, kind: str) -> SubmissionRecord | None:
    if record is not None and record.to_tree()["type"] != kind:
        from .product_values import DurableProductError

        raise DurableProductError("conflict")
    return record


def start_run(
    tx: SyncTx,
    cid: int,
    entry: int,
    generation: int,
    key: str | None,
    *,
    answer: int | None = None,
) -> SubmissionRecord:
    placed = tx.create_submission(
        {
            "conversationId": cid,
            "type": "input",
            "status": "placed",
            "entry": entry,
            "requestId": OMITTED if key is None else key,
            "runId": generation,
        }
    )
    run = tx.doc(RUN, conversation_id=cid, key=str(generation), seed=None)
    if run:
        raise ValueError("Run already exists")
    run.update(
        {
            "runId": generation,
            "taskId": generation,
            "first": entry,
            "inputs": [placed.id],
            "active": answer is None,
        }
    )
    if answer is not None:
        tx.settle_submission(placed.id, {"status": "done", "answer": answer})
    return placed


async def append_answer(
    tx: AsyncTx, cid: int, generation: int, draft: Tree
) -> EntryRecord:
    run = await tx.doc(RUN, conversation_id=cid, key=str(generation), seed=None)
    if (
        run["taskId"] != generation
        or run["runId"] != generation
        or run["active"] is not True
    ):
        raise ValueError("Incompatible generation run")
    ids = list(run["inputs"])
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Invalid run membership")
    for sid in ids:
        record = await tx.submission(sid)
        fields = {} if record is None else record.to_tree()
        if (
            fields.get("conversationId"),
            fields.get("runId"),
            fields.get("type"),
            fields.get("status"),
        ) != (cid, generation, "input", "placed"):
            raise ValueError("Invalid placed input")
    entry = await tx.append_entry(cid, draft)
    for sid in ids:
        tx.settle_submission(sid, {"status": "done", "answer": entry.id})
    run["active"] = False
    return entry
