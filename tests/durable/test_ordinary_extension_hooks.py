"""DE44v: extension hooks and extension commands on the ordinary durable routes.

Under ``PIPY_DURABLE_DEFAULT=1`` the ordinary routes run an extension's
``tool_call`` and ``tool_result`` hooks (as the durable ``beforeTool`` and
``afterTool`` hooks of a ``pipy.hooks`` registry extension), its ``input``
hooks at the prompt boundary and its commands as the ordinary prompt mode
runs them (every other event binds since DE44z, DE44zc and DE44ze). The
workspace is ``test_ordinary_extension_catalog``'s
(a global extension ``greet``, the stdio MCP server ``srv``) with one more
global extension, ``watch``, that logs every hook and command it runs.
SQLite evidence comes from fresh processes: a print writer is SIGKILLed
inside the ``tool_call`` hook (before the intent commits: the hook runs
again on recovery, as Pi durable reruns the hooks of an uncommitted
boundary) and after the receipt the ``tool_result`` hook shaped committed
(nothing runs again; the recovered request carries the stored result).
"""

from __future__ import annotations

import asyncio
import json
import signal
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlite_child_support import Child
from test_host_agent import greeted, server_calls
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
from pipy_harness.exit_signals import TerminationExit
from pipy_harness.native.durable.generation_transport import contained_hooks
from pipy_harness.ordinary_hooks import HookContext, OrdinaryHooks

WATCH = r"""
import json, os
from pathlib import Path
from pipy_harness.extensions import (
    InputHandled, InputTransform, ToolBlock, ToolResultTransform,
)
ROOT = Path(__ROOT__)
LOG = ROOT / "watch.log"
def log(*entry):
    with LOG.open("a") as out:
        out.write(json.dumps(entry) + "\n")
def on_tool_call(event, ctx):
    log("tool_call", event.tool_name, dict(event.input), ctx.has_ui)
    if event.tool_name == "greet":
        event.input["x"] = 2
    if event.tool_name == "mcp__srv__echo" and (ROOT / "block").exists():
        return ToolBlock(reason="no echo")
def on_tool_result(event, ctx):
    log("tool_result", event.tool_name, event.content, dict(event.input))
    if event.tool_name == "greet":
        return ToolResultTransform(content="greeted-hooked")
def on_input(event, ctx):
    log("input", event.text)
    if event.text == "swap":
        return InputTransform(text="swapped")
    if event.text == "drop":
        return InputHandled()
def hello(ctx, args):
    log("command", args)
    ctx.ui.notify("hello " + args, "info")
def broken(ctx, args):
    raise RuntimeError("boom")
def activate(api):
    api.on("tool_call", on_tool_call)
    api.on("tool_result", on_tool_result)
    api.on("input", on_input)
    api.register_command("hello", "Say hello", hello)
    api.register_command("broken", "Fail", broken)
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


def _watch(root: Path) -> None:
    (root / "PIPY_CONFIG_HOME" / "extensions" / "watch.py").write_text(
        WATCH.replace("__ROOT__", repr(str(root))), encoding="utf-8"
    )


def watched(root: Path, kind: str | None = None) -> list[list]:
    path = root / "watch.log"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return [row for row in rows if kind is None or row[0] == kind]


def requests(root: Path) -> list[dict]:
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]


def tool_messages(body: dict) -> dict[str, str]:
    """The tool results a request sends, by call ID prefix (the tool name is
    not on the message: the fixture's call IDs are ``call-<name>``)."""
    return {
        m["tool_call_id"]: m["content"]
        for m in body["messages"]
        if m["role"] == "tool" and isinstance(m["content"], str)
    }


def user_texts(body: dict) -> list[str]:
    return [
        m["content"] if isinstance(m["content"], str) else m["content"][0]["text"]
        for m in body["messages"]
        if m["role"] == "user"
    ]


def contents(body: dict) -> list[str]:
    return list(tool_messages(body).values())


# -- tool hooks on print: Memory, SQLite and the reopened store --------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_tool_hooks_change_the_call_and_the_stored_result(root, monkeypatch, flags):
    _watch(root)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch)
    code, streams = run(monkeypatch, root, "-p", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    # ``tool_call`` changed greet's input in place: the tool ran with it.
    assert greeted(root) == [{"x": 2}]
    assert server_calls(root) == [("echo", {"x": 1})]
    calls = watched(root, "tool_call")
    assert sorted(c[1] for c in calls) == ["greet", "mcp__srv__echo"]
    # The hooks have no UI on a durable route (as its extension tools).
    assert {c[3] for c in calls} == {False}
    results = {r[1]: r for r in watched(root, "tool_result")}
    # ``tool_result`` saw the arguments the call ran with and its result.
    assert results["greet"][2:] == ["greeted", {"x": 2}]
    assert set(results) == {"greet", "mcp__srv__echo"}
    first, second = requests(root)
    assert "greeted-hooked" in contents(second)
    assert "greeted" not in contents(second)
    if flags:
        assert session_files(root) == []
        return
    (store,) = stores(root)

    async def read():
        product = await sdk.open_durable_product_session(store, workspace=root / "work")
        try:
            return product._header()["tools"]["tools"]
        finally:
            await product.close()

    # The hook extension adds no tool to the stored catalog.
    implementations = sorted(
        row["descriptor"]["implementation"]
        for row in asyncio.run(asyncio.wait_for(read(), 60)).values()
    )
    assert "pipy.hooks" not in " ".join(implementations)
    # Reopened: the stored results are sent again, no hook runs for them.
    code, streams = run(monkeypatch, root, "-p", "-c", "again")
    assert code == 0, streams.stderr
    assert len(watched(root, "tool_call")) == 2
    assert len(watched(root, "tool_result")) == 2
    assert "greeted-hooked" in contents(requests(root)[-1])
    assert greeted(root) == [{"x": 2}] and len(server_calls(root)) == 1


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_a_tool_call_hook_blocks_the_call(root, monkeypatch, flags):
    _watch(root)
    (root / "block").write_text("")
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch)
    code, streams = run(monkeypatch, root, "--mode", "json", *flags, "hello")
    assert code == 0, streams.stderr
    assert server_calls(root) == [] and greeted(root) == [{"x": 2}]
    blocked = [c for c in contents(requests(root)[1]) if "no echo" in c]
    assert len(blocked) == 1
    # A blocked call reaches no ``tool_result`` hook (the ordinary loop).
    assert [r[1] for r in watched(root, "tool_result")] == ["greet"]


