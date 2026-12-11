"""DE45c-R2: a tool result's usage is settled as Pi settles it (P19).

Pi durable 1.5.0 (pin ``f9a26365``) ``harness/tool.ts`` ``appendToolResult``:
a ``ToolExecutionResult.usage`` (the spend of the execution itself, such as
a model call) is stored on the ``pi.tool-result`` message and added to the
conversation's ``pi.usage.tools`` under the tool's name in the commit that
appends the result. The pinned faux case ``harness-inbox.test.ts`` ("totals
assistant usage per model and tool usage per tool") has a tool ``hold``
return ``{output: [], usage: spent}`` and observes ``usage.tools ==
{hold: spent}`` and ``result.usage == spent``. Native runs the same
observation through the durable generation and tool tasks on Memory, SQLite
and reopened SQLite, and the second case's ``afterTool`` that replaces the
usage (``afterResult.usage ?? result.usage``). Usage of nested calls is
DE38b4's (``test_de38b4_nested_usage.py``).
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from typing import Any

import pytest
from generation_support import Wire, admit, definition, seed
from test_tool_boundaries import isolated, run_idle

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessageUsage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUsageCost,
)
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.automation.serialize import (
    serialize_message,
    tool_result_json,
)
from pipy_harness.native.durable.canonical_codec import (
    CanonicalCodecError,
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.session_tree import MessageEntry, NativeSessionTree
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

# Pi's ``spent`` of the first case.
SPENT = AgentMessageUsage(
    input=1,
    output=2,
    cache_read=3,
    cache_write=4,
    total_tokens=10,
    cost=AgentUsageCost(
        input=0.1, output=0.2, cache_read=0.3, cache_write=0.4, total=1
    ),
)
PI_SPENT = {
    "input": 1,
    "output": 2,
    "cacheRead": 3,
    "cacheWrite": 4,
    "totalTokens": 10,
    "cost": {
        "input": 0.1,
        "output": 0.2,
        "cacheRead": 0.3,
        "cacheWrite": 0.4,
        "total": 1,
    },
}
# Pi's ``spent`` of the second case, returned by ``afterTool``.
REPLACED = AgentMessageUsage(
    input=5, output=0, total_tokens=5, cost=AgentUsageCost(0, 0, 0, 0, 0)
)
PI_REPLACED = {
    "input": 5,
    "output": 0,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 5,
    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0},
}


class Hold:
    """Pi's ``holdTool``: no output, the execution's own spend."""

    def __init__(self, usage: AgentMessageUsage | None) -> None:
        self.usage = usage
        self.definition = ToolDefinition(
            "hold",
            "hold",
            {"type": "object", "properties": {"x": {"type": "integer"}}},
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        return ToolExecutionResult(
            request.tool_request_id,
            "",
            provider_correlation_id=request.provider_correlation_id,
            usage=self.usage,
        )


class Rounds(Wire):
    """The model calls the tools once, then answers ``done``."""

    def post_json(self, url: str, **kwargs: Any) -> Any:
        if self.calls:
            self.tool_calls = ()
        return super().post_json(url, **kwargs)


def run(tmp_path, backend, usage, *extensions, calls=("hold",)):
    path = tmp_path / "session.sqlite"
    store = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(path), mode="create")
    )
    session = Session(store)
    hold = Hold(usage)
    registry = Registry()
    registry.install(Extension("coding", tools=(DurableTool(hold.definition),)))
    for extension in extensions:
        registry.install(extension)
    source = AgentSource(registry)
    tool = define_tool_task(
        {"hold": ToolRegistration(hold, "fixture.hold", "1", "safe")},
        workspace_root=tmp_path,
    )
    generation = definition(tmp_path, Rounds(calls), agent=source)
    snapshot = snapshot_provider_request(
        replace(
            seed(tmp_path).request,
            system_prompt="",
            available_tools=(hold.definition,),
        )
    )
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool])
    rows = {r.id: r.to_tree() for r in scheduler.inspect()}
    assert rows[task]["state"]["outcome"]["status"] == "completed", rows[task]
    return session, path, conversation


def observed(session: Session, conversation: int) -> tuple[Any, list[Any]]:
    snapshot = session.snapshot(USAGE_DOC, conversation_id=conversation)
    assert snapshot is not None
    ledger: Any = snapshot.value.thaw()
    page = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    )
    trees: list[Any] = [e.to_tree() for e in sorted(page.items, key=lambda e: e.id)]
    results = [
        decode_canonical(tree["model"][0])
        for tree in trees
        if tree["kind"] == "pi.tool-result"
    ]
    return ledger, results


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    isolated(monkeypatch, tmp_path)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_tool_usage_is_stored_on_the_result_and_in_the_tools_bucket(tmp_path, backend):
    session, path, conversation = run(tmp_path, backend, SPENT)
    ledger, [result] = observed(session, conversation)
    assert ledger["tools"] == {"hold": PI_SPENT}
    assert list(ledger["models"]) == ["openai/gpt-test"]
    assert isinstance(result, AgentToolResultMessage) and result.usage == SPENT
    session.close(timeout=10)
    if backend == "sqlite":
        reopened = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            assert observed(reopened, conversation) == (ledger, [result])
            assert reopened.snapshot(
                USAGE_DOC, conversation_id=conversation
            ).value.thaw()["tools"] == {"hold": PI_SPENT}
        finally:
            reopened.close(timeout=10)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_two_results_of_one_tool_add_up(tmp_path, backend):
    session, _, conversation = run(tmp_path, backend, SPENT, calls=("hold", "hold"))
    try:
        ledger, results = observed(session, conversation)
        assert [r.usage for r in results] == [SPENT, SPENT]
        hold = ledger["tools"]["hold"]
        assert (hold["input"], hold["totalTokens"]) == (2, 20)
        assert hold["cost"]["total"] == 2
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_result_without_usage_charges_no_tool(tmp_path, backend):
    session, _, conversation = run(tmp_path, backend, None)
    try:
        ledger, [result] = observed(session, conversation)
        assert ledger["tools"] == {} and result.usage is None
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("own", [None, SPENT])
def test_after_tool_replaces_the_usage(tmp_path, backend, own):
    def spend(call, result, api, context):
        return AgentToolResultTransform(result.content, usage=REPLACED)

    def keep(call, result, api, context):
        # No usage returned: Pi keeps the result's (``??``).
        return AgentToolResultTransform(ProductContent("kept"))

    hooks = Extension("audit", hooks=(Hook("pi.tool", {"afterTool": spend}),))
    later = Extension("later", hooks=(Hook("pi.tool", {"afterTool": keep}),))
    session, _, conversation = run(tmp_path, backend, own, hooks, later)
    try:
        ledger, [result] = observed(session, conversation)
        assert ledger["tools"] == {"hold": PI_REPLACED}
        assert result.usage == REPLACED and result.content.value == "kept"
    finally:
        session.close(timeout=10)


def test_the_result_message_carries_its_usage_in_version_5_and_json():
    message = AgentToolResultMessage(
        "pipy-tool-request-1", "hold", ProductContent(""), "call:0", usage=SPENT
    )
    tree = encode_canonical(message)
    assert tree["codec_version"] == 5
    assert decode_canonical(tree).usage == SPENT
    plain = replace(message, usage=None)
    assert encode_canonical(plain)["codec_version"] < 5
    # Pi ``ToolResultMessage.usage`` and ``AgentToolResult.usage``.
    assert serialize_message(message)["usage"] == PI_SPENT
    assert tool_result_json(message)["usage"] == PI_SPENT
    assert "usage" not in serialize_message(plain)
    assert "usage" not in tool_result_json(plain)


def test_a_stored_null_usage_and_an_older_version_are_refused():
    message = AgentToolResultMessage(
        "pipy-tool-request-1", "hold", ProductContent(""), "call:0", usage=SPENT
    )
    with pytest.raises(CanonicalCodecError):
        encode_canonical(message, codec_version=4)
    # Version 5 stores the usage only when set: a stored null is refused.
    tree = copy.deepcopy(encode_canonical(message))
    [node] = [n for n in tree["nodes"] if n["tag"] == "AgentToolResultMessage"]
    tree["nodes"][node["children"][node["keys"].index("usage")]] = {
        "tag": "scalar",
        "value": None,
    }
    with pytest.raises(CanonicalCodecError):
        decode_canonical(tree)


def test_the_session_file_saves_and_reloads_the_usage(tmp_path):
    """The ordinary session file stores Pi's ``usage`` beside the result."""
    tree = NativeSessionTree.create(tmp_path, session_dir=tmp_path / "sessions")
    call = AgentToolCall("call:0", "hold", ProductContent("{}"))
    tree.append_message(AgentAssistantMessage(ProductContent(""), tool_calls=(call,)))
    spent = AgentToolResultMessage(
        "pipy-tool-request-1", "hold", ProductContent(""), "call:0", usage=SPENT
    )
    tree.append_message(spent)
    tree.append_message(replace(spent, tool_request_id="pipy-tool-2", usage=None))
    assert tree.path is not None
    raw = [json.loads(line) for line in tree.path.read_text().splitlines()]
    stored = [row["message"] for row in raw if row.get("type") == "message"]
    assert stored[1]["usage"] == PI_SPENT and "usage" not in stored[2]
    reopened = NativeSessionTree.open(tree.path, strict=True)
    assert [
        entry.message.usage
        for entry in reopened.get_entries()
        if isinstance(entry, MessageEntry)
        and isinstance(entry.message, AgentToolResultMessage)
    ] == [SPENT, None]


def test_an_unresolved_stored_result_keeps_its_usage():
    """A stored result whose tool name the branch no longer gives keeps the
    usage when the session file is read and written again (review 1)."""
    from pipy_harness.native import session_tree

    body = {
        "role": "tool",
        "tool_request_id": "pipy-tool-request-1",
        "output_text": "",
        "is_error": False,
        "provider_correlation_id": "call:0",
        "usage": PI_SPENT,
    }
    message = session_tree._message_from_json(body, parent_id=None, by_id={})
    assert not isinstance(message, AgentToolResultMessage)
    assert message.usage == SPENT
    assert session_tree._message_to_json(message)["usage"] == PI_SPENT


def test_the_encoder_never_drops_a_usage_by_its_equality():
    """Absence is checked by identity: a usage value that claims to equal
    ``None`` is kept and then refused by the exact type check (review 1)."""

    class Odd(AgentMessageUsage):
        def __eq__(self, other: object) -> bool:
            return True

        __hash__ = AgentMessageUsage.__hash__

    message = AgentToolResultMessage(
        "pipy-tool-request-1", "hold", ProductContent(""), "call:0", usage=Odd()
    )
    with pytest.raises(CanonicalCodecError):
        encode_canonical(message)
