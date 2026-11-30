"""Generation's real model-issued tool admission contract, before DE08 dispatch.

Adapted from Pi durable harness/tool.ts at
2ec55d808d455b1a64a2bf7888198207a096120a, MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt. Executable tool phases are deliberately
absent, rather than a placeholder handler claiming successful execution.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .records import safe_integer, shape
from .tasks import Task, define_task

if TYPE_CHECKING:
    from .scheduler import TaskContext, TaskRuntime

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
