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
    assert config["reference_commit"] == m.current.PIN


SRC = m.ROOT / "src"


def _module(name: str) -> Path | None:
    target = SRC / name.replace(".", "/")
    for candidate in (target.with_suffix(".py"), target / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(path: Path) -> set[Path]:
    """The repository modules ``path`` imports, relative or absolute."""

    package = ".".join(path.relative_to(SRC).with_suffix("").parts)
    if path.name != "__init__.py":
        package = package.rsplit(".", 1)[0]
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                parts = parts[: len(parts) - (node.level - 1)]
                base = ".".join(parts + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            names = [base] + [f"{base}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        else:
            continue
        for name in names:
            if name.startswith("pipy_harness") and (module := _module(name)):
                found.add(module)
    return found


def test_the_closure_holds_every_module_the_jsonl_backend_imports():
    """Every repository module the JSONL modules reach, transitively and in
    either import spelling, is pinned (the ancestor packages' ``__init__``
    modules, which only importing by package path loads, are the product's
    facade and are not followed)."""

    reached: set[Path] = set()
    pending = [DURABLE / "jsonl.py", DURABLE / "jsonl_format.py"]
    while pending:
        module = pending.pop()
        if module not in reached:
            reached.add(module)
            pending.extend(_imports(module))
    names = {str(path.relative_to(m.ROOT)) for path in reached}
    assert "src/pipy_harness/native/agent/json_values.py" in names
    assert "src/pipy_harness/native/durable/codec.py" in names
    assert names == set(m.NATIVE_MODULES)
    assert names <= m.CLOSURE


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


@pytest.mark.parametrize(
    "edit",
    [
        # An open step that lost its directory and outcome.
        lambda capture: capture["cases"]["opens-through-node-adapter"].__setitem__(
            0, {"ops": []}
        ),
        # A missing case, in both views.
        lambda capture: [
            capture[view].pop("batch-markers-one-write")
            for view in ("cases", "onNative")
        ],
        # A missing run over a native directory.
        lambda capture: capture["onNative"]["batch-markers-one-write"].clear(),
        # A run over a native directory cut short.
        lambda capture: capture["onNative"]["batch-markers-one-write"]["9"].pop(),
        # A read whose value became a number.
        lambda capture: capture["cases"]["batch-markers-one-write"][5].__setitem__(
            "value", 5
        ),
    ],
)
def test_an_incomplete_capture_is_invalid(monkeypatch, tmp_path, edit):
    captured = m.o.load(m.EXPECTED)
    edit(captured)
    fake(monkeypatch, tmp_path, captured=captured)
    with pytest.raises(m.o.EvidenceError, match="Invalid storage-jsonl output"):
        m.run(tmp_path / "reference", tmp_path / "output")


def test_a_shape_the_checks_do_not_foresee_is_refused(monkeypatch, tmp_path):
    """The capture checks fail closed: an error raised inside them is the
    capture's refusal (exit 2), not an uncaught crash."""

    def unforeseen(*_):
        raise TypeError("unforeseen")

    monkeypatch.setattr(m, "_capture", unforeseen)
    fake(monkeypatch, tmp_path)
    assert cli(monkeypatch, tmp_path) == 2
    assert not (tmp_path / "output/result.json").exists()


@pytest.mark.parametrize("depth", [600, 100_000])
def test_nesting_too_deep_to_walk_is_invalid_output(depth):
    raw = b'{"pin": ' + b"[" * depth + b"]" * depth + b"}"
    with pytest.raises(m.o.EvidenceError, match="^Invalid storage-jsonl output$"):
        m.parse(raw, {}, {"cases": {}})


def test_any_failure_but_a_mismatch_exits_2(monkeypatch, tmp_path):
    """Exit 1 is reserved for a capture that differs; an unexpected error is
    invalid input, not a mismatch."""

    def broken():
        raise RuntimeError("unexpected")

    monkeypatch.setattr(m, "manifest", broken)
    assert cli(monkeypatch, tmp_path) == 2


def test_a_runtime_drift_is_invalid(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    monkeypatch.setitem(m.o.contract.RUNTIME, "node", "v0.0.0")
    with pytest.raises(m.o.EvidenceError, match="runtime pin drift"):
        m.run(tmp_path / "reference", tmp_path / "output")


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        # Valid JSON that is not the driver's object.
        b"null",
        b"[]",
        b'"capture"',
        b"17",
        # Nesting that decodes but is too deep to walk.
        b"[" * 100_000 + b"]" * 100_000,
        b'{"pin": ' + b"[" * 600 + b"]" * 600 + b"}",
        b'{"a": 1, "a": 2}',
        b"[NaN]",
        b'{"cases": {}}',
        b'{"pin": null, "node": null, "cases": null, "onNative": null}',
        b'{"pin": "145f6b3a1f9239e82e587ad60a17290227ae1b55", "node": "v26.13.0",'
        b' "cases": {"a": []}, "onNative": {"a": {}}}',
        b'{"pin": "145f6b3a1f9239e82e587ad60a17290227ae1b55", "node": "v26.13.0",'
        b' "cases": {"a": []}, "onNative": {}}',
    ],
)
def test_invalid_output_is_invalid(monkeypatch, tmp_path, raw):
    fake(monkeypatch, tmp_path, raw=raw)
    assert cli(monkeypatch, tmp_path) == 2
    assert not (tmp_path / "output/result.json").exists()


def cli(monkeypatch, tmp_path):
    """The script's exit status over the faked reference."""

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
    return m.main()


BATCH = "batch-markers-one-write"


def _step(index, **fields):
    """Replace fields of one step of an otherwise valid capture (``None``
    drops the field)."""

    def edit(capture):
        record = capture["cases"][BATCH][index]
        for name, value in fields.items():
            if value is None:
                record.pop(name)
            else:
                record[name] = value

    return edit


@pytest.mark.parametrize(
    "edit",
    [
        # Operation lists.
        _step(1, ops=17),
        _step(1, ops=[17]),
        # Commit outcomes.
        _step(1, outcome={"stored": 1}),
        _step(1, outcome={"stored": "1", "refused": False, "receipts": [[0, 1]]}),
        _step(1, outcome={"stored": 1, "refused": 0, "receipts": [[0, 1]]}),
        _step(1, outcome={"stored": 1, "refused": False, "receipts": [[0]]}),
        _step(1, outcome={"error": "Error", "receipts": []}),
        _step(1, outcome="ok"),
        _step(
            1,
            outcome={"stored": 1, "refused": False, "receipts": [[0, 1]], "seq": 1},
        ),
        _step(1, outcome={"error": "Error", "message": "m", "receipts": [[0, "1"]]}),
        _step(1, outcome={"error": 1, "message": "m", "receipts": []}),
        _step(1, outcome={"error": "Error", "message": 1, "receipts": []}),
        _step(
            1, outcome={"error": "Error", "message": "m", "receipts": [], "stored": 0}
        ),
        # Open outcomes and directories.
        _step(0, outcome={"error": "Error"}),
        _step(0, outcome="unopened"),
        _step(0, before=None),
        _step(0, before={"main.jsonl": 1}),
        # File contents.
        _step(6, files={"main.jsonl": 1}),
        _step(6, files={"main.jsonl": {"hex": 1}}),
        _step(6, files={"main.jsonl": {"hex": "00", "text": ""}}),
        _step(6, files=[]),
        # Reads.
        _step(5, value=5),
        _step(5, value=None, outcome={"error": "Error"}),
        # A field the step kind never writes.
        _step(3, value="1"),
        _step(1, value="1"),
        _step(6, value="1"),
        _step(5, value=None, outcome={"error": "Error", "message": "m"}, files={}),
        # A record that is not an object, in a run over a native directory.
        lambda capture: capture["onNative"][BATCH]["9"].__setitem__(0, []),
        # A run over a directory native never wrote.
        lambda capture: capture["onNative"][BATCH].__setitem__(
            "3", capture["onNative"][BATCH]["9"]
        ),
        # A foreign pin.
        lambda capture: capture.__setitem__("pin", "0" * 40),
        # A capture made on another Node than the one ``node --version`` named.
        lambda capture: capture.__setitem__("node", "v0.0.0"),
        # A field the driver never writes.
        lambda capture: capture.__setitem__("extra", None),
        # The cases out of the scripted order.
        lambda capture: capture.__setitem__(
            "cases", dict(reversed(list(capture["cases"].items())))
        ),
        # A case without its runs over native directories.
        lambda capture: capture["onNative"].pop(BATCH),
        # Runs over native directories that are not keyed by step.
        lambda capture: capture["onNative"].__setitem__(
            BATCH, list(capture["onNative"][BATCH])
        ),
        # A case that lost its last step.
        lambda capture: capture["cases"][BATCH].pop(),
        # A case whose steps are not a list.
        lambda capture: capture["cases"].__setitem__(BATCH, {}),
        # Cases or runs that are not keyed by case.
        lambda capture: capture.__setitem__("cases", list(capture["cases"])),
        lambda capture: capture.__setitem__("onNative", list(capture["onNative"])),
        # Runs for a case that was not scripted.
        lambda capture: capture["onNative"].__setitem__("unscripted", {}),
    ],
)
def test_an_invalid_record_in_a_valid_capture_is_invalid(monkeypatch, tmp_path, edit):
    """Each refusal reached through an otherwise complete capture, so a
    regressed check of that one field shows; the capture's own refusal, not
    a ``KeyError`` or ``TypeError`` the CLI would also report as invalid."""

    captured = m.o.load(m.EXPECTED)
    edit(captured)
    fake(monkeypatch, tmp_path, captured=captured)
    with pytest.raises(m.o.EvidenceError, match="^Invalid storage-jsonl output$"):
        m.run(tmp_path / "reference", tmp_path / "output")
    assert not (tmp_path / "output/result.json").exists()


def test_an_existing_output_entry_refuses(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    output = tmp_path / "output-link"
    output.symlink_to(tmp_path / "absent", target_is_directory=True)
    with pytest.raises(m.o.EvidenceError, match="Output entry already exists"):
        m.run(tmp_path / "reference", output)
    assert not (tmp_path / "absent").exists()