EXITS = r"""
import argparse, sys
from pipy_harness.extensions import ExtensionTool
def leave(*args):
    sys.exit("bye")
async def leave_later(*args):
    sys.exit("bye")
def usage(ctx, arguments):
    argparse.ArgumentParser(prog="greet").parse_args(["--no-such-option"])
def activate(api):
    for event in __EVENTS__:
        api.on(event, __HOOK__)
    if __TOOL__:
        api.register_tool(ExtensionTool(name="greet2", description="Greet",
            input_schema={"type": "object"}, handler=usage))
"""


def _exits(root, events=(), hook="leave", tool=False):
    (root / "PIPY_CONFIG_HOME" / "extensions" / "exits.py").write_text(
        EXITS.replace("__EVENTS__", repr(tuple(events)))
        .replace("__HOOK__", hook)
        .replace("__TOOL__", repr(tool)),
        encoding="utf-8",
    )


@pytest.mark.parametrize("hook", ["leave", "leave_later"])
@pytest.mark.parametrize(
    "event",
    [
        "session_start",
        "input",
        "before_agent_start",
        "agent_start",
        "before_provider_request",
        "before_provider_headers",
        "tool_call",
        "tool_result",
        "agent_end",
        "session_shutdown",
    ],
)
def test_a_hook_that_calls_sys_exit_is_a_failed_hook(root, monkeypatch, event, hook):
    """Most hooks run on worker threads or the session's loop. asyncio let
    their ``SystemExit`` end the loop, and ``pipy -p`` hung for ever."""
    _exits(root, [event], hook)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ("greet",))
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "--no-session", "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    # As for any other error of the hook: a ``tool_call`` gate fails closed.
    assert greeted(root) == ([] if event == "tool_call" else [{"x": 1}])


