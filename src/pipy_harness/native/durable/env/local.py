"""The local execution environment's file system (Pi ``NodeExecutionEnv``).

DE32b1: every ``FileSystem`` method; DE32b3: the shell (``exec`` and
``cleanup``, in ``local_shell``); DE32b5: ``watch``, by polling
(``local_watch``); DE32b6: ``list_files`` (the walk in ``list_files``). Paths resolve as
Pi's Node environment resolves them; readers hold a descriptor, so they
keep reading the file they opened after its path is renamed or replaced.
"""

from __future__ import annotations

import contextlib
import errno
import os
import posixpath
import shutil
import stat
import tempfile
import uuid
from collections.abc import Iterator, Mapping, Sequence
from urllib.parse import unquote, urlsplit

from pipy_harness.native.durable.env import local_shell
from pipy_harness.native.durable.env.decode import StreamDecoder
from pipy_harness.native.durable.env.line_scan import LineScan, LineScanner
from pipy_harness.native.durable.env.list_files import list_options, list_tree
from pipy_harness.native.durable.env.local_watch import (
    BudgetExceeded,
    LocalWatchOptions,
    PollingWatcher,
    resolve_targets,
)
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    FileError,
    FileErrorCode,
    Ok,
)
from pipy_harness.native.durable.env.types import (
    BinaryReader,
    Cancel,
    DirPage,
    DirReader,
    FileInfo,
    FileKind,
    FileListing,
    FileWatcher,
    OnChange,
    OnOutput,
    ShellExecResult,
    ShellOutputWindow,
    ShellSpillOptions,
    TextLine,
    TextLineReader,
    WatchTarget,
)
from pipy_harness.native.tools.fs_errors import node_encodable_text

LOCAL_ID = "local"
_SAFE = 2**53 - 1
# Largest single read of a binary reader, so a huge length allocates only
# as much as the file yields.
_BINARY_READ_CHUNK = 1024 * 1024
_SCAN_CHUNK = 64 * 1024
_LINE_CHUNK = 64 * 1024

_CODES: dict[str, FileErrorCode] = {
    "ENOENT": "not_found",
    "EACCES": "permission_denied",
    "EPERM": "permission_denied",
    "ENOTDIR": "not_directory",
    "EISDIR": "is_directory",
    "EINVAL": "invalid",
}


def _is_safe(value: object) -> bool:
    return type(value) is int and 0 <= value <= _SAFE


def _aborted(cancel: Cancel | None, path: str | None = None) -> Err[FileError] | None:
    if cancel is not None and cancel.is_set():
        return Err(FileError("aborted", "aborted", path))
    return None


def file_error(exc: OSError, path: str | None) -> FileError:
    """Pi ``toFileError``: the code from errno, the path the failure names."""

    code = _CODES.get(_errno_name(exc), "unknown")
    named = exc.filename if isinstance(exc.filename, str) else path
    return FileError(code, exc.strerror or str(exc), named)


def _errno_name(exc: OSError) -> str:
    return errno.errorcode.get(exc.errno or 0, "")


def _node_resolve(path: str) -> str:
    """Node's ``path.resolve`` of an absolute path: lexical, no trailing slash."""

    resolved = posixpath.normpath(path)
    if resolved.startswith("//"):
        resolved = "/" + resolved.lstrip("/")
    return resolved


def _file_url_path(url: str) -> str | None:
    """Node ``fileURLToPath`` on POSIX, or ``None`` where it throws."""

    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.netloc.lower() not in ("", "localhost"):
        return None
    if "%2f" in parts.path.lower():
        return None
    return unquote(parts.path)


def resolve_path(cwd: str, path: str) -> str:
    """Pi ``resolvePath``: ``~``, ``~/``, ``file://``, then against ``cwd``."""

    normalized = path
    if normalized == "~":
        normalized = os.path.expanduser("~")
    elif normalized.startswith("~/"):
        normalized = posixpath.join(os.path.expanduser("~"), normalized[2:])
    elif normalized.startswith("file://"):
        # A malformed URL stays an ordinary path, so no method raises.
        from_url = _file_url_path(normalized)
        if from_url is not None:
            normalized = from_url
    if normalized.startswith("/"):
        return _node_resolve(normalized)
    base = cwd if cwd.startswith("/") else posixpath.join(os.getcwd(), cwd)
    return _node_resolve(posixpath.join(base, normalized))


