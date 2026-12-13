"""DE44zb: tools that present the loadout and code mode ``only`` on the
ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes bind what DE44y and
DE38c1 still refused by name:

* an extension tool with ``prepare_loadout`` (Pi ``prepareLoadout``): the
  binding runs the ordinary loadout over the ordinary selection, so each
  declared tool carries the description the ordinary request carries and
  a hidden declaration is bound callable by tools only (Pi durable
  ``modelTools``), compared with the ordinary SDK; the presented
  declarations are the store's catalog, so a reopen and a recovered run
  send them and a changed presentation is taken at the next run boundary
  (DE44p);
* ``codemode.mode: "only"``: the direct tools scripts can call are bound
  callable by tools only, as the ordinary ``codemode`` loadout hides their
  declarations; a ``--tools`` pattern that keeps ``codemode`` installs it
  as the ordinary session registers it; an extension's code-mode tool the
  built-in ``tool_search`` could load is bound deferred.

The workspace is ``test_ordinary_extension_catalog``'s (global extension
``greet``, fake stdio MCP server ``srv`` as a real child process). SQLite
evidence comes from fresh processes: a print writer is SIGKILLed after a
call of a hidden tool committed its receipt while its caller still runs,
and JSON mode recovers it without a second effect.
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
from test_durable_codemode_host import (
    ScriptWire,
    bodies,
    declared,
    isolate,
    script_output,
)
from test_durable_codemode_tool import needs_runtime
from test_host_agent import greeted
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
    run,
    session_files,
    stored_tools,
    stores,
)
from test_ordinary_reach import (
    URI,
    ArgWire,
    Scripted,
    _module,
    declarations,
    tool_results,
    use_wire,
)

from pipy_harness import durable_cli, durable_codemode, headless_durable, sdk
from pipy_harness.native.http import JsonResponse


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_reach``'s workspace: ``srv`` offers one resource."""
    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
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


@pytest.fixture
def services(monkeypatch):
    """``test_durable_codemode_host``'s injected catalog and operations."""
    from test_codemode_model_calls import setup

    found = setup()
    monkeypatch.setattr(
        durable_codemode,
        "model_services",
        lambda *_a: (found.catalog, found.operations),
    )
    return found


# ``present`` presents the loadout: ``read`` and itself get other
# descriptions (its own names the declared tools it saw), ``greet`` and
# ``bash`` are hidden from requests; called, it calls the hidden ``greet``.
PRESENT = (
    "from pathlib import Path\n"
    "from pipy_harness.extensions import ToolLoadoutChanges\n"
    "TEXT = Path(__file__).with_name('present.txt')\n"
    "def present(loadout):\n"
    "    words = TEXT.read_text() if TEXT.exists() else 'presented'\n"
    "    names = ','.join(t.name for t in loadout.declared_tools)\n"
    "    return ToolLoadoutChanges(\n"
    "        descriptions={'read': 'Read, ' + words, 'present': 'Saw ' + names},\n"
    "        hidden_declarations=frozenset({'greet', 'bash'}))\n"
    "def run(ctx, arguments):\n"
    "    got = ctx.execute_tool('greet', {'x': 5})\n"
    "    return ToolResult(str([got.result.content, got.is_error]))\n"
    "def activate(api):\n"
    "    api.register_tool(ExtensionTool(name='present', description='Present',\n"
    "        input_schema={'type': 'object'}, handler=run,\n"
    "        reaches_tools=lambda arguments: 'all', prepare_loadout=present))\n"
)


def compare(root: Path, monkeypatch, calls, **kwargs):
    """The requests of the ordinary SDK and of the durable SDK (Memory) for
    one prompt that makes ``calls``."""
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.mcp.options import McpOptions

    workspace = root / "work"
    ordinary = Scripted(calls)
    with sdk.create_product_session(
        workspace=workspace, provider=ordinary, mcp=McpOptions(), **kwargs
    ) as session:
        session.submit("compare me")
    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    wire = ArgWire(root, calls)
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    with sdk.create_product_session(
        workspace=workspace, provider=profile, mcp=McpOptions(), **kwargs
    ) as session:
        result = session.submit("compare me")
    assert result.tool_invocation_count == len(calls)
    return ordinary.requests, seen


