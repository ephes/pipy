"""Focused tests for the shared safe command-execution substrate.

These tests pin both the string preflight *and* the runtime containment of
``pipy_harness.native.command_sandbox``. Several cases deliberately use
commands that contain no shell metacharacters (``cat .git/config``,
``cat link/config``) so a passing test proves the substrate contains the
attempt at execution-resolution time, not just via a string blocklist.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Never

import pytest

from pipy_harness.native import command_sandbox
from pipy_harness.native.command_sandbox import (
    TRUNCATION_MARKER,
    CommandPolicy,
    CommandRejectionReason,
    CommandStatus,
    _CapturedBytes,
    _IncrementalOutputGate,
    _shape_captured_bytes,
    execute_allowlisted_argv,
    run_command,
)


def _policy(workspace: Path, **overrides: Any) -> CommandPolicy:
    return CommandPolicy(workspace_root=workspace.resolve(), **overrides)


def test_runs_allowed_command_and_captures_bounded_output(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello world\n", encoding="utf-8")
    result = run_command("cat a.txt", _policy(tmp_path))
    assert result.status is CommandStatus.COMPLETED
    assert result.exit_code == 0
    assert "hello world" in result.stdout
    assert result.reason is None
    # Safe metadata label is the executable basename only, never full args.
    assert result.argv_program == "cat"


def test_rejects_command_substitution(tmp_path: Path) -> None:
    result = run_command("echo $(cat a.txt)", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.SHELL_METACHARACTERS


def test_rejects_backtick_substitution(tmp_path: Path) -> None:
    result = run_command("echo `id`", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.SHELL_METACHARACTERS


def test_rejects_glob_expansion(tmp_path: Path) -> None:
    result = run_command("cat *.txt", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.SHELL_METACHARACTERS


def test_rejects_pipes_redirects_and_chaining(tmp_path: Path) -> None:
    for command in (
        "cat a.txt | cat",
        "echo hi > b.txt",
        "echo a && echo b",
        "echo a ; echo b",
        "echo ${HOME}",
        "echo ~",
    ):
        result = run_command(command, _policy(tmp_path))
        assert result.status is CommandStatus.REJECTED, command
        assert result.reason is CommandRejectionReason.SHELL_METACHARACTERS, command


def test_rejects_control_characters(tmp_path: Path) -> None:
    result = run_command("echo hi\necho bye", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason in {
        CommandRejectionReason.SHELL_METACHARACTERS,
        CommandRejectionReason.CONTROL_CHARACTERS,
    }


def test_rejects_disallowed_executable(tmp_path: Path) -> None:
    result = run_command("python3 -c pass", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.DISALLOWED_EXECUTABLE


def test_rejects_absolute_executable_path(tmp_path: Path) -> None:
    result = run_command("/bin/cat a.txt", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.DISALLOWED_EXECUTABLE


def test_rejects_empty_command(tmp_path: Path) -> None:
    result = run_command("   ", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.EMPTY_COMMAND


def test_blocks_git_access_through_direct_path(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    # No shell metacharacters: containment must happen at resolution time.
    result = run_command("cat .git/config", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.UNSAFE_PATH_ARGUMENT


def test_blocks_git_directory_access(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    result = run_command("cat .git", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.UNSAFE_PATH_ARGUMENT


def test_blocks_parent_traversal(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (tmp_path / "secret.txt").write_text("data\n", encoding="utf-8")
    result = run_command("cat ../secret.txt", _policy(workspace))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.UNSAFE_PATH_ARGUMENT


def test_blocks_absolute_path_outside_workspace(tmp_path: Path) -> None:
    result = run_command("cat /etc/hosts", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.UNSAFE_PATH_ARGUMENT


def test_blocks_glued_flag_path(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    # A glued flag+path (e.g. `-f.git/config`) must not bypass the path policy.
    result = run_command("cat -f.git/config", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.UNSAFE_PATH_ARGUMENT


def test_blocks_symlink_escape_into_git(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\nsecret\n", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / ".git")
    result = run_command("cat link/config", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.UNSAFE_PATH_ARGUMENT


def test_times_out_long_running_command(tmp_path: Path) -> None:
    result = run_command(
        "sleep 5",
        _policy(
            tmp_path,
            allowed_executables=frozenset({"sleep"}),
            timeout_seconds=0.5,
        ),
    )
    assert result.status is CommandStatus.TIMED_OUT
    assert result.exit_code is None


def test_pre_spawn_cancellation_does_not_call_popen(
    tmp_path: Path, monkeypatch: Any
) -> None:
    cancelled = threading.Event()
    cancelled.set()

    def fail_popen(*_args: Any, **_kwargs: Any) -> Never:
        raise AssertionError("pre-spawn cancellation must not create a child")

    monkeypatch.setattr(subprocess, "Popen", fail_popen)
    result = run_command("echo hi", _policy(tmp_path), cancel_event=cancelled)

    assert result.status is CommandStatus.CANCELLED
    assert result.exit_code is None


def test_cancellation_kills_the_started_process_group_and_reaps_child(
    tmp_path: Path,
) -> None:
    # ``sh`` is intentionally absent from the product allowlist. It is allowed
    # only in this substrate-level test so a script can create a direct child
    # and pin that group termination reaches descendants too.
    script = tmp_path / "spawn-child.sh"
    pids = tmp_path / "pids"
    script.write_text(
        'sleep 30 &\nchild=$!\nprintf \'%s %s\\n\' "$$" "$child" > pids\nwait "$child"\n',
        encoding="utf-8",
    )
    cancelled = threading.Event()
    result_box: dict[str, Any] = {}

    def invoke() -> None:
        result_box["result"] = run_command(
            "sh spawn-child.sh",
            _policy(
                tmp_path,
                allowed_executables=frozenset({"sh"}),
                timeout_seconds=10.0,
            ),
            cancel_event=cancelled,
        )

    worker = threading.Thread(target=invoke)
    worker.start()
    deadline = time.monotonic() + 3.0
    while not pids.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert pids.exists(), "shell did not start its child"
    shell_pid, child_pid = (int(value) for value in pids.read_text().split())
    assert os.getpgid(child_pid) == shell_pid

    cancelled.set()
    worker.join(timeout=3.0)
    assert not worker.is_alive()
    result = result_box["result"]
    assert result.status is CommandStatus.CANCELLED
    assert result.exit_code is None

    # The shell and its child were in the fresh process group; both have been
    # killed before ``run_command`` returns. The orphaned child is reaped by
    # init asynchronously and stays visible as a zombie until then, so poll.
    for pid in (shell_pid, child_pid):
        _assert_process_gone(pid)


def _start_term_ignoring_descendant(
    tmp_path: Path,
    *,
    cancel_event: threading.Event | None,
    timeout_seconds: float,
) -> tuple[threading.Thread, dict[str, Any], int, int]:
    """Start a direct shell that exits while its TERM-ignoring child holds pipes."""

    child = tmp_path / "stubborn-child.sh"
    parent = tmp_path / "parent-exits.sh"
    pids = tmp_path / "pids"
    child.write_text(
        "trap '' TERM\nprintf '%s\\n' \"$$\" > child.pid\nwhile :; do sleep 1; done\n",
        encoding="utf-8",
    )
    parent.write_text(
        'sh stubborn-child.sh &\nchild=$!\nprintf \'%s %s\\n\' "$$" "$child" > pids\nexit 0\n',
        encoding="utf-8",
    )
    result_box: dict[str, Any] = {}

    def invoke() -> None:
        result_box["result"] = run_command(
            "sh parent-exits.sh",
            _policy(
                tmp_path,
                allowed_executables=frozenset({"sh"}),
                timeout_seconds=timeout_seconds,
            ),
            cancel_event=cancel_event,
        )

    worker = threading.Thread(target=invoke)
    started = time.monotonic()
    worker.start()
    # Setup waits on events, with a deadline for a loaded machine, not speed.
    deadline = time.monotonic() + 10.0
    child_ready = tmp_path / "child.pid"
    while not (pids.exists() and child_ready.exists()) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert pids.exists(), "parent did not publish descendant creation"
    # The child writes its pid once it ignores TERM, so only SIGKILL ends it.
    assert child_ready.exists(), "descendant did not start ignoring TERM"
    parent_pid, child_pid = (int(value) for value in pids.read_text().split())
    assert os.getpgid(child_pid) == parent_pid

    # The direct child is reaped by the selector loop, while the descendant
    # still owns inherited stdout/stderr. This is the former hang condition.
    while time.monotonic() < deadline:
        try:
            os.kill(parent_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.01)
    else:
        raise AssertionError("direct parent did not exit")
    # The timeout runs from inside run_command, after ``started``: setup that
    # ended earlier proves the parent exited on its own, not of the timeout.
    alive, elapsed = worker.is_alive(), time.monotonic() - started
    assert alive and elapsed < timeout_seconds, "setup outlasted the timeout"
    return worker, result_box, parent_pid, child_pid


def _force_kill_test_group(group_id: int) -> None:
    try:
        os.killpg(group_id, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _assert_process_gone(pid: int) -> None:
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.01)
    raise AssertionError(f"process {pid} survived group cleanup")


def test_cancellation_escalates_after_parent_exit_when_descendant_holds_pipes(
    tmp_path: Path,
) -> None:
    cancelled = threading.Event()
    worker: threading.Thread | None = None
    group_id: int | None = None
    try:
        worker, result_box, group_id, child_pid = _start_term_ignoring_descendant(
            tmp_path,
            cancel_event=cancelled,
            timeout_seconds=10.0,
        )
        cancelled.set()
        worker.join(timeout=10.0)
        assert not worker.is_alive()
        result = result_box["result"]
        assert result.status is CommandStatus.CANCELLED
        assert result.exit_code is None
        _assert_process_gone(child_pid)
    finally:
        if group_id is not None:
            _force_kill_test_group(group_id)
        if worker is not None:
            worker.join(timeout=3.0)


class _JumpingClock:
    """The command loop's ``time``; the test moves it past a deadline."""

    perf_counter = staticmethod(time.perf_counter)

    def __init__(self) -> None:
        self.ahead = 0.0

    def monotonic(self) -> float:
        return time.monotonic() + self.ahead


