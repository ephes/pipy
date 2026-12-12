"""DE44za: extension renderers and providers on the ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the durable terminal and its line mode draw
the calls of extension tools with the renderers the ordinary session draws
stored calls with (its published lookup: the extension tools' own
``render_call``/``render_result``, the resolvers extensions registered with
``register_tool_renderer``, the MCP tools' titles). A provider an activated
extension registers hides the built-in provider of the same name in the
ordinary catalog (``ProviderCatalogState``), so the ordinary session would
send the route's model to the extension; a durable route whose model is of
such a provider refuses ``extension_providers`` by name before any store
write instead of sending it to the built-in wire. The workspace is
``test_ordinary_extension_hooks``'s (a global extension ``greet``, the stdio
MCP server ``srv``) with one more global extension, ``paint``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_host_agent import greeted
from test_ordinary_extension_catalog import ENV, run, session_files, stores
from test_ordinary_extension_hooks import requests, use_wire

PAINT = r"""
from pipy_harness.extensions import (
    ExtensionTool, ToolRenderers, ToolResult, lines_component,
)
def activate(api):
    def resolve(name, following):
        if name != 'greet':
            return following()
        return ToolRenderers(
            render_call=lambda ctx: lines_component(['PAINTED CALL ' + ctx.tool_name]),
            render_result=lambda ctx: lines_component(['PAINTED RESULT ' + ctx.content]),
        )
    api.register_tool_renderer(resolve)
    api.register_tool(ExtensionTool(
        name='brush', description='Brush',
        input_schema={'type': 'object', 'properties': {'x': {'type': 'integer'}}},
        handler=lambda ctx, arguments: ToolResult('brushed'),
        render_call=lambda ctx: lines_component(['OWN CALL ' + ctx.tool_name]),
        render_result=lambda ctx: lines_component(['OWN RESULT ' + ctx.content]),
    ))
"""

PROVIDER = r"""
from pipy_harness.extensions import ExtensionProvider
def activate(api):
    api.register_provider(ExtensionProvider(
        name=__NAME__, default_model='m', models=('m',),
        factory=lambda ctx: None,
    ))
    __UNREGISTER__
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_hooks``'s workspace."""
    from test_host_agent import workspace as host_workspace
    from test_ordinary_extension_catalog import _auto_codemode

    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    # ``test_ordinary_rpc.use_wire`` replaces both profile builders; restore
    # them after each test, or later tests in the worker keep the fixture wire.
    from pipy_harness import durable_cli, headless_durable

    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    (tmp_path / "work").mkdir()
    return tmp_path


def _extension(root: Path, name: str, source: str) -> None:
    (root / "PIPY_CONFIG_HOME" / "extensions" / f"{name}.py").write_text(
        source, encoding="utf-8"
    )


def _no_editor(monkeypatch) -> None:
    from pipy_harness import durable_tui

    def editor(*_args, **_kwargs):
        raise AssertionError("the terminal editor was driven")

    monkeypatch.setattr(durable_tui, "run_terminal", editor)


def _lines(monkeypatch, root, text, *argv):
    from pipy_harness import cli

    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    code = cli.main(
        [*argv, "--input-runtime", "plain", "--no-mcp", "--cwd", str(root / "work")]
    )
    return code, out.getvalue() + err.getvalue()


# -- renderers -------------------------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_line_mode_draws_extension_tool_renderers(root, monkeypatch, flags):
    """A resolver's renderers draw ``greet``'s call and result, ``brush``'s
    own renderers its call and result; each tool ran once."""
    _extension(root, "paint", PAINT)
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    use_wire(root, monkeypatch, calls=("greet", "brush"))
    code, shown = _lines(monkeypatch, root, "hello\n", *flags)
    assert code == 0, shown
    for row in (
        "PAINTED CALL greet",
        "PAINTED RESULT greeted",
        "OWN CALL brush",
        "OWN RESULT brushed",
    ):
        assert shown.count(row) == 1, (row, shown)
    assert greeted(root) == [{"x": 1}] and len(requests(root)) == 2
    assert (session_files(root) == []) == bool(flags)


