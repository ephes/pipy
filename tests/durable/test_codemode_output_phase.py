"""DE37d: the ``codemode-output-v1`` phase script without a Pi reference.

``scripts/durable_codemode_output_comparison.py`` attests the Pi side of the
layout capture over a verified reference; these tests pin its closed
manifest and its refusals with the child processes replaced.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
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


def digest_of(text):
    return hashlib.sha256(text.encode()).hexdigest()


def inventories(tmp_path, source=None, dependency=None, **fields):
    """A reference folder: ``a.ts`` in the snapshot, the two inventories
    (both listing ``a.ts`` unless given) and a schema-2 receipt naming
    them, changed by ``fields``."""
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir(exist_ok=True)
    (snapshot / "a.ts").write_text("a")
    listed = {"a.ts": digest_of("a")}
    for name, value in [
        ("source-sha256.json", listed if source is None else source),
        ("dependency-sha256.json", listed if dependency is None else dependency),
    ]:
        (tmp_path / name).write_text(json.dumps(value))
    run = {
        "schema_version": 2,
        "source_inventory_sha256": m.o.sha(tmp_path / "source-sha256.json"),
        "dependency_inventory_sha256": m.o.sha(tmp_path / "dependency-sha256.json"),
        **fields,
    }
    (tmp_path / "run.json").write_text(json.dumps(run))


def test_an_unverified_reference_refuses(tmp_path):
    inventories(tmp_path, status="failed")
    with pytest.raises(m.o.EvidenceError):
        m.verified_snapshot(tmp_path, {})


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "reference-verified", "complete": False},
        {
            "status": "reference-verified",
            "complete": True,
            "required_cases": [],
            "cases": [],
        },
    ],
    ids=["incomplete", "no-cases"],
)
def test_an_incomplete_reference_refuses(tmp_path, fields):
    inventories(tmp_path, **fields)
    with pytest.raises(m.o.EvidenceError, match="Incomplete fresh reference"):
        m.verified_snapshot(tmp_path, {})


@pytest.fixture(name="attested")
def attested_fixture(monkeypatch):
    """The parents' attestation passes (recorded) and pins no source."""
    seen = []
    monkeypatch.setattr(
        m.o.acceptance, "attest_reference", lambda *args: seen.append(args[1])
    )
    parent = {"reference": {"source_sha256": {}}}
    monkeypatch.setattr(m.o, "manifest", lambda: parent)
    return seen


def test_both_attestations_run(tmp_path, attested):
    inventories(tmp_path)
    found = m.verified_snapshot(tmp_path, {"a.ts": digest_of("a")})
    assert found == tmp_path.resolve() / "snapshot"
    assert attested == [tmp_path.resolve()]
    with pytest.raises(m.o.EvidenceError, match="does not cover the pinned"):
        m.verified_snapshot(tmp_path, {"a.ts": "2" * 64})


def test_every_dependency_file_is_checked(tmp_path, attested):
    inventories(tmp_path, dependency={"a.ts": "0" * 64})
    with pytest.raises(m.o.EvidenceError, match="drift"):
        m.verified_snapshot(tmp_path, {})


def test_an_inventory_without_the_parents_pins_refuses(tmp_path, attested, monkeypatch):
    inventories(tmp_path)
    parent = {"reference": {"source_sha256": {"b.ts": "1" * 64}}}
    monkeypatch.setattr(m.o, "manifest", lambda: parent)
    with pytest.raises(m.o.EvidenceError, match="does not cover the pinned"):
        m.verified_snapshot(tmp_path, {})


def test_malformed_inventories_refuse_before_any_check(tmp_path, attested):
    """Each refuses before the parents' attestation reads it."""
    outside = tmp_path / "outside.ts"
    outside.write_text("a")
    (tmp_path / "snapshot").mkdir()
    (tmp_path / "snapshot/link.ts").symlink_to(outside)
    for source in [
        {},
        ["a.ts"],
        {"a.ts": 1},
        {"a.ts": "A" * 64},
        {"../outside.ts": digest_of("a")},
        {str(outside): digest_of("a")},
        {"link.ts": digest_of("a")},
        {"missing.ts": digest_of("a")},
    ]:
        inventories(tmp_path, dependency=source)
        with pytest.raises(m.o.EvidenceError, match="Malformed reference inventory"):
            m.verified_snapshot(tmp_path, {})
    assert attested == []


def test_a_malformed_layout_refuses(tmp_path, attested):
    inventories(tmp_path)
    (tmp_path / "real").mkdir()
    (tmp_path / "snapshot/a.ts").rename(tmp_path / "real/a.ts")
    (tmp_path / "snapshot").rmdir()
    (tmp_path / "snapshot").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(m.o.EvidenceError, match="Malformed reference layout"):
        m.verified_snapshot(tmp_path, {})
    (tmp_path / "snapshot").unlink()
    inventories(tmp_path)
    (tmp_path / "run.json").unlink()
    os.mkfifo(tmp_path / "run.json")
    with pytest.raises(m.o.EvidenceError, match="Malformed reference layout"):
        m.verified_snapshot(tmp_path, {})
    assert attested == []


@pytest.mark.parametrize(
    "raw",
    [
        b"[]",
        b'{"schema_version": 1}',
        b'{"schema_version": 2.0}',
        b"[" * 100_000 + b"]" * 100_000,
    ],
    ids=["array", "version-1", "version-float", "deep"],
)
def test_a_malformed_receipt_is_invalid2(tmp_path, monkeypatch, raw):
    (tmp_path / "reference").mkdir()
    inventories(tmp_path / "reference")
    (tmp_path / "reference/run.json").write_bytes(raw)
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
    assert not (tmp_path / "output").exists()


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
