"""DE45a2: the same-host baselines of DE45g's relative time/RSS cells.

The driver ``scripts/durable_budget_baselines.py`` owns the workloads; the
recorded raw samples and their aggregate live in
``tests/fixtures/durable/budget-baselines-v1.samples.jsonl`` and
``budget-baselines-v1.json``. These tests pin the statistic (median of the
first five quiet samples, noisy above a 1-minute load of 2 at either point),
the load parsing, that the recorded aggregate is exactly the aggregate of the
recorded samples under the driver's workload digest, that every relative
cell is either a baseline or pending with an owner, and that every workload
runs and reads back its stored values at a small size.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from codemode_driver import real_runtime_skip_reason

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/durable"
SAMPLES = FIXTURES / "budget-baselines-v1.samples.jsonl"
BASELINES = FIXTURES / "budget-baselines-v1.json"


def _driver() -> Any:
    spec = importlib.util.spec_from_file_location(
        "durable_budget_baselines", ROOT / "scripts/durable_budget_baselines.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


drv = _driver()


needs_codemode_runtime = pytest.mark.skipif(
    real_runtime_skip_reason() is not None, reason=str(real_runtime_skip_reason())
)

MAC_UPTIME = "12:26  up 10 days, 21:01, 5 users, load averages: 3.01 3.37 3.66\n"
LINUX_UPTIME = " 12:26:44 up 10 days,  3 users,  load average: 0.52, 1.10, 2.01\n"
VM_STAT = (
    "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
    "Pages free:                               12345.\n"
    "Pages active:                            999999.\n"
)


def load(one: float) -> dict[str, Any]:
    return {"at": "t", "uptime": "u", "load_1m": one, "load_5m": 0.0, "load_15m": 0.0}


QUIET_POOL: dict[str, Any] = {
    "pool": "/pool",
    "slot": "slot-0.lock",
    "held_at_start": [],
    "started_during": [],
    "held_at_end": [],
    "unproven": [],
}


def sample(
    cell: str,
    p95: float,
    rss: int,
    *,
    before: float = 1.0,
    after: float = 1.0,
    exit: int = 0,
) -> dict[str, Any]:
    workload = drv.CELL_IDS[cell]["workload"]
    metrics = {"p95_s": p95}
    for extra in drv.WORKLOADS[workload]["also"]:
        metrics[extra] = p95 * 2
    record = {
        "schema": drv.SCHEMA,
        "cell": cell,
        "heavy_slot": QUIET_POOL,
        "overlap": False,
        "build": {"commit": "c" * 40, "src_tree": "t" * 40},
        "workload_digest": drv.cell_digest(cell),
        "machine": {"platform": "test"},
        "load_before": load(before),
        "load_after": load(after),
        "noisy": drv.noisy(load(before), load(after)),
        "exit": exit,
        "peak_rss_bytes": rss,
        "cpu_s": 0.0,
    }
    if exit == 0:
        record["metrics"] = metrics
    return record


def test_p95_is_the_nearest_rank() -> None:
    assert drv.p95([1.0]) == 1.0
    assert drv.p95([float(n) for n in range(1, 21)]) == 19.0
    assert drv.p95([float(n) for n in range(1, 33)]) == 31.0
    assert drv.p95([3.0, 1.0, 2.0]) == 3.0
    with pytest.raises(ValueError):
        drv.p95([])


def test_load_is_parsed_from_macos_and_linux_uptime_and_vm_stat() -> None:
    mac = drv.parse_load(MAC_UPTIME, VM_STAT)
    assert (mac["load_1m"], mac["load_5m"], mac["load_15m"]) == (3.01, 3.37, 3.66)
    assert (mac["free_pages"], mac["page_bytes"]) == (12345, 16384)
    linux = drv.parse_load(LINUX_UPTIME, None)
    assert (linux["load_1m"], linux["load_15m"]) == (0.52, 2.01)
    assert linux["free_pages"] is None
    with pytest.raises(ValueError):
        drv.parse_load("no load here", None)


def test_a_sample_is_noisy_when_the_one_minute_load_exceeds_two_at_either_point() -> (
    None
):
    assert not drv.noisy(load(2.0), load(2.0))
    assert drv.noisy(load(2.01), load(0.1))
    assert drv.noisy(load(0.1), load(2.5))


CELL = "de27f-write-tail/sqlite/128"

STATUS: dict[str, Any] = {
    "slot_states": [
        {"slot": "slot-0.lock", "state": "held", "holder": "pid 1 since: me"},
        {"slot": "slot-1.lock", "state": "free"},
        {"slot": "slot-2.lock", "state": "held", "holder": "pid 2 since: gate"},
    ],
    "exclusive": "pid 1 since: me",
}


def log_line(event: str, at: str, slot: str, label: str = "sh", pid: int = 7) -> str:
    return json.dumps(
        {
            "event": event,
            "t": at if "T" in at else f"2026-12-10T{at}+0100",
            "slot": slot,
            "label": label,
            "pid": pid,
            "run": "r",
            "cmd": "c",
            "exclusive": False,
        }
    )


ME = frozenset({1, 7})


def test_overlap_is_every_other_holder_at_the_start_and_every_admission_during() -> (
    None
):
    since = drv.local_stamp("2026-12-10T20:00:10+0100")
    until = drv.local_stamp("2026-12-10T20:00:40+0100")
    log = [
        log_line("start", "19:59:00", "slot-1.lock", "ended-before"),
        log_line("end", "20:00:20", "slot-1.lock", "ended-before"),
        log_line("start", "20:00:09", "slot-0.lock", "me"),
        log_line("start", "20:00:20", "slot-3.lock", "during"),
        log_line("start", "20:00:41", "slot-1.lock", "after"),
        "not json",
    ]
    found = drv.heavy_slot_overlap(STATUS, log, "slot-0.lock", since, until, ME)
    assert found["held_at_start"] == ["slot-2.lock: pid 2 since: gate"]
    assert [s["label"] for s in found["started_during"]] == ["during"]
    assert drv.overlapped({"slot": "slot-0.lock", **found})
    quiet = drv.heavy_slot_overlap(
        {"slot_states": STATUS["slot_states"][:2]},
        log[:3],
        "slot-0.lock",
        since,
        until,
        ME,
    )
    assert quiet == {"held_at_start": [], "started_during": [], "unproven": []}
    assert not drv.overlapped({"slot": "slot-0.lock", **quiet})
    # A sample outside any slot is never proven alone.
    assert drv.overlapped({"slot": None, **quiet})


def test_a_sample_without_proof_of_its_own_slot_is_overlapped() -> None:
    since = drv.local_stamp("2026-12-10T20:00:10+0100")
    until = drv.local_stamp("2026-12-10T20:00:40+0100")
    alone = {"slot_states": STATUS["slot_states"][:2]}
    mine = log_line("start", "20:00:09", "slot-0.lock", "me")
    cases = {
        # The status does not show the claimed slot held.
        "status": ({"slot_states": [STATUS["slot_states"][1]]}, [mine]),
        # The pool log is missing or has no admission of this command.
        "no log": (alone, []),
        "other pid": (alone, [log_line("start", "20:00:09", "slot-0.lock", pid=9)]),
        "later": (alone, [log_line("start", "20:00:11", "slot-0.lock", "me")]),
    }
    for name, (status, log) in cases.items():
        found = drv.heavy_slot_overlap(status, log, "slot-0.lock", since, until, ME)
        assert (found["held_at_start"], found["started_during"]) == ([], []), name
        assert found["unproven"], name
        assert drv.overlapped({"slot": "slot-0.lock", **found}), name


def test_an_admission_in_the_second_before_the_window_is_beside_the_sample() -> None:
    # The log cuts its times to whole seconds: an admission at 20:00:09.9
    # reads 20:00:09 and still overlaps a sample whose window opened at 10.5.
    since = drv.local_stamp("2026-12-10T20:00:10+0100") + 0.5
    until = since + 30
    log = [
        log_line("start", "20:00:01", "slot-0.lock", "me"),
        log_line("start", "20:00:09", "slot-1.lock", "edge"),
        log_line("start", "20:00:08", "slot-2.lock", "ended-before"),
    ]
    found = drv.heavy_slot_overlap(
        {"slot_states": STATUS["slot_states"][:2]}, log, "slot-0.lock", since, until, ME
    )
    assert [s["label"] for s in found["started_during"]] == ["edge"]


def test_overlapped_and_unchecked_samples_do_not_count() -> None:
    clean = [sample(CELL, 1.0, 10) for _ in range(4)]
    crowded = {
        **sample(CELL, 1.0, 10),
        "heavy_slot": {**QUIET_POOL, "held_at_start": ["slot-2.lock: gate"]},
        "overlap": True,
    }
    cell = drv.aggregate([*clean, crowded])["cells"][CELL]
    assert cell["status"] == "pending-quiet"
    assert (cell["quiet"], cell["overlapped"], cell["noisy"]) == (4, 1, 0)
    hidden = {**crowded, "overlap": False}
    with pytest.raises(ValueError, match="overlap"):
        drv.aggregate([hidden])
    unchecked = {k: v for k, v in sample(CELL, 1.0, 10).items() if k != "heavy_slot"}
    with pytest.raises(ValueError, match="overlap"):
        drv.aggregate([unchecked])


def test_superseded_samples_are_kept_and_counted_but_never_used() -> None:
    old = {
        **sample(CELL, 0.1, 1),
        "workload_digest": "sha256:old",
        "superseded": "taken while the exclusive slot did not clear the host",
    }
    old.pop("heavy_slot")
    old.pop("overlap")
    samples = [old, *(sample(CELL, 2.0, 20) for _ in range(5))]
    cell = drv.aggregate(samples)["cells"][CELL]
    assert cell["status"] == "baseline"
    assert (cell["samples"], cell["superseded"], cell["quiet"]) == (6, 1, 5)
    assert cell["baseline"]["p95_s"] == 2.0
    with pytest.raises(ValueError, match="superseded"):
        drv.aggregate([{**old, "superseded": ""}])


def test_a_superseded_sample_of_another_machine_or_build_is_kept_not_refused() -> None:
    other = {
        **sample(CELL, 0.1, 1),
        "machine": {"platform": "test", "python": "other"},
        "build": {"commit": "d" * 40},
        "superseded": "taken on another Python and SQLite of the same host",
    }
    samples = [other, *(sample(CELL, 2.0, 20) for _ in range(5))]
    result = drv.aggregate(samples)
    # The recorded machine and build are the current samples', not the
    # superseded first line's (DE45g compares candidates with this host).
    assert result["machine"] == samples[1]["machine"] != other["machine"]
    assert result["build"] == samples[1]["build"] != other["build"]
    cell = result["cells"][CELL]
    assert (cell["status"], cell["samples"], cell["superseded"]) == ("baseline", 6, 1)
    assert cell["baseline"]["p95_s"] == 2.0
    # Without its reason it is a current sample again and is refused.
    revived = {k: v for k, v in other.items() if k != "superseded"}
    with pytest.raises(ValueError, match="more than one"):
        drv.aggregate([revived, *samples[1:]])


def test_the_baseline_is_the_median_of_the_first_five_quiet_samples() -> None:
    samples = [
        sample(CELL, 9.0, 900, before=3.0),  # noisy: excluded
        sample(CELL, 0.0, 0, exit=1),  # failed: excluded
        *(
            sample(CELL, p, r)
            for p, r in [(1.0, 10), (5.0, 50), (3.0, 30), (2.0, 20), (4.0, 40)]
        ),
        sample(CELL, 100.0, 1000),  # a sixth quiet sample is not used
    ]
    cell = drv.aggregate(samples)["cells"][CELL]
    assert cell["status"] == "baseline"
    assert (cell["samples"], cell["quiet"], cell["noisy"], cell["failed"]) == (
        8,
        6,
        1,
        1,
    )
    assert cell["baseline"]["p95_s"] == 3.0
    assert cell["baseline"]["peak_rss_bytes"] == 30
    assert cell["baseline"]["median_checkpoint_s"] == 6.0
    assert cell["limits"] == {"p95_s": 3.0 * 1.25, "peak_rss_bytes": 30 * 1.25}


def test_fewer_than_five_quiet_samples_leave_the_cell_pending_quiet() -> None:
    samples = [sample(CELL, 1.0, 10) for _ in range(4)]
    samples += [sample(CELL, 1.0, 10, after=4.0) for _ in range(3)]
    cell = drv.aggregate(samples)["cells"][CELL]
    assert cell["status"] == "pending-quiet" and cell["baseline"] is None
    assert (cell["quiet"], cell["noisy"]) == (4, 3)
    other = drv.aggregate(samples)["cells"]["fanout-reopen/sqlite/32"]
    assert other["status"] == "pending-quiet" and other["samples"] == 0


def test_samples_of_another_build_machine_or_workload_digest_are_refused() -> None:
    base = sample(CELL, 1.0, 10)
    with pytest.raises(ValueError, match="build"):
        drv.aggregate([base, {**base, "build": {"commit": "d" * 40}}])
    with pytest.raises(ValueError, match="machine"):
        drv.aggregate([base, {**base, "machine": {"platform": "other"}}])
    with pytest.raises(ValueError, match="digest"):
        drv.aggregate([{**base, "workload_digest": "sha256:0"}])


def test_a_noisy_flag_that_contradicts_the_recorded_load_is_refused() -> None:
    hidden = {**sample(CELL, 1.0, 10, before=3.0), "noisy": False}
    with pytest.raises(ValueError, match="noisy"):
        drv.aggregate([hidden])
    invented = {**sample(CELL, 1.0, 10), "noisy": True}
    with pytest.raises(ValueError, match="noisy"):
        drv.aggregate([invented])


def test_each_cell_has_its_own_workload_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    before = {cell: drv.cell_digest(cell) for cell in drv.CELL_IDS}
    assert len(set(before.values())) == len(before)
    publication = dict(drv.WORKLOADS["de28f-publication"])
    publication["publication_small_items"] += 1
    monkeypatch.setitem(drv.WORKLOADS, "de28f-publication", publication)
    # A changed count changes its own cells' digests and no other cell's.
    for cell, digest in before.items():
        changed = drv.cell_digest(cell) != digest
        assert changed == cell.startswith("de28f-publication/"), cell
    # Prose is not part of a digest; the payload format is.
    cell = "de28f-publication/memory/1mib"
    counted = drv.cell_digest(cell)
    monkeypatch.setitem(
        drv.WORKLOADS, "de28f-publication", {**publication, "procedure": "other"}
    )
    assert drv.cell_digest(cell) == counted
    monkeypatch.setitem(
        drv.WORKLOADS, "de28f-publication", {**publication, "pad_digits": 10}
    )
    assert drv.cell_digest(cell) != counted


def test_the_sample_imports_this_checkouts_package_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pipy_harness

    monkeypatch.setattr(sys, "path", list(sys.path))
    drv.use_checkout_src(Path(pipy_harness.__file__).parents[1])
    with pytest.raises(RuntimeError, match="imported from"):
        drv.use_checkout_src(tmp_path)


def test_the_machine_names_its_host() -> None:
    assert drv.machine()["host"]


def test_the_recorded_baselines_are_the_aggregate_of_the_recorded_samples() -> None:
    assert drv.check(SAMPLES, BASELINES) == []
    recorded = json.loads(BASELINES.read_text())
    for cell_id, cell in recorded["cells"].items():
        assert cell["workload_digest"] == drv.cell_digest(cell_id)
    samples = drv.load_samples(SAMPLES)
    assert samples, "no recorded samples"
    for record in samples:
        for point in ("load_before", "load_after"):
            assert record[point]["free_pages"] is not None
        assert record["noisy"] == drv.noisy(record["load_before"], record["load_after"])
        if "superseded" not in record:
            assert record["overlap"] == drv.overlapped(record["heavy_slot"])


def test_a_changed_sample_or_workload_fails_the_check(tmp_path: Path) -> None:
    samples = drv.load_samples(SAMPLES)
    changed = tmp_path / "samples.jsonl"
    # A dropped sample changes its cell's counts.
    changed.write_text("".join(drv.canonical(s) + "\n" for s in samples[1:]))
    assert drv.check(changed, BASELINES)
    # Current quiet samples with other values change the statistic.
    ran = [s for s in samples if s["exit"] == 0]
    quiet = [
        {
            **{k: v for k, v in s.items() if k != "superseded"},
            "workload_digest": drv.cell_digest(s["cell"]),
            # One machine record, as for current samples (superseded ones
            # may come from another Python or SQLite).
            "machine": samples[0]["machine"],
            "load_before": load(1.0),
            "load_after": load(1.0),
            "noisy": False,
            "heavy_slot": QUIET_POOL,
            "overlap": False,
            "peak_rss_bytes": s["peak_rss_bytes"] + n,
        }
        for n, s in enumerate(ran)
    ]
    changed.write_text("".join(drv.canonical(s) + "\n" for s in quiet))
    assert drv.check(changed, BASELINES)
    # A flag that contradicts its load or its pool is reported, not raised.
    for flag in ("noisy", "overlap"):
        flipped = [dict(s, **{flag: True}) for s in quiet]
        changed.write_text("".join(drv.canonical(s) + "\n" for s in flipped))
        assert any(flag in p for p in drv.check(changed, BASELINES)), flag
    # A superseded sample with its reason removed counts again and is refused
    # under its old digest or checked like any other.
    revived = [{k: v for k, v in s.items() if k != "superseded"} for s in samples]
    changed.write_text("".join(drv.canonical(s) + "\n" for s in revived))
    if any("superseded" in s for s in samples):
        assert drv.check(changed, BASELINES)
    edited = tmp_path / "baselines.json"
    recorded = json.loads(BASELINES.read_text())
    recorded["cells"][CELL]["workload_digest"] = "sha256:0"
    edited.write_text(json.dumps(recorded))
    assert any("digest" in p for p in drv.check(SAMPLES, edited))


def test_every_relative_cell_is_a_baseline_or_pending_with_an_owner() -> None:
    recorded = json.loads(BASELINES.read_text())
    assert set(recorded["cells"]) == set(drv.CELL_IDS)
    for cell in recorded["cells"].values():
        assert cell["status"] in {"baseline", "pending-quiet"}
    pending = recorded["pending"]
    for key in ("DE38", "DE44h"):
        assert pending[key]["owner"], key
        assert pending[key]["reason"], key
    # DE45g7: the journal deliveries are cells now, not a pending item.
    assert set(pending) == {"DE38", "DE44h"}
    # DE45q6: the 100 cell is a baseline on ae866625; the 1,000 cell (about
    # two hours per sample) has fewer than five quiet samples so far.
    hundred = recorded["cells"]["wasi-journal-reopen/sqlite/100"]
    assert hundred["status"] == "baseline" and hundred["quiet"] == 5
    thousand = recorded["cells"]["wasi-journal-reopen/sqlite/1000"]
    assert thousand["status"] == "pending-quiet" and thousand["quiet"] < 5


WASI_CELLS = ("wasi-journal-reopen/sqlite/100", "wasi-journal-reopen/sqlite/1000")


def test_the_wasi_cells_are_the_fanout_rows_journal_deliveries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DE45g7: 100 and 1,000 journal deliveries after a killed real guest,
    on SQLite, with the fanout cells' reopen counts and statistic."""
    wasi = [c for c in drv.CELLS if c["workload"] == "wasi-journal-reopen"]
    assert [c["id"] for c in wasi] == list(WASI_CELLS)
    assert [c["size"] for c in wasi] == [
        {"journal_deliveries": 100},
        {"journal_deliveries": 1_000},
    ]
    assert {c["backend"] for c in wasi} == {"sqlite"}
    workload = drv.WORKLOADS["wasi-journal-reopen"]
    fanout = drv.WORKLOADS["fanout-reopen"]
    for key in ("warmup_reopens", "timed_reopens"):
        assert workload[key] == fanout[key], key
    assert workload["also"] == ["outcome_s"]
    assert "fanout-reopen-wasi/journal-deliveries" not in drv.PENDING
    # The script is part of the digest: changing it moves only these cells.
    before = {cell: drv.cell_digest(cell) for cell in drv.CELL_IDS}
    assert len(set(before.values())) == len(before)
    monkeypatch.setitem(
        drv.WORKLOADS, "wasi-journal-reopen", {**workload, "script": "text('x')\n"}
    )
    for cell, digest in before.items():
        assert (drv.cell_digest(cell) != digest) == (cell in WASI_CELLS), cell


