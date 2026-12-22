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
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal, cast

from .reports import Report, ReportFrom, ReportTask
from .task_values import identity

if TYPE_CHECKING:
    from .scheduler import TaskRuntime, TaskScheduler, _Invocation
    from .session_core import AsyncTx

Tree = dict[str, Any]


def report(
    scheduler: TaskScheduler, value: Report, invocation: _Invocation | None = None
) -> None:
    """Deliver ``value`` to the Session's sink; a failing sink is dropped.
    A report about ``invocation`` is an event of its running phase span
    (Pi: the report's context), with its extension resolved (DE39d)."""
    ctx = None if invocation is None else invocation.telemetry
    label = None if ctx is None else extension_label(scheduler, value)
    try:
        scheduler._session._report(value, ctx, label)
    except asyncio.CancelledError:  # a sink cannot cancel the reporting phase
        pass


def extension_label(scheduler: TaskScheduler, value: Report) -> str | None:
    """Decision 10: a report's extension in telemetry is an extension this
    process loaded (its agent registry, or a definition's installer), else
    ``unresolved``."""
    name = value.extension
    if name is None:
        return None
    with scheduler._guard:
        installers = scheduler._definition_generation.installers
    if name in installers.values():
        return name
    agent = scheduler._agent
    found = None if agent is None else agent.registry.snapshot().extension(name)
    return "unresolved" if found is None else found.name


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
    report(scheduler, value, invocation)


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
        invocation,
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
        invocation,
    )


def when_stored(tx: Any, callback: Callable[[], None]) -> None:
    """Run ``callback`` once the commit of ``tx`` (an ``AsyncTx`` or a task's
    ``TaskTx``) is durable: after its settlement, if its batch has a storage
    receipt, also when the commit then raised or its waiter was cancelled
    (``_TxCore.on_stored``). A rolled-back commit runs nothing. Pi: a fault
    or an ending is "reported once it is durable"."""
    core = getattr(tx, "_tx", tx)._core
    core.on_stored(callback)


def cut_off(scheduler: TaskScheduler, tx: AsyncTx, row: Tree, message: str) -> None:
    """The ``task_faulted``/``restart_limit`` report of a task the reservation
    commit ``tx`` faults, once that commit stored."""
    value = Report(
        "task_faulted",
        RuntimeError(message),
        task=row_task(row),
        extension=installer(scheduler, row["kind"]),
        reason="restart_limit",
    )
    when_stored(tx, lambda: report(scheduler, value))


def interrupted(
    tx: Any,
    runtime: TaskRuntime,
    message: str,
    reason: Literal["restart_limit", "interrupted"],
    restarts: object,
) -> None:
    """Report a built-in task that its commit ``tx`` ends for crashes (Pi
    ``task_interrupted``), once that commit stored. Called from the ending's
    own commit callback, so only that commit's receipt counts. ``restarts``
    is the restart count the ending decided on, as stored (a missing or
    unreadable count reports 0)."""
    scheduler, invocation = runtime._scheduler, runtime._invocation
    count: int | float = 0
    if type(restarts) in (int, float) and math.isfinite(cast(float, restarts)):
        count = cast("int | float", restarts)
    value = Report(
        "task_interrupted",
        RuntimeError(message),
        task=invocation_task(invocation),
        extension=invocation.extension,
        reason=reason,
        restarts=count,
    )
    when_stored(tx, lambda: report(scheduler, value, invocation))


class AutomaticCompactionFailed(RuntimeError):
    """An automatic compaction failed, or none starts after repeated
    failures. Its text is fixed but for the counts (:func:`compaction_notice`),
    so a report line shows it as it is."""


def compaction_notice(failures: int) -> str:
    """What a user reads after ``failures`` automatic compactions failed in a
    row."""
    from .compaction_task import AUTOMATIC_FAILURES

    if failures < AUTOMATIC_FAILURES:
        return (
            f"Automatic compaction failed ({failures} of {AUTOMATIC_FAILURES} "
            "attempts in a row); the session continues with its full history."
        )
    return (
        f"Automatic compaction failed {failures} times in a row and is paused for "
        "this session, whose history is kept. Run /compact in the terminal (RPC: "
        "compact) to summarize it; that also turns automatic compaction on again."
    )


def compaction_paused(runtime: TaskRuntime) -> None:
    """Report that an overflowing request started no compaction because
    automatic compaction is paused."""
    from .compaction_task import AUTOMATIC_FAILURES

    invocation = runtime._invocation
    error = AutomaticCompactionFailed(compaction_notice(AUTOMATIC_FAILURES))
    value = Report("task_error", error, task=invocation_task(invocation))
    report(runtime._scheduler, value, invocation)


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
