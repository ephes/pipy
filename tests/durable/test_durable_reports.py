"""DE39b: tagged reports and one sink, on Memory and SQLite.

Pi durable 1.5.0 (f9a26365): ``test/harness-reports.test.ts`` (its four
cases), the ``Report``/``ReportInfo``/``ReportFrom`` union of ``types.ts``
and ``harness.ts`` ``safeReport``/``safeNow``. Every case asserts the exact
``Report``: kind, fields and the original exception. The SIGKILL cases of
``task_interrupted`` are in ``test_durable_reports_sigkill.py``.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest
from report_routes import (
    report_routes_reset,  # noqa: F401 - autouse
)
from task_migration_support import ObservedStorage
from test_agent_generation import Rig
from test_tool_boundaries import isolated

from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.prompt import PromptSection
from pipy_harness.native.durable.registry import (
    Extension,
    Hook,
    Registry,
    WrapTool,
)
from pipy_harness.native.durable.reports import (
    HOST_CALLBACKS,
    REPORT_KINDS,
    Report,
    ReportFrom,
    ReportTask,
    safe_now,
    safe_report,
)
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import (
    CommitCallback,
    Session,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.tools.base import ToolDefinition

TIMEOUT = 10


@pytest.fixture(params=["memory", "sqlite"])
def backend(request):
    return request.param


class Host:
    """A Session reporting to ``reports`` with a registry-bound scheduler,
    as Pi's Harness with ``onReport`` (the ``open`` helper of Pi's test)."""

    def __init__(
        self, backend, tmp_path, *, storage=None, sink=None, settings=None, **options
    ):
        self.reports: list[Report] = []
        self.registry: Registry[Any] = Registry()
        inner = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(tmp_path / "reports.sqlite"), mode="create")
        )
        self.storage = storage(inner) if storage is not None else inner
        self.session = Session(
            self.storage,
            on_report=sink if sink is not None else self.reports.append,
            **options.pop("session", {}),
        )
        self.scheduler = TaskScheduler(
            self.session, [], agent=AgentSource(self.registry, settings), **options
        )
        self.scheduler.open()

    def create(self, definition, conversation=None):
        def write(tx):
            cid = (
                conversation
                if conversation is not None
                else tx.create_conversation({"kind": "ownerless"}).id
            )
            task = tx.create_task(
                definition,
                None,
                ownership={"kind": "conversation"},
                conversation_id=cid,
            )
            return cid, task

        return self.session.commit(write)

    def wait(self, task_id):
        async def run():
            return await asyncio.wait_for(self.scheduler.await_task(task_id), TIMEOUT)

        return asyncio.run(run())

    def eventually(self, condition):
        deadline = time.monotonic() + TIMEOUT
        while not condition():
            assert time.monotonic() < deadline, self.reports
            time.sleep(0.01)

    def of(self, kind):
        return [report for report in self.reports if report.kind == kind]

    def close(self):
        self.session.close(timeout=TIMEOUT)


@pytest.fixture
def host(backend, tmp_path):
    made: list[Host] = []

    def make(**options):
        made.append(Host(backend, tmp_path, **options))
        return made[-1]

    yield make
    for each in made:
        if each.session.end is None:
            each.close()


async def _abort(*_args):
    return None


def _task(name, phases, version=1, **kwargs):
    first = next(iter(phases))
    return define_task(
        name, version, lambda _input: {"phase": first}, phases, _abort, **kwargs
    )


def _completed(value=None):
    return lambda tx, current: {
        "status": "terminal",
        "outcome": {"status": "completed", "result": value},
    }


# -- Pi harness-reports.test.ts ------------------------------------------------


def test_reports_say_which_task_reported_a_failure_or_faulted(host):
    """Pi "say which task reported a failure or faulted"."""
    noted, broken = RuntimeError("noted"), RuntimeError("broken")

    async def run(task, runtime, context):
        runtime.report(noted)
        raise broken

    faulty = _task("test.faulty", {"run": run})
    h = host()
    h.registry.install(Extension("test", tasks=(faulty,)))
    cid, task_id = h.create(faulty)
    h.scheduler.resume()
    assert h.wait(task_id).to_tree()["state"]["outcome"]["status"] == "faulted"
    h.eventually(lambda: len(h.reports) == 2)
    # The task's own failures name the extension that installed it.
    task = ReportTask(task_id, "test.faulty", cid)
    assert h.reports == [
        Report("task_error", noted, task=task, extension="test"),
        Report("task_faulted", broken, task=task, extension="test", reason="threw"),
    ]
    h.close()


def test_reports_name_the_extension_whose_definition_ran_after_replacement(host):
    """Pi "name the extension whose definition ran, also after another one
    replaced it"."""
    gate, started = threading.Event(), threading.Event()

    def definition(name):
        async def run(task, runtime, context):
            started.set()
            await asyncio.to_thread(gate.wait, TIMEOUT)
            raise RuntimeError(f"broken in {name}")

        return _task("test.replaced", {"run": run})

    h = host()
    old = Extension("old-extension", tasks=(definition("old"),))
    h.registry.install(old)
    _, task_id = h.create(old.tasks[0])
    h.scheduler.resume()
    assert started.wait(TIMEOUT)
    h.registry.uninstall(old)
    h.registry.install(Extension("new-extension", tasks=(definition("new"),)))
    gate.set()
    h.wait(task_id)
    h.eventually(lambda: bool(h.of("task_faulted")))
    (faulted,) = h.of("task_faulted")
    assert str(faulted.error) == "broken in old"
    assert faulted.extension == "old-extension"
    h.close()


