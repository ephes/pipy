"""B34: ``onRunEnd`` hooks see every product run's end once (Pi 1.11).

Pi 1.12.0 (145f6b3a) ``harness/run-ends.ts``, ``live.ts`` and
``harness-run-end.test.ts``, over the product's SQLite store: the commit that
ends a run notes how it ended; once it is stored the selected extensions'
hooks are called in order and never awaited. A hook's failure is reported,
nothing is stored, and a reopened store never repeats a call.
"""

from __future__ import annotations

import asyncio
import threading

import pytest
from generation_support import Wire
from test_after_run import Probe, after_run_task
from test_compaction_overflow import overflow
from test_inbox_boundaries import Script, queue, state
from test_product_abort import marked
from test_product_after_run import agent_source, assistants, live_failure, until
from test_product_hold_cases import NONCE, handed_over, reopen
from test_product_session import isolated, profile, tools  # noqa: F401
from tool_support import CountedWire

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent import AgentChange, configure
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.generation_run_end import run_end_task
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.sdk import DurableRunSelection


def watcher(name, handler):
    return Extension(name, hooks=(Hook("pi.generation", {"onRunEnd": handler}),))


def agent_with(*extensions):
    registry: Registry = Registry()
    for extension in extensions:
        registry.install(extension)
    return AgentSource(registry)


def noting(ends):
    def observe(end, api_, context):
        ends.append(end)

    return observe


def product(tmp_path, wire, agent, registry=None, reports=None, again=False):
    options = {
        "workspace": tmp_path,
        "profile": profile(tmp_path, wire),
        "tools": {} if registry is None else registry,
        "agent": agent,
    }
    path = tmp_path / "product.sqlite"
    if again:
        return api.open_durable_product_session(path, **options)
    if reports is None:
        return api.create_durable_product_session(path, **options)
    return api.create_reporting_product_session(reports.append, path, **options)


def go(scenario, limit=30):
    asyncio.run(asyncio.wait_for(scenario(), limit))


def test_an_answered_run_ends_once_before_the_queued_run_starts(tmp_path):
    """Each run's end is told once, the first before the run its commit
    started sends its request; a reopened store repeats no call."""
    wire = Script()
    ends, requests = [], []

    def observe(end, api_, context):
        ends.append(end)
        requests.append(len(wire.bodies))

    async def scenario():
        async with await product(
            tmp_path, wire, agent_with(watcher("status", observe))
        ) as p:
            first = await p.submit("first")
            follow = await queue(p, "followUp", "f1")
            await p.resume()
            await until(lambda: len(ends) == 2)
            seen = await state(p)
        users = [e for e, kind, _ in seen["trace"] if kind == "pi.user"]
        answers = assistants(seen)
        successor = seen["submissions"][follow]["runId"]
        assert ends == [
            {
                "kind": "answered",
                "reason": "answer",
                "taskId": run,
                "first": user,
                "answer": answer,
                "last": answer,
            }
            for run, user, answer in zip(
                (first.generation_task_id, successor), users, answers, strict=True
            )
        ]
        assert requests == [1, 2]
        later = []
        async with await product(
            tmp_path, wire, agent_with(watcher("status", noting(later))), again=True
        ) as p:
            await p.submit("second")
            await p.resume()
            await until(lambda: later)
        assert len(later) == 1 and later[0]["taskId"] not in [e["taskId"] for e in ends]

    go(scenario)


def test_a_terminating_round_ends_with_its_newest_result(tmp_path):
    registry = tools(tmp_path, terminate=True)
    ends = []
    agent = agent_source(registry)
    agent.registry.install(watcher("status", noting(ends)))

    async def scenario():
        async with await product(
            tmp_path, CountedWire(tmp_path, ("keyed",)), agent, registry
        ) as p:
            admission = await p.submit("input")
            await p.resume()
            await until(lambda: ends)
            seen = await state(p)
        (answer,) = assistants(seen)
        results = [e for e, kind, _ in seen["trace"] if kind == "pi.tool-result"]
        assert ends == [
            {
                "kind": "answered",
                "reason": "terminate",
                "taskId": admission.generation_task_id,
                "first": seen["trace"][0][0],
                "answer": answer,
                "last": results[-1],
            }
        ]

    go(scenario)


