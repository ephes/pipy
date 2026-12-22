"""DE24e2c: the durable hosts bind the workspace's extension and MCP tools.

``pipy durable start``/``resume`` (headless), ``pipy durable tui`` and
``pipy durable rpc`` build their product session with an agent source made
from the extensions and MCP servers an ordinary session loads
(``durable_host_agent``), so those tools are registry tools in the catalog
the session binds (DE24e2b). The MCP server is the fake stdio server
(``tests/fixtures/mcp_fake_server.py``) as a real child process; the
extension is a global extension file. Product sessions are SQLite only.
"""

from __future__ import annotations

import io
import json
import os
import signal
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import SPEC
from sqlite_child_support import Child
from tool_support import CountedWire, database

from pipy_harness import durable_cli
from pipy_harness.durable_host_agent import open_host_agent
from pipy_harness.native.automation.durable_args import parse_args
from pipy_harness.native.mcp import readiness
from pipy_harness.native.settings import SettingsManager
from pipy_harness.sdk import DurableProviderProfile, open_durable_product_session

SUPPORT = Path(__file__).parent
FAKE_SERVER = SUPPORT.parent / "fixtures" / "mcp_fake_server.py"
SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}
FAMILY = ["--provider", "openai", "--model", "gpt-test"]


def workspace(
    root: Path,
    *,
    exposure: str = "direct",
    auto_codemode: bool = False,
    exposures: dict[str, str] | None = None,
) -> dict[str, str]:
    """A private HOME and config with one MCP server (``srv``: ``echo``
    with ``exposure``, ``coded`` behind code mode; ``exposures`` names more
    tools with their own exposure) and one global extension (``greet``).
    ``autoEnableCodemode`` is ``auto_codemode`` (off: the durable hosts
    install no code mode for ``coded``, DE38c1). Returns the environment."""
    env = {}
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        (root / name).mkdir(parents=True, exist_ok=True)
        env[name] = str(root / name)
    config = root / "PIPY_CONFIG_HOME"
    scenario = root / "srv-scenario.json"
    scenario.write_text(
        json.dumps(
            {
                "record": str(root / "srv-record.jsonl"),
                "tools": [
                    {"name": "echo", "description": "Echo", "inputSchema": SCHEMA},
                    {"name": "coded", "description": "Coded", "inputSchema": SCHEMA},
                    *(
                        {"name": n, "description": n.title(), "inputSchema": SCHEMA}
                        for n in (exposures or {})
                        if n not in ("echo", "coded")
                    ),
                ],
                "onStdinClose": [{"record": "stdin-closed"}, {"exit": 0}],
            }
        )
    )
    entry = {
        "command": sys.executable,
        "args": ["-I", str(FAKE_SERVER), "--scenario", str(scenario)],
        "exposure": exposure,
        "toolExposure": {"coded": "codemode", **(exposures or {})},
    }
    (config / "mcp.json").write_text(
        json.dumps({"mcpServers": {"srv": entry}, "autoEnableCodemode": auto_codemode})
    )
    extensions = config / "extensions"
    extensions.mkdir(exist_ok=True)
    (extensions / "greet.py").write_text(
        "import json\n"
        "from pathlib import Path\n"
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        f"LOG = Path({str(root / 'greet.log')!r})\n"
        "def greet(ctx, arguments):\n"
        "    with LOG.open('a') as log:\n"
        "        log.write(json.dumps(arguments) + '\\n')\n"
        "    ctx.ui.notify('greet-notice', 'info')\n"
        "    return ToolResult('greeted')\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='greet', description='Greet',\n"
        f"        input_schema={SCHEMA!r}, handler=greet))\n",
        encoding="utf-8",
    )
    database(root)
    return env


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for name, value in workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    return tmp_path


def records(root: Path) -> list[dict]:
    path = root / "srv-record.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def server_calls(root: Path) -> list[tuple[str, dict]]:
    return [
        (r["received"]["params"]["name"], r["received"]["params"]["arguments"])
        for r in records(root)
        if r.get("received", {}).get("method") == "tools/call"
    ]


