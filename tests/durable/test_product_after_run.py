"""DE25c1: the product agent source and product runs held for ``afterRun``.

Pi 1.5.0 (f9a26365) ``generation.ts`` ``holdRun``, ``finish``,
``endAnsweredRun`` and ``finishToolRound``, ``harness-after-run.test.ts``
("queued input placed after the tasks", "inputs done at the answer") and
``harness-turn-limit.test.ts``, over the product's SQLite store: a product
session takes an agent source; its offer is the agent's tools the saved
catalog authorizes; an answer (or an all-terminate round) whose agent
selects ``afterRun`` settles the run's inputs ``done`` at once, keeps the
run active (queued items stay queued) and applies the final boundary only
when the run-end tasks are terminal, also after a reopen; ``maxTurns``
ends a product run ``turn_limit``.
"""

from __future__ import annotations

import asyncio
import threading

import pytest
from test_after_run import Probe, after_run_task
from test_inbox_boundaries import queue, state
from test_product_session import isolated, profile, tools  # noqa: F401
from tool_support import CountedWire, counts

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent import AgentChange, configure
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.generation_run_end import run_end_task
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.tools.base import ToolDefinition
from pipy_harness.sdk import UnsupportedDurableCapability


def agent_source(
    registry_tools, probe=None, order=("keyed", "later"), extra=(), hook=None
):
    """The coding extension offering ``order`` (and ``extra`` registry-only
    tools), and with ``probe`` an ``afterRun`` hook asking for one task."""
    registry: Registry[DurableTool] = Registry()
    definitions = [registry_tools[name].port.definition for name in order]
    definitions += [
        ToolDefinition(name, name, {"type": "object", "properties": {}})
        for name in extra
    ]
    registry.install(
        Extension("coding", tools=tuple(DurableTool(d) for d in definitions))
    )
    if probe is not None:
        task = after_run_task(probe)

        async def asks(run, api, context):
            probe.asked.append(run)
            label = f"run {len(probe.asked)}"
            return {"tasks": [run_end_task(task, {"label": label})]}

        if hook is None:
            hook = asks

        registry.install(
            Extension(
                "after-run",
                tasks=(task,),
                hooks=(Hook("pi.generation", {"afterRun": hook}),),
            )
        )
    return AgentSource(registry)


def tool_names(tmp_path, index):
    import json
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(tmp_path / "effects.sqlite")) as db:
        bodies = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]
    return [t["function"]["name"] for t in bodies[index].get("tools", ())]


async def until(predicate, timeout=10.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not predicate():
        assert loop.time() < end
        await asyncio.sleep(0.01)


def assistants(seen):
    return [eid for eid, kind, _ in seen["trace"] if kind == "pi.assistant"]


def test_an_agent_that_is_not_an_agent_source_is_refused_before_the_store(tmp_path):
    path = tmp_path / "missing" / "product.sqlite"

    async def scenario():
        with pytest.raises(UnsupportedDurableCapability):
            await api.create_durable_product_session(
                path,
                workspace=tmp_path,
                profile=profile(tmp_path, CountedWire(tmp_path)),
                agent=object(),
            )
        assert not path.parent.exists()

    asyncio.run(scenario())


def test_the_offer_is_the_agents_tools_the_catalog_authorizes(tmp_path):
    """Agent order; a registry tool outside the saved catalog is not offered."""
    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ())
    agent = agent_source(registry, order=("later", "keyed"), extra=("extra",))

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent,
        ) as p:
            await p.submit("input")
            result = await p.resume()
            assert result.inspection.outcome == "completed"
        assert tool_names(tmp_path, 0) == ["later", "keyed"]

    asyncio.run(asyncio.wait_for(scenario(), 20))