def described(root: Path) -> list[dict[str, str]]:
    """Each request's declarations by name, with their descriptions."""
    return [declared(body) for body in bodies(root)]


# -- prepare_loadout -------------------------------------------------------------------


def test_a_presenting_tool_presents_as_in_the_ordinary_sdk(root, monkeypatch):
    _module(root, "presenter", PRESENT)
    (expected_first, expected_second), (first, second) = compare(
        root, monkeypatch, (("present", {}),)
    )
    names = [t.name for t in first.available_tools]
    assert "greet" not in names and "bash" not in names and "present" in names
    # Names, descriptions and schemas as the ordinary request's.
    assert declarations(first) == declarations(expected_first)
    by_name = {t.name: t.description for t in first.available_tools}
    assert by_name["read"] == "Read, presented"
    assert by_name["present"].startswith("Saw ") and "greet" in by_name["present"]
    # The hidden tools leave the system prompt's tool list and rules.
    assert first.system_prompt == expected_first.system_prompt
    assert tool_results(second) == tool_results(expected_second)
    assert tool_results(second) == [("['greeted', False]", False)]
    # The hidden tool ran once per session, called by ``present``.
    assert greeted(root) == [{"x": 5}, {"x": 5}]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_keeps_the_presented_catalog(root, monkeypatch, flags):
    _module(root, "presenter", PRESENT)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, (("present", {}),))
    code, streams = run(monkeypatch, root, "-p", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    first = described(root)[0]
    assert "greet" not in first and "bash" not in first
    assert first["read"] == "Read, presented"
    assert sorted(n for n in first if n in BUILTIN) == sorted(
        n for n in BUILTIN if n != "bash"
    )
    assert greeted(root) == [{"x": 5}]
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)
    implementations = stored_tools(store, root)
    # Hidden, still bound: ``present`` calls them.
    assert "extension.greet.greet" in implementations
    assert "pipy.native.bash" in implementations
    # Reopened: the same presented declarations, nothing runs again.
    use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "-c", "again")
    assert code == 0, streams.stderr
    assert described(root)[-1] == first
    assert greeted(root) == [{"x": 5}]
    # Another presentation: taken at the next run boundary (DE44p).
    (root / "PIPY_CONFIG_HOME" / "extensions" / "present.txt").write_text("again")
    code, streams = run(monkeypatch, root, "-p", "-c", "third")
    assert code == 0, streams.stderr
    assert described(root)[-1]["read"] == "Read, again"
    assert stores(root) == [store]


def test_a_failing_presenter_changes_nothing_and_says_so(root, monkeypatch):
    """A ``prepare_loadout`` that raises changes nothing, and the ordinary
    warning names the tool once, as in the ordinary session."""
    _extension(
        root,
        "broken",
        _tool("present", ", prepare_loadout=lambda loadout: 1 / 0"),
    )
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    first = described(root)[0]
    assert "present" in first and "greet" in first and first["present"] == "x"
    assert streams.stderr.count('prepare_loadout of tool "present" failed') == 1


def test_a_presenter_beside_tool_search_refuses_by_name(root, monkeypatch):
    """The ordinary loop presents again when ``tool_search`` loads a tool
    (the declared tools change mid-run); the durable binding presents once
    per run, so that refuses by name before anything is stored."""
    _module(root, "presenter", PRESENT)
    _rewrite_server(root, entry={"exposure": "deferred"})
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "hi")
    assert code == 2, streams.stderr
    assert "reaching_tools is not supported" in streams.stderr
    assert "present" in streams.stderr and "tool_search" in streams.stderr
    assert session_files(root) == [] and wire.calls == []


# -- SIGKILL mid-run -------------------------------------------------------------------