def test_reports_name_a_failing_section_or_hook_and_a_failing_env(
    backend, tmp_path, monkeypatch
):
    """Pi "name the extension of a failing section or hook, and tell them
    from a failing environment builder". Native runs Pi's ``afterResponse``
    hook case with ``beforeProviderRequest`` (the generation hook native
    adapts); both are generation hooks reported the same way."""
    isolated(monkeypatch, tmp_path)
    store = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "s.sqlite"), mode="create")
    )
    reports: list[Report] = []
    session = Session(store, on_report=reports.append)

    def env(_target):
        raise RuntimeError("env")

    async def section(_prompt):
        raise RuntimeError("section")

    def hook(request, api, context):
        raise RuntimeError("hook")

    try:
        Conversations(session, env=env)
        rig = Rig(tmp_path, ((),))
        rig.registry.install(
            Extension("sections", sections=(PromptSection("broken", section),))
        )
        rig.registry.install(
            Extension(
                "hooks",
                hooks=(Hook("pi.generation", {"beforeProviderRequest": hook}),),
            )
        )
        conversation, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "completed", record
    finally:
        session.close(timeout=TIMEOUT)

    def of(message):
        (found,) = [r for r in reports if str(r.error) == message]
        return found

    generation = ReportTask(record["id"], "pi.generation", conversation)
    assert of("env") == Report(
        "host_error", of("env").error, task=generation, callback="env"
    )
    assert of("section") == Report(
        "extension_error", of("section").error, task=generation, extension="sections"
    )
    assert of("hook") == Report(
        "extension_error", of("hook").error, task=generation, extension="hooks"
    )


def test_reports_tell_extension_listener_wake_and_timer_from_a_failed_session(
    host,
):
    """Pi "tell extension, listener, wake, and timer failures from a failed
    Session"."""
    alarm, no_timers = RuntimeError("alarm"), RuntimeError("no timers")

    async def run(task, runtime, context):
        # The host's set_timer raises: reported, and armed on the loop instead.
        runtime.set_timer(lambda: None, 10)
        await runtime.sleep_until(runtime.now() + 60_000, {"phase": "done"})

    async def done(task, runtime, context):
        await runtime.commit(_completed())

    def on_wake(_wake):
        raise alarm

    def set_timer(_callback, _delay):
        raise no_timers

    sleeper = _task("test.sleeper", {"run": run, "done": done})
    h = host(storage=ObservedStorage, on_wake=on_wake, set_timer=set_timer)
    h.registry.install(Extension("test", tasks=(sleeper,)))
    echo = DurableTool(ToolDefinition("echo", "echo", {"type": "object"}))

    def rename(tool):
        return DurableTool(ToolDefinition("renamed", "echo", {"type": "object"}))

    h.registry.install(Extension("tools", tools=(echo,)))
    h.registry.install(Extension("wraps", wraps=(WrapTool("echo", rename),)))
    listener = RuntimeError("listener")

    def broken(_publication):
        raise listener

    h.session.observe_commits(CommitCallback(broken))
    conversations = Conversations(h.session)
    conversations.attach(h.scheduler)
    root = conversations.root()
    root.agent()
    h.create(sleeper, root.id)
    h.scheduler.resume()
    h.eventually(lambda: {"alarm", "no timers"} <= {str(r.error) for r in h.reports})

    def of(message):
        return next(r for r in h.reports if str(r.error) == message)

    wrapper = of("Wrapper renamed echo to renamed")
    assert wrapper == Report(
        "extension_error",
        wrapper.error,
        conversation_id=root.id,
        extension="wraps",
    )
    assert of("listener") == Report("listener_error", listener)
    assert of("alarm") == Report("host_error", alarm, callback="onWake")
    assert of("no timers") == Report("host_error", no_timers, callback="setTimer")

    disk = RuntimeError("disk gone")

    def fail(writes):
        # Only the commit below: the sleeper's own commit may still be underway.
        if any(write.to_tree()["type"] == "conversation" for write in writes):
            raise disk

    h.storage.before_commit = fail
    with pytest.raises(RuntimeError):
        h.session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
    h.session.close(timeout=TIMEOUT)
    assert h.session.end is not None and h.session.end.kind == "failed"
    assert of("disk gone") == Report("storage_failed", disk)
    assert [r.kind for r in h.reports].count("storage_failed") == 1


