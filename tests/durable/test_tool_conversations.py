"""DE31d: tool-owned child conversations (Pi v1.5.0).

Pi: harness/tool.ts (``ToolExecutionApi.commit``, ``details``,
``conversation``; a ``failed`` ending records cancellation intent),
harness/scheduler.ts (``#commitState`` holds a terminal state as
``completing`` while owned work is live; ``cancellationIntent``) and the
example ``21-subagent-foreground.ts``: a model tool creates a conversation
it owns in its commit, names it in its running details, submits a keyed
input through the invocation-bound handle and waits for the answer. Its
result holds until the child's foreground work ends; a tool that throws or
is interrupted aborts its children while the run continues (P21); a
replay-safe rerun finds the same child and gets the same submission back.
"""

from __future__ import annotations

import inspect
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from dataclasses import replace
from typing import cast

import pytest
from generation_support import Wire, admit, definition, seed
from test_conversation_handles import history
from test_conversation_inputs import text_of
from test_tool_boundaries import isolated
from test_tool_gates import waited

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import AgentChange, ModelRef, configure
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME, TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.released_work import BESIDE
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.signals import SUBMISSION_SETTLED
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import ConversationQuery, TaskQuery
from pipy_harness.native.durable.tasks import Task, define_task
from pipy_harness.native.durable.tool_execution import (
    PROGRESS_DOC,
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_parks import ToolPark
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

MODEL = AgentChange(model=ModelRef("openai", "gpt-test"))
NO_RETRY = GenerationRetry(False, 0, 0)
CHILD_TASK = "child task"

# What the fixture tool saw, per test process.
SEEN: dict[str, object] = {}


def is_child(body):
    return any(CHILD_TASK in json.dumps(m) for m in body["messages"])


class SubWire(Wire):
    """The parent delegates to ``subagent``, the child answers, the parent
    reports. ``child_release`` holds the child's request."""

    def __init__(self):
        super().__init__()
        self.child_entered = threading.Event()
        self.child_release = threading.Event()
        self.child_release.set()
        self.order: list[str] = []
        self.probe = None

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        if is_child(body):
            self.order.append("child")
            if self.probe is not None:
                SEEN["probe"] = self.probe()
            self.child_entered.set()
            assert self.child_release.wait(10)
            self.tool_calls = ()
        else:
            self.order.append("parent")
            answered = any(m["role"] == "tool" for m in body["messages"])
            self.tool_calls = () if answered else ("subagent",)
        return super().post_json(url, **kwargs)


def created_child(api):
    """Example 21: the child this call owns, created once (a rerun finds it
    by owner)."""

    async def change(tx):
        found = await tx.scan_conversations()
        if found:
            return found[0].id
        return (await tx.create_conversation()).id

    return api.commit(change)


def child_input(api):
    return {
        "type": "input",
        "content": CHILD_TASK,
        "requestId": f"subagent:{api.task_id}",
    }


def answer_text(api, entry_id):
    async def read(tx):
        return await tx.entry(entry_id)

    entry = api.commit(read)
    return decode_canonical(entry.to_tree()["model"][0]).content.value


def foreground(api):
    child = created_child(api)
    api.details({"conversationId": child})

    async def progress(tx):
        return (await tx.doc(PROGRESS_DOC)).snapshot().thaw()["details"]

    SEEN["running"] = api.commit(progress)
    handle = api.conversation(child)
    SEEN["missing"] = api.conversation(99_999)
    settled = handle.submit(child_input(api)).wait()
    if settled["status"] != "done" or settled["type"] != "input":
        raise RuntimeError(f"Subagent failed: {settled['status']}")
    return answer_text(api, settled["answer"]), {"conversationId": child}


def detached(api):
    """Submit and return at once: the child's run outlives the call."""
    child = created_child(api)
    SEEN["submission"] = api.conversation(child).submit(child_input(api)).id
    return "submitted", {"conversationId": child}


def throwing(api):
    """Submit, then throw: the call fails and its child is aborted."""
    child = created_child(api)
    SEEN["submission"] = api.conversation(child).submit(child_input(api)).id
    raise RuntimeError("tool broke")


def notified(api):
    """Example 43 (Pi 1.6): sleep until the child's submission settles."""
    state = api.read_signal(SUBMISSION_SETTLED, "answered")
    if state is not None:
        return answer_text(api, state.value["answer"]), None
    notify = {"taskId": api.task_id, "key": "answered"}
    child = created_child(api)
    api.conversation(child).submit({**child_input(api), "notify": notify})
    return ToolPark(signals=[SUBMISSION_SETTLED.key("answered")])


def impatient(api):
    """Sleep a moment while the child runs, then wait for it."""
    submission = api.conversation(created_child(api)).submit(child_input(api))
    if api.wake is None:
        return ToolPark(until=api.now() + 100)
    SEEN["woken"] = submission.status()["status"]
    cast(threading.Event, SEEN["release"]).set()
    return answer_text(api, submission.wait()["answer"]), None


def deep(api):
    """The child's own call of this tool waits awake for a nested call that
    parks on more calls than run beside each other."""
    if SEEN["attempts"] == 1:
        return foreground(api)
    return api.start_tool("middle", {}, key="mid").result().content, None


def reported(api):
    """``notified``, with a background task in the child's conversation that
    waits for that conversation to become idle."""
    if api.wake is None:
        child = created_child(api)

        async def report(tx):
            created = tx._tx.create_task(
                REPORTER,
                None,
                ownership={"kind": "conversation"},
                conversation_id=child,
                background=True,
            )
            while inspect.isawaitable(created):
                created = await created

        api.commit(report)
    return notified(api)


async def report_when_idle(_row, runtime, _context):
    await (await runtime.conversation(runtime.conversation_id)).wait_for_idle()
    SEEN["reported"] = True
    await runtime.commit(
        lambda _tx, _row: {
            "status": "terminal",
            "outcome": {"status": "completed", "result": None},
        }
    )


REPORTER: Task[None, dict[str, str], None] = define_task(
    "test.reporter",
    1,
    initial=lambda _input: {"phase": "report"},
    phases={"report": report_when_idle},
    abort=report_when_idle,
)


class Below:
    """``middle`` parks on its ``leaf`` calls, which answer at once."""

    count = BESIDE + 2

    def __init__(self, name):
        self.definition = ToolDefinition(name, name, {"type": "object"})

    def invoke(self, request, context):
        api, text = context.api, "x"
        if request.tool_name == "middle":
            keys = range(self.count)
            calls = [api.start_tool("leaf", {}, key=f"k{n}") for n in keys]
            if api.wake is None:
                return ToolPark(on=[call.task_id for call in calls])
            text = "".join(call.result().content for call in calls)
        return ToolExecutionResult(
            request.tool_request_id,
            text,
            provider_correlation_id=request.provider_correlation_id,
        )


def nesting(api):
    """A nested call tries to create a conversation; its caller reports."""
    result = SEEN["nested_tools"].execute("spawner", {"x": 1})
    return f"{result.is_error}:{result.content}", None


class Spawner:
    """A nested tool whose commit creates a conversation."""

    definition = ToolDefinition(
        "spawner",
        "spawner",
        {"type": "object", "properties": {"x": {"type": "integer"}}},
    )

    def invoke(self, request, context):
        async def create(tx):
            return (await tx.create_conversation()).id

        try:
            context.api.commit(create)
        except Exception as error:
            SEEN["spawner"] = str(error)
            raise
        raise AssertionError("a nested call created a conversation")


PLANS = {
    "foreground": foreground,
    "detached": detached,
    "throwing": throwing,
    "notified": notified,
    "impatient": impatient,
    "nesting": nesting,
    "deep": deep,
    "reported": reported,
}


class Subagent:
    """A model tool that runs a subagent through ``context.api``."""

    definition = ToolDefinition(
        "subagent",
        "subagent",
        {"type": "object", "properties": {"x": {"type": "integer"}}},
    )

    def __init__(self, plan):
        self.plan = plan

    def invoke(self, request, context):
        api = context.api
        SEEN["api"] = api
        SEEN["attempts"] = cast_int(SEEN.get("attempts")) + 1
        SEEN["nested_tools"] = context.nested_tools
        found = PLANS[self.plan](api)
        if type(found) is ToolPark:
            return found
        text, details = found
        return ToolExecutionResult(
            request.tool_request_id,
            text,
            provider_correlation_id=request.provider_correlation_id,
            details=details,
        )


def cast_int(value):
    return value if type(value) is int else 0


def definitions(root, wire, plan, *, replay="safe", retry=NO_RETRY):
    tool = define_tool_task(
        {
            "subagent": ToolRegistration(
                Subagent(plan), "fixture.subagent", "1", replay
            ),
            "spawner": ToolRegistration(Spawner(), "fixture.spawner", "1"),
            "middle": ToolRegistration(Below("middle"), "fixture.below", "1", "safe"),
            "leaf": ToolRegistration(Below("leaf"), "fixture.below", "1", "safe"),
        },
        workspace_root=root,
    )
    generation = definition(root, wire, retry=retry)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=(Subagent.definition,))
    )
    return generation, tool, snapshot


