"""DE44zg: the remaining extension messages on the ordinary durable routes.

An extension's custom message with ``deliverAs: "steer"`` or
``"followUp"``, one with ``triggerTurn`` sent while no run executes, and
every ``send_user_message`` prompt reach the session with the ordinary
meaning (``_route_legacy_custom_message_input``, ``CodingInputQueue``):
steers first, then follow-ups, then prompts, each in the order sent. Each
starts a run of its own once the conversation is idle, as the ordinary
``take_next`` takes it (DE44zi; ``test_ordinary_input_parity`` compares the
requests with the ordinary loop's). A custom message is placed as a ``pipy.custom-message`` record that is its
run's input: every request carries it as user context, the projections
read it as the run's user message, and RPC lists it as Pi's
``custom_message`` entry. A message without a routing (or a
``triggerTurn`` one sent during a run) keeps the drop notice, by name.

Also: an unpaired surrogate in a prompt no longer stops the RPC output;
the JSON lines write it as ``JSON.stringify`` does (``\\ud800``).

The workspace is ``test_ordinary_extension_catalog``'s with one global
extension, ``queue``. SQLite evidence comes from a fresh process
SIGKILLed after the first admission committed and before its request.
"""

from __future__ import annotations

import json
import signal
from types import SimpleNamespace

import pytest
from sqlite_child_support import Child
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
from test_ordinary_extension_messages import _lines, _no_editor, bodies, turns
from tool_support import CountedWire

from pipy_harness import sdk
from pipy_harness.native.extension_types import QueuedCustomMessage, QueuedUserMessage

QUEUE = r"""
from pipy_harness.extensions import InputHandled, InputTransform
def activate(api):
    def queue(ctx, args):
        api.send_user_message("Prompted: " + args)
        api.send_message(
            {"customType": "note", "content": "Follow: " + args, "display": False},
            {"deliverAs": "followUp"},
        )
        api.send_message(
            {"customType": "note", "content": "Steer: " + args, "display": True,
             "details": {"n": 2}},
            {"deliverAs": "steer"},
        )
    def trigger(ctx, args):
        api.send_message(
            {"customType": "note", "content": "Trigger: " + args, "display": True},
            {"triggerTurn": True},
        )
        api.send_message(
            {"customType": "note", "content": "Context: " + args, "display": False},
            {"deliverAs": "nextTurn"},
        )
    def loose(ctx, args):
        api.send_message(
            {"customType": "note", "content": "Loose: " + args, "display": False}
        )
    def via_context(ctx, args):
        ctx.send_message(
            {"customType": "note", "content": "Context steer: " + args,
             "display": False},
            {"deliverAs": "steer"},
        )
    def many(ctx, args):
        for n in (1, 2, 3):
            api.send_message(
                {"customType": "note", "content": f"S{n}", "display": False},
                {"deliverAs": "steer"},
            )
        api.send_message(
            {"customType": "note", "content": "F1", "display": False},
            {"deliverAs": "followUp"},
        )
    def hooked(ctx, args):
        api.send_user_message("rewrite " + args)
        api.send_user_message("swallow " + args)
    def two(ctx, args):
        api.send_user_message("first " + args)
        api.send_user_message("steer " + args)
    def on_input(event, ctx):
        if event.text.startswith("steer "):
            api.send_message(
                {"customType": "note", "content": "Hooked: " + event.text[6:],
                 "display": False},
                {"deliverAs": "steer"},
            )
        if event.text.startswith("rewrite "):
            return InputTransform(text="Rewritten: " + event.text[8:])
        if event.text.startswith("swallow "):
            api.send_message(
                {"customType": "note", "content": "Instead: " + event.text[8:],
                 "display": False},
                {"deliverAs": "steer"},
            )
            return InputHandled()
    api.on("input", on_input)
    api.register_command("many", "Queue three steers and a follow-up", many)
    api.register_command("hooked", "Queue prompts the input hook meets", hooked)
    api.register_command("two", "Queue two prompts", two)
    api.register_command("queue", "Queue inputs", queue)
    api.register_command("trigger", "Start a turn", trigger)
    api.register_command("loose", "Send a message without a routing", loose)
    api.register_command("ctx", "Send through the command context", via_context)
    api.register_message_renderer(
        "note", lambda message: ["[note] " + message["content"]]
    )
"""

