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
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping
from time import perf_counter
from typing import TYPE_CHECKING, Any, TypeVar, cast

from ..telemetry import (
    NOOP_TELEMETRY_CONTEXT,
    SpanOptions,
    SpanStatus,
    TelemetryContext,
    TelemetrySpan,
)
from .generation_tasks import TOOL_NAME
from .records import carrier
from .scheduler_reports import when_stored
from .task_values import identity

if TYPE_CHECKING:
    from .records import TaskRecord
    from .scheduler import TaskScheduler, _Invocation
    from .telemetry import DurableTelemetry

T = TypeVar("T")
Tree = dict[str, Any]
UNRESOLVED = "unresolved"
ACTIVE = "pi.durable.tasks.active"
DURATION = "pi.durable.phase.duration"
# The fixed status of a phase whose task ended this way (decision 10).
_ERRORS = {
    "faulted": SpanStatus("error", "task_faulted", "Task faulted"),
    "failed": SpanStatus("error", "task_failed", "Task failed"),
    "orphaned": SpanStatus("error", "task_orphaned", "Task orphaned"),
}
_OK = SpanStatus("ok")
_LIVE = frozenset({"pending", "running", "waiting", "sleeping", "completing"})
_SAME = object()


def phase_label(names: Mapping[bytes, str], checkpoint: object) -> str:
    """A checkpoint's phase in the running definition's registered
    spelling (``names``), else ``unresolved``."""
    phase = checkpoint.get("phase") if type(checkpoint) is dict else None
    if type(phase) is not str:
        return UNRESOLVED
    return names.get(identity(phase), UNRESOLVED)


def task_label(scheduler: TaskScheduler, kind: object) -> str:
    """A stored task kind as the name of the definition registered for it
    (the scheduler's definitions, or with an agent source its registry's
    current snapshot), else ``unresolved`` (decision 10)."""
    if type(kind) is not str:
        return UNRESOLVED
    key = identity(kind)
    with scheduler._guard:
        generation = scheduler._definition_generation
    found = generation.definitions.get(key)
    if found is not None:
        return found.name
    agent = scheduler._agent
    if agent is not None:
        published = agent.registry.snapshot().extension_tasks()
        for _task, declaration, _extension in published:
            if identity(declaration.name) == key:
                return declaration.name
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


class _Gauge:
    """``pi.durable.tasks.active`` (Pi ``#countActive``): each live task
    counted in, with the label it was counted under (decision 10), until it
    is counted out at its terminal publication or at close (``seal``), after
    which nothing counts.

    Measurements leave in the order the bookkeeping decided them, through
    one drainer at a time and never under the lock, so a close that counts a
    task out cannot overtake the publication that counted it in. A decrement
    is sent only for an increment that returned normally, so a throwing
    adapter cannot drive the sum below 0."""

    def __init__(self, telemetry: DurableTelemetry) -> None:
        self._telemetry = telemetry
        self._lock = threading.Lock()
        self._active: dict[int, str] = {}
        self._sealed = False
        self._queue: deque[tuple[int, int, str]] = deque()
        self._draining = False
        self._reached: set[int] = set()  # the drainer's own

    def count_in(
        self, scheduler: TaskScheduler, tasks: Iterable[tuple[int, Tree | TaskRecord]]
    ) -> None:
        for task_id, row in tasks:
            with self._lock:
                if self._sealed or task_id in self._active:
                    continue
            # A record is read only for a task not counted yet.
            kind = (row if isinstance(row, dict) else row.to_tree())["kind"]
            label = task_label(scheduler, kind)
            with self._lock:
                if self._sealed or task_id in self._active:
                    continue
                self._active[task_id] = label
                self._queue.append((task_id, 1, label))
        self._drain()

    def count_out(self, ids: Iterable[int]) -> None:
        with self._lock:
            for task_id in ids:
                label = self._active.pop(task_id, None)
                if label is not None:
                    self._queue.append((task_id, -1, label))
        self._drain()

    def seal(self) -> None:
        with self._lock:
            self._sealed = True
            for task_id, label in self._active.items():
                self._queue.append((task_id, -1, label))
            self._active.clear()
        self._drain()

    def _drain(self) -> None:
        with self._lock:
            if self._draining:
                return  # the running drainer sends what was queued
            self._draining = True
        try:
            while True:
                with self._lock:
                    if not self._queue:
                        self._draining = False
                        return
                    task_id, delta, label = self._queue.popleft()
                if delta < 0 and task_id not in self._reached:
                    continue
                took = self._telemetry.measure(ACTIVE, delta, {"task": label})
                if delta > 0 and took:
                    self._reached.add(task_id)
                elif delta < 0:
                    self._reached.discard(task_id)
        except BaseException:
            with self._lock:
                self._draining = False
            raise


