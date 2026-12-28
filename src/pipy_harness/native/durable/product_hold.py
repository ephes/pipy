"""Holding a product run for its ``afterRun`` tasks (DE25c).

Adapted from Pi durable 1.5.0 (``f9a26365``) ``harness/generation.ts``
(``holdRun``, ``finish``, ``endAnsweredRun``, ``endAnsweredCutOff``) and
``harness/live.ts`` (``endRun``), MIT Copyright (c) 2025 Mario Zechner;
see UPSTREAM-LICENSE.txt.

A product generation holds only the run it controls (Pi
``run.taskId === runtime.taskId``). The answer's commit settles the run's
placed inputs ``done`` and marks its ``pipy.run`` document
``afterRun``; the run stays active, so the conversation stays busy and the
inbox stays queued. The commit that ends the generation after its
run-end tasks applies the final boundary; the cut-off ending and the abort
handler end the run without a boundary and without a run failure.

A linked retry generation a run was handed to (DE19c, Pi ``handOver``)
holds that run as well (DE25c2). Its run document is the run's own, keyed
by the run ID, and its ending leaves the inbox for a later boundary, as a
retry's ending always does (native difference: Pi's successor applies the
final boundary).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .submissions import (
    RUN,
    active_run,
    doc_stored,
    prepare_attempt,
    retry_link,
    start_successor,
)

if TYPE_CHECKING:
    from .generation import _Generation
    from .run_ends import RunCut
    from .scheduler import TaskTx

Tree = dict[str, Any]


async def run_to_hold(tx: TaskTx, current: Tree, driver: _Generation) -> Any:
    """The active run this product generation controls, validated before
    the commit's first table write; ``None`` when it controls none."""
    cid, task_id = current["conversationId"], current["id"]
    if await driver._run_of(tx, current):
        return await active_run(tx._tx, cid, task_id)
    attempt = await prepare_attempt(tx._tx, cid, task_id)
    if attempt is not None and attempt.controls:
        # Pi holdRun: a run handOver gave to this retry (DE25c2).
        return attempt.run
    return None


def hold(tx: TaskTx, run: Any, answer: int, last: int) -> None:
    """Pi ``holdRun``: the inputs settle ``done`` with the answer; the run
    keeps its document, marked ``afterRun``, and records its end."""
    for sid in list(run["inputs"]):
        tx._tx.settle_submission(sid, {"status": "done", "answer": answer})
    run["afterRun"] = {}
    run["end"] = last


async def held_run(tx: TaskTx, current: Tree) -> Any:
    """The run this generation holds for its run-end tasks, or ``None``.

    Reads only; call it before the commit's first table write."""
    cid, task_id = current["conversationId"], current["id"]
    run_id = task_id
    if not doc_stored(tx._tx, RUN, cid, str(task_id)):
        # A retry holds the run its link names (DE25c2).
        link = await retry_link(tx._tx, cid, task_id)
        if link is None:
            return None
        run_id = link["runId"]
    run = await tx._tx.doc(RUN, conversation_id=cid, key=str(run_id), seed=None)
    if run["active"] is not True or "afterRun" not in run:
        return None
    if (
        run["taskId"] != task_id
        or run["runId"] != run_id
        or type(run.get("end")) is not int
    ):
        raise ValueError("Incompatible held run")
    for sid in list(run["inputs"]):
        record = await tx._tx.submission(sid)
        fields = {} if record is None else record.to_tree()
        if (
            fields.get("conversationId"),
            fields.get("runId"),
            fields.get("status"),
        ) != (
            cid,
            run_id,
            "done",
        ):
            raise ValueError("Invalid held input")
    return run


async def end_held(
    driver: _Generation,
    tx: TaskTx,
    current: Tree,
    *,
    boundary: bool,
    cut: RunCut | None = None,
) -> None:
    """End the held run: with ``boundary`` (Pi ``endAnsweredRun``) the final
    boundary places what it selects and its users start the next run;
    without (``cut`` says why: cut off, aborted) the queue stays. Neither records a run
    failure: the run answered. A generation without a product catalog
    ends only a child run it holds (DE31c)."""
    from .conversation_inputs import child_run

    if driver.catalog is None and not await child_run(tx._tx, current):
        return
    run = await held_run(tx, current)
    if run is None:
        return
    from .inbox import apply_boundary, prepare_boundary, queue_modes
    from .run_ends import held_ended

    cid = current["conversationId"]
    # Only the run's own generation applies the final boundary; a retry's
    # ending leaves the inbox (DE19c).
    prepared = (
        await prepare_boundary(tx._tx, cid, queue_modes(driver.queue_modes))
        if boundary and driver._consumes_inbox() and run["runId"] == current["id"]
        else None
    )
    run["active"] = False
    held_ended(tx._tx, cid, run, cut)
    if prepared is not None:
        placed = await apply_boundary(tx._tx, prepared, "final")
        if placed.users:
            await start_successor(tx._tx, cid, placed.users, placed.first)
