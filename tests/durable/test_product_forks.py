"""DE30f: fork, clone, reset, handoff and tree on the durable product session.

Pi v1.5.0: harness.ts ``ConversationImpl.reset`` (a ``pi.reset`` write) and
``ConversationImpl.fork`` (a child at a visible entry); the product binds one
conversation, so a fork rebinds it in the creating commit. The tree is the
native DE30e read. Memory and SQLite through the ``stores`` fixture (every
reopen a fresh Session and owner); the sync SDK over SQLite; SQLite SIGKILL
cuts of the fork commit in a child process.
"""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from generation_support import Wire
from test_conversation_reset import texts, view
from test_inbox_boundaries import Script, run_held, state
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile
from test_reset_races import kept_follow_up
from test_submission_settlement import Failing

from pipy_harness import durable_product_api as api
from pipy_harness.durable_sync_api import (
    create_durable_sync_session,
    open_durable_sync_session,
)
from pipy_harness.native.durable.conversation_tree import ChildCursor, ConversationTree
from pipy_harness.native.durable.product_values import (
    DurableAdmission,
    DurableProductError,
    UnsupportedDurableCapability,
)


def snapshot_texts(snapshot: Any) -> list[str]:
    return [m.decode().content.value for m in snapshot.messages]


async def _ignore(_snapshot: object) -> None:
    return None


async def snapshot(p: Any) -> Any:
    watch = await p.observe_completed()
    try:
        watch.start(_ignore)
        return await watch.drain()
    finally:
        watch.stop()


async def completed(p: Any) -> list[str]:
    return snapshot_texts(await snapshot(p))


async def answered(p: Any, text: str) -> Any:
    admission = await p.submit(text)
    result = await p.resume()
    assert result.inspection.outcome == "completed"
    return admission


def answer_of(seen: dict[str, Any], admission: DurableAdmission) -> int:
    """The entry of the answer that follows ``admission``'s input."""
    ids = [e for e, kind, _ in seen["trace"] if kind == "pi.assistant"]
    return min(e for e in ids if e > admission.entry_id)


async def refused(code: str, call: Any) -> None:
    with pytest.raises(DurableProductError) as error:
        await call
    assert error.value.code == code


# ─── Reset and handoff ────────────────────────────────────────────────────


