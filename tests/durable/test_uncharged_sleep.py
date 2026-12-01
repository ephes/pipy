"""Host death outside a request charges no generation attempt (Pi U04 boundary).

The Pi capture in ``tests/fixtures/durable/uncharged-sleep.expected.json`` runs
the pinned ``harness-restart-failure`` test "does not charge a generation that
sleeps in a retry or waits for its tools" on Node SQLite. Native runs the same
three owners on Memory (retained image) and SQLite (reopened file). Host death
is a failed Session, as in the other DE17 recovery cases.
"""

import asyncio
import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import Wire, admit, definition, seed
from test_de17_generation import cut
from test_de17_scheduler_sleep import Timers

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/uncharged-sleep.expected.json"
)


@pytest.fixture(params=["memory", "sqlite"])
def owners(request, tmp_path, monkeypatch):
    """Successive Session owners of one store, each with its own scheduler."""
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    memory = MemoryStorage()
    monkeypatch.setattr(memory, "close", lambda: None)
    opened = []

    def make(definitions, clock):
        store = (
            memory
            if request.param == "memory"
            else open_sqlite_storage(
                str(tmp_path / "store.sqlite"), mode="open" if opened else "create"
            )
        )
        session = Session(store)
        opened.append(session)
        scheduler = TaskScheduler(
            session, definitions, now=lambda: clock.now, set_timer=clock.set_timer
        )
        scheduler.open()
        return session, scheduler

    yield make
    for session in reversed(opened):
        if session.end is None:
            session.close(timeout=5)


class Script(Wire):
    """A retryable 503, then one ``hold`` call, then a final answer."""

    def __init__(self):
        super().__init__(("hold",))

    def post_json(self, url, **kwargs):
        if not self.calls:
            self.calls.append((url, kwargs))
            return JsonResponse(503, {"error": {"message": "Service Unavailable"}})
        if len(self.calls) == 2:
            self.tool_calls = ()
        response = super().post_json(url, **kwargs)
        for call in response.body["choices"][0]["message"].get("tool_calls", ()):
            call["function"]["arguments"] = "{}"  # Pi calls hold with {}.
        return response


class Hold:
    """Pi's replay-safe ``hold`` tool: it waits for the gate, then returns."""

    def __init__(self):
        self.definition = ToolDefinition("hold", "Waits", {"type": "object"})
        self.started = threading.Event()
        self.gate = threading.Event()
        self.invocations = 0

    def invoke(self, request, context):
        self.invocations += 1
        self.started.set()
        assert self.gate.wait(10)
        return ToolExecutionResult(
            request.tool_request_id,
            "{}",
            provider_correlation_id=request.provider_correlation_id,
        )


def stored(session, task_id):
    return session.commit(lambda tx: tx.task(task_id)).to_tree()


def summary(session, task_id):
    row = stored(session, task_id)
    state = row["state"]
    return {
        "status": state["status"],
        "phase": state.get("checkpoint", {}).get("phase"),
        "restarts": row.get("restarts"),
    }


def test_sleeping_retry_and_tool_wait_are_not_charged(owners, tmp_path):
    wire, clock, hold = Script(), Timers(), Hold()
    task = definition(tmp_path, wire, retry=GenerationRetry(True, 1, 60_000))
    tool = define_tool_task(
        {"hold": ToolRegistration(hold, "fixture.hold", "1", "safe")},
        workspace_root=tmp_path,
    )
    snapshot = snapshot_provider_request(
        replace(seed(tmp_path).request, available_tools=(hold.definition,))
    )
    opens = []

    def open_owner():
        session, scheduler = owners([task, tool], clock)
        opens.append({"callsBefore": len(wire.calls)})
        return session, scheduler

    session, scheduler = open_owner()
    _, _, task_id = admit(session, task, snapshot)
    scheduler.resume()
    timer = clock.armed.get(timeout=5)  # The retry sleeps until 1000 + 60000.
    opens[0]["last"] = summary(session, task_id)
    asleep = stored(session, task_id)
    cut(session)  # Asleep in its retry: not running, so not cut off.

    clock.advance_to(121_000)
    session, scheduler = open_owner()
    opens[1]["first"] = summary(session, task_id)
    # Native-only: the whole record, including attempt and deadline, survives.
    assert stored(session, task_id) == asleep
    assert asleep["state"]["checkpoint"]["execution"]["number"] == 1
    assert asleep["state"]["until"] == timer.at == 61_000
    scheduler.resume()
    assert hold.started.wait(5)
    opens[1]["last"] = summary(session, task_id)
    waiting = stored(session, task_id)
    cut(session, release=hold.gate)  # Waiting for its tool round: not running.

    session, scheduler = open_owner()
    opens[2]["first"] = summary(session, task_id)
    assert stored(session, task_id) == waiting
    scheduler.resume()
    terminal = asyncio.wait_for(scheduler.await_task(task_id), 10)
    end = asyncio.run(terminal).to_tree()["state"]
    # Pi's third host reads the generation once, before it resumes.
    opens[2]["last"] = opens[2]["first"]
    # Narrower than Pi: this native rig admits no submission, so the completed
    # generation stands for Pi's settled `done` submission (DE18/19 own that).
    observed = {
        "opens": opens,
        "callsAfter": len(wire.calls),
        "final": "done" if end["outcome"]["status"] == "completed" else end,
    }
    [pi] = json.loads(FIXTURE.read_text())
    assert pi["passed"]
    assert observed == {key: pi[key] for key in ("opens", "callsAfter", "final")}
    # The replay-safe tool reran once after the second host death, as in Pi.
    assert hold.invocations == 2
