"""Tool-wait admission checks for the durable scheduler (DE07 children)."""

from __future__ import annotations

from typing import Any

from .generation_tasks import TOOL_NAME, TOOL_VERSION, model_input, tool_input
from .records import EntryRecord, safe_integer

Tree = dict[str, Any]


def _within(request: Any, seed: Any) -> bool:
    """Every tool the saved request offers is one the task's seed grants,
    with the same model-visible declaration but for its description: the
    ordinary loadout presents a round's descriptions (DE44zj), an oversized
    one as a foreign copy of the same schema."""
    from pipy_harness.native.agent.system_messages import tool_declaration
    from pipy_harness.native.tools.base import ToolDefinition

    def callable_part(tool: Any) -> tuple[str, str]:
        declared = tool_declaration(tool)
        return declared.name, declared.parameters_json

    granted = {
        tool.name: (callable_part(tool), tool.schema_mode)
        for tool in seed.request.available_tools
        if seed.authorizes(tool.name)
    }

    def grants(tool: Any) -> bool:
        found = granted.get(tool.name)
        if found is None or found[0] != callable_part(tool):
            return False
        return tool.schema_mode == found[1] or (
            tool.schema_mode == "foreign"
            and len(tool.description) > ToolDefinition.DESCRIPTION_MAX_LENGTH
        )

    return all(
        request.authorizes(tool.name) and grants(tool)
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
    # DE25: every call in call order, flagged when its request did not offer
    # the tool; a sequential round admits only its first call.
    expected = [
        model_input(
            safe_integer(entry["id"]),
            call.provider_correlation_id,
            not snapshot.authorizes(call.tool_name),
        )
        for call in assistant.tool_calls
    ]
    if [child["input"] for child in children] not in (expected, expected[:1]):
        raise UnsupportedTaskExecution("Tool admission must include every call")


def new_tool_children(
    parent: Tree,
    staged: list[Tree],
    on: object,
    tasks: list[Tree],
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
    if type(on) is not list or on != [c["id"] for c in staged]:
        raise UnsupportedTaskExecution("Tool wait must name every admitted child")


def next_tool_child(
    current: Tree, state: Tree, tasks: list[Tree], staged: list[Tree]
) -> None:
    """A sequential round's next call (DE25): one new task for a call of
    the same answer that has none, the wait naming the round's tasks so far
    (all terminal) and then the new one. The round document is checked
    against the answer when the generation reads it."""
    from .scheduler import UnsupportedTaskExecution

    if len(staged) != 1 or current["state"]["status"] != "running":
        raise UnsupportedTaskExecution("A sequential round starts one call at a time")
    child = tool_input(staged[0]["input"])
    # The generation keeps its earlier rounds' tasks; this round's are the
    # ones that answer the same assistant entry.
    earlier = sorted(
        (
            t
            for t in tasks
            if t.get("owner") == current["id"]
            and t["kind"] == TOOL_NAME
            and type(t["input"]) is dict
            and t["input"].get("kind") == "model"
            and t["input"].get("assistant") == child["assistant"]
        ),
        key=lambda t: t["id"],
    )
    if (
        not earlier
        or any(t["state"]["status"] != "terminal" for t in earlier)
        or any(t["input"].get("callId") == child["callId"] for t in earlier)
    ):
        raise UnsupportedTaskExecution("A sequential round starts one call at a time")
    on = state.get("on")
    ids = {t["id"] for t in earlier}
    if (
        type(on) is not list
        or not on
        or len(set(on)) != len(on)
        or not set(on[:-1]) <= ids
    ):
        raise UnsupportedTaskExecution("Tool wait must name every admitted child")
    new_tool_children(current, staged, on[-1:], tasks)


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
    saved = current["state"]["checkpoint"]
    phase = saved.get("phase") if type(saved) is dict else None
    previous = decode_checkpoint(
        saved,
        name=GENERATION_NAME,
        version=frame_version(saved, current["version"]),
        phase="tools" if phase == "tools" else "settle",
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
    if phase == "tools":
        next_tool_child(current, state, tasks, staged)
        return True
    new_tool_children(current, staged, state.get("on"), tasks)
    tool_inputs(current, staged, entries)
    return True
