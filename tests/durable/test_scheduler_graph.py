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
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from idle_scopes_support import WAITER, WORK, Rig, Timers, reset, storage

from pipy_harness.native.durable import ordinary_ownership, scheduler_graph
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.scheduler_graph import RECENT
from pipy_harness.native.durable.session_core import Session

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
        "projections": 0,  # no DE15 projection outlives its record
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


def connected(rig: Rig) -> set[int]:
    """Every edge's owner and every task-owned conversation's owner is an
    edge of the mirror (the DE15 graph misses no owner); the edge IDs."""
    with rig.scheduler._guard:
        chains = rig.scheduler._chains
        edges = dict(chains.edges)
        anchors, roots = dict(chains._anchors), dict(chains._root)
        owners = [
            cast(Any, c.to_tree())["owner"]["taskId"] for c in chains.owned.values()
        ]
    for id, edge in edges.items():
        assert edge.owner is None or edge.owner in edges, (id, edge)
        top = id  # each edge's chain is the root its anchor walk reaches
        while anchors[top] is not None:
            top = cast(int, anchors[top])
        assert roots[id] == top, (id, roots[id], top)
    assert all(owner in edges for owner in owners)
    return set(edges)


def waiter(rig: Rig, cid: int, on: list[int]) -> int:
    id: int = rig.commit(
        lambda tx: tx.create_task(
            WAITER, {"on": on}, ownership=CONV, conversation_id=cid
        )
    )
    return id


def ended_tree(rig: Rig) -> dict[str, int]:
    """P owns T in the root conversation; T owns conversation C. Ended."""
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        p = tx.create_task(WORK, {"name": "p"}, ownership=CONV, conversation_id=root)
        t = tx.create_task(
            WORK, {"name": "t"}, ownership=owned(p), conversation_id=root
        )
        c = tx.create_conversation(owned(t)).id
        return {"root": root, "p": p, "t": t, "c": c}

    ids: dict[str, int] = rig.commit(tree)
    rig.open(("t", ids["t"]), ("p", ids["p"]))
    rig.wait_task(ids["p"])
    rig.eventually(lambda: len(rig.scheduler._index) == 0)
    return ids


