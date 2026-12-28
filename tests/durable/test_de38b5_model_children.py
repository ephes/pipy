"""DE38b5: the two paid ``models`` globals run as hidden children.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``asToolCall``, ``callTool``, ``modelSlot``, ``releaseModelSlot``,
``started``) and ``src/codemode/models.ts`` (``createModelTools``,
``MODEL_CALLS``, ``MAX_CONCURRENT_MODEL_CALLS``), and the cases of
``test/codemode-models.test.ts`` "classifies through an internal tool",
"resolves a model call that failed with its result", "rejects a bad
classifier context", "runs at most four model calls at once" and "does not
start a model call that waited for a slot after the script ended":

- ``models.classify(model, context)`` and ``models.generate_images(model,
  context)`` are, from the moment the run reports them, calls of the
  hidden tools ``pi_codemode__models_classify`` and
  ``pi_codemode__models_generate_images`` with the same call id, keyed
  ``c<id>``, arguments ``{"model", "context"}`` (a missing one ``None``,
  a model reduced to its provider and id), a row under the public name and
  usage charged under the hidden name when the child settles.
- At most four paid calls of one script run at once; the others wait in
  issue order, an ordinary tool and a catalog read do not; a waiter that
  gets its slot after the script ended admits nothing.
- The owner's nested children are dispatched side by side, so four
  admitted children make four provider calls at once.
- A script that ends after a call was handed over but before its admission
  commit admits no child and sends no request (script end, timeout, host
  abort, divergence); running children are ended with the script.

Memory and SQLite in process; reopened SQLite after a SIGKILL between a
child's admission and its settlement, and inside a slot wait. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b5).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from codemode_driver import JumpClock
from test_durable_codemode_models import (
    MARK,
    assert_unmarked,
    catalog_state,
    session_on_fixture,
    typed_catalog,
)
from test_durable_codemode_replay import backend_fixture, output_of
from test_durable_codemode_tool import (
    GITHUB,
    TESTS_DIR,
    Echo,
    codemode_result,
    needs_runtime,
    nested_keys,
    runtime_paths,
    tool_of,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call
from test_tool_boundaries import isolated

from pipy_harness.native.codemode import host as codemode_host
from pipy_harness.native.codemode.deterministic import HostCall
from pipy_harness.native.codemode.host_globals import CodemodeGlobal
from pipy_harness.native.durable import codemode_journal, tool_nested
from pipy_harness.native.durable.codemode_journal import CodemodeCall
from pipy_harness.native.durable.codemode_model_calls import classify_call
from pipy_harness.native.durable.codemode_model_tools import (
    CLASSIFY_TOOL,
    GENERATE_IMAGES_TOOL,
    IMPLEMENTATIONS,
    MAX_CONCURRENT_MODEL_CALLS,
    ModelCallTool,
    as_tool_call,
    model_registrations,
    model_tools,
)
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_TOOL_NAME,
    CodemodeToolOptions,
    DurableCodemodeTool,
    codemode_extension,
)
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_nested import DurableNestedCalls
from pipy_harness.native.model_operations import ModelOperations
from pipy_harness.native.tools.base import ToolRequest

__all__ = ["backend_fixture", "session_on_fixture"]

WAIT = 30
# Pi's ``USAGE`` and an image usage of its own, so each bucket shows.
USAGE = {
    "input": 10,
    "output": 2,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 12,
    "cost": {
        "input": 0.001,
        "output": 0.0002,
        "cacheRead": 0,
        "cacheWrite": 0,
        "total": 0.0012,
    },
}
IMAGE_USAGE = {
    "input": 3,
    "output": 1,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 4,
    "cost": {
        "input": 0.01,
        "output": 0.03,
        "cacheRead": 0,
        "cacheWrite": 0,
        "total": 0.04,
    },
}
PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
    "60e6kgAAAABJRU5ErkJggg=="
)


class Paid:
    """Fake classifier and image transports of ``acme``: every request is
    counted (in ``paid.runs`` too, for the SIGKILL runs) with its tag (the
    classifier state's ``i``, the image prompt); when ``gated`` it waits for
    its own release, :meth:`open` or the call's cancel."""

    def __init__(self, root: Path | None = None, *, gated: bool = False) -> None:
        self.root = root
        self.gated = gated
        self.cond = threading.Condition()
        self.started: list[str] = []
        self.cancelled: list[str] = []
        self.released: set[str] = set()
        self.opened = False
        self.in_flight = 0
        self.max_in_flight = 0
        self.models: list[Any] = []
        self.telemetry: list[Any] = []

    def release(self, *tags: str) -> None:
        with self.cond:
            self.released.update(tags)
            self.cond.notify_all()

    def open(self) -> None:
        with self.cond:
            self.opened = True
            self.cond.notify_all()

    def wait_for(self, predicate: Callable[[Paid], bool], what: str) -> None:
        with self.cond:
            assert self.cond.wait_for(lambda: predicate(self), WAIT), what

    def _run(self, tag: str, model: Any, options: Any) -> None:
        with self.cond:
            if self.root is not None:
                # Written before the start is seen: a SIGKILL watcher
                # never kills between the two.
                with open(self.root / "paid.runs", "a") as out:
                    out.write(tag + "\n")
            self.started.append(tag)
            self.models.append(model)
            self.telemetry.append(options.telemetry)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.cond.notify_all()
        try:
            with self.cond:
                while self.gated and not self.opened and tag not in self.released:
                    if options.cancel is not None and options.cancel.is_set():
                        self.cancelled.append(tag)
                        break
                    self.cond.wait(0.02)
        finally:
            with self.cond:
                self.in_flight -= 1
                self.cond.notify_all()

    def classify(self, model: Any, context: Any, options: Any) -> Any:
        state = context["state"]
        self._run(str(state.get("i")), model, options)
        if state.get("boom"):
            raise RuntimeError("provider down")
        head = {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
        }
        if state.get("fail"):
            return {
                **head,
                "answers": {},
                "stopReason": "error",
                "errorMessage": "quota exceeded",
                "timestamp": 0,
            }
        return {
            **head,
            "answers": {"good": {"value": True}},
            "usage": USAGE,
            "stopReason": "stop",
            "timestamp": 0,
        }

    def generate_images(self, model: Any, context: Any, options: Any) -> Any:
        self._run(context["input"][0]["text"], model, options)
        return {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "output": [{"type": "image", "data": PNG, "mimeType": "image/png"}],
            "usage": IMAGE_USAGE,
            "stopReason": "stop",
            "timestamp": 0,
        }


def paid_runs(root: Path) -> list[str]:
    path = root / "paid.runs"
    return path.read_text().splitlines() if path.exists() else []


def operations(paid: Paid) -> ModelOperations:
    return ModelOperations(
        lambda provider: provider == "acme",
        classifiers={"acme": paid},
        images={"acme": paid},
    )


def paid_registry(
    root: Path, paid: Paid, globals_: Sequence[CodemodeGlobal] = ()
) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    options = CodemodeToolOptions(
        namespaces=(GITHUB,),
        paths=runtime_paths(root),
        models=typed_catalog(catalog_state(root)),
        operations=operations(paid),
        globals=tuple(globals_),
    )
    value.install(codemode_extension(options))
    return value


def paid_host(
    session: Session,
    root: Path,
    code: str,
    paid: Paid,
    globals_: Sequence[CodemodeGlobal] = (),
) -> Host:
    return Host(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": code}), DONE],
        paid_registry(root, paid, globals_),
    )


def ledger(session: Session, cid: int) -> dict[str, Any]:
    found = session.snapshot(USAGE_DOC, conversation_id=cid)
    assert found is not None
    value: Any = found.value.thaw()
    return dict(value["tools"])


def rows_of(result: Any) -> list[dict[str, Any]]:
    return list(json.loads(json.dumps(result.details))["calls"])


def paid_children(session: Session) -> list[dict[str, Any]]:
    return sorted(
        (
            row
            for row in tool_rows(session)
            if row["input"].get("kind") == "nested"
            and row["input"]["call"]["name"] in (CLASSIFY_TOOL, GENERATE_IMAGES_TOOL)
        ),
        key=lambda row: row["id"],
    )


def times(usage: dict[str, Any], count: int) -> dict[str, Any]:
    return {
        key: (
            {k: pytest.approx(v * count) for k, v in value.items()}
            if key == "cost"
            else value * count
        )
        for key, value in usage.items()
    }


PRELUDE = """\
judge = models.get_model_of_type("classifier", "acme", "judge")
painter = models.get_model_of_type("image", "acme", "painter")

def ask(i, **state):
    state["i"] = i
    return {"state": state, "questions": {"good": {"type": "bool",
        "instructions": "?", "criteria": {"true": "y", "false": "n"}}}}

def paint(tag):
    return {"input": [{"type": "text", "text": tag}]}

def outcome(pending):
    try:
        return pending.result()["stopReason"]
    except ValueError as raised:
        return "raised: " + str(raised)
"""


# -- the rewrite and the registrations ------------------------------------------------


def test_a_paid_global_is_the_call_of_its_hidden_tool_with_the_same_id():
    """Pi ``asToolCall``: same id, ``{model, context}``, missing arguments
    ``None``; a model is reduced to provider and id (decision 6); other
    calls are unchanged."""
    model = {"provider": "acme", "id": "judge", "baseUrl": MARK, "headers": {"a": MARK}}
    assert as_tool_call(
        HostCall(7, "global", "models.classify", [model, {"s": 1}])
    ) == (
        HostCall(
            7,
            "tool",
            CLASSIFY_TOOL,
            {"model": {"provider": "acme", "id": "judge"}, "context": {"s": 1}},
        )
    )
    assert as_tool_call(HostCall(3, "global", "models.generate_images", [])) == (
        HostCall(3, "tool", GENERATE_IMAGES_TOOL, {"model": None, "context": None})
    )
    assert as_tool_call(HostCall(4, "global", "models.classify", [None])).args == {
        "model": None,
        "context": None,
    }
    # A model that does not name both keeps what the script gave, for the
    # child's own message.
    odd = {"provider": "acme", "id": 3}
    assert as_tool_call(HostCall(5, "global", "models.classify", [odd, 1])).args == {
        "model": odd,
        "context": 1,
    }
    for unchanged in (
        HostCall(1, "global", "models.get_models_of_type", ["chat"]),
        HostCall(2, "tool", "models.classify", {"model": None}),
    ):
        assert as_tool_call(unchanged) is unchanged


def test_the_hidden_tools_are_pis_internal_tools(tmp_path):
    """Pi ``createModelTools``: open parameters, any structured output,
    callable only by tools, the default ``unsafe`` replay policy, an
    internal name; declared only with a catalog and an operations port."""
    catalog = typed_catalog(catalog_state(tmp_path))
    port = operations(Paid())
    classify, images = model_registrations(catalog, port)
    for registration, tool in (
        (classify, CLASSIFY_TOOL),
        (images, GENERATE_IMAGES_TOOL),
    ):
        definition = registration.port.definition
        assert definition.name == tool and tool.startswith("pi_codemode__")
        assert definition.output_schema == {}
        assert definition.input_schema == {
            "type": "object",
            "properties": {"model": {}, "context": {}},
        }
        assert registration.replay == "unsafe"
        assert registration.implementation == IMPLEMENTATIONS[tool]
    assert classify.revision != images.revision
    assert [t.callers for t in model_tools(catalog, port)] == [("tools",), ("tools",)]
    names = [
        t.name
        for t in codemode_extension(
            CodemodeToolOptions(models=catalog, operations=port)
        ).tools
    ]
    assert names == [CODEMODE_TOOL_NAME, CLASSIFY_TOOL, GENERATE_IMAGES_TOOL]
    for options in (
        CodemodeToolOptions(models=catalog),
        CodemodeToolOptions(operations=port),
    ):
        assert [t.name for t in codemode_extension(options).tools] == [
            CODEMODE_TOOL_NAME
        ]
        assert "models.classify" not in [
            d.name for d in DurableCodemodeTool(options).declared
        ]
    declared = DurableCodemodeTool(CodemodeToolOptions(models=catalog, operations=port))
    assert [(d.name, d.spread) for d in declared.declared] == [
        ("api", True),
        ("models.get_models_of_type", True),
        ("models.get_available_of_type", True),
        ("models.get_model_of_type", True),
        ("models.classify", True),
        ("models.generate_images", True),
    ]


def test_a_child_passes_its_cancel_and_its_own_span(tmp_path):
    """Pi's ``execute`` passes ``context.telemetry`` and the signal: the
    child's cancel event and the telemetry of the invocation running it."""
    paid = Paid()
    tool = ModelCallTool(
        CLASSIFY_TOOL,
        classify_call,
        typed_catalog(catalog_state(tmp_path)),
        operations(paid),
    )
    span = object()
    invocation = type("Invocation", (), {"telemetry": span})()
    runtime = type("Runtime", (), {"_invocation": invocation})()
    cancel = threading.Event()
    context = type(
        "Context",
        (),
        {"cancel_event": cancel, "api": type("Api", (), {"runtime": runtime})()},
    )()
    request = ToolRequest(
        "pipy-tool-r1",
        CLASSIFY_TOOL,
        {
            "model": {"provider": "acme", "id": "judge"},
            "context": {
                "state": {"i": 1},
                "questions": {
                    "good": {
                        "type": "bool",
                        "instructions": "?",
                        "criteria": {"true": "y", "false": "n"},
                    }
                },
            },
        },
        "corr",
    )
    result = tool.invoke(request, context)
    assert not result.is_error and result.provider_correlation_id == "corr"
    assert paid.telemetry == [span]
    assert result.structured_content["answers"] == {"good": {"value": True}}


# -- Pi's cases through the guest ------------------------------------------------------

HIDDEN = (
    PRELUDE
    + """
forged = dict(judge, baseUrl="https://PLANTED-SECRET.example",
              headers={"authorization": "PLANTED-SECRET-forged"})
result = models.classify(forged, ask(1))
found = len(search_tools("classify generate images models"))
described = describe_tool("pi_codemode__models_classify") is not None
listed = [name for name in dir(tools) if "models" in name]
in_all = [t["name"] for t in ALL_TOOLS if "models" in t["name"]]
try:
    models.classify()
    bare = "no error"
except ValueError as raised:
    bare = str(raised)
failed = models.classify(judge, ask(2, fail=True))
try:
    models.classify(judge, {"prompt": "x"})
    bad = "no error"
except ValueError as raised:
    bad = str(raised)
text([result["stopReason"], result["answers"]["good"]["value"], listed, in_all,
      found, described, bare, [failed["stopReason"], failed["errorMessage"]], bad])
"""
)


@needs_runtime
def test_pis_hidden_classify_cases(session_on, tmp_path, monkeypatch):
    """Pi's "classifies through an internal tool", "resolves a model call
    that failed with its result" and "rejects a bad classifier context":
    hidden from ``tools``, ``ALL_TOOLS``, search and describe; one request
    per valid call; the rows under the public name; the cost once under the
    hidden tool; the child's input holds the model's provider and id only."""
    paid = Paid()
    host = paid_host(session_on, tmp_path, HIDDEN, paid)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session_on, cid)
    assert not result.is_error, result.content.value
    out = json.loads(output_of(result))
    assert out[:6] == ["stop", True, [], [], 0, False]
    assert out[6].startswith(
        "models.classify() expects a classifier model as its first argument, got None."
    )
    assert out[7] == ["error", "quota exceeded"]
    assert "context.state must be an object" in out[8] and "Expected context:" in out[8]
    # The bare and the bad call sent nothing; the forged model reached the
    # provider as the trusted row.
    assert paid.started == ["1", "2"]
    assert paid.models[0].base_url == "https://PLANTED-SECRET-cu@judge.example"
    rows = rows_of(result)
    assert [(r["name"], r["status"]) for r in rows] == [
        ("models.classify", "ok"),
        ("models.classify", "error"),
        ("models.classify", "error"),
        ("models.classify", "error"),
    ]
    tools_ledger = ledger(session_on, cid)
    assert set(tools_ledger) == {CLASSIFY_TOOL}
    assert tools_ledger[CLASSIFY_TOOL]["cost"]["total"] == pytest.approx(0.0012)
    assert tools_ledger[CLASSIFY_TOOL]["totalTokens"] == 12
    children = paid_children(session_on)
    # Admitted side by side: the task ids follow the admission commits.
    assert sorted(c["input"]["key"] for c in children) == ["c3", "c6", "c7", "c8"]
    by_key = {c["input"]["key"]: c["input"]["call"]["arguments"] for c in children}
    assert by_key["c3"]["model"] == {"provider": "acme", "id": "judge"}
    assert by_key["c3"]["context"]["state"] == {"i": 1}
    assert by_key["c6"] == {"model": None, "context": None}
    assert_unmarked([c["input"] for c in children], rows)


