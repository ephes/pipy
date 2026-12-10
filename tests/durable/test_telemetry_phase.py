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
import os
import shutil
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


ADAPTERS = {a["destination"]: a["sha256"] for a in m.o.manifest()["adapters"].values()}
PINNED = m.o.manifest()["reference"]["source_sha256"]
SOURCE, DEPENDENCY = {**PINNED, "a.ts": "1" * 64}, {m.RUNNER: "1" * 64}
WANTED = {"a.ts": "1" * 64}


class Reference:
    """A reference whose snapshot holds the inventories' files, the adapters
    and ``extra``, and whose receipt (``run.json``) lists the runner's
    auxiliary names and ``receipt`` (default: version 2 with the
    inventories' digests). Digest checks are recorded (``checked``) unless
    ``digests`` is true; unless ``attest`` is False the parent's
    attestation is replaced and recorded (``attested``)."""

    def __init__(
        self,
        tmp_path,
        monkeypatch,
        source=SOURCE,
        dependency=DEPENDENCY,
        *,
        extra=(),
        receipt=None,
        attest=True,
        digests=False,
    ):
        self.path = tmp_path
        self.checked: list[Any] = []
        self.attested: list[Any] = []
        snapshot = tmp_path / "snapshot"
        snapshot.mkdir(parents=True)
        for name in [*source, *dependency, *ADAPTERS, *extra]:
            (snapshot / name).parent.mkdir(parents=True, exist_ok=True)
            (snapshot / name).write_text("")
        for name, value in (
            ("source-sha256.json", source),
            ("dependency-sha256.json", dependency),
        ):
            (tmp_path / name).write_text(json.dumps(value))
        fields = (
            receipt
            if receipt is not None
            else {
                "schema_version": 2,
                "source_inventory_sha256": m.o.sha(tmp_path / "source-sha256.json"),
                "dependency_inventory_sha256": m.o.sha(
                    tmp_path / "dependency-sha256.json"
                ),
            }
        )
        cases = [
            {"id": case, "auxiliary_sha256": dict.fromkeys(names, "")}
            for case, names in m.AUXILIARY.items()
        ]
        (tmp_path / "run.json").write_text(
            json.dumps({"status": "failed", "cases": cases, **fields})
        )
        if not digests:
            monkeypatch.setattr(
                m.o, "verify_sources", lambda _, listed: self.checked.append(listed)
            )
        if not attest:
            return

        def attested(o, folder, config, fixtures):
            self.attested.append((folder, config, fixtures))

        monkeypatch.setattr(m.o.acceptance, "attest_reference", attested)

    def refuses(self, message):
        with pytest.raises(m.o.EvidenceError, match=message):
            m.verified_snapshot(self.path, WANTED)


def test_an_unverified_reference_refuses(tmp_path, monkeypatch):
    Reference(tmp_path, monkeypatch, attest=False).refuses("Incomplete fresh reference")


def test_the_parent_attests_the_reference_run(tmp_path, monkeypatch):
    """The parent's attestation of the reference run; its refusal is the
    script's."""
    reference = Reference(tmp_path, monkeypatch)
    seen = []

    def attest(o, folder, config, fixtures):
        seen.append((folder, config, fixtures))
        raise m.o.EvidenceError("Case result drift")

    monkeypatch.setattr(m.o.acceptance, "attest_reference", attest)
    reference.refuses("Case result drift")
    assert seen == [(tmp_path.resolve(), m.o.manifest(), m.o.FIXTURES)]


@pytest.mark.parametrize("version", [None, 1, 3, "2", 2.0, True])
def test_an_unsupported_receipt_version_refuses(tmp_path, monkeypatch, version):
    receipt = {} if version is None else {"schema_version": version}
    Reference(tmp_path, monkeypatch, receipt=receipt).refuses(
        "Verified pinned reference required"
    )


@pytest.mark.parametrize(
    ("source", "dependency", "extra"),
    [
        # Empty inventories attest nothing.
        ({}, {}, ()),
        # The pinned sources at the manifest's digests, but no runner.
        (SOURCE, {}, ()),
        # The runner, but a pinned source missing or at another digest.
        ({}, DEPENDENCY, ()),
        ({**SOURCE, "a.ts": "2" * 64}, DEPENDENCY, ()),
        # The parent's pinned lockfile missing or at another digest.
        (WANTED, DEPENDENCY, ()),
        ({**SOURCE, "package-lock.json": "0" * 64}, DEPENDENCY, ()),
        # A snapshot file no inventory lists (code a run could import).
        (SOURCE, DEPENDENCY, ("node_modules/vitest/dist/unlisted.js",)),
    ],
)
def test_an_incomplete_reference_inventory_refuses_before_any_read(
    tmp_path, monkeypatch, source, dependency, extra
):
    reference = Reference(tmp_path, monkeypatch, source, dependency, extra=extra)
    reference.refuses("Reference inventory incomplete")
    assert reference.checked == reference.attested == []


