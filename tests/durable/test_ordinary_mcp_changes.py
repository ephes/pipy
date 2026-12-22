"""DE44zh: ``/mcp`` and its changing forms on the ordinary durable routes.

The ordinary ``/mcp`` (``repl/wiring._mcp_command``) runs ``McpCommand``
over the session's MCP manager; ``login``, ``logout`` and ``reconnect``
change a server, and the ordinary session offers the changed tools from its
next turn. Under ``PIPY_DURABLE_DEFAULT=1`` the line mode, the editor (the
manager view), RPC (the ``extension_ui_request`` dialogs) and the SDK run
the same command over the bound manager, and the catalog is bound again
within the route's lifetime: the next run boundary takes it as an open
with it would (DE44p), a run in progress keeps the catalog it started with.
Print and JSON still refuse a changing form (nothing in their lifetime
follows it). The workspace is ``test_ordinary_extension_hooks``'s (a
global extension ``greet``, the stdio MCP server ``srv``); a reconnect
restarts ``srv``, which then lists a tool ``fresh`` the scenario gained.
"""

from __future__ import annotations

import asyncio
import io
import json
import signal
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlite_child_support import Child
from test_host_agent import SCHEMA, greeted, server_calls
from test_ordinary_extension_catalog import (
    ENV,
    SUPPORT,
    profile,
    run,
    stores,
    use_wire,
)
from test_ordinary_extension_hooks import requests
from tool_support import CountedWire

from pipy_harness import cli, sdk

FRESH = "mcp__srv__fresh"


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_hooks``'s workspace."""
    from test_host_agent import workspace as host_workspace
    from test_ordinary_extension_catalog import _auto_codemode

    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "XDG_STATE_HOME"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    from pipy_harness import durable_cli, ordinary_startup

    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", ordinary_startup.startup_profile
    )
    (tmp_path / "work").mkdir()
    return tmp_path


def add_tool(root: Path, name: str = "fresh") -> None:
    """``srv`` lists ``name`` from its next start (a reconnect)."""
    path = root / "srv-scenario.json"
    data = json.loads(path.read_text())
    data["tools"].append(
        {"name": name, "description": name.title(), "inputSchema": SCHEMA}
    )
    path.write_text(json.dumps(data))


def offered(body: dict) -> list[str]:
    return sorted(t["function"]["name"] for t in body.get("tools", []))


class Typed(io.StringIO):
    """Typed lines; ``before`` runs as the first ``/mcp`` line is read."""

    def __init__(self, text: str, before) -> None:
        super().__init__(text)
        self._before = before

    def readline(self, *args):  # type: ignore[override]
        line = super().readline(*args)
        if line.startswith("/mcp") and self._before is not None:
            before, self._before = self._before, None
            before()
        return line

    def isatty(self) -> bool:
        return False


def _no_editor(monkeypatch) -> None:
    from pipy_harness import durable_tui

    def editor(*_args, **_kwargs):
        raise AssertionError("the terminal editor was driven")

    monkeypatch.setattr(durable_tui, "run_terminal", editor)


def lines(monkeypatch, root, typed, *argv) -> tuple[int, str]:
    err = io.StringIO()
    monkeypatch.setattr("sys.stdout", io.StringIO())
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", typed)
    code = cli.main(["--input-runtime", "plain", *argv, "--cwd", str(root / "work")])
    return code, err.getvalue()


def header(store: Path, root: Path) -> dict:
    """The store's header, read passively."""
    import asyncio

    async def read():
        product = await sdk.open_durable_product_session(store, workspace=root / "work")
        try:
            return product._header()
        finally:
            await product.close()

    return asyncio.run(asyncio.wait_for(read(), 60))


