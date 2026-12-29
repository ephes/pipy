"""Tools that sleep: ``execute`` returns a park instead of a result (Pi 1.6).

Adapted from Pi durable 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55)
``src/harness/parks.ts`` and ``src/harness/tool.ts`` (``park``, ``parked``,
``cancel``), MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A tool that waits for something outside returns ``ToolPark``. Its call then
sleeps in the ``parked`` phase without an invocation and without a thread.
When a signal arrives, the time comes or the nested calls it waits for
(``on``) ended, the tool runs again with the same arguments;
``context.api.wake`` says why and ``context.api.checkpoint`` holds what the
tool parked with. The call's live nested calls keep running meanwhile
(``released_work``). A port's optional ``cancel(arguments, context)`` cleans
up outside work when a parked call is aborted.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, cast, final
from weakref import WeakKeyDictionary

from .codec import OwnedJson
from .tool_values import intent, refuse

if TYPE_CHECKING:
    from pipy_harness.native.agent.tools import ToolExecutionOutcome

    from .scheduler import TaskContext, TaskRuntime, TaskScheduler, TaskTx
    from .tool_execution import _Registration, _Tool

Tree = dict[str, Any]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class ToolPark:
    """What a tool returns to sleep (Pi ``ToolPark``, kind ``sleep``) until
    ``until`` (milliseconds, as ``api.now()``), for one of ``signals``
    (``SignalToken.key(...)``), or for whichever comes first; or to wait
    (kind ``wait``) for ``on``, the task IDs of nested calls it started
    (``api.start_tool``): for all of them, with ``policy="any"`` for the
    first, with ``"failFast"`` for all after a failed one aborted the others.
    ``checkpoint`` is any JSON value; the next run reads it."""

    until: float | None = None
    signals: Sequence[Mapping[str, str]] = ()
    checkpoint: object = None
    on: Sequence[int] | None = None
    policy: Literal["allSettled", "any", "failFast"] = "allSettled"
    # Code mode's own: a wait that also ends at this time (a timed script's
    # deadline). Pi creates a task that sleeps until then and waits for it too.
    _deadline: int | None = field(default=None, repr=False)


class ToolParked(Exception):
    """Internal: the tool returned a park, with what it had reported and when
    its run started."""

    def __init__(self, park: ToolPark, retained: OwnedJson, started: float) -> None:
        super().__init__("Durable tool parked")
        self.park, self.retained, self.started = park, retained, started


def check_parked(park: ToolPark | None, retained: OwnedJson, started: float) -> None:
    if park is not None:
        raise ToolParked(park, retained, started)


def resumed(frame: Tree) -> Tree:
    """What a run after a park starts from and carries to the next one."""
    return {k: frame[k] for k in ("wake", "saved", "startedAt") if k in frame}


def kept_progress(fresh: OwnedJson, old: Tree | None, frame: Tree) -> OwnedJson:
    """The progress a run starts with: after a wake the details and the
    diagnostics earlier runs reported stay (Pi ``startAttempt``)."""
    from .tool_progress_values import progress

    if old is None or "wake" not in frame:
        return fresh
    value = cast(Tree, fresh.thaw())
    return progress(
        {**value, "details": old["details"], "diagnostics": old["diagnostics"]}
    )


def first_started(frame: Tree, record: Tree, fresh: bool) -> float | None:
    """When a call that ran before first started: what its park carries, or
    after a cut-off the task's own start, which precedes its hooks and a
    gate's wait (as Pi counts every call). ``None`` for a first run."""
    if "startedAt" in frame:
        return cast(float, frame["startedAt"])
    return None if fresh else record.get("startedAt")


def whole_span(
    outcome: ToolExecutionOutcome, started: float | None, now: float
) -> ToolExecutionOutcome:
    """A call that slept or was cut off took from its first run to now,
    downtime included (Pi's ``durationMs``)."""
    if started is None:
        return outcome
    seconds = max(0.0, now - started) / 1000
    return replace(outcome, execution_seconds=seconds)


def _wait(park: ToolPark) -> Tree:
    """The waiting state's own fields, checked as ``_sleep`` checks its own."""
    on = park.on
    if park.until is not None or park.signals:
        raise ValueError("a park waits for tasks or sleeps, not both")
    if isinstance(on, (str, bytes, Mapping)) or not isinstance(on, Sequence):
        raise TypeError("a park's on is a list of task IDs")
    if any(type(id) is not int for id in on):
        raise TypeError("a park's on is a list of task IDs")
    if park.policy not in ("allSettled", "any", "failFast"):
        raise ValueError(f"unknown wait policy {park.policy!r}")
    state: Tree = {"status": "waiting", "on": list(on), "policy": park.policy}
    return state if park._deadline is None else {**state, "until": park._deadline}


