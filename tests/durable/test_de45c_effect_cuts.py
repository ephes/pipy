"""DE45c: the run-admission effect cuts on SQLite and portable JSONL.

The DE45a worksheet (``parity-inventory-v1.json`` ``preregistration``) names
three task-effect points of the ``run-admission`` cut: the committed intent,
the external effect and the saved receipt. DE45b killed only the external
effect, with one recovery in the test process, and left the two other points
open for DE45c. This module runs all three under the preregistered protocol:

* A paused writer child signals the exact point right after the storage call
  that makes it durable has returned (or right after the external call) and
  blocks until the parent's SIGKILL; no cut is reached by timing.
* The external effect is a keyed call into a separate SQLite file outside the
  store: ``calls`` counts every external call and ``applications`` the keys it
  applied, so external calls are counted apart from persisted intents.
* A fresh writer process performs the first recovery (an explicit resume)
  and a fresh reader process the second reopen. Both report the same
  projection: the task rows with every stored field, the conversations, the
  external call log and the applied keys.

Two effect policies run at every point. A keyed, replay-safe effect is
applied again with the committed key after a cut before its receipt: the
external system sees a second call but one application. An unsafe effect
never invents success: a recovery that finds an intent without a receipt
ends the task ``failed`` with the uncertainty. A saved receipt is never
followed by a second external call under either policy.

Memory keeps its state in the process, so it takes no part in a SIGKILL
recovery. The negative controls at the end prove that the comparison sees a
lost field, a repeated effect, a write after the cut and a stale head.
"""

from __future__ import annotations

import copy
import json
import signal
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from sqlite_child_support import Child

BACKENDS = ("sqlite", "jsonl")
POINTS = ("committed intent", "external effect", "saved receipt")
POLICIES = ("keyed", "unsafe")
KEY = "committed-key"
# Within one store every stored field is compared; across SQLite and JSONL the
# task's wall-clock times are opaque (DE45b decision 3).
WALL_CLOCK = ("startedAt", "endedAt")

CHILD = r"""
import sqlite3, threading
from pipy_harness.native.durable.inspection_read import conversations, tasks
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.tasks import define_task
from sqlite_child_support import restart_store

role, path, external, backend, point, policy = sys.argv[1:]

def barrier(at):
    if role == "cut" and at == point:
        say("cut", point=at)
        if not threading.Event().wait(60):
            raise RuntimeError("missing parent kill")

def call(key):
    with sqlite3.connect(external) as effect:
        effect.execute("INSERT INTO calls VALUES (?)", (key,))
        effect.execute("INSERT OR IGNORE INTO applications VALUES (?)", (key,))

def projection(store):
    with sqlite3.connect(external) as effect:
        calls = [k for (k,) in effect.execute("SELECT key FROM calls ORDER BY rowid")]
        applied = [k for (k,) in effect.execute("SELECT key FROM applications ORDER BY key")]
    return {
        "tasks": tasks(store),
        "conversations": conversations(store),
        "calls": calls,
        "applications": applied,
    }

done = threading.Event()
dispatched = []

async def abort(*args):
    raise AssertionError("abort must not dispatch")

async def effect(task, runtime, context):
    checkpoint = task["state"]["checkpoint"]
    dispatched.append(checkpoint)
    key = await runtime.memo("key", "committed-key" if role == "cut" else "must-not-replace")
    if "receipt" in checkpoint:
        outcome = {"status": "completed", "result": {"receipt": checkpoint["receipt"]}}
    elif "intent" in checkpoint and policy == "unsafe":
        outcome = {"status": "failed", "error": {"message": "interrupted effect; receipt unknown"}}
    else:
        if "intent" not in checkpoint:
            await runtime.commit(lambda tx, current: {"status": "running", "checkpoint": {"phase": "effect", "intent": key}})
            barrier("committed intent")
        call(key)
        barrier("external effect")
        await runtime.commit(lambda tx, current: {"status": "running", "checkpoint": {"phase": "effect", "intent": key, "receipt": key}})
        barrier("saved receipt")
        outcome = {"status": "completed", "result": {"receipt": key}}
    await runtime.commit(lambda tx, current: {"status": "terminal", "outcome": outcome})
    done.set()

definition = define_task("effect", 1, lambda _: {"phase": "effect"}, {"effect": effect}, abort)

if role == "cut":
    store = restart_store(backend, path, mode="create")
    session = Session(store)
    conversation = session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"})).id
    id = session.commit(lambda tx: tx.create_task(definition, None, ownership={"kind": "conversation"}, conversation_id=conversation))
    scheduler = TaskScheduler(session, [definition])
    scheduler.open()
    say("ready", id=id)
    scheduler.resume()
    if not threading.Event().wait(60):
        raise RuntimeError("cut never reached")
elif role == "recover":
    store = restart_store(backend, path, mode="open")
    session = Session(store)
    scheduler = TaskScheduler(session, [definition])
    scheduler.open()
    reopened = projection(store)
    before = list(dispatched)
    scheduler.resume()
    scheduler.resume()
    if not done.wait(30):
        raise RuntimeError("recovery did not settle")
    session.close(timeout=5)
    store = restart_store(backend, path, mode="open")
    try:
        say("recovered", reopened=reopened, dispatched_before_resume=before, dispatched=dispatched, final=projection(store))
    finally:
        store.close()
else:
    assert role == "read"
    store = restart_store(backend, path, mode="open")
    try:
        say("read", final=projection(store))
    finally:
        store.close()
"""


