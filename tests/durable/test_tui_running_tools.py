"""DE42t: the durable TUI draws a running tool round as Pi's TUI does.

Pi's coding agent adds a pending ``ToolExecutionComponent`` when a call
starts, shows each partial result in it (a ``bash`` output window, a
codemode call's nested calls) and turns it green or red with the result.
Pi durable keeps the running round in ``pi.live`` (``tools`` /
``nestedTools``), and example 21 shows a subagent call's child under the
call through ``details({conversationId})``. The opt-in durable TUI reads
the same committed facts through DE43f2's derived slots
(``CompletedSnapshot.tools`` / ``nested_tools``): the committed event
projection follows the running round (``live=True``), and the transcript
sink draws one pending row per running call with the call's current
committed output, which replaces the previous output (Pi's partial
results replace), its nested calls and the child conversation of a
subagent call. Every row appears once: live, after a reopen (the stored
progress of a cut call is painted once), and when the result settles it.
"""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import replace

import pytest
from generation_support import Wire, admit, definition, seed
from test_tool_boundaries import isolated as isolate
from test_tool_live_modes import SubagentWire, idle, until, view
from test_tui_transcript import Terminal

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.completed_projection import observe_completed
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.subagent_tool import SUBAGENT_TOOL, subagent_extension
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.native.ui.durable_transcript import attach_transcript, viewer_feed

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}


class Gate:
    def __init__(self):
        self.reported = threading.Event()
        self.release = threading.Event()
        self.nested_done = threading.Event()
        self.release_caller = threading.Event()


class Streaming:
    """Streams two lines in two reports, then waits for its release."""

    def __init__(self, gate, name="slow"):
        self.gate = gate
        self.definition = ToolDefinition(name, name, SCHEMA)
        self.second = threading.Event()

    def invoke(self, request, context):
        name = self.definition.name
        context.output_sink(f"{name} line 1\n")
        context.report_details({"step": 1})
        self.gate.reported.set()
        assert self.second.wait(20)
        context.output_sink(f"{name} line 2\n")
        context.report_details({"step": 2})
        assert self.gate.release.wait(20)
        return ToolExecutionResult(
            request.tool_request_id,
            f"{name} done",
            provider_correlation_id=request.provider_correlation_id,
        )


class Codemode:
    """A ``codemode`` call that makes one nested call, then waits."""

    definition = ToolDefinition("codemode", "codemode", SCHEMA)

    def __init__(self, gate):
        self.gate = gate

    def invoke(self, request, context):
        result = context.nested_tools.execute("slow", {"x": 2})
        self.gate.nested_done.set()
        assert self.gate.release_caller.wait(20)
        return ToolExecutionResult(
            request.tool_request_id,
            "codemode got " + result.content,
            provider_correlation_id=request.provider_correlation_id,
        )


class RoundWire(Wire):
    def __init__(self, names):
        super().__init__(names)
        self.names = names

    def post_json(self, url, **kwargs):
        self.tool_calls = (
            ()
            if any(m["role"] == "tool" for m in kwargs["body"]["messages"])
            else self.names
        )
        return super().post_json(url, **kwargs)


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture(name="rig")
def rig_fixture(tmp_path, monkeypatch, backend):
    isolate(monkeypatch, tmp_path)
    storage = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    session = Session(storage)
    Conversations(session)
    rig = {"session": session, "root": tmp_path, "gates": [], "ports": []}
    yield rig
    for gate in rig["gates"]:
        gate.release.set()
        gate.release_caller.set()
    for port in rig["ports"]:
        port.second.set()
    session.close(timeout=10)


