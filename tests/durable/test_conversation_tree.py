"""DE30e: the conversation tree (native; Pi 1.5 has no tree read).

Pi v1.5.0 records a fork's ``parent`` (``{conversationId, at}``) and its
``owner`` on the conversation record (types.ts ``ConversationRecord``) and
reads visibility through that ancestry (``latestHeadMarker``,
``latestEntryId``, ``scanEntries``), but its ``ConversationQuery`` filters
only by owner, so it has no children read. ``conversation_tree`` derives the
tree from the records: a conversation's path to the root, a page of its
fork children with their fork entries and ownership, and each branch's
active range (where its newest visible head marker cuts). Memory, SQLite
and a reopened SQLite Session; a SQLite SIGKILL cut of a fork commit read
through the tree.
"""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from typing import Any

import pytest

from pipy_harness.native.durable.conversation_tree import (
    ActiveRange,
    Branch,
    ChildCursor,
    ForkPoint,
    Owner,
    achildren,
    atree,
    children,
    tree,
)
from pipy_harness.native.durable.conversations import (
    ROOT_CONVERSATION_ID,
    Conversations,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session import SessionClosedError
from pipy_harness.native.durable.session_core import ReentrantSessionCall, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tasks import define_task

OWNERLESS = {"kind": "ownerless"}


@pytest.fixture(name="store", params=["memory", "sqlite", "reopen"])
def store_fixture(tmp_path, request):
    """Yields ``(session, reopen)``; ``reopen()`` returns the Session to read
    (a fresh plain Session over the same file for ``reopen``)."""

    path = str(tmp_path / "tree.sqlite")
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


def note(session: Session, cid: int, kind: str = "note", **extra: Any) -> int:
    return session.commit(lambda tx: tx.append_entry(cid, {"kind": kind, **extra}).id)


def fork(session: Session, parent: int, at: int, ownership: Any = None) -> int:
    owned = OWNERLESS if ownership is None else ownership
    return session.commit(lambda tx: tx.fork_conversation(parent, at, owned).id)


def owner_task() -> Any:
    async def never(*_: Any) -> None:
        return None

    return define_task(
        "test.tree-owner", 1, lambda _input: {"phase": "never"}, {"never": never}, never
    )


def all_children(session: Session, cid: int, limit: int, order: Any) -> list[int]:
    ids: list[int] = []
    page = children(session, cid, limit, order=order)
    assert page is not None
    while True:
        assert len(page.items) <= limit
        ids.extend(branch.id for branch in page.items)
        if page.next is None:
            return ids
        page = children(session, cid, limit, page.next)
        assert page is not None


# ─── shape: path, children, ownership ────────────────────────────────────


def test_reads_the_path_to_the_root_and_the_fork_children(store):
    session, reopen = store
    harness = Conversations(session)
    root = harness.root()
    first = note(session, root.id)
    second = note(session, root.id)
    work = owner_task()
    task = root.commit(
        lambda tx: tx.create_task(work, {}, ownership={"kind": "conversation"})
    )
    a = fork(session, root.id, first)
    # An independent conversation (task-owned, no parent) is nobody's child.
    loose = session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": task}).id
    )
    b = fork(session, root.id, second, {"kind": "task", "taskId": task})
    in_a = note(session, a)
    grandchild = fork(session, a, in_a)
    reader = reopen()

    found = tree(reader, grandchild, 10)
    assert found is not None
    assert [branch.id for branch in found.path] == [root.id, a, grandchild]
    assert found.root == found.path[0] and found.branch == found.path[-1]
    assert found.path[0].parent is None and found.path[0].owner is None
    assert found.path[1].parent == ForkPoint(root.id, first)
    assert found.path[2].parent == ForkPoint(a, in_a)
    assert found.children.items == () and found.children.next is None

    top = tree(reader, root.id, 10)
    assert top is not None and top.path == (top.branch,)
    assert [branch.id for branch in top.children.items] == [a, b]
    by_id = {branch.id: branch for branch in top.children.items}
    assert by_id[a].parent == ForkPoint(root.id, first) and by_id[a].owner is None
    assert by_id[b].parent == ForkPoint(root.id, second)
    assert by_id[b].owner == Owner(root.id, task)
    middle = tree(reader, a, 10)
    assert middle is not None
    assert [branch.id for branch in middle.children.items] == [grandchild]
    # The independent conversation is a root of its own tree.
    alone = tree(reader, loose, 10)
    assert alone is not None
    assert [branch.id for branch in alone.path] == [loose]
    assert alone.branch.owner == Owner(root.id, task)
    assert alone.branch.parent is None
    assert alone.children.items == ()
    # An unknown conversation reads nothing.
    assert tree(reader, 999, 10) is None
    assert children(reader, 999, 10) is None


