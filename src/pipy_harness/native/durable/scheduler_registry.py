"""The scheduler's link to an agent source's registry (DE23).

With an ``AgentSource`` the registry's extension tasks are the scheduler's
generic definitions, synced from its current snapshot; a run hands over to a
replacement after durable progress or keeps its definition, reported once
(``TaskOutdated``). A failed migration is remembered and reported once per
task and definition (``MigrationFailed``).

Based on Pi durable 1.5.0 scheduler.ts (f9a26365), MIT, Mario Zechner.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from .definition_generation import RESERVED, DefinitionBinding, DefinitionGeneration
from .task_graph import blocked_changed
from .task_values import identity
from .tool_gates import wake_gates

if TYPE_CHECKING:
    from .generation_agent import AgentSource
    from .registry import RegistrySnapshot
    from .scheduler import TaskScheduler, Tree, _Invocation
    from .tasks import Task

Outdated = list[tuple["Tree", DefinitionBinding | None]]

# Only the built-in kinds that read the agent pin a phase snapshot.
_READS_AGENT = ("pi.generation", "pi.tool")


class TaskOutdated(RuntimeError):
    """Reported when a running task keeps its old definition because the
    registry's replacement cannot take it (Pi ``task_outdated``)."""

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


class MigrationFailed(RuntimeError):
    """Reported when a task's stored state could not be migrated to its newer
    definition, which blocks it until the registry changes (Pi
    ``migration_failed``). ``cause`` is what ``migrate`` raised (its
    traceback detached), or ``None`` for a definition without ``migrate``;
    the message is that error's (Pi reports the error itself)."""

    def __init__(
        self, row: Tree, version: int | float, cause: Exception | None
    ) -> None:
        if cause is None:
            from .restart_policy import number_text

            message = (
                f"Task {row['kind']} version {number_text(version)} has no "
                f"migration from {number_text(row['version'])}"
            )
        else:
            message = str(cause)
        super().__init__(message)
        self.task_id: int = row["id"]
        self.kind: str = row["kind"]
        self.conversation_id: int = row["conversationId"]
        self.cause = cause
        self.__cause__ = cause


def migration_failed(
    scheduler: TaskScheduler,
    row: Tree,
    binding: DefinitionBinding,
    extension: str | None,
    cause: Exception | None = None,
) -> None:
    """Remember that ``row`` cannot migrate to ``binding`` (Pi
    ``#failedMigrations``) and report it (``migration_failed``, the error
    ``migrate`` raised, else a ``MigrationFailed``), once per task
    and definition. Called on the Session line where the migration was
    tried, so the report precedes the commit trying it, as in Pi; a sink
    cannot call the Session from there (``ReentrantSessionCall``)."""
    with scheduler._guard:
        previous = scheduler._migration_failures.get(row["id"])
        scheduler._migration_failures[row["id"]] = binding
    if previous is not binding:
        # Blocked now without a commit: the task graph must hear it (Pi).
        blocked_changed(scheduler)
    if previous is binding:
        return
    del previous
    if cause is not None:
        # A kept report must not keep the scheduler's frames alive.
        cause.__traceback__ = None
    error: Exception = (
        cause
        if cause is not None
        else MigrationFailed(row, binding.captured.version, None)
    )
    from .reports import Report
    from .scheduler_reports import report, row_task

    report(
        scheduler,
        Report("migration_failed", error, task=row_task(row), extension=extension),
    )


def generic_migration(
    scheduler: TaskScheduler,
    row: Tree,
    binding: DefinitionBinding,
    extension: str | None,
    owner: _Invocation | None,
) -> tuple[Task[Any, Any, Any], Tree] | None:
    """Migrate a generic task to its newer definition, once per task and
    definition. Only a pass the reserving drain's rule admits migrates
    (``_can_dispatch(owner)``): a pause retains an owned drain's work and a
    parked run's beside work (DE31j decision 77, DE31j2)."""
    from .records import TaskRecord
    from .tasks import migrate

    definition = binding.captured
    with scheduler._guard:
        if not scheduler._can_dispatch(owner):
            return None
        failed = scheduler._migration_failures.get(row["id"]) is binding
    if failed:
        return None
    try:
        migrated = cast("Tree", TaskRecord(migrate(definition, row)).to_tree())
    except Exception as error:  # noqa: BLE001 - trusted callback failure is finite metadata
        # Remembered and reported on the line; nothing was staged. _reserve
        # continues this pass, so later eligible work needs no extra wake.
        migration_failed(scheduler, row, binding, extension, error)
        return None
    return definition, migrated


def check_agent(agent: AgentSource | None, generation: DefinitionGeneration) -> None:
    """With an agent source, extension definitions come only from its registry."""
    from .generation_agent import AgentSource

    if agent is None:
        return
    if type(agent) is not AgentSource:
        raise TypeError("The scheduler's agent is an AgentSource")
    if any(key not in RESERVED for key in generation.bindings):
        raise ValueError(
            "With an agent source, extension task definitions come from its registry"
        )


def refuse_publication(scheduler: TaskScheduler) -> None:
    if scheduler._agent is not None:
        raise RuntimeError("Task definitions of this scheduler come from its registry")


def subscribe(scheduler: TaskScheduler) -> None:
    agent = scheduler._agent
    if agent is not None:
        scheduler._unsubscribe = agent.registry.subscribe(
            lambda: _registry_changed(scheduler)
        )


def unsubscribe(scheduler: TaskScheduler) -> None:
    unsubscribe, scheduler._unsubscribe = scheduler._unsubscribe, None
    if unsubscribe is not None:
        unsubscribe()


