"""Pinned code mode layout comparison, phase ``codemode-output-v1`` (DE37d):
0 equal, 1 mismatch, 2 invalid.

Over a verified Pi 1.5.0 reference (``durable_pi_comparison.py reference``),
in the pinned Node, this runs Pi's ``formatResult``
(``packages/durable/src/codemode/output.ts``) over the cases of
``durable_reference/codemode_output_cases.py`` with
``durable_reference/codemode_output_capture.mts`` (Pi's limits and the
native output bound, a recording writer) and compares the output with the
committed capture ``codemode-output-v1.expected.json``. The native side is
pinned by the manifest's closure:
``tests/durable/test_codemode_output_comparison.py`` runs native
``format_result`` over the same cases with the declared projections, which
``pytest`` runs; this script attests the Pi side only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "codemode_output_reference_parent", ROOT / "scripts/durable_pi_comparison.py"
)
assert spec and spec.loader
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)

FIXTURES = ROOT / "tests/fixtures/durable"
MANIFEST = FIXTURES / "codemode-output-v1.manifest.json"
EXPECTED = FIXTURES / "codemode-output-v1.expected.json"
CASES = ROOT / "scripts/durable_reference/codemode_output_cases.py"
CAPTURE = ROOT / "scripts/durable_reference/codemode_output_capture.mts"
SOURCES = {
    "packages/durable/src/codemode/output.ts",
    "packages/codemode/src/types.ts",
    "packages/durable/test/codemode.test.ts",
    o.RESOLVER,
}
CLOSURE = {
    "scripts/durable_codemode_output_comparison.py",
    "scripts/durable_pi_comparison.py",
    "scripts/durable_reference_contract.py",
    "scripts/durable_reference_acceptance.py",
    "scripts/durable_reference/codemode_output_cases.py",
    "scripts/durable_reference/codemode_output_capture.mts",
    "src/pipy_harness/native/codemode/outcome.py",
    "src/pipy_harness/native/codemode/result.py",
    "src/pipy_harness/native/durable/codemode_output.py",
    "tests/durable/test_codemode_output_comparison.py",
    "tests/durable/test_codemode_output_phase.py",
    "tests/fixtures/durable/codemode-output-v1.expected.json",
}


def manifest() -> dict[str, Any]:
    config = o.load(MANIFEST)
    o.contract.shape(
        config,
        {"schema_version", "reference_commit", "sources", "closure"},
        "codemode-output manifest",
    )
    if (
        type(config["schema_version"]) is not int
        or config["schema_version"] != 1
        or config["reference_commit"] != o.PIN
    ):
        raise o.EvidenceError("Codemode-output manifest identity drift")
    o.contract.shape(config["sources"], SOURCES, "codemode-output source closure")
    o.contract.shape(config["closure"], CLOSURE, "codemode-output native closure")
    for name, digest in config["closure"].items():
        o.contract.digest(digest)
        if o.sha(ROOT / name) != digest:
            raise o.EvidenceError("Codemode-output closure drift")
    for digest in config["sources"].values():
        o.contract.digest(digest)
    return config


INVENTORIES = {
    "source-sha256.json": "source_inventory_sha256",
    "dependency-sha256.json": "dependency_inventory_sha256",
}
_DIGEST = re.compile("[0-9a-f]{64}")


def _inventory(snapshot: Path, path: Path) -> dict[str, str]:
    """A non-empty inventory object of relative paths, each naming a
    regular file inside ``snapshot`` (links resolved), and SHA-256 digests;
    anything else refuses."""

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


def verified_snapshot(reference: Path, sources: dict[str, str]) -> Path:
    """The snapshot of a fresh, complete pinned reference run, or a refusal.

    Everything the checks read is validated first: a receipt object with
    the integer schema version 2 and both inventories at its digests, each
    a non-empty object of paths inside the snapshot and SHA-256 digests.
    Then the parent phases' attestation (``durable_reference_acceptance.
    attest_reference``: every required case equal, the archive, the
    adapters, the installed dependencies), every listed file of both
    inventories at its digest, and the parent manifest's pinned sources and
    this phase's ``sources`` listed at their digests."""

    reference = reference.resolve()
    snapshot = reference / "snapshot"
    # The layout the runner writes: a real snapshot directory and regular
    # files (no link, pipe or device) for the receipt and the inventories.
    if snapshot.is_symlink() or not snapshot.is_dir():
        raise o.EvidenceError("Malformed reference layout")
    for name in ["run.json", *INVENTORIES]:
        if (reference / name).is_symlink() or not (reference / name).is_file():
            raise o.EvidenceError("Malformed reference layout")
    receipt = o.load(reference / "run.json")
    if (
        type(receipt) is not dict
        or type(receipt.get("schema_version")) is not int
        or receipt["schema_version"] != 2
    ):
        raise o.EvidenceError("Verified pinned reference required")
    listed: dict[str, dict[str, str]] = {}
    for filename, field in INVENTORIES.items():
        if o.sha(reference / filename) != receipt.get(field):
            raise o.EvidenceError("Reference inventory changed")
        listed[filename] = _inventory(snapshot, reference / filename)
    parent = o.manifest()
    o.acceptance.attest_reference(o, reference, parent)
    for inventory in listed.values():
        o.verify_sources(snapshot, inventory)
    pinned = {**parent["reference"]["source_sha256"], **sources}
    source = listed["source-sha256.json"]
    if any(source.get(path) != digest for path, digest in pinned.items()):
        raise o.EvidenceError("Reference inventory does not cover the pinned sources")
    return snapshot


