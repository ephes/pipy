"""DE44i: the ordinary loop's two tool stops on the durable product loop.

The ordinary loop runs at most ``--tool-budget`` (50) direct tool calls per
agent run (a call over it gets ``tool budget exhausted (limit N)`` without
running) and fails the run on the third malformed call in a row. Pi's
durable loop has neither. The ordinary binding (ordinary SDK under the
durable policy, print/JSON, RPC, TUI) stores both stops in its store when
it creates it; every opener of that store, the explicit durable SDK
included, then counts the same way. A store the explicit SDK creates keeps
Pi's behaviour. Memory and SQLite in process; SQLite also across a SIGKILL
in the middle of a tool and in the middle of a provider request.
"""

from __future__ import annotations

import json
import signal
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_product_process import SUPPORT
from test_session_selection import bucket_of
from tool_support import Keyed, counts, database

from pipy_harness import sdk
from pipy_harness.native.durable import tool_stops
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.session_discovery import create_session_store
from pipy_harness.native.tools.base import ToolArgumentError

ENV = "PIPY_DURABLE_DEFAULT"
BAD = '{"x": "two"}'
GOOD = '{"x": 1}'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv(ENV, "1")
    database(tmp_path)


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path.resolve()


class Script(Wire):
    """One scripted answer per request: a round of ``(tool, arguments)``
    calls, or ``()`` for a plain answer (``done``)."""

    def __init__(self, *rounds):
        super().__init__()
        self.rounds = list(rounds)

    def post_json(self, url, **kwargs):
        calls = self.rounds.pop(0) if self.rounds else ()
        self.tool_calls = tuple(name for name, _ in calls)
        response = super().post_json(url, **kwargs)
        if calls:
            index = len(self.calls)
            message = response.body["choices"][0]["message"]
            for i, (call, (_, arguments)) in enumerate(
                zip(message["tool_calls"], calls, strict=True)
            ):
                call["id"] = f"call:{index}:{i}"
                call["function"]["arguments"] = arguments
        return response


def profile(root, wire):
    return sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth" / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def registry(root):
    port = Keyed(root)
    return {"keyed": ToolRegistration(port, "fixture.keyed", "1")}


def ordinary(kind, root, workspace, wire, tools):
    """An ordinary SDK session on Memory, or on an ordinary SQLite store
    (created as the CLI routes create one)."""
    if kind == "memory":
        return sdk.create_product_session(
            workspace=workspace, provider=profile(root, wire), tools=tools
        )
    path = create_session_store(
        bucket_of(workspace),
        "stops",
        workspace=workspace,
        profile=profile(root, wire),
        tools=tools,
        tool_stops=True,
    )
    return sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(root, wire),
        tools=tools,
    )


def results(snapshot):
    return [
        m.content.value
        for m in snapshot.messages
        if type(m).__name__ == "AgentToolResultMessage"
    ]


def exhausted(limit):
    return (
        "<harness>\n[error (budget_exhausted)] tool budget exhausted "
        f"(limit {limit})\n</harness>"
    )


def sent_tools(wire, index):
    body = wire.calls[index][1]["body"]
    return [m["content"] for m in body["messages"] if m["role"] == "tool"]


@pytest.fixture
def budget(monkeypatch):
    monkeypatch.setattr(tool_stops, "ORDINARY_BUDGET", 3)
    return 3


