"""The abort settlement of a tool call (Pi's tool ``abort`` handler).

An aborted call never runs its tool again. With a receipt or under verified
settlement it ends as those say; otherwise it settles the result the handler
builds from what the call reported (:func:`_abort_ending`), after the
``afterTool`` hooks when this attempt may still run them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, cast
from uuid import uuid4

from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor

from .codec import OwnedJson
from .generation_tasks import TOOL_NAME, is_nested, unoffered
from .hooks import ToolHookParent, phase_agent, phase_hooks, scheduler_source
from .scheduler import TaskContext, TaskRuntime, TaskTx
from .tool_execution import (
    PROGRESS_DOC,
    RECEIPT_DOC,
    _append_saved,
    _Registration,
    _store_nested,
    _Tool,
)
from .tool_hooks import after_tool, raw_arguments, stored_arguments
from .tool_output_window import harness_result_diagnostics
from .tool_parks import cancel_parked
from .tool_progress_values import detail_value, progress
from .tool_resolution import resolve
from .tool_values import (
    checkpoint,
    match_result,
    native_tool_output,
    receipt,
    refuse,
)
from .verified_failure import REFERENCE

Tree = dict[str, Any]


@dataclass(frozen=True)
class _AbortEnding:
    """The result an aborted call without a receipt settles with (Pi's tool
    ``abort`` handler, ``fromSlot``), before the ``afterTool`` hooks."""

    state: Tree
    call: Any
    code: str
    message: str
    arguments: Callable[[], object]
    outcome: ToolExecutionOutcome
    # The output builder under a tool's stored limits (``None``: the
    # native bound).
    builder: Callable[[Tree | None], Callable[[ToolExecutionOutcome, bool], Tree]]
    # Whether the call's intent had committed (``ToolHookCall.started``).
    started: bool


async def abort_tool_task(
    record: Tree,
    runtime: TaskRuntime,
    context: TaskContext,
    driver: _Tool | None = None,
) -> None:
    """Pi's tool ``abort`` handler (DE45c-R4, U45). A call with a receipt,
    or under verified settlement, ends as before (``settle_aborted_tool``);
    one without settles its ``aborted``, ``interrupted``, ``abandoned`` or
    ``tool_unavailable`` result through ``afterTool``, unless the attempt
    is the last the restart limit allows: the hooks may be what cuts it
    off. A model-issued call appends its result entry, a nested call stores
    its result for its caller. The result is bounded by the called tool's
    output limits (Pi ``toolForLimits``), when ``driver`` resolves it."""

    found: list[_AbortEnding | None] = []

    async def read(tx: TaskTx, current: Tree) -> None:
        found.append(await _abort_ending(tx, current))

    await runtime.commit(read, context)
    ending = found[0]
    if ending is None:
        subject = (
            await driver.subject(record, runtime)
            if driver is not None
            and is_nested(record)
            and _hooks_may_run(runtime, record)
            else None
        )
        await runtime.commit(
            lambda tx, current: settle_aborted_tool(tx, current, None, subject), context
        )
        return
    source = scheduler_source(runtime)
    runner = None
    resolved = True
    if _hooks_may_run(runtime, record):
        runner = await phase_hooks(
            source, runtime, context, TOOL_NAME, () if driver is None else driver.own
        )
        if is_nested(record):
            value = record["input"]
            runner.parent = ToolHookParent(value["parent"], value["parentCallId"])
        agent = runner.agent
    else:
        # No hook runs, so none is checked; the agent still resolves the
        # tool's limits, and a tool it cannot resolve has none.
        try:
            agent = await phase_agent(source, runtime)
        except Exception:  # noqa: BLE001 - the result is settled regardless
            agent, resolved = None, False
    # Its outside work may go on while no code of the tool runs (Pi 1.6).
    await cancel_parked(driver, runtime, agent, record, ending.call)
    settled = await after_tool(
        runner,
        ending.call,
        ending.arguments,
        ending.outcome,
        ending.code,
        ending.builder(
            _abort_limits(driver, agent, record, ending.call) if resolved else None
        ),
        message=ending.message,
        started=ending.started,
    )

    # Tool code, like the hooks: none on the last attempt.
    subject = (
        await driver.subject(record, runtime)
        if driver is not None and runner is not None and is_nested(record)
        else None
    )

    async def store(tx: TaskTx, current: Tree) -> Tree:
        if OwnedJson(current["state"]) != OwnedJson(ending.state):
            refuse()
        return await settle_aborted_tool(tx, current, settled, subject)

    await runtime.commit(store, context)


def _abort_limits(
    driver: _Tool | None, agent: Any, record: Tree, call: Any
) -> Tree | None:
    """The stored output limits of the tool an aborted call names (Pi
    ``toolForLimits``): none for an unoffered call, or when it does not
    resolve."""
    nested = is_nested(record)
    if driver is None or (not nested and unoffered(record["input"])):
        return None
    try:
        registration = resolve(driver, agent, call.tool_name, nested=nested)
    except Exception:  # noqa: BLE001 - Pi: a tool that fails to resolve has none
        return None
    return registration.limits if isinstance(registration, _Registration) else None


# A call aborted before it reported anything dropped nothing.
_NO_SLOT: Tree = {"droppedBytes": 0, "droppedLines": 0}


def _hooks_may_run(runtime: TaskRuntime, record: Tree) -> bool:
    """Pi: ``(task.restarts ?? 0) < restartLimit - 1``. The scheduler runs
    an abort handler only below the limit, so its last attempt skips the
    hooks."""
    scheduler = runtime._scheduler
    with scheduler._guard:
        limit = scheduler._restart_policy.limit
    return limit is None or record.get("restarts", 0) < limit - 1


async def settle_aborted_tool(
    tx: TaskTx,
    current: Tree,
    settled: tuple[ToolExecutionOutcome, Tree] | None = None,
    subject: Tree | None = None,
) -> Tree:
    """An abort never reissues a tool. Preserve its receipt or verified
    settlement; otherwise settle the result Pi's abort handler writes:
    ``settled`` after the hooks, else as built (a nested call its settling
    caller ends in its own commit, DE24c). A nested call always leaves its
    caller a result (DE25d)."""
    frame = checkpoint(current["state"]["checkpoint"])
    if REFERENCE in current.get("memos", {}) or "failure" in frame:
        from .verified_settlement import settle

        return await settle(tx, current)
    if frame["phase"] != "call":
        raw = (await tx.doc(RECEIPT_DOC)).snapshot().thaw()
        if raw:
            saved, outcome = receipt(raw)
            key = frame.get("key") or (frame.get("intent") or {}).get("key")
            if saved["key"] != key or saved["call"] != current["input"]:
                refuse()
            result = await (
                _store_nested(tx, current, saved, subject)
                if is_nested(current)
                else _aborted_model_receipt(tx, current, saved, outcome)
            )
            return {
                "status": "terminal",
                "outcome": {"status": "aborted", "result": result},
            }
    ending = await _abort_ending(tx, current)
    if ending is None:
        refuse()
    assert ending is not None
    if settled is None:
        settled = await after_tool(
            None,
            ending.call,
            ending.arguments,
            ending.outcome,
            ending.code,
            ending.builder(None),
        )
    outcome, output = settled
    if is_nested(current):
        saved = {"nativeToolOutput": output}
        result = await _store_nested(tx, current, saved, subject)
    else:
        intent = frame.get("intent")
        key = (
            frame.get("key")
            or (intent or {}).get("key")
            or current.get("memos", {}).get("pi.tool.call-key")
            or "pipy-tool-" + uuid4().hex
        )
        saved = {
            "version": output["version"],
            "intent": intent,
            "call": current["input"],
            "key": key,
            "nativeToolOutput": output,
        }
        receipt(saved)
        result = await _aborted_model_receipt(tx, current, saved, outcome)
    terminal: Tree = {"status": "aborted", "result": result}
    if frame["phase"] != "call" and _may_have_run(frame, current):
        # The execution uncertainty stays on the outcome (DE25d).
        terminal["reason"] = "interrupted"
    return {"status": "terminal", "outcome": terminal}


async def _aborted_model_receipt(
    tx: TaskTx, current: Tree, saved: Tree, outcome: ToolExecutionOutcome
) -> Tree:
    """An aborted model-issued call's receipt becomes its result entry."""
    match_result(outcome.result, await _round_call(tx, current))
    return await _append_saved(tx, saved, outcome)


