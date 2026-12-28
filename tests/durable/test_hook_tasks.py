"""B33: tasks that ``afterTools`` and ``onYield`` hooks start (Pi 1.6).

Pi 1.12.0 (145f6b3a) ``harness-hook-tasks.test.ts``: ``afterTools`` tasks end
the run or answer it with a steer; ``onYield`` tasks decide whether an answer
stands while the run's inputs stay open. Memory and SQLite generations,
product runs over SQLite, reopened stores and a killed process.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from generation_support import Wire
from report_routes import report_routes_reset, route  # noqa: F401 - autouse
from test_after_run import Probe, after_run_task, reopened, store
from test_agent_generation import Rig, entries
from test_inbox_boundaries import queue, state
from test_product_after_run import agent_source, live_failure, until
from test_product_hold_cases import NONCE, handed_over, reopen
from test_product_session import profile, tools
from test_tool_boundaries import isolated, run_idle
from tool_support import CountedWire

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable import hook_tasks
from pipy_harness.native.durable.agent import AgentChange
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.hook_tasks import hook_task
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.sdk import DurableRunSelection

MORE = "review: add a test"


class Deciders:
    """An extension whose hook asks for one task the first time; the task
    waits for the gate and completes with ``result``."""

    def __init__(self, hook, result, gate=None, tasks=1):
        self.hook, self.result, self.gate = hook, result, gate
        self.asked: list[object] = []
        self.runs: list[int] = []
        self.aborted = 0
        self.entered = threading.Event()
        self.task = define_task(
            "test.decider",
            1,
            lambda input: {"phase": "decide"},
            {"decide": self.decide},
            self.abort,
        )

        async def after_tools(assistant, results, api_, context):
            return self.ask((assistant, results))

        async def on_yield(answer, api_, context):
            return self.ask(answer)

        def ask(value):
            self.asked.append(value)
            if len(self.asked) > 1:
                return None
            return {"tasks": [hook_task(self.task, None) for _ in range(tasks)]}

        self.ask = ask
        handler = after_tools if hook == "afterTools" else on_yield
        self.extension = Extension(
            "deciders",
            tasks=(self.task,),
            hooks=(Hook("pi.generation", {hook: handler}),),
        )

    async def decide(self, record, runtime, context):
        self.runs.append(record["id"])
        self.entered.set()
        while self.gate is not None and not self.gate.is_set():
            if context.signal.cancelled:
                return
            await asyncio.sleep(0.01)
        result = self.result
        if isinstance(result, list):
            result = result[len(self.runs) - 1]
        outcome = (
            {"status": "failed", "error": {"message": "no"}}
            if result == "fail"
            else {"status": "completed", "result": result}
        )
        await runtime.commit(lambda tx, row: {"status": "terminal", "outcome": outcome})

    async def abort(self, record, runtime, context):
        self.aborted += 1
        await runtime.commit(
            lambda tx, row: {"status": "terminal", "outcome": {"status": "aborted"}},
            context,
        )


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    return request.param


def started(root, rounds, deciders, *extra):
    rig = Rig(root, rounds)
    for extension in (deciders.extension, *extra):
        rig.registry.install(extension)
    return rig


def kinds(rows):
    return [r["kind"] for r in rows if r["kind"] != "pi.system"]


# afterTools ---------------------------------------------------------------


def test_an_after_tools_task_ends_the_run(backend, tmp_path):
    """As a round whose calls all asked to terminate: the tool-calling answer
    ends the run, without another request."""
    deciders = Deciders("afterTools", {"terminate": True})
    rig = started(tmp_path, (("read", "bash"), ()), deciders)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, record = rig.run(session)
        rows = entries(session, conversation)
        assert kinds(rows) == ["pi.user", "pi.assistant"] + ["pi.tool-result"] * 2
        (answer,) = [r["id"] for r in rows if r["kind"] == "pi.assistant"]
        results = tuple(r["id"] for r in rows if r["kind"] == "pi.tool-result")
        assert record["state"]["outcome"] == {
            "status": "completed",
            "result": {"entryId": answer},
        }
        # Asked once, with the round's results in call order.
        assert [(a, sorted(r)) for a, r in deciders.asked] == [
            (answer, sorted(results))
        ]
        assert len(rig.wire.calls) == 1 and rig.reports == []
    finally:
        session.close(timeout=10)


def test_an_after_tools_end_runs_the_after_run_tasks(backend, tmp_path):
    probe = Probe()
    task = after_run_task(probe)

    async def asks(run, api_, context):
        probe.asked.append(run)
        return {"tasks": [hook_task(task, {"label": run["reason"]})]}

    deciders = Deciders("afterTools", {"terminate": True})
    after_run = Extension(
        "after-run", tasks=(task,), hooks=(Hook("pi.generation", {"afterRun": asks}),)
    )
    rig = started(tmp_path, (("read",), ()), deciders, after_run)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        _, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "completed"
        assert probe.runs == ["terminate"] and len(rig.wire.calls) == 1
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("result", [None, {}, "fail"])
def test_the_run_goes_on_without_a_decision(backend, tmp_path, result):
    deciders = Deciders("afterTools", result)
    rig = started(tmp_path, (("read",), ("bash",), ()), deciders)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        _, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "completed"
        # Every round asks; the second one asked for nothing.
        assert len(deciders.asked) == 2 and len(deciders.runs) == 1
        assert len(rig.wire.calls) == 3 and rig.reports == []
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("result", [{"continue": "x"}, {"terminate": False}, 5])
def test_a_result_that_is_no_decision_is_reported(backend, tmp_path, result):
    deciders = Deciders("afterTools", result)
    rig = started(tmp_path, (("read",), ()), deciders)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        _, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "completed"
        assert len(rig.wire.calls) == 2
        ((text, extension),) = rig.reports
        assert "completed with no decision" in text and extension == "deciders"
    finally:
        session.close(timeout=10)


def test_the_turn_limit_still_ends_a_round_with_tasks(backend, tmp_path):
    deciders = Deciders("afterTools", None)
    rig = started(tmp_path, (("read",), ()), deciders)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        _, record = rig.run(session, AgentChange(max_turns=1))
        assert record["state"]["status"] == "terminal"
        assert len(deciders.runs) == 1 and len(rig.wire.calls) == 1
    finally:
        session.close(timeout=10)


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from generation_support import Wire, admit
from test_hook_tasks import Deciders, started
from test_tool_boundaries import run_idle
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

deciders = Deciders("afterTools", None)
def die(value):
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(30)
deciders.ask = die
rig = started(root, (("read",), ()), deciders)
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
admit(session, rig.generation, rig.seed)
run_idle(session, [rig.generation, rig.tool])
raise AssertionError("the cut was not reached")
"""


