"""DE25b1: settling a tool round in call order (Pi 1.5 ``finishToolRound``).

Pi 1.5.0 (f9a26365) ``generation.ts`` ``finishToolRound`` and the tests
``harness-tools`` ("terminates only when every result of the round asks
to", "does not terminate on terminate: false") and ``harness-turn-limit``,
over Memory and SQLite with real generations, tool tasks and an agent
source: a round ends the run without another request only when every
call's result asks to terminate; a terminate result no longer holds the
calls after it (an unoffered call included); a round that reaches the
agent's ``maxTurns`` ends the run without another request; an agent that
selects ``afterRun`` holds a terminated run for its run-end tasks.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from test_after_run import Probe, after_run_task
from test_tool_execution import KeyedTool
from test_tool_rounds import (
    NAMES,
    Rig,
    entries,
    record,
    results,
    sent,
    session_fixture,  # noqa: F401 - the Memory/SQLite fixture
    tool_rows,
)

from pipy_harness.native.durable.agent import AgentChange
from pipy_harness.native.durable.generation_run_end import run_end_task
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)


class Terminating(KeyedTool):
    """A tool whose result asks to terminate (``terminate`` given)."""

    def __init__(self, name, calls, terminate=True):
        super().__init__(name, calls)
        self.terminate = terminate

    def invoke(self, request, context):
        return replace(super().invoke(request, context), terminate=self.terminate)


def rig_with(tmp_path, rounds, terminating=(), *, false=(), **kwargs) -> Rig:
    rig = Rig(tmp_path, rounds, **kwargs)
    for name in NAMES:
        if name in terminating or name in false:
            rig.ports[name] = Terminating(name, rig.calls, name in terminating)
    rig.tool = define_tool_task(
        {
            name: ToolRegistration(port, "fixture", "1", "safe")
            for name, port in rig.ports.items()
        },
        workspace_root=tmp_path,
    )
    return rig


def assistants(session, conversation) -> list[dict[str, Any]]:
    return [e for e in entries(session, conversation) if e["kind"] == "pi.assistant"]


def completed_with(parent, entry) -> None:
    assert parent["state"]["status"] == "terminal", parent
    assert parent["state"]["outcome"] == {
        "status": "completed",
        "result": {"entryId": entry["id"]},
    }


@pytest.mark.parametrize("sequential", [(), ("read",)])
def test_a_round_whose_every_result_terminates_ends_the_run(
    session, tmp_path, sequential
):
    rig = rig_with(
        tmp_path,
        (("read", "bash"), ("read",), ()),
        ("read", "bash"),
        sequential=sequential,
    )
    conversation, parent = rig.run(session)
    # No request after the round: the run ends with the round's answer.
    assert len(rig.wire.calls) == 1
    (answer,) = assistants(session, conversation)
    completed_with(parent, answer)
    # A parallel round's calls run beside each other (DE25e).
    assert sorted(c[0] for c in rig.calls) == ["bash", "read"]
    assert [m.terminate for _, m in results(session, conversation)] == [True, True]


@pytest.mark.parametrize("sequential", [(), ("read",)])
def test_a_terminate_result_holds_no_later_call(session, tmp_path, sequential):
    # Pi: only a round whose every result asks ends; a call after a
    # terminate result runs, and the run goes on to its next request.
    rig = rig_with(tmp_path, (("read", "bash"), ()), ("read",), sequential=sequential)
    conversation, parent = rig.run(session)
    assert sorted(c[0] for c in rig.calls) == ["bash", "read"]
    assert len(rig.wire.calls) == 2
    assert [content for _, content in sent(rig.wire, 1)] == [
        "actual:read",
        "actual:bash",
    ]
    completed_with(parent, assistants(session, conversation)[-1])


def test_an_unoffered_call_after_a_terminate_result_settles_and_the_run_goes_on(
    session, tmp_path
):
    rig = rig_with(tmp_path, (("read", "bash"), ()), ("read",))
    conversation, parent = rig.run(session, AgentChange(model_tools=["read"]))
    rows = tool_rows(rig.scheduler)
    assert [r["input"].get("unoffered") for r in rows] == [None, True]
    assert all(r["state"]["outcome"]["status"] == "completed" for r in rows)
    # The unoffered result has no control: the round does not terminate.
    assert [m.content.value for _, m in results(session, conversation)] == [
        "actual:read",
        "<harness>\n[error (tool_unavailable)] Tool bash is not available\n</harness>",
    ]
    assert len(rig.wire.calls) == 2
    completed_with(parent, assistants(session, conversation)[-1])


def test_terminate_false_does_not_terminate(session, tmp_path):
    rig = rig_with(tmp_path, (("read",), ()), false=("read",))
    conversation, parent = rig.run(session)
    assert len(rig.wire.calls) == 2
    completed_with(parent, assistants(session, conversation)[-1])


def install_after_run(rig, probe):
    task = after_run_task(probe)

    async def hook(run, api, context):
        probe.asked.append(run)
        return {"tasks": [run_end_task(task, {"label": "terminated"})]}

    rig.registry.install(
        Extension(
            "after-run",
            tasks=(task,),
            hooks=(Hook("pi.generation", {"afterRun": hook}),),
        )
    )


def test_a_terminated_run_holds_for_its_after_run_tasks(session, tmp_path):
    rig = rig_with(tmp_path, (("read", "bash"), ()), ("read", "bash"))
    probe = Probe()
    install_after_run(rig, probe)
    conversation, parent = rig.run(session)
    assert len(rig.wire.calls) == 1
    (answer,) = assistants(session, conversation)
    found = results(session, conversation)
    first = next(
        e["id"] for e in entries(session, conversation) if e["kind"] == "pi.user"
    )
    # Pi holdRun: reason terminate, the answer is the tool-calling
    # assistant, the last entry the round's newest result.
    assert probe.asked == [
        {
            "reason": "terminate",
            "first": first,
            "answer": answer["id"],
            # The newest result: the calls complete in any order (DE25e).
            "last": max(row["id"] for row, _ in found),
        }
    ]
    assert probe.runs == ["terminated"]
    completed_with(parent, answer)


@pytest.mark.parametrize("limit", [1, 2])
def test_a_round_that_reaches_max_turns_ends_the_run(session, tmp_path, limit):
    rig = rig_with(tmp_path, (("read",), ("bash",), ("edit",), ()))
    conversation, parent = rig.run(session, AgentChange(max_turns=limit))
    # Each tool round is one turn; the round reaching the limit ends the
    # run without another request.
    assert len(rig.wire.calls) == limit
    assert [c[0] for c in rig.calls] == ["read", "bash"][:limit]
    completed_with(parent, assistants(session, conversation)[-1])
    assert len(assistants(session, conversation)) == limit


def test_an_answer_below_the_limit_answers(session, tmp_path):
    rig = rig_with(tmp_path, (("read",), ()))
    conversation, parent = rig.run(session, AgentChange(max_turns=2))
    assert len(rig.wire.calls) == 2
    completed_with(parent, assistants(session, conversation)[-1])


def test_terminate_at_the_limit_runs_after_run_as_a_terminate(session, tmp_path):
    rig = rig_with(tmp_path, (("read",), ()), ("read",))
    probe = Probe()
    install_after_run(rig, probe)
    conversation, parent = rig.run(session, AgentChange(max_turns=1))
    assert len(rig.wire.calls) == 1
    assert [run["reason"] for run in probe.asked] == ["terminate"]
    completed_with(parent, assistants(session, conversation)[-1])


def test_a_turn_limit_end_does_not_run_after_run(session, tmp_path):
    # Pi: the turn limit ends the run like a failure, without afterRun.
    rig = rig_with(tmp_path, (("read",), ()))
    probe = Probe()
    install_after_run(rig, probe)
    conversation, parent = rig.run(session, AgentChange(max_turns=1))
    assert len(rig.wire.calls) == 1
    assert probe.asked == []
    completed_with(parent, assistants(session, conversation)[-1])
    assert record(rig.scheduler, parent["id"])["state"]["status"] == "terminal"


def legacy_hold(monkeypatch) -> None:
    """Make every closed round stop as a pipy before DE25b stopped a
    terminate round: its generation pending in ``blocked`` (the state such
    a store holds)."""
    import importlib

    generation = importlib.import_module("pipy_harness.native.durable.generation")

    from pipy_harness.native.durable.round_settlement import Settlement

    async def prepare(*args):
        return Settlement("terminate", 0, 0, 1)

    async def settle(tx, current, settlement, reset=None):
        blocked = dict(current["state"]["checkpoint"], phase="blocked")
        return {"status": "pending", "checkpoint": blocked}

    monkeypatch.setattr(generation, "prepare_settlement", prepare)
    monkeypatch.setattr(generation, "settle_round", settle)


def test_a_stored_non_final_hold_runs_its_later_call_on_resume(tmp_path, monkeypatch):
    """A pipy before DE25b held the calls after a terminate result (its
    generation waiting in ``tools``, the later task pending in ``call``);
    the current one runs the held call once on resume, settles the round
    in call order and sends the next request."""
    import importlib

    from test_tool_boundaries import isolated, run_idle

    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    isolated(monkeypatch, tmp_path)
    tool_graph = importlib.import_module("pipy_harness.native.durable.tool_graph")
    original = tool_graph._ordered_call

    async def held(tx, current, parent, round_value, *rest):
        call = await original(tx, current, parent, round_value, *rest)
        # As the old code: nothing after the first (terminating) call runs.
        if call is not None and call.provider_correlation_id != "call:0":
            return None
        return call

    db = str(tmp_path / "session.sqlite")
    rig = rig_with(tmp_path, (("read", "bash"), ()), ("read",))
    session = Session(open_sqlite_storage(db, mode="create"))
    try:
        conversation, task = rig.admit(session)
        monkeypatch.setattr(tool_graph, "_ordered_call", held)
        scheduler = run_idle(session, [rig.generation, rig.tool])
        parent = record(scheduler, task)
        rows = tool_rows(scheduler)
        assert parent["state"]["status"] == "waiting"
        assert rows[1]["state"] == {
            "status": "pending",
            "checkpoint": {"phase": "call"},
        }
        assert [c[0] for c in rig.calls] == ["read"]
    finally:
        session.close(timeout=10)
    monkeypatch.setattr(tool_graph, "_ordered_call", original)
    session = Session(open_sqlite_storage(db, mode="open"))
    try:
        scheduler = run_idle(session, [rig.generation, rig.tool])
        parent = record(scheduler, task)
        assert [c[0] for c in rig.calls] == ["read", "bash"]
        assert [m.content.value for _, m in results(session, conversation)] == [
            "actual:read",
            "actual:bash",
        ]
        assert len(rig.wire.calls) == 2
        completed_with(parent, assistants(session, conversation)[-1])
    finally:
        session.close(timeout=10)
