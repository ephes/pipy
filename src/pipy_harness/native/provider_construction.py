"""Catalog-driven provider construction (spec item 18).

Turns a resolved :class:`~pipy_harness.native.catalog.NativeModelSpec` plus
auth/routing/thinking into a concrete ``ProviderPort`` whose real request uses
the catalog's ``base_url``/``model_id``/headers/auth/routing and the mapped
thinking value — instead of the legacy provider factory that builds adapters by
name with only ``model_id``.

The catalog only resolves *which* provider/model/auth/routing/thinking to
construct; the concrete adapter still decides how to call its upstream API. This
module wires the ``openai-completions`` family (custom ``models.json`` providers,
ds4, OpenRouter are all Chat-Completions-shaped), the Tier 1 api-key families
``anthropic-messages``, ``openai-responses`` and ``mistral``, and the Tier 2
composed-endpoint families ``google-generative-ai`` (model-in-path + ``?key=``),
``azure-openai-responses`` (deployment + api-version, ``api-key`` header) and
``cloudflare-workers-ai`` (account id substituted into the base URL via ``{ENV}``
placeholders, OpenAI-compatible body), and the Tier 3 IAM families
``amazon-bedrock`` (SigV4) and ``google-vertex`` (ADC token, or a forwarded
Vertex Express ``GOOGLE_CLOUD_API_KEY``) — whose ADC/SigV4 credentials and
region/project-derived endpoint stay self-resolved by the adapter from the
environment (bedrock's resolved api key is not forwarded; vertex's IS, so the
adapter can use Express api-key mode and otherwise falls back to ADC). Each
adapter
places the mapped thinking effort in its own native body key
(completions/cloudflare: top-level ``reasoning_effort``; responses/azure:
``reasoning.effort``; anthropic/bedrock: adaptive ``output_config.effort`` for
the adaptive Claude models and ``thinking.budget_tokens`` otherwise;
google-generative-ai and google-vertex: per-model
``generationConfig.thinkingConfig`` (level enum vs token budget; vertex uses the
``THINKING_LEVEL_MAP`` variant — no flash-lite table, no Gemma 4)).
``openai-codex-responses`` and the deterministic ``fake`` bootstrap resolve their
transport outside the catalog auth path: :func:`build_provider` builds them
directly (codex from ``spec`` + the settings-derived
:class:`ConstructionOptions`, keeping its self-contained OAuth/SSE transport and
retry policy) rather than through the resolved api key. The bare
``--native-provider ds4`` selection has no catalog spec and is built by name in
:func:`build_builtin_provider`. This module is the single construction owner —
there is no separate legacy provider factory. Extension-registered providers
build through the same seam: :func:`try_build_extension_provider_port` (and the
port-only :func:`build_extension_provider_port`) invoke a
:class:`~pipy_harness.native.extension_types.RegisteredProvider` factory with a
bounded :class:`~pipy_harness.native.extension_types.ProviderContext`, failing
closed to ``None`` plus a safe diagnostic when the factory raises. No secret
value is placed on any archived field.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from pipy_harness.native.auth_store import (
    CredentialLookup,
    ProviderAuthRequestConfig,
    resolve_request_auth,
)
from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.extension_types import (
    ProviderContext,
    RegisteredProvider,
    _safe_diagnostic,
)
from pipy_harness.native.http import JsonHTTPClient
from pipy_harness.native.models import ProviderRequest, ProviderResult
from pipy_harness.native.oauth_providers import (
    OAuthCredentialCache,
    OAuthError,
    get_oauth_provider,
)
from pipy_harness.native.provider import (
    COPILOT_PROVIDER_NAME,
    ProviderPort,
    StreamChunkSink,
)
from pipy_harness.native.retry import RetryPolicy
from pipy_harness.native.routing import model_request_routing
from pipy_harness.native.settings import (
    DEFAULT_HTTP_IDLE_TIMEOUT_MS,
    DEFAULT_WEBSOCKET_CONNECT_TIMEOUT_MS,
)
from pipy_harness.native.thinking import (
    clamp_thinking_level,
    map_thinking_level,
    resolve_responses_reasoning,
)

if TYPE_CHECKING:
    from pipy_harness.native.repl_state import NativeModelSelection


@dataclass(frozen=True, slots=True)
class ResolvedConstruction:
    """The catalog-resolved inputs needed to construct a provider for a turn.

    ``api_key`` and ``headers`` carry resolved secret material, so they are
    ``repr=False`` — a stray repr/log of this object never leaks the key or an
    auth header (parity with the repr-hidden adapter fields).
    """

    provider_name: str
    model_id: str
    api: str
    base_url: str | None
    ok: bool
    api_key: str | None = field(default=None, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    configured_headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    header_commands: Mapping[str, str] = field(default_factory=dict, repr=False)
    body_extra: Mapping[str, object] = field(default_factory=dict)
    reasoning_effort: str | None = None
    # openai-responses only (Pi ``buildParams``, ``openai-responses.ts:343-358``):
    # ``"auto"`` with an on-state effort, and whether to request the encrypted
    # reasoning item (on-state, or any reasoning request to xai).
    reasoning_summary: str | None = None
    include_encrypted_reasoning: bool = False
    # ``True`` when the model is reasoning-capable but the request resolves
    # thinking to off/unset. Only the anthropic-messages adapter consumes this,
    # to emit Pi's explicit ``thinking:{type:"disabled"}`` shape. Mutually
    # exclusive with ``reasoning_effort``.
    thinking_disabled: bool = False
    # Pi's ``compat.forceAdaptiveThinking === true`` gate. Only the
    # anthropic-messages adapter consumes it (adaptive vs budget thinking).
    force_adaptive_thinking: bool = False
    # Pi's mid-conversation system-message compat for the adapter family
    # (``resolve_transcript_compat``).
    transcript: "TranscriptCompat" = field(default_factory=lambda: TranscriptCompat())
    # The model's output limit and context window, for the Claude adapters,
    # whose API needs an output limit. ``None`` keeps the adapter's default.
    max_tokens: int | None = None
    context_window: int | None = None
    # OpenAI Responses client tool search is an explicit per-model compat bit.
    # Only openai-responses reads it from the resolved value; Codex resolves it
    # from ``spec`` directly in :func:`build_openai_codex_provider`.
    supports_tool_search: bool = False
    # Pi ``OpenAIResponsesCompat`` prompt-cache bits for openai-responses only:
    # the affinity header format plus long/explicit retention support.
    responses_prompt_cache: ResponsesPromptCacheCompat | None = None
    # Pi ``AnthropicMessagesCompat`` prompt-cache bits for anthropic-messages.
    anthropic_prompt_cache: AnthropicPromptCacheCompat | None = None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ResponsesPromptCacheCompat:
    """Pi ``getCompat`` prompt-cache fields (``openai-responses.ts:68-80``)."""

    session_affinity_format: str = "openai"
    supports_long_cache_retention: bool = True
    supports_explicit_prompt_cache_mode: bool = False


@dataclass(frozen=True, slots=True)
class AnthropicPromptCacheCompat:
    """Pi ``getAnthropicCompat`` prompt-cache fields (``anthropic-messages.ts:207-213``)."""

    supports_long_cache_retention: bool = True
    supports_cache_control_on_tools: bool = True
    send_session_affinity_headers: bool = False
    session_affinity_format: str | None = None


@dataclass(frozen=True, slots=True)
class ConstructionOptions:
    """Settings-derived knobs threaded into per-turn provider construction.

    The one value object carrying the request-shaping settings the catalog spec
    does not itself encode: the provider HTTP ``retry`` policy, the idle timeout
    every adapter's requests use, and the ``openai-codex`` transport knobs
    (``auto|sse|websocket`` transport, websocket-connect timeout). Only the
    ``openai-codex-responses`` adapter consumes the codex fields today (its OAuth/SSE transport is built here
    rather than through the catalog auth path); the ``retry_policy`` is likewise
    forwarded only to that adapter. The field defaults reproduce the built-in
    provider defaults for the no-settings caller (:class:`ConstructionOptions`
    with no arguments == the legacy ``settings_manager is None`` construction).
    """

    retry_policy: RetryPolicy | None = None
    idle_timeout_seconds: float | None = DEFAULT_HTTP_IDLE_TIMEOUT_MS / 1000.0
    openai_codex_transport: str = "auto"
    openai_codex_websocket_connect_timeout_seconds: float | None = (
        DEFAULT_WEBSOCKET_CONNECT_TIMEOUT_MS / 1000.0
    )


def resolve_construction(
    spec: NativeModelSpec,
    *,
    store: CredentialLookup,
    env: Mapping[str, str],
    runtime_api_key: str | None,
    models_json_auth: ProviderAuthRequestConfig | None,
    thinking_level: str | None,
    oauth_credential: Mapping[str, object] | None = None,
) -> ResolvedConstruction:
    """Resolve auth + headers + routing + thinking for a catalog model.

    ``oauth_credential`` is a detached OAuth credential for a provider whose
    request auth pipy derives per request (github-copilot, openai). When given,
    and no runtime key overrides it, its token is the API key and a
    provider-derived base URL (Copilot) wins over the row's (Pi ``toAuth`` +
    ``models.ts:857``).
    """

    # ``base_url`` may carry ``{ENV_VAR}`` placeholders (Cloudflare embeds the
    # account id this way). Substitute them from the environment, failing closed
    # if a referenced var is unset (Pi's ``resolveCloudflareBaseUrl`` throws).
    base_url, base_url_error = _resolve_base_url_placeholders(spec.base_url, env)
    if base_url_error is not None:
        return ResolvedConstruction(
            provider_name=spec.provider_name,
            model_id=spec.model_id,
            api=spec.api,
            base_url=spec.base_url,
            ok=False,
            error=base_url_error,
        )

    oauth = _oauth_request_auth(
        spec.provider_name, oauth_credential, runtime_api_key, base_url
    )
    if oauth is not None:
        base_url = oauth.base_url
    auth = resolve_request_auth(
        spec.provider_name,
        store=store,
        env=env,
        # A per-request OAuth token is the stored credential's key; with no
        # runtime key it outranks every other source, so it takes that slot
        # (``authHeader`` still applies to it, as in Pi).
        runtime_api_key=oauth.api_key if oauth is not None else runtime_api_key,
        models_json_config=models_json_auth,
        model_headers=spec.headers,
        env_for_headers=env,
    )
    if not auth.ok:
        return ResolvedConstruction(
            provider_name=spec.provider_name,
            model_id=spec.model_id,
            api=spec.api,
            base_url=base_url,
            ok=False,
            error=auth.error,
        )

    # Pass all resolved headers through (including an explicit ``Authorization``
    # from models.json headers). The adapter applies ``Bearer api_key`` only when
    # no ``Authorization`` header is already present, so an explicit one is
    # preserved (Pi only overwrites Authorization when ``authHeader`` is set).
    headers = dict(auth.headers)

    body_extra: dict[str, object] = dict(model_request_routing(spec))

    # Thinking shape mirrors Pi's per-format handling (openai-completions.ts):
    # OpenRouter normalises reasoning into a nested ``reasoning: {effort}``
    # object; DeepSeek sends a ``thinking: {type}`` object; Together sends a
    # ``reasoning: {enabled}`` object (both plus a top-level ``reasoning_effort``
    # when supported); Z.ai and Qwen send a bare ``enable_thinking`` boolean
    # (Qwen-chat-template nests it in ``chat_template_kwargs`` with
    # ``preserve_thinking: true``) with no ``reasoning_effort``; ant-ling sends a
    # nested ``reasoning: {effort}`` on the on-state only (silent off-state, raw
    # map lookup, never ``reasoning_effort``); the OpenAI-style
    # default uses the top-level ``reasoning_effort``. String-thinking sends a
    # top-level string ``thinking`` field and never ``reasoning_effort``.
    # ``thinking_format`` follows Pi's getCompat precedence (explicit
    # ``compat.thinkingFormat`` over provider/base-URL detection). The off-state
    # branches gate on the raw off/unset level — not merely
    # ``reasoning_value is None`` — so an unsupported clamped level stays
    # out of the off branch (Pi treats it as still-thinking-and-clamp; pipy does
    # not clamp, so it emits neither on- nor off-state).
    reasoning_effort, thinking_disabled = _resolve_family_thinking(
        spec, thinking_level, body_extra
    )
    supports_tool_search = (
        resolve_openai_tool_search(spec) if spec.api in _RESPONSES_FAMILIES else False
    )
    responses_prompt_cache = (
        resolve_responses_prompt_cache(spec, base_url)
        if spec.api == "openai-responses"
        else None
    )
    reasoning_summary, include_encrypted_reasoning = (
        _responses_reasoning_extras(spec, thinking_level)
        if spec.api in ("openai-responses", "azure-openai-responses")
        else (None, False)
    )
    anthropic_prompt_cache = (
        resolve_anthropic_prompt_cache(spec, base_url)
        if spec.api == "anthropic-messages"
        else None
    )

    return ResolvedConstruction(
        provider_name=spec.provider_name,
        model_id=spec.model_id,
        api=spec.api,
        base_url=base_url,
        ok=True,
        api_key=auth.api_key,
        headers=headers,
        configured_headers=auth.configured_headers,
        header_commands=auth.header_commands,
        body_extra=body_extra,
        reasoning_effort=reasoning_effort,
        reasoning_summary=reasoning_summary,
        include_encrypted_reasoning=include_encrypted_reasoning,
        thinking_disabled=thinking_disabled,
        force_adaptive_thinking=_resolve_anthropic_adaptive_thinking(spec),
        transcript=resolve_transcript_compat(spec),
        max_tokens=spec.max_tokens if spec.max_tokens > 0 else None,
        context_window=spec.context_window if spec.context_window > 0 else None,
        supports_tool_search=supports_tool_search,
        responses_prompt_cache=responses_prompt_cache,
        anthropic_prompt_cache=anthropic_prompt_cache,
    )


_RESPONSES_FAMILIES = frozenset({"openai-responses", "azure-openai-responses"})


@dataclass(frozen=True, slots=True)
class _OAuthRequestAuth:
    api_key: str = field(repr=False)
    base_url: str | None


def _oauth_request_auth(
    provider_name: str,
    credential: Mapping[str, object] | None,
    runtime_api_key: str | None,
    base_url: str | None,
) -> _OAuthRequestAuth | None:
    """Pi ``toAuth`` for a per-request OAuth credential (runtime key wins).

    A provider without ``request_base_url`` (Sign in with ChatGPT returns only
    ``apiKey``) keeps ``base_url``, the row's resolved base URL.
    """

    if credential is None or runtime_api_key:
        return None
    provider = get_oauth_provider(provider_name)
    if provider is None:
        return None
    request_base_url = getattr(provider, "request_base_url", None)
    return _OAuthRequestAuth(
        api_key=provider.get_api_key(credential),
        base_url=(
            str(request_base_url(credential))
            if callable(request_base_url)
            else base_url
        ),
    )


def _responses_reasoning_extras(
    spec: NativeModelSpec, thinking_level: str | None
) -> tuple[str | None, bool]:
    """Pi ``buildParams`` ``reasoning.summary`` + ``include`` (openai-responses,
    azure-openai-responses).

    An on-state effort sends ``summary: "auto"`` and requests the encrypted
    reasoning item; on openai-responses xai requests it on every reasoning
    request, including the off-state (``openai-responses.ts:343-358``,
    ``azure-openai-responses.ts:330-345``).
    """

    effort, off_state = resolve_responses_reasoning(spec, thinking_level)
    on_state = effort is not None and not off_state
    include = on_state or (
        spec.api == "openai-responses"
        and spec.provider_name == "xai"
        and bool(spec.reasoning)
    )
    return ("auto" if on_state else None), include


_GOOGLE_FAMILIES = frozenset({"google-generative-ai", "google-vertex"})


def _resolve_family_thinking(
    spec: NativeModelSpec,
    thinking_level: str | None,
    body_extra: dict[str, object],
) -> tuple[str | None, bool]:
    """Resolve ``(reasoning_effort, thinking_disabled)`` per adapter family.

    - openai-responses / azure-openai-responses follow Pi's request-time
      clamp-then-map plus the ``map.off ?? "none"`` off-state
      (:func:`resolve_responses_reasoning`); they never use the disabled flag.
    - google-generative-ai / google-vertex clamp the level first, as Pi does at
      request time (``google-generative-ai.ts:323``, ``google-vertex.ts:329``);
      a level that clamps to ``off`` takes the adapter's disabled shape.
    - anthropic-messages emits ``thinking:{type:"disabled"}`` only when the row
      does not mark ``off`` unsupported (Pi's ``map.off !== null`` gate,
      ``anthropic-messages.ts:1187``).
    - mistral follows Pi's ``reasoning_effort`` resolution for rows with a
      thinking map (:func:`_resolve_mistral_reasoning`).
    - every other family keeps the existing format-driven resolution.
    """

    if spec.api in _RESPONSES_FAMILIES:
        effort, off_state = resolve_responses_reasoning(spec, thinking_level)
        if off_state and spec.provider_name == COPILOT_PROVIDER_NAME:
            # Pi skips the Responses off-state for Copilot even when
            # ``map.off`` is a string (``openai-responses.ts:353``).
            return None, False
        return effort, False
    if spec.api == "mistral" and (not spec.reasoning or spec.thinking_level_map):
        return _resolve_mistral_reasoning(spec, thinking_level), False
    if (
        spec.api in _GOOGLE_FAMILIES
        and spec.reasoning
        and thinking_level
        and thinking_level != "off"
    ):
        thinking_level = clamp_thinking_level(spec, thinking_level)
    effort, disabled = _resolve_request_thinking(spec, thinking_level, body_extra)
    if spec.api == "anthropic-messages" and disabled and _off_unsupported(spec):
        disabled = False
    return effort, disabled


def _resolve_mistral_reasoning(
    spec: NativeModelSpec, thinking_level: str | None
) -> str | None:
    """Pi's Mistral ``reasoning_effort`` (``mistral-conversations.ts:199-207``).

    A non-reasoning row sends nothing. A reasoning row with a thinking map
    clamps an on-state level (Pi ``clampThinkingLevel``) and sends
    ``map[level] ?? "high"``; off or unset sends ``map.off``, and a missing or
    ``None`` ``off`` sends nothing. The caller keeps pipy's raw-level path for a
    reasoning row without a map, where Pi sends ``prompt_mode: "reasoning"``
    instead (not ported).
    """

    if not spec.reasoning:
        return None
    level_map = spec.thinking_level_map
    level = thinking_level
    if level and level != "off":
        level = clamp_thinking_level(spec, level)
    if level and level != "off":
        mapped = level_map.get(level)
        return mapped if mapped is not None else "high"
    return level_map.get("off")


def _off_unsupported(spec: NativeModelSpec) -> bool:
    """Whether the row maps ``off`` to ``None`` (key membership, not ``.get``)."""

    level_map = spec.thinking_level_map or {}
    return "off" in level_map and level_map["off"] is None


def _resolve_anthropic_adaptive_thinking(spec: NativeModelSpec) -> bool:
    """Pi's runtime adaptive gate: ``compat.forceAdaptiveThinking === true``.

    Pi's anthropic-messages adapter switches to adaptive thinking only on the
    explicit compat flag (``anthropic-messages.ts:886,1173``); its generator
    sets that flag on the built-in adaptive rows, which pipy's catalog rows
    carry explicitly. An unflagged custom ``models.json`` id stays on the budget
    path, as in Pi.
    """

    compat = spec.compat if isinstance(spec.compat, Mapping) else {}
    return compat.get("forceAdaptiveThinking") is True


@dataclass(frozen=True, slots=True)
class _ThinkingState:
    """Mapped thinking inputs shared by one format-specific resolver."""

    spec: NativeModelSpec
    level: str | None
    value: str | None
    off: bool


_ThinkingHandler = Callable[[_ThinkingState, dict[str, object]], str | None]


def _resolve_request_thinking(
    spec: NativeModelSpec,
    thinking_level: str | None,
    body_extra: dict[str, object],
) -> tuple[str | None, bool]:
    """Apply one format's request shape and return effort/disabled flags."""

    value = map_thinking_level(spec, thinking_level)
    thinking_off = (
        bool(spec.reasoning)
        and value is None
        and (thinking_level is None or thinking_level == "off")
    )
    state = _ThinkingState(spec, thinking_level, value, thinking_off)
    handler = _THINKING_HANDLERS.get(_resolve_thinking_format(spec))
    if handler is None:
        if spec.api == "openai-completions" and not _supports_reasoning_effort(spec):
            # Pi's OpenAI-style default branch sends ``reasoning_effort`` only
            # when ``compat.supportsReasoningEffort`` (openai-completions.ts:
            # 964-972), e.g. never for Copilot's Gemini/Kimi rows.
            return None, thinking_off
        return value, thinking_off
    return handler(state, body_extra), thinking_off


