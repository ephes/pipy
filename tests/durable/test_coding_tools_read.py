"""DE33c: Pi durable's ``read`` on the execution environment.

Ported from Pi durable 1.12.0 (pin ``145f6b3a``): ``test/tools-read-differential.test.ts``
(the tool against the whole-file reference ``referenceRead`` over the same 400
seeded random files, offsets and limits, and the animated PNG whose ``acTL``
lies far beyond the header), the ``read`` cases of ``test/tools.test.ts``
(continuation, the line limit, a trailing newline at the limit, a line over
the byte limit, an offset past the end, a growing log, an image by content,
no environment) and ``src/tools/path-utils.ts`` (``resolveReadToolPath``).
The reference here is a Python port of ``referenceRead``: it decodes the whole
file, splits it on ``\\n`` and slices the lines with JavaScript's
``Array.prototype.slice``, so it shares nothing with the tool's bounded reads
except Pi's ``truncateHeadOf`` (which ``truncateHead`` is).
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any

import pytest
from coding_images_support import png

from pipy_harness.native.agent.content import ImageContent, TextContent
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.durable.coding_tools.path_utils import (
    ToolPath,
    resolve_read_tool_path,
    resolve_write_tool_path,
)
from pipy_harness.native.durable.coding_tools.read import (
    READ_SCHEMA,
    ReadError,
    create_read_tool,
    read_file,
)
from pipy_harness.native.durable.coding_tools.read_image import (
    READ_STRUCTURED_OUTPUT_SCHEMA,
    ImageModel,
    ReadResult,
    ToolDiagnostic,
)
from pipy_harness.native.durable.coding_tools.truncate import (
    character_end,
    truncate_head_of,
)
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import FileError, Ok
from pipy_harness.native.durable.env.types import FileInfo
from pipy_harness.native.tools.base import ToolContext, ToolRequest
from pipy_harness.native.tools.foreign_schema import _js_number_string
from pipy_harness.native.tools.image_mime import detect_supported_image_mime_type
from pipy_harness.native.tools.truncate import (
    DEFAULT_MAX_BYTES,
    format_size,
    truncate_head,
)

# -- the whole-file reference (Pi ``referenceRead``) ---------------------------------


def js_string(value: float) -> str:
    if isinstance(value, float) and math.isnan(value):
        return "NaN"
    return _js_number_string(value)


def js_min(a: float, b: float) -> float:
    return math.nan if math.isnan(a) or math.isnan(b) else min(a, b)


def js_slice(items: list[str], start: float, end: float | None = None) -> list[str]:
    """``Array.prototype.slice`` with JavaScript's index conversion."""
    size = len(items)

    def index(value: float | None, default: int) -> int:
        if value is None:
            return default
        if math.isnan(value):
            return 0
        if math.isinf(value):
            return 0 if value < 0 else size
        whole = math.trunc(value)
        return max(size + whole, 0) if whole < 0 else min(whole, size)

    first, last = index(start, 0), index(end, size)
    return items[first:last] if last > first else []


def counted_lines(content: str) -> int:
    if content == "":
        return 0
    lines = content.split("\n")
    return len(lines) - (1 if content.endswith("\n") else 0)


def pi_truncate_head(content: str):
    """Pi ``truncateHead``: ``truncateHeadOf`` with the content's own totals."""
    return truncate_head_of(
        content, counted_lines(content), len(content.encode("utf-8"))
    )


def details_of(truncation, **override: Any) -> dict[str, Any]:
    value = {
        "truncated": truncation.truncated,
        "truncatedBy": truncation.truncated_by,
        "totalLines": truncation.total_lines,
        "totalBytes": truncation.total_bytes,
        "outputLines": truncation.output_lines,
        "outputBytes": truncation.output_bytes,
        "lastLinePartial": truncation.last_line_partial,
        "firstLineExceedsLimit": truncation.first_line_exceeds_limit,
        "maxLines": truncation.max_lines,
        "maxBytes": truncation.max_bytes,
    }
    value.update(override)
    return {"truncation": value}


