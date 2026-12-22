"""DE44w: the line-mode REPL of a durable ordinary session.

On the ordinary route ``--input-runtime`` other than ``auto`` selects the
line-mode REPL (``native_repl_input_for``), as does ``auto`` when stdin and
stderr are not both a terminal (``CodingSession._build_terminal_ui``). Under
the durable session policy the same rule now selects a line-mode loop over
the same durable product session instead of refusing: each line is read by
the ordinary input adapter, committed facts are printed by the ordinary
line-mode renderer (answers on stdout, the rest on stderr), Ctrl+C during a
run aborts it through the product and Ctrl+C at the prompt or EOF ends the
session. A run a SIGKILL cut is resumed by the next start.
"""

from __future__ import annotations

import _thread
import io
import json
import os
import signal
import threading

import pytest
from generation_support import JsonResponse, Wire
from test_ordinary_headless import profile
from test_ordinary_tui import (
    BASE,
    ENV,
    child,
    once,
    provider_bodies,
    session_files,
    stores,
)
from test_tui_process import READY

from pipy_harness import cli, durable_line, durable_tui, tui_durable

PLAIN = ["--input-runtime", "plain"]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def pty_root(tmp_path):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    path = tmp_path / "work"
    path.mkdir()
    return tmp_path, path


class Answers(Wire):
    """Answers ``answer-for <last word of the prompt>``."""

    def post_json(self, url, **kwargs):
        users = [m for m in kwargs["body"]["messages"] if m["role"] == "user"]
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        response = super().post_json(url, **kwargs)
        body = json.loads(json.dumps(response.body))
        body["choices"][0]["message"]["content"] = "answer-for " + text.split()[-1]
        return JsonResponse(200, body)


@pytest.fixture
def wire(tmp_path, monkeypatch):
    from pipy_harness import headless_durable

    value = Answers()
    monkeypatch.setattr(
        headless_durable,
        "headless_profile",
        lambda *_args, **_kwargs: profile(tmp_path, value),
    )
    return value


class Typed(io.StringIO):
    """Lines typed on a terminal (the editor is chosen only for ``auto``)."""

    def isatty(self):
        return True


def run_lines(monkeypatch, workspace, lines, *argv, tty=False):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", (Typed if tty else io.StringIO)(lines))
    code = cli.main([*argv, "--cwd", str(workspace)])
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def no_editor(monkeypatch):
    """The editor must not be driven: the line loop serves these starts."""

    def editor(*_args, **_kwargs):
        raise AssertionError("the terminal editor was driven")

    monkeypatch.setattr(durable_tui, "run_terminal", editor)


def user_texts(body):
    return [m["content"] for m in body["messages"] if m["role"] == "user"]


def test_plain_runs_the_line_loop_on_memory(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    """``--no-session``: two prompts on one Memory session, answers on
    stdout in order, the second request carrying the first exchange, and
    no session file."""
    monkeypatch.setenv(ENV, "1")
    code, out, err = run_lines(
        monkeypatch,
        workspace,
        "prompt A\nprompt B\n",
        "--no-session",
        *PLAIN,
        *BASE,
        tty=True,
    )
    assert code == 0, err
    assert out.index("answer-for A") < out.index("answer-for B")
    assert out.count("answer-for A") == 1 and out.count("answer-for B") == 1
    assert "(new store)" in err and "prompt A" in err
    first, second = (kwargs["body"] for _, kwargs in wire.calls)
    assert user_texts(first) == ["prompt A"]
    assert user_texts(second) == ["prompt A", "prompt B"]
    assert session_files(tmp_path) == []


def test_plain_creates_a_store_and_continues_it_reopened(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    """A new SQLite store answers prompt A; ``-c`` (also under policy 0:
    an existing durable store opens durably) reopens it and answers B on
    A's history, without printing A again (the ordinary line mode prints no
    restored history)."""
    monkeypatch.setenv(ENV, "1")
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt A\n", *PLAIN, *BASE, tty=True
    )
    assert code == 0, err
    assert "answer-for A" in out
    (store,) = stores(tmp_path)
    monkeypatch.setenv(ENV, "0")
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt B\n", "-c", *PLAIN, *BASE, tty=True
    )
    assert code == 0, err
    assert "answer-for B" in out and "answer-for A" not in out + err
    assert "(reopened)" in err
    assert stores(tmp_path) == [store] and not list(tmp_path.rglob("*.jsonl"))
    last = wire.calls[-1][1]["body"]["messages"]
    assert [m["role"] for m in last] == ["system", "user", "assistant", "user"]
    assert last[2]["content"] == "answer-for A"


