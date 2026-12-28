"""Run ends: the ``onRunEnd`` hooks (Pi durable 1.11).

Adapted from Pi durable 1.12.0 (145f6b3a1f9239e82e587ad60a17290227ae1b55)
``src/harness/run-ends.ts`` and ``live.ts`` (``settleRun``), MIT Copyright
(c) 2025 Mario Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

The commit that ends a run notes how it ended and which extensions its
conversation selected then. Once that commit is stored and off the Session
line, the scheduler that made it calls the ``onRunEnd`` hooks of those
extensions, in extension order, against the registry and settings of that
moment. A hook only observes: it is started and never awaited, its failure is
reported, and nothing is stored for it. So the call is made by the process
that stored the ending commit, or, after a crash right behind it, by none.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

from pipy_harness.exit_signals import TerminationExit

from .records import OMITTED, EntryRecord
from .storage import Cursor, EntryQuery, Page

if TYPE_CHECKING:
    from .documents import Doc, DocFamily
    from .scheduler import TaskScheduler
    from .session_core import AsyncTx
    from .tx import CommittedDocument

Tree = dict[str, Any]
ON_RUN_END = "onRunEnd"
# Pi ``RunCut``: how the tasks a run waited for after it answered were cut.
RunCut = Literal["aborted", "faulted", "orphaned", "restart_limit"]


@dataclass(frozen=True, slots=True)
class _Note:
    conversation_id: int
    end: Tree
    extensions: object


class RunEndApi:
    """What an ``onRunEnd`` hook may use (Pi ``RunEndApi``): the clock and
    committed reads. No task runs the hook, so it has no task ID and no
    memos."""

    def __init__(self, scheduler: TaskScheduler, conversation_id: int) -> None:
        self._scheduler = scheduler
        self._conversation_id = conversation_id

    @property
    def conversation_id(self) -> int:
        return self._conversation_id

    def now(self) -> float:
        """The scheduler's clock."""
        return self._scheduler._now()

    async def snapshot(
        self,
        token: Doc[Any] | DocFamily[Any, Any],
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
    ) -> CommittedDocument | None:
        """A committed document (``Session.asnapshot``)."""
        return await self._scheduler._session.asnapshot(
            token, conversation_id=conversation_id, task_id=task_id, key=key
        )

    async def snapshot_as_of(
        self,
        token: Doc[Any] | DocFamily[Any, Any],
        *,
        conversation_id: int,
        at: int,
        key: object = OMITTED,
    ) -> CommittedDocument | None:
        """A document as of an entry (``Session.asnapshot_as_of``)."""
        return await self._scheduler._session.asnapshot_as_of(
            token, conversation_id=conversation_id, at=at, key=key
        )

    async def entry(self, id: int) -> EntryRecord | None:
        """The committed entry ``id`` if the run's conversation sees it."""
        if type(id) is not int or id < 1:
            raise TypeError("Hook entry reads take a positive entry id")
        page = await self.entries({"minEntryId": id, "maxEntryId": id}, 1)
        return page.items[0] if page.items else None

    async def entries(
        self, query: object, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]:
        """Raw history of the run's conversation, as ``HookApi.entries``."""
        from .entry_reads import task_entry_query

        scan = task_entry_query(self._conversation_id, query, limit, cursor)
        storage = self._scheduler._owner.storage
        return await self._scheduler._session.aread_on_line(
            lambda: storage.scan_entries(scan, limit, cursor)
        )


class RunEnds:
    """The run ends one scheduler delivers, and the context their hooks get:
    its signal is set when close begins."""

    def __init__(self, scheduler: TaskScheduler) -> None:
        from .scheduler import TaskContext
        from .task_signal import TaskSignal

        self._scheduler = scheduler
        self._context = TaskContext(TaskSignal())

    def closing(self) -> None:
        self._context.signal._signal()

    def deliver(self, note: _Note) -> None:
        """Call the hooks for one stored run end (Pi ``deliver``)."""
        from .generation_agent import phase_snapshot
        from .scheduler_reports import extension_error

        scheduler = self._scheduler
        source = scheduler._agent
        if source is None:
            return
        try:
            inputs = phase_snapshot(source, scheduler=scheduler)
        except Exception:  # noqa: BLE001 - phase_snapshot reported the getter's error
            return
        # Every hook is resolved before one is called: a hook that installs
        # or removes an extension changes the next run end, not this one.
        calls = _handlers(note.extensions, inputs.registry, inputs.settings)
        api = RunEndApi(scheduler, note.conversation_id)
        signal = self._context.signal

        def failed(extension: str, late: bool, error: BaseException) -> None:
            if late and signal.cancelled:
                return  # the hook did as its context asked
            extension_error(scheduler, None, error, extension, note.conversation_id)

        for extension, handler in calls:
            self._call(handler, dict(note.end), api, partial(failed, extension))

    def _call(
        self,
        handler: Callable[..., object],
        end: Tree,
        api: RunEndApi,
        failed: Callable[[bool, BaseException], None],
    ) -> None:
        """Start one hook. An awaitable it returns runs on this loop, never
        awaited here; the scheduler's stop cancels it."""
        from .generation_transport import WorkerExit, exit_text
        from .session_core import _observe_awaitable

        try:
            value = handler(end, api, self._context)
        except TerminationExit:
            raise
        except SystemExit as error:
            failed(False, WorkerExit(exit_text(error)))
            return
        except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001 - reported
            failed(False, error)
            return
        if inspect.isawaitable(value):
            _observe_awaitable(
                _settled(value), asyncio.get_running_loop(), partial(failed, True)
            )


