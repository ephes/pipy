"""DE31c: awaited child work on an invocation's owned drain (Pi v1.5.0).

Pi: harness/harness.ts ``boundConversation`` (``wait``, ``waitForIdle``),
harness/submissions.ts ``wait``; harness-ownership.test.ts ("gives a tool
an invocation-bound handle whose submissions stay durable after the call
ends", "aborts a subagent run with its parent's conversation, rejecting
the waiting tool", "lets a background supervisor resubmit after a restart
without submitting twice") and harness-continue.test.ts ("is submitted by
a tool through the handle of a conversation it owns, and rejected there
while busy": the running half). The awaiting tasks are ordinary tasks; a
tool's handle is DE31d. The children are created by a host commit; the
task's own ``create_conversation`` is DE31c2.
"""

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing

import pytest
from generation_support import Wire, agent_of, definition
from task_migration_support import Rig
from test_after_run import Probe, install
from test_agent_generation import Rig as AgentRig
from test_conversation_handles import ABORTED, DONE, history, reopen
from test_conversation_inputs import generations, text_of
from test_product_session import isolated  # noqa: F401 - autouse fixture

from pipy_harness.native.durable.agent import (
    AgentChange,
    ModelRef,
    aconfigure,
    configure,
)
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.recovery_catalog import HEADER
from pipy_harness.native.durable.registry import Extension
from pipy_harness.native.durable.scheduler import InvocationEnded, TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.submissions import LIVE, RUN
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.http import JsonResponse

MODEL = AgentChange(model=ModelRef("openai", "gpt-test"))
NO_RETRY = GenerationRetry(False, 0, 0)


async def cleanup(_row, runtime, _context):
    await runtime.commit(lambda _tx, _row: ABORTED)


def work(phase):
    return define_task(
        "drain.work", 1, lambda _: {"phase": "start"}, {"start": phase}, cleanup
    )


class Flaky(Wire):
    """Fails its first ``failures`` requests, then answers."""

    def __init__(self, failures=1, status=None):
        super().__init__()
        self.failures = failures
        self.status = status

    def post_json(self, url, **kwargs):
        failing = len(self.calls) < self.failures
        if failing and self.status is not None:
            self.calls.append((url, kwargs))
            return JsonResponse(self.status, {"error": {"message": "busy"}})
        self.failure = failing
        return super().post_json(url, **kwargs)


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    value.tmp = tmp_path
    try:
        yield value
    finally:
        value.close()


def owned_child(session, task):
    """A conversation the task owns, configured with the fixture model."""

    def change(tx):
        cid = tx.create_conversation({"kind": "task", "taskId": task}).id
        configure(tx, cid, MODEL)
        return cid

    return session.commit(change)


def start(rig, phase, wire, **kwargs):
    task_def = work(phase)
    task = rig.create(task_def)
    rig.child = owned_child(rig.session, task)
    generation = definition(rig.tmp, wire, retry=kwargs.pop("retry", NO_RETRY))
    rig.scheduler = TaskScheduler(rig.session, [task_def, generation], **kwargs)
    rig.scheduler.open()
    return task


def run(rig, phase, wire, **kwargs):
    task = start(rig, phase, wire, **kwargs)
    record = asyncio.run(asyncio.wait_for(rig.scheduler.await_task(task), 20))
    return task, record.to_tree()["state"]


def kinds(entries):
    return [entry["kind"] for entry in entries]


def live_tasks(session, storage, cid):
    def read():
        rows = storage.scan_tasks(TaskQuery({"conversationId": cid}), 100).items
        return [r.id for r in rows if r.to_tree()["state"]["status"] != "terminal"]

    return session.read_on_line(read)


def header(session, storage):
    return session.read_on_line(lambda: peek_document(storage, HEADER, None))


# -- a waiting task runs its child ----------------------------------------------


