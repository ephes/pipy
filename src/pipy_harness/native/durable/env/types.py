"""Values and protocols of an execution environment (Pi ``env/index.ts``).

Methods are synchronous (native tools run on worker threads) and take a
keyword ``cancel`` event, Pi's ``context.abortSignal``: a set event answers
``aborted``. Every fallible method returns ``Ok`` or ``Err``. DE32b1 covers
files and readers; DE32b3 the shell (``Shell``, ``ExecutionEnv``); DE32b5
watches (``WatchTarget``, ``FileChange``, ``FileWatcher``); DE32b6 the
bounded listing (``list_files``, ``FileListing``).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pipy_harness.native.durable.env.line_scan import LineScan
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    FileError,
    Ok,
)

FileKind = Literal["file", "directory", "symlink"]

Cancel = threading.Event


@dataclass(frozen=True, slots=True)
class FileInfo:
    """Metadata of a file, directory or symbolic link."""

    name: str
    path: str
    kind: FileKind
    size: int
    mtime_ms: float


@dataclass(frozen=True, slots=True)
class TextLine:
    """One line without its newline; ``terminated`` when a newline ended it."""

    text: str
    terminated: bool


@dataclass(frozen=True, slots=True)
class DirPage:
    """One page of a directory reader; ``done`` marks the end."""

    entries: tuple[FileInfo, ...]
    done: bool


@dataclass(frozen=True, slots=True)
class FileListEntry:
    """One entry of a listing: its path relative to the listed directory
    with ``/`` separators; a symbolic link is listed as such."""

    path: str
    kind: FileKind


@dataclass(frozen=True, slots=True)
class FileListing:
    """Depth first, parents before their entries, siblings in byte order of
    their names; ``truncated`` when a bound ended the listing early."""

    entries: tuple[FileListEntry, ...]
    truncated: bool


class TextLineReader(Protocol):
    """Lines of one opened file, decoded as the whole file would be."""

    def read_line(
        self, *, cancel: Cancel | None = None
    ) -> Ok[TextLine | None] | Err[FileError]: ...

    def close(self) -> None: ...


class BinaryReader(Protocol):
    """Positional reads of one opened regular file.

    Every call sees the file that was opened, even after its path is
    renamed or replaced.
    """

    def info(self, *, cancel: Cancel | None = None) -> Ok[FileInfo] | Err[FileError]:
        """Metadata of the opened file, not of what its path names now."""
        ...

    def read(
        self, offset: int, length: int, *, cancel: Cancel | None = None
    ) -> Ok[bytes] | Err[FileError]:
        """Up to ``length`` bytes at ``offset``; fewer only at the end."""
        ...

    def scan_lines(
        self,
        start_line: int,
        end_line: int | None = None,
        *,
        cancel: Cancel | None = None,
    ) -> Ok[LineScan] | Err[FileError]:
        """One pass that locates lines ``[start_line, end_line)`` (DE32a)."""
        ...

    def close(self) -> None: ...


class DirReader(Protocol):
    """Pages of one directory's entries in the order the system returns them."""

    def next(
        self, max_entries: int, *, cancel: Cancel | None = None
    ) -> Ok[DirPage] | Err[FileError]: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class WatchExclude:
    """Entries below a watched path that are neither watched nor reported:
    names starting with ``.`` (``hidden``), or these ``names``."""

    hidden: bool = False
    names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WatchTarget:
    """A file or directory to watch (Pi ``WatchTarget``). It may be missing;
    creating it is a change. ``recursive`` watches everything below a
    directory, not only its entries; symbolic links below it are not
    followed."""

    path: str
    recursive: bool = False
    exclude: WatchExclude | None = None


@dataclass(frozen=True, slots=True)
class PathsChange:
    """Something at or below each path may have changed (a directory path
    covers its whole subtree). Calls may be spurious; a change is never
    missed while the watcher is healthy."""

    paths: tuple[str, ...]
    kind: Literal["paths"] = "paths"


@dataclass(frozen=True, slots=True)
class OverflowChange:
    """Coverage was uncertain for a while (a scan that could not complete, a
    reconnect): rescan everything that is watched."""

    kind: Literal["overflow"] = "overflow"


@dataclass(frozen=True, slots=True)
class FailedChange:
    """The watcher stopped with ``error``; no calls follow."""

    error: FileError
    kind: Literal["failed"] = "failed"


# Pi ``FileChange``, tagged by ``kind``.
FileChange = PathsChange | OverflowChange | FailedChange
OnChange = Callable[[FileChange], None]
WatchMode = Literal["native", "polling"]


class FileWatcher(Protocol):
    """A running watch (Pi ``FileWatcher``)."""

    @property
    def mode(self) -> WatchMode:
        """``polling``: the environment compares snapshots, so a change
        undone between two snapshots can be missed."""
        ...

    def stop(self) -> None:
        """Stop watching; no ``on_change`` call starts after this returns.
        Idempotent."""
        ...


