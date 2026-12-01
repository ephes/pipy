"""Pi 1.5 harness-sleep wake activity across store reopen on the native scheduler.

The Pi capture in ``tests/fixtures/durable/sleep-parked-owners.expected.json``
comes from ``scripts/durable_reference/cases/sleep-parked-owners.mts`` on Node
SQLite. Each scenario closes the Session and opens a fresh one over the same
store: SQLite reopens its file, Memory keeps its last committed image.
"""

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/sleep-parked-owners.expected.json"
)


def expected(name):
    return json.loads(FIXTURE.read_text())[name]


def completed(result):
    return {"status": "terminal", "outcome": {"status": "completed", "result": result}}


class Host:
    """One store reopened by successive Session owners, each at a fixed clock."""

    def __init__(self, backend, tmp_path, monkeypatch):
        self.monkeypatch = monkeypatch
        self.backend, self.path = backend, str(tmp_path / "sleep.sqlite")
        self.memory = MemoryStorage()
        # Replacement owners over the retained last committed Memory image.
        monkeypatch.setattr(self.memory, "close", lambda: None)
        self.opened = 0
        self.session = self.scheduler = None

    def open(self, now, definitions):
        if self.backend == "memory":
            store = self.memory
        else:
            store = open_sqlite_storage(
                self.path, mode="open" if self.opened else "create"
            )
        self.opened += 1
        self.session = Session(store)
        # A host wake callback owns the alarm, so no foreground timer is armed.
        self.scheduler = TaskScheduler(
            self.session, definitions, now=lambda: now, on_wake=lambda wake: None
        )
        self.passes = threading.Condition()
        self.returns = []
        reserve = self.scheduler._reserve

        async def observed():
            value = await reserve()
            with self.passes:
                self.returns.append(value is None)
                self.passes.notify_all()
            return value

        # Observe actual reservation returns; the admission decision is unchanged.
        self.monkeypatch.setattr(self.scheduler, "_reserve", observed)
        self.scheduler.open()
        return self.session

    def resume_until_idle(self):
        """Resume and wait for a reservation pass that finds nothing to run.

        The scheduler stays resumed, as Pi's harness is when it samples.
        """
        with self.passes:
            seen = len(self.returns)
        self.scheduler.resume()
        with self.passes:
            assert self.passes.wait_for(
                lambda: len(self.returns) > seen and self.returns[-1], 10
            )

    def close(self):
        self.session.close()

    def state(self, id, child=None):
        stored = self.session.commit(lambda tx: tx.task(id)).to_tree()["state"]
        checkpoint = stored.get("checkpoint")
        if child is not None and checkpoint and checkpoint.get("child") == child:
            stored["checkpoint"] = {**checkpoint, "child": "child"}
        if child is not None and "on" in stored:
            stored["on"] = ["child" if task == child else task for task in stored["on"]]
        return stored

    def until(self, check, what):
        deadline = time.monotonic() + 10
        while not check():
            assert time.monotonic() < deadline, what
            time.sleep(0.005)

    def idle_wake(self, at=None):
        wake = {"active": False} if at is None else {"active": False, "at": at}
        self.until(lambda: self.scheduler.wake() == wake, f"wake {wake}")
        return self.scheduler.wake()


