"""BM25 tool search for ``tool_search`` and code mode's ``searchTools()``
(DE34a, Pi durable 1.5.0 ``search.ts``).

Pi durable keeps its own copy of the coding agent's ranking, and so does
the durable package: the ordinary loop's ``native/tool_search.py`` ports the
coding agent at pi-mono ``a447ba11`` and is not changed. Release 1.5 ranks
with the tool name and the namespace text as fields of their own and
tokenizes words of any script (bridge U54).

Pi segments words with ``Intl.Segmenter``; Python has no ICU dictionaries,
so text in scripts written without spaces (Han, Hiragana, Katakana, Thai,
Lao, Khmer, Myanmar) becomes overlapping character bigrams instead of
dictionary words. Every other text gives Pi's terms. See
``docs/specs/2026-12-08-durable-de34-slices.md`` (decision 3).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

__all__ = ["SearchDocument", "js_trim", "rank_documents", "tokenize"]


@dataclass(frozen=True, slots=True)
class SearchDocument:
    """A tool as the ranker sees it (Pi ``SearchDocument``).

    ``text`` is the description and the parameters' names and descriptions,
    not the name, which the ranker reads from ``name``; ``namespace_text``
    is the name, description and instructions of the tool's namespace.
    """

    name: str
    text: str
    namespace_text: str | None = None


K1 = 1.2
B = 0.75
# A query term in the name counts this many times its IDF; the text part of
# a term is at most ``K1 + 1`` times, so a name match beats any number of
# mentions in the text.
NAME_WEIGHT = 3
# A query term in the namespace text; every tool of the namespace shares it.
NAMESPACE_WEIGHT = 0.5


@dataclass(frozen=True, slots=True)
class _Indexed:
    name: str
    name_terms: frozenset[str]
    # Terms of the name after its last ``__``, the part models say.
    local_name_terms: tuple[str, ...]
    text_counts: dict[str, int]
    text_length: int
    namespace_terms: frozenset[str]


def _index(document: SearchDocument) -> _Indexed:
    counts: dict[str, int] = {}
    for term in tokenize(document.text):
        counts[term] = counts.get(term, 0) + 1
    local = document.name.split("__")[-1]
    return _Indexed(
        name=document.name,
        name_terms=frozenset(tokenize(document.name)),
        local_name_terms=tuple(dict.fromkeys(tokenize(local))),
        text_counts=counts,
        text_length=sum(counts.values()),
        namespace_terms=frozenset(tokenize(document.namespace_text or "")),
    )


def rank_documents(
    query: str, documents: Sequence[SearchDocument], limit: int
) -> list[str]:
    """The names of the best matches, best first (Pi ``rankDocuments``).

    Okapi BM25 over ``text``, with the name and the namespace as separate
    fields. A query that is exactly a tool's name, or its name after a
    ``__``, ranks that tool first; then a tool matching more of the query's
    terms ranks above one matching fewer, whatever their scores; then the
    score. A tool whose whole local name is in the query gets a bonus worth
    one more match of every query term. Ties keep document order.
    """

    query_terms = list(dict.fromkeys(tokenize(query)))
    if not query_terms or not documents or limit <= 0:
        return []
    indexed = [_index(document) for document in documents]
    average = sum(d.text_length for d in indexed) / len(indexed) or 1
    idf: dict[str, float] = {}
    for term in query_terms:
        frequency = sum(
            1
            for d in indexed
            if term in d.name_terms
            or term in d.text_counts
            or term in d.namespace_terms
        )
        idf[term] = math.log(1 + (len(indexed) - frequency + 0.5) / (frequency + 0.5))
    full_name_bonus = 0.0
    for value in idf.values():
        full_name_bonus += value
    exact_query = _normalize_name(query)
    matches: list[tuple[str, float, int, bool]] = []
    for d in indexed:
        norm = K1 * (1 - B + (B * d.text_length) / average)
        score = 0.0
        covered = 0
        for term in query_terms:
            count = d.text_counts.get(term, 0)
            weight = (
                (NAME_WEIGHT if term in d.name_terms else 0)
                + (NAMESPACE_WEIGHT if term in d.namespace_terms else 0)
                + (count * (K1 + 1)) / (count + norm)
            )
            if weight > 0:
                covered += 1
            score += idf[term] * weight
        if score == 0:
            continue
        local = d.local_name_terms
        if local and all(term in idf for term in local):
            score += full_name_bonus
        exact = _is_exact_name_query(exact_query, d.name)
        matches.append((d.name, score, covered, exact))
    # Stable, as Array.prototype.sort: ties keep document order.
    matches.sort(key=lambda match: (-match[3], -match[2], -match[1]))
    return [match[0] for match in matches[:limit]]


_STOP_WORDS = frozenset(
    (
        "a an and are as at be by for from in is it of on or that the this to with"
    ).split()
)
_LOWER_THEN_UPPER = re.compile(r"([a-z0-9])([A-Z])")
_ACRONYM_THEN_WORD = re.compile(r"([A-Z]+)([A-Z][a-z])")
_ASCII_WORDS = re.compile(r"[a-z0-9 ]*")
_ASCII_WORD = re.compile(r"[a-z0-9]+")
_ES_PLURAL = re.compile(r"(ches|shes|sses|xes|zes)$")

# Scripts written without spaces, by code-point block. A Katakana run stays
# one word (UAX #29 WB13); runs of the others become bigrams.
_KATAKANA = ((0x30A0, 0x30FF), (0x31F0, 0x31FF), (0xFF66, 0xFF9F))
# The unspaced scripts of South-East Asia, which ``ー`` does not follow.
_SOUTHEAST_ASIAN = (
    (0x0E00, 0x0E7F),  # Thai
    (0x0E80, 0x0EFF),  # Lao
    (0x1000, 0x109F),  # Myanmar
    (0x1780, 0x17FF),  # Khmer
    (0x19E0, 0x19FF),  # Khmer symbols
    (0xA9E0, 0xA9FF),  # Myanmar extended B
    (0xAA60, 0xAA7F),  # Myanmar extended A
)
_UNSPACED = (
    *_KATAKANA,
    *_SOUTHEAST_ASIAN,
    (0x3005, 0x3005),  # 々
    (0x3007, 0x3007),  # 〇
    (0x3021, 0x3029),  # Hangzhou numerals
    (0x3038, 0x303B),
    (0x3040, 0x309F),  # Hiragana
    (0x3400, 0x4DBF),  # CJK extension A
    (0x4E00, 0x9FFF),  # CJK unified ideographs
    (0xF900, 0xFAFF),  # CJK compatibility ideographs
    (0x1B000, 0x1B16F),  # Kana supplement and extended
    (0x20000, 0x323AF),  # CJK extensions B to H
    (0x2F800, 0x2FA1F),  # CJK compatibility supplement
)


# Katakana-block marks that also follow Hiragana and Han: the prolonged
# sound mark (full and half width) and the Katakana iteration marks.
_RUN_MARKS = frozenset("ーｰヽヾ")


def _in(blocks: Iterable[tuple[int, int]], char: str) -> bool:
    code = ord(char)
    return any(low <= code <= high for low, high in blocks)


def _stem(term: str) -> str:
    """Naive singular form, so ``issues`` matches ``issue``."""

    if len(term) > 4 and term.endswith("ies"):
        return f"{term[:-3]}y"
    if len(term) > 4 and _ES_PLURAL.search(term):
        return term[:-2]
    if len(term) > 3 and term.endswith("s") and not term.endswith("ss"):
        return term[:-1]
    return term


def _is_term_char(char: str) -> bool:
    return unicodedata.category(char)[0] in "LMN"


def tokenize(text: str) -> list[str]:
    """Words of any script, identifier boundaries split, English stop words
    dropped and English plurals folded (Pi ``tokenize``)."""

    normalized = unicodedata.normalize("NFC", text)
    normalized = _LOWER_THEN_UPPER.sub(r"\1 \2", normalized)
    normalized = _ACRONYM_THEN_WORD.sub(r"\1 \2", normalized).lower()
    normalized = "".join(c if _is_term_char(c) else " " for c in normalized)
    if _ASCII_WORDS.fullmatch(normalized):
        words: Iterable[str] = normalized.split(" ")
    else:
        words = (word for chunk in normalized.split(" ") for word in _segment(chunk))
    return [
        _stem(word) if _ASCII_WORD.fullmatch(word) else word
        for word in words
        if word and word not in _STOP_WORDS
    ]


def _kind(char: str) -> str:
    """``word`` (a spaced script), ``katakana``, ``unspaced`` or ``other``
    (not a word: a ``No`` number)."""

    if unicodedata.category(char) == "No":
        return "other"
    if _in(_KATAKANA, char):
        return "katakana"
    if _in(_UNSPACED, char):
        return "unspaced"
    return "word"


def _units(chunk: str) -> list[tuple[str, str]]:
    """A base character with the marks that follow it, and its kind; a mark
    without a base is ``other``; ``ー``, ``ｰ``, ``ヽ`` and ``ヾ`` after a
    Hiragana or Han unit take its kind."""

    units: list[tuple[str, str]] = []
    for char in chunk:
        if unicodedata.category(char)[0] != "M":
            kind = _kind(char)
            # A prolonged-sound or iteration mark continues a Hiragana or
            # Han run (``すごーい``), so it is never a term of its own there.
            if (
                char in _RUN_MARKS
                and units
                and units[-1][1] == "unspaced"
                and not _in(_SOUTHEAST_ASIAN, units[-1][0][0])
            ):
                kind = "unspaced"
            units.append((char, kind))
        elif units and units[-1][1] != "other":
            units[-1] = (units[-1][0] + char, units[-1][1])
        else:
            units.append((char, "other"))
    return units


def _words_of_run(run: Sequence[tuple[str, str]]) -> list[str]:
    texts = [unit for unit, _ in run]
    kinds = {kind for _, kind in run}
    if kinds != {"unspaced"} or len(texts) == 1:
        return ["".join(texts)]
    return [a + b for a, b in zip(texts, texts[1:], strict=False)]


def _segment(chunk: str) -> list[str]:
    """The words of a chunk without spaces (decision 3): runs of spaced
    scripts, of Katakana and of the other unspaced scripts split apart;
    ``other`` units end a run."""

    words: list[str] = []
    run: list[tuple[str, str]] = []
    for unit in _units(chunk):
        kind = unit[1]
        # Spaced scripts, Katakana and the other unspaced scripts each make
        # runs of their own, so a Katakana word next to Han or Hiragana is
        # the same term as on its own.
        if run and (kind == "other" or run[-1][1] != kind):
            words.extend(_words_of_run(run))
            run = []
        if kind != "other":
            run.append(unit)
    if run:
        words.extend(_words_of_run(run))
    return words


# What JavaScript's ``String.prototype.trim`` removes.
_JS_TRIM = "\t\n\v\f\r                  　﻿"


def js_trim(text: str) -> str:
    """``text`` without what JavaScript's ``String.prototype.trim`` removes."""
    return text.strip(_JS_TRIM)


_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_$")


def _normalize_name(name: str) -> str:
    """Lower case with every UTF-16 code unit invalid in a script identifier
    as ``_``, so ``dev-radius`` matches ``dev_radius`` (Pi
    ``normalizeName``)."""

    lowered = js_trim(name).lower()
    return "".join(
        c if c in _NAME_CHARS else ("__" if ord(c) > 0xFFFF else "_") for c in lowered
    )


def _is_exact_name_query(query: str, name: str) -> bool:
    """Whether the whole query is the tool's name or its name after a ``__``."""

    normalized = _normalize_name(name)
    return normalized == query or normalized.endswith(f"__{query}")