def _apply_openrouter_thinking(
    state: _ThinkingState, body_extra: dict[str, object]
) -> str | None:
    if state.value is not None:
        body_extra["reasoning"] = {"effort": state.value}
    elif state.off:
        off_effort = _openrouter_off_effort(state.spec)
        if off_effort is not None:
            body_extra["reasoning"] = {"effort": off_effort}
    return None


def _apply_boolean_thinking(
    state: _ThinkingState, body_extra: dict[str, object]
) -> str | None:
    """Apply the bare Z.ai/Qwen ``enable_thinking`` shape."""

    if not state.spec.reasoning:
        return state.value
    if state.value is not None:
        body_extra["enable_thinking"] = True
    elif state.off:
        body_extra["enable_thinking"] = False
    return None


def _apply_qwen_template_thinking(
    state: _ThinkingState, body_extra: dict[str, object]
) -> str | None:
    if not state.spec.reasoning:
        return state.value
    if state.value is not None:
        body_extra["chat_template_kwargs"] = {
            "enable_thinking": True,
            "preserve_thinking": True,
        }
    elif state.off:
        body_extra["chat_template_kwargs"] = {
            "enable_thinking": False,
            "preserve_thinking": True,
        }
    return None


def _apply_deepseek_thinking(
    state: _ThinkingState, body_extra: dict[str, object]
) -> str | None:
    if not state.spec.reasoning:
        return state.value
    if state.value is not None:
        body_extra["thinking"] = {"type": "enabled"}
        return state.value if _supports_reasoning_effort(state.spec) else None
    if state.off:
        body_extra["thinking"] = {"type": "disabled"}
    return None


