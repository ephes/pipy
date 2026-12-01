"""DE18d: admission inside the caller's commit, whenIdle and continue (Pi 1.5).

Pi durable v1.5.0 (f9a26365): ``harness-submit-in-commit.test.ts`` and
``harness-continue.test.ts``. Native progress still needs an explicit
``resume()``; Pi's admission asks for progress itself.
"""

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from generation_support import Wire
from test_initial_submission_identity import contents, create, stores  # noqa: F401
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.documents import define_doc
from pipy_harness.native.durable.inbox import INBOX
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.records import SubmissionId
from pipy_harness.native.durable.submissions import LIVE, RUN, ForeignTransaction
from pipy_harness.native.durable.tx import ReadAfterWrite
from pipy_harness.sdk import DurableProductError

# A host's own conversation document (Pi test ``Sent``).
SENT: Any = define_doc(
    "test.sent",
    1,
    "conversation",
    lambda: {"ids": []},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)


def row(product, sid):
    return product._session._owner.storage.submission(SubmissionId(sid)).to_tree()


def live(product):
    storage = product._session._owner.storage
    saved = peek_document(storage, LIVE, product._conversation_id)
    return {} if saved is None else saved["value"]


def run_doc(product, generation):
    storage = product._session._owner.storage
    return peek_document(storage, RUN, product._conversation_id, key=str(generation))[
        "value"
    ]


def commits(stores, path):  # noqa: F811
    return len(stores[str(path)].commits)


def keep(product, text):
    """Leave a queued input behind an ended run, as afterFailedRun keep does."""

    def change(tx):
        cid = product._conversation_id
        queued = tx.create_submission(
            {"conversationId": cid, "type": "input", "status": "queued"}
        )
        tx.doc(INBOX, conversation_id=cid)["items"].append(
            {"id": queued.id, "mode": "followUp", "content": text}
        )
        return queued.id

    return asyncio.to_thread(product._session.commit, change)


def request_messages(wire, index):
    return wire.calls[index][1]["body"]["messages"]


