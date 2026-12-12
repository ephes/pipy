"""DE42 follow-up: Escape in the durable TUI aborts through the product.

Pi coding agent 1.5.0 (``f9a26365``,
``modes/interactive/interactive-mode.ts``): Escape while the session
streams (a provider request or a tool round of the run) restores the queued
messages and calls ``session.abort()``; Escape during a compaction calls
``abortCompaction()`` and a cancelled manual compaction shows the error
``Compaction cancelled``. The durable TUI calls the product's ``abort()``
(DE43c4) instead of showing its old notice; the run's end is painted from
the committed facts (``Operation aborted``), a refusal as the TUI shows
other control refusals.

Unit cases drive ``DurableTerminalSession._wait`` with a scripted terminal
and a stub product on a real loop owner; the PTY cases run ``pipy durable
tui`` with a private HOME, config, theme, session root and SQLite store
(the ``test_tui_process`` harness): Escape while the provider request
runs (the request's cancel token is cancelled), while a tool runs (the
tool's cancel event is set) and while ``/compact`` summarizes.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import sys
import threading
import time

import pytest
from test_initial_submission_identity import stores  # noqa: F401
from test_tui_transcript import Terminal

from pipy_harness import durable_tui
from pipy_harness.native.tui import TURN_ABORTED, TURN_SETTLED
from pipy_harness.sdk import DurableProductError

# -- the session's wait ------------------------------------------------------


class _Ui:
    """The active-turn watcher, scripted: ``esc`` presses Escape, ``wait``
    waits until the watcher is woken or a row was drawn, a callable is
    called (and presses Escape when it returns ``esc``), ``run`` releases
    the run and waits for its end."""

    def __init__(self, script, terminal, release):
        self.script = list(script)
        self.terminal = terminal
        self.release = release

    def wait_for_active_turn_interrupt(self, done, abort):
        action = self.script.pop(0) if self.script else "run"
        if callable(action):
            # A step that returns ``esc`` reads Escape after it ran.
            if action() == "esc":
                abort.set()
                return TURN_ABORTED
            return TURN_SETTLED
        if action == "esc":
            abort.set()
            return TURN_ABORTED
        if action == "wait":
            deadline = time.monotonic() + 10
            while not done.is_set() and not self.terminal.rows():
                assert time.monotonic() < deadline
                time.sleep(0.01)
            return TURN_SETTLED
        self.release.set()
        assert done.wait(10)
        return TURN_SETTLED


class _Product:
    """``abort()`` answers in order from ``outcomes`` (an error raises)."""

    def __init__(self, *outcomes, hold=None):
        self.outcomes = list(outcomes)
        self.aborts = 0
        self.aborted = threading.Event()
        self.hold = hold

    async def abort(self):
        self.aborts += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if isinstance(outcome, Exception):
            raise outcome
        self.aborted.set()
        if self.hold is not None:
            # As the product's abort: it returns once the run ended.
            assert await asyncio.to_thread(self.hold.wait, 10)


@pytest.fixture
def worker():
    from pipy_harness.durable_sync_api import _LoopOwner

    owner = _LoopOwner(name="test-durable-tui-abort")
    try:
        yield owner
    finally:
        owner.stop()


def session_on(tmp_path, worker, product, script, release):
    terminal = Terminal(tmp_path)
    session = object.__new__(durable_tui.DurableTerminalSession)
    session._transcript = terminal.transcript
    session._worker = worker
    session._product = product
    session.read_only = False
    session._read_only_reason = durable_tui.VIEW_STOPPED
    session._live = ()
    session._withdrawn = []
    session._admission = asyncio.Lock()
    session._aborting = False
    session._ui = _Ui(script, terminal, release)
    return session, terminal


def test_escape_aborts_the_running_run_through_the_product(tmp_path, worker):
    release = threading.Event()
    product = _Product()

    async def run():
        # The run ends when the abort reached it.
        assert await asyncio.to_thread(product.aborted.wait, 10)
        return "aborted run"

    session, terminal = session_on(tmp_path, worker, product, ["esc"], release)
    assert session._wait(worker.schedule(run)) == "aborted run"
    assert product.aborts == 1
    # The outcome is the run's committed end, painted by the feed: no
    # notice of the TUI's own.
    assert terminal.rows() == []


def test_escape_again_while_the_abort_waits_starts_no_second_abort(tmp_path, worker):
    release, ended = threading.Event(), threading.Event()
    product = _Product(hold=ended)

    async def run():
        assert await asyncio.to_thread(release.wait, 10)
        ended.set()
        return "aborted run"

    session, terminal = session_on(
        tmp_path, worker, product, ["esc", "esc", "esc"], release
    )
    assert session._wait(worker.schedule(run)) == "aborted run"
    assert product.aborts == 1
    assert terminal.rows() == []


class _Recording:
    """The loop owner, recording what the session schedules (its aborts)."""

    def __init__(self, owner):
        self.owner = owner
        self.scheduled: list[concurrent.futures.Future] = []

    def schedule(self, body):
        future = self.owner.schedule(body)
        self.scheduled.append(future)
        return future


@pytest.mark.parametrize("same_read", [False, True], ids=["after", "same-read"])
def test_escape_before_the_run_started_keeps_escape_armed(tmp_path, worker, same_read):
    """An Escape while the prompt is still being admitted (the view
    settles before ``submit``) finds no live work: the product's abort
    returns having marked nothing. The run then starts, and the next Escape
    must still reach it: read after the watcher woke for the returned
    abort, or read by the same watch the abort's return interrupted."""
    release, gate = threading.Event(), threading.Event()
    # The first abort stays pending until the second watch began, so that
    # watch is the one its return ends.
    product = _Product(hold=gate)
    recording = _Recording(worker)

    async def run():
        # Admission after the first, empty abort; the run ends when a second
        # abort reaches it (or completes unaborted after the deadline).
        deadline = time.monotonic() + 10
        while product.aborts < 2 and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        return "aborted run" if product.aborts >= 2 else "completed run"

    def first_abort_returned():
        (first,) = recording.scheduled
        assert not first.done()
        gate.set()
        done, _ = concurrent.futures.wait((first,), timeout=10)
        assert done
        return "esc" if same_read else None

    session, terminal = session_on(
        tmp_path,
        worker,
        product,
        ["esc", first_abort_returned] + ([] if same_read else ["esc"]),
        release,
    )
    session._worker = recording
    assert session._wait(worker.schedule(run)) == "aborted run"
    assert product.aborts == 2
    assert terminal.rows() == []


