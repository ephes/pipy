"""Data-classification marker for the canonical agent boundary.

Agent events carry product content: prompts, model output, reasoning, tool
arguments, and tool results. No summary-safe archive DTO or generic
event-to-archive serializer belongs here; a later workflow adapter must
explicitly allowlist metadata at that boundary.

The text and thinking blocks of Pi's ordered ``AssistantMessage.content``
live here too, so both the provider result (``models.py``) and the canonical
message hold them. Their ``signature`` is Pi's opaque provider replay data:
``thinkingSignature`` (the Anthropic signature or redacted payload, the OpenAI
Responses reasoning item as JSON, a Gemini ``thoughtSignature``) and
``textSignature`` (the Responses message id and phase, a Gemini
``thoughtSignature``). Only the model that produced it reads it back.

A tool result's ordered content (Pi ``ToolResultMessage.content``: text and
image blocks) is defined here as well, so the tool port and the canonical
message share one definition.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final

from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS, copy_tool_details

# Above what a model writes in one answer. A provider adapter cuts a call's
# longer JSON arguments here, and the executor refuses that call as too large.
TOOL_ARGUMENTS_MAX_LENGTH: Final = 1024 * 1024


class NoStructuredContent(Enum):
    """The type of :data:`NO_STRUCTURED_CONTENT`."""

    NO_STRUCTURED_CONTENT = "NO_STRUCTURED_CONTENT"

    def __repr__(self) -> str:
        return "NO_STRUCTURED_CONTENT"


NO_STRUCTURED_CONTENT: Final = NoStructuredContent.NO_STRUCTURED_CONTENT
"""A tool result without structured content (Pi ``structuredContent:
undefined``). ``None`` is structured content: the JSON value ``null``."""


@dataclass(frozen=True, slots=True)
class ProductContent:
    """Full-content product/automation data that must not enter the archive."""

    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str):
            raise TypeError("ProductContent.value must be a string")

    def __repr__(self) -> str:
        """Keep full-content payloads out of diagnostics and assertion diffs."""

        return "ProductContent(<redacted>)"


@dataclass(frozen=True, slots=True)
class ToolPartialResult:
    """A partial result a running tool reports (Pi ``onUpdate(partialResult)``).

    Pi's ``{content: [{type: "text", text}], details}``: ``content`` is the
    text, ``details`` any finite JSON value (None is null; NO_TOOL_DETAILS is absent). Each one replaces the previous
    partial result of the call, as an MCP tool's progress does.

    A tool that streams its output (``bash``) reports the output so far as
    ``content``, its tail bounded as Pi's ``truncateTail`` bounds it, and
    sets ``appended`` to the text this update added: a live row that shows
    the output as it grows appends that, where every other consumer
    replaces the previous partial result. ``appended`` is ``None`` for a
    partial result that only replaces.
    """

    content: str
    details: Any = NO_TOOL_DETAILS
    appended: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.content, str):
            raise TypeError("ToolPartialResult.content must be a string")
        object.__setattr__(self, "details", copy_tool_details(self.details))
        if self.appended is not None and not isinstance(self.appended, str):
            raise TypeError("ToolPartialResult.appended must be a string or None")

    def __repr__(self) -> str:
        return "ToolPartialResult(<redacted>)"


ToolOutput = str | ToolPartialResult
"""What a running tool writes to its output sink: a :class:`ToolPartialResult`
that replaces the previous one, or a bare chunk of text that continues the
text before it (a live row appends it; built-in tools send partial
results)."""


REDACTED_THINKING_TEXT = "[Reasoning redacted]"
"""Pi's placeholder text for an Anthropic ``redacted_thinking`` block."""


def _require_optional_str(value: object, field_name: str) -> None:
    if value is not None and type(value) is not str:
        raise TypeError(f"{field_name} must be a string or None")


@dataclass(frozen=True, slots=True)
class TextContent:
    """Pi ``TextContent``: visible assistant text and its ``textSignature``."""

    text: str
    signature: str | None = None

    def __post_init__(self) -> None:
        if type(self.text) is not str:
            raise TypeError("TextContent.text must be a string")
        _require_optional_str(self.signature, "TextContent.signature")

    def __repr__(self) -> str:
        return "TextContent(<redacted>)"


