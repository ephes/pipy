"""Deterministic codemode runs (DE35a; Pi pi-codemode ``start()``).

:func:`start_script` runs a script so that the same start (``started_at``,
``seed``, tools, store) and the same results in the same order make the
same calls with the same arguments and the same output, on any worker with
the same fingerprint. A host can therefore replay a script after a restart
from a journal of its results (DE35b, DE36).

- The worker defines the guest's WASI clocks and randomness
  (:class:`.worker.VirtualClock`, :class:`.worker.RandomStream`): every clock
  reads ``started_at`` and then the clock value of the result being
  processed, never backwards; monotonic clocks count from ``started_at``;
  randomness, ``str`` hashing and set order follow the seed.
- The caller answers each call with :meth:`ScriptRun.deliver` as result
  number ``seq`` (1, 2, ...). The host hands the guest result ``k + 1``
  only after the guest reported ``idle(k)`` (it processed result ``k`` and
  waits), and writes its clock value to the worker before the result, so
  the guest reads that clock while it processes it.
- Callbacks run on one dispatcher thread, in the order of the guest's lines:
  ``on_started(fingerprint)`` before any call, ``on_call(call)`` for every
  tool call and discovery global, ``on_idle(seq, issued)`` whenever the
  guest processed result ``seq`` (0: its first run) and waits, having made
  ``issued`` calls. They must not block. ``deliver`` and ``cancel`` may be
  called from any thread, also from a callback.

The ordinary :func:`.host.run_script` is unchanged; this module reuses its
worker, I/O thread and cleanup.
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Literal

from pipy_harness.native.codemode import host
from pipy_harness.native.codemode.declarations import (
    pending_namespace_of,
    to_codemode_identifier,
)
from pipy_harness.native.codemode.host_globals import DeclaredGlobal, check_globals
from pipy_harness.native.codemode.outcome import (
    CallStatus,
    During,
    ErrorKind,
    ScriptError,
    ScriptLimits,
    ScriptOutcome,
    ScriptTool,
    StoreWrites,
    ToolCallRecord,
)
from pipy_harness.native.codemode.prelude import DISCOVERY_NAMES
from pipy_harness.native.codemode.runtime import (
    RUNTIME_PIN,
    CodemodePaths,
    RuntimePin,
    default_paths,
)

# Test seam: write the guest's stdin this many bytes at a time.
_STDIN_WRITE_CHUNK: int | None = None
# Test seam (DE36a2): runs on the I/O thread right after ``on_finished``,
# before the worker is killed and before the run is ``finished``.
_after_finish: Callable[[], None] | None = None
_IDLE_LINE = b'{"type":"idle",'
# How long the I/O thread looks for the end of a worker whose pipes all
# closed without an exit report: they close before the process can be
# waited for (DE36 decision 10).
_EXIT_WAIT_SECONDS = 1.0
MAX_SEED = 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class HostCall:
    """A call the script made (Pi ``CodemodeHostCall``): ``id`` counts
    tools and globals together from 1; ``args`` is what the guest sent: a
    tool's JSON object, a discovery helper's arguments by parameter name,
    a declared global's positional list (DE38a1)."""

    id: int
    target: Literal["tool", "global"]
    name: str
    args: Any


@dataclass(frozen=True, slots=True)
class Outcome:
    """A call's answer (Pi ``CodemodeOutcome``): ``value`` returns to the
    script; an error raises ``ToolError`` (a tool) or ``ValueError`` (a
    global) with ``message``. A tool error's ``properties`` (Pi's error
    properties, a JSON object) reach the guest's ``ToolError``: its
    ``structuredOutput`` as ``structured_output`` (DE37 decision 7)."""

    ok: bool
    value: Any = None
    message: str = ""
    properties: dict[str, Any] | None = None

    @classmethod
    def of(cls, value: Any) -> Outcome:
        return cls(True, value)

    @classmethod
    def error(cls, message: str, properties: dict[str, Any] | None = None) -> Outcome:
        return cls(False, message=message, properties=properties)


@dataclass(frozen=True, slots=True)
class DeclaredTool:
    """A tool as the run's script sees it. ``js_name`` is the identifier
    the script writes, ``tools.<js_name>`` (default: the tool's
    :func:`to_codemode_identifier`); a replay passes the one its run started
    with."""

    name: str
    js_name: str | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class _Started:
    fingerprint: str


