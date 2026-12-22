"""``scripts/durable_repin.py``: the pins of a changed file follow it."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "durable_repin", ROOT / "scripts/durable_repin.py"
)
assert spec and spec.loader
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

FROZEN = "0" * 64


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n")


@pytest.fixture
def tree(tmp_path):
    """A file two chained manifests and the inventory pin."""
    fixtures = tmp_path / "tests/fixtures/durable"
    fixtures.mkdir(parents=True)
    (tmp_path / "src").mkdir()
    for name in ("b", "a"):
        (tmp_path / f"src/{name}.py").write_text(name)
    pins = {f"src/{n}.py": sha(tmp_path / f"src/{n}.py") for n in ("b", "a")}
    parent, child = fixtures / "p.manifest.json", fixtures / "c.manifest.json"
    (fixtures / "coverage.json").write_text("{}")
    write(
        parent,
        {
            "closure": pins,
            "reference_sources": {"src/a.py": FROZEN},
            "adapters": {"src/a.py": {"sha256": pins["src/a.py"]}},
            "coverage": {
                "path": "coverage.json",
                "sha256": sha(fixtures / "coverage.json"),
            },
        },
    )
    write(
        child,
        {"parents": {"p": sha(parent)}, "closure": {"src/a.py": pins["src/a.py"]}},
    )
    row = {"path": "src/a.py", "source_sha256": FROZEN}
    write(
        fixtures / "tool-details-abi-inventory.json",
        {"original": [row], "files": [{**row, "current_sha256": pins["src/a.py"]}]},
    )
    return tmp_path, parent, child


def test_an_unchanged_tree_is_not_stale(tree):
    root, *_ = tree
    assert tool.repin(root, {}) == {}


def test_a_changed_file_moves_its_pins_and_the_parent_chain_only(tree):
    root, parent, child = tree
    (root / "src/a.py").write_text("changed")
    (root / "src/new.py").write_text("new")
    stale = tool.repin(root, {parent: {"src/a.py", "src/new.py"}})
    assert set(stale) == {
        parent,
        child,
        root / "tests/fixtures/durable/tool-details-abi-inventory.json",
    }
    for path, data in stale.items():
        path.write_bytes(data)
    changed = sha(root / "src/a.py")
    pinned = json.loads(parent.read_text())
    # The declared key set: a new file joins, a file no longer declared goes.
    assert pinned["closure"] == {
        "src/a.py": changed,
        "src/new.py": sha(root / "src/new.py"),
    }
    assert pinned["reference_sources"] == {"src/a.py": FROZEN}
    assert pinned["adapters"]["src/a.py"]["sha256"] == changed
    assert json.loads(child.read_text())["parents"] == {"p": sha(parent)}
    inventory = json.loads(
        (root / "tests/fixtures/durable/tool-details-abi-inventory.json").read_text()
    )
    assert inventory["files"][0]["current_sha256"] == changed
    assert inventory["original"][0]["source_sha256"] == FROZEN
    assert tool.repin(root, {parent: {"src/a.py", "src/new.py"}}) == {}


def test_the_coverage_file_is_pinned(tree):
    root, parent, _child = tree
    coverage = root / "tests/fixtures/durable/coverage.json"
    coverage.write_text('{"a": 1}')
    pinned = json.loads(tool.repin(root, {})[parent])
    assert pinned["coverage"]["sha256"] == sha(coverage)


def test_a_parent_pin_of_unknown_bytes_is_refused(tree):
    """Left by a partial re-pin or a merge: nothing says what it names."""
    root, _parent, child = tree
    value = json.loads(child.read_text())
    write(child, {**value, "parents": {"p": FROZEN}})
    with pytest.raises(ValueError, match="c.manifest.json: parent 'p'"):
        tool.repin(root, {})


def test_every_closure_test_is_a_declaration():
    declared = {path.name for path in tool.declared_closures()}
    assert {
        "codemode-journal-v1.manifest.json",
        "codemode-replay-v1.manifest.json",
    } <= declared
