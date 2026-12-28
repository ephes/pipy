"""The local execution environment's shell (DE32b3).

Ports Pi durable 1.5.0 ``env-node.test.ts`` ("NodeExecutionEnv shell") and
``env-node-spill.test.ts`` ("NodeExecutionEnv spill backpressure"), plus the
native rules of DE32b3: the shell lookup, a process group per command (a
killed command leaves its siblings running) and ``cleanup`` killing every
live command. The conformance exec cases run in ``test_env_local``.
"""

from __future__ import annotations

import contextlib
import math
import os
import selectors
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.durable.env import local_shell
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    FileError,
    Ok,
    get_or_throw,
)
from pipy_harness.native.durable.env.types import (
    ExecutionEnv,
    ShellExecResult,
    ShellOutputInfo,
    ShellOutputWindow,
    ShellSpillOptions,
)

PY = sys.executable


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    temp = tmp_path / "tmp"
    temp.mkdir()
    # Spill files go to the system temporary directory; keep them here.
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    path = tmp_path / "cwd"
    path.mkdir()
    return path.resolve()


@pytest.fixture
def env(root: Path) -> Iterator[LocalExecutionEnv]:
    environment = LocalExecutionEnv(cwd=str(root))
    yield environment
    environment.cleanup()


class Output:
    def __init__(self) -> None:
        self.text = ""
        self.chunks: list[tuple[str, ShellOutputInfo]] = []

    def __call__(self, text: str, info: ShellOutputInfo) -> None:
        self.text += text
        self.chunks.append((text, info))


def collect(
    environment: ExecutionEnv, command: str | list[str], /, **options: object
) -> tuple[Ok[ShellExecResult] | Err[ExecutionError], str]:
    output = Output()
    result = environment.exec(command, on_output=output, **options)  # type: ignore[arg-type]
    return result, output.text


def error(result: Ok[ShellExecResult] | Err[ExecutionError]) -> ExecutionError:
    assert isinstance(result, Err), result
    return result.error


def wait_for(check: Callable[[], bool], seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def gone(pid: int) -> Callable[[], bool]:
    return lambda: not alive(pid)


def read_pid(path: Path) -> int:
    wait_for(lambda: path.exists() and path.read_text().strip() != "")
    return int(path.read_text().split()[0])


def test_the_local_environment_is_an_execution_environment(
    env: LocalExecutionEnv,
) -> None:
    full: ExecutionEnv = env
    assert full.id == "local"


# NodeExecutionEnv shell


def test_executes_commands_in_cwd_with_env_overrides(
    env: LocalExecutionEnv, root: Path
) -> None:
    result, output = collect(
        env,
        "printf '%s' \"$NODE_ENV_TEST\" > cwd-marker.txt; "
        'printf \'%s:%s\' "$PWD" "$NODE_ENV_TEST"',
        env={"NODE_ENV_TEST": "ok"},
    )
    assert get_or_throw(result).exit_code == 0
    assert (root / "cwd-marker.txt").read_text() == "ok"
    assert output == f"{os.path.realpath(root)}:ok"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        (None, "x:/stale/parent.jsonl"),
        ({"PI_SESSION_FILE": ""}, "x:"),
        (
            {"PI_SESSION_FILE": "/sessions/current.jsonl"},
            "x:/sessions/current.jsonl",
        ),
    ],
    ids=["missing override", "empty override", "string override"],
)
def test_applies_string_shell_environment_overrides(
    root: Path, overrides: dict[str, str] | None, expected: str
) -> None:
    env = LocalExecutionEnv(
        cwd=str(root),
        shell_env={
            "PI_SESSION_FILE": "/stale/parent.jsonl",
            "PI_CODING_AGENT": "true",
            "PI_NODE_ENV_PRESERVED_TEST": "preserved",
        },
    )
    result, output = collect(
        env,
        'printf \'%s:%s|%s|%s\' "${PI_SESSION_FILE+x}" "${PI_SESSION_FILE-}" '
        '"$PI_CODING_AGENT" "$PI_NODE_ENV_PRESERVED_TEST"',
        env=overrides,
    )
    get_or_throw(result)
    assert output == f"{expected}|true|preserved"