def server_closed(root: Path) -> bool:
    return any(r.get("event") == "stdin-closed" for r in records(root))


def greeted(root: Path) -> list[dict]:
    path = root / "greet.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def offered(root: Path) -> list[list[str]]:
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        bodies = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]
    return [[t["function"]["name"] for t in b.get("tools", [])] for b in bodies]


def profile_with(root: Path, calls: tuple[str, ...]):
    wire = CountedWire(root, calls)
    return DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def catalog(root: Path, store: str = "run.sqlite") -> dict:
    """The stored catalog rows, read passively."""
    import asyncio

    async def read():
        product = await open_durable_product_session(root / store, workspace=root)
        try:
            return product._header()["tools"]["tools"]
        finally:
            await product.close()

    return asyncio.run(asyncio.wait_for(read(), 60))


def start(root: Path, *extra: str) -> list[str]:
    return [
        "start",
        "--store",
        str(root / "run.sqlite"),
        "--workspace",
        str(root),
        *FAMILY,
        *extra,
        "--prompt",
        "input",
        "--format",
        "json",
    ]


def test_headless_start_binds_extension_and_mcp_tools(isolated, monkeypatch, capsys):
    root = isolated
    monkeypatch.setattr(
        durable_cli,
        "build_profile",
        lambda _: profile_with(root, ("mcp__srv__echo", "greet")),
    )
    assert durable_cli.durable_main(start(root)) == 0, capsys.readouterr().err
    # The model is offered the built-ins, the extension tool and the direct
    # MCP tool (the code-mode one only to tools); both calls ran once.
    tools = offered(root)[0]
    assert tools[-2:] == ["greet", "mcp__srv__echo"]
    assert "mcp__srv__coded" not in tools
    assert server_calls(root) == [("echo", {"x": 1})]
    assert greeted(root) == [{"x": 1}]
    rows = catalog(root)
    assert rows["mcp__srv__echo"]["descriptor"]["implementation"] == "mcp.srv.echo"
    assert rows["mcp__srv__coded"]["descriptor"]["implementation"] == "mcp.srv.coded"
    assert rows["greet"]["descriptor"]["implementation"] == "extension.greet.greet"
    # The command stopped the server it started.
    assert server_closed(root)


def test_headless_resume_reopens_under_the_same_catalog(isolated, monkeypatch, capsys):
    root = isolated
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda _: profile_with(root, ("mcp__srv__echo",))
    )
    assert durable_cli.durable_main(start(root)) == 0, capsys.readouterr().err
    resume = ["resume", "--store", str(root / "run.sqlite"), "--workspace", str(root)]
    # A profiled reopen loads the same tools: the same catalog, nothing reruns.
    assert durable_cli.durable_main([*resume, *FAMILY]) == 0, capsys.readouterr().err
    assert server_calls(root) == [("echo", {"x": 1})]
    assert len(offered(root)) == 2


def test_no_tools_starts_no_server_and_activates_no_extension(
    isolated, monkeypatch, capsys
):
    root = isolated
    monkeypatch.setattr(durable_cli, "build_profile", lambda _: profile_with(root, ()))
    marker = root / "PIPY_CONFIG_HOME" / "extensions" / "marker.py"
    marker.write_text(
        f"from pathlib import Path\ndef activate(api):\n"
        f"    Path({str(root / 'activated')!r}).write_text('yes')\n"
    )
    assert durable_cli.durable_main(start(root, "--no-tools")) == 0
    assert records(root) == []
    assert not (root / "activated").exists()
    assert offered(root) == [[]]


def test_mcp_off_in_settings_starts_no_server(isolated, monkeypatch, capsys):
    root = isolated
    (root / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"extensions": ["-builtin:mcp"]})
    )
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda _: profile_with(root, ("greet",))
    )
    assert durable_cli.durable_main(start(root)) == 0, capsys.readouterr().err
    assert records(root) == []
    assert greeted(root) == [{"x": 1}]
    assert "mcp__srv__echo" not in catalog(root)


