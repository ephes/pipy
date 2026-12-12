"""DE44l: extension, MCP and tool selections on the ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes (print, JSON, RPC, the
ordinary SDK; the terminal in ``test_adoption_rehearsal``) bind the catalog
the ordinary session binds: the built-in tools, the tools of the extensions
the command line activates and of its MCP servers, narrowed by
``--tools``, ``--exclude-tools``, ``--no-builtin-tools``, ``--no-tools`` and
``defaultTools``. They are bound through the explicit durable host's
adapters (``durable_host_agent``, ``tool_adapters``). The workspace is
``test_host_agent``'s: a global extension ``greet`` and the fake stdio MCP
server ``srv`` (``echo`` direct, ``coded`` behind code mode) as a real child
process. SQLite evidence comes from fresh processes: the print writer is
SIGKILLed between binding and the first extension or MCP call and JSON
mode recovers.
"""

from __future__ import annotations

import io
import json
import signal
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_host_agent import (
    greeted,
    offered,
    server_calls,
    server_closed,
)
from test_host_agent import workspace as host_workspace
from tool_support import CountedWire

from pipy_harness import cli, headless_durable, sdk

ENV = "PIPY_DURABLE_DEFAULT"
SUPPORT = str(Path(__file__).parent)
BUILTIN = ["bash", "edit", "find", "grep", "ls", "read", "write"]
CALLS = ("greet", "mcp__srv__echo")


def _auto_codemode(root: Path, value: bool) -> None:
    config = root / "PIPY_CONFIG_HOME" / "mcp.json"
    data = json.loads(config.read_text())
    data["autoEnableCodemode"] = value
    config.write_text(json.dumps(data))


@pytest.fixture
def root(tmp_path, monkeypatch):
    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    # ``coded`` stays unreachable, as in the ordinary session with this
    # setting; with it on the durable route installs code mode as the
    # ordinary session activates it (DE38c1, test_durable_codemode_host.py).
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    return tmp_path


def profile(root, wire):
    return sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def use_wire(root, monkeypatch, calls=CALLS):
    wire = CountedWire(root, calls)
    monkeypatch.setattr(
        headless_durable, "headless_profile", lambda *_a, **_k: profile(root, wire)
    )
    return wire


class Streams:
    def __init__(self, monkeypatch):
        self.out = io.BytesIO()
        self.err = io.StringIO()
        stdout = io.TextIOWrapper(self.out, encoding="utf-8", write_through=True)
        monkeypatch.setattr("sys.stdout", stdout)
        monkeypatch.setattr("sys.stderr", self.err)
        stdin = io.StringIO("")
        stdin.isatty = lambda: False  # type: ignore[method-assign]
        monkeypatch.setattr("sys.stdin", stdin)

    @property
    def stdout(self):
        return self.out.getvalue().decode("utf-8")

    @property
    def stderr(self):
        return self.err.getvalue()


def run(monkeypatch, root, *argv):
    streams = Streams(monkeypatch)
    code = cli.main([*argv, "--cwd", str(root / "work")])
    return code, streams


def _session_paths(root):
    return sorted(
        p
        for p in root.rglob("*")
        if p.suffix in (".sqlite", ".jsonl")
        and p.name != "effects.sqlite"
        and not p.name.startswith("srv-")
    )


def stores(root):
    return [p for p in _session_paths(root) if p.suffix == ".sqlite"]


def session_files(root):
    return [p.name for p in _session_paths(root)]


def stored_tools(store: Path, root: Path) -> list[str]:
    """The implementations of the store's bound catalog, read passively."""
    import asyncio

    async def read():
        product = await sdk.open_durable_product_session(store, workspace=root / "work")
        try:
            return product._header()["tools"]["tools"]
        finally:
            await product.close()

    rows = asyncio.run(asyncio.wait_for(read(), 60))
    return sorted(row["descriptor"]["implementation"] for row in rows.values())


