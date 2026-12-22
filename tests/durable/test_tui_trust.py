"""DE44u: project trust on the ordinary durable routes.

Plain ``pipy`` under ``PIPY_DURABLE_DEFAULT=1`` resolves project trust as
the ordinary non-durable TUI does: when the workspace has protected
resources and no decision applies, the startup question ``Trust project
folder?`` is asked on the terminal before the durable terminal paints; a
global extension's ``project_trust`` hook gets the terminal's UI; the
answer is saved in the same trust store; an untrusted project shows the
ordinary warning and ``/trust`` saves a decision for the next start. The
global extensions the ``project_trust`` decision activated are finalized
by the catalog, not activated a second time: one activation on the
terminal, print, JSON and RPC routes, as on the ordinary ones.

The in-process cases count activations with a global extension that
appends a line when it activates; the PTY cases run ``pipy`` itself (the
``test_ordinary_tui`` harness) on SQLite, reopened SQLite and Memory.
"""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

import pytest
from generation_support import Wire
from test_ordinary_headless import profile
from test_ordinary_tui import PROGRAM, once, provider_bodies
from test_tui_process import TuiChild, screen_rows

from pipy_harness import (
    cli,
    durable_tui,
    ordinary_selection,
    ordinary_startup,
    tui_durable,
)

ENV = "PIPY_DURABLE_DEFAULT"
STARTUP_CHECK = cli._startup_stdin_is_tty
MARKER = "PROJECT-TRUST-MARKER"
COUNTER = (
    "import os\n"
    "def activate(api):\n"
    "    with open(os.environ['PIPY_TEST_ACTIVATIONS'], 'a') as f:\n"
    "        f.write('activated\\n')\n"
)
# A global extension whose ``project_trust`` hook asks through the UI it is
# given and abstains without one (a headless start).
ASKING = COUNTER + (
    "    @api.on('project_trust')\n"
    "    def trust(event, ctx):\n"
    "        if not ctx.has_ui:\n"
    "            return {'trusted': 'undecided'}\n"
    "        choice = ctx.ui.select('Hook trust?', ['yes', 'no'])\n"
    "        return {'trusted': choice or 'no', 'remember': True}\n"
)


def activations(root: Path) -> int:
    path = root / "activations.txt"
    return len(path.read_text().splitlines()) if path.exists() else 0


def trust_file(config: Path) -> dict:
    path = config / "trust.json"
    return json.loads(path.read_text()) if path.exists() else {}


