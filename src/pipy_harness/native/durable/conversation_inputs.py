"""Inputs and continues through an invocation-bound handle (DE31b).

Pi durable v1.5.0 (f9a26365), ``harness/submissions.ts`` ``admitSubmission``
for the ``input`` and ``continue`` drafts of a ``ConversationHandle``. One
admission serves every conversation, inside the caller's commit and before
its first table write:

* a known request ID returns its submission before any other check;
* busy (a live generation of the conversation, or the product's active
  run): ``whenBusy: "reject"`` input and any continue refuse ``busy``; other
  input queues in ``pi.inbox`` as a steer (``whenBusy: "steer"``) or a
  follow-up, for the run's next boundary;
* idle: ``whenIdle: "reject"`` input refuses ``idle``; the product
  conversation then admits through DE18d's shared ``_admission`` (with its
  in-commit rules); any other conversation starts a run whose generation is
  seeded from its ``pi.agent`` model: an input places its entry (behind
  items a failed run kept, through a final boundary), a continue places the
  kept items and itself.

A conversation whose agent names no model refuses idle admission
``not_supported``: native has no host model getter, so a generation carries
its model in its seed. Its seed advertises no tools, except for a
conversation a model tool call owns, which runs within the calling
generation's tool authority (DE31e, ``_caller_authority``).
"""

from __future__ import annotations

import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from pipy_harness.native.agent.messages import AgentUserMessage

from ..telemetry import TelemetrySpan
from .records import OMITTED
from .telemetry import Admission

if TYPE_CHECKING:
    from collections.abc import Callable

    from .inbox import QueueModes
    from .product_values import DurableAdmission
    from .scheduler import TaskScheduler
    from .session_core import AsyncTx

_INPUT_FIELDS = frozenset(
    {"type", "content", "entry", "whenBusy", "whenIdle", "requestId"}
)
_CONTINUE_FIELDS = frozenset({"type", "requestId"})


class ProductAdmission(Protocol):
    """The product session's shared admission (DE18d), as a handle uses it."""

    _conversation_id: int

    async def _admission(
        self,
        tx: AsyncTx,
        kind: str,
        message: AgentUserMessage | None,
        key: str | None,
        when_idle: str | None,
        *,
        in_commit: bool = False,
    ) -> Any: ...


# The product session that runs a scheduler, registered when it creates it.
# Both sides are weak: the product holds its scheduler, so a strong value
# would keep both alive for the process.
_PRODUCTS: weakref.WeakKeyDictionary[
    TaskScheduler, weakref.ReferenceType[ProductAdmission]
] = weakref.WeakKeyDictionary()


def register_product(scheduler: TaskScheduler, product: ProductAdmission) -> None:
    """Route a handle's idle admission to the product conversation through
    ``product._admission`` for invocations of ``scheduler``."""
    _PRODUCTS[scheduler] = weakref.ref(product)


@dataclass(frozen=True, slots=True)
class InputDraft:
    """A checked Pi ``input`` or ``continue`` draft."""

    kind: str
    key: str | None
    message: AgentUserMessage | None = None
    entry: dict[str, Any] | None = None
    when_busy: str | None = None
    when_idle: str | None = None
    # DE44t: the ordinary routes' ``@path`` provider text of the input.
    provider_text: str | None = None
    # DE44zc: the system prompt the ordinary routes' ``before_agent_start``
    # hooks left for the run this input starts (``None``: unchanged).
    system: str | None = None
    # DE44zi: called once the commit that started this input's run stands
    # (not for a replay or a queued input); the ordinary routes retain the
    # run's handoff there.
    started: Callable[[], None] | None = None


