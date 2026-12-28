"""The fake remote execution environment (DE32b4).

A second adapter with its own file-system id, served by a child process
over a JSON line protocol: every request, result and error crosses the
boundary as data and cancellation is a message. It omits output outside
the caller's ``window`` (Pi's ``skipped`` rules), passes every file and
shell conformance case of DE32b1 and DE32b3, and answers every pending
call with ``unknown`` when the remote dies, without hanging; it does not
reconnect.
"""

from __future__ import annotations

import os
import signal
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from env_conformance import ConformanceOptions, aborted, cases, error_code

from pipy_harness.native.durable.env.local import LOCAL_ID, LocalExecutionEnv
from pipy_harness.native.durable.env.local_watch import LocalWatchOptions
from pipy_harness.native.durable.env.remote import FakeRemote, RemoteExecutionEnv
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    FileError,
    Ok,
    get_or_throw,
)
from pipy_harness.native.durable.env.types import (
    ExecutionEnv,
    FileSystem,
    ShellOutputInfo,
    ShellOutputWindow,
    ShellSpillOptions,
)


def _symlink(env: FileSystem, target: str, link: str) -> None:
    # The fake remote serves this host's files under its own id.
    os.symlink(target, os.path.join(env.cwd, link))


OPTIONS = ConformanceOptions(symlink=_symlink)
FAST_WATCH = LocalWatchOptions(poll_interval_ms=100)


@pytest.fixture(scope="module")
def remote() -> Iterator[FakeRemote]:
    server = FakeRemote.start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "cwd"
    path.mkdir()
    return path.resolve()