def test_wait_runs_the_child_and_stays_durable(rig):
    """Pi "gives a tool an invocation-bound handle whose submissions stay
    durable after the call ends": the task waits for its owned child's
    answer; after the task ended the handle and its submission reject while
    the settled record remains, also after reopen."""
    seen = {}

    async def phase(_row, runtime, _context):
        seen["missing"] = await runtime.conversation(99_999)
        handle = await runtime.conversation(rig.child)
        submission = await handle.submit(
            {"type": "input", "content": "child task", "requestId": "child"}
        )
        seen["settled"] = await submission.wait()
        seen["handle"], seen["submission"] = handle, submission
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    _task, state = run(rig, phase, wire)
    assert state == DONE and seen["missing"] is None
    entries, rows = history(rig.session, rig.storage, rig.child)
    assert kinds(entries) == ["pi.user", "pi.assistant"]
    assert text_of(entries[1]) == "done" and len(wire.calls) == 1
    settled = seen["settled"]
    assert settled["status"] == "done" and settled["answer"] == entries[1]["id"]
    assert rows == {settled["id"]: settled}
    handle, submission = seen["handle"], seen["submission"]

    async def after():
        for call in (
            submission.wait(),
            handle.wait_for_idle(),
            handle.submit({"type": "input", "content": "again"}),
        ):
            with pytest.raises(InvocationEnded):
                await call

    asyncio.run(after())
    assert live_tasks(rig.session, rig.storage, rig.child) == []
    assert history(rig.session, rig.storage, rig.child) == (entries, rows)
    # A child run never writes the product's binding header.
    assert header(rig.session, rig.storage) is None
    session, storage = reopen(rig)
    try:
        assert history(session, storage, rig.child) == (entries, rows)
    finally:
        session.close(timeout=5)


def test_wait_for_idle_runs_a_queued_follow_up_as_a_successor_run(rig):
    """``wait_for_idle`` runs the child's run, then the follow-up its final
    boundary places: a successor run seeded from the child's agent."""
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        first = await handle.submit({"type": "input", "content": "one"})
        second = await handle.submit(
            {"type": "input", "content": "two", "whenBusy": "followUp"}
        )
        seen["queued"] = (await second.status())["status"]
        await handle.wait_for_idle()
        seen["records"] = (await first.status(), await second.status())
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    _task, state = run(rig, phase, wire)
    assert state == DONE and seen["queued"] == "queued"
    entries, _rows = history(rig.session, rig.storage, rig.child)
    assert kinds(entries) == ["pi.user", "pi.assistant"] * 2
    assert [text_of(e) for e in entries] == ["one", "done", "two", "done"]
    first, second = seen["records"]
    assert (first["status"], first["answer"]) == ("done", entries[1]["id"])
    assert (second["status"], second["answer"]) == ("done", entries[3]["id"])
    assert second["runId"] > first["runId"] and len(wire.calls) == 2
    assert header(rig.session, rig.storage) is None


def test_a_sleeping_child_run_wakes_the_waiting_drain(rig):
    """A child request that fails once sleeps for its retry backoff; the
    owned drain wakes when it is due and the retry answers."""
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        submission = await handle.submit({"type": "input", "content": "retry"})
        seen["settled"] = await submission.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Flaky(status=503)
    _task, state = run(rig, phase, wire, retry=GenerationRetry(True, 1, 50))
    assert state == DONE
    assert seen["settled"]["status"] == "done" and len(wire.calls) == 2


def run_agent(rig, agent, phase):
    """Run ``phase`` under an agent-bound generation and ``pi.tool`` task."""
    task_def = work(phase)
    # With an agent source, extension tasks come from its registry.
    agent.registry.install(Extension("drain", tasks=(task_def,)))
    task = rig.create(task_def)
    rig.child = owned_child(rig.session, task)
    rig.scheduler = TaskScheduler(
        rig.session,
        [agent.generation, agent.tool],
        agent=agent_of([agent.generation]),
    )
    rig.scheduler.open()
    record = asyncio.run(asyncio.wait_for(rig.scheduler.await_task(task), 20))
    return record.to_tree()["state"]


def test_a_child_tool_round_runs_on_the_drain(rig):
    """The child's model calls a tool: its ``pi.tool`` task and the next
    round run on the waiting task's drain (the child's seed offers no tool,
    so the call ends unavailable), and the run settles done."""
    seen = {}
    agent = AgentRig(rig.tmp, (("read",), ()))

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        submission = await handle.submit({"type": "input", "content": "look"})
        seen["settled"] = await submission.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    assert run_agent(rig, agent, phase) == DONE
    entries, _rows = history(rig.session, rig.storage, rig.child)
    assert kinds(entries)[-3:] == ["pi.assistant", "pi.tool-result", "pi.assistant"]
    assert seen["settled"]["status"] == "done"
    assert seen["settled"]["answer"] == entries[-1]["id"]
    assert agent.calls == [] and live_tasks(rig.session, rig.storage, rig.child) == []


