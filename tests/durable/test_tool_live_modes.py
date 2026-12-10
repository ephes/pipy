"""DE43f2: tool progress, nested calls and subagent calls across the modes.

Pi durable v1.5.0 shows a running round in the conversation's ``pi.live``
document (``harness/live.ts``: ``tools`` and ``nestedTools``): one slot per
call of the current round with its status, the retained running output, the
last ``details()`` value and its diagnostics; one slot per nested call of a
running call, with its arguments and, once done, a summary, removed when its
caller settles. A subagent call is such a slot whose details name the child
conversation. Native keeps the same facts in the tool tasks' ``pi.tool.progress``
and ``pi.tool.nested-call`` documents, so the completed view derives the slots
from them (``CompletedSnapshot.tools`` / ``nested_tools``), and the RPC event
projection (``live=True``) writes ``tool_execution_start`` when a call starts,
``tool_execution_update`` for each committed progress and, for nested calls,
the ordinary events with ``parentToolCallId``.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import Wire, admit, definition, seed
from test_durable_rpc import client  # noqa: F401
from test_tool_boundaries import isolated as isolate
from test_tool_conversations import tasks

from pipy_harness.durable_rpc import CommittedEventWriter
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.automation.jsonl import JsonlWriter
from pipy_harness.native.durable.completed_projection import observe_completed
from pipy_harness.native.durable.completed_values import capture
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.generation_tasks import TOOL_NAME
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
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}


class Gate:
    """Where a fixture tool reports and waits; ``kill`` cuts the process
    right after the progress commit (the hook blocks after the kill)."""

    def __init__(self, kill=False):
        self.reported = threading.Event()
        self.release = threading.Event()
        self.nested_done = threading.Event()
        self.release_caller = threading.Event()
        self.kill = kill
        self.runs = 0


class Slow:
    """Streams a line and reports details, then waits for its release."""

    def __init__(self, gate, name="slow"):
        self.gate = gate
        self.definition = ToolDefinition(name, name, SCHEMA)

    def invoke(self, request, context):
        self.gate.runs += 1
        context.output_sink("line 1\n")
        context.report_details({"step": 1})
        if self.gate.kill:
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")
        self.gate.reported.set()
        assert self.gate.release.wait(20)
        return ToolExecutionResult(
            request.tool_request_id,
            "slow done",
            provider_correlation_id=request.provider_correlation_id,
            details={"step": 2},
        )


class Caller:
    """Calls ``slow`` as a nested call, then waits before it returns."""

    definition = ToolDefinition("caller", "caller", SCHEMA)

    def __init__(self, gate):
        self.gate = gate

    def invoke(self, request, context):
        result = context.nested_tools.execute("slow", {"x": 2})
        self.gate.nested_done.set()
        assert self.gate.release_caller.wait(20)
        return ToolExecutionResult(
            request.tool_request_id,
            "caller got " + result.content,
            provider_correlation_id=request.provider_correlation_id,
        )


class RoundWire(Wire):
    """Calls ``names`` in the first request, answers once results came."""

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


def definitions(root, gate, names, *, subagent=None):
    tools = {
        "slow": ToolRegistration(Slow(gate), "fixture.slow", "1", "safe"),
        "caller": ToolRegistration(Caller(gate), "fixture.caller", "1", "safe"),
    }
    tool = define_tool_task(tools, workspace_root=root)
    if subagent is None:
        generation = definition(root, RoundWire(names))
        declared = tuple(t.port.definition for t in tools.values())
        source = None
    else:
        registry: Registry = Registry()
        registry.install(subagent_extension())
        registry.install(
            Extension("coding", tools=(DurableTool(Slow(gate).definition),))
        )
        source = AgentSource(registry)
        generation = definition(root, subagent, agent=source)
        declared = (SUBAGENT_TOOL, Slow(gate).definition)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    return [generation, tool], source, snapshot


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture(name="rig")
def rig_fixture(tmp_path, monkeypatch, backend):
    isolate(monkeypatch, tmp_path)
    path = tmp_path / "session.sqlite"
    storage = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(path), mode="create")
    )
    session = Session(storage)
    Conversations(session)
    rig = {"session": session, "storage": storage, "path": path, "root": tmp_path}
    yield rig
    for gate in rig.get("gates", ()):
        gate.release.set()
        gate.release_caller.set()
    rig["session"].close(timeout=10)


def start(rig, names, gate, *, subagent=None):
    rig.setdefault("gates", []).append(gate)
    defs, source, snapshot = definitions(rig["root"], gate, names, subagent=subagent)
    session = rig["session"]
    conversation, _source, _task = admit(session, defs[0], snapshot)
    if subagent is not None:
        from generation_support import SPEC

        from pipy_harness.native.durable.agent import AgentChange, ModelRef
        from pipy_harness.native.durable.agent import configure as configure_agent

        change = AgentChange(model=ModelRef(SPEC.provider_name, SPEC.model_id))
        session.commit(lambda tx: configure_agent(tx, conversation, change))
    scheduler = TaskScheduler(session, defs, agent=source)
    rig["scheduler"] = scheduler
    scheduler.open()
    scheduler.resume()
    rig["conversation"] = conversation
    return conversation


def view(session, conversation):
    storage = session._owner.storage
    return session.read_on_line(lambda: capture(storage, conversation))


def until(predicate, timeout=20.0):
    done = threading.Event()
    deadline = threading.Event()
    timer = threading.Timer(timeout, deadline.set)
    timer.start()
    try:
        while not deadline.is_set():
            value = predicate()
            if value:
                return value
            done.wait(0.02)
    finally:
        timer.cancel()
    raise AssertionError("condition not reached")


def idle(rig):
    def finished():
        rows = tasks(rig["session"])
        return all(r["state"]["status"] == "terminal" for r in rows)

    until(finished)


class Lines:
    """An RPC event writer's output, one JSON record per line."""

    def __init__(self, conversation):
        self.buffer = io.BytesIO()
        self.writer = CommittedEventWriter(JsonlWriter(self.buffer), lambda _: None)
        self.writer.bind(conversation)

    def apply(self, snapshot):
        self.writer.apply(snapshot)

    @property
    def records(self):
        return [json.loads(line) for line in self.buffer.getvalue().splitlines()]


