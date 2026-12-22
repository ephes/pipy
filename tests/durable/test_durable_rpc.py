"""DE43b: ordinary JSON/RPC framing served from one durable store (opt-in).

``pipy durable rpc`` speaks the ordinary LF-delimited JSON protocol of
``pipy repl --mode rpc`` over a durable SQLite product store. These tests pin
that a prompt is answered after its admission commits, that its events come
only from committed facts and carry the fact's stable ``durableKey``, that
reads come from the completed view, that every other command is a
well-formed refusal, and that a killed RPC process hands the store to the
next one, which resumes the unfinished run once without repeating an effect.
Product stores are SQLite only (the factories take a path).
"""

from __future__ import annotations

import asyncio
import codecs
import json
import os
import queue
import signal
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_product_process import (
    PROGRAM,
    SUPPORT,
    assert_interrupted_recovery,
    interrupted_authority,
)

from pipy_harness.native.automation.durable_args import DurableCLIError, parse_args
from pipy_harness.native.automation.jsonl import JsonlLineBuffer
from pipy_harness.native.http import JsonResponse
from pipy_harness.sdk import (
    DurableProductError,
    DurableProviderProfile,
    create_durable_product_session,
    open_durable_product_session,
)

LOOP_NAME = "pipy-durable-rpc-loop"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))


class TextWire(Wire):
    """The fixture wire answering with a fixed text (``SEEN:<first word>``,
    as the ordinary automation fake provider answers)."""

    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        users = [m for m in kwargs["body"]["messages"] if m["role"] == "user"]
        content = users[-1]["content"] if users else ""
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content)
        word = (content.split() or ["EMPTY"])[0]
        body = json.loads(json.dumps(response.body))
        body["choices"][0]["message"]["content"] = "SEEN:" + word
        return JsonResponse(200, body)


def profile(root, wire):
    return DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def loop_threads():
    return [t for t in threading.enumerate() if t.name == LOOP_NAME]


class Client:
    """One in-process ``DurableRpcServer`` over real OS pipes."""

    def __init__(
        self,
        root: Path,
        wire,
        *,
        drain_timeout: float = 30.0,
        settings=None,
        default_tools: bool = False,
        models=None,
    ) -> None:
        from pipy_harness.durable_rpc import DurableRpcServer

        path = root / "product.sqlite"
        created = not path.exists()

        async def open_product():
            factory = (
                create_durable_product_session
                if created
                else open_durable_product_session
            )
            return await factory(
                path,
                workspace=root,
                profile=profile(root, wire),
                # The product's built-in tools (``bash``) on request.
                **({} if default_tools else {"tools": {}}),
                **({} if settings is None else {"settings": settings}),
            )

        stdin_r, stdin_w = os.pipe()
        stdout_r, stdout_w = os.pipe()
        self._stdin = os.fdopen(stdin_w, "w")
        self._stdout = os.fdopen(stdout_r, "rb")
        self._server_in = os.fdopen(stdin_r, "r")
        self._server_out = os.fdopen(stdout_w, "wb")
        self.errors = root / "rpc-errors.txt"
        self._error = self.errors.open("a")
        self.server = DurableRpcServer(
            open_product,
            store=path,
            workspace=root,
            stdin=self._server_in,
            stdout_buffer=self._server_out,
            error_stream=self._error,
            drain_timeout=drain_timeout,
            models=models,
        )
        self.records: queue.Queue[dict[str, Any]] = queue.Queue()
        self.seen: list[dict[str, Any]] = []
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

    def until(self, predicate, timeout: float = 15.0) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                record = self.records.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                break
            self.seen.append(record)
            collected.append(record)
            if predicate(record):
                return collected
        raise AssertionError(f"timed out; collected {collected}")

    def response(self, rid: str) -> dict[str, Any]:
        return self.until(lambda r: r.get("type") == "response" and r.get("id") == rid)[
            -1
        ]

    def close(self) -> int | None:
        self._stdin.close()
        self._thread.join(timeout=30)
        assert not self._thread.is_alive(), "durable RPC did not stop after EOF"
        self._reader.join(timeout=10)
        rest: list[dict[str, Any]] = []
        while not self.records.empty():
            rest.append(self.records.get())
        self.seen.extend(rest)
        self._stdout.close()
        self._server_in.close()
        self._error.close()
        return self.code


@pytest.fixture()
def client(tmp_path):
    clients: list[Client] = []

    def start(wire=None, **options):
        made = Client(tmp_path, wire or TextWire(), **options)
        clients.append(made)
        return made

    yield start
    for made in clients:
        if made._thread.is_alive():
            made.close()


