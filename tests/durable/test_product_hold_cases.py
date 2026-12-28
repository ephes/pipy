"""DE25c2: the remaining product run hold cases.

Pi 1.5.0 (f9a26365) ``generation.ts`` ``holdRun`` (``run.taskId ===
runtime.taskId``: a run ``handOver`` gave to a successor holds there),
``live.ts`` ``endRun`` (a run in ``afterRun`` ends without ``runFailure``)
and ``types.ts`` (a run that answered and waits for its ``afterRun`` tasks
is still busy: input queues and starts the next run), over the product's
SQLite store:

- a linked retry handed an active run (DE19c, Pi ``handOver``) holds it
  for its run-end tasks, also across a reopen;
- a fault ending of a held run (the owner's or a retry's) ends it without
  a run failure, its inputs stay ``done`` and the queue stays;
- busy admission during a hold: queued steers, follow-ups and writes wait
  for the final boundary; the public admissions refuse as busy;
- a product resume that checks between a task's abort mark and its abort
  does not report ``held`` (coordinator decision 2026-12-03).
"""

from __future__ import annotations

import asyncio
import threading

import pytest
from generation_support import Wire
from test_after_run import Probe, after_run_task
from test_inbox_boundaries import queue, state, user
from test_initial_submission_identity import create
from test_product_after_run import live_failure, until
from test_product_session import profile
from test_submission_admission import legacy_admission

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable import inbox, product_hold
from pipy_harness.native.durable.generation_run_end import run_end_task
from pipy_harness.native.durable.inspection import inspect_task
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.sdk import DurableRunSelection

NONCE = "a" * 32


def after_run_agent(probe, task=None):
    """An agent whose ``afterRun`` hook asks for one run-end task."""
    from pipy_harness.native.durable.generation_agent import AgentSource

    task = task or after_run_task(probe)

    async def asks(run, api_, context):
        probe.asked.append(run)
        return {"tasks": [run_end_task(task, {"label": f"run {len(probe.asked)}"})]}

    registry: Registry = Registry()
    registry.install(
        Extension(
            "after-run",
            tasks=(task,),
            hooks=(Hook("pi.generation", {"afterRun": asks}),),
        )
    )
    return AgentSource(registry)


async def handed_over(tmp_path, wire, registry=None):
    """A pre-DE18b store whose initial generation failed and was retried
    before the run links existed: opening it links the retry and hands it
    the still active run (DE19c, Pi ``handOver``)."""
    path = tmp_path / "session.sqlite"
    opened = (
        create(path, wire)
        if registry is None
        else api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools=registry
        )
    )
    async with await opened as p:
        await asyncio.to_thread(
            p._session.commit, lambda tx: legacy_admission(tx, p, "key")
        )
        wire.failure = True
        failed = await p.resume()
        retry = await p.authorize_retry(failed.task_id, nonce=NONCE)
    wire.failure = False
    return path, failed.task_id, retry.new_task_id


def reopen(path, wire, agent, registry=None, **options):
    return api.open_durable_product_session(
        path,
        workspace=path.parent,
        tools={} if registry is None else registry,
        profile=profile(path.parent, wire),
        agent=agent,
        **options,
    )


