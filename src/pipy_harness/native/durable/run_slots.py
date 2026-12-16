"""One fence and abort-join model for every run slot (DE31k).

Pi durable v1.5.0 (f9a26365) keeps every running task in one map
(``scheduler.ts`` ``#invocations``): a published abort mark signals the
task's invocation wherever it runs, ``abort(id)`` joins that invocation, and
pause, close and definition publication look at all of them. The native
scheduler has a main slot (``_invocation``) and owned slots
(``_owned_invocations``: child runs and nested calls on an invocation's
owned drain, DE16/DE24b/DE31c, and parked runs that left the main slot,
DE31i). The paths that fenced, joined or checked only the main run read
every slot through this module:

* ``fence``/``signal``: ``_observe`` fences each run slot whose task's mark
  the publication carries, on the publishing line, and the phase host
  signals it if it still holds that slot. This replaces the awaited drain's
  separate mark listener (DE31c1), so a nested call's or a child's run is
  fenced exactly as the main run is.
* ``derive``: a published change of an owner's cancellation intent reaches
  every main invocation (the main slot and the parked runs), not only the
  one in the main slot.
* ``run_slot``: the run an abort joins is the task's own run in any slot,
  else a run of one of its descendants (the main slot first), else the main
  run; ``ordinary_abort`` and the provider-leaf abort admit against it.
* ``busy``: the busy checks of pause, orphaning and adjudication, and
  ``lanes`` for definition publication's one exception (a fenced run of the
  incoming definition), cover every main invocation.
"""

from __future__ import annotations

from collections.abc import Callable, Container, Iterable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .records import TaskRecord
    from .scheduler import TaskScheduler, _Invocation


def slots(scheduler: TaskScheduler) -> tuple[_Invocation, ...]:
    """Every held invocation, the main slot first; under the guard."""
    main = scheduler._invocation
    owned = tuple(scheduler._owned_invocations.values())
    return owned if main is None else (main, *owned)


def lanes(scheduler: TaskScheduler) -> tuple[_Invocation, ...]:
    """The main invocations: the main slot's, the parked runs (DE31i,
    DE31k) and a round lane's calls (DE25e); under the guard."""
    from .background_lane import parked
    from .round_lane import pooled

    main = scheduler._invocation
    rest = (*parked(scheduler), *pooled(scheduler))
    return rest if main is None else (main, *rest)


def busy(scheduler: TaskScheduler) -> bool:
    """Whether a drain or any slot is active; under the guard."""
    return scheduler._draining or bool(slots(scheduler))


def fence(
    scheduler: TaskScheduler, marks: set[int], ended: Container[int] = frozenset()
) -> tuple[_Invocation, ...]:
    """Fence each run whose task's mark is published, in whichever slot it
    runs; under the guard, on the publishing line. Its cooperative wake and
    physical retirement still belong to the phase host (``signal``).

    ``ended``: tasks whose row another task's commit made terminal (an
    abort mark settled for them, such as ``end_nested`` in their caller's
    commit). Their runs are signalled here, before the publication returns,
    so a claim of the tool port after it fails and a tool already in its
    port sees its cancellation event set (DE36 decision 4 (e))."""
    fenced = []
    for invocation in slots(scheduler):
        if invocation.execution.mode != "run":
            continue
        if invocation.task_id in ended:
            # Even when an earlier publication's mark already fenced it:
            # that one only queued its signal for the phase host.
            invocation.context.signal._signal()
        if (
            invocation.task_id in marks or invocation.task_id in ended
        ) and not invocation.mark_published:
            invocation.mark_published = True
            fenced.append(invocation)
    return tuple(fenced)


def signal(scheduler: TaskScheduler, invocations: Iterable[_Invocation]) -> None:
    """On the phase host: signal each fenced run that still holds its slot."""
    for invocation in invocations:
        with scheduler._guard:
            current = (
                scheduler._holds(invocation) and invocation.execution.mode == "run"
            )
        if current:
            scheduler._stop_timers(invocation)
            invocation.context.signal._signal()


def watched(scheduler: TaskScheduler) -> tuple[tuple[_Invocation, bool], ...]:
    """Each main invocation and whether it watches its ancestors'
    cancellation (an unfenced run); under the guard."""
    return tuple(
        (
            invocation,
            invocation.execution.mode == "run" and not invocation.mark_published,
        )
        for invocation in lanes(scheduler)
    )


def derive(
    watching: Sequence[tuple[_Invocation, bool]],
    updates: Sequence[TaskRecord],
    old: Sequence[TaskRecord | None],
    changed: Callable[..., bool],
) -> tuple[_Invocation, ...]:
    """The main invocations whose cancellation watcher a publication wakes
    (``_cancellation_changed`` with or without the ancestors)."""
    if not watching:
        return ()
    answers: dict[bool, bool] = {}

    def any_changed(ancestors: bool) -> bool:
        if ancestors not in answers:
            answers[ancestors] = any(
                changed(record, previous, watch_ancestors=ancestors)
                for record, previous in zip(updates, old, strict=True)
            )
        return answers[ancestors]

    return tuple(invocation for invocation, wa in watching if any_changed(wa))


def run_slot(
    scheduler: TaskScheduler, task_id: int, descendants: Iterable[int] = ()
) -> _Invocation | None:
    """The run an abort of ``task_id`` joins: the task's own run in any
    slot, else a run of one of ``descendants`` (the main slot first), else
    the main run. Under the guard."""
    held = slots(scheduler)
    for invocation in held:
        if invocation.task_id == task_id:
            return invocation
    below = set(descendants)
    for invocation in held:
        if invocation.task_id in below:
            return invocation
    return scheduler._invocation
