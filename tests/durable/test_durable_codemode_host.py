"""DE38c1: the durable hosts install durable codemode with its model functions.

Pi durable 1.5.0 (pin ``f9a26365``) ``codemode/codemode.ts``
(``createCodemodeExtension``: the tool, its hidden model tools unless
``models === false``, the ``codemode`` section) and ``codemode/describe.ts``
(``codemodeDescription(models)``), and the coding agent's code mode
selection (``extensions/codemode/index.ts``: ``--tools``, ``defaultTools``,
MCP ``ensureDiscoveryActive`` with ``autoEnableCodemode``). The explicit
hosts (``pipy durable start``/``resume``/``rpc``) install the unit for a
code-mode MCP server; the ordinary routes under the durable policy install
it where the ordinary session registers code mode. The catalog and the
paid operations are injected (``durable_codemode.model_services``): no live
provider. The workspace is ``test_host_agent``'s (global extension
``greet``, fake stdio MCP server ``srv`` as a real child process). See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38c1).
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from codemode_driver import REAL_RUNTIME, real_runtime_skip_reason
from generation_support import SPEC
from test_codemode_model_calls import BOOL_QUESTION, setup
from test_durable_codemode_tool import needs_runtime, runtime_paths
from test_host_agent import (
    FAMILY,
    catalog,
    greeted,
    records,
    rpc,
    server_calls,
    server_closed,
    start,
    workspace,
)
from test_ordinary_extension_catalog import (
    _extension,
    _tool,
    run,
    stored_tools,
    stores,
)

from pipy_harness import durable_cli, durable_codemode, headless_durable, sdk
from pipy_harness.durable_codemode import CodemodeChoice
from pipy_harness.durable_host_agent import open_host_agent
from pipy_harness.native.codemode import selftest
from pipy_harness.native.durable.codemode_model_tools import (
    CLASSIFY_TOOL,
    GENERATE_IMAGES_TOOL,
)
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.session_builtins import CodemodeOptions
from pipy_harness.native.settings import SettingsManager

ENV = "PIPY_DURABLE_DEFAULT"
INTERNAL = (CLASSIFY_TOOL, GENERATE_IMAGES_TOOL)
MODELS_LINE = "models.classify(model,"
# A script that pays once, calls a code-mode MCP tool and reports what
# discovery shows of the internal names.
SCRIPT = (
    'r = models.classify({"provider": "test", "id": "judge"}, '
    '{"state": {"text": "hi"}, "questions": {"good": '
    + json.dumps(BOOL_QUESTION)
    + "}})\n"
    "hidden = " + repr(INTERNAL[0]) + "\n"
    "text({\n"
    '    "answers": r["answers"], "stop": r["stopReason"],\n'
    '    "all": [t["name"] for t in ALL_TOOLS],\n'
    '    "found": [t["name"] for t in search_tools("models classify generate images", limit=50)],\n'
    '    "described": describe_tool(hidden),\n'
    '    "dir": dir(tools),\n'
    '    "available": [m["id"] for m in models.get_available_of_type("classifier")],\n'
    "})\n"
)
CODED = 'text(tools.mcp__srv__coded({"x": 1}))\n'


class ScriptWire:
    """A fixed provider: the first request of a prompt calls ``codemode``
    with ``script``, the one after the tool result answers ``done``. Each
    request body is recorded in ``effects.sqlite``."""

    def __init__(self, root: Path, script: str) -> None:
        self.root, self.script = root, script

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        with closing(sqlite3.connect(self.root / "effects.sqlite")) as db, db:
            db.execute("INSERT INTO providers VALUES (?)", (json.dumps(body),))
        following = body["messages"][-1]["role"] == "tool"
        message: dict[str, Any] = {"content": "done" if following else "script"}
        if not following:
            arguments = json.dumps({"code": self.script})
            message["tool_calls"] = [
                {
                    "id": "call:0",
                    "type": "function",
                    "function": {"name": "codemode", "arguments": arguments},
                }
            ]
        return JsonResponse(
            200,
            {
                "choices": [
                    {
                        "message": message,
                        "finish_reason": "stop" if following else "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )


def bodies(root: Path) -> list[dict]:
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]


def declared(body: dict) -> dict[str, str]:
    """The tools a request declares, by name, with their descriptions."""
    return {
        t["function"]["name"]: t["function"].get("description", "")
        for t in body.get("tools", [])
    }


def system_text(body: dict) -> str:
    return "\n".join(
        m["content"]
        for m in body["messages"]
        if m["role"] == "system" and isinstance(m["content"], str)
    )


def script_output(root: Path) -> Any:
    """The script's ``text()`` value, from the request after the tool ran."""
    for body in bodies(root):
        for message in body["messages"]:
            if message["role"] == "tool":
                content = message["content"]
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content)
                # The result names the outcome and wall time, then the
                # script's output.
                return json.loads(content.split("Output:", 1)[1])
    raise AssertionError("no tool result was sent")


