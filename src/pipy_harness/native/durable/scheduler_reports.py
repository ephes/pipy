"""The scheduler's reports about tasks (DE39b, Pi ``scheduler.ts`` ``#report``).

Adapted from Pi durable 1.5.0 (f9a26365568127461c47a07a37dcb42c140a3ac5)
``src/harness/scheduler.ts`` (``#aboutTask``, the runtime's ``report``, the
``task_faulted`` and ``task_interrupted`` reports), MIT Copyright (c) 2025
Mario Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

Every report goes to the Session's one sink (:mod:`.reports`). A report about
a task's own code names the extension that installed the definition the task
ran (an invocation's), or for a stored task the current definition's
installer. Reports about a stored outcome go out only after the commit that
stored it, so a host may count them (Pi: "reported once the fault is
durable"). A sink's ``CancelledError`` is dropped here too: the scheduler's
loop calls it, and a sink cannot cancel the phase that reported.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from .reports import Report, ReportFrom, ReportTask
from .task_values import identity

if TYPE_CHECKING:
    from .scheduler import TaskRuntime, TaskScheduler, _Invocation
    from .session_core import AsyncTx

Tree = dict[str, Any]


def report(scheduler: TaskScheduler, value: Report) -> None:
    """Deliver ``value`` to the Session's sink; a failing sink is dropped."""
    try:
        scheduler._session._report(value)
    except asyncio.CancelledError:  # a sink cannot cancel the reporting phase
        pass


def invocation_task(invocation: _Invocation) -> ReportTask:
    """The task an invocation runs, by the name of the definition it runs."""
    return ReportTask(
        invocation.task_id,
        invocation.execution.definition.name,
        invocation.conversation_id,
    )


def row_task(row: Tree) -> ReportTask:
    """A stored task record's report task."""
    return ReportTask(row["id"], row["kind"], row["conversationId"])


def installer(scheduler: TaskScheduler, kind: str) -> str | None:
    """The extension that installed the current definition of ``kind``."""
    with scheduler._guard:
        generation = scheduler._definition_generation
    return generation.installers.get(identity(kind))


def runtime_report(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    error: BaseException,
    from_: ReportFrom | None,
) -> None:
    """``runtime.report(error, from_=...)`` routed by its source (Pi): the
    task's own failure (``task_error``, the invocation's extension), an
    extension's (``extension_error``) or a host callback's (``host_error``)."""
    if from_ is not None and type(from_) is not ReportFrom:
        raise TypeError("report from_ takes a ReportFrom")
    if not isinstance(error, BaseException):
        raise TypeError("report takes an exception")
    task = invocation_task(invocation)
    if from_ is None:
        value = Report("task_error", error, task=task, extension=invocation.extension)
    elif from_.kind == "extension":
        value = Report("extension_error", error, task=task, extension=from_.extension)
    else:
        value = Report("host_error", error, task=task, callback=from_.callback)
    report(scheduler, value)


def extension_error(
    scheduler: TaskScheduler,
    invocation: _Invocation | None,
    error: BaseException,
    extension: str | None,
    conversation_id: int | None = None,
) -> None:
    """An extension's failure: with the task that ran it, or, outside a task,
    the conversation whose agent was resolved."""
    task = None if invocation is None else invocation_task(invocation)
    report(
        scheduler,
        Report(
            "extension_error",
            error,
            task=task,
            extension=extension,
            conversation_id=None if task is not None else conversation_id,
        ),
    )


def faulted(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    error: BaseException,
) -> None:
    """A phase that threw (or returned without progress) faulted the task."""
    report(
        scheduler,
        Report(
            "task_faulted",
            error,
            task=invocation_task(invocation),
            extension=invocation.extension,
            reason="threw",
        ),
    )


def cut_off(scheduler: TaskScheduler, tx: AsyncTx, row: Tree, message: str) -> None:
    """Queue the ``task_faulted``/``restart_limit`` report of a task the
    reservation commit ``tx`` faults; delivered once that commit stored."""
    scheduler._stored_reports[tx].append(
        Report(
            "task_faulted",
            RuntimeError(message),
            task=row_task(row),
            extension=installer(scheduler, row["kind"]),
            reason="restart_limit",
        )
    )


