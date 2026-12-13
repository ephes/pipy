"""DE44zj: the ``prepare_loadout`` corners DE44zb and DE44zh kept refused.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes now bind

* a presenter beside ``tool_search`` with tools to load: the ordinary loop
  presents the loadout again when a load changes the declared tools, so the
  durable generation presents it in each prepare over the run's offered
  tools (the run's loads included), and the request it saves carries that
  presentation (a recovery sends the saved request, never presents a
  committed step again);
* a presenter beside durable code mode: the binding merges the built-in
  ``codemode``'s presentation as the ordinary loadout does, without the
  ``Codemode:`` lines durable code mode (Pi durable's) never makes (the
  DE38c1 description difference); a presenter that changes ``codemode``
  itself still refuses by name;
* an SDK caller's own tool with ``prepare_loadout``: presented at the
  binding as an extension tool's.

The workspace is ``test_ordinary_loadout``'s (global extension ``greet``,
fake stdio MCP server ``srv``); SQLite evidence comes from fresh processes
(a print writer SIGKILLed after a loaded tool's terminal commit, recovered
by JSON in another process).
"""

from __future__ import annotations

import json
import signal
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
import test_ordinary_loadout as loadout_tests
from generation_support import SPEC
from sqlite_child_support import Child
from test_durable_codemode_host import ScriptWire, bodies, script_output
from test_durable_codemode_tool import needs_runtime
from test_host_agent import greeted
from test_ordinary_extension_catalog import (
    ENV,
    SUPPORT,
    run,
    session_files,
    stored_tools,
    stores,
)
from test_ordinary_loadout import Rounds, described
from test_ordinary_reach import _module, declarations, tool_results

from pipy_harness import headless_durable, sdk

# ``present`` presents the loadout from the declared tools it is shown:
# before ``late`` is loaded it hides ``greet``; once ``tool_search`` loaded
# ``late`` it shows ``greet`` again, hides ``bash`` and redescribes ``late``
# and the built-in ``read``. Its own description names the declared tools.
LOADING = (
    "from pathlib import Path\n"
    "from pipy_harness.extensions import ToolLoadoutChanges\n"
    "LOG = Path(__file__).with_name('late.log')\n"
    "def present(loadout):\n"
    "    names = [t.name for t in loadout.declared_tools]\n"
    "    loaded = 'late' in names\n"
    "    descriptions = {'present': 'Saw ' + ','.join(names)}\n"
    "    if loaded:\n"
    "        descriptions['late'] = 'Late, presented'\n"
    "        descriptions['read'] = 'Read, after the load'\n"
    "    hidden = {'bash'} if loaded else {'greet'}\n"
    "    return ToolLoadoutChanges(descriptions=descriptions,\n"
    "        hidden_declarations=frozenset(hidden))\n"
    "def late(ctx, arguments):\n"
    "    with LOG.open('a') as out:\n"
    "        out.write('ran\\n')\n"
    "    return ToolResult('late ran')\n"
    "def activate(api):\n"
    "    api.register_tool(ExtensionTool(name='present', description='Present',\n"
    "        input_schema={'type': 'object'},\n"
    "        handler=lambda ctx, a: ToolResult('p'), prepare_loadout=present))\n"
    "    api.register_tool(ExtensionTool(name='late',\n"
    "        description='Late helper for overdue chores',\n"
    "        input_schema={'type': 'object'}, handler=late, exposure='deferred'))\n"
)
# ``test_ordinary_loadout``'s fixtures.
root = loadout_tests.root
coded = loadout_tests.coded
services = loadout_tests.services

# Search and load ``late``, call it, call the redescribed built-in ``read``,
# then call ``greet`` (shown again).
LOAD_ROUNDS: tuple[tuple[str, dict[str, object]], ...] = (
    ("tool_search", {"query": "overdue chores"}),
    ("late", {}),
    ("read", {"path": "note.txt"}),
    ("greet", {"x": 3}),
)
NOTE = "a note only read can see"
SEARCH = ("--no-mcp",)
# The built-in tools and ``tool_search``, for the ordinary SDK and print.
DEFAULT_TOOLS = ["read", "bash", "edit", "write", "find", "grep", "ls", "tool_search"]


def searching(root: Path) -> None:
    """``present`` and ``late`` installed, ``tool_search`` declared by
    ``defaultTools``."""
    _module(root, "presenter", LOADING)
    (root / "work" / "note.txt").write_text(NOTE)
    (root / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": DEFAULT_TOOLS})
    )


