"""DE44g: cross-mode adoption rehearsal on the ordinary entry points.

Evidence, not machinery: with ``PIPY_DURABLE_DEFAULT=1`` set explicitly,
one session is handed between the ordinary entry points (``pipy`` in a
real PTY, ``pipy -p``, ``pipy --mode json``, ``pipy --mode rpc`` and the
ordinary SDK's ``open_product_session``), each mode its own process with a
private HOME, config, theme, sessions root and lock directory. The fixture
wire records every provider request it receives and answers each prompt
with ``answer-for <last word>``; a prompt can be held in flight, where the
test kills or releases it. When a request offers tools (DE44i: the ordinary
routes bind the built-in tools; DE44l: and the configured extension's and
MCP server's tools), the wire first answers with three calls, the built-in
``ls``, the extension tool ``greet`` and the MCP tool ``mcp__srv__echo``,
and answers the prompt after their results, so each mode that sends a
prompt runs one built-in, one extension and one MCP tool call; a held
prompt is held at that second request.

- Fresh store, forward: the TUI creates it and is killed with A in flight;
  print continues A and answers B; RPC holds C with a steered D queued
  while a competing print writer refuses and the read-only viewer sees the
  same messages, queue and keys; RPC is killed there; JSON under the kill
  switch (``0``) recovers C and D mid-recovery and answers E; the ordinary
  SDK answers F; the TUI reopens and answers G.
- Migrated legacy session, reverse (the stage stores the ordinary stops,
  DE44k, and binds the ordinary catalog, DE44l): ``pipy durable migrate``
  activates a native
  tree; the ordinary SDK answers first through the frozen tree's
  path, RPC is killed with B in flight, JSON recovers B, print answers D
  and the TUI paints the imported branch once. The imported branch leads
  the SDK snapshot, RPC ``get_messages`` and both viewers (DE44j); JSON and
  print show no earlier history, as Pi. ``migrate reverse`` exports
  the writes; under ``0`` the ordinary executor continues the tree, under
  ``1`` ``-c`` asks for a choice, and the retained store refuses a writer.

- Settings and resources (DE44m), one case per lifted group: the prompt
  flags of each start reach the next request and the store (print creates,
  JSON continues with other flags, RPC continues with none); the tool
  budget of each start is the store's (print, JSON, RPC); a prompt
  template expands in print and RPC into the stored input; the startup
  resolution (settings defaults, ``--api-key``, ``--models``) serves RPC
  and print, and the key reaches neither the store nor a diagnostic.

DE44h repeats the fresh and the migrated rehearsal with the variable
absent (the released default since the switch): every step the rehearsal
runs under ``1`` runs without the variable, the kill switch steps keep
``0``.

Both: every prompt and answer once in every mode, the same messages, usage
and durable keys, real provider calls counted per prompt (a request cut in
flight is sent again once, DE17), exact store binding, and a private
sentinel kept out of every diagnostic channel, workflow record and lock
file. Where a step stops at a documented DE44a–f limit, the refusal is
asserted and the limit named. Linux and macOS only (POSIX PTY).
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import select
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest
import test_tui_process
from generation_support import Wire
from test_host_agent import FAKE_SERVER, SCHEMA
from test_ordinary_headless import profile as fixture_profile
from test_tui_process import PRELUDE, TuiChild, screen_rows

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.native.durable import ownership
from pipy_harness.native.session_tree import (
    MessageEntry,
    NativeSessionTree,
    default_native_session_dir,
)
from pipy_harness.sdk import (
    DurableProductError,
    create_durable_product_session,
    open_durable_product_session,
    open_durable_viewer,
)

pytestmark = pytest.mark.skipif(
    sys.platform.startswith("win"), reason="POSIX PTY acceptance"
)

SUPPORT = Path(__file__).parent
SRC = SUPPORT.parents[1] / "src"
ENV = "PIPY_DURABLE_DEFAULT"
# The durable policy of this rehearsal: ``1``, or ``None`` for the variable
# absent (DE44h). ``ON`` names it where a step runs under the durable policy.
POLICY: str | None = "1"
ON = "on"
# Private content: it belongs in the store and the export, nowhere else.
SENTINEL = "zq-private-sentinel-7c41"
RPC = [
    "--mode",
    "rpc",
    "--native-provider",
    "openai",
    "--native-model",
    "gpt-test",
    "--no-tools",
]
# DE44i/DE44l: the ordinary default, the built-in tools and the
# configured extension's and MCP server's tools.
TOOLS: list[str] = []
# Each tool round's calls and arguments: one built-in, one extension and
# one MCP tool.
CALLS = {"ls": {"path": "."}, "greet": {"x": 1}, "mcp__srv__echo": {"x": 2}}
RPC_TOOLS = RPC[:-1]

# Every mode's provider and entry point. The wire records each request it
# receives before answering; a held prompt reports ``inflight`` and blocks
# until the test releases or kills the process.
LAUNCH = r"""
import copy, sqlite3, threading
from pathlib import Path
from generation_support import SPEC, Wire, JsonResponse
from pipy_harness import durable_cli, headless_durable
from pipy_harness.sdk import DurableProviderProfile
root = Path(sys.argv[1])
hold = os.environ.get("PIPY_TEST_HOLD")
class Marked(Wire):
    def post_json(self, url, **kwargs):
        body = kwargs["body"]
        with sqlite3.connect(root / "effects.sqlite") as db:
            db.execute("CREATE TABLE IF NOT EXISTS providers (body TEXT)")
            db.execute("INSERT INTO providers VALUES (?)", (json.dumps(body),))
        users = [m for m in body["messages"] if m["role"] == "user"]
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        word = text.split()[-1]
        tool_round = bool(body.get("tools")) and body["messages"][-1]["role"] == "user"
        if word == hold and not tool_round:
            say("inflight", word=word)
            if command() != "release":
                threading.Event().wait()
        offered = {t["function"]["name"] for t in body.get("tools") or ()}
        self.tool_calls = tuple(n for n in CALLS if n in offered) if tool_round else ()
        response = super().post_json(url, **kwargs)
        reply = copy.deepcopy(dict(response.body))
        message = reply["choices"][0]["message"]
        if tool_round:
            message["content"] = ""
            for call in message["tool_calls"]:
                name = call["function"]["name"]
                call["id"] = "call-" + word + "-" + name
                call["function"]["arguments"] = json.dumps(CALLS[name])
        else:
            message["content"] = "answer-for " + word
        return JsonResponse(200, reply)
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=Marked())
def ordinary_profile(args, workspace=None, settings=None, **_k):
    # DE44m: what the ordinary startup resolution handed the profile (a
    # runtime key only as present, never its value).
    with sqlite3.connect(root / "effects.sqlite") as db:
        db.execute("CREATE TABLE IF NOT EXISTS profiles (row TEXT)")
        row = {"provider": args.native_provider, "model": args.native_model,
            "key": bool(getattr(args, "api_key", None)),
            "enabled": settings.get_enabled_models() if settings else None}
        db.execute("INSERT INTO profiles VALUES (?)", (json.dumps(row),))
    return profile
