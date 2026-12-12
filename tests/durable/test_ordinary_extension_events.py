"""DE44z: the other extension hook events on the ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes run, beside DE44v's
``tool_call``, ``tool_result`` and ``input`` hooks, the lifecycle observers
(``session_start``, ``session_shutdown``, ``agent_start``, ``turn_start``,
``turn_end``, ``agent_end``, ``agent_settled``), the provider hooks
(``before_provider_request``, ``before_provider_headers``) and the session
gates (``session_before_switch``, ``session_before_fork``,
``session_before_compact``); ``user_bash`` and ``session_before_tree`` bind
with nothing to run. ``before_agent_start`` and ``mcp_servers_change``
still refuse ``extension_hooks`` by name before any file
(``test_ordinary_extension_hooks.py``). The workspace is
``test_ordinary_extension_hooks``'s with one more global extension,
``events``, that logs every event it sees. SQLite evidence comes from a
fresh process SIGKILLed inside the recovered provider request: the
provider hooks run again on the recovered request (never stored), the
tools ran once.
"""

from __future__ import annotations

import json
import signal
from pathlib import Path

import pytest
from sqlite_child_support import Child
from test_host_agent import greeted, server_calls
from test_ordinary_extension_catalog import (
    ENV,
    SUPPORT,
    profile,
    run,
    session_files,
    stores,
)
from test_ordinary_extension_hooks import requests
from tool_support import CountedWire

from pipy_harness import headless_durable

EVENTS = r"""
import json
from pathlib import Path
from pipy_harness.extensions import ProviderRequestTransform, SessionDecision
ROOT = Path(__ROOT__)
LOG = ROOT / "events.log"
def log(*entry):
    with LOG.open("a") as out:
        out.write(json.dumps(entry) + "\n")
def observer(name):
    def run(event, ctx):
        log(name, event.reason, event.previous_session_file is not None,
            event.target_session_file is not None, ctx.has_ui)
    return run
def on_request(event, ctx):
    log("before_provider_request", event.user_prompt, sorted(event.available_tools))
    drop = {"ls", "greet"} if (ROOT / "withhold-greet").exists() else {"ls"}
    return ProviderRequestTransform(
        system_prompt=event.system_prompt + "\nHOOKED",
        user_prompt=event.user_prompt + " [hooked]",
        available_tools=tuple(t for t in event.available_tools if t not in drop),
    )
def on_headers(event, ctx):
    event.headers["x-hooked"] = "yes"
def gate(name):
    def run(event, ctx):
        log(name, event.operation, event.target, event.trigger)
        if (ROOT / ("deny-" + name)).exists():
            return SessionDecision(allow=False, reason="not now")
    return run
def activate(api):
    for name in ("session_start", "session_shutdown", "agent_start", "agent_end",
                 "agent_settled", "turn_start", "turn_end"):
        api.on(name, observer(name))
    api.on("before_provider_request", on_request)
    api.on("before_provider_headers", on_headers)
    for name in ("session_before_fork", "session_before_switch",
                 "session_before_compact", "session_before_tree"):
        api.on(name, gate(name))
    api.on("user_bash", lambda event, ctx: log("user_bash"))
"""

LIFECYCLE = {
    "session_start",
    "session_shutdown",
    "agent_start",
    "agent_end",
    "agent_settled",
    "turn_start",
    "turn_end",
}


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_hooks``'s workspace."""
    from test_host_agent import workspace as host_workspace
    from test_ordinary_extension_catalog import _auto_codemode

    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    return tmp_path


def _events(root: Path) -> None:
    (root / "PIPY_CONFIG_HOME" / "extensions" / "events.py").write_text(
        EVENTS.replace("__ROOT__", repr(str(root))), encoding="utf-8"
    )


def logged(root: Path, *kinds: str) -> list[list]:
    path = root / "events.log"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return [row for row in rows if not kinds or row[0] in kinds]


def lifecycle(root: Path) -> list[str]:
    return [row[0] for row in logged(root, *LIFECYCLE)]


def system_text(body: dict) -> str:
    return "\n".join(
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] in ("system", "developer")
    )


def user_texts(body: dict) -> list[str]:
    return [
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] == "user"
    ]


def tool_names(body: dict) -> list[str]:
    return sorted(t["function"]["name"] for t in body.get("tools", []))


