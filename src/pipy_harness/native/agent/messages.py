"""Provider-neutral messages used by the canonical agent seam."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from math import isfinite
from typing import Any, ClassVar

from pipy_harness.native.agent._validation import (
    require_bool,
    require_non_empty_string,
    require_non_negative_int,
    validate_controls,
)
from pipy_harness.native.agent.content import (
    NO_STRUCTURED_CONTENT,
    ImageContent,
    ProductContent,
    TextContent,
    ThinkingContent,
    ToolResultBlock,
    normalized_tool_result_blocks,
    tool_result_images,
)
from pipy_harness.native.agent.identity import AGENT_TOOL_REQUEST_ID_PREFIX
from pipy_harness.native.agent.nested_record import (
    NestedCallEvidence,
    validate_nested_evidence,
)
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS, copy_tool_details


@dataclass(frozen=True, slots=True)
class AgentToolCall:
    """One provider-emitted tool intent with its full-content JSON arguments.

    Starts and live updates use the provider correlation id because pipy's own
    tool request id is not allocated until execution. The completed result then
    carries both identities.
    """

    provider_correlation_id: str
    tool_name: str
    arguments_json: ProductContent
    # Pi ``ToolCall.thoughtSignature`` (Gemini): replayed to the same model.
    thought_signature: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_string(
            self.provider_correlation_id, "AgentToolCall.provider_correlation_id"
        )
        require_non_empty_string(self.tool_name, "AgentToolCall.tool_name")
        if not isinstance(self.arguments_json, ProductContent):
            raise TypeError("AgentToolCall.arguments_json must be ProductContent")
        if self.thought_signature is not None and type(self.thought_signature) is not (
            str
        ):
            raise TypeError("AgentToolCall.thought_signature must be a string or None")


@dataclass(frozen=True, slots=True)
class AgentUserMessage:
    """One user message retained by the reusable agent loop.

    ``images`` are Pi's image blocks after the text (``content: [text,
    ...images]``); only a durable RPC input carries them (DE44n). As Pi,
    every request whose history holds the message sends them after its text
    (DE44o), unless images are blocked or the model takes none.
    """

    content: ProductContent
    images: tuple[ImageContent, ...] = ()
    CONTENT_MAX_LENGTH: ClassVar[int] = 256 * 1024

    def __post_init__(self) -> None:
        if not isinstance(self.content, ProductContent):
            raise TypeError("AgentUserMessage.content must be ProductContent")
        if type(self.images) is not tuple or any(
            type(image) is not ImageContent for image in self.images
        ):
            raise TypeError("AgentUserMessage.images must be a tuple of ImageContent")
        if len(self.content.value) > self.CONTENT_MAX_LENGTH:
            raise ValueError(
                f"AgentUserMessage.content exceeds {self.CONTENT_MAX_LENGTH} characters"
            )


class AgentStopReason(StrEnum):
    """Why an assistant turn ended early (Pi ``StopReason``).

    ``None`` on a message means the turn completed (Pi ``stop``/``toolUse``).
    Pi records ``aborted`` and ``error`` messages with the content streamed so
    far and skips them when replaying history to a provider
    (``transform-messages.ts``); see :func:`provider_replay_messages`.
    """

    ABORTED = "aborted"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class AgentUsageCost:
    """Pi ``Usage.cost``: dollars per token class and their total.

    ``total_from_provider`` is Pi ``totalFromProvider``: ``total`` is the
    amount the provider billed (OpenRouter) rather than the catalog estimate
    of the components, which stay estimates either way.
    """

    input: float = 0.0
    output: float = 0.0
    cache_read: float = 0.0
    cache_write: float = 0.0
    total: float = 0.0
    total_from_provider: bool = False

    def __post_init__(self) -> None:
        if type(self.total_from_provider) is not bool:
            raise TypeError("AgentUsageCost.total_from_provider must be a bool")
        for field_name in ("input", "output", "cache_read", "cache_write", "total"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"AgentUsageCost.{field_name} must be numeric")
            if not isfinite(value) or value < 0:
                raise ValueError(
                    f"AgentUsageCost.{field_name} must be finite and nonnegative"
                )
            object.__setattr__(self, field_name, float(value))


@dataclass(frozen=True, slots=True)
class AgentMessageUsage:
    """Pi ``Usage`` stored on one assistant message.

    ``input`` is the uncached prompt (neither read from nor written to the
    cache). ``reasoning`` (part of ``output``) and ``cache_write_1h`` (part of
    ``cache_write``) are ``None`` unless the provider reported them.
    """

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    total_tokens: int = 0
    cost: AgentUsageCost = AgentUsageCost()
    reasoning: int | None = None
    cache_write_1h: int | None = None

    def __post_init__(self) -> None:
        for field_name in (
            "input",
            "output",
            "cache_read",
            "cache_write",
            "total_tokens",
        ):
            require_non_negative_int(
                getattr(self, field_name), f"AgentMessageUsage.{field_name}"
            )
        for field_name in ("reasoning", "cache_write_1h"):
            value = getattr(self, field_name)
            if value is not None:
                require_non_negative_int(value, f"AgentMessageUsage.{field_name}")
        if type(self.cost) is not AgentUsageCost:
            raise TypeError("AgentMessageUsage.cost must be an AgentUsageCost")


AgentContentBlock = TextContent | ThinkingContent | AgentToolCall
"""One entry of Pi's ordered ``AssistantMessage.content``."""


