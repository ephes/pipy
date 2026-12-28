"""One attempt of a durable codemode call: start pin, fingerprint gate,
journal pump and launch gate (DE35b), replay of the journal on a rerun,
the catch-up barrier and divergence (DE36a), release on a rerun (DE36b),
the end-too-early check and a sandbox ended from outside (DE36c).

Pi durable 1.5.0 (pin ``f9a26365``) ``codemode/codemode.ts``
``CodemodeCall``: ``execute``, ``decide``, ``diverge``, ``complete``,
``checkFingerprint``, ``onCall``, ``deliverReplayed``, ``onIdle``,
``release``, ``launchCovered``, ``launch``, ``callTool``, ``callGlobal``,
``pump`` and ``describe``, over the DE35a deterministic run
(``codemode/deterministic.py``).

- **The start is pinned.** The call's first commit writes ``start`` into
  ``pi.codemode.run`` (``codemode_docs.start_value``) unless it is there,
  with the conversation's ``pi.codemode.store`` values as that commit
  reads them (DE37a); the worker starts from exactly that record.
- **The store follows the receipt (DE37a).** A successful script's writes
  are stored with its result as ``pendingWrites``; the registration's
  receipt hook applies them (``codemode_docs.apply_store_writes``).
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
- **Declared host globals (DE38a1).** The start pins each global's
  declaration (``{name, spread}``), never its executor. A live call runs
  the executor the host has now, on a thread of its own, and journals the
  name, the positional arguments and the outcome before the result is
  delivered; a replay answers a journaled call from the journal without
  any executor. An executor that ends after the attempt stopped leaves no
  entry (a later attempt runs it again).
- **Paid model calls (DE38b5).** ``models.classify`` and
  ``models.generate_images`` are turned into calls of their hidden tools
  as the run reports them (``codemode_model_tools.as_tool_call``), so
  they are tool calls from there on: a row under the public name, a key
  ``c<id>``, replay by reattachment. At most four of them run at once per
  attempt (Pi ``modelSlot``); the others wait in issue order, and a waiter
  that gets its slot after the call stopped admits nothing.
- **The run's limits are pinned.** The start holds the effective deadline
  and the script limits; every attempt runs with those, whatever is
  configured now (DE36 decision 9).
- **Refusals before the worker.** A stored outcome is returned without a
  worker; another module version, a start written before DE36a or a passed
  deadline ends the call with a stored error.
- **Replay (DE36a).** A rerun with journal entries starts the worker from
  the pin, checks or records the fingerprint before anything is delivered,
  answers each journaled call as the first attempt answered it (a global
  from its recorded outcome, a tool call from the call admitted under its
  key, a refused one from its recorded refusal) and delivers the entries
  in journal order. Every count an earlier attempt recorded must match.
  Any difference ends the call with a stored divergence before the run is
  cancelled; nothing is admitted.
- **Release on a rerun (DE36b).** Calls the journal does not have are held
  until the replay caught up (its last replayed result acknowledged) or,
  without journal entries, until the first run's acknowledgement. Then
  every held call is checked in one read against the call an earlier
  attempt admitted under its key (Pi ``earlier``); the first mismatch
  diverges and nothing launches. Held calls that match launch with their
  key, so they reattach to the earlier call, and the rerun goes on live.
- **Ending too early (DE36c).** A rerun whose script ends within the
  replayed part, where an earlier attempt acknowledged that result or
  journaled a later call, diverges instead of storing its output.
- **A sandbox ended from outside (DE36c).** A worker a signal ended that
  the run did not send waits a bounded grace for the tool call's cancel
  event: a closing host stores nothing (a later attempt replays); a living
  one stores the worker's end as the script's outcome.

- **Parking (Pi 1.11).** A script that waits on nothing but nested calls that
  sleep or wait stops its worker and stores no outcome; the call waits for
  those calls, for the first to end, at most until its deadline. A wake is a
  rerun: calls that ended meanwhile are delivered first, in the order they
  ended.

The tool runs on its worker thread. The attempt runs on a private event
loop there (decision 9): the run's callbacks reach it with
``call_soon_threadsafe``, and the blocking task API (``api.commit``,
``nested_tools.execute``) runs in threads, so the attempt's own state is
touched only by that loop, as Pi's is by its one thread.
"""

from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import copy
import json
import math
import secrets
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, TypeVar, cast

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
from pipy_harness.native.codemode.declarations import (
    pending_namespace_of,
    to_codemode_identifier,
)
from pipy_harness.native.codemode.deterministic import (
    DeclaredTool,
    HostCall,
    Outcome,
    ScriptRun,
    start_script,
)
from pipy_harness.native.codemode.host_globals import (
    CodemodeGlobal,
    DeclaredGlobal,
    GlobalCall,
    executor_arguments,
)
from pipy_harness.native.codemode.outcome import (
    CPU_SECONDS_MAX,
    CallStatus,
    ErrorKind,
    ScriptError,
    ScriptLimits,
    ScriptOutcome,
    ToolCallRecord,
)
from pipy_harness.native.codemode.runtime import CodemodePaths
from pipy_harness.native.tools.base import NestedToolResult

from .codec import OwnedJson
from .codemode_discovery import (
    CODEMODE_INTERNAL_PREFIX,
    DiscoveryError,
    discover,
    script_tools,
)
from .codemode_docs import (
    CODEMODE_MODULE_VERSION,
    GLOBALS,
    JOURNAL_DOC,
    RUN_DOC,
    STORE_DOC,
    declared_globals,
    pending_writes,
    pinned_limits,
    stored_result,
)
from .codemode_model_tools import (
    GENERATE_IMAGES_TOOL,
    MAX_CONCURRENT_MODEL_CALLS,
    PUBLIC_NAMES,
    as_tool_call,
    count_images,
)
from .codemode_output import format_result, output_files
from .env.types import ExecutionEnv
from .tool_nested import (
    NestedCallRefused,
    NestedWaitCancelled,
    admitted_call,
    listed_call,
)

Tree = dict[str, Any]
T = TypeVar("T")

# Test seam: ``_observe(event, value)`` runs on the attempt's loop after
# each step: ``start`` (the pinned start), ``fingerprint``, ``call``,
# ``idle`` (``(seq, issued)``), ``launch`` (a call id), ``admission`` (a
# launched call's id once its admission passed), ``journal`` (the journal
# after a commit), ``delivered`` (``(seq, id)``), ``ended`` (the
# text of an outcome the call decided, when it decides it) and ``result``
# (the stored outcome, once it is committed) and ``foreign end`` (the signal
# that ended the worker from outside, when the grace starts) and ``park``
# (the :class:`ScriptPark` when it is decided).
_observe: Callable[[str, Any], None] | None = None

# How often the attempt looks at its tool call's cancel event.
_CANCEL_POLL_SECONDS = 0.02
# How long a run whose worker was ended from outside waits for the tool
# call's cancel event before the end is the script's outcome (decision 10).
_FOREIGN_END_GRACE_SECONDS = 2.0

DEADLINE_PASSED = "its deadline passed while it was not running."
LEGACY_START = "The script cannot resume: it was started by an earlier code mode."
DIVERGED = "The script took a different path when resumed after a restart: "
# DE36 decision 4: an unexpected error of an attempt is the call's result;
# the exception's own text is never stored or shown.
FAILED = "Code mode failed: an internal error ended the script."
# What a declared global's executor gives when it never started.
_NOT_STARTED: Any = object()
# Test seam (DE38a1): runs on a declared global's executor thread under the
# executor gate, after the stop check, right before the executor starts.
_before_executor: Callable[[], None] | None = None
# Pi ``ARGS_PREVIEW_CHARS``: arguments in a message are cut to this length.
PREVIEW_CHARS = 200
# Calls with cut text a result names (Pi ``MAX_TRUNCATION_EXAMPLES``), and
# the length of a notice and of its spill path. Pi allows 2,048 characters
# each; native's diagnostics share a smaller budget with the output.
TRUNCATION_EXAMPLES = 5
TRUNCATION_CHARS = 1024
# Pi's cut of a call row's error text (decision 8).
ERROR_CHARS = 500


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
    # The tool call's ID: its nested calls are ``<call_id>/<key>``.
    call_id: str
    # ``nested_tools.stop(event)``: sets a call signal under the lock that
    # admits nested calls (DE36 decision 4 (a)).
    stop: Callable[[threading.Event], None] = threading.Event.set
    # Fails the session with an error of the closing commit (decision 4).
    fail: Callable[[BaseException], None] | None = None
    # The call's environment: the output files are written there (DE37c).
    env: ExecutionEnv | None = None
    # The host's declared globals (DE38a1): a first attempt pins their
    # declarations; a live call runs the executor of its name.
    globals: Sequence[CodemodeGlobal] = ()
    # What a first attempt pins when it is not ``globals``' declarations:
    # the tool's, with the paid calls that have no executor (DE38b5).
    declared: Sequence[DeclaredGlobal] | None = None
    # Blocking: ``nested_tools.parked(ids, signal)``: whether every one of the
    # nested calls sleeps or waits. Without it the call never parks.
    parked: Callable[[list[int], threading.Event], bool] | None = None