def test_a_wasi_baseline_is_the_median_of_five_quiet_samples() -> None:
    cell = WASI_CELLS[1]
    samples = [
        sample(cell, 30.0, 900, after=2.5),  # noisy: excluded
        *(sample(cell, p, r) for p, r in [(4.0, 40), (2.0, 20), (3.0, 30)]),
    ]
    entry = drv.aggregate(samples)["cells"][cell]
    assert entry["status"] == "pending-quiet" and entry["quiet"] == 3
    samples += [sample(cell, 1.0, 10), sample(cell, 5.0, 50), sample(cell, 9.0, 90)]
    entry = drv.aggregate(samples)["cells"][cell]
    assert entry["status"] == "baseline"
    assert entry["baseline"] == {
        "p95_s": 3.0,
        "peak_rss_bytes": 30,
        "median_outcome_s": 6.0,
    }
    assert entry["limits"] == {"p95_s": 3.75, "peak_rss_bytes": 37.5}
    assert drv.aggregate(samples)["cells"][WASI_CELLS[0]]["samples"] == 0


def test_a_cell_added_after_an_os_update_keeps_its_own_machine_record() -> None:
    """DE45g7: atlas moved from macOS 27.2.1 to 27.3 after the 16 cells'
    baselines; a new cell's samples share one machine record per cell and
    one host per file, and the cell names its record."""
    old = {"host": "atlas", "platform": "macOS-27.2.1"}
    new = {"host": "atlas", "platform": "macOS-27.3"}
    first = [{**sample(CELL, 1.0, 10), "machine": old} for _ in range(5)]
    wasi = [{**sample(WASI_CELLS[0], 2.0, 20), "machine": new} for _ in range(5)]
    result = drv.aggregate(first + wasi)
    assert result["machine"] == old
    assert "machine" not in result["cells"][CELL]
    assert result["cells"][WASI_CELLS[0]]["machine"] == new
    assert result["cells"][WASI_CELLS[0]]["status"] == "baseline"
    # One cell never mixes machine records, and a file never mixes hosts.
    with pytest.raises(ValueError, match="more than one machine"):
        drv.aggregate(first + [{**first[0], "machine": new}])
    studio = {**new, "host": "studio"}
    with pytest.raises(ValueError, match=r"more than one machine \(host\)"):
        drv.aggregate(first + [{**wasi[0], "machine": studio}])