def test_a_refused_abort_is_shown_and_escape_tries_again(tmp_path, worker):
    release = threading.Event()
    product = _Product(DurableProductError("incompatible"), None)

    async def run():
        assert await asyncio.to_thread(release.wait, 10)
        return "run"

    session, terminal = session_on(
        tmp_path, worker, product, ["esc", "wait", "esc"], release
    )
    assert session._wait(worker.schedule(run)) == "run"
    assert product.aborts == 2
    # As the TUI shows other refused controls (``/compact``, a busy fork).
    assert terminal.rows() == [
        ("error", "Error: durable session refused (incompatible)")
    ]
    assert not session.read_only


def test_an_abort_refused_after_the_run_ended_is_still_shown(tmp_path, worker):
    release = threading.Event()
    product = _Product(DurableProductError("closed"))
    entered = threading.Event()

    async def abort():
        product.aborts += 1
        # The run ends while the abort is on its way.
        release.set()
        assert await asyncio.to_thread(entered.wait, 10)
        raise DurableProductError("closed")

    product.abort = abort  # type: ignore[method-assign]

    async def run():
        assert await asyncio.to_thread(release.wait, 10)
        entered.set()
        return "run"

    session, terminal = session_on(tmp_path, worker, product, ["esc"], release)
    assert session._wait(worker.schedule(run)) == "run"
    assert product.aborts == 1
    assert terminal.rows() == [("error", "Error: durable session refused (closed)")]


def test_a_cancelled_compaction_shows_pi_s_error():
    from pipy_harness.native.durable.product_compaction import DurableCompaction

    result = DurableCompaction(task_id=3, status="aborted")
    assert durable_tui.compaction_notice(result) == ("Compaction cancelled", True)


# -- the feed (Memory and SQLite) --------------------------------------------


def test_an_aborted_run_shows_operation_aborted_once_live_and_reopened(
    tmp_path,
    stores,  # noqa: F811
):
    """A run aborted while its provider request runs commits no answer: the
    sink draws its end as Pi does (``Operation aborted``), once, live and
    in a reopened view, between the prompt and the next one."""
    from test_inbox_boundaries import Script
    from test_product_abort import marked
    from test_product_session import profile
    from test_tui_transcript import settled

    from pipy_harness import durable_product_api as api
    from pipy_harness.native.ui.durable_transcript import attach_transcript

    path = tmp_path / "session.sqlite"
    expected = [
        ("user", "first"),
        ("error", "Operation aborted"),
        ("user", "again"),
        ("assistant", "done"),
    ]

    async def exercise():
        live = Terminal(tmp_path)
        wire = Script()
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            feed = attach_transcript(
                await product.observe_completed(), live.sink, live.transcript
            )
            first = await product.submit("first")
            wire.gate.clear()
            running = asyncio.create_task(product.resume())
            try:
                assert await asyncio.to_thread(wire.reached.wait, 5)
                aborting = asyncio.create_task(product.abort())
                await marked(product)
            finally:
                wire.gate.set()
            await aborting
            assert (await running).inspection.outcome == "aborted"
            await settled(feed, first.generation_task_id)
            again = await product.submit("again")
            assert (await product.resume()).inspection.outcome == "completed"
            await settled(feed, again.generation_task_id)
            feed.stop()
        assert live.rows() == expected

        reopened = Terminal(tmp_path)
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, Script()), tools={}
        ) as product:
            feed = attach_transcript(
                await product.observe_completed(),
                reopened.sink,
                reopened.transcript,
            )
            feed.stop()
        assert reopened.rows() == expected

    asyncio.run(asyncio.wait_for(exercise(), 60))