def late_runs(root: Path) -> int:
    path = root / "PIPY_CONFIG_HOME" / "extensions" / "late.log"
    return len(path.read_text().splitlines()) if path.exists() else 0


class OrdinaryRounds:
    """An ordinary tool-capable provider answering the n-th request of a
    prompt with the n-th round's call (after the last: ``done``)."""

    name = "openai"
    model_id = "gpt-test"
    supports_tool_calls = True

    def __init__(self, rounds) -> None:
        self.rounds = tuple(rounds)
        self.requests: list[object] = []

    def complete(self, request, **_kwargs):
        from pipy_harness.models import HarnessStatus
        from pipy_harness.native.agent.messages import AgentAssistantMessage
        from pipy_harness.native.models import ProviderResult, ProviderToolCall

        self.requests.append(request)
        turn = sum(1 for m in request.messages if isinstance(m, AgentAssistantMessage))
        planned = self.rounds[turn] if turn < len(self.rounds) else None
        now = datetime.now(UTC)
        return ProviderResult(
            status=HarnessStatus.SUCCEEDED,
            provider_name=self.name,
            model_id=self.model_id,
            started_at=now,
            ended_at=now,
            final_text="done",
            tool_calls=()
            if planned is None
            else (
                ProviderToolCall(f"call:{turn}", planned[0], json.dumps(planned[1])),
            ),
        )


def durable_profile(root: Path, wire) -> sdk.DurableProviderProfile:
    return sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def use_rounds(root: Path, monkeypatch, rounds) -> Rounds:
    wire = Rounds(root, rounds)
    profile = durable_profile(root, wire)
    monkeypatch.setattr(headless_durable, "headless_profile", lambda *_a, **_k: profile)
    return wire


# -- (1) beside tool_search with tools to load -----------------------------------------


def ordinary_rounds(root: Path, rounds) -> list[dict[str, str]]:
    """What the ordinary SDK (``tool_search=True``) declares in each
    request of one prompt answered by ``rounds``, by name."""
    ordinary = OrdinaryRounds(rounds)
    with sdk.create_product_session(
        workspace=root / "work", provider=ordinary, tool_search=True
    ) as session:
        session.submit("compare me")
    return [advertised(r) for r in ordinary.requests]


def advertised(request) -> dict[str, str]:
    """The tools a request declares (not its hidden or undeclared ones)."""
    left_out = {*request.hidden_tool_names, *request.undeclared_tool_names}
    return {
        t.name: t.description for t in request.available_tools if t.name not in left_out
    }


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_a_presenter_beside_tool_search_presents_each_round_as_the_ordinary_session(
    root, monkeypatch, flags
):
    """Each request declares what the ordinary request of that round
    declares: before the load ``greet`` is hidden, after it ``greet`` is
    offered again, ``bash`` hidden and the loaded ``late`` redescribed; the
    model's calls of ``late`` (presented) and ``greet`` (shown again) run.
    A reopened store keeps ``late`` loaded and offers the same; nothing
    runs again."""
    searching(root)
    expected = ordinary_rounds(root, LOAD_ROUNDS)
    assert late_runs(root) == 1 and greeted(root) == [{"x": 3}]
    monkeypatch.setenv(ENV, "1")
    use_rounds(root, monkeypatch, LOAD_ROUNDS)
    code, streams = run(monkeypatch, root, "-p", *flags, *SEARCH, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    seen = described(root)
    assert seen == expected and len(seen) == 5
    first, second = seen[:2]
    assert "greet" not in first and "late" not in first and "bash" in first
    assert second["late"] == "Late, presented" and "bash" not in second
    # The built-in ``read`` redescribed after the load still runs (review
    # round 1: the product catalog kept its start declaration).
    assert second["read"] == "Read, after the load"
    sent = [m for m in bodies(root)[3]["messages"] if m["role"] == "tool"]
    assert NOTE in json.dumps(sent)
    assert "greet" in second and second["present"].startswith("Saw ")
    assert "late" in second["present"]
    assert late_runs(root) == 2 and greeted(root) == [{"x": 3}, {"x": 3}]
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)
    assert "extension.presenter.late" in stored_tools(store, root)
    # Reopened: ``late`` stays loaded (the agent's ``modelTools``), so the
    # next run is offered the presentation after the load; nothing reruns.
    use_rounds(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "-c", *SEARCH, "again")
    assert code == 0, streams.stderr
    assert described(root)[-1] == second
    assert late_runs(root) == 2 and len(greeted(root)) == 2
    assert stores(root) == [store]


