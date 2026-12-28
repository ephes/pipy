"""DE36a2: the end of a durable codemode attempt.

``docs/specs/2026-12-08-durable-de36-slices.md`` decisions 4 and 16: the
stop is set under the nested calls' admission lock (``DurableNestedCalls.
stop``), also by the run's I/O thread when it decides the run is over
(``on_finished``); every outcome, an unexpected error's fixed text
included, is stored in one closing commit that first waits for every
launched call's admission and the pump's commit in flight and then ends the
call's live nested children (``end_nested``); a child whose row another
commit made terminal is signalled before the publication returns, and its
worker enters the tool port only through ``TaskSignal.claim``.

Memory and SQLite in process; SQLite reruns after a SIGKILL of the host
process (the hook blocks after the kill) and a reopen. The in-process rerun
harness is ``test_durable_codemode_replay.py``'s.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from codemode_driver import JumpClock
from test_durable_codemode_replay import (
    SUBMITTED,
    Attempts,
    Rig,
    edit,
    entries_after,
    hold_until_the_run_ended,
    output_of,
    stored_docs,
)
from test_durable_codemode_tool import (
    ECHO_SCHEMA,
    Echo,
    codemode_result,
    needs_runtime,
    nested_keys,
    runs,
    runtime_paths,
    tool_of,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call, entries
from test_tool_boundaries import isolated

from pipy_harness.native.codemode import deterministic
from pipy_harness.native.codemode import host as codemode_host
from pipy_harness.native.durable import (
    codemode_journal,
    codemode_tool,
    run_slots,
    tool_execution,
    tool_nested,
)
from pipy_harness.native.durable.codemode_docs import RUN_DOC
from pipy_harness.native.durable.codemode_journal import (
    FAILED,
    CodemodeCall,
)
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_TOOL_NAME,
    CodemodeToolOptions,
    codemode_extension,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.task_signal import TaskSignal
from pipy_harness.native.durable.tool_nested import DurableNestedCalls
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

TESTS_DIR = Path(__file__).parent
WAIT = 20.0


class Boom(RuntimeError):
    """An unexpected error of the attempt."""


# A private marker and a lone surrogate: neither may reach storage.
PRIVATE = "private-marker-4711 \ud800"


def log(root: Path, line: str) -> None:
    with open(Path(root) / "hold.runs", "a") as out:
        out.write(line + "\n")


def hold_runs(root: Path) -> list[str]:
    path = Path(root) / "hold.runs"
    return path.read_text().splitlines() if path.exists() else []


@dataclass
class Hooks:
    """What a test does around the production codemode tool: each attempt
    (``attempts``), its commits (``commit(commit, change)``), its nested
    executes (``execute(execute, *args, **kwargs)``) and the hold tool's
    start (``on_hold``)."""

    attempts: list[CodemodeCall] = field(default_factory=list)
    commit: Callable[..., Any] | None = None
    execute: Callable[..., Any] | None = None
    on_hold: Callable[[Any], None] | None = None
    hold_started: threading.Event = field(default_factory=threading.Event)

    @property
    def attempt(self) -> CodemodeCall:
        return self.attempts[-1]

    def soon(self, fn: Callable[..., Any], *args: Any) -> None:
        loop = self.attempt._loop
        assert loop is not None
        loop.call_soon_threadsafe(fn, *args)


def install(hooks: Hooks) -> Callable[[], None]:
    """Capture the production tool's attempts and wrap their setup."""

    class Captured(CodemodeCall):
        def __init__(self, setup: Any) -> None:
            commit, execute = setup.commit, setup.execute

            def wrapped_commit(change: Any) -> Any:
                if hooks.commit is None:
                    return commit(change)
                return hooks.commit(commit, change)

            def wrapped_execute(*args: Any, **kwargs: Any) -> Any:
                if hooks.execute is None:
                    return execute(*args, **kwargs)
                return hooks.execute(execute, *args, **kwargs)

            super().__init__(
                replace(setup, commit=wrapped_commit, execute=wrapped_execute)
            )
            hooks.attempts.append(self)

    previous = getattr(codemode_tool, "CodemodeCall")  # noqa: B009
    setattr(codemode_tool, "CodemodeCall", Captured)  # noqa: B010

    def restore() -> None:
        setattr(codemode_tool, "CodemodeCall", previous)  # noqa: B010

    return restore


def kind(change: Any) -> str:
    """``journal``, ``close`` or another commit of the attempt."""
    name = getattr(change, "__qualname__", "")
    if name.startswith("_journal_change."):
        return "journal"
    if name.endswith("._decide.<locals>.close"):
        return "close"
    return name.rsplit(".", 1)[-1]


