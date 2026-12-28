"""Conversation-scoped submission identity and ordinary answer settlement.

Pi durable v1.5.0 (f9a26365), harness/submissions.ts, generation.ts and live.ts.
The first generation names a native run. Its conversation document outlives
the terminal task and retains the ordered input membership.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from .documents import Doc, DocFamily, define_doc, define_doc_family
from .generation_transport import owned_call
from .records import (
    OMITTED,
    EntryRecord,
    SubmissionId,
    SubmissionRecord,
    safe_integer,
)
from .session_core import AsyncTx, CommitPublication, Session, SyncTx
from .storage import EntryQuery, Storage, StorageWrite, TaskQuery

if TYPE_CHECKING:
    from .run_ends import RunCut

Tree = dict[str, Any]
T = TypeVar("T")
RUN: DocFamily[object, Tree] = define_doc_family(
    "pipy.run",
    1,
    "conversation",
    lambda _: {},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)
# DE19c: a retry generation's run, keyed by the generation. Written in the
# commit of the operator audit that creates the generation; never retired.
RETRY_RUN: DocFamily[object, Tree] = define_doc_family(
    "pipy.run.retry",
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


def doc_stored(tx: SyncTx | AsyncTx, token: Any, cid: int, key: object = None) -> bool:
    """Whether a document is stored, without staging an empty one.

    Commits on the Session line read the latest committed state; callers use
    this only for documents no earlier step of the same commit creates.
    """
    from .inspection_read import peek_document

    storage = cast(Storage, tx._core._storage)
    return peek_document(storage, token, cid, key=key) is not None


class ForeignTransaction(RuntimeError):
    """Pi ``Error("The transaction belongs to another Session")``."""

    def __init__(self) -> None:
        super().__init__(
            "The transaction belongs to another Session or is not an acommit()"
            " transaction"
        )


async def admit_in(
    session: Session, tx: object, admit: Callable[[AsyncTx], Awaitable[T]]
) -> T:
    """Pi ``Submissions.admit``: the caller's own commit, before a table write.

    Checked on every path, including no-key admissions that read no table,
    and held until ``admit`` returns, so a concurrent admission is refused.
    """
    if not session.owns_transaction(tx):
        raise ForeignTransaction()
    owned = cast(AsyncTx, tx)
    owned._core.admits("submit")
    try:
        result = await admit(owned)
    except BaseException as error:
        # A rejection before any write may be caught; a later failure, also
        # a cancellation, refuses the whole commit.
        owned._core.admitted(error)
        raise
    owned._core.admitted()
    return result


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


async def open_run(
    tx: AsyncTx,
    cid: int,
    entry: int,
    generation: int,
    key: str | None,
    *,
    clear_failure: bool,
    system: str | None = None,
) -> SubmissionRecord:
    """``start_run`` for an idle input admitted on an ``acommit()`` line.

    ``system`` is the run's system record (DE44zc): the prompt its
    ``before_agent_start`` hooks left, which its seed carries."""
    placed = await tx.create_submission(
        {
            "conversationId": cid,
            "type": "input",
            "status": "placed",
            "entry": entry,
            "requestId": OMITTED if key is None else key,
            "runId": generation,
        }
    )
    await write_run(
        tx,
        cid,
        generation,
        [placed.id],
        entry,
        system=system,
        clear_failure=clear_failure,
    )
    return placed


class _Inherited:
    """A run that takes the system record of the run before it (DE44zc)."""


INHERITED = _Inherited()


async def latest_system(tx: AsyncTx, cid: int, latest: object) -> str | None:
    """The system record of the product's latest run (DE44zc): a run a
    boundary or a continue starts keeps it, as the ordinary loop keeps a
    run's prompt for the queued input it takes in and for a continue."""
    if type(latest) is not int or not doc_stored(tx, RUN, cid, str(latest)):
        return None
    run = await tx.doc(RUN, conversation_id=cid, key=str(latest), seed=None)
    return cast("str | None", run.get("system"))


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
    await end_run(tx, cid, run, answer=entry.id, end=entry.id)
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
            # Each waiter checks the head; it thaws only its own submission.
            if (
                isinstance(change, StorageWrite)
                and change.head.type == "submission"
                and change.head.id == sid
            ):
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
            fields.get("status"),
        ) != (cid, generation, "placed") or fields.get("type") not in (
            "input",
            "continue",
        ):
            raise ValueError("Invalid placed input")
    return run