def _sleep(park: ToolPark) -> Tree:
    """The parked state's own fields; ``TypeError`` or ``ValueError`` when
    the park is not one the commit could check."""
    if park.on is not None:
        return _wait(park)
    state: Tree = {"status": "sleeping"}
    if park.until is not None:
        if type(park.until) not in (int, float) or not math.isfinite(park.until):
            raise ValueError("Sleep deadline must be a nonnegative finite time")
        state["until"] = park.until
    signals = park.signals
    if isinstance(signals, (str, bytes, Mapping)) or not isinstance(signals, Sequence):
        raise TypeError("a park's signals are a list of signal keys")
    if signals:
        state["signals"] = [dict(key) for key in signals]
    return state


async def park_call(
    runtime: TaskRuntime, previous: Tree, parked: ToolParked
) -> str | None:
    """Commit the sleep or wait in place of a result; why the park is invalid
    instead when it breaks a rule (nothing to wait for, a used key, a bad
    deadline, a task that is not its own, a checkpoint that is not JSON).
    Its nested calls and subagents keep running (``released_work``)."""
    from .scheduler import InvocationEnded
    from .tool_execution import PROGRESS_DOC, _same

    checkpoint: Tree = {
        "phase": "parked",
        "version": 1,
        "intent": previous["intent"],
        "startedAt": previous.get("startedAt", parked.started),
    }

    async def change(tx: TaskTx, current: Tree) -> Tree:
        _same(current, previous)
        if "on" in state:
            await _own_tasks(tx, current, state["on"])
        document = await tx.doc(PROGRESS_DOC)
        # What it streamed belonged to this run; its details stay.
        empty = {"output": "", "droppedBytes": 0, "droppedLines": 0}
        document.update({**cast(Tree, parked.retained.thaw()), **empty})
        return {"checkpoint": checkpoint, **state}

    try:
        state = _sleep(parked.park)
        if parked.park.checkpoint is not None:
            checkpoint["saved"] = OwnedJson(parked.park.checkpoint).thaw()
        await runtime.commit(change)
    except (TypeError, ValueError) as error:
        return str(error)
    except InvocationEnded:
        # Aborted between the tool's return and this commit.
        lose_park(runtime, parked.park)
        raise
    return None


async def _own_tasks(tx: TaskTx, current: Tree, on: list[int]) -> None:
    """A park waits only for nested calls of its own (Pi: any task)."""
    from .tool_graph import nested_child

    for id in on:
        found = await tx._tx.task(id)
        row = None if found is None else cast(Tree, found.to_tree())
        if row is None:
            raise ValueError(f"Task {id} does not exist")
        if not nested_child(row, current["id"]):
            raise ValueError(f"Task {id} is not owned by the call")


# -- the next run -------------------------------------------------------------------


async def resume_parked(
    driver: _Tool, record: Tree, runtime: TaskRuntime, context: TaskContext
) -> None:
    """The ``parked`` phase, reached by the wake: resolve the tool again,
    record the intent with the wake, and run it. A tool that is gone, or whose
    declaration changed, cannot run or clean up; the call ends with an error
    result."""
    from .generation_tasks import is_nested
    from .tool_execution import _same
    from .tool_values import checkpoint

    previous = checkpoint(record["state"]["checkpoint"])
    nested = is_nested(record)
    found: list[Any] = []

    async def read(tx: TaskTx, current: Tree) -> None:
        _same(current, previous)
        found.append(await (tx.nested_tool_call() if nested else tx.model_tool_call()))

    await runtime.commit(read)
    call = found[0].call
    ending = runtime.restart_ending(record)
    hooks = await driver._hooks(runtime, context)
    driver._parent(hooks, record)
    if ending is not None:
        if ending == "salvage":
            # Nothing else collects its outside work. Once: a call cut off
            # again after the limit ends without any code of the tool.
            await cancel_parked(driver, runtime, hooks.agent, record, call)
        await driver.end_cut_off(
            record, runtime, previous, call, hooks, ending == "salvage"
        )
        return
    registration = _current(driver, hooks.agent, call, previous["intent"], nested)
    if registration is None:
        text = f"Tool {call.tool_name} is not available"
        runtime.report(
            RuntimeError(f"{text}: its parked call {call.provider_correlation_id} ends")
        )
        await driver.refuse_intended(
            runtime, previous, record, hooks, call, "tool_unavailable", text
        )
        return
    execute: Tree = {
        "phase": "execute",
        "version": 1,
        # The current revision and replay policy decide what a crash does.
        "intent": intent(
            {**previous["intent"], "definition": registration.descriptor.thaw()}
        ),
        **resumed(previous),
        "wake": record["state"]["wake"],
    }

    def admit(_tx: TaskTx, current: Tree) -> Tree:
        _same(current, previous)
        return {"status": "running", "checkpoint": execute}

    await runtime.commit(admit)
    await driver.run(record, runtime, context, execute, call, registration, hooks=hooks)


