"""Private DE19a inbox, Pi v1.5.0 ordered placement and withdrawal."""

import asyncio

import pytest
from generation_support import Wire
from test_initial_submission_identity import contents, create, stores  # noqa: F401

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable import inbox
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.storage import SubmissionQuery


async def submit(p, mode, payload, key=None):
    def admit(tx):
        return inbox.admit(tx, p._conversation_id, mode, payload, request_id=key).id

    return await asyncio.to_thread(p._session.commit, admit)


async def withdraw(p, sid):
    return await asyncio.to_thread(
        p._session.commit, lambda tx: inbox.withdraw(tx, p._conversation_id, sid)
    )


async def snapshot(p):
    def read():
        storage = p._session._owner.storage
        saved = peek_document(storage, inbox.INBOX, p._conversation_id)
        rows = storage.scan_submissions(
            SubmissionQuery({"conversationId": p._conversation_id}), 100
        ).items
        return (
            [] if saved is None else saved["value"]["items"],
            {r.id: r.to_tree() for r in rows},
        )

    return await p._read(read)


@pytest.mark.usefixtures("stores")
def test_racing_duplicate_and_middle_withdrawal(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            initial = await p.submit("initial")
            assert await withdraw(p, initial.submission_id) == "already_placed"
            x, y = await asyncio.gather(
                submit(p, "followUp", "A", "k"), submit(p, "steer", "duplicate A", "k")
            )
            assert x == y
            items, _ = await snapshot(p)
            assert len(items) == 1 and items[0]["id"] == x
            mid = await submit(p, "steer", "middle", "mid")
            end, duplicate, removed = await asyncio.gather(
                submit(p, "followUp", "B", "b"),
                submit(p, "followUp", "late A", "k"),
                withdraw(p, mid),
            )
            assert duplicate == x and removed == "aborted"
            assert await withdraw(p, mid) == "settled"
            assert await submit(p, "steer", "late middle", "mid") == mid
            with pytest.raises(api.DurableProductError, match="conflict"):
                await submit(p, "write", {"kind": "note"}, "k")
            expected = [items[0], {"id": end, "mode": "followUp", "content": "B"}]
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as p:
                items, rows = await snapshot(p)
                assert items == expected
                assert [
                    sid for sid, row in rows.items() if row["status"] == "queued"
                ] == [x, end]
                assert rows[mid]["reason"] == "aborted"
                assert len((await contents(p))[1]) == 1
        assert wire.calls == []

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.usefixtures("stores")
def test_display_only_reset_and_stale_head(tmp_path):
    async def exercise():
        async with await create(tmp_path / "session.sqlite", Wire()) as p:
            await p.submit("first")
            immediate = await submit(p, "write", {"kind": "note"})
            assert (await p.submission_status(immediate)).to_tree()["status"] == "done"
            reset = await submit(p, "write", {"kind": "reset", "head": "self"})
            queued = await submit(p, "write", {"kind": "note", "data": {"v": 1}})
            items, _ = await snapshot(p)
            assert [i["id"] for i in items] == [reset, queued]
            assert await withdraw(p, reset) == await withdraw(p, queued) == "aborted"
        # Exercise idle writes separately; the private write path precedes
        # product projection of application entries in DE19b.
        async with await create(tmp_path / "idle.sqlite", Wire()) as p:
            initial = await p.submit("first")
            await p.resume()
            fresh = await submit(p, "write", {"kind": "reset", "head": "self"})
            assert (await p.submission_status(fresh)).to_tree()["status"] == "done"
            stale = await submit(p, "write", {"kind": "note", "head": initial.entry_id})
            row = (await p.submission_status(stale)).to_tree()
            assert row["reason"] == "stale" and "entry" not in row
            assert await withdraw(p, fresh) == "settled"

    asyncio.run(asyncio.wait_for(exercise(), 15))


@pytest.mark.parametrize("cut", ["before", "after"])
@pytest.mark.parametrize("action", ["enqueue", "withdraw"])
def test_cut_inbox_and_row_together(tmp_path, stores, action, cut):  # noqa: F811
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as p:
            await p.submit("first")
            keep = await submit(p, "steer", "keep", "keep")
            if action == "withdraw":
                sid = await submit(p, "followUp", "A", "a")
            storage = stores[str(path)]
            targets = []

            def stop(writes):
                for w in writes:
                    value = w.to_tree()
                    if value["type"] == "submission":
                        targets.append(value["value"]["id"])
                        raise RuntimeError("cut inbox")

            storage.cut_writes(cut, stop)
            with pytest.raises(Exception):
                if action == "withdraw":
                    await withdraw(p, sid)
                else:
                    await submit(p, "followUp", "A", "a")
        assert len(targets) == 1
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as reopened:
                items, rows = await snapshot(reopened)
                queued = [i["id"] for i in items]
                assert queued == [i for i, r in rows.items() if r["status"] == "queued"]
                assert queued == (
                    [keep, targets[0]]
                    if (action == "enqueue") == (cut == "after")
                    else [keep]
                )
                if action == "withdraw" and cut == "after":
                    assert rows[sid]["reason"] == "aborted"
                if action == "enqueue" and cut == "before":
                    assert targets[0] not in rows
                assert len((await contents(reopened))[1]) == 1
                assert not stores[str(path)].commits
        assert not wire.calls

    asyncio.run(asyncio.wait_for(exercise(), 15))


def test_one_positional_removal_and_no_writes_on_duplicate(tmp_path, stores):  # noqa: F811
    async def exercise():
        path = tmp_path / "session.sqlite"
        async with await create(path, Wire()) as p:
            await p.submit("first")
            ids = [await submit(p, "steer", text, text) for text in ["x", "y", "z"]]
            storage = stores[str(path)]
            before = len(storage.commits), len(storage.mints)
            assert await submit(p, "followUp", "replacement", "y") == ids[1]
            assert before == (len(storage.commits), len(storage.mints))
            assert await withdraw(p, ids[1]) == "aborted"
            writes = [w.to_tree() for w in storage.commits[-1]]
            ops = [
                w["content"]["ops"] for w in writes if w["type"] == "document.change"
            ]
            assert ops == [[["p", ["items"], 1, 1, []]]]
            assert [r["id"] for r in (await snapshot(p))[0]] == [ids[0], ids[2]]

    asyncio.run(exercise())


@pytest.mark.parametrize("cut", ["before", "after"])
@pytest.mark.parametrize("action", ["enqueue", "withdraw"])
def test_sqlite_writer_death_at_inbox_commit(tmp_path, cut, action):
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
from test_submission_inbox import submit, withdraw
from pipy_harness.native.durable import sqlite
async def run():
    wire = Wire()
    product = await create(Path(sys.argv[2]), wire)
    await product.submit("first")
    await submit(product, "steer", "keep", "keep")
    if sys.argv[4] == "withdraw":
        sid = await submit(product, "followUp", "new", "new")
    def stop(db):
        assert not wire.calls
        os.kill(os.getpid(), signal.SIGKILL)
        # Remain inside the hook until the kernel delivers the process signal.
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
    if sys.argv[4] == "withdraw":
        await withdraw(product, sid)
    else:
        await submit(product, "followUp", "new", "new")
asyncio.run(run())
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            program,
            str(Path(__file__).parent),
            str(path),
            cut,
            action,
        ],
        check=False,
        timeout=15,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    async def exercise():
        previous = None
        for _ in range(2):
            async with await api.open_durable_product_session(
                path, workspace=tmp_path, tools={}
            ) as p:
                items, rows = await snapshot(p)
                assert [it["content"] for it in items] == (
                    ["keep", "new"]
                    if (action == "enqueue") == (cut == "after")
                    else ["keep"]
                )
                assert [it["id"] for it in items] == [
                    sid for sid, r in rows.items() if r["status"] == "queued"
                ]
                new = [r for r in rows.values() if r.get("requestId") == "new"]
                if action == "withdraw" and cut == "after":
                    assert len(new) == 1 and new[0]["reason"] == "aborted"
                if action == "enqueue" and cut == "before":
                    assert not new
                assert len((await contents(p))[1]) == 1
                if previous is not None:
                    assert previous == (items, rows)
                previous = items, rows

    asyncio.run(exercise())


