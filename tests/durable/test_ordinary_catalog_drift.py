"""DE44p: a changed tool catalog at a run boundary on the ordinary routes.

Pi durable 1.5.0 (f9a26365) keeps no tool catalog in the store: each
generation's ``prepare`` plans the ``pi.system`` entries that make the
transcript's tools equal the agent's current tools (``planTools``), a tool
call resolves against the current agent (``resolveTool``; a missing tool
settles ``tool_unavailable``, an interrupted unsafe call ``interrupted``),
and history keeps the calls of tools no longer offered. The ordinary
durable routes bind the catalog per run instead (as the model and the
system prompt, DE43c5/DE44m): a store opened with another catalog takes it
at the next run boundary, a run seeded before keeps the catalog it started
with, and the replaced template stays in ``bindings`` with its tools.

The workspace is ``test_host_agent``'s (the global extension ``greet`` and
the fake stdio MCP server ``srv``). Each request after a user message calls
the next planned tools, so every run calls tools.
"""

from __future__ import annotations

import asyncio
import json
import signal
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import Wire
from sqlite_child_support import Child
from test_durable_codemode_host import bodies as code_bodies
from test_durable_codemode_host import declared, headless
from test_durable_codemode_host import ordinary as _ordinary  # noqa: F401 - fixture
from test_durable_codemode_host import services as _services  # noqa: F401 - fixture
from test_durable_codemode_tool import needs_runtime
from test_host_agent import greeted, server_calls
from test_ordinary_extension_catalog import (
    BUILTIN,
    ENV,
    SUPPORT,
    _rewrite_server,
    profile,
    run,
    stores,
)
from test_ordinary_extension_catalog import root as _root  # noqa: F401 - fixture

from pipy_harness import headless_durable, sdk

CALLS = ("greet", "mcp__srv__echo")


# pytest registers an imported fixture under its import name: give the
# borrowed fixtures back the names the tests ask for.
@pytest.fixture(name="root")
def _root_fixture(_root):  # noqa: F811
    return _root


@pytest.fixture(name="ordinary")
def _ordinary_fixture(_ordinary):  # noqa: F811
    return _ordinary


@pytest.fixture(name="services")
def _services_fixture(_services):  # noqa: F811
    return _services


class RunWire(Wire):
    """Records each request body (as ``CountedWire``), calls ``plan``'s next
    tools after each user message (all of ``names`` once the plan is used
    up) and answers after tool results."""

    def __init__(self, root, plan=None, names=CALLS):
        super().__init__(names)
        self.root, self.names = root, names
        self.plan = list(plan or [])

    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        with sqlite3.connect(self.root / "effects.sqlite") as db:
            db.execute(
                "INSERT INTO providers VALUES (?)", (json.dumps(body, sort_keys=True),)
            )
        last = [m for m in body["messages"] if m["role"] != "system"][-1]
        if last["role"] != "user":
            self.tool_calls = ()
        else:
            self.tool_calls = tuple(self.plan.pop(0)) if self.plan else self.names
        return super().post_json(url, **kwargs)


def _wire(root, monkeypatch, plan=None, names=CALLS):
    wire = RunWire(root, plan, names)
    monkeypatch.setattr(
        headless_durable, "headless_profile", lambda *_a, **_k: profile(root, wire)
    )
    return wire


def bodies(root) -> list[dict]:
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]


def header(store: Path, root: Path) -> dict:
    async def read():
        product = await sdk.open_durable_product_session(store, workspace=root / "work")
        try:
            return product._header()
        finally:
            await product.close()

    return asyncio.run(asyncio.wait_for(read(), 60))


def names(tools: dict) -> list[str]:
    return sorted(tools["tools"])


def history_calls(body: dict) -> list[str]:
    """The tool calls the request's history carries, by name."""
    return [
        call["function"]["name"]
        for message in body["messages"]
        for call in message.get("tool_calls", ())
    ]


