"""Tool paths on the execution environment (DE33c).

Ported from Pi durable 1.5.0 ``src/tools/path-utils.ts`` (pin
``f9a26365``). A tool path has its Unicode spaces made plain spaces and
one leading ``@`` dropped, then the environment makes it absolute. ``read``
also tries the spellings macOS uses where a model types another: a narrow
no-break space before ``AM.``/``PM.`` (screenshot names), the decomposed
(NFD) form, and a curly apostrophe; the first one that exists wins, and
without one the plain resolved path stays.
"""

from __future__ import annotations

import re
import unicodedata

from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.durable.env.types import Cancel, FileSystem

_UNICODE_SPACES = re.compile("[  -   　]")
_AM_PM = re.compile(r" (AM|PM)\.", re.IGNORECASE)
_NARROW_NO_BREAK_SPACE = " "


def normalize_tool_path(path: str) -> str:
    """Unicode spaces as plain spaces, one leading ``@`` dropped."""

    normalized = _UNICODE_SPACES.sub(" ", path)
    return normalized[1:] if normalized.startswith("@") else normalized


def resolve_tool_path(env: FileSystem, path: str, cancel: Cancel | None = None) -> str:
    """Pi ``resolveToolPath``: the environment's absolute form of the
    normalized path; an environment failure raises its ``FileError``."""

    return get_or_throw(env.absolute_path(normalize_tool_path(path), cancel=cancel))


def resolve_read_tool_path(
    env: FileSystem, path: str, cancel: Cancel | None = None
) -> str:
    """Pi ``resolveReadToolPath``: the first existing variant of the
    resolved path, else the resolved path."""

    resolved = resolve_tool_path(env, path, cancel)
    decomposed = unicodedata.normalize("NFD", resolved)
    variants = [
        resolved,
        _AM_PM.sub(lambda match: f"{_NARROW_NO_BREAK_SPACE}{match[1]}.", resolved),
        decomposed,
        resolved.replace("'", "’"),
        decomposed.replace("'", "’"),
    ]
    for variant in dict.fromkeys(variants):
        if get_or_throw(env.exists(variant, cancel=cancel)):
            return variant
    return resolved


__all__ = ["normalize_tool_path", "resolve_read_tool_path", "resolve_tool_path"]