def test_a_plain_session_reads_the_tree_of_bare_conversations(store):
    session, reopen = store
    parent = session.commit(lambda tx: tx.create_conversation(OWNERLESS).id)
    empty = tree(session, parent, 5)
    assert empty is not None
    # No entries: no active range at all.
    assert empty.branch.active == ActiveRange(start=None, marker=None, latest=None)
    at = note(session, parent)
    child = fork(session, parent, at)
    found = tree(reopen(), child, 5)
    assert found is not None
    assert [branch.id for branch in found.path] == [parent, child]
    # The fork inherits the entry it was made at.
    assert found.branch.active == ActiveRange(start=None, marker=None, latest=at)


# ─── active ranges ───────────────────────────────────────────────────────


def test_the_active_range_is_where_the_newest_visible_head_marker_cuts(store):
    session, reopen = store
    harness = Conversations(session)
    root = harness.root()
    one = note(session, root.id)
    two = note(session, root.id)
    before = fork(session, root.id, two)
    reset = root.reset("carry on").to_tree()["entry"]
    after_reset = note(session, root.id)
    after = fork(session, root.id, after_reset)
    in_after = note(session, after)
    # A numeric head marker in the root cuts at an earlier entry.
    child_reset = harness.conversation(before)
    assert child_reset is not None
    own = child_reset.reset().to_tree()["entry"]
    numeric = fork(session, root.id, one)
    marker = note(session, numeric, "test.head", head=one)
    reader = reopen()

    found = tree(reader, root.id, 10)
    assert found is not None
    assert found.branch.active == ActiveRange(
        start=reset, marker=reset, latest=after_reset
    )
    ranges = {branch.id: branch.active for branch in found.children.items}
    assert list(ranges) == [before, after, numeric]
    # A child reset cuts the inherited entries for the child only.
    assert ranges[before] == ActiveRange(start=own, marker=own, latest=own)
    # A parent reset before the fork point is inherited.
    assert ranges[after] == ActiveRange(start=reset, marker=reset, latest=in_after)
    # A numeric head starts the range at its target.
    assert ranges[numeric] == ActiveRange(start=one, marker=marker, latest=marker)
    # A fork made before the parent reset never sees it.
    unreset = fork(reader, root.id, two)
    page = children(reopen(), root.id, 10)
    assert page is not None
    assert page.items[-1] == Branch(
        id=unreset,
        parent=ForkPoint(root.id, two),
        owner=None,
        active=ActiveRange(start=None, marker=None, latest=two),
    )


# ─── pages ───────────────────────────────────────────────────────────────


def test_children_pages_are_bounded_in_both_orders(store):
    session, reopen = store
    parent = session.commit(lambda tx: tx.create_conversation(OWNERLESS).id)
    at = note(session, parent)
    other = session.commit(lambda tx: tx.create_conversation(OWNERLESS).id)
    other_at = note(session, other)
    forks: list[int] = []
    for index in range(5):
        forks.append(fork(session, parent, at))
        # Unrelated conversations between the children are skipped.
        fork(session, other, other_at)
        if index == 2:
            fork(session, forks[0], at)
    reader = reopen()
    for limit in (1, 2, 5, 7):
        assert all_children(reader, parent, limit, "ascending") == forks
        assert all_children(reader, parent, limit, "descending") == forks[::-1]
    full = children(reader, parent, 5)
    assert full is not None and full.next is None
    first = tree(reader, parent, 2, order="descending")
    assert first is not None
    assert [branch.id for branch in first.children.items] == forks[:2:-1][:2]
    assert first.children.next is not None
    rest = children(reader, parent, 3, first.children.next)
    assert rest is not None
    assert [branch.id for branch in rest.items] == forks[2::-1]
    assert rest.next is None


def test_refuses_bad_page_requests(store):
    session, _reopen = store
    parent = session.commit(lambda tx: tx.create_conversation(OWNERLESS).id)
    at = note(session, parent)
    for _ in range(3):
        fork(session, parent, at)
    page = children(session, parent, 1)
    assert page is not None and page.next is not None
    other = session.commit(lambda tx: tx.create_conversation(OWNERLESS).id)
    with pytest.raises(ValueError, match="another conversation"):
        children(session, other, 1, page.next)
    with pytest.raises(ValueError, match="ascending"):
        children(session, parent, 1, page.next, order="descending")
    for limit in (0, 257, -1):
        with pytest.raises(ValueError, match="limit"):
            children(session, parent, limit)
        with pytest.raises(ValueError, match="limit"):
            tree(session, parent, limit)
    for bad in (True, 1.0, "2"):
        with pytest.raises(TypeError):
            children(session, parent, bad)  # type: ignore[arg-type]
    for cid in (0, True, "1"):
        with pytest.raises(TypeError):
            tree(session, cid, 2)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        children(session, parent, 1, object())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="order"):
        tree(session, parent, 1, order="sideways")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ChildCursor(parent, "x", "ascending")  # type: ignore[arg-type]


