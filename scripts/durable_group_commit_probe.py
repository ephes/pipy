"""DE45f: measure group commit and decide D1.

The comparison of ``docs/specs/2026-12-09-durable-de45-slices.md``, section
"DE45f — measure group commit and decide D1": two faux workloads (one tool;
three parallel tools; each ends in a streamed answer) on 1, 8, 32, 64 and
128 independent conversations in one Session, 0/1/4/20 ms per storage call,
Memory and local SQLite, three engines:

* ``pi-grouped`` — unmodified Pi f9a26365 (group commit), the oracle;
* ``pi-serial`` — the same snapshot with ``MAX_OUTSTANDING`` set to 1 in
  ``packages/durable/src/session/session.ts``: a Session job starts only
  after the previous job's outcome was delivered, which for a writing job is
  after its publication. That is D1's schedule (one batch per call, nothing
  runs while a commit is stored); the batch histogram shows it;
* ``pipy-d1`` — unmodified pipy (``durable_group_commit_native.py``).

Commands:

* ``snapshot --pi-source CHECKOUT --out DIR`` builds ``DIR/grouped`` (``git
  archive`` of the pin, ``npm ci --offline`` from the local npm cache) and
  ``DIR/serial`` (a copy with the one-line control patch) and checks both.
* ``run --engine E --cell ID --snapshots DIR`` runs one child and prints it.
* ``measure --cell ID --snapshots DIR --samples FILE`` records one cell
  sample: one warm-up run per engine, then five measured runs per engine in
  alternating order (k odd: grouped, serial, pipy; k even: reversed), each a
  fresh process with a private store; host load before and after, the
  heavy-slot pool evidence and the noisy/overlapped flags of DE45a2
  (``durable_budget_baselines.py``). Run inside ``heavy-slot --exclusive``.
* ``aggregate --samples FILE --out FILE`` and ``check``: the per-cell
  medians, gains and the fixed decision rule.
* ``cells`` lists the cell ids, the two decisive cells first.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import durable_budget_baselines as base  # noqa: E402
from durable_group_commit_native import length, union  # noqa: E402

SCHEMA = 1
PIN = "f9a26365568127461c47a07a37dcb42c140a3ac5"
PIN_TREE = "b7734e15f2c1a10846284f77034a2214746a4da6"
SESSION_TS = "packages/durable/src/session/session.ts"
CONTROL_FROM = "const MAX_OUTSTANDING = 256;"
CONTROL_TO = "const MAX_OUTSTANDING = 1;"
RESOLVER = "packages/coding-agent/src/experimental/source-resolver.ts"
PROBE_MTS = SCRIPTS / "durable_reference" / "group_commit_probe.mts"
NATIVE = SCRIPTS / "durable_group_commit_native.py"
SNAPSHOT_PROBE = "de45f-probe.mts"
WORKLOADS = ("one-tool", "three-tools")
COUNTS = (1, 8, 32, 64, 128)
DELAYS_MS = (0, 1, 4, 20)
BACKENDS = ("memory", "sqlite")
ENGINES = ("pi-grouped", "pi-serial", "pipy-d1")
WARMUP = 1
MEASURED = 5
THRESHOLD = 0.25
QUALIFYING_PAIRS = 4
DECISIVE = ("one-tool/sqlite/0ms/32", "three-tools/sqlite/0ms/32")


def cell_id(workload: str, backend: str, delay: int, count: int) -> str:
    return f"{workload}/{backend}/{delay}ms/{count}"


def parse_cell(cell: str) -> tuple[str, str, int, int]:
    workload, backend, delay, count = cell.split("/")
    if (
        workload not in WORKLOADS
        or backend not in BACKENDS
        or not delay.endswith("ms")
        or int(delay[:-2]) not in DELAYS_MS
        or int(count) not in COUNTS
    ):
        raise SystemExit(f"unknown cell {cell}")
    return workload, backend, int(delay[:-2]), int(count)


def cells() -> list[str]:
    """Decisive cells first, then by expected cost (count, then delay)."""
    rest = [
        cell_id(w, b, d, n)
        for n in COUNTS
        for d in DELAYS_MS
        for b in BACKENDS
        for w in WORKLOADS
        if cell_id(w, b, d, n) not in DECISIVE
    ]
    return [*DECISIVE, *rest]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def workload_digest() -> str:
    """The frozen counts, the two probe sources and the statistic."""
    frozen = {
        "workloads": WORKLOADS,
        "counts": COUNTS,
        "delays_ms": DELAYS_MS,
        "backends": BACKENDS,
        "engines": ENGINES,
        "warmup": WARMUP,
        "measured": MEASURED,
        "threshold": THRESHOLD,
        "qualifying_pairs": QUALIFYING_PAIRS,
        "decisive": DECISIVE,
        "control": [CONTROL_FROM, CONTROL_TO],
        "probe_mts": sha256(PROBE_MTS),
        "native": sha256(NATIVE),
    }
    return "sha256:" + hashlib.sha256(base.canonical(frozen).encode()).hexdigest()


# -- snapshots ----------------------------------------------------------------


def snapshot(pi_source: Path, out: Path) -> dict[str, Any]:
    if out.exists():
        raise SystemExit(f"{out} exists")
    out.mkdir(mode=0o700, parents=True)
    git = [
        "git",
        "-C",
        str(pi_source),
        "--no-replace-objects",
        "-c",
        "core.attributesFile=/dev/null",
    ]
    # Only the pin's own attributes: no system, global or repository-local ones.
    env = {**os.environ, "GIT_ATTR_NOSYSTEM": "1"}
    local = Path(
        subprocess.run(
            [
                *git,
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "info/attributes",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    )
    if local.exists() and local.read_bytes().strip():
        raise SystemExit(
            f"{local} sets attributes; the archive must use the pin's only"
        )
    tree = subprocess.run(
        [*git, "rev-parse", f"{PIN}^{{tree}}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if tree != PIN_TREE:
        raise SystemExit(f"pin tree {tree} is not {PIN_TREE}")
    grouped = out / "grouped"
    grouped.mkdir()
    archive = subprocess.run(
        [*git, "archive", PIN], capture_output=True, check=True, env=env
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(grouped)], input=archive, check=True)
    # The archived bytes are the reference (git archive applies the pin's
    # export attributes, such as CRLF for its .bat/.ps1 files); the paths
    # must be exactly the pinned tree's.
    archived = snapshot_listing(grouped)
    tree_paths = pin_listing(pi_source)
    if set(archived) != set(tree_paths):
        raise SystemExit("archive paths differ from the pinned tree")
    converted = sorted(k for k in archived if archived[k] != tree_paths[k])
    for path in converted:
        # A difference is allowed only where the pin declares eol=crlf and
        # the archived bytes are the blob with CRLF line ends.
        eol = subprocess.run(
            [*git, "check-attr", "--source", PIN, "eol", "--", path],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        ).stdout.strip()
        blob = subprocess.run(
            [*git, "cat-file", "blob", tree_paths[path]],
            capture_output=True,
            check=True,
        ).stdout
        crlf = blob.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        if not eol.endswith(": eol: crlf") or (grouped / path).read_bytes() != crlf:
            raise SystemExit(f"{path}: archived bytes differ from the pinned blob")
    # Offline: only what the local npm cache already holds.
    subprocess.run(
        ["npm", "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund"],
        cwd=grouped,
        check=True,
        timeout=900,
    )
    (out / "pin-tree.json").write_text(
        json.dumps({"files": archived, "converted": converted}, sort_keys=True),
        encoding="utf-8",
    )
    serial = out / "serial"
    shutil.copytree(grouped, serial, symlinks=True)
    source = serial / SESSION_TS
    data = source.read_bytes()
    if data.count(CONTROL_FROM.encode()) != 1:
        raise SystemExit("control line not found exactly once")
    source.write_bytes(data.replace(CONTROL_FROM.encode(), CONTROL_TO.encode()))
    return verify_snapshots(out)


def git_blob(path: Path) -> str:
    """The git blob id of a file (or of a symlink's target)."""
    data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
    return hashlib.sha1(
        b"blob %d\0" % len(data) + data, usedforsecurity=False
    ).hexdigest()


def pin_listing(pi_source: Path) -> dict[str, str]:
    """Every blob path of the pinned tree with its blob id."""
    out = subprocess.run(
        [
            "git",
            "-C",
            str(pi_source),
            "--no-replace-objects",
            "ls-tree",
            "-r",
            "-z",
            PIN_TREE,
        ],
        capture_output=True,
        check=True,
    ).stdout.decode()
    listing = {}
    for record in filter(None, out.split("\0")):
        meta, path = record.split("\t", 1)
        _mode, kind, blob = meta.split()
        if kind == "blob":
            listing[path] = blob
    return listing


def snapshot_listing(root: Path) -> dict[str, str]:
    """Every source file of a snapshot (installed node_modules and the probe aside)."""
    found = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if "node_modules" in rel.parts or str(rel) == SNAPSHOT_PROBE:
            continue
        if path.is_symlink() or path.is_file():
            found[str(rel)] = git_blob(path)
    return found


def verify_snapshots(out: Path) -> dict[str, Any]:
    """The grouped snapshot is the pinned tree; the serial one differs from it
    in the control line of session.ts only; the probe is current."""
    recorded = json.loads((out / "pin-tree.json").read_text(encoding="utf-8"))
    pinned = recorded["files"]
    grouped = snapshot_listing(out / "grouped")
    if grouped != pinned:
        raise SystemExit("grouped snapshot differs from the pinned tree")
    text = (out / "grouped" / SESSION_TS).read_bytes()
    if text.count(CONTROL_FROM.encode()) != 1:
        raise SystemExit("control line not found exactly once")
    control = text.replace(CONTROL_FROM.encode(), CONTROL_TO.encode())
    expected = {
        **pinned,
        SESSION_TS: hashlib.sha1(
            b"blob %d\0" % len(control) + control, usedforsecurity=False
        ).hexdigest(),
    }
    if snapshot_listing(out / "serial") != expected:
        raise SystemExit("serial snapshot is not the pinned tree plus the control line")
    found: dict[str, Any] = {}
    for name in ("grouped", "serial"):
        shutil.copyfile(PROBE_MTS, out / name / SNAPSHOT_PROBE)
        found[name] = {"session_ts": sha256(out / name / SESSION_TS)}
    found["source_files"] = len(pinned)
    found["export_converted"] = recorded["converted"]
    found["probe_mts"] = sha256(PROBE_MTS)
    return found


def node_version() -> str:
    return subprocess.run(
        ["node", "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()


# -- one run --------------------------------------------------------------------


def command(engine: str, cell: str, snapshots: Path) -> tuple[list[str], Path | None]:
    workload, backend, delay, count = parse_cell(cell)
    args = [workload, str(count), str(delay), backend]
    if engine == "pipy-d1":
        return [sys.executable, "-I", str(NATIVE), *args], None
    root = snapshots.resolve() / ("grouped" if engine == "pi-grouped" else "serial")
    return [
        "node",
        "--import",
        str(root / RESOLVER),
        str(root / SNAPSHOT_PROBE),
        *args,
    ], root


def histogram(sizes: list[int]) -> dict[str, int]:
    out: dict[str, int] = {}
    for size in sizes:
        out[str(size)] = out.get(str(size), 0) + 1
    return dict(sorted(out.items(), key=lambda item: int(item[0])))


def run_child(
    engine: str,
    cell: str,
    snapshots: Path,
    timeout: float,
    load: float | None = None,
) -> dict[str, Any]:
    """One child run; ``load`` is the 1-minute load already read right before it."""
    argv, cwd = command(engine, cell, snapshots)
    if load is None:
        load = base.host_load()["load_1m"]
    started = time.perf_counter()
    with tempfile.TemporaryFile() as errors:
        child = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=errors)
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        try:
            out = child.stdout.read() if child.stdout else b""
            _pid, status, usage = os.wait4(child.pid, 0)
        finally:
            timer.cancel()
        errors.seek(0)
        err = errors.read()
    record: dict[str, Any] = {
        "engine": engine,
        "load_1m_before": load,
        "wall_s": round(time.perf_counter() - started, 6),
        "exit": os.waitstatus_to_exitcode(status),
        "peak_rss_bytes": base._maxrss_bytes(usage.ru_maxrss),
        "cpu_s": round(usage.ru_utime + usage.ru_stime, 6),
    }
    if record["exit"] != 0:
        record["error"] = err.decode(errors="replace")[-2000:]
        return record
    metrics = json.loads(out)
    if "storage_intervals_s" in metrics:
        metrics["storage_time_s"] = length(
            union([(a, b) for a, b in metrics.pop("storage_intervals_s")])
        )
    metrics["batch_histogram"] = histogram(metrics.pop("batch_sizes"))
    record["metrics"] = metrics
    return record


def order(k: int) -> tuple[str, ...]:
    return ENGINES if k % 2 == 1 else tuple(reversed(ENGINES))


START_LOAD = 0.9


def measure(
    cell: str, snapshots: Path, samples: Path, timeout: float
) -> dict[str, Any] | None:
    """One cell sample, or None (nothing run or written) when the 1-minute
    load is above ``START_LOAD`` at the start."""
    parse_cell(cell)
    snapshot_ids = verify_snapshots(snapshots)
    own_slot = os.environ.get("HEAVY_SLOT_HELD") or None
    if own_slot == "none":
        own_slot = None
    pool = os.environ.get("HEAVY_SLOT_HELD_DIR") or None
    since = time.time()
    pool_status = base._pool_status(pool) if own_slot else None
    before = base.host_load()
    # The gate reads the recorded start load, right before the first child.
    if before["load_1m"] > START_LOAD:
        return None
    runs = []
    # The first child starts on the gate's own reading.
    start: float | None = before["load_1m"]
    for engine in order(0):
        runs.append({"k": 0, **run_child(engine, cell, snapshots, timeout, start)})
        start = None
    for k in range(1, MEASURED + 1):
        for engine in order(k):
            runs.append({"k": k, **run_child(engine, cell, snapshots, timeout)})
    after = base.host_load()
    until = time.time()
    heavy: dict[str, Any] = {"pool": pool, "slot": own_slot}
    if pool is None or own_slot is None:
        heavy.update(
            slot=None,
            held_at_start=[],
            started_during=[],
            held_at_end=[],
            unproven=["not run in a heavy-slot slot"],
        )
    elif pool_status is None:
        heavy.update(
            held_at_start=[],
            started_during=[],
            held_at_end=[],
            unproven=["no pool status"],
        )
    else:
        heavy.update(base.pool_evidence(pool, own_slot, pool_status, since, until))
    record = {
        "schema": SCHEMA,
        "slice": "DE45f",
        "cell": cell,
        "workload_digest": workload_digest(),
        "build": {"pipy_src_tree": base._git("rev-parse", "HEAD:src"), "pi_pin": PIN},
        "snapshots": snapshot_ids,
        "machine": {
            **base.machine(),
            "node": node_version(),
            "node_timer": "performance.now",
        },
        "durability": {
            "pi_sqlite": "node:sqlite, journal_mode WAL, synchronous NORMAL",
            "pipy_sqlite": "open_sqlite_storage durability normal: WAL, synchronous NORMAL",
        },
        "heavy_slot": heavy,
        "overlap": base.overlapped(heavy),
        "load_before": before,
        "load_after": after,
        "start_load_ok": before["load_1m"] <= START_LOAD,
        "noisy": base.noisy(before, after),
        "runs": runs,
    }
    with samples.open("a", encoding="utf-8") as handle:
        handle.write(base.canonical(record) + "\n")
    return record


# -- aggregate --------------------------------------------------------------------


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(q * (len(ordered) - 1)))))
    return ordered[index]