def absent_everywhere(root: Path) -> None:
    """No internal name in any request's declarations or system prompt."""
    for body in bodies(root):
        names = declared(body)
        text = system_text(body) + "".join(names.values())
        for internal in INTERNAL:
            assert internal not in names
            assert internal not in text


@pytest.fixture
def services(monkeypatch):
    """The injected catalog and operations (fake transports, counted; each
    binding records the arguments it was given)."""
    found = setup()
    calls: list[tuple[object, ...]] = []

    def model_services(*args):
        calls.append(args)
        return found.catalog, found.operations

    monkeypatch.setattr(durable_codemode, "model_services", model_services)
    found.bound = calls  # type: ignore[attr-defined]
    return found


def isolate(root: Path, monkeypatch, *, auto_codemode: bool) -> None:
    """``test_host_agent``'s workspace; the installed runtime linked into
    its private HOME, and the host's runtime probe answering available (a
    test that wants it missing says so: :func:`unavailable`)."""
    for name, value in workspace(root, auto_codemode=auto_codemode).items():
        monkeypatch.setenv(name, value)
    if REAL_RUNTIME.is_dir():
        runtime_paths(root / "HOME" / ".local" / "state" / "pipy")
    monkeypatch.setattr(
        selftest, "availability", lambda *a, **k: selftest.Availability(True)
    )


@pytest.fixture
def host_root(tmp_path, monkeypatch):
    """With ``autoEnableCodemode`` on."""
    isolate(tmp_path, monkeypatch, auto_codemode=True)
    return tmp_path


def unavailable(monkeypatch) -> list[int]:
    probes: list[int] = []

    def probe(*_a, **_k):
        probes.append(1)
        return selftest.Availability(False, "runtime missing for the test")

    monkeypatch.setattr(selftest, "availability", probe)
    return probes


def headless(root: Path, monkeypatch, script: str = SCRIPT):
    wire = ScriptWire(root, script)
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    monkeypatch.setattr(durable_cli, "build_profile", lambda *_a, **_k: profile)
    monkeypatch.setattr(headless_durable, "headless_profile", lambda *_a, **_k: profile)
    return wire


def host(root: Path, env: dict[str, str] | None = None, **kwargs):
    settings = SettingsManager.for_workspace(root, project_trusted=False)
    notes: list[str] = []
    agent = open_host_agent(root, settings, notify=notes.append, **kwargs)
    return agent, notes


def extension_tools(agent) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for extension, tool in agent.agent.registry.snapshot().tools():
        found.setdefault(extension.name, []).append(tool.name)
    return found


# -- the explicit hosts --------------------------------------------------------------


def test_a_code_mode_server_installs_the_unit_with_its_model_tools(host_root, services):
    agent, notes = host(host_root)
    try:
        groups = extension_tools(agent)
        assert groups["codemode"] == ["codemode", *INTERNAL]
        tools = {t.name: t for _, t in agent.agent.registry.snapshot().tools()}
        assert tools["mcp__srv__coded"].callers == ("tools",)
        assert tools["codemode"].callers == ("model",)
        # The public instructions describe ``models`` with the option on.
        assert MODELS_LINE in tools["codemode"].definition.description
        assert services.bound == [()]
    finally:
        agent.close()
    assert notes == [] or all("codemode" not in n for n in notes)


def test_auto_enable_off_installs_no_codemode(tmp_path, monkeypatch, services):
    isolate(tmp_path, monkeypatch, auto_codemode=False)
    probes: list[int] = []
    monkeypatch.setattr(selftest, "availability", lambda *a, **k: probes.append(1))
    agent, _ = host(tmp_path)
    try:
        assert "codemode" not in extension_tools(agent)
        assert probes == [] and services.bound == []
    finally:
        agent.close()


