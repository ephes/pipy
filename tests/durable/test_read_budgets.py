# ruff: noqa: E402
"""DE27f: historical-read and long-tail read budgets.

Ports the read cases of Pi durable 1.5.0 ``src/testing/storage-benchmark.ts``
(pin ``f9a26365``) as budgets over Memory and SQLite: "document replay tail
(0/16/128/1024)", "ancient historical read before newer base", "recent
historical read after newer base", "fork-depth history scan (100)" and
"fork-depth head lookup", plus a native long-tail context read. Each case
checks its value and stays under a generous wall bound, so a loaded machine
passes; the incremental context read is pinned by the rows it scans.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest

pytest.register_assert_rewrite("storage_contract_cases")
import storage_contract_cases as contract
from storage_contract_cases import _batches, _commit_batches, root
from test_document_history import base, create, delta, rewindable
from test_memory_storage import commit

from pipy_harness.native.durable.context import read_context
from pipy_harness.native.durable.context_retention import read_range
from pipy_harness.native.durable.storage import EntryQuery

backend = contract.backend
BOTH = pytest.mark.parametrize("backend", ["memory", "sqlite"], indirect=True)

REPLAY_TAILS = (0, 16, 128, 1_024)
# A SQLite delta write replays the tail since its base, so seeding 1,024
# single-delta commits takes seconds per hundred; SQLite reads 512 (the
# write-side tail cost is an open DE27f point, not a read budget).
SQLITE_REPLAY_TAILS = (0, 16, 128, 512)
HISTORY_SEGMENT_LENGTH = 128
FORK_DEPTH = 8
ENTRIES_PER_FORK = 32
# Seconds per read: orders of magnitude above a quiet run (well under 0.1 s).
BUDGET_S = 5.0


def deltas(store: Any, id: int, values: range) -> list[int]:
    """One delta commit per value, in one ``commit`` call (one seq each)."""
    if not values:
        return []
    batches = _batches(*([delta(id, [["s", ["count"], value]])] for value in values))
    result, seqs = _commit_batches(store, batches)
    assert result.refused is None and len(seqs) == len(values)
    return seqs


def timed(read: Callable[[], Any]) -> Any:
    started = time.monotonic()
    result = read()
    elapsed = time.monotonic() - started
    assert elapsed < BUDGET_S, f"read took {elapsed:.2f}s"
    return result


def count(store: Any, id: int, at: Any = "current") -> Any:
    found = timed(lambda: store.document(id, at))
    assert found is not None
    return found.to_tree()["value"]["count"]


@BOTH
def test_document_replay_tails_stay_within_budget(backend: Any) -> None:
    """Pi "document replay tail (0/16/128/1024)": a current read replays the
    deltas since the base."""
    store = root(backend)
    ids = {}
    tails = SQLITE_REPLAY_TAILS if backend.name == "sqlite" else REPLAY_TAILS
    for tail in tails:
        ids[tail] = id = store.mint_id()
        commit(store, create(rewindable(id, f"replay-{tail}"), {"count": 0}))
        deltas(store, id, range(1, tail + 1))
    for tail in tails:
        assert count(store, ids[tail]) == tail
        assert store.document(ids[tail], "current").to_tree()["deltasSinceBase"] == tail


@BOTH
def test_historical_reads_before_and_after_a_newer_base_stay_within_budget(
    backend: Any,
) -> None:
    """Pi "ancient historical read before newer base" and "recent historical
    read after newer base"."""
    store = root(backend)
    id = store.mint_id()
    commit(store, create(rewindable(id, "history"), {"count": 0}))
    ancient = deltas(store, id, range(1, HISTORY_SEGMENT_LENGTH + 1))[-1]
    commit(store, base(id, {"count": HISTORY_SEGMENT_LENGTH}))
    segment = range(HISTORY_SEGMENT_LENGTH + 1, 2 * HISTORY_SEGMENT_LENGTH + 1)
    recent = deltas(store, id, segment)[-1]
    assert count(store, id, ancient) == HISTORY_SEGMENT_LENGTH
    assert count(store, id, recent) == 2 * HISTORY_SEGMENT_LENGTH
    # Every point of both segments reads back, still within the budget.
    started = time.monotonic()
    for at in range(ancient - HISTORY_SEGMENT_LENGTH + 1, recent + 1, 7):
        store.document(id, at)
    assert time.monotonic() - started < 6 * BUDGET_S


@BOTH
def test_fork_depth_scans_and_head_lookups_stay_within_budget(backend: Any) -> None:
    """Pi "fork-depth history scan (100)" and "fork-depth head lookup"."""
    store = root(backend)
    head = store.mint_id()
    commit(
        store,
        {
            "type": "entry",
            "value": {"id": head, "conversationId": 1, "kind": "reset", "head": head},
        },
    )
    parent, at, deepest = 1, head, 1
    for depth in range(FORK_DEPTH):
        cid = store.mint_id()
        commit(
            store,
            {
                "type": "conversation",
                "value": {"id": cid, "parent": {"conversationId": parent, "at": at}},
            },
        )
        ids = [store.mint_id() for _ in range(ENTRIES_PER_FORK)]
        commit(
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
                for index, id in enumerate(ids)
            ),
        )
        parent, at, deepest = cid, ids[-1], cid
    page = timed(
        lambda: store.scan_entries(EntryQuery({"conversationId": deepest}), 100)
    )
    assert len(page.items) == 100
    found = timed(lambda: store.find_latest_head_marker(deepest))
    assert found is not None and found.id == head


@BOTH
def test_a_long_tail_context_reads_once_and_then_incrementally(backend: Any) -> None:
    """Native: a 2,000-entry conversation is read whole once; each later read
    scans only the entries committed since, and every view equals a whole
    read."""
    store = root(backend)
    rows = [0]
    scan = store.scan_entries

    def counting(query: Any, limit: int, cursor: Any = None) -> Any:
        page = scan(query, limit, cursor)
        if limit > 1:
            rows[0] += len(page.items)
        return page

    store.scan_entries = counting
    for start in range(0, 2_000, 100):
        commit(
            store,
            *(
                {
                    "type": "entry",
                    "value": {
                        "id": store.mint_id(),
                        "conversationId": 1,
                        "kind": "note",
                    },
                }
                for _ in range(start, start + 100)
            ),
        )
    view, kept = timed(lambda: read_range(store, 1, None, None))
    assert rows[0] == 2_000 and len(view.entries) == 2_000
    for step in range(1, 11):
        commit(
            store,
            {
                "type": "entry",
                "value": {"id": store.mint_id(), "conversationId": 1, "kind": "note"},
            },
        )
        before, previous = rows[0], kept
        view, kept = timed(lambda: read_range(store, 1, None, previous))
        assert rows[0] - before == 1
        assert len(view.entries) == 2_000 + step
    assert view == read_context(store, 1)
