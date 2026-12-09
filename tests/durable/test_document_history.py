# ruff: noqa: E402
"""DE27a: document history at a point and ``document.copy`` in Storage.

Ported from Pi durable 1.5.0 ``testing/storage-conformance.ts`` (the cases are
named in each docstring) over Memory, SQLite and JSONL, including both file stores
reopened after every commit. SQLite also has physical reclamation and SIGKILL cuts.
"""

from __future__ import annotations

import copy
import os
import random
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

pytest.register_assert_rewrite("storage_contract_cases")
import storage_contract_cases as contract
from storage_contract_cases import ALL, _batches, _commit_batches, root
from test_memory_storage import address, commit, entry, task

from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.sqlite_schema import StorageCorruption
from pipy_harness.native.durable.storage import (
    CommitResult,
    DocumentQuery,
    StorageRequestError,
)

backend = contract.backend

CONVERSATION = {"kind": "conversation", "conversationId": 1}
HISTORICAL = "does not retain historical content"


def rewindable(id: int, kind: str = "notes", conversation: int = 1, **extra: Any):
    return {
        "id": id,
        "kind": kind,
        "scope": {"kind": "conversation", "conversationId": conversation},
        "history": "rewindable",
        "fork": "asOf",
        **extra,
    }


def create(record: dict[str, Any], value: Any, version: Any = 1) -> dict[str, Any]:
    return {
        "type": "document.create",
        "record": record,
        "content": {"kind": "base", "version": version, "value": value},
    }


def delta(id: int, ops: Any, version: Any = 1) -> dict[str, Any]:
    return {
        "type": "document.change",
        "id": id,
        "content": {"kind": "delta", "version": version, "ops": ops},
    }


def base(id: int, value: Any, version: Any = 1) -> dict[str, Any]:
    return {
        "type": "document.change",
        "id": id,
        "content": {"kind": "base", "version": version, "value": value},
    }


def retire(id: int) -> dict[str, Any]:
    return {"type": "document.retire", "id": id}


def copy_of(record: dict[str, Any], source: int, at: Any) -> dict[str, Any]:
    return {
        "type": "document.copy",
        "record": record,
        "source": {"id": source, "at": at},
    }


def conversation(id: int) -> dict[str, Any]:
    return {"type": "conversation", "value": {"id": id}}


def read(store: Any, id: int, at: Any = "current") -> dict[str, Any] | None:
    found = store.document(id, at)
    return None if found is None else found.to_tree()


def value(store: Any, id: int, at: Any = "current") -> Any:
    found = read(store, id, at)
    return None if found is None else found["value"]


def scan(store: Any, at: Any, scope: Any = None, **extra: Any) -> list[int]:
    query = DocumentQuery({"scope": scope or CONVERSATION, "at": at, **extra})
    return [record.id for record in store.scan_documents(query, 10).items]


def refused(store: Any, *writes: Any) -> Exception:
    result, seqs = _commit_batches(store, _batches(list(writes)))
    assert result.stored == 0 and seqs == [] and result.refused is not None
    return result.refused


