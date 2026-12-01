"""Conversation-scoped submission identity and ordinary answer settlement.

Pi durable v1.5.0 (f9a26365), harness/submissions.ts, generation.ts and live.ts.
The first generation names a native run. Its conversation document outlives
the terminal task and retains the ordered input membership.
"""

from __future__ import annotations

from typing import Any, cast

from .documents import Doc, DocFamily, define_doc, define_doc_family
from .generation_transport import owned_call
from .records import OMITTED, EntryRecord, SubmissionId, SubmissionRecord
from .session_core import AsyncTx, CommitPublication, Session, SyncTx
from .storage import Storage, StorageWrite, TaskQuery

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
# Pi ``pi.live.runFailure``: the newest run that ended without an answer.
LIVE: Doc[Tree] = define_doc(
    "pipy.live",
    1,
    "conversation",
    dict,
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)


def request_key(request_id: str | None) -> str | None:
    if request_id is None:
        return None
    if type(request_id) is not str:
        from .product_values import DurableProductError

        raise DurableProductError("invalid_request")
    # Pi strings compare by UTF-16 units, including explicit surrogate pairs.
    return request_id.encode("utf-16-be", "surrogatepass").decode(
        "utf-16-be", "surrogatepass"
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
    clear_failure: bool = False,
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
    if clear_failure:
        # Pi startRun: a run started outside a failed run's commit clears it.
        # Callers peek first, so admission creates no empty document.
        del tx.doc(LIVE, conversation_id=cid)["runFailure"]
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
    tx: AsyncTx,
    cid: int,
    generation: int,
    draft: Tree,
    modes: tuple[str, str],
    *,
    boundary: bool = True,
) -> EntryRecord:
    """Pi answer(): the answer settles the run, then the final boundary.

    Its selected users start a successor run in the same commit.
    """
    from .inbox import apply_boundary, prepare_boundary, queue_modes

    run = await active_run(tx, cid, generation)
    prepared = await prepare_boundary(tx, cid, queue_modes(modes)) if boundary else None
    entry = await tx.append_entry(cid, draft)
    await end_run(tx, cid, run, answer=entry.id)
    if prepared is not None:
        placed = await apply_boundary(tx, prepared, "final")
        if placed.users:
            await start_successor(tx, cid, placed.users, placed.first)
    return entry


def scoped_record(storage: Storage, cid: int, sid: int) -> SubmissionRecord | None:
    record = storage.submission(SubmissionId(sid))
    if record is not None and record.to_tree()["conversationId"] == cid:
        return record
    return None


async def wait_submission(session: Session, cid: int, sid: int) -> SubmissionRecord:
    """Read or attach on one line grant; only the selected publication can resolve it."""
    from .product_values import DurableProductError

    def initial() -> SubmissionRecord | None:
        record = scoped_record(session._owner.storage, cid, sid)
        if record is None:
            raise DurableProductError("not_found")
        return record if record.to_tree()["status"] in ("done", "unanswered") else None

    def settled(publication: CommitPublication) -> SubmissionRecord | None:
        for change in publication.changes:
            if isinstance(change, StorageWrite):
                write = change.to_tree()
                if write["type"] == "submission":
                    value = write["value"]
                    if (
                        isinstance(value, dict)
                        and value["id"] == sid
                        and value["conversationId"] == cid
                        and value["status"] in ("done", "unanswered")
                    ):
                        return SubmissionRecord(value)
        return None

    return await session._wait_on_line(lambda: owned_call(initial), settled)


async def active_run(tx: AsyncTx, cid: int, generation: int) -> Any:
    """The run this generation controls, validated before any table write."""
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
    return run


async def end_run(
    tx: AsyncTx,
    cid: int,
    run: Any,
    *,
    answer: int | None = None,
    reason: str | None = None,
) -> None:
    """Pi endRun: settle every input; without an answer record runFailure."""
    ids = list(run["inputs"])
    if answer is not None:
        for sid in ids:
            tx.settle_submission(sid, {"status": "done", "answer": answer})
    else:
        assert reason is not None
        for sid in ids:
            tx.settle_submission(sid, {"status": "unanswered", "reason": reason})
        failure: Tree = {"taskId": run["taskId"], "inputs": ids, "reason": reason}
        if "first" in run:
            failure["first"] = run["first"]
        (await tx.doc(LIVE, conversation_id=cid))["runFailure"] = failure
    run["active"] = False


async def start_successor(
    tx: AsyncTx,
    cid: int,
    users: tuple[Any, ...],
    first: int | None,
    *,
    keep_failure: bool = False,
) -> int:
    """Pi startRun: a new generation, identified by its own ID, takes the users.

    It is created after their entries, so the run ID follows its inputs.
    """
    from .canonical_codec import decode_canonical, encode_canonical
    from .product_binding import seed
    from .recovery_catalog import HEADER
    from .resolution import GENERATION_ADMISSION

    binding = await tx.doc(HEADER)
    template = decode_canonical(cast(Tree, binding.snapshot().thaw())["template"])
    task_id = await tx.create_task(
        GENERATION_ADMISSION,
        encode_canonical(seed(cast(Any, template), users[0].message)),
        ownership={"kind": "conversation"},
        conversation_id=cid,
    )
    for user in users:
        tx.place_submission(user.id, user.entry, run_id=task_id)
    run = await tx.doc(RUN, conversation_id=cid, key=str(task_id), seed=None)
    if run:
        raise ValueError("Run already exists")
    run.update(
        {
            "runId": task_id,
            "taskId": task_id,
            "first": users[0].entry if first is None else first,
            "inputs": [user.id for user in users],
            "active": True,
        }
    )
    binding["latest_generation"] = task_id
    if not keep_failure:
        live = await tx.doc(LIVE, conversation_id=cid)
        if "runFailure" in live:
            del live["runFailure"]
    return task_id


async def idle_boundary(tx: AsyncTx, cid: int, modes: tuple[str, str]) -> bool:
    """Run a deferred final boundary for an idle conversation's queued items.

    A run can end while its boundary is withheld (a recovery resume under a
    narrowed catalog). Pi's idle admission places the queued items and starts
    the next run; the product does it before an explicit resume selects.
    """
    from .inbox import apply_boundary, prepare_boundary, queue_modes
    from .recovery_catalog import HEADER

    binding = cast(Tree, (await tx.doc(HEADER)).snapshot().thaw())
    latest = binding.get("latest_generation")
    if latest is None:
        return False
    run = await tx.doc(RUN, conversation_id=cid, key=str(latest), seed=None)
    if run["active"] is not False:
        return False
    # Only an idle store: any live task, foreign ones included, leaves the
    # items queued for the resume's own ownership preflight to refuse.
    cursor = None
    while True:
        page = await tx.scan_tasks(TaskQuery({}), 64, cursor)
        if any(
            cast(Tree, row.to_tree())["state"]["status"] != "terminal"
            for row in page.items
        ):
            return False
        cursor = page.next
        if cursor is None:
            break
    prepared = await prepare_boundary(tx, cid, queue_modes(modes))
    placed = await apply_boundary(tx, prepared, "final")
    if placed.users:
        await start_successor(tx, cid, placed.users, placed.first)
    return bool(placed.users)
