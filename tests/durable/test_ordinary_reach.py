"""DE44y: MCP resource tools, reaching tools and named deferred tools on the
ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes bind what DE44l refused
by name (``mcp_resources``, ``reaching_tools``, ``deferred_tools``):

* the MCP resource tools (``list_mcp_resources``,
  ``list_mcp_resource_templates``, ``read_mcp_resource``) as registry tools
  of the ``pipy.mcp`` extension with the exposure the ordinary session gives
  them, compared with the ordinary SDK (declarations and results);
* an extension tool that declares ``reaches_tools``: its ``ctx.execute_tool``
  calls are the durable keyed nested calls (DE24b), each kept by its intent,
  receipt and admission, and the code-mode and deferred tools the ordinary
  ``ctx.tools`` lists are bound for it; compared with the ordinary SDK;
* a deferred tool the selection names, declared from the start as the
  ordinary session declares it; another selection takes effect at the next
  run boundary (DE44p).

The workspace is ``test_ordinary_extension_catalog``'s (global extension
``greet``, fake stdio MCP server ``srv`` as a real child process). SQLite
evidence comes from fresh processes: a print writer is SIGKILLed after a
resource read's receipt, after a reached call's receipt (its caller still
running) and after the caller's receipt; JSON mode recovers each without a
second side effect.
"""

from __future__ import annotations

import json
import signal
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from generation_support import Wire
from sqlite_child_support import Child
from test_host_agent import greeted, records, server_calls
from test_host_agent import workspace as host_workspace
from test_ordinary_extension_catalog import (
    BUILTIN,
    ENV,
    SUPPORT,
    _auto_codemode,
    _extension,
    _rewrite_server,
    _tool,
    offered,
    profile,
    run,
    session_files,
    stored_tools,
    stores,
)

from pipy_harness import headless_durable, sdk
from pipy_harness.native.http import JsonResponse

