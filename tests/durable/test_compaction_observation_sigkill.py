"""DE29g: what views show across a SIGKILL around the paid summarizer request.

A child process owns the SQLite store, observes the conversation's view and
dies with SIGKILL while the summarizer answers (``request``), or at the
classifying commit before COMMIT (``before``) or after it (``after``); each
kill hook blocks after the kill, so the cut is deterministic. The child's
view was shown the compaction listed and never the value that ends it (an
``after`` cut dies before the publication). A view of the reopened store,
attached before the owner resumes, starts with the stored state: the
compaction still listed after a cut before the classifying commit, the
summary and no status after it. Resuming resends the pinned request exactly
once before that commit and never after it, and the value that drops the
status appends the summary.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from compaction_task_support import Summarizer, Tracker, conversation, definition
from sqlite_child_support import PRELUDE
from test_compaction_observation import History, ended, live_of

from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

CHILD = r"""
import signal, threading
from pathlib import Path
from typing import Any
from compaction_task_support import Summarizer, definition
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
root, cut, cid = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])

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

def log(value):
    with (root / "views").open("a") as out:
        out.write(json.dumps(value) + "\n")
        out.flush()
        os.fsync(out.fileno())

class View:
    def advance(self, call, context):
        live = call.value.docs.get("pipy.live")
        log({"live": {} if live is None else live.thaw(),
             "last": call.value.entries[-1].to_tree()["kind"]})
    def end(self, end):
        pass

if cut != "request":
    setattr(sqlite, "_" + cut + "_commit", barrier)
wire = Summarizer(effects=root / "effects", on_request=die if cut == "request" else None)
session = Session(open_sqlite_storage(str(root / "cuts.sqlite"), mode="open"))
session.observe_conversation(cid, View())
scheduler = TaskScheduler(session, [definition(root, wire)])
scheduler.open()
scheduler.resume()
assert threading.Event().wait(10), "missing cut"
"""


@pytest.mark.parametrize("cut", ["request", "before", "after"])
def test_a_reopened_view_starts_with_the_stored_status_and_one_resend(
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
    status = {"taskId": task_id, "trigger": "manual", "blocking": False, "attempt": 1}

    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(tmp_path), cut, str(cid)],
        capture_output=True,
        timeout=30,
        env={key: os.environ[key] for key in keys},
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    effects = (tmp_path / "effects").read_text().splitlines()
    assert [json.loads(line) for line in effects] == ["request"]
    # The child's view never saw the compaction end: the kill came first.
    views = tmp_path / "views"
    shown = (
        [json.loads(line) for line in views.read_text().splitlines()]
        if views.exists()
        else []
    )
    assert all(value["last"] != "pi.compaction" for value in shown)
    assert all(value["live"] in ({}, {"compactions": [status]}) for value in shown)

    wire = Summarizer()
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        tracker = Tracker(session)
        history = History(session, cid)
        first = history.views[0]
        committed = cut == "after"
        if committed:
            assert live_of(first) == {}
            assert first.entries[-1].to_tree()["kind"] == "pi.compaction"
        else:
            assert live_of(first) == {"compactions": [status]}
            assert first.entries[-1].to_tree()["kind"] != "pi.compaction"
        scheduler = TaskScheduler(session, [definition(tmp_path, wire)])
        scheduler.open()
        scheduler.resume()
        if committed:
            asyncio.run(scheduler.await_idle(cid))
            found = session.commit(lambda tx: tx.task(task_id))
            assert found is not None
            row: Any = found.to_tree()
            assert row["state"]["outcome"]["status"] == "completed"
        else:
            assert tracker.wait(task_id)["outcome"]["status"] == "completed"
            history.wait(
                lambda view: view.entries[-1].to_tree()["kind"] == "pi.compaction"
            )
        history.detach()
        states = history.live()
        # Exactly one resend per cut before the classifying commit, none after.
        assert len(wire.calls) == (0 if committed else 1)
        if committed:
            assert len(history.views) == 1
        else:
            end = ended(states, task_id)
            assert history.kinds(end) == ["pi.compaction"]
            assert states[end] == {}
        kinds: list[Any] = [e.to_tree()["kind"] for e in history.views[-1].entries]
        assert kinds.count("pi.compaction") == 1
    finally:
        session.close(timeout=10)
