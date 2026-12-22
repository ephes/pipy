"""Pi 1.5 admission, run membership and atomic answer settlement."""

import asyncio

import pytest
from generation_support import Wire
from test_initial_submission_identity import contents, create, stores  # noqa: F401

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.records import SubmissionId
from pipy_harness.native.durable.resolution import GENERATION_ADMISSION


def row(product, sid):
    return product._session._owner.storage.submission(SubmissionId(sid)).to_tree()


@pytest.mark.usefixtures("stores")
def test_indexed_winner_and_fresh_idle_admission(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            a, duplicate = await asyncio.gather(
                product.submit("first", request_id="x"),
                product.submit("replacement", request_id="x"),
            )
            assert a == duplicate
            assert row(product, a.submission_id)["status"] == "placed"
            assert len((await contents(product))[1]) == 1
            assert wire.calls == []
            result = await product.resume()
            assert result.completed.messages[0].decode().content.value == "first"
            answer = row(product, a.submission_id)["answer"]
            assert answer in (await contents(product))[0]
            second = await product.submit("second")
            assert second.submission_id != a.submission_id
            assert second.generation_task_id != a.generation_task_id
            assert (await product.resume()).task_id == second.generation_task_id
            assert row(product, second.submission_id)["answer"] != answer
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as reopened:
            assert await reopened.submit("late", request_id="x") == a
            assert (await reopened.resume()).task_id == second.generation_task_id
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_cut_answer_and_submissions(tmp_path, stores, cut):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        reached = []
        product = await create(path, wire)
        a = await product.submit("winner", request_id="key")

        # Place a second input in this run using the private Session transaction.
        # DE19b owns the product boundary that will choose these inputs.
        def join(tx):
            from pipy_harness.native.durable.submissions import RUN

            cid, rid = a.conversation_id, a.generation_task_id
            queued = tx.create_submission(
                {"type": "input", "status": "queued", "conversationId": cid}
            )
            entry = tx.append_entry(
                cid, api.message_entry(api._user_message("also pending"))
            )
            tx.place_submission(queued.id, entry.id, run_id=rid)
            tx.doc(RUN, conversation_id=cid, key=str(rid), seed=None)["inputs"].append(
                queued.id
            )
            return queued.id

        other = await asyncio.to_thread(product._session.commit, join)

        def stop(writes):
            if any(w.to_tree()["type"] == "entry" for w in writes):
                reached.append(True)
                raise RuntimeError("cut answer storage")

        setattr(stores[str(path)], cut + "_commit", stop)
        try:
            with pytest.raises(api.DurableProductError):
                await product.resume()
        finally:
            await product.close()
        assert reached == [True]
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as reopened:
                assert a == await reopened.submit("replacement", request_id="key")
                state = row(reopened, a.submission_id)
                assert state["status"] == ("done" if cut == "after" else "placed")
                entries, generations = await contents(reopened)
                assert len(entries) == (3 if cut == "after" else 2)
                also = row(reopened, other)
                assert (also["status"], also.get("answer")) == (
                    state["status"],
                    state.get("answer"),
                )
                if cut == "after":
                    assert (
                        state["answer"]
                        == generations[0]["state"]["outcome"]["result"]["entryId"]
                    )
                assert stores[str(path)].commits == []
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 20))


def legacy_admission(tx, product, key):
    """Write precisely the pre-DE18b tuple (no submission or run document)."""
    header = product._header()
    cid = header["conversation"]
    message = api._user_message("legacy")
    entry = tx.append_entry(cid, api.message_entry(message))
    generation = tx.create_task(
        GENERATION_ADMISSION,
        api.encode_canonical(
            api.seed(api.decode_canonical(header["template"]), message)
        ),
        ownership={"kind": "conversation"},
        conversation_id=cid,
    )
    draft = tx.doc(api.HEADER)
    draft.update({"initial_entry": entry.id, "initial_generation": generation})
    if key is not None:
        draft["initial_request_id"] = key


