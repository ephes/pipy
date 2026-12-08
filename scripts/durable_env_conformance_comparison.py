"""Pinned environment conformance comparison, phase ``env-conformance-suite-v1``
(DE32b7): 0 equal, 1 mismatch, 2 invalid.

Over a verified Pi 1.5.0 reference (``durable_pi_comparison.py reference``),
in the pinned Node, this runs Pi's ``createEnvConformance`` with
``durable_reference/env_conformance_capture.mts``: the inventory of every
case (symbolic links and listing on) and the two POSIX registrations of
``env-node-conformance.test.ts`` on ``NodeExecutionEnv`` (the default
watcher and polling every 100 ms), each case with Vitest's ``expect``
through Pi's ``createExpectAssertions``. It compares the output with the
committed capture ``env-conformance-suite-v1.expected.json``. The native side
is pinned by the manifest's closure:
``tests/durable/test_env_conformance_comparison.py`` runs the native port
of every case on both native adapters and compares each case with Pi's
outcome, with the declared differences of its docstring, which ``pytest``
runs; this script attests the Pi side only.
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
    "env_conformance_reference_parent", ROOT / "scripts/durable_pi_comparison.py"
)
assert spec and spec.loader
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)

FIXTURES = ROOT / "tests/fixtures/durable"
MANIFEST = FIXTURES / "env-conformance-suite-v1.manifest.json"
EXPECTED = FIXTURES / "env-conformance-suite-v1.expected.json"
CAPTURE = ROOT / "scripts/durable_reference/env_conformance_capture.mts"
SOURCES = {
    "packages/durable/src/testing/env-conformance.ts",
    "packages/durable/src/testing/assertions.ts",
    "packages/durable/src/testing/types.ts",
    "packages/durable/src/env/index.ts",
    "packages/durable/src/env/node.ts",
    "packages/durable/src/env/node-watch.ts",
    "packages/durable/src/env/decode.ts",
    "packages/durable/src/env/line-scan.ts",
    "packages/durable/test/env-node-conformance.test.ts",
    "packages/chord/src/context/index.ts",
    o.RESOLVER,
}
_ENV = "src/pipy_harness/native/durable/env/"
ENV_MODULES = (
    "__init__.py",
    "decode.py",
    "launch.py",
    "line_scan.py",
    "list_files.py",
    "local.py",
    "local_shell.py",
    "local_watch.py",
    "output_window.py",
    "remote.py",
    "remote_server.py",
    "remote_wire.py",
    "results.py",
    "types.py",
)
CLOSURE = {
    "scripts/durable_env_conformance_comparison.py",
    "scripts/durable_pi_comparison.py",
    "scripts/durable_reference_contract.py",
    "scripts/durable_reference_acceptance.py",
    "scripts/durable_reference/env_conformance_capture.mts",
    *(_ENV + name for name in ENV_MODULES),
    "tests/durable/env_conformance.py",
    "tests/durable/test_env_conformance_comparison.py",
    "tests/durable/test_env_conformance_phase.py",
    "tests/fixtures/durable/env-conformance-suite-v1.expected.json",
}
# The whole capture: two registrations of nine watch cases, each of which
# Pi allows 30 s, and the quick cases (a run takes seconds).
TIMEOUT = 600


def manifest() -> dict[str, Any]:
    config = o.load(MANIFEST)
    o.contract.shape(
        config,
        {"schema_version", "reference_commit", "sources", "closure"},
        "env-conformance manifest",
    )
    if (
        type(config["schema_version"]) is not int
        or config["schema_version"] != 1
        or config["reference_commit"] != o.PIN
    ):
        raise o.EvidenceError("Env-conformance manifest identity drift")
    o.contract.shape(config["sources"], SOURCES, "env-conformance source closure")
    o.contract.shape(config["closure"], CLOSURE, "env-conformance native closure")
    for name, digest in config["closure"].items():
        o.contract.digest(digest)
        if o.sha(ROOT / name) != digest:
            raise o.EvidenceError("Env-conformance closure drift")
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


def parse(raw: bytes) -> Any:
    try:
        value = json.loads(raw, object_pairs_hook=o._pairs, parse_constant=o._constant)
    except ValueError as error:
        raise o.EvidenceError("Invalid env-conformance output") from error
    o.finite(value)
    return value


def same(left: Any, right: Any) -> bool:
    """Exact JSON equality with the order of lists (Pi's case order),
    types included (never bool/int coercion)."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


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

    version = o.run(
        ["node", "--version"], snapshot, output, "node-version", env, timeout=120
    )
    if version.decode().strip() != o.contract.RUNTIME["node"]:
        raise o.EvidenceError("Env-conformance runtime pin drift")
    o.verify_sources(snapshot, config["sources"])
    captured = parse(
        o.run(
            [
                "node",
                "--import",
                str(snapshot / o.RESOLVER),
                str(CAPTURE),
                str(snapshot),
            ],
            snapshot,
            output,
            "node-env-conformance",
            env,
            timeout=TIMEOUT,
        )
    )
    equal = same(captured, o.load(EXPECTED))
    o.verify_sources(snapshot, config["sources"])
    if manifest() != config or o.sha(MANIFEST) != manifest_hash:
        raise o.EvidenceError("Env-conformance identity changed during execution")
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
                "node-env-conformance.stdout": o.sha(
                    output / "node-env-conformance.stdout"
                )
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
