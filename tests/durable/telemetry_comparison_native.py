"""DE39f, phase ``telemetry-v1``: Pi's telemetry and report test cases as
native scenarios.

One function per case of Pi durable 1.5.0's ``harness-telemetry.test.ts``,
``harness-telemetry-options.test.ts`` and ``harness-reports.test.ts``, keyed
by ``telemetry_values.case_name``: it runs the case's steps through the
native durable host on Memory or SQLite with the case's recorders and
report sink, and returns the raw capture (``raw``) that
``telemetry_values.normalize`` reads, as Pi's ``telemetry_setup.ts`` writes
it. The steps are Pi's where native has the mechanism; where native runs a
step another way (a tool through a directly admitted generation, a commit
held by storage instead of a hold, one scheduler per Session), the
scenario says so and the comparison pins what differs
(``telemetry-v1.declared.json``). A scenario asserts nothing itself: the
comparison is the assertion.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.reports import Report
from pipy_harness.native.telemetry import InMemoryTelemetryContext, SpanOptions

WAIT = 20
Scenario = Callable[[str, Path], dict[str, Any]]
SCENARIOS: dict[str, Scenario] = {}


def case(file: str, title: str) -> Callable[[Scenario], Scenario]:
    def register(scenario: Scenario) -> Scenario:
        name = f"{file}: {title}"
        assert name not in SCENARIOS
        SCENARIOS[name] = scenario
        return scenario

    return register


# -- the raw capture ------------------------------------------------------------


def _status(status: Any) -> dict[str, Any]:
    if status.status == "ok":
        return {"status": "ok"}
    if status.name is None:
        return {"status": "error"}
    return {
        "status": "error",
        "error": {"name": status.name, "message": status.message},
    }


def _report(report: Report) -> dict[str, Any]:
    """Pi's report fields in Pi's spelling, ``error`` as the exception's
    class name."""
    fields: dict[str, Any] = {"kind": report.kind, "error": type(report.error).__name__}
    if report.task is not None:
        fields["task"] = {
            "id": report.task.id,
            "kind": report.task.kind,
            "conversationId": report.task.conversation_id,
        }
    for name, value in (
        ("extension", report.extension),
        ("reason", report.reason),
        ("restarts", report.restarts),
        ("callback", report.callback),
        ("conversationId", report.conversation_id),
    ):
        if value is not None:
            fields[name] = value
    return fields


def raw(
    recorders: list[InMemoryTelemetryContext], reports: list[Report]
) -> dict[str, Any]:
    return {
        "recorders": [
            {
                "spans": [
                    {
                        "id": s.id,
                        "context": s.context,
                        "parentContext": s.parent_context,
                        "links": [
                            {"context": link.context, "attributes": link.attributes}
                            for link in s.links
                        ],
                        "name": s.name,
                        "attributes": s.attributes,
                        "events": [
                            {"name": e.name, "attributes": e.attributes}
                            for e in s.events
                        ],
                        "status": _status(s.status),
                        "settled": s.settled,
                    }
                    for s in recorder.get_spans()
                ],
                "metrics": [
                    {
                        "kind": m.kind,
                        "name": m.name,
                        "value": m.value,
                        "attributes": m.attributes,
                    }
                    for m in recorder.get_metrics()
                ],
            }
            for recorder in recorders
        ],
        "reports": [_report(report) for report in reports],
    }


# -- shared steps ------------------------------------------------------------------


def eventually(check: Callable[[], bool], timeout: float = WAIT) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        time.sleep(0.01)


def settled(recorder: InMemoryTelemetryContext) -> None:
    eventually(lambda: all(s.settled for s in recorder.get_spans()))


def caller(recorder: InMemoryTelemetryContext, name: str):
    """A test's own span (Pi ``telemetry.startSpan({ name })``)."""
    return recorder.start_span(SpanOptions(name))


DONE = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
ABORTED = {"status": "terminal", "outcome": {"status": "aborted"}}


async def _aborted(_row, runtime, _context):
    await runtime.commit(lambda _tx, _current: ABORTED)


def task(name: str, phases: dict[str, Any], abort=_aborted):
    from pipy_harness.native.durable.tasks import define_task

    first = next(iter(phases))
    return define_task(name, 1, lambda _input: {"phase": first}, phases, abort)


def done(runtime):
    return runtime.commit(lambda _tx, _current: DONE)


