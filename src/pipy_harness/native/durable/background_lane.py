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

A parked run may also wait for work in its own conversation or in an
ownerless one (DE31j, ``beside``). Nothing registers such a scope for its
owned drain: the main drain runs that work beside it, as it runs any
conversation's work. Only a background run the main drain executes can do
that: a foreground run, or one that cannot park, would wait for work only
the slot it holds could run, so the wait refuses ``not_supported`` (DE31k).
A pause retains that work (``retained``): ``apause`` disables dispatch and
waits for every run to retire, so the paused main drain still reserves the
tasks of the scopes such waits are for, and nothing else (``held``).
"""

from __future__ import annotations

import asyncio
import weakref
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, TypeVar, cast

if TYPE_CHECKING:
    from .ordinary_ownership import _AsyncOwnedLive
    from .scheduler import TaskScheduler, _Invocation
    from .session_core import AsyncTx

T = TypeVar("T")

# Invocations the main drain runs through ``execute``, with the event that
# detaches them. Only the phase host changes it.
_DETACH: dict[_Invocation, asyncio.Event] = {}
# Per scheduler: the parked invocations that have not retired. Changed under
# the scheduler's guard.
_PARKED: weakref.WeakKeyDictionary[TaskScheduler, set[_Invocation]] = (
    weakref.WeakKeyDictionary()
)
# The conversations parked invocations wait for beside the main drain
# (DE31j), and whether the scope crosses background tasks, with a count per
# wait. Changed under the scheduler's guard.
_BESIDE: dict[_Invocation, Counter[tuple[int, bool]]] = {}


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


def parkable(scheduler: TaskScheduler, owner: _Invocation) -> bool:
    """Whether ``owner`` is parked, or would park at its next wait: a
    background run the main drain executes in the main slot."""
    detach = _DETACH.get(owner)
    if detach is None:
        return False
    with scheduler._guard:
        if detach.is_set():
            return owner in _PARKED.get(scheduler, ())
        record = scheduler._index.get(owner.task_id)
        return (
            scheduler._invocation is owner
            and record is not None
            and record.to_tree()["background"] is True
            and owner.execution.mode == "run"
        )


def park(scheduler: TaskScheduler, owner: _Invocation) -> bool:
    """Called on the phase host when ``owner`` starts an awaited wait: a
    background run in the main slot leaves it for an owned slot. Whether
    the run is parked afterwards."""
    from .conversation_drain import _reserved

    detach = _DETACH.get(owner)
    if detach is None:
        return False
    if detach.is_set():
        return True
    if not parkable(scheduler, owner):
        return False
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
            return False
        scheduler._invocation = None
        scheduler._owned_invocations[owner.task_id] = owner
        _PARKED.setdefault(scheduler, set()).add(owner)
    detach.set()
    scheduler._wake.set()
    return True


async def served(tx: AsyncTx, task_id: int, conversation_id: int) -> bool:
    """Whether the main drain serves a parked run's wait on the
    conversation (DE31j): the task's own conversation or an ownerless one.
    Called for a conversation the owned drain does not reach."""
    me = await tx.task(task_id)
    if me is None:
        return False
    if cast("dict[str, Any]", me.to_tree())["conversationId"] == conversation_id:
        return True
    found = await tx.conversation(conversation_id)
    return found is not None and "owner" not in cast("dict[str, Any]", found.to_tree())


async def beside(
    scheduler: TaskScheduler,
    owner: _Invocation,
    conversation_id: int,
    wait: Callable[[], Awaitable[T]],
    *,
    background: bool = False,
) -> T:
    """Run ``wait`` parked, while the main drain runs the work it waits for
    in the conversation's scope (DE31j), also while paused. A run that
    cannot park refuses: nothing else would run it."""
    from .product_values import DurableProductError

    if not park(scheduler, owner):
        scheduler._check(owner)
        raise DurableProductError("not_supported")
    key = (conversation_id, background)
    with scheduler._guard:
        _BESIDE.setdefault(owner, Counter())[key] += 1
    scheduler._wake.set()  # a paused main drain may reserve again
    try:
        return await wait()
    finally:
        with scheduler._guard:
            counts = _BESIDE[owner]
            counts[key] -= 1
            if counts[key] == 0:
                del counts[key]
            if not counts:
                del _BESIDE[owner]


def _beside(scheduler: TaskScheduler) -> list[tuple[int, bool]]:
    """The scopes live parked runs wait for beside the main drain; under
    the guard."""
    return [
        key
        for owner in _PARKED.get(scheduler, ())
        if not owner.ended and not owner.mark_published
        for key in _BESIDE.get(owner, ())
    ]


def retained(scheduler: TaskScheduler) -> bool:
    """Whether a paused main drain still reserves: a parked run waits for
    work only it runs (``_can_dispatch``); under the guard."""
    return bool(_beside(scheduler))


async def held(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    ownership: _AsyncOwnedLive | None,
    rows: list[dict[str, Any]],
) -> set[int]:
    """The tasks the main drain does not reserve: those of the scopes parked
    invocations await, which only their owned drains reserve, and, while
    paused, every task outside the scopes parked runs wait for beside it."""
    from .conversation_drain import _AWAITED
    from .ordinary_ownership import _capture_async

    with scheduler._guard:
        awaited = [
            key
            for owner in _PARKED.get(scheduler, ())
            if not owner.ended and not owner.mark_published
            for key in _AWAITED.get(owner, ())
        ]
        paused = not scheduler._enabled
        served = _beside(scheduler) if paused else []
    if not awaited and not paused:
        return set()
    if ownership is None:
        ownership = await _capture_async(tx)
    scope: set[int] = set()
    for cid, crossing in awaited:
        scope.update(ownership.conversation_targets(cid, background=crossing))
    if paused:
        retain: set[int] = set()
        for cid, crossing in served:
            retain.update(ownership.conversation_targets(cid, background=crossing))
        scope.update(row["id"] for row in rows if row["id"] not in retain)
    return scope


def parked(scheduler: TaskScheduler) -> tuple[_Invocation, ...]:
    """The parked invocations; under the guard (tests, diagnostics)."""
    return tuple(_PARKED.get(scheduler, ()))