UNROUTED = (
    "custom message(s) without a routing dropped (the ordinary session "
    "appends them outside any run; a durable session does not)"
)
DROPPED = "queued message(s) dropped"

# The requests ``/queue x`` sends: the steer starts a run, the follow-up
# continues it at its final boundary, the prompt runs after it.
QUEUED = [
    [("user", "Steer: x")],
    [("user", "Steer: x"), ("assistant", "done"), ("user", "Follow: x")],
    [
        ("user", "Steer: x"),
        ("assistant", "done"),
        ("user", "Follow: x"),
        ("assistant", "done"),
        ("user", "Prompted: x"),
    ],
]


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_catalog``'s workspace with ``queue``."""
    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    from pipy_harness import durable_cli, headless_durable

    # ``test_ordinary_rpc.use_wire`` replaces both profile builders.
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        headless_durable, "headless_profile", headless_durable.headless_profile
    )
    (tmp_path / "work").mkdir()
    (tmp_path / "PIPY_CONFIG_HOME" / "extensions" / "queue.py").write_text(
        QUEUE, encoding="utf-8"
    )
    return tmp_path


def _user_ends(stdout: str) -> list[str]:
    """The user messages the JSON events end, in order."""
    ended = []
    for line in stdout.splitlines():
        record = json.loads(line)
        message = record.get("message") or {}
        if record.get("type") == "message_end" and message.get("role") == "user":
            content = message["content"]
            ended.append(
                content
                if isinstance(content, str)
                else "".join(p.get("text", "") for p in content)
            )
    return ended


# -- print and JSON: Memory, SQLite and the reopened store ---------------------------

pipe_flags = pytest.mark.parametrize(
    "flags", [(), ("--no-session",)], ids=["sqlite", "memory"]
)


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_a_command_steers_follows_up_and_prompts_in_the_ordinary_order(
    root, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "/queue x")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert [turns(body) for body in bodies(wire)] == QUEUED
    # The displayed steer is shown when it is taken, with its renderer.
    assert "pipy: note: [note] Steer: x\n" in streams.stderr
    assert "Follow: x" not in streams.stderr
    assert DROPPED not in streams.stderr and UNROUTED not in streams.stderr
    if flags:
        assert session_files(root) == []
        return
    # Reopened: the stored inputs are context of the next run, once each.
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "more")
    assert code == 0, streams.stderr
    assert turns(bodies(wire)[3]) == [
        *QUEUED[2],
        ("assistant", "done"),
        ("user", "more"),
    ]


def test_the_json_events_show_each_input_as_its_runs_user_message(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "/queue x")
    assert code == 0, streams.stderr
    assert _user_ends(streams.stdout) == ["Steer: x", "Follow: x", "Prompted: x"]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_a_trigger_turn_message_starts_a_run_with_the_next_turn_context(
    root, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "/trigger y")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    # Pi ``_startRun``: the next-turn message follows the starting message.
    assert [turns(body) for body in bodies(wire)] == [
        [("user", "Trigger: y"), ("user", "Context: y")]
    ]
    assert "pipy: note: [note] Trigger: y\n" in streams.stderr


def test_a_prompts_input_hook_steers_its_own_run(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "steer me")
    assert code == 0, streams.stderr
    assert [turns(body) for body in bodies(wire)] == [
        [("user", "steer me")],
        [("user", "steer me"), ("assistant", "done"), ("user", "Hooked: me")],
    ]


