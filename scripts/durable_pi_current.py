"""The second verified Pi reference, 1.12.0: 0 verified, 2 invalid.

``durable_pi_comparison.py`` pins Pi 1.5.0 with every case that still
compares against it. This script pins the release pipy follows now. Its
``reference`` command archives the pinned commit of a Pi checkout into a new
folder, checks the commit, the tree, the packages' versions and the runtime,
installs the locked dependencies without scripts and writes the inventories
of all files with a receipt (``run.json``). It runs no case itself: the
phases that moved to this release (``docs/durable-reference.md`` names them)
take the folder as ``--reference`` and read it through
``verified_snapshot``, which checks all of that again.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PIN = "145f6b3a1f9239e82e587ad60a17290227ae1b55"
TREE = "c7f3243975e004348e8e9e9fb9fa6f6084110c14"
VERSION = "1.12.0"
# The lockfile the dependencies are installed from, pinned here and not only
# by what the reference folder says about itself.
LOCKFILE = {
    "package-lock.json": (
        "ec717e40a1aa401510974284312aa78271a23d3aecc56fef0623cbd31c6742c4"
    )
}
PACKAGES = {
    "packages/durable/package.json": "@earendil-works/pi-durable",
    "packages/codemode/package.json": "@earendil-works/pi-codemode",
}
REFERENCE = {"commit": PIN, "tree": TREE, "version": VERSION}
STATUS = "current-reference-verified"
INVENTORIES = {
    "source-sha256.json": "source_inventory_sha256",
    "dependency-sha256.json": "dependency_inventory_sha256",
}
RECEIPT = {
    "schema_version",
    "status",
    "reference",
    "runtime",
    "archive_sha256",
    *INVENTORIES.values(),
    "installed_dependencies",
}
_DIGEST = re.compile("[0-9a-f]{64}")


def _packages(o: Any, snapshot: Path) -> None:
    for path, name in PACKAGES.items():
        package = o.load(snapshot / path)
        if (package.get("name"), package.get("version")) != (name, VERSION):
            raise o.EvidenceError("Pinned package metadata drift")


def _hashes(o: Any, snapshot: Path, *, dependencies: bool) -> dict[str, str]:
    """The regular files below ``snapshot`` at their digests: all of them, or
    only the installed ``dependencies``."""
    return {
        str(path.relative_to(snapshot)): o.sha(path)
        for path in snapshot.rglob("*")
        if path.is_file()
        and (not dependencies or "node_modules" in path.relative_to(snapshot).parts)
    }


def reference(o: Any, source: Path, output: Path) -> None:
    if not (source / ".git").exists():
        raise o.EvidenceError("Reference source must be a checkout root")
    output = output.resolve()
    if output.is_relative_to(source.resolve()):
        raise o.EvidenceError("Output must be outside upstream")
    # Exclusive creation prevents reuse of stale node_modules or evidence.
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    env = o.child_env(output)
    snapshot = output / "snapshot"
    snapshot.mkdir(mode=0o700)

    def execute(command: list[str], label: str, timeout: float = 120) -> bytes:
        return o.run(command, snapshot, output, label, env, timeout)

    git = ["git", "-C", str(source)]
    for kind, label, identity in (("commit", "ref", PIN), ("tree", "tree", TREE)):
        found = execute([*git, "rev-parse", f"{PIN}^{{{kind}}}"], label)
        if found.decode().strip() != identity:
            raise o.EvidenceError("Git reference identity drift")
    for binary, version in o.contract.RUNTIME.items():
        found = execute([binary, "--version"], f"{binary}-version")
        if found.decode().strip() != version:
            raise o.EvidenceError(f"Runtime version drift: {binary}")
    archive = output / "reference.tar"
    archive.write_bytes(execute([*git, "archive", "--format=tar", PIN], "archive"))
    execute(["tar", "-xf", str(archive)], "extract")
    # Every archived file, so the installation cannot rewrite one unnoticed.
    originals = _hashes(o, snapshot, dependencies=False)
    o.dump(output / "source-sha256.json", originals)
    o.verify_sources(snapshot, LOCKFILE)
    _packages(o, snapshot)
    install = ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"]
    execute(install, "npm-ci", timeout=900)
    # The installation may not have rewritten a source.
    o.verify_sources(snapshot, originals)
    installed = o.installed_dependencies(snapshot)
    o.dump(output / "dependency-sha256.json", _hashes(o, snapshot, dependencies=True))
    o.dump(
        output / "run.json",
        {
            "schema_version": 1,
            "status": STATUS,
            "reference": REFERENCE,
            "runtime": o.contract.RUNTIME,
            "archive_sha256": o.sha(archive),
            **{field: o.sha(output / name) for name, field in INVENTORIES.items()},
            "installed_dependencies": installed,
        },
    )


def _inventory(o: Any, snapshot: Path, path: Path) -> dict[str, str]:
    """A non-empty inventory object of relative paths, each naming a regular
    file inside ``snapshot`` (links resolved), and SHA-256 digests; anything
    else refuses."""
    listed = o.load(path)
    if type(listed) is not dict or not listed:
        raise o.EvidenceError("Malformed reference inventory")
    root = snapshot.resolve()
    for name, digest in listed.items():
        file = Path(name)
        if (
            type(digest) is not str
            or not _DIGEST.fullmatch(digest)
            or file.is_absolute()
            or ".." in file.parts
            or not (snapshot / file).resolve().is_relative_to(root)
            or not (snapshot / file).is_file()
        ):
            raise o.EvidenceError("Malformed reference inventory")
    return listed


def _receipt(o: Any, reference: Path) -> dict[str, Any]:
    """The receipt of a finished ``reference`` run of this pin."""
    # The layout the command writes: a real snapshot directory and regular
    # files, no link, pipe or device.
    snapshot = reference / "snapshot"
    if snapshot.is_symlink() or not snapshot.is_dir():
        raise o.EvidenceError("Malformed reference layout")
    for name in ("run.json", "reference.tar", *INVENTORIES):
        if (reference / name).is_symlink() or not (reference / name).is_file():
            raise o.EvidenceError("Malformed reference layout")
    receipt = o.load(reference / "run.json")
    if (
        type(receipt) is not dict
        or set(receipt) != RECEIPT
        or type(receipt["schema_version"]) is not int
        or receipt["schema_version"] != 1
        or receipt["status"] != STATUS
        or receipt["reference"] != REFERENCE
        or receipt["runtime"] != o.contract.RUNTIME
    ):
        raise o.EvidenceError("Verified current reference required")
    return receipt


def verified_snapshot(o: Any, reference: Path, sources: dict[str, str]) -> Path:
    """The snapshot of a verified reference of this pin, or a refusal: its
    receipt and layout, the archive, both inventories and every file they
    list at its digest, the installed dependencies, the packages' versions,
    and the pinned lockfile and the phase's ``sources`` among the archived
    files."""
    reference = reference.resolve()
    receipt = _receipt(o, reference)
    snapshot = reference / "snapshot"
    if o.sha(reference / "reference.tar") != receipt["archive_sha256"]:
        raise o.EvidenceError("Reference archive changed")
    for name, field in INVENTORIES.items():
        if o.sha(reference / name) != receipt[field]:
            raise o.EvidenceError("Reference inventory changed")
        listed = _inventory(o, snapshot, reference / name)
        o.verify_sources(snapshot, listed)
        if name == "source-sha256.json" and any(
            listed.get(path) != digest
            for path, digest in {**LOCKFILE, **sources}.items()
        ):
            raise o.EvidenceError("Reference does not cover the pinned sources")
    if o.installed_dependencies(snapshot) != receipt["installed_dependencies"]:
        raise o.EvidenceError("Installed dependency evidence drift")
    _packages(o, snapshot)
    return snapshot


def _parent() -> Any:
    spec = importlib.util.spec_from_file_location(
        "durable_pi_current_parent", ROOT / "scripts/durable_pi_comparison.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    probe = sub.add_parser("reference")
    probe.add_argument("--pi-source", type=Path, required=True)
    probe.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    o = _parent()
    try:
        reference(o, args.pi_source.resolve(), args.output)
        verified_snapshot(o, args.output, {})
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        detail = str(error) if isinstance(error, o.EvidenceError) else type(error)
        print(f"REFERENCE EVIDENCE INVALID: {detail}", file=sys.stderr)
        return 2
    print(f"CURRENT REFERENCE VERIFIED ({VERSION}, no case run)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
