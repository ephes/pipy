"""Measure selected model cases in a verified Pi reference snapshot."""

import argparse
import json
import re
import shutil
import tempfile
from pathlib import Path

import durable_pi_comparison as oracle

CASES = {
    "model-identity": ("forwards model identity and keeps the Models receiver",),
    "answer-thinking": (
        "records the requested thinking level on answers, streamed and polled",
    ),
    "request-interruption": (
        "ends the run at once when retries are disabled",
        "resends after a clean close: a close is not a crash",
    ),
    "uncharged-sleep": (
        "does not charge a generation that sleeps in a retry or waits for its tools",
    ),
}
ADAPTERS = Path(__file__).parent / "durable_reference"


def matches_fixture(case: str, actual: list) -> bool:
    expected = oracle.load(oracle.FIXTURES / f"{case}.expected.json")
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def run(case: str, reference: Path, output: Path) -> int:
    snapshot = reference.resolve() / "snapshot"
    receipt = oracle.load(reference / "run.json")
    if (
        receipt["status"] != "reference-verified"
        or receipt["reference"] != oracle.manifest()["reference"]
        or receipt["runtime"] != oracle.contract.RUNTIME
    ):
        raise oracle.EvidenceError("Verified pinned reference required")
    for filename, field in [
        ("source-sha256.json", "source_inventory_sha256"),
        ("dependency-sha256.json", "dependency_inventory_sha256"),
    ]:
        inventory = reference / filename
        if oracle.sha(inventory) != receipt[field]:
            raise oracle.EvidenceError("Reference inventory changed")
        oracle.verify_sources(snapshot, oracle.load(inventory))

    output = output.resolve()
    output.mkdir(mode=0o700, exist_ok=False)
    env = oracle.child_env(output)
    package = snapshot / "packages/durable"
    version = oracle.run(["node", "--version"], package, output, "node", env)
    if version.decode().strip() != oracle.contract.RUNTIME["node"]:
        raise oracle.EvidenceError("Node version drift")
    observed = output / "observed.jsonl"
    env["PIPY_OBSERVATIONS"] = str(observed)
    with tempfile.TemporaryDirectory(dir=package / "test") as directory:
        suite = Path(directory) / f"{case}.test.mts"
        config = Path(directory) / "vitest.config.mts"
        shutil.copyfile(ADAPTERS / "cases" / f"{case}.mts", suite)
        shutil.copyfile(ADAPTERS / "model-case.config.mts", config)
        oracle.run(
            [
                "node",
                "--import",
                str(snapshot / oracle.RESOLVER),
                str(snapshot / "node_modules/vitest/vitest.mjs"),
                "run",
                "--maxWorkers=1",
                "--config",
                str(config),
                str(suite),
                "-t",
                "(?:" + "|".join(map(re.escape, CASES[case])) + ")$",
            ],
            package,
            output,
            "vitest",
            env,
        )

    actual = [json.loads(line) for line in observed.read_text().splitlines()]
    return int(not matches_fixture(case, actual))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.case, args.reference, args.output))