def start(rig, names, *, subagent=None):
    """Run one round calling ``names`` (or the subagent example)."""
    gate = Gate()
    rig["gates"].append(gate)
    root = rig["root"]
    ports = {name: Streaming(gate, name) for name in ("slow", "slow2")}
    rig["ports"].extend(ports.values())
    registrations = {
        name: ToolRegistration(port, "fixture." + name, "1", "safe")
        for name, port in ports.items()
    }
    registrations["codemode"] = ToolRegistration(
        Codemode(gate), "fixture.codemode", "1", "safe"
    )
    tool = define_tool_task(registrations, workspace_root=root)
    if subagent is None:
        generation = definition(root, RoundWire(names))
        declared = tuple(r.port.definition for r in registrations.values())
        source = None
    else:
        registry: Registry = Registry()
        registry.install(subagent_extension())
        registry.install(
            Extension("coding", tools=(DurableTool(ports["slow"].definition),))
        )
        source = AgentSource(registry)
        generation = definition(root, subagent, agent=source)
        declared = (SUBAGENT_TOOL, ports["slow"].definition)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    session = rig["session"]
    conversation, _source, _task = admit(session, generation, snapshot)
    if subagent is not None:
        from generation_support import SPEC

        from pipy_harness.native.durable.agent import AgentChange, ModelRef
        from pipy_harness.native.durable.agent import configure as configure_agent

        change = AgentChange(model=ModelRef(SPEC.provider_name, SPEC.model_id))
        session.commit(lambda tx: configure_agent(tx, conversation, change))
    scheduler = TaskScheduler(session, [generation, tool], agent=source)
    scheduler.open()
    scheduler.resume()
    return conversation, gate, ports


class Screen:
    """A terminal transcript fed the way the read-only TUI feeds it."""

    def __init__(self, tmp_path, conversation):
        self.terminal = Terminal(tmp_path)
        self.feed = viewer_feed(
            conversation, self.terminal.sink, self.terminal.transcript
        )

    def apply(self, snapshot):
        self.feed.apply(snapshot)

    @property
    def pending(self):
        return self.terminal.transcript.pending_tool

    def tool_states(self):
        return [
            block.state
            for block in self.terminal.transcript.history_blocks
            if block[0] == "tool_box"
        ]


def progressed(session, conversation, count, text):
    """The view once ``count`` running slots hold output containing ``text``."""

    def ready():
        snapshot = view(session, conversation)
        shown = [
            s
            for s in snapshot.tools
            if s.status == "running"
            and s.progress is not None
            and text in s.progress.output
        ]
        return snapshot if len(shown) >= count else None

    return until(ready)


# -- a running call ------------------------------------------------------------------


def test_a_running_call_is_a_pending_row_with_its_current_output(rig, tmp_path):
    """The call's row is drawn when its task runs, holds the committed output
    (replaced by each later progress, never repeated), and is committed once
    with its result."""
    conversation, gate, ports = start(rig, ("slow",))
    session = rig["session"]
    assert gate.reported.wait(20)
    screen = Screen(tmp_path, conversation)
    first = progressed(session, conversation, 1, "slow line 1")
    screen.apply(first)
    row = screen.pending
    assert row is not None and row.tool_name == "slow" and row.result is None
    assert row.partial_output == "slow line 1\n"
    assert screen.tool_states() == []
    # The same committed state again changes nothing.
    screen.apply(view(session, conversation))
    assert screen.pending is row and row.partial_output == "slow line 1\n"
    ports["slow"].second.set()
    screen.apply(progressed(session, conversation, 1, "slow line 2"))
    assert screen.pending is row
    assert row.partial_output == "slow line 1\nslow line 2\n"
    gate.release.set()
    idle(rig)
    screen.apply(view(session, conversation))
    assert screen.pending is None
    (done,) = screen.tool_states()
    assert done is row
    assert done.result is not None and done.result.content == "slow done"
    assert done.partial_output == ""


def test_a_reopen_paints_the_running_row_once_then_its_result(rig, tmp_path):
    """A fresh screen over the stored state (a reopen's baseline) paints the
    running row once with the stored output; the settled state commits it
    once; a later reopen of the finished state draws one row."""
    conversation, gate, ports = start(rig, ("slow",))
    session = rig["session"]
    assert gate.reported.wait(20)
    running = progressed(session, conversation, 1, "slow line 1")
    reopened = Screen(tmp_path, conversation)
    reopened.apply(running)
    reopened.apply(running)
    assert reopened.pending is not None
    assert reopened.pending.partial_output == "slow line 1\n"
    ports["slow"].second.set()
    gate.release.set()
    idle(rig)
    final = view(session, conversation)
    reopened.apply(final)
    assert reopened.pending is None
    assert [s.tool_name for s in reopened.tool_states()] == ["slow"]
    later = Screen(tmp_path, conversation)
    later.apply(final)
    assert [s.tool_name for s in later.tool_states()] == ["slow"]
    assert later.pending is None


