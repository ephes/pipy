"""Overflow compaction in the generation (DE29f2).

Adapted from Pi durable ``harness/generation.ts`` (the overflow branch of
the response classification and of ``prepare``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A provider answer that fails with a context overflow (pi-ai
``isContextOverflow``, its error-message case: native
``is_context_overflow_result``, the HTTP adapter's label of the error body or
the text the retry classification reads) is never retried (DE17). When the request was not already preceded
by a compaction of this generation (``compacted`` on the request frame),
the compaction policy of the request's model is enabled and range selection
finds a cut in the request's context, the commit that classifies the
answer appends it as an attempt entry (with its usage, as a retried
error's), creates a ``pi.compaction`` with reason ``overflow`` that the
generation owns, and waits for it: the checkpoint returns to ``prepare``
with ``compacted``, the run's ``overflow`` text and the ``attempt``. The
compaction appends its summary directly (as the blocking threshold's,
DE29f1). When it ends, ``prepare`` fails the run ``model_error`` with the
overflow text unless it completed with a summary; otherwise it prepares
again, without a threshold compaction, and sends the same attempt, whose
context leaves the error entry out (an error answer is never replayed).

A second overflow, a disabled policy, automatic compaction paused after
repeated failures, no cut, a definition that summarizes
with another model and an answer that does not overflow take the ordinary
path, so their run fails with the answer's error text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pipy_harness.native.agent.provider_retry import is_context_overflow_result
from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome

from .generation_backoff import GenerationAttempt
from .generation_tasks import GENERATION_VERSION, generation_row
from .scheduler import TaskRuntime, TaskTx

if TYPE_CHECKING:
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    from .checkpoint_codec import CanonicalCheckpoint
    from .session_core import AsyncTx
    from .tasks import Task

Tree = dict[str, Any]

OVERFLOW = "overflow"
# Pi ``message.errorMessage ?? "Context overflow"``.
CONTEXT_OVERFLOW = "Context overflow"


def overflows(outcome: ProviderTurnOutcome) -> bool:
    """Pi ``isContextOverflow`` for a failed answer (no silent overflow:
    Pi's generation passes no context window)."""
    result = outcome.result
    return result is not None and is_context_overflow_result(result)


async def overflow_compaction(
    driver: Any,
    frame: CanonicalCheckpoint,
    runtime: TaskRuntime,
    outcome: ProviderTurnOutcome,
) -> Task[Any, Any, Any] | None:
    """The compaction definition to start for an overflowing answer, or
    ``None`` when the answer takes the ordinary path. The policy is read now
    (Pi reads it when it classifies), for the request's model."""
    if not overflows(outcome) or "compacted" in frame.to_tree():
        return None
    from .compaction import compaction_policy, select_cut
    from .generation_compaction import _registered, paused
    from .scheduler_reports import compaction_paused

    spec = driver.spec
    registered = _registered(runtime, spec)
    if registered is None:
        return None
    definition, settings = registered
    policy = compaction_policy(settings(runtime), spec.provider_name, spec.model_id)
    if not policy.enabled:
        return None
    cutoff = frame.identity["cutoff"]
    view = await runtime.context(runtime.conversation_id, at=cutoff)
    if select_cut(view, policy.keep_recent_tokens) is None:
        return None
    cid = runtime.conversation_id

    async def read(tx: AsyncTx, _current: Tree) -> bool:
        return await paused(tx, cid)

    stopped: bool = await runtime._scheduler._gated(runtime._invocation, read)
    if stopped:
        compaction_paused(runtime)
        return None
    return definition


async def compact_overflow(
    driver: Any,
    frame: CanonicalCheckpoint,
    runtime: TaskRuntime,
    outcome: ProviderTurnOutcome,
    assistant: AgentAssistantMessage,
) -> bool:
    """Classify an overflowing answer in one commit: append it as an attempt
    entry, clear the partial, and wait for a new overflow compaction.
    ``False`` when the answer takes the ordinary path."""
    definition = await overflow_compaction(driver, frame, runtime, outcome)
    if definition is None:
        return False
    from .generation import _append_attempt, _attempt_entry, _current
    from .generation_partial import PARTIAL_DOC

    draft = _attempt_entry(frame, outcome, assistant)

    async def waiting(tx: TaskTx, current: Tree) -> Tree:
        _current(current, frame)
        await _append_attempt(tx, frame, draft, assistant)
        (await tx.doc(PARTIAL_DOC))["blocks"] = []
        return await wait_overflow(tx, definition, frame, assistant)

    await runtime.commit(waiting)
    return True


def overflow_checkpoint(request: Tree, task_id: int, text: str) -> Tree:
    """The ``prepare`` frame an overflowing request frame waits in."""
    from .generation import _frame

    attempt = GenerationAttempt.read(request).number
    prepare = _frame("prepare", "prepare", request["identity"], None).to_tree()
    return {**prepare, "compacted": task_id, "overflow": text, "attempt": attempt}


async def wait_overflow(
    tx: TaskTx,
    definition: Task[Any, Any, Any],
    frame: CanonicalCheckpoint,
    assistant: AgentAssistantMessage,
) -> Tree:
    """Pi ``createCompaction`` with the generation as owner and the wait for
    it, in the commit that appended the overflowing answer."""
    from .generation_compaction import wait_compaction

    text = assistant.error_message or CONTEXT_OVERFLOW
    return await wait_compaction(
        tx,
        definition,
        OVERFLOW,
        lambda task_id: overflow_checkpoint(frame.to_tree(), task_id, text),
    )


def request_checkpoint(prepare: Tree, request: Tree, binding: str | None) -> Tree:
    """The request frame ``prepare`` commits: after a compaction this
    generation waited for it carries ``compacted`` (no other compaction
    starts, Pi), and after an overflow the attempt it retries (the retry
    budget is kept)."""
    compacted = prepare.get("compacted")
    number = prepare.get("attempt", 1)
    if binding is not None or number != 1:
        attempt = GenerationAttempt(number=number, binding=binding)
        request = {**request, "execution": attempt.to_tree()}
    if compacted is not None:
        request = {**request, "compacted": compacted}
    return request


def overflow_failure(prepare: Tree, outcome: Tree) -> str | None:
    """Pi: an overflow run fails with its text unless its compaction
    completed with a summary; ``None`` lets ``prepare`` go on."""
    if outcome["status"] == "completed" and "entryId" in outcome["result"]:
        return None
    return str(prepare[OVERFLOW])


def overflow_wait(
    current: Tree,
    state: Tree,
    tasks: list[Tree],
    conversations: list[Tree],
    staged: list[Tree],
    staged_conversations: list[Tree],
) -> bool:
    """Admit ``request``/``poll`` → ``prepare`` waiting on the one overflow
    compaction the generation creates in the same commit."""
    from .scheduler import UnsupportedTaskExecution, _owned

    try:
        before = current["state"]["checkpoint"]
        checkpoint = state["checkpoint"]
        task_id = checkpoint["compacted"]
        text = checkpoint[OVERFLOW]
        if (
            not generation_row(current)
            or current["version"] != GENERATION_VERSION
            or before.get("phase") not in ("request", "poll")
            or "compacted" in before
            or type(task_id) is not int
            or type(text) is not str
            or not text
            or checkpoint != overflow_checkpoint(before, task_id, text)
            or _owned(current, tasks, conversations)
            or staged_conversations
            or set(state) != {"status", "checkpoint", "on", "policy"}
            or state["policy"] != "allSettled"
            or state["on"] != [task_id]
            or [child["id"] for child in staged] != [task_id]
        ):
            raise ValueError
        (child,) = staged
        if (
            child["kind"] != "pi.compaction"
            or child.get("owner") != current["id"]
            or child["conversationId"] != current["conversationId"]
            or child["input"] != {"reason": OVERFLOW}
            or child["background"]
            or child["abortRequested"]
            or child.get("abandonOnRestart")
            or child["state"].get("status") != "pending"
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise UnsupportedTaskExecution(
            "An overflow compaction wait requires one new compaction the generation owns"
        ) from None
    return True
