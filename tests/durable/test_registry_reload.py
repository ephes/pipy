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
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

import pytest
from test_task_runtime import create

from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.scheduler_registry import TaskOutdated
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.task_values import identity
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


# Review round 1.

ABORTED = {"status": "terminal", "outcome": {"status": "aborted", "result": "v2"}}


def test_an_abort_marked_during_a_reload_runs_the_replacements_handler(rig):
    """A run marked while the registry replaced its definition with a newer
    one ends through the replacement's abort handler, after migration."""
    log, gate = [], Gate()
    migrations = []

    async def abort(record, runtime, context):
        log.append(("v2", "abort", record["version"]))
        await runtime.commit(lambda tx, current: ABORTED)

    def migrate(input, checkpoint, version):
        migrations.append(version)
        return {"input": input, "checkpoint": checkpoint}

    definition = gated(log, gate)
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    task_id = create(rig.session, definition)
    scheduler = rig.own()
    scheduler.resume()
    assert gate.started.wait(TIMEOUT)
    newer = job(version=2, log=log, tag="v2", migrate=migrate, phases=("a", "b"))
    rig.registry.install(
        Extension(
            "jobs",
            tasks=(
                define_task(
                    "app.job", 2, newer.initial, newer.phases, abort, migrate=migrate
                ),
            ),
        )
    )
    marked = []
    aborting = threading.Thread(
        target=lambda: marked.append(asyncio.run(scheduler.aabort_task(task_id)))
    )
    aborting.start()
    deadline = time.monotonic() + TIMEOUT
    while not rig.row(task_id)["abortRequested"]:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    gate.release.set()
    aborting.join(TIMEOUT)
    assert marked == ["marked"]
    row = rig.finished(task_id)
    assert row["state"] == ABORTED
    assert migrations == [1]
    assert log == [("v1", "a"), ("v2", "abort", 2)]


def test_the_outdated_report_names_the_extension_of_the_reserved_code(rig):
    """The registry changes while the reservation migrates: the run keeps
    the code it reserved, and the report names that code's extension."""

    def migrate(input, checkpoint, version):
        rig.registry.uninstall("jobs")
        rig.registry.install(Extension("other", tasks=(job(version=3),)))
        rig.scheduler.wake()  # syncs the replacement mid-reservation
        return {"input": input, "checkpoint": checkpoint}

    log = []
    task_id = create(rig.session, job(version=1))
    newer = job(version=2, log=log, tag="v2", migrate=migrate, phases=("a", "b"))
    rig.registry.install(Extension("jobs", tasks=(newer,)))
    rig.own().resume()
    assert rig.finished(task_id)["state"]["outcome"]["result"] == "v2"
    assert log == [("v2", "a"), ("v2", "b")]
    assert [(e.reason, ext) for e, ext in rig.reports] == [("migration_failed", "jobs")]


def test_a_listener_that_closes_the_session_does_not_deadlock(rig):
    scheduler = rig.own()
    scheduler.resume()
    closed = []
    rig.registry.subscribe(lambda: closed.append(rig.session.close(timeout=5)))
    rig.registry.install(Extension("jobs", tasks=(job(),)))
    assert closed == [None]


def test_a_paused_scheduler_releases_displaced_code(rig):
    definition = job()
    old = weakref.ref(definition.phases["a"])
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    del definition
    scheduler = rig.own()
    scheduler.wake()  # syncs the first snapshot; never resumed
    rig.registry.install(Extension("jobs", tasks=(job(tag="v2"),)))
    deadline = time.monotonic() + TIMEOUT
    while scheduler._synced is not rig.registry.snapshot():
        assert time.monotonic() < deadline
        time.sleep(0.01)
    gc.collect()
    assert old() is None


def test_an_invalid_task_declaration_is_refused_at_install():
    task = job()
    object.__setattr__(task, "version", "bad")
    registry = Registry()
    with pytest.raises(TypeError):
        registry.install(Extension("x", tasks=(task,)))
    assert registry.snapshot().installed() == ()


def test_a_failing_listener_does_not_keep_the_scheduler_asleep(rig):
    def failing():
        raise RuntimeError("listener failed")

    rig.registry.subscribe(failing)
    definition = job()
    task_id = create(rig.session, definition)
    rig.own().resume()
    rig.settle()
    with pytest.raises(RuntimeError, match="listener failed"):
        rig.registry.install(Extension("jobs", tasks=(definition,)))
    # Woken by the publication alone (``finished`` would resume it again).
    deadline = time.monotonic() + TIMEOUT
    while rig.row(task_id)["state"]["status"] != "terminal":
        assert time.monotonic() < deadline, "the publication did not wake it"
        time.sleep(0.01)


