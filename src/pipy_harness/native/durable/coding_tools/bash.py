"""Durable ``bash`` and ``powershell`` on the call's environment (DE33e).

Ported from Pi durable ``src/tools/bash.ts`` (1.5.0, then 1.12.0: bridge rows
B14 and B15): ``createBashTool``, ``createPowerShellTool``,
``validateTimeout``, ``prepareExecution``, ``runCommand``, ``programOutput``
and ``timeoutMessage``.

* The command runs through ``env.exec`` of the call's environment
  (``require_env``): ``bash`` as a string through the environment's shell,
  ``powershell`` as one argv per program (``pwsh``, then ``powershell``;
  a program that cannot start, ``spawn_error``, is skipped) with the UTF-8
  output prelude and the script as one argument.
* ``command_prefix`` goes before the command on its own line; ``prepare``
  may then change the command, the working directory (the environment's
  ``cwd`` by default) and the environment variables.
* Every decoded chunk streams to the retained output (``context.output``)
  with what the environment skipped; the call's window
  (``context.output_window``) goes to the environment. Past 50 KB or 2000
  lines the complete output spills to a file, reported as a ``full_output``
  info diagnostic.
* The result has no output of its own: it is the retained output. A
  nonzero exit is an error result with an ``exit_code`` diagnostic; the
  structured output has the output with the exit code. A program that made
  the call (a code mode script) gets up to 1 MiB of it from the spill file,
  the start and the end of a longer one; a model's call has the retained
  output there, since nothing reads it.
* Where Pi's tool throws (an invalid timeout, no environment, a timeout,
  an abort the call did not ask for, any other execution error) the tool
  returns what Pi's Harness makes of the throw: an error result that keeps
  the retained output, with a ``tool_error`` diagnostic carrying the
  message (DE33b decision 14). An abort of the call itself (its cancel
  event, set when the Session closes or the task is cancelled) raises, as
  Pi rethrows it: the call does not settle.

The DE16i launch guard of a durable shell call (SQLite) reaches the local
environment's process start through ``env.launch.guarded_launches``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pipy_harness.native.tools.base import (
    RETAINED_OUTPUT,
    RetainedOutputSnapshot,
    ToolContext,
    ToolDefinition,
    ToolExecutionResult,
    ToolRequest,
)
from pipy_harness.native.tools.truncate import DEFAULT_MAX_BYTES, DEFAULT_MAX_LINES

from ..call_env import require_env
from ..compaction import _js_number
from ..env.decode import StreamDecoder
from ..env.launch import guarded_launches
from ..env.results import Err, ExecutionError, Ok, ShellExited
from ..env.types import (
    Cancel,
    ExecutionEnv,
    ShellExecResult,
    ShellOutputInfo,
    ShellSpillOptions,
)
from ..tool_output_window import sanitize_output

MAX_TIMEOUT_SECONDS = 2_147_483_647 / 1000

# Pi ``bashSchema`` and ``powershellSchema``: open objects, as the tools
# accepted extra arguments when their schemas were TypeBox's.
BASH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "command": {"type": "string", "description": "Bash command to execute"},
        "timeout": {
            "type": "number",
            "description": "Timeout in seconds (optional, no default timeout)",
        },
    },
    "required": ["command"],
}
POWERSHELL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "command": {
            "type": "string",
            "description": "PowerShell command to execute",
        },
        "timeout": {
            "type": "number",
            "description": "Timeout in seconds (optional, no default timeout)",
        },
    },
    "required": ["command"],
}
# Pi ``shellStructuredOutputSchema``: what a program that calls the tool gets.
SHELL_STRUCTURED_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "output": {
            "type": "string",
            "description": (
                "Combined stdout and stderr, whole up to 1 MiB (or the tool's own "
                "byte limit, when higher). Longer output keeps its start and end "
                "around an omission marker; when the full output's file cannot be "
                "read, only its end."
            ),
        },
        "truncated": {
            "type": "boolean",
            "description": ("Whether `output` omits part of the command's output"),
        },
        "fullOutputPath": {
            "type": "string",
            "description": "File with the complete output, when it was spilled",
        },
        "exitCode": {"type": "number"},
    },
    "required": ["output", "truncated", "exitCode"],
}

_LIMITS = (
    f"The output you see is truncated to last {DEFAULT_MAX_LINES} lines or "
    f"{DEFAULT_MAX_BYTES // 1024}KB (whichever is hit first). If truncated, full "
    "output is saved to a temp file. Optionally provide a timeout in seconds."
)
BASH_DESCRIPTION = (
    "Execute a bash command in the current working directory. Returns combined "
    "stdout and stderr. " + _LIMITS
)
POWERSHELL_DESCRIPTION = (
    "Execute a PowerShell command in the current working directory. Returns "
    "combined stdout and stderr. " + _LIMITS
)

# Output in UTF-8 whatever the console's code page.
UTF8_OUTPUT = "try { [Console]::OutputEncoding=[System.Text.Encoding]::UTF8 } catch {}"
POWERSHELL_ARGS = (
    "-NoProfile",
    "-NonInteractive",
    "-ExecutionPolicy",
    "Bypass",
    "-Command",
)
POWERSHELL_PROGRAMS = ("pwsh", "powershell")


@dataclass(slots=True)
class BashExecution:
    """A command about to run, which ``prepare`` may change (Pi
    ``BashExecution``)."""

    command: str
    cwd: str
    env: dict[str, str] = field(default_factory=dict)
    inherit_env: bool = True


# Pi ``BashPrepare``; the call's context is Pi's ``api`` (its ``env``,
# ``cancel_event`` and task API). Synchronous: the tool runs on a worker
# thread (DE33 decision 5).
BashPrepare = Callable[[BashExecution, ToolContext], None]


class _Thrown(Exception):
    """What Pi's tool throws and its Harness turns into ``tool_error``."""


