"""CM1 T3: the codemode host runner against a scripted fake worker.

The fake worker (``codemode_fake_worker.py``) plays worker and guest from a
scenario string, so every protocol rule, cap and cleanup path of
:func:`run_script` is pinned without wasmtime. The same red-team vectors
against the real CPython-on-WASI guest live in
``test_native_codemode_host_runtime.py``.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from codemode_driver import JumpClock, on_guest_text

from pipy_harness.native.codemode import host, prelude, worker
from pipy_harness.native.codemode import outcome as outcome_module
from pipy_harness.native.codemode.outcome import (
    CallResult,
    CallStatus,
    ErrorKind,
    ScriptLimits,
    ScriptOutcome,
    ScriptTool,
)
from pipy_harness.native.codemode.runtime import CodemodePaths, RuntimePin

FAKE_WORKER = Path(__file__).with_name("codemode_fake_worker.py")
PIN = RuntimePin(version="0", url="file:///fake", sha256="ab" * 32, size=1)
# The deadline of a script whose test is not about one. It covers the start of
# the worker, which takes many times longer on a busy machine, so it only ends
# a hang.
WALL = 60.0
LIMITS = ScriptLimits(wall_seconds=WALL)
# An outcome this early did not wait for the deadline or for a tool that holds.
SOON = WALL / 2

Callback = Callable[[str, str], CallResult]


def _no_tools(name: str, arguments_json: str) -> CallResult:
    raise AssertionError(f"unexpected tool call {name} {arguments_json}")


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    """Point the runner at the fake worker; collect every worker pid."""

    pids: list[int] = []
    real_worker = host._Worker

    class RecordingWorker(real_worker):  # type: ignore[misc, valid-type]
        def __init__(self, argv: list[str], status_write: int) -> None:
            super().__init__(argv, status_write)
            pids.append(self.process.pid)

    monkeypatch.setattr(host, "_Worker", RecordingWorker)
    yield pids
    for pid in pids:
        assert _group_is_gone(pid), f"worker group {pid} survived"


def _group_is_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def _run(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    *,
    call_tool: Callback | None = _no_tools,
    start_tool: host.ToolStarter | None = None,
    tool_names: tuple[str, ...] = ("read", "write"),
    discover: host.DiscoverCallback | None = None,
    limits: ScriptLimits = LIMITS,
    cancel: threading.Event | None = None,
    tool_stop: threading.Event | None = None,
    code: str = "pass",
    activity_waiter: host.ActivityWaiter | None = None,
    store: dict[str, Any] | None = None,
) -> ScriptOutcome:
    def fake_argv(python: str, status_fd: int, request: str) -> list[str]:
        json.loads(request)  # the real request is still well-formed JSON
        return [python, "-I", str(FAKE_WORKER), str(status_fd), PIN.sha256, scenario]

    monkeypatch.setattr(host, "_worker_argv", fake_argv)
    return host.run_script(
        code,
        call_tool=None if start_tool is not None else call_tool,
        start_tool=start_tool,
        tools=[ScriptTool(name) for name in tool_names],
        discover=discover,
        limits=limits,
        cancel=cancel,
        tool_stop=tool_stop,
        paths=CodemodePaths(Path("/nonexistent-codemode-root")),
        pin=PIN,
        activity_waiter=activity_waiter,
        store=store,
    )


def _sandbox_error(outcome: ScriptOutcome, fragment: str) -> None:
    assert outcome.error is not None, outcome
    assert outcome.error.kind is ErrorKind.SANDBOX, outcome.error
    assert fragment in outcome.error.message, outcome.error.message


# --- the well-behaved path --------------------------------------------------------


def test_a_script_runs_calls_tools_and_completes(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    seen: list[tuple[str, str, str]] = []

    def call_tool(name: str, arguments_json: str) -> CallResult:
        seen.append((threading.current_thread().name, name, arguments_json))
        if name == "write":
            return CallResult(ok=False, text="denied")
        return CallResult(ok=True, text="file body")

    scenario = (
        "run = start()\n"
        "send({'type': 'text', 'value': run['code'] + '|' + json.dumps(run['tools'])})\n"
        "first = call(1, 'read', {'path': 'a.txt'})\n"
        "second = call(2, 'write', {'path': 'b'})\n"
        "send({'type': 'text', 'value': json.dumps([first, second])})\n"
        "done()\n"
        "exit_status()\n"
    )
    outcome = _run(
        monkeypatch,
        scenario,
        call_tool=call_tool,
        code="print(1)",
        tool_names=("write", "read"),
    )
    assert outcome.ok, outcome
    # The run request lists the tools in the order given, not sorted.
    assert outcome.output[0] == "print(1)|" + json.dumps(
        [
            {"name": "write", "id": "write", "description": ""},
            {"name": "read", "id": "read", "description": ""},
        ]
    )
    assert json.loads(outcome.texts[1]) == [
        {"type": "result", "id": 1, "ok": True, "text": "file body"},
        {"type": "result", "id": 2, "ok": False, "error": "denied"},
    ]
    # Callbacks run on the calling thread, never on the I/O thread.
    assert seen == [
        ("MainThread", "read", '{"path": "a.txt"}'),
        ("MainThread", "write", '{"path": "b"}'),
    ]
    assert [(c.name, c.status) for c in outcome.calls] == [
        ("read", CallStatus.OK),
        ("write", CallStatus.ERROR),
    ]
    assert len(spawned) == 1


def test_a_reply_carries_text_a_structured_value_or_an_error(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # MCP parity plan 4.9: ``value`` for a tool's structured content, also for
    # a failed call that carries one (CMD-03); ``text`` or ``error`` otherwise.
    results = {
        "stats": CallResult(ok=True, text="2 files", value={"files": 2, "ü": [None]}),
        "failed": CallResult(ok=False, text="boom", value={"error": "boom"}),
        "falsy": CallResult(ok=True, text="zero", value=0),
        "plain": CallResult(ok=True, text="2 files"),
        "nan": CallResult(ok=True, text="nan", value=[float("nan")]),
        "object": CallResult(ok=True, text="object", value={"k": object()}),
        "keys": CallResult(ok=True, text="keys", value=[{1: "int", "1": "str"}]),
    }
    cyclic: list[object] = []
    cyclic.append(cyclic)
    results["cyclic"] = CallResult(ok=True, text="cyclic", value={"rows": cyclic})
    # M6: ``None`` is the JSON value null, a value like any other, also for
    # a failed call (Pi ``structuredContent !== undefined``).
    results["null"] = CallResult(ok=False, text="none", value=None)
    names = tuple(results)
    scenario = (
        "start()\n"
        f"replies = [call(n + 1, name, {{}}) for n, name in enumerate({names!r})]\n"
        "send({'type': 'text', 'value': json.dumps(replies)})\n"
        "done()\n"
        "exit_status()\n"
    )

    outcome = _run(
        monkeypatch,
        scenario,
        call_tool=lambda name, _arguments: results[name],
        tool_names=names,
    )

    assert outcome.ok, outcome
    replies = json.loads(outcome.texts[0])
    assert [reply["id"] for reply in replies] == list(range(1, len(names) + 1))
    by_name = dict(zip(names, replies, strict=True))
    assert by_name["stats"] == {
        "type": "result",
        "id": 1,
        "ok": True,
        "value": {"files": 2, "ü": [None]},
    }
    assert by_name["failed"]["ok"] is True
    assert by_name["failed"]["value"] == {"error": "boom"}
    assert by_name["falsy"]["value"] == 0 and "text" not in by_name["falsy"]
    assert by_name["null"] == {"type": "result", "id": 9, "ok": True, "value": None}
    assert by_name["plain"] == {
        "type": "result",
        "id": 4,
        "ok": True,
        "text": "2 files",
    }
    # A value that is not JSON never reaches the wire: the script gets an error.
    for name, reason in (
        ("nan", "ValueError"),
        ("object", "TypeError"),
        ("keys", "TypeError"),
        ("cyclic", "ValueError"),
    ):
        assert by_name[name]["ok"] is False, name
        assert by_name[name]["error"] == (
            f'Tool "{name}" returned a structured result that is not JSON: {reason}'
        )
    # The record follows the tool's outcome, not what the script received.
    assert [(c.name, c.status) for c in outcome.calls] == [
        ("stats", CallStatus.OK),
        ("failed", CallStatus.ERROR),
        ("falsy", CallStatus.OK),
        ("plain", CallStatus.OK),
        ("nan", CallStatus.OK),
        ("object", CallStatus.OK),
        ("keys", CallStatus.OK),
        ("cyclic", CallStatus.OK),
        ("null", CallStatus.ERROR),
    ]


def test_a_value_the_encoder_cannot_nest_becomes_an_error_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # How deep the encoder goes differs between Python versions.
    real_dumps = json.dumps

    def too_deep(message: dict[str, object], **kwargs: object) -> str:
        if "value" in message:
            raise RecursionError("maximum recursion depth exceeded")
        return real_dumps(message, separators=(",", ":"))

    monkeypatch.setattr(json, "dumps", too_deep)
    line = host._encode_reply(
        7, "stats", CallResult(ok=True, text="", value=[[1]]), 1024
    )
    monkeypatch.undo()

    assert json.loads(line) == {
        "type": "result",
        "id": 7,
        "ok": False,
        "error": 'Tool "stats" returned a structured result that is not JSON: '
        "RecursionError",
    }


def test_a_reply_larger_than_the_reply_limit_becomes_a_tool_error(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # The guest line limit (1 MiB) does not bound replies; ``reply_bytes`` does.
    limits = ScriptLimits(wall_seconds=WALL, line_bytes=4096, reply_bytes=64 * 1024)
    results = {
        "fits": CallResult(ok=True, text="", value={"rows": "x" * 60_000}),
        "large": CallResult(ok=True, text="", value={"rows": "x" * 70_000}),
        "text": CallResult(ok=True, text="y" * 70_000),
        "error": CallResult(ok=False, text="z" * 70_000),
    }
    names = tuple(results)
    scenario = (
        "start()\n"
        f"replies = [call(n + 1, name, {{}}) for n, name in enumerate({names!r})]\n"
        "short = [{k: v if k != 'value' else len(v['rows']) for k, v in r.items()}"
        " for r in replies]\n"
        "send({'type': 'text', 'value': json.dumps(short)})\n"
        "done()\n"
        "exit_status()\n"
    )

    outcome = _run(
        monkeypatch,
        scenario,
        call_tool=lambda name, _arguments: results[name],
        tool_names=names,
        limits=limits,
    )

    assert outcome.ok, outcome
    fits, large, text, error = json.loads(outcome.texts[0])
    assert fits == {"type": "result", "id": 1, "ok": True, "value": 60_000}
    for reply, name in ((large, "large"), (text, "text"), (error, "error")):
        assert reply["ok"] is False
        assert reply["error"].startswith(f'Tool "{name}" returned a result of 70')
        assert reply["error"].endswith(
            "bytes, more than the 65536-byte limit for one result; "
            "ask the tool for less"
        )


def test_reply_limit_defaults_to_the_transport_message_size() -> None:
    assert ScriptLimits().reply_bytes == 16 * 1024 * 1024


def test_a_reply_counts_utf8_bytes_not_ascii_escapes() -> None:
    # Goal check r2 D2/U3: 3,000,000 accented characters are 6 MB of UTF-8
    # but 18 MB as ``\u00e9`` escapes; the reply fits the 16 MiB limit.
    text = "é" * 3_000_000
    limit = ScriptLimits().reply_bytes
    for result in (
        CallResult(ok=True, text=text),
        CallResult(ok=True, text="", value={"text": text}),
    ):
        line = host._encode_reply(1, "read", result, limit)
        assert len(line) < 7_000_000
        reply = json.loads(line)
        assert reply["ok"] is True
        assert reply.get("text", reply.get("value")) in (text, {"text": text})


def test_a_reply_with_a_lone_surrogate_keeps_it_escaped() -> None:
    # A lone surrogate has no UTF-8 form: the reply escapes it, as before.
    line = host._encode_reply(
        1, "read", CallResult(ok=True, text="a\udc80é"), ScriptLimits().reply_bytes
    )
    assert line == b'{"type":"result","id":1,"ok":true,"text":"a\\udc80\\u00e9"}\n'
    assert json.loads(line)["text"] == "a\udc80é"


def test_the_guests_line_limits_are_the_hosts() -> None:
    limits = ScriptLimits()
    assert prelude.MAX_LINE_BYTES == limits.line_bytes
    assert prelude.MAX_CALL_LINE_BYTES == limits.reply_bytes


def test_the_guest_encodes_lines_in_utf8_and_escapes_only_lone_surrogates() -> None:
    assert prelude.encode({"value": "é"}) == '{"value":"é"}\n'.encode()
    assert prelude.encode({"value": "\udc80é"}) == b'{"value":"\\udc80\\u00e9"}\n'


def test_a_call_line_may_be_as_long_as_a_reply(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # Goal check r2 D3: a call's arguments are not held to the line limit
    # but to the reply limit; every other line still is.
    limits = ScriptLimits(wall_seconds=WALL, line_bytes=4096, reply_bytes=64 * 1024)
    seen: list[str] = []

    def write(name: str, arguments_json: str) -> CallResult:
        seen.append(arguments_json)
        return CallResult(ok=True, text="wrote")

    def scenario(size: int) -> str:
        # The prelude's compact form, by which the host tells a call line.
        message = {"type": "call", "name": "write", "args": {"content": "x" * size}}
        line = json.dumps({**message, "id": 1}, separators=(",", ":")) + "\n"
        return (
            "start()\n"
            f"raw({line.encode()!r})\n"
            "send({'type': 'text', 'value': recv()['text']})\n"
            "done()\n"
            "exit_status()\n"
        )

    outcome = _run(
        monkeypatch,
        scenario(50_000),
        call_tool=write,
        tool_names=("write",),
        limits=limits,
    )
    assert outcome.ok, outcome
    assert outcome.output == ("wrote",)
    assert seen == [json.dumps({"content": "x" * 50_000}, ensure_ascii=False)]

    seen.clear()
    _sandbox_error(
        _run(
            monkeypatch,
            scenario(70_000),
            call_tool=write,
            tool_names=("write",),
            limits=limits,
        ),
        "a guest line exceeded 4096 bytes",
    )
    assert seen == []
    assert ScriptLimits().line_bytes == 1024 * 1024
    with pytest.raises(ValueError, match="reply_bytes"):
        ScriptLimits(reply_bytes=0)


def test_a_script_failure_carries_its_traceback(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    error = {
        "type": "ValueError",
        "message": "bad",
        "traceback": "Traceback ...\nValueError: bad\n",
    }
    scenario = (
        f"start()\nsend({{'type': 'done', 'ok': False, 'error': {error!r}}})\nhang()\n"
    )
    outcome = _run(monkeypatch, scenario)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT
    assert outcome.error.message == "Traceback ...\nValueError: bad"


def test_an_unknown_tool_name_never_reaches_the_callback(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    scenario = (
        "start()\n"
        "reply = call(1, 'reed', {})\n"
        "send({'type': 'text', 'value': json.dumps(reply)})\n"
        "done()\n"
    )
    outcome = _run(monkeypatch, scenario)
    assert outcome.ok, outcome
    reply = json.loads(outcome.texts[0])
    assert reply["ok"] is False
    assert "Did you mean tools.read?" in reply["error"]
    assert outcome.calls == ()


# --- protocol violations (red team: malformed JSON crashed the spike host) --------


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        (b"not json\n", "not JSON"),
        (b"\xff\xfe\n", "not JSON"),
        (b"[" * 100_000 + b"\n", "not JSON"),
        (
            b'{"type": "call", "id": 1, "name": "read", "args": {"x": NaN}}\n',
            "not JSON",
        ),
        (
            b'{"type": "call", "id": 1, "name": "read", "args": {"x": 1e999}}\n',
            "not JSON",
        ),
        (b'{"type": "done", "ok": true, "extra": -1e999}\n', "not JSON"),
        (b'{"type": "text", "value": "x", "n": 1e400}\n', "not JSON"),
        (b"[1, 2]\n", "not a JSON object"),
        (b'{"type": "shell"}\n', "unknown type"),
        (b'{"type": ["text"]}\n', "unknown type"),
        (b'{"type": "text", "value": 3}\n', "no string value"),
        (b'{"type": "call", "id": 2, "name": "read", "args": {}}\n', "unexpected id"),
        (
            b'{"type": "call", "id": true, "name": "read", "args": {}}\n',
            "unexpected id",
        ),
        (b'{"type": "call", "id": 1, "name": 5, "args": {}}\n', "malformed"),
        (b'{"type": "call", "id": 1, "name": "read", "args": []}\n', "malformed"),
        (b'{"type": "done"}\n', "malformed done"),
        (b'{"type": "done", "ok": false, "error": {"type": "X"}}\n', "malformed done"),
    ],
)
def test_protocol_violations_kill_the_worker_without_raising(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], line: bytes, fragment: str
) -> None:
    scenario = (
        f"start()\nsend({{'type': 'text', 'value': 'before'}})\nraw({line!r})\nhang()\n"
    )
    started = time.monotonic()
    outcome = _run(monkeypatch, scenario)
    _sandbox_error(outcome, fragment)
    assert outcome.error is not None
    assert outcome.error.message.startswith("protocol violation: ")
    assert outcome.output == ("before",)
    assert time.monotonic() - started < SOON


def test_more_outstanding_requests_than_the_limit_are_a_violation(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    stop = threading.Event()
    calls: list[str] = []

    def call_tool(name: str, arguments_json: str) -> CallResult:
        calls.append(name)
        stop.wait(WALL)
        return CallResult(ok=True, text="late")

    # The guest never reads its stdin and keeps calling (the call flood).
    scenario = (
        "start()\n"
        "for n in range(1, 10_000):\n"
        "    send({'type': 'call', 'id': n, 'name': 'read', 'args': {}})\n"
        "hang()\n"
    )
    outcome = _run(monkeypatch, scenario, call_tool=call_tool, tool_stop=stop)
    _sandbox_error(outcome, "more than 16 requests outstanding")
    # The calls usually arrive in one chunk, so the run may end before the
    # first callback starts; the callback blocks, so it runs at most once.
    assert calls in ([], ["read"])
    assert stop.is_set()


def test_requests_up_to_the_limit_run_and_get_their_replies(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    def call_tool(name: str, arguments_json: str) -> CallResult:
        return CallResult(ok=True, text=arguments_json)

    scenario = (
        "start()\n"
        "for n in range(1, 17):\n"
        "    send({'type': 'call', 'id': n, 'name': 'read', 'args': {'n': n}})\n"
        "replies = [recv() for _ in range(16)]\n"
        "send({'type': 'text', 'value': json.dumps(sorted(r['id'] for r in replies))})\n"
        "done()\n"
        "exit_status()\n"
    )
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    assert outcome.ok, outcome
    assert json.loads(outcome.texts[0]) == list(range(1, 17))
    assert [c.status for c in outcome.calls] == [CallStatus.OK] * 16


@pytest.mark.parametrize(
    ("name", "reply_bytes"), [("read", 4 * 1024 * 1024), ("unknown", 0)]
)
def test_unread_replies_keep_their_calls_outstanding(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], name: str, reply_bytes: int
) -> None:
    # The guest never reads its stdin and keeps calling. A reply stays
    # outstanding until it is written in full, so at most 16 unread replies
    # are ever buffered and a further call is a violation. Small
    # (unknown-tool) replies fit in the pipe until it fills.
    def call_tool(tool: str, arguments_json: str) -> CallResult:
        return CallResult(ok=True, text="r" * reply_bytes)

    scenario = (
        "start()\n"
        "for n in range(1, 100_000):\n"
        f"    send({{'type': 'call', 'id': n, 'name': {name!r}, 'args': {{}}}})\n"
        "    time.sleep(0.0005 if n == 1 else 0)\n"
        "hang()\n"
    )
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    _sandbox_error(outcome, "more than 16 requests outstanding")
    assert len(outcome.calls) <= 16


def test_a_large_reply_the_guest_never_reads_does_not_block_the_host(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # The guest asks for 8 MiB, never reads it, and floods output: the host's
    # writes must not block, so it still reads the flood up to the cap.
    def call_tool(name: str, arguments_json: str) -> CallResult:
        return CallResult(ok=True, text="x" * (8 * 1024 * 1024))

    scenario = (
        "start()\n"
        "send({'type': 'call', 'id': 1, 'name': 'read', 'args': {}})\n"
        "while True:\n"
        "    send({'type': 'text', 'value': 'y' * 1000})\n"
    )
    started = time.monotonic()
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT, outcome.error
    assert "output exceeded" in outcome.error.message
    assert time.monotonic() - started < SOON


def test_a_violation_after_a_call_in_the_same_chunk_ends_the_run_before_the_tool(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # Red-team V4: a call and a broken line in one write raced the I/O
    # thread, so the tool sometimes ran although the run had failed.
    ran: list[str] = []

    def call_tool(name: str, arguments_json: str) -> CallResult:
        ran.append(name)
        return CallResult(ok=True, text="did it")

    line = b'{"type":"call","id":1,"name":"write","args":{"path":"x"}}\ngarbage\n'
    scenario = f"start()\nraw({line!r})\nhang()\n"
    for _ in range(10):
        outcome = _run(monkeypatch, scenario, call_tool=call_tool)
        _sandbox_error(outcome, "protocol violation: ")
        assert outcome.calls == ()
    assert ran == []


@pytest.mark.parametrize("limits", [LIMITS, ScriptLimits()])
def test_a_call_made_just_before_done_always_starts(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], limits: ScriptLimits
) -> None:
    # Pi: a call the script made has started, also when the script ends
    # right after it; whether its write shares a chunk with the done does
    # not matter. Without a deadline (goal-check M17) nothing but the end
    # of the run sets the stop.
    stop = threading.Event()
    started: list[str] = []
    settles: list[Callable[[CallResult], None]] = []

    def start_tool(
        name: str, arguments_json: str, settle: Callable[[CallResult], None]
    ) -> None:
        assert not stop.is_set()  # set only once the call has started
        started.append(name)
        settles.append(settle)

    line = (
        b'{"type":"call","id":1,"name":"write","args":{}}\n{"type":"done","ok":true}\n'
    )
    for _ in range(10):
        stop = threading.Event()
        outcome = _run(
            monkeypatch,
            f"start()\nraw({line!r})\nhang()\n",
            start_tool=start_tool,
            tool_stop=stop,
            limits=limits,
        )
        assert outcome.ok, outcome
        # It did not settle before the run ended: it counts as cancelled.
        assert [(c.name, c.status) for c in outcome.calls] == [
            ("write", CallStatus.CANCELLED)
        ]
        assert stop.is_set()
    assert started == ["write"] * 10
    for settle in settles:
        settle(CallResult(ok=True, text="late"))  # after the run: ignored


def test_a_starter_failure_before_done_is_the_outcome(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    def start_tool(
        name: str, arguments_json: str, settle: Callable[[CallResult], None]
    ) -> None:
        raise RuntimeError("starter broke")

    line = (
        b'{"type":"call","id":1,"name":"write","args":{}}\n{"type":"done","ok":true}\n'
    )
    for _ in range(5):
        outcome = _run(
            monkeypatch, f"start()\nraw({line!r})\nhang()\n", start_tool=start_tool
        )
        _sandbox_error(
            outcome, "the write tool callback failed: RuntimeError: starter broke"
        )
        assert [c.status for c in outcome.calls] == [CallStatus.ERROR]


def test_the_deadline_ends_a_start_that_blocks_after_done(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # A call made before the done may wait (for a server's readiness) while
    # it starts; the deadline still sets tool_stop, which ends that wait.
    stop = threading.Event()
    clock = JumpClock()
    monkeypatch.setattr(host, "time", clock)
    original = host._Channel._on_done

    def on_done(channel: host._Channel, message: dict[str, Any]) -> None:
        clock.advance(WALL - 0.5)
        original(channel, message)

    monkeypatch.setattr(host._Channel, "_on_done", on_done)

    def start_tool(
        name: str, arguments_json: str, settle: Callable[[CallResult], None]
    ) -> None:
        assert stop.wait(WALL)
        settle(CallResult(ok=False, text="stopped", cancelled=True))

    line = (
        b'{"type":"call","id":1,"name":"write","args":{}}\n{"type":"done","ok":true}\n'
    )
    started = time.monotonic()
    outcome = _run(
        monkeypatch,
        f"start()\nraw({line!r})\nhang()\n",
        start_tool=start_tool,
        tool_stop=stop,
    )
    assert time.monotonic() - started < SOON
    # The script had finished; the end of the run cancelled the call.
    assert outcome.ok, outcome
    assert [c.status for c in outcome.calls] == [CallStatus.CANCELLED]


def test_calls_run_at_the_same_time_and_settle_in_any_order(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    pending: list[tuple[str, Callable[[CallResult], None]]] = []
    activity_threads: set[int] = set()

    def start_tool(
        name: str, arguments_json: str, settle: Callable[[CallResult], None]
    ) -> None:
        pending.append((arguments_json, settle))

    def waiter(activity: threading.Event, cancel: threading.Event) -> None:
        activity_threads.add(threading.get_ident())
        if len(pending) == 2:
            # Both calls started before either settled; settle the second
            # first, as a faster tool would.
            for arguments_json, settle in reversed(pending):
                settle(CallResult(ok=True, text=arguments_json))
            pending.clear()
        activity.wait(0.05)

    scenario = (
        "start()\n"
        "send({'type': 'call', 'id': 1, 'name': 'read', 'args': {'n': 1}})\n"
        "send({'type': 'call', 'id': 2, 'name': 'write', 'args': {'n': 2}})\n"
        "send({'type': 'text', 'value': 'while they run'})\n"
        "replies = [recv(), recv()]\n"
        "send({'type': 'text', 'value': json.dumps([r['id'] for r in replies])})\n"
        "done()\n"
        "exit_status()\n"
    )
    outcome = _run(monkeypatch, scenario, start_tool=start_tool, activity_waiter=waiter)
    assert outcome.ok, outcome
    assert outcome.output == ("while they run", "[2, 1]")
    # The record keeps the order the script made the calls in.
    assert [(c.name, c.status) for c in outcome.calls] == [
        ("read", CallStatus.OK),
        ("write", CallStatus.OK),
    ]
    assert activity_threads == {threading.get_ident()}


def test_a_done_while_a_call_runs_ends_the_run_and_drops_the_reply(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    stop = threading.Event()
    stopped_while_running: list[bool] = []

    def call_tool(name: str, arguments_json: str) -> CallResult:
        time.sleep(0.6)
        stopped_while_running.append(stop.is_set())
        return CallResult(ok=True, text="did it")

    scenario = (
        "start()\n"
        "send({'type': 'call', 'id': 1, 'name': 'write', 'args': {}})\n"
        "time.sleep(0.3)\n"
        "done()\n"
        "hang()\n"
    )
    outcome = _run(monkeypatch, scenario, call_tool=call_tool, tool_stop=stop)
    assert outcome.ok, outcome
    assert [c.status for c in outcome.calls] == [CallStatus.OK]
    # After a done the stop waits for the calling thread.
    assert stopped_while_running == [False]
    assert stop.is_set()


def test_lone_surrogates_from_the_guest_become_replacement_characters(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # Red-team: lone surrogates parsed into host strings that cannot be encoded
    # as UTF-8, breaking every downstream sink. Escaped and raw (surrogatepass
    # bytes) forms both reach json.loads.
    seen: list[str] = []

    def call_tool(name: str, arguments_json: str) -> CallResult:
        seen.append(arguments_json)
        return CallResult(ok=True, text="ok")

    raw_surrogate = "\udfff".encode("utf-8", "surrogatepass")
    text_line = b'{"type":"text","value":"A\\ud800B"}\n'
    call_line = (
        b'{"type":"call","id":1,"name":"write","args":{"k\\udc00":"'
        + raw_surrogate
        + b'","ok":"\\ud83d\\ude00"}}\n'
    )
    done_line = (
        b'{"type":"done","ok":false,"error":{"type":"ValueError",'
        b'"message":"\\ud83d","traceback":"ValueError: \\ud83d"}}\n'
    )
    scenario = (
        f"start()\nraw({text_line!r})\nraw({call_line!r})\nrecv()\n"
        f"raw({done_line!r})\nhang()\n"
    )
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    assert outcome.output == ("A\ufffdB",)
    assert json.loads(seen[0]) == {"k\ufffd": "\ufffd", "ok": "\U0001f600"}
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT
    assert outcome.error.message == "ValueError: \ufffd"
    for text in (*outcome.output, *seen, outcome.error.message):
        text.encode("utf-8")


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be", "utf-32-le", "utf-16"])
def test_guest_lines_must_be_utf8(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], encoding: str
) -> None:
    # json.loads(bytes) would detect UTF-16/32 itself, and their escapes hide
    # from a byte-level surrogate check; the wire is UTF-8 only.
    def call_tool(name: str, arguments_json: str) -> CallResult:
        raise AssertionError("an off-wire encoding reached the callback")

    body = '{"type":"call","id":1,"name":"write","args":{"k":"\\ud800"}}'
    line = body.encode(encoding) + b"\n"
    scenario = f"start()\nraw({line!r})\nhang()\n"
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    _sandbox_error(outcome, "not JSON")
    assert outcome.calls == ()


def test_a_reply_blocked_on_a_full_pipe_still_meets_the_deadline(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    clock = JumpClock()
    monkeypatch.setattr(host, "time", clock)
    original = host._Channel._write_stdin
    blocked = threading.Event()

    def write_stdin(channel: host._Channel) -> None:
        # The guest reads no more: past the first write the pipe is full.
        original(channel)
        if called.is_set() and channel._out and not blocked.is_set():
            blocked.set()
            clock.advance(WALL)

    monkeypatch.setattr(host._Channel, "_write_stdin", write_stdin)
    called = threading.Event()

    def call_tool(name: str, arguments_json: str) -> CallResult:
        called.set()
        return CallResult(ok=True, text="x" * (8 * 1024 * 1024))

    scenario = (
        "start()\nsend({'type': 'call', 'id': 1, 'name': 'read', 'args': {}})\nhang()\n"
    )
    started = time.monotonic()
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    assert blocked.is_set()
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.TIMEOUT
    assert outcome.error.message == "Execution timed out after 60 s"
    assert time.monotonic() - started < SOON


def test_a_forged_done_is_terminal(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    scenario = (
        "start()\n"
        "send({'type': 'text', 'value': 'a'})\n"
        'raw(b\'{"type":"done","ok":true}\\n{"type":"text","value":"same chunk"}\\n\')\n'
        "send({'type': 'text', 'value': 'after'})\n"
        "send({'type': 'call', 'id': 1, 'name': 'read', 'args': {}})\n"
        "hang()\n"
    )
    started = time.monotonic()
    outcome = _run(monkeypatch, scenario)
    assert outcome.ok, outcome
    assert outcome.output == ("a",)
    assert time.monotonic() - started < SOON


def test_an_oversized_line_is_caught_while_buffering(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # No newline ever arrives: the cap must fire on the buffered bytes.
    scenario = (
        'start()\nraw(b\'{"type":"text","value":"\' + b\'x\' * 300_000)\nhang()\n'
    )
    limits = ScriptLimits(wall_seconds=WALL, line_bytes=64 * 1024)
    started = time.monotonic()
    outcome = _run(monkeypatch, scenario, limits=limits)
    _sandbox_error(outcome, "a guest line exceeded 65536 bytes")
    assert time.monotonic() - started < SOON


@pytest.mark.parametrize(
    ("limits", "fragment"),
    [
        (ScriptLimits(wall_seconds=WALL, output_chars=10_000), "of 10000 characters"),
        (ScriptLimits(wall_seconds=WALL, output_messages=50), "or 50 text()"),
    ],
)
def test_a_print_flood_hits_the_output_cap(
    monkeypatch: pytest.MonkeyPatch,
    spawned: list[int],
    limits: ScriptLimits,
    fragment: str,
) -> None:
    scenario = "start()\nwhile True:\n    send({'type': 'text', 'value': 'z' * 100})\n"
    outcome = _run(monkeypatch, scenario, limits=limits)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT
    assert fragment in outcome.error.message
    assert outcome.error.message.startswith("script output exceeded the limit of ")
    assert "write large data to a file with a tool" in outcome.error.message
    assert sum(len(item) for item in outcome.texts) <= limits.output_chars
    assert len(outcome.output) <= limits.output_messages


def test_a_guest_blocked_in_a_read_ends_at_the_wall_limit(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    scenario = "start()\nrecv()\n"
    limits = ScriptLimits(wall_seconds=0.8)
    started = time.monotonic()
    outcome = _run(monkeypatch, scenario, limits=limits)
    elapsed = time.monotonic() - started
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.TIMEOUT
    # The guest would block for ever, so the upper bound only ends a hang.
    assert 0.7 < elapsed < SOON
    assert 0.7 < outcome.wall_seconds < SOON


# --- worker status ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "kind", "fragment"),
    [
        (
            "recv()\nsend({'type': 'done', 'ok': True})\nhang()\n",
            ErrorKind.SANDBOX,
            "before the worker was ready",
        ),
        (
            "ready(sha256='cd' * 32)\nhang()\n",
            ErrorKind.SANDBOX,
            "unexpected backend or runtime",
        ),
        (
            "ready(backend='native')\nhang()\n",
            ErrorKind.SANDBOX,
            "unexpected backend or runtime",
        ),
        (
            "raw(b'garbage\\n', STATUS_FD)\nhang()\n",
            ErrorKind.SANDBOX,
            "malformed status line",
        ),
        (
            "raw(b'x' * 70_000, STATUS_FD)\nhang()\n",
            ErrorKind.SANDBOX,
            "status output is too large",
        ),
        (
            "exit_status('error', detail='no runtime')\n",
            ErrorKind.SANDBOX,
            "could not start the script: no runtime",
        ),
        ("start()\n", ErrorKind.SANDBOX, "exited without reporting its status"),
        ("start()\nexit_status('trap-interrupt')\n", ErrorKind.TIMEOUT, "CPU backstop"),
        (
            "start()\nexit_status('trap-stack')\n",
            ErrorKind.SCRIPT,
            "wasm stack overflow",
        ),
        (
            "start()\nexit_status('error', code=3)\n",
            ErrorKind.SANDBOX,
            "rejected a host message",
        ),
        (
            "start()\nexit_status('error', code=7)\n",
            ErrorKind.SCRIPT,
            "exited with status 7",
        ),
        (
            "start()\nexit_status('ok', code=0)\n",
            ErrorKind.SCRIPT,
            "exited with status 0",
        ),
        (
            "start()\nexit_status('error', detail='wasm trap: unreachable')\n",
            ErrorKind.SANDBOX,
            "stopped unexpectedly: wasm trap: unreachable",
        ),
    ],
)
def test_worker_status_decides_runs_without_a_done_line(
    monkeypatch: pytest.MonkeyPatch,
    spawned: list[int],
    scenario: str,
    kind: ErrorKind,
    fragment: str,
) -> None:
    outcome = _run(monkeypatch, scenario)
    assert outcome.error is not None, outcome
    assert outcome.error.kind is kind, outcome.error
    assert fragment in outcome.error.message, outcome.error.message


def test_worker_stderr_is_kept_capped_as_diagnostics(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    scenario = (
        "start()\nraw(b'e' * 100_000 + b'TAIL', 2)\nexit_status('error', code=1)\n"
    )
    limits = ScriptLimits(wall_seconds=WALL, stderr_bytes=1000)
    outcome = _run(monkeypatch, scenario, limits=limits)
    assert outcome.diagnostics.startswith("e" * 996 + "TAIL")
    assert (
        'worker exit: {"type": "exit", "reason": "error", "code": 1}'
        in outcome.diagnostics
    )


def test_a_worker_that_cannot_start_is_a_sandbox_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool_stop = threading.Event()
    outcome = host.run_script(
        "pass",
        call_tool=_no_tools,
        tools=(),
        tool_stop=tool_stop,
        paths=CodemodePaths(Path("/nonexistent-codemode-root")),
        python="/nonexistent/python",
    )
    _sandbox_error(outcome, "Failed to start the worker")
    assert tool_stop.is_set()


# --- limits checked before spawning -----------------------------------------------


def test_oversized_code_and_a_preset_cancel_never_spawn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_spawn(*args: Any) -> list[str]:
        raise AssertionError("spawned a worker")

    monkeypatch.setattr(host, "_worker_argv", no_spawn)
    big_stop = threading.Event()
    big = host.run_script(
        "x" * 101,
        call_tool=_no_tools,
        tools=(),
        limits=ScriptLimits(code_bytes=100),
        tool_stop=big_stop,
    )
    assert big.error is not None
    assert big.error.kind is ErrorKind.SCRIPT
    assert "101 bytes, more than the 100-byte limit" in big.error.message
    assert big_stop.is_set()
    cancel = threading.Event()
    cancel.set()
    aborted_stop = threading.Event()
    aborted = host.run_script(
        "pass",
        call_tool=_no_tools,
        tools=(),
        cancel=cancel,
        tool_stop=aborted_stop,
    )
    assert aborted.error is not None
    assert aborted.error.kind is ErrorKind.ABORTED
    assert aborted_stop.is_set()


@pytest.mark.parametrize("value", [0, -1.0, float("nan"), float("inf"), True])
def test_limits_must_be_positive_and_finite(value: float) -> None:
    with pytest.raises(
        ValueError, match="wall_seconds must be a positive finite number"
    ):
        ScriptLimits(wall_seconds=value)


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        ({"wall_seconds": 2_200_000.0}, "at most 2160000 s"),
        ({"wall_seconds": 2_160_000.0 - 4}, "at most 2160000 s"),
        ({"memory_bytes": 4 * 1024**3 + 1}, "memory_bytes must be at most"),
        ({"memory_bytes": 1024.0 * 1024}, "memory_bytes must be an int"),
    ],
)
def test_limits_the_worker_would_refuse_are_refused_up_front(
    limits: dict[str, float], message: str
) -> None:
    # Red-team: these used to construct and then fail as a confusing sandbox
    # error ("malformed run request") from the worker.
    with pytest.raises(ValueError, match=message):
        ScriptLimits(**limits)  # type: ignore[arg-type]


def test_limit_bounds_match_the_worker() -> None:
    assert outcome_module.MEMORY_BYTES_MAX == worker.WASM32_MEMORY_MAX
    assert outcome_module.CPU_SECONDS_MAX == worker.CPU_SECONDS_MAX
    largest = ScriptLimits(
        wall_seconds=worker.CPU_SECONDS_MAX - 5, memory_bytes=worker.WASM32_MEMORY_MAX
    )
    request = json.loads(host._run_request(CodemodePaths(Path("/x")), PIN, largest))
    worker.RunConfig.from_request(request)  # does not raise


# --- cancellation -----------------------------------------------------------------


def test_cancel_during_a_tool_callback_aborts_and_marks_the_call(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    cancel = threading.Event()
    tool_stop = threading.Event()

    def call_tool(name: str, arguments_json: str) -> CallResult:
        threading.Timer(0.2, cancel.set).start()
        assert tool_stop.wait(WALL), "the runner never signalled tool_stop"
        return CallResult(ok=False, text="interrupted", cancelled=True)

    scenario = (
        "start()\n"
        "call(1, 'read', {})\n"
        "send({'type': 'text', 'value': 'not reached'})\n"
        "done()\n"
    )
    started = time.monotonic()
    outcome = _run(
        monkeypatch, scenario, call_tool=call_tool, cancel=cancel, tool_stop=tool_stop
    )
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.ABORTED
    assert outcome.error.message == "Execution aborted"
    assert [(c.name, c.status) for c in outcome.calls] == [
        ("read", CallStatus.CANCELLED)
    ]
    assert outcome.output == ()
    assert time.monotonic() - started < SOON


def test_the_deadline_during_a_tool_callback_signals_tool_stop(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    tool_stop = threading.Event()
    clock = JumpClock()
    monkeypatch.setattr(host, "time", clock)

    def call_tool(name: str, arguments_json: str) -> CallResult:
        clock.advance(WALL)
        assert tool_stop.wait(WALL)
        return CallResult(ok=False, text="stopped", cancelled=True)

    scenario = "start()\ncall(1, 'read', {})\ndone()\n"
    outcome = _run(monkeypatch, scenario, call_tool=call_tool, tool_stop=tool_stop)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.TIMEOUT
    assert [c.status for c in outcome.calls] == [CallStatus.CANCELLED]


def test_cancel_during_guest_compute_aborts_promptly(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    cancel = threading.Event()
    on_guest_text(monkeypatch, "working", cancel.set)
    scenario = (
        "start()\nsend({'type': 'text', 'value': 'working'})\nwhile True:\n    pass\n"
    )
    started = time.monotonic()
    outcome = _run(monkeypatch, scenario, cancel=cancel)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.ABORTED
    assert outcome.output == ("working",)
    assert time.monotonic() - started < SOON


def test_a_raising_callback_is_a_sandbox_error(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    def call_tool(name: str, arguments_json: str) -> CallResult:
        raise RuntimeError("boom")

    scenario = "start()\ncall(1, 'read', {})\ndone()\n"
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    _sandbox_error(outcome, "the read tool callback failed: RuntimeError: boom")
    assert [c.status for c in outcome.calls] == [CallStatus.ERROR]


@pytest.mark.parametrize(("returned", "type_name"), [(None, "NoneType"), ("ok", "str")])
def test_a_callback_returning_a_non_call_result_is_a_sandbox_error(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], returned: Any, type_name: str
) -> None:
    # Red-team: reading .cancelled outside the guarded call made run_script raise.
    def call_tool(name: str, arguments_json: str) -> CallResult:
        return returned  # type: ignore[no-any-return]

    scenario = "start()\ncall(1, 'read', {})\ndone()\n"
    outcome = _run(monkeypatch, scenario, call_tool=call_tool)
    _sandbox_error(
        outcome,
        f"the read tool callback failed: TypeError: returned {type_name}, "
        "not CallResult",
    )
    assert [c.status for c in outcome.calls] == [CallStatus.ERROR]


# --- tool_stop ownership ----------------------------------------------------------


def test_a_tool_stop_already_set_is_refused_without_spawning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_spawn(*args: Any) -> list[str]:
        raise AssertionError("spawned a worker")

    monkeypatch.setattr(host, "_worker_argv", no_spawn)
    used = threading.Event()
    used.set()  # e.g. left over from an earlier run
    outcome = host.run_script("pass", call_tool=_no_tools, tools=(), tool_stop=used)
    _sandbox_error(outcome, "tool_stop must be a fresh event")


def test_a_nested_run_cannot_share_the_outer_tool_stop(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # Red-team: a nested run with the same event set it on exit, so every later
    # callback of the outer run saw "stop" at entry.
    stop = threading.Event()
    stop_at_entry: list[bool] = []
    inner: list[ScriptOutcome] = []

    def call_tool(name: str, arguments_json: str) -> CallResult:
        stop_at_entry.append(stop.is_set())
        if name == "read":
            inner.append(
                host.run_script("pass", call_tool=_no_tools, tools=(), tool_stop=stop)
            )
        return CallResult(ok=True, text="r")

    scenario = "start()\ncall(1, 'read', {})\ncall(2, 'write', {})\ndone()\nhang()\n"
    outcome = _run(monkeypatch, scenario, call_tool=call_tool, tool_stop=stop)
    assert outcome.ok, outcome
    assert stop_at_entry == [False, False]
    assert inner[0].error is not None
    assert "tool_stop must be a fresh event" in inner[0].error.message
    assert stop.is_set()  # set once the outer run ended
    assert host._tool_stops_in_use == set()


# --- start-up failures ------------------------------------------------------------


def _failing_pipe(fail_on: int) -> Callable[[], tuple[int, int]]:
    real_pipe = os.pipe
    count = 0

    def pipe() -> tuple[int, int]:
        # Count only the runner's own pipes, not subprocess's.
        nonlocal count
        if sys._getframe(1).f_globals.get("__name__") == host.__name__:
            count += 1
            if count == fail_on:
                raise OSError(24, "Too many open files")
        return real_pipe()

    return pipe


@pytest.mark.parametrize("fail_on", [1, 2])
def test_no_fd_for_a_pipe_is_a_sandbox_error(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], fail_on: int
) -> None:
    # Red-team: EMFILE on the status pipe (1) raised out of run_script; the
    # wake pipe (2) is created after the worker started.
    before = _open_fds()
    monkeypatch.setattr(os, "pipe", _failing_pipe(fail_on))
    outcome = _run(monkeypatch, "start()\ndone()\n")
    monkeypatch.undo()
    _sandbox_error(outcome, "Failed to start the worker: [Errno 24]")
    assert len(spawned) == fail_on - 1
    assert _open_fds() <= before


def test_no_thread_for_the_io_loop_is_a_sandbox_error(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    def no_thread(self: Any) -> None:
        raise RuntimeError("can't start new thread")

    before = _open_fds()
    monkeypatch.setattr(host._Channel, "start", no_thread)
    outcome = _run(monkeypatch, "start()\ndone()\n")
    _sandbox_error(outcome, "Failed to start the worker: can't start new thread")
    assert len(spawned) == 1
    assert _open_fds() <= before


# --- cleanup ----------------------------------------------------------------------


def _open_fds() -> set[int]:
    return {
        int(name)
        for name in os.listdir(
            "/dev/fd" if os.path.isdir("/dev/fd") else "/proc/self/fd"
        )
    }


def test_runs_leak_no_processes_fds_or_threads(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    scenarios = [
        "start()\ndone()\n",
        "start()\nraw(b'nope\\n')\nhang()\n",
        "start()\nwhile True:\n    send({'type': 'text', 'value': 'z' * 100})\n",
        "start()\nrecv()\n",
    ]
    _run(monkeypatch, scenarios[0])  # warm up lazily created fds
    fds = _open_fds()
    threads = threading.active_count()
    for scenario in scenarios:
        _run(
            monkeypatch,
            scenario,
            limits=ScriptLimits(wall_seconds=0.5, output_messages=20),
        )
    assert threading.active_count() == threads
    assert _open_fds() == fds
    assert not any(t.name == "codemode-io" for t in threading.enumerate())


@pytest.mark.parametrize("failure", ["exception", "keyboard", "cancel"])
def test_activity_waiter_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    spawned: list[int],
    failure: str,
) -> None:
    session_thread = threading.current_thread()
    seen = []

    def waiter(activity: threading.Event, cancel: threading.Event) -> None:
        assert threading.current_thread() is session_thread
        seen.append(True)
        if failure == "exception":
            raise RuntimeError("activity failure")
        if failure == "keyboard":
            raise KeyboardInterrupt
        cancel.set()

    outcome = _run(monkeypatch, "start(); time.sleep(10)", activity_waiter=waiter)
    assert seen and spawned
    assert outcome.error is not None
    assert outcome.error.kind is (
        ErrorKind.SANDBOX if failure == "exception" else ErrorKind.ABORTED
    )


def test_activity_queue_and_event_have_no_lost_wake() -> None:
    # Exercise the production publication/acknowledgement methods with racing
    # producers, without pipes. The final publication must remain observable.
    import queue

    channel = object.__new__(host._Channel)
    channel.inbox = queue.SimpleQueue()
    channel.activity = threading.Event()
    channel._activity_lock = threading.Lock()
    barrier = threading.Barrier(2)

    def producer() -> None:
        for index in range(1000):
            barrier.wait()
            channel.post_activity(host._Call(index, "read", "{}"))
            barrier.wait()

    thread = threading.Thread(target=producer)
    thread.start()
    try:
        for _ in range(1000):
            barrier.wait()
            event = channel.take_activity()
            barrier.wait()
            if event is None:
                assert channel.activity.is_set()
                assert channel.take_activity() is not None
            assert channel.take_activity() is None
            assert not channel.activity.is_set()
    finally:
        thread.join(timeout=2)
    assert not thread.is_alive()


def test_io_base_exception_signals_activity_and_tool_stop(
    monkeypatch: pytest.MonkeyPatch,
    spawned: list[int],
) -> None:
    def fail(channel: host._Channel) -> None:
        raise SystemExit("I/O stopped")

    monkeypatch.setattr(host._Channel, "_loop", fail)
    stop = threading.Event()

    def waiter(activity: threading.Event, cancel: threading.Event) -> None:
        activity.wait()

    outcome = _run(
        monkeypatch,
        "start(); time.sleep(10)",
        tool_stop=stop,
        activity_waiter=waiter,
    )
    _sandbox_error(outcome, "I/O stopped")
    assert stop.is_set() and spawned


def _inject_completion_fault(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> tuple[list[host._Channel], threading.Event]:
    channels: list[host._Channel] = []
    original_start = host._Channel.start
    stop = threading.Event()
    original_stop_set = stop.set

    def fail() -> None:
        raise RuntimeError("completion fault")

    def start(channel: host._Channel) -> None:
        channels.append(channel)
        if failure == "finished":
            monkeypatch.setattr(channel.finished, "set", fail)
        original_start(channel)

    def stop_set() -> None:
        if threading.current_thread().name == "codemode-io":
            fail()
        original_stop_set()

    monkeypatch.setattr(host._Channel, "start", start)
    if failure == "kill":
        monkeypatch.setattr(host._Worker, "kill", lambda worker: fail())
    elif failure == "diagnostics":
        monkeypatch.setattr(host._Channel, "_diagnostics", lambda channel: fail())
    elif failure == "stop":
        monkeypatch.setattr(stop, "set", stop_set)

    return channels, stop


@pytest.mark.parametrize("with_waiter", [False, True])
@pytest.mark.parametrize("failure", ["kill", "diagnostics", "finished", "stop"])
def test_completion_failure_returns_and_reaps(
    monkeypatch: pytest.MonkeyPatch,
    spawned: list[int],
    with_waiter: bool,
    failure: str,
) -> None:
    channels, stop = _inject_completion_fault(monkeypatch, failure)
    outcomes: list[ScriptOutcome] = []
    failures: list[BaseException] = []

    def waiter(activity: threading.Event, cancel: threading.Event) -> None:
        activity.wait()  # Deliberately unbounded: completion must wake it.
        assert stop.is_set()  # Includes a fault in the stop setter itself.

    def drive() -> None:
        try:
            outcomes.append(
                _run(
                    monkeypatch,
                    # A violation: the I/O thread sets tool_stop itself (after
                    # a done the calling thread does, see run_script).
                    "start(); raw(b'garbage\\n'); hang()",
                    tool_stop=stop,
                    activity_waiter=waiter if with_waiter else None,
                )
            )
        except BaseException as exc:  # noqa: BLE001 - report driver failures on the test thread
            failures.append(exc)

    driver = threading.Thread(target=drive, daemon=True)
    started = time.monotonic()
    driver.start()
    driver.join(timeout=SOON)
    bounded = not driver.is_alive()
    if not bounded:
        # Rescue a regressed host without hanging pytest or leaving a group.
        for channel in channels:
            channel.post_activity(host._Finished(None))
        driver.join(timeout=host.REAP_TIMEOUT_SECONDS + 1)
    assert bounded, "host did not return after completion fault"
    assert not failures
    assert time.monotonic() - started < SOON
    assert len(outcomes) == 1
    _sandbox_error(outcomes[0], "completion fault")
    assert stop.is_set() and spawned
    assert all(_group_is_gone(pid) for pid in spawned)
    for pid in spawned:
        with pytest.raises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)


@pytest.mark.parametrize("fault", [OSError, PermissionError])
def test_signal_fault_still_kills_owned_group_and_reaps(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], fault: type[OSError]
) -> None:
    real_killpg = os.killpg
    attempted: list[int] = []

    def killpg(pid: int, sig: int) -> None:
        if sig == 0:
            real_killpg(pid, sig)
        else:
            attempted.append(pid)
            raise fault("signal fault")

    monkeypatch.setattr(os, "killpg", killpg)
    outcome = _run(monkeypatch, "start(); done(); hang()")
    assert outcome.error is None
    assert attempted and set(attempted) == set(spawned)
    assert all(_group_is_gone(pid) for pid in spawned)
    for pid in spawned:
        with pytest.raises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)


@pytest.mark.parametrize("queued", [False, True])
def test_dead_io_thread_never_waits_for_missing_completion(queued: bool) -> None:
    import queue

    channel = object.__new__(host._Channel)
    channel.inbox = queue.SimpleQueue()
    channel.activity = threading.Event()
    channel._activity_lock = threading.Lock()
    channel.stopped_with = None
    channel._thread = threading.Thread(target=lambda: None)
    channel._thread.start()
    channel._thread.join(timeout=1)
    assert not channel.alive()
    completed = host._Finished(None, ("completed",))
    if queued:
        channel.post_activity(completed)

    def waiter(activity: threading.Event, cancel: threading.Event) -> None:
        pytest.fail("dead I/O thread must not invoke an unbounded waiter")

    callbacks = host._Callbacks(host._starter(_no_tools), None)
    outcome = host._serve(channel, callbacks, threading.Event(), [], waiter)
    if queued:
        assert outcome is completed
    else:
        assert outcome.error is not None
        assert outcome.error.kind is ErrorKind.SANDBOX
        assert "without completion" in outcome.error.message


def test_standalone_polling_keyboard_interrupt_aborts_and_reaps(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    original_start = host._Channel.start
    interrupted = threading.Event()

    def start(channel: host._Channel) -> None:
        original_wait = channel.activity.wait

        def wait(timeout: float | None = None) -> bool:
            if not interrupted.is_set():
                interrupted.set()
                raise KeyboardInterrupt
            return original_wait(timeout)

        monkeypatch.setattr(channel.activity, "wait", wait)
        original_start(channel)

    monkeypatch.setattr(host._Channel, "start", start)
    outcome = _run(monkeypatch, "start(); hang()")
    assert interrupted.is_set()
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.ABORTED
    assert spawned and all(_group_is_gone(pid) for pid in spawned)


_PIECE = "p" * prelude.TEXT_PIECE_CHARS


def test_text_in_pieces_is_one_item(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # Goal-check finding M18: the prelude sends long text in pieces that fit
    # the line limit; the host joins them, and they count as one call.
    # Build the payload in the child: Linux caps each argv item at 128 KiB.
    scenario = (
        "start()\n"
        f"piece = 'p' * {prelude.TEXT_PIECE_CHARS}\n"
        "send({'type': 'text', 'value': piece, 'more': True})\n"
        "send({'type': 'text', 'value': piece[1:], 'more': True})\n"
        "send({'type': 'text', 'value': 'e'})\n"
        "send({'type': 'text', 'value': 'next', 'more': False})\n"
        "done()\nexit_status()\n"
    )

    outcome = _run(
        monkeypatch, scenario, limits=ScriptLimits(wall_seconds=WALL, output_messages=2)
    )

    assert outcome.ok, outcome
    assert outcome.output == (_PIECE + _PIECE[1:] + "e", "next")


@pytest.mark.parametrize("piece", ["", "ab", "p" * (prelude.TEXT_PIECE_CHARS // 2 - 1)])
def test_a_short_text_piece_is_a_violation(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], piece: str
) -> None:
    # Review finding: pieces are held until the last one, so a guest that
    # sent many short ones could grow the host without counting output.
    scenario = (
        "start()\n"
        "while True:\n"
        f"    send({{'type': 'text', 'value': {piece!r}, 'more': True}})\n"
    )

    _sandbox_error(_run(monkeypatch, scenario), "a text piece was shorter than a piece")


@pytest.mark.parametrize(
    "follow",
    [
        "done()\n",
        "send({'type': 'image', 'data': 'x', 'mimeType': 'image/png'})\n",
        "send({'type': 'call', 'id': 1, 'name': 'read', 'args': {}})\n",
    ],
)
def test_text_in_pieces_must_be_continued(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int], follow: str
) -> None:
    scenario = (
        f"start()\nsend({{'type': 'text', 'value': {_PIECE!r}, 'more': True}})\n"
        + follow
        + "hang()\n"
    )

    outcome = _run(monkeypatch, scenario)

    _sandbox_error(outcome, "a text message in pieces was not continued")


def test_text_in_pieces_over_the_cap_leaves_nothing_of_itself(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    # Pi checks a call's output whole: the pieces of an item that passes the
    # cap are not kept, the items before it are.
    scenario = (
        "start()\n"
        "send({'type': 'text', 'value': 'ok'})\n"
        f"send({{'type': 'text', 'value': {_PIECE!r}, 'more': True}})\n"
        "send({'type': 'text', 'value': 'def'})\n"
        "hang()\n"
    )
    limit = 2 + len(_PIECE) + 2

    outcome = _run(
        monkeypatch,
        scenario,
        limits=ScriptLimits(wall_seconds=WALL, output_chars=limit),
    )

    assert outcome.error is not None and outcome.error.kind is ErrorKind.SCRIPT
    assert f"exceeded the limit of {limit} characters" in outcome.error.message
    assert outcome.output == ("ok",)


def test_a_text_message_with_a_bad_continuation_flag_is_a_violation(
    monkeypatch: pytest.MonkeyPatch, spawned: list[int]
) -> None:
    scenario = (
        f"start()\nsend({{'type': 'text', 'value': {_PIECE!r}, 'more': 1}})\nhang()\n"
    )

    _sandbox_error(_run(monkeypatch, scenario), "a text message had no string value")
