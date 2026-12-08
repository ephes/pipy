"""Durable ``write`` and ``edit`` on the call's environment (DE33d).

Ported from Pi durable 1.5.0 ``src/tools/write.ts``, ``edit.ts`` and
``path-utils.ts`` (``resolveToolPath``) (pin ``f9a26365``), MIT Copyright
(c) 2025 Mario Zechner; see UPSTREAM-LICENSE.txt.

Both tools reach the file only through the call's environment
(``require_env``) and run inside the file mutation queue
(:mod:`.mutation_queue`). ``edit`` checks that the path names a file or a
symbolic link, reads the text, applies DE33b's edit core (BOM and line
ending kept) and writes the whole new text back; ``write`` writes the
content, the environment creating missing parents. The call's cancel event
is Pi's abort signal: each tool checks it when its turn in the queue comes,
after the read and after the write, and answers ``Operation aborted``; a
call aborted before it starts meets the abort while it resolves its queue
key and shows the environment's error, as in Pi.

Pi's tools throw and its Harness stores the throw as an error result
without output and with a ``tool_error`` error diagnostic carrying the
message. These tools return that result instead (DE33b decision 14; DE33d
decision 18 records the task's ending), for every failure Pi's tools throw:
no environment, an argument the tool refuses, an environment error, an edit
that does not apply, an abort. Anything else still raises and fails the
call with the executor's fixed cause.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pipy_harness.native.tools.base import (
    ToolContext,
    ToolDefinition,
    ToolExecutionResult,
    ToolRequest,
)

from ..call_env import require_env
from ..env.results import Err, FileError, get_or_throw
from ..env.types import Cancel, ExecutionEnv
from .edit import (
    EditOutcome,
    edit_content,
    edit_error_result,
    edit_result,
    prepare_edit_arguments,
    validate_edit_input,
    write_result_text,
)
from .edit_diff import Edit, EditError
from .mutation_queue import with_file_mutation_queue

OPERATION_ABORTED = "Operation aborted"

_UNICODE_SPACES = re.compile("[  -   　]")


class CodingToolError(Exception):
    """A failure Pi's tool throws with this message (``Operation aborted``,
    ``Path is not a file``, the missing environment)."""


def normalize_tool_path(path: str) -> str:
    """Pi ``normalizeToolPath``: Unicode spaces become spaces and one
    leading ``@`` is dropped."""

    normalized = _UNICODE_SPACES.sub(" ", path)
    return normalized[1:] if normalized.startswith("@") else normalized


def resolve_tool_path(env: ExecutionEnv, path: str, cancel: Cancel | None) -> str:
    """Pi ``resolveToolPath``: the normalized path made absolute by the
    environment."""

    return get_or_throw(env.absolute_path(normalize_tool_path(path), cancel=cancel))


def _check(cancel: Cancel | None) -> None:
    if cancel is not None and cancel.is_set():
        raise CodingToolError(OPERATION_ABORTED)


def _env(context: ToolContext) -> ExecutionEnv:
    try:
        return require_env(context)
    except RuntimeError as error:
        raise CodingToolError(str(error)) from error


_FAILURES = (CodingToolError, EditError, FileError)


# Pi ``writeSchema``: ``obj(..., { open: true })`` takes further properties.
WRITE_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "Path to the file to write (relative or absolute)",
        },
        "content": {"type": "string", "description": "Content to write to the file"},
    },
    "required": ["path", "content"],
    "additionalProperties": True,
}

WRITE_DESCRIPTION = (
    "Write content to a file. Creates the file if it doesn't exist, overwrites "
    "if it does. Automatically creates parent directories."
)

# Pi ``editSchema`` with ``replaceEditSchema``; both are open objects.
EDIT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "Path to the file to edit (relative or absolute)",
        },
        "edits": {
            "type": "array",
            "description": (
                "One or more targeted replacements. Each edit is matched against "
                "the original file, not incrementally. Do not include overlapping "
                "or nested edits. If two changes touch the same block or nearby "
                "lines, merge them into one edit instead."
            ),
            "items": {
                "type": "object",
                "properties": {
                    "oldText": {
                        "type": "string",
                        "description": (
                            "Exact text for one targeted replacement. It must be "
                            "unique in the original file and must not overlap with "
                            "any other edits[].oldText in the same call."
                        ),
                    },
                    "newText": {
                        "type": "string",
                        "description": "Replacement text for this targeted edit.",
                    },
                },
                "required": ["oldText", "newText"],
                "additionalProperties": True,
            },
        },
    },
    "required": ["path", "edits"],
    "additionalProperties": True,
}

EDIT_DESCRIPTION = (
    "Edit a single file using exact text replacement. Every edits[].oldText must "
    "match a unique, non-overlapping region of the original file. If two changes "
    "affect the same block or nearby lines, merge them into one edit instead of "
    "emitting overlapping edits. Do not include large unchanged regions just to "
    "connect distant changes."
)


class WriteTool:
    """Pi ``createWriteTool``: a native tool port on the call's environment."""

    def __init__(self) -> None:
        self.definition = ToolDefinition("write", WRITE_DESCRIPTION, WRITE_SCHEMA)

    def invoke(self, request: ToolRequest, context: ToolContext) -> ToolExecutionResult:
        cancel = context.cancel_event
        path = request.arguments["path"]
        content = request.arguments["content"]
        try:
            env = _env(context)
            absolute_path = resolve_tool_path(env, path, cancel)

            def mutate() -> ToolExecutionResult:
                _check(cancel)
                get_or_throw(env.write_file(absolute_path, content, cancel=cancel))
                _check(cancel)
                return ToolExecutionResult(
                    tool_request_id=request.tool_request_id,
                    output_text=write_result_text(path),
                    provider_correlation_id=request.provider_correlation_id,
                )

            return with_file_mutation_queue(env, absolute_path, mutate, cancel=cancel)
        except _FAILURES as error:
            return edit_error_result(str(error), request, context)