def drain(session, defs, wire=None):
    """Open a scheduler and wait until its main drain finds nothing to run."""
    scheduler = TaskScheduler(session, defs)
    if wire is not None:
        wire.probe = lambda: {
            r.to_tree()["kind"]: r.to_tree()["state"]["status"]
            for r in scheduler.inspect()
            if r.to_tree()["kind"] == TOOL_NAME
        }
    idle = threading.Event()
    original = scheduler._reserve

    async def reserve(owner=None):
        result = await original(owner)
        if owner is None and result is None and not scheduler.wake()["active"]:
            idle.set()
        return result

    scheduler._reserve = reserve
    scheduler.open()
    scheduler.resume()
    assert idle.wait(20), (scheduler.inspect(), session.failure)
    return scheduler


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


@pytest.fixture(name="rig")
def rig_fixture(tmp_path, monkeypatch, backend):
    isolated(monkeypatch, tmp_path)
    SEEN.clear()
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
    rig["session"].close(timeout=10)


def start(rig, plan, wire, **options):
    """The parent's run: its conversation's agent names the model, so the
    child the tool creates copies it (DE30b)."""
    generation, tool, snapshot = definitions(rig["root"], wire, plan, **options)
    session = rig["session"]
    conversation, _source, task = admit(session, generation, snapshot)
    session.commit(lambda tx: configure(tx, conversation, MODEL))
    rig["conversation"], rig["generation"] = conversation, task
    return [generation, tool]


