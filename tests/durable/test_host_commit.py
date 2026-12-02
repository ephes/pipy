"""DE43e: the public host commit (Pi ``harness.commit``) on both SDKs.

Pi durable v1.5.0 (f9a26365): ``harness-submit-in-commit.test.ts`` through
the public surface. ``DurableProductSession.commit(callback)`` runs the
callback in one commit of the product's Session line with a narrow host
transaction: ``submit``/``submit_continue`` over DE18d's in-commit
admission, a ``host.`` conversation document and a display-only entry.
Native differences: the commit only admits (execution still needs
``resume()``), busy input stays refused rather than steering, and Pi's
write submissions, tool handles (DE31) and telemetry spans have no
counterpart here.
"""

from __future__ import annotations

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
from test_initial_submission_identity import contents, create, stores  # noqa: F401
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.records import SubmissionId
from pipy_harness.sdk import (
    DurableHostTransaction,
    DurableProductError,
    create_durable_sync_session,
    open_durable_product_session,
    open_durable_sync_session,
)


def commits(stores, path):  # noqa: F811
    return len(stores[str(path)].commits)


def row(product, sid):
    return product._session._owner.storage.submission(SubmissionId(sid)).to_tree()


def host_doc(product, name):
    saved = peek_document(
        product._session._owner.storage,
        api._host_document(name),
        product._conversation_id,
    )
    return None if saved is None else saved["value"]


def kinds(history):
    return [history[i].to_tree()["kind"] for i in sorted(history)]


def texts(snapshot):
    return [m.decode().content.value for m in snapshot.messages]


async def _ignore(_snapshot):
    return None


async def completed(product):
    watch = await product.observe_completed()
    try:
        watch.start(_ignore)
        return await watch.drain()
    finally:
        watch.stop()


async def sent(tx: DurableHostTransaction, content="hello", **options):
    """Pi's example: the host's own check and writes around one admission."""
    log = await tx.document("sent")
    log.setdefault("ids", [])
    admitted = await tx.submit(content, **options)
    log["ids"].append(admitted.submission_id)
    entry = await tx.append_entry("app.sent", {"submission": admitted.submission_id})
    return admitted, entry


@pytest.mark.usefixtures("stores")
def test_commit_admits_with_host_writes_in_one_commit(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)
            admitted, entry = await product.commit(lambda tx: sent(tx, request_id="r1"))
            assert commits(stores, path) == before + 1
            history, generations = await contents(product)
            assert kinds(history) == ["pi.user", "app.sent"]
            assert history[entry].to_tree()["data"] == {
                "submission": admitted.submission_id
            }
            assert "model" not in history[entry].to_tree()
            assert [g["id"] for g in generations] == [admitted.generation_task_id]
            assert row(product, admitted.submission_id)["status"] == "placed"
            assert host_doc(product, "sent") == {"ids": [admitted.submission_id]}
            # The commit only admits: no provider call before resume().
            assert wire.calls == []
            # A repeated key returns the stored admission and writes nothing
            # of its own; the host's writes around it still commit.
            again, _ = await product.commit(
                lambda tx: sent(tx, "other", request_id="r1")
            )
            assert again == admitted
            assert host_doc(product, "sent") == {
                "ids": [admitted.submission_id, admitted.submission_id]
            }
            assert await product.submit("third", request_id="r1") == admitted
            result = await product.resume()
            # The display-only entry is not part of the model's view.
            assert texts(result.completed) == ["hello", "done"]
            assert row(product, admitted.submission_id)["status"] == "done"
            assert len(wire.calls) == 1
            # A commit without an admission or a write stores nothing.
            idle = commits(stores, path)
            assert await product.commit(lambda tx: 7) == 7
            assert commits(stores, path) == idle
            # A later run's context skips the display-only entries.
            await product.submit("next")
            result = await product.resume()
            assert texts(result.completed) == ["hello", "done", "next", "done"]
            assert "app.sent" not in str(wire.calls[1][1]["body"]["messages"])
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            assert host_doc(reopened, "sent") == {
                "ids": [admitted.submission_id, admitted.submission_id]
            }
            assert texts(await completed(reopened)) == [
                "hello",
                "done",
                "next",
                "done",
            ]
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(exercise(), 25))