# -- every kind, reason and callback --------------------------------------------


def test_task_faulted_restart_limit_after_the_reservation_stored(host, backend):
    """A generic task at the restart limit faults when reserved
    (``restart_limit``), reported once that commit stored."""
    ran = []

    async def run(task, runtime, context):
        ran.append(1)
        await runtime.commit(_completed())

    looping = _task("test.looping", {"run": run})
    h = host(restart_limit=2)
    h.registry.install(Extension("jobs", tasks=(looping,)))
    cid, task_id = h.create(looping)

    def crashed(tx):
        row = tx.task(task_id).to_tree()
        row["restarts"] = 2
        tx.set_task(row)

    h.session.commit(crashed)
    h.scheduler.resume()
    outcome = h.wait(task_id).to_tree()["state"]["outcome"]
    assert outcome["error"]["detail"] == {"reason": "restart_limit"}
    h.eventually(lambda: bool(h.of("task_faulted")))
    (report,) = h.of("task_faulted")
    assert report == Report(
        "task_faulted",
        report.error,
        task=ReportTask(task_id, "test.looping", cid),
        extension="jobs",
        reason="restart_limit",
    )
    assert type(report.error) is RuntimeError
    assert str(report.error) == outcome["error"]["message"]
    assert ran == []


def test_a_phase_without_progress_faults_threw(host):
    """Pi rule 6: a phase that returns without durable progress faults, and is
    reported ``task_faulted``/``threw`` with that message."""

    async def run(task, runtime, context):
        return None

    idle = _task("test.idle", {"run": run})
    h = host()
    h.registry.install(Extension("jobs", tasks=(idle,)))
    cid, task_id = h.create(idle)
    h.scheduler.resume()
    h.wait(task_id)
    h.eventually(lambda: bool(h.of("task_faulted")))
    (report,) = h.of("task_faulted")
    assert report.reason == "threw" and report.extension == "jobs"
    assert report.task == ReportTask(task_id, "test.idle", cid)
    assert "returned without durable progress" in str(report.error)


@pytest.mark.parametrize("source", ["none", "extension", "host"])
def test_runtime_report_is_routed_by_its_source(host, source):
    """``runtime.report(error, from_=...)`` routes as Pi's scheduler does:
    ``task_error`` with the task's extension, ``extension_error`` with the
    given extension, ``host_error`` with the given callback (U36)."""
    error = RuntimeError("reported")
    from_ = {
        "none": None,
        "extension": ReportFrom("extension", extension="lib"),
        "host": ReportFrom("host", callback="models"),
    }[source]

    async def run(task, runtime, context):
        runtime.report(error, from_)
        await runtime.commit(_completed())

    task_def = _task("test.reporting", {"run": run})
    h = host()
    h.registry.install(Extension("jobs", tasks=(task_def,)))
    cid, task_id = h.create(task_def)
    h.scheduler.resume()
    h.wait(task_id)
    task = ReportTask(task_id, "test.reporting", cid)
    expected = {
        "none": Report("task_error", error, task=task, extension="jobs"),
        "extension": Report("extension_error", error, task=task, extension="lib"),
        "host": Report("host_error", error, task=task, callback="models"),
    }[source]
    assert h.reports == [expected]