@dataclass(frozen=True, slots=True)
class _Idle:
    seq: int
    issued: int


@dataclass(frozen=True, slots=True)
class _Delivery:
    seq: int
    now: float
    call_id: int
    line: bytes


Event = _Started | HostCall | _Idle


class ScriptRun:
    """A running deterministic script (Pi ``CodemodeRun``)."""

    def __init__(self, limits: ScriptLimits) -> None:
        self._limits = limits
        self._lock = threading.Lock()
        self._waiting: dict[int, HostCall] = {}
        self._used: set[int] = set()
        self._records: dict[int, ToolCallRecord] = {}
        self._channel: _DeterministicChannel | None = None
        self._worker: host._Worker | None = None
        self.outcome: Future[ScriptOutcome] = Future()
        self._on_finished: Callable[[], None] | None = None

    @property
    def finished(self) -> bool:
        """Whether the run has its outcome: the script ended, timed out or
        failed, or the run was cancelled. Results can no longer be
        delivered; the worker may still be exiting."""

        channel = self._channel
        return self.outcome.done() or (
            channel is not None and channel.finished.is_set()
        )

    @property
    def worker_pid(self) -> int | None:
        """The worker's pid (and process group), for diagnostics."""

        worker = self._worker
        return None if worker is None else worker.process.pid

    def deliver(self, seq: int, now: float, call_id: int, outcome: Outcome) -> None:
        """Answer call ``call_id`` as result number ``seq``.

        Results are numbered 1, 2, ... without gaps and applied strictly in
        that order, whatever order they arrive in; while the guest processes
        this one its clock reads ``now`` (ms since the epoch), or the earlier
        value if ``now`` is earlier. Raises ``ValueError`` for a ``now`` that
        is not finite, a ``seq`` used before or below 1, a call that is not
        waiting for an answer and an answer that is not JSON; the call then
        keeps waiting. After the run finished it does nothing.
        """

        if self.finished:
            return
        if (
            not isinstance(now, int | float)
            or isinstance(now, bool)
            or not math.isfinite(now)
        ):
            raise ValueError(f"The clock value of result {seq} is not a finite number")
        with self._lock:
            if type(seq) is not int or seq < 1 or seq in self._used:
                raise ValueError(
                    f"Result number {seq} is not new: each number is used once, from 1"
                )
            call = self._waiting.get(call_id)
            if call is None:
                raise ValueError(f"Call {call_id} is not waiting for an answer")
            line = _reply_frame(call, seq, outcome, self._limits.reply_bytes)
            del self._waiting[call_id]
            self._used.add(seq)
            if call.target == "tool":
                self._records[call_id] = ToolCallRecord(
                    call.name, CallStatus.OK if outcome.ok else CallStatus.ERROR
                )
            channel = self._channel
        if channel is not None:
            channel.hand_over(_Delivery(seq, now, call_id, line))

    def cancel(self, message: str | None = None) -> None:
        """End the run as ``aborted`` with ``message``; the script cannot
        catch it."""

        channel = self._channel
        if channel is not None:
            channel.stop(
                ScriptError(ErrorKind.ABORTED, message or host.ABORTED_MESSAGE)
            )

    # --- the I/O thread's side ---------------------------------------------------

    def _finishing(self) -> None:
        """The run is over: ``on_finished`` once, before anything can see
        ``finished`` (DE36 decision 4 (b))."""

        with self._lock:
            callback, self._on_finished = self._on_finished, None
        if callback is not None:
            callback()

    def _issued(self, call: HostCall) -> None:
        with self._lock:
            self._waiting[call.id] = call
            if call.target == "tool":
                self._records[call.id] = ToolCallRecord(call.name, CallStatus.CANCELLED)

    def unanswered(self) -> tuple[HostCall, ...]:
        """Every call the run accepted that has no answer yet, by id: also
        those whose events were never dispatched (DE37b's call rows)."""

        with self._lock:
            return tuple(self._waiting[key] for key in sorted(self._waiting))

    def _calls(self) -> tuple[ToolCallRecord, ...]:
        with self._lock:
            return tuple(self._records[key] for key in sorted(self._records))


