"""Phase spans, Pi durable 1.5.0 harness-telemetry.test.ts (DE39d).

Pi pins f9a26365: every ``pi.durable.phase`` span is a child of its task's
stored ``trace`` (extracted) or of the root, the first invocation of a task
loaded in this process is ``resumed``, a phase ends with its ``outcome`` and
a status (``task_<status>`` errors with a fixed message, decision 10), tool
phases name their resolved tool and the tool task's ID, a running phase
change records ``pi.durable.checkpoint``, a nested call answered from its
stored result ``pi.durable.replay``, and reports raised in a phase are its
events. Every recording is checked against the schema (decision 4).
"""

from __future__ import annotations

import asyncio
import inspect
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from compaction_task_support import Summarizer, text, turns
from compaction_task_support import definition as compaction
from generation_support import SPEC, Wire, definition, seed
from test_conversation_drain import MODEL, NO_RETRY
from test_tool_boundaries import isolated

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation import define_generation, message_entry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.reports import ReportFrom
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.durable.telemetry_schema import DURABLE_TELEMETRY_SCHEMA
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.telemetry import (
    InMemoryTelemetryContext,
    SpanOptions,
    SpanStatus,
)
from pipy_harness.native.telemetry.schema import validate_recording
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

SECRET = "private-phase-sentinel"
SECRET_CLASS = "PrivatePhaseSentinelError"
SECRET_KEY = "private-key-sentinel"
SECRET_TOOL = "private_tool_sentinel"
SECRET_NUMBER = 987654321
DONE = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
ABORTED = {"status": "terminal", "outcome": {"status": "aborted"}}
# A caller's span, as in DE39c's tests: a phase-shaped span the schema knows.
CREATOR = SpanOptions(
    "pi.durable.phase",
    {
        "task.id": 1,
        "task.name": "creator",
        "phase": "call",
        "kind": "run",
        "resumed": False,
    },
)
WAIT = 20


def spans_named(recorder, name="pi.durable.phase", **attributes):
    return [
        s
        for s in recorder.get_spans()
        if s.name == name
        and all(
            {**s.start_attributes, **s.end_attributes}.get(k) == v
            for k, v in attributes.items()
        )
    ]


def merged(span):
    return {**span.start_attributes, **span.end_attributes}


def events(span, name):
    return [e.attributes for e in span.events if e.name == name]


def eventually(check, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def settled(recorder):
    eventually(lambda: all(s.settled for s in recorder.get_spans()))


def check(recorder):
    spans, metrics = recorder.get_spans(), recorder.get_metrics()
    validate_recording(DURABLE_TELEMETRY_SCHEMA, spans, metrics)
    return spans, metrics


def content(recorder):
    """Everything durable composes: attributes, events, statuses, links and
    measurements (decision 10's sentinel surface)."""
    spans, metrics = check(recorder)
    return repr(
        [
            (s.start_attributes, s.end_attributes, s.events, s.status, s.links)
            for s in spans
        ]
        + [m.attributes for m in metrics]
    )


async def _aborted(_row, runtime, _context):
    await runtime.commit(lambda _tx, _current: ABORTED)


def task(name, phases, initial=None, abort=_aborted):
    first = next(iter(phases))
    return define_task(
        name,
        1,
        initial if initial is not None else lambda _input: {"phase": first},
        phases,
        abort,
    )


def done(runtime):
    return runtime.commit(lambda _tx, _current: DONE)


class Rig(SimpleNamespace):
    def scheduler(self, definitions, **options):
        made = TaskScheduler(self.session, list(definitions), **options)
        made.open()
        self.host.attach(made)
        self.made.append(made)
        return made

    def create(self, definition, input=None, *, telemetry=None):
        return self.session.commit(
            lambda tx: tx.create_task(
                definition,
                input,
                ownership={"kind": "conversation"},
                conversation_id=self.conv.id,
            ),
            telemetry=telemetry,
        )

    def wait(self, scheduler, task_id):
        async def run():
            return await asyncio.wait_for(scheduler.await_task(task_id), WAIT)

        return asyncio.run(run()).to_tree()


def make_rig(backend, tmp_path, *, session=None, recorder=None):
    recorder = recorder or InMemoryTelemetryContext()
    reports: list = []
    path = tmp_path / "phase.sqlite"
    if session is None:
        store = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(path), mode="create")
        )
        session = Session(store, telemetry=recorder, on_report=reports.append)
    host = Conversations(session)
    conv = host.create_conversation({"kind": "ownerless"}, agent=MODEL)
    return Rig(
        session=session,
        host=host,
        conv=conv,
        recorder=recorder,
        reports=reports,
        path=path,
        tmp=tmp_path,
        made=[],
    )