@ALL
def test_rewindable_documents_read_at_a_point_and_keep_half_open_incarnations(
    backend,
):
    """Pi: "reconstructs rewindable documents and preserves half-open incarnations"."""

    store = root(backend)
    first = store.mint_id()
    initial = {"items": ["a"], "nested": {"count": 1}}
    created = commit(store, create(rewindable(first), initial))
    appended = ["b"]
    ops = [["p", ["items"], 1, 0, appended], ["s", ["nested", "count"], 2]]
    changed = commit(store, delta(first, ops))
    initial["items"].append("caller mutation")
    appended.append("caller mutation")

    at_creation = read(store, first, created)
    assert at_creation is not None
    assert at_creation["version"] == 1 and at_creation["deltasSinceBase"] == 0
    assert at_creation["value"] == {"items": ["a"], "nested": {"count": 1}}
    at_change = store.document(first, changed)
    assert at_change is not None
    tree = at_change.to_tree()
    assert tree["value"] == {"items": ["a", "b"], "nested": {"count": 2}}
    assert tree["deltasSinceBase"] == 1
    tree["value"]["items"].append("read mutation")
    assert at_change.to_tree()["value"]["items"] == ["a", "b"]
    assert value(store, first) == {"items": ["a", "b"], "nested": {"count": 2}}

    checkpoint = commit(
        store, base(first, {"items": ["checkpoint"], "nested": {"count": 3}}, 2)
    )
    replacement = {"items": ["replacement"], "nested": {"count": 4}}
    replaced = commit(store, delta(first, [["r", replacement]], 2))
    old = read(store, first, changed)
    assert old is not None and old["version"] == 1
    assert old["value"] == {"items": ["a", "b"], "nested": {"count": 2}}
    at_checkpoint = read(store, first, checkpoint)
    assert at_checkpoint is not None
    assert at_checkpoint["version"] == 2 and at_checkpoint["deltasSinceBase"] == 0
    assert at_checkpoint["value"] == {"items": ["checkpoint"], "nested": {"count": 3}}
    at_replacement = read(store, first, replaced)
    assert at_replacement is not None
    assert at_replacement["value"] == replacement
    assert at_replacement["deltasSinceBase"] == 1
    current = read(store, first)
    assert current is not None and current["deltasSinceBase"] == 1

    second = store.mint_id()
    retired = commit(
        store,
        create(rewindable(second), {"items": ["new"]}),
        retire(first),
        delta(first, [["s", ["retiring"], True]], 2),
    )
    notes = address("notes", CONVERSATION)
    found = store.find_document(notes, changed)
    assert found is not None and found.id == first
    found = store.find_document(notes, retired)
    assert found is not None and found.id == second
    assert found.to_tree()["createdAt"] == retired
    assert scan(store, changed) == [first]
    assert scan(store, retired) == [second]
    assert scan(store, retired, kind="other") == []
    assert store.document(first, retired) is None
    assert value(store, second) == {"items": ["new"]}
    # History stays addressable after the retirement; the record says so.
    historical = read(store, first, replaced)
    assert historical is not None and historical["value"] == replacement
    assert historical["record"]["retiredAt"] == retired
    # A point before the creation has nothing; an unknown ID too.
    assert store.document(second, changed) is None
    assert store.find_document(address("absent", CONVERSATION), changed) is None
    assert store.document(9_999, changed) is None


@ALL
def test_long_tails_read_back_across_root_replacement_deltas(backend):
    """Pi: "streams long document tails across root replacement deltas"."""

    store = root(backend)
    id = store.mint_id()
    initial = {
        "revision": 0,
        "rows": [{"value": n, "stable": f"row-{n}"} for n in range(512)],
    }
    created = commit(store, create(rewindable(id, "long-tail"), initial))
    before = copy.deepcopy(initial)
    before_at = created
    for revision in range(1, 25):
        index = (revision * 17) % 512
        before["rows"][index]["value"] = -revision
        before["revision"] = revision
        before_at = commit(
            store,
            delta(
                id,
                [
                    ["s", ["rows", index, "value"], -revision],
                    ["s", ["revision"], revision],
                ],
            ),
        )
    replacement = {
        "revision": 100,
        "rows": [{"value": 10_000 + n, "stable": f"new-{n}"} for n in range(512)],
    }
    snapshot = copy.deepcopy(replacement)
    replaced = commit(store, delta(id, [["r", replacement]]))
    replacement["rows"][0]["value"] = -999
    current = copy.deepcopy(snapshot)
    for revision in range(101, 125):
        index = (revision * 19) % 512
        current["rows"][index]["value"] = -revision
        current["revision"] = revision
        commit(
            store,
            delta(
                id,
                [
                    ["s", ["rows", index, "value"], -revision],
                    ["s", ["revision"], revision],
                ],
            ),
        )
    assert value(store, id, created) == initial
    assert value(store, id, before_at) == before
    assert value(store, id, replaced) == snapshot
    assert value(store, id) == current


@ALL
@pytest.mark.parametrize("kind", ["session", "task", "latest"])
def test_current_only_documents_refuse_historical_content(backend, kind):
    """Pi: "uses bases for version transitions and rejects historical reads of
    current-only documents" and the last check of "indexes logical addresses"."""

    store = root(backend)
    id = store.mint_id()
    owner = store.mint_id()
    if kind == "session":
        record = {"id": id, "kind": "settings", "scope": {"kind": "session"}}
    elif kind == "task":
        commit(store, task(owner))
        record = {
            "id": id,
            "kind": "settings",
            "scope": {"kind": "task", "taskId": owner},
        }
    else:
        record = {**rewindable(id, "settings"), "history": "latest", "fork": "current"}
    created = commit(store, create(record, {"count": 1}))
    commit(store, delta(id, [["s", ["count"], 2]]))
    migrated = commit(store, base(id, {"count": 3}, 2))
    found = read(store, id)
    assert found is not None and found["version"] == 2
    assert found["value"] == {"count": 3}
    for at in (created, migrated):
        with pytest.raises(StorageRequestError, match=HISTORICAL):
            store.document(id, at)
    # The record stays addressable at a point; only its content is current-only.
    where = record["scope"]
    record_at = store.find_document(address("settings", where), created)
    assert record_at is not None and record_at.id == id
    assert scan(store, created, where) == [id]
    with pytest.raises(StorageRequestError, match="matching base version"):
        commit(store, delta(id, [["s", ["count"], 4]], 1))
    assert value(store, id) == {"count": 3}
    retired = commit(store, retire(id))
    assert store.document(id) is None
    with pytest.raises(StorageRequestError, match=HISTORICAL):
        store.document(id, retired - 1)
    assert store.find_document(address("settings", where), retired) is None
    assert store.find_document(address("settings", where), migrated) is not None


