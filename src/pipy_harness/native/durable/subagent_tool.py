"""The native foreground ``subagent`` tool, an opt-in extension (DE31e).

Pi durable v1.5.0 (f9a26365) ``test/examples/21-subagent-foreground.ts``:
Pi has no built-in subagent tool; example 21 is the reference product code
this module ports onto the DE31d tool API (``DurableToolContext.api``).

The call's task owns a child conversation, created once in a commit of the
call (a rerun finds it by owner). The child starts as a copy of the
parent's agent (DE30b) and the same commit removes this extension from it,
so the child is not offered this tool. The call names the child in its
running details (``{"conversationId": child}``), submits the task as a
keyed input (``requestId`` ``subagent:<taskId>``), waits for it on its
owned drain (DE31c) and returns the child's answer as its result with the
same details. A child input that does not settle ``done`` fails the call
(``Subagent failed: <status>``), which aborts the child's remaining work
(P21). The tool is replay-safe: a rerun after a restart gets the same child
and the same submission back, so neither the child nor its paid request
repeats. The child's generations record their spend on the child's own
``pi.usage`` (P19).

Nothing installs the extension by default: a host that wants subagents
installs :func:`subagent_extension` in the registry of its agent source.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

from .agent import AgentChange, ListEdit
from .registry import Extension

if TYPE_CHECKING:
    from .generation_agent import DurableTool
    from .tool_conversations import DurableToolApi
    from .tool_execution import ToolRegistration

SUBAGENT_EXTENSION = "subagent"
SUBAGENT_TOOL = ToolDefinition(
    "subagent",
    "Delegate a self-contained task to a subagent and get its answer back.",
    {
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "What the subagent should do"}
        },
        "required": ["task"],
        "additionalProperties": False,
    },
)
# The tool's implementation identity in a recovery catalog (DE24e1).
IMPLEMENTATION = "pipy.durable.subagent"
REVISION = "1"


def _task(arguments: Mapping[str, Any]) -> str:
    if set(arguments) != {"task"} or type(arguments["task"]) is not str:
        raise ValueError("subagent takes one text argument, task")
    return arguments["task"]


def _child(api: DurableToolApi) -> int:
    """The conversation the call owns: found by owner on a rerun, else
    created with this extension removed from its agent copy."""

    async def change(tx: Any) -> int:
        found = await tx.scan_conversations()
        if found:
            return int(found[0].id)
        created = await tx.create_conversation()
        await tx.configure(
            created.id,
            AgentChange(extensions=ListEdit(remove=[SUBAGENT_EXTENSION])),
        )
        return int(created.id)

    return int(api.commit(change))


def _answer_text(api: DurableToolApi, entry_id: int) -> str:
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    from .canonical_codec import decode_canonical

    async def read(tx: Any) -> Any:
        return await tx.entry(entry_id)

    entry = api.commit(read)
    if entry is None:
        raise RuntimeError("Subagent answer is missing")
    message = decode_canonical(entry.to_tree()["model"][0])
    if type(message) is not AgentAssistantMessage:
        raise RuntimeError("Subagent answer is not an assistant message")
    # The assistant's text blocks joined (Pi joins its text content).
    return message.content.value


class SubagentTool:
    """Example 21's ``subagent`` tool as a native tool port."""

    definition = SUBAGENT_TOOL

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        api: DurableToolApi | None = getattr(context, "api", None)
        if api is None:
            raise RuntimeError("The subagent tool runs only as a durable tool")
        task = _task(request.arguments)
        child = _child(api)
        # A UI watching the parent sees this and can attach to the child.
        api.details({"conversationId": child})
        handle = api.conversation(child)
        if handle is None:
            raise RuntimeError("Subagent conversation is missing")
        submission = handle.submit(
            {"type": "input", "content": task, "requestId": f"subagent:{api.task_id}"}
        )
        settled = submission.wait()
        if settled["status"] != "done" or settled["type"] != "input":
            raise RuntimeError(f"Subagent failed: {settled['status']}")
        return ToolExecutionResult(
            request.tool_request_id,
            _answer_text(api, settled["answer"]),
            provider_correlation_id=request.provider_correlation_id,
            details={"conversationId": child},
        )


def subagent_registration() -> ToolRegistration:
    """The tool's replay-safe registration."""
    from .tool_execution import ToolRegistration

    return ToolRegistration(SubagentTool(), IMPLEMENTATION, REVISION, "safe")


def subagent_tool() -> DurableTool:
    """The registry tool that runs its own registration."""
    from .tool_resolution import executable_tool

    return executable_tool(subagent_registration())


def subagent_extension() -> Extension[DurableTool]:
    """The ``subagent`` extension: install it in an agent source's registry
    to offer the tool (the request's seed must authorize it too)."""
    return Extension(SUBAGENT_EXTENSION, tools=(subagent_tool(),))


__all__ = [
    "SUBAGENT_EXTENSION",
    "SUBAGENT_TOOL",
    "SubagentTool",
    "subagent_extension",
    "subagent_registration",
    "subagent_tool",
]