@pytest.fixture(params=["memory", "sqlite"])
def backend(request):
    return request.param


@pytest.fixture
def rig(backend, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    made = make_rig(backend, tmp_path)
    try:
        yield made
    finally:
        if made.session.failure is None and made.session.end is None:
            made.session.close(timeout=10)
        check(made.recorder)
        assert SECRET not in content(made.recorder)


# -- Pi "records content-free submit and phase spans, nested parents, ..." --------


def test_submit_and_generation_phases(rig):
    """The generation part of Pi's first case: a run's phases under its
    admission's submit span, the answer's settlement on a phase."""
    rig.scheduler([definition(rig.tmp, Wire(), retry=NO_RETRY)])

    async def run():
        draft = {"type": "input", "content": SECRET, "requestId": SECRET}
        submitted = await rig.conv.asubmit(draft)
        await asyncio.wait_for(submitted.await_settled(), WAIT)
        await rig.conv.await_idle()
        again = await rig.conv.asubmit({**draft, "content": "another"})
        return await submitted.astatus(), await again.astatus()

    row, again = asyncio.run(run())
    assert again == row
    settled(rig.recorder)
    submit = spans_named(rig.recorder, "pi.durable.submit")[0]
    assert submit.parent_context is None
    assert submit.end_attributes == {"submission.id": row["id"], "result": "placed"}
    assert row["trace"] == submit.context
    phases = spans_named(rig.recorder, **{"task.name": "pi.generation"})
    assert len(phases) >= 2
    assert phases[0].parent_context == submit.context
    assert phases[0].start_attributes == {
        "task.id": row["runId"],
        "task.name": "pi.generation",
        "phase": "prepare",
        "kind": "run",
        "attempt": 1,
        "resumed": False,
    }
    assert phases[0].end_attributes == {"outcome": "next=request"}
    assert merged(phases[-1])["outcome"] == "done"
    assert all(p.status == SpanStatus("ok") and p.settled for p in phases)
    assert {"entry.id": row["entry"], "entry.kind": "pi.user"} in events(
        submit, "pi.durable.entry"
    )
    assert {
        "submission.id": row["id"],
        "status": "done",
        "answer.entry_id": row["answer"],
    } in [a for p in phases for a in events(p, "pi.durable.submission")]
    assert rig.reports == []


def test_nested_tool_phases(rig):
    """Pi's first case, its tools: a nested call's phase is a child of its
    caller's; tool phases name the resolved tool and the tool task's ID,
    never the provider's call ID; the call phase records its checkpoint."""
    from generation_support import admit
    from test_tool_nested import drain, nested_definitions

    generation, tool, snapshot = nested_definitions(rig.tmp, "outer")
    conversation, _, _ = admit(rig.session, generation, snapshot)
    drain(rig.session, [generation, tool])
    settled(rig.recorder)
    tools = {}
    for span in spans_named(rig.recorder, **{"task.name": "pi.tool"}):
        tools.setdefault(merged(span)["tool.name"], span)
    caller, inner, keyed = tools["caller"], tools["inner"], tools["keyed"]
    assert inner.parent_context == caller.context
    assert keyed.parent_context == inner.context
    rows = {
        r.to_tree()["id"]: r.to_tree()
        for r in rig.session._owner.storage.scan_tasks(
            __import__(
                "pipy_harness.native.durable.storage", fromlist=["TaskQuery"]
            ).TaskQuery({}),
            100,
        ).items
    }
    for span in (caller, inner, keyed):
        task_id = span.start_attributes["task.id"]
        assert span.end_attributes["tool.call_id"] == str(task_id)
        assert rows[task_id]["trace"] == span.parent_context
    assert caller.start_attributes["phase"] == "call"
    # Native's tool task settles in its own phase (Pi's call phase ends
    # ``done``): the call phase goes on to it, the settle phase ends it.
    assert caller.end_attributes["outcome"] == "next=settle"
    calls = spans_named(rig.recorder, **{"tool.name": "caller"})
    assert merged(calls[-1])["outcome"] == "done"
    assert {"phase": "execute"} in events(caller, "pi.durable.checkpoint")
    # Every phase of a tool task carries the label its call resolved, the
    # settle phase too (it resolves nothing itself).
    for span in (caller, inner, keyed):
        task_id = span.start_attributes["task.id"]
        same = spans_named(rig.recorder, **{"task.id": task_id})
        assert {s.start_attributes["phase"] for s in same} >= {"call", "settle"}
        assert {merged(s)["tool.name"] for s in same} == {merged(span)["tool.name"]}
    generations = spans_named(rig.recorder, **{"task.name": "pi.generation"})
    assert any(merged(s)["outcome"] == "waiting" for s in generations)
    assert "call:0" not in content(rig.recorder)
    assert rig.reports == []


def test_a_tool_phase_that_faults_after_resolving_keeps_its_name(rig, monkeypatch):
    """A call that resolved its tool and then faulted (its argument
    preparation raised) ends named: the decision publishes the task
    terminal before the span ends, and the name stays on the invocation."""
    import test_tool_nested
    from generation_support import admit
    from test_tool_nested import drain, nested_definitions

    def refuse(_self, _raw):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(
        test_tool_nested.Caller, "prepare_arguments", refuse, raising=False
    )
    generation, tool, snapshot = nested_definitions(rig.tmp, "outer")
    admit(rig.session, generation, snapshot)
    drain(rig.session, [generation, tool])
    settled(rig.recorder)
    (faulted,) = spans_named(rig.recorder, **{"task.name": "pi.tool"})
    assert merged(faulted)["outcome"] == "faulted"
    assert faulted.end_attributes["tool.name"] == "caller"
    assert faulted.status == SpanStatus("error", "task_faulted", "Task faulted")
    assert [r.kind for r in rig.reports] == ["task_faulted"]
    rig.reports.clear()


def test_a_faulting_phase_settles_its_submission_on_the_phase(rig):
    """The decision commit of a phase that threw faults its run: the run's
    settlement is an event of that phase, like a runtime commit's."""
    rig.scheduler([definition(rig.tmp, Wire(failure=True), retry=NO_RETRY)])

    async def run():
        submitted = await rig.conv.asubmit({"type": "input", "content": SECRET})
        await asyncio.wait_for(submitted.await_settled(), WAIT)
        await rig.conv.await_idle()
        return await submitted.astatus()

    row = asyncio.run(run())
    assert row["status"] == "unanswered"
    settled(rig.recorder)
    (faulted,) = spans_named(rig.recorder, outcome="faulted")
    assert faulted.status == SpanStatus("error", "task_faulted", "Task faulted")
    assert events(faulted, "pi.durable.submission") == [
        {"submission.id": row["id"], "status": "unanswered"}
    ]
    assert [r.kind for r in rig.reports] == ["task_faulted"]


def test_phase_labels_use_the_registered_spelling():
    """A checkpoint phase that names a registered phase by another UTF-16
    spelling (a surrogate pair written as two lone surrogates) is labelled
    with the registered name; one the definition lacks is ``unresolved``."""
    from pipy_harness.native.durable.phase_telemetry import phase_label
    from pipy_harness.native.durable.task_values import identity

    registered = "go\U0001f600"
    names = {identity(registered): registered}
    assert phase_label(names, {"phase": "go\ud83d\ude00"}) == registered
    assert phase_label(names, {"phase": "other"}) == "unresolved"
    assert phase_label(names, {"phase": 1}) == "unresolved"
    assert phase_label(names, None) == "unresolved"


# -- Pi "records checkpoints only when the running phase changes" ----------------


def test_checkpoints_only_when_the_running_phase_changes(rig):
    async def call(_row, runtime, _context):
        for count, phase in ((1, "call"), (2, "call"), (2, "finish")):
            checkpoint = {"phase": phase, "count": count}
            await runtime.commit(
                lambda _tx, _c, cp=checkpoint: {"status": "running", "checkpoint": cp}
            )

    async def finish(_row, runtime, _context):
        await done(runtime)

    definition_ = task("test.checkpoint", {"call": call, "finish": finish})
    scheduler = rig.scheduler([definition_])
    task_id = rig.create(definition_)
    assert rig.wait(scheduler, task_id)["state"] == DONE
    settled(rig.recorder)
    recorded = [
        (e.name, e.attributes) for s in rig.recorder.get_spans() for e in s.events
    ]
    assert [r for r in recorded if r[0] == "pi.durable.checkpoint"] == [
        ("pi.durable.checkpoint", {"phase": "finish"})
    ]
    call_span, finish_span = spans_named(rig.recorder)
    assert call_span.end_attributes == {"outcome": "next=finish"}
    assert finish_span.end_attributes == {"outcome": "done"}


def test_a_respelled_running_phase_records_no_checkpoint(rig):
    """A commit that respells the running phase by another UTF-16 spelling
    (a surrogate pair as two lone surrogates) stays in the same phase:
    dispatch compares phases by identity, and so does the checkpoint."""
    registered = "go\U0001f600"

    async def go(_row, runtime, _context):
        respelled = {"phase": "go\ud83d\ude00", "count": 1}
        await runtime.commit(
            lambda _tx, _c: {"status": "running", "checkpoint": respelled}
        )
        await done(runtime)

    definition_ = task("test.respelled", {registered: go})
    scheduler = rig.scheduler([definition_])
    task_id = rig.create(definition_)
    assert rig.wait(scheduler, task_id)["state"] == DONE
    settled(rig.recorder)
    (span,) = spans_named(rig.recorder)
    assert span.start_attributes["phase"] == registered
    assert events(span, "pi.durable.checkpoint") == []


# -- Pi "parents background compaction to the prepare phase that creates it" -------


def test_background_compaction_is_parented_to_the_prepare_phase(rig):
    turns(rig.session, rig.conv.id, "1", "2", "3")
    background = {
        "enabled": True,
        "reserveTokens": 126_000,
        "keepRecentTokens": 150,
        "backgroundTokens": 1500,
    }
    rig.scheduler(
        [
            definition(rig.tmp, Wire(), retry=NO_RETRY),
            compaction(rig.tmp, Summarizer(), **background),
        ]
    )

    async def run():
        submitted = await rig.conv.asubmit(
            {"type": "input", "content": text("u4", 600)}
        )
        await asyncio.wait_for(submitted.await_settled(), WAIT)

    asyncio.run(run())
    eventually(
        lambda: any(
            s.settled
            for s in spans_named(rig.recorder, **{"task.name": "pi.compaction"})
        )
    )
    prepare = spans_named(
        rig.recorder, **{"task.name": "pi.generation", "phase": "prepare"}
    )[0]
    compacting = spans_named(rig.recorder, **{"task.name": "pi.compaction"})[0]
    assert compacting.parent_context == prepare.context
    task_id = compacting.start_attributes["task.id"]
    row = rig.session._owner.storage.task(task_id).to_tree()
    assert row["background"] is True and row["trace"] == prepare.context


# -- Pi "marks only the first invocation after reopen resumed, ..." --------------


def resuming(stop=None):
    async def hold(_row, runtime, _context):
        if stop is not None:
            stop(runtime)
            return
        await runtime.commit(
            lambda _tx, _c: {"status": "running", "checkpoint": {"phase": "finish"}}
        )

    async def finish(_row, runtime, _context):
        await done(runtime)

    return task("test.resume", {"hold": hold, "finish": finish})


def test_reopen_marks_only_the_first_invocation_resumed(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    reached = threading.Event()

    def blocking():
        async def hold(_row, runtime, _context):
            reached.set()
            await runtime.signal.wait()

        async def finish(_row, runtime, _context):
            await done(runtime)

        return task("test.resume", {"hold": hold, "finish": finish})

    first = make_rig("sqlite", tmp_path)
    definition_ = blocking()
    scheduler = first.scheduler([definition_])
    creator = first.recorder.start_span(CREATOR)
    task_id = first.create(definition_, telemetry=creator)
    creator.end()
    scheduler.resume()
    assert reached.wait(WAIT)
    before = first.session._owner.storage.task(task_id).to_tree()
    first.session.close(timeout=10)
    settled(first.recorder)

    storage = open_sqlite_storage(str(first.path), mode="open")
    recorder = InMemoryTelemetryContext()
    second = make_rig(
        "sqlite",
        tmp_path,
        session=Session(storage, telemetry=recorder),
        recorder=recorder,
    )
    try:
        scheduler = second.scheduler([resuming()])
        assert second.wait(scheduler, task_id)["state"] == DONE
        settled(recorder)
    finally:
        second.session.close(timeout=10)
    phases = spans_named(first.recorder, **{"task.name": "test.resume"})
    phases += spans_named(recorder)
    assert [p.start_attributes["resumed"] for p in phases] == [False, True, False]
    assert [p.start_attributes["attempt"] for p in phases] == [1, 1, 1]
    assert phases[0].end_attributes == {"outcome": "aborted"}
    assert phases[0].status == SpanStatus("ok")
    assert phases[1].end_attributes == {"outcome": "next=finish"}
    for phase in phases:
        assert phase.parent_context == before["trace"]
    check(first.recorder)
    check(recorder)


KILLED_CHILD = r"""
import os, signal, sys, threading
sys.path.insert(0, sys.argv[1])
from test_durable_telemetry_phase import CREATOR, resuming
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.telemetry import InMemoryTelemetryContext

def die(_runtime):
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay in the phase until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

recorder = InMemoryTelemetryContext()
session = Session(open_sqlite_storage(sys.argv[2], mode="create"), telemetry=recorder)
definition = resuming(die)
cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}).id)
creator = recorder.start_span(CREATOR)
session.commit(
    lambda tx: tx.create_task(
        definition, None, ownership={"kind": "conversation"}, conversation_id=cid
    ),
    telemetry=creator,
)
scheduler = TaskScheduler(session, [definition])
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the phase was not reached")
"""


def test_a_phase_killed_mid_phase_resumes_under_its_stored_parent(
    tmp_path, monkeypatch
):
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
    session = Session(open_sqlite_storage(str(path), mode="open"), telemetry=recorder)
    try:
        (record,) = session._owner.storage.scan_tasks(
            __import__(
                "pipy_harness.native.durable.storage", fromlist=["TaskQuery"]
            ).TaskQuery({}),
            10,
        ).items
        stored = record.to_tree()
        assert stored["state"]["status"] == "running" and "trace" in stored
        scheduler = TaskScheduler(session, [resuming()])
        scheduler.open()

        async def run():
            return await asyncio.wait_for(scheduler.await_task(stored["id"]), WAIT)

        assert asyncio.run(run()).to_tree()["state"] == DONE
        settled(recorder)
    finally:
        session.close(timeout=10)
    hold, finish = spans_named(recorder)
    assert hold.start_attributes["phase"] == "hold"
    assert hold.start_attributes["resumed"] is True
    assert finish.start_attributes["resumed"] is False
    assert hold.parent_context == finish.parent_context == stored["trace"]
    check(recorder)


# -- Pi "keeps both interrupted runs and explicit abort handlers at status ok" -----


def test_interrupted_runs_and_abort_handlers_keep_status_ok(rig):
    reached = threading.Event()

    async def hold(_row, runtime, _context):
        reached.set()
        await runtime.signal.wait()

    async def abort(_row, runtime, _context):
        await runtime.commit(
            lambda _tx, _c: {
                "status": "terminal",
                "outcome": {"status": "aborted", "reason": SECRET},
            }
        )

    definition_ = task("test.abort", {"hold": hold}, abort=abort)
    scheduler = rig.scheduler([definition_])
    task_id = rig.create(definition_)
    scheduler.resume()
    assert reached.wait(WAIT)

    async def run():
        await scheduler.aabort_task(task_id)
        return await asyncio.wait_for(scheduler.await_task(task_id), WAIT)

    assert asyncio.run(run()).to_tree()["state"]["outcome"]["status"] == "aborted"
    settled(rig.recorder)
    phases = spans_named(rig.recorder)
    assert [p.start_attributes["kind"] for p in phases] == ["run", "abort"]
    for span in phases:
        assert span.end_attributes == {"outcome": "aborted"}
        assert span.status == SpanStatus("ok")


# -- Pi "mirrors runtime reports as fixed-field phase events ..." ----------------


def test_runtime_reports_are_fixed_field_phase_events(rig):
    error = RuntimeError(SECRET)

    async def report(_row, runtime, _context):
        runtime.report(error)
        runtime.report(error, ReportFrom("extension", extension=SECRET))
        runtime.report(error, ReportFrom("host", callback="models"))
        await done(runtime)

    definition_ = task("test.report", {"report": report})
    scheduler = rig.scheduler([definition_])
    task_id = rig.create(definition_)
    rig.wait(scheduler, task_id)
    settled(rig.recorder)
    (span,) = spans_named(rig.recorder)
    assert events(span, "pi.durable.report") == [
        {"type": "task_error", "task.id": task_id},
        {"type": "extension_error", "extension": "unresolved", "task.id": task_id},
        {"type": "host_error", "task.id": task_id},
    ]
    assert [r.error for r in rig.reports] == [error, error, error]
    assert not spans_named(rig.recorder, "pi.durable.report")
    assert [
        (m.attributes, m.value)
        for m in rig.recorder.get_metrics()
        if m.name == "pi.durable.reports"
    ] == [
        ({"type": "task_error"}, 1),
        ({"type": "extension_error"}, 1),
        ({"type": "host_error"}, 1),
    ]


# -- Pi "reports hook failures on the phase and clock failures without ..." -------


def test_hook_failures_are_events_of_the_phase(rig):
    from generation_support import admit
    from test_agent_generation import Rig as Agents
    from test_agent_generation import run_idle

    hook_error = RuntimeError(SECRET)

    def hook(_request, _api, _context):
        raise hook_error

    agents = Agents(rig.tmp, ((),))
    agents.registry.install(
        Extension(
            "reporting-hooks",
            hooks=(Hook("pi.generation", {"beforeProviderRequest": hook}),),
        )
    )
    admit(rig.session, agents.generation, agents.seed)
    run_idle(rig.session, [agents.generation, agents.tool])
    settled(rig.recorder)
    (request,) = spans_named(
        rig.recorder, **{"task.name": "pi.generation", "phase": "request"}
    )
    assert {
        "type": "extension_error",
        "extension": "reporting-hooks",
        "task.id": request.start_attributes["task.id"],
    } in events(request, "pi.durable.report")

    assert [r.error for r in rig.reports] == [hook_error]
    assert [
        m.attributes
        for m in rig.recorder.get_metrics()
        if m.name == "pi.durable.reports"
    ] == [{"type": "extension_error"}]


def test_clock_failures_are_reported_without_a_phase_event(rig):
    clock_error = RuntimeError(SECRET)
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

    definition_ = task("test.clock", {"clock": tick})
    scheduler = rig.scheduler([definition_], now=clock)
    task_id = rig.create(definition_)
    rig.wait(scheduler, task_id)
    settled(rig.recorder)
    (span,) = spans_named(rig.recorder, **{"task.name": "test.clock"})
    assert span.events == []
    assert [r.error for r in rig.reports] == [clock_error]
    assert [
        m.attributes
        for m in rig.recorder.get_metrics()
        if m.name == "pi.durable.reports"
    ] == [{"type": "host_error"}]


# -- Pi "preserves async listener error containment and report counting" ----------


def test_async_listener_errors_are_contained_and_counted(rig):
    rig.scheduler([definition(rig.tmp, Wire(), retry=NO_RETRY)])

    async def run():
        failed = asyncio.get_running_loop().create_future()

        def observe(publication):
            if any(
                getattr(change, "to_tree", lambda: {})().get("type") == "entry"
                and change.to_tree()["value"]["kind"] == "pi.user"
                for change in publication.changes
            ):
                return failed
            return None

        rig.session.observe_commits(CommitCallback(observe))
        submitted = await rig.conv.asubmit({"type": "input", "content": "input"})
        await asyncio.wait_for(submitted.await_settled(), WAIT)
        await rig.conv.await_idle()
        failed.set_exception(RuntimeError(SECRET))
        await asyncio.sleep(0)

    asyncio.run(run())
    settled(rig.recorder)
    eventually(lambda: len(rig.reports) == 1)
    assert [r.kind for r in rig.reports] == ["listener_error"]
    assert [
        m.attributes
        for m in rig.recorder.get_metrics()
        if m.name == "pi.durable.reports"
    ] == [{"type": "listener_error"}]


# -- nested tool replay after a SIGKILL ------------------------------------------


def test_nested_replay_after_sigkill_records_the_replay_event(tmp_path, monkeypatch):
    """A SIGKILL after a nested call stored its result and before its
    caller's next commit: the caller's rerun gets the stored result
    (``pi.durable.replay`` with the tool's name) and the nested tool does
    not run again."""
    from test_tool_nested import drain, killed, nested_definitions
    from tool_support import counts

    isolated(monkeypatch, tmp_path)
    killed(tmp_path, "nested-terminal", "first")
    assert counts(tmp_path)["calls"] == 1
    generation, tool, _ = nested_definitions(tmp_path, "one")
    recorder = InMemoryTelemetryContext()
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open"),
        telemetry=recorder,
    )
    try:
        drain(session, [generation, tool])
        settled(recorder)
    finally:
        session.close(timeout=10)
    assert counts(tmp_path)["calls"] == 1
    caller = spans_named(recorder, **{"tool.name": "caller"})[0]
    assert caller.start_attributes["resumed"] is True
    assert events(caller, "pi.durable.replay") == [{"tool.name": "keyed"}]
    assert not spans_named(recorder, **{"tool.name": "keyed"})
    check(recorder)


# -- subagents (DE31) -------------------------------------------------------------


def test_subagent_runs_and_reporters_sit_in_the_tool_call_trace(
    tmp_path, monkeypatch, backend
):
    """A foreground subagent's run is admitted inside the tool's turn: its
    submit span is a root linked to the tool's phase and the child's phases
    are its children (Pi item 3). A background reporter, created in the
    tool's commit, runs its phases as children of the tool's phase."""
    import test_subagent_background as background
    from test_subagent_tool import ScriptWire, drain, start

    isolated(monkeypatch, tmp_path)
    recorder = InMemoryTelemetryContext()
    storage = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    session = Session(storage, telemetry=recorder)
    Conversations(session)
    try:
        defs, source = start(
            {"session": session, "storage": storage, "root": tmp_path}, ScriptWire()
        )
        drain(session, defs, source)
        settled(recorder)
    finally:
        session.close(timeout=10)
    (tool,) = spans_named(recorder, **{"tool.name": "subagent", "phase": "call"})
    (submit,) = spans_named(recorder, "pi.durable.submit")
    assert submit.parent_context is None
    assert [link.context for link in submit.links] == [tool.context]
    children = [
        s
        for s in spans_named(recorder, **{"task.name": "pi.generation"})
        if s.parent_context == submit.context
    ]
    assert children and children[0].start_attributes["phase"] == "prepare"
    check(recorder)

    root = tmp_path / "background"
    root.mkdir()
    recorder = InMemoryTelemetryContext()
    monkeypatch.setattr(
        background, "Session", lambda store: Session(store, telemetry=recorder)
    )
    harness = background.Harness(root, backend, background.ScriptWire())
    try:
        harness.start()
        harness.say(background.SPAWN)
        settled(recorder)
    finally:
        harness.close()
    (tool,) = spans_named(recorder, **{"tool.name": "subagent", "phase": "call"})
    reporters = spans_named(recorder, **{"task.name": "app.subagent-reporter"})
    assert reporters
    for span in reporters:
        assert span.parent_context == tool.context
    check(recorder)


# -- decision 10: sentinels ---------------------------------------------------------


SecretError = type(SECRET_CLASS, (RuntimeError,), {})


class Secretive:
    definition = ToolDefinition(
        "secretive",
        "secretive",
        {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "s": {"type": "string"}},
        },
    )

    def invoke(self, request, context):
        context.report_details({"s": SECRET})
        context.nested_tools.execute("thrower", {"s": SECRET}, key=SECRET_KEY)
        return ToolExecutionResult(
            request.tool_request_id,
            SECRET + " output",
            provider_correlation_id=request.provider_correlation_id,
            details={"s": SECRET},
        )


