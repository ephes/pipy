"""Pinned coding-tools comparison, phase ``coding-tools-v1`` (DE33g): 0 equal,
1 mismatch, 2 invalid.

Over a verified Pi 1.5.0 reference (``durable_pi_comparison.py reference``),
in the pinned Node, this runs Pi's ``createCodingTools`` tools and
``createPowerShellTool`` over the cases of
``durable_reference/coding_tools_cases.py`` with
``durable_reference/coding_tools_capture.mts`` (Pi's ``fakeApi`` and an
in-memory environment, the Photon image processor) and compares the output
with the committed capture ``coding-tools-v1.expected.json`` (the
extension's declarations also in their key order). The native
side is pinned by the manifest's closure:
``tests/durable/test_coding_tools_comparison.py`` runs pipy's
``create_coding_tools`` over the same cases and a Python environment with
the same rules, with the declared projections of its docstring, which
``pytest`` runs; this script attests the Pi side only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "coding_tools_reference_parent", ROOT / "scripts/durable_pi_comparison.py"
)
assert spec and spec.loader
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)

FIXTURES = ROOT / "tests/fixtures/durable"
MANIFEST = FIXTURES / "coding-tools-v1.manifest.json"
EXPECTED = FIXTURES / "coding-tools-v1.expected.json"
CASES = ROOT / "scripts/durable_reference/coding_tools_cases.py"
CAPTURE = ROOT / "scripts/durable_reference/coding_tools_capture.mts"
SOURCES = {
    "packages/durable/src/tools/index.ts",
    "packages/durable/src/tools/read.ts",
    "packages/durable/src/tools/write.ts",
    "packages/durable/src/tools/edit.ts",
    "packages/durable/src/tools/edit-diff.ts",
    "packages/durable/src/tools/bash.ts",
    "packages/durable/src/tools/env.ts",
    "packages/durable/src/tools/file-mutation-queue.ts",
    "packages/durable/src/tools/path-utils.ts",
    "packages/durable/src/tools/image.ts",
    "packages/durable/src/tools/image-processor.ts",
    "packages/durable/src/images/index.ts",
    "packages/durable/src/images/exif.ts",
    "packages/durable/src/env/index.ts",
    "packages/durable/src/env/line-scan.ts",
    "packages/durable/src/env/decode.ts",
    "packages/durable/src/truncate.ts",
    "packages/durable/test/tools.test.ts",
    "packages/durable/test/tools-images.test.ts",
    "packages/chord/src/context/index.ts",
    o.RESOLVER,
}
_CODING = "src/pipy_harness/native/durable/coding_tools/"
CLOSURE = {
    "scripts/durable_coding_tools_comparison.py",
    "scripts/durable_pi_comparison.py",
    "scripts/durable_reference_contract.py",
    "scripts/durable_reference_acceptance.py",
    "scripts/durable_reference/coding_tools_cases.py",
    "scripts/durable_reference/coding_tools_capture.mts",
    *(
        _CODING + name
        for name in (
            "__init__.py",
            "bash.py",
            "edit.py",
            "edit_diff.py",
            "exif.py",
            "extension.py",
            "file_tools.py",
            "image.py",
            "image_processor.py",
            "mutation_queue.py",
            "path_utils.py",
            "pillow_images.py",
            "read.py",
            "read_image.py",
            "truncate.py",
        )
    ),
    "src/pipy_harness/native/durable/call_env.py",
    "src/pipy_harness/native/durable/env/line_scan.py",
    "src/pipy_harness/native/durable/tool_adapters.py",
    "src/pipy_harness/native/tools/edit_diff.py",
    "tests/durable/test_coding_tools_comparison.py",
    "tests/durable/test_coding_tools_phase.py",
    "tests/fixtures/durable/coding-tools-v1.expected.json",
}


def manifest() -> dict[str, Any]:
    config = o.load(MANIFEST)
    o.contract.shape(
        config,
        {"schema_version", "reference_commit", "sources", "closure"},
        "coding-tools manifest",
    )
    if (
        type(config["schema_version"]) is not int
        or config["schema_version"] != 1
        or config["reference_commit"] != o.PIN
    ):
        raise o.EvidenceError("Coding-tools manifest identity drift")
    o.contract.shape(config["sources"], SOURCES, "coding-tools source closure")
    o.contract.shape(config["closure"], CLOSURE, "coding-tools native closure")
    for name, digest in config["closure"].items():
        o.contract.digest(digest)
        if o.sha(ROOT / name) != digest:
            raise o.EvidenceError("Coding-tools closure drift")
    for digest in config["sources"].values():
        o.contract.digest(digest)
    return config


def verified_snapshot(reference: Path) -> Path:
    """The snapshot of a verified pinned reference run (as
    ``durable_model_cases.py``): its receipt, runtime and inventories."""

    reference = reference.resolve()
    receipt = o.load(reference / "run.json")
    if (
        type(receipt) is not dict
        or receipt.get("status") != "reference-verified"
        or receipt.get("reference") != o.manifest()["reference"]
        or receipt.get("runtime") != o.contract.RUNTIME
    ):
        raise o.EvidenceError("Verified pinned reference required")
    snapshot = reference / "snapshot"
    for filename, field in [
        ("source-sha256.json", "source_inventory_sha256"),
        ("dependency-sha256.json", "dependency_inventory_sha256"),
    ]:
        inventory = reference / filename
        if o.sha(inventory) != receipt[field]:
            raise o.EvidenceError("Reference inventory changed")
        o.verify_sources(snapshot, o.load(inventory))
    return snapshot


def parse(raw: bytes, label: str) -> Any:
    try:
        value = json.loads(raw, object_pairs_hook=o._pairs, parse_constant=o._constant)
    except ValueError as error:
        raise o.EvidenceError(f"Invalid {label} output") from error
    o.finite(value)
    return value


def same(left: Any, right: Any) -> bool:
    """Exact JSON equality, types included (never bool/int coercion)."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def declarations(value: Any) -> str | None:
    """The extension's declarations as JSON in their own key order: the
    model receives the schemas byte for byte, so their order counts."""
    if type(value) is not dict:
        return None
    return json.dumps(value.get("extension"), ensure_ascii=False)