headless_durable.headless_profile = ordinary_profile
durable_cli.build_profile = lambda *a: profile
workspace = Path(os.environ["PIPY_TEST_WORKSPACE"])
argv = json.loads(os.environ["PIPY_TEST_ARGV"])
say("launch")
if argv and argv[0] == "sdk":
    from pipy_harness.sdk import open_product_session
    tools = {} if os.environ.get("PIPY_TEST_NO_TOOLS") else None
    from pipy_harness.sdk import McpOptions
    # The ordinary SDK starts MCP servers only when asked (DE44l).
    mcp = None if tools == {} else McpOptions()
    with open_product_session(workspace=workspace, session_path=Path(argv[1]),
            provider=profile, tools=tools, mcp=mcp) as session:
        assert type(session).__name__ == "DurableBackedProductSession"
        for prompt in argv[2:]:
            result = session.submit(prompt)
            assert result.provider_failure is None, result.provider_failure
        snapshot = session.snapshot()
        say("snapshot",
            messages=[[type(m).__name__, getattr(m.content, "value", "")]
                for m in snapshot.messages],
            usage={"input": snapshot.usage.input_tokens,
                "output": snapshot.usage.output_tokens,
                "cacheRead": snapshot.usage.cache_read_tokens},
            turns=snapshot.user_turn_count)
    raise SystemExit(0)
from pipy_harness.cli import main as cli_main
tail = [] if argv and argv[0] == "durable" else ["--cwd", str(workspace)]
raise SystemExit(cli_main([*argv, *tail]))
"""

PROGRAM = PRELUDE + f"CALLS = {CALLS!r}\n" + LAUNCH


def policy_env(policy: str) -> dict[str, str]:
    """The switch for ``policy`` (``ON``: the rehearsal's durable policy)."""
    value = POLICY if policy == ON else policy
    return {} if value is None else {ENV: value}


def environment(root: Path, policy: str, **extra: str) -> dict[str, str]:
    state = root / "state"
    return {
        "PATH": os.defpath,
        "HOME": str(root / "home"),
        "LC_ALL": "C.UTF-8",
        "PIPY_CONFIG_HOME": str(root / "config"),
        "PIPY_AUTH_DIR": str(root / "home" / "auth"),
        "PIPY_NATIVE_THEME_PATH": str(state / "native-theme.json"),
        "PIPY_NATIVE_SESSIONS_ROOT": str(state),
        "PIPY_SESSION_DIR": str(state / "archive"),
        "PIPY_NATIVE_WRITER_LOCK_DIR": str(root / "locks"),
        **policy_env(policy),
        **extra,
    }


class Mode:
    """One ordinary entry point in its own process over plain pipes, with
    the PTY harness's event and command channels."""

    def __init__(
        self,
        root: Path,
        workspace: Path,
        argv: list[str],
        *,
        policy: str = ON,
        stdin: str = "",
        **extra: str,
    ) -> None:
        events_r, events_w = os.pipe()
        commands_r, self.commands = os.pipe()
        env = environment(
            root,
            policy,
            PIPY_TEST_EVENT_FD=str(events_w),
            PIPY_TEST_COMMAND_FD=str(commands_r),
            PIPY_TEST_ARGV=json.dumps(argv),
            PIPY_TEST_WORKSPACE=str(workspace),
            **extra,
        )
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-c", PROGRAM, str(root), str(SUPPORT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=root,
            pass_fds=(events_w, commands_r),
            start_new_session=True,
        )
        os.close(events_w)
        os.close(commands_r)
        self.events = events_r
        self._pending = b""
        self._lines = b""
        self.records: list[dict] = []
        if stdin:
            self.send(stdin)

    def send(self, text: str) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(text.encode())
        self.process.stdin.flush()

    def ask(self, command: dict) -> dict:
        """One RPC command and its response."""
        self.send(json.dumps(command) + "\n")
        return self.record(
            lambda r: r.get("id") == command["id"] and r.get("type") == "response"
        )

    def record(self, predicate, timeout: float = 60) -> dict:
        """RPC stdout records until ``predicate`` matches one."""
        assert self.process.stdout is not None
        deadline = time.monotonic() + timeout
        fd = self.process.stdout.fileno()
        while True:
            while b"\n" in self._lines:
                line, self._lines = self._lines.split(b"\n", 1)
                record = json.loads(line)
                self.records.append(record)
                if predicate(record):
                    return record
            remaining = deadline - time.monotonic()
            ready = select.select([fd], [], [], max(remaining, 0))[0]
            chunk = os.read(fd, 65536) if ready else b""
            if not chunk:
                raise AssertionError(f"no matching record: {self.records[-5:]}")
            self._lines += chunk

    def event(self, timeout: float = 60) -> dict:
        deadline = time.monotonic() + timeout
        while b"\n" not in self._pending:
            remaining = deadline - time.monotonic()
            ready = select.select([self.events], [], [], max(remaining, 0))[0]
            chunk = os.read(self.events, 65536) if ready else b""
            if not chunk:
                raise AssertionError("no child event")
            self._pending += chunk
        line, self._pending = self._pending.split(b"\n", 1)
        return json.loads(line)

    def release(self) -> None:
        os.write(self.commands, b"release\n")

    def finish(self, timeout: float = 60) -> tuple[int, str, str]:
        """Close stdin and collect the exit status and both streams."""
        out, err = self.process.communicate(timeout=timeout)
        out = self._lines + out
        return self.process.returncode, out.decode(), err.decode()

    def kill(self) -> None:
        os.kill(self.process.pid, signal.SIGKILL)
        assert self.process.wait(timeout=30) == -signal.SIGKILL

    def close(self) -> None:
        if self.process.poll() is None:
            os.kill(self.process.pid, signal.SIGKILL)
        self.process.wait(timeout=30)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                stream.close()
        for fd in (self.commands, self.events):
            try:
                os.close(fd)
            except OSError:
                pass


