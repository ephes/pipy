"""DE31e: the native foreground ``subagent`` tool (Pi v1.5.0 example 21).

Pi: ``test/examples/21-subagent-foreground.ts``. The ``subagent``
extension's tool creates a conversation its call's task owns (a rerun finds
it by owner), removes the extension from the child's agent copy, names the
child in its running details, submits the task as a keyed input
(``subagent:<taskId>``), waits for it and returns the child's answer with
``details.conversationId``. The child runs with the parent's agent minus
the extension, within the authority of the parent's request; its spend is
recorded on its own ``pi.usage`` only (P19). A SIGKILL while the child's
provider request or a child tool runs leaves one child and one submission;
the replay-safe rerun gets them back.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import SPEC, admit, definition, seed
from test_conversation_handles import history
from test_conversation_inputs import text_of
from test_tool_boundaries import isolated
from test_tool_conversations import owned, reopened, results, tasks

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import AGENT_DOC, AgentChange, ModelRef
from pipy_harness.native.durable.agent import configure as configure_agent
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME, TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.subagent_tool import (
    SUBAGENT_EXTENSION,
    SUBAGENT_TOOL,
    subagent_extension,
)
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    builtin_registrations,
    define_tool_task,
)
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

MODEL = AgentChange(model=ModelRef(SPEC.provider_name, SPEC.model_id))
NO_RETRY = GenerationRetry(False, 0, 0)
TASK = "Name three prime numbers."
CHILD_ANSWER = "2, 3, and 5."
PARENT_ANSWER = "The subagent says: 2, 3, and 5."
MODEL_KEY = f"{SPEC.provider_name}/{SPEC.model_id}"


def _is_child(body):
    return any(m["role"] == "user" and TASK in json.dumps(m) for m in body["messages"])


def _answered(body):
    return any(m["role"] == "tool" for m in body["messages"])


def _reply(text, calls):
    message = {"content": text}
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
                {
                    "message": message,
                    "finish_reason": "tool_calls" if calls else "stop",
                }
            ],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
        },
    )


class ScriptWire:
    """Example 21's faux script: the parent delegates, the child (calling
    ``probe`` first when asked) answers, the parent reports."""

    def __init__(self, *, probe=False, arguments=None, child_failure=False):
        self.probe = probe
        self.arguments = {"task": TASK} if arguments is None else arguments
        self.child_failure = child_failure
        self.order: list[str] = []
        self.offered: list[tuple[str, list[str]]] = []
        self.child_entered = threading.Event()
        self.child_release = threading.Event()
        self.child_release.set()

    def hook(self, role, body):
        """A subclass's cut point inside a request."""

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        role = "child" if _is_child(body) else "parent"
        self.order.append(role)
        names = [tool["function"]["name"] for tool in body.get("tools", [])]
        self.offered.append((role, names))
        self.hook(role, body)
        if role == "parent":
            if _answered(body):
                return _reply(PARENT_ANSWER, ())
            return _reply("", (("subagent", self.arguments),))
        self.child_entered.set()
        assert self.child_release.wait(10)
        if self.child_failure:
            return JsonResponse(400, {"error": {"message": "bad child request"}})
        if self.probe and not _answered(body):
            return _reply("", (("probe", {"x": 1}),))
        return _reply(CHILD_ANSWER, ())


class Probe:
    """A child tool from another extension; counts its runs in a file."""

    definition = ToolDefinition(
        "probe",
        "probe",
        {"type": "object", "properties": {"x": {"type": "integer"}}},
    )

    def __init__(self, root, kill=False):
        self.root = Path(root)
        self.kill = kill

    def invoke(self, request, context):
        counter = self.root / "probe-runs"
        runs = int(counter.read_text()) if counter.exists() else 0
        counter.write_text(str(runs + 1))
        if self.kill:
            os.kill(os.getpid(), signal.SIGKILL)
            # Remain in the tool until the kernel delivers the signal.
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")
        return ToolExecutionResult(
            request.tool_request_id,
            "probed",
            provider_correlation_id=request.provider_correlation_id,
        )


def probe_runs(root):
    counter = Path(root) / "probe-runs"
    return int(counter.read_text()) if counter.exists() else 0


