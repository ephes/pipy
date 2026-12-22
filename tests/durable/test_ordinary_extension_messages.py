"""DE44zf: extension messages as durable records on the ordinary durable routes.

A custom message an extension sends with ``deliverAs: "nextTurn"`` waits on
the route for the next prompt that starts a run (Pi ``sendCustomMessage``
and ``_startRun``). That prompt's admission places it after the prompt's
entry, in the same commit, as a ``pipy.custom-message`` record whose model
is the user message the ordinary ``convertToLlm`` makes of it: every request
of the run and of later runs carries it, a recovered request too, and a
committed one is never placed again. A displayed one is shown as the
ordinary session shows it (the notice line, its message renderer's lines);
the editor draws its committed record with the renderer. The other routings
are ``test_ordinary_extension_inputs``'s (DE44zg).

The workspace is ``test_ordinary_extension_catalog``'s (a global extension
``greet``, the stdio MCP server ``srv``) with one more global extension,
``notes``. SQLite evidence comes from a fresh process SIGKILLed after the
admission committed and before its request.
"""

from __future__ import annotations

import asyncio
import io
import json
import signal
from collections.abc import Callable
from pathlib import Path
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
from tool_support import CountedWire

from pipy_harness import sdk
from pipy_harness.native.extension_types import QueuedCustomMessage

NOTES = r"""
def activate(api):
    def on_input(event, ctx):
        if event.text.startswith("note "):
            api.send_message(
                {"customType": "note", "content": "Note: " + event.text[5:],
                 "display": True, "details": {"n": 1}},
                {"deliverAs": "nextTurn"},
            )
    def note(ctx, args):
        api.send_message(
            {"customType": "note", "content": "Command note: " + args,
             "display": True},
            {"deliverAs": "nextTurn"},
        )
    api.on("input", on_input)
    api.register_command("note", "Queue notes", note)
    api.register_message_renderer(
        "note", lambda message: ["[note] " + message["content"]]
    )
"""

DROPPED = "queued message(s) dropped (a durable session does not deliver them)"


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_catalog``'s workspace with ``notes``."""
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
    (tmp_path / "PIPY_CONFIG_HOME" / "extensions" / "notes.py").write_text(
        NOTES, encoding="utf-8"
    )
    return tmp_path


def _text(content: object) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if p.get("type") == "text")
    return str(content)


def turns(body: dict) -> list[tuple[str, str]]:
    """The request's user and assistant messages, in order."""
    return [
        (m["role"], _text(m["content"]))
        for m in body["messages"]
        if m["role"] in ("user", "assistant")
    ]


def bodies(wire: CountedWire) -> list[dict]:
    return [call[1]["body"] for call in wire.calls]


# -- print and JSON: Memory, SQLite and the reopened store ---------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_a_next_turn_message_joins_its_run_and_every_later_request(
    root, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "note hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    # The input hook's message joins the run its prompt starts (Pi
    # ``_startRun``: after the starting message), as user context.
    assert turns(bodies(wire)[0]) == [("user", "note hello"), ("user", "Note: hello")]
    # Shown as the ordinary headless session shows it, with its renderer.
    assert "pipy: note: [note] Note: hello\n" in streams.stderr
    assert DROPPED not in streams.stderr
    if flags:
        assert session_files(root) == []
        return
    # Reopened: the stored record is context of the next run, once.
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "more")
    assert code == 0, streams.stderr
    assert turns(bodies(wire)[1]) == [
        ("user", "note hello"),
        ("user", "Note: hello"),
        ("assistant", "done"),
        ("user", "more"),
    ]
    # No agent event projects it (the ordinary next-turn context has none).
    assert "Note: hello" not in streams.stdout
    assert "note:" not in streams.stderr


def test_a_held_message_ends_with_its_process(root, monkeypatch):
    """A command's next-turn message waits in memory for the next prompt, as
    in the ordinary session: a print process that runs only the command ends
    with it."""
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "/note x")
    assert code == 0, streams.stderr
    assert DROPPED not in streams.stderr
    assert "pipy: note: [note] Command note: x\n" in streams.stderr
    assert wire.calls == []
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "-c", "question")
    assert code == 0, streams.stderr
    assert turns(bodies(wire)[0]) == [("user", "question")]


# -- the SDK ------------------------------------------------------------------------


