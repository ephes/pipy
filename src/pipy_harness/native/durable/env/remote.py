"""The fake remote execution environment (DE32b4).

A second adapter of Pi's ``ExecutionEnv``, for tests and for tools that
must not assume a local file system. :meth:`FakeRemote.start` spawns the
server (``remote_server``) as a child Python process; every request,
result and error crosses the pipes as a JSON line (``remote_wire``) and
cancellation is a message. The server serves this host's files and
commands, but under its own file-system ``id``: environments of one
remote share it, two remotes never do, and neither is the local id, so a
mutation queue keyed by id and canonical path (DE33d) treats each remote
as its own file namespace.

* Calls are synchronous on the caller's thread (DE32b decision 1). While a
  call waits, a set ``cancel`` sends one ``cancel`` message; the remote
  answers ``aborted`` as the local environment does.
* ``on_output`` runs on the calling thread. With a ``window`` the remote
  omits what the caller would drop and reports it as ``info.skipped``
  (``output_window``); without one every chunk arrives. A callback that
  raises cancels the command and ends the call with ``callback_error``.
* Readers live in the remote; the client holds their handles.
* When the remote dies, every pending call and every later one answers
  ``unknown`` ("The remote environment is gone"). Nothing reconnects by
  itself: :meth:`FakeRemote.reconnect` starts a new server (DE32b5), after
  which the environments work again, while readers and commands of the
  dead server stay gone.
* ``watch`` runs a polling watch in the remote; its changes cross as
  ``change`` messages. After a reconnect every watch is established again
  on the new server and reports ``overflow``: what changed meanwhile was
  not watched.
* :meth:`FakeRemote.close` ends the server's stdin; the server kills the
  commands it still runs, stops its watches and exits.
"""

from __future__ import annotations

import itertools
import queue
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import IO, Any, Literal

from pipy_harness.native.durable.env.line_scan import LineScan
from pipy_harness.native.durable.env.list_files import list_options
from pipy_harness.native.durable.env.local import resolve_path
from pipy_harness.native.durable.env.local_shell import resolve_timeout
from pipy_harness.native.durable.env.local_watch import LocalWatchOptions
from pipy_harness.native.durable.env.output_window import window_error
from pipy_harness.native.durable.env.remote_wire import (
    Handle,
    decode_change,
    decode_error,
    decode_skip,
    decode_value,
    dump_line,
    encode_targets,
    encode_value,
    load_line,
)
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    FileError,
    Ok,
)
from pipy_harness.native.durable.env.types import (
    BinaryReader,
    Cancel,
    DirPage,
    DirReader,
    FailedChange,
    FileChange,
    FileInfo,
    FileListing,
    FileWatcher,
    OnChange,
    OnOutput,
    OverflowChange,
    ShellExecResult,
    ShellOutputInfo,
    ShellOutputWindow,
    ShellSpillOptions,
    TextLine,
    TextLineReader,
    WatchTarget,
)

GONE_MESSAGE = "The remote environment is gone"
SERVER_MODULE = "pipy_harness.native.durable.env.remote_server"
# How often a waiting call checks its cancel event.
_POLL = 0.02
_CLOSE_TIMEOUT = 5.0

# Put in a call's queue when the remote dies.
_GONE: dict[str, Any] = {"type": "gone"}

OnMessage = Callable[[dict[str, Any]], None]


