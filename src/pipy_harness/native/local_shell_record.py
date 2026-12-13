"""The conversation record and rows of a ``!`` shell command.

Pi stores a ``bashExecution`` message, sends it to the model as the text of
``bashExecutionToText`` (``core/messages.ts``) and draws it with
``BashExecutionComponent`` (``modes/interactive/components/bash-execution.ts``).
pipy records the command as a user message holding exactly that text, so the
model sees what Pi's sees; :func:`parse_local_shell_record` reads it back for
the restored-history rows, and :func:`shell_result_lines` draws the rows the
live shortcut and the restored history share.

A durable store records an RPC ``bash`` execution as a display-only
``bashExecution`` entry holding the RPC response fields (DE43f);
:func:`bash_execution_fields` reads such an entry for every mode that shows
it, and :func:`bash_execution_record` turns it into these rows' record. The
durable terminal's ``!!`` line is the same entry (shown, never sent), its
``!`` line a ``pipy.bash-execution`` entry (DE44zl, :func:`shell_line_entry`):
the same fields, and as its model the user message the ordinary loop
records, so every later request carries it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from pipy_harness.native.tools.truncate import truncate_tail

# The durable display-only entry kind of a recorded bash execution (Pi's
# message role) and its fields, as the RPC ``bash`` response names them.
BASH_EXECUTION_KIND = "bashExecution"
_BASH_EXECUTION_FIELDS: dict[str, tuple[type, ...]] = {
    "command": (str,),
    "output": (str,),
    "exitCode": (int, type(None)),
    "cancelled": (bool,),
    "truncated": (bool,),
}

# DE44zl: a durable ``!`` line, the fields above and the user message.
SHELL_LINE_KIND = "pipy.bash-execution"
# Pi's ``BashExecutionMessage.fullOutputPath``, kept when the output was cut.
_FULL_OUTPUT_PATH = "fullOutputPath"

# Pi's collapsed preview keeps the last 20 lines (`PREVIEW_LINES`).
SHELL_PREVIEW_LINES = 20

_FENCE = "```"
_RECORD = re.compile(
    r"Ran `(?P<command>.*?)`\n"
    r"(?:```\n(?P<output>.*)\n```|\(no output\))"
    r"(?:\n\n(?P<status>\(command cancelled\)|Command exited with code (?P<code>-?\d+)))?"
    r"(?:\n\n\[Output truncated\. Full output: (?P<path>[^\n]*)\])?",
    re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class LocalShellRecord:
    """The facts of Pi's ``BashExecutionMessage`` that its text carries."""

    command: str
    output: str
    exit_code: int | None
    cancelled: bool
    truncated: bool
    full_output_path: str | None


def format_local_shell_record(record: LocalShellRecord) -> str:
    """Pi ``bashExecutionToText``."""

    text = f"Ran `{record.command}`\n"
    if record.output:
        text += f"{_FENCE}\n{record.output}\n{_FENCE}"
    else:
        text += "(no output)"
    if record.cancelled:
        text += "\n\n(command cancelled)"
    elif record.exit_code is not None and record.exit_code != 0:
        text += f"\n\nCommand exited with code {record.exit_code}"
    if record.truncated and record.full_output_path:
        text += f"\n\n[Output truncated. Full output: {record.full_output_path}]"
    return text


def parse_local_shell_record(text: str) -> LocalShellRecord | None:
    """Read a record written by :func:`format_local_shell_record`, else ``None``.

    The whole text must have the record's shape. The text holds no exit code
    for a successful command, so it reads back as ``0``.
    """

    match = _RECORD.fullmatch(text)
    if match is None:
        return None
    cancelled = match["status"] == "(command cancelled)"
    code = match["code"]
    path = match["path"]
    return LocalShellRecord(
        command=match["command"],
        output=match["output"] or "",
        exit_code=None if cancelled else int(code) if code is not None else 0,
        cancelled=cancelled,
        truncated=path is not None,
        full_output_path=path,
    )


def bash_execution_fields(kind: str, data: object) -> dict[str, object] | None:
    """A durable ``bashExecution`` entry's fields, or ``None`` for any
    other entry or a shape this reader does not know."""

    if kind != BASH_EXECUTION_KIND:
        return None
    return _execution_fields(data)


def _execution_fields(data: object) -> dict[str, object] | None:
    if type(data) is not dict:
        return None
    path = data.get(_FULL_OUTPUT_PATH)
    if (
        set(data) - {_FULL_OUTPUT_PATH} != set(_BASH_EXECUTION_FIELDS)
        or any(
            type(data[name]) not in kinds
            for name, kinds in _BASH_EXECUTION_FIELDS.items()
        )
        or (_FULL_OUTPUT_PATH in data and type(path) is not str)
    ):
        return None
    fields = {name: data[name] for name in _BASH_EXECUTION_FIELDS}
    if path is not None:
        fields[_FULL_OUTPUT_PATH] = path
    return fields


