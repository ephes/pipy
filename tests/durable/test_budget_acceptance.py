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
import os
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
# The frozen DE45g workloads as DE45g7 extended them (cells, limits, the
# DE45a2 cell digests, the two journal-delivery cells and the pending
# items). A change needs a new spec decision and new samples.
WORKLOAD_DIGEST = (
    "sha256:5bac6d7753efc7dae3fc1b05637a019e02af68bf2b36de461444c90cac46a8cd"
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


def test_a_de03d1_timing_ceiling_under_load_is_retry_quiet_not_failed() -> None:
    mode = {
        "seed_s": 0.1,
        "read_s": 9.0,
        "open_s": 0.01,
        "write_samples_s": [],
        "database_bytes": 1,
        "wal_bytes": 1,
        "integrity": [["ok"]],
    }
    timing = {
        "exit": 1,
        "verify_error": "Practical timing ceiling exceeded",
        "modes": {"clean": mode, "unclean": mode},
    }
    cell = "de03d1/sqlite"
    assert drv.sample_status(sample(cell, timing, 3.0))[0] == "retry-quiet"
    assert drv.sample_status(sample(cell, timing, 0.5))[0] == "failed"
    readback = {**timing, "verify_error": "Wrong process exit"}
    readback["modes"] = {"clean": {**mode, "read_s": 0.01}, "unclean": mode}
    assert drv.sample_status(sample(cell, readback, 3.0))[0] == "failed"
    # Both modes must be recorded.
    clean = {**mode, "read_s": 0.01}
    clean_only = {"exit": 0, "verify_error": "", "modes": {"clean": clean}}
    assert drv.sample_status(sample(cell, clean_only, 0.5))[0] == "failed"
    # A recorded integrity failure is a count failure even beside a slow read.
    malformed = {
        **timing,
        "modes": {"clean": {**mode, "integrity": [["bad"]]}, "unclean": mode},
    }
    assert drv.sample_status(sample(cell, malformed, 3.0))[0] == "failed"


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
    # A sample of an earlier revision is skipped only with its reason, and
    # only when its digest is not the current one.
    old = {**other, "superseded": "workload revised"}
    assert drv._check_cell_entry(cell, [old])["status"] == "not-run"
    with pytest.raises(ValueError, match="without a reason"):
        drv._check_cell_entry(cell, [{**other, "superseded": " "}])
    current = sample(cell, de27f_metrics(read_s=9.0), 0.5)
    with pytest.raises(ValueError, match="current digest is superseded"):
        drv._check_cell_entry(cell, [{**current, "superseded": "hide it"}])


def relative_sample(
    cell: str, p95: float, rss: int, host: str = "atlas", build: str = "c1"
) -> Any:
    return {
        "cell": cell,
        "build": {"commit": build},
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
            "workload_digest": base.cell_digest("fanout-reopen/sqlite/32"),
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


def test_a_relative_set_never_mixes_builds_or_uses_a_stale_baseline() -> None:
    cell = next(c for c in base.CELLS if c["id"] == "fanout-reopen/sqlite/32")
    old = [relative_sample(cell["id"], 1.1, 110, build="c0") for _ in range(3)]
    new = [relative_sample(cell["id"], 1.1, 110, build="c1") for _ in range(2)]
    entry = drv._relative_entry(cell, BASE, old + new)
    assert entry["status"] == "pending-quiet"
    assert (entry["quiet"], entry["other_build"]) == (2, 3)
    assert entry["candidate_build"] == {"commit": "c1"}
    new += [relative_sample(cell["id"], 1.1, 110, build="c1") for _ in range(3)]
    assert drv._relative_entry(cell, BASE, old + new)["status"] == "passed"
    stale: dict[str, Any] = copy.deepcopy(BASE)
    stale["cells"][cell["id"]]["workload_digest"] = "sha256:obsolete"
    entry = drv._relative_entry(cell, stale, new)
    assert entry["status"] == "pending-quiet"
    assert entry["baseline_status"] == "stale-digest"
    # Samples that name no build never count.
    for nameless in (None, "", {"commit": None, "src_tree": None}, {}):
        unnamed = [{**s, "build": nameless} for s in new]
        entry = drv._relative_entry(cell, BASE, unnamed)
        assert entry["status"] == "pending-quiet" and entry["quiet"] == 0
    # A commit string never shares an identity with a mapping.
    mapping = [relative_sample(cell["id"], 1.1, 110, build="c9") for _ in range(3)]
    text = base.canonical({"commit": "c9"})
    as_text = [{**s, "build": text} for s in mapping[:2]]
    entry = drv._relative_entry(cell, BASE, mapping + as_text)
    assert entry["status"] == "pending-quiet" and entry["quiet"] == 2
    # A candidate of the current digest is never superseded.
    hidden = [*old, {**new[-1], "superseded": "newest build"}]
    with pytest.raises(ValueError, match="current digest is superseded"):
        drv._relative_entry(cell, BASE, hidden)


def test_a_relative_cell_without_a_baseline_stays_pending_quiet() -> None:
    cell = next(c for c in base.CELLS if c["id"] == "de28f-publication/sqlite/16mib")
    candidates = [relative_sample(cell["id"], 0.1, 1) for _ in range(5)]
    entry = drv._relative_entry(cell, BASE, candidates)
    assert entry["status"] == "pending-quiet" and "DE45a2 baseline" in entry["needs"]


WASI = "wasi-journal-reopen/sqlite/1000"
WASI_BASE = {
    "build": {"commit": "ae866625"},
    "machine": {"host": "atlas"},
    "cells": {
        WASI: {
            "status": "baseline",
            "workload_digest": base.cell_digest(WASI),
            "baseline": {"p95_s": 30.0, "peak_rss_bytes": 1000},
            "limits": {"p95_s": 37.5, "peak_rss_bytes": 1250},
        }
    },
}


def test_the_wasi_cells_take_the_relative_rule_with_the_paired_repeat() -> None:
    """DE45g7: the journal-delivery cells are relative cells of the fanout
    row; 1.25x of the baseline on the same host, a failed first set needs a
    second full set, which decides."""
    cells = {c["id"]: c for c in base.CELLS}
    for size in (100, 1_000):
        cell_id = f"wasi-journal-reopen/sqlite/{size}"
        assert drv.RELATIVE_ROWS[cells[cell_id]["workload"]] == "fanout-wasi"
    cell = cells[WASI]
    # No baseline yet: pending-quiet whatever the candidates say.
    fast = [relative_sample(WASI, 30.0, 1000) for _ in range(5)]
    entry = drv._relative_entry(cell, {**WASI_BASE, "cells": {}}, fast)
    assert entry["status"] == "pending-quiet" and "DE45a2 baseline" in entry["needs"]
    assert drv._relative_entry(cell, WASI_BASE, fast[:4])["status"] == "pending-quiet"
    assert drv._relative_entry(cell, WASI_BASE, fast)["status"] == "passed"
    # The limit is inclusive; one more step over it fails the set.
    edge = [relative_sample(WASI, 37.5, 1250) for _ in range(5)]
    assert drv._relative_entry(cell, WASI_BASE, edge)["status"] == "passed"
    slow = [relative_sample(WASI, 37.6, 1000) for _ in range(5)]
    assert drv._relative_entry(cell, WASI_BASE, slow)["status"] == "repeat-due"
    assert drv._relative_entry(cell, WASI_BASE, slow + fast)["status"] == "passed"
    heavy = [relative_sample(WASI, 30.0, 1251) for _ in range(5)]
    entry = drv._relative_entry(cell, WASI_BASE, slow + heavy)
    assert entry["status"] == "failed" and len(entry["sets"]) == 2
    # Noisy candidates never count.
    noisy = [
        {**s, "noisy": True, "load_after": {"at": "t", "load_1m": 3.0}} for s in fast
    ]
    assert drv._relative_entry(cell, WASI_BASE, noisy)["quiet"] == 0


def test_the_receipt_records_the_wasi_cells() -> None:
    receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    (row,) = [row for row in receipt["rows"] if row["id"] == "fanout-wasi"]
    cells = {c["id"]: c for c in row["cells"]}
    for size in (100, 1_000):
        entry = cells[f"wasi-journal-reopen/sqlite/{size}"]
        assert entry["kind"] == "relative"
        assert entry["size"] == {"journal_deliveries": size}
    # DE45q6: the 100 cell has its baseline and passes its first set.
    hundred = cells["wasi-journal-reopen/sqlite/100"]
    assert hundred["baseline_status"] == "baseline"
    assert hundred["status"] == "passed" and hundred["quiet"] >= 5
    assert hundred["sets"][0]["passed"]
    # The 1,000 cell waits for its baseline (fewer than five quiet samples):
    # no candidate sample is taken before it.
    thousand = cells["wasi-journal-reopen/sqlite/1000"]
    assert thousand["status"] == "pending-quiet"
    assert thousand["baseline_status"] == "pending-quiet"
    assert thousand["candidate_samples"] == 0
    assert [p["id"] for p in row["pending"]] == ["DE38"]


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
    # A relative cell is decided only from its baseline host's samples; one
    # without five quiet samples of one build there stays pending-quiet.
    for cell in base.CELLS:
        entry = cells[cell["id"]]
        assert entry["baseline_host"] == "atlas"
        assert entry["status"] in ("pending-quiet", "passed", "repeat-due", "failed")
        if entry["status"] != "pending-quiet":
            assert entry["quiet"] >= base.SAMPLES_PER_CELL, cell["id"]
    pending = {p["id"]: p for row in receipt["rows"] for p in row["pending"]}
    pending |= {p["id"]: p for p in receipt["pending"]}
    assert set(pending) == set(base.PENDING)
    assert all(p["owner"] and p["status"] == "pending" for p in pending.values())


def _unaccepted_failures(
    cell_id: str, accepted: set[str], samples: list[dict[str, Any]]
) -> list[tuple[int, set[str]]]:
    """Each current sample of the cell that fails, with the failing checks
    an accepted limit does not cover (a failed run counts as uncovered)."""
    found = []
    for index, sample in enumerate(samples):
        if sample["cell"] != cell_id or drv._superseded(cell_id, sample):
            continue
        status, checks = drv.sample_status(sample)
        if status != "failed":
            continue
        failing = {c["name"] for c in checks if not c["ok"]}
        if not failing or not failing <= accepted:
            found.append((index, failing - accepted))
    return found


def test_a_second_failing_sample_of_an_accepted_cell_is_not_hidden() -> None:
    samples = drv._load(SAMPLES)
    cell = "progress-linearity/memory"
    accepted = {"generation: producer CPU ratio for 2x chunks (median)"}
    assert not _unaccepted_failures(cell, accepted, samples)
    quiet = [
        s
        for s in samples
        if s["cell"] == cell
        and not drv._superseded(cell, s)
        and drv.sample_status(s)[0] == "failed"
    ]
    later = copy.deepcopy(quiet[-1])
    later["metrics"]["paths"]["generation"]["1000"][0]["final_ok"] = False
    found = _unaccepted_failures(cell, accepted, [*samples, later])
    assert [i for i, _ in found] == [len(samples)]
    assert any("final bytes" in name for name in found[0][1])


def test_each_named_finding_points_at_a_failed_cell_until_closed() -> None:
    receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
    samples = drv._load(SAMPLES)
    accepted: dict[str, set[str]] = {}
    for finding in receipt["findings"].values():
        if finding.get("accepted"):
            for cid in finding["cells"]:
                accepted.setdefault(cid, set()).update(finding["accepted_checks"])
    for name, finding in receipt["findings"].items():
        statuses = set(finding["statuses"].values())
        if finding.get("accepted"):
            # An accepted limit (DE45g4: F4) closes with a documented
            # envelope; its cells keep their preregistered checks, and it
            # names the checks it covers.
            assert "closed" in finding and None not in statuses, name
            assert finding["accepted_checks"], name
        elif "closed" in finding:  # a repair slice re-ran its cells (DE45g2)
            # Its cells pass, or fail only on time under load (DE45g3: F3's
            # cells carry F4's open time ratio), or fail on a quiet host only
            # on the checks an accepted limit names (DE45q: F4's generation
            # CPU ratio); any other failing check still fails the receipt.
            for cid, status in finding["statuses"].items():
                if status in {"passed", "retry-quiet"}:
                    continue
                assert status == "failed" and cid in accepted, (name, cid)
                # Every failed current sample, not only the one the receipt
                # shows, may fail the accepted checks only.
                assert not _unaccepted_failures(cid, accepted[cid], samples), (
                    name,
                    cid,
                )
        else:
            # An open finding is a failure, or a time failure under load.
            assert statuses & {"failed", "retry-quiet"}, name


def test_a_changed_sample_fails_the_check(tmp_path: Path) -> None:
    lines = SAMPLES.read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if '"superseded"' not in line)
    changed = json.loads(lines[first])
    changed["peak_rss_bytes"] += 1
    lines[first] = json.dumps(changed)
    altered = tmp_path / "samples.jsonl"
    altered.write_text("\n".join(lines) + "\n")
    problems = drv.check(altered, CANDIDATES, BASELINES, RECEIPT)
    assert problems and all("differs" in p for p in problems)


# -- the workloads at a small size -------------------------------------------------


@pytest.fixture
def checkout_src() -> None:
    base.use_checkout_src(base._src())


def test_the_idle_workload_counts_added_rows_and_releases_on_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    monkeypatch.setattr(drv, "U19_IDLE", (0, 1, 9))
    monkeypatch.setattr(drv, "U19_KEPT", 2)
    m = drv.u19_idle("memory", tmp_path)
    checks = {c["name"]: c for c in drv.evaluate_u19_idle(m, {})}
    # No scheduler transaction pages through every conversation (DE45g2
    # closes DE45g-F2): idle conversations add no read and no row.
    for key in ("1", "9"):
        for what in ("reads", "rows"):
            added = checks[f"{key} idle: added {what} over 0 idle"]
            assert added["value"] == 0 and added["ok"], (key, what)
    for key in ("0", "1", "9"):
        assert checks[f"{key} idle: whole-table task and conversation scans (F2)"]["ok"]
        assert checks[f"{key} idle: contexts after expiry"]["ok"]
        for name in drv.RETAINED_AFTER_CLOSE:
            assert checks[f"{key} idle: {name} after close"]["ok"], name


def test_the_history_workload_checks_every_watcher_got_the_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    monkeypatch.setattr(drv, "DE28F_HISTORY_MIB", (1,))
    monkeypatch.setattr(drv, "DE28F_SUPPORTED_WATCHERS", 2)
    m = drv.de28f_history("memory", tmp_path)
    limits = drv.CHECK_CELLS["de28f-history/memory"]["limits"]
    checks = drv.evaluate_de28f_history(m, limits)
    assert all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]
    run = m["history"]["1"]
    assert run["deliveries"] == {"completed": 2, "documents": 2, "views": 2}
    missed = copy.deepcopy(m)
    missed["history"]["1"]["deliveries"]["views"] = 1
    missed["history"]["1"]["ended_before_stop"] = ["capture_error"]
    failed = [
        c["name"] for c in drv.evaluate_de28f_history(missed, limits) if not c["ok"]
    ]
    assert failed == [
        "1 MiB: views watchers without the publication",
        "1 MiB: watchers ended before stop",
    ]
    # The recorded mounts must be the supported count.
    more = copy.deepcopy(m)
    more["history"]["1"]["watchers"] = 3
    failed = [
        c["name"] for c in drv.evaluate_de28f_history(more, limits) if not c["ok"]
    ]
    assert failed == ["1 MiB: watchers mounted per kind"]
    del more["history"]["1"]["watchers"]
    failed = [
        c["name"] for c in drv.evaluate_de28f_history(more, limits) if not c["ok"]
    ]
    assert failed == ["1 MiB: watchers mounted per kind"]
    # A kind missing from the sample counts as no delivery.
    absent = copy.deepcopy(m)
    del absent["history"]["1"]["deliveries"]["documents"]
    failed = [
        c["name"] for c in drv.evaluate_de28f_history(absent, limits) if not c["ok"]
    ]
    assert failed == ["1 MiB: documents watchers without the publication"]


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
    # Narrow lines reach the 2,000-line cap before the byte cap.
    narrow = m["lines"]["16"]["1"]["windows"]
    assert {w["max_text_lines"] for w in narrow.values()} == {2_000}
    over = copy.deepcopy(m)
    over["lines"]["16"]["2"]["windows"]["tail"]["max_text_lines"] = 2_001
    over["lines"]["64"]["1"]["windows"]["executor"]["max_text_bytes"] = 50 * 1024 + 1
    failed = [c["name"] for c in drv.evaluate_output(over, limits) if not c["ok"]]
    assert failed == [
        "64-byte lines, 1 MiB executor: text bytes on every append",
        "16-byte lines, 2 MiB tail: lines on every append",
    ]
    grows = copy.deepcopy(m)
    first = grows["lines"]["64"]["1"]["windows"]["executor"]["traced_peak_bytes"]
    grows["lines"]["64"]["2"]["windows"]["executor"]["traced_peak_bytes"] = 2 * first
    failed = [c["name"] for c in drv.evaluate_output(grows, limits) if not c["ok"]]
    assert failed == [
        "64-byte lines executor: traced memory does not grow with the stream"
    ]


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_the_spill_workload_keeps_windows_and_releases_spills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None, backend: str
) -> None:
    """DE45g4 (gap DE45g-G1): shell spill files and nested images. Each
    shell call keeps its retained window within the caps after every chunk,
    spills exactly when past a threshold, into one file with the complete
    output, closed when the call returns; nested results keep their two
    images and a bounded text; a close, also while a call spills, leaves
    nothing open."""
    monkeypatch.setattr(
        drv, "SPILL_CALLS", ((64, 800), (64, 801), (16, 2_000), (16, 2_001))
    )
    m = drv.output_spill(backend, tmp_path)
    limits = drv.CHECK_CELLS[f"output-spill/{backend}"]["limits"]
    checks = drv.evaluate_spill(m, limits)
    assert [c["name"] for c in checks if not c["ok"]] == []
    # Exactly at a threshold the output is kept whole; one line more spills.
    assert [call["spilled"] for call in m["shell"]] == [False, True, False, True]
    assert all(call["stored_exact"] for call in m["shell"])
    assert m["spill_files_opened"] == 2
    assert {n["images"] for n in m["nested"]} == {2}
    # The cut nested results reach the byte and the line window.
    cut = {(n["width"], n["lines"]): n["content"] for n in m["nested"]}
    assert cut[(64, 960)]["bytes"] == 50 * 1024
    assert cut[(16, 4_000)]["lines"] == 2_000
    assert m["closed_while_spilling"]["before_close"]["command_groups"] == 1
    # The checks see a window past its cap, a spill left open, a lost image,
    # a spill file of the right size but other bytes, an error result, a
    # stored or nested text other than the window (two newlines, say) and a
    # command group alive after the close.
    bad = copy.deepcopy(m)
    bad["shell"][1]["max_window_bytes"] = 50 * 1024 + 1
    bad["shell"][3]["spill_matches"] = False
    bad["shell"][0]["is_error"] = True
    bad["shell"][2]["stored_exact"] = False
    # A result the window cut although it was below both thresholds.
    bad["shell"][0]["stored"]["bytes"] -= 65
    bad["nested"][0]["content_exact"] = False
    bad["nested"][1]["images"] = 1
    bad["after_close"]["open_spill_files"] = 1
    bad["closed_while_spilling"]["after_close"]["groups_alive"] = 1
    failed = [c["name"] for c in drv.evaluate_spill(bad, limits) if not c["ok"]]
    assert failed == [
        "after close: open spill files",
        "closed while spilling, after close: groups alive",
        "bash 64-byte lines x 800: succeeded",
        "bash 64-byte lines x 800: stored result whole below the thresholds",
        "bash 64-byte lines x 801: retained window bytes after every chunk",
        "bash 16-byte lines x 2000: stored result is the window over the whole output",
        "bash 16-byte lines x 2001: spill file holds the complete output",
        "nested picture 64-byte lines x 100: text is the bound over the whole result",
        "nested picture 64-byte lines x 960: images kept",
    ]


