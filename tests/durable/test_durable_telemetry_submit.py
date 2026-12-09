"""Public admission telemetry, Pi durable 1.5.0 harness-telemetry.test.ts."""

import asyncio
from types import SimpleNamespace

import pytest
from compaction_task_support import Summarizer, Tracker, turns
from compaction_task_support import definition as compaction
from generation_support import Wire, definition
from test_conversation_drain import MODEL, NO_RETRY
from test_task_creation import token

from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.telemetry_schema import DURABLE_TELEMETRY_SCHEMA
from pipy_harness.native.telemetry import (
    NOOP_TELEMETRY_CONTEXT,
    InMemoryTelemetryContext,
    SpanOptions,
    SpanStatus,
)
from pipy_harness.native.telemetry.schema import validate_recording

SECRET = "private-admission-sentinel"
NOTE = {"type": "write", "entry": {"kind": SECRET, "data": SECRET}}
CALLER = SpanOptions(
    "pi.durable.phase",
    {
        "task.id": 1,
        "task.name": "test",
        "phase": "call",
        "kind": "run",
        "resumed": False,
    },
)


def callers(recorder):
    """The spans these tests start or admit: everything but the phases the
    scheduler runs (DE39d), which ``run_phases`` groups by task."""
    return [
        s
        for s in recorder.get_spans()
        if s.name != "pi.durable.phase" or s.start_attributes["task.name"] == "test"
    ]


def run_phases(recorder):
    found: dict = {}
    for span in recorder.get_spans():
        if span.name == "pi.durable.phase" and span not in callers(recorder):
            found.setdefault(span.start_attributes["task.id"], []).append(span)
    return found


def check_run_phases(recorder, rows, first, follow, steer):
    """DE39d: each run's phases sit in its first admission's trace; the
    shared run's first invocation links the other queued input."""
    runs = run_phases(recorder)
    assert runs[rows[0]["runId"]] and runs[rows[1]["runId"]]
    for span in runs[rows[0]["runId"]]:
        assert span.parent_context == first.context and span.links == []
    for span in runs[rows[1]["runId"]]:
        assert span.parent_context == follow.context
        assert [link.context for link in span.links] == [steer.context]


class StorageProbe:
    def __init__(self, inner):
        self.inner = inner
        self.reads = 0
        self.before_commit = lambda: None

    def submission(self, sid):
        self.reads += 1
        return self.inner.submission(sid)

    def commit(self, batches, receive):
        self.before_commit()
        return self.inner.commit(batches, receive)

    def __getattr__(self, name):
        return getattr(self.inner, name)


@pytest.fixture(params=["memory", "sqlite"])
def rig(tmp_path, request):
    path = str(tmp_path / "run.db") if request.param == "sqlite" else None
    store = StorageProbe(
        open_sqlite_storage(path, mode="create") if path else MemoryStorage()
    )
    recorder = InMemoryTelemetryContext()
    reports = []
    session = Session(store, telemetry=recorder, on_report=reports.append)
    host = Conversations(session)
    conv = host.create_conversation({"kind": "ownerless"}, agent=MODEL)

    def attach(*definitions):
        scheduler = TaskScheduler(session, list(definitions))
        scheduler.open()
        host.attach(scheduler)
        return scheduler

    try:
        yield SimpleNamespace(
            session=session,
            conv=conv,
            attach=attach,
            store=store,
            recorder=recorder,
            reports=reports,
            path=path,
            tmp=tmp_path,
        )
    finally:
        if session.failure is None:
            session.close(timeout=5)
        spans, metrics = recorder.get_spans(), recorder.get_metrics()
        validate_recording(DURABLE_TELEMETRY_SCHEMA, spans, metrics)
        assert SECRET not in repr((spans, metrics))


def test_write_open_through_storage_and_listener(rig):
    caller = rig.recorder.start_span(CALLER)
    rig.attach()
    observations = []

    def observe():
        span = rig.recorder.get_spans()[-1]
        observations.append((span.settled, span.events))

    def fail(_publication):
        raise ValueError(SECRET)

    rig.session.observe_commits(CommitCallback(fail))
    rig.store.before_commit = observe
    submission = asyncio.run(rig.conv.asubmit(NOTE, telemetry=caller))
    caller.end()
    phase, span = rig.recorder.get_spans()
    row = submission.status()
    assert (False, []) in observations
    assert span.settled and span.parent_context == phase.context
    assert span.end_attributes == {"submission.id": row["id"], "result": "done"}
    assert row["trace"] == span.context
    assert [(e.name, e.attributes) for e in span.events] == [
        ("pi.durable.entry", {"entry.id": row["entry"], "entry.kind": "custom"}),
        ("pi.durable.submission", {"submission.id": row["id"], "status": "done"}),
        ("pi.durable.report", {"type": "listener_error"}),
    ]
    assert [r.kind for r in rig.reports] == ["listener_error"]
    assert [m.attributes for m in rig.recorder.get_metrics()] == [
        {"type": "listener_error"}
    ]


