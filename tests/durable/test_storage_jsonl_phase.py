"""DE40e: the ``storage-jsonl-v1`` phase script without a Pi reference.

``scripts/durable_storage_jsonl_comparison.py`` attests the Pi side of the
JSONL storage capture over a verified reference; these tests pin its closed
manifest and its refusals with the child processes replaced (the negative
controls of the work order: an edited capture is a mismatch, a drifted
runtime, an unverified reference or invalid Pi output is invalid).
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts/durable_storage_jsonl_comparison.py"
)
spec = importlib.util.spec_from_file_location("storage_jsonl_phase_tests", SCRIPT)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

DURABLE = m.ROOT / "src/pipy_harness/native/durable"


def test_manifest_is_closed_and_current():
    config = m.manifest()
    assert set(config["closure"]) == m.CLOSURE
    assert set(config["sources"]) == m.SOURCES
    assert config["reference_commit"] == m.o.PIN


def _imports(module: str) -> set[str]:
    """The durable modules ``module`` imports relatively (paths under the
    package)."""

    found = set()
    package = Path(module).parent
    for node in ast.walk(ast.parse((DURABLE / module).read_text())):
        if not isinstance(node, ast.ImportFrom) or node.level == 0:
            continue
        directory = package
        for _ in range(node.level - 1):
            directory = directory.parent
        names = [node.module] if node.module else [a.name for a in node.names]
        for name in names:
            target = directory / name.replace(".", "/")
            for candidate in (target.with_suffix(".py"), target / "__init__.py"):
                if (DURABLE / candidate).is_file():
                    found.add(str(candidate))
                    break
    return found


def test_the_closure_holds_every_module_the_jsonl_backend_imports():
    """Every durable module the JSONL modules reach, transitively, is pinned."""

    reached: set[str] = set()
    pending = ["jsonl.py", "jsonl_format.py"]
    while pending:
        module = pending.pop()
        if module not in reached:
            reached.add(module)
            pending.extend(_imports(module))
    assert {"codec.py", "delta_ops.py", "memory.py"} <= reached
    closure = {
        path.removeprefix("src/pipy_harness/native/durable/") for path in m.CLOSURE
    }
    assert reached <= closure


def test_a_changed_closure_file_refuses(monkeypatch):
    original = m.o.sha
    target = DURABLE / "jsonl.py"

    def changed(path):
        if Path(path) == target:
            return "0" * 64
        return original(path)

    monkeypatch.setattr(m.o, "sha", changed)
    with pytest.raises(m.o.EvidenceError, match="Storage-jsonl closure drift"):
        m.manifest()


def test_an_unverified_reference_refuses(tmp_path):
    (tmp_path / "run.json").write_text(json.dumps({"status": "failed"}))
    with pytest.raises(m.o.EvidenceError, match="Verified pinned reference"):
        m.verified_snapshot(tmp_path)


def fake(monkeypatch, tmp_path, *, captured=None, raw=None):
    """A verified snapshot and child processes answering with the capture
    (or the given value)."""
    snapshot = tmp_path / "reference/snapshot"
    snapshot.mkdir(parents=True)
    monkeypatch.setattr(m, "verified_snapshot", lambda _: snapshot)
    monkeypatch.setattr(m.o, "verify_sources", lambda *_: None)
    seen = []
    node = m.o.contract.RUNTIME["node"]

    def execute(command, cwd, output, label, env, timeout):
        seen.append((label, timeout))
        if label == "node-version":
            data = (node + "\n").encode()
        else:
            assert label == "node-storage-jsonl"
            assert command[-2:] == [str(output / "cases.json"), str(m.NATIVE)]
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
    assert seen == [("node-version", 120), ("node-storage-jsonl", m.TIMEOUT)]
    result = json.loads((output / "result.json").read_text())
    assert result["equal"] and result["pi_side_only"]
    cases = json.loads((output / "cases.json").read_text())
    assert list(cases) == list(m.o.load(m.EXPECTED)["cases"])


def test_an_edited_marker_byte_is_a_mismatch(monkeypatch, tmp_path):
    captured = m.o.load(m.EXPECTED)
    files = captured["cases"]["publishes-before-reclaiming"][6]["files"]
    files["main.jsonl"] = files["main.jsonl"].replace('"seq":2', '"seq":3', 1)
    fake(monkeypatch, tmp_path, captured=captured)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1
    result = json.loads((tmp_path / "output/result.json").read_text())
    assert not result["equal"]


def test_an_edited_operation_order_is_a_mismatch(monkeypatch, tmp_path):
    captured = m.o.load(m.EXPECTED)
    captured["cases"]["flush-order-fsync"][3]["ops"].reverse()
    fake(monkeypatch, tmp_path, captured=captured)
    assert m.run(tmp_path / "reference", tmp_path / "output") == 1


def test_a_runtime_drift_is_invalid(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    monkeypatch.setitem(m.o.contract.RUNTIME, "node", "v0.0.0")
    with pytest.raises(m.o.EvidenceError, match="runtime pin drift"):
        m.run(tmp_path / "reference", tmp_path / "output")


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b'{"a": 1, "a": 2}',
        b"[NaN]",
        b'{"cases": {}}',
        b'{"pin": null, "node": null, "cases": null, "onNative": null}',
        b'{"pin": "f9a26365568127461c47a07a37dcb42c140a3ac5", "node": "v26.13.0",'
        b' "cases": {"a": [1]}, "onNative": {"a": {}}}',
        b'{"pin": "f9a26365568127461c47a07a37dcb42c140a3ac5", "node": "v26.13.0",'
        b' "cases": {"a": []}, "onNative": {"a": {"x": [{}]}}}',
        b'{"pin": "f9a26365568127461c47a07a37dcb42c140a3ac5", "node": "v26.13.0",'
        b' "cases": {"a": []}, "onNative": {}}',
    ],
)
def test_invalid_output_is_invalid(monkeypatch, tmp_path, raw):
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
