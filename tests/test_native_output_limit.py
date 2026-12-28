"""The output limit of Claude requests (Pi ``clampMaxTokensToContext``)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentMessageUsage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.auth_store import AuthStore
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.coding.compaction import summary_text
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.provider_construction import (
    build_provider,
    resolve_construction,
)
from pipy_harness.native.providers.anthropic_messages import (
    AnthropicProvider,
    JsonResponse,
)
from pipy_harness.native.providers.google_generative_ai import (
    GoogleGenerativeAIProvider,
)
from pipy_harness.native.providers.output_limit import output_limit, thinking_budget

REQUEST = ProviderRequest("", "", "anthropic", "claude-test", Path("/"))


def _measured(total: int, trailing: str = "") -> ProviderRequest:
    answer = AgentAssistantMessage(
        ProductContent("ok"), usage=AgentMessageUsage(total_tokens=total)
    )
    messages = (
        AgentUserMessage(ProductContent("hi")),
        answer,
        AgentUserMessage(ProductContent(trailing)),
    )
    return replace(REQUEST, messages=messages)


@pytest.mark.parametrize(
    ("used", "expected"),
    [
        # The whole model limit while it fits beside the input.
        (10_000, 64_000),
        # 200,000 - 130,000 leaves 70,000, less a margin of 15 % of the input.
        (130_000, 50_500),
        # That margin would leave under 32,768: the fixed margin, that much.
        (150_000, 32_768),
        (180_000, 200_000 - 180_000 - 4_096),
        # Never less than the fixed limit earlier versions sent.
        (199_000, 4_096),
        (250_000, 4_096),
    ],
)
def test_the_limit_leaves_room_for_the_measured_input(used: int, expected: int) -> None:
    limit = output_limit(_measured(used), (), max_tokens=64_000, context_window=200_000)
    assert limit == expected


def test_text_after_the_last_answer_counts() -> None:
    request = _measured(100_000, "x" * 4 * 50_000)
    assert (
        output_limit(request, (), max_tokens=64_000, context_window=200_000) == 32_768
    )


def test_a_request_without_usage_is_estimated_whole() -> None:
    request = replace(REQUEST, system_prompt="s" * 400_000, user_prompt="u" * 200_000)
    tools = [{"description": "d" * 80_000}]
    # 100,000 + 50,000 + a little over 20,000 tokens used.
    limit = output_limit(request, tools, max_tokens=64_000, context_window=200_000)
    assert 25_000 < limit < 200_000 - 170_000 - 4_096


@pytest.mark.parametrize("window", [None, 0])
def test_an_unknown_window_sends_the_limit_as_it_is(window: int | None) -> None:
    request = _measured(500_000)
    assert output_limit(request, (), max_tokens=9_000, context_window=window) == 9_000


def test_a_small_model_limit_is_never_raised() -> None:
    assert (
        output_limit(_measured(10), (), max_tokens=1_000, context_window=8_000) == 1_000
    )


def test_a_thinking_budget_leaves_room_for_the_answer() -> None:
    assert thinking_budget(16_384, 64_000) == 16_384
    assert thinking_budget(16_384, 8_192) == 8_192 - 1_024
    assert thinking_budget(16_384, 500) == 0


@pytest.mark.parametrize(
    ("provider", "api"),
    [("anthropic", "anthropic-messages"), ("amazon-bedrock", "amazon-bedrock")],
)
def test_the_catalog_limits_reach_the_adapter(
    provider: str, api: str, tmp_path: Path
) -> None:
    spec = NativeModelSpec(
        provider,
        "claude-test",
        "Test",
        api,
        base_url="https://example.invalid/v1/messages",
        context_window=200_000,
        max_tokens=64_000,
    )
    env = {"AWS_ACCESS_KEY_ID": "id", "AWS_SECRET_ACCESS_KEY": "secret"}
    resolved = resolve_construction(
        spec,
        store=AuthStore(path=tmp_path / "auth.json"),
        env=env,
        runtime_api_key="key",
        models_json_auth=None,
        thinking_level=None,
    )
    port = build_provider(resolved)
    assert (getattr(port, "max_tokens"), getattr(port, "context_window")) == (
        64_000,
        200_000,
    )


@pytest.mark.parametrize(
    ("timeout", "expected"),
    [
        # A request that does not stream has its timeout for the whole answer.
        (300.0, 10_500),
        (600.0, 21_000),
        (12.0, 4_096),
        (3_600.0, 64_000),
        # No timeout, no limit from it.
        (None, 64_000),
        (0, 64_000),
    ],
)
def test_the_limit_fits_the_timeout(timeout: float | None, expected: int) -> None:
    limit = output_limit(
        _measured(10),
        (),
        max_tokens=64_000,
        context_window=200_000,
        timeout_seconds=timeout,
    )
    assert limit == expected


class _Answers:
    def __init__(self, body: dict[str, Any]) -> None:
        self.body = body
        self.sent: list[Any] = []

    def post_json(self, url: str, *, body: Any, **_: Any) -> JsonResponse:
        self.sent.append(body)
        return JsonResponse(status_code=200, body=self.body)


@pytest.mark.parametrize(("reason", "kept"), [("end_turn", "ok"), ("max_tokens", None)])
def test_a_cut_off_claude_answer_is_no_summary(reason: str, kept: str | None) -> None:
    http = _Answers(
        {"stop_reason": reason, "content": [{"type": "text", "text": "ok"}]}
    )
    provider = AnthropicProvider(
        model_id="claude-test",
        api_key="k",
        http_client=http,
        max_tokens=64_000,
        context_window=200_000,
    )
    assert summary_text(provider.complete(REQUEST)) == kept
    assert http.sent[0]["max_tokens"] == 10_500


@pytest.mark.parametrize(("reason", "kept"), [("STOP", "ok"), ("MAX_TOKENS", None)])
def test_a_cut_off_gemini_answer_is_no_summary(reason: str, kept: str | None) -> None:
    candidate = {"content": {"parts": [{"text": "ok"}]}, "finishReason": reason}
    provider = GoogleGenerativeAIProvider(
        model_id="gemini-test",
        api_key="k",
        http_client=_Answers({"candidates": [candidate]}),
    )
    assert summary_text(provider.complete(REQUEST)) == kept