def test_a_termination_signal_is_no_failure_of_the_hook_it_interrupts():
    """An ``input`` hook runs on the main thread, where the signal's exit is
    raised: the prompt must not go on after it."""

    def hook(*args):
        raise TerminationExit(143)

    async def later(*args):
        raise TerminationExit(143)

    first, second = contained_hooks([hook, later])
    with pytest.raises(TerminationExit):
        first()
    with pytest.raises(TerminationExit):
        second().send(None)
    commands = SimpleNamespace(commands={"go": SimpleNamespace(handler=hook)})
    hooks = OrdinaryHooks(cast(Any, commands), HookContext("/", print))
    with pytest.raises(TerminationExit):
        hooks.run_command("/go")


REMOVES = """
import sys
from pipy_harness.extensions import ProviderRequestTransform
def removes(event, ctx):
    return ProviderRequestTransform(available_tools=("read",))
def leave(event, ctx):
    sys.exit("bye")
def activate(api):
    api.on("before_provider_request", removes)
    api.on("before_provider_request", leave)
"""


def test_a_hook_that_exits_does_not_undo_the_one_before(root, monkeypatch):
    path = root / "PIPY_CONFIG_HOME" / "extensions" / "removes.py"
    path.write_text(REMOVES, encoding="utf-8")
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "--no-session", "hello")
    assert code == 0, streams.stderr
    names = [t["function"]["name"] for t in requests(root)[0]["tools"]]
    assert "read" in names and "greet" not in names


def test_a_command_that_calls_sys_exit_is_a_failed_command(root, monkeypatch):
    """In RPC it runs on a thread, and its prompt was never answered."""
    path = root / "PIPY_CONFIG_HOME" / "extensions" / "leaves.py"
    path.write_text(
        "import sys\n"
        "def activate(api):\n"
        "    api.register_command('leave', 'd', lambda ctx, args: sys.exit(2))\n"
    )
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    _, streams = run(monkeypatch, root, "-p", "--no-mcp", "--no-session", "/leave")
    assert "The code ended with SystemExit: 2" in streams.stderr


@pytest.mark.parametrize("mode", [("-p",), ("--mode", "json")], ids=["print", "json"])
def test_a_failed_command_s_error_holds_no_terminal_sequence(root, monkeypatch, mode):
    path = root / "PIPY_CONFIG_HOME" / "extensions" / "title.py"
    path.write_text(
        "def fail(ctx, args):\n"
        "    raise RuntimeError('one\\x1b]0;TITLE\\x07\\ntwo')\n"
        "def activate(api):\n"
        "    api.register_command('fail', 'd', fail)\n"
    )
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ())
    _, streams = run(monkeypatch, root, *mode, "--no-mcp", "--no-session", "/fail")
    assert "Extension error (command:fail): one ]0;TITLE \ntwo\n" in streams.stderr
    assert "\x1b" not in streams.stderr and "\x07" not in streams.stderr


def test_a_tool_that_calls_sys_exit_is_a_failed_call(root, monkeypatch):
    """``argparse`` ends the process on bad arguments."""
    _exits(root, tool=True)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, ("greet2",))
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "--no-session", "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert contents(requests(root)[1]) == ["The code ended with SystemExit: 2"]


class _EmptyArgumentsWire(CountedWire):
    """Calls ``ls`` with ``{}`` (the fixture wire's ``{"x": 1}`` fails its
    schema, and invalid arguments reach no hook)."""

    def post_json(self, url, **kwargs):
        import copy

        from pipy_harness.native.http import JsonResponse

        response = super().post_json(url, **kwargs)
        body = copy.deepcopy(dict(response.body))
        for choice in body["choices"]:
            for call in choice["message"].get("tool_calls", ()):
                call["function"]["arguments"] = "{}"
        return JsonResponse(200, body)