def _engine_summary(runs: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in runs if r["exit"] == 0]
    out: dict[str, Any] = {"runs": len(runs), "failed": len(runs) - len(ok)}
    if not ok:
        return out
    m = [r["metrics"] for r in ok]
    rate = [x["completed_runs"] / x["elapsed_s"] for x in m]
    hist: dict[str, int] = {}
    for x in m:
        for size, n in x["batch_histogram"].items():
            hist[size] = hist.get(size, 0) + n
    calls = [
        (x["storage_calls"]["commit"] + x["storage_calls"]["read"])
        / x["completed_runs"]
        for x in m
    ]
    out.update(
        runs_per_s=[round(v, 6) for v in rate],
        median_runs_per_s=statistics.median(rate),
        min_runs_per_s=min(rate),
        max_runs_per_s=max(rate),
        median_commits_per_s=statistics.median(
            x["commits"] / x["elapsed_s"] for x in m
        ),
        median_p50_latency_s=statistics.median(
            _pct(x["run_latency_s"], 0.5) for x in m
        ),
        median_p95_latency_s=statistics.median(
            _pct(x["run_latency_s"], 0.95) for x in m
        ),
        median_cold_s=statistics.median(x["cold_s"] for x in m),
        median_storage_calls_per_run=statistics.median(calls),
        median_commit_calls_per_run=statistics.median(
            x["storage_calls"]["commit"] / x["completed_runs"] for x in m
        ),
        median_commits_per_run=statistics.median(
            x["commits"] / x["completed_runs"] for x in m
        ),
        median_storage_time_fraction=statistics.median(
            x["storage_time_s"] / x["elapsed_s"] for x in m
        ),
        median_cpu_s=statistics.median(r["cpu_s"] for r in ok),
        median_peak_rss_bytes=statistics.median(r["peak_rss_bytes"] for r in ok),
        batch_histogram=dict(sorted(hist.items(), key=lambda item: int(item[0]))),
        completed_runs=sorted({x["completed_runs"] for x in m}),
        tool_results=sorted({x["tool_results"] for x in m}),
    )
    if "storage_line_wait_s" in m[0]:
        out.update(
            median_storage_line_wait_fraction=statistics.median(
                x["storage_line_wait_s"] / x["run_time_s"] for x in m
            ),
            median_line_wait_fraction=statistics.median(
                x["line_wait_s"] / x["run_time_s"] for x in m
            ),
            median_line_tickets_per_run=statistics.median(
                x["line_tickets"] / x["completed_runs"] for x in m
            ),
        )
    return out


