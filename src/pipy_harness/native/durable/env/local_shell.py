"""The local execution environment's shell (Pi ``NodeExecutionEnv.exec``).

Adapted from Pi durable ``env/node.ts`` at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

``exec`` runs on the caller's thread (DE32b decision 1) and returns once
the command settled:

* A string runs through the shell (``shell_path``, else ``/bin/bash``, else
  ``bash`` on ``PATH``, else ``sh``, each with ``-c``); a sequence runs its
  first item with the rest as unparsed arguments.
* Each command gets its own process group, so a timeout, a set ``cancel``
  or a raising ``on_output`` kills only that command and its descendants;
  ``cleanup`` kills every group still running.
* Each stream has its own :class:`StreamDecoder`; ``on_output`` gets every
  decoded chunk in arrival order with its stream.
* Past ``after_bytes`` or ``after_lines`` the exact raw bytes, from the
  first, go to a ``pi-output-*.log`` temporary file the caller owns. Writes
  happen on the reading thread, so a slow spill stops reading (the pipe
  then holds the command back) and the post-exit grace period counts only
  time spent waiting for output.
* After the command exits, output from a descendant that keeps its stdio
  is read until the pipes close or stay idle for the grace period.
* The process starts through ``env.launch.launch``, so a durable shell
  call's launch guard (DE16i, DE33e) reaches it.
"""

from __future__ import annotations

import math
import os
import selectors
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import BinaryIO

from pipy_harness.native.durable.env.decode import StreamDecoder
from pipy_harness.native.durable.env.launch import launch
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    FileError,
    Ok,
    ShellExited,
)
from pipy_harness.native.durable.env.types import (
    Cancel,
    OnOutput,
    OutputStream,
    ShellExecResult,
    ShellOutputInfo,
    ShellSpillOptions,
)

# The environment's ``create_temp_file`` with a prefix and a suffix.
CreateTempFile = Callable[[str, str], Ok[str] | Err[FileError]]

MAX_TIMEOUT_MS = 2_147_483_647
MAX_TIMEOUT_SECONDS = MAX_TIMEOUT_MS / 1000
# Pi ``EXIT_STDIO_GRACE_MS``: idle time after the exit before the pipes close.
EXIT_STDIO_GRACE = 0.1
# How often a running command checks its cancel event, deadline and exit.
_POLL = 0.02
_READ_CHUNK = 64 * 1024
SPILL_PREFIX = "pi-output-"
SPILL_SUFFIX = ".log"


def _js_number(value: float) -> str:
    """A number as JavaScript prints it in a template string."""

    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return str(int(value))
    return repr(value)


def resolve_timeout(timeout: object) -> Ok[float | None] | Err[ExecutionError]:
    """Pi ``resolveTimeoutMs``: finite, positive, at most 2147483.647 s."""

    if timeout is None:
        return Ok(None)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        # An int is finite; math.isfinite would overflow on a huge one.
        or (isinstance(timeout, float) and not math.isfinite(timeout))
        or timeout <= 0
    ):
        return Err(
            ExecutionError(
                "timeout", "Invalid timeout: must be a finite number of seconds"
            )
        )
    if timeout * 1000 > MAX_TIMEOUT_MS:
        return Err(
            ExecutionError(
                "timeout",
                f"Invalid timeout: maximum is {_js_number(MAX_TIMEOUT_SECONDS)} seconds",
            )
        )
    return Ok(float(timeout))


def shell_config(
    shell_path: str | None,
    *,
    exists: Callable[[str], bool] = os.path.exists,
    which: Callable[[str], str | None] = shutil.which,
) -> Ok[tuple[str, str]] | Err[ExecutionError]:
    """Pi ``getShellConfig`` on POSIX: the shell and its command flag."""

    if shell_path:
        if exists(shell_path):
            return Ok((shell_path, "-c"))
        return Err(
            ExecutionError(
                "shell_unavailable", f"Custom shell path not found: {shell_path}"
            )
        )
    if exists("/bin/bash"):
        return Ok(("/bin/bash", "-c"))
    on_path = which("bash")
    if on_path and exists(on_path):
        return Ok((on_path, "-c"))
    return Ok(("sh", "-c"))