class Thrower:
    definition = ToolDefinition(
        "thrower",
        "thrower",
        {"type": "object", "properties": {"s": {"type": "string"}}},
    )

    def invoke(self, request, context):
        raise SecretError(SECRET)


def _reply(text_, calls):
    import json

    message: dict = {"content": text_}
    if calls:
        message["tool_calls"] = [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for name, arguments, call_id in calls
        ]
    return JsonResponse(
        200,
        {
            "choices": [
                {
                    "message": message,
                    "finish_reason": "tool_calls" if calls else "stop",
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        },
    )


class SecretWire:
    def __init__(self):
        self.calls = []

    def post_json(self, url, **kwargs):
        self.calls.append(kwargs)
        if any(m["role"] == "tool" for m in kwargs["body"]["messages"]):
            return _reply(SECRET + " answer", ())
        return _reply(
            SECRET,
            (
                ("secretive", {"x": 1, "s": SECRET}, SECRET + "-call"),
                (SECRET_TOOL, {"s": SECRET}, SECRET + "-other"),
            ),
        )


def secrets_task():
    async def fault(_row, _runtime, _context):
        raise SecretError(SECRET)

    async def orphan(_row, runtime, _context):
        await runtime.commit(
            lambda _tx, _c: {
                "status": "terminal",
                "outcome": {"status": "orphaned", "reason": SECRET},
            }
        )

    async def fail(_row, runtime, _context):
        await runtime.commit(
            lambda _tx, _c: {
                "status": "terminal",
                "outcome": {"status": "failed", "error": {"message": SECRET}},
            }
        )

    async def unknown(_row, runtime, _context):
        async def change(tx, _current):
            appended = tx.append_entry({"kind": SECRET, "data": SECRET})
            if inspect.isawaitable(appended):
                await appended
            return {"status": "running", "checkpoint": {"phase": SECRET}}

        await runtime.commit(change)

    async def counted(_row, runtime, _context):
        await done(runtime)

    return define_task(
        "test.secrets",
        1,
        lambda input: dict(input),
        {
            "fault": fault,
            "orphan": orphan,
            "fail": fail,
            "unknown": unknown,
            "counted": counted,
        },
        _aborted,
    )


SECRET_INPUTS = (
    {"phase": "fault"},
    {"phase": "orphan"},
    {"phase": "fail"},
    {"phase": "unknown"},
    {"phase": "counted", "attempt": SECRET_NUMBER},
    {"phase": "counted", "attempt": SECRET},
)
TRACE = {"sentinel-trace": SECRET}
LINK = {"sentinel-link": SECRET}


PLAIN = task("test.plain", {"go": lambda _r, runtime, _c: done(runtime)})


def stored_carriers(session):
    """A task holding a sentinel ``trace`` and sentinel run ``links``."""
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}).id)
    task_id = session.commit(
        lambda tx: tx.create_task(
            PLAIN,
            None,
            ownership={"kind": "conversation"},
            conversation_id=cid,
            trace=TRACE,
        )
    )

    def link(tx):
        row = tx.task(task_id).to_tree()
        tx.set_task({**row, "links": [LINK]})

    session.commit(link)
    return task_id


