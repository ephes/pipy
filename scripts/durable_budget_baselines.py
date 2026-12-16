"""DE45a2: same-host baselines for the relative time/RSS cells of DE45g.

DE45g fails a time/RSS cell without an absolute ceiling when the median of
five warm p95 latency or peak-RSS samples exceeds 1.25x a baseline recorded on
the same host with the owning native workload on the last reviewed pre-switch
build (``docs/specs/2026-12-09-durable-de45-slices.md``, "DE45g"). This driver
owns those workloads and records the baselines:

* ``sample --cell ID`` runs one sample of one cell in this process and prints
  its metrics as JSON (one fresh process per sample, so peak RSS is the
  cell's own).
* ``measure --cell ID --build REF --samples FILE`` records the host load
  (``uptime`` and ``vm_stat`` free pages) right before and after one
  ``sample`` child, takes the child's peak RSS from ``wait4`` and appends one
  raw line to ``FILE``. Run every call inside ``heavy-slot --exclusive --
  timeout N``. A sample is noisy when the 1-minute load was above 2 at either
  point. It also records every other heavy-slot holder of the pool when the
  sample starts and every admission while it runs; a sample with any such
  overlap, outside a slot or without proof of its own slot (``unproven``)
  is overlapped and does not count.
* ``aggregate --samples FILE --out FILE`` writes the baseline per cell: the
  median of the first five quiet samples' p95 latency and peak RSS, or
  ``pending-quiet`` while fewer than five quiet samples exist. Quiet means
  successful, not noisy and not overlapped; samples marked ``superseded``
  stay in the raw file and are only counted.
* ``check --samples FILE --baselines FILE`` recomputes the aggregate and the
  workload digest and exits 1 on any difference.

The workloads use only public native storage, Session, scheduler and watch
APIs, so the same driver can run against an older checkout of ``src``. The
WASI journal-delivery cells (DE45g7) also drive the durable ``codemode`` tool
on the installed real pinned guest through a generation on a fixed provider
wire, and read the rerun's steps through ``codemode_journal._observe`` (the
module's seam for kill points, present since DE35b).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import pwd
import re
import resource
import shutil
import signal
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = 1
NOISY_LOAD = 2.0
SAMPLES_PER_CELL = 5
MAX_RATIO = 1.25

# Frozen workload counts (their digest is recorded with the baselines).
WRITE_TAIL_TIMED_COMMITS = 32
WRITE_TAIL_WARMUP_DELTAS = 16
PUBLICATION_WATCHERS = 16
PUBLICATION_ENTRY_BYTES = 65_536
PUBLICATION_WARMUP = 1
PUBLICATION_TIMED = 8
PUBLICATION_SMALL_ITEMS = 16
# Transcript items are {"n": <6 digits>, "pad": <54 digits>}.
PUBLICATION_ITEM_DIGITS = 6
PUBLICATION_PAD_DIGITS = 54
REOPEN_WARMUP = 1
REOPEN_TIMED = 10
WAIT_S = 120.0
# DE45g7: journal deliveries of one codemode call after a killed real guest.
WASI_DELIVERIES = (100, 1_000)
# The wait for the killed run and for each reopen's outcome. On ae866625 the
# 1,000-delivery killed run alone took over 46 minutes under load (its
# scheduler scans every task in each transaction, DE45g-F2); the sample's
# own ``--timeout`` bounds the whole sample.
WASI_SEED_S = 10_800.0
# The script: N sequential echo calls whose results the killed run journaled,
# then one call past the journal (the first new effect of a rerun).
# Every reply is checked against its call, so a replay that delivers a
# result to the wrong call cannot pass.
WASI_SCRIPT = (
    "wrong = []\n"
    "for i in range({deliveries}):\n"
    "    if str(tools.echo({{'v': i}})) != f'echo {{i}}':\n"
    "        wrong.append(i)\n"
    "last = tools.echo({{'v': 'after'}})\n"
    "text(str([len(wrong), wrong[:5], str(last)]))\n"
)

WORKLOADS: dict[str, dict[str, Any]] = {
    "de27f-write-tail": {
        "g_row": "DE27f history/cache",
        "measures": "write-side tail and checkpoint cost (DE27f: measured separately)",
        "procedure": (
            "One rewindable conversation document seeded with T single-delta "
            "commits since its base (one commit call), then "
            f"{WRITE_TAIL_TIMED_COMMITS} single-delta commits timed one by "
            "one, then one base (checkpoint) commit timed; a warm-up document "
            f"takes {WRITE_TAIL_WARMUP_DELTAS} deltas and a base first."
        ),
        "timed_commits": WRITE_TAIL_TIMED_COMMITS,
        "warmup_deltas": WRITE_TAIL_WARMUP_DELTAS,
        "p95_of": "the timed delta commits",
        "also": ["checkpoint_s", "seed_s"],
    },
    "de28f-publication": {
        "g_row": "DE28f watch publication and cold history",
        "measures": "baseline acquisition, delivery to consumers, p95 publish latency, peak RSS",
        "procedure": (
            "One watched conversation holding M MiB of committed transcript "
            f"({PUBLICATION_ENTRY_BYTES}-byte note entries) and a conversation "
            f"document; {PUBLICATION_WATCHERS} completed projections, document "
            "observers and windowed view observers plus one task graph "
            "observer are mounted (acquire_s); then "
            f"{PUBLICATION_WARMUP} warm-up and {PUBLICATION_TIMED} timed "
            "publications on the watched conversation, each one small entry "
            "and one document change: the commit, which publishes on the line "
            "(p95_s), and until every completed projection delivered a capture "
            "of it and every view observer advanced (deliver_p95_s); the next "
            "publication starts after that."
        ),
        "watchers": PUBLICATION_WATCHERS,
        "entry_bytes": PUBLICATION_ENTRY_BYTES,
        "warmup_publications": PUBLICATION_WARMUP,
        "timed_publications": PUBLICATION_TIMED,
        "publication_small_items": PUBLICATION_SMALL_ITEMS,
        "item_digits": PUBLICATION_ITEM_DIGITS,
        "pad_digits": PUBLICATION_PAD_DIGITS,
        "p95_of": "the timed publication commits",
        "also": ["acquire_s", "deliver_p95_s", "seed_s"],
    },
    "fanout-reopen": {
        "g_row": "Fanout, reopen and WASI",
        "measures": "p95 reopen-to-first-runnable, catch-up time and peak RSS after SIGKILL",
        "procedure": (
            "A child process commits N pending conversation-owned tasks and is "
            "SIGKILLed after the commit (it blocks after the signal). Each "
            f"reopen ({REOPEN_WARMUP} warm-up, {REOPEN_TIMED} timed) opens a "
            "fresh copy of the killed SQLite file and WAL: open, scheduler open "
            "and resume until the first phase starts (p95_s) and until every "
            "task is terminal (catchup_s)."
        ),
        "warmup_reopens": REOPEN_WARMUP,
        "timed_reopens": REOPEN_TIMED,
        "p95_of": "the timed reopen-to-first-runnable intervals",
        "also": ["catchup_s"],
    },
    "wasi-journal-reopen": {
        "g_row": "Fanout, reopen and WASI",
        "measures": (
            "p95 reopen-to-catch-up of N journal deliveries, outcome time and "
            "peak RSS after SIGKILL of the real pinned guest and its host"
        ),
        "procedure": (
            "A child process runs one durable codemode call on the installed "
            "real pinned guest whose script makes N sequential echo calls and "
            "then one more; right after the commit of the journal that holds "
            "the N-th result it SIGKILLs the guest's process group and then "
            "itself (it blocks after the signal). Each reopen "
            f"({REOPEN_WARMUP} warm-up, {REOPEN_TIMED} timed) opens a fresh "
            "copy of the killed SQLite file and WAL: open, scheduler open and "
            "resume until the rerun's barrier passed (p95_s: every journaled "
            "result delivered once and acknowledged, no launch or admission "
            "before it) and until the call's outcome is stored (outcome_s); "
            "the one call past the journal is the only tool run of a reopen."
        ),
        "warmup_reopens": REOPEN_WARMUP,
        "timed_reopens": REOPEN_TIMED,
        "script": WASI_SCRIPT,
        "p95_of": "the timed reopen-to-catch-up intervals",
        "also": ["outcome_s"],
    },
}


# Items of DE45g and the DE45 checklist this build cannot baseline or read.
PENDING: dict[str, dict[str, str]] = {
    "DE38": {
        "owner": "DE45g",
        "reason": (
            "Delivered (DE38a1-DE38c2; P39 audited by DE45d): no relative "
            "cell measures DE38's model children, so no baseline is due; "
            "DE45g adds the cell and its baseline on the pre-switch src "
            "first if it needs one."
        ),
    },
    "DE44h": {
        "owner": "DE44h",
        "reason": (
            "Default switch blocked by DE44g limit 8 (P41, P42, DE45e "
            "dependency); nothing measured."
        ),
    },
}


def _cells() -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = []
    for backend, tails in (
        ("memory", (0, 16, 128, 1024)),
        ("sqlite", (0, 16, 128, 512)),
    ):
        for tail in tails:
            cells.append(
                {
                    "id": f"de27f-write-tail/{backend}/{tail}",
                    "workload": "de27f-write-tail",
                    "backend": backend,
                    "size": {"tail_deltas": tail},
                }
            )
    for backend in ("memory", "sqlite"):
        for mib in (1, 4, 16):
            cells.append(
                {
                    "id": f"de28f-publication/{backend}/{mib}mib",
                    "workload": "de28f-publication",
                    "backend": backend,
                    "size": {"transcript_mib": mib, "watchers": PUBLICATION_WATCHERS},
                }
            )
    for tasks in (32, 128):
        cells.append(
            {
                "id": f"fanout-reopen/sqlite/{tasks}",
                "workload": "fanout-reopen",
                "backend": "sqlite",
                "size": {"tasks": tasks},
            }
        )
    # DE45g7: the fanout row's WASI cells (SQLite: Memory has no reopen).
    for deliveries in WASI_DELIVERIES:
        cells.append(
            {
                "id": f"wasi-journal-reopen/sqlite/{deliveries}",
                "workload": "wasi-journal-reopen",
                "backend": "sqlite",
                "size": {"journal_deliveries": deliveries},
            }
        )
    return cells


CELLS = _cells()
CELL_IDS = {cell["id"]: cell for cell in CELLS}


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def cell_digest(cell_id: str) -> str:
    """One cell's frozen workload counts (not their prose) and statistic.

    Per cell, so adding a cell or workload keeps the samples of the others.
    """
    cell = CELL_IDS[cell_id]
    prose = {"g_row", "measures", "procedure"}
    workload = WORKLOADS[cell["workload"]]
    frozen = {
        "schema": SCHEMA,
        "cell": cell,
        "workload": {k: v for k, v in workload.items() if k not in prose},
        "statistic": {
            "samples": SAMPLES_PER_CELL,
            "noisy_load_1m_above": NOISY_LOAD,
            "excludes_heavy_slot_overlap": True,
            "max_ratio": MAX_RATIO,
        },
    }
    return "sha256:" + hashlib.sha256(canonical(frozen).encode()).hexdigest()


def p95(values: list[float]) -> float:
    """Nearest-rank 95th percentile."""
    if not values:
        raise ValueError("p95 of no values")
    ordered = sorted(values)
    rank = max(1, -(-95 * len(ordered) // 100))
    return ordered[rank - 1]


def _maxrss_bytes(value: int) -> int:
    """``ru_maxrss`` is bytes on macOS and KiB on Linux."""
    return value if sys.platform == "darwin" else value * 1024


# -- workloads ----------------------------------------------------------------


def _storage(backend: str, root: Path) -> Any:
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    if backend == "memory":
        return MemoryStorage()
    return open_sqlite_storage(str(root / "store.sqlite"), mode="create")


def _close(store: Any) -> None:
    close = getattr(store, "close", None)
    if close is not None:
        close()


def write_tail(backend: str, tail: int, root: Path) -> dict[str, Any]:  # noqa: C901
    from pipy_harness.native.durable.storage import StorageWrite, commit_writes

    def commit(store: Any, *writes: dict[str, Any]) -> int:
        return int(commit_writes(store, tuple(StorageWrite(w) for w in writes)))

    def record(id: int, kind: str) -> dict[str, Any]:
        return {
            "id": id,
            "kind": kind,
            "scope": {"kind": "conversation", "conversationId": 1},
            "history": "rewindable",
            "fork": "asOf",
        }

    def delta(id: int, value: int) -> dict[str, Any]:
        ops = [["s", ["count"], value]]
        return {
            "type": "document.change",
            "id": id,
            "content": {"kind": "delta", "version": 1, "ops": ops},
        }

    def base(id: int, value: int) -> dict[str, Any]:
        return {
            "type": "document.change",
            "id": id,
            "content": {"kind": "base", "version": 1, "value": {"count": value}},
        }

    def seed(store: Any, id: int, values: Iterable[int]) -> None:
        batches = tuple((StorageWrite(delta(id, v)),) for v in values)
        if batches:
            result = store.commit(batches, lambda _index, _seq: None)
            if result.refused is not None or result.stored != len(batches):
                raise RuntimeError(f"seeding stored {result.stored} of {len(batches)}")

    def create(store: Any, kind: str) -> int:
        id = int(store.mint_id())
        commit(
            store,
            {
                "type": "document.create",
                "record": record(id, kind),
                "content": {"kind": "base", "version": 1, "value": {"count": 0}},
            },
        )
        return id

    store = _storage(backend, root)
    try:
        commit(store, {"type": "conversation", "value": {"id": 1}})
        warm = create(store, "warm-up")
        seed(store, warm, range(1, WRITE_TAIL_WARMUP_DELTAS + 1))
        commit(store, base(warm, WRITE_TAIL_WARMUP_DELTAS))
        id = create(store, "tail")
        started = time.perf_counter()
        seed(store, id, range(1, tail + 1))
        seed_s = time.perf_counter() - started
        latencies = []
        for value in range(tail + 1, tail + WRITE_TAIL_TIMED_COMMITS + 1):
            started = time.perf_counter()
            commit(store, delta(id, value))
            latencies.append(time.perf_counter() - started)
        last = tail + WRITE_TAIL_TIMED_COMMITS
        before = store.document(id, "current").to_tree()
        started = time.perf_counter()
        commit(store, base(id, last))
        checkpoint_s = time.perf_counter() - started
        after = store.document(id, "current").to_tree()
    finally:
        _close(store)
    counts = {
        "deltas_before_checkpoint": before["deltasSinceBase"],
        "value_before_checkpoint": before["value"]["count"],
        "deltas_after_checkpoint": after["deltasSinceBase"],
        "value_after_checkpoint": after["value"]["count"],
    }
    expected = {
        "deltas_before_checkpoint": last,
        "value_before_checkpoint": last,
        "deltas_after_checkpoint": 0,
        "value_after_checkpoint": last,
    }
    if counts != expected:
        raise RuntimeError(f"write-tail readback {counts} != {expected}")
    return {
        "p95_s": p95(latencies),
        "latencies_s": latencies,
        "checkpoint_s": checkpoint_s,
        "seed_s": seed_s,
        "counts": counts,
    }


def publication(  # noqa: C901
    backend: str, transcript_bytes: int, root: Path
) -> dict[str, Any]:
    from pipy_harness.native.durable.completed_projection import observe_completed
    from pipy_harness.native.durable.conversation_views import ConversationWindow
    from pipy_harness.native.durable.documents import define_doc
    from pipy_harness.native.durable.scheduler import TaskScheduler
    from pipy_harness.native.durable.session_core import Session

    note: Any = define_doc(
        "baseline.publication.note",
        1,
        "conversation",
        lambda: {"items": []},
        "latest",
        "initial",
        checkpoint_when=lambda *_: False,
    )
    # Advances per view observer, so one observer's extra callback cannot
    # stand in for another that never advanced.
    advanced = [0] * PUBLICATION_WATCHERS
    # The newest publication seq each completed projection delivered.
    seen = [-1] * PUBLICATION_WATCHERS
    advanced_lock = threading.Condition()

    class Counting:
        def __init__(self, index: int) -> None:
            self.index = index

        def advance(self, call: Any, context: Any) -> None:
            with advanced_lock:
                advanced[self.index] += 1
                advanced_lock.notify_all()

        def end(self, end: Any) -> None:
            pass

    class Quiet:
        def advance(self, call: Any, context: Any) -> None:
            pass

        def end(self, end: Any) -> None:
            pass

    def item(n: int, tag: int) -> dict[str, str]:
        # Fixed width, so every entry encodes to the same number of bytes.
        return {
            "n": str(n).zfill(PUBLICATION_ITEM_DIGITS),
            "pad": str(tag).zfill(PUBLICATION_PAD_DIGITS),
        }

    item_bytes = len(canonical(item(0, 0)))
    # A compact JSON list of k items takes k * (item + 1) + 1 bytes.
    per_entry = (PUBLICATION_ENTRY_BYTES - 1) // (item_bytes + 1)
    entries = transcript_bytes // PUBLICATION_ENTRY_BYTES

    def payload(tag: int) -> list[dict[str, str]]:
        return [item(n, tag) for n in range(per_entry)]

    entry_bytes = len(canonical(payload(0)))
    if entry_bytes > PUBLICATION_ENTRY_BYTES:
        raise RuntimeError(f"an entry encodes to {entry_bytes} bytes")

    session = Session(_storage(backend, root))
    scheduler = TaskScheduler(session, [])

    async def run() -> dict[str, Any]:  # noqa: C901
        await scheduler.aopen()

        async def create(tx: Any) -> int:
            watched = int((await tx.create_conversation({"kind": "ownerless"})).id)
            await tx.doc(note, conversation_id=watched)
            return watched

        watched = await session.acommit(create)
        started = time.perf_counter()
        for start in range(0, entries, 4):

            def seed(tx: Any, start: int = start) -> None:
                for index in range(start, min(entries, start + 4)):
                    tx.append_entry(watched, {"kind": "note", "data": payload(index)})

            await asyncio.to_thread(session.commit, seed)
        seed_s = time.perf_counter() - started
        held: list[Any] = []
        started = time.perf_counter()
        for index in range(PUBLICATION_WATCHERS):
            watch = await observe_completed(session, watched)

            async def consume(snapshot: Any, index: int = index) -> None:
                seq = snapshot.publication_seq
                with advanced_lock:
                    if seq is not None and seq > seen[index]:
                        seen[index] = seq
                    advanced_lock.notify_all()

            watch.start(consume)
            held.append(watch)
            await session.aobserve_doc(note, Quiet(), conversation_id=watched)
            await session.aobserve_conversation(
                watched, Counting(index), window=ConversationWindow(min=2, max=4)
            )
        await scheduler.aobserve_task_graph(Quiet())
        acquire_s = time.perf_counter() - started

        def publish(n: int) -> tuple[float, float]:
            """The commit (its publication on the line) and until every
            completed projection delivered a capture of it and every view
            observer advanced; the next publication starts after both."""
            with advanced_lock:
                views = list(advanced)
                before = list(seen)

            def write(tx: Any) -> None:
                small = [{"n": i, "tag": n} for i in range(PUBLICATION_SMALL_ITEMS)]
                tx.append_entry(watched, {"kind": "note", "data": small})
                tx.doc(note, conversation_id=watched)["items"].append(n)

            def delivered() -> bool:
                # No other commit happens, so a newer seq is this publication.
                caught_up = all(
                    now > old for now, old in zip(seen, before, strict=True)
                )
                return caught_up and all(
                    now > old for now, old in zip(advanced, views, strict=True)
                )

            began = time.perf_counter()
            session.commit(write)
            committed = time.perf_counter() - began
            with advanced_lock:
                if not advanced_lock.wait_for(delivered, WAIT_S):
                    raise RuntimeError(
                        "the publication was not delivered to every watcher"
                    )
            return committed, time.perf_counter() - began

        for n in range(PUBLICATION_WARMUP):
            await asyncio.to_thread(publish, n)
        published: list[float] = []
        delivered: list[float] = []
        for n in range(PUBLICATION_WARMUP, PUBLICATION_WARMUP + PUBLICATION_TIMED):
            one, all_ = await asyncio.to_thread(publish, n)
            published.append(one)
            delivered.append(all_)

        committed = await asyncio.to_thread(
            lambda: session.snapshot(note, conversation_id=watched)
        )
        items = len(committed.value.thaw()["items"]) if committed is not None else -1
        for watch in held:
            watch.stop()
        return {
            "p95_s": p95(published),
            "latencies_s": published,
            "deliver_p95_s": p95(delivered),
            "deliver_latencies_s": delivered,
            "acquire_s": acquire_s,
            "seed_s": seed_s,
            "counts": {
                "transcript_entries": entries,
                "transcript_payload_bytes": entries * entry_bytes,
                "items_per_entry": per_entry,
                "document_items": items,
            },
        }

    try:
        result = asyncio.run(run())
    finally:
        session.close(timeout=WAIT_S)
    expected = PUBLICATION_WARMUP + PUBLICATION_TIMED
    if result["counts"]["document_items"] != expected:
        raise RuntimeError(f"document readback {result['counts']} != {expected} items")
    return result


FANOUT_CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from durable_budget_baselines import fanout_definition, use_checkout_src
use_checkout_src(Path(sys.argv[4]))
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
path, tasks = sys.argv[1], int(sys.argv[2])
session = Session(open_sqlite_storage(path, mode="create"))
task = fanout_definition()

def create(tx):
    cid = tx.create_conversation({"kind": "ownerless"}).id
    for index in range(tasks):
        tx.create_task(task, {"index": index}, ownership={"kind": "conversation"},
                       conversation_id=cid)

session.commit(create)
os.kill(os.getpid(), signal.SIGKILL)
# Remain here until the kernel delivers the signal.
threading.Event().wait(30)
raise SystemExit("SIGKILL was not delivered")
"""

