"""Shared Anthropic Messages wire-translation helpers.

Both the first-party Anthropic Messages adapter
(``providers/anthropic_messages``) and the Amazon Bedrock InvokeModel adapter
(``providers/bedrock``) speak the identical Anthropic Messages
request/response wire shape (Bedrock wraps the same body inside its InvokeModel
envelope). This module owns the byte-identical translation in both directions:

- :func:`messages_payload` serializes canonical ``ProviderRequest`` messages into
  the Anthropic ``messages`` list (``text``/``tool_use``/``tool_result`` blocks),
  with the legacy single-turn shape.
- :func:`envelope_to_message` translates one ``AgentMessage`` envelope.
- :func:`convert_tool_result` turns one tool-result envelope into a
  ``tool_result`` block.
- :func:`anthropic_cache_control`, :func:`system_blocks` and
  :func:`apply_last_user_cache_breakpoint` place Pi's prompt-cache markers
  (each adapter decides where they apply).
- :func:`parse_response` / :func:`extract_final_text` /
  :func:`extract_tool_calls` turn a success body into a
  :class:`ParsedAnthropicMessagesResponse`.

The two adapters differ only where they genuinely differ, threaded through as
parameters here:

- the per-provider parse-error class (``parse_error_class``);
- the tool-call provider prefix used to synthesize a correlation id when the
  response omits one (``tool_call_provider_prefix``, e.g. ``"anthropic"`` vs
  ``"bedrock"``);
- the human-readable response label used in parse-error messages
  (``response_label``, e.g. ``"Anthropic"`` vs ``"Bedrock"``); and
- the Anthropic-only message extensions Bedrock omits: consecutive
  tool-result coalescing (``coalesce_tool_results``), later system messages
  (``items``/``native_tool_changes``), and image-attachment blocks
  (``attach_images``). Bedrock passes none of them and gets the plain
  per-envelope translation.

Auth, URL/region resolution, SigV4 signing, thinking mapping, and the two
provider dataclasses and their separate error hierarchies stay in the adapter
modules.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pipy_harness.capture import sanitize_text
from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentMessage,
    AgentSystemMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.content import (
    REDACTED_THINKING_TEXT,
    TextContent,
    ThinkingContent,
    tool_result_images,
)
from pipy_harness.native.agent.system_messages import render_system_message_update
from pipy_harness.native.http import ProviderHTTPError, extract_anthropic_usage
from pipy_harness.native.models import (
    CacheRetention,
    ProviderContentBlock,
    ProviderRequest,
    ProviderToolCall,
)
from pipy_harness.native.providers.replay_content import (
    TOOL_IMAGE_ONLY_TEXT,
    ReplayTarget,
    transform_assistant_blocks,
)
from pipy_harness.native.tool_call_ids import portable_tool_correlation_id


@dataclass(frozen=True, slots=True)
class ParsedAnthropicMessagesResponse:
    """Parsed Anthropic Messages body shared by the Anthropic and Bedrock adapters."""

    final_text: str | None
    usage: dict[str, int | float]
    stop_reason: str
    tool_calls: tuple[ProviderToolCall, ...] = ()
    # Pi's ordered content: thinking (signed or redacted), text, tool calls.
    content_blocks: tuple[ProviderContentBlock, ...] = ()


# Last-block types Pi's Anthropic adapter marks with the conversation
# breakpoint (``anthropic-messages.ts:1407-1432``), including a trailing
# system message's native tool changes.
ANTHROPIC_CACHEABLE_LAST_BLOCK_TYPES = frozenset(
    {"text", "image", "tool_result", "tool_addition", "tool_removal"}
)


def anthropic_cache_control(
    retention: CacheRetention, *, long_ttl: bool
) -> dict[str, str] | None:
    """Pi ``getCacheControl``: ``None`` for retention ``none``.

    Otherwise an ephemeral marker; ``ttl: "1h"`` only for ``long`` retention
    when ``long_ttl`` allows it. Short retention sends no ``ttl`` (the API's
    5-minute default).
    """

    if retention == "none":
        return None
    if retention == "long" and long_ttl:
        return {"type": "ephemeral", "ttl": "1h"}
    return {"type": "ephemeral"}


def system_blocks(
    system_prompt: str, cache_control: Mapping[str, str] | None
) -> list[dict[str, object]] | None:
    """The system prompt as one text block, or ``None`` when it is empty.

    Pi sends ``system`` only for non-empty text, always as a block list, with
    the cache marker on that block when caching is on.
    """

    if not system_prompt:
        return None
    block: dict[str, object] = {"type": "text", "text": system_prompt}
    if cache_control is not None:
        block["cache_control"] = dict(cache_control)
    return [block]


def apply_last_user_cache_breakpoint(
    items: list[dict[str, object]],
    cache_control: Mapping[str, str] | None,
    *,
    eligible_types: frozenset[str] | None,
) -> None:
    """Mark the last block of the last message when it is a user or system turn.

    ``eligible_types`` limits which last-block types take the marker (Pi's
    Anthropic rule); ``None`` accepts any block (Pi's Bedrock cache point is
    appended whatever the last block is). An assistant last message gets none.
    """

    if cache_control is None or not items:
        return
    last = items[-1]
    if last.get("role") not in ("user", "system"):
        return
    content = last.get("content")
    if isinstance(content, str):
        last["content"] = [
            {"type": "text", "text": content, "cache_control": dict(cache_control)}
        ]
        return
    if not isinstance(content, list) or not content:
        return
    block = content[-1]
    if not isinstance(block, dict):
        return
    if eligible_types is not None and block.get("type") not in eligible_types:
        return
    block["cache_control"] = dict(cache_control)


def messages_payload(
    request: ProviderRequest,
    *,
    parse_error_class: type[ProviderHTTPError],
    items: Sequence[AgentMessage | AgentSystemMessage] | None = None,
    native_tool_changes: bool = False,
    attach_images: bool = False,
    coalesce_tool_results: bool = False,
    target: ReplayTarget | None = None,
) -> list[dict[str, object]]:
    """Serialize a ``ProviderRequest`` into the Anthropic ``messages`` payload.

    ``target`` is the model the request goes to: its own thinking blocks are
    replayed with their signatures; another model's thinking is omitted (Pi
    ``transformMessages``).

    ``items`` is the resolved transcript (later system messages interleaved;
    ``providers/transcript.py``), defaulting to the request's messages.
    ``coalesce_tool_results`` and ``attach_images`` are the Anthropic-only
    extensions: consecutive tool results collapse into one user turn, and the
    current user turn gains base64 ``image`` blocks. Bedrock passes neither.

    A later system message (Pi ``convertMessages``) becomes a ``system``-role
    message: its rendered update as a text block and, with native tool
    changes, ``tool_removal`` then ``tool_addition`` blocks. It is held and
    emitted directly before the next assistant message or at the end, since
    Anthropic rejects anything between a ``tool_use`` and its results.
    """

    transcript = tuple(request.messages) if items is None else tuple(items)
    if not transcript:
        payload: list[dict[str, object]] = [
            {
                "role": "user",
                "content": [{"type": "text", "text": request.user_prompt}],
            }
        ]
    else:
        payload = []
        pending: list[dict[str, object]] = []
        index = 0
        while index < len(transcript):
            item = transcript[index]
            index += 1
            if isinstance(item, AgentSystemMessage):
                message = _system_message(item, native_tool_changes)
                if message is not None:
                    pending.append(message)
                continue
            if isinstance(item, AgentAssistantMessage):
                payload.extend(pending)
                pending.clear()
            if coalesce_tool_results and isinstance(item, AgentToolResultMessage):
                results = [convert_tool_result(item)]
                while index < len(transcript) and isinstance(
                    transcript[index], AgentToolResultMessage
                ):
                    following = transcript[index]
                    assert isinstance(following, AgentToolResultMessage)
                    results.append(convert_tool_result(following))
                    index += 1
                payload.append({"role": "user", "content": results})
                continue
            payload.append(
                envelope_to_message(
                    item, parse_error_class=parse_error_class, target=target
                )
            )
        payload.extend(pending)
    if attach_images:
        _attach_images(payload, request)
    return payload


def _system_message(
    message: AgentSystemMessage, native_tool_changes: bool
) -> dict[str, object] | None:
    blocks: list[dict[str, object]] = []
    text = render_system_message_update(message)
    if text:
        blocks.append({"type": "text", "text": text})
    if native_tool_changes:
        blocks.extend(
            {"type": "tool_removal", "tool": {"type": "tool_reference", "name": name}}
            for name in message.tools_removed
        )
        blocks.extend(
            {
                "type": "tool_addition",
                "tool": {"type": "tool_reference", "name": tool.name},
            }
            for tool in message.tools_added
        )
    return {"role": "system", "content": blocks} if blocks else None


def _attach_images(items: list[dict[str, object]], request: ProviderRequest) -> None:
    """Append base64 image blocks to the latest user message in ``items``.

    Image attachments belong to the current user turn, so they ride on the last
    user message. Anthropic accepts ``image`` content blocks with a base64
    source alongside text blocks.
    """

    if not request.attachments:
        return
    for item in reversed(items):
        if item.get("role") != "user":
            continue
        content = item.get("content")
        if not isinstance(content, list):
            return
        for attachment in request.attachments:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": attachment.media_type,
                        "data": attachment.data_base64,
                    },
                }
            )
        return


def envelope_to_message(
    envelope: Any,
    *,
    parse_error_class: type[ProviderHTTPError],
    target: ReplayTarget | None = None,
) -> dict[str, object]:
    """Translate one ``AgentMessage`` into one Anthropic-shape message dict."""

    if isinstance(envelope, AgentUserMessage):
        text = envelope.content.value
        # Pi: the images follow the text; with images a blank text is left
        # out, as Pi drops a user message's whitespace-only text blocks.
        blocks: list[dict[str, object]] = (
            [{"type": "text", "text": text}]
            if text.strip() or not envelope.images
            else []
        )
        blocks.extend(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": image.mime_type,
                    "data": image.data,
                },
            }
            for image in envelope.images
        )
        return {"role": "user", "content": blocks}
    if isinstance(envelope, AgentAssistantMessage):
        content: list[dict[str, object]] = []
        for block in transform_assistant_blocks(envelope, target):
            if isinstance(block, TextContent):
                if block.text:
                    content.append({"type": "text", "text": block.text})
            elif isinstance(block, ThinkingContent):
                thinking = _thinking_block(block)
                if thinking is not None:
                    content.append(thinking)
            else:
                content.append(_tool_use_block(block))
        return {"role": "assistant", "content": content}
    if isinstance(envelope, AgentToolResultMessage):
        return {"role": "user", "content": [convert_tool_result(envelope)]}
    raise parse_error_class(f"unsupported message envelope: {type(envelope).__name__}")


def _thinking_block(block: ThinkingContent) -> dict[str, object] | None:
    """Pi ``convertMessages``' thinking rules (``anthropic-messages.ts``).

    Redacted thinking goes back as its opaque payload; a signed block as
    ``thinking``; an unsigned one (an aborted stream, or a block the
    transform kept for its own model) as plain text, or nothing when blank.
    """

    if block.redacted:
        return {"type": "redacted_thinking", "data": block.signature or ""}
    signed = bool(block.signature and block.signature.strip())
    if not block.thinking.strip() and not signed:
        return None
    if not signed:
        return {"type": "text", "text": block.thinking}
    return {
        "type": "thinking",
        "thinking": block.thinking,
        "signature": block.signature,
    }


def _tool_use_block(call: AgentToolCall) -> dict[str, object]:
    try:
        parsed_input = (
            json.loads(call.arguments_json.value) if call.arguments_json.value else {}
        )
    except json.JSONDecodeError:
        parsed_input = {}
    if not isinstance(parsed_input, Mapping):
        parsed_input = {}
    return {
        "type": "tool_use",
        "id": portable_tool_correlation_id(call.provider_correlation_id),
        "name": call.tool_name,
        "input": dict(parsed_input),
    }


def _tool_result_content(
    envelope: AgentToolResultMessage,
) -> str | list[dict[str, object]]:
    """Pi ``convertContentBlocks``: the text, or with an image the ordered
    text and image blocks, led by a placeholder when there is no text."""

    # Pi checks for images: a result of (signed) text only is its text (P15).
    if not tool_result_images(envelope.blocks):
        return envelope.content.value
    content: list[dict[str, object]] = [
        {"type": "text", "text": block.text}
        if isinstance(block, TextContent)
        else {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": block.mime_type,
                "data": block.data,
            },
        }
        for block in envelope.blocks
    ]
    if not any(isinstance(block, TextContent) for block in envelope.blocks):
        content.insert(0, {"type": "text", "text": TOOL_IMAGE_ONLY_TEXT})
    return content


def convert_tool_result(envelope: AgentToolResultMessage) -> dict[str, object]:
    """Convert one tool-result envelope into a ``tool_result`` block."""

    block: dict[str, object] = {
        "type": "tool_result",
        "tool_use_id": portable_tool_correlation_id(envelope.provider_correlation_id),
        "content": _tool_result_content(envelope),
    }
    if envelope.is_error:
        block["is_error"] = True
    return block


def parse_response(
    body: Mapping[str, Any],
    *,
    parse_error_class: type[ProviderHTTPError],
    response_label: str,
    tool_call_provider_prefix: str,
) -> ParsedAnthropicMessagesResponse:
    """Parse an Anthropic Messages success body into a result."""

    stop_reason_raw = body.get("stop_reason")
    stop_reason = (
        sanitize_text(stop_reason_raw)
        if isinstance(stop_reason_raw, str)
        else "unknown"
    )

    content = body.get("content")
    final_text = extract_final_text(content)
    tool_calls = extract_tool_calls(
        content, tool_call_provider_prefix=tool_call_provider_prefix
    )

    if not final_text and not tool_calls:
        raise parse_error_class(
            f"{response_label} response did not include final output text or tool calls.",
            metadata={"stop_reason": stop_reason},
        )

    return ParsedAnthropicMessagesResponse(
        final_text=final_text,
        usage=extract_anthropic_usage(body.get("usage")),
        stop_reason=stop_reason,
        tool_calls=tool_calls,
        content_blocks=_content_blocks(content, tool_calls),
    )


def _content_blocks(
    content: Any, tool_calls: tuple[ProviderToolCall, ...]
) -> tuple[ProviderContentBlock, ...]:
    """Pi's ordered content from an Anthropic ``content`` list.

    ``thinking`` keeps its signature (``""`` when absent, as Pi starts it);
    ``redacted_thinking`` is Pi's placeholder text with the opaque ``data`` as
    its signature. Tool calls are the parsed ``tool_calls``, in order.
    """

    if not isinstance(content, list):
        return tuple(tool_calls)
    calls = iter(tool_calls)
    blocks: list[ProviderContentBlock] = []
    for item in content:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("type")
        if kind == "text":
            text = item.get("text")
            if isinstance(text, str) and text:
                blocks.append(TextContent(text))
        elif kind == "thinking":
            thinking = item.get("thinking")
            signature = item.get("signature")
            blocks.append(
                ThinkingContent(
                    thinking if isinstance(thinking, str) else "",
                    signature if isinstance(signature, str) else "",
                )
            )
        elif kind == "redacted_thinking":
            data = item.get("data")
            blocks.append(
                ThinkingContent(
                    REDACTED_THINKING_TEXT,
                    data if isinstance(data, str) else "",
                    redacted=True,
                )
            )
        elif kind == "tool_use" and isinstance(item.get("name"), str) and item["name"]:
            call = next(calls, None)
            if call is not None:
                blocks.append(call)
    blocks.extend(calls)
    return tuple(blocks)


def extract_final_text(content: Any) -> str | None:
    """Extract the assistant final text from an Anthropic ``content`` list."""

    if not isinstance(content, list):
        return None
    chunks: list[str] = []
    for item in content:
        if not isinstance(item, Mapping):
            continue
        if item.get("type") != "text":
            continue
        text = item.get("text")
        if isinstance(text, str) and text:
            chunks.append(text)
    if not chunks:
        return None
    return "".join(chunks)


def extract_tool_calls(
    content: Any,
    *,
    tool_call_provider_prefix: str,
) -> tuple[ProviderToolCall, ...]:
    """Parse Anthropic ``content`` items of type ``tool_use``."""

    if not isinstance(content, list):
        return ()
    calls: list[ProviderToolCall] = []
    for index, item in enumerate(content):
        if not isinstance(item, Mapping):
            continue
        if item.get("type") != "tool_use":
            continue
        name = item.get("name")
        tool_input = item.get("input")
        call_id = item.get("id")
        if not isinstance(name, str) or not name:
            continue
        if isinstance(tool_input, Mapping):
            arguments_json = json.dumps(dict(tool_input), sort_keys=True)
        else:
            arguments_json = "{}"
        correlation: str
        if isinstance(call_id, str) and call_id:
            correlation = call_id
        else:
            correlation = f"{tool_call_provider_prefix}-tool-{index}"
        try:
            calls.append(
                ProviderToolCall(
                    provider_correlation_id=correlation[
                        : ProviderToolCall.PROVIDER_CORRELATION_ID_MAX_LENGTH
                    ],
                    tool_name=name[: ProviderToolCall.TOOL_NAME_MAX_LENGTH],
                    arguments_json=arguments_json[
                        : ProviderToolCall.ARGUMENTS_JSON_MAX_LENGTH
                    ],
                )
            )
        except ValueError:
            continue
    return tuple(calls)
