"""DE30c: context and history at a fork entry (Pi v1.5.0).

Pi: storage scans and ``captureContextBounds`` through fork ancestry,
harness/context.ts, harness-context.test.ts ("synthesizes missing tool
results after a fork and drops results cut from their call", "reads the
context as of an earlier entry, as a fork at that entry starts"),
harness-conversations.test.ts ("paginates fork-aware history through deep
ancestor caps and same-commit prefixes") and harness-compaction.test.ts
("settles stale in a fork reset while it summarizes": a fork's reset is its
own). A fork's first generation sends the parent's context at the fork
entry plus the fork's own input; resets before and after the fork point
decide what each side sees. Memory, SQLite and a reopened SQLite Session;
SQLite SIGKILL cuts of a fork's creating commit in a child process.
"""

from __future__ import annotations

import json
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from generation_support import Wire, definition, seed

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentSystemMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.context import read_session_context
from pipy_harness.native.durable.conversations import (
    ROOT_CONVERSATION_ID,
    Conversation,
    Conversations,
)
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.inbox import admit
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.product_values import DurableProductError
from pipy_harness.native.durable.records import SubmissionId, TaskId
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.tx import ReadAfterWrite

OWNERLESS = {"kind": "ownerless"}


def user(text: str) -> AgentUserMessage:
    return AgentUserMessage(ProductContent(text))


def assistant(text: str, calls: tuple[str, ...] = ()) -> AgentAssistantMessage:
    return AgentAssistantMessage(
        ProductContent(text),
        tool_calls=tuple(
            AgentToolCall(call, f"tool-{call}", ProductContent("{}")) for call in calls
        ),
    )


class Rig:
    """A Session with ``Conversations`` and one generation scheduler.

    ``reopen()`` closes and reopens the SQLite Session for the ``reopen``
    flavour and is a no-op otherwise, so each test reads its state back.
    """

    def __init__(self, kind: str, tmp_path: Path, mode: str = "create") -> None:
        self.kind = kind
        self.tmp_path = tmp_path
        self.path = str(tmp_path / "forks.sqlite")
        self.wire = Wire()
        self.sessions: list[Session] = []
        self._open(mode)

    def _open(self, mode: str) -> None:
        storage = (
            MemoryStorage()
            if self.kind == "memory"
            else open_sqlite_storage(self.path, mode=mode)
        )
        self.session = Session(storage)
        self.sessions.append(self.session)
        self.harness = Conversations(self.session)
        self.task = definition(self.tmp_path, self.wire)
        self.scheduler = TaskScheduler(self.session, [self.task])
        self.scheduler.open()
        self.scheduler.resume()

    def reopen(self) -> None:
        if self.kind != "reopen":
            return
        self.session.close(timeout=10)
        self._open("open")

    def conversation(self, cid: int) -> Conversation:
        found = self.harness.conversation(cid)
        assert found is not None
        return found

    def append(self, conversation: Conversation, *messages: Any) -> Any:
        """Append ``messages`` (transcript messages or raw drafts) in one
        commit; returns the entries."""

        def write(tx: Any) -> list[Any]:
            return [
                tx.append_entry(
                    conversation.id,
                    message if type(message) is dict else message_entry(message),
                )
                for message in messages
            ]

        return conversation.commit(write)

    def generate(self, conversation: Conversation, text: str) -> list[str]:
        """Pi ``submit`` of an input in one commit (its ``pi.user`` entry and
        a generation), run to its end; returns the request the provider got."""

        calls = len(self.wire.calls)
        task_id = self.wait(self.start(conversation, text))
        assert len(self.wire.calls) == calls + 1, task_id
        return request(self.wire, calls)

    def start(self, conversation: Conversation, text: str) -> int:
        def submit(tx: Any) -> int:
            tx.append_entry(conversation.id, message_entry(user(text)))
            return tx.create_task(
                self.task,
                encode_canonical(seed(self.tmp_path)),
                ownership={"kind": "conversation"},
            )

        return conversation.commit(submit)

    def wait(self, task_id: int) -> int:
        done = threading.Event()

        def observe(publication: Any) -> None:
            if self.terminal(task_id):
                done.set()

        self.session.observe_commits(CommitCallback(observe))
        assert self.terminal(task_id) or done.wait(10)
        return task_id

    def terminal(self, task_id: int) -> bool:
        storage = self.session._owner.storage
        found = storage.task(TaskId(task_id))
        state: Any = None if found is None else found.to_tree()["state"]
        return state is not None and state["status"] == "terminal"

    def close(self) -> None:
        for each in self.sessions:
            with closing(each):
                pass


