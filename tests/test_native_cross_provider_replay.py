"""Cross-provider target-safe replay of durable tool correlations."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from pipy_harness import sdk
from pipy_harness.native._provider_helpers import envelope_to_chat_message
from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.content import (
    REDACTED_THINKING_TEXT,
    TextContent,
    ThinkingContent,
)
from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.deferred_tools import short_hash
from pipy_harness.native.http import JsonResponse, ProviderHTTPError
from pipy_harness.native.providers.anthropic_messages import AnthropicProvider
from pipy_harness.native.providers.anthropic_messages_wire import envelope_to_message
from pipy_harness.native.providers.google_generate_content_wire import (
    envelope_to_content,
)
from pipy_harness.native.providers.openai_responses_wire import (
    OPENAI_TOOL_CALL_PROVIDERS,
    ResponsesReplay,
)
from pipy_harness.native.providers.replay_content import ReplayTarget
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.native.tool_call_ids import portable_tool_correlation_id
from pipy_harness.native.tools.read import ReadTool

RAW_CODEX_CORRELATION = "call_abc|fc_abc"
PORTABLE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class _FakeAnthropicHTTPClient:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        body: Mapping[str, Any],
        timeout_seconds: float | None,
        cancel_token: CancelToken | None = None,
    ) -> JsonResponse:
        del cancel_token
        self.requests.append(
            {
                "url": url,
                "headers": dict(headers),
                "body": dict(body),
                "timeout_seconds": timeout_seconds,
            }
        )
        return JsonResponse(
            status_code=200,
            body={
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "continued"}],
                "usage": {},
            },
        )


def _tool_history(
    correlation: str = RAW_CODEX_CORRELATION,
) -> tuple[AgentAssistantMessage, AgentToolResultMessage]:
    return (
        AgentAssistantMessage(
            content=ProductContent("calling read"),
            tool_calls=(
                AgentToolCall(
                    provider_correlation_id=correlation,
                    tool_name="read",
                    arguments_json=ProductContent('{"path":"README.md"}'),
                ),
            ),
        ),
        AgentToolResultMessage(
            tool_request_id="pipy-tool-history",
            tool_name="read",
            content=ProductContent("stored tool output"),
            provider_correlation_id=correlation,
        ),
    )


def test_portable_tool_correlation_id_preserves_safe_ids_and_hashes_unsafe_ids() -> (
    None
):
    safe = "Call_42-safe"
    unsafe = RAW_CODEX_CORRELATION

    assert portable_tool_correlation_id(safe) == safe
    mapped = portable_tool_correlation_id(unsafe)
    assert mapped == "tc_27XnRLF9g0mabGGhYhGHjtmQt15xoIGFbpkYklnGtrs"
    assert PORTABLE_ID_RE.fullmatch(mapped)
    assert len(mapped) <= 64
    assert portable_tool_correlation_id(mapped) == mapped
    assert portable_tool_correlation_id("call_def|fc_def") != mapped


def test_shared_wires_pair_the_same_portable_tool_correlation_id() -> None:
    assistant, result = _tool_history()
    expected = portable_tool_correlation_id(RAW_CODEX_CORRELATION)

    chat_call = envelope_to_chat_message(assistant)
    chat_result = envelope_to_chat_message(result)
    assert chat_call["tool_calls"][0]["id"] == expected
    assert chat_result["tool_call_id"] == expected

    anthropic_call = envelope_to_message(assistant, parse_error_class=ProviderHTTPError)
    anthropic_result = envelope_to_message(result, parse_error_class=ProviderHTTPError)
    anthropic_call_content = anthropic_call["content"]
    anthropic_result_content = anthropic_result["content"]
    assert isinstance(anthropic_call_content, list)
    assert isinstance(anthropic_result_content, list)
    assert isinstance(anthropic_call_content[1], dict)
    assert isinstance(anthropic_result_content[0], dict)
    assert anthropic_call_content[1]["id"] == expected
    assert anthropic_result_content[0]["tool_use_id"] == expected

    # Responses targets split Pi's compound id: the call part keeps its safe
    # bytes, and a foreign item id becomes ``fc_<shortHash>`` (Pi
    # ``normalizeToolCallId``) for a target that accepts compound ids.
    replay = ResponsesReplay(
        ReplayTarget("openai", "openai-responses", "gpt-test"),
        OPENAI_TOOL_CALL_PROVIDERS,
        ProviderHTTPError,
    )
    responses_call = replay.items(assistant, 0)
    responses_result = replay.items(result, 1)
    assert responses_call[1]["call_id"] == "call_abc"
    assert responses_call[1]["id"] == f"fc_{short_hash('fc_abc')}"
    assert responses_result[0]["call_id"] == "call_abc"

    google_call = envelope_to_content(assistant, parse_error_class=ProviderHTTPError)
    google_result = envelope_to_content(result, parse_error_class=ProviderHTTPError)
    assert google_call["parts"][1]["functionCall"]["id"] == expected
    assert google_result["parts"][0]["functionResponse"]["id"] == expected


@pytest.mark.parametrize(
    ("returned_id", "expected"),
    [
        ("returned-call", "returned-call"),
        (None, "google-tool-0"),
        ("", "google-tool-0"),
        (12, "google-tool-0"),
    ],
)
def test_google_response_retains_returned_id_or_uses_existing_fallback(
    returned_id: object, expected: str
) -> None:
    from pipy_harness.native.providers.google_generate_content_wire import (
        extract_tool_calls,
    )

    calls = extract_tool_calls(
        [{"functionCall": {"id": returned_id, "name": "read", "args": {}}}],
        tool_call_provider_prefix="google",
    )
    assert calls[0].provider_correlation_id == expected


def test_reopened_codex_tool_history_projects_pair_for_anthropic_without_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path / "sessions")
    tree.append_message(AgentUserMessage(ProductContent("historical request")))
    assistant, result = _tool_history()
    tree.append_message(assistant)
    tree.append_message(result)
    assert tree.path is not None
    raw_before = tree.path.read_text(encoding="utf-8")

    def forbid_historical_execution(
        self: ReadTool, request: object, context: object
    ) -> object:
        del self, request, context
        raise AssertionError("reopening history must not execute historical tools")

    monkeypatch.setattr(ReadTool, "invoke", forbid_historical_execution)
    client = _FakeAnthropicHTTPClient()
    provider = AnthropicProvider(
        model_id="claude-test", api_key="test-key", http_client=client
    )

    with sdk.open_product_session(
        workspace=tmp_path, session_path=tree.path, provider=provider
    ) as reopened:
        snapshot = reopened.submit("continue")

    payload = client.requests[0]["body"]["messages"]
    tool_use = payload[1]["content"][1]
    tool_result = payload[2]["content"][0]
    expected = portable_tool_correlation_id(RAW_CODEX_CORRELATION)
    assert tool_use["id"] == tool_result["tool_use_id"] == expected
    historical = snapshot.messages[1:3]
    assert historical[0] == assistant and historical[1] == result
    assert RAW_CODEX_CORRELATION in tree.path.read_text(encoding="utf-8")
    assert tree.path.read_text(encoding="utf-8").startswith(raw_before)


@pytest.mark.parametrize("target_model", ["claude-source", "claude-target"])
def test_reopened_thinking_projects_for_target_without_rewriting_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target_model: str
) -> None:
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path / "sessions")
    _, result = _tool_history("toolu_history")
    assistant = AgentAssistantMessage.from_blocks(
        [
            ThinkingContent("Private source plan", "sig-source"),
            ThinkingContent(REDACTED_THINKING_TEXT, "opaque-source", redacted=True),
            TextContent("Reading the file."),
            AgentToolCall(
                "toolu_history", "read", ProductContent('{"path":"README.md"}')
            ),
        ],
        provider="anthropic",
        api="anthropic-messages",
        model="claude-source",
    )
    tree.append_message(AgentUserMessage(ProductContent("historical request")))
    tree.append_message(assistant)
    tree.append_message(result)
    assert tree.path is not None
    original_bytes = tree.path.read_bytes()
    # Continue a durable copy, so both source immutability and the replay
    # file's original history prefix can be checked after ordinary appends.
    replay_path = tmp_path / "replay.jsonl"
    replay_path.write_bytes(original_bytes)

    def forbid_historical_execution(
        self: ReadTool, request: object, context: object
    ) -> object:
        del self, request, context
        raise AssertionError("reopening history must not execute historical tools")

    monkeypatch.setattr(ReadTool, "invoke", forbid_historical_execution)
    client = _FakeAnthropicHTTPClient()
    provider = AnthropicProvider(
        model_id=target_model, api_key="test-key", http_client=client
    )
    with sdk.open_product_session(
        workspace=tmp_path, session_path=replay_path, provider=provider
    ) as reopened:
        snapshot = reopened.submit("continue")

    assert len(client.requests) == 1
    payload = client.requests[0]["body"]["messages"]
    expected_content: list[dict[str, Any]] = []
    if target_model == "claude-source":
        expected_content.extend(
            [
                {
                    "type": "thinking",
                    "thinking": "Private source plan",
                    "signature": "sig-source",
                },
                {"type": "redacted_thinking", "data": "opaque-source"},
            ]
        )
    expected_content.extend(
        [
            {"type": "text", "text": "Reading the file."},
            {
                "type": "tool_use",
                "id": "toolu_history",
                "name": "read",
                "input": {"path": "README.md"},
            },
        ]
    )
    assert payload[1] == {"role": "assistant", "content": expected_content}
    assert payload[2]["content"] == [
        {
            "type": "tool_result",
            "tool_use_id": "toolu_history",
            "content": "stored tool output",
        }
    ]
    historical = snapshot.messages[1:3]
    assert historical == (assistant, result)
    restored = historical[0]
    assert isinstance(restored, AgentAssistantMessage)
    assert (restored.provider, restored.api, restored.model) == (
        "anthropic",
        "anthropic-messages",
        "claude-source",
    )
    assert restored.ordered_content() == assistant.ordered_content()
    assert replay_path.read_bytes().startswith(original_bytes)
    assert tree.path.read_bytes() == original_bytes
    durable_history = NativeSessionTree.open(replay_path).build_context().messages
    assert durable_history[1:3] == (assistant, result)


@pytest.mark.parametrize("kind", ["scalar", "structured", "legacy"])
@pytest.mark.parametrize("mismatch", [None, "provider", "api", "model"])
def test_chat_reopen_projects_exact_reasoning_and_never_executes_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, mismatch: str | None
) -> None:
    from provider_chat_completions_contract import FakeJsonHTTPClient

    from pipy_harness.native.providers.openai_completions import (
        OpenAIChatCompletionsProvider,
    )

    details = [
        {
            "type": "reasoning.encrypted",
            "id": "reasoning-id",
            "data": "opaque",
            "extra": {"kept": True},
        }
    ]
    signature = json.dumps(details) if kind == "structured" else "reasoning_content"
    legacy = json.dumps(details[0]) if kind == "legacy" else None
    assistant = AgentAssistantMessage.from_blocks(
        [
            ThinkingContent("historical plan", signature),
            TextContent("Reading the file."),
            AgentToolCall(
                "historical-call",
                "read",
                ProductContent('{"path":"README.md"}'),
                thought_signature=legacy,
            ),
        ],
        provider="source" if mismatch == "provider" else "custom-chat",
        api="other-api" if mismatch == "api" else "openai-completions",
        model="other-model" if mismatch == "model" else "chat-model",
    )
    result = AgentToolResultMessage(
        tool_request_id="pipy-tool-history",
        tool_name="read",
        content=ProductContent("stored output"),
        is_error=False,
        provider_correlation_id="historical-call",
    )
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path / "sessions")
    tree.append_message(AgentUserMessage(ProductContent("historical request")))
    tree.append_message(assistant)
    tree.append_message(result)
    assert tree.path is not None
    source_bytes = tree.path.read_bytes()
    replay_path = tmp_path / "replay.jsonl"
    replay_path.write_bytes(source_bytes)

    def forbid_execution(self, request, context):
        raise AssertionError("reopen must not invoke a historical tool")

    monkeypatch.setattr(ReadTool, "invoke", forbid_execution)
    client = FakeJsonHTTPClient(
        JsonResponse(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": "continued",
                            "reasoning": "new captured plan",
                            "reasoning_details": details,
                        },
                        "finish_reason": "stop",
                    }
                ]
            },
        )
    )
    provider = OpenAIChatCompletionsProvider(
        "chat-model", api_key="test", provider_name="custom-chat", http_client=client
    )
    with sdk.open_product_session(
        workspace=tmp_path, session_path=replay_path, provider=provider
    ) as reopened:
        snapshot = reopened.submit("continue")
    wire = next(
        m for m in client.requests[0]["body"]["messages"] if m["role"] == "assistant"
    )
    assert wire["content"] == "Reading the file."
    assert wire["tool_calls"][0]["id"] == "historical-call"
    tool_wire = next(
        m for m in client.requests[0]["body"]["messages"] if m["role"] == "tool"
    )
    assert tool_wire == {
        "role": "tool",
        "tool_call_id": "historical-call",
        "content": "stored output",
    }
    if mismatch is not None:
        assert "reasoning_content" not in wire and "reasoning_details" not in wire
    elif kind == "scalar":
        assert (
            wire["reasoning_content"] == "historical plan"
            and "reasoning_details" not in wire
        )
    else:
        assert wire["reasoning_details"] == details and "reasoning_content" not in wire
    assert snapshot.messages[1:3] == (assistant, result)
    assert (
        tree.path.read_bytes() == source_bytes
        and replay_path.read_bytes().startswith(source_bytes)
    )
    restored = NativeSessionTree.open(replay_path).build_context().messages
    assert restored[1:3] == (assistant, result)
    captured = restored[-1]
    assert isinstance(captured, AgentAssistantMessage)
    assert (captured.provider, captured.api, captured.model) == (
        "custom-chat",
        "openai-completions",
        "chat-model",
    )
    assert captured.thinking_blocks() == (
        ThinkingContent("new captured plan", json.dumps(details, ensure_ascii=False)),
    )
    # An ordinary second durable reopen must replay the newly captured result,
    # not just hand-seeded historical signatures.
    with sdk.open_product_session(
        workspace=tmp_path, session_path=replay_path, provider=provider
    ) as reopened:
        snapshot = reopened.submit("continue again")
    new_wire = [
        m for m in client.requests[-1]["body"]["messages"] if m["role"] == "assistant"
    ][-1]
    assert (
        new_wire["content"] == "continued" and new_wire["reasoning_details"] == details
    )
    assert "reasoning" not in new_wire
    assert (
        tree.path.read_bytes() == source_bytes
        and replay_path.read_bytes().startswith(source_bytes)
    )
    assert NativeSessionTree.open(replay_path).build_context().messages[1:3] == (
        assistant,
        result,
    )
