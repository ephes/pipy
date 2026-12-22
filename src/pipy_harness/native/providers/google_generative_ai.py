"""Google Gemini Generative AI provider for the native pipy runtime."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pipy_harness.models import HarnessStatus
from pipy_harness.native._provider_helpers import failed_provider_result, utc_now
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
from pipy_harness.native.providers.google_generate_content_wire import (
    gemini_contents,
    parse_response,
    serialize_tool_for_gemini,
)
from pipy_harness.native.providers.replay_content import ReplayTarget

# Pi ``Api`` of this adapter, recorded on each answer for replay.
GOOGLE_GENERATIVE_AI_API = "google-generative-ai"
GOOGLE_GENERATIVE_AI_ENDPOINT_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"

# Per-model thinking shape, ported from Pi's ``google.ts``. Pi injects
# ``generationConfig.thinkingConfig`` differently per model family: a
# ``thinkingLevel`` enum for Gemini 3 Pro/Flash and Gemma 4, a ``thinkingBudget``
# token count for the Gemini 2.5 family. The model family is derived from the
# model id by the same regexes Pi uses.
_GEMINI3_PRO_RE = re.compile(r"gemini-3(?:\.\d+)?-pro")
_GEMINI3_FLASH_RE = re.compile(r"gemini-3(?:\.\d+)?-flash")
_GEMMA4_RE = re.compile(r"gemma-?4")


def _is_gemini3_pro(model_id: str) -> bool:
    return bool(_GEMINI3_PRO_RE.search(model_id.lower()))


def _is_gemini3_flash(model_id: str) -> bool:
    return bool(_GEMINI3_FLASH_RE.search(model_id.lower()))


def _is_gemma4(model_id: str) -> bool:
    return bool(_GEMMA4_RE.search(model_id.lower()))


def _uses_thinking_level(model_id: str) -> bool:
    """Families that take a ``thinkingLevel`` enum rather than a token budget."""

    return (
        _is_gemini3_pro(model_id) or _is_gemini3_flash(model_id) or _is_gemma4(model_id)
    )


def _google_thinking_level(effort: str, model_id: str) -> str:
    """Map a thinking effort to Google's ``thinkingLevel`` enum (Pi's getThinkingLevel)."""

    if _is_gemini3_pro(model_id):
        return "LOW" if effort in ("minimal", "low") else "HIGH"
    if _is_gemma4(model_id):
        return "MINIMAL" if effort in ("minimal", "low") else "HIGH"
    # Gemini 3 Flash + default family: pass the effort through as the enum.
    return {
        "minimal": "MINIMAL",
        "low": "LOW",
        "medium": "MEDIUM",
        "high": "HIGH",
    }.get(effort, "HIGH")


def _google_thinking_budget(model_id: str, effort: str) -> int:
    """Map a thinking effort to a token budget (Pi's getGoogleBudget).

    Returns ``-1`` (Gemini "dynamic"/auto budget) for models without a known
    budget table or for an unrecognized effort.
    """

    lowered = model_id.lower()
    if "2.5-pro" in lowered:
        table = {"minimal": 128, "low": 2048, "medium": 8192, "high": 32768}
    elif "2.5-flash-lite" in lowered:
        table = {"minimal": 512, "low": 2048, "medium": 8192, "high": 24576}
    elif "2.5-flash" in lowered:
        table = {"minimal": 128, "low": 2048, "medium": 8192, "high": 24576}
    else:
        return -1
    return table.get(effort, -1)


def _disabled_thinking_config(model_id: str) -> dict[str, Any]:
    """Per-model disabled thinking config (Pi's getDisabledThinkingConfig).

    Gemini 3 models cannot fully disable thinking, so Pi pins the lowest
    supported ``thinkingLevel`` without ``includeThoughts`` (hidden thinking
    stays invisible). Gemini 2.x disables via ``thinkingBudget: 0``.
    """

    if _is_gemini3_pro(model_id):
        return {"thinkingLevel": "LOW"}
    if _is_gemini3_flash(model_id) or _is_gemma4(model_id):
        return {"thinkingLevel": "MINIMAL"}
    return {"thinkingBudget": 0}


def _build_thinking_config(
    model_id: str,
    reasoning_effort: str | None,
    thinking_disabled: bool,
) -> dict[str, Any] | None:
    """Resolve ``generationConfig.thinkingConfig`` or ``None`` to omit it.

    Mirrors Pi's ``buildParams`` thinking block: when thinking is enabled emit
    ``includeThoughts: true`` plus a per-family ``thinkingLevel`` or
    ``thinkingBudget``; when a reasoning model runs with thinking off/unset emit
    the per-model disabled config; otherwise omit. ``reasoning_effort`` is only
    set for reasoning models (catalog construction maps non-reasoning models to
    ``None``), so it takes precedence over ``thinking_disabled``.
    """

    if reasoning_effort:
        config: dict[str, Any] = {"includeThoughts": True}
        if _uses_thinking_level(model_id):
            config["thinkingLevel"] = _google_thinking_level(reasoning_effort, model_id)
        else:
            config["thinkingBudget"] = _google_thinking_budget(
                model_id, reasoning_effort
            )
        return config
    if thinking_disabled:
        return _disabled_thinking_config(model_id)
    return None


def google_http_client() -> UrllibJsonHTTPClient:
    """Build the shared JSON client wired with Google Generative AI error types."""

    return UrllibJsonHTTPClient(
        provider_label="Google API",
        status_error_class=GoogleHTTPStatusError,
        transport_error_class=GoogleTransportError,
        parse_error_class=GoogleResponseParseError,
    )


@dataclass(frozen=True, slots=True)
class GoogleGenerativeAIProvider:
    """Google Gemini Generative AI provider behind ProviderPort.

    Real adapter with `supports_tool_calls=True`. When
    `ProviderRequest.messages` is non-empty the provider serializes them
    into the Gemini `contents` list (with `functionCall` and
    `functionResponse` parts) and declares `tools` from
    `available_tools`. Legacy single-turn callers leave `messages` empty
    and the provider falls back to the `user_prompt`.

    Authentication uses Google's URL-embedded API key style
    (`?key=...`). No `Authorization` header is sent. The key is never
    logged or archived; only sanitized metadata leaves the provider
    boundary.
    """

    model_id: str
    api_key: str | None = field(
        default_factory=lambda: (
            os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
        ),
        repr=False,
    )
    http_client: JsonHTTPClient = field(default_factory=google_http_client)
    endpoint_template: str = GOOGLE_GENERATIVE_AI_ENDPOINT_TEMPLATE
    timeout_seconds: float | None = DEFAULT_IDLE_TIMEOUT_SECONDS
    supports_tool_calls: bool = True
    provider_name: str = "google"
    # Catalog-resolved request config. ``extra_headers`` are merged
    # models.json/model headers. Google authenticates via the URL ``?key=``
    # query param (no auth header), so the key rides ``endpoint_template``.
    # ``reasoning_effort``/``thinking_disabled`` drive the per-model
    # ``generationConfig.thinkingConfig`` shape (level enum vs token budget),
    # mirroring Pi's ``google.ts``; defaults omit thinking.
    extra_headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    reasoning_effort: str | None = None
    thinking_disabled: bool = False

    @property
    def name(self) -> str:
        return self.provider_name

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
                error_type="GoogleConfigurationError",
                error_message=f"--native-model is required for native provider {self.name}.",
            )
        api_key = self.api_key.strip() if self.api_key is not None else ""
        if not api_key:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type="GoogleAuthError",
                error_message=(
                    "Google API key is required in the environment for native "
                    f"provider {self.name}."
                ),
            )

        url = self.endpoint_template.format(model=self.model_id, key=api_key)
        body: dict[str, Any] = {
            "contents": gemini_contents(
                request,
                parse_error_class=GoogleResponseParseError,
                attach_images=True,
                target=ReplayTarget.of(request, GOOGLE_GENERATIVE_AI_API),
            ),
        }
        if request.system_prompt:
            body["systemInstruction"] = {
                "parts": [{"text": request.system_prompt}],
            }
        if request.available_tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        serialize_tool_for_gemini(tool)
                        for tool in request.available_tools
                    ],
                }
            ]
        thinking_config = _build_thinking_config(
            self.model_id, self.reasoning_effort, self.thinking_disabled
        )
        if thinking_config is not None:
            generation_config = body.setdefault("generationConfig", {})
            generation_config["thinkingConfig"] = thinking_config
        headers = {"Content-Type": "application/json"}
        # Merged models.json/model headers.
        for header_name, header_value in self.extra_headers.items():
            headers[header_name] = header_value
        headers = apply_provider_headers(request, headers, target_url=url)

        try:
            response = self.http_client.post_json(
                url,
                headers=headers,
                body=body,
                timeout_seconds=self.timeout_seconds,
                cancel_token=cancel_token,
            )
            if response.status_code < 200 or response.status_code >= 300:
                raise GoogleHTTPStatusError(
                    f"Google API request failed with HTTP status {response.status_code}.",
                    metadata={"http_status": response.status_code},
                )
            result = parse_response(
                response.body,
                parse_error_class=GoogleResponseParseError,
                response_label="Google",
                tool_call_provider_prefix="google",
            )
        except GoogleProviderError as exc:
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
            usage=result.usage,
            metadata={
                "provider_response_store_requested": False,
                "finish_reason": result.finish_reason,
            },
            tool_calls=result.tool_calls,
            content_blocks=result.content_blocks,
            api=GOOGLE_GENERATIVE_AI_API,
        )


class GoogleProviderError(ProviderHTTPError):
    """Base class for sanitized Google provider errors."""


class GoogleHTTPStatusError(GoogleProviderError):
    """Raised when Google returns a non-success HTTP status."""

    provider_label = "Google API"
    api_error_fields = (
        ApiErrorField("status", "api_error_status", sanitize=True, allow_int=False),
        ApiErrorField("code", "api_error_code", sanitize=True, allow_int=True),
    )


class GoogleTransportError(GoogleProviderError):
    """Raised when the HTTP request cannot reach Google."""


class GoogleResponseParseError(GoogleProviderError):
    """Raised when the Google response shape is unsupported."""
