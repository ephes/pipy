"""The ignore rules ``rg`` and ``fd`` apply while walking, for Python walks.

Pi's ``grep`` runs ``rg --hidden`` and its ``find`` runs ``fd --hidden``
(adding ``--no-require-git`` outside a git repository). pipy's ``find`` and
its ``grep`` fallback walk in Python, so this module reproduces the rules
those tools apply, measured on rg 15.2.0 and 16.0.0 and fd 10.5.0 and 10.5.2:

- Hidden entries and ``.git`` itself are walked; nothing is refused by name.
- ``.ignore`` files apply everywhere, in every ancestor of the search path
  and in every visited directory. The tool's own file does too:
  ``.rgignore`` for rg, ``.fdignore`` for fd.
- ``.gitignore`` files apply inside a git repository, from the repository
  root down; rules above the repository root do not. Outside a repository
  rg ignores them and fd (``--no-require-git``) applies them, ancestors
  included. A repository's ``info/exclude`` applies inside it; for a linked
  worktree that is the main repository's (the ``commondir``).
- A directory holding ``.git`` starts a repository, so ``.gitignore`` rules
  from above it stop there (fd's nested-repository boundary, and rg's),
  except in fd's ``--no-require-git`` walk, which keeps them.
- Precedence (the ``ignore`` crate): the tool file beats ``.ignore``, which
  beats the git rules (``info/exclude`` lowest). Within one class, the last
  matching line of the deepest directory wins. A leading ``!`` re-includes.

Each line compiles as the ``ignore`` crate compiles it (``gitignore.rs``):
``#`` comments and blank lines are skipped, trailing spaces are trimmed
unless escaped, ``!`` negates (``\\!``/``\\#`` escape), a leading ``/``
anchors the line to its file's directory, a trailing ``/`` restricts it to
directories, a line with no other ``/`` gets ``**/`` (any depth), a trailing
``/**`` becomes ``/**/*``, and the result is a globset glob with
``literal_separator`` and backslash escapes, so ``{a,b}`` alternation and
``[...]`` classes work (:mod:`pipy_harness.native.tools.glob_match`).

The global git excludes file applies where ``.gitignore`` files do, below
every other rule. Its path is the ``ignore`` crate's: the first
``excludesfile = …`` line of ``~/.gitconfig``, else of
``$XDG_CONFIG_HOME/git/config`` (``~/.config/git/config``), read with the
crate's lazy line regex and every ``~`` replaced by the home directory, else
``$XDG_CONFIG_HOME/git/ignore`` (``~/.config/git/ignore``). Its rules are
rooted at the working directory rg and fd run in: a path below that
directory is matched relative to it, any other path whole, so unanchored
lines apply everywhere and anchored ones only below the working directory.
What "below" means differs by tool and version. rg 16 strips the working
directory by whole path components, so with the working directory
``repo/sub`` the line ``subd/`` still excludes ``repo/subd``. fd 10.5 (and
rg 15) strip it as a plain string prefix, which turns ``repo/subd`` into
``d`` and keeps it. The `grep` fallback follows rg 16
(``global_by_component=True``); `find` follows fd (the default).

A caller's ``rg --glob`` override is checked before these rules (see
:mod:`pipy_harness.native.tools.grep_fallback`).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from pipy_harness.native.tools.glob_match import GlobError, compile_glob

RG_IGNORE_FILE = ".rgignore"
FD_IGNORE_FILE = ".fdignore"


@dataclass(frozen=True, slots=True)
class GitIgnoreRule:
    """One compiled ignore-file line."""

    negated: bool
    dir_only: bool
    regex: re.Pattern[str]

    def matches(self, relative_path: str, *, is_dir: bool) -> bool:
        """``relative_path`` is POSIX and relative to the rule's directory."""

        if self.dir_only and not is_dir:
            return False
        return self.regex.match(relative_path) is not None


def compile_gitignore_line(line: str) -> GitIgnoreRule | None:
    """Compile one ignore-file line like the ``ignore`` crate; None to skip it."""

    if line.startswith("#"):
        return None
    if not line.endswith("\\ "):
        line = line.rstrip()
    negated = line.startswith("!")
    if negated or line.startswith(("\\!", "\\#")):
        line = line[1:]
    anchored = line.startswith("/")
    line = line.removeprefix("/")
    dir_only = line.endswith("/")
    line = line.removesuffix("/")
    if not line:
        return None
    glob = line
    if not anchored and "/" not in line and not line.startswith("**/"):
        glob = f"**/{line}"
    if glob.endswith("/**"):
        glob = f"{glob}/*"
    try:
        regex = compile_glob(
            _escape_unclosed_brackets(glob), literal_separator=True, ignore_case=False
        )
    except GlobError:
        # Measured: rg and fd skip a line they cannot parse (an unclosed `{`).
        return None
    return GitIgnoreRule(negated, dir_only, regex)


