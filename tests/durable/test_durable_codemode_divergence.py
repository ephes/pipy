"""DE36c: the divergence and cleanup matrix of a durable codemode rerun.

``docs/specs/2026-12-08-durable-de36-slices.md`` (DE36c acceptance):
Pi's divergence cases a rerun ends with before any new effect, the
end-too-early check (decision 8), a sandbox ended from outside (decision
10), the cleanup cases of decisions 4 and 16 (calls still running when the
script ends, calls an earlier attempt admitted that the rerun never made
again, calls made before the end but never launched) and the module-version
refusal of a rerun with a journal.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``release``, ``earlier``, ``diverge``, the ``during`` check after
``run.result``, the controller's foreign abort) and ``test/codemode.test.ts``'s
cases "admits no call of a diverging replay, even one the script never made
before", "ends the call when a rerun makes a global call where an earlier
attempt made a tool call", "checks every call a rerun holds before launching
any of them", "ends the call when a resumed script ends where it went on
before", "... ends before calls the live run made, even without a recorded
count", "... a rerun without journal entries ends in its first run, where it
went on before", "stores no outcome when the host closes the sandbox, and
replays the script after a restart", "aborts a call still running when the
script ends" and "admits no call once the script has ended, even one it made
before ending".

Reruns use ``test_durable_codemode_replay.py``'s in-process harness on
Memory and SQLite; the cleanup and sandbox cases use
``test_durable_codemode_closing.py``'s production tool, the reopen on
SQLite.
"""

from __future__ import annotations

import asyncio
import os
import signal
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import test_durable_codemode_closing as closing
import test_durable_codemode_replay as replay
from codemode_driver import JumpClock
from test_durable_codemode_closing import (
    Hooks,
    closing_host,
    end_nested_in_the_outcomes_commit,
    ended_aborted,
    hold_journal_until,
    hold_runs,
    install,
    kind,
    nested_rows,
    start_generation,
    stored_state,
    wait_for,
)
from test_durable_codemode_release import (
    Gate,
    admitted_both,
    gate_runs,
    key_tasks,
)
from test_durable_codemode_replay import (
    Attempts,
    Rig,
    diverged,
    edit,
    entries_after,
    output_of,
    store_texts,
    stored_docs,
)
from test_durable_codemode_tool import (
    ECHO_SCHEMA,
    needs_runtime,
    nested_keys,
    runs,
    tool_of,
    tool_rows,
)
from test_tool_boundaries import isolated

from pipy_harness.native.codemode import host as codemode_host
from pipy_harness.native.durable import codemode_journal, tool_execution
from pipy_harness.native.durable.codemode_docs import stored_result
from pipy_harness.native.durable.codemode_journal import describe
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import RECEIPT_DOC
from pipy_harness.native.durable.tool_nested import DurableNestedCalls
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

WAIT = 30.0
ENDED_EARLY = "it ended after result {seq}, where it went on before"


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture(name="gate")
def gate_fixture(tmp_path: Path) -> Gate:
    return Gate(tmp_path)


@pytest.fixture(name="rig")
def rig_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str, gate: Gate
):
    """The in-process rerun harness with the ``gate`` tool."""
    isolated(monkeypatch, tmp_path)
    rig = Rig(backend, tmp_path, monkeypatch)
    real_start_of = codemode_journal._start_of

    def start_of(*args: Any, **kwargs: Any) -> dict[str, Any]:
        start = real_start_of(*args, **kwargs)
        start["store"] = store_texts(rig.store)
        return start

    monkeypatch.setattr(codemode_journal, "_start_of", start_of)
    real_registry = replay.registry_of

    def registry_of(root: Path, port: Attempts) -> Any:
        value = real_registry(root, port)
        value.install(Extension("tool:gate", tools=(tool_of(gate),)))
        return value

    monkeypatch.setattr(replay, "registry_of", registry_of)
    yield rig
    gate.opened.set()
    for session in rig.sessions:
        session.close(timeout=10)


@pytest.fixture(name="hooks")
def hooks_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The production codemode tool with ``hold`` and ``pause``."""
    isolated(monkeypatch, tmp_path)
    hooks = Hooks()
    restore = install(hooks)
    monkeypatch.setattr(closing, "closing_registry", pause_registry)
    yield hooks
    (tmp_path / "pause.block").unlink(missing_ok=True)
    restore()


@pytest.fixture(name="session")
def session_fixture(tmp_path: Path, hooks: Hooks, backend: str):
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


class Recorder:
    """The attempt's ``_observe`` events, in order."""

    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def __call__(self, event: str, value: Any) -> None:
        self.events.append((event, value))

    def of(self, kind_: str) -> list[Any]:
        return [value for event, value in self.events if event == kind_]


