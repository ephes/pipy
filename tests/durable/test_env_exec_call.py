"""DE32b3: a durable tool call that runs a command through its environment.

A Session close cuts the call while its command runs (Memory and SQLite):
the call's cancel event aborts ``exec``, which kills the command's process
group; after a reopen an unsafe call ends interrupted without a second run.
A SIGKILL of the host while the command runs (SQLite, a child process):
two reopens read the same running call, the call then settles interrupted
without a second run, and the command's group is gone once it writes (its
pipe's reader died with the host) or outlives the host when it is silent,
which ``docs/durable-env.md`` records.
"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest
from test_env_call import (
    Probe,
    Rig,
    last_kind,
    local,
    results,
    store_fixture,  # noqa: F401 - fixture
    tool_rows,
)
from test_tool_boundaries import isolated

from pipy_harness.native.durable.call_env import require_env
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.results import Err
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.tools.base import ToolExecutionResult


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_until(check, seconds: float = 15) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return check()


class Exec(Probe):
    """A model tool that runs ``script`` through its call's environment
    with the call's cancel event; it writes its process group to
    ``<n>.pgid`` (``n`` counts attempts) first."""

    def __init__(self, script: str, on_output=None):
        super().__init__()
        self.script = script
        self.on_output = on_output
        self.outcomes: list[object] = []

    def invoke(self, request, context):
        env = require_env(context)
        self.seen.append(env.cwd)
        attempt = len(self.seen)
        script = f"echo $$ > ../{attempt}.pgid; echo run >> ../runs.log; {self.script}"
        result = env.exec(
            script,
            cancel=context.cancel_event,
            on_output=self.on_output,
        )
        self.outcomes.append(result)
        text = (
            f"error:{result.error.code}"
            if isinstance(result, Err)
            else f"exit:{result.value.exit_code}"
        )
        return ToolExecutionResult(
            request.tool_request_id,
            text,
            provider_correlation_id=request.provider_correlation_id,
        )


def pgid_of(root: Path, attempt: int = 1) -> int:
    path = root / f"{attempt}.pgid"
    assert wait_until(lambda: path.exists() and path.read_text().strip() != "")
    return int(path.read_text())


def test_a_session_close_aborts_the_command_and_kills_its_group(store, tmp_path):
    """The Session's close cancels the call while its command runs: ``exec``
    answers ``aborted`` and the command's group is gone. After a reopen the
    unsafe call ends interrupted; the command never runs again."""
    session = store.session
    Conversations(session, env=local)
    probe = Exec("sleep 60 & wait")
    rig = Rig(tmp_path, (("probe",), ()), probe)
    conversation, _ = rig.admit(session)
    scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=rig.source)
    scheduler.open()
    scheduler.resume()
    pgid = pgid_of(tmp_path)
    try:
        assert group_alive(pgid)
        session = store.reopen()
        assert [type(o) for o in probe.outcomes] == [Err]
        assert probe.outcomes[0].error.code == "aborted"
        assert wait_until(lambda: not group_alive(pgid))
        Conversations(session, env=local)
        rig.run(session)
        (row,) = tool_rows(session)
        assert row["state"]["status"] == "terminal"
        (result,) = results(session, conversation)
        assert result.is_error and "interrupted" in result.content.value
        assert last_kind(session, conversation) == "pi.assistant"
        assert probe.seen == [rig.dir("one")]
        assert (tmp_path / "runs.log").read_text() == "run\n"
    finally:
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)


PROGRAM = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from test_env_call import Rig, local
from test_env_exec_call import Exec
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, script = Path(sys.argv[1]), sys.argv[3]
session = Session(open_sqlite_storage(str(path), mode="create"))
Conversations(session, env=local)


def cut(text, info):
    # The command runs and has written: the host dies now.
    if "started" in text:
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain in the callback until the kernel delivers the signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")


rig = Rig(path.parent, (("probe",), ()), Exec(script, cut))
conversation, _ = rig.admit(session)
scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=rig.source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""

SCRIPTS = {
    # Keeps writing: once the host is gone its next write meets a pipe
    # without a reader and SIGPIPE ends it.
    "writing": "echo started; while :; do echo tick; sleep 0.05; done",
    # Writes once and stays silent: nothing ends it.
    "silent": "echo started; exec sleep 60",
}


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (row,) = tool_rows(session)
        return row["id"], row["state"]["status"], row["conversationId"]
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("command", sorted(SCRIPTS))
def test_process_death_while_a_tool_command_runs(tmp_path, monkeypatch, command):
    """A SIGKILL of the host while the call's command runs. Two reopens
    read the same running call; the call then settles interrupted without
    a second run. A writing command's group is gone; a silent one outlives
    the host (the local environment cannot kill it once its host is dead)."""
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
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        first = read_cut(path)
        assert read_cut(path) == first
        _task, status, conversation = first
        assert status == "running"
        probe = Exec("exit 0")
        rig = Rig(tmp_path, ((),), probe)
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            Conversations(session, env=local)
            rig.run(session)
            (row,) = tool_rows(session)
            assert row["state"]["status"] == "terminal"
            (settled,) = results(session, conversation)
            assert settled.is_error and "interrupted" in settled.content.value
            assert last_kind(session, conversation) == "pi.assistant"
        finally:
            session.close(timeout=10)
        assert probe.seen == []
        assert (tmp_path / "runs.log").read_text() == "run\n"
        if command == "writing":
            assert wait_until(lambda: not group_alive(pgid))
        else:
            assert group_alive(pgid)
    finally:
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)
