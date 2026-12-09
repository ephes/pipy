"""Immediate and deferred Session commit persistence options."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ImmediatePersistence:
    """Store the commit before it resolves (Pi ``{ kind: "immediate" }``)."""


@dataclass(frozen=True, slots=True)
class DeferredPersistence:
    """Hold a progress-only commit in memory (Pi ``{ kind: "deferred" }``).

    ``within_ms`` bounds how long it may stay unstored; ``None`` takes the
    Session's ``persist_within_ms`` and ``math.inf`` waits for a reading or
    writing commit, unload or close.
    """

    within_ms: float | None = None


CommitPersistence = ImmediatePersistence | DeferredPersistence
IMMEDIATE = ImmediatePersistence()
DEFERRED = DeferredPersistence()
# Pi ``settings.progress.persistWithinMs``.
DEFAULT_PERSIST_WITHIN_MS = 1_000.0


def persist_within(ms: object) -> float:
    """A window as given when it is milliseconds, 0 or more; else the default."""
    if type(ms) is int or type(ms) is float:
        value = float(ms)
        if not math.isnan(value) and value >= 0:
            return value
    return DEFAULT_PERSIST_WITHIN_MS


class _HoldTimer:
    """The armed store of held documents; ``fired`` once its job is queued."""

    __slots__ = ("at", "disarm", "fired")

    def __init__(self, at: float) -> None:
        self.at = at
        self.fired = False
        self.disarm: Callable[[], None] = lambda: None


def deferral(persistence: object, default: float) -> float | None:
    """The window of a deferred commit, ``None`` for an immediate one."""
    if persistence is None or type(persistence) is ImmediatePersistence:
        return None
    if type(persistence) is not DeferredPersistence:
        raise TypeError("Expected a CommitPersistence")
    ms: object = persistence.within_ms
    if ms is None:
        return default
    if type(ms) is int or type(ms) is float:
        value = float(ms)
        if not math.isnan(value) and value >= 0:
            return value
    raise TypeError(
        "DeferredPersistence.within_ms must be a number of milliseconds, 0 or more"
    )
