"""Invocation-bound conversation handles (DE31a; Pi ``ConversationHandle``).

``TaskRuntime.conversation(id)`` returns a handle of an existing
conversation. Every operation, and every operation of a submission it
returns, checks the invocation first and runs in its gated transaction
(D1): once the invocation ended or its abort mark was published, it raises
``InvocationEnded`` and writes nothing. Admitted work stays durable.

A handle admits Pi ``SubmissionDraft`` objects: ``submit(draft)`` in the
invocation's own gated commit, ``submit_in(tx, draft)`` in the caller's
commit through ``admit_in``. The write admission (DE31a) is an ``AsyncTx``
port of ``inbox.admit``'s write branch over the same helpers, pinned equal
to it by ``tests/durable/test_conversation_handles.py``; inputs and
continues (DE31b) admit through ``conversation_inputs.admit_input``. A bound submission's ``wait`` and the
handle's ``wait_for_idle`` run awaited child work on the invocation's owned
drain (DE31c, ``conversation_drain``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast, final

from ..telemetry import TelemetryContext
from .codec import OwnedJson
from .conversation_inputs import (
    InputDraft,
    admit_input,
    input_draft,
    refuse_beside_product,
)
from .records import (
    OMITTED,
    SubmissionRecord,
    TaskRecord,
    entry_draft,
    safe_integer,
    submission_notify,
)
from .storage import TaskQuery
from .telemetry import Admission

if TYPE_CHECKING:
    from .inbox import AbortResult
    from .scheduler import TaskRuntime, TaskScheduler, _Invocation
    from .session_core import AsyncTx

# ``scheduler`` imports this module; the inbox and submission modules import
# the scheduler back, so they load on first use.

_WRITE_FIELDS = frozenset({"type", "entry", "requestId", "notify"})


def draft_notify(draft: object) -> dict[str, Any] | None:
    """A draft's ``notify`` (Pi 1.6): the task to signal, under a key, when
    the submission settles."""
    from .product_values import DurableProductError

    if type(draft) is not dict or "notify" not in draft:
        return None
    try:
        notify = cast(dict[str, Any], OwnedJson(draft["notify"]).thaw())
        submission_notify(notify)
    except (TypeError, ValueError) as error:
        raise DurableProductError("invalid_request") from error
    return notify


def write_draft(draft: object) -> tuple[object, str | None] | InputDraft:
    """A Pi ``SubmissionDraft``: a write's entry and request key, or a
    checked input or continue (DE31b).

    Checked before the line: a malformed draft is ``invalid_request``, an
    entry or content native cannot place is ``not_supported``.
    """
    from .inbox import supported_write
    from .product_values import DurableProductError
    from .submissions import request_key

    if type(draft) is not dict:
        raise DurableProductError("invalid_request")
    kind = draft.get("type")
    if kind in ("input", "continue"):
        return input_draft(draft)
    if kind != "write" or "entry" not in draft or not draft.keys() <= _WRITE_FIELDS:
        raise DurableProductError("invalid_request")
    key = request_key(cast("str | None", draft.get("requestId")))
    payload = draft["entry"]
    if not supported_write(entry_draft(OwnedJson(payload).thaw())):
        raise DurableProductError("not_supported")
    return payload, key


async def public_submit(
    scheduler: TaskScheduler,
    cid: int,
    draft: object,
    caller: TelemetryContext | None,
    *,
    invocation: _Invocation | None = None,
    transaction: AsyncTx | None = None,
) -> int:
    """Own the public span through its commit, or just its provisional admission."""
    from .product_values import DurableProductError
    from .submissions import admit_in

    kind = draft.get("type") if type(draft) is dict else None
    if kind not in ("input", "write", "continue") or type(kind) is not str:
        raise DurableProductError("invalid_request")
    session = scheduler._session
    if caller is None and transaction is not None:
        caller = transaction._core.telemetry
    if caller is None and invocation is not None:
        caller = invocation.telemetry
    with session._telemetry.submit_span(cid, kind, caller) as scope:
        span = scope.span
        parsed, notify = write_draft(draft), draft_notify(draft)

        async def admit(tx: AsyncTx) -> Admission:
            refuse_beside_product(tx, cid)
            if isinstance(parsed, InputDraft):
                admission = await admit_input(scheduler, tx, cid, parsed, span)
            else:
                payload, key = parsed
                admission = Admission.from_record(
                    await admit_write(tx, cid, payload, key)
                )
            tx._core.trace_admission(admission.id, span)
            tx._core.notify_admission(admission.id, notify)
            scope.admission = admission
            if transaction is None:
                tx._core.submit_span = scope
            return admission

        async def change(tx: AsyncTx) -> Admission:
            return await admit_in(session, tx, admit)

        result: Admission
        if transaction is not None:
            result = await change(transaction)
        elif invocation is None:
            result = await session.acommit(change, telemetry=span)
        else:
            result = await scheduler._gated(
                invocation, lambda tx, _: change(tx), telemetry=span
            )
        return result.id


async def _live_generation(tx: AsyncTx, cid: int) -> TaskRecord | None:
    """Newest live generation of this conversation, including its stored trace."""
    from .generation_tasks import GENERATION_NAME

    query = TaskQuery(
        {"conversationId": cid, "kind": GENERATION_NAME, "order": "descending"}
    )
    cursor = None
    while True:
        page = await tx.scan_tasks(query, 64, cursor)
        for row in page.items:
            if cast(dict[str, Any], row.to_tree()["state"])["status"] != "terminal":
                return row
        cursor = page.next
        if cursor is None:
            return None


async def _busy(tx: AsyncTx, cid: int) -> bool:
    return await _live_generation(tx, cid) is not None


async def admit_write(
    tx: AsyncTx, cid: int, payload: object, key: str | None
) -> SubmissionRecord:
    """``inbox.admit(tx, cid, "write", payload, request_id=key)`` on an ``AsyncTx``.

    A known request ID returns its submission; an idle conversation, or a
    display-only entry with no reset queued, appends at once (``done``, or
    ``unanswered``/``stale`` behind a newer head); otherwise it queues.
    """
    from .fork_context import avisible_input
    from .inbox import INBOX, supported_write
    from .product_values import DurableProductError
    from .submissions import same_type

    if key is not None:
        known = same_type(await tx.submission_by_request(cid, key), "write")
        if known is not None:
            return known
    payload = OwnedJson(payload).thaw()
    fields = {
        "conversationId": cid,
        "type": "write",
        "requestId": key if key is not None else OMITTED,
    }
    items = (await tx.doc(INBOX, conversation_id=cid))["items"]
    entry = entry_draft(payload)
    if not supported_write(entry):
        raise DurableProductError("not_supported")
    head = entry.get("head")
    if type(head) is int and not await avisible_input(tx, head, cid):
        raise DurableProductError("invalid_request")
    reset_queued = any(
        item["mode"] == "write" and item["entry"].get("head") == "self"
        for item in items
    )
    display_only = not ({"model", "head", "edits"} & entry.keys())
    if (display_only and not reset_queued) or (not items and not await _busy(tx, cid)):
        if type(head) is int:
            marker = await tx.latest_head_marker(cid)
            if marker is not None and head < safe_integer(marker.to_tree()["head"]):
                return await tx.create_submission(
                    {**fields, "status": "unanswered", "reason": "stale"}
                )
        written = await tx.append_entry(cid, entry)
        return await tx.create_submission(
            {**fields, "status": "done", "entry": written.id}
        )
    row = await tx.create_submission({**fields, "status": "queued"})
    items.append({"id": row.id, "mode": "write", "entry": payload})
    return row


async def authorize(
    scheduler: TaskScheduler, invocation: _Invocation, tx: AsyncTx
) -> None:
    """The checks ``TaskScheduler._gated`` runs inside its transaction, on a
    host transaction: the invocation, its running unmarked task and its
    execution authority (an owner's cancellation intent, model-tool
    authority). Reads only, so they precede the admission's first write."""
    from .scheduler import InvocationEnded, _conversations, _ordinary_capture, _tasks

    record = await tx.task(invocation.task_id)
    scheduler._check(invocation)
    if record is None:
        raise InvocationEnded("Task no longer exists")
    current = record.to_tree()
    aborting = invocation.execution.mode == "abort"
    state = cast(dict[str, Any], current["state"])
    if state["status"] != "running" or (current["abortRequested"] and not aborting):
        raise InvocationEnded("Task is not an unmarked running task")
    rows, conversations = await _tasks(tx), await _conversations(tx)
    ownership = await _ordinary_capture(tx, rows)
    await scheduler._require_execution_authority(
        aborting, invocation, current, ownership, tx, rows, conversations
    )


