"""Idle private definition publication on the existing Session line."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .definition_generation import DefinitionBinding, DefinitionGeneration
from .session import SessionClosedError, SessionFailed
from .task_graph import blocked_changed
from .task_values import identity

if TYPE_CHECKING:
    from .generation_agent import AgentSource
    from .scheduler import TaskScheduler
    from .tasks import Task


def _ready(failure: BaseException | None, closed: bool, opened: bool) -> None:
    if failure is not None:
        raise SessionFailed(failure) from failure
    if closed:
        raise SessionClosedError()
    if not opened:
        raise RuntimeError("Open the scheduler before publishing definitions")


def _busy(
    scheduler: TaskScheduler, key: bytes, incoming: DefinitionBinding | None
) -> bool:
    # Called under the Session condition. A published mark fences the old
    # run. Only its own definition can be replaced before it retires. Every
    # main invocation counts, the main slot's and the parked ones (DE31k).
    from .run_slots import lanes

    running = lanes(scheduler)
    if not running:
        return scheduler._draining
    return not all(
        invocation.mark_published
        and incoming is not None
        and key == identity(invocation.execution.definition.name)
        and incoming.captured.version == invocation.execution.definition.version
        for invocation in running
    )


def publish(
    scheduler: TaskScheduler, key: bytes, incoming: DefinitionBinding | None
) -> bool:
    """Incoming data is already detached; no source Task is reread on the line.

    A change may block or unblock live tasks: a mounted task graph refreshes
    its blocked reasons after it (Pi ``subscribeBlocked``).
    """
    changed = _publish(scheduler, key, incoming)
    if changed:
        blocked_changed(scheduler)
    return changed


def _publish(
    scheduler: TaskScheduler, key: bytes, incoming: DefinitionBinding | None
) -> bool:

    def change() -> bool:
        with scheduler._guard:
            failure = scheduler._owner._failure
            closed = scheduler._owner._line_sealed or scheduler._host_done
            opened = scheduler._opened
            previous = scheduler._definition_generation
            failures = tuple(scheduler._migration_failures.values())
        _ready(failure, closed, opened)
        binding = incoming
        if incoming is not None:
            known = next(
                (
                    item
                    for item in (*previous.bindings.values(), *failures)
                    if item.source is incoming.source
                ),
                None,
            )
            if known is not None:
                if not known.matches(incoming):
                    raise ValueError("Known task declaration changed; use a new Task")
                binding = known
        with scheduler._guard:
            blocked = _busy(scheduler, key, incoming)
        if blocked:
            raise RuntimeError("Task scheduler is busy")
        entries = dict(previous.bindings)
        changed = entries.get(key) is not binding
        if binding is None:
            entries.pop(key, None)
        else:
            entries[key] = binding
        candidate = DefinitionGeneration(entries.values()) if changed else previous
        # The line serializes catalog readers/writers. The condition additionally
        # excludes service admission, which can happen while preparing a value.
        with scheduler._guard:
            failure = scheduler._owner._failure
            closed = scheduler._owner._line_sealed or scheduler._host_done
            opened = scheduler._opened
            blocked = _busy(scheduler, key, incoming)
            accepted = failure is None and not closed and opened and not blocked
            if accepted and changed:
                scheduler._definition_generation = candidate
                scheduler._refused_rounds.clear()
            wake = accepted and scheduler._enabled and (incoming is not None or changed)
        _ready(failure, closed, opened)
        if blocked:
            raise RuntimeError("Task scheduler is busy")
        # Keep all displaced references alive until outside the condition; their
        # destructors may still be on the line and must obey reentry refusal.
        del previous, failures, entries
        if wake or (changed and scheduler._on_wake is not None):
            scheduler._notify()
        return changed

    method = "remove_definition" if incoming is None else "install_definition"
    return scheduler._session._on_line_sync(method, change)


def rebind_builtins(
    scheduler: TaskScheduler, definitions: tuple[Task[Any, Any, Any], ...]
) -> None:
    """Replace built-in definitions (``pi.generation``, ``pi.tool``,
    ``pi.compaction``) of an opened scheduler that runs nothing (DE43c5: a
    product's model change rebinds them to its new header selection).

    Extension definitions and their installers stay; a registry sync keeps
    the replaced built-ins (it reuses every reserved binding). Called on the
    Session line, so no commit or dispatch reads a half-replaced catalog.
    """
    from .definition_generation import RESERVED
    from .run_slots import lanes

    incoming = [DefinitionBinding.own(task) for task in definitions]
    if any(identity(b.captured.name) not in RESERVED for b in incoming):
        raise ValueError("Only built-in task definitions are rebound")

    def change() -> None:
        while True:
            with scheduler._guard:
                failure = scheduler._owner._failure
                closed = scheduler._owner._line_sealed or scheduler._host_done
                opened = scheduler._opened
                busy = bool(lanes(scheduler)) or scheduler._draining
                previous = scheduler._definition_generation
            _ready(failure, closed, opened)
            if busy:
                raise RuntimeError("Task scheduler is busy")
            entries = dict(previous.bindings)
            for binding in incoming:
                entries[identity(binding.captured.name)] = binding
            candidate = DefinitionGeneration(entries.values(), previous.installers)
            with scheduler._guard:
                if scheduler._definition_generation is previous and not (
                    lanes(scheduler) or scheduler._draining
                ):
                    scheduler._definition_generation = candidate
                    scheduler._refused_rounds.clear()
                    return
            del previous, candidate, entries

    scheduler._session._on_line_sync("rebind_builtins", change)


def replace_agent(scheduler: TaskScheduler, agent: AgentSource | None) -> None:
    """Replace the agent source of an opened scheduler that runs nothing
    (DE44zh: an ordinary route rebound its catalog within its lifetime, so
    the next run plans its tools from ``agent``, as an open with that
    catalog would). The extension definitions follow the new registry (none
    without an agent); the built-ins stay, for ``rebind_builtins``. Called on
    the Session line."""
    from .definition_generation import RESERVED
    from .run_slots import lanes
    from .scheduler_registry import check_agent, subscribe, sync_registry, unsubscribe

    def change() -> None:
        with scheduler._guard:
            failure = scheduler._owner._failure
            closed = scheduler._owner._line_sealed or scheduler._host_done
            opened = scheduler._opened
            busy = bool(lanes(scheduler)) or scheduler._draining
            previous = scheduler._definition_generation
        _ready(failure, closed, opened)
        if busy:
            raise RuntimeError("Task scheduler is busy")
        builtins = [b for k, b in previous.bindings.items() if k in RESERVED]
        check_agent(agent, DefinitionGeneration(builtins))
        unsubscribe(scheduler)
        with scheduler._guard:
            scheduler._agent = agent
            scheduler._synced = None
            scheduler._definition_generation = DefinitionGeneration(builtins)
            scheduler._refused_rounds.clear()
        del previous, builtins
        subscribe(scheduler)
        sync_registry(scheduler)

    scheduler._session._on_line_sync("replace_agent", change)
