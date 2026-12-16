"""DE45h reconciliation: every parity row once, every obligation evidenced.

``tests/fixtures/durable/de45h-reconciliation-v1.json`` reconciles the
row-by-row receipts of DE45b, DE45c and DE45d with the rows those receipts do
not hold (P41 and P42 from DE45e, P43 from DE45f/g), the DE45a worksheet
(``parity-inventory-v1.json``), the bridge, the coverage contract
(``coverage.json``) and the budget receipts. These tests keep it enforced:

* every P ID exactly once, in the slice the worksheet assigns;
* every in-scope bridge row named by a row it belongs to;
* every declared difference located, with a reason and an owner;
* every receipt gap either closed by a DE45h closure with existing tests or
  carried by an open item that says what closes it;
* every deferred budget cell and every DE45a2 pending item resolved;
* each required negative control (lost field, repeated effect, post-abort
  write, stale head) named by an existing control test whose module holds
  the mutation;
* no P row and not DE45 itself is recorded complete while anything is open.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests/durable"
FIXTURES = ROOT / "tests/fixtures/durable"
RECONCILIATION = json.loads((FIXTURES / "de45h-reconciliation-v1.json").read_text())
INVENTORY = json.loads((FIXTURES / "parity-inventory-v1.json").read_text())
COVERAGE = json.loads((FIXTURES / "coverage.json").read_text())
BUDGETS = json.loads((FIXTURES / "budget-acceptance-v1.json").read_text())
BASELINES = json.loads((FIXTURES / "budget-baselines-v1.json").read_text())
RECEIPTS = {
    receipt["slice"]: json.loads((ROOT / receipt["path"]).read_text())
    for receipt in RECONCILIATION["receipts"]
}
MUTATIONS = ("lost field", "repeated effect", "post-abort write", "stale head")
VERDICTS = {
    "holds",
    "holds-after-repair",
    "holds-with-declared-differences",
    "open",
}


def _rows() -> list[tuple[str, dict[str, Any]]]:
    rows = [
        (slice_, row) for slice_, receipt in RECEIPTS.items() for row in receipt["rows"]
    ]
    rows += [(row["slice"], row) for row in RECONCILIATION["rows"]]
    return rows


ROWS = {row["id"]: row for _, row in _rows()}
CLOSURES = {(c["row"], c["gap"]): c for c in RECONCILIATION["closures"]}
OPEN = RECONCILIATION["open"]
CELLS = {cell["id"]: cell for row in BUDGETS["rows"] for cell in row["cells"]}


@cache
def _functions(module: str) -> frozenset[str]:
    tree = ast.parse((TESTS / f"{module}.py").read_text())
    return frozenset(
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    )


def _assert_test(reference: str) -> None:
    module, function = reference.split("::")
    assert (TESTS / f"{module}.py").is_file(), reference
    assert function in _functions(module), reference


def test_every_p_id_is_reconciled_exactly_once():
    counts = Counter(row["id"] for _, row in _rows())
    assert [pid for pid, n in counts.items() if n != 1] == []
    expected = {f"P{n:02d}" for n in range(1, 44)}
    assert set(counts) == expected
    assert {row["id"] for row in INVENTORY["parity"]} == expected
    assert {row["id"] for row in COVERAGE["rows"] if row["id"].startswith("P")} == (
        expected
    )
    slices = {row["id"]: row["slice"] for row in INVENTORY["parity"]}
    for slice_, row in _rows():
        assert slices[row["id"]] == slice_, row["id"]
        assert row["verdict"] in VERDICTS, row["id"]


def test_every_in_scope_bridge_row_is_evidenced_by_its_own_rows():
    included = {
        u["id"]: set(u["p"])
        for u in INVENTORY["bridge"]
        if u["disposition"] == "included"
    }
    named: dict[str, set[str]] = {}
    for pid, row in ROWS.items():
        for uid in row["bridge"]:
            # A row names only included bridge rows that belong to it.
            assert uid in included, (pid, uid)
            assert pid in included[uid], (pid, uid)
            named.setdefault(uid, set()).add(pid)
    assert sorted(set(included) - set(named)) == []


def test_every_difference_is_located_with_a_reason_and_an_owner():
    for pid, row in ROWS.items():
        for difference in row["differences"]:
            source = difference["source"].split("#")[0]
            assert (ROOT / source).exists(), (pid, source)
            if "sha256" in difference:
                # A pinned file of declared divergences, each with its reason.
                data = (ROOT / source).read_bytes()
                assert hashlib.sha256(data).hexdigest() == difference["sha256"], pid
                value = json.loads(data)
                items = value if isinstance(value, list) else value["divergences"]
                assert all(str(item["reason"]).strip() for item in items), pid
                continue
            assert difference["reason"].strip(), pid
            assert difference["owner"].strip(), pid


def test_every_named_test_exists():
    for row in RECONCILIATION["rows"]:
        assert row["tests"], row["id"]
        for reference in row["tests"]:
            _assert_test(reference)
    for closure in RECONCILIATION["closures"]:
        for reference in closure["tests"]:
            _assert_test(reference)
    for entry in RECONCILIATION["negative_controls"]:
        for control in entry["controls"]:
            _assert_test(control["test"])


def _open_rows(kind: str | None = None) -> set[str]:
    return {
        pid
        for item in OPEN
        if kind is None or item["kind"] == kind
        for pid in item["rows"]
    }


def test_every_receipt_gap_is_closed_or_carried_open():
    for pid, row in ROWS.items():
        for gap in row.get("gaps", []):
            closure = CLOSURES.get((pid, gap["item"]))
            if gap["owner"] == "DE45h":
                # DE45h owns it: it is closed here, with existing tests.
                assert closure is not None, (pid, gap["item"])
            if closure is not None:
                remaining = closure["remaining"]
                if remaining is not None:
                    assert pid in _open_rows(remaining), (pid, gap["item"])
                continue
            assert pid in _open_rows(gap["kind"]), (pid, gap["item"])
    # No closure for a gap that does not exist.
    gaps = {(pid, g["item"]) for pid, row in ROWS.items() for g in row.get("gaps", [])}
    assert set(CLOSURES) <= gaps


def _remaining(pid: str) -> list[dict[str, Any]]:
    return [
        gap
        for gap in ROWS[pid].get("gaps", [])
        if (pid, gap["item"]) not in CLOSURES
        or CLOSURES[(pid, gap["item"])]["remaining"] is not None
    ]


def test_no_receipt_row_carries_an_unreconciled_limit():
    # DE45d's receipt records failed obligations as ``limits``; none is
    # left, and a new one must be reconciled as a gap here first.
    assert {pid: row["limits"] for pid, row in ROWS.items() if row.get("limits")} == {}


def test_each_row_has_one_reconciled_verdict_open_exactly_when_something_remains():
    verdicts = RECONCILIATION["verdicts"]
    assert set(verdicts) == set(ROWS)
    for pid, row in ROWS.items():
        remains = bool(_remaining(pid)) or pid in _open_rows()
        assert (verdicts[pid] == "open") == remains, pid
        if verdicts[pid] == "open":
            continue
        if row["verdict"] == "open":
            # Every gap was closed here.
            assert row.get("gaps") and not _remaining(pid), pid
            assert verdicts[pid] in {"holds", "holds-with-declared-differences"}, pid
        else:
            assert verdicts[pid] == row["verdict"], pid
    for row in RECONCILIATION["rows"]:
        assert (row["verdict"] == "open") == bool(row["gaps"]), row["id"]


def test_every_deferred_budget_cell_is_resolved():
    deferred = {
        (pid, item["item"])
        for pid, row in ROWS.items()
        for item in row.get("deferred", [])
    }
    resolved = {(d["row"], d["item"]): d for d in RECONCILIATION["deferred"]}
    assert set(resolved) == deferred
    for (pid, _), entry in resolved.items():
        cells = entry.get("cells", [])
        if entry["resolution"] == "passed":
            assert cells and all(CELLS[c]["status"] == "passed" for c in cells), pid
        elif entry["resolution"] == "accepted-limit":
            f4 = BUDGETS["findings"]["DE45g-F4"]
            assert f4["accepted"] is True, pid
            assert cells and set(cells) <= set(f4["cells"]), pid
            for cell in cells:
                failed = {c["name"] for c in CELLS[cell]["checks"] if not c["ok"]}
                # Passed, or failed only by the accepted envelope's checks.
                assert (CELLS[cell]["status"] == "passed") == (not failed), cell
                assert failed <= set(f4["accepted_checks"]), cell
        else:
            assert entry["resolution"] == "open", pid
            assert ROWS[entry["open"]]["verdict"] == "open", pid
            assert entry["row"] in _open_rows(), pid
            assert all(c in CELLS for c in cells), pid


def test_every_baseline_pending_item_is_resolved():
    resolved = {item["id"]: item for item in RECONCILIATION["baseline_pending"]}
    assert set(resolved) == set(BASELINES["pending"])
    for item in resolved.values():
        if item["resolution"] == "open":
            assert ROWS[item["open"]]["verdict"] == "open"
        else:
            assert item["note"].strip()


def test_every_required_negative_control_is_named_with_its_mutation():
    entries = {
        e["mutation"]: e["controls"] for e in RECONCILIATION["negative_controls"]
    }
    assert tuple(entries) == MUTATIONS
    for mutation, controls in entries.items():
        assert controls, mutation
        for control in controls:
            module = control["test"].split("::")[0]
            source = (TESTS / f"{module}.py").read_text()
            # The mutation is a key the control test applies.
            assert re.search(rf"[\"']{re.escape(control['key'])}[\"']", source), (
                mutation,
                control,
            )


def test_open_items_say_what_closes_them():
    ids = [item["id"] for item in OPEN]
    assert len(ids) == len(set(ids))
    for item in OPEN:
        assert item["item"].strip() and item["closes_by"].strip(), item["id"]
        assert set(item["rows"]) <= set(ROWS), item["id"]


@pytest.mark.parametrize("row_id", ["DE45", *[f"P{n:02d}" for n in range(1, 44)]])
def test_nothing_is_recorded_complete_while_anything_is_open(row_id):
    (row,) = [row for row in COVERAGE["rows"] if row["id"] == row_id]
    if OPEN:
        assert row["status"] != "LANDED", row_id
