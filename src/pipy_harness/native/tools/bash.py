"""The model-visible ``bash`` tool — a real shell, matching Pi.

``BashTool`` runs an arbitrary bash command in the workspace, the same way Pi's
bash tool does (``pi-mono/packages/coding-agent/src/core/tools/bash.ts``): a
real shell with full features — pipes, redirection, command substitution,
globbing, chaining, and any executable on ``PATH`` — an optional timeout in
seconds, and combined stdout/stderr returned to the model truncated like Pi's:
the last 2000 lines or 50 KB (whichever is hit first), with the full output
saved to a temp file that the ``[Showing lines …. Full output: <path>]`` notice
names (see :mod:`pipy_harness.native.tools.output_accumulator`). The command
runs in the workspace root with the inherited environment.

Like Pi, output is *streamed* as it is produced: when the loop supplies a
:attr:`~pipy_harness.native.tools.base.ToolContext.output_sink`, the tool emits
partial results (throttled) so the live UI shows e.g. pytest dots scrolling
in real time. Each is Pi's ``onUpdate`` value: the output so far, cut like the
result (the last 2000 lines or 50 KB), with ``details`` holding the
``truncation`` once it is cut and the ``fullOutputPath`` of the temp file;
its ``appended`` is the text the update added, which a live row appends. Streaming uses a single-thread ``selectors`` poll loop on the
calling thread (no reader thread): it reads whatever the process has flushed,
emits it, and enforces the timeout from one monotonic deadline — so the
timeout/kill path stays free of thread-join races. The truncated output is
still returned as the tool result regardless of whether a sink is present.

Results follow Pi's ``execute``: the output (or ``(no output)``) on exit 0;
otherwise an error result with Pi's status after a blank line —
``Command exited with code N`` (a signal-killed shell reports ``128 + n``),
``Command timed out after N seconds`` or ``Command aborted`` (the last two
without the ``(no output)`` placeholder). The loop treats these as tool
execution errors, not malformed provider tool calls.

Every result of a command that ran to its exit also carries Pi's structured
content (``BASH_OUTPUT_SCHEMA``) for programmatic callers such as codemode
scripts: the output, not cut like the model's text but up to 1 MiB
(``STRUCTURED_OUTPUT_MAX_BYTES``, the first and last half around an omission
marker beyond that), whether it was cut, the full-output file then, the exit
code and the wall time. A non-zero exit is an error result for the model, but
a script still receives this value.

The ``!``/``!!`` editor shortcut runs through :func:`run_local_command`, which
keeps its output like Pi's ``bash-executor.ts``
(:mod:`pipy_harness.native.tools.bash_executor`).

The combined output is returned to the model only. The loop's archive boundary
records counters and labels alone; no raw command string or output body is ever
archived.
"""

from __future__ import annotations

import codecs
import math
import os
import selectors
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from pipy_harness.native.agent.content import (
    NO_STRUCTURED_CONTENT,
    NoStructuredContent,
    ToolPartialResult,
)
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.tools.base import (
    BashLaunchGuard,
    ToolContext,
    ToolDefinition,
    ToolExecutionResult,
    ToolOutputSink,
    ToolRequest,
    dispatch_tool_output,
)
from pipy_harness.native.tools.bash_executor import ExecutorOutput
from pipy_harness.native.tools.output_accumulator import (
    OutputAccumulator,
    OutputSnapshot,
)
from pipy_harness.native.tools.prompts import BUILTIN_TOOL_PROMPTS
from pipy_harness.native.tools.truncate import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_LINES,
    format_size,
)