def summarize(sample: dict[str, Any]) -> dict[str, Any]:
    measured = [r for r in sample["runs"] if r["k"] >= 1]
    engines = {
        e: _engine_summary([r for r in measured if r["engine"] == e]) for e in ENGINES
    }
    gains: list[float | None] = []
    for k in range(1, MEASURED + 1):
        pair = {r["engine"]: r for r in measured if r["k"] == k}
        g, s = pair.get("pi-grouped"), pair.get("pi-serial")
        if g is None or s is None or g["exit"] or s["exit"]:
            gains.append(None)
            continue
        rg = g["metrics"]["completed_runs"] / g["metrics"]["elapsed_s"]
        rs = s["metrics"]["completed_runs"] / s["metrics"]["elapsed_s"]
        gains.append(rg / rs - 1)
    valid = [g for g in gains if g is not None]
    summary: dict[str, Any] = {"engines": engines, "gains": gains}
    if len(valid) == MEASURED:
        summary["median_gain"] = statistics.median(valid)
        summary["qualifying_pairs"] = sum(1 for g in valid if g >= THRESHOLD)
    serial_calls = engines["pi-serial"].get("median_commit_calls_per_run")
    grouped_calls = engines["pi-grouped"].get("median_commit_calls_per_run")
    if serial_calls and grouped_calls is not None:
        summary["pi_commit_call_reduction"] = 1 - grouped_calls / serial_calls
    serial_hist = engines["pi-serial"].get("batch_histogram")
    summary["control_one_batch_per_call"] = serial_hist is not None and set(
        serial_hist
    ) == {"1"}
    summary["same_useful_work"] = all(
        engines[e].get("completed_runs") == engines["pi-grouped"].get("completed_runs")
        and engines[e].get("tool_results") == engines["pi-grouped"].get("tool_results")
        for e in ENGINES
    )
    return summary


