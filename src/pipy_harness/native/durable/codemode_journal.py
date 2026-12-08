"""One attempt of a durable codemode call: start pin, fingerprint gate,
journal pump and launch gate (DE35b).

Pi durable 1.5.0 (pin ``f9a26365``) ``codemode/codemode.ts``
``CodemodeCall``: ``execute``, ``decide``, ``complete``,
``checkFingerprint``, ``onCall``, ``onIdle``, ``release``,
``launchCovered``, ``launch``, ``callTool``, ``callGlobal`` and ``pump``,
over the DE35a deterministic run (``codemode/deterministic.py``).

- **The start is pinned.** The call's first commit writes ``start`` into
  ``pi.codemode.run`` (``codemode_docs.start_value``) unless it is there;
  the worker starts from exactly that record.
- **The fingerprint gates everything.** The sandbox reports its
  fingerprint before the script runs; it is committed into ``start`` before
  any call is launched or result delivered.
- **The journal is written before delivery.** Finished calls and the counts
  the script acknowledged go into ``pi.codemode.journal`` in one commit, one
  commit in flight at a time; a result is delivered only after its commit,
  numbered by its position in the journal.
- **The new-effect gate.** A call launches only once the count of the drain
  that made it is committed (``launch_covered``), so every key an attempt
  admitted is at most its last recorded count.
- **Refusals before the worker.** A stored outcome is returned without a
  worker; another module version or a passed deadline ends the call with a
  stored error. Until DE36 brings replay, a rerun that finds a start without
  an outcome ends with a stored error too, and admits nothing.

The tool runs on its worker thread. The attempt runs on a private event
loop there (decision 9): the run's callbacks reach it with
``call_soon_threadsafe``, and the blocking task API (``api.commit``,
``nested_tools.execute``) runs in threads, so the attempt's own state is
touched only by that loop, as Pi's is by its one thread.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import math
import secrets
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar, cast

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
from pipy_harness.native.agent.nested_calls import tool_error_text
from pipy_harness.native.codemode.deterministic import (
    DeclaredTool,
    HostCall,
    Outcome,
    ScriptRun,
    start_script,
)
from pipy_harness.native.codemode.outcome import ScriptLimits, ScriptOutcome
from pipy_harness.native.codemode.result import format_result
from pipy_harness.native.codemode.runtime import CodemodePaths
from pipy_harness.native.tools.base import NestedToolResult

from .codec import OwnedJson
from .codemode_discovery import DiscoveryError, discover, script_tools
from .codemode_docs import (
    CODEMODE_MODULE_VERSION,
    GLOBALS,
    JOURNAL_DOC,
    RUN_DOC,
    stored_result,
)
from .tool_nested import NestedWaitCancelled

Tree = dict[str, Any]
T = TypeVar("T")

# Test seam: ``_observe(event, value)`` runs on the attempt's loop after
# each step: ``start`` (the pinned start), ``fingerprint``, ``call``,
# ``idle`` (``(seq, issued)``), ``launch`` (a call id), ``journal`` (the
# journal after a commit), ``delivered`` (``(seq, id)``) and ``result``
# (the stored outcome, once it is committed).
_observe: Callable[[str, Any], None] | None = None

# How often the attempt looks at its tool call's cancel event.
_CANCEL_POLL_SECONDS = 0.02

INTERRUPTED = (
    "The script was interrupted by a restart and cannot resume: "
    "resuming a script is not supported yet. Run it again."
)
DEADLINE_PASSED = "Script timed out: its deadline passed while it was interrupted."


def _now() -> int:
    """The call's clock: whole milliseconds since the epoch (Pi
    ``api.now()``; the deterministic run's clock values are whole ms)."""

    return math.floor(time.time() * 1000)


def _seen(event: str, value: Any) -> None:
    observe = _observe
    if observe is not None:
        observe(event, value)


class CodemodeCallCancelled(RuntimeError):
    """The tool call was stopped while the script ran: nothing is decided,
    a later attempt runs again (Pi ``throwIfAborted``)."""