_FANOUT_HOOK: list[Callable[[], None]] = []


async def _fanout_run(task: Any, runtime: Any, _context: Any) -> None:
    for hook in list(_FANOUT_HOOK):
        hook()
    await runtime.commit(
        lambda _tx, _row: {
            "status": "terminal",
            "outcome": {"status": "completed", "result": None},
        }
    )


async def _fanout_abort(_task: Any, runtime: Any, _context: Any) -> None:
    await runtime.commit(
        lambda _tx, _row: {"status": "terminal", "outcome": {"status": "aborted"}}
    )


def fanout_definition() -> Any:
    from pipy_harness.native.durable.tasks import define_task

    return define_task(
        "baseline.fanout.task",
        1,
        lambda _: {"phase": "run"},
        {"run": _fanout_run},
        _fanout_abort,
    )


def fanout_reopen(tasks: int, root: Path) -> dict[str, Any]:
    from pipy_harness.native.durable.scheduler import TaskScheduler
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    killed = root / "killed.sqlite"
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            FANOUT_CHILD,
            str(killed),
            str(tasks),
            str(Path(__file__).resolve().parent),
            str(_src()),
        ],
        capture_output=True,
        timeout=WAIT_S,
    )
    if child.returncode != -signal.SIGKILL:
        raise RuntimeError(
            f"fanout child: {child.returncode} {child.stderr.decode()[-2000:]}"
        )
    definition = fanout_definition()
    first: list[float] = []
    catchup: list[float] = []
    statuses: list[dict[str, int]] = []
    for attempt in range(REOPEN_WARMUP + REOPEN_TIMED):
        copy = root / f"reopen-{attempt}.sqlite"
        for suffix in ("", "-wal"):
            source = Path(f"{killed}{suffix}")
            if source.exists():
                shutil.copyfile(source, f"{copy}{suffix}")
        entered = threading.Event()
        _FANOUT_HOOK[:] = [entered.set]
        began = time.perf_counter()
        session = Session(open_sqlite_storage(str(copy), mode="open"))
        try:
            scheduler = TaskScheduler(session, [definition], restart_limit=1000)
            scheduler.open()
            scheduler.resume()
            if not entered.wait(WAIT_S):
                raise RuntimeError("no task became runnable")
            runnable = time.perf_counter() - began
            asyncio.run(scheduler.await_idle())
            done = time.perf_counter() - began
        finally:
            _FANOUT_HOOK.clear()
            session.close(timeout=WAIT_S)
        statuses.append(_task_statuses(copy))
        if attempt >= REOPEN_WARMUP:
            first.append(runnable)
            catchup.append(done)
    expected = {"terminal/completed": tasks}
    if any(found != expected for found in statuses):
        raise RuntimeError(f"fanout readback {statuses} != {expected}")
    return {
        "p95_s": p95(first),
        "latencies_s": first,
        "catchup_s": statistics.median(catchup),
        "catchup_latencies_s": catchup,
        "counts": {"tasks": tasks, "reopens": len(statuses), "completed": tasks},
    }


