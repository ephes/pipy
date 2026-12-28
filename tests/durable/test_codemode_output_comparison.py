"""DE37d, phase ``codemode-output-v1``: Pi's ``formatResult``, native
against the pinned capture.

``scripts/durable_reference/codemode_output_capture.mts`` runs Pi durable
1.12.0's ``formatResult`` (``packages/durable/src/codemode/output.ts``) over
the cases of ``scripts/durable_reference/codemode_output_cases.py`` with a
recording writer, once with Pi's limits and once with the native output
bound (DE37 decision 9); its output is
``tests/fixtures/durable/codemode-output-v1.expected.json``
(``scripts/durable_codemode_output_comparison.py`` reruns it in the pinned
runtime). This file runs native ``format_result`` over the same cases with
the native bound and compares the content blocks, ``fullOutputPath`` and the
writes (by file name: native writes the images before ``output.txt``, DE37c
decision 24).

Each case's ``CodemodeResult`` is handed to native as a Python script would
produce it (DE37c decision 27): a ``console`` line as a ``print()`` write
(the line and its newline), a returned value as a last ``text()`` item of
its compact JSON, a ``script`` error's message as its stack, else
``<name>: <message>``.

Declared projections, each applied to Pi's capture only for the cases that
declare it and required to change it, so a declaration that no longer
applies fails:

- ``error-label``: Pi interpolates a writer's error verbatim; native makes
  it one line and cuts it to 200 units (decision 9).
- ``cut-boundary``: Pi's ``truncate`` slices at the UTF-16 unit and may
  keep half of a surrogate pair; native moves the cut inward (decision 9),
  so the lone halves are dropped from Pi's text.
- ``images-shown``: Pi shows every image; native shows 16 and counts the
  rest in one line (decision 11).

The capture with Pi's own limits (4 MiB, 100 000 lines) is the same as the
one with the native bound except for the cases the native bound cuts and Pi
does not (the declared difference ``output-limits``).
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.codemode.outcome import (
    CallStatus,
    ConsoleText,
    ErrorKind,
    ScriptError,
    ScriptImage,
    ScriptOutcome,
    ToolCallRecord,
)
from pipy_harness.native.durable.codemode_output import (
    NATIVE_LIMITS,
    NO_ENV,
    Written,
    format_result,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/durable/codemode-output-v1.expected.json"
EXPECTED: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES_SCRIPT = ROOT / "scripts/durable_reference/codemode_output_cases.py"
spec = importlib.util.spec_from_file_location("codemode_output_cases", CASES_SCRIPT)
assert spec and spec.loader
cases_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cases_module)
CASES: list[dict[str, Any]] = cases_module.CASES
BY_ID = {case["id"]: case for case in CASES}

PROJECTIONS: dict[str, set[str]] = {
    "error-label": {"image-write-fails", "cut-spill-fails"},
    "cut-boundary": {"cut-astral-boundary"},
    "images-shown": {"many-images"},
}
# Cut under the native bound, not under Pi's limits (``output-limits``);
# ``cut-small-budget`` is cut the same under both (its token budget is
# below either bound).
OUTPUT_LIMITS = {
    "no-environment",
    "cut-by-units",
    "cut-cjk",
    "cut-by-lines",
    "cut-spill-fails",
    "cut-failed-script",
    "cut-astral-boundary",
}
_SURROGATE = re.compile("[\ud800-\udfff]")


def test_the_capture_is_of_these_cases():
    """The committed capture ran over exactly the cases this file runs,
    in the pinned Node, with Pi's limits and the native bound."""

    raw = (json.dumps(CASES, ensure_ascii=True, sort_keys=True) + "\n").encode()
    reference = EXPECTED["reference"]
    assert reference["cases_sha256"] == hashlib.sha256(raw).hexdigest()
    assert reference["node"] == "v26.13.0"
    assert reference["commit"] == "145f6b3a1f9239e82e587ad60a17290227ae1b55"
    assert EXPECTED["limits"]["native"] == {
        "maxBytes": NATIVE_LIMITS.max_bytes,
        "maxLines": NATIVE_LIMITS.max_lines,
    }
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    for limits in ("pi", "native"):
        assert list(EXPECTED["results"][limits]) == ids