def test_a_parallel_round_draws_its_rows_in_call_order(rig, tmp_path):
    """Pi runs a parallel round's calls at once. Today's scheduler leaves
    the fixture's second call pending while the first runs, so the second
    running slot is synthetic (the first slot's progress with other
    output). The transcript has one live row, as the ordinary TUI: the
    first call's row is live, the second's waits with its latest output,
    and each result ends up under its own call, in call order."""
    conversation, gate, ports = start(rig, ("slow", "slow2"))
    session = rig["session"]
    real = progressed(session, conversation, 1, "slow line 1")
    first, second = real.tools
    assert (first.call_id, first.status) == ("call:0", "running")
    assert (second.call_id, second.task_id is not None) == ("call:1", True)

    def both(output):
        assert first.progress is not None
        progress = replace(first.progress, output=output)
        return replace(
            real,
            tools=(first, replace(second, status="running", progress=progress)),
        )

    screen = Screen(tmp_path, conversation)
    screen.apply(both("slow2 line 1\n"))
    assert screen.pending is not None and screen.pending.tool_name == "slow"
    assert screen.pending.partial_output == "slow line 1\n"
    screen.apply(both("slow2 line 1\nslow2 line 2\n"))
    assert screen.pending.tool_name == "slow"
    assert screen.pending.partial_output == "slow line 1\n"
    assert screen.tool_states() == []
    for port in ports.values():
        port.second.set()
    gate.release.set()
    idle(rig)
    screen.apply(view(session, conversation))
    assert screen.pending is None
    states = screen.tool_states()
    assert [(s.tool_name, s.result.content) for s in states] == [
        ("slow", "slow done"),
        ("slow2", "slow2 done"),
    ]


def test_a_waiting_row_becomes_live_with_its_latest_output(tmp_path):
    """The sink alone: a second call's start and progress wait while the
    first call's row is live; the first result makes the second row live
    with its latest output, before its own result."""
    from pipy_harness.native.agent.content import ProductContent, ToolPartialResult
    from pipy_harness.native.agent.events import (
        ToolCallCompleted,
        ToolCallStarted,
        ToolCallUpdated,
    )
    from pipy_harness.native.agent.messages import (
        AgentToolCall,
        AgentToolResultMessage,
    )

    terminal = Terminal(tmp_path)
    sink = terminal.sink
    transcript = terminal.transcript
    calls = [
        AgentToolCall(f"call:{i}", name, ProductContent("{}"))
        for i, name in enumerate(("slow", "slow2"))
    ]

    def result(call):
        return ToolCallCompleted(
            0,
            AgentToolResultMessage(
                "pipy-tool-" + call.provider_correlation_id.replace(":", "-"),
                call.tool_name,
                ProductContent(call.tool_name + " done"),
                call.provider_correlation_id,
            ),
        )

    sink.emit(ToolCallStarted(0, calls[0]))
    sink.emit(ToolCallStarted(0, calls[1]))
    sink.emit(ToolCallUpdated(0, calls[1], ToolPartialResult("old\n")))
    sink.emit(ToolCallUpdated(0, calls[1], ToolPartialResult("newest\n")))
    sink.emit(ToolCallUpdated(0, calls[0], ToolPartialResult("first\n")))
    assert transcript.pending_tool.tool_name == "slow"
    assert transcript.pending_tool.partial_output == "first\n"
    sink.emit(result(calls[0]))
    assert transcript.pending_tool.tool_name == "slow2"
    assert transcript.pending_tool.partial_output == "newest\n"
    sink.emit(result(calls[1]))
    assert transcript.pending_tool is None
    states = [b.state for b in transcript.history_blocks if b[0] == "tool_box"]
    assert [(s.tool_name, s.result.content) for s in states] == [
        ("slow", "slow done"),
        ("slow2", "slow2 done"),
    ]


