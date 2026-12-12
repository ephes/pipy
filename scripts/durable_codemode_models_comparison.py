"""Pinned code mode models comparison, phase ``codemode-models-v1`` (DE38c2):
0 equal, 1 mismatch, 2 invalid.

Over a verified Pi 1.5.0 reference (``durable_pi_comparison.py reference``),
in the pinned Node (the reference attested as
``durable_codemode_output_comparison.py`` attests it), this runs the seven cases of Pi's
``packages/durable/test/codemode-models.test.ts`` and the generic-global
restart trace of ``codemode.test.ts`` through the faux chat and the real VM
(``durable_reference/cases/codemode-models.mts``, copied into the snapshot
root for the run and removed after) and compares the output with the
committed capture ``codemode-models-v1.expected.json``. The native side is
pinned by the manifest's closure: ``tests/durable/
test_codemode_models_comparison.py`` runs the same scripts natively and
compares them with the capture after the manifest's
``declared_differences``, which ``pytest`` runs; this script attests the Pi
side only.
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
    "codemode_models_reference_output",
    ROOT / "scripts/durable_codemode_output_comparison.py",
)
assert spec and spec.loader
output_phase = importlib.util.module_from_spec(spec)
spec.loader.exec_module(output_phase)
# One parent module, so its evidence errors are the ones ``main`` catches.
o = output_phase.o

FIXTURES = ROOT / "tests/fixtures/durable"
MANIFEST = FIXTURES / "codemode-models-v1.manifest.json"
EXPECTED = FIXTURES / "codemode-models-v1.expected.json"
DRIVER = ROOT / "scripts/durable_reference/cases/codemode-models.mts"
# The driver runs from the snapshot root under this name, removed after.
COPY = "codemode-models-v1.mts"
SOURCES = {
    "packages/durable/src/codemode/codemode.ts",
    "packages/durable/src/codemode/models.ts",
    "packages/durable/src/codemode/output.ts",
    "packages/durable/src/harness/tool.ts",
    "packages/durable/src/storage/sqlite/node.ts",
    "packages/durable/test/codemode-models.test.ts",
    "packages/durable/test/codemode.test.ts",
    "packages/durable/test/chat-support.ts",
    "packages/durable/test/harness-support.ts",
    "packages/durable/test/session-support.ts",
    "packages/durable/test/task-support.ts",
    o.RESOLVER,
}
CLOSURE = {
    "scripts/durable_codemode_models_comparison.py",
    "scripts/durable_codemode_output_comparison.py",
    "scripts/durable_pi_comparison.py",
    "scripts/durable_reference_contract.py",
    "scripts/durable_reference_acceptance.py",
    "scripts/durable_reference/cases/codemode-models.mts",
    "src/pipy_harness/native/catalog_types.py",
    "src/pipy_harness/native/codemode/host_globals.py",
    "src/pipy_harness/native/durable/codemode_journal.py",
    "src/pipy_harness/native/durable/codemode_model_calls.py",
    "src/pipy_harness/native/durable/codemode_model_tools.py",
    "src/pipy_harness/native/durable/codemode_models.py",
    "src/pipy_harness/native/durable/codemode_output.py",
    "src/pipy_harness/native/durable/codemode_tool.py",
    "src/pipy_harness/native/durable/tool_execution.py",
    "src/pipy_harness/native/durable/usage_ledger.py",
    "src/pipy_harness/native/model_operations.py",
    "tests/durable/test_codemode_models_comparison.py",
    "tests/durable/test_codemode_models_phase.py",
    "tests/fixtures/durable/codemode-models-v1.expected.json",
}
DIFFERENCE_KEYS = {"id", "owner", "pi_side", "native_side", "cases", "scripts"}
PROJECTION_KEYS = {"projection", "map", "replace", "pi", "native"}


def _differences(value: Any) -> None:
    """Each declared difference is an object with a unique ``id``, the
    owning decision, both sides and the cases and scripts it applies to."""
    if type(value) is not list or not value:
        raise o.EvidenceError("Codemode-models declared differences malformed")
    seen: set[str] = set()
    for each in value:
        if (
            type(each) is not dict
            or not DIFFERENCE_KEYS <= set(each) <= DIFFERENCE_KEYS | PROJECTION_KEYS
            or type(each["id"]) is not str
            or each["id"] in seen
            or any(
                type(each[k]) is not str or not each[k]
                for k in ("owner", "pi_side", "native_side")
            )
            or any(type(each[k]) is not list for k in ("cases", "scripts"))
        ):
            raise o.EvidenceError("Codemode-models declared differences malformed")
        seen.add(each["id"])


def manifest() -> dict[str, Any]:
    config = o.load(MANIFEST)
    o.contract.shape(
        config,
        {
            "schema_version",
            "reference_commit",
            "sources",
            "closure",
            "declared_differences",
        },
        "codemode-models manifest",
    )
    if (
        type(config["schema_version"]) is not int
        or config["schema_version"] != 1
        or config["reference_commit"] != o.PIN
    ):
        raise o.EvidenceError("Codemode-models manifest identity drift")
    o.contract.shape(config["sources"], SOURCES, "codemode-models source closure")
    o.contract.shape(config["closure"], CLOSURE, "codemode-models native closure")
    for name, digest in config["closure"].items():
        o.contract.digest(digest)
        if o.sha(ROOT / name) != digest:
            raise o.EvidenceError("Codemode-models closure drift")
    for digest in config["sources"].values():
        o.contract.digest(digest)
    _differences(config["declared_differences"])
    return config


def verified_snapshot(reference: Path, sources: dict[str, str]) -> Path:
    """The snapshot of a fresh, complete pinned reference run, or a refusal:
    ``durable_codemode_output_comparison.verified_snapshot`` (the receipt
    and both inventories validated first, the parent phases' attestation,
    every inventoried file at its digest, the parent's and this phase's
    pinned sources listed at their digests)."""
    snapshot: Path = output_phase.verified_snapshot(reference, sources)
    return snapshot


def parse(raw: bytes) -> Any:
    try:
        value = json.loads(raw, object_pairs_hook=o._pairs, parse_constant=o._constant)
    except ValueError as error:
        raise o.EvidenceError("Invalid codemode-models output") from error
    o.finite(value)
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
        raise o.EvidenceError("Codemode-models runtime pin drift")
    o.verify_sources(snapshot, config["sources"])

    driver = snapshot / COPY
    # Created exclusively (no entry, not even a link, may exist), so two
    # runs over one reference never share, overwrite or remove each
    # other's driver; the file this run created is removed whatever fails
    # after its creation, a partial copy included.
    try:
        out = open(driver, "xb")
    except FileExistsError as error:
        raise o.EvidenceError("Driver entry already exists in the snapshot") from error
    try:
        with out:
            out.write(DRIVER.read_bytes())
        captured = parse(
            execute(
                ["node", "--import", str(snapshot / o.RESOLVER), str(driver)],
                snapshot,
                "node-models",
            )
        )
        if o.sha(driver) != o.sha(DRIVER):
            raise o.EvidenceError("Codemode-models driver changed during execution")
    finally:
        driver.unlink()

    equal = same(captured, o.load(EXPECTED))
    o.verify_sources(snapshot, config["sources"])
    if manifest() != config or o.sha(MANIFEST) != manifest_hash:
        raise o.EvidenceError("Codemode-models identity changed during execution")
    o.dump(
        output / "result.json",
        {
            "equal": equal,
            "reference_commit": o.PIN,
            "runtime": o.contract.RUNTIME,
            "sources": config["sources"],
            "closure": config["closure"],
            "manifest_sha256": manifest_hash,
            "artifacts": {"node-models.stdout": o.sha(output / "node-models.stdout")},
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
