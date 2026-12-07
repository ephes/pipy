"""DE29b: SIGKILL around the paid summarization request (spec decision 8).

A child process owns the SQLite store and dies with SIGKILL while the
summarizer answers (``request``), or at the classifying commit, inside the
transaction before COMMIT (``before``) or after it (``after``). Each kill
hook blocks after the kill, so the cut is deterministic. The reopened owner
resends the pinned request exactly once after a cut before the classifying
commit and sends nothing after it; the summary is placed and its spend
counted exactly once.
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
from compaction_task_support import (
    Summarizer,
    Tracker,
    conversation,
    definition,
    document,
    live,
)
from sqlite_child_support import PRELUDE

from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery

CHILD = r"""
import signal, threading
from pathlib import Path
from typing import Any
from compaction_task_support import Summarizer, definition
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
root, cut = Path(sys.argv[1]), sys.argv[2]

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain here until the kernel delivers the signal, so a cut before
    # COMMIT can never commit under load.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

def barrier(connection):
    for (raw,) in connection.execute("SELECT record FROM tasks"):
        row = sqlite._decode(raw)
        if row["kind"] == "pi.compaction" and row["state"]["status"] == "terminal":
            die()

if cut != "request":
    setattr(sqlite, "_" + cut + "_commit", barrier)
wire = Summarizer(effects=root / "effects", on_request=die if cut == "request" else None)
session = Session(open_sqlite_storage(str(root / "cuts.sqlite"), mode="open"))
scheduler = TaskScheduler(session, [definition(root, wire)])
scheduler.open()
scheduler.resume()
assert threading.Event().wait(10), "missing cut"
"""


@pytest.mark.parametrize("cut", ["request", "before", "after"])
def test_one_resend_per_cut_and_none_after_the_classifying_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    keys = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")
    for name in keys:
        monkeypatch.setenv(name, str(tmp_path / name))
    path = tmp_path / "cuts.sqlite"
    session = Session(open_sqlite_storage(str(path), mode="create"))
    try:
        cid = conversation(session, "1", "2", "3")
        task_id = compact(session, definition(tmp_path, Summarizer()), cid)
    finally:
        session.close(timeout=10)

    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(tmp_path), cut],
        capture_output=True,
        timeout=30,
        env={key: os.environ[key] for key in keys},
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
        if committed:
            asyncio.run(scheduler.await_idle(cid))
        else:
            assert tracker.wait(task_id)["outcome"]["status"] == "completed"
        # Exactly one resend per cut before the classifying commit, none after.
        assert len(wire.calls) == (0 if committed else 1)
        page = session.commit(
            lambda tx: tx.scan_entries(EntryQuery({"conversationId": cid}), 100)
        )
        kinds = [record.to_tree()["kind"] for record in page.items]
        assert kinds.count("pi.compaction") == 1
        usage = document(session, USAGE_DOC, cid)
        assert usage is not None
        assert usage["models"]["openai/gpt-test"]["output"] == 10
        assert live(session, cid) == {}
    finally:
        session.close(timeout=10)