def run(root: Path, workspace: Path, argv: list[str], **kwargs) -> tuple:
    """One mode to its exit."""
    mode = Mode(root, workspace, argv, **kwargs)
    try:
        assert mode.event()["event"] == "launch"
        return mode.finish()
    finally:
        mode.close()


def tui(
    root: Path,
    workspace: Path,
    argv: list[str],
    policy: str = ON,
    base: list[str] = TOOLS,
    **extra,
):
    return TuiChild(
        PROGRAM,
        root,
        PIPY_TEST_ARGV=json.dumps([*argv, *base]),
        PIPY_TEST_WORKSPACE=str(workspace),
        PIPY_AUTH_DIR=str(root / "home" / "auth"),
        **policy_env(policy),
        **extra,
    )


def requests(root: Path) -> list[str]:
    """The last user word of every provider request received, in order; a
    request after a tool result is marked ``+``."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        bodies = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]
    words = []
    for body in bodies:
        users = [m for m in body["messages"] if m["role"] == "user"]
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        mark = "+" if body["messages"][-1]["role"] == "tool" else ""
        words.append(text.split()[-1] + mark)
    return words


def once(lines: list[str], text: str) -> int:
    found = [i for i, line in enumerate(lines) if text in line]
    assert len(found) == 1, (text, lines)
    return found[0]


def json_runs(out: str) -> list[list[str]]:
    """The message texts of each run in a JSON stream; every run is whole."""
    runs: list[list[str]] = []
    current: list[str] | None = None
    for line in map(json.loads, out.splitlines()):
        if line["type"] == "agent_start":
            assert current is None
            current = []
        elif line["type"] == "agent_end":
            assert current is not None
            runs.append(current)
            current = None
        elif line["type"] == "message_end":
            assert current is not None
            content = line["message"]["content"]
            if not isinstance(content, str):
                content = "".join(p.get("text", "") for p in content)
            if line["message"]["role"] != "toolResult" and content:
                current.append(content)
    assert current is None
    return runs


# Each fixture answer: 20 prompt tokens (4 of them cached) and 10 output
# tokens, in Pi's spelling (input without the cached tokens).
SAMPLE = (16, 10, 4)


def usages(messages: list[dict]) -> list[tuple[int, int, int]]:
    """Each assistant message's usage as (input, output, cacheRead)."""
    return [
        (m["usage"]["input"], m["usage"]["output"], m["usage"]["cacheRead"])
        for m in messages
        if m["role"] == "assistant"
    ]


def json_usages(out: str) -> list[tuple[int, int, int]]:
    ends = [json.loads(line) for line in out.splitlines()]
    return usages([e["message"] for e in ends if e["type"] == "message_end"])


def rpc_texts(messages: list[dict]) -> list[str]:
    """The prompts and answers; a tool round's call and result are left out
    (``tool_results`` counts them)."""
    texts = []
    for message in messages:
        content = message["content"]
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if p["type"] == "text")
        if message["role"] != "toolResult" and content:
            texts.append(str(content))
    return texts


def tool_results(messages: list[dict]) -> list[str]:
    """The text of each tool result."""
    return [
        "".join(p.get("text", "") for p in m["content"])
        for m in messages
        if m["role"] == "toolResult"
    ]


def viewer_texts(store: Path, workspace: Path) -> list[str]:
    """The viewer's messages: a migrated store's imported branch (DE44j),
    then the committed rows."""
    viewer = open_durable_viewer(store, workspace=workspace)
    try:
        imported = [cast(Any, m).content.value for m in viewer.imported_history()]
        decoded = [cast(Any, m.decode()) for m in viewer.completed().messages]
        return imported + [
            m.content.value
            for m in decoded
            if type(m).__name__ != "AgentToolResultMessage" and m.content.value
        ]
    finally:
        viewer.close()


def bucket(root: Path, workspace: Path) -> Path:
    return default_native_session_dir(
        workspace.resolve(), sessions_root=root / "state" / "native-sessions"
    )


def stores(root: Path) -> list[Path]:
    return sorted((root / "state").rglob("*.sqlite"))


def viewer_rpc(root: Path, store: Path, workspace: Path, lines: list[dict]) -> list:
    """``pipy durable rpc --read-only`` with ``lines`` on stdin."""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            f"import sys;sys.path.insert(0,{str(SRC)!r});"
            "from pipy_harness.cli import main;sys.exit(main(sys.argv[1:]))",
            "durable",
            "rpc",
            "--read-only",
            "--store",
            str(store),
            "--workspace",
            str(workspace),
        ],
        input="".join(json.dumps(line) + "\n" for line in lines),
        capture_output=True,
        text=True,
        timeout=60,
        env=environment(root, ON),
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert SENTINEL not in result.stderr
    return [json.loads(x) for x in result.stdout.splitlines()]


def viewer_keys(root: Path, store: Path, workspace: Path) -> list[str]:
    """The durable keys the read-only viewer replays."""
    return [
        r["durableKey"]
        for r in viewer_rpc(root, store, workspace, [])
        if "durableKey" in r
    ]


def assert_live_sidecars(store: Path) -> None:
    """While a writer holds the store, its log (and index) are private."""
    wal = store.with_name(store.name + "-wal")
    for path in (wal, store.with_name(store.name + "-shm")):
        if path == wal or path.exists():
            assert stat.S_IMODE(path.stat().st_mode) == 0o600, path


def assert_private(root: Path, store: Path, *streams: str) -> None:
    """The store is private, and the sentinel (which the store holds, as
    the viewer reads it) reaches no other channel."""
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.parent.stat().st_mode) == 0o700
    for stream in streams:
        assert SENTINEL not in stream
    # The ordinary routes write no workflow archive record; the lock
    # directory (activity markers, routes, fences) and the configuration
    # hold metadata only.
    archive = root / "state" / "archive"
    assert not archive.exists() or not [p for p in archive.rglob("*") if p.is_file()]
    for directory in (root / "locks", root / "config"):
        for path in directory.rglob("*") if directory.exists() else ():
            if path.is_file():
                assert SENTINEL.encode() not in path.read_bytes(), path