@dataclass(frozen=True, slots=True)
class AgentAssistantMessage:
    """One assembled assistant message and its tool intents.

    A message with a ``stop_reason`` is an aborted or failed turn: it keeps
    the content streamed so far (partial tool calls included, which are never
    executed) and is transcript state that providers never see again.

    ``blocks`` is Pi's ordered ``content`` (text, thinking and tool-call
    blocks with their provider signatures) whenever it holds more than
    ``content`` followed by ``tool_calls``: its text blocks joined are
    ``content`` and its tool calls are ``tool_calls``. A message that is just
    that default layout stores no blocks, so it compares equal to one built
    from text and tool calls; :meth:`ordered_content` returns the blocks
    either way.

    ``usage``, ``provider``, ``api`` and ``model`` record which model answered
    and what the response cost (Pi ``AssistantMessage.usage/provider/api/model``);
    ``provider_thinking_level`` is the effort an Anthropic mid-conversation
    effort model answered at (Pi ``providerThinkingLevel``); transcript
    replay reads it. ``thinking_level`` is the level the host requested for
    the turn (Pi ``thinkingLevel``, recorded by durable generation); replay
    never reads it. They describe
    the turn rather than the conversation, so they take no part in equality:
    two messages with the same content and tool calls are the same history.
    """

    content: ProductContent
    tool_calls: tuple[AgentToolCall, ...] = ()
    stop_reason: AgentStopReason | None = None
    error_message: str | None = None
    usage: AgentMessageUsage | None = field(default=None, compare=False)
    provider: str | None = field(default=None, compare=False)
    model: str | None = field(default=None, compare=False)
    provider_thinking_level: str | None = field(default=None, compare=False)
    blocks: tuple[AgentContentBlock, ...] = ()
    # Pi ``AssistantMessage.api``: the adapter API that answered.
    api: str | None = field(default=None, compare=False)
    # Pi ``AssistantMessage.thinkingLevel``: the requested level (U50).
    thinking_level: str | None = field(default=None, compare=False)
    CONTENT_MAX_LENGTH: ClassVar[int] = 256 * 1024

    @classmethod
    def from_blocks(
        cls, blocks: Sequence[AgentContentBlock], **fields: Any
    ) -> AgentAssistantMessage:
        """Build a message from Pi's ordered content."""

        ordered = tuple(blocks)
        text = "".join(b.text for b in ordered if isinstance(b, TextContent))
        calls = tuple(b for b in ordered if isinstance(b, AgentToolCall))
        return cls(ProductContent(text), calls, blocks=ordered, **fields)

    def thinking_blocks(self) -> tuple[ThinkingContent, ...]:
        """The message's thinking blocks, in order."""

        return tuple(b for b in self.blocks if isinstance(b, ThinkingContent))

    def ordered_content(self) -> tuple[AgentContentBlock, ...]:
        """Pi's ordered ``content`` of this message."""

        if self.blocks:
            return self.blocks
        return _default_layout(self.content.value, self.tool_calls)

    def __post_init__(self) -> None:
        _validate_turn_metadata(self)
        if self.stop_reason is not None and type(self.stop_reason) is not (
            AgentStopReason
        ):
            raise TypeError(
                "AgentAssistantMessage.stop_reason must be AgentStopReason or None"
            )
        if self.error_message is not None:
            if type(self.error_message) is not str:
                raise TypeError(
                    "AgentAssistantMessage.error_message must be a string or None"
                )
            if self.stop_reason is None:
                raise ValueError(
                    "AgentAssistantMessage.error_message requires a stop_reason"
                )
        if not isinstance(self.content, ProductContent):
            raise TypeError("AgentAssistantMessage.content must be ProductContent")
        if len(self.content.value) > self.CONTENT_MAX_LENGTH:
            raise ValueError(
                "AgentAssistantMessage.content exceeds "
                f"{self.CONTENT_MAX_LENGTH} characters"
            )
        if not isinstance(self.tool_calls, tuple):
            raise TypeError("AgentAssistantMessage.tool_calls must be a tuple")
        if any(not isinstance(call, AgentToolCall) for call in self.tool_calls):
            raise TypeError(
                "AgentAssistantMessage.tool_calls must contain AgentToolCall values"
            )
        _validate_blocks(self)