KILL_PROGRAM = r"""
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
from test_ordinary_loadout import Rounds
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
wire=Rounds(root,json.loads(sys.argv[3]))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    ended=[r for r in rows if r['kind']=='pi.tool' and r['state']['status']=='terminal']
    if len(ended)>=2:
        say('reached')
        assert command()=='release'
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--cwd',str(root/'work'),'--no-mcp','input'])
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_after_the_loaded_tool_recovers_once(root, monkeypatch):
    """Killed after the loaded ``late``'s terminal commit: JSON recovers the
    run in another process, ``late`` ran once, every recovered request
    declares the presentation after the load, and two independent reopens
    run nothing."""
    from test_ordinary_reach import tool_tasks

    searching(root)
    rounds = json.dumps([list(r) for r in LOAD_ROUNDS])
    with Child(KILL_PROGRAM, str(root), SUPPORT, rounds, home=root) as child:
        child.expect("reached")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert late_runs(root) == 1
    (store,) = stores(root)
    killed = described(root)
    assert len(killed) == 2 and killed[1]["late"] == "Late, presented"
    monkeypatch.setenv(ENV, "1")
    wire = use_rounds(root, monkeypatch, LOAD_ROUNDS)
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", *SEARCH, "after")
    assert code == 0, streams.stderr
    assert wire.calls and late_runs(root) == 1
    assert all(d == killed[1] for d in described(root)[2:])
    assert stores(root) == [store]
    assert all(r["status"] == "terminal" for r in tool_tasks(store))
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert late_runs(root) == 1


# -- (2) beside durable code mode ------------------------------------------------------


# ``present`` redescribes ``read`` and itself from the declared tools (so
# both change once ``codemode`` is merged) and hides ``greet``.
CODED = (
    "from pipy_harness.extensions import ToolLoadoutChanges\n"
    "def present(loadout):\n"
    "    names = ','.join(t.name for t in loadout.declared_tools)\n"
    "    return ToolLoadoutChanges(\n"
    "        descriptions={'read': 'Read with ' + names, 'present': 'Saw ' + names},\n"
    "        hidden_declarations=frozenset({'greet'}))\n"
    "def activate(api):\n"
    "    api.register_tool(ExtensionTool(name='present', description='Present',\n"
    "        input_schema={'type': 'object'},\n"
    "        handler=lambda ctx, a: ToolResult('p'), prepare_loadout=present))\n"
)


def without_script_lines(description: str) -> str:
    """A description without the ``Codemode:`` part the ordinary
    ``codemode`` loadout appends (``describe_script_call``)."""
    return description.split("\n\nCodemode:", 1)[0]


def test_a_presenter_beside_code_mode_presents_as_the_ordinary_sdk(
    coded, monkeypatch, services
):
    """Beside code mode the ordinary loadout merges ``codemode``'s
    presentation with the presenter's: the presenter's descriptions win
    (it is declared after the built-in ``codemode``), ``greet`` is hidden
    and the presenter is shown ``codemode`` declared. The durable SDK
    declares the same tools with the same descriptions except the
    ``Codemode:`` lines (DE38c1) and its own ``codemode`` description."""
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.session_builtins import CodemodeOptions

    _module(coded, "presenter", CODED)
    (coded / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": ["read", "ls", "codemode"]})
    )
    options = CodemodeOptions()
    ordinary = OrdinaryRounds(())
    with sdk.create_product_session(
        workspace=coded / "work", provider=ordinary, codemode=options
    ) as session:
        session.submit("compare me")
    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    with sdk.create_product_session(
        workspace=coded / "work",
        provider=durable_profile(coded, ScriptWire(coded, "text(1)")),
        codemode=options,
    ) as session:
        session.submit("compare me")
    want = advertised(ordinary.requests[0])
    got = advertised(seen[0])
    assert sorted(got) == sorted(want) and "greet" not in got and "codemode" in got
    assert got["read"] == want["read"] and "codemode" in got["read"]
    assert got["present"] == want["present"] and "codemode" in got["present"]
    for name in set(got) - {"codemode"}:
        assert got[name] == without_script_lines(want[name])
    assert "\n\nCodemode:" in want["ls"]


@needs_runtime
@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_binds_a_presenter_beside_code_mode(coded, monkeypatch, services, flags):
    """Print with the real guest: the presentation is declared, a script
    calls the hidden ``greet`` once, the store binds it and a reopen offers
    the same."""
    from test_ordinary_loadout import scripted

    _module(coded, "presenter", CODED)
    monkeypatch.setenv(ENV, "1")
    scripted(coded, monkeypatch, 'text({"r": tools.greet({"x": 7})})\n')
    selection = ("--no-mcp", "--tools", "read,greet,present,codemode")
    code, streams = run(monkeypatch, coded, "-p", *flags, *selection, "hi")
    assert code == 0, streams.stderr
    first = described(coded)[0]
    # ``read``'s merged description names ``codemode`` (review round 1: the
    # product catalog kept the unmerged one and ``read`` disappeared).
    assert sorted(first) == ["codemode", "present", "read"]
    assert first["read"].startswith("Read with ") and "codemode" in first["read"]
    assert script_output(coded) == {"r": "greeted"}
    assert greeted(coded) == [{"x": 7}]
    if flags:
        return
    (store,) = stores(coded)
    assert "extension.greet.greet" in stored_tools(store, coded)
    code, streams = run(monkeypatch, coded, "-p", "-c", *selection, "again")
    assert code == 0, streams.stderr
    assert described(coded)[-1] == first
    assert len(greeted(coded)) == 2


@pytest.mark.parametrize(
    "changes",
    [
        "descriptions={'codemode': 'Mine'}",
        "hidden_declarations=frozenset({'codemode'})",
    ],
    ids=["redescribed", "hidden"],
)
def test_a_presenter_that_changes_codemode_refuses_by_name(
    coded, monkeypatch, services, changes
):
    """Durable code mode's own description and section are Pi durable's: a
    presenter that redescribes or hides ``codemode`` still refuses by name
    before anything is stored."""
    from test_ordinary_loadout import scripted

    _module(
        coded,
        "presenter",
        "from pipy_harness.extensions import ToolLoadoutChanges\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='present', description='P',\n"
        "        input_schema={'type': 'object'},\n"
        "        handler=lambda ctx, a: ToolResult('p'),\n"
        f"        prepare_loadout=lambda loadout: ToolLoadoutChanges({changes})))\n",
    )
    monkeypatch.setenv(ENV, "1")
    scripted(coded, monkeypatch, "text(1)")
    selection = ("--no-mcp", "--tools", "read,present,codemode")
    code, streams = run(monkeypatch, coded, "-p", *selection, "hi")
    assert code == 2, streams.stderr
    assert "reaching_tools is not supported" in streams.stderr
    assert "present" in streams.stderr and "codemode" in streams.stderr
    assert bodies(coded) == [] and stores(coded) == []


# -- (3) an SDK caller's own tool ------------------------------------------------------


class CallerTool:
    """An SDK caller's tool both routes run: it records its arguments and
    presents the loadout (itself redescribed with the declared tools it is
    shown, the extension tool ``greet`` hidden)."""

    def __init__(self, calls: list[object]) -> None:
        from pipy_harness.native.tools.base import ToolDefinition

        self.calls = calls
        self.definition = ToolDefinition(
            "mine",
            "Mine",
            {"type": "object", "properties": {"x": {"type": "integer"}}},
            prepare_loadout=self.present,
        )

    @staticmethod
    def present(loadout):
        from pipy_harness.native.tools.loadout import ToolLoadoutChanges

        names = ",".join(t.name for t in loadout.declared_tools)
        return ToolLoadoutChanges({"mine": "Mine saw " + names}, frozenset({"greet"}))

    def invoke(self, request, context):
        from pipy_harness.native.tools.base import ToolExecutionResult

        self.calls.append(request.arguments)
        return ToolExecutionResult(
            request.tool_request_id,
            "mine ran",
            provider_correlation_id=request.provider_correlation_id,
        )


def _caller_port(calls: list[object]) -> CallerTool:
    return CallerTool(calls)


def test_a_callers_presenter_presents_as_the_ordinary_sdk(root, monkeypatch):
    """An SDK caller's tool with ``prepare_loadout``: the durable SDK
    declares what the ordinary SDK declares (descriptions, the hidden
    ``greet`` left out, the system prompt), and a call of the caller's tool
    runs (it was refused by name)."""
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    ordinary_calls: list[object] = []
    ordinary = OrdinaryRounds((("mine", {"x": 1}),))
    with sdk.create_product_session(
        workspace=root / "work",
        provider=ordinary,
        tools={"mine": _caller_port(ordinary_calls)},
    ) as session:
        session.submit("compare me")
    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    calls: list[object] = []
    with sdk.create_product_session(
        workspace=root / "work",
        provider=durable_profile(root, Rounds(root, (("mine", {"x": 1}),))),
        tools={"mine": ToolRegistration(_caller_port(calls), "f.mine", "1", "safe")},
    ) as session:
        session.submit("compare me")
    expected = ordinary.requests
    assert declarations(seen[0]) == declarations(expected[0])
    assert advertised(seen[0]) == advertised(expected[0])
    shown = advertised(seen[0])
    assert "greet" not in shown and "mine" in shown
    assert shown["mine"].startswith("Mine saw ") and "greet" in shown["mine"]
    assert seen[0].system_prompt == expected[0].system_prompt
    assert len(calls) == len(ordinary_calls) == 1
    assert tool_results(seen[1]) == tool_results(expected[1])


def test_a_callers_presenter_on_a_sqlite_store(root, monkeypatch):
    """A store print created, opened by the SDK with the caller's
    presenter: the next request declares the presentation; reopened, the
    same, and the caller's tool ran once."""
    from test_ordinary_reach import ArgWire, use_wire
    from test_ordinary_sdk import record_requests

    from pipy_harness.native.durable.tool_execution import ToolRegistration
    from pipy_harness.native.mcp.options import McpOptions

    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "first")
    assert code == 0, streams.stderr
    (store,) = stores(root)
    calls: list[object] = []
    tools = {"mine": ToolRegistration(_caller_port(calls), "f.mine", "1", "safe")}
    seen = record_requests(monkeypatch)
    for prompt in ("second", "third"):
        # The first request of a prompt calls ``mine``, a request after a
        # tool result answers ``done`` (the third prompt's history has one).
        with sdk.open_product_session(
            workspace=root / "work",
            session_path=store,
            provider=durable_profile(root, ArgWire(root, (("mine", {"x": 1}),))),
            tools=dict(tools),
            mcp=McpOptions(),
        ) as session:
            session.submit(prompt)
    shown = [advertised(r) for r in seen]
    assert len(shown) == 3 and shown[0] == shown[1] == shown[2]
    assert shown[0]["mine"].startswith("Mine saw ") and "greet" not in shown[0]
    assert len(calls) == 1
    assert stores(root) == [store]