# -- the ordinary binding ---------------------------------------------------------


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_the_ordinary_sdk_binds_the_builtin_tools(tmp_path, workspace, kind):
    (workspace / "notes.txt").write_text("hello\n")
    wire = Script((("ls", '{"path": "."}'),), ())
    with ordinary(kind, tmp_path, workspace, wire, None) as session:
        result = session.submit("list the files")
    assert result.provider_failure is None
    [listing] = results(result)
    assert "notes.txt" in listing
    offered = [t["function"]["name"] for t in wire.calls[0][1]["body"]["tools"]]
    assert sorted(offered) == sorted(
        ["read", "ls", "grep", "find", "write", "edit", "bash"]
    )
    assert len(wire.calls) == 2


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_a_call_over_the_budget_settles_without_running(
    tmp_path, workspace, kind, budget
):
    wire = Script(
        (("keyed", GOOD), ("keyed", BAD), ("keyed", GOOD), ("keyed", GOOD)),
        (("keyed", BAD),),
        (),
    )
    with ordinary(kind, tmp_path, workspace, wire, registry(tmp_path)) as session:
        result = session.submit("work")
        assert result.provider_failure is None
        # Every call takes a place, a malformed one too; a call over the
        # budget is not validated.
        assert results(result)[2:] == [
            "actual fixture output",
            exhausted(budget),
            exhausted(budget),
        ]
        assert "invalid_arguments" in results(result)[1]
        assert counts(tmp_path)["calls"] == 2
        # The budget is per run: the next submission's run starts at zero.
        wire.rounds = [(("keyed", GOOD),), ()]
        again = session.submit("more")
    assert results(again)[-1] == "actual fixture output"
    assert counts(tmp_path)["calls"] == 3
    assert len(wire.calls) == 5


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_the_third_malformed_call_in_a_row_ends_the_run(tmp_path, workspace, kind):
    wire = Script((("keyed", BAD),), (("keyed", BAD),), (("keyed", BAD),), ())
    with ordinary(kind, tmp_path, workspace, wire, registry(tmp_path)) as session:
        result = session.submit("work")
        failure = result.provider_failure
        assert failure is not None
        assert failure.error_type == "DurableRunFailed"
        assert "(tool_malformed)" in failure.message.value
        # No request after the third malformed call.
        assert len(wire.calls) == 3
        assert len(results(result)) == 3
        # The lifetime stays usable; the next run counts from zero.
        wire.rounds = [(("keyed", BAD),), ()]
        again = session.submit("again")
    assert again.provider_failure is None
    assert counts(tmp_path)["calls"] == 0


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_a_call_that_runs_resets_the_malformed_streak(tmp_path, workspace, kind):
    wire = Script(
        (("keyed", BAD), ("keyed", BAD)),
        (("keyed", GOOD), ("keyed", BAD)),
        (("keyed", BAD),),
        (("nothing", GOOD),),
        (),
    )
    with ordinary(kind, tmp_path, workspace, wire, registry(tmp_path)) as session:
        result = session.submit("work")
    # An unoffered call neither counts nor resets (the ordinary
    # unauthorized call); the streak never reached three.
    assert result.provider_failure is None
    assert len(wire.calls) == 5 and counts(tmp_path)["calls"] == 1


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_a_valid_call_after_the_third_malformed_one_does_not_undo_the_stop(
    tmp_path, workspace, kind
):
    """Review round 1: the round settles whole (the valid call runs), but
    the streak reached three inside it, so the run ends there."""
    wire = Script((("keyed", BAD), ("keyed", BAD), ("keyed", BAD), ("keyed", GOOD)), ())
    with ordinary(kind, tmp_path, workspace, wire, registry(tmp_path)) as session:
        result = session.submit("work")
    assert result.provider_failure is not None
    assert "(tool_malformed)" in result.provider_failure.message.value
    assert len(wire.calls) == 1 and counts(tmp_path)["calls"] == 1