EIGHT = (
    PRELUDE
    + """
pending = []
for i in range(8):
    if i % 3 == 2:
        pending.append(models.generate_images.submit(painter, paint(str(i))))
    else:
        pending.append(models.classify.submit(judge, ask(i, boom=(i == 4))))
catalog = [m["id"] for m in models.get_models_of_type("image")]
echoed = tools.echo({"v": 1})
text([catalog, echoed, [outcome(p) for p in pending]])
"""
)
# Calls 1 and 2 are the lookups, 3 to 10 the paid calls, 11 the catalog
# read, 12 the echo.
CATALOG_ID, ECHO_ID = 11, 12


@needs_runtime
def test_eight_paid_calls_run_four_at_a_time(session_on, tmp_path, monkeypatch):
    """Pi's "runs at most four model calls at once", gated on events: four
    requests at once and eight in all; the catalog read and an ordinary
    tool answer while every slot is taken; no fifth child is admitted then;
    waiters start in issue order whichever call frees a slot; a provider
    exception frees its slot; two children settling together are each
    charged once and the buckets add up."""
    delivered: list[int] = []
    seen = threading.Condition()

    def observe(event: str, value: Any) -> None:
        if event == "delivered":
            with seen:
                delivered.append(value[1])
                seen.notify_all()

    monkeypatch.setattr(codemode_journal, "_observe", observe)
    paid = Paid(gated=True)
    host = paid_host(session_on, tmp_path, EIGHT, paid)
    cid = host.create()
    checks: dict[str, Any] = {}
    failures: list[BaseException] = []

    def control() -> None:
        try:
            paid.wait_for(lambda p: p.in_flight == 4, "four requests at once")
            with seen:
                assert seen.wait_for(
                    lambda: {CATALOG_ID, ECHO_ID} <= set(delivered), WAIT
                ), "the read and the echo while four slots are taken"
            checks["keys"] = nested_keys(session_on)
            checks["first"] = sorted(paid.started)
            paid.release("2")
            paid.wait_for(lambda p: len(p.started) == 5, "a waiter starts")
            paid.release("0")
            paid.wait_for(lambda p: len(p.started) == 6, "the next waiter starts")
            # Two children settle at the same time.
            paid.release("1", "3")
            paid.wait_for(lambda p: len(p.started) == 8, "the last waiters start")
            checks["at_most"] = paid.max_in_flight
            paid.open()
        except BaseException as error:  # noqa: BLE001 - reported by the test
            failures.append(error)
            paid.open()

    controller = threading.Thread(target=control)
    controller.start()
    host.submit(cid)
    controller.join(WAIT)
    assert not failures, failures
    result = codemode_result(session_on, cid)
    assert not result.is_error, result.content.value
    body, noted = output_of(result).split("\n", 1)
    catalog, echoed, outcomes = json.loads(body)
    assert catalog == ["painter", "brush"] and echoed == "echo 1"
    # The two generated images were never shown (DE38b6).
    assert noted.startswith("Note: models.generateImages() returned 2 images ")
    assert outcomes == ["stop"] * 4 + ["error"] + ["stop"] * 3
    assert checks["first"] == ["0", "1", "2", "3"]
    assert checks["keys"] == ["c12", "c3", "c4", "c5", "c6"]
    # The two waiters freed together are admitted in order (see
    # ``test_waiters_are_admitted_in_their_slot_order``); their requests
    # then start together, in either order.
    assert paid.started[4:6] == ["4", "5"]
    assert sorted(paid.started[6:]) == ["6", "7"]
    assert paid.max_in_flight == MAX_CONCURRENT_MODEL_CALLS == checks["at_most"]
    assert len(paid_children(session_on)) == 8
    rows = rows_of(result)
    assert [(r["id"], r["name"], r["status"]) for r in rows] == [
        (
            3 + i,
            "models.generate_images" if i % 3 == 2 else "models.classify",
            "error" if i == 4 else "ok",
        )
        for i in range(8)
    ] + [(ECHO_ID, "echo", "ok")]
    tools_ledger = ledger(session_on, cid)
    assert set(tools_ledger) == {CLASSIFY_TOOL, GENERATE_IMAGES_TOOL}
    assert tools_ledger[CLASSIFY_TOOL] == times(USAGE, 5)
    assert tools_ledger[GENERATE_IMAGES_TOOL] == times(IMAGE_USAGE, 2)