def configure(root: Path) -> None:
    """The global configuration every mode reads: one extension (``greet``)
    and one MCP server (``srv`` with the direct tool ``echo``); each records
    its calls under ``root``."""
    config = root / "config"
    scenario = root / "srv-scenario.json"
    scenario.write_text(
        json.dumps(
            {
                "record": str(root / "srv-record.log"),
                "tools": [
                    {"name": "echo", "description": "Echo", "inputSchema": SCHEMA}
                ],
                "onStdinClose": [{"record": "stdin-closed"}, {"exit": 0}],
            }
        )
    )
    entry = {
        "command": sys.executable,
        "args": ["-I", str(FAKE_SERVER), "--scenario", str(scenario)],
        "exposure": "direct",
    }
    (config / "mcp.json").write_text(json.dumps({"mcpServers": {"srv": entry}}))
    (config / "extensions").mkdir()
    (config / "extensions" / "greet.py").write_text(
        "from pathlib import Path\n"
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        f"LOG = Path({str(root / 'greet.log')!r})\n"
        "def greet(ctx, arguments):\n"
        "    with LOG.open('a') as log:\n"
        "        log.write('greet\\n')\n"
        "    return ToolResult('greeted')\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='greet', description='Greet',\n"
        f"        input_schema={SCHEMA!r}, handler=greet))\n",
        encoding="utf-8",
    )


def extension_calls(root: Path) -> dict[str, int]:
    """How often the extension tool and the MCP tool ran."""
    log = root / "greet.log"
    record = root / "srv-record.log"
    received = [
        json.loads(line).get("received") or {}
        for line in (record.read_text().splitlines() if record.exists() else ())
    ]
    return {
        "greet": len(log.read_text().splitlines()) if log.exists() else 0,
        "echo": len([m for m in received if m.get("method") == "tools/call"]),
    }


def calls(count: int) -> dict[str, int]:
    return {"greet": count, "echo": count}


@pytest.fixture
def rehearsal(request, tmp_path, monkeypatch):
    """The rehearsal's root and workspace; an indirect parameter is its
    durable policy (``1`` by default, ``None``: the variable absent)."""
    monkeypatch.setattr(sys.modules[__name__], "POLICY", getattr(request, "param", "1"))
    monkeypatch.delenv(ENV, raising=False)
    tmp_path = tmp_path.resolve()
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    workspace = tmp_path / "work"
    workspace.mkdir()
    configure(tmp_path)
    for name, value in environment(tmp_path, ON).items():
        monkeypatch.setenv(name, value)
    # Seven runs: keep the whole transcript in view.
    monkeypatch.setattr(test_tui_process, "ROWS", 200)
    return tmp_path, workspace


def sdk_turn(
    root: Path, workspace: Path, path: Path, prompt: str, *, tools: bool = False
) -> dict:
    """The ordinary SDK opens ``path`` exactly and submits ``prompt``, with
    the built-in tools (``tools``) or none."""
    extra = {} if tools else {"PIPY_TEST_NO_TOOLS": "1"}
    mode = Mode(root, workspace, ["sdk", str(path), prompt], **extra)
    try:
        assert mode.event()["event"] == "launch"
        snapshot = mode.event()
        code, _, err = mode.finish()
    finally:
        mode.close()
    assert code == 0 and SENTINEL not in err, err
    return snapshot


def final_rpc(
    root: Path,
    workspace: Path,
    sid: str,
    rpc: list[str] = RPC,
    imported: int = 0,
) -> tuple[list, list, dict]:
    """A completed reopen over ``--mode rpc``: the replayed keys, the
    messages and the session statistics; nothing runs. Every durable answer
    (after the ``imported`` leading rows) carries its own usage sample."""
    sent = requests(root)
    mode = Mode(root, workspace, [*rpc, "--session", sid])
    try:
        assert mode.event()["event"] == "launch"
        state = mode.ask({"id": "s", "type": "get_state"})["data"]
        assert state["sessionId"] == sid and state["pendingMessageCount"] == 0
        listed = mode.ask({"id": "m", "type": "get_messages"})["data"]["messages"]
        assert state["messageCount"] == len(listed)
        stats = mode.ask({"id": "t", "type": "get_session_stats"})["data"]
        # DE44q: the tree is the listed records as one linear branch. Since
        # DE44n an image is admitted under the ordinary limits; these bytes
        # are no PNG and refuse before admission.
        nodes = mode.ask({"id": "g", "type": "get_tree"})["data"]["tree"]
        branch = []
        while nodes:
            (node,) = nodes
            branch.append(node["entry"]["message"])
            nodes = node["children"]
        assert branch == listed
        image = {"type": "image", "data": "aGk=", "mimeType": "image/png"}
        attached = mode.ask(
            {"id": "i", "type": "prompt", "message": "look", "images": [image]}
        )
        assert attached["error"] == "images: unsupported_or_non_image_type"
        keys = [r["durableKey"] for r in mode.records if "durableKey" in r]
        code, _, err = mode.finish()
    finally:
        mode.close()
    assert code == 0 and SENTINEL not in err, err
    assert requests(root) == sent
    assert set(usages(listed[imported:])) == {SAMPLE}
    return keys, listed, stats


# DE44h: the same rehearsal with the variable set and absent.
POLICIES = pytest.mark.parametrize(
    "rehearsal", ["1", None], ids=["set", "absent"], indirect=True
)