def strip_keys(records):
    return [{k: v for k, v in r.items() if k != "durableKey"} for r in records]


def test_prompt_answers_after_admission_then_committed_events_with_keys(client):
    rpc = client()
    rpc.send({"id": "p1", "type": "prompt", "message": "ROOT words"})
    records = rpc.until(lambda r: r.get("type") == "agent_end")
    assert records[0] == {
        "id": "p1",
        "type": "response",
        "command": "prompt",
        "success": True,
        "data": {"disposition": "started"},
    }
    events = records[1:]
    assert [e["type"] for e in events] == [
        "agent_start",
        "turn_start",
        "message_start",
        "message_end",
        "message_start",
        "message_end",
        "turn_end",
        "agent_end",
    ]
    # Every event names the committed fact it projects.
    keys = [e["durableKey"] for e in events]
    assert keys[:4] == [keys[0]] * 4 and keys[0].startswith("entry:")
    assert keys[4:7] == [keys[4]] * 3 and keys[4].startswith("entry:")
    assert keys[7].startswith("outcome:")
    assert events[3]["message"]["role"] == "user"
    assert events[5]["message"]["content"] == [{"type": "text", "text": "SEEN:ROOT"}]
    assert events[-1]["willRetry"] is False
    assert rpc.close() == 0
    assert loop_threads() == []


def test_reads_come_from_the_completed_view(client):
    wire = TextWire()
    rpc = client(wire)
    rpc.send({"id": "p", "type": "prompt", "message": "ROOT"})
    rpc.until(lambda r: r.get("type") == "agent_end")
    rpc.send({"id": "m", "type": "get_messages"})
    messages = rpc.response("m")["data"]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["content"] == [{"type": "text", "text": "SEEN:ROOT"}]
    rpc.send({"id": "s", "type": "get_state"})
    state = rpc.response("s")
    assert state["success"] is True
    data = state["data"]
    assert data["model"] == {"provider": "openai", "id": "gpt-test"}
    assert data["isStreaming"] is False and data["isCompacting"] is False
    assert data["messageCount"] == 2 and data["pendingMessageCount"] == 0
    assert data["steeringMode"] == "one-at-a-time"
    assert data["followUpMode"] == "one-at-a-time"
    assert data["sessionFile"] == str(rpc.server.store)
    rpc.send({"id": "t", "type": "get_last_assistant_text"})
    assert rpc.response("t")["data"] == {"text": "SEEN:ROOT"}
    rpc.send({"id": "u", "type": "get_session_stats"})
    stats = rpc.response("u")["data"]
    assert stats["userMessages"] == 1 and stats["assistantMessages"] == 1
    assert stats["totalMessages"] == 2 and stats["toolCalls"] == 0
    # The fixture wire reports 20 prompt (4 cached) and 10 completion tokens.
    assert stats["tokens"]["output"] == 10
    assert stats["tokens"]["total"] == sum(
        stats["tokens"][k] for k in ("input", "output", "cacheRead", "cacheWrite")
    )
    rpc.send({"id": "c", "type": "get_commands"})
    assert rpc.response("c")["data"] == {"commands": []}
    assert rpc.close() == 0
    assert len(wire.calls) == 1


def test_repeated_request_id_returns_the_same_submission(client):
    wire = TextWire()
    rpc = client(wire)
    rpc.send({"id": "same", "type": "prompt", "message": "ROOT"})
    rpc.until(lambda r: r.get("type") == "agent_end")
    rpc.send({"id": "same", "type": "prompt", "message": "ROOT"})
    assert rpc.response("same")["data"] == {"disposition": "started"}
    rpc.send({"id": "m", "type": "get_messages"})
    records = rpc.until(lambda r: r.get("id") == "m")
    # No second input, run or event: the key replays the saved admission.
    assert [r["type"] for r in records] == ["response"]
    assert len(records[0]["data"]["messages"]) == 2
    assert rpc.close() == 0
    assert len(wire.calls) == 1


def test_a_prompt_sent_on_agent_end_runs(client):
    """The client may prompt as soon as it reads ``agent_end``: the finishing
    run is waited for, never a reason to refuse or to drop the new run."""
    wire = TextWire()
    rpc = client(wire)
    for index in range(4):
        rpc.send({"id": f"p{index}", "type": "prompt", "message": f"ROOT{index}"})
        records = rpc.until(lambda r: r.get("type") == "agent_end")
        assert records[0]["id"] == f"p{index}" and records[0]["success"] is True
    rpc.send({"id": "m", "type": "get_messages"})
    assert len(rpc.response("m")["data"]["messages"]) == 8
    assert rpc.close() == 0
    assert len(wire.calls) == 4


