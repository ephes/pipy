"""DE33e: the durable ``bash`` tool in a durable run.

Pi durable 1.5.0 (pin ``f9a26365``) ``harness-tools`` "answers a failing
command with its retained tail and diagnostics in order",
``harness-structured-output`` "gives callers of bash its retained output
and exit code, also for a nonzero exit" and ``harness-tools-recovery``
"answers a real bash command interrupted by close and reopen, then finishes
the run", over Memory and SQLite; the window the call passes to its
environment and what the environment skipped, through the real reporter;
and the DE16i launch guard carried to ``env.exec``: a Session close kills
the command's group and the store reopens, and after a SIGKILL of the host
a silent command that outlives it holds the store's guard, so a reopen is
refused with a diagnostic that names the call and the command's group
until that group is gone.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import admit
from test_env_call import Store, results, tool_rows
from test_env_exec_call import group_alive, pgid_of, wait_until
from test_tool_adapters import (
    completed,
    drain,
    ext,
    run,
    session_fixture,  # noqa: F401 - the Memory and SQLite session fixture
    setup,
    tool_results,
)
from test_tool_boundaries import isolated

from pipy_harness.native.durable import ownership
from pipy_harness.native.durable.coding_tools.bash import create_bash_tool
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import Ok
from pipy_harness.native.durable.env.types import (
    ShellExecResult,
    ShellOutputInfo,
    ShellOutputSkip,
    ShellOutputWindow,
)
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_progress_values import (
    PERIOD_BYTES_PER_SECOND,
    PERIOD_SECONDS,
)
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.native.tools.truncate import DEFAULT_MAX_BYTES, DEFAULT_MAX_LINES

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}


class Bash:
    """The durable ``bash`` tool; the model's ``{"x": 1}`` stands for
    ``{"command": command}``. ``cut`` sees each streamed chunk first."""

    def __init__(self, command, cut=None):
        self.tool = create_bash_tool()
        self.definition = self.tool.definition
        self.command, self.cut = command, cut

    def prepare_arguments(self, raw):
        return {"command": self.command}

    def invoke(self, request, context):
        if self.cut is not None:
            context = Cut(context, self.cut)
        return self.tool.invoke(request, context)


class Cut:
    """A call context whose ``output`` calls ``cut`` first."""

    def __init__(self, context, cut):
        self._context, self._cut = context, cut

    def output(self, text, skipped=None):
        self._cut(text)
        self._context.output(text, skipped)

    def __getattr__(self, name):
        return getattr(self._context, name)


def env_of(root, factory=LocalExecutionEnv):
    return lambda target: factory(cwd=str(root))


def text_of(result):
    return result.content.value


LINES = "i=1; while [ $i -le 3000 ]; do echo line-$i; i=$((i + 1)); done"


def test_a_failing_command_answers_with_its_tail_and_diagnostics_in_order(
    session, tmp_path
):
    Conversations(session, env=env_of(tmp_path))
    tools = [ext(Bash(LINES + "; exit 7"), replay="unsafe")]
    conversation, rows = run(session, tmp_path, tools, calls=("bash",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error
    text = text_of(result)
    assert text.startswith("line-1001\n")
    assert "line-3000\n<harness>\n[info (full_output)] Full output: " in text
    assert (
        "\n[error (exit_code)] Command exited with code 7\n"
        "[warning (truncated)] Output truncated to its end: 1000 lines, "
    ) in text
    spill = text.split("Full output: ", 1)[1].split("\n", 1)[0]
    assert Path(spill).read_text() == "".join(f"line-{i}\n" for i in range(1, 3001))


class Caller:
    """Calls ``bash`` twice as nested calls and records what it got."""

    commands: tuple[str, ...] = ("printf ok", "printf bad; exit 4")

    def __init__(self, root):
        self.root = Path(root)
        self.definition = ToolDefinition("caller", "caller", SCHEMA)

    def invoke(self, request, context):
        got = []
        for command in self.commands:
            result = context.nested_tools.execute("bash", {"command": command})
            got.append(
                {"is_error": result.is_error, "structured": result.structured_content}
            )
        (self.root / "nested.json").write_text(json.dumps(got))
        return ToolExecutionResult(
            request.tool_request_id,
            "called",
            provider_correlation_id=request.provider_correlation_id,
        )


def test_callers_of_bash_get_its_retained_output_and_exit_code(session, tmp_path):
    Conversations(session, env=env_of(tmp_path))
    tools = [
        ext(create_bash_tool(), replay="unsafe"),
        ext(Caller(tmp_path), replay="unsafe"),
    ]
    _conversation, rows = run(session, tmp_path, tools, calls=("caller",))
    assert completed(rows)
    assert json.loads((tmp_path / "nested.json").read_text()) == [
        {
            "is_error": False,
            "structured": {"output": "ok", "truncated": False, "exitCode": 0},
        },
        {
            "is_error": True,
            "structured": {"output": "bad", "truncated": False, "exitCode": 4},
        },
    ]


def test_a_caller_of_bash_gets_a_long_output_whole(session, tmp_path):
    """Pi 1.12 "gives callers of bash all of an output its window cut": the
    spill file's text, not the retained tail."""

    class LongCaller(Caller):
        commands = (LINES,)

    Conversations(session, env=env_of(tmp_path))
    tools = [
        ext(create_bash_tool(), replay="unsafe"),
        ext(LongCaller(tmp_path), replay="unsafe"),
    ]
    _conversation, rows = run(session, tmp_path, tools, calls=("caller",))
    assert completed(rows)
    (got,) = json.loads((tmp_path / "nested.json").read_text())
    structured = got["structured"]
    whole = "".join(f"line-{i}\n" for i in range(1, 3001))
    assert structured["output"] == whole
    assert structured["truncated"] is False and structured["exitCode"] == 0
    assert Path(structured["fullOutputPath"]).read_text() == whole


