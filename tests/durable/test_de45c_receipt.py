"""DE45c audit receipt: complete against the frozen DE45a inventory.

``tests/fixtures/durable/de45c-receipt-v1.json`` records the DE45c audit of
P14-P26 and P30-P32: the pinned Pi cases with their digests, the Pi phases
run on the pinned Node (including the three that exited 2, finding
DE45c-F1), the native evidence modules with the backends they exercise, the
named checks of the DE45 checklist, the open gaps with their owners, the
preregistered DE45c cuts, the offline wire inventory bound to
``provider_checkpoint.FAMILIES`` with its attempt and charge index, and the
pending live path. These tests keep the receipt honest against the worksheet
(``parity-inventory-v1.json``) and the repository, as
``test_de45b_receipt.py`` does for DE45b: every DE45c row exactly once,
every checklist evidence module and in-scope bridge row named, every named
test present, every claimed backend visible, every pinned case digest equal
to the worksheet's, every phase bound to its manifest on the base revision,
and a row ``open`` exactly when it lists a gap.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.durable.provider_checkpoint import FAMILIES

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests/durable"
RECEIPT = ROOT / "tests/fixtures/durable/de45c-receipt-v1.json"
INVENTORY = ROOT / "tests/fixtures/durable/parity-inventory-v1.json"
VERDICTS = {"holds", "holds-with-declared-differences", "open"}
GAP_KINDS = {"behavior", "evidence", "invalid-evidence", "pending-live"}
LIVE_OWNER = "owner, live evidence"
BACKEND_MARKERS = {
    "memory": re.compile(r"memory", re.IGNORECASE),
    "sqlite": re.compile(r"sqlite", re.IGNORECASE),
    # A reopen is named, or an existing store is opened again ("open" mode).
    "sqlite-reopen": re.compile(
        r"reopen|\"open\"|open_durable_product_session", re.IGNORECASE
    ),
    "jsonl": re.compile(r"jsonl", re.IGNORECASE),
    # The environment conformance rows run on the two environment adapters.
    "local-env": re.compile(r"local", re.IGNORECASE),
    "fake-remote-env": re.compile(r"remote", re.IGNORECASE),
}
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX40 = re.compile(r"[0-9a-f]{40}")
SCRIPT = re.compile(r"test_([a-z0-9_]+_comparison)")


def _load(path: Path) -> Any:
    return json.loads(path.read_text())


RECEIPT_VALUE = _load(RECEIPT)
INVENTORY_VALUE = _load(INVENTORY)
ROWS = {row["id"]: row for row in RECEIPT_VALUE["rows"]}
REPAIRS = {repair["id"]: repair for repair in RECEIPT_VALUE["repairs"]}
REPAIR_STATUS = {"open", "landed", "repaired"}


@cache
def _functions(name: str) -> frozenset[str]:
    tree = ast.parse((TESTS / (name + ".py")).read_text())
    return frozenset(
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    )


def _assert_exists(reference: str) -> None:
    module, _, function = reference.partition("::")
    assert function in _functions(module), reference


@cache
def _evidence_text(name: str) -> str:
    """The module and every comparison script or shared case module it uses."""
    text = (TESTS / (name + ".py")).read_text()
    parts = [text]
    for script in sorted(set(re.findall(r"durable_[a-z0-9_]+_comparison\.py", text))):
        parts.append((ROOT / "scripts" / script).read_text())
    return "\n".join(parts)


def _blob(revision: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "show", f"{revision}:{path}"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


def _blob_sha(revision: str, path: str) -> str:
    return hashlib.sha256(_blob(revision, path)).hexdigest()


def _blob_text(revision: str, path: str) -> str:
    return _blob(revision, path).decode()


def _is_ancestor(older: str, newer: str) -> bool:
    found = subprocess.run(
        ["git", "merge-base", "--is-ancestor", older, newer],
        cwd=ROOT,
        capture_output=True,
        timeout=30,
    )
    assert found.returncode in {0, 1}, found.stderr
    return found.returncode == 0


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    assert len(keys) == len(set(keys)), keys
    return dict(pairs)


def test_receipt_has_no_duplicate_keys():
    # A JSON object with a repeated key loads as its last value here and as
    # its first or not at all elsewhere; a line merge of two receipts can
    # leave one, as the DE45c-R2/R3/R4 status fields once did.
    json.loads(RECEIPT.read_text(), object_pairs_hook=_unique_keys)


def test_rows_are_exactly_the_de45c_rows_of_the_inventory():
    expected = [p["id"] for p in INVENTORY_VALUE["parity"] if p["slice"] == "DE45c"]
    assert [row["id"] for row in RECEIPT_VALUE["rows"]] == expected
    assert RECEIPT_VALUE["slice"] == "DE45c"
    assert RECEIPT_VALUE["pin"] == {
        key: INVENTORY_VALUE["reference"][key] for key in ("package", "commit", "tree")
    }


@pytest.mark.parametrize("pid", list(ROWS))
def test_row_names_its_checklist_evidence_and_existing_tests(pid):
    row = ROWS[pid]
    (inventory,) = [p for p in INVENTORY_VALUE["parity"] if p["id"] == pid]
    modules = [entry["module"] for entry in row["native"]]
    assert len(modules) == len(set(modules))
    assert set(inventory["evidence"]) <= set(modules)
    assert row["checks"]
    for check in row["checks"]:
        assert check["item"] and check["tests"], check
        for reference in check["tests"]:
            _assert_exists(reference)


@pytest.mark.parametrize("pid", list(ROWS))
def test_verdict_is_open_exactly_when_a_gap_is_listed(pid):
    row = ROWS[pid]
    assert row["verdict"] in VERDICTS
    assert (row["verdict"] == "open") == bool(row["gaps"])
    if row["verdict"] == "holds-with-declared-differences":
        assert row["differences"]
    for gap in row["gaps"]:
        assert gap["kind"] in GAP_KINDS, gap
        assert gap["item"] and gap["detail"] and gap["owner"], gap
        if gap["kind"] == "pending-live":
            assert gap["owner"] == LIVE_OWNER
        if gap["owner"].startswith("DE45c-R"):
            assert pid in REPAIRS[gap["owner"]]["rows"], gap
    for difference in row["differences"]:
        assert (ROOT / difference["source"].partition("#")[0]).is_file()
        assert difference["reason"] and difference["owner"]


def test_every_repair_belongs_to_its_rows():
    # An open repair owns a gap on each of its rows; a landed or repaired one
    # owns none. A landed repair names its evidence, which each of its rows
    # checks, or the finding it repaired.
    for repair in REPAIRS.values():
        assert repair.get("status", "open") in REPAIR_STATUS, repair
        landed = repair.get("status") == "landed"
        if landed:
            assert repair.get("evidence") or any(
                f.get("repaired_by") == repair["id"] for f in RECEIPT_VALUE["findings"]
            ), repair
        for pid in repair["rows"]:
            owned = any(gap["owner"] == repair["id"] for gap in ROWS[pid]["gaps"])
            assert owned == (repair.get("status", "open") == "open"), (
                repair["id"],
                pid,
            )
            if landed and "evidence" in repair:
                assert any(
                    repair["id"] in check["item"] for check in ROWS[pid]["checks"]
                ), (repair["id"], pid)
        # A repaired slice names its commits, which this tree holds.
        if repair.get("status") == "repaired":
            assert repair["commits"], repair
            for commit in repair["commits"]:
                assert HEX40.fullmatch(commit), repair
                assert _is_ancestor(commit, "HEAD"), (repair["id"], commit)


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
    chain = RECEIPT_VALUE["pi_chain"]
    sources = INVENTORY_VALUE["reference"]["sources"]
    assert row["pinned_cases"]
    for case in row["pinned_cases"]:
        assert sources[case["path"]] == case["sha256"], case["path"]
    scripts = {phase["script"] for phase in row["pi_phases"]}
    for entry in row["native"]:
        match = SCRIPT.fullmatch(entry["module"])
        if match and (ROOT / "scripts" / f"durable_{match.group(1)}.py").is_file():
            assert f"scripts/durable_{match.group(1)}.py" in scripts, entry["module"]
    invalid_gaps = [g for g in row["gaps"] if g["kind"] == "invalid-evidence"]
    for phase in row["pi_phases"]:
        assert (ROOT / phase["script"]).is_file()
        assert phase["phase"] in chain["phases"]
        manifest = _load(ROOT / phase["manifest"])
        assert manifest.get("phase", phase["phase"]) == phase["phase"]
        assert HEX64.fullmatch(phase["manifest_sha256"]), phase
        # Every phase, also one that exited 2, ran on the clean base revision.
        # A phase rerun after its finding's repair (DE45c-R1) attested the
        # manifest of the clean revision it ran on, an ancestor of this
        # receipt; a later re-pin leaves that record intact.
        assert phase["tree"] in {"base", "change"}
        if phase["tree"] == "base":
            revision = RECEIPT_VALUE["base_revision"]
            assert phase["phase"] not in chain["repaired_phases"]
        else:
            assert phase["status"] == "PASS"
            assert phase["phase"] in chain["repaired_phases"]
            revision = phase["tested_revision"]
            assert HEX40.fullmatch(revision), phase
            assert revision != RECEIPT_VALUE["base_revision"], phase
            assert _is_ancestor(RECEIPT_VALUE["base_revision"], revision)
            assert _is_ancestor(revision, "HEAD")
            # The rerun ran on a revision that holds its finding's repair:
            # the phase script checks the recorded modules with the shared
            # check, and the attested manifest is not the failing base one.
            assert "check_native_modules(" in _blob_text(revision, phase["script"])
            assert _blob_sha(revision, phase["manifest"]) != _blob_sha(
                RECEIPT_VALUE["base_revision"], phase["manifest"]
            )
        assert _blob_sha(revision, phase["manifest"]) == phase["manifest_sha256"]
        if phase["status"] == "PASS":
            assert phase["phase"] not in chain["invalid_phases"]
            assert not any(phase["phase"] in g["item"] for g in invalid_gaps), phase
        else:
            # A phase that gave no valid evidence keeps the row open through
            # a gap owned by the finding's repair.
            assert phase["status"] == "INVALID"
            assert phase["phase"] in chain["invalid_phases"]
            (finding,) = [
                f for f in RECEIPT_VALUE["findings"] if phase["phase"] in f["phases"]
            ]
            assert pid in finding["rows"]
            assert any(phase["phase"] in g["item"] for g in invalid_gaps), phase
    for trace in row["reference_traces"]:
        assert trace["result"] == "TRACE EQUAL"
        assert (
            hashlib.sha256((ROOT / trace["fixture"]).read_bytes()).hexdigest()
            == trace["sha256"]
        )


def test_every_chain_phase_belongs_to_a_row():
    used = {p["phase"] for row in ROWS.values() for p in row["pi_phases"]}
    chain = RECEIPT_VALUE["pi_chain"]
    assert used == set(chain["phases"])
    assert set(chain["invalid_phases"]) <= used
    traces = {t["case"] for row in ROWS.values() for t in row["reference_traces"]}
    assert traces == set(chain["reference_traces"])
    assert set(chain["repaired_phases"]) <= used
    assert not set(chain["invalid_phases"]) & set(chain["repaired_phases"])
    found = {p for f in RECEIPT_VALUE["findings"] for p in f["phases"]}
    assert found == set(chain["invalid_phases"]) | set(chain["repaired_phases"])


@pytest.mark.parametrize("pid", list(ROWS))
def test_every_in_scope_bridge_row_is_named(pid):
    expected = sorted(
        u["id"]
        for u in INVENTORY_VALUE["bridge"]
        if u["disposition"] == "included" and pid in u["p"]
    )
    assert sorted(ROWS[pid]["bridge"]) == expected


def test_every_preregistered_de45c_cut_point_is_covered_on_its_kill_backends():
    protocol = INVENTORY_VALUE["preregistration"]["process_protocol"]
    kill = set(protocol["kill_backends"]) | set(
        protocol["kill_backends_extra"].get("DE45c", [])
    )
    covered = {(c["id"], c["point"]): c for c in RECEIPT_VALUE["cuts"]}
    assert len(covered) == len(RECEIPT_VALUE["cuts"])
    wanted = {
        (cut["id"], point)
        for cut in INVENTORY_VALUE["preregistration"]["cuts"]
        if "DE45c" in cut["slices"]
        for point in cut["points"]
    }
    assert set(covered) == wanted
    for key, cut in covered.items():
        assert kill <= set(cut["backends"]), key
        assert cut["tests"], key
        if cut.get("coverage", "complete") != "complete":
            assert cut["coverage"] in {"partial", "related"}, key
            assert "open" in cut["open"], key
            assert cut["slice"] == "DE45e", key
        for reference in cut["tests"]:
            _assert_exists(reference)


def test_the_two_cells_de45b_left_open_are_complete_on_sqlite_and_jsonl():
    cells = {(c["id"], c["point"]): c for c in RECEIPT_VALUE["cuts"]}
    for point in ("committed intent", "external effect", "saved receipt"):
        cell = cells[("run-admission", point)]
        assert cell.get("coverage", "complete") == "complete"
        assert {"sqlite", "jsonl"} <= set(cell["backends"])
        assert (
            "test_de45c_effect_cuts::test_effect_cut_recovery_and_second_reopen_agree"
            in cell["tests"]
        )


def test_the_progress_and_ownership_cells_hold_in_fresh_processes():
    # DE45e2 closed DE45e-F1: each point's cut child, a fresh writer and a
    # fresh reader process (test_de45e2_progress_cuts).
    cells = [c for c in RECEIPT_VALUE["cuts"] if c["id"] == "progress-and-ownership"]
    assert len(cells) == 6
    for cell in cells:
        assert cell.get("coverage", "complete") == "complete", cell["point"]
        assert (
            "test_de45e2_progress_cuts::test_fresh_writer_and_reader_after_the_cut"
            in cell["tests"]
        )


def test_wire_inventory_is_bound_to_the_audited_families():
    wire = RECEIPT_VALUE["wire"]
    prereg = INVENTORY_VALUE["preregistration"]["wire_inventory"]
    assert wire["bound_to"] == "provider_checkpoint.FAMILIES"
    families = [entry["family"] for entry in wire["families"]]
    assert len(families) == len(set(families))
    assert set(families) == set(FAMILIES)
    for entry in wire["families"]:
        assert entry["offline"], entry
        for reference in entry["offline"]:
            _assert_exists(reference)
        assert entry["live"] in {"pending", "verified"}
        if entry["live"] == "pending":
            assert entry["credentials"]
    assert [item["aspect"] for item in wire["compare"]] == prereg["compare"]
    for item in wire["compare"]:
        assert item["tests"], item
        for reference in item["tests"]:
            _assert_exists(reference)
    for attempt in wire["attempts"]:
        _assert_exists(attempt["test"])
        assert {"wire_attempts", "possible_charges", "observation"} <= attempt.keys()


def test_live_path_is_pending_with_its_owner_on_every_row_that_needs_it():
    live = RECEIPT_VALUE["wire"]["live_path"]
    prereg = INVENTORY_VALUE["preregistration"]["wire_inventory"]
    assert live["steps"] == prereg["live_path"]
    assert live["status"] == "pending" and live["owner"] == LIVE_OWNER
    pending = {
        pid
        for pid, row in ROWS.items()
        for gap in row["gaps"]
        if gap["kind"] == "pending-live"
    }
    assert pending == {"P16", "P17"}


def test_findings_name_their_rows_and_repair():
    # An open finding keeps its rows open and its phases invalid; a repaired
    # one names its landed repair, and each of its phases passed on rerun.
    chain = RECEIPT_VALUE["pi_chain"]
    for finding in RECEIPT_VALUE["findings"]:
        assert set(finding["rows"]) <= set(ROWS)
        assert finding["repair"] and finding["rerun"]
        assert finding["status"] in {"open", "repaired"}, finding
        if finding["status"] == "open":
            assert finding["rerun"] == "pending"
            assert set(finding["phases"]) <= set(chain["invalid_phases"])
            for pid in finding["rows"]:
                assert ROWS[pid]["verdict"] == "open"
        else:
            assert finding["rerun"] != "pending"
            assert set(finding["phases"]) <= set(chain["repaired_phases"])
            assert REPAIRS[finding["repaired_by"]]["status"] == "landed"
            assert set(finding["rows"]) == set(REPAIRS[finding["repaired_by"]]["rows"])
