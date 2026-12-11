"""A durable codemode call's result as the model reads it (DE37c).

Pi durable 1.5.0 (pin ``f9a26365``) ``codemode/output.ts``
(``formatResult``, ``formatItems``, ``joinAdjacentText``, ``truncate``,
``saveImages``, ``formatError``) and the output parts of
``codemode/codemode.ts`` (``complete``, ``outputFiles``, ``outputDir``):

- **The layout.** A header ("Script completed" or "Script failed", the
  wall time, "Output:") as its own text block, then the script's text items
  (``==> text N/M <==`` when there are several), its console output in one
  ``<console_output>`` block, on failure "Script error:" with the error and
  the calls already made, and a note when ``models.generateImages()``
  images were never shown; adjacent texts joined. Native scripts return no
  value (a Python script is executed, not evaluated), so there is no value
  item. The coding agent's layout (``codemode/result.py``) supplies the
  item helpers and is not changed.
- **The cut over the native bound (DE37 decision 9).** The tool keeps the
  native output bound (50 KiB, 2000 lines). Text past ``P = min(
  max_output_tokens * 4, max_bytes / 4)`` UTF-16 units or ``2 * (max_lines
  - 100) / 2`` lines is cut to its head and tail, each at most ``min(P //
  2, (max_bytes - F) // 6)`` units and ``min((max_lines - 100) // 2,
  (max_lines - L) // 2)`` lines, where ``F`` and ``L`` bound the bytes and
  lines of the fixed parts (header, image labels, the cut warning, the
  full-output line, the "more images" line), each with its separator. A cut
  never splits a character. The whole body is written to ``output.txt``.
- **Images (decision 11).** Each image is written to ``image-<n>.<ext>``
  (an image shown twice is written once) and shown after a one-line label;
  at most 16 are shown, the rest are counted in one line. Images are
  written before the text is cut: their labels are fixed parts the budgets
  count (Pi writes ``output.txt`` first; names and contents are the same).
- **Fixed parts are one line.** A writer's error inside one has its lone
  surrogates repaired, its control characters turned into spaces and is cut
  to 200 units; paths are never cut, and only an output directory whose
  path is at most 512 UTF-8 bytes without control characters is used
  (decision 10).

:func:`output_files` is Pi's ``outputFiles``: the attempt's first write
resolves the output directory once (the recorded ``outputDir`` of
``pi.codemode.run``, else a new ``pi-codemode-`` temp directory recorded
before any file is written), and every file has a fixed name, so a rerun
overwrites the same paths. See ``docs/specs/2026-12-08-durable-de37-slices.md``.
"""

from __future__ import annotations

import base64
import binascii
import math
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pipy_harness.native.codemode.outcome import (
    ScriptImage,
    ScriptOutcome,
    ToolCallRecord,
)
from pipy_harness.native.codemode.result import (
    error_text,
    format_output,
    join_adjacent_text,
)

from .codemode_docs import RUN_DOC
from .env.results import Err
from .env.types import ExecutionEnv
from .tool_progress_values import OUTPUT_BYTES, OUTPUT_LINES

Tree = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Limits:
    """Pi's ``Limits``: the tool's output limits the result stays inside."""

    max_bytes: int
    max_lines: int


# The durable codemode registration declares no ``OutputLimits``: the
# native bound applies (decision 9).
NATIVE_LIMITS = Limits(OUTPUT_BYTES, OUTPUT_LINES)
# Pi ``LINE_MARGIN``: lines of the result besides the script's text.
LINE_MARGIN = 100
CHARS_PER_TOKEN = 4
# At most this many images are shown with their labels (decision 11).
SHOWN_IMAGES = 16
# A writer's error inside a fixed part is cut to this many UTF-16 units.
ERROR_UNITS = 200
# An output directory path longer than this (UTF-8 bytes) is not used.
OUTPUT_DIR_BYTES = 512
OUTPUT_DIR_PREFIX = "pi-codemode-"
NO_ENV = "no execution environment"
UNUSABLE_DIR = "output directory path is not usable"

IMAGE_EXTENSIONS: Mapping[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
}

# Line breaks and other control characters (C0, DEL, C1, U+2028, U+2029).
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f  ]")
_SURROGATE = re.compile("[\ud800-\udfff]")


@dataclass(frozen=True, slots=True)
class Written:
    """What a write gave: the file's path, or why it was not written."""

    path: str | None = None
    error: str | None = None


