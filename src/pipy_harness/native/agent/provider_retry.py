"""Pure policy and evidence checks for caller-managed provider attempts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from math import isfinite
from typing import Any

from pipy_harness.native.models import ProviderResult
from pipy_harness.status import HarnessStatus


@dataclass(frozen=True, slots=True)
class ProviderManagedRetryPolicy:
    """Validated request-local bounds for canonical provider reissue."""

    max_attempts: int
    initial_delay_seconds: float
    max_delay_seconds: float
    multiplier: float = 2.0
    jitter_seconds: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.max_attempts, bool) or not isinstance(
            self.max_attempts, int
        ):
            raise TypeError("max_attempts must be an int")
        if not 1 <= self.max_attempts <= 10:
            raise ValueError("max_attempts must be between 1 and 10")
        _validate_finite_numbers(self)
        if self.initial_delay_seconds < 0:
            raise ValueError("initial_delay_seconds must be nonnegative")
        if self.max_delay_seconds < self.initial_delay_seconds:
            raise ValueError("max_delay_seconds must be at least initial_delay_seconds")
        if self.max_delay_seconds > 120:
            raise ValueError("max_delay_seconds must be at most 120")
        if self.multiplier < 1:
            raise ValueError("multiplier must be at least 1")
        if self.multiplier > 10:
            raise ValueError("multiplier must be at most 10")
        if self.jitter_seconds < 0:
            raise ValueError("jitter_seconds must be nonnegative")
        if self.jitter_seconds > 5:
            raise ValueError("jitter_seconds must be at most 5")

    def delay_seconds(
        self, retry_ordinal: int, result: ProviderResult, jitter: float
    ) -> float:
        """Choose one finite bounded exponential/jitter/server delay."""

        if isinstance(retry_ordinal, bool) or not isinstance(retry_ordinal, int):
            raise TypeError("retry_ordinal must be an int")
        if retry_ordinal < 1:
            raise ValueError("retry_ordinal must be positive")
        if isinstance(jitter, bool) or not isinstance(jitter, int | float):
            raise TypeError("jitter must be a number")
        if not isfinite(jitter):
            raise ValueError("jitter must be finite")
        bounded_jitter = min(1.0, max(0.0, float(jitter)))
        base = min(
            self.max_delay_seconds,
            self.initial_delay_seconds * self.multiplier ** (retry_ordinal - 1),
        )
        chosen = base + bounded_jitter * self.jitter_seconds
        metadata = result.metadata
        server: Any = (
            metadata.get("retry_after_seconds") if isinstance(metadata, dict) else None
        )
        if (
            isinstance(server, int | float)
            and not isinstance(server, bool)
            and isfinite(server)
            and server >= 0
        ):
            chosen = max(chosen, float(server))
        return min(self.max_delay_seconds, chosen)


def _validate_finite_numbers(policy: ProviderManagedRetryPolicy) -> None:
    for name in (
        "initial_delay_seconds",
        "max_delay_seconds",
        "multiplier",
        "jitter_seconds",
    ):
        value = getattr(policy, name)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TypeError(f"{name} must be a number")
        if not isfinite(value):
            raise ValueError(f"{name} must be finite")


# Pi ``ai/src/utils/retry.ts`` at 1.12.0 (``145f6b3a``), copied verbatim but
# for one bounded gap: quota and billing exhaustion is never retried, and the retryable
# pattern covers provider load, HTTP status, transport, stream-ending, and
# explicit retry-guidance failures; ``re`` reads them as JavaScript does.
_NON_RETRYABLE_PROVIDER_LIMIT_ERROR_PATTERN = re.compile(
    "|".join(
        (
            "GoUsageLimitError",
            "FreeUsageLimitError",
            "Monthly usage limit reached",
            "available balance",
            "insufficient_quota",
            "out of budget",
            "quota exceeded",
            "billing",
            # Sign in with ChatGPT: the subscription's shared usage limit,
            # which resets after hours rather than seconds.
            "subscription_sharing_usage_limit_exceeded",
            # Sign in with ChatGPT on a Business plan: the admin's limit.
            "subscription_sharing_workplace_individual_usage_limit_exceeded",
            # Zhipu/Z.ai usage-limit code 1308, sent as HTTP 429 (U61).
            '"code"\\s*:\\s*"?1308(?![0-9])',
            # Google AI Ultra: the plan's monthly allowance, and a model the
            # plan does not include. Pi's gap is unbounded; an echoed body
            # that repeats the start would then take quadratic time.
            "reached (?:your monthly|today's) .{0,1000}?(?:allowance|limit)",
            "Monthly Google AI Ultra allowance reached",
            "is not available on the Google AI Ultra plan",
        )
    ),
    re.IGNORECASE,
)
_RETRYABLE_PROVIDER_ERROR_PATTERN = re.compile(
    "|".join(
        (
            "overloaded",
            "server_busy",
            "servers are currently busy",
            "currently experiencing high demand",
            "model is at capacity",
            "admission ceiling",
            "rate.?limit",
            "too many requests",
            "^throttling error:",
            "rate increased too quickly",
            # A status code is not part of a longer word or number.
            "(?<![a-z0-9])(?:429|500|502|503|504|520|524|525)(?![a-z0-9])",
            "service.?(?:is.?)?(?:temporarily.?)?unavailable",
            # "temporarily" is required: a plain "provider unavailable" is
            # often a lasting routing error.
            "provider.?(?:is.?)?temporarily.?unavailable",
            "server.?error",
            "internal.?error",
            "provider.?returned.?(?:an.?)?error",
            # Anthropic's internal error, also as an event without a status.
            '"type"\\s*:\\s*"api_error"',
            "exceeded request buffer limit while retrying upstream",
            "unable to forward upstream",
            "upstream.?request.?failed",
            "upstream_stream_read_error",
            "stream was interrupted",
            "http/?2 stream failed",
            "upstream.?sse.?stream.?failed",
            "network.?error",
            "connection.?error",
            "connection.?refused",
            "connection.?lost",
            "connection.?closed",
            "other side closed",
            "fetch failed",
            "request to \\S+ failed, reason:",
            "getaddrinfo",
            "(?<![a-z0-9_])(?:ECONNRESET|ECONNABORTED|ECONNREFUSED|ETIMEDOUT|EPIPE)"
            "(?![a-z0-9_])",
            "connection reset by peer",
            "ENOTFOUND",
            "EAI_AGAIN",
            "upstream.?connect",
            "reset before headers",
            "socket hang up",
            "socket connection was closed",
            "timed? out",
            "timeout",
            "terminated",
            # Claude 5.6 and later: output that never matched a strict schema.
            "schema_enforcement_failed",
            "websocket.?closed",
            "websocket.?error",
            # Codex' 60-minute WebSocket lifetime; a retry opens a new one.
            "websocket.?connection.?limit.?reached",
            "ended without",
            "stream ended before message_stop",
            "stream ended before a terminal response event",
            "http2 request did not get a response",
            "provider finish_reason: error",
            "provider stopped with: error",
            "provider stopped with: malformed_response",
            "returned an empty response",
            "stopped before completing the response",
            "stream disconnected before completion",
            "cut short after the reply had begun",
            "ended the response before it was complete",
            "connection to the provider was reset",
            "reported a failure while generating the response",
            "pending stream has been canceled",
            "retry delay",
            "you can retry your request",
            "try your request again",
            "please retry your request",
            "repeat the request later",
            "ResourceExhausted",
            # Sign in with ChatGPT: usage or user data temporarily unavailable.
            "subscription_sharing_usage_unavailable",
            "subscription_sharing_user_unavailable",
        )
    ),
    re.IGNORECASE,
)


# Pi ``ai/src/utils/overflow.ts`` at 1.12.0, error-message case, copied
# verbatim. Pi's ``_isRetryableError`` vetoes context overflow before the
# retry patterns. JavaScript's word class is ASCII, hence the explicit class
# in the 413 pattern.
_OVERFLOW_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"prompt (?:is )?too long",
        r"prompt exceeds max length",
        r"(?<![a-z0-9_])request_too_large(?![a-z0-9_])",
        r"decoded body exceeds \d+ bytes",
        r"input is too long for requested model",
        r"exceeds the context window",
        r"exceeds (?:the )?(?:model'?s )?maximum context length"
        r"(?: of [\d,]+ tokens?|\s*\([\d,]+\))",
        # LiteLLM's pre-call ContextWindowExceededError (U61).
        r"context window exceeded",
        # Pi's ``input token count.*exceeds the maximum`` is
        # ``_input_token_count_overflow`` below: a scan without backtracking.
        r"maximum prompt length is \d+",
        r"reduce the length of the messages",
        r"maximum context length is \d+ tokens",
        r"exceeds (?:the )?maximum allowed input length of [\d,]+ tokens?",
        r"input \(\d+ tokens\) is longer than the model'?s context length"
        r" \(\d+ tokens\)",
        r"exceeds the limit of \d+",
        r"exceeds the available context size",
        r"greater than the context length",
        r"context window exceeds limit",
        r"exceeded model token limit",
        r"too large for model with \d+ maximum context length",
        r"prompt has [\d,]+ tokens?, but the configured context size is"
        r" [\d,]+ tokens?",
        r"model_context_window_exceeded",
        r"prompt too long; exceeded (?:max )?context length",
        r"range of input length should be",
        r"context[_ ]length[_ ]exceeded",
        r"too many tokens",
        r"token limit exceeded",
        # HTTP 413 is a request-size overflow whatever the provider.
        r"^(?:[A-Za-z0-9_ -]+ API error \(413\):|413(?:\s|:|$))",
    )
)
_INPUT_TOKEN_COUNT = re.compile("input token count", re.IGNORECASE)
_EXCEEDS_THE_MAXIMUM = re.compile("exceeds the maximum", re.IGNORECASE)
# JavaScript's ``.`` stops at these line terminators.
_JS_LINE_TERMINATOR = re.compile("[\n\r\u2028\u2029]")


def _input_token_count_overflow(text: str) -> bool:
    """Pi's ``input token count.*exceeds the maximum`` on one line, found
    with two literal scans per line: linear time and no per-character
    backtracking state on a long echoed body."""

    start = 0
    for brk in (*_JS_LINE_TERMINATOR.finditer(text), None):
        end = len(text) if brk is None else brk.start()
        first = _INPUT_TOKEN_COUNT.search(text, start, end)
        if first is not None and _EXCEEDS_THE_MAXIMUM.search(text, first.end(), end):
            return True
        start = end + 1
    return False


_CEREBRAS_BODYLESS_OVERFLOW_PATTERN = re.compile(
    r"^4(?:00|13)\s*(?:status code)?\s*\(no body\)", re.IGNORECASE
)
_NON_OVERFLOW_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^(Throttling error|Service unavailable):",
        r"rate limit",
        r"too many requests",
    )
)


def is_context_overflow_error_text(text: str, provider_name: str) -> bool:
    """Pi ``isContextOverflow`` for an error message (its first case)."""

    if not text or any(pattern.search(text) for pattern in _NON_OVERFLOW_PATTERNS):
        return False
    if any(pattern.search(text) for pattern in _OVERFLOW_PATTERNS):
        return True
    if _input_token_count_overflow(text):
        return True
    return (
        provider_name == "cerebras"
        and _CEREBRAS_BODYLESS_OVERFLOW_PATTERN.search(text) is not None
    )


def is_retryable_error_text(text: str) -> bool:
    """Pi ``isRetryableAssistantError`` over one error text."""

    if not text or _NON_RETRYABLE_PROVIDER_LIMIT_ERROR_PATTERN.search(text):
        return False
    return _RETRYABLE_PROVIDER_ERROR_PATTERN.search(text) is not None


def retry_error_text(result: ProviderResult) -> str:
    """The text Pi's classifier would see for one failed provider result.

    Pi matches the provider's error message, which usually carries the error
    body. pipy's sanitized messages do not, so the API error labels its HTTP
    errors lift from the body (``api_error_type``/``api_error_code``, e.g. a
    529 ``overloaded_error``) are appended.
    """

    parts = [result.error_message or ""]
    metadata = result.metadata
    if isinstance(metadata, dict):
        for key in ("api_error_type", "api_error_code"):
            value = metadata.get(key)
            if isinstance(value, str | int) and not isinstance(value, bool):
                parts.append(str(value))
    return " ".join(part for part in parts if part)


# The label an HTTP adapter keeps from the provider's error body (U61). The
# body's prose can echo request content and is never stored; the adapter runs
# Pi's classifiers over ``"<status> <body>"`` (the text Pi's SDK error
# carries) where it reads it and keeps only the outcome.
PROVIDER_ERROR_CLASS = "provider_error_class"
CONTEXT_OVERFLOW = "context_overflow"
USAGE_LIMIT = "usage_limit"
# A retryable error that only its body shows (a 400 saying "model is at
# capacity"); a status Pi retries by itself needs no label.
TRANSIENT = "transient"


def classify_provider_error_text(text: str, status: int | None = None) -> str | None:
    """Pi's overflow, provider-limit, then retry classification of one
    error text: ``context_overflow``, ``usage_limit``, ``transient`` or
    ``None``. ``transient`` is given only when ``status`` alone would not
    be retried."""

    if is_context_overflow_error_text(text, ""):
        return CONTEXT_OVERFLOW
    if _NON_RETRYABLE_PROVIDER_LIMIT_ERROR_PATTERN.search(text):
        return USAGE_LIMIT
    if is_retryable_error_text(text) and not (
        status is not None and is_retryable_error_text(str(status))
    ):
        return TRANSIENT
    return None


def _label(result: ProviderResult) -> object:
    metadata = result.metadata
    return metadata.get(PROVIDER_ERROR_CLASS) if isinstance(metadata, dict) else None


def is_context_overflow_result(result: ProviderResult) -> bool:
    """Pi ``isContextOverflow`` (error case) for one failed provider result:
    the adapter's label or the text the retry classification reads."""

    if result.status is not HarnessStatus.FAILED:
        return False
    label = _label(result)
    if label is not None:
        # The adapter read the whole body: its classification decides (a
        # 413 whose body says "rate limit" is no overflow in Pi either).
        return label == CONTEXT_OVERFLOW
    metadata = result.metadata
    # Pi's ``413`` pattern reads the status at the start of the SDK message;
    # adapters that build their own error keep only the structured status.
    if isinstance(metadata, dict) and metadata.get("http_status") == 413:
        return True
    return is_context_overflow_error_text(
        retry_error_text(result), result.provider_name
    )


def is_managed_retry_eligible(result: ProviderResult) -> bool:
    """Pi's agent-level retry decision for one failed provider attempt.

    Like Pi there is no progress condition: an attempt that streamed text
    before failing is retried, and the retried attempt starts over. Context
    overflow (Pi leaves it to compaction) and quota, billing or usage-limit
    errors are never retried, whether the text or the adapter's label says
    so. pipy's structured ``retryable`` flag stands in for the transport
    error text Pi matches, which pipy's sanitized messages do not carry.
    """

    if result.status is not HarnessStatus.FAILED:
        return False
    if is_context_overflow_result(result) or _label(result) == USAGE_LIMIT:
        return False
    text = retry_error_text(result)
    if _NON_RETRYABLE_PROVIDER_LIMIT_ERROR_PATTERN.search(text):
        return False
    metadata = result.metadata
    if isinstance(metadata, dict) and metadata.get("retryable") is True:
        return True
    return _label(result) == TRANSIENT or is_retryable_error_text(text)