def _apply_together_thinking(
    state: _ThinkingState, body_extra: dict[str, object]
) -> str | None:
    if not state.spec.reasoning:
        return state.value
    if state.value is not None:
        body_extra["reasoning"] = {"enabled": True}
        return state.value if _supports_reasoning_effort(state.spec) else None
    if state.off:
        body_extra["reasoning"] = {"enabled": False}
    return None


def _apply_ant_ling_thinking(
    state: _ThinkingState, body_extra: dict[str, object]
) -> str | None:
    effort = _ant_ling_effort(state.spec, state.level)
    if effort is not None:
        body_extra["reasoning"] = {"effort": effort}
    return None


def _apply_string_thinking(
    state: _ThinkingState, body_extra: dict[str, object]
) -> str | None:
    if state.spec.reasoning and state.value is not None:
        body_extra["thinking"] = state.value
    elif state.off:
        off_thinking = _string_thinking_off_value(state.spec)
        if off_thinking is not None:
            body_extra["thinking"] = off_thinking
    return None


_THINKING_HANDLERS: Mapping[str, _ThinkingHandler] = {
    "openrouter": _apply_openrouter_thinking,
    "zai": _apply_boolean_thinking,
    "qwen": _apply_boolean_thinking,
    "qwen-chat-template": _apply_qwen_template_thinking,
    "deepseek": _apply_deepseek_thinking,
    "together": _apply_together_thinking,
    "ant-ling": _apply_ant_ling_thinking,
    "string-thinking": _apply_string_thinking,
}


def _explicit_compat_flag(spec: NativeModelSpec, key: str) -> bool | None:
    compat = spec.compat if isinstance(spec.compat, Mapping) else {}
    value = compat.get(key)
    return value if isinstance(value, bool) else None


def _compat_flag(spec: NativeModelSpec, key: str) -> bool:
    """An explicit-only Pi compat bool: the row's value, else ``false``."""

    return _explicit_compat_flag(spec, key) is True


# Pi ``detectCompat`` ``isNonStandard`` providers and base-URL markers
# (nvidia, cerebras, xai, together, chutes, zai, moonshot, opencode,
# Cloudflare Workers AI and AI Gateway, ant-ling; deepseek is tested on the
# lowered URL, as Pi does).
_NON_STANDARD_COMPLETIONS_PROVIDERS = frozenset(
    {
        "nvidia",
        "cerebras",
        "xai",
        "together",
        "deepseek",
        "zai",
        "zai-coding-cn",
        "moonshotai",
        "moonshotai-cn",
        "opencode",
        "cloudflare-workers-ai",
        "cloudflare-ai-gateway",
        "ant-ling",
    }
)
_NON_STANDARD_COMPLETIONS_URLS = (
    "integrate.api.nvidia.com",
    "cerebras.ai",
    "api.x.ai",
    "api.together.ai",
    "api.together.xyz",
    "chutes.ai",
    "api.z.ai",
    "open.bigmodel.cn",
    "api.moonshot.",
    "opencode.ai",
    "api.cloudflare.com",
    "gateway.ai.cloudflare.com",
    "api.ant-ling.com",
)


def _completions_developer_role(spec: NativeModelSpec) -> bool:
    """Pi ``detectCompat`` ``supportsDeveloperRole`` (``openai-completions.ts:1585-1638``).

    An explicit ``compat.supportsDeveloperRole`` wins; otherwise OpenRouter
    ``anthropic/``/``openai/`` models and every endpoint that is neither
    non-standard nor OpenRouter use the developer role.
    """

    explicit = _explicit_compat_flag(spec, "supportsDeveloperRole")
    if explicit is not None:
        return explicit
    provider = spec.provider_name or ""
    base_url = spec.base_url or ""
    is_open_router = provider == "openrouter" or "openrouter.ai" in base_url
    is_non_standard = (
        provider in _NON_STANDARD_COMPLETIONS_PROVIDERS
        or any(part in base_url for part in _NON_STANDARD_COMPLETIONS_URLS)
        or "deepseek.com" in base_url.lower()
    )
    if is_open_router and spec.model_id.startswith(("anthropic/", "openai/")):
        return True
    return not is_non_standard and not is_open_router


