"""Tool-wait admission checks for the durable scheduler (DE07 children)."""

from __future__ import annotations

from typing import Any

from .generation_tasks import TOOL_NAME, TOOL_VERSION, tool_input
from .records import EntryRecord

Tree = dict[str, Any]


def _within(request: Any, seed: Any) -> bool:
    """Every tool the saved request offers is one the task's seed grants,
    with the same model-visible declaration."""
    from pipy_harness.native.agent.system_messages import tool_declaration

    granted = {
        tool.name: (tool_declaration(tool), tool.schema_mode)
        for tool in seed.request.available_tools
        if seed.authorizes(tool.name)
    }
    return all(
        request.authorizes(tool.name)
        and granted.get(tool.name) == (tool_declaration(tool), tool.schema_mode)
        for tool in request.request.available_tools
        if request.authorizes(tool.name)
    )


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
    # The request this round answered, as round_context reads it: a request
    # prepared from the agent (DE21c) offers fewer tools than the task input.
    data = entry.get("data")
    if type(data) is not dict or "request" not in data:
        raise UnsupportedTaskExecution("Tool admission requires its saved request")
    snapshot = decode_canonical(data["request"])
    seed = decode_canonical(parent["input"])
    if (
        type(assistant) is not AgentAssistantMessage
        or type(snapshot) is not AgentProviderRequestSnapshot
        or type(seed) is not AgentProviderRequestSnapshot
    ):
        raise UnsupportedTaskExecution("Tool admission requires its canonical request")
    if not _within(snapshot, seed):
        raise UnsupportedTaskExecution("Tool admission exceeds the task's grant")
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


def tool_wait(
    current: Tree,
    state: Tree | None,
    tasks: list[Tree],
    conversations: list[Tree],
    staged: list[Tree],
    staged_conversations: list[Tree],
    entries: tuple[EntryRecord, ...],
) -> bool:
    """Only DE07's new real children may cross the conservative DE15 fence."""
    if type(state) is not dict or state.get("status") != "waiting":
        return False
    from .checkpoint_codec import decode_checkpoint
    from .codec import OwnedJson
    from .generation_tasks import GENERATION_NAME, frame_version, generation_row
    from .scheduler import UnsupportedTaskExecution, _owned

    if (
        not generation_row(current)
        or _owned(current, tasks, conversations)
        or staged_conversations
        or state.get("policy") != "allSettled"
    ):
        raise UnsupportedTaskExecution("Task ownership joins require DE15")
    previous = decode_checkpoint(
        current["state"]["checkpoint"],
        name=GENERATION_NAME,
        version=frame_version(current["state"]["checkpoint"], current["version"]),
        phase="settle",
        role="provider_outcome",
    ).to_tree()
    candidate = decode_checkpoint(
        state.get("checkpoint"),
        name=GENERATION_NAME,
        version=frame_version(current["state"]["checkpoint"], current["version"]),
        phase="tools",
        role="provider_outcome",
    ).to_tree()
    previous["phase"] = "tools"
    if OwnedJson(previous) != OwnedJson(candidate):
        raise UnsupportedTaskExecution("Tool wait must retain its response receipt")
    new_tool_children(current, staged, state.get("on"), tasks)
    tool_inputs(current, staged, entries)
    return True