def reopened(rig, backend):
    """A fresh Session over the same state."""
    rig["session"].close(timeout=10)
    if backend == "sqlite":
        store = open_sqlite_storage(str(rig["path"]), mode="open")
    else:
        store = MemoryStorage()
        with rig["storage"]._lock:
            store._state = rig["storage"]._state
    session = Session(store)
    rig["session"], rig["storage"] = session, store
    return session


def tasks(session, **query):
    storage = session._owner.storage
    return session.read_on_line(
        lambda: [r.to_tree() for r in storage.scan_tasks(TaskQuery(query), 100).items]
    )


def owned(session, task):
    storage = session._owner.storage
    query = ConversationQuery({"ownerTaskId": task})
    return session.read_on_line(
        lambda: [c.id for c in storage.scan_conversations(query, 10).items]
    )


def tool_row(session):
    (row,) = tasks(session, kind=TOOL_NAME)
    return row


def results(session, conversation):
    entries, _ = history(session, session._owner.storage, conversation)
    return [
        decode_canonical(e["model"][0])
        for e in entries
        if e["kind"] == "pi.tool-result"
    ]


def final_text(session, conversation):
    entries, _ = history(session, session._owner.storage, conversation)
    assert entries[-1]["kind"] == "pi.assistant"
    return text_of(entries[-1])


# -- example 21: a foreground subagent ------------------------------------------


def test_a_tool_runs_its_owned_child_and_returns_its_answer(rig, backend):
    """Example 21: the call creates a child it owns, names it in its
    running details, submits a keyed input and returns the child's answer;
    the parent's run continues with it. The handle API ends with the call."""
    wire = SubWire()
    defs = start(rig, "foreground", wire)
    session = rig["session"]
    drain(session, defs)
    tool = tool_row(session)
    (child,) = owned(session, tool["id"])
    # The progress commit stored them while the call ran.
    assert SEEN["running"] == {"present": True, "value": {"conversationId": child}}
    assert SEEN["missing"] is None
    assert wire.order == ["parent", "child", "parent"]
    (result,) = results(session, rig["conversation"])
    assert not result.is_error and result.details == {"conversationId": child}
    entries, rows = history(session, rig["storage"], child)
    assert [e["kind"] for e in entries] == ["pi.user", "pi.assistant"]
    assert result.content.value == text_of(entries[1])
    (row,) = rows.values()
    assert row["requestId"] == f"subagent:{tool['id']}" and row["status"] == "done"
    assert tool["state"]["status"] == "terminal"
    assert tool["state"]["outcome"]["status"] == "completed"
    assert final_text(session, rig["conversation"]) == "done"
    api = SEEN["api"]
    for call in (
        lambda: api.commit(lambda tx: None),
        lambda: api.conversation(child),
        lambda: api.details({}),
    ):
        with pytest.raises(RuntimeError, match="has settled"):
            call()
    session = reopened(rig, backend)
    assert owned(session, tool["id"]) == [child]
    assert history(session, rig["storage"], child) == (entries, rows)


