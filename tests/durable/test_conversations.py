"""DE30b: Harness conversation creation and handles (Pi v1.5.0).

Pi: harness.ts (``root``, ``createConversation``, ``#create``, the built-in
``conversationCreated``, ``ConversationImpl``) and agent.ts
(``createAgent``); harness-conversations.test.ts ("creates the root lazily
with its agent change and init in one commit", "keeps root and conversation
identity and state across reopen", "creates independent conversations
atomically with init and rolls back failures", "forks at a concrete entry
with the as-of agent and applies agent and init overrides", "binds commits
and task creation to the conversation", "runs conversationCreated in every
creating commit, after the built-ins and before agent and init", "gives
conversations created through Tx their documents: empty, an owner copy, or
the fork's as-of copy", "reads an absent agent for conversations a plain
Session created without writing", "returns stateless handles and rejects
operations after close"). Memory, SQLite and a reopened SQLite Session;
SQLite SIGKILL cuts of a creating commit in a child process.
"""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from functools import partial
from typing import Any

import pytest

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentSystemMessage, AgentUserMessage
from pipy_harness.native.durable.agent import AGENT_DOC, AgentChange, configure
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.conversations import (
    ROOT_CONVERSATION_ID,
    Conversation,
    Conversations,
)
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.generation import PROVIDER_DOC, USAGE_DOC
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import ConversationId
from pipy_harness.native.durable.session import SessionClosedError
from pipy_harness.native.durable.session_core import (
    CommitCallback,
    ReentrantSessionCall,
    Session,
)
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import StorageWrite
from pipy_harness.native.durable.tasks import define_task
from pipy_harness.native.durable.tx import CreationInterrupted

NOTE = define_doc(
    "test.note",
    1,
    "conversation",
    lambda: {"text": ""},
    "rewindable",
    "asOf",
    checkpoint_when=lambda _value, _ops, _info: False,
)
BUILTINS = (INBOX, USAGE_DOC, PROVIDER_DOC, AGENT_DOC)


@pytest.fixture(name="store", params=["memory", "sqlite", "reopen"])
def store_fixture(tmp_path, request):
    """Yields ``(session, reopen)``; ``reopen()`` returns the Session to read.

    ``reopen`` closes the SQLite Session and opens a fresh one; the new
    Session is a plain one until the caller installs ``Conversations``.
    """

    path = str(tmp_path / "conversations.sqlite")
    opened: list[Session] = []

    def open_session(mode: str) -> Session:
        storage = (
            MemoryStorage()
            if request.param == "memory"
            else open_sqlite_storage(path, mode=mode)
        )
        session = Session(storage)
        opened.append(session)
        return session

    session = open_session("create")

    def reopen() -> Session:
        if request.param != "reopen":
            return opened[-1]
        opened[-1].close(timeout=10)
        return open_session("open")

    yield session, reopen
    for each in opened:
        with closing(each):
            pass


def user(text: str) -> Any:
    return encode_canonical(AgentUserMessage(ProductContent(text)))


def append(conversation: Conversation, text: str) -> Any:
    return conversation.commit(
        lambda tx: tx.append_entry(
            conversation.id, {"kind": "message", "model": [user(text)]}
        )
    )


def text_of(entry: Any) -> str:
    message: Any = decode_canonical(entry.to_tree()["model"][0])
    return str(message.content.value)


def all_entries(conversation: Conversation, order: str | None = None) -> list[str]:
    texts: list[str] = []
    cursor = None
    query = {} if order is None else {"order": order}
    while True:
        page = conversation.entries(query, 2, cursor)
        texts.extend(text_of(entry) for entry in page.items)
        cursor = page.next
        if cursor is None:
            return texts


def stored(session: Session, token: Any, cid: int) -> Any:
    found = session.snapshot(token, conversation_id=cid)
    return None if found is None else found.value.thaw()