def test_a_refused_profile_reports_its_code(tmp_path):
    from pipy_harness.durable_rpc import run_durable_rpc

    command = parse_args(
        [
            "rpc",
            "--store",
            str(tmp_path / "product.sqlite"),
            "--workspace",
            str(tmp_path),
            "--provider",
            "no-such-provider",
            "--model",
            "no-such-model",
        ]
    )
    stdin_r, stdin_w = os.pipe()
    out, err = tmp_path / "out.jsonl", tmp_path / "err.txt"
    with (
        os.fdopen(stdin_r, "r") as stdin,
        out.open("wb") as stdout,
        err.open("w") as error,
    ):
        code = run_durable_rpc(
            command, stdin=stdin, stdout_buffer=stdout, error_stream=error
        )
    os.close(stdin_w)
    assert code == 1
    assert err.read_text() == "Durable command unavailable: incompatible\n"
    assert out.read_bytes() == b"" and not (tmp_path / "product.sqlite").exists()
    assert loop_threads() == []


def test_a_store_the_projection_refuses_takes_no_prompt(client, tmp_path):
    """A run started by a continue before any input is a committed shape the
    event projection refuses: no event is guessed and, as in the TUI, no
    prompt is admitted whose events could not be written."""
    path = tmp_path / "product.sqlite"

    async def prepare():
        product = await create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, Wire()), tools={}
        )
        try:
            await product.submit_continue()
            assert (await product.resume()).status == "terminal"
        finally:
            await product.close()

    asyncio.run(asyncio.wait_for(prepare(), 30))
    wire = TextWire()
    rpc = client(wire)
    rpc.send({"id": "q", "type": "steer", "message": "late"})
    assert rpc.response("q")["error"] == "idle"
    rpc.send({"id": "p", "type": "prompt", "message": "ROOT"})
    assert rpc.response("p")["error"] == "unsupported"
    rpc.send({"id": "s", "type": "get_state"})
    state = rpc.response("s")["data"]
    assert state["isStreaming"] is False and state["messageCount"] == 0
    assert rpc.close() == 0
    assert [r["type"] for r in rpc.seen] == ["response"] * 3
    assert "cannot show yet" in rpc.errors.read_text()
    assert wire.calls == []


def test_prompt_while_a_run_executes_queues_a_follow_up(client):
    wire = TextWire()
    wire.release.clear()
    rpc = client(wire)
    rpc.send({"id": "a", "type": "prompt", "message": "ROOT"})
    assert rpc.response("a")["success"] is True
    assert wire.entered.wait(10)
    rpc.send({"id": "s", "type": "get_state"})
    assert rpc.response("s")["data"]["isStreaming"] is True
    rpc.send({"id": "b", "type": "prompt", "message": "second"})
    assert rpc.response("b")["data"] == {"disposition": "queued"}
    wire.release.set()
    assert rpc.close() == 0
    assert len(wire.calls) == 2


# Controls still awaiting a durable product implementation (DE43c4: retry
# abort stays refused; ``abort`` and the configuration commands, DE43c5,
# have their own tests).
BUSY_CONTROLS = ("abort_retry",)


def test_busy_controls_report_the_product_refusal_while_running_and_idle(client):
    wire = TextWire()
    wire.release.clear()
    rpc = client(wire)
    rpc.send({"id": "a", "type": "prompt", "message": "ROOT"})
    assert rpc.response("a")["success"] is True
    assert wire.entered.wait(10)

    def refused(phase):
        for command in BUSY_CONTROLS:
            rid = f"{phase}-{command}"
            rpc.send({"id": rid, "type": command, "message": "more"})
            assert rpc.response(rid) == {
                "id": rid,
                "type": "response",
                "command": command,
                "success": False,
                "error": "incompatible",
            }

    refused("running")
    wire.release.set()
    rpc.until(lambda r: r.get("type") == "agent_end")
    refused("idle")
    # The refused controls changed nothing: one run, one answer.
    rpc.send({"id": "m", "type": "get_messages"})
    assert len(rpc.response("m")["data"]["messages"]) == 2
    assert rpc.close() == 0
    assert len(wire.calls) == 1