class Host:
    """Pi's ``openTracked``: a Session over Memory or SQLite with the case's
    recorder and report sink, a conversation with the faux model, and
    schedulers attached as the case needs them."""

    def __init__(
        self, backend: str, tmp: Path, *, recorder=None, storage=None, **session
    ):
        from test_conversation_drain import MODEL

        from pipy_harness.native.durable.conversations import Conversations
        from pipy_harness.native.durable.memory import MemoryStorage
        from pipy_harness.native.durable.session_core import Session
        from pipy_harness.native.durable.sqlite import open_sqlite_storage

        self.tmp = tmp
        self.path = tmp / "telemetry.sqlite"
        self.recorder = InMemoryTelemetryContext() if recorder is None else recorder
        self.reports: list[Report] = []
        store = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(self.path), mode="create")
        )
        self.store = storage(store) if storage is not None else store
        self.session = Session(
            self.store,
            telemetry=self.recorder,
            on_report=self.reports.append,
            **session,
        )
        self.host = Conversations(self.session)
        self.conv = self.host.create_conversation({"kind": "ownerless"}, agent=MODEL)
        self.registry: Registry[Any] = Registry()
        self.schedulers: list[Any] = []

    def add_task(self, definition):
        """Pi ``addTask``: an extension named ``task:<name>`` installs it."""
        self.registry.install(Extension(f"task:{definition.name}", tasks=(definition,)))
        return definition

    def scheduler(self, definitions=(), **options):
        """A scheduler over ``definitions`` and the registry's tasks; a
        fixture generation brings its own agent source (DE23b)."""
        from generation_support import agent_of

        from pipy_harness.native.durable.generation_agent import AgentSource
        from pipy_harness.native.durable.scheduler import TaskScheduler

        agent = agent_of(definitions) or AgentSource(self.registry)
        made = TaskScheduler(self.session, list(definitions), agent=agent, **options)
        made.open()
        self.host.attach(made)
        self.schedulers.append(made)
        return made

    def create(self, definition, *, telemetry=None, **options):
        return self.session.commit(
            lambda tx: tx.create_task(
                definition,
                None,
                ownership={"kind": "conversation"},
                conversation_id=self.conv.id,
                **options,
            ),
            telemetry=telemetry,
        )

    def wait(self, scheduler, task_id):
        async def run():
            return await asyncio.wait_for(scheduler.await_task(task_id), WAIT)

        return asyncio.run(run()).to_tree()

    def close(self) -> None:
        if self.session.failure is None and self.session.end is None:
            self.session.close(timeout=WAIT)

    def capture(self, *recorders) -> dict[str, Any]:
        self.close()
        recorded = list(recorders) or [self.recorder]
        for each in recorded:
            settled(each)
        return raw(recorded, self.reports)


T = "harness-telemetry"
OPTIONS = "harness-telemetry-options"
R = "harness-reports"


# -- harness-telemetry: task phases --------------------------------------------------


@case(
    T,
    "inherits omitted or undefined task traces and stores no carrier for an explicit root",
)
def inherits_traces(backend, tmp):
    async def finish(_row, runtime, _context):
        await done(runtime)

    h = Host(backend, tmp)
    definition = h.add_task(task("test.trace", {"finish": finish}))
    scheduler = h.scheduler()
    creator = caller(h.recorder, "creator")
    # Pi's omitted and ``undefined`` traces are both native's default
    # (inherit); ``trace: "root"`` is native's ``trace=None``.
    ids = h.session.commit(
        lambda tx: [
            tx.create_task(
                definition,
                None,
                ownership={"kind": "conversation"},
                conversation_id=h.conv.id,
                **variant,
            )
            for variant in ({}, {}, {"trace": None})
        ],
        telemetry=creator,
    )
    creator.end()
    for each in ids:
        h.wait(scheduler, each)
    return h.capture()


@case(T, "records checkpoints only when the running phase changes")
def checkpoints(backend, tmp):
    async def call(_row, runtime, _context):
        for count, phase in ((1, "call"), (2, "call"), (2, "finish")):
            checkpoint = {"phase": phase, "count": count}
            await runtime.commit(
                lambda _tx, _c, cp=checkpoint: {"status": "running", "checkpoint": cp}
            )

    async def finish(_row, runtime, _context):
        await done(runtime)

    h = Host(backend, tmp)
    definition = h.add_task(task("test.checkpoint", {"call": call, "finish": finish}))
    scheduler = h.scheduler()
    h.wait(scheduler, h.create(definition))
    return h.capture()