def definitions(root, wire, *, probe_replay="safe", retry=NO_RETRY, kill=False):
    """A harness with the opt-in ``subagent`` extension and a ``coding``
    extension offering ``probe``; the parent's request authorizes both."""
    registry: Registry = Registry()
    registry.install(subagent_extension())
    registry.install(Extension("coding", tools=(DurableTool(Probe.definition),)))
    source = AgentSource(registry)
    generation = definition(root, wire, agent=source, retry=retry)
    tool = define_tool_task(
        {
            "probe": ToolRegistration(
                Probe(root, kill), "fixture.probe", "1", probe_replay
            )
        },
        workspace_root=root,
    )
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=(SUBAGENT_TOOL, Probe.definition))
    )
    return [generation, tool], source, snapshot


def drain(session, defs, source):
    """Open a scheduler and wait until its main drain finds nothing to run."""
    scheduler = TaskScheduler(session, defs, agent=source)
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


def start(rig, wire, **options):
    """The parent's run; its agent names the model and selects every
    installed extension (the default)."""
    defs, source, snapshot = definitions(rig["root"], wire, **options)
    session = rig["session"]
    conversation, _source, task = admit(session, defs[0], snapshot)
    session.commit(lambda tx: configure_agent(tx, conversation, MODEL))
    rig["conversation"], rig["generation"] = conversation, task
    return defs, source


def doc(session, token, conversation):
    def read(tx):
        return tx.doc(token, conversation_id=conversation).snapshot().thaw()

    return session.commit(read)


def seed_tools(row):
    seed_value = decode_canonical(row["input"])
    return [tool.name for tool in seed_value.request.available_tools]


def tool_row(session):
    """The ``subagent`` call: the first tool task (a child's tool calls
    come after it)."""
    return min(tasks(session, kind=TOOL_NAME), key=lambda row: row["id"])


def transcript(entries):
    """The child's entries without its ``pi.system`` declarations (its agent
    offers ``probe``)."""
    return [e for e in entries if e["kind"] != "pi.system"]


def final_text(session, conversation):
    entries, _ = history(session, session._owner.storage, conversation)
    assert entries[-1]["kind"] == "pi.assistant"
    return text_of(entries[-1])


# -- the extension is opt-in ----------------------------------------------------


def test_the_subagent_tool_is_opt_in():
    """Defaults unchanged: the built-in registrations do not offer it; the
    extension is a value a host installs."""
    assert "subagent" not in builtin_registrations()
    extension = subagent_extension()
    assert extension.name == SUBAGENT_EXTENSION == "subagent"
    (tool,) = extension.tools
    assert tool.definition == SUBAGENT_TOOL
    assert tool.registration.replay == "safe"
    assert SUBAGENT_TOOL.input_schema["required"] == ["task"]


# -- example 21 -------------------------------------------------------------------


def test_example_21_returns_the_child_answer(rig, backend):
    """The parent delegates; the child, owned by the call's task, answers
    with the parent's agent minus the extension; the call's result is the
    answer with ``details.conversationId``; the parent's run reports."""
    wire = ScriptWire()
    defs, source = start(rig, wire)
    session = rig["session"]
    drain(session, defs, source)
    assert wire.order == ["parent", "child", "parent"]
    # The parent is offered both tools, the child not the subagent tool.
    assert wire.offered[0] == ("parent", ["subagent", "probe"])
    assert wire.offered[1] == ("child", ["probe"])
    tool = tool_row(session)
    assert tool["state"]["status"] == "terminal"
    assert tool["state"]["outcome"]["status"] == "completed"
    (child,) = owned(session, tool["id"])
    (result,) = results(session, rig["conversation"])
    assert not result.is_error
    assert result.content.value == CHILD_ANSWER
    assert result.details == {"conversationId": child}
    entries, rows = history(session, rig["storage"], child)
    shown = transcript(entries)
    assert [e["kind"] for e in shown] == ["pi.user", "pi.assistant"]
    assert text_of(shown[0]) == TASK and text_of(shown[1]) == CHILD_ANSWER
    assert "pi.system" in [e["kind"] for e in entries]
    (row,) = rows.values()
    assert row["requestId"] == f"subagent:{tool['id']}"
    assert row["status"] == "done"
    # The child's agent is the parent's copy without the extension.
    agent = doc(session, AGENT_DOC, child)
    assert agent["model"] == {"provider": SPEC.provider_name, "modelId": SPEC.model_id}
    assert agent["extensions"] == {"remove": [SUBAGENT_EXTENSION]}
    assert "extensions" not in doc(session, AGENT_DOC, rig["conversation"])
    # Its generation's authority is the parent's request's.
    (generation,) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert seed_tools(generation) == ["subagent", "probe"]
    assert final_text(session, rig["conversation"]) == PARENT_ANSWER
    # P19: each conversation's ledger holds its own requests only.
    parent_usage = doc(session, USAGE_DOC, rig["conversation"])
    child_usage = doc(session, USAGE_DOC, child)
    assert len(parent_usage["settlements"]) == 2
    assert len(child_usage["settlements"]) == 1
    assert parent_usage["models"][MODEL_KEY]["totalTokens"] == 60
    assert child_usage["models"][MODEL_KEY]["totalTokens"] == 30
    session = reopened(rig, backend)
    assert owned(session, tool["id"]) == [child]
    assert history(session, rig["storage"], child) == (entries, rows)
    assert doc(session, USAGE_DOC, child) == child_usage
    assert doc(session, USAGE_DOC, rig["conversation"]) == parent_usage


