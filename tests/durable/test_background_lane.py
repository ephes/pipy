"""DE31i: background reporters beside the main conversation.

Pi v1.5.0 runs every reserved task side by side, so in example 22 the main
agent answers while a reporter waits for its subagent, and the main agent's
``stop`` reaches the work the reporter waits for. Natively a background
invocation that starts an awaited wait parks: it leaves the main slot for an
owned slot and the main drain goes on with the main conversation's work.
Over Memory and SQLite, with reopen and SIGKILL cuts (SQLite) while the
reporter waits and while the main conversation answers beside it.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest
from test_subagent_background import (
    ASK,
    REPORT,
    SUMMARY,
    WAIT,
    WHALE,
    Harness,
    ScriptWire,
    blocked_child,
    by_kind,
    mirror_marked,
    release_when,
    submissions,
    transcript,
)
from test_tool_boundaries import isolated
from test_tool_conversations import tasks

from pipy_harness.native.durable.background_lane import parked
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

HELLO = "Hello, are you there?"


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture(name="harness")
def harness_fixture(tmp_path, monkeypatch, backend):
    isolated(monkeypatch, tmp_path)
    value = Harness(tmp_path, backend, ScriptWire())
    try:
        yield value
    finally:
        # A failed assertion must not leave a request held during close.
        value.wire.child_release.set()
        value.close()


def parked_kinds(harness):
    scheduler = harness.scheduler
    with scheduler._guard:
        ids = {invocation.task_id for invocation in parked(scheduler)}
    return sorted(r["kind"] for r in tasks(harness.session) if r["id"] in ids)


def answered(harness, text):
    return lambda: (
        transcript(harness.session, harness.main)[-1]
        == (
            "pi.assistant",
            text,
        )
    )


def test_the_main_agent_answers_while_a_reporter_waits(harness, backend):
    """While the subagent's request is held and its reporter waits, a new
    user turn of the main conversation runs and is answered; the reporter
    is parked, the child's run is still in flight. Released, the answer is
    reported once and the main agent reacts; a reopen reads the same."""
    child = blocked_child(harness)
    session, wire = harness.session, harness.wire
    harness.until(lambda: parked_kinds(harness) == ["app.subagent-reporter"])
    harness.turn(HELLO)
    harness.until(answered(harness, "?"))
    assert transcript(session, harness.main)[-2:] == [
        ("pi.user", HELLO),
        ("pi.assistant", "?"),
    ]
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["status"] == "running"
    (generation,) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert generation["state"]["status"] == "running"
    assert transcript(session, child) == [
        ("pi.user", "Summarize the plot of Moby Dick."),
    ]
    assert wire.order == ["main", "main", "child", "main"]
    wire.child_release.set()
    harness.settle()
    assert transcript(session, harness.main)[-2:] == [
        ("pi.user", REPORT),
        ("pi.assistant", "Noted."),
    ]
    assert transcript(session, child)[-1] == ("pi.assistant", SUMMARY)
    report = [s for s in submissions(session, harness.main) if "requestId" in s]
    assert [s["status"] for s in report] == ["done"]
    with harness.scheduler._guard:
        assert parked(harness.scheduler) == ()
    before = (transcript(session, harness.main), transcript(session, child))
    harness.scheduler = None
    session = harness.reopen()
    assert (transcript(session, harness.main), transcript(session, child)) == before


def test_the_main_agents_stop_reaches_a_sleeping_awaited_child(harness, backend):
    """The subagent sleeps for a retry backoff while its reporter waits:
    the main agent's ``Stop reader.`` turn runs, its ``stop`` aborts the
    sleeping run, the reporter's wait settles ``aborted`` and nothing is
    reported; a later ``send`` answers."""
    harness.start(retry=GenerationRetry(True, 1, 3_600_000, 3_600_000))
    spawn = {"action": "spawn", "name": "reader", "message": "Tell me more."}
    harness.turn(json.dumps(spawn))
    session = harness.session

    def child_sleeping():
        agents = harness.registry()["agents"]
        if "reader" not in agents:
            return False
        rows = tasks(
            session,
            conversationId=agents["reader"]["conversationId"],
            kind=GENERATION_NAME,
        )
        return bool(rows) and rows[-1]["state"]["status"] == "sleeping"

    harness.until(child_sleeping)
    harness.say("Stop reader.")
    child = harness.child()
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "completed"
    (generation,) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert generation["state"]["outcome"]["status"] == "aborted"
    (delivered,) = submissions(session, child)
    assert (delivered["status"], delivered["reason"]) == ("unanswered", "aborted")
    assert transcript(session, harness.main)[-2:] == [
        ("pi.tool-result", "Stopped reader."),
        ("pi.assistant", "OK. Stopped reader."),
    ]
    assert all(
        "[subagent" not in text for _k, text in transcript(session, harness.main)
    )
    harness.say(ASK)
    assert transcript(session, child)[-1] == ("pi.assistant", WHALE)
    assert transcript(session, harness.main)[-1] == ("pi.assistant", "Noted.")


def test_the_main_agents_stop_reaches_a_child_request_in_flight(harness, backend):
    """The subagent's request is in flight while its reporter waits: the
    main agent's ``stop`` marks the child's run on the reporter's owned
    drain and signals it; the run ends ``aborted``, the reporter completes
    without a report and the main agent answers the tool result."""
    child = blocked_child(harness)
    session, wire = harness.session, harness.wire
    harness.until(lambda: parked_kinds(harness) == ["app.subagent-reporter"])
    harness.turn("Stop reader.")

    async def release():
        await release_when(
            lambda: mirror_marked(harness.scheduler, conversationId=child),
            wire.child_release,
        )

    asyncio.run(asyncio.wait_for(release(), WAIT))
    harness.settle()
    (generation,) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert generation["state"]["outcome"]["status"] == "aborted"
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "completed"
    (delivered,) = submissions(session, child)
    assert (delivered["status"], delivered["reason"]) == ("unanswered", "aborted")
    assert transcript(session, harness.main)[-2:] == [
        ("pi.tool-result", "Stopped reader."),
        ("pi.assistant", "OK. Stopped reader."),
    ]
    assert all(
        "[subagent" not in text for _k, text in transcript(session, harness.main)
    )


def test_a_background_abort_reaches_a_parked_reporter(harness, backend):
    """``abort(background=True)`` of the main conversation reaches the
    parked reporter and the child's run it waits for (both in owned slots)."""
    child = blocked_child(harness)
    session, wire = harness.session, harness.wire
    harness.until(lambda: parked_kinds(harness) == ["app.subagent-reporter"])

    async def stop_everything():
        await asyncio.gather(
            harness.scheduler.aabort_conversation(harness.main, background=True),
            release_when(
                lambda: mirror_marked(harness.scheduler, conversationId=child),
                wire.child_release,
            ),
        )

    asyncio.run(asyncio.wait_for(stop_everything(), WAIT))
    harness.settle()
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "aborted"
    (generation,) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert generation["state"]["outcome"]["status"] == "aborted"
    assert harness.registry()["agents"]["reader"]["reported"] == []