def publications(session: Session) -> list[list[tuple[str, Any]]]:
    """Each later commit's changes as ``(type, kind or record)``."""
    seen: list[list[tuple[str, Any]]] = []

    def record(publication: Any) -> None:
        changes: list[tuple[str, Any]] = []
        for change in publication.changes:
            if type(change) is StorageWrite:
                tree = change.to_tree()
                changes.append((str(tree["type"]), tree["value"]))
            else:
                changes.append(("document", change.record.to_tree()["kind"]))
        seen.append(changes)

    session.observe_commits(CommitCallback(record))
    return seen


def owner_task() -> Any:
    async def never(*_: Any) -> None:
        return None

    return define_task(
        "test.owner", 1, lambda _input: {"phase": "never"}, {"never": never}, never
    )


# ─── root and independent conversations ──────────────────────────────────


def test_creates_the_root_lazily_with_its_agent_change_and_init_in_one_commit():
    session = Session(MemoryStorage())
    seen = publications(session)
    harness = Conversations(session)
    assert seen == []
    noted: list[Any] = []

    def init(tx: Any, cid: int) -> None:
        # The agent change applied before init.
        noted.append(tx.doc(AGENT_DOC, conversation_id=cid)["thinkingLevel"])
        tx.doc(NOTE, conversation_id=cid)["text"] = "root note"

    root = harness.root(agent=AgentChange(thinking_level="high"), init=init)
    assert root.id == ROOT_CONVERSATION_ID == 1
    assert noted == ["high"]
    # The conversation, four built-in documents (native has no pi.live) and
    # the init note, in one commit.
    assert seen == [
        [
            ("conversation", {"id": 1}),
            ("document", "pi.inbox"),
            ("document", "pi.usage"),
            ("document", "pi.provider"),
            ("document", "pi.agent"),
            ("document", "test.note"),
        ]
    ]
    assert stored(session, INBOX, 1) == {"items": []}
    assert stored(session, USAGE_DOC, 1) == {
        "models": {},
        "tools": {},
        "settlements": {},
    }
    session_id = stored(session, PROVIDER_DOC, 1)["sessionId"]
    assert type(session_id) is str and len(session_id) == 32
    assert stored(session, AGENT_DOC, 1) == {"thinkingLevel": "high"}
    assert stored(session, NOTE, 1) == {"text": "root note"}

    def unreachable(*_: Any) -> None:
        raise AssertionError("init ran again")

    again = harness.root(agent=AgentChange(thinking_level="low"), init=unreachable)
    assert again.id == root.id and again is not root
    assert len(seen) == 1
    session.close(timeout=10)


