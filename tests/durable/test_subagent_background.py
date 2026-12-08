"""DE31f: background subagents (Pi v1.5.0 example 22).

Pi: ``test/examples/22-subagent-background.ts``. One ``subagent`` tool
starts named subagents (``spawn``), messages them (``send``, steer or
follow-up), stops them (``stop``) and lists them (``status``). A subagent's
conversation is owned by an anchor, a background task of the main
conversation that ends at once; a reporter, another background task,
delivers one message as a keyed input, waits for the answer on its owned
drain and posts it to the main conversation as a keyed follow-up input. The
main conversation's ordinary abort leaves them alone, its
``abort(background=True)`` reaches them, a subagent stays usable after its
answers, and a restart mid-answer delivers the answer once.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import SPEC, definition
from test_conversation_handles import history
from test_conversation_inputs import text_of
from test_tool_boundaries import isolated
from test_tool_conversations import owned, reopened, results, tasks

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import AGENT_DOC, AgentChange, ModelRef
from pipy_harness.native.durable.agent import configure as configure_agent
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.generation_tasks import GENERATION_NAME, TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Registry
from pipy_harness.native.durable.resolution import GENERATION_ADMISSION
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.subagent_background import (
    BACKGROUND_EXTENSION,
    BACKGROUND_SUBAGENT_TOOL,
    SUBAGENTS,
    background_subagent_extension,
)
from pipy_harness.native.durable.subagent_tool import subagent_extension
from pipy_harness.native.durable.submissions import open_run
from pipy_harness.native.durable.tool_execution import (
    builtin_registrations,
    define_tool_task,
)
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.models import ProviderRequest

MODEL = AgentChange(model=ModelRef(SPEC.provider_name, SPEC.model_id))
NO_RETRY = GenerationRetry(False, 0, 0)
SUMMARY = "A whale, a captain, an obsession."
WHALE = "Moby Dick."
CHAPTERS = "\n".join(f"Chapter {n}: more whaling." for n in range(1, 136))
SPAWN = "Start a subagent named reader that summarizes Moby Dick."
ASK = "Ask reader for the whale's name."
REPORT = f"[subagent reader answered, no reply needed] {SUMMARY}"
WAIT = 20


def _text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return ""


def _reply(text, calls=()):
    message = {"content": text}
    if calls:
        message["tool_calls"] = [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": "subagent", "arguments": json.dumps(arguments)},
            }
            for call_id, arguments in calls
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


class ScriptWire:
    """Example 22's faux script: each request is answered by its last
    message; the subagent's requests carry its instructions."""

    def __init__(self):
        self.order: list[str] = []
        self.bodies: list[tuple[str, dict]] = []
        self.calls = 0
        self.child_entered = threading.Event()
        self.child_release = threading.Event()
        self.child_release.set()

    def hook(self, role, body):
        """A subclass's cut point inside a request."""

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        messages = [m for m in body["messages"] if m["role"] != "system"]
        child = "You are the subagent" in json.dumps(body["messages"][:1])
        role = "child" if child else "main"
        self.order.append(role)
        self.bodies.append((role, body))
        self.hook(role, body)
        last = messages[-1]
        if child:
            self.child_entered.set()
            assert self.child_release.wait(WAIT)
            return _child_reply(_text(last))
        if last["role"] == "tool":
            return _reply(f"OK. {_text(last)}")
        self.calls += 1
        return _main_reply(f"call:{self.calls}", _text(last))


def _child_reply(text):
    """The subagent: short answers, a long chapter walk-through, and a busy
    upstream for one message (the child sleeps for its retry backoff)."""
    if "Summarize the plot" in text:
        return _reply(SUMMARY)
    if "whale called" in text:
        return _reply(WHALE)
    if "Tell me more" in text:
        return JsonResponse(503, {"error": {"message": "busy"}})
    return _reply(CHAPTERS)


_MAIN_CALLS = (
    (
        "Start a subagent",
        {
            "action": "spawn",
            "name": "reader",
            "message": "Summarize the plot of Moby Dick.",
        },
    ),
    (
        "whale's name",
        {"action": "send", "name": "reader", "message": "What is the whale called?"},
    ),
    (
        "every chapter",
        {
            "action": "send",
            "name": "reader",
            "message": "Now go through all chapters in detail.",
        },
    ),
    ("Stop reader", {"action": "stop", "name": "reader"}),
    ("my subagents", {"action": "status"}),
)


