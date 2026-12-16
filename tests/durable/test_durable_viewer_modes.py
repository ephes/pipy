"""DE43d2: read-only viewer modes of ``pipy durable rpc`` and ``pipy durable tui``.

Both modes open the store through the SDK viewer (DE43d, option A): no store
lease, one read-only SQLite connection, committed state only. They draw
events and rows from polled viewer snapshots, never write, recover, resume or
run anything, and refuse every command that would write or execute with
``read_only``.

- RPC: the replay equals the writer's events under the same ``durableKey``;
  the reads answer as the writer answers them; write commands refuse
  ``read_only`` with the tables unchanged; beside a live writer process the
  viewer writes the run's later events by polling, and across a SIGKILL of
  the writer and the next writer's recovery it writes the recovered run once.
- TUI: a real PTY beside a writer process blocked in a tool call; typed lines
  are not sent; SIGKILL of the writer, the next writer's recovery painted
  once; ``/quit`` restores the terminal.
- Polled snapshots skip intermediate commits: on Memory and SQLite the
  coalesced final snapshot projects exactly the events and rows of every
  per-commit snapshot.

Product stores are SQLite only (the factories and the viewer take a path), so
the Memory variant is the projection below the product layer.
"""

from __future__ import annotations

import asyncio
import codecs
import io
import json
import os
import queue
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from generation_support import SPEC
from sqlite_child_support import Child
from test_durable_rpc import Client, TextWire, strip_keys
from test_durable_viewer import table_digest, wal_size
from test_initial_submission_identity import stores  # noqa: F401
from test_product_process import (
    PROGRAM,
    REOPEN,
    SUPPORT,
    assert_interrupted_recovery,
    interrupted_authority,
)
from test_product_session import profile, tools
from test_tui_process import PRELUDE, TuiChild, restored, screen_rows
from test_tui_transcript import Terminal
from tool_support import CountedWire, counts

from pipy_harness import durable_product_api as api
from pipy_harness.native.automation.durable_args import DurableCLIError, parse_args
from pipy_harness.native.automation.jsonl import JsonlLineBuffer, JsonlWriter
from pipy_harness.native.durable.tool_output_values import INTERRUPTED_TEXT


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))


# -- arguments ----------------------------------------------------------------


@pytest.mark.parametrize("action", ["rpc", "tui"])
def test_read_only_needs_no_profile_and_refuses_one(action):
    command = parse_args(
        [action, "--read-only", "--store", "s.sqlite", "--workspace", "."]
    )
    assert command.read_only and command.provider is None
    assert not parse_args(
        [action, "--store", "s.sqlite", "--workspace", "."]
        + ["--provider", "openai", "--model", "m"]
    ).read_only
    for extra in (
        ["--provider", "openai", "--model", "m"],
        ["--thinking", "high"],
        ["--no-tools"],
        ["--restart-limit", "3"],
    ):
        with pytest.raises(DurableCLIError):
            parse_args(
                [action, "--read-only", "--store", "s", "--workspace", "."] + extra
            )
    # Without the flag the profile stays required.
    with pytest.raises(DurableCLIError):
        parse_args([action, "--store", "s.sqlite", "--workspace", "."])
    with pytest.raises(DurableCLIError):
        parse_args([action, "--read-only", "--store", "s.sqlite"])


def test_read_only_is_only_a_mode_of_rpc_and_tui():
    with pytest.raises(DurableCLIError):
        parse_args(
            ["start", "--read-only", "--store", "s", "--workspace", "."]
            + ["--provider", "openai", "--model", "m", "--prompt", "x"]
        )


# -- RPC ----------------------------------------------------------------------