@pipe_flags
def test_a_commands_context_sends_a_message_as_the_api_does(root, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "/ctx w")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert [turns(body) for body in bodies(wire)] == [[("user", "Context steer: w")]]


def test_the_steers_go_before_a_follow_up(root, monkeypatch):
    """``take_next`` takes every steer before a follow-up: the follow-up
    waits while a steer is queued (a final boundary would take one of
    each; review round 1)."""
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "/many x")
    assert code == 0, streams.stderr
    users = [text for role, text in turns(bodies(wire)[-1]) if role == "user"]
    assert users == ["S1", "S2", "S3", "F1"]


@pipe_flags
def test_a_queued_prompt_meets_the_input_hooks(root, monkeypatch, flags):
    """As the ordinary loop takes an extension prompt (review round 1): a
    hook's text is sent in its run, the history keeps the text sent
    (DE44zi), a handled prompt sends nothing and what its hook queued
    runs."""
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "/hooked y")
    assert code == 0, streams.stderr
    assert turns(bodies(wire)[0]) == [("user", "Rewritten: y")]
    sent = [text for role, text in turns(bodies(wire)[-1]) if role == "user"]
    assert sent == ["rewrite y", "Instead: y"]


def test_a_queued_prompts_hooks_run_when_it_is_taken(root, monkeypatch):
    """The second prompt's ``input`` hook runs once the first prompt's run
    ended, as the ordinary loop takes it: its steer joins its own run, not
    the first one (review round 2)."""
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "/two x")
    assert code == 0, streams.stderr
    users = [text for role, text in turns(bodies(wire)[-1]) if role == "user"]
    assert users == ["first x", "steer x", "Hooked: x"]


def test_inputs_taken_while_a_run_is_admitted_wait_for_its_end(root, monkeypatch):
    """A steer or follow-up taken while a run is admitted waits on the
    route (never in the inbox, whose boundaries the ordinary loop does not
    have) and starts a run of its own once the run ended, steers first
    (DE44zi; review rounds 2 to 4 of DE44zg)."""
    from pipy_harness.ordinary_messages import route_queued

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        sync = session._sync
        product = sync._product
        busy = sync._call(lambda: product.submit("busy", when_busy="reject"))
        held = product._next_turn

        def queue(message: QueuedCustomMessage) -> None:
            late = SimpleNamespace(
                outbox=[], custom_outbox=[message], message_renderers={}
            )
            route_queued(late, print, "test", held)  # type: ignore[arg-type]

        queue(_custom("F", deliverAs="followUp"))
        queue(_custom("S", deliverAs="steer"))
        assert sync._call(product.admit_held_inputs) == ()
        assert [i.message.content.value for i in held.inputs()] == ["S", "F"]
        assert sync._call(product.queued) == ()
        session._settled(busy.submission_id)
        session.run_queued()
    assert [turns(body) for body in bodies(wire)] == [
        [("user", "busy")],
        [("user", "busy"), ("assistant", "done"), ("user", "S")],
        [
            ("user", "busy"),
            ("assistant", "done"),
            ("user", "S"),
            ("assistant", "done"),
            ("user", "F"),
        ],
    ]


FOLLOWS = r"""
from pipy_harness.extensions import BeforeAgentStartResult
SENT = []
def activate(api):
    def on_start(event, ctx):
        if len(SENT) < 2:
            SENT.append(1)
            api.send_message(
                {"customType": "note", "content": f"Again {len(SENT)}",
                 "display": False},
                {"deliverAs": "followUp"},
            )
            api.send_message(
                {"customType": "note", "content": f"S {len(SENT)}",
                 "display": False},
                {"deliverAs": "steer"},
            )
        return BeforeAgentStartResult(append_system_prompt=f"Hooked {len(SENT)}.")
    api.on("before_agent_start", on_start)
"""


