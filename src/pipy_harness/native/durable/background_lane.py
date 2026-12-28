"""Background invocations beside the main conversation (DE31i).

Pi durable v1.5.0 (f9a26365) runs every reserved task side by side
(``scheduler.ts`` ``#invocations``), so example 22's reporters wait for
their subagents while the main agent answers. The native scheduler has one
main slot: the main drain runs one invocation and awaits it (DE31f decision
57 recorded that a waiting reporter therefore held the main conversation).

The smallest step that frees it: an invocation (run mode; DE31i parked
only ``background: true`` tasks, DE31k foreground ones too) that holds the
main slot and starts an awaited wait (``conversation_drain.awaiting``)
**parks**. Under the
scheduler's guard it moves from the main slot to an owned slot
(``_owned_invocations``, which ``_holds``, the invocation gate, close and
``wake()`` already read), and the main drain stops awaiting its execution
and reserves the next work. The parked invocation keeps running on the phase
host: its owned drain runs the work it waits for, and after the wait its
phase continues; it never takes the main slot back and retires through the
same ``_execute`` path. ``_observe`` fences a published mark in every
slot (``run_slots``, DE31k), so a mark reaches it as it reaches a child run.
While a parked **foreground** run lives, the main drain leaves its
conversation's foreground scope alone (``_HOLDS``), so that conversation's
work keeps its order while other conversations run beside it (DE31k).

While a parked invocation waits, the main drain does not reserve the tasks
of the scopes it awaits (``held``): they belong to its owned drain, so a
child's provider request never takes the main slot. Every reservation stays
a transaction on the Session line (the single writer), and parking writes
nothing: a crash leaves the reporter ``running`` exactly as before, and
recovery reruns it.

A parked run may also wait for work in an ownerless conversation, and a
background one in its own conversation (DE31j, ``beside``). Nothing
registers such a scope for its owned drain: the main drain runs that work
beside it, as it runs any conversation's work. A run that cannot park, or
a foreground run's wait on its own conversation (whose scope holds the run
itself), refuses ``not_supported``.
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
    from . import round_lane
    from .ordinary_ownership import _AsyncOwnedLive
    from .scheduler import TaskScheduler, _Invocation
    from .session_core import AsyncTx

T = TypeVar("T")

# Invocations the main drain runs through ``execute``, with the event that
# detaches them. Only the phase host changes it.
_DETACH: dict[_Invocation, asyncio.Event] = {}
# The runs the main drain no longer awaits, kept until they end. Only the
# phase host changes it.
_RUNS: set[asyncio.Future[None]] = set()
# Per scheduler: the parked invocations that have not retired. Changed under
# the scheduler's guard.
_PARKED: weakref.WeakKeyDictionary[TaskScheduler, set[_Invocation]] = (
    weakref.WeakKeyDictionary()
)
# Parked foreground invocations and their conversation, whose foreground
# scope the main drain leaves alone until they retire (DE31k). Changed under
# the scheduler's guard.
_HOLDS: dict[_Invocation, int] = {}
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

    _leave(scheduler, invocation, run)


def _leave(
    scheduler: TaskScheduler, invocation: _Invocation, run: asyncio.Future[None]
) -> None:
    """The main drain no longer awaits ``run``: it ends on its own."""

    def retired(done: asyncio.Future[None]) -> None:
        _RUNS.discard(done)
        _DETACH.pop(invocation, None)
        with scheduler._guard:
            _PARKED.get(scheduler, set()).discard(invocation)
            _HOLDS.pop(invocation, None)
        if not done.cancelled():
            # ``_execute`` already failed the Session with it.
            done.exception()
        # The main drain stays alive while a parked invocation runs; a woken
        # caller's drain may run the task next (``released_work``).
        scheduler._wake_drains()

    _RUNS.add(run)
    run.add_done_callback(retired)


def release(scheduler: TaskScheduler, invocation: _Invocation, *, hold: bool) -> None:
    """Move a reserved run from the main slot to an owned slot before it
    starts (``released_work``); with ``hold`` it holds its conversation, as a
    parked foreground run does."""
    with scheduler._guard:
        if scheduler._invocation is not invocation:
            raise RuntimeError("Released work starts from the main slot")
        scheduler._invocation = None
        scheduler._owned_invocations[invocation.task_id] = invocation
        _PARKED.setdefault(scheduler, set()).add(invocation)
        if hold:
            _HOLDS[invocation] = invocation.conversation_id
    detach = _DETACH[invocation] = asyncio.Event()
    detach.set()
    _leave(scheduler, invocation, asyncio.ensure_future(scheduler._execute(invocation)))


def parkable(scheduler: TaskScheduler, owner: _Invocation) -> bool:
    """Whether ``owner`` is parked, or would park at its next wait: a run
    the main drain executes in the main slot, background or, since DE31k,
    foreground."""
    detach = _DETACH.get(owner)
    if detach is None:
        return False
    from .round_lane import pooled

    with scheduler._guard:
        if detach.is_set():
            return owner in _PARKED.get(scheduler, ())
        # A round lane's call parks from its owned slot (DE25e).
        lane = owner in pooled(scheduler)
        main = scheduler._invocation is owner or lane
        return main and owner.execution.mode == "run"


def park(scheduler: TaskScheduler, owner: _Invocation) -> bool:
    """Called on the phase host when ``owner`` starts an awaited wait: a
    run in the main slot leaves it for an owned slot, a round lane's call
    (DE25e) stays in its own. Whether the run is parked afterwards."""
    detach = _DETACH.get(owner)
    if detach is None:
        return False
    if detach.is_set():
        return True
    if not parkable(scheduler, owner):
        return False
    # ``_observe`` fences a marked run in every slot under this guard
    # (DE31k), so a mark published on either side of the move fences it.
    from .round_lane import pooled, unpool

    with scheduler._guard:
        record = scheduler._index.get(owner.task_id)
        lane = owner in pooled(scheduler)
        if (
            (scheduler._invocation is not owner and not lane)
            or owner.ended
            or owner.mark_published
            or scheduler._owner._line_sealed
            or record is None
        ):
            return False
        if lane:  # already in its owned slot (DE25e)
            unpool(scheduler, owner)
        else:
            scheduler._invocation = None
            scheduler._owned_invocations[owner.task_id] = owner
        _PARKED.setdefault(scheduler, set()).add(owner)
        if record.to_tree()["background"] is not True:
            # A foreground turn keeps its conversation's order (DE31k).
            _HOLDS[owner] = owner.conversation_id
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
    tree = cast("dict[str, Any]", me.to_tree())
    if tree["conversationId"] == conversation_id:
        # A foreground task's own scope holds the task itself (DE31k).
        return tree["background"] is True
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
    work only it runs (``_can_dispatch``), or a run may wait for a parked
    nested call's own (``released_work.needed``); under the guard."""
    from .released_work import needed

    return bool(_beside(scheduler) or needed(scheduler))