def test_keeps_root_and_conversation_identity_and_state_across_reopen(tmp_path):
    path = str(tmp_path / "identity.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    harness = Conversations(session)
    root = harness.root()
    root.configure(AgentChange(cwd="/repo", thinking_level="medium"))
    entry = append(root, "hello")
    child = harness.create_conversation({"kind": "ownerless"})
    fork = root.fork(entry.id, {"kind": "ownerless"})
    ids = [root.id, child.id, fork.id]
    sessions = [stored(session, PROVIDER_DOC, cid)["sessionId"] for cid in ids]
    # A fork never inherits its parent's provider identity (Pi #10424).
    assert len(set(sessions)) == 3
    session.close(timeout=10)
    with pytest.raises(SessionClosedError):
        root.context()

    session = Session(open_sqlite_storage(path, mode="open"))
    harness = Conversations(session)

    def unreachable(*_: Any) -> None:
        raise AssertionError("init ran on an existing root")

    reopened = harness.root(init=unreachable)
    assert reopened.id == ROOT_CONVERSATION_ID
    assert stored(session, AGENT_DOC, root.id) == {
        "cwd": "/repo",
        "thinkingLevel": "medium",
    }
    assert all_entries(reopened) == ["hello"]
    assert harness.conversation(child.id).id == child.id
    assert [stored(session, PROVIDER_DOC, cid)["sessionId"] for cid in ids] == sessions
    reopened_fork = harness.conversation(fork.id)
    assert all_entries(reopened_fork) == ["hello"]
    assert stored(session, AGENT_DOC, fork.id) == stored(session, AGENT_DOC, root.id)
    assert harness.conversation(999) is None
    with pytest.raises(TypeError):
        harness.conversation(0)
    session.close(timeout=10)


def test_creates_independent_conversations_atomically_and_rolls_back_failures(store):
    session, reopen = store
    harness = Conversations(session)
    seen = publications(session)
    created = harness.create_conversation(
        {"kind": "ownerless"},
        init=lambda tx, cid: tx.append_entry(
            cid, {"kind": "message", "model": [user("seed")]}
        ),
    )
    assert len(seen) == 1
    assert all_entries(created) == ["seed"]

    def failing(_tx: Any, _cid: int) -> None:
        raise RuntimeError("init failed")

    with pytest.raises(RuntimeError, match="init failed"):
        harness.create_conversation(
            {"kind": "ownerless"},
            agent=AgentChange(thinking_level="high"),
            init=failing,
        )
    assert len(seen) == 1
    # Refused options raise before the line.
    with pytest.raises(TypeError):
        harness.create_conversation({"kind": "ownerless"}, agent={"cwd": "/x"})  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        harness.create_conversation({"kind": "ownerless"}, init="no")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        harness.create_conversation({"kind": "conversation"})
    assert len(seen) == 1
    reader = reopen()
    rows = reader.read_on_line(lambda: reader._owner.storage.conversation(created.id))
    assert rows is not None
    for token in BUILTINS:
        assert stored(reader, token, created.id) is not None
    missing = reader.read_on_line(
        lambda: reader._owner.storage.conversation(created.id + 1)
    )
    assert missing is None


def test_forks_at_an_entry_with_the_as_of_agent_and_agent_and_init_overrides(store):
    session, reopen = store
    harness = Conversations(session)
    root = harness.root()
    root.configure(AgentChange(thinking_level="low"))
    at = append(root, "one")
    root.configure(AgentChange(thinking_level="high", tools=["read"]))
    append(root, "two")

    child = root.fork(at.id, {"kind": "ownerless"})
    assert stored(session, AGENT_DOC, child.id) == {"thinkingLevel": "low"}
    assert all_entries(child) == ["one"]

    noted: list[str] = []
    overridden = root.fork(
        at.id,
        {"kind": "ownerless"},
        agent=AgentChange(thinking_level="minimal", tools=["legacy"]),
        init=lambda tx, cid: noted.append(
            tx.doc(AGENT_DOC, conversation_id=cid)["thinkingLevel"]
        ),
    )
    assert noted == ["minimal"]
    unrelated = harness.create_conversation({"kind": "ownerless"})
    with pytest.raises(Exception, match="not visible"):
        unrelated.fork(at.id, {"kind": "ownerless"})
    reader = reopen()
    assert stored(reader, AGENT_DOC, overridden.id) == {
        "thinkingLevel": "minimal",
        "tools": ["legacy"],
    }
    assert stored(reader, AGENT_DOC, root.id) == {
        "thinkingLevel": "high",
        "tools": ["read"],
    }
    for token in (INBOX, USAGE_DOC, PROVIDER_DOC):
        assert stored(reader, token, child.id) is not None


def test_pages_fork_aware_history_through_the_handle():
    session = Session(MemoryStorage())
    harness = Conversations(session)
    root = harness.root()
    append(root, "r1")

    def two(tx: Any) -> Any:
        first = tx.append_entry(root.id, {"kind": "message", "model": [user("r2")]})
        tx.append_entry(root.id, {"kind": "message", "model": [user("r3")]})
        return first

    r2 = root.commit(two)
    child = root.fork(r2.id, {"kind": "ownerless"})
    c1 = append(child, "c1")
    append(child, "c2")
    grandchild = child.fork(c1.id, {"kind": "ownerless"})
    append(grandchild, "g1")

    assert all_entries(root) == ["r3", "r2", "r1"]
    assert all_entries(child) == ["c2", "c1", "r2", "r1"]
    assert all_entries(grandchild) == ["g1", "c1", "r2", "r1"]
    assert all_entries(grandchild, "ascending") == ["r1", "r2", "c1", "g1"]
    # The handle's conversation wins over a query's own conversationId.
    bounded = grandchild.entries(
        {"minEntryId": r2.id, "maxEntryId": c1.id, "conversationId": root.id}, 10
    )
    assert [entry.id for entry in bounded.items] == [c1.id, r2.id]
    with pytest.raises(TypeError):
        grandchild.entries(["order"], 10)  # type: ignore[arg-type]
    session.close(timeout=10)


def test_binds_commits_and_task_creation_to_the_conversation():
    session = Session(MemoryStorage())
    harness = Conversations(session)
    conversation = harness.create_conversation({"kind": "ownerless"})
    work = owner_task()
    task_id = conversation.commit(
        lambda tx: tx.create_task(work, {}, ownership={"kind": "conversation"})
    )
    record = session.commit(lambda tx: tx.task(task_id))
    assert record.to_tree()["conversationId"] == conversation.id
    with pytest.raises(TypeError, match="requires conversation_id"):
        session.commit(
            lambda tx: tx.create_task(work, {}, ownership={"kind": "conversation"})
        )
    session.close(timeout=10)


# ─── the creation hook ───────────────────────────────────────────────────


def test_runs_conversation_created_in_every_creating_commit_before_agent_and_init(
    store,
):
    session, reopen = store
    seen: list[str] = []

    def created(tx: Any, record: Any) -> None:
        agent = tx.doc(AGENT_DOC, conversation_id=record.id)
        kind = "new" if "parent" not in record.to_tree() else "fork"
        seen.append(f"{record.id}:{kind}:{agent.get('cwd')}")
        note = tx.doc(NOTE, conversation_id=record.id)
        note["text"] = note["text"] or "created"
        if agent.get("cwd") == "/fail":
            raise RuntimeError("no")

    harness = Conversations(session, conversation_created=created)
    root = harness.root(
        agent=AgentChange(cwd="/root"),
        init=lambda tx, cid: seen.append(
            "init:" + tx.doc(NOTE, conversation_id=cid)["text"]
        ),
    )
    # A raw creation in a commit, as in a tool, and a fork, which already
    # has its asOf copies.
    raw = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}).id)
    entry = append(root, "hello")
    fork = root.fork(entry.id, {"kind": "ownerless"})
    assert seen == [
        f"{root.id}:new:None",
        "init:created",
        f"{raw}:new:None",
        f"{fork.id}:fork:/root",
    ]
    # A raise fails the creating commit.
    root.configure(AgentChange(cwd="/fail"))
    assert root.fork(entry.id, {"kind": "ownerless"}).id > fork.id
    failing = append(root, "after")
    before = session.read_on_line(lambda: session._owner.storage.mint_id())
    with pytest.raises(RuntimeError, match="no"):
        root.fork(failing.id, {"kind": "ownerless"})
    reader = reopen()
    assert stored(reader, NOTE, raw) == {"text": "created"}
    for token in BUILTINS:
        assert stored(reader, token, raw) is not None
    assert (
        reader.read_on_line(lambda: reader._owner.storage.conversation(before + 1))
        is None
    )


