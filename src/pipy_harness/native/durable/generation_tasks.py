"""Generation's real model-issued tool admission contract, before DE08 dispatch.

Adapted from Pi durable harness/tool.ts at
2ec55d808d455b1a64a2bf7888198207a096120a, MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt. Executable tool phases are deliberately
absent, rather than a placeholder handler claiming successful execution.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, cast

from .records import safe_integer, shape
from .tasks import Task, define_task

if TYPE_CHECKING:
    from .scheduler import TaskContext, TaskRuntime, TaskScheduler, _Invocation
    from .session_core import AsyncTx

GENERATION_NAME = "pi.generation"
GENERATION_VERSION = 1
TOOL_NAME = "pi.tool"
TOOL_VERSION = 2
# Built-in kinds whose phases end the task themselves once it was cut off the
# restart limit times in a row (Pi durable 1.5 LIMITS_RESTARTS); native durable
# compaction does not exist yet.
LIMITS_RESTARTS = frozenset({GENERATION_NAME, TOOL_NAME})


def tool_input(value: object) -> dict[str, object]:
    result = shape(value, {"kind", "assistant", "callId"})
    if (
        result["kind"] != "model"
        or type(result["callId"]) is not str
        or not result["callId"]
    ):
        raise ValueError("Durable model tool admission is incompatible")
    safe_integer(result["assistant"])
    return result


def _initial(value: object) -> dict[str, object]:
    tool_input(value)
    return {"phase": "call"}


async def abort_tool(
    record: dict[str, Any], runtime: TaskRuntime, context: TaskContext
) -> None:
    from .tool_execution import settle_aborted_tool

    await runtime.commit(settle_aborted_tool, context)


TOOL_TASK: Task[Any, Any, Any] = define_task(
    TOOL_NAME, TOOL_VERSION, _initial, {}, abort_tool
)


def provider_phase(row: dict[str, Any]) -> bool:
    checkpoint = row["state"].get("checkpoint")
    return (
        row["kind"] == GENERATION_NAME
        and row["version"] == GENERATION_VERSION
        and isinstance(checkpoint, dict)
        and checkpoint.get("phase") in ("request", "retry", "poll")
    )


async def request_leaf_abort(
    scheduler: TaskScheduler, task_id: int
) -> Literal["marked", "terminal"]:
    from .ordinary_abort import request
    from .scheduler import UnsupportedTaskExecution

    while True:
        with scheduler._guard:
            indexed = scheduler._index.get(task_id)
        mark = (
            abort_provider_leaf
            if indexed is not None and indexed.to_tree()["kind"] == GENERATION_NAME
            else request
        )
        try:
            return await mark(scheduler, task_id)
        except UnsupportedTaskExecution:
            # Both marks validate the actual transaction row. A rejection
            # from an obsolete route cannot reject the replacement row.
            # Publications replace the indexed object even for A -> B -> A.
            with scheduler._guard:
                if scheduler._index.get(task_id) is indexed:
                    raise


async def abort_provider_leaf(
    scheduler: TaskScheduler, task_id: int
) -> Literal["marked", "terminal"]:
    """Mark a standalone provider leaf on the same line as its next dispatch."""
    import concurrent.futures

    from .ordinary_abort import _admission, _healthy, _mark_row, _retirement
    from .ordinary_ownership import _capture_async
    from .scheduler import UnsupportedTaskExecution

    async def mark(tx: AsyncTx) -> tuple[str, _Invocation | None]:
        record = await tx.task(task_id)
        if record is None:
            raise ValueError("Unknown task")
        row = cast(dict[str, Any], record.to_tree())
        if row["state"]["status"] == "terminal":
            _admission(scheduler, row, None)
            return "terminal", None
        if (
            not provider_phase(row)
            or row.get("abandonOnRestart")
            or "abortReason" in row
            or not (await _capture_async(tx)).root_leaf(task_id)
        ):
            raise UnsupportedTaskExecution(
                "Provider abort requires a standalone request, retry or poll"
            )
        invocation = _admission(scheduler, row, None)
        _mark_row(tx, row)
        return "marked", invocation

    closed: concurrent.futures.Future[None] = concurrent.futures.Future()
    unsubscribe = scheduler._session.subscribe_close(lambda: closed.set_result(None))
    try:
        receipt: tuple[str, _Invocation | None] = await scheduler._session.acommit(mark)
        result, invocation = receipt
        if invocation is not None:
            await _retirement(scheduler, invocation, closed)
        _healthy(scheduler)
        return cast(Literal["marked", "terminal"], result)
    finally:
        unsubscribe()
