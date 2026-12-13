"""DE44ze: ``before_provider_request`` and ``before_provider_headers`` on the
ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes run both events with the
ordinary meaning:

* ``before_provider_request`` runs once for each provider request, in the
  generation's prepare (the ordinary dispatch ``prepare_provider_request``:
  the hooks in order, the monotonic tool ceiling), and its result is the
  request snapshot the prepare commits. A committed request never runs the
  hooks again (recovery, a retry and a resend after a crash send the saved
  request), and the answer's tools are authorized by it: a withheld tool is
  not offered, a call to it settles ``tool_unavailable``, and a nested call
  (``ctx.execute_tool``, code mode) leaves it out of its eligibility, as the
  ordinary loop does.
* A ``user_prompt`` rewrite applies to the run's accepted message in every
  request of the run (``ActiveInput.transformed_request_messages``), request
  locally: the stored history keeps the original text.
* ``before_provider_headers`` runs per HTTP request through the request's
  header callback, never stored, also on the compaction summary request.

The comparison runs the same extension in the ordinary SDK. The workspace is
``test_ordinary_extension_catalog``'s (a global extension ``greet``, the
stdio MCP server ``srv``) with the extensions below. SQLite evidence comes
from fresh processes SIGKILLed after the prepared request committed and
inside its HTTP request.
"""

from __future__ import annotations

import json
import signal
from pathlib import Path

import pytest
from sqlite_child_support import Child
from test_durable_codemode_tool import needs_runtime
from test_host_agent import greeted, offered
from test_host_agent import workspace as host_workspace
from test_ordinary_extension_catalog import (
    ENV,
    SUPPORT,
    _auto_codemode,
    profile,
    run,
    session_files,
    stores,
    use_wire,
)
from test_ordinary_extension_hooks import requests, user_texts
from tool_support import CountedWire

from pipy_harness import sdk

REQ = r"""
import json
from pathlib import Path
from pipy_harness.extensions import ProviderRequestTransform
ROOT = Path(__ROOT__)
LOG = ROOT / "req.log"
def on_request(event, ctx):
    users = [m.content.value for m in event.messages
             if type(m).__name__ == "AgentUserMessage"]
    with LOG.open("a") as out:
        out.write(json.dumps([event.user_prompt, list(event.available_tools),
                              users]) + "\n")
    hold = ROOT / "withhold"
    withheld = hold.read_text().split() if hold.exists() else None
    return ProviderRequestTransform(
        system_prompt=event.system_prompt + "\nHooked.",
        user_prompt="Hooked: " + event.user_prompt,
        available_tools=None if withheld is None else tuple(
            t for t in event.available_tools if t not in withheld),
    )
def activate(api):
    api.on("before_provider_request", on_request)
"""

HDR = r"""
from pathlib import Path
ROOT = Path(__ROOT__)
LOG = ROOT / "hdr.log"
def on_headers(event, ctx):
    with LOG.open("a") as out:
        out.write(",".join(sorted(k.lower() for k in event.headers)) + "\n")
    event.headers["X-Hooked"] = str(len(LOG.read_text().splitlines()))
def activate(api):
    api.on("before_provider_headers", on_headers)
"""

RELAY = r"""
import json
from pipy_harness.extensions import ExtensionTool, ToolResult
def relay(ctx, arguments):
    reached = ctx.execute_tool("greet", {"x": 3})
    return ToolResult(json.dumps([reached.result.content, reached.is_error,
                                  sorted(t.name for t in ctx.tools)]))
def activate(api):
    api.register_tool(ExtensionTool(name="relay", description="Relay",
        input_schema={"type": "object"}, handler=relay,
        reaches_tools=lambda arguments: "all"))
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_catalog``'s workspace."""
    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    return tmp_path


def _extension(root: Path, name: str, source: str) -> None:
    (root / "PIPY_CONFIG_HOME" / "extensions" / f"{name}.py").write_text(
        source.replace("__ROOT__", repr(str(root))), encoding="utf-8"
    )


def seen(root: Path) -> list[list]:
    """What each ``before_provider_request`` call was shown: the user
    prompt, the tools and the user messages."""
    path = root / "req.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def header_runs(root: Path) -> int:
    path = root / "hdr.log"
    return len(path.read_text().splitlines()) if path.exists() else 0