# -- print and JSON: the catalog and its calls -----------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_binds_extension_and_mcp_tools_and_calls_each_once(
    root, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch)
    code, streams = run(monkeypatch, root, "-p", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert sorted(offered(root)[0]) == sorted([*BUILTIN, *CALLS])
    assert greeted(root) == [{"x": 1}]
    assert server_calls(root) == [("echo", {"x": 1})]
    # The host closed the MCP server with the session.
    assert server_closed(root)
    if not flags:
        (store,) = stores(root)
        assert stored_tools(store, root) == sorted(
            [
                "extension.greet.greet",
                "mcp.srv.echo",
                *(f"pipy.native.{name}" for name in BUILTIN),
            ]
        )
        # Reopened with the same selection: the same catalog is offered
        # again (the fixture answers without calls once history has results).
        code, streams = run(monkeypatch, root, "-p", "-c", "again")
        assert (code, streams.stdout) == (0, "done\n"), streams.stderr
        assert stores(root) == [store]
        assert sorted(offered(root)[-1]) == sorted([*BUILTIN, *CALLS])
        assert len(greeted(root)) == 1 and len(server_calls(root)) == 1
    else:
        assert session_files(root) == []


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["--tools", "read,greet"], ["greet", "read"]),
        (
            ["--exclude-tools", "greet,bash"],
            [n for n in BUILTIN if n != "bash"] + ["mcp__srv__echo"],
        ),
        (["--no-builtin-tools"], ["greet", "mcp__srv__echo"]),
        (
            ["--no-builtin-tools", "--tools", "+read"],
            ["greet", "mcp__srv__echo", "read"],
        ),
        (["--tools", "-bash"], [n for n in BUILTIN if n != "bash"] + list(CALLS)),
        (["-ne"], BUILTIN),
        (["-ne", "-e", "builtin:mcp"], [*BUILTIN, "mcp__srv__echo"]),
        (["--no-mcp"], [*BUILTIN, "greet"]),
        (["--no-tools"], []),
        # Without ``coded``, which ``tool_search`` would load (deferred).
        (
            ["--tools", "*", "--exclude-tools", "mcp__srv__coded"],
            [*BUILTIN, *CALLS, "tool_search"],
        ),
    ],
)
def test_json_binds_the_ordinary_tool_selection(root, monkeypatch, argv, expected):
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(
        monkeypatch, root, "--mode", "json", "--no-session", *argv, "hi"
    )
    assert code == 0, streams.stderr
    assert sorted(offered(root)[0]) == sorted(expected)
    assert json.loads(streams.stdout.splitlines()[-1]) == {"type": "agent_settled"}


def test_a_default_tools_setting_narrows_the_builtin_tools(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    (root / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": ["read", "ls"]})
    )
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "hi")
    assert code == 0, streams.stderr
    assert sorted(offered(root)[0]) == sorted(["ls", "read", *CALLS])
    (store,) = stores(root)
    assert "pipy.native.bash" not in stored_tools(store, root)


def test_an_explicit_extension_path_binds_its_tools_with_its_flag(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    extension = root / "work" / "shout.py"
    extension.write_text(
        "from pipy_harness.extensions import ExtensionFlag, ExtensionTool, ToolResult\n"
        "def activate(api):\n"
        "    api.register_flag(ExtensionFlag(name='loud', flag_type='boolean'))\n"
        "    api.register_tool(ExtensionTool(name='shout', description='Shout',\n"
        "        input_schema={'type': 'object'}, handler=lambda ctx, a: ToolResult('!')))\n",
        encoding="utf-8",
    )
    use_wire(root, monkeypatch, calls=())
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "--no-session",
        "-ne",
        "-e",
        str(extension),
        "--loud",
        "hi",
    )
    assert code == 0, streams.stderr
    assert sorted(offered(root)[0]) == sorted([*BUILTIN, "shout"])
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "--no-session",
        "-ne",
        "-e",
        str(extension),
        "--nope",
        "x",
    )
    assert code == 2 and "nope" in streams.stderr


# -- refusals before any file -----------------------------------------------------


HOOKED = (
    "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
    "def activate(api):\n"
    "    api.on('before_agent_start', lambda event, ctx: None)\n"
    "    api.register_tool(ExtensionTool(name='hooked', description='Hooked',\n"
    "        input_schema={'type': 'object'}, handler=lambda ctx, a: ToolResult('h')))\n"
)