def test_the_sdk_places_a_command_message_with_the_next_prompt_once(root, monkeypatch):
    from pipy_harness.native.durable.custom_messages import CUSTOM_MESSAGE_KIND

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        session.submit("/note x")
        assert wire.calls == []
        session.submit("question")
        session.submit("again")
        displays = session._sync.completed().displays
    first, second = bodies(wire)
    assert turns(first) == [("user", "question"), ("user", "Command note: x")]
    assert turns(second) == [
        ("user", "question"),
        ("user", "Command note: x"),
        ("assistant", "done"),
        ("user", "again"),
    ]
    (shown,) = displays
    assert shown.kind == CUSTOM_MESSAGE_KIND and shown.after == 1
    assert shown.data is not None and shown.data.thaw() == {
        "customType": "note",
        "content": "Command note: x",
        "display": True,
        "details": None,
    }


# -- SIGKILL after the admission committed -------------------------------------------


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
    # The admission committed the run's generation; no request yet.
    if any(r['kind']=='pi.generation' for r in rows): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-mcp','--cwd',str(root/'work'),'note hello'])
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_after_the_admission_sends_the_message_once(root, monkeypatch):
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
    # The recovered run sends the record its admission committed; the new
    # prompt meets the recovered run and joins it at its final boundary.
    recovered, later = bodies(wire)
    assert turns(recovered) == [("user", "note hello"), ("user", "Note: hello")]
    assert turns(later) == [
        ("user", "note hello"),
        ("user", "Note: hello"),
        ("assistant", "done"),
        ("user", "after"),
    ]
    # Reopened twice more by independent owners: nothing is placed again.
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert len(session.completed().displays) == 1
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "-c", "next")
    assert code == 0, streams.stderr
    assert [text for _, text in turns(bodies(wire)[-1])].count("Note: hello") == 1
    assert stores(root) == [store]


# -- the terminal: line mode and the editor ----------------------------------------


def _no_editor(monkeypatch) -> None:
    from pipy_harness import durable_tui

    def editor(*_args, **_kwargs):
        raise AssertionError("the terminal editor was driven")

    monkeypatch.setattr(durable_tui, "run_terminal", editor)


def _lines(monkeypatch, root, text, *argv):
    from pipy_harness import cli

    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    code = cli.main(
        [*argv, "--input-runtime", "plain", "--no-mcp", "--cwd", str(root / "work")]
    )
    return code, out.getvalue() + err.getvalue()


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_line_mode_shows_and_sends_a_command_message(root, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(root, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, root, "/note x\nquestion\n", *flags)
    assert code == 0, shown
    assert shown.count("[note] Command note: x") == 1, shown
    assert turns(bodies(wire)[0]) == [("user", "question"), ("user", "Command note: x")]


@pytest.mark.parametrize("switched", [False, True], ids=["opened", "switched"])
def test_the_editor_draws_a_stored_message_with_its_renderer(
    root, monkeypatch, switched
):
    """The editor draws the committed record where it stands, with the
    extension's message renderer (restored history; nothing runs again),
    also after a session change drew the conversation anew."""
    from test_tui_transcript import Terminal

    from pipy_harness import durable_tui, tui_durable
    from pipy_harness.durable_sync_api import _LoopOwner
    from pipy_harness.native.extension_chrome_state import ExtensionChromeState

    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(root, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, root, "note hello\n")
    assert code == 0, shown
    painted: list[str] = []

    def editor(binding, **_kwargs):
        terminal = Terminal(root)
        components = SimpleNamespace(
            transcript=terminal.transcript,
            chrome=SimpleNamespace(record=ExtensionChromeState()),
            screen=SimpleNamespace(render_inputs=terminal.inputs),
            pending_messages=SimpleNamespace(show=lambda _queued: None),
        )
        worker = _LoopOwner(name="test-durable-notes")
        try:
            session = durable_tui.DurableTerminalSession(
                binding,
                SimpleNamespace(components=components, keybindings_manager=None),
                worker,
            )
            worker.schedule(session._connect).result()
            if switched:
                worker.schedule(session._show_fork).result()
            worker.schedule(session._disconnect).result()
        finally:
            worker.stop()
        painted.extend(
            str(line)
            for _kind, lines in terminal.transcript.history_blocks
            for line in lines
        )
        return 0

    monkeypatch.setattr(durable_tui, "run_terminal", editor)
    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    code, streams = run(monkeypatch, root, "-c", "--no-mcp")
    assert code == 0, streams.stderr
    text = "\n".join(painted)
    assert text.count("[note] Note: hello") == 1, text
    assert text.index("note hello") < text.index("[note] Note: hello")
    assert len(wire.calls) == 1


# -- RPC ---------------------------------------------------------------------------


def test_rpc_sends_the_message_and_lists_it_as_user_context(root, monkeypatch):
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends, roles_and_texts

    rpc, wire = _rpc(root, monkeypatch)
    try:
        assert ask(rpc, {"id": "c", "type": "prompt", "message": "/note x"})["success"]
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "question"})["success"]
        rpc.until(ends(1))
        listed = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        tree = ask(rpc, {"id": "t", "type": "get_entries"})["data"]["entries"]
        forks = ask(rpc, {"id": "f", "type": "get_fork_messages"})["data"]
    finally:
        assert rpc.close() == 0
    # ``get_entries`` shows Pi's ``custom_message`` entry; a fork starts at a
    # user message only.
    assert [entry["type"] for entry in tree] == ["message", "custom_message", "message"]
    assert {
        key: tree[1][key] for key in ("customType", "content", "display", "details")
    } == {
        "customType": "note",
        "content": "Command note: x",
        "display": True,
        "details": None,
    }
    assert [fork["text"] for fork in forks["messages"]] == ["question"]
    assert turns(bodies(wire)[0]) == [("user", "question"), ("user", "Command note: x")]
    # The ordinary ``get_messages`` lists the tree's context, where a
    # custom message is a user message at its place.
    assert roles_and_texts(listed) == [
        ("user", "question"),
        ("user", "Command note: x"),
        ("assistant", "done"),
    ]


