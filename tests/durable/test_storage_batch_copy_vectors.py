"""Pi's exported storage batch-copy case, and native's replay of it (DE27a)."""

import json
from pathlib import Path
from typing import Any

import pytest
from storage_contract_cases import Reopening

from pipy_harness.native.durable.jsonl import open_jsonl_storage
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import StorageWrite

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/storage-batch-copy-v1.expected.json"
)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_ordered_receipts_copy_and_historical_source(backend):
    trace = json.loads(FIXTURE.read_text())
    assert (
        trace["case"]
        == "resolves a batched copy against the state the earlier batches left"
    )
    setup, copied, refused = trace[backend]["commits"]
    assert setup == {"stored": 1, "receipts": [{"index": 0, "seq": 1}]}
    assert copied == {
        "stored": 3,
        "receipts": [
            {"index": 0, "seq": 2},
            {"index": 1, "seq": 3},
            {"index": 2, "seq": 4},
        ],
    }
    assert trace[backend]["documents"] == [
        {"id": 4, "at": "current", "value": {"count": 2}},
        {"id": 3, "at": copied["receipts"][0]["seq"], "value": {"count": 1}},
        {"id": 3, "at": "current", "value": {"count": 2}},
    ]
    assert refused == {
        "stored": 0,
        "receipts": [],
        "refused": (
            "Document copy 6 was rejected"
            if backend == "memory"
            else "Document copy 6 source is changed in the copy batch"
        ),
    }


def _replay(storage: Any) -> dict[str, Any]:
    """The pinned case's calls, recorded as the driver records Pi's."""

    commits: list[dict[str, Any]] = []
    documents: list[dict[str, Any]] = []

    def commit(*batches: list[dict[str, Any]]) -> list[int]:
        receipts: list[dict[str, int]] = []
        result = storage.commit(
            tuple(tuple(StorageWrite(w) for w in batch) for batch in batches),
            lambda index, seq: receipts.append({"index": index, "seq": seq}),
        )
        observed: dict[str, Any] = {"receipts": receipts, "stored": result.stored}
        if result.refused is not None:
            observed["refused"] = str(result.refused)
        commits.append(observed)
        return [receipt["seq"] for receipt in receipts]

    def document(id: int, at: Any) -> None:
        found = storage.document(id, at)
        documents.append(
            {"id": id, "at": at, "value": found.to_tree()["value"]}
            if found is not None
            else {"id": id, "at": at}
        )

    def record(id: int, conversation: int) -> dict[str, Any]:
        scope = {"kind": "conversation", "conversationId": conversation}
        return {
            "id": id,
            "kind": "batch.copy",
            "scope": scope,
            "history": "rewindable",
            "fork": "asOf",
        }

    def copy(id: int, conversation: int, source: int) -> dict[str, Any]:
        return {
            "type": "document.copy",
            "record": record(id, conversation),
            "source": {"id": source, "at": "current"},
        }

    def delta(id: int, count: int) -> dict[str, Any]:
        content = {"kind": "delta", "version": 1, "ops": [["s", ["count"], count]]}
        return {"type": "document.change", "id": id, "content": content}

    try:
        commit([{"type": "conversation", "value": {"id": 1}}])
        child, source, copy_id = (storage.mint_id() for _ in range(3))
        create = {
            "type": "document.create",
            "record": record(source, 1),
            "content": {"kind": "base", "version": 1, "value": {"count": 1}},
        }
        seqs = commit(
            [create],
            [delta(source, 2)],
            [
                {"type": "conversation", "value": {"id": child}},
                copy(copy_id, child, source),
            ],
        )
        document(copy_id, "current")
        document(source, seqs[0])
        later, later_copy = storage.mint_id(), storage.mint_id()
        commit(
            [
                {"type": "conversation", "value": {"id": later}},
                copy(later_copy, later, source),
                delta(source, 3),
            ]
        )
        assert storage.conversation(later) is None
        document(source, "current")
        return {"commits": commits, "documents": documents}
    finally:
        storage.close()


@pytest.mark.parametrize("backend", ["memory", "sqlite", "jsonl", "jsonl-reopen"])
def test_native_replays_the_pinned_trace(backend, tmp_path):
    """SQLite follows its Pi trace. Memory and both JSONL variants follow Pi Memory.

    One declared difference: Pi SQLite refuses a copy whose source the batch
    changes with that check's own message; native SQLite, like Pi Memory, with
    ``Document copy <id> was rejected`` (the check is its cause).
    """
    expected = json.loads(FIXTURE.read_text())[
        "sqlite" if backend == "sqlite" else "memory"
    ]
    if backend == "sqlite":
        refusal = expected["commits"][2]
        assert (
            refusal["refused"] == "Document copy 6 source is changed in the copy batch"
        )
        refusal["refused"] = "Document copy 6 was rejected"
    path = str(tmp_path / "store")
    if backend == "jsonl-reopen":
        storage: Any = Reopening(path, open_jsonl_storage, "create")
    elif backend == "jsonl":
        storage = open_jsonl_storage(path, mode="create")
    elif backend == "sqlite":
        storage = open_sqlite_storage(path, mode="create")
    else:
        storage = MemoryStorage()
    assert _replay(storage) == expected
