"""DE44z: the other extension hook events on the ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes run, beside DE44v's
``tool_call``, ``tool_result`` and ``input`` hooks, the lifecycle observers
(``session_start``, ``session_shutdown``, ``agent_start``, ``turn_start``,
``turn_end``, ``agent_end``, ``agent_settled``) and the session gates
(``session_before_switch``, ``session_before_fork``,
``session_before_compact``); ``user_bash`` and ``session_before_tree`` bind
with nothing to run (``before_agent_start`` and ``mcp_servers_change``
bind since DE44zc, ``test_ordinary_agent_start.py``;
``before_provider_request`` and ``before_provider_headers`` since DE44ze,
``test_ordinary_provider_request_hooks.py``). The workspace is
``test_ordinary_extension_hooks``'s with one more global extension,
``events``, that logs every event it sees. SQLite evidence comes from a
fresh process SIGKILLed inside a run's second provider request: the
recovery runs the observers once for the recovered run, the tools ran
once.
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
from pipy_harness.extensions import SessionDecision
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
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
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


def use_wire(root, monkeypatch, calls=("greet", "mcp__srv__echo")) -> CountedWire:
    wire = CountedWire(root, calls)
    monkeypatch.setattr(
        headless_durable, "headless_profile", lambda *_a, **_k: profile(root, wire)
    )
    return wire


RUN = ["agent_start", "turn_start", "turn_end", "agent_end", "agent_settled"]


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
def test_the_lifecycle_observers_run(root, monkeypatch, flags, mode):
    _events(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch)
    code, streams = run(monkeypatch, root, *mode, *flags, "hello")
    assert code == 0, streams.stderr
    # The ordinary order of one run with a tool round: the observers see
    # each event once, startup and quit bracket the lifetime.
    assert lifecycle(root) == ONE_RUN
    starts = logged(root, "session_start", "session_shutdown")
    assert [row[1] for row in starts] == ["startup", "quit"]
    assert {row[4] for row in logged(root, *LIFECYCLE)} == {False}
    assert len(requests(root)) == 2
    # The tools ran once each.
    assert greeted(root) == [{"x": 1}] and len(server_calls(root)) == 1
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)
    # Reopened: restored history fires no observer.
    (root / "events.log").unlink()
    wire.tool_calls = ()
    code, streams = run(monkeypatch, root, *mode, "-c", "--no-mcp", "again")
    assert code == 0, streams.stderr
    assert lifecycle(root) == ["session_start", *RUN, "session_shutdown"]
    assert stores(root) == [store]


def test_a_handled_prompt_still_starts_and_shuts_down(root, monkeypatch):
    """``session_start`` runs before the prompt's command and ``input``
    hooks, as the ordinary lifetime opens first."""
    from test_ordinary_extension_hooks import _watch, watched

    _watch(root)
    _events(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-session", "/hello there")
    assert code == 0, streams.stderr
    assert lifecycle(root) == ["session_start", "session_shutdown"]
    assert watched(root, "command") == [["command", "there"]]
    assert wire.calls == []


# -- the SDK ----------------------------------------------------------------------


def test_the_sdk_runs_the_observers(root, monkeypatch):
    from pipy_harness import sdk

    _events(root)
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        session.submit("first")
        assert lifecycle(root) == ["session_start", *RUN]
    assert lifecycle(root)[-1] == "session_shutdown"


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
    wire = CountedWire(root, ())
    use_rpc_wire(wire, root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    return Ordinary(root, *argv, "--no-mcp", *flags), wire


@pytest.mark.parametrize("flags", [(), ("--no-tools",)], ids=["tools", "no-tools"])
def test_the_ordinary_rpc_runs_observers_gates_and_compaction(root, monkeypatch, flags):
    """Under ``--no-tools`` the compaction gate binds an agent, so it runs."""
    from test_ordinary_rpc import ask, ends

    _events(root)
    rpc, wire = _rpc(root, monkeypatch, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "one"})["success"]
        rpc.until(ends(1))
        # A last input large enough that a compaction has a cut before it.
        big = "two " + "x" * 120_000
        assert ask(rpc, {"id": "q", "type": "prompt", "message": big})["success"]
        rpc.until(ends(1))
        # A refused clone publishes no child.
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
    assert observed[1:11] == RUN + RUN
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


# -- SIGKILL inside a run -----------------------------------------------------------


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
            # The second request: the tools ran, nothing answered.
            say('request',counts=counts(root))
            assert command()=='release'
        return super().post_json(url,**kwargs)
wire=Killed(root,('greet',))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-mcp','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_mid_run_recovers_without_running_the_tool_again(root, monkeypatch):
    _events(root)
    with Child(PRINT_PROGRAM, str(root), SUPPORT, home=root) as child:
        child.expect("request")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert greeted(root) == [{"x": 1}]
    # The killed writer told no one it shut down.
    assert "session_shutdown" not in lifecycle(root)
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    (root / "events.log").unlink()
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "after")
    assert code == 0, streams.stderr
    # The recovered run answered and the tool did not run again.
    assert greeted(root) == [{"x": 1}]
    assert stores(root) == [store]
    observed = lifecycle(root)
    assert observed[0] == "session_start" and observed[-1] == "session_shutdown"
    # Both runs complete and settle here: the recovered one and ``after``.
    assert observed.count("agent_end") == observed.count("agent_settled") == 2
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
    use_wire(root, monkeypatch, calls=())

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
    assert lifecycle(root) == [
        "session_start",
        *RUN,
        "session_shutdown",
        "session_start",
        *RUN,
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


def test_a_session_change_shows_its_hook_notices_after_the_redraw(
    tmp_path, monkeypatch
):
    """The replacement's ``session_start`` hooks run inside the change; what
    they notify through the host's notice line is shown after the redraw
    that clears the transcript."""
    from dataclasses import replace
    from types import SimpleNamespace

    from test_tui_forks import _Feed, _Product, terminal_session

    from pipy_harness import durable_tui, ordinary_session_transition
    from pipy_harness.durable_sync_api import _LoopOwner

    source, replacement = _Product(), _Product()
    relay = []

    async def opened(notice):
        relay.append(notice)
        return source, None

    async def attached():
        pass

    worker = _LoopOwner(name="test-durable-events-notice")
    try:
        session, terminal = terminal_session(tmp_path, worker, source, _Feed())
        session._binding = replace(session._binding, open=opened)
        session._workspace = tmp_path
        session._outer_sessions = True
        monkeypatch.setattr(session, "_attach", attached)
        # The host's notice line, as the terminal binds it on connect.
        worker.schedule(session._connect).result()

        async def prepared(product, operation, **kwargs):
            (notify,) = relay
            notify("hello from session_start")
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
        relay[0]("later")
    finally:
        worker.stop()
    rows = str(terminal.rows())
    assert "Opened session t" in rows
    assert rows.count("hello from session_start") == 1
    assert "later" in rows and session._held is None
    assert durable_tui.DurableTerminalSession._held is None


def test_a_notice_racing_the_redraw_is_still_shown(tmp_path):
    """A notice from another thread that finds the change's queue held is
    added before the queue is shown, never to a queue already shown."""
    import threading

    from test_tui_forks import _Feed, _Product, terminal_session

    session, terminal = terminal_session(tmp_path, None, _Product(), _Feed())
    shown: list[threading.Thread] = []

    class Racing(list):
        def append(self, text):
            # The redraw ends while this notice is being added.
            show = threading.Thread(target=session._show_held)
            show.start()
            show.join(0.2)
            shown.append(show)
            super().append(text)

    session._held = Racing()
    session.notice("late")
    shown[0].join(5)
    assert not shown[0].is_alive()
    assert "late" in str(terminal.rows()) and session._held is None