class Skipping(LocalExecutionEnv):
    """An environment that omits what the window drops: it reports a skip
    and then a chunk of 2001 lines, more than the window keeps."""

    windows: list[ShellOutputWindow | None] = []

    def exec(self, command, **options):
        type(self).windows.append(options.get("window"))
        chunk = "".join(f"l{i}\n" for i in range(2001))
        options["on_output"](
            chunk, ShellOutputInfo("stdout", ShellOutputSkip(100_000, 5000, True))
        )
        return Ok(ShellExecResult(0))


def test_the_window_goes_to_the_environment_and_skips_count_as_dropped(
    session, tmp_path
):
    Skipping.windows = []
    Conversations(session, env=env_of(tmp_path, Skipping))
    tools = [ext(Bash("anything"), replay="unsafe")]
    conversation, rows = run(session, tmp_path, tools, calls=("bash",))
    assert completed(rows)
    assert Skipping.windows == [
        ShellOutputWindow(
            DEFAULT_MAX_BYTES,
            DEFAULT_MAX_LINES,
            PERIOD_SECONDS * 1000,
            PERIOD_BYTES_PER_SECOND,
        )
    ]
    (result,) = tool_results(session, conversation)
    assert not result.is_error
    kept = "".join(f"l{i}\n" for i in range(1, 2001))
    assert text_of(result) == (
        kept + "<harness>\n[warning (truncated)] Output truncated to its end: "
        "5001 lines, 100004 bytes dropped\n</harness>"
    )


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture(name="store")
def store_fixture(tmp_path, monkeypatch, backend):
    isolated(monkeypatch, tmp_path)
    store = Store(tmp_path, backend)
    yield store
    store.session.close(timeout=10)


STARTED = "echo $$ > 1.pgid; echo run >> runs.log; echo started; sleep 30 & wait"


def test_a_session_close_kills_the_command_and_the_store_reopens(store, tmp_path):
    """DE16i's close on ``env.exec``: the close cancels the call, the
    command's group is gone, and (SQLite) no copy of the store's guard
    survives, so the reopen is admitted. The unsafe call then ends
    interrupted with what it had streamed; the command never runs again."""
    session = store.session
    Conversations(session, env=env_of(tmp_path))
    generation, tool, snapshot, source = setup(
        tmp_path, [ext(Bash(STARTED), replay="unsafe")], calls=("bash",)
    )
    conversation, _, _ = admit(session, generation, snapshot)
    scheduler = TaskScheduler(session, [generation, tool], agent=source)
    scheduler.open()
    scheduler.resume()
    pgid = pgid_of(tmp_path)
    try:
        assert wait_until(lambda: group_alive(pgid))
        session = store.reopen()
        assert wait_until(lambda: not group_alive(pgid))
        Conversations(session, env=env_of(tmp_path))
        drain(session, [generation, tool], source)
        (row,) = tool_rows(session)
        assert row["state"]["status"] == "terminal"
        (result,) = results(session, conversation)
        assert result.is_error and "interrupted" in result.content.value
        assert (tmp_path / "runs.log").read_text() == "run\n"
    finally:
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)