# -- line mode: Memory, SQLite and the reopened store -------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_line_mode_takes_a_reconnected_server_at_the_next_run(
    root, monkeypatch, flags
):
    """``/mcp reconnect srv`` runs as the ordinary line mode runs it (its
    notice), and the next run offers the tool the restarted server lists;
    the first run's catalog stays its own. A reopened store offers the
    same and writes no further binding."""
    _no_editor(monkeypatch)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    typed = Typed("first\n/mcp reconnect srv\nsecond\n", lambda: add_tool(root))
    code, shown = lines(monkeypatch, root, typed, *flags)
    assert code == 0, shown
    assert 'Reconnected to MCP server "srv"' in shown
    assert "not available in the durable TUI" not in shown
    first, second = requests(root)
    assert FRESH not in offered(first)
    assert offered(second) == sorted([*offered(first), FRESH])
    if flags:
        return
    (store,) = stores(root)
    value = header(store, root)
    assert any("fresh" in name for name in value["tools"]["tools"])
    # The first run was seeded from the template the rebinding replaced.
    assert len(value["bindings"]) == 1
    code, shown = lines(monkeypatch, root, Typed("third\n", None), "-c")
    assert code == 0, shown
    assert offered(requests(root)[-1]) == offered(second)
    assert header(store, root)["bindings"] == value["bindings"]


@pytest.mark.parametrize("line", ["/mcp logout srv", "/mcp login srv"])
def test_the_line_mode_runs_the_sign_in_forms_as_the_ordinary_one(
    root, monkeypatch, line
):
    """``logout`` and ``login`` in a workspace without an OAuth server answer
    with the ordinary notice instead of the terminal's refusal; nothing
    changes, so the next run offers what the first did."""
    _no_editor(monkeypatch)

    def shown_by(typed: str) -> str:
        code, shown = lines(monkeypatch, root, Typed(typed, None), "--no-session")
        assert code == 0, shown
        return shown

    # The ordinary line mode (only a command: no provider call).
    ordinary = shown_by(line + "\n")
    expected = [s for s in ordinary.splitlines() if "OAuth" in s]
    assert expected, ordinary
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    shown = shown_by(f"first\n{line}\nsecond\n")
    assert "not available in the durable TUI" not in shown
    for row in expected:
        assert row.strip() in shown
    first, second = requests(root)
    assert offered(first) == offered(second)


def test_an_unknown_extension_flag_starts_no_server(root, monkeypatch):
    """An unknown extension flag refuses (status 2) before the MCP server
    starts, as the ordinary startup refuses it (review round 1: the
    rebinding's split must keep that order)."""
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "--nope", "x")
    assert code == 2 and "nope" in streams.stderr
    assert not (root / "srv-record.jsonl").exists()
    assert requests(root) == []


# -- the editor: the manager view ---------------------------------------------------


