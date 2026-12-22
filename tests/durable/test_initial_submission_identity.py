"""DE18a: the first input's admission receipt survives a lost acknowledgement."""

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import Wire
from task_migration_support import ObservedStorage
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness import durable_product_store
from pipy_harness.native.durable.inspection_read import entries, tasks
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.sdk import DurableProductError


@pytest.fixture(params=["memory", "sqlite"])
def stores(monkeypatch, request):
    """Replace only storage creation. Each reopen gets a fresh Session and owner."""
    handles = {}
    open_sqlite = durable_product_store.open_sqlite_storage

    def open_store(path, *, mode, **kwargs):
        if request.param == "sqlite":
            inner = open_sqlite(path, mode=mode, **kwargs)
        else:
            inner = MemoryStorage()
            if mode == "open":
                previous = handles[path].inner
                with previous._lock:
                    inner._state = previous._state.detached()
        handles[path] = ObservedStorage(inner)
        return handles[path]

    monkeypatch.setattr(durable_product_store, "open_sqlite_storage", open_store)
    return handles


async def create(path, wire):
    return await api.create_durable_product_session(
        path, workspace=path.parent, profile=profile(path.parent, wire), tools={}
    )


async def contents(product):
    def read():
        storage = product._session._owner.storage
        return entries(storage, product._header()["conversation"]), tasks(storage)

    return await product._read(read)


def test_same_request_shares_commit_survives_cancel_and_terminal_reopen(
    tmp_path, stores
):
    wire = Wire()
    path = tmp_path / "session.sqlite"
    entered, release = threading.Event(), threading.Event()

    def hold(_writes):
        entered.set()
        assert release.wait(5)

    async def exercise():
        async with await create(path, wire) as product:
            storage = stores[str(path)]
            storage.before_commit = hold
            first = asyncio.create_task(product.submit("first", request_id="🚀"))
            try:
                # Detect immediate admission errors without waiting for a missing barrier.
                await asyncio.sleep(0)
                if first.done():
                    first.result()
                assert await asyncio.to_thread(entered.wait, 5)
                duplicate = asyncio.create_task(
                    product.submit("different", request_id="\ud83d\ude80")
                )
                await asyncio.sleep(0)
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                # DE43c3: a different request beside the pending idle start
                # meets it on the Session line and queues on its run.
                second = asyncio.create_task(
                    product.submit("second", request_id="other")
                )
                for _ in range(5):
                    await asyncio.sleep(0)
                assert not second.done()
            finally:
                release.set()
            receipt = await duplicate
            queued = await second
            assert (queued.entry_id, queued.generation_task_id) == (None, None)
            assert len(storage.commits) == 3  # create, admit, queue
            rows, generations = await contents(product)
            assert list(rows) == [receipt.entry_id]
            assert [g["id"] for g in generations] == [receipt.generation_task_id]
            assert wire.calls == []

            wire.release.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.entered.wait, 5)
                assert receipt == await asyncio.wait_for(
                    product.submit("during generation", request_id="🚀"), 2
                )
            finally:
                wire.release.set()
            result = await running
            assert result.completed.messages[0].decode().content.value == "first"
            assert (await product.submission_status(queued.submission_id)).to_tree()[
                "status"
            ] == "done"

        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            assert receipt == await reopened.submit("after answer", request_id="🚀")
            assert stores[str(path)].commits == []
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.parametrize("cut", ["before", "ack"])
def test_failed_owner_retry_reads_only_the_stored_winner(tmp_path, stores, cut):
    path = tmp_path / "session.sqlite"
    wire = Wire()
    reached = []

    def fail(_writes):
        reached.append(cut)
        raise RuntimeError("cut admission")

    async def exercise():
        product = await create(path, wire)
        storage = stores[str(path)]
        if cut == "before":
            storage.before_commit = fail
        else:
            storage.after_commit = fail
        try:
            with pytest.raises(DurableProductError):
                await product.submit("first", request_id="")
        finally:
            await product.close()
        assert reached == [cut]
        for attempt in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as reopened:
                receipt = await reopened.submit("replacement", request_id="")
                assert len(stores[str(path)].commits) == (
                    cut == "before" and attempt == 0
                )
                rows, generations = await contents(reopened)
                assert list(rows) == [receipt.entry_id]
                assert [g["id"] for g in generations] == [receipt.generation_task_id]
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 10))


def test_unkeyed_receipt_cannot_be_claimed_and_key_is_conversation_local(
    tmp_path, stores
):
    async def exercise():
        wire = Wire()
        path = tmp_path / "old.sqlite"
        async with await create(path, wire) as old:
            initial = await old.submit("unkeyed")
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as old:
            queued = await old.submit("claim", request_id="")
            assert (
                queued.submission_id != initial.submission_id
                and queued.entry_id is None
            )
        for name in ["one", "two"]:
            async with await create(tmp_path / name, wire) as product:
                with pytest.raises(DurableProductError, match="invalid_request"):
                    await product.submit("invalid", request_id=1)
                await product.submit(name, request_id="shared")
                result = await product.resume()
                assert result.completed.messages[0].decode().content.value == name

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_sqlite_admission_commit(tmp_path, cut):
    path = tmp_path / "session.sqlite"
    program = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_initial_submission_identity import create
from pipy_harness.native.durable import sqlite
async def run():
    product = await create(Path(sys.argv[2]), Wire())
    def stop(db):
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, '_' + sys.argv[3] + '_commit', stop)
    await product.submit('first', request_id='key')
asyncio.run(run())
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).parent), str(path), cut],
        timeout=15,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        for table in ["entries", "tasks"]:
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (
                int(cut == "after"),
            )

    async def replay():
        wire = Wire()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            receipt = await product.submit("retried", request_id="key")
            assert receipt == await product.submit("again", request_id="key")
            result = await product.resume()
            assert result.completed.messages[0].decode().content.value == (
                "first" if cut == "after" else "retried"
            )
            assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(replay(), 10))