@pytest.mark.parametrize("how", ["task", "leaf"])
def test_the_hosts_abort_of_a_parked_reporter_joins_its_run(harness, backend, how):
    """The host aborts the parked reporter itself (``aabort_task`` or
    ``aabort_leaf``): the abort finds its run in the owned slot it parked
    in, as it found it in the main slot, joins its retirement and the
    reporter ends ``aborted``; the subagent's answer is not reported."""
    child = blocked_child(harness)
    session, wire = harness.session, harness.wire
    harness.until(lambda: parked_kinds(harness) == ["app.subagent-reporter"])
    (reporter,) = by_kind(session, "app.subagent-reporter")
    scheduler = harness.scheduler
    abort = scheduler.aabort_task if how == "task" else scheduler.aabort_leaf

    async def stop():
        return await asyncio.wait_for(abort(reporter["id"]), WAIT)

    try:
        assert asyncio.run(stop()) == "marked"
        # The joined run was handed back marked; its abort phase follows.
        harness.until(
            lambda: (
                by_kind(session, "app.subagent-reporter")[0]["state"]["status"]
                == "terminal"
            )
        )
    finally:
        wire.child_release.set()
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "aborted"
    harness.settle()
    assert transcript(session, child)[-1] == ("pi.assistant", SUMMARY)
    assert harness.registry()["agents"]["reader"]["reported"] == []
    assert all(
        "[subagent" not in text for _k, text in transcript(session, harness.main)
    )


