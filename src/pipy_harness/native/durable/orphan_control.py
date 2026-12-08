"""Explicit generic orphan settlements on the Session line."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, cast

from . import run_slots
from .ownership_query import require_unmarked_root_leaf
from .scheduler_registry import migration_failed
from .session import SessionClosedError, SessionFailed
from .session_core import SyncTx
from .task_values import identity
from .tasks import migrate

if TYPE_CHECKING:
    from .definition_generation import DefinitionBinding, DefinitionGeneration
    from .scheduler import TaskScheduler

OrphanResult = Literal["orphaned", "terminal"]
OrphanEligibility = Literal[
    "missing_task", "task_too_old", "migration_failed", "missing_migration"
]


def _admit(scheduler: TaskScheduler) -> None:
    with scheduler._guard:
        failure = scheduler._owner._failure
        closed = scheduler._owner._line_sealed or scheduler._host_done
        opened = scheduler._opened
        busy = run_slots.busy(scheduler)  # every slot (DE31k)
    if failure is not None:
        raise SessionFailed(failure) from failure
    if closed:
        raise SessionClosedError()
    if not opened:
        raise RuntimeError("Open the scheduler before orphaning a task")
    if busy:
        raise RuntimeError("Task scheduler is busy")


def _classify(
    scheduler: TaskScheduler,
    record: dict[str, Any],
    generation: DefinitionGeneration | None = None,
) -> tuple[OrphanEligibility | None, DefinitionBinding | None, str | None]:
    """Classify the current registry binding (or ``generation``'s) on an
    occupied Session line, returning the binding classified and its
    installer, so a registry change in between cannot swap it. A definition
    without ``migrate`` is ``missing_migration`` even once remembered as
    failed."""
    if generation is None:
        scheduler._sync_registry()
    with scheduler._guard:
        if generation is None:
            generation = scheduler._definition_generation
        key = identity(record["kind"])
        binding = generation.bindings.get(key)
        failed = scheduler._migration_failures.get(record["id"])
    extension = generation.installers.get(key)
    if binding is None:
        return "missing_task", None, extension
    if binding.captured.version < record["version"]:
        return "task_too_old", binding, extension
    if binding.captured.version > record["version"]:
        if binding.captured.migrate is None:
            return "missing_migration", binding, extension
        if failed is binding:
            return "migration_failed", binding, extension
    return None, binding, extension


def _blocked(
    scheduler: TaskScheduler, record: dict[str, Any]
) -> OrphanEligibility | None:
    return _classify(scheduler, record)[0]


def resolve_abort(
    scheduler: TaskScheduler,
    record: dict[str, Any],
    generation: DefinitionGeneration | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Resolve an ordinary explicit target before staging its mark or receipt,
    against the current definitions or ``generation``'s."""
    reason, binding, extension = _classify(scheduler, record, generation)
    if reason == "missing_migration":
        assert binding is not None
        migration_failed(scheduler, record, binding, extension)
        return record, "migration_failed"
    if reason is not None:
        return record, reason
    assert binding is not None
    if binding.captured.version == record["version"]:
        return record, None
    try:
        migrated = migrate(binding.captured, record)
    except Exception as error:  # noqa: BLE001 - malformed or throwing migration is blocked
        # Like Pi's failed-migration cache: a held restart mark does not call
        # migrate again for this binding, and inspection reports the failure.
        migration_failed(scheduler, record, binding, extension, error)
        return record, "migration_failed"
    return migrated, None


def _require_eligibility(
    scheduler: TaskScheduler,
    record: dict[str, Any],
    eligibility: OrphanEligibility,
) -> None:
    from .scheduler import UnsupportedTaskExecution

    if _blocked(scheduler, record) == eligibility:
        return
    messages = {
        "missing_task": "Task definition is present",
        "task_too_old": "Task definition is not older than the stored task",
        "migration_failed": "Task has no observed failed migration for its current definition",
        "missing_migration": "Task has no strictly newer definition without a migration handler",
    }
    raise UnsupportedTaskExecution(messages[eligibility])


def orphan(
    scheduler: TaskScheduler,
    task_id: int,
    eligibility: OrphanEligibility,
) -> OrphanResult:
    from .scheduler import UnsupportedTaskExecution, _state

    reason = "migration_failed" if eligibility == "missing_migration" else eligibility

    def change(tx: SyncTx) -> OrphanResult:
        _admit(scheduler)
        saved = tx.task(task_id)
        if saved is None:
            raise ValueError("Unknown task")
        record = cast(dict[str, Any], saved.to_tree())
        if record["kind"].startswith("pi."):
            raise UnsupportedTaskExecution("Built-in tasks cannot be orphaned here")
        if record["state"]["status"] == "terminal":
            return "terminal"
        require_unmarked_root_leaf(tx, record)
        _require_eligibility(scheduler, record, eligibility)
        candidate = _state(
            record,
            {
                "status": "terminal",
                "outcome": {"status": "orphaned", "reason": reason},
            },
        )
        # No condition spans I/O or reference disposal. After this admission the
        # occupied line excludes successor reservation/catalog publication until
        # this real commit settles. Existing Tx assembly owns document retirement.
        _admit(scheduler)
        tx.set_task(candidate)
        return "orphaned"

    return scheduler._session.commit(change)
