"""DE24e2: per-tool output limits (Pi ``ToolRegistration.outputLimits``).

Pi durable 1.5.0 (pin ``f9a26365``, ``harness/tool.ts`` ``outputLimits``,
``boundContent``) bounds a settled result with the tool's own limits. Native
keeps the full text as the stored fact (DE13b) and bounds what the model and
a calling tool read; a registration's ``output_limits`` is stored with a
version 2 output so the bound survives a reopen without the registration.
A tool without limits stores exactly what it did before.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from test_tool_adapters import (
    Probe,
    completed,
    lines,
    run,
    session_fixture,  # noqa: F401 - the Memory and SQLite session fixture
    tool_results,
)

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_output_values import (
    OutputLimits,
    project_tool_output,
)
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.durable.tool_values import read_native_tool_output
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.native.tools.read import ReadTool

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}
TEXT = "\n".join(f"line {n}" for n in range(1, 11))


class Lines:
    def __init__(self, name="lines"):
        self.definition = ToolDefinition(name, name, SCHEMA)

    def invoke(self, request, context):
        return ToolExecutionResult(
            request.tool_request_id,
            TEXT,
            provider_correlation_id=request.provider_correlation_id,
        )


def lines_tool(limits, name="lines"):
    return executable_tool(
        ToolRegistration(Lines(name), "fixture." + name, "1", "unsafe", limits)
    )


def stored_outputs(session, conversation):
    """Each tool result entry's stored output, read again from storage."""
    return [tree for tree, _ in stored_facts(session, conversation)]


def stored_facts(session, conversation):
    """Each tool result entry's stored output and outcome."""
    from pipy_harness.native.durable.storage import EntryQuery

    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    trees = []
    for entry in sorted(found, key=lambda e: e.id):
        tree = entry.to_tree()
        if tree["kind"] != "pi.tool-result":
            continue
        data = tree["data"]
        raw = (
            data["nativeToolReceipt"]["nativeToolOutput"]
            if "nativeToolReceipt" in data
            else data["nativeToolOutput"]
        )
        trees.append(read_native_tool_output(raw))
    return trees