def complete(sample: dict[str, Any]) -> bool:
    """One warm-up and the measured runs, exactly once per engine and k."""
    found = sorted((r["engine"], r["k"]) for r in sample["runs"])
    return found == sorted((e, k) for e in ENGINES for k in range(MEASURED + 1))


def quiet(sample: dict[str, Any]) -> bool:
    return (
        not sample["noisy"]
        and not sample["overlap"]
        and sample["start_load_ok"]
        and complete(sample)
        and all(r["exit"] == 0 for r in sample["runs"])
    )


def decide(cell: str, sets: list[dict[str, Any]]) -> dict[str, Any]:
    """The fixed rule for one decisive workload: the first quiet set, or the
    second when the first's median reaches 25% with three or fewer pairs."""
    first = sets[0]
    if not (first["control_one_batch_per_call"] and first["same_useful_work"]):
        # An invalid control's gains can neither decide nor trigger a repeat.
        return {"cell": cell, "status": "invalid-control", "set": 1}
    deciding = first
    repeat = (
        first.get("median_gain", 0) >= THRESHOLD
        and first.get("qualifying_pairs", 0) <= QUALIFYING_PAIRS - 1
    )
    if repeat:
        if len(sets) < 2:
            return {"cell": cell, "status": "repeat-pending"}
        deciding = sets[1]
    valid = deciding["control_one_batch_per_call"] and deciding["same_useful_work"]
    if not valid or "median_gain" not in deciding:
        # A control that cannot reproduce D1's schedule and useful work
        # invalidates the attribution: an open measurement, not a decision.
        return {"cell": cell, "status": "invalid-control", "set": 2 if repeat else 1}
    pipy = deciding["engines"]["pipy-d1"]["median_storage_line_wait_fraction"]
    qualifies = (
        deciding["median_gain"] >= THRESHOLD
        and deciding["qualifying_pairs"] >= QUALIFYING_PAIRS
        and pipy >= THRESHOLD
    )
    return {
        "cell": cell,
        "status": "decided",
        "set": 2 if repeat else 1,
        "median_gain": deciding.get("median_gain"),
        "qualifying_pairs": deciding.get("qualifying_pairs"),
        "pipy_storage_line_wait_fraction": pipy,
        "qualifies": qualifies,
    }


