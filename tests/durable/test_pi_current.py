"""``scripts/durable_pi_current.py``: the second verified Pi reference.

Small stand-in checkouts and folders replace Pi, git, npm and the network;
what is checked is every refusal of the ``reference`` command and of
``verified_snapshot``, which the phases of the current pin read through.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m = _load("pi_current_tests", "durable_pi_current.py")
o = _load("pi_current_tests_parent", "durable_pi_comparison.py")
SOURCE = "packages/durable/src/a.ts"
LOCK = {
    "packages": {
        "": {"name": "pi"},
        "node_modules/dep": {"version": "1.0.0", "integrity": "sha512-x"},
    }
}

LOCK_TEXT = json.dumps(LOCK)


def digest_of(text):
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture(autouse=True)
def _lockfile(monkeypatch):
    pinned = {"package-lock.json": digest_of(LOCK_TEXT)}
    monkeypatch.setattr(m, "LOCKFILE", pinned)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def archived(snapshot, *, version=m.VERSION):
    """What the pinned archive holds, as far as the script reads it."""
    write(snapshot / SOURCE, "a")
    write(snapshot / "package-lock.json", LOCK_TEXT)
    for path, name in m.PACKAGES.items():
        write(snapshot / path, json.dumps({"name": name, "version": version}))


def installed(snapshot):
    """What the locked installation adds."""
    record = {"node_modules/dep": LOCK["packages"]["node_modules/dep"]}
    lock = snapshot / "node_modules/.package-lock.json"
    write(lock, json.dumps({"packages": record}))
    package = json.dumps({"name": "dep", "version": "1.0.0"})
    write(snapshot / "node_modules/dep/package.json", package)


class Commands:
    """``o.run`` with git, npm and tar replaced; ``answers`` changes one."""

    def __init__(self, **answers):
        self.answers = {
            "ref": m.PIN,
            "tree": m.TREE,
            "node-version": o.contract.RUNTIME["node"],
            "npm-version": o.contract.RUNTIME["npm"],
            "archive": "archive",
            **answers,
        }
        self.seen = []
        self.on_install = lambda snapshot: None
        self.version = m.VERSION

    def __call__(self, command, cwd, output, label, env, timeout):
        self.seen.append((label, command))
        if label == "extract":
            archived(cwd, version=self.version)
        if label == "npm-ci":
            installed(cwd)
            self.on_install(cwd)
        return self.answers.get(label, "").encode()


@pytest.fixture(name="made")
def made_fixture(tmp_path, monkeypatch):
    """A reference folder the command wrote over the stand-ins."""
    checkout = tmp_path / "pi"
    (checkout / ".git").mkdir(parents=True)
    monkeypatch.setattr(o, "run", Commands())
    m.reference(o, checkout, tmp_path / "reference")
    return tmp_path / "reference"


def receipt(folder, **fields):
    value = json.loads((folder / "run.json").read_text())
    value.update(fields)
    (folder / "run.json").write_text(json.dumps(value))


def inventory(folder, name, value):
    """The inventory ``name`` replaced, its digest in the receipt too."""
    (folder / name).write_text(json.dumps(value))
    receipt(folder, **{m.INVENTORIES[name]: o.sha(folder / name)})


# The reference command -----------------------------------------------------------


def test_the_command_writes_what_a_phase_accepts(made):
    snapshot = m.verified_snapshot(o, made, {SOURCE: digest_of("a")})
    assert snapshot == made.resolve() / "snapshot"
    sources = json.loads((made / "source-sha256.json").read_text())
    assert set(sources) == {SOURCE, "package-lock.json", *m.PACKAGES}
    dependencies = json.loads((made / "dependency-sha256.json").read_text())
    assert all(path.startswith("node_modules/") for path in dependencies)
    assert set(json.loads((made / "run.json").read_text())) == m.RECEIPT


def test_the_installation_runs_no_script(tmp_path, monkeypatch):
    (tmp_path / "pi/.git").mkdir(parents=True)
    commands = Commands()
    monkeypatch.setattr(o, "run", commands)
    m.reference(o, tmp_path / "pi", tmp_path / "reference")
    seen = dict(commands.seen)
    assert seen["npm-ci"][:3] == ["npm", "ci", "--ignore-scripts"]
    assert seen["archive"][-1] == m.PIN


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({"ref": "0" * 40}, "Git reference identity drift"),
        ({"tree": "0" * 40}, "Git reference identity drift"),
        ({"node-version": "v0.0.0"}, "Runtime version drift: node"),
        ({"npm-version": "0.0.0"}, "Runtime version drift: npm"),
    ],
)
def test_another_identity_refuses(tmp_path, monkeypatch, answers, message):
    (tmp_path / "pi/.git").mkdir(parents=True)
    commands = Commands(**answers)
    monkeypatch.setattr(o, "run", commands)
    with pytest.raises(o.EvidenceError, match=message):
        m.reference(o, tmp_path / "pi", tmp_path / "reference")
    assert "npm-ci" not in dict(commands.seen)
    assert not (tmp_path / "reference/run.json").exists()


def test_another_package_version_refuses(tmp_path, monkeypatch):
    (tmp_path / "pi/.git").mkdir(parents=True)
    commands = Commands()
    commands.version = "1.5.0"
    monkeypatch.setattr(o, "run", commands)
    with pytest.raises(o.EvidenceError, match="package metadata drift"):
        m.reference(o, tmp_path / "pi", tmp_path / "reference")


def test_an_installation_that_rewrites_a_source_refuses(tmp_path, monkeypatch):
    (tmp_path / "pi/.git").mkdir(parents=True)
    commands = Commands()
    commands.on_install = lambda snapshot: write(snapshot / SOURCE, "changed")
    monkeypatch.setattr(o, "run", commands)
    with pytest.raises(o.EvidenceError, match="drift"):
        m.reference(o, tmp_path / "pi", tmp_path / "reference")
    assert not (tmp_path / "reference/run.json").exists()


def test_another_lockfile_refuses(tmp_path, monkeypatch, made):
    monkeypatch.setattr(m, "LOCKFILE", {"package-lock.json": "0" * 64})
    with pytest.raises(o.EvidenceError, match="does not cover the pinned"):
        m.verified_snapshot(o, made, {})
    commands = Commands()
    monkeypatch.setattr(o, "run", commands)
    with pytest.raises(o.EvidenceError, match="drift"):
        m.reference(o, tmp_path / "pi", tmp_path / "again")
    assert "npm-ci" not in dict(commands.seen)


def test_the_folder_is_new_and_outside_the_checkout(tmp_path, monkeypatch):
    checkout = tmp_path / "pi"
    checkout.mkdir()
    with pytest.raises(o.EvidenceError, match="checkout root"):
        m.reference(o, checkout, tmp_path / "reference")
    (checkout / ".git").mkdir()
    with pytest.raises(o.EvidenceError, match="outside upstream"):
        m.reference(o, checkout, checkout / "reference")
    (tmp_path / "reference").mkdir()
    with pytest.raises(FileExistsError):
        m.reference(o, checkout, tmp_path / "reference")


# What a phase accepts --------------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "reference-verified"},
        {"schema_version": 2},
        {"schema_version": True},
        {"reference": {**m.REFERENCE, "commit": "0" * 40}},
        {"runtime": {**o.contract.RUNTIME, "node": "v0.0.0"}},
        {"unknown": 1},
    ],
    ids=["status", "schema", "schema-bool", "commit", "runtime", "field"],
)
def test_another_receipt_refuses(made, fields):
    receipt(made, **fields)
    with pytest.raises(o.EvidenceError, match="Verified current reference required"):
        m.verified_snapshot(o, made, {})


def test_a_receipt_that_is_no_object_refuses(made):
    (made / "run.json").write_text("[]")
    with pytest.raises(o.EvidenceError, match="Verified current reference required"):
        m.verified_snapshot(o, made, {})


def test_a_changed_file_refuses(made):
    for changed in (SOURCE, "node_modules/dep/package.json"):
        path = made / "snapshot" / changed
        before = path.read_bytes()
        path.write_bytes(before + b"\n")
        with pytest.raises(o.EvidenceError, match="drift"):
            m.verified_snapshot(o, made, {})
        path.write_bytes(before)
    m.verified_snapshot(o, made, {})
    (made / "reference.tar").write_text("other")
    with pytest.raises(o.EvidenceError, match="archive changed"):
        m.verified_snapshot(o, made, {})


def test_another_inventory_refuses(made):
    (made / "source-sha256.json").write_text("{}")
    with pytest.raises(o.EvidenceError, match="inventory changed"):
        m.verified_snapshot(o, made, {})


def test_a_source_outside_the_archive_refuses(made):
    for sources in ({SOURCE: "2" * 64}, {"packages/durable/b.ts": digest_of("a")}):
        with pytest.raises(o.EvidenceError, match="does not cover the pinned"):
            m.verified_snapshot(o, made, sources)


def test_a_malformed_inventory_refuses(made, tmp_path):
    outside = tmp_path / "outside.ts"
    outside.write_text("a")
    (made / "snapshot/link.ts").symlink_to(outside)
    for value in [
        {},
        [SOURCE],
        {SOURCE: 1},
        {SOURCE: "A" * 64},
        {"../../outside.ts": digest_of("a")},
        {str(outside): digest_of("a")},
        {"link.ts": digest_of("a")},
        {"missing.ts": digest_of("a")},
    ]:
        inventory(made, "dependency-sha256.json", value)
        with pytest.raises(o.EvidenceError, match="Malformed reference inventory"):
            m.verified_snapshot(o, made, {})


def test_other_installed_dependencies_refuse(made):
    receipt(made, installed_dependencies={})
    with pytest.raises(o.EvidenceError, match="Installed dependency evidence drift"):
        m.verified_snapshot(o, made, {})


def test_a_malformed_layout_refuses(made):
    (made / "snapshot").rename(made / "real")
    (made / "snapshot").symlink_to(made / "real", target_is_directory=True)
    with pytest.raises(o.EvidenceError, match="Malformed reference layout"):
        m.verified_snapshot(o, made, {})
    (made / "snapshot").unlink()
    (made / "real").rename(made / "snapshot")
    m.verified_snapshot(o, made, {})
    (made / "run.json").unlink()
    os.mkfifo(made / "run.json")
    with pytest.raises(o.EvidenceError, match="Malformed reference layout"):
        m.verified_snapshot(o, made, {})