@KINDS
def test_a_wait_on_a_connecting_task_keeps_the_edges_below_it(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    ids = ended_tree(rig)
    assert connected(rig) == {ids["p"], ids["t"]}
    # A wait loads P back alone; when it ends P still connects T (and C).
    done = rig.wait_task(waiter(rig, rig.conversation(0), [ids["p"]]))
    assert done["state"]["outcome"]["status"] == "completed"
    rig.eventually(lambda: len(rig.scheduler._index) == 0)
    assert connected(rig) == {ids["p"], ids["t"]}
    d = rig.work("d", ids["c"])
    assert rig.sizes() == {"live": 1, "busy": 2, "rooted": 1}
    assert rig.end("d", d)["state"]["outcome"]["status"] == "completed"
    assert connected(rig) == {ids["p"], ids["t"]}


@KINDS
def test_a_task_moved_below_another_owner_moves_its_chain(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        a = tx.create_task(WORK, {"name": "a"}, ownership=CONV, conversation_id=root)
        b = tx.create_task(WORK, {"name": "b"}, ownership=CONV, conversation_id=root)
        x = tx.create_task(
            WORK, {"name": "x"}, ownership=owned(a), conversation_id=root
        )
        return {"a": a, "b": b, "x": x}

    ids = rig.commit(tree)
    rig.eventually(lambda: all(rig.status(id) == "sleeping" for id in ids.values()))

    def move(tx: Any) -> None:
        tx.set_task({**tx.task(ids["x"]).to_tree(), "owner": ids["b"]})

    rig.commit(move)
    assert connected(rig) == set(ids.values())
    rig.end("x", ids["x"])
    rig.end("b", ids["b"])
    # X and B form their own chain now; A's live chain does not hold them.
    rig.eventually(lambda: set(rig.scheduler._index) == {ids["a"]})
    assert connected(rig) == {ids["a"]}
    rig.end("a", ids["a"])
    rig.eventually(lambda: len(rig.scheduler._index) == 0)
    assert connected(rig) == set()


def sleeping(rig: Rig, *ids: int) -> None:
    rig.eventually(lambda: all(rig.status(id) == "sleeping" for id in ids))


def moved(row: Any, owner: int | None, **changes: Any) -> dict[str, Any]:
    """A task row below ``owner`` (``None``: its conversation)."""
    tree = {k: v for k, v in row.to_tree().items() if k != "owner"}
    return {**tree, **({} if owner is None else {"owner": owner}), **changes}


@KINDS
def test_moves_to_new_owners_and_terminal_moves_keep_the_counts(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)
    x = rig.work("x", root)
    y = rig.work("y", root)
    sleeping(rig, x, y)

    def below_new(tx: Any) -> int:  # the new owner has the higher ID
        row = tx.task(x)
        n: int = tx.create_task(
            WORK, {"name": "n"}, ownership=CONV, conversation_id=root
        )
        tx.set_task(moved(row, n))
        return n

    n = rig.commit(below_new)
    assert connected(rig) == {x, y, n}
    done = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
    rig.commit(lambda tx: tx.set_task(moved(tx.task(y), x, state=done)))  # at once
    rig.end("x", x)
    rig.end("n", n)
    rig.eventually(lambda: len(rig.scheduler._index) == 0)
    assert connected(rig) == set()
    assert rig.sizes() == {"live": 0, "busy": 0, "rooted": 0}


@KINDS
def test_successive_moves_leave_no_previous_owner(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)
    x = rig.work("x", root)
    owners = [rig.work(f"o{n}", root) for n in range(6)]
    sleeping(rig, x, *owners)
    for n, owner in enumerate(owners):
        rig.commit(
            lambda tx, o=owner: tx.set_task(moved(tx.task(x), o))  # type: ignore[misc]
        )
        if n:
            rig.end(f"o{n - 1}", owners[n - 1])
        assert set(rig.scheduler._index) == {x, *owners[n:]}
        connected(rig)
    rig.end("x", x)
    rig.end("o5", owners[-1])
    rig.eventually(lambda: len(rig.scheduler._index) == 0)


@KINDS
def test_a_child_detached_from_a_background_owner_counts_in_its_conversation(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        b = tx.create_task(
            WORK, {"name": "b"}, ownership=CONV, conversation_id=root, background=True
        )
        x = tx.create_task(
            WORK, {"name": "x"}, ownership=owned(b), conversation_id=root
        )
        return {"b": b, "x": x}

    ids = rig.commit(tree)
    sleeping(rig, *ids.values())
    assert rig.scheduler._scopes.idle(root)  # work below background work
    rig.commit(lambda tx: tx.set_task(moved(tx.task(ids["x"]), None)))
    assert not rig.scheduler._scopes.idle(root)
    rig.end("x", ids["x"])
    assert rig.scheduler._scopes.idle(root)
    rig.end("b", ids["b"])


def test_reopen_places_each_record_once(
    tmp_path: Path, rigs: list[Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig, _ = make(rigs, "sqlite", tmp_path)
    root = rig.conversation(0)
    ids = [rig.work(f"t{n}", root) for n in range(40)]
    sleeping(rig, *ids)

    def ascending(tx: Any) -> None:  # each task below the next, later one
        rows = [tx.task(id) for id in ids]
        for row, owner in zip(rows, ids[1:], strict=False):
            tx.set_task(moved(row, owner))

    rig.commit(ascending)
    connected(rig)
    rigs.remove(rig)
    rig.close()
    calls: list[int] = []
    real = ordinary_ownership._task

    def counted(record: Any) -> Any:
        calls.append(record.id)
        return real(record)

    monkeypatch.setattr(scheduler_graph, "_task", counted)
    rig, _ = make(rigs, "sqlite", tmp_path)
    monkeypatch.undo()
    assert set(rig.scheduler._index) == set(ids)
    assert len(calls) <= 2 * len(ids)  # not once per pass over the rest
    connected(rig)


OPEN_TASKS = 130  # more than one scan page (128)


@KINDS
def test_open_scans_each_table_once(kind: str, tmp_path: Path) -> None:
    """DE45g5 (DE45g-F5): the scheduler's open reads every task and
    conversation once; DE15's capture reuses the recovery transaction's
    scans instead of paging both tables again (SQLite after a reopen)."""
    backing = storage(kind, tmp_path)
    session = Session(backing)

    def create(tx: Any) -> list[int]:
        conversations = [tx.create_conversation({"kind": "ownerless"}).id for _ in "ab"]
        return [
            tx.create_task(
                WORK,
                {"name": f"t{n}"},
                ownership={"kind": "conversation"},
                conversation_id=conversations[n % 2],
            )
            for n in range(OPEN_TASKS)
        ]

    ids = set(session.commit(create))
    if kind == "sqlite":
        session.close(timeout=10)
        backing.close()
        backing = storage(kind, tmp_path)
        session = Session(backing)
    rows: dict[str, int] = {"scan_tasks": 0, "scan_conversations": 0}

    def counting(name: str) -> Any:
        read = getattr(backing, name)

        def counted(*args: Any) -> Any:
            page = read(*args)
            rows[name] += len(page.items)
            return page

        return counted

    for name in rows:
        setattr(backing, name, counting(name))
    scheduler = TaskScheduler(session, [WORK, WAITER], set_timer=Timers().set_timer)
    try:
        scheduler.open()
        assert rows == {"scan_tasks": OPEN_TASKS, "scan_conversations": 2}
        assert set(scheduler._index) == ids  # every live task in the mirror
    finally:
        session.close(timeout=10)
        close = getattr(backing, "close", None)
        if close is not None:
            close()


@KINDS
def test_an_unsafe_wait_target_reads_nothing(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, counter = make(rigs, kind, tmp_path)
    cid = rig.conversation(0)
    counter.on = True
    record = rig.wait_task(waiter(rig, cid, [2**53]))
    counter.on = False
    assert record["state"]["status"] == "terminal"
    run_once(rig, cid, "after")  # the Session stays healthy


@KINDS
def test_aborting_an_ended_task_reads_only_its_conversation(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, counter = make(rigs, kind, tmp_path)
    ids = ended_tree(rig)
    for n in range(30):  # ended work below T, in C
        run_once(rig, ids["c"], f"c{n}")

    def abort(id: int) -> str:
        result: str = rig.spawn(rig.scheduler.aabort_leaf(id)).result(10)
        return result

    def pair(tx: Any) -> dict[str, int]:
        q = tx.create_task(
            WORK, {"name": "q"}, ownership=CONV, conversation_id=ids["root"]
        )
        y = tx.create_task(
            WORK, {"name": "y"}, ownership=owned(q), conversation_id=ids["root"]
        )
        return {"q": q, "y": y}

    more = rig.commit(pair)
    rig.open(("y", more["y"]), ("q", more["q"]))
    rig.wait_task(more["q"])
    rig.eventually(lambda: len(rig.scheduler._index) == 0)
    # T and P are connecting edges without a record; Q and Y left the
    # mirror entirely, so Q is told an owner (Y) from the root conversation.
    counter.on = True
    assert abort(ids["t"]) == "terminal"
    assert abort(ids["p"]) == "terminal"
    assert abort(more["q"]) == "terminal"
    counter.on = False
    # The root conversation's four tasks at most; C's 30 are never paged.
    assert counter.rows <= 8
    assert connected(rig) == {ids["p"], ids["t"]}


@KINDS
def test_a_record_loaded_back_keeps_its_place_among_the_recent(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    cid = rig.conversation(0)
    first = rig.work("first", cid)
    rig.end("first", first)
    later = [rig.work(f"n{n}", cid) for n in range(RECENT)]
    for n, id in enumerate(later):
        rig.end(f"n{n}", id)
    assert first not in rig.scheduler._chains.recent
    rig.wait_task(waiter(rig, cid, [first]))  # loads ``first`` back
    rig.eventually(lambda: len(rig.scheduler._index) == 0)
    # ``first`` left again but did not end again: the newer records stay.
    recent = rig.scheduler._chains.recent
    assert first not in recent
    assert set(later[1:]) <= set(recent)


@KINDS
def test_a_move_within_one_chain_counts_again(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        t = tx.create_task(WORK, {"name": "t"}, ownership=CONV, conversation_id=root)
        c = tx.create_conversation(owned(t)).id
        b = tx.create_task(
            WORK, {"name": "b"}, ownership=CONV, conversation_id=c, background=True
        )
        x = tx.create_task(WORK, {"name": "x"}, ownership=owned(b), conversation_id=c)
        return {"t": t, "c": c, "b": b, "x": x}

    ids = rig.commit(tree)
    sleeping(rig, ids["t"], ids["b"], ids["x"])
    assert rig.scheduler._scopes.idle(ids["c"])  # X is below background work
    # X moves below C itself: the same chain (T's), a new path.
    rig.commit(lambda tx: tx.set_task(moved(tx.task(ids["x"]), None)))
    assert not rig.scheduler._scopes.idle(ids["c"])
    connected(rig)


def within(rigs: list[Rig], rig: Rig, call: Any, timeout: float = 10) -> Any:
    """``call()`` in a daemon thread: a hung publication fails the test and
    leaves the rig unclosed instead of hanging the runner."""
    done: list[Any] = []

    def run() -> None:
        try:
            done.append((call(), None))
        except Exception as error:  # noqa: BLE001 - re-raised in the test's thread
            done.append((None, error))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        rigs.remove(rig)
        pytest.fail("the publication hung")
    result, error = done[0]
    if error is not None:
        raise error
    return result


@KINDS
@pytest.mark.parametrize("fresh", [False, True])
def test_stored_ownership_cycles_count_nowhere_and_never_hang(
    kind: str, fresh: bool, tmp_path: Path, rigs: list[Rig]
) -> None:
    """The publication step stores the cycle without hanging or failing;
    as on the base, DE15's capture then refuses the graph (the next
    scheduler transaction fails the Session)."""
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)
    pair: list[int] = []
    if not fresh:
        pair += [rig.work("a", root), rig.work("b", root)]
        sleeping(rig, *pair)

    def cycle(tx: Any) -> None:
        if fresh:  # two new tasks that own each other in one commit
            pair.extend(
                tx.create_task(WORK, {"name": n}, ownership=CONV, conversation_id=root)
                for n in "ab"
            )
            rows = {row.id: row for row in tx.staged_tasks()}
        else:
            rows = {id: tx.task(id) for id in pair}
        tx.set_task(moved(rows[pair[0]], pair[1]))
        tx.set_task(moved(rows[pair[1]], pair[0]))

    within(rigs, rig, lambda: rig.commit(cycle))
    assert within(rigs, rig, rig.sizes)["busy"] == 0
    rig.eventually(lambda: rig.scheduler._owner._failure is not None)
    failure = rig.scheduler._owner._failure
    causes = []
    while failure is not None:
        causes.append(repr(failure))
        failure = failure.__cause__ or failure.__context__
    # DE15's refusal, not the publication step.
    assert any("Invalid ordinary ownership graph" in c for c in causes), causes


@KINDS
@pytest.mark.parametrize("background", [False, True])
def test_a_cycle_through_an_owned_conversation_counts_nowhere(
    kind: str, background: bool, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        a = tx.create_task(
            WORK,
            {"name": "a"},
            ownership=CONV,
            conversation_id=root,
            background=background,
        )
        c = tx.create_conversation(owned(a)).id
        b = tx.create_task(WORK, {"name": "b"}, ownership=CONV, conversation_id=c)
        return {"a": a, "c": c, "b": b}

    ids = rig.commit(tree)
    sleeping(rig, ids["a"], ids["b"])
    # A moves below B, which runs in A's conversation C.
    within(
        rigs,
        rig,
        lambda: rig.commit(lambda tx: tx.set_task(moved(tx.task(ids["a"]), ids["b"]))),
    )
    live = 1 if background else 2  # a background task counts nowhere itself
    assert within(rigs, rig, rig.sizes) == {"live": live, "busy": 0, "rooted": 0}


@KINDS
def test_an_owner_that_stops_being_background_counts_its_children(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig, _ = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        p = tx.create_task(
            WORK, {"name": "p"}, ownership=CONV, conversation_id=root, background=True
        )
        x = tx.create_task(
            WORK, {"name": "x"}, ownership=owned(p), conversation_id=root
        )
        return {"p": p, "x": x}

    ids = rig.commit(tree)
    sleeping(rig, *ids.values())
    assert rig.scheduler._scopes.idle(root)
    done = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
    rig.commit(
        lambda tx: tx.set_task(
            {**tx.task(ids["p"]).to_tree(), "background": False, "state": done}
        )
    )
    assert not rig.scheduler._scopes.idle(root)  # X is foreground work in it now
