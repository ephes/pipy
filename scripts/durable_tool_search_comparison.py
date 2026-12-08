"""Pinned tool-search comparison, phase ``tool-search-v1`` (DE34e): 0 equal,
1 mismatch, 2 invalid.

Over a verified Pi 1.5.0 reference (``durable_pi_comparison.py reference``),
in the pinned Node, this runs Pi's ``search.ts`` over the DE34a ranking cases
(``durable_reference/search_cases.py`` and ``search_capture.mts``) and the
``tool-search.test.ts`` scenarios over the faux provider
(``durable_reference/cases/tool-search.mts``, Memory and SQLite reopened),
and compares both outputs with the committed captures
``tool-search-rank-v1.expected.json`` and ``tool-search-v1.expected.json``.
The native side of each capture is pinned by the manifest's closure:
``tests/durable/test_durable_search.py`` (ranking, with the declared
tokenizer differences of decision 3) and
``tests/durable/test_tool_search_comparison.py`` (the scenarios, with the
declared differences of decision 11), which ``pytest`` runs; this script
attests the Pi side only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "tool_search_reference_parent", ROOT / "scripts/durable_pi_comparison.py"
)
assert spec and spec.loader
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)

FIXTURES = ROOT / "tests/fixtures/durable"
MANIFEST = FIXTURES / "tool-search-v1.manifest.json"
RANK = FIXTURES / "tool-search-rank-v1.expected.json"
SCENARIOS = FIXTURES / "tool-search-v1.expected.json"
CASES = ROOT / "scripts/durable_reference/search_cases.py"
CAPTURE = ROOT / "scripts/durable_reference/search_capture.mts"
DRIVER = ROOT / "scripts/durable_reference/cases/tool-search.mts"
# The driver runs from the snapshot root under this name, removed after.
COPY = "tool-search-v1.mts"
SOURCES = {
    "packages/durable/src/search.ts",
    "packages/durable/src/tool-search/index.ts",
    "packages/durable/src/tool-search/tool-search.ts",
    "packages/durable/src/storage/sqlite/node.ts",
    "packages/durable/test/search.test.ts",
    "packages/durable/test/tool-search.test.ts",
    "packages/durable/test/chat-support.ts",
    "packages/durable/test/harness-support.ts",
    "packages/durable/test/session-support.ts",
    o.RESOLVER,
}
CLOSURE = {
    "scripts/durable_tool_search_comparison.py",
    "scripts/durable_pi_comparison.py",
    "scripts/durable_reference_contract.py",
    "scripts/durable_reference_acceptance.py",
    "scripts/durable_reference/search_cases.py",
    "scripts/durable_reference/search_capture.mts",
    "scripts/durable_reference/cases/tool-search.mts",
    "src/pipy_harness/native/durable/search.py",
    "src/pipy_harness/native/durable/tool_search.py",
    "tests/durable/test_durable_search.py",
    "tests/durable/test_durable_tool_search.py",
    "tests/durable/test_tool_search_comparison.py",
    "tests/durable/test_tool_search_phase.py",
    "tests/fixtures/durable/tool-search-rank-v1.expected.json",
    "tests/fixtures/durable/tool-search-v1.expected.json",
}


def manifest() -> dict[str, Any]:
    config = o.load(MANIFEST)
    o.contract.shape(
        config,
        {"schema_version", "reference_commit", "sources", "closure"},
        "tool-search manifest",
    )
    if (
        type(config["schema_version"]) is not int
        or config["schema_version"] != 1
        or config["reference_commit"] != o.PIN
    ):
        raise o.EvidenceError("Tool-search manifest identity drift")
    o.contract.shape(config["sources"], SOURCES, "tool-search source closure")
    o.contract.shape(config["closure"], CLOSURE, "tool-search native closure")
    for name, digest in config["closure"].items():
        o.contract.digest(digest)
        if o.sha(ROOT / name) != digest:
            raise o.EvidenceError("Tool-search closure drift")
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
        raise o.EvidenceError("Tool-search runtime pin drift")
    o.verify_sources(snapshot, config["sources"])

    cases = execute([sys.executable, "-I", str(CASES)], ROOT, "search-cases")
    (output / "search-cases.json").write_bytes(cases)
    rank = parse(
        execute(
            [
                "node",
                "--import",
                str(snapshot / o.RESOLVER),
                str(CAPTURE),
                str(snapshot),
                str(output / "search-cases.json"),
            ],
            snapshot,
            "node-rank",
        ),
        "ranking",
    )
    driver = snapshot / COPY
    if driver.exists() or driver.is_symlink():
        raise o.EvidenceError("Driver entry already exists in the snapshot")
    shutil.copyfile(DRIVER, driver)
    try:
        scenarios = parse(
            execute(
                [
                    "node",
                    "--import",
                    str(snapshot / o.RESOLVER),
                    str(driver),
                ],
                snapshot,
                "node-scenarios",
            ),
            "scenario",
        )
        if o.sha(driver) != o.sha(DRIVER):
            raise o.EvidenceError("Tool-search driver changed during execution")
    finally:
        driver.unlink()

    rank_equal = same(rank, o.load(RANK))
    scenarios_equal = same(scenarios, o.load(SCENARIOS))
    o.verify_sources(snapshot, config["sources"])
    if manifest() != config or o.sha(MANIFEST) != manifest_hash:
        raise o.EvidenceError("Tool-search identity changed during execution")
    equal = rank_equal and scenarios_equal
    o.dump(
        output / "result.json",
        {
            "equal": equal,
            "rank_equal": rank_equal,
            "scenarios_equal": scenarios_equal,
            "reference_commit": o.PIN,
            "runtime": o.contract.RUNTIME,
            "sources": config["sources"],
            "closure": config["closure"],
            "manifest_sha256": manifest_hash,
            "artifacts": {
                name: o.sha(output / name)
                for name in [
                    "search-cases.json",
                    "node-rank.stdout",
                    "node-scenarios.stdout",
                ]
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