async def _handed_over_failure(p, admission, retry, selected):
    """The retry the run was handed to fails: it ends the run; a plain resume
    still needs the retry's explicit selection, and the next input runs."""
    from test_inbox_boundaries import state

    result = await p.resume(selected)
    assert result.inspection.outcome == "faulted"
    seen = await state(p)
    failed = row(p, admission.submission_id)
    assert (failed["status"], failed["reason"]) == ("unanswered", "faulted")
    assert seen["live"]["runFailure"]["taskId"] == retry.new_task_id
    with pytest.raises(api.DurableProductError, match="selection_required"):
        await p.resume()
    assert (await state(p))["latest"] == seen["latest"]
    later = await p.submit("later")
    assert later.generation_task_id > retry.new_task_id


async def _unanswered_legacy(p, admission, old, wire):
    settled = row(p, admission.submission_id)
    if old.startswith("retry"):
        from pipy_harness.native.durable.inspection_read import peek_document
        from pipy_harness.native.durable.submissions import RETRY_RUN, RUN
        from pipy_harness.sdk import DurableRunSelection

        # Opening linked the older retry to the still active initial run and
        # handed the run to it (DE19c, Pi handOver); its answer settles A.
        assert settled["status"] == "placed"
        gen = admission.generation_task_id
        retry = await p.authorize_retry(gen, nonce="a" * 32)

        def docs():
            storage, cid = p._session._owner.storage, p._conversation_id
            return (
                peek_document(storage, RETRY_RUN, cid, key=str(retry.new_task_id)),
                peek_document(storage, RUN, cid, key=str(gen)),
            )

        link, run = await p._read(docs)
        assert link["value"]["runId"] == gen
        assert link["value"]["chain"] == [retry.new_task_id]
        assert run["value"]["taskId"] == retry.new_task_id
        selected = DurableRunSelection(retry.new_task_id, "a" * 32)
        if old == "retry_fails":
            await _handed_over_failure(p, admission, retry, selected)
            return
        wire.failure = False
        result = await p.resume(selected)
        assert result.inspection.outcome == "completed"
        done = row(p, admission.submission_id)
        assert done["status"] == "done"
        _, run = await p._read(docs)
        assert run["value"]["active"] is False
        assert run["value"]["attempts"] == [
            {"taskId": retry.new_task_id, "status": "done", "answer": done["answer"]}
        ]
        return
    # The adoption commit also ends the failed run (DE19d); the transport
    # error faulted the generation.
    assert (settled["status"], settled["reason"]) == ("unanswered", "faulted")
    assert (await p.submit("next")).generation_task_id is not None


async def _unkeyed_keeps_its_single_input(p, wire):
    """An older unkeyed store refuses every ordinary input (DE18a), also
    while its resume executes and after it (DE43c3)."""
    with pytest.raises(api.DurableProductError, match="already_admitted"):
        await p.submit("claim", request_id="key")
    with pytest.raises(api.DurableProductError, match="already_admitted"):
        await p.submit("claim", when_idle="reject")
    # DE43c3: also while its resume executes and after it.
    wire.release.clear()
    running = asyncio.create_task(p.resume())
    try:
        assert await asyncio.to_thread(wire.entered.wait, 5)
        for options in ({}, {"when_idle": "reject"}):
            with pytest.raises(api.DurableProductError, match="already_admitted"):
                await asyncio.wait_for(p.submit("during", **options), 5)
    finally:
        wire.release.set()
    await running
    for options in ({}, {"when_idle": "reject"}):
        with pytest.raises(api.DurableProductError, match="already_admitted"):
            await p.submit("after", **options)


