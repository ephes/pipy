"""Work below a parked tool call runs without its caller (Pi 1.6).

Pi durable 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55) runs every
runnable task at once, so the nested calls a tool started without waiting
(``executeTool`` with ``wait: false``) and the subagents it created go on
while the tool is parked (``harness-park-children.test.ts``). The native
scheduler runs a call's nested calls on the call's own drain (DE24b), and a
parked call has none. So the main drain reserves the work below a parked call,
its **released** work, and moves each run to an owned slot at once: the main
slot stays free for the caller's own wake and for the rest of the session.

* A nested call runs beside everything else, at most ``BESIDE`` of one
  caller's at a time.
* A round's calls run as a round lane the main drain does not await.
* Any other run (a subagent's generation) holds its own conversation, so that
  conversation's work keeps its order; a background task holds none.

A running round and a parked run hold back the other work of their
conversation, and a run that awaits a conversation reserves its work itself
(``background_lane.held``); released work below that conversation is left to
the main drain either way (``free``), since the awaiting drain may be running
the very call that waits for it. When a parked call wakes, its run takes over the
nested calls that still live (``adopt``); one that ends lets those that sleep
or slept clean up first (``end_left_behind``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, cast

from .generation_tasks import is_nested, tool_row

if TYPE_CHECKING:
    from .ordinary_ownership import _AsyncOwnedLive, _Conversation, _Task
    from .round_lane import Lane
    from .scheduler import TaskRuntime, TaskScheduler, _Invocation
    from .session_core import AsyncTx

Tree = dict[str, Any]

# Pi starts every nested call at once. Each running call holds a worker thread
# of its own, so native bounds how many calls of one caller run beside each
# other; a later one starts when an earlier one ends (as a round's, DE25e).
BESIDE = 8


def _phase(row: Tree) -> object:
    checkpoint = row["state"].get("checkpoint")
    return checkpoint.get("phase") if type(checkpoint) is dict else None


def parked_call(row: Tree) -> bool:
    """A tool call that sleeps or waits, or one whose wake was cut off before
    its tool ran."""
    return (
        tool_row(row)
        and row["state"]["status"] in ("sleeping", "waiting", "pending")
        and _phase(row) == "parked"
    )


def all_parked(scheduler: TaskScheduler, on: list[int]) -> bool | None:
    """Whether every one of the tasks sleeps or waits (Pi ``parkedStatus`` of
    their ``pi.live`` slots); ``None`` while one runs or will."""
    with scheduler._guard:
        for id in on:
            record = scheduler._index.get(id)
            status = "terminal" if record is None else record.to_tree()["state"]
            status = status if type(status) is str else cast(Tree, status)["status"]
            if status not in ("sleeping", "waiting"):
                return False if status in ("completing", "terminal") else None
    return True


def keeps_children(row: Tree) -> bool:
    """Pi ``keepsChildren``: a restart does not abandon the children of a tool
    call that was not running its tool, whatever its replay policy."""
    return tool_row(row) and _phase(row) in ("call", "parked")


def wait_ended(state: Tree, ended: Iterable[bool]) -> bool:
    """Whether a wait is over, given which of its tasks are terminal: with
    ``any`` one of them, else all."""
    found = list(ended)
    return all(found) or (state["policy"] == "any" and any(found))


def parks(current: Tree, state: Tree | None) -> bool:
    """A tool call that parks on its nested calls (``tool_parks`` checked
    them)."""
    return (
        tool_row(current)
        and type(state) is dict
        and state.get("status") == "waiting"
        and _phase({"state": state}) == "parked"
    )


def wakes(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    row: Tree,
    ownership: _AsyncOwnedLive | None,
) -> bool:
    """Whether a due task's state lets it run now."""
    from .scheduler import _ordinary

    state = row["state"]
    if state["status"] != "waiting":
        return state["status"] in ("pending", "sleeping")
    if _ordinary(row):
        assert ownership is not None
        return ownership.waiting_ready(row["id"], any_of=state["policy"] == "any")
    if parked_call(row):
        from .signals import expired

        on = (scheduler._has_ended(tx, id) for id in state["on"])
        return expired(state, scheduler._now()) or wait_ended(state, on)
    # Reconciliation has inspected this round on this revision.
    with scheduler._guard:
        scheduler._refused_rounds.add(row["id"])
    return False


