"""DE22d2: ``afterRun`` run-end tasks (Pi 1.5.0 ``generation.ts``, bridge U43).

Real generations with an agent source over Memory and SQLite, compared with
Pi's ``harness-after-run.test.ts``: an answer whose agent selects
``afterRun`` moves to ``finish``; the hooks' tasks are created as the
generation's children in the commit that moves to ``drain``; the generation
stays non-terminal (its conversation busy) until every one of them is
terminal, then completes with its answer.
"""

from __future__ import annotations

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from generation_support import admit, agent_of
from report_routes import (
    SINKS,
    report_routes_reset,  # noqa: F401 - autouse
    route,
)
from test_agent_generation import Rig, entries
from test_tool_boundaries import isolated, run_idle

from pipy_harness.native.durable.generation_run_end import run_end_task
from pipy_harness.native.durable.inbox import _busy
from pipy_harness.native.durable.inspection import inspect_task
from pipy_harness.native.durable.inspection_values import InspectionSupport
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tasks import define_task

TESTS = "test.run-tests"


class Probe:
    """What the run-end task and the hook did, and how they behave."""

    def __init__(self) -> None:
        self.runs: list[str] = []
        self.asked: list[dict[str, Any]] = []
        self.aborted = 0
        self.initials = 0
        self.gate: threading.Event | None = None
        self.entered = threading.Event()


def after_run_task(probe: Probe, name: str = TESTS):
    """Records its run, waits for the gate, then appends ``test.tests``."""

    def initial(input):
        probe.initials += 1
        return {"phase": "run"}

    async def run(record, runtime, context):
        label = record["input"]["label"]
        probe.runs.append(label)
        probe.entered.set()
        while probe.gate is not None and not probe.gate.is_set():
            if context.signal.cancelled:
                return
            await asyncio.sleep(0.01)

        async def done(tx, current):
            await tx.append_entry({"kind": "test.tests", "data": label})
            return {
                "status": "terminal",
                "outcome": {"status": "completed", "result": label},
            }

        await runtime.commit(done, context)

    async def abort(record, runtime, context):
        probe.aborted += 1
        await runtime.commit(
            lambda tx, current: {
                "status": "terminal",
                "outcome": {"status": "aborted"},
            },
            context,
        )

    return define_task(name, 1, initial, {"run": run}, abort)


def install(rig: Rig, probe: Probe, after_run=None, name="after-run"):
    task = after_run_task(probe)

    async def default(run, api, context):
        probe.asked.append(run)
        return {"tasks": [run_end_task(task, {"label": f"run {len(probe.asked)}"})]}

    rig.registry.install(
        Extension(
            name,
            tasks=(task,),
            hooks=(Hook("pi.generation", {"afterRun": after_run or default}),),
        )
    )
    return task


def store(kind: str, tmp_path: Path):
    if kind == "memory":
        return MemoryStorage()
    return open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")


def reopened(kind: str, previous, tmp_path: Path):
    """A fresh Session over the same stored state (a cut and a reopen)."""
    if kind == "memory":
        fresh = MemoryStorage()
        with previous._lock:
            fresh._state = previous._state.detached()
        return fresh
    return open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")


def row(session, task_id) -> dict[str, Any]:
    return session.commit(lambda tx: tx.task(task_id)).to_tree()


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached")


def kinds(session, conversation) -> list[str]:
    return [e["kind"] for e in entries(session, conversation)]


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    return request.param