def test_a_callers_reaching_tool_still_refuses(root, monkeypatch):
    """A caller's tool that declares ``reaches_tools`` still refuses by name
    before anything is stored: its calls of other tools would be blocked."""
    from test_tool_execution import KeyedTool

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    port = KeyedTool("mine", [])
    port.definition = replace(port.definition, reaches_tools=lambda _a: "all")
    monkeypatch.setenv(ENV, "1")
    wire = Rounds(root, ())
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.create_product_session(
            workspace=root / "work",
            provider=durable_profile(root, wire),
            tools={"mine": ToolRegistration(port, "fixture.mine", "1", "safe")},
        )
    assert refused.value.capability == "reaching_tools"
    assert wire.calls == [] and session_files(root) == []


# -- review round 1 --------------------------------------------------------------------


class _Plain:
    """A tool port that is only declared (never invoked here)."""

    def __init__(self, definition) -> None:
        self.definition = definition

    def invoke(self, request, context):  # pragma: no cover - never called
        raise AssertionError("not invoked")


def test_a_round_runs_only_the_presenters_the_run_offers(tmp_path):
    """A presenter the run's catalog does not offer (a recovered run's
    older catalog beside a newly installed presenter) never presents the
    round: ``read`` stays declared (it was hidden)."""
    from pipy_harness.native.tool_capabilities import (
        NativeToolCapabilities,
        ToolFilterOptions,
    )
    from pipy_harness.native.tools.base import ToolDefinition
    from pipy_harness.native.tools.loadout import ToolLoadoutChanges
    from pipy_harness.ordinary_loadout import RoundPresentation

    ran: list[int] = []

    def hide(_loadout):
        ran.append(1)
        return ToolLoadoutChanges(hidden_declarations=frozenset({"read"}))

    ports = {
        "read": _Plain(ToolDefinition("read", "Read", {"type": "object"})),
        "present": _Plain(
            ToolDefinition("present", "P", {"type": "object"}, prepare_loadout=hide)
        ),
    }
    capabilities = NativeToolCapabilities(
        ports,
        {},
        workspace_root=tmp_path,
        filter_options=ToolFilterOptions.empty(),
        cancel_join_timeout_seconds=1.0,
    )
    rounds = RoundPresentation(capabilities, capabilities.state, ())
    assert rounds(("read", "present"))[1] == {"read"} and ran == [1]
    descriptions, hidden = rounds(("read",))
    assert hidden == frozenset() and set(descriptions) == {"read"}
    assert ran == [1]


