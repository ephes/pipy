"""DE43f: tool output across the durable modes.

Every mode reads the same committed facts: the TUI paints them, RPC
serializes them, both SDKs and the read-only viewer return them. This file
pins the pieces DE43f adds on top of DE42/DE43a-e:

- A display-only host entry may precede the conversation's first admission,
  as Pi durable v1.5.0 allows (``Tx.appendEntry`` has no admission check;
  ``Conversation.submit`` appends a ``kind``/``data``-only write at once).
  The product binding accepts such a store on every later open.
- The completed view returns display-only entries (``displays``) at their
  committed position without adding them to the model's messages.
- ``pipy durable rpc`` answers ``bash`` as the ordinary RPC does and
  records the execution as a ``bashExecution`` display entry through the host
  commit, so a reopened mode shows it.
- A run's tool output (bounded, with the full output spilled to a file as the
  ordinary loop does) is the same committed result in every mode.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest
from generation_support import Wire
from test_durable_rpc import TextWire, client, isolated  # noqa: F401
from test_initial_submission_identity import create, stores  # noqa: F401
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness.sdk import open_durable_sync_session, open_durable_viewer

RECORD = {
    "command": "echo early",
    "output": "early\n",
    "exitCode": 0,
    "cancelled": False,
    "truncated": False,
}


async def _ignore(_snapshot):
    return None


async def completed(product):
    watch = await product.observe_completed()
    try:
        watch.start(_ignore)
        return await watch.drain()
    finally:
        watch.stop()


def displays(snapshot):
    return [
        (d.entry_id, d.kind, None if d.data is None else d.data.thaw(), d.after)
        for d in snapshot.displays
    ]


def texts(snapshot):
    return [m.decode().content.value for m in snapshot.messages]


async def reopen(path, wire):
    return await api.open_durable_product_session(
        path, workspace=path.parent, profile=profile(path.parent, wire), tools={}
    )


@pytest.mark.usefixtures("stores")
def test_display_entry_before_the_first_admission_reopens(tmp_path):
    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            early = await product.commit(
                lambda tx: tx.append_entry("bashExecution", RECORD)
            )
            snapshot = await completed(product)
            assert snapshot.messages == ()
            assert displays(snapshot) == [(early, "bashExecution", RECORD, 0)]
        # The binding accepts the store with no admission yet.
        async with await reopen(path, wire) as product:
            assert displays(await completed(product)) == [
                (early, "bashExecution", RECORD, 0)
            ]
            await product.submit("first")
            result = await product.resume()
            assert texts(result.completed) == ["first", "done"]
            # The display entry is not part of the model's context.
            sent = wire.calls[0][1]["body"]["messages"]
            assert "echo early" not in str(sent)
            assert [m["role"] for m in sent if m["role"] != "system"] == ["user"]
            late = await product.commit(lambda tx: tx.append_entry("app.note"))
        async with await reopen(path, wire) as product:
            snapshot = await completed(product)
            assert texts(snapshot) == ["first", "done"]
            assert displays(snapshot) == [
                (early, "bashExecution", RECORD, 0),
                (late, "app.note", None, 2),
            ]
            await product.submit("second")
            result = await product.resume()
            assert texts(result.completed) == ["first", "done", "second", "done"]
            assert "echo early" not in str(wire.calls[1][1]["body"]["messages"])
        assert len(wire.calls) == 2

    asyncio.run(asyncio.wait_for(exercise(), 25))


# -- RPC ``bash`` ---------------------------------------------------------


def answered(record, rid):
    return record.get("type") == "response" and record.get("id") == rid


def _ordinary_bash(root, commands):
    """The ordinary ``--mode rpc`` answers for the same ``bash`` commands."""
    from test_native_automation_rpc import _RpcClient  # type: ignore[import-not-found]

    ordinary = _RpcClient(root)
    answers = []
    try:
        for rid, command in commands:
            ordinary.send({"id": rid, "type": "bash", "command": command})
            answers.append(ordinary.collect_until(lambda r, rid=rid: answered(r, rid)))
    finally:
        ordinary.close()
    return answers


BASH = [("b1", "echo hello"), ("b2", "false"), ("b3", "")]


def test_rpc_bash_answers_as_ordinary_and_records_the_execution(client, tmp_path):  # noqa: F811
    ordinary_root = tmp_path / "ordinary"
    ordinary_root.mkdir()
    ordinary = _ordinary_bash(ordinary_root, BASH)
    rpc = client(TextWire())
    answers = []
    for rid, command in BASH:
        rpc.send({"id": rid, "type": "bash", "command": command})
        answers.append(rpc.until(lambda r, rid=rid: answered(r, rid)))
    # The same updates and responses as the ordinary RPC.
    assert answers == ordinary
    assert answers[0][-1]["data"] == {
        "output": "hello\n",
        "exitCode": 0,
        "cancelled": False,
        "truncated": False,
    }
    rpc.send({"id": "p", "type": "prompt", "message": "first"})
    rpc.until(lambda r: r.get("type") == "agent_end")
    rpc.send({"id": "m", "type": "get_messages"})
    (messages,) = [r for r in rpc.until(lambda r: r.get("id") == "m") if "data" in r]
    rpc.send({"id": "s", "type": "get_state"})
    state = rpc.until(lambda r: r.get("id") == "s")[-1]["data"]
    assert rpc.close() == 0
    hello, failed = (
        {"role": "bashExecution", "command": command, **answer[-1]["data"]}
        for (_, command), answer in zip(BASH[:2], answers[:2], strict=True)
    )
    listed = messages["data"]["messages"]
    assert [m["role"] for m in listed] == [
        "bashExecution",
        "bashExecution",
        "user",
        "assistant",
    ]
    assert listed[:2] == [hello, failed]
    # The model saw the prompt only (a bash record is display-only).
    assert listed[3]["content"] == [{"type": "text", "text": "SEEN:first"}]
    assert state["messageCount"] == 4

    # Every other mode shows the same two committed records.
    path = tmp_path / "product.sqlite"
    expected = [
        ("bashExecution", {k: v for k, v in hello.items() if k != "role"}, 0),
        ("bashExecution", {k: v for k, v in failed.items() if k != "role"}, 0),
    ]
    with open_durable_sync_session(path, workspace=tmp_path) as session:
        assert [d[1:] for d in displays(session.completed())] == expected
    viewer = open_durable_viewer(path, workspace=tmp_path)
    try:
        assert [d[1:] for d in displays(viewer.completed())] == expected
    finally:
        viewer.close()


def test_rpc_bash_during_a_run_and_abort_bash_record_once(client, tmp_path):  # noqa: F811
    (tmp_path / "note.txt").write_text("line\n")
    wire = TextWire()
    wire.release.clear()
    rpc = client(wire)
    rpc.send({"id": "p", "type": "prompt", "message": "ROOT"})
    assert rpc.response("p")["success"] is True
    assert wire.entered.wait(10)
    # The host write commits while the run executes.
    rpc.send({"id": "b1", "type": "bash", "command": "echo busy"})
    assert rpc.response("b1")["data"]["output"] == "busy\n"
    wire.release.set()
    rpc.until(lambda r: r.get("type") == "agent_end")
    # A command that never ends by itself is cancelled by abort_bash.
    rpc.send({"id": "b2", "type": "bash", "command": "tail -f note.txt"})
    rpc.until(lambda r: r.get("type") == "bash_execution_update")
    rpc.send({"id": "x", "type": "abort_bash"})
    assert rpc.response("x") == {
        "id": "x",
        "type": "response",
        "command": "abort_bash",
        "success": True,
    }
    cancelled = rpc.response("b2")["data"]
    assert cancelled["cancelled"] is True and cancelled["exitCode"] is None
    rpc.send({"id": "m", "type": "get_messages"})
    listed = rpc.response("m")["data"]["messages"]
    assert rpc.close() == 0
    # Each record once, at its committed place: during the run's provider
    # call, before the answer; the cancelled one after the run.
    assert [m["role"] for m in listed] == [
        "user",
        "bashExecution",
        "assistant",
        "bashExecution",
    ]
    assert listed[1]["command"] == "echo busy"
    assert listed[3] == {
        "role": "bashExecution",
        "command": "tail -f note.txt",
        **cancelled,
    }
    path = tmp_path / "product.sqlite"
    with open_durable_sync_session(path, workspace=tmp_path) as session:
        snapshot = session.completed()
    assert [(d[1], d[3]) for d in displays(snapshot)] == [
        ("bashExecution", 1),
        ("bashExecution", 2),
    ]


# -- TUI transcript --------------------------------------------------------


@pytest.mark.usefixtures("stores")
def test_tui_draws_bash_records_at_their_place_once(tmp_path):
    from test_tui_transcript import Terminal

    from pipy_harness.native.ui.durable_transcript import attach_transcript

    failed = {**RECORD, "command": "false", "output": "", "exitCode": 1}

    async def exercise():
        wire = Wire()
        path = tmp_path / "session.sqlite"
        async with await create(path, wire) as product:
            await product.commit(lambda tx: tx.append_entry("bashExecution", RECORD))
            await product.submit("first")
            await product.resume()
            await product.commit(lambda tx: tx.append_entry("app.other", {"x": 1}))
        async with await reopen(path, wire) as product:
            terminal = Terminal(tmp_path)
            watch = await product.observe_completed()
            feed = attach_transcript(watch, terminal.sink, terminal.transcript)
            reopened = terminal.rows()
            await product.commit(lambda tx: tx.append_entry("bashExecution", failed))
            await feed.watch.drain()
            live = terminal.rows()[len(reopened) :]
            status = list(terminal.transcript.history_blocks[-1][1])
            await feed.watch.drain()
            feed.stop()
            assert terminal.rows()[len(reopened) + len(live) :] == []
        return reopened, live, status

    reopened, live, status = asyncio.run(asyncio.wait_for(exercise(), 25))
    kinds = [kind for kind, _ in reopened]
    # The record before the prompt draws first, the host's own entry draws
    # nothing.
    assert reopened[:2] == [("tool", "echo early"), ("tool_result", "early")]
    assert kinds.count("tool") == 1 and kinds.count("tool_result") == 1
    assert any("first" in line for _, line in reopened[2:])
    assert live == [("tool", "false"), ("tool_result", "")]
    assert status == ["", "(exit 1)"]


# -- a run's bounded tool output in every mode -----------------------------

LINES = 3000


class LongBashWire(Wire):
    """One ``bash`` call printing more lines than the tool keeps."""

    def __init__(self):
        import shlex
        import sys

        super().__init__()
        script = f"print('\\n'.join(f'line {{i}}' for i in range({LINES})))"
        self.command = shlex.join([sys.executable, "-I", "-c", script])

    def post_json(self, url, **kwargs):
        import json

        self.tool_calls = (
            ()
            if any(m["role"] == "tool" for m in kwargs["body"]["messages"])
            else ("bash",)
        )
        response = super().post_json(url, **kwargs)
        if self.tool_calls:
            function = response.body["choices"][0]["message"]["tool_calls"][0][
                "function"
            ]
            function["arguments"] = json.dumps({"command": self.command})
        return response


def _ordinary_bash_result(root, command):
    """The ordinary loop's bash tool on the same command."""
    from pipy_harness.native.tools.base import (
        ToolContext,
        ToolRequest,
        make_tool_request_id,
    )
    from pipy_harness.native.tools.bash import BashTool

    tool = BashTool()
    return tool.invoke(
        ToolRequest(
            tool_request_id=make_tool_request_id(),
            tool_name="bash",
            arguments={"command": command},
        ),
        ToolContext(workspace_root=root),
    )


