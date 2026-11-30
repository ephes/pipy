"""Observations of Pi's exported storage case. Native copy refusal stays at DE27."""

import json
from pathlib import Path

import pytest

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