@pytest.mark.usefixtures("stores")
def test_product_reset_and_handoff_start_new_contexts(tmp_path: Path) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Script()
        async with await create(path, wire) as p:
            await answered(p, "first")
            plain: Any = await p.reset(request_id="r")
            assert type(plain) is DurableAdmission
            assert plain.conversation_id == p._conversation_id
            assert plain.generation_task_id is None
            assert texts(await view(p)) == []
            # A known request ID returns the stored reset.
            assert await p.reset(request_id="r") == plain
            handed: Any = await p.handoff("carry on")
            assert handed.entry_id > plain.entry_id
            assert texts(await view(p)) == [("user", "carry on")]
            await answered(p, "next")
            assert wire.texts(1) == [("user", "carry on"), ("user", "next")]
            # The completed view keeps the history; a plain reset shows nothing.
            assert await completed(p) == [
                "first",
                "done",
                "carry on",
                "next",
                "done",
            ]
            seen = await state(p)
        assert [k for _, k, _ in seen["trace"]].count("pi.reset") == 2
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            assert await state(p) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_product_reset_refusals_store_nothing(tmp_path: Path) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Script()
        async with await create(path, wire) as p:
            await answered(p, "first")
            seen = await state(p)
            await refused("invalid_request", p.reset(7))
            await refused("invalid_request", p.reset(request_id=3))
            await refused("invalid_request", p.handoff(None))
            await refused("invalid_request", p.handoff(b"x"))
            with pytest.raises(UnsupportedDurableCapability):
                await p.reset(mode="x")
            assert await state(p) == seen

            # While a resume runs, reset and handoff are busy as submit is.
            async def during() -> None:
                await refused("busy", p.reset())
                await refused("busy", p.handoff("h"))

            await p.submit("second")
            await run_held(p, wire, during)
            assert await state(p) != seen
            seen = await state(p)
            assert [k for _, k, _ in seen["trace"]].count("pi.reset") == 0
        await refused("closed", p.reset())

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_product_reset_places_items_a_failed_run_kept(tmp_path: Path) -> None:
    """DE30d through the product: the reset queues behind the kept follow-up,
    a final boundary places both and starts the follow-up's run."""
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Failing()
        async with await create(path, wire) as p:
            _, follow = await kept_follow_up(p, wire)
            placed: Any = await p.handoff("h")
            seen = await state(p)
            assert seen["submissions"][follow]["status"] == "placed"
            assert seen["submissions"][placed.submission_id]["status"] == "done"
            # A fork is busy while the boundary's run is open.
            await refused("busy", p.fork(placed.entry_id))
            result = await p.resume()
            assert result.inspection.outcome == "completed"
            assert wire.texts(1) == [("user", "h"), ("user", "f1")]

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_a_reset_may_precede_the_first_input_also_in_a_fresh_fork(
    tmp_path: Path,
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Script()
        async with await create(path, wire) as p:
            await p.handoff("brief")
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            first = await answered(p, "first")
            assert wire.texts(0) == [("user", "brief"), ("user", "first")]
            await p.fork(first.entry_id)
            await p.reset()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            await answered(p, "fresh")
            assert wire.texts(1) == [("user", "fresh")]
            assert await completed(p) == ["brief", "first", "fresh", "done"]

    asyncio.run(asyncio.wait_for(exercise(), 30))


# ─── Fork ─────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("stores")
def test_fork_rebinds_the_product_and_runs_in_the_parent_context(
    tmp_path: Path,
) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Script()
        async with await create(path, wire) as p:
            root = p._conversation_id
            first = await answered(p, "first")
            await answered(p, "second")
            parent_seen = await state(p)
            at = answer_of(parent_seen, first)

            child = await p.fork(at)
            assert type(child) is int and child != root
            assert p._conversation_id == child
            assert p._header()["conversation"] == child
            # The fork's completed view inherits the parent's up to the entry.
            assert await completed(p) == ["first", "done"]
            assert texts(await view(p)) == [("user", "first"), ("assistant", "done")]

            third = await answered(p, "third")
            assert third.conversation_id == child
            # The fork's first request is the parent's context at the fork
            # entry plus its own input.
            assert wire.texts(2) == [
                ("user", "first"),
                ("assistant", "done"),
                ("user", "third"),
            ]
            assert await completed(p) == ["first", "done", "third", "done"]
            # A provider session of its own (DE30b built-in documents).
            found = await p.tree()
            assert type(found) is ConversationTree
            assert [b.id for b in found.path] == [root, child]
            assert found.branch.parent is not None
            assert found.branch.parent.conversation_id == root
            assert found.branch.parent.at == at
            assert found.children.items == ()
            child_seen = await state(p)
            # Submissions of the parent are no longer the product's.
            await refused("not_found", p.submission_status(first.submission_id))
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            assert p._conversation_id == child
            assert await state(p) == child_seen
            assert await completed(p) == ["first", "done", "third", "done"]
            parent = await p.tree()
            assert [b.id for b in parent.path] == [root, child]

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_a_fork_of_a_fork_at_an_inherited_entry_and_a_clone(tmp_path: Path) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Script()
        async with await create(path, wire) as p:
            root = p._conversation_id
            first = await answered(p, "first")
            await answered(p, "second")
            at = answer_of(await state(p), first)
            child = await p.fork(at)
            await answered(p, "third")
            # A grandchild at the inherited parent entry.
            grandchild = await p.fork(first.entry_id)
            assert await completed(p) == ["first"]
            await answered(p, "fourth")
            assert wire.texts(3) == [("user", "first"), ("user", "fourth")]
            # A clone forks at the newest visible entry.
            clone = await p.clone()
            assert await completed(p) == ["first", "fourth", "done"]
            found = await p.tree()
            assert [b.id for b in found.path] == [root, child, grandchild, clone]
            assert found.branch.parent.at == found.branch.active.latest
            await answered(p, "fifth")
            assert wire.texts(4)[-1] == ("user", "fifth")
            assert len(wire.texts(4)) == 4
            seen = await state(p)
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            assert await state(p) == seen
            assert await completed(p) == ["first", "fourth", "done", "fifth", "done"]

    asyncio.run(asyncio.wait_for(exercise(), 40))


@pytest.mark.usefixtures("stores")
def test_fork_refusals_store_nothing(tmp_path: Path) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Script()
        async with await create(path, wire) as p:
            root = p._conversation_id
            # An empty conversation has nothing to clone.
            await refused("invalid_request", p.clone())
            first = await answered(p, "first")
            seen = await state(p)
            for at in (0, 10_000, "1", True, None):
                await refused("invalid_request", p.fork(at))
            with pytest.raises(UnsupportedDurableCapability):
                await p.fork(first.entry_id, ownership={"kind": "ownerless"})
            assert await state(p) == seen

            async def during() -> None:
                await refused("busy", p.fork(first.entry_id))
                await refused("busy", p.clone())

            await p.submit("second")
            await run_held(p, wire, during)
            assert p._conversation_id == root
            tree = await p.tree()
            assert tree.children.items == ()
            child = await p.fork(first.entry_id)
            # An entry past the fork point is not visible from the child.
            second = [e for e, k, _ in (await state(p))["trace"] if k == "pi.user"]
            assert second == [first.entry_id]
            await refused("invalid_request", p.fork(first.entry_id + 1))
            assert p._conversation_id == child
        await refused("closed", p.fork(first.entry_id))
        await refused("closed", p.clone())
        await refused("closed", p.tree())

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_fork_refuses_items_a_failed_run_kept(tmp_path: Path) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        wire = Failing()
        async with await create(path, wire) as p:
            first, _ = await kept_follow_up(p, wire)
            seen = await state(p)
            await refused("busy", p.fork(first.entry_id))
            await refused("busy", p.clone())
            assert await state(p) == seen

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_host_commit_follows_the_fork(tmp_path: Path) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        async with await create(path, Script()) as p:
            first = await answered(p, "first")
            await p.commit(lambda tx: tx.append_entry("note", {"n": 1}))
            child = await p.fork(first.entry_id)

            async def write(tx: Any) -> int:
                (await tx.document("view"))["seen"] = True
                return await tx.append_entry("note", {"n": 2})

            entry = await p.commit(write)
            seen = await state(p)
            assert (entry, "note", ()) in seen["trace"]
            storage = p._session._owner.storage
            record = await p._read(lambda: storage.entry(entry, conversation_id=child))
            assert record is not None
            assert record.entry.to_tree()["conversationId"] == child
            seen_displays = (await snapshot(p)).displays
            assert [d.data.thaw()["n"] for d in seen_displays] == [2]

    asyncio.run(asyncio.wait_for(exercise(), 30))


@pytest.mark.usefixtures("stores")
def test_the_event_projection_refuses_a_forks_inherited_history(
    tmp_path: Path,
) -> None:
    """RPC and the TUI project committed events through
    ``CommittedEventProjection``; a fork's inherited runs are the parent's,
    so it refuses the fork's snapshot (DE42/DE43 project forks)."""
    from pipy_harness.native.durable.event_projection import (
        CommittedEventProjection,
    )

    class Sink:
        def __init__(self) -> None:
            self.events: list[object] = []

        def emit(self, event: object) -> None:
            self.events.append(event)

    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        async with await create(path, Script()) as p:
            first = await answered(p, "first")
            parent = await snapshot(p)
            sink = Sink()
            CommittedEventProjection(parent.conversation_id, sink).apply(parent)
            assert sink.events
            child = await p.fork(first.entry_id)
            forked = await snapshot(p)
            assert forked.conversation_id == child
            with pytest.raises(ValueError, match="inherited history"):
                CommittedEventProjection(child, Sink()).apply(forked)

    asyncio.run(asyncio.wait_for(exercise(), 30))


# ─── Tree ─────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("stores")
def test_tree_pages_children_and_refuses_bad_requests(tmp_path: Path) -> None:
    path = tmp_path / "session.sqlite"

    async def exercise() -> None:
        async with await create(path, Script()) as p:
            root = p._conversation_id
            first = await answered(p, "first")
            alone = await p.tree()
            assert [b.id for b in alone.path] == [root]
            assert alone.branch.active.latest > first.entry_id
            forks = []
            for _ in range(3):
                # Each fork rebinds; fork back from the root by its entry.
                forks.append(await p.fork(first.entry_id))
            # The product is bound to the last fork; the root's first fork
            # is the parent of the second (a fork of a fork).
            found = await p.tree(limit=1)
            assert [b.id for b in found.path] == [root, *forks]
            assert found.children.next is None
            page = await p.children(root, limit=1)
            assert [b.id for b in page.items] == [forks[0]]
            for bad in (0, 257, "1", True):
                await refused("invalid_request", p.tree(limit=bad))
            await refused("invalid_request", p.tree(order="sideways"))
            await refused(
                "invalid_request",
                p.children(root, cursor=ChildCursor(99, 1, "ascending")),
            )
            await refused("not_found", p.children(10_000))
            with pytest.raises(UnsupportedDurableCapability):
                await p.tree(depth=2)

    asyncio.run(asyncio.wait_for(exercise(), 30))


# ─── Sync SDK ─────────────────────────────────────────────────────────────


def test_sync_session_forks_resets_and_reads_the_tree(tmp_path: Path) -> None:
    wire = Script()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as session:
        first: Any = session.submit("first")
        session.resume()
        assert snapshot_texts(session.completed()) == ["first", "done"]
        root = first.conversation_id
        child = session.fork(first.entry_id)
        # The completed view follows the rebinding.
        assert snapshot_texts(session.completed()) == ["first"]
        session.submit("second")
        session.resume()
        assert snapshot_texts(session.completed()) == ["first", "second", "done"]
        clone = session.clone()
        assert [b.id for b in session.tree().path] == [root, child, clone]
        assert [b.id for b in session.children(root).items] == [child]
        reset: Any = session.reset()
        assert reset.conversation_id == clone
        handed: Any = session.handoff("h")
        assert handed.entry_id > reset.entry_id
        assert snapshot_texts(session.completed()) == ["first", "second", "done", "h"]
        with pytest.raises(DurableProductError) as error:
            session.fork(10_000)
        assert error.value.code == "invalid_request"
    with open_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as session:
        assert snapshot_texts(session.completed()) == ["first", "second", "done", "h"]
        assert session.tree().branch.id == clone
    with pytest.raises(DurableProductError) as error:
        session.fork(1)
    assert error.value.code == "closed"


# ─── SIGKILL cuts (SQLite, child process) ─────────────────────────────────

_FORK_CHILD = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_inbox_boundaries import Script
from test_initial_submission_identity import create
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.sqlite_schema import TABLES
async def run():
    product = await create(Path(sys.argv[2]), Script())
    first = await product.submit("first")
    await product.resume()
    def stop(db):
        row = db.execute(
            f"SELECT COUNT(*) FROM {TABLES['conversations']}"
        ).fetchone()
        if row[0] < 2:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
    await product.fork(first.entry_id)
asyncio.run(run())
"""


def _kill(path: Path, cut: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _FORK_CHILD, str(Path(__file__).parent), str(path), cut],
        check=False,
        timeout=60,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_a_product_fork(tmp_path: Path, cut: str) -> None:
    path = tmp_path / "session.sqlite"
    _kill(path, cut)
    recover_product_fork(tmp_path, path, cut)


def recover_product_fork(tmp_path: Path, path: Path, cut: str) -> dict[str, Any]:
    """Two product reopens agree, the fork is whole or absent, and the next
    prompt sends one request. DE45e2 runs this in a fresh process too."""

    async def exercise() -> list[Any]:
        previous = None
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as p:
                found = await p.tree()
                seen = (p._conversation_id, found, await state(p))
                if previous is not None:
                    assert seen == previous
                previous = seen
        bound, found, _ = seen
        if cut == "before":
            assert len(found.path) == 1 and found.children.items == ()
        else:
            assert len(found.path) == 2 and found.branch.id == bound
        wire = Wire()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            user = next(e for e, k, _ in (await state(p))["trace"] if k == "pi.user")
            if cut == "before":
                await p.fork(user)
            assert len((await p.tree()).path) == 2
            await answered(p, "next")
            assert await completed(p) == ["first", "next", "done"]
        assert len(wire.calls) == 1
        return list(wire.calls)

    calls = asyncio.run(asyncio.wait_for(exercise(), 60))
    return {"wire_calls": len(calls)}
