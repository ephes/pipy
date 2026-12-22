"""DE44s: busy input and streaming in the ordinary durable terminal.

Plain ``pipy`` under the durable policy (SQLite, and Memory with
``--no-session``) in a real PTY with a private HOME, config, theme, session
root and lock directory (the ``test_tui_process`` harness). The provider is
a streaming fake behind the generation's provider seam: a prompt whose last
word is ``$PIPY_TEST_STREAM`` streams thinking and text, reports
``streaming`` and waits for the test's command; any other prompt answers
``answer-for <last word>`` at once. Each request's user texts are recorded
outside the store.

Compared with the ordinary TUI and Pi's interactive mode
(``interactive-mode.ts`` at ``f9a26365``): while a run streams its partial
answer and thinking are drawn and then replaced by the committed answer;
Enter queues a steer and Alt+Enter a follow-up (both through the
product's busy admission, so they are the store's), shown as
``Steering:``/``Follow-up:`` rows; Alt+Up takes the queued inputs back into
the editor (steering first) and Escape does the same before it aborts. A
SIGKILL while the partial streams keeps the queued steer and the stored
partial once.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import sys
import threading
import time
from contextlib import closing, nullcontext

import pytest
from test_tui_process import PRELUDE, READY, RELEASED, TuiChild, restored, screen_rows

from pipy_harness.native.agent.messages import AgentAssistantMessage
from pipy_harness.native.ui.components.input_editor import EditingAction
from pipy_harness.sdk import DurableProductError, open_durable_product_session

pytestmark = pytest.mark.skipif(
    sys.platform.startswith("win"), reason="POSIX PTY acceptance"
)

ALT_ENTER, ALT_UP, ESCAPE = "\x1b\r", "\x1b[1;3A", "\x1b"

LAUNCH = r"""
import select, sqlite3, threading
from datetime import UTC, datetime
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from generation_support import SPEC, Wire
from pipy_harness import headless_durable
from pipy_harness.native.durable import generation, session_core
from pipy_harness.native.agent.content import TextContent, ThinkingContent
from pipy_harness.native.models import HarnessStatus, ProviderResult
from pipy_harness.sdk import DurableProviderProfile
root = Path(sys.argv[1])
streaming = os.environ.get("PIPY_TEST_STREAM")
armed = threading.Event()
def record(users):
    with sqlite3.connect(root / "effects.sqlite") as db:
        db.execute("CREATE TABLE IF NOT EXISTS providers (users TEXT)")
        db.execute("INSERT INTO providers VALUES (?)", (json.dumps(users),))
class Stream:
    supports_tool_calls = True
    name, model_id = "openai", "gpt-test"
    def complete(self, request, **kwargs):
        users = [m.content.value for m in request.messages
                 if type(m).__name__ == "AgentUserMessage"]
        record(users)
        word = users[-1].split()[-1]
        text = "answer-for " + word
        blocks = ()
        if armed.is_set() and os.environ.get("PIPY_TEST_RETRY"):
            text = "retried-" + word
        elif word == streaming and not armed.is_set():
            kwargs["reasoning_sink"]("thinking-" + word)
            kwargs["stream_sink"]("streamed-" + word)
            say("streaming")
            order = command()
            if order == "store":
                # The next deferred store reports and holds until SIGKILL.
                kwargs["stream_sink"](" more")
                armed.set()
                threading.Event().wait()
            if order == "fail":
                now = datetime.now(UTC)
                return ProviderResult(HarnessStatus.FAILED, self.name,
                    self.model_id, now, now, None, error_type="provider_error",
                    error_message="400 invalid request")
            text = "streamed-" + word + " answered"
            blocks = (ThinkingContent("thinking-" + word), TextContent(text))
            if os.environ.get("PIPY_TEST_RETRY"):
                # A retryable failure after the stream; the retry answers.
                armed.set()
                now = datetime.now(UTC)
                return ProviderResult(HarnessStatus.FAILED, self.name,
                    self.model_id, now, now, None, error_type="provider_error",
                    error_message="503 overloaded",
                    content_blocks=(ThinkingContent("thinking-" + word),
                        TextContent("streamed-" + word)))
        now = datetime.now(UTC)
        return ProviderResult(HarnessStatus.SUCCEEDED, self.name, self.model_id,
            now, now, text, content_blocks=blocks or (TextContent(text),))
