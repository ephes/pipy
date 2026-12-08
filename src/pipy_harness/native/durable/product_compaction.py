"""Durable compaction in the product session (DE29h).

The product registers the ``pi.compaction`` definition its profile builds
(beside the generation and the tool), so its scheduler runs compactions and
its inspection knows them. This module holds the product-side rules the
facade (``durable_product_api.py``) calls at its sites:

- the policy source: a product ``settings`` option (a ``HarnessSettings``
  value or getter); without one Pi's values with ``enabled: false``, so a
  manual ``compact()`` works and no threshold or overflow compaction starts;
- which live compactions a product run admits around it (conversation-owned
  ones, and the one the selected generation waits for), for the preflight,
  the admission gates and the reopen;
- the closed :class:`DurableCompaction` value ``compact()`` returns, read
  from the terminal task, and the ``pipy.live`` status a surface shows.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .agent_settings import HarnessSettings, SettingsSource
from .compaction_task import COMPACTION_NAME
from .generation_compaction import _blocked_checkpoint
from .generation_tasks import GENERATION_NAME
from .inspection_read import peek_document, tasks
from .product_values import DurableProductError, UnsupportedDurableCapability
from .storage import Storage
from .submissions import LIVE

Tree = dict[str, Any]

# Pi's compaction values with ``enabled: false``: product runs keep their
# behaviour until the DE44 default switch (coordinator 2026-12-08).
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
    storage: Storage, cid: int, run_id: int, placers: frozenset[int]
) -> bool:
    """Whether the run ``run_id`` was started by one of ``placers``: its
    first input entry was placed by that task (a compaction's idle drain,
    DE29c, or a followed run's ending boundary). A run a host admission
    started is not."""
    from .product_binding import run_membership
    from .records import ConversationId, EntryId, SubmissionId

    run = run_membership(storage, cid, run_id)
    first = storage.submission(SubmissionId(run["inputs"][0]))
    entry_id = None if first is None else first.to_tree().get("entry")
    if type(entry_id) is not int:
        return False
    found = storage.entry(EntryId(entry_id), conversation_id=ConversationId(cid))
    if found is None:
        return False
    return found.entry.to_tree().get("byTaskId") in placers