_RESPONSES_TRANSCRIPT_APIS = frozenset(
    {"openai-responses", "azure-openai-responses", "openai-codex-responses"}
)
_COMPLETIONS_TRANSCRIPT_APIS = frozenset(
    {"openai-completions", "cloudflare-workers-ai"}
)


@dataclass(frozen=True, slots=True)
class TranscriptCompat:
    """Pi's transcript and focused Chat reasoning compat for one family.

    Fields a family does not read keep their defaults (for example Mistral
    has no tool additions and always uses ``system``).
    """

    supports_mid_convo_system_messages: bool = False
    supports_additional_tools: bool = False
    supports_mid_convo_tool_additions: bool = False
    supports_mid_convo_tool_changes: bool = False
    # Anthropic ``supportsMidConvoEffort`` (Pi reads it as ``=== true``).
    supports_mid_convo_effort: bool = False
    instruction_role: str = "system"
    requires_thinking_as_text: bool = False
    requires_reasoning_content: bool = False


def _requires_chat_reasoning_content(spec: NativeModelSpec) -> bool:
    explicit = _explicit_compat_flag(
        spec, "requiresReasoningContentOnAssistantMessages"
    )
    required = (
        explicit
        if explicit is not None
        else spec.provider_name == "deepseek"
        or "deepseek.com" in (spec.base_url or "").lower()
    )
    return spec.reasoning and required


def resolve_transcript_compat(spec: NativeModelSpec) -> TranscriptCompat:
    """Pi's mid-conversation system-message compat, per adapter family.

    Each flag resolves on its own (Pi ``getCompat``): the explicit row value,
    else Pi's default (``false`` for every flag here; the developer role
    follows each API's own rule). Families Pi always collapses (Google,
    Bedrock) get the defaults.
    """

    mid_convo = _compat_flag(spec, "supportsMidConvoSystemMessages")
    if spec.api in _RESPONSES_TRANSCRIPT_APIS:
        developer = (
            spec.reasoning
            and _explicit_compat_flag(spec, "supportsDeveloperRole") is not False
        )
        return TranscriptCompat(
            supports_mid_convo_system_messages=mid_convo,
            supports_additional_tools=_compat_flag(spec, "supportsAdditionalTools"),
            instruction_role="developer" if developer else "system",
        )
    if spec.api in _COMPLETIONS_TRANSCRIPT_APIS:
        developer = spec.reasoning and _completions_developer_role(spec)
        return TranscriptCompat(
            supports_mid_convo_system_messages=mid_convo,
            supports_mid_convo_tool_additions=_compat_flag(
                spec, "supportsMidConvoToolAdditions"
            ),
            instruction_role="developer" if developer else "system",
            requires_thinking_as_text=_compat_flag(spec, "requiresThinkingAsText"),
            requires_reasoning_content=_requires_chat_reasoning_content(spec),
        )
    if spec.api == "anthropic-messages":
        return TranscriptCompat(
            supports_mid_convo_system_messages=mid_convo,
            supports_mid_convo_tool_changes=_compat_flag(
                spec, "supportsMidConvoToolChanges"
            ),
            supports_mid_convo_effort=_compat_flag(spec, "supportsMidConvoEffort"),
        )
    if spec.api == "mistral":
        # Pi ``mistral-conversations``: later messages use ``system``, no
        # tool additions.
        return TranscriptCompat(supports_mid_convo_system_messages=mid_convo)
    return TranscriptCompat()


def resolve_openai_tool_search(spec: NativeModelSpec) -> bool:
    """Resolve Pi's explicit-only ``compat.supportsToolSearch`` flag."""

    compat = spec.compat if isinstance(spec.compat, Mapping) else {}
    explicit = compat.get("supportsToolSearch")
    return explicit if isinstance(explicit, bool) else False


def resolve_responses_prompt_cache(
    spec: NativeModelSpec, base_url: str | None
) -> ResponsesPromptCacheCompat:
    """Resolve Pi's openai-responses prompt-cache compat bits independently.

    Each explicit ``compat`` value wins; otherwise Pi's defaults apply:
    ``sessionAffinityFormat`` is ``openrouter`` for the openrouter provider or
    an ``openrouter.ai`` base URL, else ``openai``; long retention defaults to
    supported; explicit cache mode defaults to off (Pi's generator turns it on
    for OpenAI rows that bill cache writes).
    """

    compat = spec.compat if isinstance(spec.compat, Mapping) else {}
    explicit_format = compat.get("sessionAffinityFormat")
    if isinstance(explicit_format, str):
        # Pi takes any explicit value verbatim; an unknown one falls through
        # to the adapter's ``x-client-request-id``-only branch.
        affinity_format = explicit_format
    elif spec.provider_name == "openrouter" or "openrouter.ai" in (base_url or ""):
        affinity_format = "openrouter"
    else:
        affinity_format = "openai"
    long_retention = compat.get("supportsLongCacheRetention")
    explicit_mode = compat.get("supportsExplicitPromptCacheMode")
    return ResponsesPromptCacheCompat(
        session_affinity_format=affinity_format,
        supports_long_cache_retention=(
            long_retention if isinstance(long_retention, bool) else True
        ),
        supports_explicit_prompt_cache_mode=(
            explicit_mode if isinstance(explicit_mode, bool) else False
        ),
    )


def resolve_anthropic_prompt_cache(
    spec: NativeModelSpec, base_url: str | None
) -> AnthropicPromptCacheCompat:
    """Resolve Pi's anthropic-messages prompt-cache compat bits independently.

    Each explicit ``compat`` value wins; otherwise Pi's defaults apply: long
    retention and tool breakpoints are supported, and session-affinity headers
    (format ``openrouter``) are sent only for the openrouter provider or an
    ``openrouter.ai`` base URL.
    """

    compat = spec.compat if isinstance(spec.compat, Mapping) else {}
    is_openrouter = spec.provider_name == "openrouter" or "openrouter.ai" in (
        base_url or ""
    )
    long_retention = compat.get("supportsLongCacheRetention")
    tools = compat.get("supportsCacheControlOnTools")
    send = compat.get("sendSessionAffinityHeaders")
    explicit_format = compat.get("sessionAffinityFormat")
    return AnthropicPromptCacheCompat(
        supports_long_cache_retention=(
            long_retention if isinstance(long_retention, bool) else True
        ),
        supports_cache_control_on_tools=tools if isinstance(tools, bool) else True,
        send_session_affinity_headers=(
            send if isinstance(send, bool) else is_openrouter
        ),
        session_affinity_format=(
            explicit_format
            if isinstance(explicit_format, str)
            else ("openrouter" if is_openrouter else None)
        ),
    )


_ENV_PLACEHOLDER = re.compile(r"\{([A-Z_][A-Z0-9_]*)\}")


def _resolve_base_url_placeholders(
    base_url: str | None, env: Mapping[str, str]
) -> tuple[str | None, str | None]:
    """Substitute ``{ENV_VAR}`` placeholders in ``base_url`` from ``env``.

    Returns ``(resolved_url, None)`` on success, or ``(None, error)`` if a
    referenced variable is unset (Pi's ``resolveCloudflareBaseUrl`` raises).
    """

    if not base_url or "{" not in base_url:
        return base_url, None
    missing: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        value = env.get(name)
        if not value:
            missing.append(name)
            return ""
        return value

    resolved = _ENV_PLACEHOLDER.sub(_replace, base_url)
    if missing:
        return None, (
            f"{missing[0]} is required for the provider base URL but is not set."
        )
    return resolved, None


# Provider names / base-URL substrings Pi's ``detectCompat`` excludes from
# ``supportsReasoningEffort`` (openai-completions.ts:1079-1119). Each entry is
# ``(provider_names, base_url_substrings)``; a match on either disables
# ``reasoning_effort``.
_NO_REASONING_EFFORT_SIGNALS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("xai",), ("api.x.ai",)),  # isGrok
    (("zai",), ("api.z.ai",)),  # isZai
    (("moonshotai", "moonshotai-cn"), ("api.moonshot.",)),  # isMoonshot
    (("together",), ("api.together.ai", "api.together.xyz")),  # isTogether
    (
        ("cloudflare-ai-gateway",),
        ("gateway.ai.cloudflare.com",),
    ),  # isCloudflareAiGateway
    (("nvidia",), ("integrate.api.nvidia.com",)),  # isNvidia
    (("ant-ling",), ("api.ant-ling.com",)),  # isAntLing
)


