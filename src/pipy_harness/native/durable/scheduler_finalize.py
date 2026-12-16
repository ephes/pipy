"""Finalize drained ``completing`` owners in a reservation (DE16).

Moved out of ``scheduler.py`` (its size pin) by DE25e; the scheduler keeps
``TaskScheduler._finalize_owned`` as its name for it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from .conversation_children import plainly_marked
from .conversation_drain import holds_outcome

if TYPE_CHECKING:
    from .ordinary_ownership import _AsyncOwnedLive
    from .session_core import AsyncTx

Tree = dict[str, Any]


def _state(record: Tree, state: Tree) -> Tree:
    from .scheduler import _state as state_of

    return state_of(record, state)


def finalize_owned(
    tx: AsyncTx,
    rows: list[Tree],
    ownership: _AsyncOwnedLive | None,
    *,
    opening: bool = False,
) -> list[Tree]:
    if ownership is None:
        return rows
    current = {row["id"]: row for row in rows}
    current.update((record.id, record.to_tree()) for record in tx.staged_tasks())
    while True:
        changed = False
        for id in sorted(current):
            row = current[id]
            if (
                row["state"]["status"] == "completing"
                and not (
                    opening
                    and (
                        row["abortRequested"]
                        or row.get("abandonOnRestart")
                        or ownership.refuses(id, cascade_only=True)
                    )
                )
                and (
                    holds_outcome(row)
                    or row["abortRequested"]
                    and (
                        row.get("abandonOnRestart")
                        or row.get("abortReason") == "restart"
                        or ownership.refuses(id, cascade_only=True)
                        or plainly_marked(row)
                    )
                )
                and not ownership.has(id)
            ):
                tx.set_task(
                    _state(
                        row,
                        {"status": "terminal", "outcome": row["state"]["outcome"]},
                    )
                )
                current.update(
                    (record.id, cast(Tree, record.to_tree()))
                    for record in tx.staged_tasks()
                )
                changed = True
        if not changed:
            return [current[id] for id in sorted(current)]