# -- native over the same cases ------------------------------------------------------------


def _value_text(value: Any) -> str:
    """Pi ``valueText``: a string as is, anything else as compact JSON."""

    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def native_outcome(result: dict[str, Any]) -> ScriptOutcome:
    """The case's ``CodemodeResult`` as a Python script produces it."""

    output: list[str | ScriptImage] = []
    for item in result["output"]:
        if item["type"] == "image":
            output.append(ScriptImage(item["data"], item["mimeType"]))
        elif item.get("console"):
            output.append(ConsoleText(item["text"] + "\n"))
        else:
            output.append(item["text"])
    if result["ok"] and "value" in result:
        output.append(_value_text(result["value"]))
    error = None
    if not result["ok"]:
        raw = result["error"]
        message = raw["message"]
        if raw["kind"] == "script":
            message = raw.get("stack") or f"{raw.get('name') or 'Error'}: {message}"
        error = ScriptError(ErrorKind(raw["kind"]), message)
    return ScriptOutcome(error=error, output=tuple(output))


def _digest(data: str | bytes) -> dict[str, Any]:
    if isinstance(data, str):
        units = len(data) + sum(1 for char in data if ord(char) > 0xFFFF)
        # As TextEncoder: a lone surrogate is U+FFFD.
        encoded = _SURROGATE.sub("\ufffd", data).encode("utf-8")
        return {
            "kind": "text",
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "length": units,
        }
    return {
        "kind": "bytes",
        "sha256": hashlib.sha256(data).hexdigest(),
        "length": len(data),
    }