class Strict(Keyed):
    """``argument_error``: the tool rejects its arguments itself
    (``ToolArgumentError``); ``reports``: it succeeds and reports an error
    diagnostic coded ``invalid_arguments``."""

    def __init__(self, root, mode, name="keyed"):
        super().__init__(root, name)
        self.mode = mode

    def invoke(self, request, context):
        if self.mode == "argument_error":
            raise ToolArgumentError("keyed", "x is out of range", field_path=("x",))
        if self.mode == "empty":
            # Looks like a Harness refusal: no output, one coded error.
            context.report_diagnostic(
                severity="error", message="looked odd", code="blocked"
            )
            result = super().invoke(request, context)
            return replace(result, output_text="")
        context.report_diagnostic(
            severity="error", message="looked odd", code="invalid_arguments"
        )
        return super().invoke(request, context)


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
@pytest.mark.parametrize("mode", ["argument_error", "reports"])
def test_the_stored_outcome_decides_what_is_malformed(tmp_path, workspace, kind, mode):
    """Review round 1: a tool's own argument error counts as malformed (the
    ordinary loop's ``malformed_arguments``); a diagnostic a successful
    tool reports does not, whatever its code."""
    tools = {"keyed": ToolRegistration(Strict(tmp_path, mode), "fixture.strict", "1")}
    wire = Script((("keyed", GOOD),), (("keyed", GOOD),), (("keyed", GOOD),), ())
    with ordinary(kind, tmp_path, workspace, wire, tools) as session:
        result = session.submit("work")
    if mode == "argument_error":
        assert result.provider_failure is not None
        assert "(tool_malformed)" in result.provider_failure.message.value
        assert len(wire.calls) == 3
    else:
        assert result.provider_failure is None
        assert len(wire.calls) == 4 and counts(tmp_path)["calls"] == 3


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_a_tool_that_ran_resets_the_streak_whatever_it_reports(
    tmp_path, workspace, kind
):
    """Review round 2: a successful run with no output and a ``blocked``
    diagnostic of its own is not a Harness refusal (its receipt has an
    intent), so it resets the streak like any result the tool returned."""
    tools = {
        **registry(tmp_path),
        "empty": ToolRegistration(
            Strict(tmp_path, "empty", "empty"), "fixture.empty", "1"
        ),
    }
    wire = Script(
        (("keyed", BAD),),
        (("keyed", BAD),),
        (("empty", GOOD),),
        (("keyed", BAD),),
        (),
    )
    with ordinary(kind, tmp_path, workspace, wire, tools) as session:
        result = session.submit("work")
    assert result.provider_failure is None
    assert len(wire.calls) == 5 and counts(tmp_path)["calls"] == 1


