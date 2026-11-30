"""Compare U04 reopen decisions and absolute delays with pinned Pi observations."""

import json
from pathlib import Path

import pytest

from pipy_harness.native.durable.generation_backoff import (
    AttemptDecision,
    GenerationRetry,
    classify_attempt,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/durable"
POLICY = GenerationRetry(True, 2, 100, 250)


@pytest.mark.parametrize(
    ("phase", "event", "attempt", "action", "at"),
    [
        ("request", "resume", 1, "request", None),
        ("poll", "resume", 1, "sleep", 1010),
        ("request", "cut_off", 1, "retry_request", 1100),
        ("poll", "cut_off", 1, "retry_poll", 1100),
        ("poll", "cut_off", 2, "retry_poll", 1200),
        ("request", "cut_off", 3, "interrupted", None),
        ("poll", "retryable_error", 1, "retry_request", 1100),
        ("request", "retryable_error", 3, "failed", None),
        ("request", "permanent_error", 1, "failed", None),
        ("request", "overflow", 1, "overflow", None),
    ],
)
def test_attempts(phase, event, attempt, action, at):
    assert classify_attempt(
        phase,
        event,
        policy=POLICY,
        attempt=attempt,
        now=1000,
        poll_at=1010,
    ) == AttemptDecision(action, at)


@pytest.mark.parametrize(
    ("attempt", "delay"), [(1, 100), (2, 200), (3, 250), (1000000, 250)]
)
def test_capped_absolute_due_time(attempt, delay):
    assert POLICY.due_at(1234, attempt) == 1234 + delay


@pytest.mark.parametrize("now", [1010, 1050])
def test_due_poll_after_clean_close(now):
    assert classify_attempt(
        "poll", "resume", policy=POLICY, attempt=1, now=now, poll_at=1010
    ) == AttemptDecision("poll")


@pytest.mark.parametrize(
    ("name", "status", "requests", "polls", "actions"),
    [
        ("request-crash", "done", 2, 0, ["retry_request"]),
        ("poll-crash", "done", 1, 2, ["retry_poll"]),
        ("clean-close", "done", 2, 0, ["request"]),
        ("exhausted", "unanswered", 2, 0, ["retry_request", "interrupted"]),
    ],
)
def test_classification_matches_observed_reopen(name, status, requests, polls, actions):
    trace = json.loads((FIXTURES / "de17-retry.json").read_text())[name]
    assert (trace["status"], trace["requests"], trace["polls"]) == (
        status,
        requests,
        polls,
    )
    assert not trace["cancelledOriginal"]
    seen = []
    for row in trace["opens"]:
        decision = classify_attempt(
            row["phase"],
            "cut_off" if row["restarts"] is not None else "resume",
            now=row["now"],
            attempt=row["attempt"],
            poll_at=row.get("pollAt"),
            policy=GenerationRetry(name != "clean-close", 1, 100),
        )
        seen.append(decision.action)
        if "retry" in row:
            retry = row["retry"]
            assert decision.action == "retry_" + retry["next"]
            assert (
                decision.at
                == retry["at"]
                == retry["checkpointUntil"]
                == retry["storedUntil"]
                == retry["liveAt"]
            )
            assert retry["liveAttempt"] == retry["checkpointAttempt"] == row["attempt"]
            assert retry["requestsBeforeDue"] == 1
            assert retry["pollsBeforeDue"] == int(row["phase"] == "poll")
        else:
            assert decision.at is None
    assert seen == actions
    if name == "exhausted":
        assert trace["reason"] == "interrupted"
    if name == "poll-crash":
        first = trace["opens"][0]
        assert first["now"] < first["pollAt"]
        assert first["retry"]["keptHandle"] and trace["samePollHandle"]


def test_no_budget_to_retry_a_cut_off_poll_on_an_earlier_clock():
    row = json.loads((FIXTURES / "de17-poll-clock.json").read_text())
    decision = classify_attempt(
        "poll",
        "cut_off",
        policy=GenerationRetry(False, 3, 100),
        now=row["reopenedAt"],
        attempt=1,
        poll_at=row["pollAt"],
    )
    assert decision == AttemptDecision(row["reason"])
    assert row["cancelledOriginal"]


def test_zero_base_at_the_binary64_exponent_boundary():
    policy = GenerationRetry(True, 1025, 0, 250)
    assert policy.due_at(1000, 1024) == 1000
    assert policy.due_at(1000, 1025) == 1250
