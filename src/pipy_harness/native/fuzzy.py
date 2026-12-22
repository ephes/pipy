"""Pi's fuzzy matching (``packages/tui/src/fuzzy.ts`` at pi-mono ``f2fd9fe4f``).

A query matches when all of its characters appear in the text in order; a
lower score is a better match. The score is the best of the greedy leftmost
alignment and the greedy alignments from every occurrence of the query's
anchor (its leading run of letters or digits, else the whole query), so a
query is not ranked by a scattered match over an earlier, unrelated part of
the text ("opus" in ``openrouter openrouter/anthropic/claude-opus``, "opus55"
in ``anthropic anthropic/claude-opus-5-5``). ``fuzzyFilter``'s ``getPenalty``
belongs to Pi's model ranking and is not ported.

The port is literal, including JavaScript's string model: indices, lengths and
the ``i * 0.1`` position penalty count UTF-16 code units, the query is walked
by code point, ``\\s`` and ``trim()`` use the ECMAScript whitespace set, and
the score is built with the same float operations in the same order, so
``tests/test_native_fuzzy.py`` can compare results with Pi's own code run by
Node.
"""

from __future__ import annotations

import re
import sys
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")

# ECMAScript WhiteSpace + LineTerminator: what `\s` and `String.prototype.trim`
# accept. Python's `str.isspace` differs (it adds U+001C-U+001F and U+0085
# and drops U+FEFF).
JS_WHITESPACE = frozenset(
    "\t\n\v\f\r       　﻿" + "".join(chr(code) for code in range(0x2000, 0x200B))
)
_JS_WHITESPACE_CLASS = "".join(sorted(re.escape(ch) for ch in JS_WHITESPACE))
_BOUNDARY_UNITS = frozenset(ord(ch) for ch in JS_WHITESPACE | set("-_./:"))
_TOKEN_SPLIT = re.compile(f"[{_JS_WHITESPACE_CLASS}/]+")
_ANCHOR = re.compile(r"[a-z]{2,}|[0-9]{2,}")
_ALPHA_NUMERIC = re.compile(r"([a-z]+)([0-9]+)")
_NUMERIC_ALPHA = re.compile(r"([0-9]+)([a-z]+)")
# The byte order of ``utf16_units(...).tobytes()``.
_CODEC = f"utf-16-{sys.byteorder[0]}e"


@dataclass(frozen=True, slots=True)
class FuzzyMatch:
    matches: bool
    score: float


def js_trim(text: str) -> str:
    """``String.prototype.trim``: strip the ECMAScript whitespace set."""

    start = 0
    end = len(text)
    while start < end and text[start] in JS_WHITESPACE:
        start += 1
    while end > start and text[end - 1] in JS_WHITESPACE:
        end -= 1
    return text[start:end]


def js_whitespace_split(text: str) -> list[str]:
    """``text.split(/\\s+/)`` with the ECMAScript whitespace set."""

    return re.split(f"[{_JS_WHITESPACE_CLASS}]+", text)


def utf16_units(text: str) -> array[int]:
    """The UTF-16 code units of ``text`` (lone surrogates kept as units)."""

    units = array("H")
    units.frombytes(text.encode("utf-16-le", "surrogatepass"))
    if sys.byteorder == "big":  # pragma: no cover - little-endian hosts only
        units.byteswap()
    return units


def _utf16(text: str) -> bytes:
    return utf16_units(text).tobytes()


def _index_of(haystack: bytes, needle: bytes, start: int) -> int:
    """``String.prototype.indexOf`` of non-empty UTF-16 text from unit ``start``."""

    position = 2 * start
    while True:
        found = haystack.find(needle, position)
        if found == -1:
            return -1
        if found % 2 == 0:
            return found // 2
        position = found + 1


def _score_positions(text: array[int], positions: Sequence[int]) -> float:
    score: float = 0
    last_match_index = -1
    consecutive_matches = 0

    for i in positions:
        # Reward consecutive matches
        if last_match_index == i - 1:
            consecutive_matches += 1
            score -= consecutive_matches * 5
        else:
            consecutive_matches = 0
            # Penalize gaps
            if last_match_index >= 0:
                score += (i - last_match_index - 1) * 2

        # Reward word boundary matches
        if i == 0 or text[i - 1] in _BOUNDARY_UNITS:
            score -= 10

        # Slight penalty for later matches
        score += i * 0.1

        last_match_index = i

    return score