# -- one activation (in process) --------------------------------------------------


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A workspace with protected resources, trusted by the global default;
    a global extension that counts its activations."""
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))
    monkeypatch.setenv("PIPY_TEST_ACTIVATIONS", str(tmp_path / "activations.txt"))
    monkeypatch.setenv(ENV, "1")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    config = tmp_path / "PIPY_CONFIG_HOME"
    (config / "extensions").mkdir(parents=True)
    (config / "extensions" / "count.py").write_text(COUNTER)
    (config / "settings.json").write_text(json.dumps({"defaultProjectTrust": "always"}))
    (tmp_path / "work" / ".pipy").mkdir(parents=True)
    (tmp_path / "work" / ".pipy" / "settings.json").write_text("{}")
    wire = Wire()
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", lambda *_a, **_k: profile(tmp_path, wire)
    )
    return tmp_path


def stores(root: Path) -> list[Path]:
    return sorted((root / "sessions").rglob("*.sqlite"))


class _Stdin(io.StringIO):
    def __init__(self, tty: bool) -> None:
        super().__init__("")
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def main(monkeypatch, root: Path, *argv: str, tty: bool = False) -> tuple[int, str]:
    err = io.StringIO()
    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stdin", _Stdin(tty))
    code = cli.main([*argv, "--no-tools", "--cwd", str(root / "work")])
    return code, err.getvalue()


@pytest.mark.parametrize(
    "argv",
    [
        ("-p", "hi"),
        ("-p", "--no-session", "hi"),
        ("--mode", "json", "hi"),
        ("--mode", "json", "--no-session", "hi"),
    ],
    ids=["print-sqlite", "print-memory", "json-sqlite", "json-memory"],
)
def test_a_headless_route_activates_the_global_extensions_once(root, monkeypatch, argv):
    code, err = main(monkeypatch, root, *argv)
    assert code == 0, err
    assert activations(root) == 1
    assert len(stores(root)) == (0 if "--no-session" in argv else 1)


@pytest.fixture
def terminal(monkeypatch):
    """The durable terminal's driver replaced by one that opens the binding
    and closes it again."""
    driven = []

    def drive(binding, *, initial=None, failure=None):
        async def open_and_close():
            product, _host = await binding.open(lambda _line: None)
            await product.close()

        asyncio.run(asyncio.wait_for(open_and_close(), 30))
        driven.append(binding)
        return 0

    def ordinary(args):
        raise AssertionError("the ordinary TUI was reached")

    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", lambda: True)
    monkeypatch.setattr(ordinary_selection, "_stderr_is_tty", lambda: True)
    monkeypatch.setattr(durable_tui, "run_terminal", drive)
    monkeypatch.setattr(cli, "_resolve_native_startup_session", ordinary)
    return driven


@pytest.mark.parametrize("memory", [False, True], ids=["sqlite", "memory"])
def test_the_terminal_activates_the_global_extensions_once(
    root, monkeypatch, terminal, memory
):
    argv = ("--no-session",) if memory else ()
    code, err = main(monkeypatch, root, *argv, tty=True)
    assert code == 0, err
    (binding,) = terminal
    assert binding.settings is not None and binding.settings.project_trusted
    assert activations(root) == 1
    assert len(stores(root)) == (0 if memory else 1)
    if not memory:
        # Reopened: the same decision, one activation again.
        code, err = main(monkeypatch, root, "-c", tty=True)
        assert code == 0, err
        assert activations(root) == 2 and len(stores(root)) == 1


def test_rpc_activates_the_global_extensions_once(root, monkeypatch):
    from test_durable_rpc import profile as rpc_profile
    from test_ordinary_rpc import Ordinary, ask, ends
    from tool_support import CountedWire

    wire = CountedWire(root, ())
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", lambda *_a, **_k: rpc_profile(root, wire)
    )
    rpc = Ordinary(
        root,
        "--mode",
        "rpc",
        "--native-provider",
        "openai",
        "--native-model",
        "gpt-test",
        "--no-tools",
        "--no-session",
    )
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "go"})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    assert activations(root) == 1


def test_a_refusal_after_the_decision_writes_no_store_and_activates_once(
    root, monkeypatch, terminal
):
    """A refusal of the binding after trust is resolved (an extension
    provider of the session's provider that does not list its model;
    every hook event binds since DE44ze) leaves no store and
    disposes the decision's batch."""
    (root / "PIPY_CONFIG_HOME" / "extensions" / "hooked.py").write_text(
        "from pipy_harness.extensions import ExtensionProvider\n"
        "def activate(api):\n"
        "    api.register_provider(ExtensionProvider(\n"
        "        name='openai', default_model='m', models=('m',),\n"
        "        factory=lambda ctx: None))\n"
    )
    code, err = main(monkeypatch, root, tty=True)
    assert code == 2 and "extension_providers" in err
    assert terminal == [] and stores(root) == []
    assert activations(root) == 1


# -- the real terminal (PTY) -------------------------------------------------------


@pytest.fixture
def pty_root(tmp_path):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    workspace = tmp_path / "work"
    (workspace / ".pipy").mkdir(parents=True)
    (workspace / ".pipy" / "APPEND_SYSTEM.md").write_text(MARKER + "\n")
    return tmp_path, workspace


def child(root: Path, workspace: Path, *argv: str, base=("--no-tools", "-ne")):
    return TuiChild(
        PROGRAM,
        root,
        PIPY_TEST_ARGV=json.dumps([*argv, *base]),
        PIPY_TEST_WORKSPACE=str(workspace),
        PIPY_DURABLE_DEFAULT="1",
        PIPY_TEST_ACTIVATIONS=str(root / "activations.txt"),
    )


def marked(body: dict) -> bool:
    return MARKER in json.dumps(body)


def test_the_startup_question_is_asked_answered_and_kept_on_reopen(pty_root):
    """SQLite: the ordinary startup question before the durable terminal
    paints; ``Trust`` is saved and the project's prompt is sent; ``-c``
    reopens under the saved decision without asking."""
    root, workspace = pty_root
    first = child(root, workspace)
    try:
        assert first.event()["event"] == "launch"
        first.ready_after(b"Trust project folder?")
        first.type("\r")
        opened = first.ready_after(b"(new store)")
        first.type("prompt A\r")
        first.ready_after(b"answer-for A", after=opened)
        first.type("\x04")
        assert first.exited() == 0
        lines = screen_rows(first)
    finally:
        first.close()
    assert not any("not trusted" in line for line in lines)
    assert trust_file(root / "config") == {str(workspace.resolve()): True}
    (body,) = provider_bodies(root)
    assert marked(body)

    second = child(root, workspace, "-c")
    try:
        assert second.event()["event"] == "launch"
        answered = second.ready_after(b"answer-for A")
        second.type("prompt B\r")
        second.ready_after(b"answer-for B", after=answered)
        second.type("\x04")
        assert second.exited() == 0
        captured = second.captured()
        lines = screen_rows(second)
    finally:
        second.close()
    assert b"Trust project folder?" not in captured
    once(lines, "answer-for A")
    once(lines, "answer-for B")
    assert [marked(body) for body in provider_bodies(root)] == [True, True]