# -- a transition: the outgoing session keeps what it was sent -----------------------


def test_a_transition_forgets_the_outgoing_sessions_messages() -> None:
    from pipy_harness.native.extension_types import QueuedCustomMessage
    from pipy_harness.ordinary_hooks import HookContext, OrdinaryHooks

    def note(content: str) -> QueuedCustomMessage:
        return QueuedCustomMessage(
            "note", content, False, None, {"deliverAs": "nextTurn"}
        )

    runtime = SimpleNamespace(
        outbox=[],
        custom_outbox=[note("held")],
        lifecycle_hooks={},
        message_renderers={},
    )
    notices: list[str] = []
    hooks = OrdinaryHooks(runtime, HookContext("/", notices.append))  # type: ignore[arg-type]
    hooks._drop_queued("input hooks")
    assert [held.content for held in hooks.messages.peek()] == ["held"]
    # Queued by the outgoing session's ``session_shutdown`` handlers.
    runtime.custom_outbox.append(note("at shutdown"))
    hooks.events.transition("new", Path("/a.sqlite"), Path("/b.sqlite"))
    assert hooks.messages.peek() == () and runtime.custom_outbox == []
    assert notices == []


def test_a_committed_placement_survives_a_transition_that_cleared_it() -> None:
    """``taken`` after a commit never fails: a transition may have cleared
    the held list, and messages held since the peek stay held."""
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    held, notices = _route()
    assert isinstance(held, NextTurnMessages)
    runtime = held._runtime

    def send(*contents: str) -> None:
        runtime.custom_outbox.extend(_note(content) for content in contents)
        route_queued(runtime, notices.append, "command", held)

    send("a", "b")
    peeked = held.peek()
    held.clear()
    send("c")
    held.taken(peeked)
    assert [record.content for record in held.peek()] == ["c"]
    peeked = held.peek()
    send("d")
    held.taken(peeked)
    assert [record.content for record in held.peek()] == ["d"]
    assert notices == []


def test_admission_places_only_what_it_peeked(tmp_path):
    """A message held while the admission commits waits for the next run."""
    from test_inbox_boundaries import Script
    from test_product_configure import create

    from pipy_harness.native.durable.custom_messages import CustomMessageRecord

    first = CustomMessageRecord("note", "first", False)
    later = CustomMessageRecord("note", "later", False)

    class Held:
        def __init__(self) -> None:
            self.held = [first]

        def peek(self):
            snapshot = tuple(self.held)
            # Sent while the admission commits.
            self.held.append(later)
            return snapshot

        def taken(self, records):
            assert tuple(self.held[: len(records)]) == records
            del self.held[: len(records)]

    held = Held()

    async def body():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            await product.configure(next_turn=held)
            await product.submit("one")
            await product.resume()
        return wire

    wire = asyncio.run(asyncio.wait_for(body(), 60))
    (sent,) = wire.bodies
    assert [_text(m["content"]) for m in sent["messages"] if m["role"] == "user"] == [
        "one",
        "first",
    ]
    assert [record.content for record in held.held] == ["later"]
    assert json.dumps(sent).count("later") == 0


