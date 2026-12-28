"""Tool path resolution, following Pi's ``path-utils.ts``.

Mirrors ``packages/coding-agent/src/core/tools/path-utils.ts`` and the parts
of ``src/utils/paths.ts`` it uses (Pi 1.12.0, ``145f6b3a``). A tool path
resolves against the session's working directory with no deny list and no
root containment, exactly like Pi:

1. ``~`` and ``~/…`` expand to the home directory (``~user`` does not).
2. A ``file://`` URL becomes its path.
3. An absolute path is normalized, a relative one is joined to the working
   directory and normalized. Normalization is lexical, like Node's
   ``path.resolve``: ``..`` collapses and symlinks are not resolved.

Everything else stays as written: a leading ``@`` (``@types/``) and Unicode
spaces are part of the name. ``write`` takes that path. A tool that needs an
existing entry tries it first and then the other spellings a model commonly
gets wrong (:mod:`pipy_harness.native.path_spellings`, :func:`find_entry`).
"""

from __future__ import annotations

import os
import posixpath
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from pipy_harness.native.path_spellings import path_spellings


def normalize_path(value: str) -> str:
    """Pi ``normalizePath``: ``~`` and ``file://`` expanded, else as written.

    Raises ``ValueError`` for a ``file://`` URL Node's ``fileURLToPath``
    rejects (unparsable, or a host other than ``localhost``); the tools
    report it as an error result, as Pi's do.
    """

    normalized = value
    home = os.path.expanduser("~")
    if normalized == "~":
        return home
    if normalized.startswith("~/"):
        # Node's path.join keeps the home prefix for "~//x"; posixpath.join
        # would restart at the absolute suffix.
        return posixpath.normpath(f"{home}/{normalized[2:]}")
    if normalized.startswith("file://"):
        try:
            parsed = urlparse(normalized)
        except ValueError:
            raise ValueError(f"Invalid URL: {value}") from None
        # Node accepts only an empty or `localhost` host (any case), with no
        # credentials or port.
        if parsed.netloc.lower() not in ("", "localhost"):
            raise ValueError(f'File URL host must be "localhost" or empty: {value}')
        return unquote(parsed.path)
    return normalized


def resolve_to_cwd(value: str, cwd: Path) -> Path:
    """Pi ``resolveToCwd``: resolve ``value`` against ``cwd``."""

    normalized = normalize_path(value)
    joined = (
        normalized
        if normalized.startswith("/")
        else posixpath.join(str(cwd), normalized)
    )
    resolved = posixpath.normpath(joined)
    # Node's path.resolve collapses a leading "//"; posixpath keeps it.
    if resolved.startswith("//"):
        resolved = "/" + resolved.lstrip("/")
    return Path(resolved)


@dataclass(frozen=True, slots=True)
class PathCandidate:
    """One spelling of a path a tool was given, and where it places."""

    spelling: str
    path: Path


def read_candidates(value: str, cwd: Path) -> list[PathCandidate]:
    """Pi ``readCandidates``: where ``value`` may name an existing entry, in
    the order tried, each place once; the path as written first."""

    places: dict[Path, PathCandidate] = {}
    for spelling in path_spellings(value):
        path = resolve_to_cwd(spelling, cwd)
        places.setdefault(path, PathCandidate(spelling, path))
    return list(places.values())


def find_entry(
    candidates: list[PathCandidate], *, lstat: Callable[[Path], object] = os.lstat
) -> PathCandidate:
    """Pi ``findExisting``: the first candidate that names an entry, else the
    path as written.

    The entry is found by ``lstat``, so a folder or a dangling link named as
    written wins over another spelling, and the tool reports why it can't use
    it. The look-up also stops where asking fails for another reason than
    absence (a file where a folder was expected, access denied): the tool's
    own check then names the problem. A path with one spelling is not asked
    about.
    """

    if len(candidates) > 1:
        for candidate in candidates:
            try:
                lstat(candidate.path)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                pass
            return candidate
    return candidates[0]


def resolve_read_path(value: str, cwd: Path) -> Path:
    """Pi ``resolveReadPath``: the place of the entry ``value`` names."""

    return find_entry(read_candidates(value, cwd)).path


__all__ = [
    "PathCandidate",
    "find_entry",
    "normalize_path",
    "read_candidates",
    "resolve_read_path",
    "resolve_to_cwd",
]
