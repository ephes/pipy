"""B36: what a nested call acted on (Pi 1.11 ``ToolRegistration.subject``).

Pi 1.12.0 (145f6b3a) ``harness/tool.ts`` (``listedSubject``) and
``harness-nested-subject.test.ts``: a nested call that reached its intent
keeps its tool's ``subject()`` of the recorded final arguments, code mode
keeps it in the call's row, and a bad one is dropped whole and reported.
"""

from __future__ import annotations

import json
from dataclasses import replace
from threading import Thread

import pytest
import test_tool_nested as nested_tools
from generation_support import admit
from report_routes import listen
from test_de45c_abort_hooks import _marking
from test_durable_codemode_output import (  # noqa: F401 - fixtures
    needs_runtime,
    observed_fixture,
    run_once,
)
from test_durable_codemode_tool import Echo
from test_tool_boundaries import isolated
from test_tool_nested import (
    drain,
    keyed_args,
    killed,
    refused,
    resumed,
    run,
    session_fixture,  # noqa: F401 - the ``session`` fixture
)
from test_tool_nested_abandon import caller_row, nested_documents, result_of
from tool_support import Keyed

from pipy_harness.native.durable import tool_execution
from pipy_harness.native.durable.registry import Extension, Registry, WrapTool
from pipy_harness.native.durable.tool_execution import ToolRegistration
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


def test_a_call_aborted_after_its_receipt_keeps_its_subject(
    session, tmp_path, monkeypatch
):
    """The abort lands between the receipt and the settling commit: the
    settled receipt keeps the subject, with what the call came to."""
    asked = []
    mark = _marking(session, generation=False)

    def subject(arguments, outcome):
        asked.append(outcome is not None)
        if len(asked) == 1:
            thread = Thread(target=mark, args=("",))
            thread.start()
            thread.join()
        return {"x": arguments["x"]}

    declare(monkeypatch, subject)
    documents = nested_documents(session)
    generation, tool, snapshot = nested_tools.nested_definitions(tmp_path, "two")
    admit(session, generation, snapshot)
    rows = [r.to_tree() for r in drain(session, [generation, tool]).inspect()]
    ended = result_of(documents, caller_row(rows)["id"])
    assert asked == [True, True]
    assert ended.is_error is False and ended.subject["x"] in (1, 2)


def test_a_wrapper_may_add_a_subject(session, tmp_path, monkeypatch, called):
    """Only the wrapped registration declares one, as the call resolves it."""
    wrapped = Extension(
        "adds",
        wraps=(WrapTool("keyed", lambda tool: replace(tool, registration=declared)),),
    )
    declared = ToolRegistration(
        Keyed(tmp_path, "keyed"),
        "fixture.keyed",
        "1",
        "unsafe",
        subject=lambda arguments, outcome: {"x": arguments["x"]},
    )
    install = Registry.install

    def also(self, extension):
        install(self, extension)
        if extension.name == "coding":
            install(self, wrapped)

    monkeypatch.setattr(Registry, "install", also)
    results = called(lambda nested: [nested.execute("keyed", {"x": 4})])
    run(session, tmp_path, "subject", hooks=(("beforeTool", lambda *a: None),))
    assert [(r.is_error, r.subject) for r in results] == [(False, {"x": 4})]


def test_a_failed_agent_lookup_does_not_keep_a_call_from_settling(
    session, tmp_path, monkeypatch, called
):
    async def fails(source, runtime):
        raise RuntimeError("settings")

    declare(monkeypatch, lambda arguments, outcome: {"x": arguments["x"]})
    monkeypatch.setattr(tool_execution, "phase_agent", fails)
    results = called(lambda nested: [nested.execute("keyed", {"x": 2})])
    run(session, tmp_path, "subject")
    assert [(r.is_error, r.subject) for r in results] == [(False, None)]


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