OVERSIZED_PROGRAM = r"""
import os,signal
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1])
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from generation_support import SPEC
from test_ordinary_loadout import Rounds
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
wire=Rounds(root,(('tool_search',{'query':'overdue chores'}),('read',{'path':'note.txt'})))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    tools=[r for r in rows if r['kind']=='pi.tool']
    if any(r['state']['status']=='terminal' for r in tools) and any(
            r['state']['status']!='terminal' and '"intent"' in json.dumps(r['state'])
            for r in tools):
        os.kill(os.getpid(),signal.SIGKILL)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--cwd',str(root/'work'),'--no-mcp','input'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("after", ["kept", "nothing_to_load"])
def test_a_kill_inside_an_oversized_presented_strict_tool_recovers(
    root, monkeypatch, after
):
    """Presented per round, the built-in ``read`` (strict) redescribed past
    the cap after a load is declared as a foreign copy while its intent
    keeps ``strict``: killed after the intent, before a receipt, JSON
    recovers the call (review round 1: the receiptless recovery refused
    the pair). With nothing left to load the live catalog no longer
    presents per round: the presented call is a changed declaration, which
    holds the run as any such change does (DE44zj limit; review round 3:
    the session was unavailable)."""
    searching(root)
    (root / "PIPY_CONFIG_HOME" / "extensions" / "presenter.py").write_text(
        (root / "PIPY_CONFIG_HOME" / "extensions" / "presenter.py")
        .read_text()
        .replace("'Read, after the load'", "'R' * 5000")
    )
    with Child(OVERSIZED_PROGRAM, str(root), SUPPORT, home=root) as child:
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    (store,) = stores(root)
    assert len(bodies(root)) == 2 and described(root)[1]["read"] == "R" * 5000
    if after == "nothing_to_load":
        module = root / "PIPY_CONFIG_HOME" / "extensions" / "presenter.py"
        module.write_text(
            module.read_text().replace("exposure='deferred'", "exposure='hidden'")
        )
    monkeypatch.setenv(ENV, "1")
    use_rounds(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "--no-mcp", "after")
    if after == "nothing_to_load":
        assert code == 1 and "durable run is held" in streams.stderr
        assert len(bodies(root)) == 2 and stores(root) == [store]
        return
    assert code == 0, streams.stderr
    # ``read`` is not replay-safe: its uncertain call ends interrupted.
    sent = [m for m in bodies(root)[2]["messages"] if m["role"] == "tool"]
    assert len(sent) == 2 and "interrupted" in sent[1]["content"]
    assert stores(root) == [store]


def test_only_a_presented_row_admits_another_description():
    """A support row bound ``presented`` admits a round's description; any
    other row keeps the exact declaration (review round 1: a static
    description drift was admitted), and ``presented`` is only ``true``."""
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.execution_support import ExecutionSupport
    from pipy_harness.native.durable.tool_values import declares_alike
    from pipy_harness.native.tools.base import ToolDefinition

    own = ToolDefinition("t", "Own", {"type": "object"})
    row = {"descriptor": {}, "advertised": encode_canonical(own), "supported": True}
    shown = ToolDefinition("t", "Shown this round", {"type": "object"})
    big = ToolDefinition("t", "B" * 5000, {"type": "object"}, schema_mode="foreign")
    assert declares_alike(own, row)
    assert not declares_alike(shown, row) and not declares_alike(big, row)
    presented = {**row, "presented": True}
    assert declares_alike(shown, presented) and declares_alike(big, presented)
    other = ToolDefinition("t", "Own", {"type": "object", "required": []})
    assert not declares_alike(other, presented)

    def support(value: dict) -> dict:
        tools = {"t": value}
        return {"family": "model_tool", "version": 1, "workspace": "/w", "tools": tools}

    ExecutionSupport(support(presented))
    with pytest.raises(ValueError):
        ExecutionSupport(support({**row, "presented": False}))


# -- review round 2 --------------------------------------------------------------------


def test_a_merge_that_shortens_a_description_keeps_the_tool_callable(
    coded, monkeypatch, services
):
    """``read`` presented past the cap before code mode's merge and short
    after it: the registry and the product catalog both declare the short
    strict copy, so the model's call of ``read`` runs (review round 2: the
    registry kept the foreign mode and the call was blocked)."""
    _module(
        coded,
        "presenter",
        "from pipy_harness.extensions import ToolLoadoutChanges\n"
        "def present(loadout):\n"
        "    names = [t.name for t in loadout.declared_tools]\n"
        "    short = 'codemode' in names\n"
        "    read = 'Read beside code mode' if short else 'R' * 5000\n"
        "    return ToolLoadoutChanges(descriptions={'read': read})\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='present', description='P',\n"
        "        input_schema={'type': 'object'},\n"
        "        handler=lambda ctx, a: ToolResult('p'), prepare_loadout=present))\n",
    )
    (coded / "work" / "note.txt").write_text(NOTE)
    monkeypatch.setenv(ENV, "1")
    use_rounds(coded, monkeypatch, (("read", {"path": "note.txt"}),))
    selection = ("--no-mcp", "--tools", "read,present,codemode")
    code, streams = run(monkeypatch, coded, "-p", "--no-session", *selection, "hi")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert described(coded)[0]["read"] == "Read beside code mode"
    sent = [m for m in bodies(coded)[1]["messages"] if m["role"] == "tool"]
    assert NOTE in json.dumps(sent)


NO_PRESENTER_KILL = r"""
import os,signal
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1])
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from generation_support import SPEC
from test_ordinary_loadout import Rounds
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
wire=Rounds(root,(('read',{'path':'note.txt'}),('ls',{})))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    if any(r['kind']=='pi.tool' and r['state']['status']=='terminal' for r in rows):
        os.kill(os.getpid(),signal.SIGKILL)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--cwd',str(root/'work'),'--no-mcp','input'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("presenter", ["new", "gained"])