def test_runtime_report_refuses_a_malformed_source_and_an_ended_invocation(host):
    seen: list[BaseException] = []
    kept = []

    async def run(task, runtime, context):
        kept.append(runtime)
        for bad in ("host", {"kind": "host"}, ReportFrom):
            try:
                runtime.report(RuntimeError("x"), bad)
            except TypeError as error:
                seen.append(error)
        await runtime.commit(_completed())

    task_def = _task("test.malformed", {"run": run})
    h = host()
    h.registry.install(Extension("jobs", tasks=(task_def,)))
    _, task_id = h.create(task_def)
    h.scheduler.resume()
    h.wait(task_id)
    assert len(seen) == 3 and h.reports == []
    h.eventually(lambda: kept[0]._invocation.ended)
    with pytest.raises(RuntimeError):
        kept[0].report(RuntimeError("late"))
    assert h.reports == []


def _versioned(version, *, migrate=None):
    async def run(task, runtime, context):
        await runtime.commit(_completed(version))

    return _task("test.versioned", {"run": run}, version, migrate=migrate)


def test_migration_failed_reports_the_error_migrate_raised(host):
    thrown = ValueError("cannot migrate")

    def migrate(*_args):
        raise thrown

    h = host()
    h.registry.install(Extension("v1", tasks=(_versioned(1),)))
    cid, task_id = h.create(_versioned(1))
    h.registry.uninstall("v1")
    h.registry.install(Extension("v2", tasks=(_versioned(2, migrate=migrate),)))
    h.scheduler.resume()
    h.eventually(lambda: bool(h.of("migration_failed")))
    (report,) = h.of("migration_failed")
    assert report == Report(
        "migration_failed",
        thrown,
        task=ReportTask(task_id, "test.versioned", cid),
        extension="v2",
    )


@pytest.mark.parametrize("reason", ["missing_task", "task_too_old", "migration_failed"])
def test_task_outdated_reports_each_reason(host, reason):
    """A running task keeps its old definition, reported once with the reason
    the replacement cannot take it and the old definition's extension."""
    gate, started = threading.Event(), threading.Event()

    async def first(task, runtime, context):
        started.set()
        await asyncio.to_thread(gate.wait, TIMEOUT)
        await runtime.commit(
            lambda tx, current: {"status": "running", "checkpoint": {"phase": "second"}}
        )

    async def second(task, runtime, context):
        await runtime.commit(_completed())

    def define(version, **kwargs):
        return _task("test.kept", {"first": first, "second": second}, version, **kwargs)

    h = host()
    old = Extension("old", tasks=(define(2),))
    h.registry.install(old)
    cid, task_id = h.create(old.tasks[0])
    h.scheduler.resume()
    assert started.wait(TIMEOUT)
    h.registry.uninstall(old)
    if reason == "task_too_old":
        h.registry.install(Extension("older", tasks=(define(1),)))
    elif reason == "migration_failed":
        h.registry.install(Extension("newer", tasks=(define(3),)))
    gate.set()
    h.eventually(lambda: bool(h.of("task_outdated")))
    (report,) = h.of("task_outdated")
    assert report.reason == reason and report.extension == "old"
    assert report.task == ReportTask(task_id, "test.kept", cid)
    assert str(report.error) == (
        f"Task {task_id} keeps running under its old test.kept definition"
    )


def test_settings_and_now_host_callbacks(host):
    """A raising settings getter (context retention) and a raising clock are
    reported as their host callbacks; the clock once, wall time serving."""
    clock = RuntimeError("clock")
    settings = RuntimeError("settings")
    calls = []

    def now():
        calls.append(1)
        raise clock

    def retention():
        raise settings

    async def run(task, runtime, context):
        assert runtime.now() > 1_000_000_000_000  # wall time serves
        assert runtime.now() > 1_000_000_000_000
        await runtime.commit(_completed())

    task_def = _task("test.clock", {"run": run})
    h = host(now=now, context_retention_ms=retention)
    h.registry.install(Extension("jobs", tasks=(task_def,)))
    _, task_id = h.create(task_def)
    h.scheduler.resume()
    h.wait(task_id)
    assert h.scheduler._kept.retention() == 0.0  # Pi: 0 when settings raise
    assert len(calls) >= 2
    errors = h.of("host_error")
    assert [r for r in errors if r.callback == "now"] == [
        Report("host_error", clock, callback="now")
    ]
    assert {r for r in errors if r.callback != "now"} == {
        Report("host_error", settings, callback="settings")
    }