def test_bounded_bash_output_is_the_same_committed_result_in_every_mode(
    client,  # noqa: F811
    tmp_path,
):
    from test_tui_transcript import Terminal

    from pipy_harness.native.automation.serialize import serialize_message
    from pipy_harness.native.tools.truncate import truncate_tail
    from pipy_harness.native.ui.durable_transcript import attach_transcript

    path = tmp_path / "product.sqlite"
    wire = LongBashWire()

    async def run():
        product = await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire)
        )
        try:
            await product.submit("run it")
            return await product.resume()
        finally:
            await product.close()

    result = asyncio.run(asyncio.wait_for(run(), 60))
    (tool,) = [m for m in result.completed.messages if m.tool_output is not None]
    message = tool.decode()
    spill = Path(message.details["fullOutputPath"])
    assert spill.read_text().splitlines()[-1] == f"line {LINES - 1}"
    assert len(spill.read_text().splitlines()) == LINES

    # The ordinary bash tool keeps the last 2000 lines and spills the rest;
    # the durable projection bounds that text once more to its window, with
    # its notice (Pi durable ``boundContent``).
    ordinary = _ordinary_bash_result(tmp_path, wire.command)
    try:
        ordinary_spill = ordinary.details["fullOutputPath"]
        assert message.details == {
            **ordinary.details,
            "fullOutputPath": str(spill),
        }
        expected = truncate_tail(
            ordinary.output_text.replace(ordinary_spill, str(spill)),
            max_bytes=50 * 1024,
            max_lines=2000,
        ).content
        assert message.content.value == (
            expected + "\n<harness>\n[tool output truncated]\n</harness>"
        )
    finally:
        Path(ordinary_spill).unlink(missing_ok=True)

    # The sync SDK and the viewer read the same committed result.
    with open_durable_sync_session(path, workspace=tmp_path) as session:
        assert session.completed().messages == result.completed.messages
    viewer = open_durable_viewer(path, workspace=tmp_path)
    try:
        assert viewer.completed().messages == result.completed.messages
    finally:
        viewer.close()

    # RPC replays it in its tool_execution_end event and lists it.
    rpc = client(TextWire())
    rpc.send({"id": "m", "type": "get_messages"})
    replayed = rpc.until(lambda r: answered(r, "m"))
    assert rpc.close() == 0
    serialized = serialize_message(message)
    assert replayed[-1]["data"]["messages"][2] == serialized
    (end,) = [r for r in replayed if r["type"] == "tool_execution_end"]
    assert end["result"]["content"] == serialized["content"]
    assert end["result"]["details"] == message.details

    # The TUI draws the same result's tail once.
    async def paint():
        product = await api.open_durable_product_session(path, workspace=tmp_path)
        try:
            terminal = Terminal(tmp_path)
            watch = await product.observe_completed()
            feed = attach_transcript(watch, terminal.sink, terminal.transcript)
            feed.stop()
            return terminal
        finally:
            await product.close()

    terminal = asyncio.run(asyncio.wait_for(paint(), 30))
    shown = "\n".join(
        "\n".join(lines) for kind, lines in terminal.transcript.history_blocks
    )
    # The ordinary renderer's collapsed bash box: the output's tail and the
    # truncation summary naming the spill file, once.
    assert (
        shown.count(f"[Full output: {spill}. Truncated: showing 2000 of {LINES} lines]")
        == 1
    )
    assert shown.count("[tool output truncated]") == 1
    spill.unlink()