PROGRAM = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from generation_support import admit
from test_coding_tools_bash_receipt import Bash, env_of
from test_tool_adapters import ext, setup
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, script = Path(sys.argv[1]), sys.argv[3]
root = path.parent
session = Session(open_sqlite_storage(str(path), mode="create"))
Conversations(session, env=env_of(root))


def cut(text):
    # The command runs and has written: the host dies now.
    if "started" in text:
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain in the callback until the kernel delivers the signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")


generation, tool, snapshot, source = setup(
    root, [ext(Bash(script, cut), replay="unsafe")], calls=("bash",)
)
admit(session, generation, snapshot)
scheduler = TaskScheduler(session, [generation, tool], agent=source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""

PREFIX = "echo $$ > 1.pgid; echo run >> runs.log; "
SCRIPTS = {
    # Keeps writing: once the host is gone its next write meets a pipe
    # without a reader and SIGPIPE ends it.
    "writing": PREFIX + "echo started; while :; do echo tick; sleep 0.05; done",
    # Writes once and stays silent: nothing ends it.
    "silent": PREFIX + "echo started; exec sleep 60",
}


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (row,) = tool_rows(session)
        return row["id"], row["state"]["status"], row["conversationId"]
    finally:
        session.close(timeout=10)


def refused(path):
    with pytest.raises(ownership.StoreGuardHeld) as held:
        open_sqlite_storage(str(path), mode="open")
    return str(held.value)


@pytest.mark.parametrize("command", sorted(SCRIPTS))
def test_host_death_while_bash_runs_is_reported_through_the_launch_guard(
    tmp_path, monkeypatch, command
):
    """A SIGKILL of the host while the call's command runs. A writing
    command dies of SIGPIPE and the store reopens. A silent one outlives
    the host and holds the store's guard: every reopen is refused with
    the launch record (the call, the command's group, no completion) until
    the group is gone (here the test kills it by its exact id). Then two
    reopens read the same running call, and the call settles interrupted
    without a second run."""
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            PROGRAM,
            str(path),
            os.path.dirname(__file__),
            SCRIPTS[command],
        ],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    pgid = pgid_of(tmp_path)
    try:
        if command == "silent":
            assert group_alive(pgid)
            message = refused(path)
            assert refused(path) == message
            assert f"shell_pid={pgid} pgid={pgid} " in message
            assert "invocation=pipy-tool-" in message
            assert "no recorded completion" in message
            os.killpg(pgid, signal.SIGKILL)
        assert wait_until(lambda: not group_alive(pgid))
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        first = read_cut(path)
        assert read_cut(path) == first
        _task, status, conversation = first
        assert status == "running"
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            Conversations(session, env=env_of(tmp_path))
            generation, tool, _snapshot, source = setup(
                tmp_path, [ext(Bash("exit 0"), replay="unsafe")], calls=()
            )
            drain(session, [generation, tool], source)
            (row,) = tool_rows(session)
            assert row["state"]["status"] == "terminal"
            (settled,) = results(session, conversation)
            assert settled.is_error and "interrupted" in settled.content.value
        finally:
            session.close(timeout=10)
        assert (tmp_path / "runs.log").read_text() == "run\n"
    finally:
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)


def test_the_guard_is_released_once_the_call_completes(tmp_path, monkeypatch):
    """A completed guarded command leaves no copy of the guard behind: the
    store closes and reopens at once (SQLite)."""
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "session.sqlite"
    session = Session(open_sqlite_storage(str(path), mode="create"))
    try:
        Conversations(session, env=env_of(tmp_path))
        tools = [ext(Bash("printf done"), replay="unsafe")]
        conversation, rows = run(session, tmp_path, tools, calls=("bash",))
        assert completed(rows)
        (result,) = tool_results(session, conversation)
        assert text_of(result) == "done"
    finally:
        session.close(timeout=10)
    Session(open_sqlite_storage(str(path), mode="open")).close(timeout=10)


def test_threads_do_not_share_a_guarded_launch():
    # The guard is the calling thread's; another thread launches unguarded.
    from pipy_harness.native.durable.env import launch

    seen: list[object] = []

    class Guard:
        def spawn(self, invocation, popen):
            seen.append(invocation)
            return popen(())

    def other():
        launch.launch(lambda fds: subprocess.Popen(["true"], pass_fds=fds)).wait()

    with launch.guarded_launches(Guard(), "mine"):
        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
    assert seen == []
