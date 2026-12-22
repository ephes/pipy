"""DE24d: a durable tool result's structured output and bounded text.

Pi 1.5.0 ``tool.ts`` (pin ``f9a26365``: ``finalResult``,
``structuredOutputError``, ``outputValue``) and ``harness-structured-output``:
after the ``afterTool`` hooks the result's ``structuredOutput`` is checked
against the tool's schema. A model-issued call that breaks the contract only
loses the value, and the host is told; a nested call gets an error result
without it and an ``invalid_structured_output`` diagnostic. A nested call of
a tool without a schema gets its output text as the value, and a schema
tool's error without a value gets its text as a ``tool_error`` diagnostic.
Text a hook returns is bounded like the tool's own (Pi bounds after the
hooks).
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from generation_support import admit, definition, seed
from report_routes import (
    listen,
    report_routes_reset,  # noqa: F401 - autouse
)
from test_tool_boundaries import isolated
from test_tool_nested import drain, session_fixture, tool_results
from tool_support import CountedWire, database

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT, ProductContent
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.durable.tool_values import entry_tool_output
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

__all__ = ["session_fixture"]

SCHEMA = {
    "type": "object",
    "properties": {"n": {"type": "integer"}},
    "required": ["n"],
}
INPUT = {"type": "object", "properties": {"x": {"type": "integer"}}}
# A recursive schema and a value nested deeper than the validator can follow.
RECURSIVE = {"type": "object", "properties": {"next": {"$ref": "#"}}}


def _deep(depth):
    value: dict = {}
    for _ in range(depth):
        value = {"next": value}
    return value


DEEP = _deep(5000)

# name: (output schema, structured content, is_error, text)
SHAPES = {
    "free": (None, NO_STRUCTURED_CONTENT, False, "free text"),
    "free_value": (None, {"n": 1}, False, "free value"),
    "typed": (SCHEMA, {"n": 1}, False, "typed"),
    "typed_wrong": (SCHEMA, {"n": "one"}, False, "typed wrong"),
    "typed_missing": (SCHEMA, NO_STRUCTURED_CONTENT, False, "typed missing"),
    "typed_error": (SCHEMA, NO_STRUCTURED_CONTENT, True, "it broke"),
    "typed_deep": (RECURSIVE, DEEP, False, "typed deep"),
}
# What a model-issued call does not store (the model never reads it): an
# output over 50 KB, and a value with an integer the store cannot hold.
LONG = {"n": 1, "output": "\u4e2d" * (20 * 1024)}  # three bytes each
BIG = {"n": 9007199254740993}
SHAPES |= {
    "typed_long": (SCHEMA, LONG, False, "typed long"),
    "typed_big": (SCHEMA, BIG, False, "typed big"),
}


class Shaped:
    def __init__(self, name):
        schema, self.value, self.error, self.text = SHAPES[name]
        self.definition = ToolDefinition(name, name, INPUT, output_schema=schema)

    def invoke(self, request, context):
        return ToolExecutionResult(
            request.tool_request_id,
            self.text,
            provider_correlation_id=request.provider_correlation_id,
            is_error=self.error,
            structured_content=self.value,
        )


class Caller:
    """Calls every shaped tool through ``context.nested_tools`` and returns
    what it got as JSON."""

    definition = ToolDefinition("caller", "caller", INPUT)

    def __init__(self, names):
        self.names = names

    def invoke(self, request, context):
        seen = {}
        for name in self.names:
            result = context.nested_tools.execute(name, {"x": 1})
            value = result.structured_content
            seen[name] = {
                "error": result.is_error,
                "value": "absent"
                if value is NO_STRUCTURED_CONTENT
                # Too long for the caller's own text.
                else "whole"
                if value == LONG
                else value,
                "text": result.content,
            }
        return ToolExecutionResult(
            request.tool_request_id,
            json.dumps(seen, sort_keys=True),
            provider_correlation_id=request.provider_correlation_id,
        )


def definitions(root, called, *, nested=(), hooks=(), reports=None):
    database(root)
    ports = {name: Shaped(name) for name in SHAPES}
    if nested:
        ports["caller"] = Caller(nested)
    tool = define_tool_task(
        {
            name: ToolRegistration(port, f"fixture.{name}", "1", "unsafe")
            for name, port in ports.items()
        },
        workspace_root=root,
    )
    declared = (ports[called].definition,)
    registry = Registry()
    # Nested calls resolve among the agent's callable tools (DE24e1): the
    # registry declares the nested fixture tools, which run their
    # construction-time registrations.
    others = tuple(
        DurableTool(ports[name].definition) for name in nested if name != called
    )
    registry.install(Extension("coding", tools=(DurableTool(declared[0]), *others)))
    if hooks:
        registry.install(Extension("audit", hooks=(Hook("pi.tool", dict(hooks)),)))
    if reports is not None:
        listen(
            lambda error, extension: reports.append((str(error), extension)),
            ("extension_error",),
        )
    source = AgentSource(registry)
    generation = definition(root, CountedWire(root, (called,)), agent=source)
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    return generation, tool, snapshot


def run(session, root, called, **options):
    generation, tool, snapshot = definitions(root, called, **options)
    conversation, _, _ = admit(session, generation, snapshot)
    drain(session, [generation, tool])
    return conversation


def stored(session, conversation):
    """The stored outputs and outcomes of the conversation's tool results."""
    found = session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": conversation}), 100)
    ).items
    return [
        entry_tool_output(e.to_tree()["data"])[:2]
        for e in sorted(found, key=lambda e: e.id)
        if e.to_tree()["kind"] == "pi.tool-result"
    ]


