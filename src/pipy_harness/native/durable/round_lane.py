"""A parallel round's calls run beside each other (DE25e).

Pi durable v1.5.0 (f9a26365) starts every runnable task at once
(``scheduler.ts`` ``#invocations``), so the calls of a parallel tool round
run concurrently and complete in any order; the round still reads its
results in call order (``finishToolRound``, ``orderToolResults``).

The native main drain runs one invocation at a time. When it reserves a
run of a model-issued ``pi.tool`` task, it runs a **round lane** instead
of awaiting that run alone: the run keeps the main slot, and the lane
reserves the round's other admitted calls (unmarked ``pi.tool`` tasks of
the same generation answering the same assistant entry) into owned slots,
in call order, while fewer than ``ROUND_CONCURRENCY`` of its runs are
running. Every reservation is an ordinary reservation transaction on the
Session line with the lane's filter (``Lane.admits``), so each candidate
passes the checks the main slot applies. The lane ends once none of its
runs is running, and the main drain goes on as before: the generation
settles the round after every call ended, and no other work starts beside
a round.

A sequential round never has two admitted calls (its next call's task is
created after the previous one settled), so its calls stay one at a time.

The lane's runs hold owned slots (``_owned_invocations``): the publication
fence, ``_holds``, close, pause and ``wake()`` cover them as they cover
parked runs, and ``run_slots.lanes`` counts them as main invocations, so
an owner's cancellation intent wakes their watchers. A lane run that
starts an awaited wait parks like the main run (``background_lane.park``);
a parked foreground run holds its conversation, so the lane then starts no
further call of its round.
"""

from __future__ import annotations

import asyncio
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from .scheduler import TaskScheduler, _Invocation

Tree = dict[str, Any]

# Pi starts every call of a round at once. Each running call holds a worker
# thread of its own, so native bounds a round's concurrent calls; a later
# call starts when an earlier one ends (declared deviation, DE25e).
ROUND_CONCURRENCY = 8

# Per scheduler: the lane runs in owned slots that have not retired or
# parked, with their round. Changed under the scheduler's guard.
_POOLED: weakref.WeakKeyDictionary[TaskScheduler, dict[_Invocation, Lane]] = (
    weakref.WeakKeyDictionary()
)
# Lane runs the main drain no longer awaits (after a park): kept until they
# end. Only the phase host changes it.
_DETACHED: set[asyncio.Future[None]] = set()


@dataclass(frozen=True, slots=True)
class Lane:
    """The round a lane runs: the generation that owns its calls and the
    assistant entry they answer."""

    parent: int
    assistant: int

    def admits(self, row: Tree) -> bool:
        """An unmarked model-issued call of this round."""
        return _round(row) == self


def _round(row: Tree) -> Lane | None:
    """The round of an unmarked model-issued call, else ``None``."""
    from .generation_tasks import TOOL_NAME

    value, owner = row["input"], row.get("owner")
    if (
        row["kind"] != TOOL_NAME
        or row["abortRequested"]
        or type(owner) is not int
        or type(value) is not dict
        or value.get("kind") != "model"
        or type(value.get("assistant")) is not int
    ):
        return None
    return Lane(owner, value["assistant"])


def claim(scheduler: TaskScheduler, invocation: _Invocation, lane: Lane) -> None:
    """A reserved call of the lane, in its owned slot; under the guard."""
    scheduler._owned_invocations[invocation.task_id] = invocation
    _POOLED.setdefault(scheduler, {})[invocation] = lane


def pooled(scheduler: TaskScheduler) -> tuple[_Invocation, ...]:
    """The lane runs in owned slots; under the guard."""
    return tuple(_POOLED.get(scheduler, ()))


def rounds(scheduler: TaskScheduler) -> list[tuple[int, Lane]]:
    """The conversation and round of every lane run; under the guard."""
    return [(i.conversation_id, lane) for i, lane in _POOLED.get(scheduler, {}).items()]


def full(scheduler: TaskScheduler, row: Tree) -> bool:
    """Whether ``row`` is a call of a round that runs the bound already;
    under the guard."""
    lane = _round(row)
    if lane is None:
        return False
    found = _POOLED.get(scheduler, {})
    return sum(1 for other in found.values() if other == lane) >= ROUND_CONCURRENCY


def unpool(scheduler: TaskScheduler, invocation: _Invocation) -> bool:
    """Whether ``invocation`` was a lane run (it no longer is); under the
    guard."""
    found = _POOLED.get(scheduler)
    if found is None or invocation not in found:
        return False
    del found[invocation]
    return True


def _lane(scheduler: TaskScheduler, invocation: _Invocation) -> Lane | None:
    """The round of a run of a model-issued call, else ``None``."""
    if invocation.execution.mode != "run":
        return None
    with scheduler._guard:
        record = scheduler._index.get(invocation.task_id)
    return None if record is None else _round(record.to_tree())