def shell_env(
    base: Mapping[str, str] | None,
    extra: Mapping[str, str] | None,
    inherit: bool,
) -> dict[str, str]:
    """Pi ``getShellEnv``: the host's, the environment's, then the call's."""

    if not inherit:
        return dict(extra or {})
    return {**os.environ, **(base or {}), **(extra or {})}


class CommandGroups:
    """The process groups of an environment's running commands."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._live: set[int] = set()

    def add(self, pgid: int) -> None:
        with self._lock:
            self._live.add(pgid)

    def kill(self, pgid: int) -> None:
        """Kill one live group; a group already reaped is left alone."""

        with self._lock:
            if pgid in self._live:
                _killpg(pgid)

    def discard(self, pgid: int) -> None:
        """Forget a group before its leader is reaped, so its id is never
        signalled after the system could reuse it."""

        with self._lock:
            self._live.discard(pgid)

    def reap_if_exited(self, proc: subprocess.Popen[bytes]) -> bool:
        """Reap ``proc`` if it exited, forgetting its group in the same step
        under the lock, so no kill follows the reaping."""

        with self._lock:
            if proc.poll() is None:
                return False
            self._live.discard(proc.pid)
            return True

    def kill_all(self) -> None:
        with self._lock:
            for pgid in self._live:
                _killpg(pgid)
            self._live.clear()


def _killpg(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass  # Already gone.


def _exited(proc: subprocess.Popen[bytes], groups: CommandGroups) -> bool:
    """Whether the leader exited. Where Python has ``os.waitid`` the leader
    stays unreaped (its id stays reserved while the group may be killed).
    Without it (macOS before Python 3.13) the leader is reaped and its group
    forgotten in one step, so the group is not killed after the exit."""

    if not hasattr(os, "waitid"):
        return groups.reap_if_exited(proc)
    try:
        found = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return True
    return found is not None and found.si_pid != 0


class _SpillFile:
    """The append-only file holding a command's complete raw output."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._file: BinaryIO = open(path, "ab")  # noqa: SIM115 - closed by close()

    def write(self, data: bytes) -> None:
        self._file.write(data)

    def close(self) -> None:
        self._file.close()


class _Spill:
    """Pi's spill: output before the thresholds is kept as a prefix; the
    chunk that crosses either writes the prefix and every later chunk."""

    def __init__(self, create: CreateTempFile, options: ShellSpillOptions) -> None:
        self._create = create
        self._options = options
        self._prefix: list[bytes] = []
        self._bytes = 0
        self._newlines = 0
        self._file: _SpillFile | None = None
        self.path: str | None = None
        self.error: ExecutionError | None = None

    def feed(self, chunk: bytes) -> None:
        if self.error is not None or chunk == b"":
            return
        if self.path is None:
            self._bytes += len(chunk)
            self._newlines += chunk.count(b"\n")
            lines = self._newlines + (0 if chunk.endswith(b"\n") else 1)
            if (
                self._bytes <= self._options.after_bytes
                and lines <= self._options.after_lines
            ):
                self._prefix.append(chunk)
                return
            if not self._start():
                return
        try:
            assert self._file is not None
            for queued in self._prefix:
                self._file.write(queued)
            self._prefix.clear()
            self._file.write(chunk)
        except OSError as exc:
            self._fail(exc)

    def _start(self) -> bool:
        created = self._create(SPILL_PREFIX, SPILL_SUFFIX)
        if isinstance(created, Err):
            self._fail(created.error)
            return False
        try:
            self._file = _SpillFile(created.value)
        except OSError as exc:
            self._fail(exc)
            return False
        self.path = created.value
        return True

    def _fail(self, cause: BaseException) -> None:
        message = (
            cause.strerror
            if isinstance(cause, OSError) and cause.strerror
            else str(cause)
        )
        self.error = ExecutionError(
            "unknown", f"Failed to preserve complete shell output: {message}"
        )
        self.error.__cause__ = cause
        self.close()

    def close(self) -> None:
        if self._file is None:
            return
        spill, self._file = self._file, None
        try:
            spill.close()
        except OSError as exc:
            if self.error is None:
                self._fail(exc)


