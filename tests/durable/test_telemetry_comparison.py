"""DE39f, phase ``telemetry-v1``: native against Pi's pinned capture.

Every case of Pi durable 1.5.0's ``harness-telemetry``,
``harness-telemetry-options`` and ``harness-reports`` test files that native
has a scenario for (``telemetry_comparison_native.py``) runs on Memory and
SQLite; its normalized traces, measurements and reports
(``scripts/durable_reference/telemetry_values.py``) must differ from Pi's
capture (``telemetry-v1.expected.json``, which
``scripts/durable_telemetry_comparison.py`` reproduces from Pi) by exactly
the case's declared difference (``telemetry-v1.declared.json``): both
sides' values, pinned, each explained by a named difference. Equal cases
declare nothing.
"""

from __future__ import annotations

import json
import runpy
from pathlib import Path
from typing import Any

import pytest
from telemetry_comparison_native import SCENARIOS

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/durable"
V = runpy.run_path(str(ROOT / "scripts/durable_reference/telemetry_values.py"))
EXPECTED = json.loads((FIXTURES / "telemetry-v1.expected.json").read_text())["cases"]
DECLARED = json.loads((FIXTURES / "telemetry-v1.declared.json").read_text())
NATIVE = sorted(SCENARIOS)


def declared(case: str) -> dict[str, Any]:
    entry = DECLARED["cases"].get(case)
    return {} if entry is None else entry["difference"]


def native(case: str, backend: str, tmp_path: Path) -> dict[str, Any]:
    return V["normalize"](SCENARIOS[case](backend, tmp_path))


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("case", NATIVE)
def test_native_differs_from_pi_by_the_declared_difference(case, backend, tmp_path):
    normalized = native(case, backend, tmp_path)
    # Native records no provider telemetry: nothing may be stripped.
    assert normalized["removed"] == {}
    found = V["difference"](EXPECTED[case], normalized)
    assert found == declared(case)


def test_every_pi_case_has_a_scenario_or_is_declared_pi_only():
    pi_only = set(DECLARED["pi_only"])
    assert set(SCENARIOS) | pi_only == set(EXPECTED)
    assert not set(SCENARIOS) & pi_only
    # All three files, every test of each (the script checks the count).
    stems = {case.split(": ", 1)[0] for case in EXPECTED}
    assert stems == set(V["TEST_FILES"])
    assert len(EXPECTED) == 31


def test_every_declared_difference_is_named_and_described():
    names = DECLARED["differences"]
    assert all(type(text) is str and text for text in names.values())
    used = set()
    for case, entry in DECLARED["cases"].items():
        assert case in SCENARIOS
        assert entry["difference"], case  # an equal case declares nothing
        assert entry["ids"] and set(entry["ids"]) <= set(names), case
        used.update(entry["ids"])
    assert used == set(names)
    for text in DECLARED["pi_only"].values():
        assert type(text) is str and text
    # The work order's named difference: a tool's call phase ends
    # ``next=settle`` where Pi's ends ``done``.
    assert "tool-settle" in used


def test_removed_provider_telemetry_is_pi_only():
    """Native records no ``pi.ai.*`` (decision 9); Pi's are counted."""
    removed = [case["removed"] for case in EXPECTED.values() if case["removed"]]
    assert removed
    for counts in removed:
        assert all(key.split(" ", 1)[1].startswith("pi.ai.") for key in counts)
        assert counts["span pi.ai.request"] >= 1


# -- negative controls: an edited capture fails ------------------------------------


QUEUED = (
    "harness-telemetry: links the other queued inputs to the first invocation "
    "of their shared run"
)
NESTED = (
    "harness-telemetry: records content-free submit and phase spans, nested "
    "parents, checkpoints, entry events, and metrics"
)
REPORTS = "harness-reports: say which task reported a failure or faulted"


def _edit_span(case: dict[str, Any], change) -> dict[str, Any]:
    """The case with the first span fact ``change`` alters edited."""
    edited = json.loads(json.dumps(case))
    for index, fact in enumerate(edited["spans"]):
        value = json.loads(fact)
        if change(value):
            edited["spans"][index] = V["_canonical"](value)
            edited["spans"].sort()
            return edited
    raise AssertionError("no span to edit")


def _reparent(span: dict[str, Any]) -> bool:
    if span["parent"] is None or span["name"] != "pi.durable.phase":
        return False
    span["parent"] = None
    return True


def _unlink(span: dict[str, Any]) -> bool:
    if not span["links"]:
        return False
    span["links"] = []
    return True


def _event_attribute(span: dict[str, Any]) -> bool:
    for _name, attributes in span["events"]:
        if "entry.kind" in attributes:
            attributes["entry.kind"] = "pi.custom"
            return True
    return False