def aggregate(samples: list[dict[str, Any]]) -> dict[str, Any]:  # noqa: C901
    digest = workload_digest()
    out_cells: dict[str, Any] = {}
    for cell in cells():
        mine = [s for s in samples if s["cell"] == cell]
        for s in mine:
            if s["workload_digest"] != digest:
                raise ValueError(f"{cell}: sample of another workload digest")
            if s["noisy"] != base.noisy(s["load_before"], s["load_after"]):
                raise ValueError(f"{cell}: noisy flag contradicts the load")
            if s["overlap"] != base.overlapped(s["heavy_slot"]):
                raise ValueError(f"{cell}: overlap flag contradicts the pool")
            if s["start_load_ok"] != (s["load_before"]["load_1m"] <= START_LOAD):
                raise ValueError(f"{cell}: start-load flag contradicts the load")
        good = [s for s in mine if quiet(s)]
        entry: dict[str, Any] = {
            "samples": len(mine),
            "quiet": len(good),
            "not_counted": [
                {
                    "noisy": s["noisy"],
                    "overlap": s["overlap"],
                    "start_load_ok": s["start_load_ok"],
                    "failed": sum(1 for r in s["runs"] if r["exit"] != 0),
                }
                for s in mine
                if not quiet(s)
            ],
        }
        if not good:
            # No quiet sample yet: the next quiet window measures the cell.
            entry["status"] = "pending-quiet"
        else:
            entry["status"] = "measured"
            entry["sets"] = [summarize(s) for s in good[:2]]
        out_cells[cell] = entry
    decisions = []
    for cell in DECISIVE:
        entry = out_cells[cell]
        if entry["status"] != "measured":
            decisions.append({"cell": cell, "status": entry["status"]})
        else:
            decisions.append(decide(cell, entry["sets"]))
    if any(d["status"] != "decided" for d in decisions):
        # A noisy or incomplete comparison is an open measurement, never a decision.
        verdict = "open"
    elif any(d["qualifies"] for d in decisions):
        verdict = "replace-d1"
    else:
        # The rule retains D1 only if DE45g's budgets pass as well.
        verdict = "retain-d1-if-budgets-pass"
    return {
        "schema": SCHEMA,
        "slice": "DE45f",
        "workload_digest": digest,
        "statistic": (
            "per cell the first quiet sample (start at a 1-minute load of at most 0.9, "
            "at most 2 before and after, no other heavy-slot command, no failed run); "
            "g_k = grouped runs/s / serial runs/s - 1 over five alternating pairs; a "
            "decisive workload qualifies with median g >= 25%, g_k >= 25% in four of "
            "five pairs, pipy storage-line wait >= 25% of run time and a valid control"
        ),
        "decisions": decisions,
        "verdict": verdict,
        "cells": out_cells,
    }


