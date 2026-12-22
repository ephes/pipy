"""DE43g: one store handed between the TUI, RPC and the synchronous SDK.

Each mode runs in its own process with a private HOME, config, theme,
sessions root, SQLite store and effects database (the DE42 setup); the
fixture wire and the counted tools of ``tool_support`` are bound at the
provider and tool boundaries. Every prompt runs one tool round (``keyed``,
the unsafe tool, then ``later``) and an answer naming the prompt. A mode is
cut by SIGKILL while its run's ``keyed`` call is blocked after its effect,
before its receipt; the barrier blocks after reporting, so the cut is
deterministic.

Forward: the TUI starts prompt A and is killed in A's tool call; RPC resumes
A once, records a ``bash`` command and is killed in B's tool call; the sync
SDK finishes B, admits C and is killed in C's tool call; the TUI reopens,
finishes C and answers D. Reverse: the sync SDK starts, RPC continues, the
TUI is killed in C, and the sync SDK finishes C and answers D.

Both ways: each interrupted call settles once as one uncertain error result
under its original call, no tool effect repeats, every prompt and answer is
there once, the bash record once, a later open runs nothing, and no JSONL
session tree exists. Linux and macOS only (POSIX PTY).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
import test_tui_process
from sqlite_child_support import SEQUENTIAL_ROUNDS, Child
from test_tui_process import LAUNCH, PRELUDE, TuiChild, screen_rows
from tool_support import counts

from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.durable.tool_output_values import INTERRUPTED_TEXT
from pipy_harness.sdk import open_durable_product_session, open_durable_viewer

pytestmark = pytest.mark.skipif(
    sys.platform.startswith("win"), reason="POSIX PTY acceptance"
)

SUPPORT = str(Path(__file__).parent)
BASH = "echo handover"

# Every mode's tools, wire and profile. The barrier reports the cut and
# blocks; the test kills the process there.
FIXTURE = r"""
import threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
# The DE42 private setup for every mode (the TUI child already has it).
_root = Path(sys.argv[1])
os.environ.update({
    "HOME": str(_root / "home"),
    "PIPY_CONFIG_HOME": str(_root / "config"),
    "PIPY_NATIVE_THEME_PATH": str(_root / "state" / "native-theme.json"),
    "PIPY_NATIVE_SESSIONS_ROOT": str(_root / "state"),
    "PIPY_SESSION_DIR": str(_root / "state" / "archive"),
    "PIPY_NATIVE_WRITER_LOCK_DIR": str(_root / "locks"),
})
from generation_support import SPEC, Wire, JsonResponse
from tool_support import Keyed, counts, database
from pipy_harness.sdk import DurableProviderProfile
from pipy_harness.native.durable.tool_execution import ToolRegistration
root = Path(sys.argv[1]); cut = sys.argv[3]; database(root)
def barrier(stage):
    say(stage, counts=counts(root))
    threading.Event().wait()
ports = [Keyed(root, name, barrier=barrier,
    cut='effect' if cut == 'effect' and name == 'keyed' else '')
    for name in ('keyed', 'later')]
registry = {p.definition.name: ToolRegistration(p, 'fixture.' + p.definition.name, '1')
    for p in ports}
class PerRun(Wire):
    # A tool round at the start of every run, then the answer naming the
    # run's prompt.
    def post_json(self, url, **kwargs):
        import copy, sqlite3
        with sqlite3.connect(root / 'effects.sqlite') as db:
            db.execute('INSERT INTO providers VALUES (?)',
                (json.dumps(kwargs['body'], sort_keys=True),))
        messages = kwargs['body']['messages']
        self.tool_calls = ('keyed', 'later') if messages[-1]['role'] == 'user' else ()
        response = super().post_json(url, **kwargs)
        if self.tool_calls:
            return response
        text = [m for m in messages if m['role'] == 'user'][-1]['content']
        if isinstance(text, list):
            text = ''.join(part.get('text', '') for part in text)
        body = copy.deepcopy(dict(response.body))
        body['choices'][0]['message']['content'] = 'answer-for ' + text.split()[-1]
        return JsonResponse(200, body)
wire = PerRun()
profile = DurableProviderProfile(SPEC, auth_path=root / 'auth.json', env={},
    runtime_api_key='fixture-key', http_client=wire)
"""

TUI = PRELUDE + FIXTURE + LAUNCH

RPC = (
    FIXTURE
    + r"""
from pipy_harness import durable_cli, durable_product_store
from pipy_harness.durable_rpc import run_durable_rpc
from pipy_harness.native.automation.durable_args import parse_args
durable_cli.build_profile = lambda _: profile
durable_product_store.builtin_registrations = lambda: registry
class Tee:
    # Each RPC output line as a child event.
    def __init__(self): self.pending = b''
    def write(self, data):
        self.pending += data
        while b'\n' in self.pending:
            line, self.pending = self.pending.split(b'\n', 1)
            say('rpc', record=json.loads(line))
        return len(data)
    def flush(self): pass