def test_the_run_stays_busy_until_its_tasks_end(backend, tmp_path):
    rig = Rig(tmp_path, (("read",), ()))
    probe = Probe()
    probe.gate = threading.Event()
    task = install(rig, probe)
    storage = store(backend, tmp_path)
    session = Session(storage, on_report=route)
    try:
        conversation, source, generation = admit(session, rig.generation, rig.seed)
        scheduler = TaskScheduler(
            session, [rig.generation, rig.tool], agent=agent_of([rig.generation])
        )
        scheduler.open()
        scheduler.resume()
        assert probe.entered.wait(10)
        parent = row(session, generation)
        assert parent["version"] == 2
        assert parent["state"]["status"] == "waiting"
        drained = parent["state"]["checkpoint"]
        assert drained["phase"] == "drain" and parent["state"]["on"] == drained["tasks"]
        (child_id,) = drained["tasks"]
        child = row(session, child_id)
        assert (child["kind"], child["owner"], child["background"]) == (
            TESTS,
            generation,
            False,
        )
        # The answer is stored; the run (its generation) is still busy.
        rows = entries(session, conversation)
        answer = [e for e in rows if e["kind"] == "pi.assistant"][-1]
        assert drained["answer"] == answer["id"]
        assert session.commit(lambda tx: _busy(tx, conversation)) is True
        assert probe.asked == [
            {
                "reason": "answer",
                "first": source,
                "answer": answer["id"],
                "last": answer["id"],
            }
        ]
        support = InspectionSupport((rig.generation, rig.tool, task))
        report = inspect_task(session, generation, support=support)
        assert (report.phase, report.compatibility, report.reason) == (
            "drain",
            "supported",
            None,
        ), report
        probe.gate.set()
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        outcome = row(session, generation)["state"]["outcome"]
        assert outcome == {"status": "completed", "result": {"entryId": answer["id"]}}
        assert session.commit(lambda tx: _busy(tx, conversation)) is False
        assert kinds(session, conversation)[-1] == "test.tests"
        assert probe.runs == ["run 1"] and probe.initials == 1
        assert rig.reports == []
    finally:
        session.close(timeout=10)


def test_without_a_task_the_answer_ends_the_run(backend, tmp_path):
    rig = Rig(tmp_path, ((),))
    probe = Probe()

    async def nothing(run, api, context):
        probe.asked.append(run)
        return None

    install(rig, probe, nothing)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, _, generation = admit(session, rig.generation, rig.seed)
        scheduler = run_idle(session, [rig.generation, rig.tool])
        record = next(r.to_tree() for r in scheduler.inspect() if r.id == generation)
        assert record["state"]["outcome"]["status"] == "completed", record
        assert len(probe.asked) == 1 and probe.runs == []
        assert len(scheduler.inspect()) == 1
        assert kinds(session, conversation)[-1] == "pi.assistant"
    finally:
        session.close(timeout=10)


def test_a_tool_calling_answer_does_not_ask(backend, tmp_path):
    """Only the run's final answer asks; its tool rounds do not."""
    rig = Rig(tmp_path, (("read",), ()))
    probe = Probe()
    install(rig, probe)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, source, generation = admit(session, rig.generation, rig.seed)
        scheduler = run_idle(session, [rig.generation, rig.tool])
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        assert len(probe.asked) == 1 and probe.runs == ["run 1"]
        rows = entries(session, conversation)
        answer = [e for e in rows if e["kind"] == "pi.assistant"][-1]
        assert probe.asked[0]["first"] == source
        assert probe.asked[0]["answer"] == answer["id"] == probe.asked[0]["last"]
        del scheduler
    finally:
        session.close(timeout=10)