def _task_statuses(path: Path) -> dict[str, int]:
    """Count the stored task outcomes of a closed SQLite store."""
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.durable.storage import TaskQuery

    store = open_sqlite_storage(str(path), mode="open")
    try:
        found: dict[str, int] = {}
        cursor = None
        while True:
            page = store.scan_tasks(TaskQuery({}), 100, cursor)
            for record in page.items:
                state = record.to_tree()["state"]
                key = state["status"]
                if key == "terminal":
                    key = f"terminal/{state['outcome']['status']}"
                found[key] = found.get(key, 0) + 1
            cursor = page.next
            if cursor is None:
                return found
    finally:
        store.close()


# -- WASI journal deliveries after a killed real guest (DE45g7) -----------------------

WASI_CHILD = r"""
import json, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from durable_budget_baselines import use_checkout_src, wasi_kill_guests, _WasiHost
use_checkout_src(Path(sys.argv[4]))
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
path, deliveries, root = sys.argv[1], int(sys.argv[2]), Path(sys.argv[5])

def observe(event, value):
    # Right after the commit of the journal that holds the last result: the
    # guest waits for that result's delivery. SIGKILL it, then this host.
    if event == "journal" and len(value["entries"]) >= deliveries:
        wasi_kill_guests(root / "guests.json")
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(30)
        raise SystemExit("SIGKILL was not delivered")

codemode_journal._observe = observe
session = Session(open_sqlite_storage(path, mode="create"))
host = _WasiHost(session, root, deliveries)
# The ids are on disk before the scheduler can reach the kill point.
(root / "admitted.json").write_text(json.dumps(host.admit()))
host.open()
threading.Event().wait(float(sys.argv[6]))
raise SystemExit("the journal never held every result")
"""