def free(
    id: int,
    parked: set[int],
    tasks: Mapping[int, _Task],
    conversations: Mapping[int, _Conversation],
    below: int | None = None,
) -> bool:
    """Whether walking up from the task reaches a parked call (before the
    conversation ``below``, if given)."""
    if not parked:
        return False
    seen: set[int] = set()
    node: int | None = id
    while node is not None and node not in seen:
        seen.add(node)
        task = tasks.get(node)
        if task is None:
            return False
        node = task.owner
        if node is None:
            if task.conversation == below:
                return False
            scope = conversations.get(task.conversation)
            node = None if scope is None else scope.owner
        if node in parked:
            return True
    return False


def needed(scheduler: TaskScheduler) -> set[int]:
    """The released work below a run that has a slot: a run may wait for a
    nested call that is parked on it, so a pause keeps it going (``apause``
    waits for the run to retire); under the guard."""
    if not scheduler._owned_invocations:
        return set()
    rows, parked = _view(scheduler)
    if not parked:
        return set()
    edges, scopes = scheduler._chains.edges, scheduler._conversation_scopes
    running = set(scheduler._owned_invocations)
    return {
        id
        for id, row in rows.items()
        if row["state"]["status"] != "terminal"
        and id not in running
        and free(id, parked, edges, scopes)
        # Walking up from it also reaches a run.
        and free(id, running, edges, scopes)
    }


def _view(scheduler: TaskScheduler) -> tuple[dict[int, Tree], set[int]]:
    """The mirror's rows and its parked calls; under the guard."""
    rows = {id: cast(Tree, r.to_tree()) for id, r in scheduler._index.items()}
    return rows, {id for id, row in rows.items() if parked_call(row)}


def waiting(scheduler: TaskScheduler) -> bool:
    """Whether released work lives outside every slot, which only the main
    drain reserves; under the guard."""
    rows, parked = _view(scheduler)
    return any(
        row["state"]["status"] != "terminal"
        and id not in scheduler._owned_invocations
        and free(id, parked, scheduler._chains.edges, scheduler._conversation_scopes)
        for id, row in rows.items()
    )


def released(scheduler: TaskScheduler, id: int) -> bool:
    """Whether the task is released work; under the guard."""
    _, parked = _view(scheduler)
    return free(id, parked, scheduler._chains.edges, scheduler._conversation_scopes)


def full(scheduler: TaskScheduler, owner: int, among: set[int] | None = None) -> bool:
    """Whether the bound of ``owner``'s nested calls (those of ``among``) run
    beside each other already."""
    with scheduler._guard:
        edges = scheduler._chains.edges
        running = sum(
            1
            for id in scheduler._owned_invocations
            if (among is None or id in among)
            and id in edges
            and edges[id].owner == owner
        )
    return running >= BESIDE


def runs_below(scheduler: TaskScheduler, row: Tree) -> bool:
    """Whether a nested call is left to its running caller's drain, or waits
    for another call of its caller to end (``full``)."""
    owner = cast(int, row["owner"])
    with scheduler._guard:
        if owner in scheduler._owned_invocations:
            return True
    return full(scheduler, owner)


def joins(scheduler: TaskScheduler, owner: _Invocation, row: Tree) -> bool:
    """Whether the drain of ``owner``, which awaits the conversation, may run
    a nested call of a parked caller there, beside its other work."""
    if runs_below(scheduler, row):
        return False
    with scheduler._guard:
        owner.beside.add(row["id"])
    return True