def text_decode(data: bytes) -> str:
    """``new TextDecoder().decode(data)``: replacement, a leading BOM dropped."""
    text = data.decode("utf-8", "replace")
    return text[1:] if text.startswith("\ufeff") else text


def reference_read(data: bytes, path: str, offset, limit) -> ReadResult:
    mime_type = detect_supported_image_mime_type(data)
    if mime_type:
        encoded = base64.b64encode(data).decode("ascii")
        return ReadResult(
            output=(ImageContent(encoded, mime_type),),
            structured={"type": "image", "data": encoded, "mimeType": mime_type},
            diagnostics=(
                ToolDiagnostic(
                    "info", f"Read image file {path} [{mime_type}].", "image"
                ),
            ),
        )
    all_lines = text_decode(data).split("\n")
    total = len(all_lines)
    truthy = offset is not None and offset != 0 and not math.isnan(offset)
    start_line = max(0.0, offset - 1) if truthy else 0
    display = start_line + 1
    if start_line >= total:
        raise ReadError(
            f"Offset {js_string(offset)} is beyond end of file ({total} lines total)"
        )
    user_limited = None
    if limit is not None:
        end_line = js_min(start_line + limit, total)
        selected = "\n".join(js_slice(all_lines, start_line, end_line))
        user_limited = end_line - start_line
    else:
        selected = "\n".join(js_slice(all_lines, start_line))
    truncation = pi_truncate_head(selected)
    diagnostics: list[ToolDiagnostic] = []
    text = truncation.content
    details = None
    if truncation.first_line_exceeds_limit:
        line = all_lines[int(start_line)] if float(start_line).is_integer() else None
        line_bytes = b"" if line is None else line.encode("utf-8")
        end = character_end(line_bytes, DEFAULT_MAX_BYTES)
        text = text_decode(line_bytes[:end])
        diagnostics.append(
            ToolDiagnostic(
                "warning",
                f"Line {js_string(display)} is {format_size(len(line_bytes))}, exceeds "
                f"the {format_size(DEFAULT_MAX_BYTES)} limit; showing its first "
                f"{format_size(end)}. Use bash: sed -n '{js_string(display)}p' "
                f"{path} | tail -c +{end + 1}",
                "truncated",
            )
        )
        details = details_of(truncation, outputBytes=end, outputLines=1)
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
                f"Showing lines {js_string(display)}-{js_string(end_display)} of "
                f"{total}{limit_text}. Use offset={js_string(end_display + 1)} to "
                "continue.",
                "truncated",
            )
        )
        details = details_of(truncation)
    elif user_limited is not None and start_line + user_limited < total:
        remaining = total - (start_line + user_limited)
        diagnostics.append(
            ToolDiagnostic(
                "info",
                f"{js_string(remaining)} more lines in file. Use "
                f"offset={js_string(start_line + user_limited + 1)} to continue.",
            )
        )
    return ReadResult(
        output=() if text == "" else (TextContent(text),),
        structured=text,
        details=details,
        diagnostics=tuple(diagnostics),
    )


# -- Pi's seeded random files ----------------------------------------------------------