def wasi_kill_guests(record: Path) -> None:
    """SIGKILL this process's codemode workers (each leads its own process
    group) and record their pids."""
    found = subprocess.run(
        ["pgrep", "-P", str(os.getpid())], capture_output=True, text=True
    ).stdout.split()
    pids = [int(pid) for pid in found]
    record.write_text(json.dumps(pids))
    for pid in pids:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class _WasiEcho:
    """``echo``: answers ``echo <v>`` and counts each run."""

    def __init__(self, runs: list[Any]) -> None:
        from pipy_harness.native.tools.base import ToolDefinition

        self.runs = runs
        self.definition = ToolDefinition(
            "echo",
            "Echo a value back",
            {"type": "object", "properties": {"v": {"description": "A value"}}},
            schema_mode="foreign",
        )

    def invoke(self, request: Any, context: Any) -> Any:
        from pipy_harness.native.tools.base import ToolExecutionResult

        value = request.arguments.get("v")
        self.runs.append(value)
        return ToolExecutionResult(
            request.tool_request_id,
            f"echo {value}",
            provider_correlation_id=request.provider_correlation_id,
        )


class _WasiWire:
    """A fixed provider wire: the first turn calls ``codemode`` with the
    script, every later one answers ``done`` (stateless, so a reopened
    process continues it)."""

    def __init__(self, code: str) -> None:
        self.code = code

    def post_json(self, url: str, **kwargs: Any) -> Any:
        from pipy_harness.native.http import JsonResponse

        body = kwargs["body"]
        turn = sum(1 for m in body["messages"] if m["role"] == "assistant")
        message: dict[str, Any] = {"content": "done" if turn else ""}
        if not turn:
            arguments = json.dumps({"code": self.code})
            message["tool_calls"] = [
                {
                    "id": "call-codemode",
                    "type": "function",
                    "function": {"name": "codemode", "arguments": arguments},
                }
            ]
        return JsonResponse(
            200,
            {
                "choices": [
                    {
                        "message": message,
                        "finish_reason": "tool_calls" if not turn else "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 2,
                    "completion_tokens": 1,
                    "total_tokens": 3,
                },
            },
        )


class _WasiHost:
    """One Session with the durable ``codemode`` tool on the installed real
    pinned runtime, an ``echo`` tool and a generation on a fixed wire."""

    def __init__(self, session: Any, root: Path, deliveries: int) -> None:
        from pipy_harness.native.catalog import NativeModelSpec
        from pipy_harness.native.codemode import default_paths
        from pipy_harness.native.codemode.runtime import RUNTIME_PIN, CodemodePaths
        from pipy_harness.native.durable.codemode_tool import (
            CodemodeToolOptions,
            codemode_extension,
        )
        from pipy_harness.native.durable.conversations import Conversations
        from pipy_harness.native.durable.generation import define_generation
        from pipy_harness.native.durable.generation_agent import AgentSource
        from pipy_harness.native.durable.generation_backoff import GenerationRetry
        from pipy_harness.native.durable.registry import Extension, Registry
        from pipy_harness.native.durable.tool_execution import (
            ToolRegistration,
            define_tool_task,
        )
        from pipy_harness.native.durable.tool_resolution import executable_tool

        self.session, self.root = session, root
        self.runs: list[Any] = []
        # The installed runtime under the sample's private root (its compile
        # cache stays there, shared by the killed run and every reopen).
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        runtime = default_paths(home).runtime_dir()
        if not runtime.is_dir():
            raise RuntimeError(f"codemode runtime is not installed at {runtime}")
        link = root / "codemode" / "runtime" / RUNTIME_PIN.dir_name
        if not link.exists():
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(runtime)
        registry: Any = Registry()
        echo = executable_tool(
            ToolRegistration(_WasiEcho(self.runs), "baseline.echo", "1", "safe")
        )
        registry.install(Extension("tool:echo", tools=(echo,)))
        options = CodemodeToolOptions(paths=CodemodePaths(root / "codemode"))
        registry.install(codemode_extension(options))
        self.registry = registry
        self.source = AgentSource(registry)
        self.generation = define_generation(
            NativeModelSpec("openai", "gpt-test", "Test", "openai-completions"),
            auth_path=root / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=_WasiWire(WASI_SCRIPT.format(deliveries=deliveries)),
            agent=True,
            retry=GenerationRetry(False, 0, 0),
        )
        self.tool = define_tool_task({}, workspace_root=root)
        self.conversations = Conversations(session)
        self.scheduler: Any = None

    def open(self) -> Any:
        from pipy_harness.native.durable.scheduler import TaskScheduler

        self.scheduler = TaskScheduler(
            self.session, [self.generation, self.tool], agent=self.source
        )
        self.conversations.attach(self.scheduler)
        self.scheduler.open()
        self.scheduler.resume()
        return self.scheduler

    def admit(self) -> dict[str, int]:
        """Commit one user entry and a generation answering it on a new
        conversation; returns their ids (``open`` then runs it)."""
        from pipy_harness.native.agent.content import ProductContent
        from pipy_harness.native.agent.messages import AgentUserMessage
        from pipy_harness.native.agent.request import snapshot_provider_request
        from pipy_harness.native.durable.canonical_codec import encode_canonical
        from pipy_harness.native.durable.generation import message_entry
        from pipy_harness.native.models import ProviderRequest

        tools = tuple(tool.definition for _, tool in self.registry.snapshot().tools())
        snapshot = encode_canonical(
            snapshot_provider_request(
                ProviderRequest(
                    "", "go", "openai", "gpt-test", self.root, available_tools=tools
                )
            )
        )

        def change(tx: Any) -> dict[str, int]:
            cid = tx.create_conversation({"kind": "ownerless"}).id
            tx.append_entry(cid, message_entry(AgentUserMessage(ProductContent("go"))))
            task = tx.create_task(
                self.generation,
                snapshot,
                ownership={"kind": "conversation"},
                conversation_id=cid,
            )
            return {"conversation": int(cid), "generation": int(task)}

        return dict(self.session.commit(change))


def _wasi_result(session: Any, cid: int) -> tuple[str, bool]:
    """The stored ``codemode`` tool result of the conversation."""
    from pipy_harness.native.durable.canonical_codec import decode_canonical
    from pipy_harness.native.durable.storage import EntryQuery

    found = []
    cursor = None
    while True:
        page = session.commit(
            lambda tx, c=cursor: tx.scan_entries(
                EntryQuery({"conversationId": cid}), 100, c
            )
        )
        for entry in page.items:
            tree = entry.to_tree()
            if tree.get("kind") == "pi.tool-result":
                message = decode_canonical(tree["model"][0])
                if message.tool_name == "codemode":
                    found.append(message)
        cursor = page.next
        if cursor is None:
            break
    if len(found) != 1:
        raise RuntimeError(f"{len(found)} codemode results")
    return str(found[0].content.value), bool(found[0].is_error)


# The script's output when every reply matched its call.
WASI_OUTPUT = str([0, [], "echo after"])


def wasi_journal_reopen(deliveries: int, root: Path) -> dict[str, Any]:  # noqa: C901
    """A child runs one ``codemode`` call of ``deliveries`` sequential tool
    calls on SQLite and is SIGKILLed with its guest right after the commit of
    the journal that holds the last result. Each reopen (``REOPEN_WARMUP``
    warm-up, ``REOPEN_TIMED`` timed) opens a fresh copy of the killed file:
    open, scheduler open and resume until the rerun's barrier passed (every
    journaled result delivered once and acknowledged, ``p95_s``) and until
    the call's outcome is stored (``outcome_s``)."""
    from pipy_harness.native.durable import codemode_journal
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    killed = root / "killed.sqlite"
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            WASI_CHILD,
            str(killed),
            str(deliveries),
            str(Path(__file__).resolve().parent),
            str(_src()),
            str(root),
            str(WASI_SEED_S),
        ],
        capture_output=True,
        timeout=WASI_SEED_S + 30,
    )
    if child.returncode != -signal.SIGKILL:
        raise RuntimeError(
            f"wasi child: {child.returncode} {child.stderr.decode()[-2000:]}"
        )
    guests = json.loads((root / "guests.json").read_text())
    ids = json.loads((root / "admitted.json").read_text())
    if len(guests) != 1:
        raise RuntimeError(f"the killed host had {len(guests)} codemode workers")
    catchup: list[float] = []
    outcome: list[float] = []
    reopens: list[dict[str, Any]] = []
    for attempt in range(REOPEN_WARMUP + REOPEN_TIMED):
        copy = root / f"reopen-{attempt}.sqlite"
        for suffix in ("", "-wal"):
            source = Path(f"{killed}{suffix}")
            if source.exists():
                shutil.copyfile(source, f"{copy}{suffix}")
        events: list[tuple[str, Any, float]] = []
        barrier = threading.Event()
        stored = threading.Event()

        def observe(event: str, value: Any) -> None:
            now = time.perf_counter()
            if event in ("delivered", "idle"):
                value = list(value)
            elif event not in ("launch", "admission"):
                value = None
            events.append((event, value, now))
            if event == "idle" and value[0] >= deliveries:
                barrier.set()
            if event == "result":
                stored.set()

        codemode_journal._observe = observe
        began = time.perf_counter()
        session = Session(open_sqlite_storage(str(copy), mode="open"))
        try:
            host = _WasiHost(session, root, deliveries)
            scheduler = host.open()
            if not stored.wait(WASI_SEED_S):
                raise RuntimeError("the rerun stored no outcome")
            record = asyncio.run(
                asyncio.wait_for(scheduler.await_task(ids["generation"]), WAIT_S)
            )
            status = record.to_tree()["state"]["outcome"]["status"]
            text, is_error = _wasi_result(session, ids["conversation"])
        finally:
            codemode_journal._observe = None
            session.close(timeout=WAIT_S)
        cut = next(
            i
            for i, (e, v, _t) in enumerate(events)
            if e == "idle" and v[0] >= deliveries
        )
        before, after = events[:cut], events[cut + 1 :]
        delivered = [v[1] for e, v, _t in before if e == "delivered"]
        found = {
            "generation": status,
            "is_error": is_error,
            "output_ok": text.endswith(WASI_OUTPUT),
            "delivered_before_barrier": len(delivered),
            "distinct_delivered": len(set(delivered)),
            "effects_before_barrier": sum(
                1 for e, _v, _t in before if e in ("launch", "admission")
            ),
            "launches_after_barrier": sum(1 for e, _v, _t in after if e == "launch"),
            "tool_runs": list(host.runs),
        }
        reopens.append(found)
        want = {
            "generation": "completed",
            "is_error": False,
            "output_ok": True,
            "delivered_before_barrier": deliveries,
            "distinct_delivered": deliveries,
            "effects_before_barrier": 0,
            "launches_after_barrier": 1,
            "tool_runs": ["after"],
        }
        if found != want:
            raise RuntimeError(f"wasi reopen {attempt}: {found} != {want}")
        if attempt >= REOPEN_WARMUP:
            catchup.append(events[cut][2] - began)
            result_at = next(t for e, _v, t in events if e == "result")
            outcome.append(result_at - began)
    return {
        "p95_s": p95(catchup),
        "latencies_s": catchup,
        "outcome_s": statistics.median(outcome),
        "outcome_latencies_s": outcome,
        "counts": {
            "deliveries": deliveries,
            "reopens": len(reopens),
            "killed_guests": len(guests),
            "delivered_per_reopen": deliveries,
            "effects_before_catch_up": 0,
            "new_tool_runs_per_reopen": 1,
        },
    }


