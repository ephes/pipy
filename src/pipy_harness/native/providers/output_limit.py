"""The output limit of a request whose provider needs one (Claude).

Pi asks for the model's whole output limit, thinking included, and lowers it
only as far as the context window requires (``simple-options.ts``
``clampMaxTokensToContext`` and ``adjustMaxTokensForThinking``). Pi streams;
these adapters do not, so the request's timeout lowers it here too.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from pipy_harness.native.agent.history import (
    estimate_context_tokens,
    usage_context_tokens,
)
from pipy_harness.native.agent.messages import AgentAssistantMessage
from pipy_harness.native.models import ProviderRequest

# Always left between the measured input and the output.
CONTEXT_SAFETY_TOKENS = 4096
# The margin against an input counted higher than measured, kept only while it
# leaves ``MIN_OUTPUT_WITH_RATIO_MARGIN``.
CONTEXT_SAFETY_PERCENT = 15
MIN_OUTPUT_WITH_RATIO_MARGIN = 32_768
# Always left for the answer when a thinking budget shares the limit.
MIN_ANSWER_TOKENS = 1024
# Never ask for less. The usage of an answer kept over a compaction measured
# the longer context before it, so the room can look smaller than it is; Pi
# tells that by message timestamps, which a request here does not carry.
MIN_OUTPUT_TOKENS = 4096


# The Claude adapters do not stream, so their timeout covers the whole answer.
# They ask for no more than it leaves time for at this speed, low enough to
# leave room for the input's processing (Anthropic's SDK sizes such requests by
# 128,000 tokens an hour).
TOKENS_PER_SECOND = 35


def input_tokens(request: ProviderRequest, tools: Sequence[Any]) -> int:
    """The last answer's usage plus what follows it, else an estimate of the
    whole request (four characters per token)."""
    tokens = estimate_context_tokens(request.messages)
    if any(
        isinstance(message, AgentAssistantMessage)
        and message.stop_reason is None
        and message.usage is not None
        and usage_context_tokens(message) > 0
        for message in request.messages
    ):
        return tokens
    rest = [request.system_prompt]
    if not request.messages:
        rest.append(request.user_prompt)
    if tools:
        rest.append(json.dumps(tools))
    return tokens + sum(-(-len(text) // 4) for text in rest)


def output_limit(
    request: ProviderRequest,
    tools: Sequence[Any],
    *,
    max_tokens: int,
    context_window: int | None,
    timeout_seconds: float | None = None,
) -> int:
    """``max_tokens`` fitted into the request's timeout, and into the context
    window beside the input."""
    if timeout_seconds:
        in_time = max(MIN_OUTPUT_TOKENS, int(timeout_seconds * TOKENS_PER_SECOND))
        max_tokens = min(max_tokens, in_time)
    if not context_window or max_tokens <= MIN_OUTPUT_TOKENS:
        return max_tokens
    used = input_tokens(request, tools)
    room = context_window - used
    margin = max(CONTEXT_SAFETY_TOKENS, -(-used * CONTEXT_SAFETY_PERCENT // 100))
    if room - margin >= MIN_OUTPUT_WITH_RATIO_MARGIN:
        return min(max_tokens, room - margin)
    fitted = min(MIN_OUTPUT_WITH_RATIO_MARGIN, room - CONTEXT_SAFETY_TOKENS)
    return min(max_tokens, max(MIN_OUTPUT_TOKENS, fitted))


def thinking_budget(budget: int, max_tokens: int) -> int:
    """Pi ``clampThinkingBudgetToAnswerRoom``."""
    return min(budget, max(0, max_tokens - MIN_ANSWER_TOKENS))