async def end_run(
    tx: AsyncTx,
    cid: int,
    run: Any,
    *,
    answer: int | None = None,
    reason: str | None = None,
    detail: str | None = None,
    settlement: Tree | None = None,
    end: int | None = None,
    last: int | None = None,
    cut: RunCut | None = None,
) -> None:
    """Pi endRun: settle every input; without an answer record runFailure.

    The inputs settle ``unanswered`` with the reason and detail unless an
    explicit ``settlement`` replaces them, as Pi's RunEnd does. ``end`` is
    the run's newest entry, before anything the ending commit places for
    others: a retry's context stops there (DE19c). A retry's ending passes
    it as ``last``, which only the ``onRunEnd`` hooks read.
    """
    from . import run_ends

    last = end if last is None else last
    if end is not None:
        run["end"] = end
    if answer is not None:
        for sid in list(run["inputs"]):
            tx.settle_submission(sid, {"status": "done", "answer": answer})
        run["active"] = False
        run_ends.answered(tx, cid, run, answer, last, cut)
        return
    assert reason is not None
    live = await tx.doc(LIVE, conversation_id=cid)
    end_unanswered(tx, run, live, reason, detail, settlement)
    run_ends.unanswered(tx, cid, run, reason, detail, last)


def end_unanswered(
    tx: SyncTx | AsyncTx,
    run: Any,
    live: Any,
    reason: str,
    detail: str | None = None,
    settlement: Tree | None = None,
) -> None:
    """Settle the run's inputs unanswered and record ``runFailure`` in ``live``."""
    ids = list(run["inputs"])
    if settlement is None:
        settlement = {"status": "unanswered", "reason": reason}
        if detail is not None:
            settlement["detail"] = detail
    for sid in ids:
        tx.settle_submission(sid, settlement)
    failure: Tree = {"taskId": run["taskId"], "inputs": ids, "reason": reason}
    if detail is not None:
        failure["detail"] = detail
    if "first" in run:
        failure["first"] = run["first"]
    live["runFailure"] = failure
    run["active"] = False


AfterFailedRun = Literal["keep", "continue", "withdraw"]
# Pi HarnessSettings.afterFailedRun default.
DEFAULT_AFTER_FAILED_RUN: AfterFailedRun = "keep"
# Pi: the run endings afterFailedRun decides (types.ts AfterFailedRun). An
# abort, a fault, an orphan and a reset leave the queue as it is.
POLICY_REASONS = frozenset(
    (
        "model_error",
        "no_model",
        "interrupted",
        "restart_limit",
        "nothing_to_answer",
        "turn_limit",
        # pipy: the ordinary binding's malformed-call stop (DE44i).
        "tool_malformed",
    )
)


def after_failed_run(value: object) -> AfterFailedRun:
    if type(value) is not str or value not in ("keep", "continue", "withdraw"):
        raise ValueError("afterFailedRun is keep, continue or withdraw")
    return cast(AfterFailedRun, value)


@dataclass(slots=True)
class Failure:
    """What a failed run's end reads before the commit's first table write.

    ``attempt`` is a retry generation (DE19c): its failure is recorded on the
    run its link names and ends that run only while the retry controls it.
    """

    conversation_id: int
    run: Any
    policy: AfterFailedRun | None
    boundary: Any = None
    attempt: Attempt | None = None
    # The newest committed entry when the failure commit started (DE19c).
    tail: int | None = None
    # A run held for its afterRun tasks (DE25c): it answered, so it ends
    # without a run failure, its inputs stay done and the queue stays.
    held: bool = False
    # A run whose answer waited for its onYield tasks (B33): it ends with that
    # answer, its inputs done, and the queue stays.
    answer: int | None = None


