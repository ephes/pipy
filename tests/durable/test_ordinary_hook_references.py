"""DE44v with DE44t and DE44w: ``input`` hooks, extension commands and file
references together on the ordinary durable routes.

The ordinary loop runs an extension command first, then the ``input``
hooks on the typed text, and resolves ``@path`` references from the text
the hooks leave (``CodingAcceptedInputPreparer``: ``_transform_input``,
then ``_resolve_references`` on its result). The durable routes follow the
same order on print, RPC ``prompt`` and ``follow_up``, terminal busy input
and the line-mode loop: a hook that adds a reference sends its excerpt, a
hook that removes one reads no file. An RPC resend of a committed request
runs no hook or command and reads no file again. Memory and SQLite.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from test_ordinary_rpc import (
    BASE,
    ENV,
    Ordinary,
    ask,
    ends,
    isolation,
    stores,
    work,
)
from test_ordinary_rpc_images import VisionWire, sent_users, text, use_vision

from pipy_harness import cli, durable_cli, durable_tui, headless_durable
from pipy_harness.native.file_references import resolve_file_references

SECRET = "private-notes-5c1e"
# The ``refs`` extension: ``notes <rest>`` becomes ``read @notes.txt <rest>``
# (a hook that adds a reference); ``@gone.txt`` becomes ``gone`` (one that
# removes it); ``/hello <args>`` is a command. Every hook and command run is
# logged.
REFS = r"""
import json
from pathlib import Path
from pipy_harness.extensions import InputTransform
LOG = Path(__LOG__)
def log(*entry):
    with LOG.open("a") as out:
        out.write(json.dumps(entry) + "\n")
def on_input(event, ctx):
    log("input", event.text)
    if event.text.startswith("notes "):
        return InputTransform(text="read @notes.txt " + event.text[6:])
    if "@gone.txt" in event.text:
        return InputTransform(text=event.text.replace("@gone.txt", "gone"))
def hello(ctx, args):
    log("command", args)
    ctx.ui.notify("hello " + args, "info")
def activate(api):
    api.on("input", on_input)
    api.register_command("hello", "Say hello", hello)
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name, value in isolation(tmp_path).items():
        monkeypatch.setenv(name, value)
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    # ``use_vision`` replaces the profile builders; restore them after each test.
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    (work(tmp_path) / "notes.txt").write_text(SECRET + "\n")


def refs(root: Path) -> None:
    extensions = root / "PIPY_CONFIG_HOME" / "extensions"
    extensions.mkdir(parents=True, exist_ok=True)
    (extensions / "refs.py").write_text(
        REFS.replace("__LOG__", repr(str(root / "refs.log"))), encoding="utf-8"
    )


def ran(root: Path) -> list[list[str]]:
    path = root / "refs.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def overlay(root: Path, prompt: str) -> str:
    """The text the ordinary loop sends for ``prompt`` (its references'
    excerpts)."""
    found = resolve_file_references(prompt, workspace_root=work(root))
    assert found.used
    return found.augmented_prompt(prompt)


