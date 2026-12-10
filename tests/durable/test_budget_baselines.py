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
import sys
from pathlib import Path
from typing import Any

import pytest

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

MAC_UPTIME = "12:26  up 10 days, 21:01, 5 users, load averages: 3.01 3.37 3.66\n"
LINUX_UPTIME = " 12:26:44 up 10 days,  3 users,  load average: 0.52, 1.10, 2.01\n"
VM_STAT = (
    "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
    "Pages free:                               12345.\n"
    "Pages active:                            999999.\n"
)


def load(one: float) -> dict[str, Any]:
    return {"at": "t", "uptime": "u", "load_1m": one, "load_5m": 0.0, "load_15m": 0.0}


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


def test_a_changed_sample_or_workload_fails_the_check(tmp_path: Path) -> None:
    samples = drv.load_samples(SAMPLES)
    changed = tmp_path / "samples.jsonl"
    # A dropped sample changes its cell's counts.
    changed.write_text("".join(drv.canonical(s) + "\n" for s in samples[1:]))
    assert drv.check(changed, BASELINES)
    # Quiet samples with other values change the statistic.
    quiet = [
        dict(
            s,
            load_before=load(1.0),
            load_after=load(1.0),
            noisy=False,
            peak_rss_bytes=s["peak_rss_bytes"] + n,
        )
        for n, s in enumerate(samples)
    ]
    changed.write_text("".join(drv.canonical(s) + "\n" for s in quiet))
    assert drv.check(changed, BASELINES)
    # A flag that contradicts its load is reported, not raised.
    flipped = [dict(s, noisy=not s["noisy"]) for s in samples]
    changed.write_text("".join(drv.canonical(s) + "\n" for s in flipped))
    assert any("noisy" in p for p in drv.check(changed, BASELINES))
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
    for key in ("DE38", "DE44h", "fanout-reopen-wasi/journal-deliveries"):
        assert pending[key]["owner"], key
        assert pending[key]["reason"], key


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