def _escape_unclosed_brackets(glob: str) -> str:
    """Escape each `[` that opens no class: rg and fd match it literally.

    Measured: a `[foo` or `*.[ch` line excludes the files `[foo` and `x.[ch`.
    """

    out: list[str] = []
    index = 0
    while index < len(glob):
        char = glob[index]
        if char == "\\":
            out.append(glob[index : index + 2])
            index += 2
            continue
        if char == "[":
            end = _class_end(glob, index)
            if end is None:
                out.append("\\[")
            else:
                # A closed class is copied as is, `[` members included.
                out.append(glob[index : end + 1])
                index = end + 1
                continue
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _class_end(glob: str, start: int) -> int | None:
    """Index of the `]` closing the class opened at ``start``, or None."""

    position = start + 1
    if position < len(glob) and glob[position] in "!^":
        position += 1
    # A `]` right after `[` (or `[!`) is a member, not the end.
    if position < len(glob) and glob[position] == "]":
        position += 1
    end = glob.find("]", position)
    return None if end == -1 else end


@dataclass(frozen=True, slots=True)
class _ScopedRule:
    base: str  # the rule file's directory, absolute, ending with "/"
    rule: GitIgnoreRule


@dataclass(frozen=True, slots=True)
class WalkIgnore:
    """The rules that apply to the entries of one directory (immutable)."""

    tool_file: str
    require_git: bool
    in_repo: bool = False
    tool_rules: tuple[_ScopedRule, ...] = ()
    plain_rules: tuple[_ScopedRule, ...] = ()
    git_rules: tuple[_ScopedRule, ...] = ()
    global_rules: GlobalExcludes | None = None

    @classmethod
    def for_search(
        cls,
        search_path: Path,
        *,
        tool_file: str,
        no_require_git_outside_repo: bool,
        cwd: Path,
        global_by_component: bool = False,
    ) -> WalkIgnore:
        """Rules for the entries of ``search_path`` (an absolute directory).

        ``no_require_git_outside_repo`` is Pi's fd rule: when no ancestor of
        the search path (itself included) holds ``.git``, the walk runs as
        ``fd --no-require-git``: ``.gitignore`` files apply everywhere and a
        nested repository does not reset them. Otherwise (and always for
        rg) the walk is git-aware. ``cwd`` is the directory rg or fd would
        run in, the root of the global excludes; ``global_by_component``
        strips it from a path by whole components (rg 16) instead of as a
        string prefix (fd, the default).
        """

        chain = (*reversed(search_path.parents), search_path)
        outside_repo = not any(_exists(directory / ".git") for directory in chain)
        state = cls(
            tool_file=tool_file,
            require_git=not (no_require_git_outside_repo and outside_repo),
            global_rules=GlobalExcludes.load(cwd, by_component=global_by_component),
        )
        for directory in chain:
            state = state.descend(directory)
        return state

    def descend(self, directory: Path) -> WalkIgnore:
        """Rules for the entries of ``directory``, a child of this directory."""

        base = directory.as_posix().rstrip("/") + "/"
        repo_root = _exists(directory / ".git")
        in_repo = self.in_repo or repo_root
        git_rules = self.git_rules
        if repo_root:
            exclude = _load(
                _common_git_dir(directory / ".git") / "info" / "exclude", base
            )
            # A git-aware walk starts over at a repository root; rules from
            # above it stop there. --no-require-git keeps them.
            git_rules = exclude + (git_rules if not self.require_git else ())
        gitignore = (
            _load(directory / ".gitignore", base)
            if in_repo or not self.require_git
            else ()
        )
        plain = _load(directory / ".ignore", base)
        tool = _load(directory / self.tool_file, base)
        if not (repo_root or gitignore or plain or tool):
            return self
        return replace(
            self,
            in_repo=in_repo,
            tool_rules=self.tool_rules + tool,
            plain_rules=self.plain_rules + plain,
            git_rules=git_rules + gitignore,
        )

    def ignored(self, path: Path, *, is_dir: bool) -> bool:
        """Return True when the entry at absolute ``path`` is ignored."""

        text = path.as_posix()
        for rules in (self.tool_rules, self.plain_rules, self.git_rules):
            decision = _decide(rules, text, is_dir)
            if decision is not None:
                return decision
        # The global excludes apply where .gitignore files do, lowest.
        if self.global_rules is not None and (self.in_repo or not self.require_git):
            return self.global_rules.ignored(text, is_dir=is_dir)
        return False