@pytest.mark.usefixtures("stores")
def test_admits_with_host_writes_in_one_commit(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            cid = product._conversation_id
            before = commits(stores, path)

            async def host(tx):
                # The host's own document write may come before the admission.
                sent = await tx.doc(SENT, conversation_id=cid)
                admitted = await product._submit_in_commit(tx, "hello", request_id="r1")
                sent["ids"].append(admitted.submission_id)
                # The host's own table write comes after it.
                await tx.append_entry(
                    cid, {"kind": "app.sent", "data": admitted.submission_id}
                )
                return admitted

            admitted = await product._session.acommit(host)
            assert commits(stores, path) == before + 1
            writes = stores[str(path)].commits[-1]
            kinds = [w.to_tree()["type"] for w in writes]
            assert "submission" in kinds and "task" in kinds
            history, generations = await contents(product)
            assert [history[i].to_tree()["kind"] for i in sorted(history)] == [
                "pi.user",
                "app.sent",
            ]
            assert [g["id"] for g in generations] == [admitted.generation_task_id]
            assert row(product, admitted.submission_id)["status"] == "placed"
            assert run_doc(product, admitted.generation_task_id)["inputs"] == [
                admitted.submission_id
            ]
            assert peek_document(product._session._owner.storage, SENT, cid)[
                "value"
            ] == {"ids": [admitted.submission_id]}
            # Zero provider calls until resume; the deduplicated key writes nothing.
            assert wire.calls == []
            again = await product._session.acommit(
                lambda tx: product._submit_in_commit(tx, "other", request_id="r1")
            )
            assert again == admitted
            assert commits(stores, path) == before + 1
            assert await product.submit("third", request_id="r1") == admitted
            result = await product.resume()
            assert result.completed.messages[0].decode().content.value == "hello"
            assert row(product, admitted.submission_id)["status"] == "done"
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_throwing_callback_leaves_no_entry_run_or_binding(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)
            header = product._header()

            async def host(tx):
                await product._submit_in_commit(tx, "hi", request_id="r1")
                raise RuntimeError("host check failed")

            with pytest.raises(RuntimeError, match="host check failed"):
                await product._session.acommit(host)
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])
            assert product._header() == header
            assert (
                await product._session.acommit(
                    lambda tx: tx.submission_by_request(product._conversation_id, "r1")
                )
                is None
            )
            # The key stays free for a later admission.
            fresh = await product.submit("later", request_id="r1")
            assert fresh.entry_id is not None
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_rejections_precede_every_write(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        other_path = tmp_path / "other.sqlite"
        async with (
            await create(path, wire) as product,
            await create(other_path, wire) as other,
        ):
            cid = product._conversation_id
            before = commits(stores, path)

            # A transaction of another Session, a wrapped one and a plain object.
            with pytest.raises(ForeignTransaction):
                await other._session.acommit(
                    lambda tx: product._submit_in_commit(tx, "hi")
                )

            class Wrapped:
                def __init__(self, tx):
                    self._core = tx._core

            with pytest.raises(ForeignTransaction):
                await product._session.acommit(
                    lambda tx: product._submit_in_commit(Wrapped(tx), "hi")
                )
            with pytest.raises(ForeignTransaction):
                await product._session.acommit(
                    lambda tx: product._submit_in_commit(object(), "hi")
                )
            # A synchronous transaction is not the admission's commit either.
            with pytest.raises(ForeignTransaction):
                await asyncio.to_thread(
                    product._session.commit,
                    lambda tx: asyncio.run(product._submit_in_commit(tx, "hi")),
                )

            # After the commit's first table write, on every path (also no key).
            async def late(tx):
                await tx.append_entry(cid, {"kind": "app.note"})
                await product._submit_in_commit(tx, "hi")

            with pytest.raises(ReadAfterWrite):
                await product._session.acommit(late)

            async def twice(tx):
                await product._submit_in_commit(tx, "one")
                await product._submit_in_commit(tx, "two")

            with pytest.raises(ReadAfterWrite):
                await product._session.acommit(twice)

            async def continued_late(tx):
                await tx.append_entry(cid, {"kind": "app.note"})
                await product._submit_in_commit(tx, kind="continue")

            with pytest.raises(ReadAfterWrite):
                await product._session.acommit(continued_late)

            # whenIdle reject: the callback may catch the rejection; nothing commits.
            async def idle(tx):
                try:
                    await product._submit_in_commit(tx, "hi", when_idle="reject")
                except DurableProductError as error:
                    return error.code
                return "admitted"

            assert await product._session.acommit(idle) == "idle"
            with pytest.raises(DurableProductError, match="idle"):
                await product.submit("hi", when_idle="reject")
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])
            assert "latest_generation" not in product._header()

            # A busy continue rejects in the commit and through the product.
            first = await product.submit("work", request_id="r1")
            busy = commits(stores, path)
            with pytest.raises(DurableProductError, match="busy"):
                await product._session.acommit(
                    lambda tx: product._submit_in_commit(tx, kind="continue")
                )
            with pytest.raises(DurableProductError, match="busy"):
                await product.submit_continue()
            # Deduplication runs before the idle and busy checks.
            assert (
                await product._session.acommit(
                    lambda tx: product._submit_in_commit(
                        tx, "work", request_id="r1", when_idle="reject"
                    )
                )
                == first
            )
            with pytest.raises(DurableProductError, match="conflict"):
                await product.submit_continue(request_id="r1")
            assert commits(stores, path) == busy
            assert len((await contents(product))[1]) == 1
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_continue_in_an_empty_context_ends_nothing_to_answer(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            empty = await product.submit_continue(request_id="c1")
            assert empty.entry_id is None
            record = row(product, empty.submission_id)
            assert (record["type"], record["status"]) == ("continue", "placed")
            assert record["runId"] == empty.generation_task_id
            assert "entry" not in record
            assert await product.submit_continue(request_id="c1") == empty
            result = await product.resume()
            assert result.task_id == empty.generation_task_id
            assert result.status == "terminal"
            settled = await product.wait_submission(empty.submission_id)
            assert settled.to_tree()["status"] == "unanswered"
            assert settled.to_tree()["reason"] == "nothing_to_answer"
            assert live(product)["runFailure"]["reason"] == "nothing_to_answer"
            assert live(product)["runFailure"]["inputs"] == [empty.submission_id]
            assert wire.calls == []
            history, generations = await contents(product)
            assert history == {}
            outcome = generations[0]["state"]["outcome"]
            assert outcome["status"] == "failed"
            assert outcome["error"]["detail"] == {"reason": "nothing_to_answer"}

            # An input still starts a run, which clears the failure.
            answered = await product.submit("hi")
            assert "runFailure" not in live(product)
            result = await product.resume()
            assert result.task_id == answered.generation_task_id
            assert len(wire.calls) == 1
            # A context ending in an answer has nothing to continue.
            after = await product.submit_continue()
            await product.resume()
            settled = await product.wait_submission(after.submission_id)
            assert settled.to_tree()["reason"] == "nothing_to_answer"
            assert len(wire.calls) == 1
            assert len((await contents(product))[0]) == 2

        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            assert await reopened.submit_continue(request_id="c1") == empty
            record = row(reopened, after.submission_id)
            assert record["status"] == "unanswered"

    asyncio.run(asyncio.wait_for(exercise(), 25))


@pytest.mark.usefixtures("stores")
def test_continue_places_kept_items_first_and_they_join_its_run(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            await product.submit("first")
            await product.resume()
            second = await keep(product, "second")
            third = await keep(product, "third")
            resumed = await product.submit_continue()
            run = run_doc(product, resumed.generation_task_id)
            # One-at-a-time follow-ups: the first kept item joins, the next stays.
            assert run["inputs"] == [second, resumed.submission_id]
            assert row(product, second)["status"] == "placed"
            assert row(product, second)["runId"] == resumed.generation_task_id
            assert row(product, third)["status"] == "queued"
            assert run["first"] == row(product, second)["entry"]
            history, _ = await contents(product)
            # No user entry of the continue's own.
            assert [history[i].to_tree()["kind"] for i in sorted(history)] == [
                "pi.user",
                "pi.assistant",
                "pi.user",
            ]
            # The answer settles both; the final boundary then starts "third".
            await product.resume()
            done = row(product, resumed.submission_id)
            assert done["status"] == "done"
            assert row(product, second)["answer"] == done["answer"]
            messages = request_messages(wire, 1)
            assert [m["role"] for m in messages][-1] == "user"
            assert "second" in json.dumps(messages[-1])
            assert row(product, third)["status"] == "done"
            assert len(wire.calls) == 3

    asyncio.run(asyncio.wait_for(exercise(), 25))


@pytest.mark.parametrize("kind", ["input", "continue"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_cut_outer_commit_and_repeat_the_key(tmp_path, stores, cut, kind):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        reached = []
        product = await create(path, wire)
        cid = product._conversation_id

        async def host(tx):
            admitted = await product._submit_in_commit(
                tx, "first" if kind == "input" else None, kind=kind, request_id="k"
            )
            await tx.append_entry(cid, {"kind": "app.sent"})
            return admitted

        def stop(_writes):
            reached.append(cut)
            raise RuntimeError("cut the outer commit")

        setattr(stores[str(path)], cut + "_commit", stop)
        try:
            with pytest.raises(Exception, match="cut the outer commit"):
                await product._session.acommit(host)
        finally:
            await product.close()
        assert reached == [cut]
        receipts = []
        for attempt in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as reopened:
                receipts.append(
                    await reopened._session.acommit(
                        lambda tx, reopened=reopened: reopened._submit_in_commit(
                            tx,
                            "replacement" if kind == "input" else None,
                            kind=kind,
                            request_id="k",
                        )
                    )
                )
                assert commits(stores, path) == (cut == "before" and attempt == 0)
                history, generations = await contents(reopened)
                kinds = [e.to_tree()["kind"] for e in history.values()]
                expected = [] if kind == "continue" else ["pi.user"]
                assert sorted(kinds) == sorted(
                    expected + (["app.sent"] if cut == "after" else [])
                )
                assert [g["id"] for g in generations] == [
                    receipts[-1].generation_task_id
                ]
                record = row(reopened, receipts[-1].submission_id)
                assert (record["type"], record["status"]) == (kind, "placed")
        assert receipts[0] == receipts[1]
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 20))


PROGRAM = """
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_initial_submission_identity import create
from pipy_harness.native.durable import sqlite
async def run():
    product = await create(Path(sys.argv[2]), Wire())
    kind = sys.argv[4]
    def stop(db):
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, '_' + sys.argv[3] + '_commit', stop)
    async def host(tx):
        admitted = await product._submit_in_commit(
            tx, 'first' if kind == 'input' else None, kind=kind, request_id='k'
        )
        await tx.append_entry(product._conversation_id, {'kind': 'app.sent'})
        return admitted
    await product._session.acommit(host)
asyncio.run(run())
"""


@pytest.mark.parametrize("kind", ["input", "continue"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_the_outer_commit(tmp_path, cut, kind):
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
        ],
        timeout=20,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        stored = int(cut == "after")
        assert db.execute("SELECT count(*) FROM tasks").fetchone() == (stored,)
        assert db.execute("SELECT count(*) FROM submissions").fetchone() == (stored,)
        entries = stored * (2 if kind == "input" else 1)
        assert db.execute("SELECT count(*) FROM entries").fetchone() == (entries,)

    async def replay():
        wire = Wire()
        receipts = []
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
            ) as product:
                receipts.append(
                    await product._session.acommit(
                        lambda tx, product=product: product._submit_in_commit(
                            tx,
                            "retried" if kind == "input" else None,
                            kind=kind,
                            request_id="k",
                        )
                    )
                )
                _, generations = await contents(product)
                assert [g["id"] for g in generations] == [
                    receipts[-1].generation_task_id
                ]
        assert receipts[0] == receipts[1]
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            await product.resume()
            settled = await product.wait_submission(receipts[0].submission_id)
            if kind == "input":
                assert settled.to_tree()["status"] == "done"
                assert len(wire.calls) == 1
            else:
                assert settled.to_tree()["reason"] == "nothing_to_answer"
                assert wire.calls == []

    asyncio.run(asyncio.wait_for(replay(), 20))


@pytest.mark.usefixtures("stores")
def test_concurrent_admissions_in_one_commit_are_refused(tmp_path, stores):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)

            async def both(tx):
                await asyncio.gather(
                    product._submit_in_commit(tx, "one"),
                    product._submit_in_commit(tx, "two"),
                )

            with pytest.raises(ReadAfterWrite):
                await product._session.acommit(both)
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])

            # A deduplicated admission writes nothing; another may follow it.
            first = await product.submit("first", request_id="k")
            await product.resume()

            async def sequential(tx):
                again = await product._submit_in_commit(tx, "x", request_id="k")
                fresh = await product._submit_in_commit(tx, "second")
                return again, fresh

            again, fresh = await product._session.acommit(sequential)
            assert again == first and fresh.submission_id != first.submission_id

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_kept_input_leads_a_continue_run_before_any_input(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            empty = await product.submit_continue()
            await product.resume()
            kept = await keep(product, "kept")
            resumed = await product.submit_continue()
            assert run_doc(product, resumed.generation_task_id)["inputs"] == [
                kept,
                resumed.submission_id,
            ]
            assert product._header()["initial_generation"] is None
            await product.resume()
            assert row(product, resumed.submission_id)["status"] == "done"
            assert (
                row(product, kept)["answer"]
                == row(product, resumed.submission_id)["answer"]
            )
            assert row(product, empty.submission_id)["status"] == "unanswered"
            later = await product.submit("later")
            assert product._header()["initial_generation"] == (later.generation_task_id)
            await product.resume()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            assert row(reopened, later.submission_id)["status"] == "done"
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(exercise(), 25))