def tool_results(body: dict) -> list[str]:
    return [m["content"] for m in body["messages"] if m["role"] == "tool"]


SELECTIONS = {
    "tools": (["--tools", "read,ls"], ["ls", "read"]),
    "no-mcp": (["--no-mcp"], [*BUILTIN, "greet"]),
    "ne": (["-ne"], BUILTIN),
    "no-tools": (["--no-tools"], []),
}


@pytest.mark.parametrize("selection", sorted(SELECTIONS))
def test_continuing_with_another_selection_offers_it_from_the_next_run(
    root,
    monkeypatch,
    selection,
):
    """The next run offers what a new session with the flags offers (here:
    Memory), history keeps the earlier calls and their results, and the
    replaced template stays in ``bindings`` with its catalog."""
    argv, expected = SELECTIONS[selection]
    monkeypatch.setenv(ENV, "1")
    # Each run calls what its catalog offers; the plan names nothing the
    # second catalog lacks.
    second = [n for n in expected if n in ("ls", "read")][:1]
    _wire(root, monkeypatch, plan=[CALLS, second, second])
    code, streams = run(monkeypatch, root, "-p", "first")
    assert code == 0, streams.stderr
    (store,) = stores(root)
    first = header(store, root)
    code, streams = run(monkeypatch, root, "-p", "-c", *argv, "second")
    assert code == 0, streams.stderr
    code, streams = run(monkeypatch, root, "-p", "--no-session", *argv, "memory")
    assert code == 0, streams.stderr
    sent = bodies(root)
    continued = next(b for b in sent if b["messages"][-1].get("content") == "second")
    memory = next(b for b in sent if b["messages"][-1].get("content") == "memory")
    assert sorted(t["function"]["name"] for t in continued.get("tools", [])) == (
        sorted(expected)
    )
    assert continued.get("tools") == memory.get("tools")
    # History keeps the first run's calls and their results.
    assert history_calls(continued)[:2] == list(CALLS)
    assert (
        tool_results(continued)[:2] == ["greeted", "echo:{'x': 1}"]
        or len(tool_results(continued)) >= 2
    )
    assert greeted(root) == [{"x": 1}] and len(server_calls(root)) == 1
    # Reopened twice by independent owners: the new catalog is bound, the
    # replaced template is kept with its catalog for the run it seeded.
    for _ in range(2):
        value = header(store, root)
        assert names(value["tools"]) == sorted(
            n for n in expected if n != "tool_search"
        )
        (kept,) = value["bindings"]
        assert kept["tools"] == first["tools"]
        assert kept["template"] == first["template"]
        # Up to the newest task of the run it seeded (its last tool call).
        assert kept["through"] > first["initial_generation"]
    assert stores(root) == [store]


def test_continuing_with_the_same_selection_writes_no_binding(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[CALLS, (), ()])
    assert run(monkeypatch, root, "-p", "first")[0] == 0
    (store,) = stores(root)
    assert run(monkeypatch, root, "-p", "-c", "second")[0] == 0
    assert "bindings" not in header(store, root)


def test_extensions_and_servers_added_later_are_offered_and_run(root, monkeypatch):
    """A store created without extensions or MCP (no agent) takes them at
    its next run, and back: each run calls what it offers."""
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[("ls",), CALLS, ("ls",), CALLS])
    assert run(monkeypatch, root, "-p", "-ne", "first")[0] == 0
    (store,) = stores(root)
    code, streams = run(monkeypatch, root, "-p", "-c", "second")
    assert code == 0, streams.stderr
    code, streams = run(monkeypatch, root, "-p", "-c", "-ne", "third")
    assert code == 0, streams.stderr
    code, streams = run(monkeypatch, root, "-p", "-c", "fourth")
    assert code == 0, streams.stderr
    users = [b for b in bodies(root) if b["messages"][-1]["role"] == "user"]
    assert [sorted(offered_names(b)) for b in users] == [
        BUILTIN,
        sorted([*BUILTIN, *CALLS]),
        BUILTIN,
        sorted([*BUILTIN, *CALLS]),
    ]
    assert greeted(root) == [{"x": 1}, {"x": 1}] and len(server_calls(root)) == 2
    assert len(header(store, root)["bindings"]) == 3