@dataclass(frozen=True, slots=True)
class ThinkingContent:
    """Pi ``ThinkingContent``: reasoning text, ``thinkingSignature``, ``redacted``."""

    thinking: str
    signature: str | None = None
    redacted: bool = False

    def __post_init__(self) -> None:
        if type(self.thinking) is not str:
            raise TypeError("ThinkingContent.thinking must be a string")
        _require_optional_str(self.signature, "ThinkingContent.signature")
        if type(self.redacted) is not bool:
            raise TypeError("ThinkingContent.redacted must be a bool")

    def __repr__(self) -> str:
        return "ThinkingContent(<redacted>)"


@dataclass(frozen=True, slots=True)
class ImageContent:
    """Pi ``ImageContent``: base64 image data and its MIME type.

    Neither field is checked beyond its type: like Pi, pipy passes on what a
    tool returned. A producer that takes data from a script or a file checks
    it before it builds one.
    """

    data: str
    mime_type: str

    def __post_init__(self) -> None:
        if type(self.data) is not str or not self.data:
            raise TypeError("ImageContent.data must be a non-empty string")
        if type(self.mime_type) is not str or not self.mime_type:
            raise TypeError("ImageContent.mime_type must be a non-empty string")

    def __repr__(self) -> str:
        return "ImageContent(<redacted>)"


ToolResultBlock = TextContent | ImageContent
"""One entry of Pi's ordered ``ToolResultMessage.content``."""

ESTIMATED_IMAGE_CHARS = 4800
"""Pi ``ESTIMATED_IMAGE_CHARS``: what one image counts in a token estimate."""


def tool_result_text(blocks: Iterable[object]) -> str:
    """The text of a tool result's blocks, as Pi's adapters and rows join it."""

    return "\n".join(block.text for block in blocks if isinstance(block, TextContent))


def tool_result_images(blocks: Iterable[object]) -> tuple[ImageContent, ...]:
    """The image blocks of a tool result, in order."""

    return tuple(block for block in blocks if isinstance(block, ImageContent))


def normalized_tool_result_blocks(
    blocks: object, text: str, owner: str
) -> tuple[ToolResultBlock, ...]:
    """Check a tool result's ``blocks`` against its text.

    A result keeps blocks only when they carry more than its text: at least
    one image, or at least one signed text block (Pi ``textSignature``, P15).
    Its text blocks joined by newlines are then its text. Blocks that are
    unsigned text only say no more than the text does and are dropped, so a
    result compares equal to one built from that text.
    """

    if type(blocks) is not tuple:
        raise TypeError(f"{owner}.blocks must be a tuple")
    if not blocks:
        return ()
    for block in blocks:
        # The fields are checked again: a frozen value can be changed behind
        # its constructor, and this is also what validates a stored result.
        if type(block) is ImageContent:
            ImageContent.__post_init__(block)
            continue
        if type(block) is not TextContent:
            raise TypeError(
                f"{owner}.blocks must hold TextContent or ImageContent values"
            )
        TextContent.__post_init__(block)
    if tool_result_text(blocks) != text:
        raise ValueError(f"{owner}.blocks text must equal its text")
    if not any(
        type(block) is ImageContent or block.signature is not None for block in blocks
    ):
        return ()
    return blocks


def require_tool_result_blocks(blocks: object, text: str, owner: str) -> None:
    """Require the blocks a constructed result holds: none, or its text and
    at least one image or signed text block."""

    if normalized_tool_result_blocks(blocks, text, owner) != blocks:
        raise ValueError(f"{owner}.blocks must hold an image or a signed text block")


def display_segments(blocks: Iterable[object]) -> list[tuple[bool, str]]:
    """What Pi's ``AssistantMessageComponent`` draws, in order.

    ``(True, text)`` is a run of consecutive thinking blocks (the non-blank
    ones trimmed and joined by a blank line); ``(False, text)`` a text block
    with visible text. Other blocks (tool calls) are drawn elsewhere.
    """

    segments: list[tuple[bool, str]] = []
    run: list[str] | None = None
    for block in blocks:
        if isinstance(block, ThinkingContent):
            if run is None:
                run = []
            if block.thinking.strip():
                run.append(block.thinking.strip())
            continue
        if run:
            segments.append((True, "\n\n".join(run)))
        run = None
        if isinstance(block, TextContent) and block.text.strip():
            segments.append((False, block.text))
    if run:
        segments.append((True, "\n\n".join(run)))
    return segments