generation.reconstruct_provider = lambda *a, **kw: Stream()
_store_holds = session_core.Session._store_holds
def _reported(self):
    _store_holds(self)
    if armed.is_set() and not os.environ.get("PIPY_TEST_RETRY"):
        say("stored")
        threading.Event().wait()
session_core.Session._store_holds = _reported
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=Wire())
headless_durable.headless_profile = lambda *a, **k: profile
from pipy_harness.cli import main as cli_main
say("launch")
argv = json.loads(os.environ["PIPY_TEST_ARGV"])
raise SystemExit(cli_main([*argv, "--cwd", os.environ["PIPY_TEST_WORKSPACE"]]))
"""

PROGRAM = PRELUDE + LAUNCH
BASE = ["--no-tools", "-ne"]


@pytest.fixture
def pty_root(tmp_path):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    workspace = tmp_path / "work"
    workspace.mkdir()
    return tmp_path, workspace


def child(root, workspace, *argv, stream="A", **extra):
    return TuiChild(
        PROGRAM,
        root,
        PIPY_TEST_ARGV=json.dumps([*argv, *BASE]),
        PIPY_TEST_WORKSPACE=str(workspace),
        PIPY_DURABLE_DEFAULT="1",
        PIPY_TEST_STREAM=stream,
        **extra,
    )


def send(proc, command):
    os.write(proc.commands, (command + "\n").encode())


def gone(proc, text, timeout=60):
    """Wait until ``text`` is no longer on the screen."""
    deadline = time.monotonic() + timeout
    while text in proc.screen_text():
        assert time.monotonic() < deadline, proc.screen_text()
        time.sleep(0.05)


def until(proc, check, timeout=60):
    """Wait for a frame ``check`` accepts."""
    deadline = time.monotonic() + timeout
    while not check(proc.screen_text()):
        assert time.monotonic() < deadline, proc.screen_text()
        time.sleep(0.05)


def restored_in_editor(screen, first, second):
    """No queue rows and ``first`` then ``second`` in the editor."""
    if "Steering:" in screen or "Follow-up:" in screen or first not in screen:
        return False
    return second in screen[screen.rindex(first) :]


def requests(root):
    """The user texts of each provider request, in order."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT users FROM providers")]


def once(lines, text):
    found = [i for i, line in enumerate(lines) if text in line]
    assert len(found) == 1, (text, lines)
    return found[0]


def finish(proc):
    proc.type("\x04")
    assert proc.exited() == 0
    tail = proc.captured()
    assert tail.rfind(RELEASED) > tail.rfind(READY)
    assert restored(proc.final_mode) == restored(proc.initial_mode)
    return screen_rows(proc)


def shown(proc, text, *, after=0):
    """``text`` on the screen (the last frame), after the captured offset."""
    proc.wait_for(text.encode(), after=after)
    return proc.screen_text()


@pytest.mark.parametrize("memory", [False, True], ids=["sqlite", "memory"])
def test_the_partial_streams_and_busy_input_queues_on_the_store(pty_root, memory):
    """Thinking and text stream before anything is committed; Enter and
    Alt+Enter queue a steer and a follow-up shown as the ordinary queue;
    the committed answer replaces the streamed text, and the queued inputs
    run at the run's final boundary. Every row is on screen once."""
    root, workspace = pty_root
    flags = ["--no-session"] if memory else []
    proc = child(root, workspace, *flags)
    try:
        assert proc.event()["event"] == "launch"
        ready = proc.ready_after(b"(new store)" if not memory else b"Durable session")
        proc.type("prompt A\r")
        assert proc.event()["event"] == "streaming"
        # Nothing of the answer is committed: the screen shows the stream.
        screen = shown(proc, "streamed-A", after=ready)
        assert "thinking-A" in screen
        mark = len(proc.captured())
        proc.type("steer B\r")
        proc.type("follow C" + ALT_ENTER)
        proc.wait_for(b"Follow-up: follow C", after=mark)
        screen = proc.screen_text()
        assert "Steering: steer B" in screen and "Follow-up: follow C" in screen
        send(proc, "answer")
        proc.ready_after(b"answer-for C", after=mark)
        lines = finish(proc)
    finally:
        proc.close()
    a, answer = once(lines, "prompt A"), once(lines, "streamed-A answered")
    b, c = once(lines, "steer B"), once(lines, "follow C")
    assert a < answer < b < c < once(lines, "answer-for C")
    assert not any("Steering:" in line or "Follow-up:" in line for line in lines)
    assert not any(line.strip() == "streamed-A" for line in lines)
    once(lines, "thinking-A")
    # A, then the steer and the follow-up placed together at the final
    # boundary.
    assert requests(root) == [["prompt A"], ["prompt A", "steer B", "follow C"]]
    if memory:
        assert not list((root / "state").rglob("*.sqlite"))
        return
    # Reopened: every committed row once, nothing runs again.
    proc = child(root, workspace, "-c")
    try:
        assert proc.event()["event"] == "launch"
        proc.ready_after(b"answer-for C")
        again = finish(proc)
    finally:
        proc.close()
    for text in ("prompt A", "streamed-A answered", "steer B", "follow C"):
        once(again, text)
    assert len(requests(root)) == 2