class ViewerClient:
    """One in-process read-only RPC server over real OS pipes."""

    def __init__(self, root: Path, *, poll: float = 0.02) -> None:
        from pipy_harness.durable_rpc_viewer import DurableRpcViewer

        stdin_r, stdin_w = os.pipe()
        stdout_r, stdout_w = os.pipe()
        self._stdin = os.fdopen(stdin_w, "w")
        self._stdout = os.fdopen(stdout_r, "rb")
        self._server_in = os.fdopen(stdin_r, "r")
        self._server_out = os.fdopen(stdout_w, "wb")
        self.errors = root / "viewer-errors.txt"
        self._error = self.errors.open("a")
        self.server = DurableRpcViewer(
            root / "product.sqlite",
            root,
            stdin=self._server_in,
            stdout_buffer=self._server_out,
            error_stream=self._error,
            poll_interval=poll,
        )
        self.records: queue.Queue[dict[str, Any]] = queue.Queue()
        self.code: int | None = None
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._reader.start()
        self._thread.start()

    def _run(self) -> None:
        try:
            self.code = self.server.run()
        finally:
            self._server_out.close()

    def _read(self) -> None:
        buffer = JsonlLineBuffer()
        decoder = codecs.getincrementaldecoder("utf-8")()
        while True:
            chunk = self._stdout.read1(65536)
            if not chunk:
                return
            for line in buffer.feed(decoder.decode(chunk)):
                self.records.put(json.loads(line))

    def send(self, command: dict[str, Any] | str) -> None:
        text = command if isinstance(command, str) else json.dumps(command)
        self._stdin.write(text + "\n")
        self._stdin.flush()

    def until(self, predicate, timeout: float = 30.0) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                record = self.records.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                break
            collected.append(record)
            if predicate(record):
                return collected
        raise AssertionError(f"timed out; collected {collected}")

    def ask(self, command: dict[str, Any]) -> tuple[list[dict[str, Any]], dict]:
        """The events written before the response, and the response."""
        self.send(command)
        records = self.until(
            lambda r: r.get("type") == "response" and r.get("id") == command["id"]
        )
        return records[:-1], records[-1]

    def close(self) -> int | None:
        self._stdin.close()
        self._thread.join(timeout=30)
        assert not self._thread.is_alive(), "read-only RPC did not stop after EOF"
        self._reader.join(timeout=10)
        self._stdout.close()
        self._server_in.close()
        self._error.close()
        return self.code


@pytest.fixture()
def viewer(tmp_path):
    made: list[ViewerClient] = []

    def start(**options):
        client = ViewerClient(tmp_path, **options)
        made.append(client)
        return client

    yield start
    for client in made:
        if client._thread.is_alive():
            client.close()


def poll_threads():
    return [t for t in threading.enumerate() if t.name.startswith("pipy-durable-view")]


def writer_answers(rpc: Client) -> dict[str, dict]:
    answers = {}
    for name in ("get_messages", "get_state", "get_session_stats"):
        rpc.send({"id": name, "type": name})
        answers[name] = rpc.response(name)
    rpc.send({"id": "last", "type": "get_last_assistant_text"})
    answers["get_last_assistant_text"] = rpc.response("last")
    return answers


def test_viewer_rpc_replays_the_writer_events_and_answers_reads(
    tmp_path,
    viewer,
):
    writer = Client(tmp_path, TextWire())
    writer.send({"id": "p", "type": "prompt", "message": "ROOT words"})
    live = writer.until(lambda r: r.get("type") == "agent_end")[1:]
    expected = writer_answers(writer)
    assert writer.close() == 0
    digest = table_digest(tmp_path / "product.sqlite")

    view = viewer()
    replay, messages = view.ask({"id": "get_messages", "type": "get_messages"})
    # The same events under the same keys, before the first answer.
    assert replay == live
    assert messages == expected["get_messages"]
    for name in ("get_session_stats",):
        assert view.ask({"id": name, "type": name}) == ([], expected[name])
    assert view.ask({"id": "last", "type": "get_last_assistant_text"}) == (
        [],
        expected["get_last_assistant_text"],
    )
    _, state = view.ask({"id": "get_state", "type": "get_state"})
    written = expected["get_state"]["data"]
    assert state["success"] is True
    assert state["data"] == {
        **written,
        # The store's committed selection; the writer's thinking level is not
        # recorded in the store.
        "model": {"provider": SPEC.provider_name, "id": SPEC.model_id},
        "thinkingLevel": None,
        "isStreaming": False,
    }
    _, commands = view.ask({"id": "c", "type": "get_commands"})
    assert commands["data"] == {"commands": []}
    assert view.close() == 0
    assert poll_threads() == []
    assert table_digest(tmp_path / "product.sqlite") == digest


WRITES = [
    {"type": "prompt", "message": "hello"},
    {"type": "bash", "command": "touch ran-here"},
    {"type": "abort_bash"},
    {"type": "compact"},
    {"type": "steer", "message": "x"},
    {"type": "follow_up", "message": "x"},
    {"type": "abort"},
    {"type": "abort_retry"},
    {"type": "set_model", "provider": "openai", "modelId": "m"},
    {"type": "cycle_model"},
    {"type": "set_thinking_level", "level": "high"},
    {"type": "cycle_thinking_level"},
    {"type": "set_steering_mode", "mode": "all"},
    {"type": "set_follow_up_mode", "mode": "all"},
    {"type": "set_auto_compaction", "enabled": True},
    {"type": "set_auto_retry", "enabled": True},
]