def _src() -> Path:
    return Path(__file__).resolve().parents[1] / "src"


def use_checkout_src(src: Path) -> None:
    """Import ``pipy_harness`` from ``src`` and nowhere else.

    The children run with ``-I``, which ignores ``PYTHONPATH``; an installed
    wheel or another checkout's editable install must not be measured under
    this checkout's build identity.
    """
    root = src.resolve()
    sys.path.insert(0, str(root))
    import pipy_harness

    found = Path(pipy_harness.__file__).resolve()
    if not found.is_relative_to(root):
        raise RuntimeError(f"pipy_harness imported from {found}, not {root}")


def run_sample(cell_id: str) -> dict[str, Any]:
    cell = CELL_IDS[cell_id]
    with tempfile.TemporaryDirectory(prefix="pipy-de45a2-") as tmp:
        root = Path(tmp)
        os.chmod(root, 0o700)
        size = cell["size"]
        if cell["workload"] == "de27f-write-tail":
            metrics = write_tail(cell["backend"], size["tail_deltas"], root)
        elif cell["workload"] == "de28f-publication":
            metrics = publication(cell["backend"], size["transcript_mib"] << 20, root)
        elif cell["workload"] == "fanout-reopen":
            metrics = fanout_reopen(size["tasks"], root)
        else:
            metrics = wasi_journal_reopen(size["journal_deliveries"], root)
    metrics["self_maxrss_bytes"] = _maxrss_bytes(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    )
    return {"cell": cell_id, "metrics": metrics}