def kinds(records):
    return [(r["type"], r.get("durableKey")) for r in records]


def tool_events(records):
    return [r for r in records if r["type"].startswith("tool_execution")]


def slot_tree(slot):
    progress = slot.progress
    return {
        "callId": slot.call_id,
        "name": slot.name,
        "status": slot.status,
        "output": None if progress is None else progress.output,
        "details": None
        if progress is None or progress.details is None
        else progress.details.thaw(),
    }


# -- a call's progress -----------------------------------------------------------


def test_a_running_call_shows_its_progress_then_its_result(rig):
    """The view holds the running call's slot with its committed output and
    details; RPC writes the start (``tool:<task>``) and an unkeyed update,
    later the end alone (``entry:<id>``); after the round the slots are
    gone, and a replay writes the same keyed records."""
    gate = Gate()
    conversation = start(rig, ("slow",), gate)
    session = rig["session"]
    assert gate.reported.wait(20)
    running = view(session, conversation)
    (slot,) = running.tools
    (row,) = tasks(session, kind=TOOL_NAME)
    assert slot.task_id == row["id"]
    assert slot_tree(slot) == {
        "callId": "call:0",
        "name": "slow",
        "status": "running",
        "output": "line 1\n",
        "details": {"step": 1},
    }
    assert running.nested_tools == ()
    lines = Lines(conversation)
    lines.apply(running)
    events = tool_events(lines.records)
    assert kinds(events) == [
        ("tool_execution_start", f"tool:{row['id']}"),
        ("tool_execution_update", None),
    ]
    update = events[1]
    assert update["toolCallId"] == "call:0" and update["toolName"] == "slow"
    assert update["args"] == {"x": 1}
    assert update["partialResult"] == {
        "content": [{"type": "text", "text": "line 1\n"}],
        "details": {"step": 1},
    }
    # The same committed progress writes nothing again.
    lines.apply(view(session, conversation))
    assert len(tool_events(lines.records)) == 2
    gate.release.set()
    idle(rig)
    final = view(session, conversation)
    assert final.tools == () and final.nested_tools == ()
    lines.apply(final)
    events = tool_events(lines.records)
    (result,) = [m for m in final.messages if m.tool_output is not None]
    assert kinds(events) == [
        ("tool_execution_start", f"tool:{row['id']}"),
        ("tool_execution_update", None),
        ("tool_execution_end", f"entry:{result.entry_id}"),
    ]
    assert events[-1]["result"]["details"] == {"step": 2}
    # A replay of the finished run writes the same keyed records.
    replay = Lines(conversation)
    replay.apply(final)
    keyed = [k for k in kinds(lines.records) if k[1] is not None]
    assert kinds(replay.records) == keyed


