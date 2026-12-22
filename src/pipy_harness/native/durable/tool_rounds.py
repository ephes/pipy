"""Tool-round admission and sequential starts (DE25, Pi 1.5 ``startToolRound``).

Adapted from Pi durable harness/generation.ts at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt.

Every call of a tool-calling answer gets a ``pi.tool`` task owned by the
generation, in call order. A call to a tool its request did not offer is
flagged ``unoffered`` (in its slot and its task input) and settles
``tool_unavailable`` in its own task, through ``afterTool`` (U46). A
sequential round (the host's ``tool_execution`` setting, or an offered
call whose agent tool declares ``execution_mode="sequential"``) starts
only its first call; the generation's ``tools`` phase starts the next one
after the previous one settled. A call never started has no task, so an
abort ends it without running it.

The generation waits on every task of its round so far (Pi waits on the
newest one; the earlier ones are already terminal, so the wait is the
same). Native runs one task at a time in call order whatever the mode.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.identity import AGENT_TOOL_REQUEST_ID_PREFIX
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentToolResultMessage,
)
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.agent.tools import render_diagnostic

from .generation_tasks import TOOL_TASK, model_input

if TYPE_CHECKING:
    from .checkpoint_codec import CanonicalCheckpoint
    from .generation_agent import AgentSource
    from .scheduler import TaskRuntime, TaskTx

Tree = dict[str, Any]


@dataclass(frozen=True, slots=True)
class RoundMode:
    """What makes a round sequential, read before its admission commit:
    the host setting, and the agent tools that declare sequential mode."""

    setting: bool = False
    sequential: frozenset[str] = frozenset()

    def sequential_round(
        self,
        assistant: AgentAssistantMessage,
        snapshot: AgentProviderRequestSnapshot,
    ) -> bool:
        """Pi: one offered sequential call makes the whole round sequential;
        an unoffered call never resolves its tool, so it does not count."""
        return self.setting or any(
            call.tool_name in self.sequential and snapshot.authorizes(call.tool_name)
            for call in assistant.tool_calls
        )


async def round_mode(source: AgentSource | None, runtime: TaskRuntime) -> RoundMode:
    """The phase agent's tools and the host settings (Pi reads both as the
    round starts). Without an agent source a round is parallel."""
    if source is None:
        return RoundMode()
    from .hooks import _resolve

    agent, inputs = await _resolve(source, runtime)
    return RoundMode(
        inputs.settings.tool_execution == "sequential",
        frozenset(
            tool.name
            for tool in agent.tools
            if tool.definition.execution_mode == "sequential"
        ),
    )


async def admit_round(
    tx: TaskTx,
    assistant_id: int,
    assistant: AgentAssistantMessage,
    snapshot: AgentProviderRequestSnapshot,
    frame: CanonicalCheckpoint,
    sequential: bool,
) -> Tree:
    """Create the round's tasks (all, or the first of a sequential round)
    and its slots in the commit that appends the answer."""
    from .generation import ROUND_DOC

    children: list[int] = []
    slots: list[Tree] = []
    for call in assistant.tool_calls:
        slot: Tree = {"callId": call.provider_correlation_id}
        flagged = not snapshot.authorizes(call.tool_name)
        if flagged:
            slot["unoffered"] = True
        if not (sequential and children):
            child = await tx.create_task(
                TOOL_TASK,
                model_input(assistant_id, call.provider_correlation_id, flagged),
            )
            children.append(child)
            slot["taskId"] = child
        slots.append(slot)
    round_state = await tx.doc(ROUND_DOC)
    round_state.update({"assistant": assistant_id, "tools": children, "slots": slots})
    return _waiting(frame, children)


async def start_next(tx: TaskTx, frame: CanonicalCheckpoint) -> Tree | None:
    """Start the next call of a sequential round, or ``None`` when every
    call has started (the round's tasks are then all terminal)."""
    from .generation import ROUND_DOC

    draft = await tx.doc(ROUND_DOC)
    value = draft.snapshot().thaw()
    index = next(
        (
            i
            for i, slot in enumerate(value["slots"])
            if "taskId" not in slot and "entryId" not in slot
        ),
        None,
    )
    if index is None:
        return None
    slot = value["slots"][index]
    child = await tx.create_task(
        TOOL_TASK,
        model_input(value["assistant"], slot["callId"], slot.get("unoffered") is True),
    )
    slot["taskId"] = child
    value["tools"].append(child)
    draft.update(value)
    return _waiting(frame, value["tools"])


def _waiting(frame: CanonicalCheckpoint, children: list[int]) -> Tree:
    waiting = frame.to_tree()
    waiting["phase"] = "tools"
    return {
        "status": "waiting",
        "checkpoint": waiting,
        "on": list(children),
        "policy": "allSettled",
    }


def unstarted_result(call: Any, slot: Tree) -> AgentToolResultMessage:
    """The result of a call an abort ended before it started (Pi abort):
    ``aborted``, or ``tool_unavailable`` for an unoffered one."""
    if slot.get("unoffered") is True:
        text, code = f"Tool {call.tool_name} is not available", "tool_unavailable"
    else:
        text, code = f"Tool {call.tool_name} was aborted", "aborted"
    return harness_error(call, text, code)


def closing_result(call: Any, slot: Tree, ending: Tree) -> AgentToolResultMessage:
    """The result the generation writes, as it closes the round, for a
    started call whose task ended without one."""
    if slot.get("unoffered") is True:
        return unstarted_result(call, slot)
    return ended_result(call, ending)


def ended_result(call: Any, ending: Tree) -> AgentToolResultMessage:
    """The result of a started call whose task ended without one. An abort
    of a call that cannot have run is Pi's ``aborted`` (the tool task's
    ``abort`` handler); one that may have run, or another ending, keeps
    native's text."""
    from .tool_output_values import INTERRUPTED_TEXT

    uncertain = ending.get("reason") == "interrupted"
    if ending["status"] == "aborted" and not uncertain:
        return harness_error(call, f"Tool {call.tool_name} was aborted", "aborted")
    return AgentToolResultMessage(
        AGENT_TOOL_REQUEST_ID_PREFIX + uuid4().hex,
        call.tool_name,
        ProductContent(
            INTERRUPTED_TEXT if uncertain else "Tool call ended without a result"
        ),
        call.provider_correlation_id,
        True,
        details={"code": "interrupted" if uncertain else ending["status"]},
    )


def harness_error(call: Any, text: str, code: str) -> AgentToolResultMessage:
    """A result the generation writes for a call without a task result (Pi
    ``harnessError`` through ``appendToolResult``, DE24e2d): no output and
    the coded ``error`` diagnostic in its ``<harness>`` block. ``details``
    keep the code, by which the round's checks know the entry."""
    return AgentToolResultMessage(
        AGENT_TOOL_REQUEST_ID_PREFIX + uuid4().hex,
        call.tool_name,
        ProductContent(
            "<harness>\n" + render_diagnostic("error", text, code) + "\n</harness>"
        ),
        call.provider_correlation_id,
        True,
        details={"code": code},
    )
