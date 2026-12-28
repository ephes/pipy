"""DE35a: the deterministic run of the Python sandbox (Pi ``start()``).

Ports Pi pi-codemode ``test/deterministic.test.ts`` to the CPython-on-WASI
guest and adds pipy's determinism probes and a SIGKILLed host's replay. The
runtime tests skip when the ``wasmtime`` wheel or the installed runtime is
missing; the clock and randomness tests of the worker module do not.
"""

from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from codemode_driver import REAL_RUNTIME, group_is_gone, real_runtime_skip_reason

from pipy_harness.native.codemode import deterministic, host, worker
from pipy_harness.native.codemode.deterministic import (
    During,
    HostCall,
    Outcome,
    ScriptRun,
    start_script,
)
from pipy_harness.native.codemode.outcome import (
    CallResult,
    CallStatus,
    ErrorKind,
    ScriptError,
    ScriptLimits,
    ScriptOutcome,
    ScriptTool,
)
from pipy_harness.native.codemode.runtime import RUNTIME_PIN, CodemodePaths

# 2026-01-15T10:00:00Z, Pi's STARTED_AT.
STARTED_AT = 1_768_471_200_000
SEED = 1
WAIT = 60.0
TESTS_DIR = Path(__file__).parent
SRC_DIR = TESTS_DIR.parent / "src"

needs_runtime = pytest.mark.skipif(
    real_runtime_skip_reason() is not None, reason=str(real_runtime_skip_reason())
)

Answer = Callable[[HostCall], Outcome]


def _echo(call: HostCall) -> Outcome:
    if call.args.get("v") == "fail":
        return Outcome.error("no")
    if call.target == "global":
        return Outcome.of(["found"])
    return Outcome.of(call.args.get("v"))


@pytest.fixture(scope="module")
def paths(tmp_path_factory: pytest.TempPathFactory) -> CodemodePaths:
    root = tmp_path_factory.mktemp("codemode-deterministic")
    (root / "runtime").mkdir()
    (root / "runtime" / RUNTIME_PIN.dir_name).symlink_to(REAL_RUNTIME)
    return CodemodePaths(root)


@pytest.fixture
def pids(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[int]]:
    seen: list[int] = []
    real_worker = host._Worker

    class RecordingWorker(real_worker):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            seen.append(self.process.pid)

    monkeypatch.setattr(host, "_Worker", RecordingWorker)
    yield seen
    for pid in seen:
        assert group_is_gone(pid), f"worker group {pid} survived"


@dataclass
class Recorded:
    run: ScriptRun
    calls: list[HostCall] = field(default_factory=list)
    idles: list[tuple[int, int]] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    fingerprints: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def outcome(self) -> ScriptOutcome:
        return self.run.outcome.result(timeout=WAIT)

    def wait_for(self, condition: Callable[[Recorded], bool]) -> None:
        deadline = time.monotonic() + WAIT
        while not condition(self):
            assert time.monotonic() < deadline, "timed out waiting"
            time.sleep(0.005)


def _start(
    paths: CodemodePaths,
    code: str,
    *,
    answer: Answer | None = _echo,
    started_at: float = STARTED_AT,
    seed: int = SEED,
    tools: tuple[str, ...] = ("echo", "wait"),
    memory_bytes: int | None = None,
    store: dict[str, Any] | None = None,
) -> Recorded:
    """Start a run; with ``answer``, each call is answered at once, in the
    order the calls arrive, at ``started_at + 1000 * seq``."""

    holder: list[Recorded] = []
    seq = [0]

    def on_started(fingerprint: str) -> None:
        holder[0].fingerprints.append(fingerprint)
        holder[0].events.append("started")

    def on_call(call: HostCall) -> None:
        recorded = holder[0]
        with recorded.lock:
            recorded.calls.append(call)
            recorded.events.append(f"call {call.id}")
        if answer is not None:
            seq[0] += 1
            recorded.run.deliver(
                seq[0], started_at + 1000 * seq[0], call.id, answer(call)
            )

    def on_idle(at: int, issued: int) -> None:
        with holder[0].lock:
            holder[0].idles.append((at, issued))
            holder[0].events.append(f"idle {at}")

    limits = (
        ScriptLimits()
        if memory_bytes is None
        else ScriptLimits(memory_bytes=memory_bytes)
    )
    gate = threading.Event()

    def gated_started(fingerprint: str) -> None:
        gate.wait(WAIT)
        on_started(fingerprint)

    run = start_script(
        code,
        started_at=started_at,
        seed=seed,
        tools=tuple(ScriptTool(name) for name in tools),
        store=store,
        limits=limits,
        on_started=gated_started,
        on_call=on_call,
        on_idle=on_idle,
        paths=paths,
    )
    holder.append(Recorded(run))
    gate.set()
    return holder[0]


def _texts(outcome: ScriptOutcome) -> list[str]:
    return [str(item) for item in outcome.output]