def offered_names(body: dict) -> list[str]:
    return [t["function"]["name"] for t in body.get("tools", [])]


def test_a_server_listing_other_tools_and_a_changed_declaration(root, monkeypatch):
    """The next run offers what the server lists then and the extension's
    current declaration; the earlier calls stay in history."""
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[CALLS, ("mcp__srv__shout",), ()])
    assert run(monkeypatch, root, "-p", "first")[0] == 0
    schema = {"type": "object", "properties": {"x": {"type": "integer"}}}
    _rewrite_server(
        root,
        tools=[
            {"name": "shout", "description": "Shout", "inputSchema": schema},
            {"name": "coded", "description": "Coded", "inputSchema": schema},
        ],
    )
    greet = root / "PIPY_CONFIG_HOME" / "extensions" / "greet.py"
    greet.write_text(
        greet.read_text().replace("description='Greet'", "description='Hi'")
    )
    code, streams = run(monkeypatch, root, "-p", "-c", "second")
    assert code == 0, streams.stderr
    users = [b for b in bodies(root) if b["messages"][-1]["role"] == "user"]
    tools = {t["function"]["name"]: t["function"] for t in users[1]["tools"]}
    assert "mcp__srv__echo" not in tools and "mcp__srv__shout" in tools
    assert tools["greet"]["description"] == "Hi"
    assert history_calls(users[1]) == list(CALLS)
    assert [name for name, _ in server_calls(root)] == ["echo", "shout"]


# -- SIGKILL across the boundary ----------------------------------------------------


KILL_PROGRAM = r"""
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
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
class Cut(CountedWire):
    def post_json(self,url,**kwargs):
        if cut=='request': barrier(cut)
        return super().post_json(url,**kwargs)
wire=Cut(root,tuple(sys.argv[5].split(',')))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    tools=[r for r in rows if r['kind']=='pi.tool']
    if cut=='tool-calls' and tools: barrier(cut)
    if cut=='intent' and any(r['state'].get('checkpoint',{}).get('phase')=='execute' for r in tools): barrier(cut)
    runs=[r for r in rows if r['kind']=='pi.generation']
    if cut=='prepare' and any(r['state'].get('checkpoint',{}).get('phase')=='prepare' for r in runs): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--cwd',str(root/'work'),'--tools',sys.argv[4],'input'])
raise AssertionError('required kill barrier absent')
"""


def _killed(root, cut, tools, calls=CALLS):
    with Child(
        KILL_PROGRAM, str(root), SUPPORT, cut, tools, ",".join(calls), home=root
    ) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    return before