async def _settled(value: Awaitable[object]) -> None:
    """Await a hook's result; its ``sys.exit()`` is an error like any other."""
    from .generation_transport import WorkerExit, exit_text

    result: object = value
    try:
        while inspect.isawaitable(result):
            result = await result
    except TerminationExit:
        raise
    except SystemExit as error:
        raise WorkerExit(exit_text(error)) from error


def _handlers(
    stored: object, registry: Any, settings: Any
) -> list[tuple[str, Callable[..., object]]]:
    """The ``onRunEnd`` handlers of the selected extensions, in order."""
    from .agent import select_extensions
    from .generation_tasks import GENERATION_NAME
    from .task_values import identity

    wanted = identity(GENERATION_NAME)
    found = []
    for extension in select_extensions(stored, registry, settings):
        for hook in extension.hooks:
            handlers = hook.handlers
            if identity(hook.task) != wanted or type(handlers) not in (
                dict,
                MappingProxyType,
            ):
                continue
            handler = handlers.get(ON_RUN_END)  # type: ignore[attr-defined]
            if callable(handler):
                found.append((extension.name, handler))
    return found


def _scheduler(tx: AsyncTx) -> TaskScheduler | None:
    """The scheduler of the commit's Session if it runs an agent."""
    scheduler = tx._core._storage._owner._graph
    if scheduler is None or scheduler._agent is None:
        return None
    return scheduler  # type: ignore[no-any-return]


def _note(tx: AsyncTx, scheduler: TaskScheduler, cid: int, end: Tree) -> None:
    from .agent import AGENT_DOC
    from .inspection_read import peek_document
    from .scheduler_reports import when_stored

    try:
        saved = peek_document(tx._core._storage, AGENT_DOC, cid)
    except Exception:  # noqa: BLE001 - an unreadable agent faulted the run already
        return
    extensions = None if saved is None else saved["value"].get("extensions")
    note = _Note(cid, end, extensions)
    when_stored(tx, lambda: scheduler._run_ends.deliver(note))


def answered(
    tx: AsyncTx,
    cid: int,
    run: Mapping[str, Any],
    answer: int,
    last: int | None,
    cut: RunCut | None = None,
) -> None:
    """The run ends in this commit with ``answer`` (Pi ``kind: "answered"``).
    ``last`` is its newest entry: the answer, or for a round whose calls all
    asked to terminate the newest result or its handoff's reset."""
    scheduler = _scheduler(tx)
    if scheduler is not None:
        end = _answered(run, answer, last)
        if cut is not None:
            end["cut"] = cut
        _note(tx, scheduler, cid, end)


def _answered(run: Mapping[str, Any], answer: int, last: int | None) -> Tree:
    last = answer if last is None else last
    return {
        "kind": "answered",
        "reason": "answer" if last == answer else "terminate",
        "taskId": run["taskId"],
        "first": run.get("first", answer),
        "answer": answer,
        "last": last,
    }


def held_ended(
    tx: AsyncTx, cid: int, run: Mapping[str, Any], cut: RunCut | None = None
) -> None:
    """A run held for its ``afterRun`` tasks ends in this commit, as it
    answered; ``cut`` when those tasks did not finish. Its inputs settled
    with the answer in the commit that held it."""
    from .submissions import scoped_record

    scheduler = _scheduler(tx)
    if scheduler is None:
        return
    for sid in list(run["inputs"]):
        record = scoped_record(tx._core._storage, cid, sid)
        answer = None if record is None else record.to_tree().get("answer")
        if type(answer) is int:
            end = _answered(run, answer, run.get("end"))
            if cut is not None:
                end["cut"] = cut
            _note(tx, scheduler, cid, end)
            return


def unanswered(
    tx: AsyncTx,
    cid: int,
    run: Mapping[str, Any],
    reason: str,
    detail: str | None,
    last: int | None,
) -> None:
    """The run ends in this commit without an answer, as ``runFailure``
    records it. Without ``last`` the conversation's newest entry is its last."""
    scheduler = _scheduler(tx)
    if scheduler is None:
        return
    end: Tree = {"kind": "unanswered", "reason": reason, "taskId": run["taskId"]}
    if detail is not None:
        end["detail"] = detail
    if run.get("first") is not None:
        end["first"] = run["first"]
    last = _tail(tx, cid) if last is None else last
    if last is not None:
        end["last"] = last
    _note(tx, scheduler, cid, end)


def _tail(tx: AsyncTx, cid: int) -> int | None:
    """The newest entry visible from ``cid``, this commit's own included."""
    own = [
        entry.id
        for entry in tx.staged_entries()
        if entry.to_tree()["conversationId"] == cid
    ]
    if own:
        return max(own)
    query = EntryQuery({"conversationId": cid, "order": "descending"})
    page = tx._core._storage.scan_entries(query, 1)
    return page.items[0].id if page.items else None


__all__ = ["ON_RUN_END", "RunEndApi", "RunEnds"]