def system(body: dict) -> str:
    return "".join(
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] in ("system", "developer")
    )


def tool_texts(body: dict) -> list[str]:
    return [
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] == "tool"
    ]


def names(body: dict) -> list[str]:
    return [t["function"]["name"] for t in body.get("tools", [])]


# -- print and JSON: Memory, SQLite and the reopened store ---------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_hooks_shape_every_request_of_the_run(root, monkeypatch, flags):
    _extension(root, "req", REQ)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=("greet",))
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    first, second = requests(root)
    # Once per provider request; each is shown the run's input as the
    # ordinary loop shows it (the user prompt and the stored message).
    assert [row[0] for row in seen(root)] == ["hello", "hello"]
    assert [row[2] for row in seen(root)] == [["hello"], ["hello"]]
    assert "greet" in seen(root)[0][1]
    for body in (first, second):
        assert system(body).endswith("\nHooked.")
        assert not system(body).endswith("\nHooked.\nHooked.")
        # The rewrite applies to the accepted message in every request.
        assert user_texts(body) == ["Hooked: hello"]
    assert greeted(root) == [{"x": 1}]
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)
    # Reopened: the next run's requests rewrite its own input; the earlier
    # run's message is history and keeps its stored text.
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "more")
    assert code == 0, streams.stderr
    third = requests(root)[2]
    assert user_texts(third) == ["hello", "Hooked: more"]
    assert system(third).endswith("\nHooked.")
    assert [row[0] for row in seen(root)][2] == "more"
    assert seen(root)[2][2] == ["hello", "more"]
    assert stores(root) == [store]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_a_withheld_tool_is_not_offered_and_its_call_is_unavailable(
    root, monkeypatch, flags
):
    _extension(root, "req", REQ)
    (root / "withhold").write_text("greet")
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=("greet",))
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "hello")
    assert code == 0, streams.stderr
    first, second = offered(root)
    assert "greet" not in first and "greet" not in second
    assert "read" in first
    # The model called it anyway: the saved request did not offer it.
    assert greeted(root) == []
    (result,) = tool_texts(requests(root)[1])
    assert "greet" in result and "unavailable" in result.lower()


# -- the ordinary SDK as the reference ---------------------------------------------


def _compare(root, monkeypatch, calls, *, relay: bool = False):
    from test_ordinary_reach import compare_with_the_ordinary_sdk

    _extension(root, "req", REQ)
    if relay:
        _extension(root, "relay", RELAY)
    return compare_with_the_ordinary_sdk(root, monkeypatch, calls)


def _user_contents(request) -> list[str]:
    from pipy_harness.native.agent.messages import AgentUserMessage

    return [
        m.content.value for m in request.messages if isinstance(m, AgentUserMessage)
    ]


@pytest.mark.parametrize("withheld", [False, True], ids=["all", "withheld"])
def test_the_requests_equal_the_ordinary_sdks(root, monkeypatch, withheld):
    from test_ordinary_reach import tool_results

    if withheld:
        (root / "withhold").write_text("greet")
    expected, actual = _compare(root, monkeypatch, (("greet", {"x": 1}),))
    assert len(expected) == len(actual) == 2
    for want, got in zip(expected, actual, strict=True):
        assert got.system_prompt == want.system_prompt
        assert got.system_prompt.endswith("\nHooked.")
        assert got.system_messages == want.system_messages == ()
        assert _user_contents(got) == _user_contents(want) == ["Hooked: compare me"]
        assert [t.name for t in got.available_tools] == [
            t.name for t in want.available_tools
        ]
        assert ("greet" in [t.name for t in got.available_tools]) is not withheld
    if withheld:
        # The unoffered call's result text is the durable ``tool_unavailable``
        # one (DE25, docs/durable-generation.md); both are errors.
        ((got, got_error),) = tool_results(actual[1])
        ((want, want_error),) = tool_results(expected[1])
        assert got_error is want_error is True
        assert "tool_unavailable" in got and want == "Tool greet not found"
        assert greeted(root) == []
    else:
        assert tool_results(actual[1]) == tool_results(expected[1])
    # Each session's hooks were shown the same requests.
    rows = seen(root)
    assert rows[:2] == rows[2:]


