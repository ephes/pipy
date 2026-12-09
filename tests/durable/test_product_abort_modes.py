"""DE43c4: ``abort`` through ``pipy durable rpc`` and SIGKILL around its commit.

RPC answers ``abort`` once the run's cleanup has retired, after the events
it committed; ``abort_retry`` and the settings keep refusing
``incompatible`` (``test_durable_rpc.py``). The cuts (SQLite, the hook
blocks after the kill) fall on both sides of the abort's one commit, which
marks the run and withdraws the queued input, through RPC and the sync SDK:
before it the next process finishes the run and its follow-up, after it the
next process ends the run ``aborted`` without a provider request.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from generation_support import Wire
from test_durable_rpc import Client, TextWire, profile
from test_inbox_boundaries import state
from test_sync_product_session import texts

from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import (
    create_durable_product_session,
    create_durable_sync_session,
    open_durable_product_session,
)


def test_rpc_abort_while_running_and_idle(tmp_path):
    wire = TextWire()
    wire.release.clear()
    marked = threading.Event()
    rpc = Client(tmp_path, wire)
    original = sqlite._after_commit

    def observe(db):
        original(db)
        if db.execute("SELECT COUNT(*) FROM tasks WHERE abort_requested=1").fetchone()[
            0
        ]:
            marked.set()

    sqlite._after_commit = observe
    try:
        rpc.send({"id": "idle", "type": "abort"})
        assert rpc.response("idle") == {
            "id": "idle",
            "type": "response",
            "command": "abort",
            "success": True,
        }
        rpc.send({"id": "a", "type": "prompt", "message": "ROOT"})
        assert rpc.response("a")["success"] is True
        assert wire.entered.wait(10)
        rpc.send({"id": "b", "type": "prompt", "message": "second"})
        assert rpc.response("b")["data"] == {"disposition": "queued"}
        rpc.send({"id": "x", "type": "abort"})
        assert marked.wait(10)
        wire.release.set()
        written = rpc.until(lambda r: r.get("id") == "x")
        assert written[-1] == {
            "id": "x",
            "type": "response",
            "command": "abort",
            "success": True,
        }
        # The run's end is written before the response.
        assert [r["type"] for r in written].count("agent_end") == 1
        rpc.send({"id": "s", "type": "get_state"})
        data = rpc.response("s")["data"]
        assert (data["isStreaming"], data["pendingMessageCount"]) == (False, 0)
        rpc.send({"id": "m", "type": "get_messages"})
        messages = rpc.response("m")["data"]["messages"]
        assert [m["role"] for m in messages] == ["user"]
        rpc.send({"id": "c", "type": "prompt", "message": "AGAIN"})
        assert rpc.response("c")["data"] == {"disposition": "started"}
        rpc.until(lambda r: r.get("type") == "agent_end")
        rpc.send({"id": "m2", "type": "get_messages"})
        messages = rpc.response("m2")["data"]["messages"]
        assert [m["role"] for m in messages][-2:] == ["user", "assistant"]
    finally:
        sqlite._after_commit = original
        wire.release.set()
        assert rpc.close() == 0
    assert len(wire.calls) == 2
    assert not rpc.errors.read_text()


def test_rpc_abort_answers_the_refusal_of_its_cleanup_resume(tmp_path):
    """An authorized retry needs its selection, which RPC cannot give: the
    abort marks it, its cleanup resume refuses, and the response reports
    that refusal instead of success (review round 2)."""
    from test_product_session import profile as product_profile
    from test_run_ownership import NONCE, fail_a_answer_b
    from test_submission_settlement import Failing

    from pipy_harness.native.durable.inspection_read import tasks

    async def prepare():
        async with await create_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=product_profile(tmp_path, Failing(fail_at=(0,))),
            tools={},
        ) as p:
            a, _ = await fail_a_answer_b(p)
            retry = await p.authorize_retry(a.generation_task_id, nonce=NONCE)
            return retry.new_task_id

    retry_id = asyncio.run(asyncio.wait_for(prepare(), 30))
    wire = TextWire()
    rpc = Client(tmp_path, wire)
    try:
        rpc.send({"id": "x", "type": "abort"})
        assert rpc.response("x") == {
            "id": "x",
            "type": "response",
            "command": "abort",
            "success": False,
            "error": "selection_required",
        }
    finally:
        assert rpc.close() == 0
    assert wire.calls == []

    async def read():
        async with await open_durable_product_session(
            tmp_path / "product.sqlite", workspace=tmp_path, tools={}
        ) as p:
            return await p._read(lambda: tasks(p._session._owner.storage))

    (row,) = [r for r in asyncio.run(read()) if r["id"] == retry_id]
    assert row["abortRequested"] and row["state"]["status"] == "pending"


def test_rpc_idle_abort_starts_no_resume_for_work_it_did_not_mark(tmp_path):
    """Live work outside the abort's scope (a background compaction) gets
    no cleanup resume from it (review round 2); ``_live_work`` stands for
    that work here."""
    wire = TextWire()
    rpc = Client(tmp_path, wire)
    try:
        rpc.send({"id": "p", "type": "prompt", "message": "ROOT"})
        assert rpc.response("p")["success"] is True
        rpc.until(lambda r: r.get("type") == "agent_end")
        server = rpc.server

        async def live():
            return True

        server._live_work = live
        before = server._active
        deadline = time.monotonic() + 10
        while before is not None and not before.done():
            # The prompt's resume finishes its event drain.
            assert time.monotonic() < deadline
            time.sleep(0.01)
        rpc.send({"id": "x", "type": "abort"})
        assert rpc.response("x")["success"] is True
        assert server._active is before
    finally:
        assert rpc.close() == 0
    assert len(wire.calls) == 1


def arm_abort_cut(cut):
    def stop(db):
        if not db.execute(
            "SELECT COUNT(*) FROM tasks WHERE abort_requested=1"
        ).fetchone()[0]:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

    setattr(sqlite, "_" + cut + "_commit", stop)


def exercise_abort(root, surface, cut):
    """Admit ``first``, block its provider request, queue ``later`` and
    abort; the armed hook kills the process at the abort's commit."""
    wire = Wire()
    wire.release.clear()
    if surface == "rpc":
        rpc = Client(root, wire)
        rpc.send({"id": "p", "type": "prompt", "message": "first"})
        assert rpc.response("p")["success"]
        assert wire.entered.wait(10)
        rpc.send({"id": "q", "type": "follow_up", "message": "later"})
        assert rpc.response("q")["success"]
        arm_abort_cut(cut)
        rpc.send({"id": "x", "type": "abort"})
        threading.Event().wait(20)
        raise AssertionError("the abort's commit was not cut")
    with create_durable_sync_session(
        root / "product.sqlite",
        workspace=root,
        profile=profile(root, wire),
        tools={},
    ) as session:
        session.submit("first")
        runner = threading.Thread(target=session.resume, daemon=True)
        runner.start()
        assert wire.entered.wait(10)
        session.follow_up("later")
        arm_abort_cut(cut)
        session.abort()
        raise AssertionError("the abort's commit was not cut")


