"""Durable compaction in the product session (DE29h).

The product registers the ``pi.compaction`` definition its profile builds
(beside the generation and the tool), so its scheduler runs compactions and
its inspection knows them. This module holds the product-side rules the
facade (``durable_product_api.py``) calls at its sites:

- the policy source: a product ``settings`` option (a ``HarnessSettings``
  value or getter), which the ordinary routes fill from their settings
  (``ordinary_startup.harness_settings``); without one Pi's values with
  ``enabled: false``, so a manual ``compact()`` works and no threshold or
  overflow compaction starts;
- which live compactions a product run admits around it (conversation-owned
  ones, and the one the selected generation waits for), for the preflight,
  the admission gates and the reopen;
- the closed :class:`DurableCompaction` value ``compact()`` returns, read
  from the terminal task, and the ``pipy.live`` status a surface shows.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from .agent_settings import HarnessSettings, SettingsSource
from .compaction_task import COMPACTION_NAME, automatic_failures
from .generation_compaction import _blocked_checkpoint
from .generation_tasks import GENERATION_NAME
from .inspection_read import peek_document, tasks
from .product_values import DurableProductError, UnsupportedDurableCapability
from .storage import Storage, StorageWrite
from .submissions import LIVE

if TYPE_CHECKING:
    from .session_core import CommitPublication, Session

Tree = dict[str, Any]

# Pi's compaction values with ``enabled: false``: an explicit SDK or
# ``pipy durable`` run pays for no summary it did not ask for.
PRODUCT_COMPACTION = HarnessSettings(compaction={"enabled": False})


def product_settings(settings: object) -> SettingsSource:
    """The policy source of a product's compaction definition."""
    if settings is None:
        return PRODUCT_COMPACTION
    if type(settings) is HarnessSettings or callable(settings):
        return settings
    raise UnsupportedDurableCapability


def waited_compaction(root: Tree) -> int | None:
    """The blocking or overflow compaction a generation root waits for
    (``waiting`` on exactly it, a ``prepare`` checkpoint with ``compacted``)."""
    state = root["state"]
    task_id = _blocked_checkpoint(state.get("checkpoint"))
    if task_id is None or state["status"] != "waiting" or state.get("on") != [task_id]:
        return None
    return task_id


def admitted_compaction(row: Tree, root: Tree | None) -> bool:
    """A live ``pi.compaction`` a product run admits beside ``root``: owned
    by the conversation, or the one the generation ``root`` waits for."""
    if row["kind"] != COMPACTION_NAME:
        return False
    if root is not None and row["conversationId"] != root["conversationId"]:
        return False
    if "owner" not in row:
        return True
    return (
        root is not None
        and row["owner"] == root["id"]
        and waited_compaction(root) == row["id"]
    )


def live_compactions(storage: Storage, cid: int) -> tuple[int, ...]:
    """The conversation's live conversation-owned compactions, by ID."""
    return tuple(
        row["id"]
        for row in tasks(storage, cid)
        if row["state"]["status"] != "terminal"
        and row["kind"] == COMPACTION_NAME
        and "owner" not in row
    )


def other_live_work(storage: Storage, cid: int) -> bool:
    """Live work other than conversation-owned compactions (the admission
    gates refuse it as before)."""
    return any(
        row["state"]["status"] != "terminal"
        and not (
            row["kind"] == COMPACTION_NAME
            and "owner" not in row
            and row["conversationId"] == cid
        )
        for row in tasks(storage)
    )


def follow_failures(session: Session, bound: Callable[[], int]) -> None:
    """Report each automatic compaction of the ``bound`` conversation (an
    in-store fork changes it) that ends failed, once, whichever commit ends it (its classification, the restart
    limit, a scheduler fault or orphaning): the publication that ends the
    task also carries its ``compactionFailure``."""
    from .reports import Report, ReportTask
    from .scheduler_reports import AutomaticCompactionFailed, compaction_notice
    from .tx import DocumentChanged

    def committed(publication: CommitPublication) -> None:
        cid = bound()
        for change in publication.changes:
            if (
                type(change) is not DocumentChanged
                or change.conversation_id != cid
                or change.record.to_tree().get("kind") != LIVE.kind
            ):
                continue
            live = cast(dict[str, Any], change.value.thaw())
            failure = live.get("compactionFailure")
            if failure is None or failure["trigger"] == "manual":
                continue
            task_id = failure["taskId"]
            if not any(_task_write(other, task_id) for other in publication.changes):
                continue
            error = AutomaticCompactionFailed(
                compaction_notice(automatic_failures(live))
            )
            task = ReportTask(task_id, COMPACTION_NAME, cid)
            session._report(Report("task_error", error, task=task))

    session._follow_commits(committed)


def _task_write(change: object, task_id: int) -> bool:
    if type(change) is not StorageWrite:
        return False
    tree = cast(dict[str, Any], change.to_tree())
    return bool(tree["type"] == "task" and tree["value"]["id"] == task_id)