def test_a_sleeping_tool_wakes_when_its_child_settles(rig, backend):
    """Pi 1.12 example 43: the call is asleep while the child's request runs
    and wakes with the child's answer."""
    wire = SubWire()
    wire.child_release.clear()
    defs = start(rig, "notified", wire)
    session = rig["session"]
    scheduler = TaskScheduler(session, defs)
    scheduler.open()
    scheduler.resume()
    assert wire.child_entered.wait(10)
    waited(lambda: tool_row(session)["state"]["status"] == "sleeping")
    wire.child_release.set()
    waited(lambda: not scheduler.wake()["active"])
    (result,) = results(session, rig["conversation"])
    assert result.content.value == "done" and SEEN["attempts"] == 2
    assert final_text(session, rig["conversation"]) == "done"
    assert wire.order == ["parent", "child", "parent"]


def test_a_deadline_wakes_a_tool_while_its_child_runs(rig):
    wire = SubWire()
    wire.child_release.clear()
    defs = start(rig, "impatient", wire)
    SEEN["release"] = wire.child_release
    drain(rig["session"], defs)
    (result,) = results(rig["session"], rig["conversation"])
    assert result.content.value == "done"
    assert SEEN["woken"] == "placed" and SEEN["attempts"] == 2


def test_calls_below_a_parked_call_run_while_a_subagents_tool_waits(rig):
    """The run that awaits the subagent executes the tool that waits, so only
    the main drain can start what is below the parked call; more calls than
    the bound need a second start."""

    class Delegating(SubWire):
        def post_json(self, url, **kwargs):
            body = kwargs["body"]
            answered = any(m["role"] == "tool" for m in body["messages"])
            if is_child(body) and not answered:
                self.tool_calls = ("subagent",)
                return Wire.post_json(self, url, **kwargs)
            return super().post_json(url, **kwargs)

    drain(rig["session"], start(rig, "deep", Delegating()))
    (result,) = results(rig["session"], rig["conversation"])
    assert result.content.value == "done" and SEEN["attempts"] == 2
    call = min(tasks(rig["session"], kind=TOOL_NAME), key=lambda row: row["id"])
    (child,) = owned(rig["session"], call["id"])
    (inner,) = results(rig["session"], child)
    assert inner.content.value == "x" * Below.count


def test_a_background_task_below_a_sleeping_tool_holds_no_conversation(rig):
    """It waits for the child's run, which must go on beside it."""
    defs = start(rig, "reported", SubWire())
    drain(rig["session"], [*defs, REPORTER])
    (result,) = results(rig["session"], rig["conversation"])
    assert result.content.value == "done" and SEEN["reported"] is True


def test_the_result_holds_until_the_child_run_ends(rig):
    """A call that returns while its child's run is live holds its result
    as ``completing``; the parent's run continues once the child answered
    and the call ended."""
    wire = SubWire()
    defs = start(rig, "detached", wire)
    session = rig["session"]
    drain(session, defs, wire)
    assert SEEN["probe"] == {TOOL_NAME: "completing"}
    assert wire.order == ["parent", "child", "parent"]
    tool = tool_row(session)
    assert tool["state"]["status"] == "terminal"
    assert tool["state"]["outcome"]["status"] == "completed"
    (child,) = owned(session, tool["id"])
    entries, rows = history(session, rig["storage"], child)
    assert [e["kind"] for e in entries] == ["pi.user", "pi.assistant"]
    assert rows[SEEN["submission"]]["status"] == "done"
    (result,) = results(session, rig["conversation"])
    assert result.content.value == "submitted"
    assert final_text(session, rig["conversation"]) == "done"


def test_a_throwing_tool_aborts_its_child_and_the_run_continues(rig):
    """P21: a call that throws ends ``failed``, which aborts the work of
    the conversations it owns; the child's input settles ``unanswered``
    (``aborted``) without a request, and the parent's run continues with
    the error result."""
    wire = SubWire()
    defs = start(rig, "throwing", wire)
    session = rig["session"]
    drain(session, defs)
    assert wire.order == ["parent", "parent"]
    tool = tool_row(session)
    assert tool["state"]["status"] == "terminal"
    assert tool["state"]["outcome"]["status"] == "failed"
    (result,) = results(session, rig["conversation"])
    assert result.is_error
    (child,) = owned(session, tool["id"])
    (generation,) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert generation["state"]["status"] == "terminal"
    assert generation["state"]["outcome"]["status"] == "aborted"
    entries, rows = history(session, rig["storage"], child)
    assert [e["kind"] for e in entries] == ["pi.user"]
    assert rows[SEEN["submission"]]["status"] == "unanswered"
    assert rows[SEEN["submission"]]["reason"] == "aborted"
    assert final_text(session, rig["conversation"]) == "done"


