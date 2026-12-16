"""Actual completed producer and schema-valid semantic rejection controls."""

import asyncio
import copy
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "completed_comparison", ROOT / "scripts/durable_completed_comparison.py"
)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


@pytest.fixture(scope="module")
def native_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("completed-common")
    return asyncio.run(m.native(root / "stores")), root


def test_actual_completed_watch_facts_and_saved_order(native_run):
    trace, _ = native_run
    observed = m.v.decode(trace["cases"][0]["observed"])
    assert observed["result_names"] == ["keyed", "unavailable", "later"]
    assert observed["roles"] == [
        "user",
        "assistant",
        "toolResult",
        "toolResult",
        "toolResult",
        "assistant",
    ]
    assert observed["provider_calls"] == observed["tool_calls"] == 2
    assert observed["usage"]["totalTokens"] == 60
    assert all(
        observed[key]
        for key in (
            "completed",
            "automatic",
            "independent",
            "isolation",
            "reconnect",
            "stop",
            "effects_unchanged",
            "usage_once",
        )
    )


@pytest.mark.parametrize("name", m.MUTANTS)
def test_semantic_mutants_are_valid_and_mismatch(native_run, name):
    actual, _ = native_run
    changed = m.mutate(actual, name)
    m.trace(changed)
    assert m.compare(actual, changed) == 1


def test_actual_faulted_task_record_cannot_project_as_completed(native_run):
    actual, root = native_run
    raw = m.d.load(root / "native-records/sqlite/completed.json")
    owner = next(row for row in raw["tasks"] if row["kind"] == "pi.generation")
    owner["state"] = {
        "status": "terminal",
        "outcome": {"status": "faulted", "error": {"message": "synthetic fault"}},
    }
    from pipy_harness.native.durable.records import TaskRecord

    TaskRecord(owner)  # A genuine schema-valid raw task, not a projected bool edit.
    projected = m.project(m.recipe()["cases"][0], raw)
    assert not projected["completed"]
    changed = copy.deepcopy(actual)
    changed["cases"][0]["observed"] = m.v.encode(projected)
    assert m.compare(actual, changed) == 1


def test_actual_aggregate_doubling_without_settlement_change_fails(native_run):
    actual, root = native_run
    raw = m.d.load(root / "native-records/sqlite/completed.json")
    settlements = copy.deepcopy(raw["retained"]["usage"]["settlements"])
    raw["retained"]["usage"]["models"]["openai/gpt-test"]["totalTokens"] *= 2
    assert raw["retained"]["usage"]["settlements"] == settlements
    projected = m.project(m.recipe()["cases"][0], raw)
    assert not projected["usage_once"]
    changed = copy.deepcopy(actual)
    changed["cases"][0]["observed"] = m.v.encode(projected)
    assert m.compare(actual, changed) == 1


def test_root_relative_artifact_exclusions_retain_nested_results(tmp_path):
    for name in ("mutants", "stores"):
        (tmp_path / name).mkdir()
    for name in (
        "result.json",
        "input.json",
        "mutants/result.json",
        "stores/session.sqlite",
    ):
        (tmp_path / name).write_text(name)
    assert set(m.artifact_hashes(tmp_path)) == {"input.json", "mutants/result.json"}
    nested = tmp_path / "stores/phase"
    nested.mkdir()
    (nested / "input.json").write_text("retained despite ancestor stores")
    assert set(m.artifact_hashes(nested)) == {"input.json"}


def test_malformed_body_is_invalid():
    with pytest.raises(m.o.EvidenceError):
        m.trace({})


FRESH_NATIVE_MAP = r"""
import asyncio, json, sys
from pathlib import Path
root, role, scratch = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
sys.path.insert(0, str(root / "scripts"))
import durable_completed_comparison as comparison
if role == "producer":
    asyncio.run(comparison.native(scratch / "stores"))
sys.stdout.write(json.dumps(comparison.native_modules()))
"""


def _fresh_native_maps(tmp_path):
    # The run records its modules after the native run; attest() runs in a
    # fresh process that only imports the phase script (DE45h3-F1).
    maps = {}
    for role in ("producer", "pure-import"):
        scratch = tmp_path / role
        scratch.mkdir(parents=True)
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                FRESH_NATIVE_MAP,
                str(ROOT),
                role,
                str(scratch),
            ],
            cwd=scratch,
            capture_output=True,
            check=True,
            timeout=240,
        )
        maps[role] = json.loads(done.stdout)
    return maps["producer"], maps["pure-import"]


LAZY = "src/pipy_harness/native/local_shell_record.py"


class ReachedReceipts(Exception):
    pass