def test_a_compaction_never_cuts_between_a_prompt_and_its_messages() -> None:
    """A next-turn record stays with the prompt that placed it: a cut never
    falls on it, so the prompt is never summarized ahead of its own run."""
    from test_compaction_core import assistant, entry, text, user, view

    from pipy_harness.native.durable.compaction import select_cut
    from pipy_harness.native.durable.custom_messages import CUSTOM_MESSAGE_KIND

    first = [
        entry("pi.user", [user(text("prompt", 100))]),
        entry(CUSTOM_MESSAGE_KIND, [user(text("note", 400))]),
    ]
    assert select_cut(view(first), 150) is None
    later = [
        entry("pi.user", [user(text("u1", 100))]),
        entry("pi.assistant", [assistant(text("a1", 100))]),
        entry("pi.user", [user(text("prompt", 100))]),
        entry(CUSTOM_MESSAGE_KIND, [user(text("note", 400))]),
    ]
    assert select_cut(view(later), 150) == 2


def _route(*messages: object) -> tuple[object, list[str]]:
    from pipy_harness.ordinary_messages import NextTurnMessages

    runtime = SimpleNamespace(
        outbox=[], custom_outbox=list(messages), message_renderers={}
    )
    notices: list[str] = []
    return NextTurnMessages(runtime, notices.append), notices  # type: ignore[arg-type]


def _note(
    content: str, details: object = None, display: bool = False
) -> QueuedCustomMessage:

    return QueuedCustomMessage(
        "note", content, display, details, {"deliverAs": "nextTurn"}
    )


class _Text(str):
    """Content the ordinary ``send_message`` coercion keeps as it is."""

    __slots__ = ()

    def __str__(self) -> str:
        return self


def test_a_message_no_store_accepts_is_dropped_by_name_when_taken() -> None:
    """A message whose record no store accepts or no writer writes (a number
    with no exact binary64 value, content that is no plain string, an
    unpaired surrogate) is dropped before any admission, which would
    otherwise fail every time."""
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    held, notices = _route(
        _note("big", {"n": 2**53 + 1}),
        _note(_Text("text")),
        _note("half \ud800"),
        _note("detail", {"s": "\udfff"}),
        _note("fine", {"n": 1}),
    )
    assert isinstance(held, NextTurnMessages)
    route_queued(held._runtime, notices.append, "input hooks", held)
    assert [record.content for record in held.peek()] == ["fine"]
    assert notices == [
        "input hooks: 4 next-turn message(s) dropped (a durable store cannot "
        "keep them exactly)"
    ]


def test_a_shown_message_is_sanitized_as_a_diagnostic() -> None:
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    held, notices = _route(_note("\x1b[31mred\x07", display=True))
    assert isinstance(held, NextTurnMessages)
    route_queued(held._runtime, notices.append, "input hooks", held)
    assert notices == ["note:\n [31mred "]


class _Routing(str):
    """A ``deliverAs`` value whose comparison runs extension code."""

    __slots__ = ()
    action: Callable[[], None] = staticmethod(lambda: None)

    def __eq__(self, other: object) -> bool:
        type(self).action()
        return str.__eq__(self, other)

    __hash__ = str.__hash__


def test_concurrent_drains_hold_the_messages_in_the_order_sent(monkeypatch) -> None:
    """A drain whose extension code waits for another drain does not block
    it, and an admission meanwhile takes no later message ahead of the
    earlier one."""
    import threading

    from pipy_harness.native.extension_types import QueuedCustomMessage
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    comparing, other_done = threading.Event(), threading.Event()

    def wait_for_other() -> None:
        comparing.set()
        other_done.wait(5)

    monkeypatch.setattr(_Routing, "action", staticmethod(wait_for_other))
    first = QueuedCustomMessage(
        "note", "first", False, None, {"deliverAs": _Routing("nextTurn")}
    )
    held, notices = _route(first)
    assert isinstance(held, NextTurnMessages)
    runtime = held._runtime

    def drain() -> None:
        route_queued(runtime, notices.append, "command", held)

    paused = threading.Thread(target=drain)
    paused.start()
    assert comparing.wait(5)
    runtime.custom_outbox.append(_note("second"))
    drain()
    # The first message is still being settled: the second waits behind it.
    assert paused.is_alive() and held.peek() == ()
    other_done.set()
    paused.join(5)
    assert not paused.is_alive()
    assert [record.content for record in held.peek()] == ["first", "second"]