@needs_codemode_runtime
def test_a_wasi_run_whose_sample_died_ends_with_its_guest(tmp_path: Path) -> None:
    """DE45g7 review: when the watchdog kills a sample, the killed run it
    started (and that run's guest) end too, so nothing runs beside the next
    sample."""
    import subprocess

    middle = (
        "import os, subprocess, sys, time\n"
        "child = subprocess.Popen([*sys.argv[1:], str(os.getpid())])\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(600)\n"
    )
    seed = [
        sys.executable,
        "-I",
        "-c",
        drv.WASI_CHILD,
        str(tmp_path / "killed.sqlite"),
        "100000",
        str(ROOT / "scripts"),
        str(ROOT / "src"),
        str(tmp_path),
        "60",
    ]
    sample = subprocess.Popen(
        [sys.executable, "-I", "-c", middle, *seed], stdout=subprocess.PIPE, text=True
    )
    try:
        assert sample.stdout is not None
        run = int(sample.stdout.readline())
        guests: list[int] = []
        deadline = time.monotonic() + 60
        while not guests and time.monotonic() < deadline:
            found = subprocess.run(
                ["pgrep", "-P", str(run)], capture_output=True, text=True
            )
            guests = [int(pid) for pid in found.stdout.split()]
            time.sleep(0.2)
        assert guests, "the killed run never started its guest"
    finally:
        sample.kill()
        sample.wait(timeout=10)
    deadline = time.monotonic() + 10
    alive = [run, *guests]
    while alive and time.monotonic() < deadline:
        alive = [pid for pid in alive if _running(pid)]
        time.sleep(0.1)
    assert alive == []


