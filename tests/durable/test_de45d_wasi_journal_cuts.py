"""DE45d: the preregistered ``wasi-journal`` cuts with fresh processes.

The DE45 process protocol (``parity-inventory-v1.json`` preregistration):
a paused child signals the exact cut and blocks until the parent's SIGKILL;
an effect counter outside the store (``echo.runs``) counts each tool run;
a fresh reader process reads the cut state twice (the second reopen); a
fresh writer process recovers and a fresh reader process reopens what it
stored; both must equal an uninterrupted run. The script is the real
pinned Python WASI guest running two ``tools.echo`` calls through the
durable ``codemode`` tool on SQLite.

Cut points (the work order's ``wasi-journal`` row):

- ``issue``: the first call is issued and its key admitted, its tool has
  not run (``admitted``).
- ``delivery``: the first result is journaled, not yet delivered.
- ``ack``: the first result is delivered, its acknowledgement (the count
  of calls issued after it) is not committed: a lost ack.
- ``release``: a first cut after the delivery, then the rerun is cut at
  its first launch after the historical gate released it.
- ``successful store/result``: the outcome is stored.

The writer records Pi's ``pi.durable.replay`` telemetry event: a journaled
result is answered by reattaching its key without running the tool again
(Pi ``harness-telemetry.test.ts`` "emits replay for a codemode journal
result without rerunning its nested tool").
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from test_durable_codemode_tool import needs_runtime, runs
from test_tool_boundaries import isolated

TESTS_DIR = Path(__file__).parent
MARK = "DE45D-CUT"

CHILD = r"""
import asyncio, json, os, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
role, root, cut = sys.argv[2], Path(sys.argv[3]), sys.argv[4]
from test_durable_codemode_tool import (
    SEQUENTIAL, codemode_host, codemode_result, nested_keys, tool_rows,
)
from test_durable_tool_search import entries
from pipy_harness.native.durable import codemode_journal, tool_nested
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.telemetry import InMemoryTelemetryContext

PATH = str(root / "session.sqlite")


def pause(point):
    # Signal the exact cut, then block until the parent's SIGKILL.
    print("DE45D-CUT " + point, flush=True)
    threading.Event().wait(120)
    raise AssertionError("no SIGKILL arrived")


def observe(event, value):
    if cut == "delivery" and event == "journal" and value["entries"]:
        pause(cut)
    if cut == "ack" and event == "delivered":
        pause(cut)
    if cut == "result" and event == "result":
        pause(cut)
    if cut == "release" and event == "launch":
        pause(cut)


codemode_journal._observe = observe
real_execute = tool_nested.DurableNestedCalls.execute


def execute(self, *args, admitted=None, **kwargs):
    if cut == "issue" and admitted is not None:
        passed = admitted

        def admitted():
            passed()
            pause(cut)

    return real_execute(self, *args, admitted=admitted, **kwargs)


tool_nested.DurableNestedCalls.execute = execute


def projection(session):
    # Every stored field the protocol compares, without wall-clock values.
    tasks = []
    for row in sorted(tool_rows(session), key=lambda r: r["id"]):
        state = row["state"]
        tasks.append({
            "id": row["id"],
            "input": row["input"].get("kind"),
            "key": row["input"].get("key"),
            "status": state["status"],
            "outcome": (state.get("outcome") or {}).get("status"),
        })
    conversations = sorted({row["conversationId"] for row in tool_rows(session)})
    rows = [] if not conversations else entries(session, conversations[0])
    return {
        "tasks": tasks,
        "keys": nested_keys(session),
        "entries": [[r["id"], r["kind"]] for r in rows],
        "result": None if not conversations or not any(
            r["kind"] == "pi.tool-result" for r in rows
        ) else _text(session, conversations[0]),
    }


def _text(session, cid):
    try:
        result = codemode_result(session, cid)
    except ValueError:
        return None
    return [result.is_error, result.content.value]


if role == "cut":
    session = Session(open_sqlite_storage(PATH, mode="create"))
    host = codemode_host(session, root, SEQUENTIAL)
    cid = host.create()
    host.submit(cid)
    if cut != "none":
        raise AssertionError("the cut was not reached")
    session.close(timeout=10)
elif role in ("rerun-cut", "writer"):
    recorder = InMemoryTelemetryContext()
    session = Session(open_sqlite_storage(PATH, mode="open"), telemetry=recorder)
    host = codemode_host(session, root, os.environ.get("DE45D_CODE", SEQUENTIAL))
    scheduler = host.open()
    generation = next(
        r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
    )
    record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 90))
    if role == "rerun-cut":
        raise AssertionError("the cut was not reached")
    assert record.to_tree()["state"]["outcome"]["status"] == "completed"
    replays = [
        [
            {**span.start_attributes, **span.end_attributes}.get("tool.name"),
            event.attributes,
        ]
        for span in recorder.get_spans()
        for event in span.events
        if event.name == "pi.durable.replay"
    ]
    out = {"state": projection(session), "replays": replays}
    session.close(timeout=10)
    print(json.dumps(out), flush=True)
elif role == "reader":
    session = Session(open_sqlite_storage(PATH, mode="open"))
    out = {"state": projection(session)}
    session.close(timeout=10)
    print(json.dumps(out), flush=True)