def input_draft(draft: dict[str, Any]) -> InputDraft:
    """Check an ``input`` or ``continue`` draft before the line.

    Malformed fields are ``invalid_request``; content native cannot place
    (not text) is ``not_supported``.
    """
    from .inbox import user_message
    from .product_values import DurableProductError
    from .submissions import request_key

    kind = draft["type"]
    allowed = _INPUT_FIELDS if kind == "input" else _CONTINUE_FIELDS
    if not draft.keys() <= allowed:
        raise DurableProductError("invalid_request")
    key = request_key(cast("str | None", draft.get("requestId")))
    if kind == "continue":
        return InputDraft("continue", key)
    when_busy = draft.get("whenBusy")
    when_idle = draft.get("whenIdle")
    if when_busy not in (None, "steer", "followUp", "reject") or when_idle not in (
        None,
        "reject",
    ):
        raise DurableProductError("invalid_request")
    entry = None
    if "entry" in draft:
        entry = draft["entry"]
        if type(entry) is not dict or not entry.keys() <= {"kind", "data"}:
            raise DurableProductError("invalid_request")
        name = entry.get("kind")
        if type(name) is not str or not name or name.startswith("pi."):
            raise DurableProductError("invalid_request")
        from .codec import OwnedJson

        entry = cast(dict[str, Any], OwnedJson(entry).thaw())
    if "content" not in draft:
        raise DurableProductError("invalid_request")
    content = draft["content"]
    if type(content) is not str:
        # Pi also takes content parts; native input is text.
        raise DurableProductError("not_supported")
    return InputDraft(
        "input",
        key,
        user_message(content),
        entry,
        cast("str | None", when_busy),
        cast("str | None", when_idle),
    )


def _binding(tx: AsyncTx) -> dict[str, Any] | None:
    """The committed product binding header, if the store has one."""
    from .inspection_read import peek_document
    from .recovery_catalog import HEADER
    from .storage import Storage

    storage = cast(Storage, tx._core._storage)
    saved = peek_document(storage, HEADER, None)  # type: ignore[arg-type]
    value = None if saved is None else saved["value"]
    return cast("dict[str, Any] | None", value if type(value) is dict else None)


def _product(
    scheduler: TaskScheduler, binding: dict[str, Any] | None, cid: int
) -> ProductAdmission | None:
    """The product session when ``cid`` is its conversation, else ``None``.

    A product conversation without its registered product session (another
    scheduler over the product's store) refuses: only DE18d's admission
    keeps its binding header right.
    """
    from .product_values import DurableProductError

    if binding is None or binding.get("conversation") != cid:
        return None
    found = _PRODUCTS.get(scheduler)
    product = None if found is None else found()
    if product is None or product._conversation_id != cid:
        raise DurableProductError("not_supported")
    return product


async def _run_active(tx: AsyncTx, cid: int, binding: dict[str, Any]) -> bool:
    """DE18d's busy rule: the product's latest run is active."""
    from .submissions import RUN, doc_stored

    latest = binding.get("latest_generation")
    if type(latest) is not int or not doc_stored(tx, RUN, cid, str(latest)):
        return False
    run = await tx.doc(RUN, conversation_id=cid, key=str(latest), seed=None)
    return run["active"] is True


async def _busy_input(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    cid: int,
    draft: InputDraft,
    span: TelemetrySpan,
    binding: dict[str, Any] | None,
    product: ProductAdmission | None,
) -> bool:
    from .conversation_handles import _live_generation

    live = await _live_generation(tx, cid)
    if live is not None and draft.when_busy == "steer":
        trace = live.to_tree().get("trace")
        if trace is not None:
            scheduler._session._telemetry.link_run(span, cast("dict[str, str]", trace))
    return live is not None or (
        binding is not None
        and product is not None
        and await _run_active(tx, cid, binding)
    )


async def admit_input(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    cid: int,
    draft: InputDraft,
    span: TelemetrySpan,
) -> Admission:
    """Pi ``admitSubmission`` for an input or continue; the submission ID.

    Runs inside ``admit_in``: every table read precedes the first write.
    """
    from .product_values import DurableProductError
    from .submissions import same_type

    if draft.key is not None:
        known = same_type(await tx.submission_by_request(cid, draft.key), draft.kind)
        if known is not None:
            return Admission.from_record(known)
    binding = _binding(tx)
    product = _product(scheduler, binding, cid)
    busy = await _busy_input(scheduler, tx, cid, draft, span, binding, product)
    if draft.kind == "continue" and busy:
        raise DurableProductError("busy")
    if draft.kind == "input":
        if busy and draft.when_busy == "reject":
            raise DurableProductError("busy")
        if not busy and draft.when_idle == "reject":
            raise DurableProductError("idle")
    if busy:
        return Admission(cast(int, (await _queue_item(tx, cid, draft))["id"]), "queued")
    if product is not None:
        if draft.entry is not None:
            # DE18d places ``pi.user`` only.
            raise DurableProductError("not_supported")
        admitted = await product._admission(
            tx, draft.kind, draft.message, draft.key, None, in_commit=True
        )
        return Admission(
            admitted.submission_id,
            "queued" if admitted.generation_task_id is None else "placed",
        )
    return await _start(tx, cid, draft)


