"""DE45f: the group-commit probe driver, its decision rule and its receipt."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _driver() -> Any:
    spec = importlib.util.spec_from_file_location(
        "durable_group_commit_probe", ROOT / "scripts/durable_group_commit_probe.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


probe = _driver()
native = sys.modules["durable_group_commit_native"]
SAMPLES = ROOT / "tests/fixtures/durable/group-commit-d1-v1.samples.jsonl"
RESULT = ROOT / "tests/fixtures/durable/group-commit-d1-v1.json"


def test_intervals_merge_and_intersect_without_counting_overlap_twice():
    merged = native.union([(0.0, 2.0), (1.0, 3.0), (5.0, 6.0), (4.0, 4.0)])
    assert merged == [(0.0, 3.0), (5.0, 6.0)]
    assert native.length(merged) == 4.0
    assert native.intersect(merged, [(2.0, 5.5)]) == [(2.0, 3.0), (5.0, 5.5)]


def test_cells_cover_the_grid_once_with_the_decisive_cells_first():
    cells = probe.cells()
    assert cells[:2] == list(probe.DECISIVE)
    assert len(cells) == len(set(cells)) == 2 * 5 * 4 * 2
    assert probe.parse_cell("three-tools/sqlite/20ms/128") == (
        "three-tools",
        "sqlite",
        20,
        128,
    )
    with pytest.raises(SystemExit):
        probe.parse_cell("one-tool/sqlite/2ms/32")


def run(
    engine: str, k: int, rate: float, *, wait: float = 0.0, batch: str = "1"
) -> dict:
    metrics: dict[str, Any] = {
        "completed_runs": 32,
        "elapsed_s": 32 / rate,
        "commits": 320,
        "run_latency_s": [0.1] * 32,
        "cold_s": 0.1,
        "storage_calls": {"commit": 320, "read": 10},
        "storage_time_s": 0.01,
        "batch_histogram": {batch: 320},
        "tool_results": 32,
    }
    if engine == "pipy-d1":
        metrics.update(
            storage_line_wait_s=wait * 32,
            line_wait_s=wait * 32,
            run_time_s=32.0,
            line_tickets=640,
        )
    return {
        "k": k,
        "engine": engine,
        "exit": 0,
        "cpu_s": 1.0,
        "peak_rss_bytes": 1,
        "metrics": metrics,
    }


def sample(
    cell: str, grouped: list[float], wait: float, serial_batch: str = "1"
) -> dict:
    runs = []
    for k in range(0, 6):
        g = grouped[k - 1] if k else 1.0
        runs += [
            run("pi-grouped", k, 100.0 * (1 + g)),
            run("pi-serial", k, 100.0, batch=serial_batch),
            run("pipy-d1", k, 2.0, wait=wait),
        ]
    load = {"load_1m": 0.5, "at": "2026-12-14T00:00:00Z"}
    return {
        "cell": cell,
        "workload_digest": probe.workload_digest(),
        "noisy": False,
        "overlap": False,
        "start_load_ok": True,
        "load_before": load,
        "load_after": load,
        "heavy_slot": {
            "slot": "slot-0.lock",
            "held_at_start": [],
            "started_during": [],
            "held_at_end": [],
            "unproven": [],
        },
        "runs": runs,
    }


def decisions(samples: list[dict]) -> list[dict]:
    return probe.aggregate(samples)["decisions"]


def test_the_rule_retains_d1_when_pipy_waits_little_whatever_pis_gain():
    cells = [sample(c, [0.5] * 5, wait=0.01) for c in probe.DECISIVE]
    result = probe.aggregate(cells)
    assert [d["qualifies"] for d in result["decisions"]] == [False, False]
    assert result["verdict"] == "retain-d1-if-budgets-pass"


def test_one_qualifying_workload_replaces_d1():
    cells = [
        sample(probe.DECISIVE[0], [0.5] * 5, wait=0.3),
        sample(probe.DECISIVE[1], [0.0] * 5, wait=0.3),
    ]
    result = probe.aggregate(cells)
    assert [d["qualifies"] for d in result["decisions"]] == [True, False]
    assert result["verdict"] == "replace-d1"


def test_a_median_gain_with_three_pairs_needs_a_second_set_which_decides():
    first = sample(probe.DECISIVE[0], [0.3, 0.3, 0.3, 0.1, 0.1], wait=0.3)
    other = sample(probe.DECISIVE[1], [0.0] * 5, wait=0.3)
    assert decisions([first, other])[0]["status"] == "repeat-pending"
    assert probe.aggregate([first, other])["verdict"] == "open"
    second = sample(probe.DECISIVE[0], [0.1] * 5, wait=0.3)
    found = decisions([first, other, second])[0]
    assert (found["set"], found["qualifies"]) == (2, False)


def test_a_control_with_grouped_batches_cannot_qualify():
    cells = [sample(c, [0.5] * 5, wait=0.3, serial_batch="2") for c in probe.DECISIVE]
    result = probe.aggregate(cells)
    assert [d["status"] for d in result["decisions"]] == ["invalid-control"] * 2
    assert result["verdict"] == "open"


def test_an_incomplete_sample_does_not_count():
    cells = [sample(c, [0.5] * 5, wait=0.01) for c in probe.DECISIVE]
    cells[0]["runs"] = [r for r in cells[0]["runs"] if r["engine"] != "pipy-d1"]
    result = probe.aggregate(cells)
    assert result["cells"][probe.DECISIVE[0]]["status"] == "pending-quiet"
    assert result["verdict"] == "open"


def test_samples_that_do_not_count_leave_the_cell_pending():
    noisy = sample(probe.DECISIVE[0], [0.5] * 5, wait=0.3)
    noisy["noisy"] = True
    noisy["load_after"] = {"load_1m": 2.5, "at": "2026-12-14T00:00:00Z"}
    result = probe.aggregate([noisy])
    assert result["cells"][probe.DECISIVE[0]]["status"] == "pending-quiet"
    assert result["verdict"] == "open"
    lying = copy.deepcopy(noisy)
    lying["noisy"] = False
    with pytest.raises(ValueError, match="noisy flag"):
        probe.aggregate([lying])


def test_the_recorded_result_is_the_aggregate_of_the_recorded_samples():
    expected = probe.aggregate(probe.load(SAMPLES))
    assert json.loads(RESULT.read_text(encoding="utf-8")) == json.loads(
        json.dumps(expected, sort_keys=True)
    )


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_the_native_probe_completes_one_interaction_per_conversation(backend):
    done = subprocess.run(
        [sys.executable, "-I", str(probe.NATIVE), "three-tools", "2", "0", backend],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    metrics = json.loads(done.stdout)
    assert (metrics["completed_runs"], metrics["tool_results"], metrics["answers"]) == (
        2,
        6,
        2,
    )
    assert set(metrics["batch_sizes"]) == {1}  # D1: one batch per call
    assert metrics["line_tickets"] > 0


def test_an_invalid_first_control_cannot_trigger_a_deciding_repeat():
    first = sample(
        probe.DECISIVE[0], [0.3, 0.3, 0.3, 0.1, 0.1], wait=0.3, serial_batch="2"
    )
    second = sample(probe.DECISIVE[0], [0.5] * 5, wait=0.3)
    other = sample(probe.DECISIVE[1], [0.0] * 5, wait=0.3)
    result = probe.aggregate([first, other, second])
    assert result["decisions"][0]["status"] == "invalid-control"
    assert result["verdict"] == "open"
