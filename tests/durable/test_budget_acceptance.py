"""DE45g: the budgets and acceptance receipt.

The driver ``scripts/durable_budget_acceptance.py`` runs the count and
absolute-ceiling cells of the DE45g table and compares the relative time/RSS
cells with DE45a2's same-host baselines. The recorded raw samples are
``tests/fixtures/durable/budget-acceptance-v1.samples.jsonl`` (count and
ceiling cells) and ``budget-acceptance-v1.candidate.samples.jsonl`` (DE45a2
candidate samples, empty until a quiet window); the receipt is
``budget-acceptance-v1.json``. These tests pin the status rules, that the
receipt is exactly the aggregate of the samples under the frozen workload
digest, that every DE45g row, relative cell and pending item is in it, and
that the workloads detect what they measure at a small size.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/durable"
SAMPLES = FIXTURES / "budget-acceptance-v1.samples.jsonl"
CANDIDATES = FIXTURES / "budget-acceptance-v1.candidate.samples.jsonl"
BASELINES = FIXTURES / "budget-baselines-v1.json"
RECEIPT = FIXTURES / "budget-acceptance-v1.json"
# The frozen DE45g workloads (cells, limits, the DE45a2 cell digests and the
# pending items). A change needs a new spec decision and new samples.
WORKLOAD_DIGEST = (
    "sha256:b2839e7efd45af2875e73a28de87b08e7d5c4766d765abd8307669bab86b88a7"
)


def _driver() -> Any:
    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "durable_budget_acceptance", ROOT / "scripts/durable_budget_acceptance.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


drv = _driver()
base = drv.base


def load(one: float) -> dict[str, Any]:
    return {"at": "t", "uptime": "u", "load_1m": one, "load_5m": 0.0, "load_15m": 0.0}


def sample(cell: str, metrics: dict[str, Any], before: float = 0.5) -> dict[str, Any]:
    return {
        "schema": drv.SCHEMA,
        "cell": cell,
        "workload_digest": drv.cell_digest(cell),
        "build": {"src_tree": "t", "based_on": drv.BASED_ON},
        "machine": {"host": "h"},
        "heavy_slot": {"slot": None, "pool": None},
        "load_before": load(before),
        "load_after": load(before),
        "loaded": before > base.NOISY_LOAD,
        "exit": 0,
        "peak_rss_bytes": 1,
        "cpu_s": 1.0,
        "wall_s": 1.0,
        "metrics": metrics,
    }


def de27f_metrics(read_s: float = 0.01, rows: int = 1) -> dict[str, Any]:
    tails = drv.DE27F_TAILS["memory"]
    return {
        "reads_s": {"replay tail 0": read_s},
        "seed_s": {},
        "values": {
            "replay": {str(t): t for t in tails},
            "ancient": drv.DE27F_SEGMENT,
            "recent": 2 * drv.DE27F_SEGMENT,
            "fork_page": drv.DE27F_PAGE,
            "fork_head": True,
            "long_tail_first_rows": drv.DE27F_LONG_TAIL,
            "long_tail_rows_per_append": [rows] * drv.DE27F_APPENDS,
            "long_tail_equals_whole": True,
        },
    }


def test_a_ceiling_cell_that_fails_only_on_time_under_load_is_retry_quiet() -> None:
    slow = de27f_metrics(read_s=9.0)
    assert drv.sample_status(sample("de27f-reads/memory", slow, 3.0))[0] == (
        "retry-quiet"
    )
    # The same time failure on a quiet host stands.
    assert drv.sample_status(sample("de27f-reads/memory", slow, 0.5))[0] == "failed"
    # A count failure is never excused by load.
    rows = de27f_metrics(rows=2)
    assert drv.sample_status(sample("de27f-reads/memory", rows, 3.0))[0] == "failed"
    assert drv.sample_status(sample("de27f-reads/memory", de27f_metrics(), 3.0))[0] == (
        "passed"
    )


def test_a_failure_stands_and_a_later_pass_clears_only_retry_quiet() -> None:
    cell = "de27f-reads/memory"
    loaded_slow = sample(cell, de27f_metrics(read_s=9.0), 3.0)
    quiet_pass = sample(cell, de27f_metrics(), 0.5)
    quiet_slow = sample(cell, de27f_metrics(read_s=9.0), 0.5)
    assert drv._check_cell_entry(cell, [loaded_slow])["status"] == "retry-quiet"
    assert drv._check_cell_entry(cell, [loaded_slow, quiet_pass])["status"] == "passed"
    entry = drv._check_cell_entry(cell, [quiet_pass, quiet_slow])
    assert entry["status"] == "failed" and entry["sample_index"] == 1
    assert drv._check_cell_entry(cell, [])["status"] == "not-run"
    failed_run = {**quiet_pass, "exit": 1, "error": "boom"}
    del failed_run["metrics"]
    assert drv._check_cell_entry(cell, [failed_run])["status"] == "failed"


def test_checks_are_recomputed_from_raw_values_and_loaded_must_match_the_load() -> None:
    cell = "de27f-reads/memory"
    lying = sample(cell, de27f_metrics(), 0.5)
    lying["loaded"] = True
    with pytest.raises(ValueError, match="loaded flag"):
        drv._check_cell_entry(cell, [lying])
    other = sample(cell, de27f_metrics(), 0.5)
    other["workload_digest"] = "sha256:other"
    with pytest.raises(ValueError, match="workload digest"):
        drv._check_cell_entry(cell, [other])


def relative_sample(cell: str, p95: float, rss: int, host: str = "atlas") -> Any:
    return {
        "cell": cell,
        "workload_digest": base.cell_digest(cell),
        "noisy": False,
        "overlap": False,
        "heavy_slot": {"slot": "1", "held_at_start": [], "started_during": []},
        "load_before": {"at": "2026-12-01T00:00:00Z", "load_1m": 0.5},
        "load_after": {"at": "2026-12-01T00:00:00Z", "load_1m": 0.5},
        "machine": {"host": host},
        "exit": 0,
        "peak_rss_bytes": rss,
        "metrics": {"p95_s": p95},
    }


BASE = {
    "build": {"commit": "ae866625"},
    "machine": {"host": "atlas"},
    "cells": {
        "fanout-reopen/sqlite/32": {
            "status": "baseline",
            "baseline": {"p95_s": 1.0, "peak_rss_bytes": 100},
            "limits": {"p95_s": 1.25, "peak_rss_bytes": 125},
        },
        "de28f-publication/sqlite/16mib": {"status": "pending-quiet", "baseline": None},
    },
}


def test_a_relative_cell_compares_five_quiet_candidate_samples_on_the_same_host() -> (
    None
):
    cell = next(c for c in base.CELLS if c["id"] == "fanout-reopen/sqlite/32")
    entry = drv._relative_entry(cell, BASE, [])
    assert entry["status"] == "pending-quiet" and "quiet candidate" in entry["needs"]
    fast = [relative_sample(cell["id"], 1.1, 110) for _ in range(5)]
    assert drv._relative_entry(cell, BASE, fast)["status"] == "passed"
    # Samples of another host never count.
    studio = [relative_sample(cell["id"], 1.1, 110, "studio") for _ in range(5)]
    entry = drv._relative_entry(cell, BASE, studio)
    assert entry["status"] == "pending-quiet" and entry["other_host"] == 5
    # A failed first set needs one full repeat set; the second decides.
    slow = [relative_sample(cell["id"], 2.0, 110) for _ in range(5)]
    assert drv._relative_entry(cell, BASE, slow)["status"] == "repeat-due"
    assert drv._relative_entry(cell, BASE, slow + fast)["status"] == "passed"
    entry = drv._relative_entry(cell, BASE, slow + slow)
    assert entry["status"] == "failed" and len(entry["sets"]) == 2
    rss = [relative_sample(cell["id"], 1.0, 200) for _ in range(10)]
    assert drv._relative_entry(cell, BASE, rss)["status"] == "failed"


def test_a_relative_cell_without_a_baseline_stays_pending_quiet() -> None:
    cell = next(c for c in base.CELLS if c["id"] == "de28f-publication/sqlite/16mib")
    candidates = [relative_sample(cell["id"], 0.1, 1) for _ in range(5)]
    entry = drv._relative_entry(cell, BASE, candidates)
    assert entry["status"] == "pending-quiet" and "DE45a2 baseline" in entry["needs"]


def test_every_check_cell_belongs_to_a_row_and_has_its_own_digest() -> None:
    assert set(drv.ROWS) == {c["row"] for c in drv.CHECK_CELLS.values()}
    digests = {drv.cell_digest(c) for c in drv.CHECK_CELLS}
    assert len(digests) == len(drv.CHECK_CELLS)
    assert set(drv.WORKLOAD_FUNCTIONS) == set(drv.EVALUATIONS)
    assert {c.split("/")[0] for c in drv.CHECK_CELLS} == set(drv.WORKLOAD_FUNCTIONS)
    assert set(drv.RELATIVE_ROWS) == set(base.WORKLOADS)
    assert set(drv.PENDING_ROWS) == set(base.PENDING)


def test_the_workload_digest_is_frozen() -> None:
    assert drv.workload_digest() == WORKLOAD_DIGEST


def test_the_recorded_receipt_is_the_aggregate_of_the_recorded_samples() -> None:
    assert drv.check(SAMPLES, CANDIDATES, BASELINES, RECEIPT) == []


def test_the_receipt_has_one_row_per_workload_and_every_cell() -> None:
    receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    rows = {row["id"]: row for row in receipt["rows"]}
    assert list(rows) == list(drv.ROWS)
    cells = {c["id"]: c for row in receipt["rows"] for c in row["cells"]}
    assert set(cells) == set(drv.CHECK_CELLS) | {c["id"] for c in base.CELLS}
    for cell_id in drv.CHECK_CELLS:
        entry = cells[cell_id]
        assert entry["status"] in ("passed", "failed", "retry-quiet"), cell_id
        for key in ("host", "machine", "load_1m", "peak_rss_bytes", "raw", "checks"):
            assert key in entry, (cell_id, key)
    # Nothing relative is measured on studio, and nothing is invented.
    for cell in base.CELLS:
        entry = cells[cell["id"]]
        assert entry["status"] == "pending-quiet", cell["id"]
        assert entry["candidate_samples"] == 0
        assert entry["baseline_host"] == "atlas"
    pending = {p["id"]: p for row in receipt["rows"] for p in row["pending"]}
    pending |= {p["id"]: p for p in receipt["pending"]}
    assert set(pending) == set(base.PENDING)
    assert all(p["owner"] and p["status"] == "pending" for p in pending.values())


def test_each_named_finding_points_at_a_failed_cell() -> None:
    receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    for name, finding in receipt["findings"].items():
        assert "failed" in finding["statuses"].values(), name


def test_a_changed_sample_fails_the_check(tmp_path: Path) -> None:
    lines = SAMPLES.read_text(encoding="utf-8").splitlines()
    changed = json.loads(lines[0])
    changed["peak_rss_bytes"] += 1
    altered = tmp_path / "samples.jsonl"
    altered.write_text("\n".join([json.dumps(changed), *lines[1:]]) + "\n")
    problems = drv.check(altered, CANDIDATES, BASELINES, RECEIPT)
    assert problems and all("differs" in p for p in problems)


# -- the workloads at a small size -------------------------------------------------


@pytest.fixture
def checkout_src() -> None:
    base.use_checkout_src(base._src())


def test_the_idle_workload_counts_added_rows_and_releases_on_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    monkeypatch.setattr(drv, "U19_IDLE", (1, 9))
    monkeypatch.setattr(drv, "U19_KEPT", 2)
    m = drv.u19_idle("memory", tmp_path)
    checks = {c["name"]: c for c in drv.evaluate_u19_idle(m, {})}
    added = checks["9 idle: added rows over 1 idle"]
    # Every scheduler transaction pages through every conversation (DE45g-F2).
    assert added["value"] > 0 and not added["ok"]
    for key in ("1", "9"):
        assert checks[f"{key} idle: contexts after expiry"]["ok"]
        for name in drv.RETAINED_AFTER_CLOSE:
            assert checks[f"{key} idle: {name} after close"]["ok"], name


def test_the_retention_workload_compares_zero_and_default_views(
    tmp_path: Path, checkout_src: None
) -> None:
    m = drv.de27f_retention("sqlite", tmp_path)
    assert all(c["ok"] for c in drv.evaluate_de27f_retention(m, {}))
    assert m["kept_after_idle"] == {"retention-0": 0, "retention-600000": 1}
    # The reopened read sees the same view as the first ones.
    assert len(set(map(len, drv._RETENTION_VIEWS["retention-0"]))) == 2


def test_the_retention_check_sees_a_differing_view() -> None:
    m = {
        "view_differences": 1,
        "kept_after_idle": {"retention-0": 0},
        "reads": {"a": 3, "b": 3},
    }
    failed = [c for c in drv.evaluate_de27f_retention(m, {}) if not c["ok"]]
    assert [c["name"] for c in failed] == ["zero and default retention views differ"]


def test_the_output_windows_stay_within_their_caps(
    monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    monkeypatch.setattr(drv, "OUTPUT_STREAMS_MIB", (1, 2))
    m = drv.output_caps()
    limits = drv.CHECK_CELLS["output-caps/none"]["limits"]
    assert all(c["ok"] for c in drv.evaluate_output(m, limits))
    over = copy.deepcopy(m)
    over["streams"]["1"]["windows"]["tail"]["max_text_bytes"] = 50 * 1024 + 1
    assert not all(c["ok"] for c in drv.evaluate_output(over, limits))
    grows = copy.deepcopy(m)
    first = grows["streams"]["1"]["windows"]["executor"]["traced_peak_bytes"]
    grows["streams"]["2"]["windows"]["executor"]["traced_peak_bytes"] = 2 * first
    failed = [c["name"] for c in drv.evaluate_output(grows, limits) if not c["ok"]]
    assert failed == ["executor: traced memory does not grow with the stream"]


def test_the_progress_workload_commits_one_partial_per_chunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    monkeypatch.setattr(drv, "PROGRESS_CHUNKS", (60, 120))
    monkeypatch.setattr(drv, "PROGRESS_GENERATION_CHUNKS", (4, 8))
    monkeypatch.setattr(drv, "PROGRESS_RUNS", 1)
    m = drv.progress_linearity("memory", tmp_path)
    limits = drv.CHECK_CELLS["progress-linearity/memory"]["limits"]
    checks = {c["name"]: c for c in drv.evaluate_progress(m, limits)}
    for path in ("generation", "tool"):
        runs = m["paths"][path]
        for key, (run,) in runs.items():
            assert run["final_ok"] and run["held_after_end"] == 0, (path, key)
            assert run["progress_commits"] >= run["chunks"], (path, key)
        largest = (
            f"{path}: largest progress commit at 2x chunks over 1x (no prior copy)"
        )
        assert checks[largest]["ok"], checks[largest]
    # 60 and 120 tool chunks do not fill the 50 KiB output window, so only the
    # generation's byte ratio is linear at this size (the cell uses 1,000).
    ratio = checks["generation: encoded progress bytes ratio for 2x chunks (median)"]
    assert ratio["ok"], ratio
    assert checks["generation of 60 chunks (preregistered) completes"]["ok"]


def test_a_generation_past_the_message_cap_faults_explicitly(
    tmp_path: Path, checkout_src: None
) -> None:
    """DE45g-F3: 300 KiB of streamed text passes the 262,144-character cap of
    an assistant message; the generation faults, no answer is invented."""
    rig = drv._ProgressRig("memory", tmp_path)
    try:
        run = drv._progress_run(rig, "generation", 300, False)
    finally:
        rig.close()
    assert run["outcome"]["status"] == "faulted"
    assert not run["final_ok"] and run["entry_kinds"] == ["pi.user"]


def test_the_bench_chunk_is_one_kib_of_numbered_bench_lines() -> None:
    chunk = drv.bench_chunk(41)
    assert len(chunk.encode()) == drv.PROGRESS_CHUNK_BYTES and chunk.endswith("\n")
    assert chunk.startswith(f"Line 41: {drv.PI_BENCH_LINE}: {41 * 7919:x}\n")


def test_the_fanout_workload_runs_each_task_once_per_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    monkeypatch.setattr(drv, "FANOUT_REOPENS", 2)
    m = drv.fanout_counts(4, tmp_path)
    assert all(c["ok"] for c in drv.evaluate_fanout(m, {}))
    doubled = copy.deepcopy(m)
    doubled["reopens"][1]["max_runs_per_task"] = 2
    assert not all(c["ok"] for c in drv.evaluate_fanout(doubled, {}))