# -- PTY ---------------------------------------------------------------------

pty_only = pytest.mark.skipif(
    sys.platform.startswith("win") or not hasattr(os, "fork"),
    reason="POSIX PTY acceptance",
)

# Answers "answer-for <last word>"; the request numbered $PIPY_TEST_HOLD
# (1-based) waits for its cancel token instead and reports both ends.
HELD = r"""
sys.path.insert(0, sys.argv[2])
import copy, sqlite3
from pathlib import Path
from generation_support import SPEC, JsonResponse, Wire
from pipy_harness.native.cancellation import ProviderCancelledError
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.sdk import DurableProviderProfile
root = Path(sys.argv[1])
class Held(Wire):
    requests = 0
    def post_json(self, url, **kwargs):
        Held.requests += 1
        users = [m for m in kwargs["body"]["messages"] if m["role"] == "user"]
        text = users[-1]["content"] if users else ""
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        if str(Held.requests) == os.environ.get("PIPY_TEST_HOLD"):
            token = kwargs.get("cancel_token")
            say("holding", request=Held.requests, token=token is not None)
            assert token is not None and token.event.wait(60)
            say("cancelled", request=Held.requests)
            raise ProviderCancelledError("cancelled")
        self.tool_calls = (
            ("slow",) if "tool" in text.split()
            and not any(m["role"] == "tool" for m in kwargs["body"]["messages"])
            else ()
        )
        response = super().post_json(url, **kwargs)
        body = copy.deepcopy(dict(response.body))
        if not self.tool_calls:
            body["choices"][0]["message"]["content"] = (
                "answer-for " + (text.split() or ["nothing"])[-1]
            )
        return JsonResponse(200, body)
class Slow:
    definition = ToolDefinition("slow", "slow",
        {"type": "object", "properties": {"x": {"type": "integer"}}})
    def invoke(self, request, context):
        say("running", cancel=context.cancel_event is not None)
        assert context.cancel_event is not None and context.cancel_event.wait(60)
        say("tool-cancelled")
        return ToolExecutionResult(request.tool_request_id, "slow-stopped",
            provider_correlation_id=request.provider_correlation_id)
wire = Held(("slow",))
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=wire)
registry = {"slow": ToolRegistration(Slow(), "fixture.slow", "1", "safe")}
# "editor" when the line editor reads its first key (raw mode is on): the
# active-turn watcher sets the same terminal modes, so only this says that
# typed keys reach the editor.
from pipy_harness.native.tui import TerminalUi
_read_line = TerminalUi.read_line
def _reading(self, *args, **kwargs):
    screen = self.components.screen
    def first(*a, **k):
        del screen.read_key_polling_resize
        say("editor")
        return screen.read_key_polling_resize(*a, **k)
    screen.read_key_polling_resize = first
    try:
        return _read_line(self, *args, **kwargs)
    finally:
        screen.__dict__.pop("read_key_polling_resize", None)
TerminalUi.read_line = _reading
if os.environ.get("PIPY_TEST_COMPACT"):
    # Keep almost nothing, so one exchange has something to summarize.
    from pipy_harness.native.durable import product_compaction
    from pipy_harness.native.durable.agent_settings import HarnessSettings
    product_compaction.PRODUCT_COMPACTION = HarnessSettings(compaction={
        "enabled": False, "reserveTokens": 1000, "keepRecentTokens": 1,
        "backgroundTokens": 0})
"""


def _program():
    from test_tui_process import LAUNCH, PRELUDE

    return PRELUDE + HELD + LAUNCH


def _private(root):
    for name in ("home", "config", "state"):
        (root / name).mkdir()


def _outcomes(root):
    """Each task's family and committed outcome, oldest first."""
    from pipy_harness.native.durable.inspection_read import tasks
    from pipy_harness.sdk import open_durable_product_session

    async def read():
        product = await open_durable_product_session(
            root / "product.sqlite", workspace=root
        )
        try:
            rows = await product._read(lambda: tasks(product._session._owner.storage))
        finally:
            await product.close()
        return [
            (
                row["id"],
                row["kind"].rsplit(".", 1)[-1],
                row["state"]["outcome"]["status"],
            )
            for row in sorted(rows, key=lambda row: row["id"])
        ]

    return asyncio.run(asyncio.wait_for(read(), 60))