class _Connection:
    """One server process and the pipes to it."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        on_change: Callable[[_Connection, dict[str, Any]], None],
    ) -> None:
        self._process = process
        self._on_change = on_change
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pending: dict[int, queue.SimpleQueue[dict[str, Any]]] = {}
        self._ids = itertools.count(1)
        self._gone = False
        assert process.stdout is not None
        self._reader = threading.Thread(
            target=self._read, args=(process.stdout,), daemon=True
        )
        self._reader.start()

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def alive(self) -> bool:
        with self._lock:
            return not self._gone and self._process.poll() is None

    def close(self) -> None:
        stdin = self._process.stdin
        with self._write_lock:
            if stdin is not None and not stdin.closed:
                try:
                    stdin.close()
                except OSError:
                    pass
        try:
            self._process.wait(_CLOSE_TIMEOUT)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._reader.join(_CLOSE_TIMEOUT)
        self._fail_all()

    def send(self, message: dict[str, Any]) -> bool:
        line = dump_line(message)
        stdin = self._process.stdin
        with self._write_lock:
            if stdin is None or stdin.closed:
                return False
            try:
                stdin.write(line)
                stdin.flush()
            except OSError:
                return False
        return True

    def _read(self, stdout: IO[bytes]) -> None:
        try:
            for line in stdout:
                message = load_line(line)
                if message.get("type") == "change":
                    self._on_change(self, message)
                    continue
                with self._lock:
                    pending = self._pending.get(message.get("id", -1))
                if pending is not None:
                    pending.put(message)
        except (OSError, ValueError):
            pass
        finally:
            self._fail_all()

    def _fail_all(self) -> None:
        with self._lock:
            self._gone = True
            pending = list(self._pending.values())
        for waiting in pending:
            waiting.put(_GONE)

    def call(
        self,
        op: str,
        args: dict[str, Any],
        *,
        env: str | None = None,
        handle: int | None = None,
        cancel: Cancel | None,
        on_message: OnMessage | None = None,
    ) -> dict[str, Any] | None:
        """Send one call and wait for its result; ``None`` once the remote
        is gone. ``on_message`` gets the call's other messages."""

        answers: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        with self._lock:
            if self._gone:
                return None
            request_id = next(self._ids)
            self._pending[request_id] = answers
        try:
            cancelled = cancel is not None and cancel.is_set()
            sent = self.send(
                {
                    "type": "call",
                    "id": request_id,
                    "op": op,
                    "env": env,
                    "handle": handle,
                    "args": encode_value(args),
                    "cancelled": cancelled,
                }
            )
            if not sent:
                return None
            while True:
                watching = cancel is not None and not cancelled
                try:
                    message = answers.get(timeout=_POLL if watching else None)
                except queue.Empty:
                    message = None
                # Checked on every wake, so a steady stream of output
                # cannot keep the cancel from being sent.
                if watching and cancel is not None and cancel.is_set():
                    cancelled = True
                    self.cancel(request_id)
                if message is None:
                    continue
                if message is _GONE:
                    return None
                if message["type"] == "result":
                    return message
                if on_message is not None:
                    on_message(message)
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def cancel(self, request_id: int) -> None:
        self.send({"type": "cancel", "id": request_id})