@dataclass(frozen=True, slots=True)
class ScriptPark:
    """What an attempt returns instead of an outcome: its script waits on
    nothing but the parked nested calls ``on`` (Pi's ``wait`` park with policy
    ``any``), at most until ``deadline``."""

    on: tuple[int, ...]
    deadline: int | None


@dataclass(slots=True)
class _Finished:
    id: int
    at: int
    outcome: Outcome
    global_: Tree | None
    # A tool call refused by its arguments alone: the tool and the text.
    refusal: Tree | None = None


class CodemodeCall:
    """One execution of the durable codemode tool (Pi ``CodemodeCall``): a
    first attempt, or a rerun that replays the journal (DE36a) and releases
    its held calls once it caught up (DE36b)."""

    def __init__(self, setup: CodemodeCallSetup) -> None:
        self._setup = setup
        self._loop: asyncio.AbstractEventLoop | None = None
        self._run: ScriptRun | None = None
        self._start: Tree = {}
        self._journal_length = 0
        self._released = False
        # A rerun's release reads the held calls' keys first (DE36b).
        self._releasing = False
        self._durable_issued = 0
        self._issued = 0
        self._held: list[HostCall] = []
        self._waiting: list[HostCall] = []
        self._queue: list[_Finished] = []
        self._acks: dict[int, int] = {}
        self._committing = False
        self._ended: Tree | None = None
        self._failure: BaseException | None = None
        # The closing commit (decision 4 (d)): what it stored, or why it
        # could not store; the admissions and the pump commit it waits for.
        self._decided: Tree | None = None
        self._fatal: BaseException | None = None
        self._admissions: list[asyncio.Future[None]] = []
        self._in_flight: asyncio.Future[None] | None = None
        # The rerun (DE36 decision 1): the journal as found, each id's
        # position, the next entry to deliver and the outcomes ready.
        self._rerun = False
        self._replaying = False
        self._replayed: list[Tree] = []
        self._replay_index: dict[int, int] = {}
        self._next_replayed = 0
        self._ready: dict[int, Outcome] = {}
        self._first_issued: int | None = None
        # Opened by the fingerprint check; a rerun's events wait for it.
        self._gate_open = False
        self._before_gate: list[Callable[[], None]] = []
        # The idles a rerun handled, by ``seq``: the run's outcome lists
        # them all, also those it never dispatched.
        self._idles_heard: set[int] = set()
        self._calls_heard: set[int] = set()
        # ``details.calls`` (decision 8): a row per tool call, by id, and
        # when each was started or its keyed call began (monotonic s).
        self._rows: dict[int, Tree] = {}
        # What each schema-less call with cut text says about the cut (Pi
        # ``noteTruncation``): the script gets only the kept text.
        self._truncated: dict[int, str] = {}
        self._row_clock: dict[int, float] = {}
        # Images each ``models.generate_images`` call returned, by call id
        # (Pi ``generatedImages``, ``countImages``; DE38b6), from its live
        # or its replayed result, so a rerun counts each call once.
        self._generated: dict[int, int] = {}
        # Set when the call ends: waits for nested calls stop, and calls not
        # admitted yet are not admitted.
        self._stop = threading.Event()
        # The park (Pi ``checkPark``): the task of each launched nested call
        # the script waits for, by call id; the last idle's ``seq``; whether
        # a watch of those calls runs and must look again; the park decided.
        self._outstanding: dict[int, int] = {}
        self._idle_seq = -1
        self._watching = False
        self._look_again = False
        self._park: ScriptPark | None = None
        # Held while the stop is set and while a declared global's executor
        # is let start (DE38a1, review round 2): an executor starts before
        # the stop or never.
        self._executor_gate = threading.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()
        # Paid model calls running, and those waiting for a slot in issue
        # order (Pi ``modelCalls``, ``modelWaiters``; DE38b5): a waiter's
        # future is ``True`` when a running call handed it its slot,
        # ``False`` when the call stopped.
        self._model_calls = 0
        self._model_waiters: collections.deque[asyncio.Future[bool]] = (
            collections.deque()
        )
        # Paid calls hand over one at a time, each until its admission has
        # passed, in slot order (asyncio's lock is first come, first served),
        # so a slower handoff thread is never overtaken (review round 1).
        self._model_turn = asyncio.Lock()

    # -- the blocking task API, from the loop ------------------------------------

    async def _commit(self, change: Callable[[Any], Awaitable[Any]]) -> Any:
        return await _in_thread(self._setup.commit, change)

    # -- the call ------------------------------------------------------------------

    async def execute(
        self, code: str, *, timeout_ms: int | None, max_output_tokens: int
    ) -> Tree | ScriptPark:
        """Run the call's attempt; its stored outcome, or its park."""

        self._loop = asyncio.get_running_loop()
        now, seed = _now(), secrets.randbits(32)

        async def pin(tx: Any) -> Tree:
            run = await tx.doc(RUN_DOC)
            state = run.snapshot().thaw()
            if "result" in state:
                return {"done": state["result"]}
            rerun = "start" in state
            if not rerun:
                # The store as this commit reads it is the start's (DE37a).
                store = await tx.peek_doc(STORE_DOC)
                run["start"] = _start_of(
                    now,
                    seed,
                    self._setup,
                    timeout_ms,
                    max_output_tokens,
                    {} if store is None else store.thaw()["values"],
                )
            journal = await tx.doc(JOURNAL_DOC)
            return {
                "start": run.snapshot().thaw()["start"],
                "journal": journal.snapshot().thaw(),
                "rerun": rerun,
            }

        found = cast(Tree, await self._commit(pin))
        if "done" in found:
            return cast(Tree, found["done"])
        self._found(found)
        if self._start.get("version") != CODEMODE_MODULE_VERSION:
            return await self._decide(
                stored_result(
                    "The script cannot resume: it started under code mode "
                    f"version {self._start.get('version')}, this is "
                    f"{CODEMODE_MODULE_VERSION}.",
                    True,
                )
            )
        limits = pinned_limits(self._start)
        if limits is None:
            # Written before DE36a: what its deliveries were computed under
            # is not known, so it is not replayed (decision 9).
            return await self._decide(stored_result(LEGACY_START, True))
        deadline = self._start["deadline"]
        remaining = None if deadline is None else deadline - _now()
        if remaining is not None and remaining <= 0:
            return await self._timed_out()
        return await self._run_script(code, run_limits(limits, remaining))

    async def _timed_out(self) -> Tree:
        """End a call whose deadline passed while no worker ran with the
        timeout, as the script's own failure (Pi ``timedOut``): the calls it
        made are listed from their stored results, as a failed script lists
        them (their effects are not undone). No worker starts and nothing
        runs again; a call without a result is ``cancelled``. A call refused
        for its arguments alone has no nested call and is not listed: its
        journal entry keeps no arguments to show. Every key an
        attempt admitted is at most the last recorded count, and all are
        read at one point, so the list is a state that existed."""

        prefix = self._setup.call_id

        async def read(tx: Any) -> list[Any]:
            return [
                (call_id, await listed_call(tx, f"c{call_id}", f"{prefix}/c{call_id}"))
                for call_id in range(1, self._durable_issued + 1)
            ]

        for call_id, found in cast(list[Any], await self._commit(read)):
            if found is None:
                continue
            name, arguments, result = found
            call = HostCall(call_id, "tool", name, arguments)
            self._row(call)
            if result is not None:
                self._returned(call, result)
        return await self._complete(
            ScriptOutcome(ScriptError(ErrorKind.TIMEOUT, DEADLINE_PASSED))
        )

    def _found(self, found: Tree) -> None:
        """Take the pinned start and the journal as the first commit found
        them (Pi ``execute``)."""

        self._start = found["start"]
        self._rerun = found["rerun"] is True
        if not self._rerun:
            _seen("start", copy.deepcopy(self._start))
        journal = found["journal"]
        self._replayed = list(journal.get("entries", []))
        self._replay_index = {
            entry["id"]: index for index, entry in enumerate(self._replayed)
        }
        self._journal_length = len(self._replayed)
        self._replaying = bool(self._replayed)
        self._first_issued = journal.get("firstIssued")
        self._durable_issued = max(
            [self._first_issued or 0]
            + [entry.get("issuedAfter", 0) for entry in self._replayed]
        )

    async def _run_script(self, code: str, limits: ScriptLimits) -> Tree | ScriptPark:
        setup, start = self._setup, self._start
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
            globals=declared_globals(start),
            pending=start.get("pendingNamespaces", ()),
            store_texts=start["store"],
            limits=limits,
            paths=setup.paths,
            on_started=lambda fingerprint: soon(self._on_started, fingerprint),
            on_call=lambda call: soon(self._on_call, call),
            on_idle=lambda seq, issued: soon(self._on_idle, seq, issued),
            # The I/O thread stops admissions when it decides the run is
            # over, before anything sees ``finished`` (decision 4 (b)).
            on_finished=self._halt,
        )
        watcher = asyncio.create_task(self._watch_cancel())
        try:
            outcome = await asyncio.wrap_future(self._run.outcome)
        finally:
            self._halt()
            watcher.cancel()
            await self._settle_tasks()
        decided = await self._decided_so_far()
        if decided is not None:
            return decided
        if self._park is not None and not setup.cancel.is_set():
            return self._park
        if setup.cancel.is_set() or await self._host_went_away(outcome):
            raise CodemodeCallCancelled("The codemode call was stopped")
        if self._rerun:
            ended = await self._rerun_ended(outcome)
            if ended is not None:
                return ended
        return await self._complete(outcome)

    async def _decided_so_far(self) -> Tree | None:
        """What the attempt decided while its run went on: the stored
        outcome, the error result of a failure (decision 4), or ``None``.
        Raises when the closing commit could not store, or when the host is
        closing while the attempt failed (nothing stored, DE35 decision 28)."""

        if self._fatal is not None:
            raise self._fatal
        if self._decided is not None:
            return self._decided
        if self._failure is not None:
            if self._setup.cancel.is_set():
                raise self._failure
            return await self._decide(stored_result(FAILED, True))
        return None

    async def _host_went_away(self, outcome: ScriptOutcome) -> bool:
        """Whether a worker ended from outside was ended by a host that is
        closing (decision 10): the tool call's cancel event fires within
        :data:`_FOREIGN_END_GRACE_SECONDS`. Then nothing is stored and a
        later attempt replays (DE35 decision 28); otherwise the host lives
        on and the worker's end is the script's outcome."""

        if outcome.killed_by is None:
            return False
        _seen("foreign end", outcome.killed_by)
        return await _in_thread(self._setup.cancel.wait, _FOREIGN_END_GRACE_SECONDS)

    async def _rerun_ended(self, outcome: ScriptOutcome) -> Tree | None:
        """What a rerun decides when its run has ended, before the run's own
        outcome is stored: the fingerprint first when no check ran
        (decision 9), then the barrier over every idle the run reported,
        also those handled only now; the counts it acknowledged are stored
        before the outcome (review round 1)."""

        if not self._gate_open:
            recorded = self._start.get("fingerprint")
            if (
                recorded is not None
                and outcome.fingerprint is not None
                and outcome.fingerprint != recorded
            ):
                # The run's outcome is dropped.
                text = _fingerprint_changed(recorded, outcome.fingerprint)
                _seen("ended", text)
                return await self._decide(stored_result(text, True))
            self._gate_open = True
            waiting = self._before_gate
            self._before_gate = []
            for event in waiting:
                event()
        # What the run reported but never dispatched (it timed out or failed
        # first) is checked too (review rounds 2 and 4): the same handlers,
        # once per call and idle.
        for call in outcome.issued:
            self._on_call(call)
        for seq, issued in outcome.idles:
            self._on_idle(seq, issued)
        await self._settle_tasks()
        decided = await self._decided_so_far()
        if decided is not None:
            return decided
        early = self._ended_early(outcome)
        if early is not None:
            self._diverge(early)
            await self._settle_tasks()
            return await self._decided_so_far()
        try:
            await self._record_counts()
        except Exception as error:  # noqa: BLE001 - decided as an unexpected error
            self._fail(error)
            return await self._decided_so_far()
        return None

    def _ended_early(self, outcome: ScriptOutcome) -> str | None:
        """Pi's ``during`` check (decision 8): a script that ended while it
        processed a replayed result (0: its first run) went another way when
        an earlier attempt had acknowledged that result, or had journaled a
        call it never made."""

        during = outcome.during
        if during is None or during.seq > len(self._replayed):
            return None
        went_on = self._recorded(during.seq) is not None or any(
            entry["id"] > during.issued for entry in self._replayed[during.seq :]
        )
        if not went_on:
            return None
        return f"it ended after result {during.seq}, where it went on before"

    async def _record_counts(self) -> None:
        """Store the counts a replay acknowledged that no earlier attempt
        recorded, also after the run ended (decision 3; review rounds 1
        and 3)."""

        if self._ended is not None or self._failure is not None:
            return
        missing = [
            (seq, issued)
            for seq, issued in sorted(self._acks.items())
            if seq <= len(self._replayed) and self._recorded(seq) is None
        ]
        self._acks.clear()
        if missing:
            committed = await self._commit(_journal_change(missing, []))
            _seen("journal", committed)

    def _recorded(self, seq: int) -> int | None:
        """The count an earlier attempt recorded after result ``seq``."""

        if seq == 0:
            return self._first_issued
        return cast(int | None, self._replayed[seq - 1].get("issuedAfter"))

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
        self._halt()
        if self._run is not None:
            self._run.cancel()

    def _halt(self) -> None:
        """Set the stop under the nested calls' admission lock (decision 4
        (a)); from any thread."""

        with self._executor_gate:
            if not self._stop.is_set():
                self._setup.stop(self._stop)
        loop = self._loop
        if loop is not None and self._model_waiters:
            try:
                loop.call_soon_threadsafe(self._wake_model_waiters)
            except RuntimeError:
                pass  # the attempt is over; no waiter is left

    @property
    def _stopped(self) -> bool:
        return (
            self._ended is not None
            or self._failure is not None
            or self._stop.is_set()
            or (self._run is not None and self._run.finished)
        )

    def _fail(self, error: BaseException) -> None:
        """An unexpected error: the call ends with :data:`FAILED` stored in
        the closing commit, unless the host is closing (decision 4). Once an
        outcome is decided, its closing commit reports its own failure."""

        if self._failure is not None or self._ended is not None:
            return
        self._failure = error
        self._halt()
        if self._run is not None:
            # The error's text may be private: the run gets a fixed one.
            self._run.cancel("the codemode call failed")

    def _end(self, text: str, reason: str) -> None:
        """End the call with the error ``text``: stored first, then the run
        is cancelled with ``reason``, which the script cannot catch (Pi
        ``diverge``; DE36 decision 4). Nothing is delivered, launched or
        journaled from here on."""

        if self._ended is not None or self._failure is not None:
            return
        ended = stored_result(text, True)
        self._ended = ended
        self._halt()
        _seen("ended", text)

        async def store() -> None:
            try:
                await self._decide(ended)
            except BaseException as error:  # noqa: BLE001 - raised by execute
                self._fatal = error
            if self._run is not None:
                self._run.cancel(reason)

        self._spawn(store())

    def _diverge(self, message: str) -> None:
        self._end(DIVERGED + message, message)

    async def _decide(self, decided: Tree, pending: Tree | None = None) -> Tree:
        """Store an outcome the call decided, once (Pi ``decide``), in the
        attempt's closing commit (decision 4 (c), (d)): after every launched
        call passed its admission and the pump's commit in flight landed,
        and together with the end of every live nested child of the call.
        ``pending`` is a successful script's store writes, stored with it as
        ``pendingWrites`` for the receipt to apply (DE37 decision 3).
        A cancellation of that commit, or a host that is closing, stores
        nothing (``CodemodeCallCancelled``); any other failure fails the
        session, so nothing waits on a live child."""

        from . import tool_nested

        await self._quiesce()
        # Every stored outcome lists the calls made so far (decision 8);
        # the script's own outcome brings its own (``_complete``).
        if "details" not in decided:
            decided = {**decided, "details": self._final_details()}

        async def close(tx: Any) -> Tree:
            run = await tx.doc(RUN_DOC)
            if "result" not in run:
                run["result"] = decided
                if pending is not None:
                    run["pendingWrites"] = pending
            caller = await tx._tx.task(tx._task_id)
            await tool_nested.end_nested(
                tx, caller.to_tree(), restart=False, keep_slept=True
            )
            return cast(Tree, run.snapshot().thaw()["result"])

        try:
            result = cast(Tree, await self._commit(close))
        except BaseException as error:
            if _cancelled(error):
                raise CodemodeCallCancelled("The codemode call was stopped") from None
            if self._setup.fail is not None:
                self._setup.fail(error)
            raise
        self._decided = result
        _seen("result", result)
        return result

    async def _quiesce(self) -> None:
        """Wait until every launched call passed its admission and the
        pump's commit in flight landed or failed (decision 4 (c))."""

        while True:
            waits = [f for f in self._admissions if not f.done()]
            if self._in_flight is not None and not self._in_flight.done():
                waits.append(self._in_flight)
            if not waits:
                return
            await asyncio.wait(waits)

    async def _complete(self, outcome: ScriptOutcome) -> Tree:
        """The script's own outcome in Pi's layout (DE37c), its files
        written before it is stored, stored once (Pi ``complete``) with a
        successful script's store writes as pending (DE37a). As Pi's
        ``complete``, the call rows (``details.calls``, DE37b) are taken
        once and are both the failure's call summary and the stored
        ``details``, with ``fullOutputPath`` when the output was cut."""

        await self._quiesce()
        details = self._final_details()
        setup, start = self._setup, self._start
        formatted = await _in_thread(
            format_result,
            outcome,
            generated_images=sum(self._generated.values()),
            wall_ms=_now() - start["startedAt"],
            max_output_tokens=start["maxOutputTokens"],
            calls=[
                ToolCallRecord(row["name"], CallStatus(row["status"]))
                for row in details["calls"]
            ],
            write=output_files(setup.env, setup.commit, setup.cancel),
        )
        if formatted.full_output_path is not None:
            details["fullOutputPath"] = formatted.full_output_path
        stored: Tree = {
            "output": formatted.content,
            "isError": not outcome.ok,
            "details": details,
        }
        if self._truncated:
            stored["diagnostics"] = _truncations(self._truncated)
        return await self._decide(
            stored, pending_writes(outcome.store_writes) if outcome.ok else None
        )

    # -- the run's callbacks, on the loop ---------------------------------------------

    def _on_started(self, fingerprint: str) -> None:
        self._spawn(self._check_fingerprint(fingerprint))

    async def _check_fingerprint(self, fingerprint: str) -> None:
        """Check a recorded fingerprint, or record a missing one, before
        anything is admitted or delivered (Pi ``checkFingerprint``)."""

        if self._stopped:
            return
        recorded = self._start.get("fingerprint")
        if recorded is not None:
            if recorded != fingerprint:
                self._end(
                    _fingerprint_changed(recorded, fingerprint),
                    "Sandbox fingerprint changed",
                )
                return
        else:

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
        self._open_gate()

    def _open_gate(self) -> None:
        """Nothing was delivered before the gate: a first attempt releases
        its calls, a rerun handles what its run reported meanwhile and
        replays."""

        if self._stopped:
            return
        self._gate_open = True
        if not self._rerun:
            self._release()
            return
        waiting = self._before_gate
        self._before_gate = []
        for event in waiting:
            event()
        self._deliver_replayed()

    def _on_call(self, reported: HostCall) -> None:
        # A paid global is the call of its hidden tool before anything
        # else sees it (Pi ``asToolCall``, DE38b5).
        call = as_tool_call(reported)
        # Its row first: a call handed over after the stop is listed too.
        self._row(call)
        if self._ended is not None or self._failure is not None:
            return
        # A rerun checks every call its run reported against the journal,
        # also one handled after the run ended; nothing is delivered or run
        # then (review round 4).
        if not self._rerun and self._stopped:
            return
        if self._rerun and not self._gate_open:
            self._before_gate.append(lambda: self._on_call(call))
            return
        if call.id in self._calls_heard:
            return
        self._calls_heard.add(call.id)
        _seen("call", call)
        self._issued = max(self._issued, call.id)
        index = self._replay_index.get(call.id) if self._replaying else None
        if index is not None:
            self._replay_call(call, self._replayed[index])
        elif self._stopped:
            return
        elif self._released:
            self._waiting.append(call)
            self._launch_covered()
        else:
            self._held.append(call)

    def _on_idle(self, seq: int, issued: int) -> None:
        if self._ended is not None or self._failure is not None:
            return
        # A rerun checks every idle its run reported, also one handled
        # after the run ended: the run reads the next replayed result
        # before the attempt hears of the idle (review round 1).
        if not self._rerun and self._stopped:
            return
        if self._rerun and not self._gate_open:
            self._before_gate.append(lambda: self._on_idle(seq, issued))
            return
        if seq in self._idles_heard:
            return
        self._idles_heard.add(seq)
        self._idle_seq = seq
        _seen("idle", (seq, issued))
        if not self._barrier_holds(seq, issued):
            return
        self._acks[seq] = issued
        if self._stopped:
            # The run ended: its counts are stored before its outcome, and
            # a replay that passed its journal decides as it would live
            # (review round 4).
            if self._replaying:
                self._caught_up(seq, issued)
            return
        if not self._replaying:
            self._live_idle(seq)
            return
        self._caught_up(seq, issued)

    def _live_idle(self, seq: int) -> None:
        """An acknowledgement while the call runs live (Pi ``onIdle``)."""

        # A rerun without journal entries: every call an earlier attempt
        # could have admitted is made by now (decision 7).
        if seq == 0 and self._rerun:
            self._release()
        # Committed at once when the script has processed everything
        # delivered; otherwise with the next commit.
        if seq == self._journal_length:
            self._spawn(self._pump())

    def _barrier_holds(self, seq: int, issued: int) -> bool:
        """The barrier (decision 3): a count an earlier attempt recorded
        must match, or the call diverges; a missing one is recorded with
        the next commit."""

        if not self._rerun or seq > len(self._replayed):
            return True
        recorded = self._recorded(seq)
        if recorded is None or recorded == issued:
            return True
        self._diverge(
            f"its first run made {issued} calls, where it had made {recorded}"
            if seq == 0
            else f"after result {seq} it had made {issued} calls, "
            f"where it had made {recorded}"
        )
        return False

    def _caught_up(self, seq: int, issued: int) -> None:
        """A replaying run waits: when it processed everything delivered, the
        next entry's call must have been made, and after the last entry the
        journal is passed (Pi ``onIdle``)."""

        if seq != self._next_replayed:
            return
        if seq < len(self._replayed):
            following = self._replayed[seq]["id"]
            if following > issued:
                self._diverge(
                    f"it waits without making call {following}, which it made before"
                )
            return
        # The last replayed result is acknowledged: the counts it recorded
        # are committed, and the call goes on live (decision 7).
        self._replaying = False
        self._spawn(self._pump())
        self._release()

    # -- replay, on the loop ------------------------------------------------------------

    def _replay_call(self, call: HostCall, entry: Tree) -> None:
        """Answer a journaled call as the first attempt answered it (Pi
        ``onCall`` while replaying; decisions 2 and 5)."""

        global_ = entry.get("global")
        if global_ is not None:
            if (
                call.target != "global"
                or call.name != global_["name"]
                or not _same_global_arguments(call.args, global_)
            ):
                self._diverge(
                    f"call {call.id} is {describe(call)}, "
                    f"but was a call to {global_['name']}"
                )
                return
            self._ready[call.id] = _outcome_from(global_["outcome"])
            self._deliver_replayed()
            return
        if call.target != "tool":
            self._diverge(f"call {call.id} is {describe(call)}, but was a tool call")
            return
        if "refusal" in entry:
            # Journaled only when the attempt refused the call itself and
            # admitted nothing: there is no key to read, and reading one
            # would create its document (review round 7).
            self._replay_refusal(call, entry)
            return
        self._spawn(self._replay_tool(call, entry))

    async def _replay_tool(self, call: HostCall, entry: Tree) -> None:
        """A journaled tool call: the key is read first; only a key admitted
        with this tool and these arguments is reattached, which returns its
        stored result without running the tool again (decision 2)."""

        key = f"c{call.id}"
        self._timed(call.id)

        async def read(tx: Any) -> Tree | None:
            return await admitted_call(tx, key, f"{self._setup.call_id}/{key}")

        try:
            admitted = cast(Tree | None, await self._commit(read))
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            if self._ended is None:
                self._fail(error)
            return
        if self._ended is not None or self._failure is not None:
            return
        # Checked also when the run ended meanwhile (review round 4); only
        # the reattachment and the delivery stop with the run.
        if admitted is None:
            self._replay_refusal(call, entry)
            return
        differs = _admitted_differs(call, admitted)
        if differs is not None:
            self._diverge(differs)
            return
        if not self._stopped:
            await self._reattach(call, key)

    def _replay_refusal(self, call: HostCall, entry: Tree) -> None:
        """A journaled tool call without a key: only a refusal of the same
        tool's arguments is answered again, with the recorded text."""

        refusal = entry.get("refusal")
        if refusal is None:
            self._diverge(
                f"call {call.id} is {describe(call)}, but no call was admitted for it"
            )
        elif call.name != refusal["name"] or _argument_refusal(call.args) is None:
            self._diverge(
                f"call {call.id} is {describe(call)}, but was "
                f"tools.{refusal['name']}(...) with arguments that were refused"
            )
        else:
            # The text the script caught before, not a recomputed one.
            self._finish_row(call.id, refusal["text"])
            self._ready[call.id] = self._refused(call.name, refusal["text"])
            self._deliver_replayed()

    async def _reattach(self, call: HostCall, key: str) -> None:
        """The stored result of the call admitted under ``key``."""

        paid = call.name in PUBLIC_NAMES
        try:
            if paid:
                # A paid call holds a slot also while it reattaches (DE38
                # decision 7, Pi ``callTool`` on replay).
                await self._model_slot()
            try:
                result: NestedToolResult = await _in_thread(
                    self._setup.execute,
                    call.name,
                    call.args,
                    key=key,
                    # Only the host's stop ends the wait: a journaled key's
                    # call has finished (or is held), so its answer comes at
                    # once, and a refusal is never lost to the attempt's own
                    # stop (review round 5).
                    signal=self._setup.cancel,
                    # Never admits: a key gone since the read is refused.
                    reattach=True,
                )
            finally:
                if paid:
                    self._release_model_slot()
        except NestedWaitCancelled:
            return  # the host is closing; nothing is decided
        except NestedCallRefused as error:
            self._diverge(f"call {call.id} is {describe(call)}: {error}")
            return
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            if self._ended is None:
                self._fail(error)
            return
        outcome = self._returned(call, result)
        if self._stopped:
            return
        self._ready[call.id] = outcome
        self._deliver_replayed()

    def _returned(self, call: HostCall, result: NestedToolResult) -> Outcome:
        """A keyed call's result, live or replayed: its row is finished, a
        generated image count kept (Pi ``callTool``), its outcome made."""

        if call.name == GENERATE_IMAGES_TOOL:
            self._generated[call.id] = count_images(result.structured_content)
        structured = self._structured(call.name) or result.structured
        outcome = _outcome_of(call.name, structured, result)
        self._finish_row(
            call.id,
            _row_error(call.name, structured, result, outcome),
            failed=result.is_error,
            duration_ms=result.duration_ms,
        )
        if result.subject is not None and call.id in self._rows:
            # Whole, where the row's arguments are cut (Pi 1.11).
            self._rows[call.id]["subject"] = dict(result.subject)
        if not structured and result.truncated is not None:
            self._truncated[call.id] = _truncation(call.name, result)
        return outcome

    def _deliver_replayed(self) -> None:
        """Deliver journaled results in journal order, each once the run has
        issued its call and its outcome is ready (Pi ``deliverReplayed``)."""

        run = self._run
        while self._next_replayed < len(self._replayed) and not self._stopped:
            entry = self._replayed[self._next_replayed]
            outcome = self._ready.get(entry["id"])
            if run is None or entry["id"] > self._issued or outcome is None:
                return
            del self._ready[entry["id"]]
            self._next_replayed += 1
            try:
                run.deliver(self._next_replayed, entry["at"], entry["id"], outcome)
            except ValueError as error:
                self._fail(error)
                return
            _seen("delivered", (self._next_replayed, entry["id"]))

    def _release(self) -> None:
        """Let the held calls launch, and later live calls, each once its
        count is committed (Pi ``release``). A rerun checks its held calls
        against the earlier attempt's first (decision 6)."""

        if self._stopped or self._released or self._releasing:
            return
        if self._rerun:
            self._releasing = True
            self._spawn(self._release_rerun())
            return
        self._released = True
        self._waiting.extend(self._held)
        self._held.clear()
        self._launch_covered()

    async def _release_rerun(self) -> None:
        """The rerun's counts matched every recorded one, so it has made
        every call an earlier attempt could have admitted: each held call,
        whatever its target, is checked in one read against the call
        admitted under its key (Pi ``earlier``), in call-id order, and the
        first mismatch diverges before any launch. Calls made while the
        read runs are new."""

        if self._stopped:
            # The run ended between the release and this task (review
            # round 1): nothing is read, nothing is released.
            return
        calls = sorted(self._held, key=lambda call: call.id)
        self._held.clear()
        prefix = self._setup.call_id

        async def read(tx: Any) -> list[Tree | None]:
            return [
                await admitted_call(
                    tx, f"c{call.id}", f"{prefix}/c{call.id}", settled=False
                )
                for call in calls
            ]

        try:
            found = cast(list[Tree | None], await self._commit(read))
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            # A read that fails after the run ended does not replace the
            # run's outcome: nothing was released.
            if not self._stopped:
                self._fail(error)
            return
        if self._stopped:
            return
        ended: list[tuple[float, HostCall]] = []
        launched: list[HostCall] = []
        for call, admitted in zip(calls, found, strict=True):
            differs = None if admitted is None else _admitted_differs(call, admitted)
            if differs is not None:
                self._diverge(differs)
                return
            at = None if admitted is None else admitted["endedAt"]
            if at is None:
                launched.append(call)
            else:
                ended.append((at, call))
        ended.sort(key=lambda each: (each[0], each[1].id))
        if not await self._deliver_ended([call for _, call in ended]):
            return
        self._released = True
        self._waiting.extend(launched + sorted(self._held, key=lambda call: call.id))
        self._held.clear()
        self._launch_covered()

    async def _deliver_ended(self, calls: list[HostCall]) -> bool:
        """Journal and deliver the held calls whose nested call ended while no
        script ran, as one batch in the order they ended: no script saw them
        yet, so this order is their first (Pi ``deliverEnded``)."""

        batch: list[_Finished] = []
        for call in calls:
            finished = await self._live_result(call)
            if finished is None:
                return False
            batch.append(finished)
        if batch:
            now = _now()
            self._queue.extend(replace(each, at=now) for each in batch)
            self._spawn(self._pump())
        return True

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

        finished = await self._live_result(call)
        if finished is not None:
            self._queue.append(finished)
            self._spawn(self._pump())

    async def _live_result(self, call: HostCall) -> _Finished | None:
        """What a live call came to; ``None`` when nothing may be delivered:
        the attempt stopped, or the call ended it."""

        global_: Tree | None = None
        refusal: Tree | None = None
        self._timed(call.id)
        try:
            if call.target == "tool":
                outcome, refusal = await self._call_tool(call)
            else:
                outcome, global_ = await self._call_global(call)
        except NestedWaitCancelled:
            return None  # the call ended meanwhile
        except NestedCallRefused as error:
            # A key an earlier attempt admitted as another call: this
            # attempt took another path (Pi ``launch``).
            if not self._stopped:
                self._diverge(f"call {call.id} is {describe(call)}: {error}")
            return None
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            if not self._stopped:
                self._fail(error)
            return None
        # A result after the outcome is decided has nowhere to go.
        if self._stopped:
            return None
        return _Finished(call.id, _now(), outcome, global_, refusal)

    async def _call_tool(self, call: HostCall) -> tuple[Outcome, Tree | None]:
        """The call's outcome and, for a call refused by its arguments
        alone, the refusal its journal entry records (decision 2)."""

        refusal = _argument_refusal(call.args)
        if refusal is not None:
            # Refused before anything is admitted, by the arguments alone:
            # the script's call fails and the call goes on. A refusal
            # ``execute`` raises (a key admitted with another tool or other
            # arguments) depends on stored state and ends the call.
            self._finish_row(call.id, refusal)
            return self._refused(call.name, refusal), {
                "name": call.name,
                "text": refusal,
            }
        if self._stopped:
            # Nothing launches after the stop (decision 4 (a)).
            raise NestedWaitCancelled(f"Nested call c{call.id}")
        paid = call.name in PUBLIC_NAMES
        if paid:
            # Rechecks the stop once it has its slot (DE38b5).
            await self._model_slot()
        try:
            result = await self._admitted_call(call, paid)
        finally:
            self._outstanding.pop(call.id, None)
            if paid:
                self._release_model_slot()
        return self._returned(call, result), None

    async def _admitted_call(self, call: HostCall, paid: bool) -> NestedToolResult:
        """Hand a launched call to ``execute`` with the attempt's stop as its
        signal; its admission counts for the closing commit (decision 4
        (c)). A paid call's admission commit admits nothing once the stop
        is set (DE38 decision 7), and paid calls are admitted in slot order;
        any other call handed over before the stop is admitted and ended in
        the closing commit (decision 4)."""

        loop = asyncio.get_running_loop()
        admission: asyncio.Future[None] = loop.create_future()
        self._admissions.append(admission)

        def passed() -> None:
            _resolve(admission)
            _seen("admission", call.id)

        def admitted() -> None:
            try:
                loop.call_soon_threadsafe(passed)
            except RuntimeError:
                pass  # the attempt is over

        def waits(task_id: int) -> None:
            try:
                loop.call_soon_threadsafe(self._waits_for, call.id, task_id)
            except RuntimeError:
                pass  # the attempt is over

        run = _in_thread(
            self._setup.execute,
            call.name,
            call.args,
            key=f"c{call.id}",
            signal=self._stop,
            admitted=admitted,
            unstarted=admitted,
            leaf=paid,
            waits=waits,
            namespace=self._late_namespace(call.name),
        )
        if not paid:
            return await run
        handed: asyncio.Future[NestedToolResult] | None = None
        try:
            async with self._model_turn:
                handed = asyncio.ensure_future(run)
                await asyncio.wait(
                    (admission, handed), return_when=asyncio.FIRST_COMPLETED
                )
        except BaseException:
            if handed is None:
                run.close()  # never handed over: nothing to wait for
                _resolve(admission)
            else:
                handed.cancel()
            raise
        return await handed

    # -- the park (Pi 1.11) ----------------------------------------------------------

    def _waits_for(self, call_id: int, task_id: int) -> None:
        self._outstanding[call_id] = task_id
        self._check_park()

    def _may_park(self) -> bool:
        """The park rule's part about the script and its run (Pi ``mayPark``):
        the script processed everything delivered and waits, nothing is being
        journaled or handed over, and every call it made and has no result of
        is an admitted nested call. A global, a model call waiting for its
        slot or a call not admitted yet keeps the script running."""

        return (
            self._setup.parked is not None
            and not self._stopped
            and not self._setup.cancel.is_set()
            and self._released
            and not self._replaying
            and self._idle_seq == self._journal_length
            and not self._committing
            and not self._queue
            and not self._acks
            and bool(self._outstanding)
            and len(self._outstanding) == self._issued - self._journal_length
        )

    def _check_park(self) -> None:
        """Watch the nested calls once the script waits on nothing else; called
        after every change the rule reads (Pi ``checkPark``)."""

        self._look_again = True
        if not self._watching and self._may_park():
            self._watching = True
            self._spawn(self._watch_parked())

    async def _watch_parked(self) -> None:
        """Park once every nested call the script waits for sleeps or waits:
        nothing can happen until one of them changes. The run ends without an
        outcome; the wake replays it. A nested call that wakes or ends after
        the last look ends the wait at once, and the next attempt reads it by
        its key."""

        assert self._setup.parked is not None
        try:
            while self._look_again and self._may_park():
                self._look_again = False
                on = dict(self._outstanding)
                parked = await _in_thread(
                    self._setup.parked, list(on.values()), self._stop
                )
                if parked and self._may_park() and self._outstanding == on:
                    self._park = ScriptPark(
                        tuple(on.values()), self._start.get("deadline")
                    )
                    _seen("park", self._park)
                    self._halt()
                    if self._run is not None:
                        self._run.cancel("The script parked")
                    return
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            if not self._stopped:
                self._fail(error)
        finally:
            self._watching = False

    # -- the paid calls' slots (DE38b5) --------------------------------------------

    async def _model_slot(self) -> None:
        """Pi ``modelSlot``: take one of the attempt's four slots, or wait
        for one in issue order. A slot is handed from the call that frees
        it to the first waiter, so no later call overtakes a waiter. A
        waiter rechecks the stop once it has its slot (Pi: "a finished
        script admits no new paid call") and gives it back; the stop wakes
        every waiter without one (``NestedWaitCancelled``)."""

        if self._model_calls < MAX_CONCURRENT_MODEL_CALLS:
            self._model_calls += 1
        else:
            loop = asyncio.get_running_loop()
            waiter: asyncio.Future[bool] = loop.create_future()
            self._model_waiters.append(waiter)
            if self._stopped:
                self._wake_model_waiters()
            try:
                handed = await waiter
            except BaseException:
                if waiter.done() and not waiter.cancelled() and waiter.result():
                    self._release_model_slot()
                else:
                    waiter.cancel()
                raise
            if not handed:
                raise NestedWaitCancelled("A model call waited for a slot")
        if self._stopped:
            self._release_model_slot()
            raise NestedWaitCancelled("A model call waited for a slot")

    def _release_model_slot(self) -> None:
        """Pi ``releaseModelSlot``: the slot goes to the first waiter, or
        back to the pool."""

        while self._model_waiters:
            waiter = self._model_waiters.popleft()
            if not waiter.done():
                waiter.set_result(True)
                return
        self._model_calls -= 1

    def _wake_model_waiters(self) -> None:
        """The attempt stopped: every waiter gives up without a slot."""

        while self._model_waiters:
            waiter = self._model_waiters.popleft()
            if not waiter.done():
                waiter.set_result(False)

    # -- the call rows (decision 8) ------------------------------------------------

    def _row(self, call: HostCall) -> None:
        """Pi ``started``: a ``running`` row for a tool call, once."""

        if call.target != "tool" or call.id in self._rows:
            return
        self._rows[call.id] = {
            "id": call.id,
            # A paid call's row shows its public name (DE38 decision 5).
            "name": PUBLIC_NAMES.get(
                call.name, call.name.removeprefix(CODEMODE_INTERNAL_PREFIX)
            ),
            "args": _preview(call.args),
            "status": "running",
        }
        self._row_clock[call.id] = time.monotonic()

    def _timed(self, call_id: int) -> None:
        """The keyed call (or its reattachment) starts: its duration counts
        from here."""

        if call_id in self._row_clock:
            self._row_clock[call_id] = time.monotonic()

    def _finish_row(
        self,
        call_id: int,
        error: str | None,
        *,
        failed: bool = False,
        duration_ms: float | None = None,
    ) -> None:
        """Pi ``finishRow``: ``ok``, or ``error`` (``failed``, or with an
        ``error`` text) with its text when it has one. ``duration_ms``: the
        whole span its task recorded, which outlasts a park or a restart."""

        row = self._rows.get(call_id)
        if row is None or row["status"] != "running":
            return
        row["status"] = "error" if failed or error is not None else "ok"
        row["durationMs"] = (
            self._elapsed(call_id) if duration_ms is None else round(duration_ms)
        )
        if error is not None:
            row["error"] = _cut(error, ERROR_CHARS)

    def _elapsed(self, call_id: int) -> int:
        return max(0, round((time.monotonic() - self._row_clock[call_id]) * 1000))

    def _final_details(self) -> Tree:
        """The rows of a stored outcome (decision 8): also those of the
        calls the run accepted but never dispatched, whichever way the
        attempt ends."""

        if self._run is not None:
            for call in self._run.unanswered():
                self._row(call)
        return self._details()

    def _details(self) -> Tree:
        """Pi ``details``: the rows by id, a running one ``cancelled``,
        without a duration: it has no result to say how long it took."""

        calls = []
        for call_id in sorted(self._rows):
            row = dict(self._rows[call_id])
            if row["status"] == "running":
                row["status"] = "cancelled"
            calls.append(row)
        return {"calls": calls}

    def _refused(self, name: str, text: str) -> Outcome:
        """A call refused by its arguments alone is a Harness error (DE37
        decision 7): a schema-less tool's carries ``structuredOutput`` ``""``,
        a structured tool's none, live and replayed alike."""

        properties = None if self._structured(name) else {"structuredOutput": ""}
        return Outcome.error(text, properties)

    def _late_namespace(self, name: str) -> str | None:
        """The namespace of a tool the script started without, which may
        still arrive (Pi ``callTool``)."""
        if any(tool["name"] == name for tool in self._start["tools"]):
            return None
        return pending_namespace_of(name, self._start.get("pendingNamespaces", ()))

    def _structured(self, name: str) -> bool:
        return any(
            tool["name"] == name and tool.get("structured") is True
            for tool in self._start["tools"]
        )

    async def _call_global(self, call: HostCall) -> tuple[Outcome, Tree]:
        """A global's outcome and its journal entry: a discovery helper
        answered from the start record, a declared global by the host's
        executor of that name (DE38a1). Arguments that are not durable JSON
        fail the script's call and are not journaled (decision 29)."""

        entry: Tree = {"name": call.name}
        refusal = _json_refusal(call.args)
        if refusal is not None:
            outcome = Outcome.error(
                f"{call.name}() arguments are not durable JSON: {refusal}"
            )
        else:
            entry["args"] = call.args
            if call.name in GLOBALS:
                try:
                    outcome = Outcome.of(discover(self._start, call.name, call.args))
                except DiscoveryError as error:
                    outcome = Outcome.error(str(error))
            else:
                outcome = await self._call_declared(call)
        entry["outcome"] = _outcome_tree(outcome)
        return outcome, entry

    async def _call_declared(self, call: HostCall) -> Outcome:
        """Run the host's executor of a declared global (Pi ``callGlobal``):
        its value, or its exception's text, is the outcome; a value that is
        not durable JSON fails the script's call. An executor that ends
        after the call stopped answers nothing (Pi: host abort propagates)."""

        executor = next(
            (item for item in self._setup.globals if item.name == call.name), None
        )
        if executor is None:
            # Pinned by the start but gone from the host: as Pi.
            return Outcome.error(f"Unknown global {call.name}")
        spread = any(
            item.name == call.name and item.spread
            for item in declared_globals(self._start)
        )
        arguments = executor_arguments(
            cast(list[Any], OwnedJson(call.args).thaw()), spread=spread
        )
        stop, cancel, gate = self._stop, self._setup.cancel, self._executor_gate

        def run() -> tuple[bool, Any]:
            # On the executor's thread, under the gate ``_halt`` sets the
            # stop under: a call queued before the attempt stopped starts
            # nothing (review rounds 1 and 2); one let start before the
            # stop (it may then start with ``cancel`` already set, review
            # round 3) runs to its end and its answer is dropped, as a nested
            # call admitted before the end is (DE36 decision 4). Every
            # exception, a cancellation of the executor's own included, is
            # the executor's failure (``asyncio`` would otherwise end this
            # task without a reply).
            with gate:
                if stop.is_set() or cancel.is_set():
                    return False, _NOT_STARTED
                seam = _before_executor
                if seam is not None:
                    seam()
            try:
                return True, executor.execute(arguments, GlobalCall(cancel=stop))
            except BaseException as error:  # noqa: BLE001 - answered to the script
                return False, _failure_text(error, call.name)

        ok, value = await _in_thread(run)
        if value is _NOT_STARTED or self._stopped or cancel.is_set():
            raise NestedWaitCancelled(f"Global call {call.id}")
        if not ok:
            return Outcome.error(value)
        refusal = _json_refusal(value)
        if refusal is not None:
            return Outcome.error(
                f"{call.name}() returned a value that is not durable JSON: {refusal}"
            )
        return Outcome.of(OwnedJson(value).thaw())

    async def _pump(self) -> None:
        """Journal finished calls and acknowledged counts in one commit,
        then deliver the calls and launch the calls the counts cover; one
        commit in flight at a time (Pi ``pump``)."""

        if self._committing or self._stopped:
            return
        if not self._queue and not self._acks:
            self._check_park()
            return
        self._committing = True
        batch = self._queue[:]
        self._queue.clear()
        acks = sorted(self._acks.items())
        self._acks.clear()

        in_flight = self._in_flight = asyncio.get_running_loop().create_future()
        try:
            committed = await self._commit(_journal_change(acks, batch))
        except Exception as error:  # noqa: BLE001 - ends the call, reraised by execute
            self._fail(error)
            return
        finally:
            _resolve(in_flight)
        _seen("journal", committed)
        if self._stopped:
            # The attempt ended while the commit was in flight; the closing
            # commit waits for it, nothing reaches the guest (review round 1).
            return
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