def _finish(child):
    from test_tui_process import READY, RELEASED, restored, screen_rows

    child.type("\x04")
    assert child.exited() == 0
    tail = child.captured()
    assert tail.rfind(RELEASED) > tail.rfind(READY)
    assert restored(child.final_mode) == restored(child.initial_mode)
    return screen_rows(child)


def _editor(child):
    """Wait until the line editor reads keys again."""
    assert child.event()["event"] == "editor"


def _once(lines, text):
    found = [i for i, line in enumerate(lines) if text in line]
    assert len(found) == 1, (text, lines)
    return found[0]


@pty_only
def test_escape_while_the_provider_request_runs_aborts_the_run(tmp_path):
    from test_tui_process import TuiChild

    _private(tmp_path)
    child = TuiChild(_program(), tmp_path, PIPY_TEST_HOLD="1")
    try:
        assert child.event()["event"] == "launch"
        _editor(child)
        child.type("prompt A\r")
        held = child.event()
        assert (held["event"], held["token"]) == ("holding", True)
        start = len(child.captured())
        child.type("\x1b")
        assert child.event()["event"] == "cancelled"
        _editor(child)
        aborted = child.wait_for(b"Operation aborted", after=start)
        # An idle Escape aborts nothing and shows nothing; the pause keeps
        # the terminal from reading it with the next key as Alt+key.
        child.type("\x1b")
        time.sleep(0.5)
        child.type("prompt B\r")
        child.wait_for(b"answer-for B", after=aborted)
        _editor(child)
        lines = _finish(child)
    finally:
        child.close()
    a = _once(lines, "prompt A")
    stopped = _once(lines, "Operation aborted")
    b, answer = _once(lines, "prompt B"), _once(lines, "answer-for B")
    assert a < stopped < b < answer
    assert not [line for line in lines if "Abort is not available" in line]
    assert not [line for line in lines if "refused" in line]
    generations = [row for row in _outcomes(tmp_path) if row[1] == "generation"]
    assert [outcome for _, _, outcome in generations] == ["aborted", "completed"]


@pty_only
def test_escape_while_a_tool_runs_aborts_its_round(tmp_path):
    from test_tui_process import TuiChild

    _private(tmp_path)
    child = TuiChild(_program(), tmp_path)
    try:
        assert child.event()["event"] == "launch"
        _editor(child)
        child.type("run the tool\r")
        assert child.event() == {
            "event": "running",
            "pid": child.process.pid,
            "cancel": True,
        }
        start = len(child.captured())
        child.type("\x1b")
        assert child.event()["event"] == "tool-cancelled"
        _editor(child)
        aborted = child.wait_for(b"Operation aborted", after=start)
        child.type("prompt B\r")
        child.wait_for(b"answer-for B", after=aborted)
        _editor(child)
        lines = _finish(child)
    finally:
        child.close()
    prompt = _once(lines, "run the tool")
    stopped = _once(lines, "Operation aborted")
    answer = _once(lines, "answer-for B")
    assert prompt < stopped < answer
    rows = _outcomes(tmp_path)
    generations = [outcome for _, family, outcome in rows if family == "generation"]
    assert generations == ["aborted", "completed"]
    # The call ran once; nothing reissued it.
    assert [family for _, family, _ in rows].count("tool") == 1


@pty_only
def test_escape_while_compact_summarizes_cancels_the_compaction(tmp_path):
    from test_tui_process import TuiChild

    _private(tmp_path)
    child = TuiChild(_program(), tmp_path, PIPY_TEST_HOLD="2", PIPY_TEST_COMPACT="1")
    try:
        assert child.event()["event"] == "launch"
        _editor(child)
        child.type("prompt A\r")
        _editor(child)
        answered = child.wait_for(b"answer-for A")
        child.type("/compact\r")
        held = child.event()
        assert (held["event"], held["request"]) == ("holding", 2)
        child.type("\x1b")
        assert child.event()["event"] == "cancelled"
        _editor(child)
        cancelled = child.wait_for(b"Compaction cancelled", after=answered)
        child.type("prompt B\r")
        child.wait_for(b"answer-for B", after=cancelled)
        _editor(child)
        lines = _finish(child)
    finally:
        child.close()
    assert _once(lines, "answer-for A") < _once(lines, "Compaction cancelled")
    assert not [line for line in lines if "Compacted:" in line]
    rows = _outcomes(tmp_path)
    assert [outcome for _, family, outcome in rows if family == "compaction"] == [
        "aborted"
    ]
    assert [outcome for _, family, outcome in rows if family == "generation"] == [
        "completed",
        "completed",
    ]