def test_hooks_are_asked_again_only_before_their_tasks_exist(tmp_path, monkeypatch):
    """Killed inside the hook: asked again. Closed while the task waits: the
    next process goes on waiting without asking."""
    isolated(monkeypatch, tmp_path)
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL
    deciders = Deciders("afterTools", {"terminate": True}, threading.Event())
    rig = started(tmp_path, ((),), deciders)
    session = Session(reopened("sqlite", None, tmp_path), on_report=route)

    def drive():
        with contextlib.suppress(Exception):
            run_idle(session, [rig.generation, rig.tool])

    idle = threading.Thread(target=drive)
    idle.start()
    assert deciders.entered.wait(10)
    session.close(timeout=10)
    idle.join(10)
    assert len(deciders.asked) == 1
    later = Deciders("afterTools", {"terminate": True})
    rig = started(tmp_path, ((),), later)
    session = Session(reopened("sqlite", None, tmp_path), on_report=route)
    try:
        scheduler = run_idle(session, [rig.generation, rig.tool])
        generation = next(
            row
            for row in (r.to_tree() for r in scheduler.inspect())
            if row["kind"] == "pi.generation"
        )
        assert generation["state"]["outcome"]["status"] == "completed"
        assert later.asked == [] and len(later.runs) == 1
        assert rig.wire.calls == []
    finally:
        session.close(timeout=10)


# onYield ------------------------------------------------------------------


