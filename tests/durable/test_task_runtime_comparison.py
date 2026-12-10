"""Closed runtime trace schema and semantic negatives; real producer is a gate."""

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
    "runtime_comparison", ROOT / "scripts/durable_task_runtime_comparison.py"
)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_manifest_closes_actual_runtime_and_implementation():
    m.configuration()
    assert "src/pipy_harness/native/durable/scheduler.py" in m.CLOSURE
    assert "packages/durable/src/harness/scheduler.ts" in m.MODULES


@pytest.mark.parametrize("name", m.MUTANTS)
def test_each_schema_valid_runtime_mutant_changes_observation(name, native_trace):
    # Mutants change only the captured JSON, never the producer or its stores.
    # Keep an independent value for each case while sharing the real capture.
    actual = copy.deepcopy(native_trace)

    assert m.compare(actual, actual) == 0
    assert m.compare(actual, m.mutate(actual, name)) == 1


@pytest.fixture(scope="module")
def native_trace(tmp_path_factory):
    return asyncio.run(m.native(tmp_path_factory.mktemp("task-runtime") / "stores"))


def test_invalid_trace_does_not_become_a_mismatch():
    with pytest.raises(m.o.EvidenceError):
        m.trace({})


def test_nested_result_mutant_is_part_of_artifact_closure(tmp_path):
    (tmp_path / "mutants").mkdir()
    (tmp_path / "stores").mkdir()
    (tmp_path / "result.json").write_text("root receipt")
    (tmp_path / "mutants/result.json").write_text("retained mutant")
    (tmp_path / "stores/native.sqlite").write_text("excluded store")
    assert m.artifact_hashes(tmp_path) == {
        "mutants/result.json": m.o.sha(tmp_path / "mutants/result.json")
    }


def test_run_under_stores_ancestor_keeps_its_artifacts(tmp_path):
    run = tmp_path / "stores/run"
    run.mkdir(parents=True)
    (run / "input.json").write_text("actual input")
    assert m.artifact_hashes(run) == {"input.json": m.o.sha(run / "input.json")}


def test_actual_transitive_product_imports_are_bound_and_unlisted_import_refuses():
    # native_modules inspects sys.modules. Only the producer's own imports
    # belong to this evidence, irrespective of other tests in this worker.
    subprocess.run([sys.executable, "-I", __file__], check=True, timeout=30)


if __name__ == "__main__":
    modules = m.native_modules()
    assert "src/pipy_harness/native/durable/tool_graph.py" in modules
    assert "src/pipy_harness/native/durable/generation.py" in modules
    assert "src/pipy_harness/native/provider_construction.py" in modules
    assert all(
        path in m.CLOSURE and digest == m.o.sha(ROOT / path)
        for path, digest in modules.items()
    )
    m.CLOSURE.remove("src/pipy_harness/native/provider_construction.py")
    with pytest.raises(m.o.EvidenceError, match="outside closure"):
        m.native_modules()


def test_native_run_records_its_lazy_imports_and_refuses_changed_ones(
    tmp_path, monkeypatch
):
    # DE45b: the native run imports some closure modules lazily (submissions,
    # inbox, ...). The receipt must name every module the run used, and a
    # module whose bytes change during the run is still drift.
    before = {"src/a.py": "1"}
    after = {"src/a.py": "1", "src/lazy.py": "2"}
    snapshots = iter([before, after])
    monkeypatch.setattr(m, "native_modules", lambda: next(snapshots))

    async def fake(folder):
        return {"cases": []}

    monkeypatch.setattr(m, "native", fake)
    monkeypatch.setattr(m, "check_native_modules", lambda recorded: None)
    actual, imports = m.native_run(tmp_path / "stores")
    assert actual == {"cases": []} and imports == after

    snapshots = iter([before, {"src/a.py": "changed"}])
    monkeypatch.setattr(m, "native_modules", lambda: next(snapshots))
    with pytest.raises(m.o.EvidenceError, match="import drift"):
        m.native_run(tmp_path / "stores")