async def prepare_failure(
    tx: AsyncTx,
    cid: int,
    task_id: int,
    *,
    policy: AfterFailedRun | None = None,
    modes: tuple[str, str] | None = None,
    row: Tree | None = None,
) -> Failure | None:
    """Pi prepareFailure: the active run ``task_id`` controls, or ``None``.
    ``row`` is the generation's record before its end.

    Only a product run has a run document; other generations end without one.
    ``continue`` reads the final boundary here (table reads precede writes);
    without ``modes`` the boundary is withheld and the queue stays.
    """
    from .hook_tasks import waiting_answer
    from .inbox import prepare_boundary, queue_modes

    if not doc_stored(tx, RUN, cid, str(task_id)):
        attempt = await prepare_attempt(tx, cid, task_id)
        if attempt is None:
            return None
        if attempt.controls and "afterRun" in attempt.run:
            # DE25c2: a retry holding the run it was handed answered already.
            return Failure(cid, attempt.run, None, held=True)
        if attempt.controls:
            answer = yield_answer(attempt.run)
        else:
            # Its run ended before: only the checkpoint names the answer.
            answer = None if row is None else waiting_answer(row)
        return Failure(cid, attempt.run, None, attempt=attempt, answer=answer)
    found = await tx.doc(RUN, conversation_id=cid, key=str(task_id), seed=None)
    if found["active"] is not True:
        return None
    if "afterRun" in found:
        # Pi endRun: a run in afterRun ends without runFailure.
        if found["taskId"] != task_id or found["runId"] != task_id:
            raise ValueError("Incompatible held run")
        return Failure(cid, found, None, held=True)
    run = await active_run(tx, cid, task_id)
    if "yield" in run:
        return Failure(cid, run, None, answer=yield_answer(run))
    boundary = None
    if policy == "continue" and modes is not None:
        boundary = await prepare_boundary(tx, cid, queue_modes(modes))
    newest = await tx.scan_entries(
        EntryQuery({"conversationId": cid, "order": "descending"}), 1
    )
    tail = newest.items[0].id if newest.items else None
    return Failure(cid, run, policy, boundary, tail=tail)


def yield_answer(run: Any) -> int | None:
    """The answer a run waits with in ``yield`` (Pi ``LiveRun.yield``)."""
    if "yield" not in run:
        return None
    return safe_integer(run["yield"]["answer"])


def _run_cut(reason: str) -> RunCut:
    """Pi ``RunCut`` of an answered run's ending."""
    if reason == "aborted":
        return "aborted"
    return "restart_limit" if reason == "restart_limit" else "faulted"


async def end_failed_run(
    tx: AsyncTx,
    failure: Failure | None,
    reason: str,
    *,
    detail: str | None = None,
    settlement: Tree | None = None,
) -> None:
    """Pi endFailedRun: end the run, then apply afterFailedRun to the queue.

    ``withdraw`` settles queued inputs ``run_failed`` and keeps writes;
    ``continue`` applies the final boundary and starts the next run with its
    users in the same commit, which keeps the failure. Nothing to end
    without a ``failure``: the task controls no run (:func:`prepare_failure`).
    """
    from .inbox import apply_boundary, withdraw_queued_inputs

    if failure is None:
        return
    cid = failure.conversation_id
    if failure.held:
        from .run_ends import held_ended

        failure.run["active"] = False
        held_ended(
            tx, cid, failure.run, "aborted" if reason == "aborted" else "faulted"
        )
        return
    if failure.answer is not None:
        await _end_yielding(tx, failure, _run_cut(reason))
        return
    if failure.attempt is not None:
        await record_attempt(
            tx,
            cid,
            failure.attempt,
            reason=reason,
            detail=detail,
            settlement=settlement,
        )
        return
    # What this commit appended so far (an error or aborted answer) is the
    # run's; the boundary below places entries for others.
    own = [e.id for e in tx.staged_entries()]
    if failure.tail is not None:
        own.append(failure.tail)
    await end_run(
        tx,
        cid,
        failure.run,
        reason=reason,
        detail=detail,
        settlement=settlement,
        end=max(own, default=None),
    )
    if failure.policy == "withdraw":
        await withdraw_queued_inputs(tx, cid, "run_failed")
    if failure.boundary is None:
        return
    placed = await apply_boundary(tx, failure.boundary, "final")
    if placed.users:
        await start_successor(tx, cid, placed.users, placed.first, keep_failure=True)


