"""DE45d: the preregistered ``wasi-journal`` cuts with fresh processes.

The DE45 process protocol (``parity-inventory-v1.json`` preregistration):
a paused child signals the exact cut and blocks until the parent's SIGKILL;
an effect counter outside the store (``echo.runs``) counts each tool run;
a fresh reader process reads the cut state twice (the second reopen); a
fresh writer process recovers and a fresh reader process reopens what it
stored; both must equal an uninterrupted run in the compared fields
(tasks, keys, entries, usage, display keys and the result) and keep every
record committed before the cut. The script is the real pinned Python WASI
guest running two ``tools.echo`` calls through the durable ``codemode``
tool on SQLite. A second script makes its first call complete after a
``search_tools`` global issued later (reordered completions); killed once
both are journaled, the rerun delivers them in recorded journal order.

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

import os
import signal
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlite_child_support import Child
from test_durable_codemode_tool import needs_runtime, runs

CHILD = r"""
import asyncio, threading, time
from pathlib import Path
role, root, cut, code = sys.argv[1], Path(sys.argv[2]), sys.argv[3], sys.argv[4]
from test_durable_codemode_tool import (
    SEQUENTIAL, Echo, codemode_registry, codemode_result, nested_keys, tool_of,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call, entries
from pipy_harness.native.durable import codemode_journal, tool_nested
from pipy_harness.native.durable.checkpoint_codec import decode_canonical
from pipy_harness.native.durable.codemode_tool import CODEMODE_TOOL_NAME
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.storage import TaskQuery
from pipy_harness.native.durable.registry import Extension
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.telemetry import InMemoryTelemetryContext

PATH = str(root / "session.sqlite")
CODE = code or SEQUENTIAL
delivered = []


JOURNALED = root / "journaled"


class Held(Echo):
    # Completes only once the journal holds an entry: a call issued first
    # that is journaled second, whatever the scheduling (the observed
    # journal commit decides, not a timer).
    def __init__(self):
        super().__init__(root, "held")

    def invoke(self, request, context):
        deadline = time.monotonic() + 60
        while not JOURNALED.exists():
            if time.monotonic() > deadline:
                raise AssertionError("nothing was journaled")
            time.sleep(0.01)
        return super().invoke(request, context)


def host_of(session):
    registry = codemode_registry(root)
    registry.install(Extension("tool:held", tools=(tool_of(Held()),)))
    return Host(session, root, [call(CODEMODE_TOOL_NAME, {"code": CODE}), DONE], registry)


def pause(point):
    # Signal the exact cut, then block until the parent's SIGKILL.
    say("cut", point=point)
    threading.Event().wait(120)
    raise AssertionError("no SIGKILL arrived")


def observe(event, value):
    if event == "delivered":
        delivered.append(list(value))
    if event == "journal" and value["entries"]:
        JOURNALED.touch()
    if cut == "delivery" and event == "journal" and value["entries"]:
        pause(cut)
    if cut == "both journaled" and event == "journal" and len(value["entries"]) == 2:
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


def all_tasks(session):
    def read():
        return [r.to_tree() for r in session._owner.storage.scan_tasks(TaskQuery({}), 100).items]

    return sorted(session.read_on_line(read), key=lambda r: r["id"])


def projection(session):
    # Every stored field the protocol compares: identities and sequences
    # (task and entry ids; an entry's id is its commit order), settled
    # outcomes, usage (each assistant message's and the conversation's
    # usage ledger), display keys (the codemode result's call list) and
    # counts; the full records of every task and entry for the
    # committed-prefix check.
    rows = sorted(tool_rows(session), key=lambda r: r["id"])
    every = all_tasks(session)
    tasks = [
        {
            "id": row["id"],
            "kind": row["kind"],
            "input": row["input"].get("kind"),
            "key": row["input"].get("key"),
            "status": row["state"]["status"],
            "outcome": (row["state"].get("outcome") or {}).get("status"),
        }
        for row in every
    ]
    conversations = sorted({row["conversationId"] for row in rows})
    stored = [] if not conversations else entries(session, conversations[0])
    usage, display, ledger = [], None, None
    if conversations:
        found = session.snapshot(USAGE_DOC, conversation_id=conversations[0])
        ledger = None if found is None else found.value.thaw()
    for entry in stored:
        message = decode_canonical(entry["model"][0])
        if entry["kind"] == "pi.assistant":
            u = message.usage
            usage.append([u.input, u.output, u.total_tokens, u.cost.total])
        if entry["kind"] == "pi.tool-result":
            display = [
                [c["id"], c["name"], c["args"], c["status"]]
                for c in message.details["calls"]
            ]
    return {
        "tasks": tasks,
        "keys": nested_keys(session),
        "entries": [[r["id"], r["kind"]] for r in stored],
        "usage": usage,
        "ledger": ledger,
        "display": display,
        "result": None if display is None else _text(session, conversations[0]),
        "records": {"entries": stored, "tasks": every},
    }


def _text(session, cid):
    result = codemode_result(session, cid)
    return [result.is_error, result.content.value]


if role == "cut":
    session = Session(open_sqlite_storage(PATH, mode="create"))
    host = host_of(session)
    cid = host.create()
    host.submit(cid)
    if cut != "none":
        raise AssertionError("the cut was not reached")
    session.close(timeout=10)
    say("done")
elif role in ("rerun-cut", "writer"):
    recorder = InMemoryTelemetryContext()
    session = Session(open_sqlite_storage(PATH, mode="open"), telemetry=recorder)
    host = host_of(session)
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
    out = {"state": projection(session), "replays": replays, "delivered": delivered}
    session.close(timeout=10)
    say("out", **out)
elif role == "reader":
    session = Session(open_sqlite_storage(PATH, mode="open"))
    out = {"state": projection(session)}
    session.close(timeout=10)
    say("out", **out)
"""


def _child(root: Path, role: str, cut: str = "none", code: str = "") -> Child:
    """A bounded child (own process group, deadline-aware pipe reads,
    always reaped) whose HOME is private to the test."""
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    return Child(CHILD, role, str(root), cut, code, home=home)


def _killed_at(root: Path, role: str, cut: str, code: str = "") -> None:
    """Start a writer that pauses at ``cut``; SIGKILL it once it signals."""
    with _child(root, role, cut, code) as child:
        assert child.expect("cut", timeout=120)["point"] == cut
        os.kill(child.pid, signal.SIGKILL)
        assert child.wait(timeout=30) == -signal.SIGKILL
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def _run(root: Path, role: str, code: str = "") -> dict[str, Any]:
    with _child(root, role, code=code) as child:
        event = child.expect("done" if role == "cut" else "out", timeout=120)
        assert child.wait(timeout=60) == 0, child.evidence()
    return event


IDENTITY = ("id", "kind", "conversationId", "owner", "background", "input")


def _prefix_kept(cut: dict[str, Any], recovered: dict[str, Any]) -> None:
    """Recovery keeps what was committed before the cut: every stored entry
    byte for byte under its id; every task of the store (the generation
    included) under its id, a task settled before the cut byte for byte,
    an unsettled one with its kind, conversation, owner, background flag
    and input."""
    # Usage: a settlement committed before the cut is kept, and each
    # assistant entry is settled exactly once.
    settled = recovered["ledger"]["settlements"]
    assert (cut["ledger"] or {}).get("settlements", {}).items() <= settled.items()
    assistants = [e for e, kind in recovered["entries"] if kind == "pi.assistant"]
    assert sorted(settled.values()) == assistants
    after = {e["id"]: e for e in recovered["records"]["entries"]}
    for entry in cut["records"]["entries"]:
        assert after.get(entry["id"]) == entry
    tasks = {t["id"]: t for t in recovered["records"]["tasks"]}
    kinds = {t["kind"] for t in cut["records"]["tasks"]}
    assert {"pi.generation", "pi.tool"} <= kinds, kinds
    for task in cut["records"]["tasks"]:
        now = tasks[task["id"]]
        if task["state"]["status"] == "terminal":
            assert now == task
        else:
            assert {k: now.get(k) for k in IDENTITY} == {
                k: task.get(k) for k in IDENTITY
            }


def _uninterrupted(root: Path, code: str = "") -> dict[str, Any]:
    _run(root, "cut", code=code)
    state: dict[str, Any] = _run(root, "reader")["state"]
    return state


@pytest.fixture(name="uninterrupted", scope="module")
def uninterrupted_fixture(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("uninterrupted")
    state = _uninterrupted(root)
    assert runs(root) == ["1", "2"]
    return state


def _ledger(state: dict[str, Any]) -> dict[str, Any]:
    """The usage ledger with each settlement link (a provider attempt's
    opaque id) as the position of the entry it settled."""
    ledger = dict(state["ledger"])
    position = {entry_id: n for n, (entry_id, _) in enumerate(state["entries"])}
    ledger["settlements"] = sorted(position[e] for e in ledger["settlements"].values())
    return ledger


def _logical(state: dict[str, Any]) -> dict[str, Any]:
    """Across stores the task and entry IDs are opaque (the preregistered
    projection lets their mapping vary) and the result's first lines name
    the wall time; within one store every field is compared."""
    is_error, text = state["result"]
    return {
        "tasks": [{k: v for k, v in t.items() if k != "id"} for t in state["tasks"]],
        "keys": state["keys"],
        "entries": [kind for _, kind in state["entries"]],
        "usage": state["usage"],
        "ledger": _ledger(state),
        "display": state["display"],
        "result": [is_error, text.partition("Output:")[2]],
    }


def _recovers(root: Path, cut_state: dict[str, Any], code: str = "") -> dict[str, Any]:
    """A fresh writer recovers, a fresh reader reopens what it stored and
    reads the same; the recovery kept the committed prefix."""
    written = _run(root, "writer", code=code)
    assert _run(root, "reader")["state"] == written["state"]
    _prefix_kept(cut_state, written["state"])
    return written


def _cut_state(root: Path) -> dict[str, Any]:
    """Two fresh readers agree on the cut state, the script unsettled."""
    state: dict[str, Any] = _run(root, "reader")["state"]
    assert _run(root, "reader")["state"] == state
    (codemode,) = [
        t for t in state["tasks"] if t["kind"] == "pi.tool" and t["input"] != "nested"
    ]
    assert codemode["status"] == "running" and codemode["outcome"] is None
    return state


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
def test_a_wasi_journal_cut_recovers_in_fresh_processes(point, tmp_path, uninterrupted):
    first, second, keys, ran, replays = POINTS[point]
    _killed_at(tmp_path, "cut", first)
    if second is not None:
        _killed_at(tmp_path, "rerun-cut", second)
    cut_state = _cut_state(tmp_path)
    if keys is not None:
        assert cut_state["keys"] == keys
    assert runs(tmp_path) == ran
    written = _recovers(tmp_path, cut_state)
    # Every key ran its tool once (the counter outside the store), and the
    # stored outcome, tasks, keys, entries, usage and display are the
    # uninterrupted run's.
    assert runs(tmp_path) == ["1", "2"]
    assert _logical(written["state"]) == _logical(uninterrupted)
    assert written["replays"] == replays


@needs_runtime
def test_the_uninterrupted_run_is_one_successful_script(uninterrupted):
    assert uninterrupted["keys"] == ["c1", "c2"]
    # One generation, the codemode call and its two nested calls: a
    # recovery that adds a task of any kind differs from this.
    assert [(t["kind"], t["input"], t["outcome"]) for t in uninterrupted["tasks"]] == [
        ("pi.generation", None, "completed"),
        ("pi.tool", "model", "completed"),
        ("pi.tool", "nested", "completed"),
        ("pi.tool", "nested", "completed"),
    ]
    assert uninterrupted["display"] == [
        [1, "echo", '{"v":1}', "ok"],
        [2, "echo", '{"v":2}', "ok"],
    ]
    assert len(uninterrupted["usage"]) == 2
    is_error, text = uninterrupted["result"]
    assert is_error is False and text.endswith("Output:\n\necho 1 echo 2")


REORDERED = """\
held = tools.held.submit({"v": 1})
found = search_tools("echo", limit=1)
text(f"{found[0]['name']} {held.result()}")
"""


@needs_runtime
def test_reordered_completions_recover_in_journal_order(tmp_path):
    """The tool call issued first (``held``, id 1) completes after the
    ``search_tools`` global issued second, so the journal holds id 2 before
    id 1. Killed once both are journaled, a fresh
    writer delivers them in that recorded order, runs no tool again and
    stores the uninterrupted outcome."""
    reference = _uninterrupted(tmp_path / "reference", REORDERED)
    assert runs(tmp_path / "reference") == ["1"]
    is_error, text = reference["result"]
    assert is_error is False and text.endswith("Output:\n\necho echo 1")
    root = tmp_path / "cut"
    root.mkdir()
    _killed_at(root, "cut", "both journaled", REORDERED)
    cut_state = _cut_state(root)
    assert runs(root) == ["1"]
    written = _recovers(root, cut_state, REORDERED)
    assert written["delivered"] == [[1, 2], [2, 1]]
    assert runs(root) == ["1"]
    assert _logical(written["state"]) == _logical(reference)
    assert written["replays"] == [["codemode", {"tool.name": "held"}]]


CHANGED = """\
a = tools.echo({"v": 9})
b = tools.echo({"v": 2})
text(f"{a} {b}")
"""


@needs_runtime
@pytest.mark.parametrize("point", ["delivery", "ack"])
def test_a_rerun_runs_the_committed_script_whatever_the_host_offers_now(
    point, tmp_path, uninterrupted
):
    """Changed code cannot reach a rerun through the host: the script is
    the committed tool call's argument, so a writer whose model would now
    send other code replays and finishes the stored script, each tool once.
    Divergence of changed inputs after a kill comes from outside the call:
    another module version or start fingerprint, or a historical mismatch
    (the related tests the receipt names)."""
    _killed_at(tmp_path, "cut", point)
    cut_state = _cut_state(tmp_path)
    assert runs(tmp_path) == ["1"]
    written = _recovers(tmp_path, cut_state, CHANGED)
    assert runs(tmp_path) == ["1", "2"]
    assert _logical(written["state"]) == _logical(uninterrupted)
    assert written["replays"] == [["codemode", {"tool.name": "echo"}]]