class _Run:
    """One spawned command until it settles."""

    def __init__(
        self,
        proc: subprocess.Popen[bytes],
        groups: CommandGroups,
        *,
        on_output: OnOutput | None,
        spill: _Spill | None,
        deadline: float | None,
        cancel: Cancel | None,
    ) -> None:
        self.proc = proc
        self.groups = groups
        self.on_output = on_output
        self.spill = spill
        self.deadline = deadline
        self.cancel = cancel
        self.timed_out = False
        self.started = time.monotonic()
        # Seconds after the start at which the command's own process was seen
        # to have exited, and the same as the deadline saw it.
        self.exited_after: float | None = None
        self.exited_before_deadline: float | None = None
        self.killed = False
        self.callback_error: ExecutionError | None = None
        self.decoders: dict[OutputStream, StreamDecoder] = {
            "stdout": StreamDecoder(),
            "stderr": StreamDecoder(),
        }

    def kill(self) -> None:
        if not self.killed:
            self.killed = True
            self.groups.kill(self.proc.pid)

    def emit(self, text: str, stream: OutputStream) -> None:
        if text == "" or self.on_output is None or self.callback_error is not None:
            return
        try:
            self.on_output(text, ShellOutputInfo(stream))
        except Exception as exc:  # noqa: BLE001 - Pi callback_error
            self.callback_error = ExecutionError("callback_error", str(exc))
            self.callback_error.__cause__ = exc
            self.kill()

    def feed(self, stream: OutputStream, chunk: bytes) -> None:
        self.emit(self.decoders[stream].decode(chunk), stream)
        if self.spill is not None:
            had_error = self.spill.error is not None
            self.spill.feed(chunk)
            if not had_error and self.spill.error is not None:
                self.kill()

    def check_stop(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            self.kill()
        if (
            self.deadline is not None
            and not self.timed_out
            and time.monotonic() >= self.deadline
        ):
            self.timed_out = True
            self.exited_before_deadline = self.exited_after
            self.kill()

    def pump(self) -> None:
        """Read both pipes until the command exited and its pipes closed or
        stayed idle for the grace period. Only an empty poll proves that a
        pipe was idle: a reader that was held up itself (a loaded host, a slow
        callback) reads what waits first."""

        assert self.proc.stdout is not None and self.proc.stderr is not None
        streams: dict[int, OutputStream] = {
            self.proc.stdout.fileno(): "stdout",
            self.proc.stderr.fileno(): "stderr",
        }
        idle_since: float | None = None
        settled = False
        with selectors.DefaultSelector() as selector:
            for fd, _ in streams.items():
                selector.register(fd, selectors.EVENT_READ)
            while True:
                self.check_stop()
                if idle_since is None and _exited(self.proc, self.groups):
                    idle_since = time.monotonic()
                    self.exited_after = idle_since - self.started
                if idle_since is not None and (settled or not streams):
                    return
                if not streams:
                    time.sleep(_POLL)
                    continue
                # What is left of the grace period; a poll that reaches its end
                # and finds nothing proves the silence.
                polled = time.monotonic()
                left = (
                    math.inf
                    if idle_since is None
                    else max(0.0, idle_since + EXIT_STDIO_GRACE - polled)
                )
                ready = selector.select(min(_POLL, left))
                for key, _ in ready:
                    fd = int(key.fd)
                    data = os.read(fd, _READ_CHUNK)
                    if data == b"":
                        selector.unregister(fd)
                        del streams[fd]
                        continue
                    self.feed(streams[fd], data)
                    # Output after the exit extends the grace period, unless
                    # the command is being stopped: a descendant the kill
                    # did not reach must not hold the call.
                    if idle_since is not None and not self.killed:
                        idle_since = time.monotonic()
                # A killed command does not wait for silence, only for one read
                # after the grace period.
                settled = (left <= _POLL and not ready) or (left == 0 and self.killed)


def _argv(
    command: str | Sequence[str], shell_path: str | None
) -> Ok[list[str]] | Err[ExecutionError]:
    """A string through the shell; a sequence runs its program directly."""

    if isinstance(command, str):
        config = shell_config(shell_path)
        if isinstance(config, Err):
            return config
        return Ok([config.value[0], config.value[1], command])
    argv = list(command)
    if not argv:
        return Err(ExecutionError("spawn_error", "Empty argv: no program to run"))
    return Ok(argv)


def _spawn(
    argv: list[str], directory: str, env: dict[str, str]
) -> Ok[subprocess.Popen[bytes]] | Err[ExecutionError]:
    """Start ``argv`` in its own process group (session)."""

    if not os.access(directory, os.F_OK):
        return Err(
            ExecutionError(
                "spawn_error",
                f"Working directory does not exist: {directory}\n"
                "Cannot execute bash commands.",
            )
        )

    def popen(pass_fds: tuple[int, ...]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(  # noqa: S603 - the caller's command, Pi parity
            argv,
            cwd=directory,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            pass_fds=pass_fds,
        )

    try:
        # A durable shell call's launch guard, if any (DE33e, DE16i).
        return Ok(launch(popen))
    except (OSError, ValueError) as exc:
        message = (
            exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        )
        failure = ExecutionError("spawn_error", message)
        failure.__cause__ = exc
        return Err(failure)


def _outcome(
    state: _Run, returncode: int, timeout: float | None
) -> Ok[ShellExecResult] | Err[ExecutionError]:
    """Pi's order: a callback error, then a timeout or an abort (with the
    spill), then a spill failure, then the exit code."""

    if state.callback_error is not None:
        return Err(state.callback_error)
    spill_path = None if state.spill is None else state.spill.path
    interrupted = None
    if state.timed_out:
        interrupted = ExecutionError("timeout", f"timeout:{_js_number(timeout or 0)}")
    elif state.cancel is not None and state.cancel.is_set():
        interrupted = ExecutionError("aborted", "aborted")
    # A signal exit has no code: 128 + the signal's number, as a shell does.
    exit_code = returncode if returncode >= 0 else 128 - returncode
    if interrupted is not None:
        interrupted.spill_path = spill_path
        if state.timed_out and state.exited_before_deadline is not None:
            interrupted.exited = ShellExited(
                exit_code, state.exited_before_deadline * 1000
            )
        return Err(interrupted)
    if state.spill is not None and state.spill.error is not None:
        return Err(state.spill.error)
    return Ok(ShellExecResult(exit_code, spill_path))


def run(
    groups: CommandGroups,
    command: str | Sequence[str],
    *,
    create_temp_file: CreateTempFile,
    shell_path: str | None,
    base_env: Mapping[str, str] | None,
    directory: str,
    extra_env: Mapping[str, str] | None,
    inherit_env: bool,
    timeout: float | None,
    on_output: OnOutput | None,
    spill: ShellSpillOptions | None,
    cancel: Cancel | None,
) -> Ok[ShellExecResult] | Err[ExecutionError]:
    """Pi ``NodeExecutionEnv.exec`` (see the module docstring) in the
    resolved working ``directory``."""

    if cancel is not None and cancel.is_set():
        return Err(ExecutionError("aborted", "aborted"))
    seconds = resolve_timeout(timeout)
    if isinstance(seconds, Err):
        return seconds
    argv = _argv(command, shell_path)
    if isinstance(argv, Err):
        return argv
    spawned = _spawn(argv.value, directory, shell_env(base_env, extra_env, inherit_env))
    if isinstance(spawned, Err):
        return spawned
    proc = spawned.value
    groups.add(proc.pid)
    state = _Run(
        proc,
        groups,
        on_output=on_output,
        spill=None if spill is None else _Spill(create_temp_file, spill),
        deadline=None if seconds.value is None else time.monotonic() + seconds.value,
        cancel=cancel,
    )
    try:
        state.pump()
    except BaseException:
        state.kill()
        raise
    finally:
        # Forget the group before the leader is reaped.
        groups.discard(proc.pid)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        returncode = proc.wait()
        if state.spill is not None:
            state.spill.close()
    state.emit(state.decoders["stdout"].decode(), "stdout")
    state.emit(state.decoders["stderr"].decode(), "stderr")
    return _outcome(state, returncode, timeout)


__all__ = [
    "EXIT_STDIO_GRACE",
    "MAX_TIMEOUT_SECONDS",
    "SPILL_PREFIX",
    "CommandGroups",
    "resolve_timeout",
    "run",
    "shell_config",
    "shell_env",
]
