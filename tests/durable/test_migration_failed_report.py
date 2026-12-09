"""Pi 1.5 ``migration_failed`` host report on the native scheduler.

The Pi capture in ``tests/fixtures/durable/migration-failed-report.expected.json``
comes from ``scripts/durable_reference/cases/migration-failed-report.mts`` on
Node SQLite (scheduler.ts ``#resolve``). Each scenario runs on Memory and
SQLite. Where Pi closes and reopens, a fresh Session opens the same store:
SQLite reopens its file, Memory keeps its last committed image.

Pi reports to ``onReport``; native reports a tagged ``Report``
(``migration_failed`` with the task and the installing extension, DE39b) to
the Session's ``on_report``. Both logs interleave the reports with the task
changes a commit observer sees.
"""

import asyncio
import json
import time
from pathlib import Path

import pytest

from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.scheduler_registry import (
    TaskOutdated,
)
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/migration-failed-report.expected.json"
)
TIMEOUT = 10


def expected(name):
    return json.loads(FIXTURE.read_text())[name]


def until(check, what):
    deadline = time.monotonic() + TIMEOUT
    while not check():
        assert time.monotonic() < deadline, what
        time.sleep(0.01)


class Store:
    def __init__(self, backend, tmp_path, monkeypatch):
        self.backend, self.path = backend, str(tmp_path / "migration.sqlite")
        self.memory = MemoryStorage()
        monkeypatch.setattr(self.memory, "close", lambda: None)
        self.opened = 0
        # Task labels per store, so IDs never reach the comparison.
        self.labels = {}
        self.next = None

    def session(self, on_report=None):
        if self.backend == "memory":
            storage = self.memory
        else:
            mode = "open" if self.opened else "create"
            storage = open_sqlite_storage(self.path, mode=mode)
        self.opened += 1
        return Session(storage, on_report=on_report)

    def label(self, task_id):
        if task_id not in self.labels and self.next is not None:
            self.labels[task_id], self.next = self.next, None
        return self.labels.get(task_id, "?")


def status(state):
    if state["status"] == "terminal":
        return f"terminal:{state['outcome']['status']}"
    return state["status"]


class Host:
    """A Session with a registry-bound scheduler, as Pi's Harness."""

    def __init__(self, store, registry=None, sink=None):
        self.store = store
        self.session = store.session(on_report=sink or self.report)
        self.registry = registry if registry is not None else Registry()
        self.log = []
        self.shapes = []
        self.errors = []
        self.session.observe_commits(CommitCallback(self.observe))
        source = AgentSource(self.registry)
        self.scheduler = TaskScheduler(self.session, [], agent=source)
        self.scheduler.open()

    def observe(self, publication):
        for change in publication.changes:
            tree = getattr(change, "to_tree", lambda: {})()
            if tree.get("type") != "task":
                continue
            row = tree["value"]
            self.log.append(
                f"commit {self.store.label(row['id'])} {status(row['state'])}"
            )

    def report(self, report):
        error, extension, kind = report.error, report.extension, report.kind
        if kind not in ("migration_failed", "task_outdated"):
            return  # Pi's capture records these two kinds
        self.errors.append(error)
        if kind == "migration_failed":
            reason = None
            task = {
                "id": self.store.label(report.task.id),
                "kind": report.task.kind,
                "conversation": "root",
            }
        else:
            assert kind == "task_outdated" and type(error) is TaskOutdated, report
            reason, task = report.reason, None
        self.log.append(f"report {kind} {task['id']}" if task else f"report {kind}")
        self.shapes.append(
            {
                "kind": kind,
                "task": task,
                "extension": extension,
                "reason": reason,
                "message": str(error),
                "thrown": error in THROWN,
            }
        )

    def create(self, name, version, label):
        def write(tx):
            conversation = tx.create_conversation({"kind": "ownerless"}).id
            return tx.create_task(
                versioned(name, version),
                None,
                ownership={"kind": "conversation"},
                conversation_id=conversation,
            )

        self.store.next = label
        task_id = self.session.commit(write)
        assert self.store.label(task_id) == label
        return task_id

    def state(self, task_id):
        row = self.session.commit(lambda tx: tx.task(task_id)).to_tree()
        return {"version": row["version"], "status": status(row["state"])}

    def settle(self):
        """Wait until the scheduler has nothing it can run."""
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            if (
                not self.scheduler.wake()["active"]
                and self.scheduler._quiescent.is_set()
            ):
                time.sleep(0.05)
                if not self.scheduler.wake()["active"]:
                    return
            time.sleep(0.01)
        raise AssertionError("scheduler did not settle")

    def wait(self, task_id):
        async def run():
            return await asyncio.wait_for(self.scheduler.await_task(task_id), TIMEOUT)

        asyncio.run(run())

    def abort(self, task_id):
        return asyncio.run(self.scheduler.aabort_task(task_id))

    def close(self):
        self.session.close(timeout=5)


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path, monkeypatch):
    return Store(request.param, tmp_path, monkeypatch)


THROWN = []