INDEPENDENT = (
    PRELUDE
    + """
pending = [models.classify.submit(judge, ask(i)) for i in range(4)]
text([outcome(p) for p in pending])
"""
)


@needs_runtime
def test_each_script_has_its_own_four_slots(session_on, tmp_path):
    """Two scripts one after the other: each runs its four calls at once,
    so no slot of the first is left taken."""
    paid = Paid(gated=True)
    host = Host(
        session_on,
        tmp_path,
        [
            call(CODEMODE_TOOL_NAME, {"code": INDEPENDENT}, "s1"),
            call(CODEMODE_TOOL_NAME, {"code": INDEPENDENT}, "s2"),
            DONE,
        ],
        paid_registry(tmp_path, paid),
    )
    cid = host.create()
    peaks: list[int] = []

    def control() -> None:
        for _round in range(2):
            paid.wait_for(lambda p: p.in_flight == 4, "four at once")
            peaks.append(paid.in_flight)
            with paid.cond:
                paid.released.update(str(i) for i in range(4))
                paid.cond.notify_all()
            paid.wait_for(lambda p: p.in_flight == 0, "all done")
            with paid.cond:
                paid.released.clear()

    controller = threading.Thread(target=control)
    controller.start()
    host.submit(cid)
    controller.join(WAIT)
    assert peaks == [4, 4]
    assert len(paid.started) == 8


