"""Pi 1.5 blocked tasks, reinstall and orphaning on the native scheduler.

The Pi capture in ``tests/fixtures/durable/definition-reinstall.expected.json``
comes from ``scripts/durable_reference/cases/definition-reinstall.mts`` on
Node SQLite (harness-blocked and harness-tasks-recovery "blocked tasks").
Each scenario runs on Memory and SQLite. Where Pi closes and reopens, a fresh
Session opens the same store: SQLite reopens its file, Memory keeps its last
committed image.

Pi's task graph names why a task is blocked; so does native's (DE28e), and
``view`` reads it from a graph observer. The inspection reason, which
``BLOCKED`` maps onto Pi's vocabulary (a reason that is not a blocked
definition, an abort mark, is no block), must agree with it.

Pi's reports are compared by kind: native reports ``MigrationFailed`` to the
scheduler's ``AgentSource.report``.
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
    MigrationFailed,
    TaskOutdated,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/definition-reinstall.expected.json"
)
TIMEOUT = 10
BLOCKED = {
    "definition_missing": "missing_task",
    "stored_version_newer": "task_too_old",
    "migration_failed": "migration_failed",
}


def expected(name):
    return json.loads(FIXTURE.read_text())[name]


def until(check, what):
    deadline = time.monotonic() + TIMEOUT
    while not check():
        assert time.monotonic() < deadline, what
        time.sleep(0.01)


class Store:
    def __init__(self, backend, tmp_path, monkeypatch):
        self.backend, self.path = backend, str(tmp_path / "reinstall.sqlite")
        self.memory = MemoryStorage()
        monkeypatch.setattr(self.memory, "close", lambda: None)
        self.opened = 0

    def session(self):
        if self.backend == "memory":
            storage = self.memory
        else:
            mode = "open" if self.opened else "create"
            storage = open_sqlite_storage(self.path, mode=mode)
        self.opened += 1
        return Session(storage)


class Latest:
    """A task graph observer keeping the newest revision."""

    def __init__(self):
        self.value = None

    def advance(self, call, context):
        self.value = call.value

    def end(self, end):
        pass


class Host:
    """A Session with a registry-bound scheduler, as Pi's Harness."""

    def __init__(self, store, registry=None):
        self.session = store.session()
        self.registry = registry if registry is not None else Registry()
        self.reports = []
        self.wakes = []
        source = AgentSource(
            self.registry, report=lambda e, ext: self.reports.append((e, ext))
        )
        self.scheduler = TaskScheduler(
            self.session, [], agent=source, on_wake=self.wakes.append
        )
        self.scheduler.open()
        self.graph = Latest()
        self.graph.value = self.scheduler.observe_task_graph(self.graph).value

    def create(self, definition):
        def write(tx):
            conversation = tx.create_conversation({"kind": "ownerless"}).id
            return tx.create_task(
                definition,
                None,
                ownership={"kind": "conversation"},
                conversation_id=conversation,
            )

        return self.session.commit(write)

    def blocked(self, task_id):
        inspection = self.scheduler.inspect_task(task_id)
        return BLOCKED.get(inspection.reason) if inspection else None

    def graph_blocked(self, task_id):
        """The graph's reason once a queued blocked refresh has run."""
        graph = self.scheduler._task_graph
        until(lambda: not graph._refresh_queued, "a blocked refresh")
        self.session.read_on_line(lambda: None)
        node = self.graph.value.tasks.get(str(task_id))
        return None if node is None else node.blocked

    def view(self, task_id):
        blocked = self.graph_blocked(task_id)
        assert blocked == self.blocked(task_id)
        row = next(
            r.to_tree()
            for r in self.scheduler.inspect()
            if r.to_tree()["id"] == task_id
        )
        return {
            "version": row["version"],
            "state": row["state"],
            "abortRequested": row["abortRequested"],
            "blocked": blocked,
        }

    def wake(self):
        return {"active": self.scheduler.wake()["active"]}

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

    def report_kinds(self):
        kinds = {MigrationFailed: "migration_failed", TaskOutdated: "task_outdated"}
        return [kinds.get(type(e), type(e).__name__) for e, _ in self.reports]

    def close(self):
        self.session.close(timeout=5)


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path, monkeypatch):
    return Store(request.param, tmp_path, monkeypatch)


def versioned(name, version, result, aborts, migrate=None):
    async def run(record, runtime, context):
        await runtime.commit(
            lambda tx, current: {
                "status": "terminal",
                "outcome": {"status": "completed", "result": result},
            }
        )

    async def abort(record, runtime, context):
        aborts.append(f"{result}:abort")
        await runtime.commit(
            lambda tx, current: {
                "status": "terminal",
                "outcome": {"status": "aborted", "reason": result},
            }
        )

    return define_task(
        name, version, lambda _: {"phase": "run"}, {"run": run}, abort, migrate=migrate
    )


def test_a_task_without_a_definition_runs_once_installed_across_reopen(store):
    missing = versioned("test.missing", 1, "v1", [])
    host = Host(store)
    first = host.create(missing)
    host.scheduler.resume()
    host.settle()
    before = {"task": host.view(first), "wake": host.wake()}
    host.close()

    host = Host(store)
    host.scheduler.resume()
    host.settle()
    reopened = {"task": host.view(first), "wake": host.wake()}
    host.registry.install(Extension("late", tasks=(missing,)))
    host.wait(first)
    assert any(wake["active"] for wake in host.wakes)
    installed = {"task": host.view(first)}

    host.registry.uninstall("late")
    second = host.create(missing)
    host.settle()
    uninstalled = {"task": host.view(second)}
    host.registry.install(Extension("late", tasks=(missing,)))
    host.wait(second)
    reinstalled = {"task": host.view(second), "reports": host.report_kinds()}
    host.close()
    assert {
        "before": before,
        "reopened": reopened,
        "installed": installed,
        "uninstalled": uninstalled,
        "reinstalled": reinstalled,
    } == expected("reinstallAcrossReopen")


