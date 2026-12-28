"""Pinned telemetry comparison, phase ``telemetry-v1`` (DE39f): 0 equal,
1 mismatch, 2 invalid.

Over a verified Pi 1.12.0 reference (``durable_pi_comparison.py reference``),
in the pinned Node, this runs Pi durable's own ``harness-telemetry``,
``harness-telemetry-options`` and ``harness-reports`` test files with
Vitest and the recording setup file
``durable_reference/telemetry_setup.ts`` (each test's in-memory recorders
and the reports its Harness received), normalizes each test's recording
with ``durable_reference/telemetry_values.py`` and compares the result with
the committed capture ``telemetry-v1.expected.json``. Every test must pass.
The native side is pinned by the manifest's closure:
``tests/durable/test_telemetry_comparison.py`` runs every case's steps on
native (``tests/durable/telemetry_comparison_native.py``) over Memory and
SQLite and compares them with the capture under the per-case declared
differences of ``telemetry-v1.declared.json``, which ``pytest`` runs; this
script attests the Pi side only.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import runpy
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "telemetry_reference_parent", ROOT / "scripts/durable_pi_comparison.py"
)
assert spec and spec.loader
o = importlib.util.module_from_spec(spec)
spec.loader.exec_module(o)

FIXTURES = ROOT / "tests/fixtures/durable"
MANIFEST = FIXTURES / "telemetry-v1.manifest.json"
EXPECTED = FIXTURES / "telemetry-v1.expected.json"
SETUP = ROOT / "scripts/durable_reference/telemetry_setup.ts"
CONFIG = ROOT / "scripts/durable_reference/telemetry.config.ts"
VALUES = ROOT / "scripts/durable_reference/telemetry_values.py"
# Copied into Pi durable's package for the run, removed after.
SETUP_COPY = "packages/durable/test/pipy-telemetry-setup.ts"
CONFIG_COPY = "packages/durable/pipy-telemetry.config.ts"
TEST_FILES = tuple(
    f"test/{name}.test.ts"
    for name in ("harness-telemetry", "harness-telemetry-options", "harness-reports")
)
SOURCES = {
    "packages/durable/src/harness/telemetry.ts",
    "packages/durable/src/harness/harness.ts",
    "packages/durable/src/harness/submissions.ts",
    "packages/durable/src/harness/scheduler.ts",
    "packages/durable/src/harness/tool.ts",
    "packages/durable/src/harness/types.ts",
    "packages/durable/src/session/session.ts",
    "packages/durable/src/types.ts",
    "packages/telemetry/src/index.ts",
    "packages/telemetry/src/memory.ts",
    "packages/telemetry/src/metrics.ts",
    "packages/telemetry/src/noop.ts",
    "packages/telemetry/src/render.ts",
    "packages/telemetry/src/testing/conformance.ts",
    "packages/telemetry/src/testing/index.ts",
    "packages/telemetry/src/testing/types.ts",
    "packages/durable/test/harness-telemetry.test.ts",
    "packages/durable/test/harness-telemetry-options.test.ts",
    "packages/durable/test/harness-reports.test.ts",
    "packages/durable/test/chat-support.ts",
    "packages/durable/test/harness-support.ts",
    "packages/durable/test/session-support.ts",
    "packages/durable/test/task-support.ts",
    "packages/durable/test/setup-document-retention.ts",
    "packages/durable/vitest.config.ts",
    "vitest.base.ts",
}
# The telemetry and report modules native's side of the comparison
# exercises and the product report line; the scenarios reach the whole
# durable package, which the pytest comparison reruns on every change.
NATIVE_MODULES = tuple(
    "src/pipy_harness/native/" + name
    for name in (
        "telemetry/__init__.py",
        "telemetry/memory.py",
        "telemetry/metrics.py",
        "telemetry/noop.py",
        "telemetry/schema.py",
        "telemetry/testing.py",
        "telemetry/types.py",
        "durable/phase_telemetry.py",
        "durable/reports.py",
        "durable/scheduler_reports.py",
        "durable/telemetry.py",
        "durable/telemetry_schema.py",
        "durable/report_lines.py",
    )
)
CLOSURE = {
    "scripts/durable_telemetry_comparison.py",
    "scripts/durable_pi_comparison.py",
    "scripts/durable_reference_contract.py",
    "scripts/durable_reference_acceptance.py",
    "scripts/durable_reference/telemetry_setup.ts",
    "scripts/durable_reference/telemetry.config.ts",
    "scripts/durable_reference/telemetry_values.py",
    *NATIVE_MODULES,
    "tests/durable/telemetry_comparison_native.py",
    "tests/durable/test_telemetry_comparison.py",
    "tests/durable/test_telemetry_phase.py",
    "tests/fixtures/durable/telemetry-v1.expected.json",
    "tests/fixtures/durable/telemetry-v1.declared.json",
}
# 31 tests over the faux provider (a run takes seconds).
TIMEOUT = 600


def values() -> dict[str, Any]:
    return runpy.run_path(str(VALUES))


def manifest() -> dict[str, Any]:
    config = o.load(MANIFEST)
    o.contract.shape(
        config,
        {"schema_version", "reference_commit", "sources", "closure"},
        "telemetry manifest",
    )
    if (
        type(config["schema_version"]) is not int
        or config["schema_version"] != 1
        or config["reference_commit"] != o.PIN
    ):
        raise o.EvidenceError("Telemetry manifest identity drift")
    o.contract.shape(config["sources"], SOURCES, "telemetry source closure")
    o.contract.shape(config["closure"], CLOSURE, "telemetry native closure")
    for name, digest in config["closure"].items():
        o.contract.digest(digest)
        if o.sha(ROOT / name) != digest:
            raise o.EvidenceError("Telemetry closure drift")
    for digest in config["sources"].values():
        o.contract.digest(digest)
    return config


RUNNER = "node_modules/vitest/vitest.mjs"


def _refuse(error: OSError) -> None:
    raise o.EvidenceError("Reference snapshot unreadable") from error


def _files(snapshot: Path) -> set[str]:
    """Every file in the snapshot, each a regular file; a directory the walk
    cannot list refuses. A symlink, to a file or a directory, must resolve
    to an existing entry inside the snapshot, so a symlinked directory's
    files are listed under its target."""
    root = snapshot.resolve()
    found = set()
    for parent, dirs, names in os.walk(snapshot, onerror=_refuse):
        for name in [*dirs, *names]:
            path = Path(parent) / name
            if path.is_symlink():
                target = path.resolve()
                if not target.is_relative_to(root) or not target.exists():
                    raise o.EvidenceError("Reference link escapes the snapshot")
        for name in names:
            if not (Path(parent) / name).is_file():
                raise o.EvidenceError("Reference file is not a regular file")
            found.add(str((Path(parent) / name).relative_to(snapshot)))
    return found


def _evidence(reference: Path) -> None:
    """The reference's evidence outside the snapshot (the receipt,
    inventories, archive, per-case results), before the parent opens any of
    it: regular files and directories the walk lists whole, no links."""
    for parent, dirs, names in os.walk(reference, onerror=_refuse):
        if Path(parent) == reference and "snapshot" in dirs:
            dirs.remove("snapshot")
        for name in [*dirs, *names]:
            path = Path(parent) / name
            if path.is_symlink() or (name in names and not path.is_file()):
                raise o.EvidenceError("Reference evidence must be regular files")


# The auxiliary files the reference runner writes per case
# (``durable_pi_comparison.reference_case``); the parent hashes the names
# its receipt lists, so only these exact names are let through.
AUXILIARY = {
    "tool-recovery-v1": ["database-evidence.json"],
    "env-conformance-v1": ["raw-chunks.json"],
}


# The evidence files read once and held fixed for the parent's attestation.
HELD = ("run.json", "source-sha256.json", "dependency-sha256.json")


def _read(path: Path) -> tuple[Any, str]:
    """A JSON evidence file read once: its value (as the parent's ``load``
    parses it) and the digest of the bytes read."""
    if not path.is_file():
        raise o.EvidenceError("Verified pinned reference required")
    data = path.read_bytes()
    value = json.loads(
        data.decode("utf-8"), object_pairs_hook=o._pairs, parse_constant=o._constant
    )
    o.finite(value)
    return value, hashlib.sha256(data).hexdigest()


class _Held:
    """The parent's module as the attestation sees it, except that the
    evidence already read and checked here is held fixed: ``load`` and
    ``sha`` of those paths return what was checked, whatever the files hold
    by then (so a receipt or inventory replaced after the checks is never
    what the parent uses)."""

    def __init__(self, held: dict[Path, tuple[Any, str]]) -> None:
        self._held = held

    def __getattr__(self, name: str) -> Any:
        return getattr(o, name)

    def load(self, path: Path) -> Any:
        if path in self._held:
            return copy.deepcopy(self._held[path][0])
        return o.load(path)

    def sha(self, path: Path) -> str:
        if path in self._held:
            return self._held[path][1]
        return str(o.sha(path))


def _auxiliary(receipt: Any) -> None:
    """Each case's auxiliary files in the receipt are exactly the runner's
    names, so the parent hashes no path outside the walked evidence."""
    cases = receipt.get("cases") if type(receipt) is dict else None
    if type(cases) is not list or any(
        type(case) is not dict
        or type(case.get("auxiliary_sha256")) is not dict
        or sorted(case["auxiliary_sha256"]) != AUXILIARY.get(case.get("id"), [])
        for case in cases
    ):
        raise o.EvidenceError("Verified pinned reference required")


def _inventory(value: Any) -> dict[str, str]:
    if type(value) is not dict or not all(
        type(item) is str and type(digest) is str for item, digest in value.items()
    ):
        raise o.EvidenceError("Reference inventory incomplete")
    return value


def verified_snapshot(reference: Path, sources: dict[str, str]) -> Path:
    """The snapshot of a pinned reference run, checked in this order.

    The evidence outside the snapshot is walked: regular files and
    directories only, no links, every directory listable. The snapshot is a
    directory, not a link. The receipt and the two inventories are read
    once and held fixed for everything after. The snapshot is walked: every
    directory listable, every symlink inside it, every file regular, and the
    source, dependency and adapter inventories list exactly those files.
    Then the content, before the parent reads it: the parent manifest's
    pinned sources (``package-lock.json`` included), the pinned Pi sources
    and the Vitest runner listed, every listed file at its digest. Then the
    run: each case's auxiliary files exactly the runner's names, the
    parent's own attestation over the held receipt and inventories (the
    run's identity, every case's result and evidence, the archive,
    adapters, installed dependencies), the receipt's schema (the integer
    2) and the held inventories' digests in the receipt.

    Limits: the installed dependencies' files are bound to the run that
    installed them (``npm ci`` from the pinned lockfile, its inventory's
    digest in the receipt), not to a digest pinned here, since the
    installation is platform-specific; and the reference directory is the
    operator's own output of the pinned runner, not changed while the
    phase runs (files other than the held ones are read again by the
    parent)."""

    reference = reference.resolve()
    snapshot = reference / "snapshot"
    if snapshot.is_symlink() or not snapshot.is_dir():
        raise o.EvidenceError("Reference snapshot must be a directory")
    _evidence(reference)
    held = {reference / name: _read(reference / name) for name in HELD}
    receipt = held[reference / "run.json"][0]
    source = _inventory(held[reference / "source-sha256.json"][0])
    dependency = _inventory(held[reference / "dependency-sha256.json"][0])
    parent = o.manifest()
    pinned = parent["reference"]["source_sha256"]
    adapters = {
        entry["destination"]: entry["sha256"] for entry in parent["adapters"].values()
    }
    if (
        _files(snapshot) != set(source) | set(dependency) | set(adapters)
        or any(source.get(name) != digest for name, digest in pinned.items())
        or any(source.get(name) != digest for name, digest in sources.items())
        or RUNNER not in dependency
    ):
        raise o.EvidenceError("Reference inventory incomplete")
    for inventory in (source, dependency, adapters):
        o.verify_sources(snapshot, inventory)
    _auxiliary(receipt)
    o.acceptance.attest_reference(_Held(held), reference, parent, o.FIXTURES)
    version = receipt.get("schema_version")
    if type(version) is not int or version != 2:
        raise o.EvidenceError("Verified pinned reference required")
    for name, field in [
        ("source-sha256.json", "source_inventory_sha256"),
        ("dependency-sha256.json", "dependency_inventory_sha256"),
    ]:
        if held[reference / name][1] != receipt.get(field):
            raise o.EvidenceError("Reference inventory changed")
    return snapshot


def _string_map(value: Any) -> bool:
    return type(value) is dict and all(type(v) is str for v in value.values())


def _attributes(value: Any) -> bool:
    return type(value) is dict and all(
        type(v) in (str, int, float, bool) for v in value.values()
    )


def _span(value: Any) -> bool:
    return (
        type(value) is dict
        and set(value)
        == {
            "id",
            "parentId",
            "context",
            "parentContext",
            "links",
            "name",
            "attributes",
            "events",
            "status",
            "settled",
        }
        and type(value["name"]) is str
        and _string_map(value["context"])
        and (value["parentContext"] is None or _string_map(value["parentContext"]))
        and type(value["links"]) is list
        and all(
            type(link) is dict
            and set(link) == {"context", "attributes"}
            and _string_map(link["context"])
            and _attributes(link["attributes"])
            for link in value["links"]
        )
        and _attributes(value["attributes"])
        and type(value["events"]) is list
        and all(
            type(event) is dict
            and set(event) == {"name", "attributes"}
            and type(event["name"]) is str
            and _attributes(event["attributes"])
            for event in value["events"]
        )
        and type(value["status"]) is dict
        and value["status"].get("status") in ("ok", "error")
        and type(value["settled"]) is bool
    )


def _metric(value: Any) -> bool:
    return (
        type(value) is dict
        and set(value) == {"kind", "name", "value", "attributes"}
        and value["kind"] in ("counter", "upDownCounter", "histogram")
        and type(value["name"]) is str
        and type(value["value"]) in (int, float)
        and _attributes(value["attributes"])
    )


def _line(value: Any) -> bool:
    return (
        type(value) is dict
        and set(value) == {"file", "name", "recorders", "reports"}
        and type(value["file"]) is str
        and type(value["name"]) is str
        and type(value["recorders"]) is list
        and all(
            type(r) is dict
            and set(r) == {"spans", "metrics"}
            and type(r["spans"]) is list
            and all(_span(s) for s in r["spans"])
            and type(r["metrics"]) is list
            and all(_metric(m) for m in r["metrics"])
            for r in value["recorders"]
        )
        and type(value["reports"]) is list
        and all(
            type(report) is dict
            and type(report.get("kind")) is str
            and type(report.get("error")) is str
            for report in value["reports"]
        )
    )


def _identities(report: Any, package: Path) -> list[tuple[str, str]]:
    """Each Pi test of the Vitest report as (file, title): every pinned
    file of ``package`` (the snapshot's ``packages/durable``) once, each with
    at least one test, every test passed."""
    files = report["testResults"]
    expected = []
    for test_file in TEST_FILES:
        target = (package / test_file).resolve()
        (found,) = [f for f in files if Path(f["name"]).resolve() == target]
        if found["status"] != "passed" or not found["assertionResults"]:
            raise o.EvidenceError("Invalid telemetry output")
        for test in found["assertionResults"]:
            if test["status"] != "passed" or type(test["title"]) is not str:
                raise o.EvidenceError("Invalid telemetry output")
            expected.append((test_file, test["title"]))
    if (
        report["success"] is not True
        or len(files) != len(TEST_FILES)
        or len(set(expected)) != len(expected)
    ):
        raise o.EvidenceError("Invalid telemetry output")
    return expected


def parse(capture: bytes, results: bytes, package: Path) -> dict[str, Any]:
    """Pi's normalized cases, refused unless every test of the three files
    passed and recorded exactly one line under its own file and title.

    Every failure to decode or check them, a shape the checks did not
    foresee or nesting too deep to walk included, is this refusal (exit 2),
    never a crash."""

    v = values()
    try:
        report = json.loads(results, object_pairs_hook=o._pairs)
        expected = _identities(report, package)
        lines = [
            json.loads(line, object_pairs_hook=o._pairs, parse_constant=o._constant)
            for line in capture.decode().splitlines()
        ]
        if not all(_line(line) for line in lines) or sorted(
            (line["file"], line["name"]) for line in lines
        ) != sorted(expected):
            raise o.EvidenceError("Invalid telemetry output")
        cases: dict[str, Any] = {}
        for line in lines:
            o.finite(line)
            name = v["case_name"](line["file"], line["name"])
            if name in cases:
                raise o.EvidenceError("Invalid telemetry output")
            cases[name] = v["normalize"](line)
    except o.EvidenceError:
        raise
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
        UnicodeDecodeError,
    ) as error:
        raise o.EvidenceError("Invalid telemetry output") from error
    return dict(sorted(cases.items()))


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

    version = o.run(
        ["node", "--version"], snapshot, output, "node-version", env, timeout=120
    )
    node = version.decode().strip()
    if node != o.contract.RUNTIME["node"]:
        raise o.EvidenceError("Telemetry runtime pin drift")
    o.verify_sources(snapshot, config["sources"])
    copies = [(SETUP, snapshot / SETUP_COPY), (CONFIG, snapshot / CONFIG_COPY)]
    capture, results = output / "capture.jsonl", output / "vitest.json"
    child = {
        **env,
        "PIPY_TELEMETRY_CAPTURE": str(capture),
        "PIPY_TELEMETRY_CACHE": str(output / "vite-cache"),
    }
    staged: list[Path] = []
    try:
        for source, target in copies:
            # Exclusive: a concurrent run or a leftover refuses this one,
            # which removes only the files it created.
            try:
                with target.open("xb") as handle:
                    staged.append(target)
                    handle.write(source.read_bytes())
            except FileExistsError:
                raise o.EvidenceError("Telemetry driver already in the snapshot")
        o.run(
            [
                "node",
                str(snapshot / "node_modules/vitest/vitest.mjs"),
                "run",
                "--config",
                Path(CONFIG_COPY).name,
                # No bundled config file written into node_modules.
                "--configLoader",
                "runner",
                "--no-file-parallelism",
                "--reporter=json",
                f"--outputFile={results}",
                *TEST_FILES,
            ],
            snapshot / "packages/durable",
            output,
            "node-telemetry",
            child,
            timeout=TIMEOUT,
        )
    finally:
        for target in staged:
            target.unlink(missing_ok=True)
    cases = parse(
        capture.read_bytes(), results.read_bytes(), snapshot / "packages/durable"
    )
    captured = {"pin": o.PIN, "node": node, "cases": cases}
    o.dump(output / "capture.json", captured)
    equal = same(captured, o.load(EXPECTED))
    o.verify_sources(snapshot, config["sources"])
    if manifest() != config or o.sha(MANIFEST) != manifest_hash:
        raise o.EvidenceError("Telemetry identity changed during execution")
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
                for name in ("capture.jsonl", "vitest.json", "capture.json")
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