@pytest.mark.parametrize(
    ("argv", "capability"),
    [
        # Code mode binds since DE38c1 (test_durable_codemode_host.py);
        # tool_call, tool_result and input hooks since DE44v
        # (test_ordinary_extension_hooks.py), every other event but
        # before_agent_start and mcp_servers_change since DE44z
        # (test_ordinary_extension_events.py).
        (["-p", "HOOKED", "hello"], "extension_hooks"),
        (["--mode", "json", "HOOKED", "hello"], "extension_hooks"),
    ],
)
def test_unbound_parts_of_the_catalog_refuse_by_name_before_any_file(
    root, monkeypatch, argv, capability
):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    if "HOOKED" in argv:
        hooked = root / "work" / "hooked.py"
        hooked.write_text(HOOKED, encoding="utf-8")
        at = argv.index("HOOKED")
        argv = [*argv[:at], "-e", str(hooked), *argv[at + 1 :]]
    code, streams = run(monkeypatch, root, *argv)
    assert code == 2, streams.stderr
    assert f"{capability} is not supported" in streams.stderr
    assert streams.stdout == "" and session_files(root) == []
    assert wire.calls == [] and greeted(root) == []
    # Extensions and MCP servers the refusal opened are closed again.
    assert server_closed(root) or server_calls(root) == []


@pytest.mark.parametrize(
    "argv", [["--tools", "read"], ["--no-mcp"], ["-ne"]], ids=["tools", "mcp", "ne"]
)
def test_reopening_with_another_catalog_takes_it_at_the_next_run(
    root, monkeypatch, argv
):
    """DE44p (test_ordinary_catalog_drift.py): the store takes the catalog
    of the open that continues it; it no longer refuses ``tools``."""
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "first")
    assert code == 0, streams.stderr
    (store,) = stores(root)
    code, streams = run(monkeypatch, root, "-p", "-c", *argv, "second")
    assert code == 0, streams.stderr
    assert len(wire.calls) == 2 and stores(root) == [store]
    assert sorted(offered(root)[-1]) != sorted(offered(root)[0])


# -- SIGKILL between binding and the first extension or MCP call -------------------