@pytest.fixture
def env(remote: FakeRemote, root: Path) -> Iterator[RemoteExecutionEnv]:
    environment = remote.env(cwd=str(root), watch=FAST_WATCH)
    try:
        yield environment
    finally:
        environment.cleanup()


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_until(check, seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def read_pgid(path: Path) -> int:
    assert wait_until(lambda: path.exists() and path.read_text().strip() != "")
    return int(path.read_text())


@pytest.mark.parametrize("name", sorted(cases(OPTIONS)))
def test_conformance(name: str, env: RemoteExecutionEnv) -> None:
    cases(OPTIONS)[name](env, OPTIONS)


# Identity


def test_the_remote_is_an_execution_environment_with_its_own_id(
    remote: FakeRemote, root: Path
) -> None:
    env: ExecutionEnv = remote.env(cwd=str(root))
    other = remote.env(cwd="/")
    assert env.id == other.id == remote.id
    assert env.id != LOCAL_ID
    assert env.cwd == str(root)
    second = FakeRemote.start()
    try:
        assert second.env(cwd=str(root)).id not in (env.id, LOCAL_ID)
    finally:
        second.close()
    named = FakeRemote.start(fs_id="fake-remote:named")
    try:
        assert named.env(cwd="/").id == "fake-remote:named"
    finally:
        named.close()


def test_equal_ids_share_the_mutation_key_and_different_ids_never_do(
    remote: FakeRemote, root: Path
) -> None:
    """DE33d serializes file mutations by (file-system id, canonical path)."""

    (root / "sub").mkdir()
    (root / "file.txt").write_text("x")
    first = remote.env(cwd=str(root))
    second = remote.env(cwd=str(root / "sub"))
    local = LocalExecutionEnv(cwd=str(root))

    def key(env: FileSystem, path: str) -> tuple[str, str]:
        return env.id, get_or_throw(env.canonical_path(path))

    assert key(first, "file.txt") == key(second, "../file.txt")
    # The same host path under another id is another file namespace.
    assert key(local, "file.txt")[1] == key(first, "file.txt")[1]
    assert key(local, "file.txt") != key(first, "file.txt")


# Data across the boundary


def test_failures_cross_the_boundary_as_errors_with_codes_and_paths(
    env: RemoteExecutionEnv, root: Path
) -> None:
    missing = env.read_text_file("missing.txt")
    assert isinstance(missing, Err)
    assert isinstance(missing.error, FileError)
    assert (missing.error.code, missing.error.path) == (
        "not_found",
        str(root / "missing.txt"),
    )
    assert missing.error.message
    with pytest.raises(FileError):
        get_or_throw(missing)
    renamed = env.rename_file("nope", "other")
    assert isinstance(renamed, Err) and renamed.error.path == str(root / "nope")
    spawn = env.exec([])
    assert isinstance(spawn, Err) and isinstance(spawn.error, ExecutionError)
    assert (spawn.error.code, spawn.error.message) == (
        "spawn_error",
        "Empty argv: no program to run",
    )


def test_values_cross_the_boundary_unchanged(
    env: RemoteExecutionEnv, root: Path
) -> None:
    data = bytes(range(256)) * 3
    get_or_throw(env.write_file("bytes.bin", data))
    assert (root / "bytes.bin").read_bytes() == data
    assert get_or_throw(env.read_binary_file("bytes.bin")) == data
    # A lone surrogate is written as Node writes it; a pair is one character.
    get_or_throw(env.write_file("text.txt", "a\ud800b😀"))
    assert (root / "text.txt").read_bytes() == "a�b\U0001f600".encode()
    get_or_throw(env.append_file("text.txt", "\n﻿z"))
    assert get_or_throw(env.read_text_lines("text.txt")) == [
        "a�b\U0001f600",
        "﻿z",
    ]
    info = get_or_throw(env.file_info("text.txt"))
    local = get_or_throw(LocalExecutionEnv(cwd=str(root)).file_info("text.txt"))
    assert info == local
    # The remote's home (its HOME when it started) is not the test's.
    home = get_or_throw(env.absolute_path("~/x"))
    assert home.startswith("/") and home.endswith("/x") and "~" not in home
    assert get_or_throw(env.join_path(["a", "..", "b/"])) == "b/"
    assert get_or_throw(env.exists("text.txt")) is True
    assert sorted(i.name for i in get_or_throw(env.list_dir("."))) == [
        "bytes.bin",
        "text.txt",
    ]
    temp = get_or_throw(env.create_temp_file(prefix="p-", suffix=".s"))
    assert os.path.basename(temp).startswith("p-") and temp.endswith(".s")
    assert get_or_throw(env.exists(temp)) is True
    get_or_throw(env.remove(os.path.dirname(temp), recursive=True))


def test_readers_live_in_the_remote(env: RemoteExecutionEnv, root: Path) -> None:
    (root / "lines.txt").write_bytes(b"\xef\xbb\xbfone\r\ntwo\nthree")
    reader = get_or_throw(env.open_text_line_reader("lines.txt"))
    lines = []
    while (line := get_or_throw(reader.read_line())) is not None:
        lines.append((line.text, line.terminated))
    reader.close()
    reader.close()
    assert lines == [("one\r", True), ("two", True), ("three", False)]
    assert error_code(reader.read_line()) == "invalid"
    binary = get_or_throw(env.open_binary_reader("lines.txt"))
    scan = get_or_throw(binary.scan_lines(1, 2))
    local = LocalExecutionEnv(cwd=str(root))
    local_reader = get_or_throw(local.open_binary_reader("lines.txt"))
    assert scan == get_or_throw(local_reader.scan_lines(1, 2))
    local_reader.close()
    binary.close()
    pages = get_or_throw(env.open_dir_reader("."))
    page = get_or_throw(pages.next(10))
    assert [entry.name for entry in page.entries] == ["lines.txt"] and page.done
    pages.close()


def test_a_set_event_answers_aborted_without_side_effects(
    env: RemoteExecutionEnv, root: Path
) -> None:
    assert error_code(env.write_file("x.txt", "x", cancel=aborted())) == "aborted"
    assert not (root / "x.txt").exists()
    assert error_code(env.create_dir("d", cancel=aborted())) == "aborted"
    assert not (root / "d").exists()
    assert error_code(env.exec("touch ran", cancel=aborted())) == "aborted"
    time.sleep(0.2)
    assert not (root / "ran").exists()


def test_invalid_timeouts_and_windows_are_refused_before_spawning(
    env: RemoteExecutionEnv, root: Path
) -> None:
    for timeout in (0, -1, float("nan"), float("inf"), 2147484, 10**400, True, "1"):
        result = env.exec("touch ran", timeout=timeout)  # type: ignore[arg-type]
        assert error_code(result) == "timeout"
        assert isinstance(result, Err) and result.error.message.startswith(
            "Invalid timeout"
        )
    bad = ShellOutputWindow(
        max_bytes=-1, max_lines=1, min_interval_ms=0, bytes_per_second=1
    )
    result = env.exec("touch ran", window=bad)
    assert isinstance(result, Err) and result.error.code == "unknown"
    assert result.error.message.startswith("Invalid output window")
    time.sleep(0.2)
    assert not (root / "ran").exists()


# The shell across the boundary


def test_cancellation_is_a_message_that_kills_only_that_command(
    env: RemoteExecutionEnv, root: Path
) -> None:
    script = "echo $$ > {name}.pgid; sleep 30 & wait"
    cancel = threading.Event()
    outcomes: dict[str, object] = {}

    def run(name: str, event: threading.Event | None) -> None:
        outcomes[name] = env.exec(script.format(name=name), cancel=event)

    sibling_cancel = threading.Event()
    threads = [
        threading.Thread(target=run, args=("one", cancel)),
        threading.Thread(target=run, args=("two", sibling_cancel)),
    ]
    for thread in threads:
        thread.start()
    one, two = read_pgid(root / "one.pgid"), read_pgid(root / "two.pgid")
    try:
        cancel.set()
        threads[0].join(10)
        assert error_code(outcomes["one"]) == "aborted"  # type: ignore[arg-type]
        assert wait_until(lambda: not group_alive(one))
        assert group_alive(two)
    finally:
        sibling_cancel.set()
        for thread in threads:
            thread.join(10)
        for pgid in (one, two):
            if group_alive(pgid):
                os.killpg(pgid, signal.SIGKILL)
    assert error_code(outcomes["two"]) == "aborted"  # type: ignore[arg-type]


def test_cleanup_kills_only_this_environments_commands(
    remote: FakeRemote, root: Path
) -> None:
    first = remote.env(cwd=str(root))
    second = remote.env(cwd=str(root))
    outcomes: dict[str, object] = {}

    def run(name: str, env: RemoteExecutionEnv, cancel: threading.Event) -> None:
        outcomes[name] = env.exec(
            f"echo $$ > {name}.pgid; exec sleep 30", cancel=cancel
        )

    stop = threading.Event()
    threads = [
        threading.Thread(target=run, args=("one", first, threading.Event())),
        threading.Thread(target=run, args=("two", second, stop)),
    ]
    for thread in threads:
        thread.start()
    one, two = read_pgid(root / "one.pgid"), read_pgid(root / "two.pgid")
    try:
        first.cleanup()
        threads[0].join(10)
        assert get_or_throw(outcomes["one"]).exit_code == 137  # type: ignore[arg-type]
        assert group_alive(two)
        first.cleanup()
        assert get_or_throw(first.exec("exit 4")).exit_code == 4
    finally:
        stop.set()
        for thread in threads:
            thread.join(10)
        for pgid in (one, two):
            if group_alive(pgid):
                os.killpg(pgid, signal.SIGKILL)


def test_a_raising_callback_is_a_callback_error_and_kills_the_command(
    env: RemoteExecutionEnv, root: Path
) -> None:
    seen: list[str] = []

    def on_output(text: str, info: ShellOutputInfo) -> None:
        seen.append(text)
        raise ValueError("stop here")

    result = env.exec(
        "echo $$ > cb.pgid; echo first; sleep 0.3; while :; do echo more; sleep 0.05; done",
        on_output=on_output,
    )
    assert isinstance(result, Err)
    assert (result.error.code, result.error.message) == ("callback_error", "stop here")
    assert isinstance(result.error.__cause__, ValueError)
    assert seen == ["first\n"]
    assert wait_until(lambda: not group_alive(read_pgid(root / "cb.pgid")))


def test_spill_files_live_in_the_remote(env: RemoteExecutionEnv) -> None:
    output: list[str] = []
    result = get_or_throw(
        env.exec(
            "i=0; while [ $i -lt 50 ]; do echo line-$i; i=$((i+1)); done",
            spill=ShellSpillOptions(after_bytes=10_000, after_lines=10),
            on_output=lambda text, info: output.append(text),
        )
    )
    assert result.exit_code == 0 and result.spill_path is not None
    assert os.path.basename(result.spill_path).startswith("pi-output-")
    spilled = get_or_throw(env.read_text_file(result.spill_path))
    assert spilled == "".join(output) == "".join(f"line-{i}\n" for i in range(50))
    timed_out = env.exec(
        "i=0; while [ $i -lt 50 ]; do echo line-$i; i=$((i+1)); done; sleep 5",
        spill=ShellSpillOptions(after_bytes=10_000, after_lines=10),
        timeout=0.5,
    )
    assert isinstance(timed_out, Err)
    assert (timed_out.error.code, timed_out.error.message) == ("timeout", "timeout:0.5")
    assert timed_out.error.spill_path is not None
    assert get_or_throw(env.exists(timed_out.error.spill_path)) is True


def test_a_timeout_carries_the_shells_exit_across(env: RemoteExecutionEnv) -> None:
    left = env.exec("(while :; do echo x; done) & exit 7", timeout=1)
    assert isinstance(left, Err) and isinstance(left.error, ExecutionError)
    assert left.error.exited is not None
    assert left.error.exited.exit_code == 7
    assert 0 <= left.error.exited.after_ms <= 1000
    waited = env.exec("sleep 5", timeout=0.3)
    assert isinstance(waited, Err) and isinstance(waited.error, ExecutionError)
    assert waited.error.exited is None


def test_without_a_window_every_chunk_is_delivered(env: RemoteExecutionEnv) -> None:
    infos: list[ShellOutputInfo] = []
    text: list[str] = []

    def on_output(chunk: str, info: ShellOutputInfo) -> None:
        infos.append(info)
        text.append(chunk)

    result = env.exec(
        "i=0; while [ $i -lt 3000 ]; do echo line-$i; i=$((i+1)); done; printf é >&2",
        on_output=on_output,
    )
    assert get_or_throw(result).exit_code == 0
    assert all(info.skipped is None for info in infos)
    assert "".join(
        t for t, i in zip(text, infos, strict=True) if i.stream == "stdout"
    ) == "".join(f"line-{i}\n" for i in range(3000))
    assert (
        "".join(t for t, i in zip(text, infos, strict=True) if i.stream == "stderr")
        == "é"
    )


def test_a_window_omits_what_the_caller_drops_and_keeps_the_tail(
    env: RemoteExecutionEnv,
) -> None:
    """The remote samples the output every 50 ms; a burst between samples
    is cut to the window and the omission is reported before the chunk."""

    lines = 20000
    window = ShellOutputWindow(
        max_bytes=200, max_lines=5, min_interval_ms=50, bytes_per_second=1_000_000_000
    )
    delivered: list[tuple[str, ShellOutputInfo]] = []
    result = env.exec(
        f"i=0; while [ $i -lt {lines} ]; do echo line-$i; i=$((i+1)); done; sleep 0.2",
        window=window,
        on_output=lambda text, info: delivered.append((text, info)),
    )
    assert get_or_throw(result).exit_code == 0
    skips = [info.skipped for _, info in delivered if info.skipped is not None]
    assert skips, "a burst larger than the window is omitted"
    expected = "".join(f"line-{index}\n" for index in range(lines))
    total_bytes = sum(len(text.encode()) for text, _ in delivered) + sum(
        skip.bytes for skip in skips
    )
    total_newlines = sum(text.count("\n") for text, _ in delivered) + sum(
        skip.newlines for skip in skips
    )
    assert (total_bytes, total_newlines) == (len(expected.encode()), lines)
    # Reassemble: an omission is the expected text it stands for.
    position = 0
    for text, info in delivered:
        if info.skipped is not None:
            omitted = expected[position : position + info.skipped.bytes]
            assert info.skipped.newlines == omitted.count("\n")
            assert info.skipped.ends_with_newline == omitted.endswith("\n")
            position += info.skipped.bytes
            assert (
                len(text.encode()) > window.max_bytes
                or text.count("\n") > window.max_lines
            )
        assert expected.startswith(text, position)
        position += len(text)
    assert position == len(expected)
    # Far less than the output crossed the boundary.
    assert sum(len(text) for text, _ in delivered) < len(expected) // 2


def test_a_window_paces_samples_by_size(env: RemoteExecutionEnv) -> None:
    """Each sample pauses the next by its size at ``bytes_per_second``."""

    window = ShellOutputWindow(
        max_bytes=100_000, max_lines=100_000, min_interval_ms=0, bytes_per_second=2_000
    )
    times: list[float] = []
    started = time.monotonic()
    result = env.exec(
        "printf '%0400d' 0; sleep 0.05; printf x; sleep 0.5; printf y",
        window=window,
        on_output=lambda text, info: times.append(time.monotonic() - started),
    )
    assert get_or_throw(result).exit_code == 0
    # 400 bytes at 2000 bytes per second hold the next sample back 0.2 s;
    # the last sample goes as soon as the command ends.
    assert len(times) == 3
    assert 0.15 <= times[1] - times[0] < 0.45


# The remote's death


def test_the_remotes_death_answers_pending_calls_with_unknown(root: Path) -> None:
    remote = FakeRemote.start()
    try:
        env = remote.env(cwd=str(root))
        reader = get_or_throw(env.open_binary_reader(__file__))
        outcomes: dict[str, object] = {}
        started = threading.Event()

        def run() -> None:
            outcomes["exec"] = env.exec(
                "echo $$ > dead.pgid; echo go; exec sleep 30",
                on_output=lambda text, info: started.set(),
            )

        thread = threading.Thread(target=run)
        thread.start()
        assert started.wait(10)
        pgid = read_pgid(root / "dead.pgid")
        os.kill(remote.pid, signal.SIGKILL)
        thread.join(10)
        assert not thread.is_alive(), "a pending call hung after the remote died"
        failed = outcomes["exec"]
        assert isinstance(failed, Err) and isinstance(failed.error, ExecutionError)
        assert failed.error.code == "unknown"
        # Later calls fail the same way; nothing reconnects.
        time.sleep(0.2)
        for result in (
            env.read_text_file("x"),
            env.exists("."),
            reader.read(0, 10),
            reader.info(),
        ):
            assert isinstance(result, Err) and isinstance(result.error, FileError)
            assert result.error.code == "unknown"
        again = env.exec("true")
        assert isinstance(again, Err) and again.error.code == "unknown"
        reader.close()
        env.cleanup()
        assert not remote.alive
        # A dead remote's command outlives it, as a dead local host's does.
        assert group_alive(pgid)
        os.killpg(pgid, signal.SIGKILL)
    finally:
        remote.close()


def test_a_closed_remote_kills_its_commands_and_answers_unknown(root: Path) -> None:
    remote = FakeRemote.start()
    env = remote.env(cwd=str(root))
    outcomes: dict[str, object] = {}

    def run() -> None:
        outcomes["exec"] = env.exec("echo $$ > closed.pgid; exec sleep 30")

    thread = threading.Thread(target=run)
    thread.start()
    pgid = read_pgid(root / "closed.pgid")
    try:
        remote.close()
        thread.join(10)
        assert not thread.is_alive()
        assert error_code(outcomes["exec"]) in ("unknown", None)  # type: ignore[arg-type]
        # The server killed its commands once its client went away.
        assert wait_until(lambda: not group_alive(pgid))
        assert error_code(env.read_text_file("x")) == "unknown"
        remote.close()
    finally:
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)