SIX = (
    PRELUDE
    + """
pending = [models.classify.submit(judge, ask(i)) for i in range(6)]
text([outcome(p) for p in pending])
"""
)


@needs_runtime
def test_waiters_are_admitted_in_their_slot_order(session_on, tmp_path, monkeypatch):
    """Two slots freed together: the first waiter is admitted first even
    when its handoff thread is slower (review round 1), so the issue order
    holds up to the admission commit; the children still run together."""
    admissions: list[int] = []
    monkeypatch.setattr(
        codemode_journal,
        "_observe",
        lambda event, value: admissions.append(value) if event == "admission" else None,
    )
    real = DurableNestedCalls.execute

    def execute(self: DurableNestedCalls, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("key") == "c7":
            time.sleep(0.3)  # the first waiter's thread reaches its handoff late
        return real(self, *args, **kwargs)

    monkeypatch.setattr(DurableNestedCalls, "execute", execute)
    paid = Paid(gated=True)

    def control() -> None:
        paid.wait_for(lambda p: p.in_flight == 4, "four at once")
        paid.release("0", "1")
        paid.wait_for(lambda p: len(p.started) == 6, "the waiters run")
        paid.open()

    controller = threading.Thread(target=control)
    controller.start()
    host = paid_host(session_on, tmp_path, SIX, paid)
    cid = host.create()
    host.submit(cid)
    controller.join(WAIT)
    result = codemode_result(session_on, cid)
    assert json.loads(output_of(result)) == ["stop"] * 6
    assert admissions == [3, 4, 5, 6, 7, 8]
    assert sorted(paid.started) == ["0", "1", "2", "3", "4", "5"]


WAITERS = (
    PRELUDE
    + """
for i in range(6):
    models.classify.submit(judge, ask(i))
models.get_models_of_type("image")
hold()
text("x" * 60000)
"""
)


@needs_runtime
def test_a_waiter_released_while_the_output_spills_starts_nothing(
    session_on, tmp_path, monkeypatch
):
    """Pi's "does not start a model call that waited for a slot after the
    script ended": six calls, a journaled read after them, a slow spill of
    the long output; the four running calls end while the output is
    written and free their slots, which the two waiters do not take."""
    paid = Paid(gated=True)
    spilled: list[str] = []
    real = codemode_journal.output_files

    def slow(env: Any, commit: Any, cancel: Any = None) -> Any:
        write = real(env, commit, cancel)

        def first(name: str, data: Any) -> Any:
            if not spilled:
                spilled.append(name)
                paid.open()
                paid.wait_for(lambda p: p.in_flight == 0, "the running calls end")
                time.sleep(0.2)
            return write(name, data)

        return first

    monkeypatch.setattr(codemode_journal, "output_files", slow)
    # Pi's journaled read orders the script after the first launches; here
    # ``hold()`` also waits until their four requests run, since a call
    # whose admission commit comes after the script's end admits nothing.
    ending = Ending(session_on, "end", lambda: paid.in_flight == 4)
    host = paid_host(session_on, tmp_path, WAITERS, paid, (ending.global_,))
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session_on, cid)
    assert spilled, result.content.value
    assert sorted(paid.started) == ["0", "1", "2", "3"]
    assert sorted(c["input"]["key"] for c in paid_children(session_on)) == [
        "c3",
        "c4",
        "c5",
        "c6",
    ]
    rows = {r["id"]: r for r in rows_of(result)}
    assert rows[7]["status"] == rows[8]["status"] == "cancelled"
    assert all(r["state"]["status"] == "terminal" for r in tool_rows(session_on))


