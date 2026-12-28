"""Host wake projection of an adopted scheduler index (Pi 1.5 scheduler.wake)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, NotRequired, TypedDict, cast

from .definition_generation import DefinitionBinding, DefinitionGeneration
from .generation_tasks import (
    LIMITS_RESTARTS,
    RUN_GRAPH_KINDS,
    TOOL_NAME,
    generation_migrates,
    provider_phase,
)
from .ordinary_ownership import (
    Node,
    _cancellation_intent,
    _Conversation,
    _direct_members,
    _fail_fast_targets,
    _graph,
    _owned_targets,
    _Task,
    _task,
    _wait_facts,
)
from .records import TaskRecord
from .restart_policy import RestartPolicy
from .signals import asleep, expired
from .task_values import identity
from .tool_values import blocked_record


class Wake(TypedDict):
    active: bool
    at: NotRequired[float]


def project(
    records: Mapping[int, TaskRecord],
    conversations: Mapping[int, _Conversation],
    generation: DefinitionGeneration,
    failed: Mapping[int, DefinitionBinding],
    refused_rounds: set[int],
    policy: RestartPolicy,
    *,
    now: float,
    active: bool,
    abandoned_at_open: bool = False,
    migrates_marks: bool = False,
    edges: Mapping[int, _Task] | None = None,
    gates: Collection[int] = (),
) -> Wake:
    """``edges``: the scheduler graph's projections; with them ``records``
    holds only the retained chains (DE45g2)."""
    rows = {id: cast(dict[str, Any], row.to_tree()) for id, row in records.items()}
    tasks = (
        dict(edges)
        if edges is not None
        else {id: _task(row) for id, row in records.items()}
    )
    children = _graph(tasks, conversations)
    held, cascade = _held_subtrees(records, tasks, children)
    # Unmarked derived targets and the open snapshot are reconcile work.
    wake: Wake = {
        "active": active
        or abandoned_at_open
        or any(not rows[id]["abortRequested"] for id in cascade)
    }
    for id, row in rows.items():
        state = row["state"]
        status = state["status"]
        if asleep(row, now) and id not in gates:
            _wake_at(wake, state)
            continue
        if status == "terminal" or wake["active"] or id in refused_rounds:
            continue
        ordinary = row["kind"] not in RUN_GRAPH_KINDS
        if status == "completing" or row["abortRequested"]:
            if any(_owned_targets(children, tasks, ("task", id), set())):
                continue
            if status == "completing":
                wake["active"] = ordinary or row["abortRequested"] and id in cascade
                continue
            if (
                not ordinary
                and id not in cascade
                and not ("owner" not in row and provider_phase(row))
            ):
                continue
        elif id in held or id in cascade:
            continue
        elif status == "waiting" and _waits(
            tasks, id, state, ordinary or row["kind"] == TOOL_NAME, now
        ):
            _wake_at(wake, state)
            continue
        wake["active"] = _has_handler(
            row, rows, generation, failed.get(id), policy, migrates_marks
        )
    return wake


def _wake_at(wake: Wake, state: dict[str, Any]) -> None:
    """A sleep on signals alone has no deadline (Pi 1.6); a wait has one only
    for a parked timed script."""
    if "until" in state:
        wake["at"] = min(wake.get("at", state["until"]), state["until"])


def _waits(
    tasks: Mapping[int, _Task],
    id: int,
    state: dict[str, Any],
    ordinary: bool,
    now: float,
) -> bool:
    """Whether a wait still holds: ``any`` until one of its tasks ended, one
    with a deadline until then."""
    if expired(state, now):
        return False
    on = state["on"]
    live = [t for t in on if t not in tasks or not tasks[t].terminal]
    if state["policy"] == "any":
        return bool(live) and len(live) == len(on)
    if state["policy"] == "failFast" and not (
        ordinary and _direct_members(tasks, id, tuple(on))
    ):
        return True
    return bool(live)


def _held_subtrees(
    records: Mapping[int, TaskRecord],
    tasks: Mapping[int, _Task],
    children: Mapping[Node, list[Node]],
) -> tuple[set[int], set[int]]:
    # Use the same foreground traversal as cancellation and reservation, including
    # owned conversations, terminal intermediates and background subtree cuts.
    # Reconciliation marks cascade, restart and failFast sibling targets.
    siblings = _fail_fast_targets(
        tasks, {id: _wait_facts(record) for id, record in records.items()}
    )
    cascade: set[int] = set(siblings)
    held: set[int] = set()
    walked: dict[str, set[Node]] = {"cascade": set(), "restart": set(), "hold": set()}
    for id in siblings:
        cascade.update(_owned_targets(children, tasks, ("task", id), walked["cascade"]))
    for id, record in records.items():
        intent = _cancellation_intent(record)
        if intent is not None:
            targets = held if intent == "hold" else cascade
            targets.update(
                _owned_targets(children, tasks, ("task", id), walked[intent])
            )
    # A marked tool task's nested calls are marked with it (DE25d).
    cascade.update(_nested_below_intent(records))
    held.difference_update(cascade)
    return held, cascade


def _nested_below_intent(records: Mapping[int, TaskRecord]) -> set[int]:
    from .tool_graph import nested_child

    rows = [cast(dict[str, Any], records[id].to_tree()) for id in sorted(records)]
    marked = {
        row["id"]
        for row in rows
        if _cancellation_intent(records[row["id"]]) is not None
    }
    found: set[int] = set()
    for row in rows:
        owner = row.get("owner")
        if owner in marked and nested_child(row, cast(int, owner)):
            marked.add(row["id"])
            if row["state"]["status"] != "terminal":
                found.add(row["id"])
    return found


def _has_handler(
    row: dict[str, Any],
    rows: Mapping[int, dict[str, Any]],
    generation: DefinitionGeneration,
    failed: DefinitionBinding | None,
    policy: RestartPolicy,
    migrates_marks: bool = False,
) -> bool:
    """Whether reservation finds code for the row. ``migrates_marks``: a
    registry-bound scheduler (DE23) migrates an explicitly marked task to a
    newer definition before its abort handler runs."""
    from .tool_graph import model_parent, nested_parent

    restart = row["abortRequested"] and row.get("abortReason") == "restart"
    if "abortReason" in row and not restart:
        return False
    if (row["kind"] not in LIMITS_RESTARTS or row["abortRequested"]) and policy.reached(
        row
    ):
        return True
    if not row["abortRequested"] and (
        blocked_record(row)
        or row["kind"] == TOOL_NAME
        and not model_parent(row, rows.get(row.get("owner", 0)))
        and not nested_parent(row, rows.get(row.get("owner", 0)))
    ):
        return False
    binding = generation.bindings.get(identity(row["kind"]))
    if binding is None:
        # An explicit mark orphans the task; restart cleanup waits for code.
        return bool(row["abortRequested"]) and not restart
    if (
        migrates_marks
        and row["abortRequested"]
        and not restart
        and row["kind"] not in RUN_GRAPH_KINDS
    ):
        # A registry-bound reservation settles an explicit mark on an
        # ordinary task: it migrates and runs the handler, or orphans it.
        return True
    definition = binding.captured
    return binding is not failed and (
        definition.version == row["version"]
        # The native generation's own 1-to-2 migration, as reservation runs it.
        or generation_migrates(row, definition)
        or (
            (not row["abortRequested"] or restart or migrates_marks)
            and row["kind"] not in RUN_GRAPH_KINDS
            and definition.version > row["version"]
            and definition.migrate is not None
        )
    )
