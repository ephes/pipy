"""Pi durable's ``read`` on the execution environment (DE33c).

Ported from Pi durable 1.5.0 ``src/tools/read.ts`` (pin ``f9a26365``):
``createReadTool``, ``readText``, ``readHead``, the reread-once rule and
``imageModel``; ``readImage`` is DE33a's ``read_image``. Every file access
goes through the call's environment (``require_env``): the path resolves
through ``resolve_read_tool_path``, one binary reader serves the image
detection, one line scan (DE32a) and the head of the selection, so a large
file costs one scan plus about 64 KiB. The text equals decoding the whole
file, splitting it on ``\\n``, selecting lines as JavaScript's
``slice`` does (fractional, negative, huge and NaN offsets and limits) and
bounding them with ``truncateHead``; Pi's differential test pins that.

Remarks are diagnostics: ``truncated`` (``info``, or ``warning`` with the
``sed`` hint when the first line alone exceeds the byte limit) and the
continuation note. A file that changes while it is read is read once more;
a grown text file (a log) keeps its scanned lines. Pi throws for an offset
past the end, a file that keeps changing and an environment failure, and
its Harness stores the throw as an error result without output and with a
``tool_error`` diagnostic; ``ReadTool`` returns that result itself (DE33b
decision 14), and after the call's cancellation it raises, so the call
settles interrupted.
"""

from __future__ import annotations

import codecs
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from pipy_harness.native.agent.content import TextContent
from pipy_harness.native.durable.call_env import require_env
from pipy_harness.native.durable.env.decode import starts_with_bom
from pipy_harness.native.durable.env.line_scan import LineScan
from pipy_harness.native.durable.env.results import FileError, get_or_throw
from pipy_harness.native.durable.env.types import (
    BinaryReader,
    Cancel,
    ExecutionEnv,
    FileInfo,
)
from pipy_harness.native.tools.base import (
    ToolContext,
    ToolDefinition,
    ToolExecutionResult,
    ToolRequest,
)
from pipy_harness.native.tools.foreign_schema import _js_number_string
from pipy_harness.native.tools.truncate import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_LINES,
    format_size,
)

from .image import detect_supported_image_mime_type_of
from .image_processor import ImageProcessor
from .path_utils import resolve_read_tool_path
from .read_image import (
    READ_STRUCTURED_OUTPUT_SCHEMA,
    ImageModel,
    ReadResult,
    ToolDiagnostic,
    as_tool_result,
    read_description_formats,
    read_image,
)
from .truncate import character_end, truncate_head_of, truncation_details

READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "description": "Path to the file to read (relative or absolute)",
        },
        "offset": {
            "type": "number",
            "description": "Line number to start reading from (1-indexed)",
        },
        "limit": {"type": "number", "description": "Maximum number of lines to read"},
    },
    "required": ["path"],
}
"""Pi ``readSchema``: an open object; ``offset`` and ``limit`` are any
numbers, so the definition is ``foreign`` (native's strict subset has no
``number``)."""

_READ_CHUNK = 64 * 1024
_SAFE = 2**53 - 1


class ReadError(Exception):
    """What Pi's ``read`` throws itself: an offset past the end, or a file
    that changed during both reads."""


class ModelLookup(Protocol):
    """Pi ``api.models``: a model spec by provider and id, or ``None``."""

    def find(self, provider_name: str, model_id: str) -> Any | None: ...


def read_description(images: object | None) -> str:
    """Pi's description of ``read``; BMP is listed only with a processor."""

    return (
        "Read the contents of a file. Supports text files and images "
        f"({read_description_formats(images)}). Images are sent as attachments. "
        f"For text files, output is truncated to {DEFAULT_MAX_LINES} lines or "
        f"{DEFAULT_MAX_BYTES // 1024}KB (whichever is hit first). Use offset/limit "
        "for large files. When you need the full file, continue with offset until "
        "complete."
    )


# -- JavaScript number rules -----------------------------------------------------


