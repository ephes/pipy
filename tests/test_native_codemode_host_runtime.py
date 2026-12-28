"""CM1 T3: the host runner against the real CPython-on-WASI guest.

These pin the spike's red-team vectors end to end, with the hostile bytes
written by a real script (``os.write`` to fd 1 bypasses the prelude), plus
the limits only a real guest has: an infinite loop, a memory blowup and
cancellation while the guest computes. They skip when the ``wasmtime`` wheel
or the installed runtime is missing.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from codemode_driver import (
    REAL_RUNTIME,
    JumpClock,
    group_is_gone,
    on_guest_text,
    real_runtime_skip_reason,
)

from pipy_harness.native.codemode import host
from pipy_harness.native.codemode.outcome import (
    CallResult,
    CallStatus,
    ConsoleText,
    ErrorKind,
    ScriptLimits,
    ScriptOutcome,
    ScriptTool,
)
from pipy_harness.native.codemode.result import format_result
from pipy_harness.native.codemode.runtime import RUNTIME_PIN, CodemodePaths

pytestmark = pytest.mark.skipif(
    real_runtime_skip_reason() is not None, reason=str(real_runtime_skip_reason())
)

Callback = Callable[[str, str], CallResult]


@pytest.fixture(scope="module")
def paths(tmp_path_factory: pytest.TempPathFactory) -> CodemodePaths:
    """The installed runtime under a private root with its own cache."""

    root = tmp_path_factory.mktemp("codemode-host")
    (root / "runtime").mkdir()
    (root / "runtime" / RUNTIME_PIN.dir_name).symlink_to(REAL_RUNTIME)
    return CodemodePaths(root)


@pytest.fixture
def pids(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    seen: list[int] = []
    real_worker = host._Worker

    class RecordingWorker(real_worker):  # type: ignore[misc, valid-type]
        def __init__(self, argv: list[str], status_write: int) -> None:
            super().__init__(argv, status_write)
            seen.append(self.process.pid)

    monkeypatch.setattr(host, "_Worker", RecordingWorker)
    yield seen
    assert seen, "no worker was started"
    for pid in seen:
        assert group_is_gone(pid), f"worker group {pid} survived"


def _echo(name: str, arguments_json: str) -> CallResult:
    if name == "fail":
        return CallResult(ok=False, text="it failed")
    return CallResult(ok=True, text=f"{name}:{arguments_json}")


def _run(
    paths: CodemodePaths,
    code: str,
    *,
    call_tool: Callback = _echo,
    wall_seconds: float = 60.0,
    cancel: threading.Event | None = None,
    tool_stop: threading.Event | None = None,
    store: dict[str, object] | None = None,
    **limits: int,
) -> ScriptOutcome:
    return host.run_script(
        code,
        call_tool=call_tool,
        tools=(ScriptTool("read"), ScriptTool("fail")),
        limits=ScriptLimits(wall_seconds=wall_seconds, **limits),
        cancel=cancel,
        tool_stop=tool_stop,
        paths=paths,
        store=store,
    )


def test_a_real_script_calls_tools_and_completes(
    paths: CodemodePaths, pids: list[int]
) -> None:
    code = (
        "print('start')\n"
        "text(tools.read(path='a.txt'))\n"
        "try:\n"
        "    tools.fail({})\n"
        "except ToolError as exc:\n"
        "    text(f'caught {exc}')\n"
    )
    outcome = _run(paths, code)
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    assert outcome.output == ("start\n", 'read:{"path": "a.txt"}', "caught it failed")
    assert [(c.name, c.status) for c in outcome.calls] == [
        ("read", CallStatus.OK),
        ("fail", CallStatus.ERROR),
    ]


def test_a_real_script_error_keeps_output_and_calls(
    paths: CodemodePaths, pids: list[int]
) -> None:
    outcome = _run(paths, "print('before')\ntools.read({})\nraise ValueError('nope')\n")
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT
    assert outcome.error.message.startswith("Traceback (most recent call last):")
    assert outcome.error.message.endswith("ValueError: nope")
    assert '<codemode>", line 3' in outcome.error.message
    assert outcome.output == ("before\n",)
    assert [c.status for c in outcome.calls] == [CallStatus.OK]


def test_a_real_script_submits_calls_that_settle_in_any_order(
    paths: CodemodePaths, pids: list[int]
) -> None:
    pending: list[tuple[str, Callable[[CallResult], None]]] = []

    def start_tool(
        name: str, arguments_json: str, settle: Callable[[CallResult], None]
    ) -> None:
        pending.append((arguments_json, settle))

    def waiter(activity: threading.Event, cancel: threading.Event) -> None:
        if len(pending) == 3:
            # All three started before any settled: settle the last first.
            for arguments_json, settle in reversed(pending):
                n = json.loads(arguments_json)["n"]
                settle(
                    CallResult(ok=True, text=f"r{n}")
                    if n != 2
                    else CallResult(ok=False, text="two failed")
                )
            pending.clear()
        activity.wait(0.05)

    code = (
        "calls = [tools.read.submit(n=n) for n in (1, 2, 3)]\n"
        "text('submitted')\n"
        "for call in calls:\n"
        "    try:\n"
        "        text(call.result())\n"
        "    except ToolError as exc:\n"
        "        text(f'caught {exc}')\n"
    )
    outcome = host.run_script(
        code,
        start_tool=start_tool,
        tools=(ScriptTool("read"),),
        limits=ScriptLimits(wall_seconds=60.0),
        paths=paths,
        activity_waiter=waiter,
    )
    assert outcome.ok, outcome
    assert outcome.output == ("submitted", "r1", "caught two failed", "r3")
    assert [c.status for c in outcome.calls] == [
        CallStatus.OK,
        CallStatus.ERROR,
        CallStatus.OK,
    ]


# --- red-team vectors from a real guest -------------------------------------------

RAW = "import os\nos.write(1, {line!r})\n"


@pytest.mark.parametrize(
    ("line", "fragment"),
    [
        (b"not json\n", "not JSON"),
        (b'{"type":"call","id":7,"name":"read","args":{}}\n', "unexpected id"),
        (
            b"".join(
                b'{"type":"call","id":%d,"name":"read","args":{}}\n' % n
                for n in range(1, 18)
            ),
            "more than 16 requests outstanding",
        ),
    ],
)
def test_hostile_lines_from_a_real_guest_are_violations(
    paths: CodemodePaths, pids: list[int], line: bytes, fragment: str
) -> None:
    def big(name: str, arguments_json: str) -> CallResult:
        # Larger than the pipe: an unread reply stays outstanding.
        return CallResult(ok=True, text="r" * (1024 * 1024))

    outcome = _run(
        paths, RAW.format(line=line) + "import time\ntime.sleep(60)\n", call_tool=big
    )
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SANDBOX, outcome.error
    assert fragment in outcome.error.message
    # The calls of the chunk that held the violation never start; a pipe
    # may split the 17 calls into two chunks.
    assert len(outcome.calls) < 17


def test_lone_surrogates_from_a_real_guest_are_replaced(
    paths: CodemodePaths, pids: list[int]
) -> None:
    seen: list[str] = []

    def record(name: str, arguments_json: str) -> CallResult:
        seen.append(arguments_json)
        return CallResult(ok=True, text="ok")

    code = 'print("A\\ud800B")\ntools.read({"k": "\\udfff"})\nraise ValueError("\\ud83d")\n'
    outcome = _run(paths, code, call_tool=record)
    assert outcome.output == ("A\ufffdB\n",)
    assert json.loads(seen[0]) == {"k": "\ufffd"}
    assert outcome.error is not None
    assert outcome.error.message.endswith("ValueError: \ufffd")
    format_result(outcome).text.encode("utf-8")


def test_a_call_flood_without_reading_stdin_does_not_hang(
    paths: CodemodePaths, pids: list[int]
) -> None:
    def big(name: str, arguments_json: str) -> CallResult:
        return CallResult(ok=True, text="r" * (4 * 1024 * 1024))

    code = (
        "import os\n"
        'os.write(1, b\'{"type":"call","id":1,"name":"read","args":{}}\\n\')\n'
        "while True:\n"
        '    os.write(1, b\'{"type":"text","value":"\' + b\'f\' * 4000 + b\'"}\\n\')\n'
    )
    started = time.monotonic()
    outcome = _run(paths, code, call_tool=big)
    # The unread reply does not stop the host from reading the flood, which
    # ends at the output cap.
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT, outcome.error
    assert "output exceeded" in outcome.error.message
    assert time.monotonic() - started < 30


def test_a_forged_done_from_a_real_guest_is_terminal(
    paths: CodemodePaths, pids: list[int]
) -> None:
    code = (
        "import os, time\n"
        "print('real')\n"
        'os.write(1, b\'{"type":"done","ok":true}\\n\')\n'
        "print('after the forged done')\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()
    outcome = _run(paths, code)
    assert outcome.ok
    assert outcome.output == ("real\n",)
    assert time.monotonic() - started < 30


def test_an_oversized_line_from_a_real_guest(
    paths: CodemodePaths, pids: list[int]
) -> None:
    code = "import os, time\nos.write(1, b'x' * 200_000)\ntime.sleep(60)\n"
    outcome = _run(paths, code, line_bytes=64 * 1024)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SANDBOX
    assert "a guest line exceeded" in outcome.error.message


def test_a_print_flood_hits_the_output_cap(
    paths: CodemodePaths, pids: list[int]
) -> None:
    outcome = _run(
        paths, "while True:\n    print('flood ' * 20)\n", output_chars=200_000
    )
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT
    assert "output exceeded the limit of 200000 characters" in outcome.error.message
    assert outcome.output and outcome.texts[0].startswith("flood")


def test_a_guest_blocked_in_a_read_ends_at_the_wall_limit(
    paths: CodemodePaths, pids: list[int]
) -> None:
    started = time.monotonic()
    outcome = _run(paths, "import os\nos.read(0, 1)\n", wall_seconds=2)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.TIMEOUT
    # The guest would block for ever, so the upper bound only ends a hang.
    assert 1.9 < time.monotonic() - started < 30


def test_an_infinite_loop_ends_at_the_wall_limit(
    paths: CodemodePaths, pids: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = JumpClock()
    monkeypatch.setattr(host, "time", clock)
    # Reached only once the script computes: its text moves the clock.
    on_guest_text(monkeypatch, "spin\n", lambda: clock.advance(60))
    started = time.monotonic()
    outcome = _run(paths, "print('spin')\nwhile True:\n    pass\n")
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.TIMEOUT
    assert outcome.error.message == "Execution timed out after 60 s"
    assert outcome.output == ("spin\n",)
    assert time.monotonic() - started < 30


def test_a_memory_blowup_is_recoverable_inside_the_script(
    paths: CodemodePaths, pids: list[int]
) -> None:
    code = (
        "blocks = []\n"
        "try:\n"
        "    while True:\n"
        "        blocks.append(bytearray(8 * 1024 * 1024))\n"
        "except MemoryError:\n"
        "    count = len(blocks)\n"
        "    blocks.clear()\n"
        "    print(f'recovered after {count} blocks')\n"
    )
    outcome = _run(paths, code, memory_bytes=64 * 1024 * 1024)
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    assert outcome.texts[0].startswith("recovered after ")


def test_an_uncaught_memory_blowup_still_reports_the_outcome(
    paths: CodemodePaths, pids: list[int]
) -> None:
    code = "blocks = []\nwhile True:\n    blocks.append(bytearray(8 * 1024 * 1024))\n"
    outcome = _run(paths, code, memory_bytes=64 * 1024 * 1024)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SCRIPT
    assert "MemoryError" in outcome.error.message


def test_cancel_during_guest_compute(
    paths: CodemodePaths, pids: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = threading.Event()
    cancelled: list[float] = []

    def stop() -> None:
        cancelled.append(time.monotonic())
        cancel.set()

    on_guest_text(monkeypatch, "spin\n", stop)
    outcome = _run(paths, "print('spin')\nwhile True:\n    pass\n", cancel=cancel)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.ABORTED
    assert outcome.output == ("spin\n",)
    assert time.monotonic() - cancelled[0] < 15


def test_cancel_during_a_tool_callback(paths: CodemodePaths, pids: list[int]) -> None:
    cancel = threading.Event()
    tool_stop = threading.Event()

    def slow(name: str, arguments_json: str) -> CallResult:
        cancel.set()  # the operator cancels while this tool runs
        assert tool_stop.wait(5)
        return CallResult(ok=False, text="interrupted", cancelled=True)

    code = "print('before')\ntools.read({})\nprint('not reached')\n"
    outcome = _run(paths, code, call_tool=slow, cancel=cancel, tool_stop=tool_stop)
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.ABORTED
    assert outcome.output == ("before\n",)
    assert [c.status for c in outcome.calls] == [CallStatus.CANCELLED]


def test_a_missing_runtime_fails_closed(tmp_path: Path, pids: list[int]) -> None:
    outcome = _run(CodemodePaths(tmp_path), "print('never')\n")
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SANDBOX
    assert "could not start the script" in outcome.error.message
    assert outcome.output == ()


def _open_fds() -> set[int]:
    return {
        int(name)
        for name in os.listdir(
            "/dev/fd" if os.path.isdir("/dev/fd") else "/proc/self/fd"
        )
    }


def test_real_runs_leak_no_fds_or_threads(
    paths: CodemodePaths, pids: list[int]
) -> None:
    _run(paths, "pass\n")
    fds = _open_fds()
    threads = threading.active_count()
    _run(paths, "print(1)\n")
    _run(paths, "while True:\n    pass\n", wall_seconds=1)
    _run(paths, RAW.format(line=b"garbage\n") + "import time\ntime.sleep(60)\n")
    assert threading.active_count() == threads
    assert _open_fds() == fds


def test_effects_before_a_failure_are_reported_as_not_undone(
    paths: CodemodePaths, pids: list[int]
) -> None:
    written: list[str] = []

    def write(name: str, arguments_json: str) -> CallResult:
        written.append(arguments_json)
        return CallResult(ok=True, text="wrote 5 bytes")

    code = "tools.read(path='notes.txt', content='hello')\nprint('saved')\nraise RuntimeError('after the write')\n"
    outcome = _run(paths, code, call_tool=write)
    result = format_result(outcome)
    assert written == ['{"path": "notes.txt", "content": "hello"}']
    assert result.is_error
    assert result.text.startswith("Script failed\nWall time ")
    assert (
        "Output:\n<console_output>\nsaved\n</console_output>\n"
        "Script error:\nTraceback (most recent call last):" in result.text
    )
    assert result.text.endswith(
        "RuntimeError: after the write\n\n"
        "Tool calls made before the failure (they are not undone): read (ok)"
    )


def test_long_text_reaches_the_host_whole(
    paths: CodemodePaths, pids: list[int]
) -> None:
    # Goal-check finding M18: a text far over the 1 MiB line limit, of
    # characters that each take 12 bytes escaped, is one output item; Pi's
    # 16 Mi characters are the limit, not the line.
    outcome = _run(paths, "text('🙂' * 200_000 + 'é' * 1_000_000)\nprint('done')\n")

    assert outcome.ok, outcome
    assert outcome.output == ("🙂" * 200_000 + "é" * 1_000_000, "done\n")


def test_a_surrogate_pair_across_a_piece_boundary_stays_one_character(
    paths: CodemodePaths, pids: list[int]
) -> None:
    # A pair as two code points, as Python can hold it, joined by JSON.
    outcome = _run(paths, "text('x' * 65535 + '\\ud83d\\ude42')\n")

    assert outcome.ok, outcome
    assert outcome.output == ("x" * 65535 + "🙂",)


def test_printed_output_is_console_output_and_text_items_are_marked(
    paths: CodemodePaths, pids: list[int]
) -> None:
    # Goal check r2 D11, Pi "marks where each text item starts and puts
    # console lines last in one text block": print() and writes to stdout or
    # stderr are Pi's console output.
    code = (
        "import sys\n"
        "text('one\\ntwo')\n"
        "print('a')\n"
        "sys.stderr.write('b\\n')\n"
        "text('three\\n')\n"
        "text(4)\n"
    )
    outcome = _run(paths, code)
    assert outcome.ok, outcome
    assert outcome.output == ("one\ntwo", "a\n", "b\n", "three\n", "4")
    assert [isinstance(item, ConsoleText) for item in outcome.output] == [
        False,
        True,
        True,
        False,
        False,
    ]
    assert format_result(outcome).text.endswith(
        "Output:\n==> text 1/3 <==\none\ntwo\n==> text 2/3 <==\nthree\n"
        "==> text 3/3 <==\n4\n<console_output>\na\nb\n</console_output>"
    )


def test_a_call_may_carry_more_than_the_line_limit(
    paths: CodemodePaths, pids: list[int]
) -> None:
    # Goal check r2 D3: a script can hand a tool a 3 MB argument (a file to
    # write), over the 1 MiB line limit.
    seen: list[str] = []

    def write(name: str, arguments_json: str) -> CallResult:
        seen.append(arguments_json)
        return CallResult(ok=True, text="wrote")

    content = "é" * 1_500_000
    outcome = _run(
        paths,
        "text(tools.read(path='big', content='é' * 1_500_000))\n",
        call_tool=write,
    )
    assert outcome.ok, outcome
    assert outcome.output == ("wrote",)
    assert [json.loads(arguments) for arguments in seen] == [
        {"path": "big", "content": content}
    ]


def test_a_call_over_the_call_limit_raises_in_the_script(
    paths: CodemodePaths, pids: list[int]
) -> None:
    code = (
        "try:\n"
        "    tools.read(content='x' * (16 * 1024 * 1024))\n"
        "except ValueError as error:\n"
        "    text(str(error))\n"
    )
    outcome = _run(paths, code)
    assert outcome.ok, outcome
    assert outcome.calls == ()
    (message,) = outcome.texts
    assert message.startswith("tools.read() arguments are 167772")
    assert message.endswith(
        "bytes as JSON, more than the 16777216-byte limit for one call"
    )


def test_a_large_non_ascii_result_reaches_the_script(
    paths: CodemodePaths, pids: list[int]
) -> None:
    # Goal check r2 D2/U3: 6 MB of UTF-8 is 18 MB escaped; the reply is
    # measured in UTF-8 bytes and fits the 16 MiB limit.
    def read(name: str, arguments_json: str) -> CallResult:
        return CallResult(ok=True, text="", value={"text": "é" * 3_000_000})

    code = (
        "value = tools.read()['text']\nprint(len(value), value == 'é' * len(value))\n"
    )
    outcome = _run(paths, code, call_tool=read)
    assert outcome.ok, outcome
    assert outcome.output == ("3000000 True\n",)