async def _round_call(tx: TaskTx, current: Tree) -> Any:
    """An aborted model-issued call as its generation's round holds it,
    whether or not the generation is marked as well."""
    from .scheduler import _tasks
    from .tool_graph import owned_child, round_context

    parent_id = current.get("owner")
    if parent_id is None:
        refuse()
    parent_record = await tx._tx.task(parent_id)
    if parent_record is None:
        refuse()
    parent = cast(Tree, parent_record.to_tree())
    value, assistant, _ = await round_context(
        tx._tx, parent, aborting=parent["abortRequested"]
    )
    rows = await _tasks(tx._tx)
    for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
        if slot.get("taskId") == current["id"]:
            owned_child(parent, value["assistant"], call, slot, rows)
            return call
    refuse()


def _may_have_run(frame: Tree, current: Tree) -> bool:
    """A call without a receipt that may have reached its effect."""
    return bool(
        frame["phase"] != "blocked"
        or frame.get("intent") is not None
        or current.get("memos", {}).get("pi.tool.call-key")
    )


async def _abort_ending(tx: TaskTx, current: Tree) -> _AbortEnding | None:
    """The result Pi's tool ``abort`` handler builds from the call's slot
    (``fromSlot``), or ``None`` when a receipt or verified settlement ends
    the call. The code: ``tool_unavailable`` for an unoffered call,
    ``aborted`` for an abort that is not a restart, else ``interrupted``
    (it may have run) or ``abandoned`` (not started). The result has the
    output (model-issued calls only: only the model reads output), details
    and diagnostics the call reported so far and the code's diagnostic; a
    nested call's output also records it as ``ended`` (DE37b)."""
    from .tool_graph import nested_agent_call
    from .tool_structured import harness_diagnostic

    frame = checkpoint(current["state"]["checkpoint"])
    if REFERENCE in current.get("memos", {}) or "failure" in frame:
        return None
    if frame["phase"] != "call" and (await tx.doc(RECEIPT_DOC)).snapshot().thaw():
        return None
    nested = is_nested(current)
    value = current["input"]
    call = nested_agent_call(current) if nested else await _round_call(tx, current)
    name = call.tool_name
    uncertain = frame["phase"] != "call" and _may_have_run(frame, current)
    if not nested and unoffered(value):
        code, message = "tool_unavailable", f"Tool {name} is not available"
    elif current.get("abortReason") != "restart":
        code, message = "aborted", f"Tool {name} was aborted"
    elif frame["phase"] == "parked":
        code = "abandoned"
        message = f"Tool {name} was parked: its caller ended with a restart"
    elif uncertain:
        code = "interrupted"
        message = f"Tool {name} was interrupted by a restart and may have partially run"
    else:
        code = "abandoned"
        message = f"Tool {name} was not started: its caller ended with a restart"
    raw = (await tx.doc(PROGRESS_DOC)).snapshot().thaw()
    retained = cast(Tree, progress(raw).thaw()) if raw else None
    if retained is not None and retained["call"] != value:
        refuse()
    reported = [] if retained is None else retained["diagnostics"]
    added = harness_diagnostic(code, message, reported)
    text = "" if nested or retained is None else retained["output"]
    result = ToolExecutor({}).error_result(call, text)
    outcome = ToolExecutionOutcome(
        replace(
            result,
            details=NO_TOOL_DETAILS
            if retained is None
            else detail_value(retained["details"]),
        ),
        execution_seconds=None,
    )
    # The reason whole, also when the diagnostic had no room (DE37b).
    cause = {"code": code, "message": message} if nested else None

    def builder(
        limits: Tree | None,
    ) -> Callable[[ToolExecutionOutcome, bool], Tree]:
        def build(value: ToolExecutionOutcome, erred: bool) -> Tree:
            # Pi's limits report the slot's cut while the hooks kept its
            # output, then their own cut of the text (``afterHarnessResult``);
            # they also bound a hook's text for a nested caller.
            cuts = (
                []
                if limits is None
                else harness_result_diagnostics(
                    limits,
                    # A nested result discards what the call reported.
                    _NO_SLOT if retained is None or nested else retained,
                    value.result.content == outcome.result.content,
                    value.result.content.value,
                )
            )
            return native_tool_output(
                value,
                datetime.now(timezone.utc),
                diagnostics=[
                    *reported,
                    *([added] if erred and added is not None else []),
                    *cuts,
                ],
                ended=cause if erred else None,
                limits=limits,
            )

        return build

    intent = frame.get("intent")
    return _AbortEnding(
        cast(Tree, OwnedJson(current["state"]).thaw()),
        call,
        code,
        message,
        stored_arguments(intent["arguments"])
        if intent is not None
        else raw_arguments(call),
        outcome,
        builder,
        intent is not None,
    )
