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
# Version 2 adds the run-end phases ``finish`` and ``drain`` (DE22d, Pi 1.5
# ``afterRun``). A stored version 1 record migrates unchanged (Pi's
# migration is the identity): its frames keep ``definition_version`` 1.
GENERATION_VERSION = 2
# Generation versions whose stored records and frames native reads.
GENERATION_VERSIONS = (1, 2)
TOOL_NAME = "pi.tool"
TOOL_VERSION = 2
# Built-in kinds whose phases end the task themselves once it was cut off the
# restart limit times in a row (Pi durable 1.5 LIMITS_RESTARTS); native durable
# compaction does not exist yet.
LIMITS_RESTARTS = frozenset({GENERATION_NAME, TOOL_NAME})


def generation_row(row: dict[str, Any]) -> bool:
    """Whether ``row`` is a ``pi.generation`` record of a version native reads."""
    version = row["version"]
    return bool(
        row["kind"] == GENERATION_NAME
        and type(version) is int
        and version in GENERATION_VERSIONS
    )


def frame_version(value: object, row_version: object = GENERATION_VERSION) -> int:
    """The ``definition_version`` a stored generation frame is decoded with.

    A frame keeps the version that wrote it: a version 1 frame stays valid in
    a record migrated to version 2, never a newer frame in an older record.
    Anything else decodes with a version it does not carry and fails there.
    """
    version = value.get("definition_version") if type(value) is dict else None
    known = type(row_version) is int and row_version in GENERATION_VERSIONS
    if (
        type(version) is int
        and version in GENERATION_VERSIONS
        and known
        and version <= cast(int, row_version)
    ):
        return version
    # A newer or unknown frame decodes with the record's own version (or the
    # current one), which its ``definition_version`` cannot match.
    return cast(int, row_version) if known else GENERATION_VERSION


def migrate_generation(input: object, checkpoint: object, version: object) -> Any:
    """Pi 1.5 ``GenerationTask.migrate``: a version 1 record is kept as it is.

    Version 1 has no ``finish`` or ``drain`` phase and no other shape
    version 2 reads differently, so its input and checkpoint carry over.
    """
    if version != 1:
        raise ValueError("pi.generation migrates only from version 1")
    return {"input": input, "checkpoint": checkpoint}


def generation_migrates(row: dict[str, Any], definition: Task[Any, Any, Any]) -> bool:
    """Whether ``definition`` migrates the stored generation ``row`` (1 to 2).

    Built-in kinds never take a host's migration: only the native
    generation's own handler moves a version 1 record to version 2.
    """
    checkpoint = row["state"].get("checkpoint")
    # A version 1 record holds only version 1 frames; one that claims a newer
    # frame is not migrated, so it never runs as version 2.
    # Plain ``finish``/``drain`` checkpoints exist only in version 2.
    newer = type(checkpoint) is dict and (
        checkpoint.get("definition_version", 1) != 1
        or checkpoint.get("phase") in ("finish", "drain")
    )
    return bool(
        row["kind"] == GENERATION_NAME
        and row["version"] == 1
        and type(row["version"]) is int
        and definition.version == GENERATION_VERSION
        and definition.migrate is migrate_generation
        and not newer
    )


def migrated_generation(
    row: dict[str, Any], definition: Task[Any, Any, Any]
) -> dict[str, Any]:
    """``row`` moved to ``definition``'s version by its migration."""
    from .tasks import migrate

    return migrate(definition, row)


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


def nested_tool_input(value: object) -> dict[str, Any]:
    """A nested call a running tool made (Pi ``ToolTaskInput`` ``nested``):
    its caller task, the caller's call ID, its key and the call itself."""
    result = cast(
        dict[str, Any], shape(value, {"kind", "parent", "parentCallId", "key", "call"})
    )
    call = shape(result["call"], {"id", "name", "arguments"})
    if (
        result["kind"] != "nested"
        or type(result["parentCallId"]) is not str
        or not result["parentCallId"]
        or not nested_key(result["key"])
        or type(call["name"]) is not str
        or not call["name"]
        or call["id"] != result["parentCallId"] + "/" + result["key"]
        or type(call["arguments"]) is not dict
    ):
        raise ValueError("Durable nested tool admission is incompatible")
    safe_integer(result["parent"])
    return result


def nested_key(value: object) -> bool:
    """A nested call key: a nonempty string without ``/`` (Pi ``checkKey``;
    the explicit-key refusals of ``__proto__`` and positive integers are the
    caller API's, since default keys are those integers)."""
    return type(value) is str and bool(value) and "/" not in value


def any_tool_input(value: object) -> dict[str, Any]:
    """A model-issued or a nested call's input."""
    if type(value) is dict and value.get("kind") == "nested":
        return nested_tool_input(value)
    return tool_input(value)


def is_nested(row: dict[str, Any]) -> bool:
    return (
        row["kind"] == TOOL_NAME
        and type(row.get("input")) is dict
        and row["input"].get("kind") == "nested"
    )


def _initial(value: object) -> dict[str, object]:
    any_tool_input(value)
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
        generation_row(row)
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