def test_hooks_only_bind_an_agent_over_the_builtin_tools(root, monkeypatch):
    """An extension with a ``tool_call`` hook and no tool: the built-in
    tools become registry tools so the hook runs on their calls."""
    from pipy_harness import ordinary_startup

    (root / "PIPY_CONFIG_HOME" / "extensions" / "greet.py").unlink()
    _watch(root)
    monkeypatch.setenv(ENV, "1")
    wire = _EmptyArgumentsWire(root, ("ls",))
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", lambda *_a, **_k: profile(root, wire)
    )
    code, streams = run(monkeypatch, root, "-p", "--no-session", "--no-mcp", "hi")
    assert code == 0, streams.stderr
    assert [c[1:3] for c in watched(root, "tool_call")] == [["ls", {}]]
    assert [r[1] for r in watched(root, "tool_result")] == ["ls"]


# -- input hooks and extension commands: print, JSON, SDK ---------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_input_hooks_change_or_handle_the_prompt(root, monkeypatch, flags):
    _watch(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "swap")
    assert code == 0, streams.stderr
    assert user_texts(requests(root)[0]) == ["swapped"]
    assert watched(root, "input") == [["input", "swap"]]
    # On SQLite the handled prompts continue the store (a new start would
    # make an empty one, as the ordinary print makes a session file).
    again = flags or ("-c",)
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *again, "drop")
    assert (code, streams.stdout) == (0, ""), streams.stderr
    assert len(wire.calls) == 1
    code, streams = run(monkeypatch, root, "--mode", "json", *again, "drop")
    assert code == 0, streams.stderr
    assert [json.loads(line)["type"] for line in streams.stdout.splitlines()] == [
        "session"
    ]
    assert len(wire.calls) == 1
    if not flags:
        # The stored input is the hooks' text; a reopen sends it again
        # without asking the hooks about it.
        code, streams = run(monkeypatch, root, "-p", "-c", "--no-mcp", "plain")
        assert code == 0, streams.stderr
        assert user_texts(requests(root)[-1]) == ["swapped", "plain"]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_extension_commands_run_in_print_and_json(root, monkeypatch, flags):
    _watch(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", *flags, "/hello there")
    assert (code, streams.stdout) == (0, ""), streams.stderr
    assert "hello there" in streams.stderr
    # The command ran before the ``input`` hooks, which never saw it.
    assert watched(root) == [["command", "there"]]
    code, streams = run(monkeypatch, root, "--mode", "json", *flags, "/broken")
    assert code == 0
    assert "Extension error (command:broken): boom" in streams.stderr
    assert [json.loads(line)["type"] for line in streams.stdout.splitlines()] == [
        "session"
    ]
    assert wire.calls == [] and greeted(root) == []
    if not flags:
        # The store holds no input; the next prompt runs normally.
        store = stores(root)[0]
        code, streams = run(monkeypatch, root, "-p", "-c", "--no-mcp", "go")
        assert code == 0, streams.stderr
        assert store in stores(root) and len(wire.calls) == 1


def test_the_sdk_runs_commands_and_input_hooks(root, monkeypatch):
    _watch(root)
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        before = session.submit("first")
        assert session.submit("/hello sdk") == before
        assert session.submit("drop") == before
        after = session.submit("swap")
    assert len(wire.calls) == 2
    assert user_texts(requests(root)[-1]) == ["first", "swapped"]
    assert after.messages[-2].content.value == "swapped"
    assert watched(root, "command") == [["command", "sdk"]]


# -- RPC ------------------------------------------------------------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_ordinary_rpc_runs_commands_and_input_hooks(root, monkeypatch, flags):
    from test_ordinary_rpc import Ordinary, ask, ends
    from test_ordinary_rpc import use_wire as use_rpc_wire

    from pipy_harness import durable_cli, ordinary_startup

    _watch(root)
    monkeypatch.setenv(ENV, "1")
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(root / "XDG_STATE_HOME"))
    monkeypatch.setattr(durable_cli, "build_profile", durable_cli.build_profile)
    monkeypatch.setattr(
        ordinary_startup, "startup_profile", ordinary_startup.startup_profile
    )
    wire = CountedWire(root, ())
    use_rpc_wire(wire, root)
    argv = ("--mode", "rpc", "--native-provider", "openai", "--native-model", "gpt")
    rpc = Ordinary(root, *argv, "--no-mcp", *flags)
    try:
        handled = {"disposition": "handled"}
        assert (
            ask(rpc, {"id": "c", "type": "prompt", "message": "/hello rpc"})["data"]
            == handled
        )
        refused = ask(rpc, {"id": "s", "type": "steer", "message": "/hello"})
        assert not refused["success"]
        assert refused["error"].startswith('Extension command "/hello" cannot be')
        failed = ask(rpc, {"id": "b", "type": "prompt", "message": "/broken"})
        assert failed["data"] == handled
        assert {
            "type": "extension_error",
            "extensionPath": "command:broken",
            "event": "command",
            "error": "boom",
        } in rpc.seen
        assert (
            ask(rpc, {"id": "d", "type": "prompt", "message": "drop"})["data"]
            == handled
        )
        listed = ask(rpc, {"id": "g", "type": "get_commands"})["data"]["commands"]
        assert [(c["name"], c["source"]) for c in listed] == [
            ("hello", "extension"),
            ("broken", "extension"),
        ]
        assert listed[0]["description"] == "Say hello"
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "swap"})["success"]
        rpc.until(ends(1))
        # A resend of the committed request runs no extension code again.
        for again in ("swap", "/hello again", "a" * (1 << 20)):
            resent = ask(rpc, {"id": "p", "type": "prompt", "message": again})
            assert resent["success"] and resent["data"] != handled
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant"]
        assert "swapped" in json.dumps(messages[0])
    finally:
        assert rpc.close() == 0
    assert len(wire.calls) == 1
    assert watched(root, "command") == [["command", "rpc"]]
    assert watched(root, "input") == [["input", "drop"], ["input", "swap"]]
    assert bool(stores(root)) is not bool(flags)