def results(port: Attempts) -> list[Any]:
    return port.of("rerun", "result")


def assert_stored_once(port: Attempts, result: Any, text: str) -> None:
    """The divergence is the call's result and the only outcome the rerun
    stored; the run's own outcome never was."""
    assert result.is_error
    assert result.content.value == text
    assert results(port) == [stored_result(text, True)]
    # A divergence's outcome lists the calls too (DE37b).
    ((details),) = port.details("rerun")
    assert all(
        row["status"] in ("ok", "error", "cancelled") for row in details["calls"]
    )


# -- Pi's divergence cases ----------------------------------------------------------------

DIVERGING = """\
a = tools.echo.submit({"v": 1})
b = tools.echo.submit({"v": 2})
if load("more"):
    tools.echo.submit({"v": "new"})
text(a.result() + " " + b.result())
"""


@needs_runtime
def test_a_diverging_replay_admits_no_call_even_one_never_made_before(rig, tmp_path):
    """Both results were journaled; the rerun's first run also makes a call
    the earlier attempt never made. It is held, the count diverges, and no
    key is admitted: the keys before and after the rerun are the same."""
    rig.store["more"] = False
    seen: dict[str, Any] = {}

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert journal["firstIssued"] == 2
        run["start"]["store"] = store_texts({"more": True})

    def between(api: Any) -> None:
        edit(change)(api)
        seen["keys"] = key_tasks(rig)

    port = Attempts(tmp_path, entries_after(2), between)
    result = rig.run(DIVERGING, port)
    assert_stored_once(
        port, result, diverged("its first run made 3 calls, where it had made 2")
    )
    assert key_tasks(rig) == seen["keys"]
    assert sorted(seen["keys"]) == ["c1", "c2"]
    assert sorted(runs(tmp_path)) == ["1", "2"]
    assert port.of("rerun", "launch") == []


TARGET = """\
if load("g"):
    a = search_tools("echo", limit=1)
else:
    a = tools.gate({"v": 1})
text(str(a))
"""


@needs_runtime
def test_a_global_where_an_earlier_attempt_admitted_a_tool_call_diverges(rig, tmp_path):
    """The earlier attempt admitted the gate under ``c1`` (running at the
    cut, not journaled); the rerun calls a global at id 1. The release
    checks it against the key, diverges, launches nothing, and the gate the
    rerun never made again ends in the divergence's commit."""
    rig.store["g"] = False
    seen: dict[str, Any] = {}

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert journal["firstIssued"] == 1 and journal["entries"] == []
        run["start"]["store"] = store_texts({"g": True})

    def between(api: Any) -> None:
        edit(change)(api)
        seen["keys"] = key_tasks(rig)

    port = Attempts(tmp_path, admitted_both(1), between)
    result = rig.run(TARGET, port)
    assert_stored_once(
        port,
        result,
        diverged(
            'call 1 is search_tools({"query":"echo","limit":1,"namespace":null}), '
            'but was tools.gate({"v":1})'
        ),
    )
    assert key_tasks(rig) == seen["keys"] == {"c1": seen["keys"]["c1"]}
    assert port.of("rerun", "launch") == []
    assert_children_ended(rig.session)
    assert len(gate_runs(tmp_path)) <= 1


def assert_children_ended(session: Session) -> None:
    rows = {
        row["input"]["key"]: row
        for row in tool_rows(session)
        if row["input"].get("kind") == "nested"
    }
    assert rows
    assert all(ended_aborted(row) for row in rows.values()), rows


HELD = """\
a = tools.gate.submit({"v": 1})
b = tools.gate.submit({"v": 2})
c = tools.gate.submit({"v": load("c")})
text(f"{a.result()} {b.result()} {c.result()}")
"""


