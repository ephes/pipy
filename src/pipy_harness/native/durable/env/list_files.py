"""Bounded listing of a directory tree (Pi ``FileSystem.listFiles``, DE32b6).

Pi's environments list through the pi-env daemon (``daemon/src/list.rs``),
which walks with the ``ignore`` crate as ``fd --hidden --exclude .git``
does, without following symbolic links; its client (``list-files.ts``)
checks the options. This module is that walk for the native adapters:

* Depth first, a directory before its entries, siblings in byte order of
  their names; paths relative to the listed directory with ``/``, a name
  that is not UTF-8 decoded with replacement characters.
* Files, directories and symbolic links (not followed; the listed
  directory itself may be a link) are listed; other kinds are not. A
  directory that cannot be read is listed without its entries.
* ``.git`` and the ``exclude`` names are skipped with everything below
  them; ``hidden=False`` skips names starting with ``.`` unless an ignore
  rule re-includes them (the crate checks hidden names last).
* With ``gitignore`` (default), inside a git work tree only: the
  ``.gitignore`` files of the listed directory, of its parents and of
  every directory below, the repository's ``info/exclude`` (a linked
  worktree's common one) and the global excludes file, rooted at the
  listed directory. A repository root ends the rules from above it.
  Precedence is the crate's: the last matching ``.gitignore`` line of the
  deepest directory, then ``info/exclude``, then the global file. Lines
  compile as :mod:`pipy_harness.native.tools.ignore_walk` compiles them
  (the same crate); ``.ignore`` and tool files do not apply here.
* The listed directory is never filtered. Each entry costs its UTF-8 path
  plus two bytes; before an entry is added, reaching ``max_entries``,
  passing ``max_bytes`` or ``timeout_ms`` ends the listing ``truncated``.
"""

from __future__ import annotations

import errno
import os
import re
import stat
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from pipy_harness.native.durable.env.results import Err, FileError, Ok
from pipy_harness.native.durable.env.types import (
    Cancel,
    FileKind,
    FileListEntry,
    FileListing,
)
from pipy_harness.native.tools.ignore_walk import (
    GitIgnoreRule,
    _common_git_dir,
    compile_gitignore_line,
    global_excludes_path,
)

DEFAULT_MAX_ENTRIES = 50_000
DEFAULT_MAX_BYTES = 4 * 1024 * 1024
DEFAULT_TIMEOUT_MS = 10_000
# The daemon's largest frame payload (16 MiB less 64 KiB); a larger
# ``max_bytes`` is lowered to it.
MAX_BYTES = 16 * 1024 * 1024 - 64 * 1024
_SAFE = 2**53 - 1

# Read at the start and before each entry is added.
_clock = time.monotonic_ns


@dataclass(frozen=True, slots=True)
class ListOptions:
    """Checked listing options with Pi's defaults applied."""

    hidden: bool = True
    gitignore: bool = True
    exclude: tuple[str, ...] = ()
    max_entries: int = DEFAULT_MAX_ENTRIES
    max_bytes: int = DEFAULT_MAX_BYTES
    timeout_ms: int = DEFAULT_TIMEOUT_MS


def list_options(
    path: str,
    *,
    hidden: bool = True,
    gitignore: bool = True,
    exclude: Sequence[str] = (),
    max_entries: int | None = None,
    max_bytes: int | None = None,
    timeout_ms: int | None = None,
) -> Ok[ListOptions] | Err[FileError]:
    """Check the options as Pi's client does: each bound is ``None`` or a
    non-negative safe integer (``invalid`` naming the listed ``path``);
    ``exclude`` is a list of names. Only ``False`` turns ``hidden`` or
    ``gitignore`` off, as the daemon reads them."""

    bounds = (
        ("max_entries", max_entries),
        ("max_bytes", max_bytes),
        ("timeout_ms", timeout_ms),
    )
    for key, value in bounds:
        if value is not None and not (type(value) is int and 0 <= value <= _SAFE):
            return Err(
                FileError("invalid", f"{key} must be a non-negative safe integer", path)
            )
    if not isinstance(exclude, (list, tuple)) or not all(
        isinstance(name, str) for name in exclude
    ):
        return Err(FileError("invalid", "exclude must be a list of names", path))
    return Ok(
        ListOptions(
            hidden=hidden is not False,
            gitignore=gitignore is not False,
            exclude=tuple(exclude),
            max_entries=DEFAULT_MAX_ENTRIES if max_entries is None else max_entries,
            max_bytes=min(
                DEFAULT_MAX_BYTES if max_bytes is None else max_bytes, MAX_BYTES
            ),
            timeout_ms=DEFAULT_TIMEOUT_MS if timeout_ms is None else timeout_ms,
        )
    )


