"""DE42 process acceptance: SIGKILL the durable TUI during a tool call, reopen.

``pipy durable tui`` runs in a real PTY with a private HOME, config, theme,
session root, SQLite store and effects database. The fixture wire and the
counted tools of ``tool_support`` are bound at the provider and tool
boundaries; the tool's effect barrier talks over its own pipes, so terminal
input can never release it.

1. Start on a new store, type prompt A and wait until the unsafe tool has
   committed its effect and is blocked before its receipt. SIGKILL only the
   TUI child and read the stored run and tool task.
2. Reopen the exact store in a fresh PTY and process. The reopen drives the
   resume: the interrupted call settles as one uncertain error result under
   A's call, the run answers, and the editor is ready again. Prompt B starts a
   distinct run in the same conversation. EOF disconnects cleanly and restores
   the terminal.
3. Reopen once more: both runs are on screen once, nothing runs again and the
   effect counts stay put. No native JSONL tree exists anywhere.

Linux and macOS only (POSIX PTY).
"""

from __future__ import annotations

import asyncio
import json
import os
import pty
import select
import signal
import sqlite3
import subprocess
import sys
import termios
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from sqlite_child_support import SEQUENTIAL_ROUNDS
from test_product_process import (
    PROGRAM,
    REOPEN,
    assert_interrupted_recovery,
    interrupted_authority,
    interrupted_effects,
)
from tool_support import counts

from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.durable.tool_output_values import INTERRUPTED_TEXT
from pipy_harness.native.terminal_screen import parse_ansi_screen
from pipy_harness.sdk import open_durable_product_session

pytestmark = pytest.mark.skipif(
    sys.platform.startswith("win"), reason="POSIX PTY acceptance"
)

SUPPORT = Path(__file__).parent
COLUMNS, ROWS = 110, 70
READY = b"\x1b[?2004h"
RELEASED = b"\x1b[?2004l"

PRELUDE = f"""
import json, os, sys
sys.path[:0] = {[str(SUPPORT.parents[1] / "src"), str(SUPPORT.parent), str(SUPPORT)]!r}
_events = int(os.environ["PIPY_TEST_EVENT_FD"])
_commands = os.fdopen(int(os.environ["PIPY_TEST_COMMAND_FD"]), "r")
def say(event, **fields):
    line = json.dumps({{"event": event, "pid": os.getpid(), **fields}}) + "\\n"
    os.write(_events, line.encode())
def command():
    return _commands.readline().strip()
"""

# Prompt answers carry distinct markers once a tool round is in the history.
MARKED = r"""
class Marked(CountedWire):
    def post_json(self, url, **kwargs):
        from generation_support import JsonResponse
        import copy
        response = super().post_json(url, **kwargs)
        messages = kwargs["body"]["messages"]
        users = [m for m in messages if m["role"] == "user"]
        if self.tool_calls or not users:
            return response
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        body = copy.deepcopy(dict(response.body))
        body["choices"][0]["message"]["content"] = "answer-for " + text.split()[-1]
        return JsonResponse(200, body)
"""

LAUNCH = r"""
from pipy_harness.cli import main as cli_main
from pipy_harness import durable_cli, durable_product_store
durable_cli.build_profile = lambda _: profile
durable_product_store.builtin_registrations = lambda: registry
if os.environ.get("PIPY_TEST_BREAK_PAINT"):
    from pipy_harness.native.ui.components import tool_loop_renderer as _r
    _draw = _r.TuiToolLoopRenderer.render_user_message
    def _broken(self, text):
        _draw(self, text)
        if text == os.environ["PIPY_TEST_BREAK_PAINT"]:
            raise RuntimeError("paint failed after the row")
    _r.TuiToolLoopRenderer.render_user_message = _broken
if os.environ.get("PIPY_TEST_FAIL_RESUME"):
    from pipy_harness.sdk import DurableProductError, DurableProductSession
    _resume = DurableProductSession.resume
    async def _failing(self, *args, **kwargs):
        await _resume(self, *args, **kwargs)
        raise DurableProductError("unavailable")
    DurableProductSession.resume = _failing
say("launch")
store = os.environ.get("PIPY_TEST_STORE") or str(root / "product.sqlite")
workspace = os.environ.get("PIPY_TEST_WORKSPACE") or str(root)
raise SystemExit(cli_main(["durable", "tui", "--store", store,
    "--workspace", workspace, "--provider", "openai", "--model", "gpt-test"]))
"""