@needs_runtime
def test_every_held_call_is_checked_before_any_of_them_launches(rig, tmp_path):
    """Three held calls whose third has other arguments: the release
    diverges at call 3 and none of the three launches; the earlier
    attempt's children end in the divergence's commit."""
    rig.store["c"] = 3
    seen: dict[str, Any] = {}

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"c": 4})

    def between(api: Any) -> None:
        edit(change)(api)
        seen["keys"] = key_tasks(rig)

    port = Attempts(tmp_path, admitted_both(1, 2, 3), between)
    result = rig.run(HELD, port)
    assert_stored_once(
        port,
        result,
        diverged('call 3 is tools.gate({"v":4}), but was tools.gate({"v":3})'),
    )
    assert sorted(seen["keys"]) == ["c1", "c2", "c3"]
    assert key_tasks(rig) == seen["keys"]
    assert port.of("rerun", "launch") == []
    assert_children_ended(rig.session)
    # The earlier attempt's calls run in turn and the gate never opens.
    assert len(gate_runs(tmp_path)) <= 1


@needs_runtime
def test_a_divergence_at_large_arguments_stores_the_cut_text(rig, tmp_path):
    """Arguments of 100 000 characters of JSON: the stored text holds the
    200-character preview, and the call settles with the divergence."""
    rig.store["v"] = "a"
    code = 'text(tools.echo({"v": load("v")}))\n'

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"v": "x" * 99_992})

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(code, port)
    from pipy_harness.native.codemode.deterministic import HostCall

    spelled = describe(HostCall(1, "tool", "echo", {"v": "x" * 99_992}))
    assert len(spelled) == len("tools.echo()") + codemode_journal.PREVIEW_CHARS
    assert spelled.endswith("xxx...)")
    assert_stored_once(
        port,
        result,
        diverged(f'call 1 is {spelled}, but was tools.echo({{"v":"a"}})'),
    )
    assert runs(tmp_path) == ['"a"']
    assert nested_keys(rig.session) == ["c1"]


# -- ending too early (decision 8) ----------------------------------------------------------

EARLY = """\
a = tools.echo({"v": 1})
if load("stop"):
    text("early")
else:
    b = tools.echo({"v": 2})
    text(f"{a} {b}")
"""


@needs_runtime
@pytest.mark.parametrize("count", ["recorded", "removed"])
def test_a_rerun_ending_where_it_went_on_before_diverges(rig, tmp_path, count):
    """Both results journaled; the rerun ends after result 1. With the count
    the earlier attempt recorded after result 1 (it acknowledged that
    result), and without it (entry 2's id is above the calls the rerun
    made): the call ends with Pi's text, not the script's output."""
    rig.store["stop"] = False

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert journal["entries"][0]["issuedAfter"] == 2
        if count == "removed":
            del journal["entries"][0]["issuedAfter"]
        run["start"]["store"] = store_texts({"stop": True})

    port = Attempts(tmp_path, entries_after(2), edit(change))
    result = rig.run(EARLY, port)
    assert_stored_once(port, result, diverged(ENDED_EARLY.format(seq=1)))
    assert runs(tmp_path) == ["1", "2"]
    assert nested_keys(rig.session) == ["c1", "c2"]
    # No count is stored after the divergence.
    assert port.of("rerun", "journal") == []


@needs_runtime
def test_a_rerun_ending_after_its_last_replayed_result_completes(rig, tmp_path):
    """Cut after the last journal commit, before the outcome: the rerun
    ends after the last replayed result, as the first attempt did, and
    stores the script's output."""
    rig.store["stop"] = False
    port = Attempts(tmp_path, entries_after(2))
    result = rig.run(EARLY, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2"


FIRST_RUN = """\
if not load("stop"):
    tools.gate({"v": 1})
text("first")
"""


@needs_runtime
def test_a_rerun_without_entries_ending_in_its_first_run_diverges(rig, tmp_path):
    """The earlier attempt's first run made the gate call (count recorded,
    the gate admitted and running); the rerun ends in its first run: it
    diverges, and the gate it never made again ends in the divergence's
    commit."""
    rig.store["stop"] = False

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert journal["firstIssued"] == 1 and journal["entries"] == []
        run["start"]["store"] = store_texts({"stop": True})

    port = Attempts(tmp_path, admitted_both(1), edit(change))
    result = rig.run(FIRST_RUN, port)
    assert_stored_once(port, result, diverged(ENDED_EARLY.format(seq=0)))
    assert nested_keys(rig.session) == ["c1"]
    assert_children_ended(rig.session)


@needs_runtime
def test_a_rerun_ending_early_with_another_fingerprint_is_the_fingerprint_refusal(
    rig, tmp_path
):
    """Decision 9: the fingerprint comes before the end-too-early check."""
    rig.store["stop"] = False

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"stop": True})
        run["start"]["fingerprint"] = "another sandbox"

    port = Attempts(tmp_path, entries_after(2), edit(change))
    result = rig.run(EARLY, port)
    assert result.is_error
    assert result.content.value.startswith(
        "The script cannot resume: the sandbox changed since it started "
        "(another sandbox -> "
    )
    assert results(port) == [stored_result(result.content.value, True)]
    assert port.of("rerun", "delivered") == []