def test_an_inventory_path_outside_the_snapshot_refuses(tmp_path, monkeypatch):
    """A listed path no snapshot file has (outside it, say) is never read."""
    reference = Reference(tmp_path, monkeypatch)
    (tmp_path / "source-sha256.json").write_text(
        json.dumps({**SOURCE, "../outside.ts": "1" * 64})
    )
    reference.refuses("Reference inventory incomplete")
    assert reference.checked == reference.attested == []


def test_a_file_at_another_digest_refuses_before_attestation(tmp_path, monkeypatch):
    reference = Reference(tmp_path, monkeypatch, digests=True)
    reference.refuses("Pinned source or lockfile drift")
    assert reference.attested == []


def test_a_linked_snapshot_refuses(tmp_path, monkeypatch):
    outside = Reference(tmp_path / "outside", monkeypatch)
    reference = Reference(tmp_path / "ref", monkeypatch)
    shutil.rmtree(tmp_path / "ref/snapshot")
    (tmp_path / "ref/snapshot").symlink_to(
        outside.path / "snapshot", target_is_directory=True
    )
    reference.refuses("snapshot must be a directory")
    assert reference.attested == []


@pytest.mark.parametrize(
    "name",
    [
        "source-sha256.json",
        "dependency-sha256.json",
        "run.json",
        "reference.tar",
        "kernel-memory-v1/trace.json",
    ],
)
@pytest.mark.parametrize("kind", ["link", "fifo"])
def test_a_special_evidence_file_refuses_before_it_is_read(
    tmp_path, monkeypatch, name, kind
):
    """Any evidence the parent opens (the receipt, inventories, archive,
    a case's files) as a link or a FIFO refuses."""
    reference = Reference(tmp_path, monkeypatch)
    evidence = tmp_path / name
    evidence.parent.mkdir(exist_ok=True)
    evidence.unlink(missing_ok=True)
    if kind == "link":
        evidence.symlink_to(tmp_path / "snapshot/a.ts")
    else:
        os.mkfifo(evidence)
    reference.refuses("Reference evidence must be regular files")
    assert reference.checked == reference.attested == []


@pytest.mark.parametrize(
    "names",
    [
        ["/etc/hosts"],
        ["../outside.json"],
        ["raw-chunks.json", "../../pipe"],
        ["other.json"],
        [],
    ],
)
def test_auxiliary_evidence_other_than_the_runners_refuses(
    tmp_path, monkeypatch, names
):
    """The parent hashes the auxiliary names the receipt lists; any name but
    the runner's (an absolute or escaping path, say) refuses first."""
    reference = Reference(tmp_path, monkeypatch)
    run = json.loads((tmp_path / "run.json").read_text())
    run["cases"][-1]["auxiliary_sha256"] = dict.fromkeys(names, "")
    (tmp_path / "run.json").write_text(json.dumps(run))
    reference.refuses("Verified pinned reference required")
    assert reference.attested == []


def test_the_runners_auxiliary_names_are_the_parents():
    """The names mirror the runner's, as the committed reference run shows."""
    source = Path(m.o.__file__).read_text()
    for case, names in m.AUXILIARY.items():
        assert f'"{case}": {names!r}'.replace("'", '"') in source


def test_the_parent_attests_the_receipt_and_inventories_that_were_checked(
    tmp_path, monkeypatch
):
    """A receipt or inventory replaced after the checks (an escaping
    auxiliary name, another inventory) is not what the parent reads: it
    sees the checked values and their digests."""
    reference = Reference(tmp_path, monkeypatch)
    checked = {
        name: (json.loads((tmp_path / name).read_text()), m.o.sha(tmp_path / name))
        for name in m.HELD
    }
    seen = {}

    def attest(o, folder, config, fixtures):
        run = json.loads((folder / "run.json").read_text())
        run["cases"][-1]["auxiliary_sha256"] = {"/etc/hosts": ""}
        (folder / "run.json").write_text(json.dumps(run))
        (folder / "source-sha256.json").write_text(json.dumps({"../x": ""}))
        for name in m.HELD:
            seen[name] = (o.load(folder / name), o.sha(folder / name))
        assert o.load(folder / "run.json") is not o.load(folder / "run.json")
        assert o.EvidenceError is m.o.EvidenceError

    monkeypatch.setattr(m.o.acceptance, "attest_reference", attest)
    assert m.verified_snapshot(tmp_path, WANTED) == tmp_path.resolve() / "snapshot"
    assert seen == checked
    assert reference.checked


