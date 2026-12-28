"""DE34d: the durable host offers ``tool_search`` when it has deferred tools.

The durable hosts (``durable_host_agent.open_host_agent``) load MCP and
extension tools with their configured exposure; a ``deferred`` one is
callable by the model only after it was loaded (DE24e2a). Pi durable 1.5.0
installs its ``tool-search`` extension nowhere; the durable host installs it
(DE34b's ``tool_search_extension``) exactly when it registered at least one
deferred tool (DE34 decision 7), last, so a model can find and load them.
Without deferred tools nothing changes (``codemode`` MCP tools are
``callers=("tools",)``, not deferred, until DE35's code mode tool).

The host's registry runs on Memory and SQLite (a reopened SQLite session
offers the loaded MCP tool); headless ``start``/``resume`` and ``pipy durable
rpc`` load an MCP tool through ``tool_search`` and call it, also after a
reopen and after a SIGKILL right after the search result's commit. The MCP
server is the fake stdio server as a real child process.
"""

from __future__ import annotations

import json
import signal
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from generation_support import SPEC
from sqlite_child_support import Child
from test_durable_tool_search import DONE, Host, Script, call, requests
from test_host_agent import (
    FAMILY,
    SUPPORT,
    rpc,
    server_calls,
    server_closed,
    start,
    workspace,
)

from pipy_harness import durable_cli
from pipy_harness.durable_host_agent import open_host_agent
from pipy_harness.native.durable.fit_images import FIT_IMAGES_EXTENSION
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage
from pipy_harness.native.durable.tool_search import (
    IMPLEMENTATION,
    TOOL_SEARCH_EXTENSION,
    TOOL_SEARCH_TOOL,
)
from pipy_harness.native.settings import SettingsManager
from pipy_harness.sdk import DurableProviderProfile

SEARCH_THEN_ECHO = [
    call("tool_search", {"query": "echo"}),
    call("mcp__srv__echo", {"x": 1}, "c2"),
    DONE,
]


def deferred_extension(root: Path, name: str, tool: str, exposure: str) -> None:
    """A global extension ``name`` registering ``tool`` with ``exposure``."""
    (root / "PIPY_CONFIG_HOME" / "extensions" / f"{name}.py").write_text(
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        "def activate(api):\n"
        f"    api.register_tool(ExtensionTool(name={tool!r}, description='Later',\n"
        "        input_schema={'type': 'object', 'properties': {}},\n"
        f"        exposure={exposure!r}, handler=lambda ctx, a: ToolResult('ok')))\n",
        encoding="utf-8",
    )


def host_agent(root: Path, monkeypatch):
    """The host's agent source for the workspace under ``root``."""
    env = {name: str(root / name) for name in ("HOME", "PIPY_CONFIG_HOME")}
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(root / name))
    settings = SettingsManager.for_workspace(root, env=env, project_trusted=False)
    notes: list[str] = []
    return open_host_agent(root, settings, notify=notes.append)


def installed(host) -> list[tuple[str, list[str]]]:
    assert host.agent is not None
    snapshot = host.agent.registry.snapshot()
    *tools, last = snapshot.installed()
    # The hooks that fit images come last (B38).
    assert last.name == FIT_IMAGES_EXTENSION and not last.tools
    return [(e.name, [t.name for t in e.tools]) for e in tools]


# -- the host's registry -------------------------------------------------------------


def test_deferred_mcp_tools_install_tool_search_last(tmp_path, monkeypatch):
    workspace(tmp_path, exposure="deferred")
    host = host_agent(tmp_path, monkeypatch)
    try:
        assert installed(host) == [
            ("greet", ["greet"]),
            ("mcp", ["mcp__srv__echo", "mcp__srv__coded"]),
            (TOOL_SEARCH_EXTENSION, ["tool_search"]),
        ]
        assert host.agent is not None
        (_, tool) = host.agent.registry.snapshot().tools()[-1]
        assert tool.definition == TOOL_SEARCH_TOOL
        assert tool.callers == ("model",) and tool.deferred is False
        assert tool.registration.implementation == IMPLEMENTATION
        assert tool.registration.replay == "safe"
    finally:
        host.close()


def test_without_deferred_tools_nothing_changes(tmp_path, monkeypatch):
    """Direct and ``codemode`` MCP tools (``callers=("tools",)``) and a
    direct extension tool: no ``tool-search``."""
    workspace(tmp_path, exposure="direct")
    host = host_agent(tmp_path, monkeypatch)
    try:
        assert installed(host) == [
            ("greet", ["greet"]),
            ("mcp", ["mcp__srv__echo", "mcp__srv__coded"]),
        ]
    finally:
        host.close()


