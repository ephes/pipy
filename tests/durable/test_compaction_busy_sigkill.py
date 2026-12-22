"""DE29c: SIGKILL around the paid summarization request of a busy or
draining compaction (spec decision 8).

A product store holds history and either a run that has not started yet
(``busy``: its generation is live, so the summary queues) or items a failed
run kept (``drain``: the idle summary places them and starts their run in
the classifying commit). A child process owns the SQLite store and dies with
SIGKILL while the summarizer answers (``request``), or at the classifying
commit, inside the transaction before COMMIT (``before``) or after it
(``after``). Each kill hook blocks after the kill, so the cut is
deterministic. The reopened owner resends the pinned request exactly once
after a cut before the classifying commit and sends nothing after it; the
summary is queued or placed exactly once, the drain starts exactly one run,
and the reopened product places a queued summary at its run's boundary.
"""

from __future__ import annotations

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
from compaction_task_support import Summarizer, Tracker, definition, document, text
from sqlite_child_support import PRELUDE
from test_compaction_task_sigkill import CHILD
from test_inbox_boundaries import Script, queue, state, user
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

KEYS = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")


async def prepared(path: Path, setup: str) -> dict[str, Any]:
    """The product store before the compaction: three turns, then either a
    pending run (busy) or a follow-up and a write a failed run kept."""
    wire = Script()
    async with await api.create_durable_product_session(
        path, workspace=path.parent, profile=profile(path.parent, wire), tools={}
    ) as p:
        for label in ("1", "2", "3"):
            await p.submit(text(f"u{label}", 100))
            await p.resume()
        if setup == "busy":
            busy = await p.submit("busy")
            return {"cid": p._conversation_id, "busy": busy.submission_id}
        p._config.after_failed_run = "keep"
        await p.submit_continue()
        follow = await queue(p, "followUp", "follow-up")
        note = await queue(p, "write", {"kind": "note", "model": [user("w1")]})
        await p.resume()
        return {"cid": p._conversation_id, "follow": follow, "note": note}


@pytest.mark.parametrize("setup", ["busy", "drain"])
@pytest.mark.parametrize("cut", ["request", "before", "after"])
def test_one_resend_per_cut_and_one_placement_after_the_classifying_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setup: str, cut: str
) -> None:
    for name in KEYS:
        monkeypatch.setenv(name, str(tmp_path / name))
    path = tmp_path / "cuts.sqlite"
    ids = asyncio.run(asyncio.wait_for(prepared(path, setup), 30))
    cid = ids["cid"]
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        before = document(session, USAGE_DOC, cid)
        assert before is not None
        spent = before["models"]["openai/gpt-test"]["output"]
        task_id = compact(session, definition(tmp_path, Summarizer()), cid)
    finally:
        session.close(timeout=10)

    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(tmp_path), cut],
        capture_output=True,
        timeout=30,
        env={key: os.environ[key] for key in KEYS},
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    effects = (tmp_path / "effects").read_text().splitlines()
    assert [json.loads(line) for line in effects] == ["request"]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    wire = Summarizer()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        tracker = Tracker(session)
        found = session.commit(lambda tx: tx.task(task_id))
        assert found is not None
        row: Any = found.to_tree()
        committed = cut == "after"
        assert (row["state"]["status"] == "terminal") is committed
        scheduler = TaskScheduler(session, [definition(tmp_path, wire)])
        scheduler.open()
        scheduler.resume()
        outcome = tracker.wait(task_id)["outcome"] if not committed else None
        if outcome is None:
            outcome = row["state"]["outcome"]
        assert outcome["status"] == "completed"
        # Exactly one resend per cut before the classifying commit, none after.
        assert len(wire.calls) == (0 if committed else 1)
        usage = document(session, USAGE_DOC, cid)
        assert usage is not None
        # The summarizer's spend, counted once.
        assert usage["models"]["openai/gpt-test"]["output"] == spent + 10
    finally:
        session.close(timeout=10)
    sid = outcome["result"]["submissionId"]

    async def reopened() -> None:
        run = Script()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, run), tools={}
        ) as p:
            seen = await state(p)
            if setup == "busy":
                assert seen["submissions"][sid]["status"] == "queued"
                assert [i["id"] for i in seen["items"]] == [sid]
                assert [k for _, k, _ in seen["trace"]].count("pi.compaction") == 0
                # The pending run's final boundary places it.
                await p.resume()
                seen = await state(p)
                assert seen["submissions"][ids["busy"]]["status"] == "done"
            else:
                follow = seen["submissions"][ids["follow"]]
                assert follow["status"] == "placed"
                assert seen["submissions"][ids["note"]]["status"] == "done"
                # One run started by the drain, nothing else.
                started = [g for g in seen["runs"] if g == follow["runId"]]
                assert len(started) == 1 and seen["latest"] == follow["runId"]
                await p.resume()
                seen = await state(p)
                assert seen["submissions"][ids["follow"]]["status"] == "done"
                assert run.texts(0)[0][1].startswith("The conversation history")
            assert seen["submissions"][sid]["status"] == "done"
            assert seen["items"] == []
            kinds = [k for _, k, _ in seen["trace"]]
            assert kinds.count("pi.compaction") == 1
            assert len(run.bodies) == 1

    asyncio.run(asyncio.wait_for(reopened(), 30))
