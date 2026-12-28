"""Tests for catalog-driven provider construction reaching real requests.

Covers spec item 18: a custom models.json provider/model runs a real (fake-HTTP)
turn whose request uses the catalog baseUrl, model id, resolved auth, merged
headers, routing, and mapped thinking.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native import ProviderRequest
from pipy_harness.native.auth_store import AuthStore, ProviderAuthRequestConfig
from pipy_harness.native.catalog import NativeModelCost, NativeModelSpec
from pipy_harness.native.provider_construction import (
    build_provider,
    resolve_construction,
)
from pipy_harness.native.providers.openai_completions import (
    JsonResponse,
    OpenAIChatCompletionsProvider,
)


class CapturingHTTPClient:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Mapping[str, Any],
        timeout_seconds: float | None,
        cancel_token: object = None,
    ) -> JsonResponse:
        self.requests.append({"url": url, "headers": dict(headers), "body": dict(body)})
        return JsonResponse(
            status_code=200,
            body={
                "object": "chat.completion",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "OK"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                },
            },
        )


def _request(tmp_path: Path) -> ProviderRequest:
    return ProviderRequest(
        system_prompt="SYS",
        user_prompt="hello",
        provider_name="ds4",
        model_id="deepseek-v4-flash",
        cwd=tmp_path,
    )


# ---- Slice A: the completions adapter carries catalog request config -------


def test_adapter_uses_catalog_endpoint_model_auth(tmp_path):
    http = CapturingHTTPClient()
    provider = OpenAIChatCompletionsProvider(
        model_id="deepseek-v4-flash",
        api_key="catalog-key",
        http_client=http,
        endpoint="http://127.0.0.1:8000/v1/chat/completions",
        provider_name="ds4",
    )
    result = provider.complete(_request(tmp_path))
    assert result.final_text == "OK"
    sent = http.requests[-1]
    assert sent["url"] == "http://127.0.0.1:8000/v1/chat/completions"
    assert sent["body"]["model"] == "deepseek-v4-flash"
    assert sent["headers"]["Authorization"] == "Bearer catalog-key"


def test_adapter_merges_extra_headers(tmp_path):
    http = CapturingHTTPClient()
    provider = OpenAIChatCompletionsProvider(
        model_id="m",
        api_key="k",
        http_client=http,
        endpoint="http://h/v1/chat/completions",
        extra_headers={"X-Org": "org-123", "X-Beta": "on"},
    )
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["headers"]["X-Org"] == "org-123"
    assert sent["headers"]["X-Beta"] == "on"
    # api_key still wins the Authorization header
    assert sent["headers"]["Authorization"] == "Bearer k"


def test_adapter_merges_routing_into_body(tmp_path):
    http = CapturingHTTPClient()
    provider = OpenAIChatCompletionsProvider(
        model_id="m",
        api_key="k",
        http_client=http,
        endpoint="http://h/v1/chat/completions",
        extra_body={"provider": {"order": ["fireworks"], "data_collection": "deny"}},
    )
    provider.complete(_request(tmp_path))
    body = http.requests[-1]["body"]
    assert body["provider"] == {"order": ["fireworks"], "data_collection": "deny"}


def test_adapter_sends_reasoning_effort(tmp_path):
    http = CapturingHTTPClient()
    provider = OpenAIChatCompletionsProvider(
        model_id="m",
        api_key="k",
        http_client=http,
        endpoint="http://h/v1/chat/completions",
        reasoning_effort="high",
    )
    provider.complete(_request(tmp_path))
    assert http.requests[-1]["body"]["reasoning_effort"] == "high"


def test_adapter_omits_reasoning_effort_when_unset(tmp_path):
    http = CapturingHTTPClient()
    provider = OpenAIChatCompletionsProvider(
        model_id="m",
        api_key="k",
        http_client=http,
        endpoint="http://h/v1/chat/completions",
    )
    provider.complete(_request(tmp_path))
    assert "reasoning_effort" not in http.requests[-1]["body"]


def test_adapter_no_secret_in_result_metadata(tmp_path):
    http = CapturingHTTPClient()
    provider = OpenAIChatCompletionsProvider(
        model_id="m",
        api_key="SUPER-SECRET",
        http_client=http,
        endpoint="http://h/v1/chat/completions",
        extra_headers={"X-Secret": "HDR-SECRET"},
    )
    result = provider.complete(_request(tmp_path))
    serialized = json.dumps(
        {
            "final_text": result.final_text,
            "metadata": result.metadata,
            "model_id": result.model_id,
            "provider": result.provider_name,
        }
    )
    assert "SUPER-SECRET" not in serialized
    assert "HDR-SECRET" not in serialized
    assert "Bearer" not in serialized


# ---- Slice B: catalog -> adapter construction ------------------------------


def _ds4_spec() -> NativeModelSpec:
    return NativeModelSpec(
        provider_name="ds4",
        model_id="deepseek-v4-flash",
        display_name="DeepSeek V4 Flash",
        api="openai-completions",
        base_url="http://127.0.0.1:8000/v1",
        reasoning=True,
        thinking_level_map={"high": "high", "low": "low"},
        cost=NativeModelCost(),
    )


def test_resolve_construction_uses_models_json_auth(tmp_path):
    resolved = resolve_construction(
        _ds4_spec(),
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key=None,
        models_json_auth=ProviderAuthRequestConfig(api_key="local-key"),
        thinking_level=None,
    )
    assert resolved.ok
    assert resolved.base_url == "http://127.0.0.1:8000/v1"
    assert resolved.model_id == "deepseek-v4-flash"
    assert resolved.api == "openai-completions"
    assert resolved.api_key == "local-key"


def test_resolve_construction_runtime_api_key_wins(tmp_path):
    store = AuthStore(path=tmp_path / "auth.json")
    store.set("ds4", {"type": "api_key", "key": "stored"})
    resolved = resolve_construction(
        _ds4_spec(),
        store=store,
        env={},
        runtime_api_key="runtime-wins",
        models_json_auth=ProviderAuthRequestConfig(api_key="local-key"),
        thinking_level=None,
    )
    assert resolved.api_key == "runtime-wins"


def test_resolve_construction_maps_thinking(tmp_path):
    resolved = resolve_construction(
        _ds4_spec(),
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key=None,
        models_json_auth=ProviderAuthRequestConfig(api_key="k"),
        thinking_level="high",
    )
    assert resolved.reasoning_effort == "high"


def test_resolve_construction_carries_routing_and_headers(tmp_path):
    spec = NativeModelSpec(
        provider_name="openrouter",
        model_id="moonshotai/kimi-k2.6",
        display_name="Kimi",
        api="openai-completions",
        base_url="https://openrouter.ai/api/v1",
        headers={"X-Title": "pipy"},
        compat={"openRouterRouting": {"order": ["fireworks"]}},
        cost=NativeModelCost(),
    )
    resolved = resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"OPENROUTER_API_KEY": "or-key"},
        runtime_api_key=None,
        models_json_auth=None,
        thinking_level=None,
    )
    assert resolved.body_extra["provider"] == {"order": ["fireworks"]}
    assert resolved.headers.get("X-Title") == "pipy"
    assert resolved.api_key == "or-key"


def test_build_provider_constructs_completions_adapter_from_catalog(tmp_path):
    resolved = resolve_construction(
        _ds4_spec(),
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key=None,
        models_json_auth=ProviderAuthRequestConfig(api_key="local-key"),
        thinking_level="high",
    )
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["url"] == "http://127.0.0.1:8000/v1/chat/completions"
    assert sent["body"]["model"] == "deepseek-v4-flash"
    assert sent["headers"]["Authorization"] == "Bearer local-key"
    assert sent["body"]["reasoning_effort"] == "high"


def test_openrouter_thinking_uses_nested_reasoning_effort(tmp_path):
    spec = NativeModelSpec(
        provider_name="openrouter",
        model_id="moonshotai/kimi-k2.6",
        display_name="Kimi",
        api="openai-completions",
        base_url="https://openrouter.ai/api/v1",
        reasoning=True,
        thinking_level_map={"high": "high"},
        cost=NativeModelCost(),
    )
    resolved = resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"OPENROUTER_API_KEY": "k"},
        runtime_api_key=None,
        models_json_auth=None,
        thinking_level="high",
    )
    # OpenRouter normalises reasoning into a nested object, not reasoning_effort.
    assert resolved.reasoning_effort is None
    assert resolved.body_extra["reasoning"] == {"effort": "high"}


def _openrouter_spec(**over: Any) -> NativeModelSpec:
    base: dict[str, Any] = dict(
        provider_name="openrouter",
        model_id="moonshotai/kimi-k2.6",
        display_name="Kimi",
        api="openai-completions",
        base_url="https://openrouter.ai/api/v1",
        reasoning=True,
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)


def _resolve_or(spec: NativeModelSpec, tmp_path: Path, thinking_level):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"OPENROUTER_API_KEY": "k"},
        runtime_api_key=None,
        models_json_auth=None,
        thinking_level=thinking_level,
    )


def test_openrouter_off_state_emits_none_effort(tmp_path):
    # A reasoning-capable OpenRouter model with thinking off/unset and no explicit
    # off mapping disables reasoning at the router via reasoning.effort = "none"
    # (Pi openai-completions.ts:578-580), matching the shipped anthropic
    # thinking:{type:"disabled"} off-state pattern.
    resolved = _resolve_or(_openrouter_spec(), tmp_path, None)
    assert resolved.reasoning_effort is None
    assert resolved.body_extra["reasoning"] == {"effort": "none"}


def test_openrouter_off_state_skipped_for_non_reasoning_model(tmp_path):
    # Pi gates the whole branch on model.reasoning; a non-reasoning OpenRouter row
    # emits no reasoning key.
    resolved = _resolve_or(_openrouter_spec(reasoning=False), tmp_path, None)
    assert "reasoning" not in resolved.body_extra


def test_openrouter_off_state_explicit_null_off_suppresses_emission(tmp_path):
    # thinkingLevelMap.off === null suppresses the off emission entirely.
    spec = _openrouter_spec(thinking_level_map={"high": "high", "off": None})
    resolved = _resolve_or(spec, tmp_path, None)
    assert "reasoning" not in resolved.body_extra


def test_openrouter_off_state_uses_mapped_off_value(tmp_path):
    # A string off mapping is emitted verbatim (thinkingLevelMap.off ?? "none").
    spec = _openrouter_spec(thinking_level_map={"high": "high", "off": "minimal"})
    resolved = _resolve_or(spec, tmp_path, None)
    assert resolved.body_extra["reasoning"] == {"effort": "minimal"}


def test_openrouter_unsupported_level_does_not_emit_off_state(tmp_path):
    # An unsupported level clamps away (map_thinking_level -> None) but the raw
    # level is neither None nor "off"; Pi treats that as still-thinking-and-clamp,
    # so the off-state branch must not fire.
    spec = _openrouter_spec(thinking_level_map={"high": "high"})
    resolved = _resolve_or(spec, tmp_path, "medium")
    assert "reasoning" not in resolved.body_extra


def test_openrouter_off_state_reaches_request_body(tmp_path):
    # The off-state is itself a request-shape field to match: like the anthropic
    # thinking:{type:"disabled"} off-state, the OpenRouter reasoning:{effort:"none"}
    # disable must survive end-to-end onto the wire through the completions
    # adapter's extra_body plumbing, not merely sit in resolved.body_extra. Mirror
    # test_anthropic_disabled_thinking_when_reasoning_model_off at the adapter
    # boundary so a regression in build_provider's extra_body wiring is caught.
    for thinking_level in (None, "off"):
        resolved = _resolve_or(_openrouter_spec(), tmp_path, thinking_level)
        http = CapturingHTTPClient()
        build_provider(resolved, http_client=http).complete(_request(tmp_path))
        assert http.requests[-1]["body"]["reasoning"] == {"effort": "none"}


def test_openrouter_unsupported_level_emits_no_reasoning_on_wire(tmp_path):
    # The clamped-away level must also stay off the wire, not just out of
    # body_extra: Pi treats it as still-thinking-and-clamp, so no reasoning key is
    # sent for the off-state. (No reasoning_effort either, since map_thinking_level
    # returned None.)
    spec = _openrouter_spec(thinking_level_map={"high": "high"})
    resolved = _resolve_or(spec, tmp_path, "medium")
    http = CapturingHTTPClient()
    build_provider(resolved, http_client=http).complete(_request(tmp_path))
    body = http.requests[-1]["body"]
    assert "reasoning" not in body
    assert "reasoning_effort" not in body


@pytest.mark.parametrize(
    "thinking_format",
    ("zai", "qwen", "qwen-chat-template", "deepseek", "together"),
)
def test_non_reasoning_gated_formats_fall_back_to_top_level_effort(
    tmp_path: Path, thinking_format: str
) -> None:
    spec = NativeModelSpec(
        provider_name="custom",
        model_id="mapped-non-reasoner",
        display_name="Mapped Non-Reasoner",
        api="openai-completions",
        base_url="https://custom.example/v1",
        reasoning=False,
        thinking_level_map={"high": "mapped-high"},
        compat={"thinkingFormat": thinking_format},
        cost=NativeModelCost(),
    )
    resolved = resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key="k",
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        thinking_level="high",
    )
    assert resolved.reasoning_effort == "mapped-high"
    assert resolved.body_extra == {}


def _deepseek_spec(**over: Any) -> NativeModelSpec:
    base: dict[str, Any] = dict(
        provider_name="deepseek",
        model_id="deepseek-reasoner",
        display_name="DeepSeek Reasoner",
        api="openai-completions",
        base_url="https://api.deepseek.com/v1",
        reasoning=True,
        thinking_level_map={"high": "high"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)


def _resolve_ds(spec: NativeModelSpec, tmp_path: Path, thinking_level):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"DEEPSEEK_API_KEY": "k"},
        runtime_api_key="k",
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        thinking_level=thinking_level,
    )


def test_deepseek_on_state_emits_thinking_enabled_and_reasoning_effort(tmp_path):
    # Pi deepseek format (openai-completions.ts:565-570): a reasoning-capable model
    # with an active level sets thinking:{type:"enabled"} AND (supportsReasoningEffort
    # is true for DeepSeek) the top-level reasoning_effort.
    resolved = _resolve_ds(_deepseek_spec(), tmp_path, "high")
    assert resolved.body_extra["thinking"] == {"type": "enabled"}
    assert resolved.reasoning_effort == "high"


def test_deepseek_off_state_emits_thinking_disabled_without_effort(tmp_path):
    # Off/unset on a reasoning DeepSeek model is the Pi-forced explicit disable:
    # thinking:{type:"disabled"} and no reasoning_effort.
    for thinking_level in (None, "off"):
        resolved = _resolve_ds(_deepseek_spec(), tmp_path, thinking_level)
        assert resolved.body_extra["thinking"] == {"type": "disabled"}
        assert resolved.reasoning_effort is None


def test_deepseek_thinking_skipped_for_non_reasoning_model(tmp_path):
    # Pi gates the whole branch on model.reasoning; a non-reasoning DeepSeek row
    # emits neither the thinking object nor reasoning_effort.
    resolved = _resolve_ds(_deepseek_spec(reasoning=False), tmp_path, None)
    assert "thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_deepseek_unsupported_level_emits_neither(tmp_path):
    # An unsupported level clamps to None (pipy does not clamp like Pi); the raw
    # level is neither None nor "off", so neither the on-state nor the off-state
    # fires (matching the openrouter still-thinking-and-clamp divergence).
    resolved = _resolve_ds(_deepseek_spec(), tmp_path, "medium")
    assert "thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_deepseek_explicit_unsupported_reasoning_effort_omits_effort(tmp_path):
    # supportsReasoningEffort is resolved independently of thinkingFormat. An
    # explicit compat.supportsReasoningEffort=False keeps thinking:{type:"enabled"}
    # but drops reasoning_effort (Pi getCompat).
    spec = _deepseek_spec(compat={"supportsReasoningEffort": False})
    resolved = _resolve_ds(spec, tmp_path, "high")
    assert resolved.body_extra["thinking"] == {"type": "enabled"}
    assert resolved.reasoning_effort is None


def test_deepseek_explicit_format_on_excluded_provider_omits_effort(tmp_path):
    # An explicit thinkingFormat="deepseek" on a base URL Pi excludes from
    # reasoning_effort support (e.g. Together) yields thinking:{type:"enabled"}
    # with NO reasoning_effort, because detectCompat resolves
    # supportsReasoningEffort independently (isTogether -> false).
    spec = _deepseek_spec(
        provider_name="together",
        base_url="https://api.together.xyz/v1",
        compat={"thinkingFormat": "deepseek"},
    )
    resolved = _resolve_ds(spec, tmp_path, "high")
    assert resolved.body_extra["thinking"] == {"type": "enabled"}
    assert resolved.reasoning_effort is None


def test_deepseek_thinking_reaches_request_body(tmp_path):
    # The thinking object is a request-shape field to match; it must survive
    # end-to-end onto the wire through the completions adapter's extra_body
    # plumbing, in both on- and off-states.
    on = _resolve_ds(_deepseek_spec(), tmp_path, "high")
    http_on = CapturingHTTPClient()
    build_provider(on, http_client=http_on).complete(_request(tmp_path))
    body_on = http_on.requests[-1]["body"]
    assert body_on["thinking"] == {"type": "enabled"}
    assert body_on["reasoning_effort"] == "high"

    off = _resolve_ds(_deepseek_spec(), tmp_path, None)
    http_off = CapturingHTTPClient()
    build_provider(off, http_client=http_off).complete(_request(tmp_path))
    body_off = http_off.requests[-1]["body"]
    assert body_off["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in body_off


def test_explicit_openrouter_format_wins_over_deepseek_base_url(tmp_path):
    # getCompat precedence: an explicit compat.thinkingFormat="openrouter" on a
    # deepseek.com base URL uses the nested reasoning object, not the deepseek
    # thinking shape (explicit compat wins over base-URL detection).
    spec = _deepseek_spec(compat={"thinkingFormat": "openrouter"})
    resolved = _resolve_ds(spec, tmp_path, "high")
    assert resolved.body_extra.get("reasoning") == {"effort": "high"}
    assert "thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def _together_spec(**over: Any) -> NativeModelSpec:
    base: dict[str, Any] = dict(
        provider_name="together",
        model_id="deepseek-ai/DeepSeek-R1",
        display_name="Together DeepSeek R1",
        api="openai-completions",
        base_url="https://api.together.xyz/v1",
        reasoning=True,
        thinking_level_map={"high": "high"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)


def _resolve_tg(spec: NativeModelSpec, tmp_path: Path, thinking_level):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"TOGETHER_API_KEY": "k"},
        runtime_api_key="k",
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        thinking_level=thinking_level,
    )


def test_together_on_state_emits_reasoning_enabled_without_effort(tmp_path):
    # Pi together format (openai-completions.ts:586-594): a reasoning-capable model
    # with an active level sets reasoning:{enabled:true}. Together auto-detects
    # supportsReasoningEffort=False (isTogether), so reasoning_effort is omitted.
    resolved = _resolve_tg(_together_spec(), tmp_path, "high")
    assert resolved.body_extra["reasoning"] == {"enabled": True}
    assert resolved.reasoning_effort is None


def test_together_off_state_emits_reasoning_disabled_without_effort(tmp_path):
    # Off/unset on a reasoning Together model is the Pi-forced explicit disable:
    # reasoning:{enabled:false} and no reasoning_effort.
    for thinking_level in (None, "off"):
        resolved = _resolve_tg(_together_spec(), tmp_path, thinking_level)
        assert resolved.body_extra["reasoning"] == {"enabled": False}
        assert resolved.reasoning_effort is None


def test_together_thinking_skipped_for_non_reasoning_model(tmp_path):
    # Pi gates the whole branch on model.reasoning; a non-reasoning Together row
    # emits neither the reasoning object nor reasoning_effort.
    resolved = _resolve_tg(_together_spec(reasoning=False), tmp_path, None)
    assert "reasoning" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_together_unsupported_level_emits_neither(tmp_path):
    # An unsupported level clamps to None (pipy does not clamp like Pi); the raw
    # level is neither None nor "off", so neither the on-state nor the off-state
    # fires (matching the deepseek/openrouter still-thinking-and-clamp divergence).
    resolved = _resolve_tg(_together_spec(), tmp_path, "medium")
    assert "reasoning" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_together_explicit_supports_reasoning_effort_adds_effort(tmp_path):
    # supportsReasoningEffort is resolved independently of thinkingFormat. An
    # explicit compat.supportsReasoningEffort=True flips Together's auto-False back
    # on, so the on-state adds reasoning_effort alongside reasoning:{enabled:true}.
    spec = _together_spec(compat={"supportsReasoningEffort": True})
    resolved = _resolve_tg(spec, tmp_path, "high")
    assert resolved.body_extra["reasoning"] == {"enabled": True}
    assert resolved.reasoning_effort == "high"


def test_together_explicit_format_on_non_excluded_provider_adds_effort(tmp_path):
    # An explicit thinkingFormat="together" on a base URL Pi does NOT exclude from
    # reasoning_effort support (e.g. api.openai.com) yields reasoning:{enabled:true}
    # WITH reasoning_effort, because detectCompat resolves supportsReasoningEffort
    # independently (no exclusion match -> true). This is the inverse of the
    # deepseek explicit-format-on-excluded-provider case.
    spec = _together_spec(
        provider_name="openai",
        base_url="https://api.openai.com/v1",
        compat={"thinkingFormat": "together"},
    )
    resolved = _resolve_tg(spec, tmp_path, "high")
    assert resolved.body_extra["reasoning"] == {"enabled": True}
    assert resolved.reasoning_effort == "high"


def test_together_thinking_reaches_request_body(tmp_path):
    # The reasoning object is a request-shape field to match; it must survive
    # end-to-end onto the wire through the completions adapter's extra_body
    # plumbing, in both on- and off-states.
    on = _resolve_tg(_together_spec(), tmp_path, "high")
    http_on = CapturingHTTPClient()
    build_provider(on, http_client=http_on).complete(_request(tmp_path))
    body_on = http_on.requests[-1]["body"]
    assert body_on["reasoning"] == {"enabled": True}
    assert "reasoning_effort" not in body_on

    off = _resolve_tg(_together_spec(), tmp_path, None)
    http_off = CapturingHTTPClient()
    build_provider(off, http_client=http_off).complete(_request(tmp_path))
    body_off = http_off.requests[-1]["body"]
    assert body_off["reasoning"] == {"enabled": False}
    assert "reasoning_effort" not in body_off


def test_together_detection_precedes_openrouter(tmp_path):
    # Pi's detectCompat thinkingFormat chain evaluates isTogether before
    # isOpenRouter (openai-completions.ts:1126-1136), so a row matching both the
    # together provider and an openrouter.ai base URL resolves to the together
    # shape (reasoning:{enabled}), not the openrouter nested reasoning:{effort}.
    spec = _together_spec(base_url="https://openrouter.ai/api/v1")
    resolved = _resolve_tg(spec, tmp_path, "high")
    assert resolved.body_extra["reasoning"] == {"enabled": True}
    assert resolved.reasoning_effort is None


def _zai_spec(**over: Any) -> NativeModelSpec:
    base: dict[str, Any] = dict(
        provider_name="zai",
        model_id="glm-4.6",
        display_name="Z.ai GLM 4.6",
        api="openai-completions",
        base_url="https://api.z.ai/api/paas/v4",
        reasoning=True,
        thinking_level_map={"high": "high"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)


def _resolve_zai(spec: NativeModelSpec, tmp_path: Path, thinking_level):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"ZAI_API_KEY": "k"},
        runtime_api_key="k",
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        thinking_level=thinking_level,
    )


def test_zai_on_state_emits_enable_thinking_true_without_effort(tmp_path):
    # Pi zai format (openai-completions.ts:556-557): a reasoning-capable model with
    # an active level sets the boolean enable_thinking=true and emits NO
    # reasoning_effort (the zai branch never consults supportsReasoningEffort).
    resolved = _resolve_zai(_zai_spec(), tmp_path, "high")
    assert resolved.body_extra["enable_thinking"] is True
    assert resolved.reasoning_effort is None


def test_zai_off_state_emits_enable_thinking_false_without_effort(tmp_path):
    # Off/unset on a reasoning Z.ai model is the Pi-forced explicit disable:
    # enable_thinking=false and no reasoning_effort.
    for thinking_level in (None, "off"):
        resolved = _resolve_zai(_zai_spec(), tmp_path, thinking_level)
        assert resolved.body_extra["enable_thinking"] is False
        assert resolved.reasoning_effort is None


def test_zai_thinking_skipped_for_non_reasoning_model(tmp_path):
    # Pi gates the whole branch on model.reasoning; a non-reasoning Z.ai row emits
    # neither enable_thinking nor reasoning_effort.
    resolved = _resolve_zai(_zai_spec(reasoning=False), tmp_path, None)
    assert "enable_thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_zai_ignores_supports_reasoning_effort(tmp_path):
    # Unlike deepseek/together, the zai branch never emits reasoning_effort even
    # when an explicit compat.supportsReasoningEffort=True flips the (irrelevant)
    # secondary flag on; the emitted shape stays a bare enable_thinking boolean.
    spec = _zai_spec(compat={"supportsReasoningEffort": True})
    resolved = _resolve_zai(spec, tmp_path, "high")
    assert resolved.body_extra["enable_thinking"] is True
    assert resolved.reasoning_effort is None


def test_zai_unsupported_level_emits_neither(tmp_path):
    # An unsupported level clamps to None (pipy does not clamp like Pi); the raw
    # level is neither None nor "off", so neither the on-state nor the off-state
    # fires (matching the deepseek/together/openrouter still-thinking-and-clamp
    # divergence).
    resolved = _resolve_zai(_zai_spec(), tmp_path, "medium")
    assert "enable_thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_zai_thinking_reaches_request_body(tmp_path):
    # enable_thinking is a request-shape field to match; it must survive end-to-end
    # onto the wire through the completions adapter's extra_body plumbing, in both
    # on- and off-states.
    on = _resolve_zai(_zai_spec(), tmp_path, "high")
    http_on = CapturingHTTPClient()
    build_provider(on, http_client=http_on).complete(_request(tmp_path))
    body_on = http_on.requests[-1]["body"]
    assert body_on["enable_thinking"] is True
    assert "reasoning_effort" not in body_on

    off = _resolve_zai(_zai_spec(), tmp_path, None)
    http_off = CapturingHTTPClient()
    build_provider(off, http_client=http_off).complete(_request(tmp_path))
    body_off = http_off.requests[-1]["body"]
    assert body_off["enable_thinking"] is False
    assert "reasoning_effort" not in body_off


def test_zai_detection_precedes_together_and_openrouter(tmp_path):
    # Pi's detectCompat thinkingFormat chain evaluates isZai before isTogether and
    # isOpenRouter (openai-completions.ts:1126-1136), so a zai-provider row on a
    # together or openrouter base URL resolves to the zai shape (enable_thinking),
    # not together's reasoning:{enabled} or openrouter's nested reasoning:{effort}.
    for base_url in (
        "https://api.together.xyz/v1",
        "https://openrouter.ai/api/v1",
    ):
        resolved = _resolve_zai(_zai_spec(base_url=base_url), tmp_path, "high")
        assert resolved.body_extra["enable_thinking"] is True
        assert "reasoning" not in resolved.body_extra
        assert resolved.reasoning_effort is None


def test_explicit_openrouter_format_wins_over_zai_base_url(tmp_path):
    # getCompat precedence: an explicit compat.thinkingFormat="openrouter" on an
    # api.z.ai base URL uses the nested reasoning object, not enable_thinking.
    spec = _zai_spec(compat={"thinkingFormat": "openrouter"})
    resolved = _resolve_zai(spec, tmp_path, "high")
    assert resolved.body_extra.get("reasoning") == {"effort": "high"}
    assert "enable_thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


# ---- qwen / qwen-chat-template thinking format (explicit-compat-only) -------
#
# Both are the enable_thinking bare-boolean family (like zai). Pi's detectCompat
# has NO qwen rung (openai-completions.ts:1126-1136), so they are reachable only
# via an explicit compat.thinkingFormat; the helper specs set it explicitly.


def _qwen_spec(thinking_format: str, **over: Any) -> NativeModelSpec:
    compat: dict[str, Any] = {"thinkingFormat": thinking_format}
    compat.update(over.pop("compat", {}))
    base: dict[str, Any] = dict(
        provider_name="qwen-vendor",
        model_id="qwen3-thinking",
        display_name="Qwen3 Thinking",
        api="openai-completions",
        base_url="https://qwen.example/v1",
        reasoning=True,
        thinking_level_map={"high": "high"},
        compat=compat,
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)


def _resolve_qwen(spec: NativeModelSpec, tmp_path: Path, thinking_level):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"QWEN_API_KEY": "k"},
        runtime_api_key="k",
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        thinking_level=thinking_level,
    )


def test_qwen_on_state_emits_enable_thinking_true_without_effort(tmp_path):
    # Pi qwen format (openai-completions.ts:558-559): a reasoning-capable model with
    # an active level sets the boolean enable_thinking=true and emits NO
    # reasoning_effort (the qwen branch never consults supportsReasoningEffort).
    resolved = _resolve_qwen(_qwen_spec("qwen"), tmp_path, "high")
    assert resolved.body_extra["enable_thinking"] is True
    assert resolved.reasoning_effort is None


def test_qwen_off_state_emits_enable_thinking_false_without_effort(tmp_path):
    # Off/unset on a reasoning qwen model is the Pi-forced explicit disable:
    # enable_thinking=false and no reasoning_effort.
    for thinking_level in (None, "off"):
        resolved = _resolve_qwen(_qwen_spec("qwen"), tmp_path, thinking_level)
        assert resolved.body_extra["enable_thinking"] is False
        assert resolved.reasoning_effort is None


def test_qwen_thinking_skipped_for_non_reasoning_model(tmp_path):
    # Pi gates the whole branch on model.reasoning; a non-reasoning qwen row emits
    # neither enable_thinking nor reasoning_effort.
    resolved = _resolve_qwen(_qwen_spec("qwen", reasoning=False), tmp_path, None)
    assert "enable_thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_qwen_ignores_supports_reasoning_effort(tmp_path):
    # INVERSE secondary-flag guard (skill-body pin): force an explicit
    # compat.supportsReasoningEffort=True and assert the request STILL omits
    # reasoning_effort — the qwen branch never reads the flag, so only the bare
    # enable_thinking boolean appears.
    spec = _qwen_spec("qwen", compat={"supportsReasoningEffort": True})
    resolved = _resolve_qwen(spec, tmp_path, "high")
    assert resolved.body_extra["enable_thinking"] is True
    assert resolved.reasoning_effort is None


def test_qwen_unsupported_level_emits_neither(tmp_path):
    # An unsupported level clamps to None (pipy does not clamp like Pi); the raw
    # level is neither None nor "off", so neither the on- nor off-state fires.
    resolved = _resolve_qwen(_qwen_spec("qwen"), tmp_path, "medium")
    assert "enable_thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_qwen_thinking_reaches_request_body(tmp_path):
    # enable_thinking is a request-shape field; it must survive end-to-end onto the
    # wire through the completions adapter's body plumbing, in on- and off-states.
    on = _resolve_qwen(_qwen_spec("qwen"), tmp_path, "high")
    http_on = CapturingHTTPClient()
    build_provider(on, http_client=http_on).complete(_request(tmp_path))
    body_on = http_on.requests[-1]["body"]
    assert body_on["enable_thinking"] is True
    assert "reasoning_effort" not in body_on

    off = _resolve_qwen(_qwen_spec("qwen"), tmp_path, None)
    http_off = CapturingHTTPClient()
    build_provider(off, http_client=http_off).complete(_request(tmp_path))
    body_off = http_off.requests[-1]["body"]
    assert body_off["enable_thinking"] is False
    assert "reasoning_effort" not in body_off


def test_qwen_chat_template_on_state_nests_enable_thinking_without_effort(tmp_path):
    # Pi qwen-chat-template format (openai-completions.ts:560-564): the same bare
    # boolean nested in chat_template_kwargs with a constant preserve_thinking=true,
    # and NO reasoning_effort.
    resolved = _resolve_qwen(_qwen_spec("qwen-chat-template"), tmp_path, "high")
    assert resolved.body_extra["chat_template_kwargs"] == {
        "enable_thinking": True,
        "preserve_thinking": True,
    }
    assert resolved.reasoning_effort is None


def test_qwen_chat_template_off_state_nests_false_without_effort(tmp_path):
    # Off/unset is the Pi-forced explicit disable: enable_thinking=false (still with
    # the constant preserve_thinking=true) and no reasoning_effort.
    for thinking_level in (None, "off"):
        resolved = _resolve_qwen(
            _qwen_spec("qwen-chat-template"), tmp_path, thinking_level
        )
        assert resolved.body_extra["chat_template_kwargs"] == {
            "enable_thinking": False,
            "preserve_thinking": True,
        }
        assert resolved.reasoning_effort is None


def test_qwen_chat_template_skipped_for_non_reasoning_model(tmp_path):
    resolved = _resolve_qwen(
        _qwen_spec("qwen-chat-template", reasoning=False), tmp_path, None
    )
    assert "chat_template_kwargs" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_qwen_chat_template_ignores_supports_reasoning_effort(tmp_path):
    # INVERSE secondary-flag guard: explicit supportsReasoningEffort=True still
    # omits reasoning_effort; only chat_template_kwargs appears.
    spec = _qwen_spec("qwen-chat-template", compat={"supportsReasoningEffort": True})
    resolved = _resolve_qwen(spec, tmp_path, "high")
    assert resolved.body_extra["chat_template_kwargs"] == {
        "enable_thinking": True,
        "preserve_thinking": True,
    }
    assert resolved.reasoning_effort is None


def test_qwen_chat_template_unsupported_level_emits_neither(tmp_path):
    resolved = _resolve_qwen(_qwen_spec("qwen-chat-template"), tmp_path, "medium")
    assert "chat_template_kwargs" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_qwen_chat_template_reaches_request_body(tmp_path):
    on = _resolve_qwen(_qwen_spec("qwen-chat-template"), tmp_path, "high")
    http_on = CapturingHTTPClient()
    build_provider(on, http_client=http_on).complete(_request(tmp_path))
    body_on = http_on.requests[-1]["body"]
    assert body_on["chat_template_kwargs"] == {
        "enable_thinking": True,
        "preserve_thinking": True,
    }
    assert "reasoning_effort" not in body_on

    off = _resolve_qwen(_qwen_spec("qwen-chat-template"), tmp_path, None)
    http_off = CapturingHTTPClient()
    build_provider(off, http_client=http_off).complete(_request(tmp_path))
    body_off = http_off.requests[-1]["body"]
    assert body_off["chat_template_kwargs"] == {
        "enable_thinking": False,
        "preserve_thinking": True,
    }
    assert "reasoning_effort" not in body_off


# ---- string-thinking format (explicit-compat-only) --------------------------
#
# Pi's detectCompat thinkingFormat chain has NO string-thinking rung
# (openai-completions.ts:1126-1136), so it is reachable only through explicit
# compat.thinkingFormat. The request shape is a top-level string `thinking` field:
# on-state uses the mapped value with `?? level` fallback; off-state uses
# thinkingLevelMap.off ?? "none" unless off is explicit null. It never consults
# supportsReasoningEffort and never emits reasoning_effort.


def _string_thinking_spec(**over: Any) -> NativeModelSpec:
    base: dict[str, Any] = dict(
        provider_name="string-vendor",
        model_id="string-thinking-model",
        display_name="String Thinking Model",
        api="openai-completions",
        base_url="https://string-thinking.example/v1",
        reasoning=True,
        thinking_level_map={"high": "verbose"},
        compat={"thinkingFormat": "string-thinking"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)


def _resolve_st(spec: NativeModelSpec, tmp_path: Path, thinking_level):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key="k",
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        thinking_level=thinking_level,
    )


def test_string_thinking_on_state_emits_mapped_string_without_effort(tmp_path):
    resolved = _resolve_st(_string_thinking_spec(), tmp_path, "high")
    assert resolved.body_extra["thinking"] == "verbose"
    assert resolved.reasoning_effort is None


def test_string_thinking_on_state_without_map_falls_back_to_level(tmp_path):
    spec = _string_thinking_spec(thinking_level_map={})
    resolved = _resolve_st(spec, tmp_path, "high")
    assert resolved.body_extra["thinking"] == "high"
    assert resolved.reasoning_effort is None


def test_string_thinking_unsupported_level_emits_neither(tmp_path):
    resolved = _resolve_st(_string_thinking_spec(), tmp_path, "medium")
    assert "thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_string_thinking_off_state_defaults_to_none_string(tmp_path):
    for thinking_level in (None, "off"):
        resolved = _resolve_st(_string_thinking_spec(), tmp_path, thinking_level)
        assert resolved.body_extra["thinking"] == "none"
        assert resolved.reasoning_effort is None


def test_string_thinking_off_state_uses_mapped_off_value(tmp_path):
    spec = _string_thinking_spec(
        thinking_level_map={"high": "verbose", "off": "minimal"}
    )
    resolved = _resolve_st(spec, tmp_path, None)
    assert resolved.body_extra["thinking"] == "minimal"
    assert resolved.reasoning_effort is None


def test_string_thinking_off_state_explicit_null_suppresses(tmp_path):
    spec = _string_thinking_spec(thinking_level_map={"high": "verbose", "off": None})
    resolved = _resolve_st(spec, tmp_path, None)
    assert "thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_string_thinking_skipped_for_non_reasoning_model(tmp_path):
    resolved = _resolve_st(_string_thinking_spec(reasoning=False), tmp_path, "high")
    assert "thinking" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_string_thinking_ignores_supports_reasoning_effort(tmp_path):
    spec = _string_thinking_spec(
        compat={"thinkingFormat": "string-thinking", "supportsReasoningEffort": True}
    )
    resolved = _resolve_st(spec, tmp_path, "high")
    assert resolved.body_extra["thinking"] == "verbose"
    assert resolved.reasoning_effort is None


def test_string_thinking_reaches_request_body(tmp_path):
    on = _resolve_st(_string_thinking_spec(), tmp_path, "high")
    http_on = CapturingHTTPClient()
    build_provider(on, http_client=http_on).complete(_request(tmp_path))
    body_on = http_on.requests[-1]["body"]
    assert body_on["thinking"] == "verbose"
    assert "reasoning_effort" not in body_on

    off = _resolve_st(_string_thinking_spec(), tmp_path, None)
    http_off = CapturingHTTPClient()
    build_provider(off, http_client=http_off).complete(_request(tmp_path))
    body_off = http_off.requests[-1]["body"]
    assert body_off["thinking"] == "none"
    assert "reasoning_effort" not in body_off


# ---- ant-ling thinking format (auto-detected rung) --------------------------
#
# Pi's detectCompat thinkingFormat chain DOES have an ant-ling rung
# (isAntLing = provider "ant-ling" or api.ant-ling.com base URL), placed AFTER
# isTogether and BEFORE isOpenRouter (openai-completions.ts:1126-1136), so this
# block exercises auto-detection plus precedence, unlike the explicit-only qwen
# block. The ant-ling request-shape branch (openai-completions.ts:581-585) is the
# only emitting completions variant with a fully SILENT off-state, and it uses the
# RAW thinkingLevelMap lookup with NO `?? level` fallback (a model with no map
# emits nothing) and never consults supportsReasoningEffort.


def _ant_ling_spec(**over: Any) -> NativeModelSpec:
    base: dict[str, Any] = dict(
        provider_name="ant-ling",
        model_id="ling-1t-thinking",
        display_name="Ant Ling 1T Thinking",
        api="openai-completions",
        base_url="https://api.ant-ling.com/v1",
        reasoning=True,
        thinking_level_map={"high": "hi"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)


def _resolve_al(spec: NativeModelSpec, tmp_path: Path, thinking_level):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={"ANT_LING_API_KEY": "k"},
        runtime_api_key="k",
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        thinking_level=thinking_level,
    )


def test_ant_ling_on_state_emits_mapped_reasoning_effort_object(tmp_path):
    # Pi ant-ling (openai-completions.ts:581-585): on the on-state emit
    # reasoning:{effort} where effort is the RAW thinkingLevelMap[level] value (the
    # mapped "hi", proving it is the map result and not the raw requested "high").
    # No top-level reasoning_effort.
    resolved = _resolve_al(_ant_ling_spec(), tmp_path, "high")
    assert resolved.body_extra["reasoning"] == {"effort": "hi"}
    assert resolved.reasoning_effort is None


def test_ant_ling_off_state_is_silent(tmp_path):
    # Unlike every other emitting completions variant, ant-ling has NO off-state
    # emission at all (the branch gates on options.reasoningEffort), so off/unset
    # emits neither a reasoning object nor reasoning_effort.
    for thinking_level in (None, "off"):
        resolved = _resolve_al(_ant_ling_spec(), tmp_path, thinking_level)
        assert "reasoning" not in resolved.body_extra
        assert resolved.reasoning_effort is None


def test_ant_ling_non_reasoning_model_emits_neither(tmp_path):
    # Pi gates the branch on model.reasoning; a non-reasoning ant-ling row emits
    # nothing even with a level requested.
    resolved = _resolve_al(_ant_ling_spec(reasoning=False), tmp_path, "high")
    assert "reasoning" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_ant_ling_non_reasoning_with_map_does_not_leak_reasoning_effort(tmp_path):
    # Regression (review finding): the ant-ling branch is unconditional on
    # thinking_format so a non-reasoning ant-ling model that declares a
    # thinkingLevelMap can NOT fall through to the default reasoning_effort branch.
    # map_thinking_level keys off supported_thinking_levels (the map keys) ignoring
    # model.reasoning, so without the dedicated branch consuming the case this would
    # wrongly emit a top-level reasoning_effort; Pi emits nothing.
    spec = _ant_ling_spec(reasoning=False, thinking_level_map={"high": "hi"})
    resolved = _resolve_al(spec, tmp_path, "high")
    assert "reasoning" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_ant_ling_unsupported_level_emits_neither(tmp_path):
    # An unsupported level clamps to None (pipy does not clamp like Pi); the raw
    # level is neither None nor "off", so the on-state does not fire and ant-ling
    # has no off-state, leaving the request bare.
    resolved = _resolve_al(_ant_ling_spec(), tmp_path, "medium")
    assert "reasoning" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_ant_ling_no_thinking_level_map_emits_nothing(tmp_path):
    # Crux raw-lookup divergence: ant-ling uses model.thinkingLevelMap?.[level]
    # with NO `?? level` fallback, so a reasoning ant-ling model with no map emits
    # NOTHING even on the on-state — even though pipy's map_thinking_level would
    # otherwise yield the raw requested level.
    spec = _ant_ling_spec(thinking_level_map={})
    resolved = _resolve_al(spec, tmp_path, "high")
    assert "reasoning" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_ant_ling_ignores_supports_reasoning_effort(tmp_path):
    # INVERSE secondary-flag guard: ant-ling never reads supportsReasoningEffort, so
    # an explicit compat.supportsReasoningEffort=True still yields only the nested
    # reasoning:{effort} object and never a top-level reasoning_effort.
    spec = _ant_ling_spec(compat={"supportsReasoningEffort": True})
    resolved = _resolve_al(spec, tmp_path, "high")
    assert resolved.body_extra["reasoning"] == {"effort": "hi"}
    assert resolved.reasoning_effort is None


def test_ant_ling_thinking_reaches_request_body(tmp_path):
    # The reasoning object is a request-shape field; it must survive end-to-end onto
    # the wire through the completions adapter's body plumbing, and the silent
    # off-state must leave both fields off the wire.
    on = _resolve_al(_ant_ling_spec(), tmp_path, "high")
    http_on = CapturingHTTPClient()
    build_provider(on, http_client=http_on).complete(_request(tmp_path))
    body_on = http_on.requests[-1]["body"]
    assert body_on["reasoning"] == {"effort": "hi"}
    assert "reasoning_effort" not in body_on

    off = _resolve_al(_ant_ling_spec(), tmp_path, None)
    http_off = CapturingHTTPClient()
    build_provider(off, http_client=http_off).complete(_request(tmp_path))
    body_off = http_off.requests[-1]["body"]
    assert "reasoning" not in body_off
    assert "reasoning_effort" not in body_off


def test_ant_ling_detection_precedes_openrouter(tmp_path):
    # Pi's detectCompat chain evaluates isAntLing before isOpenRouter
    # (openai-completions.ts:1126-1136). With NO map, ant-ling emits nothing while
    # an openrouter resolution would emit reasoning:{effort:"high"} via its
    # fallback-bearing value, so the absent reasoning object proves the ant-ling
    # rung won the collision row.
    spec = _ant_ling_spec(
        base_url="https://openrouter.ai/api/v1", thinking_level_map={}
    )
    resolved = _resolve_al(spec, tmp_path, "high")
    assert "reasoning" not in resolved.body_extra
    assert resolved.reasoning_effort is None


def test_together_detection_precedes_ant_ling(tmp_path):
    # isTogether is earlier than isAntLing in the chain, so an ant-ling provider on
    # a together base URL resolves to the together shape (reasoning:{enabled}), not
    # the ant-ling reasoning:{effort}.
    spec = _ant_ling_spec(base_url="https://api.together.xyz/v1")
    resolved = _resolve_al(spec, tmp_path, "high")
    assert resolved.body_extra["reasoning"] == {"enabled": True}
    assert resolved.reasoning_effort is None


def test_explicit_openrouter_format_wins_over_ant_ling(tmp_path):
    # getCompat precedence: an explicit compat.thinkingFormat="openrouter" on an
    # ant-ling provider/base URL uses the nested openrouter reasoning object
    # (mapped value), not the ant-ling branch.
    spec = _ant_ling_spec(compat={"thinkingFormat": "openrouter"})
    resolved = _resolve_al(spec, tmp_path, "high")
    assert resolved.body_extra.get("reasoning") == {"effort": "hi"}


def test_explicit_models_json_authorization_header_preserved(tmp_path):
    # A models.json headers.Authorization without authHeader must be preserved,
    # not overwritten by a Bearer api_key (Pi only overwrites when authHeader).
    resolved = resolve_construction(
        _ds4_spec(),
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key="ignored-key",
        models_json_auth=ProviderAuthRequestConfig(
            api_key="ignored-key", headers={"Authorization": "Custom secret-token"}
        ),
        thinking_level=None,
    )
    http = CapturingHTTPClient()
    build_provider(resolved, http_client=http).complete(_request(tmp_path))
    assert http.requests[-1]["headers"]["Authorization"] == "Custom secret-token"


def test_constructed_adapter_repr_hides_secrets(tmp_path):
    provider = OpenAIChatCompletionsProvider(
        model_id="m",
        api_key="SUPER-SECRET",
        endpoint="http://h/v1/chat/completions",
        extra_headers={"Authorization": "Bearer HDR-SECRET"},
    )
    text = repr(provider)
    assert "SUPER-SECRET" not in text
    assert "HDR-SECRET" not in text


def test_auth_failure_returns_fail_closed_provider(tmp_path):
    # authHeader with no resolvable key -> resolve_request_auth ok=False ->
    # build_provider must NOT return None (would fall back to legacy); it returns
    # a fail-closed provider that reports the auth error on use.
    spec = _ds4_spec()
    resolved = resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key=None,
        models_json_auth=ProviderAuthRequestConfig(auth_header=True),  # no key
        thinking_level=None,
    )
    assert resolved.ok is False
    provider = build_provider(resolved, http_client=None)
    assert provider is not None
    result = provider.complete(_request(tmp_path))
    assert result.status.name != "SUCCEEDED"
    assert result.error_type == "CatalogAuthError"


def test_build_provider_builds_fake_bootstrap_from_fake_family(tmp_path):
    # The deterministic ``fake`` bootstrap is built directly by the construction
    # boundary (before the auth gate); build_provider is total and never returns
    # None.
    from pipy_harness.native.fake import FakeNativeProvider

    spec = NativeModelSpec(
        provider_name="fake",
        model_id="fake-native-bootstrap",
        display_name="Fake",
        api="fake",
        base_url=None,
        cost=NativeModelCost(),
    )
    resolved = resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env={},
        runtime_api_key=None,
        models_json_auth=None,
        thinking_level=None,
    )
    provider = build_provider(resolved, http_client=None)
    assert isinstance(provider, FakeNativeProvider)
    assert provider.model_id == "fake-native-bootstrap"


# ---- Slice C: Tier 1 non-completions families (catalog construction) --------
#
# anthropic-messages, openai-responses, and mistral are pure api_key + endpoint
# adapters. Catalog construction derives the endpoint by appending each family's
# path suffix to the catalog base_url, routes the resolved key into the family's
# native auth header, merges models.json/model headers, and places the mapped
# thinking effort in each family's native body key.


def _anthropic_spec(**over: Any) -> NativeModelSpec:
    # Default to a non-adaptive reasoning model so the shared fixture exercises
    # the budget_tokens thinking path. Adaptive Claude ids (opus-4-6/4-7/4-8,
    # sonnet-4-6) take the adaptive shape, so a bare _anthropic_spec() must not
    # default to one, or future tests silently flip onto the adaptive path. The
    # adaptive path is covered explicitly via model_id overrides below.
    base = dict(
        provider_name="anthropic",
        model_id="claude-sonnet-4-5",
        display_name="Sonnet",
        api="anthropic-messages",
        base_url="https://api.anthropic.com",
        reasoning=True,
        thinking_level_map={"high": "high", "xhigh": "xhigh"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)  # type: ignore[arg-type]


def _responses_spec(**over: Any) -> NativeModelSpec:
    base = dict(
        provider_name="openai",
        model_id="gpt-5.5",
        display_name="GPT-5.5",
        api="openai-responses",
        base_url="https://api.openai.com/v1",
        reasoning=True,
        thinking_level_map={"high": "high"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)  # type: ignore[arg-type]


def _mistral_spec(**over: Any) -> NativeModelSpec:
    base = dict(
        provider_name="mistral",
        model_id="mistral-large-latest",
        display_name="Mistral Large",
        api="mistral",
        base_url="https://api.mistral.ai/v1",
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)  # type: ignore[arg-type]


def _resolve(spec, tmp_path, env, *, thinking_level=None, models_json_auth=None):
    return resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env=env,
        runtime_api_key=None,
        models_json_auth=models_json_auth,
        thinking_level=thinking_level,
    )


def test_mid_convo_compat_flags_reach_each_adapter_family(tmp_path):
    """SYS1b: each Pi compat flag resolves on its own and reaches the adapter."""

    anthropic = build_provider(
        _resolve(
            _anthropic_spec(
                compat={
                    "supportsMidConvoSystemMessages": True,
                    "supportsMidConvoToolChanges": True,
                }
            ),
            tmp_path,
            {"ANTHROPIC_API_KEY": "ak"},
        ),
        http_client=CapturingHTTPClient(),
    )
    assert anthropic.supports_mid_convo_system_messages is True
    assert anthropic.supports_mid_convo_tool_changes is True
    plain = build_provider(
        _resolve(_anthropic_spec(), tmp_path, {"ANTHROPIC_API_KEY": "ak"}),
        http_client=CapturingHTTPClient(),
    )
    assert plain.supports_mid_convo_system_messages is False
    assert plain.supports_mid_convo_tool_changes is False

    responses = build_provider(
        _resolve(
            _responses_spec(
                compat={
                    "supportsMidConvoSystemMessages": True,
                    "supportsAdditionalTools": True,
                    "supportsDeveloperRole": False,
                }
            ),
            tmp_path,
            {"OPENAI_API_KEY": "sk"},
        ),
        http_client=CapturingHTTPClient(),
    )
    assert responses.supports_mid_convo_system_messages is True
    assert responses.supports_additional_tools is True
    assert responses.instruction_role == "system"


def test_anthropic_catalog_construction(tmp_path):
    # claude-sonnet-4-5 is a non-adaptive reasoning model, so it keeps the
    # budget_tokens thinking path (adaptive models are covered separately below).
    resolved = _resolve(
        _anthropic_spec(model_id="claude-sonnet-4-5", max_tokens=64_000),
        tmp_path,
        {"ANTHROPIC_API_KEY": "ak"},
        thinking_level="high",
    )
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["url"] == "https://api.anthropic.com/v1/messages"
    assert sent["body"]["model"] == "claude-sonnet-4-5"
    # native auth header is x-api-key (not Authorization)
    assert sent["headers"]["x-api-key"] == "ak"
    assert "Authorization" not in sent["headers"]
    # thinking placed in anthropic's native key as a budget, display forced
    assert sent["body"]["thinking"] == {
        "type": "enabled",
        "budget_tokens": 10_500 - 1024,
        "display": "summarized",
    }
    assert "output_config" not in sent["body"]


def test_anthropic_adaptive_thinking_construction(tmp_path):
    # claude-opus-4-8 carries compat.forceAdaptiveThinking (Pi's runtime gate),
    # so it uses the adaptive thinking + output_config.effort shape, not budget.
    resolved = _resolve(
        _anthropic_spec(
            model_id="claude-opus-4-8", compat={"forceAdaptiveThinking": True}
        ),
        tmp_path,
        {"ANTHROPIC_API_KEY": "ak"},
        thinking_level="high",
    )
    assert resolved.force_adaptive_thinking is True
    http = CapturingHTTPClient()
    build_provider(resolved, http_client=http).complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["body"]["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert sent["body"]["output_config"] == {"effort": "high"}


def test_anthropic_adaptive_gate_is_the_explicit_compat_flag(tmp_path):
    # Pi's anthropic-messages runtime switches to adaptive thinking only on
    # compat.forceAdaptiveThinking === true: an unflagged custom id that merely
    # contains an adaptive marker stays on the budget path, and an explicit
    # flag on any id takes the adaptive path.
    cases = (
        (_anthropic_spec(model_id="my-opus-5"), False),
        (
            _anthropic_spec(
                model_id="custom-claude",
                compat={"forceAdaptiveThinking": True},
            ),
            True,
        ),
        (
            _anthropic_spec(
                model_id="claude-opus-4-8", compat={"forceAdaptiveThinking": False}
            ),
            False,
        ),
    )
    for spec, adaptive in cases:
        resolved = _resolve(
            spec, tmp_path, {"ANTHROPIC_API_KEY": "ak"}, thinking_level="high"
        )
        http = CapturingHTTPClient()
        build_provider(resolved, http_client=http).complete(_request(tmp_path))
        thinking = http.requests[-1]["body"]["thinking"]
        assert (thinking["type"] == "adaptive") is adaptive, spec.model_id
        assert ("budget_tokens" in thinking) is (not adaptive)


def test_anthropic_catalog_custom_baseurl_and_headers(tmp_path):
    spec = _anthropic_spec(
        provider_name="acme", base_url="https://acme.example", headers={"X-Acme": "1"}
    )
    resolved = _resolve(
        spec,
        tmp_path,
        {},
        models_json_auth=ProviderAuthRequestConfig(api_key="mk"),
    )
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["url"] == "https://acme.example/v1/messages"
    assert sent["headers"]["x-api-key"] == "mk"
    assert sent["headers"]["X-Acme"] == "1"
    assert provider.name == "acme"


def test_anthropic_xhigh_thinking_clamps_to_high_budget(tmp_path):
    # Claude's budget path has no xhigh; Pi clamps it to high (16384). Use a
    # non-adaptive reasoning model so the budget path applies; the row maps only
    # xhigh, so thinking_level="xhigh" is honored.
    spec = _anthropic_spec(
        model_id="claude-sonnet-4-5",
        thinking_level_map={"xhigh": "xhigh"},
        max_tokens=64_000,
    )
    resolved = _resolve(
        spec, tmp_path, {"ANTHROPIC_API_KEY": "ak"}, thinking_level="xhigh"
    )
    http = CapturingHTTPClient()
    build_provider(resolved, http_client=http).complete(_request(tmp_path))
    assert http.requests[-1]["body"]["thinking"] == {
        "type": "enabled",
        "budget_tokens": 10_500 - 1024,
        "display": "summarized",
    }


def test_anthropic_disabled_thinking_when_reasoning_model_off(tmp_path):
    # A reasoning-capable model run with thinking off/unset matches Pi by making
    # the off-state explicit on the wire (anthropic.ts streamSimpleAnthropic ->
    # buildParams thinkingEnabled === false), not by omitting the key. The
    # disabled shape carries only ``type``.
    for thinking_level in (None, "off"):
        resolved = _resolve(
            _anthropic_spec(),
            tmp_path,
            {"ANTHROPIC_API_KEY": "ak"},
            thinking_level=thinking_level,
        )
        assert resolved.thinking_disabled is True
        http = CapturingHTTPClient()
        build_provider(resolved, http_client=http).complete(_request(tmp_path))
        body = http.requests[-1]["body"]
        assert body["thinking"] == {"type": "disabled"}
        assert "output_config" not in body


def test_anthropic_omits_thinking_for_non_reasoning_model(tmp_path):
    # Non-reasoning models omit thinking entirely (Pi's outer `if (model.reasoning)`
    # guard); no disabled shape is emitted.
    resolved = _resolve(
        _anthropic_spec(reasoning=False), tmp_path, {"ANTHROPIC_API_KEY": "ak"}
    )
    assert resolved.thinking_disabled is False
    http = CapturingHTTPClient()
    build_provider(resolved, http_client=http).complete(_request(tmp_path))
    assert "thinking" not in http.requests[-1]["body"]


def test_anthropic_explicit_authorization_header_wins(tmp_path):
    spec = _anthropic_spec(provider_name="acme", base_url="https://acme.example")
    resolved = _resolve(
        spec,
        tmp_path,
        {},
        models_json_auth=ProviderAuthRequestConfig(
            api_key="mk", headers={"Authorization": "Custom tok"}
        ),
    )
    http = CapturingHTTPClient()
    build_provider(resolved, http_client=http).complete(_request(tmp_path))
    sent = http.requests[-1]
    # explicit Authorization preserved; x-api-key not added on top
    assert sent["headers"]["Authorization"] == "Custom tok"
    assert "x-api-key" not in sent["headers"]


def test_anthropic_repr_hides_secret(tmp_path):
    resolved = _resolve(_anthropic_spec(), tmp_path, {"ANTHROPIC_API_KEY": "SECRET-AK"})
    provider = build_provider(resolved, http_client=CapturingHTTPClient())
    assert "SECRET-AK" not in repr(provider)


def test_openai_responses_catalog_construction(tmp_path):
    resolved = _resolve(
        _responses_spec(), tmp_path, {"OPENAI_API_KEY": "ok"}, thinking_level="high"
    )
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["url"] == "https://api.openai.com/v1/responses"
    assert sent["body"]["model"] == "gpt-5.5"
    assert sent["headers"]["Authorization"] == "Bearer ok"
    # responses thinking is the nested reasoning.effort object; an on-state
    # effort also sends Pi's summary "auto" and the encrypted-reasoning include
    assert sent["body"]["reasoning"] == {"effort": "high", "summary": "auto"}
    assert sent["body"]["include"] == ["reasoning.encrypted_content"]


def test_openai_responses_omits_reasoning_when_unset(tmp_path):
    resolved = _resolve(_responses_spec(), tmp_path, {"OPENAI_API_KEY": "ok"})
    http = CapturingHTTPClient()
    build_provider(resolved, http_client=http).complete(_request(tmp_path))
    assert "reasoning" not in http.requests[-1]["body"]


def test_openai_tool_search_compat_is_explicit_boolean_only(tmp_path):
    cases = (
        ({"supportsToolSearch": True}, True),
        ({"supportsToolSearch": False}, False),
        ({"supportsToolSearch": "true"}, False),
        ({}, False),
        (None, False),
    )
    for compat, expected in cases:
        resolved = _resolve(
            _responses_spec(compat=compat), tmp_path, {"OPENAI_API_KEY": "ok"}
        )
        assert resolved.supports_tool_search is expected
        provider = build_provider(resolved, http_client=CapturingHTTPClient())
        assert provider.supports_tool_search is expected


def test_mistral_catalog_construction(tmp_path):
    resolved = _resolve(_mistral_spec(), tmp_path, {"MISTRAL_API_KEY": "mk"})
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["url"] == "https://api.mistral.ai/v1/chat/completions"
    assert sent["body"]["model"] == "mistral-large-latest"
    assert sent["headers"]["Authorization"] == "Bearer mk"


# Pi mistral-conversations.ts:199-207: clamp, then ``map[level] ?? "high"``;
# off/unset sends ``map.off ?? undefined``.
_MISTRAL_SMALL_MAP = {
    "off": "none",
    "minimal": None,
    "low": None,
    "medium": None,
    "high": "high",
    "xhigh": None,
    "max": None,
}


@pytest.mark.parametrize(
    ("level_map", "level", "expected"),
    [
        (_MISTRAL_SMALL_MAP, "high", "high"),
        (_MISTRAL_SMALL_MAP, "medium", "high"),  # clamped forward to high
        (_MISTRAL_SMALL_MAP, "max", "high"),  # clamped back to high
        (_MISTRAL_SMALL_MAP, "off", "none"),
        (_MISTRAL_SMALL_MAP, None, "none"),
        # An identity-available ordinary level with no map entry sends "high".
        ({"off": "none", "xhigh": "xhigh"}, "low", "high"),
        ({"off": "none", "xhigh": "xhigh"}, "xhigh", "xhigh"),
        # A missing or null ``off`` sends nothing.
        ({"high": "high"}, "off", None),
        ({"off": None, "high": "high"}, None, None),
    ],
)
def test_mistral_reasoning_effort_follows_pi(tmp_path, level_map, level, expected):
    spec = _mistral_spec(reasoning=True, thinking_level_map=level_map)
    resolved = _resolve(spec, tmp_path, {"MISTRAL_API_KEY": "mk"}, thinking_level=level)
    assert resolved.reasoning_effort == expected
    assert resolved.thinking_disabled is False

    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    body = http.requests[-1]["body"]
    if expected is None:
        assert "reasoning_effort" not in body
    else:
        assert body["reasoning_effort"] == expected


def test_mistral_non_reasoning_row_with_a_map_sends_no_effort(tmp_path):
    spec = _mistral_spec(thinking_level_map={"high": "high", "off": "none"})
    for level in ("high", "off", None):
        resolved = _resolve(
            spec, tmp_path, {"MISTRAL_API_KEY": "mk"}, thinking_level=level
        )
        assert resolved.reasoning_effort is None


def test_builtin_mistral_small_sends_pi_effort(tmp_path):
    from pipy_harness.native.catalog import build_builtin_catalog

    spec = build_builtin_catalog().find("mistral", "mistral-small-latest")
    assert spec is not None
    env = {"MISTRAL_API_KEY": "mk"}
    assert _resolve(spec, tmp_path, env, thinking_level="medium").reasoning_effort == (
        "high"
    )
    assert _resolve(spec, tmp_path, env, thinking_level="off").reasoning_effort == (
        "none"
    )


def test_tier1_auth_failure_fails_closed(tmp_path):
    # authHeader set with no resolvable key -> fail-closed provider, not None.
    resolved = _resolve(
        _anthropic_spec(provider_name="acme"),
        tmp_path,
        {},
        models_json_auth=ProviderAuthRequestConfig(auth_header=True),
    )
    assert resolved.ok is False
    provider = build_provider(resolved, http_client=None)
    assert provider is not None
    result = provider.complete(_request(tmp_path))
    assert result.error_type == "CatalogAuthError"


# ---- Slice D: Tier 2 composed/template-endpoint families --------------------
#
# google-generative-ai (model-in-path + ?key=), azure-openai-responses
# (deployment + api-version), cloudflare-workers-ai (account embedded in the
# base_url via {ENV} substitution + two-part auth).


def _google_spec(**over: Any) -> NativeModelSpec:
    base = dict(
        provider_name="google",
        model_id="gemini-2.5-pro",
        display_name="Gemini 2.5 Pro",
        api="google-generative-ai",
        base_url="https://generativelanguage.googleapis.com",
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)  # type: ignore[arg-type]


def _azure_spec(**over: Any) -> NativeModelSpec:
    base = dict(
        provider_name="azure-openai",
        model_id="gpt-5.4",
        display_name="Azure GPT-5.4",
        api="azure-openai-responses",
        base_url="https://azure-openai.example",
        reasoning=True,
        thinking_level_map={"high": "high"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)  # type: ignore[arg-type]


def _cloudflare_spec(**over: Any) -> NativeModelSpec:
    base = dict(
        provider_name="cloudflare",
        model_id="@cf/meta/llama-3.3-70b-instruct",
        display_name="CF Llama",
        api="cloudflare-workers-ai",
        base_url="https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1",
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)  # type: ignore[arg-type]


def test_google_catalog_construction(tmp_path):
    resolved = _resolve(_google_spec(), tmp_path, {"GEMINI_API_KEY": "gk"})
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-2.5-pro:generateContent?key=gk"
    )
    assert sent["body"]["contents"]


def test_google_repr_hides_secret(tmp_path):
    resolved = _resolve(_google_spec(), tmp_path, {"GEMINI_API_KEY": "SECRET-GK"})
    provider = build_provider(resolved, http_client=CapturingHTTPClient())
    assert "SECRET-GK" not in repr(provider)


def test_azure_catalog_construction(tmp_path):
    resolved = _resolve(
        _azure_spec(),
        tmp_path,
        {"AZURE_OPENAI_API_KEY": "azk"},
        thinking_level="high",
    )
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    # Pi's AzureOpenAI v1 surface: <base>/responses?api-version=v1. The default
    # api-version (v1) is asserted explicitly here. Note that the ``_resolve``
    # env dict does NOT carry api-version: the adapter's ``api_version`` field
    # reads the *process* environment (an ``os.environ`` default_factory), not
    # this dict, so an ``AZURE_OPENAI_API_VERSION`` entry here would be a silent
    # no-op. The genuine env-override path is exercised in the dedicated
    # monkeypatch test below. A non-Azure host base URL is respected verbatim
    # (no /openai/v1 normalization).
    assert sent["url"] == ("https://azure-openai.example/responses?api-version=v1")
    # The deployment (here the model id) is the body ``model`` field.
    assert sent["body"]["model"] == "gpt-5.4"
    # Azure uses the api-key header, not Authorization: Bearer
    assert sent["headers"]["api-key"] == "azk"
    assert "Authorization" not in sent["headers"]
    # Azure shares the Responses thinking shape; an on-state effort asks for
    # a summary and the encrypted reasoning item (Pi azure-openai-responses.ts).
    assert sent["body"]["reasoning"] == {"effort": "high", "summary": "auto"}
    assert sent["body"]["include"] == ["reasoning.encrypted_content"]


def test_azure_catalog_construction_api_version_env_override(tmp_path, monkeypatch):
    # The adapter's ``api_version`` is backed by an ``os.environ`` default_factory,
    # not the ``_resolve`` env dict, so the override path must be exercised by
    # patching the *process* environment. Without this, the default test's
    # "AZURE_OPENAI_API_VERSION overrides via the environment" claim is unverified
    # (a stale env entry equal to the old default would silently pass).
    monkeypatch.setenv("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
    resolved = _resolve(
        _azure_spec(),
        tmp_path,
        {"AZURE_OPENAI_API_KEY": "azk"},
    )
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    # The process-env override genuinely reaches the composed URL.
    assert sent["url"] == (
        "https://azure-openai.example/responses?api-version=2024-12-01-preview"
    )


def test_cloudflare_catalog_construction(tmp_path):
    resolved = _resolve(
        _cloudflare_spec(),
        tmp_path,
        {"CLOUDFLARE_ACCOUNT_ID": "acct-123", "CLOUDFLARE_API_KEY": "cfk"},
    )
    http = CapturingHTTPClient()
    provider = build_provider(resolved, http_client=http)
    assert provider is not None
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    # account id substituted into the base_url, then /chat/completions appended
    assert sent["url"] == (
        "https://api.cloudflare.com/client/v4/accounts/acct-123/ai/v1/chat/completions"
    )
    assert sent["body"]["model"] == "@cf/meta/llama-3.3-70b-instruct"
    assert sent["headers"]["Authorization"] == "Bearer cfk"


def test_cloudflare_missing_account_env_fails_closed(tmp_path):
    # base_url references {CLOUDFLARE_ACCOUNT_ID} but env doesn't set it ->
    # fail-closed (Pi's resolveCloudflareBaseUrl throws on a missing var).
    resolved = _resolve(_cloudflare_spec(), tmp_path, {"CLOUDFLARE_API_KEY": "cfk"})
    assert resolved.ok is False
    provider = build_provider(resolved, http_client=None)
    assert provider is not None
    result = provider.complete(_request(tmp_path))
    assert result.status.name != "SUCCEEDED"


# ---- Slice E: Tier 3 IAM/OAuth families -------------------------------------
#
# amazon-bedrock (SigV4), google-vertex (ADC OAuth token), openai-codex-responses
# (Codex OAuth). Auth + region/project endpoint stay env-resolved by the adapter;
# catalog construction injects model_id + provider_name + headers + thinking
# (bedrock Anthropic budget, codex reasoning.effort; vertex thinking deferred).


def _bedrock_spec(**over: Any) -> NativeModelSpec:
    base = dict(
        provider_name="amazon-bedrock",
        model_id="us.anthropic.claude-opus-4-6-v1",
        display_name="Bedrock Opus",
        api="amazon-bedrock",
        base_url="https://bedrock-runtime.us-east-1.amazonaws.com",
        reasoning=True,
        thinking_level_map={"high": "high"},
        cost=NativeModelCost(),
    )
    base.update(over)
    return NativeModelSpec(**base)  # type: ignore[arg-type]


def test_bedrock_catalog_construction_type_and_thinking_wired(tmp_path):
    from pipy_harness.native.providers.bedrock import AmazonBedrockProvider

    resolved = _resolve(
        _bedrock_spec(),
        tmp_path,
        {"AWS_ACCESS_KEY_ID": "ak", "AWS_SECRET_ACCESS_KEY": "sk"},
        thinking_level="high",
    )
    provider = build_provider(resolved, http_client=None)
    assert isinstance(provider, AmazonBedrockProvider)
    assert provider.model_id == "us.anthropic.claude-opus-4-6-v1"
    assert provider.provider_name == "amazon-bedrock"
    # thinking effort is threaded; auth stays env-resolved (not from catalog)
    assert provider.reasoning_effort == "high"


def _bedrock_adapter(model_id, **over):
    from datetime import UTC, datetime

    from pipy_harness.native.providers.bedrock import AmazonBedrockProvider

    defaults = dict(
        model_id=model_id,
        region="us-east-1",
        access_key="AKIDEXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
        _clock=lambda: datetime(2015, 8, 30, 12, 36, 0, tzinfo=UTC),
        max_tokens=64_000,
    )
    defaults.update(over)
    return AmazonBedrockProvider(**defaults)


def test_bedrock_adaptive_thinking_reaches_signed_body(tmp_path):
    # opus-4-6 is an adaptive Claude model -> adaptive thinking + output_config.
    http = CapturingHTTPClient()
    provider = _bedrock_adapter(
        "us.anthropic.claude-opus-4-6-v1", http_client=http, reasoning_effort="high"
    )
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["url"] == (
        "https://bedrock-runtime.us-east-1.amazonaws.com/model/"
        "us.anthropic.claude-opus-4-6-v1/invoke"
    )
    # display is forced to "summarized" on the adaptive path (Pi includes it
    # except on GovCloud); the adaptive models' API default is "omitted".
    assert sent["body"]["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert sent["body"]["output_config"] == {"effort": "high"}
    # the SigV4 Authorization header is present and signed
    assert sent["headers"]["Authorization"].startswith("AWS4-HMAC-SHA256")


def test_bedrock_budget_thinking_for_non_adaptive_model(tmp_path):
    # A non-adaptive Claude model uses the budget_tokens path; display is forced
    # to "summarized" there too (Pi amazon-bedrock.ts:974-978).
    http = CapturingHTTPClient()
    provider = _bedrock_adapter(
        "anthropic.claude-3-7-sonnet-20250219-v1:0",
        http_client=http,
        reasoning_effort="high",
    )
    provider.complete(_request(tmp_path))
    assert http.requests[-1]["body"]["thinking"] == {
        "type": "enabled",
        "budget_tokens": 10_500 - 1024,
        "display": "summarized",
    }
    assert "output_config" not in http.requests[-1]["body"]


def test_bedrock_govcloud_region_omits_display_on_both_paths(tmp_path):
    # GovCloud Bedrock rejects the Claude thinking.display field, so Pi omits it
    # when the configured region is us-gov-* (amazon-bedrock.ts:933-936, :952-954).
    http = CapturingHTTPClient()
    adaptive = _bedrock_adapter(
        "us.anthropic.claude-opus-4-6-v1",
        http_client=http,
        region="us-gov-east-1",
        reasoning_effort="high",
    )
    adaptive.complete(_request(tmp_path))
    assert http.requests[-1]["body"]["thinking"] == {"type": "adaptive"}
    assert "display" not in http.requests[-1]["body"]["thinking"]

    budget = _bedrock_adapter(
        "anthropic.claude-3-7-sonnet-20250219-v1:0",
        http_client=http,
        region="us-gov-west-1",
        reasoning_effort="high",
    )
    budget.complete(_request(tmp_path))
    assert http.requests[-1]["body"]["thinking"] == {
        "type": "enabled",
        "budget_tokens": 10_500 - 1024,
    }
    assert "display" not in http.requests[-1]["body"]["thinking"]


def test_bedrock_govcloud_model_id_prefix_omits_display(tmp_path):
    # GovCloud detected from the model id prefix even on a non-gov region
    # (amazon-bedrock.ts:939-940): us-gov. and arn:aws-us-gov: both qualify.
    http = CapturingHTTPClient()
    for model_id in (
        "us-gov.anthropic.claude-opus-4-6-v1",
        "arn:aws-us-gov:bedrock:us-east-1::foundation-model/anthropic.claude-opus-4-6-v1",
    ):
        provider = _bedrock_adapter(
            model_id, http_client=http, region="us-east-1", reasoning_effort="high"
        )
        provider.complete(_request(tmp_path))
        assert "display" not in http.requests[-1]["body"]["thinking"]


def test_bedrock_omits_thinking_block_when_reasoning_unset(tmp_path):
    # With thinking off there is no thinking block and therefore no display.
    http = CapturingHTTPClient()
    provider = _bedrock_adapter("us.anthropic.claude-opus-4-6-v1", http_client=http)
    provider.complete(_request(tmp_path))
    assert "thinking" not in http.requests[-1]["body"]
    assert "output_config" not in http.requests[-1]["body"]


def test_bedrock_drops_reserved_headers_before_signing(tmp_path):
    # authorization/host/x-amz-* custom headers must not collide with SigV4.
    http = CapturingHTTPClient()
    provider = _bedrock_adapter(
        "anthropic.claude-3-5-sonnet-20240620-v1:0",
        http_client=http,
        extra_headers={
            "X-Custom": "ok",
            "Authorization": "Bearer nope",
            "x-amz-target": "nope",
            "Host": "evil",
        },
    )
    provider.complete(_request(tmp_path))
    sent = http.requests[-1]
    assert sent["headers"].get("X-Custom") == "ok"
    # the custom Authorization did not override the SigV4 signature
    assert sent["headers"]["Authorization"].startswith("AWS4-HMAC-SHA256")
    assert "x-amz-target" not in sent["headers"]


def test_vertex_catalog_construction(tmp_path):
    from pipy_harness.native.providers.google_vertex import GoogleVertexProvider

    spec = NativeModelSpec(
        provider_name="google-vertex",
        model_id="gemini-2.5-pro",
        display_name="Vertex Gemini",
        api="google-vertex",
        base_url="https://aiplatform.googleapis.com",
        cost=NativeModelCost(),
    )
    resolved = _resolve(spec, tmp_path, {"GOOGLE_CLOUD_API_KEY": "vk"})
    provider = build_provider(resolved, http_client=None)
    assert isinstance(provider, GoogleVertexProvider)
    assert provider.model_id == "gemini-2.5-pro"
    assert provider.provider_name == "google-vertex"
    # The resolved Vertex Express api key is forwarded so the adapter can use
    # api-key (express) mode rather than only the ADC bearer path.
    assert provider.api_key == "vk"


def test_vertex_catalog_no_key_resolves_to_adc(tmp_path):
    # With no Vertex Express key (and no ADC detected) the forwarded api key is
    # None, so the adapter uses its ADC bearer path.
    from pipy_harness.native.providers.google_vertex import GoogleVertexProvider

    spec = NativeModelSpec(
        provider_name="google-vertex",
        model_id="gemini-2.5-pro",
        display_name="Vertex Gemini",
        api="google-vertex",
        base_url="https://aiplatform.googleapis.com",
        cost=NativeModelCost(),
    )
    resolved = _resolve(spec, tmp_path, {})
    provider = build_provider(resolved, http_client=None)
    assert isinstance(provider, GoogleVertexProvider)
    assert provider.api_key is None
    assert provider._resolve_express_api_key() is None


def test_codex_built_by_boundary_before_auth_gate(tmp_path):
    # openai-codex-responses is built directly by the construction boundary (its
    # OAuth/SSE transport + settings-derived RetryPolicy come from options, not
    # the catalog auth path); build_provider dispatches it before the auth gate,
    # so the resolved auth outcome is irrelevant and it is never None.
    from pipy_harness.native.openai_codex_provider import OpenAICodexResponsesProvider
    from pipy_harness.native.provider_construction import ConstructionOptions

    spec = NativeModelSpec(
        provider_name="openai-codex",
        model_id="gpt-5.5",
        display_name="Codex GPT-5.5",
        api="openai-codex-responses",
        base_url="https://chatgpt.com/backend-api/codex",
        cost=NativeModelCost(),
    )
    resolved = _resolve(spec, tmp_path, {})
    provider = build_provider(
        resolved, spec=spec, options=ConstructionOptions(), http_client=None
    )
    assert isinstance(provider, OpenAICodexResponsesProvider)
    assert provider.model_id == "gpt-5.5"


def test_tier3_boundary_constructs_bedrock_from_catalog(tmp_path):
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.providers.bedrock import AmazonBedrockProvider
    from pipy_harness.native.repl_state import (
        ModelRuntime,
        NativeModelSelection,
        NativeReplProviderState,
    )

    state = ProviderCatalogState(
        models_json_path=tmp_path / "models.json",
        auth_store=AuthStore(path=tmp_path / "auth.json"),
        env={"AWS_ACCESS_KEY_ID": "ak", "AWS_SECRET_ACCESS_KEY": "sk"},
        openai_codex_auth_path=tmp_path / "no-codex.json",
    )
    repl_state = NativeReplProviderState(
        selection=NativeModelSelection(
            "amazon-bedrock", "us.anthropic.claude-opus-4-6-v1"
        ),
        model_runtime=ModelRuntime(catalog=state),
        persist_defaults=False,
    )
    provider = repl_state.current_provider()
    assert isinstance(provider, AmazonBedrockProvider)
    assert provider.model_id == "us.anthropic.claude-opus-4-6-v1"


# ---- The idle timeout reaches every adapter ---------------------------------


@pytest.mark.parametrize("timeout", [7.0, None])
@pytest.mark.parametrize(
    "api",
    [
        "anthropic-messages",
        "amazon-bedrock",
        "azure-openai-responses",
        "cloudflare-workers-ai",
        "google-generative-ai",
        "google-vertex",
        "mistral",
        "openai-codex-responses",
        "openai-completions",
        "openai-responses",
    ],
)
def test_every_adapter_waits_for_the_configured_idle_timeout(tmp_path, api, timeout):
    """An adapter that does not stream waits that long for its whole answer: a
    fixed 60 seconds failed every slower one and asked for it again."""
    from pipy_harness.native.provider_construction import ConstructionOptions
    from pipy_harness.native.settings import DEFAULT_HTTP_IDLE_TIMEOUT_MS

    spec = NativeModelSpec(
        provider_name="custom",
        model_id="model",
        display_name="Model",
        api=api,
        base_url="https://example.test/v1",
        cost=NativeModelCost(),
    )
    resolved = _resolve(
        spec,
        tmp_path,
        {},
        models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
    )
    options = ConstructionOptions(idle_timeout_seconds=timeout)
    configured: Any = build_provider(resolved, spec=spec, options=options)
    default: Any = build_provider(resolved, spec=spec)
    assert configured.timeout_seconds == timeout
    assert default.timeout_seconds == DEFAULT_HTTP_IDLE_TIMEOUT_MS / 1000


def test_the_configured_idle_timeout_reaches_the_request(tmp_path):
    from pipy_harness.native.provider_construction import ConstructionOptions

    class Client(CapturingHTTPClient):
        timeouts: list[float | None] = []

        def post_json(self, url, *, timeout_seconds, **kwargs):
            self.timeouts.append(timeout_seconds)
            return super().post_json(url, timeout_seconds=timeout_seconds, **kwargs)

    spec = NativeModelSpec(
        provider_name="custom",
        model_id="model",
        display_name="Model",
        api="openai-completions",
        base_url="https://example.test/v1",
        cost=NativeModelCost(),
    )
    client = Client()
    provider = build_provider(
        _resolve(
            spec,
            tmp_path,
            {},
            models_json_auth=ProviderAuthRequestConfig(api_key="k", headers={}),
        ),
        spec=spec,
        options=ConstructionOptions(idle_timeout_seconds=90),
        http_client=client,
    )
    provider.complete(_request(tmp_path))
    assert client.timeouts == [90]


def test_ds4_uses_the_configured_idle_timeout():
    from pipy_harness.native.provider_construction import (
        ConstructionOptions,
        build_builtin_provider,
    )
    from pipy_harness.native.repl_state import NativeModelSelection

    provider: Any = build_builtin_provider(
        NativeModelSelection("ds4", "deepseek"),
        ConstructionOptions(idle_timeout_seconds=90),
    )
    assert provider.timeout_seconds == 90