def run_print(monkeypatch, root: Path, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    code = cli.main([*argv, "--cwd", str(work(root))])
    return code, out.getvalue(), err.getvalue()


PRINT = ("-p", *BASE[2:])


# -- print --------------------------------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_resolves_the_references_of_the_hooks_text(tmp_path, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    refs(tmp_path)
    wire = VisionWire()
    use_vision(wire, tmp_path)
    code, out, err = run_print(monkeypatch, tmp_path, *PRINT, *flags, "notes please")
    assert (code, out) == (0, "done\n"), err
    hooked = "read @notes.txt please"
    # The hook saw the typed text; the request sends its text's excerpt.
    assert ran(tmp_path) == [["input", "notes please"]]
    assert sent_users(wire.calls[0]) == [[text(overlay(tmp_path, hooked))]]
    # A hook that removes a reference: no file is read, no skipped line.
    # (On SQLite the store continues.)
    again = flags or ("-c",)
    code, out, err = run_print(
        monkeypatch, tmp_path, *PRINT, *again, "look @gone.txt now"
    )
    assert code == 0, err
    assert "gone.txt" not in err
    assert sent_users(wire.calls[-1])[-1] == [text("look gone now")]
    if flags:
        assert stores(tmp_path) == []
        return
    # The store keeps the hooks' typed text; a later run sends it, not the
    # excerpt (DE44t), and the hooks do not see it again.
    code, out, err = run_print(monkeypatch, tmp_path, *PRINT, "-c", "again")
    assert code == 0, err
    assert sent_users(wire.calls[-1]) == [
        [text(hooked)],
        [text("look gone now")],
        [text("again")],
    ]
    assert SECRET not in json.dumps(wire.calls[-1])
    assert [row[1] for row in ran(tmp_path)] == [
        "notes please",
        "look @gone.txt now",
        "again",
    ]


# -- RPC ----------------------------------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_rpc_prompt_and_follow_up_send_the_hooks_references(
    tmp_path, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    refs(tmp_path)
    wire = VisionWire()
    use_vision(wire, tmp_path)
    wire.release.clear()
    rpc = Ordinary(tmp_path, *BASE, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "notes first"})[
            "success"
        ]
        assert wire.entered.wait(10)
        follow = {"id": "f", "type": "follow_up", "message": "notes second"}
        assert ask(rpc, follow)["data"]["disposition"] == "queued"
        wire.release.set()
        rpc.until(ends(2))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        wire.release.set()
        assert rpc.close() == 0
    first, placed = wire.calls
    assert sent_users(first) == [[text(overlay(tmp_path, "read @notes.txt first"))]]
    assert sent_users(placed) == [
        [text("read @notes.txt first")],
        [text(overlay(tmp_path, "read @notes.txt second"))],
    ]
    # Views show the hooks' typed text, never the excerpt.
    assert SECRET not in json.dumps(messages)
    assert ran(tmp_path) == [["input", "notes first"], ["input", "notes second"]]


@pytest.mark.parametrize("hooked", [True, False], ids=["hooks", "no-extension"])
def test_an_rpc_resend_runs_no_hook_and_reads_no_reference_again(
    tmp_path, monkeypatch, hooked
):
    """A committed request ``id`` sent again is answered with its submission
    before any command, ``input`` hook or reference read, whatever its
    text: a file deleted since and a reference to a missing file write no
    skipped-reference line, and the hooks do not run."""
    monkeypatch.setenv(ENV, "1")
    if hooked:
        refs(tmp_path)
    wire = VisionWire()
    use_vision(wire, tmp_path)
    # ``-ne``: no extension is activated, so no hooks or commands are bound.
    rpc = Ordinary(tmp_path, *BASE, *(() if hooked else ("-ne",)))
    try:
        prompt = "notes please" if hooked else "read @notes.txt please"
        first = ask(rpc, {"id": "p", "type": "prompt", "message": prompt})
        assert first["success"]
        rpc.until(ends(1))
        (work(tmp_path) / "notes.txt").unlink()
        before = rpc.errors.read_text()
        for again in (prompt, "read @missing.txt", "/hello resent"):
            resent = ask(rpc, {"id": "p", "type": "prompt", "message": again})
            assert resent["success"] and resent["data"] == first["data"]
    finally:
        assert rpc.close() == 0
    assert len(wire.calls) == 1
    assert SECRET in json.dumps(wire.calls[0])
    # Nothing was read or run for the resends.
    assert rpc.errors.read_text() == before
    assert "missing.txt" not in before and "notes.txt" not in before
    assert ran(tmp_path) == ([["input", "notes please"]] if hooked else [])


# -- the terminal: busy input and line mode ------------------------------------------


class _Hooks:
    """The terminal's view of ``OrdinaryHooks``: an ``input`` hook that adds
    a reference."""

    def __init__(self) -> None:
        self.ran: list[str] = []

    def command(self, text: str) -> str | None:
        return None

    def has_input_hooks(self) -> bool:
        return True

    def intake(self, mark: int | None = None) -> int:
        return 0 if mark is None else mark

    def input(self, text: str) -> str | None:
        self.ran.append(text)
        return "read @notes.txt " + text[6:] if text.startswith("notes ") else text


