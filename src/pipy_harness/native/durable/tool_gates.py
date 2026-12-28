"""Tool calls parked before they run (Pi 1.6, gates).

Adapted from Pi durable 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55)
``src/harness/tool.ts`` (``parkAtGate``, ``gatedCall``) and ``scheduler.ts``
(``#wakeGate``), MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A ``beforeTool`` hook that returns ``{"sleep": ...}`` parks the call in its
``call`` phase: the task sleeps without an invocation. Every wake runs the
whole phase and all hooks again. Besides its signals and its deadline, an open
and each change of the registry wake it, so the gates installed then decide.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from .generation_tasks import TOOL_NAME

if TYPE_CHECKING:
    from .scheduler import TaskRuntime, TaskScheduler, TaskTx
    from .tool_hooks import GateSleep

Tree = dict[str, Any]


def gated_call(row: Tree) -> bool:
    """Whether a task is a tool call parked before its intent."""
    state = row["state"]
    return (
        row["kind"] == TOOL_NAME
        and state["status"] == "sleeping"
        and cast(Tree, state["checkpoint"]).get("phase") == "call"
    )


def wake_gates(scheduler: TaskScheduler) -> None:
    """Ask the gates of every parked call again at the next pass."""
    with scheduler._guard:
        scheduler._gate_wakes.update(
            id
            for id, record in scheduler._index.items()
            if gated_call(record.to_tree())
        )


async def park_at_gate(
    runtime: TaskRuntime, checkpoint: Tree, sleep: GateSleep
) -> str | None:
    """Commit the sleep; why it is invalid instead when it breaks a rule (no
    ``until`` or signals, a used key, a bad deadline)."""
    from .tool_values import refuse

    wanted = cast(Tree, sleep.state.thaw())
    if not wanted.keys() <= {"until", "signals"}:
        return "a sleep has only until and signals"

    async def park(_tx: TaskTx, current: Tree) -> Tree:
        if current["state"]["checkpoint"] != checkpoint:
            refuse()
        return {"status": "sleeping", "checkpoint": checkpoint, **wanted}

    try:
        await runtime.commit(park)
    except (TypeError, ValueError) as error:
        return str(error)
    _wake_outdated(runtime)
    return None


def _wake_outdated(runtime: TaskRuntime) -> None:
    """A registry change while the gate ran did not find this call asleep."""
    scheduler, snapshot = runtime._scheduler, runtime._invocation.snapshot
    agent = scheduler._agent
    if agent is not None and agent.registry.snapshot() is not snapshot:
        with scheduler._guard:
            scheduler._gate_wakes.add(runtime.task_id)
        scheduler._kick()


__all__ = ["gated_call"]