class Hold:
    """Runs until its call is cancelled (or ``WAIT``), recording its start
    and end in ``hold.runs``."""

    def __init__(self, root: Path, hooks: Hooks, name: str = "hold") -> None:
        self.root, self.hooks, self.name = Path(root), hooks, name
        self.definition = ToolDefinition(
            name, "Hold until cancelled", ECHO_SCHEMA, schema_mode="foreign"
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        log(self.root, f"start {self.name}")
        self.hooks.hold_started.set()
        if self.hooks.on_hold is not None:
            self.hooks.on_hold(context)
        cancelled = context.cancel_event.wait(WAIT)
        log(self.root, f"end {self.name} cancelled={cancelled}")
        return ToolExecutionResult(
            request.tool_request_id,
            f"{self.name} done",
            provider_correlation_id=request.provider_correlation_id,
        )


def closing_registry(root: Path, hooks: Hooks) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    value.install(Extension("tool:hold", tools=(tool_of(Hold(root, hooks)),)))
    value.install(codemode_extension(CodemodeToolOptions(paths=runtime_paths(root))))
    return value


class LimitedHost(Host):
    """A host whose scheduler has a restart limit."""

    restart_limit: int | None = None

    def open(self) -> TaskScheduler:
        if self.scheduler is None:
            self.scheduler = TaskScheduler(
                self.session,
                [self.generation, self.tool],
                agent=self.source,
                restart_limit=self.restart_limit or 5,
            )
            self.conversations.attach(self.scheduler)
            self.scheduler.open()
            self.scheduler.resume()
        return self.scheduler


def closing_host(session: Session, root: Path, code: str, hooks: Hooks) -> LimitedHost:
    return LimitedHost(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": code}), DONE, DONE],
        closing_registry(root, hooks),
    )


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture(name="hooks")
def hooks_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    isolated(monkeypatch, tmp_path)
    hooks = Hooks()
    restore = install(hooks)
    yield hooks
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


def run(session: Session, root: Path, code: str, hooks: Hooks) -> tuple[Any, int]:
    host = closing_host(session, root, code, hooks)
    cid = host.create()
    host.submit(cid)
    return codemode_result(session, cid), cid


def nested_rows(session: Session) -> dict[str, dict[str, Any]]:
    return {
        row["input"]["key"]: row
        for row in tool_rows(session)
        if row["input"].get("kind") == "nested"
    }


def ended_aborted(row: dict[str, Any]) -> bool:
    state = row["state"]
    return state["status"] == "terminal" and state["outcome"]["status"] == "aborted"


def wait_for(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + WAIT
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.005)


def journal_batch(change: Any) -> list[Any]:
    """The finished calls a journal commit appends."""
    cells = dict(
        zip(
            change.__code__.co_freevars,
            (cell.cell_contents for cell in change.__closure__ or ()),
            strict=True,
        )
    )
    return list(cells["batch"])


def hold_journal_until(hooks: Hooks, event: threading.Event) -> None:
    """Hold the attempt's journal commits that append results until
    ``event`` (a count alone opens the launch gate and passes)."""

    def commit(real: Callable[..., Any], change: Any) -> Any:
        if kind(change) == "journal" and journal_batch(change):
            assert event.wait(WAIT), "the journal commit was never released"
        return real(change)

    hooks.commit = commit


# -- decision 16: children end with the attempt ----------------------------------------

SUBMITS_HOLD = """\
h = tools.hold.submit({})
search_tools("echo")
text("done")
"""


@needs_runtime
def test_a_script_that_submits_a_hold_and_returns_ends_it_in_its_outcome(
    session, tmp_path, hooks
):
    """The outcome's commit ends the hold (``aborted``), its invocation is
    signalled and returns, the codemode call settles and a following turn
    of the session runs (decision 16)."""
    hold_journal_until(hooks, hooks.hold_started)
    host = closing_host(session, tmp_path, SUBMITS_HOLD, hooks)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session, cid)
    assert not result.is_error, result.content.value
    assert output_of(result) == "done"
    (hold,) = nested_rows(session).values()
    assert ended_aborted(hold)
    wait_for(lambda: len(hold_runs(tmp_path)) == 2, "the hold's end")
    assert hold_runs(tmp_path) == ["start hold", "end hold cancelled=True"]
    host.submit(cid, "again")