def test_a_record_newer_than_its_definition_waits_for_a_fitting_one(store):
    registry = Registry()
    registry.install(
        Extension("jobs", tasks=(versioned("test.versioned", 1, "old", []),))
    )
    host = Host(store, registry)
    task_id = host.create(versioned("test.versioned", 2, "new", []))
    host.scheduler.resume()
    host.settle()
    waiting = host.view(task_id)
    registry.install(
        Extension("jobs", tasks=(versioned("test.versioned", 2, "new", []),))
    )
    host.wait(task_id)
    done = {"task": host.view(task_id), "reports": host.report_kinds()}
    host.close()
    assert {"waiting": waiting, "done": done} == expected("newerRecordWaits")


def test_a_failed_migration_is_tried_again_by_a_new_process_only(store):
    host = Host(store)
    task_id = host.create(versioned("test.versioned", 1, "v1", []))
    host.close()

    failures = []

    def failing_migrate(*_):
        failures.append(1)
        raise ValueError("cannot migrate")

    failing = versioned("test.versioned", 2, "v2", [], migrate=failing_migrate)
    registry = Registry()
    registry.install(Extension("jobs", tasks=(failing,)))
    host = Host(store, registry)
    host.scheduler.resume()
    until(lambda: host.blocked(task_id) == "migration_failed", "migration not failed")
    registry.install(
        Extension("other", tasks=(versioned("test.other", 1, "other", []),))
    )
    host.settle()
    failed = {
        "task": host.view(task_id),
        "failures": len(failures),
        "reports": host.report_kinds(),
    }
    host.close()

    registry = Registry()
    registry.install(Extension("jobs", tasks=(failing,)))
    host = Host(store, registry)
    host.scheduler.resume()
    until(
        lambda: len(failures) == 2 and host.blocked(task_id) == "migration_failed",
        "the new process did not try its definition",
    )
    next_process = {
        "task": host.view(task_id),
        "failures": len(failures),
        "reports": host.report_kinds(),
    }
    migrations = []

    def migrate(input, checkpoint, from_version):
        migrations.append(from_version)
        return {"input": None, "checkpoint": checkpoint}

    registry.install(
        Extension("jobs", tasks=(versioned("test.versioned", 2, "v2", [], migrate),))
    )
    host.wait(task_id)
    fixed = {
        "task": host.view(task_id),
        "migrations": migrations,
        "failures": len(failures),
    }
    host.close()

    assert {"failed": failed, "nextProcess": next_process, "fixed": fixed} == expected(
        "failedMigrationAcrossProcesses"
    )


def test_an_abort_mark_orphans_without_a_definition_and_aborts_with_one(store):
    aborts = []
    kept = versioned("test.kept", 1, "kept", aborts)
    gone = versioned("test.gone", 1, "gone", aborts)
    registry = Registry()
    registry.install(Extension("kept", tasks=(kept,)))
    host = Host(store, registry)
    blocked_id = host.create(gone)
    kept_id = host.create(kept)
    marks = {"blocked": host.abort(blocked_id), "kept": host.abort(kept_id)}
    at_mark = {"blocked": host.view(blocked_id), "kept": host.view(kept_id)}
    host.scheduler.resume()
    host.wait(kept_id)
    settled = {
        "blocked": host.view(blocked_id),
        "kept": host.view(kept_id),
        "aborts": list(aborts),
    }

    reached = []

    async def hang(record, runtime, context):
        reached.append(1)
        await runtime.signal.wait()

    async def must_not_abort(record, runtime, context):
        aborts.append("vanishing:abort")

    vanishing = define_task(
        "test.vanishing", 1, lambda _: {"phase": "run"}, {"run": hang}, must_not_abort
    )
    registry.install(Extension("vanishing", tasks=(vanishing,)))
    running_id = host.create(vanishing)
    until(lambda: reached, "the vanishing task did not start")
    registry.uninstall("vanishing")
    running_mark = host.abort(running_id)
    host.wait(running_id)
    running = {
        "mark": running_mark,
        "task": host.view(running_id),
        "aborts": list(aborts),
    }
    host.close()
    assert {
        "marks": marks,
        "atMark": at_mark,
        "settled": settled,
        "running": running,
    } == expected("orphanOrAbort")


def test_marks_across_reopen_orphan_the_removed_task_and_abort_the_kept_one(store):
    aborts = []
    removed = versioned("test.removed", 1, "removed", aborts)
    kept = versioned("test.kept", 1, "kept", aborts)
    registry = Registry()
    registry.install(Extension("removed", tasks=(removed,)))
    registry.install(Extension("kept", tasks=(kept,)))
    host = Host(store, registry)
    orphan_id = host.create(removed)
    handler_id = host.create(kept)
    host.abort(orphan_id)
    host.abort(handler_id)
    host.close()

    following = Registry()
    following.install(Extension("kept", tasks=(kept,)))
    host = Host(store, following)
    reopened = {"orphan": host.view(orphan_id), "handler": host.view(handler_id)}
    host.scheduler.resume()
    host.wait(orphan_id)
    host.wait(handler_id)
    settled = {
        "orphan": host.view(orphan_id),
        "handler": host.view(handler_id),
        "aborts": list(aborts),
        "reports": host.report_kinds(),
    }
    host.close()
    assert {"reopened": reopened, "settled": settled} == expected("marksAcrossReopen")