async def execute(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    """The main drain's run of ``invocation``: with the other calls of its
    round when it is a model-issued call, else as before."""
    from .background_lane import execute as run
    from .background_lane import retained

    lane = _lane(scheduler, invocation)
    if lane is None:
        await run(scheduler, invocation)
        return
    with scheduler._guard:
        # Every lane run holds an owned slot, so the lane can leave the
        # main drain while its runs go on.
        if scheduler._invocation is not invocation:
            raise RuntimeError("A round lane starts from the main slot")
        scheduler._invocation = None
        claim(scheduler, invocation, lane)
    runs: dict[asyncio.Future[None], _Invocation] = {
        asyncio.ensure_future(_call(scheduler, invocation)): invocation
    }
    # The resume that started this pass may have consumed the host's alarm.
    scheduler._reoffer_consumed_alarm()
    failures: list[BaseException] = []
    try:
        while runs:
            if not failures and await _advance(scheduler, lane, runs):
                _detach(scheduler, runs)
                runs = {}
                break
            woken: asyncio.Future[Any] = asyncio.ensure_future(scheduler._wake.wait())
            try:
                done, _ = await asyncio.wait(
                    (*runs, woken), return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                woken.cancel()
            # A wake (a commit, a due sleeper) may let the lane start a
            # call: the next pass reserves again.
            scheduler._wake.clear()
            scheduler._reoffer_consumed_alarm()
            for future in done:
                runs.pop(future, None)
                if future is not woken and not future.cancelled():
                    error = future.exception()
                    if error is not None:
                        failures.append(error)
            with scheduler._guard:
                needed = retained(scheduler)
            if needed and runs:
                # A parked run (of this round or any other) waits for work
                # only the main drain runs (DE31j): the lane's runs go on in
                # their owned slots without it.
                _detach(scheduler, runs)
                runs = {}
    finally:
        # The main drain's failure boundary: every run the lane still
        # awaits retires or parks before the drain goes on or fails.
        results = await asyncio.gather(*runs, return_exceptions=True)
        failures += [e for e in results if isinstance(e, BaseException)]
    if failures:
        raise failures[0]


def _terminal(scheduler: TaskScheduler, id: int) -> bool:
    """Whether a task ended, as far as the mirror says; under the guard."""
    record = scheduler._index.get(id)
    return (
        record is None
        or cast("Tree", record.to_tree())["state"]["status"] == "terminal"
    )


def _startable(scheduler: TaskScheduler, lane: Lane) -> bool:
    """Whether a reservation may start a call of the round: it runs fewer
    than the bound, and a call outside every slot is pending, sleeping or
    waits until a deadline (a reservation arms it, as the main drain's does) or
    waited for tasks that ended. Reads the
    scheduler's mirror only, so a wake (any commit) costs no reservation
    transaction while every call runs."""
    from .released_work import wait_ended

    with scheduler._guard:
        running = _POOLED.get(scheduler, {})
        if sum(1 for other in running.values() if other == lane) >= ROUND_CONCURRENCY:
            return False
        # The round's current calls: an operator's retry replaces a call
        # with a new task while the round runs.
        for id, record in scheduler._index.items():
            row: Tree = cast("Tree", record.to_tree())
            if (
                id not in scheduler._owned_invocations
                and lane.admits(row)
                and (
                    row["state"]["status"] in ("pending", "sleeping")
                    or "until" in row["state"]
                    or row["state"]["status"] == "waiting"
                    and wait_ended(
                        row["state"],
                        (_terminal(scheduler, on) for on in row["state"]["on"]),
                    )
                )
            ):
                return True
    return False


async def _advance(
    scheduler: TaskScheduler, lane: Lane, runs: dict[asyncio.Future[None], _Invocation]
) -> bool:
    """Start the round's next calls. Whether the lane must leave the main
    drain: work below a parked call goes on beside this round, and only the
    main drain runs it (``released_work``)."""
    from .released_work import lane_released

    if _startable(scheduler, lane):
        await _fill(scheduler, lane, runs)
    with scheduler._guard:
        return bool(runs) and lane_released(scheduler, lane)


async def _fill(
    scheduler: TaskScheduler, lane: Lane, runs: dict[asyncio.Future[None], _Invocation]
) -> None:
    """Reserve the round's next calls while it runs fewer than the bound."""
    while True:
        child = await scheduler._reserve_in(None, lane)
        if child is None:
            return
        runs[asyncio.ensure_future(_call(scheduler, child))] = child


def _detach(
    scheduler: TaskScheduler, runs: dict[asyncio.Future[None], _Invocation]
) -> None:
    """The main drain stops awaiting these lane runs; they retire on their
    own, as a parked run does (``_execute`` already fails the Session with a
    run's failure)."""

    def ended(future: asyncio.Future[None]) -> None:
        _DETACHED.discard(future)
        if not future.cancelled():
            future.exception()
        scheduler._wake.set()

    for future in runs:
        _DETACHED.add(future)
        future.add_done_callback(ended)


async def _call(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    """A lane run in its owned slot, until it retires or parks."""
    from .background_lane import execute as run

    try:
        await run(scheduler, invocation)
    finally:
        with scheduler._guard:
            unpool(scheduler, invocation)
        scheduler._wake.set()