def start_script(
    code: str,
    *,
    started_at: float,
    seed: int,
    on_call: Callable[[HostCall], None],
    on_started: Callable[[str], None] | None = None,
    on_idle: Callable[[int, int], None] | None = None,
    on_finished: Callable[[], None] | None = None,
    tools: Iterable[ScriptTool | DeclaredTool] = (),
    globals: Iterable[DeclaredGlobal] = (),
    pending: Iterable[str] = (),
    store: Mapping[str, Any] | None = None,
    store_texts: Mapping[str, str] | None = None,
    limits: ScriptLimits | None = None,
    cancel: threading.Event | None = None,
    paths: CodemodePaths | None = None,
    pin: RuntimePin = RUNTIME_PIN,
    python: str = sys.executable,
) -> ScriptRun:
    """Start ``code`` deterministically and return its run at once.

    ``started_at`` is the clock's start in ms since the epoch (finite, not
    negative), ``seed`` a 32-bit unsigned integer. ``limits.wall_seconds``
    is the run's deadline (default: none). Raises ``ValueError`` for an
    invalid start or two tools with the same name or script name; every
    other failure is the run's outcome, as in :func:`.host.run_script`.

    ``on_finished()`` is called once, on the I/O thread, at the moment the
    run decides it is over (the guest's ``done``, a timeout, a protocol
    error, the worker's exit, a cancel), before the worker is killed and
    before ``finished`` turns true; a run that ends before its worker
    starts calls it before its outcome is set. It must not block.

    ``store`` is the store's JSON values; ``store_texts``, when given, is
    the store as the JSON text of each value, handed to the guest unchanged
    (the durable store's pinned texts, DE37a).

    ``globals`` are the run's declared host globals (DE38a1), checked
    with :func:`.host_globals.check_globals` (``ValueError``; the durable
    tool's own ``models`` members are admitted, DE38a2); each call
    of one is ``on_call(HostCall(id, "global", name, positional list))``.

    ``pending`` are namespaces whose tools may still arrive (Pi
    ``pendingNamespaces``): a call of a tool below one that the run started
    without is handed to ``on_call`` by the namespace's name and the rest as
    the script wrote it.
    """

    if (
        not isinstance(started_at, int | float)
        or isinstance(started_at, bool)
        or not math.isfinite(started_at)
        or started_at < 0
    ):
        raise ValueError(
            "started_at must be a non-negative number of milliseconds since the epoch"
        )
    if type(seed) is not int or not 0 <= seed <= MAX_SEED:
        raise ValueError("seed must be a 32-bit unsigned integer")
    records = _tool_records(tools)
    declared = list(globals)
    check_globals(declared, builtin=True)
    limits = limits or ScriptLimits()
    cancel = cancel or threading.Event()
    run = ScriptRun(limits)
    run._on_finished = on_finished
    started = time.monotonic()
    early = host._precheck(code, limits, cancel)
    if early is not None:
        run._finishing()
        run.outcome.set_result(ScriptOutcome(early))
        return run
    # The durable tool passes its pinned texts, taken unchanged (DE37
    # decision 4); ``store`` holds JSON values, written as ``store()`` would.
    snapshot = (
        dict(store_texts)
        if store_texts is not None
        else host._store_snapshot(store or {})
    )
    request: dict[str, Any] = {
        "type": "run",
        "code": code,
        "tools": records,
        "store": snapshot,
    }
    if declared:
        request["globals"] = [
            {"name": item.name, "spread": item.spread} for item in declared
        ]
    namespaces = tuple(pending)
    if namespaces:
        request["pending"] = list(namespaces)
    body = host._encode(request).rstrip(b"\n")
    try:
        status_read, status_write = os.pipe()
    except OSError as exc:
        run._finishing()
        run.outcome.set_result(ScriptOutcome(host._start_failed(exc).error))
        return run
    try:
        clock_read, clock_write = os.pipe()
    except OSError as exc:
        os.close(status_read)
        os.close(status_write)
        run._finishing()
        run.outcome.set_result(ScriptOutcome(host._start_failed(exc).error))
        return run
    launch = host._Launch(
        run_line=_frame(body),
        request=host._run_request(
            paths or default_paths(),
            pin,
            limits,
            {"started_at": started_at, "seed": seed, "clock_fd": clock_read},
        ),
        python=python,
        limits=limits,
        pin=pin,
        names=frozenset(record["name"] for record in records),
        identifiers=(),
        deadline=math.inf
        if limits.wall_seconds is None
        else started + limits.wall_seconds,
        cancel=cancel,
        tool_stop=None,
        snapshot=snapshot,
        global_names=frozenset(item.name for item in declared),
        pending=namespaces,
    )
    callbacks = _Callbacks(on_call, on_started, on_idle)
    thread = threading.Thread(
        target=_supervise,
        args=(
            run,
            launch,
            callbacks,
            (status_read, status_write, clock_read, clock_write),
            started,
        ),
        name="codemode-deterministic",
        daemon=True,
    )
    try:
        _open(run, launch, status_read, status_write, clock_read, clock_write)
        thread.start()
    except (OSError, RuntimeError, ValueError) as exc:  # no worker or no thread
        _finish(run, launch, None, (status_read, clock_write), started, exc)
    return run