# -- the end of a script and its children ---------------------------------------------

ENDS = ("end", "timeout", "abort", "divergence")


class Ending:
    """Ends a script one of :data:`ENDS` ways from inside ``hold()``, a
    declared global: ``end`` returns so the script finishes, ``timeout``
    lets the script's deadline pass, ``abort`` marks the codemode call
    aborted, ``divergence`` makes the attempt diverge."""

    def __init__(self, session: Session, how: str, ready: Callable[[], bool]) -> None:
        self.session, self.how, self.ready = session, how, ready
        self.attempts: list[CodemodeCall] = []
        self.clock = JumpClock()
        self.global_ = CodemodeGlobal("hold", self.hold)

    def hold(self, _args: Any, call_: Any) -> Any:
        deadline = time.monotonic() + WAIT
        while not self.ready():
            assert time.monotonic() < deadline, "hold was never ready"
            time.sleep(0.01)
        if self.how == "end":
            return None
        if self.how == "timeout":
            self.clock.advance(60)
        if self.how == "abort":
            (caller,) = [
                r for r in tool_rows(self.session) if r["input"].get("kind") != "nested"
            ]
            self.session.commit(
                lambda tx: tx.set_task({**caller, "abortRequested": True})
            )
        if self.how == "divergence":
            attempt = self.attempts[-1]
            assert attempt._loop is not None
            attempt._loop.call_soon_threadsafe(attempt._diverge, "a test divergence")
        call_.cancel.wait(WAIT)
        return None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = CodemodeCall.execute

        async def execute(attempt: CodemodeCall, *args: Any, **kwargs: Any) -> Any:
            self.attempts.append(attempt)
            return await real(attempt, *args, **kwargs)

        monkeypatch.setattr(CodemodeCall, "execute", execute)
        monkeypatch.setattr(codemode_host, "time", self.clock)

    def code(self, body: str) -> str:
        if self.how == "timeout":
            return '// @options: {"timeout_ms": 60000}\n' + body
        return body


