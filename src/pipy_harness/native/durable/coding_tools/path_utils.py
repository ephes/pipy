"""Tool paths on the execution environment (DE33c).

Ported from Pi durable 1.12.0 ``src/tools/path-utils.ts`` (``145f6b3a``), MIT
Copyright (c) 2025 Mario Zechner; see UPSTREAM-LICENSE.txt. ``write`` takes
the path exactly as written. ``read`` and ``edit`` need an existing file: they
try the path as written first, then its other spellings
(:mod:`pipy_harness.native.path_spellings`).
"""

from __future__ import annotations

from dataclasses import dataclass

from pipy_harness.native.durable.env.results import get_or_throw
from pipy_harness.native.durable.env.types import Cancel, FileSystem
from pipy_harness.native.path_spellings import path_spellings


@dataclass(frozen=True, slots=True)
class ToolPath:
    """A file a tool works on: the spelling that names it (the path as
    written, or one varied from it) and its place."""

    spelling: str
    absolute_path: str


def resolve_write_tool_path(
    env: FileSystem, path: str, cancel: Cancel | None = None
) -> str:
    """Pi ``resolveWriteToolPath``: ``path`` placed exactly as written; an
    environment failure raises its ``FileError``."""

    return get_or_throw(env.absolute_path(path, cancel=cancel))


def resolve_read_tool_path(
    env: FileSystem, path: str, cancel: Cancel | None = None
) -> ToolPath:
    """Pi ``resolveReadToolPath``: the first spelling of ``path`` that exists,
    each placed only once the ones before it named nothing. Without one, or
    for a path with no other spelling (not looked up: opening it reports what
    is wrong), the path as written. A failing look-up raises."""

    written, *others = path_spellings(path)
    as_written = ToolPath(written, resolve_write_tool_path(env, written, cancel))
    if not others:
        return as_written
    if get_or_throw(env.exists(as_written.absolute_path, cancel=cancel)):
        return as_written
    tried = {as_written.absolute_path}
    for spelling in others:
        absolute_path = resolve_write_tool_path(env, spelling, cancel)
        if absolute_path in tried:
            continue
        tried.add(absolute_path)
        if get_or_throw(env.exists(absolute_path, cancel=cancel)):
            return ToolPath(spelling, absolute_path)
    return as_written


__all__ = ["ToolPath", "resolve_read_tool_path", "resolve_write_tool_path"]
