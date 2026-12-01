"""Tool-wait admission checks for the durable scheduler (DE07 children)."""

from __future__ import annotations

from typing import Any

from .generation_tasks import TOOL_NAME, TOOL_VERSION, tool_input
from .records import EntryRecord

Tree = dict[str, Any]


def tool_inputs(
    parent: Tree, children: list[Tree], entries: tuple[EntryRecord, ...]
) -> None:
    """The admitted tool children carry exactly the offered, authorized calls."""
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

    from .canonical_codec import decode_canonical
    from .scheduler import UnsupportedTaskExecution

    assistants = [
        entry.to_tree()
        for entry in entries
        if entry.to_tree()["kind"] == "pi.assistant"
    ]
    if len(assistants) != 1:
        raise UnsupportedTaskExecution(
            "Tool admission requires its new assistant entry"
        )
    entry = assistants[0]
    model = entry.get("model", [])
    if type(model) is not list or len(model) != 1:
        raise UnsupportedTaskExecution(
            "Tool admission requires its canonical assistant"
        )
    assistant = decode_canonical(model[0])
    snapshot = decode_canonical(parent["input"])
    if (
        type(assistant) is not AgentAssistantMessage
        or type(snapshot) is not AgentProviderRequestSnapshot
    ):
        raise UnsupportedTaskExecution("Tool admission requires its canonical request")
    expected = [
        {
            "kind": "model",
            "assistant": entry["id"],
            "callId": call.provider_correlation_id,
        }
        for call in assistant.tool_calls
        if snapshot.authorizes(call.tool_name)
    ]
    if [child["input"] for child in children] != expected:
        raise UnsupportedTaskExecution("Tool admission must include every offered call")


def new_tool_children(
    parent: Tree, staged: list[Tree], on: object, tasks: list[Tree]
) -> None:
    """Each staged child is a new owned pending tool task the wait names."""
    from .scheduler import UnsupportedTaskExecution

    existing = {task["id"] for task in tasks}
    for child in staged:
        if (
            child["id"] in existing
            or (child["kind"], child["version"]) != (TOOL_NAME, TOOL_VERSION)
            or child.get("owner") != parent["id"]
            or child["conversationId"] != parent["conversationId"]
            or child["background"]
            or child["abortRequested"]
            or child["state"] != {"status": "pending", "checkpoint": {"phase": "call"}}
        ):
            raise UnsupportedTaskExecution("Tool wait requires new owned tool tasks")
        tool_input(child["input"])
    if type(on) is not list or on != [child["id"] for child in staged]:
        raise UnsupportedTaskExecution("Tool wait must name every admitted child")