# -- host load and identity ---------------------------------------------------

_LOAD = re.compile(r"load averages?:\s*([\d.]+),?\s+([\d.]+),?\s+([\d.]+)")
_FREE = re.compile(r"Pages free:\s+(\d+)")
_PAGE = re.compile(r"page size of (\d+) bytes")


def parse_load(uptime: str, vm_stat: str | None) -> dict[str, Any]:
    match = _LOAD.search(uptime)
    if match is None:
        raise ValueError(f"no load averages in uptime output: {uptime!r}")
    load = {
        "uptime": uptime.strip(),
        "load_1m": float(match.group(1)),
        "load_5m": float(match.group(2)),
        "load_15m": float(match.group(3)),
        "free_pages": None,
        "page_bytes": None,
    }
    if vm_stat is not None:
        free = _FREE.search(vm_stat)
        page = _PAGE.search(vm_stat)
        load["free_pages"] = int(free.group(1)) if free else None
        load["page_bytes"] = int(page.group(1)) if page else None
    return load


def host_load() -> dict[str, Any]:
    uptime = subprocess.run(
        ["uptime"], capture_output=True, text=True, check=True
    ).stdout
    vm_stat = None
    if shutil.which("vm_stat"):
        vm_stat = subprocess.run(
            ["vm_stat"], capture_output=True, text=True, check=True
        ).stdout
    return {"at": _now(), **parse_load(uptime, vm_stat)}


def noisy(before: dict[str, Any], after: dict[str, Any]) -> bool:
    return before["load_1m"] > NOISY_LOAD or after["load_1m"] > NOISY_LOAD


LOG_SETTLE_S = 1.0
LOG_READS = 5
# Samples measured before the proof of the slot (the evening run of
# 2026-12-10 ended 21:40 UTC) carry no ``unproven`` list; any later one must.
LEGACY_OVERLAP_BEFORE = "2026-12-10T22:00:00Z"


def local_stamp(text: str) -> float:
    """Seconds since the epoch of a heavy-slot log time (local, with offset)."""
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S%z").timestamp()


def heavy_slot_overlap(
    status: dict[str, Any],
    log_lines: Iterable[str],
    own_slot: str,
    since: float,
    until: float,
    ancestors: frozenset[int],
) -> dict[str, Any]:
    """Who shared the pool with the sample in ``own_slot``.

    ``since`` is taken before ``status`` (``heavy-slot --status --json``) is
    read. ``held_at_start``: every other held slot of ``status``.
    ``started_during``: every admission (``start`` line of the pool's log) in
    another slot from the whole second before ``since`` to ``until`` (the
    log cuts its times to whole seconds); a command admitted before
    ``since`` and still running is in the status. Together they cover every command
    that ran beside the sample: one already running shows in the status, one
    admitted later in the log, ended or not.

    ``unproven`` names the evidence that is missing: ``own_slot`` not held in
    ``status``, or no ``start`` line of ``own_slot`` at or before ``since``
    whose process is one of ``ancestors`` (this process and its parents; the
    log records the pid of the command heavy-slot ran). Empty lists without
    that evidence would only show that nobody was seen, not that nobody ran.
    """
    held = [
        f"{slot['slot']}: {slot.get('holder', '')}".rstrip()
        for slot in status.get("slot_states", [])
        if slot.get("state") == "held" and slot.get("slot") != own_slot
    ]
    unproven = []
    if not any(
        slot.get("state") == "held" and slot.get("slot") == own_slot
        for slot in status.get("slot_states", [])
    ):
        unproven.append("own slot not held in the pool status")
    admitted = False
    during = []
    for line in log_lines:
        try:
            record = json.loads(line)
            at = local_stamp(record["t"])
        except (ValueError, KeyError, TypeError):
            continue
        if record.get("event") != "start":
            continue
        if record.get("slot") == own_slot:
            if at <= since and record.get("pid") in ancestors:
                admitted = True
            continue
        if math.floor(since) - 1 <= at <= until:
            during.append(
                {
                    key: record.get(key)
                    for key in ("t", "slot", "label", "run", "cmd", "exclusive")
                }
            )
    if not admitted:
        unproven.append("no admission of this command in the pool log")
    return {"held_at_start": held, "started_during": during, "unproven": unproven}