class Recorder:
    """The capture's writer: ``<dir>/<name>``, or the case's error."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.writes: list[dict[str, Any]] = []

    def __call__(self, name: str, data: str | bytes) -> Written:
        error = (
            NO_ENV if self.spec.get("missing") else self.spec.get("fail", {}).get(name)
        )
        self.writes.append({"name": name, **_digest(data), "ok": error is None})
        if error is not None:
            return Written(error=error)
        return Written(path=f"{self.spec['dir']}/{name}")


def native(case: dict[str, Any]) -> dict[str, Any]:
    recorder = Recorder(case["write"])
    formatted = format_result(
        native_outcome(case["result"]),
        generated_images=case["generatedImages"],
        wall_ms=case["wallMs"],
        max_output_tokens=case["maxOutputTokens"],
        calls=[
            ToolCallRecord(call["name"], CallStatus(call["status"]))
            for call in case["calls"]
        ],
        limits=NATIVE_LIMITS,
        write=recorder,
    )
    return {
        "content": formatted.content,
        "fullOutputPath": formatted.full_output_path,
        "writes": recorder.writes,
    }


# -- the declared projections ------------------------------------------------------------------


def _texts(result: dict[str, Any], change: Any) -> dict[str, Any]:
    content = [
        {**block, "text": change(block["text"])} if block["type"] == "text" else block
        for block in result["content"]
    ]
    return {**result, "content": content}


_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def label_error(error: str) -> str:
    """Decision 9's one-line error, written out here rather than taken from
    the formatter: lone surrogates as U+FFFD, control characters as spaces,
    cut to 200 UTF-16 units with ``...`` (the cases' errors are BMP)."""

    text = _CONTROL.sub(" ", _SURROGATE.sub("\ufffd", error))
    assert all(ord(char) <= 0xFFFF for char in text)
    return text if len(text) <= 200 else text[:197] + "..."


def test_the_label_error_is_one_line_of_200_units():
    error = cases_module.LONG_ERROR
    assert "\n" in error and "\t" in error and len(error) > 200
    label = label_error(error)
    assert len(label) == 200 and label.endswith("...")
    assert label.startswith("EACCES: permission denied while writing the file; ")
    assert not _CONTROL.search(label)
    assert label_error("disk full") == "disk full"


def error_label(result: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    errors = (
        [NO_ENV]
        if case["write"].get("missing")
        else case["write"].get("fail", {}).values()
    )

    def change(text: str) -> str:
        for error in errors:
            text = text.replace(error, label_error(error))
        return text

    return _texts(result, change)


def cut_boundary(result: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    return _texts(result, lambda text: _SURROGATE.sub("", text))


def images_shown(result: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    """Pi's blocks past the 16th image (labels and images only, in the
    declaring case) become native's "more images" line."""

    content = result["content"]
    images = [index for index, block in enumerate(content) if block["type"] == "image"]
    end = images[15] + 1
    rest = content[end:]
    labels = [block["text"] for block in rest[0::2]]
    assert [block["type"] for block in rest[1::2]] == ["image"] * len(labels)
    assert all(label.startswith("[Image ") for label in labels)
    saved = sum(1 for label in labels if label.startswith("[Image saved to "))
    where = f" to {case['write']['dir']}" if saved else ""
    more = (
        f"[{len(labels)} more images: {saved} saved{where}, "
        f"{len(labels) - saved} could not be saved]"
    )
    return {**result, "content": [*content[:end], {"type": "text", "text": more}]}


APPLY = {
    "error-label": error_label,
    "cut-boundary": cut_boundary,
    "images-shown": images_shown,
}


def projected(case_id: str) -> dict[str, Any]:
    """Pi's capture with the native bound, under the case's declared
    projections; each must change it."""

    result = EXPECTED["results"]["native"][case_id]
    for name, cases in PROJECTIONS.items():
        if case_id in cases:
            changed = APPLY[name](result, BY_ID[case_id])
            assert changed != result, f"{name} no longer applies to {case_id}"
            result = changed
    return result


def by_name(writes: list[dict[str, Any]]) -> dict[str, Any]:
    named = {write["name"]: write for write in writes}
    assert len(named) == len(writes), "a file was written twice"
    return named


@pytest.mark.parametrize("case_id", [case["id"] for case in CASES])
def test_native_format_result_is_pis(case_id):
    expected = projected(case_id)
    observed = native(BY_ID[case_id])
    assert observed["content"] == expected["content"]
    assert observed["fullOutputPath"] == expected["fullOutputPath"]
    assert by_name(observed["writes"]) == by_name(expected["writes"])


def test_every_declared_projection_names_a_case():
    for cases in PROJECTIONS.values():
        assert cases and cases <= set(BY_ID)


def _block_digest(block: dict[str, Any]) -> dict[str, Any]:
    if block["type"] == "image":
        data = block["data"].encode()
        return {
            "type": "image",
            "sha256": hashlib.sha256(data).hexdigest(),
            "mimeType": block["mimeType"],
        }
    digest = _digest(block["text"])
    return {"type": "text", "sha256": digest["sha256"], "length": digest["length"]}


def test_pis_own_limits_differ_only_where_the_native_bound_cuts():
    """``output-limits``: Pi's capture with its own limits equals the one
    with the native bound but for the cases only the native bound cuts."""

    differ = set()
    for case in CASES:
        bound = EXPECTED["results"]["native"][case["id"]]
        own = EXPECTED["results"]["pi"][case["id"]]
        same = (
            [_block_digest(block) for block in bound["content"]] == own["content"]
            and bound["fullOutputPath"] == own["fullOutputPath"]
            and bound["writes"] == own["writes"]
        )
        if not same:
            differ.add(case["id"])
            assert (
                bound["fullOutputPath"] is not None
                or case["write"].get("missing")
                or ("output.txt" in case["write"].get("fail", {}))
            )
            assert own["fullOutputPath"] is None
    assert differ == OUTPUT_LIMITS


def test_image_data_round_trips():
    """The capture's image blocks carry the cases' base64 data unchanged."""

    for case in CASES:
        for block in EXPECTED["results"]["native"][case["id"]]["content"]:
            if block["type"] == "image":
                assert base64.b64decode(block["data"], validate=True)
