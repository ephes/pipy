"""DE17 decisions for a generation with resolved retry settings, before dispatch."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Literal

from .records import SAFE_INTEGER, safe_integer, shape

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
        if type(self.enabled) is not bool:
            raise ValueError("retry enabled must be boolean")
        values = self.max_retries, self.base_delay_ms, self.max_agent_delay_ms
        if any(type(n) is not int or not 0 <= n <= SAFE_INTEGER for n in values):
            raise ValueError(
                "retry counts and milliseconds must be nonnegative safe integers"
            )

    def due_at(self, now: float, attempt: int) -> float:
        """Absolute backoff at charge time, with a one-based attempt and capped delay."""
        safe_integer(attempt)
        if not isfinite(now):
            raise ValueError("invalid generation clock")
        # Pi substitutes MAX_SAFE_INTEGER for an unsafe delay (also 0 * Infinity).
        delay = SAFE_INTEGER
        if attempt <= 1024:
            delay = min(self.base_delay_ms << (attempt - 1), SAFE_INTEGER)
        deadline = float(now) + min(delay, self.max_agent_delay_ms)
        return int(deadline) if type(now) is int else deadline


@dataclass(frozen=True, slots=True)
class AttemptDecision:
    action: Action
    at: float | None = None


def classify_attempt(
    phase: Phase,
    event: Literal[
        "resume", "cut_off", "retryable_error", "permanent_error", "overflow"
    ],
    *,
    now: float,
    attempt: int,
    policy: GenerationRetry,
    poll_at: float | None = None,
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


DEFAULT_RETRY = GenerationRetry(True, 3, 2000)


@dataclass(frozen=True, slots=True)
class GenerationAttempt:
    """Transport continuation alongside the frozen canonical request."""

    number: int = 1
    until: float | None = None
    binding: str | None = None
    handle: str | None = None

    def to_tree(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def read(cls, checkpoint: dict[str, object]) -> GenerationAttempt:
        phase = checkpoint["phase"]
        raw = checkpoint.get("execution")
        if "execution" not in checkpoint and phase == "request":
            return cls()  # Original DE07 request.
        value = shape(raw, {"number", "until", "binding", "handle"})
        number = safe_integer(value["number"])
        until = value["until"]
        if until is None:
            if phase != "request":
                raise ValueError("Missing generation deadline")
        elif (
            isinstance(until, bool)
            or not isinstance(until, (int, float))
            or not isfinite(until)
            or until < 0
        ):
            raise ValueError("Invalid generation deadline")
        binding, handle = value["binding"], value["handle"]
        if binding is not None and (not isinstance(binding, str) or not binding):
            raise ValueError("Invalid provider binding")
        if handle is not None and (
            not isinstance(handle, str)
            or not handle
            or not binding
            or phase == "request"
        ):
            raise ValueError("Invalid deferred response")
        if phase == "poll" and handle is None:
            raise ValueError("Missing deferred response")
        return cls(number, until, binding, handle)