def test_auto_without_a_terminal_runs_the_line_loop(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    """``auto`` with stdin or stderr not a terminal is the ordinary route's
    plain line-mode REPL (piped prompts): no longer a refusal."""
    monkeypatch.setenv(ENV, "1")
    monkeypatch.setattr(tui_durable, "_terminal", lambda: False)
    code, out, err = run_lines(monkeypatch, workspace, "prompt A\n", *BASE)
    assert code == 0, err
    assert "answer-for A" in out
    assert len(stores(tmp_path)) == 1


def test_auto_on_a_terminal_keeps_the_editor(tmp_path, workspace, monkeypatch, wire):
    monkeypatch.setenv(ENV, "1")
    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    driven = []
    monkeypatch.setattr(
        durable_tui, "run_terminal", lambda binding, **_: driven.append(binding) or 0
    )
    code, _, err = run_lines(monkeypatch, workspace, "", *BASE, tty=True)
    assert code == 0, err
    assert len(driven) == 1 and wire.calls == []


@pytest.mark.parametrize("runtime", ["prompt-toolkit", "readline", "slash-menu"])
def test_an_unavailable_input_runtime_refuses_as_the_ordinary_route(
    tmp_path, workspace, monkeypatch, wire, no_editor, runtime
):
    """Without a terminal the explicit editors cannot start: the ordinary
    startup check refuses with the ordinary message, before any session
    file."""
    argv = ("--input-runtime", runtime, "--no-session", *BASE)
    monkeypatch.setenv(ENV, "0")
    ordinary = run_lines(monkeypatch, workspace, "", *argv)
    monkeypatch.setenv(ENV, "1")
    durable = run_lines(monkeypatch, workspace, "", *argv)
    assert durable == ordinary
    assert ordinary[0] != 0 and "input requires" in ordinary[2]
    monkeypatch.setenv(ENV, "1")
    code, _, err = run_lines(
        monkeypatch, workspace, "", "--input-runtime", runtime, *BASE
    )
    assert (code, err) == ordinary[::2]
    assert session_files(tmp_path) == [] and wire.calls == []


def test_line_commands(tmp_path, workspace, monkeypatch, wire, no_editor):
    """The durable session's own commands in line mode: ``/compact``,
    ``/tree``, an unclaimed ``/name`` refused with a notice and never
    sent, a ``!`` line run and shown (DE44zl), ``/quit`` ends the session
    (a later line is never read)."""
    monkeypatch.setenv(ENV, "1")
    code, out, err = run_lines(
        monkeypatch,
        workspace,
        "/compact\nprompt A\n/tree\n/nonsense\n!ls\n/quit\nprompt never\n",
        *PLAIN,
        *BASE,
        tty=True,
    )
    assert code == 0, err
    # The durable session's answer for a store without input (as in the
    # editor); the ordinary line mode says ``nothing to compact yet``.
    assert "durable session refused (no_input)" in err
    assert "answer-for A" in out and "never" not in out
    assert err.count("are not available in the durable") == 1
    assert "$ ls" in err
    assert [user_texts(kwargs["body"]) for _, kwargs in wire.calls] == [["prompt A"]]


def test_an_initial_prompt_is_the_first_line(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    monkeypatch.setenv(ENV, "1")
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt B\n", *PLAIN, *BASE, "prompt A", tty=True
    )
    assert code == 0, err
    assert out.index("answer-for A") < out.index("answer-for B")


class Interrupted(io.StringIO):
    def isatty(self):
        return True

    def readline(self, *args):
        raise KeyboardInterrupt


def test_ctrl_c_at_the_prompt_ends_the_session(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    """As the ordinary line mode: a newline, exit code 0, store released."""
    monkeypatch.setenv(ENV, "1")
    err = io.StringIO()
    monkeypatch.setattr("sys.stdout", io.StringIO())
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", Interrupted())
    code = cli.main([*PLAIN, *BASE, "--cwd", str(workspace)])
    assert code == 0, err.getvalue()
    assert err.getvalue().endswith("\n")
    (store,) = stores(tmp_path)
    # Released: the next start continues it.
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt A\n", "-c", *PLAIN, *BASE, tty=True
    )
    assert code == 0, err
    assert "answer-for A" in out and stores(tmp_path) == [store]


def test_ctrl_c_during_a_run_aborts_it_and_the_next_prompt_runs(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    """Ctrl+C while prompt A's request is in flight aborts the run through
    the product (``Operation aborted``); prompt B then runs on a history
    that holds A."""
    monkeypatch.setenv(ENV, "1")
    wire.release.clear()
    aborting = threading.Event()
    abort = durable_line.DurableLineSession._abort

    async def marked(self, run):
        aborting.set()
        await abort(self, run)

    monkeypatch.setattr(durable_line.DurableLineSession, "_abort", marked)

    def interrupt():
        assert wire.entered.wait(30)
        _thread.interrupt_main()
        # The held request returns once the abort was asked for.
        assert aborting.wait(30)
        wire.release.set()

    helper = threading.Thread(target=interrupt, daemon=True)
    helper.start()
    try:
        code, out, err = run_lines(
            monkeypatch, workspace, "prompt A\nprompt B\n", *PLAIN, *BASE, tty=True
        )
    finally:
        wire.release.set()
        helper.join(30)
    assert code == 0, err
    assert "Operation aborted" in err
    assert "answer-for A" not in out and "answer-for B" in out
    assert user_texts(wire.calls[-1][1]["body"])[-1] == "prompt B"


# -- PTY: a real terminal in line mode ------------------------------------------


def test_kill_during_a_line_mode_run_then_continue(pty_root):
    """``--input-runtime plain`` on a real terminal: SIGKILL while prompt
    A's request is in flight, then ``-c`` in line mode under policy 0 resumes
    A's run once and prints its answer, prompt B answers, EOF ends with
    exit 0 and the terminal mode is untouched."""
    root, workspace = pty_root
    first = child(root, workspace, PIPY_TEST_HOLD="A", base=[*PLAIN, *BASE])
    try:
        assert first.event()["event"] == "launch"
        first.wait_for(b"(new store)")
        first.type("prompt A\r")
        assert first.event()["event"] == "inflight"
        os.kill(first.process.pid, signal.SIGKILL)
        assert first.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        first.close()
    (store,) = list((root / "state").rglob("*.sqlite"))
    assert len(provider_bodies(root)) == 1

    second = child(root, workspace, "-c", policy="0", base=[*PLAIN, *BASE])
    try:
        assert second.event()["event"] == "launch"
        answered = second.wait_for(b"answer-for A")
        second.type("prompt B\r")
        second.wait_for(b"answer-for B", after=answered)
        second.type("\x04")
        assert second.exited() == 0
        text = second.captured().decode("utf-8", errors="replace")
        assert second.final_mode == second.initial_mode
    finally:
        second.close()
    assert READY not in second.captured()
    assert text.count("answer-for A") == 1 and text.count("answer-for B") == 1
    assert text.index("Resuming the unfinished run.") < text.index("answer-for A")
    # The killed request, its resend and B's request.
    bodies = provider_bodies(root)
    assert len(bodies) == 3
    assert user_texts(bodies[-1]) == ["prompt A", "prompt B"]
    assert store.exists() and once(text.splitlines(), "answer-for B") >= 0


# -- review round 1 ----------------------------------------------------------


class Flushed(io.StringIO):
    """stdout whose flushed text a reader on a pipe would have seen."""

    def __init__(self):
        super().__init__()
        self.seen = ""

    def flush(self):
        self.seen = self.getvalue()


def test_each_answer_reaches_a_pipe_before_the_next_line_is_read(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    monkeypatch.setenv(ENV, "1")
    out = Flushed()
    lines = iter(["prompt A\n", "prompt B\n", ""])
    seen_at_read = []

    class Stdin(io.StringIO):
        def readline(self, *args):
            seen_at_read.append(out.seen)
            return next(lines)

    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", io.StringIO())
    monkeypatch.setattr("sys.stdin", Stdin())
    assert cli.main([*PLAIN, *BASE, "--cwd", str(workspace)]) == 0
    assert "answer-for A" in seen_at_read[1]
    assert "answer-for B" in seen_at_read[2]


class Preamble(Answers):
    """The first answer says something and calls ``read`` with a bad
    argument; the next one answers."""

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        if len(self.calls) > 1:
            return response
        body = json.loads(json.dumps(response.body))
        message = body["choices"][0]["message"]
        message["content"] = "looking first"
        message["tool_calls"] = [
            {
                "id": "call:0",
                "type": "function",
                "function": {"name": "read", "arguments": "{}"},
            }
        ]
        body["choices"][0]["finish_reason"] = "tool_calls"
        return JsonResponse(200, body)


def test_the_text_before_a_tool_call_is_printed(
    tmp_path, workspace, monkeypatch, no_editor
):
    """The ordinary line mode streams it; here it commits, and is printed."""
    from pipy_harness import headless_durable

    value = Preamble()
    monkeypatch.setattr(
        headless_durable,
        "headless_profile",
        lambda *_args, **_kwargs: profile(tmp_path, value),
    )
    monkeypatch.setenv(ENV, "1")
    code, out, err = run_lines(
        monkeypatch, workspace, "prompt A\n", *PLAIN, "-ne", tty=True
    )
    assert code == 0, err
    assert len(value.calls) == 2
    assert out.index("looking first") < out.index("answer-for A")


class Tty(io.StringIO):
    def isatty(self):
        return True


def test_only_an_echoed_line_is_redrawn_over_its_echo(tmp_path):
    """A skill or template expansion, or a prompt nobody typed, is printed
    below; the line the adapter echoed replaces its echo rows."""
    error = Tty()
    renderer = durable_line._CommittedLineRenderer(
        output_stream=io.StringIO(), error_stream=error, cwd=tmp_path
    )
    renderer._cursor_control_enabled = True
    sink = durable_line.LineSink(renderer, durable_line._StreamLines(error))
    sink.quiet = False
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.events import MessageCompleted
    from pipy_harness.native.agent.messages import AgentUserMessage

    def user(text):
        return MessageCompleted(0, AgentUserMessage(ProductContent(text)))

    sink.typed = "/skill:x"
    sink.emit(user("the expanded skill\nwith two lines"))
    assert "\x1b[1A" not in error.getvalue() and sink.typed is None
    sink.typed = "prompt A"
    sink.emit(user("prompt A"))
    assert "\x1b[1A" in error.getvalue()
    assert renderer._cursor_control_enabled


# -- review round 2 ----------------------------------------------------------


def run_on_terminal_stderr(monkeypatch, workspace, stdin, *argv):
    out, err = io.StringIO(), Tty()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", stdin)
    code = cli.main([*argv, "--cwd", str(workspace)])
    return code, out.getvalue(), err.getvalue()


def test_a_piped_line_is_not_redrawn_over_rows_never_echoed(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    """Piped stdin, stderr a terminal: nothing echoed the line, so the
    cursor never moves up over earlier rows."""
    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("TERM", "xterm-256color")
    code, out, err = run_on_terminal_stderr(
        monkeypatch, workspace, io.StringIO("prompt A\n"), *PLAIN, *BASE
    )
    assert code == 0, err
    assert "answer-for A" in out and "\x1b[1A" not in err
    assert "(new store)" in err


def test_an_initial_prompt_is_shown_once_without_cursor_control(
    tmp_path, workspace, monkeypatch, wire, no_editor
):
    """``TERM=dumb``: the prompt's rows cannot replace an echo, so none is
    written; the committed prompt is shown once."""
    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("TERM", "dumb")
    code, out, err = run_on_terminal_stderr(
        monkeypatch, workspace, Typed(""), *PLAIN, *BASE, "prompt A"
    )
    assert code == 0, err
    assert "answer-for A" in out and err.count("prompt A") == 1


def test_notices_and_errors_carry_no_control_characters():
    """A server's or an extension's text may hold terminal sequences."""
    out = io.StringIO()
    lines = durable_line._StreamLines(out)
    lines.add_notice("one\x1b]0;TITLE\x07\ntwo")
    lines.add_error("\x1b[31mred")
    assert out.getvalue() == "one ]0;TITLE \ntwo\n [31mred\n"
