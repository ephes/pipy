"""DE17 decisions for a generation with resolved retry settings, before dispatch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .records import SAFE_INTEGER, safe_integer

Phase = Literal["request", "poll"]
Action = Literal[
    "request",
    "poll",
    "retry_request",
    "retry_poll",
    "sleep",
    "interrupted",
    "failed",
    "overflow",
]


@dataclass(frozen=True, slots=True)
class GenerationRetry:
    enabled: bool
    max_retries: int
    base_delay_ms: int
    max_agent_delay_ms: int = 60_000

    def __post_init__(self) -> None:
        values = self.max_retries, self.base_delay_ms, self.max_agent_delay_ms
        if any(type(n) is not int or not 0 <= n <= SAFE_INTEGER for n in values):
            raise ValueError(
                "retry counts and milliseconds must be nonnegative safe integers"
            )

    def due_at(self, now: int, attempt: int) -> int:
        """Absolute backoff at charge time, with a one-based attempt and capped delay."""
        safe_integer(attempt)
        safe_integer(now, positive=False)
        # Pi substitutes MAX_SAFE_INTEGER for an unsafe delay (also 0 * Infinity).
        delay = SAFE_INTEGER
        if attempt <= 1024:
            delay = min(self.base_delay_ms << (attempt - 1), SAFE_INTEGER)
        return int(float(now) + min(delay, self.max_agent_delay_ms))


@dataclass(frozen=True, slots=True)
class AttemptDecision:
    action: Action
    at: int | None = None


def classify_attempt(
    phase: Phase,
    event: Literal[
        "resume", "cut_off", "retryable_error", "permanent_error", "overflow"
    ],
    *,
    now: int,
    attempt: int,
    policy: GenerationRetry,
    poll_at: int | None = None,
) -> AttemptDecision:
    """Classify request/poll after the existing restart-limit guard has admitted it.

    A cutoff is a persisted restart of an in-flight call. A clean close leaves
    a pending call to resume. Only a cutoff inside a poll retains its handle
    for a retry. An ordinary retryable model error starts a fresh request.
    """
    safe_integer(attempt)
    if event == "resume":
        if phase == "poll" and poll_at is not None and poll_at > now:
            return AttemptDecision("sleep", poll_at)
        return AttemptDecision(phase)
    if event == "overflow":
        return AttemptDecision("overflow")
    if event == "permanent_error":
        return AttemptDecision("failed")
    if not policy.enabled or attempt > policy.max_retries:
        return AttemptDecision("interrupted" if event == "cut_off" else "failed")
    retry_poll = phase == "poll" and event == "cut_off"
    return AttemptDecision(
        "retry_poll" if retry_poll else "retry_request", policy.due_at(now, attempt)
    )
