"""Compare an opened Python file and the DE32a scanner with the pinned Pi reader."""

import json
from pathlib import Path

import pytest

from pipy_harness.native.durable.env.line_scan import LineScanner
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import get_or_throw

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/env-open-reader-v1.expected.json"
)


def observe(file, recipe, chunk_size):
    file.seek(recipe["offset"])
    byte_range = file.read(recipe["length"])
    file.seek(0)
    scanner = LineScanner(recipe["startLine"], recipe["endLine"])
    while chunk := file.read(chunk_size):
        scanner.push(chunk)
    scan = scanner.finish()
    return {
        "rangeHex": byte_range.hex(),
        "scan": {
            "newlines": scan.newlines,
            "start": scan.start,
            "end": scan.end,
            "firstLineEnd": scan.first_line_end,
            "lastLineStart": scan.last_line_start,
            "selectedBytes": scan.selected_bytes,
            "firstLineBytes": scan.first_line_bytes,
        },
    }


@pytest.mark.parametrize("chunk_size", [1, 2, 3])
def test_open_reader_survives_path_replacement(tmp_path, chunk_size):
    vector = json.loads(FIXTURE.read_text())
    recipe = vector["input"]
    path = tmp_path / "data"
    path.write_bytes(bytes.fromhex(recipe["originalHex"]))
    with path.open("rb", buffering=0) as original:
        path.rename(tmp_path / "moved")
        path.write_bytes(bytes.fromhex(recipe["replacementHex"]))
        held = observe(original, recipe, chunk_size)
        with path.open("rb", buffering=0) as replacement:
            reopened = observe(replacement, recipe, chunk_size)
    assert held == vector["held"]
    assert reopened == vector["reopened"]
    assert reopened["rangeHex"] != held["rangeHex"]
    assert reopened["scan"] != held["scan"]


def observe_reader(reader, recipe):
    scan = get_or_throw(reader.scan_lines(recipe["startLine"], recipe["endLine"]))
    return {
        "rangeHex": get_or_throw(reader.read(recipe["offset"], recipe["length"])).hex(),
        "scan": {
            "newlines": scan.newlines,
            "start": scan.start,
            "end": scan.end,
            "firstLineEnd": scan.first_line_end,
            "lastLineStart": scan.last_line_start,
            "selectedBytes": scan.selected_bytes,
            "firstLineBytes": scan.first_line_bytes,
        },
    }


def test_production_reader_keeps_the_opened_file(tmp_path):
    """DE32b1: Pi's vector through ``LocalExecutionEnv.open_binary_reader``."""

    vector = json.loads(FIXTURE.read_text())
    recipe = vector["input"]
    env = LocalExecutionEnv(cwd=str(tmp_path))
    get_or_throw(env.write_file("data", bytes.fromhex(recipe["originalHex"])))
    held = get_or_throw(env.open_binary_reader("data"))
    try:
        get_or_throw(env.rename_file("data", "moved"))
        get_or_throw(env.write_file("data", bytes.fromhex(recipe["replacementHex"])))
        reopened = get_or_throw(env.open_binary_reader("data"))
        try:
            assert observe_reader(held, recipe) == vector["held"]
            assert observe_reader(reopened, recipe) == vector["reopened"]
            assert get_or_throw(held.info()).size == len(
                bytes.fromhex(recipe["originalHex"])
            )
        finally:
            reopened.close()
    finally:
        held.close()