def test_the_codemode_builtin_extension_off_installs_no_codemode(
    host_root, monkeypatch, services
):
    (host_root / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"extensions": ["-builtin:codemode"]})
    )
    agent, _ = host(host_root)
    try:
        assert "codemode" not in extension_tools(agent)
        assert services.bound == []
    finally:
        agent.close()


def test_models_off_keeps_codemode_without_models(host_root, services):
    agent, _ = host(host_root, codemode=CodemodeChoice(models=False))
    try:
        groups = extension_tools(agent)
        assert groups["codemode"] == ["codemode"]
        tool = next(
            t
            for _, t in agent.agent.registry.snapshot().tools()
            if t.name == "codemode"
        )
        assert MODELS_LINE not in tool.definition.description
        assert "models." not in tool.definition.description
        # No catalog or operations port is built without models.
        assert services.bound == []
    finally:
        agent.close()


def test_a_missing_runtime_installs_no_codemode_and_says_so(
    host_root, monkeypatch, services
):
    probes = unavailable(monkeypatch)
    agent, notes = host(host_root)
    try:
        assert "codemode" not in extension_tools(agent)
        assert probes == [1] and services.bound == []
        assert any("codemode unavailable" in n for n in notes), notes
    finally:
        agent.close()


@pytest.mark.parametrize("name", ["codemode", CLASSIFY_TOOL])
def test_a_workspace_tool_keeps_its_name_and_the_unit_is_not_installed(
    host_root, monkeypatch, services, name
):
    _extension(host_root, "mine", _tool(name))
    probes: list[int] = []
    monkeypatch.setattr(selftest, "availability", lambda *a, **k: probes.append(1))
    agent, notes = host(host_root)
    try:
        groups = extension_tools(agent)
        assert "codemode" not in groups
        assert groups["mine"] == [name]
        # Reported before any part is installed: no probe, no port.
        assert probes == [] and services.bound == []
        assert any(name in n and "codemode" in n for n in notes), notes
    finally:
        agent.close()


def test_an_extension_named_codemode_keeps_its_place(host_root, monkeypatch, services):
    _extension(host_root, "codemode", _tool("other"))
    agent, notes = host(host_root)
    try:
        assert extension_tools(agent)["codemode"] == ["other"]
        assert services.bound == []
        assert any("codemode" in n for n in notes), notes
    finally:
        agent.close()


def test_mixed_exposures_bind_as_declared(tmp_path, monkeypatch, services):
    isolate(tmp_path, monkeypatch, auto_codemode=True)
    env = workspace(
        tmp_path,
        auto_codemode=True,
        exposures={
            "echo": "direct",
            "coded": "codemode",
            "lazy": "deferred",
            "gone": "hidden",
        },
    )
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    agent, _ = host(tmp_path)
    try:
        tools = {t.name: t for _, t in agent.agent.registry.snapshot().tools()}
        assert "mcp__srv__gone" not in tools
        assert tools["mcp__srv__echo"].callers is None
        assert tools["mcp__srv__echo"].deferred is False
        assert tools["mcp__srv__lazy"].deferred is True
        assert tools["mcp__srv__coded"].callers == ("tools",)
        assert "codemode" in tools and "tool_search" in tools
    finally:
        agent.close()


def test_the_port_only_path_keeps_the_code_mode_exposure(tmp_path, monkeypatch):
    """An MCP tool port remembers its configured exposure, so a tool bound
    without the server's configuration (a server an extension registered)
    stays ``codemode`` instead of becoming ``deferred``."""
    from pipy_harness.native.durable.tool_adapters import mcp_tool
    from pipy_harness.native.mcp.tools import McpToolPort, mcp_tool_namespace

    port = McpToolPort(
        server="srv",
        tool={"name": "coded", "description": "Coded", "inputSchema": {}},
        name="mcp__srv__coded",
        exposure="codemode",
        namespace=mcp_tool_namespace("srv"),
        timeout_ms=1000,
        get_caller=lambda: None,
    )
    tool = mcp_tool(port)
    assert tool is not None
    assert tool.callers == ("tools",) and tool.deferred is False


def test_no_tools_binds_no_codemode(host_root, monkeypatch, services, capsys):
    headless(host_root, monkeypatch)
    probes: list[int] = []
    monkeypatch.setattr(selftest, "availability", lambda *a, **k: probes.append(1))
    assert durable_cli.durable_main(start(host_root, "--no-tools")) == 0
    assert probes == [] and services.bound == []
    assert "codemode" not in declared(bodies(host_root)[0])
    assert services.transport_calls == 0