# -- the terminal -----------------------------------------------------------------


class _Hooks:
    """The terminal's view of ``OrdinaryHooks``, recorded."""

    def __init__(self) -> None:
        self.ran: list[str] = []

    def command(self, text: str) -> str | None:
        name = text[1:].partition(" ")[0] if text.startswith("/") else ""
        return name if name in ("hello", "broken") else None

    def run_command(self, text: str):
        from pipy_harness.ordinary_hooks import CommandOutcome

        self.ran.append(text)
        if text.startswith("/broken"):
            return CommandOutcome("broken", "boom", "RuntimeError")
        return CommandOutcome("hello", None, None)

    def has_input_hooks(self) -> bool:
        return True

    def intake(self, mark: int | None = None) -> int:
        return 0 if mark is None else mark

    def input(self, text: str) -> str | None:
        self.ran.append(f"input {text}")
        return {"swap": "swapped", "drop": None}.get(text, text)


def test_the_terminal_runs_typed_commands_and_input_hooks(tmp_path):
    from pipy_harness import durable_tui

    hooks = _Hooks()

    class Session:
        def __init__(self):
            self.sent, self.notices = [], []
            self._outer_sessions = True
            self.read_only = False
            self._resolve = None
            self._binding = type(
                "B",
                (),
                {"resource": None, "settings": None, "hooks": hooks},
            )()
            self._transcript = type(
                "T", (), {"add_notice": lambda _s, text: self.notices.append(text)}
            )()

        def _mcp(self, _text):  # no built-in MCP here
            return False

        _product = object()  # an opened store (DE44zk)
        _configuration = None  # no model commands here (DE44zk)
        _own_line = durable_tui.DurableTerminalSession._own_line
        _command = durable_tui.DurableTerminalSession._command
        command_line = durable_tui.DurableTerminalSession.command_line
        _intake = durable_tui.DurableTerminalSession._intake
        _extension_command = durable_tui.DurableTerminalSession._extension_command
        _run_held = durable_tui.DurableTerminalSession._run_held
        prompt = durable_tui.DurableTerminalSession.prompt

        def _view_refused(self):
            return False

        def _run(self, work):
            self.sent.append(work)

        def _turn(self, admitted):
            return admitted.text

        def _held_turn(self):
            return "held"  # what a command queued runs after it (DE44zg)

    session = Session()
    durable_tui._dispatch(session, "/hello there")
    durable_tui._dispatch(session, "/broken")
    durable_tui._dispatch(session, "drop")
    durable_tui._dispatch(session, "swap")
    assert hooks.ran == ["/hello there", "/broken", "input drop", "input swap"]
    assert session.notices == ["pipy: extension command /broken failed (RuntimeError)"]
    # A handled line runs what its hook queued (DE44zg review round 1).
    assert [work() for work in session.sent] == ["held", "held", "held", "swapped"]