@pytest.mark.parametrize("memory", [False, True], ids=["sqlite", "memory"])
def test_alt_up_and_escape_take_the_queue_back_into_the_editor(pty_root, memory):
    """Alt+Up withdraws the queued inputs into the editor, steering first
    (Pi ``restoreQueuedMessagesToEditor``); sent again they are one prompt.
    Escape restores a queued steer the same way and aborts the run; the
    withdrawn inputs never reach the model."""
    root, workspace = pty_root
    flags = ["--no-session"] if memory else []
    proc = child(root, workspace, *flags, stream="A")
    try:
        assert proc.event()["event"] == "launch"
        ready = proc.ready_after(b"(new store)" if not memory else b"Durable session")
        proc.type("prompt A\r")
        assert proc.event()["event"] == "streaming"
        mark = shown(proc, "streamed-A", after=ready) and len(proc.captured())
        proc.type("follow C" + ALT_ENTER)
        proc.type("steer B\r")
        proc.wait_for(b"Steering: steer B", after=mark)
        mark = len(proc.captured())
        proc.type(ALT_UP)
        # The queue is gone and the editor holds both, steering first (the
        # queue and the editor are painted one after the other).
        until(proc, lambda screen: restored_in_editor(screen, "steer B", "follow C"))
        send(proc, "answer")
        answered = proc.ready_after(b"streamed-A answered", after=mark)
        # Sent again: one prompt, answered by its last word.
        proc.type("\r")
        sent = proc.ready_after(b"answer-for C", after=answered)
        # Escape with a queued steer: restored, then aborted.
        proc.type("prompt A\r")
        assert proc.event()["event"] == "streaming"
        proc.type("steer E\r")
        proc.wait_for(b"Steering: steer E", after=sent)
        mark = len(proc.captured())
        proc.type(ESCAPE)
        # Withdrawn first; the abort then waits for the held request, which
        # gets no cancel token on this seam, so the test releases it.
        gone(proc, "Steering: steer E")
        send(proc, "answer")
        proc.wait_for(b"Operation aborted", after=mark)
        restored_at = proc.ready_after(b"steer E", after=mark)
        assert "Steering:" not in proc.screen_text()
        proc.type("\r")
        proc.ready_after(b"answer-for E", after=restored_at)
        lines = finish(proc)
    finally:
        proc.close()
    assert requests(root) == [
        ["prompt A"],
        ["prompt A", "steer B\n\nfollow C"],
        ["prompt A", "steer B\n\nfollow C", "prompt A"],
        ["prompt A", "steer B\n\nfollow C", "prompt A", "steer E"],
    ]
    once(lines, "answer-for C")
    once(lines, "answer-for E")


