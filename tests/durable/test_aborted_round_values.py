"""DE43c4 review round 2: the completed view's reading of a round the
generation's abort handler closed (``tool_graph.aborted_round_slot``).

A generation-written result must be the whole message that writer writes
(blocks included, only its generated request ID differs); a pre-DE25
round's inline result of an unoffered call, which the abort handler keeps,
is read as the round reader reads it.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from pipy_harness.native.agent.content import (
    ImageContent,
    ProductContent,
    TextContent,
)
from pipy_harness.native.agent.messages import AgentToolCall, AgentToolResultMessage
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.tool_graph import aborted_round_slot
from pipy_harness.native.durable.tool_rounds import unstarted_result
from pipy_harness.native.durable.tool_values import DurableToolError

PARENT = {"id": 7, "conversationId": 1}
CALL = AgentToolCall("call-1", "read", ProductContent("{}"))


def stored(message: AgentToolResultMessage, entry_id: int = 11):
    tree = {
        "conversationId": 1,
        "kind": "pi.tool-result",
        "byTaskId": PARENT["id"],
        "model": [encode_canonical(message)],
        "data": {},
    }
    return SimpleNamespace(id=entry_id, to_tree=lambda: tree)


def read(message: AgentToolResultMessage, *, offered: bool):
    return aborted_round_slot(stored(message), PARENT, 3, CALL, offered, [])


def test_the_written_abort_result_is_read_without_its_request_id():
    written = unstarted_result(CALL, {})
    again = replace(written, tool_request_id="pipy-tool-other")
    assert read(again, offered=True) == {"callId": "call-1"}


def test_an_extra_block_on_a_written_abort_result_is_refused():
    written = unstarted_result(CALL, {})
    text = written.content.value
    tampered = replace(
        written,
        blocks=(TextContent(text), ImageContent("aGVsbG8=", "image/png")),
    )
    with pytest.raises(DurableToolError):
        read(tampered, offered=True)


def test_a_pre_de25_inline_unoffered_result_is_kept():
    legacy = AgentToolResultMessage(
        "pipy-tool-legacy",
        "read",
        ProductContent("Tool read is not available"),
        "call-1",
        True,
        details={"code": "tool_unavailable"},
    )
    assert read(legacy, offered=False) == {"callId": "call-1", "entryId": 11}
    with pytest.raises(DurableToolError):
        # Only an unoffered call's result was written inline.
        read(legacy, offered=True)
