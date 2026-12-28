"""Tool task hooks (DE22b, Pi 1.5.0 ``tool.ts`` ``beforeTool``/``afterTool``).

``beforeTool`` runs after the arguments are validated and before the intent
is committed: the first ``{"block": reason}`` wins, otherwise
``{"arguments": {...}}`` replaces the arguments, which are validated again.
A handler that raises (or returns anything else) blocks the call with its
error message, unless the invocation is cancelled. ``{"sleep": {"until": ...,
"signals": [...]}}`` (Pi 1.6) stops the chain too and parks the call before it
runs: every wake asks all handlers again (``tool_gates``).

``afterTool`` runs on every result the tool task writes, before the commit
that stores it: an executed call's result (its failures included) and the
error results the Harness writes itself (``tool_unavailable``,
``invalid_arguments``, ``blocked``, ``invalid_park``, ``interrupted``,
``restart_limit``). The first four have no output and one coded ``error`` diagnostic, whose
message the hooks read as ``ToolHookCall.message`` (DE24e2d). Each handler
may return ``None`` (keep), a ``ProductContent`` or an
``AgentToolResultTransform``;
the ordinary loop's ``transform_tool_result`` applies it. A transform the
stored output cannot hold (an interrupted or failed ending keeps an error
result) is reported like a throw and the previous result is kept.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, cast

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
from pipy_harness.native.agent.loop_policy import AgentToolPolicy
from pipy_harness.native.agent.messages import AgentToolCall, AgentToolResultMessage
from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor
from pipy_harness.native.agent.turn import transform_tool_result

from .canonical_codec import decode_canonical, encode_canonical
from .codec import OwnedJson
from .generation_transport import owned_call
from .hooks import HookRunner, ToolHookCall, hook_cancelled

Tree = dict[str, Any]


def model_arguments(call: AgentToolCall) -> object:
    """What the model sent: the parsed JSON value, else the raw text."""
    try:
        return json.loads(call.arguments_json.value)
    except (ValueError, TypeError, RecursionError):
        return call.arguments_json.value


@dataclass(frozen=True, slots=True)
class GateSleep:
    """What a ``beforeTool`` handler parks the call for (Pi ``GateSleep``)."""

    state: OwnedJson


# A block reason is bounded so the blocked result stays storable.
BLOCK_TEXT = 16_384


def _bounded(text: str) -> str:
    return text if len(text) <= BLOCK_TEXT else text[:BLOCK_TEXT] + "…"


def _error_text(error: BaseException) -> str:
    """The block reason of a throw; its type name when formatting fails, so
    a failing ``__str__`` still blocks the call. A ``CancelledError`` the
    formatter raises counts as a formatting failure; a real cancellation of
    the phase task propagates (the phase ends and the tool never runs)."""
    try:
        text = str(error)
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise
        return type(error).__name__
    except Exception:  # noqa: BLE001 - the call is blocked either way
        return type(error).__name__
    return text if type(text) is str else type(error).__name__


def _decision(value: object) -> tuple[str | GateSleep | None, Tree | None]:
    """A ``beforeTool`` result: ``None`` lets the call run, otherwise exactly
    ``{"block": str}``, ``{"sleep": dict}`` or ``{"arguments": dict}``;
    anything else raises, which blocks the call."""
    if value is None:
        return None, None
    if type(value) is dict and len(value) == 1:
        if type(value.get("block")) is str:
            return _bounded(value["block"]), None
        if type(value.get("sleep")) is dict:
            return GateSleep(OwnedJson(value["sleep"])), None
        if type(value.get("arguments")) is dict:
            return None, cast(Tree, copy_json(value["arguments"]))
    raise TypeError(
        "beforeTool returns None, {'block': str}, {'sleep': dict} "
        "or {'arguments': dict}"
    )


# The model reads it and can choose another form of the value.
UNSTORABLE_ARGUMENTS = (
    "Tool arguments cannot be stored: every number must have an exact 64-bit "
    "float value (an integer beyond 2^53 often has none). The tool did not run."
)


async def before_tool(
    hooks: HookRunner, call: AgentToolCall, arguments: Tree
) -> tuple[str | GateSleep | None, Tree]:
    """What stops the call, a block's reason or a sleep (the first wins),
    and the arguments the hooks leave."""

    stop: str | GateSleep | None = None
    current = arguments

    async def decide(handler: Callable[..., Any]) -> None:
        nonlocal stop, current
        if stop is not None:
            return
        try:
            seen = ToolHookCall(
                call.provider_correlation_id,
                call.tool_name,
                copy_json(current),
                parent=hooks.parent,
            )
            stop, replaced = _decision(await hooks.call(handler, seen))
        except asyncio.CancelledError as cancelled:
            error = hook_cancelled(cancelled)
            if hooks.cancelled:
                raise error from cancelled
            stop, replaced = _bounded(_error_text(error)), None
        except Exception as error:  # noqa: BLE001 - a throw blocks (Pi)
            if hooks.cancelled:
                raise
            stop, replaced = _bounded(_error_text(error)), None
        if replaced is not None:
            current = replaced

    await hooks.each("beforeTool", decide)
    return stop, current


async def decide_arguments(
    hooks: HookRunner,
    executor: ToolExecutor,
    call: AgentToolCall,
    prepared: Tree | ToolExecutionOutcome,
) -> Tree | GateSleep | tuple[ToolExecutionOutcome, str, Callable[[], object]]:
    """The arguments the call runs with, the sleep of a gate, or the error
    result to store with its code and the arguments ``afterTool`` sees (Pi
    ``call`` phase)."""

    if type(prepared) is ToolExecutionOutcome:
        return prepared, "invalid_arguments", raw_arguments(call)
    assert type(prepared) is dict
    checked, seen = prepared, raw_arguments(call)
    if hooks.has("beforeTool"):
        stop, replaced = await before_tool(hooks, call, prepared)
        seen = stored_arguments(replaced)
        if type(stop) is GateSleep:
            return stop
        if stop is not None:
            result = executor.error_result(call, f"Tool call blocked: {stop}")
            return ToolExecutionOutcome(result), "blocked", seen
        again = await owned_call(lambda: executor.checked_arguments(call, replaced))
        if type(again) is ToolExecutionOutcome:
            return again, "invalid_arguments", seen
        assert type(again) is dict
        checked = again
    try:
        OwnedJson(checked)  # the intent stores them
    except (TypeError, ValueError, RecursionError):
        # Never rounded: the call would reach another object.
        result = executor.error_result(call, UNSTORABLE_ARGUMENTS)
        unstorable = ToolExecutionOutcome(result, malformed_arguments=True)
        return unstorable, "invalid_arguments", seen
    return checked


def _detached(value: Any) -> Any:
    return decode_canonical(encode_canonical(value))


class _Returned:
    """An ``AgentToolPolicy`` whose transform is a hook's returned value."""

    def __init__(self, value: object) -> None:
        self._value = value

    def transform_result(
        self,
        call: AgentToolCall,
        result: AgentToolResultMessage,
        arguments: dict[str, Any],
        parent_call_id: str | None,
    ) -> Any:
        return self._value