def test_a_retry_handed_an_active_run_holds_it_for_its_after_run_tasks(tmp_path):
    """Pi ``holdRun`` holds the run whose ``taskId`` is the answering
    generation, also after ``handOver`` gave it to a successor."""
    wire = Wire()
    probe = Probe()
    probe.gate = threading.Event()

    async def scenario():
        path, run_id, retry = await handed_over(tmp_path, wire)
        async with await reopen(path, wire, after_run_agent(probe)) as p:
            admission = await p.submit("ignored", request_id="key")
            assert (await state(p))["runs"][run_id]["taskId"] == retry
            running = asyncio.create_task(p.resume(DurableRunSelection(retry, NONCE)))
            try:
                await until(probe.entered.is_set)
                seen = await state(p)
                answer = max(
                    e for e, kind, _ in seen["trace"] if kind == "pi.assistant"
                )
                submission = seen["submissions"][admission.submission_id]
                assert (submission["status"], submission["answer"]) == ("done", answer)
                run = seen["runs"][run_id]
                assert run["active"] is True and run["taskId"] == retry
                assert list(run["afterRun"]) == ["tasks"] and run["end"] == answer
                assert run["attempts"] == [
                    {"taskId": retry, "status": "done", "answer": answer}
                ]
                assert probe.asked == [
                    {
                        "reason": "answer",
                        "first": run["first"],
                        "answer": answer,
                        "last": answer,
                    }
                ]
            finally:
                probe.gate.set()
            result = await running
            assert result.task_id == retry
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert seen["runs"][run_id]["active"] is False
            assert seen["submissions"][admission.submission_id]["status"] == "done"
            assert live_failure(seen) is None
            assert probe.runs == ["run 1"]
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_retry_handed_an_active_run_holds_it_after_a_terminating_round(tmp_path):
    """Pi ``finishToolRound`` holds with reason ``terminate`` for the
    successor too; the retry's attempt records the round's answer."""
    from test_product_session import tools
    from tool_support import CountedWire

    registry = tools(tmp_path, terminate=True)
    wire = CountedWire(tmp_path, ("keyed",))
    probe = Probe()

    async def scenario():
        from test_product_after_run import agent_source

        path, run_id, retry = await handed_over(tmp_path, wire, registry)
        agent = agent_source(registry, probe)
        async with await reopen(path, wire, agent, registry) as p:
            admission = await p.submit("ignored", request_id="key")
            result = await p.resume(DurableRunSelection(retry, NONCE))
            assert result.task_id == retry
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            answer = max(e for e, kind, _ in seen["trace"] if kind == "pi.assistant")
            results = [e for e, kind, _ in seen["trace"] if kind == "pi.tool-result"]
            submission = seen["submissions"][admission.submission_id]
            assert (submission["status"], submission["answer"]) == ("done", answer)
            run = seen["runs"][run_id]
            assert run["active"] is False and run["end"] == results[-1]
            assert run["attempts"] == [
                {"taskId": retry, "status": "done", "answer": answer}
            ]
            assert [r["reason"] for r in probe.asked] == ["terminate"]
            assert probe.runs == ["run 1"]
            assert live_failure(seen) is None

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_held_retry_run_ends_after_a_reopen(tmp_path):
    """Closed while the retry's run-end task runs: the reopened product runs
    the task again without asking the hooks again, then ends the run."""
    wire = Wire()
    probe = Probe()
    probe.gate = threading.Event()

    async def first():
        path, run_id, retry = await handed_over(tmp_path, wire)
        p = await reopen(path, wire, after_run_agent(probe))
        try:
            admission = await p.submit("ignored", request_id="key")
            running = asyncio.create_task(p.resume(DurableRunSelection(retry, NONCE)))
            await until(probe.entered.is_set)
        finally:
            await p.close()
        with pytest.raises(api.DurableProductError):
            await running
        return path, run_id, retry, admission

    path, run_id, retry, admission = asyncio.run(asyncio.wait_for(first(), 30))
    again = Probe()

    async def second():
        async with await reopen(
            path,
            wire,
            after_run_agent(again),
            selection=DurableRunSelection(retry, NONCE),
        ) as p:
            seen = await state(p)
            assert seen["runs"][run_id]["active"] is True
            assert "afterRun" in seen["runs"][run_id]
            result = await p.resume()
            assert result.task_id == retry
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert seen["runs"][run_id]["active"] is False
            assert seen["submissions"][admission.submission_id]["status"] == "done"
            assert live_failure(seen) is None
        assert again.asked == [] and again.runs == ["run 1"]
        assert len(probe.asked) == 1
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(second(), 30))


def failing_ending(monkeypatch):
    """The ending commit of the held run raises once: the generation faults
    and its fault ending reads the held run (Pi ``endRun`` with
    ``afterRun``)."""
    original = product_hold.end_held
    calls = []

    async def end_held(driver, tx, current, *, boundary, cut=None):
        calls.append(boundary)
        if len(calls) == 1:
            raise RuntimeError("synthetic ending failure")
        return await original(driver, tx, current, boundary=boundary)

    monkeypatch.setattr(product_hold, "end_held", end_held)
    return calls


def test_a_fault_ending_of_a_held_run_ends_it_without_a_failure(tmp_path, monkeypatch):
    from test_product_after_run import agent_source
    from test_product_session import tools
    from tool_support import CountedWire

    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ())
    probe = Probe()
    probe.gate = threading.Event()
    calls = failing_ending(monkeypatch)

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent_source(registry, probe),
        ) as p:
            admission = await p.submit("input")
            running = asyncio.create_task(p.resume())
            try:
                await until(probe.entered.is_set)
                follow = await queue(p, "followUp", "f1")
            finally:
                probe.gate.set()
            result = await running
            assert result.inspection.outcome == "faulted"
            seen = await state(p)
            run = seen["runs"][admission.generation_task_id]
            assert run["active"] is False
            assert seen["submissions"][admission.submission_id]["status"] == "done"
            assert seen["submissions"][follow]["status"] == "queued"
            assert live_failure(seen) is None
        assert calls == [True]

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_fault_ending_of_a_held_retry_run_ends_it_without_a_failure(
    tmp_path, monkeypatch
):
    wire = Wire()
    probe = Probe()
    calls = failing_ending(monkeypatch)

    async def scenario():
        path, run_id, retry = await handed_over(tmp_path, wire)
        async with await reopen(path, wire, after_run_agent(probe)) as p:
            admission = await p.submit("ignored", request_id="key")
            result = await p.resume(DurableRunSelection(retry, NONCE))
            assert result.task_id == retry
            assert result.inspection.outcome == "faulted"
            seen = await state(p)
            run = seen["runs"][run_id]
            assert run["active"] is False
            assert [a["status"] for a in run["attempts"]] == ["done"]
            assert seen["submissions"][admission.submission_id]["status"] == "done"
            assert live_failure(seen) is None
        assert calls == [True]

    asyncio.run(asyncio.wait_for(scenario(), 30))


