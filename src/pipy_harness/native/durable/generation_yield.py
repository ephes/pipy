"""``onYield`` continuations of a final answer (DE25c2).

Adapted from Pi durable 1.5.0 (``f9a26365``) ``harness/generation.ts``
(``answer``, ``takesContinuation``, ``handOver``), MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt.

A final answer asks the selected ``onYield`` hooks before its commit, off
the Session line; the first ``{"continue": text}`` wins. The answer's
commit takes the continuation only when the inbox holds no user item (a
steer or a follow-up, which the final boundary would select) and no queued
reset. A taken continuation appends the answer, places what the final
boundary selects (only writes then), appends the continuation as a user
message and goes on with the next request; the run keeps its inputs, asks
no ``afterRun`` for that answer and starts its turn count over.

Native difference: Pi hands the run to a new generation (``handOver``);
native continues it in the same generation, as at a round end (see
``round_settlement``), and records where the turn count starts over in the
generation's ``pi.generation.next`` document (``turnBase``). A retry
generation leaves the inbox for a later boundary, as when it ends (DE19c).
Native continuations are text.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from .hook_tasks import Prepared, prepare_all, requests, start_yield

if TYPE_CHECKING:
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

    from .generation import _Generation
    from .provider_checkpoint import PreparedProviderSettings
    from .scheduler import TaskContext, TaskRuntime, TaskTx

Tree = dict[str, Any]
ON_YIELD = "onYield"
# The key of ``pi.generation.next`` where a continued run counts turns from.
TURN_BASE = "turnBase"


@dataclass(slots=True)
class Decision:
    """What the hooks decided about an answer, before its commit."""

    text: str | None = None
    # Whether the phase's agent selects ``afterRun`` (Pi ``asksAfterRun``).
    after_run: bool = False
    # Tasks that decide instead (B33, ``hook_tasks``).
    tasks: list[Prepared] = field(default_factory=list)


def _decide(value: object, registry: Any, decision: Decision) -> bool:
    """Take a hook's result: whether it decided. Anything but ``None``,
    ``{"continue": text}`` and ``{"tasks": [...]}`` raises, and ``each``
    reports it with the hook's extension."""
    if value is None:
        return False
    if type(value) is dict and set(value) == {"tasks"}:
        asked = requests(value, ON_YIELD)
        # Pi: asking for tasks decides, also when every request is rejected.
        prepare_all(registry, asked, decision.tasks, ON_YIELD)
        return True
    if type(value) is not dict or set(value) != {"continue"}:
        raise TypeError(
            "An onYield hook returns None, {'continue': text} or {'tasks': [...]}"
        )
    decision.text = continuation_text(value["continue"])
    return True


def continuation_text(text: object) -> str:
    """``text`` as a continuation, bounded as the user message it becomes."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage

    if type(text) is not str:
        raise TypeError("An onYield continuation is text")
    AgentUserMessage(ProductContent(text))
    return text


async def _answer(
    runtime: TaskRuntime, settings: PreparedProviderSettings | None
) -> AgentAssistantMessage | None:
    """The answer the hooks see, read in a commit that writes nothing: the
    receipt's answer as it settles (with the requested level, U50)."""
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    from .canonical_codec import decode_canonical
    from .generation import RECEIPT_DOC, receipt_answer

    found: list[Any] = []

    async def read(tx: Any, _current: object) -> None:
        receipt = (await tx.doc(RECEIPT_DOC)).snapshot().thaw()
        found.append(receipt.get("assistant") if type(receipt) is dict else None)

    await runtime.commit(read)
    message = None if found[0] is None else decode_canonical(found[0])
    if type(message) is not AgentAssistantMessage:
        return None
    # The hooks run only for a provider result, whose answer records it.
    requested = None if settings is None else settings.thinking
    return receipt_answer(message, found[0]["codec_version"], requested)