def test_a_sink_cancelled_error_cannot_fail_the_scheduler_clock_or_retention(host):
    """Review round 1: the scheduler's clock and the retention's settings
    report through the scheduler's delivery, which drops a sink's
    ``CancelledError``; wall time and retention 0 serve, nothing seals."""
    seen: list[Report] = []

    def sink(report):
        seen.append(report)
        if report.kind == "host_error":
            raise asyncio.CancelledError

    def now():
        raise RuntimeError("clock")

    def retention():
        raise RuntimeError("settings")

    times = []

    async def run(task, runtime, context):
        times.append(runtime.now())
        await runtime.commit(_completed())

    task_def = _task("test.clock", {"run": run})
    h = host(sink=sink, now=now, context_retention_ms=retention)
    h.registry.install(Extension("jobs", tasks=(task_def,)))
    _, task_id = h.create(task_def)
    h.scheduler.resume()
    assert h.wait(task_id).to_tree()["state"]["outcome"]["status"] == "completed"
    assert h.scheduler._kept.retention() == 0.0
    assert times and times[0] > 1_000_000_000_000
    assert h.session.failure is None
    assert [r.callback for r in seen if r.kind == "host_error"] == ["now", "settings"]
    assert [r for r in seen if r.kind == "storage_failed"] == []


def test_a_raising_settings_getter_is_reported_when_an_agent_resolves(host):
    """Review rounds 1–2: ``Conversation.agent()`` with a raising settings
    getter reports ``host_error``/``settings`` and raises it: no settings
    serve in its place (the defaults would select excluded extensions)."""
    broken = RuntimeError("settings getter")

    def settings():
        raise broken

    h = host(settings=settings)
    conversations = Conversations(h.session)
    conversations.attach(h.scheduler)
    with pytest.raises(RuntimeError) as raised:
        conversations.root().agent()
    assert raised.value is broken
    assert h.of("host_error") == [Report("host_error", broken, callback="settings")]


def test_a_settings_getter_s_value_is_not_called_again(host):
    """Review round 3: the getter's return value is validated as settings;
    a callable it returns is refused, never called as another getter."""
    inner = []

    def settings():
        return lambda: inner.append(1)

    h = host(settings=settings)
    conversations = Conversations(h.session)
    conversations.attach(h.scheduler)
    with pytest.raises(TypeError, match="HarnessSettings"):
        conversations.root().agent()
    assert inner == []


def test_a_raising_settings_getter_in_a_phase_reports_with_the_task(
    backend, tmp_path, monkeypatch
):
    """The generation's phase snapshot reports the raising getter with its
    task; the phase then faults (``task_faulted``/``threw``)."""
    isolated(monkeypatch, tmp_path)
    store = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "s.sqlite"), mode="create")
    )
    reports: list[Report] = []
    session = Session(store, on_report=reports.append)
    broken = RuntimeError("settings getter")

    def settings():
        raise broken

    try:
        rig = Rig(tmp_path, ((),), settings=settings)
        conversation, record = rig.run(session)
        assert record["state"]["outcome"]["status"] == "faulted", record
    finally:
        session.close(timeout=TIMEOUT)
    generation = ReportTask(record["id"], "pi.generation", conversation)
    # The generation refuses the phase in its own terms (incompatible).
    assert [r.kind for r in reports] == ["host_error", "task_faulted"]
    assert reports[0] == Report(
        "host_error", broken, task=generation, callback="settings"
    )
    assert reports[1].task == generation and reports[1].reason == "threw"


def test_a_host_task_failing_with_a_crash_reason_reports_no_interruption(host):
    """Review round 1: only the built-in endings report ``task_interrupted``;
    a host task that fails with ``detail.reason`` ``interrupted`` or
    ``restart_limit`` reports nothing."""

    def ending(reason):
        async def run(task, runtime, context):
            await runtime.commit(
                lambda tx, current: {
                    "status": "terminal",
                    "outcome": {
                        "status": "failed",
                        "error": {"message": "mine", "detail": {"reason": reason}},
                    },
                }
            )

        return _task("test." + reason, {"run": run})

    defs = [ending("interrupted"), ending("restart_limit")]
    h = host()
    h.registry.install(Extension("jobs", tasks=tuple(defs)))
    ids = [h.create(each)[1] for each in defs]
    h.scheduler.resume()
    for task_id in ids:
        h.wait(task_id)
    h.close()
    assert h.reports == []