@dataclass(frozen=True, slots=True)
class _Callbacks:
    on_call: Callable[[HostCall], None]
    on_started: Callable[[str], None] | None
    on_idle: Callable[[int, int], None] | None


def _open(
    run: ScriptRun,
    launch: host._Launch,
    status_read: int,
    status_write: int,
    clock_read: int,
    clock_write: int,
) -> None:
    """Start the worker and the I/O thread; the pipes' child ends close."""

    try:
        run._worker = host._Worker(
            host._worker_argv(launch.python, status_write, launch.request),
            status_write,
            (clock_read,),
        )
    finally:
        os.close(status_write)
        os.close(clock_read)
    os.set_blocking(clock_write, False)
    channel = _DeterministicChannel(launch, run._worker, status_read, run, clock_write)
    run._channel = channel
    channel.start()


def _supervise(
    run: ScriptRun,
    launch: host._Launch,
    callbacks: _Callbacks,
    fds: tuple[int, int, int, int],
    started: float,
) -> None:
    status_read, _, _, clock_write = fds
    channel = run._channel
    assert channel is not None
    finished: host._Finished | None = None
    try:
        while finished is None:
            event = host._take_live_activity(channel)
            if event is None:
                channel.activity.wait(host.POLL_SECONDS)
                continue
            if isinstance(event, host._Finished):
                finished = event
                break
            _dispatch(channel, callbacks, event)
    finally:
        _finish(run, launch, finished, (status_read, clock_write), started, None)


def _dispatch(
    channel: _DeterministicChannel, callbacks: _Callbacks, event: object
) -> None:
    if channel.finished.is_set() and not channel.done:
        return  # the run is over; its _Finished follows
    if isinstance(event, HostCall):
        channel.undispatched.pop(event.id, None)
    try:
        if isinstance(event, _Started):
            if callbacks.on_started is not None:
                callbacks.on_started(event.fingerprint)
        elif isinstance(event, HostCall):
            callbacks.on_call(event)
        elif isinstance(event, _Idle):
            if callbacks.on_idle is not None:
                callbacks.on_idle(event.seq, event.issued)
    except Exception as exc:  # noqa: BLE001 - a failing callback is a sandbox error
        channel.stop(
            ScriptError(
                ErrorKind.SANDBOX,
                f"a deterministic run callback failed: {type(exc).__name__}: {exc}",
            )
        )


def _finish(
    run: ScriptRun,
    launch: host._Launch,
    finished: host._Finished | None,
    fds: tuple[int, int],
    started: float,
    failure: BaseException | None,
) -> None:
    status_read, clock_write = fds
    channel = run._channel
    # Without an I/O thread nothing decided the end yet; a no-op otherwise.
    run._finishing()
    # Read before the cleanup, whose own stop is not the run's.
    stopped = None if channel is None else channel.stopped_with
    try:
        host._cleanup(run._worker, channel, status_read)
    finally:
        try:
            os.close(clock_write)
        except OSError:
            pass
    if finished is None:
        detail = "the run ended without an outcome" if failure is None else str(failure)
        finished = host._Finished(
            ScriptError(ErrorKind.SANDBOX, f"Failed to run the worker: {detail}")
        )
    error = finished.error
    if error is None and stopped is not None:
        error = stopped
    done = channel is not None and channel.done
    outcome = ScriptOutcome(
        error,
        output=finished.output,
        calls=run._calls(),
        wall_seconds=time.monotonic() - started,
        diagnostics=finished.diagnostics,
        store_writes=finished.store_writes if error is None else StoreWrites(),
        during=channel.during if done and channel is not None else None,
        fingerprint=None if channel is None else channel.fingerprint,
        idles=() if channel is None else tuple(channel.idles),
        issued=()
        if channel is None
        else tuple(channel.undispatched[key] for key in sorted(channel.undispatched)),
        killed_by=None if channel is None else channel.killed_by,
    )
    if not run.outcome.done():
        run.outcome.set_result(outcome)