def test_viewer_rpc_refuses_writes_with_read_only_and_writes_nothing(tmp_path, viewer):
    writer = Client(tmp_path, TextWire())
    writer.send({"id": "p", "type": "prompt", "message": "ROOT"})
    writer.until(lambda r: r.get("type") == "agent_end")
    assert writer.close() == 0
    path = tmp_path / "product.sqlite"
    digest = table_digest(path)

    view = viewer()
    view.ask({"id": "m", "type": "get_messages"})
    for index, command in enumerate(WRITES):
        events, answer = view.ask({"id": f"w{index}", **command})
        assert events == []
        assert answer == {
            "id": f"w{index}",
            "type": "response",
            "command": command["type"],
            "success": False,
            "error": "read_only",
        }
    # Commands neither mode serves stay ``unsupported``; framing errors are
    # the ordinary ones.
    _, other = view.ask({"id": "n", "type": "new_session"})
    assert other["error"] == "unsupported" and other["success"] is False
    view.send({"id": "u", "type": "no_such_command"})
    (unknown,) = view.until(lambda r: r.get("type") == "response")
    assert unknown == {
        "type": "response",
        "command": "no_such_command",
        "success": False,
        "error": "Unknown command: no_such_command",
    }
    view.send("{not json")
    (parse,) = view.until(lambda r: r.get("type") == "response")
    assert parse["command"] == "parse" and parse["success"] is False
    assert view.close() == 0
    assert table_digest(path) == digest
    assert not (tmp_path / "ran-here").exists()


def test_viewer_rpc_refuses_a_missing_or_foreign_store_before_reading(tmp_path):
    from pipy_harness.durable_rpc_viewer import DurableRpcViewer

    stdin = io.StringIO('{"id": "s", "type": "get_state"}\n')
    out = io.BytesIO()
    err = io.StringIO()
    server = DurableRpcViewer(
        tmp_path / "absent.sqlite",
        tmp_path,
        stdin=stdin,
        stdout_buffer=out,
        error_stream=err,
    )
    assert server.run() == 1
    assert out.getvalue() == b""
    assert err.getvalue() == "Durable command unavailable: not_found\n"
    assert stdin.read() == '{"id": "s", "type": "get_state"}\n'
    assert not (tmp_path / "absent.sqlite").exists()


def test_viewer_rpc_refuses_a_foreign_file_and_a_store_this_process_writes(
    tmp_path,
):
    import sqlite3
    from contextlib import closing

    from pipy_harness.durable_rpc_viewer import DurableRpcViewer
    from pipy_harness.sdk import create_durable_sync_session

    def serve(store):
        stdin = io.StringIO('{"id": "s", "type": "get_state"}\n')
        out, err = io.BytesIO(), io.StringIO()
        code = DurableRpcViewer(
            store, tmp_path, stdin=stdin, stdout_buffer=out, error_stream=err
        ).run()
        assert out.getvalue() == b"" and stdin.read() != ""
        return code, err.getvalue()

    foreign = tmp_path / "foreign.sqlite"
    with closing(sqlite3.connect(foreign)) as db:
        db.execute("CREATE TABLE t (x)")
        db.commit()
    assert serve(foreign) == (1, "Durable command unavailable: incompatible\n")
    path = tmp_path / "product.sqlite"
    with create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, TextWire()), tools={}
    ):
        assert serve(path) == (1, "Durable command unavailable: busy\n")


def test_compacting_leaves_the_change_mark_and_reads_with_its_view(
    tmp_path, monkeypatch
):
    """A read of the compaction flag must not hide a commit from a follower
    that polls ``changed()``; the RPC reads take the view and the flag from
    one committed state."""
    from pipy_harness.sdk import create_durable_sync_session, open_durable_viewer

    path = tmp_path / "product.sqlite"
    create_durable_sync_session(
        path, workspace=tmp_path, profile=profile(tmp_path, TextWire()), tools={}
    ).close()
    with open_durable_viewer(path, workspace=tmp_path) as viewer:
        version = [10]
        monkeypatch.setattr(viewer, "_version", lambda: version[0])
        viewer.completed()
        assert not viewer.changed()
        version[0] = 11  # another connection committed
        assert viewer.compacting() is False
        assert viewer.changed()
        snapshot, compacting = viewer.completed_compacting()
        assert snapshot.messages == () and compacting is False
        assert not viewer.changed()


