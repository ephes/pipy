"""The durable edit's diff core (DE33b), Pi durable 1.5.0 ``edit-diff.ts``.

Pin ``f9a26365``, ``packages/durable/src/tools/edit-diff.ts``. Everything
but the unified patch is the coding agent's ``edit-diff.ts`` unchanged, which
``native/tools/edit_diff.py`` already ports (line endings, the BOM, the fuzzy
normalization, ``applyEditsToNormalizedContent`` with its error texts and
``generateDiffString``); this module re-exports those, and
``tests/durable/test_coding_tools_edit.py`` pins them against captures of
Pi durable's own module.

New here is ``generateUnifiedPatch``: jsdiff 8.0.4 ``createTwoFilesPatch``
(``libesm/patch/create.js`` ``structuredPatch`` and ``formatPatch``) with
``context: 4`` and ``FILE_HEADERS_ONLY``, over the same ``diffLines`` port
the display diff uses.
"""

from __future__ import annotations

from dataclasses import dataclass

from pipy_harness.native.tools.edit_diff import (
    Edit,
    EditError,
    apply_edits_to_normalized_content,
    detect_line_ending,
    diff_lines,
    generate_diff_string,
    normalize_for_fuzzy_match,
    normalize_to_lf,
    restore_line_endings,
    split_bom,
)

NO_NEWLINE_AT_END = "\\ No newline at end of file"


@dataclass(slots=True)
class _Hunk:
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    lines: list[str]


def _split_lines(text: str) -> list[str]:
    """jsdiff ``splitLines``: the lines of ``text``, each with its ``\\n``."""

    result = [line + "\n" for line in text.split("\n")]
    if text.endswith("\n"):
        result.pop()
    else:
        result[-1] = result[-1][:-1]
    return result


def _hunks(old_content: str, new_content: str, context: int) -> list[_Hunk]:
    """jsdiff ``structuredPatch``'s ``diffLinesResultToPatch``."""

    parts = [
        (part.added, part.removed, _split_lines(part.value))
        for part in diff_lines(old_content, new_content)
    ]
    # jsdiff appends an empty part to make the cleanup easier.
    parts.append((False, False, []))
    hunks: list[_Hunk] = []
    old_range_start = new_range_start = 0
    current: list[str] = []
    old_line = new_line = 1
    for index, (added, removed, lines) in enumerate(parts):
        if added or removed:
            if not old_range_start:
                old_range_start, new_range_start = old_line, new_line
                if index > 0:
                    previous = parts[index - 1][2]
                    current = (
                        [" " + line for line in previous[-context:]]
                        if context > 0
                        else []
                    )
                    old_range_start -= len(current)
                    new_range_start -= len(current)
            current.extend(("+" if added else "-") + line for line in lines)
            if added:
                new_line += len(lines)
            else:
                old_line += len(lines)
            continue
        if old_range_start:
            if len(lines) <= context * 2 and index < len(parts) - 2:
                current.extend(" " + line for line in lines)
            else:
                size = min(len(lines), context)
                current.extend(" " + line for line in lines[:size])
                hunks.append(
                    _Hunk(
                        old_range_start,
                        old_line - old_range_start + size,
                        new_range_start,
                        new_line - new_range_start + size,
                        current,
                    )
                )
                old_range_start = new_range_start = 0
                current = []
        old_line += len(lines)
        new_line += len(lines)
    for hunk in hunks:
        hunk.lines = _without_newlines(hunk.lines)
    return hunks


def _without_newlines(lines: list[str]) -> list[str]:
    """jsdiff's step 2: drop each line's ``\\n``; a line without one is the
    last of its file and gets ``\\ No newline at end of file`` after it."""

    tidy: list[str] = []
    for line in lines:
        if line.endswith("\n"):
            tidy.append(line[:-1])
        else:
            tidy.extend((line, NO_NEWLINE_AT_END))
    return tidy


def generate_unified_patch(
    path: str, old_content: str, new_content: str, context_lines: int = 4
) -> str:
    """Pi ``generateUnifiedPatch``: a standard unified patch with file
    headers only (no ``Index:`` line, no underline, no header dates)."""

    out = [f"--- {path}", f"+++ {path}"]
    for hunk in _hunks(old_content, new_content, context_lines):
        # Unified diff quirk: an empty range names the line before it.
        old_start = hunk.old_start - 1 if hunk.old_lines == 0 else hunk.old_start
        new_start = hunk.new_start - 1 if hunk.new_lines == 0 else hunk.new_start
        out.append(f"@@ -{old_start},{hunk.old_lines} +{new_start},{hunk.new_lines} @@")
        out.extend(hunk.lines)
    return "\n".join(out) + "\n"


__all__ = [
    "Edit",
    "EditError",
    "apply_edits_to_normalized_content",
    "detect_line_ending",
    "generate_diff_string",
    "generate_unified_patch",
    "normalize_for_fuzzy_match",
    "normalize_to_lf",
    "restore_line_endings",
    "split_bom",
]