def _resolve_thinking_format(spec: NativeModelSpec) -> str:
    """Resolve the model's openai-completions ``thinkingFormat`` (partial port).

    Mirrors Pi's getCompat precedence (explicit ``model.compat.thinkingFormat``
    overrides provider/base-URL detection; openai-completions.ts:1174). Only the
    formats pipy emits a distinct request shape for are detected by name —
    ``openrouter`` (nested ``reasoning``), ``deepseek`` (``thinking`` object),
    ``zai`` (``enable_thinking`` boolean), ``together`` (``reasoning: {enabled}``),
    and ``ant-ling`` (``reasoning: {effort}``); every other model resolves to
    ``"openai"`` (top-level ``reasoning_effort``). The ``qwen`` /
    ``qwen-chat-template`` / ``string-thinking`` formats are also emitted by the
    request-shape block but are **explicit-compat-only** — Pi's ``detectCompat``
    has no ``isQwen``/``isStringThinking`` rung, so they are reached only through
    the explicit ``model.compat.thinkingFormat`` branch above and add no detection
    here.
    The detection order mirrors Pi's ``detectCompat`` ``thinkingFormat`` chain
    (isDeepSeek > isZai > isTogether > isAntLing > isOpenRouter;
    openai-completions.ts:1126-1136), so ``zai`` is tested before ``together``,
    ``together`` before ``ant-ling``, and ``ant-ling`` before ``openrouter`` (a
    collision row matching both ``ant-ling`` and ``openrouter`` resolves to
    ``ant-ling``).
    """

    compat = spec.compat if isinstance(spec.compat, dict) else {}
    explicit = compat.get("thinkingFormat")
    if isinstance(explicit, str):
        return explicit
    provider = (spec.provider_name or "").lower()
    base_url = (spec.base_url or "").lower()
    if provider == "deepseek" or "deepseek.com" in base_url:
        return "deepseek"
    if provider == "zai" or "api.z.ai" in base_url:
        return "zai"
    if (
        provider == "together"
        or "api.together.ai" in base_url
        or "api.together.xyz" in base_url
    ):
        return "together"
    if provider == "ant-ling" or "api.ant-ling.com" in base_url:
        return "ant-ling"
    if provider == "openrouter" or "openrouter.ai" in base_url:
        return "openrouter"
    return "openai"


def _supports_reasoning_effort(spec: NativeModelSpec) -> bool:
    """Whether the model accepts a top-level ``reasoning_effort`` (Pi predicate).

    Mirrors Pi's ``detectCompat`` ``supportsReasoningEffort`` (resolved
    independently of ``thinkingFormat``; openai-completions.ts:1118-1119): an
    explicit ``compat.supportsReasoningEffort`` bool wins, else ``False`` when the
    provider/base URL matches one of Pi's exclusion signals, ``True`` otherwise.
    This is a single bounded predicate, not a full ``detectCompat`` port.
    """

    compat = spec.compat if isinstance(spec.compat, dict) else {}
    explicit = compat.get("supportsReasoningEffort")
    if isinstance(explicit, bool):
        return explicit
    provider = (spec.provider_name or "").lower()
    base_url = (spec.base_url or "").lower()
    for providers, base_urls in _NO_REASONING_EFFORT_SIGNALS:
        if provider in providers or any(part in base_url for part in base_urls):
            return False
    return True


def _openrouter_off_effort(spec: NativeModelSpec) -> str | None:
    """Resolve the OpenRouter off-state ``reasoning.effort`` value, or ``None``.

    Mirrors Pi's ``model.thinkingLevelMap?.off !== null`` gate plus the
    ``?? "none"`` fallback (openai-completions.ts:578-580): an absent ``off`` key
    emits ``"none"``, an explicit ``None`` (Pi ``null``) suppresses the emission,
    and a string value is emitted verbatim. An absent key and a key mapped to
    ``None`` are distinct here, so membership is tested before lookup rather than
    via ``.get`` (which conflates them).
    """

    if "off" not in spec.thinking_level_map:
        return "none"
    return spec.thinking_level_map["off"]


def _string_thinking_off_value(spec: NativeModelSpec) -> str | None:
    """Resolve the string-thinking off-state ``thinking`` value, or ``None``.

    Mirrors Pi's ``model.thinkingLevelMap?.off !== null`` gate plus the
    ``?? "none"`` fallback (openai-completions.ts:599-601): an absent ``off`` key
    emits ``"none"``, an explicit ``None`` (Pi ``null``) suppresses emission, and
    a string value is emitted verbatim.
    """

    if "off" not in spec.thinking_level_map:
        return "none"
    return spec.thinking_level_map["off"]


def _ant_ling_effort(spec: NativeModelSpec, thinking_level: str | None) -> str | None:
    """Resolve the ant-ling on-state ``reasoning.effort`` value, or ``None``.

    Mirrors Pi's ant-ling branch (openai-completions.ts:581-585):
    ``effort = model.thinkingLevelMap?.[options.reasoningEffort]`` emitted only
    when ``typeof effort === "string"``. This is the **raw** map lookup with **no**
    ``?? options.reasoningEffort`` fallback, so it deliberately does NOT reuse
    pipy's ``map_thinking_level`` (which falls back to the requested level when a
    model declares no map). Returns ``None`` — emitting nothing — for the off/unset
    state, a non-reasoning model, an absent ``thinking_level_map``, or a level that
    does not map to a string. ant-ling never consults ``supportsReasoningEffort``.
    """

    if not thinking_level or thinking_level == "off" or not spec.reasoning:
        return None
    level_map = spec.thinking_level_map
    if not level_map:
        return None
    value = level_map.get(thinking_level)
    return value if isinstance(value, str) else None


# API families whose endpoint is the catalog ``base_url`` plus a fixed path
# suffix (Pi delegates this to each provider SDK; pipy's hand-rolled adapters own
# the suffix). The remaining catalog families (Tier 2/3 below, plus codex and
# fake) are built explicitly in :func:`build_provider`.
_ENDPOINT_SUFFIX: dict[str, str] = {
    "openai-completions": "/chat/completions",
    "anthropic-messages": "/v1/messages",
    "openai-responses": "/responses",
    "mistral": "/chat/completions",
}
# Tier 2 families compose their endpoint differently (model-in-path query for
# google, deployment/api-version for azure, account-substituted base for
# cloudflare), so they are built explicitly rather than via _ENDPOINT_SUFFIX.
# Tier 3 IAM families: AWS SigV4 / GCP ADC and the region/project-derived
# endpoint stay self-resolved by the adapter from the environment — catalog
# construction injects model_id + provider_name + merged headers + mapped
# thinking where the body shape is known. Exception: google-vertex also receives
# the forwarded api key so it can use Pi's Vertex Express api-key mode.
#
# ``openai-codex-responses`` is built by :func:`build_openai_codex_provider` (its
# OAuth/SSE transport, settings-derived ``RetryPolicy``/timeout knobs, and
# spec-resolved tool-search/effort are threaded through :class:`ConstructionOptions`
# rather than the catalog auth path), and ``fake`` by :func:`build_fake_provider`;
# both are dispatched at the top of :func:`build_provider` before the auth gate.
_IAM_FAMILIES = frozenset({"amazon-bedrock", "google-vertex"})
_CATALOG_WIRED_FAMILIES = frozenset(
    {
        *_ENDPOINT_SUFFIX,
        "google-generative-ai",
        "azure-openai-responses",
        "cloudflare-workers-ai",
        *_IAM_FAMILIES,
    }
)


def _default_endpoint(api: str) -> str:
    if api == "openai-completions":
        from pipy_harness.native.providers.openai_completions import (
            OPENAI_CHAT_COMPLETIONS_URL,
        )

        return OPENAI_CHAT_COMPLETIONS_URL
    if api == "anthropic-messages":
        from pipy_harness.native.providers.anthropic_messages import (
            ANTHROPIC_MESSAGES_URL,
        )

        return ANTHROPIC_MESSAGES_URL
    if api == "openai-responses":
        from pipy_harness.native.providers.openai_responses import OPENAI_RESPONSES_URL

        return OPENAI_RESPONSES_URL
    from pipy_harness.native.providers.mistral import MISTRAL_CHAT_COMPLETIONS_URL

    return MISTRAL_CHAT_COMPLETIONS_URL


def _endpoint_for(api: str, base_url: str | None) -> str:
    if base_url:
        return base_url.rstrip("/") + _ENDPOINT_SUFFIX[api]
    return _default_endpoint(api)


def build_provider(
    resolved: ResolvedConstruction,
    *,
    spec: NativeModelSpec | None = None,
    thinking_level: str | None = None,
    options: ConstructionOptions | None = None,
    http_client: JsonHTTPClient | None = None,
    environment: Mapping[str, str] | None = None,
) -> ProviderPort:
    """Construct a ``ProviderPort`` from a resolved catalog model.

    Total over every catalog API family: the auth-shaped families are built from
    the resolved auth/headers/thinking, and the two families whose transport is
    self-contained rather than catalog-resolved — ``openai-codex-responses`` (its
    OAuth/SSE transport + settings-derived retry/timeout knobs from ``options``,
    its ``supports_tool_search``/``reasoning_effort`` from ``spec``) and the
    deterministic ``fake`` bootstrap — are constructed directly, before the
    auth gate (they require no resolved api key). For a catalog-wired family whose
    auth resolution FAILED, returns a fail-closed provider that reports the auth
    error (Pi fails closed on ``getApiKeyAndHeaders`` errors rather than silently
    using a different construction). A models.json row naming an unimplemented API
    family raises ``ValueError`` (the former legacy-factory ``raise``).
    """

    if resolved.api == "openai-codex-responses":
        assert spec is not None
        return build_openai_codex_provider(
            spec,
            thinking_level,
            options or ConstructionOptions(),
            extra_headers=resolved.headers,
        )
    if resolved.api == "fake":
        return build_fake_provider(resolved.model_id)
    if resolved.api not in _CATALOG_WIRED_FAMILIES:
        raise ValueError(f"unsupported native provider: {resolved.provider_name}")
    if not resolved.ok:
        return _FailedAuthProvider(
            provider_name=resolved.provider_name,
            model_id=resolved.model_id,
            error=resolved.error or "auth resolution failed",
        )

    return _build_catalog_provider(
        resolved,
        http_client=http_client,
        environment=environment,
        timeout_seconds=(options or ConstructionOptions()).idle_timeout_seconds,
    )