RESOURCE_TOOLS = [
    "list_mcp_resources",
    "list_mcp_resource_templates",
    "read_mcp_resource",
]
URI = "file:///a.txt"
RESOURCE_CALLS: tuple[tuple[str, dict[str, str]], ...] = (
    ("list_mcp_resources", {}),
    ("read_mcp_resource", {"server": "srv", "uri": URI}),
)
REACH = (
    "import json\n"
    "def reach(ctx, arguments):\n"
    "    first = ctx.execute_tool('greet', {'x': 3})\n"
    "    second = ctx.execute_tool('mcp__srv__coded', {'x': 4})\n"
    "    return ToolResult(json.dumps([\n"
    "        [first.result.content, first.is_error],\n"
    "        [second.result.content, second.is_error],\n"
    "        [[t.name, t.exposure, t.output_schema is not None,\n"
    "          t.reaches_tools is not None] for t in ctx.tools],\n"
    "    ]))\n"
    "def activate(api):\n"
    "    api.register_tool(ExtensionTool(name='reach', description='Reach',\n"
    "        input_schema={'type': 'object'}, handler=reach,\n"
    "        reaches_tools=lambda arguments: 'all'))\n"
)


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_catalog``'s workspace; ``srv`` offers one
    resource."""
    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    _rewrite_server(
        tmp_path,
        resources=[{"uri": URI, "name": "a", "mimeType": "text/plain"}],
        resourceContents={
            URI: [{"uri": URI, "mimeType": "text/plain", "text": "alpha"}]
        },
        capabilities={"tools": {}, "resources": {}},
    )
    return tmp_path


class ArgWire(Wire):
    """``tool_support.CountedWire`` with each call's own arguments: the first
    request of a prompt calls ``calls`` (name, arguments), a request after a
    tool result answers ``done``. Each body is recorded in
    ``effects.sqlite``."""

    def __init__(self, root: Path, calls) -> None:
        super().__init__()
        self.root, self.planned = root, tuple(calls)

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        with closing(sqlite3.connect(self.root / "effects.sqlite")) as db, db:
            db.execute(
                "INSERT INTO providers VALUES (?)", (json.dumps(body, sort_keys=True),)
            )
        self.calls.append((url, kwargs))
        following = any(m["role"] == "tool" for m in body["messages"])
        message: dict = {"content": "done"}
        if self.planned and not following:
            message["tool_calls"] = [
                {
                    "id": f"call:{i}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
                for i, (name, arguments) in enumerate(self.planned)
            ]
        finish = "tool_calls" if "tool_calls" in message else "stop"
        return JsonResponse(
            200,
            {
                "choices": [{"message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )


class Scripted:
    """An ordinary tool-capable provider: the first request of a prompt
    calls ``calls``, the one after the tool results answers ``done``."""

    name = "openai"
    model_id = "gpt-test"
    supports_tool_calls = True

    def __init__(self, calls) -> None:
        self.planned = tuple(calls)
        self.requests: list[object] = []

    def complete(self, request, **_kwargs):
        from pipy_harness.models import HarnessStatus
        from pipy_harness.native.agent.messages import AgentToolResultMessage
        from pipy_harness.native.models import ProviderResult, ProviderToolCall

        self.requests.append(request)
        following = any(isinstance(m, AgentToolResultMessage) for m in request.messages)
        now = datetime.now(UTC)
        return ProviderResult(
            status=HarnessStatus.SUCCEEDED,
            provider_name=self.name,
            model_id=self.model_id,
            started_at=now,
            ended_at=now,
            final_text="done",
            tool_calls=()
            if following
            else tuple(
                ProviderToolCall(f"call:{i}", name, json.dumps(arguments))
                for i, (name, arguments) in enumerate(self.planned)
            ),
        )


def _module(root: Path, name: str, source: str) -> None:
    (root / "PIPY_CONFIG_HOME" / "extensions" / f"{name}.py").write_text(
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n" + source,
        encoding="utf-8",
    )


def use_wire(root, monkeypatch, calls) -> ArgWire:
    wire = ArgWire(root, calls)
    monkeypatch.setattr(
        headless_durable, "headless_profile", lambda *_a, **_k: profile(root, wire)
    )
    return wire


def reads(root: Path) -> list[str]:
    return [
        r["received"]["params"]["uri"]
        for r in records(root)
        if r.get("received", {}).get("method") == "resources/read"
    ]


def tool_results(request, *, details: bool = False) -> list[tuple]:
    """The tool results a request sends: text, error flag and, with
    ``details``, the result details."""
    from pipy_harness.native.agent.messages import AgentToolResultMessage

    return [
        (m.content.value, m.is_error)
        + ((json.dumps(m.details, sort_keys=True, default=str),) if details else ())
        for m in request.messages
        if isinstance(m, AgentToolResultMessage)
    ]


def compare_with_the_ordinary_sdk(root, monkeypatch, calls):
    """The first and second request of the ordinary SDK and of the durable
    SDK (Memory) for one prompt that makes ``calls``."""
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.mcp.options import McpOptions

    workspace = root / "work"
    ordinary = Scripted(calls)
    with sdk.create_product_session(
        workspace=workspace, provider=ordinary, mcp=McpOptions()
    ) as session:
        session.submit("compare me")
    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    with sdk.create_product_session(
        workspace=workspace,
        provider=profile(root, ArgWire(root, calls)),
        mcp=McpOptions(),
    ) as session:
        result = session.submit("compare me")
    assert result.tool_invocation_count == len(calls)
    return ordinary.requests, seen


def declarations(request) -> list:
    from pipy_harness.native.agent.system_messages import tool_declaration

    return [tool_declaration(t) for t in request.available_tools]


# -- MCP resource tools ----------------------------------------------------------------


def test_resource_tools_are_declared_and_answer_as_the_ordinary_sdk(root, monkeypatch):
    (expected_first, expected_second), (first, second) = compare_with_the_ordinary_sdk(
        root, monkeypatch, RESOURCE_CALLS
    )
    names = [t.name for t in first.available_tools]
    assert names[-3:] == RESOURCE_TOOLS
    assert declarations(first) == declarations(expected_first)
    assert first.system_prompt == expected_first.system_prompt
    # Text, error flag and details (``server``, ``tool``) as the ordinary
    # session's.
    assert tool_results(second, details=True) == tool_results(
        expected_second, details=True
    )
    results = tool_results(second)
    listed = json.loads(results[0][0])
    assert listed["resources"][0]["uri"] == URI and not results[0][1]
    assert results[1] == ("alpha", False)
    # One read per session.
    assert reads(root) == [URI, URI]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_binds_the_resource_tools_and_reads_once(root, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, RESOURCE_CALLS)
    code, streams = run(monkeypatch, root, "-p", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    first = offered(root)[0]
    assert sorted(first[:7]) == BUILTIN
    assert first[7:] == ["greet", "mcp__srv__echo", *RESOURCE_TOOLS]
    assert reads(root) == [URI]
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)
    implementations = stored_tools(store, root)
    for name in RESOURCE_TOOLS:
        assert f"mcp-resources.{name}" in implementations
    # Reopened with the same selection: the same offer, nothing read again.
    code, streams = run(monkeypatch, root, "-p", "-c", "again")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert offered(root)[-1] == offered(root)[0]
    assert reads(root) == [URI] and stores(root) == [store]


def test_json_offers_resource_tools_tool_search_loads(root, monkeypatch):
    """A deferred server with resources under ``--tools tool_search``: the
    ordinary search can load the resource tools, so the durable binding
    offers them to its ``tool_search`` (deferred) instead of refusing."""
    monkeypatch.setenv(ENV, "1")
    _rewrite_server(root, entry={"exposure": "deferred"})
    use_wire(root, monkeypatch, (("tool_search", {"query": "read_mcp_resource"}),))
    code, streams = run(
        monkeypatch,
        root,
        "--mode",
        "json",
        "--no-session",
        "--tools",
        "tool_search",
        "--exclude-tools",
        "mcp__srv__coded",
        "hi",
    )
    assert code == 0, streams.stderr
    first, second = offered(root)
    assert first == ["tool_search"]
    assert "read_mcp_resource" in second


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_ordinary_rpc_calls_the_resource_tools(root, monkeypatch, flags):
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness import durable_cli

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    use_rpc_wire(ArgWire(root, RESOURCE_CALLS), root)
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
    finally:
        assert rpc.close() == 0
    assert [m["role"] for m in messages] == [
        "user",
        "assistant",
        "toolResult",
        "toolResult",
        "assistant",
    ]
    assert "alpha" in json.dumps(messages[3])
    assert offered(root)[0][-3:] == RESOURCE_TOOLS
    assert reads(root) == [URI]
    assert bool(stores(root)) is not bool(flags)


def test_the_terminal_catalog_binds_the_resource_tools(root):
    """The terminal and line mode bind through ``cli_catalog`` as print does."""
    from pipy_harness.cli import build_parser
    from pipy_harness.native.settings import SettingsManager
    from pipy_harness.ordinary_catalog import cli_catalog

    workspace = root / "work"
    args = build_parser().parse_args(["repl", "--cwd", str(workspace)])
    settings = SettingsManager.for_workspace(workspace, project_trusted=False)
    catalog = cli_catalog(
        args, settings, workspace, "the suffix", notify=lambda _m: None
    )
    try:
        assert catalog.agent is not None
        bound = {
            tool.name: extension.name
            for extension, tool in catalog.agent.registry.snapshot().tools()
        }
    finally:
        catalog.close()
    assert {bound[name] for name in RESOURCE_TOOLS} == {"pipy.mcp"}


# -- reaching tools --------------------------------------------------------------------


def test_a_reaching_tool_reaches_as_in_the_ordinary_sdk(root, monkeypatch):
    _module(root, "reacher", REACH)
    (expected_first, expected_second), (first, second) = compare_with_the_ordinary_sdk(
        root, monkeypatch, (("reach", {}),)
    )
    assert declarations(first) == declarations(expected_first)
    # The text the model reads, with what ``ctx.tools`` listed, as the
    # ordinary session's (its details differ: DE44y limit 2).
    results = tool_results(second)
    assert results == tool_results(expected_second)
    reached = json.loads(results[0][0])
    assert reached[:2] == [["greeted", False], ['{"x": 4}', False]]
    listed = {name: rest for name, *rest in reached[2]}
    assert {"mcp__srv__coded", "read_mcp_resource", "greet"} <= set(listed)
    # The ports' own metadata (review round 1): exposure, output schema,
    # reach.
    assert listed["mcp__srv__coded"][0] == "deferred"
    assert listed["read_mcp_resource"] == ["direct", True, False]
    assert listed["reach"] == ["direct", False, True]
    # Each reached tool ran once per session.
    assert greeted(root) == [{"x": 3}, {"x": 3}]
    assert server_calls(root) == [("coded", {"x": 4}), ("coded", {"x": 4})]


def test_a_hidden_extension_tool_owns_a_resource_tools_name(root, monkeypatch):
    """A ``hidden`` extension tool named ``read_mcp_resource`` shadows the
    resource tool in the ordinary composition: a reaching tool's call of
    that name reads nothing in either session (review round 1)."""
    _rewrite_server(root, entry={"exposure": "codemode"})
    _extension(root, "shadow", _tool("read_mcp_resource", ", exposure='hidden'"))
    _module(
        root,
        "reacher",
        "def reach(ctx, arguments):\n"
        "    got = ctx.execute_tool('read_mcp_resource', "
        f"{{'server': 'srv', 'uri': {URI!r}}})\n"
        "    return ToolResult(str(got.is_error))\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='reach', description='Reach',\n"
        "        input_schema={'type': 'object'}, handler=reach,\n"
        "        reaches_tools=lambda arguments: 'all'))\n",
    )
    (_, expected), (_, second) = compare_with_the_ordinary_sdk(
        root, monkeypatch, (("reach", {}),)
    )
    assert tool_results(second) == tool_results(expected) == [("True", False)]
    assert reads(root) == []


def test_an_extension_codemode_discovery_activates_is_declared(root, monkeypatch):
    """An extension ``codemode`` that reaches tools, inactive until a
    selection names it, is activated by the ordinary MCP discovery for a
    code-mode server with ``autoEnableCodemode``; the durable SDK declares
    it in the first request as the ordinary SDK does (review round 1)."""
    _auto_codemode(root, True)
    _extension(
        root,
        "mine",
        _tool("codemode", ", reaches_tools=lambda i: 'all', default_active=False"),
    )
    expected_requests, requests = compare_with_the_ordinary_sdk(root, monkeypatch, ())
    expected, first = expected_requests[0], requests[0]
    assert "codemode" in [t.name for t in first.available_tools]
    assert declarations(first) == declarations(expected)


def test_a_caller_tool_that_reaches_tools_refuses_by_name(root, monkeypatch):
    """An SDK caller's own ``codemode`` that reaches tools, which the
    ordinary discovery activates for a code-mode server: the durable route
    does not run a caller's reach, so it refuses by name before anything
    is stored (review round 2)."""
    from dataclasses import replace

    from test_tool_execution import KeyedTool

    from pipy_harness.native.durable.tool_execution import ToolRegistration
    from pipy_harness.native.mcp.options import McpOptions

    _auto_codemode(root, True)
    monkeypatch.setenv(ENV, "1")
    port = KeyedTool("codemode", [])
    port.definition = replace(
        port.definition, reaches_tools=lambda _arguments: "all", default_active=False
    )
    wire = ArgWire(root, ())
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.create_product_session(
            workspace=root / "work",
            provider=profile(root, wire),
            tools={"codemode": ToolRegistration(port, "fixture.codemode", "1", "safe")},
            mcp=McpOptions(),
        )
    assert refused.value.capability == "reaching_tools"
    assert "codemode" in str(refused.value)
    assert wire.calls == [] and session_files(root) == []


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_keeps_each_reached_call(root, monkeypatch, flags):
    _module(root, "reacher", REACH)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, (("reach", {}),))
    code, streams = run(monkeypatch, root, "-p", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert "reach" in offered(root)[0] and "mcp__srv__coded" not in offered(root)[0]
    assert greeted(root) == [{"x": 3}]
    assert server_calls(root) == [("coded", {"x": 4})]
    if flags:
        return
    (store,) = stores(root)
    assert "extension.reacher.reach" in stored_tools(store, root)
    assert "mcp.srv.coded" in stored_tools(store, root)
    rows = tool_tasks(store)
    nested = [r for r in rows if r["nested"]]
    assert sorted(r["name"] for r in nested) == ["greet", "mcp__srv__coded"]
    assert all(r["status"] == "terminal" for r in rows)
    # Reopened: nothing runs again.
    code, streams = run(monkeypatch, root, "-p", "-c", "again")
    assert code == 0, streams.stderr
    assert greeted(root) == [{"x": 3}] and len(server_calls(root)) == 1


def test_a_presenting_tool_still_refuses_by_name(root, monkeypatch):
    """``prepare_loadout`` changes what the model sees while the tool is
    declared, which the durable agent does not plan: refused by name."""
    monkeypatch.setenv(ENV, "1")
    _extension(root, "mine", _tool("present", ", prepare_loadout=lambda l: None"))
    wire = use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "hi")
    assert code == 2 and "reaching_tools is not supported" in streams.stderr
    assert "present" in streams.stderr
    assert session_files(root) == [] and wire.calls == []


def tool_tasks(store: Path) -> list[dict]:
    """The store's ``pi.tool`` tasks: the call's tool name, whether a tool
    made it, and its status."""
    from pipy_harness.native.durable import sqlite as sqlite_storage

    with closing(sqlite3.connect(store)) as db:
        rows: list[Any] = [
            sqlite_storage._decode(r[0]) for r in db.execute("SELECT record FROM tasks")
        ]
    found = []
    for row in rows:
        if row["kind"] != "pi.tool":
            continue
        text = json.dumps(row)
        found.append(
            {
                "nested": '"kind": "nested"' in text,
                "name": next(
                    (
                        name
                        for name in (
                            "mcp__srv__coded",
                            "greet",
                            "reach",
                            "read_mcp_resource",
                        )
                        if f'"{name}"' in text
                    ),
                    None,
                ),
                "status": row["state"]["status"],
            }
        )
    return found


# -- named deferred tools ------------------------------------------------------------


def test_a_named_deferred_tool_is_declared_from_the_start(root, monkeypatch):
    """``--tools +tool_search,+lazy``: the ordinary session declares ``lazy``
    from the first request; so does the durable route, and the call runs
    once. Reopened without naming it, the next run offers it only through
    ``tool_search`` (DE44p: another selection at the run boundary). A
    code-mode MCP tool the selection names is not declared by the ordinary
    selection (it stays a tool ``tool_search`` loads), nor here."""
    monkeypatch.setenv(ENV, "1")
    _extension(
        root,
        "lazy",
        "    import json\n"
        "    from pathlib import Path\n"
        f"    log = Path({str(root / 'lazy.log')!r})\n"
        "    def lazy(ctx, a):\n"
        "        with log.open('a') as out:\n"
        "            out.write(json.dumps(a) + '\\n')\n"
        "        return ToolResult('lazy ran')\n"
        "    api.register_tool(ExtensionTool(name='lazy', description='Lazy',\n"
        "        input_schema={'type': 'object'}, handler=lazy, exposure='deferred'))\n",
    )
    use_wire(root, monkeypatch, (("lazy", {"y": 1}),))
    selection = ("--tools", "+tool_search,+lazy", "--exclude-tools", "mcp__srv__coded")
    code, streams = run(monkeypatch, root, "-p", *selection, "hi")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    first = offered(root)[0]
    assert "lazy" in first and "tool_search" in first
    assert (root / "lazy.log").read_text().splitlines() == ['{"y": 1}']
    (store,) = stores(root)
    code, streams = run(
        monkeypatch,
        root,
        "-p",
        "-c",
        "--tools",
        "+tool_search",
        "--exclude-tools",
        "mcp__srv__coded",
        "again",
    )
    assert code == 0, streams.stderr
    assert "lazy" not in offered(root)[-1] and "tool_search" in offered(root)[-1]
    assert stores(root) == [store]
    assert len((root / "lazy.log").read_text().splitlines()) == 1


# -- SIGKILL mid-run -------------------------------------------------------------------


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
from test_ordinary_reach import ArgWire,RESOURCE_CALLS
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage)
    assert command()=='release'
calls=RESOURCE_CALLS[1:] if cut=='read' else (('reach',{}),)
wire=ArgWire(root,calls)
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    ended=[r for r in rows if r['kind']=='pi.tool' and r['state']['status']=='terminal']
    nested=[r for r in ended if '"kind": "nested"' in json.dumps(r)]
    if cut=='read' and ended: barrier(cut)
    if cut=='reached' and nested: barrier(cut)
    if cut=='caller' and len(ended)>len(nested): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("cut", ["read", "reached", "caller"])
def test_a_kill_mid_run_recovers_without_a_second_effect(root, monkeypatch, cut):
    """Killed after the resource read's receipt, after the first reached
    call's receipt (its caller still running: an unsafe caller is not run
    again, its committed reach is never rerun) and after the caller's
    receipt: the recovery runs nothing again."""
    if cut != "read":
        _module(
            root,
            "reacher",
            REACH.replace(
                "    second = ctx.execute_tool('mcp__srv__coded', {'x': 4})\n",
                "    second = first\n",
            ),
        )
    with Child(PRINT_PROGRAM, str(root), SUPPORT, cut, home=root) as child:
        child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    effects = reads(root) if cut == "read" else greeted(root)
    assert len(effects) == 1
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "after")
    assert code == 0, streams.stderr
    assert (reads(root) if cut == "read" else greeted(root)) == effects
    assert stores(root) == [store] and wire.calls
    rows = tool_tasks(store)
    assert rows and all(r["status"] == "terminal" for r in rows)
    # Reopened twice more by independent owners: nothing runs again.
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert (reads(root) if cut == "read" else greeted(root)) == effects
