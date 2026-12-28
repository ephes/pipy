"""DE33b: the durable edit core against Pi durable 1.12.0 and native.

The expected values are captures of Pi durable's own ``edit-diff.ts`` and
``prepareEditArguments`` (pin ``145f6b3a``, jsdiff 8.0.4;
``scripts/durable_reference/edit_core_capture.mts`` over
``edit_core_cases.py``): Pi ``tools.test.ts``'s edit cases, the edit-diff
rules those do not reach, and seeded random edits. The durable module must
give exactly those values; the native coding-agent core
(``native/tools/edit_diff.py``), whose functions the durable module reuses,
must agree wherever Pi durable's rule is the same, and the one place it does
not (JSON that ``JSON.parse`` refuses) is pinned as a difference fixed in
the durable module.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pipy_harness.native.durable.coding_tools import edit_diff as durable_diff
from pipy_harness.native.durable.coding_tools.edit import (
    INVALID_EDITS,
    edit_content,
    prepare_edit_arguments,
    validate_edit_input,
    write_result_text,
)
from pipy_harness.native.tools import edit_diff as native_diff
from pipy_harness.native.tools.edit import EditTool

FIXTURE = Path(__file__).parents[1] / "fixtures/durable/coding-edit-v1.expected.json"
CAPTURE = json.loads(FIXTURE.read_text())
EDITS = CAPTURE["edits"]
PREPARE = CAPTURE["prepare"]
PATCHES = CAPTURE["patches"]


def edits_of(case):
    return [durable_diff.Edit(e["oldText"], e["newText"]) for e in case["edits"]]


def durable(case):
    try:
        outcome = edit_content(case["raw"], edits_of(case), case["path"])
    except durable_diff.EditError as error:
        return {"error": str(error)}
    return {
        "content": outcome.content,
        "text": outcome.text,
        "details": outcome.details,
    }


def native(case):
    """The native coding-agent ``edit``'s core, as ``EditTool`` runs it."""
    edits = [native_diff.Edit(e["oldText"], e["newText"]) for e in case["edits"]]
    bom, content = native_diff.split_bom(case["raw"])
    ending = native_diff.detect_line_ending(content)
    try:
        base, new = native_diff.apply_edits_to_normalized_content(
            native_diff.normalize_to_lf(content), edits, case["path"]
        )
    except native_diff.EditError as error:
        return {"error": str(error)}
    diff, first = native_diff.generate_diff_string(base, new)
    details = {"diff": diff}
    if first is not None:
        details["firstChangedLine"] = first
    return {
        "content": bom + native_diff.restore_line_endings(new, ending),
        "details": details,
    }


def test_the_capture_covers_pi_tool_tests_rules_and_random_edits():
    assert CAPTURE["reference"]["commit"] == "145f6b3a1f9239e82e587ad60a17290227ae1b55"
    assert CAPTURE["reference"]["diff"] == "8.0.4"
    names = [case["name"] for case in EDITS]
    assert len(names) == len(set(names))
    outcomes = [case["expected"] for case in EDITS]
    assert sum("error" in o for o in outcomes) >= 10
    assert (
        sum(
            "\\ No newline at end of file" in o.get("details", {}).get("patch", "")
            for o in outcomes
        )
        >= 3
    )
    assert (
        sum(o.get("details", {}).get("patch", "").count("@@ -") > 1 for o in outcomes)
        >= 2
    )


@pytest.mark.parametrize("case", EDITS, ids=[case["name"] for case in EDITS])
def test_the_durable_edit_core_gives_pi_durables_values(case):
    assert durable(case) == case["expected"]


@pytest.mark.parametrize("case", EDITS, ids=[case["name"] for case in EDITS])
def test_the_native_core_follows_the_same_rule(case):
    """Everything but the patch is the native module's: pinned here."""
    expected = copy.deepcopy(case["expected"])
    expected.pop("text", None)
    expected.get("details", {}).pop("patch", None)
    assert native(case) == expected


