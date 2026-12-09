"""DE25c2: ``onYield`` continuations (Pi 1.5.0 ``generation.ts`` ``answer``,
``takesContinuation``; ``harness-inbox``, ``harness-after-run`` and
``harness-turn-limit`` onYield cases).

A final answer asks the selected ``onYield`` hooks; the first ``continue``
appends a user message after the answer and the run goes on, unless the
inbox holds a user item or a queued reset. A taken continuation runs no
``afterRun`` for that answer and starts the run's turn count over. Native
continues the run in the same generation (as at a round end), so the
answer's generation does not complete there. Memory and SQLite generations
with an agent source, product runs over SQLite, and SIGKILL cuts.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from generation_support import admit
from report_routes import (
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_after_run import Probe, after_run_task, reopened, store
from test_agent_generation import Rig, entries, requests
from test_inbox_boundaries import queue, state
from test_product_after_run import agent_source
from test_product_session import profile, tools
from test_tool_boundaries import isolated, run_idle
from tool_support import CountedWire, counts

from pipy_harness import durable_product_api as api
from pipy_harness.native.agent.messages import AgentAssistantMessage
from pipy_harness.native.durable.agent import AgentChange
from pipy_harness.native.durable.generation_run_end import run_end_task
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.session_core import Session

MORE = "keep going"


def continue_once(asked, kill=False):
    """An ``onYield`` hook that continues while the conversation holds one
    user message, and records what it saw."""

    async def on_yield(answer, api_, context):
        asked.append((type(answer), api_.task_id))
        if kill:
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait(30)
            raise AssertionError("SIGKILL was not delivered")
        page = await api_.entries({}, 100)
        users = [e for e in page.items if e.to_tree()["kind"] == "pi.user"]
        return {"continue": MORE} if len(users) == 1 else None

    return on_yield


def yield_rig(root, rounds=((), ()), hook=None, asked=None, extra=()):
    rig = Rig(root, rounds)
    asked = [] if asked is None else asked
    rig.registry.install(
        Extension(
            "yield",
            hooks=(Hook("pi.generation", {"onYield": hook or continue_once(asked)}),),
        )
    )
    for extension in extra:
        rig.registry.install(extension)
    return rig, asked


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    return request.param


def texts(request):
    return [
        (type(m).__name__, getattr(getattr(m, "content", None), "value", None))
        for m in request.messages
    ]


def test_a_continuation_appends_a_user_message_and_the_run_goes_on(backend, tmp_path):
    rig, asked = yield_rig(tmp_path)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, record = rig.run(session)
        rows = entries(session, conversation)
        kinds = [r["kind"] for r in rows if r["kind"] != "pi.system"]
        assert kinds == ["pi.user", "pi.assistant", "pi.user", "pi.assistant"]
        answers = [r["id"] for r in rows if r["kind"] == "pi.assistant"]
        assert record["state"]["outcome"] == {
            "status": "completed",
            "result": {"entryId": answers[-1]},
        }
        sent = requests(rows)
        assert len(sent) == 2 and len(rig.wire.calls) == 2
        # The second request ends in the continuation, after the answer.
        assert texts(sent[1])[-3:] == [
            ("AgentUserMessage", "input"),
            ("AgentAssistantMessage", "done"),
            ("AgentUserMessage", MORE),
        ], texts(sent[1])
        assert asked == [(AgentAssistantMessage, record["id"])] * 2
        assert rig.reports == []
    finally:
        session.close(timeout=10)


def test_without_a_continue_the_answer_ends_the_run(backend, tmp_path):
    asked = []

    async def none(answer, api_, context):
        asked.append(answer)
        return None

    rig, _ = yield_rig(tmp_path, ((),), hook=none)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "completed"
        assert len(asked) == 1 and len(rig.wire.calls) == 1
    finally:
        session.close(timeout=10)


def test_an_invalid_continue_is_reported_and_the_next_hook_is_asked(backend, tmp_path):
    """The first valid ``continue`` wins; a broken return is reported with
    its extension and skipped."""

    async def broken(answer, api_, context):
        return {"continue": 5}

    rig = Rig(tmp_path, ((), ()))
    asked: list = []
    rig.registry.install(
        Extension("broken", hooks=(Hook("pi.generation", {"onYield": broken}),))
    )
    rig.registry.install(
        Extension(
            "yield",
            hooks=(Hook("pi.generation", {"onYield": continue_once(asked)}),),
        )
    )
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "completed"
        assert len(rig.wire.calls) == 2
        assert [extension for _, extension in rig.reports] == ["broken", "broken"]
    finally:
        session.close(timeout=10)


def test_a_continuation_starts_the_turn_count_over(backend, tmp_path):
    """maxTurns 2: answer (continued), then two tool rounds; without the
    reset the first round after the continuation would be the second turn."""
    rig, _ = yield_rig(tmp_path, ((), ("read",), ("read",), ()))
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, record = rig.run(session, AgentChange(max_turns=2))
        assert record["state"]["outcome"]["status"] == "completed"
        assert len(rig.wire.calls) == 3
    finally:
        session.close(timeout=10)


def test_a_taken_continuation_asks_no_after_run_for_its_answer(backend, tmp_path):
    probe = Probe()
    task = after_run_task(probe)

    async def asks(run, api_, context):
        probe.asked.append(run)
        return {"tasks": [run_end_task(task, {"label": "run"})]}

    rig, _ = yield_rig(
        tmp_path,
        extra=(
            Extension(
                "after-run",
                tasks=(task,),
                hooks=(Hook("pi.generation", {"afterRun": asks}),),
            ),
        ),
    )
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, _, generation = admit(session, rig.generation, rig.seed)
        scheduler = run_idle(session, [rig.generation, rig.tool])
        record = next(r.to_tree() for r in scheduler.inspect() if r.id == generation)
        rows = entries(session, conversation)
        users = [r["id"] for r in rows if r["kind"] == "pi.user"]
        answers = [r["id"] for r in rows if r["kind"] == "pi.assistant"]
        assert record["state"]["outcome"]["result"] == {"entryId": answers[-1]}
        # Asked once, for the answer that ended the run; the run began at
        # the input.
        assert probe.asked == [
            {
                "reason": "answer",
                "first": users[0],
                "answer": answers[-1],
                "last": answers[-1],
            }
        ]
        assert probe.runs == ["run"]
    finally:
        session.close(timeout=10)


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, cut = Path(sys.argv[2]), sys.argv[3]
from generation_support import admit
from test_tool_boundaries import run_idle
from test_yield_continuation import yield_rig
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def after(connection):
    users = sum(
        sqlite._decode(record)["kind"] == "pi.user"
        for (record,) in connection.execute("SELECT record FROM entries")
    )
    if users == 2:
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(30)
        raise AssertionError("SIGKILL was not delivered")

if cut == "committed":
    sqlite._after_commit = after
from test_yield_continuation import continue_once
rig, _ = yield_rig(root, hook=continue_once([], kill=cut == "hook"))
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
admit(session, rig.generation, rig.seed)
run_idle(session, [rig.generation, rig.tool])
raise AssertionError("the cut was not reached")
"""