@pytest.mark.parametrize("size", [5, 56000])
@pytest.mark.parametrize("unoffered", [False, True])
def test_a_hook_that_clears_a_refusal_keeps_its_kind(
    tmp_path, workspace, size, unoffered
):
    """Review rounds 3–4: an ``afterTool`` hook may turn every Harness
    refusal into a success, which drops the diagnostic (a short result also
    the receipt). An ``invalid_arguments`` refusal still counts by its
    stored ``malformed_arguments``, so the third ends the run; an unoffered
    call between malformed ones stays neutral (it neither counts nor
    resets). An ordinary store reopened by
    the explicit SDK with an agent whose hook does that."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
    from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
    from pipy_harness.native.durable.registry import Extension, Hook, Registry

    def clears(call, result, api, context):
        return AgentToolResultTransform(ProductContent("f" * size), is_error=False)

    tools = registry(tmp_path)
    port = tools["keyed"].port
    agent: Registry = Registry()
    agent.install(Extension("coding", tools=(DurableTool(port.definition),)))
    agent.install(Extension("audit", hooks=(Hook("pi.tool", {"afterTool": clears}),)))
    middle = ((("nothing", GOOD),),) if unoffered else ()
    wire = Script((("keyed", BAD),), (("keyed", BAD),), *middle, (("keyed", BAD),), ())
    path = create_session_store(
        bucket_of(workspace),
        "hooked",
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools=tools,
        tool_stops=True,
    )
    with sdk.open_durable_sync_session(
        path,
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools=tools,
        agent=AgentSource(agent),
    ) as session:
        session.submit("work")
        result = session.resume()
    # The unoffered call neither counts nor resets: the third malformed call
    # (the fourth call) ends the run, one request later.
    assert len(wire.calls) == (4 if unoffered else 3), result.inspection
    assert counts(tmp_path)["calls"] == 0


def test_the_explicit_sdk_keeps_pi_behaviour(tmp_path, workspace, budget):
    """Neither stop applies to a store the explicit SDK created: three
    malformed calls in a row do not end the run, and a valid call past the
    ordinary budget runs (review round 1)."""
    wire = Script(
        (("keyed", GOOD), ("keyed", GOOD), ("keyed", GOOD)),
        (("keyed", BAD),),
        (("keyed", BAD),),
        (("keyed", BAD),),
        (("keyed", GOOD),),
        (),
    )
    with sdk.create_durable_sync_session(
        workspace / "explicit.sqlite",
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools=registry(tmp_path),
    ) as session:
        session.submit("work")
        result = session.resume()
    assert result.inspection.outcome == "completed"
    assert counts(tmp_path)["calls"] == 4 and len(wire.calls) == 6
    malformed = [sent_tools(wire, i)[-1] for i in (2, 3, 4)]
    assert all("invalid_arguments" in text for text in malformed), malformed
    assert sent_tools(wire, 5)[-1] == "actual fixture output"


def test_an_explicit_store_with_tools_refuses_the_ordinary_open(tmp_path, workspace):
    wire = Script()
    path = workspace / "explicit.sqlite"
    sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, wire), tools=None
    ).close()
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.open_product_session(
            workspace=workspace, session_path=path, provider=profile(tmp_path, wire)
        )
    assert refused.value.capability == "tools"
    assert wire.calls == []


def test_an_ordinary_store_takes_another_tool_set(tmp_path, workspace):
    """DE44p: an ordinary store opened with another tool set takes it at its
    next run (test_ordinary_catalog_drift.py); the stops stay."""
    wire = Script(())
    path = create_session_store(
        bucket_of(workspace),
        "stops",
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools=None,
        tool_stops=True,
    )
    with sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools={},
    ) as session:
        session.submit("hi")
    assert not wire.calls[0][1]["body"].get("tools")
    # The tools it was created with are bound again at the next run.
    wire.rounds = [()]
    with sdk.open_product_session(
        workspace=workspace, session_path=path, provider=profile(tmp_path, wire)
    ) as session:
        session.submit("again")
    assert len(wire.calls[1][1]["body"]["tools"]) == 7


def test_plain_tool_ports_still_refuse(tmp_path, workspace):
    from pipy_harness.native.tools.registry import production_tool_registry

    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.create_product_session(
            workspace=workspace,
            provider=profile(tmp_path, Script()),
            tools=dict(production_tool_registry()),
        )
    assert refused.value.capability == "tools"


def test_a_reopened_store_counts_the_same_way_in_the_explicit_sdk(
    tmp_path, workspace, budget
):
    """The stops are stored: the explicit durable SDK, which writes none,
    applies them to an ordinary store it reopens."""
    wire = Script((("keyed", GOOD),), ())
    with ordinary("sqlite", tmp_path, workspace, wire, registry(tmp_path)) as session:
        session.submit("first")
    path = next(bucket_of(workspace).glob("*.sqlite"))
    wire.rounds = [
        (("keyed", GOOD),) * 4,
        (),
        (("keyed", BAD),),
        (("keyed", BAD),),
        (("keyed", BAD),),
        (),
    ]
    with sdk.open_durable_sync_session(
        path,
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools=registry(tmp_path),
    ) as reopened:
        reopened.submit("second")
        result = reopened.resume()
        admission = reopened.submit("third")
        reopened.resume()
        status = reopened.submission_status(admission.submission_id).to_tree()
    texts = [
        m.decode().content.value
        for m in result.completed.messages
        if type(m.decode()).__name__ == "AgentToolResultMessage"
    ]
    assert texts[1:] == ["actual fixture output"] * 3 + [exhausted(budget)]
    assert counts(tmp_path)["calls"] == 4
    # The third malformed call in a row ended the third run without
    # another request (2 requests per earlier run, 3 for this one).
    assert len(wire.calls) == 7
    assert (status["status"], status["reason"]) == ("unanswered", "tool_malformed")


# -- SIGKILL cuts in the ordinary writer --------------------------------------------


STOPS_PROGRAM = r"""
import sqlite3
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from generation_support import SPEC,Wire
from tool_support import Keyed,counts,database
from pipy_harness import sdk
from pipy_harness.native.durable import sqlite,tool_stops
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.session_discovery import create_session_store
root=Path(sys.argv[1]);cut=sys.argv[3];script=json.loads(sys.argv[4]);database(root)
os.environ['PIPY_DURABLE_DEFAULT']='1'
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
tool_stops.ORDINARY_BUDGET=50 if cut=='unoffered-call' else 3
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
class Scripted(Wire):
    def post_json(self,url,**kw):
        n=len(self.calls)
        calls=script[n] if n<len(script) else []
        with sqlite3.connect(root/'effects.sqlite') as db: db.execute('INSERT INTO providers VALUES (?)',('x',))
        self.tool_calls=tuple(c[0] for c in calls)
        response=super().post_json(url,**kw)
        for i,(call,c) in enumerate(zip(response.body['choices'][0]['message'].get('tool_calls',[]),calls)):
            call['id']=f'call:{n}:{i}';call['function']['arguments']=c[1]
        return response