def test_an_abort_leaves_the_inputs_waiting_for_its_run(root, monkeypatch):
    """An abort withdraws the run's queued inputs; the extension inputs
    waiting on the route are not among them: the ordinary abort clears only
    the RPC client's lanes, and the extension lanes run after the cancelled
    run (DE44zi; DE44zg round 5 withdrew a waiting follow-up)."""
    from pipy_harness.ordinary_messages import route_queued

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        sync = session._sync
        product = sync._product
        sync._call(lambda: product.submit("busy", when_busy="reject"))
        held = product._next_turn
        late = SimpleNamespace(
            outbox=[],
            custom_outbox=[_custom("F", deliverAs="followUp")],
            message_renderers={},
        )
        route_queued(late, print, "test", held)  # type: ignore[arg-type]
        assert sync._call(product.admit_held_inputs) == ()
        assert len(held.inputs()) == 1
        sync._call(product.abort)
        assert len(held.inputs()) == 1


def test_a_committed_input_replays_when_its_caller_ended(root, monkeypatch):
    """An input committed before its caller ended (it was not forgotten yet)
    replays its admission on the next call, though its own run now makes
    the conversation busy (review round 3)."""
    from pipy_harness.ordinary_messages import route_queued

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        sync = session._sync
        product = sync._product
        held = product._next_turn
        late = SimpleNamespace(
            outbox=[QueuedUserMessage("p", {})], custom_outbox=[], message_renderers={}
        )
        route_queued(late, print, "test", held)  # type: ignore[arg-type]
        forget = held.taken_input
        ended: list[object] = []

        def end_once(item):
            if not ended:
                ended.append(item)
                raise RuntimeError("the caller ended")
            forget(item)

        monkeypatch.setattr(held, "taken_input", end_once)
        with pytest.raises(Exception, match="the caller ended"):
            sync._call(product.admit_held_inputs)
        (replayed,) = sync._call(product.admit_held_inputs)
        assert held.inputs() == ()
        assert replayed.generation_task_id is not None
        session.run_queued()
        texts = [m.decode().content.value for m in sync.completed().messages]
    assert texts.count("p") == 1


def test_a_message_without_a_routing_is_dropped_by_name(root, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "/loose z")
    assert code == 0, streams.stderr
    assert f"extension command /loose: 1 {UNROUTED}" in streams.stderr
    assert wire.calls == []


# -- the SDK ------------------------------------------------------------------------


def test_the_sdk_runs_a_commands_inputs_and_lists_them(root, monkeypatch):
    from pipy_harness.native.agent.messages import AgentUserMessage

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        result = session.submit("/queue x")
        completed = session._sync.completed()
    assert [turns(body) for body in bodies(wire)] == QUEUED
    assert result.messages[-1].content.value == "done"
    users = [
        (m.decode().content.value, m.custom is not None)
        for m in completed.messages
        if type(m.decode()) is AgentUserMessage
    ]
    assert users == [("Steer: x", True), ("Follow: x", True), ("Prompted: x", False)]
    assert completed.displays == ()


# -- SIGKILL after the first admission committed ------------------------------------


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
from pipy_harness import cli,headless_durable,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
wire=CountedWire(root,())
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
headless_durable.headless_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    # The steer's admission committed its run's generation; no request yet.
    if any(r['kind']=='pi.generation' for r in rows): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-mcp','--cwd',str(root/'work'),'/queue x'])
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_after_the_first_admission_sends_it_once(root, monkeypatch):
    """The committed steer is sent once by the recovery and never placed
    again; the follow-up and the prompt were still in the process's memory
    and end with it (DE44zf's crash rule)."""
    with Child(PRINT_PROGRAM, str(root), SUPPORT, "admitted", home=root) as child:
        before = child.expect("admitted")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == 0
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "after")
    assert code == 0, streams.stderr
    recovered, later = bodies(wire)
    assert turns(recovered) == [("user", "Steer: x")]
    assert turns(later) == [
        ("user", "Steer: x"),
        ("assistant", "done"),
        ("user", "after"),
    ]
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            texts = [m.decode().content.value for m in session.completed().messages]
            assert texts.count("Steer: x") == 1
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "-c", "next")
    assert code == 0, streams.stderr
    sent = [text for _, text in turns(bodies(wire)[-1])]
    assert sent.count("Steer: x") == 1
    assert "Follow: x" not in sent and "Prompted: x" not in sent
    assert stores(root) == [store]


