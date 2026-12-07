"""Threshold compaction in generation preparation (DE29e).

Adapted from Pi durable ``harness/generation.ts`` (``thresholdCompaction``
and the background branch of ``prepare``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

Before its request, a generation estimates the context it is about to send
(Pi ``estimateContext``). Above ``contextWindow - reserveTokens -
backgroundTokens``, when range selection finds a cut, the commit that ends
preparation starts a conversation-owned background ``pi.compaction`` with
reason ``threshold``, unless a compaction is listed in ``pipy.live`` in that
commit. The run does not wait for it: its summary is placed like any other
(DE29c). The blocking threshold (DE29f1) is not taken yet: above
``contextWindow - reserveTokens`` the background compaction starts too.

The threshold needs a registered ``pi.compaction`` definition on the
generation's scheduler; without one nothing is estimated (``generation.py``
checks this before importing this module), which keeps the defaults
unchanged. The policy is read from that definition's settings
source (the one its selection reads), for the generation's model. A
definition without a model, or one that summarizes with another model,
starts nothing: it would fail ``no_model`` or select under another
model's policy on every turn.
"""

from __future__ import annotations

from typing import Any

from pipy_harness.native.catalog import NativeModelSpec

from .compaction import compaction_policy, estimate_context, select_cut
from .scheduler import TaskRuntime, TaskTx
from .submissions import LIVE
from .task_values import identity
from .tasks import Task

THRESHOLD = "threshold"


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


async def background_threshold(
    runtime: TaskRuntime, spec: NativeModelSpec, cutoff: int
) -> Task[Any, Any, Any] | None:
    """Pi ``thresholdCompaction`` for the background threshold: the
    compaction definition to start in the preparation commit, or ``None``.

    The estimate covers the committed context at ``cutoff``, which already
    holds the ``pi.system`` entries an agent's preparation appended (Pi
    estimates the view plus the planned entries).
    """

    registered = _registered(runtime, spec)
    if registered is None:
        return None
    definition, settings = registered
    policy = compaction_policy(settings(), spec.provider_name, spec.model_id)
    window = spec.context_window
    if not policy.enabled or window <= 0 or policy.background_tokens <= 0:
        return None
    view = await runtime.context(runtime.conversation_id, at=cutoff)
    background = window - policy.reserve_tokens - policy.background_tokens
    if estimate_context(view) <= background:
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
    if live.get("compactions") is not None:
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