@pytest.mark.parametrize("asynchronous", [False, True])
def test_task_carriers_from_commit(rig, asynchronous):
    caller = rig.recorder.start_span(CALLER)
    t = token()
    kwargs = {"ownership": {"kind": "conversation"}, "conversation_id": rig.conv.id}
    variants = [{}, {"trace": None}, {"trace": {"host": "opaque"}}]

    async def create(tx):
        return [
            await tx.create_task(t, None, **kwargs, **variant) for variant in variants
        ]

    if asynchronous:
        ids = asyncio.run(rig.session.acommit(create, telemetry=caller))
    else:
        ids = rig.session.commit(
            lambda tx: [tx.create_task(t, None, **kwargs, **v) for v in variants],
            telemetry=caller,
        )
    caller.end()
    rows = [rig.store.task(i).to_tree() for i in ids]
    assert [r.get("trace") for r in rows] == [
        rig.recorder.get_spans()[0].context,
        None,
        {"host": "opaque"},
    ]
    assert "trace" not in rows[1]


def test_queued_runs_steer_and_dedup_without_reads(rig, monkeypatch):
    wire = Wire()
    wire.release.clear()
    rig.attach(definition(rig.tmp, wire, retry=NO_RETRY))
    caller = rig.recorder.start_span(CALLER)
    original_inject = rig.recorder.inject
    original_extract = rig.recorder.extract
    injections, extractions = [], []

    def inject(ctx):
        injections.append(ctx)
        return original_inject(ctx)

    def extract(carrier):
        extractions.append(carrier)
        return original_extract(carrier)

    monkeypatch.setattr(rig.recorder, "inject", inject)
    monkeypatch.setattr(rig.recorder, "extract", extract)

    async def run():
        async def submit(**kwargs):
            return await rig.conv.asubmit(
                {"type": "input", "content": SECRET, **kwargs}, telemetry=caller
            )

        first = await submit()
        try:
            assert await asyncio.to_thread(wire.entered.wait, 5)
            follow = await submit(requestId=SECRET)
            duplicate = await submit(requestId=SECRET)
            steer = await submit(whenBusy="steer")
            assert duplicate.id == follow.id
            assert rig.store.reads == 0
            with pytest.raises(DurableProductError):
                await rig.conv.asubmit({"type": "continue"}, telemetry=caller)
        finally:
            wire.release.set()
        for item in (first, follow, steer):
            await asyncio.wait_for(item.await_settled(), 10)
        await rig.conv.await_idle()
        return [await item.astatus() for item in (first, follow, steer)]

    rows = asyncio.run(run())
    caller.end()
    phase, first, follow, duplicate, steer, rejected = callers(rig.recorder)
    assert [s.end_attributes["result"] for s in (first, follow, duplicate, steer)] == [
        "placed",
        "queued",
        "queued",
        "queued",
    ]
    for s in (first, follow, duplicate, steer, rejected):
        assert s.parent_context is None and s.links[0].context == phase.context
    assert [link.context for link in steer.links] == [phase.context, first.context]
    assert rejected.status == SpanStatus("error") and rejected.end_attributes == {}
    assert rig.recorder not in injections and None not in extractions
    assert [r["trace"] for r in rows] == [first.context, follow.context, steer.context]
    assert rows[1]["runId"] == rows[2]["runId"] != rows[0]["runId"]
    check_run_phases(rig.recorder, rows, first, follow, steer)

    def verify(store):
        assert store.task(rows[0]["runId"]).to_tree()["trace"] == first.context
        task = store.task(rows[1]["runId"]).to_tree()
        assert task["trace"] == follow.context and task["links"] == [steer.context]
        assert [store.submission(r["id"]).to_tree() for r in rows] == rows

    verify(rig.store)
    if rig.path:
        rig.session.close(timeout=5)
        reopened = open_sqlite_storage(rig.path, mode="open")
        try:
            verify(reopened)
        finally:
            reopened.close()


@pytest.mark.parametrize("rollback", [True, False])
def test_provisional_admission_and_commit_have_distinct_spans(rig, rollback):
    rig.attach()
    caller = rig.recorder.start_span(CALLER)

    async def change(tx):
        sid = await rig.conv.asubmit_in(tx, NOTE)
        assert rig.recorder.get_spans()[-1].settled
        if rollback:
            raise ValueError(SECRET)
        return sid

    if rollback:
        with pytest.raises(ValueError, match=SECRET):
            asyncio.run(rig.conv.acommit(change, telemetry=caller))
    else:
        sid = asyncio.run(rig.conv.acommit(change, telemetry=caller))
        assert (
            rig.store.submission(sid).to_tree()["trace"]
            == rig.recorder.get_spans()[-1].context
        )
    caller.end()
    phase, submit = rig.recorder.get_spans()
    assert submit.parent_context == phase.context and submit.events == []
    assert [e.name for e in phase.events] == (
        [] if rollback else ["pi.durable.entry", "pi.durable.submission"]
    )


