"""DE40e: Pi's JSONL storage against native, both ways, phase ``storage-jsonl-v1``.

The committed capture ``tests/fixtures/durable/storage-jsonl-v1.expected.json``
(rerun over the pinned reference by
``scripts/durable_storage_jsonl_comparison.py``) holds Pi durable 1.12.0's
records for every case of ``scripts/durable_reference/jsonl_storage_cases.py``
(``cases``: the files' bytes, the file operations in order, every commit's
outcome and receipts and every read) and Pi's records over the directories
native wrote (``onNative``). ``storage-jsonl-v1.native.json`` is native's own
run of the same cases, the directories the capture hands to Pi; it must be
what native writes now.

Three views are compared with Pi's own run, record by record and field by
field:

* ``native``: native runs every case itself (file bytes, operation order,
  outcomes and reads; decision 5 does not change the order).
* ``native-on-pi``: from each ``open`` over a non-empty directory, native
  opens the directory Pi left there (Pi-written torn tails, unconfirmed
  tails, reclamations) and runs the steps up to the next ``open``.
* ``pi-on-native``: the same for Pi over native's directories (from the
  capture).

Decision 3's mask applies only to the cases in ``VALUE_CASES``: their file
lines and read values compare as JavaScript values (numbers as binary64,
``-0`` as ``0``, escaped surrogate pairs joined, JavaScript key order).

Every other difference is declared in ``DECLARED`` with its reason and the
SHA-256 of the exact value each side shows, and every declaration must
match, so one disappears when its difference does:

* ``join``: a path join that fails before the first append poisons Pi
  (memory already applied the batch) and not native (decision 18); the reopen
  is equal.
* ``create``: native's ``create`` writes an empty ``main.jsonl``; Pi's open
  writes nothing until the first append (decision 7).
* ``main-append``: with ``fsync``, Pi appends nothing to ``main.jsonl`` at
  every open, so the file exists before the directory is flushed. Native's
  ``create`` has made it already and its ``open`` requires it, so native only
  flushes the directory; everything else of these operations is equal.
* ``invalid-value``: Pi's encoder throws ``TypeError`` on a bigint after
  preparing it; native's port refuses the write when it is built. Both
  store nothing, issue no file operation and stay usable.
* ``task-layout``: a task written live, terminal and live in one call (and
  terminal then live): Pi replaces the sidecar with the final record
  (``.reclaim`` write and rename) and refuses to reopen its own directory,
  native keeps every live record and reopens to Memory's state (decision 16).
  Pi opens native's one-call directories; native opens Pi's.
* ``task-reopen``: the same history in three calls: both write the same
  files; Pi refuses to reopen them, native reopens them (decision 16).
* ``version``: a document version that is not a positive safe integer is
  refused by Pi's parser and admitted by native's (decision 16).
"""

from __future__ import annotations

import copy
import hashlib
import json
import runpy
from typing import Any

import pytest
from jsonl_storage_runner import (
    CASES,
    NATIVE,
    ROOT,
    native_runs,
    run_on,
    segments,
)

EXPECTED_PATH = ROOT / "tests/fixtures/durable/storage-jsonl-v1.expected.json"
EXPECTED: dict[str, Any] = json.loads(EXPECTED_PATH.read_text())
VALUE_CASES: frozenset[str] = runpy.run_path(
    str(ROOT / "scripts/durable_reference/jsonl_storage_cases.py")
)["VALUE_CASES"]