def _running(pid: int) -> bool:
    """A live process; a zombie (killed, not yet reaped) is not running."""
    import subprocess

    found = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    )
    return bool(found.stdout.strip()) and not found.stdout.strip().startswith("Z")


@needs_codemode_runtime
def test_the_wasi_workload_delivers_every_journaled_result_once_after_the_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drv, "REOPEN_TIMED", 1)
    # A short deadline for the killed run and each reopen's outcome.
    monkeypatch.setattr(drv, "WASI_SEED_S", 120.0)
    result = drv.wasi_journal_reopen(3, tmp_path)
    assert result["counts"] == {
        "deliveries": 3,
        "reopens": 2,
        "killed_guests": 1,
        "delivered_per_reopen": 3,
        "effects_before_catch_up": 0,
        "new_tool_runs_per_reopen": 1,
    }
    assert len(result["latencies_s"]) == len(result["outcome_latencies_s"]) == 1
    assert result["p95_s"] <= result["outcome_s"]


def test_the_write_tail_workload_reads_back_its_tail_and_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drv, "WRITE_TAIL_TIMED_COMMITS", 4)
    for backend in ("memory", "sqlite"):
        root = tmp_path / backend
        root.mkdir()
        result = drv.write_tail(backend, 8, root)
        assert result["counts"] == {
            "deltas_before_checkpoint": 12,
            "value_before_checkpoint": 12,
            "deltas_after_checkpoint": 0,
            "value_after_checkpoint": 12,
        }
        assert len(result["latencies_s"]) == 4
        assert result["p95_s"] == max(result["latencies_s"])