def test_a_run_killed_before_a_presenter_was_installed_keeps_its_tools(
    root, monkeypatch, presenter
):
    """Killed after ``read`` in a run without a presenter; a per-round
    presenter (and a tool to load) installed before the recovery widens
    the catalog. ``new``: the presenter is not in the run's catalog, so it
    does not present the run, which is offered its unchanged tools as saved
    and whose ``ls`` runs (review round 2: the ``presented`` rows counted as
    changed and every tool left the next request). ``gained``: the run's
    own ``present`` gains ``prepare_loadout`` (the same declaration) and
    redescribes ``ls``: the recovered request declares that and the round
    closes (review round 3: the saved exact row refused it)."""
    (root / "work" / "note.txt").write_text(NOTE)
    shown = LOADING.replace(
        "descriptions = {'present': 'Saw ' + ','.join(names)}",
        "descriptions = {'present': 'Saw ' + ','.join(names), 'ls': 'Ls, shown'}",
    )
    assert "'Ls, shown'" in shown
    if presenter == "gained":
        plain = shown.replace(", prepare_loadout=present))", "))")
        assert plain != shown
        _module(root, "presenter", plain)
    (root / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": DEFAULT_TOOLS})
    )
    with Child(NO_PRESENTER_KILL, str(root), SUPPORT, home=root) as child:
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    (store,) = stores(root)
    before = described(root)
    assert len(before) == 1 and "read" in before[0]
    assert ("present" in before[0]) is (presenter == "gained")
    _module(root, "presenter", shown)
    monkeypatch.setenv(ENV, "1")
    use_rounds(root, monkeypatch, (("read", {"path": "note.txt"}), ("ls", {})))
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "--no-mcp", "after")
    assert code == 0, streams.stderr
    recovered = described(root)[1]
    if presenter == "gained":
        assert recovered.pop("ls") == "Ls, shown"
        assert recovered.pop("present").startswith("Saw ")
        # Before the load the presenter hides ``greet``, as it does in the
        # ordinary loop.
        assert "greet" not in recovered
        before[0].pop("ls"), before[0].pop("present"), before[0].pop("greet")
    assert recovered == before[0]
    sent = [m for m in bodies(root)[2]["messages"] if m["role"] == "tool"]
    assert len(sent) == 2 and "note.txt" in sent[1]["content"]
    assert stores(root) == [store]