def test_a_product_answer_holds_its_run_until_its_after_run_tasks_end(tmp_path):
    """Inputs done at the answer; a follow-up queued during the tasks is
    placed only by the final boundary after them, and starts the next run."""
    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ("keyed",))
    probe = Probe()
    probe.gate = threading.Event()
    agent = agent_source(registry, probe)

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent,
        ) as p:
            admission = await p.submit("input")
            running = asyncio.create_task(p.resume())
            try:
                await until(probe.entered.is_set)
                seen = await state(p)
                first = admission.generation_task_id
                (answer,) = assistants(seen)[-1:]
                assert seen["submissions"][admission.submission_id]["status"] == "done"
                assert seen["submissions"][admission.submission_id]["answer"] == answer
                run = seen["runs"][first]
                assert run["active"] is True
                assert list(run["afterRun"]) == ["tasks"]
                assert run["end"] == answer
                assert seen["tasks"][first] == "waiting"
                follow = await queue(p, "followUp", "f1")
                assert [i["id"] for i in (await state(p))["items"]] == [follow]
            finally:
                probe.gate.set()
            result = await running
            assert result.status == "terminal"
            seen = await state(p)
            assert seen["items"] == []
            assert seen["runs"][first]["active"] is False
            assert seen["submissions"][follow]["status"] == "done"
            successor = seen["submissions"][follow]["runId"]
            assert successor != first and seen["latest"] == successor
            assert seen["runs"][successor]["active"] is False
            entry_of = {eid: texts for eid, _, texts in seen["trace"]}
            inputs = [e for e, kind, _ in seen["trace"] if kind == "pi.user"]
            assert entry_of[inputs[-1]] == ("f1",)
            # The follow-up was placed after the first run's task entry.
            task_entries = [e for e, kind, _ in seen["trace"] if kind == "test.tests"]
            assert task_entries[0] < inputs[-1]
            assert probe.asked[0] == {
                "reason": "answer",
                "first": inputs[0],
                "answer": answer,
                "last": answer,
            }
            assert probe.runs == ["run 1", "run 2"]

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_terminating_product_round_holds_for_its_after_run_tasks(tmp_path):
    registry = tools(tmp_path, terminate=True)
    wire = CountedWire(tmp_path, ("keyed",))
    probe = Probe()
    agent = agent_source(registry, probe)

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent,
        ) as p:
            admission = await p.submit("input")
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            (answer,) = assistants(seen)
            results = [e for e, kind, _ in seen["trace"] if kind == "pi.tool-result"]
            submission = seen["submissions"][admission.submission_id]
            assert (submission["status"], submission["answer"]) == ("done", answer)
            assert probe.asked == [
                {
                    "reason": "terminate",
                    "first": seen["trace"][0][0],
                    "answer": answer,
                    "last": results[-1],
                }
            ]
            assert probe.runs == ["run 1"]
            run = seen["runs"][admission.generation_task_id]
            assert run["active"] is False and run["end"] == results[-1]
        assert counts(tmp_path)["providers"] == 1

    asyncio.run(asyncio.wait_for(scenario(), 20))


@pytest.mark.parametrize("limit", [1, 2])
def test_max_turns_ends_a_product_run(tmp_path, limit):
    registry = tools(tmp_path)

    class Always(CountedWire):
        """Every request calls ``keyed``."""

        def post_json(self, url, **kwargs):
            self.names = ("keyed",)
            self.tool_calls = self.names
            return CountedWire.post_json(self, url, **kwargs)

        def __setattr__(self, name, value):
            if name == "tool_calls":
                value = ("keyed",)
            super().__setattr__(name, value)

    wire = Always(tmp_path, ("keyed",))
    agent = agent_source(registry)

    async def scenario():
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent,
        ) as p:
            admission = await p.submit("input")
            cid = p._conversation_id
            await asyncio.to_thread(
                p._session.commit,
                lambda tx: configure(tx, cid, AgentChange(max_turns=limit)),
            )
            result = await p.resume()
            assert result.status == "terminal"
            settled = await p.submission_status(admission.submission_id)
            tree = settled.to_tree()
            assert (tree["status"], tree["reason"]) == ("unanswered", "turn_limit")
            assert tree["detail"] == ("1 turn" if limit == 1 else "2 turns")
        assert counts(tmp_path)["providers"] == limit

    asyncio.run(asyncio.wait_for(scenario(), 20))