@dataclass(frozen=True, slots=True)
class GlobalExcludes:
    """The global git excludes file, rooted at the working directory."""

    root: str
    rules: tuple[GitIgnoreRule, ...]
    by_component: bool = False

    @classmethod
    def load(cls, cwd: Path, *, by_component: bool) -> GlobalExcludes | None:
        path = global_excludes_path()
        if path is None:
            return None
        rules = tuple(scoped.rule for scoped in _load(path, ""))
        return cls(cwd.as_posix(), rules, by_component) if rules else None

    def ignored(self, path: str, *, is_dir: bool) -> bool:
        candidate = path
        if self.by_component:
            # rg 16: only a path below the root, component-wise, is relative.
            prefix = self.root if self.root.endswith("/") else f"{self.root}/"
            if candidate.startswith(prefix):
                candidate = candidate[len(prefix) :]
            elif candidate == self.root:
                candidate = ""
        elif self.root != "." and candidate.startswith(self.root):
            # fd (and rg 15): the root as a string prefix, then one "/".
            candidate = candidate[len(self.root) :].removeprefix("/")
        for rule in reversed(self.rules):
            if rule.matches(candidate, is_dir=is_dir):
                return not rule.negated
        return False


# The `ignore` crate's lazy `core.excludesFile` line (`gitignore.rs`).
_EXCLUDES_FILE_LINE = re.compile(
    rb"(?im)^[\t\n\x0b\x0c\r ]*excludesfile[\t\n\x0b\x0c\r ]*="
    rb"[\t\n\x0b\x0c\r ]*(.+)[\t\n\x0b\x0c\r ]*$"
)


def global_excludes_path() -> Path | None:
    """The global git excludes file the ``ignore`` crate reads, if any."""

    home = os.environ.get("HOME") or None
    xdg = os.environ.get("XDG_CONFIG_HOME") or None
    config_home = Path(xdg) if xdg else Path(home) / ".config" if home else None
    candidates: list[Path] = []
    if home:
        candidates.append(Path(home) / ".gitconfig")
    if config_home is not None:
        candidates.append(config_home / "git" / "config")
    for config in candidates:
        try:
            data = config.read_bytes()
        except OSError:
            continue
        match = _EXCLUDES_FILE_LINE.search(data)
        if match is None:
            continue
        try:
            value = match[1].decode("utf-8")
        except UnicodeDecodeError:
            continue
        return Path(value.replace("~", home) if home else value)
    return config_home / "git" / "ignore" if config_home is not None else None


def _decide(rules: tuple[_ScopedRule, ...], path: str, is_dir: bool) -> bool | None:
    for scoped in reversed(rules):
        if not path.startswith(scoped.base):
            continue
        if scoped.rule.matches(path[len(scoped.base) :], is_dir=is_dir):
            return not scoped.rule.negated
    return None


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _common_git_dir(dot_git: Path) -> Path:
    """The directory holding ``info/exclude`` for a ``.git`` entry.

    A ``.git`` file (linked worktree, submodule) names its git directory
    with ``gitdir: <path>``; a linked worktree's git directory has a
    ``commondir`` file naming the shared one, relative to it.
    """

    if not dot_git.is_file():
        return dot_git
    try:
        text = dot_git.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return dot_git
    if not text.startswith("gitdir:"):
        return dot_git
    git_dir = dot_git.parent / text.removeprefix("gitdir:").strip()
    try:
        common = (git_dir / "commondir").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return git_dir
    return git_dir / common if common else git_dir


def _load(path: Path, base: str) -> tuple[_ScopedRule, ...]:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    rules: list[_ScopedRule] = []
    # Measured: rg and fd drop a leading UTF-8 byte order mark.
    for line in re.split(r"\r?\n", content.removeprefix("﻿")):
        rule = compile_gitignore_line(line)
        if rule is not None:
            rules.append(_ScopedRule(base, rule))
    return tuple(rules)


__all__ = [
    "FD_IGNORE_FILE",
    "RG_IGNORE_FILE",
    "GitIgnoreRule",
    "WalkIgnore",
    "compile_gitignore_line",
]