@pytest.mark.parametrize("owned", [False, True], ids=["terminal", "completing"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_a_cut_off_is_reported_when_the_backend_stored_it_before_raising(
    host, cut, owned
):
    """Review rounds 1–2: a reservation commit that raises after the backend
    stored it (the Session publishes, then fails) still reports the stored
    fault, also one held ``completing`` for an owned live child; one refused
    before storage reports no fault."""
    looping = _task("test.looping", {"run": lambda *_: None})
    h = host(storage=ObservedStorage, restart_limit=2)
    h.registry.install(Extension("jobs", tasks=(looping,)))
    cid, task_id = h.create(looping)
    if owned:
        h.session.commit(
            lambda tx: tx.create_task(
                looping, None, ownership={"kind": "task", "taskId": task_id}
            )
        )

    def crashed(tx):
        row = tx.task(task_id).to_tree()
        row["restarts"] = 2
        tx.set_task(row)

    h.session.commit(crashed)
    boom = RuntimeError("backend raised")

    def faults(writes):
        for write in writes:
            tree = write.to_tree()
            value = tree["value"]
            if (
                tree["type"] == "task"
                and value["id"] == task_id
                and value["state"]["status"] in ("terminal", "completing")
            ):
                assert (value["state"]["status"] == "completing") is owned
                raise boom

    if cut == "before":
        h.storage.before_commit = faults
    else:
        h.storage.after_commit = faults
    h.scheduler.resume()
    h.eventually(lambda: bool(h.of("storage_failed")))
    if cut == "after":
        h.eventually(lambda: bool(h.of("task_faulted")))
    try:
        h.close()
    except Exception:  # noqa: BLE001 - the Session failed on purpose
        pass
    assert h.of("storage_failed") == [Report("storage_failed", boom)]
    faulted = h.of("task_faulted")
    if cut == "before":
        assert faulted == []
        return
    (report,) = faulted
    assert report == Report(
        "task_faulted",
        report.error,
        task=ReportTask(task_id, "test.looping", cid),
        extension="jobs",
        reason="restart_limit",
    )


def test_a_phase_fault_the_backend_stored_before_raising_is_reported(host):
    """Review round 2: a phase that threw faults its task in the step commit;
    when the backend stored that commit and then raised, the fault is still
    reported (Pi: once it is durable), next to ``storage_failed``."""
    thrown = RuntimeError("phase threw")

    async def run(task, runtime, context):
        raise thrown

    failing = _task("test.failing", {"run": run})
    h = host(storage=ObservedStorage)
    h.registry.install(Extension("jobs", tasks=(failing,)))
    cid, task_id = h.create(failing)
    boom = RuntimeError("backend raised")

    def after(writes):
        for write in writes:
            tree = write.to_tree()
            if (
                tree["type"] == "task"
                and tree["value"]["id"] == task_id
                and tree["value"]["state"]["status"] == "terminal"
            ):
                raise boom

    h.storage.after_commit = after
    h.scheduler.resume()
    h.eventually(lambda: bool(h.of("storage_failed")) and bool(h.of("task_faulted")))
    try:
        h.close()
    except Exception:  # noqa: BLE001 - the Session failed on purpose
        pass
    assert h.of("storage_failed") == [Report("storage_failed", boom)]
    assert h.of("task_faulted") == [
        Report(
            "task_faulted",
            thrown,
            task=ReportTask(task_id, "test.failing", cid),
            extension="jobs",
            reason="threw",
        )
    ]


class _BrokenScope(ObservedStorage):
    """A backend whose publication scope (Pi ``Storage.publishing``) raises
    for the batch ``armed`` marks: the batch is stored and acknowledged, and
    its publication never reaches the scheduler's index."""

    armed = False

    def publishing(self, publish):
        if self.armed:
            raise RuntimeError("scope broke")
        publish()


def test_a_stored_fault_reports_although_its_publication_scope_raised(host):
    """Review round 3: the step commit's storage receipt, not the task's
    published row, tells that the fault is durable."""
    thrown = RuntimeError("phase threw")

    async def run(task, runtime, context):
        raise thrown

    failing = _task("test.failing", {"run": run})
    h = host(storage=_BrokenScope)
    h.registry.install(Extension("jobs", tasks=(failing,)))
    cid, task_id = h.create(failing)

    def after(writes):
        for write in writes:
            tree = write.to_tree()
            if (
                tree["type"] == "task"
                and tree["value"]["id"] == task_id
                and tree["value"]["state"]["status"] == "terminal"
            ):
                h.storage.armed = True

    h.storage.after_commit = after
    h.scheduler.resume()
    h.eventually(lambda: bool(h.of("storage_failed")) and bool(h.of("task_faulted")))
    try:
        h.close()
    except Exception:  # noqa: BLE001 - the Session failed on purpose
        pass
    assert [str(r.error) for r in h.of("storage_failed")] == ["scope broke"]
    assert h.of("task_faulted") == [
        Report(
            "task_faulted",
            thrown,
            task=ReportTask(task_id, "test.failing", cid),
            extension="jobs",
            reason="threw",
        )
    ]


def test_a_fault_acknowledged_while_the_session_failed_is_reported(host):
    """Review round 4: the Session fails while the step commit's storage call
    runs, after the backend acknowledged the fault. The receipt is recorded
    as it arrives, so the durable fault is reported although the commit
    raises ``SessionFailed`` and publishes nothing."""
    thrown = RuntimeError("phase threw")

    async def run(task, runtime, context):
        raise thrown

    failing = _task("test.failing", {"run": run})
    h = host(storage=ObservedStorage)
    h.registry.install(Extension("jobs", tasks=(failing,)))
    cid, task_id = h.create(failing)
    elsewhere = RuntimeError("failed elsewhere")

    def after(writes):
        for write in writes:
            tree = write.to_tree()
            if (
                tree["type"] == "task"
                and tree["value"]["id"] == task_id
                and tree["value"]["state"]["status"] == "terminal"
            ):
                h.session.fail(elsewhere)

    h.storage.after_commit = after
    h.scheduler.resume()
    h.eventually(lambda: bool(h.of("storage_failed")) and bool(h.of("task_faulted")))
    try:
        h.close()
    except Exception:  # noqa: BLE001 - the Session failed on purpose
        pass
    assert h.of("storage_failed") == [Report("storage_failed", elsewhere)]
    assert h.of("task_faulted") == [
        Report(
            "task_faulted",
            thrown,
            task=ReportTask(task_id, "test.failing", cid),
            extension="jobs",
            reason="threw",
        )
    ]


@pytest.mark.parametrize("outcome", ["stored", "refused"])
def test_a_report_runs_after_the_settlement_also_for_a_cancelled_waiter(
    backend, tmp_path, outcome
):
    """Review round 7: a report about what a commit stores runs from the
    commit's own settlement once its batch has a receipt, also when the
    waiter was cancelled while storage held the batch; a refused batch runs
    nothing."""
    from pipy_harness.native.durable.scheduler_reports import when_stored

    inner = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "s.sqlite"), mode="create")
    )
    storage = ObservedStorage(inner)
    entered, gate = threading.Event(), threading.Event()
    refused = RuntimeError("refused")

    def hold(_writes):
        entered.set()
        assert gate.wait(TIMEOUT)
        if outcome == "refused":
            raise refused

    session = Session(storage)
    ran: list[int] = []

    async def main():
        async def change(tx):
            await tx.create_conversation({"kind": "ownerless"})
            when_stored(tx, lambda: ran.append(1))

        storage.before_commit = hold
        waiter = asyncio.create_task(session.acommit(change))
        assert await asyncio.to_thread(entered.wait, TIMEOUT)
        waiter.cancel()
        gate.set()
        with pytest.raises((asyncio.CancelledError, RuntimeError)):
            await waiter
        deadline = time.monotonic() + TIMEOUT
        while session.failure is None and not ran:
            assert time.monotonic() < deadline
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)

    try:
        asyncio.run(main())
    finally:
        try:
            session.close(timeout=TIMEOUT)
        except Exception:  # noqa: BLE001 - a refused batch failed the Session
            pass
    assert ran == ([1] if outcome == "stored" else [])


