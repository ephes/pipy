"""DE34e: the ``tool-search-v1`` phase script without a Pi reference.

``scripts/durable_tool_search_comparison.py`` attests the Pi side of the two
tool-search captures over a verified reference; these tests pin its closed
manifest and its refusals with the child processes replaced.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts/durable_tool_search_comparison.py"
)
spec = importlib.util.spec_from_file_location("tool_search_phase_tests", SCRIPT)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_manifest_is_closed_and_current():
    config = m.manifest()
    assert set(config["closure"]) == m.CLOSURE
    assert set(config["sources"]) == m.SOURCES
    assert config["reference_commit"] == m.current.PIN


def test_a_changed_closure_file_refuses(monkeypatch):
    original = m.o.sha

    def changed(path):
        if Path(path) == m.ROOT / "src/pipy_harness/native/durable/search.py":
            return "0" * 64
        return original(path)

    monkeypatch.setattr(m.o, "sha", changed)
    with pytest.raises(m.o.EvidenceError, match="Tool-search closure drift"):
        m.manifest()


def test_an_unverified_reference_refuses(tmp_path):
    """What ``test_pi_current.py`` checks refuses before Node runs anything."""
    with pytest.raises(m.o.EvidenceError, match="Malformed reference layout"):
        m.run(tmp_path, tmp_path / "output")
    assert not (tmp_path / "output").exists()


def fake(monkeypatch, tmp_path, *, rank=None, scenarios=None, raw=None):
    """A verified snapshot and child processes answering with the captures
    (or the given values)."""
    snapshot = tmp_path / "reference/snapshot"
    snapshot.mkdir(parents=True)

    def verified(parent, reference, sources):
        assert parent is m.o and reference == tmp_path / "reference"
        assert sources == m.manifest()["sources"]
        return snapshot

    monkeypatch.setattr(m.current, "verified_snapshot", verified)
    monkeypatch.setattr(m.o, "verify_sources", lambda *_: None)
    seen = []
    node = m.o.contract.RUNTIME["node"]

    def execute(command, cwd, output, label, env, timeout):
        seen.append(label)
        if label == "node-version":
            data = (node + "\n").encode()
        elif label == "search-cases":
            data = b"{}"
        elif label == "node-rank":
            data = json.dumps(m.o.load(m.RANK) if rank is None else rank).encode()
        else:
            assert label == "node-scenarios"
            assert (snapshot / m.COPY).is_file()
            if raw is not None:
                data = raw
            else:
                value = m.o.load(m.SCENARIOS) if scenarios is None else scenarios
                data = json.dumps(value).encode()
        (output / f"{label}.stdout").write_bytes(data)
        return data

    monkeypatch.setattr(m.o, "run", execute)
    return snapshot, seen


def test_the_captures_compare_equal(monkeypatch, tmp_path):
    snapshot, seen = fake(monkeypatch, tmp_path)
    output = tmp_path / "output"
    assert m.run(tmp_path / "reference", output) == 0
    assert seen == ["node-version", "search-cases", "node-rank", "node-scenarios"]
    result = json.loads((output / "result.json").read_text())
    assert result["equal"] and result["rank_equal"] and result["scenarios_equal"]
    assert not (snapshot / m.COPY).exists()


def test_a_changed_scenario_is_a_mismatch(monkeypatch, tmp_path):
    scenarios = m.o.load(m.SCENARIOS)
    scenarios["no-match"]["results"][0]["text"] = "Loaded 0 tools."
    snapshot, _ = fake(monkeypatch, tmp_path, scenarios=scenarios)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1
    result = json.loads((tmp_path / "output/result.json").read_text())
    assert result["rank_equal"] and not result["scenarios_equal"]
    assert not (snapshot / m.COPY).exists()


def test_a_changed_ranking_is_a_mismatch(monkeypatch, tmp_path):
    rank = m.o.load(m.RANK)
    rank["rank"][0]["names"] = list(reversed(rank["rank"][0]["names"])) + ["x"]
    fake(monkeypatch, tmp_path, rank=rank)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1


def test_a_runtime_drift_is_invalid(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    monkeypatch.setitem(m.o.contract.RUNTIME, "node", "v0.0.0")
    with pytest.raises(m.o.EvidenceError, match="runtime pin drift"):
        m.run(tmp_path / "reference", tmp_path / "output")


@pytest.mark.parametrize("raw", [b"not json", b'{"a": 1, "a": 2}', b"[NaN]"])
def test_invalid_output_is_invalid2_and_leaves_no_driver(monkeypatch, tmp_path, raw):
    snapshot, _ = fake(monkeypatch, tmp_path, raw=raw)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(SCRIPT),
            "--reference",
            str(tmp_path / "reference"),
            "--output",
            str(tmp_path / "output"),
        ],
    )
    assert m.main() == 2
    assert not (tmp_path / "output/result.json").exists()
    assert not (snapshot / m.COPY).exists()


def test_an_existing_output_entry_refuses(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    output = tmp_path / "output-link"
    output.symlink_to(tmp_path / "absent", target_is_directory=True)
    with pytest.raises(m.o.EvidenceError, match="Output entry already exists"):
        m.run(tmp_path / "reference", output)
    assert not (tmp_path / "absent").exists()