def _truncation(name: str, result: NestedToolResult) -> str:
    """The notice of a call whose text was cut, with where all of it is."""

    message = f"tools.{to_codemode_identifier(name)}: {result.truncated}"
    message = _cut(message, TRUNCATION_CHARS)
    if result.full_output is not None:
        message += "\n" + _cut(result.full_output, TRUNCATION_CHARS)
    return message


def _truncations(notices: Mapping[int, str]) -> list[str]:
    """The warnings of a stored outcome: the first calls in call order are
    named, the others counted (Pi ``complete``)."""

    named = [notices[call_id] for call_id in sorted(notices)[:TRUNCATION_EXAMPLES]]
    omitted = len(notices) - len(named)
    if omitted > 0:
        named.append(f"Additional nested calls with truncated output: {omitted}.")
    return named


def _journal_change(
    acks: list[tuple[int, int]], batch: list[_Finished]
) -> Callable[[Any], Awaitable[Tree]]:
    """The journal commit of one pump: acknowledged counts recorded once,
    then the finished calls appended in order."""

    async def change(tx: Any) -> Tree:
        journal = await tx.doc(JOURNAL_DOC)
        run = await tx.doc(RUN_DOC)
        if "result" in run:
            # The call decided its outcome: the journal stays as it was.
            return cast(Tree, journal.snapshot().thaw())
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
            if item.refusal is not None:
                entry["refusal"] = item.refusal
            entries.append(entry)
        return cast(Tree, journal.snapshot().thaw())

    return change