async def after_tool(
    hooks: HookRunner | None,
    call: AgentToolCall,
    arguments: Callable[[], object],
    outcome: ToolExecutionOutcome,
    code: str | None,
    build: Callable[[ToolExecutionOutcome, bool], Tree],
    *,
    message: str | None = None,
    started: bool | None = None,
) -> tuple[ToolExecutionOutcome, Tree]:
    """The outcome and its stored output after the ``afterTool`` hooks.

    ``arguments`` makes a fresh copy of what the hooks see for each
    handler. ``build`` makes the stored output of an outcome and raises when it
    cannot hold it; its flag says whether the result stayed an error through
    every hook accepted so far (a Harness diagnostic still applies: one hook
    that made a success drops it for good, DE24e2d). ``hooks`` is ``None``
    where the hooks must not run (past the restart limit). ``message`` is
    the Harness diagnostic's message of a result without output
    (``ToolHookCall.message``); a hook after one that made the result a
    success gets ``None``, as the diagnostic is gone, while ``code`` keeps
    naming who wrote the result.
    """

    erred = outcome.result.is_error
    current: tuple[ToolExecutionOutcome, Tree] = (outcome, build(outcome, erred))
    if hooks is None or not hooks.has("afterTool"):
        return current

    async def apply(handler: Callable[..., Any]) -> None:
        nonlocal current, erred
        # Detached copies: a handler changes the result only by returning.
        seen = ToolHookCall(
            call.provider_correlation_id,
            call.tool_name,
            arguments(),
            code,
            hooks.parent,
            # The diagnostic's message only while the diagnostic applies.
            message if erred else None,
            started,
        )
        value = await hooks.call(handler, seen, _view(current[0].result))
        if value is None:
            return
        policy = cast(AgentToolPolicy, _Returned(value))
        result = transform_tool_result(policy, call, current[0].result, {}, None)
        # An owned snapshot: the hook cannot change an accepted value later.
        result = replace(result, structured_content=_owned(result.structured_content))
        candidate = replace(current[0], result=result)
        still = erred and result.is_error
        # Built before it is kept: an output the ending cannot hold raises.
        output = build(_stored(candidate, code), still)
        # Later hooks see what an earlier one returned, as in Pi.
        current, erred = (candidate, output), still

    await hooks.each("afterTool", apply)
    return _stored(current[0], code), current[1]


