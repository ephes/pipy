"""DE36d: the native replay fixture ``codemode-replay-v1``.

``tests/fixtures/durable/codemode-replay-v1.expected.json`` pins, for each
scenario, what a durable codemode rerun does after an in-process cut on
Memory and on SQLite (both must equal the one value): the journal and run
documents it found (after the test's storage edit), the rerun's calls,
idles, deliveries, launches and admissions, the stored journal at its end,
the outcome it stored, the nested-call keys and the fixture tools' runs.
The scenarios are Pi's restart cases (``test/codemode.test.ts`` at the pin,
named in ``PI_CASES``): replay in journal order, globals from the journal,
release of a rerun without entries, a count recorded on replay, and one
scenario per divergence text (count, first run, waits without a call,
global arguments, target, admitted key, fingerprint, ended too early).

The harness is ``test_durable_codemode_replay.py``'s in-process rerun with
DE36b's ``gate`` tool; the call's clock is a counter from Pi's
``STARTED_AT`` and its seed is 1, so every value is the same on every run
and backend. The fingerprint's wasmtime version is kept to its major
version and the result layout's wall time is masked, as in
``codemode-journal-v1``. The fixture is native (Pi's guest is JavaScript);
``codemode-replay-v1.manifest.json`` pins the Pi sources it follows, the
native closure and the declared differences to Pi (DE35 decisions 30, 31).

To rewrite the fixture after an intended change, run this file serially
with ``PIPY_CODEMODE_REPLAY_FIXTURE=write`` (``-p no:xdist``), run it again
without the variable, and rehash the manifests.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from test_codemode_journal_fixture import fingerprint
from test_durable_codemode_divergence import EARLY as ENDS_EARLY
from test_durable_codemode_divergence import ENDED_EARLY
from test_durable_codemode_release import (  # noqa: F401 - fixtures
    admitted_both,
    backend_fixture,
    gate_fixture,
    gate_runs,
    rig_fixture,
)
from test_durable_codemode_replay import (
    CLOCKED,
    DIVERGED,
    GLOBALS,
    SWITCH,
    THREE,
    Attempts,
    counter_clock,
    edit,
    entries_after,
    store_texts,
    stored_docs,
)
from test_durable_codemode_tool import needs_runtime, nested_keys, runs

from pipy_harness.native.codemode import deterministic
from pipy_harness.native.durable.codemode_docs import result_text

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/durable"
EXPECTED = FIXTURES / "codemode-replay-v1.expected.json"
MANIFEST = FIXTURES / "codemode-replay-v1.manifest.json"
JOURNAL_MANIFEST = FIXTURES / "codemode-journal-v1.manifest.json"
WRITE = os.environ.get("PIPY_CODEMODE_REPLAY_FIXTURE") == "write"

# Pi's STARTED_AT (``counter_clock``'s first value) and the pinned seed.
STARTED_AT = 1_768_471_200_000
SEED = 1

PIN = "145f6b3a1f9239e82e587ad60a17290227ae1b55"
SOURCES = {
    "packages/durable/src/codemode/codemode.ts",
    "packages/durable/src/harness/tool.ts",
    "packages/durable/test/codemode.test.ts",
    "packages/durable/test/harness-nested-tools-restart.test.ts",
}
CLOSURE = {
    "src/pipy_harness/native/catalog_types.py",
    "src/pipy_harness/native/codemode/deterministic.py",
    "src/pipy_harness/native/codemode/host.py",
    "src/pipy_harness/native/codemode/host_globals.py",
    "src/pipy_harness/native/codemode/outcome.py",
    "src/pipy_harness/native/codemode/prelude.py",
    "src/pipy_harness/native/codemode/result.py",
    "src/pipy_harness/native/codemode/runtime.py",
    "src/pipy_harness/native/codemode/worker.py",
    "src/pipy_harness/native/durable/codemode_discovery.py",
    "src/pipy_harness/native/durable/codemode_docs.py",
    "src/pipy_harness/native/durable/codemode_journal.py",
    "src/pipy_harness/native/durable/codemode_model_tools.py",
    "src/pipy_harness/native/durable/codemode_models.py",
    "src/pipy_harness/native/durable/codemode_output.py",
    "src/pipy_harness/native/durable/codemode_tool.py",
    "src/pipy_harness/native/durable/tool_nested.py",
    # The fixture and stress tests and every test module they import,
    # directly or through another (``test_the_closure_pins_every_test_input``).
    "tests/codemode_driver.py",
    "tests/durable/coding_images_support.py",
    "tests/durable/generation_support.py",
    "tests/durable/test_codemode_journal_fixture.py",
    "tests/durable/test_codemode_replay_fixture.py",
    "tests/durable/test_codemode_replay_stress.py",
    "tests/durable/test_durable_codemode_closing.py",
    "tests/durable/test_durable_codemode_divergence.py",
    "tests/durable/test_durable_codemode_release.py",
    "tests/durable/test_durable_codemode_replay.py",
    "tests/durable/test_durable_codemode_tool.py",
    "tests/durable/test_durable_tool_search.py",
    "tests/durable/test_tool_boundaries.py",
    "tests/durable/test_tool_execution.py",
    "tests/durable/tool_support.py",
    "tests/fixtures/durable/codemode-replay-v1.expected.json",
}
# ``codemode-journal-v1``'s differences, as DE36a and DE36b left them
# (``rerun-interim`` retired), and DE36's own.
JOURNAL_DIFFERENCES = {
    "guest-language",
    "fingerprint",
    "random-stream",
    "start-clock",
    "weak-references",
    "declared-limits",
    "globals-keyword-arguments",
    "module-version",
    "store-text-form",
    "store-at-receipt",
    "ordinary-store",
    "output-bound",
    "output-layout",
    "error-property-spelling",
    "call-rows",
    "nested-calls-in-turn",
    "model-globals",
}
REPLAY_DIFFERENCES = {
    "globals-without-effects",
    "foreign-end",
    "earlier-one-read",
    "json-equality",
    "local-refusal",
    "children-end-in-closing-commit",
    "pinned-limits",
    "argument-previews",
    "describe-spelling",
}


# -- the scenarios --------------------------------------------------------------------------


def _drop_issued_after(_run: dict[str, Any], journal: dict[str, Any]) -> None:
    assert journal["entries"][0]["issuedAfter"] == 2
    del journal["entries"][0]["issuedAfter"]


def _changed_issued_after(_run: dict[str, Any], journal: dict[str, Any]) -> None:
    journal["entries"][0]["issuedAfter"] = 5


def _changed_first_issued(_run: dict[str, Any], journal: dict[str, Any]) -> None:
    journal["firstIssued"] = 3


def _call_never_made(_run: dict[str, Any], journal: dict[str, Any]) -> None:
    journal["entries"].append({"id": 99, "at": journal["entries"][0]["at"]})


def _edited_descriptions(run: dict[str, Any], _journal: dict[str, Any]) -> None:
    for tool in run["start"]["tools"]:
        tool["description"] = "EDITED " + tool["description"]


def _store(value: dict[str, Any], *, entries: bool = True) -> Callable[..., None]:
    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts(value)
        if not entries:
            journal["entries"] = []

    return change


def _another_fingerprint(run: dict[str, Any], _journal: dict[str, Any]) -> None:
    run["start"]["fingerprint"] = "another sandbox"


HELD_THEN_LIVE = """\
a = tools.gate({"v": 1})
b = tools.echo({"v": 2})
text(f"{a} {b}")
"""
ARRIVAL_GATED = """\
held = tools.gate.submit({"v": 1})
found = search_tools("echo", limit=1)
text(f"{found[0]['name']} {held.result()}")
"""


def _first_count_committed(event: str, value: Any) -> bool:
    entries = value["entries"] if event == "journal" else []
    return bool(entries) and entries[0].get("issuedAfter") is not None


ADMITTED_KEY = 'tools.echo({"v": load("k") or "a"})\ntools.gate({"v": 1})\n'


@dataclass(frozen=True)
class Scenario:
    code: str
    # A new cut per run: a cut may count what it saw.
    cut: Callable[[], Callable[[str, Any], bool]]
    change: Callable[[dict[str, Any], dict[str, Any]], None] | None = None
    store: dict[str, Any] = field(default_factory=dict)
    # Open the gate once the rerun launches a call.
    opens_gate: bool = False
    # Open the gate at this event of the first attempt.
    first_opens_gate: Callable[[str, Any], bool] | None = None
    # The stored text a divergence ends with.
    diverges: str | None = None
    # The rerun's fingerprint check waits until its run accepted a call, so
    # the outcome's call rows (DE37b) list that call on every run.
    checks_after_a_call: bool = False


SCENARIOS: dict[str, Scenario] = {
    # One result journaled: the rerun replays it, releases and goes on live.
    "replay-sequential": Scenario(CLOCKED, lambda: entries_after(1)),
    # Decision 12: the global issued after the gate call arrives first; the
    # gate opens once the count after it is committed, so the journal holds
    # the global (with its count), then the gate, on every run.
    "replay-arrival-order": Scenario(
        ARRIVAL_GATED, lambda: entries_after(2), first_opens_gate=_first_count_committed
    ),
    # Globals from the journal, also with the start edited; None stays None.
    "replay-globals": Scenario(GLOBALS, lambda: entries_after(3), _edited_descriptions),
    # The gate admitted and running, nothing journaled: released at seq 0,
    # reattached to its key, then live for the echo. One admitted call, so
    # the trace has one order (two submitted calls may admit in either).
    "rerun-without-journal": Scenario(
        HELD_THEN_LIVE, lambda: admitted_both(1), opens_gate=True
    ),
    # The count after result 1 is recorded once the replay acknowledges it.
    "count-recorded-on-replay": Scenario(
        THREE, lambda: entries_after(2), _drop_issued_after
    ),
    "diverged-count": Scenario(
        THREE,
        lambda: entries_after(2),
        _changed_issued_after,
        diverges="after result 1 it had made 2 calls, where it had made 5",
    ),
    "diverged-first-run": Scenario(
        THREE,
        lambda: entries_after(2),
        _changed_first_issued,
        diverges="its first run made 1 calls, where it had made 3",
    ),
    "diverged-waits-without-call": Scenario(
        THREE,
        lambda: entries_after(1),
        _call_never_made,
        diverges="it waits without making call 99, which it made before",
    ),
    "diverged-global-arguments": Scenario(
        SWITCH,
        lambda: entries_after(1),
        _store({"tool": False, "q": "github"}),
        store={"tool": False, "q": "echo"},
        diverges='call 1 is search_tools({"query":"github","limit":1,"namespace":null}),'
        " but was a call to search_tools",
    ),
    "diverged-target": Scenario(
        SWITCH,
        lambda: entries_after(1),
        _store({"tool": False, "q": "echo"}),
        store={"tool": True, "v": 1},
        diverges='call 1 is search_tools({"query":"echo","limit":1,"namespace":null}),'
        " but was a tool call",
    ),
    "diverged-admitted-key": Scenario(
        ADMITTED_KEY,
        lambda: entries_after(1),
        _store({"k": "other"}, entries=False),
        store={"k": None},
        diverges='call 1 is tools.echo({"v":"other"}), but was tools.echo({"v":"a"})',
    ),
    "diverged-fingerprint": Scenario(
        THREE,
        lambda: entries_after(1),
        _another_fingerprint,
        diverges="The script cannot resume: the sandbox changed since it started "
        "(another sandbox -> <fingerprint>).",
        checks_after_a_call=True,
    ),
    "diverged-ended-early": Scenario(
        ENDS_EARLY,
        lambda: entries_after(2),
        _store({"stop": True}),
        store={"stop": False},
        diverges=ENDED_EARLY.format(seq=1),
    ),
}

# Pi's case (``test/codemode.test.ts`` at the pin) each scenario follows.
PI_CASES = {
    "replay-sequential": "resumes a script after a restart without running its "
    "finished calls again",
    "replay-arrival-order": "replays results in the order they arrived, not the "
    "order the calls were made",
    "replay-globals": "journals globals with their results and hands a replay the "
    "recorded ones",
    "rerun-without-journal": "checks a rerun's calls against an earlier attempt's "
    "before admitting any later call",
    "count-recorded-on-replay": "records a count the live run never recorded as "
    "soon as a replay acknowledges it",
    "diverged-count": "ends the call when a resumed script made a different number "
    "of calls than before",
    "diverged-first-run": "ends the call when a resumed script made a different "
    "number of calls than before",
    "diverged-waits-without-call": "ends the call at once when a resumed script "
    "waits without making a call it made before",
    "diverged-global-arguments": "ends the call when a resumed script calls a "
    "global with other arguments",
    "diverged-target": "ends the call when a rerun makes a global call where an "
    "earlier attempt made a tool call",
    "diverged-admitted-key": "ends the call when a resumed script makes a call an "
    "earlier attempt admitted with other arguments",
    "diverged-fingerprint": "refuses to resume when the sandbox's fingerprint or "
    "the code mode version changed",
    "diverged-ended-early": "ends the call when a resumed script ends where it went "
    "on before",
}


# -- the fixture ----------------------------------------------------------------------------


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


_WALL_TIME = re.compile(r"Wall time [0-9.]+ seconds")


def masked(value: Any) -> Any:
    """The wasmtime version kept to its major version and the wall time
    masked, in every string; a call row's ``durationMs`` (real time,
    DE37b) masked too."""
    if isinstance(value, str):
        return fingerprint(_WALL_TIME.sub("Wall time <seconds> seconds", value))
    if isinstance(value, list | tuple):
        return [masked(item) for item in value]
    if isinstance(value, dict):
        return {
            key: "<ms>" if key == "durationMs" else masked(item)
            for key, item in value.items()
        }
    return value


_write_lock = threading.Lock()


def check(name: str, value: Any) -> None:
    """``value`` is the fixture's ``scenarios[name]`` (or becomes it in
    write mode)."""
    value = masked(json.loads(json.dumps(value)))
    if WRITE:
        with _write_lock:
            data: dict[str, Any] = (
                _load(EXPECTED)
                if EXPECTED.exists()
                else {
                    "schema_version": 1,
                    "startedAt": STARTED_AT,
                    "seed": SEED,
                    "scenarios": {},
                }
            )
            data["scenarios"][name] = value
            data["scenarios"] = dict(sorted(data["scenarios"].items()))
            EXPECTED.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        return
    expected = _load(EXPECTED)
    assert (expected["startedAt"], expected["seed"]) == (STARTED_AT, SEED)
    assert value == expected["scenarios"][name]


def test_the_fixture_lists_every_scenario():
    if WRITE:
        pytest.skip("write mode")
    assert set(_load(EXPECTED)["scenarios"]) == set(SCENARIOS) == set(PI_CASES)


# -- the manifest ---------------------------------------------------------------------------


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_manifest_is_closed_and_current():
    """The manifest pins Pi's sources at the reference commit, the native
    closure by content and the declared differences to Pi; a changed closure
    file needs the fixture rerun and a rehash."""

    manifest = _load(MANIFEST)
    assert manifest["schema_version"] == 1
    assert manifest["reference_commit"] == PIN
    assert set(manifest["sources"]) == SOURCES
    assert set(manifest["closure"]) == CLOSURE
    drift = {
        path: digest
        for path, digest in manifest["closure"].items()
        if _sha(ROOT / path) != digest
    }
    assert drift == {}, "codemode-replay-v1 closure drift: rerun and rehash"
    differences = manifest["declared_differences"]
    ids = [d["id"] for d in differences]
    assert len(ids) == len(set(ids))
    assert set(ids) == JOURNAL_DIFFERENCES | REPLAY_DIFFERENCES
    for difference in differences:
        assert set(difference) == {"id", "pi", "native", "owner"}, difference
        assert difference["pi"]["text"] and difference["native"]
        assert re.fullmatch(
            r"(DE3[56] decisions? [0-9, –]+|DE3[678][a-d]?|DE25e)", difference["owner"]
        ), difference
        if difference["id"] in REPLAY_DIFFERENCES:
            assert difference["pi"]["source"] in SOURCES, difference


def test_the_journal_fixtures_differences_carry_over_unchanged():
    """``codemode-journal-v1``'s declared differences are this fixture's
    too, word for word, except where a replay shows more (arrival order)."""
    ours = {d["id"]: d for d in _load(MANIFEST)["declared_differences"]}
    theirs = {d["id"]: d for d in _load(JOURNAL_MANIFEST)["declared_differences"]}
    assert set(theirs) == JOURNAL_DIFFERENCES
    for key, difference in theirs.items():
        if key == "nested-calls-in-turn":
            assert ours[key]["pi"] == difference["pi"]
            assert ours[key]["owner"] == difference["owner"]
            continue
        assert ours[key] == difference, key


# The environment pytest imported this module in, before any autouse fixture
# changed it for a test: module-level imports ran in it.
_IMPORT_ENV = dict(os.environ)

# Test inputs only a function loads (``test_tool_boundaries`` imports
# ``tool_support`` inside a test): the scan below does not follow imports
# inside functions, so they are pinned by hand (DE36d, review round 18).
BY_HAND = {"tests/durable/tool_support.py"}

# Run in a fresh interpreter on pytest's ``sys.path`` and in the environment
# the test modules were imported in: imports the two test modules, so Python
# itself runs every module-level import as it did when pytest collected them,
# and prints the loaded files under ``tests``.
_LOADED = """
import json, sys
from pathlib import Path
tests = Path(sys.argv[1])
sys.path[:] = json.loads(sys.argv[2])
import test_codemode_replay_fixture, test_codemode_replay_stress
print(json.dumps(sorted(
    str(Path(module.__file__).resolve())
    for module in list(sys.modules.values())
    if getattr(module, "__file__", None)
    and Path(module.__file__).resolve().is_relative_to(tests)
)))
"""


def _test_inputs() -> set[str]:
    """The fixture and stress tests and every module under ``tests`` their
    module-level imports load, directly or through another."""
    tests = ROOT / "tests"
    loaded = subprocess.run(
        [sys.executable, "-c", _LOADED, str(tests), json.dumps(sys.path)],
        env=_IMPORT_ENV,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert loaded.returncode == 0, loaded.stderr
    return {str(Path(path).relative_to(ROOT)) for path in json.loads(loaded.stdout)}


def test_the_closure_pins_every_test_input():
    """A test module the fixture's values come from changes them, so the
    closure holds every one."""
    tests = {
        path for path in CLOSURE if path.startswith("tests/") and path.endswith(".py")
    }
    assert BY_HAND <= tests
    assert tests == _test_inputs() | BY_HAND


@pytest.mark.skipif(
    not os.environ.get("PIPY_PI_SOURCE"),
    reason="PIPY_PI_SOURCE (a Pi checkout with the pinned commit) is not set",
)
def test_the_pi_sources_and_cases_are_the_pinned_ones():
    checkout = os.environ["PIPY_PI_SOURCE"]
    pinned: dict[str, bytes] = {}
    for path, digest in _load(MANIFEST)["sources"].items():
        pinned[path] = subprocess.run(
            ["git", "-C", checkout, "show", f"{PIN}:{path}"],
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        assert hashlib.sha256(pinned[path]).hexdigest() == digest, path
    tests = pinned["packages/durable/test/codemode.test.ts"].decode()
    for scenario, case in PI_CASES.items():
        assert f'"{case}"' in tests or f"'{case}'" in tests, scenario


# -- the reruns -----------------------------------------------------------------------------


def check_after_a_call(monkeypatch: pytest.MonkeyPatch, port: Attempts) -> None:
    """Hold the rerun's ``_Started`` event until its run accepted a call
    (the guest sends its first call before it waits for a reply)."""
    real_dispatch = deterministic._dispatch

    def dispatch(channel: Any, callbacks: Any, event: object) -> None:
        if isinstance(event, deterministic._Started) and port.phase == "rerun":
            for _ in range(3000):
                if channel._run_ref.unanswered() or channel.finished.is_set():
                    break
                threading.Event().wait(0.01)
        real_dispatch(channel, callbacks, event)

    monkeypatch.setattr(deterministic, "_dispatch", dispatch)


@needs_runtime
@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_the_rerun_traces(rig, tmp_path, monkeypatch, gate, name):
    scenario = SCENARIOS[name]
    rig.store.update(scenario.store)
    counter_clock(monkeypatch)
    seen: dict[str, Any] = {}

    def between(api: Any) -> None:
        if scenario.change is not None:
            edit(scenario.change)(api)
        seen["found"] = stored_docs(api)
        seen["foundKeys"] = nested_keys(rig.session)

    def after(api: Any) -> None:
        seen["stored"] = stored_docs(api)

    def rerun_hook(event: str, _value: Any) -> None:
        if event == "launch" and scenario.opens_gate:
            gate.opened.set()

    inner = scenario.cut()

    def cut(event: str, value: Any) -> bool:
        if scenario.first_opens_gate is not None and scenario.first_opens_gate(
            event, value
        ):
            gate.opened.set()
        return inner(event, value)

    port = Attempts(tmp_path, cut, between, after=after)
    port.rerun_hook = rerun_hook
    if scenario.checks_after_a_call:
        check_after_a_call(monkeypatch, port)
    result = rig.run(scenario.code, port)
    # The stored outcome as stored, its ``details`` included (DE37b).
    (stored,) = [v for p, e, v in port.events if p == "rerun" and e == "result"]
    assert result_text(stored) == result.content.value
    assert result.is_error is (scenario.diverges is not None), result.content.value
    if scenario.diverges is not None:
        # The rerun's guest is the first attempt's.
        (seen_print,) = port.of("first", "fingerprint")
        text = result.content.value.replace(seen_print, "<fingerprint>")
        assert text.removeprefix(DIVERGED) == scenario.diverges
    check(
        name,
        {
            "found": seen["found"],
            "foundKeys": seen["foundKeys"],
            "calls": [
                [c.id, c.target, c.name, c.args] for c in port.of("rerun", "call")
            ],
            "idles": port.of("rerun", "idle"),
            "delivered": port.of("rerun", "delivered"),
            "launches": port.of("rerun", "launch"),
            "admissions": port.of("rerun", "admission"),
            "journal": seen["stored"]["journal"],
            "result": stored,
            "nestedKeys": nested_keys(rig.session),
            "runs": sorted(runs(tmp_path)),
            "gateRuns": sorted(gate_runs(tmp_path)),
        },
    )