@pytest.mark.parametrize(
    "command",
    [
        "new_session",
        "switch_session",
        "fork",
        "clone",
        "get_fork_messages",
        "get_entries",
        "get_tree",
        "export_html",
        "set_session_name",
        "get_available_models",
    ],
)
def test_other_commands_return_a_well_formed_unsupported_error(client, command):
    rpc = client()
    rpc.send({"id": "x", "type": command})
    assert rpc.response("x") == {
        "id": "x",
        "type": "response",
        "command": command,
        "success": False,
        "error": "unsupported",
    }
    assert rpc.close() == 0


def test_framing_errors_match_the_ordinary_protocol(client):
    rpc = client()
    rpc.send("not json")
    (parse,) = rpc.until(lambda r: r.get("command") == "parse")
    assert parse["success"] is False and parse["error"].startswith(
        "Failed to parse command"
    )
    rpc.send({"id": "u", "type": "no_such_command"})
    (unknown,) = rpc.until(lambda r: r.get("command") == "no_such_command")
    # The ordinary protocol drops the id of an unknown command.
    assert unknown == {
        "type": "response",
        "command": "no_such_command",
        "success": False,
        "error": "Unknown command: no_such_command",
    }
    rpc.send({"id": "e", "type": "prompt", "message": ""})
    assert rpc.response("e")["error"] == "prompt requires a non-empty message"
    assert rpc.close() == 0


def test_reconnect_replays_committed_facts_under_the_same_keys(client, tmp_path):
    wire = TextWire()
    first = client(wire)
    first.send({"id": "p", "type": "prompt", "message": "ROOT"})
    live = first.until(lambda r: r.get("type") == "agent_end")[1:]
    assert first.close() == 0
    # Handover is close and open: the next process owns the released store,
    # replays the committed facts with the same keys and runs nothing.
    second = client(wire)
    second.send({"id": "m", "type": "get_messages"})
    replay = second.until(lambda r: r.get("id") == "m")[:-1]
    assert replay == live
    assert second.close() == 0
    assert len(wire.calls) == 1


def test_the_store_has_one_writer_while_rpc_serves_it(client, tmp_path):
    rpc = client()
    rpc.send({"id": "s", "type": "get_state"})
    rpc.response("s")

    async def second_writer():
        await open_durable_product_session(
            tmp_path / "product.sqlite", workspace=tmp_path
        )

    with pytest.raises(DurableProductError):
        asyncio.run(asyncio.wait_for(second_writer(), 15))
    assert rpc.close() == 0

    async def reopen():
        product = await open_durable_product_session(
            tmp_path / "product.sqlite", workspace=tmp_path
        )
        await product.close()

    asyncio.run(asyncio.wait_for(reopen(), 15))


def test_eof_waits_for_the_active_run_then_releases_the_store(client, tmp_path):
    wire = TextWire()
    wire.release.clear()
    rpc = client(wire)
    rpc.send({"id": "a", "type": "prompt", "message": "ROOT"})
    rpc.response("a")
    assert wire.entered.wait(10)
    threading.Timer(0.3, wire.release.set).start()
    assert rpc.close() == 0
    assert [r["type"] for r in rpc.seen][-1] == "agent_end"
    assert loop_threads() == []

    async def reopen():
        product = await open_durable_product_session(
            tmp_path / "product.sqlite", workspace=tmp_path
        )
        try:
            return (await product.resume()).inspection.outcome
        finally:
            await product.close()

    assert asyncio.run(asyncio.wait_for(reopen(), 15)) == "completed"


def test_eof_bound_closes_and_leaves_the_run_for_the_next_owner(client, tmp_path):
    wire = TextWire()
    wire.release.clear()
    rpc = client(wire, drain_timeout=0.2)
    rpc.send({"id": "a", "type": "prompt", "message": "ROOT"})
    rpc.response("a")
    assert wire.entered.wait(10)
    closer = threading.Thread(target=rpc.close)
    closer.start()
    time.sleep(0.5)
    # Close joins the provider call in flight, then releases the store.
    wire.release.set()
    closer.join(30)
    assert not closer.is_alive() and rpc.code == 0
    assert loop_threads() == []


def test_missing_profile_or_store_fails_before_reading(tmp_path):
    from pipy_harness.durable_rpc import DurableRpcServer

    async def refuse():
        raise DurableProductError("incompatible")

    stdin_r, stdin_w = os.pipe()
    out = tmp_path / "out.jsonl"
    err = tmp_path / "err.txt"
    with (
        os.fdopen(stdin_r, "r") as stdin,
        out.open("wb") as stdout,
        err.open("w") as error,
    ):
        server = DurableRpcServer(
            refuse,
            store=tmp_path / "product.sqlite",
            workspace=tmp_path,
            stdin=stdin,
            stdout_buffer=stdout,
            error_stream=error,
        )
        assert server.run() == 1
    os.close(stdin_w)
    assert out.read_bytes() == b""
    assert err.read_text() == "Durable command unavailable: incompatible\n"
    assert loop_threads() == []