# -- SIGKILL of the RPC process around a ``bash`` record ---------------------

RPC_BASH = r"""
import threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from generation_support import SPEC, Wire
from pipy_harness.sdk import DurableProviderProfile
from pipy_harness import durable_cli
from pipy_harness.durable_rpc import run_durable_rpc
from pipy_harness.native.automation.durable_args import parse_args
from pipy_harness.native.durable import sqlite
root = Path(sys.argv[1]); cut = sys.argv[3]
profile = DurableProviderProfile(SPEC, auth_path=root/'auth.json', env={},
    runtime_api_key='fixture-key', http_client=Wire())
durable_cli.build_profile = lambda _: profile
def committed(db):
    rows = [sqlite._decode(r[0]) for r in db.execute('SELECT record FROM entries')]
    if cut == 'record' and any(r['kind'] == 'bashExecution' for r in rows):
        say('record')
        threading.Event().wait()
sqlite._after_commit = committed
class Tee:
    def __init__(self): self.pending = b''
    def write(self, data):
        self.pending += data
        while b'\n' in self.pending:
            line, self.pending = self.pending.split(b'\n', 1)
            record = json.loads(line)
            say('rpc', record=record)
            if cut == 'command' and record['type'] == 'bash_execution_update':
                threading.Event().wait()
        return len(data)
    def flush(self): pass
r, w = os.pipe()
os.write(w, (json.dumps({'id': 'b', 'type': 'bash', 'command': 'cat input.fifo'
    if cut == 'command' else 'echo recorded'}) + '\n').encode())
args = parse_args(['rpc', '--store', str(root/'product.sqlite'), '--workspace', str(root),
    '--provider', 'openai', '--model', 'gpt-test'])
run_durable_rpc(args, stdin=os.fdopen(r, 'r'), stdout_buffer=Tee(), error_stream=sys.stderr)
raise AssertionError('required kill barrier absent')
"""


