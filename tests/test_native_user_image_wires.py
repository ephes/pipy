"""A user message's images in each provider adapter family's request (DE44o).

Pi ``convertMessages`` sends a user message's ``content: [text, ...images]``
as one user message of text then image blocks on every wire, in every
request whose history holds it: Anthropic (and Claude on Bedrock), OpenAI
Responses (OpenAI, Azure, Codex), Google Generative AI and Vertex, and Chat
Completions (OpenAI-compatible, Mistral, OpenRouter, Cloudflare). A model
without image input gets a placeholder text instead (Pi
``downgradeUnsupportedImages``). Only a durable RPC input carries such
images (DE44n); the ordinary ``@image:`` attachments are unchanged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.agent.content import ImageContent
from pipy_harness.native.agent.messages import (
    NON_VISION_USER_IMAGE_PLACEHOLDER,
    without_unsupported_images,
)
from pipy_harness.native.http import ProviderHTTPError
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.provider import copilot_dynamic_headers
from pipy_harness.native.providers.anthropic_messages_wire import messages_payload
from pipy_harness.native.providers.chat_completions_wire import (
    ChatTranscriptOptions,
    chat_transcript,
)
from pipy_harness.native.providers.google_generate_content_wire import (
    gemini_contents,
)
from pipy_harness.native.providers.openai_responses_wire import responses_input

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
JPEG = "/9j/4AAQSkZJRgABAQ=="
PNG_URL = f"data:image/png;base64,{PNG}"
JPEG_URL = f"data:image/jpeg;base64,{JPEG}"
IMAGES = (ImageContent(PNG, "image/png"), ImageContent(JPEG, "image/jpeg"))


def _request(*messages: Any) -> ProviderRequest:
    return ProviderRequest(
        system_prompt="",
        user_prompt="again",
        provider_name="provider",
        model_id="model",
        cwd=Path("/unused"),
        messages=messages,
    )


LOOK = AgentUserMessage(ProductContent("look"), IMAGES)
ANSWER = AgentAssistantMessage(ProductContent("seen"))
AGAIN = AgentUserMessage(ProductContent("again"))
# An earlier turn's images stay in a later request's history.
HISTORY = _request(LOOK, ANSWER, AGAIN)


def test_anthropic_and_bedrock_send_the_text_then_the_images() -> None:
    for payload in (
        messages_payload(
            HISTORY, parse_error_class=ProviderHTTPError, coalesce_tool_results=True
        ),
        # The Bedrock adapter uses the same converter without extensions.
        messages_payload(HISTORY, parse_error_class=ProviderHTTPError),
    ):
        assert payload == [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "look"},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": PNG,
                        },
                    },
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": JPEG,
                        },
                    },
                ],
            },
            {"role": "assistant", "content": [{"type": "text", "text": "seen"}]},
            {"role": "user", "content": [{"type": "text", "text": "again"}]},
        ]


def test_anthropic_leaves_out_a_blank_text_before_images() -> None:
    """Pi drops a user message's whitespace-only text blocks."""
    payload: Any = messages_payload(
        _request(AgentUserMessage(ProductContent(" "), IMAGES[:1])),
        parse_error_class=ProviderHTTPError,
    )
    assert [block["type"] for block in payload[0]["content"]] == ["image"]


def test_openai_responses_sends_input_text_then_input_images() -> None:
    items: Any = responses_input(HISTORY, parse_error_class=ProviderHTTPError)
    users = [item["content"] for item in items if item.get("role") == "user"]
    assert users == [
        [
            {"type": "input_text", "text": "look"},
            {"type": "input_image", "detail": "auto", "image_url": PNG_URL},
            {"type": "input_image", "detail": "auto", "image_url": JPEG_URL},
        ],
        [{"type": "input_text", "text": "again"}],
    ]


def test_gemini_sends_the_text_then_inline_data_parts() -> None:
    contents: Any = gemini_contents(HISTORY, parse_error_class=ProviderHTTPError)
    users = [content["parts"] for content in contents if content["role"] == "user"]
    assert users == [
        [
            {"text": "look"},
            {"inlineData": {"mimeType": "image/png", "data": PNG}},
            {"inlineData": {"mimeType": "image/jpeg", "data": JPEG}},
        ],
        [{"text": "again"}],
    ]


def test_chat_completions_sends_text_and_image_url_parts() -> None:
    for options in (
        ChatTranscriptOptions(),
        ChatTranscriptOptions(api="mistral-conversations"),
    ):
        messages = chat_transcript(HISTORY, options).messages
        users = [m["content"] for m in messages if m["role"] == "user"]
        assert users == [
            [
                {"type": "text", "text": "look"},
                {"type": "image_url", "image_url": {"url": PNG_URL}},
                {"type": "image_url", "image_url": {"url": JPEG_URL}},
            ],
            # A message without images keeps the plain string content.
            "again",
        ]
    # Pi leaves out an empty text part.
    empty = chat_transcript(
        _request(AgentUserMessage(ProductContent(""), IMAGES[:1]))
    ).messages
    assert empty[-1]["content"] == [
        {"type": "image_url", "image_url": {"url": PNG_URL}}
    ]


def test_a_downgraded_history_carries_no_user_image_in_any_family() -> None:
    downgraded = _request(*without_unsupported_images(HISTORY.messages))
    wires: list[Any] = [
        messages_payload(downgraded, parse_error_class=ProviderHTTPError),
        responses_input(downgraded, parse_error_class=ProviderHTTPError),
        gemini_contents(downgraded, parse_error_class=ProviderHTTPError),
        chat_transcript(downgraded).messages,
    ]
    assert NON_VISION_USER_IMAGE_PLACEHOLDER == (
        "(image omitted: model does not support images)"
    )
    for wire in wires:
        text = repr(wire)
        assert PNG not in text and JPEG not in text
        # One placeholder for the message's run of images, as Pi.
        assert text.count(NON_VISION_USER_IMAGE_PLACEHOLDER) == 1
    # The stored message is untouched.
    assert LOOK.images == IMAGES


def test_copilot_requests_with_a_user_image_in_the_history_are_vision_requests() -> (
    None
):
    headers = copilot_dynamic_headers(HISTORY, images_sent=False)
    assert headers["Copilot-Vision-Request"] == "true"
    plain = copilot_dynamic_headers(_request(AGAIN), images_sent=False)
    assert "Copilot-Vision-Request" not in plain
    downgraded = _request(*without_unsupported_images(HISTORY.messages))
    assert "Copilot-Vision-Request" not in copilot_dynamic_headers(
        downgraded, images_sent=False
    )