def _align_from(chars: Sequence[bytes], text: bytes, start: int) -> list[int] | None:
    """Greedy alignment from ``start``: each query character at its first
    occurrence after the previous one, or ``None`` when one is missing."""

    positions: list[int] = []
    following = start
    for char in chars:
        i = _index_of(text, char, following)
        if i == -1:
            return None
        positions.append(i)
        following = i + 1
    return positions


def _match_query(query: str, text: str) -> FuzzyMatch:
    if not query:
        return FuzzyMatch(True, 0)
    query_bytes = _utf16(query)
    text_units = utf16_units(text)
    text_bytes = text_units.tobytes()
    if len(query_bytes) > len(text_bytes):
        return FuzzyMatch(False, 0)

    # JavaScript walks a string by code point; decoding joins a surrogate
    # pair that the Python string holds as two characters.
    chars = [_utf16(char) for char in query_bytes.decode(_CODEC, "surrogatepass")]
    positions = _align_from(chars, text_bytes, 0)
    if positions is None:
        return FuzzyMatch(False, 0)

    score = _score_positions(text_units, positions)

    # The greedy alignment can scatter the query over an earlier, unrelated
    # part of the text: also align from every occurrence of the anchor and
    # keep the best score. Every contiguous occurrence of the query starts
    # with the anchor, so it is among these alignments.
    leading = _ANCHOR.match(query)
    anchor = query_bytes if leading is None else _utf16(leading[0])
    start = _index_of(text_bytes, anchor, positions[0] + 1)
    while start != -1:
        aligned = _align_from(chars, text_bytes, start)
        if aligned is None:
            break
        score = min(score, _score_positions(text_units, aligned))
        start = _index_of(text_bytes, anchor, start + 1)

    if query_bytes == text_bytes:
        score -= 100

    return FuzzyMatch(True, score)


def fuzzy_match(query: str, text: str) -> FuzzyMatch:
    """Pi ``fuzzyMatch``: all query characters in order, lower score better."""

    query_lower = query.lower()
    text_lower = text.lower()

    primary = _match_query(query_lower, text_lower)

    # Also try the swapped query when the query matches: in a long text it
    # nearly always matches somewhere, e.g. "55opus" takes 5, 5 from
    # "sonnet-5-5" and o, p, u, s from the words after it.
    parts = _ALPHA_NUMERIC.fullmatch(query_lower) or _NUMERIC_ALPHA.fullmatch(
        query_lower
    )
    if parts is None:
        return primary

    swapped = _match_query(parts[2] + parts[1], text_lower)
    if not swapped.matches:
        return primary

    swapped_score = swapped.score + 5
    if primary.matches and primary.score <= swapped_score:
        return primary
    return FuzzyMatch(True, swapped_score)


def fuzzy_filter(
    items: Sequence[T], query: str, get_text: Callable[[T], str]
) -> list[T]:
    """Pi ``fuzzyFilter``: keep items matching every token, best first.

    Tokens are separated by whitespace or ``/``. A blank query keeps every
    item in its order; the sort is stable, like ``Array.prototype.sort``.
    """

    if not js_trim(query):
        return list(items)

    tokens = [token for token in _TOKEN_SPLIT.split(js_trim(query)) if token]
    if not tokens:
        return list(items)

    results: list[tuple[T, float]] = []
    for item in items:
        text = get_text(item)
        total_score: float = 0
        all_match = True
        for token in tokens:
            match = fuzzy_match(token, text)
            if match.matches:
                total_score += match.score
            else:
                all_match = False
                break
        if all_match:
            results.append((item, total_score))

    results.sort(key=lambda result: result[1])
    return [item for item, _score in results]


__all__ = [
    "JS_WHITESPACE",
    "FuzzyMatch",
    "fuzzy_filter",
    "fuzzy_match",
    "js_trim",
    "js_whitespace_split",
    "utf16_units",
]
