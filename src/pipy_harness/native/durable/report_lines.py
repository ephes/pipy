"""DE39f: the product hosts' report line (decision 8).

The headless and TUI hosts give the Session an ``on_report`` that writes one
content-free line per report to the notice sink they already have: the
report's kind, reason and callback (Pi's fixed vocabulary), the task's ID
and kind and the extension, each label resolved under decision 10's rule.
A task kind is shown when it names a built-in task or a task of the host's
registry, an extension when the registry has it installed (a
``ReportFrom`` extension is caller-supplied and checked the same way), each
in its registered spelling with every character that is not printable or
is a space escaped (``\\uXXXX``), so one report is one line of
space-separated fields; anything else, and a kind, reason or callback
outside Pi's fixed vocabulary, is ``unresolved``. Nothing comes
from the exception: no message (it may quote prompts, tool output or
paths) and no class name (a class can be created with any name).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from .bash_guard import BackgroundBashJob
from .registry import BUILTIN_TASK_NAMES, Registry
from .reports import HOST_CALLBACKS, REPORT_KINDS, Report
from .scheduler_reports import AutomaticCompactionFailed
from .task_values import identity

UNRESOLVED = "unresolved"
_BUILTINS = {identity(name): name for name in BUILTIN_TASK_NAMES}
_REASONS = frozenset(
    {"threw", "restart_limit", "interrupted", "missing_task", "task_too_old"}
    | {"migration_failed"}
)


def _fixed(value: object, vocabulary: Iterable[str]) -> str:
    """A value of a fixed vocabulary in its own spelling, else
    ``unresolved`` (a ``str`` subclass may compare equal and format as any
    text)."""
    return value if type(value) is str and value in vocabulary else UNRESOLVED


def _shown(name: str) -> str:
    """A registered name as one token: anything but a printable, non-space
    character is escaped, so a name cannot add a line or a field."""
    return "".join(
        char if char.isprintable() and not char.isspace() else f"\\u{ord(char):04x}"
        for char in str.__str__(name)
    )


def _task_kind(kind: object, registry: Registry[Any] | None) -> str:
    if type(kind) is not str:
        return UNRESOLVED
    key = identity(kind)
    if key in _BUILTINS:
        return _BUILTINS[key]
    if registry is not None:
        snapshot = registry.snapshot()
        for name in snapshot.task_names():
            if identity(name) == key:
                return _shown(name)
    return UNRESOLVED


def _extension(name: object, registry: Registry[Any] | None) -> str:
    if registry is None or type(name) is not str:
        return UNRESOLVED
    found = registry.snapshot().extension(name)
    return UNRESOLVED if found is None else _shown(found.name)


def report_line(report: Report, registry: Registry[Any] | None = None) -> str:
    """One report as ``Durable report: <kind> key=value ...``; a failed
    automatic compaction and a surviving background job in their own fixed
    words."""
    if type(report.error) in (AutomaticCompactionFailed, BackgroundBashJob):
        return str(report.error)
    parts = [f"Durable report: {_fixed(report.kind, REPORT_KINDS)}"]
    if report.reason is not None:
        parts.append(f"reason={_fixed(report.reason, _REASONS)}")
    if report.task is not None:
        task_id = report.task.id
        parts.append(
            f"task={int.__repr__(task_id) if type(task_id) is int else UNRESOLVED}"
        )
        parts.append(f"kind={_task_kind(report.task.kind, registry)}")
    if report.extension is not None:
        parts.append(f"extension={_extension(report.extension, registry)}")
    if report.callback is not None:
        parts.append(f"callback={_fixed(report.callback, HOST_CALLBACKS)}")
    return " ".join(parts)


def report_sink(
    write: Callable[[str], None], registry: Registry[Any] | None = None
) -> Callable[[Report], None]:
    """An ``on_report`` writing each report's line to ``write``."""

    def on_report(report: Report) -> None:
        write(report_line(report, registry))

    return on_report