def test_a_result_the_generation_wrote_does_not_repeat_a_live_start(rig):
    """Review round 1: a call seen running whose result its generation
    wrote (an aborted round's synthetic result has the generation, or no
    task, as its writer) ends with ``tool_execution_end`` alone; a replay
    still writes start and end together under the result's key."""
    gate = Gate()
    conversation = start(rig, ("slow",), gate)
    session = rig["session"]
    assert gate.reported.wait(20)
    running = view(session, conversation)
    gate.release.set()
    idle(rig)
    final = view(session, conversation)
    (generation,) = [o.task_id for o in final.outcomes if o.kind == "pi.generation"]
    synthetic = replace(
        final,
        messages=tuple(
            replace(m, by_task_id=generation) if m.tool_output is not None else m
            for m in final.messages
        ),
    )
    lines = Lines(conversation)
    lines.apply(running)
    lines.apply(synthetic)
    events = tool_events(lines.records)
    assert [e["type"] for e in events] == [
        "tool_execution_start",
        "tool_execution_update",
        "tool_execution_end",
    ]
    replay = Lines(conversation)
    replay.apply(synthetic)
    assert [e["type"] for e in tool_events(replay.records)] == [
        "tool_execution_start",
        "tool_execution_end",
    ]


def test_the_view_and_its_watch_follow_committed_progress(rig):
    """The completed watch wakes on a progress commit, so a client (RPC,
    an SDK observer) sees the running slot without polling."""
    gate = Gate()
    seen = []

    async def watch_it():
        watch = await observe_completed(rig["session"], rig["conversation"])
        got = asyncio.Event()

        async def listen(snapshot):
            seen.append(snapshot)
            if snapshot.tools and snapshot.tools[0].progress is not None:
                if snapshot.tools[0].progress.output:
                    got.set()

        watch.start(listen)
        try:
            await asyncio.wait_for(got.wait(), 20)
        finally:
            watch.stop()

    session = rig["session"]
    defs, source, snapshot = definitions(rig["root"], gate, ("slow",))
    rig.setdefault("gates", []).append(gate)
    conversation, _source, _task = admit(session, defs[0], snapshot)
    rig["conversation"] = conversation
    runner = threading.Thread(target=lambda: asyncio.run(watch_it()))
    runner.start()
    scheduler = TaskScheduler(session, defs, agent=source)
    rig["scheduler"] = scheduler
    scheduler.open()
    scheduler.resume()
    runner.join(30)
    assert not runner.is_alive()
    assert slot_tree(seen[-1].tools[0])["output"] == "line 1\n"
    gate.release.set()
    idle(rig)


# -- nested calls ------------------------------------------------------------------