def test_a_held_product_run_ends_at_its_boundary_after_a_reopen(tmp_path):
    """Closed while its run-end task runs: the reopened product runs the
    task again, never asks the hooks again, then ends the run."""
    registry = tools(tmp_path)
    wire = CountedWire(tmp_path, ("keyed",))
    probe = Probe()
    probe.gate = threading.Event()
    path = tmp_path / "product.sqlite"

    async def first():
        p = await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent_source(registry, probe),
        )
        try:
            admission = await p.submit("input")
            running = asyncio.create_task(p.resume())
            await until(probe.entered.is_set)
            follow = await queue(p, "followUp", "f1")
        finally:
            await p.close()
        with pytest.raises(api.DurableProductError):
            await running
        return admission, follow

    admission, follow = asyncio.run(asyncio.wait_for(first(), 20))
    again = Probe()

    async def second():
        async with await api.open_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=registry,
            agent=agent_source(registry, again),
        ) as p:
            seen = await state(p)
            assert seen["runs"][admission.generation_task_id]["active"] is True
            assert seen["submissions"][follow]["status"] == "queued"
            result = await p.resume()
            assert result.status == "terminal"
            seen = await state(p)
            assert seen["runs"][admission.generation_task_id]["active"] is False
            assert seen["submissions"][follow]["status"] == "done"
        # The first run's hooks were not asked again; its task ran again;
        # the follow-up's run asked once.
        assert len(again.asked) == 1 and again.runs[0] == "run 1"
        assert probe.asked and len(probe.asked) == 1

    asyncio.run(asyncio.wait_for(second(), 20))


def live_failure(seen):
    return None if seen["live"] is None else seen["live"].get("runFailure")


CHILD = r"""
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from test_product_after_run import agent_source
from test_product_session import profile, tools
from tool_support import CountedWire
from pipy_harness import durable_product_api as api

async def crash(run, api_, context):
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

async def main():
    registry = tools(root)
    p = await api.create_durable_product_session(
        root / "product.sqlite",
        workspace=root,
        profile=profile(root, CountedWire(root, ())),
        tools=registry,
        agent=agent_source(registry, object(), hook=crash),
    )
    await p.submit("input")
    await p.resume()

asyncio.run(main())
raise AssertionError("the hook did not run")
"""


def test_sigkill_in_finish_at_the_limit_ends_the_held_run_answered(tmp_path):
    """Killed inside the ``afterRun`` hook; reopened with restart limit 1 the
    cut-off ends the run answered: input done, no failure, queue kept."""
    import os
    import signal
    import subprocess
    import sys
    from pathlib import Path

    result = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    registry = tools(tmp_path)
    probe = Probe()

    async def scenario():
        async with await api.open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path, ())),
            tools=registry,
            agent=agent_source(registry, probe),
            restart_limit=1,
        ) as p:
            seen = await state(p)
            (generation,) = seen["runs"]
            (sid,) = seen["submissions"]
            assert seen["runs"][generation]["active"] is True
            assert seen["submissions"][sid]["status"] == "done"
            follow = await queue(p, "followUp", "f1")
            result = await p.resume()
            assert result.status == "terminal"
            assert result.inspection.outcome == "completed"
            seen = await state(p)
            assert seen["runs"][generation]["active"] is False
            assert seen["submissions"][sid]["status"] == "done"
            assert seen["submissions"][follow]["status"] == "queued"
            assert live_failure(seen) is None
        assert probe.asked == [] and probe.runs == []
        assert counts(tmp_path)["providers"] == 1

    asyncio.run(asyncio.wait_for(scenario(), 20))