PRINT_PROGRAM = r"""
import os
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1]);cut=sys.argv[3]
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from generation_support import SPEC
from tool_support import CountedWire,counts
from pipy_harness import cli,headless_durable,product_durable,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
wire=CountedWire(root,('greet','mcp__srv__echo'))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
original_submit=product_durable.DurableBackedProductSession.submit_input
def submit(self,admitted):
    if cut=='bound': barrier(cut)
    return original_submit(self,admitted)
product_durable.DurableBackedProductSession.submit_input=submit
def committed(db):
    if cut!='tool-calls':return
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    if any(r['kind']=='pi.tool' for r in rows): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("cut", ["bound", "tool-calls"])
def test_a_kill_between_binding_and_the_first_tool_call_recovers_once(
    root, monkeypatch, cut
):
    with Child(PRINT_PROGRAM, str(root), SUPPORT, cut, home=root) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert greeted(root) == [] and server_calls(root) == []
    assert before["counts"]["providers"] == (0 if cut == "bound" else 1)
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=() if cut == "tool-calls" else CALLS)
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "after")
    assert code == 0, streams.stderr
    # Each tool ran once; the killed writer's MCP server ended with it.
    assert greeted(root) == [{"x": 1}]
    assert server_calls(root) == [("echo", {"x": 1})]
    lines = [json.loads(line) for line in streams.stdout.splitlines()]
    roles = [line["message"]["role"] for line in lines if line["type"] == "message_end"]
    assert "user" in roles and roles[-1] == "assistant"
    assert stores(root) == [store]
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        providers = db.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
    # Killed after binding: the next input's two requests (the killed input
    # was never admitted); killed after the tool-call response: the
    # recovered run's second request, then the next input's.
    assert providers == (2 if cut == "bound" else 3)
    assert len(wire.calls) == 2
    # Reopened twice more by independent owners: nothing runs again.
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert greeted(root) == [{"x": 1}] and len(server_calls(root)) == 1


# -- the ordinary SDK ---------------------------------------------------------------


def test_the_sdk_binds_the_ordinary_sdk_catalog(root, monkeypatch):
    from test_ordinary_sdk import Recording, record_requests

    from pipy_harness.native.agent.system_messages import tool_declaration
    from pipy_harness.native.mcp.options import McpOptions

    workspace = root / "work"
    ordinary = Recording()
    with sdk.create_product_session(
        workspace=workspace, provider=ordinary, mcp=McpOptions()
    ) as session:
        session.submit("compare me")
    [expected] = ordinary.requests

    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    wire = CountedWire(root, CALLS)
    with sdk.create_product_session(
        workspace=workspace, provider=profile(root, wire), mcp=McpOptions()
    ) as session:
        result = session.submit("compare me")
    actual = seen[0]
    names = sorted(t.name for t in actual.available_tools)
    assert names == sorted([*BUILTIN, *CALLS])
    assert [tool_declaration(t) for t in actual.available_tools] == [
        tool_declaration(t) for t in expected.available_tools
    ]
    assert actual.system_prompt == expected.system_prompt
    assert result.tool_invocation_count == 2
    assert greeted(root) == [{"x": 1}] and server_calls(root) == [("echo", {"x": 1})]
    assert server_closed(root)


def test_the_sdk_without_mcp_binds_the_extension_tools_only(root, monkeypatch):
    from test_ordinary_sdk import record_requests

    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, Wire())
    ) as session:
        session.submit("hi")
    assert sorted(t.name for t in seen[0].available_tools) == sorted(
        [*BUILTIN, "greet"]
    )
    assert server_calls(root) == [] and not (root / "srv-record.jsonl").exists()


def test_the_sdk_opens_a_print_store_with_its_catalog(root, monkeypatch):
    from pipy_harness.native.mcp.options import McpOptions

    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "first")
    assert code == 0, streams.stderr
    (store,) = stores(root)
    workspace = root / "work"
    # Without MCP the catalog differs: the store would take it at its next
    # run (DE44p); with the same option it opens as it was created.
    wire = CountedWire(root, CALLS)
    with sdk.open_product_session(
        workspace=workspace,
        session_path=store,
        provider=profile(root, wire),
        mcp=McpOptions(),
    ) as session:
        result = session.submit("second")
    assert result.tool_invocation_count == 2
    assert greeted(root) == [{"x": 1}] and len(server_calls(root)) == 1


def test_the_sdk_binds_extension_resources(root, monkeypatch):
    """DE44l bound the extension options (DE44m the rest of ``resources``,
    test_ordinary_start.py)."""
    from pipy_harness.native.resource_loading import RuntimeResourceOptions

    monkeypatch.setenv(ENV, "1")
    # Extension options are bound: -ne drops the global extension.
    from test_ordinary_sdk import record_requests

    seen = record_requests(monkeypatch)
    with sdk.create_product_session(
        workspace=root / "work",
        provider=profile(root, Wire()),
        resources=RuntimeResourceOptions(no_extensions=True),
    ) as session:
        session.submit("hi")
    assert sorted(t.name for t in seen[0].available_tools) == BUILTIN


# -- RPC ------------------------------------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_ordinary_rpc_calls_extension_and_mcp_tools(root, monkeypatch, flags):
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness import durable_cli

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    # ``use_rpc_wire`` replaces the profile builders; restore them afterwards.
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    wire = CountedWire(root, CALLS)
    use_rpc_wire(wire, root)
    argv = (
        "--mode",
        "rpc",
        "--native-provider",
        "openai",
        "--native-model",
        "gpt-test",
    )
    rpc = Ordinary(root, *argv, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "go"})["success"]
        rpc.until(ends(1))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [m["role"] for m in messages] == [
            "user",
            "assistant",
            "toolResult",
            "toolResult",
            "assistant",
        ]
    finally:
        assert rpc.close() == 0
    assert sorted(offered(root)[0]) == sorted([*BUILTIN, *CALLS])
    assert greeted(root) == [{"x": 1}] and server_calls(root) == [("echo", {"x": 1})]
    assert server_closed(root)
    assert bool(stores(root)) is not bool(flags)


def test_the_ordinary_rpc_clones_a_session_bound_with_extension_and_mcp_tools(
    root, monkeypatch
):
    """DE44q (lifts DE44l limit 2): a child copies the agent's prompt-section
    row as prompt state, binds the same catalog and sends the parent's
    request; its tools are not called again."""
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness import durable_cli

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    wire = CountedWire(root, CALLS)
    use_rpc_wire(wire, root)
    argv = (
        "--mode",
        "rpc",
        "--native-provider",
        "openai",
        "--native-model",
        "gpt-test",
    )
    rpc = Ordinary(root, *argv)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "go"})["success"]
        rpc.until(ends(1))
        parent = ask(rpc, {"id": "s", "type": "get_state"})["data"]["sessionFile"]
        listed = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert ask(rpc, {"id": "c", "type": "clone"})["success"]
        cloned = ask(rpc, {"id": "s2", "type": "get_state"})["data"]["sessionFile"]
        child = ask(rpc, {"id": "m2", "type": "get_messages"})["data"]["messages"]
        assert child == listed
        bodies = []
        for name, path in (("child", None), ("parent", parent)):
            if path is not None:
                switch = {"id": "w", "type": "switch_session", "sessionPath": path}
                assert ask(rpc, switch)["success"]
            reply = ask(rpc, {"id": name, "type": "prompt", "message": "next"})
            assert reply["success"], reply
            rpc.until(ends(1))
            bodies.append(wire.calls[-1][1]["body"])
        assert bodies[0] == bodies[1]
    finally:
        assert rpc.close() == 0
    assert len(stores(root)) == 2
    assert greeted(root) == [{"x": 1}] and server_calls(root) == [("echo", {"x": 1})]
    # The child replays the copied row: its run wrote no prompt-section
    # entry of its own, the parent's first run did.
    assert "pi.system" in entry_kinds(Path(parent), root)
    assert "pi.system" not in entry_kinds(Path(cloned), root)


def entry_kinds(store: Path, root: Path) -> list[str]:
    from pipy_harness.durable_viewer import open_durable_viewer
    from pipy_harness.native.durable.inspection_read import entries

    with open_durable_viewer(store, workspace=root / "work") as viewer:
        rows = viewer._stable(lambda: entries(viewer._storage, viewer.conversation_id))
    return [rows[key].to_tree()["kind"] for key in sorted(rows)]


# -- review round 1 -----------------------------------------------------------------


def test_project_trust_is_resolved_as_the_ordinary_start_resolves_it(root, monkeypatch):
    """A global extension's ``project_trust`` decision binds the durable
    route too: with ``trusted: no`` the project's extension is not loaded,
    whatever ``defaultProjectTrust`` says."""
    monkeypatch.setenv(ENV, "1")
    config = root / "PIPY_CONFIG_HOME"
    (config / "settings.json").write_text(json.dumps({"defaultProjectTrust": "always"}))
    (config / "extensions" / "trust.py").write_text(
        "def activate(api):\n"
        "    @api.on('project_trust')\n"
        "    def trust(event, ctx):\n"
        "        return {'trusted': 'no'}\n",
        encoding="utf-8",
    )
    project = root / "work" / ".pipy" / "extensions"
    project.mkdir(parents=True)
    (project / "proj.py").write_text(
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='proj', description='Project',\n"
        "        input_schema={'type': 'object'}, handler=lambda ctx, a: ToolResult('p')))\n",
        encoding="utf-8",
    )
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert "proj" not in offered(root)[0]
    assert sorted(offered(root)[0]) == sorted([*BUILTIN, *CALLS])


def test_an_extension_named_mcp_keeps_its_tools_beside_the_servers(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    (root / "PIPY_CONFIG_HOME" / "extensions" / "mcp.py").write_text(
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='mine', description='Mine',\n"
        "        input_schema={'type': 'object'}, handler=lambda ctx, a: ToolResult('m')))\n",
        encoding="utf-8",
    )
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert sorted(offered(root)[0]) == sorted([*BUILTIN, *CALLS, "mine"])


def test_the_sdk_reserves_the_callers_tool_names(root, monkeypatch):
    """A caller tool named like an extension tool wins, as in the ordinary
    SDK: the extension's ``greet`` is not activated."""
    from tool_support import Keyed, counts

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    monkeypatch.setenv(ENV, "1")
    port = Keyed(root, "greet")
    tools = {"greet": ToolRegistration(port, "caller.greet", "1")}
    wire = CountedWire(root, ("greet",))
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire), tools=tools
    ) as session:
        result = session.submit("hi")
    assert offered(root)[0] == ["greet"]
    assert result.tool_invocation_count == 1
    assert greeted(root) == [] and counts(root)["calls"] == 1