_SURROGATE = re.compile("[\ud800-\udfff]")
# The one case whose rendered text may hold half a surrogate pair: Pi's cut
# (the declared projection ``cut-boundary``).
HALF_PAIR_CASE = "cut-astral-boundary"


def _halves_masked(value: Any) -> Any:
    """A copy of ``value`` with lone surrogates as U+FFFD in the text blocks
    of :data:`HALF_PAIR_CASE`'s native-bound content only, which JSON
    carries as escapes; every other string must pass ``finite``."""

    if type(value) is not dict or type(value.get("results")) is not dict:
        return value
    results = value["results"]
    native = results.get("native")
    if type(native) is not dict or type(native.get(HALF_PAIR_CASE)) is not dict:
        return value
    case = native[HALF_PAIR_CASE]
    content = case.get("content")
    if type(content) is not list:
        return value
    masked = [
        {**block, "text": _SURROGATE.sub("\ufffd", block["text"])}
        if type(block) is dict
        and block.get("type") == "text"
        and type(block.get("text")) is str
        else block
        for block in content
    ]
    native = {**native, HALF_PAIR_CASE: {**case, "content": masked}}
    return {**value, "results": {**results, "native": native}}


def parse(raw: bytes) -> Any:
    try:
        value = json.loads(raw, object_pairs_hook=o._pairs, parse_constant=o._constant)
    except ValueError as error:
        raise o.EvidenceError("Invalid capture output") from error
    try:
        o.finite(_halves_masked(value))
    except UnicodeEncodeError as error:
        raise o.EvidenceError("Invalid capture output: a lone surrogate") from error
    return value


def same(left: Any, right: Any) -> bool:
    """Exact JSON equality, types included (never bool/int coercion)."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def run(reference: Path, output: Path) -> int:
    config = manifest()
    manifest_hash = o.sha(MANIFEST)
    snapshot = verified_snapshot(reference, config["sources"])
    # Preserve the requested directory entry: resolving it would follow a
    # dangling symlink and create its previously absent target.
    output = output.absolute()
    if output.exists() or output.is_symlink():
        raise o.EvidenceError("Output entry already exists")
    if output.resolve().is_relative_to(snapshot.parent):
        raise o.EvidenceError("Output must be outside the reference")
    output.mkdir(mode=0o700, exist_ok=False)
    env = o.child_env(output)

    def execute(command: list[str], cwd: Path, label: str) -> bytes:
        return o.run(command, cwd, output, label, env, timeout=120)

    version = execute(["node", "--version"], snapshot, "node-version")
    if version.decode().strip() != o.contract.RUNTIME["node"]:
        raise o.EvidenceError("Codemode-output runtime pin drift")
    o.verify_sources(snapshot, config["sources"])

    cases = execute([sys.executable, "-I", str(CASES)], ROOT, "output-cases")
    (output / "output-cases.json").write_bytes(cases)
    captured = parse(
        execute(
            [
                "node",
                "--import",
                str(snapshot / o.RESOLVER),
                str(CAPTURE),
                str(snapshot),
                str(output / "output-cases.json"),
            ],
            snapshot,
            "node-output",
        )
    )
    equal = same(captured, parse(EXPECTED.read_bytes()))
    o.verify_sources(snapshot, config["sources"])
    if manifest() != config or o.sha(MANIFEST) != manifest_hash:
        raise o.EvidenceError("Codemode-output identity changed during execution")
    o.dump(
        output / "result.json",
        {
            "equal": equal,
            "reference_commit": o.PIN,
            "runtime": o.contract.RUNTIME,
            "sources": config["sources"],
            "closure": config["closure"],
            "manifest_sha256": manifest_hash,
            "artifacts": {
                name: o.sha(output / name)
                for name in ["output-cases.json", "node-output.stdout"]
            },
            "pi_side_only": True,
        },
    )
    return 0 if equal else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        return run(args.reference, args.output)
    # Malformed evidence is invalid (2), never a mismatch (1).
    except (
        o.EvidenceError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
    ) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