@POLICIES
def test_fresh_store_handed_forward_through_every_ordinary_mode(rehearsal):
    root, workspace = rehearsal
    diagnostics: list[str] = []

    # 1. TUI: a new born-durable store; killed with A in flight.
    first = tui(root, workspace, [], base=TOOLS, PIPY_TEST_HOLD="A")
    try:
        assert first.event()["event"] == "launch"
        first.ready_after(b"(new store)")
        first.type(f"prompt {SENTINEL} A\r")
        assert first.event()["word"] == "A"
        os.kill(first.process.pid, signal.SIGKILL)
        assert first.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        first.close()
    (store,) = stores(root)
    assert store.parent == bucket(root, workspace)
    sid = store.stem.split("_", 1)[1]
    # The tool round ran (``ls``, ``greet`` and ``mcp__srv__echo``); A's
    # answer request was cut in flight.
    assert requests(root) == ["A", "A+"]
    assert extension_calls(root) == calls(1)

    # 2. Print continues it: A's answer request is sent again once (DE17)
    #    and answered, then B runs its tool round.
    code, out, err = run(root, workspace, ["-p", "-c", *TOOLS, "prompt B"])
    assert (code, out) == (0, "answer-for B\n"), err
    diagnostics.append(err)
    assert requests(root) == ["A", "A+", "A+", "B", "B+"]
    assert extension_calls(root) == calls(2)

    # 3. RPC holds C; a steered D is queued behind it.
    writer = Mode(root, workspace, [*RPC_TOOLS, "-c"], PIPY_TEST_HOLD="C")
    try:
        assert writer.event()["event"] == "launch"
        state = writer.ask({"id": "s0", "type": "get_state"})["data"]
        assert (state["sessionId"], state["sessionFile"]) == (sid, str(store))
        prompt = writer.ask({"id": "C", "type": "prompt", "message": "prompt C"})
        assert prompt["data"] == {"disposition": "started"}
        assert writer.event()["word"] == "C"
        steer = writer.ask({"id": "D", "type": "steer", "message": "prompt D"})
        assert steer["data"]["disposition"] == "queued"
        state = writer.ask({"id": "s1", "type": "get_state"})["data"]
        assert state["isStreaming"] is True and state["pendingMessageCount"] == 1
        listed = writer.ask({"id": "m", "type": "get_messages"})["data"]["messages"]
        keys = [r["durableKey"] for r in writer.records if "durableKey" in r]
        assert_live_sidecars(store)

        # Competing writers refuse before any admission.
        code, out, err = run(root, workspace, ["-p", "-c", *TOOLS, "prompt X"])
        assert (code, out, err) == (1, "", "pipy: durable session unavailable: busy\n")
        code, out, err = run(root, workspace, [*RPC_TOOLS, "-c"])
        assert (code, out, err) == (1, "", "Durable command unavailable: busy\n")
        # The passive viewer sees the same messages, queue and keys and
        # refuses a write.
        viewed = viewer_rpc(
            root,
            store,
            workspace,
            [
                {"id": "v", "type": "prompt", "message": "viewer"},
                {"id": "s", "type": "get_state"},
                {"id": "m", "type": "get_messages"},
            ],
        )
        (refused,) = [r for r in viewed if r.get("id") == "v"]
        assert refused["error"] == "read_only"
        (seen,) = [r for r in viewed if r.get("id") == "s"]
        assert seen["data"]["isStreaming"] is True
        assert seen["data"]["pendingMessageCount"] == 1
        (messages,) = [r for r in viewed if r.get("id") == "m"]
        assert messages["data"]["messages"] == listed
        assert [r["durableKey"] for r in viewed if "durableKey" in r] == keys
        writer.kill()
        assert writer.process.stderr is not None
        diagnostics.append(writer.process.stderr.read().decode())
    finally:
        writer.close()
    assert rpc_texts(listed) == [
        f"prompt {SENTINEL} A",
        "answer-for A",
        "prompt B",
        "answer-for B",
        "prompt C",
    ]
    assert requests(root) == ["A", "A+", "A+", "B", "B+", "C", "C+"]
    assert extension_calls(root) == calls(3)

    # 4. JSON under the kill switch, mid-recovery: the existing store still
    #    opens durably (DE44a: an existing binding wins). The recovered run
    #    is shown whole; at its final boundary the steer D starts the
    #    successor run and E, still queued then, joins it before its first
    #    request (DE19b placement): one answer for both.
    code, out, err = run(
        root, workspace, ["--mode", "json", "-c", *TOOLS, "prompt E"], policy="0"
    )
    assert code == 0, err
    diagnostics.append(err)
    assert json_runs(out) == [
        ["prompt C", "answer-for C"],
        ["prompt D", "prompt E", "answer-for E"],
    ]
    # Each run shows its tool round's call and its answer.
    assert json_usages(out) == [SAMPLE] * 4
    # The recovered run shows the tool calls RPC ran; E runs its own.
    types = [json.loads(x)["type"] for x in out.splitlines()]
    assert types.count("tool_execution_end") == 6
    assert requests(root) == ["A", "A+", "A+", "B", "B+", "C", "C+", "C+", "E", "E+"]
    assert extension_calls(root) == calls(4)

    # 5. The ordinary SDK opens the exact store and answers F.
    snapshot = sdk_turn(root, workspace, store, "prompt F", tools=True)
    assert extension_calls(root) == calls(5)

    # 6. The TUI reopens with ``-c``: everything once; G answers.
    last = tui(root, workspace, ["-c"], base=TOOLS)
    try:
        assert last.event()["event"] == "launch"
        ready = last.ready_after(b"answer-for F")
        last.type("prompt G\r")
        last.ready_after(b"answer-for G", after=ready)
        last.type("\x04")
        assert last.exited() == 0
        lines = screen_rows(last)
    finally:
        last.close()
    shown = [once(lines, SENTINEL)] + [once(lines, f"prompt {w}") for w in "BCDEFG"]
    answers = [once(lines, f"answer-for {w}") for w in "ABCEFG"]
    assert shown == sorted(shown) and answers == sorted(answers)
    assert all(p < a for p, a in zip(shown[:3] + shown[4:], answers, strict=True))
    assert shown[3] < shown[4] and not [x for x in lines if "answer-for D" in x]

    # 7. A completed reopen: every mode reads the same conversation.
    expected = [f"prompt {SENTINEL} A", "answer-for A"]
    for word in "BCDEFG":
        expected.append(f"prompt {word}")
        if word != "D":
            expected.append(f"answer-for {word}")
    replayed, messages, stats = final_rpc(root, workspace, sid, RPC_TOOLS)
    listed = rpc_texts(messages)
    assert listed == expected == viewer_texts(store, workspace)
    texts = [m[1] for m in snapshot["messages"] if m[0] != "AgentToolResultMessage"]
    assert [t for t in texts if t] == expected[:-2], snapshot["messages"]
    # One built-in, one extension and one MCP tool call per run: A (TUI),
    # B (print), C (RPC), E (JSON), F (SDK) and G (TUI), each run once and
    # settled once.
    assert len(tool_results(messages)) == 18
    assert len({*tool_results(messages)}) == 3
    assert extension_calls(root) == calls(6)
    # Keys are stable across processes: the held writer's and the viewer's
    # keys open the reopened writer's replay.
    assert replayed[: len(keys)] == keys
    assert replayed == viewer_keys(root, store, workspace)
    # Usage: six runs of two answered requests (the tool call and the
    # answer), each of 20 prompt (4 cached) and 10 output tokens. The
    # ordinary snapshot counts prompt tokens with the cached ones (five
    # runs when F settled); RPC counts them apart, as Pi.
    assert snapshot["usage"] == {"input": 200, "output": 100, "cacheRead": 40}
    assert stats["tokens"] == {
        "input": 192,
        "output": 120,
        "cacheRead": 48,
        "cacheWrite": 0,
        "total": 360,
    }
    assert (stats["userMessages"], stats["assistantMessages"]) == (7, 12)
    # Real calls: two per answered run, plus one resend for each request
    # cut in flight (A's and C's answer requests).
    assert requests(root) == [
        *("A", "A+", "A+", "B", "B+", "C", "C+", "C+", "E", "E+"),
        *("F", "F+", "G", "G+"),
    ]
    assert stores(root) == [store]
    assert not list(root.rglob("*.jsonl"))
    assert_private(root, store, *diagnostics)