def test_do_not_trust_warns_and_trust_saves_for_the_next_start(pty_root):
    """Memory: ``Do not trust`` keeps the project's resources out and shows
    the ordinary warning; ``/trust`` saves a decision for the next start
    (this lifetime stays untrusted, as in the ordinary TUI)."""
    root, workspace = pty_root
    run = child(root, workspace, "--no-session")
    try:
        assert run.event()["event"] == "launch"
        run.ready_after(b"Trust project folder?")
        run.type("\x1b[B\x1b[B\x1b[B\r")
        warned = run.ready_after(b"This project is not trusted")
        run.type("prompt A\r")
        answered = run.ready_after(b"answer-for A", after=warned)
        assert trust_file(root / "config") == {str(workspace.resolve()): False}
        run.type("/trust\r")
        run.ready_after(b"Project trust", after=answered)
        run.type("\x1b[A\x1b[A\r")
        saved = run.ready_after(b"saved trust decision: trusted", after=answered)
        run.type("prompt B\r")
        run.ready_after(b"answer-for B", after=saved)
        run.type("\x04")
        assert run.exited() == 0
        lines = screen_rows(run)
    finally:
        run.close()
    once(lines, "This project is not trusted")
    assert trust_file(root / "config") == {str(workspace.resolve()): True}
    assert [marked(body) for body in provider_bodies(root)] == [False, False]
    assert not list((root / "state").rglob("*.sqlite"))


def test_a_project_trust_hook_asks_on_the_terminal_once_activated(pty_root):
    """A global extension's ``project_trust`` hook runs with the terminal's
    UI (its question is shown and answered), its remembered decision is
    saved, and the extension activates once for the whole start."""
    root, workspace = pty_root
    (root / "config" / "extensions").mkdir()
    (root / "config" / "extensions" / "asking.py").write_text(ASKING)
    (root / "config" / "settings.json").write_text(
        json.dumps({"defaultProjectTrust": "never"})
    )
    run = child(root, workspace, base=("--no-tools",))
    try:
        assert run.event()["event"] == "launch"
        run.ready_after(b"Hook trust?")
        run.type("\r")
        opened = run.ready_after(b"(new store)")
        run.type("prompt A\r")
        run.ready_after(b"answer-for A", after=opened)
        run.type("\x04")
        assert run.exited() == 0
        captured = run.captured()
    finally:
        run.close()
    assert b"Trust project folder?" not in captured
    assert trust_file(root / "config") == {str(workspace.resolve()): True}
    (body,) = provider_bodies(root)
    assert marked(body)
    assert activations(root) == 1


def test_a_redirected_stdout_gives_the_hooks_no_ui(root, monkeypatch, terminal):
    """The question and the hooks' dialogs are drawn on stdout. With stdout
    redirected (the durable terminal paints on stderr) the startup check
    fails, so the hooks run without a UI and nothing is asked, as on a
    headless start (review rounds 1–2: a guard, not a repair)."""
    monkeypatch.setattr(cli, "_startup_stdin_is_tty", STARTUP_CHECK)
    (root / "PIPY_CONFIG_HOME" / "extensions" / "seen.py").write_text(
        "import os\n"
        "def activate(api):\n"
        "    @api.on('project_trust')\n"
        "    def trust(event, ctx):\n"
        "        with open(os.environ['PIPY_TEST_ACTIVATIONS'] + '.ui', 'a') as f:\n"
        "            f.write(f'{ctx.has_ui}\\n')\n"
        "        return {'trusted': 'undecided'}\n"
    )
    code, err = main(monkeypatch, root, tty=True)
    assert code == 0, err
    assert (root / "activations.txt.ui").read_text() == "False\n"
    (binding,) = terminal
    assert binding.settings is not None and binding.settings.project_trusted
    assert activations(root) == 1