def _rewrite_server(root, **changes):
    config = root / "PIPY_CONFIG_HOME" / "mcp.json"
    value = json.loads(config.read_text())
    value["mcpServers"]["srv"].update(changes.pop("entry", {}))
    config.write_text(json.dumps(value))
    scenario = root / "srv-scenario.json"
    body = json.loads(scenario.read_text())
    body.update(changes)
    scenario.write_text(json.dumps(body))


def test_tool_search_follows_the_ordinary_selection(root, monkeypatch):
    """``-ne -e builtin:mcp`` keeps the built-in ``tool_search`` off, as the
    ordinary run does, also with a deferred MCP tool."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(root, entry={"exposure": "deferred"})
    use_wire(root, monkeypatch, calls=())
    code, streams = run(
        monkeypatch,
        root,
        "--mode",
        "json",
        "--no-session",
        "-ne",
        "-e",
        "builtin:mcp",
        "hi",
    )
    assert code == 0, streams.stderr
    assert sorted(offered(root)[0]) == BUILTIN


def test_mcp_resource_tools_refuse_by_name(root, monkeypatch):
    """The ordinary session offers the MCP resource tools for a server with
    resources; the durable binding has no registry form for them, so it
    refuses instead of dropping them, unless the filters exclude them."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(
        root,
        resources=[{"uri": "file:///a.txt", "name": "a"}],
        capabilities={"tools": {}, "resources": {}},
    )
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "hi")
    assert code == 2 and "mcp_resources is not supported" in streams.stderr
    assert session_files(root) == [] and wire.calls == []
    excluded = "list_mcp_resources,list_mcp_resource_templates,read_mcp_resource"
    code, streams = run(monkeypatch, root, "-p", "--exclude-tools", excluded, "hi")
    assert code == 0, streams.stderr


