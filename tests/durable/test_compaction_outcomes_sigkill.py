"""DE29d: SIGKILL around a retried summarization request (DE29d decision 7).

A child process owns the SQLite store; the summarizer answers the first
attempt with a retryable error (503 ``overloaded``) and the second with a
summary. The child dies with SIGKILL while the first attempt is answered
(``request1``), at the commit that records the error and sleeps, inside the
transaction before COMMIT (``before``) or after it (``after``), or while the
second attempt is answered (``request2``). Each kill hook blocks after the
kill, so the cut is deterministic. The reopened owner resends the cut attempt
exactly once and never an attempt whose commit landed; the summary is placed
and each attempt's spend counted once. With ``restartLimit`` 1 the reopened
owner fails the cut compaction ``restart_limit`` and sends nothing (U01).
"""

from __future__ import annotations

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
    error,
    live,
)
from sqlite_child_support import PRELUDE

from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery

RETRY = {"enabled": True, "maxRetries": 2, "baseDelayMs": 1}

CHILD = r"""
import signal, threading
from pathlib import Path
from compaction_task_support import Summarizer, definition, error
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
root, cut = Path(sys.argv[1]), sys.argv[2]
RETRY = {"enabled": True, "maxRetries": 2, "baseDelayMs": 1}

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain here until the kernel delivers the signal, so a cut before
    # COMMIT can never commit under load.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

def barrier(connection):
    for (raw,) in connection.execute("SELECT record FROM tasks"):
        row = sqlite._decode(raw)
        if row["kind"] == "pi.compaction" and row["state"]["status"] == "sleeping":
            die()

requests = []

def on_request():
    requests.append(1)
    if cut == "request" + str(len(requests)):
        die()

if cut in ("before", "after"):
    setattr(sqlite, "_" + cut + "_commit", barrier)
wire = Summarizer(
    error(503, "overloaded"), {"content": "SUMMARY"},
    effects=root / "effects", on_request=on_request,
)
session = Session(open_sqlite_storage(str(root / "cuts.sqlite"), mode="open"))
scheduler = TaskScheduler(session, [definition(root, wire, retry=RETRY)])
scheduler.open()
scheduler.resume()
assert threading.Event().wait(10), "missing cut"
"""

# Requests the child sent, and the attempts the reopened owner still sends.
EXPECTED: dict[str, tuple[int, list[Any], int]] = {
    "request1": (1, [error(503, "overloaded"), {"content": "SUMMARY"}], 2),
    "before": (1, [error(503, "overloaded"), {"content": "SUMMARY"}], 2),
    "after": (1, [{"content": "SUMMARY"}], 1),
    "request2": (2, [{"content": "SUMMARY"}], 1),
}


@pytest.mark.parametrize(
    ("cut", "limit"),
    [*((cut, 5) for cut in EXPECTED), ("request1", 1)],
)
def test_one_resend_per_cut_attempt_and_none_after_its_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str, limit: int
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
    sent, answers, resends = EXPECTED[cut]
    effects = (tmp_path / "effects").read_text().splitlines()
    assert [json.loads(line) for line in effects] == ["request"] * sent
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    wire = Summarizer(*answers)
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        tracker = Tracker(session)
        found = session.commit(lambda tx: tx.task(task_id))
        assert found is not None
        row: Any = found.to_tree()
        assert row["state"]["checkpoint"]["attempt"] == (2 if cut == "request2" else 1)
        assert (row["state"]["checkpoint"]["phase"] == "retry") is (cut == "after")
        scheduler = TaskScheduler(
            session, [definition(tmp_path, wire, retry=RETRY)], restart_limit=limit
        )
        scheduler.open()
        scheduler.resume()
        result = tracker.wait(task_id)["outcome"]
        if limit == 1:
            # Cut off once at the limit: fails, and the request is not resent.
            assert result["error"]["detail"] == {"reason": "restart_limit"}
            assert wire.calls == []
            assert live(session, cid)["compactionFailure"]["error"] == (
                "Compaction was interrupted once"
            )
            return
        assert result["status"] == "completed"
        # Exactly one resend of the cut attempt; a committed attempt never.
        assert len(wire.calls) == resends
        page = session.commit(
            lambda tx: tx.scan_entries(EntryQuery({"conversationId": cid}), 100)
        )
        kinds = [record.to_tree()["kind"] for record in page.items]
        assert kinds.count("pi.compaction") == 1
        usage = document(session, USAGE_DOC, cid)
        assert usage is not None
        # Only the summary carries usage; it is counted once.
        assert usage["models"]["openai/gpt-test"]["output"] == 10
        assert usage["models"]["openai/gpt-test"]["input"] == 20
        assert live(session, cid) == {}
    finally:
        session.close(timeout=10)