class FileSystem(Protocol):
    """Portable file-system capability; operations return failures.

    ``id`` names the file namespace: equal ids see the same files at the
    same paths, whatever their ``cwd``.
    """

    @property
    def id(self) -> str: ...

    @property
    def cwd(self) -> str: ...

    def absolute_path(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]: ...

    def join_path(
        self, parts: list[str], *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]: ...

    def read_text_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]: ...

    def open_text_line_reader(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[TextLineReader] | Err[FileError]: ...

    def read_text_lines(
        self,
        path: str,
        *,
        max_lines: int | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[list[str]] | Err[FileError]: ...

    def read_binary_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[bytes] | Err[FileError]: ...

    def open_binary_reader(
        self,
        path: str,
        *,
        no_follow: bool = False,
        cancel: Cancel | None = None,
    ) -> Ok[BinaryReader] | Err[FileError]: ...

    def write_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...

    def append_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...

    def truncate_file(
        self, path: str, size: int, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...

    def flush_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...

    def flush_dir(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        """Pi ``flushDir``: put a directory's list of names on disk, so files
        created, renamed or removed in it survive a power loss. This directory
        only: its own name lives in its parent. A path that is no directory
        fails with ``not_directory``."""
        ...

    def rename_file(
        self, source: str, destination: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...

    def file_info(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[FileInfo] | Err[FileError]: ...

    def list_dir(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[list[FileInfo]] | Err[FileError]: ...

    def open_dir_reader(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[DirReader] | Err[FileError]: ...

    def watch(
        self,
        targets: Sequence[WatchTarget],
        on_change: OnChange,
        *,
        cancel: Cancel | None = None,
    ) -> Ok[FileWatcher] | Err[FileError]:
        """Report changes to files and directories. Once the watcher is
        returned, coverage is established: a host that watches before it
        loads cannot miss a change made during the load."""
        ...

    def list_files(
        self,
        path: str,
        *,
        hidden: bool = True,
        gitignore: bool = True,
        exclude: Sequence[str] = (),
        max_entries: int | None = None,
        max_bytes: int | None = None,
        timeout_ms: int | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[FileListing] | Err[FileError]:
        """The files, directories and symbolic links below a directory, at
        any depth, without following links (DE32b6, ``env.list_files``).

        ``hidden`` lists names starting with ``.``; ``.git`` is never
        listed. ``gitignore`` skips, inside a git work tree, what git
        ignores (the ``.gitignore`` files of the directory, below it and
        of its parents, ``info/exclude``, the global excludes file).
        ``exclude`` names are skipped with everything below them. The
        bounds (``None`` for the default) are entries (50 000), bytes of
        the listing, each entry's UTF-8 path plus two (4 MiB, at most
        16 MiB less 64 KiB) and milliseconds (10 000); reaching one ends
        the listing ``truncated``. An environment that cannot list
        answers ``not_supported``."""
        ...

    def canonical_path(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]: ...

    def exists(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[bool] | Err[FileError]: ...

    def create_dir(
        self, path: str, *, recursive: bool = True, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]: ...

    def remove(
        self,
        path: str,
        *,
        recursive: bool = False,
        force: bool = False,
        cancel: Cancel | None = None,
    ) -> Ok[None] | Err[FileError]: ...

    def create_temp_dir(
        self, prefix: str | None = None, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]: ...

    def create_temp_file(
        self,
        *,
        prefix: str | None = None,
        suffix: str | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[str] | Err[FileError]: ...

    def cleanup(self) -> None: ...


OutputStream = Literal["stdout", "stderr"]


@dataclass(frozen=True, slots=True)
class ShellSpillOptions:
    """Spill the complete raw output to a temporary file once it exceeds
    either threshold; ``after_lines`` counts complete or partial lines."""

    after_bytes: int
    after_lines: int


@dataclass(frozen=True, slots=True)
class ShellExecResult:
    """A command that ran to its exit; ``spill_path`` names the file holding
    its complete raw output when the spill thresholds were exceeded."""

    exit_code: int
    spill_path: str | None = None


@dataclass(frozen=True, slots=True)
class ShellOutputWindow:
    """The tail of the combined output a caller keeps, and how often it
    samples it. An environment that transfers output over a slow link may
    omit what the caller would drop anyway (DE32b4); the local one delivers
    everything."""

    max_bytes: int
    max_lines: int
    min_interval_ms: float
    bytes_per_second: float


@dataclass(frozen=True, slots=True)
class ShellOutputSkip:
    """Output an environment omitted, measured on the decoded text."""

    bytes: int
    newlines: int
    ends_with_newline: bool


@dataclass(frozen=True, slots=True)
class ShellOutputInfo:
    """The stream of a chunk; ``skipped`` only with a ``window``."""

    stream: OutputStream
    skipped: ShellOutputSkip | None = None


OnOutput = Callable[[str, ShellOutputInfo], None]


class Shell(Protocol):
    """Commands of an environment (Pi ``Shell``)."""

    def exec(
        self,
        command: str | Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        inherit_env: bool = True,
        timeout: float | None = None,
        on_output: OnOutput | None = None,
        spill: ShellSpillOptions | None = None,
        window: ShellOutputWindow | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[ShellExecResult] | Err[ExecutionError]:
        """Run a command. A string runs through the environment's shell; a
        sequence runs its first item directly with the rest as unparsed
        arguments. A set ``cancel`` or a timeout kills only this command's
        processes."""
        ...

    def cleanup(self) -> None:
        """Kill every command this environment still runs; for its owner's
        shutdown, never for one request."""
        ...


class ExecutionEnv(FileSystem, Shell, Protocol):
    """Files and commands of one environment (Pi ``ExecutionEnv``)."""


__all__ = [
    "BinaryReader",
    "Cancel",
    "DirPage",
    "DirReader",
    "ExecutionEnv",
    "FailedChange",
    "FileChange",
    "FileInfo",
    "FileKind",
    "FileListEntry",
    "FileListing",
    "FileSystem",
    "FileWatcher",
    "OnChange",
    "OnOutput",
    "OutputStream",
    "OverflowChange",
    "PathsChange",
    "Shell",
    "ShellExecResult",
    "ShellOutputInfo",
    "ShellOutputSkip",
    "ShellOutputWindow",
    "ShellSpillOptions",
    "TextLine",
    "TextLineReader",
    "WatchExclude",
    "WatchMode",
    "WatchTarget",
]