def test_the_child_runs_its_own_tools(rig):
    """A child tool round runs on the call's owned drain; the child's tool
    spend and requests stay on the child."""
    wire = ScriptWire(probe=True)
    defs, source = start(rig, wire)
    session = rig["session"]
    drain(session, defs, source)
    assert wire.order == ["parent", "child", "child", "parent"]
    assert probe_runs(rig["root"]) == 1
    tool = tool_row(session)
    (child,) = owned(session, tool["id"])
    entries, _rows = history(session, rig["storage"], child)
    assert [e["kind"] for e in transcript(entries)] == [
        "pi.user",
        "pi.assistant",
        "pi.tool-result",
        "pi.assistant",
    ]
    (probe_task,) = tasks(session, conversationId=child, kind=TOOL_NAME)
    assert probe_task["state"]["outcome"]["status"] == "completed"
    (result,) = results(session, rig["conversation"])
    assert result.content.value == CHILD_ANSWER
    assert len(doc(session, USAGE_DOC, child)["settlements"]) == 2
    assert len(doc(session, USAGE_DOC, rig["conversation"])["settlements"]) == 2


def test_a_failed_child_fails_the_call(rig):
    """Example 21 throws ``Subagent failed: <status>`` when the child's
    input does not settle ``done``; the parent's run continues with the
    error result."""
    wire = ScriptWire(child_failure=True)
    defs, source = start(rig, wire)
    session = rig["session"]
    drain(session, defs, source)
    assert wire.order == ["parent", "child", "parent"]
    tool = tool_row(session)
    assert tool["state"]["outcome"]["status"] == "failed"
    (result,) = results(session, rig["conversation"])
    # The thrown ``Subagent failed: unanswered`` is reported without its
    # text, as every tool exception.
    assert result.is_error
    assert "invocation_exception" in result.content.value
    (child,) = owned(session, tool["id"])
    _entries, rows = history(session, rig["storage"], child)
    (row,) = rows.values()
    assert row["status"] == "unanswered"
    assert final_text(session, rig["conversation"]) == PARENT_ANSWER


# A number for ``task`` is no longer malformed: Pi coerces it to its text
# (DE45c-R3, U49); a list is not.
@pytest.mark.parametrize("arguments", [{}, {"task": [3]}, {"task": "x", "y": 1}])
def test_malformed_arguments_create_no_child(rig, arguments):
    """The call refuses arguments without a text ``task`` before any
    commit: an error result, no child."""
    wire = ScriptWire(arguments=arguments)
    defs, source = start(rig, wire)
    session = rig["session"]
    drain(session, defs, source)
    assert wire.order == ["parent", "parent"]
    tool = tool_row(session)
    assert owned(session, tool["id"]) == []
    (result,) = results(session, rig["conversation"])
    assert result.is_error


def test_without_the_extension_nothing_is_offered(rig):
    """A host that does not install the extension offers no ``subagent``
    tool, even when the seed authorizes it."""
    wire = ScriptWire()
    defs, source = start(rig, wire)
    registry: Registry = Registry()
    registry.install(Extension("coding", tools=(DurableTool(Probe.definition),)))
    other = AgentSource(registry)
    generation = definition(rig["root"], wire, agent=other, retry=NO_RETRY)
    session = rig["session"]
    drain(session, [generation, defs[1]], other)
    assert wire.offered[0] == ("parent", ["probe"])
    assert "child" not in wire.order
    (result,) = results(session, rig["conversation"])
    assert result.is_error
    assert owned(session, tool_row(session)["id"]) == []


# -- a process death inside the child -------------------------------------------

