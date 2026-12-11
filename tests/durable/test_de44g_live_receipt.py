"""DE44g limit 8: the live provider receipt stays content-free and whole.

``tests/fixtures/durable/de44g-live-receipt-v1.json`` records the adoption
rehearsal run against one live provider (``test_adoption_rehearsal_live.py``,
opt-in). These offline checks keep it honest: every path and mode the live
rehearsal runs is recorded with its outcome, the call counts add up, every
run (failed ones included) counts against the budget, the live finding is
named in the work order, and nothing private is in it: no prompt or answer
text, no sentinel, no credential, account or request identifier.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = ROOT / "tests/fixtures/durable/de44g-live-receipt-v1.json"
SPEC = ROOT / "docs/specs/2026-12-09-durable-de44-slices.md"
VALUE = json.loads(RECEIPT.read_text())
TEXT = RECEIPT.read_text()

PATHS = {
    "fresh_store": {
        "tui_new_store_killed",
        "print_resume",
        "rpc_held_steer_killed",
        "competing_writer",
        "read_only_viewer",
        "json_kill_switch_recovery",
        "sdk_sqlite_exact_open",
        "tui_reopen",
        "rpc_cancel_mid_stream",
        "completed_reopen",
    },
    "migrated_session": {
        "migrate_stage_validate_activate",
        "sdk_through_frozen_tree_path",
        "rpc_by_id_killed",
        "json_resume",
        "print_by_prefix",
        "tui_imported_branch_once",
        "rpc_retry_after_injected_503",
        "completed_reopen",
        "reverse_then_choice_and_stage_refusal",
    },
    "clone_fork_memory": {
        "rpc_new_store",
        "rpc_clone_answers",
        "rpc_fork_answers",
        "print_reopen_by_id",
        "sdk_memory_ephemeral_with_tools",
    },
}


def test_identity_and_binding():
    assert VALUE["schema_version"] == 1 and VALUE["slice"] == "DE44g-live"
    assert (VALUE["provider"], VALUE["model"]) == ("openai-codex", "gpt-6-luna")
    assert re.fullmatch(r"[0-9a-f]{40}", VALUE["base_revision"])
    assert VALUE["policy"]["PIPY_DURABLE_DEFAULT"] == "1"


def test_every_path_and_mode_has_an_outcome():
    assert set(VALUE["paths"]) == set(PATHS)
    for name, modes in PATHS.items():
        recorded = VALUE["paths"][name]["modes"]
        assert set(recorded) == modes, name
        for mode, outcome in recorded.items():
            assert isinstance(outcome, str) and outcome, (name, mode)
            assert outcome.startswith(("pass", "busy", "same", "refused")), mode


def test_call_counts_add_up():
    paths = VALUE["paths"].values()
    assert VALUE["provider_calls"] == sum(p["provider_calls"] for p in paths)
    for path in paths:
        assert sum(path["transports"].values()) == path["provider_calls"]
    # Every live run counts against the budget, failed ones too, and each
    # path's facts come from one numbered run of that path.
    runs = VALUE["runs"]
    assert [r["id"] for r in runs] == list(range(1, len(runs) + 1))
    assert VALUE["provider_calls_total"] == sum(r["provider_calls"] for r in runs)
    for name in PATHS:
        assert type(VALUE["paths"][name]["run"]) is int, name
        (supplier,) = [r for r in runs if r["id"] == VALUE["paths"][name]["run"]]
        assert supplier["path"] == name
        assert supplier["provider_calls"] == VALUE["paths"][name]["provider_calls"]


def test_usage_totals_are_their_sums():
    for name in ("fresh_store", "migrated_session"):
        usage = VALUE["paths"][name]["usage"]
        parts = ("input", "output", "cacheRead", "cacheWrite")
        assert usage["total"] == sum(usage[k] for k in parts)
        assert usage["output"] > 0


def test_findings_are_named_in_the_work_order():
    spec = SPEC.read_text()
    for finding in VALUE["findings"]:
        assert finding["id"] in spec
    assert "de44g-live-receipt-v1.json" in spec


def test_content_free():
    lowered = TEXT.lower()
    for forbidden in (
        "zq-private-sentinel",
        "legacy question",
        "call ls",
        "count from",
        "hyphen",
        "bearer",
        "access_token",
        "refresh_token",
        "account",
        "chatgpt",
        "@",
    ):
        assert forbidden not in lowered, forbidden
    # No identifiers besides the base revision: request, response, account
    # or session IDs would show up as long hex or token-like runs.
    long_runs = set(re.findall(r"[0-9a-f]{20,}", TEXT))
    assert long_runs == {VALUE["base_revision"]}
    assert not re.search(
        r"(resp|req|sess|acct|user)[-_][A-Za-z]*\d[A-Za-z0-9]{6,}", TEXT
    )


def test_cache_and_session_identity_on_the_wire():
    """One cache key per session, kept across processes and new for each
    child and ephemeral session; the session header carries it."""
    states = VALUE["paths"]["clone_fork_memory"]["durable_states"]
    classes = states["cache_key_classes"]
    assert classes["K"] == classes["P"]
    firsts = [classes[w][0] for w in "KLMN"]
    assert len(set(firsts)) == 4 and 0 not in firsts
    assert states["cache_key_kept_across_processes"] is True
    assert states["cache_key_new_per_child_and_ephemeral_session"] is True
    assert states["session_header_equals_cache_key"] is True


def test_live_helpers_read_the_wrapper_outcomes(tmp_path):
    # The live wrapper notes every request handed to the transport as
    # ``attempt`` (with its cache key and session header) and its first
    # event or error status as ``delivered``; the live checks must read
    # those rows, or a live run fails after spending its calls.
    import test_adoption_rehearsal_live as live

    rows = [
        ("A", 0, 3, "websocket", "attempt", "k1", "k1"),
        ("A", 0, 3, "websocket", "delivered", None, None),
        ("A", 1, 5, "websocket", "attempt", "k1", "k1"),
        ("A", 1, 5, "websocket", "delivered", None, None),
        ("A", 1, 5, "websocket", "held", None, None),
        # The resume: a websocket that fails to open, then SSE delivers.
        ("A", 1, 5, "websocket", "attempt", "k1", "k1"),
        ("A", 1, 5, "sse", "attempt", "k1", "k1"),
        ("A", 1, 5, "sse", "delivered", None, None),
        ("B", 0, 7, "sse", "attempt", "k2", "k2"),
    ]
    with sqlite3.connect(tmp_path / "effects.sqlite") as db:
        db.execute(
            "CREATE TABLE calls (word TEXT, after INT, items INT, transport TEXT, "
            "outcome TEXT, pid INT, key TEXT, header TEXT)"
        )
        db.executemany("INSERT INTO calls VALUES (?, ?, ?, ?, ?, 1, ?, ?)", rows)
    db.close()

    assert live.provider_calls(tmp_path) == ["A", "A+", "A+", "A+", "B"]
    assert live.resent_once(tmp_path, "A")
    assert live.cache_keys(tmp_path) == {"A": [1, 1, 1, 1], "B": [2]}
    assert live.first_key(tmp_path, "B") == "k2"