LEGACY = "legacy-rehearsal"


def legacy_tree(root: Path, workspace: Path) -> Path:
    """A native tree in the workspace bucket: one turn, an abandoned side
    branch, then the active branch's second turn."""
    tree = NativeSessionTree.create(
        workspace, session_dir=bucket(root, workspace), session_id=LEGACY
    )
    try:
        tree.append_message(
            AgentUserMessage(ProductContent(f"legacy question {SENTINEL}"))
        )
        kept = tree.append_message(
            AgentAssistantMessage(ProductContent("legacy answer"))
        )
        tree.append_message(AgentUserMessage(ProductContent("abandoned side")))
        tree.append_message(AgentAssistantMessage(ProductContent("side answer")))
        tree.branch(kept.id)
        tree.append_message(AgentUserMessage(ProductContent("legacy follow-up")))
        tree.append_message(AgentAssistantMessage(ProductContent("legacy reply")))
        assert tree.path is not None
        return tree.path
    finally:
        tree.close_writer()


def migrate(root: Path, workspace: Path, action: str) -> dict:
    """``pipy durable migrate <action>`` in its own process."""
    # DE44k: staged with the built-in tools (the workspace has no
    # extension or MCP tools), the catalog the ordinary routes bind.
    profile = ["--provider", "openai", "--model", "gpt-test"]
    code, out, err = run(
        root,
        workspace,
        [
            "durable",
            "migrate",
            action,
            "--session",
            LEGACY,
            "--workspace",
            str(workspace),
            "--format",
            "json",
            *(profile if action == "stage" else ()),
        ],
    )
    assert code == 0 and err == "", err
    assert SENTINEL not in out
    return json.loads(out)


def branch_texts(path: Path) -> list[str]:
    tree = NativeSessionTree.open(path, persist=False)
    return [
        cast(Any, m.message).content.value
        for m in tree.get_branch()
        if isinstance(m, MessageEntry)
    ]