def _fault(status: str):
    message = "diagnostic " * 80

    class PrivateExceptionName(Exception):
        pass

    async def fail(_row, runtime, _context):
        if status == "faulted":
            raise PrivateExceptionName(message)
        outcome = (
            {"status": status, "reason": message}
            if status == "orphaned"
            else {
                "status": status,
                "error": {"message": message, "detail": "private-error-detail"},
            }
        )
        await runtime.commit(lambda _tx, _c: {"status": "terminal", "outcome": outcome})

    def scenario(backend, tmp):
        h = Host(backend, tmp)
        definition = h.add_task(task("test.fault", {"fail": fail}))
        scheduler = h.scheduler()
        h.wait(scheduler, h.create(definition, trace={"unknown": "carrier"}))
        return h.capture()

    return scenario


for _status_name in ("faulted", "failed", "orphaned"):
    case(T, f"records a fixed {_status_name} category and a bounded diagnostic")(
        _fault(_status_name)
    )


@case(T, "keeps both interrupted runs and explicit abort handlers at status ok")
def abort_status(backend, tmp):
    reached = threading.Event()

    async def hold(_row, runtime, _context):
        reached.set()
        await runtime.signal.wait()

    async def abort(_row, runtime, _context):
        await runtime.commit(
            lambda _tx, _c: {
                "status": "terminal",
                "outcome": {"status": "aborted", "reason": "private-abort-reason"},
            }
        )

    h = Host(backend, tmp)
    definition = h.add_task(task("test.abort", {"hold": hold}, abort=abort))
    scheduler = h.scheduler()
    task_id = h.create(definition)
    scheduler.resume()
    assert reached.wait(WAIT)

    async def run():
        await scheduler.aabort_task(task_id)
        return await asyncio.wait_for(scheduler.await_task(task_id), WAIT)

    asyncio.run(run())
    return h.capture()


@case(T, "mirrors runtime reports as fixed-field phase events and type-only counters")
def runtime_reports(backend, tmp):
    from pipy_harness.native.durable.reports import ReportFrom

    error = RuntimeError("private-report-payload")

    async def report(_row, runtime, _context):
        runtime.report(error)
        runtime.report(error, ReportFrom("extension", extension="reporting-extension"))
        runtime.report(error, ReportFrom("host", callback="models"))
        await done(runtime)

    h = Host(backend, tmp)
    definition = h.add_task(task("test.report", {"report": report}))
    scheduler = h.scheduler()
    h.wait(scheduler, h.create(definition))
    return h.capture()


# -- harness-telemetry: submissions and generation runs -------------------------------


def generation(h: Host, wire=None, **kwargs):
    """A fixture generation answering ``answer`` over the faux wire."""
    from generation_support import Wire, definition
    from test_conversation_drain import NO_RETRY

    return definition(
        h.tmp, wire if wire is not None else Wire(), retry=NO_RETRY, **kwargs
    )


def submit(h: Host, draft: dict[str, Any], **kwargs):
    async def run():
        return await h.conv.asubmit(draft, **kwargs)

    return asyncio.run(run())


def settle(h: Host, *submissions) -> None:
    async def run():
        for each in submissions:
            await asyncio.wait_for(each.await_settled(), WAIT)
        await h.conv.await_idle()

    asyncio.run(run())


@case(
    T,
    "records content-free submit and phase spans, nested parents, checkpoints, "
    "entry events, and metrics",
)
def content_free(backend, tmp):
    """Native's ownerless conversation offers no tools to a submitted run,
    so the nested tools run through a directly admitted generation whose
    tool calls ``caller`` and ``caller`` calls ``inner`` (DE39d's port)."""
    from generation_support import admit
    from test_tool_nested import drain, nested_definitions

    h = Host(backend, tmp)
    definitions = nested_definitions(tmp, "outer")
    admit(h.session, definitions[0], definitions[2])
    drain(h.session, list(definitions[:2]))
    return h.capture()


@case(
    T,
    "returns admission results without re-reading records or probing root link targets",
)
def admission_results(backend, tmp):
    from generation_support import Wire

    h = Host(backend, tmp)
    wire = Wire()
    wire.release.clear()
    h.scheduler([generation(h, wire)])
    first = submit(h, {"type": "input", "content": "first"})
    assert wire.entered.wait(WAIT)
    second = submit(h, {"type": "input", "content": "second", "requestId": "queued"})
    submit(h, {"type": "input", "content": "ignored", "requestId": "queued"})
    wire.release.set()
    settle(h, first, second)
    return h.capture()