def overlapped(heavy_slot: dict[str, Any]) -> bool:
    """A sample shared the host unless it ran in a slot with nobody beside it.

    Samples measured before ``LEGACY_OVERLAP_BEFORE`` have no ``unproven``
    or ``held_at_end`` list; they are judged on the lists they carry
    (``_current`` refuses a later sample without them).
    """
    return (
        not heavy_slot.get("slot")
        or bool(heavy_slot["held_at_start"])
        or bool(heavy_slot["started_during"])
        or bool(heavy_slot.get("held_at_end"))
        or bool(heavy_slot.get("unproven"))
    )


def ancestor_pids() -> frozenset[int]:
    """This process and every parent up to pid 1."""
    pids = {os.getpid()}
    pid = os.getppid()
    while pid > 1 and pid not in pids:
        pids.add(pid)
        try:
            out = subprocess.run(
                ["ps", "-o", "ppid=", "-p", str(pid)],
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
        except OSError:
            # Keep the pids known so far; no match among them is unproven.
            break
        pid = int(out) if out.isdigit() else 0
    return frozenset(pids)


def pool_evidence(
    pool: str,
    own_slot: str,
    status_at_start: dict[str, Any],
    since: float,
    until: float,
) -> dict[str, Any]:
    """The overlap lists of a sample that ran in ``own_slot`` of ``pool``.

    Reads the pool status again after the sample (``held_at_end``: a command
    admitted during the sample and still running). heavy-slot appends log
    lines from a detached writer, so the log is read until two reads
    ``LOG_SETTLE_S`` apart give the same lists, at most ``LOG_READS`` times;
    a log that keeps changing leaves the sample unproven. A command that
    started and ended within the sample and whose line the writer lost (it
    gives up on a log that hangs) or wrote later than those reads is not
    seen; the load check is the backstop for it.
    """
    ancestors = ancestor_pids()
    unproven: list[str] = []
    try:
        read = _pool_status(pool)
    except (OSError, subprocess.SubprocessError, ValueError):
        read = None
    if read is None:
        unproven.append("no pool status after the sample")
    status_at_end = read or {}
    held_at_end = [
        f"{slot['slot']}: {slot.get('holder', '')}".rstrip()
        for slot in status_at_end.get("slot_states", [])
        if slot.get("state") == "held" and slot.get("slot") != own_slot
    ]
    found: dict[str, Any] | None = None
    for _ in range(LOG_READS):
        time.sleep(LOG_SETTLE_S)
        current = heavy_slot_overlap(
            status_at_start,
            _pool_log(pool, since, until),
            own_slot,
            since,
            until,
            ancestors,
        )
        if current == found:
            break
        found = current
    else:
        unproven.append("pool log still changing after the sample")
    assert found is not None
    found["held_at_end"] = held_at_end
    found["unproven"] = [*found["unproven"], *unproven]
    return found


def _pool_status(pool: str | None) -> dict[str, Any] | None:
    exe = shutil.which("heavy-slot")
    if pool is None or exe is None:
        return None
    out = subprocess.run(
        [exe, "--dir", pool, "--status", "--json"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    status: dict[str, Any] = json.loads(out)
    return status


def _pool_log(pool: str, since: float, until: float) -> list[str]:
    # The command's own admission precedes ``since``, possibly by a day line.
    days = sorted(
        {
            datetime.fromtimestamp(at).strftime("%Y-%m-%d")
            for at in (since - 3600, since - 1, until)
        }
    )
    lines: list[str] = []
    for day in days:
        path = Path(pool) / "log" / f"{day}.jsonl"
        if path.exists():
            lines += path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[1],
    ).stdout.strip()


def build_identity(ref: str) -> dict[str, str]:
    """The measured product: ``ref``'s ``src`` tree, which must equal this
    checkout's committed and unmodified ``src``."""
    commit = _git("rev-parse", "--verify", f"{ref}^{{commit}}")
    tree = _git("rev-parse", f"{commit}:src")
    if _git("rev-parse", "HEAD:src") != tree:
        raise SystemExit(f"src differs from {ref}; the baseline measures {ref}'s src")
    if _git("status", "--porcelain", "--", "src"):
        raise SystemExit("src has uncommitted changes")
    return {"commit": commit, "src_tree": tree}


def machine() -> dict[str, Any]:
    info: dict[str, Any] = {
        "host": platform.node(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "timer": "time.perf_counter",
    }
    if sys.platform == "darwin":
        for key in ("hw.model", "hw.memsize", "machdep.cpu.brand_string"):
            info[key] = subprocess.run(
                ["sysctl", "-n", key], capture_output=True, text=True
            ).stdout.strip()
    return info


def _kill_group(pgid: int) -> None:
    """SIGKILL what is left of a sample's process group and wait (at most
    ten seconds) until it is gone."""
    deadline = time.monotonic() + 10.0
    try:
        os.killpg(pgid, signal.SIGKILL)
        while time.monotonic() < deadline:
            os.killpg(pgid, 0)
            time.sleep(0.05)
    except (ProcessLookupError, PermissionError):
        return


def measure(cell_id: str, ref: str, samples: Path, timeout: float) -> dict[str, Any]:
    if cell_id not in CELL_IDS:
        raise SystemExit(f"unknown cell {cell_id}")
    build = build_identity(ref)
    # heavy-slot names the slot and pool it admitted this command in; "none"
    # means it ran the command without a slot.
    own_slot = os.environ.get("HEAVY_SLOT_HELD") or None
    if own_slot == "none":
        own_slot = None
    pool = os.environ.get("HEAVY_SLOT_HELD_DIR") or None
    # The log window opens before the status is read, so an admission
    # between the two is in the log.
    since = time.time()
    pool_status = _pool_status(pool) if own_slot else None
    before = host_load()
    # stderr goes to a file, so a chatty child cannot block on a full pipe.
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
            # Its own process group, so the watchdog also ends a child it
            # started (the WASI seed; a codemode guest leaves when its host's
            # pipes close).
            start_new_session=True,
        )
        timer = threading.Timer(timeout, _kill_group, (child.pid,))
        timer.start()
        try:
            out = child.stdout.read() if child.stdout else b""
            _pid, status, usage = os.wait4(child.pid, 0)
        finally:
            timer.cancel()
            _kill_group(child.pid)
        errors.seek(0)
        err = errors.read()
    child.returncode = os.waitstatus_to_exitcode(status)
    after = host_load()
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
        heavy.update(pool_evidence(pool, own_slot, pool_status, since, until))
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "cell": cell_id,
        "heavy_slot": heavy,
        "overlap": overlapped(heavy),
        "build": build,
        "workload_digest": cell_digest(cell_id),
        "machine": machine(),
        "load_before": before,
        "load_after": after,
        "noisy": noisy(before, after),
        "exit": child.returncode,
        "peak_rss_bytes": _maxrss_bytes(usage.ru_maxrss),
        "cpu_s": round(usage.ru_utime + usage.ru_stime, 6),
    }
    if child.returncode == 0:
        record["metrics"] = json.loads(out)["metrics"]
    else:
        record["error"] = err.decode(errors="replace")[-2000:]
    with samples.open("a", encoding="utf-8") as handle:
        handle.write(canonical(record) + "\n")
    return record


# -- aggregate and check ------------------------------------------------------


def load_samples(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _current(cell_id: str, samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cell's samples that are not superseded, each checked against its
    digest, its load and its pool."""
    digest = cell_digest(cell_id)
    current = []
    for s in samples:
        if "superseded" in s:
            if not (isinstance(s["superseded"], str) and s["superseded"].strip()):
                raise ValueError(f"{cell_id}: superseded sample without a reason")
            continue
        if s["workload_digest"] != digest:
            raise ValueError(f"{cell_id}: sample of another workload digest")
        if s["noisy"] != noisy(s["load_before"], s["load_after"]):
            raise ValueError(f"{cell_id}: noisy flag contradicts the load")
        if "heavy_slot" not in s or s.get("overlap") != overlapped(s["heavy_slot"]):
            raise ValueError(f"{cell_id}: overlap flag missing or contradicts the pool")
        proof = ("unproven", "held_at_end")
        if s["load_before"]["at"] >= LEGACY_OVERLAP_BEFORE and not all(
            key in s["heavy_slot"] for key in proof
        ):
            raise ValueError(f"{cell_id}: overlap evidence without proof of the slot")
        current.append(s)
    return current


def aggregate(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Per cell: the median of the first five quiet, successful samples."""
    # A superseded sample is never used, so only the others must share one
    # build and one host, and each cell's one machine record (DE45q: samples
    # taken on another Python and SQLite of the same host stay in the file,
    # superseded). DE45g7: a cell added later may be measured after an OS
    # update of the host; its machine record is then recorded with the cell.
    in_use = [s for s in samples if "superseded" not in s]
    builds = {canonical(s["build"]) for s in in_use}
    if len(builds) > 1:
        raise ValueError("samples from more than one build")
    hosts = {canonical(s["machine"].get("host")) for s in in_use}
    if len(hosts) > 1:
        raise ValueError("samples from more than one machine (host)")
    file_machine = canonical(in_use[0]["machine"]) if in_use else None
    cells: dict[str, Any] = {}
    for cell in CELLS:
        everything = [s for s in samples if s["cell"] == cell["id"]]
        mine = _current(cell["id"], everything)
        machines = {canonical(s["machine"]) for s in mine}
        if len(machines) > 1:
            raise ValueError(f"{cell['id']}: samples from more than one machine")
        digest = cell_digest(cell["id"])
        ran = [s for s in mine if s["exit"] == 0]
        failed = [s for s in mine if s["exit"] != 0]
        quiet = [s for s in ran if not s["noisy"] and not s["overlap"]]
        used = quiet[:SAMPLES_PER_CELL]
        entry: dict[str, Any] = {
            "workload_digest": digest,
            "workload": cell["workload"],
            "backend": cell["backend"],
            "size": cell["size"],
            "samples": len(everything),
            "superseded": len(everything) - len(mine),
            "quiet": len(quiet),
            "noisy": sum(1 for s in ran if s["noisy"]),
            "overlapped": sum(1 for s in ran if s["overlap"]),
            "failed": len(failed),
        }
        if machines and machines != {file_machine}:
            entry["machine"] = mine[0]["machine"]
        if len(used) < SAMPLES_PER_CELL:
            entry["status"] = "pending-quiet"
            entry["baseline"] = None
        else:
            entry["status"] = "baseline"
            baseline: dict[str, Any] = {
                "p95_s": statistics.median(s["metrics"]["p95_s"] for s in used),
                "peak_rss_bytes": statistics.median(s["peak_rss_bytes"] for s in used),
            }
            for extra in WORKLOADS[cell["workload"]]["also"]:
                baseline[f"median_{extra}"] = statistics.median(
                    s["metrics"][extra] for s in used
                )
            entry["baseline"] = baseline
            entry["limits"] = {
                "p95_s": baseline["p95_s"] * MAX_RATIO,
                "peak_rss_bytes": baseline["peak_rss_bytes"] * MAX_RATIO,
            }
        cells[cell["id"]] = entry
    # The recorded build and machine are those of the samples in use, never
    # of a superseded sample (which may name another machine or build).
    first = in_use[0] if in_use else {}
    return {
        "schema": SCHEMA,
        "slice": "DE45a2",
        "build": first.get("build"),
        "machine": first.get("machine"),
        "statistic": (
            f"median of the first {SAMPLES_PER_CELL} quiet samples (successful, "
            f"1-minute load at most {NOISY_LOAD} before and after, no other "
            "heavy-slot command beside it; superseded samples not used) of p95 "
            f"latency and peak RSS; DE45g fails above {MAX_RATIO}x"
        ),
        "cells": cells,
        "pending": PENDING,
    }


def check(samples_path: Path, baselines_path: Path) -> list[str]:
    recorded = json.loads(baselines_path.read_text(encoding="utf-8"))
    problems = []
    for cell_id, cell in (recorded.get("cells") or {}).items():
        if cell_id in CELL_IDS and cell.get("workload_digest") != cell_digest(cell_id):
            problems.append(f"{cell_id}: workload digest differs from the driver's")
    try:
        expected = aggregate(load_samples(samples_path))
    except ValueError as error:
        return [*problems, f"samples refused: {error}"]
    for key in sorted(set(expected) | set(recorded)):
        if canonical(expected.get(key)) != canonical(recorded.get(key)):
            problems.append(f"{key} differs from the aggregate of the samples")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("sample")
    one.add_argument("--cell", required=True, choices=sorted(CELL_IDS))
    rec = sub.add_parser("measure")
    rec.add_argument("--cell", required=True, choices=sorted(CELL_IDS))
    rec.add_argument("--build", required=True)
    rec.add_argument("--samples", required=True, type=Path)
    rec.add_argument("--timeout", type=float, default=300.0)
    agg = sub.add_parser("aggregate")
    agg.add_argument("--samples", required=True, type=Path)
    agg.add_argument("--out", required=True, type=Path)
    chk = sub.add_parser("check")
    chk.add_argument("--samples", required=True, type=Path)
    chk.add_argument("--baselines", required=True, type=Path)
    sub.add_parser("cells")
    args = parser.parse_args(argv)
    if args.command == "sample":
        use_checkout_src(_src())
        print(canonical(run_sample(args.cell)))
        return 0
    if args.command == "measure":
        record = measure(args.cell, args.build, args.samples, args.timeout)
        summary = {
            k: record.get(k)
            for k in ("cell", "exit", "noisy", "overlap", "peak_rss_bytes")
        }
        summary["load_1m"] = [
            record["load_before"]["load_1m"],
            record["load_after"]["load_1m"],
        ]
        if "metrics" in record:
            summary["p95_s"] = record["metrics"]["p95_s"]
        print(canonical(summary))
        return 0 if record["exit"] == 0 else 1
    if args.command == "aggregate":
        result = aggregate(load_samples(args.samples))
        args.out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
        return 0
    if args.command == "check":
        problems = check(args.samples, args.baselines)
        for problem in problems:
            print(problem)
        print(
            "baselines: OK" if not problems else f"baselines: {len(problems)} problems"
        )
        return 1 if problems else 0
    for cell in CELLS:
        print(cell["id"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