async def _queue_item(tx: AsyncTx, cid: int, draft: InputDraft) -> dict[str, Any]:
    """A busy input waits in ``pi.inbox`` for the run's next boundary."""
    from .inbox import INBOX, user_input

    assert draft.message is not None
    row = await tx.create_submission(
        {
            "conversationId": cid,
            "type": "input",
            "status": "queued",
            "requestId": OMITTED if draft.key is None else draft.key,
        }
    )
    item: dict[str, Any] = {
        "id": row.id,
        "mode": "steer" if draft.when_busy == "steer" else "followUp",
        "content": user_input(draft.message),
    }
    if draft.entry is not None:
        item["entry"] = draft.entry
    (await tx.doc(INBOX, conversation_id=cid))["items"].append(item)
    return item


async def admit_product_queue(
    tx: AsyncTx, cid: int, draft: InputDraft, *, idle_modes: QueueModes | None = None
) -> DurableAdmission:
    """Queue on the active run, or behind kept items at an idle final boundary."""
    from .inbox import apply_boundary, prepare_boundary
    from .product_values import DurableAdmission, DurableProductError
    from .submissions import start_successor

    if idle_modes is None and draft.when_busy == "reject":
        raise DurableProductError("busy")
    assert draft.message is not None
    if type(draft.message.content.value) is not str:
        raise DurableProductError("not_supported")
    boundary = (
        None if idle_modes is None else await prepare_boundary(tx, cid, idle_modes)
    )
    item = await _queue_item(tx, cid, draft)
    sid = item["id"]
    if boundary is not None:
        boundary.queued.append(item)
        placed = await apply_boundary(tx, boundary, "final")
        if placed.users:
            # The prompt starts this run: its hooks' system record (DE44zc).
            run = await start_successor(
                tx, cid, placed.users, placed.first, system=draft.system
            )
            for user in placed.users:
                if user.id == sid:
                    return DurableAdmission(cid, user.entry, run, sid)
    return DurableAdmission(cid, None, None, sid)


async def _seed(
    tx: AsyncTx, cid: int, message: AgentUserMessage | None
) -> dict[str, Any]:
    """A generation seed from the conversation's ``pi.agent``: its model and
    ``cwd``, no system prompt (the agent's sections render at prepare) and
    the tool authority of the model call that owns the conversation, or no
    tools (``_caller_authority``)."""
    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.models import ProviderRequest

    from .agent import AGENT_DOC
    from .canonical_codec import encode_canonical
    from .product_values import DurableProductError
    from .submissions import doc_stored

    stored: dict[str, Any] = {}
    if doc_stored(tx, AGENT_DOC, cid):
        agent = await tx.doc(AGENT_DOC, conversation_id=cid)
        stored = cast(dict[str, Any], agent.snapshot().thaw())
    model = stored.get("model")
    if model is None:
        raise DurableProductError("not_supported")
    caller = _caller_authority(tx, cid)
    tools: dict[str, Any] = {}
    cwd = stored.get("cwd")
    if caller is not None:
        caller_cwd = caller.pop("cwd")
        tools = caller
        cwd = cwd or caller_cwd
    request = ProviderRequest(
        system_prompt="",
        user_prompt="" if message is None else message.content.value,
        provider_name=model["provider"],
        model_id=model["modelId"],
        cwd=Path(cwd or "."),
        messages=() if message is None else (message,),
        **tools,
    )
    return cast(dict[str, Any], encode_canonical(snapshot_provider_request(request)))