def _resolve(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)


def _cancelled(error: BaseException) -> bool:
    """Whether a closing commit was stopped rather than failed: an ordinary
    abort won (``InvocationEnded``, ``ToolApiCancelled``) or the host is
    closing (``SessionClosedError``); nothing is stored then (decision 4)."""

    from .scheduler import InvocationEnded
    from .session import SessionClosedError
    from .tool_conversations import ToolApiCancelled

    return isinstance(error, InvocationEnded | ToolApiCancelled | SessionClosedError)


def _argument_refusal(arguments: object) -> str | None:
    """Why ``DurableNestedCalls.execute`` would refuse ``arguments`` before
    admitting anything, or ``None``: an object of strict durable JSON."""

    if type(arguments) is not dict:
        return "Nested call arguments must be an object"
    return _json_refusal(arguments)


def _failure_text(error: BaseException, name: str) -> str:
    """An executor's exception as the script's error: its text, or
    ``<name>() failed`` when it has none, cannot be formatted or is not
    durable JSON (review round 2; a lone surrogate is durable JSON). A
    ``str`` subclass from ``__str__`` is copied to a plain ``str`` first, so
    none of its own methods run past this guard (review round 3)."""

    try:
        text = str.__str__(str(error))
        if text and _json_refusal(text) is None:
            return text
    except BaseException:  # noqa: BLE001, S110 - any formatting failure
        pass
    return f"{name}() failed"