@pytest.mark.parametrize("cut", ["hook", "committed"])
def test_sigkill_around_the_continuation_continues_once(tmp_path, monkeypatch, cut):
    """Killed inside the hook (nothing committed: the hook is asked again)
    or right after the continuation's commit (never asked again for that
    answer): one continuation entry, one request per answer."""
    isolated(monkeypatch, tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path), cut],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    rig, asked = yield_rig(tmp_path)
    session = Session(reopened("sqlite", None, tmp_path), on_report=route)
    try:
        scheduler = run_idle(session, [rig.generation, rig.tool])
        (record,) = [r.to_tree() for r in scheduler.inspect()]
        conversation = record["conversationId"]
        rows = entries(session, conversation)
        kinds = [r["kind"] for r in rows if r["kind"] != "pi.system"]
        assert kinds == ["pi.user", "pi.assistant", "pi.user", "pi.assistant"]
        assert record["state"]["outcome"]["status"] == "completed"
        assert len(rig.wire.calls) == 1
        # Asked again for the first answer only when the cut preceded the
        # continuation's commit.
        assert len(asked) == (2 if cut == "hook" else 1)
    finally:
        session.close(timeout=10)


def product_agent(registry, probe, hook):
    source = agent_source(registry, probe)
    source.registry.install(
        Extension("yield", hooks=(Hook("pi.generation", {"onYield": hook}),))
    )
    return source