def finish(host: Host, cid: int, how: str) -> None:
    """Run the turn; for an abort, until every tool task ended (the
    aborted call's turn is not waited for, as in the DE36 closing tests)."""
    if how != "abort":
        host.submit(cid)
        return
    from test_durable_codemode_closing import start_generation

    start_generation(host, cid)
    deadline = time.monotonic() + WAIT
    while True:
        rows = tool_rows(host.session)
        caller = [r for r in rows if r["input"].get("kind") != "nested"]
        if (
            caller
            and caller[0]["abortRequested"]
            and all(r["state"]["status"] == "terminal" for r in rows)
        ):
            return
        assert time.monotonic() < deadline, rows
        time.sleep(0.02)


HANDED_OVER = (
    PRELUDE
    + """
pending = models.classify.submit(judge, ask(0))
hold()
text("ended")
"""
)


@needs_runtime
@pytest.mark.parametrize("stage", ["before", "after"])
@pytest.mark.parametrize("how", ENDS)
def test_a_script_ending_before_the_admission_commit_admits_no_child(
    session_on, tmp_path, monkeypatch, how, stage
):
    """The worker passed the handoff (the call is scheduled) and the
    script ends before the admission's commit: the commit admits nothing,
    so there is no child and no request. Ending while the commit is
    written (``after``: once it landed, before the child is started) the
    child is admitted but never started, and the closing commit ends it:
    no request either (review round 1)."""
    stopped = threading.Event()
    reached = threading.Event()
    real_stop = DurableNestedCalls.stop

    def stop(self: DurableNestedCalls, event: threading.Event) -> None:
        real_stop(self, event)
        stopped.set()

    async def seam(seam_stage: str, call_id: str) -> None:
        if seam_stage != stage or not call_id.endswith("/c3"):
            return
        reached.set()
        deadline = time.monotonic() + WAIT
        while not stopped.is_set():
            assert time.monotonic() < deadline, "the script never ended"
            await asyncio.sleep(0.01)

    monkeypatch.setattr(DurableNestedCalls, "stop", stop)
    monkeypatch.setattr(tool_nested, "_admission_seam", seam)
    if stage == "after":
        # The handoff's own poll of the stop would cancel the call within
        # its interval; slowed, only the check before the start is left.
        monkeypatch.setattr(tool_nested, "_SIGNAL_POLL_SECONDS", 5.0)
    ending = Ending(session_on, how, reached.is_set)
    ending.install(monkeypatch)
    paid = Paid()
    host = paid_host(
        session_on, tmp_path, ending.code(HANDED_OVER), paid, (ending.global_,)
    )
    cid = host.create()
    finish(host, cid, how)
    assert reached.is_set() and stopped.is_set()
    assert paid.started == []
    if stage == "before":
        assert "c3" not in nested_keys(session_on)
        assert paid_children(session_on) == []
    else:
        (child,) = paid_children(session_on)
        assert child["state"]["outcome"]["status"] == "aborted", child["state"]
    assert all(r["state"]["status"] == "terminal" for r in tool_rows(session_on))