def test_cli_admits_rpc_with_a_profile_only():
    command = parse_args(
        [
            "rpc",
            "--store",
            "s.sqlite",
            "--workspace",
            ".",
            "--provider",
            "openai",
            "--model",
            "gpt-test",
        ]
    )
    assert command.action == "rpc" and command.format == "text"
    for argv in (
        ["rpc", "--store", "s.sqlite", "--workspace", "."],
        ["rpc", "--store", "s.sqlite", "--provider", "openai", "--model", "m"],
        ["rpc", "--store", "s.sqlite", "--workspace", ".", "--format", "json"],
    ):
        with pytest.raises(DurableCLIError):
            parse_args(argv)


# -- ordinary RPC comparison -----------------------------------------------


def _ordinary_records(root: Path) -> dict[str, list[dict[str, Any]]]:
    """The same three commands against the ordinary ``--mode rpc`` server."""
    from test_native_automation_rpc import _RpcClient  # type: ignore[import-not-found]

    ordinary = _RpcClient(root)
    try:
        ordinary.send({"id": "p", "type": "prompt", "message": "ROOT"})
        prompt = ordinary.collect_until(lambda r: r.get("type") == "agent_end")
        ordinary.send({"id": "m", "type": "get_messages"})
        messages = ordinary.collect_until(lambda r: r.get("id") == "m")
        ordinary.send({"id": "s", "type": "get_state"})
        state = ordinary.collect_until(lambda r: r.get("id") == "s")
    finally:
        ordinary.close()
    return {"prompt": prompt, "messages": messages, "state": state}


def test_prompt_messages_and_state_match_the_ordinary_rpc(client, tmp_path):
    ordinary_root = tmp_path / "ordinary"
    ordinary_root.mkdir()
    ordinary = _ordinary_records(ordinary_root)
    rpc = client(TextWire())
    rpc.send({"id": "p", "type": "prompt", "message": "ROOT"})
    prompt = rpc.until(lambda r: r.get("type") == "agent_end")
    rpc.send({"id": "m", "type": "get_messages"})
    messages = rpc.until(lambda r: r.get("id") == "m")
    rpc.send({"id": "s", "type": "get_state"})
    state = rpc.until(lambda r: r.get("id") == "s")
    assert rpc.close() == 0

    # The prompt response is identical; the events are the ordinary sequence
    # without streamed partials (``message_update`` waits for DE26) and
    # without the system message, which is not a committed entry.
    assert prompt[0] == ordinary["prompt"][0]
    expected = [
        r
        for r in ordinary["prompt"][1:]
        if r["type"] != "message_update"
        and r.get("message", {}).get("role") != "system"
    ]
    actual = strip_keys(prompt[1:])
    assert [r["type"] for r in actual] == [r["type"] for r in expected]

    def shape(message):
        return {
            "role": message["role"],
            "content": message.get("content"),
            "stopReason": message.get("stopReason"),
        }

    for mine, theirs in zip(actual, expected, strict=True):
        if "message" in mine:
            assert shape(mine["message"]) == shape(theirs["message"])
    # The ordinary context leads with its system message; the durable
    # completed view holds the committed conversation entries only.
    theirs = [shape(m) for m in ordinary["messages"][-1]["data"]["messages"]]
    mine = [shape(m) for m in messages[-1]["data"]["messages"]]
    assert theirs[0]["role"] == "system" and mine == theirs[1:]
    ordinary_state = ordinary["state"][-1]["data"]
    durable_state = state[-1]["data"]
    assert set(durable_state) == set(ordinary_state)
    for key in ("isStreaming", "isCompacting", "pendingMessageCount"):
        assert durable_state[key] == ordinary_state[key]
    assert durable_state["messageCount"] == ordinary_state["messageCount"] - 1


# -- SIGKILL of the RPC process and reconnect ---------------------------------