def mulberry32(seed: int):
    state = seed & 0xFFFFFFFF

    def imul(a: int, b: int) -> int:
        return (a * b) & 0xFFFFFFFF

    def next_value() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = state
        t = imul(t ^ (t >> 15), t | 1)
        t ^= (t + imul(t ^ (t >> 7), t | 61)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    return next_value


PIECES = [
    b"\n",
    b"\n",
    b"a",
    b"bcde",
    b"\xef\xbb\xbf",
    b"\xc3\xa9",
    b"\xe2\x82\xac",
    b"\xf0\x9f\x98\x80",
    b"\xe2\x82",
    b"\xff",
    b"\r\n",
]


def random_file(next_value) -> bytes:
    """Mostly small files, some over the line limit, some over the byte
    limit, some with one huge line (Pi ``randomFile``)."""
    kind = next_value()
    if kind < 0.1:
        return b"\xef\xbb\xbf" + b"x\n" * 2100
    if kind < 0.2:
        line = bytearray(b"a" * (DEFAULT_MAX_BYTES + 200 + int(next_value() * 400)))
        line[DEFAULT_MAX_BYTES - 1 + int(next_value() * 3)] = 0xC3
        return bytes(line) + b"\nb"
    if kind < 0.3:
        return (b"0123456789" * 30 + b"\n") * 200
    pieces = int(next_value() * 80)
    return b"".join(PIECES[int(next_value() * len(PIECES))] for _ in range(pieces))


OFFSETS = [None, 0, 1, 2, 3, 2.5, -4, 50, 2001, 3000, 1e20, math.nan]
LIMITS = [None, 0, 1, 2, -3, -1e20, 1.5, 7, 2000, 2500, 1e20, math.nan]


def outcome(run):
    try:
        return run()
    except ReadError as error:
        return ("error", str(error))


def comparable(result):
    """NaN-free and float-free, so ``==`` compares what JavaScript shows."""
    if isinstance(result, tuple):
        return result
    return (
        result.output,
        result.structured,
        result.details,
        result.diagnostics,
        result.is_error,
    )


def test_mulberry32_matches_javascript():
    # Values of Pi's ``random(1)`` printed by Node.
    next_value = mulberry32(1)
    assert [next_value() for _ in range(3)] == [
        0.6270739405881613,
        0.002735721180215478,
        0.5274470399599522,
    ]
    next_value = mulberry32(400)
    assert [next_value() for _ in range(3)] == [
        0.6186237803194672,
        0.49664860288612545,
        0.0742425168864429,
    ]


def test_reads_exactly_what_reading_the_whole_file_returned(tmp_path):
    """Pi "returns exactly what reading the whole file returned"."""
    env = LocalExecutionEnv(cwd=str(tmp_path))
    target = tmp_path / "f.txt"
    kinds: set[str] = set()
    for seed in range(1, 401):
        next_value = mulberry32(seed)
        data = random_file(next_value)
        target.write_bytes(data)
        for _trial in range(4):
            offset = OFFSETS[int(next_value() * len(OFFSETS))]
            limit = LIMITS[int(next_value() * len(LIMITS))]
            actual = outcome(lambda: read_file(env, "f.txt", offset, limit))
            expected = outcome(lambda: reference_read(data, "f.txt", offset, limit))
            assert comparable(actual) == comparable(expected), (seed, offset, limit)
            if isinstance(actual, tuple):
                kinds.add("error")
            elif actual.details is not None:
                kinds.add(actual.diagnostics[0].severity)
            elif actual.diagnostics:
                kinds.add("more")
    # The cases reach every branch.
    assert kinds == {"error", "info", "warning", "more"}


CAPTURE = (
    Path(__file__).parents[1] / "fixtures" / "durable" / "coding-read-v1.expected.json"
)


def captured_shape(result) -> dict[str, Any]:
    """A result in the capture's shape (Pi's ``warn`` is native's ``warning``)."""
    if isinstance(result, tuple):
        return {"error": result[1]}
    text = "".join(block.text for block in result.output)
    diagnostics = []
    for d in result.diagnostics:
        entry = {"severity": "warn" if d.severity == "warning" else d.severity}
        if d.code is not None:
            entry["code"] = d.code
        entry["message"] = d.message
        diagnostics.append(entry)
    return {
        "output": ["text" for _block in result.output],
        "text": {
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "bytes": len(text.encode("utf-8")),
        },
        "structuredIsText": result.structured == text,
        "details": result.details,
        "diagnostics": diagnostics,
    }


def captured_number(value):
    """A captured JSON number as the double JavaScript had."""
    if value is None:
        return None
    return math.nan if value == "NaN" else float(value)


def same_number(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return (math.isnan(a) and math.isnan(b)) or float(a) == float(b)


def test_reads_what_pi_durables_read_gives_on_the_same_cases(tmp_path):
    """The values Pi durable 1.12.0's own ``read`` gave on a NodeExecutionEnv
    for the differential's cases (``read_text_capture.mts``), case by case."""
    capture = json.loads(CAPTURE.read_text())
    assert capture["pi"] == "durable 1.12.0 145f6b3a"
    cases = iter(capture["cases"])
    env = LocalExecutionEnv(cwd=str(tmp_path))
    for seed in range(1, 401):
        next_value = mulberry32(seed)
        (tmp_path / "f.txt").write_bytes(random_file(next_value))
        for _trial in range(4):
            offset = OFFSETS[int(next_value() * len(OFFSETS))]
            limit = LIMITS[int(next_value() * len(LIMITS))]
            expected = dict(next(cases))
            assert expected.pop("seed") == seed
            # The generator port draws Pi's offsets and limits.
            assert same_number(captured_number(expected.pop("offset")), offset)
            assert same_number(captured_number(expected.pop("limit")), limit)
            actual = outcome(lambda: read_file(env, "f.txt", offset, limit))
            assert captured_shape(actual) == expected, (seed, offset, limit)
    assert next(cases, None) is None


def png_chunk(kind: bytes, length: int) -> bytes:
    return length.to_bytes(4, "big") + kind + bytes(length + 4)


def test_detects_animated_pngs_whose_actl_chunk_lies_far_beyond_the_header(tmp_path):
    data = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", 13)
        + png_chunk(b"iCCP", 200_000)
        + png_chunk(b"acTL", 8)
        + png_chunk(b"IDAT", 10)
    )
    (tmp_path / "a.png").write_bytes(data)
    env = LocalExecutionEnv(cwd=str(tmp_path))
    actual = outcome(lambda: read_file(env, "a.png"))
    expected = outcome(lambda: reference_read(data, "a.png", None, None))
    assert comparable(actual) == comparable(expected)
    assert actual.structured.startswith("�PNG")


# -- Pi ``tools.test.ts`` read cases -----------------------------------------------


def write(tmp_path: Path, name: str, content: str | bytes) -> LocalExecutionEnv:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    path.write_bytes(content)
    return LocalExecutionEnv(cwd=str(tmp_path))


def messages(result: ReadResult) -> str:
    return "\n".join(d.message for d in result.diagnostics)


def test_reads_text_with_offsets_and_limits_and_reports_continuation(tmp_path):
    lines = "\n".join(f"Line {i + 1}" for i in range(100))
    env = write(tmp_path, "test.txt", lines)
    result = read_file(env, "test.txt", 41, 20)
    (block,) = result.output
    text = block.text
    assert "Line 40\n" not in text and text.startswith("Line 41\n")
    assert text.endswith("Line 60") and "Line 61" not in text
    assert result.structured == text
    assert messages(result) == "40 more lines in file. Use offset=61 to continue."
    assert result.diagnostics[0].code is None and result.details is None


def test_truncates_large_text_by_line_count(tmp_path):
    env = write(tmp_path, "large.txt", "\n".join(f"Line {i + 1}" for i in range(2500)))
    result = read_file(env, "large.txt")
    assert messages(result) == (
        "Showing lines 1-2000 of 2500. Use offset=2001 to continue."
    )
    assert result.diagnostics[0] == ToolDiagnostic(
        "info", messages(result), "truncated"
    )
    truncation = result.details["truncation"]
    assert "content" not in truncation
    assert truncation["truncated"] is True
    assert truncation["truncatedBy"] == "lines"
    assert (truncation["totalLines"], truncation["outputLines"]) == (2500, 2000)


def test_does_not_count_a_trailing_newline_as_an_extra_line_at_the_limit(tmp_path):
    env = write(tmp_path, "exact.txt", "\n".join(["x"] * 2000) + "\n")
    result = read_file(env, "exact.txt")
    assert result.details is None and result.diagnostics == ()


def test_shows_the_start_of_a_line_longer_than_the_byte_limit(tmp_path):
    env = write(tmp_path, "long.txt", "é" * 40_000 + "\nnext\n")
    result = read_file(env, "long.txt")
    # Two-byte characters: the cut lands on a character boundary at or below
    # the limit.
    assert result.output == (TextContent("é" * 25_600),)
    assert result.diagnostics == (
        ToolDiagnostic(
            "warning",
            "Line 1 is 78.1KB, exceeds the 50.0KB limit; showing its first 50.0KB. "
            "Use bash: sed -n '1p' long.txt | tail -c +51201",
            "truncated",
        ),
    )
    truncation = result.details["truncation"]
    assert truncation["firstLineExceedsLimit"] is True
    assert (truncation["outputBytes"], truncation["outputLines"]) == (51_200, 1)
    assert "content" not in truncation


def test_rejects_offsets_beyond_the_file(tmp_path):
    env = write(tmp_path, "short.txt", "one\ntwo\nthree")
    with pytest.raises(
        ReadError, match=r"^Offset 100 is beyond end of file \(3 lines total\)$"
    ):
        read_file(env, "short.txt", 100)


def test_drops_only_a_leading_byte_order_mark(tmp_path):
    env = write(tmp_path, "bom.txt", b"\xef\xbb\xbfone\n\xef\xbb\xbftwo")
    assert read_file(env, "bom.txt").output == (TextContent("one\n\ufefftwo"),)
    assert read_file(env, "bom.txt", 2).output == (TextContent("\ufefftwo"),)


class Wrapped:
    """An environment that delegates to ``env`` and lets a test wrap its
    readers and answer ``exists``."""

    def __init__(self, env, reader=None, exists=None):
        self._env, self._reader, self._exists = env, reader, exists
        self.asked: list[str] = []

    def __getattr__(self, name):
        return getattr(self._env, name)

    def open_binary_reader(self, path, **options):
        opened = self._env.open_binary_reader(path, **options)
        if self._reader is None or not opened.ok:
            return opened
        return Ok(self._reader(opened.value))

    def exists(self, path, **options):
        self.asked.append(path)
        if self._exists is None:
            return self._env.exists(path, **options)
        return Ok(path in self._exists)


class Growing:
    """A reader each of whose reads appends to the file first, as a busy
    writer would."""

    def __init__(self, reader, path: Path, line: bytes = b"more\n"):
        self._reader, self._path, self._line = reader, path, line

    def __getattr__(self, name):
        return getattr(self._reader, name)

    def read(self, offset, length, **options):
        with open(self._path, "ab") as log:
            log.write(self._line)
        return self._reader.read(offset, length, **options)


def test_reads_a_log_that_grows_while_it_is_read(tmp_path):
    env = write(tmp_path, "app.log", "one\ntwo\n")
    growing = Wrapped(env, lambda r: Growing(r, tmp_path / "app.log"))
    result = read_file(growing, "app.log", None, 2)
    assert result.output == (TextContent("one\ntwo"),)


class Changing:
    """A reader whose file looks changed (another size or mtime) in ``info``
    calls listed in ``changed`` (0-based, two per attempt)."""

    def __init__(self, reader, changed, shrink=False):
        self._reader, self._changed, self._shrink = reader, set(changed), shrink
        self.infos = 0

    def __getattr__(self, name):
        return getattr(self._reader, name)

    def info(self, **options):
        found = self._reader.info(**options)
        index, self.infos = self.infos, self.infos + 1
        if index not in self._changed:
            return found
        value: FileInfo = found.value
        size = value.size - 1 if self._shrink else value.size
        return Ok(
            FileInfo(value.name, value.path, value.kind, size, value.mtime_ms + 1)
        )


def test_an_image_that_changes_while_it_is_read_is_read_once_more(tmp_path):
    env = write(tmp_path, "a.png", png(2, 2))
    readers: list[Changing] = []

    def wrap(reader):
        readers.append(Changing(reader, {1}))
        return readers[-1]

    result = read_file(Wrapped(env, wrap), "a.png")
    assert result.output == (
        ImageContent(base64.b64encode(png(2, 2)).decode(), "image/png"),
    )
    assert readers[0].infos == 4


def test_an_image_that_keeps_changing_is_an_error(tmp_path):
    env = write(tmp_path, "a.png", png(2, 2))
    with pytest.raises(ReadError, match=r"^a\.png changed while it was read$"):
        read_file(Wrapped(env, lambda r: Changing(r, {1, 3})), "a.png")


@pytest.mark.parametrize("shrink", [False, True], ids=["touched", "shrunk"])
def test_text_that_changes_other_than_by_growing_is_read_once_more(tmp_path, shrink):
    env = write(tmp_path, "t.txt", "one\ntwo")
    changed = Wrapped(env, lambda r: Changing(r, {1}, shrink))
    assert read_file(changed, "t.txt").output == (TextContent("one\ntwo"),)
    with pytest.raises(ReadError, match=r"^t\.txt changed while it was read$"):
        read_file(Wrapped(env, lambda r: Changing(r, {1, 3}, shrink)), "t.txt")


def test_returns_images_by_content_as_one_image_block(tmp_path):
    data = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAX+XDSwAAAABJRU5ErkJggg=="
    env = write(tmp_path, "image.txt", base64.b64decode(data))
    result = read_file(env, "image.txt")
    assert result.output == (ImageContent(data, "image/png"),)
    assert not result.is_error
    assert messages(result) == "Read image file image.txt [image/png]."


def test_the_image_branch_asks_for_the_model_only_for_an_image(tmp_path):
    env = write(tmp_path, "a.png", png(2, 2))
    write(tmp_path, "t.txt", "text")
    asked: list[str] = []

    def model():
        asked.append("model")
        return ImageModel("text-only")

    read_file(env, "t.txt", model=model)
    assert asked == []
    result = read_file(env, "a.png", model=model)
    assert asked == ["model"]
    assert messages(result) == "Read image file a.png [image/png]."
    assert result.details == {"imageUnsupportedByModel": "text-only"}


def test_a_missing_file_is_the_environments_error(tmp_path):
    env = LocalExecutionEnv(cwd=str(tmp_path))
    with pytest.raises(FileError) as raised:
        read_file(env, "missing.txt")
    assert raised.value.code == "not_found"


# -- path resolution (Pi ``path-utils.ts``) ----------------------------------------


@pytest.mark.parametrize(
    "given", ["@types/a.ts", "a\u00a0b.txt", "\u4f1a\u8b70\u3000x.md"]
)
def test_a_written_path_stays_as_it_is(given):
    env = LocalExecutionEnv(cwd="/w")
    assert resolve_write_tool_path(env, given) == "/w/" + given


SCREENSHOT = "Screenshot 2024-01-01 at 10.00.00 AM.png"


@pytest.mark.parametrize(
    ("given", "on_disk"),
    [
        ("Screenshot 2024-01-01 at 10.00.00 AM.png", SCREENSHOT),
        ("Shot at 9.00.00 pm.png", "Shot at 9.00.00 pm.png"),
        ("Café café.txt", "Café café.txt"),
        ("it's.txt", "it’s.txt"),
        ("café it's.txt", "café it’s.txt"),
    ],
    ids=["am", "pm-lowercase", "nfd", "curly-apostrophe", "nfd-and-apostrophe"],
)
def test_read_paths_try_the_macos_variants_in_order(given, on_disk):
    env = Wrapped(LocalExecutionEnv(cwd="/w"), exists={"/w/" + on_disk})
    assert resolve_read_tool_path(env, given) == ToolPath(on_disk, "/w/" + on_disk)
    assert env.asked[-1] == "/w/" + on_disk
    assert env.asked[0] == "/w/" + given


def test_a_read_path_without_a_variant_on_disk_stays_resolved():
    env = Wrapped(LocalExecutionEnv(cwd="/w"), exists=set())
    given = "caf\u00e9 it's 1.00 AM.txt"
    assert resolve_read_tool_path(env, given) == ToolPath(given, "/w/" + given)
    # Five variants, all different here, each asked once.
    assert len(env.asked) == len(set(env.asked)) == 5


def test_the_read_tool_reads_through_the_variant(tmp_path):
    (tmp_path / SCREENSHOT).write_text("shot")
    env = LocalExecutionEnv(cwd=str(tmp_path))
    assert read_file(env, "Screenshot 2024-01-01 at 10.00.00 AM.png").output == (
        TextContent("shot"),
    )


def test_each_spelling_is_placed_once_the_ones_before_named_nothing():
    """The path as written, its forms, then the plain-space path's."""
    given = "caf\u00e9\u3000it's 1.00 AM.txt"
    env = Wrapped(LocalExecutionEnv(cwd="/w"), exists=set())
    resolve_read_tool_path(env, given)
    assert len(env.asked) == len(set(env.asked)) == 10
    assert env.asked[5] == "/w/" + given.replace("\u3000", " ")
    env = Wrapped(LocalExecutionEnv(cwd="/w"), exists={"/w/" + given})
    assert resolve_read_tool_path(env, given).spelling == given
    assert env.asked == ["/w/" + given]


def test_a_path_with_one_spelling_is_not_asked_about():
    env = Wrapped(LocalExecutionEnv(cwd="/w"), exists=set())
    assert resolve_read_tool_path(env, "plan.md") == ToolPath("plan.md", "/w/plan.md")
    assert env.asked == []


def test_a_failing_look_up_ends_it(tmp_path):
    """A file where a folder was expected: never on to a sibling's file."""
    (tmp_path / "my\u3000dir").write_text("a file")
    (tmp_path / "my dir").mkdir()
    (tmp_path / "my dir" / "f.md").write_text("sibling")
    env = LocalExecutionEnv(cwd=str(tmp_path))
    with pytest.raises(FileError) as raised:
        resolve_read_tool_path(env, "my\u3000dir/f.md")
    assert raised.value.code == "not_directory"


def test_the_name_as_written_wins_over_its_plain_space_sibling(tmp_path):
    (tmp_path / "a\u3000b.md").write_text("real")
    (tmp_path / "a b.md").write_text("sibling")
    env = LocalExecutionEnv(cwd=str(tmp_path))
    assert read_file(env, "a\u3000b.md").output == (TextContent("real"),)
    (tmp_path / "a\u3000b.md").unlink()
    assert read_file(env, "a\u3000b.md").output == (TextContent("sibling"),)


# -- Pi's truncateHeadOf and characterEnd ---------------------------------------------


def test_truncate_head_of_a_prefix_equals_truncate_head_of_the_whole():
    whole = "\n".join("x" * 30 for _ in range(3000))
    prefix = whole[:70_000]
    assert truncate_head_of(prefix, counted_lines(whole), len(whole)) == (
        pi_truncate_head(whole)
    )


def test_truncate_head_of_names_bytes_when_only_a_trailing_newline_exceeds():
    """Pi durable's rule differs from the coding agent's (and native's): a
    text whose lines fit but whose final newline crosses the byte limit was
    truncated by bytes."""
    content = "x" * DEFAULT_MAX_BYTES + "\n"
    ours = pi_truncate_head(content)
    assert ours.truncated and ours.truncated_by == "bytes"
    assert truncate_head(content).truncated_by == "lines"


def test_character_end_finds_the_boundary_at_or_before_the_index():
    data = "aé€".encode()
    assert [character_end(data, i) for i in range(len(data) + 2)] == [
        0,
        1,
        1,
        3,
        3,
        3,
        6,
        7,
    ]


# -- the tool ----------------------------------------------------------------------


def invoke(tool, arguments, env, cancel=None):
    reported: list[tuple[str, str, str | None]] = []

    class Context(ToolContext):
        def report_diagnostic(self, *, severity, message, code=None):
            reported.append((severity, message, code))

    context = Context(Path("/"), cancel_event=cancel)
    object.__setattr__(context, "env", env)
    request = ToolRequest("pipy-tool-1", "read", arguments, "call-1")
    return tool.invoke(request, context), reported


def test_the_tool_declares_pis_schemas_and_description():
    tool = create_read_tool()
    definition = tool.definition
    assert definition.name == "read"
    assert definition.input_schema == READ_SCHEMA
    assert definition.schema_mode == "foreign"
    assert definition.output_schema == READ_STRUCTURED_OUTPUT_SCHEMA
    assert definition.description == (
        "Read the contents of a file. Supports text files and images (jpg, png, gif, "
        "webp). Images are sent as attachments. For text files, output is truncated "
        "to 2000 lines or 50KB (whichever is hit first). Use offset/limit for large "
        "files. When you need the full file, continue with offset until complete."
    )
    assert "webp, bmp)" in create_read_tool(images=object()).definition.description


def test_the_tool_returns_text_structured_output_details_and_diagnostics(tmp_path):
    env = write(tmp_path, "large.txt", "\n".join(f"Line {i + 1}" for i in range(2500)))
    result, reported = invoke(create_read_tool(), {"path": "large.txt"}, env)
    assert not result.is_error
    assert result.output_text.startswith("Line 1\n") and result.blocks == ()
    assert result.structured_content == result.output_text
    assert result.details["truncation"]["outputLines"] == 2000
    assert reported == [
        (
            "info",
            "Showing lines 1-2000 of 2500. Use offset=2001 to continue.",
            "truncated",
        )
    ]


def test_an_empty_file_is_empty_text_without_details(tmp_path):
    env = write(tmp_path, "empty.txt", "")
    result, reported = invoke(create_read_tool(), {"path": "empty.txt"}, env)
    assert (result.output_text, result.structured_content) == ("", "")
    assert result.details is NO_TOOL_DETAILS and reported == []


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (
            {"path": "short.txt", "offset": 9},
            "Offset 9 is beyond end of file (1 lines total)",
        ),
        ({"path": "missing.txt"}, None),
    ],
    ids=["offset", "missing"],
)
def test_a_thrown_read_error_is_an_error_result_with_a_tool_error(
    tmp_path, arguments, message
):
    """Pi's Harness stores a thrown error as an error result without output
    and with a ``tool_error`` diagnostic carrying the error's message."""
    env = write(tmp_path, "short.txt", "x")
    result, reported = invoke(create_read_tool(), arguments, env)
    assert result.is_error and result.output_text == "" and result.blocks == ()
    ((severity, text, code),) = reported
    assert (severity, code) == ("error", "tool_error")
    if message is not None:
        assert text == message
    else:
        assert text != ""