@needs_runtime
def test_both_submitted_calls_end_in_a_divergences_commit(session, tmp_path, hooks):
    """The first call holds, the second is admitted behind it; a divergence
    ends both in its commit and the second's tool never runs."""
    code = """\
a = tools.hold.submit({})
b = tools.echo.submit({"v": 2})
search_tools("echo")
text("x")
"""
    diverged = threading.Event()
    admitted: list[str] = []

    def execute(real: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        report = kwargs["admitted"]

        def diverge() -> None:
            assert hooks.hold_started.wait(WAIT)
            hooks.soon(hooks.attempt._diverge, "the test diverged")
            diverged.set()

        def passed() -> None:
            # On the phase loop: never block here.
            report()
            admitted.append(kwargs["key"])
            if kwargs["key"] == "c2":
                threading.Thread(target=diverge, daemon=True).start()

        if kwargs["key"] == "c2":
            # Handoffs run on threads of their own: the echo is handed over
            # only once the hold runs, so it is admitted behind it.
            assert hooks.hold_started.wait(WAIT)
        return real(*args, **{**kwargs, "admitted": passed})

    hooks.execute = execute
    hold_journal_until(hooks, diverged)
    result, _cid = run(session, tmp_path, code, hooks)
    assert result.is_error
    assert result.content.value == codemode_journal.DIVERGED + "the test diverged"
    rows = nested_rows(session)
    assert sorted(rows) == ["c1", "c2"]
    assert all(ended_aborted(row) for row in rows.values())
    assert runs(tmp_path) == []
    wait_for(lambda: len(hold_runs(tmp_path)) == 2, "the hold's end")


# -- decision 4 (a): the stop against scheduling -------------------------------------------


def pause_execute(
    monkeypatch: pytest.MonkeyPatch, stage: str, hooks: Hooks, then: Callable[[], None]
) -> list[str]:
    """At ``stage`` of the first nested execute, ``then()`` and wait until
    the attempt's stop is set."""
    seen: list[str] = []

    def seam(at: str, call_id: str) -> None:
        if at != stage or seen:
            return
        seen.append(call_id)
        then()
        wait_for(hooks.attempt._stop.is_set, "the stop")

    monkeypatch.setattr(tool_nested, "_execute_seam", seam)
    return seen


@needs_runtime
def test_a_launch_paused_before_the_lock_admits_nothing_after_the_stop(
    session, tmp_path, hooks, monkeypatch
):
    """The stop is set while a launch waits to take the admission lock:
    the launch admits nothing, and the attempt's error is the stored fixed
    text (decision 4)."""
    seen = pause_execute(
        monkeypatch, "lock", hooks, lambda: hooks.soon(hooks.attempt._fail, Boom())
    )
    result, _cid = run(session, tmp_path, 'text(tools.echo({"v": 1}))', hooks)
    assert seen and seen[0].endswith("/c1")
    assert result.is_error
    assert result.content.value == FAILED
    assert nested_keys(session) == []
    assert runs(tmp_path) == []


@needs_runtime
def test_a_launch_scheduled_before_the_stop_is_waited_for_and_ended(
    session, tmp_path, hooks, monkeypatch
):
    """The stop is set after a launch scheduled its admission, whose commit
    is held: the closing commit waits for the admission and ends the
    admitted child in the same commit as the outcome."""
    gate = threading.Event()
    real_call = DurableNestedCalls._call

    async def held_call(self: Any, *args: Any, **kwargs: Any) -> Any:
        while not gate.is_set():
            await asyncio.sleep(0.005)
        return await real_call(self, *args, **kwargs)

    monkeypatch.setattr(DurableNestedCalls, "_call", held_call)
    closes: list[str] = []

    def commit(real: Callable[..., Any], change: Any) -> Any:
        if kind(change) == "close":
            closes.append("close")
        return real(change)

    hooks.commit = commit

    waited: list[bool] = []

    def release() -> None:
        wait_for(lambda: bool(hooks.attempts) and hooks.attempt._stop.is_set(), "stop")
        # The launch's wait ended with the stop; the closing commit waits
        # for the held admission.
        time.sleep(0.3)
        waited.append(closes == [])
        gate.set()

    threading.Thread(target=release, daemon=True).start()
    pause_execute(
        monkeypatch, "scheduled", hooks, lambda: hooks.soon(hooks.attempt._fail, Boom())
    )
    result, _cid = run(session, tmp_path, "text(tools.hold({}))", hooks)
    assert result.content.value == FAILED
    (hold,) = nested_rows(session).values()
    assert ended_aborted(hold)
    assert waited == [True]
    assert closes == ["close"]


# -- decision 4 (b): the guest's finish ------------------------------------------------------


@needs_runtime
@pytest.mark.parametrize("ending", ["returns", "times out"])
def test_the_guests_finish_stops_a_launch_before_it_admits(
    session, tmp_path, hooks, monkeypatch, ending
):
    """A launch paused after its ``_stopped`` check, before ``execute``
    takes the lock, resumed while the run's cleanup after its end is held:
    the stop was set when the end was accepted and nothing is admitted."""
    code = 'h = tools.echo.submit({"v": 1})\nsearch_tools("echo")\n'
    if ending == "returns":
        code += 'text("done")\n'
    else:
        code = '// @options: {"timeout_ms": 60000}\n' + code + "while True:\n    pass\n"
    entered, finished, launched = (threading.Event() for _ in range(3))
    stop_at_finish: list[bool] = []
    # The deadline passes once the launch is paused.
    clock = JumpClock()
    monkeypatch.setattr(codemode_host, "time", clock)

    def seam(at: str, _call_id: str) -> None:
        if at == "lock":
            entered.set()
            if ending == "times out":
                clock.advance(60)
            assert finished.wait(WAIT), "the run never finished"

    def after_finish() -> None:
        stop_at_finish.append(hooks.attempt._stop.is_set())
        finished.set()
        launched.wait(WAIT)

    def execute(real: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return real(*args, **kwargs)
        finally:
            launched.set()

    monkeypatch.setattr(tool_nested, "_execute_seam", seam)
    monkeypatch.setattr(deterministic, "_after_finish", after_finish)
    hooks.execute = execute
    # The global's result reaches the script only once the launch waits.
    hold_journal_until(hooks, entered)
    result, _cid = run(session, tmp_path, code, hooks)
    assert stop_at_finish == [True]
    assert launched.is_set()
    if ending == "returns":
        assert not result.is_error, result.content.value
    else:
        assert result.is_error and "timed out" in result.content.value
    assert nested_keys(session) == []
    assert runs(tmp_path) == []


# -- decision 4 (c): closing after a held pump commit ---------------------------------------


@needs_runtime
def test_a_divergence_while_the_pump_commit_is_held_closes_after_it(
    session, tmp_path, hooks, monkeypatch
):
    order: list[str] = []
    held = threading.Event()

    def commit(real: Callable[..., Any], change: Any) -> Any:
        what = kind(change)
        if what == "journal" and journal_batch(change) and not held.is_set():
            held.set()
            hooks.soon(hooks.attempt._diverge, "the test diverged")
            wait_for(lambda: hooks.attempt._ended is not None, "the divergence")
            time.sleep(0.2)
            order.append("journal released")
        order.append(f"{what} start")
        try:
            return real(change)
        finally:
            order.append(f"{what} end")

    hooks.commit = commit
    seen: list[str] = []
    monkeypatch.setattr(codemode_journal, "_observe", lambda e, _v: seen.append(e))
    code = 'a = tools.echo({"v": 1})\nb = tools.echo({"v": 2})\ntext(a + b)\n'
    result, _cid = run(session, tmp_path, code, hooks)
    assert result.content.value == codemode_journal.DIVERGED + "the test diverged"
    assert order.index("journal end") < order.index("close start")
    assert order[order.index("close start") :] == ["close start", "close end"]
    # The held commit carried a result; it never reaches the guest, whose
    # run is cancelled only after the closing commit (review round 1).
    assert "journal" in seen and "delivered" not in seen


# -- decision 4: an unexpected error ---------------------------------------------------------


def fail_while_hold_runs(hooks: Hooks, error: BaseException) -> None:
    """``_fail(error)`` once the hold runs; the global's result waits for it."""
    hooks.on_hold = lambda _context: hooks.soon(hooks.attempt._fail, error)
    hold_journal_until(hooks, hooks.hold_started)


def end_nested_in_the_outcomes_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> list[Any]:
    seen: list[Any] = []
    real = tool_nested.end_nested

    async def end_nested(tx: Any, caller: Any, **kwargs: Any) -> bool:
        run = await tx.doc(RUN_DOC)
        seen.append(run.snapshot().thaw().get("result"))
        return await real(tx, caller, **kwargs)

    monkeypatch.setattr(tool_nested, "end_nested", end_nested)
    return seen


@needs_runtime
def test_an_unexpected_error_is_stored_with_the_holds_end_in_one_commit(
    session, tmp_path, hooks, monkeypatch
):
    fail_while_hold_runs(hooks, Boom(PRIVATE))
    seen = end_nested_in_the_outcomes_commit(monkeypatch)
    result, _cid = run(session, tmp_path, SUBMITS_HOLD, hooks)
    assert result.is_error
    assert result.content.value == FAILED
    # The outcome and the children's end in one commit, the text fixed.
    ((stored,),) = [seen]
    assert stored == {
        "output": [{"type": "text", "text": FAILED}],
        "isError": True,
        # The held call is listed, cancelled (DE37b).
        "details": {
            "calls": [{**stored["details"]["calls"][0], "status": "cancelled"}]
        },
    }
    assert stored["details"]["calls"][0]["name"] == "hold"
    (hold,) = nested_rows(session).values()
    assert ended_aborted(hold)
    stored = json.dumps(codemode_result(session, _cid).content.value)
    assert "private-marker" not in stored and "\\ud800" not in stored


@needs_runtime
def test_a_closing_callback_whose_work_raises_timeout_error_fails_the_session(
    tmp_path, hooks, monkeypatch
):
    """The polling wait passes the work's own ``TimeoutError`` at once: the
    session fails, not a cancellation after the signal."""
    session = Session(MemoryStorage())
    try:

        async def end_nested(_tx: Any, _caller: Any, **_kwargs: Any) -> bool:
            raise TimeoutError("the closing callback timed out")

        monkeypatch.setattr(tool_nested, "end_nested", end_nested)
        host = closing_host(session, tmp_path, 'text("x")', hooks)
        cid = host.create()
        began = time.monotonic()
        with pytest.raises(BaseException) as raised:
            host.submit(cid)
        assert time.monotonic() - began < WAIT
        assert session._owner._failure is not None, raised.value
        assert isinstance(session._owner._failure, TimeoutError)
    finally:
        session.close(timeout=10)


# -- decision 4 (e): the tool port's claim ------------------------------------------------------


def test_a_claim_after_the_signal_fails_and_one_before_it_is_cancelled():
    signal_ = TaskSignal()
    early = threading.Event()
    assert signal_.claim(early)
    assert not early.is_set()
    signal_._signal()
    assert early.is_set() and signal_.cancelled
    late = threading.Event()
    assert not signal_.claim(late)
    assert not late.is_set()


@needs_runtime
@pytest.mark.parametrize("where", ["transport", "enter"])
def test_a_child_held_before_the_port_until_the_close_never_invokes_its_tool(
    session, tmp_path, hooks, monkeypatch, where
):
    """A child held in ``_transport`` (before its environment is built), or
    on its worker before it claims the port, until the closing commit that
    ends it is published: its tool never runs."""
    released = threading.Event()
    reached = threading.Event()

    def close_when_reached() -> None:
        assert reached.wait(WAIT), "the child never reached the hold point"
        hooks.soon(hooks.attempt._fail, Boom())

    if where == "transport":

        async def transport(request_call: Any) -> None:
            if request_call.tool_name != "hold":
                return
            reached.set()
            while not released.is_set():
                await asyncio.sleep(0.005)

        monkeypatch.setattr(tool_execution, "_transport_seam", transport)
    else:

        def port(stage: str, request: Any, _context: Any) -> None:
            if stage == "enter" and request.tool_name == "hold":
                reached.set()
                assert released.wait(WAIT)

        monkeypatch.setattr(tool_execution, "_port_seam", port)

    def commit(real: Callable[..., Any], change: Any) -> Any:
        try:
            return real(change)
        finally:
            if kind(change) == "close":
                released.set()

    hooks.commit = commit
    threading.Thread(target=close_when_reached, daemon=True).start()
    result, _cid = run(session, tmp_path, "text(tools.hold({}))", hooks)
    assert result.content.value == FAILED
    (hold,) = nested_rows(session).values()
    assert ended_aborted(hold)
    assert hold_runs(tmp_path) == []


@dataclass
class ClaimSeam:
    """The port seam of the claim test: holds the hold's worker before its
    claim (``refused``) or right after it (``claimed``) until the closing
    commit is published."""

    root: Path
    hooks: Hooks
    claim: str
    claimed: threading.Event
    published: threading.Event
    contexts: list[Any]

    def __call__(self, stage: str, request: Any, context: Any) -> None:
        if request.tool_name != "hold":
            return
        self.contexts.append(context)
        if stage == "enter" and self.claim == "refused":
            # Claim only after the end was published.
            self.hooks.soon(self.hooks.attempt._fail, Boom())
            assert self.published.wait(WAIT)
        elif stage == "claimed" and self.claim == "claimed":
            self.claimed.set()
            assert self.published.wait(WAIT)
        if stage in ("claimed", "refused"):
            log(self.root, stage)


@needs_runtime
@pytest.mark.parametrize("claim", ["refused", "claimed"])
def test_the_claim_and_the_closing_publication_are_ordered(
    session, tmp_path, hooks, monkeypatch, claim
):
    """A worker held right after its claim: a failed claim never enters the
    port; after a successful one the port's ``cancel_event`` is set by the
    time the closing commit's publication returns, before it resumes."""
    claimed = threading.Event()
    published = threading.Event()
    at_publication: list[bool] = []
    contexts: list[Any] = []
    port = ClaimSeam(tmp_path, hooks, claim, claimed, published, contexts)

    def on_claimed() -> None:
        assert claimed.wait(WAIT)
        hooks.soon(hooks.attempt._fail, Boom())

    def commit(real: Callable[..., Any], change: Any) -> Any:
        try:
            return real(change)
        finally:
            if kind(change) == "close":
                if contexts:
                    at_publication.append(contexts[-1].cancel_event.is_set())
                published.set()

    hooks.commit = commit
    monkeypatch.setattr(tool_execution, "_port_seam", port)
    if claim == "claimed":
        threading.Thread(target=on_claimed, daemon=True).start()
    result, _cid = run(session, tmp_path, "text(tools.hold({}))", hooks)
    assert result.content.value == FAILED
    (hold,) = nested_rows(session).values()
    assert ended_aborted(hold)
    if claim == "refused":
        assert hold_runs(tmp_path) == ["refused"]
    else:
        assert at_publication[-1] is True
        wait_for(lambda: len(hold_runs(tmp_path)) == 3, "the hold's end")
        assert hold_runs(tmp_path) == [
            "claimed",
            "start hold",
            "end hold cancelled=True",
        ]


# -- reattachment errors (in-process rerun) ------------------------------------------------------

SEQUENTIAL = """\
a = tools.echo({"v": 1})
b = tools.echo({"v": 2})
text(f"{a} {b}")
"""


def failing_reattachment(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, before: Callable[[], None]
) -> None:
    real_call = DurableNestedCalls._call

    async def call(self: Any, name: str, arguments: Any, key: str, *args: Any) -> Any:
        reattach = args[0] if args else False
        if reattach:
            before()
            raise error
        return await real_call(self, name, arguments, key, *args)

    monkeypatch.setattr(DurableNestedCalls, "_call", call)


@pytest.fixture(name="rig")
def rig_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    isolated(monkeypatch, tmp_path)
    rig = Rig(backend, tmp_path, monkeypatch)
    yield rig
    for session in rig.sessions:
        session.close(timeout=10)


@needs_runtime
@pytest.mark.parametrize("error", ["private", "timeout"])
def test_an_unexpected_reattachment_error_is_the_stored_error_result(
    rig, tmp_path, monkeypatch, error
):
    raised = Boom(PRIVATE) if error == "private" else TimeoutError(PRIVATE)
    failing_reattachment(monkeypatch, raised, lambda: None)
    port = Attempts(tmp_path, entries_after(2))
    began = time.monotonic()
    result = rig.run(SEQUENTIAL, port)
    assert time.monotonic() - began < WAIT
    assert result.is_error
    assert result.content.value == FAILED
    (stored,) = port.of("rerun", "result")
    assert stored == {"output": [{"type": "text", "text": FAILED}], "isError": True}


@needs_runtime
def test_a_reattachment_error_while_the_host_closes_stores_nothing(
    rig, tmp_path, monkeypatch
):
    """The same error while the tool call's cancel event has fired stores
    nothing; the next attempt replays to the uninterrupted output."""
    middle: list[dict[str, Any]] = []
    port = Attempts(
        tmp_path, entries_after(2), third=lambda api: middle.append(stored_docs(api))
    )
    armed = [True]

    def before() -> None:
        assert port.current is not None
        port.current._setup.cancel.set()
        armed[0] = False

    real_call = DurableNestedCalls._call

    async def call(self: Any, name: str, arguments: Any, key: str, *args: Any) -> Any:
        if args and args[0] and armed[0]:
            before()
            raise Boom(PRIVATE)
        return await real_call(self, name, arguments, key, *args)

    monkeypatch.setattr(DurableNestedCalls, "_call", call)
    result = rig.run(SEQUENTIAL, port)
    assert isinstance(port.interrupted, Boom)
    assert "result" not in middle[0]["run"]
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2"
    assert runs(tmp_path) == ["1", "2"]


@needs_runtime
def test_a_count_commit_that_raises_after_the_rerun_ended_is_the_stored_error_result(
    rig, tmp_path, monkeypatch
):
    """The counts a replay acknowledged are recorded after its run ended;
    that commit's failure is decided as an unexpected error (review
    round 1), not raised past the closing commit."""

    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        for entry in journal["entries"]:
            entry.pop("issuedAfter", None)

    port = Attempts(tmp_path, entries_after(3), edit(change))
    port.rerun_hook = hold_until_the_run_ended(port)
    real = CodemodeCall._record_counts
    raised: list[str] = []

    async def record_counts(self: CodemodeCall) -> None:
        if port.phase == "rerun" and sys._getframe(1).f_code.co_name == (
            "_rerun_ended"
        ):
            raised.append("counts")
            raise Boom(PRIVATE)
        await real(self)

    monkeypatch.setattr(CodemodeCall, "_record_counts", record_counts)
    result = rig.run(SUBMITTED, port)
    assert raised == ["counts"]
    assert result.is_error
    assert result.content.value == FAILED
    (stored,) = port.of("rerun", "result")
    assert stored == {"output": [{"type": "text", "text": FAILED}], "isError": True}


def bounded(fn: Callable[[], Any]) -> Any:
    """``fn()`` on a thread of its own, failing the test after ``WAIT``."""
    done: list[Any] = []

    def body() -> None:
        try:
            done.append(("ok", fn()))
        except BaseException as error:  # noqa: BLE001 - reported below
            done.append(("raised", error))

    worker = threading.Thread(target=body, daemon=True)
    worker.start()
    worker.join(WAIT)
    assert done, "the codemode call never settled"
    ((how, value),) = done
    if how == "raised":
        raise value
    return value


@needs_runtime
def test_a_launch_whose_thread_never_starts_is_not_waited_for(
    session, tmp_path, hooks, monkeypatch
):
    """The admission a launch registered resolves when its worker thread
    cannot start, so the closing commit of the fixed text does not wait for
    it (review round 1)."""
    fail_next = [False]

    class Thread(threading.Thread):
        def start(self) -> None:
            if fail_next[0]:
                fail_next[0] = False
                raise RuntimeError("can't start new thread")
            super().start()

    shim = SimpleNamespace(**{**vars(threading), "Thread": Thread})
    monkeypatch.setattr(codemode_journal, "threading", shim)
    real = codemode_journal._in_thread

    async def in_thread(fn: Any, /, *args: Any, **kwargs: Any) -> Any:
        if "admitted" in kwargs:
            fail_next[0] = True
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(codemode_journal, "_in_thread", in_thread)
    code = 'text(tools.echo({"v": 1}))\n'
    result, _cid = bounded(lambda: run(session, tmp_path, code, hooks))
    assert result.is_error
    assert result.content.value == FAILED
    assert runs(tmp_path) == []
    assert nested_rows(session) == {}


def test_an_ended_run_an_earlier_mark_fenced_is_signalled_at_once():
    """A terminal publication signals a run an earlier mark already fenced
    (that one only queued its signal for the phase host; review round 1)."""
    signal_ = TaskSignal()
    invocation = SimpleNamespace(
        execution=SimpleNamespace(mode="run"),
        task_id=7,
        mark_published=True,
        context=SimpleNamespace(signal=signal_),
    )
    scheduler: Any = SimpleNamespace(
        _invocation=None, _owned_invocations={7: invocation}
    )
    assert run_slots.fence(scheduler, set(), {7}) == ()
    assert signal_.cancelled
    fresh = TaskSignal()
    other = SimpleNamespace(
        execution=SimpleNamespace(mode="run"),
        task_id=8,
        mark_published=False,
        context=SimpleNamespace(signal=fresh),
    )
    scheduler._owned_invocations = {8: other}
    assert run_slots.fence(scheduler, {8}, ()) == (other,)
    assert other.mark_published and not fresh.cancelled


# -- process death --------------------------------------------------------------------------

CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
root, cut, code = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
import test_durable_codemode_closing as t
from pipy_harness.native.durable import tool_nested, sqlite
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

hooks = t.Hooks()
t.install(hooks)
t.fail_while_hold_runs(hooks, t.Boom(t.PRIVATE))
real = tool_nested.end_nested
closing = []

async def end_nested(tx, caller, **kwargs):
    if cut == "closing":
        die()
    if cut == "raises":
        raise RuntimeError("the closing callback failed")
    closing.append(True)
    return await real(tx, caller, **kwargs)

tool_nested.end_nested = end_nested
from pipy_harness.native.durable import scheduler as sched
real_authority = sched.tool_authority

async def authority(*args, **kwargs):
    # Runs after the change callback returned: the commit's assembly.
    if cut == "assembly" and closing:
        closing.clear()
        raise RuntimeError("the closing commit's assembly failed")
    return await real_authority(*args, **kwargs)

sched.tool_authority = authority
real_after = sqlite._after_commit

def after_commit(connection):
    if cut == "ack" and closing:
        closing.clear()
        raise OSError("the acknowledgement was lost")
    return real_after(connection)

sqlite._after_commit = after_commit
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
host = t.closing_host(session, root, code, hooks)
cid = host.create()
try:
    host.submit(cid)
except BaseException:
    pass
if cut in ("ack", "raises", "assembly"):
    session.close(timeout=10)
    print("FAILED" if session._owner._failure is not None else "OPEN")
    sys.stdout.flush()
    os._exit(0)
raise AssertionError("the cut was not reached")
"""


def run_child(tmp_path: Path, cut: str, code: str) -> str:
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), str(tmp_path), cut, code],
        timeout=120,
        env={**os.environ},
        capture_output=True,
        text=True,
        check=False,
    )
    if cut == "closing":
        assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    else:
        assert child.returncode == 0, child.stderr[-4000:]
    return child.stdout


def stored_state(path: Path) -> tuple[Any, dict[str, dict[str, Any]], int]:
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (task,) = [
            row for row in tool_rows(session) if row["input"].get("kind") != "nested"
        ]
        run = session.snapshot(RUN_DOC, task_id=task["id"])
        return (
            None if run is None else run.value.thaw(),
            nested_rows(session),
            task["id"],
        )
    finally:
        session.close(timeout=10)


def resume(tmp_path: Path, code: str, restart_limit: int | None = None) -> Any:
    hooks = Hooks()
    restore = install(hooks)
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        host = closing_host(session, tmp_path, code, hooks)
        host.restart_limit = restart_limit
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 60))
        tree: dict[str, Any] = record.to_tree()
        cid: int = tree["conversationId"]
        return codemode_result(session, cid), nested_rows(session), hooks
    finally:
        session.close(timeout=10)
        restore()


@needs_runtime
def test_a_sigkill_before_the_closing_commit_leaves_neither_and_the_reopen_replays(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, "closing", SUBMITS_HOLD)
    run, rows, _task = stored_state(tmp_path / "session.sqlite")
    assert "result" not in run
    (hold,) = rows.values()
    assert hold["state"]["status"] != "terminal"
    result, rows, _hooks = resume(tmp_path, SUBMITS_HOLD)
    assert not result.is_error, result.content.value
    assert output_of(result) == "done"
    (hold,) = rows.values()
    assert ended_aborted(hold)
    assert hold_runs(tmp_path)[0] == "start hold"
    assert hold_runs(tmp_path).count("start hold") == 1


@needs_runtime
@pytest.mark.parametrize("limit", [None, 1])
def test_a_closing_commit_that_lands_before_its_lost_acknowledgement_is_kept(
    tmp_path, monkeypatch, limit
):
    """The outcome and the children's end both landed: the reopen returns
    the stored result; with the restart budget used up the reopen ends the
    call with the restart-limit error instead."""
    isolated(monkeypatch, tmp_path)
    assert run_child(tmp_path, "ack", SUBMITS_HOLD).strip() == "FAILED"
    run, rows, _task = stored_state(tmp_path / "session.sqlite")
    assert run["result"]["output"][0]["text"] == FAILED
    (hold,) = rows.values()
    assert ended_aborted(hold)
    monkeypatch.setattr(codemode_journal, "start_script", _no_worker)
    result, _rows, hooks = resume(tmp_path, SUBMITS_HOLD, restart_limit=limit)
    assert result.is_error
    if limit is None:
        assert result.content.value == FAILED
    else:
        assert result.content.value != FAILED
        assert hooks.attempts == []


@needs_runtime
@pytest.mark.parametrize("cut", ["raises", "assembly"])
def test_a_closing_commit_that_raises_fails_the_session_and_the_reopen_replays(
    tmp_path, monkeypatch, cut
):
    """A closing callback that raises (in ``end_nested``), and a closing
    commit whose assembly fails after the callback returned: the session
    fails, nothing is stored and the reopen replays."""
    isolated(monkeypatch, tmp_path)
    assert run_child(tmp_path, cut, SUBMITS_HOLD).strip() == "FAILED"
    run, rows, _task = stored_state(tmp_path / "session.sqlite")
    assert "result" not in run
    result, rows, _hooks = resume(tmp_path, SUBMITS_HOLD)
    assert not result.is_error, result.content.value
    assert output_of(result) == "done"
    assert all(ended_aborted(row) for row in rows.values())


def _no_worker(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("a stored result started a worker")


# -- a cancellation or a healthy close while the closing commit waits ----------------------------


def before_close(hooks: Hooks, then: Callable[[], None]) -> list[str]:
    """``then()`` before the closing commit reaches the line; the journal's
    results wait for the hold as in ``fail_while_hold_runs``. Returns the
    names of the errors the closing commit raised."""
    held = hooks.commit
    assert held is not None
    raised: list[str] = []

    def commit(real: Callable[..., Any], change: Any) -> Any:
        if kind(change) != "close":
            return held(real, change)
        then()
        try:
            return held(real, change)
        except BaseException as error:
            raised.append(type(error).__name__)
            raise

    hooks.commit = commit
    return raised


def start_generation(host: Host, cid: int) -> int:
    """``Host.submit`` without waiting for the generation."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.generation import message_entry

    snapshot = host.seed

    def change(tx: Any) -> int:
        tx.append_entry(cid, message_entry(AgentUserMessage(ProductContent("go"))))
        return tx.create_task(
            host.generation,
            encode_canonical(snapshot),
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )

    task: int = host.session.commit(change)
    host.open()
    return task


@needs_runtime
def test_an_abort_that_wins_while_the_closing_commit_waits(session, tmp_path, hooks):
    """The call's abort mark is published before the closing commit reaches
    the line: the attempt stores nothing, the session stays open, and the
    abort's own path ends the call's child, as for any marked caller
    (DE25d's ``test_a_caller_marked_during_a_nested_call_...``)."""
    fail_while_hold_runs(hooks, Boom())
    host = closing_host(session, tmp_path, SUBMITS_HOLD, hooks)
    cid = host.create()

    def abort() -> None:
        (caller,) = [
            r for r in tool_rows(session) if r["input"].get("kind") != "nested"
        ]
        session.commit(lambda tx: tx.set_task({**caller, "abortRequested": True}))
        assert hooks.attempt._setup.cancel.wait(WAIT), "the abort never arrived"

    raised = before_close(hooks, abort)
    start_generation(host, cid)

    def settled() -> bool:
        rows = tool_rows(session)
        return (
            len(rows) == 2
            and all(r["state"]["status"] != "running" for r in rows)
            and all(ended_aborted(r) for r in nested_rows(session).values())
        )

    wait_for(settled, "the abort's settlement")
    assert raised in (["ToolApiCancelled"], ["InvocationEnded"])
    assert session._owner._failure is None
    (task,) = [r for r in tool_rows(session) if r["input"].get("kind") != "nested"]
    assert task["abortRequested"] is True
    run = session.snapshot(RUN_DOC, task_id=task["id"])
    assert run is None or "result" not in run.value.thaw()
    wait_for(lambda: len(hold_runs(tmp_path)) == 2, "the hold's end")
    session.commit(lambda tx: tx.create_conversation({"kind": "ownerless"}))


def tool_results_of(session: Session, cid: int) -> list[Any]:
    from test_durable_tool_search import tool_results

    return list(tool_results(entries(session, cid)))


@needs_runtime
def test_a_healthy_close_while_the_closing_commit_waits_replays_on_reopen(
    tmp_path, monkeypatch
):
    """The close seals the line before the tool's cancel event fires: the
    close stays healthy, nothing is stored, and the reopen replays."""
    isolated(monkeypatch, tmp_path)
    hooks = Hooks()
    restore = install(hooks)
    try:
        fail_while_hold_runs(hooks, Boom())
        session = Session(
            open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
        )
        closer: list[threading.Thread] = []

        def close() -> None:
            thread = threading.Thread(
                target=lambda: session.close(timeout=WAIT), daemon=True
            )
            closer.append(thread)
            thread.start()
            wait_for(lambda: session._owner._line_sealed, "the sealed line")

        raised = before_close(hooks, close)
        host = closing_host(session, tmp_path, SUBMITS_HOLD, hooks)
        cid = host.create()
        try:
            host.submit(cid)
        except BaseException:  # noqa: BLE001 - the close ends the wait
            pass
        closer[0].join(WAIT)
        assert not closer[0].is_alive()
        assert raised in (["SessionClosedError"], ["ToolApiCancelled"])
        assert session._owner._failure is None
    finally:
        restore()
    run, rows, _task = stored_state(tmp_path / "session.sqlite")
    assert "result" not in run
    result, rows, _hooks = resume(tmp_path, SUBMITS_HOLD)
    assert not result.is_error, result.content.value
    assert output_of(result) == "done"
    assert all(ended_aborted(row) for row in rows.values())
