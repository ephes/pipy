"""DE33e: durable ``bash`` and ``powershell`` on ``env.exec``.

Ported from Pi durable 1.5.0 (pin ``f9a26365``) ``tools.test.ts``
("powershell" and "bash"), with the tool run directly over a minimal call
API (Pi's ``fakeApi``): the call's environment, the streamed output with
what the environment skipped, the retained output, the reported
diagnostics. Where Pi's tool throws, the native tool returns the error
result Pi's Harness makes of the throw (DE33b decision 14): no output of
its own (the retained output) and a ``tool_error`` diagnostic.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, cast

import pytest

from pipy_harness.native.durable.coding_tools.bash import (
    BASH_SCHEMA,
    MAX_TIMEOUT_SECONDS,
    POWERSHELL_ARGS,
    PROGRAM_OUTPUT_BYTES,
    SHELL_STRUCTURED_OUTPUT_SCHEMA,
    UTF8_OUTPUT,
    BashExecution,
    create_bash_tool,
    create_powershell_tool,
)
from pipy_harness.native.durable.env import launch
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    Ok,
    ShellExited,
)
from pipy_harness.native.durable.env.types import (
    ShellExecResult,
    ShellOutputInfo,
    ShellOutputSkip,
    ShellOutputWindow,
)
from pipy_harness.native.durable.tool_output_window import sanitize_output
from pipy_harness.native.durable.tool_progress_values import ProgressRefused, Tail
from pipy_harness.native.tools.base import (
    RETAINED_OUTPUT,
    RetainedOutputSnapshot,
    ToolRequest,
    make_tool_request_id,
)
from pipy_harness.native.tools.truncate import DEFAULT_MAX_BYTES, DEFAULT_MAX_LINES

TRUNCATED_OUTPUT_LINES = DEFAULT_MAX_LINES + 1


class Api:
    """Pi's ``fakeApi``: the environment, collected output (with what the
    environment skipped) and diagnostics, and nothing durable."""

    def __init__(self, env, *, window=None, cancel=None, guard=None):
        self.env = env
        self.output_window = window
        self.cancel_event = cancel if cancel is not None else threading.Event()
        self._bash_guard = guard
        self.streamed: list[str] = []
        self.skips: list[ShellOutputSkip | None] = []
        self.reported: list[tuple[str, str | None, str]] = []

    def output(self, text, skipped=None):
        self.streamed.append(text)
        self.skips.append(skipped)

    def retained_output(self):
        return RetainedOutputSnapshot("".join(self.streamed), False)

    def report_diagnostic(self, *, severity, message, code=None):
        self.reported.append((severity, code, message))


def request(tool, arguments):
    return ToolRequest(make_tool_request_id(), tool.definition.name, arguments)


def run(tool, arguments, env, **options):
    api = Api(env, **options)
    result = tool.invoke(request(tool, arguments), cast(Any, api))
    return result, api


def local(tmp_path, **options) -> LocalExecutionEnv:
    return LocalExecutionEnv(cwd=str(tmp_path), **options)


class Recording(LocalExecutionEnv):
    """A local environment that records each call's options and answers
    with ``answer`` (a function of the command and the options) instead of
    running anything, when given."""

    def __init__(self, cwd, answer=None):
        super().__init__(cwd=str(cwd))
        self.answer = answer
        self.commands: list[object] = []
        self.options: list[dict[str, object]] = []

    def exec(self, command, **options):
        self.commands.append(command)
        self.options.append(options)
        if self.answer is None:
            return super().exec(command, **options)
        return self.answer(command, options)


def programs_env(tmp_path, installed, output, exit_code=0):
    """Pi's ``programsEnv``: only ``installed`` programs exist; each prints
    ``output``."""

    def answer(command, options):
        if isinstance(command, str) or command[0] not in installed:
            return Err(ExecutionError("spawn_error", f"spawn {command[0]} ENOENT"))
        options["on_output"](output, ShellOutputInfo("stdout"))
        return Ok(ShellExecResult(exit_code))

    return Recording(tmp_path, answer)


def harness(api):
    return [(severity, code, message) for severity, code, message in api.reported]


# -- powershell -------------------------------------------------------------


def test_powershell_runs_the_command_with_pwsh_as_one_argument_forcing_utf8(
    tmp_path,
):
    env = programs_env(tmp_path, ["pwsh"], "héllo\n")
    result, api = run(
        create_powershell_tool(), {"command": "Write-Output 'héllo'"}, env
    )
    assert "".join(api.streamed) == "héllo\n"
    assert env.commands == [
        [
            "pwsh",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "try { [Console]::OutputEncoding=[System.Text.Encoding]::UTF8 } catch {}"
            "\nWrite-Output 'héllo'",
        ]
    ]
    assert POWERSHELL_ARGS == (
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
    )
    assert UTF8_OUTPUT.startswith("try { [Console]::OutputEncoding")
    assert not result.is_error and result.output_text is RETAINED_OUTPUT
    assert result.structured_content == {
        "output": "héllo\n",
        "truncated": False,
        "exitCode": 0,
    }


def test_powershell_falls_back_to_windows_powershell_and_reports_the_last_failure(
    tmp_path,
):
    windows_only = programs_env(tmp_path, ["powershell"], "ok")
    result, api = run(
        create_powershell_tool(command_prefix="$x = 1"), {"command": "$x"}, windows_only
    )
    assert "".join(api.streamed) == "ok"
    assert [command[0] for command in windows_only.commands] == ["pwsh", "powershell"]
    assert re.search(r"\n\$x = 1\n\$x$", str(windows_only.commands[1][-1]))
    assert not result.is_error

    none = programs_env(tmp_path, [], "")
    failed, api = run(create_powershell_tool(), {"command": "1"}, none)
    assert failed.is_error and failed.output_text is RETAINED_OUTPUT
    assert harness(api) == [("error", "tool_error", "spawn powershell ENOENT")]


def test_powershell_programs_can_be_chosen(tmp_path):
    env = programs_env(tmp_path, ["custom"], "x")
    run(create_powershell_tool(programs=("custom",)), {"command": "1"}, env)
    assert [command[0] for command in env.commands] == ["custom"]


def test_powershell_answers_a_nonzero_exit_with_an_error_result(tmp_path):
    env = programs_env(tmp_path, ["pwsh"], "partial", 3)
    result, api = run(create_powershell_tool(), {"command": "exit 3"}, env)
    assert result.is_error
    assert result.structured_content == {
        "output": "partial",
        "truncated": False,
        "exitCode": 3,
    }
    assert harness(api) == [("error", "exit_code", "Command exited with code 3")]
    assert "".join(api.streamed) == "partial"


def test_powershell_declares_pi_schemas():
    tool = create_powershell_tool()
    definition = tool.definition
    assert definition.name == "powershell"
    assert definition.description.startswith(
        "Execute a PowerShell command in the current working directory."
    )
    assert definition.input_schema["properties"]["command"] == {
        "type": "string",
        "description": "PowerShell command to execute",
    }
    assert definition.output_schema == SHELL_STRUCTURED_OUTPUT_SCHEMA


# -- bash -------------------------------------------------------------------


def test_bash_passes_the_window_to_the_environment_and_forwards_what_it_skipped(
    tmp_path,
):
    window = ShellOutputWindow(4, 1, 100, 1024)
    skipped = ShellOutputSkip(6, 2, True)

    def answer(command, options):
        options["on_output"]("tail\n", ShellOutputInfo("stdout", skipped))
        return Ok(ShellExecResult(0))

    env = Recording(tmp_path, answer)
    _result, api = run(create_bash_tool(), {"command": "anything"}, env, window=window)
    assert env.options[0]["window"] == window
    assert list(zip(api.streamed, api.skips, strict=True)) == [("tail\n", skipped)]


def test_bash_passes_no_window_when_the_call_has_none(tmp_path):
    env = Recording(tmp_path, lambda command, options: Ok(ShellExecResult(0)))
    run(create_bash_tool(), {"command": "anything"}, env)
    assert env.options[0]["window"] is None


def test_bash_streams_both_streams_and_repeats_the_output_with_the_exit_code(
    tmp_path,
):
    result, api = run(
        create_bash_tool(), {"command": "printf out; printf err >&2"}, local(tmp_path)
    )
    streamed = "".join(api.streamed)
    assert "out" in streamed and "err" in streamed
    assert result.output_text is RETAINED_OUTPUT and not result.is_error
    assert result.structured_content == {
        "output": streamed,
        "truncated": False,
        "exitCode": 0,
    }


def test_bash_answers_a_nonzero_exit_and_a_timeout_after_streaming(tmp_path):
    env = local(tmp_path)
    tool = create_bash_tool()
    failed, api = run(tool, {"command": "printf failed; exit 7"}, env)
    assert failed.is_error and failed.output_text is RETAINED_OUTPUT
    assert failed.structured_content == {
        "output": "failed",
        "truncated": False,
        "exitCode": 7,
    }
    assert harness(api) == [("error", "exit_code", "Command exited with code 7")]
    assert "".join(api.streamed) == "failed"
    slow, api = run(tool, {"command": "printf begun; sleep 2", "timeout": 0.01}, env)
    assert slow.is_error and slow.output_text is RETAINED_OUTPUT
    assert "".join(api.streamed) == "begun"
    assert harness(api)[-1] == (
        "error",
        "tool_error",
        "Command timed out after 0.01 seconds",
    )


@pytest.mark.parametrize(
    ("timeout", "shown"),
    [(5, "5"), (0.00001, "0.00001"), (1e-7, "1e-7"), (2.5, "2.5")],
)
def test_a_timeout_message_prints_the_seconds_as_javascript_does(
    tmp_path, timeout, shown
):
    env = Recording(
        tmp_path,
        lambda command, options: Err(ExecutionError("timeout", "timeout:x")),
    )
    result, api = run(create_bash_tool(), {"command": "x", "timeout": timeout}, env)
    assert result.is_error
    assert harness(api) == [
        ("error", "tool_error", f"Command timed out after {shown} seconds")
    ]


@pytest.mark.parametrize(
    ("after_ms", "shown"), [(240, "0.2"), (250, "0.3"), (1000, "1"), (20, "0")]
)
def test_a_timeout_after_the_shell_exited_gives_its_exit_code(
    tmp_path, after_ms, shown
):
    """Pi 1.12 (#11613): a command that failed at once and left a process
    holding its output is not taken for a slow one."""

    def answer(command, options):
        error = ExecutionError("timeout", "timeout:1")
        error.exited = ShellExited(3, after_ms)
        return Err(error)

    result, api = run(
        create_bash_tool(), {"command": "x", "timeout": 1}, Recording(tmp_path, answer)
    )
    assert result.is_error
    assert harness(api) == [
        (
            "error",
            "tool_error",
            f"Command timed out after 1 seconds. The shell exited with code 3 "
            f"after {shown} seconds, but background processes it started kept "
            "writing output until the timeout.",
        )
    ]


def test_a_real_timeout_after_the_shell_exited_gives_its_exit_code(tmp_path):
    _result, api = run(
        create_bash_tool(),
        {"command": "(while :; do echo x; done) & exit 3", "timeout": 1},
        local(tmp_path),
    )
    (_severity, _code, message) = harness(api)[-1]
    assert re.match(
        r"Command timed out after 1 seconds\. The shell exited with code 3 after "
        r"[01](\.\d)? seconds, but",
        message,
    )


# -- what a program gets of a long output (Pi 1.12) ----------------------------


class ProgramApi(Api):
    """A call made by another tool, whose window dropped output."""

    def __init__(self, env, *, caller="tools", **options):
        options.setdefault("window", ShellOutputWindow(100, 10, 100, 1024))
        super().__init__(env, **options)
        self.caller = caller

    def retained_output(self):
        return RetainedOutputSnapshot("the tail", True)


def spilled(tmp_path, content, **options):
    """The structured output of a call whose spill file holds ``content``."""

    spill = tmp_path / "spill.log"
    if content is not None:
        spill.write_bytes(content)
    env = Recording(
        tmp_path, lambda command, options: Ok(ShellExecResult(0, str(spill)))
    )
    tool = create_bash_tool()
    api = ProgramApi(env, **options)
    result = tool.invoke(request(tool, {"command": "x"}), cast(Any, api))
    structured = cast(dict[str, Any], result.structured_content)
    assert structured["exitCode"] == 0
    assert structured["fullOutputPath"] == str(spill)
    return structured["output"], structured["truncated"]


def test_a_program_gets_the_whole_output_from_the_spill_file(tmp_path):
    text = "line \x1b[31mred\x1b[0m é\r\n" * 5000
    output, truncated = spilled(tmp_path, b"\xef\xbb\xbf" + text.encode())
    assert not truncated
    assert output == sanitize_output(text)
    assert "\x1b" not in output and output.startswith("line red é")
    exact = b"x" * PROGRAM_OUTPUT_BYTES
    assert spilled(tmp_path, exact) == (exact.decode(), False)


@pytest.mark.parametrize("shift", range(4))
def test_a_longer_output_keeps_its_start_and_end_at_whole_characters(tmp_path, shift):
    body = "😀" * (PROGRAM_OUTPUT_BYTES // 2)
    data = b"a" * shift + body.encode() + b"end"
    output, truncated = spilled(tmp_path, data)
    assert truncated
    match = re.fullmatch(
        r"(a*😀+)\n\n\[\.\.\. (\d+) bytes omitted \.\.\.\]\n\n(😀+end)", output
    )
    assert match is not None
    half = PROGRAM_OUTPUT_BYTES // 2
    head, tail = match.group(1).encode(), match.group(3).encode()
    assert half - 3 <= len(head) <= half and half - 3 <= len(tail) <= half
    # What the head's end cut is held back but not counted, as in Pi.
    assert int(match.group(2)) == len(data) - half - len(tail)


def test_a_program_never_gets_less_than_the_models_limit(tmp_path):
    data = b"x" * (PROGRAM_OUTPUT_BYTES + 1)
    window = ShellOutputWindow(PROGRAM_OUTPUT_BYTES * 2, 10, 100, 1024)
    assert spilled(tmp_path, data, window=window) == (data.decode(), False)


def test_the_tail_stands_for_the_model_without_a_window_and_without_the_file(
    tmp_path,
):
    tail = ("the tail", True)
    assert spilled(tmp_path, b"whole", caller="model") == tail
    assert spilled(tmp_path, b"whole", window=None) == tail
    (tmp_path / "spill.log").unlink()
    assert spilled(tmp_path, None) == tail


def test_a_cancel_while_the_spill_file_is_read_ends_the_call(tmp_path):
    cancel = threading.Event()

    class Cancelling(Recording):
        def open_binary_reader(self, path, **options):
            cancel.set()
            return super().open_binary_reader(path, **options)

    spill = tmp_path / "spill.log"
    spill.write_text("whole")
    env = Cancelling(
        tmp_path, lambda command, options: Ok(ShellExecResult(0, str(spill)))
    )
    tool = create_bash_tool()
    with pytest.raises(ExecutionError, match="aborted"):
        tool.invoke(
            request(tool, {"command": "x"}), cast(Any, ProgramApi(env, cancel=cancel))
        )


def test_bash_reports_the_spill_of_a_command_that_times_out(tmp_path):
    def answer(command, options):
        env = cast(Recording, holder["env"])
        text = "".join(f"line-{i}\n" for i in range(1, TRUNCATED_OUTPUT_LINES + 1))
        created = env.create_temp_file(prefix="timeout-", suffix=".log")
        assert isinstance(created, Ok)
        Path(created.value).write_text(text)
        options["on_output"](text, ShellOutputInfo("stdout"))
        error = ExecutionError("timeout", f"timeout:{options['timeout']}")
        error.spill_path = created.value
        return Err(error)

    holder: dict[str, object] = {}
    env = holder["env"] = Recording(tmp_path, answer)
    failed, api = run(
        create_bash_tool(),
        {"command": "emit-output-then-time-out", "timeout": 0.05},
        env,
    )
    assert failed.is_error
    (spill, timed_out) = harness(api)
    assert timed_out == ("error", "tool_error", "Command timed out after 0.05 seconds")
    assert spill[:2] == ("info", "full_output")
    match = re.fullmatch(r"Full output: (.+)", spill[2])
    assert match is not None
    full = Path(match.group(1)).read_text()
    assert "line-1\nline-2" in full
    assert f"line-{DEFAULT_MAX_LINES}\nline-{TRUNCATED_OUTPUT_LINES}" in full


def test_bash_prepares_command_cwd_and_an_explicit_environment(tmp_path):
    env = local(tmp_path, shell_env={"PI_BASH_PREPARE_INHERITED": "inherited"})
    (tmp_path / "workspace").mkdir()
    workspace = str(tmp_path / "workspace")
    received: list[object] = []

    def prepare(execution: BashExecution, context) -> None:
        received.append(context.env)
        execution.cwd = workspace
        execution.env = {"PI_BASH_PREPARE_EXPLICIT": "explicit"}
        execution.inherit_env = False
        execution.command += (
            "\n: > prepared-cwd\n"
            'printf \'%s:%s:%s\' "$prefix" "${PI_BASH_PREPARE_INHERITED-}" '
            '"$PI_BASH_PREPARE_EXPLICIT"\n'
            "printf ':%s' \"$PWD\""
        )

    tool = create_bash_tool(command_prefix="prefix=ready", prepare=prepare)
    result, api = run(tool, {"command": ":"}, env)
    assert received == [env]
    assert "".join(api.streamed) == f"ready::explicit:{os.path.realpath(workspace)}"
    assert (tmp_path / "workspace" / "prepared-cwd").exists()
    assert not result.is_error


def test_bash_runs_in_the_environment_cwd_by_default(tmp_path):
    env = Recording(tmp_path, lambda command, options: Ok(ShellExecResult(0)))
    run(create_bash_tool(), {"command": "x"}, env)
    assert env.commands == ["x"]
    assert env.options[0]["cwd"] == str(tmp_path)
    assert env.options[0]["env"] == {} and env.options[0]["inherit_env"] is True
    assert env.options[0]["timeout"] is None


def test_bash_supports_command_prefixes(tmp_path):
    result, api = run(
        create_bash_tool(command_prefix="value=hello"),
        {"command": "printf $value"},
        local(tmp_path),
    )
    assert "".join(api.streamed) == "hello"


def test_bash_streams_every_byte_and_spills_beyond_the_default_limits(tmp_path):
    env = local(tmp_path)
    result, api = run(
        create_bash_tool(),
        {"command": "i=1; while [ $i -le 3000 ]; do echo line-$i; i=$((i + 1)); done"},
        env,
    )
    expected = "".join(f"line-{i}\n" for i in range(1, 3001))
    assert "".join(api.streamed) == expected
    ((severity, code, message),) = harness(api)
    assert (severity, code) == ("info", "full_output")
    match = re.fullmatch(r"Full output: (.+)", message)
    assert match is not None
    assert Path(match.group(1)).read_text() == expected
    assert result.structured_content["fullOutputPath"] == match.group(1)


def test_bash_spills_at_the_default_limits(tmp_path):
    env = Recording(tmp_path, lambda command, options: Ok(ShellExecResult(0)))
    run(create_bash_tool(), {"command": "x"}, env)
    spill = env.options[0]["spill"]
    assert (spill.after_bytes, spill.after_lines) == (
        DEFAULT_MAX_BYTES,
        DEFAULT_MAX_LINES,
    )


def test_bash_does_not_spill_output_within_the_limits(tmp_path):
    result, api = run(create_bash_tool(), {"command": "printf small"}, local(tmp_path))
    assert api.reported == []
    assert "fullOutputPath" not in result.structured_content


def test_bash_declares_pi_schemas():
    definition = create_bash_tool().definition
    assert definition.name == "bash"
    assert definition.description == (
        "Execute a bash command in the current working directory. Returns "
        "combined stdout and stderr. The output you see is truncated to last 2000 "
        "lines or 50KB (whichever is hit first). If truncated, full output is "
        "saved to a temp file. Optionally provide a timeout in seconds."
    )
    assert definition.input_schema == BASH_SCHEMA
    assert definition.schema_mode == "foreign"
    assert BASH_SCHEMA["required"] == ["command"]
    assert "additionalProperties" not in BASH_SCHEMA
    assert definition.output_schema == SHELL_STRUCTURED_OUTPUT_SCHEMA
    assert SHELL_STRUCTURED_OUTPUT_SCHEMA["required"] == [
        "output",
        "truncated",
        "exitCode",
    ]


# -- timeouts, missing environments, aborts ------------------------------------


@pytest.mark.parametrize(
    ("timeout", "message"),
    [
        (0, "Invalid timeout: must be a finite number of seconds"),
        (-1, "Invalid timeout: must be a finite number of seconds"),
        (math.nan, "Invalid timeout: must be a finite number of seconds"),
        (math.inf, "Invalid timeout: must be a finite number of seconds"),
        (-math.inf, "Invalid timeout: must be a finite number of seconds"),
        # JSON's 1e400 and a 400-digit integer are both Infinity in Pi.
        (10**400, "Invalid timeout: must be a finite number of seconds"),
        (2147484, "Invalid timeout: maximum is 2147483.647 seconds"),
        (2147483.648, "Invalid timeout: maximum is 2147483.647 seconds"),
    ],
)
def test_an_invalid_timeout_is_refused_before_anything_runs(tmp_path, timeout, message):
    env = Recording(tmp_path, lambda command, options: Ok(ShellExecResult(0)))
    for tool in (create_bash_tool(), create_powershell_tool()):
        result, api = run(tool, {"command": "x", "timeout": timeout}, env)
        assert result.is_error
        assert harness(api) == [("error", "tool_error", message)]
    assert env.commands == []


def test_the_largest_timeout_is_accepted(tmp_path):
    assert MAX_TIMEOUT_SECONDS == 2147483.647
    env = Recording(tmp_path, lambda command, options: Ok(ShellExecResult(0)))
    result, _ = run(create_bash_tool(), {"command": "x", "timeout": 2147483.647}, env)
    assert not result.is_error
    assert env.options[0]["timeout"] == 2147483.647


def test_a_call_without_an_environment_fails_with_an_ordinary_error(tmp_path):
    for tool in (create_bash_tool(), create_powershell_tool()):
        result, api = run(tool, {"command": "x"}, None)
        assert result.is_error
        assert harness(api) == [
            ("error", "tool_error", "No execution environment is configured")
        ]


def test_an_abort_the_call_did_not_ask_for_is_command_aborted(tmp_path):
    env = Recording(
        tmp_path, lambda command, options: Err(ExecutionError("aborted", "aborted"))
    )
    result, api = run(create_bash_tool(), {"command": "x"}, env)
    assert result.is_error
    assert harness(api) == [("error", "tool_error", "Command aborted")]


def test_an_abort_of_the_call_itself_raises(tmp_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ExecutionError) as raised:
        run(create_bash_tool(), {"command": "sleep 5"}, local(tmp_path), cancel=cancel)
    assert raised.value.code == "aborted"


def test_another_execution_error_is_its_message(tmp_path):
    def answer(command, options):
        return Err(ExecutionError("callback_error", "boom"))

    result, api = run(create_bash_tool(), {"command": "x"}, Recording(tmp_path, answer))
    assert result.is_error
    assert harness(api) == [("error", "tool_error", "boom")]


def test_a_prepare_that_raises_fails_the_call(tmp_path):
    def prepare(execution, context):
        raise RuntimeError("secret detail")

    with pytest.raises(RuntimeError):
        run(create_bash_tool(prepare=prepare), {"command": "x"}, local(tmp_path))


# -- the DE16i launch guard on env.exec -------------------------------------


class Guard:
    """A launch guard that records each launch it makes."""

    def __init__(self):
        self.spawned: list[str] = []
        self.failed: list[str] = []
        self.done = 0

    def spawn(self, invocation, launch_):
        try:
            proc = launch_(())
        except BaseException:
            self.failed.append(invocation)
            raise
        self.spawned.append(invocation)
        return proc

    def completed(self):
        self.done += 1


def test_the_local_environment_launches_through_the_call_guard(tmp_path):
    guard = Guard()
    tool = create_bash_tool()
    req = request(tool, {"command": "printf ok"})
    api = Api(local(tmp_path), guard=guard)
    result = tool.invoke(req, cast(Any, api))
    assert not result.is_error and "".join(api.streamed) == "ok"
    assert guard.spawned == [req.tool_request_id]
    # The tool does not mark completion: the executor does, after it returns.
    assert guard.done == 0
    # Outside the call, nothing launches through the guard.
    assert isinstance(local(tmp_path).exec("true"), Ok)
    assert guard.spawned == [req.tool_request_id]


def test_a_program_that_cannot_start_releases_its_guarded_launch(tmp_path):
    guard = Guard()
    tool = create_powershell_tool(programs=("pipy-no-such-program", "sh"))
    req = request(tool, {"command": "printf ok"})
    api = Api(local(tmp_path), guard=guard)
    # ``sh -NoProfile …`` fails as a shell, but it starts.
    tool.invoke(req, cast(Any, api))
    assert guard.failed == [req.tool_request_id]
    assert guard.spawned == [req.tool_request_id]


def test_guarded_launches_nest_and_restore(tmp_path):
    outer, inner = Guard(), Guard()

    def popen(fds):
        return subprocess.Popen(["true"], pass_fds=fds)

    with launch.guarded_launches(outer, "outer"):
        with launch.guarded_launches(inner, "inner"):
            launch.launch(popen).wait()
        launch.launch(popen).wait()
    launch.launch(popen).wait()
    assert (outer.spawned, inner.spawned) == (["outer"], ["inner"])
    with launch.guarded_launches(None, "none"):
        launch.launch(popen).wait()
    assert (outer.spawned, inner.spawned) == (["outer"], ["inner"])


# -- what the environment skipped, on the retained tail ------------------------


@pytest.mark.parametrize(
    ("omitted", "chunk"),
    [
        (("y" * 19 + "\n") * 5000, "".join(f"l{i}\n" for i in range(2001))),
        ("partial" * 9000, "x" * (DEFAULT_MAX_BYTES + 5)),
        ("a\nb", "\n".join(f"m{i}" for i in range(2100))),
        ("é" * 30000 + "\n", "ü" * 30000),
    ],
    ids=["lines", "one-long-line", "open-line", "multibyte"],
)
def test_a_skip_counts_exactly_as_the_omitted_text_would_have(omitted, chunk):
    """The window after a skip and the chunk equals the window after the
    omitted text and the chunk, when the chunk exceeds the window (the
    environment's contract)."""
    before = Tail().append("earlier\n")
    whole = before.append(omitted).append(chunk)
    skipped = before.skip(
        len(omitted.encode()), omitted.count("\n"), omitted.endswith("\n")
    ).append(chunk)
    assert (skipped.text, skipped.dropped_bytes, skipped.dropped_lines) == (
        whole.text,
        whole.dropped_bytes,
        whole.dropped_lines,
    )


@pytest.mark.parametrize(
    "skip",
    [(-1, 0, False), (1, 2, False), (0, 0, True), (1.0, 0, False), (1, 0, 1)],
)
def test_an_impossible_skip_is_invalid_progress(skip):
    with pytest.raises(ProgressRefused):
        Tail().skip(*skip)
    assert Tail().skip(0, 0, False) == Tail()
