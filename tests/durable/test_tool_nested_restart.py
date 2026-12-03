"""DE24c: nested calls across a restart (bridge U06).

Pi 1.5.0 ``tool.ts`` (pin ``f9a26365``: ``settle``, the ``abort`` handler,
``abandonOnRestart``) and ``harness-nested-tools-restart``: a caller that
cannot rerun abandons its unfinished nested calls, which never run again; a
rerun that does not make a call again ends it when it settles; and a crash
counts the caller and its nested calls, so the caller reaches the restart
limit no later than they do and the model sees the caller's own
``restart_limit`` result.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path

from generation_support import agent_of
from test_tool_boundaries import isolated
from test_tool_nested import caller_lines, nested_definitions, tool_results
from tool_support import counts

from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage

CHILD = r"""
import json, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root, cut, step, options = Path(sys.argv[2]), sys.argv[3], sys.argv[4], json.loads(sys.argv[5])
from generation_support import admit, agent_of
from test_tool_nested import nested_definitions
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die(*_):
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

def at(connection):
    rows = [sqlite._decode(r[0]) for r in connection.execute("SELECT record FROM tasks")]
    nested = [r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"]
    if cut == "nested-call" and nested and nested[0]["state"].get("checkpoint", {}).get("phase") == "call":
        die()

sqlite._after_commit = at
limit = options.pop("limit", 5)
generation, tool, snapshot = nested_definitions(
    root, options.pop("plan"), barrier=die, cut="effect" if cut == "effect" else "", **options
)
mode = "create" if step == "first" else "open"
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode=mode))
if step == "first":
    admit(session, generation, snapshot)
scheduler = TaskScheduler(
    session, [generation, tool], agent=agent_of([generation]), restart_limit=limit
)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""


def killed(root, cut, step, **options):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(Path(__file__).parent),
            str(root),
            cut,
            step,
            json.dumps(options),
        ],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL


def stored(root):
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        return [_decode(r[0]) for r in db.execute("SELECT record FROM tasks")]


def resumed(root, *, limit=5, plan="one", **options):
    generation, tool, _ = nested_definitions(root, plan, **options)
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        scheduler = TaskScheduler(
            session,
            [generation, tool],
            agent=agent_of([generation]),
            restart_limit=limit,
        )
        idle = threading.Event()
        original = scheduler._reserve

        async def reserve(owner=None):
            result = await original(owner)
            # The first pass after a reopen only marks abandoned calls.
            if owner is None and result is None and not scheduler.wake()["active"]:
                idle.set()
            return result

        scheduler._reserve = reserve
        scheduler.open()
        scheduler.resume()
        assert idle.wait(20), (scheduler.inspect(), session.failure)
        rows = [r.to_tree() for r in scheduler.inspect()]
        conversation = next(
            r["conversationId"] for r in rows if r["kind"] == "pi.generation"
        )
        return rows, tool_results(session, conversation)
    finally:
        session.close(timeout=10)


def nested_rows(rows):
    return [
        r for r in rows if r["kind"] == "pi.tool" and r["input"]["kind"] == "nested"
    ]


def completed(rows):
    generation = next(r for r in rows if r["kind"] == "pi.generation")
    return generation["state"]["status"] == "terminal" and (
        generation["state"]["outcome"]["status"] == "completed"
    )


def test_an_unsafe_callers_unfinished_nested_calls_are_abandoned(tmp_path, monkeypatch):
    for cut in ("nested-call", "effect"):
        root = tmp_path / cut
        root.mkdir()
        isolated(monkeypatch, root)
        # The nested tool is replay-safe: only the abandonment keeps it from
        # running again.
        options = {"caller": "unsafe", "nested": "safe"}
        killed(root, cut, "first", plan="one", **options)
        effects = counts(root)["calls"]
        assert effects == (0 if cut == "nested-call" else 1)
        rows, (result,) = resumed(root, **options)
        assert counts(root)["calls"] == effects
        assert caller_lines(root) == ["caller"]
        (nested,) = nested_rows(rows)
        assert nested["abortRequested"] is True
        assert nested["abortReason"] == "restart"
        # Pi's "interrupted" (it may have run) and "abandoned" (not started).
        # Its result went to the caller's document (DE25d).
        assert nested["state"]["outcome"] == (
            {"status": "aborted", "result": {"kind": "nested"}}
            if cut == "nested-call"
            else {
                "status": "aborted",
                "reason": "interrupted",
                "result": {"kind": "nested"},
            }
        )
        assert nested["abandonOnRestart"] is True
        # The caller reports its own interruption to the model.
        assert result.is_error is True
        assert "interrupted" in result.content.value
        caller = next(r for r in rows if r["input"].get("kind") == "model")
        assert caller["state"]["outcome"]["status"] == "failed"
        assert completed(rows), [(r["kind"], r["state"]) for r in rows]


def test_a_rerun_that_does_not_call_a_key_again_ends_that_call(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    options = {"caller": "safe", "nested": "safe"}
    killed(tmp_path, "effect", "first", plan="first-only", **options)
    assert counts(tmp_path)["calls"] == 1
    rows, (result,) = resumed(tmp_path, plan="first-only", **options)
    # The rerun returned at once; its settlement ended the call it left.
    assert caller_lines(tmp_path).count("caller") == 2
    assert counts(tmp_path)["calls"] == 1
    (nested,) = nested_rows(rows)
    assert nested["abortRequested"] is True and "abortReason" not in nested
    assert nested["state"]["status"] == "terminal"
    assert nested["state"]["outcome"]["status"] == "aborted"
    assert result.is_error is False
    assert completed(rows)


def test_a_crash_counts_the_caller_and_its_nested_call_and_the_caller_ends_at_the_limit(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    options = {"caller": "safe", "nested": "safe", "limit": 2}
    killed(tmp_path, "effect", "first", plan="one", **options)
    # Both are cut off again in the nested call's replayed effect.
    killed(tmp_path, "effect", "again", plan="one", **options)
    assert counts(tmp_path)["calls"] == 2
    tools = [r for r in stored(tmp_path) if r["kind"] == "pi.tool"]
    # The restart counted the caller and its nested call alike.
    assert sorted(r["input"]["kind"] for r in tools) == ["model", "nested"]
    assert [r.get("restarts") for r in tools] == [1, 1]
    rows, (result,) = resumed(
        tmp_path, limit=2, plan="one", caller="safe", nested="safe"
    )
    # At the limit the caller ends with its own restart_limit result, which
    # the model sees; its nested call ends with it and does not run again.
    assert counts(tmp_path)["calls"] == 2
    assert caller_lines(tmp_path).count("caller") == 2
    assert result.is_error is True
    assert (
        "Tool execution was interrupted 2 times in a row; it is not run again."
        in result.content.value
    )
    caller = next(r for r in rows if r["input"].get("kind") == "model")
    assert caller["state"]["outcome"]["error"]["detail"] == {"reason": "restart_limit"}
    (nested,) = nested_rows(rows)
    assert nested["state"]["outcome"] == {
        "status": "aborted",
        "reason": "interrupted",
        "result": {"kind": "nested"},
    }
    assert "abortReason" not in nested
    assert completed(rows)
