"""Provider port for the native pipy runtime."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.client_identity import identity_headers
from pipy_harness.native.models import ProviderRequest, ProviderResult

StreamChunkSink = Callable[[str], None]
"""Synchronous text chunk sink used by the Streaming Output Parity Track.

Real adapters that advertise streaming push provider-emitted assistant
text deltas through this callable as they arrive, before the final
buffered `ProviderResult` is returned. The sink owns its own
backpressure, encoding, and buffering; the provider is only responsible
for forwarding the delta string. See `docs/pi-parity.md`
(`Streaming Output Parity Track`) for the parity bar and the
opt-in/opt-out semantics.
"""


@dataclass(frozen=True, slots=True)
class ProviderAttemptAllowance:
    """The caller-owned ordinal and fixed bound for one logical attempt."""

    attempt: int
    max_attempts: int

    def __post_init__(self) -> None:
        for name, value in (
            ("attempt", self.attempt),
            ("max_attempts", self.max_attempts),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"ProviderAttemptAllowance.{name} must be an int")
            if not 1 <= value <= 10:
                raise ValueError(
                    f"ProviderAttemptAllowance.{name} must be between 1 and 10"
                )
        if self.attempt > self.max_attempts:
            raise ValueError(
                "ProviderAttemptAllowance.attempt must not exceed max_attempts"
            )


@runtime_checkable
class PreparedProviderCompletion(Protocol):
    """Request-local handle that executes one logical provider attempt."""

    def complete_attempt(self, allowance: ProviderAttemptAllowance) -> ProviderResult:
        """Execute exactly one logical attempt under ``allowance``."""


@runtime_checkable
class PreparedProviderPort(Protocol):
    """Optional capability for preparation shared by caller-managed attempts."""

    def prepare_completion(
        self,
        request: ProviderRequest,
        *,
        stream_sink: StreamChunkSink | None = None,
        reasoning_sink: StreamChunkSink | None = None,
        cancel_token: CancelToken | None = None,
    ) -> PreparedProviderCompletion | None:
        """Prepare one request-local completion, or decline the capability."""


def apply_provider_headers(
    request: ProviderRequest,
    headers: Mapping[str, str],
    *,
    target_url: str | None = None,
) -> dict[str, str]:
    """Identity defaults below configured headers, then the request callback.

    Header names are case-insensitive; winning spelling is retained. ``None``
    from the callback removes every case variant. Two positional arguments
    remain sufficient; custom endpoint attribution needs the actual URL.
    """
    mutable_headers: dict[str, str | None] = {}
    mutable_headers.update(
        identity_headers(
            request.identity,
            request.provider_name,
            target_url=target_url,
            session_id=request.session_id,
        )
    )
    for name, value in headers.items():
        for previous in tuple(mutable_headers):
            if previous.lower() == name.lower():
                del mutable_headers[previous]
        mutable_headers[name] = value
    callback = request.provider_header_callback
    if callback is not None:
        callback(mutable_headers)
    normalized: dict[str, tuple[str, str]] = {}
    for name, final_value in mutable_headers.items():
        if not isinstance(name, str):
            continue
        normalized.pop(name.lower(), None)
        if isinstance(final_value, str):
            normalized[name.lower()] = (name, final_value)
    return dict(normalized.values())


COPILOT_PROVIDER_NAME = "github-copilot"


def copilot_dynamic_headers(
    request: ProviderRequest, *, images_sent: bool
) -> dict[str, str]:
    """Pi ``buildCopilotDynamicHeaders`` (``api/github-copilot-headers.ts``).

    ``X-Initiator`` is ``agent`` when the last message is not a user message
    (a follow-up after assistant/tool messages) and ``user`` otherwise; a
    request with no message envelope is a single user turn. Pi sets
    ``Copilot-Vision-Request`` when a user or tool-result message carries an
    image. The ordinary ``@image`` images are the current turn's
    attachments, so the adapter passes whether it sends those; the images of
    tool results and of user messages (DE44o) are found here, since every
    adapter sends them.
    """

    from pipy_harness.native.agent.messages import (
        AgentToolResultMessage,
        AgentUserMessage,
    )

    images_sent = images_sent or any(
        (isinstance(message, AgentToolResultMessage) and bool(message.blocks))
        or (isinstance(message, AgentUserMessage) and bool(message.images))
        for message in request.messages
    )

    last = request.messages[-1] if request.messages else None
    initiator = (
        "user" if last is None or isinstance(last, AgentUserMessage) else "agent"
    )
    headers = {"X-Initiator": initiator, "Openai-Intent": "conversation-edits"}
    if images_sent:
        headers["Copilot-Vision-Request"] = "true"
    return headers


@runtime_checkable
class ProviderPort(Protocol):
    """Minimal provider boundary used by the native runtime bootstrap."""

    @property
    def name(self) -> str:
        """Provider name stored as safe metadata."""

    @property
    def model_id(self) -> str:
        """Model identifier stored as safe metadata."""

    @property
    def supports_tool_calls(self) -> bool:
        """Whether this provider can emit model-driven tool calls.

        Built-in real adapters return normalized calls on
        ``ProviderResult.tool_calls`` when the model emits them. This is
        independent of incremental text/thinking delivery and does not expose
        partial provider tool-argument generation as canonical events.
        """

    def complete(
        self,
        request: ProviderRequest,
        *,
        stream_sink: StreamChunkSink | None = None,
        reasoning_sink: StreamChunkSink | None = None,
        cancel_token: CancelToken | None = None,
    ) -> ProviderResult:
        """Complete one native turn.

        An incremental adapter invokes ``stream_sink`` for text deltas before
        returning the final ``ProviderResult``. Codex currently supplies real
        event-stream callbacks; the fake can simulate them. Ordinary JSON
        adapters accept the optional sinks without invoking them and return
        completed content, which the agent accepts through its final fallback.
        See ``docs/provider-capabilities.md`` for family-specific evidence.

        ``reasoning_sink`` mirrors ``stream_sink`` for the model's
        reasoning-summary text (Pi-equivalent to the italic "thinking"
        text the user sees between tool calls). Providers that do not
        expose reasoning summaries ignore the keyword. The reasoning
        text is full product content available to private sessions and
        SDK/automation observers; it never reaches the metadata-only archive.

        ``cancel_token`` is supplied by the native tool loop during an
        active-turn Escape / Ctrl-C abort. Adapters check it before issuing
        the request and thread it into their HTTP boundary so the in-flight
        connection is closed and :class:`ProviderCancelledError` is raised
        instead of the request running to completion. Adapters that ignore
        the keyword keep their existing behavior but cannot be cancelled
        mid-flight.
        """
