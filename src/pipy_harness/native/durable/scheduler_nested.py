"""The scheduler's side of a durable tool's nested calls (DE24b).

A running tool's nested calls are keyed ``pi.tool`` tasks owned by the
caller. The caller's phase host runs them while the caller holds the
sequential slot; a nested call's authority is its caller's index entry.

Based on Pi durable 1.5.0 scheduler.ts (f9a26365), MIT, Mario Zechner.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from .records import EntryRecord

if TYPE_CHECKING:
    from .definition_generation import DefinitionGeneration
    from .ordinary_ownership import _AsyncOwnedLive
    from .restart_policy import RestartPolicy
    from .scheduler import TaskScheduler, Tree, _Invocation
    from .session_core import AsyncTx
    from .tasks import Task


async def indexed(tx: AsyncTx, current: Tree, parent: Tree) -> bool:
    """The caller made this nested call: its call ID and its document for
    the key name this task (checked before the call runs, DE24b)."""
    from .tool_nested import NESTED_CALL_DOC

    value = current["input"]
    parent_input = parent["input"]
    call_id = (
        parent_input["call"]["id"]
        if parent_input.get("kind") == "nested"
        else parent_input.get("callId")
    )
    if value["parentCallId"] != call_id:
        return False
    document = await tx.doc(
        NESTED_CALL_DOC, task_id=parent["id"], key=value["key"], seed=None
    )
    state = cast("Tree", document.snapshot().thaw())
    return bool(state.get("taskId") == current["id"])


async def tool_authority(
    tx: AsyncTx,
    current: Tree,
    rows: list[Tree],
    conversations: list[Tree],
    entries: dict[int, EntryRecord] | None = None,
) -> object | None:
    """The direct model-call or nested-call relation (DE24b) of a tool task."""
    from .generation_tasks import is_nested
    from .tool_graph import model_call, nested_call

    if is_nested(current):
        return nested_call(current, rows, conversations)
    return await model_call(tx, current, rows, conversations, entries)


async def nested_tool_call(tx: AsyncTx, task_id: int) -> Any:
    """This nested call's relation to the running tool that made it (DE24b)."""
    from .scheduler import UnsupportedTaskExecution, _conversations, _tasks
    from .tool_graph import nested_call, overlay

    found = await tx.task(task_id)
    if found is None:
        raise UnsupportedTaskExecution("Nested tool no longer exists")
    current = cast("Tree", found.to_tree())
    value = nested_call(
        current, overlay(await _tasks(tx), tx), await _conversations(tx)
    )
    if value is None or not await indexed(tx, current, value.parent):
        raise UnsupportedTaskExecution("Nested tool authority is incompatible")
    return value


async def nested_candidate(
    scheduler: TaskScheduler,
    tx: AsyncTx,
    owner: _Invocation,
    rows: list[Tree],
    occupied: set[int],
    policy: RestartPolicy,
    generation: DefinitionGeneration,
    ownership: _AsyncOwnedLive | None,
) -> tuple[Task[Any, Any, Any], Tree] | None:
    """A nested call the running tool waits for, run by its phase host
    while the tool holds the sequential slot (DE24b), else work in a
    conversation the owner awaits (DE31c)."""
    from .conversation_drain import awaited_candidate
    from .released_work import full
    from .scheduler import _conversations
    from .scheduler_states import due_rows
    from .tool_graph import nested_child
    from .tool_values import blocked_record

    with scheduler._guard:
        requested = owner.nested_requests.copy()
        started = owner.started.copy()
    if not requested:
        return await awaited_candidate(
            scheduler, tx, owner, rows, occupied, policy, generation, ownership
        )
    settled = set()
    conversations: list[Tree] | None = None
    # A call parked at a gate waits for its signals or its deadline (Pi 1.6).
    due, until = due_rows(
        [row for row in rows if row["id"] in requested],
        scheduler._now(),
        scheduler._gate_wakes,
    )
    for row in due:
        if (
            not nested_child(row, owner.task_id)
            or row["state"]["status"] == "terminal"
            or blocked_record(row)
        ):
            settled.add(row["id"])
            continue
        if row["id"] in occupied or row["abortRequested"]:
            continue
        if row["id"] in started and full(scheduler, owner.task_id, started):
            continue
        if conversations is None:
            conversations = await _conversations(tx)
        selected = await scheduler._candidate(
            tx,
            row,
            rows,
            conversations,
            {},
            policy,
            generation,
            ownership,
            owner=owner,
        )
        if selected is not None:
            return selected
    with scheduler._guard:
        owner.nested_requests.difference_update(
            settled | (requested - {r["id"] for r in rows})
        )
    # Work in a conversation the owner awaits (DE31c).
    return await awaited_candidate(
        scheduler, tx, owner, rows, occupied, policy, generation, ownership, until
    )


def marked_callers(rows: list[Tree]) -> bool:
    """A marked tool task owns a live nested call, which the abort
    cascade marks too (DE25d)."""
    from .generation_tasks import is_nested

    marked = {row["id"] for row in rows if row["abortRequested"]}
    return bool(marked) and any(
        is_nested(row)
        and row.get("owner") in marked
        and row["state"]["status"] != "terminal"
        for row in rows
    )