@pytest.fixture(params=["memory", "sqlite"])
def host(request, tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    host = Host(request.param, tmp_path, monkeypatch)
    yield host
    if host.session is not None:
        host.session.close()


def nap(delay, calls):
    async def start(record, runtime, ctx):
        await runtime.sleep_until(
            runtime.now() + delay, {"phase": "after", "slept": delay}, ctx
        )

    async def after(record, runtime, ctx):
        calls.append(f"after@{runtime.now()}")
        resumed = runtime.now()
        await runtime.commit(lambda *_: completed(resumed))

    async def abort(record, runtime, ctx):
        calls.append(f"abort@{runtime.now()}")
        await runtime.commit(
            lambda *_: {
                "status": "terminal",
                "outcome": {"status": "aborted", "reason": "test"},
            }
        )

    return define_task(
        "test.nap",
        1,
        lambda _: {"phase": "start"},
        {"start": start, "after": after},
        abort,
    )


def parent_task(child_task, calls, children):
    async def start(record, runtime, ctx):
        async def create(tx, row):
            child = await tx.create_task(child_task, None)
            children.append(child)
            checkpoint = {"phase": "joined", "child": child}
            if record["input"]["hold"]:
                return {"status": "running", "checkpoint": checkpoint}
            return {
                "status": "waiting",
                "checkpoint": checkpoint,
                "on": [child],
                "policy": "allSettled",
            }

        await runtime.commit(create)

    async def joined(record, runtime, ctx):
        calls.append(f"joined@{runtime.now()}")
        await runtime.commit(lambda *_: completed(None))

    async def abort(*_):
        raise AssertionError("unexpected parent abort")

    return define_task(
        "test.parent",
        1,
        lambda _: {"phase": "start"},
        {"start": start, "joined": joined},
        abort,
    )


def create(session, task, input):
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    return session.commit(
        lambda tx: tx.create_task(
            task, input, ownership={"kind": "conversation"}, conversation_id=cid
        )
    )


@pytest.mark.parametrize("scenario", ["waiting", "held"])
def test_parked_owner_over_a_sleeping_child_is_not_active(host, scenario):
    """A wait on a sleeper, or an outcome held over one, keeps the host idle."""
    calls, children = [], []
    child_task = nap(500, calls)
    parent = parent_task(child_task, calls, children)
    definitions = [parent, child_task]
    parked = "completing" if scenario == "held" else "waiting"

    session = host.open(1000, definitions)
    id = create(session, parent, {"hold": scenario == "held"})
    host.scheduler.resume()
    host.until(lambda: host.state(id)["status"] == parked, parked)
    [child] = children
    host.until(lambda: host.state(child)["status"] == "sleeping", "sleeping")
    live = {
        "parent": host.state(id, child),
        "child": host.state(child),
        "wake": host.idle_wake(1500),
        "calls": list(calls),
    }
    host.close()

    host.open(1200, definitions)
    early = {
        "parent": host.state(id, child),
        "child": host.state(child),
        "wake": host.idle_wake(1500),
    }
    host.resume_until_idle()
    resumed_early = {"wake": host.idle_wake(1500), "calls": list(calls)}
    host.close()

    host.open(1500, definitions)
    due = {"wake": host.scheduler.wake()}
    host.scheduler.resume()
    asyncio.run(host.scheduler.await_task(id))
    done = {
        "parent": host.state(id, child),
        "child": host.state(child),
        "wake": host.idle_wake(),
        "calls": list(calls),
    }
    host.close()
    observed = {
        "live": live,
        "early": early,
        "resumedEarly": resumed_early,
        "due": due,
        "done": done,
    }
    assert observed == expected(scenario)
    assert children == [child]


def test_sleeper_aborts_at_once_after_reopen(host):
    """The abort handler runs at 1000 for a sleep until 61000, once."""
    calls = []
    task = nap(60_000, calls)
    session = host.open(1000, [task])
    id = create(session, task, None)
    host.scheduler.resume()
    host.until(lambda: host.state(id)["status"] == "sleeping", "sleeping")
    host.close()

    host.open(1000, [task])
    reopened = {"state": host.state(id), "wake": host.idle_wake(61_000)}
    host.scheduler.resume()
    asyncio.run(host.scheduler.aabort_task(id))
    asyncio.run(host.scheduler.await_task(id))
    after = {"state": host.state(id), "wake": host.idle_wake(), "calls": list(calls)}
    host.close()

    host.open(61_000, [task])
    host.resume_until_idle()
    cold = {"state": host.state(id), "wake": host.idle_wake(), "calls": list(calls)}
    host.close()
    observed = {"reopened": reopened, "after": after, "cold": cold}
    assert observed == expected("abortSleeper")


def test_task_without_a_definition_is_not_active(host):
    """No registered definition can run the task, before or after reopen."""
    missing = nap(10, [])
    session = host.open(1000, [])
    id = create(session, missing, None)
    created = host.idle_wake()
    host.resume_until_idle()
    resumed = host.idle_wake()
    host.close()
    host.open(1000, [])
    reopened = {"state": host.state(id), "wake": host.idle_wake()}
    host.resume_until_idle()
    resumed_again = host.idle_wake()
    host.close()
    observed = {
        "created": created,
        "resumed": resumed,
        "reopened": reopened,
        "resumedAgain": resumed_again,
    }
    assert observed == expected("missingDefinition")