RUNNING = (
    PRELUDE
    + """
pending = [models.classify.submit(judge, ask(i)) for i in range(2)]
hold()
text("ended")
"""
)


@needs_runtime
@pytest.mark.parametrize("how", ENDS)
def test_running_children_end_with_the_script(session_on, tmp_path, monkeypatch, how):
    """Two children are running when the script ends: their providers see
    the cancel, both children end, nothing keeps running and no further
    child is admitted."""
    paid = Paid(gated=True)
    ending = Ending(session_on, how, lambda: paid.in_flight == 2)
    ending.install(monkeypatch)
    host = paid_host(
        session_on, tmp_path, ending.code(RUNNING), paid, (ending.global_,)
    )
    cid = host.create()
    finish(host, cid, how)
    deadline = time.monotonic() + WAIT
    while not all(r["state"]["status"] == "terminal" for r in tool_rows(session_on)):
        assert time.monotonic() < deadline, tool_rows(session_on)
        time.sleep(0.02)
    assert sorted(paid.started) == ["0", "1"]
    assert sorted(paid.cancelled) == ["0", "1"]
    children = paid_children(session_on)
    assert sorted(c["input"]["key"] for c in children) == ["c3", "c4"]
    assert all(
        c["state"]["outcome"]["status"] in ("aborted", "completed") for c in children
    )


FOUR_RUNNING = (
    PRELUDE
    + """
pending = [models.classify.submit(judge, ask(i)) for i in range(4)]
hold()
text("ended")
"""
)


@needs_runtime
def test_four_blocked_children_leave_the_session_its_commits(
    session_on, tmp_path, monkeypatch
):
    """On a one-CPU host the loop's default executor has five threads: the
    codemode call and four providers that wait for their cancel would take
    all of them if tools ran there, and the closing commit, which the
    session runs on that executor, could never publish the cancel. Tools
    run on threads of their own (review round 2), so the script's end
    still reaches all four."""
    # The default executor sizes itself by ``os.process_cpu_count`` from
    # Python 3.13 on and by ``os.cpu_count`` before (review round 3).
    monkeypatch.setattr(os, "cpu_count", lambda: 1)
    if hasattr(os, "process_cpu_count"):
        monkeypatch.setattr(os, "process_cpu_count", lambda: 1)
    paid = Paid(gated=True)
    ending = Ending(session_on, "end", lambda: paid.in_flight == 4)
    ending.install(monkeypatch)
    host = paid_host(
        session_on, tmp_path, ending.code(FOUR_RUNNING), paid, (ending.global_,)
    )
    cid = host.create()
    finish(host, cid, "end")
    deadline = time.monotonic() + WAIT
    while not all(r["state"]["status"] == "terminal" for r in tool_rows(session_on)):
        assert time.monotonic() < deadline, tool_rows(session_on)
        time.sleep(0.02)
    assert sorted(paid.cancelled) == ["0", "1", "2", "3"]