def load(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("--pi-source", required=True, type=Path)
    snap.add_argument("--out", required=True, type=Path)
    one = sub.add_parser("run")
    one.add_argument("--engine", required=True, choices=ENGINES)
    one.add_argument("--cell", required=True)
    one.add_argument("--snapshots", required=True, type=Path)
    one.add_argument("--timeout", type=float, default=600.0)
    rec = sub.add_parser("measure")
    rec.add_argument("--cell", required=True)
    rec.add_argument("--snapshots", required=True, type=Path)
    rec.add_argument("--samples", required=True, type=Path)
    rec.add_argument("--timeout", type=float, default=600.0)
    agg = sub.add_parser("aggregate")
    agg.add_argument("--samples", required=True, type=Path)
    agg.add_argument("--out", required=True, type=Path)
    chk = sub.add_parser("check")
    chk.add_argument("--samples", required=True, type=Path)
    chk.add_argument("--result", required=True, type=Path)
    sub.add_parser("cells")
    sub.add_parser("digest")
    args = parser.parse_args(argv)
    if args.command == "snapshot":
        print(base.canonical(snapshot(args.pi_source, args.out)))
        return 0
    if args.command == "run":
        print(
            base.canonical(
                run_child(args.engine, args.cell, args.snapshots, args.timeout)
            )
        )
        return 0
    if args.command == "measure":
        record = measure(args.cell, args.snapshots, args.samples, args.timeout)
        if record is None:
            print(f"{args.cell}: 1-minute load above {START_LOAD}, no sample")
            return 99
        summary = summarize(record)
        print(
            base.canonical(
                {
                    "cell": args.cell,
                    "noisy": record["noisy"],
                    "overlap": record["overlap"],
                    "start_load_ok": record["start_load_ok"],
                    "failed": sum(1 for r in record["runs"] if r["exit"] != 0),
                    "median_gain": summary.get("median_gain"),
                    "pipy": summary["engines"]["pipy-d1"].get("median_runs_per_s"),
                }
            )
        )
        return 0 if quiet(record) else 1
    if args.command == "aggregate":
        result = aggregate(load(args.samples))
        args.out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
        print(result["verdict"])
        return 0
    if args.command == "check":
        expected = aggregate(load(args.samples))
        recorded = json.loads(args.result.read_text(encoding="utf-8"))
        same = base.canonical(expected) == base.canonical(recorded)
        print(
            "result: OK" if same else "result differs from the aggregate of the samples"
        )
        return 0 if same else 1
    if args.command == "digest":
        print(workload_digest())
        return 0
    for cell in cells():
        print(cell)
    return 0


if __name__ == "__main__":
    sys.exit(main())