def test_can_replace_rather_than_inherit_the_default_shell_environment(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PI_NODE_ENV_INHERITED_TEST", "host")
    env = LocalExecutionEnv(
        cwd=str(root), shell_env={"PI_NODE_ENV_CONFIGURED_TEST": "configured"}
    )
    result, output = collect(
        env,
        "printf '%s:%s:%s' \"${PI_NODE_ENV_INHERITED_TEST-}\" "
        '"${PI_NODE_ENV_CONFIGURED_TEST-}" "${PI_NODE_ENV_EXPLICIT_TEST-}"',
        inherit_env=False,
        env={"PI_NODE_ENV_EXPLICIT_TEST": "explicit"},
    )
    get_or_throw(result)
    assert output == "::explicit"


def test_cleanup_terminates_active_shell_processes(
    env: LocalExecutionEnv, root: Path
) -> None:
    outcome: list[object] = []
    runner = threading.Thread(
        target=lambda: outcome.append(env.exec("touch started; sleep 60"))
    )
    runner.start()
    try:
        wait_for(lambda: (root / "started").exists())
    finally:
        env.cleanup()
    runner.join(3)
    assert not runner.is_alive()
    (result,) = outcome
    # Killed by cleanup, not aborted: an exit code (128 + SIGKILL).
    assert isinstance(result, Ok) and result.value.exit_code == 128 + 9


def test_streams_combined_stdout_and_stderr(env: LocalExecutionEnv) -> None:
    result, output = collect(env, "printf out; printf err >&2")
    assert get_or_throw(result) == ShellExecResult(exit_code=0)
    assert "out" in output and "err" in output


def test_decodes_utf8_split_across_raw_process_chunks(env: LocalExecutionEnv) -> None:
    script = (
        "import sys,time;b='\\U0001f600'.encode();o=sys.stdout.buffer;"
        "o.write(b[:2]);o.flush();time.sleep(0.05);o.write(b[2:]);o.flush()"
    )
    output = Output()
    get_or_throw(env.exec([PY, "-c", script], on_output=output))
    assert output.text == "\U0001f600"
    # The first chunk held only part of the character: nothing was emitted.
    assert [text for text, _ in output.chunks] == ["\U0001f600"]


def test_reports_a_missing_working_directory_before_spawning(root: Path) -> None:
    env = LocalExecutionEnv(cwd=str(root / "missing"))
    failure = error(env.exec("printf ok"))
    assert failure.code == "spawn_error"
    assert "Working directory does not exist" in failure.message


def test_returns_non_zero_exit_codes_as_results(env: LocalExecutionEnv) -> None:
    assert get_or_throw(env.exec("exit 7")) == ShellExecResult(exit_code=7)


def test_maps_signal_killed_processes_to_a_non_zero_exit_code(
    env: LocalExecutionEnv,
) -> None:
    assert get_or_throw(env.exec("kill -9 $$")).exit_code == 128 + 9
    assert get_or_throw(env.exec("kill -TERM $$")).exit_code == 128 + 15


def test_returns_timeout_errors_for_commands_exceeding_the_timeout(
    env: LocalExecutionEnv,
) -> None:
    started = time.monotonic()
    failure = error(env.exec("sleep 5", timeout=0.01))
    assert failure.code == "timeout"
    assert failure.message == "timeout:0.01"
    assert time.monotonic() - started < 4
    assert error(env.exec("sleep 5", timeout=1)).message == "timeout:1"


@pytest.mark.parametrize(
    "timeout",
    [0, -1, math.nan, math.inf, -math.inf, 2_147_484, 10**400, True, "1"],
)
def test_rejects_invalid_timeouts_before_spawning(
    env: LocalExecutionEnv, root: Path, timeout: object
) -> None:
    failure = error(env.exec("touch spawned", timeout=timeout))  # type: ignore[arg-type]
    assert failure.code == "timeout"
    assert "Invalid timeout" in failure.message
    assert not (root / "spawned").exists()


def test_the_largest_timeout_is_accepted_and_its_message_names_it(
    env: LocalExecutionEnv,
) -> None:
    assert get_or_throw(env.exec("exit 0", timeout=2147483.647)).exit_code == 0
    assert error(env.exec("exit 0", timeout=2147483.648)).message == (
        "Invalid timeout: maximum is 2147483.647 seconds"
    )
    assert error(env.exec("exit 0", timeout=0)).message == (
        "Invalid timeout: must be a finite number of seconds"
    )


def test_returns_callback_errors_from_exec_stream_handlers(
    env: LocalExecutionEnv,
) -> None:
    def fail(text: str, info: ShellOutputInfo) -> None:
        raise ValueError("callback failed")

    failure = error(env.exec("printf out", on_output=fail))
    assert failure.code == "callback_error"
    assert failure.message == "callback failed"
    assert isinstance(failure.__cause__, ValueError)


def test_a_callback_error_kills_the_command_and_delivers_nothing_more(
    env: LocalExecutionEnv,
) -> None:
    calls: list[str] = []

    def fail(text: str, info: ShellOutputInfo) -> None:
        calls.append(text)
        raise ValueError("stop")

    started = time.monotonic()
    failure = error(
        env.exec("printf first; sleep 0.2; printf second; sleep 30", on_output=fail)
    )
    assert failure.code == "callback_error"
    assert calls == ["first"]
    assert time.monotonic() - started < 20


def test_returns_shell_unavailable_and_spawn_errors(root: Path) -> None:
    missing = LocalExecutionEnv(cwd=str(root), shell_path=str(root / "missing-shell"))
    failure = error(missing.exec("printf ok"))
    assert failure.code == "shell_unavailable"
    assert failure.message == f"Custom shell path not found: {root / 'missing-shell'}"

    shell = root / "not-executable-shell"
    shell.write_text("not executable")
    failure = error(
        LocalExecutionEnv(cwd=str(root), shell_path=str(shell)).exec("printf ok")
    )
    assert failure.code == "spawn_error"


def test_a_custom_shell_runs_the_string_with_dash_c(root: Path) -> None:
    shell = root / "shell"
    shell.write_text('#!/bin/sh\nprintf "args:%s|" "$1"\nexec /bin/sh "$@"\n')
    shell.chmod(0o755)
    env = LocalExecutionEnv(cwd=str(root), shell_path=str(shell))
    result, output = collect(env, "printf hi")
    assert get_or_throw(result).exit_code == 0
    assert output == "args:-c|hi"


def test_an_argv_with_a_nul_byte_is_a_spawn_error(env: LocalExecutionEnv) -> None:
    assert error(env.exec(["printf", "a\0b"])).code == "spawn_error"


def test_returns_an_aborted_result_for_pre_aborted_and_aborted_commands(
    env: LocalExecutionEnv, root: Path
) -> None:
    cancel = threading.Event()
    cancel.set()
    assert error(env.exec("touch spawned", cancel=cancel)).code == "aborted"
    assert not (root / "spawned").exists()

    cancel = threading.Event()
    timer = threading.Timer(0.05, cancel.set)
    timer.start()
    started = time.monotonic()
    assert error(env.exec("sleep 5", cancel=cancel)).code == "aborted"
    assert time.monotonic() - started < 4


def test_a_relative_cwd_option_resolves_against_the_environment(
    env: LocalExecutionEnv, root: Path
) -> None:
    (root / "sub").mkdir()
    result, output = collect(env, "pwd", cwd="sub")
    assert get_or_throw(result).exit_code == 0
    assert output == os.path.realpath(root / "sub") + "\n"


def test_the_local_environment_ignores_the_window(env: LocalExecutionEnv) -> None:
    output = Output()
    window = ShellOutputWindow(
        max_bytes=1, max_lines=1, min_interval_ms=0, bytes_per_second=1
    )
    get_or_throw(
        env.exec(
            "i=0; while [ $i -lt 50 ]; do echo $i; i=$((i+1)); done",
            window=window,
            on_output=output,
        )
    )
    assert output.text == "".join(f"{i}\n" for i in range(50))
    assert all(info.skipped is None for _, info in output.chunks)


# The shell lookup: shell_path, /bin/bash, bash on PATH, sh


def test_the_shell_lookup_order(tmp_path: Path) -> None:
    custom = tmp_path / "custom"
    custom.write_text("")

    def config(shell_path: str | None, present: set[str], which: str | None) -> object:
        return local_shell.shell_config(
            shell_path, exists=lambda path: path in present, which=lambda name: which
        )

    assert config(str(custom), {str(custom)}, None) == Ok((str(custom), "-c"))
    missing = config("/nowhere/sh", set(), "/usr/bin/bash")
    assert isinstance(missing, Err) and missing.error.code == "shell_unavailable"
    assert config(None, {"/bin/bash", "/opt/bash"}, "/opt/bash") == Ok(
        ("/bin/bash", "-c")
    )
    assert config(None, {"/opt/bash"}, "/opt/bash") == Ok(("/opt/bash", "-c"))
    # bash on PATH must exist, as Pi checks the path ``which`` printed.
    assert config(None, set(), "/opt/bash") == Ok(("sh", "-c"))
    assert config(None, set(), None) == Ok(("sh", "-c"))


# A process group per command


def test_an_aborted_command_kills_its_group_and_leaves_siblings_running(
    env: LocalExecutionEnv, root: Path
) -> None:
    """Each command runs in its own process group: aborting one kills its
    background descendant, a sibling command and its descendant keep
    running until their own end."""
    results: dict[str, object] = {}
    cancel = threading.Event()

    def run(name: str, script: str, stop: threading.Event | None) -> None:
        results[name] = env.exec(script, cancel=stop)

    killed = threading.Thread(
        target=run,
        args=("killed", "sleep 60 & echo $! > killed.pid; wait", cancel),
    )
    sibling = threading.Thread(
        target=run,
        args=(
            "sibling",
            "sleep 60 & echo $! > sibling.pid; while [ ! -e release ]; do sleep 0.02; done; "
            'kill "$!"; exit 4',
            None,
        ),
    )
    killed.start()
    sibling.start()
    try:
        killed_child = read_pid(root / "killed.pid")
        sibling_child = read_pid(root / "sibling.pid")
        cancel.set()
        killed.join(5)
        assert not killed.is_alive()
        assert isinstance(results["killed"], Err)
        assert results["killed"].error.code == "aborted"
        wait_for(gone(killed_child))
        assert alive(sibling_child)
        assert sibling.is_alive()
        (root / "release").write_text("")
        sibling.join(10)
        assert results["sibling"] == Ok(ShellExecResult(exit_code=4))
    finally:
        env.cleanup()
        killed.join(5)
        sibling.join(5)


def test_a_timed_out_command_kills_its_descendants(
    env: LocalExecutionEnv, root: Path
) -> None:
    assert error(
        env.exec("sleep 60 & echo $! > child.pid; wait", timeout=0.5)
    ).code == ("timeout")
    child = read_pid(root / "child.pid")
    wait_for(gone(child))


def test_cleanup_kills_every_live_command_and_their_groups(
    env: LocalExecutionEnv, root: Path
) -> None:
    results: list[object] = []
    threads = [
        threading.Thread(
            target=lambda n=n: results.append(
                env.exec(f"sleep 60 & echo $! > c{n}.pid; wait")
            )
        )
        for n in range(2)
    ]
    for thread in threads:
        thread.start()
    children = [read_pid(root / f"c{n}.pid") for n in range(2)]
    env.cleanup()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()
    assert all(isinstance(r, Ok) and r.value.exit_code == 137 for r in results)
    for child in children:
        wait_for(gone(child))
    # Nothing left to kill: a second cleanup and a new command still work.
    env.cleanup()
    assert get_or_throw(env.exec("exit 0")).exit_code == 0


def test_settles_when_a_background_descendant_keeps_stdio_open(
    env: LocalExecutionEnv, root: Path
) -> None:
    """The shell exits while a descendant holds stdout: the call settles
    after the post-exit grace period, without waiting for the descendant."""
    started = time.monotonic()
    result, output = collect(env, "sleep 30 & echo $! > child.pid; printf done")
    assert get_or_throw(result).exit_code == 0
    assert output == "done"
    assert time.monotonic() - started < 10
    child = read_pid(root / "child.pid")
    try:
        assert alive(child)
    finally:
        os.kill(child, signal.SIGKILL)


def test_a_reader_that_was_held_up_still_reads_what_waits(
    env: LocalExecutionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader itself stalls longer than the grace period between two
    polls (a loaded host): output waiting in the pipe is no silence."""

    class Stalled(threading.Event):
        def is_set(self) -> bool:
            time.sleep(local_shell.EXIT_STDIO_GRACE * 1.5)
            return False

    monkeypatch.setattr(local_shell, "_READ_CHUNK", 4)
    result, output = collect(env, "printf 0123456789ab", cancel=Stalled())
    assert get_or_throw(result).exit_code == 0
    assert output == "0123456789ab"


def test_a_descendant_writing_just_after_the_grace_period_does_not_hold_the_call(
    env: LocalExecutionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last poll ends with the grace period, so a write shortly after it
    does not start another one."""
    waits: list[float | None] = []
    original = selectors.DefaultSelector.select

    def select(self: Any, timeout: float | None = None) -> Any:
        waits.append(timeout)
        return original(self, timeout)

    monkeypatch.setattr(selectors.DefaultSelector, "select", select)
    result = env.exec("sleep 5 & exit 0")
    assert get_or_throw(result).exit_code == 0
    assert waits[-1] is not None and waits[-1] < local_shell._POLL


def test_an_abort_during_the_last_poll_still_stops_the_command(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shell exited and a background process holds its pipes: a stop that
    arrives while the last poll waits is not reported as a success."""
    cancel = threading.Event()
    original = selectors.DefaultSelector.select

    def select(self: Any, timeout: float | None = None) -> Any:
        ready = original(self, timeout)
        if not ready and timeout is not None and timeout < local_shell._POLL:
            cancel.set()
        return ready

    monkeypatch.setattr(selectors.DefaultSelector, "select", select)
    result = env.exec("sleep 30 & echo $! > child.pid", cancel=cancel)
    child = read_pid(root / "child.pid")
    try:
        assert error(result).code == "aborted"
        # Without waitid the exited shell's group is no longer known.
        if hasattr(os, "waitid"):
            wait_for(gone(child))
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(child, signal.SIGKILL)


# Spill


def spill_of(
    result: Ok[ShellExecResult] | Err[ExecutionError],
) -> str:
    path = (
        result.value.spill_path if isinstance(result, Ok) else result.error.spill_path
    )
    assert path is not None
    return path


def test_does_not_create_a_spill_before_output_crosses_its_thresholds(
    env: LocalExecutionEnv,
) -> None:
    result = get_or_throw(
        env.exec(
            "printf short", spill=ShellSpillOptions(after_bytes=100, after_lines=10)
        )
    )
    assert result.spill_path is None
    assert os.listdir(tempfile.gettempdir()) == []


def test_preserves_exact_raw_bytes_in_the_spill_while_streaming_decoded_text(
    env: LocalExecutionEnv,
) -> None:
    expected = bytes([0x66, 0x80, 0x00, 0x6F])
    output = Output()
    result = env.exec(
        [PY, "-c", f"import sys;sys.stdout.buffer.write({expected!r})"],
        spill=ShellSpillOptions(after_bytes=1, after_lines=10),
        on_output=output,
    )
    path = spill_of(result)
    assert os.path.basename(path).startswith("pi-output-")
    assert path.endswith(".log")
    assert get_or_throw(env.read_binary_file(path)) == expected
    assert output.text == "f\ufffd\x00o"


def test_reports_the_spill_of_a_command_that_times_out(env: LocalExecutionEnv) -> None:
    result = env.exec(
        "printf 12345678901234567890; sleep 5",
        timeout=0.3,
        spill=ShellSpillOptions(after_bytes=10, after_lines=10),
    )
    assert error(result).code == "timeout"
    assert get_or_throw(env.read_text_file(spill_of(result))) == "12345678901234567890"


def test_a_timeout_tells_whether_the_shell_had_exited_before_it(
    env: LocalExecutionEnv,
) -> None:
    """Pi 1.12 ``ExecutionError.exited``: only for a shell that exited while
    processes it left running still wrote output."""

    left = error(env.exec("(while :; do echo x; done) & exit 7", timeout=1)).exited
    assert left is not None
    assert left.exit_code == 7 and 0 <= left.after_ms <= 1000
    assert error(env.exec("sleep 5", timeout=0.3)).exited is None


def test_reports_the_spill_of_a_command_that_is_aborted(
    env: LocalExecutionEnv,
) -> None:
    cancel = threading.Event()

    def on_output(text: str, info: ShellOutputInfo) -> None:
        cancel.set()

    result = env.exec(
        "printf 12345678901234567890; sleep 5",
        spill=ShellSpillOptions(after_bytes=10, after_lines=10),
        on_output=on_output,
        cancel=cancel,
    )
    assert error(result).code == "aborted"
    assert get_or_throw(env.read_text_file(spill_of(result))) == "12345678901234567890"


class FailingSpillExecutionEnv(LocalExecutionEnv):
    def create_temp_file(
        self,
        *,
        prefix: str | None = None,
        suffix: str | None = None,
        cancel: threading.Event | None = None,
    ) -> Ok[str] | Err[FileError]:
        if prefix == "pi-output-":
            return Ok(os.path.join(self.cwd, "missing", "spill.log"))
        return super().create_temp_file(prefix=prefix, suffix=suffix, cancel=cancel)


class RefusedSpillExecutionEnv(LocalExecutionEnv):
    def create_temp_file(
        self,
        *,
        prefix: str | None = None,
        suffix: str | None = None,
        cancel: threading.Event | None = None,
    ) -> Ok[str] | Err[FileError]:
        return Err(FileError("permission_denied", "no temp", None))


@pytest.mark.parametrize(
    "adapter", [FailingSpillExecutionEnv, RefusedSpillExecutionEnv]
)
def test_fails_rather_than_silently_losing_a_requested_spill(
    root: Path, adapter: type[LocalExecutionEnv]
) -> None:
    env = adapter(cwd=str(root))
    started = time.monotonic()
    failure = error(
        env.exec(
            "printf 12345678901234567890; sleep 30",
            spill=ShellSpillOptions(after_bytes=10, after_lines=10),
        )
    )
    assert failure.code == "unknown"
    assert "Failed to preserve complete shell output" in failure.message
    # The command was killed, not waited for.
    assert time.monotonic() - started < 20


def test_a_spill_write_that_fails_fails_the_call(
    env: LocalExecutionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: object, data: bytes) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(local_shell._SpillFile, "write", broken)
    failure = error(
        env.exec(
            "printf 12345678901234567890",
            spill=ShellSpillOptions(after_bytes=10, after_lines=10),
        )
    )
    assert failure.code == "unknown"
    assert failure.message == (
        "Failed to preserve complete shell output: No space left on device"
    )


def test_preserves_complete_large_output_in_the_spill(env: LocalExecutionEnv) -> None:
    size = 500_000
    result = env.exec(
        [PY, "-c", f"import sys;sys.stdout.write('x'*{size})"],
        spill=ShellSpillOptions(after_bytes=10, after_lines=10),
    )
    assert len(get_or_throw(env.read_text_file(spill_of(result)))) == size


def test_streams_every_line_and_spills_them_all_past_the_line_threshold(
    env: LocalExecutionEnv,
) -> None:
    result, output = collect(
        env,
        "i=1; while [ $i -le 15000 ]; do echo line-$i; i=$((i+1)); done",
        spill=ShellSpillOptions(after_bytes=1024 * 1024, after_lines=100),
    )
    assert output == "".join(f"line-{index + 1}\n" for index in range(15000))
    spilled = get_or_throw(env.read_text_lines(spill_of(result)))
    assert len(spilled) == 15000 and spilled[-1] == "line-15000"


def test_the_line_threshold_counts_a_partial_last_line(env: LocalExecutionEnv) -> None:
    # Two newlines and a partial third line: three lines, past two.
    spill = ShellSpillOptions(after_bytes=1000, after_lines=2)
    assert get_or_throw(env.exec("printf 'a\\nb\\n'", spill=spill)).spill_path is None
    assert (
        get_or_throw(env.exec("printf 'a\\nb\\nc'", spill=spill)).spill_path is not None
    )


# NodeExecutionEnv spill backpressure


def test_keeps_inherited_stdio_open_past_the_exit_grace_while_a_spill_write_is_slow(
    env: LocalExecutionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shell exits after the first chunk crosses the spill threshold and
    each spill write takes longer than the post-exit grace period. A
    background descendant keeps stdout and writes after the grace period:
    its output still reaches the caller and the spill."""
    original = local_shell._SpillFile.write

    def slow(self: local_shell._SpillFile, data: bytes) -> None:
        time.sleep(0.6)
        original(self, data)

    monkeypatch.setattr(local_shell._SpillFile, "write", slow)
    output = Output()
    result = env.exec(
        "printf '%020d' 0 | tr 0 a; (sleep 0.2; printf '%01000d' 0 | tr 0 b) &",
        spill=ShellSpillOptions(after_bytes=10, after_lines=10),
        on_output=output,
    )
    assert len(output.text) == 1020
    assert get_or_throw(env.read_text_file(spill_of(result))) == "a" * 20 + "b" * 1000


# Python without os.waitid (macOS before 3.13)


def test_without_waitid_the_exit_is_observed_by_reaping(
    env: LocalExecutionEnv, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``os.waitid`` the leader is reaped as its exit is seen, with
    its group forgotten in the same step; commands still settle, time out,
    abort and are killed by ``cleanup``."""
    monkeypatch.delattr(os, "waitid")
    assert get_or_throw(env.exec("exit 7")).exit_code == 7
    assert get_or_throw(env.exec("kill -9 $$")).exit_code == 128 + 9
    result, output = collect(env, "printf out; printf err >&2")
    assert get_or_throw(result).exit_code == 0 and sorted(output) == sorted("outerr")
    assert error(
        env.exec("sleep 60 & echo $! > child.pid; wait", timeout=0.3)
    ).code == ("timeout")
    wait_for(gone(read_pid(root / "child.pid")))
    outcome: list[object] = []
    runner = threading.Thread(
        target=lambda: outcome.append(env.exec("touch started; sleep 60"))
    )
    runner.start()
    wait_for(lambda: (root / "started").exists())
    env.cleanup()
    runner.join(5)
    assert outcome == [Ok(ShellExecResult(exit_code=137))]
    # The exit was seen by reaping: no group is left to kill.
    assert env._groups._live == set()


# Writes without forking and holds the call open until the stop. A loaded host
# can keep it off the CPU for more than 100 ms, which is real silence.
WRITER = "(while :; do echo x; done) & echo $! > writer.pid; exit 0"
# A descendant that leaves the command's process group and keeps writing.
ESCAPED = (
    f'{PY} -c \'import os,sys,time\nos.setsid()\nopen("writer.pid","w").write(str(os.getpid()))\n'
    'while True:\n print("x", flush=True)\n time.sleep(0.05)\' & sleep 60'
)


@pytest.mark.parametrize("stop", ["timeout", "cancel"])
@pytest.mark.parametrize("waitid", [True, False], ids=["waitid", "no-waitid"])
def test_a_stopped_command_settles_while_an_unkilled_descendant_writes(
    env: LocalExecutionEnv,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    stop: str,
    waitid: bool,
) -> None:
    """A stop (timeout, cancel) the kill cannot carry to a writing
    descendant still settles the call after the grace period: without
    ``os.waitid`` the exited shell's group is already forgotten; with it, a
    descendant that left the group escapes the group kill."""
    if not waitid:
        monkeypatch.delattr(os, "waitid")
        # Longer than the writer waits for the CPU, else the call ends first.
        monkeypatch.setattr(local_shell, "EXIT_STDIO_GRACE", 1.0)
    cancel = threading.Event()
    timer = threading.Timer(1, cancel.set)
    timer.start()
    started = time.monotonic()
    polls: list[tuple[float | None, bool]] = []
    original = selectors.DefaultSelector.select

    def select(self: Any, timeout: float | None = None) -> Any:
        ready = original(self, timeout)
        polls.append((timeout, bool(ready)))
        return ready

    monkeypatch.setattr(selectors.DefaultSelector, "select", select)
    try:
        result = env.exec(
            WRITER if not waitid else ESCAPED,
            timeout=1 if stop == "timeout" else None,
            cancel=cancel if stop == "cancel" else None,
        )
        assert error(result).code == ("timeout" if stop == "timeout" else "aborted")
        assert time.monotonic() - started < 10
        # The whole grace period was read: the last poll found nothing until
        # its end or came after it.
        timeout, found = polls[-1]
        assert timeout == 0 or not found
    finally:
        timer.cancel()
        writer = read_pid(root / "writer.pid")
        # Once the call closed its pipes the writer may already have died
        # of SIGPIPE.
        with contextlib.suppress(ProcessLookupError):
            os.kill(writer, signal.SIGKILL)