def test_open_host_agent_maps_exposures_and_closes(tmp_path):
    env = workspace(tmp_path, exposure="deferred")
    settings = SettingsManager.for_workspace(tmp_path, env=env, project_trusted=False)
    old = dict(os.environ)
    os.environ.update(env)
    try:
        host = open_host_agent(tmp_path, settings, notify=[].append)
    finally:
        os.environ.clear()
        os.environ.update(old)
    try:
        assert host.agent is not None
        snapshot = host.agent.registry.snapshot()
        tools = {tool.name: (ext.name, tool) for ext, tool in snapshot.tools()}
        # A deferred tool brings the ``tool-search`` extension (DE34d).
        assert sorted(tools) == [
            "greet",
            "mcp__srv__coded",
            "mcp__srv__echo",
            "tool_search",
        ]
        assert tools["tool_search"][0] == "tool-search"
        assert tools["greet"][0] == "greet"
        assert tools["mcp__srv__echo"][0] == "mcp"
        assert tools["mcp__srv__echo"][1].deferred is True
        assert tools["mcp__srv__coded"][1].callers == ("tools",)
    finally:
        host.close()
        host.close()
    assert server_closed(tmp_path)


def _scenario(root: Path, **changes) -> None:
    path = root / "srv-scenario.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | changes))


def _opened(root: Path) -> tuple[set[str], list[str]]:
    """The names of the bound tools and what the host was told."""
    notices: list[str] = []
    settings = SettingsManager.for_workspace(root, project_trusted=False)
    host = open_host_agent(root, settings, notify=notices.append)
    try:
        assert host.agent is not None
        snapshot = host.agent.registry.snapshot()
        return {tool.name for _, tool in snapshot.tools()}, notices
    finally:
        host.close()


def test_a_server_that_never_answers_holds_the_start_only_so_long(
    isolated, monkeypatch
):
    """It got 60 s, the whole connect timeout. The ordinary session waits
    ``STARTUP_WAIT_SECONDS`` for its first request; the durable one binds its
    tools at the open, so it names the servers it goes on without."""
    assert readiness.STARTUP_WAIT_SECONDS == 10
    monkeypatch.setattr(readiness, "STARTUP_WAIT_SECONDS", 0.5)
    _scenario(isolated, methods={"initialize": [{"sleep": 30}]})
    began = time.monotonic()
    names, notices = _opened(isolated)
    assert time.monotonic() - began < 10
    assert "greet" in names and "mcp__srv__echo" not in names
    assert notices == [
        "MCP servers still connecting after 0.5 s: srv. Their tools are missing "
        "until the session is opened again."
    ]


def test_int64_bounds_do_not_lose_the_tool_and_a_lost_tool_is_named(isolated):
    """No integer near 2^63 has an exact binary64 value, so the store refuses
    a schema that holds one."""

    def tool(name, **schema):
        return {
            "name": name,
            "description": name,
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "integer", **schema}},
            },
        }

    most = 2**63 - 1
    _scenario(
        isolated,
        tools=[
            tool("bounded", minimum=-most, maximum=most, description="An ID"),
            tool("listed", enum=[{"maximum": most}]),
        ],
    )
    names, notices = _opened(isolated)
    assert "mcp__srv__bounded" in names and "mcp__srv__listed" not in names
    assert notices == [
        "MCP tool mcp__srv__listed is not available: its schema has a number a "
        "durable session cannot store exactly."
    ]


def test_int64_bounds_of_a_parameter_named_like_a_keyword_do_not_lose_the_tool(
    isolated,
):
    """``default`` in ``properties`` or ``$defs`` is a name, not the keyword
    whose value is taken literally."""
    most = 2**63 - 1
    bounded = {"type": "integer", "minimum": -most, "maximum": most}
    names = ("default", "const", "enum", "examples", "properties")
    tools = [
        {
            "name": f"{where.strip('$')}_{name}",
            "description": name,
            "inputSchema": {"type": "object", where: {name: bounded}},
        }
        for where in ("properties", "$defs")
        for name in names
    ]
    literal = {"type": "object", "default": {"properties": {"id": {"maximum": most}}}}
    tools.append({"name": "literal", "description": "", "inputSchema": literal})
    _scenario(isolated, tools=tools)
    offered_names, notices = _opened(isolated)
    assert {f"mcp__srv__{tool['name']}" for tool in tools[:-1]} <= set(offered_names)
    assert notices == [
        "MCP tool mcp__srv__literal is not available: its schema has a number a "
        "durable session cannot store exactly."
    ]


