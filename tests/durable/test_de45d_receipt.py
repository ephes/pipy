"""DE45d audit receipt: complete against the frozen DE45a inventory.

``tests/fixtures/durable/de45d-receipt-v1.json`` records the DE45d audit of
P27, P28 and P33-P40: the pinned Pi cases with their digests, the Pi phases
rerun on the pinned Node with the manifest digests they attested, the native
evidence modules with the backends they exercise, the named checks of the
DE45 checklist, declared differences, rows that fail with a named limit and
owner, the preregistered ``wasi-journal`` cut points and the privacy
sentinel matrix. These tests keep the receipt honest against the worksheet
(``parity-inventory-v1.json``) and the repository, as
``test_de45c_receipt.py`` does for DE45c: every DE45d row exactly once,
every checklist evidence module and in-scope bridge row named, every named
test present, every claimed backend visible, every pinned case digest equal
to the worksheet's, every phase bound to its manifest on the base revision,
a row ``fails`` exactly when it names a limit with an owner, and every
preregistered privacy inspection and sentinel target covered by a test.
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
from test_de45d_privacy_sentinels import PLANTED

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests/durable"
RECEIPT = ROOT / "tests/fixtures/durable/de45d-receipt-v1.json"
INVENTORY = ROOT / "tests/fixtures/durable/parity-inventory-v1.json"
VERDICTS = {"holds", "holds-with-declared-differences", "fails"}
LIMIT_KINDS = {"behavior", "evidence"}
BACKEND_MARKERS = {
    "memory": re.compile(r"memory", re.IGNORECASE),
    "sqlite": re.compile(r"sqlite", re.IGNORECASE),
    # A reopen is named, or an existing store is opened again ("open" mode).
    "sqlite-reopen": re.compile(
        r"reopen|\"open\"|open_durable_product_session", re.IGNORECASE
    ),
    # The environment rows run on the two environment adapters.
    "local-env": re.compile(r"local", re.IGNORECASE),
    "fake-remote-env": re.compile(r"remote", re.IGNORECASE),
    # The module exercises no store or environment adapter (pure values).
    "pure": re.compile(r""),
}
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX40 = re.compile(r"[0-9a-f]{40}")
SCRIPT = re.compile(r"test_([a-z0-9_]+_comparison)")


def _load(path: Path) -> Any:
    return json.loads(path.read_text())


RECEIPT_VALUE = _load(RECEIPT)
INVENTORY_VALUE = _load(INVENTORY)
ROWS = {row["id"]: row for row in RECEIPT_VALUE["rows"]}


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
    """The module and every comparison script it drives."""
    text = (TESTS / (name + ".py")).read_text()
    parts = [text]
    for script in sorted(set(re.findall(r"durable_[a-z0-9_]+_comparison\.py", text))):
        parts.append((ROOT / "scripts" / script).read_text())
    return "\n".join(parts)


def _blob_sha(revision: str, path: str) -> str:
    blob = subprocess.run(
        ["git", "show", f"{revision}:{path}"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout
    return hashlib.sha256(blob).hexdigest()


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
    json.loads(RECEIPT.read_text(), object_pairs_hook=_unique_keys)


def test_rows_are_exactly_the_de45d_rows_of_the_inventory():
    expected = [p["id"] for p in INVENTORY_VALUE["parity"] if p["slice"] == "DE45d"]
    assert [row["id"] for row in RECEIPT_VALUE["rows"]] == expected
    assert RECEIPT_VALUE["slice"] == "DE45d"
    assert RECEIPT_VALUE["pin"] == {
        key: INVENTORY_VALUE["reference"][key] for key in ("package", "commit", "tree")
    }


def test_the_base_revision_is_an_ancestor():
    base = RECEIPT_VALUE["base_revision"]
    assert HEX40.fullmatch(base)
    assert _is_ancestor(base, "HEAD")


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
            assert reference.partition("::")[0] in modules, reference


@pytest.mark.parametrize("pid", list(ROWS))
def test_verdict_fails_exactly_when_a_limit_is_named(pid):
    row = ROWS[pid]
    assert row["verdict"] in VERDICTS
    assert (row["verdict"] == "fails") == bool(row["limits"])
    if row["verdict"] == "holds-with-declared-differences":
        assert row["differences"]
    for limit in row["limits"]:
        assert limit["kind"] in LIMIT_KINDS, limit
        assert limit["item"] and limit["detail"] and limit["owner"], limit
    for difference in row["differences"]:
        assert (ROOT / difference["source"].partition("#")[0]).is_file(), difference
        assert difference["reason"] and difference["owner"], difference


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
    # Each evidence module that drives a pinned comparison script needs that
    # script's Pi phase in the row.
    scripts = {phase["script"] for phase in row["pi_phases"]}
    for entry in row["native"]:
        match = SCRIPT.fullmatch(entry["module"])
        if match and (ROOT / "scripts" / f"durable_{match.group(1)}.py").is_file():
            assert f"scripts/durable_{match.group(1)}.py" in scripts, entry["module"]
    for phase in row["pi_phases"]:
        assert phase["status"] == "PASS", phase
        assert (ROOT / phase["script"]).is_file()
        assert phase["phase"] in chain["phases"]
        manifest = _load(ROOT / phase["manifest"])
        assert manifest.get("phase", phase["phase"]) == phase["phase"]
        assert HEX64.fullmatch(phase["manifest_sha256"]), phase
        # Every phase ran on the clean base revision and attested its
        # manifest there; a later re-pin leaves that record intact.
        assert (
            _blob_sha(RECEIPT_VALUE["base_revision"], phase["manifest"])
            == phase["manifest_sha256"]
        ), phase
    for trace in row["reference_traces"]:
        assert trace["result"] == "TRACE EQUAL"
        assert (
            hashlib.sha256((ROOT / trace["fixture"]).read_bytes()).hexdigest()
            == trace["sha256"]
        )


def test_every_chain_phase_belongs_to_a_row():
    chain = RECEIPT_VALUE["pi_chain"]
    used = {p["phase"] for row in ROWS.values() for p in row["pi_phases"]}
    assert used == set(chain["phases"])
    traces = {t["case"] for row in ROWS.values() for t in row["reference_traces"]}
    assert traces == set(chain["reference_traces"])
    assert set(chain["attested_in_fresh_process"]) <= used


@pytest.mark.parametrize("pid", list(ROWS))
def test_every_in_scope_bridge_row_is_named(pid):
    expected = sorted(
        u["id"]
        for u in INVENTORY_VALUE["bridge"]
        if u["disposition"] == "included" and pid in u["p"]
    )
    assert sorted(ROWS[pid]["bridge"]) == expected


@pytest.mark.parametrize("pid", list(ROWS))
def test_deferred_cells_name_a_later_slice(pid):
    for deferred in ROWS[pid]["deferred"]:
        assert deferred["slice"] in {"DE45e", "DE45g", "DE45h"}, deferred
        assert deferred["item"], deferred


def test_every_preregistered_de45d_cut_point_is_covered_on_its_kill_backends():
    protocol = INVENTORY_VALUE["preregistration"]["process_protocol"]
    kill = set(protocol["kill_backends"]) | set(
        protocol["kill_backends_extra"].get("DE45d", [])
    )
    covered = {(c["id"], c["point"]): c for c in RECEIPT_VALUE["cuts"]}
    assert len(covered) == len(RECEIPT_VALUE["cuts"])
    wanted = {
        (cut["id"], point)
        for cut in INVENTORY_VALUE["preregistration"]["cuts"]
        if "DE45d" in cut["slices"]
        for point in cut["points"]
    }
    assert set(covered) == wanted
    for key, cut in covered.items():
        assert kill <= set(cut["backends"]), key
        assert cut["tests"] and cut["observed"], key
        if cut.get("coverage", "complete") != "complete":
            assert cut["coverage"] in {"partial", "related"}, key
            assert "open" in cut["open"], key
            assert cut["slice"] in {"DE45e", "DE45g", "DE45h"}, key
        for reference in cut["tests"]:
            _assert_exists(reference)


def test_every_privacy_inspection_and_sentinel_target_is_covered():
    prereg = INVENTORY_VALUE["preregistration"]["privacy_sentinels"]
    privacy = RECEIPT_VALUE["privacy"]
    assert prereg["slice"] == "DE45d"
    assert [item["item"] for item in privacy["inspect"]] == prereg["inspect"]
    for item in privacy["inspect"]:
        assert item["observed"] and item["tests"], item
        for reference in item["tests"]:
            _assert_exists(reference)
    cells = {(cell["target"], cell["sentinel"]): cell for cell in privacy["absent"]}
    assert len(cells) == len(privacy["absent"])
    assert set(cells) == {
        (target, sentinel)
        for target in prereg["absent_from"]
        for sentinel in prereg["sentinels"]
    }
    for cell in cells.values():
        assert cell["observed"] and cell["tests"], cell
        for reference in cell["tests"]:
            _assert_exists(reference)
    # The receipt binds the planted strings by digest, so the evidence holds
    # no sentinel itself; they are the privacy test's synthetic constants.
    assert privacy["planted_sha256"] == {
        name: hashlib.sha256(value.encode()).hexdigest()
        for name, value in PLANTED.items()
    }