def validate_timeout(timeout: object) -> float | None:
    """Pi ``validateTimeout``: none, or finite, positive and at most
    2147483.647 seconds. A JSON number too large for a double is
    Infinity in Pi."""

    if timeout is None:
        return None
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise _Thrown("Invalid timeout: must be a finite number of seconds")
    try:
        seconds = float(timeout)
    except OverflowError:
        seconds = math.inf if timeout > 0 else -math.inf
    if not math.isfinite(seconds) or seconds <= 0:
        raise _Thrown("Invalid timeout: must be a finite number of seconds")
    if seconds > MAX_TIMEOUT_SECONDS:
        raise _Thrown(
            f"Invalid timeout: maximum is {_js_number(MAX_TIMEOUT_SECONDS)} seconds"
        )
    return seconds


def _env(context: ToolContext) -> ExecutionEnv:
    try:
        return require_env(context)
    except RuntimeError as error:
        raise _Thrown(str(error)) from None


def _output(context: ToolContext, text: str, info: ShellOutputInfo) -> None:
    output = getattr(context, "output", None)
    if output is not None:
        output(text, info.skipped)
    elif context.output_sink is not None:
        context.output_sink(text)


class ShellTool:
    """``bash`` or ``powershell`` (one class, as Pi's ``runCommand`` serves
    both): ``programs`` is ``None`` for the environment's shell."""

    def __init__(
        self,
        definition: ToolDefinition,
        *,
        command_prefix: str | None,
        prepare: BashPrepare | None,
        programs: Sequence[str] | None,
    ) -> None:
        self._definition = definition
        self._command_prefix = command_prefix
        self._prepare = prepare
        self._programs = None if programs is None else tuple(programs)

    @property
    def definition(self) -> ToolDefinition:
        return self._definition

    def invoke(self, request: ToolRequest, context: ToolContext) -> ToolExecutionResult:
        try:
            timeout = validate_timeout(request.arguments.get("timeout"))
            env = _env(context)
            execution = self._execution(str(request.arguments["command"]), env, context)
            commands: list[str | list[str]]
            if self._programs is None:
                commands = [execution.command]
            else:
                script = f"{UTF8_OUTPUT}\n{execution.command}"
                commands = [
                    [program, *POWERSHELL_ARGS, script] for program in self._programs
                ]
                # Pi 1.12: pwsh spends about 25 ms of every start on telemetry.
                execution.env = {"POWERSHELL_TELEMETRY_OPTOUT": "1", **execution.env}
            return self._run(commands, execution, timeout, env, request, context)
        except _Thrown as thrown:
            return _thrown(str(thrown), request, context)

    def _execution(
        self, command: str, env: ExecutionEnv, context: ToolContext
    ) -> BashExecution:
        """Pi ``prepareExecution``: the prefix, the environment's ``cwd``,
        then ``prepare``."""

        execution = BashExecution(
            f"{self._command_prefix}\n{command}" if self._command_prefix else command,
            env.cwd,
        )
        if self._prepare is not None:
            self._prepare(execution, context)
        return execution

    def _run(
        self,
        commands: Sequence[str | list[str]],
        execution: BashExecution,
        timeout: float | None,
        env: ExecutionEnv,
        request: ToolRequest,
        context: ToolContext,
    ) -> ToolExecutionResult:
        """Pi ``runCommand``: each command form in turn until one starts,
        within the call's launch guard; then the result."""

        result: Ok[ShellExecResult] | Err[ExecutionError] | None = None
        window = getattr(context, "output_window", None)
        with guarded_launches(context._bash_guard, request.tool_request_id):
            for command in commands:
                result = env.exec(
                    command,
                    cwd=execution.cwd,
                    env=execution.env,
                    inherit_env=execution.inherit_env,
                    timeout=timeout,
                    on_output=lambda text, info: _output(context, text, info),
                    spill=ShellSpillOptions(DEFAULT_MAX_BYTES, DEFAULT_MAX_LINES),
                    window=window,
                    cancel=context.cancel_event,
                )
                # A program that could not start produced no output; the
                # next form may.
                if isinstance(result, Ok) or result.error.code != "spawn_error":
                    break
        if result is None:
            raise _Thrown("No command to run")
        return _answer(result, timeout, env, request, context)