# -- the module version on a rerun with a journal -------------------------------------------


@needs_runtime
def test_a_rerun_with_a_journal_under_another_version_is_refused_before_any_worker(
    rig, tmp_path, monkeypatch
):
    seen: dict[str, Any] = {}

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["version"] = 99

    def between(api: Any) -> None:
        edit(change)(api)
        seen["before"] = stored_docs(api)
        from pipy_harness.native.codemode.deterministic import (
            start_script as real,
        )

        def start_script(*args: Any, **kwargs: Any) -> Any:
            seen["worker"] = True
            return real(*args, **kwargs)

        monkeypatch.setattr(codemode_journal, "start_script", start_script)

    def after(api: Any) -> None:
        seen["after"] = stored_docs(api)

    port = Attempts(tmp_path, entries_after(1), between)
    port.after = after
    result = rig.run(replay.THREE, port)
    text = (
        "The script cannot resume: it started under code mode version 99, "
        f"this is {codemode_journal.CODEMODE_MODULE_VERSION}."
    )
    assert_stored_once(port, result, text)
    assert "worker" not in seen
    assert seen["after"]["journal"] == seen["before"]["journal"]
    assert len(seen["before"]["journal"]["entries"]) == 1
    assert nested_keys(rig.session) == ["c1"]


# -- cleanup (decisions 4 and 16) -------------------------------------------------------------

UNAWAITED_HOLD = """\
h = tools.hold.submit({})
search_tools("echo")
text("done")
"""


@needs_runtime
def test_a_call_still_running_when_the_script_ends_is_aborted_in_its_outcome(
    session, tmp_path, hooks, monkeypatch
):
    """Pi "aborts a call still running when the script ends": the hold
    (never awaited) is ended ``aborted`` in the outcome's own commit, its
    tool ran once, and the codemode call settles."""
    hold_journal_until(hooks, hooks.hold_started)
    seen = end_nested_in_the_outcomes_commit(monkeypatch)
    result, _cid = closing.run(session, tmp_path, UNAWAITED_HOLD, hooks)
    assert not result.is_error, result.content.value
    assert output_of(result) == "done"
    (stored,) = seen
    assert stored["isError"] is False
    (hold,) = nested_rows(session).values()
    assert ended_aborted(hold)
    wait_for(lambda: len(hold_runs(tmp_path)) == 2, "the hold's end")
    assert hold_runs(tmp_path) == ["start hold", "end hold cancelled=True"]


@needs_runtime
@pytest.mark.parametrize("ending", ["returns", "times out"])
def test_a_call_made_before_the_end_but_not_launched_is_never_launched(
    session, tmp_path, hooks, monkeypatch, ending
):
    """Pi "admits no call once the script has ended, even one it made
    before ending": a call whose count was never committed (the script
    returns at once), and one whose count commit is held until the run
    timed out, never launch: no key, the tool never runs."""
    held: list[Any] = []
    if ending == "returns":
        code = 'h = tools.echo.submit({"v": 1})\ntext("done")\n'
    else:
        code = (
            '// @options: {"timeout_ms": 60000}\n'
            'h = tools.echo.submit({"v": 1})\nsearch_tools("echo")\n'
        )

        # The deadline passes once the count is about to be committed.
        clock = JumpClock()
        monkeypatch.setattr(codemode_host, "time", clock)

        def commit(real: Callable[..., Any], change: Any) -> Any:
            if kind(change) == "journal":
                run = hooks.attempt._run
                assert run is not None
                clock.advance(60)
                assert run.outcome.exception(timeout=WAIT) is None
                held.append(run.outcome.result().error)
            return real(change)

        hooks.commit = commit
    result, _cid = closing.run(session, tmp_path, code, hooks)
    if ending == "returns":
        assert not result.is_error, result.content.value
        assert output_of(result) == "done"
    else:
        assert result.is_error and "timed out" in result.content.value
        # The count commit was held until the run had timed out.
        (error,) = held
        assert error is not None and error.kind.value == "timeout"
    assert nested_keys(session) == []
    assert runs(tmp_path) == []