async def held(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    ownership: _AsyncOwnedLive | None,
    rows: list[dict[str, Any]],
) -> set[int]:
    """The tasks the main drain does not reserve: those of the scopes parked
    invocations await, which only their owned drains reserve, and, while
    paused, every task outside the scopes parked runs wait for beside it and
    outside the released work a run needs. What a scope holds back leaves out
    the work below a parked call of that conversation (``released_work``)."""
    from .conversation_drain import _AWAITED
    from .ordinary_ownership import _capture_async
    from .released_work import free, needed, parked_call
    from .round_lane import rounds

    with scheduler._guard:
        awaited = [
            key
            for owner in _PARKED.get(scheduler, ())
            if not owner.ended and not owner.mark_published
            for key in _AWAITED.get(owner, ())
        ]
        # This scheduler's parked foreground runs' conversations, until
        # they retire (DE31k).
        holds: list[tuple[int, round_lane.Lane | None]] = [
            (_HOLDS[owner], None)
            for owner in _PARKED.get(scheduler, ())
            if owner in _HOLDS
        ]
        paused = not scheduler._enabled
        served = _beside(scheduler) if paused else []
        retain = needed(scheduler) if paused else set()
        # A running round keeps its conversation's other work back; only its
        # own calls may start beside it (DE25e).
        holds += rounds(scheduler)
    if not awaited and not paused and not holds:
        return set()
    if ownership is None:
        ownership = await _capture_async(tx)
    scope: set[int] = set()
    by_id = {row["id"]: row for row in rows}
    calls = {row["id"] for row in rows if parked_call(row)}
    for cid, crossing in awaited:
        scope.update(
            id
            for id in ownership.conversation_targets(cid, background=crossing)
            if not free(id, calls, ownership.tasks, ownership.conversations, cid)
        )
    for cid, lane in holds:
        scope.update(
            id
            for id in ownership.conversation_targets(cid, background=False)
            if (lane is None or id not in by_id or not lane.admits(by_id[id]))
            and not free(id, calls, ownership.tasks, ownership.conversations, cid)
        )
    if paused:
        for cid, crossing in served:
            retain.update(ownership.conversation_targets(cid, background=crossing))
        scope.update(row["id"] for row in rows if row["id"] not in retain)
    return scope


def parked(scheduler: TaskScheduler) -> tuple[_Invocation, ...]:
    """The parked invocations; under the guard (tests, diagnostics)."""
    return tuple(_PARKED.get(scheduler, ()))