@pytest.mark.usefixtures("stores")
def test_steer_placed_after_a_continue_keeps_the_run_readable(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            cid = product._conversation_id
            await product.submit("first")
            await product.resume()

            def host_user(tx):
                # An answerable context without an input (a host's own entry).
                tx.append_entry(cid, api.message_entry(api._user_message("host")))

            await asyncio.to_thread(product._session.commit, host_user)
            resumed = await product.submit_continue()
            rid = resumed.generation_task_id

            def steer(tx):
                # What a postTools boundary writes for a selected steer.
                queued = tx.create_submission(
                    {"conversationId": cid, "type": "input", "status": "queued"}
                )
                entry = tx.append_entry(
                    cid, api.message_entry(api._user_message("steered"))
                )
                tx.place_submission(queued.id, entry.id, run_id=rid)
                tx.doc(RUN, conversation_id=cid, key=str(rid), seed=None)[
                    "inputs"
                ].append(queued.id)
                return queued.id

            steered = await asyncio.to_thread(product._session.commit, steer)
            product._header()
            from pipy_harness.native.durable.product_binding import owns_round

            assert owns_round(product._session._owner.storage, product._header(), rid)
            await product.resume()
            done = row(product, resumed.submission_id)
            assert done["status"] == "done"
            assert row(product, steered)["answer"] == done["answer"]
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            assert reopened._header()["latest_generation"] == rid
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(exercise(), 25))


