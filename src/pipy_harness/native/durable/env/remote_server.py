"""The server of the fake remote environment (DE32b4), a child process.

``python -m pipy_harness.native.durable.env.remote_server <fs_id>`` reads
requests from stdin and writes answers to stdout, one JSON object per line
(``remote_wire``). It serves this host's files and commands through
:class:`LocalExecutionEnv` instances, one per ``open``ed environment, and
holds the readers they open. Each call runs on its own thread, so a
``cancel`` message reaches a call while it runs and calls do not wait for
each other.

``exec`` forwards every decoded chunk as an ``output`` message, or with a
``window`` samples the output (``output_window``): the first sample goes
at once, each later one waits ``min_interval_ms`` and its predecessor's
size at ``bytes_per_second``, and what the caller would drop is omitted
and reported as ``skipped``. The last sample goes before the result.

``watch`` runs a polling watch of the server's local environment under
the key the client chose; each change crosses as a ``change`` message with
that key, and ``unwatch`` stops it.

When stdin ends (the client closed it or died) the server stops its
watches, kills every command it still runs and exits.
"""

from __future__ import annotations

import itertools
import os
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, BinaryIO

from pipy_harness.native.durable.env.local import LocalExecutionEnv, resolve_path
from pipy_harness.native.durable.env.local_watch import LocalWatchOptions
from pipy_harness.native.durable.env.output_window import OutputWindowBuffer
from pipy_harness.native.durable.env.remote_wire import (
    Handle,
    decode_targets,
    decode_value,
    dump_line,
    encode_change,
    encode_error,
    encode_skip,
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
    DirReader,
    FileChange,
    FileWatcher,
    OnOutput,
    OutputStream,
    ShellOutputInfo,
    ShellOutputWindow,
    ShellSpillOptions,
    TextLineReader,
)

# How long the exit waits for calls still running after the kill.
_EXIT_GRACE = 1.0

Send = Callable[[dict[str, Any]], None]
Reader = TextLineReader | BinaryReader | DirReader


class _Sampler:
    """Sends one command's windowed output at the window's pace."""

    def __init__(self, send: Send, request_id: int, window: ShellOutputWindow) -> None:
        self._send = send
        self._id = request_id
        self._window = window
        self._buffer = OutputWindowBuffer(window)
        self._condition = threading.Condition()
        self._done = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def push(self, text: str, info: ShellOutputInfo) -> None:
        with self._condition:
            self._buffer.push(text, info.stream)
            self._condition.notify()

    def finish(self) -> None:
        """Send what is pending and stop."""

        with self._condition:
            self._done = True
            self._condition.notify()
        self._thread.join()

    def _pause(self, size: int) -> float:
        return max(
            self._window.min_interval_ms / 1000,
            size / self._window.bytes_per_second,
        )

    def _run(self) -> None:
        next_at = time.monotonic()
        while True:
            with self._condition:
                while not self._done and self._buffer.pending_bytes() == 0:
                    self._condition.wait()
                while not self._done and (wait := next_at - time.monotonic()) > 0:
                    self._condition.wait(wait)
                deliveries = self._buffer.take()
                done = self._done
            size = 0
            for text, stream, skipped in deliveries:
                size += len(text.encode("utf-8", "surrogatepass"))
                self._send(
                    {
                        "type": "output",
                        "id": self._id,
                        "text": text,
                        "stream": stream,
                        "skipped": encode_skip(skipped),
                    }
                )
            if done:
                return
            next_at = time.monotonic() + self._pause(size)