def _caller_authority(tx: AsyncTx, cid: int) -> dict[str, Any] | None:
    """The tool authority a model call's child runs within (DE31e).

    A conversation a model tool call owns (Pi example 21's subagent) seeds
    its generations with the tools the calling generation's seed authorizes,
    hidden and undeclared names included, and its ``cwd`` when the child's
    agent names none (the tools run in that workspace): the child's agent (a
    copy of the parent's, DE30b) then chooses among them at prepare, so a
    child never exceeds the request that called it. Any other conversation
    (ownerless, or owned by an ordinary task) advertises no tools.

    A successor's seed is made after its commit's first table write, so the
    records are read from the latest committed state, as ``doc_stored``
    reads documents (a conversation this commit created from its staged
    records). Owner, kind and seed never change once written.
    """
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

    from .canonical_codec import decode_canonical
    from .generation_tasks import GENERATION_NAME, TOOL_NAME
    from .records import ConversationId, TaskId
    from .storage import Storage

    storage = cast(Storage, tx._core._storage)
    found = next(
        (c for c in tx.staged_conversations() if c.id == cid), None
    ) or storage.conversation(ConversationId(cid))
    owner = (
        None if found is None else cast(dict[str, Any], found.to_tree()).get("owner")
    )
    if owner is None:
        return None
    tool = storage.task(TaskId(owner["taskId"]))
    tool_tree = None if tool is None else cast(dict[str, Any], tool.to_tree())
    if tool_tree is None or tool_tree["kind"] != TOOL_NAME or "owner" not in tool_tree:
        return None
    caller = storage.task(TaskId(tool_tree["owner"]))
    caller_tree = None if caller is None else cast(dict[str, Any], caller.to_tree())
    if caller_tree is None or caller_tree["kind"] != GENERATION_NAME:
        return None
    seed = decode_canonical(caller_tree["input"])
    if type(seed) is not AgentProviderRequestSnapshot:
        return None
    authority = seed.request
    return {
        "cwd": authority.cwd,
        "available_tools": authority.available_tools,
        "hidden_tool_names": authority.hidden_tool_names,
        "undeclared_tool_names": authority.undeclared_tool_names,
    }


async def _start(tx: AsyncTx, cid: int, draft: InputDraft) -> Admission:
    """An idle conversation's input or continue starts a run (Pi ``startRun``).

    Reads (the agent, the inbox and its boundary, ``runFailure``) come
    before the first table write.
    """
    from .generation_tasks import GENERATION_NAME
    from .inbox import DEFAULT_QUEUE_MODES as MODES
    from .inbox import INBOX, apply_boundary, input_entry, prepare_boundary
    from .storage import TaskQuery
    from .submissions import LIVE, doc_stored, open_run

    queued = doc_stored(tx, INBOX, cid) and bool(
        (await tx.doc(INBOX, conversation_id=cid))["items"]
    )
    failure = None
    if doc_stored(tx, LIVE, cid):
        live = cast(
            dict[str, Any], (await tx.doc(LIVE, conversation_id=cid)).snapshot().thaw()
        )
        failure = live.get("runFailure")
    if draft.kind == "input" and not queued:
        assert draft.message is not None
        seed = await _seed(tx, cid, draft.message)
        entry = await tx.append_entry(cid, input_entry(draft.message, draft.entry))
        task_id = await _generation(tx, cid, seed)
        opened = await open_run(
            tx, cid, entry.id, task_id, draft.key, clear_failure=failure is not None
        )
        return Admission(opened.id, "placed")
    boundary = await prepare_boundary(tx, cid, MODES)
    # The latest run is the newest generation (``start_continue``'s header
    # ``latest_generation`` for the product).
    newest = await tx.scan_tasks(
        TaskQuery(
            {"conversationId": cid, "kind": GENERATION_NAME, "order": "descending"}
        ),
        1,
    )
    latest = newest.items[0].id if newest.items else None
    if draft.kind == "input":
        # Behind items a failed run kept: queued, then a final boundary.
        assert draft.message is not None
        await _seed(tx, cid, None)
        row = await tx.create_submission(
            {
                "conversationId": cid,
                "type": "input",
                "status": "queued",
                "requestId": OMITTED if draft.key is None else draft.key,
            }
        )
        item: dict[str, Any] = {
            "id": row.id,
            "mode": "followUp",
            "content": draft.message.content.value,
        }
        if draft.entry is not None:
            item["entry"] = draft.entry
        boundary.items.append(item)
        boundary.queued.append(item)
        placed = await apply_boundary(tx, boundary, "final")
        if placed.users:
            seed = await _seed(tx, cid, placed.users[0].message)
            task_id = await _generation(tx, cid, seed)
            for user in placed.users:
                tx.place_submission(user.id, user.entry, run_id=task_id)
            await _open(
                tx,
                cid,
                task_id,
                [u.id for u in placed.users],
                placed.first,
                failure,
            )
        return Admission(
            row.id, "placed" if any(u.id == row.id for u in placed.users) else "queued"
        )
    # An idle continue: the kept items first, then the continue itself.
    await _seed(tx, cid, None)
    placed = await apply_boundary(tx, boundary, "final")
    seed = await _seed(tx, cid, placed.users[0].message if placed.users else None)
    task_id = await _generation(tx, cid, seed)
    for user in placed.users:
        tx.place_submission(user.id, user.entry, run_id=task_id)
    continued = await tx.create_submission(
        {
            "conversationId": cid,
            "type": "continue",
            "status": "placed",
            "requestId": OMITTED if draft.key is None else draft.key,
            "runId": task_id,
        }
    )
    first = placed.first
    if failure is not None and "first" in failure and failure["taskId"] == latest:
        # Only the latest run's failure: a later run that answered keeps an
        # older one (DE19d).
        first = failure["first"]
    await _open(
        tx,
        cid,
        task_id,
        [*(u.id for u in placed.users), continued.id],
        first,
        failure,
    )
    return Admission(continued.id, "placed")