def _report_kind(case: dict[str, Any]) -> dict[str, Any]:
    edited = json.loads(json.dumps(case))
    first = json.loads(edited["reports"][0])
    first["kind"] = "task_error" if first["kind"] != "task_error" else "host_error"
    edited["reports"][0] = V["_canonical"](first)
    edited["reports"].sort()
    return edited


@pytest.mark.parametrize(
    ("case", "edit"),
    [
        (QUEUED, lambda case: _edit_span(case, _reparent)),
        (QUEUED, lambda case: _edit_span(case, _unlink)),
        (NESTED, lambda case: _edit_span(case, _event_attribute)),
        (REPORTS, _report_kind),
    ],
    ids=["parent", "link", "event-attribute", "report-kind"],
)
def test_an_edited_capture_fails_the_comparison(case, edit, tmp_path):
    edited = edit(EXPECTED[case])
    assert edited != EXPECTED[case]
    found = V["difference"](edited, native(case, "memory", tmp_path))
    assert found != declared(case)


@pytest.mark.parametrize(
    "change",
    [
        # A parent relation.
        lambda raw: raw["recorders"][0]["spans"][1].__setitem__("parentContext", None),
        # A link.
        lambda raw: raw["recorders"][0]["spans"][1]["links"].clear(),
        # An event attribute.
        lambda raw: raw["recorders"][0]["spans"][1]["events"][0]["attributes"].update(
            {"entry.kind": "pi.custom"}
        ),
        # A report kind.
        lambda raw: raw["reports"][0].update({"kind": "task_error"}),
    ],
    ids=["parent", "link", "event-attribute", "report-kind"],
)
def test_normalization_keeps_each_compared_relation(change):
    """Each relation the comparison claims survives normalization."""
    raw = _raw()
    edited = json.loads(json.dumps(raw))
    change(edited)
    assert V["difference"](V["normalize"](raw), V["normalize"](edited))


def _raw() -> dict[str, Any]:
    def carrier(span: str) -> dict[str, str]:
        return {"pi-memory-scope": "1", "pi-memory-span": span, "pi-memory-trace": "t"}

    def span(span_id: str, parent: str | None, links: list[str], events) -> dict:
        return {
            "id": span_id,
            "parentId": parent,
            "context": carrier(span_id),
            "parentContext": None if parent is None else carrier(parent),
            "links": [{"context": carrier(link), "attributes": {}} for link in links],
            "name": "pi.durable.phase",
            "attributes": {"task.id": int(span_id), "phase": "p" + span_id},
            "events": events,
            "status": {"status": "ok"},
            "settled": True,
        }

    entry = {
        "name": "pi.durable.entry",
        "attributes": {"entry.id": 7, "entry.kind": "pi.user"},
    }
    return {
        "file": "test/harness-telemetry.test.ts",
        "name": "synthetic",
        "recorders": [
            {
                "spans": [span("1", None, [], []), span("2", "1", ["1"], [entry])],
                "metrics": [],
            }
        ],
        "reports": [{"kind": "host_error", "callback": "now"}],
    }


def test_spans_sharing_a_descriptor_stay_distinct_targets():
    """Two spans with one descriptor (a resubmitted ID, say) are told apart
    by start order, so moving a child between them is a difference."""
    raw = _raw()
    twin = json.loads(json.dumps(raw["recorders"][0]["spans"][0]))
    twin["id"] = "3"
    twin["context"] = {**twin["context"], "pi-memory-span": "3"}
    raw["recorders"][0]["spans"].insert(1, twin)
    moved = json.loads(json.dumps(raw))
    moved["recorders"][0]["spans"][2]["parentContext"] = twin["context"]
    assert V["difference"](V["normalize"](raw), V["normalize"](moved))


def test_a_shared_descriptor_numbers_the_span_itself():
    """Swapping the results of two spans sharing a descriptor, while a child
    stays with the first, is a difference: each span's fact carries the
    number its relatives name it by."""
    raw = _raw()
    first = raw["recorders"][0]["spans"][0]
    twin = json.loads(json.dumps(first))
    twin["id"] = "3"
    twin["context"] = {**twin["context"], "pi-memory-span": "3"}
    first["attributes"]["outcome"] = "done"
    twin["attributes"]["outcome"] = "waiting"
    raw["recorders"][0]["spans"].insert(1, twin)
    swapped = json.loads(json.dumps(raw))
    spans = swapped["recorders"][0]["spans"]
    spans[0]["attributes"]["outcome"], spans[1]["attributes"]["outcome"] = (
        "waiting",
        "done",
    )
    assert V["difference"](V["normalize"](raw), V["normalize"](swapped))
