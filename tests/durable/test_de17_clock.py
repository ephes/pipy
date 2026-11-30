"""Compare the manual timer driver with Pi's observed sleep deadline and calls."""

import json
from pathlib import Path

import pytest
from de17_clock import Clock

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/durable"


@pytest.mark.parametrize(("case", "fire_at"), [("due", 1500), ("late", 1550)])
def test_nap(case, fire_at):
    clock = Clock(1000)
    resumed = []
    timer = clock.arm(500, lambda: resumed.append(clock.now))
    samples = []
    for now in (1499, 1000):
        clock.advance_to(now)
        clock.fire_due()
        clock.fire_due()
        samples.append({"now": now, "until": timer.at, "calls": len(resumed)})
    clock.advance_to(fire_at)
    assert not resumed
    clock.fire_due()
    clock.fire_due()
    capture = json.loads((FIXTURES / "de17-clock.json").read_text())
    assert {"armedAt": timer.at, "samples": samples, "resumed": resumed} == capture[
        case
    ]


def test_host_can_deliver_a_stale_callback_after_disarm():
    clock = Clock(1000)
    calls = []
    stale = clock.arm(10, lambda: calls.append("stale"))
    stale.disarm()
    clock.arm(20, lambda: calls.append("live"))
    clock.advance_to(1030)
    clock.fire_due()
    assert calls == ["live"]
    stale.late_fire()
    assert calls == ["live", "stale"]


def test_pinned_invocation_disarm_and_replacement_clock():
    stale = json.loads((FIXTURES / "de17-clock.json").read_text())["stale"]
    assert stale == {"disarmed": True, "calls": []}
    assert json.loads((FIXTURES / "de17-poll-clock.json").read_text()) == {
        "pollAt": 1010,
        "reopenedAt": 1000,
        "restarts": 1,
        "status": "unanswered",
        "reason": "interrupted",
        "requests": 1,
        "polls": 1,
        "cancelledOriginal": True,
    }