# -- nested calls ----------------------------------------------------------------------


def test_a_codemode_call_shows_its_nested_call_while_it_runs(rig, tmp_path):
    """The running ``codemode`` row lists its nested call as the ordinary
    row does (unfinished, then ok), and keeps it with the result."""
    conversation, gate, ports = start(rig, ("codemode",))
    session = rig["session"]
    assert gate.reported.wait(20)
    screen = Screen(tmp_path, conversation)

    def nested_running():
        snapshot = view(session, conversation)
        return snapshot if snapshot.nested_tools else None

    screen.apply(until(nested_running))
    row = screen.pending
    assert row is not None and row.tool_name == "codemode"
    assert [(n.call_id, n.name, n.status) for n in row.nested_lines] == [
        ("call:0/1", "slow", "unfinished")
    ]
    ports["slow"].second.set()
    gate.release.set()
    assert gate.nested_done.wait(20)

    def nested_settled():
        snapshot = view(session, conversation)
        return (
            snapshot
            if snapshot.nested_tools and snapshot.nested_tools[0].status == "done"
            else None
        )

    screen.apply(until(nested_settled))
    assert [(n.call_id, n.status) for n in screen.pending.nested_lines] == [
        ("call:0/1", "ok")
    ]
    gate.release_caller.set()
    idle(rig)
    screen.apply(view(session, conversation))
    (done,) = screen.tool_states()
    assert done.result.content == "codemode got slow done"
    assert [(n.call_id, n.status) for n in done.nested_lines] == [("call:0/1", "ok")]


# -- a subagent call -------------------------------------------------------------------


def test_a_subagent_call_names_its_child_conversation(rig, tmp_path):
    """Pi example 21: a UI finds the child through the running call's
    details. The running row names the child conversation."""
    wire = SubagentWire()
    conversation, _gate, _ports = start(rig, (), subagent=wire)
    session = rig["session"]
    assert wire.child_entered.wait(20)

    def named():
        snapshot = view(session, conversation)
        slots = [
            s
            for s in snapshot.tools
            if s.progress is not None and s.progress.details is not None
        ]
        return snapshot if slots else None

    running = until(named)
    child = running.tools[0].progress.details.thaw()["conversationId"]
    screen = Screen(tmp_path, conversation)
    screen.apply(running)
    row = screen.pending
    assert row is not None and row.tool_name == "subagent"
    assert row.partial_output == f"Subagent conversation {child}\n"
    wire.child_release.set()
    idle(rig)
    screen.apply(view(session, conversation))
    assert screen.pending is None
    (done,) = screen.tool_states()
    assert done.result.content == "1, 2."


# -- the writer TUI's watch ------------------------------------------------------------


def test_the_writer_feed_paints_progress_from_its_watch(rig, tmp_path):
    """``attach_transcript`` (the writer TUI) follows the running round from
    its completed watch: the progress commit alone draws the row."""
    conversation, gate, ports = start(rig, ("slow",))
    session = rig["session"]
    terminal = Terminal(tmp_path)
    seen = threading.Event()

    async def watch_it():
        watch = await observe_completed(session, conversation)
        feed = attach_transcript(watch, terminal.sink, terminal.transcript)
        try:
            for _ in range(2000):
                row = terminal.transcript.pending_tool
                if row is not None and "slow line 1" in row.partial_output:
                    seen.set()
                    return
                await asyncio.sleep(0.01)
        finally:
            feed.stop()

    runner = threading.Thread(target=lambda: asyncio.run(watch_it()))
    runner.start()
    runner.join(40)
    assert not runner.is_alive()
    assert seen.is_set()
    ports["slow"].second.set()
    gate.release.set()
    idle(rig)


def test_no_tui_row_without_a_running_call(rig, tmp_path):
    """Defaults: a finished round replays start and result together; no
    pending row is left and no output is drawn twice."""
    conversation, gate, ports = start(rig, ("slow",))
    ports["slow"].second.set()
    gate.release.set()
    idle(rig)
    screen = Screen(tmp_path, conversation)
    screen.apply(view(rig["session"], conversation))
    assert screen.pending is None
    (done,) = screen.tool_states()
    assert done.result.content == "slow done"