def test_a_deferred_extension_tool_installs_tool_search(tmp_path, monkeypatch):
    workspace(tmp_path, exposure="direct")
    (tmp_path / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"extensions": ["-builtin:mcp"]})
    )
    deferred_extension(tmp_path, "later", "later_tool", "deferred")
    host = host_agent(tmp_path, monkeypatch)
    try:
        assert installed(host) == [
            ("greet", ["greet"]),
            ("later", ["later_tool"]),
            (TOOL_SEARCH_EXTENSION, ["tool_search"]),
        ]
    finally:
        host.close()


def test_a_workspace_tool_search_keeps_its_name(tmp_path, monkeypatch):
    """An extension tool named ``tool_search`` keeps the name (as any
    earlier name does): the host installs no second one."""
    workspace(tmp_path, exposure="deferred")
    deferred_extension(tmp_path, "own", "tool_search", "direct")
    host = host_agent(tmp_path, monkeypatch)
    try:
        names = [name for name, _ in installed(host)]
        assert TOOL_SEARCH_EXTENSION not in names
        tools = [t for _, t in host.agent.registry.snapshot().tools()]  # type: ignore[union-attr]
        found = [t for t in tools if t.name == "tool_search"]
        assert len(found) == 1
        assert found[0].registration.implementation == "extension.own.tool_search"
    finally:
        host.close()


def test_a_workspace_tool_search_extension_is_not_replaced(tmp_path, monkeypatch):
    """An extension named ``tool-search`` keeps its tools: the host does not
    install its own over it."""
    workspace(tmp_path, exposure="deferred")
    deferred_extension(tmp_path, "tool-search", "finder", "direct")
    host = host_agent(tmp_path, monkeypatch)
    try:
        assert (TOOL_SEARCH_EXTENSION, ["finder"]) in installed(host)
        assert all(
            t.name != "tool_search"
            for _, t in host.agent.registry.snapshot().tools()  # type: ignore[union-attr]
        )
    finally:
        host.close()


# -- the host's registry on Memory and SQLite ----------------------------------------


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


def storage(root: Path, backend: str, mode: str = "create"):
    if backend == "memory":
        return MemoryStorage()
    return open_sqlite_storage(str(root / "session.sqlite"), mode=mode)


def test_the_model_loads_and_calls_a_deferred_mcp_tool(tmp_path, monkeypatch, backend):
    """The host's registry: ``tool_search`` loads the deferred MCP tool, the
    next request appends it and the model calls it; a reopened SQLite
    session offers it from its first request."""
    workspace(tmp_path, exposure="deferred")
    host = host_agent(tmp_path, monkeypatch)
    try:
        assert host.agent is not None
        responses = [*SEARCH_THEN_ECHO, call("mcp__srv__echo", {"x": 2}, "c3"), DONE]
        session = Session(storage(tmp_path, backend))
        try:
            runner = Host(session, tmp_path, responses, host.agent.registry)
            cid = runner.create()
            assert runner.offered(cid) == ["greet", "tool_search"]
            runner.submit(cid)
            assert runner.offered(cid) == ["greet", "tool_search", "mcp__srv__echo"]
        finally:
            session.close(timeout=10)
        assert server_calls(tmp_path) == [("echo", {"x": 1})]
        assert requests(tmp_path) == [
            ["greet", "tool_search"],
            ["greet", "tool_search", "mcp__srv__echo"],
            ["greet", "tool_search", "mcp__srv__echo"],
        ]
        if backend == "memory":
            return
        session = Session(storage(tmp_path, backend, "open"))
        try:
            runner = Host(session, tmp_path, responses, host.agent.registry)
            assert runner.offered(cid) == ["greet", "tool_search", "mcp__srv__echo"]
            runner.submit(cid, "again")
        finally:
            session.close(timeout=10)
        assert server_calls(tmp_path) == [("echo", {"x": 1}), ("echo", {"x": 2})]
        assert requests(tmp_path)[3:] == [
            ["greet", "tool_search", "mcp__srv__echo"],
            ["greet", "tool_search", "mcp__srv__echo"],
        ]
    finally:
        host.close()


# -- headless and RPC -----------------------------------------------------------------


@pytest.fixture
def deferred(tmp_path, monkeypatch):
    for name, value in workspace(tmp_path, exposure="deferred").items():
        monkeypatch.setenv(name, value)
    return tmp_path


def scripted(root: Path, responses) -> DurableProviderProfile:
    return DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=Script(root, responses),
    )


def store_rows(root: Path, table: str) -> list[Any]:
    with closing(sqlite3.connect(root / "run.sqlite")) as db:
        return [_decode(raw) for (raw,) in db.execute(f"SELECT record FROM {table}")]


def tool_result_count(root: Path) -> int:
    return sum(
        1 for row in store_rows(root, "entries") if row["kind"] == "pi.tool-result"
    )


def catalog_rows(root: Path) -> dict:
    from test_host_agent import catalog

    return catalog(root)


