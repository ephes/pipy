"""DE28f: Pi 1.5 observer, watch, view and graph traces against native (P28).

The Pi capture in ``tests/fixtures/durable/watches-views.expected.json``
comes from ``scripts/durable_reference/cases/watches-views.mts`` (Pi durable
1.5.0, pin ``f9a26365``): a session document observer through change,
retirement and recreation to the close; a document watch whose listener is
held while three commits and a retirement land (one folded call); a
conversation view with the window ``min=2, max=3``; the task graph through a
missing definition, an owned conversation and the blocked refresh of an
install; each on MemoryStorage and Node SQLite, and an observer and a view
attached to a reopened SQLite file. Native runs the same scenarios on Memory
and SQLite and the reopen on a reopened SQLite file.

Pi's Harness creates the conversation's built-in documents with the
conversation; native's Session leaves that to its product (DE30b), so the
native scenario creates them in the same commit, a non-mounted stand-in for
``pi.live`` included, which keeps the record IDs equal. Declared differences
(``_masked``), each with its owner:

- ``pi.live`` is not mounted: native has none (bridge U33, DE28f run cases).
- ``pi.usage`` carries native's ``settlements`` ledger (DE18 usage
  settlement keys), which Pi's usage document has not.

Pi's ``pi.provider`` ``sessionId`` is a random UUID; the capture and the
native scenario both write ``"<uuid>"``.
"""

from __future__ import annotations

import asyncio
import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.durable.agent import AGENT_DOC
from pipy_harness.native.durable.conversation_views import ConversationWindow
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.generation import PROVIDER_DOC, USAGE_DOC
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures/durable/watches-views.expected.json"
)
WAIT = 10


def _never(*_: object) -> bool:
    return False


COUNTER = define_doc(
    "test.p28.counter", 1, "session", lambda: {"count": 0}, checkpoint_when=_never
)
NOTE: Any = define_doc(
    "test.p28.note",
    1,
    "conversation",
    lambda: {"lines": []},
    "latest",
    "initial",
    checkpoint_when=_never,
)
# Takes the record ID Pi's ``pi.live`` takes; not a mounted kind.
LIVE_STAND_IN: Any = define_doc(
    "test.p28.live",
    1,
    "conversation",
    lambda: {},
    "latest",
    "initial",
    checkpoint_when=_never,
)


async def _blocked_until_aborted(task, runtime, context):
    while not runtime.signal.cancelled:
        await asyncio.sleep(0.002)


async def _no_abort(task, runtime, context):
    pass


STEP: Any = define_task(
    "test.p28.step",
    1,
    lambda _: {"phase": "run"},
    {"run": _blocked_until_aborted},
    _no_abort,
)


def expected() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text())


def until(check, what):
    deadline = time.monotonic() + WAIT
    while not check():
        assert time.monotonic() < deadline, what
        time.sleep(0.005)


def end_tree(end) -> dict[str, Any]:
    if end.kind in ("failed", "listener_error"):
        return {"end": end.kind, "error": str(end.error)}
    return {"end": end.kind}


class Opener:
    """Fresh storages of one backend; SQLite reopens its one file."""

    def __init__(self, backend, tmp_path):
        self.backend, self.path, self.opened = backend, tmp_path / "p28.sqlite", 0

    def __call__(self):
        if self.backend == "memory":
            return MemoryStorage()
        mode = "open" if self.opened else "create"
        self.opened += 1
        return open_sqlite_storage(str(self.path), mode=mode)


class Recorder:
    def __init__(self, trace, label=None, view=False):
        self.trace, self.label, self.view = trace, label, view

    def _push(self, item):
        self.trace.append(item if self.label is None else {self.label: item})

    def advance(self, call, context):
        if self.view:
            self._push(
                {"call": {"value": view_tree(call.value), "ops": call.ops.thaw()}}
            )
        elif hasattr(call, "retired") and self.label is not None:
            self._push(
                {
                    "value": call.value.thaw(),
                    "ops": call.ops.thaw(),
                    "retired": call.retired,
                }
            )
        else:
            self._push({"call": {"value": call.value.thaw(), "ops": call.ops.thaw()}})

    def end(self, end):
        self._push(end_tree(end))