def _owned(value: object) -> object:
    """A plain JSON copy of structured content, independent of the durable
    storage domain (an integer beyond 2**53 is kept)."""
    return value if value is NO_STRUCTURED_CONTENT else copy_json(value)


def _view(result: AgentToolResultMessage) -> AgentToolResultMessage:
    """A detached copy of the result for one handler. Structured content is
    copied as plain JSON, since a Harness result's may hold a value the
    stored output never keeps."""
    value = result.structured_content
    if value is NO_STRUCTURED_CONTENT:
        return cast(AgentToolResultMessage, _detached(result))
    base = cast(
        AgentToolResultMessage,
        _detached(replace(result, structured_content=NO_STRUCTURED_CONTENT)),
    )
    return replace(base, structured_content=copy_json(value))


def _stored(outcome: ToolExecutionOutcome, code: str | None) -> ToolExecutionOutcome:
    """A result the Harness wrote itself keeps no structured output after the
    hooks: the tool never produced one (Pi ``afterHarnessResult``, bridge
    U45). The stored output is built without it, so an unstorable value
    cannot undo the hook's other changes."""
    if code is None or outcome.result.structured_content is NO_STRUCTURED_CONTENT:
        return outcome
    result = replace(outcome.result, structured_content=NO_STRUCTURED_CONTENT)
    return replace(outcome, result=result)


def copy_json(value: object) -> object:
    """An iterative copy of plain JSON containers (no recursion limit, no
    durable-domain checks such as the 2**53 integer bound).

    A container shared by two fields is copied into each; a container that
    contains itself (a cycle on the current path) and an object key that is
    not a string are refused with ``ValueError``.
    """
    if type(value) not in (dict, list):
        return value
    root: Any = {} if type(value) is dict else []
    # Depth-first with exit markers, so ``path`` holds exactly the
    # containers from the root to the one being copied.
    pending: list[tuple[Any, Any] | int] = [(value, root)]
    path: set[int] = set()
    while pending:
        step = pending.pop()
        if type(step) is int:
            path.discard(step)
            continue
        source, target = cast(tuple[Any, Any], step)
        path.add(id(source))
        pending.append(id(source))
        items = source.items() if type(source) is dict else enumerate(source)
        for key, item in items:
            if type(source) is dict and type(key) is not str:
                raise ValueError("Argument object keys must be strings")
            if type(item) in (dict, list):
                if id(item) in path:
                    raise ValueError("Arguments must not contain themselves")
                child: Any = {} if type(item) is dict else []
                pending.append((item, child))
            else:
                child = item
            if type(target) is dict:
                target[key] = child
            else:
                target.append(child)
    return root


def stored_arguments(value: object) -> Callable[[], object]:
    """Fresh copies of validated or hook-given arguments for each handler."""
    return lambda: copy_json(value)


def raw_arguments(call: AgentToolCall) -> Callable[[], object]:
    """Fresh copies of what the model sent, parsed again for each handler:
    raw arguments may hold values the durable JSON domain refuses (an
    integer beyond 2**53) or nest deeper than a recursive copy goes."""
    return lambda: model_arguments(call)