RPC_PROGRAM = (
    PROGRAM.split("async def main():", 1)[0]
    + r"""
from pipy_harness import durable_cli, durable_product_store
from pipy_harness.durable_rpc import run_durable_rpc
from pipy_harness.native.automation.durable_args import parse_args
durable_cli.build_profile=lambda _:profile
durable_product_store.builtin_registrations=lambda:registry
r,w=os.pipe()
os.write(w,(json.dumps({'id':'A','type':'prompt','message':'input'})+'\n').encode())
command_args=parse_args(['rpc','--store',str(root/'product.sqlite'),'--workspace',str(root),
    '--provider','openai','--model','gpt-test'])
armed=True
with (root/'killed-rpc.jsonl').open('wb') as output,(root/'killed-rpc.err').open('w') as errors:
    run_durable_rpc(command_args,stdin=os.fdopen(r,'r'),stdout_buffer=output,error_stream=errors)
raise AssertionError('required kill barrier absent')
"""
)

RPC_RECONNECT = r"""
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from generation_support import SPEC
from tool_support import CountedWire,Keyed,counts
from pipy_harness.sdk import DurableProviderProfile
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness import durable_cli, durable_product_store
from pipy_harness.durable_rpc import run_durable_rpc
from pipy_harness.native.automation.durable_args import parse_args
root=Path(sys.argv[1])
ports=[Keyed(root,name) for name in ('keyed','later')]
registry={p.definition.name:ToolRegistration(p,'fixture.'+p.definition.name,'1') for p in ports}
wire=CountedWire(root)
profile=DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
durable_cli.build_profile=lambda _:profile
durable_product_store.builtin_registrations=lambda:registry
def serve(label,lines):
    r,w=os.pipe()
    for line in lines: os.write(w,(json.dumps(line)+'\n').encode())
    os.close(w)
    command_args=parse_args(['rpc','--store',str(root/'product.sqlite'),'--workspace',str(root),
        '--provider','openai','--model','gpt-test'])
    with (root/(label+'.jsonl')).open('wb') as output,(root/(label+'.err')).open('w') as errors:
        code=run_durable_rpc(command_args,stdin=os.fdopen(r,'r'),stdout_buffer=output,error_stream=errors)
    return code,[json.loads(x) for x in (root/(label+'.jsonl')).read_text().splitlines()]
before=counts(root)
code,first=serve('reconnect',[])
finished=counts(root)
again_code,again=serve('again',[{'id':'m','type':'get_messages'}])
say('reconnected',before=before,counts=finished,code=code,first=first,
    again_code=again_code,again=again,after=counts(root))
"""


@pytest.mark.parametrize("cut", ["provider-inflight", "effect"])
def test_killed_rpc_process_hands_the_run_to_the_next_rpc_process(tmp_path, cut):
    with Child(
        RPC_PROGRAM, str(tmp_path), SUPPORT, cut, home=tmp_path, sequential_rounds=True
    ) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    authority = interrupted_authority(tmp_path, cut)
    killed = [
        json.loads(line)
        for line in (tmp_path / "killed-rpc.jsonl").read_text().splitlines()
    ]
    # The prompt was answered after its admission, then its committed input.
    assert killed[0] == {
        "id": "A",
        "type": "response",
        "command": "prompt",
        "success": True,
        "data": {"disposition": "started"},
    }
    assert killed[1]["type"] == "agent_start" and "durableKey" in killed[1]
    with Child(RPC_RECONNECT, str(tmp_path), SUPPORT, cut, home=tmp_path) as child:
        result = child.expect("reconnected")
        assert child.wait() == 0
        child.wait_stdout_eof()
    assert result["code"] == 0 and result["again_code"] == 0
    assert result["before"] == before["counts"]
    assert result["counts"] == {
        "calls": 2,
        "applications": 2,
        "prepares": 2,
        "providers": 3 if cut == "provider-inflight" else 2,
    }
    # The third process runs nothing.
    assert result["after"] == result["counts"]
    first = result["first"]
    # One run, one end: the reconnect resumed the unfinished run once.
    assert [r["type"] for r in first].count("agent_end") == 1
    ends = [r for r in first if r["type"] == "tool_execution_end"]
    assert len(ends) == 2
    assert len({r["toolCallId"] for r in ends}) == 2
    # A reconnecting client skips the keys it already has.
    seen = {r["durableKey"] for r in killed if "durableKey" in r}
    replayed = [r for r in first if r["durableKey"] in seen]
    assert replayed == [r for r in killed if "durableKey" in r]
    again = result["again"]
    assert strip_keys(again[:-1]) == strip_keys(first)
    assert [m["role"] for m in again[-1]["data"]["messages"]] == [
        "user",
        "assistant",
        "toolResult",
        "toolResult",
        "assistant",
    ]
    interrupted = assert_interrupted_recovery(tmp_path, authority)
    if cut == "effect":
        assert interrupted is not None
        (uncertain,) = [r for r in ends if r["isError"]]
        assert uncertain["toolCallId"] == authority["intent"]["call"]["callId"]
    else:
        assert not any(r["isError"] for r in ends)