@needs_runtime
def test_a_call_launched_before_the_end_is_admitted_and_ended_unrun(
    session, tmp_path, hooks, monkeypatch
):
    """The hold's admission is held until the run finished, and its child
    is held before its environment until the closing commit is published:
    the child is admitted, ended ``aborted`` in the closing commit, and its
    tool never runs."""
    real_call = DurableNestedCalls._call
    published = threading.Event()

    async def held_call(self: Any, *args: Any, **kwargs: Any) -> Any:
        while not (hooks.attempts and hooks.attempt._stop.is_set()):
            await asyncio.sleep(0.005)
        run = hooks.attempt._run
        assert run is not None
        while not run.finished:
            await asyncio.sleep(0.005)
        return await real_call(self, *args, **kwargs)

    async def transport(request_call: Any) -> None:
        if request_call.tool_name != "hold":
            return
        while not published.is_set():
            await asyncio.sleep(0.005)

    def commit(real: Callable[..., Any], change: Any) -> Any:
        try:
            return real(change)
        finally:
            if kind(change) == "close":
                published.set()

    monkeypatch.setattr(DurableNestedCalls, "_call", held_call)
    monkeypatch.setattr(tool_execution, "_transport_seam", transport)
    hooks.commit = commit
    recorder = Recorder()
    monkeypatch.setattr(codemode_journal, "_observe", recorder)
    result, _cid = closing.run(session, tmp_path, UNAWAITED_HOLD, hooks)
    assert not result.is_error, result.content.value
    assert output_of(result) == "done"
    assert recorder.of("launch") == [1, 2]
    assert recorder.of("admission") == [1]
    (hold,) = nested_rows(session).values()
    assert ended_aborted(hold)
    assert hold_runs(tmp_path) == []


# -- a sandbox ended from outside (decision 10) ----------------------------------------------