async def _end_yielding(tx: AsyncTx, failure: Failure, cut: RunCut) -> None:
    """End a run in ``yield`` with its answer (Pi ``answerOf``)."""
    run, answer, cid = failure.run, failure.answer, failure.conversation_id
    assert answer is not None
    if "yield" in run:
        # A retry of a run that ended already waited without the mark.
        del run["yield"]
    if failure.attempt is not None:
        await record_attempt(tx, cid, failure.attempt, answer=answer, cut=cut)
        return
    await end_run(tx, cid, run, answer=answer, end=answer, cut=cut)


async def retry_link(tx: AsyncTx, cid: int, task_id: int) -> Tree | None:
    """The run link of retry generation ``task_id`` (DE19c), if it has one."""
    if not doc_stored(tx, RETRY_RUN, cid, str(task_id)):
        return None
    link = await tx.doc(RETRY_RUN, conversation_id=cid, key=str(task_id), seed=None)
    value = cast(Tree, link.snapshot().thaw())
    if (
        type(value.get("runId")) is not int
        or type(value.get("boundary")) is not int
        or type(value.get("chain")) is not list
        or value["chain"][-1:] != [task_id]
    ):
        raise ValueError("Invalid retry run link")
    return value


@dataclass(slots=True)
class Attempt:
    """A retry generation's run, read before the commit's first table write."""

    task_id: int
    run: Any
    controls: bool


async def prepare_attempt(tx: AsyncTx, cid: int, task_id: int) -> Attempt | None:
    """The run a linked retry generation works for (DE19c), or ``None``.

    Reads (and, for a run the retry controls, validates the placed inputs)
    before any table write, as every commit on the Session line must.
    """
    link = await retry_link(tx, cid, task_id)
    if link is None:
        return None
    run = await tx.doc(RUN, conversation_id=cid, key=str(link["runId"]), seed=None)
    if run["runId"] != link["runId"]:
        raise ValueError("Incompatible retry run")
    controls = run["active"] is True and run["taskId"] == task_id
    # A run the retry holds for its afterRun tasks (DE25c2) has done inputs.
    if controls and "afterRun" not in run:
        for sid in list(run["inputs"]):
            record = await tx.submission(sid)
            fields = {} if record is None else record.to_tree()
            if (
                fields.get("conversationId"),
                fields.get("runId"),
                fields.get("status"),
            ) != (cid, run["runId"], "placed"):
                raise ValueError("Invalid placed input")
    return Attempt(task_id, run, controls)


async def record_attempt(
    tx: AsyncTx,
    cid: int,
    attempt: Attempt,
    *,
    answer: int | None = None,
    reason: str | None = None,
    detail: str | None = None,
    settlement: Tree | None = None,
    end: bool = True,
    last: int | None = None,
    cut: RunCut | None = None,
) -> None:
    """Record a retry generation's outcome as an attempt on its run (DE19c).

    A run that already ended keeps its inputs' receipts: Pi settles each
    input once. A run the retry controls (Pi ``handOver`` moved ``taskId``
    to it while the run was active) ends here, as its own generation would
    have ended it; the inbox is left for a later boundary. Without ``end``
    the run stays active: the retry holds it for its afterRun tasks
    (DE25c2), which settled its inputs.
    """
    run = attempt.run
    value: Tree = {"taskId": attempt.task_id}
    if answer is not None:
        value.update({"status": "done", "answer": answer})
    elif settlement is not None:
        value.update(settlement)
    else:
        assert reason is not None
        value.update({"status": "unanswered", "reason": reason})
        if detail is not None:
            value["detail"] = detail
    if "attempts" in run:
        run["attempts"].append(value)
    else:
        run["attempts"] = [value]
    if attempt.controls and end:
        await end_run(
            tx,
            cid,
            run,
            answer=answer,
            reason=reason,
            detail=detail,
            settlement=settlement,
            last=last,
            cut=cut,
        )