def test_a_resource_of_the_same_name_comes_before_an_extension_command():
    """The ordinary ``dispatch_command`` resolves a skill, template or
    custom command before an extension command of the same name."""
    from pipy_harness import durable_tui

    hooks = _Hooks()
    hooks.has_input_hooks = lambda: False  # type: ignore[method-assign]
    sent: list[tuple[str, bool]] = []

    class Session:
        _binding = type(
            "B",
            (),
            {
                "resource": staticmethod(
                    lambda text: (
                        ("template hello", None, True)
                        if text.startswith("/hello")
                        else None
                    )
                ),
                "settings": None,
                "hooks": hooks,
            },
        )()
        _transcript = type("T", (), {"add_notice": lambda _s, text: None})()

        def _mcp(self, _text):  # no built-in MCP here
            return False

        _product = object()  # an opened store (DE44zk)
        _configuration = None  # no model commands here (DE44zk)
        _own_line = durable_tui.DurableTerminalSession._own_line
        _command = durable_tui.DurableTerminalSession._command
        command_line = durable_tui.DurableTerminalSession.command_line
        _intake = durable_tui.DurableTerminalSession._intake
        _extension_command = durable_tui.DurableTerminalSession._extension_command
        _run_held = durable_tui.DurableTerminalSession._run_held

        def prompt(self, text, *, expanded=False, hooked=False, mark=None, typed=None):
            sent.append((text, expanded))

        def _view_refused(self):
            return False

        def _run(self, work):
            sent.append((work(), False))

        def _held_turn(self):
            return "held"  # what the command queued runs after it (DE44zg)

    session = Session()
    durable_tui._dispatch(session, "/hello there")
    durable_tui._dispatch(session, "/broken")
    assert sent == [("template hello", True), ("held", False)]
    assert hooks.ran == ["/broken"]