# -- SIGKILL while the reporter waits and while the main agent answers -----------

PROGRAM = r"""
import os, signal, sys, threading, time
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from test_background_lane import HELLO
from test_subagent_background import SPAWN, Harness, ScriptWire, transcript

path, cut = Path(sys.argv[1]), sys.argv[3]
kill_child = threading.Event()


def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain in the request until the kernel delivers the signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")


class Killing(ScriptWire):
    def hook(self, role, body):
        last = str(body["messages"][-1])
        if role == "child" and cut == "waiting":
            # The reporter waits (parked) while the main agent answers HELLO.
            self.child_entered.set()
            assert kill_child.wait(30)
            die()
        if role == "main" and cut == "beside" and HELLO in last:
            # The main agent answers while the child's request is held.
            assert self.child_entered.is_set()
            die()


wire = Killing()
wire.child_release.clear()
harness = Harness(path.parent, "sqlite", wire, path=path)
harness.start()
harness.turn(SPAWN)
assert wire.child_entered.wait(30)
harness.turn(HELLO)
if cut == "waiting":
    deadline = time.monotonic() + 30
    while transcript(harness.session, harness.main)[-1] != ("pi.assistant", "?"):
        assert time.monotonic() < deadline
        time.sleep(0.01)
    kill_child.set()
threading.Event().wait(30)
"""


def killed(tmp_path, cut):
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(path), os.path.dirname(__file__), cut],
        timeout=90,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    return path


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (reporter,) = [
            r for r in tasks(session) if r["kind"] == "app.subagent-reporter"
        ]
        main = reporter["conversationId"]
        (child,) = {
            r["conversationId"] for r in tasks(session) if r["conversationId"] != main
        }
        return (
            reporter["state"],
            transcript(session, main),
            transcript(session, child),
            [(r["status"], r.get("requestId")) for r in submissions(session, child)],
            main,
            child,
        )
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("cut", ["waiting", "beside"])
def test_a_restart_while_the_main_agent_answers_beside_a_reporter(
    tmp_path, monkeypatch, cut
):
    """SIGKILL inside the subagent's request after the main agent answered
    beside the waiting reporter (``waiting``), or inside the main agent's
    request while the subagent's is held (``beside``). Two reopens read the
    same state; after the restart the child answers once, the main agent
    answers the turn once and gets the report once."""
    isolated(monkeypatch, tmp_path)
    path = killed(tmp_path, cut)
    first = read_cut(path)
    assert read_cut(path) == first
    state, main_seen, child_seen, child_rows, main, child = first
    assert state["status"] == "running"
    assert state["checkpoint"] == {"phase": "deliver"}
    assert child_seen == [("pi.user", "Summarize the plot of Moby Dick.")]
    assert child_rows == [("placed", child_rows[0][1])]
    if cut == "waiting":
        assert main_seen[-2:] == [("pi.user", HELLO), ("pi.assistant", "?")]
    else:
        assert main_seen[-1] == ("pi.user", HELLO)
    wire = ScriptWire()
    harness = Harness(tmp_path, "sqlite", wire, path=path, create=False)
    harness.main = main
    try:
        harness.start(retry=GenerationRetry(True, 1, 1))
        harness.settle()
        session = harness.session
        expected = ["child", "main"] if cut == "waiting" else ["child", "main", "main"]
        assert sorted(wire.order) == sorted(expected)
        assert transcript(session, child) == [
            ("pi.user", "Summarize the plot of Moby Dick."),
            ("pi.assistant", SUMMARY),
        ]
        seen = transcript(session, main)
        assert seen.count(("pi.user", HELLO)) == 1
        assert seen.count(("pi.assistant", "?")) == 1
        assert seen.count(("pi.user", REPORT)) == 1
        assert seen[-1] == ("pi.assistant", "Noted.")
        (delivered,) = submissions(session, child)
        assert delivered["status"] == "done"
        reports = [r for r in submissions(session, main) if "requestId" in r]
        assert len(reports) == 1 and reports[0]["status"] == "done"
        (reporter,) = by_kind(session, "app.subagent-reporter")
        assert reporter["state"]["outcome"]["status"] == "completed"
    finally:
        harness.close()
