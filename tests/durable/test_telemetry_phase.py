"""DE39f: the ``telemetry-v1`` phase script without a Pi reference.

``scripts/durable_telemetry_comparison.py`` attests the Pi side of the
telemetry capture over a verified reference; these tests pin its closed
manifest and its refusals with the child processes replaced by a synthetic
Vitest run (the negative controls of the work order: an edited capture is a
mismatch, a drifted runtime, an unverified reference, a failed Pi test or
invalid Pi output is invalid).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/durable_telemetry_comparison.py"
spec = importlib.util.spec_from_file_location("telemetry_phase_tests", SCRIPT)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_manifest_is_closed_and_current():
    config = m.manifest()
    assert set(config["closure"]) == m.CLOSURE
    assert set(config["sources"]) == m.SOURCES
    assert config["reference_commit"] == m.o.PIN
    assert set(m.NATIVE_MODULES) <= m.CLOSURE


def test_the_committed_capture_has_every_case_of_the_three_files():
    captured = m.o.load(m.EXPECTED)
    assert captured["pin"] == m.o.PIN
    assert captured["node"] == m.o.contract.RUNTIME["node"]
    assert list(captured["cases"]) == sorted(captured["cases"])
    assert len(captured["cases"]) == 31


def test_a_changed_closure_file_refuses(monkeypatch):
    original = m.o.sha
    target = m.ROOT / "src/pipy_harness/native/durable/report_lines.py"

    def changed(path):
        if Path(path) == target:
            return "0" * 64
        return original(path)

    monkeypatch.setattr(m.o, "sha", changed)
    with pytest.raises(m.o.EvidenceError, match="Telemetry closure drift"):
        m.manifest()


def test_an_unverified_reference_refuses(tmp_path):
    (tmp_path / "run.json").write_text(json.dumps({"status": "failed"}))
    with pytest.raises(m.o.EvidenceError, match="Verified pinned reference"):
        m.verified_snapshot(tmp_path, {})


def _receipt(tmp_path, **changes):
    """The receipt of a complete, verified reference run of the parent
    manifest, with ``changes``."""
    parent = m.o.manifest()
    required = [case["id"] for case in parent["cases"]]
    return {
        "schema_version": 2,
        "status": "reference-verified",
        "complete": True,
        "required_cases": required,
        "cases": [{"id": case, "equal": True} for case in required],
        "reference": parent["reference"],
        "runtime": m.o.contract.RUNTIME,
        "manifest_sha256": m.o.sha(m.o.FIXTURES / "manifest.json"),
        "adapters": parent["adapters"],
        "source_inventory_sha256": m.o.sha(tmp_path / "source-sha256.json"),
        "dependency_inventory_sha256": m.o.sha(tmp_path / "dependency-sha256.json"),
        **changes,
    }


def _reference(tmp_path, source, dependency, *, extra=(), **changes):
    """A reference whose snapshot holds the inventories' files, the
    adapters and ``extra``, and whose receipt holds the inventories."""
    snapshot = tmp_path / "snapshot"
    adapters = [a["destination"] for a in m.o.manifest()["adapters"].values()]
    for name in [*source, *dependency, *adapters, *extra]:
        (snapshot / name).parent.mkdir(parents=True, exist_ok=True)
        (snapshot / name).write_text("")
    for name, value in (
        ("source-sha256.json", source),
        ("dependency-sha256.json", dependency),
    ):
        (tmp_path / name).write_text(json.dumps(value))
    (tmp_path / "run.json").write_text(json.dumps(_receipt(tmp_path, **changes)))
    return tmp_path


SOURCE, DEPENDENCY = {"a.ts": "1" * 64}, {m.RUNNER: "1" * 64}


@pytest.mark.parametrize(
    "changes",
    [
        {"complete": False},
        {"schema_version": 1},
        {"cases": []},
        {"cases": "all"},
        {"required_cases": []},
        {"manifest_sha256": "0" * 64},
        {"adapters": {}},
        {"runtime": {"node": "v0.0.0"}},
    ],
)
def test_an_incomplete_or_foreign_reference_run_refuses(tmp_path, changes):
    reference = _reference(tmp_path, SOURCE, DEPENDENCY, **changes)
    with pytest.raises(m.o.EvidenceError, match="Verified pinned reference required"):
        m.verified_snapshot(reference, SOURCE)


def test_a_reference_run_with_an_unequal_case_refuses(tmp_path):
    reference = _reference(tmp_path, SOURCE, DEPENDENCY)
    receipt = json.loads((reference / "run.json").read_text())
    receipt["cases"][-1]["equal"] = False
    (reference / "run.json").write_text(json.dumps(receipt))
    with pytest.raises(m.o.EvidenceError, match="Verified pinned reference required"):
        m.verified_snapshot(reference, SOURCE)


@pytest.mark.parametrize(
    ("source", "dependency", "extra"),
    [
        # Empty inventories attest nothing.
        ({}, {}, ()),
        # The pinned sources at the manifest's digests, but no runner.
        (SOURCE, {}, ()),
        # The runner, but a pinned source missing or at another digest.
        ({}, DEPENDENCY, ()),
        ({"a.ts": "2" * 64}, DEPENDENCY, ()),
        # A snapshot file no inventory lists (code a run could import).
        (SOURCE, DEPENDENCY, ("node_modules/vitest/dist/unlisted.js",)),
    ],
)
def test_an_incomplete_reference_inventory_refuses(tmp_path, source, dependency, extra):
    reference = _reference(tmp_path, source, dependency, extra=extra)
    with pytest.raises(m.o.EvidenceError, match="Reference inventory incomplete"):
        m.verified_snapshot(reference, SOURCE)


def test_a_complete_reference_inventory_verifies_each_file(tmp_path, monkeypatch):
    checked = []
    monkeypatch.setattr(m.o, "verify_sources", lambda _, listed: checked.append(listed))
    reference = _reference(tmp_path, SOURCE, DEPENDENCY)
    assert m.verified_snapshot(reference, SOURCE) == reference.resolve() / "snapshot"
    adapters = {
        a["destination"]: a["sha256"] for a in m.o.manifest()["adapters"].values()
    }
    assert checked == [SOURCE, DEPENDENCY, adapters]


# -- a synthetic Vitest run --------------------------------------------------------


def _carrier(span: str) -> dict[str, str]:
    return {"pi-memory-scope": "1", "pi-memory-span": span, "pi-memory-trace": "t"}


def _span(span_id: str, parent: str | None, **fields: Any) -> dict[str, Any]:
    return {
        "id": span_id,
        "parentId": parent,
        "context": _carrier(span_id),
        "parentContext": None if parent is None else _carrier(parent),
        "links": [],
        "name": "pi.durable.phase",
        "attributes": {"task.id": 1, "task.name": "test.x", "phase": span_id},
        "events": [],
        "status": {"status": "ok"},
        "settled": True,
        **fields,
    }


def lines() -> list[dict[str, Any]]:
    """One recorded test per file: a parent and a child phase with a link
    and an event, a measurement and a report."""
    return [
        {
            "file": f"test/{stem}.test.ts",
            "name": f"case {index}",
            "recorders": [
                {
                    "spans": [
                        _span("a", None),
                        _span(
                            "b",
                            "a",
                            links=[{"context": _carrier("a"), "attributes": {}}],
                            events=[
                                {
                                    "name": "pi.durable.entry",
                                    "attributes": {
                                        "entry.id": 3,
                                        "entry.kind": "pi.user",
                                    },
                                }
                            ],
                        ),
                    ],
                    "metrics": [
                        {
                            "kind": "counter",
                            "name": "pi.durable.reports",
                            "value": 1,
                            "attributes": {"type": "host_error"},
                        }
                    ],
                }
            ],
            "reports": [{"kind": "host_error", "callback": "now", "error": "Error"}],
        }
        for index, stem in enumerate(m.values()["TEST_FILES"])
    ]


# Replaced by the fake run's snapshot path.
SNAPSHOT = "@SNAPSHOT@"


def results(status: str = "passed", success: bool = True) -> dict[str, Any]:
    """Vitest's report of the synthetic run: one test per file, titled as
    ``lines`` records it."""
    return {
        "success": success,
        "testResults": [
            {
                "name": f"{SNAPSHOT}/packages/durable/{test_file}",
                "status": status,
                "assertionResults": [{"status": status, "title": f"case {index}"}],
            }
            for index, test_file in enumerate(m.TEST_FILES)
        ],
    }


def fake(monkeypatch, tmp_path, *, capture=None, report=None):
    """A verified snapshot, the committed fixture replaced by the synthetic
    run's capture, and child processes writing ``capture`` (lines or raw
    bytes) and ``report``."""
    snapshot = tmp_path / "reference/snapshot"
    (snapshot / "packages/durable/test").mkdir(parents=True)
    monkeypatch.setattr(m, "verified_snapshot", lambda *_: snapshot)
    monkeypatch.setattr(m.o, "verify_sources", lambda *_: None)
    expected = tmp_path / "expected.json"
    cases = {
        m.values()["case_name"](line["file"], line["name"]): m.values()["normalize"](
            line
        )
        for line in lines()
    }
    node = m.o.contract.RUNTIME["node"]
    expected.write_text(
        json.dumps({"pin": m.o.PIN, "node": node, "cases": dict(sorted(cases.items()))})
    )
    monkeypatch.setattr(m, "EXPECTED", expected)
    seen = []

    def execute(command, cwd, output, label, env, timeout):
        seen.append((label, timeout))
        if label == "node-version":
            return (node + "\n").encode()
        assert label == "node-telemetry"
        assert cwd == snapshot / "packages/durable"
        assert (snapshot / m.SETUP_COPY).is_file()
        assert (snapshot / m.CONFIG_COPY).is_file()
        assert command[-3:] == list(m.TEST_FILES)
        out = Path(env["PIPY_TELEMETRY_CAPTURE"])
        given = lines() if capture is None else capture
        out.write_bytes(
            given
            if isinstance(given, bytes)
            else "".join(json.dumps(line) + "\n" for line in given).encode()
        )
        target = next(a for a in command if a.startswith("--outputFile="))
        report_value = results() if report is None else report
        Path(target.split("=", 1)[1]).write_text(
            json.dumps(report_value).replace(SNAPSHOT, str(snapshot))
        )
        return b""

    monkeypatch.setattr(m.o, "run", execute)
    return snapshot, seen


def cli(monkeypatch, tmp_path):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(SCRIPT),
            "--reference",
            str(tmp_path / "reference"),
            "--output",
            str(tmp_path / "output"),
        ],
    )
    return m.main()


def test_the_capture_compares_equal_and_the_driver_is_removed(monkeypatch, tmp_path):
    snapshot, seen = fake(monkeypatch, tmp_path)
    output = tmp_path / "output"
    assert m.run(tmp_path / "reference", output) == 0
    assert seen == [("node-version", 120), ("node-telemetry", m.TIMEOUT)]
    assert not (snapshot / m.SETUP_COPY).exists()
    assert not (snapshot / m.CONFIG_COPY).exists()
    result = json.loads((output / "result.json").read_text())
    assert result["equal"] and result["pi_side_only"]


def _edit(index: int, change):
    def edited() -> list[dict[str, Any]]:
        given = lines()
        change(given[index])
        return given

    return edited


@pytest.mark.parametrize(
    "edited",
    [
        # A parent relation.
        _edit(
            0, lambda line: line["recorders"][0]["spans"][1].update(parentContext=None)
        ),
        # A link.
        _edit(1, lambda line: line["recorders"][0]["spans"][1]["links"].clear()),
        # An event attribute.
        _edit(
            2,
            lambda line: line["recorders"][0]["spans"][1]["events"][0][
                "attributes"
            ].update({"entry.kind": "pi.custom"}),
        ),
        # A report kind.
        _edit(0, lambda line: line["reports"][0].update(kind="listener_error")),
        # A measurement.
        _edit(1, lambda line: line["recorders"][0]["metrics"].clear()),
    ],
    ids=["parent", "link", "event-attribute", "report-kind", "measurement"],
)
def test_an_edited_capture_is_a_mismatch(monkeypatch, tmp_path, edited):
    fake(monkeypatch, tmp_path, capture=edited())
    assert cli(monkeypatch, tmp_path) == 1
    result = json.loads((tmp_path / "output/result.json").read_text())
    assert not result["equal"]


@pytest.mark.parametrize(
    ("capture", "report"),
    [
        # A Pi test failed or Vitest did not succeed.
        (None, results(status="failed")),
        (None, results(success=False)),
        # A file's results missing.
        (None, {"success": True, "testResults": results()["testResults"][:2]}),
        # A test without its recorded line, or one recorded twice.
        (lambda: lines()[:2], None),
        (lambda: [*lines(), lines()[0]], None),
        # Lines that are not the setup file's.
        (b"not json\n", None),
        (b"[]\n[]\n[]\n", None),
        (lambda: [{**line, "extra": 1} for line in lines()], None),
        (
            lambda: [
                {**line, "recorders": [{"spans": [{"id": "a"}], "metrics": []}]}
                for line in lines()
            ],
            None,
        ),
        (b'{"a": 1, "a": 2}\n' * 3, None),
        # A line under another test's title, or a report without its class.
        (lambda: [{**lines()[0], "name": "another"}, *lines()[1:]], None),
        (
            lambda: [
                {**line, "reports": [{"kind": "host_error", "callback": "now"}]}
                for line in lines()
            ],
            None,
        ),
        # A pinned file's results from another package.
        (
            None,
            {
                "success": True,
                "testResults": [
                    {
                        **file,
                        "name": file["name"].replace(
                            "packages/durable", "packages/other"
                        ),
                    }
                    if index == 2
                    else file
                    for index, file in enumerate(results()["testResults"])
                ],
            },
        ),
        # A file without tests, or with a test outside the capture.
        (
            None,
            {
                "success": True,
                "testResults": [
                    {**file, "assertionResults": []} if index else file
                    for index, file in enumerate(results()["testResults"])
                ],
            },
        ),
        (
            None,
            {
                "success": True,
                "testResults": [
                    {
                        **file,
                        "assertionResults": [
                            *file["assertionResults"],
                            {"status": "passed", "title": "uncaptured"},
                        ],
                    }
                    for file in results()["testResults"]
                ],
            },
        ),
        (b"[" * 100_000 + b"]" * 100_000 + b"\n", None),
    ],
)
def test_invalid_pi_output_is_invalid(monkeypatch, tmp_path, capture, report):
    fake(
        monkeypatch,
        tmp_path,
        capture=capture() if callable(capture) else capture,
        report=report,
    )
    assert cli(monkeypatch, tmp_path) == 2
    assert not (tmp_path / "output/result.json").exists()


def test_a_runtime_drift_is_invalid(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    monkeypatch.setitem(m.o.contract.RUNTIME, "node", "v0.0.0")
    with pytest.raises(m.o.EvidenceError, match="runtime pin drift"):
        m.run(tmp_path / "reference", tmp_path / "output")
    assert cli(monkeypatch, tmp_path / "again") == 2


def test_any_failure_but_a_mismatch_exits_2(monkeypatch, tmp_path):
    def broken():
        raise RuntimeError("unexpected")

    monkeypatch.setattr(m, "manifest", broken)
    assert cli(monkeypatch, tmp_path) == 2


def test_a_driver_already_in_the_snapshot_refuses(monkeypatch, tmp_path):
    snapshot, _ = fake(monkeypatch, tmp_path)
    (snapshot / m.SETUP_COPY).write_text("")
    with pytest.raises(m.o.EvidenceError, match="already in the snapshot"):
        m.run(tmp_path / "reference", tmp_path / "output")
    assert (snapshot / m.SETUP_COPY).read_text() == ""


def test_an_existing_output_entry_refuses(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path)
    output = tmp_path / "output-link"
    output.symlink_to(tmp_path / "absent", target_is_directory=True)
    with pytest.raises(m.o.EvidenceError, match="Output entry already exists"):
        m.run(tmp_path / "reference", output)
    assert not (tmp_path / "absent").exists()