def test_a_child_run_held_for_its_after_run_task_ends(rig):
    """An ``afterRun`` hook holds the child's run for its run-end task: the
    input settles done with the answer, ``wait_for_idle`` runs the task on
    the drain, and the run ends (no longer active)."""
    seen = {}
    agent = AgentRig(rig.tmp, ((),))
    probe = Probe()
    install(agent, probe)

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        submission = await handle.submit({"type": "input", "content": "fix"})
        seen["settled"] = await submission.wait()
        await handle.wait_for_idle()
        await runtime.commit(lambda _tx, _row: DONE)

    assert run_agent(rig, agent, phase) == DONE
    settled = seen["settled"]
    entries, _rows = history(rig.session, rig.storage, rig.child)
    assert settled["status"] == "done" and probe.runs == ["run 1"]
    assert kinds(entries)[-2:] == ["pi.assistant", "test.tests"]
    assert settled["answer"] == entries[-2]["id"]

    def run_doc():
        saved = peek_document(rig.storage, RUN, rig.child, key=str(settled["runId"]))
        return saved["value"]

    run = rig.session.read_on_line(run_doc)
    assert run["active"] is False and "afterRun" in run
    assert live_tasks(rig.session, rig.storage, rig.child) == []


@pytest.mark.parametrize("queued", [True, False])
def test_a_follow_up_queued_while_a_child_answer_waits_wins(rig, queued):
    """A child run waits for its ``onYield`` task (B33). A follow-up queued
    to the child meanwhile wins over the task's continuation: the answer
    stands and the final boundary starts its run."""
    from test_hook_tasks import MORE, Deciders

    seen = {}
    agent = AgentRig(rig.tmp, ((), (), ()))
    deciders = Deciders("onYield", {"continue": MORE}, threading.Event())
    agent.registry.install(deciders.extension)

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        first = await handle.submit({"type": "input", "content": "one"})
        waits = asyncio.create_task(first.wait())
        while not deciders.entered.is_set():
            await asyncio.sleep(0.01)
        if queued:
            await handle.submit(
                {"type": "input", "content": "two", "whenBusy": "followUp"}
            )
        deciders.gate.set()
        seen["first"] = await waits
        await handle.wait_for_idle()
        await runtime.commit(lambda _tx, _row: DONE)

    assert run_agent(rig, agent, phase) == DONE
    entries, _rows = history(rig.session, rig.storage, rig.child)
    assert kinds(entries) == ["pi.user", "pi.assistant"] * 2
    assert [text_of(e) for e in entries][::2] == ["one", "two" if queued else MORE]
    answer = entries[1 if queued else 3]["id"]
    assert (seen["first"]["status"], seen["first"]["answer"]) == ("done", answer)
    assert live_tasks(rig.session, rig.storage, rig.child) == []


def test_a_faulting_child_run_settles_the_wait_unanswered(rig):
    """A child generation that faults (its agent names a model other than
    the generation's) ends its run: the wait returns ``unanswered``
    (``faulted``) instead of holding the slot."""
    seen = {}
    agent = AgentRig(rig.tmp, ((),))

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        submission = await handle.submit({"type": "input", "content": "x"})

        async def other(tx, _row):
            await aconfigure(tx._tx, rig.child, AgentChange(model=ModelRef("o", "m")))

        await runtime.commit(other)
        seen["settled"] = await submission.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    assert run_agent(rig, agent, phase) == DONE
    settled = seen["settled"]
    assert (settled["status"], settled["reason"]) == ("unanswered", "faulted")
    assert live_tasks(rig.session, rig.storage, rig.child) == []


# -- harness-continue: the running half ------------------------------------------