def test_viewer_rpc_beside_a_live_writer_process_writes_its_later_events(
    tmp_path, viewer
):
    """The writer process holds the store, blocked right after its
    admission: the viewer replays the admitted input, reports the run as
    streaming and writes the run's later events by polling alone."""
    with Child(PROGRAM, str(tmp_path), SUPPORT, "admission", home=tmp_path) as child:
        child.expect("admission")
        view = viewer()
        replay, state = view.ask({"id": "s", "type": "get_state"})
        assert [r["type"] for r in replay] == [
            "agent_start",
            "turn_start",
            "message_start",
            "message_end",
        ]
        assert state["data"]["isStreaming"] is True
        assert state["data"]["messageCount"] == 1
        child.send("release")
        # The fixture program raises once its run returned.
        assert child.wait() == 1
        child.wait_stdout_eof()
        later = view.until(lambda r: r.get("type") == "agent_end")
    assert [r["type"] for r in later].count("agent_end") == 1
    assert all("durableKey" in r for r in replay + later)
    _, state = view.ask({"id": "s2", "type": "get_state"})
    assert state["data"]["isStreaming"] is False
    assert state["data"]["messageCount"] == 5
    assert view.close() == 0
    # A fresh viewer replays exactly what this one wrote, under the same keys.
    again = viewer()
    replayed, _ = again.ask({"id": "m", "type": "get_messages"})
    assert replayed == replay + later
    assert again.close() == 0


def test_viewer_rpc_across_a_writer_sigkill_and_the_next_writers_recovery(
    tmp_path, viewer
):
    """Beside a writer killed after the unsafe tool's effect, the viewer
    writes nothing to the store and resumes nothing; when the next writer
    process recovers the run, the viewer writes that recovery once."""
    path = tmp_path / "product.sqlite"
    with Child(
        PROGRAM,
        str(tmp_path),
        SUPPORT,
        "effect",
        home=tmp_path,
        sequential_rounds=True,
    ) as child:
        before = child.expect("effect")
        view = viewer()
        replay, _ = view.ask({"id": "m0", "type": "get_messages"})
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    crash_wal = wal_size(path)
    digest = table_digest(path)
    authority = interrupted_authority(tmp_path, "effect")
    # Nothing recovers while only the viewer has the store open.
    _, state = view.ask({"id": "s", "type": "get_state"})
    assert state["data"]["isStreaming"] is True
    _, messages = view.ask({"id": "m1", "type": "get_messages"})
    assert len(messages["data"]["messages"]) == 2
    time.sleep(0.3)
    assert table_digest(path) == digest and wal_size(path) == crash_wal
    assert counts(tmp_path) == before["counts"]
    with Child(REOPEN, str(tmp_path), SUPPORT, "effect", home=tmp_path) as child:
        child.expect("reopened")
        assert child.wait() == 0
        child.wait_stdout_eof()
    later = view.until(lambda r: r.get("type") == "agent_end")
    events = replay + later
    assert [r["type"] for r in events].count("agent_end") == 1
    ends = [r for r in events if r["type"] == "tool_execution_end"]
    assert len(ends) == 2 and len({r["toolCallId"] for r in ends}) == 2
    (uncertain,) = [r for r in ends if r["isError"]]
    assert uncertain["toolCallId"] == authority["intent"]["call"]["callId"]
    assert view.close() == 0
    again = viewer()
    replayed, _ = again.ask({"id": "m", "type": "get_messages"})
    assert strip_keys(replayed) == strip_keys(events)
    assert replayed == events
    assert again.close() == 0
    assert_interrupted_recovery(tmp_path, authority)


# -- coalesced snapshots (Memory and SQLite) -----------------------------------