async def _generation(tx: AsyncTx, cid: int, seed: dict[str, Any]) -> int:
    from .resolution import GENERATION_ADMISSION

    return await tx.create_task(
        GENERATION_ADMISSION,
        seed,
        ownership={"kind": "conversation"},
        conversation_id=cid,
        trace=None,
    )


async def _open(
    tx: AsyncTx,
    cid: int,
    task_id: int,
    inputs: list[int],
    first: int | None,
    failure: dict[str, Any] | None,
) -> None:
    """The run document of a started run; it clears ``runFailure``."""
    from .submissions import LIVE, RUN

    tx._core.run_inputs[task_id] = inputs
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
        }
    )
    if failure is not None:
        del (await tx.doc(LIVE, conversation_id=cid))["runFailure"]


# -- child runs (DE31c) ---------------------------------------------------------


def product_conversation(tx: AsyncTx, cid: int) -> bool:
    """Whether the store's product binding header names ``cid``."""
    binding = _binding(tx)
    return binding is not None and binding.get("conversation") == cid


async def child_run(tx: AsyncTx, current: dict[str, Any]) -> bool:
    """Whether a generation controls the active run of a conversation other
    than the product's: a run ``_start`` opened for it, or a successor."""
    from .submissions import RUN, doc_stored

    cid, task_id = current["conversationId"], current["id"]
    if product_conversation(tx, cid) or not doc_stored(tx, RUN, cid, str(task_id)):
        return False
    run = await tx.doc(RUN, conversation_id=cid, key=str(task_id), seed=None)
    return bool(run["taskId"] == task_id and run["active"] is True)


async def child_successor(
    tx: AsyncTx, cid: int, users: tuple[Any, ...], first: int | None, keep: bool
) -> int:
    """``start_successor`` for a child run: the next generation takes the
    placed users, seeded from the conversation's ``pi.agent``; the product
    header is never written. ``keep`` keeps ``runFailure``."""
    from .submissions import LIVE, doc_stored

    seed = await _seed(tx, cid, users[0].message)
    task_id = await _generation(tx, cid, seed)
    for user in users:
        tx.place_submission(user.id, user.entry, run_id=task_id)
    failure = None
    if not keep and doc_stored(tx, LIVE, cid):
        live = await tx.doc(LIVE, conversation_id=cid)
        failure = live.get("runFailure")
    await _open(
        tx,
        cid,
        task_id,
        [user.id for user in users],
        users[0].entry if first is None else first,
        failure,
    )
    return task_id