def test_noop_listener_and_outside_span_storage_failure(rig):
    def fail(*_args):
        raise RuntimeError(SECRET)

    rig.session.observe_commits(CommitCallback(fail))
    rig.conv.commit(
        lambda tx: tx.append_entry(rig.conv.id, NOTE["entry"]),
        telemetry=NOOP_TELEMETRY_CONTEXT,
    )
    rig.store.before_commit = fail
    with pytest.raises(RuntimeError):
        rig.conv.commit(lambda tx: tx.append_entry(rig.conv.id, NOTE["entry"]))
    assert rig.recorder.get_spans() == []
    assert [m.attributes for m in rig.recorder.get_metrics()] == [
        {"type": "listener_error"},
        {"type": "storage_failed"},
    ]


def test_internal_compaction_has_no_submit_span(rig):
    turns(rig.session, rig.conv.id, "1", "2", "3")
    tracker = Tracker(rig.session)
    rig.attach(compaction(rig.tmp, Summarizer()))
    task = rig.conv.compact(SECRET)
    assert tracker.wait(task)["outcome"]["status"] == "completed"
    assert not any(s.name == "pi.durable.submit" for s in rig.recorder.get_spans())


def test_cancelled_waiter_leaves_the_owned_admission_open(rig):
    import threading

    rig.attach()
    entered, release = threading.Event(), threading.Event()

    def hold():
        entered.set()
        assert release.wait(5)

    async def cancel_waiter():
        rig.store.before_commit = hold
        writing = asyncio.create_task(rig.conv.asubmit(NOTE))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            writing.cancel()
            with pytest.raises(asyncio.CancelledError):
                await writing
            (span,) = rig.recorder.get_spans()
            assert not span.settled and span.events == []
        finally:
            release.set()
            await rig.session.acommit(lambda _tx: None)

    asyncio.run(cancel_waiter())
    (span,) = rig.recorder.get_spans()
    assert span.settled and span.status == SpanStatus("ok")
    assert span.end_attributes["result"] == "done"
    assert [e.name for e in span.events] == [
        "pi.durable.entry",
        "pi.durable.submission",
    ]


def test_in_turn_continue_links_to_its_explicit_caller(rig):
    from test_conversation_handles import DONE, work

    caller = rig.recorder.start_span(CALLER)

    async def phase(_row, runtime, _context):
        handle = await runtime.conversation(rig.conv.id)
        admitted = await handle.submit({"type": "continue"}, telemetry=caller)
        assert admitted.id > 0

        async def change(tx, _row):
            await handle.submit_in(tx, NOTE)
            return DONE

        await runtime.commit(change, telemetry=caller)

    definition_ = work(phase)
    task = rig.conv.commit(
        lambda tx: tx.create_task(definition_, None, ownership={"kind": "conversation"})
    )
    scheduler = rig.attach(definition_)
    assert asyncio.run(scheduler.await_task(task)).to_tree()["state"] == DONE
    caller.end()
    phase_span, submit, write = callers(rig.recorder)
    (ran,) = run_phases(rig.recorder)[task]
    assert ran.start_attributes["task.name"] == definition_.name
    assert write.parent_context == phase_span.context and write.events == []
    assert [e.name for e in phase_span.events] == [
        "pi.durable.entry",
        "pi.durable.submission",
    ]
    assert submit.parent_context is None and [
        link.context for link in submit.links
    ] == [phase_span.context]
    assert submit.attributes["submission.type"] == "continue"
    assert submit.end_attributes["result"] == "placed"
    row = rig.store.submission(submit.end_attributes["submission.id"]).to_tree()
    assert (
        row["trace"]
        == rig.store.task(row["runId"]).to_tree()["trace"]
        == submit.context
    )


@pytest.mark.parametrize("asynchronous", [False, True])
def test_public_reset_is_a_write_admission(rig, asynchronous):
    caller = rig.recorder.start_span(CALLER)
    if asynchronous:
        record = asyncio.run(rig.conv.areset(SECRET, telemetry=caller))
    else:
        record = rig.conv.reset(SECRET, telemetry=caller)
    caller.end()
    phase, span = rig.recorder.get_spans()
    assert span.parent_context == phase.context
    assert span.attributes["submission.type"] == "write"
    assert span.end_attributes == {"submission.id": record.id, "result": "done"}
    assert span.events[0].attributes["entry.kind"] == "pi.reset"
    assert (
        record.to_tree()["trace"]
        == rig.store.submission(record.id).to_tree()["trace"]
        == span.context
    )


def test_invalid_conversation_id_never_reaches_adapter(rig):
    from pipy_harness.native.durable.conversation_reset import reset

    with pytest.raises((ValueError, TypeError)):
        reset(rig.session, SECRET)
    assert rig.recorder.get_spans() == []