def secret_definitions(tmp_path, wire):
    generation = define_generation(
        SPEC,
        auth_path=tmp_path / "auth.json",
        env={},
        runtime_api_key=SECRET,
        http_client=wire,
        retry=NO_RETRY,
    )
    tool = define_tool_task(
        {
            "secretive": ToolRegistration(Secretive(), "fixture.s", "1", "safe"),
            "thrower": ToolRegistration(Thrower(), "fixture.t", "1", "unsafe"),
        },
        workspace_root=tmp_path,
    )
    return generation, tool, secrets_task()


def run_secrets(made, wire, carried):
    """A turn with nested tools, the secret tasks and a keyed submission,
    every sentinel of decision 10 in them; waits for all of it."""
    generation, tool, secrets = secret_definitions(made.tmp, wire)
    snapshot = snapshot_provider_request(
        replace(
            seed(made.tmp).request,
            system_prompt=SECRET,
            user_prompt=SECRET,
            available_tools=(Secretive.definition,),
        )
    )

    def admit(tx):
        tx.append_entry(
            made.conv.id, message_entry(AgentUserMessage(ProductContent(SECRET)))
        )
        return tx.create_task(
            generation,
            encode_canonical(snapshot),
            ownership={"kind": "conversation"},
            conversation_id=made.conv.id,
        )

    generation_id = made.session.commit(admit)
    ids = [made.create(secrets, value) for value in SECRET_INPUTS]
    # A stored task whose kind is a sentinel: no definition runs it.
    made.create(task(SECRET, {"go": lambda *_: None}))
    scheduler = made.scheduler([generation, tool, secrets, PLAIN])
    other = made.host.create_conversation({"kind": "ownerless"}, agent=MODEL)

    async def submit():
        return await other.asubmit(
            {"type": "input", "content": SECRET, "requestId": SECRET}
        )

    submitted = asyncio.run(submit())
    scheduler.resume()
    for task_id in (generation_id, carried, *ids):
        made.wait(scheduler, task_id)
    asyncio.run(asyncio.wait_for(submitted.await_settled(), WAIT))
    settled(made.recorder)