# -- the terminal: line mode --------------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_line_mode_runs_a_commands_inputs(root, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(root, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, root, "/queue x\n/trigger y\n", *flags)
    assert code == 0, shown
    assert shown.count("[note] Steer: x") == 1, shown
    sent = [turns(body) for body in bodies(wire)]
    assert sent[:3] == QUEUED
    assert sent[3][-3:] == [
        ("assistant", "done"),
        ("user", "Trigger: y"),
        ("user", "Context: y"),
    ]


def test_the_line_mode_runs_what_a_handling_input_hook_queued(root, monkeypatch):
    """A typed prompt an ``input`` hook handles sends nothing; what the hook
    queued runs at once (review round 1), not at an unrelated later
    action."""
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(root, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, root, "swallow w\n")
    assert code == 0, shown
    assert [turns(body) for body in bodies(wire)] == [[("user", "Instead: w")]]


# -- RPC ---------------------------------------------------------------------------


def test_rpc_runs_a_commands_inputs_and_lists_custom_message_entries(root, monkeypatch):
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends, roles_and_texts

    rpc, wire = _rpc(root, monkeypatch)
    try:
        handled = ask(rpc, {"id": "c", "type": "prompt", "message": "/queue x"})
        assert handled["data"] == {"disposition": "handled"}
        rpc.until(ends(3))
        listed = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        tree = ask(rpc, {"id": "t", "type": "get_entries"})["data"]["entries"]
        forks = ask(rpc, {"id": "f", "type": "get_fork_messages"})["data"]
    finally:
        assert rpc.close() == 0
    assert [turns(body) for body in bodies(wire)] == QUEUED
    assert [entry["type"] for entry in tree] == [
        "custom_message",
        "message",
        "custom_message",
        "message",
        "message",
        "message",
    ]
    assert {
        key: tree[0][key] for key in ("customType", "content", "display", "details")
    } == {
        "customType": "note",
        "content": "Steer: x",
        "display": True,
        "details": {"n": 2},
    }
    # Pi forks at user messages only; a custom message is none.
    assert [fork["text"] for fork in forks["messages"]] == ["Prompted: x"]
    assert roles_and_texts(listed) == [
        ("user", "Steer: x"),
        ("assistant", "done"),
        ("user", "Follow: x"),
        ("assistant", "done"),
        ("user", "Prompted: x"),
        ("assistant", "done"),
    ]


def test_rpc_runs_a_prompts_hook_steer_after_its_run(root, monkeypatch):
    """A prompt's hook steer starts a run of its own once the prompt's run
    ended, as the ordinary loop takes it (DE44zi; DE44zg round 1 admitted it
    into the prompt's run)."""
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends

    rpc, wire = _rpc(root, monkeypatch)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "steer me"})["success"]
        rpc.until(ends(2))
    finally:
        assert rpc.close() == 0
    assert [turns(body) for body in bodies(wire)] == [
        [("user", "steer me")],
        [("user", "steer me"), ("assistant", "done"), ("user", "Hooked: me")],
    ]


def test_rpc_runs_what_a_handling_input_hook_queued(root, monkeypatch):
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends

    rpc, wire = _rpc(root, monkeypatch)
    try:
        answer = ask(rpc, {"id": "p", "type": "prompt", "message": "swallow z"})
        assert answer["success"], answer
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    assert [turns(body) for body in bodies(wire)] == [[("user", "Instead: z")]]