def _attest_folder(tmp_path, monkeypatch, recorded):
    # attest() with the checks before the native inventory stubbed: they
    # need a full Pi acceptance run. The inventory check runs for real.
    acceptance = tmp_path / "acceptance"
    snapshot = acceptance / "reference/snapshot"
    snapshot.mkdir(parents=True)
    shutil.copyfile(m.DRIVER, snapshot / m.DESTINATION)
    m.d.dump(acceptance / "acceptance.json", {"execution_id": "parent"})
    m.d.dump(acceptance / "reference/source-sha256.json", {})
    folder = tmp_path / "completed"
    (folder / "processes").mkdir(parents=True)
    for name in ("observed", "native", "native-exact", "resolutions"):
        m.d.dump(folder / (name + ".json"), {})
    m.d.dump(folder / "input.json", {"cases": []})
    m.d.dump(folder / "processes/node-version.json", {})
    m.d.dump(
        folder / "result.json",
        {
            "schema_version": 1,
            "phase": m.PHASE,
            "status": "PASS",
            "parent_execution_id": "parent",
            "parent_acceptance_sha256": m.o.sha(acceptance / "acceptance.json"),
            "manifest_sha256": m.o.sha(m.MANIFEST),
            "native_backends": m.BACKENDS,
            "comparison_profile": m.COMPARISON_PROFILE,
            "cases": len(m.CASES),
            "mutants": [],
            "invalid_exit": 2,
            "fresh_reference_bootstrap": False,
            "scheduler": True,
            "number_profile": m.NUMBER_PROFILE,
            "execution_id": "00000000-0000-4000-8000-000000000000",
            "module_sha256": {},
            "native_module_sha256": recorded,
            "artifacts_sha256": {},
        },
    )
    monkeypatch.setattr(m, "configuration", lambda: {"reference_sources": {}})
    monkeypatch.setattr(m.v.artifacts, "attest", lambda *args: None)
    monkeypatch.setattr(
        m.o.acceptance, "attest_reference", lambda *args: {"installed_dependencies": {}}
    )
    monkeypatch.setattr(m.o, "verify_sources", lambda *args: None)
    monkeypatch.setattr(m.o, "verify_resolutions", lambda *args: {})
    monkeypatch.setattr(m.o, "module_dependencies", lambda *args: None)
    monkeypatch.setattr(m, "artifact_hashes", lambda folder: {})
    monkeypatch.setattr(m, "compare", lambda reference, actual: 0)
    monkeypatch.setattr(m, "recipe", lambda: {"cases": []})
    monkeypatch.setattr(m, "trace", lambda value: value)
    monkeypatch.setattr(m, "MUTANTS", ())

    def reached(*args):
        raise ReachedReceipts

    monkeypatch.setattr(m, "process_identity", reached)
    return folder, acceptance


def test_fresh_attest_accepts_the_runs_lazy_local_shell_record(tmp_path, monkeypatch):
    # DE45h3-F1: DE44zl imports local_shell_record lazily, so the completed
    # run records one module more than a fresh attesting process loads, and
    # attest() refused the run ("Completed native producer drift"). The
    # lazily imported producer module is part of the attested set; attest()
    # itself runs here, with the fresh process's loaded map.
    producer, pure = _fresh_native_maps(tmp_path / "maps")
    assert LAZY in producer and LAZY not in pure
    assert all(producer.get(name) == digest for name, digest in pure.items())
    monkeypatch.setattr(m, "native_modules", lambda: dict(pure))
    folder, acceptance = _attest_folder(tmp_path / "good", monkeypatch, producer)
    with pytest.raises(ReachedReceipts):
        m.attest(folder, acceptance)
    # A module the attesting process loaded but the record lacks, a lazy
    # module with other bytes, and an entry outside the closure still fail.
    dropped = sorted(pure)[0]
    for name, broken, reason in (
        (
            "missing",
            {k: v for k, v in producer.items() if k != dropped},
            "native producer drift",
        ),
        ("drifted", {**producer, LAZY: "0" * 64}, "drifted"),
        ("outside", {**producer, "src/pipy_harness/outside.py": "0" * 64}, "unlisted"),
    ):
        folder, acceptance = _attest_folder(tmp_path / name, monkeypatch, broken)
        with pytest.raises(m.o.EvidenceError, match=reason):
            m.attest(folder, acceptance)


def test_shared_producer_check_refuses_what_the_run_cannot_have_imported():
    # The shared check of the checkpoint, generation, tool and completed
    # phases (DE45h4): only pipy_harness source modules of the closure, with
    # their current bytes, may join the record.
    sources = sorted(
        path
        for path in m.CLOSURE
        if path.startswith("src/pipy_harness/") and path.endswith(".py")
    )[:4]
    loaded = {path: m.o.sha(ROOT / path) for path in sources[:3]}
    lazy = {sources[3]: m.o.sha(ROOT / sources[3])}
    m.check_native_modules({**loaded, **lazy}, loaded, m.CLOSURE, "Completed")
    missing = {k: v for k, v in loaded.items() if k != sources[0]}
    for broken, reason in (
        ({**missing, **lazy}, "Completed native producer drift"),
        ({**loaded, sources[0]: "0" * 64}, "drifted"),
        ({**loaded, sources[3]: "0" * 64}, "drifted"),
        ({**loaded, "src/outside.py": "0" * 64}, "unlisted"),
        *(
            ({**loaded, path: m.o.sha(ROOT / path)}, "unlisted")
            for path in (
                "CHANGELOG.md",
                "scripts/durable_completed_comparison.py",
                "tests/durable/test_completed_comparison.py",
            )
        ),
        ({}, "module map absent"),
        ([], "module map absent"),
    ):
        with pytest.raises(m.o.EvidenceError, match=reason):
            m.check_native_modules(broken, loaded, m.CLOSURE, "Completed")