def test_continue_through_an_owned_child_settles_done(rig):
    """Pi harness-continue "is submitted by a tool through the handle of a
    conversation it owns, and rejected there while busy": the child's first
    run fails; a continue through the handle reruns it and settles done; a
    second continue while that run is live refuses ``busy``."""
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        first = await (await handle.submit({"type": "input", "content": "w"})).wait()
        seen["first"] = first
        resumed = await handle.submit({"type": "continue"})
        try:
            await handle.submit({"type": "continue"})
        except DurableProductError as error:
            seen["busy"] = error.code
        seen["resumed"] = await resumed.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Flaky()
    _task, state = run(rig, phase, wire)
    assert state == DONE
    first, resumed = seen["first"], seen["resumed"]
    assert first["status"] == "unanswered" and seen["busy"] == "busy"
    assert resumed["type"] == "continue" and resumed["status"] == "done"
    entries, _rows = history(rig.session, rig.storage, rig.child)
    assert resumed["answer"] == entries[-1]["id"]
    assert text_of(entries[-1]) == "done" and len(wire.calls) == 2

    def live():
        saved = peek_document(rig.storage, LIVE, rig.child)
        return None if saved is None else saved["value"].get("runFailure")

    assert rig.session.read_on_line(live) is None


# -- waits the drain cannot serve -------------------------------------------------


def test_waits_outside_the_owned_subtree_refuse_unless_satisfied(rig):
    """A pending wait on the task's own conversation refuses
    ``not_supported`` (its scope holds the task itself); a settled
    submission and an idle conversation return at once. Since DE31k the
    waits on an ownerless conversation park the task and the main drain
    answers them beside it."""
    seen = {}
    other = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    idle = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    rig.session.commit(lambda tx: configure(tx, other, MODEL))

    async def refused(call):
        try:
            await call
        except DurableProductError as error:
            return error.code
        return "returned"

    async def phase(_row, runtime, context):
        busy = await runtime.conversation(other)
        pending = await busy.submit({"type": "input", "content": "elsewhere"})
        written = await busy.submit(
            {"type": "write", "entry": {"kind": "app.note", "data": {"n": 1}}}
        )
        own = await runtime.conversation(rig.conversation)
        seen["refused"] = (
            (await pending.wait())["status"],
            await refused(busy.wait_for_idle()),
            await refused(own.wait_for_idle()),
        )
        seen["written"] = (await written.wait())["status"]
        await (await runtime.conversation(idle)).wait_for_idle()
        await runtime.commit(lambda _tx, _row: DONE)

    wire = Wire()
    _task, state = run(rig, phase, wire)
    assert state == DONE
    assert seen["refused"] == ("done", "returned", "not_supported")
    assert seen["written"] == "done" and len(wire.calls) == 1
    # The main drain answered it; no generation is left live.
    assert generations(rig.session, rig.storage, other) == []


# -- the parent's abort reaches the awaited child --------------------------------


def test_parent_abort_reaches_the_awaited_child_run(rig):
    """Pi "aborts a subagent run with its parent's conversation, rejecting
    the waiting tool": the conversation abort marks the waiting task and
    the child run on its owned drain; the wait rejects, the child's run is
    signalled and ends ``aborted``, its input settles unanswered and its
    run failure names the abort."""
    seen = {}

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.child)
        submission = await handle.submit({"type": "input", "content": "child"})
        try:
            await submission.wait()
        except InvocationEnded as error:
            seen["error"] = error
            raise

    wire = Wire()
    wire.release.clear()
    task = start(rig, phase, wire)
    scheduler = rig.scheduler

    def child_marked():
        rows = [r.to_tree() for r in scheduler.inspect()]
        return any(
            row["kind"] == GENERATION_NAME and row["abortRequested"] for row in rows
        )

    async def main():
        waiter = asyncio.ensure_future(scheduler.await_task(task))
        assert await asyncio.to_thread(wire.entered.wait, 10)
        abort = asyncio.ensure_future(scheduler.aabort_conversation(rig.conversation))
        while not child_marked():
            await asyncio.sleep(0.01)
        # The signalled request ends; the native transport joins its thread.
        wire.release.set()
        await asyncio.wait_for(abort, 10)
        return await asyncio.wait_for(waiter, 10)

    try:
        record = asyncio.run(main())
    finally:
        wire.release.set()
    assert record.to_tree()["state"] == ABORTED
    assert isinstance(seen["error"], InvocationEnded)
    assert rig.session.failure is None
    (generation,) = [
        r.to_tree()
        for r in scheduler.inspect()
        if r.to_tree()["kind"] == GENERATION_NAME
    ]
    assert generation["state"]["outcome"]["status"] == "aborted"
    entries, rows = history(rig.session, rig.storage, rig.child)
    assert "pi.assistant" not in kinds(entries)
    (row,) = rows.values()
    assert (row["status"], row["reason"]) == ("unanswered", "aborted")

    def child_state():
        live = peek_document(rig.storage, LIVE, rig.child)
        inbox = peek_document(rig.storage, INBOX, rig.child)
        return (
            live["value"]["runFailure"]["reason"],
            [] if inbox is None else inbox["value"]["items"],
        )

    assert rig.session.read_on_line(child_state) == ("aborted", [])
    asyncio.run(asyncio.wait_for(scheduler.await_idle(rig.conversation), 10))