def test_a_linked_evidence_directory_refuses(tmp_path, monkeypatch):
    reference = Reference(tmp_path / "ref", monkeypatch)
    (tmp_path / "outside").mkdir()
    (tmp_path / "ref/kernel-memory-v1").symlink_to(
        tmp_path / "outside", target_is_directory=True
    )
    reference.refuses("Reference evidence must be regular files")
    assert reference.checked == reference.attested == []


def test_a_special_file_refuses_before_it_is_read(tmp_path, monkeypatch):
    reference = Reference(tmp_path, monkeypatch)
    os.mkfifo(tmp_path / "snapshot/pipe")
    reference.refuses("not a regular file")
    assert reference.checked == reference.attested == []


@pytest.mark.parametrize("where", ["snapshot/node_modules/hidden", "kernel-memory-v1"])
def test_an_unlistable_directory_refuses(tmp_path, monkeypatch, where):
    """A directory the walk cannot list (its files reachable by path) is
    not skipped. The listing error is injected, so the test holds for any
    user, root included."""
    reference = Reference(tmp_path, monkeypatch, extra=("node_modules/hidden/a.js",))
    hidden = tmp_path / where
    hidden.mkdir(exist_ok=True)
    scandir = os.scandir

    def refusing(path: Any = ".") -> Any:
        if Path(path) == hidden:
            raise PermissionError(13, "Permission denied", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", refusing)
    reference.refuses("Reference snapshot unreadable")
    assert reference.checked == reference.attested == []


@pytest.mark.parametrize("kind", ["file", "directory", "dangling"])
def test_a_link_out_of_the_snapshot_refuses(tmp_path, monkeypatch, kind):
    """A symlink whose target is outside the snapshot (or missing) is
    refused, also a directory link whose files no walk would list."""
    reference = Reference(tmp_path / "ref", monkeypatch)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "code.js").write_text("")
    link = tmp_path / "ref/snapshot/node_modules/escape"
    target = {
        "file": outside / "code.js",
        "directory": outside,
        "dangling": tmp_path / "ref/snapshot/missing",
    }[kind]
    link.symlink_to(target, target_is_directory=kind == "directory")
    reference.refuses("Reference link escapes")
    assert reference.checked == reference.attested == []


def test_a_verified_reference_checks_every_file_before_attestation(
    tmp_path, monkeypatch
):
    """Every inventoried file at its digest (the manifest's pinned sources,
    its lockfile included, among them) before the attestation; a symlinked
    directory inside the snapshot is listed under its target."""
    Reference(tmp_path, monkeypatch)
    (tmp_path / "snapshot/node_modules/linked").symlink_to(
        tmp_path / "snapshot/node_modules/vitest", target_is_directory=True
    )
    order = []
    monkeypatch.setattr(
        m.o, "verify_sources", lambda _, listed: order.append(("digests", listed))
    )
    attest = m.o.acceptance.attest_reference

    def attested(*args):
        order.append(("attest", None))
        return attest(*args)

    monkeypatch.setattr(m.o.acceptance, "attest_reference", attested)
    assert m.verified_snapshot(tmp_path, WANTED) == tmp_path.resolve() / "snapshot"
    assert "package-lock.json" in PINNED and PINNED.items() <= SOURCE.items()
    assert order == [
        ("digests", SOURCE),
        ("digests", DEPENDENCY),
        ("digests", ADAPTERS),
        ("attest", None),
    ]


def test_a_changed_inventory_refuses(tmp_path, monkeypatch):
    Reference(
        tmp_path,
        monkeypatch,
        receipt={
            "schema_version": 2,
            "source_inventory_sha256": "0" * 64,
            "dependency_inventory_sha256": "0" * 64,
        },
    ).refuses("Reference inventory changed")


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
        report_value = json.loads(json.dumps(results() if report is None else report))
        for file in report_value.get("testResults", []):
            if type(file) is dict and type(file.get("name")) is str:
                file["name"] = file["name"].replace(SNAPSHOT, str(snapshot))
        Path(target.split("=", 1)[1]).write_text(json.dumps(report_value))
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
