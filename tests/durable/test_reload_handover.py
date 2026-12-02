"""Pi 1.5 definition handover and document reload on the native scheduler.

The Pi capture in ``tests/fixtures/durable/reload-handover.expected.json``
comes from ``scripts/durable_reference/cases/reload-handover.mts`` on Node
SQLite (harness-tasks-recovery "definition handover" and the DE23c document
migration). Each scenario runs on Memory and SQLite. Where Pi closes and
reopens, a fresh Session opens the same store: SQLite reopens its file,
Memory keeps its last committed image.

Declared difference: Pi reports a failed handover migration to the host
(``migration_failed``); native reports nothing and shows the failure as the
task's inspection reason.
"""

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.scheduler_registry import TaskOutdated
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/reload-handover.expected.json"
)
TIMEOUT = 10


def expected(name):
    return json.loads(FIXTURE.read_text())[name]


def completed(result):
    return {"status": "terminal", "outcome": {"status": "completed", "result": result}}


def until(check, what):
    deadline = time.monotonic() + TIMEOUT
    while not check():
        assert time.monotonic() < deadline, what
        time.sleep(0.01)


class Store:
    """One store reopened by successive Session owners."""

    def __init__(self, backend, tmp_path, monkeypatch):
        self.backend, self.path = backend, str(tmp_path / "reload.sqlite")
        self.memory = MemoryStorage()
        # Replacement owners over the retained last committed Memory image.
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


class Host:
    """A Session with a registry-bound scheduler, as Pi's Harness."""

    def __init__(self, store, registry):
        self.session = store.session()
        self.registry = registry
        self.reports = []
        source = AgentSource(
            registry, report=lambda e, ext: self.reports.append((e, ext))
        )
        self.scheduler = TaskScheduler(self.session, [], agent=source)
        self.scheduler.open()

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

    def record(self, task_id):
        row = next(
            r.to_tree()
            for r in self.scheduler.inspect()
            if r.to_tree()["id"] == task_id
        )
        return {
            "version": row["version"],
            "state": row["state"],
            "restarts": row.get("restarts"),
        }

    def wait(self, task_id):
        async def run():
            return await asyncio.wait_for(self.scheduler.await_task(task_id), TIMEOUT)

        asyncio.run(run())

    def report_rows(self):
        assert all(type(e) is TaskOutdated for e, _ in self.reports)
        return [
            {"kind": "task_outdated", "reason": e.reason, "extension": ext}
            for e, ext in self.reports
        ]

    def finish(self, task_id, log):
        self.wait(task_id)
        result = {
            "log": list(log),
            "record": self.record(task_id),
            "reports": self.report_rows(),
        }
        self.session.close(timeout=5)
        return result


async def no_abort(*_):
    raise AssertionError("This comparison does not abort")


def handover_task(label, version, log, gates=None, migrate=None):
    """Pi's ``handoverTask``: phases a, b advance; c completes with ``label``."""
    gates = gates or {}

    def advance(phase, following):
        async def run(record, runtime, context):
            log.append(f"{label}:{phase} start")
            gate = gates.get(phase)
            if gate is not None:
                await asyncio.to_thread(gate.wait, TIMEOUT)
            await runtime.commit(
                lambda tx, current: {
                    "status": "running",
                    "checkpoint": {"phase": following},
                }
            )
            log.append(f"{label}:{phase} end")

        return run

    async def c(record, runtime, context):
        log.append(f"{label}:c")
        await runtime.commit(lambda tx, current: completed(label))

    return define_task(
        "test.handover",
        version,
        lambda _: {"phase": "a"},
        {"a": advance("a", "b"), "b": advance("b", "c"), "c": c},
        no_abort,
        migrate=migrate,
    )


def start(store, log, gates, version=1):
    registry = Registry()
    registry.install(
        Extension("jobs", tasks=(handover_task("old", version, log, gates),))
    )
    host = Host(store, registry)
    task_id = host.create(handover_task("old", version, log))
    host.scheduler.resume()
    until(lambda: len(log) == 1, "phase a did not start")
    return host, task_id


def same_version(store):
    log, gate = [], threading.Event()
    host, task_id = start(store, log, {"a": gate})
    host.registry.install(Extension("jobs", tasks=(handover_task("new", 1, log),)))
    gate.set()
    return host.finish(task_id, log)


def newer_with_migration(store):
    log, migrations, gate = [], [], threading.Event()
    host, task_id = start(store, log, {"a": gate})

    def migrate(input, checkpoint, from_version):
        migrations.append(
            {"input": input, "checkpoint": checkpoint, "fromVersion": from_version}
        )
        return {"input": None, "checkpoint": {"phase": "c"}}

    host.registry.install(
        Extension("jobs", tasks=(handover_task("v2", 2, log, migrate=migrate),))
    )
    gate.set()
    return {**host.finish(task_id, log), "migrations": migrations}


def kept_old(store):
    log, gate_a, gate_b = [], threading.Event(), threading.Event()
    host, task_id = start(store, log, {"a": gate_a, "b": gate_b})
    host.registry.uninstall("jobs")
    gate_a.set()
    until(lambda: "old:b start" in log, "phase b did not start")
    host.registry.install(
        Extension("jobs", tasks=(handover_task("unmigratable", 2, log),))
    )
    gate_b.set()
    return host.finish(task_id, log)