def _registry_changed(scheduler: TaskScheduler) -> None:
    """A registry publication may unblock work or hand a task over (Pi
    ``#notifyBlocked`` and ``#kick``). Runs in the installer's thread,
    so it only posts the sync and the wake to the phase loop."""
    with scheduler._guard:
        closed = scheduler._owner._line_sealed or scheduler._host_done
    if not closed:
        try:
            scheduler._post(lambda: _registry_published(scheduler))
        except RuntimeError:
            return  # The phase loop closed meanwhile.


def _registry_published(scheduler: TaskScheduler) -> None:
    # Syncing now also releases a displaced snapshot while paused.
    try:
        sync_registry(scheduler)
    except BaseException as error:  # noqa: BLE001 - the sync runs no extension code
        scheduler._session.fail(error)
        return
    blocked_changed(scheduler)
    wake_gates(scheduler)
    scheduler._kick()


def sync_registry(scheduler: TaskScheduler) -> None:
    """Bring the generic definitions in line with the agent source's
    current registry snapshot (DE23). Never call under the guard.

    Built-in definitions stay the constructor's. An extension task keeps
    the binding it had (by Task object identity, also through a
    remembered failed migration), so a reinstalled definition is the same
    definition and a new Task object is a changed one. A displaced
    binding stays referenced only by the invocations that still run it.
    The registry captured each declaration when it first published it.
    """
    source = scheduler._agent
    if source is None:
        return
    guard = scheduler._guard
    while True:
        # Read with the synced snapshot, so an older read can never
        # replace a newer sync.
        with guard:
            synced = scheduler._synced
            snapshot = source.registry.snapshot()
            previous = scheduler._definition_generation
            failures = tuple(scheduler._migration_failures.values())
        if synced is snapshot:
            return
        candidate = _registry_generation(snapshot, previous, failures)
        with guard:
            current = scheduler._synced is synced
            if current:
                scheduler._synced = snapshot
                scheduler._definition_generation = candidate
                scheduler._refused_rounds.clear()
        # Displaced references are released outside the condition.
        del previous, failures
        if current:
            return


def _registry_generation(
    snapshot: RegistrySnapshot[Any],
    previous: DefinitionGeneration,
    failures: tuple[DefinitionBinding, ...],
) -> DefinitionGeneration:
    """The constructor's built-ins plus the snapshot's extension tasks,
    reusing known bindings by Task identity."""
    known = (*previous.bindings.values(), *failures)
    bindings = [
        binding for key, binding in previous.bindings.items() if key in RESERVED
    ]
    installers: dict[bytes, str] = {}
    # The snapshot's declarations were captured when first published, so
    # reflection on an installed Task changes nothing here. A known binding
    # of the same Task is reused only for the same published name.
    for task, declaration, extension in snapshot.extension_tasks():
        key = identity(declaration.name)
        reused = next(
            (b for b in known if b.source is task and identity(b.captured.name) == key),
            None,
        )
        bindings.append(
            reused if reused is not None else DefinitionBinding(task, declaration)
        )
        installers[key] = extension
    return DefinitionGeneration(bindings, installers)


def pin_phase_snapshot(
    scheduler: TaskScheduler, invocation: _Invocation, current: Tree
) -> None:
    """Pi's phase snapshot: taken as the phase starts, so a publication
    during the phase applies from the next one. Only the built-in kinds that
    read the agent pin it, so an unrelated long phase keeps no removed
    extension alive."""
    agent = scheduler._agent
    if agent is not None and current["kind"] in _READS_AGENT:
        invocation.snapshot = agent.registry.snapshot()


def keeps_definition(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    current: Tree,
    outdated: Outdated,
) -> bool:
    """After durable progress: whether the run keeps its definition.

    A run keeps the definition it was reserved with while that is still
    the current one. When the registry now holds a replacement that can
    take the task (the same version, or a newer one with a migration not
    known to fail), the run hands over. Otherwise it keeps running under
    the old definition, which is reported once per replacement (Pi
    ``task_outdated``) after the commit, into ``outdated``.
    """
    if scheduler._agent is None:
        return True
    sync_registry(scheduler)
    key = identity(current["kind"])
    with scheduler._guard:
        binding = scheduler._definition_generation.bindings.get(key)
        failed = scheduler._migration_failures.get(current["id"])
    if binding is not None and binding.captured is invocation.execution.definition:
        return True
    if binding is not None and key not in RESERVED:
        version = binding.captured.version
        if version == current["version"] or (
            version > current["version"]
            and binding.captured.migrate is not None
            and failed is not binding
        ):
            return False
    if invocation.outdated is not binding:
        invocation.outdated = binding
        outdated.append((current, binding))
    return True


def report_outdated(
    scheduler: TaskScheduler, invocation: _Invocation, outdated: Outdated
) -> None:
    """Report each kept old definition, outside the line, so a report sink
    cannot block it."""
    for current, binding in outdated:
        if binding is None:
            reason = "missing_task"
        elif binding.captured.version < current["version"]:
            reason = "task_too_old"
        else:
            reason = "migration_failed"
        error = TaskOutdated(
            f"Task {current['id']} keeps running under its old "
            f"{current['kind']} definition",
            reason,
        )
        from .reports import Report
        from .scheduler_reports import report, row_task

        report(
            scheduler,
            Report(
                "task_outdated",
                error,
                task=row_task(current),
                extension=invocation.extension,
                reason=reason,
            ),
            invocation,
        )