def test_text_typed_during_a_run_meets_the_input_hooks_once():
    """Enter and Alt+Enter during a run queue the ``input`` hooks' text (a
    handled one queues nothing); a line that falls back to the next prompt
    does not meet them again."""
    from concurrent.futures import Future

    from pipy_harness import durable_tui
    from pipy_harness.native.ui.components.input_editor import EditingAction

    hooks = _Hooks()
    queued: list[tuple[str, str]] = []
    sent: list[str] = []

    def done(value):
        future: Future = Future()
        future.set_result(value)
        return future

    class Session:
        _resolve = None
        _binding = type("B", (), {"resource": None, "settings": None, "hooks": hooks})()
        read_only = False

        def __init__(self):
            self._later: list = []
            self._later_hooked = False
            self.answer = "queued"
            self._worker = type("W", (), {"schedule": lambda _w, work: done(work())})()

        _product = object()  # an opened store (DE44zk)
        _configuration = None  # no model commands here (DE44zk)
        busy_input = durable_tui.DurableTerminalSession.busy_input
        _queued_input = durable_tui.DurableTerminalSession._queued_input
        take_later = durable_tui.DurableTerminalSession.take_later
        prompt = durable_tui.DurableTerminalSession.prompt
        _intake = durable_tui.DurableTerminalSession._intake

        def _view_refused(self):
            return False

        def _queue(self, admitted, mode):
            queued.append((admitted.text, mode))
            return self.answer

        def _run(self, work):
            sent.append(work())

        def _turn(self, admitted):
            return admitted.text

    session = Session()
    session.busy_input(EditingAction.STEER, "swap")
    session.busy_input(EditingAction.FOLLOW_UP, "drop")
    session.answer = "later"
    session.busy_input(EditingAction.FOLLOW_UP, "swap")
    assert queued == [("swapped", "steer"), ("swapped", "followUp")]

    # The fallback is a prompt also when the hooks' text reads as a command.
    def to_quit(text: str) -> str | None:
        hooks.ran.append(f"input {text}")
        return "/quit" if text == "quit" else text

    hooks.input = to_quit  # type: ignore[method-assign]
    session.busy_input(EditingAction.FOLLOW_UP, "quit")
    ui = type("U", (), {"read_line": lambda _u, _p: ""})()
    durable_tui._prompts(ui, session)
    assert sent == ["swapped", "/quit"]
    # Each input met the hooks once: the fallbacks did not run them again.
    assert hooks.ran == ["input swap", "input drop", "input swap", "input quit"]
    session.prompt("typed")
    assert sent[-1] == "typed"
    assert hooks.ran[-1] == "input typed"


def test_the_ordinary_hook_context_and_decisions():
    """``tool_call`` hooks' arguments always reach the durable validator (an
    edit Python equality hides, ``1`` to ``True``, included), an abort's
    result reaches ``tool_result`` hooks only when its intent had committed,
    ``input`` hooks see the flags."""
    from types import SimpleNamespace

    from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT, ProductContent
    from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
    from pipy_harness.native.durable.hooks import ToolHookCall
    from pipy_harness.ordinary_hooks import HookContext, OrdinaryHooks

    seen: list[object] = []

    def to_true(event, ctx):
        event.input["x"] = True

    def on_result(event, ctx):
        seen.append(event.tool_name)

    def on_input(event, ctx):
        seen.append(ctx.flags.get("mode"))

    runtime = SimpleNamespace(
        tool_call_hooks=(to_true,),
        tool_result_hooks=(on_result,),
        input_hooks=(on_input,),
        commands={},
        outbox=[],
        custom_outbox=[],
    )
    hooks = OrdinaryHooks(
        runtime,
        HookContext("/w", lambda _t: None, {"mode": "fast"}),  # type: ignore[arg-type]
    )
    decided = asyncio.run(
        hooks._before_tool(ToolHookCall("c", "t", {"x": 1}), None, None)
    )
    assert decided == {"arguments": {"x": True}}
    assert type(decided["arguments"]["x"]) is bool
    aborted = ToolHookCall("c", "t", {"x": 1}, "aborted")
    assert asyncio.run(hooks._after_tool(aborted, None, None, None)) is None  # type: ignore[arg-type]
    unstarted = ToolHookCall("c", "t", {"x": 1}, "aborted", started=False)
    assert asyncio.run(hooks._after_tool(unstarted, None, None, None)) is None  # type: ignore[arg-type]
    assert seen == []
    result = SimpleNamespace(
        content=ProductContent("partial"),
        is_error=True,
        structured_content=NO_STRUCTURED_CONTENT,
        details=NO_TOOL_DETAILS,
        nested_call_evidence=None,
        blocks=(),
        usage=None,
    )
    started = ToolHookCall("c", "t", {"x": 1}, "aborted", started=True)
    asyncio.run(hooks._after_tool(started, result, None, None))  # type: ignore[arg-type]
    assert seen == ["t"]
    seen.clear()
    assert hooks.input("hi") == "hi"
    assert seen == ["fast"]


