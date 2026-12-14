"""DE45g2: the scheduler's record mirror is its transactions' task graph.

F2 (``scheduler_graph``): a task run and a commit read the same Storage
rows amid idle conversations with ended work as amid none, and no
scheduler transaction pages through every task or conversation. F1: ended
chains leave the record mirror (``inspect()`` and ``wake()`` keep working),
an ended task that owns a conversation stays as an edge, and new work below
an ended chain loads its path back. Memory and SQLite, reopen. Every check
counts reads, rows or records, never time.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from idle_scopes_support import WORK, Rig, reset, storage

KINDS = pytest.mark.parametrize("kind", ["memory", "sqlite"])
CONV = {"kind": "conversation"}
READS = (
    "conversation",
    "scan_conversations",
    "entry",
    "find_latest_head_marker",
    "scan_entries",
    "task",
    "scan_tasks",
    "submission",
    "scan_submissions",
    "submission_by_request",
    "find_document",
    "document",
    "scan_documents",
)


@pytest.fixture(autouse=True)
def _gates() -> Iterator[None]:
    reset()
    yield
    reset()


@pytest.fixture
def rigs() -> Iterator[list[Rig]]:
    made: list[Rig] = []
    yield made
    for rig in made:
        rig.close()


class Counter:
    """Storage reads and rows (scanned items, found point reads), and the
    whole-table scans (an empty task or conversation query)."""

    def __init__(self, backing: Any) -> None:
        self.on = False
        self.reads = self.rows = self.full_scans = self.largest = 0
        for name in READS:
            setattr(backing, name, self._wrap(name, getattr(backing, name)))

    def _wrap(self, name: str, read: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            found = read(*args, **kwargs)
            if self.on:
                self.reads += 1
                items = getattr(found, "items", None)
                rows = len(items) if items is not None else int(found is not None)
                self.rows += rows
                self.largest = max(self.largest, rows)
                if name in ("scan_tasks", "scan_conversations"):
                    query = args[0].to_tree() if args else {}
                    self.full_scans += not set(query) - {"order"}
            return found

        return call


def make(rigs: list[Rig], kind: str, path: Path) -> tuple[Rig, Counter]:
    backing = storage(kind, path)
    counter = Counter(backing)
    rig = Rig(backing)
    rigs.append(rig)
    return rig, counter


def run_once(rig: Rig, cid: int, name: str) -> None:
    id = rig.work(name, cid)
    assert rig.end(name, id)["state"]["outcome"]["status"] == "completed"


@KINDS
def test_a_run_reads_the_same_rows_amid_idle_and_ended_work(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    measured = {}
    for idle in (0, 1, 40):
        folder = tmp_path / str(idle)
        folder.mkdir()
        rig, counter = make(rigs, kind, folder)
        for n in range(idle):
            run_once(rig, rig.conversation(1), f"idle{n}")  # an ended chain each
        busy = rig.conversation(2)
        run_once(rig, busy, "warm")
        counter.on = True
        run_once(rig, busy, "timed")
        note: dict[str, Any] = {"kind": "app.note", "data": "timed"}
        rig.commit(lambda tx: tx.append_entry(busy, note))
        counter.on = False
        # How many drains a run takes may vary by one with thread timing;
        # what a read returns may not depend on the idle work.
        measured[idle] = (counter.full_scans, counter.largest)
        assert len(rig.scheduler._index) == 0
    assert measured[1] == measured[0]
    assert measured[40] == measured[0]
    assert measured[0][0] == 0  # no scheduler transaction pages a whole table


@KINDS
def test_ended_chains_leave_the_mirror_and_stay_inspectable(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    cid = rig.conversation(0)
    ids = [rig.work(f"t{n}", cid) for n in range(24)]
    assert len(rig.scheduler._index) == 24
    for n, id in enumerate(ids):
        rig.end(f"t{n}", id)
    assert len(rig.scheduler._index) == 0
    assert rig.scheduler._chains.sizes(rig.scheduler._index) == {
        "records": 0,
        "edges": 0,
        "owned": 0,
        "chains": 0,
    }
    # The ended records stay readable: inspect and a terminal wait.
    seen: dict[int, Any] = {r.id: r.to_tree()["state"] for r in rig.scheduler.inspect()}
    assert {id: seen[id]["status"] for id in ids} == dict.fromkeys(ids, "terminal")
    record: Any = asyncio.run(rig.scheduler.await_task(ids[0])).to_tree()
    assert record["state"]["outcome"]["status"] == "completed"
    rig.eventually(lambda: rig.scheduler.wake() == {"active": False})


def owned(id: int) -> dict[str, Any]:
    return {"kind": "task", "taskId": id}


@KINDS
def test_new_work_below_an_ended_chain_loads_its_path(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, counter = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        p = tx.create_task(WORK, {"name": "p"}, ownership=CONV, conversation_id=root)
        t = tx.create_task(
            WORK, {"name": "t"}, ownership=owned(p), conversation_id=root
        )
        c = tx.create_conversation(owned(t)).id
        return {"p": p, "t": t, "c": c}

    ids = rig.commit(tree)
    rig.open(("t", ids["t"]), ("p", ids["p"]))
    rig.wait_task(ids["p"])
    # The chain ended: no records, but T (owns C) and its owner P connect C.
    assert len(rig.scheduler._index) == 0
    assert rig.scheduler._chains.sizes(rig.scheduler._index)["edges"] == 2
    assert rig.sizes() == {"live": 0, "busy": 0, "rooted": 0}
    counter.on = True
    d = rig.work("d", ids["c"])
    counter.on = False
    # D counts in C and up through the ended chain to the root scope, and
    # the chain's path (T, then P) came back from Storage as two point reads.
    assert rig.sizes() == {"live": 1, "busy": 2, "rooted": 1}
    assert set(rig.scheduler._index) == {ids["p"], ids["t"], d}
    assert counter.full_scans == 0
    assert rig.end("d", d)["state"]["outcome"]["status"] == "completed"
    assert len(rig.scheduler._index) == 0
    assert rig.sizes() == {"live": 0, "busy": 0, "rooted": 0}


def test_reopen_rebuilds_the_bounded_mirror(tmp_path: Path, rigs: list[Rig]) -> None:
    rig, _ = make(rigs, "sqlite", tmp_path)
    cid = rig.conversation(0)
    ended = rig.work("ended", cid)
    rig.end("ended", ended)
    live = rig.work("live", cid)
    rigs.remove(rig)
    rig.close()
    rig, _ = make(rigs, "sqlite", tmp_path)
    assert set(rig.scheduler._index) == {live}
    assert rig.end("live", live)["state"]["outcome"]["status"] == "completed"
    assert len(rig.scheduler._index) == 0
    assert {r.id for r in rig.scheduler.inspect()} >= {ended, live}