# -- process death while the child's provider runs ------------------------------

KILL_CHILD = r"""
import asyncio, os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from generation_support import Wire, agent_of, definition
from pathlib import Path
from pipy_harness.native.durable.agent import (
    AgentChange,
    ModelRef,
    aconfigure,
    configure,
)
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.tasks import define_task
path = sys.argv[1]
session = Session(open_sqlite_storage(path, mode="create"))
own = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id

class Killing(Wire):
    def post_json(self, url, **kwargs):
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain in the request until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

async def abort(*args):
    raise AssertionError("abort must not dispatch")

async def phase(task, runtime, context):
    child = task["input"]["child"]
    handle = await runtime.conversation(child)
    submission = await handle.submit({"type": "input", "content": "work", "requestId": "stable"})
    await submission.wait()
    raise AssertionError("the child answered before the kill")

definition_ = define_task("drain.work", 1, lambda _: {"phase": "start"}, {"start": phase}, abort)

def create(tx):
    task = tx.create_task(definition_, {"child": 4}, ownership={"kind": "conversation"}, conversation_id=own)
    child = tx.create_conversation({"kind": "task", "taskId": task}).id
    assert child == 4, child
    configure(tx, child, AgentChange(model=ModelRef("openai", "gpt-test")))

session.commit(create)
generation = definition(Path(path).parent, Killing(), retry=GenerationRetry(False, 0, 0))
scheduler = TaskScheduler(session, [definition_, generation])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


def test_process_death_while_the_child_runs_resubmits_once(tmp_path):
    """Pi "lets a background supervisor resubmit after a restart without
    submitting twice": a SIGKILL inside the child's provider request; two
    reopens read the admitted input and its pending generation; the rerun
    phase submits again with the same request ID, waits, and the child
    holds one input, one submission and one answer."""
    path = tmp_path / "drain.sqlite"
    support = os.path.dirname(__file__)
    result = subprocess.run(
        [sys.executable, "-c", KILL_CHILD, str(path), support],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    child = 4
    for _ in range(2):
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            entries, rows = history(session, session._owner.storage, child)
            assert kinds(entries) == ["pi.user"] and len(rows) == 1
            (generation,) = generations(session, session._owner.storage, child)
            assert generation["state"]["status"] == "running"
        finally:
            session.close(timeout=5)

    seen = {}

    async def phase(row, runtime, _context):
        handle = await runtime.conversation(row["input"]["child"])
        draft = {"type": "input", "content": "work", "requestId": "stable"}
        settled = await (await handle.submit(draft)).wait()
        seen["settled"] = settled
        await runtime.commit(lambda _tx, _row: DONE)

    task_def = define_task(
        "drain.work",
        1,
        lambda _: pytest.fail("reinitialized"),
        {"start": phase},
        cleanup,
    )
    wire = Wire()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        # The interrupted attempt is retried (Pi's default retry settings).
        retry = GenerationRetry(True, 1, 1)
        scheduler = TaskScheduler(
            session, [task_def, definition(tmp_path, wire, retry=retry)]
        )
        scheduler.open()
        (task,) = session.read_on_line(
            lambda: [
                row.id
                for row in session._owner.storage.scan_tasks(
                    TaskQuery({"kind": "drain.work"}), 10
                ).items
            ]
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 20))
        assert record.to_tree()["state"] == DONE
        entries, rows = history(session, session._owner.storage, child)
        assert kinds(entries) == ["pi.user", "pi.assistant"]
        assert list(rows) == [seen["settled"]["id"]]
        assert seen["settled"]["status"] == "done" and len(wire.calls) == 1
    finally:
        session.close(timeout=5)