def test_the_publication_workload_delivers_every_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drv, "PUBLICATION_WATCHERS", 2)
    monkeypatch.setattr(drv, "PUBLICATION_TIMED", 3)
    for backend in ("memory", "sqlite"):
        root = tmp_path / backend
        root.mkdir()
        result = drv.publication(backend, 4 * drv.PUBLICATION_ENTRY_BYTES, root)
        assert result["counts"]["transcript_entries"] == 4
        payload = result["counts"]["transcript_payload_bytes"]
        assert 0.99 * 4 * drv.PUBLICATION_ENTRY_BYTES <= payload
        assert payload <= 4 * drv.PUBLICATION_ENTRY_BYTES
        assert result["counts"]["document_items"] == drv.PUBLICATION_WARMUP + 3
        assert len(result["latencies_s"]) == len(result["deliver_latencies_s"]) == 3


def test_the_fanout_workload_completes_every_task_after_the_kill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drv, "REOPEN_TIMED", 2)
    result = drv.fanout_reopen(3, tmp_path)
    assert result["counts"] == {"tasks": 3, "reopens": 3, "completed": 3}
    assert len(result["latencies_s"]) == len(result["catchup_latencies_s"]) == 2


def test_a_view_observer_that_never_advances_fails_the_publication_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first observer is registered twice in place of the second, so the
    callbacks add up to the watcher count while the second never advances."""
    from pipy_harness.native.durable.session_core import Session

    monkeypatch.setattr(drv, "PUBLICATION_WATCHERS", 2)
    monkeypatch.setattr(drv, "PUBLICATION_TIMED", 1)
    monkeypatch.setattr(drv, "WAIT_S", 2.0)
    original = Session.aobserve_conversation
    first: list[Any] = []

    async def doubled(self: Any, cid: int, observer: Any, **kwargs: Any) -> Any:
        if not first:
            first.append(observer)
        return await original(self, cid, first[0], **kwargs)

    monkeypatch.setattr(Session, "aobserve_conversation", doubled)
    with pytest.raises(RuntimeError, match="not delivered"):
        drv.publication("memory", drv.PUBLICATION_ENTRY_BYTES, tmp_path)


def test_measure_records_the_pool_beside_the_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "samples.jsonl"
    monkeypatch.delenv("HEAVY_SLOT_HELD", raising=False)
    monkeypatch.delenv("HEAVY_SLOT_HELD_DIR", raising=False)
    alone = drv.measure("de27f-write-tail/memory/0", "HEAD", out, 60.0)
    assert alone["exit"] == 0
    assert alone["heavy_slot"]["slot"] is None and alone["overlap"] is True
    monkeypatch.setenv("HEAVY_SLOT_HELD", "slot-0.lock")
    monkeypatch.setenv("HEAVY_SLOT_HELD_DIR", str(tmp_path))
    monkeypatch.setattr(drv, "_pool_status", lambda pool: STATUS)
    crowded = drv.measure("de27f-write-tail/memory/0", "HEAD", out, 60.0)
    assert crowded["heavy_slot"]["pool"] == str(tmp_path)
    assert crowded["heavy_slot"]["held_at_start"] == ["slot-2.lock: pid 2 since: gate"]
    assert crowded["overlap"] is True
    lines = drv.load_samples(out)
    assert [line["overlap"] for line in lines] == [True, True]


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


def pool_log(pool: Path, *lines: str) -> None:
    day = pool / "log" / f"{datetime.now().strftime('%Y-%m-%d')}.jsonl"
    day.parent.mkdir(exist_ok=True)
    with day.open("a", encoding="utf-8") as handle:
        handle.writelines(line + "\n" for line in lines)


def test_measure_counts_a_sample_only_with_proof_of_its_own_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "samples.jsonl"
    monkeypatch.setattr(drv, "LOG_SETTLE_S", 0.0)
    monkeypatch.setenv("HEAVY_SLOT_HELD_DIR", str(tmp_path))
    # heavy-slot ran the command without a slot.
    monkeypatch.setenv("HEAVY_SLOT_HELD", "none")
    unslotted = drv.measure("de27f-write-tail/memory/0", "HEAD", out, 60.0)
    assert unslotted["heavy_slot"]["slot"] is None and unslotted["overlap"]
    # A slot alone in the pool, admitted for this process: quiet.
    monkeypatch.setenv("HEAVY_SLOT_HELD", "slot-0.lock")
    alone = {"slot_states": STATUS["slot_states"][:2]}
    monkeypatch.setattr(drv, "_pool_status", lambda pool: alone)
    pool_log(
        tmp_path,
        log_line("start", stamp(time.time() - 5), "slot-0.lock", "me", os.getpid()),
    )
    quiet = drv.measure("de27f-write-tail/memory/0", "HEAD", out, 60.0)
    assert quiet["heavy_slot"]["unproven"] == []
    assert quiet["overlap"] is False

    # Another command admitted while a slow status call runs.
    calls: list[float] = []

    def slow_status(pool: str | None) -> dict[str, Any]:
        if not calls:
            pool_log(
                tmp_path, log_line("start", stamp(time.time()), "slot-1.lock", "racer")
            )
            time.sleep(1.5)
        calls.append(time.time())
        return alone

    monkeypatch.setattr(drv, "_pool_status", slow_status)
    raced = drv.measure("de27f-write-tail/memory/0", "HEAD", out, 60.0)
    assert [s["label"] for s in raced["heavy_slot"]["started_during"]] == ["racer"]
    assert raced["overlap"] is True


def test_a_command_still_held_after_the_sample_or_logged_late_overlaps_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(drv, "LOG_SETTLE_S", 0.0)
    monkeypatch.setattr(drv, "ancestor_pids", lambda: ME)
    alone = {"slot_states": STATUS["slot_states"][:2]}
    since = drv.local_stamp("2026-12-10T20:00:10+0100")
    until = since + 30
    mine = log_line("start", "20:00:09", "slot-0.lock", "me")
    late = log_line("start", "20:00:20", "slot-1.lock", "late")
    # Admitted during the sample and still running at its end.
    monkeypatch.setattr(drv, "_pool_status", lambda pool: STATUS)
    monkeypatch.setattr(drv, "_pool_log", lambda pool, a, b: [mine])
    held = drv.pool_evidence("/pool", "slot-0.lock", alone, since, until)
    assert held["held_at_end"] == ["slot-2.lock: pid 2 since: gate"]
    assert drv.overlapped({"slot": "slot-0.lock", **held})
    # Its log line arrives only after the first read.
    monkeypatch.setattr(drv, "_pool_status", lambda pool: alone)
    reads: list[int] = []

    def arriving(pool: str, a: float, b: float) -> list[str]:
        reads.append(1)
        return [mine] if len(reads) == 1 else [mine, late]

    monkeypatch.setattr(drv, "_pool_log", arriving)
    found = drv.pool_evidence("/pool", "slot-0.lock", alone, since, until)
    assert [r["label"] for r in found["started_during"]] == ["late"]
    assert found["unproven"] == []

    # A log that never settles leaves the sample unproven.
    def growing(pool: str, a: float, b: float) -> list[str]:
        reads.append(1)
        return [mine, *[late] * len(reads)]

    monkeypatch.setattr(drv, "_pool_log", growing)
    restless = drv.pool_evidence("/pool", "slot-0.lock", alone, since, until)
    assert restless["unproven"] == ["pool log still changing after the sample"]
    assert drv.overlapped({"slot": "slot-0.lock", **restless})
    # A status that fails after the sample keeps the sample, unproven.

    def broken(pool: str | None) -> dict[str, Any]:
        raise OSError("no heavy-slot")

    monkeypatch.setattr(drv, "_pool_status", broken)
    monkeypatch.setattr(drv, "_pool_log", lambda pool, a, b: [mine])
    blind = drv.pool_evidence("/pool", "slot-0.lock", alone, since, until)
    assert blind["unproven"] == ["no pool status after the sample"]
    # heavy-slot gone from PATH after the sample: no status, not an empty pool.
    monkeypatch.setattr(drv, "_pool_status", lambda pool: None)
    gone = drv.pool_evidence("/pool", "slot-0.lock", alone, since, until)
    assert gone["unproven"] == ["no pool status after the sample"]
    assert drv.overlapped({"slot": "slot-0.lock", **gone})


def test_only_samples_before_the_proof_may_lack_it() -> None:
    legacy_pool = {
        k: v for k, v in QUIET_POOL.items() if k not in ("unproven", "held_at_end")
    }
    old = {
        **sample(CELL, 1.0, 10),
        "heavy_slot": legacy_pool,
        "load_before": {**load(1.0), "at": "2026-12-10T21:38:31Z"},
    }
    assert drv.aggregate([old])["cells"][CELL]["quiet"] == 1
    new = {**old, "load_before": {**load(1.0), "at": "2026-12-10T22:00:00Z"}}
    with pytest.raises(ValueError, match="proof of the slot"):
        drv.aggregate([new])


def test_ancestor_pids_keeps_what_it_knows_when_ps_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refused(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError("ps")

    monkeypatch.setattr(drv.subprocess, "run", refused)
    assert drv.ancestor_pids() >= {os.getpid(), os.getppid()} - {1}


def test_an_unslotted_sample_is_counted_as_overlapped_not_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "samples.jsonl"
    monkeypatch.delenv("HEAVY_SLOT_HELD", raising=False)
    monkeypatch.delenv("HEAVY_SLOT_HELD_DIR", raising=False)
    drv.measure("de27f-write-tail/memory/0", "HEAD", out, 60.0)
    monkeypatch.setenv("HEAVY_SLOT_HELD", "slot-0.lock")
    monkeypatch.setenv("HEAVY_SLOT_HELD_DIR", str(tmp_path))
    monkeypatch.setattr(drv, "_pool_status", lambda pool: None)
    drv.measure("de27f-write-tail/memory/0", "HEAD", out, 60.0)
    cell = drv.aggregate(drv.load_samples(out))["cells"]["de27f-write-tail/memory/0"]
    assert (cell["samples"], cell["overlapped"], cell["quiet"]) == (2, 2, 0)