def test_compact_answers_with_its_result_once_terminal_and_reports_compacting(
    client,
):
    """DE29h: ``compact`` runs the product's compaction and answers with
    Pi's ``CompactionResult``; ``get_state.isCompacting`` reads the
    committed ``pipy.live`` status while it summarizes."""
    from compaction_task_support import MANUAL

    from pipy_harness.sdk import HarnessSettings

    wire = TextWire()
    rpc = client(wire, settings=HarnessSettings(compaction=MANUAL))
    for index in range(3):
        rpc.send(
            {"id": f"p{index}", "type": "prompt", "message": f"W{index} " + "x" * 400}
        )
        assert rpc.response(f"p{index}")["success"] is True
        rpc.until(lambda r: r.get("type") == "agent_end")
    rpc.send({"id": "bad", "type": "compact", "customInstructions": 3})
    assert rpc.response("bad")["error"] == "customInstructions must be a string"
    wire.release.clear()
    wire.entered.clear()
    rpc.send({"id": "c", "type": "compact", "customInstructions": "keep it"})
    assert wire.entered.wait(10)
    rpc.send({"id": "s1", "type": "get_state"})
    assert rpc.response("s1")["data"]["isCompacting"] is True
    wire.release.set()
    response = rpc.response("c")
    assert response["success"] is True, response
    assert set(response["data"]) == {"submissionId"}
    assert "Additional focus: keep it" in json.dumps(wire.calls[3][1]["body"])
    rpc.send({"id": "s2", "type": "get_state"})
    assert rpc.response("s2")["data"]["isCompacting"] is False
    # The summary is context, not a listed message.
    rpc.send({"id": "m", "type": "get_messages"})
    assert len(rpc.response("m")["data"]["messages"]) == 6
    assert len(wire.calls) == 4
    assert rpc.close() == 0


def compacting(client, wire, *, runs: int = 3, compact: bool = True):
    """A client whose idle ``compact`` ``c`` waits for its summary (without
    ``compact``: whose next one will)."""
    from compaction_task_support import MANUAL

    from pipy_harness.sdk import HarnessSettings

    rpc = client(wire, settings=HarnessSettings(compaction=MANUAL))
    for index in range(runs):
        rpc.send(
            {"id": f"p{index}", "type": "prompt", "message": f"W{index} " + "x" * 400}
        )
        assert rpc.response(f"p{index}")["success"] is True
        rpc.until(lambda r: r.get("type") == "agent_end")
    wire.release.clear()
    wire.entered.clear()
    # The last run's resume has returned: the next compaction is an idle one.
    deadline = time.monotonic() + 10
    while rpc.server._running_here():
        assert time.monotonic() < deadline
        time.sleep(0.01)
    if compact:
        rpc.send({"id": "c", "type": "compact"})
        assert wire.entered.wait(10)
    return rpc


def test_inputs_beside_an_idle_compact_wait_in_order_and_commands_are_served(client):
    """The inputs keep their order behind the compaction, while the server
    reads on (``get_state`` before it ends)."""
    wire = TextWire()
    rpc = compacting(client, wire)
    rpc.send({"id": "a", "type": "prompt", "message": "FIRST"})
    rpc.send({"id": "b", "type": "steer", "message": "SECOND"})
    rpc.send({"id": "n", "type": "new_session"})
    rpc.send({"id": "s", "type": "get_state"})
    served = rpc.until(lambda r: r.get("id") == "s")
    assert served[-1]["data"]["isCompacting"] is True
    assert not {"a", "b", "c"} & {r.get("id") for r in served}
    wire.release.set()
    answered = rpc.until(lambda r: r.get("id") == "b")
    ids = [r["id"] for r in answered if r.get("id") in ("a", "b", "c")]
    assert ids == ["c", "a", "b"]
    by_id = {r["id"]: r for r in answered if "id" in r}
    assert by_id["c"]["success"] is True
    assert by_id["a"]["data"] == {"disposition": "started"}
    assert by_id["b"]["data"]["disposition"] == "queued"
    if not any(r.get("type") == "agent_end" for r in answered):
        rpc.until(lambda r: r.get("type") == "agent_end")
    assert rpc.close() == 0
    texts = [
        r["message"]["content"][0]["text"]
        for r in rpc.seen
        if r.get("type") == "message_end" and r["message"]["role"] == "user"
    ]
    assert texts[-2:] == ["FIRST", "SECOND"]