def test_a_message_waiting_behind_a_failed_run_is_named_and_taken_back(pty_root):
    """A run fails with a follow-up queued: a session change says that it
    waits, Alt+Up at the idle prompt takes it back into the editor, and
    then the change works. The message never reaches the model."""
    root, workspace = pty_root
    proc = child(root, workspace, stream="A")
    try:
        assert proc.event()["event"] == "launch"
        proc.ready_after(b"(new store)")
        proc.type("prompt A\r")
        assert proc.event()["event"] == "streaming"
        proc.type("follow C" + ALT_ENTER)
        proc.wait_for(b"Follow-up: follow C")
        mark = len(proc.captured())
        send(proc, "fail")
        mark = proc.ready_after(b"400 invalid request", after=mark)
        for command in ("/new", "/clone", "/fork"):
            proc.type(command + "\r")
            mark = proc.ready_after(b"queued message is still waiting", after=mark)
        proc.type(ALT_UP)
        until(proc, lambda screen: "Follow-up:" not in screen)
        assert proc.screen_text().rstrip().count("follow C") == 1
        proc.type("\x7f" * len("follow C"))
        gone(proc, "follow C")
        mark = len(proc.captured())
        proc.type("/new\r")
        mark = proc.ready_after(b"session", after=mark)
        proc.type("prompt D\r")
        proc.ready_after(b"answer-for D", after=mark)
        finish(proc)
    finally:
        proc.close()
    assert requests(root) == [["prompt A"], ["prompt D"]]


def test_sigkill_while_streaming_keeps_the_queued_steer_and_the_partial_once(
    pty_root,
):
    """SIGKILL after a steer was queued and the streamed partial stored:
    ``-c`` converts the stored partial into one aborted answer, asks again,
    places the steer at the boundary and paints every row once; a second
    reopen runs nothing."""
    root, workspace = pty_root
    proc = child(root, workspace)
    try:
        assert proc.event()["event"] == "launch"
        ready = proc.ready_after(b"(new store)")
        proc.type("prompt A\r")
        assert proc.event()["event"] == "streaming"
        mark = shown(proc, "streamed-A", after=ready) and len(proc.captured())
        proc.type("steer B\r")
        proc.wait_for(b"Steering: steer B", after=mark)
        send(proc, "store")
        assert proc.event()["event"] == "stored"
        os.kill(proc.process.pid, signal.SIGKILL)
        assert proc.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        proc.close()
    assert requests(root) == [["prompt A"]]

    proc = child(root, workspace, "-c", stream="none")
    try:
        assert proc.event()["event"] == "launch"
        proc.ready_after(b"answer-for B")
        lines = finish(proc)
    finally:
        proc.close()
    # The stored partial once (an aborted answer), A's answer, then the
    # steer and its answer.
    a = once(lines, "prompt A")
    # The stored partial: what the deadline store held when it was cut.
    partial = once(lines, "streamed-A")
    assert a < partial < once(lines, "answer-for A")
    assert once(lines, "answer-for A") < once(lines, "steer B")
    assert once(lines, "steer B") < once(lines, "answer-for B")
    assert not any("Steering:" in line for line in lines)
    assert requests(root)[1:] == [["prompt A"], ["prompt A", "steer B"]]

    proc = child(root, workspace, "-c", stream="none")
    try:
        assert proc.event()["event"] == "launch"
        proc.ready_after(b"answer-for B")
        again = finish(proc)
    finally:
        proc.close()
    for text in ("streamed-A", "answer-for A", "steer B", "answer-for B"):
        once(again, text)
    assert len(requests(root)) == 3


def committed_answers(root, workspace):
    """The committed assistant texts of the one store, oldest first."""
    (store,) = list((root / "state").rglob("*.sqlite"))

    async def read():
        product = await open_durable_product_session(store, workspace=workspace)
        try:
            watch = await product.observe_completed()
            snapshot = watch.snapshot
            watch.stop()
            return snapshot
        finally:
            await product.close()

    snapshot = asyncio.run(asyncio.wait_for(read(), 60))
    decoded = [m.decode() for m in snapshot.messages]
    return [m.content.value for m in decoded if type(m) is AgentAssistantMessage]


def test_a_retried_stream_leaves_only_the_committed_rows(pty_root):
    """A retryable failure after the stream, then the retry's answer: the
    screen shows what the store committed, each once (the failed
    attempt's stopped answer, the retried answer), and no streamed text
    beside it."""
    root, workspace = pty_root
    proc = child(root, workspace, PIPY_TEST_RETRY="1")
    try:
        assert proc.event()["event"] == "launch"
        ready = proc.ready_after(b"(new store)")
        proc.type("prompt A\r")
        assert proc.event()["event"] == "streaming"
        mark = shown(proc, "streamed-A", after=ready) and len(proc.captured())
        send(proc, "answer")
        proc.ready_after(b"retried-A", after=mark)
        lines = finish(proc)
    finally:
        proc.close()
    answers = committed_answers(root, workspace)
    assert answers[-1] == "retried-A" and len(requests(root)) == 2
    for text in ("streamed-A", "retried-A"):
        on_screen = sum(text in line for line in lines)
        assert on_screen == sum(text in answer for answer in answers), (
            text,
            lines,
            answers,
        )