PROGRAM = r"""
import os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from test_subagent_tool import ScriptWire, start
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, cut, replay = sys.argv[1], sys.argv[3], sys.argv[4]
session = Session(open_sqlite_storage(path, mode="create"))
Conversations(session)


class Killing(ScriptWire):
    def hook(self, role, body):
        if role == "child" and cut == "provider":
            os.kill(os.getpid(), signal.SIGKILL)
            # Remain in the request until the kernel delivers the signal.
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")


rig = {"session": session, "root": Path(path).parent}
defs, source = start(
    rig, Killing(probe=True), probe_replay=replay, kill=cut == "tool"
)
scheduler = TaskScheduler(session, defs, agent=source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
"""


def killed(tmp_path, cut, replay):
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            PROGRAM,
            str(path),
            os.path.dirname(__file__),
            cut,
            replay,
        ],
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
        entries = transcript(entries)
        child_tools = [
            r["state"]["status"]
            for r in tasks(session, conversationId=child)
            if r["kind"] == TOOL_NAME
        ]
        return tool["id"], tool["state"]["status"], child, entries, rows, child_tools
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize(
    ("cut", "replay"),
    [("provider", "safe"), ("tool", "safe"), ("tool", "unsafe")],
)
def test_process_death_inside_the_child(tmp_path, monkeypatch, cut, replay):
    """A SIGKILL inside the child's provider request, or inside the child's
    ``probe`` call. Two reopens read the running call, one child, one input
    and one submission. The replay-safe call reruns, finds its child and
    gets its submission back; the child's interrupted request is retried, a
    replay-safe child tool reruns and an unsafe one ends interrupted, and
    the child answers once; the parent reports the answer."""
    isolated(monkeypatch, tmp_path)
    path = killed(tmp_path, cut, replay)
    recover_child_death(tmp_path, path, cut, replay)


def recover_child_death(tmp_path, path, cut, replay):
    """Two reopens, then the recovery; DE45e2 runs it in a fresh process too."""
    first = read_cut(path)
    assert read_cut(path) == first
    task, status, child, entries, rows, child_tools = first
    assert status == "running"
    assert len(rows) == 1
    (sid,) = rows
    if cut == "provider":
        assert [e["kind"] for e in entries] == ["pi.user"]
        assert child_tools == []
    else:
        assert [e["kind"] for e in entries] == ["pi.user", "pi.assistant"]
        assert child_tools == ["running"]
        assert probe_runs(tmp_path) == 1
    wire = ScriptWire(probe=True)
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        Conversations(session)
        defs, source, _snapshot = definitions(
            tmp_path, wire, probe_replay=replay, retry=GenerationRetry(True, 1, 1)
        )
        drain(session, defs, source)
        assert owned(session, task) == [child]
        row = tool_row(session)
        assert row["state"]["status"] == "terminal"
        assert row["state"]["outcome"]["status"] == "completed"
        entries, rows = history(session, session._owner.storage, child)
        entries = transcript(entries)
        assert list(rows) == [sid]
        assert rows[sid]["status"] == "done"
        assert [e["kind"] for e in entries] == [
            "pi.user",
            "pi.assistant",
            "pi.tool-result",
            "pi.assistant",
        ]
        assert text_of(entries[-1]) == CHILD_ANSWER
        tool_result = decode_canonical(entries[2]["model"][0])
        if cut == "tool" and replay == "unsafe":
            assert tool_result.is_error
            assert probe_runs(tmp_path) == 1
        else:
            assert not tool_result.is_error
            assert probe_runs(tmp_path) == (2 if cut == "tool" else 1)
        if cut == "provider":
            assert wire.order == ["child", "child", "parent"]
        else:
            assert wire.order == ["child", "parent"]
        (conversation,) = {
            r["conversationId"] for r in tasks(session, kind=GENERATION_NAME)
        } - {child}
        (result,) = results(session, conversation)
        assert not result.is_error and result.content.value == CHILD_ANSWER
        assert result.details == {"conversationId": child}
        assert final_text(session, conversation) == PARENT_ANSWER
        live = [
            r["id"]
            for r in tasks(session, conversationId=child)
            if r["state"]["status"] != "terminal"
        ]
        assert live == []
        # P19: the child's spend is on the child only, settled once each.
        child_usage = doc(session, USAGE_DOC, child)
        parent_usage = doc(session, USAGE_DOC, conversation)
        assert len(child_usage["settlements"]) == 2
        assert len(parent_usage["settlements"]) == 2
        return {"wire": list(wire.order), "probe_runs": probe_runs(tmp_path)}
    finally:
        session.close(timeout=10)