def test_terminal_busy_input_queues_the_hooks_references(tmp_path):
    """Enter and Alt+Enter during a run queue the hooks' text with the
    excerpt of the reference it names (DE44s, DE44t, DE44v)."""
    from concurrent.futures import Future

    from pipy_harness.native.ui.components.input_editor import EditingAction
    from pipy_harness.product_durable import resolve_references

    hooks = _Hooks()
    queued = []
    notices: list[str] = []
    root = work(tmp_path)

    def done(value):
        future: Future = Future()
        future.set_result(value)
        return future

    class Session:
        _binding = type("B", (), {"resource": None, "settings": None, "hooks": hooks})()
        read_only = False

        def __init__(self):
            self._later: list = []
            self._later_hooked = False
            self._resolve = lambda line: resolve_references(line, root, notices.append)
            self._worker = type("W", (), {"schedule": lambda _w, work: done(work())})()

        busy_input = durable_tui.DurableTerminalSession.busy_input
        _queued_input = durable_tui.DurableTerminalSession._queued_input

        def _view_refused(self):
            return False

        def _queue(self, admitted, mode):
            queued.append((admitted, mode))
            return "queued"

    session = Session()
    session.busy_input(EditingAction.STEER, "notes steer")
    session.busy_input(EditingAction.FOLLOW_UP, "look @gone.txt")
    assert hooks.ran == ["notes steer", "look @gone.txt"]
    (steer, mode), (follow, follow_mode) = queued
    assert (steer.text, mode) == ("read @notes.txt steer", "steer")
    assert steer.provider_text == overlay(tmp_path, "read @notes.txt steer")
    assert (follow.text, follow.provider_text, follow_mode) == (
        "look @gone.txt",
        None,
        "followUp",
    )
    # The missing file's line, as the ordinary TUI writes it.
    assert any("gone.txt" in line for line in notices)


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_line_mode_runs_extension_commands_input_hooks_and_references(
    tmp_path, monkeypatch, flags
):
    """DE44w's line-mode loop drives the editor's session: a typed extension
    command runs and sends nothing, a typed prompt meets the ``input`` hooks
    and its references resolve from their text."""
    monkeypatch.setenv(ENV, "1")
    refs(tmp_path)
    wire = VisionWire()
    use_vision(wire, tmp_path)

    def editor(*_args, **_kwargs):
        raise AssertionError("the terminal editor was driven")

    monkeypatch.setattr(durable_tui, "run_terminal", editor)
    code, out, err = _run_lines(
        monkeypatch, tmp_path, "/hello line\nnotes please\n", *flags
    )
    assert code == 0, err
    assert ran(tmp_path) == [["command", "line"], ["input", "notes please"]]
    assert "hello line" in err
    assert len(wire.calls) == 1
    assert sent_users(wire.calls[0]) == [
        [text(overlay(tmp_path, "read @notes.txt please"))]
    ]
    assert out == "done\n"
    assert bool(stores(tmp_path)) is not bool(flags)


def _run_lines(monkeypatch, root: Path, lines: str, *flags: str):
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", io.StringIO(lines))
    code = cli.main(
        ["--input-runtime", "plain", "--no-tools", *flags, "--cwd", str(work(root))]
    )
    return code, out.getvalue(), err.getvalue()


# -- overlapping RPC commands ---------------------------------------------------------