@pytest.mark.parametrize("withheld", [False, True], ids=["all", "withheld"])
def test_a_nested_call_leaves_a_withheld_tool_out(root, monkeypatch, withheld):
    """``ctx.execute_tool`` of a reaching tool: the ordinary loop's callable
    snapshot minus the request's withheld tools (``agent/loop.py``)."""
    from test_ordinary_reach import tool_results

    if withheld:
        (root / "withhold").write_text("greet")
    expected, actual = _compare(root, monkeypatch, (("relay", {}),), relay=True)
    (want,) = tool_results(expected[1])
    (got,) = tool_results(actual[1])
    content, is_error, listed = json.loads(got[0])
    assert ("greet" in listed) is not withheld
    assert is_error is withheld
    assert listed == json.loads(want[0])[2]
    assert is_error == json.loads(want[0])[1]
    if withheld:
        # Neither session ran it.
        assert greeted(root) == []
    else:
        assert greeted(root) == [{"x": 3}, {"x": 3}]


@needs_runtime
def test_code_mode_leaves_a_withheld_tool_out(tmp_path, monkeypatch):
    """Durable code mode's nested calls (``codemode_journal``): a script's
    call to a withheld tool is unavailable, its listing leaves it out and
    nothing runs."""
    from test_durable_codemode_host import headless, isolate, script_output

    isolate(tmp_path, monkeypatch, auto_codemode=False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv(ENV, "1")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    _extension(tmp_path, "req", REQ)
    (tmp_path / "withhold").write_text("greet")
    script = (
        "try:\n"
        "    r = tools.greet({'x': 5})\n"
        "except Exception as error:\n"
        "    r = 'failed: ' + str(error)\n"
        "text({'r': r, 'all': [t['name'] for t in ALL_TOOLS]})\n"
    )
    headless(tmp_path, monkeypatch, script)
    code, streams = run(
        monkeypatch,
        tmp_path,
        "--mode",
        "json",
        "--no-mcp",
        "--no-session",
        "--tools",
        "greet,read,codemode",
        "go",
    )
    assert code == 0, streams.stderr
    first = offered(tmp_path)[0]
    assert "codemode" in first and "greet" not in first
    out = script_output(tmp_path)
    assert "greet" not in out["all"] and "read" in out["all"]
    assert "greet" in str(out["r"])
    assert greeted(tmp_path) == []


# -- headers ------------------------------------------------------------------------


def _headers(call) -> dict[str, str]:
    return {k.lower(): v for k, v in call[1]["headers"].items()}


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_header_hooks_run_per_http_request_and_are_never_stored(
    root, monkeypatch, flags
):
    _extension(root, "hdr", HDR)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=("greet",))
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert [_headers(call)["x-hooked"] for call in wire.calls] == ["1", "2"]
    assert header_runs(root) == 2
    # The hooks see the request's assembled headers.
    assert "authorization" in (root / "hdr.log").read_text().splitlines()[0]
    if flags:
        return
    (store,) = stores(root)
    assert b"X-Hooked" not in store.read_bytes()
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "more")
    assert code == 0, streams.stderr
    # One request: the continued history already holds a tool result.
    assert [_headers(call)["x-hooked"] for call in wire.calls[2:]] == ["3"]


@pytest.mark.parametrize("flags", [(), ("--no-tools",)], ids=["tools", "no-tools"])
def test_the_compaction_summary_request_runs_the_header_hooks(root, monkeypatch, flags):
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends

    _extension(root, "hdr", HDR)
    rpc, wire = _rpc(root, monkeypatch, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "one"})["success"]
        rpc.until(ends(1))
        big = "two " + "x" * 120_000
        assert ask(rpc, {"id": "q", "type": "prompt", "message": big})["success"]
        rpc.until(ends(1))
        compacted = ask(rpc, {"id": "k", "type": "compact"})
        assert compacted["success"], compacted
    finally:
        assert rpc.close() == 0
    # Two runs and the summary request, each with its own header run.
    assert len(wire.calls) == 3
    assert [_headers(call)["x-hooked"] for call in wire.calls] == ["1", "2", "3"]
    summary = wire.calls[2][1]["body"]
    assert "summar" in json.dumps(summary).lower()