def _main_reply(call, text):
    """The main agent: a ``subagent`` call per user request (a literal
    argument object as given), ``Noted.`` for a report."""
    for marker, arguments in _MAIN_CALLS:
        if marker in text:
            return _reply("", ((call, arguments),))
    if text.startswith("{"):
        return _reply("", ((call, json.loads(text)),))
    if "[subagent" in text:
        return _reply("Noted.")
    return _reply("?")


def definitions(root, wire, *, retry=NO_RETRY):
    """A harness with the opt-in ``subagent-tools`` extension: its tool and
    its anchor and reporter tasks come with the agent source."""
    registry: Registry = Registry()
    registry.install(background_subagent_extension())
    source = AgentSource(registry)
    generation = definition(root, wire, agent=source, retry=retry)
    tool = define_tool_task({}, workspace_root=root)
    return [generation, tool], source


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


class Harness:
    """A Session with the DE30b creation hook, a main conversation whose
    agent names the model, and one running scheduler."""

    def __init__(self, root, backend, wire, *, path=None, create=True):
        self.root = Path(root)
        self.backend = backend
        self.path = path or self.root / "session.sqlite"
        self.wire = wire
        if backend == "memory":
            self.storage = MemoryStorage()
        else:
            mode = "create" if create else "open"
            self.storage = open_sqlite_storage(str(self.path), mode=mode)
        self.session = Session(self.storage)
        Conversations(self.session)
        if create:

            def make(tx):
                cid = tx.create_conversation({"kind": "ownerless"}).id
                configure_agent(tx, cid, MODEL)
                return cid

            self.main = self.session.commit(make)
        self.scheduler = None

    def start(self, retry=NO_RETRY):
        defs, source = definitions(self.root, self.wire, retry=retry)
        self.scheduler = TaskScheduler(self.session, defs, agent=source)
        self.scheduler.open()
        self.scheduler.resume()
        return self.scheduler

    def turn(self, text):
        """A user turn of the main agent: an input placed in a run whose
        generation's seed authorizes the ``subagent`` tool (the host's
        product admission does this for its own conversation)."""
        request = snapshot_provider_request(
            ProviderRequest(
                "",
                text,
                SPEC.provider_name,
                SPEC.model_id,
                self.root,
                messages=(AgentUserMessage(ProductContent(text)),),
                available_tools=(BACKGROUND_SUBAGENT_TOOL,),
            )
        )
        message = AgentUserMessage(ProductContent(text))

        async def change(tx):
            entry = await tx.append_entry(self.main, message_entry(message))
            task = await tx.create_task(
                GENERATION_ADMISSION,
                encode_canonical(request),
                ownership={"kind": "conversation"},
                conversation_id=self.main,
            )
            placed = await open_run(
                tx, self.main, entry.id, task, None, clear_failure=False
            )
            return placed.id

        async def run():
            return await self.session.acommit(change)

        return asyncio.run(run())

    def say(self, text):
        """A turn, then everything settles."""
        sid = self.turn(text)
        self.settle()
        return sid

    def settle(self, timeout=WAIT):
        """Every task terminal: reporters done and the main agent reacted."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rows = tasks(self.session)
            if rows and all(r["state"]["status"] == "terminal" for r in rows):
                return rows
            time.sleep(0.02)
        raise AssertionError((tasks(self.session), self.session.failure))

    def until(self, check, timeout=WAIT):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(0.01)
        raise AssertionError((tasks(self.session), self.session.failure))

    def registry(self):
        def read(tx):
            return tx.doc(SUBAGENTS, conversation_id=self.main).snapshot().thaw()

        return self.session.commit(read)

    def child(self, name="reader"):
        return self.registry()["agents"][name]["conversationId"]

    def reopen(self):
        rig = {"session": self.session, "storage": self.storage, "path": self.path}
        self.session = reopened(rig, self.backend)
        self.storage = rig["storage"]
        Conversations(self.session)
        return self.session

    def close(self):
        self.session.close(timeout=10)


@pytest.fixture(name="harness")
def harness_fixture(tmp_path, monkeypatch, backend):
    isolated(monkeypatch, tmp_path)
    value = Harness(tmp_path, backend, ScriptWire())
    try:
        yield value
    finally:
        value.close()


def transcript(session, cid):
    """``(kind, text)`` of a conversation's model entries, without its
    ``pi.system`` declarations; tool calls as their arguments."""
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    entries, _rows = history(session, session._owner.storage, cid)
    shown = []
    for entry in entries:
        if entry["kind"] == "pi.system" or "model" not in entry:
            continue
        message = decode_canonical(entry["model"][0])
        if entry["kind"] == "pi.assistant" and message.tool_calls:
            (call,) = message.tool_calls
            shown.append(("call", json.loads(call.arguments_json.value)))
        else:
            shown.append((entry["kind"], text_of(entry)))
    return shown


def by_kind(session, kind):
    return [r for r in tasks(session) if r["kind"] == kind]


def submissions(session, cid):
    return list(history(session, session._owner.storage, cid)[1].values())


# -- the extension is opt-in ----------------------------------------------------


def test_background_subagents_are_opt_in():
    """Defaults unchanged: nothing offers the tool; the extension carries
    the replay-unsafe tool and the anchor and reporter tasks."""
    assert "subagent" not in builtin_registrations()
    extension = background_subagent_extension()
    assert extension.name == BACKGROUND_EXTENSION == "subagent-tools"
    (tool,) = extension.tools
    assert tool.definition == BACKGROUND_SUBAGENT_TOOL
    assert tool.definition.name == "subagent"
    assert tool.registration.replay == "unsafe"
    assert [task.name for task in extension.tasks] == [
        "app.subagent-anchor",
        "app.subagent-reporter",
    ]
    schema = BACKGROUND_SUBAGENT_TOOL.input_schema
    assert schema["required"] == ["action"]
    assert schema["properties"]["action"]["enum"] == ["spawn", "send", "stop", "status"]
    # DE31e's foreground extension is a different extension of the same
    # tool name.
    assert subagent_extension().name != extension.name


# -- example 22 -------------------------------------------------------------------


def test_spawn_reports_the_answer_back(harness, backend):
    """The main agent answers at once; the subagent's answer arrives later
    as a follow-up input of the main conversation, which reacts."""
    harness.start()
    harness.say(SPAWN)
    session, wire = harness.session, harness.wire
    assert wire.order == ["main", "main", "child", "main"]
    child = harness.child()
    assert transcript(session, harness.main) == [
        ("pi.user", SPAWN),
        (
            "call",
            {
                "action": "spawn",
                "name": "reader",
                "message": "Summarize the plot of Moby Dick.",
            },
        ),
        ("pi.tool-result", "Started reader."),
        ("pi.assistant", "OK. Started reader."),
        ("pi.user", REPORT),
        ("pi.assistant", "Noted."),
    ]
    (result,) = results(session, harness.main)
    assert result.details == {"name": "reader", "conversationId": child}
    assert transcript(session, child) == [
        ("pi.user", "Summarize the plot of Moby Dick."),
        ("pi.assistant", SUMMARY),
    ]
    # The anchor (background, owned by the main conversation) owns the
    # child and ended at once; the reporter is background too.
    (anchor,) = by_kind(session, "app.subagent-anchor")
    (reporter,) = by_kind(session, "app.subagent-reporter")
    (call,) = by_kind(session, TOOL_NAME)
    for row in (anchor, reporter):
        assert row["background"] is True
        assert "owner" not in row
        assert row["conversationId"] == harness.main
        assert row["state"]["outcome"]["status"] == "completed"
    assert owned(session, anchor["id"]) == [child]
    registry = harness.registry()
    (answer,) = [
        e["id"]
        for e in history(session, session._owner.storage, child)[0]
        if e["kind"] == "pi.assistant"
    ]
    assert registry == {
        "agents": {"reader": {"conversationId": child, "reported": [answer]}},
        "reporters": {str(call["id"]): reporter["id"]},
    }
    # Keyed submissions: the message once, the report once.
    (delivered,) = submissions(session, child)
    assert delivered["requestId"] == f"subagent:{reporter['id']}"
    assert delivered["status"] == "done"
    report = [s for s in submissions(session, harness.main) if "requestId" in s]
    assert [s["requestId"] for s in report] == [f"subagent-report:{reporter['id']}"]
    # The child is the main agent's copy without the extension, with its
    # instructions; it is offered no tools.
    agent = session.commit(
        lambda tx: tx.doc(AGENT_DOC, conversation_id=child).snapshot().thaw()
    )
    assert agent["extensions"] == {"remove": [BACKGROUND_EXTENSION]}
    assert agent["instructions"].startswith('You are the subagent "reader".')
    child_bodies = [body for role, body in wire.bodies if role == "child"]
    assert all("tools" not in body for body in child_bodies)
    before = (transcript(session, harness.main), transcript(session, child), registry)
    harness.scheduler = None
    session = harness.reopen()
    assert (
        transcript(session, harness.main),
        transcript(session, child),
        harness.registry(),
    ) == before
    assert owned(session, anchor["id"]) == [child]


def test_send_status_and_a_child_usable_later(harness, backend):
    """``send`` reaches a subagent that answered before; it remembers its
    earlier messages. ``status`` lists it; unknown names and missing
    messages are answered without a commit. After a reopen the completed
    child is found by its anchor and answers a new message."""
    harness.start()
    harness.say(SPAWN)
    child = harness.child()
    harness.say(ASK)
    session, wire = harness.session, harness.wire
    # The child's second request carries its first exchange.
    child_bodies = [body for role, body in wire.bodies if role == "child"]
    assert "Summarize the plot" in json.dumps(child_bodies[-1]["messages"])
    assert transcript(session, child)[-2:] == [
        ("pi.user", "What is the whale called?"),
        ("pi.assistant", WHALE),
    ]
    assert transcript(session, harness.main)[-4:] == [
        ("pi.tool-result", "Sent to reader."),
        ("pi.assistant", "OK. Sent to reader."),
        ("pi.user", f"[subagent reader answered, no reply needed] {WHALE}"),
        ("pi.assistant", "Noted."),
    ]
    harness.say("What are my subagents doing?")
    harness.say(json.dumps({"action": "status", "name": "nobody"}))
    harness.say(json.dumps({"action": "send", "name": "nobody", "message": "hi"}))
    harness.say(json.dumps({"action": "send", "name": "reader"}))
    harness.say(json.dumps({"action": "stop"}))
    harness.say(json.dumps({"action": "spawn", "name": "reader", "message": "x"}))
    texts = [text for _call_id, text in results_text(session, harness.main)]
    assert texts[-6:] == [
        "reader: idle",
        "No subagents.",
        "No subagent named nobody.",
        "send needs a message.",
        "stop needs a name.",
        "reader already exists; use send.",
    ]
    # Two reporters, one per message; one anchor, one child.
    assert len(by_kind(session, "app.subagent-reporter")) == 2
    (anchor,) = by_kind(session, "app.subagent-anchor")
    harness.scheduler = None
    session = harness.reopen()
    assert owned(session, anchor["id"]) == [child]
    harness.start()
    harness.say(json.dumps({"action": "send", "name": "reader", "message": "Again."}))
    assert transcript(session, child)[-1] == ("pi.assistant", CHAPTERS)
    assert len(submissions(session, child)) == 3


def results_text(session, cid):
    return [(r.tool_request_id, r.content.value) for r in results(session, cid)]


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"action": "fly"},
        {"action": "status", "x": 1},
        {"action": "send", "name": 3},
    ],
)
def test_malformed_arguments_fail_the_call(harness, arguments):
    """Arguments outside Pi's parameters fail the call before any commit:
    an error result, no task, no child."""
    harness.start()
    harness.say(json.dumps(arguments) if arguments else "{}")
    session = harness.session
    (result,) = results(session, harness.main)
    assert result.is_error
    assert by_kind(session, "app.subagent-anchor") == []
    assert by_kind(session, "app.subagent-reporter") == []


def test_stop_aborts_the_childs_work_and_it_stays_usable(harness, backend):
    """``stop`` while the subagent has work (its run sleeps for a retry
    backoff, a message is queued behind it): its run is aborted, the queued
    message dropped, the call returns; a later ``send`` answers."""
    harness.start(retry=GenerationRetry(True, 1, 3_600_000, 3_600_000))
    harness.say(SPAWN)
    child = harness.child()
    conversation_submit(harness, child, "Tell me more.")
    conversation_submit(harness, child, "And more.")
    session, wire = harness.session, harness.wire

    def sleeping():
        rows = tasks(session, conversationId=child, kind=GENERATION_NAME)
        return rows[-1]["state"]["status"] == "sleeping"

    harness.until(sleeping)
    harness.say("Stop reader.")
    assert wire.order.count("child") == 2
    rows = submissions(session, child)
    assert [(r["status"], r.get("reason")) for r in rows[1:]] == [
        ("unanswered", "aborted"),
        ("unanswered", "aborted"),
    ]
    (_spawned, stopped) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert stopped["state"]["outcome"]["status"] == "aborted"
    assert transcript(session, harness.main)[-2:] == [
        ("pi.tool-result", "Stopped reader."),
        ("pi.assistant", "OK. Stopped reader."),
    ]
    (result,) = results(session, harness.main)[-1:]
    assert result.details == {"name": "reader", "conversationId": child}
    harness.say(ASK)
    assert transcript(session, child)[-1] == ("pi.assistant", WHALE)
    assert transcript(session, harness.main)[-1] == ("pi.assistant", "Noted.")


def conversation_submit(harness, cid, text):
    """A host input to a conversation (DE31h ``asubmit``)."""
    from pipy_harness.native.durable.conversation_host import asubmit

    async def run():
        return await asubmit(harness.scheduler, cid, {"type": "input", "content": text})

    return asyncio.run(run())


# -- aborts ------------------------------------------------------------------------


def marked(session, **query):
    return any(r["abortRequested"] for r in tasks(session, **query))


def mirror_marked(scheduler, **query):
    """The scheduler's record mirror, readable on an event loop."""
    rows = [r.to_tree() for r in scheduler.inspect()]
    return any(
        r["abortRequested"] and all(r.get(k) == v for k, v in query.items())
        for r in rows
    )


