"""Pure task-state checks of the scheduler (moved out of ``scheduler.py``).

``cancellation_changed`` decides whether a published task record changes a
watched run's cancellation; ``validate_sleep`` checks a sleeping state;
``due_rows`` splits off sleeping tasks that cannot wake yet; ``reserved`` and
``again`` build the records a reservation and a handover write.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection
from typing import Any, cast

from .ordinary_ownership import (
    _cancellation_intent,
    _fail_fast_wait,
    _failed_outcome,
)
from .records import TaskRecord
from .signals import asleep, check_sleep, expired, sleep_wake

Tree = dict[str, Any]


def cancellation_changed(
    record: TaskRecord, previous: TaskRecord | None, *, watch_ancestors: bool
) -> bool:
    row = cast(Tree, record.to_tree())
    old = None if previous is None else cast(Tree, previous.to_tree())
    if watch_ancestors and (
        _cancellation_intent(record)
        or old is not None
        and (old.get("owner"), old["background"])
        != (row.get("owner"), row["background"])
    ):
        return True
    # A mark alone preserves the wait and its outcome. Do not start a second
    # storage read behind the published fence for that already-signalled run.
    if _fail_fast_wait(row):
        return bool(
            old is None
            or old["state"].get("policy") != "failFast"
            or old["state"]["on"] != row["state"]["on"]
        )
    return (
        "owner" in row
        and _failed_outcome(row["state"])
        and (
            old is None
            or old.get("owner") != row["owner"]
            or not _failed_outcome(old["state"])
        )
    )


def validate_sleep(current: Tree, state: Tree) -> None:
    if state["status"] != "sleeping":
        return
    if "until" in state:
        until = state["until"]
        if (
            not isinstance(until, (int, float))
            or isinstance(until, bool)
            or not math.isfinite(until)
            or until < 0
        ):
            raise ValueError("Sleep deadline must be a nonnegative finite time")
    TaskRecord({**current, "state": state})  # its shape, before its keys are read
    check_sleep(state, current.get("memos", {}), current["id"])


def due_rows(
    rows: list[Tree], now: float, gates: Collection[int] = ()
) -> tuple[list[Tree], float | None]:
    """The rows that may run now, and the next deadline of the others.
    ``gates``: parked calls to ask again before their time (``tool_gates``)."""
    ready = []
    deadlines = []
    for row in rows:
        state = row["state"]
        if asleep(row, now) and row["id"] not in gates:
            if "until" in state:
                deadlines.append(state["until"])
        else:
            ready.append(row)
            if state["status"] == "waiting" and "until" in state:
                if not expired(state, now):
                    deadlines.append(state["until"])
    return ready, min(deadlines, default=None)


def again(row: Tree, status: str = "pending") -> Tree:
    """The state of a reservation written back, or of one that ends no wait:
    the checkpoint, and why the task woke, if a running state says so."""
    state = row["state"]
    kept = {"status": status, "checkpoint": state["checkpoint"]}
    return {**kept, "wake": state["wake"]} if "wake" in state else kept


def reserved(row: Tree, now: float, ended: Callable[[int], bool]) -> Tree:
    """The record a run-mode reservation writes (Pi ``reserved``): running at
    the checkpoint, with the wake that ends its wait or sleep and the signal
    memos that wake marks. An abort's reservation records no wake.

    The built-in generation and compaction tasks read none, so their records
    stay as they were."""
    from .compaction_task import COMPACTION_NAME
    from .generation_tasks import GENERATION_NAME

    state = row["state"]
    running = again(row, "running")
    if row["abortRequested"] or row["kind"] in (GENERATION_NAME, COMPACTION_NAME):
        return {**row, "state": running}
    if state["status"] == "waiting":
        on = state["on"]
        timed = "until" in state
        done = [id for id in on if ended(id)] if state["policy"] == "any" else on
        wake: Tree = {"reason": "tasks", "ended": list(done)}
        if timed and not done and expired(state, now):
            wake = {"reason": "time"}
        return {**row, "state": {**running, "wake": wake}}
    memos = row.get("memos", {})
    woke = sleep_wake(state, memos, now) if state["status"] == "sleeping" else None
    if woke is None:
        return {**row, "state": running}
    result = {**row, "state": {**running, "wake": woke[0]}}
    if woke[1]:
        result["memos"] = {**memos, **woke[1]}
    return result
