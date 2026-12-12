"""DE38c2: the ``codemode-models-v1`` phase script without a Pi reference.

``scripts/durable_codemode_models_comparison.py`` attests the Pi side of the
codemode models capture over a verified reference; these tests pin its
closed manifest and its refusals with the child processes replaced.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "scripts/durable_codemode_models_comparison.py"
)
spec = importlib.util.spec_from_file_location("codemode_models_phase_tests", SCRIPT)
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
        if Path(path) == m.ROOT / "src/pipy_harness/native/durable/codemode_journal.py":
            return "0" * 64
        return original(path)

    monkeypatch.setattr(m.o, "sha", changed)
    with pytest.raises(m.o.EvidenceError, match="Codemode-models closure drift"):
        m.manifest()


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.pop("declared_differences"),
        lambda d: d["declared_differences"].append("x"),
        lambda d: d["declared_differences"][0].pop("owner"),
        lambda d: d["declared_differences"].append(dict(d["declared_differences"][0])),
    ],
    ids=["missing", "not-an-object", "no-owner", "duplicate"],
)
def test_a_malformed_difference_list_refuses(monkeypatch, edit):
    config = json.loads(m.MANIFEST.read_text())
    edit(config)
    monkeypatch.setattr(m.o, "load", lambda _path: config)
    with pytest.raises(m.o.EvidenceError):
        m.manifest()


def inventories(tmp_path, **fields):
    """A reference layout: a snapshot, both inventories listing one file
    and a schema-2 receipt with the pinned reference and runtime (what the
    round-0 check compared) and ``fields``."""
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "a.ts").write_text("a")
    listed = {"a.ts": m.o.sha(snapshot / "a.ts")}
    for name in ("source-sha256.json", "dependency-sha256.json"):
        (tmp_path / name).write_text(json.dumps(listed))
    run = {
        "schema_version": 2,
        "source_inventory_sha256": m.o.sha(tmp_path / "source-sha256.json"),
        "dependency_inventory_sha256": m.o.sha(tmp_path / "dependency-sha256.json"),
        "reference": m.o.manifest()["reference"],
        "runtime": m.o.contract.RUNTIME,
        **fields,
    }
    (tmp_path / "run.json").write_text(json.dumps(run))


@pytest.mark.parametrize(
    ("fields", "refusal"),
    [
        ({"status": "failed"}, "Verified pinned reference required|Incomplete"),
        ({"status": "reference-verified", "complete": False}, "Incomplete"),
        (
            {
                "status": "reference-verified",
                "complete": True,
                "required_cases": [],
                "cases": [],
            },
            "Incomplete",
        ),
    ],
    ids=["unverified", "incomplete", "no-cases"],
)
def test_an_unverified_or_incomplete_reference_refuses(tmp_path, fields, refusal):
    """The parent phases' attestation (as ``codemode-output-v1``): a
    receipt with the pinned identity but without a complete, fresh run of
    every required case refuses before Node runs anything (review rounds
    1 and 2)."""
    inventories(tmp_path, **fields)
    with pytest.raises(m.o.EvidenceError, match=refusal):
        m.verified_snapshot(tmp_path, {})


def test_a_failed_driver_copy_leaves_no_driver(monkeypatch, tmp_path):
    """Cleanup starts as soon as the exclusive create succeeds: a failed
    copy leaves no partial driver that would refuse the next run (review
    round 2)."""
    snapshot, seen = fake(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "DRIVER", tmp_path / "absent.mts")
    with pytest.raises(FileNotFoundError):
        m.run(tmp_path / "reference", tmp_path / "output")
    assert seen == ["node-version"]
    assert not (snapshot / m.COPY).exists() and not (snapshot / m.COPY).is_symlink()


def test_an_inventory_without_this_phases_sources_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(m.o.acceptance, "attest_reference", lambda *args: None)
    monkeypatch.setattr(m.o, "manifest", lambda: {"reference": {"source_sha256": {}}})
    inventories(tmp_path)
    assert m.verified_snapshot(tmp_path, {}) == tmp_path.resolve() / "snapshot"
    with pytest.raises(m.o.EvidenceError, match="does not cover the pinned"):
        m.verified_snapshot(tmp_path, {"packages/durable/test/x.ts": "1" * 64})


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
        else:
            assert label == "node-models"
            assert (snapshot / m.COPY).is_file()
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
    snapshot, seen = fake(monkeypatch, tmp_path)
    output = tmp_path / "output"
    assert m.run(tmp_path / "reference", output) == 0
    assert seen == ["node-version", "node-models"]
    result = json.loads((output / "result.json").read_text())
    assert result["equal"] and result["pi_side_only"]
    assert not (snapshot / m.COPY).exists()


@pytest.mark.parametrize(
    "path",
    [
        ("cases", "four-at-once", "requests", "maxInFlight"),
        ("cases", "catalog", "leaked"),
        ("cases", "hidden-classify", "spend", "pi.codemode.models.classify", "cost"),
        ("restart", "executors", "replacement"),
    ],
    ids=["fifth-start", "leaked-header", "double-charge", "restart"],
)
def test_a_changed_capture_is_a_mismatch(monkeypatch, tmp_path, path):
    captured = m.o.load(m.EXPECTED)
    target = captured
    for key in path[:-1]:
        target = target[key]
    changed = {"maxInFlight": 5, "leaked": True, "replacement": 2}
    target[path[-1]] = changed.get(path[-1], {"total": 0.0024})
    snapshot, _ = fake(monkeypatch, tmp_path, captured=captured)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1
    assert not json.loads((tmp_path / "output/result.json").read_text())["equal"]
    assert not (snapshot / m.COPY).exists()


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


@pytest.mark.parametrize("planted", ["file", "dangling-link"])
def test_an_existing_driver_entry_refuses_and_is_left_alone(
    monkeypatch, tmp_path, planted
):
    """The driver is created exclusively: another run's driver (or a
    link) is neither overwritten, followed nor removed (review round 1)."""
    snapshot, _ = fake(monkeypatch, tmp_path)
    entry = snapshot / m.COPY
    if planted == "file":
        entry.write_text("planted")
    else:
        entry.symlink_to(tmp_path / "absent")
    with pytest.raises(m.o.EvidenceError, match="Driver entry already exists"):
        m.run(tmp_path / "reference", tmp_path / "output")
    if planted == "file":
        assert entry.read_text() == "planted"
    else:
        assert entry.is_symlink() and not (tmp_path / "absent").exists()


def test_an_existing_output_entry_refuses(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    output = tmp_path / "output-link"
    output.symlink_to(tmp_path / "absent", target_is_directory=True)
    with pytest.raises(m.o.EvidenceError, match="Output entry already exists"):
        m.run(tmp_path / "reference", output)
    assert not (tmp_path / "absent").exists()