# --- the worker's clock and randomness (no runtime) ---------------------------


def test_random_stream_is_sha256_blocks_over_the_seed() -> None:
    import hashlib

    stream = worker.RandomStream(7)
    first = stream.take(40)
    block0 = hashlib.sha256(
        b"pipy-codemode-random\0"
        + (7).to_bytes(4, "little")
        + (0).to_bytes(8, "little")
    ).digest()
    block1 = hashlib.sha256(
        b"pipy-codemode-random\0"
        + (7).to_bytes(4, "little")
        + (1).to_bytes(8, "little")
    ).digest()
    assert first == (block0 + block1)[:40]
    # Consumed in order across calls.
    assert (
        stream.take(24)
        == (
            block1
            + hashlib.sha256(
                b"pipy-codemode-random\0"
                + (7).to_bytes(4, "little")
                + (2).to_bytes(8, "little")
            ).digest()
        )[8:32]
    )
    assert worker.RandomStream(8).take(40) != first


def test_random_stream_takes_time_linear_in_the_length() -> None:
    stream = worker.RandomStream(3)
    started = time.process_time()
    data = stream.take(16 * 1024 * 1024)
    # Quadratic buffering took about a minute for 16 MiB. Processor time: what
    # else the machine does counts little.
    assert time.process_time() - started < 15
    assert len(data) == 16 * 1024 * 1024
    assert data[:32] == worker.RandomStream(3).take(32)
    # Generated in bounded pieces that join to the same stream.
    pieces = list(worker.RandomStream(3).chunks(3 * worker.RANDOM_CHUNK + 5))
    assert max(map(len, pieces)) == worker.RANDOM_CHUNK
    assert b"".join(pieces) == data[: 3 * worker.RANDOM_CHUNK + 5]
    split = worker.RandomStream(3)
    assert split.take(7) + split.take(100_000) == data[:100_007]


def test_guest_ranges_are_checked_unsigned_before_anything_is_generated() -> None:
    assert worker.in_memory(1024, 1016, 8)
    assert not worker.in_memory(1024, 1017, 8)
    # A signed i32 read as unsigned: an address in the upper 2 GiB.
    upper = -8 & worker.U32
    assert worker.in_memory(4 * 1024**3, upper, 8)
    assert not worker.in_memory(256 * 1024**2, upper, 8)
    assert not worker.in_memory(256 * 1024**2, 0, worker.U32)


def test_virtual_clock_reads_started_at_then_the_latest_value_never_backwards() -> None:
    read, write = os.pipe()
    try:
        clock = worker.VirtualClock(STARTED_AT, read)
        assert clock.nanoseconds(0) == STARTED_AT * 1_000_000
        assert clock.nanoseconds(1) == 0
        os.write(write, f"{STARTED_AT + 1500}\n{STARTED_AT + 1000}\n".encode())
        assert clock.nanoseconds(0) == (STARTED_AT + 1500) * 1_000_000
        assert clock.nanoseconds(1) == 1500 * 1_000_000
        assert clock.nanoseconds(2) == 1500 * 1_000_000
        os.write(write, f"{STARTED_AT + 2000.4}".encode())
        # A partial line waits for its newline.
        assert clock.nanoseconds(0) == (STARTED_AT + 1500) * 1_000_000
        os.write(write, b"\n")
        assert clock.nanoseconds(0) == (STARTED_AT + 2000) * 1_000_000
        # Halves round up, as JavaScript's Math.round (Python's round
        # rounds 2002.5 half to even, to 2002).
        os.write(write, f"{STARTED_AT + 2002.5}\n".encode())
        assert clock.nanoseconds(0) == (STARTED_AT + 2003) * 1_000_000
    finally:
        os.close(read)
        os.close(write)


def test_start_script_validates_its_start() -> None:
    def start(**overrides: Any) -> ScriptRun:
        options: dict[str, Any] = {
            "started_at": STARTED_AT,
            "seed": 1,
            "on_call": lambda call: None,
        }
        options.update(overrides)
        return start_script("", **options)

    with pytest.raises(ValueError, match="started_at"):
        start(started_at=math.nan)
    with pytest.raises(ValueError, match="started_at"):
        start(started_at=-1)
    with pytest.raises(ValueError, match="seed"):
        start(seed=2**32)
    with pytest.raises(ValueError, match="seed"):
        start(seed=-1)
    with pytest.raises(ValueError, match="script names must be unique"):
        start(tools=(ScriptTool("a-b"), ScriptTool("a_b")))