# Killed at one call's effect, the round's calls run one at a time (DE25e).
KILLED = PRELUDE + SEQUENTIAL_ROUNDS + PROGRAM.split("async def main():", 1)[0] + LAUNCH
REOPENED = (
    PRELUDE
    + REOPEN.split("async def main():", 1)[0].replace(
        "wire=CountedWire(root)", MARKED + "\nwire=Marked(root)"
    )
    + LAUNCH
)


# The migrated-store case compares with an ordinary model that takes images
# (no catalog row), so its durable profile declares image input too.
IMAGE_REOPENED = REOPENED.replace(
    "DurableProviderProfile(SPEC,",
    "DurableProviderProfile(__import__('dataclasses').replace("
    "SPEC,input=('text','image')),",
)
assert IMAGE_REOPENED != REOPENED


class TuiChild:
    """One TUI child on a fresh PTY, with separate event and command pipes."""

    def __init__(self, program: str, root: Path, cut: str = "", **extra: str) -> None:
        self.root = root
        self.master, slave = pty.openpty()
        termios.tcsetwinsize(slave, (ROWS, COLUMNS))
        self.initial_mode = termios.tcgetattr(slave)
        # Kept open to read the terminal mode after the child is gone.
        self.slave = slave
        self.final_mode: list = []
        events_r, events_w = os.pipe()
        commands_r, self.commands = os.pipe()
        state = root / "state"
        env = {
            "PATH": os.defpath,
            "HOME": str(root / "home"),
            "TERM": "xterm-256color",
            "NO_COLOR": "1",
            "LC_ALL": "C.UTF-8",
            "PIPY_CONFIG_HOME": str(root / "config"),
            "PIPY_NATIVE_THEME_PATH": str(state / "native-theme.json"),
            "PIPY_NATIVE_SESSIONS_ROOT": str(state),
            "PIPY_SESSION_DIR": str(state / "archive"),
            "PIPY_TEST_EVENT_FD": str(events_w),
            "PIPY_TEST_COMMAND_FD": str(commands_r),
            "PIPY_NATIVE_WRITER_LOCK_DIR": str(root / "locks"),
            **extra,
        }
        self.process = subprocess.Popen(
            [sys.executable, "-I", "-c", program, str(root), str(SUPPORT), cut],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
            cwd=root,
            pass_fds=(events_w, commands_r),
            start_new_session=True,
        )
        os.close(events_w)
        os.close(commands_r)
        self.events = events_r
        self._pending = b""
        self.output = bytearray()
        self._lock = threading.Lock()
        self._drainer = threading.Thread(target=self._drain, daemon=True)
        self._drainer.start()

    def _drain(self) -> None:
        while True:
            try:
                chunk = os.read(self.master, 65536)
            except OSError:
                return
            if not chunk:
                return
            with self._lock:
                self.output.extend(chunk)

    def captured(self) -> bytes:
        with self._lock:
            return bytes(self.output)

    def wait_for(self, needle: bytes, *, after: int = 0, timeout: float = 60) -> int:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = self.captured().find(needle, after)
            if found >= 0:
                return found + len(needle)
            if self.process.poll() is not None and not self._drainer.is_alive():
                break
            time.sleep(0.02)
        (self.root / f"pty-{self.process.pid}.bin").write_bytes(self.captured())
        raise AssertionError(
            f"{needle!r} not shown after {after}: {self.captured()[-3000:]!r}"
        )

    def ready_after(self, needle: bytes, *, after: int = 0) -> int:
        """The shown ``needle``, then the editor's raw-input acknowledgement."""
        return self.wait_for(READY, after=self.wait_for(needle, after=after))

    def type(self, text: str) -> None:
        os.write(self.master, text.encode())

    def event(self, timeout: float = 60) -> dict:
        deadline = time.monotonic() + timeout
        while b"\n" not in self._pending:
            remaining = deadline - time.monotonic()
            readable = (
                select.select([self.events], [], [], remaining)[0]
                if remaining > 0
                else []
            )
            chunk = os.read(self.events, 65536) if readable else b""
            if not chunk:
                raise AssertionError(f"no child event: {self.captured()[-3000:]!r}")
            self._pending += chunk
        line, self._pending = self._pending.split(b"\n", 1)
        return json.loads(line)

    def screen_text(self) -> str:
        text = self.captured().decode("utf-8", errors="replace")
        snapshot = parse_ansi_screen(text, columns=COLUMNS, rows=ROWS)
        return "\n".join(snapshot.viewport)

    def exited(self, timeout: float = 60) -> int:
        """Wait for the child's own exit, then for every byte it wrote.

        The terminal mode is read from our slave copy once the child is gone
        (``final_mode``). Closing that last slave copy then ends the drainer's
        read (EOF or EIO) as soon as the PTY buffer is empty, so the captured
        output is complete when this returns.
        """
        code = self.process.wait(timeout=timeout)
        self.final_mode = termios.tcgetattr(self.slave)
        os.close(self.slave)
        self.slave = -1
        self._drainer.join(timeout=10)
        assert not self._drainer.is_alive(), "PTY output did not end"
        return code

    def close(self) -> None:
        if self.process.poll() is None:
            os.kill(self.process.pid, signal.SIGKILL)
        self.process.wait(timeout=30)
        # Our slave copy keeps the PTY open: close it first so the drainer's
        # read ends (EIO) before the master closes under it.
        for fd in (self.commands, self.events, self.slave):
            if fd < 0:
                continue
            try:
                os.close(fd)
            except OSError:
                pass
        self._drainer.join(timeout=10)
        if not self._drainer.is_alive():
            os.close(self.master)


