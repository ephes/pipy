"""DE23a: the scheduler runs the registry's extension tasks.

A registry publication wakes the scheduler: a task whose definition is
missing blocks and runs once its extension is installed. A run keeps the
definition it was reserved with for its phase; after durable progress it
hands over to a replacement that can take it (the same version, or a newer
one with a migration) and keeps running under the old one otherwise,
reported once. A failed migration is retried only for a changed
definition. The old definition is released once the run that used it is
joined.
"""

import asyncio
import gc
import threading
import time
import weakref

import pytest
from test_task_runtime import create

from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskOutdated, TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

TIMEOUT = 10


async def no_abort(*_args):
    raise AssertionError("This fixture does not abort")


class Rig:
    def __init__(self, kind, tmp_path):
        self.kind = kind
        self.path = str(tmp_path / "reload.sqlite")
        self.session = self._open("create")
        self.registry = Registry()
        self.reports = []
        self.source = AgentSource(
            self.registry, report=lambda error, ext: self.reports.append((error, ext))
        )
        self.scheduler = None

    def _open(self, mode):
        storage = (
            MemoryStorage()
            if self.kind == "memory"
            else open_sqlite_storage(self.path, mode=mode)
        )
        return Session(storage)

    def own(self):
        self.scheduler = TaskScheduler(self.session, [], agent=self.source)
        self.scheduler.open()
        return self.scheduler

    def reopen(self):
        assert self.kind == "sqlite"
        self.session.close(timeout=5)
        self.session = self._open("open")
        self.registry = Registry()
        self.source = AgentSource(
            self.registry, report=lambda error, ext: self.reports.append((error, ext))
        )
        return self.own()

    def row(self, task_id):
        return next(
            r.to_tree()
            for r in self.scheduler.inspect()
            if r.to_tree()["id"] == task_id
        )

    def finished(self, task_id):
        async def wait():
            return await asyncio.wait_for(self.scheduler.await_task(task_id), TIMEOUT)

        return asyncio.run(wait()).to_tree()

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

    def close(self):
        self.session.close(timeout=5)


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def job(name="app.job", version=1, log=None, tag="v1", migrate=None, phases=("a",)):
    """A task that walks ``phases`` in order and completes, logging each."""

    def step(phase, following):
        async def run(record, runtime, context):
            if log is not None:
                log.append((tag, phase))
            if following is None:
                await runtime.commit(
                    lambda tx, current: {
                        "status": "terminal",
                        "outcome": {"status": "completed", "result": tag},
                    }
                )
            else:
                await runtime.commit(
                    lambda tx, current: {
                        "status": "running",
                        "checkpoint": {"phase": following},
                    }
                )

        return run

    handlers = {
        phase: step(phase, phases[at + 1] if at + 1 < len(phases) else None)
        for at, phase in enumerate(phases)
    }
    return define_task(
        name,
        version,
        lambda _: {"phase": phases[0]},
        handlers,
        no_abort,
        migrate=migrate,
    )


def test_a_missing_task_blocks_and_runs_once_installed(rig):
    log = []
    definition = job(log=log)
    task_id = create(rig.session, definition)
    scheduler = rig.own()
    scheduler.resume()
    rig.settle()
    assert log == []
    assert rig.row(task_id)["state"]["status"] == "pending"
    inspection = scheduler.inspect_task(task_id)
    assert inspection.reason == "definition_missing"
    extension = Extension("jobs", tasks=(definition,))
    rig.registry.install(extension)
    assert rig.finished(task_id)["state"]["outcome"]["result"] == "v1"
    assert log == [("v1", "a")]

    # Uninstalled, a new task blocks again; reinstalling unblocks it.
    rig.registry.uninstall("jobs")
    second = create(rig.session, definition)
    rig.settle()
    assert rig.row(second)["state"]["status"] == "pending"
    assert scheduler.inspect_task(second).reason == "definition_missing"
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    assert rig.finished(second)["state"]["outcome"]["result"] == "v1"
    assert log == [("v1", "a"), ("v1", "a")]


def test_a_blocked_task_runs_after_reopen_once_installed(tmp_path):
    rig = Rig("sqlite", tmp_path)
    try:
        log = []
        definition = job(log=log)
        task_id = create(rig.session, definition)
        rig.own().resume()
        rig.settle()
        scheduler = rig.reopen()
        scheduler.resume()
        rig.settle()
        assert log == []
        rig.registry.install(Extension("jobs", tasks=(job(log=log, tag="v2"),)))
        assert rig.finished(task_id)["state"]["outcome"]["result"] == "v2"
        assert log == [("v2", "a")]
    finally:
        rig.close()


class Gate:
    """Holds a phase until released; tells the test when it started."""

    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()

    async def hold(self):
        self.started.set()
        await asyncio.to_thread(self.release.wait, TIMEOUT)


def gated(log, gate, tag="v1", name="app.job", version=1, migrate=None):
    """Phases a, b, c; phase a waits on ``gate``."""
    inner = job(name, version, log, tag, migrate, phases=("a", "b", "c"))

    async def a(record, runtime, context):
        await gate.hold()
        await inner.phases["a"](record, runtime, context)

    return define_task(
        name,
        version,
        inner.initial,
        {**inner.phases, "a": a},
        no_abort,
        migrate=migrate,
    )


def reload_during_a(rig, replacement):
    """Run ``app.job`` v1, replacing the registry's definition while phase
    ``a`` runs; returns the finished row."""
    log, gate = [], Gate()
    definition = gated(log, gate)
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    task_id = create(rig.session, definition)
    rig.own().resume()
    assert gate.started.wait(TIMEOUT)
    replacement(log)
    gate.release.set()
    return log, rig.finished(task_id)