async def answer_hooks(
    driver: _Generation,
    runtime: TaskRuntime,
    context: TaskContext,
    outcome: ProviderTurnOutcome,
    settings: PreparedProviderSettings | None,
) -> Decision:
    """Pi ``answer``: for a final answer, what the first deciding ``onYield``
    hook says, asked before the answer's commit, and whether the phase's
    agent selects ``afterRun``. The agent is resolved once for both."""
    from pipy_harness.status import HarnessStatus

    from .generation_tasks import GENERATION_NAME
    from .hooks import phase_hooks

    result = outcome.result
    # Only a final answer ends the run; a tool-calling one continues it.
    if (
        result is None
        or result.status is not HarnessStatus.SUCCEEDED
        or result.tool_calls
    ):
        return Decision()
    source = driver._source(runtime)
    if source is None:
        return Decision()
    hooks = await phase_hooks(source, runtime, context, GENERATION_NAME)
    decision = Decision(after_run=hooks.has("afterRun"))
    if not hooks.has(ON_YIELD):
        return decision
    answer = await _answer(runtime, settings)
    if answer is None:
        return decision
    decided = False

    async def ask(handler: Any) -> None:
        nonlocal decided
        if decided:
            return
        value = await hooks.call(handler, answer)
        # Pi: tasks decide even when their requests are rejected (reported).
        decided = type(value) is dict and set(value) == {"tasks"}
        decided = _decide(value, hooks.registry, decision)

    await hooks.each(ON_YIELD, ask)
    return decision


async def settle_yield(
    driver: _Generation,
    tx: TaskTx,
    current: Tree,
    decision: Decision,
    draft: Tree,
    snapshot: AgentProviderRequestSnapshot,
    record_usage: Callable[[int], None],
) -> Tree | None:
    """What an answer's commit does when the hooks keep the run going: wait
    for their tasks, or take the continuation. ``None``: the answer stands."""
    if decision.tasks:
        answer, state = await start_yield(driver, tx, current, draft, decision.tasks)
        record_usage(answer)
        return state
    # Pi takesContinuation, decided from the inbox before any write.
    yielded = await take_continuation(driver, tx, current, decision.text)
    if yielded is None:
        return None
    record_usage((await tx.append_entry(draft)).id)
    return await continue_run(driver, tx, current, yielded, snapshot)


@dataclass(slots=True)
class Yielded:
    """A continuation the answer's commit takes, read before its first
    table write."""

    text: str
    # The final boundary the run's own product generation applies, or None.
    boundary: Any = None


async def take_continuation(
    driver: _Generation, tx: TaskTx, current: Tree, text: str | None
) -> Yielded | None:
    """Pi ``takesContinuation``: only when the inbox holds no steer or
    follow-up and no queued reset (reads only)."""
    if text is None:
        return None
    from .conversation_inputs import child_run

    if driver.catalog is None and not await child_run(tx._tx, current):
        # Without a product store only a child run has an inbox.
        return Yielded(text)
    from .inbox import has_queued_reset, prepare_boundary, queue_modes

    cid = current["conversationId"]
    boundary = await prepare_boundary(tx._tx, cid, queue_modes(driver.queue_modes))
    items = boundary.queued
    if any(item["mode"] in ("steer", "followUp") for item in items):
        return None
    if has_queued_reset(items):
        return None
    owns = driver._consumes_inbox() and await driver._run_of(tx, current)
    return Yielded(text, boundary if owns else None)


async def continue_run(
    driver: _Generation,
    tx: TaskTx,
    current: Tree,
    yielded: Yielded,
    snapshot: AgentProviderRequestSnapshot,
) -> Tree:
    """After the answer's append: the final boundary's writes, the
    continuation's user message, then the next request, whose turn count
    starts over."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.agent.request import snapshot_provider_request

    from .canonical_codec import encode_canonical
    from .generation import _initial, message_entry
    from .recovery_catalog import HEADER
    from .tool_history import PREPARE_DOC

    if yielded.boundary is not None:
        from .inbox import apply_boundary

        await apply_boundary(tx._tx, yielded.boundary, "final")
    await tx.append_entry(message_entry(AgentUserMessage(ProductContent(yielded.text))))
    if driver.catalog is not None:
        header = (await tx.doc(HEADER)).snapshot().thaw()
        snapshot = driver.catalog.next_snapshot(
            header, current["conversationId"], snapshot
        )
    index = snapshot.request.provider_turn_index + 1
    seed = snapshot_provider_request(
        replace(snapshot.request, provider_turn_index=index, attachments=())
    )
    following = await tx.doc(PREPARE_DOC)
    following["seed"] = encode_canonical(seed)
    following[TURN_BASE] = index
    return {"status": "running", "checkpoint": _initial(encode_canonical(seed))}


def turn_base(value: object) -> int | None:
    """Where a continued run counts its turns from, if it was continued."""
    from .records import safe_integer

    if type(value) is not dict or TURN_BASE not in value:
        return None
    return safe_integer(value[TURN_BASE])