def test_a_coalesced_snapshot_projects_the_events_and_rows_of_every_commit(
    tmp_path,
    stores,  # noqa: F811
):
    """A polled viewer sees only the committed state at each poll. The
    projection of the final state alone, after the baseline, writes the same
    RPC events and paints the same TUI rows as every per-commit snapshot."""
    from pipy_harness.durable_rpc import CommittedEventWriter
    from pipy_harness.native.ui.durable_transcript import viewer_feed

    path = tmp_path / "session.sqlite"
    registry = tools(tmp_path)

    async def exercise():
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            watch = await product.observe_completed()
            snapshots = [watch.snapshot]

            async def listen(snapshot):
                snapshots.append(snapshot)

            watch.start(listen)
            await product.submit("prompt A")
            assert (await product.resume()).inspection.outcome == "completed"
            snapshots.append(await watch.drain())
            watch.stop()
            return snapshots

    snapshots = asyncio.run(asyncio.wait_for(exercise(), 60))
    assert len(snapshots) > 3
    cid = snapshots[0].conversation_id

    def events(sequence):
        out = io.BytesIO()
        writer = CommittedEventWriter(JsonlWriter(out), lambda text: None)
        writer.bind(cid)
        for snapshot in sequence:
            writer.apply(snapshot)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def rows(sequence):
        terminal = Terminal(tmp_path)
        feed = viewer_feed(cid, terminal.sink, terminal.transcript)
        for snapshot in sequence:
            feed.apply(snapshot)
        return terminal.rows()

    every = events(snapshots)
    assert [e["type"] for e in every].count("agent_end") == 1
    coalesced = [snapshots[0], snapshots[-1]]
    assert events(coalesced) == every
    painted = rows(snapshots)
    assert painted[-1] == ("assistant", "done")
    assert rows(coalesced) == painted


# -- TUI ----------------------------------------------------------------------


VIEWER_TUI = (
    PRELUDE
    + r"""
from pipy_harness.cli import main as cli_main
root = sys.argv[1]
say("launch")
raise SystemExit(cli_main(["durable", "tui", "--read-only",
    "--store", root + "/product.sqlite", "--workspace", root]))
"""
)


def shown(tui, predicate, timeout: float = 60.0) -> list[str]:
    """The parsed screen rows once ``predicate`` holds for them."""
    deadline = time.monotonic() + timeout
    while True:
        lines = [line.strip() for line in screen_rows(tui)]
        if predicate(lines):
            return lines
        if time.monotonic() > deadline:
            raise AssertionError(lines)
        time.sleep(0.05)


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX PTY acceptance")
def test_viewer_tui_paints_a_writer_process_through_its_sigkill_and_recovery(
    tmp_path,
):
    """Beside a writer process blocked after the unsafe tool's effect, the
    read-only TUI paints the committed prompt and answer text, sends no
    typed line, resumes nothing after the writer's SIGKILL, and paints the
    next writer's recovery (one uncertain result, the answer) once."""
    path = tmp_path / "product.sqlite"
    first = INTERRUPTED_TEXT.splitlines()[0][:40]
    with Child(
        PROGRAM,
        str(tmp_path),
        SUPPORT,
        "effect",
        home=tmp_path,
        sequential_rounds=True,
    ) as writer:
        before = writer.expect("effect")
        tui = TuiChild(VIEWER_TUI, tmp_path)
        try:
            assert tui.event()["event"] == "launch"
            ready = tui.ready_after(b"Read-only view of product.sqlite")
            # The committed prompt and the round's assistant text; the round
            # itself is drawn when it closes.
            lines = shown(tui, lambda rows: "done" in rows)
            assert lines.count("input") == 1 and lines.count("done") == 1
            digest = table_digest(path)
            tui.type("hello there\r")
            ready = tui.ready_after(b"this line was not sent", after=ready)
            assert table_digest(path) == digest
            assert not any("hello there" in line for line in screen_rows(tui)[:-4])
            writer.kill_child_only()
            assert writer.wait() == -signal.SIGKILL
            writer.wait_stdout_eof()
        except BaseException:
            tui.close()
            raise
    try:
        crash_wal = wal_size(path)
        digest = table_digest(path)
        authority = interrupted_authority(tmp_path, "effect")
        time.sleep(0.3)
        # The viewer resumed nothing on the crash-left store.
        assert table_digest(path) == digest and wal_size(path) == crash_wal
        assert counts(tmp_path) == before["counts"]
        assert not any(first in line for line in screen_rows(tui))
        with Child(REOPEN, str(tmp_path), SUPPORT, "effect", home=tmp_path) as child:
            child.expect("reopened")
            assert child.wait() == 0
            child.wait_stdout_eof()
        lines = shown(tui, lambda rows: rows.count("done") == 2)
        time.sleep(0.3)
        lines = [line.strip() for line in screen_rows(tui)]
        (result,) = [i for i, line in enumerate(lines) if first in line]
        answers = [i for i, line in enumerate(lines) if line == "done"]
        assert lines.count("input") == 1 and len(answers) == 2
        assert answers[0] < result < answers[1]
        tui.type("/quit\r")
        assert tui.exited() == 0
        assert restored(tui.final_mode) == restored(tui.initial_mode)
    finally:
        tui.close()
    assert_interrupted_recovery(tmp_path, authority)