class HeaderWire(CountedWire):
    """Records the headers of every provider call."""

    def __init__(self, root, names=()):
        super().__init__(root, names)
        self.headers: list[dict] = []

    def post_json(self, url, **kwargs):
        self.headers.append(dict(kwargs["headers"]))
        return super().post_json(url, **kwargs)


def use_headers(root, monkeypatch, calls=("greet", "mcp__srv__echo")) -> HeaderWire:
    wire = HeaderWire(root, calls)
    monkeypatch.setattr(
        headless_durable, "headless_profile", lambda *_a, **_k: profile(root, wire)
    )
    return wire


# -- print and JSON: Memory, SQLite and the reopened store -------------------------


ONE_RUN = [
    "session_start",
    "agent_start",
    "turn_start",
    "turn_end",
    "turn_start",
    "turn_end",
    "agent_end",
    "agent_settled",
    "session_shutdown",
]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]], ids=["print", "json"])
def test_lifecycle_and_provider_hooks_run(root, monkeypatch, flags, mode):
    _events(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_headers(root, monkeypatch)
    code, streams = run(monkeypatch, root, *mode, *flags, "hello")
    assert code == 0, streams.stderr
    # The ordinary order of one run with a tool round: the observers see
    # each event once, startup and quit bracket the lifetime.
    assert lifecycle(root) == ONE_RUN
    starts = logged(root, "session_start", "session_shutdown")
    assert [row[1] for row in starts] == ["startup", "quit"]
    assert {row[4] for row in logged(root, *LIFECYCLE)} == {False}
    # Each request was transformed for its attempt: the system prompt
    # carries the hooks' text once, ``ls`` is withheld, the header is set.
    bodies = requests(root)
    assert len(bodies) == 2
    for body in bodies:
        assert system_text(body).count("HOOKED") == 1
        assert "ls" not in tool_names(body) and "greet" in tool_names(body)
        # The rewritten input is the run's user message, for the attempt.
        assert user_texts(body)[-1].count("hello [hooked]") == 1
    assert [h.get("x-hooked") for h in wire.headers] == ["yes", "yes"]
    shown = logged(root, "before_provider_request")
    assert [row[1] for row in shown] == ["hello", "hello"]
    assert "ls" in shown[0][2]
    # The tools ran once each.
    assert greeted(root) == [{"x": 1}] and len(server_calls(root)) == 1
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)
    # Reopened: the store kept the untransformed request (the hooks run
    # again on the next one, not twice), and restored history fires no
    # observer.
    (root / "events.log").unlink()
    wire.tool_calls = ()
    code, streams = run(monkeypatch, root, *mode, "-c", "--no-mcp", "again")
    assert code == 0, streams.stderr
    assert lifecycle(root) == [
        "session_start",
        "agent_start",
        "turn_start",
        "turn_end",
        "agent_end",
        "agent_settled",
        "session_shutdown",
    ]
    last = requests(root)[-1]
    assert system_text(last).count("HOOKED") == 1
    # Only this run's input is rewritten; the stored one was not.
    assert [t.count("[hooked]") for t in user_texts(last)] == [0, 1]
    assert stores(root) == [store]


def test_a_call_to_a_withheld_tool_is_refused(root, monkeypatch):
    """A tool ``before_provider_request`` narrowed away is unauthorized for
    the calls the answer issues, as in the ordinary loop."""
    _events(root)
    (root / "withhold-greet").write_text("")
    monkeypatch.setenv(ENV, "1")
    use_headers(root, monkeypatch, calls=("greet",))
    code, streams = run(monkeypatch, root, "-p", "--no-session", "hello")
    assert code == 0, streams.stderr
    first, second = requests(root)
    assert "greet" not in tool_names(first)
    (result,) = [m["content"] for m in second["messages"] if m["role"] == "tool"]
    assert "Tool greet is not available" in json.dumps(result)
    assert greeted(root) == []