def test_a_session_without_extension_or_mcp_tools_binds_no_agent(root, monkeypatch):
    """With every extension and MCP tool filtered out, a configured server
    alone does not bind an agent: the store is a DE44i store without
    ``pi.system`` rows."""
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--tools", "read", "hi")
    assert code == 0, streams.stderr
    assert offered(root)[0] == ["read"]
    (store,) = stores(root)
    with closing(sqlite3.connect(store)) as db:
        records = [
            bytes(r).decode() for (r,) in db.execute("SELECT record FROM entries")
        ]
    assert not [r for r in records if '"pi.system"' in r]


# -- review round 2 -----------------------------------------------------------------


def test_a_deferred_server_brings_tool_search_as_the_ordinary_discovery_does(
    root, monkeypatch
):
    """With the default flags the ordinary MCP discovery activates
    ``tool_search`` for a deferred server; the durable route binds it and
    reaches the deferred tool through it."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(root, entry={"exposure": "deferred", "toolExposure": {}})
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert sorted(offered(root)[0]) == sorted([*BUILTIN, "greet", "tool_search"])


def test_a_callers_tool_search_is_its_own_tool(root, monkeypatch):
    """An SDK caller's ``tool_search`` is an ordinary tool of the caller's:
    no built-in ``tool_search`` is installed beside it, also with a
    deferred server."""
    from tool_support import Keyed, counts

    from pipy_harness.native.durable.tool_execution import ToolRegistration
    from pipy_harness.native.mcp.options import McpOptions

    monkeypatch.setenv(ENV, "1")
    _rewrite_server(root, entry={"exposure": "deferred"})
    port = Keyed(root, "tool_search")
    tools = {"tool_search": ToolRegistration(port, "caller.search", "1")}
    wire = CountedWire(root, ("tool_search",))
    with sdk.create_product_session(
        workspace=root / "work",
        provider=profile(root, wire),
        tools=tools,
        mcp=McpOptions(),
    ) as session:
        result = session.submit("hi")
    assert sorted(offered(root)[0]) == ["greet", "tool_search"]
    assert result.tool_invocation_count == 1 and counts(root)["calls"] == 1


def test_a_shadowed_resource_tool_name_does_not_refuse(root, monkeypatch):
    """An extension tool named like an MCP resource tool wins, as in the
    ordinary composition: nothing refuses and the extension's tool is
    offered."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(
        root,
        resources=[{"uri": "file:///a.txt", "name": "a"}],
        capabilities={"tools": {}, "resources": {}},
    )
    (root / "PIPY_CONFIG_HOME" / "extensions" / "res.py").write_text(
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        "def activate(api):\n"
        "    for name in ('list_mcp_resources', 'list_mcp_resource_templates',\n"
        "                 'read_mcp_resource'):\n"
        "        api.register_tool(ExtensionTool(name=name, description=name,\n"
        "            input_schema={'type': 'object'},\n"
        "            handler=lambda ctx, a: ToolResult('r')))\n",
        encoding="utf-8",
    )
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert "read_mcp_resource" in offered(root)[0]