def test_a_report_runs_when_leaving_the_line_raises(backend, tmp_path, monkeypatch):
    """Review round 8: the settlement runs its stored reports in a
    ``finally`` around the line's release, so a release that frees the line
    and then raises still reports what the commit stored."""
    from pipy_harness.native.durable.scheduler_reports import when_stored

    store = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "s.sqlite"), mode="create")
    )
    session = Session(store)
    original = Session._leave
    broken = RuntimeError("leave broke")
    armed = [True]

    def leave(self, ticket, *, raising):
        original(self, ticket, raising=raising)
        if self is session and armed:
            armed.clear()
            raise broken

    ran: list[int] = []

    async def change(tx):
        await tx.create_conversation({"kind": "ownerless"})
        when_stored(tx, lambda: ran.append(1))

    monkeypatch.setattr(Session, "_leave", leave)
    with pytest.raises(RuntimeError) as raised:
        asyncio.run(session.acommit(change))
    monkeypatch.undo()
    assert raised.value is broken
    assert ran == [1]
    session.close(timeout=TIMEOUT)


def test_a_raising_session_clock_is_reported_once_and_wall_time_serves(
    backend, tmp_path
):
    reports: list[Report] = []
    clock = RuntimeError("clock")

    def now():
        raise clock

    store = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "c.sqlite"), mode="create")
    )
    session = Session(store, now=now, on_report=reports.append)
    try:
        before = time.time() * 1000
        assert session._now() >= before and session._now() >= before
        cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
        assert session.failure is None and cid is not None
    finally:
        session.close(timeout=TIMEOUT)
    assert reports == [Report("host_error", clock, callback="now")]


