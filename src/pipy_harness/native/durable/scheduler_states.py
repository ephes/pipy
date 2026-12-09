"""Pure task-state checks of the scheduler (moved out of ``scheduler.py``).

``cancellation_changed`` decides whether a published task record changes a
watched run's cancellation; ``validate_deadline`` checks a sleeping state's
deadline; ``due_rows`` splits sleeping tasks that are not yet due.
"""

from __future__ import annotations

import math
from typing import Any, cast

from .ordinary_ownership import (
    _cancellation_intent,
    _fail_fast_wait,
    _failed_outcome,
)
from .records import TaskRecord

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


def validate_deadline(state: Tree) -> None:
    if state["status"] == "sleeping":
        until = state.get("until")
        if (
            not isinstance(until, (int, float))
            or isinstance(until, bool)
            or not math.isfinite(until)
            or until < 0
        ):
            raise ValueError("Sleep deadline must be a nonnegative finite time")


def due_rows(rows: list[Tree], now: float) -> tuple[list[Tree], float | None]:
    ready = []
    deadlines = []
    for row in rows:
        state = row["state"]
        if (
            state["status"] == "sleeping"
            and not row["abortRequested"]
            and state["until"] > now
        ):
            deadlines.append(state["until"])
        else:
            ready.append(row)
    return ready, min(deadlines, default=None)