@pytest.mark.parametrize("surface", ["rpc", "sync"])
@pytest.mark.parametrize("cut", ["before", "after"])
def test_sigkill_at_the_abort_commit(tmp_path, surface, cut):
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_product_abort_modes import exercise_abort
exercise_abort(Path(sys.argv[2]), *sys.argv[3:])
""",
            str(Path(__file__).parent),
            str(tmp_path),
            surface,
            cut,
        ],
        timeout=60,
        check=False,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert child.returncode == -signal.SIGKILL

    async def recover():
        wire = Wire()
        async with await open_durable_product_session(
            tmp_path / "product.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools={},
        ) as product:
            seen = await state(product)
            (first, later) = sorted(seen["submissions"])
            if cut == "after":
                # The mark and the withdrawal committed together.
                assert seen["items"] == []
                assert seen["submissions"][later]["status"] == "unanswered"
                assert seen["submissions"][later]["reason"] == "aborted"
                result = await product.resume()
                assert result.inspection.outcome == "aborted"
                assert wire.calls == []
                assert texts(result.completed) == ["first"]
            else:
                # Nothing committed: the run and its follow-up finish.
                assert [item["id"] for item in seen["items"]] == [later]
                result = await product.resume()
                assert result.inspection.outcome == "completed"
                assert texts(result.completed) == ["first", "done", "later", "done"]
                assert len(wire.calls) == 2
            # Nothing is live any more: the abort finds nothing.
            assert await product.abort() is None
            seen = await state(product)
            assert set(seen["tasks"].values()) == {"terminal"}
            assert seen["submissions"][first]["status"] == (
                "unanswered" if cut == "after" else "done"
            )

    asyncio.run(asyncio.wait_for(recover(), 30))