class _Server:
    def __init__(self, fs_id: str, out: BinaryIO) -> None:
        self._fs_id = fs_id
        self._out = out
        self._write_lock = threading.Lock()
        self._lock = threading.Lock()
        self._envs: dict[str, LocalExecutionEnv] = {}
        self._readers: dict[int, Reader] = {}
        self._watchers: dict[str, FileWatcher] = {}
        self._handles = itertools.count(1)
        self._cancels: dict[int, Cancel] = {}
        self._calls: set[threading.Thread] = set()

    def send(self, message: dict[str, Any]) -> None:
        line = dump_line(message)
        with self._write_lock:
            try:
                self._out.write(line)
                self._out.flush()
            except OSError:
                pass  # The client is gone; stdin ends next.

    def serve(self, lines: BinaryIO) -> None:
        self.send({"type": "hello", "fs_id": self._fs_id})
        for line in lines:
            message = load_line(line)
            kind = message["type"]
            if kind == "open":
                watch = message.get("watch")
                env = LocalExecutionEnv(
                    cwd=message["cwd"],
                    shell_path=message.get("shell_path"),
                    shell_env=message.get("shell_env"),
                    watch=None if watch is None else LocalWatchOptions(*watch),
                )
                with self._lock:
                    self._envs[message["env"]] = env
            elif kind == "cancel":
                with self._lock:
                    cancel = self._cancels.get(message["id"])
                if cancel is not None:
                    cancel.set()
            elif kind == "call":
                self._start(message)
        self._shutdown()

    def _start(self, message: dict[str, Any]) -> None:
        cancel = threading.Event()
        if message.get("cancelled"):
            cancel.set()
        thread = threading.Thread(
            target=self._call, args=(message, cancel), daemon=True
        )
        with self._lock:
            # Registered before the next line is read, so a cancel that
            # follows the call always finds it.
            self._cancels[message["id"]] = cancel
            self._calls.add(thread)
        thread.start()

    def _call(self, message: dict[str, Any], cancel: Cancel) -> None:
        request_id = message["id"]
        try:
            result = self._dispatch(message, cancel)
            if isinstance(result, Err):
                answer = {"error": encode_error(result.error)}
            else:
                answer = {"ok": encode_value(result.value)}
        except Exception as exc:  # noqa: BLE001 - every failure crosses as data
            kind = "execution" if message.get("op") == "exec" else "file"
            answer = {
                "error": {
                    "kind": kind,
                    "code": "unknown",
                    "message": str(exc) or type(exc).__name__,
                }
            }
        finally:
            with self._lock:
                self._cancels.pop(request_id, None)
                self._calls.discard(threading.current_thread())
        self.send({"type": "result", "id": request_id, **answer})

    def _dispatch(
        self, message: dict[str, Any], cancel: Cancel
    ) -> Ok[object] | Err[FileError | ExecutionError]:
        op: str = message["op"]
        args: dict[str, Any] = decode_value(message.get("args") or {})
        if message.get("handle") is not None:
            return self._reader_call(op, message["handle"], args, cancel)
        with self._lock:
            env = self._envs[message["env"]]
        if op == "exec":
            return self._exec(env, message["id"], args, cancel)
        if op == "cleanup":
            env.cleanup()
            return Ok(None)
        if op == "watch":
            return self._watch(env, args["key"], args["targets"], cancel)
        if op == "unwatch":
            with self._lock:
                watcher = self._watchers.pop(args["key"], None)
            if watcher is not None:
                watcher.stop()
            return Ok(None)
        if op in ("open_binary_reader", "open_text_line_reader", "open_dir_reader"):
            opened = getattr(env, op)(**args, cancel=cancel)
            if isinstance(opened, Err):
                return opened
            handle = next(self._handles)
            with self._lock:
                self._readers[handle] = opened.value
            return Ok(Handle(handle, resolve_path(env.cwd, args["path"])))
        if op not in _FILE_OPS:
            raise ValueError(f"Unknown operation: {op}")
        result: Ok[object] | Err[FileError] = getattr(env, op)(**args, cancel=cancel)
        return result

    def _reader_call(
        self, op: str, handle: int, args: dict[str, Any], cancel: Cancel
    ) -> Ok[object] | Err[FileError]:
        with self._lock:
            reader: Any = self._readers.get(handle)
            if op == "close":
                self._readers.pop(handle, None)
        if reader is None:
            return Err(FileError("invalid", "Unknown reader"))
        if op == "close":
            reader.close()
            return Ok(None)
        if op not in _READER_OPS:
            raise ValueError(f"Unknown reader operation: {op}")
        result: Ok[object] | Err[FileError] = getattr(reader, op)(**args, cancel=cancel)
        return result

    def _watch(
        self, env: LocalExecutionEnv, key: str, targets: Any, cancel: Cancel
    ) -> Ok[object] | Err[FileError]:
        def on_change(change: FileChange) -> None:
            self.send({"type": "change", "watch": key, "change": encode_change(change)})

        opened = env.watch(decode_targets(targets), on_change, cancel=cancel)
        if isinstance(opened, Err):
            return opened
        with self._lock:
            previous = self._watchers.pop(key, None)
            self._watchers[key] = opened.value
        if previous is not None:
            previous.stop()
        return Ok(opened.value.mode)

    def _exec(
        self,
        env: LocalExecutionEnv,
        request_id: int,
        args: dict[str, Any],
        cancel: Cancel,
    ) -> Ok[object] | Err[ExecutionError]:
        window = args.get("window")
        spill = args.get("spill")
        sampler: _Sampler | None = None

        def forward(text: str, info: ShellOutputInfo) -> None:
            stream: OutputStream = info.stream
            self.send(
                {
                    "type": "output",
                    "id": request_id,
                    "text": text,
                    "stream": stream,
                    "skipped": None,
                }
            )

        on_output: OnOutput = forward
        if window is not None:
            sampler = _Sampler(self.send, request_id, ShellOutputWindow(*window))
            on_output = sampler.push

        try:
            result = env.exec(
                args["command"],
                cwd=args.get("cwd"),
                env=args.get("env"),
                inherit_env=args.get("inherit_env", True),
                timeout=args.get("timeout"),
                on_output=on_output,
                spill=None if spill is None else ShellSpillOptions(*spill),
                cancel=cancel,
            )
        finally:
            if sampler is not None:
                sampler.finish()
        return result

    def _shutdown(self) -> None:
        """The client is gone: kill every command, let the calls settle."""

        with self._lock:
            envs = list(self._envs.values())
            watchers = list(self._watchers.values())
            self._watchers.clear()
        for watcher in watchers:
            watcher.stop()
        for env in envs:
            env.cleanup()
        deadline = time.monotonic() + _EXIT_GRACE
        while time.monotonic() < deadline:
            with self._lock:
                if not self._calls:
                    break
            time.sleep(0.02)
        # A command spawned while the first kill ran.
        for env in envs:
            env.cleanup()


_FILE_OPS = frozenset(
    {
        "absolute_path",
        "join_path",
        "read_text_file",
        "read_text_lines",
        "read_binary_file",
        "write_file",
        "append_file",
        "truncate_file",
        "flush_file",
        "flush_dir",
        "rename_file",
        "file_info",
        "list_dir",
        "list_files",
        "canonical_path",
        "exists",
        "create_dir",
        "remove",
        "create_temp_dir",
        "create_temp_file",
    }
)
_READER_OPS = frozenset({"read_line", "info", "read", "scan_lines", "next"})


def main(argv: list[str] | None = None) -> None:
    arguments = sys.argv[1:] if argv is None else argv
    # The protocol owns the original stdout; anything printed goes to stderr.
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    _Server(arguments[0], out).serve(sys.stdin.buffer)
    try:
        out.close()
    except OSError:
        pass  # The client is gone; what it did not read is lost.
    # Daemon threads of calls that did not settle are not waited for.
    os._exit(0)


if __name__ == "__main__":
    main()