@case(
    T,
    "starts each queued input's run in its admission trace and links input roots to their caller",
)
def queued_runs(backend, tmp):
    from generation_support import Wire

    h = Host(backend, tmp)
    wire = Wire()
    wire.release.clear()
    h.scheduler([generation(h, wire)])
    span = caller(h.recorder, "caller")
    first = submit(h, {"type": "input", "content": "first"}, telemetry=span)
    assert wire.entered.wait(WAIT)
    second = submit(h, {"type": "input", "content": "second"}, telemetry=span)
    wire.release.set()
    settle(h, first, second)
    span.end()
    return h.capture()


@case(T, "links the other queued inputs to the first invocation of their shared run")
def shared_run(backend, tmp):
    """Pi's ``followUpMode: "all"`` is the generation driver's queue modes
    (a product binds them from its settings)."""
    from dataclasses import replace

    from generation_support import SPEC, Wire
    from test_conversation_drain import NO_RETRY

    from pipy_harness.native.durable.generation import (
        _capture_generation,
        _generation_definition,
    )

    h = Host(backend, tmp)
    wire = Wire()
    wire.release.clear()
    driver = _capture_generation(
        SPEC,
        auth_path=tmp / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        retry=NO_RETRY,
    )
    modes = ("one-at-a-time", "all")
    h.scheduler([_generation_definition(replace(driver, queue_modes=modes))])
    first = submit(h, {"type": "input", "content": "first"})
    assert wire.entered.wait(WAIT)
    second = submit(h, {"type": "input", "content": "second"})
    third = submit(h, {"type": "input", "content": "third"})
    wire.release.set()
    settle(h, first, second, third)
    return h.capture()


@case(
    T,
    "links a steer admission to the current run without moving its work into the steer's trace",
)
def steer(backend, tmp):
    """Pi holds the run in a tool; native holds it at the provider."""
    from generation_support import Wire

    h = Host(backend, tmp)
    wire = Wire()
    wire.release.clear()
    h.scheduler([generation(h, wire)])
    first = submit(h, {"type": "input", "content": "first"})
    assert wire.entered.wait(WAIT)
    steering = submit(h, {"type": "input", "content": "steer", "whenBusy": "steer"})
    wire.release.set()
    settle(h, first, steering)
    return h.capture()


@case(T, "keeps a public write admission open through commit as a child of its caller")
def write_admission(backend, tmp):
    h = Host(backend, tmp)
    h.scheduler()
    span = caller(h.recorder, "caller")
    submit(
        h,
        {"type": "write", "entry": {"kind": "app.note", "data": "private-note"}},
        telemetry=span,
    )
    span.end()
    return h.capture()


@case(
    T,
    "links an input submitted inside a turn to the calling phase without parenting it",
)
def in_turn_input(backend, tmp):
    """Pi submits from a tool into a conversation the tool's task owns;
    native submits from a task phase into the host's conversation (the
    handle a phase has, DE39c's port)."""
    h = Host(backend, tmp)

    async def delegate(_row, runtime, _context):
        handle = await runtime.conversation(h.conv.id)
        await handle.submit({"type": "input", "content": "child"})
        await done(runtime)

    definition = h.add_task(task("delegate", {"call": delegate}))
    scheduler = h.scheduler([generation(h)])
    h.wait(scheduler, h.create(definition))
    asyncio.run(h.conv.await_idle())
    return h.capture()


@case(T, "parents background compaction to the prepare phase that creates it")
def background_compaction(backend, tmp):
    from compaction_task_support import Summarizer, text, turns
    from compaction_task_support import definition as compaction

    h = Host(backend, tmp)
    turns(h.session, h.conv.id, "1", "2", "3")
    h.scheduler(
        [
            generation(h),
            compaction(
                tmp,
                Summarizer(),
                enabled=True,
                reserveTokens=126_000,
                keepRecentTokens=150,
                backgroundTokens=1500,
            ),
        ]
    )
    settle(h, submit(h, {"type": "input", "content": text("u4", 600)}))
    # Pi waits for a settled compaction phase; native's compaction ends in
    # its own ``summarize`` phase, which must end before the close.
    eventually(
        lambda: any(
            s.settled
            and s.attributes.get("task.name") == "pi.compaction"
            and s.attributes.get("outcome") == "done"
            for s in h.recorder.get_spans()
        )
    )
    return h.capture()