async def release_when(check, event):
    """Let a blocked request return once ``check`` holds; the native
    transport joins its request thread."""
    while not check():
        await asyncio.sleep(0.01)
    event.set()


def blocked_child(harness):
    """Spawn with the child's request held; return once it runs while the
    reporter waits for it."""
    harness.wire.child_release.clear()
    harness.start()
    harness.turn(SPAWN)
    assert harness.wire.child_entered.wait(WAIT)
    return harness.child()


def test_the_main_conversations_abort_leaves_them_alone(harness, backend):
    """An ordinary abort of the main conversation while the subagent
    answers reaches neither the background reporter nor the child: the
    answer is still reported."""
    child = blocked_child(harness)
    asyncio.run(harness.scheduler.aabort_conversation(harness.main))
    session = harness.session
    assert not marked(session)
    harness.wire.child_release.set()
    harness.settle()
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "completed"
    assert transcript(session, child)[-1] == ("pi.assistant", SUMMARY)
    assert transcript(session, harness.main)[-2:] == [
        ("pi.user", REPORT),
        ("pi.assistant", "Noted."),
    ]


def test_a_background_abort_reaches_them(harness, backend):
    """``abort(background=True)`` of the main conversation while the
    subagent answers: the reporter and the child's run are aborted, nothing
    is reported; the child stays usable."""
    child = blocked_child(harness)
    session, wire = harness.session, harness.wire

    async def stop_everything():
        await asyncio.gather(
            harness.scheduler.aabort_conversation(harness.main, background=True),
            release_when(
                lambda: mirror_marked(harness.scheduler, conversationId=child),
                wire.child_release,
            ),
        )

    asyncio.run(stop_everything())
    harness.settle()
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "aborted"
    (anchor,) = by_kind(session, "app.subagent-anchor")
    assert anchor["state"]["outcome"]["status"] == "completed"
    (generation,) = tasks(session, conversationId=child, kind=GENERATION_NAME)
    assert generation["state"]["outcome"]["status"] == "aborted"
    (delivered,) = submissions(session, child)
    assert (delivered["status"], delivered["reason"]) == ("unanswered", "aborted")
    assert all(
        "[subagent" not in text for _k, text in transcript(session, harness.main)
    )
    assert harness.registry()["agents"]["reader"]["reported"] == []
    harness.say(ASK)
    assert transcript(session, child)[-1] == ("pi.assistant", WHALE)
    assert transcript(session, harness.main)[-1] == ("pi.assistant", "Noted.")