@pytest.mark.parametrize(
    ("limits", "shown"),
    [
        (OutputLimits(max_lines=3, retain="head"), ["line 1", "line 2", "line 3"]),
        (OutputLimits(max_lines=3), ["line 8", "line 9", "line 10"]),
        (OutputLimits(max_bytes=14, retain="tail"), ["line 9", "line 10"]),
    ],
    ids=["head", "tail", "bytes"],
)
def test_a_tool_s_own_limits_bound_what_the_model_reads(
    session, tmp_path, limits, shown
):
    conversation, rows = run(session, tmp_path, [lines_tool(limits)], calls=("lines",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.content.value.splitlines() == [
        *shown,
        "<harness>",
        "[tool output truncated]",
        "</harness>",
    ]
    (stored,) = stored_outputs(session, conversation)
    # The full text stays the stored fact, with the limits it was bounded by.
    assert stored["version"] == 2
    assert stored["limits"] == {
        "maxBytes": limits.max_bytes or 50 * 1024,
        "maxLines": limits.max_lines or 2000,
        "retain": limits.retain or "tail",
    }


def test_limits_survive_a_reopen(tmp_path, monkeypatch):
    from test_tool_boundaries import isolated

    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        tool = lines_tool(OutputLimits(max_lines=2, retain="head"))
        conversation, rows = run(session, tmp_path, [tool], calls=("lines",))
        assert completed(rows)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        (result,) = tool_results(reopened, conversation)
        ((stored, outcome),) = stored_facts(reopened, conversation)
    finally:
        reopened.close(timeout=10)
    assert result.content.value.startswith("line 1\nline 2\n<harness>")
    assert stored["limits"]["retain"] == "head"
    # Projected again from the reopened full fact, without any registration.
    assert outcome.result.content.value == TEXT
    again = project_tool_output(stored, outcome)
    assert again.content.value == result.content.value


class Page:
    """Pi's ``read`` over one page of ``big.txt``."""

    def __init__(self, offset):
        self.offset = offset
        self.definition = ToolDefinition("lines", "lines", SCHEMA)

    def invoke(self, request, context):
        arguments = {"path": "big.txt", "offset": self.offset}
        result = ReadTool().invoke(replace(request, arguments=arguments), context)
        # Without a schema of its own a nested call's value is its text.
        return replace(result, structured_content=NO_STRUCTURED_CONTENT)


@pytest.mark.parametrize("offset", [1, 2001])
@pytest.mark.parametrize("width", [0, 100], ids=["lines", "bytes"])
@pytest.mark.parametrize("nested", [False, True], ids=["model", "nested"])
def test_a_cut_read_page_keeps_its_first_lines(
    session, tmp_path, offset, width, nested
):
    (tmp_path / "big.txt").write_text(
        "".join(f"line {n}{'.' * width}\n" for n in range(1, 5001))
    )
    seen = []

    class Caller:
        definition = ToolDefinition("caller", "caller", SCHEMA)

        def invoke(self, request, context):
            seen.append(context.nested_tools.execute("lines", {"x": 1}))
            return ToolExecutionResult(
                request.tool_request_id,
                "called",
                provider_correlation_id=request.provider_correlation_id,
            )

    page = ToolRegistration(Page(offset), "fixture.lines", "1", "unsafe")
    tools = [executable_tool(page)]
    if nested:
        caller = ToolRegistration(Caller(), "fixture.caller", "1", "unsafe")
        tools.append(executable_tool(caller))
    conversation, rows = run(
        session, tmp_path, tools, calls=("caller" if nested else "lines",)
    )
    assert completed(rows)
    if nested:
        (result,) = seen
        texts = [result.content, result.script_text, result.structured_content]
    else:
        (message,) = tool_results(session, conversation)
        texts = [message.content.value]
    for text in texts:
        assert text.startswith(f"line {offset}{'.' * width}\n")
        assert f"[Showing lines {offset}-" in text.splitlines()[-1]
        assert "[tool output truncated]" not in text


def test_a_tool_without_limits_stores_what_it_did_before(session, tmp_path):
    same = OutputLimits(max_bytes=50 * 1024, max_lines=2000, retain="tail")
    tools = [lines_tool(None, "plain"), lines_tool(same, "same")]
    conversation, rows = run(session, tmp_path, tools, calls=("plain", "same"))
    assert completed(rows)
    assert [r.content.value for r in tool_results(session, conversation)] == [
        TEXT,
        TEXT,
    ]
    # Limits equal to the defaults are no limits: version 1, no limits key.
    assert [t["version"] for t in stored_outputs(session, conversation)] == [1, 1]


def test_a_calling_tool_reads_the_nested_tool_s_bounded_output(session, tmp_path):
    tools = [
        lines_tool(OutputLimits(max_lines=2, retain="head")),
        executable_tool(
            ToolRegistration(Probe(tmp_path, ("lines",)), "fixture.probe", "1")
        ),
    ]
    conversation, rows = run(session, tmp_path, tools, calls=("probe",))
    assert completed(rows)
    # The probe records a result on one line (DE24e2d).
    assert lines(tmp_path)[1:] == [
        "lines:False:line 1\\nline 2\\n<harness>\\n[tool output truncated]\\n</harness>"
    ]


@pytest.mark.parametrize(
    "limits",
    [
        {"max_bytes": 50 * 1024 + 1},
        {"max_lines": 2001},
        {"max_lines": 0},
        {"max_bytes": True},
        {"retain": "middle"},
    ],
)
def test_limits_only_lower_the_native_bound(limits):
    with pytest.raises(ValueError, match="output limits"):
        OutputLimits(**limits)


# DE45g-F6: a result past the former 65,536-character value cap. Pi has no
# cap on a tool's result (``agent-loop.ts`` ``createToolResultMessage``);
# its durable harness bounds the output with the tool's limits and adds the
# ``truncated`` diagnostic (``harness/tool.ts`` ``finalResult``,
# ``boundContent``). 3,000 lines of 32 characters pass both the 51,200-byte
# and the 2,000-line bound.
BIG = "".join(f"row {n:05} {'.' * 21}\n" for n in range(3000))
assert len(BIG) == 96_000


class Big(Lines):
    def invoke(self, request, context):
        return ToolExecutionResult(
            request.tool_request_id,
            BIG,
            provider_correlation_id=request.provider_correlation_id,
        )


def big_tool(limits):
    return executable_tool(
        ToolRegistration(Big(), "fixture.big", "1", "unsafe", limits)
    )


def expected_big(limits):
    """The model text of ``BIG`` under ``limits`` (``None``: native)."""
    from pipy_harness.native.durable.tool_output_window import bound_output
    from pipy_harness.native.tools.truncate import truncate_tail

    if limits is None:
        tail = truncate_tail(BIG, max_bytes=50 * 1024, max_lines=2000).content
        return tail + "\n<harness>\n[tool output truncated]\n</harness>"
    cut = bound_output(BIG, 50 * 1024, 2000, "head")
    note = (
        f"[warning (truncated)] Output truncated to its beginning: "
        f"{cut.dropped_lines} lines, {cut.dropped_bytes} bytes dropped"
    )
    return cut.text + "\n<harness>\n" + note + "\n</harness>"


@pytest.mark.parametrize("limits", [None, OutputLimits(pi=True)], ids=["native", "pi"])
def test_a_result_past_65536_characters_completes_whole(session, tmp_path, limits):
    conversation, rows = run(session, tmp_path, [big_tool(limits)], calls=("lines",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert not result.is_error
    assert result.content.value == expected_big(limits)
    ((stored, outcome),) = stored_facts(session, conversation)
    # The whole result is the stored fact; the model reads its bound.
    assert outcome.result.content.value == BIG
    assert project_tool_output(stored, outcome).content.value == result.content.value


@pytest.mark.parametrize("limits", [None, OutputLimits(pi=True)], ids=["native", "pi"])
def test_a_result_past_65536_characters_survives_a_reopen(
    tmp_path, monkeypatch, limits
):
    from test_tool_boundaries import isolated

    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        conversation, rows = run(
            session, tmp_path, [big_tool(limits)], calls=("lines",)
        )
        assert completed(rows)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        (result,) = tool_results(reopened, conversation)
        ((stored, outcome),) = stored_facts(reopened, conversation)
    finally:
        reopened.close(timeout=10)
    assert result.content.value == expected_big(limits)
    assert outcome.result.content.value == BIG
    assert project_tool_output(stored, outcome).content.value == result.content.value
