"""DE36a1: replay of a durable codemode journal, the barrier and divergence.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``CodemodeCall``: ``execute`` from the found journal on,
``checkFingerprint``, ``onCall``, ``deliverReplayed``, ``onIdle``,
``diverge``, ``describe``) and ``test/codemode.test.ts``'s restart cases
that DE36a takes (see ``docs/specs/2026-12-08-durable-de36-slices.md``).

A rerun is forced in process on Memory and SQLite: one tool invocation
runs a first attempt that a test hook cuts at a seeded point (the attempt
fails as a stopped call does, DE35 decision 28, and stores nothing), lets
the test change storage, and runs a second attempt (the rerun) on the
same task, its documents and its nested-call keys. SQLite reruns after a
SIGKILL of the host process and a reopen are in
``test_durable_codemode_tool.py``.
"""

from __future__ import annotations

import asyncio
import enum
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from codemode_driver import JumpClock
from test_durable_codemode_tool import (
    GITHUB,
    Echo,
    codemode_result,
    needs_runtime,
    nested_keys,
    runs,
    runtime_paths,
    tool_of,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call, entries, tool_results
from test_tool_boundaries import isolated

from pipy_harness.native.codemode import deterministic
from pipy_harness.native.codemode import host as codemode_host
from pipy_harness.native.codemode.outcome import ScriptLimits
from pipy_harness.native.codemode.prelude import store_json
from pipy_harness.native.codemode.source import parse_codemode_source
from pipy_harness.native.durable import codemode_journal, tool_nested
from pipy_harness.native.durable.codemode_discovery import discovery_record
from pipy_harness.native.durable.codemode_docs import (
    JOURNAL_DOC,
    LIMIT_FIELDS,
    RUN_DOC,
    pinned_limits,
    result_text,
    stored_result,
)
from pipy_harness.native.durable.codemode_journal import (
    DIVERGED,
    LEGACY_START,
    CodemodeCall,
    CodemodeCallSetup,
    _Finished,
    _journal_change,
)
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_EXTENSION,
    CODEMODE_TOOL,
    CODEMODE_TOOL_NAME,
    IMPLEMENTATION,
    REVISION,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_nested import NESTED_CALL_DOC, NestedCallRefused
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

# Pi's STARTED_AT; the call's clock counts one second per reading.
STARTED_AT = 1_768_471_200_000


class Cut(Exception):
    """The test hook ended the first attempt."""


class Slow(Echo):
    """``echo`` that takes a while, so a global issued after it finishes
    first (decision 12)."""

    def __init__(self, root: Path) -> None:
        super().__init__(root, "slow")

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        threading.Event().wait(0.5)
        return super().invoke(request, context)


def _without_details(stored: Any) -> Any:
    if type(stored) is dict and "details" in stored:
        return {key: value for key, value in stored.items() if key != "details"}
    return stored


# The seconds a rerun has left in the tests of its deadline, which passes only
# when the test moves the clock.
AHEAD = 60


def wait_until(reached: Callable[[], bool]) -> bool:
    end = time.monotonic() + 30
    while not reached() and time.monotonic() < end:
        time.sleep(0.005)
    return reached()


def jump_clock(monkeypatch: pytest.MonkeyPatch) -> JumpClock:
    clock = JumpClock()
    monkeypatch.setattr(codemode_host, "time", clock)
    return clock


@dataclass
class Attempts:
    """The codemode tool port with an in-process rerun: a first attempt
    cut where ``cut(event, value)`` says, ``between(api)`` (storage edits),
    then the rerun under ``rerun_limits``."""

    root: Path
    cut: Callable[[str, Any], bool]
    between: Callable[[Any], None] | None = None
    first_limits: ScriptLimits = field(default_factory=ScriptLimits)
    rerun_limits: ScriptLimits | None = None
    events: list[tuple[str, str, Any]] = field(default_factory=list)
    phase: str = "first"
    current: CodemodeCall | None = None
    first_cut: bool = False
    # Runs on the rerun's loop after each of its events.
    rerun_hook: Callable[[str, Any], None] | None = None
    # Runs after the rerun, before the call settles and its documents retire.
    after: Callable[[Any], None] | None = None
    # Wraps the rerun's ``execute`` (``wrap(execute, api)``).
    rerun_execute: Callable[[Callable[..., Any], Any], Callable[..., Any]] | None = None
    definition: ToolDefinition = CODEMODE_TOOL
    # DE36a2: when given, the rerun runs with a cancel event of its own and
    # may raise (kept in ``interrupted``); ``third(api)`` then reads
    # storage and a third attempt runs with the tool call's cancel event.
    third: Callable[[Any], None] | None = None
    interrupted: BaseException | None = None

    def observe(self, event: str, value: Any) -> None:
        self.events.append((self.phase, event, value))
        if self.phase == "rerun" and self.rerun_hook is not None:
            self.rerun_hook(event, value)
        if self.phase == "first" and not self.first_cut and self.cut(event, value):
            self.first_cut = True
            assert self.current is not None
            # A host that is closing: the failure stores nothing (DE36
            # decision 4), so the rerun finds the cut state.
            self.current._setup.cancel.set()
            self.current._fail(Cut())

    def of(self, phase: str, kind: str) -> list[Any]:
        """What a phase observed; a stored outcome without its
        ``details`` (DE37b, see :meth:`details`)."""
        return [
            _without_details(v) if kind == "result" else v
            for p, e, v in self.events
            if p == phase and e == kind
        ]

    def details(self, phase: str) -> list[Any]:
        """The ``details`` of each outcome a phase stored."""
        return [v["details"] for p, e, v in self.events if p == phase and e == "result"]

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        api, nested = context.api, context.nested_tools
        source = parse_codemode_source(request.arguments["code"])
        record = discovery_record(api.agent().callable, (GITHUB,))

        def attempt(cancel: threading.Event, limits: ScriptLimits) -> dict[str, Any]:
            execute = nested.execute
            if self.phase == "rerun" and self.rerun_execute is not None:
                execute = self.rerun_execute(execute, api)
            setup = CodemodeCallSetup(
                commit=api.commit,
                execute=execute,
                record=record,
                cancel=cancel,
                limits=limits,
                paths=runtime_paths(self.root),
                call_id=nested.call_id,
            )
            self.current = CodemodeCall(setup)
            result = asyncio.run(
                self.current.execute(
                    source.code,
                    timeout_ms=source.timeout_ms,
                    max_output_tokens=source.max_output_tokens or 10_000,
                )
            )
            assert isinstance(result, dict)  # nothing here sleeps
            return result

        try:
            stored = attempt(threading.Event(), self.first_limits)
        except Cut:
            pass
        else:
            assert not self.first_cut, "the first attempt decided after its cut"
        if self.between is not None:
            self.between(api)
        self.phase = "rerun"
        if self.third is not None:
            try:
                attempt(threading.Event(), self.rerun_limits or self.first_limits)
            except Exception as error:  # noqa: BLE001 - kept for the test
                self.interrupted = error
            self.third(api)
            self.phase = "third"
        stored = attempt(context.cancel_event, self.rerun_limits or self.first_limits)
        if self.after is not None:
            self.after(api)
        return ToolExecutionResult(
            request.tool_request_id,
            result_text(stored),
            is_error=stored["isError"] is True,
            provider_correlation_id=request.provider_correlation_id,
        )


def registry_of(root: Path, port: Attempts) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    value.install(
        Extension(
            "tool:mcp__github__echo",
            tools=(tool_of(Echo(root, "mcp__github__echo")),),
        )
    )
    value.install(Extension("tool:slow", tools=(tool_of(Slow(root)),)))
    registration = ToolRegistration(port, IMPLEMENTATION, REVISION, "safe")
    value.install(
        Extension(
            CODEMODE_EXTENSION,
            tools=(executable_tool(registration, callers=("model",)),),
        )
    )
    return value


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@dataclass
class Rig:
    """Each run in a session of its own on the test's backend."""

    backend: str
    root: Path
    monkeypatch: pytest.MonkeyPatch
    store: dict[str, Any] = field(default_factory=dict)
    sessions: list[Session] = field(default_factory=list)

    @property
    def session(self) -> Session:
        return self.sessions[-1]

    def run(self, code: str, port: Attempts) -> Any:
        self.sessions.append(
            Session(
                MemoryStorage()
                if self.backend == "memory"
                else open_sqlite_storage(
                    str(self.root / f"session-{len(self.sessions)}.sqlite"),
                    mode="create",
                )
            )
        )
        self.monkeypatch.setattr(codemode_journal, "_observe", port.observe)
        host = Host(
            self.session,
            self.root,
            [call(CODEMODE_TOOL_NAME, {"code": code}), DONE],
            registry_of(self.root, port),
        )
        cid = host.create()
        host.submit(cid)
        return codemode_result(self.session, cid)


@pytest.fixture(name="rig")
def rig_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    isolated(monkeypatch, tmp_path)
    rig = Rig(backend, tmp_path, monkeypatch)
    real_start_of = codemode_journal._start_of

    def start_of(*args: Any, **kwargs: Any) -> dict[str, Any]:
        start = real_start_of(*args, **kwargs)
        start["store"] = store_texts(rig.store)
        return start

    monkeypatch.setattr(codemode_journal, "_start_of", start_of)
    yield rig
    for session in rig.sessions:
        session.close(timeout=10)


def store_texts(values: dict[str, Any]) -> dict[str, str]:
    """A start's ``store``: each value's JSON text (DE37 decision 4)."""
    return {key: store_json(value) for key, value in values.items()}


def counter_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The call's clock and seed fixed, so two sessions see the same."""
    ticks = iter(range(STARTED_AT, STARTED_AT + 10_000_000, 1000))
    monkeypatch.setattr(codemode_journal, "_now", lambda: next(ticks))
    monkeypatch.setattr(
        codemode_journal, "secrets", SimpleNamespace(randbits=lambda _bits: 1)
    )


def entries_after(count: int) -> Callable[[str, Any], bool]:
    """Cut after the journal commit that made ``count`` entries, before
    its delivery."""
    return lambda event, value: event == "journal" and len(value["entries"]) == count


def delivered(seq: int) -> Callable[[str, Any], bool]:
    """Cut after delivery ``seq``, before the next count commit."""
    return lambda event, value: event == "delivered" and value[0] == seq


def never(_event: str, _value: Any) -> bool:
    return False


def edit(change: Callable[[dict[str, Any], dict[str, Any]], None]) -> Callable:
    """A ``between`` that changes the run and journal documents."""

    def between(api: Any) -> None:
        async def apply(tx: Any) -> None:
            run = await tx.doc(RUN_DOC)
            journal = await tx.doc(JOURNAL_DOC)
            state = {"run": run.snapshot().thaw(), "journal": journal.snapshot().thaw()}
            before = json.dumps(state, sort_keys=True)
            change(state["run"], state["journal"])
            if json.dumps(state, sort_keys=True) == before:
                return
            for key in list(run):
                del run[key]
            for key, value in state["run"].items():
                run[key] = value
            for key in list(journal):
                del journal[key]
            for key, value in state["journal"].items():
                journal[key] = value

        api.commit(apply)

    return between


def stored_docs(api: Any) -> dict[str, Any]:
    async def read(tx: Any) -> dict[str, Any]:
        run = await tx.doc(RUN_DOC)
        journal = await tx.doc(JOURNAL_DOC)
        return {"run": run.snapshot().thaw(), "journal": journal.snapshot().thaw()}

    return api.commit(read)


def output_of(result: Any) -> str:
    text = result.content.value
    assert "Output:\n\n" in text, text
    return text.split("Output:\n\n", 1)[1]


def diverged(message: str) -> str:
    return DIVERGED + message


# -- replay without new effects ----------------------------------------------------------

CLOCKED = """\
import random, time
t0, r0 = time.time(), random.random()
a = tools.echo({"v": 1})
t1, r1 = time.time(), random.random()
b = tools.echo({"v": 2})
t2, r2 = time.time(), random.random()
text(f"{t0} {r0} {t1} {r1} {t2} {r2} {a} {b}")
"""


@needs_runtime
@pytest.mark.parametrize("cut", ["journal", "delivered"])
def test_a_rerun_replays_the_journal_without_running_anything_again(
    rig, tmp_path, monkeypatch, cut
):
    """Cut after the second result's journal commit before its delivery,
    and after that delivery before the outcome's commit: the rerun replays
    both results, runs no tool again, admits no key and stores the
    uninterrupted run's output, clock and randomness included."""
    counter_clock(monkeypatch)
    reference = Attempts(tmp_path, never)
    expected = output_of(rig.run(CLOCKED, reference))
    assert runs(tmp_path) == ["1", "2"]
    (tmp_path / "echo.runs").unlink()

    counter_clock(monkeypatch)
    seen: dict[str, Any] = {}

    def between(api: Any) -> None:
        seen["found"] = stored_docs(api)
        seen["keys"] = nested_keys(rig.session)

    port = Attempts(
        tmp_path, entries_after(2) if cut == "journal" else delivered(2), between
    )
    result = rig.run(CLOCKED, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == expected
    assert runs(tmp_path) == ["1", "2"]
    assert nested_keys(rig.session) == ["c1", "c2"]
    assert port.of("rerun", "launch") == []
    assert port.of("rerun", "delivered") == [(1, 1), (2, 2)]
    # The journal as found is the stored one: nothing appended for the
    # replayed entries; the outcome is stored once.
    found = seen["found"]
    assert [e["id"] for e in found["journal"]["entries"]] == [1, 2]
    assert port.of("rerun", "journal") == []
    (stored,) = port.of("rerun", "result")
    assert stored["isError"] is False
    # The clock values the script read are the start's and the journal's.
    t0, _r0, t1, _r1, t2 = (float(x) for x in expected.split()[:5])
    at = [e["at"] for e in found["journal"]["entries"]]
    assert (t0, t1, t2) == (
        found["run"]["start"]["startedAt"] / 1000,
        at[0] / 1000,
        at[1] / 1000,
    )


@needs_runtime
def test_the_documents_retire_with_the_replayed_call(rig, tmp_path):
    port = Attempts(tmp_path, entries_after(2))
    result = rig.run(CLOCKED, port)
    assert not result.is_error, result.content.value
    for row in tool_rows(rig.session):
        if row["input"].get("kind") != "nested":
            assert rig.session.snapshot(RUN_DOC, task_id=row["id"]) is None
            assert rig.session.snapshot(JOURNAL_DOC, task_id=row["id"]) is None


ARRIVAL = """\
held = tools.slow.submit({"v": 1})
found = search_tools("echo", limit=1)
text(f"{found[0]['name']} {held.result()}")
"""


@needs_runtime
def test_a_replay_delivers_in_journal_order_not_call_order(rig, tmp_path, monkeypatch):
    """Decision 12: the global issued after the slow tool call is answered
    first, so the journal holds id 2 before id 1; the rerun delivers them in
    that order with their recorded clock values."""
    counter_clock(monkeypatch)
    expected = output_of(rig.run(ARRIVAL, Attempts(tmp_path, never)))
    counter_clock(monkeypatch)
    seen: dict[str, Any] = {}
    port = Attempts(
        tmp_path, entries_after(2), lambda api: seen.update(stored_docs(api))
    )
    result = rig.run(ARRIVAL, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == expected
    assert [e["id"] for e in seen["journal"]["entries"]] == [2, 1]
    assert port.of("rerun", "delivered") == [(1, 2), (2, 1)]
    assert runs(tmp_path) == ["1", "1"]  # the reference run and the first attempt


GLOBALS = """\
found = search_tools("github echo", limit=1)
missing = describe_namespace("nope")
a = tools.echo({"v": 1})
text(f"{found[0]['description'][:4]} {missing is None} {a}")
"""


@needs_runtime
def test_a_journaled_global_is_answered_from_the_journal(rig, tmp_path):
    """Also after the start record was edited so the start would answer
    differently; ``None`` stays ``None``."""

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        for tool in run["start"]["tools"]:
            tool["description"] = "EDITED " + tool["description"]

    port = Attempts(tmp_path, entries_after(3), edit(change))
    result = rig.run(GLOBALS, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "Echo True echo 1"
    assert port.of("rerun", "delivered") == [(1, 1), (2, 2), (3, 3)]


# -- the barrier ---------------------------------------------------------------------------

THREE = """\
a = tools.echo({"v": 1})
b = tools.echo({"v": 2})
c = tools.echo({"v": 3})
text(f"{a} {b} {c}")
"""


def assert_admitted_nothing(rig: Rig, tmp_path: Path, keys: list[str], ran: list[str]):
    assert sorted(set(nested_keys(rig.session))) == keys
    assert runs(tmp_path) == ran


@needs_runtime
@pytest.mark.parametrize(
    ("what", "expected"),
    [
        (
            "issuedAfter",
            "after result 1 it had made 2 calls, where it had made 5",
        ),
        ("firstIssued", "its first run made 1 calls, where it had made 3"),
    ],
)
def test_a_changed_count_diverges(rig, tmp_path, what, expected):
    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        if what == "issuedAfter":
            journal["entries"][0]["issuedAfter"] = 5
        else:
            journal["firstIssued"] = 3

    port = Attempts(tmp_path, entries_after(2), edit(change))
    result = rig.run(THREE, port)
    assert result.is_error
    assert result.content.value == diverged(expected)
    assert port.of("rerun", "result") == [stored_result(diverged(expected), True)]
    assert_admitted_nothing(rig, tmp_path, ["c1", "c2"], ["1", "2"])


@needs_runtime
def test_a_rerun_that_waits_without_a_call_it_made_before_diverges(rig, tmp_path):
    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        journal["entries"].append({"id": 99, "at": journal["entries"][0]["at"]})

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(THREE, port)
    assert result.content.value == diverged(
        "it waits without making call 99, which it made before"
    )
    assert_admitted_nothing(rig, tmp_path, ["c1"], ["1"])


@needs_runtime
def test_a_missing_count_is_recorded_by_the_rerun(rig, tmp_path):
    """The removed ``issuedAfter`` and the one never recorded are written
    by the rerun's pump once the replay caught up, before the rerun goes on
    live with call 3 (DE36b)."""

    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert journal["entries"][0]["issuedAfter"] == 2
        del journal["entries"][0]["issuedAfter"]

    seen: dict[str, Any] = {}

    def between(api: Any) -> None:
        edit(change)(api)
        seen["api"] = api

    port = Attempts(tmp_path, entries_after(2), between)
    result = rig.run(THREE, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2 echo 3"
    journal, *_live = port.of("rerun", "journal")
    assert [(e["id"], e.get("issuedAfter")) for e in journal["entries"]] == [
        (1, 2),
        (2, 3),
    ]
    assert journal["firstIssued"] == 1
    assert port.of("rerun", "launch") == [3]
    assert_admitted_nothing(rig, tmp_path, ["c1", "c2", "c3"], ["1", "2", "3"])


SWITCH = """\
if load("tool"):
    a = tools.echo({"v": load("v")})
else:
    a = search_tools(load("q"), limit=1)
b = tools.echo({"v": 2})
text(f"{a} {b}")
"""


@needs_runtime
@pytest.mark.parametrize(
    ("first", "rerun", "expected"),
    [
        (
            {"tool": False, "q": "echo"},
            {"tool": False, "q": "github"},
            'call 1 is search_tools({"query":"github","limit":1,"namespace":null}), '
            "but was a call to search_tools",
        ),
        (
            {"tool": False, "q": "echo"},
            {"tool": True, "v": 1},
            'call 1 is tools.echo({"v":1}), but was a call to search_tools',
        ),
        (
            {"tool": True, "v": 1},
            {"tool": False, "q": "echo"},
            'call 1 is search_tools({"query":"echo","limit":1,"namespace":null}), '
            "but was a tool call",
        ),
    ],
)
def test_a_journaled_call_answered_by_another_call_diverges(
    rig, tmp_path, first, rerun, expected
):
    rig.store.update(first)

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts(rerun)

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(SWITCH, port)
    assert result.content.value == diverged(expected)
    keys = ["c1"] if first["tool"] else []
    assert_admitted_nothing(rig, tmp_path, keys, ["1"] if first["tool"] else [])


# -- the fingerprint -----------------------------------------------------------------------

EARLY = """\
if load("calls"):
    a = tools.echo({"v": 1})
    b = tools.echo({"v": 2})
text("done")
"""


def changed_fingerprint(run: dict[str, Any], _journal: dict[str, Any]) -> None:
    run["start"]["fingerprint"] = "another sandbox"


@needs_runtime
@pytest.mark.parametrize("returns_at_once", [False, True])
def test_another_fingerprint_ends_the_rerun_before_any_delivery(
    rig, tmp_path, returns_at_once
):
    """Also when the rerun's script returns at once without a host call:
    its outcome is not stored."""
    rig.store["calls"] = True

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        changed_fingerprint(run, journal)
        if returns_at_once:
            run["start"]["store"] = store_texts({"calls": False})

    seen: dict[str, Any] = {}
    port = Attempts(tmp_path, entries_after(1), edit(change))
    port.events.clear()
    result = rig.run(EARLY, port)
    fingerprint = next(v for _p, e, v in port.events if e == "fingerprint")
    expected = (
        "The script cannot resume: the sandbox changed since it started "
        f"(another sandbox -> {fingerprint})."
    )
    assert result.is_error and result.content.value == expected, seen
    assert port.of("rerun", "delivered") == []
    assert port.of("rerun", "result") == [stored_result(expected, True)]
    assert_admitted_nothing(rig, tmp_path, ["c1"], ["1"])


@needs_runtime
def test_a_rerun_that_times_out_before_its_fingerprint_is_checked_is_refused(
    rig, tmp_path, monkeypatch
):
    """The run times out before its ``_Started`` event is dispatched: the
    fingerprint it reported still decides first (decision 9)."""
    clock = jump_clock(monkeypatch)
    real = deterministic._dispatch

    def dispatch(channel: Any, callbacks: Any, event: object) -> None:
        if isinstance(event, deterministic._Started) and port.phase == "rerun":
            # The script made its first call, which waits behind this event.
            assert wait_until(lambda: 1 in channel.undispatched)
            clock.advance(AHEAD)
            assert channel.finished.wait(30)
        real(channel, callbacks, event)

    monkeypatch.setattr(deterministic, "_dispatch", dispatch)

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        changed_fingerprint(run, journal)
        run["start"]["deadline"] = codemode_journal._now() + AHEAD * 1000

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(THREE, port)
    assert result.is_error
    assert result.content.value.startswith(
        "The script cannot resume: the sandbox changed since it started "
        "(another sandbox -> cpython-wasi "
    )
    assert port.of("rerun", "fingerprint") == []
    assert_admitted_nothing(rig, tmp_path, ["c1"], ["1"])
    # The call the run accepted but never dispatched is listed (DE37b
    # review round 1).
    ((details),) = port.details("rerun")
    assert [(row["id"], row["name"], row["status"]) for row in details["calls"]] == [
        (1, "echo", "cancelled")
    ]


@needs_runtime
def test_a_missing_fingerprint_is_recorded_and_the_rerun_replays(rig, tmp_path):
    """The restart came before the fingerprint's commit (the journal entry
    the test keeps stands for one written with it)."""

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        del run["start"]["fingerprint"]

    seen: dict[str, Any] = {}

    def after(api: Any) -> None:
        edit(change)(api)
        seen["before"] = stored_docs(api)

    port = Attempts(tmp_path, entries_after(2), after)
    result = rig.run(THREE.replace('c = tools.echo({"v": 3})\n', "c = 3\n"), port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2 3"
    assert "fingerprint" not in seen["before"]["run"]["start"]
    (recorded,) = port.of("rerun", "fingerprint")
    assert recorded == port.of("first", "fingerprint")[0]
    kinds = [e for p, e, _v in port.events if p == "rerun"]
    assert kinds.index("fingerprint") < kinds.index("delivered")
    assert runs(tmp_path) == ["1", "2"]


# -- pinned limits ---------------------------------------------------------------------------

BIG = """\
a = tools.echo({"v": "x" * 3000})
b = tools.echo({"v": 2})
text(f"{len(a)} {b}")
"""


@needs_runtime
def test_the_rerun_runs_under_the_pinned_limits(rig, tmp_path):
    """A reply just under the first attempt's ``reply_bytes``, rerun under
    a configuration whose ``reply_bytes`` is below it: replayed as the
    success it was."""
    port = Attempts(
        tmp_path,
        entries_after(2),
        first_limits=ScriptLimits(reply_bytes=4096),
        rerun_limits=ScriptLimits(reply_bytes=1024),
    )
    result = rig.run(BIG, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "3005 echo 2"
    (start,) = port.of("first", "start")
    assert start["limits"]["reply_bytes"] == 4096
    assert set(start["limits"]) == set(LIMIT_FIELDS)
    assert "wall_seconds" not in start["limits"]


class Captured:
    """``start_script`` that records the limits a run got."""

    def __init__(self) -> None:
        self.limits: list[ScriptLimits] = []
        self.real = deterministic.start_script

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.limits.append(kwargs["limits"])
        return self.real(*args, **kwargs)


@needs_runtime
@pytest.mark.parametrize(("first", "rerun"), [(600.0, 1.0), (30.0, 600.0), (None, 1.0)])
def test_the_rerun_keeps_the_first_attempts_deadline(
    rig, tmp_path, monkeypatch, first, rerun
):
    """A script without ``timeout_ms`` under a configured ``wall_seconds``:
    the start pins the deadline, and a rerun under another configuration
    gets the time left until it; a start without a time limit pins
    ``null`` and its rerun has none."""
    captured = Captured()
    monkeypatch.setattr(codemode_journal, "start_script", captured)
    port = Attempts(
        tmp_path,
        entries_after(1),
        first_limits=ScriptLimits(wall_seconds=first),
        rerun_limits=ScriptLimits(wall_seconds=rerun),
    )
    result = rig.run(THREE, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2 echo 3"
    (start,) = port.of("first", "start")
    if first is None:
        assert start["deadline"] is None
        assert [limits.wall_seconds for limits in captured.limits] == [None, None]
    else:
        assert start["deadline"] == start["startedAt"] + int(first * 1000)
        first_wall, rerun_wall = (limits.wall_seconds for limits in captured.limits)
        assert first_wall is not None and rerun_wall is not None
        assert first - 5 < first_wall <= first
        assert rerun_wall <= first_wall


@needs_runtime
def test_a_rerun_after_a_pinned_wall_deadline_is_the_stored_refusal(rig, tmp_path):
    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["deadline"] = run["start"]["startedAt"]

    port = Attempts(
        tmp_path,
        entries_after(1),
        edit(change),
        first_limits=ScriptLimits(wall_seconds=600.0),
    )
    result = rig.run(THREE, port)
    # Pi 1.11 "timedOut": the script's own failure, with the call it made.
    text = result.content.value
    assert result.is_error and text.startswith("Script failed\nWall time ")
    assert text.endswith(
        "Script error:\nScript timed out: its deadline passed while it was not "
        "running.\n\nTool calls made before the failure (they are not undone): "
        "echo (ok)"
    ), text
    ((details),) = port.details("rerun")
    ((row),) = details["calls"]
    assert (row["id"], row["name"], row["args"]) == (1, "echo", '{"v":1}')
    assert port.of("rerun", "fingerprint") == []
    assert runs(tmp_path) == ["1"]


@needs_runtime
@pytest.mark.parametrize("dropped", [("limits", "deadline"), ("limits",)])
def test_a_start_written_before_de36a_is_refused_before_any_worker(
    rig, tmp_path, monkeypatch, dropped
):
    captured = Captured()
    monkeypatch.setattr(codemode_journal, "start_script", captured)
    seen: dict[str, Any] = {}

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        for name in dropped:
            del run["start"][name]
        if "deadline" not in dropped:
            run["start"]["deadline"] = run["start"]["startedAt"] + 600_000

    def between(api: Any) -> None:
        edit(change)(api)
        seen["journal"] = stored_docs(api)["journal"]

    port = Attempts(tmp_path, entries_after(1), between)
    result = rig.run(THREE, port)
    assert result.content.value == LEGACY_START
    assert len(captured.limits) == 1  # the first attempt's worker only
    assert port.of("rerun", "journal") == []
    assert_admitted_nothing(rig, tmp_path, ["c1"], ["1"])


def test_pinned_limits_refuse_what_a_start_before_de36a_holds():
    start = {
        "deadline": None,
        "limits": {n: getattr(ScriptLimits(), n) for n in LIMIT_FIELDS},
    }
    assert pinned_limits(start) == ScriptLimits()
    assert pinned_limits({"limits": start["limits"]}) is None
    assert pinned_limits({"deadline": None}) is None
    assert pinned_limits({**start, "limits": {**start["limits"], "x": 1}}) is None
    assert (
        pinned_limits({**start, "limits": {**start["limits"], "line_bytes": -1}})
        is None
    )


# -- the deadline and release ---------------------------------------------------------------------

SPIN = """\
a = tools.echo({"v": 1})
while load("spin"):
    pass
b = tools.echo({"v": 2})
text(f"{a} {b}")
"""


@needs_runtime
def test_a_rerun_whose_time_runs_out_during_the_replay_times_out(
    rig, tmp_path, monkeypatch
):
    clock = jump_clock(monkeypatch)

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"spin": True})
        run["start"]["deadline"] = codemode_journal._now() + AHEAD * 1000

    port = Attempts(tmp_path, entries_after(1), edit(change))

    def spinning(event: str, _value: Any) -> None:
        if event == "delivered":
            clock.advance(AHEAD)

    port.rerun_hook = spinning
    result = rig.run(SPIN, port)
    assert result.is_error
    assert "timed out" in result.content.value
    assert port.of("rerun", "delivered") == [(1, 1)]
    assert_admitted_nothing(rig, tmp_path, ["c1"], ["1"])


@needs_runtime
def test_a_rerun_that_reaches_release_goes_on_live(rig, tmp_path):
    """DE36b: the replay caught up, the rerun releases and launches the
    calls the journal does not have."""
    port = Attempts(tmp_path, entries_after(1))
    result = rig.run(THREE, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2 echo 3"
    assert port.of("rerun", "launch") == [2, 3]
    assert_admitted_nothing(rig, tmp_path, ["c1", "c2", "c3"], ["1", "2", "3"])


@needs_runtime
def test_a_rerun_without_journal_entries_runs_its_worker_and_goes_live(
    rig, tmp_path, monkeypatch
):
    """DE36b: no interim refusal; the rerun releases at its first run's
    acknowledgement."""
    captured = Captured()
    monkeypatch.setattr(codemode_journal, "start_script", captured)
    port = Attempts(tmp_path, lambda event, _value: event == "fingerprint")
    result = rig.run(THREE, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2 echo 3"
    assert len(captured.limits) == 2
    assert port.of("rerun", "launch") == [1, 2, 3]
    assert_admitted_nothing(rig, tmp_path, ["c1", "c2", "c3"], ["1", "2", "3"])


# -- no admission without a key -------------------------------------------------------------------

REFUSED = """\
try:
    tools.echo({"v": 2**53 + load("bad")})
except ToolError as error:
    print("refused:", error)
b = tools.echo({"v": 2})
text(b)
"""


@needs_runtime
def test_a_recorded_refusal_is_answered_again_and_admits_nothing(rig, tmp_path):
    """The refused entry carries the tool's name and its text; the rerun
    delivers that text, not one computed again."""
    rig.store["bad"] = 1
    seen: dict[str, Any] = {}

    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        seen["refusal"] = dict(journal["entries"][0]["refusal"])
        journal["entries"][0]["refusal"]["text"] = "the recorded text"

    port = Attempts(tmp_path, entries_after(2), edit(change))

    def after(_api: Any) -> None:
        task = codemode_task_id(rig)
        for key in ("c1", "c2"):
            seen[key] = rig.session.snapshot(NESTED_CALL_DOC, task_id=task, key=key)

    port.after = after
    result = rig.run(REFUSED, port)
    assert not result.is_error, result.content.value
    assert "refused: the recorded text" in result.content.value
    assert seen["refusal"]["name"] == "echo"
    # The replay of the refusal read no key: no document for it exists.
    assert seen["c1"] is None and seen["c2"] is not None
    assert seen["refusal"]["text"] == codemode_journal._argument_refusal(
        {"v": 2**53 + 1}
    )
    assert_admitted_nothing(rig, tmp_path, ["c2"], ["2"])


REFUSED_SWITCH = """\
pick = tools.echo if load("echo") else tools.mcp__github__echo
try:
    pick({"v": 2**53 + load("bad")})
except ToolError as error:
    print("refused:", error)
b = tools.echo({"v": 2})
text(b)
"""


@needs_runtime
@pytest.mark.parametrize(
    ("rerun", "expected"),
    [
        (
            {"echo": False, "bad": 1},
            'call 1 is tools.mcp__github__echo({"v":9007199254740993}), '
            "but was tools.echo(...) with arguments that were refused",
        ),
        (
            {"echo": True, "bad": -(2**53)},
            'call 1 is tools.echo({"v":0}), '
            "but was tools.echo(...) with arguments that were refused",
        ),
    ],
)
def test_a_recorded_refusal_answered_otherwise_diverges(rig, tmp_path, rerun, expected):
    rig.store.update({"echo": True, "bad": 1})

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts(rerun)

    port = Attempts(tmp_path, entries_after(2), edit(change))
    result = rig.run(REFUSED_SWITCH, port)
    assert result.content.value == diverged(expected)
    assert_admitted_nothing(rig, tmp_path, ["c2"], ["2"])


@needs_runtime
def test_a_journaled_call_without_a_key_diverges_and_admits_nothing(rig, tmp_path):
    def between(api: Any) -> None:
        async def drop(tx: Any) -> None:
            document = await tx.doc(NESTED_CALL_DOC, key="c1", seed=None)
            del document["taskId"]

        api.commit(drop)

    port = Attempts(tmp_path, entries_after(2), between)
    result = rig.run(THREE, port)
    assert result.content.value == diverged(
        'call 1 is tools.echo({"v":1}), but no call was admitted for it'
    )
    assert runs(tmp_path) == ["1", "2"]
    assert port.of("rerun", "delivered") == []


BEYOND = """\
a = tools.echo({"v": load("n") * (2**60 + 1)})
b = tools.echo({"v": 2})
c = tools.echo({"v": 3})
text(f"{a} {b} {c}")
"""


@needs_runtime
def test_an_admitted_key_replayed_with_refused_arguments_diverges(rig, tmp_path):
    """The key is read first: an admitted call's replay with arguments
    ``OwnedJson`` refuses diverges with the key's text and delivers no
    refusal (decision 2)."""
    rig.store["n"] = 0

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"n": 1})

    port = Attempts(tmp_path, entries_after(2), edit(change))
    result = rig.run(BEYOND, port)
    assert result.content.value == diverged(
        'call 1 is tools.echo({"v":1152921504606846977}), but was tools.echo({"v":0})'
    )
    assert port.of("rerun", "delivered") == []
    assert_admitted_nothing(rig, tmp_path, ["c1", "c2"], ["0", "2"])


@needs_runtime
def test_an_admitted_key_with_other_arguments_diverges(rig, tmp_path):
    rig.store["n"] = 0

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"n": 0.5})

    port = Attempts(tmp_path, entries_after(2), edit(change))
    result = rig.run(BEYOND.replace("(2**60 + 1)", "2"), port)
    assert result.content.value == diverged(
        'call 1 is tools.echo({"v":1.0}), but was tools.echo({"v":0})'
    )
    assert_admitted_nothing(rig, tmp_path, ["c1", "c2"], ["0", "2"])


def test_describe_cuts_arguments_to_200_characters():
    call = deterministic.HostCall(7, "tool", "echo", {"v": "x" * 500})
    text = codemode_journal.describe(call)
    inner = text[len("tools.echo(") : -1]
    assert len(inner) == 200 and inner.endswith("...")
    lone = deterministic.HostCall(1, "global", "search_tools", {"q": "\ud800"})
    assert codemode_journal.describe(lone) == 'search_tools({"q":"?"})'


# -- the journal guard -------------------------------------------------------------------------------


@needs_runtime
def test_a_journal_change_after_the_outcome_changes_nothing(rig, tmp_path):
    seen: dict[str, Any] = {}

    def between(api: Any) -> None:
        async def decide(tx: Any) -> None:
            run = await tx.doc(RUN_DOC)
            run["result"] = stored_result("decided", True)

        api.commit(decide)
        before = stored_docs(api)["journal"]
        finished = _Finished(9, STARTED_AT, deterministic.Outcome.of(1), None)
        seen["after"] = api.commit(_journal_change([(1, 7)], [finished]))
        seen["before"] = before

    port = Attempts(tmp_path, entries_after(1), between)
    result = rig.run(THREE, port)
    assert result.content.value == "decided"
    assert seen["after"] == seen["before"]
    assert [e["id"] for e in seen["after"]["entries"]] == [1]


def test_a_start_pins_every_limit_but_the_wall_time():
    from pipy_harness.native.durable.codemode_docs import start_value

    record = {"tools": [], "namespaces": []}
    limits = replace(ScriptLimits(), wall_seconds=2.5, reply_bytes=99)
    start = start_value(
        started_at=1000,
        seed=1,
        record=record,
        timeout_ms=None,
        max_output_tokens=10,
        store={},
        limits=limits,
    )
    assert start["deadline"] == 3500
    assert start["limits"]["reply_bytes"] == 99
    assert pinned_limits(start) == replace(limits, wall_seconds=None)
    timed = start_value(
        started_at=1000,
        seed=1,
        record=record,
        timeout_ms=10,
        max_output_tokens=10,
        store={},
        limits=limits,
    )
    assert timed["deadline"] == 1010


# -- review round 1 ------------------------------------------------------------------------------

SUBMITTED = """\
held = [tools.echo.submit({"v": v}) for v in (1, 2, 3)]
text(" ".join(h.result() for h in held))
"""


def hold_until_the_run_ended(port: Attempts) -> Callable[[str, Any], None]:
    """Block the rerun's loop once the third result is handed over, until
    the run has ended: the run reads the queued results and ends before the
    attempt hears of its idles."""

    def hook(event: str, value: Any) -> None:
        if event == "delivered" and value[0] == 3:
            assert port.current is not None and port.current._run is not None
            assert port.current._run.outcome.exception(timeout=30) is None
            assert port.current._run.finished

    return hook


@needs_runtime
def test_the_barrier_checks_idles_the_attempt_hears_of_after_the_run_ended(
    rig, tmp_path
):
    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        journal["entries"][0]["issuedAfter"] = 5

    port = Attempts(tmp_path, entries_after(3), edit(change))
    port.rerun_hook = hold_until_the_run_ended(port)
    result = rig.run(SUBMITTED, port)
    assert result.content.value == diverged(
        "after result 1 it had made 3 calls, where it had made 5"
    )
    assert port.of("rerun", "result") == [result_stored(result)]


def result_stored(result: Any) -> dict[str, Any]:
    return stored_result(result.content.value, result.is_error)


@needs_runtime
@pytest.mark.parametrize("held", [False, True])
def test_counts_a_replay_acknowledged_are_stored_before_its_outcome(
    rig, tmp_path, held
):
    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        for entry in journal["entries"]:
            entry.pop("issuedAfter", None)

    port = Attempts(tmp_path, entries_after(3), edit(change))
    if held:
        port.rerun_hook = hold_until_the_run_ended(port)
    result = rig.run(SUBMITTED, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2 echo 3"
    (journal,) = port.of("rerun", "journal")
    # The results arrive in any order; the counts follow the positions.
    assert sorted(e["id"] for e in journal["entries"]) == [1, 2, 3]
    assert [e.get("issuedAfter") for e in journal["entries"]] == [3, 3, None]
    kinds = [e for p, e, _v in port.events if p == "rerun"]
    assert kinds.index("journal") < kinds.index("result")
    assert sorted(runs(tmp_path)) == ["1", "2", "3"]


class Reattacher:
    """Calls ``echo`` under key ``k1`` reattaching only, then making it,
    then reattaching again."""

    definition = ToolDefinition(
        "reattacher", "Reattach", {"type": "object"}, schema_mode="foreign"
    )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        nested = context.nested_tools
        seen = []
        try:
            nested.execute("echo", {"v": 1}, key="k1", reattach=True)
        except NestedCallRefused as error:
            seen.append(f"refused: {error}")
        seen.append(nested.execute("echo", {"v": 1}, key="k1").content)
        seen.append(nested.execute("echo", {"v": 1}, key="k1", reattach=True).content)
        return ToolExecutionResult(
            request.tool_request_id,
            " | ".join(seen),
            provider_correlation_id=request.provider_correlation_id,
        )


def test_a_reattaching_call_never_admits(tmp_path, monkeypatch, backend):
    """The replay's ``execute(..., reattach=True)`` refuses a key that was
    never made in the admission's own commit (review round 1)."""
    isolated(monkeypatch, tmp_path)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    try:
        value: Registry[Any] = Registry()
        value.install(Extension("tool:echo", tools=(tool_of(Echo(tmp_path)),)))
        value.install(Extension("tool:reattacher", tools=(tool_of(Reattacher()),)))
        host = Host(session, tmp_path, [call("reattacher", {}), DONE], value)
        cid = host.create()
        host.submit(cid)
        (result,) = [
            r
            for r in tool_results(entries(session, cid))
            if r.tool_name == "reattacher"
        ]
        assert result.content.value.split(" | ")[1:] == ["echo 1", "echo 1"]
        assert result.content.value.startswith("refused: Nested call ")
        assert result.content.value.split(" | ")[0].endswith("/k1 was never made")
        assert nested_keys(session) == ["k1"]
        assert runs(tmp_path) == ["1"]
    finally:
        session.close(timeout=10)


def test_pinned_limits_stay_durable_and_within_the_cpu_ceiling():
    from pipy_harness.native.agent.json_values import OwnedJson
    from pipy_harness.native.codemode.outcome import CPU_SECONDS_MAX
    from pipy_harness.native.durable.codemode_docs import start_value

    limits = ScriptLimits(output_chars=2**53 + 1)
    start = start_value(
        started_at=0,
        seed=1,
        record={"tools": [], "namespaces": []},
        timeout_ms=None,
        max_output_tokens=10,
        store={},
        limits=limits,
    )
    OwnedJson(start)
    assert start["limits"]["output_chars"] == 2**53 - 1
    margin = 5.0005
    wall = CPU_SECONDS_MAX - margin
    configured = ScriptLimits(wall_seconds=wall, cpu_margin_seconds=margin)
    timed = start_value(
        started_at=0,
        seed=1,
        record={"tools": [], "namespaces": []},
        timeout_ms=None,
        max_output_tokens=10,
        store={},
        limits=configured,
    )
    pinned = pinned_limits(timed)
    assert pinned is not None
    rebuilt = codemode_journal.run_limits(pinned, timed["deadline"] - 0)
    assert rebuilt.cpu_seconds <= CPU_SECONDS_MAX


@needs_runtime
def test_idles_a_timed_out_run_never_dispatched_are_checked(rig, tmp_path, monkeypatch):
    """The run times out after the guest acknowledged result 1 with another
    count; its idle event is never dispatched, and the divergence is still
    stored instead of the timeout (review round 2)."""
    clock = jump_clock(monkeypatch)
    real = deterministic._dispatch

    def dispatch(channel: Any, callbacks: Any, event: object) -> None:
        if isinstance(event, deterministic._Idle) and port.phase == "rerun":
            if event.seq == 1:
                clock.advance(AHEAD)
                assert channel.finished.wait(30)
        real(channel, callbacks, event)

    monkeypatch.setattr(deterministic, "_dispatch", dispatch)

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        journal["entries"][0]["issuedAfter"] = 5
        run["start"]["store"] = store_texts({"spin": True})
        run["start"]["deadline"] = codemode_journal._now() + AHEAD * 1000

    port = Attempts(tmp_path, entries_after(2), edit(change))
    result = rig.run(SPIN_AFTER_TWO, port)
    assert result.content.value == diverged(
        "after result 1 it had made 2 calls, where it had made 5"
    )


SPIN_AFTER_TWO = """\
a = tools.echo({"v": 1})
b = tools.echo({"v": 2})
while load("spin"):
    pass
text(f"{a} {b}")
"""


class Limit(enum.IntEnum):
    BIG = 2**20


def test_run_limits_fit_every_valid_pinned_configuration():
    from pipy_harness.native.codemode.outcome import CPU_SECONDS_MAX

    tight = ScriptLimits(wall_seconds=1e-10, cpu_margin_seconds=CPU_SECONDS_MAX)
    rebuilt = codemode_journal.run_limits(replace(tight, wall_seconds=None), 1)
    assert rebuilt.wall_seconds == 0.001
    assert rebuilt.cpu_seconds <= CPU_SECONDS_MAX
    assert codemode_journal.run_limits(ScriptLimits(), 2500).wall_seconds == 2.5
    assert codemode_journal.run_limits(ScriptLimits(), None) == ScriptLimits()


def test_numeric_subclasses_are_pinned_as_plain_numbers():
    from pipy_harness.native.agent.json_values import OwnedJson
    from pipy_harness.native.durable.codemode_docs import start_value

    start = start_value(
        started_at=0,
        seed=1,
        record={"tools": [], "namespaces": []},
        timeout_ms=None,
        max_output_tokens=10,
        store={},
        limits=ScriptLimits(output_chars=Limit.BIG),
    )
    OwnedJson(start)
    assert type(start["limits"]["output_chars"]) is int


def test_run_limits_keep_the_time_left_under_a_large_pinned_margin():
    from pipy_harness.native.codemode.outcome import CPU_SECONDS_MAX

    pinned = ScriptLimits(cpu_margin_seconds=CPU_SECONDS_MAX)
    rebuilt = codemode_journal.run_limits(pinned, 2_000_000_000)
    assert rebuilt.wall_seconds == 2_000_000
    assert 0 < rebuilt.cpu_margin_seconds and rebuilt.cpu_seconds <= CPU_SECONDS_MAX


@needs_runtime
def test_the_counts_are_stored_when_the_run_ends_before_they_are_committed(
    rig, tmp_path, monkeypatch
):
    """The replay passes its journal and the run times out before the
    attempt's pump records the count (so call 2 never launches): the count
    is still stored before the timeout (review round 3)."""
    clock = jump_clock(monkeypatch)
    real = codemode_journal.CodemodeCall._pump
    dispatched = deterministic._dispatch

    async def late(self: CodemodeCall) -> None:
        if port.phase == "rerun":
            assert self._run is not None
            await asyncio.wrap_future(self._run.outcome)
        await real(self)

    def dispatch(channel: Any, callbacks: Any, event: object) -> None:
        dispatched(channel, callbacks, event)
        if isinstance(event, deterministic._Idle) and port.phase == "rerun":
            if event.seq == 1:
                clock.advance(AHEAD)

    monkeypatch.setattr(codemode_journal.CodemodeCall, "_pump", late)
    monkeypatch.setattr(deterministic, "_dispatch", dispatch)

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["deadline"] = codemode_journal._now() + AHEAD * 1000

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(THREE, port)
    assert result.is_error and "timed out" in result.content.value
    (journal,) = port.of("rerun", "journal")
    assert journal["entries"][0]["issuedAfter"] == 2
    assert_admitted_nothing(rig, tmp_path, ["c1"], ["1"])


# -- review round 4 ------------------------------------------------------------------------------

UNAWAITED = """\
held = tools.slow.submit({"v": load("v")})
found = search_tools("echo", limit=1)
text(found[0]["name"] + (" " + held.result() if load("wait") else ""))
"""


@needs_runtime
def test_a_journaled_call_is_checked_also_when_the_run_ended_first(rig, tmp_path):
    """The journal holds the global (id 2) before the slow tool call (id 1);
    the rerun calls the tool with other arguments and returns without
    awaiting it. The run ends while the key is read; the call still
    diverges instead of storing the script's success."""
    rig.store.update({"v": 1, "wait": True})

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert [e["id"] for e in journal["entries"]] == [2, 1]
        run["start"]["store"] = store_texts({"v": 2, "wait": False})

    port = Attempts(tmp_path, entries_after(2), edit(change))

    def hook(event: str, value: Any) -> None:
        if event == "delivered" and value == (1, 2):
            assert port.current is not None and port.current._run is not None
            assert port.current._run.outcome.exception(timeout=30) is None

    port.rerun_hook = hook
    result = rig.run(UNAWAITED, port)
    assert result.content.value == diverged(
        'call 1 is tools.slow({"v":2}), but was tools.slow({"v":1})'
    )
    assert runs(tmp_path) == ["1"]


@needs_runtime
def test_a_last_idle_never_dispatched_still_passes_the_journal(
    rig, tmp_path, monkeypatch
):
    """The run acknowledges its last replayed result, waits for a call the
    journal does not have and times out before that idle is dispatched:
    the rerun still records the count before it stores the timeout, and
    releases nothing after the run ended."""
    clock = jump_clock(monkeypatch)
    real = deterministic._dispatch

    def dispatch(channel: Any, callbacks: Any, event: object) -> None:
        if isinstance(event, deterministic._Idle) and port.phase == "rerun":
            if event.seq == 1:
                clock.advance(AHEAD)
                assert channel.finished.wait(30)
        real(channel, callbacks, event)

    monkeypatch.setattr(deterministic, "_dispatch", dispatch)

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["deadline"] = codemode_journal._now() + AHEAD * 1000

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(THREE, port)
    assert result.is_error and "timed out" in result.content.value
    (journal,) = port.of("rerun", "journal")
    assert journal["entries"][0]["issuedAfter"] == 2
    assert port.of("rerun", "launch") == []
    assert_admitted_nothing(rig, tmp_path, ["c1"], ["1"])


# -- review round 5 ------------------------------------------------------------------------------


@needs_runtime
def test_a_refused_reattachment_diverges_also_after_the_run_ended(
    rig, tmp_path, monkeypatch
):
    """The key changes between the read and the reattachment, and the run
    times out while the reattachment is under way: the refusal is not lost
    to the attempt's stop (review round 5)."""
    clock = jump_clock(monkeypatch)
    rig.store.update({"v": 1, "wait": True})

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["deadline"] = codemode_journal._now() + AHEAD * 1000

    port = Attempts(tmp_path, entries_after(2), edit(change))

    def wrap(execute: Callable[..., Any], api: Any) -> Callable[..., Any]:
        def late(*args: Any, **kwargs: Any) -> Any:
            # The read passed; the run times out, then the key goes and the
            # production executor refuses it.
            assert kwargs.get("reattach") is True
            assert port.current is not None and port.current._run is not None
            clock.advance(AHEAD)
            assert port.current._run.outcome.exception(timeout=30) is None

            async def drop(tx: Any) -> None:
                document = await tx.doc(NESTED_CALL_DOC, key="c1", seed=None)
                del document["taskId"]

            api.commit(drop)
            return execute(*args, **kwargs)

        return late

    port.rerun_execute = wrap
    result = rig.run(UNAWAITED, port)
    assert result.content.value.startswith(
        diverged('call 1 is tools.slow({"v":1}): Nested call ')
    ), result.content.value
    assert result.content.value.endswith("/c1 was never made")


@needs_runtime
def test_a_run_keeps_only_the_calls_it_never_dispatched(rig, tmp_path, monkeypatch):
    captured = Captured()
    monkeypatch.setattr(codemode_journal, "start_script", captured)
    runs_started: list[Any] = []
    real = captured.real

    def keep(*args: Any, **kwargs: Any) -> Any:
        run = real(*args, **kwargs)
        runs_started.append(run)
        return run

    captured.real = keep
    result = rig.run(THREE, Attempts(tmp_path, never))
    assert not result.is_error, result.content.value
    (run,) = runs_started
    outcome = run.outcome.result(timeout=30)
    assert outcome.issued == ()
    assert outcome.idles == ((0, 1), (1, 2), (2, 3))


class _Raises:
    def result(self, timeout: float | None = None) -> Any:
        raise TimeoutError("the work's own")

    def done(self) -> bool:
        return True


def test_a_polling_wait_passes_the_works_own_timeout_error():
    """Review round 6 (DE36 decision 4): a finished future's own
    ``TimeoutError`` is the work's error, not a poll timeout."""
    from pipy_harness.native.durable.tool_nested import _waited

    signal = threading.Event()
    # Without the fix the wait spins until the signal ends it.
    timer = threading.Timer(2.0, signal.set)
    timer.start()
    try:
        with pytest.raises(TimeoutError, match="the work's own"):
            _waited(_Raises(), signal, "call")  # type: ignore[arg-type]
    finally:
        timer.cancel()


def codemode_task_id(rig: Rig) -> int:
    (task,) = [
        row["id"]
        for row in tool_rows(rig.session)
        if row["input"].get("kind") != "nested"
    ]
    return int(task)


# -- review round 8 ------------------------------------------------------------------------------

TWINS = """\
a = tools.echo({"v": 1})
b = tools.echo({"v": 1})
text(f"{a} {b}")
"""


@needs_runtime
def test_a_key_pointing_at_a_sibling_call_diverges(rig, tmp_path):
    """Two calls with one tool and the same arguments: ``c1`` repointed at
    ``c2``'s task is not ``c1``'s call, neither for the read nor for the
    reattachment (review round 8)."""

    def between(api: Any) -> None:
        async def repoint(tx: Any) -> None:
            first = await tx.doc(NESTED_CALL_DOC, key="c1", seed=None)
            second = await tx.doc(NESTED_CALL_DOC, key="c2", seed=None)
            first["taskId"] = second.snapshot().thaw()["taskId"]

        api.commit(repoint)

    port = Attempts(tmp_path, entries_after(2), between)
    result = rig.run(TWINS, port)
    assert result.content.value == diverged(
        'call 1 is tools.echo({"v":1}), but was another call'
    )
    assert port.of("rerun", "delivered") == []


@needs_runtime
def test_a_retired_key_diverges_and_is_not_made_again(rig, tmp_path):
    """The whole key document retired: the replay's read leaves it absent
    (review round 8)."""
    seen: dict[str, Any] = {}

    def between(api: Any) -> None:
        async def retire(tx: Any) -> None:
            await tx.retire_doc(NESTED_CALL_DOC, key="c1")

        api.commit(retire)

    def after(_api: Any) -> None:
        task = codemode_task_id(rig)
        seen["c1"] = rig.session.snapshot(NESTED_CALL_DOC, task_id=task, key="c1")

    port = Attempts(tmp_path, entries_after(2), between, after=after)
    result = rig.run(THREE, port)
    assert result.content.value == diverged(
        'call 1 is tools.echo({"v":1}), but no call was admitted for it'
    )
    assert seen["c1"] is None
    assert runs(tmp_path) == ["1", "2"]
    assert port.of("rerun", "delivered") == []


# -- review rounds 9 to 11 ----------------------------------------------------------------------


def nested_row(**changes: Any) -> dict[str, Any]:
    """A task row as the key check reads it: task 9's call ``c1``."""
    row: dict[str, Any] = {
        "id": 12,
        "kind": "pi.tool",
        "version": 3,
        "owner": 9,
        "input": {
            "kind": "nested",
            "parent": 9,
            "parentCallId": "call-1",
            "key": "c1",
            "call": {"id": "call-1/c1", "name": "echo", "arguments": {"v": 1}},
        },
    }
    for name, value in changes.items():
        row[name] = value
    return row


def changed_input(**changes: Any) -> dict[str, Any]:
    return nested_row()["input"] | changes


class Rows:
    """The ``task`` lookup of a transaction holding ``rows``."""

    def __init__(self, *rows: dict[str, Any]) -> None:
        self.rows = {row["id"]: row for row in rows}

    async def task(self, task_id: int) -> Any:
        if type(task_id) is not int:
            raise TypeError("task IDs are integers")
        row = self.rows.get(task_id)
        return None if row is None else SimpleNamespace(to_tree=lambda: row)


def key_call(row: dict[str, Any], call_id: str = "call-1/c1"):
    return asyncio.run(
        tool_nested._key_call(Rows(row), 12, 9, "c1", call_id, None, None)
    )


@pytest.mark.parametrize(
    "row",
    [
        nested_row(kind="pi.ordinary"),
        nested_row(version=1),
        nested_row(owner=8),
        nested_row(input=7),
        nested_row(input=None),
        nested_row(input=changed_input(parent=8)),
        nested_row(input=changed_input(key="c2")),
        nested_row(input=changed_input(extra=True)),
        nested_row(input=changed_input(call="echo")),
        nested_row(
            input=changed_input(
                parentCallId="call-2",
                call={"id": "call-2/c1", "name": "echo", "arguments": {}},
            )
        ),
    ],
    ids=[
        "other-kind",
        "old-version",
        "other-owner",
        "scalar-input",
        "null-input",
        "other-parent",
        "other-key",
        "unknown-field",
        "scalar-call",
        "other-caller",
    ],
)
def test_only_the_keys_own_nested_tool_task_is_its_call(row):
    """A key may point at a task that is not this caller's valid nested
    ``pi.tool`` call under that key: it is no admitted call, and a malformed
    row never raises anything else (review rounds 9 and 10)."""
    with pytest.raises(NestedCallRefused):
        key_call(row)


@pytest.mark.parametrize(
    "state",
    [
        [],
        "c1",
        {"taskId": "12"},
        {"taskId": 12.5},
        {"taskId": True},
        {"taskId": 0},
        {"taskId": -3},
        {"taskId": 2**60},
    ],
    ids=["list", "string", "string-task", "float", "bool", "zero", "negative", "huge"],
)
def test_a_malformed_key_document_names_no_task(state):
    """A key document that is no object or names no task ID is refused
    before any lookup (review rounds 10 and 11)."""
    with pytest.raises(NestedCallRefused):
        tool_nested._pointer(state, "call-1/c1")


@pytest.mark.parametrize(
    "result",
    [
        "done",
        {"taskId": 12},
        {"taskId": 12, "output": {}},
        {"taskId": 12, "output": {}, "extra": 1},
        {"taskId": 12, "output": "done"},
        {"taskId": 12.0, "output": {}},
        None,
    ],
    ids=[
        "scalar",
        "no-output",
        "malformed-output",
        "unknown-field",
        "string-output",
        "float-task",
        "null",
    ],
)
def test_a_malformed_stored_result_is_refused(result):
    with pytest.raises(NestedCallRefused):
        tool_nested._key_result(
            {"taskId": 12, "result": result}, 12, "call-1/c1", "echo"
        )


def test_the_keys_own_call_is_its_call():
    assert tool_nested._pointer({}, "call-1/c1") is None
    assert tool_nested._pointer({"taskId": 12}, "call-1/c1") == 12
    assert key_call(nested_row())["id"] == 12
    with pytest.raises(NestedCallRefused):
        key_call(nested_row(), "call-2/c1")


@pytest.mark.parametrize("status", ["pending", "running"])
def test_a_reattached_call_without_a_result_is_never_scheduled(status):
    """A journaled key whose child has neither settled nor is held is
    refused; the reattachment schedules nothing (review round 11)."""
    row = nested_row(state={"status": status, "checkpoint": {"phase": "call"}})
    with pytest.raises(NestedCallRefused, match="has not settled"):
        tool_nested._unstored(row, "call-1/c1", "echo")


def test_a_reattached_call_that_ended_without_a_result_gets_the_fallback():
    row = nested_row(
        state={
            "status": "terminal",
            "outcome": {"status": "faulted", "error": {"message": "boom"}},
        }
    )
    result = tool_nested._unstored(row, "call-1/c1", "echo")
    assert (result.is_error, result.content) == (True, "Tool echo failed: boom")


def whole_result(first: Any, second: Any) -> None:
    first["result"] = second.snapshot().thaw()["result"]


def output_only(first: Any, second: Any) -> None:
    first["result"]["output"] = second.snapshot().thaw()["result"]["output"]


def without_output(first: Any, _second: Any) -> None:
    del first["result"]["output"]


def null_result(first: Any, _second: Any) -> None:
    first["result"] = None


def string_output(first: Any, _second: Any) -> None:
    first["result"]["output"] = "done"


def without_result(first: Any, _second: Any) -> None:
    del first["result"]


@needs_runtime
@pytest.mark.parametrize(
    "change",
    [
        whole_result,
        output_only,
        without_output,
        null_result,
        string_output,
        without_result,
    ],
)
def test_a_key_holding_another_calls_result_diverges(rig, tmp_path, change):
    """``c1`` keeps its own task but holds ``c2``'s result (or only its
    output, or none): the replay diverges instead of answering with it
    (review rounds 10 and 11)."""

    def between(api: Any) -> None:
        async def copy(tx: Any) -> None:
            first = await tx.doc(NESTED_CALL_DOC, key="c1", seed=None)
            second = await tx.doc(NESTED_CALL_DOC, key="c2", seed=None)
            change(first, second)

        api.commit(copy)

    port = Attempts(tmp_path, entries_after(2), between)
    result = rig.run(TWINS, port)
    assert result.content.value == diverged(
        'call 1 is tools.echo({"v":1}), but was another call'
    )
    assert port.of("rerun", "delivered") == []


def test_a_completed_call_without_its_stored_result_is_refused():
    """Settlement stores the result with the ``nested`` marker: a completed
    child without it cannot answer (review round 13)."""
    row = nested_row(
        state={
            "status": "terminal",
            "outcome": {"status": "completed", "result": {"kind": "nested"}},
        }
    )
    with pytest.raises(NestedCallRefused, match="lost its stored result"):
        tool_nested._unstored(row, "call-1/c1", "echo")


class ReadTx:
    """The ``TaskTx`` surface ``admitted_call`` reads: task 9 and ``c1``."""

    def __init__(self, state: dict[str, Any], *rows: dict[str, Any]) -> None:
        self.state, self._tx, self._task_id = state, Rows(*rows), 9

    async def peek_doc(self, _raw: Any, *, key: str) -> Any:
        assert key == "c1"
        return SimpleNamespace(thaw=lambda: self.state)


@pytest.mark.parametrize(
    ("state", "admitted"),
    [
        ({"status": "pending", "checkpoint": {"phase": "call"}}, False),
        ({"status": "running", "checkpoint": {"phase": "call"}}, False),
        (
            {
                "status": "terminal",
                "outcome": {"status": "completed", "result": {"kind": "nested"}},
            },
            False,
        ),
        ({"status": "terminal", "outcome": {"status": "cancelled"}}, True),
    ],
    ids=["pending", "running", "completed-without-result", "ended-without-result"],
)
def test_the_key_read_decides_whether_the_key_can_answer(state, admitted):
    """The read, not only the reattachment, refuses a key that cannot
    answer, so a guest that finishes before the reattachment still
    diverges (review round 13)."""
    tx = ReadTx({"taskId": 12}, nested_row(state=state))
    found = asyncio.run(tool_nested.admitted_call(tx, "c1", "call-1/c1"))
    assert found is not None
    assert (found["name"] == "echo") is admitted


SETTLED = {
    "status": "terminal",
    "outcome": {"status": "completed", "result": {"kind": "nested"}},
}


@pytest.mark.parametrize(
    ("state", "admitted"),
    [
        ({"status": "pending", "checkpoint": {"phase": "call"}}, False),
        ({"status": "running", "checkpoint": {"phase": "call"}}, False),
        ({"status": "terminal", "outcome": {"status": "cancelled"}}, False),
        (SETTLED, True),
    ],
    ids=["pending", "running", "ended-otherwise", "settled"],
)
def test_a_stored_result_answers_only_beside_its_settlement(
    state, admitted, monkeypatch
):
    """Settlement writes the result and the ``nested`` outcome in one
    commit: a result beside any other row is refused, by the read and by
    the reattachment alike (review round 14)."""
    stored = {"taskId": 12, "output": {}}
    monkeypatch.setattr(tool_nested, "_key_result", lambda *_args: stored)
    row = nested_row(state=state)
    tx = ReadTx({"taskId": 12, "result": stored}, row)
    found = asyncio.run(tool_nested.admitted_call(tx, "c1", "call-1/c1"))
    assert found is not None
    assert (found["name"] == "echo") is admitted
    if admitted:
        assert tool_nested._answer(row, stored, "call-1/c1", "echo") is stored
    else:
        with pytest.raises(NestedCallRefused, match="never settled with"):
            tool_nested._answer(row, stored, "call-1/c1", "echo")