def test_resource_tools_tool_search_can_load_refuse(root, monkeypatch):
    """``--tools tool_search`` with a deferred server that has resources:
    ``tool_search`` could load the resource tools, so the route refuses."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(
        root,
        entry={"exposure": "deferred"},
        resources=[{"uri": "file:///a.txt", "name": "a"}],
        capabilities={"tools": {}, "resources": {}},
    )
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--tools", "tool_search", "hi")
    assert code == 2 and "mcp_resources is not supported" in streams.stderr
    assert session_files(root) == [] and wire.calls == []


def test_the_rpc_profile_reads_the_catalogs_settings(root, monkeypatch):
    """The RPC provider profile reads the settings the catalog was bound
    under, so one trust decision (the extension's) governs both."""
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import profile as rpc_profile

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    config = root / "PIPY_CONFIG_HOME"
    (config / "settings.json").write_text(json.dumps({"defaultProjectTrust": "never"}))
    (config / "extensions" / "trust.py").write_text(
        "def activate(api):\n"
        "    @api.on('project_trust')\n"
        "    def trust(event, ctx):\n"
        "        return {'trusted': 'yes'}\n",
        encoding="utf-8",
    )
    (root / "work" / ".pipy").mkdir()
    (root / "work" / ".pipy" / "settings.json").write_text("{}")
    trusted: list[bool] = []
    wire = CountedWire(root, ())

    def build(args, workspace, settings):
        trusted.append(settings.project_trusted)
        return rpc_profile(root, wire)

    # DE44m: the RPC start resolves its profile as the print route does.
    monkeypatch.setattr(headless_durable, "headless_profile", build)
    rpc = Ordinary(
        root,
        "--mode",
        "rpc",
        "--native-provider",
        "openai",
        "--native-model",
        "gpt-test",
        "--no-session",
    )
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "go"})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    assert trusted == [True]


# -- review round 3 -----------------------------------------------------------------


def _extension(root: Path, name: str, body: str) -> None:
    (root / "PIPY_CONFIG_HOME" / "extensions" / f"{name}.py").write_text(
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        "def activate(api):\n" + body,
        encoding="utf-8",
    )


def _tool(name: str, extra: str = "") -> str:
    return (
        f"    api.register_tool(ExtensionTool(name={name!r}, description='x',\n"
        f"        input_schema={{'type': 'object'}}{extra},\n"
        "        handler=lambda ctx, a: ToolResult('x')))\n"
    )


def test_code_mode_tools_tool_search_could_load_bind_deferred(root, monkeypatch):
    """With a deferred server ``tool_search`` is active, and the ordinary
    search loads code-mode tools too (``coded``, with ``autoEnableCodemode``
    off): the durable binding offers them to its ``tool_search`` (deferred,
    DE38c1 review round 1), so nothing refuses and ``coded`` is not
    declared from the start."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(root, entry={"exposure": "deferred"})
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    first = offered(root)[0]
    assert "tool_search" in first and "mcp__srv__coded" not in first
    assert len(wire.calls) == 1


def test_an_extension_named_tool_search_refuses(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    _extension(root, "tool-search", _tool("other"))
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "hi")
    assert code == 2 and "'tool-search' is reserved" in streams.stderr
    assert session_files(root) == [] and wire.calls == []


def test_a_hidden_extension_tool_search_keeps_the_builtin_off(root, monkeypatch):
    """A ``hidden`` extension tool named ``tool_search`` owns the name in
    the ordinary composition: no built-in search for a deferred server."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(root, entry={"exposure": "deferred", "toolExposure": {}})
    _extension(root, "shadow", _tool("tool_search", ", exposure='hidden'"))
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert sorted(offered(root)[0]) == sorted([*BUILTIN, "greet"])