def test_a_dead_remote_fails_reads_waiting_for_a_slow_answer(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call blocked on a FIFO in the remote is answered when it dies."""

    os.mkfifo(root / "pipe")
    remote = FakeRemote.start()
    try:
        env = remote.env(cwd=str(root))
        outcomes: dict[str, object] = {}
        thread = threading.Thread(
            target=lambda: outcomes.setdefault("read", env.read_text_file("pipe"))
        )
        thread.start()
        time.sleep(0.3)
        assert thread.is_alive()
        os.kill(remote.pid, signal.SIGKILL)
        thread.join(10)
        assert not thread.is_alive()
        assert error_code(outcomes["read"]) == "unknown"  # type: ignore[arg-type]
    finally:
        remote.close()


def test_ok_results_are_values(env: RemoteExecutionEnv) -> None:
    assert env.write_file("v.txt", "v") == Ok(None)


def test_a_cancel_reaches_a_command_that_prints_without_pause(
    env: RemoteExecutionEnv, root: Path
) -> None:
    """Output arriving faster than the cancel poll must not hide the cancel."""

    cancel = threading.Event()
    seen = threading.Event()
    outcome: dict[str, object] = {}

    def run() -> None:
        outcome["exec"] = env.exec(
            "echo $$ > chatty.pgid; while :; do echo tick; done",
            on_output=lambda text, info: seen.set(),
            cancel=cancel,
        )

    thread = threading.Thread(target=run)
    thread.start()
    pgid = read_pgid(root / "chatty.pgid")
    try:
        assert seen.wait(10)
        cancel.set()
        thread.join(10)
        assert not thread.is_alive(), "the cancel never reached the remote"
        assert error_code(outcome["exec"]) == "aborted"  # type: ignore[arg-type]
        assert wait_until(lambda: not group_alive(pgid))
    finally:
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)
        thread.join(10)
