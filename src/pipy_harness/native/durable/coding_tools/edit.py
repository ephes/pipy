"""The durable ``edit`` and ``write`` without an environment (DE33b).

Ported from Pi durable 1.5.0 ``src/tools/edit.ts`` and ``write.ts`` (pin
``f9a26365``): ``prepareEditArguments``, ``validateEditInput``,
``EditToolDetails`` and the part of ``execute`` between reading the file and
writing it (BOM, line ending, the edits, the display diff and the unified
patch), and both tools' result shapes. Reading and writing through the
call's environment and the mutation queue are DE33d's.

Pi's tool throws on a failed edit and its Harness makes that an error result
without output and with a ``tool_error`` error diagnostic carrying the
message (``harness/tool.ts``). Native turns a thrown port error into a fixed
cause without its text, so :func:`edit_error_result` returns that result
instead, the diagnostic reported through the tool context.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NotRequired, TypedDict

from pipy_harness.native.tools.base import (
    ToolContext,
    ToolExecutionResult,
    ToolRequest,
)

from .edit_diff import (
    Edit,
    EditError,
    apply_edits_to_normalized_content,
    detect_line_ending,
    generate_diff_string,
    generate_unified_patch,
    normalize_to_lf,
    restore_line_endings,
    split_bom,
)

INVALID_EDITS = (
    "Edit tool input is invalid. edits must contain at least one replacement."
)


class EditToolDetails(TypedDict):
    """Pi ``EditToolDetails``."""

    diff: str
    patch: str
    firstChangedLine: NotRequired[int]


def _reject_constant(name: str) -> Any:
    # JSON.parse knows no NaN or Infinity; Python's json would take them.
    raise ValueError(name)


def _parse_json(text: str) -> tuple[bool, Any]:
    try:
        return True, json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return False, None


def _is_single_edit(value: object) -> bool:
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("oldText"), str)
        and isinstance(value.get("newText"), str)
    )


def prepare_edit_arguments(arguments: object) -> object:
    """Pi ``prepareEditArguments``: repair ``edits`` sent as a JSON string or
    a single edit object, and a top-level ``oldText``/``newText`` pair
    (appended as the last edit). Works on a copy; ``arguments`` stays as it
    is."""

    if not isinstance(arguments, Mapping):
        return arguments
    args = dict(arguments)
    edits = args.get("edits")
    if isinstance(edits, str):
        parsed_ok, parsed = _parse_json(edits)
        if parsed_ok and isinstance(parsed, list):
            args["edits"] = parsed
        elif parsed_ok and _is_single_edit(parsed):
            args["edits"] = [parsed]
    elif _is_single_edit(edits):
        args["edits"] = [edits]

    old_text, new_text = args.get("oldText"), args.get("newText")
    if not isinstance(old_text, str) or not isinstance(new_text, str):
        return args
    current = args.get("edits")
    merged = list(current) if isinstance(current, list) else []
    merged.append({"oldText": old_text, "newText": new_text})
    del args["oldText"], args["newText"]
    args["edits"] = merged
    return args


def validate_edit_input(arguments: Mapping[str, Any]) -> tuple[Any, list[Edit]]:
    """Pi ``validateEditInput`` on schema-checked arguments: ``(path,
    edits)``; raises :class:`EditError` when ``edits`` is not a non-empty
    list."""

    edits = arguments.get("edits")
    if not isinstance(edits, list) or not edits:
        raise EditError(INVALID_EDITS)
    return arguments.get("path"), [
        Edit(item["oldText"], item["newText"]) for item in edits
    ]


@dataclass(frozen=True, slots=True)
class EditOutcome:
    """A successful edit: the text to write, the result text and details."""

    content: str
    text: str
    details: EditToolDetails


def edit_content(raw: str, edits: Sequence[Edit], path: str) -> EditOutcome:
    """Pi ``edit``'s ``execute`` between the read and the write: the file's
    text ``raw`` (BOM included) edited, with its BOM and line ending kept.
    Raises :class:`EditError` with Pi's message."""

    bom, content = split_bom(raw)
    ending = detect_line_ending(content)
    base, new = apply_edits_to_normalized_content(
        normalize_to_lf(content), list(edits), path
    )
    diff, first_changed_line = generate_diff_string(base, new)
    details: EditToolDetails = {
        "diff": diff,
        "patch": generate_unified_patch(path, base, new),
    }
    if first_changed_line is not None:
        details["firstChangedLine"] = first_changed_line
    return EditOutcome(
        bom + restore_line_endings(new, ending),
        f"Successfully replaced {len(edits)} block(s) in {path}.",
        details,
    )


def edit_result(outcome: EditOutcome, request: ToolRequest) -> ToolExecutionResult:
    """Pi ``edit``'s result: the one text block and ``EditToolDetails``."""

    return ToolExecutionResult(
        tool_request_id=request.tool_request_id,
        output_text=outcome.text,
        provider_correlation_id=request.provider_correlation_id,
        details=dict(outcome.details),
    )


def write_result_text(path: str) -> str:
    """Pi ``write``'s one text block (no details)."""

    return f"Successfully wrote to {path}"


def edit_error_result(
    message: str, request: ToolRequest, context: ToolContext
) -> ToolExecutionResult:
    """What Pi's Harness makes of a tool's thrown error: an error result
    without output and with a ``tool_error`` error diagnostic."""

    context.report_diagnostic(severity="error", message=message, code="tool_error")
    return ToolExecutionResult(
        tool_request_id=request.tool_request_id,
        output_text="",
        is_error=True,
        provider_correlation_id=request.provider_correlation_id,
    )


__all__ = [
    "INVALID_EDITS",
    "EditOutcome",
    "EditToolDetails",
    "edit_content",
    "edit_error_result",
    "edit_result",
    "prepare_edit_arguments",
    "validate_edit_input",
    "write_result_text",
]