@final
class BoundSubmission:
    """A submission a handle admitted, bound to the same invocation."""

    __slots__ = ("_id", "_invocation", "_scheduler")

    def __init__(
        self, scheduler: TaskScheduler, invocation: _Invocation, id: int
    ) -> None:
        self._scheduler = scheduler
        self._invocation = invocation
        self._id = id

    @property
    def id(self) -> int:
        return self._id

    def __repr__(self) -> str:
        return f"BoundSubmission({self._id})"

    async def status(self) -> dict[str, Any]:
        """The committed submission record, read in a gated transaction."""

        async def read(tx: AsyncTx, _current: dict[str, Any]) -> dict[str, Any]:
            record = await tx.submission(self._id)
            assert record is not None, "admitted submissions are never deleted"
            return record.to_tree()

        return await self._scheduler._gated(self._invocation, read)

    async def wait(self) -> dict[str, Any]:
        """The settled record (``done`` or ``unanswered``), Pi
        ``Submission.wait``. While it waits, the invocation's owned drain runs
        the conversation's work (DE31c); a conversation outside the task's
        owned subtree refuses ``not_supported`` unless already settled."""
        from .conversation_drain import wait_submission

        return await wait_submission(self._scheduler, self._invocation, self._id)

    async def abort(self) -> str:
        """Pi ``Submission.abort``: withdraw a queued submission (``aborted``);
        a placed one is ``already_placed``, a settled one ``settled``
        (DE31c2)."""
        from .conversation_children import withdraw

        async def change(tx: AsyncTx, _current: dict[str, Any]) -> str:
            return await withdraw(tx, self._id)

        result: str = await self._scheduler._gated(self._invocation, change)
        assert result != "not_found", "admitted submissions are never deleted"
        return result