def view_tree(value) -> dict[str, Any]:
    tree = value.thaw()
    tree.pop("conversation")
    return tree


def new_conversation(session) -> int:
    return session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id


def harness_conversation(session) -> int:
    """A conversation with the built-in documents Pi's Harness creates with it."""

    def create(tx):
        conversation = tx.create_conversation({"kind": "ownerless"}).id
        tx.doc(AGENT_DOC, conversation_id=conversation)
        tx.doc(LIVE_STAND_IN, conversation_id=conversation)
        tx.doc(INBOX, conversation_id=conversation)
        tx.doc(PROVIDER_DOC, conversation_id=conversation)["sessionId"] = "<uuid>"
        tx.doc(USAGE_DOC, conversation_id=conversation)
        return conversation

    return session.commit(create)


# -- scenarios ------------------------------------------------------------------------


def document_observer(open_storage) -> list[Any]:
    session = Session(open_storage())
    trace: list[Any] = []

    def add(by):
        def change(tx):
            tx.doc(COUNTER)["count"] += by

        session.commit(change)

    absent = session.observe_doc(COUNTER, Recorder(trace, "absent"))
    trace.append({"absent": absent is None})
    add(1)
    first = session.observe_doc(COUNTER, Recorder(trace, "first"))
    assert first is not None
    trace.append({"attached": first.value.thaw()})
    add(2)

    def two(tx):
        doc = tx.doc(COUNTER)
        doc["count"] += 1
        doc["name"] = "n"

    session.commit(two)
    conversation = new_conversation(session)
    session.commit(
        lambda tx: tx.doc(NOTE, conversation_id=conversation)["lines"].append("other")
    )
    session.commit(lambda tx: tx.retire_doc(COUNTER))

    def recreate(tx):
        tx.doc(COUNTER)["count"] = 5

    session.commit(recreate)
    second = session.observe_doc(COUNTER, Recorder(trace, "second"))
    assert second is not None
    trace.append({"attached": second.value.thaw()})
    first.detach()
    add(1)
    session.close(timeout=WAIT)
    return trace


def document_watch(open_storage) -> list[Any]:
    session = Session(open_storage())
    trace: list[Any] = []
    conversation = new_conversation(session)

    def push(line):
        session.commit(
            lambda tx: tx.doc(NOTE, conversation_id=conversation)["lines"].append(line)
        )

    push("a")
    watch = session.watch_doc(NOTE, conversation_id=conversation)
    assert watch is not None
    trace.append({"acquired": watch.value.thaw()})
    entered, gate = threading.Event(), threading.Event()
    calls = []

    async def listener(call, _context):
        trace.append(
            {
                "call": {
                    "value": call.value.thaw(),
                    "ops": call.ops.thaw(),
                    "retired": call.retired,
                }
            }
        )
        calls.append(call)
        if len(calls) == 1:
            entered.set()
            while not gate.is_set():
                await asyncio.sleep(0.002)

    watch.start(listener)
    push("b")
    assert entered.wait(WAIT)
    push("c")
    push("d")
    session.commit(lambda tx: tx.retire_doc(NOTE, conversation_id=conversation))
    push("e")
    gate.set()
    until(lambda: len(calls) == 2, "the folded call")
    trace.append({"stop": end_tree(watch.stop())})
    other = session.watch_doc(NOTE, conversation_id=conversation)
    assert other is not None
    other.start(lambda *_: None)
    session.close(timeout=WAIT)
    trace.append({"close": end_tree(other.wait_closed(timeout=WAIT))})
    return trace


def conversation_view(open_storage) -> list[Any]:
    session = Session(open_storage())
    trace: list[Any] = []
    conversation = harness_conversation(session)

    def append(n):
        session.commit(
            lambda tx: tx.append_entry(conversation, {"kind": "note", "data": n})
        )

    for n in range(3):
        append(n)
    observation = session.observe_conversation(
        conversation,
        Recorder(trace, view=True),
        window=ConversationWindow(min=2, max=3),
    )
    trace.append({"attached": view_tree(observation.value)})
    append(3)
    append(4)

    def both(tx):
        tx.append_entry(conversation, {"kind": "note", "data": 5})
        tx.doc(USAGE_DOC, conversation_id=conversation)["tools"]["t"] = {"calls": 1}

    session.commit(both)
    session.commit(lambda tx: tx.doc(NOTE, conversation_id=conversation))
    session.close(timeout=WAIT)
    return trace