def test_a_nested_call_shows_under_its_caller_until_the_caller_settles(rig):
    """Pi ``nestedTools``: the nested call's slot (its call ID, caller,
    arguments, progress) while it runs, its summary once done, and nothing
    after its caller settled. RPC writes the ordinary nested events with
    ``parentToolCallId``."""
    gate = Gate()
    conversation = start(rig, ("caller",), gate)
    session = rig["session"]
    assert gate.reported.wait(20)
    running = view(session, conversation)
    (caller,) = running.tools
    assert slot_tree(caller)["status"] == "running"
    (nested,) = running.nested_tools
    caller_row = next(
        r for r in tasks(session, kind=TOOL_NAME) if r["id"] == caller.task_id
    )
    assert caller_row["input"]["kind"] == "model"
    assert (nested.call_id, nested.parent_call_id, nested.parent_task_id) == (
        "call:0/1",
        "call:0",
        caller.task_id,
    )
    assert nested.arguments.thaw() == {"x": 2}
    assert slot_tree(nested) == {
        "callId": "call:0/1",
        "name": "slow",
        "status": "running",
        "output": "line 1\n",
        "details": {"step": 1},
    }
    assert nested.summary is None
    lines = Lines(conversation)
    lines.apply(running)
    events = tool_events(lines.records)
    assert kinds(events) == [
        ("tool_execution_start", f"tool:{caller.task_id}"),
        ("tool_execution_start", f"nested:{nested.task_id}"),
        ("tool_execution_update", None),
    ]
    assert events[1]["parentToolCallId"] == "call:0"
    assert events[1]["args"] == {"x": 2}
    assert events[2]["parentToolCallId"] == "call:0"
    assert events[2]["partialResult"]["details"] == {"step": 1}
    gate.release.set()
    assert gate.nested_done.wait(20)
    done = view(session, conversation)
    (nested_done,) = done.nested_tools
    assert nested_done.status == "done"
    assert nested_done.summary is not None
    assert nested_done.summary.is_error is False
    assert nested_done.summary.error is None
    lines.apply(done)
    end = tool_events(lines.records)[-1]
    assert (end["type"], end["durableKey"]) == (
        "tool_execution_end",
        f"nested-end:{nested.task_id}",
    )
    assert end["parentToolCallId"] == "call:0"
    assert end["result"]["content"] == [{"type": "text", "text": "slow done"}]
    assert end["isError"] is False
    gate.release_caller.set()
    idle(rig)
    final = view(session, conversation)
    assert final.tools == () and final.nested_tools == ()
    lines.apply(final)
    last = tool_events(lines.records)[-1]
    assert last["type"] == "tool_execution_end" and "parentToolCallId" not in last
    assert last["result"]["content"] == [
        {"type": "text", "text": "caller got slow done"}
    ]


# -- subagent calls ----------------------------------------------------------------

TASK = "Count to two."


class SubagentWire:
    """Example 21 with a blocking child request."""

    def __init__(self):
        self.child_entered = threading.Event()
        self.child_release = threading.Event()

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        child = any(
            m["role"] == "user" and TASK in json.dumps(m) for m in body["messages"]
        )
        answered = any(m["role"] == "tool" for m in body["messages"])
        if child:
            self.child_entered.set()
            assert self.child_release.wait(20)
            return _reply("1, 2.", ())
        if answered:
            return _reply("Done.", ())
        return _reply("", (("subagent", {"task": TASK}),))


