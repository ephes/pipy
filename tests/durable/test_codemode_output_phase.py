"""DE37d: the ``codemode-output-v1`` phase script without a Pi reference.

``scripts/durable_codemode_output_comparison.py`` attests the Pi side of the
layout capture over a verified reference; these tests pin its closed
manifest and its refusals with the child processes replaced.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "scripts/durable_codemode_output_comparison.py"
)
spec = importlib.util.spec_from_file_location("codemode_output_phase_tests", SCRIPT)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_manifest_is_closed_and_current():
    config = m.manifest()
    assert set(config["closure"]) == m.CLOSURE
    assert set(config["sources"]) == m.SOURCES
    assert config["reference_commit"] == m.o.PIN


def test_a_changed_closure_file_refuses(monkeypatch):
    original = m.o.sha

    def changed(path):
        if Path(path) == m.ROOT / "src/pipy_harness/native/durable/codemode_output.py":
            return "0" * 64
        return original(path)

    monkeypatch.setattr(m.o, "sha", changed)
    with pytest.raises(m.o.EvidenceError, match="Codemode-output closure drift"):
        m.manifest()


def test_an_unverified_reference_refuses(tmp_path):
    (tmp_path / "run.json").write_text(json.dumps({"status": "failed"}))
    with pytest.raises(m.o.EvidenceError):
        m.verified_snapshot(tmp_path, {})


def receipt(tmp_path, **fields):
    """A verified, complete receipt of the parent's reference, changed by
    ``fields``."""
    run = {
        "schema_version": 2,
        "status": "reference-verified",
        "complete": True,
        "required_cases": list(m.o.contract.CASES),
        "cases": [{"id": case, "equal": True} for case in m.o.contract.CASES],
        "reference": m.o.manifest()["reference"],
        "runtime": m.o.contract.RUNTIME,
        **fields,
    }
    (tmp_path / "run.json").write_text(json.dumps(run))


@pytest.mark.parametrize(
    "fields",
    [{"complete": False}, {"required_cases": [], "cases": []}],
    ids=["incomplete", "no-cases"],
)
def test_an_incomplete_reference_refuses(tmp_path, fields):
    receipt(tmp_path, **fields)
    with pytest.raises(m.o.EvidenceError, match="Incomplete fresh reference"):
        m.verified_snapshot(tmp_path, {})


def test_the_parents_attestation_runs_first(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(
        m.o.acceptance, "attest_reference", lambda *args: seen.append(args[1])
    )
    (tmp_path / "source-sha256.json").write_text(json.dumps({"a.ts": "1" * 64}))
    assert m.verified_snapshot(tmp_path, {"a.ts": "1" * 64}) == tmp_path / "snapshot"
    assert seen == [tmp_path.resolve()]
    with pytest.raises(m.o.EvidenceError, match="does not cover the pinned"):
        m.verified_snapshot(tmp_path, {"a.ts": "2" * 64})


def fake(monkeypatch, tmp_path, *, captured=None, raw=None):
    """A verified snapshot and child processes answering with the capture
    (or the given value)."""
    snapshot = tmp_path / "reference/snapshot"
    snapshot.mkdir(parents=True)
    monkeypatch.setattr(m, "verified_snapshot", lambda *_: snapshot)
    monkeypatch.setattr(m.o, "verify_sources", lambda *_: None)
    seen = []
    node = m.o.contract.RUNTIME["node"]

    def execute(command, cwd, output, label, env, timeout):
        seen.append(label)
        if label == "node-version":
            data = (node + "\n").encode()
        elif label == "output-cases":
            data = b"[]"
        else:
            assert label == "node-output"
            if raw is not None:
                data = raw
            else:
                value = (
                    m.parse(m.EXPECTED.read_bytes()) if captured is None else captured
                )
                data = json.dumps(value).encode()
        (output / f"{label}.stdout").write_bytes(data)
        return data

    monkeypatch.setattr(m.o, "run", execute)
    return seen


def test_the_capture_compares_equal(monkeypatch, tmp_path):
    seen = fake(monkeypatch, tmp_path)
    output = tmp_path / "output"
    assert m.run(tmp_path / "reference", output) == 0
    assert seen == ["node-version", "output-cases", "node-output"]
    assert json.loads((output / "result.json").read_text())["equal"]


def test_a_changed_layout_is_a_mismatch(monkeypatch, tmp_path):
    captured = m.parse(m.EXPECTED.read_bytes())
    captured["results"]["native"]["layout"]["content"][0]["text"] = "Script done\n"
    fake(monkeypatch, tmp_path, captured=captured)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1
    assert not json.loads((tmp_path / "output/result.json").read_text())["equal"]


def test_a_half_pair_is_accepted_only_in_the_cut_boundary_case():
    captured = m.parse(m.EXPECTED.read_bytes())
    texts = [
        block["text"]
        for block in captured["results"]["native"][m.HALF_PAIR_CASE]["content"]
        if block["type"] == "text"
    ]
    assert any(m._SURROGATE.search(text) for text in texts)
    elsewhere = json.loads(json.dumps(captured))
    elsewhere["results"]["native"]["layout"]["content"][0]["text"] += "\ud800"
    with pytest.raises(m.o.EvidenceError, match="lone surrogate"):
        m.parse(json.dumps(elsewhere).encode())
    elsewhere = json.loads(json.dumps(captured))
    case = elsewhere["results"]["native"][m.HALF_PAIR_CASE]
    case["content"].append(
        {"type": "image", "data": "", "mimeType": "image/png", "text": "\ud800"}
    )
    with pytest.raises(m.o.EvidenceError, match="lone surrogate"):
        m.parse(json.dumps(elsewhere).encode())
    elsewhere = json.loads(json.dumps(captured))
    elsewhere["reference"]["node"] += "\ud800"
    with pytest.raises(m.o.EvidenceError, match="lone surrogate"):
        m.parse(json.dumps(elsewhere).encode())


def test_a_runtime_drift_is_invalid(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    monkeypatch.setitem(m.o.contract.RUNTIME, "node", "v0.0.0")
    with pytest.raises(m.o.EvidenceError, match="runtime pin drift"):
        m.run(tmp_path / "reference", tmp_path / "output")


@pytest.mark.parametrize("raw", [b"not json", b'{"a": 1, "a": 2}', b"[NaN]"])
def test_invalid_output_is_invalid2(monkeypatch, tmp_path, raw):
    fake(monkeypatch, tmp_path, raw=raw)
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


def test_an_existing_output_entry_refuses(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    output = tmp_path / "output-link"
    output.symlink_to(tmp_path / "absent", target_is_directory=True)
    with pytest.raises(m.o.EvidenceError, match="Output entry already exists"):
        m.run(tmp_path / "reference", output)
    assert not (tmp_path / "absent").exists()
