"""Pure durable compaction core (DE29a, Pi durable 1.5 ``harness/compaction.ts``).

Adapted from Pi durable ``harness/compaction.ts`` and pi-ai
``utils/estimate.ts`` at f9a26365568127461c47a07a37dcb42c140a3ac5, MIT
Copyright (c) 2025 Mario Zechner; see UPSTREAM-LICENSE.txt.

Everything here is a pure function of a committed :class:`ContextView` and
the resolved host settings: the per-model policy, the pi-ai 1.5 token
estimate, range selection, the messages a summary replaces, the serialized
transcript and summarization prompt, the context estimate and the summary
entry draft. No task runs and no request is sent here; the ``pi.compaction``
task (DE29b) and the generation thresholds (DE29e/f) call these functions.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from pipy_harness.native.agent.content import (
    ESTIMATED_IMAGE_CHARS,
    ImageContent,
    ProductContent,
    TextContent,
    ThinkingContent,
)
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessageUsage,
    AgentSystemMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentTranscriptMessage,
    AgentUserMessage,
)

from .agent_settings import Settings
from .canonical_codec import encode_canonical
from .context import ContextView, order_tool_results
from .custom_messages import CUSTOM_MESSAGE_KIND
from .records import safe_integer

CompactionReason = Literal["manual", "threshold", "overflow"]
COMPACTION_REASONS: tuple[CompactionReason, ...] = ("manual", "threshold", "overflow")
COMPACTION_ENTRY_KIND = "pi.compaction"
"""Pi ``CompactionEntry``: the summary head marker a compaction places."""

CHARS_PER_TOKEN = 3.5
"""pi-ai 1.5 ``CHARS_PER_TOKEN`` (the ordinary loop's older estimate uses 4)."""
TOOL_RESULT_MAX_CHARS = 2000
"""Longest tool result text a serialized summary source keeps (UTF-16 units)."""

SUMMARY_PREFIX = (
    "The conversation history before this point was compacted into the"
    " following summary:\n\n<summary>\n"
)
SUMMARY_SUFFIX = "\n</summary>"

SUMMARIZATION_SYSTEM_PROMPT = """You are a context summarization assistant. Your task is to read a conversation between a user and an AI assistant, then produce a structured summary following the exact format specified.

Do NOT continue the conversation. Do NOT respond to any questions in the conversation. ONLY output the structured summary."""

SUMMARIZATION_PROMPT = """The messages above are a conversation to summarize. Create a structured context checkpoint summary that another LLM will use to continue the work. If the conversation starts with an earlier summary, preserve its information and fold the newer messages into it.

Use this EXACT format:

## Goal
[What is the user trying to accomplish? Can be multiple items if the session covers different tasks.]

## Constraints & Preferences
- [Any constraints, preferences, or requirements mentioned by user]
- [Or "(none)" if none were mentioned]

## Progress
### Done
- [x] [Completed tasks/changes]

### In Progress
- [ ] [Current work]

### Blocked
- [Issues preventing progress, if any]

## Key Decisions
- **[Decision]**: [Brief rationale]

## Next Steps
1. [Ordered list of what should happen next]

## Critical Context
- [Any data, examples, or references needed to continue]
- [Or "(none)" if not applicable]

Keep each section concise. Preserve exact file paths, function names, and error messages."""


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    """Pi ``CompactionPolicy`` for one model (spec §8.7, settings)."""

    enabled: bool
    reserve_tokens: int
    keep_recent_tokens: int
    background_tokens: int
    # The ordinary ``compaction.contextWindow`` ceiling (not in Pi).
    context_window: int | None = None

    def window(self, model_window: int) -> int:
        """The context window the thresholds use: the model's, or the
        host's lower ceiling."""
        ceiling = self.context_window
        return model_window if ceiling is None else min(model_window, ceiling)


def _override(settings: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    overrides = settings.get("modelOverrides")
    found = overrides.get(key) if isinstance(overrides, Mapping) else None
    return found if isinstance(found, Mapping) else {}


def compaction_policy(
    settings: Settings,
    provider: str,
    model_id: str,
    conversation: Mapping[str, Any] | None,
) -> CompactionPolicy:
    """Pi 1.12 ``compactionPolicy``, field by field (``None`` is unset): the
    conversation's ``modelOverrides`` entry, the harness's, the
    conversation's own fields (``pi.agent``'s ``compaction``), then the
    harness-wide policy. The conversation's own ``enabled: false`` also beats
    the harness's model override: turning compaction off for a conversation
    does not depend on the model. Overrides are keyed ``provider/modelId``;
    the context window ceiling, pipy's own, is the harness's."""

    policy = settings.compaction
    own = conversation or {}
    key = f"{provider}/{model_id}"
    override, own_override = _override(policy, key), _override(own, key)
    layers = (own_override, override, own, policy)

    def field(name: str) -> Any:
        return next(
            (layer[name] for layer in layers if layer.get(name) is not None),
            policy[name],
        )

    enabled = own_override.get("enabled")
    if enabled is None:
        enabled = own.get("enabled") is not False and field("enabled")
    return CompactionPolicy(
        enabled=enabled,
        reserve_tokens=field("reserveTokens"),
        keep_recent_tokens=field("keepRecentTokens"),
        background_tokens=field("backgroundTokens"),
        context_window=override.get("contextWindow") or policy.get("contextWindow"),
    )


# ─── pi-ai 1.5 estimate ───────────────────────────────────────────────────


def utf16_length(text: str) -> int:
    """JavaScript ``String.length``: UTF-16 code units."""

    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _tokens(chars: int) -> int:
    return math.ceil(chars / CHARS_PER_TOKEN)


def context_tokens(usage: AgentMessageUsage | None) -> int:
    """pi-ai ``calculateContextTokens``; a message without usage measures 0."""

    if usage is None:
        return 0
    return usage.total_tokens or (
        usage.input + usage.output + usage.cache_read + usage.cache_write
    )


def estimate_message_tokens(message: AgentTranscriptMessage) -> int:
    """pi-ai 1.5 ``estimateMessageTokens`` of one native transcript message."""

    if type(message) is AgentUserMessage:
        images = ESTIMATED_IMAGE_CHARS * len(message.images)
        return _tokens(utf16_length(message.content.value) + images)
    if type(message) is AgentToolResultMessage:
        return _result_tokens(message)
    if type(message) is AgentSystemMessage:
        return _system_tokens(message)
    if type(message) is not AgentAssistantMessage:
        raise TypeError("Expected a transcript message")
    chars = 0
    for block in message.ordered_content():
        if isinstance(block, TextContent):
            chars += utf16_length(block.text)
        elif isinstance(block, ThinkingContent):
            chars += utf16_length(block.thinking)
        elif isinstance(block, AgentToolCall):
            chars += utf16_length(block.tool_name) + utf16_length(
                _arguments_json(block)
            )
    return _tokens(chars)


def _result_tokens(message: AgentToolResultMessage) -> int:
    # Pi content blocks: text lengths (no joining newlines) and images.
    if not message.blocks:
        return _tokens(utf16_length(message.content.value))
    chars = 0
    for block in message.blocks:
        if isinstance(block, TextContent):
            chars += utf16_length(block.text)
        elif isinstance(block, ImageContent):
            chars += ESTIMATED_IMAGE_CHARS
    return _tokens(chars)


def _system_tokens(message: AgentSystemMessage) -> int:
    added = [
        {
            "name": tool.name,
            "description": tool.description,
            "parameters": _parsed(tool.parameters_json),
        }
        for tool in message.tools_added
    ]
    return (
        _tokens(utf16_length(system_message_text(message)))
        + _tools_tokens(
            added,
            "".join(
                t.name + t.description + t.parameters_json for t in message.tools_added
            ),
        )
        + _tools_tokens(list(message.tools_removed), "")
    )


def system_message_text(message: AgentSystemMessage) -> str:
    """pi-ai ``getSystemMessageText``: the text and every section, non-empty
    parts joined by blank lines."""

    parts = [
        message.content.value,
        *(text for _, text in message.sections if text is not None),
    ]
    return "\n\n".join(part for part in parts if part)


def _tools_tokens(tools: list[Any], raw: str) -> int:
    if not tools:
        return 0
    try:
        return _tokens(utf16_length(js_json(tools)))
    except (RecursionError, ValueError):
        # A schema that does not parse, or nests deeper than Python
        # recurses, counts its raw text.
        return _tokens(utf16_length(raw))


# ─── Range selection ──────────────────────────────────────────────────────


def select_cut(view: ContextView, keep_recent_tokens: float) -> int | None:
    """Index in ``view.entries`` of the first entry a summary keeps, or
    ``None`` when there is nothing to compact (Pi ``selectCut``, spec §8.7).

    Walks back from the tail until ``keep_recent_tokens`` are kept, then cuts
    at the first candidate at or after that entry: an entry whose
    contribution starts with a user or assistant message, never a tool
    result, and never a user entry that a result of the preceding
    assistant's calls still follows, nor an extension's next-turn message
    (DE44zf: it stays with the prompt whose admission placed it).
    """

    contributions = view.contributions
    start = 0 if view.head is None else 1
    candidates = [
        index
        for index in range(start, len(contributions))
        if _is_candidate(contributions, index)
        and view.entries[index].to_tree()["kind"] != CUSTOM_MESSAGE_KIND
    ]
    kept = 0
    cut: int | None = None
    for index in range(len(contributions) - 1, start - 1, -1):
        for message in contributions[index]:
            kept += estimate_message_tokens(message)
        if kept < keep_recent_tokens:
            continue
        cut = next(
            (candidate for candidate in candidates if candidate >= index),
            candidates[-1] if candidates else None,
        )
        break
    if cut is None:
        return None
    if any(contributions[index] for index in range(start, cut)):
        return cut
    return None


def _is_candidate(
    contributions: Sequence[Sequence[AgentTranscriptMessage]], index: int
) -> bool:
    part = contributions[index]
    first = part[0] if part else None
    if type(first) is AgentAssistantMessage:
        return True
    if type(first) is not AgentUserMessage:
        return False
    # A result of the preceding assistant's calls that follows this entry,
    # before the next assistant, belongs before it.
    calls: frozenset[str] = frozenset()
    for before in range(index - 1, -1, -1):
        assistant = next(
            (
                m
                for m in reversed(contributions[before])
                if type(m) is AgentAssistantMessage
            ),
            None,
        )
        if assistant is None:
            continue
        calls = frozenset(call.provider_correlation_id for call in assistant.tool_calls)
        break
    if not calls:
        return True
    for after in range(index, len(contributions)):
        for position, message in enumerate(contributions[after]):
            if type(message) is AgentAssistantMessage and (
                after > index or position > 0
            ):
                return True
            if (
                type(message) is AgentToolResultMessage
                and message.provider_correlation_id in calls
            ):
                return False
    return True


def summarized_messages(view: ContextView, cut: int) -> list[AgentTranscriptMessage]:
    """Model messages of the entries before ``cut``: the head marker first,
    ordered like model context (Pi ``summarizedMessages``)."""

    return order_tool_results([m for part in view.contributions[:cut] for m in part])


def estimate_context(
    view: ContextView, extra: Sequence[AgentTranscriptMessage] = ()
) -> int:
    """Pi ``estimateContext`` (spec §8.3): the usage of the newest measured
    assistant appended after the head marker, whose request included the
    marker, plus estimates of the messages after it and of ``extra``;
    without one, estimates of every message."""

    after = view.head.id if view.head is not None else -math.inf
    measured: AgentAssistantMessage | None = None
    for index in range(len(view.entries) - 1, -1, -1):
        if measured is not None:
            break
        if view.entries[index].id <= after:
            continue
        measured = next(
            (
                m
                for m in reversed(view.contributions[index])
                if type(m) is AgentAssistantMessage and context_tokens(m.usage) > 0
            ),
            None,
        )
    start = 0
    tokens = 0
    if measured is not None:
        tokens = context_tokens(measured.usage)
        # ``lastIndexOf`` by identity; not found starts at 0, as in Pi.
        start = next(
            (
                i + 1
                for i in range(len(view.messages) - 1, -1, -1)
                if view.messages[i] is measured
            ),
            0,
        )
    tokens += sum(estimate_message_tokens(m) for m in view.messages[start:])
    tokens += sum(estimate_message_tokens(m) for m in extra)
    return tokens


# ─── Serialization ────────────────────────────────────────────────────────


def serialize_conversation(messages: Sequence[AgentTranscriptMessage]) -> str:
    """Pi ``serializeConversation``: messages as plain text, so the
    summarizer reads a transcript instead of continuing it. System messages
    and thinking are omitted; tool results are truncated."""

    parts: list[str] = []
    for message in messages:
        if type(message) is AgentUserMessage:
            if message.content.value:
                parts.append(f"[User]: {message.content.value}")
        elif type(message) is AgentAssistantMessage:
            blocks = message.ordered_content()
            texts = [b.text for b in blocks if isinstance(b, TextContent)]
            calls = [
                f"{b.tool_name}({_call_arguments(b)})"
                for b in blocks
                if isinstance(b, AgentToolCall)
            ]
            if texts:
                parts.append("[Assistant]: " + "\n".join(texts))
            if calls:
                parts.append("[Assistant tool calls]: " + "; ".join(calls))
        elif type(message) is AgentToolResultMessage:
            text = (
                "\n".join(b.text for b in message.blocks if isinstance(b, TextContent))
                if message.blocks
                else message.content.value
            )
            if text:
                parts.append(f"[Tool result]: {truncate(text, TOOL_RESULT_MAX_CHARS)}")
    return "\n\n".join(parts)


def summary_prompt(
    messages: Sequence[AgentTranscriptMessage],
    instructions: str | None,
    imported_summary: str = "",
) -> str:
    """The summarizer's user message: the serialized conversation, the
    prompt, and any instructions (Pi ``summaryPrompt``). It starts with an
    ``imported_summary`` as with a summary Pi's head marker holds."""

    focus = "" if instructions is None else f"\n\nAdditional focus: {instructions}"
    text = serialize_conversation(messages)
    if imported_summary:
        text = f"[User]: {SUMMARY_PREFIX}{imported_summary}{SUMMARY_SUFFIX}\n\n{text}"
    return f"<conversation>\n{text}\n</conversation>\n\n{SUMMARIZATION_PROMPT}{focus}"


def truncate(text: str, max_units: int) -> str:
    """Pi ``truncate`` in UTF-16 units; never splits a surrogate pair (the
    cut moves before the pair, so the note counts one more unit)."""

    units = text.encode("utf-16-le", "surrogatepass")
    total = len(units) // 2
    if total <= max_units:
        return text
    cut = max_units
    if (
        cut > 0
        and 0xD800 <= int.from_bytes(units[2 * cut - 2 : 2 * cut], "little") <= 0xDBFF
    ):
        cut -= 1
    kept = units[: 2 * cut].decode("utf-16-le", "surrogatepass")
    return f"{kept}\n\n[... {total - cut} more characters truncated]"


def _call_arguments(call: AgentToolCall) -> str:
    text = call.arguments_json.value
    arguments = _parsed(text)
    if type(arguments) is not dict:
        return text
    try:
        return ", ".join(
            f"{key}={js_json(value)}" for key, value in _js_items(arguments)
        )
    except RecursionError:
        return text


def _arguments_json(call: AgentToolCall) -> str:
    text = call.arguments_json.value
    arguments = _parsed(text)
    if arguments is _UNPARSED:
        return text
    try:
        return js_json(arguments)
    except RecursionError:
        return text


_UNPARSED = object()


def _parse_int(text: str) -> int | float:
    # An integer literal beyond any double is JavaScript's Infinity; this
    # also stays clear of Python's limit on integer string conversion.
    if len(text.lstrip("-")) > 400:
        return -math.inf if text.startswith("-") else math.inf
    return int(text)


def _parsed(text: str) -> Any:
    """Parsed JSON, or ``_UNPARSED`` for text that does not parse or nests
    deeper than Python's recursion limit allows (callers use the raw text)."""

    try:
        return json.loads(text, parse_int=_parse_int)
    except (ValueError, RecursionError):
        return _UNPARSED


# ─── JSON.stringify ───────────────────────────────────────────────────────

_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def js_json(value: Any) -> str:
    """Compact ``JSON.stringify`` of a parsed JSON value: no spaces,
    non-ASCII kept, numbers as JavaScript prints them, lone surrogates
    escaped. Raises ``ValueError`` for text that did not parse."""

    if value is _UNPARSED:
        raise ValueError("Unparsed JSON text")
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if type(value) is str:
        return _LONE_SURROGATE.sub(
            lambda match: f"\\u{ord(match.group()):04x}",
            json.dumps(value, ensure_ascii=False),
        )
    if type(value) is int:
        return _js_integer(value)
    if type(value) is float:
        return _js_number(value)
    if isinstance(value, Mapping):
        return (
            "{"
            + ",".join(f"{js_json(k)}:{js_json(v)}" for k, v in _js_items(value))
            + "}"
        )
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(js_json(item) for item in value) + "]"
    return "null"


def _js_integer(value: int) -> str:
    if abs(value) < 2**53:
        return str(value)
    try:
        return _js_number(float(value))
    except OverflowError:
        # JavaScript parses such a literal as Infinity, which prints null.
        return "null"


_ARRAY_INDEX = re.compile(r"0|[1-9][0-9]*")


def _js_items(mapping: Mapping[Any, Any]) -> list[tuple[str, Any]]:
    """Object members in JavaScript property order: array-index keys first,
    ascending, then the other keys in insertion order."""

    items = [(str(key), value) for key, value in mapping.items()]

    def index(key: str) -> bool:
        # At most 10 digits: longer keys are never an index, and ``int``
        # refuses digit strings beyond Python's conversion limit.
        return (
            len(key) <= 10
            and _ARRAY_INDEX.fullmatch(key) is not None
            and int(key) < 2**32 - 1
        )

    first = sorted((item for item in items if index(item[0])), key=lambda i: int(i[0]))
    return first + [item for item in items if not index(item[0])] if first else items


def _js_number(value: float) -> str:
    """ECMAScript ``Number::toString`` over the shortest round-trip digits."""

    if not math.isfinite(value):
        return "null"
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    _, digit_tuple, exponent = Decimal(repr(abs(value))).normalize().as_tuple()
    digits = "".join(map(str, digit_tuple))
    k = len(digits)
    n = int(exponent) + k
    if k <= n <= 21:
        text = digits + "0" * (n - k)
    elif 0 < n <= 21:
        text = f"{digits[:n]}.{digits[n:]}"
    elif -6 < n <= 0:
        text = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        mantissa = digits if k == 1 else f"{digits[0]}.{digits[1:]}"
        text = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + text


# ─── Summary entry ────────────────────────────────────────────────────────


def summary_entry(
    first_kept: int, summary: str, reason: CompactionReason
) -> dict[str, Any]:
    """The summary entry draft (spec §8.7 placement): a ``pi.compaction``
    head marker on the first kept entry, carrying the wrapped summary as one
    user message and the compaction's reason.

    Raises ``ValueError`` for a summary longer than a native user message
    may be, and for an unknown reason or a non-positive ``first_kept``.
    """

    safe_integer(first_kept)
    if reason not in COMPACTION_REASONS:
        raise ValueError("Unknown compaction reason")
    if type(summary) is not str:
        raise TypeError("A summary is a string")
    message = AgentUserMessage(
        ProductContent(f"{SUMMARY_PREFIX}{summary}{SUMMARY_SUFFIX}")
    )
    return {
        "kind": COMPACTION_ENTRY_KIND,
        "head": first_kept,
        "model": [encode_canonical(message)],
        "data": {"reason": reason},
    }