def test_provider_hooks_bind_an_agent_without_tools(root, monkeypatch):
    _events(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_headers(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-tools", "hello")
    assert code == 0, streams.stderr
    (body,) = requests(root)
    assert system_text(body).count("HOOKED") == 1
    assert body.get("tools", []) == []
    assert wire.headers[0]["x-hooked"] == "yes"


def test_a_handled_prompt_still_starts_and_shuts_down(root, monkeypatch):
    """``session_start`` runs before the prompt's command and ``input``
    hooks, as the ordinary lifetime opens first."""
    from test_ordinary_extension_hooks import _watch, watched

    _watch(root)
    _events(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_headers(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "/hello there")
    assert code == 0, streams.stderr
    assert lifecycle(root) == ["session_start", "session_shutdown"]
    assert watched(root, "command") == [["command", "there"]]
    assert wire.calls == []


# -- the SDK ----------------------------------------------------------------------


def test_the_sdk_runs_the_observers_and_provider_hooks(root, monkeypatch):
    from pipy_harness import sdk

    _events(root)
    monkeypatch.setenv(ENV, "1")
    wire = HeaderWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        session.submit("first")
        assert lifecycle(root) == [
            "session_start",
            "agent_start",
            "turn_start",
            "turn_end",
            "agent_end",
            "agent_settled",
        ]
    assert lifecycle(root)[-1] == "session_shutdown"
    assert system_text(requests(root)[0]).count("HOOKED") == 1
    assert wire.headers[0]["x-hooked"] == "yes"


# -- RPC --------------------------------------------------------------------------


def _rpc(root, monkeypatch, *flags):
    from test_ordinary_rpc import Ordinary
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness import durable_cli

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    wire = HeaderWire(root, ())
    use_rpc_wire(wire, root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    return Ordinary(root, *argv, "--no-mcp", *flags), wire


def test_the_ordinary_rpc_runs_observers_gates_and_compaction(root, monkeypatch):
    from test_ordinary_rpc import ask, ends

    _events(root)
    rpc, wire = _rpc(root, monkeypatch)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "one"})["success"]
        rpc.until(ends(1))
        # A last input large enough that a compaction has a cut before it.
        big = "two " + "x" * 120_000
        assert ask(rpc, {"id": "q", "type": "prompt", "message": big})["success"]
        rpc.until(ends(1))
        # A refused fork and clone publish no child.
        (root / "deny-session_before_fork").write_text("")
        before = stores(root)
        refused = ask(rpc, {"id": "c", "type": "clone"})
        assert not refused["success"]
        assert "extension_refusal" in refused["error"]
        assert stores(root) == before
        # A declined compaction compacts nothing.
        (root / "deny-session_before_compact").write_text("")
        declined = ask(rpc, {"id": "k", "type": "compact"})
        # Pi durable's decline: completed, nothing compacted, no summary
        # request; the notice is the ordinary one.
        assert declined["success"] and declined["data"] == {}, declined
        assert len(wire.calls) == 2
        assert "compact blocked by extension: not now" in rpc.errors.read_text()
        (root / "deny-session_before_fork").unlink()
        cloned = ask(rpc, {"id": "c2", "type": "clone"})
        assert cloned["success"], cloned
        assert len(stores(root)) == len(before) + 1
    finally:
        assert rpc.close() == 0
    observed = lifecycle(root)
    assert observed[0] == "session_start"
    run = ["agent_start", "turn_start", "turn_end", "agent_end", "agent_settled"]
    assert observed[1:11] == run + run
    # The clone: shutdown naming the session that follows, start naming the
    # one before, then the lifetime's quit.
    transition = logged(root, "session_start", "session_shutdown")[1:]
    assert [(r[0], r[1], r[2], r[3]) for r in transition] == [
        ("session_shutdown", "fork", False, True),
        ("session_start", "fork", True, False),
        ("session_shutdown", "quit", False, False),
    ]
    gates = logged(root, "session_before_fork", "session_before_compact")
    assert [(g[0], g[1], g[3]) for g in gates] == [
        ("session_before_fork", "fork", None),
        ("session_before_compact", "compact", "manual"),
        ("session_before_fork", "fork", None),
    ]
    assert [h.get("x-hooked") for h in wire.headers] == ["yes", "yes"]


# -- SIGKILL inside a transformed request -------------------------------------------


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
from tool_support import CountedWire,counts
from pipy_harness import cli,headless_durable,sdk
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
class Killed(CountedWire):
    def post_json(self,url,**kwargs):
        if any(m['role']=='tool' for m in kwargs['body']['messages']):
            # The second request: hooked, the tools ran, nothing answered.
            say('request',counts=counts(root),hooked=kwargs['headers'].get('x-hooked'))
            assert command()=='release'
        return super().post_json(url,**kwargs)
wire=Killed(root,('greet',))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-mcp','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_inside_a_hooked_request_runs_the_hooks_again(root, monkeypatch):
    _events(root)
    with Child(PRINT_PROGRAM, str(root), SUPPORT, home=root) as child:
        before = child.expect("request")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["hooked"] == "yes"
    assert greeted(root) == [{"x": 1}]
    # The killed request was never answered (nor recorded by the wire).
    (first,) = requests(root)
    assert system_text(first).count("HOOKED") == 1
    # The killed writer told no one it shut down.
    assert "session_shutdown" not in lifecycle(root)
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_headers(root, monkeypatch, calls=())
    (root / "events.log").unlink()
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "after")
    assert code == 0, streams.stderr
    # The recovered request was transformed again (never stored, so once),
    # and the tool did not run again.
    recovered = requests(root)[1:]
    assert recovered and all(system_text(b).count("HOOKED") == 1 for b in recovered)
    assert all(h.get("x-hooked") == "yes" for h in wire.headers)
    assert greeted(root) == [{"x": 1}]
    assert stores(root) == [store]
    observed = lifecycle(root)
    assert observed[0] == "session_start" and observed[-1] == "session_shutdown"
    assert observed.count("agent_settled") == observed.count("agent_end")
    # Reopened twice more by independent owners: no hook runs.
    from pipy_harness import sdk

    count = len(logged(root))
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert len(logged(root)) == count


# -- the terminal (line mode drives the editor's session) ---------------------------


def test_the_terminal_runs_observers_and_session_gates(root, monkeypatch):
    import io

    from pipy_harness import cli, durable_tui

    _events(root)
    (root / "deny-session_before_fork").write_text("")
    monkeypatch.setenv(ENV, "1")
    wire = use_headers(root, monkeypatch, calls=())

    def editor(*_args, **_kwargs):
        raise AssertionError("the terminal editor was driven")

    monkeypatch.setattr(durable_tui, "run_terminal", editor)
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", io.StringIO("hello\n/clone\n/new\nagain\n"))
    code = cli.main(
        ["--input-runtime", "plain", "--no-mcp", "--cwd", str(root / "work")]
    )
    assert code == 0, err.getvalue()
    assert "fork blocked by extension: not now" in err.getvalue()
    run = ["agent_start", "turn_start", "turn_end", "agent_end", "agent_settled"]
    assert lifecycle(root) == [
        "session_start",
        *run,
        "session_shutdown",
        "session_start",
        *run,
        "session_shutdown",
    ]
    sessions = logged(root, "session_start", "session_shutdown")
    assert [(r[1], r[2], r[3]) for r in sessions] == [
        ("startup", False, False),
        ("new", False, True),
        ("new", True, False),
        ("quit", False, False),
    ]
    gates = logged(root, "session_before_fork", "session_before_switch")
    # A clone forks at the leaf, which the gate is named (as the ordinary
    # ``before_fork(selected)``).
    assert gates[0][0] == "session_before_fork" and gates[0][2].isdecimal()
    assert gates[1][0] == "session_before_switch" and gates[1][2] == "new"
    # The refused clone wrote no child: the first store and the new one.
    assert len(stores(root)) == 2
    assert [h.get("x-hooked") for h in wire.headers] == ["yes", "yes"]


def test_a_session_change_shows_its_hook_notices_after_the_redraw(
    tmp_path, monkeypatch
):
    """The replacement's ``session_start`` hooks run inside the change; what
    they notify is shown after the redraw that clears the transcript."""
    from types import SimpleNamespace

    from test_tui_forks import _Feed, _Product, terminal_session

    from pipy_harness import ordinary_session_transition
    from pipy_harness.durable_sync_api import _LoopOwner

    source, replacement = _Product(), _Product()
    worker = _LoopOwner(name="test-durable-events-notice")
    try:
        session, terminal = terminal_session(tmp_path, worker, source, _Feed())
        session._workspace = tmp_path
        session._outer_sessions = True

        async def prepared(product, operation, **kwargs):
            session.notice("hello from session_start")
            return replacement, SimpleNamespace(
                refusal=None,
                active=SimpleNamespace(session_id="t", session_path=tmp_path / "t"),
            )

        async def released(_source):
            return True

        async def shown():
            terminal.transcript.replace_conversation(())

        monkeypatch.setattr(ordinary_session_transition, "prepare_transition", prepared)
        monkeypatch.setattr(ordinary_session_transition, "release_source", released)
        monkeypatch.setattr(session, "_show_fork", shown)
        session.session_command("/new", "t.sqlite")
        session.notice("later")
    finally:
        worker.stop()
    rows = str(terminal.rows())
    assert "Opened session t" in rows
    assert rows.count("hello from session_start") == 1
    assert "later" in rows and session._held is None