args = parse_args(['rpc', '--store', str(root / 'product.sqlite'), '--workspace',
    str(root), '--provider', 'openai', '--model', 'gpt-test'])
code = run_durable_rpc(args, stdin=sys.stdin, stdout_buffer=Tee(), error_stream=sys.stderr)
say('exit', code=code)
"""
)

SDK = (
    FIXTURE
    + r"""
from pipy_harness.sdk import create_durable_sync_session, open_durable_sync_session
path = root / 'product.sqlite'
factory = open_durable_sync_session if path.exists() else create_durable_sync_session
with factory(path, workspace=root, profile=profile, tools=registry) as session:
    for step in json.loads(sys.argv[4]):
        if step == 'resume':
            result = session.resume()
            say('resumed', status=result.status)
        else:
            session.submit(step)
say('done', counts=counts(root))
"""
)


def _until(child: Child, name: str, predicate=lambda event: True) -> dict:
    """Read child events until ``name`` matches; return that event."""
    while True:
        event = child.next_event()
        if event["event"] == name and predicate(event):
            return event


def _killed(child: Child) -> None:
    child.kill_child_only()
    assert child.wait() == -signal.SIGKILL
    child.wait_stdout_eof()


def _tui_child(root: Path, cut: str) -> TuiChild:
    # A child killed at one call's effect runs the round's calls one at a
    # time (DE25e), so the cut is that call's alone.
    return TuiChild(
        PRELUDE + SEQUENTIAL_ROUNDS + FIXTURE + LAUNCH if cut else TUI, root, cut
    )


def sdk(root: Path, steps: list[str], *, cut: str) -> dict:
    """Run the sync SDK steps; with ``cut``, kill at the tool's effect."""
    with Child(
        SDK,
        str(root),
        SUPPORT,
        cut,
        json.dumps(steps),
        home=root,
        sequential_rounds=bool(cut),
    ) as child:
        if cut:
            at = child.expect("effect") if steps[0] != "resume" else None
            if at is None:
                assert child.expect("resumed")["status"] == "terminal"
                at = child.expect("effect")
            _killed(child)
            return at
        for step in steps:
            if step == "resume":
                assert child.expect("resumed")["status"] == "terminal"
        done = child.expect("done")
        assert child.wait() == 0
        child.wait_stdout_eof()
        return done


def rpc(root: Path) -> list[dict]:
    """Resume the killed run, record ``bash``, start B and kill in its tool."""
    with Child(
        RPC, str(root), SUPPORT, "effect", home=root, sequential_rounds=True
    ) as child:
        records = []

        def record(predicate) -> dict:
            while True:
                event = child.next_event()
                assert event["event"] == "rpc", event
                records.append(event["record"])
                if predicate(event["record"]):
                    return event["record"]

        # Startup replays the store and resumes the unfinished run once.
        record(lambda r: r["type"] == "agent_end")
        child.send(json.dumps({"id": "b", "type": "bash", "command": BASH}))
        answer = record(lambda r: r.get("id") == "b" and r["type"] == "response")
        assert answer["data"]["output"] == "handover\n", answer
        # RPC lists the resumed run once, its cut call as one uncertain
        # result, and the bash record after it.
        child.send(json.dumps({"id": "m", "type": "get_messages"}))
        listed = record(lambda r: r.get("id") == "m")["data"]["messages"]
        assert [m["role"] for m in listed] == [
            "user",
            "assistant",
            "toolResult",
            "toolResult",
            "assistant",
            "bashExecution",
        ]
        assert [r["isError"] for r in listed if r["role"] == "toolResult"] == [
            True,
            False,
        ]
        assert listed[-2]["content"] == [{"type": "text", "text": "answer-for A"}]
        assert listed[-1]["command"] == BASH
        child.send(json.dumps({"id": "B", "type": "prompt", "message": "prompt B"}))
        assert record(lambda r: r.get("id") == "B")["success"] is True
        while True:
            event = child.next_event()
            if event["event"] == "effect":
                break
            records.append(event["record"])
        _killed(child)
        return records


def stored(root: Path):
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