# -- containment ------------------------------------------------------------------


def test_a_raising_sink_is_dropped_and_the_next_report_arrives(host):
    seen: list[Report] = []
    first, second = RuntimeError("first"), RuntimeError("second")

    def sink(report):
        seen.append(report)
        if len(seen) == 1:
            raise RuntimeError("sink broke")

    async def run(task, runtime, context):
        runtime.report(first)
        runtime.report(second)
        await runtime.commit(_completed())

    task_def = _task("test.twice", {"run": run})
    h = host(sink=sink)
    h.registry.install(Extension("jobs", tasks=(task_def,)))
    _, task_id = h.create(task_def)
    h.scheduler.resume()
    h.wait(task_id)
    assert [r.error for r in seen] == [first, second]
    assert h.session.failure is None


def test_a_report_from_inside_an_adoption_finds_the_session_failed(backend, tmp_path):
    """A storage failure inside a commit reaches the sink after the Session
    is sealed: a sink that calls back finds it failed (Pi: reports also come
    from inside Storage's adopt)."""
    from pipy_harness.native.durable.session import SessionFailed

    found: list[object] = []
    inner = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "a.sqlite"), mode="create")
    )
    storage = ObservedStorage(inner)
    disk = RuntimeError("disk gone")

    def sink(report):
        # Another thread calls back: it finds the Session failed at once.
        def call():
            try:
                session.commit(lambda tx: None)
            except BaseException as error:  # noqa: BLE001 - recorded for the assert
                found.append((report.kind, type(error), session.failure))

        caller = threading.Thread(target=call)
        caller.start()
        caller.join(TIMEOUT)
        assert not caller.is_alive()

    session = Session(storage, on_report=sink)

    def fail(writes):
        # Only the commit below: the sleeper's own commit may still be underway.
        if any(write.to_tree()["type"] == "conversation" for write in writes):
            raise disk

    storage.before_commit = fail
    with pytest.raises(RuntimeError):
        session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
    assert found == [("storage_failed", SessionFailed, disk)]
    session.close(timeout=TIMEOUT)
    assert session.end is not None and session.end.kind == "failed"


def test_the_report_values_check_their_shape():
    error = RuntimeError("x")
    task = ReportTask(1, "k", 2)
    assert set(REPORT_KINDS) == {
        "storage_failed",
        "task_faulted",
        "task_interrupted",
        "migration_failed",
        "task_outdated",
        "task_error",
        "extension_error",
        "host_error",
        "listener_error",
    }
    assert "setTimer" in HOST_CALLBACKS and "onWake" in HOST_CALLBACKS
    for bad in (
        lambda: Report("task_parked", error),  # no task_parked in 1.5
        lambda: Report("task_faulted", error, task=task),  # reason required
        lambda: Report("task_faulted", error, task=task, reason="interrupted"),
        lambda: Report("task_interrupted", error, task=task, reason="interrupted"),
        lambda: Report("host_error", error, callback="set_timer"),
        lambda: Report("listener_error", error, task=task),
        lambda: Report("storage_failed", "not an exception"),  # type: ignore[arg-type]
        lambda: ReportFrom("host"),
        lambda: ReportFrom("extension", callback="env"),
        lambda: ReportFrom("other"),  # type: ignore[arg-type]
        lambda: ReportTask(1, "k", -1),
    ):
        with pytest.raises((TypeError, ValueError)):
            bad()
    assert (
        Report(
            "task_interrupted", error, task=task, reason="interrupted", restarts=0
        ).restarts
        == 0
    )


def test_safe_report_and_safe_now_contain_exceptions_only():
    class Stop(BaseException):
        pass

    safe_report(None, Report("listener_error", RuntimeError()))
    safe_report(
        lambda r: (_ for _ in ()).throw(RuntimeError()),
        Report("listener_error", RuntimeError()),
    )

    def stop(_report):
        raise Stop

    with pytest.raises(Stop):
        safe_report(stop, Report("listener_error", RuntimeError()))
    reports: list[Report] = []

    def clock():
        raise ValueError("clock")

    now = safe_now(clock, reports.append)
    assert now() > 0 and now() > 0
    assert [r.callback for r in reports] == ["now"]