def list_tree(
    root: str, options: ListOptions, *, cancel: Cancel | None = None
) -> Ok[FileListing] | Err[FileError] | OSError:
    """List the directory at the absolute path ``root``.

    Returns the ``OSError`` of a root that cannot be resolved, for the
    adapter to map; a root that is not a directory is ``not_directory``.
    """

    if _cancelled(cancel):
        return _aborted(root)
    canonical = _canonical_directory(root)
    if not isinstance(canonical, str):
        return canonical
    rules = _Rules.for_root(canonical) if options.gitignore else None
    excluded = frozenset((".git", *options.exclude))
    timeout_ns = options.timeout_ms * 1_000_000
    entries: list[FileListEntry] = []
    used = 0
    started = _clock()
    # One frame per open directory: its path below the canonical root (no
    # link below the root is followed), its listed path with a trailing
    # "/" (empty for the root), the rules of its entries, its entries.
    stack = [(canonical.rstrip("/"), "", rules, _children(canonical))]
    while stack:
        directory, prefix, scope, children = stack[-1]
        if _cancelled(cancel):
            return _aborted(root)
        child = next(children, None)
        if child is None:
            stack.pop()
            continue
        name, kind = child
        if name in excluded:
            continue
        full = f"{directory}/{name}"
        path = prefix + os.fsencode(name).decode("utf-8", "replace")
        is_dir = kind == "directory"
        decision = None if scope is None else scope.decide(full, path, is_dir)
        if kind is None or not _shown(name, decision, options.hidden):
            continue
        size = len(path.encode("utf-8")) + 2
        if (
            len(entries) >= options.max_entries
            or used + size > options.max_bytes
            or _clock() - started > timeout_ns
        ):
            return Ok(FileListing(tuple(entries), True))
        entries.append(FileListEntry(path, kind))
        used += size
        if is_dir:
            stack.append(
                (
                    full,
                    f"{path}/",
                    None if scope is None else scope.descend(full),
                    _children(full),
                )
            )
    return Ok(FileListing(tuple(entries), False))


def _canonical_directory(root: str) -> str | Err[FileError] | OSError:
    """The real path of the directory ``root`` names (``root`` itself when
    it cannot be resolved), its ``OSError``, or ``not_directory``."""

    try:
        if not stat.S_ISDIR(os.stat(root).st_mode):
            return Err(FileError("not_directory", os.strerror(errno.ENOTDIR), root))
    except OSError as exc:
        return exc
    try:
        return os.path.realpath(root, strict=True)
    except OSError:
        return root


def _shown(name: str, decision: bool | None, hidden: bool) -> bool:
    """Whether an entry survives the ignore rules' ``decision``; a hidden
    name counts only when no rule decided (the crate checks it last)."""

    if decision is not None:
        return not decision
    return hidden or not name.startswith(".")


def _cancelled(cancel: Cancel | None) -> bool:
    return cancel is not None and cancel.is_set()


def _aborted(root: str) -> Err[FileError]:
    return Err(FileError("aborted", "aborted", root))


def _children(directory: str) -> Iterator[tuple[str, FileKind | None]]:
    """The entries of ``directory`` in byte order of their names, with their
    kind (``None`` for other kinds); none when it cannot be read."""

    try:
        with os.scandir(directory) as scan:
            found = list(scan)
    except OSError:
        return iter(())
    found.sort(key=lambda entry: os.fsencode(entry.name))
    return ((entry.name, _kind(entry)) for entry in found)


def _kind(entry: os.DirEntry[str]) -> FileKind | None:
    try:
        if entry.is_symlink():
            return "symlink"
        if entry.is_dir(follow_symlinks=False):
            return "directory"
        if entry.is_file(follow_symlinks=False):
            return "file"
    except OSError:
        pass
    return None


@dataclass(frozen=True, slots=True)
class _Scoped:
    base: str  # the rule file's directory, canonical, ending with "/"
    rule: GitIgnoreRule


@dataclass(frozen=True, slots=True)
class _Rules:
    """The git rules for the entries of one directory (immutable)."""

    in_repo: bool = False
    git: tuple[_Scoped, ...] = ()
    global_rules: tuple[GitIgnoreRule, ...] = ()

    @classmethod
    def for_root(cls, canonical: str) -> _Rules:
        """Rules for the entries of the listed directory: those of its
        canonical parents and its own."""

        chain = Path(canonical)
        state = cls(global_rules=_global_rules())
        for directory in (*reversed(chain.parents), chain):
            state = state.descend(directory.as_posix())
        return state

    def descend(self, directory: str) -> _Rules:
        """Rules for the entries of ``directory``, a child of this one."""

        base = directory.rstrip("/") + "/"
        dot_git = Path(directory, ".git")
        repo_root = os.path.exists(dot_git)
        git = self.git
        if repo_root:
            # A repository root starts over: rules from above it stop here.
            git = _load(_common_git_dir(dot_git) / "info" / "exclude", base)
        in_repo = self.in_repo or repo_root
        if in_repo:
            git = git + _load(Path(directory, ".gitignore"), base)
        if not repo_root and git is self.git:
            return self
        return replace(self, in_repo=in_repo, git=git)

    def decide(self, path: str, relative: str, is_dir: bool) -> bool | None:
        """``True`` when the entry at canonical ``path`` is ignored, ``False``
        when a rule re-includes it, ``None`` when no rule decides.
        ``relative`` is its listed path: the global excludes are rooted at
        the listed directory."""

        if not self.in_repo:
            return None
        for scoped in reversed(self.git):
            if not path.startswith(scoped.base):
                continue
            if scoped.rule.matches(path[len(scoped.base) :], is_dir=is_dir):
                return not scoped.rule.negated
        for rule in reversed(self.global_rules):
            if rule.matches(relative, is_dir=is_dir):
                return not rule.negated
        return None


def _global_rules() -> tuple[GitIgnoreRule, ...]:
    path = global_excludes_path()
    if path is None:
        return ()
    return tuple(scoped.rule for scoped in _load(path, ""))


def _load(path: Path, base: str) -> tuple[_Scoped, ...]:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    rules: list[_Scoped] = []
    # The crate drops a leading byte order mark and splits at \n or \r\n.
    for line in re.split(r"\r?\n", content.removeprefix("﻿")):
        rule = compile_gitignore_line(line)
        if rule is not None:
            rules.append(_Scoped(base, rule))
    return tuple(rules)


__all__ = [
    "DEFAULT_MAX_BYTES",
    "DEFAULT_MAX_ENTRIES",
    "DEFAULT_TIMEOUT_MS",
    "MAX_BYTES",
    "ListOptions",
    "list_options",
    "list_tree",
]