def _number(value: Any) -> float | None:
    """A JSON number as JavaScript reads it: a double (``None`` stays)."""

    if value is None:
        return None
    try:
        return float(value)
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def _js(value: float) -> str:
    """JavaScript's ``String(value)``."""

    return "NaN" if math.isnan(value) else _js_number_string(value)


def _js_min(a: float, b: float) -> float:
    return math.nan if math.isnan(a) or math.isnan(b) else min(a, b)


def _js_max(a: float, b: float) -> float:
    return math.nan if math.isnan(a) or math.isnan(b) else max(a, b)


def _slice_index(value: float) -> float:
    """``Array.prototype.slice``'s conversion: NaN is 0, others truncate."""

    if math.isnan(value):
        return 0.0
    return value if math.isinf(value) else float(math.trunc(value))


def _safe(value: float) -> int | None:
    """``value`` as an int when ``Number.isSafeInteger`` holds, else ``None``."""

    number = float(value)
    if math.isfinite(number) and number.is_integer() and abs(number) <= _SAFE:
        return int(number)
    return None


def _count(value: float) -> int | float:
    """A whole count as an int, so it serializes as JavaScript shows it."""

    return int(value) if math.isfinite(value) and value.is_integer() else value


# -- the text ----------------------------------------------------------------------


def _read_head(
    reader: BinaryReader, start: int, end: int, skip_bom: bool, cancel: Cancel | None
) -> str:
    """Pi ``readHead``: the decoded start of bytes ``[start, end)`` as part
    of the whole file; all of it, or enough for ``truncate_head_of``."""

    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    parts: list[str] = []
    size = newlines = 0
    position = 3 if skip_bom and start == 0 else start
    while position < end:
        data = get_or_throw(
            reader.read(position, min(_READ_CHUNK, end - position), cancel=cancel)
        )
        if not data:
            break
        position += len(data)
        decoded = decoder.decode(data)
        parts.append(decoded)
        newlines += decoded.count("\n")
        size += len(decoded.encode("utf-8"))
        if newlines >= DEFAULT_MAX_LINES or size > DEFAULT_MAX_BYTES + 1:
            return "".join(parts)
    parts.append(decoder.decode(b"", final=True))
    return "".join(parts)


@dataclass(frozen=True, slots=True)
class _Selection:
    """The lines a call selects, as ``slice`` would, and the scan of them."""

    scan: LineScan
    total: int
    start_line: float
    count: float
    user_limited: float | None


def _select(
    reader: BinaryReader,
    offset: float | None,
    limit: float | None,
    cancel: Cancel | None,
) -> _Selection:
    truthy = offset is not None and offset != 0 and not math.isnan(offset)
    start_line = max(0.0, offset - 1) if truthy and offset is not None else 0.0
    slice_start = _slice_index(start_line)
    # One pass finds the line count and the selection; a start beyond any
    # file is scanned from 0 only to count lines.
    scan_start = _safe(slice_start) or 0
    scan_end = (
        None
        if limit is None
        else _safe(_js_max(scan_start + 1, _slice_index(start_line + limit)))
    )

    def scan_of(end_line: int | None) -> LineScan:
        return get_or_throw(reader.scan_lines(scan_start, end_line, cancel=cancel))

    scan = scan_of(scan_end)
    total = scan.newlines + 1
    if start_line >= total:
        # Only a given offset reaches past the first line.
        assert offset is not None
        raise ReadError(
            f"Offset {_js(offset)} is beyond end of file ({total} lines total)"
        )
    user_limited: float | None = None
    count = total - slice_start
    if limit is not None:
        end_line = _js_min(start_line + limit, total)
        user_limited = end_line - start_line
        # ``slice`` counts a negative end from the end of the lines, which
        # only the line count tells; scan again for it.
        relative_end = _slice_index(end_line)
        slice_end = max(total + relative_end, 0) if relative_end < 0 else relative_end
        count = max(0.0, slice_end - slice_start)
        if count > 0 and relative_end < 0:
            scan = scan_of(_safe(slice_end))
    return _Selection(scan, total, start_line, count, user_limited)