def _default_layout(
    text: str, tool_calls: tuple[AgentToolCall, ...]
) -> tuple[AgentContentBlock, ...]:
    head: tuple[AgentContentBlock, ...] = (TextContent(text),) if text else ()
    return (*head, *tool_calls)


def _validate_blocks(message: AgentAssistantMessage) -> None:
    """Check ``blocks`` against ``content``/``tool_calls``; drop a default layout."""

    blocks = message.blocks
    if not isinstance(blocks, tuple):
        raise TypeError("AgentAssistantMessage.blocks must be a tuple")
    if not blocks:
        return
    if any(
        type(block) not in (TextContent, ThinkingContent, AgentToolCall)
        for block in blocks
    ):
        raise TypeError(
            "AgentAssistantMessage.blocks must hold TextContent, ThinkingContent "
            "or AgentToolCall values"
        )
    text = "".join(b.text for b in blocks if isinstance(b, TextContent))
    if text != message.content.value:
        raise ValueError("AgentAssistantMessage.blocks text must equal its content")
    calls = tuple(b for b in blocks if isinstance(b, AgentToolCall))
    if calls != message.tool_calls:
        raise ValueError(
            "AgentAssistantMessage.blocks tool calls must equal its tool_calls"
        )
    if blocks == _default_layout(message.content.value, message.tool_calls):
        object.__setattr__(message, "blocks", ())


def _validate_turn_metadata(message: AgentAssistantMessage) -> None:
    if message.usage is not None and type(message.usage) is not AgentMessageUsage:
        raise TypeError("AgentAssistantMessage.usage must be AgentMessageUsage or None")
    for field_name in (
        "provider",
        "api",
        "model",
        "provider_thinking_level",
        "thinking_level",
    ):
        value = getattr(message, field_name)
        if value is not None:
            require_non_empty_string(value, f"AgentAssistantMessage.{field_name}")