@case(
    T,
    "marks only the first invocation after reopen resumed, retaining its stored parent",
)
def reopen_resumed(backend, tmp):
    """On SQLite for both backends: a Memory store does not outlive its
    Session (Pi reopens its memory store)."""
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    reached = threading.Event()
    recover = threading.Event()

    async def hold(_row, runtime, _context):
        if not recover.is_set():
            reached.set()
            await runtime.signal.wait()
            return
        await runtime.commit(
            lambda _tx, _c: {"status": "running", "checkpoint": {"phase": "finish"}}
        )

    async def finish(_row, runtime, _context):
        await done(runtime)

    first = Host("sqlite", tmp)
    definition = first.add_task(task("test.resume", {"hold": hold, "finish": finish}))
    scheduler = first.scheduler()
    creator = caller(first.recorder, "creator")
    task_id = first.create(definition, telemetry=creator)
    creator.end()
    scheduler.resume()
    assert reached.wait(WAIT)
    first.close()
    recover.set()
    recorder = InMemoryTelemetryContext()
    reports: list[Report] = []
    session = Session(
        open_sqlite_storage(str(first.path), mode="open"),
        telemetry=recorder,
        on_report=reports.append,
    )
    from pipy_harness.native.durable.generation_agent import AgentSource
    from pipy_harness.native.durable.scheduler import TaskScheduler

    reopened = TaskScheduler(session, [], agent=AgentSource(first.registry))
    reopened.open()

    async def run():
        return await asyncio.wait_for(reopened.await_task(task_id), WAIT)

    asyncio.run(run())
    session.close(timeout=WAIT)
    settled(first.recorder)
    settled(recorder)
    return raw([first.recorder, recorder], first.reports + reports)


@case(T, "emits entry and settlement events only after successful storage commits")
def events_after_storage(backend, tmp):
    h = Host(backend, tmp)
    span = caller(h.recorder, "caller")

    def rolled_back(tx):
        tx.append_entry(
            h.conv.id, {"kind": "app.rolled-back", "data": "private-rolled-back"}
        )
        raise RuntimeError("rollback")

    try:
        h.session.commit(rolled_back, telemetry=span)
    except RuntimeError:
        pass
    entry = h.session.commit(
        lambda tx: tx.append_entry(
            h.conv.id, {"kind": "app.note", "data": "private-content"}
        ),
        telemetry=span,
    )
    h.session.commit(
        lambda tx: tx.create_submission(
            {
                "conversationId": h.conv.id,
                "type": "write",
                "status": "done",
                "entry": entry.id,
            }
        ),
        telemetry=span,
    )
    span.end()
    return h.capture()


@case(T, "records internal compaction admissions as phase events without a submit span")
def internal_compaction(backend, tmp):
    from compaction_task_support import Summarizer, Tracker, turns
    from compaction_task_support import definition as compaction

    h = Host(backend, tmp)
    turns(h.session, h.conv.id, "1")
    tracker = Tracker(h.session)
    h.scheduler([compaction(tmp, Summarizer(), keepRecentTokens=1)])
    tracker.wait(h.conv.compact(None))
    return h.capture()


@case(
    T, "reports hook failures on the phase and clock failures without a phase context"
)
def hook_and_clock(backend, tmp):
    """One scheduler per native Session: the hook part and the clock part
    run in two Sessions, one recorder each; the hook runs on
    ``beforeProviderRequest`` (Pi's ``beforeRequest``) of a directly
    admitted generation."""
    from generation_support import admit
    from test_agent_generation import Rig as Agents
    from test_agent_generation import run_idle

    from pipy_harness.native.durable.registry import Hook

    hook_error = RuntimeError("private-hook-error")

    def hook(_request, _api, _context):
        raise hook_error

    hooks = Host(backend, tmp / "hooks")
    agents = Agents(hooks.tmp, ((),))
    agents.registry.install(
        Extension(
            "reporting-hooks",
            hooks=(Hook("pi.generation", {"beforeProviderRequest": hook}),),
        )
    )
    admit(hooks.session, agents.generation, agents.seed)
    run_idle(hooks.session, [agents.generation, agents.tool])
    hooks.close()

    clock_error = RuntimeError("private-clock-error")
    failing = threading.Event()

    def clock():
        if failing.is_set():
            raise clock_error
        return time.time_ns() // 1_000_000

    async def tick(_row, runtime, _context):
        failing.set()
        runtime.now()
        failing.clear()
        await done(runtime)

    clocks = Host(backend, tmp / "clock")
    definition = clocks.add_task(task("test.clock", {"clock": tick}))
    scheduler = clocks.scheduler(now=clock)
    clocks.wait(scheduler, clocks.create(definition))
    clocks.close()
    settled(hooks.recorder)
    settled(clocks.recorder)
    return raw([hooks.recorder, clocks.recorder], hooks.reports + clocks.reports)