# Pi's MAX_TIMEOUT_MS (2^31 - 1 ms) in whole seconds.
_MAX_TIMEOUT_SECONDS = 2_147_483
_STREAM_THROTTLE_SECONDS = 0.1
_READ_CHUNK_BYTES = 64 * 1024
# Pi ``EXIT_STDIO_GRACE_MS``: how long the pipe may stay silent after the shell
# exited before the command settles although a background job holds it open.
_EXIT_STDIO_GRACE_SECONDS = 0.1
# Pi: the output limit of ``structuredContent.output``, which programmatic
# callers such as codemode scripts receive.
STRUCTURED_OUTPUT_MAX_BYTES = 1024 * 1024

# Pi ``bashOutputSchema``.
BASH_OUTPUT_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "output": {
            "type": "string",
            "description": "Combined stdout and stderr, possibly truncated",
        },
        "truncated": {"type": "boolean"},
        "full_output_path": {
            "type": "string",
            "description": "Full output, when truncated",
        },
        "exit_code": {"type": "number"},
        "wall_time_seconds": {"type": "number"},
    },
    "required": ["output", "truncated", "exit_code", "wall_time_seconds"],
}


BASH_TOOL_DESCRIPTION = (
    "Execute a bash command in the current working directory. Returns stdout "
    f"and stderr. Output is truncated to last {DEFAULT_MAX_LINES} lines or "
    f"{DEFAULT_MAX_BYTES // 1024}KB (whichever is hit first). If truncated, full "
    "output is saved to a temp file. Optionally provide a timeout in seconds."
)


@dataclass(frozen=True, slots=True)
class BashTool:
    """Run one arbitrary bash command in the workspace, Pi-style."""

    timeout_seconds: int | None = None
    shell_path: str | None = None

    def __post_init__(self) -> None:
        if self.timeout_seconds is not None and (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, int)
            or self.timeout_seconds <= 0
            or self.timeout_seconds > _MAX_TIMEOUT_SECONDS
        ):
            raise ValueError(
                f"BashTool timeout_seconds must be None or in [1, {_MAX_TIMEOUT_SECONDS}]"
            )

    @property
    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="bash",
            description=BASH_TOOL_DESCRIPTION,
            prompt_snippet=BUILTIN_TOOL_PROMPTS["bash"].snippet,
            prompt_guidelines=BUILTIN_TOOL_PROMPTS["bash"].guidelines,
            input_schema={
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell command to execute",
                    },
                    "timeout": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": _MAX_TIMEOUT_SECONDS,
                        "description": (
                            "Timeout in seconds (optional, no default timeout)"
                        ),
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
            output_schema=BASH_OUTPUT_SCHEMA,
        )

    def invoke(self, request: ToolRequest, context: ToolContext) -> ToolExecutionResult:
        command = request.arguments["command"]
        timeout = request.arguments.get("timeout", self.timeout_seconds)
        shell = self._resolve_shell()
        if shell is None:
            return self._result(
                request, "bash: no shell available to run the command", is_error=True
            )

        cwd = context.workspace_root.resolve()
        if not cwd.exists():
            return self._result(
                request,
                f"Working directory does not exist: {cwd}\n"
                "Cannot execute bash commands.",
                is_error=True,
            )
        started = time.monotonic()
        try:
            proc = _launch_shell(
                shell, command, cwd, request.tool_request_id, context._bash_guard
            )
        except OSError:
            return self._result(request, "bash: failed to start command", is_error=True)

        accumulator = OutputAccumulator(temp_file_prefix="pipy-bash")
        timed_out, cancelled = _stream_output(
            proc,
            sink=_partial_results(context.output_sink, accumulator),
            timeout=timeout,
            store=accumulator,
            # The last update holds the output's end, decoded in full.
            finish_store=accumulator.finish,
            cancel_event=context.cancel_event,
        )
        accumulator.finish()
        accumulator.snapshot(persist_if_truncated=True)
        accumulator.close_temp_file()
        # Taken after the close so a file that failed to flush is not named.
        snapshot = accumulator.snapshot()
        output = _output_with_notice(snapshot, accumulator.last_line_bytes)
        # Pi `formatOutput`: an interrupted command shows no `(no output)`.
        if cancelled:
            return self._result(
                request, _append_status(output, "Command aborted"), is_error=True
            )
        if timed_out:
            return self._result(
                request,
                _append_status(output, f"Command timed out after {timeout} seconds"),
                is_error=True,
            )
        text = output or "(no output)"
        # Pi `formatOutput` details: set only when the output was truncated.
        # (Pi's aborted/timed-out paths throw and so carry none.)
        details: Any = NO_TOOL_DETAILS
        if snapshot.truncation.truncated:
            details = {"truncation": snapshot.truncation.to_details()}
            if snapshot.full_output_path is not None:
                details["fullOutputPath"] = snapshot.full_output_path
        exit_code = shell_exit_code(proc.returncode)
        # Pi ``Math.round(ms / 100) / 10``: tenths of a second, halves up.
        wall_time_seconds = math.floor((time.monotonic() - started) * 10 + 0.5) / 10
        full_output, full_truncated = accumulator.read_full_output(
            STRUCTURED_OUTPUT_MAX_BYTES
        )
        structured: dict[str, object] = {
            "output": full_output,
            "truncated": full_truncated,
        }
        if full_truncated and snapshot.full_output_path is not None:
            structured["full_output_path"] = snapshot.full_output_path
        structured["exit_code"] = exit_code
        structured["wall_time_seconds"] = wall_time_seconds
        if exit_code != 0:
            return self._result(
                request,
                _append_status(text, f"Command exited with code {exit_code}"),
                is_error=True,
                details=details,
                structured_content=structured,
            )
        return self._result(
            request,
            text,
            is_error=False,
            details=details,
            structured_content=structured,
        )

    def _resolve_shell(self) -> str | None:
        if self.shell_path is not None:
            return self.shell_path if os.path.exists(self.shell_path) else None
        return shutil.which("bash") or (
            "/bin/sh" if os.path.exists("/bin/sh") else None
        )

    def _result(
        self,
        request: ToolRequest,
        output_text: str,
        *,
        is_error: bool,
        details: Any = NO_TOOL_DETAILS,
        structured_content: dict[str, object] | NoStructuredContent = (
            NO_STRUCTURED_CONTENT
        ),
    ) -> ToolExecutionResult:
        return ToolExecutionResult(
            tool_request_id=request.tool_request_id,
            output_text=output_text,
            is_error=is_error,
            provider_correlation_id=request.provider_correlation_id,
            details=details,
            structured_content=structured_content,
        )