@pytest.mark.parametrize("extensions", [True, False], ids=["extensions", "builtin"])
@POLICIES
def test_migrated_session_handed_back_through_every_ordinary_mode(
    rehearsal, extensions
):
    root, workspace = rehearsal
    if not extensions:
        # The built-in tools only: the wire calls ``ls`` alone.
        (root / "config" / "mcp.json").unlink()
        (root / "config" / "extensions" / "greet.py").unlink()
    # Tool calls per run, and the extension and MCP calls after ``runs``.
    per_run = 3 if extensions else 1

    def ran(runs: int) -> dict[str, int]:
        return calls(runs if extensions else 0)

    diagnostics: list[str] = []
    source = legacy_tree(root, workspace)
    frozen = source.read_bytes()
    staged = migrate(root, workspace, "stage")
    (store,) = stores(root)
    assert (staged["selected"], staged["store"]) == ("jsonl", str(store))
    assert migrate(root, workspace, "validate")["entries"] == 6
    active = migrate(root, workspace, "activate")
    assert (active["selected"], active["generation"]) == ("sqlite", 1)

    # 1. The ordinary SDK opens the frozen tree's path: its route selects
    #    the store. The snapshot is the imported branch (DE44j, as an
    #    ordinary reopen holds the tree's history), then the committed
    #    view; usage and turns count the committed rows only.
    imported = [f"legacy question {SENTINEL}", "legacy answer"]
    imported += ["legacy follow-up", "legacy reply"]
    snapshot = sdk_turn(root, workspace, source, "prompt A", tools=True)
    shown = [m[1] for m in snapshot["messages"] if m[0] != "AgentToolResultMessage"]
    assert [t for t in shown if t] == [*imported, "prompt A", "answer-for A"]
    # The tool round (``ls``, ``greet``, ``mcp__srv__echo``) ran under the
    # stored stops (DE44k) and the staged ordinary catalog (DE44l).
    results = [m[0] for m in snapshot["messages"]].count("AgentToolResultMessage")
    assert results == per_run
    assert extension_calls(root) == ran(1)
    assert snapshot["usage"] == {"input": 40, "output": 20, "cacheRead": 8}
    assert snapshot["turns"] == 1
    assert source.read_bytes() == frozen
    assert requests(root) == ["A", "A+"]
    # The first request carried the imported branch, not the side branch.
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        body = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")][0]
    sent = [m["content"] for m in body["messages"] if m["role"] != "system"]
    assert sent == [
        f"legacy question {SENTINEL}",
        "legacy answer",
        "legacy follow-up",
        "legacy reply",
        "prompt A",
    ]

    # 2. RPC by ID: B held in flight, then killed.
    writer = Mode(
        root, workspace, [*RPC_TOOLS, "--session", LEGACY], PIPY_TEST_HOLD="B"
    )
    try:
        assert writer.event()["event"] == "launch"
        state = writer.ask({"id": "s0", "type": "get_state"})["data"]
        assert (state["sessionId"], state["sessionFile"]) == (LEGACY, str(store))
        # The imported branch leads ``get_messages`` (DE44j).
        listed = writer.ask({"id": "m0", "type": "get_messages"})["data"]
        expected = [*imported, "prompt A", "answer-for A"]
        assert rpc_texts(listed["messages"]) == expected
        assert state["messageCount"] == len(listed["messages"])
        prompt = writer.ask({"id": "B", "type": "prompt", "message": "prompt B"})
        assert prompt["data"] == {"disposition": "started"}
        assert writer.event()["word"] == "B"
        assert_live_sidecars(store)
        writer.kill()
        assert writer.process.stderr is not None
        diagnostics.append(writer.process.stderr.read().decode())
    finally:
        writer.close()

    # B's tool round ran; its answer request was cut in flight.
    assert requests(root) == ["A", "A+", "B", "B+"]
    assert extension_calls(root) == ran(2)

    # 3. JSON with ``-c``: the routed session is the latest; B's answer
    #    request is resent, then C runs its own tool round.
    code, out, err = run(root, workspace, ["--mode", "json", "-c", *TOOLS, "prompt C"])
    assert code == 0, err
    diagnostics.append(err)
    assert json_runs(out) == [
        ["prompt B", "answer-for B"],
        ["prompt C", "answer-for C"],
    ]
    assert json_usages(out) == [SAMPLE] * 4
    types = [json.loads(x)["type"] for x in out.splitlines()]
    assert types.count("tool_execution_end") == 2 * per_run
    assert extension_calls(root) == ran(3)
    # JSON writes this run's events only, no earlier history (as Pi).
    assert not [t for t in imported if t in out]

    # 4. Print by unique prefix.
    code, out, err = run(
        root, workspace, ["-p", "--session", LEGACY[:10], *TOOLS, "prompt D"]
    )
    assert (code, out) == (0, "answer-for D\n"), err
    diagnostics.append(err)
    assert extension_calls(root) == ran(4)

    # 5. The TUI paints the imported branch once above the durable rows;
    #    the abandoned side branch is not shown.
    last = tui(root, workspace, ["-c"], base=TOOLS)
    try:
        assert last.event()["event"] == "launch"
        ready = last.ready_after(b"answer-for D")
        last.type("prompt E\r")
        last.ready_after(b"answer-for E", after=ready)
        last.type("\x04")
        assert last.exited() == 0
        lines = screen_rows(last)
    finally:
        last.close()
    painted = [SENTINEL, "legacy answer", "legacy follow-up", "legacy reply"]
    rows = [once(lines, text) for text in painted]
    for word in "ABCDE":
        rows += [once(lines, f"prompt {word}"), once(lines, f"answer-for {word}")]
    assert rows == sorted(rows)
    assert not [x for x in lines if "abandoned side" in x or "side answer" in x]

    # 6. A completed reopen: RPC and the viewer (SDK and read-only RPC)
    #    list the imported branch, then the rows committed after activation
    #    (DE44j, as the SDK did in step 1); the replayed events and the
    #    session statistics are the committed rows only.
    durable = [t for w in "ABCDE" for t in (f"prompt {w}", f"answer-for {w}")]
    replayed, messages, stats = final_rpc(
        root, workspace, LEGACY, RPC_TOOLS, imported=len(imported)
    )
    listed = rpc_texts(messages)
    # One built-in, one extension and one MCP tool call per run: A (SDK),
    # B (RPC), C (JSON), D (print) and E (TUI), each run once and settled
    # once.
    tool_texts = {*tool_results(messages)}
    assert len(tool_texts) == per_run
    assert len(tool_results(messages)) == 5 * per_run
    assert extension_calls(root) == ran(5)
    assert listed == [*imported, *durable] == viewer_texts(store, workspace)
    viewed = viewer_rpc(root, store, workspace, [{"id": "m", "type": "get_messages"}])
    (response,) = [r for r in viewed if r.get("type") == "response"]
    assert rpc_texts(response["data"]["messages"]) == listed
    assert replayed == viewer_keys(root, store, workspace)
    # Five runs of two answered requests (the tool call and the answer).
    assert (stats["userMessages"], stats["assistantMessages"]) == (5, 10)
    assert stats["tokens"] == {
        "input": 160,
        "output": 100,
        "cacheRead": 40,
        "cacheWrite": 0,
        "total": 300,
    }
    sent_calls = ["A", "A+", "B", "B+", "B+", "C", "C+", "D", "D+", "E", "E+"]
    assert requests(root) == sent_calls

    # 7. Reverse after writes: the tree is selected again and holds the
    #    imported branch and every durable turn with its tool call and
    #    result (DE41 reverse export). With extension and MCP tools the
    #    branch, written before system messages, also gets the agent's
    #    rows where they stand (DE44x lifted DE44r limit 5).
    reversed_ = migrate(root, workspace, "reverse")
    assert (reversed_["selected"], reversed_["generation"]) == ("jsonl", 2)
    history = [f"legacy question {SENTINEL}", "legacy answer"]
    history += ["legacy follow-up", "legacy reply", *durable]
    exported = branch_texts(source)
    assert [t for t in exported if t and t not in tool_texts] == history
    assert [exported.count(text) for text in tool_texts] == [5] * per_run
    assert stat.S_IMODE(source.stat().st_mode) == 0o600
    retained = store.read_bytes()

    # 8. The kill switch after reverse. Under ``1`` ``-c`` stops for a
    #    choice (DE44a), the retained store refuses a writer by path (DE41
    #    staged import) and the tree opens by ID with the ordinary
    #    executor; under ``0`` ``-c`` continues the tree. No durable
    #    request is made and the store is unchanged.
    code, out, err = run(root, workspace, ["-p", "-c", *TOOLS, "after"])
    assert (code, out) == (2, "") and "is a legacy session" in err
    diagnostics.append(err)
    code, out, err = run(
        root, workspace, ["-p", "--session", str(store), *TOOLS, "after"]
    )
    assert (code, out) == (2, "") and "an import stage, not a session" in err
    diagnostics.append(err)
    fake = ["--native-provider", "fake"]
    code, out, err = run(
        root, workspace, ["-p", "--session", LEGACY, *fake, "chosen tree"]
    )
    assert code == 0 and out, err
    diagnostics.append(err)
    code, out, err = run(
        root, workspace, ["-p", "-c", *fake, "after reverse"], policy="0"
    )
    assert code == 0 and out, err
    diagnostics.append(err)
    assert branch_texts(source)[: len(exported)] == exported
    assert [
        t for t in branch_texts(source) if t in ("chosen tree", "after reverse")
    ] == [
        "chosen tree",
        "after reverse",
    ]
    # The retained store still holds its seed: the viewer shows it.
    assert viewer_texts(store, workspace) == [*imported, *durable]
    assert store.read_bytes() == retained
    assert requests(root) == sent_calls
    assert extension_calls(root) == ran(5)
    assert stores(root) == [store]
    assert_private(root, store, *diagnostics)


# -- the ownership refusal the rehearsal found ---------------------------------


def _store(root: Path) -> Path:
    path = root / "owned.sqlite"

    async def create():
        product = await create_durable_product_session(
            path, workspace=root, profile=fixture_profile(root, Wire()), tools={}
        )
        await product.close()

    asyncio.run(asyncio.wait_for(create(), 60))
    return path