def test_a_reload_during_a_long_phase_hands_over_at_the_next_phase(rig):
    def replace(log):
        rig.registry.install(
            Extension("jobs", tasks=(job(log=log, tag="v2", phases=("a", "b", "c")),))
        )

    log, row = reload_during_a(rig, replace)
    # The running phase finished on the code it started with; the next phases
    # ran in order on the replacement.
    assert log == [("v1", "a"), ("v2", "b"), ("v2", "c")]
    assert row["state"]["outcome"]["result"] == "v2"
    assert row["version"] == 1
    assert rig.reports == []


def test_a_newer_replacement_migrates_at_the_handover(rig):
    migrations = []

    def migrate(input, checkpoint, version):
        migrations.append((checkpoint, version))
        return {"input": input, "checkpoint": checkpoint}

    def replace(log):
        newer = job(
            version=2, log=log, tag="v2", migrate=migrate, phases=("a", "b", "c")
        )
        rig.registry.install(Extension("jobs", tasks=(newer,)))

    log, row = reload_during_a(rig, replace)
    assert log == [("v1", "a"), ("v2", "b"), ("v2", "c")]
    assert migrations == [({"phase": "b"}, 1)]
    assert row["version"] == 2


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("uninstall", "missing_task"),
        ("older", "task_too_old"),
        ("no migration", "migration_failed"),
    ],
)
def test_a_replacement_that_cannot_take_the_task_leaves_it_running(rig, change, reason):
    def replace(log):
        if change == "uninstall":
            rig.registry.uninstall("jobs")
            return
        version, migrate = (0, None) if change == "older" else (2, None)
        other = job(
            version=version, log=log, tag="v2", migrate=migrate, phases=("a", "b", "c")
        )
        rig.registry.install(Extension("jobs", tasks=(other,)))

    log, row = reload_during_a(rig, replace)
    assert log == [("v1", "a"), ("v1", "b"), ("v1", "c")]
    assert row["state"]["outcome"]["result"] == "v1"
    # Reported once for the replacement, not at every phase.
    assert [(type(e), e.reason, ext) for e, ext in rig.reports] == [
        (TaskOutdated, reason, "jobs")
    ]


def test_a_failed_migration_is_retried_only_for_a_changed_definition(rig):
    calls = []

    def failing(input, checkpoint, version):
        calls.append(version)
        raise ValueError("cannot migrate")

    stored = job(version=1)
    task_id = create(rig.session, stored)
    newer = job(version=2, migrate=failing)
    rig.registry.install(Extension("jobs", tasks=(newer,)))
    scheduler = rig.own()
    scheduler.resume()
    rig.settle()
    assert calls == [1]
    assert scheduler.inspect_task(task_id).reason == "migration_failed"

    # The same definition, reinstalled (also after an uninstall) or kept
    # while another extension changes, is not migrated again.
    rig.registry.install(Extension("jobs", tasks=(newer,)))
    rig.registry.install(Extension("other"))
    rig.settle()
    rig.registry.uninstall("jobs")
    rig.settle()
    rig.registry.install(Extension("jobs", tasks=(newer,)))
    rig.settle()
    assert calls == [1]
    assert rig.row(task_id)["state"]["status"] == "pending"

    # A changed definition is.
    log = []
    fixed = job(
        version=2,
        log=log,
        tag="v2",
        migrate=lambda i, c, v: {"input": i, "checkpoint": c},
    )
    rig.registry.install(Extension("jobs", tasks=(fixed,)))
    row = rig.finished(task_id)
    assert row["state"]["outcome"]["result"] == "v2"
    assert row["version"] == 2
    assert log == [("v2", "a")]
    assert calls == [1]


def test_the_old_definition_is_released_after_its_run_is_joined(rig):
    log, gate = [], Gate()
    definition = gated(log, gate)
    old_phase = weakref.ref(definition.phases["a"])
    old = weakref.ref(definition.initial)
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    task_id = create(rig.session, definition)
    del definition
    rig.own().resume()
    assert gate.started.wait(TIMEOUT)
    rig.registry.install(
        Extension("jobs", tasks=(job(log=log, tag="v2", phases=("a", "b", "c")),))
    )
    gc.collect()
    # In flight, the run keeps the code it started with.
    assert old_phase() is not None
    gate.release.set()
    assert rig.finished(task_id)["state"]["outcome"]["result"] == "v2"
    rig.settle()
    gc.collect()
    assert old() is None and old_phase() is None


def test_an_agent_scheduler_takes_extension_tasks_only_from_its_registry(rig):
    with pytest.raises(ValueError, match="come from its registry"):
        TaskScheduler(rig.session, [job()], agent=rig.source)
    with pytest.raises(TypeError, match="AgentSource"):
        TaskScheduler(rig.session, [], agent=rig.registry)
    scheduler = rig.own()
    for call in (
        lambda: scheduler.install_definition(job()),
        lambda: scheduler.remove_definition("app.job"),
        lambda: asyncio.run(scheduler.ainstall_definition(job())),
        lambda: asyncio.run(scheduler.aremove_definition("app.job")),
    ):
        with pytest.raises(RuntimeError, match="come from its registry"):
            call()


def test_an_extension_task_must_be_a_task_definition():
    with pytest.raises(TypeError, match="Task definition"):
        Registry().install(Extension("x", tasks=(object(),)))