OutputFile = Callable[[str, "str | bytes"], Written]


@dataclass(frozen=True, slots=True)
class Formatted:
    """The stored result's content blocks (``{"type": "text", "text"}``
    and ``{"type": "image", "data", "mimeType"}``) and the path of the
    whole body when it was cut and written."""

    content: list[Tree]
    full_output_path: str | None = None


# -- lengths -------------------------------------------------------------------------


def units(text: str) -> int:
    """Pi's ``length``: UTF-16 code units (an astral character counts twice)."""

    return len(text) + sum(1 for char in text if ord(char) > 0xFFFF)


def _utf8(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def _lines(text: str) -> int:
    """Lines as the native bound counts them (a final newline ends one)."""

    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _head(text: str, budget: int) -> str:
    """The longest start of ``text`` within ``budget`` units; a character
    that would be split is left out (decision 9)."""

    used = end = 0
    for char in text[: max(budget, 0)]:
        width = 2 if ord(char) > 0xFFFF else 1
        if used + width > budget:
            break
        used += width
        end += 1
    return text[:end]


def _tail(text: str, budget: int) -> str:
    """The longest end of ``text`` within ``budget`` units, never starting
    inside a character."""

    if budget <= 0:
        return ""
    used = start = 0
    for char in reversed(text[-budget:]):
        width = 2 if ord(char) > 0xFFFF else 1
        if used + width > budget:
            break
        used += width
        start += 1
    return text[len(text) - start :]


def one_line(text: str) -> str:
    """An error inside a fixed part: lone surrogates repaired, line breaks
    and other control characters as spaces, cut to 200 units with ``...``."""

    text = _SURROGATE.sub("�", text)
    text = _CONTROL.sub(" ", text)
    if units(text) > ERROR_UNITS:
        text = _head(text, ERROR_UNITS - 3) + "..."
    return text


def usable_dir(path: object) -> bool:
    """Whether an output directory's path can be shown whole in one line
    (decision 10): a string of at most 512 UTF-8 bytes without control
    characters that encodes as strict UTF-8."""

    if type(path) is not str or not path or _CONTROL.search(path):
        return False
    try:
        return len(path.encode("utf-8")) <= OUTPUT_DIR_BYTES
    except UnicodeEncodeError:
        return False


def wall_time(wall_ms: int) -> str:
    """JavaScript's ``(wallMs / 1000).toFixed(1)``: the exact binary value
    rounded half up, away from zero (``-0.0`` for a small negative one)."""

    return str(Decimal(wall_ms / 1000).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


# -- the layout ------------------------------------------------------------------------


def _note(generated: int) -> str:
    plural = "" if generated == 1 else "s"
    return (
        f"Note: models.generateImages() returned {generated} image{plural} that "
        "the script did not show. Show each image block of result.output with "
        "image(block)."
    )


@dataclass(slots=True)
class _Images:
    """Each image's label, by its data, and the "more images" line."""

    labels: dict[str, str]
    saved: dict[str, bool]
    shown: int
    more: str | None


def _save_images(
    images: Sequence[ScriptImage], write: OutputFile, directory: Callable[[], str]
) -> _Images:
    """Pi ``saveImages``: each distinct image written once, numbered in
    order of first appearance; the first 16 shown, the rest counted."""

    labels: dict[str, str] = {}
    saved: dict[str, bool] = {}
    for image in images:
        if image.data in labels:
            continue
        try:
            data = base64.b64decode(image.data, validate=False)
        except (binascii.Error, ValueError):
            data = b""
        kind = f"{image.mime_type}, {len(data)} bytes"
        name = f"image-{len(labels) + 1}{IMAGE_EXTENSIONS.get(image.mime_type, '.bin')}"
        written = write(name, data)
        saved[image.data] = written.path is not None
        labels[image.data] = (
            f"[Image saved to {written.path} ({kind})]"
            if written.path is not None
            else f"[Image ({kind}) could not be saved: {one_line(written.error or '')}]"
        )
    hidden = images[SHOWN_IMAGES:]
    more = None
    if hidden:
        ok = sum(1 for image in hidden if saved[image.data])
        where = f" to {directory()}" if ok else ""
        more = (
            f"[{len(hidden)} more images: {ok} saved{where}, "
            f"{len(hidden) - ok} could not be saved]"
        )
    return _Images(labels, saved, min(len(images), SHOWN_IMAGES), more)


def _place_images(items: Sequence[str | ScriptImage], images: _Images) -> list[Any]:
    """Each shown image after its label; the "more images" line in place of
    the first image past the 16th, the others dropped."""

    placed: list[Any] = []
    seen = 0
    for item in items:
        if not isinstance(item, ScriptImage):
            placed.append(item)
            continue
        seen += 1
        if seen <= SHOWN_IMAGES:
            placed += [images.labels[item.data], item]
        elif seen == SHOWN_IMAGES + 1 and images.more is not None:
            placed.append(images.more)
    return placed


def _fixed(parts: Sequence[str]) -> tuple[int, int]:
    """``F`` and ``L``: the UTF-8 bytes and lines the fixed parts can take
    in the final text, each with one separator before and after it."""

    return (
        sum(_utf8(part) + 2 for part in parts),
        sum(_lines(part) + 2 for part in parts),
    )


def _budgets(
    max_output_tokens: int, limits: Limits, fixed: Sequence[str]
) -> tuple[int, int]:
    """The head's (and the tail's) unit and line budgets (decision 9)."""

    fixed_bytes, fixed_lines = _fixed(fixed)
    tokens = min(max_output_tokens * CHARS_PER_TOKEN, limits.max_bytes // 4)
    unit_budget = max(0, min(tokens // 2, (limits.max_bytes - fixed_bytes) // 6))
    line_budget = max(
        0,
        min(
            (limits.max_lines - LINE_MARGIN) // 2,
            (limits.max_lines - fixed_lines) // 2,
        ),
    )
    return unit_budget, line_budget


def _warning(combined: str, head: str, tail: str) -> str:
    total = units(combined)
    removed = total - units(head) - units(tail)
    return (
        "Warning: truncated output (original token count: "
        f"{math.ceil(total / CHARS_PER_TOKEN)})\n"
        f"Total output lines: {len(combined.split(chr(10)))}\n\n"
        f"{head}…{math.ceil(removed / CHARS_PER_TOKEN)} tokens truncated…{tail}"
    )


def _spilled(written: Written) -> str:
    if written.path is not None:
        return f"\n\n[Full output: {written.path} (read with offset/limit)]"
    return f"\n\n[Could not save the full output: {one_line(written.error or '')}]"


def _blocks(items: Sequence[Any]) -> list[Tree]:
    content: list[Tree] = []
    for item in join_adjacent_text(items):
        if isinstance(item, ScriptImage):
            content.append(
                {"type": "image", "data": item.data, "mimeType": item.mime_type}
            )
        else:
            content.append({"type": "text", "text": str(item)})
    return content


def format_result(
    outcome: ScriptOutcome,
    *,
    generated_images: int,
    wall_ms: int,
    max_output_tokens: int,
    calls: Sequence[ToolCallRecord],
    limits: Limits = NATIVE_LIMITS,
    write: OutputFile,
) -> Formatted:
    """Pi ``formatResult``: the result's content blocks, the header first,
    and the path of the whole body when it was cut and written. ``calls``
    are the script's tool calls (``name`` and ``status``) for a failure's
    summary; ``generated_images`` counts the images the script's
    ``models.generate_images()`` calls returned (DE38b6)."""

    items: list[Any] = format_output(outcome.output)
    if outcome.error is not None:
        items.append(f"Script error:\n{error_text(outcome.error, calls)}")
    if generated_images > 0 and not any(isinstance(i, ScriptImage) for i in items):
        items.append(_note(generated_images))
    # Lone surrogates have no UTF-8 form: the preview and the spill hold
    # the same valid text (review round 1).
    items = [
        item if isinstance(item, ScriptImage) else _SURROGATE.sub("\ufffd", item)
        for item in items
    ]
    joined = join_adjacent_text(items)
    texts = [str(item) for item in joined if not isinstance(item, ScriptImage)]
    images = [item for item in joined if isinstance(item, ScriptImage)]
    status = "Script completed" if outcome.ok else "Script failed"
    header = f"{status}\nWall time {wall_time(wall_ms)} seconds\nOutput:\n"
    directory = _Directory(write)
    saved = _save_images(images, directory.write, directory.path)
    fixed = [header, *(saved.labels[i.data] for i in images[:SHOWN_IMAGES])]
    if saved.more is not None:
        fixed.append(saved.more)
    combined = "\n".join(texts)
    unit_budget, line_budget = _budgets(max_output_tokens, limits, fixed)
    if not texts or (
        units(combined) <= 2 * unit_budget
        and len(combined.split("\n")) <= 2 * line_budget
    ):
        body = _place_images(joined, saved)
        return Formatted([{"type": "text", "text": header}, *_blocks(body)])
    written = directory.write("output.txt", combined)
    spilled = _spilled(written)
    # The warning with an empty head and tail and the largest count of
    # removed tokens bounds the warning of the cut.
    bound = _warning(combined, "", "")
    unit_budget, line_budget = _budgets(
        max_output_tokens, limits, [*fixed, bound, spilled]
    )
    head = "\n".join(_head(combined, unit_budget).split("\n")[:line_budget])
    tail_lines = _tail(combined, unit_budget).split("\n")
    # ``[-0:]`` would keep every line (review round 1).
    tail = "\n".join(tail_lines[-line_budget:] if line_budget else [])
    text = _warning(combined, head, tail) + spilled
    body = _place_images([text, *images], saved)
    return Formatted(
        [{"type": "text", "text": header}, *_blocks(body)],
        written.path,
    )


class _Directory:
    """A writer that remembers the directory its first successful write
    used, for the "more images" line."""

    def __init__(self, write: OutputFile) -> None:
        self._write = write
        self._path = ""

    def write(self, name: str, data: str | bytes) -> Written:
        written = self._write(name, data)
        if written.path is not None and not self._path:
            self._path = written.path.rsplit("/", 1)[0]
        return written

    def path(self) -> str:
        return self._path


# -- output files ----------------------------------------------------------------------


def output_files(
    env: ExecutionEnv | None,
    commit: Callable[[Callable[[Any], Any]], Any],
    cancel: threading.Event | None = None,
) -> OutputFile:
    """Pi ``outputFiles``: writes each file under its fixed name into the
    run's output directory, resolved by the first write of the attempt and
    kept, failure included, for its later writes (decision 10). Blocking:
    ``commit`` is the call's blocking task commit."""

    resolved: list[Written] = []

    def directory() -> Written:
        if not resolved:
            resolved.append(_output_dir(env, commit, cancel))
        return resolved[0]

    def write(name: str, data: str | bytes) -> Written:
        if env is None:
            return Written(error=NO_ENV)
        try:
            found = directory()
            if found.path is None:
                return found
            path = f"{found.path}/{name}"
            done = env.write_file(path, data, cancel=cancel)
            if isinstance(done, Err):
                return Written(error=str(done.error.message))
            return Written(path=path)
        except Exception as error:  # noqa: BLE001 - a failed write is part of the text
            return Written(error=str(error) or type(error).__name__)

    return write


def _output_dir(
    env: ExecutionEnv | None,
    commit: Callable[[Callable[[Any], Any]], Any],
    cancel: threading.Event | None,
) -> Written:
    """Pi ``outputDir``: the recorded directory, else a new temp directory,
    recorded before any file is written unless another attempt recorded
    one first (which wins). An unusable path is neither recorded nor used."""

    assert env is not None
    try:

        async def read(tx: Any) -> Any:
            return (await tx.doc(RUN_DOC)).snapshot().thaw().get("outputDir")

        recorded = commit(read)
        if recorded is not None:
            return Written(path=str(recorded))
        created = env.create_temp_dir(OUTPUT_DIR_PREFIX, cancel=cancel)
        if isinstance(created, Err):
            return Written(error=str(created.error.message))
        if not usable_dir(created.value):
            return Written(error=UNUSABLE_DIR)

        async def record(tx: Any) -> Any:
            run = await tx.doc(RUN_DOC)
            if "outputDir" not in run:
                run["outputDir"] = created.value
            return run.snapshot().thaw()["outputDir"]

        return Written(path=str(commit(record)))
    except Exception as error:  # noqa: BLE001 - a failed write is part of the text
        return Written(error=str(error) or type(error).__name__)


__all__ = [
    "IMAGE_EXTENSIONS",
    "NATIVE_LIMITS",
    "NO_ENV",
    "SHOWN_IMAGES",
    "UNUSABLE_DIR",
    "Formatted",
    "Limits",
    "OutputFile",
    "Written",
    "format_result",
    "one_line",
    "output_files",
    "units",
    "usable_dir",
    "wall_time",
]