def test_the_pi_tool_test_values():
    """Pi ``tools.test.ts``'s literal expectations, as written there."""
    by_name = {case["name"]: case for case in EDITS}
    disjoint = durable(by_name["disjoint edits and both diff formats"])
    assert disjoint["text"] == "Successfully replaced 2 block(s) in edit.txt."
    assert disjoint["content"] == "ALPHA\nbeta\nGAMMA\ndelta\n"
    assert "ALPHA" in disjoint["details"]["diff"]
    assert "GAMMA" in disjoint["details"]["diff"]
    assert disjoint["details"]["patch"] == (
        "--- edit.txt\n+++ edit.txt\n@@ -1,4 +1,4 @@\n"
        "-alpha\n+ALPHA\n beta\n-gamma\n+GAMMA\n delta\n"
    )
    assert "overlap" in durable(by_name["overlapping edits"])["error"]
    assert durable(by_name["missing target text"])["error"].startswith(
        "Could not find the exact text"
    )
    assert durable(by_name["duplicate target text"])["error"].startswith(
        "Found 3 occurrences"
    )
    assert durable(by_name["aborted edit, second"])["content"] == "ALPHA\nBETA\n"
    assert durable(by_name["edit through a symlink"])["content"] == "after\n"
    assert durable(by_name["BOM and CRLF"])["content"] == "﻿one\r\nTWO\r\n"


@pytest.mark.parametrize("case", PREPARE, ids=[json.dumps(c["input"]) for c in PREPARE])
def test_prepare_edit_arguments_repairs_like_pi_on_a_copy(case):
    arguments = copy.deepcopy(case["input"])
    assert prepare_edit_arguments(arguments) == case["expected"]
    assert arguments == case["input"]


def test_native_repair_differs_only_on_json_that_javascript_refuses():
    differing = [
        case["input"]
        for case in PREPARE
        if json.dumps(EditTool.prepare_arguments(case["input"]), default=str)
        != json.dumps(case["expected"])
    ]
    # Python's json takes NaN; JSON.parse does not, so Pi keeps the string.
    assert differing == [{"path": "f", "edits": "[NaN]"}]
    assert prepare_edit_arguments({"edits": "[1, -Infinity]"}) == {
        "edits": "[1, -Infinity]"
    }
    deep = "[" * 100_000 + "]" * 100_000
    assert prepare_edit_arguments({"edits": deep}) == {"edits": deep}


def test_validate_edit_input_needs_at_least_one_replacement():
    for edits in ([], "[]", None, {"oldText": "a", "newText": "b"}):
        with pytest.raises(durable_diff.EditError) as raised:
            validate_edit_input({"path": "f", "edits": edits})
        assert str(raised.value) == INVALID_EDITS
    with pytest.raises(durable_diff.EditError):
        validate_edit_input({"path": "f"})
    path, edits = validate_edit_input(
        {"path": "f", "edits": [{"oldText": "a", "newText": "b", "extra": 1}]}
    )
    assert (path, edits) == ("f", [durable_diff.Edit("a", "b")])
    assert INVALID_EDITS == (
        "Edit tool input is invalid. edits must contain at least one replacement."
    )


def test_the_write_result_text():
    assert write_result_text("a/b.txt") == "Successfully wrote to a/b.txt"


@pytest.mark.parametrize("case", PATCHES, ids=[repr(c["new"])[:30] for c in PATCHES])
def test_the_unified_patch_gives_jsdiffs_text(case):
    """``generateUnifiedPatch`` called directly: empty sides, no change,
    CRLF lines, the missing final newline and context sizes."""
    options = {} if "context" not in case else {"context_lines": case["context"]}
    patch = durable_diff.generate_unified_patch(
        case["path"], case["old"], case["new"], **options
    )
    assert patch == case["expected"]
