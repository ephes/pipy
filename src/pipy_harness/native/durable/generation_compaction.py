"""Threshold compaction in generation preparation (DE29e, DE29f1).

Adapted from Pi durable ``harness/generation.ts`` (``thresholdCompaction``,
``compactionFailure`` and the threshold branches of ``prepare``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

Before its request, a generation estimates the context it is about to send
(Pi ``estimateContext``), when range selection finds a cut:

- above ``contextWindow - reserveTokens`` (blocking, DE29f1), preparation
  appends nothing and instead creates a ``pi.compaction`` with reason
  ``threshold`` that the generation owns, and waits for it in the same
  commit (checkpoint ``prepare`` with ``compacted`` and ``threshold``). The
  compaction appends its summary directly. When it ends, ``prepare`` runs
  again and sends the request once, without another threshold compaction:
  on the summary, or on the unchanged context when there is none (declined,
  nothing found under a changed policy, or failed, faulted or orphaned: Pi
  fails the run then, native keeps the session usable). An aborted one
  fails the run with ``model_error``;
- above ``contextWindow - reserveTokens - backgroundTokens`` (background,
  DE29e), the commit that ends preparation starts a conversation-owned
  background compaction, unless a compaction is listed in ``pipy.live`` in
  that commit. The run does not wait for it.

After :data:`AUTOMATIC_FAILURES` automatic compactions failed in a row,
none starts (:func:`paused`) until one produces a summary: each attempt is a
paid request.

The thresholds need a registered ``pi.compaction`` definition on the
generation's scheduler; without one nothing is estimated (``generation.py``
checks this before importing this module), which keeps the defaults
unchanged. The policy is read from that definition's settings
source (the one its selection reads), for the generation's model. A
definition without a model, or one that summarizes with another model,
starts nothing: it would fail ``no_model`` or select under another
model's policy on every turn.

The native generation can wait only on graphs the scheduler admits
(tool rounds, after-run tasks); :func:`blocking_wait` admits the blocking
wait and :func:`wake_blocked` wakes the generation once its compaction is
terminal, both called next to the after-run drain in
``generation_run_end.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, cast

from pipy_harness.native.agent.messages import AgentTranscriptMessage
from pipy_harness.native.catalog import NativeModelSpec

from .agent_settings import Settings
from .canonical_codec import decode_canonical
from .compaction import (
    CompactionPolicy,
    compaction_policy,
    estimate_context,
    select_cut,
)
from .context import ContextView
from .generation_tasks import GENERATION_VERSION, generation_row
from .scheduler import TaskRuntime, TaskTx
from .submissions import LIVE
from .task_values import identity
from .tasks import Task

Tree = dict[str, Any]

THRESHOLD = "threshold"
PREPARE = "prepare"


def _registered(
    runtime: TaskRuntime, spec: NativeModelSpec
) -> tuple[Task[Any, Any, Any], Any] | None:
    """The scheduler's ``pi.compaction`` definition and its settings getter,
    when it summarizes with the generation's model."""
    from .compaction_task import COMPACTION_NAME, compaction_settings

    scheduler = runtime._scheduler
    with scheduler._guard:
        bindings = scheduler._definition_generation.bindings
    binding = bindings.get(identity(COMPACTION_NAME))
    if binding is None:
        return None
    settings = compaction_settings(binding.source, spec.provider_name, spec.model_id)
    if settings is None:
        return None
    return binding.source, settings


async def runtime_policy(
    runtime: TaskRuntime, spec: NativeModelSpec, settings: Settings
) -> CompactionPolicy:
    """The policy for ``spec`` in the task's conversation: ``settings`` under
    what the conversation's ``pi.agent`` stores now (Pi
    ``compactionPolicy(settings, model, agent.compaction)``). Read without
    creating the document, also for a scheduler without an agent source."""
    from .agent import AGENT_DOC

    found: list[Any] = []

    async def read(tx: TaskTx, _current: object) -> None:
        stored = await tx.peek_doc(AGENT_DOC)
        found.append(None if stored is None else stored.thaw())

    await runtime.commit(read)
    agent = found[-1]
    return compaction_policy(
        settings,
        spec.provider_name,
        spec.model_id,
        None if agent is None else agent.get("compaction"),
    )