def test_overlapping_commands_leave_no_message_unseen(monkeypatch):
    """RPC runs each extension command on a thread of its own, and one may
    wait for another. A command that starts while another's message waits
    and queues its own after that command ended still has it dropped with a
    notice; neither command blocks the other (review rounds 1 and 2)."""
    import threading
    from types import SimpleNamespace

    from pipy_harness.native.extensions import dispatch
    from pipy_harness.ordinary_hooks import HookContext, OrdinaryHooks

    runtime = SimpleNamespace(
        commands={"a": object(), "b": object()}, outbox=[], custom_outbox=[]
    )
    a_queued, b_entered, a_done = (threading.Event() for _ in range(3))
    waited: list[bool] = []

    def fake(text, _commands, **_kwargs):
        name = text[1:]
        if name == "a":
            runtime.outbox.append("from a")
            a_queued.set()
            # ``a`` waits for ``b`` to be running: serialized commands
            # would never get here.
            waited.append(b_entered.wait(5))
        else:
            b_entered.set()
            assert a_done.wait(5)
            runtime.custom_outbox.append("from b")
        return SimpleNamespace(name=name, ran=True, message=None, error=None)

    monkeypatch.setattr(dispatch, "dispatch_extension_command", fake)
    notices: list[str] = []
    hooks = OrdinaryHooks(runtime, HookContext("/", notices.append))  # type: ignore[arg-type]
    first = threading.Thread(target=hooks.run_command, args=("/a",))
    second = threading.Thread(target=hooks.run_command, args=("/b",))
    first.start()
    assert a_queued.wait(5)
    second.start()
    first.join(10)
    a_done.set()
    second.join(10)
    assert waited == [True]
    assert (runtime.outbox, runtime.custom_outbox) == ([], [])
    assert notices == [
        "extension command /a: 1 queued message(s) dropped (a durable session "
        "does not deliver them)",
        "extension command /b: 1 queued message(s) dropped (a durable session "
        "does not deliver them)",
    ]


def test_messages_input_hooks_queue_are_dropped_with_a_notice(monkeypatch):
    from types import SimpleNamespace

    from pipy_harness.native import extension_hooks
    from pipy_harness.ordinary_hooks import HookContext, OrdinaryHooks

    runtime = SimpleNamespace(input_hooks=[object()], outbox=[], custom_outbox=[])

    def fake(_hooks, text, **_kwargs):
        runtime.outbox.append("queued by a hook")
        return text.upper()

    monkeypatch.setattr(extension_hooks, "dispatch_input_hooks", fake)
    notices: list[str] = []
    hooks = OrdinaryHooks(runtime, HookContext("/", notices.append))  # type: ignore[arg-type]
    assert hooks.input("hi") == "HI"
    assert runtime.outbox == []
    assert notices == [
        "input hooks: 1 queued message(s) dropped (a durable session does not "
        "deliver them)"
    ]


def test_a_finalizer_during_a_drop_may_wait_for_another_drop(monkeypatch):
    """A queued message's options may hold extension objects whose finalizer
    runs while a drop takes the outbox apart (reference counting or a cyclic
    collection). Such a finalizer may wait for another command's drop: no
    drop holds anything the other needs (review rounds 3 and 4)."""
    import threading
    from types import SimpleNamespace

    from pipy_harness.native import extension_hooks
    from pipy_harness.ordinary_hooks import HookContext, OrdinaryHooks

    finished: list[bool] = []
    hooks: OrdinaryHooks

    class Outbox(list):
        """Runs a "finalizer" the first time the drop touches it."""

        fired = False

        def _finalizer(self):
            if Outbox.fired:
                return
            Outbox.fired = True
            other = threading.Thread(target=hooks._drop_queued, args=("other",))
            other.start()
            other.join(5)
            finished.append(not other.is_alive())

        def __getitem__(self, index):
            self._finalizer()
            return super().__getitem__(index)

        def pop(self, *args):
            self._finalizer()
            return super().pop(*args)

    runtime = SimpleNamespace(input_hooks=[object()], outbox=Outbox(), custom_outbox=[])

    def fake(_hooks, text, **_kwargs):
        runtime.outbox.append("queued")
        return text

    monkeypatch.setattr(extension_hooks, "dispatch_input_hooks", fake)
    notices: list[str] = []
    hooks = OrdinaryHooks(runtime, HookContext("/", notices.append))  # type: ignore[arg-type]
    assert hooks.input("hi") == "hi"
    assert finished == [True]
    assert list(runtime.outbox) == []
    # The message is counted once, by whichever drop took it.
    assert len(notices) == 1 and ": 1 queued message(s) dropped" in notices[0]