def run(reference: Path, output: Path) -> int:
    config = manifest()
    manifest_hash = o.sha(MANIFEST)
    snapshot = verified_snapshot(reference)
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
        raise o.EvidenceError("Coding-tools runtime pin drift")
    o.verify_sources(snapshot, config["sources"])

    cases = execute([sys.executable, "-I", str(CASES)], ROOT, "coding-tools-cases")
    (output / "coding-tools-cases.json").write_bytes(cases)
    captured = parse(
        execute(
            [
                "node",
                "--import",
                str(snapshot / o.RESOLVER),
                str(CAPTURE),
                str(snapshot),
                str(output / "coding-tools-cases.json"),
            ],
            snapshot,
            "node-coding-tools",
        ),
        "coding-tools",
    )
    expected = o.load(EXPECTED)
    in_order = declarations(captured) == declarations(expected)
    equal = same(captured, expected) and in_order
    o.verify_sources(snapshot, config["sources"])
    if manifest() != config or o.sha(MANIFEST) != manifest_hash:
        raise o.EvidenceError("Coding-tools identity changed during execution")
    o.dump(
        output / "result.json",
        {
            "equal": equal,
            "declarations_in_order": in_order,
            "reference_commit": o.PIN,
            "runtime": o.contract.RUNTIME,
            "sources": config["sources"],
            "closure": config["closure"],
            "manifest_sha256": manifest_hash,
            "artifacts": {
                name: o.sha(output / name)
                for name in ["coding-tools-cases.json", "node-coding-tools.stdout"]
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
    except (o.EvidenceError, OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