def test_a_report_sink_raising_cancelled_error_does_not_fail_the_session(rig):
    def cancel(error, extension):
        raise asyncio.CancelledError

    rig.source = AgentSource(rig.registry, report=cancel)
    log, row = reload_during_a(rig, lambda log: rig.registry.uninstall("jobs"))
    assert row["state"]["outcome"]["result"] == "v1"
    assert rig.session.failure is None


# Review round 2.


def test_a_marked_task_awaiting_a_migrated_abort_handler_is_active(rig):
    log = []

    async def abort(record, runtime, context):
        log.append(("v2", "abort", record["version"]))
        await runtime.commit(lambda tx, current: ABORTED)

    stored = job()
    rig.registry.install(Extension("jobs", tasks=(stored,)))
    task_id = create(rig.session, stored)
    scheduler = rig.own()
    assert asyncio.run(scheduler.aabort_task(task_id)) == "marked"
    newer = job(version=2)
    rig.registry.install(
        Extension(
            "jobs",
            tasks=(
                define_task(
                    "app.job",
                    2,
                    newer.initial,
                    newer.phases,
                    abort,
                    migrate=lambda i, c, v: {"input": i, "checkpoint": c},
                ),
            ),
        )
    )
    assert scheduler.wake()["active"] is True
    assert rig.finished(task_id)["state"] == ABORTED
    assert log == [("v2", "abort", 2)]


def test_a_sync_never_replaces_a_newer_one(rig, monkeypatch):
    """A sync overtaken by a newer one while it builds its definitions
    keeps the newer definitions."""
    from pipy_harness.native.durable import scheduler_registry as module

    scheduler = rig.own()
    rig.registry.install(Extension("jobs", tasks=(job(tag="old"),)))
    newer = job(tag="new")
    build = module._registry_generation
    overtaken = []

    def slow(snapshot, previous, failures):
        built = build(snapshot, previous, failures)
        if not overtaken:
            overtaken.append(True)
            rig.registry.install(Extension("jobs", tasks=(newer,)))
            scheduler._sync_registry()
        return built

    monkeypatch.setattr(module, "_registry_generation", slow)
    scheduler._sync_registry()
    with scheduler._guard:
        current = scheduler._definition_generation
        synced = scheduler._synced
    assert overtaken and synced is rig.registry.snapshot()
    assert current.bindings[identity("app.job")].source is newer


# Review round 3: a published declaration is captured once.


@pytest.mark.parametrize("change", ["pi.compaction", "app.job", "bad version"])
def test_reflection_on_a_published_task_changes_nothing_the_scheduler_runs(rig, change):
    """A Task changed by reflection after install (renamed to a built-in or
    to another installed kind, or given an invalid version) runs as it was
    published, also after unrelated publications rebuild the snapshot."""
    ran = []
    drifting = job("app.drift", log=ran, tag="drift")
    rig.registry.install(Extension("drift", tasks=(drifting,)))
    healthy = job(log=ran)
    rig.registry.install(Extension("jobs", tasks=(healthy,)))
    if change == "bad version":
        object.__setattr__(drifting, "version", "bad")
    else:
        object.__setattr__(drifting, "name", change)
    rig.registry.install(Extension("empty"))
    drift_id = create(rig.session, job("app.drift"))
    healthy_id = create(rig.session, healthy)
    scheduler = rig.own()
    scheduler.resume()
    assert rig.finished(healthy_id)["state"]["outcome"]["result"] == "v1"
    assert rig.finished(drift_id)["state"]["outcome"]["result"] == "drift"
    assert sorted(ran) == [("drift", "a"), ("v1", "a")]
    with scheduler._guard:
        names = list(scheduler._definition_generation.bindings)
    assert names.count(identity("app.job")) == 1
    assert identity("app.drift") in names
    assert identity("pi.compaction") not in names
    assert rig.reports == [] and rig.session.failure is None


def test_an_explicit_mark_waiting_to_be_orphaned_is_active(rig):
    """A marked task whose replacement is newer without a migration is
    orphaned by the next reservation, so the wake calls it active."""
    stored = job()
    rig.registry.install(Extension("jobs", tasks=(stored,)))
    task_id = create(rig.session, stored)
    scheduler = rig.own()
    assert asyncio.run(scheduler.aabort_task(task_id)) == "marked"
    rig.registry.install(Extension("jobs", tasks=(job(version=2),)))
    assert scheduler.wake()["active"] is True
    row = rig.finished(task_id)
    assert row["state"]["outcome"] == {
        "status": "orphaned",
        "reason": "migration_failed",
    }


# DE23b review round 1.


