"""Pi durable's head truncation of a known prefix (DE33c).

Ported from Pi durable 1.5.0 ``src/truncate.ts`` ``truncateHeadOf`` (pin
``f9a26365``) and ``characterEnd`` of ``@earendil-works/chord/output``.
``truncate_head_of`` bounds a text known only by a prefix and its totals,
so ``read`` decodes just the head of a large selection. Its result is
native's ``TruncationResult``; one rule differs from native's
``truncate_head`` (the coding agent's): when no line break was cut for
bytes, the line limit counts only if lines were left out, so a text whose
lines fit but whose final newline crosses the byte limit was truncated by
``bytes``.
"""

from __future__ import annotations

from typing import Any, Literal

from pipy_harness.native.tools.truncate import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_LINES,
    TruncationResult,
)


def _utf8_length(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def _counted_lines(content: str) -> list[str]:
    if content == "":
        return []
    lines = content.split("\n")
    if content.endswith("\n"):
        lines.pop()
    return lines


def truncate_head_of(
    prefix: str,
    total_lines: int,
    total_bytes: int,
    *,
    max_lines: int = DEFAULT_MAX_LINES,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> TruncationResult:
    """Pi ``truncateHeadOf``: ``truncateHead`` of a text known by ``prefix``
    and its totals (lines counted without a trailing newline). The prefix
    must be the whole text, longer than ``max_bytes + 1`` UTF-8 bytes, or
    hold at least ``max_lines`` newlines."""

    lines = _counted_lines(prefix)

    def result(
        content: str,
        truncated: bool,
        by: Literal["lines", "bytes"] | None,
        output_lines: int,
        output_bytes: int,
        first_exceeds: bool = False,
    ) -> TruncationResult:
        return TruncationResult(
            content=content,
            truncated=truncated,
            truncated_by=by,
            total_lines=total_lines,
            total_bytes=total_bytes,
            output_lines=output_lines,
            output_bytes=output_bytes,
            last_line_partial=False,
            first_line_exceeds_limit=first_exceeds,
            max_lines=max_lines,
            max_bytes=max_bytes,
        )

    if total_lines <= max_lines and total_bytes <= max_bytes:
        return result(prefix, False, None, total_lines, total_bytes)
    if _utf8_length(lines[0] if lines else "") > max_bytes:
        return result("", True, "bytes", 0, 0, True)
    kept: list[str] = []
    kept_bytes = 0
    by: Literal["lines", "bytes"] | None = None
    for index, line in enumerate(lines[:max_lines]):
        size = _utf8_length(line) + (1 if index > 0 else 0)
        if kept_bytes + size > max_bytes:
            by = "bytes"
            break
        kept.append(line)
        kept_bytes += size
    # Without a byte break, only omitted lines prove the line limit was
    # reached; otherwise a trailing newline exceeded the bytes.
    if by is None:
        by = "lines" if len(kept) < total_lines else "bytes"
    content = "\n".join(kept)
    return result(content, True, by, len(kept), _utf8_length(content))


def truncation_details(truncation: TruncationResult, **override: Any) -> dict[str, Any]:
    """Pi's ``Omit<TruncationResult, "content">`` in camelCase, with
    ``override`` (camelCase keys) laid over it."""

    value = truncation.to_details()
    del value["content"]
    value.update(override)
    return value


def character_end(data: bytes, index: int) -> int:
    """The last UTF-8 character boundary at or before ``index``."""

    end = index
    while end > 0 and end < len(data) and data[end] & 0xC0 == 0x80:
        end -= 1
    return end


__all__ = ["character_end", "truncate_head_of", "truncation_details"]
