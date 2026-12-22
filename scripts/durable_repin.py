"""Re-pin the durable fixture manifests after a change to a file they pin.

The comparison manifests (``tests/fixtures/durable/*.manifest.json``) hash
every file of their closure, most of ``src/`` included, and their parent
manifests, so nearly every commit has to update about nineteen of them. This
recomputes exactly those pins from the working tree:

* the key set of a ``closure`` its comparison script or fixture test declares,
  and the digest of every pinned repository file;
* the digest of a manifest that another manifest names as its parent;
* the digests of ``manifest.json``'s reference adapters and coverage file;
* ``files[].current_sha256`` of ``tool-details-abi-inventory.json``.

Upstream references, recorded runs, receipts and measured values are never
touched. A changed pin says that the bytes changed, not that a comparison ran
again: ``docs/durable-reference.md`` says when a phase has to.

``--check`` writes nothing and exits 1 when a pin is stale.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/durable"
INVENTORY = FIXTURES / "tool-details-abi-inventory.json"
# The maps of repository paths to the digests of their current bytes.
PINS = ("closure", "comparison", "verification")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def declared_closures(root: Path = ROOT) -> dict[Path, set[str]]:
    """The closure each comparison script or fixture test declares for its
    manifest."""
    found: dict[Path, set[str]] = {}
    tests = root / "tests/durable"
    # A fixture test imports its siblings and the helpers beside its directory.
    shared = (str(tests), str(tests.parent))
    sys.path[:0] = [name for name in shared if name not in sys.path]
    declaring = [
        *sorted((root / "scripts").glob("durable_*_comparison.py")),
        *sorted(tests.glob("test_codemode_*_fixture.py")),
    ]
    for path in declaring:
        spec = importlib.util.spec_from_file_location("repin_" + path.stem, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        # Python 3.11's dataclasses look their module up while it runs.
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        manifest = getattr(module, "MANIFEST", None)
        closure = getattr(module, "CLOSURE", None)
        if manifest is not None and closure is not None:
            found[Path(manifest)] = set(closure)
    return found


def _pin(
    value: dict[str, Any], names: set[str] | None, fixtures: Path, sha: Any
) -> None:
    for key in PINS:
        pinned = value.get(key)
        if isinstance(pinned, dict):
            keep = names if key == "closure" and names is not None else set(pinned)
            # Kept entries stay where they are, so a re-pin is a small diff.
            order = [name for name in pinned if name in keep]
            order += sorted(keep.difference(pinned))
            value[key] = {name: sha(name) for name in order}
    for name, adapter in value.get("adapters", {}).items():
        adapter["sha256"] = sha(name)
    coverage = value.get("coverage")
    if coverage is not None:
        coverage["sha256"] = sha(fixtures / coverage["path"])


def _reparent(path: Path, value: dict[str, Any], moved: dict[str, str]) -> None:
    """Each parent manifest's digest in ``value`` replaced by its new one."""
    named = {key: value for key in value if key.endswith("_manifest_sha256")}
    named.update({key: value["parents"] for key in value.get("parents", ())})
    for key, holder in named.items():
        if holder[key] not in moved:
            # Pinned from bytes no fixture has any more: which manifest it
            # names cannot be told from here.
            raise ValueError(f"{path.name}: parent {key!r} matches no manifest")
        holder[key] = moved[holder[key]]


def repin(
    root: Path = ROOT, closures: dict[Path, set[str]] | None = None
) -> dict[Path, bytes]:
    """The new bytes of every stale fixture; nothing is written."""
    fixtures = root / FIXTURES.relative_to(ROOT)
    closures = declared_closures(root) if closures is None else closures
    paths = [*sorted(fixtures.glob("*manifest.json"))]
    inventory = root / INVENTORY.relative_to(ROOT)
    if inventory.is_file():
        paths.append(inventory)
    original = {path: path.read_bytes() for path in paths}
    current = dict(original)

    def sha(name: str | Path) -> str:
        path = root / name
        return digest(current[path] if path in current else path.read_bytes())

    # A manifest pins its parents and, through them, the files below: repeat
    # until no digest moves. The parent chain has no cycle.
    for _ in range(len(paths) + 1):
        moved = {digest(original[p]): digest(current[p]) for p in paths}
        update: dict[Path, bytes] = {}
        for path in paths:
            value = json.loads(original[path])
            if path == inventory:
                for row in value["files"]:
                    row["current_sha256"] = sha(row["path"])
            else:
                _pin(value, closures.get(path), fixtures, sha)
                _reparent(path, value, moved)
            update[path] = (json.dumps(value, indent=2) + "\n").encode()
        if update == current:
            return {p: data for p, data in current.items() if data != original[p]}
        current = update
    raise RuntimeError("durable manifests pin each other in a cycle")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--check", action="store_true", help="write nothing")
    args = parser.parse_args(argv)
    try:
        stale = repin()
    except ValueError as unmatched:
        print(f"{unmatched}; restore that pin, then re-pin", file=sys.stderr)
        return 1
    for path, data in stale.items():
        print(path.relative_to(ROOT))
        if not args.check:
            path.write_bytes(data)
    return 1 if args.check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