def test_a_mode_mismatch_needs_a_presented_row():
    """The receiptless recovery's mode check accepts an oversized foreign
    copy of a strict intent only on a row bound ``presented``, and a
    recovered run keeps a tool whose live row only widened to
    ``presented`` (review round 2)."""
    from pipy_harness.native.durable.recovery_catalog import _kept
    from pipy_harness.native.durable.tool_values import same_mode
    from pipy_harness.native.tools.base import ToolDefinition

    big = ToolDefinition("t", "B" * 5000, {"type": "object"}, schema_mode="foreign")
    small = ToolDefinition("t", "b", {"type": "object"}, schema_mode="foreign")
    row = {"descriptor": {}, "advertised": {}, "supported": True}
    presented = {**row, "presented": True}
    assert same_mode("foreign", small, None) and same_mode("strict", big, presented)
    assert not same_mode("strict", big, row) and not same_mode("strict", big, None)
    assert not same_mode("strict", small, presented)
    assert _kept(row, row) and _kept(row, presented) and _kept(presented, presented)
    assert not _kept(presented, row)
    assert not _kept(row, {**presented, "supported": False})


# -- review round 4 --------------------------------------------------------------------


KILL_AFTER = r"""
import os,signal
from pathlib import Path
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1])
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from generation_support import SPEC
from test_ordinary_loadout import Rounds
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
threshold=int(sys.argv[3])
wire=Rounds(root,json.loads(sys.argv[4]))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    ended=[r for r in rows if r['kind']=='pi.tool' and r['state']['status']=='terminal']
    if len(ended)>=threshold:
        os.kill(os.getpid(),signal.SIGKILL)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['--cwd',str(root/'work'),'--no-mcp',*json.loads(sys.argv[5])])
raise AssertionError('required kill barrier absent')
"""


