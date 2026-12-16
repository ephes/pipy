"""DE45e2: fresh-process recovery for the progress-and-ownership cuts and P27.

The DE45a worksheet's ``progress-and-ownership`` cut family names six points
(partial/flush, retry deadline, poll/cancel, abort mark, owner/child end,
boundary/fork). DE45c killed each on SQLite in a real child, but recovered
and compared the second reopen in the test process (finding DE45e-F1), as did
P27's deferred-partial kills. This module runs the preregistered protocol for
all of them:

* The cut is the existing child of each point's test, killed with SIGKILL at
  the named point by a hook that blocks after the kill (or that the parent
  kills while the child waits at the point), so no cut is reached by timing.
* A fresh writer process (``sys.executable -I``, ``PIPY_DURABLE_DEFAULT``
  absent, a private HOME) opens the store and runs the point's recovery: the
  same function its in-process test calls, with every assertion of the row's
  claim. It reports the external effects it counted (provider requests,
  polls, tool runs, abort dispatches) and, after closing, a projection of
  the store: every task, conversation and entry, and a digest of every
  logical SQLite table.
* A fresh reader process opens the store again and reports the same
  projection, which must equal the writer's final one.

The parent then checks each point's exactly-once counts. Memory keeps its
state in the process, so it takes no part in a SIGKILL recovery. The
negative controls at the end prove that the comparison sees a second
request, a lost partial, a write after the recovery and a stale task head,
and (DE45h) a write after the abort mark: a work phase, a batch, a task
write or a run entry, also when every reading after the cut agrees on it.
"""

from __future__ import annotations

import copy
import json
import os
import pickle
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlite_child_support import PRELUDE

VARIABLE = "PIPY_DURABLE_DEFAULT"

PROJECTION = r"""
import hashlib
from pathlib import Path
from pipy_harness.native.durable.inspection_read import conversations, entries, tasks
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from task_migration_support import sqlite_rows

assert "PIPY_DURABLE_DEFAULT" not in os.environ

def digests(path):
    # A read-only snapshot of every logical table, taken without the store.
    return {
        table: hashlib.sha256(repr(rows).encode()).hexdigest()
        for table, rows in sqlite_rows(path).items()
    }

def projection(path):
    # The baseline is read before this process opens the store, and the
    # tables must be unchanged after it closed it again.
    before = digests(path)
    store = open_sqlite_storage(str(path), mode="open")
    try:
        found = conversations(store)
        view = {
            "tasks": tasks(store),
            "conversations": found,
            "entries": {
                str(c["id"]): [e.to_tree() for e in entries(store, c["id"]).values()]
                for c in found
            },
        }
    finally:
        store.close()
    view["rows"], view["rows_after_open"] = before, digests(path)
    return json.loads(json.dumps(view, default=repr))
"""

RECOVER = r"""
import importlib, pickle
spec = pickle.loads(Path(sys.argv[1]).read_bytes())
module = importlib.import_module(spec["module"])
kwargs = dict(spec["kwargs"])
if spec["rig"]:
    from test_owned_abort_cascade import rig_at
    kwargs["rig"] = rig_at(spec["store"])
try:
    observed = getattr(module, spec["function"])(**kwargs)
finally:
    if spec["rig"]:
        kwargs["rig"].close()
say("recovered", observed=json.loads(json.dumps(observed, default=repr)),
    final=projection(spec["store"]))
"""

READ = r"""
say("read", final=projection(sys.argv[1]))
"""


def _env(home: Path, extra: dict[str, str]) -> dict[str, str]:
    env = {"PATH": os.defpath, "LC_ALL": "C.UTF-8", "HOME": str(home), **extra}
    assert VARIABLE not in env
    return env


def _child(code: str, arg: str, env: dict[str, str], event: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + PROJECTION + code, arg],
        capture_output=True,
        timeout=120,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode()
    lines = [json.loads(line) for line in result.stdout.decode().splitlines()]
    [found] = [line for line in lines if line.get("event") == event]
    return found


