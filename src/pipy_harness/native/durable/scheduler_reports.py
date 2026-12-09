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
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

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


def deliver_stored(
    scheduler: TaskScheduler, queued: list[Report], stored: bool
) -> None:
    """Deliver the reports a reservation queued once its commit ``stored``;
    drop them when it did not. Each reservation has its own queue, keyed by
    its transaction while it runs."""
    for tx in [
        tx for tx, value in scheduler._stored_reports.items() if value is queued
    ]:
        del scheduler._stored_reports[tx]
    pending = list(queued) if stored else []
    queued.clear()
    for value in pending:
        report(scheduler, value)


def interruption(
    current: Tree, state: object
) -> tuple[str, Literal["restart_limit", "interrupted"], int] | None:
    """Pi: a task that ends itself ``failed`` for crashes says so
    (``task_interrupted``): its message, reason and stored restart count."""
    if type(state) is not dict or state.get("status") != "terminal":
        return None
    outcome = state.get("outcome")
    if type(outcome) is not dict or outcome.get("status") != "failed":
        return None
    error = outcome.get("error")
    detail = error.get("detail") if type(error) is dict else None
    reason = detail.get("reason") if type(detail) is dict else None
    if reason not in ("restart_limit", "interrupted"):
        return None
    message = error.get("message") if type(error) is dict else None
    restarts = current.get("restarts", 0)
    return (
        message if type(message) is str else "",
        reason,
        restarts if type(restarts) is int else 0,
    )


def interrupted(
    scheduler: TaskScheduler,
    invocation: _Invocation,
    message: str,
    reason: Literal["restart_limit", "interrupted"],
    restarts: int,
) -> None:
    """Report a task that ended for crashes, after its ending stored."""
    report(
        scheduler,
        Report(
            "task_interrupted",
            RuntimeError(message),
            task=invocation_task(invocation),
            extension=invocation.extension,
            reason=reason,
            restarts=restarts,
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
