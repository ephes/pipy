"""DE45c-R5: extension tools report usage as Pi lets them (P19).

Pi 1.5.0 (pin ``f9a26365``): an extension tool's ``execute`` returns an
``AgentToolResult`` whose optional ``usage`` is the spend of the execution
itself (``packages/agent/src/types.ts``); the durable Harness stores it on
the ``pi.tool-result`` message and adds it to ``pi.usage.tools`` under the
tool's name in the commit that appends the result (``appendToolResult``, the
pinned ``harness-inbox.test.ts`` case "totals assistant usage per model and
tool usage per tool"). A ``tool_result`` handler sees it on the event and may
replace it (``ToolResultEvent.usage``, ``ToolResultEventResult.usage``,
``packages/coding-agent/src/core/extensions/types.ts``).

Native: ``ToolResult.usage`` of an extension tool reaches the durable tool
task through the extension tool port, on Memory, SQLite and reopened SQLite.
The ordinary loop's ``tool_result`` hooks are checked in
``tests/test_native_extension_tool_usage.py``.
"""

from __future__ import annotations

import sys
from typing import Any

import pytest
from test_de45c_r2_tool_usage import PI_SPENT, SPENT
from test_tool_adapters import (
    session_fixture,  # noqa: F401 - the Memory and SQLite session fixture
    tool_results,
)
from test_tool_mcp_extension import extension, run

from pipy_harness.extensions import ToolResult
from pipy_harness.native.agent.messages import (
    AgentMessageUsage,
    AgentToolResultMessage,
    AgentUsageCost,
)
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_adapters import extension_tool
from pipy_harness.native.tools.base import ToolContext, ToolRequest


def spending(usage: Any):
    def handler(ctx: Any, arguments: Any) -> ToolResult:
        return ToolResult("spent", usage=usage)

    return handler


def tools_bucket(session: Session, conversation: int) -> Any:
    snapshot = session.snapshot(USAGE_DOC, conversation_id=conversation)
    if snapshot is None:
        return None
    value: Any = snapshot.value.thaw()
    return value.get("tools")


def test_an_extension_tool_reports_its_usage(session, tmp_path):  # noqa: F811
    tool = extension_tool(*extension(tmp_path, "spend", "direct", spending(SPENT)))
    conversation, rows = run(session, tmp_path, [tool], calls=("spend",))
    assert all(
        r["state"]["outcome"]["status"] == "completed"
        for r in rows
        if "outcome" in r["state"]
    ), rows
    (result,) = tool_results(session, conversation)
    assert isinstance(result, AgentToolResultMessage)
    assert result.content.value == "spent" and result.usage == SPENT
    assert tools_bucket(session, conversation) == {"spend": PI_SPENT}
    path = tmp_path / "session.sqlite"
    if path.exists():
        session.close(timeout=10)
        reopened = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            assert tool_results(reopened, conversation) == [result]
            assert tools_bucket(reopened, conversation) == {"spend": PI_SPENT}
        finally:
            reopened.close(timeout=10)


def test_a_tool_total_past_the_safe_integers_stays_storable(session, tmp_path):  # noqa: F811
    """Two calls whose counters each fit but whose sum does not: both
    results are kept and the tool's total stops at ``2**53 - 1`` (Pi's
    ``Number.MAX_SAFE_INTEGER``), which the checkpoint can store."""

    reported = iter([AgentMessageUsage(input=2**53 - 1), AgentMessageUsage(input=2)])

    def handler(ctx: Any, arguments: Any) -> ToolResult:
        return ToolResult("spent", usage=next(reported))

    tool = extension_tool(*extension(tmp_path, "spend", "direct", handler))
    conversation, rows = run(session, tmp_path, [tool], calls=("spend", "spend"))
    assert all(
        r["state"]["outcome"]["status"] == "completed"
        for r in rows
        if "outcome" in r["state"]
    ), rows
    results = tool_results(session, conversation)
    assert [r.usage.input for r in results] == [2**53 - 1, 2]
    assert tools_bucket(session, conversation)["spend"]["input"] == 2**53 - 1
    path = tmp_path / "session.sqlite"
    if path.exists():
        session.close(timeout=10)
        reopened = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            again = tool_results(reopened, conversation)
            assert again == results
            # Message equality leaves usage out: compare it explicitly.
            assert [r.usage.input for r in again] == [2**53 - 1, 2]
            assert tools_bucket(reopened, conversation)["spend"]["input"] == 2**53 - 1
        finally:
            reopened.close(timeout=10)


def test_an_extension_tool_without_usage_charges_nothing(session, tmp_path):  # noqa: F811
    tool = extension_tool(*extension(tmp_path, "free", "direct", spending(None)))
    conversation, _rows = run(session, tmp_path, [tool], calls=("free",))
    (result,) = tool_results(session, conversation)
    assert result.usage is None and result.is_error is False
    assert not tools_bucket(session, conversation)


@pytest.mark.parametrize(
    "usage",
    [
        {"input": 1},
        3,
        PI_SPENT,
        True,
        AgentMessageUsage(input=2**53 + 1),
        AgentMessageUsage(reasoning=2**53),
        AgentMessageUsage(cost=AgentUsageCost(input=2.0**60)),
    ],
)
def test_usage_of_another_kind_is_the_tools_error(tmp_path, usage):
    """Only an ``AgentMessageUsage`` the checkpoint can store is usage
    (counters within the safe integers); anything else makes the result an
    error, as invalid blocks do, and charges nothing."""

    _registered, port = extension(tmp_path, "odd", "direct", spending(usage))
    result = port.invoke(
        ToolRequest("pipy-tool-1", "odd", {"x": 1}, provider_correlation_id="c1"),
        ToolContext(workspace_root=tmp_path),
    )
    assert result.is_error is True and result.usage is None
    assert result.output_text == "extension tool error: invalid result usage"


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_cost_sum_past_the_float_range_stays_storable(tmp_path, backend, monkeypatch):
    """An ``afterTool`` hook may report any finite cost; two of them whose
    sum overflows keep both results and the tool's total at the largest
    finite float, which the checkpoint can store."""

    from test_de45c_r2_tool_usage import observed
    from test_de45c_r2_tool_usage import run as hold_run
    from test_tool_boundaries import isolated

    from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
    from pipy_harness.native.durable.registry import Extension, Hook

    isolated(monkeypatch, tmp_path)
    huge = AgentMessageUsage(cost=AgentUsageCost(1e308, 0, 0, 0, 1e308))

    def spend(call, result, api, context):
        return AgentToolResultTransform(result.content, usage=huge)

    hooks = Extension("audit", hooks=(Hook("pi.tool", {"afterTool": spend}),))
    session, path, conversation = hold_run(
        tmp_path, backend, None, hooks, calls=("hold", "hold")
    )
    try:
        ledger, results = observed(session, conversation)
        assert [r.usage.cost.total for r in results] == [1e308, 1e308]
        assert ledger["tools"]["hold"]["cost"]["total"] == sys.float_info.max
        assert ledger["tools"]["hold"]["cost"]["input"] == sys.float_info.max
    finally:
        session.close(timeout=10)
    if backend == "sqlite":
        reopened = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            ledger, results = observed(reopened, conversation)
            assert [r.usage.cost.total for r in results] == [1e308, 1e308]
            assert ledger["tools"]["hold"]["cost"]["total"] == sys.float_info.max
        finally:
            reopened.close(timeout=10)