async def execute(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    """The main drain's run of ``invocation``: released work leaves the main
    slot at once; everything else runs as before."""
    from . import background_lane, round_lane

    with scheduler._guard:
        record = scheduler._index.get(invocation.task_id)
        beside = invocation.execution.mode == "run" and released(
            scheduler, invocation.task_id
        )
    row = None if record is None else cast(Tree, record.to_tree())
    if row is None or not beside or (tool_row(row) and not is_nested(row)):
        await round_lane.execute(scheduler, invocation)
        return
    # Background work runs beside its conversation, as anywhere else.
    hold = not is_nested(row) and row["background"] is not True
    background_lane.release(scheduler, invocation, hold=hold)


def lane_released(scheduler: TaskScheduler, lane: Lane) -> bool:
    """Whether a round lane must not keep the main drain: the round itself or
    other work outside the slots is released; under the guard."""
    return released(scheduler, lane.parent) or waiting(scheduler)


# -- a woken caller and its nested calls ----------------------------------------


async def _live_nested(tx: AsyncTx, owner: int) -> list[Tree]:
    from .scheduler import _tasks
    from .tool_graph import nested_child, overlay

    return [
        row
        for row in overlay(await _tasks(tx), tx)
        if nested_child(row, owner) and row["state"]["status"] != "terminal"
    ]


async def adopt(runtime: TaskRuntime) -> None:
    """A woken run's nested calls that still live keep running, on its own
    drain (Pi's run on their own)."""
    scheduler, invocation = runtime._scheduler, runtime._invocation

    async def read(tx: AsyncTx, _current: Tree) -> list[int]:
        return [row["id"] for row in await _live_nested(tx, runtime.task_id)]

    live: list[int] = await scheduler._gated(invocation, read)
    for id in sorted(live):
        start(scheduler, invocation, id)


def start(scheduler: TaskScheduler, owner: _Invocation, id: int) -> None:
    """Run a nested call the tool does not wait for on its caller's drain."""
    with scheduler._guard:
        owner.started.add(id)
    scheduler._start_owned_drain(owner, id, nested=True, beside=True)


async def _below(tx: AsyncTx, owner: int) -> list[Tree]:
    """Every live nested call below the task, a caller before its own."""
    found = []
    for row in await _live_nested(tx, owner):
        found += [row, *await _below(tx, row["id"])]
    return found


async def slept_below(tx: AsyncTx, owner: int) -> bool:
    """Whether a live nested call below the task sleeps or slept."""
    return any(slept(row) for row in await _below(tx, owner))


async def end_left_behind(runtime: TaskRuntime) -> None:
    """Abort the nested calls the ending call leaves behind and that sleep or
    slept, and wait until they ended: outside work may go on for them, so their
    own abort runs, with the tool's ``cancel`` (Pi ``settle`` aborts every live
    nested call; native ends the others in the caller's commit, DE24c)."""
    from .ordinary_abort import _mark_row

    scheduler, invocation = runtime._scheduler, runtime._invocation

    async def mark(tx: AsyncTx, _current: Tree) -> list[int]:
        roots = []
        for row in await _live_nested(tx, runtime.task_id):
            subtree = [row, *await _below(tx, row["id"])]
            if not any(slept(each) for each in subtree):
                continue
            roots.append(row["id"])
            for each in subtree:
                if not each["abortRequested"]:
                    _mark_row(tx, each)
        return roots

    roots: list[int] = await scheduler._gated(invocation, mark)
    for id in roots:
        scheduler._start_owned_drain(invocation, id)
    if roots:
        await asyncio.gather(*(runtime._joined(id) for id in roots))


def slept(row: Tree) -> bool:
    """Whether outside work may go on for a call: it sleeps, or it woke."""
    checkpoint = row["state"].get("checkpoint", {})
    return _phase(row) == "parked" or "wake" in checkpoint


__all__ = ["BESIDE"]