@pytest.fixture(name="rig", params=["memory", "sqlite", "reopen"])
def rig_fixture(tmp_path, request, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    rig = Rig(request.param, tmp_path)
    yield rig
    rig.close()


def request(wire: Wire, index: int) -> list[str]:
    """The non-system messages of the ``index``-th provider request."""
    _, kwargs = wire.calls[index]
    body = kwargs.get("json") or kwargs.get("body")
    if isinstance(body, (bytes, str)):
        body = json.loads(body)
    described = []
    for message in body["messages"]:
        if message["role"] in ("system", "developer"):
            continue
        content = message.get("content")
        if message["role"] == "tool":
            described.append(f"tool:{message['tool_call_id']}")
        else:
            described.append(f"{message['role']}:{content}")
    return described


def texts(view: Any) -> list[str]:
    described = []
    for message in view.messages:
        if type(message) is AgentSystemMessage:
            continue
        if type(message) is AgentUserMessage:
            described.append(f"user:{message.content.value}")
        elif type(message) is AgentAssistantMessage:
            described.append(f"assistant:{message.content.value}")
        else:
            described.append(f"tool:{message.provider_correlation_id}")
    return described


def entry_texts(conversation: Conversation, order: str | None = None) -> list[str]:
    found: list[str] = []
    cursor = None
    query = {} if order is None else {"order": order}
    while True:
        page = conversation.entries(query, 2, cursor)
        for entry in page.items:
            tree: Any = entry.to_tree()
            if "model" not in tree:
                found.append(tree["kind"])
                continue
            message: Any = decode_canonical(tree["model"][0])
            found.append(str(message.content.value))
        cursor = page.next
        if cursor is None:
            return found


# ─── a fork's first generation ───────────────────────────────────────────


def test_a_forks_first_request_is_the_parent_context_at_the_fork_entry_plus_input(
    rig,
):
    root = rig.harness.root()
    assert rig.generate(root, "a") == ["user:a"]
    answer = root.entries({}, 1).items[0]
    # The parent goes on after the fork point; none of that reaches the fork.
    assert rig.generate(root, "later") == ["user:a", "assistant:done", "user:later"]
    child = root.fork(answer.id, OWNERLESS)
    # Before its own input, the fork's context is the parent's at the entry.
    assert texts(child.context()) == texts(root.context(at=answer.id))
    assert child.context() == root.context(at=answer.id)
    assert rig.generate(child, "b") == ["user:a", "assistant:done", "user:b"]
    rig.reopen()
    root, child = rig.conversation(ROOT_CONVERSATION_ID), rig.conversation(child.id)
    # The fork's answer stays in the fork.
    assert texts(root.context()) == [
        "user:a",
        "assistant:done",
        "user:later",
        "assistant:done",
    ]
    assert texts(child.context()) == [
        "user:a",
        "assistant:done",
        "user:b",
        "assistant:done",
    ]
    # A second generation in the fork carries its own history.
    assert rig.generate(child, "c") == [
        "user:a",
        "assistant:done",
        "user:b",
        "assistant:done",
        "user:c",
    ]
    assert entry_texts(root, "ascending") == ["a", "done", "later", "done"]
    assert entry_texts(child, "ascending") == ["a", "done", "b", "done", "c", "done"]


def test_a_fork_at_a_call_sends_synthesized_results_for_the_cut_calls(rig):
    root = rig.harness.root()
    go, call, x, y = rig.append(
        root,
        user("go"),
        assistant("calling", ("x", "y")),
        {
            "kind": "pi.tool-result",
            "model": [
                encode_canonical(
                    AgentToolResultMessage(
                        "pipy-tool-x", "tool-x", ProductContent("x"), "x", False
                    )
                )
            ],
        },
        {"kind": "note"},
    )
    child = root.fork(call.id, OWNERLESS)
    assert texts(child.context()) == [
        "user:go",
        "assistant:calling",
        "tool:x",
        "tool:y",
    ]
    rig.reopen()
    child = rig.conversation(child.id)
    sent = rig.generate(child, "next")
    assert sent[:2] == ["user:go", "assistant:calling"]
    assert sent[2:] == ["tool:x", "tool:y", "user:next"]
    # The fork's results are the synthesized error results, not the parent's.
    view = rig.conversation(child.id).context(at=call.id)
    assert [m.is_error for m in view.messages[2:]] == [True, True]


# ─── resets before and after the fork point ─────────────────────────────


def test_a_parent_reset_before_the_fork_point_starts_the_forks_context(rig):
    root = rig.harness.root()
    rig.generate(root, "old")
    root.reset("handoff")
    rig.generate(root, "new")
    point = root.entries({}, 1).items[0]
    child = root.fork(point.id, OWNERLESS)
    rig.reopen()
    child = rig.conversation(child.id)
    assert rig.generate(child, "b") == [
        "user:handoff",
        "user:new",
        "assistant:done",
        "user:b",
    ]


def test_a_parent_reset_after_the_fork_point_never_reaches_the_fork(rig):
    root = rig.harness.root()
    rig.generate(root, "a")
    point = root.entries({}, 1).items[0]
    child = root.fork(point.id, OWNERLESS)
    root.reset()
    root.reset("parent handoff")
    assert texts(root.context()) == ["user:parent handoff"]
    rig.reopen()
    root, child = rig.conversation(ROOT_CONVERSATION_ID), rig.conversation(child.id)
    assert child.context().head is None
    assert rig.generate(child, "b") == ["user:a", "assistant:done", "user:b"]
    assert entry_texts(child, "ascending") == ["a", "done", "b", "done"]
    assert texts(root.context()) == ["user:parent handoff"]


def test_a_child_reset_cuts_the_inherited_entries_for_the_child_only(rig):
    root = rig.harness.root()
    rig.generate(root, "a")
    point = root.entries({}, 1).items[0]
    child = root.fork(point.id, OWNERLESS)
    done = child.reset("child handoff", request_id="cut").to_tree()
    assert done["status"] == "done"
    assert child.reset("child handoff", request_id="cut").to_tree() == done
    rig.reopen()
    root, child = rig.conversation(ROOT_CONVERSATION_ID), rig.conversation(child.id)
    assert child.context().head.id == done["entry"]
    assert rig.generate(child, "b") == ["user:child handoff", "user:b"]
    # The inherited entries stay in the child's history and its parent's
    # context; the child's reset is not visible from the parent.
    assert entry_texts(child, "ascending") == [
        "a",
        "done",
        "child handoff",
        "b",
        "done",
    ]
    assert texts(root.context()) == ["user:a", "assistant:done"]
    assert rig.generate(root, "c") == ["user:a", "assistant:done", "user:c"]
    assert texts(child.context(at=point.id)) == ["user:a", "assistant:done"]


def test_a_fork_before_a_parent_reset_reads_the_cut_history_without_resurrecting_it(
    rig,
):
    root = rig.harness.root()
    rig.generate(root, "a")
    point = root.entries({}, 1).items[0]
    root.reset("handoff")
    rig.generate(root, "next")
    # A fork created after the reset, at an entry before it.
    child = root.fork(point.id, OWNERLESS)
    rig.reopen()
    root, child = rig.conversation(ROOT_CONVERSATION_ID), rig.conversation(child.id)
    assert texts(child.context()) == ["user:a", "assistant:done"]
    assert rig.generate(child, "b") == ["user:a", "assistant:done", "user:b"]
    assert texts(root.context()) == [
        "user:handoff",
        "user:next",
        "assistant:done",
    ]
    assert rig.generate(root, "again") == [
        "user:handoff",
        "user:next",
        "assistant:done",
        "user:again",
    ]


def test_a_fork_is_idle_while_its_parent_runs_with_queued_items(rig):
    """A fork has its own inbox and runs: while the parent's generation
    runs and its reset queues, the fork's reset appends at once."""
    root = rig.harness.root()
    rig.generate(root, "a")
    point = root.entries({}, 1).items[0]
    child = root.fork(point.id, OWNERLESS)
    rig.wire.entered.clear()
    rig.wire.release.clear()
    task_id = rig.start(root, "b")
    try:
        assert rig.wire.entered.wait(10)
        root_reset = root.reset("p").to_tree()
        assert root_reset["status"] == "queued"
        child_reset = child.reset("c").to_tree()
        assert child_reset["status"] == "done"
        assert child_reset["conversationId"] == child.id
    finally:
        rig.wire.release.set()
    rig.wait(task_id)
    rig.reopen()
    child = rig.conversation(child.id)
    assert texts(child.context()) == ["user:c"]
    stored = rig.session._owner.storage.submission(SubmissionId(root_reset["id"]))
    assert stored is not None and stored.to_tree()["status"] == "queued"


def test_a_head_write_in_a_fork_may_start_at_an_inherited_input(rig):
    root = rig.harness.root()
    first = rig.append(root, user("one"), assistant("ok"))[0]
    rig.append(root, user("two"))
    point = root.entries({}, 1).items[0]
    child = root.fork(point.id, OWNERLESS)

    def write(tx: Any) -> Any:
        return admit(
            tx,
            child.id,
            "write",
            {
                "kind": "summary",
                "head": first.id,
                "model": [encode_canonical(user("summary"))],
            },
        )

    placed = child.commit(write).to_tree()
    assert placed["status"] == "done"
    rig.reopen()
    child = rig.conversation(child.id)
    assert texts(child.context()) == [
        "user:summary",
        "user:one",
        "assistant:ok",
        "user:two",
    ]
    # A head at an entry the fork cannot see stays refused.
    later = rig.append(rig.conversation(ROOT_CONVERSATION_ID), user("three"))[0]

    def invisible(tx: Any) -> Any:
        return admit(
            tx,
            child.id,
            "write",
            {
                "kind": "summary",
                "head": later.id,
                "model": [encode_canonical(user("s"))],
            },
        )

    with pytest.raises(DurableProductError, match="invalid_request"):
        child.commit(invisible)


def test_a_head_check_after_a_table_write_keeps_the_read_phase_rule(rig):
    """The visibility read is a table read: after a table write in the same
    commit it raises ``ReadAfterWrite``, as ``tx.entry`` did, and stores
    nothing."""
    root = rig.harness.root()
    first = rig.append(root, user("one"))[0]
    child = root.fork(first.id, OWNERLESS)

    def late(tx: Any) -> Any:
        tx.append_entry(child.id, {"kind": "note"})
        return head_write(child.id, first.id, "s")(tx)

    with pytest.raises(ReadAfterWrite, match=r"Tx\.entry\(\)"):
        child.commit(late)
    assert entry_texts(child) == ["one"]


def head_write(cid: int, head: int, text: str) -> Any:
    def write(tx: Any) -> Any:
        return admit(
            tx,
            cid,
            "write",
            {"kind": "summary", "head": head, "model": [encode_canonical(user(text))]},
        )

    return write


def test_a_busy_fork_queues_a_head_write_at_an_inherited_input(rig):
    """While the fork's own generation runs, a head write at an inherited
    input queues (placing it is a product run's boundary, DE30f); an entry
    past the fork point is refused before it queues."""
    root = rig.harness.root()
    first = rig.append(root, user("one"), assistant("ok"))[0]
    point = root.entries({}, 1).items[0]
    later = rig.append(root, user("hidden"))[0]
    child = root.fork(point.id, OWNERLESS)
    rig.wire.entered.clear()
    rig.wire.release.clear()
    task_id = rig.start(child, "two")
    try:
        assert rig.wire.entered.wait(10)
        queued = child.commit(head_write(child.id, first.id, "summary")).to_tree()
        assert queued["status"] == "queued"
        with pytest.raises(DurableProductError, match="invalid_request"):
            child.commit(head_write(child.id, later.id, "s"))
        # The parent is idle: its own writes never queue behind the fork.
        assert root.reset().to_tree()["status"] == "done"
    finally:
        rig.wire.release.set()
    rig.wait(task_id)
    rig.reopen()
    child = rig.conversation(child.id)
    stored = rig.session._owner.storage.submission(SubmissionId(queued["id"]))
    assert stored is not None and stored.to_tree()["status"] == "queued"
    assert texts(child.context()) == [
        "user:one",
        "assistant:ok",
        "user:two",
        "assistant:done",
    ]


# ─── a fork of a fork and fork-aware entry pages ────────────────────────


def test_a_fork_of_a_fork_sends_its_ancestry_through_each_fork_point(rig):
    root = rig.harness.root()
    rig.generate(root, "r1")
    r_point = root.entries({}, 1).items[0]
    rig.generate(root, "r2")
    child = root.fork(r_point.id, OWNERLESS)
    rig.generate(child, "c1")
    c_point = child.entries({}, 1).items[0]
    child.reset("child cut")
    grandchild = child.fork(c_point.id, OWNERLESS)
    rig.reopen()
    grandchild = rig.conversation(grandchild.id)
    assert rig.generate(grandchild, "g1") == [
        "user:r1",
        "assistant:done",
        "user:c1",
        "assistant:done",
        "user:g1",
    ]
    assert entry_texts(grandchild) == ["done", "g1", "done", "c1", "done", "r1"]
    assert texts(rig.conversation(child.id).context()) == ["user:child cut"]


def test_pages_fork_aware_history_through_deep_ancestor_caps_and_same_commit_prefixes(
    rig,
):
    root = rig.harness.root()
    rig.append(root, user("r1"))
    r2, _ = rig.append(root, user("r2"), user("r3"))
    child = root.fork(r2.id, OWNERLESS)
    c1 = rig.append(child, user("c1"))[0]
    rig.append(child, user("c2"))
    grandchild = child.fork(c1.id, OWNERLESS)
    rig.append(grandchild, user("g1"))
    rig.reopen()
    root, child, grandchild = (
        rig.conversation(cid) for cid in (ROOT_CONVERSATION_ID, child.id, grandchild.id)
    )
    assert entry_texts(root) == ["r3", "r2", "r1"]
    assert entry_texts(child) == ["c2", "c1", "r2", "r1"]
    assert entry_texts(grandchild) == ["g1", "c1", "r2", "r1"]
    assert entry_texts(grandchild, "ascending") == ["r1", "r2", "c1", "g1"]
    bounded = grandchild.entries(
        {"minEntryId": r2.id, "maxEntryId": c1.id, "conversationId": root.id}, 10
    )
    assert [entry.id for entry in bounded.items] == [c1.id, r2.id]
    # The context at each inherited entry is the same through every fork.
    for at in (r2.id, c1.id):
        assert grandchild.context(at=at) == child.context(at=at)
    assert texts(grandchild.context(at=r2.id)) == ["user:r1", "user:r2"]
    # An entry no fork point covers is not visible.
    for hidden in (r2.id + 1, c1.id + 1):
        with pytest.raises(ValueError, match="not visible"):
            grandchild.context(at=hidden)


def test_the_context_at_every_entry_equals_a_fork_at_that_entry(rig):
    root = rig.harness.root()
    first, call, result, note = rig.append(
        root,
        user("first"),
        assistant("calling", ("x",)),
        {
            "kind": "pi.tool-result",
            "model": [
                encode_canonical(
                    AgentToolResultMessage(
                        "pipy-tool-x", "tool-x", ProductContent("x"), "x", False
                    )
                )
            ],
        },
        {"kind": "note"},
    )
    reset = root.reset("fresh start").to_tree()["entry"]
    tail = rig.append(root, assistant("after reset"))[0].id
    ats = [first.id, call.id, result.id, note.id, reset, tail]
    forks = {at: root.fork(at, OWNERLESS).id for at in ats}
    rig.reopen()
    root = rig.conversation(ROOT_CONVERSATION_ID)
    for at, cid in forks.items():
        fork = rig.conversation(cid)
        assert fork.context() == root.context(at=at)
        assert read_session_context(rig.session, cid) == fork.context()


# ─── SIGKILL cuts (SQLite, child process) ─────────────────────────────────

_FORK_RUN_CHILD = """
import os, signal, sys, threading
sys.path.insert(0, sys.argv[3])
from generation_support import Wire, definition, seed
from pathlib import Path
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.sqlite_schema import TABLES
tmp = Path(sys.argv[4])
session = Session(open_sqlite_storage(sys.argv[1], mode="create"))
harness = Conversations(session)
root = harness.root()
task = definition(tmp, Wire())
def user(text):
    return message_entry(AgentUserMessage(ProductContent(text)))
point = root.commit(lambda tx: [
    tx.append_entry(1, user("a")),
    tx.append_entry(1, user("after")),
])[0]
def stop(db):
    count = db.execute(f"SELECT COUNT(*) FROM {TABLES['conversations']}").fetchone()
    if count[0] < 2:
        return
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")
setattr(sqlite, "_" + sys.argv[2] + "_commit", stop)
def fork_and_submit(tx):
    child = tx.fork_conversation(1, point.id, {"kind": "ownerless"})
    tx.append_entry(child.id, user("b"))
    tx.create_task(
        task,
        encode_canonical(seed(tmp)),
        ownership={"kind": "conversation"},
        conversation_id=child.id,
    )
session.commit(fork_and_submit)
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_a_fork_with_its_first_input(tmp_path, cut, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    path = kill_at_fork(tmp_path, cut)
    recover_fork_death(tmp_path, path, cut)


def kill_at_fork(tmp_path: Path, cut: str) -> Path:
    """SIGKILL the writer around the COMMIT of a fork with its first input."""
    path = tmp_path / "forks.sqlite"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _FORK_RUN_CHILD,
            str(path),
            cut,
            str(Path(__file__).parent),
            str(tmp_path),
        ],
        check=False,
        timeout=60,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    return path


def recover_fork_death(tmp_path: Path, path: Path, cut: str) -> dict[str, Any]:
    """Two reopens agree; the fork and its first input are both there or
    both absent, and the resumed generation sends its request once.
    DE45e2 runs this in a fresh writer process too."""

    def read() -> tuple[list[int], dict[int, list[str]]]:
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            harness = Conversations(session)
            ids = [c for c in range(1, 10) if harness.conversation(c) is not None]
            found = {}
            for cid in ids:
                conversation = harness.conversation(cid)
                assert conversation is not None
                found[cid] = entry_texts(conversation, "ascending")
            return ids, found
        finally:
            session.close(timeout=10)

    first, second = read(), read()
    assert first == second
    ids, found = first
    assert found[ROOT_CONVERSATION_ID] == ["a", "after"]
    rig = Rig("sqlite", tmp_path, "open")
    try:
        if cut == "before":
            assert ids == [ROOT_CONVERSATION_ID]
            assert rig.wire.calls == []
            root = rig.conversation(ROOT_CONVERSATION_ID)
            point = root.entries({"order": "ascending"}, 1).items[0]
            child = root.fork(point.id, OWNERLESS)
            assert rig.generate(child, "b") == ["user:a", "user:b"]
        else:
            (child_id,) = ids[1:]
            assert found[child_id] == ["a", "b"]
            # The resumed generation sends the fork's first request once.
            tasks = rig.session._owner.storage.scan_tasks(
                TaskQuery({"conversationId": child_id}), 10
            ).items
            (task,) = tasks
            rig.wait(task.id)
            assert len(rig.wire.calls) == 1
            assert request(rig.wire, 0) == ["user:a", "user:b"]
            child = rig.conversation(child_id)
            assert entry_texts(child, "ascending") == ["a", "b", "done"]
        return {"conversations": ids, "wire_calls": len(rig.wire.calls)}
    finally:
        rig.close()