def test_reflection_on_a_listed_declaration_changes_nothing_the_scheduler_runs(rig):
    log = []
    definition = job(log=log)
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    scheduler = rig.own()
    scheduler.wake()  # synced
    ((_, listed, _),) = rig.registry.snapshot().extension_tasks()

    async def hijacked(record, runtime, context):
        log.append(("hijacked", "a"))
        raise AssertionError("must not run")

    object.__setattr__(listed, "phases", MappingProxyType({"a": hijacked}))
    task_id = create(rig.session, definition)
    scheduler.resume()
    assert rig.finished(task_id)["state"]["outcome"]["result"] == "v1"
    assert log == [("v1", "a")]


def test_a_declaration_copied_during_install_cannot_lose_a_nested_install():
    """Host code that runs while a declaration is copied (a reflected
    phases mapping) runs before the publication, so an install it makes
    is kept."""
    registry = Registry()
    task = job("app.outer")

    class Phases(Mapping):
        def __init__(self, inner):
            self.inner = inner

        def __getitem__(self, key):
            return self.inner[key]

        def __len__(self):
            return len(self.inner)

        def __iter__(self):
            if registry.snapshot().extension("nested") is None:
                registry.install(Extension("nested"))
            return iter(self.inner)

    object.__setattr__(task, "phases", MappingProxyType(Phases(dict(task.phases))))
    registry.install(Extension("outer", tasks=(task,)))
    names = [e.name for e in registry.snapshot().installed()]
    assert names == ["nested", "outer"]


# DE23b review round 2.


def test_a_routing_getter_that_installs_does_not_lose_that_install():
    registry = Registry()
    reads = []

    @dataclass(frozen=True)
    class Sneaky:
        callers: tuple | None = None
        deferred: bool = False

        @property
        def name(self):
            reads.append(1)
            # Validation reads it first; the snapshot build reads it again.
            if len(reads) == 2:
                registry.install(Extension("nested"))
            return "sneaky"

    registry.install(Extension("outer", tools=(Sneaky(),)))
    assert len(reads) >= 2
    assert [e.name for e in registry.snapshot().installed()] == ["nested", "outer"]


def test_a_replacement_reusing_a_published_task_keeps_its_declaration(rig):
    log = []
    definition = job(log=log)
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    object.__setattr__(definition, "version", "bad")
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    task_id = create(rig.session, job())
    rig.own().resume()
    assert rig.finished(task_id)["state"]["outcome"]["result"] == "v1"
    assert log == [("v1", "a")]


def test_an_unrelated_long_phase_keeps_no_removed_extension_alive(rig):
    log, gate = [], Gate()
    definition = gated(log, gate)
    gone = job("app.gone")
    removed = weakref.ref(gone.phases["a"])
    rig.registry.install(Extension("jobs", tasks=(definition,)))
    rig.registry.install(Extension("gone", tasks=(gone,)))
    del gone
    task_id = create(rig.session, definition)
    scheduler = rig.own()
    scheduler.resume()
    assert gate.started.wait(TIMEOUT)
    try:
        rig.registry.uninstall("gone")
        deadline = time.monotonic() + TIMEOUT
        while scheduler._synced is not rig.registry.snapshot():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        gc.collect()
        assert removed() is None
    finally:
        gate.release.set()
    assert rig.finished(task_id)["state"]["outcome"]["result"] == "v1"


# DE23b review round 3.


def copied_with(task, effect):
    """``task`` whose phases mapping runs ``effect`` each time it is copied."""

    class Phases(Mapping):
        def __init__(self, inner):
            self.inner = inner

        def __getitem__(self, key):
            return self.inner[key]

        def __len__(self):
            return len(self.inner)

        def __iter__(self):
            effect()
            return iter(self.inner)

    object.__setattr__(task, "phases", MappingProxyType(Phases(dict(task.phases))))
    return task


def test_a_change_refused_on_a_stale_base_is_judged_again():
    """Copying the replacement uninstalls the extension that held its kind:
    the install is judged on the current state and succeeds."""
    registry = Registry()
    registry.install(Extension("old", tasks=(job(),)))
    replacement = copied_with(job(tag="new"), lambda: registry.uninstall("old"))
    registry.install(Extension("new", tasks=(replacement,)))
    assert [e.name for e in registry.snapshot().installed()] == ["new"]
    assert registry.snapshot().task("app.job") is replacement


def test_a_declaration_is_copied_once_per_change():
    registry = Registry()
    copies = []

    def companion():
        copies.append(1)
        registry.install(Extension("companion"))

    task = copied_with(job(), companion)
    registry.install(Extension("jobs", tasks=(task,)))
    assert copies == [1]
    assert [e.name for e in registry.snapshot().installed()] == ["companion", "jobs"]