def node_join(parts: list[str]) -> str:
    """Node's ``path.join``: join the non-empty parts and normalize."""

    joined = "/".join(part for part in parts if part != "")
    if joined == "":
        return "."
    normalized = (
        _node_resolve(joined) if joined.startswith("/") else posixpath.normpath(joined)
    )
    if joined.endswith("/") and not normalized.endswith("/"):
        normalized += "/"
    return normalized


def _kind(mode: int) -> FileKind | None:
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISLNK(mode):
        return "symlink"
    return None


def _info(path: str, st: os.stat_result) -> Ok[FileInfo] | Err[FileError]:
    kind = _kind(st.st_mode)
    if kind is None:
        return Err(FileError("invalid", "Unsupported file type", path))
    return Ok(
        FileInfo(
            name=posixpath.basename(path),
            path=path,
            kind=kind,
            size=st.st_size,
            mtime_ms=st.st_mtime_ns / 1_000_000,
        )
    )


def _encode(content: str | bytes) -> bytes:
    if isinstance(content, str):
        return node_encodable_text(content).encode("utf-8")
    return bytes(content)


def _closed(what: str, path: str) -> Err[FileError]:
    return Err(FileError("invalid", f"{what} is closed", path))


class LocalTextLineReader:
    """Strict LF lines of one opened file, decoded as the whole file."""

    def __init__(self, fd: int, path: str) -> None:
        self._fd: int | None = fd
        self._path = path
        self._decoder = StreamDecoder()
        self._offset = 0
        # The last decoded chunk, consumed from ``_position`` on; ``_parts``
        # holds the start of a line that runs past earlier chunks. Each
        # character is searched and copied once.
        self._chunk = ""
        self._position = 0
        self._parts: list[str] = []
        self._ended = False

    def read_line(
        self, *, cancel: Cancel | None = None
    ) -> Ok[TextLine | None] | Err[FileError]:
        if (aborted := _aborted(cancel, self._path)) is not None:
            return aborted
        if self._fd is None:
            return _closed("Text line reader", self._path)
        try:
            while True:
                if (line := self._buffered_line()) is not None:
                    return Ok(line)
                if self._ended:
                    return Ok(None)
                # Explicit positions: an aborted read is retried without
                # skipping bytes.
                data = os.pread(self._fd, _LINE_CHUNK, self._offset)
                if (aborted := _aborted(cancel, self._path)) is not None:
                    return aborted
                self._offset += len(data)
                if data:
                    self._chunk = self._decoder.decode(data)
                else:
                    self._chunk = self._decoder.decode()
                    self._ended = True
        except OSError as exc:
            return Err(file_error(exc, self._path))

    def _buffered_line(self) -> TextLine | None:
        """The next line of the decoded text, or ``None`` if it needs more."""

        newline = self._chunk.find("\n", self._position)
        if newline != -1:
            text = self._chunk[self._position : newline]
            self._position = newline + 1
            if self._parts:
                self._parts.append(text)
                text, self._parts = "".join(self._parts), []
            return TextLine(text, True)
        if self._position < len(self._chunk):
            self._parts.append(self._chunk[self._position :])
        self._chunk, self._position = "", 0
        if self._ended and self._parts:
            text, self._parts = "".join(self._parts), []
            return TextLine(text, False)
        return None

    def close(self) -> None:
        fd, self._fd = self._fd, None
        self._chunk, self._position, self._parts = "", 0, []
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