class Pause:
    """Returns ``paused``; while ``pause.block`` exists it first waits until
    its call is cancelled (and still returns ``paused``)."""

    def __init__(self, root: Path, hooks: Hooks) -> None:
        self.root, self.hooks = Path(root), hooks
        self.definition = ToolDefinition(
            "pause", "Pause while blocked", ECHO_SCHEMA, schema_mode="foreign"
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        with open(self.root / "pause.runs", "a") as out:
            out.write("start\n")
        self.hooks.hold_started.set()
        while (self.root / "pause.block").exists():
            if context.cancel_event.wait(0.01):
                break
        return ToolExecutionResult(
            request.tool_request_id,
            "paused",
            provider_correlation_id=request.provider_correlation_id,
        )


def pause_registry(root: Path, hooks: Hooks) -> Registry[Any]:
    value = REAL_CLOSING_REGISTRY(root, hooks)
    value.install(Extension("tool:pause", tools=(tool_of(Pause(root, hooks)),)))
    return value


REAL_CLOSING_REGISTRY = closing.closing_registry
PAUSED = "text(tools.pause({}))\n"


def kill_worker(hooks: Hooks) -> int:
    """SIGKILL the attempt's worker alone, once the pause runs."""
    assert hooks.hold_started.wait(WAIT), "the pause never started"
    run = hooks.attempt._run
    assert run is not None and run.worker_pid is not None
    pid = run.worker_pid
    os.kill(pid, signal.SIGKILL)
    return pid


@needs_runtime
def test_a_worker_killed_from_outside_with_the_host_alive_is_the_sandbox_failure(
    session, tmp_path, hooks, monkeypatch
):
    """The worker alone is SIGKILLed while the script waits on the pause and
    the session stays open: after the grace the call settles with the
    sandbox failure, stored once, and the pause ends with the call."""
    (tmp_path / "pause.block").touch()
    monkeypatch.setattr(codemode_journal, "_FOREIGN_END_GRACE_SECONDS", 0.5)
    closes: list[str] = []

    def commit(real: Callable[..., Any], change: Any) -> Any:
        if kind(change) == "close":
            closes.append("close")
        return real(change)

    hooks.commit = commit
    killer = threading.Thread(target=kill_worker, args=(hooks,), daemon=True)
    killer.start()
    result, _cid = closing.run(session, tmp_path, PAUSED, hooks)
    killer.join(WAIT)
    assert result.is_error
    assert (
        "Script sandbox failed: the worker ended by signal "
        f"{int(signal.SIGKILL)}" in result.content.value
    ), result.content.value
    assert closes == ["close"]
    (pause,) = nested_rows(session).values()
    assert ended_aborted(pause)


def test_the_grace_is_two_seconds():
    assert codemode_journal._FOREIGN_END_GRACE_SECONDS == 2.0


def receipt_of(path: Path, task_id: int) -> Any:
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        return session.snapshot(RECEIPT_DOC, task_id=task_id)
    finally:
        session.close(timeout=10)


@needs_runtime
def test_a_worker_killed_while_the_host_closes_stores_nothing_and_replays(
    tmp_path, monkeypatch
):
    """The worker alone is SIGKILLed while the script waits on the pause,
    and the session closes within the grace: nothing is stored (the task
    is not terminal, no receipt, no result), and the reopen replays and
    finishes with the uninterrupted output."""
    isolated(monkeypatch, tmp_path)
    monkeypatch.setattr(closing, "closing_registry", pause_registry)
    recorder = Recorder()
    monkeypatch.setattr(codemode_journal, "_observe", recorder)
    hooks = Hooks()
    restore = install(hooks)
    (tmp_path / "pause.block").touch()
    try:
        session = Session(
            open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
        )
        host = closing_host(session, tmp_path, PAUSED, hooks)
        cid = host.create()
        start_generation(host, cid)
        kill_worker(hooks)
        wait_for(lambda: bool(recorder.of("foreign end")), "the grace")
        assert recorder.of("foreign end") == [int(signal.SIGKILL)]
        session.close(timeout=WAIT)
        assert session._owner._failure is None
    finally:
        restore()
    run, _rows, task_id = stored_state(tmp_path / "session.sqlite")
    assert "result" not in run
    assert receipt_of(tmp_path / "session.sqlite", task_id) is None
    task = row_of(tmp_path / "session.sqlite", task_id)
    assert task["state"]["status"] != "terminal"
    assert recorder.of("result") == []
    (tmp_path / "pause.block").unlink()
    result, _rows, _hooks = closing.resume(tmp_path, PAUSED)
    assert not result.is_error, result.content.value
    assert output_of(result) == "paused"


def row_of(path: Path, task_id: int) -> dict[str, Any]:
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (row,) = [r for r in tool_rows(session) if r["id"] == task_id]
        return row
    finally:
        session.close(timeout=10)


def test_a_run_that_reports_no_foreign_end_waits_for_no_grace(monkeypatch):
    """Only a worker ended by a signal the run did not send waits for the
    tool call's cancel event; an ordinary failed run is stored at once."""
    from pipy_harness.native.codemode.outcome import (
        ErrorKind,
        ScriptError,
        ScriptOutcome,
    )

    outcome = ScriptOutcome(ScriptError(ErrorKind.SANDBOX, "x"))
    assert outcome.killed_by is None
    monkeypatch.setattr(codemode_journal, "_FOREIGN_END_GRACE_SECONDS", 60.0)
    started = time.monotonic()
    call = codemode_journal.CodemodeCall.__new__(codemode_journal.CodemodeCall)
    call._setup = _Setup(threading.Event())

    async def main() -> bool:
        return await call._host_went_away(outcome)

    assert asyncio.run(main()) is False
    assert time.monotonic() - started < 30


class _Setup:
    def __init__(self, cancel: threading.Event) -> None:
        self.cancel = cancel


def test_a_foreign_end_waits_for_the_cancel_event_within_the_grace(monkeypatch):
    from pipy_harness.native.codemode.outcome import (
        ErrorKind,
        ScriptError,
        ScriptOutcome,
    )

    monkeypatch.setattr(codemode_journal, "_FOREIGN_END_GRACE_SECONDS", 5.0)
    outcome = ScriptOutcome(ScriptError(ErrorKind.SANDBOX, "x"), killed_by=9)
    cancel = threading.Event()
    call = codemode_journal.CodemodeCall.__new__(codemode_journal.CodemodeCall)
    call._setup = _Setup(cancel)
    threading.Timer(0.2, cancel.set).start()
    started = time.monotonic()

    async def main() -> bool:
        return await call._host_went_away(outcome)

    assert asyncio.run(main()) is True
    assert time.monotonic() - started < 4.0