def _answer(
    result: Ok[ShellExecResult] | Err[ExecutionError],
    timeout: float | None,
    env: ExecutionEnv,
    request: ToolRequest,
    context: ToolContext,
) -> ToolExecutionResult:
    """The tool's result: the spill diagnostic, an error result for a
    nonzero exit, a throw for a failure such as a timeout; the structured
    output has the output for programs with the exit code."""

    spill_path = (
        result.value.spill_path if isinstance(result, Ok) else result.error.spill_path
    )
    if spill_path is not None:
        context.report_diagnostic(
            severity="info", message=f"Full output: {spill_path}", code="full_output"
        )
    if isinstance(result, Err):
        error = result.error
        cancel = context.cancel_event
        if error.code == "aborted" and cancel is not None and cancel.is_set():
            raise error
        if error.code == "timeout":
            raise _Thrown(_timeout_message(timeout, error.exited))
        if error.code == "aborted":
            raise _Thrown("Command aborted")
        raise _Thrown(error.message)
    exit_code = result.value.exit_code
    output = _program_output(env, spill_path, context)
    structured: dict[str, object] = {
        "output": output.text,
        "truncated": output.truncated,
    }
    if spill_path is not None:
        structured["fullOutputPath"] = spill_path
    structured["exitCode"] = exit_code
    if exit_code != 0:
        context.report_diagnostic(
            severity="error",
            message=f"Command exited with code {exit_code}",
            code="exit_code",
        )
    return ToolExecutionResult(
        tool_request_id=request.tool_request_id,
        output_text=RETAINED_OUTPUT,
        is_error=exit_code != 0,
        provider_correlation_id=request.provider_correlation_id,
        structured_content=structured,
    )


# The most bytes of the spill file a program gets; more when the model's
# limit is higher, so it never gets less.
PROGRAM_OUTPUT_BYTES = 1024 * 1024


def _program_output(
    env: ExecutionEnv, spill_path: str | None, context: ToolContext
) -> RetainedOutputSnapshot:
    """Pi ``programOutput``: the retained tail, or, when that dropped
    something and another tool made the call, what the spill file holds.
    Without a window the host's output is transformed, or the file cannot be
    read: then the tail stands, since the command ran and its result must
    not be lost to that."""

    retained = context.retained_output()
    window = getattr(context, "output_window", None)
    if (
        not retained.truncated
        or spill_path is None
        or window is None
        or getattr(context, "caller", "model") == "model"
    ):
        return retained
    limit = max(PROGRAM_OUTPUT_BYTES, window.max_bytes)
    spilled = _read_spill(env, spill_path, limit, context.cancel_event)
    cancel = context.cancel_event
    if cancel is not None and cancel.is_set():
        # A cancel fails the read too; it ends the call, which must not reach
        # ``afterTool`` as a success.
        raise ExecutionError("aborted", "aborted")
    return retained if spilled is None else spilled