class _HttpClientKwargs(TypedDict):
    """The transport arguments shared by every catalog provider adapter: the
    idle timeout and an optional injected client."""

    timeout_seconds: float | None
    http_client: NotRequired[JsonHTTPClient]


def _adapter_environment(
    environment: Mapping[str, str] | None,
    *,
    azure: bool = False,
    bedrock: bool = False,
) -> Mapping[str, str] | None:
    if environment is None:
        return None
    keys = {"PIPY_CACHE_RETENTION"}
    if azure:
        keys.update(
            {
                "AZURE_OPENAI_BASE_URL",
                "AZURE_OPENAI_RESOURCE_NAME",
                "AZURE_OPENAI_DEPLOYMENT_NAME_MAP",
                "AZURE_OPENAI_API_VERSION",
            }
        )
    if bedrock:
        keys.add("AWS_BEDROCK_FORCE_CACHE")
    return MappingProxyType(
        {key: environment[key] for key in keys if key in environment}
    )


def checkpoint_adapter_defaults(
    resolved: ResolvedConstruction, environment: Mapping[str, str]
) -> dict[str, object]:
    """Project effective adapter defaults through the same pure wire resolvers."""
    values: dict[str, object] = {}
    if resolved.api == "azure-openai-responses":
        from pipy_harness.native.providers.azure_openai_responses import (
            azure_api_version,
            azure_base_url,
            azure_deployment,
        )

        values.update(
            base_url=azure_base_url(resolved.base_url, None, environment),
            deployment=azure_deployment(resolved.model_id, None, environment),
            api_version=azure_api_version(environment),
        )
    if resolved.api in {"openai-responses", "anthropic-messages", "amazon-bedrock"}:
        from pipy_harness.native.providers.openai_prompt_cache import (
            resolve_cache_retention,
        )

        values["cache_retention"] = resolve_cache_retention(None, environment)
    if resolved.api == "amazon-bedrock":
        from pipy_harness.native.providers.bedrock import (
            bedrock_supports_prompt_caching,
        )

        values["prompt_caching"] = bedrock_supports_prompt_caching(
            resolved.model_id, environment
        )
    return values


def _build_catalog_provider(
    resolved: ResolvedConstruction,
    *,
    http_client: JsonHTTPClient | None,
    environment: Mapping[str, str] | None,
    timeout_seconds: float | None,
) -> ProviderPort:
    """Select and construct one authenticated catalog-wired API family."""

    # When ``http_client`` is None each adapter's own default applies.
    http_kwargs: _HttpClientKwargs = {"timeout_seconds": timeout_seconds}
    if http_client is not None:
        http_kwargs["http_client"] = http_client

    if resolved.api == "google-generative-ai":
        from pipy_harness.native.providers.google_generative_ai import (
            GOOGLE_GENERATIVE_AI_ENDPOINT_TEMPLATE,
            GoogleGenerativeAIProvider,
        )

        base = (resolved.base_url or "").rstrip("/")
        template = (
            base + "/v1beta/models/{model}:generateContent?key={key}"
            if base
            else GOOGLE_GENERATIVE_AI_ENDPOINT_TEMPLATE
        )
        return GoogleGenerativeAIProvider(
            model_id=resolved.model_id,
            api_key=resolved.api_key,
            endpoint_template=template,
            provider_name=resolved.provider_name,
            extra_headers=dict(resolved.headers),
            reasoning_effort=resolved.reasoning_effort,
            thinking_disabled=resolved.thinking_disabled,
            **http_kwargs,
        )

    if resolved.api == "azure-openai-responses":
        from pipy_harness.native.providers.azure_openai_responses import (
            AzureOpenAIResponsesProvider,
            azure_api_version,
        )

        return AzureOpenAIResponsesProvider(
            model_id=resolved.model_id,
            environment=_adapter_environment(environment, azure=True),
            api_version=azure_api_version(environment),
            endpoint_url=resolved.base_url,
            api_key=resolved.api_key,
            provider_name=resolved.provider_name,
            extra_headers=dict(resolved.headers),
            reasoning_effort=resolved.reasoning_effort,
            reasoning_summary=resolved.reasoning_summary,
            include_encrypted_reasoning=resolved.include_encrypted_reasoning,
            supports_tool_search=resolved.supports_tool_search,
            supports_mid_convo_system_messages=(
                resolved.transcript.supports_mid_convo_system_messages
            ),
            supports_additional_tools=resolved.transcript.supports_additional_tools,
            instruction_role=resolved.transcript.instruction_role,
            **http_kwargs,
        )

    if resolved.api == "cloudflare-workers-ai":
        from pipy_harness.native.providers.cloudflare import (
            CloudflareWorkersAIProvider,
        )

        endpoint = (resolved.base_url or "").rstrip("/") + "/chat/completions"
        return CloudflareWorkersAIProvider(
            model_id=resolved.model_id,
            api_token=resolved.api_key,
            endpoint=endpoint,
            provider_name=resolved.provider_name,
            extra_headers=dict(resolved.headers),
            reasoning_effort=resolved.reasoning_effort,
            supports_mid_convo_system_messages=(
                resolved.transcript.supports_mid_convo_system_messages
            ),
            supports_mid_convo_tool_additions=(
                resolved.transcript.supports_mid_convo_tool_additions
            ),
            instruction_role=resolved.transcript.instruction_role,
            requires_thinking_as_text=resolved.transcript.requires_thinking_as_text,
            requires_reasoning_content=resolved.transcript.requires_reasoning_content,
            **http_kwargs,
        )

    if resolved.api in _IAM_FAMILIES:
        return _build_iam_provider(resolved, http_kwargs, environment)

    endpoint = _endpoint_for(resolved.api, resolved.base_url)
    if resolved.api == "openai-completions":
        from pipy_harness.native.providers.openai_completions import (
            OpenAIChatCompletionsProvider,
            openai_completions_http_client,
        )

        client = (
            http_client if http_client is not None else openai_completions_http_client()
        )
        return OpenAIChatCompletionsProvider(
            model_id=resolved.model_id,
            api_key=resolved.api_key,
            http_client=client,
            timeout_seconds=timeout_seconds,
            endpoint=endpoint,
            provider_name=resolved.provider_name,
            extra_headers=dict(resolved.headers),
            extra_body=dict(resolved.body_extra),
            reasoning_effort=resolved.reasoning_effort,
            supports_mid_convo_system_messages=(
                resolved.transcript.supports_mid_convo_system_messages
            ),
            supports_mid_convo_tool_additions=(
                resolved.transcript.supports_mid_convo_tool_additions
            ),
            instruction_role=resolved.transcript.instruction_role,
            requires_thinking_as_text=resolved.transcript.requires_thinking_as_text,
            requires_reasoning_content=resolved.transcript.requires_reasoning_content,
        )

    if resolved.api == "anthropic-messages":
        from pipy_harness.native.providers.anthropic_messages import AnthropicProvider

        return AnthropicProvider(
            model_id=resolved.model_id,
            environment=_adapter_environment(environment),
            api_key=resolved.api_key,
            endpoint=endpoint,
            provider_name=resolved.provider_name,
            extra_headers=dict(resolved.headers),
            reasoning_effort=resolved.reasoning_effort,
            thinking_disabled=resolved.thinking_disabled,
            force_adaptive_thinking=resolved.force_adaptive_thinking,
            supports_mid_convo_system_messages=(
                resolved.transcript.supports_mid_convo_system_messages
            ),
            supports_mid_convo_tool_changes=(
                resolved.transcript.supports_mid_convo_tool_changes
            ),
            supports_mid_convo_effort=resolved.transcript.supports_mid_convo_effort,
            **_output_limit_kwargs(resolved),
            **_anthropic_prompt_cache_kwargs(resolved.anthropic_prompt_cache),
            **http_kwargs,
        )

    if resolved.api == "openai-responses":
        from pipy_harness.native.providers.openai_responses import (
            OpenAIResponsesProvider,
        )

        return OpenAIResponsesProvider(
            model_id=resolved.model_id,
            environment=_adapter_environment(environment),
            api_key=resolved.api_key,
            endpoint=endpoint,
            base_url=resolved.base_url,
            provider_name=resolved.provider_name,
            extra_headers=dict(resolved.headers),
            reasoning_effort=resolved.reasoning_effort,
            reasoning_summary=resolved.reasoning_summary,
            include_encrypted_reasoning=resolved.include_encrypted_reasoning,
            supports_tool_search=resolved.supports_tool_search,
            supports_mid_convo_system_messages=(
                resolved.transcript.supports_mid_convo_system_messages
            ),
            supports_additional_tools=resolved.transcript.supports_additional_tools,
            instruction_role=resolved.transcript.instruction_role,
            **_responses_prompt_cache_kwargs(resolved.responses_prompt_cache),
            **http_kwargs,
        )

    from pipy_harness.native.providers.mistral import MistralProvider

    return MistralProvider(
        model_id=resolved.model_id,
        api_key=resolved.api_key,
        endpoint=endpoint,
        provider_name=resolved.provider_name,
        extra_headers=dict(resolved.headers),
        reasoning_effort=resolved.reasoning_effort,
        supports_mid_convo_system_messages=(
            resolved.transcript.supports_mid_convo_system_messages
        ),
        **http_kwargs,
    )