def test_a_nested_call_owns_no_conversation_yet(rig):
    """A nested call's caller ends it directly (DE24c), so it may not own a
    conversation: its commit that creates one is refused, the nested call
    returns an error result and nothing is created."""
    wire = SubWire()
    defs = start(rig, "nesting", wire)
    session = rig["session"]
    drain(session, defs)
    assert "DE15" in SEEN["spawner"]
    (result,) = results(session, rig["conversation"])
    assert result.content.value.startswith("True:")
    for row in tasks(session, kind=TOOL_NAME):
        assert owned(session, row["id"]) == []
        assert row["state"]["status"] == "terminal"
    assert final_text(session, rig["conversation"]) == "done"


# -- a process death while the child's request runs -------------------------------

PROGRAM = r"""
import os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from test_tool_conversations import SubWire, start
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pathlib import Path

path, replay = sys.argv[1], sys.argv[3]
session = Session(open_sqlite_storage(path, mode="create"))
Conversations(session)


class Killing(SubWire):
    def post_json(self, url, **kwargs):
        if "child task" in str(kwargs["body"]["messages"]):
            os.kill(os.getpid(), signal.SIGKILL)
            # Remain in the request until the kernel delivers the signal.
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")
        return super().post_json(url, **kwargs)


rig = {"session": session, "root": Path(path).parent}
defs = start(rig, "foreground", Killing(), replay=replay)
scheduler = TaskScheduler(session, defs)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


def killed(tmp_path, replay):
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(path), os.path.dirname(__file__), replay],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    return path


def read_cut(path):
    """The state the cut left, read on a fresh Session."""
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        tool = tool_row(session)
        (child,) = owned(session, tool["id"])
        entries, rows = history(session, session._owner.storage, child)
        return tool["id"], tool["state"]["status"], child, entries, rows
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("replay", ["safe", "unsafe"])
def test_process_death_while_the_child_runs(tmp_path, monkeypatch, replay):
    """A SIGKILL inside the child's provider request. Two reopens read one
    child with one input and one submission. A replay-safe rerun finds the
    same child, gets the same submission back and returns the answer; an
    unsafe call ends interrupted, which aborts the child (P21), and the
    parent's run continues with the error result."""
    isolated(monkeypatch, tmp_path)
    path = killed(tmp_path, replay)
    first = read_cut(path)
    assert read_cut(path) == first
    task, status, child, entries, rows = first
    assert status == "running"
    assert [e["kind"] for e in entries] == ["pi.user"] and len(rows) == 1
    (sid,) = rows
    wire = SubWire()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        Conversations(session)
        retry = GenerationRetry(True, 1, 1)
        generation, tool, _snapshot = definitions(
            tmp_path, wire, "foreground", replay=replay, retry=retry
        )
        drain(session, [generation, tool])
        assert owned(session, task) == [child]
        entries, rows = history(session, session._owner.storage, child)
        row = tool_row(session)
        assert row["state"]["status"] == "terminal"
        (conversation,) = {
            r["conversationId"] for r in tasks(session, kind=GENERATION_NAME)
        } - {child}
        (result,) = results(session, conversation)
        assert list(rows) == [sid]
        if replay == "safe":
            assert wire.order == ["child", "parent"]
            assert [e["kind"] for e in entries] == ["pi.user", "pi.assistant"]
            assert rows[sid]["status"] == "done"
            assert not result.is_error and result.content.value == "done"
            assert row["state"]["outcome"]["status"] == "completed"
        else:
            assert wire.order == ["parent"]
            assert [e["kind"] for e in entries] == ["pi.user"]
            assert rows[sid]["status"] == "unanswered"
            assert rows[sid]["reason"] == "aborted"
            assert result.is_error
            assert row["state"]["outcome"]["status"] == "failed"
        assert final_text(session, conversation) == "done"
        live = [
            r["id"]
            for r in tasks(session, conversationId=child)
            if r["state"]["status"] != "terminal"
        ]
        assert live == []
    finally:
        session.close(timeout=10)