@ALL
def test_copies_are_independent_bases_and_ambiguous_sources_are_refused(backend):
    """Pi: "copies stored document bases independently and rejects ambiguous
    sources", with the native refusals of an unreadable source and a historical
    point on a current-only source."""

    store = root(backend)
    child, second_child = store.mint_id(), store.mint_id()
    commit(store, conversation(child), conversation(second_child))
    source = store.mint_id()
    created = commit(
        store,
        create(
            rewindable(source, "copy.source"),
            {"count": 1, "rows": [{"value": "base"}]},
            2,
        ),
    )
    commit(
        store,
        delta(
            source,
            [["s", ["count"], 2], ["p", ["rows"], 1, 0, [{"value": "current"}]]],
            2,
        ),
    )
    historical, current, retired = (store.mint_id() for _ in range(3))
    commit(
        store,
        copy_of(rewindable(historical, "copy.source", child), source, created),
        copy_of(rewindable(current, "copy.source", second_child), source, "current"),
        copy_of(rewindable(retired, "copy.source"), source, "current"),
        retire(retired),
    )
    copied = read(store, historical)
    assert copied is not None and copied["version"] == 2
    assert copied["value"] == {"count": 1, "rows": [{"value": "base"}]}
    assert copied["deltasSinceBase"] == 0
    assert copied["record"]["scope"] == {
        "kind": "conversation",
        "conversationId": child,
    }
    both = {"count": 2, "rows": [{"value": "base"}, {"value": "current"}]}
    found = read(store, current)
    assert found is not None and found["version"] == 2 and found["value"] == both
    assert store.document(retired) is None

    commit(store, base(source, {"count": 99, "rows": []}, 2), retire(source))
    assert value(store, current) == both

    latest_source, latest_copy = store.mint_id(), store.mint_id()
    latest = {**rewindable(latest_source, "copy.latest"), "history": "latest"}
    latest["fork"] = "current"
    commit(store, create(latest, {"retained": "copy"}, 4))
    target = {
        **latest,
        "id": latest_copy,
        "scope": {"kind": "conversation", "conversationId": child},
    }
    commit(store, copy_of(target, latest_source, "current"))
    commit(
        store,
        base(latest_source, {"retained": "source-only"}, 4),
        retire(latest_source),
    )
    found = read(store, latest_copy)
    assert found is not None and found["version"] == 4
    assert found["value"] == {"retained": "copy"}

    def unchanged() -> None:
        assert value(store, current) == both

    for writes in (
        # Rejected without effect: the copy and the source's retirement.
        [
            copy_of(rewindable(9_001, "copy.source", child), current, "current"),
            retire(current),
        ],
        # A change of the source in the same batch, in either order.
        [
            delta(current, [["s", ["count"], 3]], 2),
            copy_of(rewindable(9_001, "copy.source", child), current, "current"),
        ],
        # A record whose kind, history, fork or key differs from the source's.
        [copy_of(rewindable(9_001, "copy.mismatch", child), current, "current")],
        [
            copy_of(
                {**rewindable(9_001, "copy.source", child), "fork": "current"},
                current,
                "current",
            )
        ],
        [
            copy_of(
                {**rewindable(9_001, "copy.source", child), "key": ""},
                current,
                "current",
            )
        ],
        # Only conversation documents copy.
        [
            copy_of(
                {"id": 9_001, "kind": "copy.source", "scope": {"kind": "session"}},
                current,
                "current",
            )
        ],
        # An unknown, a retired and a not yet created source.
        [copy_of(rewindable(9_001, "copy.source", child), 9_999, "current")],
        [copy_of(rewindable(9_001, "copy.source", child), source, "current")],
        [copy_of(rewindable(9_001, "copy.source", child), current, created)],
    ):
        error = refused(store, conversation(9_002), *writes)
        assert "Document copy 9001 was rejected" == str(error)
        assert store.document(9_001) is None and store.conversation(9_002) is None
        unchanged()

    error = refused(
        store,
        copy_of({**target, "id": 9_001}, latest_copy, created),
    )
    assert isinstance(error.__cause__, StorageRequestError)
    assert HISTORICAL in str(error.__cause__)
    # A copy's ID is claimed like a creation's.
    error = refused(
        store, copy_of(rewindable(current, "copy.source", child), current, "current")
    )
    assert "already" in str(error) or "rejected" in str(error)
    unchanged()
    # The copies stay independent: changing one leaves the other and the source.
    commit(store, delta(historical, [["s", ["count"], 7]], 2))
    assert value(store, historical)["count"] == 7 and value(store, current) == both