@dataclass(frozen=True, slots=True)
class AgentToolResultMessage:
    """One provider-visible result carrying both tool identity domains.

    ``blocks`` is Pi's ordered ``content`` (text and image blocks) for a
    result that has an image or a signed text block (Pi ``textSignature``,
    P15); ``content`` is then its text blocks joined by newlines, which is
    what every reader that shows or measures text uses. A result of unsigned
    text only stores no blocks. Images are sent to the provider and a
    signature is kept like Pi keeps it, so ``blocks`` takes part in history
    equality; provider adapters send no tool-result text signature.
    """

    tool_request_id: str
    tool_name: str
    content: ProductContent
    provider_correlation_id: str
    is_error: bool = False
    # Pi ``ToolResultMessage.details``: stored and rendered, never sent to a
    # provider, so it takes no part in history equality.
    details: Any = field(default=NO_TOOL_DETAILS, compare=False)
    # Pi ``AgentToolResult.structuredContent``: the machine-readable result for
    # programmatic callers (codemode scripts). Pi keeps it on the tool result
    # and leaves it out of the ``ToolResultMessage`` it stores, so it is never
    # sent to a provider and never written to the session file. The executor
    # copies it from a validated ``ToolExecutionResult``. ``None`` is the
    # JSON value null; NO_STRUCTURED_CONTENT means the tool gave none.
    structured_content: Any = field(default=NO_STRUCTURED_CONTENT, compare=False)
    blocks: tuple[ToolResultBlock, ...] = ()
    # Pi ``AgentToolResult.terminate``: the result asks the agent to stop
    # after the current tool batch, which it does when every result of the
    # batch asks. Like ``structured_content`` it stays on the tool result:
    # never sent to a provider, never written to the session file.
    terminate: bool = field(default=False, compare=False)
    nested_call_evidence: NestedCallEvidence | None = field(default=None, compare=False)
    # Pi durable ``ToolControl.addTools`` and ``handoff`` (DE25b2). Like
    # ``terminate`` they stay on the tool result: never sent to a provider.
    add_tools: tuple[str, ...] = field(default=(), compare=False)
    handoff: str | None = field(default=None, compare=False)
    # Pi ``ToolResultMessage.usage``: the spend of the execution itself.
    # Stored with the result and in the session file, never sent to a
    # provider and not counted as context (DE45c-R2, P19).
    usage: AgentMessageUsage | None = field(default=None, compare=False)
    CONTENT_MAX_LENGTH: ClassVar[int] = 64 * 1024

    def __post_init__(self) -> None:
        object.__setattr__(self, "details", copy_tool_details(self.details))
        validate_nested_evidence(self.details, self.nested_call_evidence)
        require_non_empty_string(
            self.tool_request_id, "AgentToolResultMessage.tool_request_id"
        )
        require_non_empty_string(self.tool_name, "AgentToolResultMessage.tool_name")
        if not isinstance(self.content, ProductContent):
            raise TypeError("AgentToolResultMessage.content must be ProductContent")
        if len(self.content.value) > self.CONTENT_MAX_LENGTH:
            raise ValueError(
                "AgentToolResultMessage.content exceeds "
                f"{self.CONTENT_MAX_LENGTH} characters"
            )
        require_bool(self.is_error, "AgentToolResultMessage.is_error")
        require_bool(self.terminate, "AgentToolResultMessage.terminate")
        validate_controls(self.add_tools, self.handoff, "AgentToolResultMessage")
        if self.usage is not None and not isinstance(self.usage, AgentMessageUsage):
            raise TypeError("AgentToolResultMessage.usage must be AgentMessageUsage")
        require_non_empty_string(
            self.provider_correlation_id,
            "AgentToolResultMessage.provider_correlation_id",
        )
        if not self.tool_request_id.startswith(AGENT_TOOL_REQUEST_ID_PREFIX):
            raise ValueError(
                "AgentToolResultMessage.tool_request_id must be pipy-owned "
                f"(prefix '{AGENT_TOOL_REQUEST_ID_PREFIX}')"
            )
        object.__setattr__(
            self,
            "blocks",
            normalized_tool_result_blocks(
                self.blocks, self.content.value, "AgentToolResultMessage"
            ),
        )


@dataclass(frozen=True, slots=True)
class AgentToolDeclaration:
    """One tool as a system message declares it to the model.

    Pi ``toToolDeclaration`` (``packages/ai/src/utils/transcript.ts``): the
    name, description and JSON-schema parameters, without executable fields.
    ``parameters_json`` holds the schema as JSON text so two declarations are
    equal exactly when Pi's ``declarationsEqual`` JSON comparison says so.
    """

    name: str
    description: str
    parameters_json: str

    def __post_init__(self) -> None:
        require_non_empty_string(self.name, "AgentToolDeclaration.name")
        if type(self.description) is not str:
            raise TypeError("AgentToolDeclaration.description must be a string")
        require_non_empty_string(
            self.parameters_json, "AgentToolDeclaration.parameters_json"
        )