def test_a_subagent_stopped_mid_answer_reports_nothing(harness, backend):
    """The host aborts the subagent's conversation while it answers
    (DE31h): the reporter's wait settles ``unanswered`` (``aborted``), it
    completes without a report and the main agent gets no input."""
    child = blocked_child(harness)
    session, wire = harness.session, harness.wire
    from pipy_harness.native.durable.conversation_host import aabort

    async def stop_child():
        await asyncio.gather(
            aabort(harness.scheduler, child, False),
            release_when(
                lambda: mirror_marked(harness.scheduler, conversationId=child),
                wire.child_release,
            ),
        )

    asyncio.run(stop_child())
    harness.settle()
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "completed"
    (delivered,) = submissions(session, child)
    assert (delivered["status"], delivered["reason"]) == ("unanswered", "aborted")
    assert [k for k, _text in transcript(session, harness.main)][-1] == "pi.assistant"
    assert all(
        "[subagent" not in text for _k, text in transcript(session, harness.main)
    )


# -- a restart mid-answer -----------------------------------------------------------

PROGRAM = r"""
import os, signal, sys, threading
sys.path.insert(0, sys.argv[2])
from pathlib import Path
from test_subagent_background import SPAWN, Harness, ScriptWire

path, cut = Path(sys.argv[1]), sys.argv[3]


class Killing(ScriptWire):
    def hook(self, role, body):
        reporting = "[subagent" in str(body["messages"][-1])
        if (cut == "child" and role == "child") or (cut == "report" and reporting):
            os.kill(os.getpid(), signal.SIGKILL)
            # Remain in the request until the kernel delivers the signal.
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")


harness = Harness(path.parent, "sqlite", Killing(), path=path)
harness.start()
harness.turn(SPAWN)
threading.Event().wait(30)
"""