def _read_text(
    reader: BinaryReader,
    path: str,
    offset: float | None,
    limit: float | None,
    cancel: Cancel | None,
) -> ReadResult:
    """Pi ``readText``: what decoding, splitting and truncating the whole
    file gives, from one scan and the head of the selection."""

    chosen = _select(reader, offset, limit, cancel)
    scan, total, start_line = chosen.scan, chosen.total, chosen.start_line
    display = start_line + 1
    empty = chosen.count == 0
    # Counted like ``truncateHead``: a trailing newline adds no line.
    ends_with_newline = (
        not empty
        and scan.last_line_start == scan.end
        and scan.last_line_start > scan.start
    )
    lines = (
        0
        if empty or scan.selected_bytes == 0
        else int(chosen.count) - (1 if ends_with_newline else 0)
    )
    first = get_or_throw(reader.read(0, 3, cancel=cancel))
    head = (
        ""
        if empty
        else _read_head(reader, scan.start, scan.end, starts_with_bom(first), cancel)
    )
    truncation = truncate_head_of(head, lines, 0 if empty else scan.selected_bytes)
    text = truncation.content
    details: dict[str, Any] | None = None
    diagnostics: list[ToolDiagnostic] = []
    if truncation.first_line_exceeds_limit:
        # The start of the line, cut on a character boundary. Like
        # ``allLines[startLine]``, a fractional start line names no line.
        integral = start_line.is_integer()
        line = head.split("\n")[0].encode("utf-8") if integral else b""
        end = character_end(line, DEFAULT_MAX_BYTES)
        text = line[:end].decode("utf-8", "replace").removeprefix("﻿")
        size = format_size(scan.first_line_bytes if integral else 0)
        diagnostics.append(
            ToolDiagnostic(
                "warning",
                f"Line {_js(display)} is {size}, exceeds the "
                f"{format_size(DEFAULT_MAX_BYTES)} limit; showing its first "
                f"{format_size(end)}. Use bash: sed -n '{_js(display)}p' {path} | "
                f"tail -c +{end + 1}",
                "truncated",
            )
        )
        details = {
            "truncation": truncation_details(truncation, outputBytes=end, outputLines=1)
        }
    elif truncation.truncated:
        end_display = display + truncation.output_lines - 1
        limit_text = (
            ""
            if truncation.truncated_by == "lines"
            else f" ({format_size(DEFAULT_MAX_BYTES)} limit)"
        )
        diagnostics.append(
            ToolDiagnostic(
                "info",
                f"Showing lines {_js(display)}-{_js(end_display)} of {total}"
                f"{limit_text}. Use offset={_js(end_display + 1)} to continue.",
                "truncated",
            )
        )
        details = {"truncation": truncation_details(truncation)}
    elif chosen.user_limited is not None and start_line + chosen.user_limited < total:
        shown = start_line + chosen.user_limited
        diagnostics.append(
            ToolDiagnostic(
                "info",
                f"{_js(total - shown)} more lines in file. Use offset="
                f"{_js(shown + 1)} to continue.",
            )
        )
    return ReadResult(
        output=() if text == "" else (TextContent(text),),
        structured=text,
        details=details,
        diagnostics=tuple(diagnostics),
    )


# -- the whole read ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Source:
    """The opened file as DE33a's byte source, at the size it had."""

    reader: BinaryReader
    size: int
    cancel: Cancel | None

    def read(self, offset: int, length: int) -> bytes:
        return get_or_throw(self.reader.read(offset, length, cancel=self.cancel))


def _unchanged(before: FileInfo, after: FileInfo) -> bool:
    return after.size == before.size and after.mtime_ms == before.mtime_ms