@dataclass(frozen=True, slots=True)
class AgentSystemMessage:
    """Prompt and tool state recorded in the transcript (Pi ``SystemMessage``).

    Pi ``9e05370b2``: the leading system message declares the prompt sections
    and every tool; later ones patch sections by name (``None`` removes one)
    and list tool additions and removals. Replaying them in order yields the
    current prompt and tools (``native/agent/system_messages.py``).

    A system message is transcript state only (:data:`AgentTranscriptMessage`).
    It is emitted, returned in the run result and persisted, but it never
    enters provider history (:data:`AgentMessage`): pipy sends the replayed
    prompt out of band, like Pi's ``collapseSystemMessages`` for models
    without mid-conversation system messages.
    """

    content: ProductContent = ProductContent("")
    sections: tuple[tuple[str, str | None], ...] = ()
    tools_added: tuple[AgentToolDeclaration, ...] = ()
    tools_removed: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.content, ProductContent):
            raise TypeError("AgentSystemMessage.content must be ProductContent")
        if not isinstance(self.sections, tuple):
            raise TypeError("AgentSystemMessage.sections must be a tuple")
        names: set[str] = set()
        for index, section in enumerate(self.sections):
            if not isinstance(section, tuple) or len(section) != 2:
                raise TypeError(
                    f"AgentSystemMessage.sections[{index}] must be a (name, text) pair"
                )
            name, text = section
            require_non_empty_string(name, f"AgentSystemMessage.sections[{index}]")
            if name in names:
                raise ValueError(f"AgentSystemMessage section {name!r} is repeated")
            names.add(name)
            if text is not None and type(text) is not str:
                raise TypeError(
                    f"AgentSystemMessage section {name!r} must be a string or None"
                )
        if not isinstance(self.tools_added, tuple) or any(
            not isinstance(tool, AgentToolDeclaration) for tool in self.tools_added
        ):
            raise TypeError(
                "AgentSystemMessage.tools_added must be a tuple of AgentToolDeclaration"
            )
        if not isinstance(self.tools_removed, tuple):
            raise TypeError("AgentSystemMessage.tools_removed must be a tuple")
        for index, name in enumerate(self.tools_removed):
            require_non_empty_string(name, f"AgentSystemMessage.tools_removed[{index}]")


AgentMessage = AgentUserMessage | AgentAssistantMessage | AgentToolResultMessage
"""Closed union of provider-history messages understood by the agent loop."""

AgentTranscriptMessage = AgentSystemMessage | AgentMessage
"""A message as the transcript records it: provider history plus system state.

Lifecycle events, run results and the session tree carry this union (Pi's
``Message`` includes ``SystemMessage``); provider history stays
:data:`AgentMessage`.
"""


def provider_replay_messages(
    messages: Sequence[AgentMessage],
) -> tuple[AgentMessage, ...]:
    """History as a provider may see it: without aborted or failed turns.

    Pi ``transformMessages`` (``packages/ai/src/api/transform-messages.ts``)
    skips every assistant message whose ``stopReason`` is ``error`` or
    ``aborted``: it is an incomplete turn, and the model retries from the
    last valid state. Stopped messages may carry unexecuted partial tool calls but have no tool
    results, so skipping one never orphans a result. Private summaries quote
    their partial text separately rather than replaying the stopped message.
    """

    kept = tuple(
        message
        for message in messages
        if not (
            isinstance(message, AgentAssistantMessage)
            and message.stop_reason is not None
        )
    )
    if len(kept) == len(messages) and isinstance(messages, tuple):
        return messages  # nothing to drop: keep the caller's exact tuple
    return kept


NON_VISION_TOOL_IMAGE_PLACEHOLDER = (
    "(tool image omitted: model does not support images)"
)
"""Pi ``transform-messages.ts``: what a model without image input is sent."""

NON_VISION_USER_IMAGE_PLACEHOLDER = "(image omitted: model does not support images)"
"""Pi ``transform-messages.ts``: a user message's images for such a model."""


def without_unsupported_images(
    messages: Sequence[AgentMessage],
) -> tuple[AgentMessage, ...]:
    """History for a model that takes no images (Pi ``downgradeUnsupportedImages``).

    In every tool result each run of images becomes one placeholder text
    block, so the result is text only; a user message's images (DE44o)
    become one line :data:`NON_VISION_USER_IMAGE_PLACEHOLDER` after its
    text. The stored history is not changed: a model that takes images gets
    them again.
    """

    downgraded = tuple(
        _without_images(message)
        if isinstance(message, AgentToolResultMessage)
        and tool_result_images(message.blocks)
        else _user_images_replaced(message, NON_VISION_USER_IMAGE_PLACEHOLDER)
        if isinstance(message, AgentUserMessage) and message.images
        else message
        for message in messages
    )
    if isinstance(messages, tuple) and all(
        new is old for new, old in zip(downgraded, messages, strict=True)
    ):
        return messages  # nothing to drop: keep the caller's exact tuple
    return downgraded


