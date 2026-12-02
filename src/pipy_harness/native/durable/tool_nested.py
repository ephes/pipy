"""Nested keyed tool calls of a running durable tool (DE24b).

Adapted from Pi durable 1.5.0 ``harness/tool.ts`` (pin ``f9a26365``:
``executeTool``, ``startNestedCall``, ``NestedCallDoc``, ``settle``). A
running tool calls another tool through ``ToolContext.nested_tools``. Each
call is its own ``pi.tool`` task (input ``kind: "nested"``) owned by the
calling task and admitted under its key in the caller's
``pi.tool.nested-call`` document family, in one commit. The caller's phase
host runs it while the caller holds the sequential slot; its settlement
writes the result into that document, never into the transcript. A key
already made returns that call (its stored result, or the running task
once it ends) when it names the same tool and arguments, and is refused
before any effect otherwise.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast

from pipy_harness.native.agent.content import ToolPartialResult
from pipy_harness.native.tools.base import (
    NestedToolResult,
    ToolInfo,
    tool_info,
)

from .codec import OwnedJson
from .documents import DocFamily, define_doc_family
from .generation_tasks import TOOL_TASK, nested_key
from .tool_hooks import copy_json
from .tool_output_values import project_tool_output
from .tool_values import read_native_tool_output

Tree = dict[str, Any]

NESTED_CALL_DOC: DocFamily[None, Tree] = define_doc_family(
    "pi.tool.nested-call",
    1,
    "task",
    lambda _: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)


class NestedCallRefused(ValueError):
    """A key reused for another call, or an unusable key or arguments."""


def explicit_key(key: object) -> str:
    """Pi ``checkKey``: explicit keys are path segments of the call ID that
    cannot collide with the default keys (positive integers)."""
    if not nested_key(key) or key == "__proto__":
        raise NestedCallRefused(f"Invalid nested call key: {key!r}")
    text = cast(str, key)
    if text.isascii() and text.isdigit() and text[0] != "0":
        raise NestedCallRefused(
            f"Invalid nested call key: {key!r} (positive integers are default keys)"
        )
    return text


def nested_result(task_id: int, saved: Tree) -> Tree:
    """What the caller's document stores for a settled nested call: its task
    and its stored native output (the receipt's full fact)."""
    return {"taskId": task_id, "output": saved["nativeToolOutput"]}


def returned(
    stored: Tree, call_id: str, arguments: Tree, duration_ms: float | None
) -> NestedToolResult:
    """A stored nested result as the calling tool receives it. A nested call's
    control (``terminate``) never reaches the caller (Pi ``nestedResult``)."""
    tree, outcome = read_native_tool_output(stored["output"])
    message = project_tool_output(tree, outcome)
    return NestedToolResult(
        message.content.value,
        is_error=message.is_error,
        details=message.details,
        structured_content=message.structured_content,
        blocks=message.blocks,
        tool_call_id=call_id,
        arguments=arguments,
        duration_ms=duration_ms,
    )


def fallback_result(call_id: str, name: str, outcome: Tree) -> NestedToolResult:
    """A nested call that ended without a stored result (Pi ``fallbackResult``)."""
    status = outcome.get("status")
    if status == "faulted":
        error = outcome.get("error", {})
        text = f"Tool {name} failed: {error.get('message', '')}"
    elif status == "orphaned":
        text = f"Tool {name} could not resume: {outcome.get('reason', '')}"
    else:
        text = f"Tool {name} ended without a result"
    return NestedToolResult(text, is_error=True, tool_call_id=call_id)


def held_result(call_id: str, name: str) -> NestedToolResult:
    """A nested call that is held (blocked ``incompatible``) and cannot run."""
    return NestedToolResult(
        f"Tool {name} is held and cannot run until its hold is resolved",
        is_error=True,
        tool_call_id=call_id,
    )


async def _settled_or_held(scheduler: Any, task_id: int, owner: Any) -> Tree:
    """Wait until the nested task is terminal or held (DE24b)."""
    from .tool_values import blocked_record

    def ready() -> Tree | None:
        scheduler._check(owner)
        with scheduler._guard:
            record = scheduler._index.get(task_id)
        if record is None:
            raise ValueError(f"Task {task_id} does not exist")
        row = cast(Tree, record.to_tree())
        if row.get("owner") != owner.task_id:
            raise ValueError(f"Task {task_id} is not owned by task {owner.task_id}")
        if row["state"]["status"] == "terminal" or blocked_record(row):
            return row
        return None

    result: Tree = await scheduler._session._wait_for_commit(ready)
    return result


@dataclass(eq=False)
class DurableNestedCalls:
    """``NestedToolCalls`` of one durable tool invocation (Pi ``executeTool``).

    Called from the tool's worker thread; every commit and wait runs on the
    phase loop through the calling task's runtime, so it is gated like the
    caller's own commits. Default keys count this invocation's calls, so a
    rerun that calls in the same order reattaches to the calls it made.
    """

    runtime: Any
    loop: asyncio.AbstractEventLoop
    call_id: str
    callable: tuple[ToolInfo, ...]
    _sequence: int = 0
    _ended: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def tools(self) -> tuple[ToolInfo, ...]:
        return self.callable

    def end(self) -> None:
        with self._lock:
            self._ended = True

    def execute(
        self,
        tool_name: str,
        arguments: object,
        /,
        *,
        signal: threading.Event | None = None,
        on_update: Callable[[ToolPartialResult], None] | None = None,
        key: str | None = None,
    ) -> NestedToolResult:
        with self._lock:
            if self._ended:
                raise RuntimeError(f"Tool call {self.call_id} has settled")
            if key is None:
                self._sequence += 1
                chosen = str(self._sequence)
            else:
                chosen = explicit_key(key)
        if type(tool_name) is not str or not tool_name:
            raise NestedCallRefused("A nested call names a tool")
        try:
            owned = copy_json(arguments)
            if type(owned) is not dict:
                raise NestedCallRefused("Nested call arguments must be an object")
            # Strict durable JSON: refused before anything is admitted.
            OwnedJson(owned)
        except (ValueError, TypeError, RecursionError, OverflowError) as error:
            raise NestedCallRefused(str(error)) from None
        future = asyncio.run_coroutine_threadsafe(
            self._call(tool_name, cast(Tree, owned), chosen), self.loop
        )
        return future.result()

    async def _call(self, name: str, arguments: Tree, key: str) -> NestedToolResult:
        runtime = self.runtime
        scheduler, invocation = runtime._scheduler, runtime._invocation
        call_id = f"{self.call_id}/{key}"
        found: list[tuple[int, Tree | None]] = []

        async def admit(tx: Any, _current: Tree) -> None:
            raw = tx._tx
            document = await tx.doc(NESTED_CALL_DOC, key=key, seed=None)
            state = document.snapshot().thaw()
            existing = state.get("taskId")
            if existing is not None:
                record = await raw.task(existing)
                value = None if record is None else record.to_tree()
                if (
                    value is None
                    or value.get("owner") != runtime.task_id
                    or value["input"].get("kind") != "nested"
                    or value["input"]["call"]["name"] != name
                    or OwnedJson(value["input"]["call"]["arguments"])
                    != OwnedJson(arguments)
                ):
                    raise NestedCallRefused(
                        f"Nested call {call_id} was already made with another "
                        "tool or other arguments"
                    )
                found.append((existing, state.get("result")))
                return None
            task_input = {
                "kind": "nested",
                "parent": runtime.task_id,
                "parentCallId": self.call_id,
                "key": key,
                "call": {"id": call_id, "name": name, "arguments": arguments},
            }
            created = tx.create_task(TOOL_TASK, task_input)
            if inspect.isawaitable(created):
                created = await created
            document.update({"taskId": created})
            found.append((created, None))
            return None

        await runtime.commit(admit)
        task_id, stored = found[0]
        if stored is None:
            scheduler._start_owned_drain(invocation, task_id, nested=True)
            row = await _settled_or_held(scheduler, task_id, invocation)
            if row["state"]["status"] != "terminal":
                # A held call cannot run until its hold is resolved; its
                # caller gets an error instead of keeping the slot.
                return held_result(call_id, name)
            outcome = row["state"]["outcome"]
            read: list[Tree | None] = []

            async def result(tx: Any, _current: Tree) -> None:
                document = await tx.doc(NESTED_CALL_DOC, key=key, seed=None)
                read.append(document.snapshot().thaw().get("result"))

            await runtime.commit(result)
            stored = read[0]
            if stored is None:
                return fallback_result(call_id, name, outcome)
        return returned(stored, call_id, cast(Tree, copy_json(arguments)), None)


def bound(
    runtime: Any, call_id: str, callable: tuple[ToolInfo, ...]
) -> DurableNestedCalls:
    return DurableNestedCalls(runtime, runtime._scheduler._loop, call_id, callable)


def infos(definitions: Any) -> tuple[ToolInfo, ...]:
    return tuple(tool_info(definition) for definition in definitions)