def _tool_records(tools: Iterable[ScriptTool | DeclaredTool]) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    names: set[str] = set()
    for tool in tools:
        js_name = getattr(tool, "js_name", None) or to_codemode_identifier(tool.name)
        if tool.name in names or js_name in names:
            raise ValueError("script names must be unique")
        names.update((tool.name, js_name))
        records.append(
            {"name": tool.name, "id": js_name, "description": tool.description}
        )
    return records


def _frame(body: bytes) -> bytes:
    return b"%d\n" % len(body) + body


def _reply_frame(call: HostCall, seq: int, outcome: Outcome, limit: int) -> bytes:
    """The guest's frame for one answer; ``ValueError`` when it is not JSON."""

    head: dict[str, Any] = {"type": "result", "id": call.id, "seq": seq}
    if outcome.ok:
        try:
            line = host._encode(
                head | {"ok": True, "value": outcome.value}, allow_nan=False
            )
            if not host._has_only_string_keys(outcome.value):
                raise TypeError("object keys must be strings")
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(
                f"The answer to call {call.id} is not JSON: {type(exc).__name__}: {exc}"
            ) from None
    else:
        error: dict[str, Any] = {"ok": False, "error": str(outcome.message)}
        if outcome.properties is not None and call.target == "tool":
            error["properties"] = outcome.properties
        try:
            line = host._encode(head | error, allow_nan=False)
            if not host._has_only_string_keys(error.get("properties")):
                raise TypeError("object keys must be strings")
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError(
                f"The answer to call {call.id} is not JSON: {type(exc).__name__}: {exc}"
            ) from None
    # Too long, also with its properties: the size-limit error without them.
    if len(line) > limit:
        what = f'Tool "{call.name}"' if call.target == "tool" else f"{call.name}()"
        line = host._encode(
            head
            | {
                "ok": False,
                "error": f"{what} returned a result of {len(line)} bytes, more than "
                f"the {limit}-byte limit for one result",
            }
        )
    return _frame(line.rstrip(b"\n"))