class PhaseTracer:
    """One scheduler's phase spans and metrics: the tasks loaded at open
    that have not run yet in this process (``resumed``), its own attempt
    counts, and the live tasks ``pi.durable.tasks.active`` counted in."""

    def __init__(self, telemetry: DurableTelemetry) -> None:
        self._telemetry = telemetry
        self._lock = threading.Lock()
        self._resumed: set[int] = set()
        self._attempts: dict[int, dict[tuple[str, str], int]] = {}
        # The registered tool each tool task's call last resolved to here.
        self._tools: dict[int, str] = {}
        self._gauge = _Gauge(telemetry)

    @property
    def enabled(self) -> bool:
        return self._telemetry.root is not NOOP_TELEMETRY_CONTEXT

    def loaded(self, scheduler: TaskScheduler, rows: list[Tree]) -> None:
        """Pi ``#resumed`` and ``#track``: every live task loaded at open is
        resumed and counted in."""
        if not self.enabled:
            return
        live = [row for row in rows if row["state"]["status"] in _LIVE]
        with self._lock:
            self._resumed.update(row["id"] for row in live)
        self._gauge.count_in(scheduler, [(row["id"], row) for row in live])

    def published(
        self, scheduler: TaskScheduler, updates: list[TaskRecord], terminal: set[int]
    ) -> None:
        """A publication's task records (``terminal``: those it ended). A
        task new here and live is counted in (Pi ``#track``: created, or
        first seen); one published terminal is counted out, and its
        bookkeeping ends."""
        self.settled(terminal)
        if self.enabled:
            self._gauge.count_out(terminal)
            fresh = [(r.id, r) for r in updates if r.id not in terminal]
            self._gauge.count_in(scheduler, fresh)

    def seal(self) -> None:
        """Close listener (Pi ``#seal``): every live task is counted out,
        and nothing counts after it, so the sum is 0 after close."""
        self._gauge.seal()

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
            detached = dict(trace) if type(trace) is dict else trace
            return root if propagation is None else propagation.extract(detached)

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
        phase = phase_label(execution.names, row["state"].get("checkpoint"))
        attempt, resumed = self._count(row["id"], execution.mode, phase)
        tool = execution.definition.name == TOOL_NAME
        if tool and invocation.tool is None:
            # What an earlier invocation of the task resolved; the name this
            # invocation resolves lives on it, so a settlement (``settled``)
            # that drops the entry before the span ends cannot lose it.
            invocation.tool = self._tool(row["id"])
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
        started = perf_counter()
        try:
            result.append(await work())
            return result[0]
        finally:
            elapsed = (perf_counter() - started) * 1000
            invocation.telemetry = previous
            stepped = result[0] if result else None
            outcome, status = self._outcome(scheduler, invocation, stepped)
            ended: dict[str, str] = {"outcome": outcome}
            if tool:
                ended.update(_tool_attributes(invocation))
            try:
                telemetry.guard(lambda: span.set_attributes(ended), None)
                telemetry.guard(lambda: span.set_status(status), None)
                # Pi records the phase's duration on its span, before it ends
                # (decision 14: never stored, never compared).
                labels = {"task": execution.definition.name, "phase": phase}
                telemetry.measure(
                    DURATION, elapsed, {**labels, "outcome": outcome}, span
                )
            finally:
                telemetry.guard(lambda: span.end(), None)

    def _outcome(
        self, scheduler: TaskScheduler, invocation: _Invocation, stepped: object
    ) -> tuple[str, SpanStatus]:
        """Pi's outcome from the task's state after the phase's decision:
        ``next=<phase>`` when the invocation goes on, else how it ended."""
        with scheduler._guard:
            record = scheduler._index.get(invocation.task_id)
        if record is None:  # its chain ended and left the mirror (DE45g2)
            record = scheduler._ended(invocation.task_id)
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
            names = invocation.execution.names
            return f"next={phase_label(names, state.get('checkpoint'))}", _OK
        return "aborted", _OK

    def resolved_tool(self, invocation: _Invocation, name: str) -> None:
        if self.enabled:
            invocation.tool = name
            with self._lock:
                self._tools[invocation.task_id] = name

    def _tool(self, task_id: int) -> str | None:
        with self._lock:
            return self._tools.get(task_id)

    def settled(self, ids: set[int]) -> None:
        """Tasks published terminal run no phase again (Pi deletes them
        from ``#resumed`` at settlement): their bookkeeping ends."""
        if ids:
            with self._lock:
                self._resumed.difference_update(ids)
                for task_id in ids:
                    self._attempts.pop(task_id, None)
                    self._tools.pop(task_id, None)

    def forget(self) -> None:
        """Close (Pi ``#seal``): no count outlives its scheduler."""
        with self._lock:
            self._resumed.clear()
            self._attempts.clear()
            self._tools.clear()