def test_the_terminal_draws_a_reopened_store_with_extension_tool_renderers(
    root, monkeypatch
):
    """The editor's renderer gets the same lookup: reopening the store the
    line mode wrote paints its stored calls with the extensions' renderers
    (restored history; nothing runs again)."""
    from test_tui_transcript import Terminal

    from pipy_harness import durable_tui
    from pipy_harness.durable_sync_api import _LoopOwner
    from pipy_harness.native.extension_chrome_state import ExtensionChromeState

    _extension(root, "paint", PAINT)
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(root, monkeypatch, calls=("greet", "brush"))
    code, shown = _lines(monkeypatch, root, "hello\n")
    assert code == 0, shown
    (store,) = stores(root)
    wire.names = ()
    painted: list[str] = []

    def editor(binding, **_kwargs):
        terminal = Terminal(root)
        components = SimpleNamespace(
            transcript=terminal.transcript,
            chrome=SimpleNamespace(record=ExtensionChromeState()),
            screen=SimpleNamespace(render_inputs=terminal.inputs),
            pending_messages=SimpleNamespace(show=lambda _queued: None),
        )
        worker = _LoopOwner(name="test-durable-paint")
        try:
            session = durable_tui.DurableTerminalSession(
                binding, SimpleNamespace(components=components), worker
            )
            worker.schedule(session._connect).result()
            worker.schedule(session._disconnect).result()
        finally:
            worker.stop()
        painted.extend(
            line
            for _kind, lines in terminal.transcript.history_blocks
            for line in lines
        )
        return 0

    monkeypatch.setattr(durable_tui, "run_terminal", editor)
    from pipy_harness import tui_durable

    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    code, streams = run(monkeypatch, root, "-c", "--no-mcp")
    assert code == 0, streams.stderr
    text = "\n".join(str(line) for line in painted)
    for row in ("PAINTED CALL greet", "PAINTED RESULT greeted", "OWN CALL brush"):
        assert row in text, (row, text)
    assert greeted(root) == [{"x": 1}] and len(requests(root)) == 2
    assert stores(root) == [store]


# -- providers -------------------------------------------------------------------


def _provider(root: Path, name: str, unregister: str | None = None) -> None:
    _extension(
        root,
        "models",
        PROVIDER.replace("__NAME__", repr(name)).replace(
            "__UNREGISTER__",
            "" if unregister is None else f"api.unregister_provider({unregister!r})",
        ),
    )


@pytest.mark.parametrize("name", ["openai", "OpenAI"])
@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]], ids=["print", "json"])
def test_an_extension_provider_of_the_model_refuses_before_any_file(
    root, monkeypatch, name, mode
):
    """The ordinary catalog hides the built-in ``openai`` rows behind the
    extension's (case-insensitively): the durable route refuses instead of
    sending the model to the built-in wire, before ``session_start``."""
    from test_ordinary_extension_events import EVENTS, logged

    _provider(root, name)
    _extension(root, "events", EVENTS.replace("__ROOT__", repr(str(root))))
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, *mode, "hello")
    assert code == 2, streams.stderr
    assert "extension_providers is not supported" in streams.stderr
    assert "openai" in streams.stderr.lower()
    assert streams.stdout == "" and session_files(root) == []
    assert wire.calls == [] and logged(root) == []


def test_another_or_unregistered_extension_provider_still_runs(root, monkeypatch):
    """A provider of another name leaves the built-in ``openai`` rows (the
    route runs); one the extension registers and unregisters again hides
    nothing."""
    _provider(root, "elsewhere")
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "hello")
    assert code == 0, streams.stderr
    _provider(root, "openai", unregister="openai")
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "again")
    assert code == 0, streams.stderr
    assert len(requests(root)) == 2