def restored(mode: list) -> list:
    """The terminal mode, without the kernel's own PENDIN bookkeeping bit."""
    mode = list(mode)
    mode[3] &= ~getattr(termios, "PENDIN", 0)
    return mode


def stored(root: Path):
    """The committed conversation, read passively from the stopped store."""

    async def read():
        product = await open_durable_product_session(
            root / "product.sqlite", workspace=root
        )
        try:
            watch = await product.observe_completed()
            snapshot = watch.snapshot
            watch.stop()
            return snapshot
        finally:
            await product.close()

    return asyncio.run(asyncio.wait_for(read(), 60))


def rows(snapshot):
    return [(m.entry_id, m.by_task_id, m.decode()) for m in snapshot.messages]


def assert_one_result_on_a(snapshot, authority, entry_id):
    """Locate A's result by the assistant entry and its ordered call slot."""

    call = authority["intent"]["call"]
    (assistant,) = [m for m in snapshot.messages if m.entry_id == call["assistant"]]
    assert assistant.by_task_id == authority["generation_id"]
    calls = assistant.decode().tool_calls
    (slot,) = [
        i for i, c in enumerate(calls) if c.provider_correlation_id == call["callId"]
    ]
    (tool_round,) = [r for r in snapshot.rounds if r.assistant_id == assistant.entry_id]
    assert tool_round.result_ids[slot] == entry_id
    assert sum(r.result_ids.count(entry_id) for r in snapshot.rounds) == 1
    results = [
        m
        for _, _, m in rows(snapshot)
        if type(m) is AgentToolResultMessage
        and m.provider_correlation_id == call["callId"]
    ]
    assert len(results) == 1 and results[0].is_error
    assert INTERRUPTED_TEXT in results[0].content.value


def assert_two_runs(snapshot, authority):
    users = [(eid, m) for eid, _, m in rows(snapshot) if type(m) is AgentUserMessage]
    assert [m.content.value for _, m in users] == ["prompt A", "prompt B"]
    assert snapshot.conversation_id == authority["conversation_id"]
    runs = {link.run_id: link for link in snapshot.runs if link.task_id == link.run_id}
    assert len(runs) == 2
    inputs = sorted(link.input_entry_id for link in runs.values())
    assert inputs == sorted(eid for eid, _ in users)
    a_run = next(r for r in runs.values() if r.input_entry_id == users[0][0])
    b_run = next(r for r in runs.values() if r.input_entry_id == users[1][0])
    assert a_run.task_id == authority["generation_id"] != b_run.task_id
    answers = {
        by: m.content.value
        for _, by, m in rows(snapshot)
        if type(m) is AgentAssistantMessage and not m.tool_calls
    }
    assert answers == {a_run.task_id: "answer-for A", b_run.task_id: "answer-for B"}