def killed(tmp_path, cut):
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(path), os.path.dirname(__file__), cut],
        timeout=60,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL, result
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    return path


def read_cut(path):
    """What the cut left, on a fresh Session."""
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (reporter,) = [
            r for r in tasks(session) if r["kind"] == "app.subagent-reporter"
        ]
        (anchor,) = [r for r in tasks(session) if r["kind"] == "app.subagent-anchor"]
        (child,) = owned(session, anchor["id"])
        main = reporter["conversationId"]
        return (
            reporter["state"],
            transcript(session, main),
            transcript(session, child),
            [(r["status"], r.get("requestId")) for r in submissions(session, child)],
            [r.get("requestId") for r in submissions(session, main)],
            main,
            child,
        )
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("cut", ["child", "report"])
def test_a_restart_mid_answer_reports_once(tmp_path, monkeypatch, cut):
    """A SIGKILL while the subagent answers, or while the main agent answers
    its report. Two reopens read the same state. After the restart the
    reporter reruns its phase and gets its submission back, the child's
    request is retried and answers once, and the main conversation gets
    the report once."""
    isolated(monkeypatch, tmp_path)
    path = killed(tmp_path, cut)
    first = read_cut(path)
    assert read_cut(path) == first
    state, main_seen, child_seen, child_rows, main_keys, main, child = first
    assert child_rows[0][1].startswith("subagent:")
    if cut == "child":
        assert state["status"] == "running"
        assert state["checkpoint"] == {"phase": "deliver"}
        assert child_seen == [("pi.user", "Summarize the plot of Moby Dick.")]
        assert child_rows[0][0] == "placed"
        assert main_seen[-1] == ("pi.assistant", "OK. Started reader.")
    else:
        assert state["status"] == "terminal"
        assert child_seen[-1] == ("pi.assistant", SUMMARY)
        assert main_seen[-1] == ("pi.user", REPORT)
    wire = ScriptWire()
    harness = Harness(tmp_path, "sqlite", wire, path=path, create=False)
    harness.main = main
    try:
        harness.start(retry=GenerationRetry(True, 1, 1))
        harness.settle()
        session = harness.session
        assert wire.order == (["child", "main"] if cut == "child" else ["main"])
        assert transcript(session, child) == [
            ("pi.user", "Summarize the plot of Moby Dick."),
            ("pi.assistant", SUMMARY),
        ]
        assert transcript(session, main)[-2:] == [
            ("pi.user", REPORT),
            ("pi.assistant", "Noted."),
        ]
        assert [k for k, t in transcript(session, main)].count("pi.user") == 2
        (delivered,) = submissions(session, child)
        assert delivered["status"] == "done"
        reports = [r for r in submissions(session, main) if "requestId" in r]
        assert len(reports) == 1 and reports[0]["status"] == "done"
        (reporter,) = by_kind(session, "app.subagent-reporter")
        assert reporter["state"]["outcome"]["status"] == "completed"
        assert harness.registry()["agents"]["reader"]["reported"] != []
    finally:
        harness.close()