def test_the_terminal_and_rpc_refuse_an_extension_provider_of_the_model(
    root, monkeypatch
):
    from test_ordinary_rpc import parse

    from pipy_harness import rpc_durable
    from pipy_harness.product_durable import DurableOrdinaryUnsupported

    _provider(root, "openai")
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    use_wire(root, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, root, "hello\n")
    assert code == 2, shown
    assert "extension_providers is not supported" in shown
    assert session_files(root) == []
    from test_ordinary_rpc import use_wire as use_rpc_wire
    from tool_support import CountedWire

    from pipy_harness import headless_durable

    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    wire = CountedWire(root, ())
    use_rpc_wire(wire, root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    with pytest.raises(DurableOrdinaryUnsupported) as refused:
        rpc_durable.run_if_durable(
            parse(root, *argv, "--no-mcp"),
            None,
            stdin=io.StringIO(""),
            stdout_buffer=io.BytesIO(),
            error_stream=io.StringIO(),
        )
    assert refused.value.capability == "extension_providers"
    assert session_files(root) == [] and wire.calls == []


def test_rpc_set_model_refuses_an_extension_provider(root, monkeypatch):
    """Another provider an extension registers: ``set_model`` to one of its
    built-in rows refuses (and ``cycle_model`` skips them), as the ordinary
    catalog has the extension's models in their place."""
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask

    from pipy_harness.native.catalog_state import ProviderCatalogState

    other = next(
        s for s in ProviderCatalogState(env={}).get_all() if s.provider_name != "openai"
    )
    _provider(root, other.provider_name)
    monkeypatch.setenv(other.provider_name.upper() + "_API_KEY", "fixture")
    rpc, wire = _rpc(root, monkeypatch)
    try:
        chosen = ask(
            rpc,
            {
                "id": "s",
                "type": "set_model",
                "provider": other.provider_name,
                "modelId": other.model_id,
            },
        )
        assert not chosen["success"], chosen
        state = ask(rpc, {"id": "g", "type": "get_state"})["data"]
        assert state["model"]["provider"] == "openai"
    finally:
        assert rpc.close() == 0
    assert wire.calls == []


def test_the_sdk_refuses_an_extension_provider_of_the_model(root, monkeypatch):
    from test_ordinary_extension_catalog import profile
    from tool_support import CountedWire

    from pipy_harness import sdk
    from pipy_harness.product_durable import DurableOrdinaryUnsupported

    _provider(root, "openai")
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with pytest.raises(DurableOrdinaryUnsupported, match="extension_providers"):
        sdk.create_product_session(
            workspace=root / "work", provider=profile(root, wire)
        )
    assert session_files(root) == [] and wire.calls == []


# -- /mcp --------------------------------------------------------------------------


def _status_lines(text: str) -> list[str]:
    """The ``/mcp`` status lines of the workspace's one server ``srv``."""
    return [line for line in text.splitlines() if line.lstrip().startswith("srv:")]


@pytest.mark.parametrize("line", ["/mcp", "/mcp what is this"])
@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]], ids=["print", "json"])
def test_print_and_json_run_mcp_as_the_ordinary_prompt_mode(
    root, monkeypatch, mode, line
):
    """The status and the usage run as the ordinary prompt mode runs them
    (their notices have no UI there and are dropped): no run and no input,
    as for an extension command (DE44v: print writes nothing on stdout,
    JSON only its session line)."""
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, *mode, line)
    assert code == 0, streams.stderr
    assert "commands is not supported" not in streams.stderr
    lines = [json.loads(row)["type"] for row in streams.stdout.splitlines()]
    assert lines == ([] if mode == ["-p"] else ["session"])
    assert wire.calls == [] and greeted(root) == []


@pytest.mark.parametrize("line", ["/mcp reconnect srv", "/mcp logout", "/mcp login x"])
@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]], ids=["print", "json"])
def test_a_changing_mcp_form_refuses_before_any_file(root, monkeypatch, mode, line):
    """``login``, ``logout`` and ``reconnect`` change a server or its
    credentials: print and JSON would change them before the store opened
    (and a store that then fails would leave them changed), so they refuse
    ``commands`` before any file and before the MCP command runs (review
    round 1)."""
    from pipy_harness.native.mcp.commands import McpCommand

    ran: list[str] = []
    real = McpCommand.run
    monkeypatch.setattr(
        McpCommand, "run", lambda self, args: ran.append(args) or real(self, args)
    )
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, *mode, line)
    assert code == 2 and "commands is not supported" in streams.stderr
    assert session_files(root) == [] and wire.calls == []
    assert ran == []
    # The same route runs the status through the same command.
    code, streams = run(monkeypatch, root, *mode, "/mcp")
    assert code == 0, streams.stderr
    assert ran == [""]