def test_a_sync_creation_hook_must_not_return_an_awaitable():
    session = Session(MemoryStorage())

    async def created(_tx: Any, _record: Any) -> None:
        return None

    harness = Conversations(session, conversation_created=created)
    with pytest.raises(TypeError, match="awaitable"):
        harness.create_conversation({"kind": "ownerless"})
    with pytest.raises(RuntimeError, match="already"):
        Conversations(session)
    session.close(timeout=10)


def test_a_caught_creation_hook_failure_still_refuses_the_commit(store):
    session, reopen = store
    hook_ran: list[asyncio.Event] = []

    def created(_tx: Any, record: Any) -> None:
        if record.id > ROOT_CONVERSATION_ID:
            for event in hook_ran:
                event.set()
            raise RuntimeError("hook failed")

    harness = Conversations(session, conversation_created=created)
    harness.root()
    seen = publications(session)

    def caught(tx: Any) -> None:
        with pytest.raises(RuntimeError, match="hook failed"):
            tx.create_conversation({"kind": "ownerless"})

    with pytest.raises(CreationInterrupted) as refused:
        session.commit(caught)
    assert type(refused.value.__cause__) is RuntimeError

    async def unawaited() -> None:
        ran = asyncio.Event()
        hook_ran.append(ran)

        async def change(tx: Any) -> None:
            op = tx.create_conversation({"kind": "ownerless"})
            # Let it settle without awaiting it. The hook wakes the callback in
            # the step that fails the operation, so the callback returns before
            # the operation's done callbacks run: a done operation is not
            # pending (a 10 ms poll hit that gap only on a loaded machine).
            await ran.wait()
            assert op.done()

        await session.acommit(change)

    with pytest.raises(CreationInterrupted):
        asyncio.run(asyncio.wait_for(unawaited(), 30))
    assert seen == []
    reader = reopen()
    storage = reader._owner.storage
    found = [
        cid
        for cid in range(1, 20)
        if reader.read_on_line(partial(storage.conversation, ConversationId(cid)))
    ]
    assert found == [ROOT_CONVERSATION_ID]