def _spawn(python: str, fs_id: str) -> tuple[subprocess.Popen[bytes], str]:
    process = subprocess.Popen(  # noqa: S603 - this interpreter, a fixed module
        [python, "-m", SERVER_MODULE, fs_id],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    assert process.stdout is not None
    line = process.stdout.readline()
    try:
        hello = load_line(line)
    except ValueError as exc:
        process.kill()
        process.wait()
        raise RuntimeError("The fake remote server did not start") from exc
    return process, hello["fs_id"]


class FakeRemote:
    """The connection to one fake remote server (a child process); after
    :meth:`reconnect`, to the server that replaced it."""

    def __init__(
        self, process: subprocess.Popen[bytes], fs_id: str, python: str
    ) -> None:
        self._id = fs_id
        self._python = python
        self._lock = threading.Lock()
        self._reconnect_lock = threading.Lock()
        self._envs = itertools.count(1)
        self._watch_keys = itertools.count(1)
        # The ``open`` message of every environment, sent again on reconnect.
        self._opened: dict[str, dict[str, Any]] = {}
        self._watchers: dict[str, RemoteWatcher] = {}
        self._closed = False
        self._connection = _Connection(process, self._on_change)

    @classmethod
    def start(
        cls, *, fs_id: str | None = None, python: str = sys.executable
    ) -> FakeRemote:
        """Spawn a server serving this host under ``fs_id`` (default a new
        ``fake-remote:<uuid>``) and wait for its greeting."""

        name = fs_id if fs_id is not None else f"fake-remote:{uuid.uuid4().hex}"
        process, served = _spawn(python, name)
        return cls(process, served, python)

    @property
    def id(self) -> str:
        """The file-system id of every environment of this remote."""

        return self._id

    @property
    def pid(self) -> int:
        return self.connection().pid

    @property
    def alive(self) -> bool:
        return self.connection().alive

    def connection(self) -> _Connection:
        with self._lock:
            return self._connection

    def env(
        self,
        *,
        cwd: str,
        shell_path: str | None = None,
        shell_env: Mapping[str, str] | None = None,
        watch: LocalWatchOptions | None = None,
    ) -> RemoteExecutionEnv:
        """An environment of this remote with paths relative to ``cwd``;
        ``watch`` sets the remote's poll interval and directory limit."""

        env_id = f"e{next(self._envs)}"
        message = {
            "type": "open",
            "env": env_id,
            "cwd": cwd,
            "shell_path": shell_path,
            "shell_env": None if shell_env is None else dict(shell_env),
            "watch": None
            if watch is None
            else [watch.poll_interval_ms, watch.max_directories],
        }
        # Sent under the lock, so a reconnect either sends it again or
        # already serves it.
        with self._lock:
            self._opened[env_id] = message
            self._connection.send(message)
        return RemoteExecutionEnv(self, env_id, cwd)

    def reconnect(self) -> None:
        """Start a new server in place of a dead one (a restarted remote
        daemon). Environments keep working; readers, calls and commands of
        the dead server stay gone. Every watch is established again on the
        new server and then reports ``overflow``, or ``failed`` when it
        cannot be."""

        with self._reconnect_lock:
            with self._lock:
                if self._closed:
                    raise RuntimeError("The remote is closed")
                if self._connection.alive:
                    raise RuntimeError("The remote is still connected")
            process, _ = _spawn(self._python, self._id)
            connection = _Connection(process, self._on_change)
            with self._lock:
                closed = self._closed
                if not closed:
                    # Every environment is opened before any call can use
                    # the new server.
                    for message in self._opened.values():
                        connection.send(message)
                    self._connection = connection
                    watchers = list(self._watchers.values())
            if closed:
                connection.close()
                raise RuntimeError("The remote is closed")
            for watcher in watchers:
                watcher._rewatch(connection)

    def close(self) -> None:
        """End the server's input: it kills its commands, stops its watches
        and exits. Calls still pending then answer ``unknown``; closing twice
        is harmless. Watchers stay silent until stopped."""

        with self._lock:
            self._closed = True
            connection = self._connection
        connection.close()

    def call(
        self,
        op: str,
        args: dict[str, Any],
        *,
        env: str | None = None,
        handle: int | None = None,
        cancel: Cancel | None,
        on_message: OnMessage | None = None,
    ) -> dict[str, Any] | None:
        """A call on the current server (see :meth:`_Connection.call`)."""

        return self.connection().call(
            op, args, env=env, handle=handle, cancel=cancel, on_message=on_message
        )

    # Watches.

    def _watch_key(self) -> str:
        return f"w{next(self._watch_keys)}"

    def _register(self, watcher: RemoteWatcher) -> None:
        with self._lock:
            self._watchers[watcher.key] = watcher

    def _unregister(self, watcher: RemoteWatcher) -> None:
        with self._lock:
            if self._watchers.get(watcher.key) is watcher:
                del self._watchers[watcher.key]

    def _on_change(self, connection: _Connection, message: dict[str, Any]) -> None:
        with self._lock:
            watcher = self._watchers.get(message.get("watch", ""))
        if watcher is not None:
            watcher._receive(connection, decode_change(message["change"]))


class RemoteWatcher:
    """A watch the remote runs (it polls); ``on_change`` runs on this
    watcher's own thread, in the order the remote reported."""

    def __init__(
        self,
        remote: FakeRemote,
        env_id: str,
        targets: list[WatchTarget],
        on_change: OnChange,
    ) -> None:
        self._remote = remote
        self._env = env_id
        self._targets = targets
        self._on_change = on_change
        self.key = remote._watch_key()
        self._connection: _Connection | None = None
        self._lock = threading.Lock()
        # Held while the watch is established and while it is stopped, so an
        # ``unwatch`` never overtakes the ``watch`` it ends.
        self._establish_lock = threading.Lock()
        # Held while a call runs, as the local watcher's (``local_watch``).
        self._deliver_lock = threading.RLock()
        self._stopped = False
        self._queue: queue.SimpleQueue[FileChange | None] = queue.SimpleQueue()
        self._thread = threading.Thread(
            target=self._run, name="pipy-remote-watch", daemon=True
        )

    @property
    def mode(self) -> Literal["polling"]:
        return "polling"

    def _watch(
        self, connection: _Connection, cancel: Cancel | None
    ) -> Ok[None] | Err[FileError]:
        with self._establish_lock:
            if self._stopped:
                return Err(FileError("invalid", "The watcher is stopped"))
            return self._establish(connection, cancel)

    def _establish(
        self, connection: _Connection, cancel: Cancel | None
    ) -> Ok[None] | Err[FileError]:
        with self._lock:
            self._connection = connection
        answer = connection.call(
            "watch",
            {"key": self.key, "targets": encode_targets(self._targets)},
            env=self._env,
            cancel=cancel,
        )
        result = _file_result(answer)
        if isinstance(result, Err):
            with self._lock:
                self._connection = None
            return result
        return Ok(None)

    def _open(self, cancel: Cancel | None) -> Ok[None] | Err[FileError]:
        # Under the reconnect lock: a reconnect either runs before (this
        # watch starts on the new server) or after (it establishes this
        # watch again), never in between.
        with self._remote._reconnect_lock:
            self._remote._register(self)
            opened = self._watch(self._remote.connection(), cancel)
            if isinstance(opened, Err):
                self._remote._unregister(self)
        if isinstance(opened, Err):
            return opened
        self._thread.start()
        return opened

    def _rewatch(self, connection: _Connection) -> None:
        opened = self._watch(connection, None)
        if self._stopped:
            return
        self._queue.put(
            OverflowChange() if isinstance(opened, Ok) else FailedChange(opened.error)
        )

    def _receive(self, connection: _Connection, change: FileChange) -> None:
        with self._lock:
            current = connection is self._connection
        if current:
            self._queue.put(change)

    def _run(self) -> None:
        while True:
            change = self._queue.get()
            if change is None:
                return
            with self._deliver_lock:
                if self._stopped:
                    return
                try:
                    self._on_change(change)
                except Exception:  # noqa: BLE001, S110 - a raising callback must not stop watching
                    pass
                if isinstance(change, FailedChange):
                    self._stopped = True
            if isinstance(change, FailedChange):
                self._remote._unregister(self)
                return

    def stop(self) -> None:
        """Stop watching here and in the remote; idempotent."""

        with self._deliver_lock:
            if self._stopped and not self._thread.is_alive():
                return
            self._stopped = True
        self._remote._unregister(self)
        self._queue.put(None)
        with self._establish_lock:
            with self._lock:
                connection, self._connection = self._connection, None
            if connection is not None:
                connection.call(
                    "unwatch", {"key": self.key}, env=self._env, cancel=None
                )
        if threading.current_thread() is not self._thread and self._thread.is_alive():
            self._thread.join()


def _gone_file() -> Err[FileError]:
    return Err(FileError("unknown", GONE_MESSAGE))


def _file_result(answer: dict[str, Any] | None) -> Ok[Any] | Err[FileError]:
    if answer is None:
        return _gone_file()
    if "error" in answer:
        error = decode_error(answer["error"])
        if isinstance(error, FileError):
            return Err(error)
        return Err(FileError("unknown", error.message))
    return Ok(decode_value(answer["ok"]))


class _RemoteReader:
    """A reader the remote holds; closed locally first, so a closed reader
    answers ``invalid`` even after the remote died. It belongs to the server
    that opened it: after a reconnect it answers ``unknown``."""

    _what = "Reader"

    def __init__(self, remote: _Connection, handle: Handle) -> None:
        self._remote = remote
        self._handle = handle.id
        self._path = handle.path
        self._closed = False

    def _call(
        self, op: str, args: dict[str, Any], cancel: Cancel | None
    ) -> Ok[Any] | Err[FileError]:
        if cancel is not None and cancel.is_set():
            return Err(FileError("aborted", "aborted", self._path))
        if self._closed:
            return Err(FileError("invalid", f"{self._what} is closed", self._path))
        return _file_result(
            self._remote.call(op, args, handle=self._handle, cancel=cancel)
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._remote.call("close", {}, handle=self._handle, cancel=None)


class RemoteTextLineReader(_RemoteReader):
    _what = "Text line reader"

    def read_line(
        self, *, cancel: Cancel | None = None
    ) -> Ok[TextLine | None] | Err[FileError]:
        return self._call("read_line", {}, cancel)


class RemoteBinaryReader(_RemoteReader):
    _what = "Binary reader"

    def info(self, *, cancel: Cancel | None = None) -> Ok[FileInfo] | Err[FileError]:
        return self._call("info", {}, cancel)

    def read(
        self, offset: int, length: int, *, cancel: Cancel | None = None
    ) -> Ok[bytes] | Err[FileError]:
        return self._call("read", {"offset": offset, "length": length}, cancel)

    def scan_lines(
        self,
        start_line: int,
        end_line: int | None = None,
        *,
        cancel: Cancel | None = None,
    ) -> Ok[LineScan] | Err[FileError]:
        return self._call(
            "scan_lines", {"start_line": start_line, "end_line": end_line}, cancel
        )


class RemoteDirReader(_RemoteReader):
    _what = "Directory reader"

    def next(
        self, max_entries: int, *, cancel: Cancel | None = None
    ) -> Ok[DirPage] | Err[FileError]:
        return self._call("next", {"max_entries": max_entries}, cancel)


class RemoteExecutionEnv:
    """Files and commands of a fake remote, with paths relative to ``cwd``."""

    def __init__(self, remote: FakeRemote, env_id: str, cwd: str) -> None:
        self._remote = remote
        self._env = env_id
        self._cwd = cwd

    @property
    def id(self) -> str:
        return self._remote.id

    @property
    def cwd(self) -> str:
        return self._cwd

    def _file(
        self, op: str, cancel: Cancel | None, **args: Any
    ) -> Ok[Any] | Err[FileError]:
        return _file_result(self._remote.call(op, args, env=self._env, cancel=cancel))

    def _open(
        self,
        op: str,
        reader: type[_RemoteReader],
        cancel: Cancel | None,
        **args: Any,
    ) -> Ok[Any] | Err[FileError]:
        connection = self._remote.connection()
        opened = _file_result(connection.call(op, args, env=self._env, cancel=cancel))
        if isinstance(opened, Err):
            return opened
        return Ok(reader(connection, opened.value))

    def absolute_path(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        return self._file("absolute_path", cancel, path=path)

    def join_path(
        self, parts: list[str], *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        return self._file("join_path", cancel, parts=list(parts))

    def read_text_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        return self._file("read_text_file", cancel, path=path)

    def open_text_line_reader(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[TextLineReader] | Err[FileError]:
        return self._open(
            "open_text_line_reader", RemoteTextLineReader, cancel, path=path
        )

    def read_text_lines(
        self,
        path: str,
        *,
        max_lines: int | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[list[str]] | Err[FileError]:
        return self._file("read_text_lines", cancel, path=path, max_lines=max_lines)

    def read_binary_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[bytes] | Err[FileError]:
        return self._file("read_binary_file", cancel, path=path)

    def open_binary_reader(
        self,
        path: str,
        *,
        no_follow: bool = False,
        cancel: Cancel | None = None,
    ) -> Ok[BinaryReader] | Err[FileError]:
        return self._open(
            "open_binary_reader",
            RemoteBinaryReader,
            cancel,
            path=path,
            no_follow=no_follow,
        )

    def write_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._file("write_file", cancel, path=path, content=content)

    def append_file(
        self, path: str, content: str | bytes, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._file("append_file", cancel, path=path, content=content)

    def truncate_file(
        self, path: str, size: int, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._file("truncate_file", cancel, path=path, size=size)

    def flush_file(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._file("flush_file", cancel, path=path)

    def flush_dir(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._file("flush_dir", cancel, path=path)

    def rename_file(
        self, source: str, destination: str, *, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._file("rename_file", cancel, source=source, destination=destination)

    def file_info(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[FileInfo] | Err[FileError]:
        return self._file("file_info", cancel, path=path)

    def list_dir(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[list[FileInfo]] | Err[FileError]:
        return self._file("list_dir", cancel, path=path)

    def open_dir_reader(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[DirReader] | Err[FileError]:
        return self._open("open_dir_reader", RemoteDirReader, cancel, path=path)

    def watch(
        self,
        targets: Sequence[WatchTarget],
        on_change: OnChange,
        *,
        cancel: Cancel | None = None,
    ) -> Ok[FileWatcher] | Err[FileError]:
        """Watch ``targets`` in the remote (it polls, as the local
        environment does); coverage is established when this returns.
        ``on_change`` runs on the watcher's own thread."""

        if cancel is not None and cancel.is_set():
            return Err(FileError("aborted", "aborted"))
        watcher = RemoteWatcher(self._remote, self._env, list(targets), on_change)
        opened = watcher._open(cancel)
        if isinstance(opened, Err):
            return opened
        if cancel is not None and cancel.is_set():
            watcher.stop()
            return Err(FileError("aborted", "aborted"))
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
        """Walked in the remote; the options are checked here first, as
        Pi's client checks them before it asks its daemon."""

        options = list_options(
            resolve_path(self._cwd, path),
            hidden=hidden,
            gitignore=gitignore,
            exclude=exclude,
            max_entries=max_entries,
            max_bytes=max_bytes,
            timeout_ms=timeout_ms,
        )
        if isinstance(options, Err):
            return options
        checked = options.value
        return self._file(
            "list_files",
            cancel,
            path=path,
            hidden=checked.hidden,
            gitignore=checked.gitignore,
            exclude=list(checked.exclude),
            max_entries=checked.max_entries,
            max_bytes=checked.max_bytes,
            timeout_ms=checked.timeout_ms,
        )

    def canonical_path(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        return self._file("canonical_path", cancel, path=path)

    def exists(
        self, path: str, *, cancel: Cancel | None = None
    ) -> Ok[bool] | Err[FileError]:
        return self._file("exists", cancel, path=path)

    def create_dir(
        self, path: str, *, recursive: bool = True, cancel: Cancel | None = None
    ) -> Ok[None] | Err[FileError]:
        return self._file("create_dir", cancel, path=path, recursive=recursive)

    def remove(
        self,
        path: str,
        *,
        recursive: bool = False,
        force: bool = False,
        cancel: Cancel | None = None,
    ) -> Ok[None] | Err[FileError]:
        return self._file("remove", cancel, path=path, recursive=recursive, force=force)

    def create_temp_dir(
        self, prefix: str | None = None, *, cancel: Cancel | None = None
    ) -> Ok[str] | Err[FileError]:
        return self._file("create_temp_dir", cancel, prefix=prefix)

    def create_temp_file(
        self,
        *,
        prefix: str | None = None,
        suffix: str | None = None,
        cancel: Cancel | None = None,
    ) -> Ok[str] | Err[FileError]:
        return self._file("create_temp_file", cancel, prefix=prefix, suffix=suffix)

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
        """Run a command in the remote (see ``local_shell``); with a
        ``window`` the remote omits what the caller would drop."""

        if cancel is not None and cancel.is_set():
            return Err(ExecutionError("aborted", "aborted"))
        seconds = resolve_timeout(timeout)
        if isinstance(seconds, Err):
            return seconds
        if window is not None and (reason := window_error(window)) is not None:
            return Err(ExecutionError("unknown", f"Invalid output window: {reason}"))
        connection = self._remote.connection()
        state = _Output(connection, on_output)
        answer = connection.call(
            "exec",
            {
                "command": command if isinstance(command, str) else list(command),
                "cwd": cwd,
                "env": None if env is None else dict(env),
                "inherit_env": inherit_env,
                "timeout": seconds.value,
                "spill": None
                if spill is None
                else [spill.after_bytes, spill.after_lines],
                "window": None
                if window is None
                else [
                    window.max_bytes,
                    window.max_lines,
                    window.min_interval_ms,
                    window.bytes_per_second,
                ],
            },
            env=self._env,
            cancel=cancel,
            on_message=state.receive,
        )
        if state.callback_error is not None:
            return Err(state.callback_error)
        if answer is None:
            return Err(ExecutionError("unknown", GONE_MESSAGE))
        if "error" in answer:
            error = decode_error(answer["error"])
            if isinstance(error, ExecutionError):
                return Err(error)
            return Err(ExecutionError("unknown", error.message))
        result: ShellExecResult = decode_value(answer["ok"])
        return Ok(result)

    def cleanup(self) -> None:
        """Kill every command this environment still runs in the remote
        (best effort; a dead remote has nothing to kill)."""

        self._remote.call("cleanup", {}, env=self._env, cancel=None)


class _Output:
    """Delivers one command's output messages to ``on_output``."""

    def __init__(self, remote: _Connection, on_output: OnOutput | None) -> None:
        self._remote = remote
        self._on_output = on_output
        self.callback_error: ExecutionError | None = None

    def receive(self, message: dict[str, Any]) -> None:
        if (
            message["type"] != "output"
            or self._on_output is None
            or self.callback_error is not None
        ):
            return
        info = ShellOutputInfo(message["stream"], decode_skip(message["skipped"]))
        try:
            self._on_output(message["text"], info)
        except Exception as exc:  # noqa: BLE001 - Pi callback_error
            self.callback_error = ExecutionError("callback_error", str(exc))
            self.callback_error.__cause__ = exc
            self._remote.cancel(message["id"])


__all__ = [
    "GONE_MESSAGE",
    "FakeRemote",
    "RemoteBinaryReader",
    "RemoteDirReader",
    "RemoteExecutionEnv",
    "RemoteTextLineReader",
    "RemoteWatcher",
]
