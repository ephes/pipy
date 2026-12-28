"""Named system sections and tool deltas (DE20b, Pi ``harness/prompt.ts``).

Generation keeps the model's system prompt and tool set in the transcript as
``pi.system`` entries. Replaying their system messages in order yields the
sections and tools in effect. Before a request, the desired sections and
tools are compared with that replay and the entry that closes the gap is
planned:

* after a head marker with no later ``pi.system`` entry in context, one
  complete baseline in the desired order that omits every retained earlier
  ``pi.system`` entry, written even when it restates the replayed values;
* otherwise the minimal patch (Pi 1.9): changed values, new sections and
  ``None`` removals, with the new and changed tool declarations added and the
  gone and changed ones removed; or nothing.

A section keeps the place the model has it in, also when its value changes;
a new one, or one that comes back, appends. A tool keeps its place unless its
declaration changed: new and changed ones append. So the shown order may
differ from the desired one until the next baseline: restating everything to
restore the order would send the whole prompt or tool set again for no change
in meaning. The planning is pure.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pipy_harness.native.agent.messages import (
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentTranscriptMessage,
)
from pipy_harness.native.agent.system_messages import current_tools

from .canonical_codec import encode_canonical
from .context import SYSTEM_KIND, ContextView

if TYPE_CHECKING:
    from .env.types import ExecutionEnv
    from .session_core import Session


@dataclass(frozen=True, slots=True)
class PromptInput:
    """Pi ``PromptInput``: what a section renders with in one request
    preparation (DE32b2).

    ``agent`` is the request's resolution, ``env`` the environment the
    Session's builder made for this preparation (``None`` without one, or
    when the builder raised), ``shown`` the sections in effect after
    replaying the active transcript and ``read`` the Session for committed
    reads. Native addition (DE44m): ``seed`` is the request template the
    run was seeded from (the generation's input, the same in every round;
    ``None`` outside a generation), so a section can render what the run
    was seeded with."""

    conversation_id: int
    agent: Any
    env: ExecutionEnv | None
    shown: Mapping[str, str]
    read: Session
    seed: Any = None


SectionRender = Callable[[PromptInput], Awaitable[str | None]]


@dataclass(frozen=True, slots=True)
class PromptSection:
    """One named system prompt section (Pi ``PromptSection``).

    ``render(input)`` returns the section text, or ``None`` to omit the
    section.
    Tagged text is wrapped as ``<key>\\n...\\n</key>``.
    """

    key: str
    render: SectionRender
    tag: bool = True


def replay_sections(messages: Sequence[AgentTranscriptMessage]) -> dict[str, str]:
    """Pi ``replaySections``: sections in effect after the system messages.

    A value is set in place, ``None`` deletes and a re-addition appends.
    """

    shown: dict[str, str] = {}
    for message in messages:
        if type(message) is not AgentSystemMessage:
            continue
        for key, value in message.sections:
            if value is None:
                shown.pop(key, None)
            else:
                shown[key] = value
    return shown


async def render_sections(
    sections: Sequence[PromptSection],
    prompt: PromptInput,
    shown: Mapping[str, str],
    report: Callable[[BaseException, PromptSection], None],
    cancelled: Callable[[], bool],
) -> dict[str, str]:
    """Pi ``renderSections``: render the agent's sections in order.

    A section that raises keeps its shown text, if any, and is reported;
    errors after cancellation propagate.
    """

    desired: dict[str, str] = {}
    for section in sections:
        try:
            text = await section.render(prompt)
        except Exception as error:
            if cancelled():
                raise
            report(error, section)
            kept = shown.get(section.key)
            if kept is not None:
                desired[section.key] = kept
            continue
        if text is None:
            continue
        if type(text) is not str:
            raise TypeError(f"Section {section.key!r} rendered a non-string")
        desired[section.key] = (
            text if not section.tag else f"<{section.key}>\n{text}\n</{section.key}>"
        )
    return desired


@dataclass(frozen=True, slots=True)
class _ToolChanges:
    removed: tuple[str, ...]
    added: tuple[AgentToolDeclaration, ...]


def _plan_tools(
    offered: Sequence[AgentToolDeclaration], desired: Sequence[AgentToolDeclaration]
) -> _ToolChanges:
    """pi-ai ``getToolStateChanges``: a changed declaration is a removal
    followed by an addition; order is not compared."""

    shown = {tool.name: tool for tool in offered}
    wanted = {tool.name: tool for tool in desired}
    return _ToolChanges(
        tuple(tool.name for tool in offered if wanted.get(tool.name) != tool),
        tuple(tool for tool in desired if shown.get(tool.name) != tool),
    )


def _plan_sections(
    shown: Mapping[str, str], desired: Mapping[str, str]
) -> tuple[tuple[str, str | None], ...]:
    patch: list[tuple[str, str | None]] = [
        (key, desired.get(key))
        for key, value in shown.items()
        if desired.get(key) != value
    ]
    patch.extend((key, value) for key, value in desired.items() if key not in shown)
    return tuple(patch)


def _draft(
    sections: tuple[tuple[str, str | None], ...],
    tools: _ToolChanges,
    edits: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    message = AgentSystemMessage(
        sections=sections, tools_added=tools.added, tools_removed=tools.removed
    )
    draft: dict[str, object] = {
        "kind": SYSTEM_KIND,
        "model": [encode_canonical(message)],
    }
    if edits:
        draft["edits"] = edits
    return draft


def plan_system_entry(
    view: ContextView,
    desired: Mapping[str, str],
    tools: Sequence[AgentToolDeclaration],
) -> dict[str, object] | None:
    """Pi ``planSystemEntry``: the ``pi.system`` entry draft to append, or
    ``None`` when nothing needs it.

    After appending it, replaying ``view``'s messages with its message yields
    ``desired`` and ``tools`` in values.
    """

    names = [tool.name for tool in tools]
    if len(set(names)) != len(names):
        raise ValueError("Tool names must be unique")
    head = view.head
    if head is not None and not any(
        entry.to_tree()["kind"] == SYSTEM_KIND and entry.id > head.id
        for entry in view.entries
    ):
        edits: list[dict[str, object]] = [
            {"target": entry.id, "action": "omit"}
            for entry in view.entries
            if entry.to_tree()["kind"] == SYSTEM_KIND
        ]
        return _draft(tuple(desired.items()), _ToolChanges((), tuple(tools)), edits)
    sections = _plan_sections(replay_sections(view.messages), desired)
    changes = _plan_tools(current_tools(view.messages), tools)
    if not sections and not changes.removed and not changes.added:
        return None
    return _draft(sections, changes)