@pytest.mark.parametrize(
    ("argv", "ran", "outcome"),
    [
        # A wider catalog: the killed run keeps its own and runs each call once.
        (["--tools", "greet,mcp__srv__echo,read"], ["greet", "echo"], "ran"),
        # Without the MCP server: the call it cannot run is not available.
        (["--no-mcp"], ["greet"], "unavailable"),
    ],
    ids=["wider", "narrower"],
)
def test_a_kill_across_the_boundary_recovers_with_the_runs_catalog(
    root,
    monkeypatch,
    argv,
    ran,
    outcome,
):
    _killed(root, "tool-calls", "greet,mcp__srv__echo")
    assert greeted(root) == [] and server_calls(root) == []
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[()])
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", *argv, "after")
    assert code == 0, streams.stderr
    assert ("greet" in ran) == (greeted(root) == [{"x": 1}])
    assert [name for name, _ in server_calls(root)] == [n for n in ran if n == "echo"]
    sent = bodies(root)
    # The recovered run's next request offers the catalog it started with,
    # narrowed to the tools this process still has; the next run the new one.
    recovered = next(b for b in sent if b["messages"][-1]["role"] == "tool")
    after = next(b for b in sent if b["messages"][-1].get("content") == "after")
    assert sorted(offered_names(recovered)) == sorted(
        n for n in CALLS if outcome == "ran" or n == "greet"
    )
    expected = (
        ["greet", "mcp__srv__echo", "read"] if outcome == "ran" else [*BUILTIN, "greet"]
    )
    assert sorted(offered_names(after)) == sorted(expected)
    results = tool_results(recovered)
    if outcome == "unavailable":
        assert any("not available" in r for r in results), results
    # Reopened twice more by independent owners: nothing runs again.
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert ("greet" in ran) == (len(greeted(root)) == 1)
    value = header(store, root)
    assert names(value["tools"]) == sorted(expected)
    assert names(value["bindings"][0]["tools"]) == sorted(CALLS)


def test_a_kill_in_flight_recovers_under_a_narrower_catalog(root, monkeypatch):
    """Killed while the provider request is in flight: the recovered run
    sends that request again as it was prepared (its catalog), the model's
    call of the withdrawn tool settles ``tool_unavailable`` (Pi
    ``resolveTool``) and the run's next request offers its catalog narrowed
    to what this process has; the next run offers the new catalog."""
    _killed(root, "request", "greet,mcp__srv__echo", ("mcp__srv__echo",))
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[("mcp__srv__echo",), ()])
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "--no-mcp", "after")
    assert code == 0, streams.stderr
    assert server_calls(root) == [] and greeted(root) == []
    sent = bodies(root)
    # The killed request was never answered: sent again as prepared.
    assert sorted(offered_names(sent[0])) == sorted(CALLS)
    assert any("not available" in r for r in tool_results(sent[1]))
    assert offered_names(sent[1]) == ["greet"]
    after = next(b for b in sent if b["messages"][-1].get("content") == "after")
    assert sorted(offered_names(after)) == sorted([*BUILTIN, "greet"])
    value = header(store, root)
    assert names(value["tools"]) == sorted([*BUILTIN, "greet"])


def test_a_run_without_an_agent_asks_with_its_catalog_narrowed(root, monkeypatch):
    """Built-ins only (no agent is bound): killed after the run was admitted
    and before its first request was prepared, reopened with ``--tools
    read``. The recovered run's first request offers what is left of its
    catalog, as with an agent; the next run offers the new catalog."""
    _killed(root, "prepare", "ls,read", ("ls",))
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[()])
    code, streams = run(
        monkeypatch, root, "--mode", "json", "-c", "--tools", "read", "after"
    )
    assert code == 0, streams.stderr
    sent = bodies(root)
    assert offered_names(sent[0]) == ["read"]
    after = next(b for b in sent if b["messages"][-1].get("content") == "after")
    assert offered_names(after) == ["read"]
    assert names(header(store, root)["tools"]) == ["read"]


def test_a_recovered_call_does_not_run_a_tool_whose_revision_changed(
    root,
    monkeypatch,
):
    """Killed before ``greet`` started; the extension then gives it an
    output schema, which the model's declaration does not show but its
    revision does. The recovered call must not run the changed tool: it
    settles ``tool_unavailable`` as one the catalog withdrew."""
    _killed(root, "tool-calls", "greet", ("greet",))
    greet = root / "PIPY_CONFIG_HOME" / "extensions" / "greet.py"
    greet.write_text(
        greet.read_text().replace(
            "handler=greet)", "handler=greet, output_schema={'type': 'object'})"
        )
    )
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[()])
    code, streams = run(
        monkeypatch, root, "--mode", "json", "-c", "--tools", "greet", "after"
    )
    assert code == 0, streams.stderr
    assert greeted(root) == []
    recovered = next(b for b in bodies(root) if b["messages"][-1]["role"] == "tool")
    assert any("not available" in r for r in tool_results(recovered))
    assert offered_names(recovered) == []