def test_a_draft_a_restored_queue_and_commands_while_streaming(pty_root):
    """Text typed during the stream without submitting stays in the editor
    after the run; a restored steer sent again is queued once and not
    brought back afterwards; Alt+Enter on a ``/`` line is a command that
    runs after the run, never a follow-up for the model."""
    root, workspace = pty_root
    proc = child(root, workspace)
    try:
        assert proc.event()["event"] == "launch"
        ready = proc.ready_after(b"(new store)")
        proc.type("prompt A\r")
        assert proc.event()["event"] == "streaming"
        mark = shown(proc, "streamed-A", after=ready) and len(proc.captured())
        proc.type("/nothing here" + ALT_ENTER)
        proc.wait_for(b"/nothing runs when the current run ends.", after=mark)
        proc.type("steer B\r")
        proc.wait_for(b"Steering: steer B", after=mark)
        proc.type(ALT_UP)
        until(proc, lambda screen: "Steering:" not in screen)
        # Sent again from the editor: queued once more.
        mark = len(proc.captured())
        proc.type("\r")
        proc.wait_for(b"Steering: steer B", after=mark)
        proc.type("draft D")
        # The busy editor has read the whole draft before the run ends.
        until(proc, lambda screen: "draft D" in screen)
        send(proc, "answer")
        proc.ready_after(b"answer-for B", after=mark)
        # The draft, not the queued steer, is in the idle editor.
        until(proc, lambda screen: "draft D" in screen)
        assert proc.screen_text().count("steer B") == 1
        proc.type("\r")
        proc.ready_after(b"answer-for D", after=mark)
        lines = finish(proc)
    finally:
        proc.close()
    assert requests(root) == [
        ["prompt A"],
        ["prompt A", "steer B"],
        ["prompt A", "steer B", "draft D"],
    ]
    once(lines, "steer B")
    once(lines, "draft D")


# -- unit cases: withdrawals and admission on the session --------------------


class _Pending:
    def __init__(self):
        self.restored = []

    def show(self, entries):
        pass

    def restore_pending_to_editor(self, entries=None):
        self.restored.append(entries)


class _Queue:
    """Two queued inputs; withdrawing the second fails."""

    def __init__(self):
        self.aborts = 0
        self.submits = []

    async def queued(self):
        return ((1, "steer", "one"), (2, "followUp", "two"))

    async def withdraw(self, sid):
        if sid == 2:
            raise DurableProductError("unavailable")
        return "aborted"

    async def abort(self):
        self.aborts += 1

    async def submit(self, text, **kwargs):
        self.submits.append(text)


@pytest.fixture
def worker():
    from pipy_harness.durable_sync_api import _LoopOwner

    owner = _LoopOwner(name="test-durable-tui-busy")
    try:
        yield owner
    finally:
        owner.stop()


def queue_session(tmp_path, worker):
    from types import SimpleNamespace

    from test_tui_abort import session_on

    product = _Queue()
    session, terminal = session_on(tmp_path, worker, product, [], None)
    pending = _Pending()
    session._ui = SimpleNamespace(components=SimpleNamespace(pending_messages=pending))
    session._queue_changes = 0
    session._later = []
    session._later_hooked = False
    session._admit = None
    session._binding = SimpleNamespace(hooks=None)
    return session, terminal, product, pending


@pytest.mark.parametrize("escape", [False, True], ids=["alt-up", "escape"])
def test_a_failed_withdrawal_keeps_the_earlier_ones_in_the_editor(
    tmp_path, worker, escape
):
    """Alt+Up or Escape withdraw one input, then the next withdrawal fails:
    the withdrawn one is in the editor and the refusal is shown."""
    session, terminal, product, pending = queue_session(tmp_path, worker)
    if escape:
        # As ``_wait``: the abort's end is handled once it is done.
        aborting = worker.schedule(lambda: session._abort(True))
        assert aborting.exception(10) is not None
        session._abort_ended(aborting)
    else:
        session.busy_input(EditingAction.RESTORE_PENDING, "")
    assert pending.restored == [(("steering", "one"),)]
    assert terminal.rows()
    assert product.aborts == 0