@pytest.mark.usefixtures("stores")
def test_raising_callback_rolls_back_everything(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)
            header = product._header()
            failure = RuntimeError("host check failed")

            async def host(tx):
                await sent(tx, request_id="r1")
                raise failure

            with pytest.raises(RuntimeError) as raised:
                await product.commit(host)
            # The host's own error reaches it unchanged.
            assert raised.value is failure
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])
            assert product._header() == header
            assert host_doc(product, "sent") is None
            # The key stays free.
            fresh = await product.submit("later", request_id="r1")
            assert fresh.entry_id is not None
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_refusals_precede_every_write_and_may_be_caught(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)

            async def idle(tx):
                try:
                    await tx.submit("hi", when_idle="reject")
                except DurableProductError as error:
                    return error.code
                return "admitted"

            assert await product.commit(idle) == "idle"

            # A second admission after the first one's table writes.
            async def twice(tx):
                await tx.submit("one")
                await tx.submit("two")

            with pytest.raises(DurableProductError, match="invalid_request"):
                await product.commit(twice)
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])
            await product.submit("warm up")
            await product.resume()
            before = commits(stores, path)
            history = await contents(product)

            # After the commit's first table write, on every path.
            async def late(tx):
                await tx.append_entry("app.note")
                await tx.submit("hi")

            async def continued_late(tx):
                await tx.append_entry("app.note")
                await tx.submit_continue()

            for callback in (late, continued_late):
                with pytest.raises(DurableProductError, match="invalid_request"):
                    await product.commit(callback)
            assert commits(stores, path) == before
            assert await contents(product) == history

            # Busy: an admitted run that has not ended.
            first = await product.submit("work", request_id="r1")
            busy = commits(stores, path)
            for callback, code in (
                (lambda tx: tx.submit_continue(), "busy"),
                (lambda tx: tx.submit("next"), "already_admitted"),
            ):
                with pytest.raises(DurableProductError, match=code):
                    await product.commit(callback)
            # Request-ID deduplication runs before the idle and busy checks.
            assert (
                await product.commit(
                    lambda tx: tx.submit("work", request_id="r1", when_idle="reject")
                )
                == first
            )
            with pytest.raises(DurableProductError, match="conflict"):
                await product.commit(lambda tx: tx.submit_continue(request_id="r1"))
            # Invalid input refuses before any write.
            for callback in (
                lambda tx: tx.submit(None),
                lambda tx: tx.submit("x", when_idle="steer"),
                lambda tx: tx.submit("x", request_id=3),
                lambda tx: tx.document(""),
                lambda tx: tx.document("a/b"),
                lambda tx: tx.document(None),
                lambda tx: tx.append_entry("pi.user"),
                lambda tx: tx.append_entry("pipy.legacy.context"),
                lambda tx: tx.append_entry(""),
                lambda tx: tx.append_entry("app.x", {"bad": {1, 2}}),
            ):
                with pytest.raises(DurableProductError, match="invalid_request"):
                    await product.commit(callback)
            assert commits(stores, path) == busy
            assert len((await contents(product))[1]) == 2
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_continue_through_the_host_commit(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            await product.submit("first")
            await product.resume()

            async def host(tx):
                continued = await tx.submit_continue(request_id="c1")
                await tx.append_entry("app.continued")
                return continued

            continued = await product.commit(host)
            assert continued.entry_id is None
            assert await product.commit(host) == continued
            await product.resume()
            settled = await product.wait_submission(continued.submission_id)
            # The answer ends the context: nothing to continue.
            assert settled.to_tree()["reason"] == "nothing_to_answer"
            assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_admission_is_busy_while_resume_runs_but_host_writes_commit(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            admitted = await product.commit(lambda tx: tx.submit("hi", request_id="k"))
            wire.release.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.entered.wait, 5)
                for callback, code in (
                    (lambda tx: tx.submit("next"), "already_admitted"),
                    (lambda tx: tx.submit_continue(), "busy"),
                ):
                    with pytest.raises(DurableProductError, match=code):
                        await product.commit(callback)
                # A committed key replays before the refusal.
                assert (
                    await product.commit(lambda tx: tx.submit("x", request_id="k"))
                    == admitted
                )

                # Host writes alone commit beside the running run.
                async def note(tx):
                    (await tx.document("status"))["state"] = "running"
                    return await tx.append_entry("app.note", {"at": "busy"})

                noted = await product.commit(note)
            finally:
                wire.release.set()
            result = await running
            assert texts(result.completed) == ["hi", "done"]
            assert host_doc(product, "status") == {"state": "running"}
            history, _ = await contents(product)
            assert history[noted].to_tree()["kind"] == "app.note"
            assert len(wire.calls) == 1
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            assert texts(await completed(reopened)) == ["hi", "done"]

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_product_calls_inside_the_callback_refuse_reentrant(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)
            for call in (
                lambda: product.submit("inner"),
                lambda: product.resume(),
                lambda: product.observe_completed(),
                lambda: product.commit(lambda tx: None),
            ):

                async def host(tx, call=call):
                    (await tx.document("note"))["before"] = True
                    await call()

                with pytest.raises(DurableProductError, match="reentrant"):
                    await product.commit(host)

                # Also from a task the callback starts.
                async def spawned(tx, call=call):
                    await asyncio.create_task(call())

                with pytest.raises(DurableProductError, match="reentrant"):
                    await product.commit(spawned)
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])
            # A task the callback left behind is not reentrant once it ended.
            leftover = []

            async def leave(tx):
                leftover.append(asyncio.Event())
                gate = leftover[0]

                async def later():
                    await gate.wait()
                    return await product.submit("after")

                leftover.append(asyncio.create_task(later()))

            await product.commit(leave)
            leftover[0].set()
            assert (await leftover[1]).entry_id is not None

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_host_transaction_is_bound_to_its_own_commit(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        other_path = tmp_path / "other.sqlite"
        async with (
            await create(path, wire) as product,
            await create(other_path, wire) as other,
        ):
            kept = await product.commit(lambda tx: tx)
            assert isinstance(kept, DurableHostTransaction)
            # A host transaction after its commit.
            for call in (
                lambda: kept.submit("late"),
                lambda: kept.submit_continue(),
                lambda: kept.document("late"),
                lambda: kept.append_entry("app.late"),
            ):
                with pytest.raises(DurableProductError, match="invalid_request"):
                    await call()

            # No entry before the conversation's first admission: the
            # binding has no run to place it after. The refusal may be caught
            # and stores nothing; a document may be written (its first
            # acquisition creates it).
            before = commits(stores, path)

            async def early(tx):
                try:
                    await tx.append_entry("app.early")
                except DurableProductError as error:
                    return error.code

            assert await product.commit(early) == "no_input"
            assert commits(stores, path) == before
            await product.commit(lambda tx: tx.document("early"))
            assert commits(stores, path) == before + 1
            assert host_doc(product, "early") == {}

            async def noted(tx):
                (await tx.document("early"))["seen"] = True
                return await tx.append_entry("app.early")

            with pytest.raises(DurableProductError, match="no_input"):
                await product.commit(noted)
            assert host_doc(product, "early") == {}
            assert commits(stores, path) == before + 1

            # A host transaction used inside another product's commit is
            # still its own product's: nothing reaches the other store.
            await product.submit("first")

            async def nested(tx):
                return await other.commit(lambda _: tx.append_entry("app.outer"))

            outer = await product.commit(nested)

            # The outer product stays reentrant inside the nested commit.
            async def back(tx):
                return await other.commit(lambda _: product.submit("inner"))

            with pytest.raises(DurableProductError, match="reentrant"):
                await product.commit(back)
            assert kinds((await contents(product))[0]) == ["pi.user", "app.outer"]
            assert outer in (await contents(product))[0]
            assert await contents(other) == ({}, [])

            with pytest.raises(DurableProductError, match="invalid_request"):
                await product.commit(None)
            # A synchronous callback's value is returned as is.
            assert await product.commit(lambda tx: "plain") == "plain"
        with pytest.raises(DurableProductError, match="closed"):
            await product.commit(lambda tx: None)
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:

            def elsewhere():
                return asyncio.run(reopened.commit(lambda tx: None))

            with pytest.raises(DurableProductError, match="wrong_loop"):
                await asyncio.to_thread(elsewhere)

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.parametrize("kind", ["input", "continue"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_cut_outer_commit_and_repeat_the_key(tmp_path, stores, cut, kind):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        reached = []
        product = await create(path, wire)

        async def host(tx):
            if kind == "input":
                admitted = await tx.submit("first", request_id="k")
            else:
                admitted = await tx.submit_continue(request_id="k")
            (await tx.document("sent"))["id"] = admitted.submission_id
            await tx.append_entry("app.sent")
            return admitted

        def stop(_writes):
            reached.append(cut)
            raise RuntimeError("cut the outer commit")

        setattr(stores[str(path)], cut + "_commit", stop)
        try:
            with pytest.raises(DurableProductError):
                await product.commit(host)
        finally:
            await product.close()
        assert reached == [cut]
        receipts = []
        for attempt in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as reopened:
                if kind == "input":
                    receipt = await reopened.commit(
                        lambda tx: tx.submit("replacement", request_id="k")
                    )
                else:
                    receipt = await reopened.commit(
                        lambda tx: tx.submit_continue(request_id="k")
                    )
                receipts.append(receipt)
                assert commits(stores, path) == (cut == "before" and attempt == 0)
                history, generations = await contents(reopened)
                expected = [] if kind == "continue" else ["pi.user"]
                assert sorted(kinds(history)) == sorted(
                    expected + (["app.sent"] if cut == "after" else [])
                )
                assert [g["id"] for g in generations] == [receipt.generation_task_id]
                assert host_doc(reopened, "sent") == (
                    {"id": receipt.submission_id} if cut == "after" else None
                )
                record = row(reopened, receipt.submission_id)
                assert (record["type"], record["status"]) == (kind, "placed")
        assert receipts[0] == receipts[1]
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 20))


PROGRAM = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_product_session import profile
from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import create_durable_product_session, create_durable_sync_session
path, cut, kind, facade = Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
def stop(db):
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain inside the hook until the kernel delivers the process signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")
async def host(tx):
    if kind == 'input':
        admitted = await tx.submit('first', request_id='k')
    else:
        admitted = await tx.submit_continue(request_id='k')
    (await tx.document('sent'))['id'] = admitted.submission_id
    await tx.append_entry('app.sent')
    return admitted
options = dict(workspace=path.parent, profile=profile(path.parent, Wire()), tools={})
if facade == 'sync':
    session = create_durable_sync_session(path, **options)
    setattr(sqlite, '_' + cut + '_commit', stop)
    session.commit(host)
else:
    async def run():
        product = await create_durable_product_session(path, **options)
        setattr(sqlite, '_' + cut + '_commit', stop)
        await product.commit(host)
    asyncio.run(run())
"""


@pytest.mark.parametrize("facade", ["async", "sync"])
@pytest.mark.parametrize("kind", ["input", "continue"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_the_host_commit(tmp_path, cut, kind, facade):
    path = tmp_path / "session.sqlite"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            PROGRAM,
            str(Path(__file__).parent),
            str(path),
            cut,
            kind,
            facade,
        ],
        timeout=30,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    stored = int(cut == "after")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (stored,)
        assert db.execute("SELECT count(*) FROM submissions").fetchone() == (stored,)
        entries = stored * (2 if kind == "input" else 1)
        assert db.execute("SELECT count(*) FROM entries").fetchone() == (entries,)

    def retry(tx):
        if kind == "input":
            return tx.submit("retried", request_id="k")
        return tx.submit_continue(request_id="k")

    wire = Wire()
    receipts = []
    # The other facade first, then the async SDK: one run, the key repeats.
    with open_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as session:
        receipts.append(session.commit(retry))

    async def replay():
        async with await open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            receipts.append(await product.commit(retry))
            _, generations = await contents(product)
            assert [g["id"] for g in generations] == [receipts[-1].generation_task_id]
            assert host_doc(product, "sent") == (
                {"id": receipts[-1].submission_id} if stored else None
            )
            await product.resume()
            return await product.wait_submission(receipts[0].submission_id)

    settled = asyncio.run(asyncio.wait_for(replay(), 20))
    assert receipts[0] == receipts[1]
    if kind == "input":
        assert settled.to_tree()["status"] == "done"
        assert len(wire.calls) == 1
    else:
        assert settled.to_tree()["reason"] == "nothing_to_answer"
        assert wire.calls == []


def test_sync_commit_admits_and_reports_the_callbacks_own_error(tmp_path):
    wire = Wire()
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
    ) as session:
        failure = ValueError("host refused")

        async def failing(tx):
            await sent(tx, request_id="r1")
            raise failure

        with pytest.raises(ValueError) as raised:
            session.commit(failing)
        assert raised.value is failure
        assert texts(session.completed()) == []

        # A blocking product call inside the callback runs on the loop thread.
        async def reentering(tx):
            await tx.submit("x")
            session.submit("inner")

        with pytest.raises(DurableProductError, match="reentrant"):
            session.commit(reentering)

        threads = []

        async def recording(tx):
            threads.append(threading.current_thread().name)
            return await sent(tx, request_id="r1")

        admitted, entry = session.commit(recording)
        assert threads == ["pipy-durable-sync-loop"]
        assert session.commit(lambda tx: tx.submit("other", request_id="r1")) == (
            admitted
        )
        assert session.submit("third", request_id="r1") == admitted
        result = session.resume()
        assert texts(result.completed) == ["hello", "done"]
        with pytest.raises(DurableProductError, match="invalid_request"):
            session.commit(None)
    with pytest.raises(DurableProductError, match="closed"):
        session.commit(lambda tx: None)

    async def reopen():
        async with await open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as product:
            history, _ = await contents(product)
            assert history[entry].to_tree()["kind"] == "app.sent"
            return host_doc(product, "sent")

    assert asyncio.run(reopen()) == {"ids": [admitted.submission_id]}
    assert len(wire.calls) == 1
