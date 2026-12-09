"""Route a test Session's reports to the sinks the running test listens with.

DE39b: the Session holds the one report sink (``Session(on_report=...)``);
an ``AgentSource`` has none. Tests whose fixtures build the Session before
the test knows its sink pass ``on_report=route`` and ``listen`` with the
``(error, extension)`` callable they gave ``AgentSource(report=...)`` before.
A module that imports ``report_routes_reset`` clears the sinks per test.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

SINKS: list[Callable[[Any], None]] = []

# The kinds the agent source's sink received before DE39b: extension code
# (hooks, wrappers, sections, structured output) and host callbacks (env).
AGENT_KINDS = ("extension_error", "host_error")


def route(report: Any) -> None:
    for sink in list(SINKS):
        sink(report)


def listen(
    pair: Callable[[BaseException, str | None], object],
    kinds: tuple[str, ...] = AGENT_KINDS,
) -> None:
    """Forward reports of ``kinds`` as ``pair(error, extension)``."""

    def sink(report: Any) -> None:
        if report.kind in kinds:
            pair(report.error, report.extension)

    SINKS.append(sink)


@pytest.fixture(autouse=True)
def report_routes_reset() -> Any:
    SINKS.clear()
    yield
    SINKS.clear()