class _DeterministicChannel(host._Channel):
    """The I/O thread of a deterministic run: holds each result until the
    guest waits for it and writes its clock value first."""

    def __init__(
        self,
        launch: host._Launch,
        worker: host._Worker,
        status_read: int,
        run: ScriptRun,
        clock_write: int,
    ) -> None:
        super().__init__(launch, worker, status_read)
        self._run_ref = run
        self._clock_write = clock_write
        self._held: dict[int, _Delivery] = {}
        self._delivered = 0
        self._idle_seq = -1
        self._events: list[Event] = []
        self.during: During | None = None
        # The worker's fingerprint, kept for the outcome when it is read,
        # whether or not its ``_Started`` event is dispatched (DE36a).
        self.fingerprint: str | None = None
        # Every validated idle, for the outcome (DE36a): a run that times
        # out or fails drops the events not dispatched yet.
        self.idles: list[tuple[int, int]] = []
        # Calls whose events were not dispatched yet, by id: a dispatched
        # call leaves, so only what a terminal error dropped stays.
        self.undispatched: dict[int, HostCall] = {}
        # The signal that ended the worker when the run did not send it
        # (DE36 decision 10).
        self.killed_by: int | None = None

    # --- the calling threads' side ----------------------------------------------

    def hand_over(self, delivery: _Delivery) -> None:
        self._commands.put(delivery)  # type: ignore[arg-type]
        self._wake()

    # --- the I/O thread -----------------------------------------------------------

    def _loop(self) -> ScriptError | None:
        try:
            error = super()._loop()
        finally:
            # The run is over: before the worker is killed, diagnostics are
            # read or ``finished`` is set (DE36 decision 4 (b)).
            self._run_ref._finishing()
            seam = _after_finish
            if seam is not None:
                seam()
        return self._ended_from_outside(error)

    def _ended_from_outside(self, error: ScriptError | None) -> ScriptError | None:
        """A sandbox error without an exit report from a worker that a
        signal ended: the run signals its worker only after this loop, so
        someone else ended it (DE36 decision 10). Every such error counts,
        however the loop noticed the death first (the pipes' end, a failed
        write of a result or its clock). The run's own ends (its stop, a
        timeout) and a script's own result do not."""

        if (
            error is None
            or error.kind is not ErrorKind.SANDBOX
            or self._exit is not None
        ):
            return error
        killed_by = _killed_by(self._worker.process.pid)
        if killed_by is None:
            return error
        self.killed_by = killed_by
        return ScriptError(ErrorKind.SANDBOX, f"the worker ended by signal {killed_by}")

    def _take_commands(self) -> None:
        import queue

        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                break
            if isinstance(command, host._StopRequest):
                raise host._Stop(command.error)
            if isinstance(command, _Delivery):
                self._held[command.seq] = command
        self._release()

    def _release(self) -> None:
        """Hand the guest the next result once it waits for it."""

        while self._idle_seq == self._delivered:
            delivery = self._held.pop(self._delivered + 1, None)
            if delivery is None:
                return
            try:
                os.write(self._clock_write, b"%s\n" % json.dumps(delivery.now).encode())
            except OSError as exc:
                raise host._Stop(
                    ScriptError(
                        ErrorKind.SANDBOX, f"cannot write the run's clock: {exc}"
                    )
                ) from None
            self._queue_reply(delivery.call_id, delivery.line)
            self._delivered = delivery.seq

    def _write_stdin(self) -> None:
        chunk = _STDIN_WRITE_CHUNK
        if chunk is None:
            super()._write_stdin()
            return
        rest = self._out[chunk:]
        del self._out[chunk:]
        try:
            super()._write_stdin()
        finally:
            self._out += rest
        time.sleep(0.0005)

    def _post_handoffs(self) -> None:
        for event in self._events:
            self.post_activity(event)  # type: ignore[arg-type]
        self._events.clear()

    def _handle_line(self, line: bytes) -> None:
        if line.startswith(_IDLE_LINE):
            self._on_idle(line)
            return
        super()._handle_line(line)

    def _on_idle(self, line: bytes) -> None:
        if self._text_open:
            raise host._violation("a text message in pieces was not continued")
        try:
            message = host._parse_guest_line(line)
        except (ValueError, RecursionError):
            raise host._violation("the guest sent a line that is not JSON") from None
        seq = message.get("seq") if isinstance(message, dict) else None
        issued = message.get("issued") if isinstance(message, dict) else None
        if (
            not self._ready
            or type(seq) is not int
            or type(issued) is not int
            or seq != self._delivered
            or seq <= self._idle_seq
            or issued != self._next_id - 1
        ):
            raise host._violation("the guest sent a malformed idle message")
        self._idle_seq = seq
        self.idles.append((seq, issued))
        self._events.append(_Idle(seq, issued))
        self._release()

    def _on_call(self, message: dict[str, Any]) -> None:
        call_id, name, args = self._request(message, "tool")
        if (
            name not in self._launch.names
            and pending_namespace_of(name, self._launch.pending) is None
        ):
            raise host._violation("a tool call named a tool the run does not have")
        self._issue(HostCall(call_id, "tool", name, args))

    def _on_discover(self, message: dict[str, Any]) -> None:
        call_id, name, args = self._request(message, "discovery")
        if name not in DISCOVERY_NAMES:
            raise host._violation("a discovery call named an unknown helper")
        self._issue(HostCall(call_id, "global", name, args))

    def _on_global(self, message: dict[str, Any]) -> None:
        call_id, name, args = self._request(message, "global", list)
        if name not in self._launch.global_names:
            raise host._violation("a global call named a global the run does not have")
        self._issue(HostCall(call_id, "global", name, args))

    def _issue(self, call: HostCall) -> None:
        self._awaiting.add(call.id)
        self._next_id += 1
        self._run_ref._issued(call)
        self.undispatched[call.id] = call
        self._events.append(call)

    def _on_done(self, message: dict[str, Any]) -> None:
        during = message.get("during")
        seq = during.get("seq") if isinstance(during, dict) else None
        issued = during.get("issued") if isinstance(during, dict) else None
        if (
            type(seq) is not int
            or type(issued) is not int
            or not 0 <= seq <= self._delivered
            or issued != self._next_id - 1
        ):
            raise host._violation("the guest sent a done message without its position")
        self.during = During(seq, issued)
        super()._on_done(message)

    def _on_status(self, line: bytes) -> None:
        was_ready = self._ready
        fingerprint: object = None
        try:
            message = json.loads(line)
        except ValueError:
            message = None
        if isinstance(message, dict):
            fingerprint = message.get("fingerprint")
        super()._on_status(line)
        if self._ready and not was_ready:
            if not isinstance(fingerprint, str) or not fingerprint:
                raise host._Stop(
                    ScriptError(ErrorKind.SANDBOX, "the worker reported no fingerprint")
                )
            self.fingerprint = fingerprint
            self.post_activity(_Started(fingerprint))  # type: ignore[arg-type]