# -- review round 1 ------------------------------------------------------------------


PORT = r"""
import json
from datetime import datetime, timezone
from pathlib import Path
from pipy_harness.extensions import ExtensionProvider
from pipy_harness.models import HarnessStatus
from pipy_harness.native.models import ProviderResult, ProviderToolCall
ROOT = Path(__ROOT__)
class Port:
    supports_tool_calls = True
    def __init__(self, ctx):
        self.name, self.model_id = ctx.provider_name, ctx.model_id
    def complete(self, request, **kwargs):
        answered = type(request.messages[-1]).__name__ == "AgentToolResultMessage"
        with (ROOT / "prompts.log").open("a") as out:
            out.write(json.dumps(request.user_prompt) + "\n")
        now = datetime(2026, 12, 13, tzinfo=timezone.utc)
        calls = () if answered else (ProviderToolCall("c1", "greet", '{"x": 1}'),)
        return ProviderResult(status=HarnessStatus.SUCCEEDED,
            provider_name=self.name, model_id=self.model_id, started_at=now,
            ended_at=now, final_text="done" if answered else None,
            tool_calls=calls)
def activate(api):
    api.register_provider(ExtensionProvider(name="ext", default_model="m",
        models=("m",), factory=lambda ctx: Port(ctx)))
"""


def test_a_provider_receives_the_rewritten_user_prompt_in_every_request(
    root, monkeypatch
):
    """The saved request is the one the ordinary loop sends, its
    ``user_prompt`` included: an extension provider reading it gets the
    rewrite in both requests of the round, never a rewrite of a rewrite."""
    _extension(root, "req", REQ)
    _extension(root, "port", PORT)
    argv = ("-p", "--native-provider", "ext", "--native-model", "m", "--no-mcp")
    log = root / "prompts.log"
    code, streams = run(monkeypatch, root, *argv, "--no-session", "hello")
    assert code == 0, streams.stderr
    ordinary = [json.loads(line) for line in log.read_text().splitlines()]
    log.unlink()
    monkeypatch.setenv(ENV, "1")
    code, streams = run(monkeypatch, root, *argv, "hello")
    assert code == 0, streams.stderr
    durable = [json.loads(line) for line in log.read_text().splitlines()]
    assert durable == ordinary == ["Hooked: hello", "Hooked: hello"]
    assert greeted(root) == [{"x": 1}, {"x": 1}]


def test_a_malformed_unselected_compaction_hook_reads_nothing():
    """The summary request's pre-check filters the phase's registry
    snapshot only: an extension the agent does not select, whose
    ``pi.compaction`` handlers are no mapping, a mapping that raises on
    lookup or of a type whose metaclass raises on comparison, neither
    faults it nor makes it resolve the agent."""
    import asyncio
    from collections.abc import Mapping
    from types import SimpleNamespace

    from pipy_harness.native.durable.generation_request import compaction_headers
    from pipy_harness.native.durable.registry import Extension, Hook

    class Raising(Mapping):
        def __getitem__(self, key):
            raise AssertionError("looked up")

        def __contains__(self, key):
            raise AssertionError("looked up")

        def __iter__(self):
            raise AssertionError("iterated")

        def __len__(self):
            return 1

    armed = []

    class Meta(type):
        def __eq__(cls, other):
            # Only after registration (``Hook`` checks the type itself).
            if armed:
                raise AssertionError("compared")
            return type.__eq__(cls, other)

        __hash__ = type.__hash__

    class Odd(metaclass=Meta):
        pass

    disabled = (
        Extension("off", hooks=(Hook("pi.compaction", None),)),
        Extension("odd", hooks=(Hook("pi.compaction", Raising()),)),
        Extension("meta", hooks=(Hook("pi.compaction", Odd()),)),
    )
    registry = SimpleNamespace(
        snapshot=lambda: SimpleNamespace(installed=lambda: disabled)
    )
    source = SimpleNamespace(
        registry=registry,
        settings=lambda: (_ for _ in ()).throw(AssertionError("settings read")),
    )
    armed.append(True)
    runtime = SimpleNamespace(
        _scheduler=SimpleNamespace(_agent=source),
        _invocation=SimpleNamespace(snapshot=None),
    )
    assert asyncio.run(compaction_headers(runtime, None)) is None


