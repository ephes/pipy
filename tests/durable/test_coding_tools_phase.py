"""DE33g: the ``coding-tools-v1`` phase script without a Pi reference.

``scripts/durable_coding_tools_comparison.py`` attests the Pi side of the
coding-tools capture over a verified reference; these tests pin its closed
manifest and its refusals with the child processes replaced.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts/durable_coding_tools_comparison.py"
)
spec = importlib.util.spec_from_file_location("coding_tools_phase_tests", SCRIPT)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_manifest_is_closed_and_current():
    config = m.manifest()
    assert set(config["closure"]) == m.CLOSURE
    assert set(config["sources"]) == m.SOURCES
    assert config["reference_commit"] == m.current.PIN


def test_the_closure_holds_every_coding_tools_module():
    """A new module of the package joins the comparison's closure."""
    package = m.ROOT / "src/pipy_harness/native/durable/coding_tools"
    modules = {str(path.relative_to(m.ROOT)) for path in package.glob("*.py")}
    assert modules <= m.CLOSURE


def test_a_changed_closure_file_refuses(monkeypatch):
    original = m.o.sha
    target = m.ROOT / "src/pipy_harness/native/durable/coding_tools/extension.py"

    def changed(path):
        if Path(path) == target:
            return "0" * 64
        return original(path)

    monkeypatch.setattr(m.o, "sha", changed)
    with pytest.raises(m.o.EvidenceError, match="Coding-tools closure drift"):
        m.manifest()


def test_an_unverified_reference_refuses(tmp_path):
    """What ``test_pi_current.py`` checks refuses before Node runs anything."""
    with pytest.raises(m.o.EvidenceError, match="Malformed reference layout"):
        m.run(tmp_path, tmp_path / "output")
    assert not (tmp_path / "output").exists()


def fake(monkeypatch, tmp_path, *, captured=None, raw=None):
    """A verified snapshot and child processes answering with the capture
    (or the given value)."""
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
        elif label == "coding-tools-cases":
            data = b"{}"
        else:
            assert label == "node-coding-tools"
            if raw is not None:
                data = raw
            else:
                value = m.o.load(m.EXPECTED) if captured is None else captured
                data = json.dumps(value).encode()
        (output / f"{label}.stdout").write_bytes(data)
        return data

    monkeypatch.setattr(m.o, "run", execute)
    return snapshot, seen


def test_the_capture_compares_equal(monkeypatch, tmp_path):
    _, seen = fake(monkeypatch, tmp_path)
    output = tmp_path / "output"
    assert m.run(tmp_path / "reference", output) == 0
    assert seen == ["node-version", "coding-tools-cases", "node-coding-tools"]
    result = json.loads((output / "result.json").read_text())
    assert result["equal"] and result["declarations_in_order"]
    assert result["pi_side_only"]


def test_a_changed_case_is_a_mismatch(monkeypatch, tmp_path):
    captured = m.o.load(m.EXPECTED)
    captured["cases"]["read-text"]["result"]["output"] = ["hello\n"]
    fake(monkeypatch, tmp_path, captured=captured)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1
    result = json.loads((tmp_path / "output/result.json").read_text())
    assert not result["equal"]


def test_a_changed_declaration_is_a_mismatch(monkeypatch, tmp_path):
    captured = m.o.load(m.EXPECTED)
    captured["extension"]["tools"][3]["outputLimits"] = None
    fake(monkeypatch, tmp_path, captured=captured)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1


def test_a_reordered_schema_key_is_a_mismatch(monkeypatch, tmp_path):
    """The declarations count byte for byte: the same schema with its keys
    in another order is a mismatch (review round 1)."""
    captured = m.o.load(m.EXPECTED)
    edit = captured["extension"]["tools"][2]
    assert edit["name"] == "edit"
    edits = edit["parameters"]["properties"]["edits"]
    edit["parameters"]["properties"]["edits"] = dict(reversed(list(edits.items())))
    assert m.same(captured, m.o.load(m.EXPECTED))
    fake(monkeypatch, tmp_path, captured=captured)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1
    result = json.loads((tmp_path / "output/result.json").read_text())
    assert not result["equal"] and not result["declarations_in_order"]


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
