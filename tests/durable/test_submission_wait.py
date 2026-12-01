"""Pi 1.5 submission waits sample and attach on the Session line."""

import asyncio
import threading

import pytest
from generation_support import Wire
from test_initial_submission_identity import create, stores  # noqa: F401
from test_task_wait_cancellation import listener_counts

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.session_core import CommitCallback
from pipy_harness.native.durable.storage import StorageWrite


@pytest.mark.usefixtures("stores")
@pytest.mark.parametrize("when", ["queued", "attached"])
def test_one_wait_cancels_and_survivor_follows_host(tmp_path, when):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            a = await p.submit("first")
            handle = await p.get_submission(a.submission_id)
            assert handle.id == a.submission_id
            assert (await handle.status()).to_tree()["status"] == "placed"
            assert await p.get_submission(999999) is None
            session = p._session
            base = listener_counts(session)
            survivor = asyncio.create_task(handle.wait())
            await asyncio.sleep(0)
            await session.aread_on_line(lambda: None)
            assert listener_counts(session) == tuple(n + 1 for n in base)

            entered, release = asyncio.Event(), asyncio.Event()

            async def block():
                entered.set()
                await release.wait()

            blocker = asyncio.create_task(session.aread_on_line(block))
            await entered.wait()
            other = asyncio.create_task(handle.wait())
            try:
                await asyncio.sleep(0)
                if when == "attached":
                    release.set()
                    await session.aread_on_line(lambda: None)
                    assert listener_counts(session) == tuple(n + 2 for n in base)
                else:
                    with session._owner._cond:
                        assert any(
                            other in ticket.tasks for ticket in session._owner._queue
                        )
                other.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await other
                assert listener_counts(session) == tuple(n + 1 for n in base)
            finally:
                release.set()
                await blocker

            observed = []
            in_observer, allow_publish = threading.Event(), threading.Event()

            def mark(publication):
                for change in publication.changes:
                    if type(change) is StorageWrite:
                        write = change.to_tree()
                        if write["type"] == "submission":
                            observed.append(write["value"])
                            in_observer.set()
                            allow_publish.wait(5)

            observer = session.observe_commits(CommitCallback(mark))
            try:
                assert wire.calls == []
                running = asyncio.create_task(p.resume())
                try:
                    assert await asyncio.to_thread(in_observer.wait, 5)
                    await asyncio.sleep(0)
                    assert not survivor.done()
                finally:
                    allow_publish.set()
                settled = await survivor
                assert (
                    observed == [settled.to_tree()] and observed[0]["status"] == "done"
                )
                await running
                assert settled == await handle.wait()
            finally:
                observer.detach()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            again = await p.get_submission(a.submission_id)
            assert settled == await again.status() == await again.wait()
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.usefixtures("stores")
def test_close_rejects_pending_wait_without_dispatch(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            a = await p.submit("first")
            handle = await p.get_submission(a.submission_id)
            waiting = asyncio.create_task(handle.wait())
            await asyncio.sleep(0)
            await p._session.aread_on_line(lambda: None)
            await p.close()
            with pytest.raises(api.DurableProductError, match="closed"):
                await waiting
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            again = await p.get_submission(a.submission_id)
            assert (await again.status()).to_tree()["status"] == "placed"
        assert not wire.calls

    asyncio.run(asyncio.wait_for(exercise(), 10))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_cut_with_waiter_and_reacquire_exact_receipt(tmp_path, stores, cut):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            a = await p.submit("first")
            handle = await p.get_submission(a.submission_id)
            waiting = asyncio.create_task(handle.wait())
            await asyncio.sleep(0)
            await p._session.aread_on_line(lambda: None)
            boundary = []

            def stop(writes):
                for w in writes:
                    write = w.to_tree()
                    if write["type"] == "submission":
                        boundary.append(write["value"])
                        raise RuntimeError("cut answer before publication")

            storage = stores[str(path)]
            if cut == "before":
                storage.before_commit = stop
            else:
                commit = storage.commit

                def before_notification(batches, receive):
                    def receipt(index, seq):
                        stop(batches[index])
                        receive(index, seq)

                    return commit(batches, receipt)

                storage.commit = before_notification
            with pytest.raises(api.DurableProductError):
                await p.resume()
            with pytest.raises(api.DurableProductError):
                await waiting
            assert len(boundary) == 1
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as reopened:
                handle = await reopened.get_submission(a.submission_id)
                record = (await handle.status()).to_tree()
                if cut == "after":
                    assert (await handle.wait()).to_tree() == record == boundary[0]
                else:
                    assert record["status"] == "placed" and "answer" not in record
                assert not stores[str(path)].commits
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.usefixtures("stores")
def test_host_close_after_selection_preserves_receipt(tmp_path):
    async def exercise():
        async with await create(tmp_path / "session.sqlite", Wire()) as p:
            a = await p.submit("first")
            waiting = asyncio.create_task(p.wait_submission(a.submission_id))
            await asyncio.sleep(0)
            session = p._session
            await session.aread_on_line(lambda: None)
            seen = []

            def close_after(publication):
                for change in publication.changes:
                    if isinstance(change, StorageWrite):
                        w = change.to_tree()
                        if w["type"] == "submission":
                            seen.append(w["value"])
                            session.request_close()

            observer = session.observe_commits(CommitCallback(close_after))
            try:
                running = asyncio.create_task(p.resume())
                assert (await waiting).to_tree() == seen[0]
                await asyncio.gather(running, return_exceptions=True)
            finally:
                observer.detach()

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.parametrize("interrupt", ["close", "cancel"])
def test_interrupt_while_initial_wait_read_is_outstanding(tmp_path, stores, interrupt):  # noqa: F811
    async def exercise():
        path = tmp_path / "session.sqlite"
        async with await create(path, Wire()) as p:
            a = await p.submit("first")
            await p.resume()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            storage = stores[str(path)]
            original = storage.submission
            entered, release = threading.Event(), threading.Event()

            def held(sid):
                entered.set()
                assert release.wait(5)
                if interrupt == "cancel":
                    raise RuntimeError("late private read error")
                return original(sid)

            storage.submission = held
            waiting = asyncio.create_task(p.wait_submission(a.submission_id))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                if interrupt == "close":
                    p._session.request_close()
                else:
                    waiting.cancel("stop waiting")
                    await asyncio.sleep(0)
            finally:
                release.set()
            if interrupt == "close":
                with pytest.raises(api.DurableProductError, match="closed"):
                    await waiting
            else:
                with pytest.raises(asyncio.CancelledError, match="stop waiting"):
                    await waiting

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.usefixtures("stores")
def test_unanswered_reason_and_foreign_conversation(tmp_path):
    async def exercise():
        async with await create(tmp_path / "session.sqlite", Wire()) as p:
            a = await p.submit("first")

            def create_foreign(tx):
                cid = tx.create_conversation({"kind": "ownerless"}).id
                return tx.create_submission(
                    {"type": "input", "status": "queued", "conversationId": cid}
                ).id

            other = await asyncio.to_thread(p._session.commit, create_foreign)
            assert await p.get_submission(other) is None
            for read in (p.submission_status, p.wait_submission):
                with pytest.raises(api.DurableProductError, match="not_found"):
                    await read(other)
            waiter = asyncio.create_task(p.wait_submission(a.submission_id))
            await asyncio.sleep(0)
            await p._session.aread_on_line(lambda: None)
            await asyncio.to_thread(
                p._session.commit,
                lambda tx: tx.settle_submission(
                    a.submission_id, {"status": "unanswered", "reason": "aborted"}
                ),
            )
            r = await waiter
            assert (
                r
                == await p.submission_status(a.submission_id)
                == await p.wait_submission(a.submission_id)
            )
            assert r.to_tree()["reason"] == "aborted"

    asyncio.run(asyncio.wait_for(exercise(), 10))