def test_no_sentinel_reaches_telemetry(backend, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "secrets.sqlite"
    recorder = InMemoryTelemetryContext()
    extracted = []
    original = recorder.extract

    def extract(carrier):
        extracted.append(carrier)
        return original(carrier)

    monkeypatch.setattr(recorder, "extract", extract)
    reports: list = []
    if backend == "sqlite":
        # A store whose task holds a trace and links, reopened.
        first = Session(open_sqlite_storage(str(path), mode="create"))
        carried = stored_carriers(first)
        first.close(timeout=10)
        storage = open_sqlite_storage(str(path), mode="open")
        session = Session(storage, telemetry=recorder, on_report=reports.append)
    else:
        session = Session(MemoryStorage(), telemetry=recorder, on_report=reports.append)
        carried = stored_carriers(session)
    wire = SecretWire()
    try:
        run_secrets(
            make_rig(backend, tmp_path, session=session, recorder=recorder),
            wire,
            carried,
        )
    finally:
        session.close(timeout=10)
    assert wire.calls and SECRET in repr(wire.calls)
    recorded = content(recorder)
    for sentinel in (SECRET, SECRET_CLASS, SECRET_KEY, SECRET_TOOL, str(SECRET_NUMBER)):
        assert sentinel not in recorded
    # The stored carriers reach the adapter only as ``extract``'s argument.
    assert {repr(TRACE), repr(LINK)} <= {repr(c) for c in extracted}
    assert any(r.kind == "task_faulted" for r in reports)
    check_secret_spans(recorder)


def check_secret_spans(recorder):
    phases = spans_named(recorder)
    statuses = {p.status for p in phases}
    assert statuses == {
        SpanStatus("ok"),
        SpanStatus("error", "task_faulted", "Task faulted"),
        SpanStatus("error", "task_failed", "Task failed"),
        SpanStatus("error", "task_orphaned", "Task orphaned"),
    }
    tools = spans_named(recorder, **{"task.name": "pi.tool"})
    assert {merged(s)["tool.name"] for s in tools} == {
        "secretive",
        "thrower",
        "unresolved",
    }
    for span in tools:
        assert merged(span)["tool.call_id"] == str(span.start_attributes["task.id"])
    counted = spans_named(recorder, **{"task.name": "test.secrets", "phase": "counted"})
    assert [s.start_attributes["attempt"] for s in counted] == [1, 1]
    assert "next=unresolved" in {merged(p).get("outcome") for p in phases}
    assert {"phase": "unresolved"} in [
        a for p in phases for a in events(p, "pi.durable.checkpoint")
    ]
    assert spans_named(recorder, **{"phase": "unresolved"})
    kinds = [
        a["entry.kind"]
        for s in recorder.get_spans()
        for a in events(s, "pi.durable.entry")
    ]
    assert "custom" in kinds