def test_headless_start_loads_and_calls_a_deferred_mcp_tool(
    deferred, monkeypatch, capsys
):
    root = deferred
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda _: scripted(root, SEARCH_THEN_ECHO)
    )
    assert durable_cli.durable_main(start(root)) == 0, capsys.readouterr().err
    first, loaded, last = requests(root)
    assert first[-2:] == ["greet", "tool_search"] and "mcp__srv__echo" not in first
    assert loaded[-3:] == last[-3:] == ["greet", "tool_search", "mcp__srv__echo"]
    assert server_calls(root) == [("echo", {"x": 1})]
    rows = catalog_rows(root)
    descriptor = rows["tool_search"]["descriptor"]
    assert (descriptor["implementation"], descriptor["replay"]) == (
        IMPLEMENTATION,
        "safe",
    )
    assert server_closed(root)
    # A profiled reopen binds the same catalog (``tool_search`` included):
    # nothing reruns, nothing is searched or called again.
    resume = ["resume", "--store", str(root / "run.sqlite"), "--workspace", str(root)]
    assert durable_cli.durable_main([*resume, *FAMILY]) == 0, capsys.readouterr().err
    assert len(requests(root)) == 3
    assert server_calls(root) == [("echo", {"x": 1})]


def test_rpc_offers_the_loaded_mcp_tool_after_a_reopen(deferred, monkeypatch):
    root = deferred
    responses = [*SEARCH_THEN_ECHO, call("mcp__srv__echo", {"x": 2}, "c3"), DONE]
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda _: scripted(root, responses)
    )
    code, _, errors = rpc(root, "go")
    assert code == 0, errors
    assert server_calls(root) == [("echo", {"x": 1})]
    assert len(requests(root)) == 3
    # Reopened: the first request already offers the loaded tool, and the
    # model calls it without searching again.
    code, _, errors = rpc(root, "again")
    assert code == 0, errors
    later = requests(root)[3:]
    assert len(later) == 2
    assert all(
        names[-3:] == ["greet", "tool_search", "mcp__srv__echo"] for names in later
    )
    assert server_calls(root) == [("echo", {"x": 1}), ("echo", {"x": 2})]
    assert tool_result_count(root) == 3


# -- SIGKILL after the search result, then a headless resume ----------------------------

KILLED = r"""
from pathlib import Path
root = Path(sys.argv[1])
sys.path[:0] = [sys.argv[2]]
for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ[name] = str(root / name)
import signal, threading
from generation_support import SPEC
from test_durable_tool_search import DONE, Script, call
from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import DurableProviderProfile
from pipy_harness import durable_cli
from pipy_harness.cli import main
def at(connection):
    for (raw,) in connection.execute("SELECT record FROM entries"):
        if sqlite._decode(raw)["kind"] == "pi.tool-result":
            say("result")
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait(30)
            raise AssertionError("SIGKILL was not delivered")
sqlite._after_commit = at
responses = [call("tool_search", {"query": "echo"}),
    call("mcp__srv__echo", {"x": 1}, "c2"), DONE]
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=Script(root, responses))
durable_cli.build_profile = lambda _: profile
main(["durable", "start", "--store", str(root / "run.sqlite"), "--workspace", str(root),
    "--provider", "openai", "--model", "gpt-test", "--prompt", "input", "--format", "json"])
raise AssertionError("the kill did not happen")
"""


def test_sigkill_after_the_search_result_loads_once_on_resume(
    deferred, monkeypatch, capsys
):
    root = deferred
    with Child(KILLED, str(root), str(SUPPORT), home=root / "HOME") as child:
        child.expect("result")
        assert child.process.wait(timeout=60) == -signal.SIGKILL
    assert requests(root) == [requests(root)[0]]
    assert server_calls(root) == []
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda _: scripted(root, SEARCH_THEN_ECHO)
    )
    resume = ["resume", "--store", str(root / "run.sqlite"), "--workspace", str(root)]
    code = durable_cli.durable_main([*resume, *FAMILY, "--format", "json"])
    assert code == 0, capsys.readouterr().err
    # The stored search result is not searched again: the next request
    # offers the loaded tool and the model calls it once.
    later = requests(root)[1:]
    assert len(later) == 2
    assert all(
        names[-3:] == ["greet", "tool_search", "mcp__srv__echo"] for names in later
    )
    assert server_calls(root) == [("echo", {"x": 1})]
    assert tool_result_count(root) == 2


def test_no_tools_loads_no_tool_search(deferred, monkeypatch, capsys):
    root = deferred
    monkeypatch.setattr(durable_cli, "build_profile", lambda _: scripted(root, [DONE]))
    assert durable_cli.durable_main(start(root, "--no-tools")) == 0
    assert requests(root) == [[]]
    assert "tool_search" not in catalog_rows(root)