def unanswered_reason(storage: Storage, cid: int, task_id: int) -> str | None:
    """Why the run ``task_id`` names ended without an answer, if it did."""
    from .inspection_read import peek_document

    saved = peek_document(storage, RUN, cid, key=str(task_id))
    if saved is None:
        return None
    run = saved["value"]
    if type(run) is not dict or run.get("active") is not False:
        return None
    inputs = run.get("inputs")
    if type(inputs) is not list or not inputs:
        return None
    record = scoped_record(storage, cid, inputs[0])
    if record is None:
        return None
    fields = record.to_tree()
    if fields["status"] != "unanswered":
        return None
    return cast(str, fields["reason"])


async def start_successor(
    tx: AsyncTx,
    cid: int,
    users: tuple[Any, ...],
    first: int | None,
    *,
    keep_failure: bool = False,
    system: str | None | _Inherited = INHERITED,
) -> int:
    """Pi startRun: a new generation, identified by its own ID, takes the users.

    It is created after their entries, so the run ID follows its inputs.
    ``system``: the run's system record (DE44zc), by default the latest
    run's; a new prompt that starts the run passes its own.
    """
    from .canonical_codec import decode_canonical, encode_canonical
    from .conversation_inputs import child_successor, product_conversation
    from .product_binding import seed
    from .recovery_catalog import HEADER

    if not product_conversation(tx, cid):
        # A child run's successor is seeded from its agent (DE31c).
        return await child_successor(tx, cid, users, first, keep_failure)
    binding = await tx.doc(HEADER)
    template = decode_canonical(cast(Tree, binding.snapshot().thaw())["template"])
    if isinstance(system, _Inherited):
        system = await latest_system(tx, cid, binding.get("latest_generation"))
    task_id = await create_generation(
        tx,
        cid,
        encode_canonical(seed(cast(Any, template), users[0].message, system)),
        users,
    )
    await write_run(
        tx,
        cid,
        task_id,
        [user.id for user in users],
        users[0].entry if first is None else first,
        system=system,
    )
    binding["latest_generation"] = task_id
    if not keep_failure:
        live = await tx.doc(LIVE, conversation_id=cid)
        if "runFailure" in live:
            del live["runFailure"]
    return task_id


async def start_continue(
    tx: AsyncTx,
    cid: int,
    key: str | None,
    modes: tuple[str, str],
    template: Any,
    failure: Tree | None,
) -> SubmissionRecord:
    """Pi admitSubmission's idle continue: kept items first, then the continue.

    Items an earlier run left queued are placed by a final boundary and join
    the new run; the continue places no entry. The run's first entry is the
    latest run's failure's, else the first entry the boundary placed. Callers check
    that the conversation is idle and peek ``runFailure``, so admission
    creates no empty live document; the boundary is read before any write.
    """
    from .canonical_codec import encode_canonical
    from .inbox import apply_boundary, prepare_boundary, queue_modes
    from .product_binding import seed, with_system
    from .recovery_catalog import HEADER

    binding = await tx.doc(HEADER)
    latest = binding.get("latest_generation")
    system = await latest_system(tx, cid, latest)
    prepared = await prepare_boundary(tx, cid, queue_modes(modes))
    placed = await apply_boundary(tx, prepared, "final")
    # The seed carries request settings; the history is the committed context.
    start = (
        with_system(template, system)
        if not placed.users
        else seed(template, placed.users[0].message, system)
    )
    task_id = await create_generation(tx, cid, encode_canonical(start), placed.users)
    continued = await write_continue(
        tx, cid, task_id, key, placed, failure, latest, system=system
    )
    binding["latest_generation"] = task_id
    return continued