PRINT_PROGRAM = r"""
import os
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1])
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from generation_support import SPEC
from test_ordinary_reach import ArgWire
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
wire=ArgWire(root,(('present',{}),))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    ended=[r for r in rows if r['kind']=='pi.tool' and r['state']['status']=='terminal']
    if any('"kind": "nested"' in json.dumps(r) for r in ended):
        say('reached')
        assert command()=='release'
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_after_a_hidden_tools_receipt_recovers_once(root, monkeypatch):
    """Killed after the hidden ``greet``'s receipt while ``present`` still
    runs: JSON recovers the run (the unsafe caller is not run again, its
    committed reach never reruns) and its next request declares the
    presented catalog the run was bound with."""
    from test_ordinary_reach import tool_tasks

    _module(root, "presenter", PRESENT)
    with Child(PRINT_PROGRAM, str(root), SUPPORT, home=root) as child:
        child.expect("reached")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert greeted(root) == [{"x": 5}]
    (store,) = stores(root)
    first = described(root)[0]
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "after")
    assert code == 0, streams.stderr
    assert wire.calls and greeted(root) == [{"x": 5}]
    assert all(d == first for d in described(root))
    assert stores(root) == [store]
    assert all(r["status"] == "terminal" for r in tool_tasks(store))
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert greeted(root) == [{"x": 5}]


# -- code mode -------------------------------------------------------------------------


@pytest.fixture
def coded(tmp_path, monkeypatch):
    """``test_durable_codemode_host``'s ordinary workspace (no
    ``autoEnableCodemode``), the runtime probe answering available."""
    isolate(tmp_path, monkeypatch, auto_codemode=False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    return tmp_path


def only(root: Path) -> None:
    (root / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"codemode": {"mode": "only"}})
    )


def scripted(root: Path, monkeypatch, script: str) -> ScriptWire:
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


GREET = 'text({"r": tools.greet({"x": 7})})\n'


@needs_runtime
@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_codemode_only_offers_codemode_and_scripts_call_the_rest(
    coded, monkeypatch, services, flags
):
    only(coded)
    monkeypatch.setenv(ENV, "1")
    scripted(coded, monkeypatch, GREET)
    selection = ("--no-mcp", "--tools", "read,greet,codemode")
    code, streams = run(monkeypatch, coded, "-p", *flags, *selection, "hi")
    assert code == 0, streams.stderr
    first = described(coded)[0]
    # ``read`` and ``greet`` are direct and scripts call them: hidden from
    # requests, as the ordinary ``codemode`` loadout hides them.
    assert sorted(first) == ["codemode"]
    assert script_output(coded) == {"r": "greeted"}
    assert greeted(coded) == [{"x": 7}]
    if flags:
        return
    (store,) = stores(coded)
    implementations = stored_tools(store, coded)
    assert "extension.greet.greet" in implementations
    assert "pipy.native.read" in implementations
    # Reopened: the same offer, nothing reruns.
    code, streams = run(monkeypatch, coded, "-p", "-c", *selection, "again")
    assert code == 0, streams.stderr
    assert sorted(described(coded)[-1]) == ["codemode"]
    assert len(greeted(coded)) == 2


def test_codemode_only_declares_what_the_ordinary_sdk_declares(
    coded, monkeypatch, services
):
    """The ordinary SDK under ``mode: "only"`` declares ``codemode`` and
    the tools scripts cannot call; so does the durable SDK, and the system
    prompt's tool list leaves the hidden tools out in both."""
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.session_builtins import CodemodeOptions

    (coded / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": ["read", "codemode"]})
    )
    options = CodemodeOptions(mode="only")
    ordinary = Scripted(())
    with sdk.create_product_session(
        workspace=coded / "work", provider=ordinary, codemode=options
    ) as session:
        session.submit("compare me")
    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    wire = ScriptWire(coded, "text(1)")
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=coded / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    with sdk.create_product_session(
        workspace=coded / "work", provider=profile, codemode=options
    ) as session:
        session.submit("compare me")
    expected = ordinary.requests[0]
    names = sorted(t.name for t in seen[0].available_tools)
    assert names == sorted(t.name for t in expected.available_tools) == ["codemode"]
    # The durable prompt adds durable code mode's own section (DE38c1), so
    # the tool lists and rules are compared.
    for key in ("tools", "rules"):
        assert block(seen[0].system_prompt, key) == block(expected.system_prompt, key)
    tools = block(expected.system_prompt, "tools")
    assert tools.startswith("<tools>\n- codemode:")
    assert "read" not in tools