def _killed_by(pid: int) -> int | None:
    """The signal that ended process ``pid``, or ``None`` when it exited
    by itself, is still running after :data:`_EXIT_WAIT_SECONDS` (a live
    worker's sandbox error waits that long) or cannot be looked at. Looks
    without reaping (``WNOWAIT``): only the worker's own cleanup reaps it,
    so its process group is never signalled after the pid could be reused."""

    deadline = time.monotonic() + _EXIT_WAIT_SECONDS
    while True:
        try:
            ended = _exit_of(pid)
        except OSError:
            return None
        if ended is not None:
            code, status = ended
            return status if code in (_CLD_KILLED, _CLD_DUMPED) else None
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.005)


# ``si_code`` of a child a signal ended (``<sys/wait.h>``, Linux and macOS).
_CLD_KILLED = 2
_CLD_DUMPED = 3


def _exit_of(pid: int) -> tuple[int, int] | None:
    """``(si_code, si_status)`` of ended process ``pid``, ``None`` while it
    runs; never reaps. ``os.waitid`` where Python has it; macOS before
    Python 3.13 lacks it, so libc's ``waitid`` there."""

    waitid = getattr(os, "waitid", None)
    if waitid is not None:
        info = waitid(
            os.P_PID,  # type: ignore[attr-defined,unused-ignore]
            pid,
            os.WEXITED | os.WNOHANG | os.WNOWAIT,  # type: ignore[attr-defined,unused-ignore]
        )
        if info is None or info.si_pid != pid:
            return None
        return int(info.si_code), int(info.si_status)
    if sys.platform == "darwin":
        return _darwin_exit_of(pid)
    raise OSError("waitid is not available")


def _darwin_exit_of(pid: int) -> tuple[int, int] | None:
    """libc ``waitid(P_PID, pid, &info, WEXITED | WNOHANG | WNOWAIT)`` with
    macOS's ``<sys/wait.h>`` values and ``siginfo_t`` layout."""

    import ctypes

    class SigInfo(ctypes.Structure):
        _fields_ = (
            ("si_signo", ctypes.c_int),
            ("si_errno", ctypes.c_int),
            ("si_code", ctypes.c_int),
            ("si_pid", ctypes.c_int32),
            ("si_uid", ctypes.c_uint32),
            ("si_status", ctypes.c_int),
            ("si_addr", ctypes.c_void_p),
            ("si_value", ctypes.c_void_p),
            ("si_band", ctypes.c_long),
            ("pad", ctypes.c_ulong * 7),
        )

    libc = ctypes.CDLL(None, use_errno=True)
    waitid = libc.waitid
    waitid.argtypes = (
        ctypes.c_int,
        ctypes.c_uint32,
        ctypes.POINTER(SigInfo),
        ctypes.c_int,
    )
    waitid.restype = ctypes.c_int
    info = SigInfo()
    p_pid, wexited, wnohang, wnowait = 1, 0x04, 0x01, 0x20
    if waitid(p_pid, pid, ctypes.byref(info), wexited | wnohang | wnowait) != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    if info.si_pid != pid:
        return None
    return int(info.si_code), int(info.si_status)


__all__ = [
    "DeclaredTool",
    "During",
    "HostCall",
    "Outcome",
    "ScriptRun",
    "start_script",
]
