"""DE45c-R3 (P20, U49): tool arguments coerced and refused as Pi does.

Pi 1.12.0 (pin ``145f6b3a``) validates a tool call's arguments with pi-ai's
``validateToolArguments`` (``packages/ai/src/utils/validation.ts``), which
the durable Harness's ``validate`` calls before and after ``beforeTool``:
pi-schema coerces them in three passes (optional nulls, TypeBox's
conversions, primitive coercion by type) and refuses them with one line per
failing keyword. A broken structured output is reported with pi-schema's
first error (``structuredOutputError``).

The expected values are captured from the pinned source by
``scripts/durable_reference/pi_schema_arguments_capture.mts`` over
``pi_schema_arguments_cases.py``
(``tests/fixtures/durable/pi-schema-arguments-v1.expected.json``). The
durable cases run real generations and tool tasks over Memory and SQLite;
the SQLite transcript is read again after a reopen.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from generation_support import admit
from test_tool_boundaries import run_idle
from test_tool_harness_results import block, is_sqlite, reread, stored
from test_tool_hooks import (
    ArgumentsWire,
    hooked,
    model,
    results,
    session_fixture,
    tool_hooks,
)
from tool_support import counts

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
from pipy_harness.native.durable.tool_structured import contract_error
from pipy_harness.native.tools.base import ToolArgumentError
from pipy_harness.native.tools.pi_schema import pi_tool_arguments

__all__ = ["session_fixture"]

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/pi-schema-arguments-v1.expected.json"
)
CAPTURE = json.loads(FIXTURE.read_text())
CASES = CAPTURE["cases"]
PIN = "145f6b3a1f9239e82e587ad60a17290227ae1b55"


def test_the_capture_names_the_pin_and_its_sources():
    assert CAPTURE["pin"] == PIN
    assert set(CAPTURE["sources"]) == {
        "packages/ai/src/utils/validation.ts",
        "packages/durable/src/harness/tool.ts",
        *(
            f"packages/schema/src/{name}"
            for name in (
                "coerce.ts",
                "compiler.ts",
                "explain.ts",
                "validator.ts",
                "checks.ts",
                "resolver.ts",
            )
        ),
    }
    names = [case["name"] for case in CASES]
    assert len(names) == len(set(names))
    # Every pinned harness-tools case and both kinds are captured.
    assert {"pinned: a number for a string is coerced"} <= set(names)
    assert {case["kind"] for case in CASES} == {"arguments", "structured"}


def _argument_cases():
    return [pytest.param(c, id=c["name"]) for c in CASES if c["kind"] == "arguments"]


def _structured_cases():
    return [pytest.param(c, id=c["name"]) for c in CASES if c["kind"] == "structured"]


@pytest.mark.parametrize("case", _argument_cases())
def test_arguments_are_coerced_and_refused_like_pi(case):
    original = json.loads(json.dumps(case["value"]))
    try:
        observed = {
            "ok": True,
            "value": pi_tool_arguments(
                tool_name=case["tool"], schema=case["schema"], arguments=case["value"]
            ),
        }
    except ToolArgumentError as error:
        observed = {"error": str(error)}
    assert observed == case["expected"]
    # The call's arguments are never changed in place.
    assert case["value"] == original


@pytest.mark.parametrize("case", _structured_cases())
def test_a_broken_structured_output_is_reported_like_pi(case):
    result = SimpleNamespace(structured_content=case["value"], is_error=False)
    error = contract_error(case["tool"], case["schema"], result)
    assert ({"ok": True} if error is None else {"error": error}) == case["expected"]


def test_a_lone_surrogate_is_escaped_in_the_received_arguments():
    """JavaScript's ``JSON.stringify`` escapes a lone surrogate (a model's
    ``"\\ud800"`` parses to one), so the message stays encodable."""
    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    with pytest.raises(ToolArgumentError) as raised:
        pi_tool_arguments(
            tool_name="echo", schema=schema, arguments={"text": ["\ud800"]}
        )
    assert str(raised.value).endswith('{\n  "text": [\n    "\\ud800"\n  ]\n}')
    str(raised.value).encode("utf-8")


def test_a_value_nested_too_deeply_is_refused_with_pis_heading():
    deep: object = "x"
    for _ in range(5000):
        deep = [deep]
    schema = {"type": "object", "properties": {"x": {"type": "integer"}}}
    with pytest.raises(ToolArgumentError) as raised:
        pi_tool_arguments(tool_name="deep", schema=schema, arguments={"x": deep})
    assert str(raised.value).startswith('Validation failed for tool "deep":\n')


def test_declared_properties_are_walked_in_object_keys_order():
    """Pi walks a schema's ``properties`` in ``Object.keys`` order: array
    index names first, ascending. The capture's schemas went through
    ``JSON.stringify`` and so are already in that order; here ``"10"`` is
    declared before ``"2"``."""
    (case,) = [c for c in CASES if c["name"] == "keys: index order"]
    schema = {
        "type": "object",
        "properties": {
            "b": {"type": "integer"},
            "10": {"type": "integer"},
            "2": {"type": "integer"},
        },
    }
    with pytest.raises(ToolArgumentError) as raised:
        pi_tool_arguments(tool_name="order", schema=schema, arguments=case["value"])
    assert {"error": str(raised.value)} == case["expected"]
    (case,) = [c for c in CASES if c["name"] == "structured: index order"]
    result = SimpleNamespace(structured_content=case["value"], is_error=False)
    assert {"error": contract_error("wrong", schema, result)} == case["expected"]


def test_no_structured_output_keeps_its_contract_rules():
    result = SimpleNamespace(structured_content=NO_STRUCTURED_CONTENT, is_error=False)
    assert contract_error("t", None, result) is None
    assert contract_error("t", {"type": "object"}, result) == (
        "Tool t returned no structuredOutput"
    )


# -- durable tool tasks -----------------------------------------------------------


def _calls(root):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT args FROM calls")]


def _run(session, root, arguments, *extensions, schema=None):
    generation, tool, snapshot = hooked(
        root, *extensions, wire=ArgumentsWire(root, arguments), schema=schema
    )
    conversation, _, task = admit(session, generation, snapshot)
    scheduler = run_idle(session, [generation, tool])
    rows = {r.id: r.to_tree() for r in scheduler.inspect()}
    return conversation, rows[task]


def test_a_model_call_runs_with_its_arguments_coerced(session, tmp_path):
    """Pi ``validate``: ``"3"`` for an integer runs as 3 (the fixture's
    ``prepare_arguments`` adds ``prepared``)."""
    conversation, record = _run(session, tmp_path, '{"x": "3"}')
    assert record["state"]["outcome"]["status"] == "completed", record
    assert _calls(tmp_path) == [{"prepared": True, "x": 3}]
    (entry,) = results(session, conversation)
    assert model(entry).is_error is False
    assert stored(entry).get("diagnostics", []) == []
    if is_sqlite(tmp_path):
        ((again, _),) = reread(session, tmp_path, conversation)
        assert again.content.value == model(entry).content.value


def test_the_tool_runs_with_the_arguments_its_call_committed(session, tmp_path):
    """Pi's ``run`` executes the arguments ``validate`` returned; nothing
    checks them again. ``3.0`` is an integer to pi-schema, so an integer
    array holding it runs as committed."""
    schema = {
        "type": "object",
        "properties": {
            "x": {"type": "array", "items": {"type": "integer"}},
            "prepared": {"type": "boolean"},
        },
    }
    conversation, record = _run(session, tmp_path, '{"x": [3.0]}', schema=schema)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert _calls(tmp_path) == [{"prepared": True, "x": [3.0]}]
    (entry,) = results(session, conversation)
    assert model(entry).is_error is False
    if is_sqlite(tmp_path):
        ((again, _),) = reread(session, tmp_path, conversation)
        assert again.is_error is False


def test_a_hooks_replacement_is_coerced_again(session, tmp_path):
    """Pi validates (and coerces) again after ``beforeTool``."""
    hooks = tool_hooks(beforeTool=lambda *_: {"arguments": {"x": "4", "prepared": "1"}})
    conversation, record = _run(session, tmp_path, '{"x": 1}', hooks)
    assert record["state"]["outcome"]["status"] == "completed", record
    assert _calls(tmp_path) == [{"prepared": True, "x": 4}]


def test_invalid_arguments_carry_pis_message(session, tmp_path):
    seen = []

    def observe(call, result, api, context):
        seen.append((call.code, call.message))

    conversation, record = _run(
        session, tmp_path, '{"x": "two", "y": null}', tool_hooks(afterTool=observe)
    )
    assert record["state"]["outcome"]["status"] == "completed", record
    message = (
        'Validation failed for tool "keyed":\n'
        "  - x: expected integer, got string\n"
        "  - y: unknown field\n"
        "\n"
        "Received arguments:\n"
        '{\n  "x": "two",\n  "y": null,\n  "prepared": true\n}'
    )
    (entry,) = results(session, conversation)
    assert model(entry).content.value == block("invalid_arguments", message)
    assert stored(entry)["diagnostics"] == [
        {"severity": "error", "message": message, "code": "invalid_arguments"}
    ]
    assert seen == [("invalid_arguments", message)]
    assert counts(tmp_path)["calls"] == 0
    if is_sqlite(tmp_path):
        ((again, output),) = reread(session, tmp_path, conversation)
        assert again.content.value == block("invalid_arguments", message)
        assert output["diagnostics"][0]["message"] == message