def block(prompt: str, key: str) -> str:
    start = prompt.index(f"<{key}>")
    return prompt[start : prompt.index(f"</{key}>", start)]


def test_a_tools_pattern_keeps_codemode_as_the_ordinary_session(
    coded, monkeypatch, services
):
    """``--tools '*'`` keeps ``codemode``: the ordinary session probes the
    runtime and registers it; so does the durable route (DE38c1 limit 1)."""
    from pipy_harness.native.codemode import selftest

    probes: list[int] = []

    def probe(*_a, **_k):
        probes.append(1)
        return selftest.Availability(True)

    monkeypatch.setattr(selftest, "availability", probe)
    monkeypatch.setenv(ENV, "1")
    scripted(coded, monkeypatch, "text(1)")
    code, streams = run(
        monkeypatch, coded, "-p", "--no-session", "--no-mcp", "--tools", "*", "hi"
    )
    assert code == 0, streams.stderr
    first = described(coded)[0]
    assert "codemode" in first and "read" in first and "greet" in first
    assert probes


class Rounds:
    """A provider that answers the n-th request of a prompt with the n-th
    round's tool calls (``None``: the text ``done``)."""

    def __init__(self, root: Path, rounds) -> None:
        self.root, self.rounds = root, tuple(rounds)
        self.calls: list[object] = []

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        with closing(sqlite3.connect(self.root / "effects.sqlite")) as db, db:
            db.execute("INSERT INTO providers VALUES (?)", (json.dumps(body),))
        self.calls.append(url)
        turn = sum(1 for m in body["messages"] if m["role"] == "assistant")
        planned = self.rounds[turn] if turn < len(self.rounds) else None
        message: dict[str, Any] = {"content": "done"}
        if planned is not None:
            name, arguments = planned
            message["tool_calls"] = [
                {
                    "id": f"call:{turn}",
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
                        "finish_reason": "tool_calls" if planned else "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_tool_search_loads_an_extension_code_mode_tool(root, monkeypatch, flags):
    """An extension's code-mode tool the built-in ``tool_search`` could
    load (DE38c1 refused ``codemode``): bound deferred, so the durable
    ``tool_search`` finds and loads it as the ordinary one does."""
    _extension(
        root,
        "hid",
        "    import json\n"
        "    from pathlib import Path\n"
        f"    log = Path({str(root / 'hid.log')!r})\n"
        "    def hid(ctx, a):\n"
        "        with log.open('a') as out:\n"
        "            out.write(json.dumps(a) + '\\n')\n"
        "        return ToolResult('hid ran')\n"
        "    api.register_tool(ExtensionTool(name='hid', description='Hidden helper',\n"
        "        input_schema={'type': 'object'}, handler=hid, exposure='codemode'))\n",
    )
    monkeypatch.setenv(ENV, "1")
    wire = Rounds(root, (("tool_search", {"query": "hid"}), ("hid", {"y": 2})))
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    monkeypatch.setattr(headless_durable, "headless_profile", lambda *_a, **_k: profile)
    selection = ("--tools", "+tool_search", "--exclude-tools", "mcp__srv__coded")
    code, streams = run(monkeypatch, root, "-p", *flags, *selection, "hi")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    first, second, *_ = offered(root)
    assert "hid" not in first and "tool_search" in first
    assert "hid" in second
    assert (root / "hid.log").read_text().splitlines() == ['{"y": 2}']
    if not flags:
        (store,) = stores(root)
        assert "extension.hid.hid" in stored_tools(store, root)


def test_a_presenter_beside_durable_code_mode_refuses_by_name(
    coded, monkeypatch, services
):
    """The ordinary loadout merges the built-in ``codemode``'s presentation
    with a presenter's; durable code mode (Pi durable's) makes none, so a
    presenter beside it refuses by name before anything is stored."""
    _module(coded, "presenter", PRESENT)
    monkeypatch.setenv(ENV, "1")
    wire = scripted(coded, monkeypatch, "text(1)")
    code, streams = run(
        monkeypatch, coded, "-p", "--no-mcp", "--tools", "read,present,codemode", "hi"
    )
    assert code == 2, streams.stderr
    assert "reaching_tools is not supported" in streams.stderr
    assert "present" in streams.stderr and "code mode" in streams.stderr
    assert bodies(coded) == [] and stores(coded) == []
    assert wire is not None


# -- review round 1 --------------------------------------------------------------------


def _presenter(root: Path, changes: str, extra: str = "") -> None:
    """An extension tool ``present`` whose ``prepare_loadout`` returns
    ``ToolLoadoutChanges(<changes>)``."""
    _module(
        root,
        "presenter",
        "from pipy_harness.extensions import ToolLoadoutChanges\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='present', description='Present',\n"
        "        input_schema={'type': 'object'},\n"
        "        handler=lambda ctx, a: ToolResult('x'),\n"
        f"        prepare_loadout=lambda loadout: ToolLoadoutChanges({changes})"
        f"{extra}))\n",
    )


def test_an_oversized_presented_description_is_declared(root, monkeypatch):
    """The ordinary loadout declares a description over 4 KiB as a foreign
    schema copy; so does the binding (it exited with status 2)."""
    _presenter(root, "descriptions={'read': 'R' * 5000}")
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hi")
    assert code == 0, streams.stderr
    assert described(root)[0]["read"] == "R" * 5000


def test_a_deferred_presenter_tool_search_could_load_refuses(root, monkeypatch):
    """A presenter ``tool_search`` could load would present once loaded,
    mid-run: refused by name like one declared beside loadable tools."""
    _presenter(root, "hidden_declarations=frozenset({'read'})", ", exposure='deferred'")
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, ())
    selection = ("--tools", "+tool_search", "--exclude-tools", "mcp__srv__coded")
    code, streams = run(monkeypatch, root, "-p", *selection, "hi")
    assert code == 2 and "reaching_tools is not supported" in streams.stderr
    assert "present" in streams.stderr
    assert session_files(root) == [] and wire.calls == []


def test_a_presenter_redescribes_the_built_in_tool_search(root, monkeypatch):
    """The built-in ``tool_search`` is declared too: the presentation
    reaches it (with nothing to load, so nothing refuses)."""
    _presenter(root, "descriptions={'tool_search': 'Search, presented'}")
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    selection = ("--tools", "+tool_search", "--exclude-tools", "mcp__srv__coded")
    code, streams = run(monkeypatch, root, "-p", "--no-session", *selection, "hi")
    assert code == 0, streams.stderr
    assert described(root)[0]["tool_search"] == "Search, presented"


def test_a_presenter_that_hides_itself_still_hides_the_rest(root, monkeypatch):
    """A model-only presenter hiding itself and ``read``: nothing else binds
    an agent, yet the model is offered neither (``read`` stays callable by
    tools), as in the ordinary request."""
    _presenter(
        root,
        "hidden_declarations=frozenset({'present', 'read'})",
        ", exposure='model-only'",
    )
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    selection = ("--no-mcp", "--tools", "read,present")
    code, streams = run(monkeypatch, root, "-p", "--no-session", *selection, "hi")
    assert code == 0, streams.stderr
    assert described(root)[0] == {}


def test_a_callers_presenter_is_refused_before_it_runs(root, monkeypatch):
    """An SDK caller's tool with ``prepare_loadout`` refuses by name before
    its function runs (it ran inside the selection)."""
    from dataclasses import replace

    from test_tool_execution import KeyedTool

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    ran: list[int] = []
    port = KeyedTool("mine", [])
    port.definition = replace(
        port.definition, prepare_loadout=lambda _loadout: ran.append(1)
    )
    monkeypatch.setenv(ENV, "1")
    wire = ArgWire(root, ())
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.create_product_session(
            workspace=root / "work",
            provider=profile,
            tools={"mine": ToolRegistration(port, "fixture.mine", "1", "safe")},
        )
    assert refused.value.capability == "reaching_tools"
    assert ran == [] and wire.calls == [] and session_files(root) == []


def test_codemode_only_refuses_a_tool_durable_scripts_cannot_call(
    coded, monkeypatch, services
):
    """A ``direct`` tool named with the durable code mode's internal prefix:
    the ordinary ``only`` loadout hides it (its scripts call it), durable
    scripts cannot, so it would be unreachable: refused by name."""
    only(coded)
    _extension(coded, "odd", _tool("pi_codemode__custom"))
    monkeypatch.setenv(ENV, "1")
    wire = scripted(coded, monkeypatch, "text(1)")
    selection = ("--no-mcp", "--tools", "read,pi_codemode__custom,codemode")
    code, streams = run(monkeypatch, coded, "-p", *selection, "hi")
    assert code == 2 and "codemode is not supported" in streams.stderr
    assert "pi_codemode__custom" in streams.stderr
    assert bodies(coded) == [] and stores(coded) == []
    assert wire is not None


# -- review round 2 --------------------------------------------------------------------


def test_an_oversized_presentation_keeps_the_registered_argument_check(
    root, monkeypatch
):
    """A strict SDK tool redescribed past 4 KiB is declared as a foreign
    copy, but its calls are checked against the registered strict schema,
    as in the ordinary loop: an unknown field is refused and the tool does
    not run."""
    from test_tool_execution import KeyedTool

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    _presenter(root, "descriptions={'mine': 'M' * 5000}")
    calls: list[object] = []
    monkeypatch.setenv(ENV, "1")
    wire = ArgWire(root, (("mine", {"x": 1, "extra": 2}),))
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    with sdk.create_product_session(
        workspace=root / "work",
        provider=profile,
        tools={"mine": ToolRegistration(KeyedTool("mine", calls), "f.mine", "1")},
    ) as session:
        session.submit("go")
    assert described(root)[0]["mine"] == "M" * 5000
    assert calls == []
    sent = [m for m in bodies(root)[1]["messages"] if m["role"] == "tool"]
    assert "extra" in json.dumps(sent)


def test_a_falsy_caller_presenter_never_runs(root, monkeypatch):
    """A caller's ``prepare_loadout`` that is falsy but callable is still
    left out of the selection (review round 2)."""
    from dataclasses import replace

    from test_tool_execution import KeyedTool

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    ran: list[int] = []

    class Falsy:
        def __bool__(self) -> bool:
            return False

        def __call__(self, _loadout):
            ran.append(1)

    port = KeyedTool("mine", [])
    port.definition = replace(port.definition, prepare_loadout=Falsy())
    monkeypatch.setenv(ENV, "1")
    wire = ArgWire(root, ())
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    with pytest.raises(sdk.DurableOrdinaryUnsupported):
        sdk.create_product_session(
            workspace=root / "work",
            provider=profile,
            tools={"mine": ToolRegistration(port, "fixture.mine", "1", "safe")},
        )
    assert ran == []


def test_a_hidden_model_only_caller_tool_stays_out_of_reach(root, monkeypatch):
    """An SDK caller's ``model-only`` tool a presenter hides is unreachable
    in the ordinary loop (hidden from the model, never callable by tools);
    a reaching tool's call of it fails and it never runs."""
    from dataclasses import replace

    from test_tool_execution import KeyedTool

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    _module(
        root,
        "presenter",
        "from pipy_harness.extensions import ToolLoadoutChanges\n"
        "def run(ctx, a):\n"
        "    got = ctx.execute_tool('mine', {'x': 1})\n"
        "    return ToolResult(str(got.is_error))\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='present', description='P',\n"
        "        input_schema={'type': 'object'}, handler=run,\n"
        "        reaches_tools=lambda a: 'all',\n"
        "        prepare_loadout=lambda l: ToolLoadoutChanges("
        "hidden_declarations=frozenset({'mine'}))))\n",
    )
    calls: list[object] = []
    port = KeyedTool("mine", calls)
    port.definition = replace(port.definition, exposure="model-only")
    monkeypatch.setenv(ENV, "1")
    wire = ArgWire(root, (("present", {}),))
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    with sdk.create_product_session(
        workspace=root / "work",
        provider=profile,
        tools={"mine": ToolRegistration(port, "fixture.mine", "1", "safe")},
    ) as session:
        session.submit("go")
    assert "mine" not in offered(root)[0]
    sent = [m for m in bodies(root)[1]["messages"] if m["role"] == "tool"]
    assert sent and "True" in json.dumps(sent)
    assert calls == []


def test_codemode_only_refuses_colliding_script_identifiers(
    coded, monkeypatch, services
):
    """``class_`` and ``class`` share the durable script identifier
    ``class_``: the ordinary ``only`` loadout hides both, durable scripts
    reach one, so the other would be unreachable: refused by name."""
    only(coded)
    _extension(coded, "odd", _tool("class_") + _tool("class"))
    monkeypatch.setenv(ENV, "1")
    wire = scripted(coded, monkeypatch, "text(1)")
    selection = ("--no-mcp", "--tools", "read,class_,class,codemode")
    code, streams = run(monkeypatch, coded, "-p", *selection, "hi")
    assert code == 2 and "codemode is not supported" in streams.stderr
    assert "class" in streams.stderr
    assert bodies(coded) == [] and stores(coded) == []
    assert wire is not None


# -- review round 3 --------------------------------------------------------------------


@needs_runtime
def test_a_model_only_caller_tool_is_never_a_script_target(
    coded, monkeypatch, services
):
    """An SDK caller's ``model-only`` ``class_`` before a direct ``class``
    (one script identifier): the ordinary scripts reach only ``class``
    (model-only tools are not callable), so ``only`` hides it and a
    script's ``tools.class_`` runs ``class``, never the model-only tool."""
    from dataclasses import replace

    from test_tool_execution import KeyedTool

    from pipy_harness.native.durable.tool_execution import ToolRegistration
    from pipy_harness.native.mcp.options import McpOptions
    from pipy_harness.native.session_builtins import CodemodeOptions

    _auto_codemode(coded, True)
    first: list[object] = []
    second: list[object] = []
    model_only = KeyedTool("class_", first)
    model_only.definition = replace(model_only.definition, exposure="model-only")
    monkeypatch.setenv(ENV, "1")
    wire = ScriptWire(coded, 'text({"r": tools.class_({"x": 1})})\n')
    profile = sdk.DurableProviderProfile(
        SPEC,
        auth_path=coded / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    tools = {
        "class_": ToolRegistration(model_only, "f.class_", "1", "safe"),
        "class": ToolRegistration(KeyedTool("class", second), "f.class", "1", "safe"),
    }
    with sdk.create_product_session(
        workspace=coded / "work",
        provider=profile,
        tools=tools,
        mcp=McpOptions(),
        codemode=CodemodeOptions(mode="only"),
    ) as session:
        session.submit("go")
    offer = described(coded)[0]
    assert "class_" in offer and "class" not in offer and "codemode" in offer
    assert first == [] and len(second) == 1


def test_an_internal_tool_does_not_collide_with_a_scripted_one(
    coded, monkeypatch, services
):
    """A deferred ``pi_codemode__custom`` (internal to scripts, never in
    their table) and a direct ``pi_codemode_\u00e9custom`` share an
    identifier; only the direct one is in the durable script table, so
    ``only`` binds and hides it (review rounds 3-4)."""
    only(coded)
    odd = "pi_codemode_\u00e9custom"
    _extension(
        coded,
        "odd",
        _tool(odd) + _tool("pi_codemode__custom", ", exposure='deferred'"),
    )
    monkeypatch.setenv(ENV, "1")
    scripted(coded, monkeypatch, "text(1)")
    code, streams = run(
        monkeypatch, coded, "-p", "--no-mcp", "--tools", "+codemode", "hi"
    )
    assert code == 0, streams.stderr
    assert sorted(described(coded)[0]) == ["codemode"]
    (store,) = stores(coded)
    implementations = stored_tools(store, coded)
    assert f"extension.odd.{odd}" in implementations
    assert "extension.odd.pi_codemode__custom" in implementations