# ─── Blocking threshold (DE29f1) ──────────────────────────────────────────


async def blocking_inputs(
    runtime: TaskRuntime, spec: NativeModelSpec
) -> tuple[Task[Any, Any, Any], CompactionPolicy] | None:
    """The compaction definition and the policy the blocking threshold
    checks, read once when ``prepare`` starts (Pi reads ``runtime.settings``
    there); ``None`` when no threshold applies."""
    registered = _registered(runtime, spec)
    if registered is None:
        return None
    definition, settings = registered
    policy = await runtime_policy(runtime, spec, settings(runtime))
    if not policy.enabled or policy.window(spec.context_window) <= 0:
        return None
    return definition, policy


async def paused(tx: Any, conversation_id: int | None = None) -> bool:
    """Whether ``pipy.live`` records that automatic compaction failed
    :data:`AUTOMATIC_FAILURES` times in a row."""
    from .compaction_task import AUTOMATIC_FAILURES, automatic_failures

    live = await (
        tx.doc(LIVE)
        if conversation_id is None
        else tx.doc(LIVE, conversation_id=conversation_id)
    )
    return automatic_failures(live) >= AUTOMATIC_FAILURES


def blocks(
    view: ContextView,
    planned: Sequence[dict[str, object]],
    spec: NativeModelSpec,
    policy: CompactionPolicy,
) -> bool:
    """Pi ``thresholdCompaction`` for the blocking threshold: the context of
    ``view`` plus the ``pi.system`` drafts preparation would append is above
    ``contextWindow - reserveTokens`` and range selection finds a cut."""
    extra = [
        cast(AgentTranscriptMessage, decode_canonical(message))
        for draft in planned
        for message in cast(list[object], draft.get("model", []))
    ]
    blocking = policy.window(spec.context_window) - policy.reserve_tokens
    if estimate_context(view, extra) <= blocking:
        return False
    return select_cut(view, policy.keep_recent_tokens) is not None


async def wait_blocking(
    tx: TaskTx, definition: Task[Any, Any, Any], checkpoint: Tree
) -> Tree:
    """Pi ``createCompaction`` with the generation as owner, and the
    generation's wait for it, in one commit; ``checkpoint`` is the stored
    ``prepare`` frame. Nothing else is written: the transcript is unchanged
    until the compaction appends."""
    return await wait_compaction(
        tx,
        definition,
        THRESHOLD,
        lambda task_id: {**checkpoint, "compacted": task_id, "threshold": True},
    )


async def wait_compaction(
    tx: TaskTx,
    definition: Task[Any, Any, Any],
    trigger: str,
    checkpoint: Callable[[int], Tree],
) -> Tree:
    """The generation's wait for a compaction it owns, created and shown live
    in this commit; ``checkpoint`` is its frame meanwhile."""
    task_id = await tx.create_task(definition, {"reason": trigger})
    live = await tx.doc(LIVE)
    live.setdefault("compactions", []).append(
        {"taskId": task_id, "trigger": trigger, "blocking": True, "attempt": 1}
    )
    return {
        "status": "waiting",
        "checkpoint": checkpoint(task_id),
        "on": [task_id],
        "policy": "allSettled",
    }


def compaction_failure(outcome: Tree) -> str | None:
    """The run's error text for a blocking compaction that was aborted, else
    ``None``. Pi's ``compactionFailure`` also fails the run of one that
    failed, faulted or was orphaned; here its request is sent on the unchanged
    context, which often still fits (the reserve is free), and
    ``pipy.live`` keeps the failure."""
    return "Compaction was aborted" if outcome["status"] == "aborted" else None


def _blocked_checkpoint(checkpoint: object) -> int | None:
    """The compaction a stored ``prepare`` checkpoint waits for."""
    if type(checkpoint) is not dict or checkpoint.get("phase") != PREPARE:
        return None
    compacted = checkpoint.get("compacted")
    return compacted if type(compacted) is int else None