def _reply(text, calls):
    message: dict = {"content": text}
    if calls:
        message["tool_calls"] = [
            {
                "id": f"call:{name}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for name, arguments in calls
        ]
    return JsonResponse(
        200,
        {
            "choices": [
                {"message": message, "finish_reason": "tool_calls" if calls else "stop"}
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        },
    )


def test_a_subagent_call_names_its_child_while_the_child_runs(rig):
    """The opt-in ``subagent`` extension on a plain Session: while the
    child answers, the parent's view holds the call's slot whose details
    name the child (Pi example 21's ``details({conversationId})``), RPC
    writes it as the update's details, and the child's own view shows its
    input. The result carries the same details."""
    wire = SubagentWire()
    gate = Gate()
    conversation = start(rig, (), gate, subagent=wire)
    session = rig["session"]
    assert wire.child_entered.wait(20)
    running = until(lambda: _named(view(session, conversation)))
    (slot,) = running.tools
    child = slot.progress.details.thaw()["conversationId"]
    assert slot_tree(slot) == {
        "callId": "call:subagent",
        "name": "subagent",
        "status": "running",
        "output": "",
        "details": {"conversationId": child},
    }
    child_view = view(session, child)
    assert [m.decode().content.value for m in child_view.messages] == [TASK]
    lines = Lines(conversation)
    lines.apply(running)
    events = tool_events(lines.records)
    assert [e["type"] for e in events] == [
        "tool_execution_start",
        "tool_execution_update",
    ]
    assert events[1]["partialResult"] == {
        "content": [{"type": "text", "text": ""}],
        "details": {"conversationId": child},
    }
    wire.child_release.set()
    idle(rig)
    final = view(session, conversation)
    assert final.tools == ()
    lines.apply(final)
    end = tool_events(lines.records)[-1]
    assert end["type"] == "tool_execution_end"
    assert end["result"]["details"] == {"conversationId": child}
    assert [m.decode().content.value for m in view(session, child).messages] == [
        TASK,
        "1, 2.",
    ]


def _named(snapshot):
    if not snapshot.tools:
        return None
    progress = snapshot.tools[0].progress
    if progress is None or progress.details is None:
        return None
    return snapshot


# -- reopen and a process death while progress is committed ------------------------


def test_reopen_shows_the_committed_progress_of_a_cut_call(rig, backend):
    """A fresh Session over the state a cut left (Memory: the state copied
    while the call runs) shows the running slot with its committed
    progress; a replay writes the start and the update."""
    gate = Gate()
    conversation = start(rig, ("slow",), gate)
    assert gate.reported.wait(20)
    if backend == "memory":
        store = MemoryStorage()
        with rig["storage"]._lock:
            store._state = rig["storage"]._state.detached()
    else:
        # The crash image: the database files as the running process left
        # them (it commits nothing while the call waits).
        image = rig["root"] / "image.sqlite"
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(rig["path"]) + suffix)
            if source.exists():
                shutil.copyfile(source, Path(str(image) + suffix))
        store = open_sqlite_storage(str(image), mode="open")
    other = Session(store)
    try:
        cut = view(other, conversation)
    finally:
        other.close(timeout=10)
    (slot,) = cut.tools
    assert slot_tree(slot) == {
        "callId": "call:0",
        "name": "slow",
        "status": "running",
        "output": "line 1\n",
        "details": {"step": 1},
    }
    replay = Lines(conversation)
    replay.apply(cut)
    assert [r["type"] for r in tool_events(replay.records)] == [
        "tool_execution_start",
        "tool_execution_update",
    ]
    gate.release.set()
    idle(rig)


PROGRAM = r"""
import sys, threading
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from test_tool_live_modes import Gate, definitions, SubagentWire
from generation_support import admit
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, cut = sys.argv[1], sys.argv[3]
session = Session(open_sqlite_storage(path, mode="create"))
Conversations(session)
root = Path(path).parent
if cut == "progress":
    defs, source, snapshot = definitions(root, Gate(kill=True), ("slow",))
else:
    import os, signal
    class Killing(SubagentWire):
        def post_json(self, url, **kwargs):
            if any("Count to two." in str(m) for m in kwargs["body"]["messages"]):
                os.kill(os.getpid(), signal.SIGKILL)
                threading.Event().wait(10)
                raise AssertionError("SIGKILL was not delivered")
            return super().post_json(url, **kwargs)
    defs, source, snapshot = definitions(root, Gate(), (), subagent=Killing())
conversation, _, _ = admit(session, defs[0], snapshot)
if cut != "progress":
    from generation_support import SPEC
    from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
    change = AgentChange(model=ModelRef(SPEC.provider_name, SPEC.model_id))
    session.commit(lambda tx: configure(tx, conversation, change))
print(conversation, flush=True)
scheduler = TaskScheduler(session, defs, agent=source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


def killed(tmp_path, cut):
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(path), os.path.dirname(__file__), cut],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == -signal.SIGKILL, result
    import sqlite3

    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    return path, int(result.stdout.split()[0])


def _cut_view(path, conversation):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        return view(session, conversation)
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("cut", ["progress", "child"])
def test_sigkill_while_progress_or_a_child_runs(tmp_path, monkeypatch, cut):
    """SQLite, a SIGKILL right after the call's progress commit (or inside
    the subagent child's request, after the call named its child): two
    reopens show the same running slot with the committed output or the
    child's ID; the next process reruns the replay-safe call, the slot is
    gone and the run has one result whose start and end replay once."""
    isolate(monkeypatch, tmp_path)
    path, conversation = killed(tmp_path, cut)
    first = _cut_view(path, conversation)
    second = _cut_view(path, conversation)
    assert [slot_tree(s) for s in first.tools] == [slot_tree(s) for s in second.tools]
    (slot,) = first.tools
    assert slot.status == "running"
    if cut == "progress":
        assert slot_tree(slot)["output"] == "line 1\n"
        assert slot_tree(slot)["details"] == {"step": 1}
    else:
        child = slot.progress.details.thaw()["conversationId"]
        assert [m.decode().content.value for m in _cut_view(path, child).messages] == [
            TASK
        ]
    session = Session(open_sqlite_storage(str(path), mode="open"))
    Conversations(session)
    gate = Gate()
    gate.release.set()
    try:
        if cut == "progress":
            defs, source, _snapshot = definitions(tmp_path, gate, ("slow",))
        else:
            wire = SubagentWire()
            wire.child_release.set()
            defs, source, _snapshot = definitions(tmp_path, gate, (), subagent=wire)
        scheduler = TaskScheduler(session, defs, agent=source)
        scheduler.open()
        scheduler.resume()
        rig = {"session": session}
        idle(rig)
        final = view(session, conversation)
        assert final.tools == () and final.nested_tools == ()
        results = [m for m in final.messages if m.tool_output is not None]
        assert len(results) == 1
        replay = Lines(conversation)
        replay.apply(final)
        events = tool_events(replay.records)
        assert [e["type"] for e in events] == [
            "tool_execution_start",
            "tool_execution_end",
        ]
        assert events[0]["durableKey"] == f"tool:{slot.task_id}"
    finally:
        session.close(timeout=10)


# -- the product RPC ------------------------------------------------------------------


class TickWire(Wire):
    """One ``bash`` call that prints a line, then sleeps before it ends."""

    def __init__(self):
        super().__init__()
        script = "import time; print('tick', flush=True); time.sleep(1.5)"
        self.command = shlex.join([sys.executable, "-I", "-c", script])

    def post_json(self, url, **kwargs):
        self.tool_calls = (
            ()
            if any(m["role"] == "tool" for m in kwargs["body"]["messages"])
            else ("bash",)
        )
        response = super().post_json(url, **kwargs)
        if self.tool_calls:
            message = response.body["choices"][0]["message"]
            message["tool_calls"][0]["function"]["arguments"] = json.dumps(
                {"command": self.command}
            )
        return response


def test_durable_rpc_writes_bash_progress_while_the_call_runs(client):  # noqa: F811
    """``pipy durable rpc``: the run's ``bash`` call starts, its committed
    output arrives as ``tool_execution_update`` before the end, and the start
    is written once."""
    rpc = client(TickWire(), default_tools=True)
    rpc.send({"id": "p", "type": "prompt", "message": "tick"})
    records = rpc.until(lambda r: r.get("type") == "agent_end", timeout=30)
    assert rpc.close() == 0
    events = tool_events(records)
    types = [e["type"] for e in events]
    assert types[0] == "tool_execution_start"
    assert types[-1] == "tool_execution_end"
    assert types.count("tool_execution_start") == 1
    updates = [e for e in events if e["type"] == "tool_execution_update"]
    assert updates, types
    assert all("durableKey" not in e for e in updates)
    assert "tick" in updates[-1]["partialResult"]["content"][0]["text"]
    assert events[0]["durableKey"].startswith("tool:")
