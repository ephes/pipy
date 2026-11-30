"""Sleeping records and the host wake of known ordinary leaves, before scheduling."""

import json
from pathlib import Path

import pytest
from de17_clock import Clock
from test_memory_storage import commit, task

from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.sqlite import open_sqlite_storage

TRACE = Path(__file__).resolve().parents[1] / "fixtures/durable/de17-wake.json"


def leaf_wake(states, now):
    """Synthetic snapshots of registered, unmarked leaves with no reconcile work."""
    active = False
    deadlines = []
    for state in states:
        match state["status"]:
            case "pending" | "running":
                active = True
            case "sleeping":
                if state["until"] <= now:
                    active = True
                else:
                    deadlines.append(state["until"])
            case "terminal":
                pass
            case status:
                raise ValueError(f"outside the leaf fixture: {status}")
    return {"active": active, **({"at": min(deadlines)} if deadlines else {})}


def test_leaf_snapshots_and_adopted_wake_notifications():
    trace = json.loads(TRACE.read_text())
    events = trace["events"]
    assert all(not event["inReceipt"] for event in events)
    assert [(e["adopted"], e["wake"]) for e in events if e["adopted"] != "open"] == [
        ("create", {"active": True}),
        ("asleep", {"active": False, "at": 2000}),
        ("mixed", {"active": True, "at": 3000}),
        ("one-left", {"active": False, "at": 3000}),
        ("idle", {"active": False}),
    ]
    assert [r["name"] for r in trace["snapshots"]] == [
        "asleep",
        "mixed",
        "same-wake",
        "one-left",
        "idle",
    ]
    for row in trace["snapshots"]:
        assert leaf_wake(row["states"], 1000) == row["wake"]
    assert leaf_wake(
        [{"status": "running"}, {"status": "sleeping", "until": 1500}], 1000
    ) == {
        "active": True,
        "at": 1500,
    }


@pytest.mark.parametrize("sqlite", [False, True], ids=["memory", "sqlite-reopen"])
def test_early_due_and_late_reads_preserve_the_absolute_deadline(tmp_path, sqlite):
    path = str(tmp_path / "sleep.sqlite")
    store = open_sqlite_storage(path, mode="create") if sqlite else MemoryStorage()
    states = json.loads(TRACE.read_text())["snapshots"][0]["states"]
    try:
        commit(
            store,
            {"type": "conversation", "value": {"id": 1}},
            task(2, state=states[0]),
            task(3, state=states[1]),
        )
        clock = Clock(1000)
        for now, expected in [
            (1999, {"active": False, "at": 2000}),
            (900, {"active": False, "at": 2000}),
            (2000, {"active": True, "at": 3000}),
            (3100, {"active": True}),
        ]:
            if sqlite:
                store.close()
                store = open_sqlite_storage(path, mode="open")
            clock.advance_to(now)
            read = [store.task(i).to_tree()["state"] for i in (2, 3)]
            assert read == [
                {
                    "status": "sleeping",
                    "until": until,
                    "checkpoint": {"phase": "after", "slept": 1000},
                }
                for until in (3000, 2000)
            ]
            assert leaf_wake(read, clock.now) == expected
    finally:
        store.close()
