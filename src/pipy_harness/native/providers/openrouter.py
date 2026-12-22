"""OpenRouter Chat Completions provider for the native pipy runtime."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from pipy_harness.models import HarnessStatus
from pipy_harness.native._provider_helpers import (
    failed_provider_result,
    serialize_tool_for_chat_completions,
    utc_now,
)
from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.http import (
    DEFAULT_IDLE_TIMEOUT_SECONDS,
    ApiErrorField,
    JsonHTTPClient,
    ProviderHTTPError,
    UrllibJsonHTTPClient,
)
from pipy_harness.native.http import (
    JsonResponse as JsonResponse,
)
from pipy_harness.native.models import ProviderRequest, ProviderResult
from pipy_harness.native.provider import StreamChunkSink, apply_provider_headers
from pipy_harness.native.providers.chat_completions_wire import (
    ChatTranscriptOptions,
    chat_transcript,
    extract_chat_completions_usage,
    parse_response,
)
from pipy_harness.native.usage import with_openrouter_cost

OPENROUTER_CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"


def openrouter_http_client() -> UrllibJsonHTTPClient:
    """Build the shared JSON client wired with OpenRouter error types."""

    return UrllibJsonHTTPClient(
        provider_label="OpenRouter API",
        status_error_class=OpenRouterHTTPStatusError,
        transport_error_class=OpenRouterTransportError,
        parse_error_class=OpenRouterResponseParseError,
    )


@dataclass(frozen=True, slots=True)
class OpenRouterChatCompletionsProvider:
    """OpenRouter Chat Completions provider behind ProviderPort.

    OpenRouter is the first real provider with `supports_tool_calls=True`.
    When `ProviderRequest.messages` is non-empty the provider serializes
    them in the OpenAI chat completions format (with `tool_calls` and
    `tool` roles); otherwise it falls back to the legacy single-turn
    payload built from `system_prompt`/`user_prompt`.
    """

    model_id: str
    api_key: str | None = field(
        default_factory=lambda: os.environ.get("OPENROUTER_API_KEY")
    )
    http_client: JsonHTTPClient = field(default_factory=openrouter_http_client)
    endpoint: str = OPENROUTER_CHAT_COMPLETIONS_URL
    timeout_seconds: float | None = DEFAULT_IDLE_TIMEOUT_SECONDS
    supports_tool_calls: bool = True
    requires_thinking_as_text: bool = False
    requires_reasoning_content: bool = False

    @property
    def name(self) -> str:
        return "openrouter"

    def complete(
        self,
        request: ProviderRequest,
        *,
        stream_sink: StreamChunkSink | None = None,
        reasoning_sink: StreamChunkSink | None = None,
        cancel_token: CancelToken | None = None,
    ) -> ProviderResult:
        del stream_sink, reasoning_sink
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        started_at = utc_now()
        if not self.model_id or not self.model_id.strip():
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type="OpenRouterConfigurationError",
                error_message="--native-model is required for native provider openrouter.",
            )
        api_key = self.api_key.strip() if self.api_key is not None else ""
        if not api_key:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type="OpenRouterAuthError",
                error_message=(
                    "OpenRouter API key is required in the environment for native provider openrouter."
                ),
            )

        # A directly constructed adapter has no catalog compat: collapse path.
        transcript = chat_transcript(
            request,
            ChatTranscriptOptions(
                api="openai-completions",
                requires_thinking_as_text=self.requires_thinking_as_text,
                requires_reasoning_content=self.requires_reasoning_content,
            ),
        )
        body: dict[str, Any] = {
            "model": self.model_id,
            "messages": transcript.messages,
            "stream": False,
        }
        if transcript.tools:
            body["tools"] = [
                serialize_tool_for_chat_completions(tool) for tool in transcript.tools
            ]
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        headers = apply_provider_headers(request, headers, target_url=self.endpoint)

        try:
            response = self.http_client.post_json(
                self.endpoint,
                headers=headers,
                body=body,
                timeout_seconds=self.timeout_seconds,
                cancel_token=cancel_token,
            )
            if response.status_code < 200 or response.status_code >= 300:
                raise OpenRouterHTTPStatusError(
                    f"OpenRouter API request failed with HTTP status {response.status_code}.",
                    metadata={"http_status": response.status_code},
                )
            result = parse_response(
                response.body,
                parse_error_class=OpenRouterResponseParseError,
                response_label="OpenRouter",
                tool_call_provider_prefix="openrouter",
                extract_usage=extract_chat_completions_usage,
                reasoning_provider=self.name,
            )
            # Pi ``applyOpenRouterReportedCost``: OpenRouter's billed total.
            usage = with_openrouter_cost(result.usage, response.body.get("usage"))
        except OpenRouterProviderError as exc:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type=type(exc).__name__,
                error_message=str(exc),
                metadata=exc.metadata,
            )

        return ProviderResult(
            status=HarnessStatus.SUCCEEDED,
            provider_name=self.name,
            model_id=self.model_id,
            started_at=started_at,
            ended_at=utc_now(),
            final_text=result.final_text,
            usage=usage,
            metadata={
                "provider_response_store_requested": False,
                "response_object": result.response_object,
                "finish_reason": result.finish_reason,
            },
            tool_calls=result.tool_calls,
            content_blocks=result.content_blocks,
            api="openai-completions",
        )


class OpenRouterProviderError(ProviderHTTPError):
    """Base class for sanitized OpenRouter provider errors."""


class OpenRouterHTTPStatusError(OpenRouterProviderError):
    """Raised when OpenRouter returns a non-success HTTP status."""

    provider_label = "OpenRouter API"
    api_error_fields = (
        ApiErrorField("code", "api_error_code", sanitize=True, allow_int=True),
    )


class OpenRouterTransportError(OpenRouterProviderError):
    """Raised when the HTTP request cannot reach OpenRouter."""


class OpenRouterResponseParseError(OpenRouterProviderError):
    """Raised when the OpenRouter response shape is unsupported."""
