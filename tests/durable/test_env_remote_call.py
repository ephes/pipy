"""DE32b4: durable tool calls whose environment is the fake remote.

Memory and SQLite: a Session close while a tool's remote command runs
sends the cancellation as a message, the remote kills the command's group,
and after a reopen the unsafe call ends interrupted without a second run.
The remote's death while a tool's command runs answers the call with an
``unknown`` error instead of hanging; the call completes and the run goes
on. A SIGKILL of the host (SQLite, a child process): two reopens read the
same running call, which then settles interrupted without a second run;
the remote sees its client gone and kills the command, even a silent one.
"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest
from test_env_call import (
    Rig,
    last_kind,
    results,
    store_fixture,  # noqa: F401 - fixture
    tool_rows,
)
from test_env_exec_call import Exec, group_alive, pgid_of, wait_until
from test_tool_boundaries import isolated

from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.remote import FakeRemote
from pipy_harness.native.durable.env.results import Err
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture
def remote():
    server = FakeRemote.start()
    try:
        yield server
    finally:
        server.close()


def builder(remote: FakeRemote):
    return lambda target: remote.env(cwd=target.cwd or "/")


def test_a_session_close_cancels_the_remote_command(store, tmp_path, remote):
    session = store.session
    Conversations(session, env=builder(remote))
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
        Conversations(session, env=builder(remote))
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


def test_the_remotes_death_answers_the_running_call(store, tmp_path, remote):
    session = store.session
    Conversations(session, env=builder(remote))

    def kill_remote(text, info):
        if "started" in text:
            os.kill(remote.pid, signal.SIGKILL)

    probe = Exec("echo started; exec sleep 60", kill_remote)
    rig = Rig(tmp_path, (("probe",), ()), probe)
    conversation, _ = rig.admit(session)
    rig.run(session)
    pgid = pgid_of(tmp_path)
    try:
        (outcome,) = probe.outcomes
        assert isinstance(outcome, Err) and outcome.error.code == "unknown"
        (row,) = tool_rows(session)
        assert row["state"]["status"] == "terminal"
        (result,) = results(session, conversation)
        assert result.content.value == "error:unknown"
        assert last_kind(session, conversation) == "pi.assistant"
        assert not remote.alive
    finally:
        # A command of a remote that died outlives it (no reconnect).
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)


PROGRAM = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from test_env_call import Rig
from test_env_exec_call import Exec
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.remote import FakeRemote
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path = Path(sys.argv[1])
remote = FakeRemote.start()
(path.parent / "remote.pid").write_text(str(remote.pid))
session = Session(open_sqlite_storage(str(path), mode="create"))
Conversations(session, env=lambda target: remote.env(cwd=target.cwd or "/"))


def cut(text, info):
    # The remote command runs and has written: the host dies now.
    if "started" in text:
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain in the callback until the kernel delivers the signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")


rig = Rig(path.parent, (("probe",), ()), Exec("echo started; exec sleep 60", cut))
conversation, _ = rig.admit(session)
scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=rig.source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (row,) = tool_rows(session)
        return row["id"], row["state"]["status"], row["conversationId"]
    finally:
        session.close(timeout=10)


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_process_death_while_a_tool_command_runs_remotely(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(path), os.path.dirname(__file__)],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    pgid = pgid_of(tmp_path)
    server = int((tmp_path / "remote.pid").read_text())
    try:
        # The remote saw its client gone: it killed the silent command and
        # exited (a local host's silent command would outlive it).
        assert wait_until(lambda: not group_alive(pgid))
        assert wait_until(lambda: not process_alive(server))
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        first = read_cut(path)
        assert read_cut(path) == first
        _task, status, conversation = first
        assert status == "running"
        probe = Exec("exit 0")
        rig = Rig(tmp_path, ((),), probe)
        remote = FakeRemote.start()
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            Conversations(session, env=builder(remote))
            rig.run(session)
            (row,) = tool_rows(session)
            assert row["state"]["status"] == "terminal"
            (settled,) = results(session, conversation)
            assert settled.is_error and "interrupted" in settled.content.value
            assert last_kind(session, conversation) == "pi.assistant"
        finally:
            session.close(timeout=10)
            remote.close()
        assert probe.seen == []
        assert (tmp_path / "runs.log").read_text() == "run\n"
    finally:
        if group_alive(pgid):
            os.killpg(pgid, signal.SIGKILL)
        if process_alive(server):
            os.kill(server, signal.SIGKILL)