# -- the process: a slow tool, SIGKILL of the TUI while it runs, one reopen -----------

SLOW = r"""
import sqlite3
from pathlib import Path
root=Path(sys.argv[1]);sys.path.insert(0,sys.argv[2])
from generation_support import SPEC
from tool_support import CountedWire,database
from pipy_harness.sdk import DurableProviderProfile
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.tools.base import ToolDefinition,ToolExecutionResult
database(root)
class Slow:
    definition=ToolDefinition('slow','slow',{'type':'object','properties':{'x':{'type':'integer'}}})
    def invoke(self,request,context):
        with sqlite3.connect(root/'effects.sqlite') as db:
            db.execute('INSERT INTO calls VALUES (?,?,?)',('slow',context.call_key,'{}'))
            n=db.execute('SELECT COUNT(*) FROM calls').fetchone()[0]
        context.output_sink(f'progress-of-attempt-{n}\n')
        say('running',attempt=n)
        assert command()=='release'
        return ToolExecutionResult(request.tool_request_id,f'slow-result-{n}',
            provider_correlation_id=request.provider_correlation_id)
registry={'slow':ToolRegistration(Slow(),'fixture.slow','1','safe')}
"""


def _slow_program():
    from test_tui_process import LAUNCH, MARKED, PRELUDE

    wire = (
        "\nwire=Marked(root,names=('slow',))\n"
        "profile=DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},"
        "runtime_api_key='fixture-key',http_client=wire)\n"
    )
    return PRELUDE + SLOW + MARKED + wire + LAUNCH


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX PTY acceptance")
def test_kill_while_a_slow_tool_runs_reopen_paints_its_row_once(tmp_path):
    """The running row shows the tool's committed output while it runs; a
    SIGKILL of the TUI there, then one reopen: the stored running row is
    painted from the baseline, the replay-safe call runs again and its new
    output replaces the old one in the same row, and the final screen shows
    one row with one result and the answer once."""
    import signal

    from test_tui_process import TuiChild, screen_rows
    from tool_support import counts

    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    program = _slow_program()
    child = TuiChild(program, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"(new store)")
        child.type("prompt A\r")
        assert child.event() == {
            "event": "running",
            "pid": child.process.pid,
            "attempt": 1,
        }
        child.wait_for(b"progress-of-attempt-1")
        lines = screen_rows(child)
        assert [line for line in lines if "progress-of-attempt-1" in line]
        assert not [line for line in lines if "slow-result" in line]
        os.kill(child.process.pid, signal.SIGKILL)
        assert child.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        child.close()
    assert counts(tmp_path)["calls"] == 1

    child = TuiChild(program, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        start = len(child.captured())
        # The baseline paints the stored running row before the rerun.
        painted = child.wait_for(b"progress-of-attempt-1", after=start)
        rerun = child.event()
        assert (rerun["event"], rerun["attempt"]) == ("running", 2)
        child.wait_for(b"progress-of-attempt-2", after=painted)
        running = screen_rows(child)
        assert len([line for line in running if "progress-of-attempt" in line]) == 1
        os.write(child.commands, b"release\n")
        child.ready_after(b"answer-for A")
        child.type("\x04")
        assert child.exited() == 0
        final = screen_rows(child)
    finally:
        child.close()
    assert len([line for line in final if "prompt A" in line]) == 1
    assert len([line for line in final if "slow-result-2" in line]) == 1
    assert not [line for line in final if "slow-result-1" in line]
    assert not [line for line in final if "progress-of-attempt" in line]
    assert len([line for line in final if "answer-for A" in line]) == 1
    assert counts(tmp_path)["calls"] == 2
    assert not list(tmp_path.rglob("*.jsonl"))
    (tmp_path / "tui-running-row-proof.json").write_text(
        __import__("json").dumps({"running": running, "final": final}, indent=2)
    )