def test_a_failed_run_ends_as_run_failure_records_it(tmp_path):

    class Refused(Wire):
        def post_json(self, url, **kwargs):
            raise overflow("refused")

    wire = Refused()
    ends = []

    async def scenario():
        async with await product(
            tmp_path, wire, agent_with(watcher("status", noting(ends)))
        ) as p:
            await p.submit("first")
            await p.resume()
            await until(lambda: ends)
            seen = await state(p)
        failure = live_failure(seen)
        (end,) = ends
        assert end["kind"] == "unanswered"
        assert end["reason"] == "model_error" and "400" in end["detail"]
        assert {k: end.get(k) for k in ("reason", "detail", "taskId", "first")} == {
            k: failure.get(k) for k in ("reason", "detail", "taskId", "first")
        }
        assert end["last"] == max(e for e, _, _ in seen["trace"])

    go(scenario)


def test_the_turn_limit_ends_a_run_with_its_count(tmp_path):
    registry = tools(tmp_path)
    ends = []
    agent = agent_source(registry)
    agent.registry.install(watcher("status", noting(ends)))

    async def scenario():
        async with await product(
            tmp_path, CountedWire(tmp_path, ("keyed",)), agent, registry
        ) as p:
            await p.submit("input")
            cid = p._conversation_id
            await asyncio.to_thread(
                p._session.commit,
                lambda tx: configure(tx, cid, AgentChange(max_turns=1)),
            )
            await p.resume()
            await until(lambda: ends)
            seen = await state(p)
        (end,) = ends
        assert (end["reason"], end["detail"]) == ("turn_limit", "1 turn")
        assert end["last"] == max(e for e, _, _ in seen["trace"])

    go(scenario)