def test_the_first_continuation_in_creation_order_continues_the_run(backend, tmp_path):
    deciders = Deciders("onYield", ["fail", {"continue": MORE}, None], tasks=3)
    rig = started(tmp_path, ((), ()), deciders)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, record = rig.run(session)
        rows = entries(session, conversation)
        assert kinds(rows) == ["pi.user", "pi.assistant"] * 2
        assert record["state"]["outcome"]["result"] == {"entryId": rows[-1]["id"]}
        assert MORE in str(rig.wire.calls[-1])
        assert len(deciders.asked) == 2 and len(rig.wire.calls) == 2
        assert rig.reports == []
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize(
    "result", [None, "fail", {"continue": 5}, {"continue": []}, {"other": 1}]
)
def test_the_answer_stands_without_a_valid_continuation(backend, tmp_path, result):
    probe = Probe()
    task = after_run_task(probe)

    async def asks(run, api_, context):
        probe.asked.append(run)
        return {"tasks": [hook_task(task, {"label": "run"})]}

    deciders = Deciders("onYield", result)
    after_run = Extension(
        "after-run", tasks=(task,), hooks=(Hook("pi.generation", {"afterRun": asks}),)
    )
    rig = started(tmp_path, ((),), deciders, after_run)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, record = rig.run(session)
        rows = entries(session, conversation)
        answer = next(r["id"] for r in rows if r["kind"] == "pi.assistant")
        assert record["state"]["outcome"]["result"] == {"entryId": answer}
        # The answer that stands then holds its run for the afterRun tasks.
        assert [r["answer"] for r in probe.asked] == [answer]
        assert probe.runs == ["run"] and rig.reports == []
    finally:
        session.close(timeout=10)


def test_rejected_requests_decide_and_the_answer_stands(backend, tmp_path):
    """Asking for tasks decides: the next hook is not asked, although every
    request was rejected and reported."""
    later = Deciders("onYield", {"continue": MORE})

    async def asks(answer, api_, context):
        return {"tasks": [hook_task(after_run_task(Probe(), "test.gone"), None)]}

    rig = Rig(tmp_path, ((),))
    rig.registry.install(
        Extension("broken", hooks=(Hook("pi.generation", {"onYield": asks}),))
    )
    rig.registry.install(later.extension)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        _, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "completed"
        assert later.asked == [] and len(rig.wire.calls) == 1
        assert rig.reports == [("Task test.gone is not installed", "broken")]
    finally:
        session.close(timeout=10)


# Product runs --------------------------------------------------------------


def options(tmp_path, deciders, wire, probe=None, **extra):
    registry = tools(tmp_path)
    source = agent_source(registry, probe)
    source.registry.install(deciders.extension)
    return {
        "workspace": tmp_path,
        "profile": profile(tmp_path, wire),
        "tools": registry,
        "agent": source,
        **extra,
    }


async def waiting(p, deciders):
    """Submit and run until the answer waits for its tasks; the submission,
    the running drive and what is committed."""
    admission = await p.submit("input")
    running = asyncio.create_task(p.resume())
    await until(deciders.entered.is_set)
    seen = await state(p)
    run = seen["runs"][admission.generation_task_id]
    answers = [e for e, kind, _ in seen["trace"] if kind == "pi.assistant"]
    # The answer is appended, the input not yet answered.
    assert run["yield"] == {"answer": answers[0], "tasks": deciders.runs}
    assert seen["submissions"][admission.submission_id]["status"] == "placed"
    return admission, running, answers[0]


def settled(seen, admission, answer):
    submission = seen["submissions"][admission.submission_id]
    assert (submission["status"], submission["answer"]) == ("done", answer)
    run = seen["runs"][admission.generation_task_id]
    assert run["active"] is False and "yield" not in run
    assert live_failure(seen) is None


def product(tmp_path, scenario, result=None, **extra):
    deciders = Deciders("onYield", result, threading.Event())
    wire = CountedWire(tmp_path, ())

    async def main():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite", **options(tmp_path, deciders, wire, **extra)
        ) as p:
            await scenario(p, deciders, wire)

    asyncio.run(asyncio.wait_for(main(), 60))


def test_a_product_run_keeps_its_input_open_and_continues(tmp_path):
    async def scenario(p, deciders, wire):
        admission, running, first = await waiting(p, deciders)
        deciders.gate.set()
        assert (await running).inspection.outcome == "completed"
        seen = await state(p)
        answers = [e for e, kind, _ in seen["trace"] if kind == "pi.assistant"]
        assert len(answers) == 2 and answers[0] == first
        settled(seen, admission, answers[1])
        assert len(wire.calls) == 2

    product(tmp_path, scenario, {"continue": MORE})