ports=[Keyed(root,name,barrier=barrier,cut='effect' if cut=='effect' and name=='keyed' else '') for name in ('keyed','later')]
registry={p.definition.name:ToolRegistration(p,'fixture.'+p.definition.name,'1') for p in ports}
wire=Scripted()
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
armed=False
def committed(db):
    if not armed:return
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    if cut=='unoffered-call' and any(r['kind']=='pi.tool' and r['input'].get('unoffered') and r['state']['status']=='running' for r in rows):
        barrier(cut)
    if cut!='second-round' or len(wire.calls)!=2:return
    if any(r['kind']=='pi.generation' and r['state']['status']=='waiting' for r in rows):
        barrier(cut)
sqlite._after_commit=committed
path=create_session_store(root/'bucket','stops',workspace=root,profile=profile,tools=registry,tool_stops=True)
session=sdk.open_product_session(workspace=root,session_path=path,provider=profile,tools=registry)
armed=True
session.submit('input')
raise AssertionError('required kill barrier absent')
"""


def _kill(tmp_path, cut, script):
    with Child(
        STOPS_PROGRAM, str(tmp_path), SUPPORT, cut, json.dumps(script), home=tmp_path
    ) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    return before


def _tools(root):
    return {
        name: ToolRegistration(Keyed(root, name), "fixture." + name, "1")
        for name in ("keyed", "later")
    }


def _reopen(tmp_path, wire):
    path = next((tmp_path / "bucket").glob("*.sqlite"))
    return sdk.open_product_session(
        workspace=tmp_path,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools=_tools(tmp_path),
    )


@pytest.mark.parametrize("style", ["ordinary", "explicit"])
def test_a_kill_in_a_tool_keeps_its_place_in_the_budget(tmp_path, style):
    """SIGKILL in the ordinary SDK after the first call's unsafe effect,
    before its receipt. Reopened by either SDK style (DE44c acceptance:
    recovery across styles), the run settles that call once without
    running it again and counts it: of the next round's three calls two
    run (budget 3)."""
    before = _kill(tmp_path, "effect", [[["keyed", GOOD]]])
    assert before["counts"]["applications"] == 1
    if style == "ordinary":
        wire = Script((("later", GOOD),) * 3, (), ())
        with _reopen(tmp_path, wire) as session:
            result = session.submit("next")
        assert result.provider_failure is None
        settled = results(result)
        assert len(wire.calls) == 3
    else:
        wire = Script((("later", GOOD),) * 3, ())
        path = next((tmp_path / "bucket").glob("*.sqlite"))
        with sdk.open_durable_sync_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools=_tools(tmp_path),
        ) as reopened:
            resumed = reopened.resume()
        assert resumed.inspection.outcome == "completed"
        settled = [
            m.content.value
            for m in (m.decode() for m in resumed.completed.messages)
            if type(m).__name__ == "AgentToolResultMessage"
        ]
        assert len(wire.calls) == 2
    assert "uncertain" in settled[0]
    assert settled[1:] == ["actual fixture output"] * 2 + [exhausted(3)]
    # The killed call ran once; two of the three later calls ran
    # (``calls`` counts every invocation, ``applications`` every key).
    assert counts(tmp_path)["applications"] == 3
    assert counts(tmp_path)["calls"] == 3


def test_a_kill_between_malformed_calls_keeps_the_streak(tmp_path):
    """SIGKILL while the second malformed call waits for its task. The
    reopened run counts the first one: the third malformed call ends it."""
    _kill(tmp_path, "second-round", [[["keyed", BAD]], [["keyed", BAD]]])
    wire = Script((("keyed", BAD),), (), ())
    path = next((tmp_path / "bucket").glob("*.sqlite"))
    with sdk.open_durable_sync_session(
        path,
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools=_tools(tmp_path),
    ) as reopened:
        result = reopened.resume()
    messages = [m.decode() for m in result.completed.messages]
    # The recovered run sent its third request and stopped after its third
    # malformed call, without another request and without an answer.
    assert len(wire.calls) == 1
    assert [type(m).__name__ for m in messages[-2:]] == [
        "AgentAssistantMessage",
        "AgentToolResultMessage",
    ]
    assert sum(type(m).__name__ == "AgentToolResultMessage" for m in messages) == 3


def test_an_unoffered_call_cut_off_at_the_restart_limit_resets_the_streak(tmp_path):
    """Review round 4: an unoffered call killed in its call phase and ended
    at the restart limit before it was refused has an interrupted ending:
    it resets the streak like any interrupted call, so one more malformed
    call does not end the run."""
    from pipy_harness.native.durable.records import task
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import _decode, open_sqlite_storage

    _kill(
        tmp_path,
        "unoffered-call",
        [[["keyed", BAD]], [["keyed", BAD]], [["nothing", GOOD]]],
    )
    path = next((tmp_path / "bucket").glob("*.sqlite"))
    with closing(sqlite3.connect(path)) as db:
        rows = [_decode(r[0]) for r in db.execute("SELECT record FROM tasks")]
    (cut,) = [
        r["id"] for r in rows if r["kind"] == "pi.tool" and r["input"].get("unoffered")
    ]
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:

        def at_the_limit(tx):
            row = tx.task(cut).to_tree()
            assert row["state"]["status"] == "running"
            row["restarts"] = 4
            task(row)
            tx.set_task(row)

        session.commit(at_the_limit)
    finally:
        session.close()
    wire = Script((("keyed", BAD),), ())
    with sdk.open_durable_sync_session(
        path,
        workspace=tmp_path,
        profile=profile(tmp_path, wire),
        tools=_tools(tmp_path),
    ) as reopened:
        result = reopened.resume()
    texts = [
        m.content.value
        for m in (x.decode() for x in result.completed.messages)
        if type(m).__name__ == "AgentToolResultMessage"
    ]
    assert "interrupted 5 times" in texts[2] and "invalid_arguments" in texts[3]
    assert result.inspection.outcome == "completed"
    assert len(wire.calls) == 2


def test_a_run_behind_kept_items_takes_the_new_catalog(tmp_path, workspace):
    """DE44p: a run admitted under ``keyed`` and left for the next owner,
    which opens with no tools: the recovered run fails and keeps a queued
    follow-up (``afterFailedRun: keep``); the next prompt's run, placed
    behind that item, offers the new catalog."""
    import asyncio

    from test_inbox_boundaries import queue
    from test_submission_settlement import Failing

    from pipy_harness import durable_product_api as api

    wire = Failing()
    path = create_session_store(
        bucket_of(workspace),
        "kept",
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools=registry(tmp_path),
        tool_stops=True,
    )

    def opened(tools):
        return api.open_durable_product_session(
            path,
            workspace=workspace,
            profile=profile(tmp_path, wire),
            tools=tools,
            _require_bound_tools=True,
        )

    async def exercise():
        async with await opened(registry(tmp_path)) as product:
            await product.submit("first")
        async with await opened({}) as product:
            product._config.after_failed_run = "keep"
            await queue(product, "followUp", "f1")
            await product.resume()
            await product.submit("next")
            await product.resume()

    asyncio.run(asyncio.wait_for(exercise(), 60))
    # The recovered run asked with its catalog narrowed (``keyed`` is gone);
    # the next run, behind the kept follow-up, with the new one.
    last = wire.bodies[-1]
    assert [m["content"] for m in last["messages"] if m["role"] == "user"][-2:] == [
        "f1",
        "next",
    ]
    assert not last.get("tools")


def test_a_live_compaction_does_not_hold_the_rebind(monkeypatch):
    """DE44p: a compaction offers no tools and a new run may start beside
    it, so only a live run (generation or tool task) defers the rebind."""
    from pipy_harness import durable_product_store as store
    from pipy_harness.native.durable import catalog_rebinding

    rows = [
        {"id": 2, "kind": "pi.generation", "state": {"status": "terminal"}},
        {"id": 3, "kind": "pi.compaction", "state": {"status": "running"}},
    ]
    rebound: list[int] = []
    monkeypatch.setattr(store, "tasks", lambda storage: rows)
    monkeypatch.setattr(
        catalog_rebinding,
        "rebind_catalog",
        lambda header, value, current, newest: rebound.append(newest),
    )
    assert store.rebind_idle({}, None, {}, {}) is True
    assert rebound == [3]
    rows.append({"id": 4, "kind": "pi.tool", "state": {"status": "running"}})
    assert store.rebind_idle({}, None, {}, {}) is False
    assert rebound == [3]


def test_a_summary_starting_kept_items_takes_the_new_catalog(tmp_path, workspace):
    """DE44p: as above, but a manual compaction places the summary and
    starts the kept follow-up's run itself (DE29c): that run offers the
    catalog the session was opened with (``other``), not the store's."""
    import asyncio

    from compaction_task_support import MANUAL, Both
    from test_inbox_boundaries import queue
    from test_submission_settlement import Failing

    from pipy_harness import durable_product_api as api
    from pipy_harness.native.durable.agent_settings import HarnessSettings

    run_wire = Failing(fail_at=(3,))
    wire = Both(run_wire)
    path = create_session_store(
        bucket_of(workspace),
        "summary",
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools=registry(tmp_path),
        tool_stops=True,
    )
    other = {"other": ToolRegistration(Keyed(tmp_path, "other"), "fixture.other", "1")}

    def opened(tools):
        return api.open_durable_product_session(
            path,
            workspace=workspace,
            profile=profile(tmp_path, wire),
            tools=tools,
            settings=HarnessSettings(compaction=MANUAL),
            _require_bound_tools=True,
        )

    async def exercise():
        async with await opened(registry(tmp_path)) as product:
            for turn in ("1", "2", "3"):
                await product.submit(turn + " " + "x" * 2000)
                await product.resume()
            await product.submit("first")
        async with await opened(other) as product:
            product._config.after_failed_run = "keep"
            await queue(product, "followUp", "f1")
            await product.resume()
            await product.compact()
            await product.resume()

    asyncio.run(asyncio.wait_for(exercise(), 60))
    last = run_wire.bodies[-1]
    users = [m["content"] for m in last["messages"] if m["role"] == "user"]
    assert users[-1] == "f1"
    assert [t["function"]["name"] for t in last.get("tools", [])] == ["other"]