# -- SIGKILL between admission and settlement, and inside a slot wait (SQLite) --------

ADMITTED = (
    PRELUDE
    + """
text(models.classify(judge, ask(0))["stopReason"])
"""
)
SLOT_WAIT = (
    PRELUDE
    + """
pending = [models.classify.submit(judge, ask(i)) for i in range(5)]
text([outcome(p) for p in pending])
"""
)
SCRIPTS = {"admitted": ADMITTED, "waiting": SLOT_WAIT}


def die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")


def child_main(root: Path, cut: str) -> None:
    """The host process a test kills: ``admitted`` right after the paid
    child's admission commit, before it runs; ``waiting`` once four
    requests run and the fifth call waits for a slot."""
    paid = Paid(root, gated=True)
    attempts: list[CodemodeCall] = []
    if cut == "admitted":

        async def seam(stage: str, _call_id: str) -> None:
            if stage == "after":
                die()

        tool_nested._admission_seam = seam
    else:
        real = CodemodeCall.execute

        async def execute(attempt: CodemodeCall, *args: Any, **kwargs: Any) -> Any:
            attempts.append(attempt)
            return await real(attempt, *args, **kwargs)

        CodemodeCall.execute = execute  # type: ignore[method-assign,assignment]

        def watch() -> None:
            while True:
                if (
                    len(paid.started) == 4
                    and attempts
                    and len(attempts[-1]._model_waiters) == 1
                ):
                    die()
                time.sleep(0.01)

        threading.Thread(target=watch, daemon=True).start()
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
    host = paid_host(session, root, SCRIPTS[cut], paid)
    host.submit(host.create())
    raise AssertionError("the cut was not reached")


CHILD = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
from test_de38b5_model_children import child_main
child_main(Path(sys.argv[2]), sys.argv[3])
"""


def killed(root: Path, cut: str) -> None:
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), str(root), cut],
        timeout=120,
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def resumed(root: Path, cut: str) -> tuple[Any, dict[str, Any], list[Any]]:
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        host = paid_host(session, root, SCRIPTS[cut], Paid(root))
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 60))
        tree: dict[str, Any] = record.to_tree()
        assert tree["state"]["outcome"]["status"] == "completed", tree
        cid = tree["conversationId"]
        return (
            codemode_result(session, cid),
            ledger(session, cid),
            paid_children(session),
        )
    finally:
        session.close(timeout=10)


@needs_runtime
def test_a_sigkill_between_admission_and_settlement_runs_the_child_once(
    tmp_path, monkeypatch
):
    """Killed right after the child's admission commit: the reopened run
    reattaches to the admitted key, the child runs once, one request, one
    charge."""
    isolated(monkeypatch, tmp_path)
    killed(tmp_path, "admitted")
    assert paid_runs(tmp_path) == []
    result, tools_ledger, children = resumed(tmp_path, "admitted")
    assert not result.is_error, result.content.value
    assert output_of(result) == "stop"
    assert paid_runs(tmp_path) == ["0"]
    assert [c["input"]["key"] for c in children] == ["c3"]
    assert tools_ledger == {CLASSIFY_TOOL: USAGE}


@needs_runtime
def test_a_sigkill_inside_a_slot_wait_sends_only_the_waiter_again(
    tmp_path, monkeypatch
):
    """Killed while four requests run and the fifth call waits for a slot:
    the four interrupted children are not sent again, the waiter, never
    admitted, is admitted and sent once after the reopen; only it is
    charged."""
    isolated(monkeypatch, tmp_path)
    killed(tmp_path, "waiting")
    assert sorted(paid_runs(tmp_path)) == ["0", "1", "2", "3"]
    result, tools_ledger, children = resumed(tmp_path, "waiting")
    assert not result.is_error, result.content.value
    outcomes = json.loads(output_of(result))
    assert outcomes[4] == "stop"
    assert all(item.startswith("raised: ") for item in outcomes[:4]), outcomes
    assert sorted(paid_runs(tmp_path)) == ["0", "1", "2", "3", "4"]
    # Admitted side by side: the task ids follow the admission commits.
    assert sorted(c["input"]["key"] for c in children) == ["c3", "c4", "c5", "c6", "c7"]
    assert tools_ledger == {CLASSIFY_TOOL: USAGE}