class Scripted:
    """The manager view's screens (``McpUi``): each menu is answered with
    the next of ``choices`` (``None`` goes back, as the cancel key)."""

    def __init__(self, choices: list[str | None]) -> None:
        self.choices = choices
        self.titles: list[str] = []
        self.closed = False

    def menu(self, build, on_choice, *, live=False) -> None:
        self.titles.append(build().title)
        on_choice(self.choices.pop(0))

    def status(self, title, message, on_cancel=None) -> None:
        pass

    def redirect_url(self, title, authorization_url, on_answer) -> None:
        on_answer(None)

    def refresh(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_editor_manager_view_reconnects_for_the_next_run(root, monkeypatch, flags):
    """A bare ``/mcp`` opens the ordinary manager view
    (``terminal_manager_view`` over the editor's modals); its reconnect of
    ``srv`` runs in the background as the ordinary view's, and the next run
    offers the restarted server's tools. The editor's own ``_mcp_ui`` drives
    the view; the session is the line mode's (the same
    ``DurableTerminalSession``), so no PTY is needed."""
    import time

    from pipy_harness import durable_line, durable_tui
    from pipy_harness.native.mcp.manager_menus import ACTION_RECONNECT

    views: list[Scripted] = []

    def run_mcp_manager(start, *, copy):
        view = Scripted(["srv", ACTION_RECONNECT, None, None])
        views.append(view)
        flow = start(view)
        assert view.closed
        # The reconnect the view left running ends before the next line.
        deadline = time.monotonic() + 30
        while not flow._actions.take_finished():
            assert time.monotonic() < deadline
            time.sleep(0.05)
        flow.stop()

    modals = SimpleNamespace(
        run_mcp_manager=run_mcp_manager,
        run_extension_select=lambda _title, _options: None,
    )
    ui = SimpleNamespace(components=SimpleNamespace(modals=modals))
    monkeypatch.setattr(
        durable_line.DurableLineSession,
        "_mcp_ui",
        lambda _self: durable_tui.DurableTerminalSession._mcp_ui(
            SimpleNamespace(_ui=ui)  # type: ignore[arg-type]
        ),
    )
    _no_editor(monkeypatch)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    typed = Typed("first\n/mcp\nsecond\n", lambda: add_tool(root))
    code, shown = lines(monkeypatch, root, typed, *flags)
    assert code == 0, shown
    (view,) = views
    assert view.titles[0] == view.titles[-1] and len(view.titles) == 4
    first, second = requests(root)
    assert FRESH not in offered(first)
    assert offered(second) == sorted([*offered(first), FRESH])


# -- the SDK: the ordinary SDK's requests --------------------------------------------


def _ordinary_sdk(root: Path) -> list:
    from test_ordinary_sdk import Recording

    from pipy_harness.native.mcp.options import McpOptions

    ordinary = Recording()
    with sdk.create_product_session(
        workspace=root / "work", provider=ordinary, mcp=McpOptions()
    ) as session:
        session.submit("first")
        add_tool(root)
        session.submit("/mcp reconnect srv")
        session.submit("second")
    return list(ordinary.requests)


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_the_sdk_takes_a_reconnected_server_as_the_ordinary_sdk(
    root, monkeypatch, kind
):
    """An SDK prompt ``/mcp reconnect srv`` runs the ordinary command (its
    notice a diagnostic, nothing admitted) and the next run offers what the
    ordinary SDK's next request offers, on Memory and on a SQLite store
    print created, reopened by the SDK."""
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.agent.system_messages import tool_declaration
    from pipy_harness.native.mcp.options import McpOptions

    ordinary = _ordinary_sdk(root)
    expected = [sorted(t.name for t in r.available_tools) for r in ordinary]
    assert FRESH in expected[1] and FRESH not in expected[0]
    scenario = root / "srv-scenario.json"
    data = json.loads(scenario.read_text())
    data["tools"] = [t for t in data["tools"] if t["name"] != "fresh"]
    scenario.write_text(json.dumps(data))
    monkeypatch.setenv(ENV, "1")
    diagnostics: list[str] = []
    wire = CountedWire(root, ())
    if kind == "memory":
        seen = record_requests(monkeypatch)
        context = sdk.create_product_session(
            workspace=root / "work",
            provider=profile(root, wire),
            mcp=McpOptions(),
            diagnostic_sink=diagnostics.append,
        )
        with context as session:
            session.submit("first")
            add_tool(root)
            handled = session.submit("/mcp reconnect srv")
            session.submit("second")
    else:
        use_wire(root, monkeypatch, calls=())
        code, streams = run(monkeypatch, root, "-p", "first")
        assert code == 0, streams.stderr
        (store,) = stores(root)
        seen = record_requests(monkeypatch)
        add_tool(root)
        context = sdk.open_product_session(
            workspace=root / "work",
            session_path=store,
            provider=profile(root, wire),
            mcp=McpOptions(),
            diagnostic_sink=diagnostics.append,
        )
        with context as session:
            session.submit("/mcp")
            handled = session.submit("/mcp reconnect srv")
            session.submit("second")
    # Nothing is admitted for ``/mcp``: one request per other prompt.
    assert handled.user_turn_count == 1
    actual = [sorted(t.name for t in r.available_tools) for r in seen]
    assert len(actual) == (2 if kind == "memory" else 1)
    assert actual[-1] == expected[1]
    assert [tool_declaration(t) for t in seen[-1].available_tools] == [
        tool_declaration(t) for t in ordinary[1].available_tools
    ]
    assert seen[-1].system_prompt == ordinary[1].system_prompt
    assert any('Reconnected to MCP server "srv"' in d for d in diagnostics)


# -- a run in progress keeps its catalog ----------------------------------------------


RUNNING_PROGRAM = r"""
import os
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1])
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from generation_support import SPEC
from test_host_agent import SCHEMA
from tool_support import CountedWire,counts
from pipy_harness import sdk
from pipy_harness.native.mcp.options import McpOptions
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
class Fresh(CountedWire):
    # Calls ``fresh`` once, when the request offers it.
    def post_json(self,url,**kwargs):
        tools=[t['function']['name'] for t in kwargs['body'].get('tools',[])]
        self.names=('mcp__srv__fresh',) if 'mcp__srv__fresh' in tools else ()
        return super().post_json(url,**kwargs)
wire=Fresh(root,())
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    if any(r['kind']=='pi.tool' and r['state']['status']=='terminal' for r in rows):
        say('fresh-ran',counts=counts(root))
        assert command()=='release'
sqlite._after_commit=committed
store=Path(sys.argv[3])
with sdk.open_product_session(workspace=root/'work',session_path=store,provider=profile,mcp=McpOptions()) as session:
    p=root/'srv-scenario.json';d=json.loads(p.read_text())
    d['tools'].append({'name':'fresh','description':'Fresh','inputSchema':SCHEMA});p.write_text(json.dumps(d))
    session.submit('/mcp reconnect srv')
    session.submit('call fresh')
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_after_the_rebound_tool_ran_recovers_it_once(root, monkeypatch):
    """The SDK reconnects ``srv`` and the next run calls the tool it gained;
    a SIGKILL right after that call's result committed, recovered by JSON in
    another process: ``fresh`` ran once, the recovered run's next request
    is sent, and two more reopens request nothing and run nothing."""
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "first")
    assert code == 0, streams.stderr
    (store,) = stores(root)
    with Child(RUNNING_PROGRAM, str(root), SUPPORT, str(store), home=root) as child:
        child.expect("fresh-ran")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert [name for name, _ in server_calls(root)] == ["fresh"]
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "after")
    assert code == 0, streams.stderr
    assert [name for name, _ in server_calls(root)] == ["fresh"]
    # The recovered run's second request, then the next input's.
    assert len(wire.calls) == 2
    assert FRESH in offered(requests(root)[-1])
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        sent = db.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        assert db.execute("SELECT COUNT(*) FROM providers").fetchone()[0] == sent
    assert len(server_calls(root)) == 1 and greeted(root) == []


# -- RPC: the ordinary dialogs ---------------------------------------------------------


def add_server(root: Path, name: str = "two") -> None:
    """A second stdio server (the fixture server with ``srv``'s tools)."""
    config = root / "PIPY_CONFIG_HOME" / "mcp.json"
    data = json.loads(config.read_text())
    entry = dict(data["mcpServers"]["srv"])
    scenario = root / f"{name}-scenario.json"
    scenario.write_text((root / "srv-scenario.json").read_text())
    entry["args"] = [*entry["args"][:-1], str(scenario)]
    data["mcpServers"][name] = entry
    config.write_text(json.dumps(data))


class Gated(CountedWire):
    """Calls ``mcp__srv__echo`` in a run's first request, and holds the
    first request of all until ``gate`` is set."""

    def __init__(self, root: Path) -> None:
        import threading

        super().__init__(root, ("mcp__srv__echo",))
        self.gate = threading.Event()
        self.entered = threading.Event()

    def post_json(self, url, **kwargs):
        if not self.entered.is_set():
            self.entered.set()
            assert self.gate.wait(30)
        return super().post_json(url, **kwargs)


def _ui(record: dict, method: str) -> bool:
    return record.get("type") == "extension_ui_request" and record["method"] == method


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_rpc_runs_mcp_with_the_ordinary_dialogs(root, monkeypatch, flags):
    """``/mcp`` answers as the ordinary RPC answers it: the status as a
    ``notify`` request before the ``handled`` response; ``/mcp reconnect``
    with two servers asks the client to choose (``select``), the choice is
    reconnected. An input or a ``compact`` sent while the dialog waits
    refuses by name (review rounds 2 and 3: no run or compaction starts
    with the catalog the form changes); the next run offers the restarted
    server's new tool."""
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness.durable_rpc import MCP_RUNNING

    add_server(root)
    monkeypatch.setenv(ENV, "1")
    wire = Gated(root)
    use_rpc_wire(wire, root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    rpc = Ordinary(root, *argv, *flags)
    try:
        rpc.send({"id": "m", "type": "prompt", "message": "/mcp"})
        records = rpc.until(lambda r: r.get("id") == "m")
        (status,) = [r for r in records if _ui(r, "notify")]
        assert status["notifyType"] == "info"
        assert status["message"].splitlines()[0].startswith("srv: connected")
        assert records[-1]["data"] == {"disposition": "handled"}
        # A run that calls ``echo`` (released at once).
        wire.gate.set()
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        rpc.until(ends(1))
        add_tool(root)
        rpc.send({"id": "r", "type": "prompt", "message": "/mcp reconnect"})
        asked = rpc.until(lambda r: _ui(r, "select"))[-1]
        assert (asked["title"], asked["options"]) == ("MCP server", ["srv", "two"])
        refused = ask(rpc, {"id": "x", "type": "prompt", "message": "meanwhile"})
        assert refused == {**refused, "success": False, "error": MCP_RUNNING}
        # Review round 3: nor is a compaction admitted meanwhile.
        refused = ask(rpc, {"id": "c", "type": "compact"})
        assert refused == {**refused, "success": False, "error": MCP_RUNNING}
        rpc.send({"type": "extension_ui_response", "id": asked["id"], "value": "srv"})
        records = rpc.until(lambda r: r.get("id") == "r")
        assert records[-1]["data"] == {"disposition": "handled"}
        (done,) = [r for r in records if _ui(r, "notify")]
        assert done["message"].startswith('Reconnected to MCP server "srv"')
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "second"})["success"]
        rpc.until(ends(1))
    finally:
        wire.gate.set()
        assert rpc.close() == 0
    bodies = requests(root)
    # The first run's two requests, then the next run's one (the wire
    # calls tools only before any result).
    assert len(bodies) == 3
    assert all(FRESH not in offered(body) for body in bodies[:2])
    assert offered(bodies[2]) == sorted([*offered(bodies[0]), FRESH])
    assert [name for name, _ in server_calls(root)] == ["echo"]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_a_changing_form_refuses_while_a_run_is_live(root, monkeypatch, flags):
    """``/mcp reconnect srv`` while a run is held refuses by name and changes
    nothing: a ``follow_up`` queued then runs at that run's boundary with
    the catalog the run started with (review rounds 1 and 2: a change during
    a run reached no run its queue started). After the run, the form runs
    and the next prompt's run offers the restarted server's tools."""
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness.ordinary_catalog import BUSY_MCP

    monkeypatch.setenv(ENV, "1")
    wire = Gated(root)
    use_rpc_wire(wire, root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    rpc = Ordinary(root, *argv, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        assert wire.entered.wait(30)
        add_tool(root)
        refused = ask(
            rpc, {"id": "r", "type": "prompt", "message": "/mcp reconnect srv"}
        )
        assert not refused["success"] and BUSY_MCP in refused["error"], refused
        queued = ask(rpc, {"id": "f", "type": "follow_up", "message": "later"})
        assert queued["success"], queued
        wire.gate.set()
        rpc.until(ends(2))
        # The form runs once the run's settlement is committed (shortly
        # after its end); until then it refuses as above.
        deadline = time.monotonic() + 30
        attempt = 0
        while True:
            attempt += 1
            done = ask(
                rpc,
                {
                    "id": f"r{attempt}",
                    "type": "prompt",
                    "message": "/mcp reconnect srv",
                },
            )
            if done["success"] or time.monotonic() > deadline:
                break
            assert BUSY_MCP in done["error"], done
            time.sleep(0.05)
        assert done["data"] == {"disposition": "handled"}, done
        assert ask(rpc, {"id": "n", "type": "prompt", "message": "next"})["success"]
        rpc.until(ends(1))
    finally:
        wire.gate.set()
        assert rpc.close() == 0
    bodies = requests(root)
    # The held run's two requests, the follow-up's run's one, then the next.
    assert len(bodies) == 4
    assert all(FRESH not in offered(body) for body in bodies[:3])
    assert offered(bodies[3]) == sorted([*offered(bodies[0]), FRESH])


def test_a_replayed_prompt_takes_no_catalog(root, monkeypatch):
    """A resent prompt whose request ID is already admitted replays its
    admission after ``/mcp reconnect srv`` and a changed prompt file, and
    writes nothing: the store's header (its start prompt and catalog) stays
    as the first run left it (review round 1)."""
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    monkeypatch.setenv(ENV, "1")
    use_rpc_wire(CountedWire(root, ()), root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    extra = root / "extra.md"
    extra.write_text("Appended.\n")
    rpc = Ordinary(root, *argv, "--append-system-prompt", str(extra))
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        rpc.until(ends(1))
        add_tool(root)
        # The prompt file the next start prompt reads.
        extra.write_text("MARKER-ZH\n")
        rpc.send({"id": "r", "type": "prompt", "message": "/mcp reconnect srv"})
        assert rpc.until(lambda r: r.get("id") == "r")[-1]["success"]
        again = ask(rpc, {"id": "p", "type": "prompt", "message": "first"})
        assert again["success"], again
    finally:
        assert rpc.close() == 0
    (store,) = stores(root)
    value = header(store, root)
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    assert "fresh" not in json.dumps(value)
    assert "MARKER-ZH" not in repr(decode_canonical(value["template"]))
    # No template replaced after the first run.
    assert not value.get("bindings")
    assert len(requests(root)) == 1


def test_a_compaction_takes_no_catalog(root, monkeypatch):
    """An idle ``compact`` after a run, ``/mcp reconnect srv`` and a changed
    prompt file takes no catalog (review rounds 2 and 3: a change waits
    while kept inputs could be drained, so a summary starts no run with the
    previous catalog; the next prompt takes it)."""
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness.native.durable.canonical_codec import decode_canonical

    monkeypatch.setenv(ENV, "1")
    use_rpc_wire(CountedWire(root, ()), root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    extra = root / "extra.md"
    extra.write_text("Appended.\n")
    rpc = Ordinary(root, *argv, "--append-system-prompt", str(extra))
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "a"})["success"]
        rpc.until(ends(1))
        add_tool(root)
        extra.write_text("MARKER-ZH\n")
        rpc.send({"id": "r", "type": "prompt", "message": "/mcp reconnect srv"})
        assert rpc.until(lambda r: r.get("id") == "r")[-1]["success"]
        compacted = ask(rpc, {"id": "c", "type": "compact"})
        assert compacted["success"], compacted
    finally:
        assert rpc.close() == 0
    (store,) = stores(root)
    taken = repr(decode_canonical(header(store, root)["template"]))
    assert "MARKER-ZH" not in taken and "mcp__srv__fresh" not in taken


@pytest.mark.parametrize("pending", [False, True], ids=["taken", "pending"])
@pytest.mark.parametrize("kept", [False, True], ids=["empty", "kept"])
def test_a_compaction_refuses_to_drain_kept_inputs_past_a_change(kept, pending):
    """The editor, line mode and SDK let a server change while a failed
    run's kept inputs wait (their busy check sees no queue). An idle
    ``compact``, whose summary would start the run of those inputs with
    the catalog bound before, refuses ``incompatible`` before any write
    while such a change waits (review round 5: taking the catalog before
    the admission stored a start prompt a refused or no-op compaction left
    behind and compared the finished run with its successor's catalog);
    otherwise it compacts and takes no catalog."""
    from pipy_harness.durable_product_api import DurableProductSession
    from pipy_harness.native.durable.product_values import DurableProductError

    steps: list[str] = []

    class Configuration:
        def catalog_pending(self) -> bool:
            return pending

        async def take_catalog(self):
            steps.append("taken")

    class Session:
        _config = Configuration()

        async def queued(self):
            return ((1, "followUp", "kept"),) if kept else ()

        async def _admit_compaction(self, instructions, *, busy):
            steps.append("admitted")
            return 7

        async def _drive_compaction(self, task_id):
            return task_id

    run = DurableProductSession._compact_idle(Session(), None)  # type: ignore[arg-type]
    if kept and pending:
        with pytest.raises(DurableProductError) as refused:
            asyncio.run(run)
        assert refused.value.code == "incompatible" and steps == []
    else:
        assert asyncio.run(run) == 7 and steps == ["admitted"]


def test_a_follower_tells_a_waiting_change():
    """``pending`` (review round 5) holds from a changing form until the
    session takes the catalog bound again, without taking it."""
    from pipy_harness.ordinary_catalog import _Follower

    catalog = SimpleNamespace(
        _lock=threading.Lock(),
        _changed=False,
        _following=False,
        _bound_at=0,
        _version=0,
        host=SimpleNamespace(publications=0),
    )
    follower = _Follower(catalog, str)  # type: ignore[arg-type]
    assert not follower.pending()
    catalog._changed = True
    assert follower.pending() and follower.pending()
    catalog._changed, catalog._version = False, 1
    assert follower.pending()
    follower._taken = 1
    assert not follower.pending()
    catalog._following, catalog.host.publications = True, 2
    assert follower.pending()


@pytest.mark.parametrize("bound", ["mcp", "no-mcp", "resource"])
def test_the_editor_refuses_a_changing_form_typed_during_a_run(bound):
    """A changing ``/mcp`` form (or the manager view) typed while a run
    executes is refused with the notice, not deferred to run after the run
    (review round 3); another command is deferred as before. Only where the
    idle dispatch would run the built-in ``/mcp`` (review round 4): with
    ``--no-mcp``, or a skill, template or custom command named ``mcp``
    first, it is deferred as any command."""
    from pipy_harness import durable_tui
    from pipy_harness.native.ui.components.input_editor import EditingAction
    from pipy_harness.ordinary_catalog import busy_mcp

    notices: list[str] = []

    def runs(text: str) -> bool:
        return bound != "no-mcp" and text.partition(" ")[0] == "/mcp"

    def resource(text: str):
        return ("expanded", None, False) if bound == "resource" else None

    class Session:
        _binding = SimpleNamespace(
            mcp=lambda *_a, **_k: True, mcp_runs=runs, resource=resource
        )
        _transcript = SimpleNamespace(add_notice=notices.append)
        busy_input = durable_tui.DurableTerminalSession.busy_input
        _changes_mcp = durable_tui.DurableTerminalSession._changes_mcp

        def __init__(self) -> None:
            self._later: list = []

        def _view_refused(self) -> bool:
            return False

        def notice(self, text: str) -> None:
            notices.append(text)

    session = Session()
    texts = ("/mcp reconnect srv", "/mcp", "/mcp srv", "/model")
    for text in texts:
        session.busy_input(EditingAction.LOCAL_COMMAND, text)
    if bound == "mcp":
        assert notices[:2] == [busy_mcp("/mcp reconnect srv"), busy_mcp("/mcp")]
        assert session._later == [
            ("/mcp srv", False, None, None),
            ("/model", False, None, None),
        ]
    else:
        assert not [n for n in notices if "MCP servers" in n]
        assert session._later == [(text, False, None, None) for text in texts]


def test_a_closed_session_leaves_no_busy_check():
    """The catalog holds a product session's busy check weakly (review
    round 3): one the editor switched away from and dropped is not kept
    and refuses nothing."""
    import gc

    from pipy_harness.ordinary_catalog import OrdinaryCatalog, _Follower

    class Product:
        def busy(self) -> bool:
            return True

    catalog = SimpleNamespace(_busy=[])
    product = Product()
    _Follower(catalog, str).watch(product.busy)  # type: ignore[arg-type]
    refusal = OrdinaryCatalog._busy_refusal
    assert refusal(catalog, "/mcp reconnect") is not None  # type: ignore[arg-type]
    del product
    gc.collect()
    assert refusal(catalog, "/mcp reconnect") is None  # type: ignore[arg-type]
    assert catalog._busy == []


def test_rpc_refuses_queuing_mcp(root, monkeypatch):
    """``steer`` and ``follow_up`` refuse ``/mcp`` as the ordinary RPC
    refuses an extension command (Pi ``_throwIfExtensionCommand``)."""
    from test_ordinary_rpc import Ordinary, ask
    from test_ordinary_rpc import use_wire as use_rpc_wire

    monkeypatch.setenv(ENV, "1")
    use_rpc_wire(CountedWire(root, ()), root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    rpc = Ordinary(root, *argv, "--no-session")
    try:
        for kind in ("steer", "follow_up"):
            response = ask(rpc, {"id": kind, "type": kind, "message": "/mcp"})
            assert not response["success"]
            assert response["error"].startswith('Extension command "/mcp" cannot')
    finally:
        assert rpc.close() == 0