def test_a_product_run_continues_and_holds_once_at_its_last_answer(tmp_path):
    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ())
    probe = Probe()
    asked: list = []

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=product_agent(registry, probe, continue_once(asked)),
        ) as p:
            admission = await p.submit("input")
            result = await p.resume()
            assert result.status == "terminal"
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            users = [e for e, kind, _ in seen["trace"] if kind == "pi.user"]
            answers = [e for e, kind, _ in seen["trace"] if kind == "pi.assistant"]
            entry_of = {eid: texts for eid, _, texts in seen["trace"]}
            assert entry_of[users[1]] == (MORE,)
            assert answers[0] < users[1] < answers[1]
            submission = seen["submissions"][admission.submission_id]
            assert (submission["status"], submission["answer"]) == ("done", answers[1])
            run = seen["runs"][admission.generation_task_id]
            assert run["active"] is False and run["end"] == answers[1]
            assert probe.asked == [
                {
                    "reason": "answer",
                    "first": users[0],
                    "answer": answers[1],
                    "last": answers[1],
                }
            ]
            assert probe.runs == ["run 1"]
            assert seen["latest"] == admission.generation_task_id
            # The completed projection shows the continuation.
            shown = [m.decode() for m in result.completed.messages]
            assert [type(m).__name__ for m in shown] == [
                "AgentUserMessage",
                "AgentAssistantMessage",
                "AgentUserMessage",
                "AgentAssistantMessage",
            ]
        assert counts(tmp_path)["providers"] == 2

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_queued_follow_up_declines_the_continuation(tmp_path):
    """Pi ``takesContinuation``: a user item in the inbox wins; the answer
    ends the run and the follow-up starts the next one."""
    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ())
    probe = Probe()
    holder: dict = {}
    asked: list = []

    async def queue_then_continue(answer, api_, context):
        asked.append(answer)
        if len(asked) == 1:
            holder["follow"] = await queue(holder["p"], "followUp", "f1")
        # Run 1 is declined (the follow-up is queued); run 2 continues once.
        return {"continue": MORE} if len(asked) <= 2 else None

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=product_agent(registry, probe, queue_then_continue),
        ) as p:
            holder["p"] = p
            admission = await p.submit("input")
            result = await p.resume()
            assert result.status == "terminal"
            seen = await state(p)
            follow = holder["follow"]
            assert seen["submissions"][follow]["status"] == "done"
            successor = seen["submissions"][follow]["runId"]
            assert successor != admission.generation_task_id
            entry_of = {eid: texts for eid, kind, texts in seen["trace"]}
            users = [e for e, kind, _ in seen["trace"] if kind == "pi.user"]
            # input, the follow-up, then the second run's continuation.
            assert [entry_of[u] for u in users] == [("input",), ("f1",), (MORE,)]
            first = seen["submissions"][admission.submission_id]
            answers = [e for e, kind, _ in seen["trace"] if kind == "pi.assistant"]
            assert (first["status"], first["answer"]) == ("done", answers[0])
            assert [run["reason"] for run in probe.asked] == ["answer", "answer"]
        assert counts(tmp_path)["providers"] == 3

    asyncio.run(asyncio.wait_for(scenario(), 30))