@dataclass(frozen=True)
class Point:
    """One cut: how to kill, where the store is and how to recover."""

    module: str
    function: str
    kill: Callable[[Path, str], dict[str, Any]]
    store: str
    env: Callable[[Path], dict[str, str]]
    claim: Callable[[str, dict[str, Any]], None]
    rig: bool = False
    # A claim on the writer's final projection as well (DE45h).
    settled: Callable[[str, dict[str, Any], dict[str, Any]], None] | None = None


# -- the cuts, each reusing its point's existing kill child --------------------


def _lower(root: Path) -> dict[str, str]:
    names = ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME")
    return {name: str(root / name.lower()) for name in names}


def _kill_partial(root: Path, variant: str) -> dict[str, Any]:
    from test_deferred_progress import kill_partial

    cid, tid = kill_partial(root, variant)
    return {"root": root, "cut_at": variant, "cid": cid, "tid": tid}


def _claim_partial(variant: str, observed: dict[str, Any]) -> None:
    # Only the stored partial survives; the retry resends the request once.
    assert observed["aborted"] == ([] if variant == "held" else ["stored"])
    assert observed["wire_calls"] == 1


def _kill_window(root: Path, variant: str) -> dict[str, Any]:
    from test_session_deferred_commits import kill_window

    path = root / "store.sqlite"
    return {"path": path, "cid": kill_window(path, variant), "cut": variant}


def _claim_window(variant: str, observed: dict[str, Any]) -> None:
    assert observed["text"] == ("stored held " if variant == "after" else "stored ")


def _two_deaths_env(root: Path) -> dict[str, str]:
    from test_de17_generation_sigkill import two_deaths_env

    return two_deaths_env(root)


def _kill_twice(phase: str) -> Callable[[Path, str], dict[str, Any]]:
    def kill(root: Path, variant: str) -> dict[str, Any]:
        from test_de17_generation_sigkill import kill_twice

        kill_twice(root, phase, variant)
        return {"root": root, "phase": phase, "cut": variant}

    return kill


def _claim_two_deaths(phase: str) -> Callable[[str, dict[str, Any]], None]:
    def claim(variant: str, observed: dict[str, Any]) -> None:
        # The cut processes made one request (and one poll); the recovery
        # keeps the committed deadline, or reschedules a rolled-back charge,
        # and makes one more request, or polls the same handle once.
        assert observed["original"] == (
            [["start"], ["poll", "job-47"]] if phase == "poll" else [["start"]]
        )
        assert observed["deadline"] == (1050 if variant == "before" else 1100)
        assert observed["wire_calls"] == (1 if phase == "request" else 0)
        assert observed["requests"] == 0
        assert observed["polls"] == (["job-47"] if phase == "poll" else [])
        assert observed["cancelled"] == []

    return claim


def _claim_cancel(variant: str, observed: dict[str, Any]) -> None:
    # At the restart limit the original handle is cancelled once, without
    # another poll or request.
    assert observed["original"] == [["start"], ["poll", "job-47"]]
    assert observed["outcome"]["error"]["detail"]["reason"] == "restart_limit"
    assert observed["cancelled"] == ["job-47"]
    assert observed["polls"] == [] and observed["requests"] == 0
    assert observed["wire_calls"] == 0


def _kill_mark(root: Path, variant: str) -> dict[str, Any]:
    from task_migration_support import Rig
    from test_owned_abort_cascade import kill_at_mark

    # kill_at_mark closes the seeding Session before the cut child opens.
    ids, original, before, _ = kill_at_mark(Rig("sqlite", root), root, variant)
    return {"ids": ids, "original": original, "before": before, "cut": variant}


def _claim_mark(variant: str, observed: dict[str, Any]) -> None:
    # Nothing runs at open (the recovery asserts it before its resume); after
    # the mark's COMMIT one resume drains the leaf, the child and the parent
    # once each, in that order, and no work phase runs.
    if variant == "before":
        assert observed["calls"] == [] and observed["batches"] == []
    else:
        parent, child, leaf, _ = observed["ids"]
        assert observed["calls"] == [["abort", id] for id in (leaf, child, parent)]