def test_a_product_answer_that_stands_ends_the_run(tmp_path):
    async def scenario(p, deciders, wire):
        admission, running, first = await waiting(p, deciders)
        deciders.gate.set()
        assert (await running).inspection.outcome == "completed"
        settled(await state(p), admission, first)
        assert len(wire.calls) == 1

    product(tmp_path, scenario)


def test_a_product_answer_that_stands_holds_for_its_after_run_tasks(tmp_path):
    probe = Probe()

    async def scenario(p, deciders, wire):
        admission, running, first = await waiting(p, deciders)
        assert probe.asked == []
        deciders.gate.set()
        assert (await running).inspection.outcome == "completed"
        settled(await state(p), admission, first)
        assert [r["answer"] for r in probe.asked] == [first]
        assert probe.runs == ["run 1"]

    product(tmp_path, scenario, probe=probe)


@pytest.mark.parametrize("ending", ["stands", "faulted"])
def test_a_retry_handed_the_run_settles_it_with_its_answer(
    tmp_path, monkeypatch, ending
):
    async def broken(*_args):
        raise RuntimeError("synthetic failure")

    if ending == "faulted":
        monkeypatch.setattr(hook_tasks, "_conclude", broken)
    deciders = Deciders("onYield", None)
    wire = Wire()

    async def scenario():
        path, run_id, retry = await handed_over(tmp_path, wire)
        registry: Registry[DurableTool] = Registry()
        registry.install(deciders.extension)
        async with await reopen(path, wire, AgentSource(registry)) as p:
            admission = await p.submit("ignored", request_id="key")
            result = await p.resume(DurableRunSelection(retry, NONCE))
            expected = "faulted" if ending == "faulted" else "completed"
            assert result.inspection.outcome == expected
            seen = await state(p)
            run = seen["runs"][run_id]
            assert run["active"] is False and "yield" not in run
            assert [a["status"] for a in run["attempts"]] == ["done"]
            assert seen["submissions"][admission.submission_id]["status"] == "done"
            assert live_failure(seen) is None
        assert len(deciders.runs) == 1

    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_a_message_queued_meanwhile_wins_over_the_continuation(tmp_path):
    async def scenario(p, deciders, wire):
        admission, running, first = await waiting(p, deciders)
        follow = await queue(p, "followUp", "a question")
        deciders.gate.set()
        await running
        seen = await state(p)
        settled(seen, admission, first)
        assert seen["submissions"][follow]["status"] == "done"
        texts = [t for _, kind, t in seen["trace"] if kind == "pi.user"]
        assert texts == [("input",), ("a question",)]

    product(tmp_path, scenario, {"continue": MORE})


def test_an_abort_meanwhile_settles_the_input_with_the_answer(tmp_path):
    async def scenario(p, deciders, wire):
        admission, running, first = await waiting(p, deciders)
        await p.abort()
        assert (await running).inspection.outcome == "aborted"
        seen = await state(p)
        settled(seen, admission, first)
        assert deciders.aborted == 1 and len(wire.calls) == 1

    product(tmp_path, scenario, {"continue": MORE})


def test_a_fault_meanwhile_settles_the_input_with_the_answer(tmp_path, monkeypatch):
    async def broken(*_args):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(hook_tasks, "_conclude", broken)

    async def scenario(p, deciders, wire):
        admission, running, first = await waiting(p, deciders)
        deciders.gate.set()
        assert (await running).inspection.outcome == "faulted"
        settled(await state(p), admission, first)

    product(tmp_path, scenario, {"continue": MORE})