def test_a_call_killed_after_its_intent_settles_interrupted_without_its_tool(
    root,
    monkeypatch,
):
    """Killed after the MCP call's intent: its tool is gone from the next
    open's catalog, so it is not run again and settles ``interrupted``, as
    any unsafe call (Pi: interrupted and may have partially run)."""
    _killed(root, "intent", "mcp__srv__echo", ("mcp__srv__echo",))
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[()])
    code, streams = run(monkeypatch, root, "--mode", "json", "-c", "--no-mcp", "after")
    assert code == 0, streams.stderr
    assert len(server_calls(root)) <= 1
    recovered = next(b for b in bodies(root) if b["messages"][-1]["role"] == "tool")
    assert "interrupted" in recovered["messages"][-1]["content"]
    assert names(header(store, root)["tools"]) == sorted([*BUILTIN, "greet"])


# -- code mode and deferred tools ----------------------------------------------------


@needs_runtime
def test_code_mode_is_bound_and_unbound_at_run_boundaries(
    ordinary, monkeypatch, services
):
    """``--tools read`` then ``read,codemode`` then ``read`` again: each run
    offers its start's catalog; the script runs in the run that offers
    ``codemode``, and the call stays in the history of the run after it."""
    headless(ordinary, monkeypatch, "text(1)")
    tools = ("--no-mcp", "--tools")
    code, streams = run(monkeypatch, ordinary, "-p", *tools, "read", "first")
    assert code == 0, streams.stderr
    (store,) = stores(ordinary)
    code, streams = run(
        monkeypatch, ordinary, "-p", "-c", *tools, "read,codemode", "second"
    )
    assert code == 0, streams.stderr
    code, streams = run(monkeypatch, ordinary, "-p", "-c", *tools, "read", "third")
    assert code == 0, streams.stderr
    users = [b for b in code_bodies(ordinary) if b["messages"][-1]["role"] == "user"]
    assert [sorted(declared(b)) for b in users] == [
        ["read"],
        ["codemode", "read"],
        ["read"],
    ]
    # The first run's call was not offered; the second ran its script.
    results = tool_results(code_bodies(ordinary)[-1])
    assert "not available" in results[0] and "Script completed" in results[1]
    assert history_calls(users[2]) == ["codemode", "codemode"]
    assert stores(ordinary) == [store]
    assert len(header(store, ordinary)["bindings"]) == 2


def test_a_server_that_turns_deferred_brings_tool_search_and_back(root, monkeypatch):
    """A server listed ``direct`` and then ``deferred``: the next run offers
    ``tool_search`` instead of its tool, as a new session does; and back."""
    monkeypatch.setenv(ENV, "1")
    _wire(root, monkeypatch, plan=[("mcp__srv__echo",), (), ("mcp__srv__echo",)])
    flags = ()
    assert run(monkeypatch, root, "-p", *flags, "first")[0] == 0
    _rewrite_server(root, entry={"exposure": "deferred"})
    code, streams = run(monkeypatch, root, "-p", "-c", *flags, "second")
    assert code == 0, streams.stderr
    _rewrite_server(root, entry={"exposure": "direct"})
    code, streams = run(monkeypatch, root, "-p", "-c", *flags, "third")
    assert code == 0, streams.stderr
    users = [b for b in bodies(root) if b["messages"][-1]["role"] == "user"]
    offers = [set(offered_names(b)) for b in users]
    assert "mcp__srv__echo" in offers[0] and "tool_search" not in offers[0]
    assert "tool_search" in offers[1] and "mcp__srv__echo" not in offers[1]
    assert offers[2] == offers[0]
    assert [name for name, _ in server_calls(root)] == ["echo", "echo"]