@pytest.mark.parametrize("call", ["acommit", "areset", "aread_on_line"])
def test_an_async_creation_hook_calling_the_session_is_refused(call):
    session = Session(MemoryStorage())
    calls = {
        "acommit": lambda: session.acommit(lambda _tx: None),
        "areset": lambda: Conversation(harness, ROOT_CONVERSATION_ID).areset(),
        "aread_on_line": lambda: session.aread_on_line(lambda: None),
    }
    refusals: list[str] = []

    async def created(_tx: Any, record: Any) -> None:
        if record.id == ROOT_CONVERSATION_ID:
            return
        with pytest.raises(ReentrantSessionCall):
            await calls[call]()
        refusals.append(call)

    harness = Conversations(session, conversation_created=created)

    async def exercise() -> None:
        await harness.aroot()
        await harness.acreate_conversation({"kind": "ownerless"})

    asyncio.run(asyncio.wait_for(exercise(), 30))
    assert refusals == [call]
    session.close(timeout=10)


def test_gives_conversations_created_through_tx_their_documents(store):
    session, reopen = store
    harness = Conversations(session)
    root = harness.root(
        agent=AgentChange(instructions="Main role.", cwd="/repo", thinking_level="low")
    )
    work = owner_task()

    def create(tx: Any) -> dict[str, int]:
        task_id = tx.create_task(work, {}, ownership={"kind": "conversation"})
        plain = tx.create_conversation({"kind": "ownerless"})
        owned = tx.create_conversation({"kind": "task", "taskId": task_id})
        # The copy exists when create_conversation() returns, so a configure()
        # in the same callback overrides it.
        assert tx.doc(AGENT_DOC, conversation_id=owned.id)["cwd"] == "/repo"
        configure(tx, owned.id, AgentChange(cwd="/worktree"))
        return {"task": task_id, "plain": plain.id, "owned": owned.id}

    ids = root.commit(create)
    # A later owner change does not reach the child.
    root.configure(AgentChange(thinking_level="high"))
    at = root.commit(lambda tx: tx.append_entry(ids["plain"], {"kind": "note"}).id)
    fork = root.commit(
        lambda tx: (
            tx.fork_conversation(
                ids["plain"], at, {"kind": "task", "taskId": ids["task"]}
            ).id
        )
    )
    reader = reopen()
    assert stored(reader, AGENT_DOC, ids["plain"]) == {}
    assert stored(reader, AGENT_DOC, ids["owned"]) == {
        "instructions": "Main role.",
        "cwd": "/worktree",
        "thinkingLevel": "low",
    }
    # A task-owned fork keeps its as-of copy of its fork parent, not its
    # owner's agent.
    assert stored(reader, AGENT_DOC, fork) == {}
    provider = [
        stored(reader, PROVIDER_DOC, cid)["sessionId"]
        for cid in (root.id, ids["plain"], ids["owned"], fork)
    ]
    assert len(set(provider)) == 4 and None not in provider