def test_broken_requests_and_hooks_are_reported_and_the_rest_created(backend, tmp_path):
    rig = Rig(tmp_path, ((),))
    probe = Probe()
    good = after_run_task(probe)
    missing = after_run_task(Probe(), "test.missing")

    def wrong_phase_initial(input):
        return {"phase": "nowhere"}

    wrong = define_task(
        "test.wrong-phase",
        1,
        wrong_phase_initial,
        {"run": good.phases["run"]},
        good.abort,
    )

    def throws(run, api, context):
        raise ValueError("hook broke")

    def asks(run, api, context):
        return {
            "tasks": [
                run_end_task(rig.generation, {}),
                run_end_task(missing, {"label": "x"}),
                run_end_task(good, {"label": "kept"}),
            ]
        }

    def asks_one_broken(run, api, context):
        return {"tasks": [run_end_task(wrong, {"label": "w"})]}

    def asks_badly(run, api, context):
        return {"tasks": "not a list"}

    rig.registry.install(
        Extension(
            "a",
            tasks=(good, wrong),
            hooks=(Hook("pi.generation", {"afterRun": throws}),),
        )
    )
    rig.registry.install(
        Extension("b", hooks=(Hook("pi.generation", {"afterRun": asks}),))
    )
    rig.registry.install(
        Extension("c", hooks=(Hook("pi.generation", {"afterRun": asks_one_broken}),))
    )
    rig.registry.install(
        Extension("d", hooks=(Hook("pi.generation", {"afterRun": asks_badly}),))
    )
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        conversation, _, generation = admit(session, rig.generation, rig.seed)
        run_idle(session, [rig.generation, rig.tool])
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        assert row(session, generation)["state"]["outcome"]["status"] == "completed"
        assert probe.runs == ["kept"]
        assert [extension for _, extension in rig.reports] == ["a", "b", "c", "d"]
        assert rig.reports[0][0] == "hook broke"
        assert rig.reports[1][0].startswith("2 afterRun task requests were rejected")
        assert (
            rig.reports[2][0]
            == "Task test.wrong-phase starts at the unknown phase nowhere"
        )
        assert kinds(session, conversation)[-1] == "test.tests"
    finally:
        session.close(timeout=10)


def test_a_hook_reads_the_runs_history(backend, tmp_path):
    rig = Rig(tmp_path, (("read",), ()))
    probe = Probe()
    seen: list[list[str]] = []

    async def reads(run, api, context):
        page = await api.entries(
            {"minEntryId": run["first"], "maxEntryId": run["last"]}, 50
        )
        ordered = sorted(page.items, key=lambda entry: entry.id)
        seen.append([entry.to_tree()["kind"] for entry in ordered])
        return None

    install(rig, probe, reads)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        admit(session, rig.generation, rig.seed)
        run_idle(session, [rig.generation, rig.tool])
    finally:
        session.close(timeout=10)
    assert seen == [
        ["pi.user", "pi.system", "pi.assistant", "pi.tool-result", "pi.assistant"]
    ]


def test_a_task_aborted_on_its_own_ends_the_run_normally(backend, tmp_path):
    rig = Rig(tmp_path, ((),))
    probe = Probe()
    probe.gate = threading.Event()
    install(rig, probe)
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        _, _, generation = admit(session, rig.generation, rig.seed)
        scheduler = TaskScheduler(
            session, [rig.generation, rig.tool], agent=agent_of([rig.generation])
        )
        scheduler.open()
        scheduler.resume()
        assert probe.entered.wait(10)
        (child,) = row(session, generation)["state"]["checkpoint"]["tasks"]

        async def abort() -> object:
            return await scheduler.aabort_task(child)

        asyncio.run(abort())
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        assert row(session, child)["state"]["outcome"]["status"] == "aborted"
        assert row(session, generation)["state"]["outcome"]["status"] == "completed"
        assert probe.aborted == 1
    finally:
        session.close(timeout=10)


def test_a_cut_in_drain_keeps_the_tasks_and_never_asks_again(backend, tmp_path):
    rig = Rig(tmp_path, ((),))
    probe = Probe()
    probe.gate = threading.Event()
    install(rig, probe)
    storage = store(backend, tmp_path)
    session = Session(storage, on_report=route)
    try:
        conversation, _, generation = admit(session, rig.generation, rig.seed)
        scheduler = TaskScheduler(
            session, [rig.generation, rig.tool], agent=agent_of([rig.generation])
        )
        scheduler.open()
        scheduler.resume()
        assert probe.entered.wait(10)
    finally:
        session.close(timeout=10)
    assert len(rig.wire.calls) == 1

    probe.gate = None
    session = Session(reopened(backend, storage, tmp_path), on_report=route)
    try:
        run_idle(session, [rig.generation, rig.tool])
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        assert row(session, generation)["state"]["outcome"]["status"] == "completed"
        # The hook was asked once; its task ran again after the cut.
        assert len(probe.asked) == 1 and probe.runs == ["run 1", "run 1"]
        assert len(rig.wire.calls) == 1
        assert kinds(session, conversation).count("test.tests") == 1
    finally:
        session.close(timeout=10)