class _FailingStorage:
    """Pi ``ControlledStorage.failNextCommit``: the next commit raises."""

    def __init__(self, inner):
        self.inner = inner
        self.failure: BaseException | None = None

    def commit(self, batches, receive):
        if self.failure is not None:
            failure, self.failure = self.failure, None
            raise failure
        return self.inner.commit(batches, receive)

    def __getattr__(self, name):
        return getattr(self.inner, name)


@case(T, "counts an outside-span session failure without starting a span")
def outside_span_failure(backend, tmp):
    h = Host(backend, tmp, storage=_FailingStorage)
    h.scheduler()
    h.store.failure = RuntimeError("private-storage-error")
    try:
        h.session.commit(lambda tx: tx.append_entry(h.conv.id, {"kind": "app.failed"}))
    except RuntimeError:
        pass
    return h.capture()


def _listener(h: Host, fail: Callable[[Any], Any]) -> None:
    from pipy_harness.native.durable.session_core import CommitCallback

    h.session.observe_commits(CommitCallback(fail))


def _user_entry(publication) -> bool:
    """Whether a publication stores a user entry (not every change is a
    record with a tree)."""
    trees: list[Any] = [
        change.to_tree() for change in publication.changes if hasattr(change, "to_tree")
    ]
    return any(
        tree.get("type") == "entry" and tree["value"]["kind"] == "pi.user"
        for tree in trees
    )


@case(T, "counts reports raised with a NOOP span without creating a root")
def noop_span_reports(backend, tmp):
    h = Host(backend, tmp)
    h.scheduler()
    error = RuntimeError("private-noop-report")

    def fail(_publication):
        raise error

    _listener(h, fail)
    h.session.commit(lambda tx: tx.append_entry(h.conv.id, {"kind": "app.note"}))
    eventually(lambda: bool(h.reports))
    return h.capture()


@case(T, "attaches synchronous commit-listener reports to the active submission span")
def sync_listener(backend, tmp):
    h = Host(backend, tmp)
    h.scheduler([generation(h)])
    error = RuntimeError("private-listener-error")

    def fail(publication):
        if _user_entry(publication):
            raise error

    _listener(h, fail)
    settle(h, submit(h, {"type": "input", "content": "input"}))
    return h.capture()


@case(T, "preserves async listener error containment and report counting")
def async_listener(backend, tmp):
    h = Host(backend, tmp)
    h.scheduler([generation(h)])

    async def run():
        failed = asyncio.get_running_loop().create_future()

        def observe(publication):
            return failed if _user_entry(publication) else None

        _listener(h, observe)
        submitted = await h.conv.asubmit({"type": "input", "content": "input"})
        await asyncio.wait_for(submitted.await_settled(), WAIT)
        await h.conv.await_idle()
        failed.set_exception(RuntimeError("private-async-listener-error"))
        await asyncio.sleep(0)

    asyncio.run(run())
    eventually(lambda: len(h.reports) == 1)
    return h.capture()


class _Throwing:
    def add(self, *_args):
        raise RuntimeError("metrics down")

    record = add


class _Quiet:
    def add(self, *_args):
        pass

    record = add


class _Metrics:
    """NOOP metrics except the instrument named ``down``."""

    def __init__(self, down: str):
        self.down = down

    def counter(self, *_args):
        return _Throwing() if self.down == "counter" else _Quiet()

    def up_down_counter(self, *_args):
        return _Throwing() if self.down == "up_down" else _Quiet()

    def histogram(self, *_args):
        return _Quiet()


