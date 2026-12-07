"""DE28f: the DE09 completed projection ends as a DE28 watch does.

The completed projection (``completed_projection.py``) keeps its own,
payload-free end reasons. Each reason it shares with Chord's ``WatchEnd``
(``stopped``, ``ended``, ``failed``, ``aborted``, ``listener_error``) is
reached by the same cause as a DE28 conversation watch of the same
conversation, run side by side here on Memory and SQLite: ``stop()``, a
clean close, a Session failure, a cancelled acquisition, a raising listener.
The native ``capture_error`` and ``loop_closed`` have no watch counterpart:
a DE28 watch reads nothing off the line after its acquisition and delivers on
the private observer loop once its own loop is gone, so it neither fails a
capture nor loses its loop. An abandoned projection still detaches at the
next publication, of any conversation, or at the close.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from test_session_tx_core import Store

from pipy_harness.native.durable.completed_projection import (
    CompletedWatch,
    observe_completed,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session import CancelLatch
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

WAIT = 10


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    if request.param == "memory":
        inner = MemoryStorage()
    else:
        inner = open_sqlite_storage(str(tmp_path / "ends.sqlite"), mode="create")
    store = Store(inner)
    session = Session(store)
    yield store, session
    store.release_all()
    if session.end is None:
        try:
            session.close(timeout=WAIT)
        except Exception:  # noqa: BLE001, S110 - a failed rig already failed
            pass


async def conversation(session: Session) -> int:
    async def create(tx):
        return (await tx.create_conversation({"kind": "ownerless"})).id

    return await session.acommit(create)


async def append(session: Session, cid: int) -> None:
    async def write(tx):
        await tx.append_entry(cid, {"kind": "note", "data": 1})

    await session.acommit(write)


async def pair(session: Session, cid: int, listener=None):
    """A started projection and a started conversation watch of ``cid``."""

    async def quiet(*_):
        pass

    projection = await observe_completed(session, cid)
    projection.start(listener or quiet)
    watch = await session.awatch_conversation(cid)
    watch.start(listener or quiet)
    return projection, watch


async def ended(projection: CompletedWatch, watch) -> tuple[str, str]:
    reason = await asyncio.wait_for(projection.wait_closed(), WAIT)
    end = await asyncio.wait_for(watch.await_closed(), WAIT)
    return reason, end.kind


def test_stop_ends_both_stopped(rig):
    _, session = rig

    async def body():
        projection, watch = await pair(session, await conversation(session))
        projection.stop()
        watch.stop()
        return await ended(projection, watch)

    assert asyncio.run(body()) == ("stopped", "stopped")


def test_a_clean_close_ends_both_ended(rig):
    _, session = rig

    async def body():
        projection, watch = await pair(session, await conversation(session))
        await asyncio.wait_for(session.aclose(), WAIT)
        return await ended(projection, watch)

    assert asyncio.run(body()) == ("ended", "ended")


def test_a_session_failure_ends_both_failed(rig):
    store, session = rig

    async def body():
        cid = await conversation(session)
        projection, watch = await pair(session, cid)
        failure = RuntimeError("disk gone")
        store.fault("commit", failure)
        with pytest.raises(RuntimeError, match="disk gone"):
            await append(session, cid)
        result = await ended(projection, watch)
        assert watch.end.error is failure  # the projection's end stays payload-free
        return result

    assert asyncio.run(body()) == ("failed", "failed")


def test_a_raising_listener_ends_only_its_own_listener_error(rig):
    _, session = rig

    async def body():
        cid = await conversation(session)

        async def raising(*_):
            raise RuntimeError("listener bug")

        projection, watch = await pair(session, cid, raising)
        other_projection, other_watch = await pair(session, cid)
        await append(session, cid)
        result = await ended(projection, watch)
        assert other_projection._reason is None and other_watch.end is None
        await append(session, cid)  # the others keep going
        other_projection.stop()
        other_watch.stop()
        return result

    assert asyncio.run(body()) == ("listener_error", "listener_error")


def test_a_cancelled_acquisition_ends_aborted(rig):
    _, session = rig

    async def body():
        cid = await conversation(session)
        latch = CancelLatch()
        watch = await session.awatch_conversation(cid, cancel=latch.view())
        latch.cancel()
        end = await asyncio.wait_for(watch.await_closed(), WAIT)

        held = asyncio.Event()
        original = CompletedWatch._register
        acquired: list[CompletedWatch] = []

        def register(self):
            acquired.append(self)
            asyncio.run_coroutine_threadsafe(_set(held), loop)
            return original(self)

        loop = asyncio.get_running_loop()
        CompletedWatch._register = register  # type: ignore[method-assign]
        try:
            acquisition = asyncio.create_task(observe_completed(session, cid))
            await asyncio.wait_for(held.wait(), WAIT)
            acquisition.cancel()
            with pytest.raises(asyncio.CancelledError):
                await acquisition
        finally:
            CompletedWatch._register = original  # type: ignore[method-assign]
        (projection,) = acquired
        with projection._lock:
            reason = projection._reason
        return reason, end.kind

    assert asyncio.run(body()) == ("aborted", "aborted")


async def _set(event: asyncio.Event) -> None:
    event.set()


def test_an_abandoned_projection_detaches_at_the_next_publication(rig):
    _, session = rig
    cid = None

    async def body():
        nonlocal cid
        cid = await conversation(session)
        projection = await observe_completed(session, cid)
        watch = await session.awatch_conversation(cid)
        seen = []

        async def keep(call, _context):
            seen.append(call)

        watch.start(keep)
        return projection, watch, seen

    projection, watch, seen = asyncio.run(body())  # the loop is closed now
    assert projection._reason is None

    other = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    assert other != cid
    assert projection._reason == "loop_closed"
    assert projection._undos == ()
    # The watch's delivery moves to the private observer loop.
    session.commit(lambda tx: tx.append_entry(cid, {"kind": "note", "data": 2}))
    limit = time.monotonic() + WAIT
    while not seen and time.monotonic() < limit:
        time.sleep(0.005)
    assert seen and watch.end is None
    watch.stop()
