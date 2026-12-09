"""Tagged host reports and one sink (DE39b).

Adapted from Pi durable 1.5.0 (f9a26365568127461c47a07a37dcb42c140a3ac5)
``src/types.ts`` (``Report``, ``ReportInfo``, ``ReportTask``,
``HostCallback``, ``ReportFrom``) and ``src/harness/harness.ts``
(``safeReport``, ``safeNow``), MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A :class:`Report` is one failure that does not fail its caller (or the
Session's own failure, once), tagged by ``kind``; ``error`` is the original
exception. The Session holds the one sink (``Session(on_report=...)``); the
scheduler, agent resolution, hooks, sections and host callbacks report
through it. Python spelling: Pi's fields in snake_case, with ``None`` for an
absent optional field; the kinds, reasons and callbacks are Pi's strings
(``setTimer`` and ``onWake`` keep Pi's spelling). A ``Report`` checks its
fields against its kind when built, so a site cannot emit a shape Pi's union
does not have.

:func:`safe_report` delivers one report: a sink's ``Exception`` is dropped
(reports also come from inside commits and publication); a process-control
``BaseException`` propagates, as the Session documents. The telemetry counter
and the report event join it in DE39c. :func:`safe_now` is Pi's ``safeNow``:
a raising host clock is reported once (``host_error``, ``now``) and wall
time serves.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, cast

__all__ = [
    "HOST_CALLBACKS",
    "REPORT_KINDS",
    "HostCallback",
    "OnReport",
    "Report",
    "ReportFrom",
    "ReportKind",
    "ReportTask",
    "safe_now",
    "safe_report",
]

ReportKind = Literal[
    "storage_failed",
    "task_faulted",
    "task_interrupted",
    "migration_failed",
    "task_outdated",
    "task_error",
    "extension_error",
    "host_error",
    "listener_error",
]
HostCallback = Literal[
    "now", "settings", "registry", "env", "models", "setTimer", "onWake", "telemetry"
]

REPORT_KINDS: Final = (
    "storage_failed",
    "task_faulted",
    "task_interrupted",
    "migration_failed",
    "task_outdated",
    "task_error",
    "extension_error",
    "host_error",
    "listener_error",
)
HOST_CALLBACKS: Final = (
    "now",
    "settings",
    "registry",
    "env",
    "models",
    "setTimer",
    "onWake",
    "telemetry",
)

# Per kind: the fields it may carry (beyond kind and error), the ones it
# must carry, and its reasons (Pi ``ReportInfo``).
_FIELDS: Final[Mapping[str, tuple[frozenset[str], frozenset[str], tuple[str, ...]]]] = {
    "storage_failed": (frozenset(), frozenset(), ()),
    "task_faulted": (
        frozenset({"task", "extension", "reason"}),
        frozenset({"task", "reason"}),
        ("threw", "restart_limit"),
    ),
    "task_interrupted": (
        frozenset({"task", "extension", "reason", "restarts"}),
        frozenset({"task", "reason", "restarts"}),
        ("restart_limit", "interrupted"),
    ),
    "migration_failed": (
        frozenset({"task", "extension"}),
        frozenset({"task"}),
        (),
    ),
    "task_outdated": (
        frozenset({"task", "extension", "reason"}),
        frozenset({"task", "reason"}),
        ("missing_task", "task_too_old", "migration_failed"),
    ),
    "task_error": (frozenset({"task", "extension"}), frozenset({"task"}), ()),
    "extension_error": (
        frozenset({"task", "extension", "conversation_id"}),
        frozenset(),
        (),
    ),
    "host_error": (
        frozenset({"callback", "task"}),
        frozenset({"callback"}),
        (),
    ),
    "listener_error": (frozenset(), frozenset(), ()),
}


def _id(value: object) -> bool:
    return type(value) is int and value >= 0


def _count(value: object) -> bool:
    """A stored restart count: any finite number a task record holds."""
    return type(value) in (int, float) and math.isfinite(cast(float, value))


@dataclass(frozen=True, slots=True)
class ReportTask:
    """The task a report is about: its ID, registered kind and conversation."""

    id: int
    kind: str
    conversation_id: int

    def __post_init__(self) -> None:
        if not (_id(self.id) and type(self.kind) is str and _id(self.conversation_id)):
            raise TypeError("ReportTask takes a task ID, kind and conversation ID")


@dataclass(frozen=True, slots=True)
class Report:
    """One report to the Session's ``on_report`` (Pi ``Report``).

    ``extension``, where present, names the extension whose code failed; for a
    task's own code, the one that installed the definition the task ran.
    """

    kind: ReportKind
    error: BaseException
    task: ReportTask | None = None
    extension: str | None = None
    reason: str | None = None
    restarts: int | float | None = None
    callback: HostCallback | None = None
    conversation_id: int | None = None

    def __post_init__(self) -> None:
        shape = _FIELDS.get(self.kind) if type(self.kind) is str else None
        if shape is None:
            raise ValueError(f"Unknown report kind {self.kind!r}")
        allowed, required, reasons = shape
        given = {
            name
            for name in (
                "task",
                "extension",
                "reason",
                "restarts",
                "callback",
                "conversation_id",
            )
            if getattr(self, name) is not None
        }
        if not given <= allowed or not required <= given:
            raise TypeError(f"A {self.kind} report has the wrong fields")
        if not isinstance(self.error, BaseException):
            raise TypeError("A report's error is an exception")
        if self.task is not None and type(self.task) is not ReportTask:
            raise TypeError("A report's task is a ReportTask")
        if self.extension is not None and type(self.extension) is not str:
            raise TypeError("A report's extension is a string")
        if self.reason is not None and self.reason not in reasons:
            raise ValueError(f"Unknown {self.kind} reason {self.reason!r}")
        if self.restarts is not None and not _count(self.restarts):
            raise TypeError("A report's restarts is a stored restart count")
        if self.callback is not None and self.callback not in HOST_CALLBACKS:
            raise ValueError(f"Unknown host callback {self.callback!r}")
        if self.conversation_id is not None and not _id(self.conversation_id):
            raise TypeError("A report's conversation_id is a conversation ID")


@dataclass(frozen=True, slots=True)
class ReportFrom:
    """Whose code a task's ``runtime.report()`` is about, tagged by ``kind``
    (Pi ``ReportFrom``, U36): an extension's (``extension`` its name, when
    known) or a host callback's (``callback``)."""

    kind: Literal["extension", "host"]
    extension: str | None = None
    callback: HostCallback | None = None

    def __post_init__(self) -> None:
        if self.kind == "extension":
            if self.callback is not None or (
                self.extension is not None and type(self.extension) is not str
            ):
                raise TypeError("An extension ReportFrom takes an extension name")
        elif self.kind == "host":
            if self.extension is not None or self.callback not in HOST_CALLBACKS:
                raise TypeError("A host ReportFrom takes a host callback")
        else:
            raise ValueError(f"Unknown ReportFrom kind {self.kind!r}")


