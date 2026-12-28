"""Nested calls to tools that may still arrive (Pi 1.12, pending namespaces).

Adapted from Pi durable 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55)
``src/harness/namespaces.ts`` and ``tool.ts`` (``resolveTool``, ``missingTool``)
and codemode ``src/names.ts``, MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

An extension names the namespaces whose tools may still arrive
(``Extension.pending_namespaces``), such as those of a server that is still
connecting. A script calls such a tool by name; the nested call's input keeps
the namespace, and its ``call`` phase resolves the name among the namespace's
tools. While the namespace is pending and the tool is missing, the call sleeps
in that phase, a minute at most, and every registry change wakes it.

Pi keeps the resolved name in the checkpoints (``tool``). Here the call's
intent holds it, under the same name, only for a call that names a namespace.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any, cast

from .codec import OwnedJson

if TYPE_CHECKING:
    from .agent import Agent
    from .generation_agent import DurableTool
    from .registry import Extension
    from .scheduler import TaskRuntime

Tree = dict[str, Any]

# How long a nested call waits for a pending namespace's tool.
PENDING_TOOL_WAIT_MS = 60_000
# The memo of when it stops waiting.
PENDING_UNTIL = "pi.tool.pendingUntil"
# Tools a missing tool's message lists of its namespace.
_LISTED = 10


def pending_namespaces(extensions: Iterable[Extension[Any]]) -> tuple[str, ...]:
    """The namespaces ``extensions`` name as pending, by name."""
    return tuple(sorted({n for each in extensions for n in each.pending_namespaces}))


def _comparable(name: str) -> str:
    return "".join(char for char in name.lower() if char.isascii() and char.isalnum())


def _under(agent: Agent[Any], namespace: str) -> list[DurableTool]:
    """The callable tools named ``<namespace>__<tool>``."""
    return [t for t in agent.callable if t.name.startswith(f"{namespace}__")]


def late_name(agent: Agent[Any], namespace: str, name: str) -> str | None:
    """The namespace's tool ``name`` names: the one of that exact name, else
    the only one equal but for case and punctuation (Pi ``findToolNamed``)."""
    names = [tool.name for tool in _under(agent, namespace)]
    if name in names:
        return name
    wanted = _comparable(name)
    close = [each for each in names if _comparable(each) == wanted]
    return close[0] if len(close) == 1 else None


def input_namespace(value: Tree) -> str | None:
    """The namespace a nested call's input names, if any."""
    return cast("str | None", value.get("namespace"))


def named_tool(value: Tree, name: str) -> Tree:
    """What an intent holds of the tool ``name`` a call with ``value`` runs."""
    return {} if input_namespace(value) is None else {"tool": name}


def called_name(row: Tree) -> str:
    """The name a nested call runs under: its tool's, once its intent holds
    it, else the one it was made with."""
    value, state = row["input"], row["state"]
    intent = state.get("checkpoint", {}).get("intent")
    if type(intent) is dict and "tool" in intent:
        return cast(str, intent["tool"])
    return cast(str, value["call"]["name"])


def result_name(value: Tree, name: str) -> str:
    """The name a stored result of the nested call ``value`` may carry: the
    call's own, or ``name`` when it is a tool of the call's namespace."""
    namespace = input_namespace(value)
    if namespace is not None and name.startswith(f"{namespace}__"):
        return name
    return cast(str, value["call"]["name"])


async def missing_tool(
    runtime: TaskRuntime, agent: Agent[Any], namespace: str, name: str
) -> int | str:
    """Until when the call waits for its tool, or why it cannot be called
    (Pi ``missingTool``)."""
    unavailable = f"Tool {name} is not available"
    if namespace in pending_namespaces(agent.extensions):
        until = await runtime.memo(
            PENDING_UNTIL, int(runtime.now()) + PENDING_TOOL_WAIT_MS
        )
        if type(until) is int and runtime.now() < until:
            return until
        return f"{unavailable}: {namespace} is still connecting after a minute"
    names = [tool.name for tool in _under(agent, namespace)]
    if not names:
        return f"{unavailable}: {namespace} has no tools"
    return f"{unavailable}: {namespace} has no such tool. Its tools: {_list(names)}"


def _list(names: Sequence[str]) -> str:
    return ", ".join(names[:_LISTED]) + (", ..." if len(names) > _LISTED else "")


def wait_state(until: int) -> OwnedJson:
    return OwnedJson({"until": until})


__all__ = [
    "PENDING_TOOL_WAIT_MS",
    "PENDING_UNTIL",
    "called_name",
    "input_namespace",
    "late_name",
    "missing_tool",
    "pending_namespaces",
    "named_tool",
    "result_name",
    "wait_state",
]