def test_busy_input_waits_for_a_view_that_stopped(tmp_path, worker):
    """A steer typed after the view stopped is not admitted: the view's
    end is shown, as for a prompt."""
    from types import SimpleNamespace

    from pipy_harness.native.durable.completed_projection import ProjectionClosed

    session, terminal, product, _ = queue_session(tmp_path, worker)

    async def drain():
        raise ProjectionClosed("refused")

    session._feed = SimpleNamespace(
        unsupported=False, watch=SimpleNamespace(drain=drain)
    )
    session.busy_input(EditingAction.STEER, "steer B")
    assert product.submits == []
    assert session.read_only
    assert any("view stopped" in line for _, line in terminal.rows())


def test_a_line_typed_while_the_abort_withdraws_runs_after_the_run(tmp_path, worker):
    """Escape's abort withdraws the queue and then marks the run, which
    withdraws what is queued by then: a line typed in between is not
    admitted (it would vanish) but runs as the next prompt."""
    from types import SimpleNamespace

    session, _terminal, product, pending = queue_session(tmp_path, worker)
    session._feed = SimpleNamespace(unsupported=False)
    gate = threading.Event()
    reading = threading.Event()
    listed = product.queued

    async def queued():
        reading.set()
        assert await asyncio.to_thread(gate.wait, 10)
        return (await listed())[:1]

    product.queued = queued
    aborting = worker.schedule(lambda: session._abort(True))
    assert reading.wait(10)
    session.busy_input(EditingAction.STEER, "late")
    gate.set()
    assert aborting.result(10) is None
    session._abort_ended(aborting)
    assert product.submits == [] and product.aborts == 1
    assert session.take_later() == "late"
    assert pending.restored == [(("steering", "one"),)]


def test_a_second_restore_merges_into_the_edited_draft(tmp_path, monkeypatch):
    """Alt+Up restores into the editor; the draft is edited; a second Alt+Up
    puts the newly withdrawn input ahead of the edited draft."""
    import io

    from pipy_harness.durable_tui_input import watch_busy_input
    from pipy_harness.native.terminal_driver import TerminalDriver
    from pipy_harness.native.tui import TURN_SETTLED, TerminalUi
    from pipy_harness.native.ui.screen import Screen

    class _Input(io.StringIO):
        def fileno(self):
            return 0

    keys = ["alt-up", " ", "x", "alt-up"]
    done = threading.Event()
    ui = TerminalUi(input_stream=_Input(), terminal_stream=io.StringIO(), cwd=tmp_path)

    def read_key(_self, _fd, _timeout):
        if not keys:
            done.set()
            return None
        return keys.pop(0)

    monkeypatch.setattr(TerminalDriver, "raw_mode", lambda _self: nullcontext())
    monkeypatch.setattr(TerminalDriver, "read_key_if_available", read_key)
    monkeypatch.setattr(Screen, "poll_resize_repaint", lambda _self: False)
    withdrawn = [(("steering", "one"),), (("follow_up", "two"),)]

    def on_input(action, text):
        assert action is EditingAction.RESTORE_PENDING
        ui.components.pending_messages.restore_pending_to_editor(withdrawn.pop(0))

    assert watch_busy_input(ui, done, threading.Event(), on_input) == TURN_SETTLED
    assert ui.components.input_editor.text == "two\n\none x"


def test_busy_input_is_refused_when_the_drain_refused_the_history(tmp_path, worker):
    """The drain itself finds history the view cannot show (it returns, the
    feed is ``unsupported``): the line is not admitted, the session turns
    read-only and says why."""
    from types import SimpleNamespace

    session, terminal, product, _ = queue_session(tmp_path, worker)
    feed = SimpleNamespace(unsupported=False)

    async def drain():
        feed.unsupported = True

    feed.watch = SimpleNamespace(drain=drain)
    session._feed = feed
    session.busy_input(EditingAction.FOLLOW_UP, "follow C")
    assert product.submits == [] and session.read_only
    assert session.take_later() is None
    assert terminal.rows()