def _read_spill(
    env: ExecutionEnv, path: str, max_bytes: int, cancel: Cancel | None
) -> RetainedOutputSnapshot | None:
    """Pi ``readSpill``: the spilled output, sanitized like the retained one,
    whole within ``max_bytes``, else its first and last halves of that around
    a marker; ``None`` when the file cannot be read, or not all that is asked
    of it."""

    opened = env.open_binary_reader(path, cancel=cancel)
    if isinstance(opened, Err):
        return None
    reader = opened.value

    def read(offset: int, length: int) -> bytes | None:
        found = reader.read(offset, length, cancel=cancel)
        whole = isinstance(found, Ok) and len(found.value) == length
        return found.value if isinstance(found, Ok) and whole else None

    try:
        info = reader.info(cancel=cancel)
        if isinstance(info, Err):
            return None
        size = info.value.size
        if size <= max_bytes:
            whole = read(0, size)
            if whole is None:
                return None
            decoder = StreamDecoder()
            text = decoder.decode(whole) + decoder.decode()
            return RetainedOutputSnapshot(sanitize_output(text), False)
        half = max_bytes // 2
        head = read(0, half)
        tail = None if head is None else read(size - half, half)
        if head is None or tail is None:
            return None
        # A character cut by the tail's start: at most three continuation
        # bytes. The head's decoder holds back the one its end cuts, which
        # the count leaves out.
        start = 0
        while start < 3 and start < len(tail) and tail[start] & 0xC0 == 0x80:
            start += 1
        first = sanitize_output(StreamDecoder().decode(head))
        last = sanitize_output(tail[start:].decode("utf-8", "replace"))
        omitted = size - 2 * half + start
        return RetainedOutputSnapshot(
            f"{first}\n\n[... {omitted} bytes omitted ...]\n\n{last}", True
        )
    finally:
        reader.close()


def _timeout_message(timeout: float | None, exited: ShellExited | None) -> str:
    """Pi ``timeoutMessage``: when the shell had exited before the deadline
    it gives the exit code, so a command that finished and failed is not
    taken for a slow one."""

    timed_out = f"Command timed out after {_js_number(timeout or 0)} seconds"
    if exited is None:
        return timed_out
    # JavaScript ``Math.round``: halves go up.
    after = _js_number(math.floor(exited.after_ms / 100 + 0.5) / 10)
    return (
        f"{timed_out}. The shell exited with code {exited.exit_code} after {after} "
        "seconds, but background processes it started kept writing output until "
        "the timeout."
    )


def _thrown(
    message: str, request: ToolRequest, context: ToolContext
) -> ToolExecutionResult:
    """What Pi's Harness makes of the tool's throw: an error result whose
    output is the retained output, with a ``tool_error`` diagnostic."""

    context.report_diagnostic(severity="error", message=message, code="tool_error")
    return ToolExecutionResult(
        tool_request_id=request.tool_request_id,
        output_text=RETAINED_OUTPUT,
        is_error=True,
        provider_correlation_id=request.provider_correlation_id,
    )


def create_bash_tool(
    *, command_prefix: str | None = None, prepare: BashPrepare | None = None
) -> ShellTool:
    """Pi ``createBashTool``: commands through the environment's shell."""

    return ShellTool(
        ToolDefinition(
            "bash",
            BASH_DESCRIPTION,
            BASH_SCHEMA,
            output_schema=SHELL_STRUCTURED_OUTPUT_SCHEMA,
            schema_mode="foreign",
        ),
        command_prefix=command_prefix,
        prepare=prepare,
        programs=None,
    )


def create_powershell_tool(
    *,
    command_prefix: str | None = None,
    prepare: BashPrepare | None = None,
    programs: Sequence[str] = POWERSHELL_PROGRAMS,
) -> ShellTool:
    """Pi ``createPowerShellTool``: each of ``programs`` in turn, started
    directly with the script as one argument, so no other shell parses
    it."""

    return ShellTool(
        ToolDefinition(
            "powershell",
            POWERSHELL_DESCRIPTION,
            POWERSHELL_SCHEMA,
            output_schema=SHELL_STRUCTURED_OUTPUT_SCHEMA,
            schema_mode="foreign",
        ),
        command_prefix=command_prefix,
        prepare=prepare,
        programs=programs,
    )


__all__ = [
    "BASH_DESCRIPTION",
    "BASH_SCHEMA",
    "MAX_TIMEOUT_SECONDS",
    "POWERSHELL_ARGS",
    "POWERSHELL_DESCRIPTION",
    "POWERSHELL_PROGRAMS",
    "POWERSHELL_SCHEMA",
    "SHELL_STRUCTURED_OUTPUT_SCHEMA",
    "UTF8_OUTPUT",
    "BashExecution",
    "BashPrepare",
    "ShellTool",
    "create_bash_tool",
    "create_powershell_tool",
    "validate_timeout",
]