def test_rpc_writes_an_unpaired_surrogate_and_keeps_serving(root, monkeypatch):
    """Pre-existing (DE44zf round 6): a lone surrogate in a prompt stopped
    the RPC events after ``turn_start`` and every later command answered
    ``unavailable``. It is written as ``JSON.stringify`` writes it."""
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends, roles_and_texts

    rpc, wire = _rpc(root, monkeypatch)
    try:
        # ``json.dumps`` escapes the surrogate on the way in.
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "A\ud800B"})["success"]
        rpc.until(ends(1))
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "plain"})["success"]
        rpc.until(ends(1))
        listed = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        assert rpc.close() == 0
    assert roles_and_texts(listed) == [
        ("user", "A\ud800B"),
        ("assistant", "done"),
        ("user", "plain"),
        ("assistant", "done"),
    ]
    assert len(wire.calls) == 2
    assert "A\ud800B" in [
        record["message"]["content"][0]["text"]
        if isinstance(record["message"]["content"], list)
        else record["message"]["content"]
        for record in rpc.seen
        if record.get("type") == "message_end" and record["message"]["role"] == "user"
    ]


# -- the route's held messages ------------------------------------------------------


def _routed(*messages: object, busy: bool = False):
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    runtime = SimpleNamespace(
        outbox=[m for m in messages if isinstance(m, QueuedUserMessage)],
        custom_outbox=[m for m in messages if isinstance(m, QueuedCustomMessage)],
        message_renderers={},
    )
    notices: list[str] = []
    held = NextTurnMessages(runtime, notices.append)  # type: ignore[arg-type]
    held.bind(lambda: busy)
    route_queued(runtime, notices.append, "command", held)  # type: ignore[arg-type]
    return held, notices


def _custom(content: str, **options: object) -> QueuedCustomMessage:
    return QueuedCustomMessage("note", content, False, None, options)


def test_inputs_wait_in_the_ordinary_queue_order() -> None:
    """Steers, then follow-ups, then prompts (``take_next``), each in the
    order sent; the ordinary drain delivers the prompts before the custom
    messages, so a ``send_user_message`` prompt precedes a ``triggerTurn``
    one."""
    held, notices = _routed(
        _custom("f1", deliverAs="followUp"),
        _custom("t1", triggerTurn=True),
        _custom("s1", deliverAs="steer"),
        QueuedUserMessage("p1", {}),
        _custom("f2", deliver_as="follow_up"),
        _custom("s2", deliver_as="steer"),
        _custom("t2", trigger_turn=True),
    )
    assert [(i.mode, i.message.content.value) for i in held.inputs()] == [
        ("steer", "s1"),
        ("steer", "s2"),
        ("followUp", "f1"),
        ("followUp", "f2"),
        ("prompt", "p1"),
        ("prompt", "t1"),
        ("prompt", "t2"),
    ]
    assert notices == []


def test_a_trigger_turn_message_during_a_run_is_dropped_by_name() -> None:
    """The ordinary routing starts no turn for it while a run executes
    (``in_agent_turn``): it is only appended, as a message without a
    routing is."""
    held, notices = _routed(_custom("t", triggerTurn=True), _custom("loose"), busy=True)
    assert held.inputs() == ()
    assert notices == [f"command: 2 {UNROUTED}"]


def test_a_transition_forgets_the_held_inputs() -> None:
    held, _notices = _routed(
        _custom("s", deliverAs="steer"), QueuedUserMessage("p", {})
    )
    assert len(held.inputs()) == 2
    held.clear()
    assert held.inputs() == ()


def test_an_input_is_forgotten_only_once_admitted() -> None:
    held, _notices = _routed(
        _custom("s", deliverAs="steer"), _custom("f", deliverAs="followUp")
    )
    first, second = held.inputs()
    held.taken_input(first)
    assert held.inputs() == (second,)
    # Each input keeps one request key: a repeated admission replays.
    assert first.key != second.key and second.key == held.inputs()[0].key