@pytest.mark.usefixtures("stores")
@pytest.mark.parametrize(
    "old",
    ["placed", "done", "failed", "retry", "retry_fails", "ambiguous", "unkeyed"],
)
def test_adopt_only_identified_legacy_seed(tmp_path, old):
    from test_product_session import profile

    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            await asyncio.to_thread(
                p._session.commit,
                lambda tx: legacy_admission(tx, p, None if old == "unkeyed" else "key"),
            )
            if old in ("done", "failed", "retry", "retry_fails"):
                wire.failure = old != "done"
                result = await p.resume()
                if old.startswith("retry"):
                    await p.authorize_retry(result.task_id, nonce="a" * 32)
            if old == "ambiguous":
                await asyncio.to_thread(
                    p._session.commit,
                    lambda tx: tx.append_entry(
                        p._header()["conversation"],
                        api.message_entry(api._user_message("other")),
                    ),
                )

        def reopen():
            return api.open_durable_product_session(
                path, workspace=tmp_path, tools={}, profile=profile(tmp_path, wire)
            )

        if old == "ambiguous":
            with pytest.raises(api.DurableProductError):
                await reopen()
            return
        async with await reopen() as p:
            if old == "unkeyed":
                await _unkeyed_keeps_its_single_input(p, wire)
                return
            a = await p.submit("ignored", request_id="key")
            if old in ("failed", "retry", "retry_fails"):
                await _unanswered_legacy(p, a, old, wire)
                return
            assert row(p, a.submission_id)["status"] == old
            if old == "placed":
                await p.resume()
            assert row(p, a.submission_id)["status"] == "done"
        async with await reopen() as p:
            assert await p.submit("again", request_id="key") == a
        assert len(wire.calls) == 1

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.parametrize("cut", ["before", "after"])
def test_sqlite_writer_death_at_answer(tmp_path, cut):
    import signal
    import sqlite3
    import subprocess
    import sys
    from contextlib import closing
    from pathlib import Path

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
    await product.submit("first", request_id="key")
    def cut(db):
        if db.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 2:
            os.kill(os.getpid(), signal.SIGKILL)
            # Remain inside the hook until the kernel delivers the process signal.
            threading.Event().wait(10)
            raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + sys.argv[3] + "_commit", cut)
    await product.resume()
asyncio.run(run())
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).parent), str(path), cut],
        check=False,
        timeout=15,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    async def exercise():
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as p:
                receipt = await p.submit("again", request_id="key")
                handle = await p.get_submission(receipt.submission_id)
                state = (await handle.status()).to_tree()
                if cut == "after":
                    assert (await handle.wait()).to_tree() == state
                entries, generations = await contents(p)
                assert len(generations) == 1
                if cut == "after":
                    assert (
                        state["answer"]
                        == generations[0]["state"]["outcome"]["result"]["entryId"]
                    )
                    assert set(entries) == {receipt.entry_id, state["answer"]}
                else:
                    assert state["status"] == "placed"
                    assert set(entries) == {receipt.entry_id}

    asyncio.run(exercise())


@pytest.mark.usefixtures("stores")
def test_duplicate_lookup_precedes_policy_in_every_status(tmp_path):
    async def exercise():
        async with await create(tmp_path / "session.sqlite", Wire()) as p:
            await p.submit("busy")

            def setup(tx):
                cid = p._header()["conversation"]
                return [
                    tx.create_submission(
                        {
                            "conversationId": cid,
                            "type": kind,
                            "status": status,
                            "requestId": key,
                            **({"reason": "aborted"} if status == "unanswered" else {}),
                        }
                    ).id
                    for kind, status, key in [
                        ("write", "queued", "conflict"),
                        ("input", "queued", "queued"),
                        ("input", "unanswered", "aborted"),
                    ]
                ]

            _, queued, aborted = await asyncio.to_thread(p._session.commit, setup)
            with pytest.raises(api.DurableProductError, match="conflict"):
                await p.submit("different type", request_id="conflict")
            for key, sid in [("queued", queued), ("aborted", aborted)]:
                receipt = await p.submit("ignored", request_id=key)
                assert receipt.submission_id == sid and receipt.entry_id is None

    asyncio.run(exercise())


def test_pending_key_still_joins_when_resume_queues(tmp_path, stores):  # noqa: F811
    import threading

    async def exercise():
        path = tmp_path / "session.sqlite"
        async with await create(path, Wire()) as p:
            entered, release = threading.Event(), threading.Event()

            def hold(_writes):
                entered.set()
                assert release.wait(5)

            storage = stores[str(path)]
            storage.before_commit = hold
            first = asyncio.create_task(p.submit("winner", request_id="same"))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                running = asyncio.create_task(p.resume())
                await asyncio.sleep(0)
                second = asyncio.create_task(p.submit("duplicate", request_id="same"))
                await asyncio.sleep(0)
                assert not second.done()
            finally:
                storage.before_commit = None
                release.set()
            assert await first == await second
            assert (await running).inspection.outcome == "completed"

    asyncio.run(asyncio.wait_for(exercise(), 15))