def test_a_servers_text_reaches_the_terminal_without_control_characters(isolated):
    text = "nope\x1b]0;TITLE\x07\x1b[31mred\x9b2J"
    error = {"error": {"code": -32000, "message": text}}
    _scenario(isolated, methods={"initialize": [error]})
    _, notices = _opened(isolated)
    (line,) = notices
    assert "nope" in line and "TITLE" in line and "red" in line
    assert line.isprintable()


# -- RPC ------------------------------------------------------------------------


def test_what_did_not_load_is_named_at_the_start(isolated):
    config = isolated / "PIPY_CONFIG_HOME"
    (config / "extensions" / "guard.py").write_text("def activate(api:\n")
    settings = {"packages": [str(isolated / "gone")]}
    (config / "settings.json").write_text(json.dumps(settings))
    _tools, lines = _opened(isolated)
    assert [line for line in lines if "not loaded" in line] == [
        "pipy: package gone not loaded: missing_source",
        "pipy: extension guard (<global>/extensions/guard.py) not loaded: "
        "import_error, SyntaxError",
    ]


def rpc(root: Path, *messages: str) -> tuple[int, list[dict], str]:
    """One ``pipy durable rpc`` served in-process until EOF of ``messages``."""
    from pipy_harness.durable_rpc import run_durable_rpc

    command = parse_args(
        ["rpc", "--store", str(root / "run.sqlite"), "--workspace", str(root), *FAMILY]
    )
    read, write = os.pipe()
    for message in messages:
        # The message is the request ID: an ID sent again is the same prompt.
        line = {"id": message, "type": "prompt", "message": message}
        os.write(write, (json.dumps(line) + "\n").encode())
    os.close(write)
    output, errors = io.BytesIO(), io.StringIO()
    with os.fdopen(read, "r") as stdin:
        code = run_durable_rpc(
            command, stdin=stdin, stdout_buffer=output, error_stream=errors
        )
    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    return code, lines, errors.getvalue()


def test_rpc_binds_extension_and_mcp_tools(isolated, monkeypatch):
    root = isolated
    monkeypatch.setattr(
        durable_cli,
        "build_profile",
        lambda _: profile_with(root, ("mcp__srv__echo", "greet")),
    )
    code, _, errors = rpc(root, "go")
    assert code == 0, errors
    # The extension's notification goes to the RPC's error stream.
    assert "pipy: greet-notice" in errors
    assert server_calls(root) == [("echo", {"x": 1})]
    assert greeted(root) == [{"x": 1}]
    assert offered(root)[0][-2:] == ["greet", "mcp__srv__echo"]
    assert server_closed(root)


# -- TUI (real PTY) -------------------------------------------------------------

TUI = r"""
import json, os, sys
root = __import__("pathlib").Path(sys.argv[1])
sys.path[:0] = [sys.argv[2], str(__import__("pathlib").Path(sys.argv[2]).parent)]
from generation_support import SPEC
from tool_support import CountedWire
from pipy_harness.sdk import DurableProviderProfile
from pipy_harness import durable_cli
from pipy_harness.cli import main
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=CountedWire(root, ("mcp__srv__echo", "greet")))
durable_cli.build_profile = lambda _: profile
raise SystemExit(main(["durable", "tui", "--store", str(root / "run.sqlite"),
    "--workspace", str(root), "--provider", "openai", "--model", "gpt-test"]))
"""


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX PTY")
def test_tui_binds_extension_and_mcp_tools(tmp_path):
    from test_tui_process import TuiChild

    env = workspace(tmp_path)
    child = TuiChild(
        TUI,
        tmp_path,
        PIPY_CONFIG_HOME=env["PIPY_CONFIG_HOME"],
        PIPY_AUTH_DIR=env["PIPY_AUTH_DIR"],
        XDG_STATE_HOME=env["XDG_STATE_HOME"],
        PYTHONPATH=str(SUPPORT.parents[1] / "src"),
    )
    try:
        ready = child.wait_for(b"\x1b[?2004h")
        child.type("go\r")
        child.ready_after(b"done", after=ready)
        child.type("\x04")
        code = child.exited()
        assert code == 0, child.captured()[-3000:]
        # The extension's notification is a transcript notice, never a raw
        # stderr line on the painted terminal.
        assert "greet-notice" in child.screen_text()
        assert b"pipy: greet-notice" not in child.captured()
    finally:
        child.close()
    assert server_calls(tmp_path) == [("echo", {"x": 1})]
    assert greeted(tmp_path) == [{"x": 1}]
    assert server_closed(tmp_path)