def _current(
    driver: _Tool, agent: Any, call: Any, final: Tree, nested: bool
) -> _Registration | None:
    """The tool as registered now, if it still is the one the call names: the
    same implementation with the same declaration, in any revision."""
    from .tool_execution import _Registration
    from .tool_resolution import resolve

    found = resolve(driver, agent, call.tool_name, nested=nested)
    if not isinstance(found, _Registration) or not (nested or found.supported):
        return None
    return found if _same_tool(found, final) else None


def _same_tool(found: _Registration, final: Tree) -> bool:
    current = cast(Tree, found.descriptor.thaw())
    free = ("revision", "replay")
    return {k: v for k, v in current.items() if k not in free} == {
        k: v for k, v in final["definition"].items() if k not in free
    }


# -- cleaning up --------------------------------------------------------------------

# By scheduler and task: the checkpoint of a park that found its call aborted,
# for the abort handler. Phase-loop owned.
_LOST: WeakKeyDictionary[TaskScheduler, dict[int, object]] = WeakKeyDictionary()


def lose_park(runtime: TaskRuntime, park: ToolPark | None) -> None:
    """The call was aborted while its tool returned this park, if it did."""
    if park is not None:
        _LOST.setdefault(runtime._scheduler, {})[runtime.task_id] = park.checkpoint


async def cancel_parked(
    driver: _Tool | None,
    runtime: TaskRuntime,
    agent: Any,
    record: Tree,
    call: Any,
) -> None:
    """Run the tool's ``cancel`` for a call that ends while its outside work
    may go on: it is parked, or it woke and was cut off. Another tool that has
    its name now is never asked: the arguments and the checkpoint are not its
    own. That, and an error of the tool's code, is reported; the call ends
    either way."""
    from .generation_tasks import is_nested
    from .tool_execution import _Registration
    from .tool_resolution import resolve
    from .tool_values import checkpoint

    lost = _LOST.get(runtime._scheduler, {}).pop(runtime.task_id, refuse)
    frame = checkpoint(record["state"]["checkpoint"])
    if frame["phase"] != "parked" and "wake" not in frame and lost is refuse:
        return
    if "intent" not in frame or driver is None:
        return
    try:
        found = resolve(driver, agent, call.tool_name, nested=is_nested(record))
    except Exception:  # noqa: BLE001 - as a tool that is gone
        found = None
    if not isinstance(found, _Registration) or not _same_tool(found, frame["intent"]):
        runtime.report(
            RuntimeError(
                f"Tool {call.tool_name} is not available: its parked call "
                f"{call.provider_correlation_id} was not cancelled"
            )
        )
        return
    if found.cancel is None:
        return
    saved = frame.get("saved") if lost is refuse else lost
    await _cancel(runtime, agent, call, found.cancel, frame["intent"], saved)


async def _cancel(
    runtime: TaskRuntime, agent: Any, call: Any, cancel: Any, final: Tree, saved: object
) -> None:
    from .call_env import NO_ENV, tool_env
    from .generation_transport import owned_call
    from .tool_conversations import tool_api
    from .tool_execution import DurableToolContext

    def refused(_value: object) -> None:
        raise RuntimeError("cancel reports no details")

    stop = threading.Event()
    api: Any = None
    try:
        # A lost park's checkpoint was never committed: it may not be JSON.
        saved = OwnedJson(saved).thaw()
        api = tool_api(
            runtime,
            call.provider_correlation_id,
            refused,
            stop,
            agent,
            {"saved": saved},
        )
        env = await tool_env(runtime)
        context = DurableToolContext(
            Path(final["workspace"]),
            cancel_event=stop,
            call_key=final["key"],
            api=api,
            env=None if env is NO_ENV else cast(Any, env),
        )
        arguments = MappingProxyType(cast(Tree, OwnedJson(final["arguments"]).thaw()))
        await owned_call(lambda: cancel(arguments, context), own_thread=True)
    except Exception as error:  # noqa: BLE001 - tool code; the call ends anyway
        runtime.report(error)
    finally:
        if api is not None:
            await api.join()


__all__ = ["ToolPark"]