def test_direct_resource_tools_search_cannot_load_do_not_refuse(root, monkeypatch):
    """``--tools tool_search`` with a direct resource server: the ordinary
    search cannot load the resource tools, so nothing refuses."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(
        root,
        resources=[{"uri": "file:///a.txt", "name": "a"}],
        capabilities={"tools": {}, "resources": {}},
    )
    use_wire(root, monkeypatch, calls=())
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "--no-session",
        "--tools",
        "tool_search",
        "--exclude-tools",
        "mcp__srv__coded",
        "hi",
    )
    assert code == 0, streams.stderr


def test_an_extension_codemode_tool_keeps_a_code_mode_server_bindable(
    root, monkeypatch
):
    """An extension tool named ``codemode`` owns the name: the built-in is
    never registered, so a code-mode server does not refuse."""
    monkeypatch.setenv(ENV, "1")
    _auto_codemode(root, True)
    _extension(root, "mine", _tool("codemode"))
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert "codemode" in offered(root)[0]


def test_the_selection_never_probes_code_mode(root, monkeypatch):
    """A wildcard allowlist does not start the code-mode self-test."""
    from pipy_harness.native.codemode import selftest

    probes: list[int] = []

    def probe(*_a, **_k):
        probes.append(1)
        raise AssertionError("probed")

    monkeypatch.setattr(selftest, "availability", probe)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "--no-session",
        "--tools",
        "*",
        "--exclude-tools",
        "mcp__srv__coded",
        "hi",
    )
    assert code == 0, streams.stderr
    assert probes == []


# -- review round 4 -----------------------------------------------------------------


def test_a_selection_naming_a_deferred_tool_refuses(root, monkeypatch):
    """The ordinary session declares a deferred tool the allowlist names from
    the start; the durable binding would offer it only after a search."""
    monkeypatch.setenv(ENV, "1")
    _extension(root, "lazy", _tool("lazy", ", exposure='deferred'"))
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "--tools",
        "+tool_search,+lazy",
        "--exclude-tools",
        "mcp__srv__coded",
        "hi",
    )
    assert code == 2 and "deferred_tools is not supported" in streams.stderr
    assert "lazy" in streams.stderr
    assert session_files(root) == [] and wire.calls == []


def test_an_extension_tool_that_reaches_tools_refuses(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    _extension(root, "mine", _tool("codemode", ", reaches_tools=lambda i: 'all'"))
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "hi")
    assert code == 2 and "reaching_tools is not supported" in streams.stderr
    assert session_files(root) == [] and wire.calls == []
    code, streams = run(
        monkeypatch, root, "-p", "--no-session", "--exclude-tools", "codemode", "hi"
    )
    assert code == 0, streams.stderr


def test_a_tool_search_extension_without_tools_refuses(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    (root / "PIPY_CONFIG_HOME" / "extensions" / "tool-search.py").write_text(
        "def activate(api):\n    pass\n", encoding="utf-8"
    )
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "hi")
    assert code == 2 and "'tool-search' is reserved" in streams.stderr
    assert session_files(root) == [] and wire.calls == []


def test_every_round_renders_the_system_prompt_once(root, monkeypatch):
    """A tool round's request renders the run's template again (review
    round 2): the deferred server's section is not repeated inside the
    previous round's prompt."""
    import sqlite3
    from contextlib import closing

    monkeypatch.setenv(ENV, "1")
    _rewrite_server(root, entry={"exposure": "deferred"})
    use_wire(root, monkeypatch, calls=("greet",))
    code, streams = run(
        monkeypatch, root, "-p", "--exclude-tools", "mcp__srv__coded", "hello"
    )
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        bodies = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]
    systems = [
        [m["content"] for m in body["messages"] if m["role"] in ("system", "developer")]
        for body in bodies
    ]
    assert len(systems) == 2 and systems[0] and systems[1] == systems[0]
    assert json.dumps(systems[1]).count("srv") == json.dumps(systems[0]).count("srv")
    assert json.dumps(systems[0]).count("srv") >= 1