def screen_rows(child: TuiChild) -> list[str]:
    return [line.rstrip() for line in child.screen_text().splitlines()]


def assert_screen(lines: list[str], *, with_b: bool) -> None:
    def index(text: str) -> int:
        found = [i for i, line in enumerate(lines) if text in line]
        assert len(found) == 1, (text, lines)
        return found[0]

    first = INTERRUPTED_TEXT.splitlines()[0][:40]
    a, result, answer = index("prompt A"), index(first), index("answer-for A")
    assert a < result < answer
    if with_b:
        b, b_answer = index("prompt B"), index("answer-for B")
        assert answer < b < b_answer


def test_kill_during_a_tool_call_reopen_shows_one_result_and_a_usable_prompt(
    tmp_path,
):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    # 1. Kill the TUI after the unsafe tool's effect, before its receipt.
    child = TuiChild(KILLED, tmp_path, "effect")
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"(new store)")
        child.type("prompt A\r")
        at_effect = child.event()
        assert at_effect["event"] == "effect"
        os.kill(child.process.pid, signal.SIGKILL)
        assert child.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        child.close()
    authority = interrupted_authority(tmp_path, "effect")
    assert authority is not None
    assert len(authority["effects"]["calls"]) == 1
    assert len(authority["effects"]["applications"]) == 1
    with closing(sqlite3.connect(tmp_path / "product.sqlite")) as db:
        (submissions,) = db.execute("SELECT COUNT(*) FROM submissions").fetchone()
    assert submissions == 1
    killed_counts = counts(tmp_path)

    # 2. Reopen: resume settles A's call once, then prompt B is a new run.
    child = TuiChild(REOPENED, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        answered = child.ready_after(b"answer-for A")
        # Ctrl+P is an application hotkey, never a prompt.
        child.type("\x10")
        hotkey = child.ready_after(b"Model and thinking changes", after=answered)
        child.type("/settings\r")
        refused = child.ready_after(b"not available in the durable TUI", after=hotkey)
        child.type("prompt B\r")
        child.ready_after(b"answer-for B", after=refused)
        child.type("\x04")
        assert child.exited() == 0
        tail = child.captured()
        assert tail.rfind(RELEASED) > tail.rfind(READY)
        assert restored(child.final_mode) == restored(child.initial_mode)
        assert_screen(screen_rows(child), with_b=True)
    finally:
        child.close()
    interrupted = assert_interrupted_recovery(tmp_path, authority)
    assert interrupted is not None
    entry_id = interrupted["outcome"]["result"]["entryId"]
    snapshot = stored(tmp_path)
    assert_one_result_on_a(snapshot, authority, entry_id)
    assert_two_runs(snapshot, authority)
    reopened_counts = counts(tmp_path)
    # Only the second tool ran after the kill; the interrupted one never again.
    assert reopened_counts["calls"] == killed_counts["calls"] + 1
    assert reopened_counts["applications"] == killed_counts["applications"] + 1
    assert (
        interrupted_effects(tmp_path, authority["intent"]["key"])
        == (authority["effects"])
    )

    # 3. Reopen again: both runs show once and nothing runs.
    child = TuiChild(REOPENED, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"answer-for B")
        child.type("\x04")
        assert child.exited() == 0
        assert_screen(screen_rows(child), with_b=True)
    finally:
        child.close()
    assert counts(tmp_path) == reopened_counts
    again = stored(tmp_path)
    assert rows(again) == rows(snapshot)
    assert not list(tmp_path.rglob("*.jsonl"))
    (tmp_path / "tui-kill-proof.json").write_text(
        json.dumps(
            {
                "authority": authority,
                "at_effect": at_effect,
                "killed_counts": killed_counts,
                "reopened_counts": reopened_counts,
                "screen": screen_rows(child),
            },
            indent=2,
            default=str,
        )
    )


def migrated_store(tmp_path, monkeypatch, tree):
    """Stage, validate and activate ``tree`` with the TUI child's tools."""
    from tool_support import Keyed, database

    from pipy_harness.native.durable.tool_execution import ToolRegistration
    from pipy_harness.native.session_migration import (
        activate_staged_session,
        stage_legacy_session,
        validate_staged_session,
    )

    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    database(tmp_path)
    source, workspace = tree(tmp_path)
    ports = [Keyed(tmp_path, name) for name in ("keyed", "later")]
    registry = {
        port.definition.name: ToolRegistration(
            port, "fixture." + port.definition.name, "1"
        )
        for port in ports
    }
    from test_legacy_staging import profile

    staged = stage_legacy_session(
        source,
        tmp_path / "stores" / "migrated.sqlite",
        workspace=workspace,
        profile=profile(tmp_path),
        tools=registry,
    )
    validate_staged_session(source, staged.path, workspace=workspace)
    activate_staged_session(source, staged.path, workspace=workspace)
    return source, workspace, staged.path


def test_a_migrated_store_answers_on_its_imported_history(tmp_path, monkeypatch):
    """DE41 seeding: the first prompt on a migrated store runs on the imported
    branch, whose context reaches the provider; afterwards the store holds
    durable writes, which rollback exports into the native tree."""
    from test_legacy_seed import ordinary_request, rich_tree, stored

    from pipy_harness.native.durable.legacy_import import SEED_KIND
    from pipy_harness.native.session_migration import reverse_migration

    ordinary = []

    def tree(root):
        made = rich_tree(root)
        # The ordinary loop's request, taken before activation freezes it.
        ordinary.append(ordinary_request(root, made[0], "prompt X")["messages"])
        return made

    source, workspace, store = migrated_store(tmp_path, monkeypatch, tree)
    expected = ordinary[0]
    child = TuiChild(
        IMAGE_REOPENED,
        tmp_path,
        PIPY_TEST_STORE=str(store),
        PIPY_TEST_WORKSPACE=str(workspace),
    )
    try:
        assert child.event()["event"] == "launch"
        ready = child.ready_after(b"(reopened)")
        child.type("prompt X\r")
        child.ready_after(b"answer-for X", after=ready)
        child.type("\x04")
        assert child.exited() == 0
        lines = screen_rows(child)
    finally:
        child.close()
    assert any("prompt X" in line for line in lines)
    with closing(sqlite3.connect(tmp_path / "effects.sqlite")) as db:
        bodies = [json.loads(row[0]) for row in db.execute("SELECT * FROM providers")]
    # The imported branch as the ordinary loop sends it, after the prompt
    # this store was staged with (empty) and the same compaction summary.
    assert bodies[0]["messages"][1:] == expected[1:]
    assert bodies[0]["messages"][0]["content"] == "\n\nearlier: a pixel was read"
    assert expected[0]["content"].endswith("\n\nearlier: a pixel was read")
    _, rows = stored(store, workspace)
    assert [row["kind"] for row in rows][:1] == [SEED_KIND]
    assert [row["kind"] for row in rows].count(SEED_KIND) == 1
    frozen = source.read_bytes()
    assert reverse_migration(source, store, workspace=workspace).store == "jsonl"
    tail = source.read_bytes()[len(frozen) :].decode().splitlines()
    assert source.read_bytes().startswith(frozen)
    assert [json.loads(line)["message"]["role"] for line in tail] == [
        "user",
        "assistant",
    ]


def test_a_migrated_store_without_a_durable_context_refuses_with_its_reason(
    tmp_path, monkeypatch
):
    """A branch ending in a tool call without its result cannot be sent as the
    ordinary loop would send it: the prompt is answered with a notice naming
    the reason, nothing is committed and the guarded reverse still applies."""
    from test_legacy_seed import OPEN, tree_with

    from pipy_harness.native.legacy_seed import OPEN_CALL
    from pipy_harness.native.session_migration import reverse_migration

    source, workspace, store = migrated_store(
        tmp_path, monkeypatch, lambda root: tree_with(root, *OPEN)
    )
    child = TuiChild(
        REOPENED,
        tmp_path,
        PIPY_TEST_STORE=str(store),
        PIPY_TEST_WORKSPACE=str(workspace),
    )
    try:
        assert child.event()["event"] == "launch"
        ready = child.ready_after(b"(reopened)")
        child.type("prompt X\r")
        child.ready_after(b"accepts no", after=ready)
        child.type("\x04")
        assert child.process.wait(timeout=60) == 0
        child._drainer.join(timeout=10)
        lines = screen_rows(child)
    finally:
        child.close()
    screen = " ".join(" ".join(lines).split())
    assert "migrated native session" in screen
    assert OPEN_CALL.split()[-1] in screen
    assert not any("prompt X" in line for line in lines)
    assert counts(tmp_path)["providers"] == 0
    with closing(sqlite3.connect(store)) as db:
        assert db.execute("SELECT count(*) FROM entries").fetchone() == (0,)
    assert reverse_migration(source, store, workspace=workspace).store == "jsonl"


@pytest.mark.parametrize("resume", ["answers", "refused"])
def test_a_failed_transcript_paint_stops_input_and_draws_nothing_twice(
    tmp_path, resume
):
    """Also when the run itself is then refused: the ended view wins."""
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    child = TuiChild(
        REOPENED.replace(
            "wire=Marked(root)", "database(root)\nwire=Marked(root)"
        ).replace("from tool_support import", "from tool_support import database,"),
        tmp_path,
        PIPY_TEST_BREAK_PAINT="prompt Y",
        **({"PIPY_TEST_FAIL_RESUME": "1"} if resume == "refused" else {}),
    )
    try:
        assert child.event()["event"] == "launch"
        ready = child.ready_after(b"(new store)")
        child.type("prompt Y\r")
        stopped = child.ready_after(b"transcript view stopped", after=ready)
        child.type("prompt Z\r")
        child.ready_after(b"disconnect and reopen", after=stopped)
        child.type("\x04")
        assert child.exited() == 0
        lines = screen_rows(child)
    finally:
        child.close()
    assert sum("prompt Y" in line for line in lines) == 1
    assert not any("prompt Z" in line for line in lines)
    users = [
        m.content.value
        for _, _, m in rows(stored(tmp_path))
        if type(m) is AgentUserMessage
    ]
    assert users == ["prompt Y"]


def test_a_store_the_view_refuses_takes_no_input(tmp_path):
    """A continue on an empty conversation leaves a generation before any
    input, which the projection refuses: the TUI says so, runs nothing and
    commits no prompt it could not show."""
    from generation_support import Wire
    from test_product_session import profile

    from pipy_harness.durable_tui import VIEW_REFUSED
    from pipy_harness.native.ui.durable_transcript import UNSUPPORTED_NOTICE
    from pipy_harness.sdk import create_durable_product_session

    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    store = tmp_path / "refused.sqlite"

    async def prepare():
        product = await create_durable_product_session(
            store, workspace=tmp_path, profile=profile(tmp_path, Wire()), tools={}
        )
        try:
            await product.submit_continue()
            # Nothing to answer: the run ends without a provider request.
            assert (await product.resume()).status == "terminal"
        finally:
            await product.close()

    asyncio.run(asyncio.wait_for(prepare(), 60))
    with closing(sqlite3.connect(store)) as db:
        before = db.execute("SELECT COUNT(*) FROM submissions").fetchone()
    child = TuiChild(REOPENED, tmp_path, PIPY_TEST_STORE=str(store))
    try:
        assert child.event()["event"] == "launch"
        ready = child.ready_after(b"cannot show yet")
        child.type("prompt W\r")
        child.ready_after(b"takes no input here", after=ready)
        child.type("\x04")
        assert child.exited() == 0
        lines = screen_rows(child)
    finally:
        child.close()
    assert any(UNSUPPORTED_NOTICE[:30] in line for line in lines)
    assert any(VIEW_REFUSED[:30] in line for line in lines)
    with closing(sqlite3.connect(store)) as db:
        assert db.execute("SELECT COUNT(*) FROM submissions").fetchone() == before
    assert not (tmp_path / "effects.sqlite").exists()