@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError, GeneratorExit])
def test_a_message_whose_values_raise_drops_only_itself(monkeypatch, error) -> None:
    from pipy_harness.native.extension_types import QueuedCustomMessage
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    def fail() -> None:
        raise error("extension value")

    monkeypatch.setattr(_Routing, "action", staticmethod(fail))
    raising = QueuedCustomMessage(
        "note", "raising", False, None, {"deliverAs": _Routing("nextTurn")}
    )
    held, notices = _route(raising, _note("valid"))
    assert isinstance(held, NextTurnMessages)
    route_queued(held._runtime, notices.append, "command", held)
    assert [record.content for record in held.peek()] == ["valid"]
    assert notices == [
        "command: 1 queued message(s) dropped (a durable session does not deliver them)"
    ]


def test_a_transition_during_a_drain_does_not_hold_back_the_next_session(
    monkeypatch,
) -> None:
    """A message of the outgoing session still being taken neither joins
    the next session nor keeps its messages from the next prompt."""
    import threading

    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    comparing, release = threading.Event(), threading.Event()

    def wait() -> None:
        comparing.set()
        release.wait(5)

    monkeypatch.setattr(_Routing, "action", staticmethod(wait))
    outgoing = QueuedCustomMessage(
        "note", "outgoing", False, None, {"deliverAs": _Routing("nextTurn")}
    )
    held, notices = _route(outgoing)
    assert isinstance(held, NextTurnMessages)
    runtime = held._runtime

    def drain() -> None:
        route_queued(runtime, notices.append, "command", held)

    paused = threading.Thread(target=drain)
    paused.start()
    assert comparing.wait(5)
    held.clear()
    runtime.custom_outbox.append(_note("next"))
    drain()
    assert [record.content for record in held.peek()] == ["next"]
    release.set()
    paused.join(5)
    assert [record.content for record in held.peek()] == ["next"]


class _RaisingText(_Text):
    __slots__ = ()

    def __len__(self) -> int:
        raise RuntimeError("extension value")


def test_content_that_is_no_plain_string_is_refused_before_it_is_built() -> None:
    """A string subclass is refused by its type: building its record would
    run its extension code (here ``__len__`` raising)."""
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    held, notices = _route(_note(_RaisingText("raising")), _note("valid"))
    assert isinstance(held, NextTurnMessages)
    route_queued(held._runtime, notices.append, "command", held)
    assert [record.content for record in held.peek()] == ["valid"]
    assert notices == [
        "command: 1 next-turn message(s) dropped (a durable store cannot "
        "keep them exactly)"
    ]


class _Renderer:
    """A renderer whose setup (its signature) fails before it runs."""

    error: type[BaseException] = RuntimeError

    def __call__(self, data: object) -> str:
        return "never"

    @property
    def __signature__(self) -> object:
        raise self.error("renderer setup")


@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError, GeneratorExit])
def test_a_renderer_failing_in_its_setup_renders_its_error_line(
    monkeypatch, error
) -> None:
    """The notice and the editor draw through ``render_extension_message``:
    a renderer whose signature raises renders the error line, as one whose
    call raises does, and the notices after it are shown."""
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    monkeypatch.setattr(_Renderer, "error", error)
    held, notices = _route(_note("first", display=True), _note("second", display=True))
    assert isinstance(held, NextTurnMessages)
    renderers: dict[str, object] = {"note": SimpleNamespace(renderer=_Renderer())}
    held._runtime.message_renderers = renderers  # type: ignore[misc,assignment]
    route_queued(held._runtime, notices.append, "command", held)
    assert len(notices) == 2
    assert all(notice.startswith("note:\nrender error") for notice in notices)


def test_a_payload_failing_to_copy_renders_its_error_line(monkeypatch) -> None:
    """Copying the payload for the renderer is guarded as its call is (deep
    details may exhaust the recursion there)."""
    from pipy_harness.native.extensions import custom_payloads
    from pipy_harness.ordinary_messages import NextTurnMessages, route_queued

    def fail(data: object) -> object:
        raise RecursionError("deep details")

    monkeypatch.setattr(custom_payloads, "_copy_custom_entry_data", fail)
    held, notices = _route(_note("first", display=True), _note("second", display=True))
    assert isinstance(held, NextTurnMessages)
    renderers: dict[str, object] = {
        "note": SimpleNamespace(renderer=lambda data: "never")
    }
    held._runtime.message_renderers = renderers  # type: ignore[misc,assignment]
    route_queued(held._runtime, notices.append, "command", held)
    assert len(notices) == 2
    assert all(notice.startswith("note:\nrender error") for notice in notices)