async def create_generation(
    tx: AsyncTx, cid: int, seed: Tree, users: tuple[Any, ...]
) -> int:
    """Pi startRun: a generation that takes the placed ``users``. It is
    created after their entries, so the run ID follows its inputs."""
    from .resolution import GENERATION_ADMISSION

    task_id = await tx.create_task(
        GENERATION_ADMISSION,
        seed,
        ownership={"kind": "conversation"},
        conversation_id=cid,
        trace=None,
    )
    for user in users:
        tx.place_submission(user.id, user.entry, run_id=task_id)
    return task_id


async def write_run(
    tx: AsyncTx,
    cid: int,
    task_id: int,
    inputs: list[int],
    first: int | None,
    *,
    system: str | None = None,
    clear_failure: bool = False,
) -> None:
    """The run document of a run that generation ``task_id`` starts.

    ``clear_failure``: a run started outside a failed run's commit clears its
    ``runFailure``. Callers peek first, so admission creates no empty
    document. ``system`` is the run's system record (DE44zc)."""
    tx._core.run_inputs[task_id] = list(inputs)
    run = await tx.doc(RUN, conversation_id=cid, key=str(task_id), seed=None)
    if run:
        raise ValueError("Run already exists")
    run.update(
        {
            "runId": task_id,
            "taskId": task_id,
            **({} if first is None else {"first": first}),
            "inputs": inputs,
            "active": True,
            **({} if system is None else {"system": system}),
        }
    )
    if clear_failure:
        del (await tx.doc(LIVE, conversation_id=cid))["runFailure"]


async def write_continue(
    tx: AsyncTx,
    cid: int,
    task_id: int,
    key: str | None,
    placed: Any,
    failure: Tree | None,
    latest: int | None,
    *,
    system: str | None = None,
) -> SubmissionRecord:
    """The continue that joins the kept items ``placed`` in a new run, and the
    run's document. ``failure`` is the committed ``runFailure``, ``latest``
    the conversation's latest generation."""
    continued = await tx.create_submission(
        {
            "conversationId": cid,
            "type": "continue",
            "status": "placed",
            "requestId": OMITTED if key is None else key,
            "runId": task_id,
        }
    )
    first = placed.first
    if failure is not None and "first" in failure and failure["taskId"] == latest:
        # Only the latest run's failure: a continue-policy successor that
        # answered keeps an older one (DE19d).
        first = failure["first"]
    await write_run(
        tx,
        cid,
        task_id,
        [*(user.id for user in placed.users), continued.id],
        first,
        system=system,
        clear_failure=failure is not None,
    )
    return continued


async def idle_boundary(
    tx: AsyncTx,
    cid: int,
    modes: tuple[str, str],
    policy: AfterFailedRun = DEFAULT_AFTER_FAILED_RUN,
) -> bool:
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
    failed = (
        (await tx.doc(LIVE, conversation_id=cid)).get("runFailure")
        if doc_stored(tx, LIVE, cid)
        else None
    )
    # The run's failure names the task that ended it: its own generation or
    # the retry a handOver gave it to (DE19c).
    ended_latest = failed is not None and failed["taskId"] in (latest, run["taskId"])
    if (
        failed is not None
        and ended_latest
        and (policy != "continue" or failed["reason"] not in POLICY_REASONS)
    ):
        # Pi: a failed run leaves its queue for the next input (keep,
        # withdraw, or an ending the policy does not decide); only a withheld
        # continue boundary runs here.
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
        # A withheld continue boundary keeps the latest run's failure.
        keep = ended_latest
        await start_successor(tx, cid, placed.users, placed.first, keep_failure=keep)
    return bool(placed.users)