def test_tool_session_admits_its_first_input_after_a_continue(tmp_path):
    from test_product_session import tools
    from tool_support import CountedWire

    async def exercise():
        wire = CountedWire(tmp_path)
        async with await api.create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=tools(tmp_path),
        ) as product:
            empty = await product.submit_continue()
            await product.resume()
            assert row(product, empty.submission_id)["reason"] == "nothing_to_answer"
            first = await product.submit("input")
            assert first.entry_id is not None
            await product.resume()
            calls = len(wire.calls)
            # Since DE19c a tool session admits its next input with its own
            # run; an idle continue after its answer has nothing to answer.
            second = await product.submit("second")
            assert second.entry_id is not None
            assert second.generation_task_id != first.generation_task_id
            await product.resume()
            assert len(wire.calls) == calls + 1
            after = await product.submit_continue()
            await product.resume()
            assert row(product, after.submission_id)["reason"] == "nothing_to_answer"
            assert len(wire.calls) == calls + 1

    asyncio.run(asyncio.wait_for(exercise(), 25))


@pytest.mark.usefixtures("stores")
def test_committed_key_resolves_through_submit_during_resume(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            admitted = await product._session.acommit(
                lambda tx: product._submit_in_commit(tx, "hi", request_id="k")
            )
            wire.release.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.entered.wait, 5)
                assert await product.submit("again", request_id="k") == admitted
            finally:
                wire.release.set()
            await running

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_pending_idle_rejection_is_not_shared_with_a_default_submit(tmp_path):
    async def exercise():
        wire = Wire()
        async with await create(tmp_path / "session.sqlite", wire) as product:
            pending = asyncio.create_task(
                product.submit("a", request_id="k", when_idle="reject")
            )
            while product._submission_inflight is None:
                await asyncio.sleep(0)
            other = await asyncio.gather(
                product.submit("a", request_id="k"), return_exceptions=True
            )
            with pytest.raises(DurableProductError, match="idle"):
                await pending
            # The default call is admitted or refused as concurrent, never idle.
            admitted = await product.submit("a", request_id="k")
            assert admitted.entry_id is not None
            if isinstance(other[0], DurableProductError):
                assert other[0].code == "busy"
            else:
                assert other[0] == admitted

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_same_key_race_keeps_the_first_content_and_none_is_invalid(tmp_path):
    async def exercise():
        wire = Wire()
        async with await create(tmp_path / "session.sqlite", wire) as product:
            with pytest.raises(DurableProductError, match="invalid_request"):
                await product.submit(None)
            await product.submit_continue()
            await product.resume()
            first, second = await asyncio.gather(
                product.submit("winner", request_id="k"),
                product.submit("loser", request_id="k"),
            )
            assert first == second
            history, _ = await contents(product)
            entry = history[first.entry_id].to_tree()
            message = api.decode_canonical(entry["model"][0])
            assert message.content.value == "winner"
            assert len(history) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
