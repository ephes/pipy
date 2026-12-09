"""Host settings resolution (DE21b, Pi 1.5.0 ``resolveSettings``).

A host passes settings as a value or as a getter. Every read resolves the
current value: each field falls back to its built-in default, and the object
fields (``stream``, ``retry``, ``compaction``, ``progress``) merge field by
field, so a field given as ``None`` keeps its default.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .document_retention import DEFAULT_DOCUMENT_RETENTION_MS, document_retention
from .session_core import persist_within

DEFAULT_RETRY = MappingProxyType(
    {"enabled": True, "maxRetries": 3, "baseDelayMs": 2000, "maxAgentDelayMs": 60000}
)
DEFAULT_COMPACTION = MappingProxyType(
    {
        "enabled": True,
        "reserveTokens": 16384,
        "keepRecentTokens": 20000,
        "backgroundTokens": 32768,
    }
)
DEFAULT_PARTIAL_INTERVAL_MS = 100
DEFAULT_OUTPUT_INTERVAL_MS = 100
DEFAULT_CONTEXT_RETENTION_MS = 600_000
DEFAULT_RESTART_LIMIT = 5


@dataclass(frozen=True, slots=True)
class HarnessSettings:
    """What a host may set; ``None`` (or an absent mapping key) is the default."""

    extensions: tuple[Any, ...] | None = None
    stream: Mapping[str, Any] | None = None
    retry: Mapping[str, Any] | None = None
    compaction: Mapping[str, Any] | None = None
    progress: Mapping[str, Any] | None = None
    tool_execution: str | None = None
    steering_mode: str | None = None
    follow_up_mode: str | None = None
    context_retention_ms: float | None = None
    document_retention_ms: float | None = None
    after_failed_run: str | None = None
    restart_limit: float | None = None


@dataclass(frozen=True, slots=True)
class Settings:
    """Resolved host settings (Pi ``Settings``)."""

    extensions: tuple[Any, ...] | None
    stream: Mapping[str, Any]
    retry: Mapping[str, Any]
    compaction: Mapping[str, Any]
    progress: Mapping[str, Any]
    tool_execution: str = "parallel"
    steering_mode: str = "one-at-a-time"
    follow_up_mode: str = "one-at-a-time"
    context_retention_ms: float = DEFAULT_CONTEXT_RETENTION_MS
    document_retention_ms: float = DEFAULT_DOCUMENT_RETENTION_MS
    after_failed_run: str = "keep"
    restart_limit: float = DEFAULT_RESTART_LIMIT


SettingsSource = HarnessSettings | Callable[[], HarnessSettings | None] | None


def _merge(defaults: Mapping[str, Any], given: Mapping[str, Any] | None) -> Any:
    merged = dict(defaults)
    for key, value in (given or {}).items():
        if value is not None:
            merged[key] = value
    return MappingProxyType(merged)


def _restart_limit(limit: object) -> float:
    """Pi ``restartLimit``: 1 or more, rounded down (``inf``: no limit)."""
    if type(limit) in (int, float) and limit >= 1:  # type: ignore[operator]
        return math.inf if limit == math.inf else math.floor(limit)  # type: ignore[call-overload]
    return DEFAULT_RESTART_LIMIT


def resolve_settings(settings: HarnessSettings | None) -> Settings:
    """Every field over its built-in default, object fields merged."""

    given = settings if settings is not None else HarnessSettings()
    if type(given) is not HarnessSettings:
        raise TypeError("Host settings must be HarnessSettings")
    progress = given.progress or {}
    return Settings(
        extensions=given.extensions,
        stream=MappingProxyType(dict(given.stream or {})),
        retry=_merge(DEFAULT_RETRY, given.retry),
        compaction=_merge(DEFAULT_COMPACTION, given.compaction),
        progress=MappingProxyType(
            {
                "partialIntervalMs": progress.get("partialIntervalMs")
                if progress.get("partialIntervalMs") is not None
                else DEFAULT_PARTIAL_INTERVAL_MS,
                "outputIntervalMs": progress.get("outputIntervalMs")
                if progress.get("outputIntervalMs") is not None
                else DEFAULT_OUTPUT_INTERVAL_MS,
                "persistWithinMs": persist_within(progress.get("persistWithinMs")),
            }
        ),
        tool_execution=given.tool_execution or "parallel",
        steering_mode=given.steering_mode or "one-at-a-time",
        follow_up_mode=given.follow_up_mode or "one-at-a-time",
        context_retention_ms=given.context_retention_ms
        if given.context_retention_ms is not None
        else DEFAULT_CONTEXT_RETENTION_MS,
        document_retention_ms=document_retention(given.document_retention_ms),
        after_failed_run=given.after_failed_run or "keep",
        restart_limit=_restart_limit(given.restart_limit),
    )


def current_settings(source: SettingsSource) -> Callable[[], Settings]:
    """A getter resolving the host's current settings at every call (Pi
    ``currentSettings``): a value or ``None`` is returned at every call, a
    getter is called each time."""

    if callable(source):
        getter = source
        return lambda: resolve_settings(getter())
    fixed = resolve_settings(source)
    return lambda: fixed


def reported_settings(source: SettingsSource) -> Callable[[Any], Settings]:
    """:func:`current_settings` read for a task: a getter that raises is
    reported through ``runtime`` (``host_error``, ``settings``) and raises
    on, as the phase that read it faults."""

    if not callable(source):
        fixed = resolve_settings(source)
        return lambda runtime: fixed
    getter = source

    def read(runtime: Any) -> Settings:
        try:
            value = getter()
        except Exception as error:
            from .reports import ReportFrom

            runtime.report(error, ReportFrom("host", callback="settings"))
            raise
        return resolve_settings(value)

    return read