# -- the task commit surface (DE31f) -------------------------------------------------


@pytest.fixture(name="rig")
def rig_fixture(tmp_path, backend):
    from task_migration_support import Rig

    value = Rig(backend, tmp_path)
    value.tmp = tmp_path
    try:
        yield value
    finally:
        value.close()


def test_a_task_commit_creates_background_work_and_its_child(rig):
    """``create_conversation_task`` makes a task the conversation owns
    (background when asked); ``create_conversation(owner)`` takes this task
    or a task the same commit created, never an older one; ``configure``
    reaches a conversation the commit created."""
    from generation_support import Wire
    from test_conversation_children import finish, start
    from test_conversation_handles import DONE

    from pipy_harness.native.durable.scheduler import UnsupportedTaskExecution
    from pipy_harness.native.durable.subagent_background import ANCHOR

    seen = {}

    async def phase(row, runtime, _context):
        async def create(tx, _row):
            anchor = await tx.create_conversation_task(ANCHOR, None, background=True)
            plain = await tx.create_conversation_task(ANCHOR, None)
            child = await tx.create_conversation(anchor)
            await tx.configure(child.id, AgentChange(instructions="child"))
            seen.update(anchor=anchor, plain=plain, child=child.id)

        await runtime.commit(create)

        async def foreign(tx, _row):
            await tx.create_conversation(seen["anchor"])

        try:
            await runtime.commit(foreign)
        except UnsupportedTaskExecution as error:
            seen["foreign"] = str(error)

        async def wrong(tx, _row):
            await tx.create_conversation_task(ANCHOR, None, background=1)

        try:
            await runtime.commit(wrong)
        except TypeError as error:
            seen["flag"] = str(error)
        await runtime.commit(lambda _tx, _row: DONE)

    task = start(rig, phase, Wire(), defs=(ANCHOR,))
    assert finish(rig, task) == DONE
    anchor = rig.record(seen["anchor"])
    plain = rig.record(seen["plain"])
    assert anchor["background"] is True and plain["background"] is False
    assert "owner" not in anchor and anchor["conversationId"] == rig.conversation
    assert owned(rig.session, seen["anchor"]) == [seen["child"]]
    assert "created" in seen["foreign"]
    assert "bool" in seen["flag"]