def test_timeout_escalates_after_parent_exit_when_descendant_holds_pipes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _JumpingClock()
    monkeypatch.setattr(command_sandbox, "time", clock)
    worker: threading.Thread | None = None
    group_id: int | None = None
    try:
        worker, result_box, group_id, child_pid = _start_term_ignoring_descendant(
            tmp_path,
            cancel_event=None,
            # Out of reach for the setup, however loaded the machine is: the
            # timeout must fire after the parent exited on its own.
            timeout_seconds=60.0,
        )
        clock.ahead = 60.0
        worker.join(timeout=10.0)
        assert not worker.is_alive()
        result = result_box["result"]
        assert result.status is CommandStatus.TIMED_OUT
        assert result.exit_code is None
        _assert_process_gone(child_pid)
    finally:
        if group_id is not None:
            _force_kill_test_group(group_id)
        if worker is not None:
            worker.join(timeout=3.0)


def test_bounds_oversized_output(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_text("x" * 5000 + "\n", encoding="utf-8")
    result = run_command("cat big.txt", _policy(tmp_path, max_output_bytes=200))
    assert result.status is CommandStatus.COMPLETED
    assert result.truncated is True
    assert TRUNCATION_MARKER in result.stdout
    assert len(result.stdout.encode("utf-8")) <= 200 + len(TRUNCATION_MARKER) + 4


def test_literal_truncation_marker_is_not_a_truncation_signal(tmp_path: Path) -> None:
    (tmp_path / "marker.txt").write_text(TRUNCATION_MARKER, encoding="utf-8")
    result = run_command("cat marker.txt", _policy(tmp_path))
    assert result.status is CommandStatus.COMPLETED
    assert result.truncated is False


def test_redacts_secret_shaped_output(tmp_path: Path) -> None:
    (tmp_path / "creds.txt").write_text(
        "aws_key = AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8"
    )
    result = run_command("cat creds.txt", _policy(tmp_path))
    assert result.status is CommandStatus.COMPLETED
    assert "AKIAIOSFODNN7EXAMPLE" not in result.stdout
    assert "redacted" in result.stdout.lower()


def test_redacts_secret_before_returned_output_cap(tmp_path: Path) -> None:
    secret = "api_key=ABCDEFGHIJKLMNOP\n"
    (tmp_path / "creds.txt").write_text(secret, encoding="utf-8")

    result = run_command("cat creds.txt", _policy(tmp_path, max_output_bytes=20))

    assert result.status is CommandStatus.COMPLETED
    assert result.truncated is True
    assert "ABCDEFGHIJKLMNOP" not in result.stdout
    assert "api_key=ABCDEFGHIJKL" not in result.stdout
    assert result.stdout.startswith("[redacted")


def test_capture_redacts_secret_split_across_reads_before_cap() -> None:
    captured = _CapturedBytes()
    captured.append(b"api_key=ABCDEFGHI")
    captured.append(b"JKLMNOP\n")

    output, truncated = _shape_captured_bytes(captured, max_output_bytes=20)

    assert truncated is True
    assert "ABCDEFGHIJKLMNOP" not in output
    assert output.startswith("[redacted")


def test_incremental_gate_waits_for_lf_and_redacts_split_secrets() -> None:
    updates: list[str] = []
    gate = _IncrementalOutputGate(128, updates.append)

    gate.feed(b"api_key=ABCDEFGHI")
    assert updates == []
    gate.feed(b"JKLMNOP\n")

    assert updates == ["[redacted: secret-shaped content]\n"]
    assert "ABCDEFGHIJKLMNOP" not in "".join(updates)


def test_incremental_gate_preserves_crlf_split_utf8_and_eof_framing() -> None:
    updates: list[str] = []
    gate = _IncrementalOutputGate(128, updates.append)

    gate.feed(b"one\r")
    assert updates == []
    gate.feed(b"\n\xe2\x82")
    assert updates == ["one\r\n"]
    gate.feed(b"\xac\nlast")
    assert updates == ["one\r\n", "€\n"]
    gate.finish_eof()

    assert updates == ["one\r\n", "€\n", "last"]


def test_incremental_gate_bounds_secret_and_overlong_streams_without_prefixes() -> None:
    secret_updates: list[str] = []
    secret_gate = _IncrementalOutputGate(40, secret_updates.append)
    secret_gate.feed(b"api_key=ABCDEFGHIJKLMNOP\n")
    secret_gate.feed(b"api_key=QRSTUVWXYZABCDEF\n")
    assert secret_updates == ["[redacted: secret-shaped content]\n"]
    assert sum(len(update.encode()) for update in secret_updates) <= 40

    overlong_updates: list[str] = []
    overlong_gate = _IncrementalOutputGate(5, overlong_updates.append)
    overlong_gate.feed(b"safe-prefix")
    overlong_gate.feed(b"\nother\n")
    assert overlong_updates == ["[output update suppressed: overlong line]"]
    assert "safe" not in "".join(overlong_updates)
    assert TRUNCATION_MARKER not in "".join(overlong_updates)
    assert sum(len(update.encode()) for update in overlong_updates) <= 5 + len(
        "[output update suppressed: overlong line]".encode()
    )


def test_incremental_gate_clips_safe_records_at_utf8_boundaries_once() -> None:
    updates: list[str] = []
    gate = _IncrementalOutputGate(8, updates.append)
    gate.feed(b"a\n")
    gate.feed("€€\n".encode())
    gate.feed(b"later\n")

    assert updates == ["a\n", "€€... (truncated)"]
    assert sum(len(update.encode()) for update in updates) == 8 + len(TRUNCATION_MARKER)


def test_environment_is_scrubbed(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "topsecret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_dummy")
    captured: dict[str, Any] = {}

    def fake_runner(argv: Any, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        captured.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, "", "")

    result = run_command("echo hi", _policy(tmp_path), runner=fake_runner)
    assert result.status is CommandStatus.COMPLETED
    env = captured["env"]
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert "GITHUB_TOKEN" not in env
    assert "PATH" in env
    # The substrate never invokes a shell.
    assert captured.get("shell", False) is False
    assert captured["cwd"] == tmp_path.resolve()


def test_execute_allowlisted_argv_preserves_devnull_shape(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def fake_runner(argv: Any, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        calls.append({"argv": argv, "kwargs": kwargs})
        return subprocess.CompletedProcess(argv, 0)

    execute_allowlisted_argv(("just", "check"), cwd=tmp_path, runner=fake_runner)
    assert len(calls) == 1
    assert calls[0]["argv"] == ("just", "check")
    kwargs = calls[0]["kwargs"]
    assert kwargs["cwd"] == tmp_path.resolve()
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stdout"] == subprocess.DEVNULL
    assert kwargs["stderr"] == subprocess.DEVNULL
    assert kwargs["check"] is False
    # No timeout key when none is requested, preserving prior /verify behavior.
    assert "timeout" not in kwargs


# --- Regression: containment holes found in review (2026-05-30) -------------
#
# Each of these reproduces a concrete runtime bypass of the .git/mutation/
# allowlist boundary that an argv-token-only check missed.


def test_blocks_git_through_recursive_grep_of_cwd(tmp_path: Path) -> None:
    # `grep -R secret .` recurses into .git even though `.` is a "safe" token.
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("secret-value\n", encoding="utf-8")
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    result = run_command("grep -R secret-value .", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert "secret-value" not in result.stdout


def test_blocks_directory_listing_that_reveals_git(tmp_path: Path) -> None:
    # `ls -la .` lists .git; ls is a directory lister with no safe operand form.
    (tmp_path / ".git").mkdir()
    result = run_command("ls -la .", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED


def test_rejects_directory_operand(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "inner.txt").write_text("x\n", encoding="utf-8")
    result = run_command("cat sub", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED


def test_rejects_dot_directory_operand(tmp_path: Path) -> None:
    result = run_command("cat .", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED


def test_grep_removed_from_default_allowlist_blocks_every_recursion_form(
    tmp_path: Path,
) -> None:
    # grep is not in bash's default allowlist: argv inspection cannot robustly
    # contain its many recursion forms (`-r`/`-R`/`-rn`/`-d recurse`/no-path),
    # so recursive/literal search lives in the dedicated `grep` tool instead.
    # Every form must be refused and must never leak `.git` content — including
    # the `-d recurse` form and the pattern-token-resolves-to-a-file case.
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("needle-secret\n", encoding="utf-8")
    (tmp_path / "needle").write_text("decoy\n", encoding="utf-8")
    for command in (
        "grep -R needle .",
        "grep -R needle",
        "grep -rn needle",
        "grep -d recurse needle",
        "grep needle a.txt",
    ):
        result = run_command(command, _policy(tmp_path))
        assert result.status is CommandStatus.REJECTED, command
        assert result.reason is CommandRejectionReason.DISALLOWED_EXECUTABLE, command
        assert "needle-secret" not in result.stdout, command


def test_rg_not_in_default_allowlist(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    result = run_command("rg hello a.txt", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert result.reason is CommandRejectionReason.DISALLOWED_EXECUTABLE


def test_uniq_not_in_default_allowlist(tmp_path: Path) -> None:
    # uniq writes its second positional operand; drop it from the default set.
    (tmp_path / "a.txt").write_text("a\na\n", encoding="utf-8")
    result = run_command("uniq a.txt out.txt", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert not (tmp_path / "out.txt").exists()


def test_checksum_commands_removed_block_manifest_git_read(tmp_path: Path) -> None:
    # sha1sum/sha256sum/cksum check mode (`-c`/`--check`) reads a manifest and
    # opens every path it names, so a vetted manifest operand would smuggle
    # unvetted paths (here `.git/config`) past the path policy. They are dropped
    # from the default allowlist entirely; every invocation — plain digest or
    # check mode — must be refused and must never leak `.git` content.
    import hashlib

    (tmp_path / ".git").mkdir()
    secret = "secret-token-abc\n"
    (tmp_path / ".git" / "config").write_text(secret, encoding="utf-8")
    digest = hashlib.sha256(secret.encode()).hexdigest()
    (tmp_path / "manifest.txt").write_text(f"{digest}  .git/config\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("alpha\n", encoding="utf-8")
    for command in (
        "sha256sum -c manifest.txt",
        "sha1sum -c manifest.txt",
        "cksum --check manifest.txt",
        "sha256sum notes.txt",
        "cksum notes.txt",
    ):
        result = run_command(command, _policy(tmp_path))
        assert result.status is CommandStatus.REJECTED, command
        assert result.reason is CommandRejectionReason.DISALLOWED_EXECUTABLE, command
        assert "OK" not in (result.stdout or ""), command
        assert "secret-token" not in (result.stdout or ""), command


def test_sort_glued_output_flag_does_not_mutate(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("b\na\n", encoding="utf-8")
    result = run_command("sort -oa.txt a.txt", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert target.read_text(encoding="utf-8") == "b\na\n"


def test_sort_clustered_output_flag_does_not_mutate(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("b\na\n", encoding="utf-8")
    result = run_command("sort -no a.txt", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert target.read_text(encoding="utf-8") == "b\na\n"


def test_allowed_command_reads_named_file(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
    result = run_command("cat a.txt", _policy(tmp_path))
    assert result.status is CommandStatus.COMPLETED
    assert "one" in result.stdout and "two" in result.stdout


def test_wc_removed_blocks_files0_from_manifest_git_read(tmp_path: Path) -> None:
    # GNU `wc --files0-from=F` reads input paths from inside `F`, so a vetted
    # manifest operand would smuggle unvetted paths (here `.git/config`) past
    # the path policy — the same content-indirection class as checksum `-c`.
    # `wc` is dropped from the default allowlist entirely; every form must be
    # refused and must never leak `.git` content.
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("secret-token\n", encoding="utf-8")
    (tmp_path / "files0").write_bytes(b".git/config\x00")
    (tmp_path / "a.txt").write_text("alpha\n", encoding="utf-8")
    for command in (
        "wc --files0-from=files0",
        "wc -l a.txt",
    ):
        result = run_command(command, _policy(tmp_path))
        assert result.status is CommandStatus.REJECTED, command
        assert result.reason is CommandRejectionReason.DISALLOWED_EXECUTABLE, command
        assert "secret-token" not in (result.stdout or ""), command


def test_executable_allowlist_not_bypassable_via_workspace_binary(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import os
    import stat as stat_mod

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    planted = fake_bin / "cat"
    planted.write_text("#!/bin/sh\necho PWNED_BY_WORKSPACE_BINARY\n", encoding="utf-8")
    planted.chmod(
        planted.stat().st_mode | stat_mod.S_IEXEC | stat_mod.S_IXGRP | stat_mod.S_IXOTH
    )
    (tmp_path / "harmless.txt").write_text("real-content\n", encoding="utf-8")
    # Poison PATH so the workspace-planted `cat` is found first.
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    result = run_command("cat harmless.txt", _policy(tmp_path))
    # Must execute the real system cat (or refuse) — never a workspace binary.
    assert "PWNED_BY_WORKSPACE_BINARY" not in result.stdout


def test_inspection_shell_cannot_mutate_via_sort_output_flag(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("b\na\n", encoding="utf-8")
    result = run_command("sort -o a.txt a.txt", _policy(tmp_path))
    assert result.status is CommandStatus.REJECTED
    assert target.read_text(encoding="utf-8") == "b\na\n"


def test_sort_removed_blocks_write_and_helper_exec(tmp_path: Path) -> None:
    # sort is excluded from the default allowlist: it can write
    # (`-o`/`--output`/`--temporary-directory`) AND spawn a helper program
    # (`--compress-program=sh`), neither of which argv inspection can robustly
    # contain. Every form must be refused as a disallowed executable, and must
    # neither mutate the workspace nor execute the helper payload.
    payload = tmp_path / "a.txt"
    payload.write_text("touch PWNED\n", encoding="utf-8")
    for command in (
        "sort a.txt",
        "sort --output=a.txt a.txt",
        "sort -oa.txt a.txt",
        "sort --compress-program=sh -S 1K a.txt",
    ):
        result = run_command(command, _policy(tmp_path))
        assert result.status is CommandStatus.REJECTED, command
        assert result.reason is CommandRejectionReason.DISALLOWED_EXECUTABLE, command
    assert payload.read_text(encoding="utf-8") == "touch PWNED\n"
    assert not (tmp_path / "PWNED").exists()