def versioned(name, version, migrate=None):
    async def run(record, runtime, context):
        await runtime.commit(
            lambda tx, current: {
                "status": "terminal",
                "outcome": {"status": "completed", "result": f"{name}@{version}"},
            }
        )

    async def abort(record, runtime, context):
        await runtime.commit(
            lambda tx, current: {
                "status": "terminal",
                "outcome": {"status": "aborted", "reason": name},
            }
        )

    return define_task(
        name, version, lambda _: {"phase": "run"}, {"run": run}, abort, migrate=migrate
    )


def failing(name, counter):
    def migrate(input, checkpoint, from_version):
        counter[0] += 1
        error = RuntimeError(f"cannot migrate {name}")
        THROWN.append(error)
        raise error

    return versioned(name, 2, migrate)


def install(registry, task, extension):
    registry.install(Extension(extension, tasks=(task,)))


def test_a_failed_migration_is_reported_before_the_reservation_commit(store):
    """One pass: the report precedes the commit reserving the runnable task;
    a later pass and an unrelated install do not report again; a reopened
    process tries and reports again."""
    host = Host(store)
    a = host.create("test.a", 1, "a")
    b = host.create("test.b", 1, "b")
    host.close()

    counter = [0]
    failing_a = failing("test.a", counter)
    registry = Registry()
    install(registry, failing_a, "jobs")
    install(registry, versioned("test.b", 1), "other")
    host = Host(store, registry)
    host.scheduler.resume()
    host.wait(b)
    until(lambda: counter[0] == 1, "migration tried")
    install(registry, versioned("test.unrelated", 1), "unrelated")
    host.settle()
    c = host.create("test.b", 1, "c")
    host.wait(c)
    host.settle()
    first = {
        "log": host.log,
        "reports": host.shapes,
        "migrations": counter[0],
        "a": host.state(a),
    }
    host.close()

    registry = Registry()
    install(registry, failing_a, "jobs")
    host = Host(store, registry)
    host.scheduler.resume()
    until(lambda: counter[0] == 2, "migration tried again")
    host.settle()
    reopened = {
        "log": host.log,
        "reports": host.shapes,
        "migrations": counter[0],
        "a": host.state(a),
    }
    host.close()
    assert {"first": first, "reopened": reopened} == expected("reservation")


def test_a_definition_without_migrate_is_reported_once_per_definition(store):
    host = Host(store)
    d = host.create("test.d", 1, "d")
    host.close()

    registry = Registry()
    install(registry, versioned("test.d", 2), "jobs")
    host = Host(store, registry)
    host.scheduler.resume()
    until(lambda: len(host.shapes) == 1, "reported")
    install(registry, versioned("test.unrelated", 1), "unrelated")
    host.settle()
    once = {"log": list(host.log), "reports": list(host.shapes)}
    registry.uninstall("jobs")
    install(registry, versioned("test.d", 2), "jobs2")
    until(lambda: len(host.shapes) == 2, "reported again")
    host.settle()
    replaced = {"log": host.log, "reports": host.shapes, "d": host.state(d)}
    host.close()
    assert {"once": once, "replaced": replaced} == expected("missingMigrate")


def test_an_abort_reports_the_failed_migration_before_the_orphan_commit(store):
    host = Host(store)
    e = host.create("test.e", 1, "e")
    host.close()

    counter = [0]
    registry = Registry()
    install(registry, failing("test.e", counter), "jobs")
    host = Host(store, registry)
    mark = host.abort(e)
    result = {
        "mark": mark,
        "log": host.log,
        "reports": host.shapes,
        "migrations": counter[0],
        "e": host.state(e),
    }
    host.close()
    assert result == expected("abortOrphans")


def test_the_report_keeps_the_cause_and_a_failing_sink_changes_nothing(store):
    """Native: the cause is the raised error without its traceback; a sink
    that raises or calls the Session from the line neither fails nor blocks
    the scheduler, and the task stays blocked."""
    host = Host(store)
    a = host.create("test.a", 1, "a")
    b = host.create("test.b", 1, "b")
    host.close()

    calls = []

    def sink(report):
        calls.append(report)
        if len(calls) == 1:
            host.session.commit(lambda tx: None)  # re-entry from the line
        raise RuntimeError("sink failed")

    counter = [0]
    registry = Registry()
    install(registry, failing("test.a", counter), "jobs")
    install(registry, versioned("test.b", 1), "other")
    host = Host(store, registry, sink=sink)
    host.scheduler.resume()
    host.wait(b)
    host.settle()
    [report] = calls
    assert report.kind == "migration_failed" and report.extension == "jobs"
    assert (report.task.id, report.task.kind) == (a, "test.a")
    # Pi reports the error migrate raised itself, its traceback detached.
    assert report.error is THROWN[-1] and report.error.__traceback__ is None
    assert str(report.error) == "cannot migrate test.a"
    assert host.scheduler.inspect_task(a).reason == "migration_failed"
    assert host.state(a) == {"version": 1, "status": "pending"}
    host.close()