def test_a_waiting_reporter_holds_the_main_conversation(harness, backend):
    """Decision 57: while a reporter waits for its subagent (here sleeping
    for a retry backoff), the main conversation's next turn does not run,
    so its ``stop`` cannot reach that work; the host's abort of the
    subagent frees it, nothing is reported, and the queued turn runs."""
    from pipy_harness.native.durable.conversation_host import aabort

    harness.start(retry=GenerationRetry(True, 1, 3_600_000, 3_600_000))
    spawn = {"action": "spawn", "name": "reader", "message": "Tell me more."}
    harness.turn(json.dumps(spawn))
    session = harness.session

    def child_sleeping():
        agents = harness.registry()["agents"]
        if "reader" not in agents:
            return False
        rows = tasks(
            session,
            conversationId=agents["reader"]["conversationId"],
            kind=GENERATION_NAME,
        )
        return bool(rows) and rows[-1]["state"]["status"] == "sleeping"

    harness.until(child_sleeping)
    harness.turn("Stop reader.")
    time.sleep(0.5)
    assert transcript(session, harness.main)[-1] == ("pi.user", "Stop reader.")
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["status"] == "running"
    asyncio.run(aabort(harness.scheduler, harness.child(), False))
    harness.settle()
    (reporter,) = by_kind(session, "app.subagent-reporter")
    assert reporter["state"]["outcome"]["status"] == "completed"
    assert transcript(session, harness.main)[-2:] == [
        ("pi.tool-result", "Stopped reader."),
        ("pi.assistant", "OK. Stopped reader."),
    ]
    assert all(
        "[subagent" not in text for _k, text in transcript(session, harness.main)
    )