@ALL
def test_a_copy_reads_the_state_the_earlier_batches_of_its_call_left(backend):
    """Pi: "checks a batch against the batches before it in the call: a copy reads
    their state" and its refused copy whose source the batch changes."""

    store = root(backend)
    source, child, copy_id = store.mint_id(), store.mint_id(), store.mint_id()
    result, seqs = _commit_batches(
        store,
        _batches(
            [create(rewindable(source, "batch"), {"count": 1})],
            [delta(source, [["s", ["count"], 2]])],
            [
                conversation(child),
                copy_of(rewindable(copy_id, "batch", child), source, "current"),
            ],
        ),
    )
    assert result == CommitResult(3) and len(seqs) == 3
    assert value(store, copy_id) == {"count": 2}
    assert value(store, source, seqs[0]) == {"count": 1}

    later, later_copy = store.mint_id(), store.mint_id()
    first = store.mint_id()
    result, seqs = _commit_batches(
        store,
        _batches(
            [entry(first)],
            [
                conversation(later),
                copy_of(rewindable(later_copy, "batch", later), source, "current"),
                delta(source, [["s", ["count"], 3]]),
            ],
        ),
    )
    assert result.stored == 1 and len(seqs) == 1
    assert str(result.refused) == f"Document copy {later_copy} was rejected"
    assert store.entry(first) is not None
    assert store.conversation(later) is None and store.document(later_copy) is None
    assert value(store, source) == {"count": 2}


def _apply(current: dict[str, Any], ops: list[Any]) -> dict[str, Any]:
    result = copy.deepcopy(current)
    for op in ops:
        if op[0] == "r":
            result = copy.deepcopy(op[1])
        elif op[0] == "s":
            result[op[1][0]] = op[2]
        else:
            result.pop(op[1][0], None)
    return result


@ALL
def test_every_commit_point_reads_the_value_tracked_at_that_commit(backend):
    """As-of/base/delta equivalence at every commit (native, seeded)."""

    store = root(backend)
    id = store.mint_id()
    rng = random.Random(27)
    tracked: dict[str, Any] = {"n": 0}
    version, count = 1, 0
    points = {
        commit(store, create(rewindable(id, "equivalence"), tracked)): (
            copy.deepcopy(tracked),
            version,
            count,
        )
    }
    for step in range(80):
        roll = rng.random()
        if roll < 0.15:
            version += rng.random() < 0.5
            tracked = {"base": step, "n": rng.randrange(100)}
            seq = commit(store, base(id, tracked, version))
            count = 0
        else:
            if roll < 0.2:
                ops: list[Any] = [["r", {"replaced": step}]]
            else:
                key = rng.choice("abcdn")
                ops = (
                    [["d", [key]]]
                    if key in tracked and rng.random() < 0.3
                    else [["s", [key], [step, {"k": key}]]]
                )
            tracked = _apply(tracked, ops)
            seq = commit(store, delta(id, ops, version))
            count += 1
        points[seq] = (copy.deepcopy(tracked), version, count)
    # A commit that does not touch the document reads the earlier state.
    other = commit(store, entry(store.mint_id()))
    points[other] = points[other - 1]
    for seq, (expected, at_version, deltas) in points.items():
        found = read(store, id, seq)
        assert found is not None, seq
        assert (found["value"], found["version"], found["deltasSinceBase"]) == (
            expected,
            at_version,
            deltas,
        ), seq
    final = read(store, id)
    assert final is not None and final["value"] == tracked