def _access_error(path: str, error: FileError) -> CodingToolError:
    """Pi ``editAccessError``."""

    return CodingToolError(f"Could not edit file: {path}. Error code: {error.code}.")


def _edit(
    env: ExecutionEnv,
    absolute_path: str,
    path: str,
    edits: list[Edit],
    cancel: Cancel | None,
) -> EditOutcome:
    """Pi ``edit``'s mutation inside the queue: check, read, edit, write."""

    _check(cancel)
    info = env.file_info(absolute_path, cancel=cancel)
    if isinstance(info, Err):
        raise _access_error(path, info.error)
    if info.value.kind not in ("file", "symlink"):
        raise CodingToolError(f"Could not edit file: {path}. Path is not a file.")
    read = env.read_text_file(absolute_path, cancel=cancel)
    if isinstance(read, Err):
        raise _access_error(path, read.error)
    _check(cancel)
    outcome = edit_content(read.value, edits, path)
    _check(cancel)
    written = env.write_file(absolute_path, outcome.content, cancel=cancel)
    if isinstance(written, Err):
        raise _access_error(path, written.error)
    _check(cancel)
    return outcome


class EditTool:
    """Pi ``createEditTool``: a native tool port on the call's environment;
    ``prepare_arguments`` is Pi's ``prepareEditArguments``."""

    def __init__(self) -> None:
        self.definition = ToolDefinition("edit", EDIT_DESCRIPTION, EDIT_SCHEMA)

    def prepare_arguments(self, raw: object) -> object:
        return prepare_edit_arguments(raw)

    def invoke(self, request: ToolRequest, context: ToolContext) -> ToolExecutionResult:
        cancel = context.cancel_event
        try:
            path, edits = validate_edit_input(request.arguments)
            env = _env(context)
            absolute_path = resolve_tool_path(env, path, cancel)
            outcome = with_file_mutation_queue(
                env,
                absolute_path,
                lambda: _edit(env, absolute_path, path, edits, cancel),
                cancel=cancel,
            )
        except _FAILURES as error:
            return edit_error_result(str(error), request, context)
        return edit_result(outcome, request)


def create_write_tool() -> WriteTool:
    """Pi ``createWriteTool``."""

    return WriteTool()


def create_edit_tool() -> EditTool:
    """Pi ``createEditTool``."""

    return EditTool()


__all__ = [
    "EDIT_DESCRIPTION",
    "EDIT_SCHEMA",
    "OPERATION_ABORTED",
    "WRITE_DESCRIPTION",
    "WRITE_SCHEMA",
    "CodingToolError",
    "EditTool",
    "WriteTool",
    "create_edit_tool",
    "create_write_tool",
    "normalize_tool_path",
    "resolve_tool_path",
]