class LocalBinaryReader:
    """Positional reads of one opened regular file."""

    def __init__(self, fd: int, path: str) -> None:
        self._fd: int | None = fd
        self._path = path

    def info(self, *, cancel: Cancel | None = None) -> Ok[FileInfo] | Err[FileError]:
        if (aborted := _aborted(cancel, self._path)) is not None:
            return aborted
        if self._fd is None:
            return _closed("Binary reader", self._path)
        try:
            return _info(self._path, os.fstat(self._fd))
        except OSError as exc:
            return Err(file_error(exc, self._path))

    def read(
        self, offset: int, length: int, *, cancel: Cancel | None = None
    ) -> Ok[bytes] | Err[FileError]:
        if (aborted := _aborted(cancel, self._path)) is not None:
            return aborted
        if self._fd is None:
            return _closed("Binary reader", self._path)
        if not _is_safe(offset) or not _is_safe(length):
            return Err(
                FileError(
                    "invalid",
                    "Offset and length must be non-negative safe integers",
                    self._path,
                )
            )
        chunks: list[bytes] = []
        total = 0
        try:
            while total < length:
                data = os.pread(
                    self._fd, min(length - total, _BINARY_READ_CHUNK), offset + total
                )
                if (aborted := _aborted(cancel, self._path)) is not None:
                    return aborted
                if not data:
                    break
                chunks.append(data)
                total += len(data)
        except OSError as exc:
            return Err(file_error(exc, self._path))
        return Ok(chunks[0] if len(chunks) == 1 else b"".join(chunks))

    def scan_lines(
        self,
        start_line: int,
        end_line: int | None = None,
        *,
        cancel: Cancel | None = None,
    ) -> Ok[LineScan] | Err[FileError]:
        if (aborted := _aborted(cancel, self._path)) is not None:
            return aborted
        if self._fd is None:
            return _closed("Binary reader", self._path)
        try:
            scanner = LineScanner(start_line, end_line)
        except (TypeError, ValueError):
            return Err(FileError("invalid", "Invalid line range", self._path))
        position = 0
        try:
            while True:
                data = os.pread(self._fd, _SCAN_CHUNK, position)
                if (aborted := _aborted(cancel, self._path)) is not None:
                    return aborted
                if not data:
                    return Ok(scanner.finish())
                scanner.push(data)
                position += len(data)
        except OSError as exc:
            return Err(file_error(exc, self._path))

    def close(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


class LocalDirReader:
    """Pages of one directory; entries removed before ``lstat`` are skipped."""

    def __init__(self, entries: Iterator[os.DirEntry[str]], path: str) -> None:
        self._entries = entries
        self._path = path
        self._done = False
        self._closed = False
        # Entries taken for a page that was cancelled or failed; the next
        # call returns them first, so every entry is paged exactly once.
        self._pending: list[FileInfo] = []

    def next(
        self, max_entries: int, *, cancel: Cancel | None = None
    ) -> Ok[DirPage] | Err[FileError]:
        if (aborted := _aborted(cancel, self._path)) is not None:
            return aborted
        if self._closed:
            return _closed("Directory reader", self._path)
        if not _is_safe(max_entries) or max_entries <= 0:
            return Err(
                FileError(
                    "invalid", "maxEntries must be a positive safe integer", self._path
                )
            )
        pending = self._pending
        try:
            while not self._done and len(pending) < max_entries:
                if (aborted := _aborted(cancel, self._path)) is not None:
                    return aborted
                entry = next(self._entries, None)
                if entry is None:
                    self._done = True
                    break
                info = self._entry(entry.name)
                if isinstance(info, Err):
                    return info
                if info is not None:
                    pending.append(info)
        except OSError as exc:
            return Err(file_error(exc, self._path))
        page, self._pending = pending[:max_entries], pending[max_entries:]
        return Ok(DirPage(tuple(page), self._done and not self._pending))

    def _entry(self, name: str) -> FileInfo | Err[FileError] | None:
        entry_path = posixpath.join(self._path, name)
        try:
            st = os.lstat(entry_path)
        except FileNotFoundError:
            # Removed between enumeration and lstat.
            return None
        except OSError as exc:
            return Err(file_error(exc, entry_path))
        info = _info(entry_path, st)
        # Entries of unsupported kinds are skipped.
        return info.value if isinstance(info, Ok) else None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._pending = []
        close = getattr(self._entries, "close", None)
        if close is not None:
            close()


class LocalExecutionEnv:
    """Files and processes of this host, with paths relative to ``cwd``.

    ``shell_path`` replaces the shell lookup; ``shell_env`` is laid over the
    host's environment for every command that inherits it; ``watch`` sets
    the poll interval and the directory limit of watches.
    """

    def __init__(
        self,
        *,
        cwd: str,
        shell_path: str | None = None,
        shell_env: Mapping[str, str] | None = None,
        watch: LocalWatchOptions | None = None,
    ) -> None:
        self._cwd = cwd
        self._shell_path = shell_path
        self._shell_env = None if shell_env is None else dict(shell_env)
        self._watch_options = watch if watch is not None else LocalWatchOptions()
        self._groups = local_shell.CommandGroups()

    @property
    def id(self) -> str:
        """Every local environment sees the same files."""

        return LOCAL_ID

    @property
    def cwd(self) -> str:
        return self._cwd

    def _resolve(self, path: str) -> str:
        return resolve_path(self._cwd, path)

    def absolute_path(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        return Ok(self._resolve(path))

    def join_path(
        self, parts: list[str], *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        return Ok(node_join(parts))

    def read_text_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        data = self.read_binary_file(path, cancel=cancel)
        if isinstance(data, Err):
            return data
        # Node keeps a leading U+FEFF here; only the line readers drop it.
        return Ok(data.value.decode("utf-8", "replace"))

    def read_binary_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[bytes] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            with open(resolved, "rb") as file:
                data = file.read()
        except OSError as exc:
            return Err(file_error(exc, resolved))
        return _aborted(cancel, resolved) or Ok(data)

    def open_text_line_reader(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[TextLineReader] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            fd = os.open(resolved, os.O_RDONLY | os.O_CLOEXEC)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        if (aborted := _aborted(cancel, resolved)) is not None:
            os.close(fd)
            return aborted
        return Ok(LocalTextLineReader(fd, resolved))

    def read_text_lines(
        self,
        path: str,
        *,
        max_lines: int | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[list[str]] | Err[FileError]:
        if max_lines is not None and max_lines <= 0:
            return Ok([])
        opened = self.open_text_line_reader(path, cancel=cancel)
        if isinstance(opened, Err):
            return opened
        reader = opened.value
        lines: list[str] = []
        try:
            while max_lines is None or len(lines) < max_lines:
                line = reader.read_line(cancel=cancel)
                if isinstance(line, Err):
                    return line
                if line.value is None:
                    break
                lines.append(line.value.text)
            return Ok(lines)
        finally:
            reader.close()

    def open_binary_reader(
        self,
        path: str,
        *,
        no_follow: bool = False,
        cancel: Cancel | None = None,
    ) -> Ok[BinaryReader] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        # Nonblocking, so opening a FIFO does not wait for a writer.
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC
        if no_follow:
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(resolved, flags)
        except OSError as exc:
            # O_NOFOLLOW reports a final symbolic link as ELOOP (EMLINK on
            # some BSDs).
            if no_follow and _errno_name(exc) in ("ELOOP", "EMLINK"):
                return Err(
                    FileError("invalid", "Refusing to follow a symbolic link", resolved)
                )
            return Err(file_error(exc, resolved))
        try:
            mode = os.fstat(fd).st_mode
        except OSError as exc:
            os.close(fd)
            return Err(file_error(exc, resolved))
        if not stat.S_ISREG(mode):
            os.close(fd)
            if stat.S_ISDIR(mode):
                return Err(
                    FileError(
                        "is_directory",
                        "EISDIR: illegal operation on a directory, read",
                        resolved,
                    )
                )
            return Err(FileError("invalid", "Not a regular file", resolved))
        if (aborted := _aborted(cancel, resolved)) is not None:
            os.close(fd)
            return aborted
        return Ok(LocalBinaryReader(fd, resolved))

    def _write(
        self, path: str, content: str | bytes, mode: str, cancel: Cancel | None
    ) -> Ok[None] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        data = _encode(content)
        try:
            os.makedirs(posixpath.dirname(resolved), exist_ok=True)
            if (aborted := _aborted(cancel, resolved)) is not None:
                return aborted
            with open(resolved, mode) as file:
                file.write(data)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        return Ok(None)

    def write_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._write(path, content, "wb", cancel)

    def append_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        written = self._write(path, content, "ab", cancel)
        if isinstance(written, Err):
            return written
        return _aborted(cancel, self._resolve(path)) or written

    def _with_rw(
        self, resolved: str, cancel: Cancel | None, size: int | None
    ) -> Ok[None] | Err[FileError]:
        try:
            fd = os.open(resolved, os.O_RDWR | os.O_CLOEXEC)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        try:
            if size is not None:
                os.ftruncate(fd, size)
            else:
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    return Err(FileError("is_directory", "Is a directory", resolved))
                os.fsync(fd)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        return _aborted(cancel, resolved) or Ok(None)

    def truncate_file(
        self, path: str, size: int, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        if not _is_safe(size):
            return Err(
                FileError(
                    "invalid", "File size must be a non-negative safe integer", resolved
                )
            )
        return self._with_rw(resolved, cancel, size)

    def flush_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        return self._with_rw(resolved, cancel, None)

    def flush_dir(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            # O_DIRECTORY refuses anything else at the open: without it a FIFO
            # would block the open until a writer came.
            fd = os.open(resolved, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        try:
            os.fsync(fd)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)
        return _aborted(cancel, resolved) or Ok(None)

    def rename_file(
        self, source: str, destination: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        resolved_source = self._resolve(source)
        resolved_destination = self._resolve(destination)
        if (aborted := _aborted(cancel, resolved_destination)) is not None:
            return aborted
        try:
            os.rename(resolved_source, resolved_destination)
        except OSError as exc:
            return Err(file_error(exc, resolved_source))
        return Ok(None)

    def file_info(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[FileInfo] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            return _info(resolved, os.lstat(resolved))
        except OSError as exc:
            return Err(file_error(exc, resolved))

    def list_dir(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[list[FileInfo]] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            names = os.listdir(resolved)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        infos: list[FileInfo] = []
        for name in names:
            if (aborted := _aborted(cancel, resolved)) is not None:
                return aborted
            entry_path = posixpath.join(resolved, name)
            try:
                info = _info(entry_path, os.lstat(entry_path))
            except FileNotFoundError:
                continue  # Removed between enumeration and lstat.
            except OSError as exc:
                return Err(file_error(exc, entry_path))
            if isinstance(info, Ok):
                infos.append(info.value)
        return Ok(infos)

    def open_dir_reader(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[DirReader] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            entries = os.scandir(resolved)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        if (aborted := _aborted(cancel, resolved)) is not None:
            entries.close()
            return aborted
        return Ok(LocalDirReader(entries, resolved))

    def watch(
        self,
        targets: Sequence[WatchTarget],
        on_change: OnChange,
        *,
        cancel: Cancel | None = None,
    ) -> Ok[FileWatcher] | Err[FileError]:
        """Watch ``targets`` by polling (``local_watch``); the first snapshot
        is taken before this returns. ``on_change`` runs on the watcher's
        thread."""

        if (aborted := _aborted(cancel)) is not None:
            return aborted
        try:
            watcher = PollingWatcher.open(
                resolve_targets(targets, self._resolve), on_change, self._watch_options
            )
        except BudgetExceeded as exc:
            return Err(FileError("invalid", str(exc)))
        except OSError as exc:
            return Err(file_error(exc, None))
        if (aborted := _aborted(cancel)) is not None:
            watcher.stop()
            return aborted
        return Ok(watcher)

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
        """The bounded listing of a directory tree (``list_files``)."""

        resolved = self._resolve(path)
        options = list_options(
            resolved,
            hidden=hidden,
            gitignore=gitignore,
            exclude=exclude,
            max_entries=max_entries,
            max_bytes=max_bytes,
            timeout_ms=timeout_ms,
        )
        if isinstance(options, Err):
            return options
        listed = list_tree(resolved, options.value, cancel=cancel)
        if isinstance(listed, OSError):
            return Err(file_error(listed, resolved))
        return listed

    def canonical_path(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            return Ok(os.path.realpath(resolved, strict=True))
        except OSError as exc:
            return Err(file_error(exc, resolved))

    def exists(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[bool] | Err[FileError]:
        result = self.file_info(path, cancel=cancel)
        if isinstance(result, Ok):
            return Ok(True)
        if result.error.code == "not_found":
            return Ok(False)
        return result

    def create_dir(
        self, path: str, *, recursive: bool = True, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            if recursive:
                os.makedirs(resolved, exist_ok=True)
            else:
                os.mkdir(resolved)
        except OSError as exc:
            return Err(file_error(exc, resolved))
        return Ok(None)

    def remove(
        self,
        path: str,
        *,
        recursive: bool = False,
        force: bool = False,
        cancel: Cancel | None = None,
    ) -> Ok[None] | Err[FileError]:
        resolved = self._resolve(path)
        if (aborted := _aborted(cancel, resolved)) is not None:
            return aborted
        try:
            st = os.lstat(resolved)
        except FileNotFoundError as exc:
            return Ok(None) if force else Err(file_error(exc, resolved))
        except OSError as exc:
            return Err(file_error(exc, resolved))
        try:
            if stat.S_ISDIR(st.st_mode):
                if not recursive:
                    # Node's rm refuses with ERR_FS_EISDIR, which Pi maps to unknown.
                    return Err(FileError("unknown", "Path is a directory", resolved))
                shutil.rmtree(resolved)
            else:
                os.unlink(resolved)
        except FileNotFoundError as exc:
            return Ok(None) if force else Err(file_error(exc, resolved))
        except OSError as exc:
            return Err(file_error(exc, resolved))
        return Ok(None)

    def create_temp_dir(
        self, prefix: str | None = None, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        if (aborted := _aborted(cancel)) is not None:
            return aborted
        try:
            return Ok(
                tempfile.mkdtemp(
                    prefix="tmp-" if prefix is None else prefix,
                    dir=tempfile.gettempdir(),
                )
            )
        except OSError as exc:
            return Err(file_error(exc, None))

    def create_temp_file(
        self,
        *,
        prefix: str | None = None,
        suffix: str | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[str] | Err[FileError]:
        directory = self.create_temp_dir("tmp-", cancel=cancel)
        if isinstance(directory, Err):
            return directory
        file_path = posixpath.join(
            directory.value, f"{prefix or ''}{uuid.uuid4()}{suffix or ''}"
        )
        try:
            with open(file_path, "xb"):
                pass
        except OSError as exc:
            return Err(file_error(exc, file_path))
        return Ok(file_path)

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
        """Run a command (see ``local_shell``); every chunk is delivered, so
        ``window`` is ignored, as Pi's Node environment ignores it."""

        return local_shell.run(
            self._groups,
            command,
            create_temp_file=lambda prefix, suffix: self.create_temp_file(
                prefix=prefix, suffix=suffix
            ),
            shell_path=self._shell_path,
            base_env=self._shell_env,
            directory=self._resolve(cwd) if cwd else self._cwd,
            extra_env=env,
            inherit_env=inherit_env,
            timeout=timeout,
            on_output=on_output,
            spill=spill,
            cancel=cancel,
        )

    def cleanup(self) -> None:
        """Kill every command this environment still runs (best effort);
        temporary and spill files stay."""

        self._groups.kill_all()


__all__ = [
    "LOCAL_ID",
    "LocalBinaryReader",
    "LocalDirReader",
    "LocalExecutionEnv",
    "LocalTextLineReader",
    "file_error",
    "node_join",
    "resolve_path",
]
