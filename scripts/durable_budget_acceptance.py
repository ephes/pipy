"""DE45g: budgets and acceptance (``docs/specs/2026-12-09-durable-de45-slices.md``).

The DE45g table has six workloads. Their cells are of three kinds:

* **count** cells check counts, reads, tokens, bytes and ratios within one
  run. They do not depend on the host's load and need no baseline.
* **ceiling** cells check an absolute time or size ceiling (DE03d1, DE27f
  reads under 5 s). A sample taken under load counts when it passes; one that
  fails only on time while the host was loaded is ``retry-quiet``.
* **relative** cells are DE45a2's time/RSS cells without a ceiling. Their
  workloads, sample rules and baselines stay in
  ``scripts/durable_budget_baselines.py``: a candidate sample is that
  driver's ``measure`` with ``--build`` naming the candidate and the
  candidate samples file below, on the baseline's host. This driver only
  compares (``aggregate``); a cell without a baseline or without five quiet
  candidate samples is ``pending-quiet``.

Commands:

* ``cells`` lists the count and ceiling cells.
* ``sample --cell ID`` runs one cell in this process and prints its metrics.
* ``run --cell ID --samples FILE`` records the host load before and after one
  ``sample`` child, its peak RSS (``wait4``) and CPU time, and appends one raw
  line to ``FILE``.
* ``aggregate`` writes the receipt: one row per DE45g workload with every
  cell's status, the recorded raw values and the checks recomputed from them.
* ``check`` recomputes the receipt and the workload digest; exit 1 on any
  difference.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import contextlib
import hashlib
import json
import os
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import durable_budget_baselines as base  # noqa: E402

SCHEMA = 1
SLICE = "DE45g"
# The origin/main commit this audit's driver was written on (DE45f landed).
BASED_ON = "103581bb"

ROWS: dict[str, str] = {
    "de03d1": "DE03d1 current-base SQLite",
    "de27f": "DE27f history/cache",
    "u18-u19": "U18/U19 scheduler and cache",
    "de28f": "DE28f watch publication and cold history",
    "progress-output": "Progress and output (U20/U21/U58)",
    "fanout-wasi": "Fanout, reopen and WASI",
}
# The DE45a2 workload of each relative cell and the DE45g row it belongs to.
RELATIVE_ROWS = {
    "de27f-write-tail": "de27f",
    "de28f-publication": "de28f",
    "fanout-reopen": "fanout-wasi",
    # DE45g7: the journal-delivery cells (DE45a2's former pending item).
    "wasi-journal-reopen": "fanout-wasi",
}
# DE45a2's pending items and the row they belong to (``None``: no table row).
PENDING_ROWS: dict[str, str | None] = {
    "DE38": "fanout-wasi",
    "DE44h": None,
}

# -- frozen workload counts and limits ------------------------------------------

DE27F_READ_S = 5.0
DE27F_TAILS = {"memory": (0, 16, 128, 1_024), "sqlite": (0, 16, 128, 512)}
DE27F_SEGMENT = 128
DE27F_FORK_DEPTH = 8
DE27F_FORK_ENTRIES = 32
DE27F_PAGE = 100
DE27F_LONG_TAIL = 2_000
DE27F_APPENDS = 10
RETENTION_ENTRIES = 40
RETENTION_DEFAULT_MS = 600_000.0
U18_CONVERSATIONS = (1, 4)
# 0 idle is the reference: any visit of an unrelated conversation adds to it.
U19_IDLE = (0, 1, 100, 1_000)
U19_KEPT = 16
U19_ENDED_TASKS = 256
DE28F_WATCHERS = (1, 16)
DE28F_ITEMS = 1_024
DE28F_PER_WATCHER = 64
DE28F_HISTORY_MIB = (1, 16)
DE28F_SUPPORTED_WATCHERS = base.PUBLICATION_WATCHERS
# DE45a's preregistered progress/output workload, on both paths since DE45g3
# removed the assistant message's 262,144-character cap (DE45g-F3; before,
# the generation path ran 100 and 200 chunks and probed 1,000 and 2,000).
PROGRESS_CHUNKS = (1_000, 2_000)
PROGRESS_CHUNK_BYTES = 1_024
PROGRESS_RUNS = 5
PROGRESS_PATHS = ("generation", "tool")
PROGRESS_MAX_RATIO = 2.5
OUTPUT_STREAMS_MIB = (1, 2)
OUTPUT_CHUNK = 4_096
# 64-byte lines meet the byte cap first, 16-byte lines the 2,000-line cap.
OUTPUT_LINE_BYTES = (64, 16)
# DE45g4 (gap DE45g-G1): shell spill files and nested images. One 1x1 PNG, the image block every nested result carries twice.
SPILL_IMAGE = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
# The shell calls: (line bytes, lines). 100 lines of 64 bytes stay below
# both spill thresholds; the others cross the byte threshold (64-byte lines)
# or the 2,000-line threshold first (16-byte lines) at 1 and 2 MiB.
SPILL_CALLS = (
    (64, 100),
    # Exactly at each threshold (kept, no spill) and one line past it.
    (64, 800),
    (64, 801),
    (16, 2_000),
    (16, 2_001),
    *((width, (mib << 20) // width) for width in OUTPUT_LINE_BYTES for mib in (1, 2)),
)
# A spilling command that then waits until it is signalled, or ends on its
# own after 300 s (longer than the close and the probe after it, so it
# never ends by itself inside the measured window): the Session closes
# while it runs.
SPILL_INTERRUPTED = (
    f"yes {'x' * 63} | head -n 16384; "
    "i=0; while [ $i -lt 300 ]; do sleep 1; i=$((i + 1)); done"
)
# The nested image calls: (line bytes, lines) of text around two images. A
# tool's own result text holds at most 65,536 characters
# (``ToolExecutionResult``), so the cut cases stay below it: 60 KiB of
# 64-byte lines pass the 51,200-byte window first, 4,000 16-byte lines the
# 2,000-line window; 100 lines are kept whole.
NESTED_IMAGE_CALLS = ((64, 100), (64, 960), (16, 4_000))
FANOUT_TASKS = (32, 128)
FANOUT_REOPENS = 3
WAIT_S = 120.0


def _cell(
    row: str,
    kind: str,
    backend: str,
    size: dict[str, Any],
    iterations: dict[str, Any],
    warm: str,
    limits: dict[str, Any],
) -> dict[str, Any]:
    return {
        "row": row,
        "kind": kind,
        "backend": backend,
        "size": size,
        "iterations": iterations,
        "warm": warm,
        "limits": limits,
    }


def _check_cells() -> dict[str, dict[str, Any]]:
    cells: dict[str, dict[str, Any]] = {
        "de03d1/sqlite": _cell(
            "de03d1",
            "ceiling",
            "sqlite",
            {"entries": 1_000, "tasks": 300, "documents": 300, "batch": 100},
            {"read_rounds": 3, "write_samples": 3, "modes": ["clean", "unclean"]},
            "cold",
            {
                "seed_s": 30,
                "read_s": 30,
                "open_s": 15,
                "write_sample_s": 15,
                "database_bytes": 16 << 20,
                "wal_bytes": 32 << 20,
                "child_watchdog_s": 120,
            },
        )
    }
    for backend in ("memory", "sqlite"):
        cells[f"de27f-reads/{backend}"] = _cell(
            "de27f",
            "ceiling",
            backend,
            {
                "tails": list(DE27F_TAILS[backend]),
                "segment": DE27F_SEGMENT,
                "fork_depth": DE27F_FORK_DEPTH,
                "fork_entries": DE27F_FORK_ENTRIES,
                "page": DE27F_PAGE,
                "long_tail": DE27F_LONG_TAIL,
                "appends": DE27F_APPENDS,
            },
            {"reads": "one per case; sweep every 7th point of both segments"},
            "warm",
            {"read_s": DE27F_READ_S, "appended_rows_per_read": 1},
        )
        cells[f"de27f-retention/{backend}"] = _cell(
            "de27f",
            "count",
            backend,
            {"entries": RETENTION_ENTRIES, "retention_ms": [0, RETENTION_DEFAULT_MS]},
            {"reads": 3, "reopen": backend == "sqlite"},
            "warm",
            {"view_differences": 0, "zero_retention_kept": 0},
        )
        cells[f"u18-reads/{backend}"] = _cell(
            "u18-u19",
            "count",
            backend,
            {"workload": "one-tool", "conversations": list(U18_CONVERSATIONS)},
            {"warmup_runs": 1, "measured_runs": "one per conversation"},
            "warm",
            {"unattributed_reads": 0, "pi_reads_per_run": 0},
        )
        cells[f"u19-idle/{backend}"] = _cell(
            "u18-u19",
            "count",
            backend,
            {"idle_conversations": list(U19_IDLE), "kept_contexts": U19_KEPT},
            {"timed": "one task run and one entry commit on the busy conversation"},
            "warm",
            {
                "added_reads": 0,
                "added_rows": 0,
                "contexts_after_expiry": 0,
                "retained_after_close": 0,
            },
        )
        cells[f"progress-linearity/{backend}"] = _cell(
            "progress-output",
            "count",
            backend,
            {
                "paths": list(PROGRESS_PATHS),
                "chunks": list(PROGRESS_CHUNKS),
                "starting_state": "an empty store per run",
                "chunk_bytes": PROGRESS_CHUNK_BYTES,
                "content": "Pi tool-output bench line with a numbered prefix per chunk",
            },
            {"warmup_runs": 1, "measured_runs": PROGRESS_RUNS},
            "warm",
            {
                "bytes_ratio": PROGRESS_MAX_RATIO,
                "cpu_ratio": PROGRESS_MAX_RATIO,
                "max_partial_ratio": 1.25,
                "extra_commits": 8,
                "usage_settlements": 1,
                "held_after_end": 0,
            },
        )
        cells[f"de28f-history/{backend}"] = _cell(
            "de28f",
            "count",
            backend,
            {
                "history_mib": list(DE28F_HISTORY_MIB),
                "watchers": DE28F_SUPPORTED_WATCHERS,
                "entry_bytes": base.PUBLICATION_ENTRY_BYTES,
            },
            {"timed_publications": 1},
            "warm",
            {"added_history_reads": 0, "lost_entries": 0},
        )
    for backend in ("memory", "sqlite", "reopen"):
        cells[f"de28f-tokens/{backend}"] = _cell(
            "de28f",
            "count",
            backend,
            {"watchers": [0, *DE28F_WATCHERS], "items": DE28F_ITEMS},
            {"publications": ["foreign", "watched"]},
            "warm",
            {"per_watcher_tokens": DE28F_PER_WATCHER, "value_multiple": 4},
        )
    cells["u19-ended-tasks/memory"] = _cell(
        "u18-u19",
        "count",
        "memory",
        {"tasks": U19_ENDED_TASKS},
        {"runs": U19_ENDED_TASKS},
        "warm",
        {"index_after_end": 0, "mirror_after_end": 0, "recent_ended_max": 64},
    )
    for backend in ("memory", "sqlite"):
        cells[f"output-spill/{backend}"] = _cell(
            "progress-output",
            "count",
            backend,
            {
                "shell_calls": [list(call) for call in SPILL_CALLS],
                "nested_image_calls": [list(call) for call in NESTED_IMAGE_CALLS],
                "images_per_result": 2,
            },
            {"turns": 1, "then": "close"},
            "warm",
            {
                "window_bytes": 50 * 1024,
                "window_lines": 2_000,
                "spill_after_bytes": 50 * 1024,
                "spill_after_lines": 2_000,
                "images_per_result": 2,
                "after_close": 0,
            },
        )
    cells["output-caps/none"] = _cell(
        "progress-output",
        "count",
        "none",
        {
            "streams_mib": list(OUTPUT_STREAMS_MIB),
            "chunk": OUTPUT_CHUNK,
            "line_bytes": list(OUTPUT_LINE_BYTES),
        },
        {"appends": "every chunk"},
        "warm",
        {
            "window_bytes": 50 * 1024,
            "window_lines": 2_000,
            "stored_factor": 2,
            "executor_peak_ratio": 1.25,
        },
    )
    for tasks in FANOUT_TASKS:
        cells[f"fanout-counts/sqlite/{tasks}"] = _cell(
            "fanout-wasi",
            "count",
            "sqlite",
            {"tasks": tasks},
            {"reopens": FANOUT_REOPENS},
            "cold",
            {"runs_per_task_per_reopen": 1, "retained_after_close": 0},
        )
    for cell_id in REVISED:
        cells[cell_id]["revision"] = REVISED[cell_id]
    return cells


# Cells whose workload or checks changed after their first samples; the
# revision enters the cell digest, so an older sample can only be superseded.
REVISED = {
    cell_id: 2
    for cell_id in (
        "de03d1/sqlite",
        "de27f-retention/memory",
        "de27f-retention/sqlite",
        "u18-reads/memory",
        "u18-reads/sqlite",
        "u19-idle/memory",
        "u19-idle/sqlite",
        "de28f-history/memory",
        "de28f-history/sqlite",
        "progress-linearity/memory",
        "progress-linearity/sqlite",
        "output-caps/none",
    )
}
# DE45g2 (the scheduler repair of F1/F2) records the mirror's sizes and
# whole-table scans and checks them, so its cells take a new revision; its
# review added the DE15 projection cache to the U19 and fanout cells, and
# its second round the mirror checks after close to the U19 idle cells.
REVISED.update(
    {
        "u18-reads/memory": 3,
        "u18-reads/sqlite": 3,
        "u19-idle/memory": 5,
        "u19-idle/sqlite": 5,
        "u19-ended-tasks/memory": 3,
        **{f"fanout-counts/sqlite/{tasks}": 3 for tasks in FANOUT_TASKS},
    }
)
# DE45g3 (the generation repair of F3/F4): the generation path runs the
# preregistered 1,000 and 2,000 chunks, without the probes.
REVISED.update({"progress-linearity/memory": 3, "progress-linearity/sqlite": 3})
# DE45g4: the output-spill cells took calls at and one line past each spill
# threshold (revision 2, its review's first round) and exact window and
# process-group checks (revision 3, its second round) and a shell-portable
# wait in the interrupted command (revision 4, its third round).
REVISED.update({"output-spill/memory": 4, "output-spill/sqlite": 4})
CHECK_CELLS = _check_cells()


def workload_digest() -> str:
    """The frozen workloads: every count/ceiling cell, the relative cells'
    DE45a2 digests and the pending items."""
    frozen = {
        "schema": SCHEMA,
        "cells": CHECK_CELLS,
        "relative": {cell["id"]: base.cell_digest(cell["id"]) for cell in base.CELLS},
        "pending": sorted(base.PENDING),
        "retry_quiet_load_1m_above": base.NOISY_LOAD,
    }
    return "sha256:" + hashlib.sha256(base.canonical(frozen).encode()).hexdigest()


def cell_digest(cell_id: str) -> str:
    frozen = {"schema": SCHEMA, "id": cell_id, "cell": CHECK_CELLS[cell_id]}
    return "sha256:" + hashlib.sha256(base.canonical(frozen).encode()).hexdigest()


# -- shared helpers ---------------------------------------------------------------


def _storage(backend: str, root: Path, name: str = "store.sqlite") -> Any:
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    if backend == "memory":
        return MemoryStorage()
    path = root / name
    return open_sqlite_storage(str(path), mode="open" if path.exists() else "create")


def _commit(store: Any, *writes: dict[str, Any]) -> int:
    from pipy_harness.native.durable.storage import StorageWrite, commit_writes

    return int(commit_writes(store, tuple(StorageWrite(w) for w in writes)))


class _Timers:
    """Host timers that never fire (the workloads drive expiry by the clock)."""

    def set_timer(self, _callback: Callable[[], None], _delay: float) -> Any:
        return lambda: None


class _Quiet:
    def advance(self, call: Any, context: Any) -> None:
        pass

    def end(self, end: Any) -> None:
        pass


class _Counting:
    """An observer that counts its deliveries and keeps its end."""

    def __init__(self) -> None:
        self.advances = 0
        self.ended: Any = None

    def advance(self, call: Any, context: Any) -> None:
        self.advances += 1

    def end(self, end: Any) -> None:
        self.ended = end


def _check(name: str, kind: str, value: float, op: str, limit: float) -> dict[str, Any]:
    ok = value <= limit if op == "<=" else value == limit
    return {
        "name": name,
        "kind": kind,
        "value": value,
        "op": op,
        "limit": limit,
        "ok": bool(ok),
    }


# -- DE03d1 ----------------------------------------------------------------------


def de03d1(root: Path) -> dict[str, Any]:
    out = root / "de03d1"
    script = Path(__file__).resolve().parent / "durable_sqlite_workload.py"
    run = subprocess.run(
        [sys.executable, "-I", str(script), "run", "--output", str(out)],
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = run.stderr.strip().splitlines()
    metrics: dict[str, Any] = {
        "exit": run.returncode,
        "verify_error": lines[-1] if lines else "",
        "modes": {},
    }
    for mode in ("clean", "unclean"):
        result = json.loads((out / mode / "result.json").read_text())
        expected = json.loads((out / mode / "expected.json").read_text())
        metrics["modes"][mode] = {
            "seed_s": result["seed_seconds"],
            "read_s": result["read_seconds"],
            "open_s": result["reopen_seconds"],
            "write_samples_s": [s["seconds"] for s in expected["write_samples"]],
            "database_bytes": result["database_bytes"],
            "wal_bytes": result["wal_bytes"],
            "wal_after_close_bytes": result["wal_after_close_bytes"],
            "integrity": result["integrity"],
            "seed_counts": expected["seed_counts"],
        }
    return metrics


# The verifier's messages for a practical ceiling that only timing missed. It
# stops at the first mismatch, so such a run has not verified the readback
# yet: it is a time failure (retry-quiet under load), never a pass.
DE03D1_TIMING_ERRORS = ("Practical timing ceiling exceeded", "Write ceiling exceeded")


def evaluate_de03d1(m: dict[str, Any], limits: dict[str, Any]) -> list[dict[str, Any]]:
    timing_only = m["exit"] == 1 and m.get("verify_error") in DE03D1_TIMING_ERRORS
    checks = [
        _check(
            "verify exit (rows, seqs, clean and SIGKILL readback)",
            "time" if timing_only else "count",
            m["exit"],
            "==",
            0,
        )
    ]
    checks.append(
        _check(
            "clean and unclean results both recorded",
            "count",
            int(sorted(m["modes"]) == ["clean", "unclean"]),
            "==",
            1,
        )
    )
    for mode, v in m["modes"].items():
        checks += [
            _check(
                f"{mode} SQLite integrity check is ok",
                "count",
                int(v["integrity"] == [["ok"]]),
                "==",
                1,
            ),
            _check(f"{mode} seed_s", "time", v["seed_s"], "<=", limits["seed_s"]),
            _check(f"{mode} read_s", "time", v["read_s"], "<=", limits["read_s"]),
            _check(f"{mode} open_s", "time", v["open_s"], "<=", limits["open_s"]),
            _check(
                f"{mode} database_bytes",
                "count",
                v["database_bytes"],
                "<=",
                limits["database_bytes"],
            ),
            _check(
                f"{mode} wal_bytes", "count", v["wal_bytes"], "<=", limits["wal_bytes"]
            ),
        ]
        if v["write_samples_s"]:
            checks.append(
                _check(
                    f"{mode} max write sample s",
                    "time",
                    max(v["write_samples_s"]),
                    "<=",
                    limits["write_sample_s"],
                )
            )
    return checks


# -- DE27f -----------------------------------------------------------------------


def de27f_reads(backend: str, root: Path) -> dict[str, Any]:  # noqa: C901
    from pipy_harness.native.durable.context import read_context
    from pipy_harness.native.durable.context_retention import read_range
    from pipy_harness.native.durable.storage import EntryQuery, StorageWrite

    store = _storage(backend, root)
    reads: dict[str, float] = {}
    seed: dict[str, float] = {}

    def timed(name: str, read: Callable[[], Any]) -> Any:
        started = time.perf_counter()
        found = read()
        reads[name] = time.perf_counter() - started
        return found

    def record(id: int, kind: str) -> dict[str, Any]:
        return {
            "id": id,
            "kind": kind,
            "scope": {"kind": "conversation", "conversationId": 1},
            "history": "rewindable",
            "fork": "asOf",
        }

    def create(kind: str) -> int:
        id = int(store.mint_id())
        _commit(
            store,
            {
                "type": "document.create",
                "record": record(id, kind),
                "content": {"kind": "base", "version": 1, "value": {"count": 0}},
            },
        )
        return id

    def deltas(id: int, values: range) -> list[int]:
        if not values:
            return []
        batches = tuple(
            (
                StorageWrite(
                    {
                        "type": "document.change",
                        "id": id,
                        "content": {
                            "kind": "delta",
                            "version": 1,
                            "ops": [["s", ["count"], v]],
                        },
                    }
                ),
            )
            for v in values
        )
        seqs: list[int] = []
        result = store.commit(batches, lambda _i, seq: seqs.append(int(seq)))
        if result.refused is not None or len(seqs) != len(values):
            raise RuntimeError("seeding refused")
        return seqs

    def count(name: str, id: int, at: Any = "current") -> int:
        found = timed(name, lambda: store.document(id, at))
        return int(found.to_tree()["value"]["count"])

    values: dict[str, Any] = {}
    try:
        _commit(store, {"type": "conversation", "value": {"id": 1}})
        started = time.perf_counter()
        ids = {}
        for tail in DE27F_TAILS[backend]:
            ids[tail] = create(f"replay-{tail}")
            deltas(ids[tail], range(1, tail + 1))
        seed["replay_tails"] = time.perf_counter() - started
        values["replay"] = {
            str(tail): count(f"replay tail {tail}", ids[tail]) for tail in ids
        }
        started = time.perf_counter()
        hist = create("history")
        ancient = deltas(hist, range(1, DE27F_SEGMENT + 1))[-1]
        _commit(
            store,
            {
                "type": "document.change",
                "id": hist,
                "content": {
                    "kind": "base",
                    "version": 1,
                    "value": {"count": DE27F_SEGMENT},
                },
            },
        )
        recent = deltas(hist, range(DE27F_SEGMENT + 1, 2 * DE27F_SEGMENT + 1))[-1]
        seed["history"] = time.perf_counter() - started
        values["ancient"] = count(
            "ancient historical read before newer base", hist, ancient
        )
        values["recent"] = count(
            "recent historical read after newer base", hist, recent
        )
        sweep = []
        for at in range(ancient - DE27F_SEGMENT + 1, recent + 1, 7):
            started = time.perf_counter()
            store.document(hist, at)
            sweep.append(time.perf_counter() - started)
        reads["history sweep max"] = max(sweep)
        values["sweep_points"] = len(sweep)
        # Fork depth.
        started = time.perf_counter()
        head = int(store.mint_id())
        _commit(
            store,
            {
                "type": "entry",
                "value": {
                    "id": head,
                    "conversationId": 1,
                    "kind": "reset",
                    "head": head,
                },
            },
        )
        parent, at, deepest = 1, head, 1
        for depth in range(DE27F_FORK_DEPTH):
            cid = int(store.mint_id())
            _commit(
                store,
                {
                    "type": "conversation",
                    "value": {
                        "id": cid,
                        "parent": {"conversationId": parent, "at": at},
                    },
                },
            )
            entry_ids = [int(store.mint_id()) for _ in range(DE27F_FORK_ENTRIES)]
            _commit(
                store,
                *(
                    {
                        "type": "entry",
                        "value": {
                            "id": id,
                            "conversationId": cid,
                            "kind": "fork",
                            "data": {"depth": depth, "index": index},
                        },
                    }
                    for index, id in enumerate(entry_ids)
                ),
            )
            parent, at, deepest = cid, entry_ids[-1], cid
        seed["forks"] = time.perf_counter() - started
        page = timed(
            "fork-depth history scan (100)",
            lambda: store.scan_entries(
                EntryQuery({"conversationId": deepest}), DE27F_PAGE
            ),
        )
        values["fork_page"] = len(page.items)
        found = timed(
            "fork-depth head lookup", lambda: store.find_latest_head_marker(deepest)
        )
        values["fork_head"] = None if found is None else int(found.id) == head
        # Long tail: read once whole, then only each appended row.
        rows = [0]
        scan = store.scan_entries

        def counting(query: Any, limit: int, cursor: Any = None) -> Any:
            found = scan(query, limit, cursor)
            if limit > 1:
                rows[0] += len(found.items)
            return found

        store.scan_entries = counting
        tail_cid = int(store.mint_id())
        _commit(store, {"type": "conversation", "value": {"id": tail_cid}})
        started = time.perf_counter()
        for start in range(0, DE27F_LONG_TAIL, 100):
            _commit(
                store,
                *(
                    {
                        "type": "entry",
                        "value": {
                            "id": int(store.mint_id()),
                            "conversationId": tail_cid,
                            "kind": "note",
                        },
                    }
                    for _ in range(start, start + 100)
                ),
            )
        seed["long_tail"] = time.perf_counter() - started
        view, kept = timed(
            "long-tail whole read", lambda: read_range(store, tail_cid, None, None)
        )
        values["long_tail_first_rows"] = rows[0]
        values["long_tail_first_entries"] = len(view.entries)
        increments = []
        for step in range(1, DE27F_APPENDS + 1):
            _commit(
                store,
                {
                    "type": "entry",
                    "value": {
                        "id": int(store.mint_id()),
                        "conversationId": tail_cid,
                        "kind": "note",
                    },
                },
            )
            before, previous = rows[0], kept
            view, kept = timed(
                f"long-tail read after append {step}",
                lambda p=previous: read_range(store, tail_cid, None, p),
            )
            increments.append(rows[0] - before)
        values["long_tail_rows_per_append"] = increments
        values["long_tail_entries"] = len(view.entries)
        store.scan_entries = scan
        values["long_tail_equals_whole"] = view == read_context(store, tail_cid)
    finally:
        close = getattr(store, "close", None)
        if close is not None:
            close()
    return {"reads_s": reads, "seed_s": seed, "values": values}


def evaluate_de27f_reads(
    m: dict[str, Any], limits: dict[str, Any], backend: str
) -> list[dict[str, Any]]:
    v = m["values"]
    tails = DE27F_TAILS[backend]
    checks = [
        _check(f"read {name}", "time", seconds, "<=", limits["read_s"])
        for name, seconds in sorted(m["reads_s"].items())
    ]
    checks += [
        _check(
            "replay values equal their tails",
            "count",
            int(v["replay"] == {str(t): t for t in tails}),
            "==",
            1,
        ),
        _check("ancient read value", "count", v["ancient"], "==", DE27F_SEGMENT),
        _check("recent read value", "count", v["recent"], "==", 2 * DE27F_SEGMENT),
        _check("fork page entries", "count", v["fork_page"], "==", DE27F_PAGE),
        _check("fork head found", "count", int(bool(v["fork_head"])), "==", 1),
        _check(
            "long tail first read rows",
            "count",
            v["long_tail_first_rows"],
            "==",
            DE27F_LONG_TAIL,
        ),
        _check(
            "long tail max rows per appended row",
            "count",
            max(v["long_tail_rows_per_append"]),
            "<=",
            limits["appended_rows_per_read"],
        ),
        _check(
            "long tail view equals a whole read",
            "count",
            int(v["long_tail_equals_whole"]),
            "==",
            1,
        ),
    ]
    return checks


_RETENTION_VIEWS: dict[str, list[Any]] = {}


async def _retention_run(task: Any, runtime: Any, _context: Any) -> None:
    given = task["input"]
    view = await runtime.context(given["read"])
    _RETENTION_VIEWS.setdefault(given["key"], []).append(
        [base.canonical(entry.to_tree()) for entry in view.entries]
    )
    await runtime.commit(
        lambda _tx, _row: {
            "status": "terminal",
            "outcome": {"status": "completed", "result": None},
        }
    )


async def _abort(_task: Any, runtime: Any, _context: Any) -> None:
    await runtime.commit(
        lambda _tx, _row: {"status": "terminal", "outcome": {"status": "aborted"}}
    )


def _reader() -> Any:
    from pipy_harness.native.durable.tasks import define_task

    return define_task(
        "de45g.reader", 1, lambda _: {"phase": "run"}, {"run": _retention_run}, _abort
    )


class _Rig:
    """One Session and resumed scheduler with a reader task and a test clock."""

    def __init__(
        self, store: Any, retention: float, definitions: tuple[Any, ...] = ()
    ) -> None:
        from pipy_harness.native.durable.scheduler import TaskScheduler
        from pipy_harness.native.durable.session_core import Session

        self.clock = 1_000.0
        self.retention = retention
        self.store = store
        self.session = Session(store)
        self.reader = _reader()
        self.scheduler = TaskScheduler(
            self.session,
            [self.reader, *definitions],
            now=lambda: self.clock,
            set_timer=_Timers().set_timer,
            context_retention_ms=lambda: self.retention,
        )
        self.scheduler.open()
        self.scheduler.resume()

    def conversation(self, entries: int) -> int:
        def create(tx: Any) -> int:
            cid = int(tx.create_conversation({"kind": "ownerless"}).id)
            for index in range(entries):
                tx.append_entry(cid, {"kind": "app.note", "data": index})
            return cid

        return int(self.session.commit(create))

    def read(self, cid: int, key: str) -> None:
        def create(tx: Any) -> int:
            return int(
                tx.create_task(
                    self.reader,
                    {"read": cid, "key": key},
                    ownership={"kind": "conversation"},
                    conversation_id=cid,
                )
            )

        id = self.session.commit(create)
        asyncio.run(self.scheduler.await_task(id))

    def close(self) -> None:
        self.session.close(timeout=WAIT_S)


def de27f_retention(backend: str, root: Path) -> dict[str, Any]:
    from pipy_harness.native.durable.idle_scopes import idle_state

    _RETENTION_VIEWS.clear()
    result: dict[str, Any] = {"kept_after_idle": {}, "reads": {}}
    for retention in (0.0, RETENTION_DEFAULT_MS):
        key = f"retention-{int(retention)}"
        folder = root / key
        folder.mkdir()
        rig = _Rig(_storage(backend, folder), retention)
        try:
            cid = rig.conversation(RETENTION_ENTRIES)
            rig.read(cid, key)
            rig.session.commit(
                lambda tx, c=cid: tx.append_entry(
                    c, {"kind": "app.note", "data": "more"}
                )
            )
            rig.read(cid, key)
            result["kept_after_idle"][key] = idle_state(rig.scheduler)["contexts"]
            if backend != "sqlite":
                # Memory has no reopen: a third read of the same open store.
                rig.read(cid, key)
        finally:
            rig.close()
        if backend == "sqlite":
            again = _Rig(_storage(backend, folder), retention)
            try:
                again.read(cid, key)
            finally:
                again.close()
        result["reads"][key] = len(_RETENTION_VIEWS[key])
    zero, default = (
        _RETENTION_VIEWS[f"retention-{int(r)}"] for r in (0.0, RETENTION_DEFAULT_MS)
    )
    result["view_differences"] = sum(
        a != b for a, b in zip(zero, default, strict=True)
    ) + abs(len(zero) - len(default))
    result["view_entries"] = [len(view) for view in default]
    return result


def evaluate_de27f_retention(
    m: dict[str, Any], limits: dict[str, Any]
) -> list[dict[str, Any]]:
    return [
        _check(
            "zero and default retention views differ",
            "count",
            m["view_differences"],
            "==",
            0,
        ),
        _check(
            "zero retention keeps no idle context",
            "count",
            m["kept_after_idle"]["retention-0"],
            "==",
            0,
        ),
        _check("reads compared", "count", min(m["reads"].values()), "==", 3),
    ]


# -- U18/U19 ---------------------------------------------------------------------


def u18_reads(backend: str) -> dict[str, Any]:  # noqa: C901
    """Storage reads of a warm one-tool interaction (DE45f's kernel run), each
    attributed to the native call site that asked for it."""
    import durable_group_commit_native as native

    from pipy_harness.native.durable import tx as txm

    noise = (
        "/session.py",
        "/session_io.py",
        "/tx.py",
        "/session_core.py",
        "/storage.py",
    )
    made: dict[int, str] = {}
    original_init = txm._Io.__init__

    def site_of(frames: list[traceback.FrameSummary]) -> str:
        own = [
            f
            for f in frames
            if (
                "pipy_harness" in f.filename
                or f.filename.endswith("durable_group_commit_native.py")
            )
            and not any(n in f.filename for n in noise)
        ]
        return " < ".join(
            Path(f.filename).stem + ":" + f.name for f in reversed(own[-2:])
        )

    def init(self: Any, fn: Any) -> None:
        original_init(self, fn)
        made[id(self)] = site_of(traceback.extract_stack(limit=40)[:-1])

    sites: collections.Counter[tuple[str, str]] = collections.Counter()
    wrap = native.wrap_storage

    def counting(raw: Any, delay: float, probe: Any) -> Any:
        wrapped = wrap(raw, delay, probe)
        for name in native.READS:
            read = getattr(raw, name)

            def call(
                *args: Any, _read: Any = read, _name: str = name, **kwargs: Any
            ) -> Any:
                if probe.measuring:
                    frame = sys._getframe(1)
                    site = None
                    while frame is not None:
                        code = frame.f_code
                        if code.co_name == "run" and code.co_filename.endswith(
                            "/tx.py"
                        ):
                            site = made.get(id(frame.f_locals.get("self")))
                            break
                        frame = frame.f_back
                    if site is None:
                        site = "direct " + site_of(
                            traceback.extract_stack(limit=40)[:-1]
                        )
                    sites[(_name, site or "unattributed")] += 1
                return _read(*args, **kwargs)

            setattr(raw, name, call)
        return wrapped

    txm._Io.__init__ = init  # type: ignore[method-assign]
    native.wrap_storage = counting
    runs = {}
    try:
        for conversations in U18_CONVERSATIONS:
            sites.clear()
            made.clear()
            result = native.run("one-tool", conversations, 0, backend)
            by_site = sorted(
                ([method, site, count] for (method, site), count in sites.items()),
                key=lambda row: (-row[2], row[0], row[1]),
            )
            runs[str(conversations)] = {
                "reads": result["storage_calls"]["read"],
                "commits": result["storage_calls"]["commit"],
                "reads_per_run": result["storage_calls"]["read"] / conversations,
                "completed_runs": result["completed_runs"],
                "by_method": dict(
                    collections.Counter(m for m, _s, _c in by_site for _ in range(_c))
                ),
                "by_site": by_site,
                "unattributed": sum(
                    c for _m, s, c in by_site if s in ("unattributed", "direct ", "")
                ),
            }
    finally:
        txm._Io.__init__ = original_init  # type: ignore[method-assign]
        native.wrap_storage = wrap
    return {"runs": runs, "classes": _u18_classes(runs)}


# Read classes of the warm run, by the call site that asked (DE45g accounting).
U18_CLASSES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    # (class, storage methods, the asking frame's prefixes; empty = any frame).
    # The first matching rule wins; only the asking (innermost) frame counts.
    (
        "input admission (the run's own submit commit)",
        ("conversation", "task", "find_document"),
        ("durable_group_commit_native:",),
    ),
    (
        "scheduler full scans",
        ("scan_tasks", "scan_conversations"),
        ("scheduler:_tasks", "scheduler:_conversations"),
    ),
    ("conversation drain scans", ("scan_conversations",), ("conversation_drain:",)),
    ("task point reads", ("task",), ()),
    ("tool graph entry reads", ("entry",), ("tool_graph:",)),
    (
        "context reads (bounds and new entries, DE27f)",
        ("scan_entries", "find_latest_head_marker"),
        ("scheduler:entries", "generation_context:"),
    ),
    (
        "document reads past the Session cache",
        ("find_document", "scan_documents"),
        (),
    ),
    ("conversation point reads", ("conversation",), ()),
)


def _u18_class(method: str, site: str) -> str:
    asking = site.removeprefix("direct ").split(" < ")[0]
    for label, methods, prefixes in U18_CLASSES:
        if method in methods and (
            not prefixes or any(asking.startswith(p) for p in prefixes)
        ):
            return label
    return "unclassified"


def _u18_classes(runs: dict[str, Any]) -> dict[str, Any]:
    classes: dict[str, dict[str, int]] = {}
    for key, run in runs.items():
        counts: collections.Counter[str] = collections.Counter()
        for method, site, count in run["by_site"]:
            counts[_u18_class(method, site)] += count
        classes[key] = dict(sorted(counts.items()))
    return classes


def evaluate_u18(m: dict[str, Any], limits: dict[str, Any]) -> list[dict[str, Any]]:
    checks = []
    for key, run in m["runs"].items():
        checks.append(
            _check(
                f"{key} conversations: unattributed reads",
                "count",
                run["unattributed"],
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} conversations: unclassified reads",
                "count",
                _u18_classes({key: run})[key].get("unclassified", 0),
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} conversations: attributed reads minus the storage read total",
                "count",
                sum(c for _m, _s, c in run["by_site"]) - run["reads"],
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} conversations: classified reads minus the storage read total",
                "count",
                sum(_u18_classes({key: run})[key].values()) - run["reads"],
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} conversations: scheduler whole-table scans (F2)",
                "count",
                _u18_classes({key: run})[key].get("scheduler full scans", 0),
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} conversations: completed runs",
                "count",
                run["completed_runs"],
                "==",
                int(key),
            )
        )
    return checks


_IDLE_HOOK: list[Callable[[], None]] = []


async def _idle_run(task: Any, runtime: Any, _context: Any) -> None:
    for hook in list(_IDLE_HOOK):
        hook()
    given = task["input"]
    if given.get("read") is not None:
        await runtime.context(given["read"])
    await runtime.commit(
        lambda _tx, _row: {
            "status": "terminal",
            "outcome": {"status": "completed", "result": None},
        }
    )


def _idle_task() -> Any:
    from pipy_harness.native.durable.tasks import define_task

    return define_task(
        "de45g.idle", 1, lambda _: {"phase": "run"}, {"run": _idle_run}, _abort
    )


def _retained(rig: _Rig) -> dict[str, int]:
    from pipy_harness.native.durable.idle_scopes import idle_state, index_sizes

    state = idle_state(rig.scheduler)
    sizes = index_sizes(rig.scheduler)
    scheduler = rig.scheduler
    return {
        "contexts": state["contexts"],
        "idle_contexts": state["idleContexts"],
        "idle_mismatches": state["idleMismatches"],
        "index_live": sizes["live"],
        "index_busy": sizes["busy"],
        "owned_invocations": len(scheduler._owned_invocations),
        "running_invocation": int(scheduler._invocation is not None),
        "held_documents": len(rig.session._holds),
        "commit_listeners": len(rig.session._commit_listeners),
        "mirror_records": len(scheduler._index),
        # DE45g2: connecting edges of ended chains and the last ended records.
        "mirror_edges": scheduler._chains.sizes(scheduler._index)["edges"],
        "mirror_recent": len(scheduler._chains.recent),
        "mirror_projections": len(scheduler._chains.projections),
    }


def _count_reads(store: Any, counted: dict[str, Any]) -> None:
    """Count every Storage read and row while ``counted["on"]``, and the
    scans of a whole task or conversation table."""
    for name in base_reads():
        read = getattr(store, name)

        def call(
            *args: Any, _read: Any = read, _name: str = name, **kwargs: Any
        ) -> Any:
            found = _read(*args, **kwargs)
            if counted["on"]:
                if _name in ("scan_tasks", "scan_conversations"):
                    query = set(args[0].to_tree()) - {"order"}
                    counted["scans"] += not query  # a whole table
                counted["reads"] += 1
                items = getattr(found, "items", None)
                counted["rows"] += (
                    len(items) if items is not None else int(found is not None)
                )
            return found

        setattr(store, name, call)


def u19_idle(backend: str, root: Path) -> dict[str, Any]:
    """A commit and a task run on one busy conversation amid N idle ones."""
    task = _idle_task()
    out: dict[str, Any] = {}
    for idle in U19_IDLE:
        folder = root / f"idle-{idle}"
        folder.mkdir()
        store = _storage(backend, folder)
        counted = {"reads": 0, "rows": 0, "scans": 0, "on": False}
        _count_reads(store, counted)
        rig = _Rig(store, RETENTION_DEFAULT_MS, (task,))
        try:
            started = time.perf_counter()

            def seed(tx: Any, idle: int = idle) -> list[int]:
                made = []
                for _ in range(idle):
                    cid = int(tx.create_conversation({"kind": "ownerless"}).id)
                    tx.append_entry(cid, {"kind": "app.note", "data": 0})
                    made.append(cid)
                return made

            idle_ids = rig.session.commit(seed)
            for cid in idle_ids[:U19_KEPT]:
                rig.read(cid, "kept")
            busy = rig.conversation(2)
            seed_s = time.perf_counter() - started
            kept = _retained(rig)

            def run_task() -> None:
                def create(tx: Any) -> int:
                    return int(
                        tx.create_task(
                            task,
                            {"read": busy},
                            ownership={"kind": "conversation"},
                            conversation_id=busy,
                        )
                    )

                id = rig.session.commit(create)
                asyncio.run(rig.scheduler.await_task(id))

            run_task()  # warm-up
            counted.update(reads=0, rows=0, scans=0, on=True)
            began = time.perf_counter()
            run_task()
            rig.session.commit(
                lambda tx: tx.append_entry(busy, {"kind": "app.note", "data": "timed"})
            )
            rig.session.read_on_line(lambda: None)
            timed_s = time.perf_counter() - began
            counted["on"] = False
            reads, rows, scans = counted["reads"], counted["rows"], counted["scans"]
            rig.clock += RETENTION_DEFAULT_MS + 1
            asyncio.run(rig.scheduler.await_idle(busy))
            expired = _retained(rig)
        finally:
            rig.close()
        closed = _retained(rig)
        _close_store(store)
        out[str(idle)] = {
            "reads": reads,
            "rows": rows,
            "whole_table_scans": scans,
            "timed_s": timed_s,
            "seed_s": seed_s,
            "kept": kept,
            "after_expiry": expired,
            "after_close": closed,
        }
    return {"idle": out}


def base_reads() -> tuple[str, ...]:
    import durable_group_commit_native as native

    return tuple(native.READS)


def _close_store(store: Any) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        try:
            close()
        except Exception:  # noqa: BLE001 - a Session close may have closed it
            pass


RETAINED_AFTER_CLOSE = (
    "contexts",
    "owned_invocations",
    "running_invocation",
    "held_documents",
    "commit_listeners",
)
# DE45g2 (F1): no ended record, connecting edge or DE15 projection stays.
MIRROR_AFTER_CLOSE = ("mirror_records", "mirror_edges", "mirror_projections")


def evaluate_u19_idle(
    m: dict[str, Any], limits: dict[str, Any]
) -> list[dict[str, Any]]:
    first = m["idle"][str(U19_IDLE[0])]
    checks = []
    for key, run in m["idle"].items():
        if key != str(U19_IDLE[0]):
            checks.append(
                _check(
                    f"{key} idle: added reads over 0 idle",
                    "count",
                    run["reads"] - first["reads"],
                    "==",
                    0,
                )
            )
            checks.append(
                _check(
                    f"{key} idle: added rows over 0 idle",
                    "count",
                    run["rows"] - first["rows"],
                    "==",
                    0,
                )
            )
        checks.append(
            _check(
                f"{key} idle: whole-table task and conversation scans (F2)",
                "count",
                run["whole_table_scans"],
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} idle: kept contexts before expiry",
                "count",
                run["kept"]["contexts"],
                "==",
                min(int(key), U19_KEPT),
            )
        )
        checks.append(
            _check(
                f"{key} idle: contexts after expiry",
                "count",
                run["after_expiry"]["contexts"],
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} idle: idle mismatches",
                "count",
                run["after_expiry"]["idle_mismatches"],
                "==",
                0,
            )
        )
        for name in RETAINED_AFTER_CLOSE + MIRROR_AFTER_CLOSE:
            checks.append(
                _check(
                    f"{key} idle: {name} after close",
                    "count",
                    run["after_close"][name],
                    "==",
                    0,
                )
            )
    return checks


def u19_ended_tasks() -> dict[str, Any]:
    """Pi's retention: after every task ended, the scheduler keeps nothing for
    them (``index_sizes`` and the record mirror)."""
    from pipy_harness.native.durable.memory import MemoryStorage

    task = _idle_task()
    rig = _Rig(MemoryStorage(), RETENTION_DEFAULT_MS, (task,))
    try:
        cid = rig.conversation(1)
        before = _retained(rig)

        def create(tx: Any) -> list[int]:
            return [
                int(
                    tx.create_task(
                        task,
                        {},
                        ownership={"kind": "conversation"},
                        conversation_id=cid,
                    )
                )
                for _ in range(U19_ENDED_TASKS)
            ]

        started = time.perf_counter()
        ids = rig.session.commit(create)
        for id in ids:
            asyncio.run(rig.scheduler.await_task(id))
        run_s = time.perf_counter() - started
        after = _retained(rig)
    finally:
        rig.close()
    return {"before": before, "after_end": after, "run_s": run_s, "tasks": len(ids)}


def evaluate_u19_ended(
    m: dict[str, Any], limits: dict[str, Any]
) -> list[dict[str, Any]]:
    after = m["after_end"]
    return [
        _check(
            "idle index live after every task ended",
            "count",
            after["index_live"],
            "==",
            0,
        ),
        _check(
            "idle index busy after every task ended",
            "count",
            after["index_busy"],
            "==",
            0,
        ),
        _check(
            "ended task records kept in the scheduler mirror",
            "count",
            after["mirror_records"] - m["before"]["mirror_records"],
            "==",
            0,
        ),
        _check(
            "connecting edges of ended tasks (none own a conversation)",
            "count",
            after["mirror_edges"],
            "==",
            0,
        ),
        _check(
            "last ended records kept (bounded, F1)",
            "count",
            after["mirror_recent"],
            "<=",
            limits["recent_ended_max"],
        ),
        _check(
            "DE15 projections of ended records kept",
            "count",
            after["mirror_projections"],
            "==",
            0,
        ),
    ]


# -- DE28f -----------------------------------------------------------------------


def de28f_tokens(backend: str, root: Path) -> dict[str, Any]:  # noqa: C901
    from pipy_harness.native.agent.json_values import OwnedJson
    from pipy_harness.native.durable.completed_projection import observe_completed
    from pipy_harness.native.durable.conversation_views import ConversationWindow
    from pipy_harness.native.durable.documents import define_doc
    from pipy_harness.native.durable.scheduler import TaskScheduler
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.durable.tasks import define_task

    note: Any = define_doc(
        "de45g.budget.note",
        1,
        "conversation",
        lambda: {"items": []},
        "latest",
        "initial",
        checkpoint_when=lambda *_: False,
    )
    heavy: Any = define_task(
        "de45g.budget.heavy",
        1,
        lambda items: {"phase": "run", "items": items},
        {},
        _abort,
    )
    counter = {"tokens": 0, "armed": False, "thread": 0}
    original = OwnedJson.thaw

    def counted(value: Any) -> Any:
        if counter["armed"] and threading.get_ident() == counter["thread"]:
            counter["tokens"] += len(value._tokens)
        return original(value)

    OwnedJson.thaw = counted  # type: ignore[method-assign]

    def items(tag: str) -> list[Any]:
        return [{"n": n, "tag": tag} for n in range(DE28F_ITEMS)]

    def measure(session: Any, body: Callable[[], None]) -> int:
        counter.update(tokens=0, armed=True, thread=threading.get_ident())
        try:
            body()
            session.read_on_line(lambda: None)
        finally:
            counter["armed"] = False
        return int(counter["tokens"])

    def opened(folder: Path) -> Any:
        if backend == "memory":
            return Session(_storage("memory", folder))
        path = str(folder / "budget.sqlite")
        if backend == "reopen":
            first = Session(open_sqlite_storage(path, mode="create"))
            first.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))
            first.close(timeout=WAIT_S)
            return Session(open_sqlite_storage(path, mode="open"))
        return Session(open_sqlite_storage(path, mode="create"))

    async def costs(session: Any, watchers: int) -> dict[str, int]:
        scheduler = TaskScheduler(session, [])
        await scheduler.aopen()

        async def create(tx: Any) -> tuple[int, int]:
            watched = (await tx.create_conversation({"kind": "ownerless"})).id
            await tx.doc(note, conversation_id=watched)
            return watched, (await tx.create_conversation({"kind": "ownerless"})).id

        watched, foreign = await session.acommit(create)
        completed = []
        for _ in range(watchers):
            watch = await observe_completed(session, watched)

            async def consume(_snapshot: Any) -> None:
                pass

            watch.start(consume)
            completed.append(watch)
            await session.aobserve_doc(note, _Quiet(), conversation_id=watched)
            await session.aobserve_conversation(
                watched, _Quiet(), window=ConversationWindow(min=2, max=4)
            )
        await scheduler.aobserve_task_graph(_Quiet())

        def foreign_commit() -> None:
            def write(tx: Any) -> None:
                tx.create_task(
                    heavy,
                    items("input"),
                    conversation_id=foreign,
                    ownership={"kind": "conversation"},
                )
                tx.append_entry(foreign, {"kind": "note", "data": items("entry")})

            session.commit(write)

        def watched_commit() -> None:
            def write(tx: Any) -> None:
                tx.append_entry(watched, {"kind": "note", "data": items("entry")})
                tx.doc(note, conversation_id=watched)["items"].extend(items("doc"))

            session.commit(write)

        result = {
            "foreign": await asyncio.to_thread(measure, session, foreign_commit),
            "watched": await asyncio.to_thread(measure, session, watched_commit),
        }
        for watch in completed:
            watch.stop()
        return result

    out: dict[str, Any] = {}
    try:
        for watchers in (0, *DE28F_WATCHERS):
            folder = root / f"w{watchers}"
            folder.mkdir()
            session = opened(folder)
            try:
                out[str(watchers)] = asyncio.run(costs(session, watchers))
            finally:
                session.close(timeout=WAIT_S)
        value = len(OwnedJson(items("x"))._tokens)
    finally:
        OwnedJson.thaw = original  # type: ignore[method-assign]
    return {"tokens": out, "value_tokens": value}


def evaluate_de28f_tokens(
    m: dict[str, Any], limits: dict[str, Any]
) -> list[dict[str, Any]]:
    t, value, per = m["tokens"], m["value_tokens"], limits["per_watcher_tokens"]
    alone, one = t["0"], t["1"]
    checks = [_check("value tokens (H)", "count", value, "==", 6_146)]
    for w in DE28F_WATCHERS:
        many = t[str(w)]
        checks.append(
            _check(
                f"W={w} foreign publication: tokens per watcher",
                "count",
                (many["foreign"] - alone["foreign"]) / (w + 1),
                "<=",
                per,
            )
        )
        checks.append(
            _check(
                f"W={w} watched publication: tokens per further watcher",
                "count",
                (many["watched"] - one["watched"]) / w if w > 1 else 0,
                "<=",
                per,
            )
        )
    checks.append(
        _check(
            "one relevant view: decoded once per shared mount (tokens over H)",
            "count",
            (one["watched"] - alone["watched"] - per) / value,
            "<=",
            limits["value_multiple"],
        )
    )
    return checks


def de28f_history(backend: str, root: Path) -> dict[str, Any]:  # noqa: C901
    """Storage reads on the publishing thread with 16 watchers while only the
    irrelevant (older) history grows from 1 to 16 MiB; every entry stays."""
    from pipy_harness.native.durable.completed_projection import observe_completed
    from pipy_harness.native.durable.conversation_views import ConversationWindow
    from pipy_harness.native.durable.documents import define_doc
    from pipy_harness.native.durable.scheduler import TaskScheduler
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.storage import EntryQuery

    note: Any = define_doc(
        "de45g.history.note",
        1,
        "conversation",
        lambda: {"items": []},
        "latest",
        "initial",
        checkpoint_when=lambda *_: False,
    )
    item_bytes = len(
        base.canonical(
            {
                "n": "0" * base.PUBLICATION_ITEM_DIGITS,
                "pad": "0" * base.PUBLICATION_PAD_DIGITS,
            }
        )
    )
    per_entry = (base.PUBLICATION_ENTRY_BYTES - 1) // (item_bytes + 1)

    def payload(tag: int) -> list[dict[str, str]]:
        return [
            {
                "n": str(n).zfill(base.PUBLICATION_ITEM_DIGITS),
                "pad": str(tag).zfill(base.PUBLICATION_PAD_DIGITS),
            }
            for n in range(per_entry)
        ]

    out: dict[str, Any] = {}
    for mib in DE28F_HISTORY_MIB:
        folder = root / f"h{mib}"
        folder.mkdir()
        store = _storage(backend, folder)
        counter = {
            "reads": 0,
            "armed": False,
            "thread": 0,
            "methods": collections.Counter(),
        }
        for name in base_reads():
            read = getattr(store, name)

            def call(
                *args: Any, _read: Any = read, _name: str = name, **kwargs: Any
            ) -> Any:
                if counter["armed"] and threading.get_ident() == counter["thread"]:
                    counter["reads"] += 1
                    counter["methods"][_name] += 1
                return _read(*args, **kwargs)

            setattr(store, name, call)
        session = Session(store)
        entries = (mib << 20) // base.PUBLICATION_ENTRY_BYTES
        try:
            scheduler = TaskScheduler(session, [])

            async def run(entries: int = entries) -> dict[str, Any]:  # noqa: C901
                await scheduler.aopen()

                async def create(tx: Any) -> int:
                    watched = int(
                        (await tx.create_conversation({"kind": "ownerless"})).id
                    )
                    await tx.doc(note, conversation_id=watched)
                    return watched

                watched = await session.acommit(create)
                started = time.perf_counter()
                for start in range(0, entries, 4):

                    def seed(tx: Any, start: int = start) -> None:
                        for index in range(start, min(entries, start + 4)):
                            tx.append_entry(
                                watched, {"kind": "note", "data": payload(index)}
                            )

                    await asyncio.to_thread(session.commit, seed)
                seed_s = time.perf_counter() - started
                held = []
                latest = [-1] * DE28F_SUPPORTED_WATCHERS
                docs = [_Counting() for _ in range(DE28F_SUPPORTED_WATCHERS)]
                views = [_Counting() for _ in range(DE28F_SUPPORTED_WATCHERS)]
                started = time.perf_counter()
                for index in range(DE28F_SUPPORTED_WATCHERS):
                    watch = await observe_completed(session, watched)

                    async def consume(snapshot: Any, index: int = index) -> None:
                        seq = snapshot.publication_seq
                        latest[index] = max(latest[index], -1 if seq is None else seq)

                    watch.start(consume)
                    held.append(watch)
                    await session.aobserve_doc(
                        note, docs[index], conversation_id=watched
                    )
                    await session.aobserve_conversation(
                        watched, views[index], window=ConversationWindow(min=2, max=4)
                    )
                await scheduler.aobserve_task_graph(_Quiet())
                acquire_s = time.perf_counter() - started
                # A delivery is the publication's when its snapshot is newer
                # than every capture taken at mount.
                mounted = max(
                    -1
                    if w.snapshot.publication_seq is None
                    else w.snapshot.publication_seq
                    for w in held
                )
                docs_before = [d.advances for d in docs]
                views_before = [v.advances for v in views]

                def publish() -> float:
                    def write(tx: Any) -> None:
                        tx.append_entry(
                            watched,
                            {"kind": "note", "data": [{"n": i} for i in range(16)]},
                        )
                        tx.doc(note, conversation_id=watched)["items"].append(1)

                    counter.update(reads=0, armed=True, thread=threading.get_ident())
                    counter["methods"].clear()
                    began = time.perf_counter()
                    try:
                        session.commit(write)
                        session.read_on_line(lambda: None)
                    finally:
                        counter["armed"] = False
                    return time.perf_counter() - began

                publish_s = await asyncio.to_thread(publish)

                def delivered() -> int:
                    return sum(seq > mounted for seq in latest)

                deadline = time.monotonic() + WAIT_S
                while delivered() < len(held) and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                ended = sorted(
                    str(w._reason) for w in held if w._reason is not None
                ) + sorted(str(o.ended) for o in docs + views if o.ended is not None)
                deliveries = {
                    "completed": delivered(),
                    "documents": sum(
                        d.advances > b for d, b in zip(docs, docs_before, strict=True)
                    ),
                    "views": sum(
                        v.advances > b for v, b in zip(views, views_before, strict=True)
                    ),
                }
                for watch in held:
                    watch.stop()

                def scan_all() -> int:
                    total, cursor = 0, None
                    while True:
                        page = store.scan_entries(
                            EntryQuery({"conversationId": watched}), 128, cursor
                        )
                        total += len(page.items)
                        cursor = page.next
                        if cursor is None:
                            return total

                stored = await asyncio.to_thread(lambda: session.read_on_line(scan_all))
                return {
                    "entries_seeded": entries,
                    "payload_bytes": entries * len(base.canonical(payload(0))),
                    "seed_s": seed_s,
                    "acquire_s": acquire_s,
                    "publish_s": publish_s,
                    "line_reads": counter["reads"],
                    "line_read_methods": dict(counter["methods"]),
                    "entries_stored": stored,
                    "entries_expected": entries + 1,
                    "watchers": len(held),
                    "deliveries": deliveries,
                    "ended_before_stop": ended,
                }

            out[str(mib)] = asyncio.run(run())
        finally:
            session.close(timeout=WAIT_S)
            _close_store(store)
    return {"history": out}


def evaluate_de28f_history(
    m: dict[str, Any], limits: dict[str, Any]
) -> list[dict[str, Any]]:
    h = m["history"]
    small, large = h[str(DE28F_HISTORY_MIB[0])], h[str(DE28F_HISTORY_MIB[-1])]
    checks = [
        _check(
            "history reads added on the publication line (1 -> 16 MiB)",
            "count",
            large["line_reads"] - small["line_reads"],
            "==",
            limits["added_history_reads"],
        ),
    ]
    for key, run in h.items():
        checks.append(
            _check(
                f"{key} MiB: entries lost",
                "count",
                run["entries_expected"] - run["entries_stored"],
                "==",
                0,
            )
        )
        checks.append(
            _check(
                f"{key} MiB: watchers mounted per kind",
                "count",
                run.get("watchers", 0),
                "==",
                DE28F_SUPPORTED_WATCHERS,
            )
        )
        for kind in ("completed", "documents", "views"):
            checks.append(
                _check(
                    f"{key} MiB: {kind} watchers without the publication",
                    "count",
                    DE28F_SUPPORTED_WATCHERS - run["deliveries"].get(kind, 0),
                    "==",
                    0,
                )
            )
        checks.append(
            _check(
                f"{key} MiB: watchers ended before stop",
                "count",
                len(run["ended_before_stop"]),
                "==",
                0,
            )
        )
    return checks


# -- progress and output -----------------------------------------------------------


PI_BENCH_LINE = "The quick brown fox jumps over the lazy dog. Unique identifier"


def bench_chunk(index: int) -> str:
    """One chunk of exactly ``PROGRESS_CHUNK_BYTES`` ASCII bytes: Pi's
    tool-output bench line (``test/tool-output-bench.ts``) with a numbered
    prefix, repeated and cut, ending in a newline."""
    line = f"Line {index}: {PI_BENCH_LINE}: {index * 7919:x}\n"
    body = (line * (PROGRESS_CHUNK_BYTES // len(line) + 1))[: PROGRESS_CHUNK_BYTES - 1]
    return body + "\n"


class _ProgressRig:
    """The ordinary generation and tool tasks over one store; every stored
    commit's bytes are counted while ``measuring``."""

    def __init__(self, backend: str, root: Path) -> None:
        from pipy_harness.native.catalog import NativeModelSpec
        from pipy_harness.native.durable import generation as generation_module
        from pipy_harness.native.durable import tool_progress
        from pipy_harness.native.durable.generation import define_generation
        from pipy_harness.native.durable.generation_partial import PartialThrottle
        from pipy_harness.native.durable.scheduler import TaskScheduler
        from pipy_harness.native.durable.session_core import Session
        from pipy_harness.native.durable.tool_execution import (
            ToolRegistration,
            define_tool_task,
        )
        from pipy_harness.native.tools.base import ToolDefinition

        self._environ = {}
        for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
            self._environ[name] = os.environ.get(name)
            os.environ[name] = str(root / name.lower())
        root.mkdir(parents=True, exist_ok=True)
        self.root = root = root.resolve()
        self.generation_module = generation_module
        self.tool_progress = tool_progress
        self.lock = threading.Condition()
        self.partials = 0
        self.measuring = False
        self.stored = {"bytes": 0, "commits": 0, "progress": []}
        self.audit_cpu = 0.0
        self.provider: Any = None
        self.store = _storage(backend, root)
        commit = self.store.commit

        def counting(batches: Any, receive: Any) -> Any:
            if self.measuring:
                # This thread's CPU only, so concurrent work is not removed.
                audit = time.thread_time()
                self.stored["commits"] += 1
                progress = 0
                for batch in batches:
                    for write in batch:
                        tree = write._value.thaw()
                        size = len(base.canonical(tree))
                        self.stored["bytes"] += size
                        if tree.get("type") == "document.change":
                            progress += size
                self.stored["progress"].append(progress)
                self.audit_cpu += time.thread_time() - audit
            return commit(batches, receive)

        self.store.commit = counting
        # Partials are deferred: a zero window stores each one at once.
        self.session = Session(self.store, persist_within_ms=0)
        rig = self

        class StreamingTool:
            definition = ToolDefinition(
                "stream_output",
                "streams bench lines",
                {"type": "object", "properties": {"chunks": {"type": "integer"}}},
            )

            def prepare_arguments(self, raw: Any) -> Any:
                return raw

            def invoke(self, request: Any, context: Any) -> Any:
                return rig._stream_tool(request, context)

        self.tool_def = StreamingTool.definition
        self.tool = define_tool_task(
            {
                "stream_output": ToolRegistration(
                    StreamingTool(), "fixture", "1", "safe"
                )
            },
            workspace_root=root,
        )
        self.generation = define_generation(
            NativeModelSpec("openai", "gpt-test", "Test", "openai-completions"),
            auth_path=root / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            partial_interval_ms=0,
        )
        throttle_commit = PartialThrottle._commit
        self._restore = [
            (PartialThrottle, "_commit", throttle_commit),
            (
                generation_module,
                "reconstruct_provider",
                generation_module.reconstruct_provider,
            ),
            (tool_progress, "PERIOD_SECONDS", tool_progress.PERIOD_SECONDS),
            (
                tool_progress,
                "PERIOD_BYTES_PER_SECOND",
                tool_progress.PERIOD_BYTES_PER_SECOND,
            ),
        ]

        async def signalled(throttle: Any, taken: Any) -> None:
            try:
                await throttle_commit(throttle, taken)
            finally:
                with rig.lock:
                    rig.partials += 1
                    rig.lock.notify_all()

        PartialThrottle._commit = signalled  # type: ignore[method-assign]
        generation_module.reconstruct_provider = lambda *a, **kw: rig.provider  # type: ignore[assignment]
        # The tool writer's rate limit (0.2 s period, 128 KiB/s) waits in real
        # time; the stream waits for each chunk's commit instead.
        tool_progress.PERIOD_SECONDS = 0.0
        tool_progress.PERIOD_BYTES_PER_SECOND = float(1 << 40)
        self.scheduler = TaskScheduler(self.session, [self.generation, self.tool])
        self.scheduler.open()
        self.scheduler.resume()

    def tool_definition(self) -> Any:
        return self.tool_def

    def _stream_tool(self, request: Any, context: Any) -> Any:
        from pipy_harness.native.tools.base import RETAINED_OUTPUT, ToolExecutionResult

        sink = context.output_sink
        reporter = getattr(sink, "__self__", sink)
        chunks = self.provider.chunks
        self.provider.tool_cpu = time.process_time()
        for index in range(chunks):
            text = bench_chunk(index)
            sink(text)
            self.provider.text += text
            with reporter._condition:
                epoch = reporter._epoch
            reporter._await_prefix(epoch)
        self.provider.tool_cpu = time.process_time() - self.provider.tool_cpu
        return ToolExecutionResult(
            request.tool_request_id,
            RETAINED_OUTPUT,
            provider_correlation_id=request.provider_correlation_id,
        )

    def close(self) -> None:
        try:
            self.session.close(timeout=WAIT_S)
        finally:
            for owner, name, value in self._restore:
                setattr(owner, name, value)
            for key, previous in self._environ.items():
                if previous is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = previous
            _close_store(self.store)


def _progress_provider(rig: _ProgressRig, path: str, chunks: int) -> Any:
    from datetime import UTC, datetime

    from pipy_harness.models import HarnessStatus
    from pipy_harness.native.models import ProviderResult, ProviderToolCall

    class Provider:
        supports_tool_calls = True
        name, model_id = "openai", "gpt-test"

        def __init__(self) -> None:
            self.chunks = chunks
            self.text = ""
            self.calls = 0
            self.tool_cpu = 0.0

        def complete(self, request: Any, **kwargs: Any) -> Any:
            self.calls += 1
            now = datetime.now(UTC)
            if path == "tool" and request.provider_turn_index == 0:
                call = ProviderToolCall("call-0", "stream_output", "{}")
                return ProviderResult(
                    HarnessStatus.SUCCEEDED,
                    self.name,
                    self.model_id,
                    now,
                    now,
                    None,
                    tool_calls=(call,),
                )
            if path == "tool":
                return ProviderResult(
                    HarnessStatus.SUCCEEDED, self.name, self.model_id, now, now, "done"
                )
            sink = kwargs["stream_sink"]
            for index in range(chunks):
                chunk = bench_chunk(index)
                with rig.lock:
                    before = rig.partials
                sink(chunk)
                self.text += chunk
                with rig.lock:
                    if not rig.lock.wait_for(lambda b=before: rig.partials > b, 30):
                        raise RuntimeError("a partial was not committed")
            return ProviderResult(
                HarnessStatus.SUCCEEDED, self.name, self.model_id, now, now, self.text
            )

    return Provider()


def _progress_run(
    rig: _ProgressRig, path: str, chunks: int, measured: bool
) -> dict[str, Any]:
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.durable.canonical_codec import (
        decode_canonical,
        encode_canonical,
    )
    from pipy_harness.native.durable.generation import USAGE_DOC, message_entry
    from pipy_harness.native.durable.storage import EntryQuery
    from pipy_harness.native.models import ProviderRequest

    rig.provider = provider = _progress_provider(rig, path, chunks)
    tools = (rig.tool_definition(),) if path == "tool" else ()
    snapshot = encode_canonical(
        snapshot_provider_request(
            ProviderRequest(
                "system", "go", "openai", "gpt-test", rig.root, available_tools=tools
            )
        )
    )

    def change(tx: Any) -> tuple[int, int]:
        cid = int(tx.create_conversation({"kind": "ownerless"}).id)
        tx.append_entry(cid, message_entry(AgentUserMessage(ProductContent("go"))))
        task = tx.create_task(
            rig.generation,
            snapshot,
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )
        return cid, int(task)

    rig.stored = {"bytes": 0, "commits": 0, "progress": []}
    rig.audit_cpu = 0.0
    rig.measuring = measured
    cpu = time.process_time()
    began = time.perf_counter()
    cid, tid = rig.session.commit(change)
    rig.last_cid = cid
    asyncio.run(rig.scheduler.await_task(tid))
    elapsed = time.perf_counter() - began
    # The audit's own byte counting is not the producer's work.
    cpu = time.process_time() - cpu - rig.audit_cpu
    rig.session.read_on_line(lambda: None)
    rig.measuring = False
    entries = rig.session.commit(
        lambda tx: tx.scan_entries(EntryQuery({"conversationId": cid}), 100)
    ).items
    trees = [e.to_tree() for e in sorted(entries, key=lambda e: e.id)]
    kinds = [tree.get("kind") for tree in trees]
    if path == "generation":
        answers = [
            decode_canonical(tree["model"][0])
            for tree in trees
            if tree.get("kind") == "pi.assistant"
        ]
        final_ok = [a.content.value for a in answers] == [provider.text]
    else:
        from pipy_harness.native.agent.tools import _harness, truncated_diagnostic
        from pipy_harness.native.tools.truncate import OutputTail

        results = [
            decode_canonical(tree["model"][0]).content.value
            for tree in trees
            if tree.get("kind") == "pi.tool-result"
        ]
        # The whole stored result: Pi's tail window over every streamed chunk
        # (the end of the stream) and its truncation notice.
        tail = OutputTail()
        for index in range(chunks):
            tail = tail.append(bench_chunk(index))
        expected = tail.text
        if tail.dropped_bytes:
            notice = truncated_diagnostic(tail.dropped_lines, tail.dropped_bytes)
            expected += "\n" + _harness([notice], False)
        final_ok = (
            results == [expected]
            and provider.text.rstrip("\n").endswith(tail.text.rstrip("\n"))
            and len(provider.text) == chunks * PROGRESS_CHUNK_BYTES
        )
    usage = rig.session.snapshot(USAGE_DOC, conversation_id=cid)
    settlements = {} if usage is None else usage.value.thaw()["settlements"]
    progress = [size for size in rig.stored["progress"] if size]
    outcome = next(
        (
            r.to_tree()["state"].get("outcome")
            for r in rig.scheduler.inspect()
            if int(r.id) == tid
        ),
        None,
    )
    return {
        "chunks": chunks,
        "progress_commits": len(progress),
        "progress_bytes": sum(progress),
        "max_progress_bytes": max(progress) if progress else 0,
        "stored_bytes": rig.stored["bytes"],
        "stored_commits": rig.stored["commits"],
        "cpu_s": cpu,
        "audit_cpu_s": rig.audit_cpu,
        "tool_cpu_s": provider.tool_cpu,
        "elapsed_s": elapsed,
        "final_ok": bool(final_ok),
        "outcome": outcome,
        "entry_kinds": kinds,
        "provider_calls": provider.calls,
        "usage_settlements": len(settlements),
        "held_after_end": len(rig.session._holds),
    }


def progress_linearity(backend: str, root: Path) -> dict[str, Any]:
    """DE45a's progress/output workload: 1 KiB bench-line chunks, the base and
    the doubled count, one warm-up and five measured runs per path, each
    chunk committed before the next (one partial or progress commit each)."""
    counter = iter(range(1 << 30))

    def fresh(path: str, chunks: int, measured: bool) -> dict[str, Any]:
        # Each run starts from an empty store: equal starting state per size.
        rig = _ProgressRig(backend, root / f"run-{next(counter)}")
        try:
            return _progress_run(rig, path, chunks, measured)
        finally:
            rig.close()

    out: dict[str, Any] = {}
    for path in PROGRESS_PATHS:
        sizes = PROGRESS_CHUNKS
        fresh(path, sizes[0], False)
        runs: dict[str, list[dict[str, Any]]] = {str(c): [] for c in sizes}
        for _ in range(PROGRESS_RUNS):
            for chunks in sizes:
                runs[str(chunks)].append(fresh(path, chunks, True))
        out[path] = runs
    return {"paths": out}


def evaluate_progress(
    m: dict[str, Any], limits: dict[str, Any]
) -> list[dict[str, Any]]:
    checks = [
        _check(
            f"generation of {probe['chunks']} chunks (preregistered) completes",
            "count",
            int(probe["final_ok"]),
            "==",
            1,
        )
        # Revision 2 samples probed the preregistered sizes once (DE45g-F3).
        for probe in m.get("generation_probes", ())
    ]
    for path, runs in m["paths"].items():
        small_key, large_key = sorted(runs, key=int)
        pairs = list(zip(runs[small_key], runs[large_key], strict=True))
        cpu_key = "cpu_s"

        def median(key: str, pairs: Any = pairs) -> float:
            return statistics.median(b[key] / max(1e-9, a[key]) for a, b in pairs)

        checks += [
            _check(
                f"{path}: encoded progress bytes ratio for 2x chunks (median)",
                "count",
                median("progress_bytes"),
                "<=",
                limits["bytes_ratio"],
            ),
            _check(
                f"{path}: producer CPU ratio for 2x chunks (median)",
                "time",
                median(cpu_key),
                "<=",
                limits["cpu_ratio"],
            ),
            _check(
                f"{path}: largest progress commit at 2x chunks over 1x (no prior copy)",
                "count",
                max(b["max_progress_bytes"] for _, b in pairs)
                / max(1, max(a["max_progress_bytes"] for a, _ in pairs)),
                "<=",
                limits["max_partial_ratio"],
            ),
        ]
        for key in (small_key, large_key):
            for index, run in enumerate(runs[key]):
                name = f"{path} {key} chunks run {index}"
                checks += [
                    _check(
                        f"{name}: progress commits at most one per chunk",
                        "count",
                        run["progress_commits"] - run["chunks"],
                        "<=",
                        limits["extra_commits"],
                    ),
                    _check(
                        f"{name}: progress commits at least one per chunk",
                        "count",
                        run["chunks"] - run["progress_commits"],
                        "<=",
                        0,
                    ),
                    _check(
                        f"{name}: final bytes", "count", int(run["final_ok"]), "==", 1
                    ),
                    _check(
                        f"{name}: usage settled once per provider call",
                        "count",
                        run["usage_settlements"] - run["provider_calls"],
                        "==",
                        0,
                    ),
                    _check(
                        f"{name}: held documents after the end (flushed)",
                        "count",
                        run["held_after_end"],
                        "==",
                        limits["held_after_end"],
                    ),
                ]
    return checks


def output_caps() -> dict[str, Any]:
    """Pi's output windows (head and tail, 50 KiB / 2,000 lines) and the
    ordinary executor's retained window on every append, plus the executor
    window's traced memory per running call."""
    import tracemalloc

    from pipy_harness.native.agent.tools import RetainedOutputWindow
    from pipy_harness.native.durable.tool_output_window import OutputWindow

    out: dict[str, Any] = {}
    for width in OUTPUT_LINE_BYTES:
        out[str(width)] = _output_streams(
            ("x" * (width - 1) + "\n") * (OUTPUT_CHUNK // width),
            RetainedOutputWindow,
            OutputWindow,
            tracemalloc,
        )
    return {"lines": out}


def _output_streams(
    line: str, executor_window: Any, output_window: Any, tracemalloc: Any
) -> dict[str, Any]:
    RetainedOutputWindow, OutputWindow = executor_window, output_window
    out: dict[str, Any] = {}
    for mib in OUTPUT_STREAMS_MIB:
        appends = (mib << 20) // OUTPUT_CHUNK
        windows: dict[str, Any] = {}
        for retain in ("head", "tail"):
            window = OutputWindow(50 * 1024, 2_000, retain)
            worst_text = worst_lines = worst_stored = 0
            for _ in range(appends):
                window = window.append(line)
                worst_text = max(worst_text, len(window.text.encode()))
                worst_lines = max(worst_lines, window.text.count("\n"))
                worst_stored = max(worst_stored, len(window.stored.encode()))
            windows[retain] = {
                "max_text_bytes": worst_text,
                "max_text_lines": worst_lines,
                "max_stored_bytes": worst_stored,
                "dropped_bytes": window.dropped_bytes,
            }
        executor = RetainedOutputWindow(lambda _output: None)
        worst = worst_lines = 0
        for _ in range(appends):
            executor(line)
            text = executor.retained_output().text
            worst = max(worst, len(text.encode()))
            worst_lines = max(worst_lines, text.count("\n") + 1)
        # A second pass traces the window alone: no snapshot per append.
        tracemalloc.start()
        executor = RetainedOutputWindow(lambda _output: None)
        for _ in range(appends):
            executor(line)
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        windows["executor"] = {
            "max_text_bytes": worst,
            "max_text_lines": worst_lines,
            "traced_peak_bytes": peak,
        }
        out[str(mib)] = {"appends": appends, "windows": windows}
    return out


def evaluate_output(m: dict[str, Any], limits: dict[str, Any]) -> list[dict[str, Any]]:
    checks = []
    cap, lines = limits["window_bytes"], limits["window_lines"]
    for width, streams in m["lines"].items():
        for mib, run in streams.items():
            name = f"{width}-byte lines, {mib} MiB"
            for window in ("head", "tail", "executor"):
                w = run["windows"][window]
                checks += [
                    _check(
                        f"{name} {window}: text bytes on every append",
                        "count",
                        w["max_text_bytes"],
                        "<=",
                        cap,
                    ),
                    _check(
                        f"{name} {window}: lines on every append",
                        "count",
                        w["max_text_lines"],
                        "<=",
                        lines,
                    ),
                ]
            for window in ("head", "tail"):
                checks.append(
                    _check(
                        f"{name} {window}: stored bytes on every append",
                        "count",
                        run["windows"][window]["max_stored_bytes"],
                        "<=",
                        limits["stored_factor"] * cap + OUTPUT_CHUNK,
                    )
                )
        peaks = [
            run["windows"]["executor"]["traced_peak_bytes"]
            for _mib, run in sorted(streams.items(), key=lambda item: int(item[0]))
        ]
        checks.append(
            _check(
                f"{width}-byte lines executor: traced memory does not grow with "
                "the stream",
                "count",
                max(peaks) / max(1, peaks[0]),
                "<=",
                limits["executor_peak_ratio"],
            )
        )
    return checks


# -- shell spill files and nested images (DE45g4, gap DE45g-G1) ------------------------


def _spill_command(width: int, lines: int) -> str:
    return f"yes {'x' * (width - 1)} | head -n {lines}"


def _spill_output(width: int, lines: int) -> str:
    """What ``_spill_command(width, lines)`` prints."""
    return ("x" * (width - 1) + "\n") * lines


def _nested_text(width: int, lines: int) -> str:
    """The text of a nested picture result: two halves around the images."""
    half = _spill_output(width, lines // 2)
    return half + "\n" + half


def _retained_text(text: str) -> str:
    """A result's text without the Harness's notices after it."""
    cut = text.rfind("<harness>\n")
    return text if cut < 0 else text[:cut].removesuffix("\n")


def _measure(text: str) -> dict[str, int]:
    """Bytes and lines as the windows count them: a last line without a
    newline counts, an empty one after the last newline does not."""
    ends = text == "" or text.endswith("\n")
    return {"bytes": len(text.encode()), "lines": text.count("\n") + (0 if ends else 1)}


class _SpillAudit:
    """Counts what ``local_shell``'s spill holds: the in-memory prefix after
    every chunk, each spill file opened and closed, and the spills alive."""

    def __init__(self) -> None:
        import weakref

        from pipy_harness.native.durable.env import local_shell

        self.shell = local_shell
        self.max_prefix = 0
        self.opened = 0
        self.closed = 0
        self.paths: list[str] = []
        self.alive: Any = weakref.WeakSet()
        self._restore = [
            (local_shell._Spill, "feed", local_shell._Spill.feed),
            (local_shell._SpillFile, "__init__", local_shell._SpillFile.__init__),
            (local_shell._SpillFile, "close", local_shell._SpillFile.close),
        ]
        feed, opened, closed = (item[2] for item in self._restore)
        audit = self

        def counted_feed(spill: Any, chunk: bytes) -> None:
            audit.alive.add(spill)
            feed(spill, chunk)
            held = sum(len(part) for part in spill._prefix)
            audit.max_prefix = max(audit.max_prefix, held)

        def counted_open(file: Any, path: str) -> None:
            opened(file, path)
            audit.opened += 1
            audit.paths.append(path)

        def counted_close(file: Any) -> None:
            closed(file)
            audit.closed += 1

        local_shell._Spill.feed = counted_feed  # type: ignore[method-assign]
        local_shell._SpillFile.__init__ = counted_open  # type: ignore[method-assign]
        local_shell._SpillFile.close = counted_close  # type: ignore[method-assign]

    def restore(self) -> None:
        for owner, name, value in self._restore:
            setattr(owner, name, value)


class _SpillRig:
    """The durable ``bash`` tool on a local environment and a tool whose
    nested calls return text around images, run by one model turn over one
    store."""

    def __init__(self, backend: str, root: Path) -> None:  # noqa: C901
        from pipy_harness.native.agent.content import ImageContent, TextContent
        from pipy_harness.native.catalog import NativeModelSpec
        from pipy_harness.native.durable import generation as generation_module
        from pipy_harness.native.durable.coding_tools.bash import create_bash_tool
        from pipy_harness.native.durable.conversations import Conversations
        from pipy_harness.native.durable.env.local import LocalExecutionEnv
        from pipy_harness.native.durable.generation import define_generation
        from pipy_harness.native.durable.generation_agent import AgentSource
        from pipy_harness.native.durable.registry import Extension, Registry
        from pipy_harness.native.durable.scheduler import TaskScheduler
        from pipy_harness.native.durable.session_core import Session
        from pipy_harness.native.durable.tool_execution import (
            ToolRegistration,
            define_tool_task,
        )
        from pipy_harness.native.durable.tool_output_values import bound_text as bound
        from pipy_harness.native.durable.tool_resolution import executable_tool
        from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

        self._environ = {}
        for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
            self._environ[name] = os.environ.get(name)
            os.environ[name] = str(root / name.lower())
        root.mkdir(parents=True, exist_ok=True)
        self.root = root = root.resolve()
        (root / "work").mkdir()
        self.audit = _SpillAudit()
        self.calls: dict[str, dict[str, Any]] = {}
        self.nested: list[dict[str, Any]] = []
        self.envs: list[Any] = []
        self.store = _storage(backend, root)
        rig = self
        self.session = Session(self.store)

        def environment(_target: Any) -> Any:
            env = LocalExecutionEnv(cwd=str(root / "work"))
            rig.envs.append(env)
            return env

        Conversations(self.session, env=environment)
        bash = create_bash_tool()

        class Bash:
            """``bash``, measuring the call's retained output after every
            chunk and the spill files open when it returns."""

            definition = bash.definition

            def prepare_arguments(self, raw: Any) -> Any:
                return raw

            def invoke(self, request: Any, context: Any) -> Any:
                command = str(request.arguments["command"])
                seen = rig.calls.setdefault(command, {"max_bytes": 0, "max_lines": 0})

                class Measured:
                    def output(self, text: str, skipped: Any = None) -> None:
                        context.output(text, skipped)
                        held = _measure(context.retained_output().text)
                        seen["max_bytes"] = max(seen["max_bytes"], held["bytes"])
                        seen["max_lines"] = max(seen["max_lines"], held["lines"])

                    def __getattr__(self, name: str) -> Any:
                        return getattr(context, name)

                result = bash.invoke(request, Measured())
                seen["open_spill_files"] = rig.audit.opened - rig.audit.closed
                structured = result.structured_content
                seen["spill_path"] = structured.get("fullOutputPath")
                return result

        class Picture:
            definition = ToolDefinition(
                "picture",
                "text around two images",
                {
                    "type": "object",
                    "properties": {
                        "width": {"type": "integer"},
                        "lines": {"type": "integer"},
                    },
                },
            )

            def prepare_arguments(self, raw: Any) -> Any:
                return raw

            def invoke(self, request: Any, context: Any) -> Any:
                width, lines = request.arguments["width"], request.arguments["lines"]
                half = _spill_output(width, lines // 2)
                blocks = (
                    TextContent(half),
                    ImageContent(SPILL_IMAGE, "image/png"),
                    TextContent(half),
                    ImageContent(SPILL_IMAGE, "image/png"),
                )
                return ToolExecutionResult(
                    request.tool_request_id,
                    half + "\n" + half,
                    provider_correlation_id=request.provider_correlation_id,
                    blocks=blocks,
                )

        class Images:
            definition = ToolDefinition(
                "images", "calls picture", {"type": "object", "properties": {}}
            )

            def prepare_arguments(self, raw: Any) -> Any:
                return raw

            def invoke(self, request: Any, context: Any) -> Any:
                for width, lines in NESTED_IMAGE_CALLS:
                    got = context.nested_tools.execute(
                        "picture", {"width": width, "lines": lines}
                    )
                    texts = [
                        block.text
                        for block in got.blocks
                        if isinstance(block, TextContent)
                        and not block.text.startswith("<harness>")
                    ]
                    rig.nested.append(
                        {
                            "width": width,
                            "lines": lines,
                            "is_error": got.is_error,
                            "content": _measure(_retained_text(got.content)),
                            # The native bound over the result's whole text
                            # (no limits of its own), for the caller and its
                            # script alike.
                            "content_exact": _retained_text(got.content)
                            == bound(_nested_text(width, lines), None).content,
                            "script_text_exact": got.script_text
                            == bound(_nested_text(width, lines), None).content,
                            "script_text": _measure(got.script_text or ""),
                            "text_blocks": _measure("\n".join(texts)),
                            "images": sum(
                                isinstance(block, ImageContent) for block in got.blocks
                            ),
                        }
                    )
                return ToolExecutionResult(
                    request.tool_request_id,
                    "called",
                    provider_correlation_id=request.provider_correlation_id,
                )

        tools = (
            executable_tool(ToolRegistration(Bash(), "fixture.bash", "1", "unsafe")),
            executable_tool(ToolRegistration(Images(), "fixture.images", "1", "safe")),
            executable_tool(
                ToolRegistration(Picture(), "fixture.picture", "1", "safe"),
                callers=("tools",),
            ),
        )
        self.declared = tuple(
            ToolDefinition(
                t.definition.name,
                t.definition.description,
                t.definition.input_schema,
                schema_mode=t.definition.schema_mode,
            )
            for t in (Bash, Images, Picture)
        )
        registry = Registry()
        registry.install(Extension("coding", tools=tools))
        source = AgentSource(registry)
        self.tool = define_tool_task({}, workspace_root=root)
        self.generation = define_generation(
            NativeModelSpec("openai", "gpt-test", "Test", "openai-completions"),
            auth_path=root / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            agent=True,
        )
        self.generation_module = generation_module
        self._reconstruct = generation_module.reconstruct_provider
        self.provider: Any = None
        generation_module.reconstruct_provider = lambda *a, **kw: rig.provider  # type: ignore[assignment]
        self.scheduler = TaskScheduler(
            self.session, [self.generation, self.tool], agent=source
        )
        self.scheduler.open()
        self.scheduler.resume()

    def close(self) -> dict[str, int]:
        """Close the Session; what is still held after the close."""
        import gc

        try:
            self.session.close(timeout=WAIT_S)
            gc.collect()
            return {
                "open_spill_files": self.audit.opened - self.audit.closed,
                "live_spills": len(self.audit.alive),
                "live_command_groups": sum(len(env._groups._live) for env in self.envs),
                "held_documents": len(self.session._holds),
            }
        finally:
            self.audit.restore()
            # Spill files stay after a call, as in Pi; the sample removes its
            # own from the system temporary directory.
            for path in self.audit.paths:
                with contextlib.suppress(OSError):
                    os.unlink(path)
                    os.rmdir(os.path.dirname(path))
            self.generation_module.reconstruct_provider = self._reconstruct
            for key, previous in self._environ.items():
                if previous is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = previous
            _close_store(self.store)


def _spill_provider(commands: list[str], images: bool) -> Any:
    from datetime import UTC, datetime

    from pipy_harness.models import HarnessStatus
    from pipy_harness.native.models import ProviderResult, ProviderToolCall

    class Provider:
        supports_tool_calls = True
        name, model_id = "openai", "gpt-test"

        def complete(self, request: Any, **kwargs: Any) -> Any:
            now = datetime.now(UTC)
            if request.provider_turn_index > 0:
                return ProviderResult(
                    HarnessStatus.SUCCEEDED, self.name, self.model_id, now, now, "done"
                )
            calls = [
                ProviderToolCall(
                    f"call-{index}", "bash", json.dumps({"command": command})
                )
                for index, command in enumerate(commands)
            ]
            if images:
                calls.append(ProviderToolCall("call-images", "images", "{}"))
            return ProviderResult(
                HarnessStatus.SUCCEEDED,
                self.name,
                self.model_id,
                now,
                now,
                None,
                tool_calls=tuple(calls),
            )

    return Provider()


def _spill_admit(rig: _SpillRig) -> tuple[int, int]:
    """Admit one model turn on a new conversation: (conversation, task)."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.generation import message_entry
    from pipy_harness.native.models import ProviderRequest

    snapshot = encode_canonical(
        snapshot_provider_request(
            ProviderRequest(
                "system",
                "go",
                "openai",
                "gpt-test",
                rig.root,
                available_tools=rig.declared,
            )
        )
    )

    def change(tx: Any) -> tuple[int, int]:
        cid = int(tx.create_conversation({"kind": "ownerless"}).id)
        tx.append_entry(cid, message_entry(AgentUserMessage(ProductContent("go"))))
        task = tx.create_task(
            rig.generation,
            snapshot,
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )
        return cid, int(task)

    cid, tid = rig.session.commit(change)
    return int(cid), int(tid)


def _closed_while_spilling(backend: str, root: Path) -> dict[str, Any]:
    """A Session close while a ``bash`` call that already spilled still runs:
    the close kills its command and releases its spill."""
    rig = _SpillRig(backend, root)
    groups: list[int] = []
    try:
        rig.provider = _spill_provider([SPILL_INTERRUPTED], images=False)
        _spill_admit(rig)
        deadline = time.monotonic() + WAIT_S
        while rig.audit.opened < 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        groups = [pgid for env in rig.envs for pgid in env._groups._live]
        running = {
            "spill_files_opened": rig.audit.opened,
            "open_spill_files": rig.audit.opened - rig.audit.closed,
            "command_groups": len(groups),
        }
    finally:
        closed = rig.close()
    # Killed members may wait for their reaper for a moment; the probe only
    # asks (signal 0) and never signals a group after the close.
    deadline = time.monotonic() + GROUP_GONE_S
    alive = groups
    while alive and time.monotonic() < deadline:
        alive = [pgid for pgid in alive if _group_alive(pgid)]
        if alive:
            time.sleep(0.05)
    return {
        "before_close": running,
        "after_close": {**closed, "groups_alive": len(alive)},
    }


# How long a closed command's process group may take to disappear.
GROUP_GONE_S = 10.0


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def output_spill(backend: str, root: Path) -> dict[str, Any]:
    """One model turn calls ``bash`` once per ``SPILL_CALLS`` entry and a tool
    whose nested calls return text around two images; then the Session
    closes. Per shell call: the retained window after every chunk, the
    stored result, the spill file and its size, the spill's in-memory
    prefix, and the spill files open when the call returned; per nested
    call: what the caller and its script read and the images kept."""
    from pipy_harness.native.durable.canonical_codec import decode_canonical
    from pipy_harness.native.durable.storage import EntryQuery
    from pipy_harness.native.tools.truncate import OutputTail

    rig = _SpillRig(backend, root / "finished")
    closed: dict[str, int] | None = None
    try:
        rig.provider = _spill_provider(
            [_spill_command(width, lines) for width, lines in SPILL_CALLS],
            images=True,
        )
        cid, tid = _spill_admit(rig)
        asyncio.run(rig.scheduler.await_task(tid))
        rig.session.read_on_line(lambda: None)
        entries = rig.session.commit(
            lambda tx: tx.scan_entries(EntryQuery({"conversationId": cid}), 100)
        ).items
        results = {}
        for entry in sorted(entries, key=lambda e: e.id):
            tree = entry.to_tree()
            if tree.get("kind") == "pi.tool-result":
                message = decode_canonical(tree["model"][0])
                results[message.provider_correlation_id] = message
        shell = []
        for index, (width, lines) in enumerate(SPILL_CALLS):
            seen = rig.calls.get(_spill_command(width, lines), {})
            message = results.get(f"call-{index}")
            path = seen.get("spill_path")
            output = _spill_output(width, lines)
            spill_bytes = spill_matches = None
            if path is not None and os.path.exists(path):
                spill_bytes = os.path.getsize(path)
                with open(path, "rb") as spilled:
                    spill_matches = spilled.read() == output.encode()
            kept = None if message is None else _retained_text(message.content.value)
            shell.append(
                {
                    "line_bytes": width,
                    "lines": lines,
                    "raw_bytes": width * lines,
                    "ran": bool(seen),
                    "is_error": None if message is None else message.is_error,
                    "max_window_bytes": seen.get("max_bytes"),
                    "max_window_lines": seen.get("max_lines"),
                    "stored": None if kept is None else _measure(kept),
                    # The tool's window over the whole output (Pi's tail).
                    "stored_exact": kept == OutputTail().append(output).text,
                    "spilled": path is not None,
                    "spill_bytes": spill_bytes,
                    "spill_matches": spill_matches,
                    "open_spill_files_on_return": seen.get("open_spill_files"),
                }
            )
        outcome = next(
            (
                r.to_tree()["state"].get("outcome")
                for r in rig.scheduler.inspect()
                if int(r.id) == tid
            ),
            None,
        )
        metrics = {
            "outcome": outcome,
            "shell": shell,
            "nested": rig.nested,
            "max_spill_prefix_bytes": rig.audit.max_prefix,
            "spill_files_opened": rig.audit.opened,
        }
    finally:
        closed = rig.close()
    interrupted = _closed_while_spilling(backend, root / "closed")
    return {**metrics, "after_close": closed, "closed_while_spilling": interrupted}


def evaluate_spill(m: dict[str, Any], limits: dict[str, Any]) -> list[dict[str, Any]]:
    cap, lines = limits["window_bytes"], limits["window_lines"]
    checks = [
        _check(
            "the turn completes",
            "count",
            int((m["outcome"] or {}).get("status") == "completed"),
            "==",
            1,
        ),
        _check(
            "spill prefix held in memory",
            "count",
            m["max_spill_prefix_bytes"],
            "<=",
            limits["spill_after_bytes"],
        ),
        _check(
            "spill files opened: one per spilling call",
            "count",
            m["spill_files_opened"] - sum(call["spilled"] for call in m["shell"]),
            "==",
            0,
        ),
    ]
    for key in (
        "open_spill_files",
        "live_spills",
        "live_command_groups",
        "held_documents",
    ):
        checks.append(
            _check(
                f"after close: {key.replace('_', ' ')}",
                "count",
                m["after_close"][key],
                "==",
                0,
            )
        )
    interrupted = m["closed_while_spilling"]
    checks += [
        _check(
            "closed while spilling: the call spilled before the close",
            "count",
            interrupted["before_close"]["open_spill_files"],
            "==",
            1,
        ),
        _check(
            "closed while spilling: its command ran when the Session closed",
            "count",
            interrupted["before_close"]["command_groups"],
            "==",
            1,
        ),
        *(
            _check(
                f"closed while spilling, after close: {key.replace('_', ' ')}",
                "count",
                interrupted["after_close"][key],
                "==",
                0,
            )
            for key in sorted(interrupted["after_close"])
        ),
    ]
    for call in m["shell"]:
        name = f"bash {call['line_bytes']}-byte lines x {call['lines']}"
        over = (
            call["raw_bytes"] > limits["spill_after_bytes"]
            or call["lines"] > limits["spill_after_lines"]
        )
        stored = call["stored"] or {"bytes": cap + 1, "lines": lines + 1}
        checks += [
            _check(f"{name}: ran", "count", int(call["ran"]), "==", 1),
            _check(
                f"{name}: succeeded", "count", int(call["is_error"] is False), "==", 1
            ),
            _check(
                f"{name}: stored result is the window over the whole output",
                "count",
                int(call["stored_exact"]),
                "==",
                1,
            ),
            # Independent of the window's code: below both thresholds the
            # stored result is the whole output.
            _check(
                f"{name}: stored result whole below the thresholds",
                "count",
                int(
                    over
                    or stored == {"bytes": call["raw_bytes"], "lines": call["lines"]}
                ),
                "==",
                1,
            ),
            _check(
                f"{name}: retained window bytes after every chunk",
                "count",
                call["max_window_bytes"] if call["ran"] else cap + 1,
                "<=",
                cap,
            ),
            _check(
                f"{name}: retained window lines after every chunk",
                "count",
                call["max_window_lines"] if call["ran"] else lines + 1,
                "<=",
                lines,
            ),
            _check(f"{name}: stored result bytes", "count", stored["bytes"], "<=", cap),
            _check(
                f"{name}: stored result lines", "count", stored["lines"], "<=", lines
            ),
            _check(
                f"{name}: spills exactly when past a threshold",
                "count",
                int(call["spilled"] == over),
                "==",
                1,
            ),
            _check(
                f"{name}: spill file holds the complete output",
                "count",
                int(
                    call["spill_bytes"] == (call["raw_bytes"] if over else None)
                    and call["spill_matches"] == (True if over else None)
                ),
                "==",
                1,
            ),
            _check(
                f"{name}: spill files open when the call returned",
                "count",
                call["open_spill_files_on_return"]
                if call["open_spill_files_on_return"] is not None
                else 1,
                "==",
                0,
            ),
        ]
    expected = set(NESTED_IMAGE_CALLS)
    checks.append(
        _check(
            "nested image calls returned",
            "count",
            len(expected ^ {(n["width"], n["lines"]) for n in m["nested"]}),
            "==",
            0,
        )
    )
    for nested in m["nested"]:
        name = f"nested picture {nested['width']}-byte lines x {nested['lines']}"
        full = _measure(_nested_text(nested["width"], nested["lines"]))
        fits = full["bytes"] <= cap and full["lines"] <= lines
        checks += [
            _check(
                f"{name}: text whole within the window",
                "count",
                int(not fits or nested["content"] == full),
                "==",
                1,
            ),
            _check(
                f"{name}: succeeded", "count", int(nested["is_error"] is False), "==", 1
            ),
            _check(
                f"{name}: text is the bound over the whole result",
                "count",
                int(nested["content_exact"]),
                "==",
                1,
            ),
            _check(
                f"{name}: script text is the bound over the whole result",
                "count",
                int(nested["script_text_exact"]),
                "==",
                1,
            ),
        ]
        checks.append(
            _check(
                f"{name}: images kept",
                "count",
                nested["images"],
                "==",
                limits["images_per_result"],
            )
        )
        for view in ("content", "script_text", "text_blocks"):
            checks += [
                _check(
                    f"{name}: {view} bytes", "count", nested[view]["bytes"], "<=", cap
                ),
                _check(
                    f"{name}: {view} lines", "count", nested[view]["lines"], "<=", lines
                ),
            ]
    return checks


# -- fanout ------------------------------------------------------------------------


def fanout_counts(tasks: int, root: Path) -> dict[str, Any]:
    from pipy_harness.native.durable.idle_scopes import index_sizes
    from pipy_harness.native.durable.scheduler import TaskScheduler
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    killed = root / "killed.sqlite"
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            base.FANOUT_CHILD,
            str(killed),
            str(tasks),
            str(Path(base.__file__).resolve().parent),
            str(base._src()),
        ],
        capture_output=True,
        timeout=WAIT_S,
    )
    if child.returncode != -signal.SIGKILL:
        raise RuntimeError(
            f"fanout child: {child.returncode} {child.stderr.decode()[-2000:]}"
        )
    definition = base.fanout_definition()
    reopens: list[dict[str, Any]] = []
    for attempt in range(FANOUT_REOPENS):
        copy = root / f"reopen-{attempt}.sqlite"
        for suffix in ("", "-wal"):
            source = Path(f"{killed}{suffix}")
            if source.exists():
                shutil.copyfile(source, f"{copy}{suffix}")
        runs: collections.Counter[int] = collections.Counter()
        lock = threading.Lock()
        session = Session(open_sqlite_storage(str(copy), mode="open"))

        async def counted(task: Any, runtime: Any, context: Any) -> None:
            with lock:
                runs[int(task["id"])] += 1
            await base._fanout_run(task, runtime, context)

        definition_counted = _with_run(definition, counted)
        try:
            scheduler = TaskScheduler(session, [definition_counted], restart_limit=1000)
            scheduler.open()
            began = time.perf_counter()
            scheduler.resume()
            asyncio.run(scheduler.await_idle())
            catch_up_s = time.perf_counter() - began
            sizes = index_sizes(scheduler)
            with scheduler._guard:
                mirror = scheduler._chains.sizes(scheduler._index)
            thread = scheduler._thread
        finally:
            session.close(timeout=WAIT_S)
        statuses = base._task_statuses(copy)
        reopens.append(
            {
                "runs": sum(runs.values()),
                "tasks_run": len(runs),
                "max_runs_per_task": max(runs.values()) if runs else 0,
                "statuses": statuses,
                "index_after_idle": sizes,
                "mirror_after_idle": mirror,
                "catch_up_s": round(catch_up_s, 6),
                "phase_thread_alive_after_close": int(thread.is_alive()),
            }
        )
    return {"tasks": tasks, "reopens": reopens}


def _with_run(definition: Any, run: Any) -> Any:
    from pipy_harness.native.durable.tasks import define_task

    return define_task(
        definition.name,
        definition.version,
        lambda _: {"phase": "run"},
        {"run": run},
        base._fanout_abort,
    )


def evaluate_fanout(m: dict[str, Any], limits: dict[str, Any]) -> list[dict[str, Any]]:
    checks = []
    tasks = m["tasks"]
    for index, r in enumerate(m["reopens"]):
        checks += [
            _check(f"reopen {index}: tasks run", "count", r["tasks_run"], "==", tasks),
            _check(
                f"reopen {index}: runs per task",
                "count",
                r["max_runs_per_task"],
                "==",
                1,
            ),
            _check(
                f"reopen {index}: completed",
                "count",
                r["statuses"].get("terminal/completed", 0),
                "==",
                tasks,
            ),
            _check(
                f"reopen {index}: idle index live after catch-up",
                "count",
                r["index_after_idle"]["live"],
                "==",
                0,
            ),
            _check(
                f"reopen {index}: mirror records after catch-up (F1)",
                "count",
                r["mirror_after_idle"]["records"],
                "==",
                0,
            ),
            _check(
                f"reopen {index}: DE15 projections after catch-up",
                "count",
                r["mirror_after_idle"]["projections"],
                "==",
                0,
            ),
            _check(
                f"reopen {index}: phase thread after close",
                "count",
                r["phase_thread_alive_after_close"],
                "==",
                0,
            ),
        ]
    return checks


# -- sample, run, aggregate ------------------------------------------------------------


# Per cell family: the workload (backend, size, root) and its evaluation.
WORKLOAD_FUNCTIONS: dict[str, Callable[[str, dict[str, Any], Path], dict[str, Any]]] = {
    "de03d1": lambda _b, _s, root: de03d1(root),
    "de27f-reads": lambda b, _s, root: de27f_reads(b, root),
    "de27f-retention": lambda b, _s, root: de27f_retention(b, root),
    "u18-reads": lambda b, _s, _root: u18_reads(b),
    "u19-idle": lambda b, _s, root: u19_idle(b, root),
    "u19-ended-tasks": lambda _b, _s, _root: u19_ended_tasks(),
    "de28f-tokens": lambda b, _s, root: de28f_tokens(b, root),
    "de28f-history": lambda b, _s, root: de28f_history(b, root),
    "progress-linearity": lambda b, _s, root: progress_linearity(b, root),
    "output-caps": lambda _b, _s, _root: output_caps(),
    "output-spill": lambda b, _s, root: output_spill(b, root),
    "fanout-counts": lambda _b, size, root: fanout_counts(size["tasks"], root),
}
EVALUATIONS: dict[
    str, Callable[[dict[str, Any], dict[str, Any], str], list[dict[str, Any]]]
] = {
    "de03d1": lambda m, limits, _b: evaluate_de03d1(m, limits),
    "de27f-reads": evaluate_de27f_reads,
    "de27f-retention": lambda m, limits, _b: evaluate_de27f_retention(m, limits),
    "u18-reads": lambda m, limits, _b: evaluate_u18(m, limits),
    "u19-idle": lambda m, limits, _b: evaluate_u19_idle(m, limits),
    "u19-ended-tasks": lambda m, limits, _b: evaluate_u19_ended(m, limits),
    "de28f-tokens": lambda m, limits, _b: evaluate_de28f_tokens(m, limits),
    "de28f-history": lambda m, limits, _b: evaluate_de28f_history(m, limits),
    "progress-linearity": lambda m, limits, _b: evaluate_progress(m, limits),
    "output-caps": lambda m, limits, _b: evaluate_output(m, limits),
    "output-spill": lambda m, limits, _b: evaluate_spill(m, limits),
    "fanout-counts": lambda m, limits, _b: evaluate_fanout(m, limits),
}


def run_sample(cell_id: str) -> dict[str, Any]:
    cell = CHECK_CELLS[cell_id]
    with tempfile.TemporaryDirectory(prefix="pipy-de45g-") as tmp:
        root = Path(tmp)
        os.chmod(root, 0o700)
        workload = WORKLOAD_FUNCTIONS[cell_id.split("/")[0]]
        metrics = workload(cell["backend"], cell["size"], root)
    return {"cell": cell_id, "metrics": metrics}


def evaluate(cell_id: str, metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """The checks of one sample, recomputed from its raw values and the
    frozen limits (never taken from the sample)."""
    cell = CHECK_CELLS[cell_id]
    family = EVALUATIONS[cell_id.split("/")[0]]
    return family(metrics, cell["limits"], cell["backend"])


def src_identity() -> dict[str, str]:
    """The measured ``src`` tree (a worker commit is not pinned: it does not
    survive integration) and the main commit the driver was written on."""
    tree = base._git("rev-parse", "HEAD:src")
    dirty = bool(base._git("status", "--porcelain", "--", "src"))
    if dirty:
        raise SystemExit("src has uncommitted changes")
    return {"src_tree": tree, "based_on": BASED_ON}


def record_run(cell_id: str, samples: Path, timeout: float) -> dict[str, Any]:
    if cell_id not in CHECK_CELLS:
        raise SystemExit(f"unknown cell {cell_id}")
    build = src_identity()
    slot = os.environ.get("HEAVY_SLOT_HELD") or None
    heavy = {
        "slot": None if slot == "none" else slot,
        "pool": os.environ.get("HEAVY_SLOT_HELD_DIR"),
    }
    before = base.host_load()
    began = time.perf_counter()
    with tempfile.TemporaryFile() as errors:
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                str(Path(__file__).resolve()),
                "sample",
                "--cell",
                cell_id,
            ],
            stdout=subprocess.PIPE,
            stderr=errors,
        )
        timer = threading.Timer(timeout, child.kill)
        timer.start()
        try:
            out = child.stdout.read() if child.stdout else b""
            _pid, status, usage = os.wait4(child.pid, 0)
        finally:
            timer.cancel()
        errors.seek(0)
        err = errors.read()
    wall = time.perf_counter() - began
    after = base.host_load()
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "cell": cell_id,
        "workload_digest": cell_digest(cell_id),
        "build": build,
        "machine": base.machine(),
        "heavy_slot": heavy,
        "load_before": before,
        "load_after": after,
        "loaded": base.noisy(before, after),
        "exit": os.waitstatus_to_exitcode(status),
        "peak_rss_bytes": base._maxrss_bytes(usage.ru_maxrss),
        "cpu_s": round(usage.ru_utime + usage.ru_stime, 6),
        "wall_s": round(wall, 6),
    }
    if record["exit"] == 0:
        record["metrics"] = json.loads(out)["metrics"]
    else:
        record["error"] = err.decode(errors="replace")[-2000:]
    with samples.open("a", encoding="utf-8") as handle:
        handle.write(base.canonical(record) + "\n")
    return record


def sample_status(sample: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """``passed``; ``retry-quiet`` when only time checks failed on a loaded
    host (a ceiling cell); else ``failed``."""
    if sample["exit"] != 0:
        return "failed", []
    checks = evaluate(sample["cell"], sample["metrics"])
    failed = [c for c in checks if not c["ok"]]
    if not failed:
        return "passed", checks
    if sample["loaded"] and all(c["kind"] == "time" for c in failed):
        return "retry-quiet", checks
    return "failed", checks


def _superseded(cell_id: str, sample: dict[str, Any]) -> bool:
    """A sample of an earlier workload revision (another cell digest), kept
    with its reason; a sample of the current digest is never superseded."""
    if "superseded" not in sample:
        return False
    reason = sample["superseded"]
    if not (isinstance(reason, str) and reason.strip()):
        raise ValueError(f"{cell_id}: superseded sample without a reason")
    if sample["workload_digest"] == cell_digest(cell_id):
        raise ValueError(f"{cell_id}: a sample of the current digest is superseded")
    return True


def _check_cell_entry(cell_id: str, samples: list[dict[str, Any]]) -> dict[str, Any]:
    cell = CHECK_CELLS[cell_id]
    digest = cell_digest(cell_id)
    mine = []
    for s in samples:
        if s["cell"] != cell_id or _superseded(cell_id, s):
            continue
        if s["workload_digest"] != digest:
            raise ValueError(f"{cell_id}: sample of another workload digest")
        if s["loaded"] != base.noisy(s["load_before"], s["load_after"]):
            raise ValueError(f"{cell_id}: loaded flag contradicts the load")
        mine.append(s)
    entry: dict[str, Any] = {
        "id": cell_id,
        "kind": cell["kind"],
        "backend": cell["backend"],
        "size": cell["size"],
        "iterations": cell["iterations"],
        "warm": cell["warm"],
        "limits": cell["limits"],
        "workload_digest": digest,
        "samples": len(mine),
    }
    if not mine:
        entry["status"] = "not-run"
        return entry
    statuses = [sample_status(s) for s in mine]
    # A failure of a count, or on a quiet host, stands; a later pass does not
    # hide it. Otherwise one pass is enough, and only loaded time failures
    # leave the cell retry-quiet.
    if any(status == "failed" for status, _ in statuses):
        chosen = next(i for i, (status, _) in enumerate(statuses) if status == "failed")
    elif any(status == "passed" for status, _ in statuses):
        chosen = next(i for i, (status, _) in enumerate(statuses) if status == "passed")
    else:
        chosen = len(mine) - 1
    sample = mine[chosen]
    status, checks = statuses[chosen]
    entry.update(
        status=status,
        sample_index=chosen,
        host=sample["machine"]["host"],
        machine=sample["machine"],
        load_1m=[sample["load_before"]["load_1m"], sample["load_after"]["load_1m"]],
        loaded=sample["loaded"],
        heavy_slot=sample["heavy_slot"],
        build=sample["build"],
        peak_rss_bytes=sample["peak_rss_bytes"],
        cpu_s=sample["cpu_s"],
        wall_s=sample["wall_s"],
        checks=checks,
        raw=sample.get("metrics"),
    )
    if sample["exit"] != 0:
        entry["error"] = sample.get("error")
    return entry


def _build_id(build: Any) -> str | None:
    """A build that names what ran: a non-empty commit string (DE45a2's
    ``--build``) or a mapping of non-empty strings; anything else is none."""
    if isinstance(build, str):
        return "commit:" + build if build.strip() == build and build else None
    if (
        isinstance(build, dict)
        and build
        and all(isinstance(v, str) and v.strip() for v in build.values())
    ):
        return "mapping:" + base.canonical(build)
    return None


def _candidates(
    cell_id: str, digest: str, candidates: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The cell's current candidate samples (DE45a2's checks). As for the
    count cells, only an earlier digest can be superseded, so marking a
    sample cannot restore an older build's verdict."""
    own = [s for s in candidates if s["cell"] == cell_id]
    for s in own:
        if "superseded" in s and s["workload_digest"] == digest:
            raise ValueError(
                f"{cell_id}: a candidate of the current digest is superseded"
            )
    return base._current(cell_id, own)


def _relative_entry(
    cell: dict[str, Any], baselines: dict[str, Any], candidates: list[dict[str, Any]]
) -> dict[str, Any]:
    recorded = (baselines.get("cells") or {}).get(cell["id"], {})
    status = recorded.get("status", "missing")
    if status == "baseline" and recorded.get("workload_digest") != base.cell_digest(
        cell["id"]
    ):
        status = "stale-digest"
    entry: dict[str, Any] = {
        "id": cell["id"],
        "kind": "relative",
        "backend": cell["backend"],
        "size": cell["size"],
        "workload_digest": base.cell_digest(cell["id"]),
        "baseline_status": status,
        "baseline": recorded.get("baseline"),
        "limits": recorded.get("limits"),
        "baseline_build": baselines.get("build"),
        "baseline_host": (baselines.get("machine") or {}).get("host"),
    }
    host = entry["baseline_host"]
    mine = _candidates(cell["id"], entry["workload_digest"], candidates)
    same = [s for s in mine if s["machine"].get("host") == host]
    # One candidate build decides: the build of the newest same-host sample
    # that names one; a sample without a build never counts.
    named = [s for s in same if _build_id(s.get("build")) is not None]
    build = named[-1]["build"] if named else None
    of_build = [s for s in named if _build_id(s["build"]) == _build_id(build)]
    quiet = [
        s for s in of_build if s["exit"] == 0 and not s["noisy"] and not s["overlap"]
    ]
    entry.update(
        candidate_samples=len(mine),
        other_host=len(mine) - len(same),
        candidate_build=build,
        other_build=len(same) - len(of_build),
        quiet=len(quiet),
    )
    n = base.SAMPLES_PER_CELL
    if entry["baseline_status"] != "baseline" or len(quiet) < n:
        entry["status"] = "pending-quiet"
        entry["needs"] = (
            "a DE45a2 baseline (five quiet samples on the pre-switch build) "
            "of the current workload digest"
            if entry["baseline_status"] != "baseline"
            else f"{n} quiet candidate samples of one build on {host}"
        )
        return entry
    sets = []
    for first in (0, n):
        used = quiet[first : first + n]
        if len(used) < n:
            break
        p95 = statistics.median(s["metrics"]["p95_s"] for s in used)
        rss = statistics.median(s["peak_rss_bytes"] for s in used)
        sets.append(
            {
                "median_p95_s": p95,
                "median_peak_rss_bytes": rss,
                "passed": p95 <= entry["limits"]["p95_s"]
                and rss <= entry["limits"]["peak_rss_bytes"],
            }
        )
        if sets[-1]["passed"] and first == 0:
            break
    entry["sets"] = sets
    if sets[0]["passed"]:
        entry["status"] = "passed"
    elif len(sets) == 1:
        entry["status"] = "repeat-due"
    else:
        entry["status"] = "passed" if sets[1]["passed"] else "failed"
    return entry


# Findings this audit names; each is listed with its cells' outcomes.
FINDINGS: dict[str, dict[str, Any]] = {
    "DE45g-F1": {
        "cells": ["u19-ended-tasks/memory"],
        "title": "The scheduler's record mirror keeps every ended task",
        "detail": (
            "The idle index forgets ended chains (Pi's retention), but the "
            "scheduler's record mirror (``inspect()``, ``wake()``) holds every "
            "task record of the store for the scheduler's lifetime, so memory "
            "grows with all tasks ever run (DE31g decision 30 left it open; "
            "P29 stays open). Bounding it changes ``inspect()`` and the wake "
            "projection and is larger than this slice."
        ),
        "closed": (
            "DE45g2: ended chains leave the mirror (connecting edges and the "
            "last 64 ended records stay); inspect() and the wake projection "
            "read ended tasks from Storage or the edges."
        ),
    },
    "DE45g-F2": {
        "cells": [
            "u19-idle/memory",
            "u19-idle/sqlite",
            "u18-reads/memory",
            "u18-reads/sqlite",
        ],
        "title": "Scheduler transactions scan every task and conversation",
        "detail": (
            "``scheduler._tasks`` and ``scheduler._conversations`` page through "
            "the whole task and conversation tables in each scheduler "
            "transaction (apply, change, candidate selection, drains), so a "
            "run's storage reads and rows grow with every idle conversation "
            "and ended task of the store (U19), and a warm run makes hundreds "
            "of reads where Pi makes none (U18). Replacing the scans with the "
            "scheduler's own indexes touches DE15's in-transaction ownership "
            "reads and is larger than this slice."
        ),
        "closed": (
            "DE45g2: scheduler transactions and DE15's capture read the "
            "line-coherent mirror; no whole-table scan remains, and a run "
            "reads the same rows amid 1,000 idle conversations as amid none."
        ),
    },
    "DE45g-F3": {
        "cells": ["progress-linearity/memory", "progress-linearity/sqlite"],
        "title": "An answer over 262,144 characters faults the generation",
        "detail": (
            "The preregistered 1,000-chunk (1 MiB) generation ends ``faulted`` "
            "with 'Durable generation is incompatible' and no answer entry, "
            "because ``AgentAssistantMessage.content`` refuses more than "
            "262,144 characters (Pi has no such cap). The refusal is explicit "
            "but its reason is hidden and the streamed text is not kept; the "
            "linearity checks use 100 and 200 chunks."
        ),
        "closed": (
            "DE45g3: an assistant message has no length cap, as in Pi; the "
            "1,000- and 2,000-chunk generations (revision 3) complete with the "
            "whole answer on Memory and SQLite, and a reopened SQLite store "
            "reads it back."
        ),
    },
    "DE45g-F4": {
        "cells": ["progress-linearity/memory", "progress-linearity/sqlite"],
        "title": "Generation partials cost superlinear CPU",
        "detail": (
            "DE45g: on SQLite the producer CPU of a 200-chunk generation is "
            "about 2.9 times that of 100 chunks (Memory: 1.9), steady over "
            "five runs from an empty store each, while its stored bytes stay "
            "linear. DE45g3 found and removed the SQLite term: each partial "
            "replayed every delta since the document's base (one revision "
            "read per earlier partial); the store now applies a delta to the "
            "committed current state it wrote last (one revision read per "
            "write). At the preregistered 1,000 and 2,000 chunks a shared "
            "term remains on both backends: each partial materializes the "
            "whole partial document again (thaw, validate, apply, freeze), "
            "whose node count grows by one block per 4,096 characters, so "
            "the generation's CPU ratio stays above 2.5 while its bytes and "
            "its largest commit stay linear. Making it constant needs "
            "document values that share unchanged structure (a later "
            "document-values slice)."
        ),
        "closed": (
            "DE45g4, accepted limit: the remaining term is about 4 JSON "
            "container visits per 4,096-character block per partial (count "
            "profile, 1,000 -> 2,000 chunks: 805 -> 1,302 visits per partial "
            "on Memory, 810 -> 1,306 on SQLite; about 308 fixed plus 4 per "
            "block): the Session's draft, the storage's apply and its stored "
            "document and the scheduler's publication each hold the whole "
            "partial value. Making it constant changes the Storage contract's "
            "materialized document or the publication's value (both carry "
            "the whole value), so the stored format and the contracts stay "
            "and the term is a documented service envelope "
            "(docs/durable-deferred-progress.md); the progress cells keep "
            "their preregistered CPU limit."
        ),
        "accepted": True,
        # The one check the accepted limit covers: a quiet host may fail it
        # (DE45q: Memory 2.74), every other check of its cells still counts.
        "accepted_checks": ["generation: producer CPU ratio for 2x chunks (median)"],
    },
    "DE45g-G1": {
        "cells": ["output-spill/memory", "output-spill/sqlite"],
        "title": "Spill and nested-image caps are not driven",
        "detail": (
            "The output cell runs Pi's windows and the executor window only; "
            "shell spill files and nested image outputs need a spill and an "
            "image tool in the driver (P43)."
        ),
        "closed": (
            "DE45g4: the output-spill cells drive the durable bash tool on a "
            "local environment (below both thresholds, exactly at and one "
            "line past each, and 1 and 2 MiB past each) and nested calls whose "
            "results carry text around two images, on Memory and SQLite; "
            "every cap holds and a finished call, a Session close and a close "
            "while a call spills leave no spill file open, no spill alive and "
            "no command group running. No source change was needed."
        ),
    },
    "DE45g-F5": {
        "cells": ["fanout-reopen/sqlite/32"],
        "title": "Reopen to the first runnable task is 1.3x slower with 32 tasks",
        "detail": (
            "DE45q, atlas, quiet window of 2026-12-14: the p95 from reopening "
            "a SIGKILLed 32-task SQLite store to its first runnable task is "
            "25.6 ms and 25.2 ms (medians of two sets of five quiet samples) "
            "against the pre-switch baseline of 19.6 ms (limit 24.5 ms), so "
            "the paired repeat confirms it; peak RSS (1.04x) and the 128-task "
            "cell (44.6 ms against 58.7 ms) pass, and the catch-up halves "
            "(0.44 s against 0.86 s). Not host noise or the interpreter: the "
            "pre-switch build measures 19.0 to 20.1 ms on the candidate's "
            "Python 3.15.3 and SQLite 3.55.0, the candidate 24.8 to 26.6 ms on "
            "the baseline's Python 3.15.2 and SQLite 3.53.1 (diagnostic "
            "samples, five each). DE45g5 (studio, deterministic counts of the "
            "window from reopen to the first runnable task, 32 tasks): the "
            "candidate does less work than the baseline build, not more "
            "(88,019 Python calls against 212,935, 4 table scans against 12, "
            "66 scanned rows against 198, 45 SQL statements against 53, one "
            "commit each; DE45g2's mirror build adds 564 calls at open, the "
            "SQLite document-state cache is not on the path). The repair "
            "removes the open's second scan of both tables (DE15's capture "
            "now reuses the recovery transaction's scan): 50,520 calls, 2 "
            "scans, 33 rows, 43 statements. The wall-time gap is not "
            "reproduced on studio (candidate faster than the baseline) and "
            "is attributed to the host's state after the candidate's "
            "fsync-bound catch-up (not verified on atlas). The cell stays "
            "failed until the next quiet atlas window measures the repaired "
            "build."
        ),
        "closed": (
            "DE45q2, atlas, quiet window of 2026-12-15: the build carrying "
            "DE45g5's single open scan (b2e56443, on the baseline's Python "
            "3.15.2 and SQLite 3.53.1) passes its first set of five quiet "
            "samples: median p95 21.0 ms (20.1 to 21.6 ms) against the 19.6 ms "
            "baseline (1.07x, limit 24.5 ms), peak RSS 1.02x, catch-up 0.46 s "
            "against 0.86 s; no repeat set is due. The earlier candidate's two "
            "failed sets stay in the samples file."
        ),
    },
}


def aggregate(
    samples: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    baselines: dict[str, Any],
) -> dict[str, Any]:
    rows = []
    for row_id, title in ROWS.items():
        cells = [
            _check_cell_entry(cid, samples)
            for cid, cell in CHECK_CELLS.items()
            if cell["row"] == row_id
        ]
        cells += [
            _relative_entry(cell, baselines, candidates)
            for cell in base.CELLS
            if RELATIVE_ROWS[cell["workload"]] == row_id
        ]
        pending = [
            {"id": key, "status": "pending", **base.PENDING[key]}
            for key, row in PENDING_ROWS.items()
            if row == row_id
        ]
        counts = collections.Counter(c["status"] for c in cells + pending)
        rows.append(
            {
                "id": row_id,
                "workload": title,
                "cells": cells,
                "pending": pending,
                "status_counts": dict(sorted(counts.items())),
            }
        )
    statuses = {c["id"]: c["status"] for row in rows for c in row["cells"]}
    findings = {
        name: {
            **finding,
            "statuses": {cid: statuses.get(cid) for cid in finding["cells"]},
        }
        for name, finding in FINDINGS.items()
    }
    total = collections.Counter(status for status in statuses.values())
    return {
        "schema": SCHEMA,
        "slice": SLICE,
        "workload_digest": workload_digest(),
        "baselines_digest": "sha256:"
        + hashlib.sha256(base.canonical(baselines).encode()).hexdigest(),
        "rows": rows,
        "pending": [
            {"id": key, "status": "pending", **base.PENDING[key]}
            for key, row in PENDING_ROWS.items()
            if row is None
        ],
        "findings": findings,
        "status_counts": dict(sorted(total.items())),
    }


DEFAULTS = {
    "samples": Path("tests/fixtures/durable/budget-acceptance-v1.samples.jsonl"),
    "candidates": Path(
        "tests/fixtures/durable/budget-acceptance-v1.candidate.samples.jsonl"
    ),
    "baselines": Path("tests/fixtures/durable/budget-baselines-v1.json"),
    "out": Path("tests/fixtures/durable/budget-acceptance-v1.json"),
}


def _load(path: Path) -> list[dict[str, Any]]:
    return base.load_samples(path) if path.exists() else []


def build_receipt(samples: Path, candidates: Path, baselines: Path) -> dict[str, Any]:
    return aggregate(
        _load(samples),
        _load(candidates),
        json.loads(baselines.read_text(encoding="utf-8")),
    )


def check(samples: Path, candidates: Path, baselines: Path, receipt: Path) -> list[str]:
    recorded = json.loads(receipt.read_text(encoding="utf-8"))
    problems = []
    if recorded.get("workload_digest") != workload_digest():
        problems.append("workload digest differs from the driver's")
    try:
        expected = build_receipt(samples, candidates, baselines)
    except ValueError as error:
        return [*problems, f"samples refused: {error}"]
    for key in sorted(set(expected) | set(recorded)):
        if base.canonical(expected.get(key)) != base.canonical(recorded.get(key)):
            problems.append(f"{key} differs from the aggregate of the samples")
    return problems


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("sample")
    one.add_argument("--cell", required=True, choices=sorted(CHECK_CELLS))
    rec = sub.add_parser("run")
    rec.add_argument("--cell", required=True, choices=sorted(CHECK_CELLS))
    rec.add_argument("--samples", type=Path, default=DEFAULTS["samples"])
    rec.add_argument("--timeout", type=float, default=900.0)
    for name in ("aggregate", "check"):
        cmd = sub.add_parser(name)
        for key in ("samples", "candidates", "baselines", "out"):
            cmd.add_argument(f"--{key}", type=Path, default=DEFAULTS[key])
    sub.add_parser("cells")
    sub.add_parser("digest")
    return parser


def _run_command(args: argparse.Namespace) -> int:
    record = record_run(args.cell, args.samples, args.timeout)
    status = sample_status(record)[0]
    summary = {
        "cell": record["cell"],
        "exit": record["exit"],
        "status": status,
        "load_1m": [record["load_before"]["load_1m"], record["load_after"]["load_1m"]],
        "peak_rss_bytes": record["peak_rss_bytes"],
        "wall_s": record["wall_s"],
    }
    print(base.canonical(summary))
    if record["exit"] != 0:
        print(record.get("error", ""), file=sys.stderr)
    return 0 if record["exit"] == 0 else 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "sample":
        base.use_checkout_src(base._src())
        print(base.canonical(run_sample(args.cell)))
        return 0
    if args.command == "run":
        return _run_command(args)
    if args.command == "aggregate":
        receipt = build_receipt(args.samples, args.candidates, args.baselines)
        text = json.dumps(receipt, indent=1, sort_keys=True) + "\n"
        args.out.write_text(text, encoding="utf-8")
        print(base.canonical(receipt["status_counts"]))
        return 0
    if args.command == "check":
        problems = check(args.samples, args.candidates, args.baselines, args.out)
        for problem in problems:
            print(problem)
        print("receipt: OK" if not problems else f"receipt: {len(problems)} problems")
        return 1 if problems else 0
    print(workload_digest() if args.command == "digest" else "\n".join(CHECK_CELLS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