def test_a_plain_session_creates_bare_conversations_and_a_handle_reads_them(store):
    session, reopen = store
    seen = publications(session)
    cid = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}).id)
    # Defaults unchanged: no built-in documents without Conversations.
    assert seen == [[("conversation", {"id": cid})]]
    reader = reopen()
    for token in BUILTINS:
        assert stored(reader, token, cid) is None
    harness = Conversations(reader)
    raw = harness.conversation(cid)
    assert raw is not None and raw.id == cid
    raw.configure(AgentChange(thinking_level="low"))
    assert stored(reader, AGENT_DOC, cid) == {"thinkingLevel": "low"}
    assert stored(reader, INBOX, cid) is None


def test_returns_stateless_handles_and_refuses_after_close():
    session = Session(MemoryStorage())
    harness = Conversations(session)
    root = harness.root()
    again = harness.root()
    assert again is not root and again.id == root.id
    session.close(timeout=10)
    with pytest.raises(SessionClosedError):
        harness.root()
    with pytest.raises(SessionClosedError):
        harness.create_conversation({"kind": "ownerless"})
    with pytest.raises(SessionClosedError):
        harness.conversation(root.id)


# ─── the handle's reset and context ──────────────────────────────────────


def texts(view: Any) -> list[str]:
    return [m.content.value for m in view.messages if type(m) is not AgentSystemMessage]


def test_the_handle_resets_an_idle_conversation(store):
    session, reopen = store
    harness = Conversations(session)
    root = harness.root()
    first = append(root, "first")
    plain = root.reset(request_id="r").to_tree()
    assert plain["status"] == "done"
    assert root.reset(request_id="r").to_tree() == plain
    assert texts(root.context()) == []
    handed = root.reset("carry on").to_tree()
    view = root.context()
    assert view.head is not None and view.head.id == handed["entry"]
    assert texts(view) == ["carry on"]
    assert texts(root.context(at=first.id)) == ["first"]
    with pytest.raises(TypeError):
        root.reset(7)  # type: ignore[arg-type]
    reader = reopen()
    again = (harness if reader is session else Conversations(reader)).conversation(
        root.id
    )
    assert again is not None
    assert texts(again.context()) == ["carry on"]
    assert texts(again.context(at=first.id)) == ["first"]


# ─── async spellings ─────────────────────────────────────────────────────


def test_async_creation_fork_commit_reads_and_reset(store):
    session, reopen = store
    seen: list[str] = []

    async def created(tx: Any, record: Any) -> None:
        note = await tx.doc(NOTE, conversation_id=record.id)
        note["text"] = note["text"] or f"async {record.id}"
        seen.append(f"{record.id}:{note['text']}")

    async def exercise() -> dict[str, Any]:
        harness = Conversations(session, conversation_created=created)

        async def init(tx: Any, cid: int) -> None:
            agent = await tx.doc(AGENT_DOC, conversation_id=cid)
            seen.append(f"init:{agent['thinkingLevel']}")

        root = await harness.aroot(agent=AgentChange(thinking_level="high"), init=init)
        assert (await harness.aroot()).id == root.id == ROOT_CONVERSATION_ID

        async def add(tx: Any) -> Any:
            return await tx.append_entry(
                root.id, {"kind": "message", "model": [user("hello")]}
            )

        entry: Any = await root.acommit(add)
        child = await harness.acreate_conversation({"kind": "ownerless"})

        async def raw(tx: Any) -> int:
            return (await tx.create_conversation({"kind": "ownerless"})).id

        raw_id = await session.acommit(raw)
        fork = await root.afork(entry.id, {"kind": "ownerless"})
        page = await fork.aentries({}, 10)
        assert [text_of(each) for each in page.items] == ["hello"]
        found = await harness.aconversation(fork.id)
        assert found is not None and found.id == fork.id
        assert await harness.aconversation(999) is None
        await fork.aconfigure(AgentChange(cwd="/fork"))
        done = (await fork.areset("again", request_id="k")).to_tree()
        assert (await fork.areset("again", request_id="k")).to_tree() == done
        assert texts(await fork.acontext()) == ["again"]
        assert texts(await fork.acontext(at=entry.id)) == ["hello"]
        with pytest.raises(TypeError):
            await fork.areset(3)  # type: ignore[arg-type]
        return {"root": root.id, "child": child.id, "raw": raw_id, "fork": fork.id}

    ids = asyncio.run(asyncio.wait_for(exercise(), 30))
    assert seen == [
        f"{ids['root']}:async {ids['root']}",
        "init:high",
        f"{ids['child']}:async {ids['child']}",
        f"{ids['raw']}:async {ids['raw']}",
        f"{ids['fork']}:async {ids['root']}",
    ]
    reader = reopen()
    for cid in ids.values():
        for token in (INBOX, USAGE_DOC, PROVIDER_DOC):
            assert stored(reader, token, cid) is not None
    assert stored(reader, AGENT_DOC, ids["fork"]) == {
        "thinkingLevel": "high",
        "cwd": "/fork",
    }


