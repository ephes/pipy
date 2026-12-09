"""Phase spans (DE39d, Pi ``scheduler.ts`` ``#phase`` and ``#resumed``).

Adapted from Pi durable 1.5.0 (f9a26365568127461c47a07a37dcb42c140a3ac5)
``src/harness/scheduler.ts`` (``#phase``, ``#resumed``, the runtime's
``pi.durable.checkpoint``) and ``src/harness/tool.ts`` (tool attributes,
``pi.durable.replay``), MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

Every phase invocation, with the decision commit that follows it, is one
``pi.durable.phase`` span: a child of the task's stored ``trace`` (extracted)
or of the Session's root, linked to the carriers a queued run stored for its
first invocation. While it runs, the span is the invocation's
``telemetry``: commits, reports, nested calls and conversation handles of the
phase use it as their caller. Durable brackets the work itself (decision
11): the adapter starts and ends the span, never holds the work, and each
adapter call is contained by the Session's guard.

Labels follow decision 10: ``task.name`` is the running definition's name,
a phase name is emitted only when the running definition has that phase
(else ``unresolved``), ``attempt`` is this scheduler's own count of the
task's invocations of the phase, and an error status carries a fixed
literal, never the fault's text or an orphan reason.
"""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from ..telemetry import (
    NOOP_TELEMETRY_CONTEXT,
    SpanOptions,
    SpanStatus,
    TelemetryContext,
    TelemetrySpan,
)
from .records import carrier
from .task_values import identity

if TYPE_CHECKING:
    from .scheduler import TaskScheduler, _Invocation
    from .telemetry import DurableTelemetry

T = TypeVar("T")
Tree = dict[str, Any]
UNRESOLVED = "unresolved"
# The fixed status of a phase whose task ended this way (decision 10).
_ERRORS = {
    "faulted": SpanStatus("error", "task_faulted", "Task faulted"),
    "failed": SpanStatus("error", "task_failed", "Task failed"),
    "orphaned": SpanStatus("error", "task_orphaned", "Task orphaned"),
}
_OK = SpanStatus("ok")
_LIVE = frozenset({"pending", "running", "waiting", "sleeping", "completing"})


def phase_label(phases: Mapping[bytes, Any], checkpoint: object) -> str:
    """A checkpoint's phase when the running definition has it."""
    phase = checkpoint.get("phase") if type(checkpoint) is dict else None
    if type(phase) is str and identity(phase) in phases:
        return phase
    return UNRESOLVED


def first_links(row: Tree) -> tuple[dict[str, str], ...]:
    """Pi ``createInvocation``: the run links of a task that never ran
    (no ``startedAt``) go to its first invocation's phases. The record
    validator checked them; a malformed value is skipped, not raised."""
    value = None if "startedAt" in row else row.get("links")
    if type(value) is not list:
        return ()
    found = []
    for item in value:
        try:
            carrier(item)
        except (TypeError, ValueError):
            continue
        found.append(cast("dict[str, str]", item))
    return tuple(found)


