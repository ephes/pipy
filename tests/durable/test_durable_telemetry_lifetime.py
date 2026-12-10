"""Metric lifetime and telemetry containment, Pi durable 1.5.0 (DE39e).

Pi pins f9a26365: ``pi.durable.tasks.active`` counts a task in when it becomes
live in this scheduler (created, or loaded at open) and out at its terminal
publication, and the close listener counts every live task out, so the sum
is 0 after close and a reopen counts the live ones in again; each phase span
records one ``pi.durable.phase.duration``. A throwing adapter never changes
what is stored (decision 11): every adapter call is contained and reported
as ``host_error`` with callback ``telemetry``, the commit stands, views and
host observers advance, and a chaos adapter gives NOOP's stored state.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path

import pytest
from generation_support import Wire, definition
from telemetry_faults import AdapterDown, Faulty, carriers, chaos, dump, only, strip
from test_conversation_drain import MODEL, NO_RETRY
from test_durable_telemetry_phase import (
    CREATOR,
    DONE,
    KILLED_CHILD,
    WAIT,
    check,
    done,
    eventually,
    resuming,
    settled,
    spans_named,
    task,
)
from test_tool_boundaries import isolated

from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import RecordError
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery, TaskQuery
from pipy_harness.native.telemetry import (
    NOOP_TELEMETRY_CONTEXT,
    InMemoryTelemetryContext,
    SpanStatus,
)

ACTIVE = "pi.durable.tasks.active"
DURATION = "pi.durable.phase.duration"
TELEMETRY = ("host_error", "telemetry")
NOTE = {"type": "write", "entry": {"kind": "app.note", "data": {"n": 1}}}
SECRET = "private-lifetime-sentinel"
CLOCK_MS = 1_700_000_000_000


def clock():
    return CLOCK_MS


def gauge(recorder) -> dict[str, float]:
    """The ``tasks.active`` sum per label."""
    sums: Counter[str] = Counter()
    for m in recorder.get_metrics():
        if m.name == ACTIVE:
            sums[m.attributes["task"]] += m.value
    return dict(sums)


def durations(recorder):
    return [m for m in recorder.get_metrics() if m.name == DURATION]


def kinds(reports):
    return [(r.kind, r.callback) for r in reports]


def open_store(backend, path, mode="create"):
    if backend == "memory":
        return MemoryStorage()
    return open_sqlite_storage(str(path), mode=mode)


@pytest.fixture(params=["memory", "sqlite"])
def backend(request):
    return request.param


def blocking(name="test.hold"):
    """A task whose phase holds until its scheduler stops it."""
    reached = threading.Event()

    async def hold(_row, runtime, _context):
        reached.set()
        await runtime.signal.wait()

    return task(name, {"hold": hold}), reached


def quick(name="test.quick"):
    async def run(_row, runtime, _context):
        await done(runtime)

    return task(name, {"run": run})


def steps():
    async def first(_row, runtime, _context):
        await runtime.commit(
            lambda _tx, _c: {"status": "running", "checkpoint": {"phase": "second"}}
        )

    async def second(_row, runtime, _context):
        await done(runtime)

    return task("test.steps", {"first": first, "second": second})


def create(session, conv, made, telemetry=None):
    return session.commit(
        lambda tx: tx.create_task(
            made, None, ownership={"kind": "conversation"}, conversation_id=conv.id
        ),
        telemetry=telemetry,
    )


def wait(scheduler, task_id):
    async def run():
        return await asyncio.wait_for(scheduler.await_task(task_id), WAIT)

    return asyncio.run(run()).to_tree()


def live_counter(session, recorder):
    """After every publication (an own observer, after the scheduler's):
    the live tasks the publications showed and the gauge's sum."""
    live: set[int] = set()
    seen: list[tuple[int, float]] = []

    def follow(publication):
        for change in publication.changes:
            tree = change.to_tree()
            if tree.get("type") == "task":
                value = tree["value"]
                if value["state"]["status"] == "terminal":
                    live.discard(value["id"])
                else:
                    live.add(value["id"])
        seen.append((len(live), sum(gauge(recorder).values())))

    session._follow_commits(follow)
    return seen


# -- gauge lifetime ---------------------------------------------------------------


def test_gauge_follows_live_tasks_and_closes_to_zero(backend, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    recorder = InMemoryTelemetryContext()
    session = Session(
        open_store(backend, tmp_path / "gauge.sqlite"), telemetry=recorder
    )
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    (held, reached), ran = blocking(), quick()
    scheduler = TaskScheduler(session, [held, ran])
    scheduler.open()
    seen = live_counter(session, recorder)
    # One phase runs at a time: the quick task first, then the held one.
    finished = create(session, conv, ran)
    assert wait(scheduler, finished)["state"] == DONE
    holding = create(session, conv, held)
    assert reached.wait(WAIT)
    assert gauge(recorder) == {"test.hold": 1, "test.quick": 0}
    session.close(timeout=10)
    settled(recorder)
    assert seen and all(live == total for live, total in seen)
    assert gauge(recorder) == {"test.hold": 0, "test.quick": 0}
    assert [
        (m.attributes["task"], m.value)
        for m in recorder.get_metrics()
        if m.name == ACTIVE
    ] == [("test.quick", 1), ("test.quick", -1), ("test.hold", 1), ("test.hold", -1)]
    phases = spans_named(recorder)
    assert {p.start_attributes["task.id"] for p in phases} == {holding, finished}
    expected = Counter(
        (
            p.start_attributes["task.name"],
            p.start_attributes["phase"],
            p.end_attributes["outcome"],
        )
        for p in phases
    )
    measured = Counter(
        (m.attributes["task"], m.attributes["phase"], m.attributes["outcome"])
        for m in durations(recorder)
    )
    assert measured == expected
    assert all(m.value >= 0 and m.unit == "ms" for m in durations(recorder))
    _spans, metrics = check(recorder)
    for m in metrics:
        assert all(type(v) is str for v in m.attributes.values())
        assert set(m.attributes) <= {"task", "phase", "outcome", "type"}


def test_gauge_keeps_the_label_it_counted_after_unregistering(
    backend, tmp_path, monkeypatch
):
    """Decision 10: a registry change while a task is live cannot split
    the series; close counts it out under the label it counted it in."""
    isolated(monkeypatch, tmp_path)
    recorder = InMemoryTelemetryContext()
    session = Session(
        open_store(backend, tmp_path / "registry.sqlite"), telemetry=recorder
    )
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    registry = Registry()
    held, reached = blocking("app.held")
    registry.install(Extension("jobs", tasks=(held,)))
    scheduler = TaskScheduler(session, [], agent=AgentSource(registry))
    scheduler.open()
    create(session, conv, held)
    scheduler.resume()
    assert reached.wait(WAIT)
    registry.uninstall("jobs")
    scheduler.wake()
    session.close(timeout=10)
    settled(recorder)
    assert gauge(recorder) == {"app.held": 0}
    assert all(m.attributes.get("task") != "unresolved" for m in recorder.get_metrics())
    check(recorder)


def test_gauge_counts_live_tasks_again_after_reopen(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "reopen.sqlite"
    first = InMemoryTelemetryContext()
    session = Session(open_store("sqlite", path), telemetry=first)
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    (held, _reached), ran = blocking(), quick()
    scheduler = TaskScheduler(session, [held, ran])
    scheduler.open()
    finished = create(session, conv, ran)
    assert gauge(first) == {"test.quick": 1}
    assert wait(scheduler, finished)["state"] == DONE
    create(session, conv, held)
    create(session, conv, held)
    assert gauge(first) == {"test.hold": 2, "test.quick": 0}
    session.close(timeout=10)
    assert gauge(first) == {"test.hold": 0, "test.quick": 0}

    second = InMemoryTelemetryContext()
    session = Session(open_store("sqlite", path, "open"), telemetry=second)
    try:
        assert gauge(second) == {}
        TaskScheduler(session, [blocking()[0], quick()]).open()
        assert gauge(second) == {"test.hold": 2}
    finally:
        session.close(timeout=10)
    assert gauge(second) == {"test.hold": 0}
    check(first)
    check(second)


def test_gauge_and_resumed_parent_after_sigkill(tmp_path, monkeypatch):
    """A child SIGKILLed mid-phase (DE39d's child): the reopened scheduler
    counts its live task in, the first phase is ``resumed`` under the
    carrier stored before the kill, and the task's end counts it out."""
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "killed.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", KILLED_CHILD, str(Path(__file__).parent), str(path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    recorder = InMemoryTelemetryContext()
    session = Session(open_store("sqlite", path, "open"), telemetry=recorder)
    try:
        (record,) = session._owner.storage.scan_tasks(TaskQuery({}), 10).items
        stored = record.to_tree()
        assert stored["state"]["status"] == "running"
        scheduler = TaskScheduler(session, [resuming()])
        scheduler.open()
        assert gauge(recorder) == {"test.resume": 1}
        assert wait(scheduler, stored["id"])["state"] == DONE
        assert gauge(recorder) == {"test.resume": 0}
        settled(recorder)
    finally:
        session.close(timeout=10)
    assert gauge(recorder) == {"test.resume": 0}
    hold, finish = spans_named(recorder)
    assert hold.start_attributes["resumed"] is True
    assert hold.parent_context == finish.parent_context == stored["trace"]
    assert len(durations(recorder)) == 2
    check(recorder)


class _GaugeAdapter(InMemoryTelemetryContext):
    """An in-memory adapter whose ``tasks.active`` instrument can raise on
    its first increment or hold it until released."""

    def __init__(self, *, fail_first=False, hold_first=False):
        super().__init__()
        self.fail_first, self.hold_first = fail_first, hold_first
        self.entered, self.release = threading.Event(), threading.Event()
        self.calls = 0

    def up_down_counter(self, name, options=None):
        inner = super().up_down_counter(name, options)
        adapter = self

        class Instrument:
            def add(self, value, attributes=None):
                adapter.calls += 1
                if adapter.calls == 1 and adapter.fail_first:
                    raise RuntimeError("metrics down")
                if adapter.calls == 1 and adapter.hold_first:
                    adapter.entered.set()
                    assert adapter.release.wait(WAIT)
                inner.add(value, attributes)

        return Instrument()


def active(recorder):
    return [
        (m.attributes["task"], m.value)
        for m in recorder.get_metrics()
        if m.name == ACTIVE
    ]


def test_a_failed_increment_is_never_counted_out(backend, tmp_path, monkeypatch):
    """Review 1: only an increment that reached the adapter is matched by a
    decrement, so a throwing gauge cannot leave the sum below 0."""
    isolated(monkeypatch, tmp_path)
    adapter = _GaugeAdapter(fail_first=True)
    reports: list = []
    session = Session(
        open_store(backend, tmp_path / "failed.sqlite"),
        telemetry=adapter,
        on_report=reports.append,
    )
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    (held, _reached), ran = blocking(), quick()
    TaskScheduler(session, [held, ran]).open()
    create(session, conv, held)
    create(session, conv, ran)
    session.close(timeout=10)
    assert kinds(reports) == [TELEMETRY]
    assert active(adapter) == [("test.quick", 1), ("test.quick", -1)]
    assert gauge(adapter) == {"test.quick": 0}


def test_an_increment_without_metrics_is_never_counted_out(tmp_path, monkeypatch):
    """Review 2: a task counted in while the root had no ``metrics`` sent
    nothing, so close sends no decrement for it."""
    isolated(monkeypatch, tmp_path)

    class Late(InMemoryTelemetryContext):
        available = False

        @property
        def metrics(self):
            return self if self.available else None

    adapter = Late()
    session = Session(MemoryStorage(), telemetry=adapter)
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    (held, _reached), ran = blocking(), quick()
    TaskScheduler(session, [held, ran]).open()
    create(session, conv, held)
    adapter.available = True
    create(session, conv, ran)
    session.close(timeout=10)
    assert active(adapter) == [("test.quick", 1), ("test.quick", -1)]


def test_close_never_counts_out_before_the_count_in(tmp_path, monkeypatch):
    """Review 1: a close that runs while a publication is still sending a
    task's increment sends the decrement after it, never before."""
    isolated(monkeypatch, tmp_path)
    adapter = _GaugeAdapter(hold_first=True)
    session = Session(MemoryStorage(), telemetry=adapter)
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    (held, _reached) = blocking()
    TaskScheduler(session, [held]).open()
    creating = threading.Thread(target=create, args=(session, conv, held))
    creating.start()
    assert adapter.entered.wait(WAIT)
    closing = threading.Thread(target=session.request_close)
    closing.start()
    closing.join(WAIT)
    assert active(adapter) == []
    adapter.release.set()
    creating.join(WAIT)
    session.close(timeout=10)
    assert active(adapter) == [("test.hold", 1), ("test.hold", -1)]


def test_the_duration_ends_with_the_phase_not_its_span(monkeypatch, tmp_path):
    """Review 1: closing the span (attributes, status, their reports) is
    not part of the phase's duration."""
    from pipy_harness.native.durable import phase_telemetry

    isolated(monkeypatch, tmp_path)
    now = [0.0]
    monkeypatch.setattr(phase_telemetry, "perf_counter", lambda: now[0])

    class Slow(InMemoryTelemetryContext):
        def start_span(self, options):
            span = super().start_span(options)
            inner_set = span.set_attributes

            def set_attributes(attributes):
                now[0] += 3.0  # three seconds spent closing the span
                inner_set(attributes)

            span.set_attributes = set_attributes
            return span

    recorder = Slow()
    session = Session(MemoryStorage(), telemetry=recorder)
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    ran = quick()
    scheduler = TaskScheduler(session, [ran])
    scheduler.open()
    assert wait(scheduler, create(session, conv, ran))["state"] == DONE
    session.close(timeout=10)
    assert [m.value for m in durations(recorder)] == [0.0]


# -- containment (U35) ------------------------------------------------------------


class _Throwing:
    def __init__(self, message):
        self.message = message

    def add(self, *_args):
        raise RuntimeError(self.message)

    record = add


class _MetricsDown:
    """NOOP metrics except the instruments named in ``down``."""

    def __init__(self, *down):
        self.down = down

    def counter(self, *_args):
        return _Throwing("metrics down") if "counter" in self.down else _Noop()

    def up_down_counter(self, *_args):
        return _Throwing("metrics down") if "up_down" in self.down else _Noop()

    def histogram(self, *_args):
        return _Noop()


class _Noop:
    def add(self, *_args):
        pass

    def record(self, *_args):
        pass


class _Context:
    """NOOP_TELEMETRY_CONTEXT with other metrics, or an ``add_event`` that throws."""

    def __init__(self, metrics=None, events_down=False):
        self.metrics = metrics
        self.propagation = None
        self.events_down = events_down

    def start_span(self, options):
        return NOOP_TELEMETRY_CONTEXT.start_span(options)

    def add_event(self, *_args):
        if self.events_down:
            raise RuntimeError("telemetry down")


def test_throwing_adapters_while_a_commit_publishes_leave_it_standing(
    backend, tmp_path, monkeypatch
):
    """Pi "reports telemetry adapters that throw while a commit is
    published, and the commit stands"."""
    isolated(monkeypatch, tmp_path)
    reports: list = []
    session = Session(
        open_store(backend, tmp_path / "standing.sqlite"),
        telemetry=_Context(_MetricsDown("up_down")),
        on_report=reports.append,
    )
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    idle = task("test.telemetry-idle", {"run": lambda *_: asyncio.sleep(0)})
    scheduler = TaskScheduler(session, [idle])
    scheduler.open()
    shown: list = []
    delivered = threading.Event()

    async def view(call, _context):
        shown.append([e["id"] for e in call.value.thaw()["entries"]])
        delivered.set()

    watch = conv.watch()
    watch.start(view)
    hosts: list = []
    session.observe_commits(
        CommitCallback(lambda publication: hosts.append(publication.seq))
    )

    def change(tx):
        entry = tx.append_entry(conv.id, {"kind": "note", "data": {}})
        made = tx.create_task(
            idle, None, ownership={"kind": "conversation"}, conversation_id=conv.id
        )
        return entry.id, made

    entry, made = session.commit(change, telemetry=_Context(events_down=True))
    # The entry event, then the active-task metric; the report's own event
    # throws too and is dropped.
    assert kinds(reports) == [TELEMETRY, TELEMETRY]
    assert [str(r.error) for r in reports] == ["telemetry down", "metrics down"]
    eventually(lambda: len(hosts) == 1)
    eventually(lambda: bool(shown) and shown[-1] == [entry])
    assert session._owner.storage.task(made).to_tree()["state"]["status"] == "pending"
    watch.stop()
    session.close(timeout=10)
    assert session.failure is None


def test_a_throwing_report_metric_is_dropped_after_on_report(
    backend, tmp_path, monkeypatch
):
    """Pi "drops a report's own metric that throws, after onReport got the
    report"."""
    isolated(monkeypatch, tmp_path)
    reports: list = []
    session = Session(
        open_store(backend, tmp_path / "metric.sqlite"),
        telemetry=_Context(_MetricsDown("counter")),
        on_report=reports.append,
    )
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    bug = RuntimeError("listener bug")

    def fail(_publication):
        raise bug

    session.observe_commits(CommitCallback(fail))
    conv.commit(lambda tx: tx.append_entry(conv.id, {"kind": "note", "data": {}}))
    eventually(lambda: bool(reports))
    session.close(timeout=10)
    assert [r.error for r in reports] == [bug]
    assert [r.kind for r in reports] == ["listener_error"]


def test_a_stored_commit_keeps_its_events_when_an_own_observer_fails(
    backend, tmp_path, monkeypatch
):
    """Parity gap "stored entry after observer failure", telemetry half: the
    commit's events are recorded at publication, before the own observer
    that throws fails the Session; the stored entry stands."""
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "observer.sqlite"
    recorder = InMemoryTelemetryContext()
    reports: list = []
    session = Session(
        open_store(backend, path), telemetry=recorder, on_report=reports.append
    )
    conv = Conversations(session).create_conversation({"kind": "ownerless"})
    bug = RuntimeError("own observer")
    order: list = []

    def own(_publication):
        order.append(("own", [s.events[:] for s in recorder.get_spans()]))
        raise bug

    session._follow_commits(own)
    hosts: list = []
    session.observe_commits(CommitCallback(hosts.append))
    caller = recorder.start_span(CREATOR)
    # The commit stored: it resolves, and the observer's error fails the Session.
    entry = session.commit(
        lambda tx: tx.append_entry(conv.id, {"kind": "app.note", "data": {}}).id,
        telemetry=caller,
    )
    caller.end()
    assert session.failure is bug
    session.close(timeout=10)
    eventually(lambda: len(hosts) == 1)
    shown = [c.to_tree() for c in hosts[0].changes]
    entries = [c["value"] for c in shown if c["type"] == "entry"]
    if backend == "sqlite":
        stored = open_sqlite_storage(str(path), mode="open")
        entries = dump(stored)["entries"][conv.id]
        stored.close()
    assert [(e["id"], e["kind"]) for e in entries] == [(entry, "app.note")]
    (span,) = recorder.get_spans()
    events = [(e.name, e.attributes) for e in span.events]
    assert events[0] == (
        "pi.durable.entry",
        {"entry.id": entries[0]["id"], "entry.kind": "custom"},
    )
    # The entry event was recorded before the own observer ran.
    assert order[0][1][0][0].name == "pi.durable.entry"
    assert [r.kind for r in reports] == ["storage_failed"]
    assert reports[0].error is bug
    check(recorder)


# -- the shared scenario: call sites, the span guard and chaos --------------------


class Refused(Exception):
    pass


def scenario(backend, tmp, telemetry, caller):
    """Admissions, a sync reset, a refused commit and a task with two
    phases on one Session; the stored state read back after close."""
    path = tmp / "scenario.sqlite"
    if path.exists():
        path.unlink()
    reports: list = []
    store = open_store(backend, path)
    session = Session(store, telemetry=telemetry, on_report=reports.append, now=clock)
    host = Conversations(session)
    conv = host.create_conversation({"kind": "ownerless"}, agent=MODEL)
    published: list = []
    session.observe_commits(CommitCallback(lambda p: published.append(p.seq)))
    shown: list = []

    async def view(call, _context):
        shown.append([e["id"] for e in call.value.thaw()["entries"]])

    watch = conv.watch()
    watch.start(view)
    stepped = steps()
    scheduler = TaskScheduler(
        session, [definition(tmp, Wire(), retry=NO_RETRY), stepped], now=clock
    )
    scheduler.open()
    host.attach(scheduler)
    results: dict = {}

    async def admissions():
        submitted = await conv.asubmit(
            {"type": "input", "content": "hello"}, telemetry=caller
        )
        await asyncio.wait_for(submitted.await_settled(), WAIT)
        await conv.await_idle()
        results["input"] = await submitted.astatus()
        written = await conv.asubmit(NOTE, telemetry=caller)
        results["write"] = await written.astatus()
        with pytest.raises(RecordError):
            await conv.asubmit({"type": "write", "entry": "bad"}, telemetry=caller)

    asyncio.run(admissions())
    results["reset"] = conv.reset("handoff", telemetry=caller).to_tree()
    error = Refused(SECRET)

    def refuse(_tx):
        raise error

    with pytest.raises(Refused) as raised:
        session.commit(refuse, telemetry=caller)
    assert raised.value is error
    made = create(session, conv, stepped, telemetry=caller)
    results["task"] = wait(scheduler, made)
    stored_entries = [
        e.id
        for e in store.scan_entries(EntryQuery({"conversationId": conv.id}), 128).items
    ]
    eventually(lambda: bool(shown) and shown[-1] == sorted(stored_entries))
    watch.stop()
    state = dump(store) if backend == "memory" else None
    session.close(timeout=10)
    if backend == "sqlite":
        store = open_sqlite_storage(str(path), mode="open")
        state = dump(store)
        store.close()
    return {
        "results": results,
        "state": state,
        "published": len(published),
        "shown": shown[-1],
        "reports": reports,
        "failure": session.failure,
    }


def noop_run(backend, tmp):
    return scenario(backend, tmp, None, None)


def faulty_run(backend, tmp, plan):
    recorder = InMemoryTelemetryContext()
    adapter = Faulty(recorder, plan)
    caller = adapter.caller(CREATOR)
    outcome = scenario(backend, tmp, adapter, caller)
    caller._inner.end()
    # Durable ended every span it started (an ``end`` that raised leaves the
    # recording open, so the recorder's own settlement is no signal).
    eventually(lambda: all(span.ends for span in adapter.faults.started))
    return outcome, adapter


def first_difference(left, right, path=()):
    if type(left) is not type(right):
        return path, left, right
    if isinstance(left, dict):
        for key in sorted(set(left) | set(right), key=repr):
            if left.get(key) != right.get(key):
                return first_difference(left.get(key), right.get(key), (*path, key))
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return path, len(left), len(right)
        for i, (a, b) in enumerate(zip(left, right, strict=True)):
            if a != b:
                return first_difference(a, b, (*path, i))
        return None
    return None if left == right else (path, left, right)


def same_as_noop(outcome, baseline):
    assert outcome["failure"] is None
    assert first_difference(strip(outcome["state"]), strip(baseline["state"])) is None
    assert strip(outcome["state"]) == strip(baseline["state"])
    assert strip(outcome["results"]) == strip(baseline["results"])
    assert outcome["published"] == baseline["published"]
    assert outcome["shown"] == baseline["shown"]
    assert baseline["reports"] == []


def carriers_match(outcome, adapter):
    """Each stored carrier is one the adapter's ``inject`` returned, none
    one it refused; a phase whose ``extract`` raised ran under a root span,
    its task's stored carrier unchanged."""
    faults = adapter.faults
    for _field, stored in carriers(outcome["state"]):
        assert stored in faults.injected
        assert stored not in faults.refused
    traces = {t["id"]: t.get("trace") for t in outcome["state"]["tasks"]}
    for span in spans_named(adapter.recorder):
        if span.start_attributes["task.name"] == "creator":
            continue  # the test's own caller span
        stored = traces[span.start_attributes["task.id"]]
        if stored is None:
            assert span.parent_context is None
        elif span.parent_context is None:
            assert stored in faults.unextracted
        else:
            assert span.parent_context == stored


@pytest.fixture(scope="module")
def baselines(tmp_path_factory):
    found = {}
    for backend in ("memory", "sqlite"):
        tmp = tmp_path_factory.mktemp(f"noop-{backend}")
        found[backend] = noop_run(backend, tmp)
    return found


CALL_SITES = (
    "start_span",
    "set_attributes",
    "add_event",
    "add_link",
    "set_status",
    "end",
    "inject",
    "extract",
    "up_down_counter",
    "histogram",
)


@pytest.mark.parametrize("method", CALL_SITES)
def test_each_throwing_call_site_is_one_report_and_changes_nothing(
    backend, baselines, tmp_path, monkeypatch, method
):
    """Every adapter call durable makes, raising at each of its sites: one
    ``host_error``/``telemetry`` report per raise, the work ran once and its
    value or exception reached the caller (the scenario asserts both), the
    stored state equals NOOP's, and ``close`` completed."""
    isolated(monkeypatch, tmp_path)
    outcome, adapter = faulty_run(backend, tmp_path, only(method))
    throws = adapter.faults.throws[method]
    assert throws > 0
    assert kinds(outcome["reports"]) == [TELEMETRY] * throws
    assert all(type(r.error) is AdapterDown for r in outcome["reports"])
    same_as_noop(outcome, baselines[backend])
    carriers_match(outcome, adapter)
    # Durable ends each span it started exactly once; another end later
    # changes nothing and reports nothing.
    started = adapter.faults.started
    assert all(span.ends == 1 for span in started)
    assert bool(started) is (method != "start_span")
    if method != "end":  # an ``end`` that raised left its recording open
        before = repr(adapter.recorder.get_spans())
        for span in started:
            span._inner.end()
        assert repr(adapter.recorder.get_spans()) == before
    assert len(outcome["reports"]) == throws
    check(adapter.recorder)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_chaos_adapter_stores_what_noop_stores(
    backend, baselines, tmp_path, monkeypatch, seed
):
    isolated(monkeypatch, tmp_path)
    outcome, adapter = faulty_run(backend, tmp_path, chaos(seed))
    assert sum(adapter.faults.throws.values()) > 0
    assert outcome["reports"]
    assert {kinds([r])[0] for r in outcome["reports"]} == {TELEMETRY}
    assert len(outcome["reports"]) <= sum(adapter.faults.throws.values())
    same_as_noop(outcome, baselines[backend])
    carriers_match(outcome, adapter)
    assert all(span.ends == 1 for span in adapter.faults.started)
    check(adapter.recorder)


def test_conforming_adapter_records_every_site(
    backend, baselines, tmp_path, monkeypatch
):
    """With nothing raising, the scenario stores NOOP's state plus the
    carriers ``inject`` returned, and reports nothing."""
    isolated(monkeypatch, tmp_path)
    outcome, adapter = faulty_run(backend, tmp_path, only())
    assert outcome["reports"] == []
    same_as_noop(outcome, baselines[backend])
    carriers_match(outcome, adapter)
    assert carriers(outcome["state"])
    assert SECRET not in repr(adapter.recorder.get_spans())


BAD_CARRIERS = (
    {"traceparent": 42},
    ["traceparent"],
    # Distinct Python keys with one UTF-16 identity (an astral character and
    # its surrogate pair), built at runtime.
    {chr(0x1F600): "astral", chr(0xD83D) + chr(0xDE00): "surrogates"},
)


@pytest.mark.parametrize("bad", BAD_CARRIERS, ids=["number", "list", "utf16-twins"])
def test_a_malformed_inject_stores_no_carrier_and_reports_once(
    backend, tmp_path, monkeypatch, bad
):
    """An input, a write and a task its commit creates: each admission
    stores without a carrier or link, with one report."""
    outcome, _adapter = injecting(backend, tmp_path, monkeypatch, lambda: bad)
    assert carriers(outcome) == []
    assert kinds(outcome["reports"]) == [TELEMETRY] * 3


@pytest.mark.parametrize("empty", [None, {}], ids=["none", "empty"])
def test_an_empty_inject_stores_no_carrier_and_reports_nothing(
    backend, tmp_path, monkeypatch, empty
):
    outcome, _adapter = injecting(backend, tmp_path, monkeypatch, lambda: empty)
    assert carriers(outcome) == []
    assert outcome["reports"] == []


def injecting(backend, tmp_path, monkeypatch, value):
    isolated(monkeypatch, tmp_path)
    recorder = InMemoryTelemetryContext()
    adapter = Faulty(recorder, only())
    adapter.faults.inject_as = value
    reports: list = []
    session = Session(
        open_store(backend, tmp_path / "inject.sqlite"),
        telemetry=adapter,
        on_report=reports.append,
    )
    host = Conversations(session)
    conv = host.create_conversation({"kind": "ownerless"}, agent=MODEL)
    quiet, _reached = blocking()
    scheduler = TaskScheduler(session, [definition(tmp_path, Wire()), quiet])
    scheduler.open()
    host.attach(scheduler)
    caller = adapter.caller(CREATOR)

    async def admissions():
        submitted = await conv.asubmit(
            {"type": "input", "content": "hello"}, telemetry=caller
        )
        await asyncio.wait_for(submitted.await_settled(), WAIT)
        await conv.await_idle()
        await conv.asubmit(NOTE, telemetry=caller)

    asyncio.run(admissions())
    create(session, conv, quiet, telemetry=caller)
    state = dump(session._owner.storage)
    session.close(timeout=10)
    caller._inner.end()
    state["reports"] = reports
    return state, adapter


def test_spans_never_see_the_work_value_or_exception(backend, tmp_path, monkeypatch):
    """A phase that faults with a sentinel exception and a submission
    refused with one leave no sentinel in any recorded span."""
    isolated(monkeypatch, tmp_path)
    recorder = InMemoryTelemetryContext()
    reports: list = []
    arming = Arming(open_store(backend, tmp_path / "sentinel.sqlite"))
    session = Session(
        arming,
        telemetry=recorder,
        on_report=reports.append,
    )
    host = Conversations(session)
    conv = host.create_conversation({"kind": "ownerless"})
    secret_error = type(SECRET, (Exception,), {})

    async def fault(_row, _runtime, _context):
        raise secret_error(SECRET)

    faulting = task("test.fault", {"run": fault})
    scheduler = TaskScheduler(session, [faulting])
    scheduler.open()
    host.attach(scheduler)
    caller = recorder.start_span(CREATOR)
    made = create(session, conv, faulting, telemetry=caller)
    assert wait(scheduler, made)["state"]["outcome"]["status"] == "faulted"

    with pytest.raises(secret_error):
        conv.commit(lambda _tx: _raise(secret_error(SECRET)), telemetry=caller)
    # A submission whose storage refuses it with a sentinel exception.
    arming.armed = secret_error(SECRET)
    with pytest.raises(BaseException):  # noqa: B017 - the Session's failure

        async def submit():
            await conv.asubmit(NOTE, telemetry=caller)

        asyncio.run(submit())
    assert session.failure is not None
    caller.end()
    session.close(timeout=10)
    settled(recorder)
    submits = spans_named(recorder, "pi.durable.submit")
    assert submits[-1].status == SpanStatus("error")
    (phase,) = spans_named(recorder, **{"task.name": "test.fault"})
    assert phase.status == SpanStatus("error", "task_faulted", "Task faulted")
    assert SECRET not in repr(recorder.get_spans())
    assert SECRET not in repr(recorder.get_metrics())
    check(recorder)


def _raise(error):
    raise error


class Arming:
    """A Storage whose next commit raises ``armed`` once it is set."""

    def __init__(self, inner):
        self.inner = inner
        self.armed = None

    def commit(self, batches, receive):
        if self.armed is not None:
            raise self.armed
        return self.inner.commit(batches, receive)

    def __getattr__(self, name):
        return getattr(self.inner, name)