def _json_refusal(value: object) -> str | None:
    """Why ``value`` is not strict durable JSON, or ``None``: a global's
    arguments (a discovery helper's object, a declared global's list) and
    a declared global's answer (DE38a1)."""

    try:
        OwnedJson(value)
    except (ValueError, TypeError, RecursionError, OverflowError) as error:
        return str(error)
    return None


async def _in_thread(
    fn: Callable[..., T],
    /,
    *args: Any,
    unstarted: Callable[[], None] | None = None,
    **kwargs: Any,
) -> T:
    """``fn`` on a thread of its own: a nested call waits as long as the
    call runs, so waits must not queue behind each other or hold up the
    journal's commits, as they would in a bounded pool. ``unstarted`` runs
    when ``fn`` never will: the thread did not start, or the wait was
    cancelled before it ran (review round 1)."""

    done: concurrent.futures.Future[T] = concurrent.futures.Future()

    def run() -> None:
        if not done.set_running_or_notify_cancel():
            if unstarted is not None:
                unstarted()
            return
        try:
            done.set_result(fn(*args, **kwargs))
        except BaseException as error:  # noqa: BLE001 - handed to the awaiting task
            done.set_exception(error)

    try:
        threading.Thread(target=run, name="codemode-call", daemon=True).start()
    except BaseException:
        if unstarted is not None:
            unstarted()
        raise
    return await asyncio.wrap_future(done)


