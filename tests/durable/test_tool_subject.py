"""B36: what a nested call acted on (Pi 1.11 ``ToolRegistration.subject``).

Pi 1.12.0 (145f6b3a) ``harness/tool.ts`` (``listedSubject``) and
``harness-nested-subject.test.ts``: a nested call that reached its intent
keeps its tool's ``subject()`` of the recorded final arguments, code mode
keeps it in the call's row, and a bad one is dropped whole and reported.
"""

from __future__ import annotations

import json

import pytest
import test_tool_nested as nested_tools
from report_routes import listen
from test_durable_codemode_output import (  # noqa: F401 - fixtures
    needs_runtime,
    observed_fixture,
    run_once,
)
from test_durable_codemode_tool import Echo
from test_tool_boundaries import isolated
from test_tool_nested import (
    keyed_args,
    killed,
    refused,
    resumed,
    run,
    session_fixture,  # noqa: F401 - the ``session`` fixture
)
from tool_support import Keyed

from pipy_harness.native.durable import tool_execution
from pipy_harness.native.durable.tool_subject import MAX_SUBJECT_CHARS, ToolOutcome


@pytest.fixture(name="called")
def called_fixture(monkeypatch):
    """Runs a caller plan and keeps the nested results its tool received."""

    def plan(calls):
        results = []

        def make(nested):
            results[:] = calls(nested)
            return [r for r in results if type(r) is str or r.is_error in (True, False)]

        monkeypatch.setitem(nested_tools.PLANS, "subject", make)
        return results

    return plan


def declare(monkeypatch, subject):
    """Every ``Keyed`` port declares ``subject``."""
    monkeypatch.setattr(
        Keyed,
        "subject",
        lambda self, arguments, outcome: subject(arguments, outcome),
        raising=False,
    )


def test_a_nested_call_keeps_what_its_tool_says_of_its_final_arguments(
    session, tmp_path, monkeypatch, called
):
    """Called once per call, from the prepared arguments and with what the
    call came to; the key's stored result keeps it without asking again."""
    asked = []

    def subject(arguments, outcome):
        asked.append((dict(arguments), type(outcome)))
        arguments["x"] = 99  # its own copy
        return {"made": arguments["prepared"]}

    declare(monkeypatch, subject)
    results = called(
        lambda nested: [
            nested.execute("keyed", {"x": 2}, key="a"),
            nested.execute("keyed", {"x": 2}, key="a"),
            refused(lambda: nested.execute("later", {"x": 2}, key="a")),
        ]
    )
    run(session, tmp_path, "subject")
    assert [r.subject for r in results[:2]] == [{"made": True}] * 2
    assert asked == [({"x": 2, "prepared": True}, ToolOutcome)]
    assert keyed_args(tmp_path) == [("keyed", {"x": 2, "prepared": True})]


def test_a_failed_call_has_a_subject_and_no_outcome(
    session, tmp_path, monkeypatch, called
):
    seen = []

    def subject(arguments, outcome):
        seen.append(outcome)
        return {"x": arguments["x"]}

    def fail(self, request, context):
        raise RuntimeError("broken")

    declare(monkeypatch, subject)
    monkeypatch.setattr(Keyed, "invoke", fail)
    results = called(lambda nested: [nested.execute("keyed", {"x": 2})])
    run(session, tmp_path, "subject")
    (result,) = results
    assert result.is_error and result.subject == {"x": 2} and seen == [None]


def test_a_blocked_call_has_no_subject(session, tmp_path, monkeypatch, called):
    """Before its intent nothing ran; also resolved through an agent, whose
    unblocked call keeps its subject."""
    declare(monkeypatch, lambda arguments, outcome: {"x": arguments["x"]})

    def before(call, api, context):
        blocks = call.arguments.get("x") == 3
        return {"block": "no"} if "/" in call.id and blocks else None

    results = called(
        lambda nested: [
            nested.execute("keyed", {"x": 3}),
            nested.execute("keyed", {"x": 4}),
        ]
    )
    run(session, tmp_path, "subject", hooks={"beforeTool": before}.items())
    assert [(r.is_error, r.subject) for r in results] == [
        (True, None),
        (False, {"x": 4}),
    ]


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (lambda: 1 / 0, "failed: division by zero"),
        (lambda: ["no object"], "a subject is a JSON object"),
        (lambda: {"x": object()}, "failed"),
        (lambda: {"x": "y" * MAX_SUBJECT_CHARS}, "more than 1024: not kept"),
    ],
)
def test_a_bad_subject_is_dropped_and_reported(
    session, tmp_path, monkeypatch, called, value, text
):
    reports = []
    listen(lambda error, extension: reports.append(str(error)))
    declare(monkeypatch, lambda arguments, outcome: value())
    results = called(lambda nested: [nested.execute("keyed", {"x": 2})])
    run(session, tmp_path, "subject")
    (result,) = results
    assert not result.is_error and result.subject is None
    (report,) = reports
    assert report.startswith("Tool keyed's subject") and text in report


def test_an_interrupted_call_keeps_the_subject_of_its_recorded_intent(
    tmp_path, monkeypatch
):
    """The call never runs again; its caller gets the stored error with it."""
    isolated(monkeypatch, tmp_path)
    killed(tmp_path, "nested-intent", "first")
    stored = []
    real = tool_execution._store_nested

    async def store_nested(tx, current, saved, subject=None):
        stored.append(subject)
        return await real(tx, current, saved, subject)

    monkeypatch.setattr(tool_execution, "_store_nested", store_nested)
    declare(
        monkeypatch,
        lambda arguments, outcome: {"x": arguments["x"], "ran": outcome is not None},
    )
    resumed(tmp_path)
    assert stored == [{"x": 2, "ran": False}]


@needs_runtime
def test_a_scripts_call_rows_keep_the_subject_whole(tmp_path, monkeypatch, observed):
    isolated(monkeypatch, tmp_path)
    path = "p" * 900
    monkeypatch.setattr(
        Echo,
        "subject",
        lambda self, arguments, outcome: {"path": arguments["v"]},
        raising=False,
    )
    code = f'tools.echo({{"v": "{path}"}})\n'
    result = run_once("memory", tmp_path, code)
    assert not result.is_error, result.content.value
    (stored,) = observed.of("result")
    (row,) = stored["details"]["calls"]
    assert row["subject"] == {"path": path}
    assert len(json.dumps(row["args"])) < 900