def _output_limit_kwargs(resolved: ResolvedConstruction) -> dict[str, Any]:
    if resolved.max_tokens is None:
        return {}
    return {
        "max_tokens": resolved.max_tokens,
        "context_window": resolved.context_window,
    }


def _responses_prompt_cache_kwargs(
    compat: ResponsesPromptCacheCompat | None,
) -> dict[str, Any]:
    resolved = compat if compat is not None else ResponsesPromptCacheCompat()
    return {
        "session_affinity_format": resolved.session_affinity_format,
        "supports_long_cache_retention": resolved.supports_long_cache_retention,
        "supports_explicit_prompt_cache_mode": (
            resolved.supports_explicit_prompt_cache_mode
        ),
    }


def _anthropic_prompt_cache_kwargs(
    compat: AnthropicPromptCacheCompat | None,
) -> dict[str, Any]:
    if compat is None:
        return {}
    return {
        "supports_long_cache_retention": compat.supports_long_cache_retention,
        "supports_cache_control_on_tools": compat.supports_cache_control_on_tools,
        "send_session_affinity_headers": compat.send_session_affinity_headers,
        "session_affinity_format": compat.session_affinity_format,
    }


def _build_iam_provider(
    resolved: ResolvedConstruction,
    http_kwargs: _HttpClientKwargs,
    environment: Mapping[str, str] | None = None,
) -> ProviderPort:
    """Construct a Tier 3 IAM/OAuth adapter from a resolved catalog model.

    For **bedrock**, the AWS SigV4 credentials and the region-derived endpoint
    stay self-resolved by the adapter (they are not api keys), so
    ``resolved.api_key`` is intentionally not forwarded.

    For **google-vertex**, the resolved api key IS forwarded: Pi supports a
    Vertex Express API key (``GOOGLE_CLOUD_API_KEY``), and the adapter uses it
    when present (global host + ``x-goog-api-key``), otherwise falls back to its
    ADC bearer path. Forwarding the ``<authenticated>`` ambient sentinel is safe
    — the adapter's ``_resolve_express_api_key`` rejects placeholders, mirroring
    Pi forwarding ``getEnvApiKey()`` into ``options.apiKey`` and filtering it in
    ``resolveApiKey``. Only the model id, provider name, merged headers (and the
    mapped thinking effort for families whose body shape is known) are otherwise
    injected. Vertex receives the resolved ``reasoning_effort``/``thinking_disabled``
    so it emits Pi's per-model ``generationConfig.thinkingConfig``; bedrock does
    not (it carries thinking in its own adaptive body keys).
    """

    if resolved.api == "amazon-bedrock":
        from pipy_harness.native.providers.bedrock import (
            AmazonBedrockProvider,
            bedrock_environment,
        )

        return AmazonBedrockProvider(
            model_id=resolved.model_id,
            environment=_adapter_environment(environment, bedrock=True),
            provider_name=resolved.provider_name,
            extra_headers=dict(resolved.headers),
            reasoning_effort=resolved.reasoning_effort,
            **_output_limit_kwargs(resolved),
            **({} if environment is None else bedrock_environment(environment)),
            **http_kwargs,
        )

    from pipy_harness.native.providers.google_vertex import (
        GoogleVertexProvider,
        vertex_environment,
    )

    return GoogleVertexProvider(
        model_id=resolved.model_id,
        api_key=resolved.api_key,
        provider_name=resolved.provider_name,
        extra_headers=dict(resolved.headers),
        reasoning_effort=resolved.reasoning_effort,
        thinking_disabled=resolved.thinking_disabled,
        **({} if environment is None else vertex_environment(environment)),
        **http_kwargs,
    )


def build_openai_codex_provider(
    spec: NativeModelSpec,
    thinking_level: str | None,
    options: ConstructionOptions,
    *,
    extra_headers: Mapping[str, str] | None = None,
) -> ProviderPort:
    """Construct the ``openai-codex-responses`` adapter (catalog spec + options).

    Codex is not built from the resolved catalog auth: its OAuth/SSE transport
    and settings-derived retry/idle-timeout/websocket knobs come from
    ``options``, and its ``supports_tool_search``/``reasoning_effort`` are
    resolved from ``spec`` directly (``resolve_responses_reasoning``
    clamp-then-maps the stored thinking level, including Pi's off-state effort;
    ``resolve_openai_tool_search`` reads the explicit
    ``compat.supportsToolSearch`` bit). Field order and value derivation exactly
    reproduce the former legacy-factory build plus the ``_apply_codex_catalog_options``
    injection, so the codex request bytes are unchanged.
    """

    from pipy_harness.native.openai_codex_provider import OpenAICodexResponsesProvider
    from pipy_harness.native.thinking import resolve_responses_reasoning

    codex_options: dict[str, Any] = {
        "model_id": spec.model_id,
        "extra_headers": dict(extra_headers or {}),
        "timeout_seconds": options.idle_timeout_seconds,
        "transport": options.openai_codex_transport,
        "websocket_connect_timeout_seconds": (
            options.openai_codex_websocket_connect_timeout_seconds
        ),
        "supports_tool_search": resolve_openai_tool_search(spec),
    }
    transcript = resolve_transcript_compat(spec)
    codex_options["supports_mid_convo_system_messages"] = (
        transcript.supports_mid_convo_system_messages
    )
    codex_options["supports_additional_tools"] = transcript.supports_additional_tools
    codex_options["instruction_role"] = transcript.instruction_role
    effort, off_state = resolve_responses_reasoning(spec, thinking_level)
    if off_state:
        codex_options["reasoning_off"] = True
    if effort is not None:
        codex_options["reasoning_effort"] = effort
    if options.retry_policy is not None:
        codex_options["retry_policy"] = options.retry_policy
    return OpenAICodexResponsesProvider(**codex_options)


def build_fake_provider(model_id: str) -> ProviderPort:
    """Construct the deterministic bootstrap fake (both variants).

    ``fake-tools`` (:data:`AUTOMATION_FAKE_MODEL_ID`) yields the streaming,
    tool-capable ``AutomationFakeProvider`` used by the headless automation
    surfaces and the offline conformance gate; every other id yields the inert
    ``FakeNativeProvider`` (defaulting to the ``fake`` provider's registry model),
    byte-for-byte as the former legacy factory did.
    """

    from pipy_harness.native.fake import (
        AUTOMATION_FAKE_MODEL_ID,
        AutomationFakeProvider,
        FakeNativeProvider,
    )
    from pipy_harness.native.provider_registry import DEFAULT_NATIVE_MODELS

    if model_id == AUTOMATION_FAKE_MODEL_ID:
        return AutomationFakeProvider(model_id=model_id)
    return FakeNativeProvider(model_id=model_id or DEFAULT_NATIVE_MODELS["fake"])


def build_builtin_provider(
    selection: NativeModelSelection,
    options: ConstructionOptions,
) -> ProviderPort:
    """Construct a built-in provider that has no catalog spec (ds4).

    Reached only when catalog resolution yields no spec — the sole such built-in
    is ds4 (a local ``models.json``-less DeepSeek server; the built-in catalog
    deliberately omits it). A ds4 model already declared through ``models.json``
    resolves to an ``openai-completions`` spec and is catalog-constructed instead;
    this by-name path covers the bare ``--native-provider ds4`` selection. Any
    other unknown provider raises ``ValueError`` (the former legacy-factory
    ``raise``).
    """

    if selection.provider_name == "ds4":
        from pipy_harness.native.providers.ds4 import Ds4ChatCompletionsProvider

        return Ds4ChatCompletionsProvider(
            model_id=selection.model_id,
            timeout_seconds=options.idle_timeout_seconds,
        )
    raise ValueError(f"unsupported native provider: {selection.provider_name}")


