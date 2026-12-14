"""DE31g: forgotten task chains (Pi durable 1.5.0 ``harness-scheduler-retention``).

Ported from Pi ``test/harness-scheduler-retention.test.ts`` (pin
``f9a26365``) over Memory and SQLite (reopen where Pi reopens): the scope
index holds only live foreground work and the conversations above it
(``index_sizes``, Pi ``SCHEDULER_INDEX_SIZES``), and work that appears below
a chain whose tasks ended is counted, held and aborted through that chain.
Plus the DE28e task graph over a subagent route (Pi's subagent cycle).

Native differences (DE31g decisions in the DE31 work order): native holds
and cascades read the ownership graph inside each scheduler transaction
(DE15), from the scheduler's line-coherent mirror since DE45g2. An ended
chain leaves the mirror but keeps the edges that connect its
conversations, so a walk up it never waits for a Storage read; work
created below it loads its path back on the publishing line ("loads the
chain … before admitting it" is checked as its outcome, the scope staying
busy; the loads are counted in ``test_scheduler_graph``). Pi's
spawner and rejected cases create a task in another conversation from a
task's terminal commit, which a native ``TaskTx`` cannot (it creates only
its own children); the rejected case keeps its point (a rejected commit
changes no size) with a rejected own child. The two withdraw cases and the
queued-submission scan count are not ported (open in the work order).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from idle_scopes_support import (
    DONE,
    OPEN,
    RUNS,
    SLEEP,
    WAITER,
    WORK,
    Rig,
    reset,
    settled,
    storage,
)

from pipy_harness.native.durable.task_graph import TaskGraph
from pipy_harness.native.durable.tasks import define_task

KINDS = pytest.mark.parametrize("kind", ["memory", "sqlite"])
EMPTY = {"live": 0, "busy": 0, "rooted": 0}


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


def make(rigs: list[Rig], kind: str, tmp_path: Path, **kwargs: Any) -> Rig:
    rig = Rig(storage(kind, tmp_path), **kwargs)
    rigs.append(rig)
    return rig


def reopen(rigs: list[Rig], rig: Rig, tmp_path: Path, **kwargs: Any) -> Rig:
    rigs.remove(rig)
    rig.close()
    return make(rigs, "sqlite", tmp_path, **kwargs)


def owned(id: int) -> dict[str, Any]:
    return {"kind": "task", "taskId": id}


CONV = {"kind": "conversation"}


async def _keep_abort(_task: Any, runtime: Any, _context: Any) -> None:
    while "keep" not in OPEN:
        await asyncio.sleep(0.005)
    await runtime.commit(
        lambda _tx, _row: {"status": "terminal", "outcome": {"status": "aborted"}}
    )


KEEP: Any = define_task(
    "test.retention.keep",
    1,
    lambda _: {"phase": "run"},
    {"run": WORK.phases["run"]},
    _keep_abort,
)
MISSING: Any = define_task(
    "test.retention.missing", 1, lambda _: {"phase": "run"}, {}, WORK.abort
)


def subagent_cycle(rig: Rig, root: int, parent: int, n: int) -> int:
    """Under live ``parent``: tool task T owning conversation C, a task in C;
    both end. Returns C."""

    def create(tx: Any) -> tuple[int, int, int]:
        tool = tx.create_task(
            WORK, {"name": f"tool{n}"}, ownership=owned(parent), conversation_id=root
        )
        child = tx.create_conversation(owned(tool)).id
        inner = tx.create_task(
            WORK, {"name": f"inner{n}"}, ownership=CONV, conversation_id=child
        )
        return tool, inner, child

    tool, inner, child = rig.commit(create)
    rig.quiet()
    rig.open((f"inner{n}", inner), (f"tool{n}", tool))
    rig.wait_task(inner)
    rig.wait_task(tool)
    return child


@KINDS
def test_ended_subagent_chains_are_forgotten_once_their_work_ends(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    root = rig.conversation(0)
    parent = rig.work("parent", root)
    subagent_cycle(rig, root, parent, 0)
    baseline = rig.sizes()
    assert baseline == {"live": 1, "busy": 1, "rooted": 1}
    for n in range(1, 41):
        subagent_cycle(rig, root, parent, n)
    assert rig.sizes() == baseline
    rig.end("parent", parent)
    assert rig.sizes() == EMPTY


@KINDS
def test_a_live_owner_holds_for_work_later_created_in_a_forgotten_conversation(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        p = tx.create_task(WORK, {"name": "p"}, ownership=CONV, conversation_id=root)
        b = tx.create_task(
            WORK, {"name": "b"}, ownership=owned(p), conversation_id=root
        )
        a = tx.create_task(
            WORK, {"name": "a"}, ownership=owned(b), conversation_id=root
        )
        c = tx.create_conversation(owned(a)).id
        return {"p": p, "b": b, "a": a, "c": c}

    t = rig.commit(tree)
    rig.quiet()
    # Live P -> ended B -> ended A -> conversation C, empty: forgotten.
    rig.open(("a", t["a"]), ("b", t["b"]))
    rig.wait_task(t["b"])
    before = rig.sizes()
    assert before == {"live": 1, "busy": 1, "rooted": 1}
    d = rig.work("d", t["c"])
    assert rig.sizes() == {"live": 2, "busy": 2, "rooted": 2}
    rig.open(("p", t["p"]))
    # P holds for D: the chain from C up to P counts again.
    rig.eventually(lambda: rig.status(t["p"]) == "completing")
    assert rig.end("d", d)["state"]["outcome"]["status"] == "completed"
    assert rig.wait_task(t["p"])["state"]["outcome"]["status"] == "completed"
    assert rig.sizes() == EMPTY


@KINDS
def test_work_created_below_a_forgotten_chain_of_an_abort_marked_owner_is_aborted(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path, defs=(KEEP,))
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        p = tx.create_task(WORK, {"name": "p"}, ownership=CONV, conversation_id=root)
        b = tx.create_task(
            WORK, {"name": "b"}, ownership=owned(p), conversation_id=root
        )
        c = tx.create_conversation(owned(b)).id
        # Its abort handler holds until its gate opens: P keeps holding.
        keep = tx.create_task(
            KEEP, {"name": "keep"}, ownership=owned(p), conversation_id=root
        )
        return {"p": p, "b": b, "c": c, "keep": keep}

    t = rig.commit(tree)
    rig.quiet()
    rig.end("b", t["b"])

    # P cancels; its live child keeps it holding.
    def mark(tx: Any) -> None:
        tx.set_task({**tx.task(t["p"]).to_tree(), "abortRequested": True})

    rig.commit(mark)
    rig.eventually(lambda: rig.backing.task(t["keep"]).to_tree()["abortRequested"])
    late = rig.commit(
        lambda tx: tx.create_task(
            WORK, {"name": "late"}, ownership=CONV, conversation_id=t["c"]
        )
    )
    # Keep's handler holds the only slot; once it ends, P (marked, still
    # live) cascades to the late task before it is dispatched.
    OPEN.add("keep")
    assert rig.wait_task(late)["state"]["outcome"]["status"] == "aborted"
    assert RUNS.get("late", 0) == 0


def test_new_work_below_a_forgotten_conversation_after_reopen_keeps_the_scope_busy(
    tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, "sqlite", tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        b = tx.create_task(WORK, {"name": "b"}, ownership=CONV, conversation_id=root)
        return {"b": b, "c": tx.create_conversation(owned(b)).id}

    t = rig.commit(tree)
    rig.quiet()
    rig.end("b", t["b"])
    second = reopen(rigs, rig, tmp_path)
    assert second.sizes() == EMPTY
    d = second.work("d", t["c"])
    assert second.sizes() == {"live": 1, "busy": 2, "rooted": 1}
    idle = second.idle(None)
    assert not settled(idle)
    second.end("d", d)
    idle.result(10)


@KINDS
def test_a_chain_stays_known_when_one_commit_ends_its_last_task_and_creates_new_work(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        p = tx.create_task(WORK, {"name": "p"}, ownership=CONV, conversation_id=root)
        b = tx.create_task(
            WORK, {"name": "b"}, ownership=owned(p), conversation_id=root
        )
        c = tx.create_conversation(owned(b)).id
        old = tx.create_task(
            WORK, {"name": "old"}, ownership=CONV, conversation_id=c, background=True
        )
        return {"p": p, "b": b, "c": c, "old": old}

    t = rig.commit(tree)
    rig.quiet()
    rig.end("b", t["b"])

    # One commit: the old task ends and a replacement starts in C.
    def replace(tx: Any) -> int:
        old = tx.task(t["old"]).to_tree()
        id: int = tx.create_task(
            WORK, {"name": "new"}, ownership=CONV, conversation_id=t["c"]
        )
        tx.set_task({**old, "state": DONE})
        return id

    replacement = rig.commit(replace)
    rig.open(("p", t["p"]))
    rig.eventually(lambda: rig.status(t["p"]) == "completing")
    rig.end("new", replacement)
    assert rig.wait_task(t["p"])["state"]["outcome"]["status"] == "completed"
    assert rig.sizes() == EMPTY


async def _rejected(task: Any, runtime: Any, _context: Any) -> None:
    if "rejected" in OPEN and "tried" not in OPEN:
        OPEN.add("tried")

        async def change(tx: Any, _row: Any) -> dict[str, Any]:
            await tx.create_task(WORK, {"name": "child"})
            return DONE

        try:
            await runtime.commit(change)
        except Exception as error:  # noqa: BLE001 - the rejection is the point
            REJECTIONS.append(error)
    await runtime.commit(lambda _tx, _row: SLEEP)


REJECTIONS: list[BaseException] = []
REJECTED: Any = define_task(
    "test.retention.rejected",
    1,
    lambda _: {"phase": "run"},
    {"run": _rejected},
    WORK.abort,
)


@KINDS
def test_a_rejected_commit_changes_no_size(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    REJECTIONS.clear()
    rig = make(rigs, kind, tmp_path, defs=(REJECTED,))
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        p = tx.create_task(REJECTED, None, ownership=CONV, conversation_id=root)
        b = tx.create_task(
            WORK, {"name": "b"}, ownership=owned(p), conversation_id=root
        )
        return {"p": p, "b": b, "c": tx.create_conversation(owned(b)).id}

    t = rig.commit(tree)
    rig.quiet()
    rig.end("b", t["b"])
    baseline = rig.sizes()
    rig.open(("rejected", t["p"]))
    rig.eventually(lambda: bool(REJECTIONS))
    rig.quiet()
    assert rig.sizes() == baseline == {"live": 1, "busy": 1, "rooted": 1}


def test_after_reopen_everything_below_the_root_goes_once_the_work_ends(
    tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, "sqlite", tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        b = tx.create_task(WORK, {"name": "b"}, ownership=CONV, conversation_id=root)
        c = tx.create_conversation(owned(b)).id
        d = tx.create_task(WORK, {"name": "d"}, ownership=CONV, conversation_id=c)
        return {"b": b, "d": d}

    t = rig.commit(tree)
    rig.quiet()
    rig.open(("b", t["b"]))
    rig.eventually(lambda: rig.status(t["b"]) == "completing")
    reset()
    second = reopen(rigs, rig, tmp_path)
    # B is completing: live work, holding for D.
    assert second.sizes() == {"live": 2, "busy": 2, "rooted": 2}
    second.open(("b", t["b"]))
    second.end("d", t["d"])
    second.wait_task(t["b"])
    assert second.sizes() == EMPTY


def test_a_deep_chain_is_counted_and_forgotten_without_recursion(
    tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, "memory", tmp_path)
    root = rig.conversation(0)
    depth = 3_000

    # A kind no definition takes: the links stay pending, none runs.
    def chain(tx: Any) -> list[int]:
        links = [tx.create_task(MISSING, None, ownership=CONV, conversation_id=root)]
        for _ in range(depth):
            links.append(
                tx.create_task(
                    MISSING, None, ownership=owned(links[-1]), conversation_id=root
                )
            )
        return links

    links = rig.commit(chain)
    assert rig.sizes() == {"live": depth + 1, "busy": 1, "rooted": depth + 1}

    # Every link but the leaf ends: the leaf walks up every ended link.
    def end_links(tx: Any) -> None:
        rows = [tx.task(id).to_tree() for id in links[:-1]]
        for row in rows:
            tx.set_task(
                {
                    **row,
                    "state": {"status": "terminal", "outcome": {"status": "aborted"}},
                }
            )

    rig.commit(end_links)
    assert rig.sizes() == {"live": 1, "busy": 1, "rooted": 1}
    leaf = links[-1]
    rig.commit(
        lambda tx: tx.set_task(
            {
                **tx.task(leaf).to_tree(),
                "state": {"status": "terminal", "outcome": {"status": "aborted"}},
            }
        )
    )
    assert rig.sizes() == EMPTY
    assert rig.state()["idleMismatches"] == 0
    rig.idle(None).result(10)


def test_after_all_work_ended_nothing_more_is_kept_than_after_a_fresh_reopen(
    tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, "sqlite", tmp_path)
    root = rig.conversation(0)
    parent = rig.work("parent", root)
    for n in range(10):
        subagent_cycle(rig, root, parent, n)
    rig.end("parent", parent)
    ended = rig.sizes()
    second = reopen(rigs, rig, tmp_path)
    assert ended == second.sizes() == EMPTY


@KINDS
def test_a_task_may_wait_on_a_forgotten_ended_owner(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    rig = make(rigs, kind, tmp_path)
    root = rig.conversation(0)

    def tree(tx: Any) -> dict[str, int]:
        b = tx.create_task(WORK, {"name": "b"}, ownership=CONV, conversation_id=root)
        return {"b": b, "c": tx.create_conversation(owned(b)).id}

    t = rig.commit(tree)
    rig.quiet()
    rig.end("b", t["b"])
    waiter = rig.commit(
        lambda tx: tx.create_task(
            WAITER, {"on": [t["b"]]}, ownership=CONV, conversation_id=t["c"]
        )
    )
    assert rig.wait_task(waiter)["state"]["outcome"]["status"] == "completed"


# -- the DE28e graph over a subagent route ---------------------------------------


class _Graphs:
    def __init__(self) -> None:
        self.values: list[TaskGraph] = []

    def advance(self, call: Any, _context: Any) -> None:
        self.values.append(call.value)

    def end(self, _end: Any) -> None:
        pass


@KINDS
def test_the_task_graph_shows_a_subagent_route_and_forgets_it(
    kind: str, tmp_path: Path, rigs: list[Rig]
) -> None:
    """Parent -> tool task owning the child conversation -> the child's
    foreground and background work: each node names its conversation and
    owner, the tool lists the child; once the route's work ends only the
    parent and the background task remain."""
    rig = make(rigs, kind, tmp_path)
    root = rig.conversation(0)
    parent = rig.work("parent", root)
    graphs = _Graphs()
    observation = rig.scheduler.observe_task_graph(graphs)

    def create(tx: Any) -> tuple[int, int, int, int]:
        tool = tx.create_task(
            WORK, {"name": "tool"}, ownership=owned(parent), conversation_id=root
        )
        child = tx.create_conversation(owned(tool)).id
        inner = tx.create_task(
            WORK, {"name": "inner"}, ownership=CONV, conversation_id=child
        )
        bg = tx.create_task(
            WORK, {"name": "bg"}, ownership=CONV, conversation_id=child, background=True
        )
        return tool, child, inner, bg

    tool, child, inner, bg = rig.commit(create)
    rig.quiet()
    graphs.values.insert(0, observation.value)
    rig.eventually(lambda: str(bg) in graphs.values[-1].tasks)
    tasks = graphs.values[-1].thaw()["tasks"]

    def route(id: int) -> dict[str, Any]:
        node = tasks[str(id)]
        return {
            k: node.get(k)
            for k in ("conversationId", "owner", "background", "conversations")
        }

    assert route(parent) == {
        "conversationId": root,
        "owner": None,
        "background": False,
        "conversations": [],
    }
    assert route(tool) == {
        "conversationId": root,
        "owner": parent,
        "background": False,
        "conversations": [child],
    }
    assert route(inner) == {
        "conversationId": child,
        "owner": None,
        "background": False,
        "conversations": [],
    }
    assert route(bg) == {
        "conversationId": child,
        "owner": None,
        "background": True,
        "conversations": [],
    }
    rig.open(("tool", tool))
    rig.eventually(lambda: rig.status(tool) == "completing")
    assert (
        graphs.values[-1].thaw()["tasks"][str(tool)]["state"]["status"] == "completing"
    )
    rig.end("inner", inner)
    rig.wait_task(tool)
    rig.quiet()
    assert sorted(graphs.values[-1].tasks) == sorted([str(parent), str(bg)])
    assert rig.sizes() == {"live": 1, "busy": 1, "rooted": 1}
    observation.detach()
    rig.end("parent", parent)