def _without_images(message: AgentToolResultMessage) -> AgentToolResultMessage:
    texts: list[str] = []
    previous_was_placeholder = False
    for block in message.blocks:
        if isinstance(block, TextContent):
            texts.append(block.text)
            previous_was_placeholder = block.text == NON_VISION_TOOL_IMAGE_PLACEHOLDER
            continue
        if not previous_was_placeholder:
            texts.append(NON_VISION_TOOL_IMAGE_PLACEHOLDER)
        previous_was_placeholder = True
    # A placeholder may take the text past the cap a result's text has.
    text = "\n".join(texts)[: message.CONTENT_MAX_LENGTH]
    return replace(message, content=ProductContent(text), blocks=())


BLOCKED_IMAGE_PLACEHOLDER = "Image reading is disabled."
"""Pi ``sdk.ts`` ``convertToLlmWithBlockImages``: what replaces an image."""


def without_blocked_images(
    messages: Sequence[AgentMessage],
) -> tuple[AgentMessage, ...]:
    """History with ``images.blockImages`` set (Pi ``convertToLlmWithBlockImages``).

    In every tool result each image becomes the text
    :data:`BLOCKED_IMAGE_PLACEHOLDER`, and of consecutive text blocks with
    that text only the first is kept (also a text the tool wrote). A user
    message's images (DE44o) become one line of that text after its own.
    The stored history is not changed.
    """

    blocked = tuple(
        _with_images_blocked(message)
        if isinstance(message, AgentToolResultMessage)
        and tool_result_images(message.blocks)
        else _user_images_replaced(message, BLOCKED_IMAGE_PLACEHOLDER)
        if isinstance(message, AgentUserMessage) and message.images
        else message
        for message in messages
    )
    if isinstance(messages, tuple) and all(
        new is old for new, old in zip(blocked, messages, strict=True)
    ):
        return messages
    return blocked


def with_user_images_blocked(
    messages: Sequence[AgentMessage], user_prompt: str
) -> tuple[tuple[AgentMessage, ...], str]:
    """The current turn's request with ``images.blockImages`` set and its
    ``@image`` attachments left out (Pi ``convertToLlmWithBlockImages`` for
    a user message).

    The adapters attach a turn's images to the latest user message, or to
    ``user_prompt`` when there are no messages. That text gains the line
    :data:`BLOCKED_IMAGE_PLACEHOLDER` instead, once for all its images, as
    Pi keeps one of consecutive placeholders. The stored history is not
    changed.
    """

    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, AgentUserMessage):
            blocked = replace(
                message,
                content=ProductContent(
                    _with_placeholder_line(
                        message.content.value, message.CONTENT_MAX_LENGTH
                    )
                ),
            )
            return (*messages[:index], blocked, *messages[index + 1 :]), user_prompt
    return tuple(messages), _with_placeholder_line(user_prompt, None)


def _with_placeholder_line(
    text: str, limit: int | None, placeholder: str = BLOCKED_IMAGE_PLACEHOLDER
) -> str:
    joined = f"{text}\n{placeholder}" if text else placeholder
    # A placeholder may take the text past the cap a user message has.
    return joined if limit is None else joined[:limit]


def _user_images_replaced(
    message: AgentUserMessage, placeholder: str
) -> AgentUserMessage:
    """``message`` with its images as one ``placeholder`` line: Pi replaces
    each image block and keeps one of consecutive placeholders, and a user
    message's images follow its text. Joined into the text as pipy's tool
    results are."""
    text = _with_placeholder_line(
        message.content.value, message.CONTENT_MAX_LENGTH, placeholder
    )
    return replace(message, content=ProductContent(text), images=())


def _with_images_blocked(message: AgentToolResultMessage) -> AgentToolResultMessage:
    mapped = [
        block.text if isinstance(block, TextContent) else BLOCKED_IMAGE_PLACEHOLDER
        for block in message.blocks
    ]
    texts = [
        text
        for index, text in enumerate(mapped)
        if not (
            text == BLOCKED_IMAGE_PLACEHOLDER
            and index > 0
            and mapped[index - 1] == BLOCKED_IMAGE_PLACEHOLDER
        )
    ]
    # A placeholder may take the text past the cap a result's text has.
    text = "\n".join(texts)[: message.CONTENT_MAX_LENGTH]
    return replace(message, content=ProductContent(text), blocks=())


_AGENT_MESSAGE_TYPES = (
    AgentUserMessage,
    AgentAssistantMessage,
    AgentToolResultMessage,
)

_AGENT_TRANSCRIPT_MESSAGE_TYPES = (AgentSystemMessage, *_AGENT_MESSAGE_TYPES)
"""Runtime counterpart of ``AgentMessage`` for fail-closed validation."""