@pytest.mark.parametrize("limited", [False, True])
def test_a_reopened_product_goes_on_waiting(tmp_path, monkeypatch, limited):
    """Closed while the task decides: the next session runs it to its end
    without asking the hook again. At the restart limit the run ends with
    its answer."""
    held = {}

    async def scenario(p, deciders, wire):
        held["run"] = await waiting(p, deciders)
        await p.close()
        await asyncio.gather(held["run"][1], return_exceptions=True)

    product(tmp_path, scenario)
    admission, _, first = held["run"]
    if limited:

        def cut(_self, record):
            record["restarts"] = 5
            return record["state"]["checkpoint"]["phase"] == "yield"

        from pipy_harness.native.durable.scheduler import TaskRuntime

        monkeypatch.setattr(TaskRuntime, "cut_off_too_often", cut)
    later = Deciders("onYield", {"continue": MORE})
    later.asked.append("before")
    wire = CountedWire(tmp_path, ())

    async def again():
        async with await api.open_durable_product_session(
            tmp_path / "product.sqlite", **options(tmp_path, later, wire)
        ) as p:
            assert (await p.resume()).inspection.outcome == "completed"
            seen = await state(p)
            answers = [e for e, kind, _ in seen["trace"] if kind == "pi.assistant"]
            settled(seen, admission, first if limited else answers[1])
            assert len(answers) == (1 if limited else 2)
            # Only the continued run's second answer asked again.
            assert len(later.asked) == (1 if limited else 2)

    asyncio.run(asyncio.wait_for(again(), 60))


def test_an_aborted_after_tools_wait_closes_the_round(tmp_path):
    deciders = Deciders("afterTools", None, threading.Event())
    wire = CountedWire(tmp_path, ("keyed",))

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite", **options(tmp_path, deciders, wire)
        ) as p:
            await p.submit("input")
            running = asyncio.create_task(p.resume())
            await until(deciders.entered.is_set)
            await p.abort()
            assert (await running).inspection.outcome == "aborted"
            # The next run reads the closed round.
            await p.submit("again")
            assert (await p.resume()).inspection.outcome == "completed"
            assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_a_reopened_product_ends_its_after_tools_round(tmp_path):
    deciders = Deciders("afterTools", None, threading.Event())
    path = tmp_path / "product.sqlite"

    async def first():
        wire = CountedWire(tmp_path, ("keyed",))
        p = await api.create_durable_product_session(
            path, **options(tmp_path, deciders, wire)
        )
        await p.submit("input")
        running = asyncio.create_task(p.resume())
        await until(deciders.entered.is_set)
        await p.close()
        await asyncio.gather(running, return_exceptions=True)

    asyncio.run(asyncio.wait_for(first(), 60))
    later = Deciders("afterTools", {"terminate": True})
    wire = CountedWire(tmp_path, ("keyed",))

    async def again():
        async with await api.open_durable_product_session(
            path, **options(tmp_path, later, wire)
        ) as p:
            assert (await p.resume()).inspection.outcome == "completed"
            assert later.asked == [] and wire.calls == []

    asyncio.run(asyncio.wait_for(again(), 60))


@pytest.mark.parametrize("ending", ["aborted", "faulted"])
def test_a_cut_retry_of_an_ended_run_records_its_answer(tmp_path, monkeypatch, ending):
    """The run ended before its retry, whose answer then waits for a task: an
    abort or a fault records that attempt with the answer; the input stays
    unanswered."""

    async def broken(*_args):
        raise RuntimeError("synthetic failure")

    if ending == "faulted":
        monkeypatch.setattr(hook_tasks, "_conclude", broken)

    async def scenario(p, deciders, wire):
        wire.failure = True
        admission = await p.submit("input")
        failed = await p.resume()
        wire.failure = False
        retry = await p.authorize_retry(failed.task_id, nonce=NONCE)
        running = asyncio.create_task(
            p.resume(DurableRunSelection(retry.new_task_id, NONCE))
        )
        await until(deciders.entered.is_set)
        if ending == "aborted":
            await p.abort()
        else:
            deciders.gate.set()
        assert (await running).inspection.outcome == ending
        seen = await state(p)
        answers = [e for e, kind, _ in seen["trace"] if kind == "pi.assistant"]
        run = seen["runs"][admission.generation_task_id]
        assert run["active"] is False
        assert run["attempts"] == [
            {"taskId": retry.new_task_id, "status": "done", "answer": answers[-1]}
        ]
        submission = seen["submissions"][admission.submission_id]
        assert submission["status"] == "unanswered"

    product(tmp_path, scenario, {"continue": MORE})