def test_the_line_mode_runs_a_template_named_mcp_first(root, monkeypatch):
    """A prompt template of the name comes before ``/mcp``, as in the
    ordinary typed-line dispatch (review round 1): its expansion is sent."""
    template = root / "mcp.md"
    template.write_text("---\ndescription: M\n---\nTemplate text.\n")
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    use_wire(root, monkeypatch, calls=())
    from pipy_harness import cli

    err = io.StringIO()
    monkeypatch.setattr("sys.stdout", io.StringIO())
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", io.StringIO("/mcp\n"))
    argv = ["--input-runtime", "plain", "--prompt-template", str(template)]
    code = cli.main([*argv, "--cwd", str(root / "work")])
    shown = err.getvalue()
    assert code == 0, shown
    assert "srv: connected" not in shown
    (body,) = requests(root)
    users = [m["content"] for m in body["messages"] if m["role"] == "user"]
    assert [u.strip() for u in users] == ["Template text."]


def test_the_terminal_keeps_the_title_of_an_excluded_mcp_tool(root, monkeypatch):
    """The MCP titles come from every tool the servers published, also one
    the selection excludes: a stored call to it keeps its title (review
    round 1), as the ordinary ``mcp_tool_labels``."""
    from test_host_agent import workspace as host_workspace

    from pipy_harness import durable_tui, tui_durable
    from pipy_harness.native.tool_renderer_lookup import McpToolRows

    host_workspace(root, exposures={"get-data": "direct"})
    monkeypatch.setenv(ENV, "1")
    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    use_wire(root, monkeypatch, calls=())
    found: list[object] = []

    def editor(binding, **_kwargs):
        found.append(binding.renderers.resolve("mcp__srv__get_data"))
        return 0

    monkeypatch.setattr(durable_tui, "run_terminal", editor)
    code, streams = run(
        monkeypatch, root, "--exclude-tools", "mcp__srv__get_data", "--no-session"
    )
    assert code == 0, streams.stderr
    (rows,) = found
    assert isinstance(rows, McpToolRows) and rows.label == "srv/get-data"


def test_the_line_mode_shows_the_ordinary_mcp_status(root, monkeypatch):
    """``/mcp`` in line mode shows the ordinary status notice (the ordinary
    line mode's, with the same server); a form that changes a server still
    refuses ``commands`` (its tools would change in the running lifetime);
    nothing is sent or stored."""
    _no_editor(monkeypatch)
    from pipy_harness import cli

    def lines(text: str) -> tuple[int, str]:
        err = io.StringIO()
        monkeypatch.setattr("sys.stdout", io.StringIO())
        monkeypatch.setattr("sys.stderr", err)
        monkeypatch.setattr("sys.stdin", io.StringIO(text))
        code = cli.main(["--input-runtime", "plain", "--cwd", str(root / "work")])
        return code, err.getvalue()

    # The ordinary line mode (the ordinary loop, no provider call: only a
    # command is typed).
    code, ordinary = lines("/mcp\n")
    assert code == 0, ordinary
    expected = _status_lines(ordinary)
    assert expected and "connected" in expected[0], ordinary
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, shown = lines("/mcp\n/mcp reconnect srv\n")
    assert code == 0, shown
    # The ordinary line mode echoes the typed command line first; the
    # durable one starts the notice on the input prompt's line (DE44w).
    assert [line.strip() for line in _status_lines(shown)] == expected
    # The reconnect is refused with the terminal's notice for a command it
    # does not run, after the status.
    status = shown.index("srv: connected")
    assert shown.index("are not available in the durable TUI yet") > status
    # The positional prompt is a typed line: the status, as the ordinary
    # line mode shows it.
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    err = io.StringIO()
    monkeypatch.setattr("sys.stderr", err)
    code = cli.main(
        ["--input-runtime", "plain", "--cwd", str(root / "work"), "-c", "/mcp"]
    )
    assert code == 0, err.getvalue()
    assert [line.strip() for line in _status_lines(err.getvalue())] == expected
    assert wire.calls == []


def test_rpc_still_refuses_mcp(root, monkeypatch):
    """RPC's ordinary ``/mcp`` notices are ``extension_ui_request`` records,
    which the durable RPC does not write (its notices go to stderr): still
    ``commands``."""
    from test_ordinary_rpc import Ordinary, ask
    from test_ordinary_rpc import use_wire as use_rpc_wire
    from tool_support import CountedWire

    from pipy_harness import headless_durable

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    wire = CountedWire(root, ())
    use_rpc_wire(wire, root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    rpc = Ordinary(root, *argv)
    try:
        response = ask(rpc, {"id": "m", "type": "prompt", "message": "/mcp"})
        assert not response["success"] and "commands" in response["error"]
    finally:
        assert rpc.close() == 0
    assert wire.calls == []