def too_old(store):
    log, gate = [], threading.Event()
    host, task_id = start(store, log, {"a": gate}, version=2)
    host.registry.install(Extension("jobs", tasks=(handover_task("older", 1, log),)))
    gate.set()
    return host.finish(task_id, log)


def broken_then_reopened(store):
    log, gate, failures = [], threading.Event(), []

    def broken(*_):
        failures.append(1)
        raise ValueError("broken migration")

    host, task_id = start(store, log, {"a": gate})
    host.registry.install(
        Extension("jobs", tasks=(handover_task("broken", 2, log, migrate=broken),))
    )
    gate.set()

    def failed():
        inspection = host.scheduler.inspect_task(task_id)
        return inspection is not None and inspection.reason == "migration_failed"

    until(failed, "the handover migration did not fail")
    blocked = {
        "log": list(log),
        "record": host.record(task_id),
        "reports": host.report_rows(),
        "failures": len(failures),
    }
    host.session.close(timeout=5)

    migrations = []

    def migrate(input, checkpoint, from_version):
        migrations.append(
            {"input": input, "checkpoint": checkpoint, "fromVersion": from_version}
        )
        return {"input": None, "checkpoint": checkpoint}

    fixed = Registry()
    fixed.install(
        Extension("jobs", tasks=(handover_task("fixed", 2, log, migrate=migrate),))
    )
    reopened = Host(store, fixed)
    before_resume = reopened.record(task_id)
    reopened.scheduler.resume()
    done = reopened.finish(task_id, log)
    return {
        "blocked": blocked,
        "beforeResume": before_resume,
        "done": done,
        "migrations": migrations,
        "failures": len(failures),
    }


def memo_across_handover(store):
    log, gate, reached = [], threading.Event(), threading.Event()

    def memo_task(label):
        async def a(record, runtime, context):
            await runtime.memo("picked", label)
            reached.set()
            await asyncio.to_thread(gate.wait, TIMEOUT)
            await runtime.commit(
                lambda tx, current: {"status": "running", "checkpoint": {"phase": "b"}}
            )

        async def b(record, runtime, context):
            picked = await runtime.memo("picked", label)
            log.append(f"{label}:b {picked}")
            await runtime.commit(lambda tx, current: completed(picked))

        return define_task(
            "test.handover-memo",
            1,
            lambda _: {"phase": "a"},
            {"a": a, "b": b},
            no_abort,
        )

    registry = Registry()
    registry.install(Extension("memo", tasks=(memo_task("old"),)))
    host = Host(store, registry)
    task_id = host.create(memo_task("old"))
    host.scheduler.resume()
    assert reached.wait(TIMEOUT)
    registry.install(Extension("memo", tasks=(memo_task("new"),)))
    gate.set()
    return host.finish(task_id, log)


def document_reload(store):
    v1 = define_doc(
        "reload.counter",
        1,
        "session",
        lambda: {"count": 4},
        checkpoint_when=lambda *_: False,
    )
    calls = []

    def migrate(value, from_version):
        calls.append(
            {"value": json.loads(json.dumps(value)), "fromVersion": from_version}
        )
        return {"count": value["count"] + 10, "labels": ["migrated"]}

    v3 = define_doc(
        "reload.counter",
        3,
        "session",
        lambda: {"count": 0, "labels": []},
        checkpoint_when=lambda *_: False,
        migrate=migrate,
    )
    stages = {}

    def step(name, run):
        session = store.session()
        try:
            stages[name] = run(session)
        finally:
            session.close(timeout=5)

    def read(session, token):
        return session.snapshot(token).value.thaw()

    def refusal(session, token):
        try:
            session.snapshot(token)
        except RuntimeError as error:
            return str(error)
        return None

    def stored(session):
        session.commit(lambda tx: tx.doc(v1).__setitem__("count", 4))
        return read(session, v1)

    def first_write(session):
        session.commit(lambda tx: tx.doc(v3))
        return {"v3": read(session, v3), "calls": len(calls)}

    step("stored", stored)
    step("migratedRead", lambda s: {"v3": read(s, v3), "calls": list(calls)})
    step("olderAfterRead", lambda s: {"v1": read(s, v1)})
    step("firstWrite", first_write)
    step(
        "afterBase",
        lambda s: {"v3": read(s, v3), "calls": len(calls), "v1Refused": refusal(s, v1)},
    )
    return stages


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path, monkeypatch):
    return Store(request.param, tmp_path, monkeypatch)


@pytest.mark.parametrize(
    ("name", "scenario"),
    [
        ("sameVersion", same_version),
        ("newerWithMigration", newer_with_migration),
        ("keptOld", kept_old),
        ("tooOld", too_old),
        ("memoAcrossHandover", memo_across_handover),
        ("documentReload", document_reload),
    ],
)
def test_matches_pi(store, name, scenario):
    assert scenario(store) == expected(name)


def test_a_failed_handover_migration_blocks_until_a_fixed_reinstall_after_reopen(store):
    pi = expected("brokenThenReopened")
    native = broken_then_reopened(store)
    # Declared difference: Pi reports the failed migration, native only
    # shows it in inspection (checked by ``broken_then_reopened``).
    assert [r["kind"] for r in pi["blocked"]["reports"]] == ["migration_failed"]
    assert native["blocked"]["reports"] == []
    pi["blocked"]["reports"] = []
    assert native == pi