@pytest.mark.parametrize(
    ("name", "kept", "report"),
    [
        ("free", False, None),
        ("free_value", False, "returned structuredOutput but declares no"),
        ("typed", True, None),
        ("typed_wrong", False, "does not match its schema: n: "),
        ("typed_missing", False, "returned no structuredOutput"),
        ("typed_error", False, None),
        ("typed_deep", False, "does not match its schema: root: nested too deeply"),
        ("typed_long", False, None),
    ],
)
def test_a_model_issued_call_only_loses_a_value_that_breaks_the_contract(
    session, tmp_path, monkeypatch, name, kept, report
):
    isolated(monkeypatch, tmp_path)
    reports = []
    conversation = run(session, tmp_path, name, reports=reports)
    ((output, outcome),) = stored(session, conversation)
    value = outcome.result.structured_content
    assert (value is not NO_STRUCTURED_CONTENT) is kept
    if kept:
        assert value == {"n": 1}
    # The model's view and the call's status do not change.
    (message,) = tool_results(session, conversation)
    assert message.content.value == SHAPES[name][3]
    assert message.is_error is SHAPES[name][2]
    if report is None:
        assert reports == []
    else:
        ((text, _extension),) = reports
        assert text.startswith(f"Tool {name} ") and report in text


def test_a_value_the_store_cannot_hold_does_not_fail_the_call(
    session, tmp_path, monkeypatch
):
    """The tool ran and said so: ``invalid_result`` would make the model
    repeat the action. Only the value is missing."""
    isolated(monkeypatch, tmp_path)
    conversation = run(session, tmp_path, "typed_big")
    ((_, outcome),) = stored(session, conversation)
    assert outcome.result.structured_content is NO_STRUCTURED_CONTENT
    (message,) = tool_results(session, conversation)
    assert message.content.value == "typed big" and message.is_error is False


def test_a_nested_call_maps_its_structured_output(session, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    reports = []
    conversation = run(
        session, tmp_path, "caller", nested=tuple(SHAPES), reports=reports
    )
    (message,) = tool_results(session, conversation)
    seen = json.loads(message.content.value)
    # Without a schema the value is the output text, also when the tool
    # returned one of its own (which breaks the contract).
    assert seen["free"] == {"error": False, "value": "free text", "text": "free text"}
    assert seen["free_value"]["error"] is True
    assert seen["free_value"]["value"] == "free value"
    assert "(invalid_structured_output)" in seen["free_value"]["text"]
    assert seen["typed"] == {"error": False, "value": {"n": 1}, "text": "typed"}
    for name in ("typed_wrong", "typed_missing", "typed_deep", "typed_big"):
        assert seen[name]["error"] is True and seen[name]["value"] == "absent"
        assert "(invalid_structured_output)" in seen[name]["text"]
    assert "does not match its schema: n: " in seen["typed_wrong"]["text"]
    assert "nested too deeply" in seen["typed_deep"]["text"]
    # A schema tool's error without a value carries its text as a diagnostic.
    assert seen["typed_error"]["error"] is True
    assert seen["typed_error"]["value"] == "absent"
    assert "[error (tool_error)] it broke" in seen["typed_error"]["text"]
    # A script gets a long value whole.
    assert seen["typed_long"] == {
        "error": False,
        "value": "whole",
        "text": "typed long",
    }
    # Nested calls report nothing to the host.
    assert reports == []


def test_text_an_after_tool_hook_returns_is_bounded(session, tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)

    def longer(call, result, api, context):
        text = "\n".join(f"line {n}" for n in range(3000))
        return AgentToolResultTransform(ProductContent(text))

    conversation = run(session, tmp_path, "free", hooks={"afterTool": longer}.items())
    ((output, outcome),) = stored(session, conversation)
    # The full text is the stored fact; the model sees its bounded tail.
    assert outcome.result.content.value.count("\n") == 2999
    assert output["version"] == 2
    (message,) = tool_results(session, conversation)
    assert "line 0\n" not in message.content.value
    assert "line 2999" in message.content.value
    assert "[tool output truncated]" in message.content.value


def test_a_harness_diagnostic_fits_the_reserve_left_after_earlier_ones():
    from pipy_harness.native.agent.messages import AgentToolCall
    from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor
    from pipy_harness.native.durable.tool_progress_values import (
        DIAGNOSTIC_CHARACTERS,
        Diagnostic,
        diagnostics,
    )
    from pipy_harness.native.durable.tool_structured import final

    # The tool's own diagnostics fill their budget, and the Harness already
    # used part of its reserve (a retained-output truncation notice).
    own = Diagnostic("info", "x" * (DIAGNOSTIC_CHARACTERS - 20), None).tree()
    notice = "Output truncated to its end: 9 lines, 99999 bytes dropped"
    reported = [own, Diagnostic("warning", notice, "truncated").tree()]
    diagnostics(reported, harness=True)
    # A long property path makes the diagnostic use all the room it gets.
    name = "n" * 300
    schema = {"type": "object", "properties": {name: {"type": "integer"}}}
    call = AgentToolCall("c1/1", "typed_wrong", ProductContent("{}"))
    result = replace(
        ToolExecutor({}).error_result(call, "typed wrong"),
        is_error=False,
        structured_content={name: "one"},
    )
    outcome = ToolExecutionOutcome(result, execution_seconds=0.0)
    checked, harness, _ = final("typed_wrong", schema, outcome, reported, nested=True)
    assert checked.result.is_error
    assert [row["code"] for row in harness] == ["invalid_structured_output"]
    # The whole list still fits the Harness's reserve.
    diagnostics([*reported, *harness], harness=True)