def _launch_shell(
    shell: str, command: str, cwd: Path, invocation: str, guard: BashLaunchGuard | None
) -> subprocess.Popen[bytes]:
    def launch(pass_fds: tuple[int, ...]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(  # noqa: S603 - intentional real shell, Pi parity
            [shell, "-c", command],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=dict(os.environ),
            pass_fds=pass_fds,
        )

    return launch(()) if guard is None else guard.spawn(invocation, launch)


class _OutputStore(Protocol):
    def append(self, data: bytes) -> None: ...


@dataclass(slots=True)
class _OutputState:
    """The result store plus incremental sink-decoder state."""

    sink: Callable[[str], None] | None
    store: _OutputStore
    sanitize: Callable[[str], str] | None = None
    pending: list[str] = field(default_factory=list)
    decoder: codecs.IncrementalDecoder = field(init=False)
    last_emit: float = field(init=False)

    def __post_init__(self) -> None:
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.last_emit = time.monotonic()

    def absorb(self, data: bytes) -> None:
        if self.sink is not None:
            text = self.decoder.decode(data)
            if self.sanitize is not None:
                text = self.sanitize(text)
            if text:
                self.pending.append(text)
        self.store.append(data)

    def emit(self, *, force: bool) -> None:
        if self.sink is None or not self.pending:
            return
        if force or (time.monotonic() - self.last_emit) >= _STREAM_THROTTLE_SECONDS:
            self.sink("".join(self.pending))
            self.pending.clear()
            self.last_emit = time.monotonic()

    def finish_decoder(self) -> None:
        if self.sink is None:
            return
        final = self.decoder.decode(b"", final=True)
        if final:
            self.pending.append(final)


@dataclass(frozen=True, slots=True)
class _StreamOutcome:
    eof: bool = False
    timed_out: bool = False
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class _WaitDecision:
    wait_seconds: float
    interruption: _StreamOutcome | None = None


def _next_wait(
    cancel_event: "threading.Event | None", deadline: float | None
) -> _WaitDecision:
    # Cancellation intentionally wins when it races the deadline.
    if cancel_event is not None and cancel_event.is_set():
        return _WaitDecision(0, _StreamOutcome(cancelled=True))
    if deadline is None:
        return _WaitDecision(_STREAM_THROTTLE_SECONDS)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return _WaitDecision(0, _StreamOutcome(timed_out=True))
    return _WaitDecision(min(_STREAM_THROTTLE_SECONDS, remaining))


def _shell_exited(proc: subprocess.Popen[bytes]) -> bool:
    """Whether the shell exited. Where Python has ``os.waitid`` the shell stays
    unreaped, so its id stays reserved while its group may still be killed.
    Without it (macOS before Python 3.13) it is reaped here, and what is left
    of its group is not killed afterwards."""

    if not hasattr(os, "waitid"):
        return proc.poll() is not None
    try:
        found = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return True
    return found is not None and found.si_pid != 0


def _read_output_phase(
    proc: subprocess.Popen[bytes],
    selector: selectors.BaseSelector,
    fd: int,
    state: _OutputState,
    *,
    cancel_event: "threading.Event | None",
    deadline: float | None,
) -> _StreamOutcome:
    """Read until the pipe closes, or until the shell exited and the pipe
    stayed silent for the grace period (Pi ``waitForChildProcess``): a
    background job that inherited the pipe does not hold the command."""

    idle_since: float | None = None
    while True:
        decision = _next_wait(cancel_event, deadline)
        if decision.interruption is not None:
            return decision.interruption
        if idle_since is None and _shell_exited(proc):
            idle_since = time.monotonic()
        wait = decision.wait_seconds
        if idle_since is not None:
            grace = idle_since + _EXIT_STDIO_GRACE_SECONDS - time.monotonic()
            wait = min(wait, max(0.0, grace))
        if selector.select(timeout=wait):
            data = os.read(fd, _READ_CHUNK_BYTES)
            if not data:
                return _StreamOutcome(eof=True)
            state.absorb(data)
            if idle_since is not None:
                idle_since = time.monotonic()
        elif (
            idle_since is not None
            and time.monotonic() - idle_since >= _EXIT_STDIO_GRACE_SECONDS
        ):
            # The command ran to its end, whatever still holds the pipe.
            return _StreamOutcome(eof=True)
        state.emit(force=False)


def _wait_after_stdout_eof(
    proc: subprocess.Popen[bytes],
    *,
    cancel_event: "threading.Event | None",
    deadline: float | None,
) -> _StreamOutcome:
    # A process can close or redirect stdout and keep running. Continue using
    # the original deadline and cancellation token until it exits.
    while proc.poll() is None:
        decision = _next_wait(cancel_event, deadline)
        if decision.interruption is not None:
            return decision.interruption
        try:
            proc.wait(timeout=decision.wait_seconds)
        except subprocess.TimeoutExpired:
            pass
    return _StreamOutcome(eof=True)


def _drain_nonblocking(
    selector: selectors.BaseSelector, fd: int, state: _OutputState
) -> None:
    try:
        while selector.select(timeout=0):
            data = os.read(fd, _READ_CHUNK_BYTES)
            if not data:
                break
            state.absorb(data)
    except OSError:
        pass


def _stream_output(
    proc: subprocess.Popen[bytes],
    *,
    sink: Callable[[str], None] | None,
    timeout: int | None,
    store: _OutputStore,
    cancel_event: "threading.Event | None" = None,
    sanitize: Callable[[str], str] | None = None,
    finish_store: Callable[[], None] | None = None,
) -> tuple[bool, bool]:
    """Drain stdout into ``store``, stream chunks, and enforce one deadline.

    ``store`` bounds what is kept while the optional live sink receives all
    decoded chunks in order. Timeout and cancellation kill the process group and
    drain bytes already available from the pipe before final decoder flush.
    A background job that outlives the shell keeps running and loses the pipe.
    ``finish_store``, when given, finishes ``store`` before the last
    emission, so a sink that reads the store sees all of the output.
    Returns ``(timed_out, cancelled)``.
    """

    assert proc.stdout is not None
    # The caller starts a new session for this command. An I/O or sink
    # exception still belongs to this invocation until its child is reaped.
    try:
        with proc.stdout, selectors.DefaultSelector() as selector:
            fd = proc.stdout.fileno()
            selector.register(fd, selectors.EVENT_READ)
            state = _OutputState(sink=sink, store=store, sanitize=sanitize)
            deadline = None if timeout is None else time.monotonic() + timeout
            outcome = _read_output_phase(
                proc,
                selector,
                fd,
                state,
                cancel_event=cancel_event,
                deadline=deadline,
            )
            if outcome.eof:
                outcome = _wait_after_stdout_eof(
                    proc, cancel_event=cancel_event, deadline=deadline
                )
            if outcome.timed_out or outcome.cancelled:
                _kill_process_group(proc)
                _drain_nonblocking(selector, fd, state)
            state.finish_decoder()
            if finish_store is not None:
                finish_store()
            state.emit(force=True)
    except BaseException:
        _kill_process_group(proc)
        raise
    finally:
        proc.wait()
    return outcome.timed_out, outcome.cancelled


@dataclass(slots=True)
class LocalShellResult:
    """Outcome of a local ``!``/``!!`` editor shell shortcut run."""

    output: str
    exit_code: int | None
    truncated: bool
    timed_out: bool
    cancelled: bool
    started: bool
    full_output_path: str | None = None


def run_local_command(
    command: str,
    *,
    workspace_root: Path,
    output_sink: Callable[[str], None] | None = None,
    timeout: int | None = None,
    cancel_event: "threading.Event | None" = None,
    shell_path: str | None = None,
) -> LocalShellResult:
    """Run one bash command for an editor ``!``/``!!`` shortcut (Pi parity).

    Reuses the real-shell streaming substrate of the model-visible ``bash``
    tool and keeps its output like Pi's ``executeBashWithOperations``
    (:mod:`pipy_harness.native.tools.bash_executor`): sanitized text, the
    last 2000 lines / 50 KB, and a temp file with the full output. The sink
    receives the sanitized chunks. When ``cancel_event`` is set (Escape
    during the run) the whole process group is killed and the partial output
    returned with ``cancelled=True`` and no exit code. This runs no provider
    turn; the caller renders the result and (for ``!``) records it.
    """

    shell = (
        shell_path
        if shell_path is not None and os.path.exists(shell_path)
        else shutil.which("bash") or ("/bin/sh" if os.path.exists("/bin/sh") else None)
    )
    if shell is None:
        return LocalShellResult(
            output="bash: no shell available to run the command",
            exit_code=None,
            truncated=False,
            timed_out=False,
            cancelled=False,
            started=False,
        )
    try:
        proc = subprocess.Popen(  # noqa: S603 - intentional real shell, Pi parity
            [shell, "-c", command],
            cwd=workspace_root.resolve(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=dict(os.environ),
        )
    except OSError:
        return LocalShellResult(
            output="bash: failed to start command",
            exit_code=None,
            truncated=False,
            timed_out=False,
            cancelled=False,
            started=False,
        )
    store = ExecutorOutput()
    timed_out, cancelled = _stream_output(
        proc,
        sink=output_sink,
        timeout=timeout,
        store=store,
        cancel_event=cancel_event,
        sanitize=store.sanitize,
    )
    result = store.finish()
    return LocalShellResult(
        output=result.output,
        exit_code=None if cancelled else shell_exit_code(proc.returncode),
        truncated=result.truncated,
        timed_out=timed_out,
        cancelled=cancelled,
        started=True,
        full_output_path=result.full_output_path,
    )


def _partial_results(
    sink: ToolOutputSink | None, accumulator: OutputAccumulator
) -> Callable[[str], None] | None:
    """Pi ``emitOutputUpdate``: each streamed piece becomes a partial result
    with the output so far (the accumulator's tail snapshot, the temp file
    kept once it is cut) and the piece as its ``appended`` text."""

    if sink is None:
        return None

    def capture(chunk: str) -> ToolPartialResult:
        snapshot = accumulator.snapshot(persist_if_truncated=True)
        if snapshot.full_output_path is not None:
            # The file the update names holds the output so far; a failed
            # write drops it, and the update then names none.
            accumulator.flush_temp_file()
            snapshot = accumulator.snapshot()
        details: dict[str, object] = {}
        if snapshot.truncation.truncated:
            details["truncation"] = snapshot.truncation.to_details()
        if snapshot.full_output_path is not None:
            details["fullOutputPath"] = snapshot.full_output_path
        return ToolPartialResult(snapshot.content, details, appended=chunk)

    def publish(chunk: str) -> None:
        dispatch_tool_output(sink, lambda: capture(chunk))

    return publish


def _kill_process_group(proc: subprocess.Popen[bytes]) -> None:
    if proc.returncode is not None:
        return  # Reaped: the id may already belong to another process.
    try:
        # Both shell launchers use start_new_session=True. Target only the
        # group created for this command while the child PID is still owned.
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        proc.kill()


def _output_with_notice(snapshot: OutputSnapshot, last_line_bytes: int) -> str:
    """Return the kept tail plus Pi's truncation notice (Pi ``formatOutput``)."""

    truncation = snapshot.truncation
    text = snapshot.content
    if not truncation.truncated:
        return text
    path = snapshot.full_output_path
    where = f"Full output: {path}" if path else "Full output unavailable"
    start_line = truncation.total_lines - truncation.output_lines + 1
    end_line = truncation.total_lines
    if truncation.last_line_partial:
        notice = (
            f"[Showing last {format_size(truncation.output_bytes)} of line "
            f"{end_line} (line is {format_size(last_line_bytes)}). {where}]"
        )
    elif truncation.truncated_by == "lines":
        notice = (
            f"[Showing lines {start_line}-{end_line} of {truncation.total_lines}. "
            f"{where}]"
        )
    else:
        notice = (
            f"[Showing lines {start_line}-{end_line} of {truncation.total_lines} "
            f"({format_size(DEFAULT_MAX_BYTES)} limit). {where}]"
        )
    return f"{text}\n\n{notice}"


def _append_status(text: str, status: str) -> str:
    """Pi ``appendStatus``: the status after a blank line, or alone."""

    return f"{text}\n\n{status}" if text else status


def shell_exit_code(returncode: int | None) -> int:
    """Pi's exit code: a signal-killed shell reports ``128 + signal``.

    Python reports a signal as a negative ``returncode``; Pi's
    ``createLocalShellOperations`` maps Node's ``signalCode`` to ``128 + n``
    and a missing code to 1.
    """

    if returncode is None:
        return 1
    return 128 - returncode if returncode < 0 else returncode


__all__ = [
    "BASH_TOOL_DESCRIPTION",
    "BashTool",
    "LocalShellResult",
    "run_local_command",
]