@final
class ConversationHandle:
    """Pi ``ConversationHandle`` of one invocation: write, input and continue
    drafts."""

    __slots__ = ("_id", "_invocation", "_scheduler")

    def __init__(
        self, scheduler: TaskScheduler, invocation: _Invocation, id: int
    ) -> None:
        self._scheduler = scheduler
        self._invocation = invocation
        self._id = id

    @property
    def id(self) -> int:
        return self._id

    def __repr__(self) -> str:
        return f"ConversationHandle({self._id})"

    async def submit(
        self, draft: object, *, telemetry: TelemetryContext | None = None
    ) -> BoundSubmission:
        """Admit ``draft`` in its own commit, gated by the invocation."""
        scheduler, invocation, cid = self._scheduler, self._invocation, self._id
        scheduler._check(invocation)
        sid = await public_submit(
            scheduler, cid, draft, telemetry, invocation=invocation
        )
        return BoundSubmission(scheduler, invocation, sid)

    async def submit_in(
        self, tx: object, draft: object, *, telemetry: TelemetryContext | None = None
    ) -> int:
        """Admit ``draft`` in the caller's commit (Pi ``submit(tx, draft)``).

        ``tx`` is the ``TaskTx`` of this invocation's ``runtime.commit()`` or
        an ``acommit()`` transaction of the same Session. The admission must
        precede that commit's first table write; it is stored or lost with it.
        A task commit already ran the invocation's gate; a host transaction
        runs the same in-transaction checks first (``authorize``).
        """
        from .scheduler import TaskTx
        from .submissions import ForeignTransaction

        scheduler, invocation, cid = self._scheduler, self._invocation, self._id
        scheduler._check(invocation)
        if type(tx) is TaskTx:
            if tx._task_id != invocation.task_id:
                raise ForeignTransaction()
            tx = tx._tx
        elif scheduler._session.owns_transaction(tx):
            await authorize(scheduler, invocation, cast("AsyncTx", tx))
        else:
            raise ForeignTransaction()
        return await public_submit(
            scheduler,
            cid,
            draft,
            telemetry,
            invocation=invocation,
            transaction=cast("AsyncTx", tx),
        )

    async def wait_for_idle(self) -> None:
        """Pi ``waitForIdle``: no live foreground task in the conversation's
        ordinary scope. The invocation's owned drain runs that work while it
        waits (DE31c); a conversation outside the task's owned subtree refuses
        ``not_supported`` unless it is idle."""
        from .conversation_drain import wait_for_idle

        await wait_for_idle(self._scheduler, self._invocation, self._id)

    async def abort(self, *, background: bool = False) -> AbortResult:
        """Pi ``ConversationHandle.abort``: mark the conversation's live work
        (background work too when ``background``), withdraw its queued
        inputs, then wait on the invocation's owned drain for the reached
        background tasks and the foreground idle (DE31c2). A conversation
        outside the task's owned subtree refuses ``not_supported`` unless its
        scope has no live work. Returns the inputs it withdrew; one submitted
        with ``onAbort: "keep"`` stays queued."""
        from .conversation_children import abort_conversation

        return await abort_conversation(
            self._scheduler, self._invocation, self._id, background
        )


class TaskConversations:
    """``TaskRuntime`` base: ``conversation`` (Pi ``TaskRuntime.conversation``)."""

    __slots__ = ()

    async def conversation(self, conversation_id: int) -> ConversationHandle | None:
        """An invocation-bound handle of a committed conversation, or ``None``."""
        runtime = cast("TaskRuntime", self)
        scheduler, invocation = runtime._scheduler, runtime._invocation
        scheduler._check(invocation)
        cid = safe_integer(conversation_id)

        async def read(tx: AsyncTx, _current: dict[str, Any]) -> bool:
            return await tx.conversation(cid) is not None

        found: bool = await scheduler._gated(invocation, read)
        if not found:
            return None
        return ConversationHandle(scheduler, invocation, cid)
