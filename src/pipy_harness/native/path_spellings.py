"""The spellings a path given by a model may stand for.

Ported from Pi 1.12.0 (``145f6b3a``): ``packages/durable/src/tools/path-utils.ts``
and ``packages/coding-agent/src/core/tools/path-utils.ts``, MIT Copyright (c)
2025 Mario Zechner; see UPSTREAM-LICENSE.txt.

A tool that creates a file takes its path as written. A tool that needs an
existing one tries the path as written first and then the names a model
commonly gets wrong: a narrow no-break space before ``AM.``/``PM.`` (macOS
screenshots), the decomposed (NFD) form, a curly apostrophe, both, and the
same again with every Unicode space as a plain one. Only the given spelling is
varied, never the folder it is placed in.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote, unquote, urlsplit

_UNICODE_SPACES = re.compile("[\u00a0\u2000-\u200a\u202f\u205f\u3000]")
_AM_PM = re.compile(r" (AM|PM)\.", re.IGNORECASE)
_NARROW_NO_BREAK_SPACE = "\u202f"
_CURLY_APOSTROPHE = "\u2019"
_BAD_ESCAPE = re.compile(r"%(?![0-9A-Fa-f]{2})")
# What JavaScript's encodeURIComponent leaves alone beside letters and digits,
# and the colon of a drive.
_URL_SAFE = "-_.!~*'():"


def _variants(path: str) -> list[str]:
    decomposed = unicodedata.normalize("NFD", path)
    return [
        path,
        _AM_PM.sub(rf"{_NARROW_NO_BREAK_SPACE}\1.", path),
        decomposed,
        path.replace("'", _CURLY_APOSTROPHE),
        decomposed.replace("'", _CURLY_APOSTROPHE),
    ]


def _forms(path: str) -> list[str]:
    """As many for every path, in one order (repeats included), so the names
    of a file URL are varied alike, form by form."""

    return [*_variants(path), *_variants(_UNICODE_SPACES.sub(" ", path))]


def _url_forms(url: str) -> list[str] | None:
    """The changed spellings of a ``file://`` URL: the forms of its decoded
    path, name by name, each name written back percent-encoded, so its ``%``,
    ``#`` or encoded ``/`` stays part of it. ``None`` for a malformed URL."""

    try:
        parts = urlsplit(url)
        if _BAD_ESCAPE.search(parts.path):
            return None
        names = [
            _forms(unquote(name, errors="strict")) for name in parts.path.split("/")
        ]
        changed: list[str] = []
        for index in range(1, len(names[0])):
            if all(name[index] == name[0] for name in names):
                continue
            path = "/".join(quote(name[index], safe=_URL_SAFE) for name in names)
            changed.append(f"file://{parts.netloc}{path}")
        return changed
    except ValueError:  # an invalid URL, bytes that are no UTF-8, a surrogate
        return None


def path_spellings(path: str) -> list[str]:
    """``path``'s spellings in the order tried, each once: as written first.
    A malformed ``file://`` URL is an ordinary path."""

    urls = _url_forms(path) if path.startswith("file://") else None
    return list(dict.fromkeys(_forms(path) if urls is None else [path, *urls]))


__all__ = ["path_spellings"]