@pytest.mark.parametrize("mode", ["steer", "followUp"])
def test_busy_admission_during_a_hold_queues_for_the_next_run(tmp_path, mode):
    """Pi: a run that answered and waits for its ``afterRun`` tasks is still
    busy; a steer or follow-up queues and starts the next run, a queued
    write is placed by the final boundary, a display-only write lands at
    once. An explicit busy rejection and a continue both refuse."""
    from test_product_after_run import agent_source
    from test_product_session import tools
    from tool_support import CountedWire

    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ())
    probe = Probe()
    probe.gate = threading.Event()

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent_source(registry, probe),
        ) as p:
            admission = await p.submit("input")
            first = admission.generation_task_id
            running = asyncio.create_task(p.resume())
            try:
                await until(probe.entered.is_set)
                cid = p._conversation_id

                def busy(tx):
                    return inbox._busy(tx, cid)

                assert await asyncio.to_thread(p._session.commit, busy) is True
                written = await queue(
                    p, "write", {"kind": "note", "model": [user("w")]}
                )
                queued = (await p.submit("next", when_busy=mode)).submission_id
                shown = await queue(p, "write", {"kind": "app.note", "data": 1})
                with pytest.raises(api.DurableProductError, match="busy"):
                    await p.submit("other", when_busy="reject")
                with pytest.raises(api.DurableProductError, match="busy"):
                    await p.submit("other", when_idle="reject", when_busy="reject")
                with pytest.raises(api.DurableProductError, match="busy"):
                    await p.submit_continue()
                seen = await state(p)
                assert [i["id"] for i in seen["items"]] == [written, queued]
                assert seen["submissions"][queued]["status"] == "queued"
                assert seen["submissions"][shown]["status"] == "done"
                assert seen["runs"][first]["active"] is True
            finally:
                probe.gate.set()
            result = await running
            assert result.status == "terminal"
            seen = await state(p)
            assert seen["items"] == []
            successor = seen["submissions"][queued]["runId"]
            assert successor != first and seen["latest"] == successor
            assert seen["submissions"][queued]["status"] == "done"
            entry_of = {eid: (kind, texts) for eid, kind, texts in seen["trace"]}
            placed = seen["submissions"][queued]["entry"]
            assert entry_of[placed] == ("pi.user", ("next",))
            note = seen["submissions"][written]["entry"]
            assert entry_of[note] == ("note", ("w",))
            task_entries = [e for e, kind, _ in seen["trace"] if kind == "test.tests"]
            assert task_entries[0] < note < placed
            assert probe.runs == ["run 1", "run 2"]

    asyncio.run(asyncio.wait_for(scenario(), 30))


def gated_abort_task(probe, abort_gate):
    """A run-end task that runs until it is cancelled; its abort handler
    waits for ``abort_gate``, so the task stays marked meanwhile."""

    async def run(record, runtime, context):
        probe.runs.append(record["input"]["label"])
        probe.entered.set()
        while not context.signal.cancelled:
            await asyncio.sleep(0.01)

    async def abort(record, runtime, context):
        while not abort_gate.is_set():
            await asyncio.sleep(0.01)
        probe.aborted += 1
        await runtime.commit(
            lambda tx, current: {"status": "terminal", "outcome": {"status": "aborted"}}
        )

    return define_task(
        "test.gated-run-end", 1, lambda input: {"phase": "run"}, {"run": run}, abort
    )


def test_a_marked_task_is_settling_not_held(tmp_path):
    """Coordinator decision (2026-12-03): a product resume that checks
    between a task's abort mark and its abort keeps waiting."""
    wire = Wire()
    probe = Probe()
    abort_gate = threading.Event()
    task = gated_abort_task(probe, abort_gate)

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools={},
            agent=after_run_agent(probe, task),
        ) as p:
            admission = await p.submit("input")
            original = p._root_state
            seen_marked = asyncio.Event()

            async def root_state(root, value):
                found = await original(root, value)
                child = next(iter(probe_children(p)), None)
                if child is not None and child["abortRequested"]:
                    seen_marked.set()
                return found

            p._root_state = root_state
            running = asyncio.create_task(p.resume())
            try:
                await until(probe.entered.is_set)
                (child,) = probe_children(p)
                assert await p._scheduler.aabort_task(child["id"]) == "marked"
                report = await asyncio.to_thread(inspect_task, p._session, child["id"])
                assert report.reason == "abort_requested"
                await asyncio.wait_for(seen_marked.wait(), 10)
                # The resume saw the marked task and did not return held.
                await asyncio.sleep(0)
                assert not running.done()
            finally:
                abort_gate.set()
            result = await running
            assert result.status == "terminal"
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert seen["runs"][admission.generation_task_id]["active"] is False
            assert probe.aborted == 1

    asyncio.run(asyncio.wait_for(scenario(), 30))


def probe_children(p):
    """The run-end tasks (``test.gated-run-end``) stored so far."""
    from pipy_harness.native.durable.inspection_read import tasks

    storage = p._session._owner.storage
    return [r for r in tasks(storage) if r["kind"] == "test.gated-run-end"]
