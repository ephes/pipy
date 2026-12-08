"""Background invocations beside the main conversation (DE31i).

Pi durable v1.5.0 (f9a26365) runs every reserved task side by side
(``scheduler.ts`` ``#invocations``), so example 22's reporters wait for
their subagents while the main agent answers. The native scheduler has one
main slot: the main drain runs one invocation and awaits it (DE31f decision
57 recorded that a waiting reporter therefore held the main conversation).

The smallest step that frees it: a **background** invocation (a task with
``background: true``, run mode) that holds the main slot and starts an
awaited wait (``conversation_drain.awaiting``) **parks**. Under the
scheduler's guard it moves from the main slot to an owned slot
(``_owned_invocations``, which ``_holds``, the invocation gate, close and
``wake()`` already read), and the main drain stops awaiting its execution
and reserves the next work. The parked invocation keeps running on the phase
host: its owned drain runs the work it waits for, and after the wait its
phase continues; it never takes the main slot back and retires through the
same ``_execute`` path. A published mark reaches it through the awaited
drain's mark listener (``conversation_drain._marks``), as a child run's.

While a parked invocation waits, the main drain does not reserve the tasks
of the scopes it awaits (``held``): they belong to its owned drain, so a
child's provider request never takes the main slot. Every reservation stays
a transaction on the Session line (the single writer), and parking writes
nothing: a crash leaves the reporter ``running`` exactly as before, and
recovery reruns it.
"""

from __future__ import annotations

import asyncio
import weakref
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .ordinary_ownership import _AsyncOwnedLive
    from .scheduler import TaskScheduler, _Invocation
    from .session_core import AsyncTx

# Invocations the main drain runs through ``execute``, with the event that
# detaches them. Only the phase host changes it.
_DETACH: dict[_Invocation, asyncio.Event] = {}
# Per scheduler: the parked invocations that have not retired. Changed under
# the scheduler's guard.
_PARKED: weakref.WeakKeyDictionary[TaskScheduler, set[_Invocation]] = (
    weakref.WeakKeyDictionary()
)


async def execute(scheduler: TaskScheduler, invocation: _Invocation) -> None:
    """The main drain's ``_execute``: return when the invocation retires,
    or as soon as it parks (its execution then continues on its own)."""
    detach = _DETACH[invocation] = asyncio.Event()
    run = asyncio.ensure_future(scheduler._execute(invocation))
    parked = asyncio.ensure_future(detach.wait())
    try:
        await asyncio.wait((run, parked), return_when=asyncio.FIRST_COMPLETED)
    except BaseException:
        if not detach.is_set():
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
            _DETACH.pop(invocation, None)
        raise
    finally:
        parked.cancel()
    if run.done():
        _DETACH.pop(invocation, None)
        run.result()  # the main drain's failure boundary, as before
        return

    def retired(done: asyncio.Future[None]) -> None:
        _DETACH.pop(invocation, None)
        with scheduler._guard:
            _PARKED.get(scheduler, set()).discard(invocation)
        if not done.cancelled():
            # ``_execute`` already failed the Session with it.
            done.exception()
        # The main drain stays alive while a parked invocation runs.
        scheduler._wake.set()

    run.add_done_callback(retired)


def park(scheduler: TaskScheduler, owner: _Invocation) -> None:
    """Called on the phase host when ``owner`` starts an awaited wait: a
    background run in the main slot leaves it for an owned slot."""
    from .conversation_drain import _reserved

    detach = _DETACH.get(owner)
    if detach is None or detach.is_set():
        return
    with scheduler._guard:
        record = scheduler._index.get(owner.task_id)
        if (
            scheduler._invocation is not owner
            or record is None
            or record.to_tree()["background"] is not True
            or owner.execution.mode != "run"
        ):
            return
    # Subscribe the mark listener before the move, so a mark published on
    # either side of it is fenced: by ``_observe`` while the invocation is
    # the main run (then it stays there), by ``_marks`` once it is owned.
    _reserved(scheduler, owner.task_id)
    with scheduler._guard:
        if (
            scheduler._invocation is not owner
            or owner.ended
            or owner.mark_published
            or scheduler._owner._line_sealed
        ):
            return
        scheduler._invocation = None
        scheduler._owned_invocations[owner.task_id] = owner
        _PARKED.setdefault(scheduler, set()).add(owner)
    detach.set()
    scheduler._wake.set()


async def held(
    scheduler: TaskScheduler, tx: AsyncTx, ownership: _AsyncOwnedLive | None
) -> set[int]:
    """The tasks of the scopes parked invocations await: only their owned
    drains reserve them, never the main drain."""
    from .conversation_drain import _AWAITED
    from .ordinary_ownership import _capture_async

    with scheduler._guard:
        awaited = [
            key
            for owner in _PARKED.get(scheduler, ())
            if not owner.ended and not owner.mark_published
            for key in _AWAITED.get(owner, ())
        ]
    if not awaited:
        return set()
    if ownership is None:
        ownership = await _capture_async(tx)
    scope: set[int] = set()
    for cid, crossing in awaited:
        scope.update(ownership.conversation_targets(cid, background=crossing))
    return scope


def parked(scheduler: TaskScheduler) -> tuple[_Invocation, ...]:
    """The parked invocations; under the guard (tests, diagnostics)."""
    return tuple(_PARKED.get(scheduler, ()))