def _timeless(task: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in task.items() if k not in ("startedAt", "endedAt")}


def _settled_mark(
    variant: str, observed: dict[str, Any], final: dict[str, Any]
) -> None:
    # The only writes after the mark are each marked task's running and
    # aborted records (leaf, child, parent): no work phase, no other batch,
    # no run entry. Before the mark's COMMIT nothing was written at all.
    reopened = observed["reopened"]
    found = {str(task["id"]): _timeless(task) for task in final["tasks"]}
    assert all(rows == [] for rows in final["entries"].values()), final["entries"]
    if variant == "before":
        assert observed["batches"] == []
        assert found == reopened
        return
    parent, child, leaf, other = observed["ids"]
    aborted = {
        "status": "terminal",
        "outcome": {"status": "aborted", "result": "cleaned"},
    }
    expected = dict(reopened)
    for id in (leaf, child, parent):
        expected[str(id)] = {**reopened[str(id)], "state": aborted}
    assert found == expected
    written = [
        (write["value"]["id"], write["value"]["state"]["status"])
        for batch in observed["batches"]
        for write in batch
    ]
    assert [len(batch) for batch in observed["batches"]] == [1] * 6
    assert written == [
        (id, status)
        for id in (leaf, child, parent)
        for status in ("running", "terminal")
    ]
    assert found[str(other)] == reopened[str(other)]


def _kill_child_death(root: Path, variant: str) -> dict[str, Any]:
    from test_subagent_tool import killed

    cut, replay = variant.split("-")
    return {
        "tmp_path": root,
        "path": killed(root, cut, replay),
        "cut": cut,
        "replay": replay,
    }


def _claim_child_death(variant: str, observed: dict[str, Any]) -> None:
    cut, replay = variant.split("-")
    # The child's interrupted request is sent again once, a replay-safe
    # tool reruns once and an unsafe one never; the parent answers once.
    assert observed["wire"] == (
        ["child", "child", "parent"] if cut == "provider" else ["child", "parent"]
    )
    assert observed["probe_runs"] == (2 if (cut, replay) == ("tool", "safe") else 1)


def _kill_report(root: Path, variant: str) -> dict[str, Any]:
    from test_subagent_background import killed

    return {"tmp_path": root, "path": killed(root, variant), "cut": variant}


def _claim_report(variant: str, observed: dict[str, Any]) -> None:
    assert observed["wire"] == (["child", "main"] if variant == "child" else ["main"])
    assert observed["reports"] == 1


def _kill_fork(root: Path, variant: str) -> dict[str, Any]:
    from test_fork_context import kill_at_fork

    return {"tmp_path": root, "path": kill_at_fork(root, variant), "cut": variant}


def _kill_product_fork(root: Path, variant: str) -> dict[str, Any]:
    from test_product_forks import _kill

    path = root / "session.sqlite"
    _kill(path, variant)
    return {"tmp_path": root, "path": path, "cut": variant}


def _claim_fork(variant: str, observed: dict[str, Any]) -> None:
    # The fork and its first input are both stored or both absent; the
    # next generation sends exactly one request.
    assert observed["wire_calls"] == 1
    if "conversations" in observed:
        assert len(observed["conversations"]) == (1 if variant == "before" else 2)


