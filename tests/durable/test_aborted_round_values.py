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
        ProductContent("Tool is not available"),
        "call-1",
        True,
        details={"code": "tool_unavailable"},
    )
    assert read(legacy, offered=False) == {"callId": "call-1", "entryId": 11}
    with pytest.raises(DurableToolError):
        # Only an unoffered call's result was written inline.
        read(legacy, offered=True)
    with pytest.raises(DurableToolError):
        # Only as that writer wrote it (review round 3).
        read(
            replace(legacy, details={"code": "tool_unavailable", "x": 1}), offered=False
        )


def test_an_extra_block_on_an_unoffered_abort_result_is_refused():
    """Not read as a legacy inline result either (review round 3)."""
    written = unstarted_result(CALL, {"unoffered": True})
    assert read(written, offered=False) == {"callId": "call-1", "unoffered": True}
    tampered = replace(
        written,
        blocks=(
            TextContent(written.content.value),
            ImageContent("aGVsbG8=", "image/png"),
        ),
    )
    with pytest.raises(DurableToolError):
        read(tampered, offered=False)


@pytest.mark.parametrize(
    "change",
    [
        {"terminate": True},
        {"add_tools": ("write",)},
        {"handoff": "next"},
    ],
    ids=["terminate", "add_tools", "handoff"],
)
def test_a_changed_persisted_field_is_refused(change):
    """Every stored field takes part, not only message equality (review
    round 3)."""
    written = unstarted_result(CALL, {})
    with pytest.raises(DurableToolError):
        read(replace(written, **change), offered=True)


def test_a_round_of_an_aborted_generation_is_read_by_the_abort_reader(monkeypatch):
    """The completed view reads every round of an aborted generation with
    the abort handler's validation, so an unoffered call's written result
    with an extra block is not taken as a legacy inline result (review
    round 3)."""
    from pipy_harness.native.durable import completed_values
    from pipy_harness.native.durable.generation_tasks import (
        GENERATION_NAME,
        GENERATION_VERSION,
    )

    head = (
        SimpleNamespace(tool_calls=(CALL,)),
        SimpleNamespace(authorizes=lambda name: False),
    )
    monkeypatch.setattr(completed_values, "_round_head", lambda by_id, id: head)
    parent = {
        **PARENT,
        "kind": GENERATION_NAME,
        "version": GENERATION_VERSION,
        "state": {"status": "terminal", "outcome": {"status": "aborted"}},
    }
    assistant = SimpleNamespace(id=5, to_tree=lambda: {"byTaskId": PARENT["id"]})
    written = unstarted_result(CALL, {"unoffered": True})

    def links(message):
        by_id = {5: assistant, 11: stored(message)}
        return completed_values._closed_links(by_id, [parent], {"rounds": {"5": [11]}})

    assert links(written) == {11}
    tampered = replace(
        written,
        blocks=(
            TextContent(written.content.value),
            ImageContent("aGVsbG8=", "image/png"),
        ),
    )
    with pytest.raises(DurableToolError):
        links(tampered)


def test_the_replacement_of_a_retried_call_is_the_calls_task():
    """An operator's tool retry leaves the original task (``aborted``/
    ``operator_retry``) beside its replacement with the same owner and input;
    the round's result belongs to the replacement (review round 4)."""
    from pipy_harness.native.durable.generation_tasks import (
        TOOL_NAME,
        TOOL_VERSION,
        model_input,
    )
    from pipy_harness.native.durable.tool_rounds import ended_result

    def tool(id, outcome):
        return {
            "id": id,
            "kind": TOOL_NAME,
            "version": TOOL_VERSION,
            "owner": PARENT["id"],
            "conversationId": 1,
            "input": model_input(3, "call-1", False),
            "abortRequested": True,
            "state": {"status": "terminal", "outcome": outcome},
        }

    replaced = tool(20, {"status": "aborted", "reason": "operator_retry"})
    ending = {"status": "aborted", "reason": "interrupted"}
    replacement = tool(21, ending)
    written = ended_result(CALL, ending)
    slot = aborted_round_slot(
        stored(written), PARENT, 3, CALL, True, [replaced, replacement]
    )
    assert slot == {"callId": "call-1", "taskId": 21}