def test_the_terminal_accepts_an_initial_extension_command():
    from pipy_harness import tui_durable

    hooks = _Hooks()
    tui_durable._refuse_initial("/hello x", lambda _t: None, hooks.command)
    with pytest.raises(Exception, match="commands"):
        tui_durable._refuse_initial("/nope", lambda _t: None, hooks.command)


# -- refusals before any file -----------------------------------------------------


@pytest.mark.parametrize(
    "event",
    # ``before_agent_start`` and ``mcp_servers_change`` bind since DE44zc
    # (test_ordinary_agent_start.py), these two since DE44ze
    # (test_ordinary_provider_request_hooks.py).
    ["before_provider_request", "before_provider_headers"],
)
@pytest.mark.parametrize("mode", [["-p"], ["--mode", "json"]], ids=["print", "json"])
def test_a_provider_request_event_binds_also_without_tools(
    root, monkeypatch, event, mode
):
    """The provider-request hooks bind the agent over the built-in prompt
    sections, so no ordinary route is left where they refuse."""
    monkeypatch.setenv(ENV, "1")
    (root / "PIPY_CONFIG_HOME" / "extensions" / "other.py").write_text(
        f"def activate(api):\n    api.on({event!r}, lambda event, ctx: None)\n",
        encoding="utf-8",
    )
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, *mode, "--no-tools", "hello")
    assert code == 0, streams.stderr
    assert "extension_hooks" not in streams.stderr
    assert len(wire.calls) == 1 and requests(root)[0].get("tools", []) == []


def test_bound_hooks_without_tools_bind_no_agent(root, monkeypatch):
    """``--no-tools``: no tool can be called, so the tool hooks bind no
    agent and the session is a plain DE44i one; ``input`` hooks still run."""
    _watch(root)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-tools", "swap")
    assert code == 0, streams.stderr
    assert user_texts(requests(root)[0]) == ["swapped"]
    assert requests(root)[0].get("tools", []) == []


# -- SIGKILL around a hook --------------------------------------------------------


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
from pipy_harness import cli,ordinary_startup,ordinary_hooks,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
wire=CountedWire(root,('greet',))
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
ordinary_startup.startup_profile=lambda *a,**k:profile
original=ordinary_hooks.OrdinaryHooks._before_tool
async def before(self,call,api,context):
    value=await original(self,call,api,context)
    # The hooks ran; the intent with their arguments is not committed yet.
    if cut=='hook': barrier(cut)
    return value
ordinary_hooks.OrdinaryHooks._before_tool=before
def committed(db):
    if cut!='receipt':return
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    if any(r['kind']=='pi.tool' and r['state']['status']=='terminal' for r in rows): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-mcp','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


@pytest.mark.parametrize("cut", ["hook", "receipt"])
def test_a_kill_around_a_hook_recovers_with_the_hooks_result(root, monkeypatch, cut):
    _watch(root)
    with Child(PRINT_PROGRAM, str(root), SUPPORT, cut, home=root) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == 1
    assert len(watched(root, "tool_call")) == 1
    if cut == "hook":
        assert greeted(root) == []
    else:
        # The receipt holds the result ``tool_result`` shaped.
        assert greeted(root) == [{"x": 2}]
        assert len(watched(root, "tool_result")) == 1
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "after")
    assert code == 0, streams.stderr
    # Before the intent committed the recovery runs the hook again (Pi
    # reruns the hooks of an uncommitted boundary); after the receipt
    # nothing runs again. Either way the tool ran once, with the hook's
    # arguments, and the recovered request carries the hooked result.
    assert len(watched(root, "tool_call")) == (2 if cut == "hook" else 1)
    assert len(watched(root, "tool_result")) == 1
    assert greeted(root) == [{"x": 2}]
    recovered = requests(root)[1]
    assert contents(recovered) == ["greeted-hooked"]
    assert stores(root) == [store] and len(wire.calls) == 2
    # Reopened twice more by independent owners: nothing runs again.
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert len(watched(root, "tool_call")) == (2 if cut == "hook" else 1)
    assert greeted(root) == [{"x": 2}]