POINTS: dict[str, Point] = {
    "partial/flush": Point(
        "test_deferred_progress",
        "recover_partial_kill",
        _kill_partial,
        "store.sqlite",
        _lower,
        _claim_partial,
    ),
    "deferred window (P27)": Point(
        "test_session_deferred_commits",
        "recover_window_kill",
        _kill_window,
        "store.sqlite",
        _lower,
        _claim_window,
    ),
    "retry deadline": Point(
        "test_de17_generation_sigkill",
        "recover_two_deaths",
        _kill_twice("request"),
        "cuts.sqlite",
        _two_deaths_env,
        _claim_two_deaths("request"),
    ),
    "poll/cancel": Point(
        "test_de17_generation_sigkill",
        "recover_two_deaths",
        _kill_twice("poll"),
        "cuts.sqlite",
        _two_deaths_env,
        _claim_two_deaths("poll"),
    ),
    "poll/cancel (restart limit)": Point(
        "test_de17_generation_sigkill",
        "recover_two_deaths_at_limit",
        _kill_twice("poll"),
        "cuts.sqlite",
        _two_deaths_env,
        _claim_cancel,
    ),
    "abort mark": Point(
        "test_owned_abort_cascade",
        "recover_mark_cut",
        _kill_mark,
        "migration.sqlite",
        _lower,
        _claim_mark,
        rig=True,
        settled=_settled_mark,
    ),
    "owner/child end (foreground)": Point(
        "test_subagent_tool",
        "recover_child_death",
        _kill_child_death,
        "session.sqlite",
        _lower,
        _claim_child_death,
    ),
    "owner/child end (background)": Point(
        "test_subagent_background",
        "recover_restart_mid_answer",
        _kill_report,
        "session.sqlite",
        _lower,
        _claim_report,
    ),
    "boundary/fork": Point(
        "test_fork_context",
        "recover_fork_death",
        _kill_fork,
        "forks.sqlite",
        _lower,
        _claim_fork,
    ),
    "boundary/fork (product)": Point(
        "test_product_forks",
        "recover_product_fork",
        _kill_product_fork,
        "session.sqlite",
        _lower,
        _claim_fork,
    ),
}

CASES = [
    ("partial/flush", "held"),
    ("partial/flush", "stored"),
    ("deferred window (P27)", "held"),
    ("deferred window (P27)", "before"),
    ("deferred window (P27)", "after"),
    ("retry deadline", "before"),
    ("retry deadline", "after"),
    ("poll/cancel", "before"),
    ("poll/cancel", "after"),
    ("poll/cancel (restart limit)", "before"),
    ("abort mark", "before"),
    ("abort mark", "after"),
    ("owner/child end (foreground)", "provider-safe"),
    ("owner/child end (foreground)", "tool-safe"),
    ("owner/child end (foreground)", "tool-unsafe"),
    ("owner/child end (background)", "child"),
    ("owner/child end (background)", "report"),
    ("boundary/fork", "before"),
    ("boundary/fork", "after"),
    ("boundary/fork (product)", "before"),
    ("boundary/fork (product)", "after"),
]