OnReport = Callable[[Report], None]


def safe_report(sink: OnReport | None, report: Report) -> None:
    """Deliver ``report`` to ``sink``; a sink's ``Exception`` is dropped."""
    if sink is None:
        return
    try:
        sink(report)
    except Exception:  # noqa: BLE001 - reports never fail what ran them (Pi safeReport)
        pass


def _wall_ms() -> float:
    return time.time() * 1000


def safe_now(now: Callable[[], float], report: OnReport) -> Callable[[], float]:
    """The host clock, falling back to wall time when it raises; the first
    raise is reported (``host_error``, ``now``), later ones are not."""
    reported = False

    def read() -> float:
        nonlocal reported
        try:
            return now()
        except Exception as error:  # noqa: BLE001 - a broken clock must not stop commits
            # Set first: a sink that reads the clock again must not report again.
            if not reported:
                reported = True
                report(Report("host_error", error, callback="now"))
            return _wall_ms()

    return read


def report_listener(sink: OnReport | None, error: BaseException) -> None:
    """Deliver a ``listener_error`` report of ``error``."""
    safe_report(sink, Report("listener_error", error))


def future_outcome(
    on_error: Callable[[BaseException], None], future: asyncio.Future[Any]
) -> None:
    """A listener's settled Future: its exception goes to ``on_error``."""
    if future.cancelled():
        return
    error = future.exception()
    if error is not None:
        on_error(error)
