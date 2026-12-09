"""Pinned JSONL storage comparison, phase ``storage-jsonl-v1`` (DE40e):
0 equal, 1 mismatch, 2 invalid.

Over a verified Pi 1.5.0 reference (``durable_pi_comparison.py reference``),
in the pinned Node, this runs Pi's ``JsonlStorage`` with
``durable_reference/jsonl_storage_capture.mts`` over the cases of
``durable_reference/jsonl_storage_cases.py`` (Pi ``jsonl-storage.test.ts``'s
publication, recovery and batch cases as steps, decision 16's task
histories, the values outside decision 2's shared subset and one corrupt line
per parser message), once in fresh directories and once over the
directories native wrote (``storage-jsonl-v1.native.json``), and compares the
output with the committed capture ``storage-jsonl-v1.expected.json``. The
native side is pinned by the manifest's closure:
``tests/durable/test_jsonl_storage_comparison.py`` runs every case on native,
opens Pi's directories with native and compares all three views with Pi's
run under the declared differences of ``storage-jsonl-v1.declared.json``,
which ``pytest`` runs; this script attests the Pi side only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import runpy
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "storage_jsonl_reference_parent", ROOT / "scripts/durable_pi_comparison.py"
)
assert spec and spec.loader
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)

FIXTURES = ROOT / "tests/fixtures/durable"
MANIFEST = FIXTURES / "storage-jsonl-v1.manifest.json"
EXPECTED = FIXTURES / "storage-jsonl-v1.expected.json"
NATIVE = FIXTURES / "storage-jsonl-v1.native.json"
CAPTURE = ROOT / "scripts/durable_reference/jsonl_storage_capture.mts"
CASES = ROOT / "scripts/durable_reference/jsonl_storage_cases.py"
SOURCES = {
    "packages/durable/src/storage/jsonl/storage.ts",
    "packages/durable/src/storage/jsonl/index.ts",
    "packages/durable/src/storage/jsonl/node.ts",
    "packages/durable/src/storage/memory.ts",
    "packages/durable/src/testing/storage-conformance.ts",
    "packages/durable/src/testing/commit-writes.ts",
    "packages/durable/src/env/index.ts",
    "packages/durable/src/env/node.ts",
    "packages/durable/src/ids.ts",
    "packages/durable/src/types.ts",
    "packages/durable/test/jsonl-storage.test.ts",
    "packages/chord/src/context/index.ts",
    o.RESOLVER,
}
# Every repository module the two JSONL modules import, transitively and in
# either spelling (tests/durable/test_storage_jsonl_phase.py derives the set;
# the ancestor packages' __init__ modules, the product's facade, are not
# followed).
NATIVE_MODULES = tuple(
    "src/pipy_harness/native/" + name
    for name in (
        "agent/identity.py",
        "agent/json_values.py",
        "durable/__init__.py",
        "durable/bash_guard.py",
        "durable/codec.py",
        "durable/delta_ops.py",
        "durable/env/__init__.py",
        "durable/env/decode.py",
        "durable/env/launch.py",
        "durable/env/line_scan.py",
        "durable/env/list_files.py",
        "durable/env/local.py",
        "durable/env/local_shell.py",
        "durable/env/local_watch.py",
        "durable/env/results.py",
        "durable/env/types.py",
        "durable/jsonl.py",
        "durable/jsonl_format.py",
        "durable/memory.py",
        "durable/ownership.py",
        "durable/records.py",
        "durable/sqlite.py",
        "durable/sqlite_connection.py",
        "durable/sqlite_schema.py",
        "durable/storage.py",
        "tools/fs_errors.py",
        "tools/glob_match.py",
        "tools/ignore_walk.py",
    )
)
CLOSURE = {
    "scripts/durable_storage_jsonl_comparison.py",
    "scripts/durable_pi_comparison.py",
    "scripts/durable_reference_contract.py",
    "scripts/durable_reference_acceptance.py",
    "scripts/durable_reference/jsonl_storage_capture.mts",
    "scripts/durable_reference/jsonl_storage_cases.py",
    *NATIVE_MODULES,
    "tests/durable/jsonl_storage_runner.py",
    "tests/durable/test_jsonl_storage_comparison.py",
    "tests/durable/test_storage_jsonl_phase.py",
    "tests/fixtures/durable/storage-jsonl-v1.expected.json",
    "tests/fixtures/durable/storage-jsonl-v1.native.json",
    "tests/fixtures/durable/storage-jsonl-v1.declared.json",
}
# About a hundred cases, each a few file operations (a run takes seconds).
TIMEOUT = 600


def manifest() -> dict[str, Any]:
    config = o.load(MANIFEST)
    o.contract.shape(
        config,
        {"schema_version", "reference_commit", "sources", "closure"},
        "storage-jsonl manifest",
    )
    if (
        type(config["schema_version"]) is not int
        or config["schema_version"] != 1
        or config["reference_commit"] != o.PIN
    ):
        raise o.EvidenceError("Storage-jsonl manifest identity drift")
    o.contract.shape(config["sources"], SOURCES, "storage-jsonl source closure")
    o.contract.shape(config["closure"], CLOSURE, "storage-jsonl native closure")
    for name, digest in config["closure"].items():
        o.contract.digest(digest)
        if o.sha(ROOT / name) != digest:
            raise o.EvidenceError("Storage-jsonl closure drift")
    for digest in config["sources"].values():
        o.contract.digest(digest)
    return config


def verified_snapshot(reference: Path) -> Path:
    """The snapshot of a verified pinned reference run: its receipt, runtime
    and inventories."""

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


def parse(raw: bytes, steps: dict[str, Any], native: Any) -> Any:
    """Pi's output, refused unless it is a complete capture of ``steps``.

    Every failure to decode or check it, a shape the checks did not foresee
    or nesting too deep to walk included, is this refusal (exit 2), never a
    crash."""

    try:
        value = json.loads(raw, object_pairs_hook=o._pairs, parse_constant=o._constant)
        o.finite(value)
        complete = _capture(value, steps, native)
    except o.EvidenceError:
        raise
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
    ) as error:
        raise o.EvidenceError("Invalid storage-jsonl output") from error
    if not complete:
        raise o.EvidenceError("Invalid storage-jsonl output")
    return value


def _files(value: Any) -> bool:
    return type(value) is dict and all(
        type(content) is str
        or (
            type(content) is dict
            and set(content) == {"hex"}
            and type(content["hex"]) is str
        )
        for content in value.values()
    )


def _error(value: Any, *extra: str) -> bool:
    return (
        type(value) is dict
        and set(value) == {"error", "message", *extra}
        and type(value["error"]) is str
        and type(value["message"]) is str
    )


def _receipts(value: Any) -> bool:
    return type(value) is list and all(
        type(receipt) is list
        and len(receipt) == 2
        and all(type(number) is int for number in receipt)
        for receipt in value
    )


def _committed(value: Any) -> bool:
    if type(value) is not dict or not _receipts(value.get("receipts")):
        return False
    if "error" in value:
        return _error(value, "receipts")
    return (
        set(value) == {"stored", "refused", "receipts"}
        and type(value["stored"]) is int
        and type(value["refused"]) is bool
    )


def _record(value: Any, step: dict[str, Any]) -> bool:
    """The record the driver writes for ``step``: every field it always
    writes for that kind of step, and no other."""

    if type(value) is not dict:
        return False
    ops = value.get("ops")
    if type(ops) is not list or not all(type(op) is str for op in ops):
        return False
    fields = set(value) - {"ops"}
    outcome = value.get("outcome")
    kind = step["do"]
    if kind == "open":
        return (
            fields == {"before", "outcome"}
            and _files(value["before"])
            and (outcome == "ok" or _error(outcome))
        )
    if kind == "files":
        return fields == {"files"} and _files(value["files"])
    if kind == "commit":
        return fields == {"outcome"} and (outcome == "unopened" or _committed(outcome))
    if kind == "read":
        if fields == {"value"}:
            return type(value["value"]) in (str, type(None))
        return fields == {"outcome"} and (outcome == "unopened" or _error(outcome))
    return not fields


def _records(value: Any, steps: list[dict[str, Any]]) -> bool:
    return (
        type(value) is list
        and len(value) == len(steps)
        and all(
            _record(record, step) for record, step in zip(value, steps, strict=True)
        )
    )


def _segments(steps: list[dict[str, Any]], records: list[Any]) -> list[tuple[int, int]]:
    """From each ``open`` over a non-empty directory to the next ``open``
    (``tests/durable/jsonl_storage_runner.py``'s ``segments``)."""

    opens = [index for index, step in enumerate(steps) if step["do"] == "open"]
    ends = [*opens[1:], len(steps)]
    return [
        (start, end)
        for start, end in zip(opens, ends, strict=True)
        if records[start]["before"]
    ]


def _capture(value: Any, steps: dict[str, Any], native: Any) -> bool:
    """The Pi driver's output for exactly these cases: its pin and Node
    version, one record per step of each case and, per case, one run per
    native directory (keyed by the index of its ``open`` step) over exactly
    the steps up to the next ``open``."""

    if type(value) is not dict or set(value) != {"pin", "node", "cases", "onNative"}:
        return False
    cases, runs = value["cases"], value["onNative"]
    if (
        value["pin"] != o.PIN
        or value["node"] != o.contract.RUNTIME["node"]
        or type(cases) is not dict
        or type(runs) is not dict
        or list(cases) != list(steps)
        or set(runs) != set(steps)
    ):
        return False
    for name, case in steps.items():
        if not _records(cases[name], case) or type(runs[name]) is not dict:
            return False
        expected = _segments(case, native["cases"][name])
        if set(runs[name]) != {str(start) for start, _ in expected}:
            return False
        for start, end in expected:
            if not _records(runs[name][str(start)], case[start:end]):
                return False
    return True


def same(left: Any, right: Any) -> bool:
    """Exact JSON equality with the order of lists (steps, operations), types
    included (never bool/int coercion)."""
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
        raise o.EvidenceError("Storage-jsonl runtime pin drift")
    o.verify_sources(snapshot, config["sources"])
    steps = runpy.run_path(str(CASES))["cases"]()
    native = o.load(NATIVE)
    cases = output / "cases.json"
    cases.write_text(json.dumps(steps))
    captured = parse(
        o.run(
            [
                "node",
                "--import",
                str(snapshot / o.RESOLVER),
                str(CAPTURE),
                str(snapshot),
                str(cases),
                str(NATIVE),
            ],
            snapshot,
            output,
            "node-storage-jsonl",
            env,
            timeout=TIMEOUT,
        ),
        steps,
        native,
    )
    equal = same(captured, o.load(EXPECTED))
    o.verify_sources(snapshot, config["sources"])
    if manifest() != config or o.sha(MANIFEST) != manifest_hash:
        raise o.EvidenceError("Storage-jsonl identity changed during execution")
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
                "cases.json": o.sha(cases),
                "node-storage-jsonl.stdout": o.sha(
                    output / "node-storage-jsonl.stdout"
                ),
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
    except Exception as error:  # noqa: BLE001 - only a mismatch exits 1
        # 1 means Pi's output differs from the capture; anything that kept
        # the comparison from completing is invalid input, never a mismatch.
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