def test_an_aborted_run_ends_aborted(tmp_path):
    wire = Script()
    ends = []

    async def scenario():
        async with await product(
            tmp_path, wire, agent_with(watcher("status", noting(ends)))
        ) as p:
            first = await p.submit("first")
            wire.gate.clear()
            running = asyncio.create_task(p.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                aborting = asyncio.create_task(p.abort())
                await marked(p)
            finally:
                wire.gate.set()
            await aborting
            await running
            await until(lambda: ends)
            seen = await state(p)
        (end,) = ends
        assert (end["kind"], end["reason"]) == ("unanswered", "aborted")
        assert end["taskId"] == first.generation_task_id
        assert end["last"] == max(e for e, _, _ in seen["trace"])

    go(scenario)


@pytest.mark.parametrize("aborted", [False, True])
def test_a_held_run_ends_with_its_after_run_tasks_not_at_its_answer(tmp_path, aborted):
    """An abort while those tasks run ends the run answered and ``cut``."""
    probe = Probe()
    probe.gate = threading.Event()
    task = after_run_task(probe)
    ends = []

    async def asks(run, api_, context):
        return {"tasks": [run_end_task(task, {"label": "run"})]}

    holding = Extension(
        "after-run",
        tasks=(task,),
        hooks=(Hook("pi.generation", {"afterRun": asks, "onRunEnd": noting(ends)}),),
    )

    async def scenario():
        async with await product(tmp_path, Script(), agent_with(holding)) as p:
            admission = await p.submit("first")
            running = asyncio.create_task(p.resume())
            try:
                await until(probe.entered.is_set)
                seen = await state(p)
                assert seen["submissions"][admission.submission_id]["status"] == "done"
                assert ends == []
                if aborted:
                    await p.abort()
            finally:
                probe.gate.set()
            await running
            await until(lambda: ends)
            seen = await state(p)
        (answer,) = assistants(seen)
        expected = {
            "kind": "answered",
            "reason": "answer",
            "taskId": admission.generation_task_id,
            "first": seen["trace"][0][0],
            "answer": answer,
            "last": answer,
        }
        assert ends == [{**expected, "cut": "aborted"} if aborted else expected]

    go(scenario)


def test_failing_and_hanging_hooks_are_reported_or_left_and_others_run(tmp_path):
    """A throw and a rejection are reported against their extension; a hook
    that never settles delays neither the run nor close, which cancels it."""
    reports, ends, cancelled = [], [], []

    def throws(end, api_, context):
        end.clear()  # its own copy
        raise RuntimeError("thrown")

    async def rejects(end, api_, context):
        raise RuntimeError("rejected")

    async def leaves(end, api_, context):
        raise SystemExit(3)

    async def hangs(end, api_, context):
        try:
            await context.signal.wait()
            raise RuntimeError("closed")
        finally:
            cancelled.append(context.signal.cancelled)

    agent = agent_with(
        watcher("throws", throws),
        watcher("rejects", rejects),
        watcher("leaves", leaves),
        watcher("hangs", hangs),
        watcher("last", noting(ends)),
    )

    async def scenario():
        async with await product(tmp_path, Script(), agent, reports=reports) as p:
            await p.submit("first")
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            await until(lambda: len(reports) >= 3)
            assert len(ends) == 1 and ends[0]["kind"] == "answered"
            cid = p._conversation_id
        assert cancelled == [True]
        assert [(r.kind, r.extension, r.conversation_id) for r in reports] == [
            ("extension_error", name, cid) for name in ("throws", "rejects", "leaves")
        ]

    go(scenario)


def test_a_retry_ends_only_a_run_it_was_handed_active(tmp_path):
    wire = Wire()
    ends = []

    async def scenario():
        path, run_id, retry = await handed_over(tmp_path, wire)
        agent = agent_with(watcher("status", noting(ends)))
        async with await reopen(path, wire, agent) as p:
            await p.resume(DurableRunSelection(retry, NONCE))
            await until(lambda: ends)
            seen = await state(p)
        assert run_id != retry and seen["runs"][run_id]["active"] is False
        (end,) = ends
        assert (end["kind"], end["reason"]) == ("answered", "answer")
        assert end["taskId"] == retry
        assert end["last"] == end["answer"] == assistants(seen)[-1]
        assert end["first"] == seen["runs"][run_id]["first"]

    go(scenario)


def test_a_retry_of_an_ended_run_calls_no_hook(tmp_path):
    wire = Wire(failure=True)
    ends = []

    async def scenario():
        async with await product(
            tmp_path, wire, agent_with(watcher("status", noting(ends)))
        ) as p:
            await p.submit("first")
            failed = await p.resume()
            await until(lambda: ends)
            retry = await p.authorize_retry(failed.task_id, nonce=NONCE)
            wire.failure = False
            await p.resume(DurableRunSelection(retry.new_task_id, NONCE))
            seen = await state(p)
            again = await p.submit("second")
            await p.resume()
            await until(lambda: len(ends) == 2)
        (attempt,) = seen["runs"][failed.task_id]["attempts"]
        assert attempt["status"] == "done"
        assert [e["taskId"] for e in ends] == [
            failed.task_id,
            again.generation_task_id,
        ]

    go(scenario)


def test_only_the_selected_extensions_are_called(tmp_path):
    kept, dropped = [], []
    agent = agent_with(watcher("kept", noting(kept)), watcher("no", noting(dropped)))

    async def scenario():
        async with await product(tmp_path, Script(), agent) as p:
            await p.submit("first")
            cid = p._conversation_id
            await asyncio.to_thread(
                p._session.commit,
                lambda tx: configure(tx, cid, AgentChange(extensions=["kept"])),
            )
            await p.resume()
            await until(lambda: kept)
        assert len(kept) == 1 and dropped == []

    go(scenario)


def test_a_hook_reads_the_runs_history(tmp_path):
    found = []

    async def reads(end, api_, context):
        page = await api_.entries(
            {
                "minEntryId": end["first"],
                "maxEntryId": end["last"],
                "order": "ascending",
            },
            100,
        )
        one = await api_.entry(end["answer"])
        missing = await api_.entry(end["last"] + 1000)
        found.append((api_.conversation_id, page.items, one, missing, api_.now()))

    async def scenario():
        async with await product(
            tmp_path, Script(), agent_with(watcher("reader", reads))
        ) as p:
            await p.submit("first")
            await p.resume()
            await until(lambda: found)
            cid = p._conversation_id
        ((conversation, items, one, missing, now),) = found
        assert conversation == cid and missing is None and now > 0
        assert [e.to_tree()["kind"] for e in items][-1] == "pi.assistant"
        assert one.id == items[-1].id

    go(scenario)