def test_the_prelude_reports_idle_and_reads_the_next_result_with_gc_off() -> None:
    """Once the host has ``idle(k)`` the clock may read result k+1's time:
    no finalizer may run between the idle line and the reply (decision 4)."""

    import gc

    from pipy_harness.native.codemode import prelude

    to_guest_read, to_guest_write = os.pipe()
    from_guest_read, from_guest_write = os.pipe()
    seen: list[tuple[str, bool]] = []
    try:
        wire = prelude.Wire(to_guest_read, from_guest_write, deterministic=True)
        real_send = wire.send
        real_receive = wire.receive

        def send(message: dict[str, Any]) -> None:
            seen.append((str(message.get("type")), gc.isenabled()))
            real_send(message)

        def receive() -> dict[str, Any]:
            seen.append(("receive", gc.isenabled()))
            return real_receive()

        wire.send = send  # type: ignore[method-assign]
        wire.receive = receive  # type: ignore[method-assign]
        body = json.dumps(
            {"type": "result", "id": 1, "seq": 1, "ok": True, "value": 7}
        ).encode()
        os.write(to_guest_write, b"%d\n" % len(body) + body)
        assert gc.isenabled()
        assert wire.call("echo", {}) == 7
        assert gc.isenabled()
        assert seen == [("idle", False), ("receive", False)]
        lines = os.read(from_guest_read, 4096).decode().splitlines()
        assert json.loads(lines[1]) == {"type": "idle", "seq": 0, "issued": 1}
        # A script that turned the collector off keeps it off.
        gc.disable()
        try:
            os.write(
                to_guest_write,
                b"%d\n"
                % len(
                    body.replace(b'"seq": 1', b'"seq": 2').replace(
                        b'"id": 1', b'"id": 2'
                    )
                )
                + body.replace(b'"seq": 1', b'"seq": 2').replace(
                    b'"id": 1', b'"id": 2'
                ),
            )
            assert wire.call("echo", {}) == 7
            assert not gc.isenabled()
        finally:
            gc.enable()
    finally:
        for fd in (to_guest_read, to_guest_write, from_guest_read, from_guest_write):
            os.close(fd)


def test_importing_the_module_imports_no_wasmtime() -> None:
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import pipy_harness.native.codemode.deterministic; "
            "print('wasmtime' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        timeout=WAIT,
        check=True,
    )
    assert probe.stdout.strip() == "False"


# --- Pi deterministic.test.ts --------------------------------------------------

SAME_START = """
import json, random, time, datetime
values = [time.time() * 1000, time.monotonic() * 1000, random.random(), random.random(),
          datetime.datetime.now(datetime.timezone.utc).isoformat()]
first = tools.echo(v=values)
text(json.dumps([time.time() * 1000, time.monotonic() * 1000, random.random()]))
tools.echo(v=first + [random.random()])
"""


@needs_runtime
def test_same_start_seed_and_results_make_the_same_calls_and_output(
    paths: CodemodePaths, pids: list[int]
) -> None:
    one = _start(paths, SAME_START)
    two = _start(paths, SAME_START)
    a, b = one.outcome(), two.outcome()
    assert a.ok, (a.error, a.diagnostics)
    assert a.output == b.output
    assert one.calls == two.calls
    assert one.idles == two.idles
    now, elapsed, random_value, _, iso = one.calls[0].args["v"]
    assert [now, elapsed] == [STARTED_AT, 0]
    assert iso == "2026-01-15T10:00:00+00:00"
    printed = json.loads(_texts(a)[0])
    assert printed[:2] == [STARTED_AT + 1000, 1000]
    # Pinned: a change here changes what replayed scripts see, so it must
    # change the fingerprint too.
    assert random_value == PINNED_FIRST_RANDOM

    later = _start(paths, SAME_START, started_at=STARTED_AT + 5000)
    reseeded = _start(paths, SAME_START, seed=2)
    later.outcome()
    reseeded.outcome()
    assert later.calls[0].args["v"][2] == random_value
    assert reseeded.calls[0].args["v"][2] != random_value
    zero = _start(
        paths, "import random\ntext(repr([random.random(), random.random()]))", seed=0
    )
    zero_values = json.loads(_texts(zero.outcome())[0])
    assert random_value not in zero_values
    assert zero_values == PINNED_SEED_ZERO


PINNED_FIRST_RANDOM = 0.9969009425605475
PINNED_SEED_ZERO = [0.8824621153382276, 0.14123031833737765]


