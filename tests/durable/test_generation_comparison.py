"""Actual generation outputs discriminate the declared common admission view."""

import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "generation_comparison", ROOT / "scripts/durable_generation_comparison.py"
)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


@pytest.fixture(scope="module")
def native_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("generation-common")
    return asyncio.run(m.native(root / "stores")), root


@pytest.fixture(scope="module")
def actual(native_run):
    return native_run[0]


def test_actual_default_round_admits_every_real_owned_child(actual):
    answer, tools = [m.v.decode(row["observed"]) for row in actual["cases"]]
    assert answer["assistant"]["text"] == "done"
    assert answer["admission"]["children"] == []
    assert answer["usage"]["reasoning"] == 3
    assert answer["ledger_usage"] == answer["usage"]
    assert answer["resumed_after_terminal"] and answer["retained_terminal"]
    assert answer["retained_calls"] == 1
    assert not tools["resumed_after_terminal"] and tools["retained_terminal"] is None
    assert answer["provider"]["cutoff"] and answer["provider"]["session"]
    assert tools["request_calls"] == tools["retained_calls"] == 1
    # DE25a (U46): the unoffered call gets its own task, as in Pi (version 5 there).
    assert len(tools["admission"]["children"]) == 3
    assert {child["version"] for child in tools["admission"]["children"]} == {5}
    assert all(
        child["owner"] and child["assistant"] and child["conversation"]
        for child in tools["admission"]["children"]
    )
    assert tools["admission"]["unavailable"] == []
    assert (
        tools["publication"]
        and tools["usage_once"]
        and tools["close_reason"] == "closed"
    )


@pytest.mark.parametrize("name", m.MUTANTS)
def test_domain_mutants_are_valid_mismatches(actual, name):
    changed = m.mutate(actual, name)
    m.trace(changed)
    assert m.compare(actual, changed) == 1


def test_double_actual_model_aggregate_fails_with_settlement_map_unchanged(native_run):
    import copy

    actual, root = native_run
    raw = m.d.load(root / "native-records/sqlite/answer.json")
    answer = next(entry for entry in raw["entries"] if entry["kind"] == "pi.assistant")
    assistant = m.decode_canonical(answer["model"][0])
    ledger = copy.deepcopy(raw["ledger"])
    totals = ledger["models"]["openai/gpt-test"]
    assert m.usage_matches(assistant.usage, totals)
    totals["input"] *= 2
    assert ledger["settlements"] == raw["ledger"]["settlements"]
    assert not m.usage_matches(assistant.usage, totals)
    changed = copy.deepcopy(actual)
    value = m.v.decode(changed["cases"][0]["observed"])
    value["ledger_usage"] = totals
    value["usage_once"] = m.usage_matches(assistant.usage, totals)
    changed["cases"][0]["observed"] = m.v.encode(value)
    m.trace(changed)
    assert m.compare(actual, changed) == 1


@pytest.mark.parametrize("reasoning,cache1h", [(None, None), (0, 0), (3, 4)])
def test_actual_usage_optional_members_match_ledger_presence(
    native_run, reasoning, cache1h
):
    import copy
    from dataclasses import replace

    _, root = native_run
    raw = m.d.load(root / "native-records/sqlite/answer.json")
    entry = next(entry for entry in raw["entries"] if entry["kind"] == "pi.assistant")
    assistant = m.decode_canonical(entry["model"][0])
    usage = replace(assistant.usage, reasoning=reasoning, cache_write_1h=cache1h)
    totals = copy.deepcopy(raw["ledger"]["models"]["openai/gpt-test"])
    for key, value in (("cacheWrite1h", cache1h), ("reasoning", reasoning)):
        if value is None:
            totals.pop(key, None)
        else:
            totals[key] = value
    projected = m.project_usage(usage)
    assert ("reasoning" in projected) is (reasoning is not None)
    assert ("cacheWrite1h" in projected) is (cache1h is not None)
    assert m.usage_matches(usage, totals)


def test_manifest_binds_actual_generation_and_pinned_producers():
    m.configuration()
    assert "src/pipy_harness/native/durable/generation_transport.py" in m.CLOSURE
    assert "packages/durable/src/harness/generation.ts" in m.SOURCES
    assert "packages/durable/src/harness/tool.ts" in m.SOURCES


def test_malformed_outer_protocol_is_invalid():
    with pytest.raises(m.o.EvidenceError):
        m.trace({})


def test_only_root_receipt_and_relative_store_subtree_are_excluded(tmp_path):
    (tmp_path / "mutants").mkdir()
    (tmp_path / "stores").mkdir()
    for name in (
        "input.json",
        "mutants/input.json",
        "mutants/result.json",
        "result.json",
        "stores/private.sqlite",
    ):
        (tmp_path / name).write_text(name)
    assert set(m.artifact_hashes(tmp_path)) == {
        "input.json",
        "mutants/input.json",
        "mutants/result.json",
    }
    nested = tmp_path / "stores/run"
    nested.mkdir()
    (nested / "input.json").write_text("retained")
    assert set(m.artifact_hashes(nested)) == {"input.json"}


FRESH_NATIVE_MAP = r"""
import asyncio, json, sys
from pathlib import Path
root, role, scratch = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
sys.path.insert(0, str(root / "scripts"))
import durable_generation_comparison as comparison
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


def test_fresh_attest_accepts_the_runs_lazy_producer_imports(tmp_path):
    # DE45h3-F1: the native run imports producer modules lazily, so the
    # recorded map is larger than a fresh attesting process's. The shared
    # check accepts them as part of the attested producer set; exact
    # equality refused it.
    producer, pure = _fresh_native_maps(tmp_path)
    for name in ("src/pipy_harness/native/durable/inspection_read.py",):
        assert name in producer and name not in pure, name
    m.check_native_modules(producer, pure, m.CLOSURE, "Generation")
    missing = {k: v for k, v in producer.items() if k != sorted(pure)[0]}
    with pytest.raises(m.o.EvidenceError, match="native producer drift"):
        m.check_native_modules(missing, pure, m.CLOSURE, "Generation")