def blocking_wait(
    current: Tree,
    state: Tree,
    tasks: list[Tree],
    conversations: list[Tree],
    staged: list[Tree],
    staged_conversations: list[Tree],
) -> bool:
    """Admit ``prepare`` → waiting on the one blocking compaction the
    generation creates in the same commit (from :func:`wait_blocking`)."""
    from .scheduler import UnsupportedTaskExecution, _owned

    checkpoint = state["checkpoint"]
    if "overflow" in checkpoint:
        from .generation_overflow import overflow_wait

        return overflow_wait(
            current, state, tasks, conversations, staged, staged_conversations
        )
    try:
        before = current["state"]["checkpoint"]
        task_id = _blocked_checkpoint(checkpoint)
        expected = {**before, "compacted": task_id, "threshold": True}
        if (
            not generation_row(current)
            or current["version"] != GENERATION_VERSION
            or task_id is None
            or "compacted" in before
            or checkpoint != expected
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
            or child["input"] != {"reason": THRESHOLD}
            or child["background"]
            or child["abortRequested"]
            or child.get("abandonOnRestart")
            or child["state"].get("status") != "pending"
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise UnsupportedTaskExecution(
            "A blocking compaction wait requires one new compaction the generation owns"
        ) from None
    return True


def wake_blocked(row: Tree, by_id: dict[int, Tree]) -> Tree | None:
    """The pending state of a generation waiting for its blocking compaction
    once that compaction is terminal, else ``None``."""
    state = row["state"]
    checkpoint = state.get("checkpoint")
    task_id = _blocked_checkpoint(checkpoint)
    if task_id is None or state.get("on") != [task_id]:
        return None
    child = by_id.get(task_id)
    if (
        child is None
        or child.get("owner") != row["id"]
        or child["state"]["status"] != "terminal"
    ):
        return None
    return {"status": "pending", "checkpoint": checkpoint}


# ─── Background threshold (DE29e) ─────────────────────────────────────────


async def background_threshold(
    runtime: TaskRuntime, spec: NativeModelSpec, cutoff: int
) -> Task[Any, Any, Any] | None:
    """Pi ``thresholdCompaction`` for the background threshold: the
    compaction definition to start in the preparation commit, or ``None``.

    The estimate covers the committed context at ``cutoff``, which already
    holds the ``pi.system`` entries an agent's preparation appended (Pi
    estimates the view plus the planned entries). Above the blocking
    threshold nothing starts here: preparation waited for a blocking
    compaction instead, or found no cut, or already compacted.
    """

    registered = _registered(runtime, spec)
    if registered is None:
        return None
    definition, settings = registered
    policy = await runtime_policy(runtime, spec, settings(runtime))
    window = policy.window(spec.context_window)
    if not policy.enabled or window <= 0 or policy.background_tokens <= 0:
        return None
    view = await runtime.context(runtime.conversation_id, at=cutoff)
    blocking = window - policy.reserve_tokens
    tokens = estimate_context(view)
    if tokens <= blocking - policy.background_tokens or tokens > blocking:
        return None
    if select_cut(view, policy.keep_recent_tokens) is None:
        return None
    return definition


async def start_background(tx: TaskTx, definition: Task[Any, Any, Any]) -> None:
    """In the preparation commit: Pi ``createCompaction`` for a background
    threshold compaction (``definition`` from :func:`background_threshold`),
    only while no compaction is listed, so one admitted during preparation
    counts."""

    live = await tx.doc(LIVE)
    if live.get("compactions") is not None or await paused(tx):
        return
    task_id = await tx._tx.create_task(
        definition,
        {"reason": THRESHOLD},
        ownership={"kind": "conversation"},
        conversation_id=tx._conversation_id,
        background=True,
    )
    live.setdefault("compactions", []).append(
        {"taskId": task_id, "trigger": THRESHOLD, "blocking": False, "attempt": 1}
    )