@needs_runtime
def test_a_script_runs_through_headless_and_the_reopen_reruns_nothing(
    host_root, monkeypatch, services, capsys
):
    headless(host_root, monkeypatch)
    code = durable_cli.durable_main(start(host_root))
    assert code == 0, capsys.readouterr().err
    assert services.transport_calls == 1
    out = script_output(host_root)
    assert out["answers"] == {"good": {"type": "bool", "probability": 0.9}}
    assert out["stop"] == "stop"
    assert out["available"] == ["judge", "judge"]
    # Hidden in ALL_TOOLS, search, describe and the ``tools`` namespace.
    for internal in INTERNAL:
        assert internal not in out["all"] and internal not in out["found"]
        assert internal not in out["dir"]
    assert out["described"] is None
    assert "mcp__srv__coded" in out["all"]
    first = declared(bodies(host_root)[0])
    assert "codemode" in first and MODELS_LINE in first["codemode"]
    assert "mcp__srv__coded" not in first
    absent_everywhere(host_root)
    rows = catalog(host_root)
    for internal in INTERNAL:
        assert rows[internal]["descriptor"]["replay"] == "unsafe"
    # Reopened (SQLite) under the same catalog: nothing reruns.
    resume = [
        "resume",
        "--store",
        str(host_root / "run.sqlite"),
        "--workspace",
        str(host_root),
    ]
    code = durable_cli.durable_main([*resume, *FAMILY])
    assert code == 0, capsys.readouterr().err
    assert services.transport_calls == 1 and len(bodies(host_root)) == 2
    assert server_closed(host_root)


@needs_runtime
def test_a_script_runs_through_rpc_and_reopens(host_root, monkeypatch, services):
    headless(host_root, monkeypatch, SCRIPT + CODED)
    code, _, errors = rpc(host_root, "go")
    assert code == 0, errors
    assert services.transport_calls == 1
    assert server_calls(host_root) == [("coded", {"x": 1})]
    absent_everywhere(host_root)
    # Reopened: the same catalog, a new prompt runs a new script.
    code, _, errors = rpc(host_root, "again")
    assert code == 0, errors
    assert services.transport_calls == 2
    assert server_calls(host_root) == [("coded", {"x": 1})] * 2


@needs_runtime
def test_a_store_bound_with_codemode_refuses_another_catalog(
    host_root, monkeypatch, services, capsys
):
    """Without the runtime, or with models off, the host binds another
    catalog: the existing compatibility refusal, before any provider call."""
    headless(host_root, monkeypatch)
    assert durable_cli.durable_main(start(host_root)) == 0, capsys.readouterr().err
    assert services.transport_calls == 1 and len(bodies(host_root)) == 2
    unavailable(monkeypatch)
    code, _, errors = rpc(host_root, "again")
    assert "run refused (incompatible)" in errors, errors
    assert services.transport_calls == 1 and len(bodies(host_root)) == 2


def test_a_missing_runtime_cannot_reach_a_provider(
    host_root, monkeypatch, services, capsys
):
    unavailable(monkeypatch)
    headless(host_root, monkeypatch)
    assert durable_cli.durable_main(start(host_root)) == 0, capsys.readouterr().err
    # The model's ``codemode`` call names no bound tool.
    assert "codemode" not in declared(bodies(host_root)[0])
    assert services.transport_calls == 0 and services.bound == []


def test_a_runtime_that_fails_at_run_time_makes_no_provider_call(
    host_root, monkeypatch, services, capsys
):
    """The probe passed, but the runtime the script needs is gone: the
    script fails before the guest runs, so no paid call is made."""
    from pipy_harness.native.codemode import runtime

    missing = runtime.CodemodePaths(host_root / "missing")
    monkeypatch.setattr(durable_codemode, "runtime_paths", lambda: missing)
    headless(host_root, monkeypatch)
    assert durable_cli.durable_main(start(host_root)) == 0, capsys.readouterr().err
    assert len(bodies(host_root)) == 2
    assert services.transport_calls == 0


# -- the ordinary routes -------------------------------------------------------------