def _run(role: str, tmp: Path, backend: str, point: str, policy: str, **kw: Any):
    store, external = tmp / f"cut.{backend}", tmp / "external.sqlite"
    with Child(
        CHILD,
        role,
        str(store),
        str(external),
        backend,
        point,
        policy,
        home=tmp,
    ) as child:
        if role == "cut":
            child.expect("ready")
            assert child.expect("cut")["point"] == point
            child.kill_group()
            assert child.wait() == -signal.SIGKILL
            child.wait_stdout_eof()
            return None
        event = child.expect("recovered" if role == "recover" else "read")
        assert child.wait() == 0, child.evidence()["stderr"]
        return event


def cut_and_recover(tmp: Path, backend: str, point: str, policy: str):
    external = tmp / "external.sqlite"
    with sqlite3.connect(external) as effect:
        effect.execute("CREATE TABLE calls (key TEXT NOT NULL)")
        effect.execute("CREATE TABLE applications (key TEXT PRIMARY KEY)")
    _run("cut", tmp, backend, point, policy)
    recovered = _run("recover", tmp, backend, point, policy)
    second = _run("read", tmp, backend, point, policy)
    return recovered, second


def _task(projection: dict[str, Any]) -> dict[str, Any]:
    [row] = projection["tasks"]
    return row


def expected_outcome(point: str, policy: str) -> dict[str, Any]:
    if point == "saved receipt" or policy == "keyed":
        return {"status": "completed", "result": {"receipt": KEY}}
    return {
        "status": "failed",
        "error": {"message": "interrupted effect; receipt unknown"},
    }


def expected_calls(point: str, policy: str) -> list[str]:
    """External calls after recovery: the cut's, plus a keyed replay."""
    before = [] if point == "committed intent" else [KEY]
    replay = [KEY] if policy == "keyed" and point != "saved receipt" else []
    return before + replay


def check_recovery(
    recovered: dict[str, Any], second: dict[str, Any], point: str, policy: str
) -> None:
    reopened = recovered["reopened"]
    row = _task(reopened)
    # The cut left the durable prefix: the intent, and the receipt only once
    # it was stored. Reopen dispatches nothing until the explicit resume.
    assert row["state"]["status"] == "pending"
    assert row["state"]["checkpoint"] == {
        "phase": "effect",
        "intent": KEY,
        **({"receipt": KEY} if point == "saved receipt" else {}),
    }
    assert row["memos"] == {"key": KEY}
    assert row["restarts"] == 1
    assert recovered["dispatched_before_resume"] == []
    assert reopened["calls"] == ([] if point == "committed intent" else [KEY])
    # One dispatch, which reads the committed key and settles once.
    assert recovered["dispatched"] == [row["state"]["checkpoint"]]
    final = recovered["final"]
    settled = _task(final)
    assert settled["state"] == {
        "status": "terminal",
        "outcome": expected_outcome(point, policy),
    }
    assert settled["id"] == row["id"]
    assert final["calls"] == expected_calls(point, policy)
    assert final["applications"] == ([] if final["calls"] == [] else [KEY])
    assert final["conversations"] == reopened["conversations"]
    # The fresh reader's second reopen sees exactly the first recovery.
    assert second["final"] == final


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("point", POINTS)
@pytest.mark.parametrize("backend", BACKENDS)
def test_effect_cut_recovery_and_second_reopen_agree(tmp_path, backend, point, policy):
    recovered, second = cut_and_recover(tmp_path, backend, point, policy)
    check_recovery(recovered, second, point, policy)
    (tmp_path / "receipt.json").write_text(
        json.dumps({"recovered": recovered, "second": second}, indent=2)
    )


def semantic(projection: dict[str, Any]) -> dict[str, Any]:
    """The backend-independent part: wall-clock times are opaque across stores."""
    value = copy.deepcopy(projection)
    for row in value["tasks"]:
        for field in WALL_CLOCK:
            row.pop(field, None)
    return value


@pytest.mark.parametrize("point", POINTS)
def test_sqlite_and_jsonl_recover_the_same_effect_state(tmp_path, point):
    found = {}
    for backend in BACKENDS:
        root = tmp_path / backend
        root.mkdir()
        recovered, _ = cut_and_recover(root, backend, point, "keyed")
        found[backend] = semantic(recovered["final"])
    assert found["sqlite"] == found["jsonl"]


MUTATIONS = {
    "lost field": lambda p: _task(p).pop("conversationId"),
    "repeated effect": lambda p: p["calls"].append(KEY),
    "write after the cut": lambda p: p["conversations"].append(
        copy.deepcopy(p["conversations"][0])
    ),
    "stale head": lambda p: _task(p)["state"].update(
        {"status": "pending", "checkpoint": {"phase": "effect", "intent": KEY}}
    ),
}


@pytest.mark.parametrize("mutation", list(MUTATIONS))
def test_negative_controls_fail_the_comparison(tmp_path, mutation):
    recovered, second = cut_and_recover(tmp_path, "sqlite", "external effect", "keyed")
    check_recovery(recovered, second, "external effect", "keyed")
    mutated = copy.deepcopy(second)
    MUTATIONS[mutation](mutated["final"])
    with pytest.raises(AssertionError):
        check_recovery(recovered, mutated, "external effect", "keyed")