def test_a_presentation_gone_after_a_second_kill_leaves_the_tool_out(root, monkeypatch):
    """Killed after ``read``; ``present`` gains ``prepare_loadout`` (it
    redescribes ``ls``), the recovery commits a request presenting ``ls``
    and is killed after ``ls``; the presenter is gone again at the next
    reopen: neither catalog presents, so ``ls``'s presented declaration is
    a changed one, left out of the recovery seed; the run's next requests
    offer ``ls`` as both catalogs declare it (its own description) and the
    run ends (review round 4: the saved request was refused and the
    session was unavailable; round 5: the next requests' declaration is
    pinned)."""
    (root / "work" / "note.txt").write_text(NOTE)
    (root / "PIPY_CONFIG_HOME" / "settings.json").write_text(
        json.dumps({"defaultTools": DEFAULT_TOOLS})
    )
    shown = LOADING.replace(
        "descriptions = {'present': 'Saw ' + ','.join(names)}",
        "descriptions = {'present': 'Saw ' + ','.join(names), 'ls': 'Ls, shown'}",
    )
    plain = shown.replace(", prepare_loadout=present))", "))")
    assert plain != shown != LOADING
    rounds = [["read", {"path": "note.txt"}], ["ls", {}]]

    def killed(threshold: int, *args: str) -> None:
        with Child(
            KILL_AFTER,
            str(root),
            SUPPORT,
            str(threshold),
            json.dumps(rounds),
            json.dumps(args),
            home=root,
        ) as child:
            assert child.wait() == -signal.SIGKILL
            child.wait_stdout_eof()

    _module(root, "presenter", plain)
    killed(1, "-p", "input")
    _module(root, "presenter", shown)
    killed(2, "--mode", "json", "-c", "after")
    assert described(root)[1]["ls"] == "Ls, shown"
    (store,) = stores(root)
    _module(root, "presenter", plain)
    monkeypatch.setenv(ENV, "1")
    use_rounds(root, monkeypatch, [tuple(r) for r in rounds])
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "--no-mcp", "last")
    assert code == 0, streams.stderr
    # The requests after the reopen declare ``ls`` as both catalogs do,
    # never the gone presentation.
    own = described(root)[0]["ls"]
    later = described(root)[2:]
    assert later and all(d["ls"] == own for d in later)
    assert stores(root) == [store]