@pytest.mark.usefixtures("stores")
def test_queued_input_keeps_application_entry_across_reopen(tmp_path):
    async def exercise():
        path = tmp_path / "session.sqlite"
        async with await create(path, Wire()) as p:
            await p.submit("first")

            def queue(tx):
                return inbox.admit(
                    tx,
                    p._conversation_id,
                    "steer",
                    "hi",
                    input_entry={
                        "kind": "chat.mention",
                        "data": {"author": "Ann"},
                        "head": "self",
                        "model": [],
                    },
                ).id

            sid = await asyncio.to_thread(p._session.commit, queue)
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, tools={}
        ) as p:
            assert (await snapshot(p))[0] == [
                {
                    "id": sid,
                    "mode": "steer",
                    "content": "hi",
                    "entry": {"kind": "chat.mention", "data": {"author": "Ann"}},
                }
            ]
            assert await withdraw(p, sid) == "aborted"

    asyncio.run(exercise())


@pytest.mark.usefixtures("stores")
def test_final_boundary_places_queued_write_before_later_idle_write(tmp_path):
    async def exercise():
        async with await create(tmp_path / "session.sqlite", Wire()) as p:
            await p.submit("first")
            early = await submit(p, "write", {"kind": "early", "model": []})
            assert [i["id"] for i in (await snapshot(p))[0]] == [early]
            await p.resume()
            # DE19b: the answer's final boundary placed the queued write.
            late = await submit(p, "write", {"kind": "late", "edits": []})
            note = await submit(p, "write", {"kind": "note"})
            items, rows = await snapshot(p)
            assert items == []
            assert all(rows[sid]["status"] == "done" for sid in (early, late, note))
            assert rows[early]["entry"] < rows[late]["entry"] < rows[note]["entry"]
            with pytest.raises(api.DurableProductError, match="not_supported"):
                await submit(
                    p,
                    "write",
                    {"kind": "edit", "edits": [{"target": 1, "action": "omit"}]},
                )

    asyncio.run(exercise())
