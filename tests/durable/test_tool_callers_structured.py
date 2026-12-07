"""DE24e2b: Pi 1.5 ``harness-callers``, ``harness-structured-output`` and
``tool-args-typebox`` against native registry tools.

The Pi capture in ``tests/fixtures/durable/tool-callers-structured.expected.json``
comes from ``scripts/durable_reference/cases/tool-callers-structured.mts``
(Pi durable 1.5.0, pin ``f9a26365``), which runs every scenario on
MemoryStorage and on Node SQLite and reads the SQLite transcript again after
a reopen. Native runs the same scenarios with executable registry tools
(``executable_tool``, no construction-time registration) on Memory and
SQLite, reads the SQLite transcript after a reopen, and maps a nested
result onto Pi's ``{isError, value, codes}``: ``value`` is the structured
content (``"absent"`` without one) and ``codes`` the diagnostic codes, which
native renders into the result text as ``[<severity> (<code>)]``.

Declared differences (``DIFFERENCES``) mask only the exact native value at
one path; each names its owner.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from generation_support import admit, definition, seed
from test_tool_adapters import drain, tool_results
from test_tool_boundaries import isolated
from tool_support import CountedWire, database

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import (
    AGENT_DOC,
    AgentChange,
    ListEdit,
    configure,
    resolve_agent,
)
from pipy_harness.native.durable.agent_settings import resolve_settings
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_output_values import OutputLimits
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/tool-callers-structured.expected.json"
)
EMPTY = {"type": "object", "properties": {}}
COUNT = {
    "type": "object",
    "properties": {"count": {"type": "number"}},
    "required": ["count"],
}
# TypeBox 1.x shapes as Pi's tool-args-typebox declares them.
TYPEBOX = {
    "~kind": "Object",
    "type": "object",
    "properties": {
        "path": {"~kind": "String", "type": "string"},
        "offset": {"~kind": "Integer", "type": "integer", "~optional": True},
        "tags": {
            "~kind": "Array",
            "type": "array",
            "items": {"~kind": "String", "type": "string"},
        },
    },
    "required": ["path", "tags"],
}
_CODE = re.compile(r"\[(?:error|warning|info)(?: \(([a-z_]+)\))?\]")


class Returning:
    """A tool returning a fixed result."""

    def __init__(
        self,
        name,
        text="",
        *,
        error=False,
        value=NO_STRUCTURED_CONTENT,
        schema=None,
        parameters=EMPTY,
        seen=None,
        mode="strict",
    ):
        self.text, self.error, self.value, self.seen = text, error, value, seen
        self.definition = ToolDefinition(
            name, name, parameters, output_schema=schema, schema_mode=mode
        )

    def invoke(self, request, context):
        if self.seen is not None:
            self.seen.append(dict(request.arguments))
        return ToolExecutionResult(
            request.tool_request_id,
            self.text,
            provider_correlation_id=request.provider_correlation_id,
            is_error=self.error,
            structured_content=self.value,
        )


def nested_view(result) -> dict[str, Any]:
    value = result.structured_content
    return {
        "isError": result.is_error,
        "value": "absent" if value is NO_STRUCTURED_CONTENT else value,
        "codes": [code or None for code in _CODE.findall(result.content)],
    }


class Probe:
    """Calls each ``(name, arguments)`` as a nested call (Pi's probe)."""

    def __init__(self, calls, received):
        self.calls, self.received = calls, received
        self.definition = ToolDefinition("probe", "probe", EMPTY)

    def invoke(self, request, context):
        for name, arguments in self.calls:
            result = context.nested_tools.execute(name, arguments)
            self.received.append([name, nested_view(result)])
        return ToolExecutionResult(
            request.tool_request_id,
            "",
            provider_correlation_id=request.provider_correlation_id,
        )


class ArgsWire(CountedWire):
    """``CountedWire`` whose tool calls carry ``arguments``."""

    def __init__(self, root, names, arguments):
        super().__init__(root, names)
        self.arguments = json.dumps(arguments)

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        for choice in response.body.get("choices", ()):
            for call in choice["message"].get("tool_calls", ()):
                call["function"]["arguments"] = self.arguments
        return response


def tool(port, callers=None, limits=None):
    return executable_tool(
        ToolRegistration(
            port, f"fixture.{port.definition.name}", "1", output_limits=limits
        ),
        callers=callers,
    )


def scenarios(seen):
    plain = lambda name, **kw: Returning(name, f"{name} ran", **kw)  # noqa: E731
    typed = lambda: Returning(  # noqa: E731
        "read", "read ran", parameters=TYPEBOX, seen=seen, mode="foreign"
    )
    return {
        "callers": {
            "tools": [
                (plain("script"), ("model",)),
                (plain("hidden"), ("tools",)),
                (plain("both"), None),
            ],
            "call": ("probe", {}),
            "probe": [("script", {}), ("hidden", {}), ("both", {})],
        },
        "enabled": {
            "tools": [(plain("read"), None), (plain("bash"), None)],
            "call": ("probe", {}),
            "probe": [("bash", {}), ("read", {})],
            "change": AgentChange(
                tools=ListEdit(remove=["bash"]), model_tools=["bash", "probe"]
            ),
        },
        "unoffered": {
            "tools": [(plain("read"), None), (plain("bash"), None)],
            "call": ("bash", {}),
            "change": AgentChange(model_tools=["read"]),
        },
        "nested": {
            "tools": [
                (Returning("one", "one"), None),
                (Returning("empty", ""), None),
                (
                    Returning("counter", "3 things", value={"count": 3}, schema=COUNT),
                    None,
                ),
                (Returning("wrong", value={"count": "three"}, schema=COUNT), None),
                (Returning("missing", schema=COUNT), None),
                (Returning("undeclared", value={"count": 3}), None),
                (Returning("bad", "bad", error=True), None),
                (Returning("fails", "nope", error=True, schema=COUNT), None),
                (
                    Returning(
                        "kept", "nope", error=True, value={"count": 0}, schema=COUNT
                    ),
                    None,
                ),
                (
                    Returning("long", "a\nb\nc"),
                    None,
                    OutputLimits(max_lines=1, retain="head"),
                ),
            ],
            "call": ("probe", {}),
            "probe": [
                (name, {})
                for name in (
                    "one",
                    "empty",
                    "counter",
                    "wrong",
                    "missing",
                    "undeclared",
                    "bad",
                    "fails",
                    "kept",
                    "long",
                    "absent",
                )
            ],
        },
        "modelCounter": {
            "tools": [
                (
                    Returning("counter", "3 things", value={"count": 3}, schema=COUNT),
                    None,
                )
            ],
            "call": ("counter", {}),
        },
        "modelWrong": {
            "tools": [
                (Returning("wrong", "w", value={"count": "three"}, schema=COUNT), None)
            ],
            "call": ("wrong", {}),
        },
        "modelFails": {
            "tools": [(Returning("fails", "nope", error=True, schema=COUNT), None)],
            "call": ("fails", {}),
        },
        "typebox": {
            "tools": [(typed(), None)],
            "call": ("read", {"path": "src/a.ts", "tags": ["x"]}),
        },
        "typeboxNested": {
            "tools": [(typed(), None)],
            "call": ("probe", {}),
            "probe": [
                ("read", {"path": "b", "offset": 2, "tags": []}),
                ("read", {"path": "c"}),
            ],
        },
    }


def run(kind, root, name, scenario):
    received: list[Any] = []
    reports: list[str] = []
    tools = [tool(*entry) for entry in scenario["tools"]]
    if "probe" in scenario:
        tools.append(tool(Probe(scenario["probe"], received)))
    registry: Registry[DurableTool] = Registry()
    for each in tools:
        registry.install(Extension(f"tool:{each.name}", tools=(each,)))
    source = AgentSource(
        registry, report=lambda error, extension: reports.append(str(error))
    )
    from pipy_harness.native.durable.tool_execution import define_tool_task

    task = define_tool_task({}, workspace_root=root)
    called, arguments = scenario["call"]
    generation = definition(root, ArgsWire(root, (called,), arguments), agent=source)
    declared = tuple(
        ToolDefinition(
            t.definition.name,
            t.definition.description,
            t.definition.input_schema,
            schema_mode=t.definition.schema_mode,
        )
        for t in tools
    )
    snapshot = snapshot_provider_request(
        replace(seed(root).request, available_tools=declared)
    )
    path = root / f"{name}.sqlite"
    session = Session(
        MemoryStorage()
        if kind == "memory"
        else open_sqlite_storage(str(path), mode="create")
    )
    try:
        conversation, _, _ = admit(session, generation, snapshot)
        change = scenario.get("change")
        if change is not None:
            session.commit(lambda tx: configure(tx, conversation, change))
        found = session.snapshot(AGENT_DOC, conversation_id=conversation)
        agent = resolve_agent(
            None if found is None else found.value.thaw(),
            registry.snapshot(),
            resolve_settings(None),
            lambda error, extension: None,
        )
        offered = [t.name for t in agent.tools]
        callable_ = [t.name for t in agent.callable]
        drain(session, [generation, task], source)
        live = transcript(session, conversation)
    finally:
        session.close(timeout=10)
    if kind == "sqlite":
        reopened = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            assert transcript(reopened, conversation) == live
        finally:
            reopened.close(timeout=10)
    return {
        "offered": offered,
        "callable": callable_,
        "received": received,
        "model": live,
        "reports": reports,
    }


def transcript(session, conversation):
    return [
        {"isError": message.is_error, "text": message.content.value}
        for message in tool_results(session, conversation)
    ]


def observe(kind, root):
    database(root)
    seen: list[Any] = []
    out = {
        name: run(kind, root, name, scenario)
        for name, scenario in scenarios(seen).items()
    }
    out["typeboxArguments"] = seen
    return out


# path: (Pi value, native value, owner). Each pair must match exactly.
_UNAVAILABLE = (
    "Harness results keep their text as the output: a nested caller "
    "sees no diagnostic code (DE24e2d)"
)
DIFFERENCES: dict[str, tuple[Any, Any, str]] = {
    "/callers/received/0/1/codes": (["tool_unavailable"], [], _UNAVAILABLE),
    "/enabled/received/0/1/codes": (["tool_unavailable"], [], _UNAVAILABLE),
    "/nested/received/10/1/codes": (["tool_unavailable"], [], _UNAVAILABLE),
    "/typeboxNested/received/1/1/codes": (["invalid_arguments"], [], _UNAVAILABLE),
    "/unoffered/model/0/text": (
        "<harness>\n[error] Tool bash is not available\n</harness>",
        "Tool bash is not available",
        "Harness results are not rendered as a <harness> diagnostic (DE24e2d)",
    ),
    "/modelWrong/reports/0": (
        "Tool wrong returned structuredOutput that does not match its schema: "
        "count: expected number, got string",
        "Tool wrong returned structuredOutput that does not match its schema: "
        "count: expected number",
        "pi-schema error wording (U49)",
    ),
    "/nested/received/9/1/value": (
        "a\n",
        "a",
        "head truncation keeps whole lines without the separator (DE24e2a)",
    ),
    "/nested/received/9/1/codes": (
        ["truncated"],
        [],
        "native's truncation notice has no diagnostic code (DE24e2a)",
    ),
}


def compare(expected, actual, path=""):
    """Paths where the two differ, with both values."""
    if path in DIFFERENCES:
        return {path: (expected, actual)}
    if isinstance(expected, dict) and isinstance(actual, dict):
        found = {}
        for key in sorted(set(expected) | set(actual)):
            found.update(
                compare(
                    expected.get(key, "<missing>"),
                    actual.get(key, "<missing>"),
                    f"{path}/{key}",
                )
            )
        return found
    if (
        isinstance(expected, list)
        and isinstance(actual, list)
        and len(expected) == len(actual)
    ):
        found = {}
        for index, (left, right) in enumerate(zip(expected, actual, strict=True)):
            found.update(compare(left, right, f"{path}/{index}"))
        return found
    return {} if expected == actual else {path: (expected, actual)}


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_native_registry_tools_match_pi_callers_and_structured_output(
    kind, tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    expected = json.loads(FIXTURE.read_text())
    observed = observe(kind, tmp_path)
    found = compare(expected, copy.deepcopy(observed))
    declared = {path: (pi, native) for path, (pi, native, _) in DIFFERENCES.items()}
    assert found == declared