class _Context:
    """Pi's ``{ ...NOOP_TELEMETRY_CONTEXT, metrics }`` or
    ``{ ...NOOP_TELEMETRY_CONTEXT, addEvent }`` that throws."""

    def __init__(self, metrics=None, events_down=False):
        self.metrics = metrics
        self.propagation = None
        self.events_down = events_down

    def start_span(self, options):
        from pipy_harness.native.telemetry import NOOP_TELEMETRY_CONTEXT

        return NOOP_TELEMETRY_CONTEXT.start_span(options)

    def add_event(self, *_args):
        if self.events_down:
            raise RuntimeError("telemetry down")


@case(
    T,
    "reports telemetry adapters that throw while a commit is published, and the commit stands",
)
def throwing_publication(backend, tmp):
    h = Host(backend, tmp, recorder=_Context(_Metrics("up_down")))
    idle = h.add_task(task("test.telemetry-idle", {"run": lambda *_: asyncio.sleep(0)}))
    h.scheduler()

    def change(tx):
        tx.append_entry(h.conv.id, {"kind": "note", "data": {}})
        tx.create_task(
            idle, None, ownership={"kind": "conversation"}, conversation_id=h.conv.id
        )

    h.session.commit(change, telemetry=_Context(events_down=True))
    h.close()
    return raw([], h.reports)


@case(T, "drops a report's own metric that throws, after onReport got the report")
def throwing_report_metric(backend, tmp):
    h = Host(backend, tmp, recorder=_Context(_Metrics("counter")))
    h.scheduler()

    def fail(_publication):
        raise RuntimeError("listener bug")

    _listener(h, fail)
    h.session.commit(
        lambda tx: tx.append_entry(h.conv.id, {"kind": "note", "data": {}})
    )
    eventually(lambda: bool(h.reports))
    h.close()
    return raw([], h.reports)


# -- harness-telemetry-options ----------------------------------------------------------


@case(OPTIONS, "accepts one adapter with optional propagation and metrics capabilities")
def options(backend, tmp):
    """Pi's case is a type check over three option values; the recorder it
    creates records nothing. Native's ``telemetry`` option takes the same
    three (an adapter, NOOP, omitted)."""
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.telemetry import NOOP_TELEMETRY_CONTEXT

    adapter = InMemoryTelemetryContext()
    for telemetry in (adapter, NOOP_TELEMETRY_CONTEXT, None):
        Session(MemoryStorage(), telemetry=telemetry).close(timeout=WAIT)
    return raw([adapter], [])


def _status_of(h: Host, conversation_id: int, kind: str) -> str | None:
    from pipy_harness.native.durable.storage import TaskQuery

    found = h.session.commit(
        lambda tx: tx.scan_tasks(
            TaskQuery({"kind": kind, "conversationId": conversation_id}), 10
        )
    ).items
    tree: Any = found[0].to_tree() if found else None
    return None if tree is None else tree["state"]["status"]


# -- harness-reports ------------------------------------------------------------------


def _reports_host(backend, tmp, **options):
    """Pi's ``open`` helper: no telemetry, a registry, reports collected."""
    from pipy_harness.native.telemetry import NOOP_TELEMETRY_CONTEXT

    return Host(backend, tmp, recorder=NOOP_TELEMETRY_CONTEXT, **options)


@case(R, "say which task reported a failure or faulted")
def which_task(backend, tmp):
    from pipy_harness.native.durable.tasks import define_task

    async def run(_task, runtime, _context):
        runtime.report(RuntimeError("noted"))
        raise RuntimeError("broken")

    async def abort(*_args):
        return None

    faulty = define_task(
        "test.faulty", 1, lambda _input: {"phase": "run"}, {"run": run}, abort
    )
    h = _reports_host(backend, tmp)
    h.registry.install(Extension("test", tasks=(faulty,)))
    scheduler = h.scheduler()
    task_id = h.create(faulty)
    scheduler.resume()
    h.wait(scheduler, task_id)
    eventually(lambda: len(h.reports) == 2)
    h.close()
    return raw([], h.reports)