@pytest.fixture
def ordinary(tmp_path, monkeypatch):
    isolate(tmp_path, monkeypatch, auto_codemode=False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv(ENV, "1")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    return tmp_path


@needs_runtime
def test_an_explicit_selection_without_mcp_runs_a_script(
    ordinary, monkeypatch, services
):
    headless(ordinary, monkeypatch)
    code, streams = run(
        monkeypatch,
        ordinary,
        "--mode",
        "json",
        "--no-mcp",
        "--tools",
        "read,codemode",
        "hi",
    )
    assert code == 0, streams.stderr
    first = declared(bodies(ordinary)[0])
    assert sorted(first) == ["codemode", "read"]
    assert MODELS_LINE in first["codemode"]
    assert services.transport_calls == 1
    out = script_output(ordinary)
    assert out["stop"] == "stop" and "read" in out["all"]
    absent_everywhere(ordinary)
    (store,) = stores(ordinary)
    implementations = stored_tools(store, ordinary)
    assert "pi.codemode.codemode" in implementations
    assert "pi.codemode.models.classify" in implementations
    # Reopened by the next print: the same catalog, a new script.
    code, streams = run(
        monkeypatch,
        ordinary,
        "-p",
        "-c",
        "--no-mcp",
        "--tools",
        "read,codemode",
        "again",
    )
    assert code == 0, streams.stderr
    assert services.transport_calls == 2


def test_a_default_tools_setting_with_codemode_binds_it(
    ordinary, monkeypatch, services
):
    (ordinary / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": ["read", "codemode"]})
    )
    headless(ordinary, monkeypatch, "text(1)")
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "--no-mcp", "hi")
    assert code == 0, streams.stderr
    # ``defaultTools`` selects the built-ins; the extension tool stays.
    assert sorted(declared(bodies(ordinary)[0])) == ["codemode", "greet", "read"]


def test_a_code_mode_server_auto_enables_codemode(ordinary, monkeypatch, services):
    config = ordinary / "PIPY_CONFIG_HOME" / "mcp.json"
    data = json.loads(config.read_text())
    data["autoEnableCodemode"] = True
    config.write_text(json.dumps(data))
    headless(ordinary, monkeypatch, CODED)
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    first = declared(bodies(ordinary)[0])
    assert "codemode" in first and "mcp__srv__coded" not in first
    assert "greet" in first and "mcp__srv__echo" in first
    if real_runtime_skip_reason() is None:
        assert server_calls(ordinary) == [("coded", {"x": 1})]


def test_the_scripts_models_never_get_the_runtime_key(ordinary, monkeypatch, services):
    """``--api-key`` belongs to the session's model endpoint; a script row
    of the same provider name may name another endpoint (a gateway, a
    ``baseUrl`` override), so the scripts' catalog and paid calls never
    see the key (review rounds 1-3)."""
    headless(ordinary, monkeypatch, "text(1)")
    code, streams = run(
        monkeypatch,
        ordinary,
        "-p",
        "--no-session",
        "--no-mcp",
        "--native-provider",
        "openai",
        "--api-key",
        "fixture-runtime-key",
        "--tools",
        "read,codemode",
        "hi",
    )
    assert code == 0, streams.stderr
    assert services.bound == [()]


def _mcp_config(root: Path, **changes) -> None:
    config = root / "PIPY_CONFIG_HOME" / "mcp.json"
    data = json.loads(config.read_text())
    data["mcpServers"]["srv"].update(changes.pop("entry", {}))
    data.update(changes)
    config.write_text(json.dumps(data))