@dataclass(frozen=True, slots=True)
class CodemodeCallSetup:
    """What one attempt needs from its tool call."""

    # Blocking: ``api.commit(change)`` of the call's task (DE31d).
    commit: Callable[[Callable[[Any], Any]], Any]
    # Blocking: ``nested_tools.execute(name, args, key=..., signal=...)``.
    execute: Callable[..., NestedToolResult]
    # The DE34c discovery record of the call's agent.
    record: Mapping[str, Any]
    cancel: threading.Event
    limits: ScriptLimits
    paths: CodemodePaths | None


@dataclass(slots=True)
class _Finished:
    id: int
    at: int
    outcome: Outcome
    global_: Tree | None


class CodemodeCall:
    """One execution of the durable codemode tool (Pi ``CodemodeCall``),
    first attempts only until DE36."""

    def __init__(self, setup: CodemodeCallSetup) -> None:
        self._setup = setup
        self._loop: asyncio.AbstractEventLoop | None = None
        self._run: ScriptRun | None = None
        self._start: Tree = {}
        self._journal_length = 0
        self._released = False
        self._durable_issued = 0
        self._issued = 0
        self._held: list[HostCall] = []
        self._waiting: list[HostCall] = []
        self._queue: list[_Finished] = []
        self._acks: dict[int, int] = {}
        self._committing = False
        self._ended: Tree | None = None
        self._failure: BaseException | None = None
        # Set when the call ends: waits for nested calls stop, and calls not
        # admitted yet are not admitted.
        self._stop = threading.Event()
        self._tasks: set[asyncio.Task[Any]] = set()

    # -- the blocking task API, from the loop ------------------------------------

    async def _commit(self, change: Callable[[Any], Awaitable[Any]]) -> Any:
        return await _in_thread(self._setup.commit, change)

    # -- the call ------------------------------------------------------------------

    async def execute(
        self, code: str, *, timeout_ms: int | None, max_output_tokens: int
    ) -> Tree:
        """Run the call's attempt; its stored outcome."""

        self._loop = asyncio.get_running_loop()
        now = _now()
        fresh_start = _start_of(
            now, secrets.randbits(32), self._setup, timeout_ms, max_output_tokens
        )

        async def pin(tx: Any) -> Tree:
            run = await tx.doc(RUN_DOC)
            state = run.snapshot().thaw()
            if "result" in state:
                return {"done": state["result"]}
            rerun = "start" in state
            if not rerun:
                run["start"] = fresh_start
            journal = await tx.doc(JOURNAL_DOC)
            return {
                "start": run.snapshot().thaw()["start"],
                "journal": journal.snapshot().thaw(),
                "rerun": rerun,
            }

        found = cast(Tree, await self._commit(pin))
        if "done" in found:
            return cast(Tree, found["done"])
        self._start = found["start"]
        if not found["rerun"]:
            _seen("start", copy.deepcopy(self._start))
        if self._start.get("version") != CODEMODE_MODULE_VERSION:
            return await self._decide(
                stored_result(
                    "The script cannot resume: it started under code mode "
                    f"version {self._start.get('version')}, this is "
                    f"{CODEMODE_MODULE_VERSION}.",
                    True,
                )
            )
        deadline = self._start.get("deadline")
        remaining = None if deadline is None else deadline - _now()
        if remaining is not None and remaining <= 0:
            return await self._decide(stored_result(DEADLINE_PASSED, True))
        if found["rerun"]:
            # Interim until DE36: an earlier attempt may have admitted calls
            # this one cannot match without replay, so it admits nothing.
            return await self._decide(stored_result(INTERRUPTED, True))
        return await self._first_run(code, remaining)

    async def _first_run(self, code: str, remaining: float | None) -> Tree:
        setup, start = self._setup, self._start
        limits = setup.limits
        if remaining is not None:
            limits = _with_wall_seconds(limits, remaining / 1000)
        loop = self._loop
        assert loop is not None

        def soon(handler: Callable[..., None], *args: Any) -> None:
            try:
                loop.call_soon_threadsafe(handler, *args)
            except RuntimeError:
                pass  # the attempt is over; the run has its outcome

        self._run = start_script(
            code,
            started_at=start["startedAt"],
            seed=start["seed"],
            tools=_declared(start),
            store=start["store"],
            limits=limits,
            paths=setup.paths,
            on_started=lambda fingerprint: soon(self._on_started, fingerprint),
            on_call=lambda call: soon(self._on_call, call),
            on_idle=lambda seq, issued: soon(self._on_idle, seq, issued),
        )
        watcher = asyncio.create_task(self._watch_cancel())
        try:
            outcome = await asyncio.wrap_future(self._run.outcome)
        finally:
            self._stop.set()
            watcher.cancel()
            await self._settle_tasks()
        if self._failure is not None:
            raise self._failure
        if self._ended is not None:
            return self._ended
        if setup.cancel.is_set():
            raise CodemodeCallCancelled("The codemode call was stopped")
        return await self._complete(outcome)

    async def _settle_tasks(self) -> None:
        """Wait for the attempt's own work: a commit under way finishes;
        waits for nested calls end with ``_stop``."""

        while self._tasks:
            pending = list(self._tasks)
            await asyncio.gather(*pending, return_exceptions=True)
            self._tasks.difference_update(pending)

    def _spawn(self, work: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _watch_cancel(self) -> None:
        while not self._setup.cancel.is_set():
            await asyncio.sleep(_CANCEL_POLL_SECONDS)
        self._stop.set()
        if self._run is not None:
            self._run.cancel()

    @property
    def _stopped(self) -> bool:
        return (
            self._ended is not None
            or self._failure is not None
            or self._stop.is_set()
            or (self._run is not None and self._run.finished)
        )

    def _fail(self, error: BaseException) -> None:
        if self._failure is not None:
            return
        self._failure = error
        self._stop.set()
        if self._run is not None:
            self._run.cancel(f"the codemode call failed: {error}")

    async def _decide(self, decided: Tree) -> Tree:
        """Store an outcome the call decided, once (Pi ``decide``)."""

        async def store(tx: Any) -> Tree:
            run = await tx.doc(RUN_DOC)
            if "result" not in run:
                run["result"] = decided
            return cast(Tree, run.snapshot().thaw()["result"])

        result = cast(Tree, await self._commit(store))
        _seen("result", result)
        return result

    async def _complete(self, outcome: ScriptOutcome) -> Tree:
        """The script's own outcome, stored once (Pi ``complete``). DE37
        stores the store writes with it and formats Pi's output."""

        formatted = format_result(
            outcome, max_output_tokens=self._start["maxOutputTokens"]
        )
        return await self._decide(stored_result(formatted.text, formatted.is_error))

    # -- the run's callbacks, on the loop ---------------------------------------------

    def _on_started(self, fingerprint: str) -> None:
        self._spawn(self._check_fingerprint(fingerprint))

    async def _check_fingerprint(self, fingerprint: str) -> None:
        """Record the fingerprint before anything is admitted (Pi
        ``checkFingerprint``; the rerun's check is DE36's)."""

        if self._stopped:
            return

        async def record(tx: Any) -> None:
            run = await tx.doc(RUN_DOC)
            if "start" in run:
                run["start"]["fingerprint"] = fingerprint

        try:
            await self._commit(record)
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            self._fail(error)
            return
        self._start["fingerprint"] = fingerprint
        _seen("fingerprint", fingerprint)
        self._release()

    def _on_call(self, call: HostCall) -> None:
        if self._stopped:
            return
        _seen("call", call)
        self._issued = max(self._issued, call.id)
        if self._released:
            self._waiting.append(call)
            self._launch_covered()
        else:
            self._held.append(call)

    def _on_idle(self, seq: int, issued: int) -> None:
        if self._stopped:
            return
        _seen("idle", (seq, issued))
        self._acks[seq] = issued
        # Committed at once when the script has processed everything
        # delivered; otherwise with the next commit.
        if seq == self._journal_length:
            self._spawn(self._pump())

    def _release(self) -> None:
        """Let the held calls launch, each once its count is committed (Pi
        ``release`` of a first attempt)."""

        if self._stopped or self._released:
            return
        self._released = True
        self._waiting.extend(self._held)
        self._held.clear()
        self._launch_covered()

    def _launch_covered(self) -> None:
        if not self._released or self._stopped:
            return
        covered = [c for c in self._waiting if c.id <= self._durable_issued]
        if not covered:
            return
        self._waiting = [c for c in self._waiting if c.id > self._durable_issued]
        for call in covered:
            _seen("launch", call.id)
            self._spawn(self._launch(call))

    async def _launch(self, call: HostCall) -> None:
        """Run one live call and queue its result for the journal."""

        global_: Tree | None = None
        try:
            if call.target == "tool":
                outcome = await self._call_tool(call)
            else:
                outcome, global_ = self._call_global(call)
        except NestedWaitCancelled:
            return  # the call ended meanwhile
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            if not self._stopped:
                self._fail(error)
            return
        # A result after the outcome is decided has nowhere to go.
        if self._stopped:
            return
        self._queue.append(_Finished(call.id, _now(), outcome, global_))
        self._spawn(self._pump())

    async def _call_tool(self, call: HostCall) -> Outcome:
        refusal = _argument_refusal(call.args)
        if refusal is not None:
            # Refused before anything is admitted, by the arguments alone:
            # the script's call fails and the call goes on. A refusal
            # ``execute`` raises (a key admitted with another tool or other
            # arguments) depends on stored state and ends the call.
            return Outcome.error(refusal)
        result: NestedToolResult = await _in_thread(
            self._setup.execute,
            call.name,
            call.args,
            key=f"c{call.id}",
            signal=self._stop,
        )
        structured = any(
            tool["name"] == call.name and tool.get("structured") is True
            for tool in self._start["tools"]
        )
        return _outcome_of(call.name, structured, result)

    def _call_global(self, call: HostCall) -> tuple[Outcome, Tree]:
        """The discovery helpers, answered from the start record, and the
        call's journal entry. Arguments that are not durable JSON fail the
        script's call and are not journaled (decision 29)."""

        entry: Tree = {"name": call.name}
        refusal = _argument_refusal(call.args)
        if refusal is not None:
            outcome = Outcome.error(
                f"{call.name}() arguments are not durable JSON: {refusal}"
            )
        else:
            entry["args"] = call.args
            if call.name not in GLOBALS:
                outcome = Outcome.error(f"Unknown global {call.name}")
            else:
                try:
                    outcome = Outcome.of(discover(self._start, call.name, call.args))
                except DiscoveryError as error:
                    outcome = Outcome.error(str(error))
        entry["outcome"] = _outcome_tree(outcome)
        return outcome, entry

    async def _pump(self) -> None:
        """Journal finished calls and acknowledged counts in one commit,
        then deliver the calls and launch the calls the counts cover; one
        commit in flight at a time (Pi ``pump``)."""

        if self._committing or self._stopped:
            return
        if not self._queue and not self._acks:
            return
        self._committing = True
        batch = self._queue[:]
        self._queue.clear()
        acks = sorted(self._acks.items())
        self._acks.clear()

        try:
            committed = await self._commit(_journal_change(acks, batch))
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            self._fail(error)
            return
        _seen("journal", committed)
        for _seq, issued in acks:
            self._durable_issued = max(self._durable_issued, issued)
        if not self._deliver(batch):
            return
        self._launch_covered()
        self._committing = False
        self._spawn(self._pump())

    def _deliver(self, batch: list[_Finished]) -> bool:
        """Deliver journaled results by their journal position; ``False``
        when a delivery failed the call."""

        run = self._run
        for item in batch:
            self._journal_length += 1
            if run is None or run.finished:
                continue
            try:
                run.deliver(self._journal_length, item.at, item.id, item.outcome)
            except ValueError as error:
                self._fail(error)
                return False
            _seen("delivered", (self._journal_length, item.id))
        return True


def _journal_change(
    acks: list[tuple[int, int]], batch: list[_Finished]
) -> Callable[[Any], Awaitable[Tree]]:
    """The journal commit of one pump: acknowledged counts recorded once,
    then the finished calls appended in order."""

    async def change(tx: Any) -> Tree:
        journal = await tx.doc(JOURNAL_DOC)
        entries = journal["entries"]
        for seq, issued in acks:
            if seq == 0:
                if "firstIssued" not in journal:
                    journal["firstIssued"] = issued
            elif seq <= len(entries) and "issuedAfter" not in entries[seq - 1]:
                entries[seq - 1]["issuedAfter"] = issued
        for item in batch:
            entry: Tree = {"id": item.id, "at": item.at}
            if item.global_ is not None:
                entry["global"] = item.global_
            entries.append(entry)
        return cast(Tree, journal.snapshot().thaw())

    return change


def _argument_refusal(arguments: object) -> str | None:
    """Why ``DurableNestedCalls.execute`` would refuse ``arguments`` before
    admitting anything, or ``None``: an object of strict durable JSON."""

    if type(arguments) is not dict:
        return "Nested call arguments must be an object"
    try:
        OwnedJson(arguments)
    except (ValueError, TypeError, RecursionError, OverflowError) as error:
        return str(error)
    return None


async def _in_thread(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """``fn`` on a thread of its own: a nested call waits as long as the
    call runs, so waits must not queue behind each other or hold up the
    journal's commits, as they would in a bounded pool."""

    done: concurrent.futures.Future[T] = concurrent.futures.Future()

    def run() -> None:
        if not done.set_running_or_notify_cancel():
            return
        try:
            done.set_result(fn(*args, **kwargs))
        except BaseException as error:  # noqa: BLE001 - handed to the awaiting task
            done.set_exception(error)

    threading.Thread(target=run, name="codemode-call", daemon=True).start()
    return await asyncio.wrap_future(done)


def _start_of(
    now: int,
    seed: int,
    setup: CodemodeCallSetup,
    timeout_ms: int | None,
    max_output_tokens: int,
) -> Tree:
    from .codemode_docs import start_value

    return start_value(
        started_at=now,
        seed=seed,
        record=setup.record,
        timeout_ms=timeout_ms,
        max_output_tokens=max_output_tokens,
        # DE37 brings the durable store (``pi.codemode.store``).
        store={},
    )


def _declared(start: Mapping[str, Any]) -> list[DeclaredTool]:
    """The start's tools a script calls; the first tool of a script name
    two tools share, as ``ALL_TOOLS`` lists it."""

    declared: list[DeclaredTool] = []
    names: set[str] = set()
    for tool in script_tools(start):
        if tool["name"] in names or tool["jsName"] in names:
            continue
        names.update((tool["name"], tool["jsName"]))
        declared.append(DeclaredTool(tool["name"], tool["jsName"], tool["description"]))
    return declared


def _with_wall_seconds(limits: ScriptLimits, seconds: float) -> ScriptLimits:
    from dataclasses import replace

    return replace(limits, wall_seconds=seconds)


def _outcome_tree(outcome: Outcome) -> Tree:
    if outcome.ok:
        return {"ok": True, "value": outcome.value}
    return {"ok": False, "message": outcome.message}


def _outcome_of(name: str, structured: bool, result: NestedToolResult) -> Outcome:
    """What a script gets for a nested call (Pi ``outcomeOf``, DE35b's
    part): a tool with an output schema returns its structured value, also
    on an error result that carries one; any other tool its text; any other
    error raises with the tool's error text. DE37 completes the mapping
    (error properties, images)."""

    value = result.structured_content
    has_value = value is not NO_STRUCTURED_CONTENT
    if structured and has_value:
        return Outcome.of(value)
    if not result.is_error:
        return Outcome.of(None if structured else result.content)
    return Outcome.error(tool_error_text(name, result.content))


__all__ = [
    "DEADLINE_PASSED",
    "INTERRUPTED",
    "CodemodeCall",
    "CodemodeCallCancelled",
    "CodemodeCallSetup",
]