def _workspace_pids(workspace: Path) -> list[int]:
    """Live processes whose current directory is this test's private workspace."""
    import subprocess
    import sys

    if sys.platform == "darwin":
        result = subprocess.run(
            ["lsof", "-nP", "-w", "-a", "-d", "cwd", "-t", str(workspace)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        # lsof exits 1 when no process matches.
        assert result.returncode in (0, 1) and not result.stderr, result.stderr
        return [int(pid) for pid in result.stdout.split()]
    cwd = str(workspace.resolve())
    pids = []
    for process in Path("/proc").iterdir():
        if process.name.isdecimal():
            try:
                if os.readlink(process / "cwd") == cwd:
                    pids.append(int(process.name))
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
    return pids


@pytest.fixture
def rpc_bash_input(tmp_path):
    # cat emits the first update, then blocks until the last writer closes.
    fifo = tmp_path / "input.fifo"
    os.mkfifo(fifo, 0o600)
    with os.fdopen(os.open(fifo, os.O_RDWR), "wb", buffering=0) as writer:
        writer.write(b"line\n")
        yield
    deadline = time.monotonic() + 10
    while (survivors := _workspace_pids(tmp_path)) and time.monotonic() < deadline:
        # Failure before the first update can leave cat opening the FIFO
        # after our writer closed. Pair that open and give it EOF as well.
        os.close(os.open(fifo, os.O_RDWR))
        time.sleep(0.05)
    assert not survivors, (tmp_path, survivors)


@pytest.mark.usefixtures("rpc_bash_input")
@pytest.mark.parametrize("cut", ["command", "record"])
def test_killed_rpc_bash_leaves_at_most_one_record_for_the_next_mode(tmp_path, cut):
    import signal

    from sqlite_child_support import Child
    from test_product_process import SUPPORT

    with Child(
        RPC_BASH, str(tmp_path), SUPPORT, cut, home=tmp_path, cwd=tmp_path
    ) as child:
        update = child.expect("rpc")["record"]
        assert update["type"] == "bash_execution_update"
        assert update["delta"] == ("line\n" if cut == "command" else "recorded\n")
        if cut == "record":
            # Killed after the record's commit, before the response.
            child.expect("record")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    path = tmp_path / "product.sqlite"
    with open_durable_sync_session(path, workspace=tmp_path) as session:
        snapshot = session.completed()
        # Nothing to resume: a bash command is no durable work.
        assert session.inspect().tasks == ()
    assert snapshot.messages == ()
    # The read-only viewer opens the same store and reads the same view.
    viewer = open_durable_viewer(path, workspace=tmp_path)
    try:
        assert viewer.completed().displays == snapshot.displays
        assert viewer.inspect().tasks == ()
    finally:
        viewer.close()
    if cut == "command":
        # Killed before its record committed: no record, nothing runs again.
        assert snapshot.displays == ()
    else:
        assert displays(snapshot) == [
            (
                snapshot.displays[0].entry_id,
                "bashExecution",
                {
                    "command": "echo recorded",
                    "output": "recorded\n",
                    "exitCode": 0,
                    "cancelled": False,
                    "truncated": False,
                },
                0,
            )
        ]