def test_a_prompt_with_an_unpaired_surrogate_is_held_as_a_typed_one_is() -> None:
    """A store keeps a typed prompt's lone surrogate and the JSON lines
    write it (review round 1): a queued one is no different."""
    held, notices = _routed(QueuedUserMessage("half \ud800", {}))
    assert [i.message.content.value for i in held.inputs()] == ["half \ud800"]
    assert notices == []


def test_a_custom_input_meets_the_hooks_and_keeps_its_record() -> None:
    """A ``triggerTurn``, steer or follow-up custom message meets the
    route's ``input`` hooks as the ordinary loop's taken input does
    (DE44zi; DE44zg round 2 sent it as it is): the record keeps the text
    sent, the hooks' text is its run's provider text, a handled one is
    forgotten."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage

    held, _notices = _routed(
        _custom("rewrite t", triggerTurn=True), _custom("swallow s", deliverAs="steer")
    )

    def prepare(text: str):
        if text.startswith("swallow"):
            return None
        return AgentUserMessage(ProductContent("Rewritten")), None

    held.prepare = prepare
    swallowed, rewritten = held.inputs()
    assert held.prepared(swallowed) is None
    ready = held.prepared(rewritten)
    assert ready is not None and ready.record is rewritten.record
    assert ready.message is rewritten.message and ready.entry is rewritten.entry
    assert ready.provider_text == "Rewritten"


def test_a_prompt_is_prepared_once() -> None:
    """The route's ``input`` hooks meet a queued prompt once, also when it
    waits for the idle conversation and is admitted later."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage

    held, _notices = _routed(QueuedUserMessage("p", {}))
    calls: list[str] = []

    def prepare(text: str):
        calls.append(text)
        return AgentUserMessage(ProductContent(text.upper())), "provider"

    held.prepare = prepare
    (item,) = held.inputs()
    first, again = held.prepared(item), held.prepared(item)
    assert first is again and calls == ["p"]
    # The history keeps the text sent (DE44zi), the run sends the hooks'.
    assert first is not None and first.message.content.value == "p"
    assert (first.key, first.provider_text) == (item.key, "provider")


def test_concurrent_drains_keep_the_order_the_prompts_were_queued_in() -> None:
    """A drain that finds another taking leaves its messages to it, so a
    prompt popped later is never numbered first (review round 1)."""
    import threading

    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    finished: list[bool] = []

    class Outbox(list):
        fired = False

        def pop(self, *args):
            item = super().pop(*args)
            if not self.fired:
                # Another command's drain runs between this pop and its
                # number.
                self.fired = True
                other = threading.Thread(
                    target=route_queued, args=(runtime, notices.append, "b", held)
                )
                other.start()
                other.join(5)
                finished.append(not other.is_alive())
            return item

    runtime = SimpleNamespace(
        outbox=Outbox(
            [QueuedUserMessage("first", {}), QueuedUserMessage("second", {})]
        ),
        custom_outbox=[],
        message_renderers={},
    )
    notices: list[str] = []
    held = NextTurnMessages(runtime, notices.append)  # type: ignore[arg-type]
    route_queued(runtime, notices.append, "a", held)  # type: ignore[arg-type]
    assert finished == [True]
    assert [i.message.content.value for i in held.inputs()] == ["first", "second"]
    assert notices == []


def test_an_unpaired_surrogate_is_written_as_json_stringify_writes_it() -> None:
    from pipy_harness.native.automation.jsonl import serialize_json_line

    line = serialize_json_line({"text": "A\ud800B\udfff", "k\udc00": "😀"})
    assert line == '{"text":"A\\ud800B\\udfff","k\\udc00":"😀"}\n'
    assert json.loads(line) == {"text": "A\ud800B\udfff", "k\udc00": "😀"}
    line.encode("utf-8")
