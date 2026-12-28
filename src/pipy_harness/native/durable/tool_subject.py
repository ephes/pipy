"""What a nested call acted on (Pi durable 1.11 ``ToolRegistration.subject``).

Adapted from Pi durable 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55)
``src/harness/tool.ts`` (``intendedOf``, ``listedSubject``), MIT Copyright
(c) 2025 Mario Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A caller that lists its nested calls (code mode's ``details.calls``) keeps
their arguments only cut for display. A tool says with
``subject(arguments, outcome)`` what such a list keeps whole: a small object
from the call's recorded final arguments, such as the path a file tool wrote,
and for a call that completed without error its :class:`ToolOutcome`. It is
tool code: called off the Session line, when a nested call that reached its
intent settles. A subject that is too long, no JSON object, or a throw is
dropped whole and reported.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from .codec import OwnedJson

if TYPE_CHECKING:
    from .agent import Agent
    from .scheduler import TaskRuntime

Tree = dict[str, Any]
# The longest compact JSON of a subject, in characters: every listed call of a
# script keeps its own, and their number has no bound.
MAX_SUBJECT_CHARS = 1024


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """What a nested call that completed without error came to."""

    structured_output: object
    details: object


Subject = Callable[[Tree, "ToolOutcome | None"], object]


class SubjectDropped(RuntimeError):
    """A tool's ``subject()`` failed or gave nothing a call list can keep."""


def file_path(arguments: Tree, _outcome: ToolOutcome | None) -> Tree:
    """The subject of a file tool that changes ``path``."""
    return {"path": arguments["path"]}


def listed_subject(
    name: str, subject: Subject, arguments: Tree, outcome: ToolOutcome | None
) -> Tree:
    """``subject``'s value as strict JSON (Pi ``listedSubject``)."""
    try:
        value = OwnedJson(subject(arguments, outcome)).thaw()
        if type(value) is not dict:
            raise TypeError("a subject is a JSON object")
    except Exception as error:  # noqa: BLE001 - tool code
        raise SubjectDropped(f"Tool {name}'s subject() failed: {error}") from error
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(text) > MAX_SUBJECT_CHARS:
        raise SubjectDropped(
            f"Tool {name}'s subject has {len(text)} characters of JSON, "
            f"more than {MAX_SUBJECT_CHARS}: not kept"
        )
    return value


def call_subject(
    runtime: TaskRuntime,
    registration: Any,
    agent: Agent[Any] | None,
    arguments: Tree,
    outcome: ToolOutcome | None,
) -> Tree | None:
    """The subject of one settling nested call, or ``None``; a dropped one is
    reported as its extension's."""
    from .agent import tool_extension
    from .reports import ReportFrom

    subject = getattr(registration, "subject", None)
    if subject is None:
        return None
    name = registration.port.definition.name
    try:
        return listed_subject(name, cast(Subject, subject), arguments, outcome)
    except SubjectDropped as error:
        extension = None if agent is None else tool_extension(agent, name)
        runtime.report(error, ReportFrom("extension", extension=extension))
        return None


__all__ = ["MAX_SUBJECT_CHARS", "SubjectDropped", "ToolOutcome", "file_path"]