@dataclass(frozen=True, slots=True)
class PerRequestOAuthProvider:
    """Catalog provider whose OAuth token is refreshed before every request.

    Pi resolves auth per request (``auth/resolve.ts``); pipy binds a provider
    across turns, and a Copilot token lives about 30 minutes. This wrapper
    keeps the owner-thread :class:`ResolvedConstruction` plus a detached
    snapshot of the stored credential. ``complete`` may run on a worker thread,
    so it never reads the ``AuthStore`` or re-runs :func:`resolve_construction`:
    it asks the lock-protected ``credentials`` cache for a fresh credential and
    rebuilds the adapter with that token and its base URL. ``auth_header``
    records models.json ``authHeader: true``, whose generated
    ``Authorization`` header is regenerated from the fresh token.
    """

    resolved: ResolvedConstruction
    spec: NativeModelSpec
    credential: Mapping[str, object] = field(repr=False)
    credentials: OAuthCredentialCache = field(repr=False)
    thinking_level: str | None = None
    options: ConstructionOptions | None = None
    auth_header: bool = False
    http_client: JsonHTTPClient | None = field(default=None, repr=False)
    environment: Mapping[str, str] | None = field(
        default=None, kw_only=True, repr=False
    )
    supports_tool_calls: bool = True

    @property
    def name(self) -> str:
        return self.resolved.provider_name

    @property
    def model_id(self) -> str:
        return self.resolved.model_id

    @property
    def supports_mid_convo_system_messages(self) -> bool:
        """The rebuilt adapter's compat, so requests carry system messages."""

        return self.resolved.transcript.supports_mid_convo_system_messages

    def _fresh_construction(self) -> ResolvedConstruction | _FailedAuthProvider:
        try:
            fresh = self.credentials.fresh(self.resolved.provider_name, self.credential)
        except OAuthError as exc:
            return self._failed(
                f"OAuth refresh failed for {self.resolved.provider_name}.",
                retryable=exc.retryable,
            )
        oauth = _oauth_request_auth(
            self.resolved.provider_name, fresh, None, self.resolved.base_url
        )
        if oauth is None:
            return self._failed(f"No OAuth provider for {self.resolved.provider_name}.")
        headers = dict(self.resolved.headers)
        if self.auth_header:
            headers["Authorization"] = f"Bearer {oauth.api_key}"
        return replace(
            self.resolved,
            api_key=oauth.api_key,
            base_url=oauth.base_url,
            headers=headers,
        )

    def _failed(self, error: str, *, retryable: bool = False) -> _FailedAuthProvider:
        return _FailedAuthProvider(
            provider_name=self.name,
            model_id=self.model_id,
            error=error,
            retryable=retryable,
        )

    def complete(
        self,
        request: ProviderRequest,
        *,
        stream_sink: StreamChunkSink | None = None,
        reasoning_sink: StreamChunkSink | None = None,
        cancel_token: CancelToken | None = None,
    ) -> ProviderResult:
        resolved: ResolvedConstruction | _FailedAuthProvider = self.resolved
        if self.resolved.ok:
            resolved = self._fresh_construction()
        provider: ProviderPort
        if isinstance(resolved, _FailedAuthProvider):
            provider = resolved
        else:
            provider = build_provider(
                resolved,
                spec=self.spec,
                thinking_level=self.thinking_level,
                options=self.options,
                http_client=self.http_client,
                environment=self.environment,
            )
        return provider.complete(
            request,
            stream_sink=stream_sink,
            reasoning_sink=reasoning_sink,
            cancel_token=cancel_token,
        )


@dataclass(frozen=True, slots=True)
class _FailedAuthProvider:
    """Fail-closed provider for a catalog-wired model whose auth did not resolve.

    Keeps the catalog selection bound (no silent fallback to a different
    construction) and surfaces the auth error on use. ``error`` is already a
    Pi-shaped message ("No API key found for ...") and carries no secret.
    """

    provider_name: str
    model_id: str
    error: str
    supports_tool_calls: bool = True
    # A login server that could not be reached, not a refused login.
    retryable: bool = False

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
        from pipy_harness.native._provider_helpers import (
            failed_provider_result,
            utc_now,
        )

        del stream_sink, reasoning_sink, cancel_token
        return failed_provider_result(
            request,
            provider_name=self.provider_name,
            started_at=utc_now(),
            error_type="CatalogAuthError",
            error_message=self.error,
            metadata={"retryable": True} if self.retryable else None,
        )


@dataclass(frozen=True, slots=True)
class ExtensionProviderBuildResult:
    """Bounded result from constructing an extension provider factory."""

    port: object | None
    diagnostic: str | None = None


def build_extension_provider_port(
    registered: RegisteredProvider,
    *,
    model_id: str | None = None,
) -> object | None:
    """Build a `ProviderPort` from a registered extension provider.

    Calls the provider's `factory(ProviderContext)`. A factory that raises
    (or returns nothing) yields `None` rather than crashing the caller, so
    a bad provider is bounded. `KeyboardInterrupt` / `SystemExit`
    propagate.
    """

    return try_build_extension_provider_port(registered, model_id=model_id).port


def try_build_extension_provider_port(
    registered: RegisteredProvider,
    *,
    model_id: str | None = None,
) -> ExtensionProviderBuildResult:
    """Build a provider and keep a safe diagnostic when its factory fails."""

    provider = registered.provider
    context = ProviderContext(
        provider_name=provider.name,
        default_model=provider.default_model,
        model_id=model_id or provider.default_model or provider.models[0],
    )
    try:
        port = provider.factory(context)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:  # noqa: BLE001 - bound a bad provider factory
        return ExtensionProviderBuildResult(port=None, diagnostic=_safe_diagnostic(exc))
    return ExtensionProviderBuildResult(port=port)


def checkpoint_construction_semantics(
    resolved: ResolvedConstruction,
    spec: NativeModelSpec,
    thinking_level: str | None,
) -> dict[str, object]:
    """Nonsecret projection of this owner's actual adapter policy.

    Headers, endpoints and arbitrary body routing deliberately stay private.
    Codex reads its effort directly from spec, so use that same resolver here.
    """
    transcript = resolved.transcript
    effort, off = resolved.reasoning_effort, False
    if resolved.api == "openai-codex-responses":
        from pipy_harness.native.thinking import resolve_responses_reasoning

        effort, off = resolve_responses_reasoning(spec, thinking_level)
    responses = resolved.responses_prompt_cache
    anthropic = resolved.anthropic_prompt_cache
    return {
        "reasoning_effort": effort,
        "reasoning_off": off,
        "reasoning_summary": resolved.reasoning_summary,
        "include_encrypted_reasoning": resolved.include_encrypted_reasoning,
        "thinking_disabled": resolved.thinking_disabled,
        "force_adaptive_thinking": resolved.force_adaptive_thinking,
        "supports_tool_search": (
            resolve_openai_tool_search(spec)
            if resolved.api == "openai-codex-responses"
            else resolved.supports_tool_search
        ),
        "transcript": {
            "supports_mid_convo_system_messages": transcript.supports_mid_convo_system_messages,
            "supports_additional_tools": transcript.supports_additional_tools,
            "supports_mid_convo_tool_additions": transcript.supports_mid_convo_tool_additions,
            "supports_mid_convo_tool_changes": transcript.supports_mid_convo_tool_changes,
            "supports_mid_convo_effort": transcript.supports_mid_convo_effort,
            "instruction_role": transcript.instruction_role,
            "requires_thinking_as_text": transcript.requires_thinking_as_text,
            "requires_reasoning_content": transcript.requires_reasoning_content,
        },
        "responses_cache": None
        if responses is None
        else {
            "session_affinity_format": responses.session_affinity_format,
            "supports_long_cache_retention": responses.supports_long_cache_retention,
            "supports_explicit_prompt_cache_mode": responses.supports_explicit_prompt_cache_mode,
        },
        "anthropic_cache": None
        if anthropic is None
        else {
            "supports_long_cache_retention": anthropic.supports_long_cache_retention,
            "supports_cache_control_on_tools": anthropic.supports_cache_control_on_tools,
            "send_session_affinity_headers": anthropic.send_session_affinity_headers,
            "session_affinity_format": anthropic.session_affinity_format,
        },
    }


def checkpoint_iam_target(
    resolved: ResolvedConstruction, env: Mapping[str, str]
) -> object:
    """Private exact target/mode, using adapter-owned defaults and key filtering."""
    if resolved.api == "amazon-bedrock":
        from pipy_harness.native.providers.bedrock import bedrock_environment

        return {"region": bedrock_environment(env)["region"]}
    if resolved.api == "google-vertex":
        from pipy_harness.native.providers.google_vertex import (
            resolve_vertex_express_api_key,
            vertex_environment,
        )

        if resolve_vertex_express_api_key(resolved.api_key) is not None:
            return {"mode": "express"}
        target = vertex_environment(env)
        return {
            "mode": "adc",
            "project_id": target["project_id"],
            "location": target["location"],
        }
    return None