def _open_code(path: Path, workspace: Path) -> str:
    async def open_():
        await open_durable_product_session(path, workspace=workspace, tools={})

    with pytest.raises(DurableProductError) as refused:
        asyncio.run(asyncio.wait_for(open_(), 60))
    return refused.value.code


def test_a_store_another_owner_locks_refuses_busy(tmp_path):
    """The exclusive lock held through another open file description (as
    another process holds it) refuses the writer ``busy``."""
    path = _store(tmp_path)
    fd = os.open(str(path) + ownership.LOCK_SUFFIX, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert _open_code(path, tmp_path) == "busy"
    finally:
        os.close(fd)


def test_a_lock_file_replaced_while_locking_stays_unavailable(tmp_path, monkeypatch):
    """Not contention: a lock file replaced between its lock and the check
    keeps the private ``unavailable`` refusal."""
    path = _store(tmp_path)
    lock = Path(str(path) + ownership.LOCK_SUFFIX)

    def replace_lock() -> None:
        lock.rename(lock.with_name(lock.name + ".old"))
        lock.touch(mode=0o600)

    monkeypatch.setattr(ownership, "_after_lock", replace_lock)
    assert _open_code(path, tmp_path) == "unavailable"


# -- DE44m: settings and resources, one case per lifted group ---------------------


def systems(root: Path) -> list[str]:
    """The system prompt of every provider request received, in order."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        bodies = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]
    return [
        "".join(
            m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
            for m in body["messages"]
            if m["role"] in ("system", "developer")
        )
        for body in bodies
    ]


def profiles(root: Path) -> list[dict]:
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return [json.loads(r) for (r,) in db.execute("SELECT row FROM profiles")]


def rpc_prompt(root: Path, workspace: Path, argv: list[str], message: str) -> str:
    """One RPC lifetime that answers ``message``; its stderr."""
    mode = Mode(root, workspace, argv)
    try:
        assert mode.event()["event"] == "launch"
        assert mode.ask({"id": "p", "type": "prompt", "message": message})["success"]
        mode.record(lambda r: r.get("type") == "agent_end" and not r["willRetry"])
        code, _, err = mode.finish()
    finally:
        mode.close()
    assert code == 0, err
    return err


def _sid(store: Path) -> str:
    return store.stem.split("_", 1)[1]


@pytest.mark.parametrize("group", ["prompt", "budget", "commands", "startup"])
def test_settings_and_resources_reach_the_next_mode(rehearsal, group):
    from test_ordinary_start import header, stops, stored_prompt

    root, workspace = rehearsal
    diagnostics: list[str] = []
    if group == "prompt":
        # Pi ``instructions``: each start's prompt flags, stored at its open.
        code, out, err = run(
            root,
            workspace,
            ["-p", "--no-tools", "--append-system-prompt", "Rehearse A.", "A"],
        )
        assert (code, out) == (0, "answer-for A\n"), err
        (store,) = stores(root)
        code, out, err = run(
            root,
            workspace,
            ["--mode", "json", "-c", "--no-tools", "--system-prompt", "Other S.", "B"],
        )
        assert code == 0, err
        diagnostics.append(err)
        assert "Other S." in stored_prompt(header(store, workspace))
        diagnostics.append(
            rpc_prompt(root, workspace, [*RPC, "--session", _sid(store)], "C")
        )
        first, second, third = systems(root)
        assert "Rehearse A." in first and "Other S." not in first
        assert "Other S." in second and "Rehearse A." not in second
        assert "Other S." not in third and "Rehearse A." not in third
        assert stored_prompt(header(store, workspace)) in third
    elif group == "budget":
        # Pi ``maxTurns``: the tool budget of each start is the store's.
        code, out, err = run(root, workspace, ["-p", "--tool-budget", "7", "A"])
        assert (code, out) == (0, "answer-for A\n"), err
        (store,) = stores(root)
        assert stops(store) == {"budget": 7, "malformed": 3}
        code, out, err = run(
            root, workspace, ["--mode", "json", "-c", "--tool-budget", "9", "B"]
        )
        assert code == 0, err
        assert stops(store) == {"budget": 9, "malformed": 3}
        diagnostics.append(
            rpc_prompt(root, workspace, [*RPC_TOOLS, "--session", _sid(store)], "C")
        )
        assert stops(store) == {"budget": 50, "malformed": 3}
        assert requests(root) == ["A", "A+", "B", "B+", "C", "C+"]
        assert extension_calls(root) == calls(3)
    elif group == "commands":
        template = root / "rehearse.md"
        template.write_text("---\ndescription: Rehearse\n---\nRehearse the word $1\n")
        flags = ["--no-tools", "--prompt-template", str(template)]
        code, out, err = run(root, workspace, ["-p", *flags, "/rehearse A"])
        assert (code, out) == (0, "answer-for A\n"), err
        (store,) = stores(root)
        diagnostics.append(
            rpc_prompt(
                root,
                workspace,
                [*RPC[:-1], *flags, "--session", _sid(store)],
                "/rehearse C",
            )
        )
        assert requests(root) == ["A", "C"]
        assert viewer_texts(store, workspace) == [
            "Rehearse the word A\n",
            "answer-for A",
            "Rehearse the word C\n",
            "answer-for C",
        ]
    else:
        # Settings defaults, ``--api-key`` and ``--models`` as the ordinary
        # startup resolves them; the key is never stored.
        key = "zq-runtime-key-5e2"
        (root / "config" / "settings.json").write_text(
            json.dumps({"defaultProvider": "openai", "defaultModel": "gpt-test"})
        )
        argv = ["--mode", "rpc", "--no-tools", "--api-key", key, "--models", "gpt*"]
        diagnostics.append(rpc_prompt(root, workspace, argv, "A"))
        (store,) = stores(root)
        code, out, err = run(
            root, workspace, ["-p", "-c", "--no-tools", "--api-key", key, "B"]
        )
        assert (code, out) == (0, "answer-for B\n"), err
        diagnostics.append(err)
        rows = profiles(root)
        assert rows[0] == {
            "provider": None,
            "model": None,
            "key": True,
            "enabled": ["gpt*"],
        }
        assert rows[-1]["key"] is True and not rows[-1]["enabled"]
        assert requests(root) == ["A", "B"]
        for path in root.rglob("*"):
            if path.is_file():
                assert key.encode() not in path.read_bytes(), path
        assert all(key not in d for d in diagnostics)
    assert_private(root, store, *diagnostics)
