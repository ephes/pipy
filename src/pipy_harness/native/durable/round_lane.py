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
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .scheduler import TaskScheduler, _Invocation

Tree = dict[str, Any]

# Pi starts every call of a round at once. Each running call holds a worker
# thread of its own, so native bounds a round's concurrent calls; a later
# call starts when an earlier one ends (declared deviation, DE25e).
ROUND_CONCURRENCY = 8

# Per scheduler: the lane runs in owned slots that have not retired or
# parked. Changed under the scheduler's guard.
_POOLED: weakref.WeakKeyDictionary[TaskScheduler, set[_Invocation]] = (
    weakref.WeakKeyDictionary()
)


@dataclass(frozen=True, slots=True)
class Lane:
    """The round a lane runs: the generation that owns its calls and the
    assistant entry they answer."""

    parent: int
    assistant: int

    def admits(self, row: Tree) -> bool:
        """An unmarked model-issued call of this round."""
        from .generation_tasks import TOOL_NAME

        value = row["input"]
        return (
            row["kind"] == TOOL_NAME
            and row.get("owner") == self.parent
            and not row["abortRequested"]
            and type(value) is dict
            and value.get("kind") == "model"
            and value.get("assistant") == self.assistant
        )

    def claim(self, scheduler: TaskScheduler, invocation: _Invocation) -> None:
        """A reserved call of the lane; under the guard."""
        _POOLED.setdefault(scheduler, set()).add(invocation)


def pooled(scheduler: TaskScheduler) -> tuple[_Invocation, ...]:
    """The lane runs in owned slots; under the guard."""
    return tuple(_POOLED.get(scheduler, ()))


def unpool(scheduler: TaskScheduler, invocation: _Invocation) -> bool:
    """Whether ``invocation`` was a lane run (it no longer is); under the
    guard."""
    found = _POOLED.get(scheduler)
    if found is None or invocation not in found:
        return False
    found.discard(invocation)
    return True


def _lane(scheduler: TaskScheduler, invocation: _Invocation) -> Lane | None:
    """The round of a run of a model-issued call, else ``None``."""
    if invocation.execution.mode != "run":
        return None
    with scheduler._guard:
        record = scheduler._index.get(invocation.task_id)
    if record is None:
        return None
    row = record.to_tree()
    owner, value = row.get("owner"), row["input"]
    if type(owner) is not int or type(value) is not dict:
        return None
    assistant = value.get("assistant")
    lane = Lane(owner, assistant) if type(assistant) is int else None
    return lane if lane is not None and lane.admits(row) else None


async def execute(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    """The main drain's run of ``invocation``: with the other calls of its
    round when it is a model-issued call, else as before."""
    from .background_lane import execute as run

    lane = _lane(scheduler, invocation)
    if lane is None:
        await run(scheduler, invocation)
        return
    running: set[asyncio.Future[None]] = {
        asyncio.ensure_future(run(scheduler, invocation))
    }
    failures: list[BaseException] = []
    try:
        while running:
            if not failures:
                await _fill(scheduler, lane, running)
            done, running = await asyncio.wait(
                running, return_when=asyncio.FIRST_COMPLETED
            )
            for future in done:
                error = None if future.cancelled() else future.exception()
                if error is not None:
                    failures.append(error)
    finally:
        # The main drain's failure boundary: every run of the lane retires
        # or parks before the drain goes on or fails.
        ended = await asyncio.gather(*running, return_exceptions=True)
        failures += [e for e in ended if isinstance(e, BaseException)]
    if failures:
        raise failures[0]


async def _fill(
    scheduler: TaskScheduler, lane: Lane, running: set[asyncio.Future[None]]
) -> None:
    """Reserve the round's next calls while fewer than the bound run."""
    while len(running) < ROUND_CONCURRENCY:
        child = await scheduler._reserve_in(None, lane)
        if child is None:
            return
        running.add(asyncio.ensure_future(_call(scheduler, child)))


async def _call(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    """A lane run in its owned slot, until it retires or parks."""
    from .background_lane import execute as run

    try:
        await run(scheduler, invocation)
    finally:
        with scheduler._guard:
            unpool(scheduler, invocation)