@needs_runtime
def test_runs_in_utc_whatever_the_hosts_time_zone(
    paths: CodemodePaths, pids: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    recorded = _start(
        paths,
        "import time, datetime\n"
        "text(repr([time.localtime(0).tm_hour, time.timezone, "
        "datetime.datetime.fromtimestamp(0).hour]))",
    )
    outcome = recorded.outcome()
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    assert _texts(outcome) == ["[0, 0, 0]"]


SEQ_ORDER = """
import json, time
a = tools.wait.submit(v="a")
b = tools.wait.submit(v="b")
a.result()
t_a = time.time() * 1000
b.result()
text(json.dumps([t_a, time.time() * 1000]))
"""


@needs_runtime
def test_applies_results_in_seq_order_whatever_order_they_are_delivered_in(
    paths: CodemodePaths, pids: list[int]
) -> None:
    recorded = _start(paths, SEQ_ORDER, answer=None)
    recorded.wait_for(lambda r: len(r.calls) == 2 and len(r.idles) == 1)
    a, b = recorded.calls
    # b is result 1 and a result 2, but a arrives first.
    recorded.run.deliver(2, STARTED_AT + 2000, a.id, Outcome.of(None))
    recorded.run.deliver(1, STARTED_AT + 1000, b.id, Outcome.of(None))
    outcome = recorded.outcome()
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    # a's result is processed second: the clock reads its time.
    assert json.loads(_texts(outcome)[0]) == [STARTED_AT + 2000, STARTED_AT + 2000]
    # No idle after the last result: the script finished while processing it.
    assert recorded.idles == [(0, 2), (1, 2)]


@needs_runtime
def test_reports_the_fingerprint_before_any_call_and_the_calls_issued_after_each_result(
    paths: CodemodePaths, pids: list[int]
) -> None:
    code = "tools.echo(v=1)\nx = tools.echo.submit(v=2)\ny = tools.echo.submit(v=3)\nx.result()\ny.result()\n"
    recorded = _start(paths, code, memory_bytes=64 * 1024 * 1024)
    outcome = recorded.outcome()
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    assert recorded.events[:3] == ["started", "call 1", "idle 0"]
    assert recorded.idles == [(0, 1), (1, 3), (2, 3)]
    assert [(c.id, c.target, c.name, c.args) for c in recorded.calls] == [
        (1, "tool", "echo", {"v": 1}),
        (2, "tool", "echo", {"v": 2}),
        (3, "tool", "echo", {"v": 3}),
    ]
    [fingerprint] = recorded.fingerprints
    assert __import__("re").fullmatch(
        r"cpython-wasi [0-9a-f]{64}, wasmtime \S+, prelude [0-9a-f]{16}, "
        r"deterministic \d+, memory 67108864",
        fingerprint,
    ), fingerprint
    assert RUNTIME_PIN.sha256 in fingerprint
    same = _start(paths, "pass", memory_bytes=64 * 1024 * 1024)
    other = _start(paths, "pass", memory_bytes=32 * 1024 * 1024)
    same.outcome()
    other.outcome()
    assert same.fingerprints == [fingerprint]
    assert other.fingerprints != [fingerprint]


GLOBALS = """
found = search_tools("x", limit=2)
try:
    tools.echo(v="fail")
except ToolError as error:
    text(str(error))
text(repr(found))
"""


@needs_runtime
def test_numbers_calls_to_globals_with_tools_and_answers_errors_as_exceptions(
    paths: CodemodePaths, pids: list[int]
) -> None:
    recorded = _start(paths, GLOBALS)
    outcome = recorded.outcome()
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    assert recorded.calls[0] == HostCall(
        1, "global", "search_tools", {"query": "x", "limit": 2, "namespace": None}
    )
    assert recorded.calls[1] == HostCall(2, "tool", "echo", {"v": "fail"})
    assert _texts(outcome) == ["no", "['found']"]
    # Calls to globals count as issued calls too.
    assert recorded.idles[:2] == [(0, 1), (1, 2)]
    assert [(c.name, c.status) for c in outcome.calls] == [("echo", CallStatus.ERROR)]
    failing = _start(
        paths,
        "try:\n    describe_tool('x')\nexcept ValueError as error:\n    text(str(error))\n",
        answer=lambda call: Outcome.error("nothing"),
    )
    assert _texts(failing.outcome()) == ["nothing"]


@needs_runtime
def test_keeps_the_clock_monotonic_and_rejects_a_clock_value_that_is_not_finite(
    paths: CodemodePaths, pids: list[int]
) -> None:
    recorded = _start(
        paths,
        "import time\nbefore = time.time() * 1000\ntools.wait(v=1)\n"
        "text(repr([before, time.time() * 1000, time.monotonic()]))",
        answer=None,
    )
    recorded.wait_for(lambda r: len(r.calls) == 1)
    with pytest.raises(ValueError, match="not a finite number"):
        recorded.run.deliver(1, math.nan, 1, Outcome.of(None))
    # A resumed host whose clock is behind the run's start.
    recorded.run.deliver(1, STARTED_AT - 2000, 1, Outcome.of(None))
    outcome = recorded.outcome()
    assert _texts(outcome) == [repr([float(STARTED_AT), float(STARTED_AT), 0.0])]


@needs_runtime
def test_reports_the_result_being_processed_when_the_script_ended(
    paths: CodemodePaths, pids: list[int]
) -> None:
    returned = _start(paths, "tools.echo(v=1)\ntools.echo(v=2)")
    thrown = _start(
        paths,
        "tools.echo(v=1)\nx = tools.echo.submit(v=2)\ny = tools.echo.submit(v=3)\n"
        "x.result()\ny.result()\nraise RuntimeError('x')",
    )
    first = _start(paths, "pass")
    assert returned.outcome().during == During(2, 2)
    failed = thrown.outcome()
    assert failed.error is not None and failed.error.kind is ErrorKind.SCRIPT
    assert failed.during == During(3, 3)
    assert first.outcome().during == During(0, 0)
    ordinary = host.run_script(
        "pass",
        call_tool=lambda name, args: CallResult(ok=True, text=""),
        tools=(),
        paths=paths,
    )
    assert ordinary.ok and ordinary.during is None


@needs_runtime
def test_leaves_a_call_waiting_when_its_answer_is_not_json(
    paths: CodemodePaths, pids: list[int]
) -> None:
    recorded = _start(paths, "text(tools.wait(v=1))", answer=None)
    recorded.wait_for(lambda r: len(r.calls) == 1)
    with pytest.raises(ValueError, match="JSON"):
        recorded.run.deliver(1, STARTED_AT, 1, Outcome.of({1j}))
    with pytest.raises(ValueError, match="JSON"):
        recorded.run.deliver(1, STARTED_AT, 1, Outcome.of(math.inf))
    recorded.run.deliver(1, STARTED_AT, 1, Outcome.of("fine"))
    assert _texts(recorded.outcome()) == ["fine"]


@needs_runtime
def test_rejects_a_call_that_is_not_waiting_and_a_result_number_used_twice(
    paths: CodemodePaths, pids: list[int]
) -> None:
    recorded = _start(
        paths,
        "x = tools.wait.submit(v=1)\ny = tools.wait.submit(v=2)\nx.result()\ny.result()",
        answer=None,
    )
    recorded.wait_for(lambda r: len(r.calls) == 2)
    run = recorded.run
    with pytest.raises(ValueError, match="Call 99 is not waiting"):
        run.deliver(1, STARTED_AT, 99, Outcome.of(None))
    run.deliver(1, STARTED_AT, 1, Outcome.of(None))
    with pytest.raises(ValueError, match="used once"):
        run.deliver(1, STARTED_AT, 2, Outcome.of(None))
    with pytest.raises(ValueError, match="used once"):
        run.deliver(0, STARTED_AT, 2, Outcome.of(None))
    with pytest.raises(ValueError, match="Call 1 is not waiting"):
        run.deliver(2, STARTED_AT, 1, Outcome.of(None))
    run.deliver(2, STARTED_AT, 2, Outcome.of(None))
    assert recorded.outcome().ok


@needs_runtime
def test_ends_with_an_error_the_script_cannot_catch_when_the_caller_cancels(
    paths: CodemodePaths, pids: list[int]
) -> None:
    recorded = _start(
        paths,
        "try:\n    tools.wait(v=1)\nexcept BaseException:\n    text('caught')\ntext('after')",
        answer=None,
    )
    recorded.wait_for(lambda r: len(r.calls) == 1)
    recorded.run.cancel("diverged")
    outcome = recorded.outcome()
    assert outcome.error is not None
    assert (outcome.error.kind, outcome.error.message) == (
        ErrorKind.ABORTED,
        "diverged",
    )
    assert outcome.output == ()
    recorded.run.deliver(1, STARTED_AT, 1, Outcome.of(None))  # no error: finished


@needs_runtime
def test_reports_a_worker_a_foreign_signal_ended(
    paths: CodemodePaths, pids: list[int]
) -> None:
    """DE36c (decision 10): a worker killed while the script waits, before
    it reports its exit, is reported with the signal on the outcome; the
    run's own end of a worker (cancel, here) is not."""
    recorded = _start(paths, "tools.wait(v=1)", answer=None)
    recorded.wait_for(lambda r: len(r.calls) == 1)
    pid = recorded.run.worker_pid
    assert pid is not None
    os.kill(pid, signal.SIGKILL)
    outcome = recorded.outcome()
    assert outcome.killed_by == signal.SIGKILL
    assert outcome.error == ScriptError(
        ErrorKind.SANDBOX, f"the worker ended by signal {int(signal.SIGKILL)}"
    )
    other = _start(paths, "tools.wait(v=1)", answer=None)
    other.wait_for(lambda r: len(r.calls) == 1)
    other.run.cancel("stopped")
    assert other.outcome().killed_by is None


@needs_runtime
def test_a_failed_clock_write_to_a_killed_worker_reports_the_signal(
    paths: CodemodePaths, pids: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the run's own I/O loop: the worker is killed while the
    script waits, the loop does not read the pipes' end yet, and the next
    result's clock write fails first; the outcome still reports the
    signal (review round 2)."""
    dead = threading.Event()
    seen: list[ScriptError | None] = []
    real_service = deterministic._DeterministicChannel._service
    real_ended = deterministic._DeterministicChannel._ended_from_outside

    def service(self: Any, selector: Any, key: Any) -> None:
        if dead.is_set():
            time.sleep(0.001)
            return  # the pipes' end is not read yet
        real_service(self, selector, key)

    def ended(self: Any, error: ScriptError | None) -> ScriptError | None:
        seen.append(error)
        return real_ended(self, error)

    monkeypatch.setattr(deterministic._DeterministicChannel, "_service", service)
    monkeypatch.setattr(
        deterministic._DeterministicChannel, "_ended_from_outside", ended
    )
    recorded = _start(paths, "tools.wait(v=1)", answer=None)
    recorded.wait_for(lambda r: r.idles == [(0, 1)])
    pid = recorded.run.worker_pid
    assert pid is not None
    dead.set()
    os.kill(pid, signal.SIGKILL)
    deadline = time.monotonic() + WAIT
    while deterministic._exit_of(pid) is None:
        assert time.monotonic() < deadline, "the worker never ended"
        time.sleep(0.005)
    recorded.run.deliver(1, STARTED_AT, 1, Outcome.of(None))
    outcome = recorded.outcome()
    (error,) = seen
    assert error is not None and error.message.startswith(
        "cannot write the run's clock"
    )
    assert outcome.killed_by == signal.SIGKILL
    assert outcome.error == ScriptError(
        ErrorKind.SANDBOX, f"the worker ended by signal {int(signal.SIGKILL)}"
    )


def _ended_channel(pid: int, exit_report: dict[str, Any] | None = None) -> Any:
    """What ``_ended_from_outside`` reads of a channel."""
    from types import SimpleNamespace

    return SimpleNamespace(
        _exit=exit_report,
        _worker=SimpleNamespace(process=SimpleNamespace(pid=pid)),
        killed_by=None,
    )


def _killed_process() -> subprocess.Popen[bytes]:
    process = subprocess.Popen(["sleep", "30"], start_new_session=True)
    os.kill(process.pid, signal.SIGKILL)
    return process


CLOCK_FAILED = ScriptError(
    ErrorKind.SANDBOX, "cannot write the run's clock: [Errno 32] Broken pipe"
)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes")
@pytest.mark.parametrize("waitid", ["os", "libc"])
def test_any_sandbox_error_of_a_worker_a_signal_ended_is_a_foreign_end(
    monkeypatch: pytest.MonkeyPatch, waitid: str
) -> None:
    """However the loop noticed the death first (here a failed clock
    write), a sandbox error without an exit report from a worker a signal
    ended reports the signal; the worker is not reaped by the look. The
    ``libc`` variant is macOS's path before Python 3.13."""
    if waitid == "libc":
        if sys.platform != "darwin":
            pytest.skip("libc waitid is the macOS fallback")
        monkeypatch.delattr(os, "waitid", raising=False)
    elif not hasattr(os, "waitid"):
        pytest.skip("os.waitid needs Python 3.13 on macOS")
    process = _killed_process()
    channel = _ended_channel(process.pid)
    try:
        error = deterministic._DeterministicChannel._ended_from_outside(
            channel, CLOCK_FAILED
        )
        assert error == ScriptError(
            ErrorKind.SANDBOX, f"the worker ended by signal {int(signal.SIGKILL)}"
        )
        assert channel.killed_by == signal.SIGKILL
        # Not reaped: the worker's cleanup still owns its process group.
        assert deterministic._exit_of(process.pid) is not None
    finally:
        assert process.wait(timeout=WAIT) == -signal.SIGKILL


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes")
def test_the_runs_own_ends_and_live_or_reported_workers_are_no_foreign_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(deterministic, "_EXIT_WAIT_SECONDS", 0.05)
    killed = _killed_process()
    alive = subprocess.Popen(["sleep", "30"], start_new_session=True)
    ended = deterministic._DeterministicChannel._ended_from_outside
    try:
        for error in (
            None,
            ScriptError(ErrorKind.TIMEOUT, "Execution timed out after 1 s"),
            ScriptError(ErrorKind.ABORTED, "diverged"),
        ):
            assert ended(_ended_channel(killed.pid), error) == error
        reported = _ended_channel(killed.pid, {"type": "exit", "code": 1})
        assert ended(reported, CLOCK_FAILED) == CLOCK_FAILED
        assert reported.killed_by is None
        live = _ended_channel(alive.pid)
        assert ended(live, CLOCK_FAILED) == CLOCK_FAILED
        assert live.killed_by is None
    finally:
        alive.kill()
        alive.wait(timeout=WAIT)
        killed.wait(timeout=WAIT)


@needs_runtime
def test_is_finished_once_it_has_its_outcome(
    paths: CodemodePaths, pids: list[int]
) -> None:
    recorded = _start(paths, "tools.wait(v=1)", answer=None)
    recorded.wait_for(lambda r: len(r.calls) == 1)
    assert recorded.run.finished is False
    recorded.run.deliver(1, STARTED_AT, 1, Outcome.of(None))
    recorded.outcome()
    assert recorded.run.finished is True


# --- determinism probes --------------------------------------------------------

PROBES = """
import collections, datetime, decimal, json, os, random, secrets, sys, time, uuid
clocks = [time.time(), time.time_ns(), time.monotonic(), time.perf_counter(),
          time.process_time(), datetime.datetime.now().isoformat(),
          datetime.datetime.now(datetime.timezone.utc).isoformat()]
randomness = [random.random(), os.urandom(8).hex(), str(uuid.uuid4()),
              secrets.token_hex(8), hash("x"), hash(b"y")]
objects = [object() for _ in range(32)]
by_id = {id(o): i for i, o in enumerate(objects)}
iteration = [list({"alpha", "beta", "gamma", "delta", "epsilon"}),
             [by_id[id(o)] for o in set(objects)], [id(o) % 4096 for o in objects[:4]]]
imports = sorted(sys.modules)
inputs = [ALL_TOOLS, load("k"), dir(tools)]
first = tools.echo(v=[clocks, randomness])
after = [time.time(), random.random(), [by_id[id(o)] for o in set(objects)]]
text(json.dumps({"clocks": clocks, "randomness": randomness, "iteration": iteration,
                 "imports": imports, "inputs": inputs, "after": after}))
"""


@needs_runtime
def test_probes_give_the_same_values_on_every_run(
    paths: CodemodePaths, pids: list[int]
) -> None:
    runs = [_start(paths, PROBES, store={"k": [1, "two"]}) for _ in range(2)]
    outcomes = [recorded.outcome() for recorded in runs]
    assert outcomes[0].ok, (outcomes[0].error, outcomes[0].diagnostics)
    assert outcomes[0].output == outcomes[1].output
    probe = json.loads(_texts(outcomes[0])[0])
    assert probe["clocks"][:5] == [
        STARTED_AT / 1000,
        STARTED_AT * 1_000_000,
        0.0,
        0.0,
        0.0,
    ]
    assert probe["after"][0] == (STARTED_AT + 1000) / 1000
    assert "decimal" in probe["imports"]
    assert probe["inputs"][1] == [1, "two"]


@needs_runtime
def test_probes_do_not_depend_on_how_the_pipe_splits_the_replies(
    paths: CodemodePaths, pids: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    whole = _start(paths, PROBES, store={"k": [1, "two"]}).outcome()
    monkeypatch.setattr(deterministic, "_STDIN_WRITE_CHUNK", 1)
    dribbled = _start(paths, PROBES, store={"k": [1, "two"]}).outcome()
    assert whole.ok and dribbled.ok, (dribbled.error, dribbled.diagnostics)
    assert whole.output == dribbled.output


FINALIZERS = """
import gc, hashlib, time
log = []
class Node:
    def __init__(self):
        self.other = self
    def __del__(self):
        log.append(time.time())
for i in range(40):
    for _ in range(300):
        Node()
    tools.echo(v=i)
gc.collect()
text(repr([len(log), sorted(set(log))[:3], hashlib.sha256(repr(log).encode()).hexdigest()]))
"""


@needs_runtime
def test_finalizers_read_the_same_clock_however_late_results_arrive(
    paths: CodemodePaths, pids: list[int]
) -> None:
    """Cyclic garbage collected around the waits reads the clock in its
    finalizers; delivering results at random real times changes nothing."""

    import random

    prompt = _start(paths, FINALIZERS).outcome()
    assert prompt.ok, (prompt.error, prompt.diagnostics)
    holder: list[ScriptRun] = []
    ready = threading.Event()
    seq = [0]
    jitter = random.Random(4)
    lock = threading.Lock()

    def on_call(call: HostCall) -> None:
        with lock:
            seq[0] += 1
            number = seq[0]
            delay = jitter.uniform(0, 0.004)
        threading.Timer(
            delay,
            lambda: holder[0].deliver(
                number, STARTED_AT + 1000 * number, call.id, Outcome.of(call.args["v"])
            ),
        ).start()

    holder.append(
        start_script(
            FINALIZERS,
            started_at=STARTED_AT,
            seed=SEED,
            on_call=on_call,
            on_started=lambda fingerprint: None if ready.wait(WAIT) else None,
            tools=(ScriptTool("echo"), ScriptTool("wait")),
            paths=paths,
        )
    )
    ready.set()
    late = holder[0].outcome.result(timeout=WAIT)
    assert late.ok, (late.error, late.diagnostics)
    assert late.output == prompt.output
    count = json.loads(str(prompt.output[0]).replace("'", '"'))[0]
    assert count == 40 * 300


def test_an_ordinary_run_keeps_the_real_clock_and_randomness(
    paths: CodemodePaths,
) -> None:
    if real_runtime_skip_reason() is not None:
        pytest.skip(str(real_runtime_skip_reason()))
    code = "import time, random\ntext(repr([time.time(), random.random()]))"

    def run() -> list[float]:
        outcome = host.run_script(
            code,
            call_tool=lambda name, args: CallResult(ok=True, text=""),
            tools=(),
            paths=paths,
        )
        assert outcome.ok, (outcome.error, outcome.diagnostics)
        return list(json.loads(str(outcome.output[0])))

    one, two = run(), run()
    assert abs(one[0] - time.time()) < 3600
    assert one[1] != two[1]


# --- a SIGKILLed host's run replays -------------------------------------------

REPLAY = """
x = tools.echo.submit(v=1)
y = tools.echo.submit(v=2)
x.result()
z = tools.echo(v=[y.result(), 3])
w = tools.echo(v=z + [4])
text(repr(w))
"""

CHILD = """
import json, os, signal, sys, threading
from pipy_harness.native.codemode.deterministic import Outcome, start_script
from pipy_harness.native.codemode.outcome import ScriptTool
from pipy_harness.native.codemode.runtime import CodemodePaths
log = open(sys.argv[1], "a", buffering=1)
code, started_at, root = sys.argv[2], int(sys.argv[3]), sys.argv[4]
delivered = [0]
holder = []
lock = threading.Lock()

def write(entry):
    log.write(json.dumps(entry) + "\\n")

ready = threading.Event()

def on_started(fingerprint):
    ready.wait(60)
    write({"started": fingerprint, "worker": holder[0].worker_pid})

def on_call(call):
    with lock:
        write({"call": [call.id, call.target, call.name, call.args]})
        delivered[0] += 1
        seq = delivered[0]
        at = started_at + 1000 * seq
        write({"deliver": [seq, at, call.id, call.args.get("v")]})
        holder[0].deliver(seq, at, call.id, Outcome.of(call.args.get("v")))
        if seq == 2:
            os.kill(os.getpid(), signal.SIGKILL)
            threading.Event().wait()

def on_idle(seq, issued):
    write({"idle": [seq, issued]})

holder.append(start_script(code, started_at=started_at, seed=5, on_call=on_call,
    on_idle=on_idle, on_started=on_started, tools=(ScriptTool("echo"),),
    paths=CodemodePaths(__import__("pathlib").Path(root))))
ready.set()
holder[0].outcome.result(timeout=60)
write({"finished": True})
"""


@needs_runtime
def test_a_sigkilled_hosts_run_replays_with_the_same_issue_trace(
    paths: CodemodePaths, pids: list[int], tmp_path: Path
) -> None:
    log = tmp_path / "trace.jsonl"
    env = {**os.environ, "PYTHONPATH": f"{SRC_DIR}{os.pathsep}{TESTS_DIR}"}
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(log),
            REPLAY,
            str(STARTED_AT),
            str(paths.root),
        ],
        env=env,
        timeout=WAIT,
        capture_output=True,
        text=True,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert not any("finished" in entry for entry in entries)
    worker_pid = next(entry["worker"] for entry in entries if "started" in entry)
    deadline = time.monotonic() + WAIT
    while not group_is_gone(worker_pid):
        assert time.monotonic() < deadline, "the orphaned worker survived"
        time.sleep(0.05)
    calls = [tuple(entry["call"]) for entry in entries if "call" in entry]
    idles = [tuple(entry["idle"]) for entry in entries if "idle" in entry]
    deliveries = [entry["deliver"] for entry in entries if "deliver" in entry]
    assert len(deliveries) == 2

    # Replay: the recorded results in the recorded order, then live.
    replay_calls: list[tuple[Any, ...]] = []
    replay_idles: list[tuple[int, int]] = []
    holder: list[ScriptRun] = []
    count = [0]
    lock = threading.Lock()
    pending: dict[int, HostCall] = {}

    def on_call(call: HostCall) -> None:
        with lock:
            replay_calls.append((call.id, call.target, call.name, call.args))
            pending[call.id] = call
            _deliver_ready()

    def _deliver_ready() -> None:
        while True:
            index = count[0]
            if index < len(deliveries):
                seq, at, call_id, value = deliveries[index]
                if call_id not in pending:
                    return
            else:
                if not pending:
                    return
                call_id = min(pending)
                seq, at, value = (
                    index + 1,
                    STARTED_AT + 1000 * (index + 1),
                    pending[call_id].args["v"],
                )
            del pending[call_id]
            count[0] += 1
            holder[0].deliver(seq, at, call_id, Outcome.of(value))

    def on_idle(seq: int, issued: int) -> None:
        replay_idles.append((seq, issued))

    ready = threading.Event()

    holder.append(
        start_script(
            REPLAY,
            started_at=STARTED_AT,
            seed=5,
            on_call=on_call,
            on_idle=on_idle,
            on_started=lambda fingerprint: None if ready.wait(WAIT) else None,
            tools=(ScriptTool("echo"),),
            paths=paths,
        )
    )
    ready.set()
    outcome = holder[0].outcome.result(timeout=WAIT)
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    assert replay_calls[: len(calls)] == [(c[0], c[1], c[2], c[3]) for c in calls]
    assert replay_idles[: len(idles)] == idles

    uninterrupted = _start(paths, REPLAY, tools=("echo",), seed=5)
    assert uninterrupted.outcome().output == outcome.output