def test_attestation_accepts_the_runs_lazy_modules_in_a_fresh_process(monkeypatch):
    # DE45b review 1: attest() runs in a process that only imported the
    # script. The recorded inventory may add the run's lazy imports, but it
    # must cover every loaded module, stay inside the closure and match the
    # current bytes. The loaded set is fixed here: other tests in this worker
    # import modules outside this closure.
    sources = sorted(
        path for path in m.CLOSURE if path.startswith("src/") and path.endswith(".py")
    )
    loaded = {path: m.o.sha(ROOT / path) for path in sources[:3]}
    lazy = sources[3]
    monkeypatch.setattr(m, "native_modules", lambda: dict(loaded))
    m.check_native_modules({**loaded, lazy: m.o.sha(ROOT / lazy)})
    for broken in (
        {**loaded, lazy: "0" * 64},
        {k: v for k, v in loaded.items() if k != sources[0]},
        {**loaded, "src/outside.py": "0" * 64},
        [],
    ):
        with pytest.raises(m.o.EvidenceError, match="native producer drift"):
            m.check_native_modules(broken)


class ReachedReceipts(Exception):
    """attest() passed its native inventory check and reached the CLI receipts."""


def _attest_folder(tmp_path, monkeypatch, recorded):
    # attest() with the checks before the native inventory stubbed: they
    # need a full Pi acceptance run. The inventory check runs for real.
    acceptance = tmp_path / "acceptance"
    snapshot = acceptance / "reference/snapshot"
    snapshot.mkdir(parents=True)
    shutil.copyfile(m.DRIVER, snapshot / m.DESTINATION)
    (acceptance / "acceptance.json").write_text(
        json.dumps({"execution_id": "parent"}), encoding="utf-8"
    )
    folder = tmp_path / "task_runtime"
    folder.mkdir()
    for name in ("observed", "native", "input", "resolutions"):
        (folder / (name + ".json")).write_text("{}", encoding="utf-8")
    (acceptance / "reference/source-sha256.json").write_text("{}", encoding="utf-8")
    result = {
        "schema_version": 1,
        "phase": m.PHASE,
        "status": "PASS",
        "parent_execution_id": "parent",
        "parent_acceptance_sha256": m.o.sha(acceptance / "acceptance.json"),
        "manifest_sha256": m.o.sha(m.MANIFEST),
        "native_backends": ["memory", "sqlite", "reopen"],
        "cases": len(m.CASES),
        "mutants": [],
        "invalid_exit": 2,
        "fresh_reference_bootstrap": False,
        "scheduler": True,
        "execution_id": "00000000-0000-4000-8000-000000000000",
        "module_sha256": {},
        "native_module_sha256": recorded,
        "artifacts_sha256": {},
    }
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
    monkeypatch.setattr(m, "configuration", lambda: {"reference_sources": {}})
    monkeypatch.setattr(m.v.artifacts, "attest", lambda *args: None)
    monkeypatch.setattr(
        m.o.acceptance,
        "attest_reference",
        lambda *args: {"installed_dependencies": {}},
    )
    monkeypatch.setattr(m.o, "verify_sources", lambda *args: None)
    monkeypatch.setattr(m.o, "verify_resolutions", lambda *args: {})
    monkeypatch.setattr(m.o, "module_dependencies", lambda *args: None)
    monkeypatch.setattr(m, "artifact_hashes", lambda folder: {})
    monkeypatch.setattr(m, "compare", lambda reference, actual: 0)
    monkeypatch.setattr(m, "recipe", lambda: {})
    monkeypatch.setattr(m, "MUTANTS", ())

    def reached(*args):
        raise ReachedReceipts

    monkeypatch.setattr(m, "process_identity", reached)
    (folder / "processes").mkdir()
    (folder / "processes/node-version.json").write_text("{}", encoding="utf-8")
    return folder, acceptance


def test_attest_accepts_a_producer_inventory_with_lazy_modules(tmp_path, monkeypatch):
    # DE45b review 2: attest() itself, not only its helper. The attesting
    # process loaded fewer modules than the producer run, which imported
    # some lazily. Exact equality (the round-1 Critical) refuses this.
    sources = sorted(
        path for path in m.CLOSURE if path.startswith("src/") and path.endswith(".py")
    )
    loaded = {path: m.o.sha(ROOT / path) for path in sources[:3]}
    lazy = sources[3]
    monkeypatch.setattr(m, "native_modules", lambda: dict(loaded))
    folder, acceptance = _attest_folder(
        tmp_path / "good", monkeypatch, {**loaded, lazy: m.o.sha(ROOT / lazy)}
    )
    with pytest.raises(ReachedReceipts):
        m.attest(folder, acceptance)
    folder, acceptance = _attest_folder(
        tmp_path / "bad", monkeypatch, {**loaded, lazy: "0" * 64}
    )
    with pytest.raises(m.o.EvidenceError, match="native producer drift"):
        m.attest(folder, acceptance)
