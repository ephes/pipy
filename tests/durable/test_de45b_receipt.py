"""DE45b audit receipt: complete against the frozen DE45a inventory.

``tests/fixtures/durable/de45b-receipt-v1.json`` records the DE45b audit of
P01-P13 and P29: the pinned Pi cases with their digests, the Pi comparison
phases run on the pinned Node, the native evidence modules with the backends
they exercise, the named checks of the DE45 checklist, the preregistered cuts,
the bridge rows, declared differences, deferred budget cells and findings.
These tests keep the receipt honest against the worksheet
(``parity-inventory-v1.json``) and the repository: every DE45b row exactly
once, every checklist evidence module and every in-scope bridge row named,
every named test present, every claimed backend visible in the module or the
comparison script it drives, every pinned case digest equal to the
worksheet's, and every preregistered DE45b cut point covered on its kill
backends.
"""

from __future__ import annotations

import ast
import json
import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests/durable"
RECEIPT = ROOT / "tests/fixtures/durable/de45b-receipt-v1.json"
INVENTORY = ROOT / "tests/fixtures/durable/parity-inventory-v1.json"
VERDICTS = {"holds", "holds-after-repair", "holds-with-declared-differences"}
BACKEND_MARKERS = {
    "memory": re.compile(r"memory", re.IGNORECASE),
    "sqlite": re.compile(r"sqlite", re.IGNORECASE),
    "sqlite-reopen": re.compile(r"reopen", re.IGNORECASE),
    "jsonl": re.compile(r"jsonl", re.IGNORECASE),
}
HEX64 = re.compile(r"[0-9a-f]{64}")


def _load(path: Path) -> Any:
    return json.loads(path.read_text())


RECEIPT_VALUE = _load(RECEIPT)
INVENTORY_VALUE = _load(INVENTORY)
ROWS = {row["id"]: row for row in RECEIPT_VALUE["rows"]}


def _module_path(name: str) -> Path:
    return TESTS / (name + ".py")


@cache
def _functions(name: str) -> frozenset[str]:
    tree = ast.parse(_module_path(name).read_text())
    return frozenset(
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    )


@cache
def _evidence_text(name: str) -> str:
    """The module and every comparison script or shared case module it uses."""
    text = _module_path(name).read_text()
    parts = [text]
    for script in sorted(set(re.findall(r"durable_[a-z0-9_]+_comparison\.py", text))):
        parts.append((ROOT / "scripts" / script).read_text())
    # The two shared backend fixtures: the Storage contract's ``backend``
    # (Memory, SQLite and JSONL, each also reopened) and the product
    # ``stores`` (Memory with an in-process reopen, and SQLite).
    if re.search(r"^(from|import) storage_contract_cases\b", text, re.MULTILINE):
        parts.append((TESTS / "storage_contract_cases.py").read_text())
    if re.search(
        r"^from test_initial_submission_identity import .*\bstores\b",
        text,
        re.MULTILINE,
    ):
        parts.append((TESTS / "test_initial_submission_identity.py").read_text())
    return "\n".join(parts)


def _named_tests(row: dict[str, Any]) -> list[str]:
    return [test for check in row["checks"] for test in check["tests"]]


def test_rows_are_exactly_the_de45b_rows_of_the_inventory():
    expected = [p["id"] for p in INVENTORY_VALUE["parity"] if p["slice"] == "DE45b"]
    assert [row["id"] for row in RECEIPT_VALUE["rows"]] == expected
    assert RECEIPT_VALUE["slice"] == "DE45b"
    assert RECEIPT_VALUE["pin"] == {
        key: INVENTORY_VALUE["reference"][key] for key in ("package", "commit", "tree")
    }


@pytest.mark.parametrize("pid", list(ROWS))
def test_row_names_its_checklist_evidence_and_existing_tests(pid):
    row = ROWS[pid]
    assert row["verdict"] in VERDICTS
    (inventory,) = [p for p in INVENTORY_VALUE["parity"] if p["id"] == pid]
    modules = [entry["module"] for entry in row["native"]]
    assert len(modules) == len(set(modules))
    assert set(inventory["evidence"]) <= set(modules)
    assert row["checks"]
    for reference in _named_tests(row):
        module, _, function = reference.partition("::")
        assert function in _functions(module), reference


@pytest.mark.parametrize("pid", list(ROWS))
def test_claimed_backends_are_exercised_by_the_evidence(pid):
    for entry in ROWS[pid]["native"]:
        assert entry["backends"], entry
        text = _evidence_text(entry["module"])
        for backend in entry["backends"]:
            assert BACKEND_MARKERS[backend].search(text), (entry["module"], backend)


@pytest.mark.parametrize("pid", list(ROWS))
def test_pinned_cases_and_phases_are_bound(pid):
    row = ROWS[pid]
    sources = INVENTORY_VALUE["reference"]["sources"]
    assert row["pinned_cases"]
    for case in row["pinned_cases"]:
        assert sources[case["path"]] == case["sha256"], case["path"]
    for phase in row["pi_phases"]:
        assert phase["status"] == "PASS", phase
        assert HEX64.fullmatch(phase["manifest_sha256"]), phase
    for trace in row["reference_traces"]:
        assert trace["result"] == "TRACE EQUAL"
        assert (ROOT / trace["fixture"]).is_file()


@pytest.mark.parametrize("pid", list(ROWS))
def test_every_in_scope_bridge_row_is_named(pid):
    expected = sorted(
        u["id"]
        for u in INVENTORY_VALUE["bridge"]
        if u["disposition"] == "included" and pid in u["p"]
    )
    assert sorted(ROWS[pid]["bridge"]) == expected


@pytest.mark.parametrize("pid", list(ROWS))
def test_differences_and_deferred_cells_are_located(pid):
    row = ROWS[pid]
    for difference in row["differences"]:
        path = difference["source"].partition("#")[0]
        assert (ROOT / path).is_file(), path
        assert "sha256" in difference or {"reason", "owner"} <= difference.keys()
    if row["verdict"] == "holds-with-declared-differences":
        assert any("reason" in d for d in row["differences"])
    for deferred in row["deferred"]:
        assert deferred["slice"] in {"DE45f", "DE45g"}, deferred


def test_every_preregistered_de45b_cut_point_is_covered_on_its_kill_backends():
    protocol = INVENTORY_VALUE["preregistration"]["process_protocol"]
    kill = set(protocol["kill_backends"]) | set(
        protocol["kill_backends_extra"]["DE45b"]
    )
    covered = {(c["id"], c["point"]): c for c in RECEIPT_VALUE["cuts"]}
    assert len(covered) == len(RECEIPT_VALUE["cuts"])
    wanted = {
        (cut["id"], point)
        for cut in INVENTORY_VALUE["preregistration"]["cuts"]
        if "DE45b" in cut["slices"]
        for point in cut["points"]
    }
    assert set(covered) == wanted
    for (cut_id, point), cut in covered.items():
        required = {"jsonl"} if cut_id == "portable-jsonl" else kill
        assert required <= set(cut["backends"]), (cut_id, point)
        for reference in cut["tests"]:
            module, _, function = reference.partition("::")
            assert function in _functions(module), reference


def test_findings_name_their_row_and_repair():
    for finding in RECEIPT_VALUE["findings"]:
        assert finding["row"] in ROWS
        assert finding["repair"] and finding["rerun"]
    repaired = {f["row"] for f in RECEIPT_VALUE["findings"]}
    assert repaired == {
        pid for pid, row in ROWS.items() if row["verdict"] == "holds-after-repair"
    }