class PhaseTracer:
    """One scheduler's phase spans: the tasks loaded at open that have not
    run yet in this process (``resumed``) and its own attempt counts."""

    def __init__(self, telemetry: DurableTelemetry) -> None:
        self._telemetry = telemetry
        self._lock = threading.Lock()
        self._resumed: set[int] = set()
        self._attempts: dict[int, dict[tuple[str, str], int]] = {}

    @property
    def enabled(self) -> bool:
        return self._telemetry.root is not NOOP_TELEMETRY_CONTEXT

    def loaded(self, rows: list[Tree]) -> None:
        """Pi ``#resumed``: every live task loaded at open."""
        if not self.enabled:
            return
        with self._lock:
            self._resumed.update(
                row["id"] for row in rows if row["state"]["status"] in _LIVE
            )

    def _count(self, task_id: int, kind: str, phase: str) -> tuple[int, bool]:
        with self._lock:
            resumed = task_id in self._resumed
            self._resumed.discard(task_id)
            counts = self._attempts.setdefault(task_id, {})
            attempt = counts.get((kind, phase), 0) + 1
            counts[(kind, phase)] = attempt
        return attempt, resumed

    def _parent(self, row: Tree) -> TelemetryContext:
        root = self._telemetry.root
        trace = row.get("trace")
        if trace is None:
            return root

        def extract() -> TelemetryContext:
            propagation = root.propagation
            return root if propagation is None else propagation.extract(trace)

        return self._telemetry.guard(extract, root)

    async def run(
        self,
        scheduler: TaskScheduler,
        invocation: _Invocation,
        row: Tree,
        work: Callable[[], Awaitable[T]],
    ) -> T:
        """Run ``work`` (a phase handler and its decision) inside its span."""
        if not self.enabled:
            return await work()
        telemetry = self._telemetry
        execution = invocation.execution
        phase = phase_label(execution.phases, row["state"].get("checkpoint"))
        attempt, resumed = self._count(row["id"], execution.mode, phase)
        options = SpanOptions(
            "pi.durable.phase",
            {
                "task.id": row["id"],
                "task.name": execution.definition.name,
                "phase": phase,
                "kind": execution.mode,
                "attempt": attempt,
                "resumed": resumed,
            },
        )
        parent = self._parent(row)
        fallback: TelemetrySpan = NOOP_TELEMETRY_CONTEXT
        span = telemetry.guard(lambda: parent.start_span(options), fallback)
        for link in invocation.links:
            telemetry.link_run(span, link)
        previous, invocation.telemetry = invocation.telemetry, span
        result: list[T] = []
        try:
            result.append(await work())
            return result[0]
        finally:
            invocation.telemetry = previous
            stepped = result[0] if result else None
            outcome, status = self._outcome(scheduler, invocation, stepped)
            telemetry.guard(lambda: span.set_attributes({"outcome": outcome}), None)
            try:
                telemetry.guard(lambda: span.set_status(status), None)
            finally:
                telemetry.guard(span.end, None)

    def _outcome(
        self, scheduler: TaskScheduler, invocation: _Invocation, stepped: object
    ) -> tuple[str, SpanStatus]:
        """Pi's outcome from the task's state after the phase's decision:
        ``next=<phase>`` when the invocation goes on, else how it ended."""
        with scheduler._guard:
            record = scheduler._index.get(invocation.task_id)
        state = cast(Tree, record.to_tree()["state"]) if record is not None else {}
        status = state.get("status")
        if status in ("terminal", "completing"):
            ended = cast(Tree, state.get("outcome", {})).get("status")
            if ended == "completed":
                return "done", _OK
            if ended == "aborted":
                return "aborted", _OK
            return "faulted", _ERRORS.get(cast(str, ended), _ERRORS["faulted"])
        if status in ("waiting", "sleeping"):
            return cast(str, status), _OK
        if type(stepped) is dict and status == "running":
            phases = invocation.execution.phases
            return f"next={phase_label(phases, state.get('checkpoint'))}", _OK
        return "aborted", _OK

    def settled(self, ids: set[int]) -> None:
        """Tasks published terminal run no phase again (Pi deletes them
        from ``#resumed`` at settlement): their bookkeeping ends."""
        if ids:
            with self._lock:
                self._resumed.difference_update(ids)
                for task_id in ids:
                    self._attempts.pop(task_id, None)

    def forget(self) -> None:
        """Close (Pi ``#seal``): no count outlives its scheduler."""
        with self._lock:
            self._resumed.clear()
            self._attempts.clear()


def _span(invocation: _Invocation) -> TelemetryContext | None:
    return invocation.telemetry


def moved(current: Tree, state: object) -> list[object]:
    """The new running phase a commit's state moves to, if it moves."""
    if type(state) is not dict or state.get("status") != "running":
        return []
    before, after = current["state"].get("checkpoint"), state.get("checkpoint")
    phase = after.get("phase") if type(after) is dict else None
    if type(before) is dict and before.get("phase") == phase:
        return []
    return [phase]


def checkpoint(
    scheduler: TaskScheduler, invocation: _Invocation, moved: list[Any]
) -> None:
    """Pi ``pi.durable.checkpoint``: a stored runtime commit moved the
    running phase; the phase is labelled against the running definition."""
    span = _span(invocation)
    if span is None or not moved:
        return
    label = phase_label(invocation.execution.phases, {"phase": moved[-1]})
    scheduler._session._telemetry.event(span, "pi.durable.checkpoint", {"phase": label})


def tool(runtime: Any, name: str | None) -> None:
    """Pi ``readCall``'s tool attributes: the registered tool the call
    resolved to (``unresolved`` when none) and the tool task's own ID."""
    invocation = runtime._invocation
    span = _span(invocation)
    if span is None:
        return
    attributes = {
        "tool.name": UNRESOLVED if name is None else name,
        "tool.call_id": str(invocation.task_id),
    }
    telemetry = runtime._scheduler._session._telemetry

    def set_attributes() -> None:
        cast(TelemetrySpan, span).set_attributes(attributes)

    telemetry.guard(set_attributes, None)


def replay(runtime: Any, name: str | None) -> None:
    """Pi ``pi.durable.replay``: a nested call answered from its stored
    result, on the calling phase."""
    span = _span(runtime._invocation)
    if span is None:
        return
    runtime._scheduler._session._telemetry.event(
        span, "pi.durable.replay", {"tool.name": UNRESOLVED if name is None else name}
    )