def _span(invocation: _Invocation) -> TelemetryContext | None:
    return invocation.telemetry


def _tool_attributes(invocation: _Invocation) -> dict[str, str]:
    """Pi ``readCall``'s tool attributes on every phase of a tool task: the
    registered tool its call resolved to in this process (``unresolved``
    when none did) and the tool task's own ID."""
    name = UNRESOLVED if invocation.tool is None else invocation.tool
    return {"tool.name": name, "tool.call_id": str(invocation.task_id)}


def _same_phase(before: object, phase: object) -> bool:
    """Whether the stored checkpoint ``before`` already runs ``phase``;
    phase names compare by UTF-16 identity, as dispatch compares them."""
    if type(before) is not dict:
        return False
    previous = before.get("phase")
    if type(previous) is str and type(phase) is str:
        return identity(previous) == identity(phase)
    return bool(previous == phase)


def _moved(current: Tree, state: object) -> object:
    """The new running phase a commit's state moves to, else ``_SAME``."""
    if type(state) is not dict or state.get("status") != "running":
        return _SAME
    before, after = current["state"].get("checkpoint"), state.get("checkpoint")
    phase = after.get("phase") if type(after) is dict else None
    if _same_phase(before, phase):
        return _SAME
    return phase


def checkpoint(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    tx: object,
    current: Tree,
    state: object,
) -> None:
    """Pi ``pi.durable.checkpoint``: a runtime commit that moves the running
    phase records it on the phase span once that commit stored; the phase is
    labelled against the running definition."""
    span = _span(invocation)
    phase = _moved(current, state)
    if span is None or phase is _SAME:
        return
    label = phase_label(invocation.execution.names, {"phase": phase})
    telemetry = scheduler._session._telemetry
    when_stored(
        tx, lambda: telemetry.event(span, "pi.durable.checkpoint", {"phase": label})
    )


def resolved_tool(runtime: Any, name: str) -> None:
    """A tool task's call resolved to the registered tool ``name``; its
    phases carry it as ``tool.name`` (Pi ``readCall``)."""
    runtime._scheduler._phases.resolved_tool(runtime._invocation, name)


def replay(runtime: Any, name: str | None) -> None:
    """Pi ``pi.durable.replay``: a nested call answered from its stored
    result, on the calling phase."""
    span = _span(runtime._invocation)
    if span is None:
        return
    runtime._scheduler._session._telemetry.event(
        span, "pi.durable.replay", {"tool.name": UNRESOLVED if name is None else name}
    )
