"""DE39f: the product hosts' report line (decision 8).

The headless and TUI hosts give the Session an ``on_report`` that writes one
content-free line per report to the notice sink they already have: the
report's kind, reason and callback (Pi's fixed vocabulary), the task's ID
and kind and the extension, each label resolved under decision 10's rule.
A task kind is shown when it names a built-in task or a task of the host's
registry, an extension when the registry has it installed (a
``ReportFrom`` extension is caller-supplied and checked the same way), each
in its registered spelling; anything else is ``unresolved``. Nothing comes
from the exception: no message (it may quote prompts, tool output or
paths) and no class name (a class can be created with any name).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .registry import BUILTIN_TASK_NAMES, Registry
from .reports import Report
from .task_values import identity

UNRESOLVED = "unresolved"
_BUILTINS = {identity(name): name for name in BUILTIN_TASK_NAMES}


def _task_kind(kind: str, registry: Registry[Any] | None) -> str:
    key = identity(kind)
    if key in _BUILTINS:
        return _BUILTINS[key]
    if registry is not None:
        snapshot = registry.snapshot()
        for name in snapshot.task_names():
            if identity(name) == key:
                return name
    return UNRESOLVED


def _extension(name: str, registry: Registry[Any] | None) -> str:
    if registry is None:
        return UNRESOLVED
    found = registry.snapshot().extension(name)
    return UNRESOLVED if found is None else found.name


def report_line(report: Report, registry: Registry[Any] | None = None) -> str:
    """One report as ``Durable report: <kind> key=value ...``."""
    parts = [f"Durable report: {report.kind}"]
    if report.reason is not None:
        parts.append(f"reason={report.reason}")
    if report.task is not None:
        parts.append(f"task={report.task.id}")
        parts.append(f"kind={_task_kind(report.task.kind, registry)}")
    if report.extension is not None:
        parts.append(f"extension={_extension(report.extension, registry)}")
    if report.callback is not None:
        parts.append(f"callback={report.callback}")
    return " ".join(parts)


def report_sink(
    write: Callable[[str], None], registry: Registry[Any] | None = None
) -> Callable[[Report], None]:
    """An ``on_report`` writing each report's line to ``write``."""

    def on_report(report: Report) -> None:
        write(report_line(report, registry))

    return on_report