def assert_handed_over(root: Path) -> None:
    """Every prompt, answer and record once; one uncertain result per cut."""
    snapshot = stored(root)
    messages = [m.decode() for m in snapshot.messages]
    users = [m.content.value for m in messages if type(m) is AgentUserMessage]
    assert users == ["prompt A", "prompt B", "prompt C", "prompt D"]
    answers = [
        m.content.value
        for m in messages
        if type(m) is AgentAssistantMessage and not m.tool_calls
    ]
    assert answers == [f"answer-for {x}" for x in "ABCD"]
    results = [m for m in messages if type(m) is AgentToolResultMessage]
    # Two calls per run, each with one result; the three cut keyed calls
    # settled as uncertain errors, nothing else failed.
    assert len(results) == 8
    assert len({m.provider_correlation_id for m in results}) == 2
    uncertain = [m for m in results if m.is_error]
    assert [m.tool_name for m in uncertain] == ["keyed"] * 3
    assert all(INTERRUPTED_TEXT in m.content.value for m in uncertain)
    assert len({link.run_id for link in snapshot.runs}) == 4
    assert [(d.kind, d.data.thaw()["command"]) for d in snapshot.displays] == [
        ("bashExecution", BASH)
    ]
    # No effect repeated: one invocation per durable call key, four runs of
    # two calls, two provider requests per run (every cut followed its
    # receipt).
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        keys = db.execute("SELECT key, COUNT(*) FROM calls GROUP BY key").fetchall()
    assert len(keys) == 8 and all(n == 1 for _, n in keys)
    assert counts(root) == {
        "calls": 8,
        "applications": 8,
        "prepares": 8,
        "providers": 8,
    }
    # A later open, as the viewer and as a writer, runs nothing.
    viewer = open_durable_viewer(root / "product.sqlite", workspace=root)
    try:
        assert viewer.completed().messages == snapshot.messages
    finally:
        viewer.close()
    assert stored(root).messages == snapshot.messages
    assert counts(root)["calls"] == 8
    assert not list(root.rglob("*.jsonl"))


def assert_screen_once(lines: list[str], texts: list[str]) -> None:
    for text in texts:
        found = [line for line in lines if text in line]
        assert len(found) == 1, (text, lines)


@pytest.fixture(autouse=True)
def tall_terminal(monkeypatch):
    """Four runs of a tool round each: keep the whole transcript in view."""
    monkeypatch.setattr(test_tui_process, "ROWS", 200)


def _setup(root: Path) -> None:
    for name in ("home", "config", "state"):
        (root / name).mkdir()


def test_tui_rpc_sync_sdk_tui_hand_over_one_store(tmp_path):
    _setup(tmp_path)
    # 1. TUI: prompt A, killed in A's tool call.
    child = _tui_child(tmp_path, "effect")
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"(new store)")
        child.type("prompt A\r")
        assert child.event()["event"] == "effect"
        os.kill(child.process.pid, signal.SIGKILL)
        assert child.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        child.close()
    # 2. RPC: resumes A once, records bash, killed in B's tool call.
    records = rpc(tmp_path)
    ends = [r for r in records if r["type"] == "agent_end"]
    assert len(ends) == 1
    # 3. Sync SDK: B finishes, C is admitted and killed in its tool call.
    sdk(tmp_path, ["resume", "prompt C", "resume"], cut="effect")
    # 4. TUI: resumes C once, then prompt D is a new run.
    child = _tui_child(tmp_path, "")
    try:
        assert child.event()["event"] == "launch"
        answered = child.ready_after(b"answer-for C")
        child.type("prompt D\r")
        child.ready_after(b"answer-for D", after=answered)
        child.type("\x04")
        assert child.exited() == 0
        lines = screen_rows(child)
    finally:
        child.close()
    assert_screen_once(
        lines,
        [f"prompt {x}" for x in "ABCD"] + [f"answer-for {x}" for x in "ABCD"] + [BASH],
    )
    first = INTERRUPTED_TEXT.splitlines()[0][:40]
    assert sum(first in line for line in lines) == 3
    assert_handed_over(tmp_path)


def test_sync_sdk_rpc_tui_sync_sdk_hand_over_one_store(tmp_path):
    _setup(tmp_path)
    # 1. Sync SDK: prompt A, killed in A's tool call.
    sdk(tmp_path, ["prompt A", "resume"], cut="effect")
    # 2. RPC: resumes A once, records bash, killed in B's tool call.
    rpc(tmp_path)
    # 3. TUI: resumes B once, prompt C killed in its tool call.
    child = _tui_child(tmp_path, "effect")
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"answer-for B")
        assert_screen_once(
            screen_rows(child),
            ["prompt A", "answer-for A", BASH, "prompt B", "answer-for B"],
        )
        child.type("prompt C\r")
        assert child.event()["event"] == "effect"
        os.kill(child.process.pid, signal.SIGKILL)
        assert child.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        child.close()
    # 4. Sync SDK: C finishes, prompt D is a new run.
    sdk(tmp_path, ["resume", "prompt D", "resume"], cut="")
    assert_handed_over(tmp_path)