def cut_and_recover(root: Path, name: str, variant: str, monkeypatch) -> dict:
    point = POINTS[name]
    env = point.env(root)
    # The cut children that inherit the environment run without the
    # variable too, under the same private directories as the recovery.
    monkeypatch.delenv(VARIABLE, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    kwargs = point.kill(root, variant)
    store = root / point.store
    spec = root / "recover.pickle"
    spec.write_bytes(
        pickle.dumps(
            {
                "module": point.module,
                "function": point.function,
                "kwargs": kwargs,
                "store": store,
                "rig": point.rig,
            }
        )
    )
    child_env = _env(root / "home", env)
    recovered = _child(RECOVER, str(spec), child_env, "recovered")
    second = _child(READ, str(store), child_env, "read")
    return {"recovered": recovered, "second": second}


def check(name: str, variant: str, found: dict[str, Any]) -> None:
    recovered, second = found["recovered"], found["second"]
    # Three distinct processes: the cut (gone), the writer and the reader.
    assert recovered["pid"] != second["pid"]
    POINTS[name].claim(variant, recovered["observed"])
    settled = POINTS[name].settled
    if settled is not None:
        settled(variant, recovered["observed"], recovered["final"])
    # The writer's recovered tables, read before any projection reopen, are
    # what the fresh reader sees before and after its own reopen.
    for found_by in (recovered, second):
        assert found_by["final"]["rows_after_open"] == recovered["final"]["rows"]
    assert second["final"] == recovered["final"]


@pytest.mark.parametrize(("name", "variant"), CASES)
def test_fresh_writer_and_reader_after_the_cut(tmp_path, monkeypatch, name, variant):
    found = cut_and_recover(tmp_path, name, variant, monkeypatch)
    check(name, variant, found)
    (tmp_path / "receipt.json").write_text(json.dumps(found, indent=2))


def test_every_preregistered_point_has_a_fresh_process_case():
    from test_de45c_receipt import INVENTORY_VALUE

    [family] = [
        cut
        for cut in INVENTORY_VALUE["preregistration"]["cuts"]
        if cut["id"] == "progress-and-ownership"
    ]
    covered = {name.split(" (")[0] for name, _ in CASES}
    assert set(family["points"]) <= covered


# -- negative controls ----------------------------------------------------------


def _first_task(found: dict[str, Any]) -> dict[str, Any]:
    return found["second"]["final"]["tasks"][0]


MUTATIONS: dict[str, Callable[[dict[str, Any]], None]] = {
    "second request": lambda f: f["recovered"]["observed"].update(
        wire_calls=f["recovered"]["observed"]["wire_calls"] + 1
    ),
    "lost partial": lambda f: f["recovered"]["observed"].update(aborted=[]),
    "write after the recovery": lambda f: next(
        iter(f["second"]["final"]["entries"].values())
    ).append({"id": 99}),
    "stale task head": lambda f: _first_task(f)["state"].update(status="pending"),
    "row digest": lambda f: f["second"]["final"]["rows"].update(tasks="0" * 64),
    "change during the writer's projection open": lambda f: f["recovered"]["final"][
        "rows_after_open"
    ].update(entries="0" * 64),
}


def test_negative_controls_fail_the_comparison(tmp_path, monkeypatch):
    found = cut_and_recover(tmp_path, "partial/flush", "stored", monkeypatch)
    check("partial/flush", "stored", found)
    for name, mutate in MUTATIONS.items():
        mutated = copy.deepcopy(found)
        mutate(mutated)
        try:
            check("partial/flush", "stored", mutated)
        except AssertionError:
            continue
        pytest.fail(f"{name} passed the comparison")


# The required post-abort-write control (DE45h): after the abort mark's
# COMMIT the recovery may only drain the marked tasks' abort handlers. A work
# phase, a batch, a task write or a run entry after the mark must fail the
# comparison, also when every reading after the cut agrees on it.


def _parent(found: dict[str, Any]) -> int:
    return found["recovered"]["observed"]["ids"][0]


def _in_every_reading(change: Callable[[dict[str, Any], int], None]) -> Any:
    def apply(found: dict[str, Any]) -> None:
        for reading in (found["recovered"]["final"], found["second"]["final"]):
            change(reading, _parent(found))

    return apply


def _completed(reading: dict[str, Any], parent: int) -> None:
    task = next(t for t in reading["tasks"] if t["id"] == parent)
    task["state"] = {"status": "terminal", "outcome": {"status": "completed"}}


def _entry(reading: dict[str, Any], parent: int) -> None:
    task = next(t for t in reading["tasks"] if t["id"] == parent)
    reading["entries"][str(task["conversationId"])].append({"id": 99})


POST_ABORT_WRITES: dict[str, Callable[[dict[str, Any]], None]] = {
    "work phase after the mark": lambda f: f["recovered"]["observed"]["calls"].append(
        ["work", _parent(f)]
    ),
    "write batch after the mark": lambda f: f["recovered"]["observed"][
        "batches"
    ].append(copy.deepcopy(f["recovered"]["observed"]["batches"][-1])),
    "task write after the mark in every reading": _in_every_reading(_completed),
    "run entry after the mark in every reading": _in_every_reading(_entry),
}


def test_a_post_abort_write_fails_the_comparison(tmp_path, monkeypatch):
    found = cut_and_recover(tmp_path, "abort mark", "after", monkeypatch)
    check("abort mark", "after", found)
    for name, mutate in POST_ABORT_WRITES.items():
        mutated = copy.deepcopy(found)
        mutate(mutated)
        try:
            check("abort mark", "after", mutated)
        except AssertionError:
            continue
        pytest.fail(f"{name} passed the comparison")