def digest(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()


def parsed(record: dict[str, Any]) -> dict[str, Any]:
    """A record with its read value parsed (both drivers keep JSON text)."""

    if record.get("value") is None:
        return record
    return {**record, "value": json.loads(record["value"])}


DECLARED_PATH = ROOT / "tests/fixtures/durable/storage-jsonl-v1.declared.json"
# (view, case, step, field) -> (reason, Pi's value digest, the view's value digest)
DECLARED: dict[tuple[str, str, int, str], tuple[str, str, str]] = {
    (item["view"], item["case"], item["step"], item["field"]): (
        item["reason"],
        item["pi"],
        item["other"],
    )
    for item in json.loads(DECLARED_PATH.read_text())
}
REASONS = {
    "join",
    "create",
    "main-append",
    "invalid-value",
    "task-layout",
    "task-reopen",
    "version",
}


# Decision 3's mask ---------------------------------------------------------------


def _joined(text: str) -> str:
    # One escaped surrogate pair is one JavaScript character.
    return text.encode("utf-16", "surrogatepass").decode("utf-16")


def _index(key: str) -> bool:
    return key.isdigit() and str(int(key)) == key and int(key) < 2**32 - 1


def js(value: Any) -> Any:
    """The JavaScript value Pi reads for a native value."""

    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(value) + 0.0  # binary64, and -0 reads back as 0
    if isinstance(value, str):
        return _joined(value)
    if isinstance(value, list):
        return [js(item) for item in value]
    keys = [_joined(key) for key in value]
    order = sorted((k for k in keys if _index(k)), key=int) + [
        k for k in keys if not _index(k)
    ]
    items = {_joined(key): js(item) for key, item in value.items()}
    return [(key, items[key]) for key in order]


def _js_files(files: dict[str, Any]) -> dict[str, Any]:
    return {
        name: [js(json.loads(line)) for line in content.splitlines()]
        for name, content in files.items()
    }


def masked(case: str, record: dict[str, Any]) -> dict[str, Any]:
    if case not in VALUE_CASES:
        return record
    record = dict(record)
    for field in ("files", "before"):
        if field in record:
            record[field] = _js_files(record[field])
    if record.get("value") is not None:
        record["value"] = js(record["value"])
    return record


# Comparison ----------------------------------------------------------------------


def differences(
    view: str,
    case: str,
    start: int,
    got: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    *,
    mask: bool = True,
) -> dict[tuple[str, str, int, str], tuple[str, str]]:
    """Every field where ``got`` differs from Pi's records, with both digests."""

    assert len(got) == len(reference)
    found = {}
    for offset, (mine, theirs) in enumerate(zip(got, reference, strict=True)):
        mine, theirs = parsed(mine), parsed(theirs)
        if mask:
            mine, theirs = masked(case, mine), masked(case, theirs)
        for field in sorted(set(mine) | set(theirs)):
            if digest(mine.get(field)) != digest(theirs.get(field)):
                found[(view, case, start + offset, field)] = (
                    digest(theirs.get(field)),
                    digest(mine.get(field)),
                )
    return found


@pytest.fixture(scope="module")
def native() -> dict[str, Any]:
    return native_runs()


@pytest.fixture(scope="module")
def observed(
    native: dict[str, Any],
) -> dict[tuple[str, str, int, str], tuple[str, str]]:
    """The differences of all three views from Pi's own run."""

    found: dict[tuple[str, str, int, str], tuple[str, str]] = {}
    for case, steps in CASES.items():
        pi = EXPECTED["cases"][case]
        found |= differences("native", case, 0, native["cases"][case], pi)
        for start, end in segments(steps, pi):
            mine = run_on(pi[start]["before"], steps[start:end])
            found |= differences("native-on-pi", case, start, mine, pi[start:end])
        runs = EXPECTED["onNative"][case]
        for start, end in segments(steps, native["cases"][case]):
            found |= differences(
                "pi-on-native", case, start, runs[str(start)], pi[start:end]
            )
    return found


def test_the_capture_is_pis_pinned_run():
    assert EXPECTED["pin"] == "145f6b3a1f9239e82e587ad60a17290227ae1b55"
    assert EXPECTED["node"] == "v26.13.0"
    assert list(EXPECTED["cases"]) == list(CASES)
    for case, steps in CASES.items():
        assert len(EXPECTED["cases"][case]) == len(steps), case


def test_the_native_directories_are_what_native_writes(native):
    """The directories the capture hands to Pi are native's current output."""

    assert json.loads(NATIVE.read_text()) == native


def test_pi_opened_every_native_directory(native):
    for case, steps in CASES.items():
        starts = {start for start, _ in segments(steps, native["cases"][case])}
        assert {int(start) for start in EXPECTED["onNative"][case]} == starts, case
        for start, end in segments(steps, native["cases"][case]):
            records = EXPECTED["onNative"][case][str(start)]
            assert len(records) == end - start, (case, start)
            assert records[0]["before"] == native["cases"][case][start]["before"]


def test_every_difference_is_declared(observed):
    undeclared = {key: value for key, value in observed.items() if key not in DECLARED}
    assert not undeclared, sorted(undeclared)
    for key, (reason, pi, mine) in DECLARED.items():
        assert reason in REASONS, key
        assert key in observed, f"declared difference is gone: {key}"
        assert observed[key] == (pi, mine), f"declared values changed: {key}"


def test_the_pinned_cases_cover_pis_test_file():
    """Pi's publication, recovery and batch cases, decision 16 and decision 3."""

    names = set(CASES)
    for name in (
        "publishes-before-reclaiming",
        "live-task-replacements-by-ordinal",
        "complete-plus-torn-unconfirmed-append",
        "join-failure-after-preparation",
        "preparation-failure-usable",
        "flush-order-plain",
        "flush-order-fsync",
        "later-deltas-in-replacement",
        "rewindable-history-never-reclaimed",
        "retired-sidecars-reclaimed",
        "torn-utf8-tails",
        "unconfirmed-tail-without-resurrection",
        "missing-confirmed-record",
        "confirmed-after-unconfirmed",
        "non-increasing-sequence",
        "invalid-document-content",
        "malformed-main-line",
        "malformed-sidecar-line",
        "batch-markers-one-write",
        "submission-and-copy",
        "task-live-terminal-live-one-call",
        "task-live-terminal-live-three-calls",
        "values-outside-shared-subset",
        "document-version-not-safe-integer",
    ):
        assert name in names
    assert sum(name.startswith("append-") for name in names) == 8
    assert sum(name.startswith("flush-") and "order" not in name for name in names) == 4
    assert sum(name.startswith("reclaim-") for name in names) == 7
    assert sum(name.startswith("corrupt-") for name in names) == 21


def test_pi_flush_order_is_native_flush_order():
    """U07 and decision 8: sidecars, their flushes, the directory flush for
    a new sidecar's name (Pi 1.8), one marker append, then
    the authorizing flush before the replacement and the removal."""

    pi = EXPECTED["cases"]["flush-order-fsync"]
    assert [record["ops"] for record in pi if record.get("ops")] == [
        ["append:main.jsonl", "flushDir:."],
        ["append:main.jsonl"],
        [
            "append:doc-3.jsonl",
            "append:doc-2.jsonl",
            "flush:doc-3.jsonl",
            "flush:doc-2.jsonl",
            "flushDir:.",
            "append:main.jsonl",
        ],
        [
            "append:doc-2.jsonl",
            "flush:doc-2.jsonl",
            "append:main.jsonl",
            "flush:main.jsonl",
            "write:doc-2.jsonl.reclaim",
            "flush:doc-2.jsonl.reclaim",
            "rename:doc-2.jsonl.reclaim->doc-2.jsonl",
        ],
        ["append:main.jsonl"],
        [
            "append:task-5.jsonl",
            "flush:task-5.jsonl",
            "flushDir:.",
            "append:main.jsonl",
        ],
        ["append:main.jsonl", "flush:main.jsonl", "remove:task-5.jsonl"],
    ]


def test_a_batch_appends_its_markers_in_one_write():
    """U07 on Pi: three batches, three sidecar records in one append, three
    markers in one append."""

    pi = EXPECTED["cases"]["batch-markers-one-write"]
    assert pi[4]["ops"] == ["append:doc-2.jsonl", "append:main.jsonl"]
    assert pi[4]["outcome"]["receipts"] == [[0, 3], [1, 4], [2, 5]]


# Negative controls ---------------------------------------------------------------


def test_without_the_value_mask_the_value_case_differs(native):
    case = "values-outside-shared-subset"
    found = differences(
        "native", case, 0, native["cases"][case], EXPECTED["cases"][case], mask=False
    )
    assert any(key not in DECLARED for key in found)


def _edited(path: list[Any], change: Any) -> dict[str, Any]:
    edited = copy.deepcopy(EXPECTED["cases"])
    target = edited
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = change(target[path[-1]])
    return edited


@pytest.mark.parametrize(
    ("path", "change"),
    [
        # One marker byte.
        (
            ["publishes-before-reclaiming", 6, "files", "main.jsonl"],
            lambda text: text.replace('"seq":2', '"seq":3', 1),
        ),
        # The operation order.
        (["flush-order-fsync", 3, "ops"], lambda ops: list(reversed(ops))),
        # A read.
        (
            ["batch-markers-one-write", 14, "value"],
            lambda text: text.replace('"n":2', '"n":3'),
        ),
    ],
)
def test_an_edited_capture_differs(native, path, change):
    case = path[0]
    edited = _edited(path, change)[case]
    found = differences("native", case, 0, native["cases"][case], edited)
    assert any(key not in DECLARED for key in found)