# -- SIGKILL after the MCP tool's intent, then a headless resume ------------------

KILLED = r"""
from pathlib import Path
root = Path(sys.argv[1])
sys.path[:0] = [sys.argv[2]]
for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ[name] = str(root / name)
import signal, threading
from generation_support import SPEC
from tool_support import CountedWire
from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import DurableProviderProfile
from pipy_harness import durable_cli
from pipy_harness.cli import main
def at(connection):
    for (raw,) in connection.execute("SELECT record FROM tasks"):
        row = sqlite._decode(raw)
        if row["kind"] == "pi.tool" and row["state"].get("checkpoint", {}).get("phase") == "execute":
            say("intent")
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait(30)
            raise AssertionError("SIGKILL was not delivered")
sqlite._after_commit = at
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=CountedWire(root, ("mcp__srv__echo",)))
durable_cli.build_profile = lambda _: profile
main(["durable", "start", "--store", str(root / "run.sqlite"), "--workspace", str(root),
    "--provider", "openai", "--model", "gpt-test", "--prompt", "input", "--format", "json"])
raise AssertionError("the kill did not happen")
"""


def test_sigkill_after_the_mcp_intent_settles_interrupted_on_resume(
    isolated, monkeypatch, capsys
):
    root = isolated
    with Child(KILLED, str(root), str(SUPPORT), home=root / "HOME") as child:
        child.expect("intent")
        assert child.process.wait(timeout=60) == -signal.SIGKILL
    # The killed command's server sees its stdin end and exits.
    assert server_calls(root) == []
    monkeypatch.setattr(durable_cli, "build_profile", lambda _: profile_with(root, ()))
    resume = ["resume", "--store", str(root / "run.sqlite"), "--workspace", str(root)]
    code = durable_cli.durable_main([*resume, *FAMILY, "--format", "json"])
    out = capsys.readouterr()
    assert code == 0, out.err
    # MCP tools replay unsafe: the reopened run settles the call interrupted
    # under the same catalog and never sends it to the server.
    assert server_calls(root) == []
    rows = catalog(root)
    assert rows["mcp__srv__echo"]["descriptor"]["replay"] == "unsafe"
    assert "interrupted" in out.out


def test_rpc_reopen_refuses_a_run_under_a_redeclared_mcp_tool(isolated, monkeypatch):
    root = isolated
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda _: profile_with(root, ("mcp__srv__echo",))
    )
    code, _, errors = rpc(root, "go")
    assert code == 0, errors
    assert server_calls(root) == [("echo", {"x": 1})]
    assert len(offered(root)) == 2
    # Reopened with the same server: the catalog is the same, a prompt runs
    # (the fixture wire answers it without a tool call).
    code, lines, errors = rpc(root, "again")
    assert code == 0, errors
    assert len(offered(root)) == 3, lines
    # The server redeclares its tool: another revision, so another catalog.
    scenario = root / "srv-scenario.json"
    value = json.loads(scenario.read_text())
    value["tools"][0]["description"] = "Echo, redeclared"
    scenario.write_text(json.dumps(value))
    _, _, errors = rpc(root, "third")
    # The prompt is admitted; its run is refused before any provider call.
    assert "run refused (incompatible)" in errors
    assert len(offered(root)) == 3