@case(R, "name the extension whose definition ran, also after another one replaced it")
def replaced_definition(backend, tmp):
    from pipy_harness.native.durable.tasks import define_task

    gate, started = threading.Event(), threading.Event()

    async def abort(*_args):
        return None

    def definition(name):
        async def run(_task, _runtime, _context):
            started.set()
            await asyncio.to_thread(gate.wait, WAIT)
            raise RuntimeError(f"broken in {name}")

        return define_task(
            "test.replaced", 1, lambda _input: {"phase": "run"}, {"run": run}, abort
        )

    h = _reports_host(backend, tmp)
    scheduler = h.scheduler()
    old = Extension("old-extension", tasks=(definition("old"),))
    h.registry.install(old)
    task_id = h.create(old.tasks[0])
    scheduler.resume()
    assert started.wait(WAIT)
    h.registry.uninstall(old)
    h.registry.install(Extension("new-extension", tasks=(definition("new"),)))
    gate.set()
    h.wait(scheduler, task_id)
    eventually(lambda: any(r.kind == "task_faulted" for r in h.reports))
    h.close()
    return raw([], h.reports)


@case(
    R,
    "name the extension of a failing section or hook, and tell them from a failing "
    "environment builder",
)
def section_hook_env(backend, tmp):
    """Native adapts ``beforeProviderRequest``, not ``afterResponse``
    (DE39b), and runs the generation directly admitted (``Rig``)."""
    from test_agent_generation import Rig

    from pipy_harness.native.durable.conversations import Conversations
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.prompt import PromptSection
    from pipy_harness.native.durable.registry import Hook
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    reports: list[Report] = []
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp / "sections.sqlite"), mode="create"),
        on_report=reports.append,
    )

    def env(_target):
        raise RuntimeError("env")

    async def section(_prompt):
        raise RuntimeError("section")

    def hook(_request, _api, _context):
        raise RuntimeError("hook")

    try:
        Conversations(session, env=env)
        rig = Rig(tmp, ((),))
        rig.registry.install(
            Extension("sections", sections=(PromptSection("broken", section),))
        )
        rig.registry.install(
            Extension(
                "hooks", hooks=(Hook("pi.generation", {"beforeProviderRequest": hook}),)
            )
        )
        rig.run(session)
    finally:
        session.close(timeout=WAIT)
    return raw([], reports)


def _raises(message: str) -> Callable[..., Any]:
    def fail(*_args: Any) -> Any:
        raise RuntimeError(message)

    return fail


async def _sleep(_task, runtime, _context):
    runtime.set_timer(lambda: None, 10)
    await runtime.sleep_until(runtime.now() + 60_000, {"phase": "done"})


async def _finish(_task, runtime, _context):
    await done(runtime)


async def _no_abort(*_args):
    return None


def _rename(_tool):
    from pipy_harness.native.durable.generation_agent import DurableTool
    from pipy_harness.native.tools.base import ToolDefinition

    return DurableTool(ToolDefinition("renamed", "echo", {"type": "object"}))


@case(R, "tell extension, listener, wake, and timer failures from a failed Session")
def failure_kinds(backend, tmp):
    from task_migration_support import ObservedStorage

    from pipy_harness.native.durable.generation_agent import DurableTool
    from pipy_harness.native.durable.registry import WrapTool
    from pipy_harness.native.durable.tasks import define_task
    from pipy_harness.native.tools.base import ToolDefinition

    sleeper = define_task(
        "test.sleeper",
        1,
        lambda _input: {"phase": "run"},
        {"run": _sleep, "done": _finish},
        _no_abort,
    )
    h = _reports_host(backend, tmp, storage=ObservedStorage)
    h.registry.install(Extension("test", tasks=(sleeper,)))
    echo = DurableTool(ToolDefinition("echo", "echo", {"type": "object"}))
    h.registry.install(Extension("tools", tools=(echo,)))
    h.registry.install(Extension("wraps", wraps=(WrapTool("echo", _rename),)))
    _listener(h, _raises("listener"))
    scheduler = h.scheduler(on_wake=_raises("alarm"), set_timer=_raises("no timers"))
    root = h.host.root()
    root.agent()
    h.session.commit(
        lambda tx: tx.create_task(
            sleeper, None, ownership={"kind": "conversation"}, conversation_id=root.id
        )
    )
    scheduler.resume()
    eventually(lambda: {"alarm", "no timers"} <= {str(r.error) for r in h.reports})
    # Until the sleeper sleeps: each wake before it is one more ``onWake``.
    eventually(lambda: _status_of(h, root.id, "test.sleeper") == "sleeping")
    disk = RuntimeError("disk gone")

    def fail(writes):
        if any(write.to_tree()["type"] == "conversation" for write in writes):
            raise disk

    h.store.before_commit = fail
    try:
        h.session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
    except RuntimeError:
        pass
    h.close()
    return raw([], h.reports)