def stored(transactions: list[AsyncTx] | AsyncTx | None) -> bool:
    """Whether a commit that raised had stored its batch: its transaction
    has a storage receipt. A backend may acknowledge a batch and then raise;
    the Session publishes that commit before it fails, so what it ended is
    reported, and a rolled-back commit reports nothing. ``transactions`` is
    the commit's transaction, or a list holding the last attempt's."""
    if isinstance(transactions, list):
        transactions = transactions[-1] if transactions else None
    return transactions is not None and bool(transactions._core.stored)


def deliver_stored(
    scheduler: TaskScheduler, queued: list[Report], committed: bool
) -> None:
    """Deliver the reports a reservation queued for the tasks its commit
    ended: after a commit that returned, or one that raised after its
    storage receipt (:func:`stored`); a rolled-back cut-off reports nothing.
    Each reservation has its own queue, keyed by its transaction while it
    runs."""
    keys = [tx for tx, value in scheduler._stored_reports.items() if value is queued]
    for tx in keys:
        del scheduler._stored_reports[tx]
    pending = list(queued)
    queued.clear()
    if committed or any(stored(tx) for tx in keys):
        for value in pending:
            report(scheduler, value)


def fault_stored(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    fault: list[BaseException],
    committed: bool,
) -> None:
    """Report the phase or abort fault a step commit stored (Pi: "reported
    once the fault is durable"); ``committed`` also for a step commit that
    raised after its storage receipt."""
    if fault and committed:
        faulted(scheduler, invocation, fault[0])


T = TypeVar("T")

# The receipt holder of the ending commit running in this context
# (:func:`after_ending`); ``TaskScheduler._gated`` puts each commit's
# transaction there.
ENDING: ContextVar[list[AsyncTx] | None] = ContextVar(
    "pipy_durable_ending_receipt", default=None
)


async def after_ending(
    runtime: TaskRuntime,
    commit: Awaitable[T],
    message: Callable[[], str],
    reason: Callable[[], Literal["restart_limit", "interrupted"] | None],
    restarts: Callable[[], object],
) -> T:
    """Await a built-in task's ending ``commit`` and then report it as
    ``task_interrupted`` (Pi): after a commit that returned, or one that
    raised after its storage receipt (:func:`stored`): the receipt of the
    last runtime commit ``commit`` made, held for this ending alone (a
    context variable, so a concurrent commit of the task cannot replace it). ``reason`` gives ``None``
    when the commit did not end the task for crashes. ``restarts`` is the
    restart count the ending decided on, as stored (a missing or unreadable
    count reports 0). The callables are read after the commit, so a commit
    callback may fill them in."""
    holder: list[AsyncTx] = []
    token = ENDING.set(holder)
    try:
        result = await commit
    except BaseException:
        if stored(holder):
            _interrupted(runtime, message(), reason(), restarts())
        raise
    finally:
        ENDING.reset(token)
    _interrupted(runtime, message(), reason(), restarts())
    return result


def _interrupted(
    runtime: TaskRuntime,
    message: str,
    reason: Literal["restart_limit", "interrupted"] | None,
    restarts: object,
) -> None:
    if reason is None:
        return
    scheduler, invocation = runtime._scheduler, runtime._invocation
    count: int | float = 0
    if type(restarts) in (int, float) and math.isfinite(cast(float, restarts)):
        count = cast("int | float", restarts)
    report(
        scheduler,
        Report(
            "task_interrupted",
            RuntimeError(message),
            task=invocation_task(invocation),
            extension=invocation.extension,
            reason=reason,
            restarts=count,
        ),
    )


def wrapper_sink(
    scheduler: TaskScheduler, conversation_id: int
) -> Callable[[BaseException, str | None], None]:
    """The sink agent resolution gives wrapper failures (Pi ``resolveAgent``):
    an ``extension_error`` about the conversation, with no task."""

    def sink(error: BaseException, extension: str | None) -> None:
        extension_error(scheduler, None, error, extension, conversation_id)

    return sink


def phase_sink(runtime: TaskRuntime) -> Callable[[BaseException, str | None], None]:
    """The sink a phase gives its hooks and sections: an ``extension_error``
    with the running task (Pi ``hooks.each``, ``renderSections``)."""
    scheduler, invocation = runtime._scheduler, runtime._invocation

    def sink(error: BaseException, extension: str | None) -> None:
        extension_error(scheduler, invocation, error, extension)

    return sink