def test_the_progress_workload_commits_one_partial_per_chunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    monkeypatch.setattr(drv, "PROGRESS_CHUNKS", (60, 120))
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
    assert not any("preregistered" in name for name in checks)


def test_the_tool_check_compares_the_whole_stored_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkout_src: None
) -> None:
    """A result that keeps the last line but lost an earlier chunk of the
    window fails the final-bytes check."""
    stream = drv._ProgressRig._stream_tool

    class Lossy:
        """The reporter's sink, dropping chunk 1 (the reporter's own wait
        and lock stay the real ones)."""

        def __init__(self, sink: Any) -> None:
            self.sink, self.real = sink, getattr(sink, "__self__", sink)

        def send(self, text: str) -> None:
            if not text.startswith("Line 1:"):
                self.sink(text)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.real, name)

    class Context:
        def __init__(self, context: Any) -> None:
            self.output_sink = Lossy(context.output_sink).send

    def lossy(rig: Any, request: Any, context: Any) -> Any:
        return stream(rig, request, Context(context))

    rig = drv._ProgressRig("memory", tmp_path)
    try:
        assert drv._progress_run(rig, "tool", 3, False)["final_ok"]
        monkeypatch.setattr(drv._ProgressRig, "_stream_tool", lossy)
        assert not drv._progress_run(rig, "tool", 3, False)["final_ok"]
    finally:
        rig.close()


def test_a_generation_past_the_former_message_cap_completes_whole(
    tmp_path: Path, checkout_src: None
) -> None:
    """DE45g-F3, closed by DE45g3: 300 KiB of streamed text, past the former
    262,144-character cap, completes as one whole answer."""
    before = {k: os.environ.get(k) for k in ("HOME", "PIPY_AUTH_DIR", "XDG_STATE_HOME")}
    rig = drv._ProgressRig("memory", tmp_path)
    try:
        run = drv._progress_run(rig, "generation", 300, False)
    finally:
        rig.close()
    # The rig's environment lasts only as long as the rig.
    assert {k: os.environ.get(k) for k in before} == before
    assert run["outcome"]["status"] == "completed"
    assert run["final_ok"] and run["entry_kinds"] == ["pi.user", "pi.assistant"]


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