def _start_of(
    now: int,
    seed: int,
    setup: CodemodeCallSetup,
    timeout_ms: int | None,
    max_output_tokens: int,
    store: Mapping[str, str],
) -> Tree:
    from .codemode_docs import start_value

    return start_value(
        started_at=now,
        seed=seed,
        record=setup.record,
        timeout_ms=timeout_ms,
        max_output_tokens=max_output_tokens,
        store=store,
        limits=setup.limits,
        declared=[
            *(
                (item.declaration for item in setup.globals)
                if setup.declared is None
                else setup.declared
            )
        ],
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


def run_limits(limits: ScriptLimits, remaining: float | None) -> ScriptLimits:
    """The pinned limits with the time left until the deadline, ``remaining``
    ms (``None``: no time limit). The rounded-up deadline never takes the
    run past the CPU ceiling ``ScriptLimits`` allows (review round 1)."""

    if remaining is None:
        return limits
    seconds = remaining / 1000
    margin = limits.cpu_margin_seconds
    if seconds + margin > CPU_SECONDS_MAX:
        # The time left wins; the margin (only the guest's backstop) takes
        # what is left under the ceiling, and stays positive.
        seconds = min(seconds, CPU_SECONDS_MAX * (1 - 1e-9))
        margin = CPU_SECONDS_MAX - seconds
        while seconds + margin > CPU_SECONDS_MAX:
            margin = math.nextafter(margin, 0)
    return replace(limits, wall_seconds=seconds, cpu_margin_seconds=margin)


def _outcome_tree(outcome: Outcome) -> Tree:
    if outcome.ok:
        return {"ok": True, "value": outcome.value}
    return {"ok": False, "message": outcome.message}


def _outcome_from(tree: Mapping[str, Any]) -> Outcome:
    """A journaled outcome; a missing value is ``None`` (decision 14)."""

    if tree.get("ok") is True:
        return Outcome.of(tree.get("value"))
    return Outcome.error(str(tree.get("message", "")))


def _same_global_arguments(arguments: object, global_: Mapping[str, Any]) -> bool:
    """The executor's equality (decision 5); a journaled global without
    ``args`` matches only arguments that fail the same check. A declared
    global's list never equals a discovery helper's object (DE38a1)."""

    refusal = _json_refusal(arguments)
    if "args" not in global_:
        return refusal is not None
    return refusal is None and OwnedJson(arguments) == OwnedJson(global_["args"])


def _preview(value: object) -> str:
    """Compact JSON, cut to :data:`PREVIEW_CHARS` (Pi ``cut``)."""

    try:
        text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        text = "?"
    return _cut(text, PREVIEW_CHARS)


def _cut(text: str, limit: int) -> str:
    """Pi ``cut``: ``text`` within ``limit`` code points, ending ``...`` when
    cut; a lone surrogate cannot be stored, so it becomes ``?``."""

    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text.encode("utf-8", "replace").decode("utf-8")


def _admitted_differs(call: HostCall, admitted: Mapping[str, Any]) -> str | None:
    """The divergence when the key was admitted as another call: a global
    where it was a tool call, another tool, other arguments, or arguments
    refused now (decisions 2, 5, 6)."""

    name, arguments = admitted["name"], admitted["arguments"]
    if (
        name is not None
        and call.target == "tool"
        and call.name == name
        and _argument_refusal(call.args) is None
        and OwnedJson(call.args) == OwnedJson(arguments)
    ):
        return None
    was = "another call" if name is None else _spelled("tools." + name, arguments)
    return f"call {call.id} is {describe(call)}, but was {was}"


def _spelled(name: str, arguments: object) -> str:
    return f"{name}({_preview(arguments)})"


def describe(call: HostCall) -> str:
    """A call as messages name it (Pi ``describe``): ``tools.<name>(<JSON>)``
    or ``<global>(<JSON>)``, the JSON cut to 200 characters; a declared
    global's positional arguments are spelled as a call's,
    ``<global>(<JSON>, <JSON>)`` (DE38a1)."""

    if call.target == "global" and type(call.args) is list:
        return f"{call.name}({_cut(_positional(call.args), PREVIEW_CHARS)})"
    return _spelled(("tools." if call.target == "tool" else "") + call.name, call.args)


def _positional(arguments: list[Any]) -> str:
    """Each argument's compact JSON, comma separated."""

    try:
        return ", ".join(
            json.dumps(value, separators=(",", ":"), ensure_ascii=False)
            for value in arguments
        )
    except (TypeError, ValueError, RecursionError):
        return "?"


def _fingerprint_changed(recorded: str, fingerprint: str) -> str:
    return (
        "The script cannot resume: the sandbox changed since it started "
        f"({recorded} -> {fingerprint})."
    )


def _outcome_of(name: str, structured: bool, result: NestedToolResult) -> Outcome:
    """What a script gets for a nested call (Pi ``outcomeOf``, DE37 decision
    6). A tool with an output schema resolves with its structured value,
    also on an error result that carries one, else on success with
    ``None``; a schema-less tool with its text (Pi ``textOf``). An error the
    Harness wrote never resolves. Any other error rejects with
    :func:`_error_message`; a schema-less tool's error carries its text as
    ``structuredOutput`` (``""`` for a Harness error, whose value Pi drops)."""

    harness = _disposition(result) == "harness"
    value = result.structured_content
    text = _script_text(result)
    if not harness:
        if structured and value is not NO_STRUCTURED_CONTENT:
            return Outcome.of(value)
        if not result.is_error:
            return Outcome.of(None if structured else text)
    properties = None if structured else {"structuredOutput": "" if harness else text}
    return Outcome.error(_error_message(name, structured, result), properties)


def _error_message(name: str, structured: bool, result: NestedToolResult) -> str:
    """An error's message (decision 6): a Harness error's reason; else a
    schema-less tool's text; else its error diagnostics; else ``Tool <name>
    failed``."""

    messages = result.error_messages
    if _disposition(result) == "harness":
        message = messages[0] if messages else ""
    elif not structured and _script_text(result):
        message = _script_text(result)
    else:
        message = "\n".join(messages)
    return message or f"Tool {name} failed"


def _row_error(
    name: str, structured: bool, result: NestedToolResult, outcome: Outcome
) -> str | None:
    """A returned call's row error (decision 8, Pi ``finishRow``): an error
    result's message when the script's call rejected; its error
    diagnostics when the script got its value (none without any, so a
    paid call's declared failure never names its hidden tool, DE38b6)."""

    if not result.is_error:
        return None
    if outcome.ok:
        return "\n".join(result.error_messages) or None
    return _error_message(name, structured, result)


def _disposition(result: NestedToolResult) -> str:
    if result.disposition is not None:
        return result.disposition
    return "error" if result.is_error else "ok"


def _script_text(result: NestedToolResult) -> str:
    return result.content if result.script_text is None else result.script_text


__all__ = [
    "DEADLINE_PASSED",
    "DIVERGED",
    "FAILED",
    "LEGACY_START",
    "CodemodeCall",
    "CodemodeCallCancelled",
    "CodemodeCallSetup",
    "ScriptPark",
    "describe",
    "run_limits",
]