def test_admission_failing_after_a_write_refuses_the_commit(
    tmp_path,
    stores,  # noqa: F811
    monkeypatch,
    failure,
):
    from pipy_harness.native.durable.tx import AdmissionInterrupted

    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)

            async def broken(*_args, **_kwargs):
                raise failure()

            async def host(tx):
                with monkeypatch.context() as patch:
                    # After the entry and generation are staged.
                    patch.setattr(api, "open_run", broken)
                    try:
                        await product._submit_in_commit(tx, "hi")
                    except failure:
                        pass
                return "caught"

            with pytest.raises(AdmissionInterrupted):
                await product._session.acommit(host)
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])
            assert (await product.submit("hi")).entry_id is not None

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_unkeyed_legacy_store_admits_a_continue_once_idle(tmp_path):
    from test_submission_admission import legacy_admission

    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            await asyncio.to_thread(
                product._session.commit,
                lambda tx: legacy_admission(tx, product, None),
            )
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}, profile=profile(tmp_path, wire)
        ) as product:
            with pytest.raises(DurableProductError, match="busy"):
                await product.submit_continue()
            await product.resume()
            with pytest.raises(DurableProductError, match="already_admitted"):
                await product.submit("second")
            resumed = await product.submit_continue()
            await product.resume()
            settled = row(product, resumed.submission_id)
            assert settled["reason"] == "nothing_to_answer"
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))