def task_graph(open_storage) -> list[Any]:
    session = Session(open_storage())
    registry: Any = Registry()
    scheduler = TaskScheduler(session, [], agent=AgentSource(registry))
    scheduler.open()
    trace: list[Any] = []
    conversation = harness_conversation(session)
    observation = scheduler.observe_task_graph(Recorder(trace))
    trace.append({"attached": observation.value.thaw()})
    task = session.commit(
        lambda tx: tx.create_task(
            STEP,
            None,
            conversation_id=conversation,
            ownership={"kind": "conversation"},
        )
    )
    session.commit(lambda tx: tx.create_conversation({"kind": "task", "taskId": task}))
    registry.install(Extension("p28", tasks=(STEP,)))
    until(lambda: len(trace) > 3, "the blocked refresh")
    session.close(timeout=WAIT)
    return trace


def reopened(tmp_path) -> list[Any]:
    path = str(tmp_path / "reopen.sqlite")
    trace: list[Any] = []
    session = Session(open_sqlite_storage(path, mode="create"))
    conversation = new_conversation(session)

    def stored(tx):
        tx.doc(COUNTER)["count"] = 3
        tx.append_entry(conversation, {"kind": "note", "data": "stored"})

    session.commit(stored)
    session.close(timeout=WAIT)
    session = Session(open_sqlite_storage(path, mode="open"))
    observation = session.observe_doc(COUNTER, Recorder(trace, "doc"))
    assert observation is not None
    trace.append({"attached": observation.value.thaw()})

    def add(tx):
        tx.doc(COUNTER)["count"] += 1

    session.commit(add)
    session.close(timeout=WAIT)
    session = Session(open_sqlite_storage(path, mode="open"))
    view_trace: list[Any] = []
    view = session.observe_conversation(
        conversation,
        Recorder(view_trace, view=True),
        window=ConversationWindow(min=2, max=3),
    )
    trace.append({"view": view_tree(view.value)})
    session.commit(
        lambda tx: tx.append_entry(conversation, {"kind": "note", "data": "after"})
    )
    session.close(timeout=WAIT)
    for item in view_trace:
        trace.append({"view": item.get("call", item)})
    return trace


SCENARIOS = {
    "observer": document_observer,
    "watch": document_watch,
    "view": conversation_view,
    "graph": task_graph,
}


# -- declared differences -------------------------------------------------------------


def _without_live(docs):
    return {kind: value for kind, value in docs.items() if kind != "pi.live"}


def _masked(tree: Any) -> Any:
    """Pi's trace with ``pi.live`` dropped; native's ``settlements`` dropped."""
    tree = copy.deepcopy(tree)

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("docs"), dict):
                node["docs"] = _without_live(node["docs"])
                usage = node["docs"].get("pi.usage")
                if isinstance(usage, dict):
                    usage.pop("settlements", None)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(tree)
    return tree


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_native_traces_match_pi(backend, scenario, tmp_path):
    native = SCENARIOS[scenario](Opener(backend, tmp_path))
    assert _masked(native) == _masked(expected()[backend][scenario])


def test_reopened_sqlite_trace_matches_pi(tmp_path):
    assert _masked(reopened(tmp_path)) == _masked(expected()["reopen"])


def test_pi_capture_is_the_same_on_memory_and_sqlite():
    capture = expected()
    assert capture["memory"] == capture["sqlite"]


def test_masks_change_only_the_declared_paths():
    pi = expected()["memory"]["view"]
    masked = _masked(pi)
    assert "pi.live" in json.dumps(pi) and "pi.live" not in json.dumps(masked)
    assert _masked(masked) == masked
    for scenario in ("observer", "watch", "graph"):
        assert _masked(expected()["memory"][scenario]) == expected()["memory"][scenario]