def compacting(storage: Storage, cid: int) -> bool:
    """Pi ``isCompacting``: ``pipy.live`` lists a compaction status."""
    saved = peek_document(storage, LIVE, cid)
    return saved is not None and bool(saved["value"].get("compactions"))


@dataclass(frozen=True, slots=True)
class DurableCompaction:
    """The terminal outcome of a manual compaction (Pi ``CompactionResult``
    with the task's status).

    ``status`` is the task outcome (``completed``, ``failed``, ``aborted``,
    ``faulted`` or ``orphaned``). A completed compaction carries the
    ``submission_id`` of its summary write (placed, or queued for the run's
    next boundary) or neither ID when it found nothing to compact or a
    ``beforeCompact`` hook declined. A failed one carries Pi's ``reason``
    (``no_model``, ``model_error``, ``restart_limit``) and ``error`` text.
    """

    task_id: int
    status: str
    entry_id: int | None = None
    submission_id: int | None = None
    reason: str | None = None
    error: str | None = None

    def to_tree(self) -> dict[str, Any]:
        """Pi's RPC ``compact`` data for a completed compaction: the
        ``CompactionResult`` fields that are set."""
        result: dict[str, Any] = {}
        if self.entry_id is not None:
            result["entryId"] = self.entry_id
        if self.submission_id is not None:
            result["submissionId"] = self.submission_id
        return result


def compaction_outcome(row: Tree) -> DurableCompaction:
    """The value of a terminal ``pi.compaction`` row."""
    outcome = row["state"]["outcome"]
    status = outcome["status"]
    if status == "completed":
        result = outcome.get("result")
        result = result if type(result) is dict else {}
        entry, submission = result.get("entryId"), result.get("submissionId")
        return DurableCompaction(
            row["id"],
            status,
            entry if type(entry) is int else None,
            submission if type(submission) is int else None,
        )
    error = outcome.get("error")
    message = reason = None
    if type(error) is dict:
        message = error.get("message") if type(error.get("message")) is str else None
        detail = error.get("detail")
        if type(detail) is dict and type(detail.get("reason")) is str:
            reason = detail["reason"]
    elif status == "orphaned" and type(outcome.get("reason")) is str:
        reason = outcome["reason"]
    return DurableCompaction(row["id"], status, reason=reason, error=message)


def terminal_compaction(storage: Storage, task_id: int) -> DurableCompaction | None:
    """The compaction's outcome once terminal, else ``None``."""
    from .records import TaskId

    found = storage.task(TaskId(task_id))
    if found is None:
        raise DurableProductError("incompatible")
    row: Tree = found.to_tree()
    if row["kind"] != COMPACTION_NAME:
        raise DurableProductError("incompatible")
    if row["state"]["status"] != "terminal":
        return None
    return compaction_outcome(row)


def latest_active(storage: Storage, value: Tree) -> bool:
    """Whether the product's latest run is still active (Pi busy)."""
    from .product_binding import run_membership

    latest = value.get("latest_generation")
    if latest is None:
        return any(
            row["kind"] == GENERATION_NAME and row["state"]["status"] != "terminal"
            for row in tasks(storage, value["conversation"])
        )
    return bool(run_membership(storage, value["conversation"], latest)["active"])


def drained_by(
    storage: Storage, value: Tree, run_id: int, placers: frozenset[int]
) -> frozenset[int] | None:
    """The runs from ``run_id`` back to a compaction's drain or one of
    ``placers`` (runs already followed), if ``run_id`` descends from them,
    else ``None``.

    A run's first input entry names the task that placed it: a compaction's
    idle drain (DE29c) or the ending boundary of an earlier run (its
    generation or a retry of it). Any compaction counts, also one admitted
    after the drive started: the drive's scheduler ran its summary. The
    chain is followed back run by run, so a run whose predecessor the caller
    never observed still counts. A run a host admission started is not
    drained by anyone."""
    from .product_binding import generation_run, run_membership
    from .records import ConversationId, EntryId, SubmissionId, TaskId

    cid = value["conversation"]
    chain: set[int] = set()
    current = run_id
    while True:
        run = run_membership(storage, cid, current)
        first = storage.submission(SubmissionId(run["inputs"][0]))
        entry_id = None if first is None else first.to_tree().get("entry")
        if type(entry_id) is not int:
            return None
        found = storage.entry(EntryId(entry_id), conversation_id=ConversationId(cid))
        if found is None:
            return None
        placer = found.entry.to_tree().get("byTaskId")
        if type(placer) is not int:
            return None
        chain.add(current)
        task = storage.task(TaskId(placer))
        if placer in placers or (
            task is not None and task.to_tree()["kind"] == COMPACTION_NAME
        ):
            return frozenset(chain)
        earlier = generation_run(storage, value, placer)
        if earlier is None or earlier >= current:
            return None
        if earlier in placers:
            return frozenset(chain)
        current = earlier