class StepWire(ScriptWire):
    """Request ``i`` of a prompt calls ``steps[i]`` (name, arguments);
    after the last step it answers ``done``."""

    def __init__(self, root: Path, steps: list[tuple[str, dict]]) -> None:
        super().__init__(root, "")
        self.steps = steps

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        with closing(sqlite3.connect(self.root / "effects.sqlite")) as db, db:
            db.execute("INSERT INTO providers VALUES (?)", (json.dumps(body),))
        index = sum(1 for m in body["messages"] if m["role"] == "assistant")
        message: dict[str, Any] = {"content": "done"}
        if index < len(self.steps):
            name, arguments = self.steps[index]
            message["tool_calls"] = [
                {
                    "id": f"call:{index}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
            ]
        return JsonResponse(
            200,
            {
                "choices": [
                    {
                        "message": message,
                        "finish_reason": "tool_calls"
                        if index < len(self.steps)
                        else "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )


def test_tool_search_loads_code_mode_tools_beside_codemode(
    ordinary, monkeypatch, services
):
    """A deferred server beside a code-mode tool with ``autoEnableCodemode``:
    the ordinary session offers ``codemode`` and ``tool_search``, which can
    load the code-mode tool too; the durable route binds it deferred, so
    the search loads it and the model calls it (review round 1)."""
    _mcp_config(ordinary, entry={"exposure": "deferred"}, autoEnableCodemode=True)
    headless(ordinary, monkeypatch)
    wire = StepWire(
        ordinary,
        [("tool_search", {"query": "coded"}), ("mcp__srv__coded", {"x": 1})],
    )
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=ordinary / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    monkeypatch.setattr(headless_durable, "headless_profile", lambda *_a, **_k: profile)
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    first, _, third = (declared(b) for b in bodies(ordinary))
    assert {"codemode", "tool_search"} <= set(first)
    assert "mcp__srv__coded" not in first and "mcp__srv__echo" not in first
    assert "mcp__srv__coded" in third
    assert server_calls(ordinary) == [("coded", {"x": 1})]


def _resource_server(root: Path) -> None:
    """``srv`` behind code mode, with one resource, auto-enabled."""
    _mcp_config(root, entry={"exposure": "codemode"}, autoEnableCodemode=True)
    scenario = root / "srv-scenario.json"
    body = json.loads(scenario.read_text())
    body["resources"] = [{"uri": "file:///a.txt", "name": "a"}]
    body["capabilities"] = {"tools": {}, "resources": {}}
    scenario.write_text(json.dumps(body))


def test_a_missing_runtime_does_not_refuse_script_only_resources(
    ordinary, monkeypatch, services
):
    """Without the runtime no code mode is installed, so the resource tools
    only scripts could call are unreachable, as in the ordinary session:
    nothing refuses (review round 2)."""
    _resource_server(ordinary)
    unavailable(monkeypatch)
    headless(ordinary, monkeypatch, "text(1)")
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert "codemode unavailable" in streams.stderr
    assert "codemode" not in declared(bodies(ordinary)[0])
    assert services.bound == []


def test_an_extension_named_codemode_does_not_refuse_script_only_resources(
    ordinary, monkeypatch, services
):
    """An extension named ``codemode`` keeps its place, so no code mode is
    installed and no script could call the resource tools: nothing refuses
    (review round 3)."""
    _resource_server(ordinary)
    _extension(ordinary, "codemode", _tool("other"))
    headless(ordinary, monkeypatch, "text(1)")
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert "codemode is not installed" in streams.stderr
    assert "codemode" not in declared(bodies(ordinary)[0])
    assert services.bound == []


@needs_runtime
def test_scripts_call_code_mode_resource_tools(ordinary, monkeypatch, services):
    """A code-mode server with resources and ``autoEnableCodemode``: the
    ordinary session's scripts call the resource tools; DE44y binds them
    (``callers=("tools",)``), so a durable script lists and reads, each
    call a keyed nested call, while the model is not offered them (DE44l
    refused this case by name)."""
    _resource_server(ordinary)
    scenario = ordinary / "srv-scenario.json"
    body = json.loads(scenario.read_text())
    body["resourceContents"] = {
        "file:///a.txt": [{"uri": "file:///a.txt", "text": "alpha"}]
    }
    scenario.write_text(json.dumps(body))
    headless(
        ordinary,
        monkeypatch,
        "listed = tools.list_mcp_resources(server='srv')\n"
        "read = tools.read_mcp_resource(server='srv', uri=listed['resources'][0]['uri'])\n"
        "text({'uris': [r['uri'] for r in listed['resources']],\n"
        "      'text': read['contents'][0]['text']})\n",
    )
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    first = declared(bodies(ordinary)[0])
    assert "codemode" in first and "read_mcp_resource" not in first
    assert script_output(ordinary) == {"uris": ["file:///a.txt"], "text": "alpha"}
    reads = [
        r["received"]["params"]["uri"]
        for r in records(ordinary)
        if r.get("received", {}).get("method") == "resources/read"
    ]
    assert reads == ["file:///a.txt"]


def test_auto_enable_off_binds_no_codemode_on_the_ordinary_route(
    ordinary, monkeypatch, services
):
    headless(ordinary, monkeypatch, "text(1)")
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert "codemode" not in declared(bodies(ordinary)[0])
    assert services.bound == []


def test_a_missing_runtime_drops_an_explicit_selection(ordinary, monkeypatch, services):
    """As the ordinary session: ``--tools codemode`` without the runtime
    registers no code mode, with the probe's warning."""
    unavailable(monkeypatch)
    headless(ordinary, monkeypatch)
    code, streams = run(
        monkeypatch,
        ordinary,
        "-p",
        "--no-session",
        "--no-mcp",
        "--tools",
        "read,codemode",
        "hi",
    )
    assert code == 0, streams.stderr
    assert "codemode unavailable" in streams.stderr
    assert sorted(declared(bodies(ordinary)[0])) == ["read"]
    assert services.transport_calls == 0 and services.bound == []


def test_codemode_mode_only_refuses_by_name(ordinary, monkeypatch, services):
    (ordinary / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"codemode": {"mode": "only"}})
    )
    headless(ordinary, monkeypatch)
    code, streams = run(
        monkeypatch, ordinary, "-p", "--no-mcp", "--tools", "read,codemode", "hi"
    )
    assert code == 2 and "codemode is not supported" in streams.stderr
    assert "only" in streams.stderr
    assert bodies(ordinary) == [] and stores(ordinary) == []


def test_tools_disabled_bind_no_codemode_on_the_ordinary_route(
    ordinary, monkeypatch, services
):
    probes: list[int] = []
    monkeypatch.setattr(selftest, "availability", lambda *a, **k: probes.append(1))
    headless(ordinary, monkeypatch)
    code, streams = run(monkeypatch, ordinary, "-p", "--no-session", "--no-tools", "hi")
    assert code == 0, streams.stderr
    assert declared(bodies(ordinary)[0]) == {}
    assert probes == [] and services.bound == [] and records(ordinary) == []


def test_an_extension_codemode_tool_wins_over_the_selection(
    ordinary, monkeypatch, services
):
    _extension(ordinary, "mine", _tool("codemode"))
    headless(ordinary, monkeypatch, "text(1)")
    code, streams = run(
        monkeypatch,
        ordinary,
        "-p",
        "--no-session",
        "--no-mcp",
        "--tools",
        "read,codemode",
        "hi",
    )
    assert code == 0, streams.stderr
    assert sorted(declared(bodies(ordinary)[0])) == ["codemode", "read"]
    assert services.bound == []
    assert greeted(ordinary) == []


# -- the ordinary SDK ----------------------------------------------------------------


def sdk_declared(root: Path, monkeypatch, **kwargs) -> dict[str, str]:
    """The tools the ordinary SDK's durable session declares first."""
    from test_ordinary_sdk import record_requests

    seen = record_requests(monkeypatch)
    wire = ScriptWire(root, "text(1)")
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    with sdk.create_product_session(
        workspace=root / "work", provider=profile, **kwargs
    ) as session:
        session.submit("hi")
    return {t.name: t.description for t in seen[0].available_tools}


def test_the_sdk_codemode_option_with_models_off(ordinary, monkeypatch, services):
    (ordinary / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": ["read", "codemode"]})
    )
    off = sdk_declared(ordinary, monkeypatch, codemode=CodemodeOptions(models=False))
    assert sorted(off) == ["codemode", "greet", "read"]
    assert MODELS_LINE not in off["codemode"]
    assert services.bound == []
    on = sdk_declared(ordinary, monkeypatch, codemode=CodemodeOptions())
    assert MODELS_LINE in on["codemode"]
    # Never the profile's runtime key: its endpoint is the caller's, the
    # scripts resolve theirs from the catalog (review rounds 2, 3).
    assert services.bound == [()]


def test_the_sdk_without_the_codemode_option_binds_none(
    ordinary, monkeypatch, services
):
    (ordinary / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": ["read", "codemode"]})
    )
    assert sorted(sdk_declared(ordinary, monkeypatch)) == ["greet", "read"]
    assert services.bound == []


def test_the_sdk_refuses_codemode_mode_only(ordinary, monkeypatch, services):
    from pipy_harness.product_durable import DurableOrdinaryUnsupported

    (ordinary / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": ["read", "codemode"]})
    )
    with pytest.raises(DurableOrdinaryUnsupported, match="codemode"):
        sdk_declared(ordinary, monkeypatch, codemode=CodemodeOptions(mode="only"))