def test_a_cut_in_finish_asks_the_hooks_again(backend, tmp_path):
    rig = Rig(tmp_path, ((),))
    probe = Probe()
    entered = threading.Event()

    async def waits(run, api, context):
        await api.memo("decision", "first")
        entered.set()
        await context.signal.wait()
        raise RuntimeError("cut off")

    task = install(rig, probe, waits)
    storage = store(backend, tmp_path)
    session = Session(storage, on_report=route)
    try:
        conversation, _, generation = admit(session, rig.generation, rig.seed)
        scheduler = TaskScheduler(
            session, [rig.generation, rig.tool], agent=agent_of([rig.generation])
        )
        scheduler.open()
        scheduler.resume()
        assert entered.wait(10)
    finally:
        session.close(timeout=10)
    assert (
        row_after(backend, storage, tmp_path, generation)["state"]["checkpoint"][
            "phase"
        ]
        == "finish"
    )
    assert rig.reports == []

    seen = []

    async def replays(run, api, context):
        seen.append(await api.memo("decision", "second"))
        return {"tasks": [run_end_task(task, {"label": "replayed"})]}

    rig.registry.install(
        Extension(
            "after-run",
            tasks=(task,),
            hooks=(Hook("pi.generation", {"afterRun": replays}),),
        )
    )
    session = Session(reopened(backend, storage, tmp_path), on_report=route)
    try:
        run_idle(session, [rig.generation, rig.tool])
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        assert row(session, generation)["state"]["outcome"]["status"] == "completed"
        assert seen == ["first"] and probe.runs == ["replayed"]
        assert len(rig.wire.calls) == 1
        assert kinds(session, conversation).count("pi.assistant") == 1
    finally:
        session.close(timeout=10)


def row_after(backend, storage, tmp_path, task_id):
    session = Session(reopened(backend, storage, tmp_path), on_report=route)
    try:
        return row(session, task_id)
    finally:
        session.close(timeout=10)


def crash_image(storage):
    """A Memory store as a host that died now leaves it (no orderly close)."""
    with storage._lock:
        state = storage._state.detached()
    fresh = MemoryStorage()
    fresh._state = state
    return fresh


def test_finish_cut_off_at_the_limit_completes_without_asking(tmp_path, monkeypatch):
    """Memory; SQLite is the SIGKILL case below. An orderly close is no cut."""
    isolated(monkeypatch, tmp_path)
    rig = Rig(tmp_path, ((),))
    probe = Probe()
    entered = threading.Event()

    async def waits(run, api, context):
        probe.asked.append(run)
        entered.set()
        await context.signal.wait()
        raise RuntimeError("cut off")

    task = install(rig, probe, waits)
    storage = MemoryStorage()
    session = Session(storage, on_report=route)
    try:
        conversation, _, generation = admit(session, rig.generation, rig.seed)
        scheduler = TaskScheduler(
            session, [rig.generation, rig.tool], agent=agent_of([rig.generation])
        )
        scheduler.open()
        scheduler.resume()
        assert entered.wait(10)
        died = crash_image(storage)
    finally:
        session.close(timeout=10)
    assert_limit_ends_answered(
        rig, probe, task, Session(died, on_report=route), generation, conversation
    )


def assert_limit_ends_answered(rig, probe, task, session, generation, conversation):
    tagged: list[Any] = []
    SINKS.append(tagged.append)
    try:
        scheduler = TaskScheduler(
            session,
            [rig.generation, rig.tool],
            restart_limit=1,
            agent=agent_of([rig.generation]),
        )
        run_idle(session, [], scheduler)
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        record = row(session, generation)
        answers = [
            e for e in entries(session, conversation) if e["kind"] == "pi.assistant"
        ]
        assert record["state"]["outcome"] == {
            "status": "completed",
            "result": {"entryId": answers[-1]["id"]},
        }
        assert len(answers) == 1 and len(scheduler.inspect()) == 1
        assert probe.runs == [] and len(probe.asked) <= 1
        # DE39b: the cut-off is a tagged task report, not an agent report.
        assert rig.reports == []
        interrupted = [r for r in tagged if r.kind == "task_interrupted"]
        assert len(interrupted) == 1, tagged
        assert str(interrupted[0].error) == (
            "The generation was interrupted once in its finish phase"
        )
        assert (interrupted[0].task.id, interrupted[0].reason) == (
            generation,
            "restart_limit",
        )
        assert interrupted[0].restarts == 1
    finally:
        session.close(timeout=10)


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from generation_support import admit, agent_of
from test_agent_generation import Rig
from test_after_run import Probe, install
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery

async def crash(run, api, context):
    winner = await api.memo("decision", "first")
    with open(root / "hook-effects.txt", "a") as effects:
        effects.write(f"child {winner} {run['reason']}\n")
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay inside the hook until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

rig = Rig(root, ((),))
task = install(rig, Probe(), crash)
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
admit(session, rig.generation, rig.seed)
agent = agent_of([rig.generation])
scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=agent)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the hook did not run")
"""


def test_sigkill_in_after_run_asks_again_with_the_memo(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    effects = tmp_path / "hook-effects.txt"
    assert effects.read_text() == "child first answer\n"
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        (stored,) = db.execute("SELECT COUNT(*) FROM tasks").fetchone()
    assert stored == 1  # no run-end task was created

    probe = Probe()
    rig = Rig(tmp_path, ((),))
    task_holder: list[Any] = []

    async def replays(run, api, context):
        winner = await api.memo("decision", "second")
        with open(effects, "a") as out:
            out.write(f"parent {winner}\n")
        return {"tasks": [run_end_task(task_holder[0], {"label": winner})]}

    task_holder.append(install(rig, probe, replays))
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open"),
        on_report=route,
    )
    try:
        scheduler = run_idle(session, [rig.generation, rig.tool])
        generation = next(
            r.id for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        wait_for(lambda: row(session, generation)["state"]["status"] == "terminal")
        record = row(session, generation)
        conversation = record["conversationId"]
        assert record["state"]["outcome"]["status"] == "completed"
        # The answer was stored before the kill: no second provider request.
        assert rig.wire.calls == []
        assert kinds(session, conversation).count("pi.assistant") == 1
    finally:
        session.close(timeout=10)
    # The hook ran again with the first writer's decision; its outside effect
    # happened twice (replay, not exactly-once); its task ran once.
    assert effects.read_text() == "child first answer\nparent first\n"
    assert probe.runs == ["first"]


def test_sigkill_in_after_run_at_the_limit_ends_answered(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    probe = Probe()
    rig = Rig(tmp_path, ((),))

    def never(run, api, context):
        probe.asked.append(run)

    task = install(rig, probe, never)
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open"),
        on_report=route,
    )
    generation, conversation = next(
        (r.id, r.to_tree()["conversationId"])
        for r in session.commit(lambda tx: tx.scan_tasks(TaskQuery({}), 10)).items
    )
    assert_limit_ends_answered(rig, probe, task, session, generation, conversation)
    assert probe.asked == []


def test_a_version_1_record_in_a_run_end_phase_is_refused(backend, tmp_path):
    """Version 1 has no ``finish``: such a record is never migrated or run."""
    from pipy_harness.native.durable.generation_run_end import finish_checkpoint
    from pipy_harness.native.durable.generation_tasks import GENERATION_NAME

    rig = Rig(tmp_path, ((),))
    probe = Probe()
    task = install(rig, probe)
    forged = define_task(
        GENERATION_NAME,
        1,
        lambda _input: finish_checkpoint("answer", 1, 1, 1),
        dict(rig.generation.phases),
        rig.generation.abort,
    )
    session = Session(store(backend, tmp_path), on_report=route)
    try:
        _, _, generation = admit(session, forged, rig.seed)
        support = InspectionSupport((rig.generation, rig.tool, task))
        report = inspect_task(session, generation, support=support)
        assert report.compatibility == "unsupported", report
        run_idle(session, [rig.generation, rig.tool])
        record = row(session, generation)
        assert (record["version"], record["state"]["status"]) == (1, "pending")
        assert probe.asked == [] and probe.runs == []
    finally:
        session.close(timeout=10)
