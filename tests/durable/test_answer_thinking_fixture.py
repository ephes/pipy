"""Both stored answers must carry the thinking level received by the provider."""

import importlib
from pathlib import Path

import pytest


@pytest.mark.parametrize("missing", [0, 1], ids=["streamed", "polled"])
def test_missing_stored_level_fails_comparison(monkeypatch, missing):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    runner = importlib.import_module("durable_model_cases")
    observed = [
        {
            "answers": [
                {"text": text, "requested": "high", "stored": "high"}
                for text in ("streamed", "polled")
            ],
            "deferredFetches": 2,
        }
    ]
    assert runner.matches_fixture("answer-thinking", observed)
    del observed[0]["answers"][missing]["stored"]
    assert not runner.matches_fixture("answer-thinking", observed)