# ─── async, closed, reentrancy ───────────────────────────────────────────


def test_async_reads_and_the_line_holder_is_refused():
    session = Session(MemoryStorage())
    parent = session.commit(lambda tx: tx.create_conversation(OWNERLESS).id)
    at = note(session, parent)
    kids = [fork(session, parent, at) for _ in range(3)]

    async def exercise() -> None:
        found = await atree(session, kids[1], 2)
        assert found is not None
        assert [branch.id for branch in found.path] == [parent, kids[1]]
        page = await achildren(session, parent, 2)
        assert page is not None and page.next is not None
        rest = await achildren(session, parent, 2, page.next)
        assert rest is not None
        assert [b.id for b in page.items + rest.items] == kids
        assert await atree(session, 999, 2) is None

        async def inside(_tx: Any) -> None:
            with pytest.raises(ReentrantSessionCall):
                await atree(session, parent, 2)
            with pytest.raises(ReentrantSessionCall):
                await achildren(session, parent, 2)

        await session.acommit(inside)

    asyncio.run(asyncio.wait_for(exercise(), 30))

    def inside_sync(_tx: Any) -> None:
        with pytest.raises(ReentrantSessionCall):
            tree(session, parent, 2)

    session.commit(inside_sync)
    session.close(timeout=10)
    with pytest.raises(SessionClosedError):
        tree(session, parent, 2)
    with pytest.raises(SessionClosedError):
        children(session, parent, 2)


# ─── SIGKILL cut of a fork commit (SQLite, child process) ────────────────

_FORK_CHILD = """
import os, signal, sys, threading
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.sqlite_schema import TABLES
session = Session(open_sqlite_storage(sys.argv[1], mode="create"))
root = Conversations(session).root()
entry = root.commit(lambda tx: tx.append_entry(1, {"kind": "note"}))
first = root.fork(entry.id, {"kind": "ownerless"})
def stop(db):
    count = db.execute(f"SELECT COUNT(*) FROM {TABLES['conversations']}").fetchone()
    if count[0] < 3:
        return
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")
setattr(sqlite, "_" + sys.argv[2] + "_commit", stop)
root.fork(entry.id, {"kind": "ownerless"})
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_a_fork_reads_a_whole_tree(tmp_path, cut):
    path = tmp_path / "tree.sqlite"
    result = subprocess.run(
        [sys.executable, "-c", _FORK_CHILD, str(path), cut],
        check=False,
        timeout=60,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    def read() -> Any:
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            return tree(session, ROOT_CONVERSATION_ID, 10)
        finally:
            session.close(timeout=10)

    first, second = read(), read()
    assert first == second and first is not None
    kids = first.children.items
    assert len(kids) == (1 if cut == "before" else 2)
    entry = first.branch.active.latest
    assert all(kid.parent == ForkPoint(ROOT_CONVERSATION_ID, entry) for kid in kids)
    # A retry forks once more; the tree lists it after the survivors.
    session = Session(open_sqlite_storage(str(path), mode="open"))
    root = Conversations(session).root()
    added = root.fork(entry, {"kind": "ownerless"})
    after = tree(session, ROOT_CONVERSATION_ID, 10)
    assert after is not None
    assert [kid.id for kid in after.children.items] == [k.id for k in kids] + [added.id]
    session.close(timeout=10)


# ─── The conversation handle (DE30f) ──────────────────────────────────────


def test_the_conversation_handle_reads_its_tree(store):
    """``Conversation.tree``/``children`` read the module functions' tree
    of the handle's conversation, sync and async."""
    session, reopen = store
    harness = Conversations(session)
    root = harness.root()
    at = root.commit(lambda tx: tx.append_entry(root.id, {"kind": "note"}).id)
    first = root.fork(at, OWNERLESS)
    second = root.fork(at, OWNERLESS)
    grandchild = first.fork(at, OWNERLESS)
    reopened = reopen()
    if reopened is not session:
        session, harness = reopened, Conversations(reopened)
    root = harness.conversation(ROOT_CONVERSATION_ID)
    leaf = harness.conversation(grandchild.id)
    assert leaf.tree(8) == tree(session, grandchild.id, 8)
    assert [b.id for b in leaf.tree(8).path] == [root.id, first.id, grandchild.id]
    page = root.tree(1, order="descending")
    assert [b.id for b in page.children.items] == [second.id]
    rest = root.children(8, page.children.next)
    assert [b.id for b in rest.items] == [first.id]
    assert rest == children(session, root.id, 8, page.children.next)
    with pytest.raises(ValueError):
        root.tree(0)

    async def read():
        found = await root.atree(8)
        assert found == await atree(session, root.id, 8)
        more = await root.achildren(1, found.children.next)
        assert more == await achildren(session, root.id, 1, found.children.next)

    asyncio.run(read())