def read_file(
    env: ExecutionEnv,
    path: str,
    offset: Any = None,
    limit: Any = None,
    *,
    images: ImageProcessor | None = None,
    model: Callable[[], ImageModel] = ImageModel,
    cancel: Cancel | None = None,
) -> ReadResult:
    """Pi ``read``'s ``execute`` after ``requireEnv``: the text or image of
    ``path`` in ``env``. ``model`` is asked only for an image. Raises
    :class:`ReadError` or the environment's ``FileError``."""

    first_line, count = _number(offset), _number(limit)
    resolved = resolve_read_tool_path(env, path, cancel)
    reader = get_or_throw(env.open_binary_reader(resolved, cancel=cancel))
    try:
        # A concurrent writer can change the file between the scan and the
        # reads. Appending (a growing log) leaves the scanned text as it was;
        # an image must be whole. Otherwise the file is read again once.
        for attempt in range(2):
            before = get_or_throw(reader.info(cancel=cancel))
            source = _Source(reader, before.size, cancel)
            mime_type = detect_supported_image_mime_type_of(source)
            result = (
                _read_text(reader, path, first_line, count, cancel)
                if mime_type is None
                else read_image(source, path, mime_type, images, model())
            )
            after = get_or_throw(reader.info(cancel=cancel))
            if _unchanged(before, after) or (
                mime_type is None and after.size > before.size
            ):
                return result
        raise ReadError(f"{path} changed while it was read")
    finally:
        reader.close()


# -- the tool ----------------------------------------------------------------------


def _agent_model_ref(context: ToolContext) -> tuple[str, str] | None:
    """The ``model`` of the conversation's committed agent (Pi
    ``api.agent(context).model``), or ``None`` without one."""

    from pipy_harness.native.durable.agent import AGENT_DOC

    api = getattr(context, "api", None)
    if api is None:
        return None
    runtime = api.runtime

    async def work() -> Any:
        found = await runtime._scheduler._session.asnapshot(
            AGENT_DOC, conversation_id=runtime.conversation_id
        )
        return None if found is None else found.value.thaw()

    state = api._run(work)
    model = state.get("model") if isinstance(state, dict) else None
    if not isinstance(model, dict):
        return None
    return str(model["provider"]), str(model["modelId"])


def agent_image_model(context: ToolContext, models: ModelLookup | None) -> ImageModel:
    """Pi ``imageModel``: what the conversation's model takes; without a
    resolvable model, images within the defaults."""

    ref = _agent_model_ref(context)
    spec = None if ref is None or models is None else models.find(*ref)
    return ImageModel.of(spec)


def _builtin_models() -> ModelLookup:
    from pipy_harness.native.catalog import build_builtin_catalog

    return build_builtin_catalog()


class ReadTool:
    """Pi ``createReadTool``: a native tool port over ``read_file``."""

    def __init__(
        self, images: ImageProcessor | None = None, models: ModelLookup | None = None
    ) -> None:
        self._images = images
        self._models = models
        self.definition = ToolDefinition(
            "read",
            read_description(images),
            READ_SCHEMA,
            output_schema=READ_STRUCTURED_OUTPUT_SCHEMA,
            schema_mode="foreign",
        )

    def invoke(self, request: ToolRequest, context: ToolContext) -> ToolExecutionResult:
        cancel = context.cancel_event
        arguments = request.arguments
        try:
            env = require_env(context)
        except RuntimeError as error:
            return as_tool_result(_thrown(error), request, context)
        try:
            result = read_file(
                env,
                str(arguments["path"]),
                arguments.get("offset"),
                arguments.get("limit"),
                images=self._images,
                model=lambda: agent_image_model(context, self._models),
                cancel=cancel,
            )
        except (ReadError, FileError) as error:
            if cancel is not None and cancel.is_set():
                raise
            result = _thrown(error)
        return as_tool_result(result, request, context)


def _thrown(error: Exception) -> ReadResult:
    """What Pi's Harness stores for a thrown error: an error result without
    output and with a ``tool_error`` diagnostic carrying its message."""

    return ReadResult(
        is_error=True, diagnostics=(ToolDiagnostic("error", str(error), "tool_error"),)
    )


def create_read_tool(
    images: ImageProcessor | None = None, models: ModelLookup | None = None
) -> ReadTool:
    """Pi ``createReadTool({images})``. ``models`` resolves the agent's
    model (Pi ``api.models``); it defaults to the built-in catalog."""

    return ReadTool(images, _builtin_models() if models is None else models)


__all__ = [
    "READ_SCHEMA",
    "ModelLookup",
    "ReadError",
    "ReadTool",
    "agent_image_model",
    "create_read_tool",
    "read_description",
    "read_file",
]