def test_abort_beside_an_idle_compact_ends_it_and_the_waiting_inputs(client):
    wire = TextWire()
    rpc = compacting(client, wire)
    calls = len(wire.calls)
    rpc.send({"id": "a", "type": "prompt", "message": "WAITING"})
    rpc.send({"id": "b", "type": "compact"})
    rpc.send({"id": "x", "type": "abort"})
    # The cancelled request ends (the wire blocks its thread).
    threading.Timer(0.5, wire.release.set).start()
    answered = rpc.until(lambda r: r.get("id") == "x")
    by_id = {r["id"]: r for r in answered if "id" in r}
    assert by_id["a"]["error"] == by_id["b"]["error"] == "aborted"
    assert by_id["c"]["success"] is False
    assert by_id["x"]["success"] is True
    # The next prompt runs; the aborted one was never sent.
    rpc.send({"id": "z", "type": "prompt", "message": "NEXT"})
    assert rpc.response("z")["data"] == {"disposition": "started"}
    rpc.until(lambda r: r.get("type") == "agent_end")
    assert "WAITING" not in json.dumps([call["body"] for _, call in wire.calls[calls:]])
    assert rpc.close() == 0


def test_eof_beside_an_idle_compact_still_runs_the_waiting_prompt(client):
    wire = TextWire()
    rpc = compacting(client, wire)
    rpc.send({"id": "a", "type": "prompt", "message": "LAST"})
    rpc.send({"id": "s", "type": "get_state"})
    rpc.response("s")
    threading.Timer(0.5, wire.release.set).start()
    assert rpc.close() == 0
    by_id = {r["id"]: r for r in rpc.seen if "id" in r}
    assert by_id["a"]["data"] == {"disposition": "started"}
    assert rpc.seen[-1]["type"] in ("agent_end", "agent_settled")


@pytest.mark.parametrize("command", ["steer", "follow_up"])
def test_a_busy_input_alone_beside_an_idle_compact_answers_idle_at_once(
    client, command
):
    """Nothing runs it could join, and nothing waits that it must follow."""
    wire = TextWire()
    rpc = compacting(client, wire)
    rpc.send({"id": "a", "type": command, "message": "ALONE"})
    assert rpc.response("a")["error"] == "idle"
    assert not any(r.get("id") == "c" for r in rpc.seen)
    wire.release.set()
    assert rpc.response("c")["success"] is True
    assert rpc.close() == 0


@pytest.mark.parametrize("second", ["prompt", "compact"])
def test_commands_are_served_before_the_compact_drives(client, second, monkeypatch):
    """The input follows ``compact`` before that one's summary starts."""
    from pipy_harness.durable_product_configuration import ProductConfiguration

    admitted, drive = threading.Event(), threading.Event()
    rebind = ProductConfiguration.rebind_before_compaction

    async def held(self):
        admitted.set()
        await asyncio.to_thread(drive.wait, 10)
        await rebind(self)

    wire = TextWire()
    rpc = compacting(client, wire, compact=False)
    monkeypatch.setattr(ProductConfiguration, "rebind_before_compaction", held)
    calls = len(wire.calls)
    rpc.send({"id": "c", "type": "compact"})
    rpc.send({"id": "a", "type": second, "message": "WAITING"})
    assert admitted.wait(10)
    rpc.send({"id": "s", "type": "get_state"})
    served = rpc.until(lambda r: r.get("id") == "s")
    assert not {"a", "c"} & {r.get("id") for r in served}
    rpc.send({"id": "x", "type": "abort"})
    assert rpc.response("a")["error"] == "aborted"
    drive.set()
    wire.release.set()
    assert rpc.response("x")["success"] is True
    # Neither the aborted input nor a second summary was sent.
    assert len(wire.calls) - calls <= 1
    assert rpc.close() == 0


def test_abort_withdraws_the_compact_sent_right_after_another(client):
    wire = TextWire()
    rpc = compacting(client, wire)
    calls = len(wire.calls)
    rpc.send({"id": "b", "type": "compact"})
    rpc.send({"id": "x", "type": "abort"})
    threading.Timer(0.5, wire.release.set).start()
    answered = rpc.until(lambda r: r.get("id") == "x")
    by_id = {r["id"]: r for r in answered if "id" in r}
    assert by_id["b"]["error"] == "aborted"
    assert by_id["c"]["success"] is False
    assert len(wire.calls) == calls
    assert rpc.close() == 0