def test_an_async_reset_from_the_line_holder_is_refused():
    session = Session(MemoryStorage())
    harness = Conversations(session)
    root = harness.root()

    async def exercise() -> None:
        async def inside(_tx: Any) -> None:
            with pytest.raises(RuntimeError, match="line"):
                await root.areset()

        await session.acommit(inside)

    asyncio.run(asyncio.wait_for(exercise(), 30))
    session.close(timeout=10)


# ─── SIGKILL cuts (SQLite, child process) ─────────────────────────────────

_FORK_CHILD = """
import os, signal, sys, threading
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.sqlite_schema import TABLES
from pipy_harness.native.durable.agent import AgentChange
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
session = Session(open_sqlite_storage(sys.argv[1], mode="create"))
harness = Conversations(session)
root = harness.root(agent=AgentChange(cwd="/root"))
message = encode_canonical(AgentUserMessage(ProductContent("hello")))
entry = root.commit(lambda tx: tx.append_entry(1, {"kind": "m", "model": [message]}))
def stop(db):
    count = db.execute(f"SELECT COUNT(*) FROM {TABLES['conversations']}").fetchone()
    if count[0] < 2:
        return
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")
setattr(sqlite, "_" + sys.argv[2] + "_commit", stop)
root.fork(entry.id, {"kind": "ownerless"}, agent=AgentChange(thinking_level="high"))
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_a_fork_creation(tmp_path, cut):
    path = tmp_path / "fork.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", _FORK_CHILD, str(path), cut],
        check=False,
        timeout=60,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    def read() -> tuple[list[Any], dict[int, list[Any]]]:
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            storage = session._owner.storage
            ids = [
                c
                for c in range(1, 40)
                if session.read_on_line(
                    partial(storage.conversation, ConversationId(c))
                )
                is not None
            ]
            docs = {
                cid: [stored(session, token, cid) for token in BUILTINS] for cid in ids
            }
            return ids, docs
        finally:
            session.close(timeout=10)

    first, second = read(), read()
    assert first == second
    ids, docs = first
    if cut == "before":
        assert ids == [ROOT_CONVERSATION_ID]
    else:
        assert len(ids) == 2
        child = ids[1]
        inbox, usage, provider, agent = docs[child]
        # The whole creating commit: built-ins, the asOf agent copy and the
        # agent change.
        assert inbox == {"items": []} and usage is not None
        assert provider["sessionId"] != docs[1][2]["sessionId"]
        assert agent == {"cwd": "/root", "thinkingLevel": "high"}
    # A retry creates the fork once more, whole.
    session = Session(open_sqlite_storage(str(path), mode="open"))
    harness = Conversations(session)
    root = harness.root()
    entry = root.entries({}, 1).items[0]
    fork = root.fork(entry.id, {"kind": "ownerless"})
    assert [stored(session, token, fork.id) is not None for token in BUILTINS] == [
        True
    ] * 4
    assert stored(session, AGENT_DOC, fork.id) == {"cwd": "/root"}
    session.close(timeout=10)