def test_commit_settling_before_its_admission_is_refused(
    tmp_path,
    stores,  # noqa: F811
    monkeypatch,
):
    """A callback that returns while its admission runs cannot commit part of it."""
    from pipy_harness.native.durable.tx import AdmissionPending

    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            before = commits(stores, path)
            gate = asyncio.Event()
            original = product._admission

            async def held(*args, **kwargs):
                # Admitting, with no table operation pending.
                await gate.wait()
                return await original(*args, **kwargs)

            monkeypatch.setattr(product, "_admission", held)
            started = []

            async def host(tx):
                started.append(asyncio.create_task(product._submit_in_commit(tx, "hi")))
                for _ in range(5):
                    await asyncio.sleep(0)
                return "returned"

            with pytest.raises(AdmissionPending):
                await product._session.acommit(host)
            gate.set()
            with pytest.raises(Exception):  # noqa: B017 - the transaction settled
                await started[0]
            monkeypatch.undo()
            assert commits(stores, path) == before
            assert await contents(product) == ({}, [])
            assert (await product.submit("hi")).entry_id is not None

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_in_commit_admission_is_busy_while_a_resume_is_active(tmp_path, monkeypatch):
    """Even after its run settled, an active resume would run a new input."""

    async def exercise():
        wire = Wire()
        async with await create(tmp_path / "session.sqlite", wire) as product:
            await product.submit("first", request_id="r1")
            await product.resume()
            gate = asyncio.Event()
            original = product._run

            async def finishing(selection):
                await gate.wait()
                return await original(selection)

            monkeypatch.setattr(product, "_run", finishing)
            settled = product._current
            running = asyncio.create_task(product.resume())
            try:
                while product._current is settled:
                    await asyncio.sleep(0)
                for kind, code in (
                    ("input", "already_admitted"),
                    ("continue", "busy"),
                ):
                    content = "next" if kind == "input" else None
                    with pytest.raises(DurableProductError, match=code):
                        await product._session.acommit(
                            lambda tx, content=content, kind=kind: (
                                product._submit_in_commit(tx, content, kind=kind)
                            )
                        )
                # A committed key still replays before the refusal.
                replayed = await product._session.acommit(
                    lambda tx: product._submit_in_commit(tx, "other", request_id="r1")
                )
                assert replayed.entry_id is not None
            finally:
                gate.set()
            await running
            monkeypatch.undo()
            history, generations = await contents(product)
            assert len(history) == 2 and len(generations) == 1
            assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))


@pytest.mark.usefixtures("stores")
def test_keyed_submit_takes_the_control_before_a_later_resume(tmp_path):
    async def exercise():
        wire = Wire()
        async with await create(tmp_path / "session.sqlite", wire) as product:
            submitted = asyncio.create_task(product.submit("hi", request_id="k"))
            resumed = asyncio.create_task(product.resume())
            admitted, result = await asyncio.gather(submitted, resumed)
            assert admitted.entry_id is not None
            assert result.task_id == admitted.generation_task_id
            assert row(product, admitted.submission_id)["status"] == "done"
            assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))
