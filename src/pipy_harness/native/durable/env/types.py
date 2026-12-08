"""Values and protocols of an execution environment (Pi ``env/index.ts``).

Methods are synchronous (native tools run on worker threads) and take a
keyword ``cancel`` event, Pi's ``context.abortSignal``: a set event answers
``aborted``. Every fallible method returns ``Ok`` or ``Err``. DE32b1 covers
files and readers; the shell, watches and bounded listing follow in
DE32b3, DE32b5 and DE32b6.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Literal, Protocol

from pipy_harness.native.durable.env.line_scan import LineScan
from pipy_harness.native.durable.env.results import Err, FileError, Ok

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


__all__ = [
    "BinaryReader",
    "Cancel",
    "DirPage",
    "DirReader",
    "FileInfo",
    "FileKind",
    "FileSystem",
    "TextLine",
    "TextLineReader",
]