def test_without_an_environment_the_call_is_an_error_result(tmp_path):
    result, reported = invoke(create_read_tool(), {"path": "x"}, None)
    assert result.is_error
    assert reported == [
        ("error", "No execution environment is configured", "tool_error")
    ]


def test_a_cancelled_read_raises_instead_of_answering(tmp_path):
    """Pi rethrows an error once the call is aborted: the call settles
    interrupted, not with an error result."""
    import threading

    env = write(tmp_path, "t.txt", "text")
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(FileError) as raised:
        invoke(create_read_tool(), {"path": "t.txt"}, env, cancel)
    assert raised.value.code == "aborted"


def test_reads_only_a_bounded_part_of_a_large_file(tmp_path):
    """One scan plus the head: a 20 MB file is scanned once and only about
    the first 64 KiB of the selection is read as bytes."""
    data = b"0123456789abcdef\n" * (20 * 1024 * 1024 // 17)
    env = write(tmp_path, "big.txt", data)
    read_bytes: list[int] = []

    class Counting:
        def __init__(self, reader):
            self._reader = reader

        def __getattr__(self, name):
            return getattr(self._reader, name)

        def read(self, offset, length, **options):
            found = self._reader.read(offset, length, **options)
            read_bytes.append(len(found.value))
            return found

    started = time.monotonic()
    result = read_file(Wrapped(env, Counting), "big.txt", 1000)
    assert result.output[0].text.startswith("0123456789abcdef\n")
    assert sum(read_bytes) <= 128 * 1024
    assert time.monotonic() - started < 30