"""


def _child(
    root: Path, role: str, cut: str = "none", code: str | None = None
) -> subprocess.Popen[str]:
    env = dict(os.environ)
    env.pop("DE45D_CODE", None)
    if code is not None:
        env["DE45D_CODE"] = code
    return subprocess.Popen(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), role, str(root), cut],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


def _killed_at(root: Path, role: str, cut: str) -> None:
    """Start a writer that pauses at ``cut``; SIGKILL it once it signals."""
    child = _child(root, role, cut)
    try:
        assert child.stdout is not None and child.stderr is not None
        deadline = time.monotonic() + 120
        line = ""
        while time.monotonic() < deadline:
            line = child.stdout.readline()
            if line.startswith(MARK) or not line:
                break
        assert line.strip() == f"{MARK} {cut}", (line, child.stderr.read()[-4000:])
        os.kill(child.pid, signal.SIGKILL)
        child.wait(timeout=30)
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=30)
    assert child.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def _run(root: Path, role: str, code: str | None = None) -> dict[str, Any]:
    child = _child(root, role, code=code)
    stdout, stderr = child.communicate(timeout=120)
    assert child.returncode == 0, stderr[-4000:]
    return json.loads(stdout.strip().splitlines()[-1])


@pytest.fixture(name="uninterrupted", scope="module")
def uninterrupted_fixture(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("uninterrupted")
    with pytest.MonkeyPatch.context() as patch:
        isolated(patch, root)
        child = _child(root, "cut")
        _, stderr = child.communicate(timeout=120)
        assert child.returncode == 0, stderr[-4000:]
        state = _run(root, "reader")["state"]
        assert runs(root) == ["1", "2"]
    return state


def _logical(state: dict[str, Any]) -> dict[str, Any]:
    """Across stores the task and entry IDs are opaque (the preregistered
    projection lets their mapping vary) and the result's first lines name
    the wall time; within one store every field is compared."""
    is_error, text = state["result"]
    return {
        "tasks": [{k: v for k, v in t.items() if k != "id"} for t in state["tasks"]],
        "keys": state["keys"],
        "entries": [kind for _, kind in state["entries"]],
        "result": [is_error, text.partition("Output:")[2]],
    }


# Per point: the first cut, an optional cut of the rerun, what the cut state
# holds (keys admitted, tool runs) and the replay events the writer records.
POINTS = {
    "issue": ("issue", None, ["c1"], [], []),
    "delivery": (
        "delivery",
        None,
        ["c1"],
        ["1"],
        [["codemode", {"tool.name": "echo"}]],
    ),
    "ack": ("ack", None, ["c1"], ["1"], [["codemode", {"tool.name": "echo"}]]),
    "release": ("ack", "release", None, ["1"], [["codemode", {"tool.name": "echo"}]]),
    "successful store/result": ("result", None, ["c1", "c2"], ["1", "2"], []),
}


@needs_runtime
@pytest.mark.parametrize("point", list(POINTS))
def test_a_wasi_journal_cut_recovers_in_fresh_processes(
    point, tmp_path, monkeypatch, uninterrupted
):
    first, second, keys, ran, replays = POINTS[point]
    isolated(monkeypatch, tmp_path)
    _killed_at(tmp_path, "cut", first)
    if second is not None:
        _killed_at(tmp_path, "rerun-cut", second)
    # The cut state: two fresh readers agree, nothing settled.
    cut_state = _run(tmp_path, "reader")["state"]
    assert _run(tmp_path, "reader")["state"] == cut_state
    (codemode,) = [t for t in cut_state["tasks"] if t["input"] != "nested"]
    assert codemode["status"] == "running" and codemode["outcome"] is None
    if keys is not None:
        assert cut_state["keys"] == keys
    assert runs(tmp_path) == ran
    # A fresh writer recovers; a fresh reader reopens what it stored.
    written = _run(tmp_path, "writer")
    assert _run(tmp_path, "reader")["state"] == written["state"]
    # Every key ran its tool once (the counter outside the store), and the
    # stored outcome, tasks, keys and entries are the uninterrupted run's.
    assert runs(tmp_path) == ["1", "2"]
    assert _logical(written["state"]) == _logical(uninterrupted)
    assert written["replays"] == replays


@needs_runtime
def test_the_uninterrupted_run_is_one_successful_script(uninterrupted):
    assert uninterrupted["keys"] == ["c1", "c2"]
    is_error, text = uninterrupted["result"]
    assert is_error is False and text.endswith("Output:\n\necho 1 echo 2")


CHANGED = """\
a = tools.echo({"v": 9})
b = tools.echo({"v": 2})
text(f"{a} {b}")
"""


@needs_runtime
@pytest.mark.parametrize("point", ["delivery", "ack"])
def test_a_rerun_runs_the_committed_script_whatever_the_host_offers_now(
    point, tmp_path, monkeypatch, uninterrupted
):
    """Changed code cannot reach a rerun through the host: the script is
    the committed tool call's argument, so a writer whose model would now
    send other code replays and finishes the stored script, each tool once.
    Divergence of changed inputs after a kill comes from outside the call:
    another module version or start fingerprint, or a historical mismatch
    (the related tests the receipt names)."""
    isolated(monkeypatch, tmp_path)
    _killed_at(tmp_path, "cut", point)
    assert runs(tmp_path) == ["1"]
    written = _run(tmp_path, "writer", code=CHANGED)
    assert _run(tmp_path, "reader")["state"] == written["state"]
    assert runs(tmp_path) == ["1", "2"]
    assert _logical(written["state"]) == _logical(uninterrupted)
    assert written["replays"] == [["codemode", {"tool.name": "echo"}]]