# -- refusals ----------------------------------------------------------------------


def test_both_events_bind_on_print(root, monkeypatch):
    """Neither event refuses ``extension_hooks`` any longer."""
    _extension(root, "req", REQ)
    _extension(root, "hdr", HDR)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert "extension_hooks" not in streams.stderr
    assert len(wire.calls) == 1 and header_runs(root) == 1
    assert system(requests(root)[0]).endswith("\nHooked.")


def test_without_an_agent_the_events_still_refuse_by_name():
    """The kept refusal: a host that binds no agent (no ordinary route
    today: the built-in prompt sections bind one) cannot run the hooks."""
    from types import SimpleNamespace

    from pipy_harness.ordinary_catalog import _refuse_hooks

    runtime = SimpleNamespace(
        before_provider_request_hooks=[object()],
        before_provider_headers_hooks=[object()],
        before_agent_start_hooks=[],
        lifecycle_hooks={},
    )
    host = SimpleNamespace(
        _runtime=runtime, agent=None, lists_servers=False, _manager=None
    )
    with pytest.raises(Exception, match="extension_hooks") as caught:
        _refuse_hooks(host, "")
    assert "before_provider_headers, before_provider_request" in str(caught.value)
    _refuse_hooks(SimpleNamespace(**{**vars(host), "agent": object()}), "")


# -- SIGKILL after the prepared request committed and inside its send ----------------


PRINT_PROGRAM = r"""
import os,sqlite3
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
class Wire(CountedWire):
    def post_json(self,url,**kwargs):
        if cut=='sending':
            # Recorded as sent, killed before any answer is committed.
            with sqlite3.connect(root/'effects.sqlite') as db:
                db.execute('INSERT INTO providers VALUES (?)',(json.dumps(kwargs['body'],sort_keys=True),))
            barrier(cut)
        return super().post_json(url,**kwargs)
wire=Wire(root,())
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    if cut!='prepared':return
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    # The prepared request (the hooks' result) committed; nothing sent.
    if any(r['kind']=='pi.generation' and r['state'].get('checkpoint',{}).get('phase')=='request' for r in rows): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-mcp','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("cut", ["prepared", "sending"])
def test_a_kill_never_runs_a_committed_requests_hooks_again(root, monkeypatch, cut):
    _extension(root, "req", REQ)
    with Child(PRINT_PROGRAM, str(root), SUPPORT, cut, home=root) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == (1 if cut == "sending" else 0)
    assert len(seen(root)) == 1
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "after")
    assert code == 0, streams.stderr
    bodies = [call[1]["body"] for call in wire.calls]
    # The recovered run sends the saved request; its hooks did not run
    # again. The new prompt's run is shown its own request once.
    recovered = bodies[0]
    assert user_texts(recovered) == ["Hooked: input"]
    assert system(recovered).endswith("\nHooked.")
    if cut == "sending":
        assert recovered == requests(root)[0]
    assert [row[0] for row in seen(root)] == ["input", "after"]
    assert user_texts(bodies[-1])[-1] == "Hooked: after"
    # Reopened twice more by independent owners: nothing runs again.
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert len(seen(root)) == 2 and len(wire.calls) == len(bodies)
    assert stores(root) == [store]


# -- the SDK --------------------------------------------------------------------------


def test_the_sdk_runs_both_events(root, monkeypatch):
    _extension(root, "req", REQ)
    _extension(root, "hdr", HDR)
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        session.submit("first")
        session.submit("second")
    bodies = [call[1]["body"] for call in wire.calls]
    assert [user_texts(body)[-1] for body in bodies] == [
        "Hooked: first",
        "Hooked: second",
    ]
    assert user_texts(bodies[1]) == ["first", "Hooked: second"]
    assert [_headers(call)["x-hooked"] for call in wire.calls] == ["1", "2"]
