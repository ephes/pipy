"""DE28f: publication cost budgets for W watchers and H publication bytes.

The DE09 debt (docs/durable-completed-projection.md, "Publication cost"):
each completed projection thawed every table write of every publication to
filter it, so W watches cost O(W x H) copying on the Session line. The work is
counted, not timed: every ``OwnedJson.thaw`` adds the tokens it rebuilds, and
a publication's cost is what one commit and its publication thaw. A watcher
may add a small constant (``PER_WATCHER`` tokens), never a share of the
publication's size.

Declared workloads (``WORKLOADS``): W in {1, 16} completed projections,
document watches and conversation view observers on one conversation, plus a
task graph observer; a publication on another conversation of a task whose
input and checkpoint hold H tokens and an entry of H tokens (the debt's
"task checkpoints on other conversations"), and a publication on the
watched conversation that appends an H-token entry and changes the watched
document by H tokens. H is a list of 1,024 small objects (6,146 tokens, about
24 KB of JSON per value). Memory, SQLite and a reopened SQLite file.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from pipy_harness.native.agent.json_values import OwnedJson
from pipy_harness.native.durable.completed_projection import observe_completed
from pipy_harness.native.durable.conversation_views import ConversationWindow
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

WAIT = 10
H = 4096
PER_WATCHER = 64
WORKLOADS = [1, 16]

NOTE: Any = define_doc(
    "test.budget.note",
    1,
    "conversation",
    lambda: {"items": []},
    "latest",
    "initial",
    checkpoint_when=lambda *_: False,
)


async def _no_abort(task, runtime, context):
    pass


# Never installed: the task stays pending (missing_task) and runs nothing.
HEAVY: Any = define_task(
    "test.budget.heavy",
    1,
    lambda items: {"phase": "run", "items": items},
    {},
    _no_abort,
)


class Thaws:
    """Counts the tokens every ``OwnedJson.thaw`` rebuilds while armed."""

    def __init__(self, monkeypatch):
        self.tokens = 0
        self.armed = False
        self.thread = 0
        original = OwnedJson.thaw

        def counted(value):
            if self.armed and threading.get_ident() == self.thread:
                self.tokens += len(value._tokens)
            return original(value)

        monkeypatch.setattr(OwnedJson, "thaw", counted)

    def measure(self, session, body) -> int:
        self.tokens, self.armed = 0, True
        self.thread = threading.get_ident()
        try:
            body()
            session.read_on_line(lambda: None)  # the publication has run
        finally:
            self.armed = False
        return self.tokens


class Quiet:
    def advance(self, call, context):
        pass

    def end(self, end):
        pass


def opened(backend, tmp_path) -> Session:
    if backend == "memory":
        return Session(MemoryStorage())
    path = str(tmp_path / "budget.sqlite")
    if backend == "reopen":
        first = Session(open_sqlite_storage(path, mode="create"))
        first.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
        first.close(timeout=WAIT)
        return Session(open_sqlite_storage(path, mode="open"))
    return Session(open_sqlite_storage(path, mode="create"))


def items(tag: str) -> list[Any]:
    return [{"n": n, "tag": tag} for n in range(H // 4)]


async def costs(session: Session, watchers: int, thaws: Thaws) -> dict[str, int]:
    """Tokens one foreign and one watched publication thaw with ``watchers``."""
    scheduler = TaskScheduler(session, [])
    await scheduler.aopen()

    async def create(tx):
        watched = (await tx.create_conversation({"kind": "ownerless"})).id
        await tx.doc(NOTE, conversation_id=watched)
        return watched, (await tx.create_conversation({"kind": "ownerless"})).id

    watched, foreign = await session.acommit(create)
    held: list[Any] = []
    for _ in range(watchers):
        watch = await observe_completed(session, watched)

        async def consume(_snapshot):
            pass

        watch.start(consume)
        held.append(watch)
        held.append(await session.aobserve_doc(NOTE, Quiet(), conversation_id=watched))
        held.append(
            await session.aobserve_conversation(
                watched, Quiet(), window=ConversationWindow(min=2, max=4)
            )
        )
    held.append(await scheduler.aobserve_task_graph(Quiet()))

    def foreign_commit():
        def write(tx):
            tx.create_task(
                HEAVY,
                items("input"),
                conversation_id=foreign,
                ownership={"kind": "conversation"},
            )
            tx.append_entry(foreign, {"kind": "note", "data": items("entry")})

        session.commit(write)

    def watched_commit():
        def write(tx):
            tx.append_entry(watched, {"kind": "note", "data": items("entry")})
            tx.doc(NOTE, conversation_id=watched)["items"].extend(items("doc"))

        session.commit(write)

    result = {
        "foreign": await asyncio.to_thread(thaws.measure, session, foreign_commit),
        "watched": await asyncio.to_thread(thaws.measure, session, watched_commit),
    }
    for watch in held[0::3][:watchers]:
        watch.stop()
    return result


def measured(backend, tmp_path, watchers, thaws) -> dict[str, int]:
    session = opened(backend, tmp_path)
    try:
        return asyncio.run(costs(session, watchers, thaws))
    finally:
        session.close(timeout=WAIT)


def value_tokens() -> int:
    """The tokens of one H-item value as a write holds it."""
    return len(OwnedJson(items("x"))._tokens)


@pytest.mark.parametrize("backend", ["memory", "sqlite", "reopen"])
@pytest.mark.parametrize("watchers", WORKLOADS)
def test_a_watcher_adds_a_constant_not_a_share_of_the_publication(
    backend, watchers, tmp_path, monkeypatch
):
    """W watchers on one conversation cost one mount's work once, plus a
    constant each; a publication elsewhere costs them nothing but the constant."""
    thaws = Thaws(monkeypatch)
    alone = measured(backend, tmp_path / "alone", 0, thaws)
    one = measured(backend, tmp_path / "one", 1, thaws)
    many = measured(backend, tmp_path / "many", watchers, thaws)
    value = value_tokens()
    # A foreign publication: nothing per watcher beyond the constant.
    assert many["foreign"] - alone["foreign"] <= (watchers + 1) * PER_WATCHER, (
        alone,
        many,
    )
    # A watched one: the view mount takes the appended entry once (its
    # record and the splice it hands every observer); every further watcher
    # adds only the constant.
    assert one["watched"] - alone["watched"] <= 4 * value + PER_WATCHER, (alone, one)
    assert many["watched"] - one["watched"] <= watchers * PER_WATCHER, (one, many)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_the_publication_itself_stays_linear_in_its_bytes(
    backend, tmp_path, monkeypatch
):
    """Without watchers a publication thaws a bounded multiple of what it
    writes: the commit's own validation, the backend and one pass per internal
    follower (measured at DE28f: about 15 times for both workloads)."""
    thaws = Thaws(monkeypatch)
    alone = measured(backend, tmp_path, 0, thaws)
    value = value_tokens()
    # The foreign commit writes three values (input, checkpoint, entry), the
    # watched one two (entry, document change).
    assert alone["foreign"] <= 24 * 3 * value, alone
    assert alone["watched"] <= 24 * 2 * value, alone


def test_a_write_head_answers_what_the_filters_asked_of_the_tree():
    """The head is what the publication filters read from the thawed write."""
    from test_session_documents import base, task

    from pipy_harness.native.durable.storage import StorageWrite

    pending = dict(task(21), abortRequested=True)
    cases = [
        ({"type": "conversation", "value": {"id": 7}}, ("conversation", 7, 7)),
        (
            {
                "type": "conversation",
                "value": {"id": 9, "owner": {"conversationId": 7, "taskId": 20}},
            },
            ("conversation", 9, 9),
        ),
        (
            {"type": "entry", "value": {"id": 30, "conversationId": 7, "kind": "n"}},
            ("entry", 30, 7),
        ),
        ({"type": "task", "value": task(20, terminal=True)}, ("task", 20, 7)),
        ({"type": "task", "value": pending}, ("task", 21, 7)),
        (base(40), ("document.create", None, None)),
    ]
    for tree, (kind, record_id, conversation_id) in cases:
        head = StorageWrite(tree).head
        assert (head.type, head.id, head.conversation_id) == (
            kind,
            record_id,
            conversation_id,
        )
    heads = [StorageWrite(tree).head for tree, _ in cases]
    assert [head.owner_task_id for head in heads] == [None, 20, None, None, None, None]
    assert [head.terminal for head in heads] == [
        False,
        False,
        False,
        True,
        False,
        False,
    ]
    # The head is no part of a write's identity.
    assert StorageWrite(cases[0][0]) == StorageWrite(cases[0][0])