def execution_fields(record: LocalShellRecord) -> dict[str, object]:
    """The ``bashExecution`` fields of ``record`` (Pi's message without its
    role and time; ``fullOutputPath`` only when the output was cut)."""

    fields: dict[str, object] = {
        "command": record.command,
        "output": record.output,
        "exitCode": record.exit_code,
        "cancelled": record.cancelled,
        "truncated": record.truncated,
    }
    if record.full_output_path is not None:
        fields[_FULL_OUTPUT_PATH] = record.full_output_path
    return fields


def bash_execution_record(kind: str, data: object) -> LocalShellRecord | None:
    """The shell rows' record of a durable ``bashExecution`` entry or of a
    ``!`` line's ``pipy.bash-execution`` display (DE44zl)."""

    fields = (
        _execution_fields(data)
        if kind in (BASH_EXECUTION_KIND, SHELL_LINE_KIND)
        else None
    )
    if fields is None:
        return None
    exit_code = fields["exitCode"]
    path = fields.get(_FULL_OUTPUT_PATH)
    return LocalShellRecord(
        command=str(fields["command"]),
        output=str(fields["output"]),
        exit_code=exit_code if isinstance(exit_code, int) else None,
        cancelled=fields["cancelled"] is True,
        truncated=fields["truncated"] is True,
        full_output_path=path if isinstance(path, str) else None,
    )


def shell_line_entry(record: LocalShellRecord) -> dict[str, object]:
    """The durable entry draft of a ``!`` line (DE44zl): its model is the
    user message the ordinary loop appends (Pi ``bashExecutionToText``),
    its data the fields the rows draw."""

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.durable.canonical_codec import encode_canonical

    message = AgentUserMessage(ProductContent(format_local_shell_record(record)))
    return {
        "kind": SHELL_LINE_KIND,
        "model": [encode_canonical(message)],
        "data": execution_fields(record),
    }


def shell_line_record(tree: object) -> LocalShellRecord | None:
    """The record a ``pipy.bash-execution`` entry tree stores, ``None`` for
    another kind; a malformed one (its model not exactly the user message
    its fields make) raises ``ValueError``."""

    if type(tree) is not dict or tree.get("kind") != SHELL_LINE_KIND:
        return None
    record = bash_execution_record(SHELL_LINE_KIND, tree.get("data"))
    if (
        record is None
        or not set(tree) <= {"id", "conversationId", "kind", "model", "data"}
        # The model is exactly the message its fields make: canonical
        # trees are deterministic, so equal records encode equally. As
        # JSON text, since Python equality takes ``1.0`` or ``True`` for
        # the integer ``1`` the canonical decoder requires.
        or _json(tree.get("model")) != _json(shell_line_entry(record)["model"])
    ):
        raise ValueError("shell line entry is malformed")
    return record


def _json(value: object) -> str:
    try:
        return json.dumps(value, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        # RecursionError: a stored model nested too deep (Python < 3.14).
        raise ValueError("shell line entry is malformed") from None


def shell_result_lines(record: LocalShellRecord, *, expanded: bool) -> tuple[str, ...]:
    """The rows below ``$ command``, as Pi's ``BashExecutionComponent`` draws them.

    The output is cut to the last 2000 lines / 50 KB (the context limit) and,
    collapsed, to the last 20 lines; then the status lines.
    """

    context = truncate_tail(record.output)
    available = context.content.split("\n") if context.content else []
    preview = available[-SHELL_PREVIEW_LINES:]
    hidden = len(available) - len(preview)
    lines = list(available if expanded else preview)
    status: list[str] = []
    if hidden > 0:
        status.append(
            "(ctrl+o to collapse)"
            if expanded
            else f"... {hidden} more lines (ctrl+o to expand)"
        )
    status.extend(shell_status_lines(record, context_truncated=context.truncated))
    if status:
        lines.extend(["", *status])
    return tuple(lines)


def shell_status_lines(
    record: LocalShellRecord, *, context_truncated: bool = False
) -> list[str]:
    """Pi's status lines: ``(cancelled)`` / ``(exit N)`` and the truncation."""

    status: list[str] = []
    if record.cancelled:
        status.append("(cancelled)")
    elif record.exit_code is not None and record.exit_code != 0:
        status.append(f"(exit {record.exit_code})")
    if (record.truncated or context_truncated) and record.full_output_path:
        status.append(f"Output truncated. Full output: {record.full_output_path}")
    return status


__all__ = [
    "BASH_EXECUTION_KIND",
    "SHELL_LINE_KIND",
    "SHELL_PREVIEW_LINES",
    "LocalShellRecord",
    "bash_execution_fields",
    "bash_execution_record",
    "execution_fields",
    "format_local_shell_record",
    "parse_local_shell_record",
    "shell_line_entry",
    "shell_line_record",
    "shell_result_lines",
    "shell_status_lines",
]