@ALL
def test_history_survives_bases_and_retirement_while_current_only_reclaims(backend):
    """Bases bound replay and never remove addressable history (Pi spec §3.5)."""

    store = root(backend)
    kept, latest = store.mint_id(), store.mint_id()
    latest_record = {
        **rewindable(latest, "latest"),
        "history": "latest",
        "fork": "initial",
    }
    first = commit(
        store,
        create(rewindable(kept, "kept"), {"v": 1}),
        create(latest_record, {"v": 1}),
    )
    commit(store, delta(kept, [["s", ["v"], 2]]), delta(latest, [["s", ["v"], 2]]))
    third = commit(store, base(kept, {"v": 3}), base(latest, {"v": 3}))
    commit(store, delta(kept, [["s", ["v"], 4]]), delta(latest, [["s", ["v"], 4]]))
    end = commit(store, retire(kept), retire(latest))
    assert [value(store, kept, seq)["v"] for seq in range(first, end)] == [1, 2, 3, 4]
    assert store.document(kept, end) is None
    if backend.name in ("memory", "jsonl", "jsonl-reopen"):
        history = backend.state(store).history
        assert kept in history and latest not in history
    else:
        rows = backend._connection(store).execute(
            "SELECT document_id, seq, kind FROM document_revisions ORDER BY 1, 2"
        )
        assert [row for row in rows if row[0] in (kept, latest)] == [
            (kept, first, "base"),
            (kept, first + 1, "delta"),
            (kept, third, "base"),
            (kept, third + 1, "delta"),
        ]


_CHILD = """
import os, signal, sys, threading
sys.path.insert(0, sys.argv[1])
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import StorageWrite, commit_writes
store = open_sqlite_storage(sys.argv[2], mode="open")
def stop(connection):
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay in the hook until the kernel delivers the signal.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")
setattr(sqlite, "_" + sys.argv[3] + "_commit", stop)
record = {"id": 41, "kind": "cut", "history": "rewindable", "fork": "asOf",
          "scope": {"kind": "conversation", "conversationId": 40}}
commit_writes(store, (
    StorageWrite({"type": "conversation", "value": {"id": 40}}),
    StorageWrite({"type": "document.copy", "record": record,
                  "source": {"id": 3, "at": "current"}}),
))
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_around_a_copy_commit_keeps_it_atomic(tmp_path, cut):
    path = str(tmp_path / "history.sqlite")
    store = open_sqlite_storage(path, mode="create")
    commit(store, conversation(1))
    assert store.mint_id() == 2 and store.mint_id() == 3
    created = commit(store, create(rewindable(3, "cut"), {"n": 1}))
    changed = commit(store, delta(3, [["s", ["n"], 2]]))
    store.close()
    tests = Path(__file__).resolve().parent
    result = subprocess.run(
        [sys.executable, "-I", "-c", _CHILD, str(tests.parents[1] / "src"), path, cut],
        timeout=30,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    store = open_sqlite_storage(path, mode="open")
    try:
        assert value(store, 3, created) == {"n": 1}
        assert value(store, 3, changed) == {"n": 2}
        if cut == "before":
            assert store.conversation(40) is None and store.document(41) is None
            commit(
                store,
                conversation(40),
                copy_of(rewindable(41, "cut", 40), 3, "current"),
            )
        else:
            assert store.conversation(40) is not None
        copied = read(store, 41)
        assert copied is not None and copied["value"] == {"n": 2}
        assert copied["deltasSinceBase"] == 0
        commit(store, delta(41, [["s", ["n"], 5]]))
        assert value(store, 3) == {"n": 2} and value(store, 41) == {"n": 5}
    finally:
        store.close()


@pytest.mark.parametrize("damage", ["revision", "database"])
def test_a_damaged_copy_source_raises_instead_of_refusing(tmp_path, damage):
    """SQLite: damage or a failed read in a copy's source is not a refusal."""

    path = str(tmp_path / "damaged.sqlite")
    store = open_sqlite_storage(path, mode="create")
    try:
        commit(store, conversation(1))
        source = store.mint_id()
        commit(store, create(rewindable(source, "damaged"), {"n": 1}))
        connection = store._database.connection()
        if damage == "revision":
            connection.execute(
                "UPDATE document_revisions SET content = ? WHERE document_id = ?",
                (b"not json", source),
            )
            expected: type[BaseException] = StorageCorruption
        else:
            connection.execute("ALTER TABLE document_revisions RENAME TO moved")
            expected = sqlite3.DatabaseError
        target = rewindable(9_001, "damaged")
        with pytest.raises(expected) as raised:
            _commit_batches(
                store,
                _batches([conversation(9_002), copy_of(target, source, "current")]),
            )
        assert "was rejected" not in str(raised.value)
        if damage == "revision":
            # The damage keeps its own cause, as outside a copy.
            assert raised.value.__cause__ is not None
        if damage == "revision":
            assert store.conversation(9_002) is None
    finally:
        store.close()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM conversations").fetchone() == (1,)
