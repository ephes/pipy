"""Private first internal Session over the DE02b1a owner and the DE02b2a core (DE02b2b).

``Session`` runs one atomic transaction at a time on the owner's FIFO line,
through a sync ``commit()`` and an async ``acommit()`` that drive the one
sans-IO ``_TxCore``; it publishes committed changes, serves raw committed
snapshots and closes behind accepted work. It remains a private kernel authority; the
opt-in async DE11 facade composes it without changing existing SDK defaults.

Semantics adapted from Pi durable 1.3.0 ``packages/durable/src/session/session.ts``
(``commitWith``, ``#runCommit``, ``#publish``, ``readOnLine``, ``snapshot``,
``close``, ``#notifyClose``, ``subscribeCommits``, ``observeCommits``,
``subscribeClose``, ``contained``, ``assertUsable``) and ``src/types.ts``
(``Session``) at 2ec55d808d455b1a64a2bf7888198207a096120a, MIT Copyright (c)
2025 Mario Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

Python spelling, documented decisions:

* Settlement order is Pi's ``#runCommit``: at the grant, health then the
  cancel view; the callback; health again inside the callback ``try``; on
  error, seal, abort, drain pending operations and re-raise the callback error;
  on success, seal, then ``PendingTxOperations`` (drained) or prepare and
  assemble; an empty batch discards; the guarded commit uses no cancel view and
  a failure there discards (the guard failed the owner); an adoption failure
  fails the owner and rejects the durable commit; then publication. The line is
  left only after all of it, drains included.
* ``commit()`` runs the callback and settlement inline on the calling thread;
  a callback returning an awaitable is a callback failure (``TypeError``; a
  never-started coroutine is closed). Every sync entry that may wait for the
  line (``commit``, ``read_on_line``, a snapshot miss, ``close``,
  ``wait_closed``) refuses to run on a thread with a running event loop.
* ``acommit()`` binds the transaction to the running loop. ``AsyncTx``
  operations run their body eagerly up to the first backend call (as a JS
  async function does), send each guarded backend call to the loop's default
  executor, and continue on the loop; an in-flight memoized call is awaited,
  never re-run. Handles are ``TxOp`` awaitables whose ``await`` is shielded,
  so a cancelled awaiter never cancels the owned operation. The callback runs
  in the caller's task: a ``Task.cancel`` reaching it is the callback's own
  outcome. Once the callback settles, settlement is a shielded owned task:
  caller cancellation cannot cut it, and the waiter alone gets
  ``CancelledError``. A process-control exception after backend admission
  fails the owner (the outcome is unknown).
* Cancellation cuts: a ``CancelView`` is checked only when the ticket is
  granted (``CommitCancelled``; Pi checks the signal at job start and never
  unqueues). ``Task.cancel`` of a queued async waiter unqueues it at once; a
  granted-but-unused ticket is passed on.
* Reentry is detected by holder identity, never with an ``RLock``: the
  holder thread (sync) or the holder's caller, settlement and scoped driving tasks (async)
  get ``ReentrantSessionCall`` from every entry that would queue behind itself.
  A task spawned by the callback queues normally.
* Publication is built after adoption, before the line is left, only when a
  listener exists. Table changes are the committed ``StorageWrite`` objects;
  document changes carry the adopted ``OwnedJson`` shared with snapshots.
  Internal listeners run first and an ``Exception`` fails the owner while the
  durable commit still resolves; host commit and close listeners are contained
  and reported as ``"listener_error"``. Host observers can return an awaitable. A
  rejected advance ends that observer with its original error. Internal and
  close listeners still require synchronous callbacks or an existing Future. A process-control exception from a listener fails the
  owner and propagates. Listener registries compare callables by identity only.
* Every cache write (cold load, adoption, explicit unload, close clear) runs while the line is
  held or after it drained; off-line snapshot hits see the old or the new
  committed incarnation, never a candidate.
* No caller object is released under the owner lock: listener registries are
  detached under it and dropped after unlocking, so a callable's ``__del__``
  never runs there. The cache lock only ever drops owned committed values.
* A backend close claimed on an event-loop thread (``aclose``, or a settlement
  leaving the line) runs as owned executor work, never on the loop, and nothing
  waits for it but closers. A process-control exception escaping that
  background work (a reporter's) goes to the loop's exception handler (or,
  once the loop is closed, to ``threading.excepthook``, falling back to a
  stderr traceback; never raising); it is not delivered to a specific closer. Without a running loop the claimer closes inline (b1a).
* Deferred commits (Pi 1.5 ``CommitPersistence``, bridge U20): a commit
  passed ``persistence=DeferredPersistence()`` that writes one document,
  changing an existing latest, initial-fork conversation document or a task
  document whose definition opts in (``deferrable``), and that makes no table
  writes and reads no other held document, is adopted in memory and not
  stored (any other deferred commit stores at once, native rule). Its changes
  queue per incarnation, pinned, and are stored with the next writing commit
  that reads or writes it, at the earliest deadline (``persist_within_ms``,
  default 1,000 ms), at unload and at close. Host commit observers see what
  Storage got, when it got it; document observers (DE28a) see it when memory
  adopts it; a crash loses it. Holds and stores are line jobs (deviation D1).
* ``wait_closed``/``await_closed`` refuse the line holder, like ``close``,
  and a close listener (no end exists yet); a ``close``/``aclose`` from a
  close listener requests close and returns without waiting (Pi's nested
  ``close()`` returns the same pending closing promise).
"""

from __future__ import annotations

import asyncio
import inspect
import math
import sys
import threading
import traceback
from collections.abc import Awaitable, Callable, Coroutine, Generator
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from functools import partial
from typing import Any, Generic, Literal, Protocol, TypeVar, cast, final

from ..telemetry import TelemetryContext
from .conversation_watches import ConversationWatching
from .document_retention import DocumentRetention, RetentionSource
from .documents import Token
from .documents import resolve as _resolve
from .history_reads import as_of_read, checked
from .records import (
    OMITTED,
    ConversationRecord,
    EntryRecord,
    Seq,
    SubmissionRecord,
    TaskRecord,
)
from .reports import OnReport, Report, safe_now, safe_report
from .reports import future_outcome as _future_outcome
from .reports import report_listener as _report_listener
from .scheduler_timers import SetTimer
from .session import (
    CancelView,
    SessionClosedError,
    SessionEnd,
    SessionFailed,
    SessionLifecycle,
    _LineTicket,
    _view,
)
from .session_persistence import DEFAULT_PERSIST_WITHIN_MS as DEFAULT_PERSIST_WITHIN_MS
from .session_persistence import DEFERRED as DEFERRED
from .session_persistence import IMMEDIATE as IMMEDIATE
from .session_persistence import CommitPersistence as CommitPersistence
from .session_persistence import DeferredPersistence as DeferredPersistence
from .session_persistence import ImmediatePersistence as ImmediatePersistence
from .session_persistence import _HoldTimer, deferral
from .session_persistence import persist_within as persist_within
from .signals import SignalResult, SignalToken
from .storage import (
    CommitResult,
    ConversationQuery,
    Cursor,
    EntryQuery,
    Page,
    Storage,
    StorageWrite,
    TaskQuery,
)
from .tasks import Task
from .telemetry import INHERIT_TRACE, DurableTelemetry, SubmitSpan
from .tx import (
    CommittedDocument,
    DocumentChanged,
    DocumentCommitChange,
    Draft,
    HeldDocument,
    PendingTxOperations,
    TxAffinityError,
    _clock,
    _DocumentCache,
    _Done,
    _drive,
    _Handle,
    _Io,
    _load_document,
    _SyncDriver,
    _TxCore,
)

T = TypeVar("T")


_HeldBatch = tuple[
    tuple[HeldDocument, ...],
    tuple[StorageWrite, ...],
    tuple[DocumentCommitChange, ...],
    tuple[tuple[CommittedDocument, bool], ...],
]


class CommitCancelled(Exception):
    """A commit whose cancel view was cancelled before its turn (Pi aborted signal)."""

    def __init__(self) -> None:
        super().__init__("Session commit was cancelled before it started")


class ReentrantSessionCall(RuntimeError):
    """A Session entry from the line holder would wait for itself (Python-only)."""

    def __init__(self, method: str) -> None:
        super().__init__(
            f"Session.{method}() called from the transaction holding the Session line"
        )
        self.method = method


@dataclass(frozen=True, slots=True)
class CommitPublication:
    """One committed publication: table writes, then adopted document changes."""

    seq: int
    changes: tuple[StorageWrite | DocumentCommitChange, ...]


@dataclass(frozen=True, slots=True)
class CommitObserverEnd:
    kind: Literal["failed", "listener_error"]
    error: BaseException


class CommitObserver(Protocol):
    def advance(
        self, publication: CommitPublication, context: CancelView | None, /
    ) -> object: ...
    def end(self, end: CommitObserverEnd, /) -> object: ...


@dataclass(frozen=True, slots=True)
class CommitCallback:
    """A commit observer for a consumer interested only in publications."""

    callback: Callable[[CommitPublication], object]

    def advance(
        self, publication: CommitPublication, context: CancelView | None
    ) -> object:
        return self.callback(publication)

    def end(self, end: CommitObserverEnd) -> None:
        pass


@final
class CommitObservation:
    """An attachment to a Session. Detach releases both ends without a callback."""

    def __init__(self, session: Session, observer: CommitObserver) -> None:
        self._guard = session._owner._cond
        self._attached: tuple[Session, CommitObserver] | None = (session, observer)
        self._advancing = False
        self._pending_end: CommitObserverEnd | None = None
        self._loop = _running_loop()

    def _release(self, end: CommitObserverEnd | None) -> None:
        with self._guard:
            attached = self._attached
            if attached is None:
                return
            session, observer = attached
            self._attached = None
            session._commit_listeners.pop(self, None)
            loop, self._loop = self._loop, None
            if self._advancing:
                self._pending_end = end
                return
        if end is not None:
            _end_observer(observer, end, loop, session._reporter)

    def detach(self) -> None:
        self._release(None)

    def _advance(
        self,
        publication: CommitPublication,
        context: CancelView | None,
        telemetry: TelemetryContext | None = None,
    ) -> None:
        with self._guard:
            attached, loop = self._attached, self._loop
            if attached is None:
                return
            self._advancing = True
        session, observer = attached

        reporter = partial(session._telemetry.report, ctx=telemetry)

        def fault(error: BaseException) -> None:
            try:
                _report_listener(reporter, error)
            finally:
                self._release(CommitObserverEnd("listener_error", error))

        try:
            result = observer.advance(publication, context)
            if inspect.isawaitable(result):
                _observe_awaitable(result, loop, fault)
        except Exception as error:  # noqa: BLE001 - a host fault is contained
            fault(error)
        except BaseException as error:
            session.fail(error)
            raise
        finally:
            with self._guard:
                self._advancing = False
                end, self._pending_end = self._pending_end, None
            if end is not None:
                _end_observer(observer, end, loop, session._reporter)


def _end_observer(
    observer: CommitObserver,
    end: CommitObserverEnd,
    loop: asyncio.AbstractEventLoop | None,
    reporter: OnReport | None,
) -> None:
    try:
        result = observer.end(end)
        if inspect.isawaitable(result):
            _observe_awaitable(result, loop, partial(_report_listener, reporter))
    except Exception as error:  # noqa: BLE001 - end cannot fail the Session
        _report_listener(reporter, error)


class _ObserverTasks:
    """Own pending observer tasks. Sync registrations share a loop until idle."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.tasks: set[asyncio.Future[Any]] = set()
        self.stopping: set[asyncio.Task[Any]] = set()
        self.private_loop: asyncio.AbstractEventLoop | None = None
        self.private_jobs = 0

    def borrow_loop(self) -> asyncio.AbstractEventLoop:
        with self.lock:
            if self.private_loop is None:
                loop = asyncio.new_event_loop()

                def serve() -> None:
                    try:
                        loop.run_forever()
                    finally:
                        loop.run_until_complete(loop.shutdown_asyncgens())
                        loop.run_until_complete(loop.shutdown_default_executor())
                        loop.close()

                threading.Thread(
                    target=serve, daemon=True, name="durable-observer"
                ).start()
                self.private_loop = loop
            self.private_jobs += 1
            return self.private_loop

    def stop_phase_tasks(self, pending: list[asyncio.Task[Any]]) -> None:
        # The phase loop is private and joined before Session close. A host task
        # waiting for that close cannot be part of the join. Only cancel once.
        with self.lock:
            stopping = [
                task
                for task in pending
                if task in self.tasks and task not in self.stopping
            ]
            self.stopping.update(stopping)
        for task in stopping:
            task.cancel()

    def done(
        self,
        fault: Callable[[BaseException], None],
        private: bool,
        future: asyncio.Future[Any],
    ) -> None:
        try:
            future.result()
        except asyncio.CancelledError as error:
            with self.lock:
                stopped = future in self.stopping
            if not stopped:
                fault(error)
        except Exception as error:  # noqa: BLE001 - observer rejection
            fault(error)
        finally:
            self.finish_task(future, private)

    def finish_task(self, future: asyncio.Future[Any] | None, private: bool) -> None:
        with self.lock:
            if future is not None:
                self.tasks.discard(future)
                if isinstance(future, asyncio.Task):
                    self.stopping.discard(future)
            if private:
                self.private_jobs -= 1
                if self.private_jobs == 0:
                    assert self.private_loop is not None
                    self.private_loop.stop()
                    self.private_loop = None


_observer_tasks = _ObserverTasks()


def _observe_awaitable(
    result: Awaitable[object],
    attached_loop: asyncio.AbstractEventLoop | None,
    fault: Callable[[BaseException], None],
) -> None:
    """A Future stays on its owning loop. A cold coroutine uses the host loop."""
    private = False
    if isinstance(result, asyncio.Future):
        loop = result.get_loop()
    elif attached_loop is not None and attached_loop.is_running():
        loop = attached_loop
    else:
        private = True
        loop = _observer_tasks.borrow_loop()

    done = partial(_observer_tasks.done, fault, private)

    def start() -> None:
        try:
            future = asyncio.ensure_future(result, loop=loop)
            if isinstance(future, asyncio.Task) or not isinstance(
                result, asyncio.Future
            ):
                with _observer_tasks.lock:
                    _observer_tasks.tasks.add(future)
            future.add_done_callback(done)
        except Exception as error:  # noqa: BLE001 - scheduling is an observer error
            _observer_tasks.finish_task(None, private)
            _close_unstarted(result)
            fault(error)

    if isinstance(result, asyncio.Future) and result.done() and not loop.is_running():
        done(result)
    elif loop is _running_loop():
        start()
    else:
        try:
            loop.call_soon_threadsafe(start)
        except RuntimeError:
            _close_unstarted(result)
            raise


# -- async driver and handles ---------------------------------------------------


def _retrieved(future: asyncio.Future[Any]) -> None:
    """Observe an outcome, as Pi ``#track`` handles every operation's rejection."""
    if not future.cancelled():
        future.exception()


def _resolve_wake(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)


def _deliver_wait(
    done: asyncio.Future[T], value: T | None, error: Exception | None
) -> None:
    if done.done():
        return
    if error is not None:
        done.set_exception(error)
    else:
        assert value is not None
        done.set_result(value)


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _current_task() -> object | None:
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


@contextmanager
def _driving(ticket: _LineTicket) -> Generator[None, None, None]:
    """Loop-confined authority for one synchronous send/throw, never an await.

    Keep the displaced identity alive locally and restore it even for nested
    eager advances and process-control exceptions. No owner/cache lock is held.
    """
    previous = ticket.actor
    ticket.actor = _current_task()
    try:
        yield
    finally:
        ticket.actor = previous


@final
class TxOp(Generic[T]):
    """Handle of one ``AsyncTx`` operation; awaiting it never cancels it."""

    __slots__ = ("_future",)

    def __init__(self, future: asyncio.Future[T]) -> None:
        self._future = future

    def __await__(self) -> Generator[Any, None, T]:
        return asyncio.shield(self._future).__await__()

    def done(self) -> bool:
        return self._future.done()

    def result(self) -> T:
        return self._future.result()

    def add_done_callback(self, fn: Callable[[], object]) -> None:
        self._future.add_done_callback(lambda _future: fn())

    def __repr__(self) -> str:
        return f"TxOp(<{'done' if self._future.done() else 'pending'}>)"


@final
class _AsyncDriver:
    """Drives core bodies on one loop; backend calls run in its default executor."""

    __slots__ = ("_calls", "_loop", "_scope", "_thread")

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        scope: Callable[[], AbstractContextManager[None]] = nullcontext,
    ) -> None:
        self._loop = loop
        self._thread = threading.get_ident()
        self._calls: dict[_Io[Any], asyncio.Future[Any]] = {}
        self._scope = scope

    def check(self) -> None:
        if threading.get_ident() != self._thread or _running_loop() is not self._loop:
            raise TxAffinityError()

    def spawn(self, body: Coroutine[Any, Any, T]) -> TxOp[T]:
        """Run ``body`` eagerly to its first backend call, then on the loop."""
        try:
            with self._scope():
                request = body.send(None)
        except StopIteration as stop:
            return self.ready(cast(T, stop.value))
        except Exception as error:  # noqa: BLE001 - the operation's outcome
            return TxOp(self._failed(error))
        first: asyncio.Future[Any] | None = None
        continuation: Coroutine[Any, Any, T] | None = None
        try:
            first = self._submit(body, request)
            continuation = self._resume(body, first)
            task = self._loop.create_task(continuation)
        except BaseException as error:
            if continuation is not None:
                continuation.close()
            body.close()
            if not issubclass(type(error), Exception):
                raise
            # Submission may already be running. Keep this operation pending
            # until it finishes, including when the caller catches the error.
            failed = self._loop.create_future()
            failed.add_done_callback(_retrieved)
            if first is None or first.done():
                failed.set_exception(error)
            else:

                def rejected(
                    _done: asyncio.Future[Any], error: BaseException = error
                ) -> None:
                    failed.set_exception(error)

                first.add_done_callback(rejected)
            return TxOp(failed)
        task.add_done_callback(_retrieved)
        return TxOp(task)

    def follow(self, handle: _Handle[object]) -> TxOp[None]:
        source = cast(TxOp[object], handle)._future
        if source.done():
            if source.cancelled() or source.exception() is None:
                return self.ready(None)
            return TxOp(self._failed(cast(Exception, source.exception())))
        target: asyncio.Future[None] = self._loop.create_future()

        def copy(done: asyncio.Future[object]) -> None:
            if done.cancelled():
                target.cancel()
            elif (error := done.exception()) is not None:
                target.set_exception(error)
            else:
                target.set_result(None)

        source.add_done_callback(copy)
        target.add_done_callback(_retrieved)
        return TxOp(target)

    def ready(self, value: T) -> TxOp[T]:
        future: asyncio.Future[T] = self._loop.create_future()
        future.set_result(value)
        return TxOp(future)

    async def run(self, body: Coroutine[Any, Any, T]) -> T:
        """Run a settlement or load coroutine inside the current task."""
        self.check()
        try:
            try:
                with self._scope():
                    request = body.send(None)
            except StopIteration as stop:
                return cast(T, stop.value)
            return await self._resume(body, self._submit(body, request))
        finally:
            body.close()

    def pending(self) -> tuple[_Handle[object], ...]:
        """Backend work surviving an exceptional prologue/handoff, loop-only."""
        return tuple(
            TxOp(future) for future in self._calls.values() if not future.done()
        )

    def _failed(self, error: BaseException) -> asyncio.Future[Any]:
        future: asyncio.Future[Any] = self._loop.create_future()
        future.set_exception(error)
        future.exception()  # observed: an unawaited failed op never logs
        return future

    def _submit(
        self, body: Coroutine[Any, Any, Any], request: object
    ) -> asyncio.Future[Any]:
        if type(request) is not _Io:
            body.close()
            raise RuntimeError("Tx core awaited something other than a backend call")
        future = self._calls.get(request)
        if future is None:
            # Executor threads run only the guarded backend call.
            future = self._loop.run_in_executor(None, request.run)
            future.add_done_callback(_retrieved)
            self._calls[request] = future
        return future

    async def _resume(
        self, body: Coroutine[Any, Any, T], future: asyncio.Future[Any]
    ) -> T:
        try:
            while True:
                send: object = None
                error: BaseException | None = None
                try:
                    send = await future
                except BaseException as caught:  # noqa: BLE001 - delivered into the body
                    error = caught
                try:
                    with self._scope():
                        request = (
                            body.throw(error) if error is not None else body.send(send)
                        )
                except StopIteration as stop:
                    return cast(T, stop.value)
                future = self._submit(body, request)
        finally:
            body.close()


async def _wait_all(handles: tuple[_Handle[object], ...]) -> None:
    """Drain pending operations; their outcomes are already observed."""
    futures = {cast(TxOp[object], handle)._future for handle in handles}
    if futures:
        await asyncio.wait(futures)


# -- Tx facades ---------------------------------------------------------------------


class _Tx:
    __slots__ = ("_core",)

    def __init__(self, core: _TxCore) -> None:
        self._core = core

    def settle_submission(self, id: int, settlement: object) -> None:
        self._core.settle_submission(id, settlement)

    def place_submission(
        self, id: int, entry: int, *, run_id: int | None = None
    ) -> None:
        self._core.place_submission(id, entry, run_id=run_id)

    def set_task(self, record: object) -> None:
        self._core.set_task(record)

    def staged_tasks(self) -> tuple[TaskRecord, ...]:
        return self._core.staged_tasks()

    def staged_entries(self) -> tuple[EntryRecord, ...]:
        return self._core.staged_entries()

    def staged_conversations(self) -> tuple[ConversationRecord, ...]:
        return self._core.staged_conversations()

    def __repr__(self) -> str:
        return f"{type(self).__name__}(<transaction>)"


def _value(handle: _Handle[T]) -> T:
    assert isinstance(handle, _Done), "sync handles are settled when returned"
    return cast(T, handle.result())


@final
class SyncTx(_Tx):
    """Transaction view of ``commit()``: every operation returns its value."""

    __slots__ = ()

    def conversation(self, id: int) -> ConversationRecord | None:
        return _value(self._core.conversation(id))

    def entry(self, id: int) -> EntryRecord | None:
        return _value(self._core.entry(id))

    def task(self, id: int) -> TaskRecord | None:
        return _value(self._core.task(id))

    def submission(self, id: int) -> SubmissionRecord | None:
        return _value(self._core.submission(id))

    def submission_by_request(
        self, conversation_id: int, request_id: str
    ) -> SubmissionRecord | None:
        return _value(self._core.submission_by_request(conversation_id, request_id))

    def latest_head_marker(self, conversation_id: int) -> EntryRecord | None:
        return _value(self._core.latest_head_marker(conversation_id))

    def scan_conversations(
        self, query: ConversationQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[ConversationRecord]:
        return _value(self._core.scan_conversations(query, limit, cursor))

    def scan_entries(
        self, query: EntryQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]:
        return _value(self._core.scan_entries(query, limit, cursor))

    def scan_tasks(
        self, query: TaskQuery, limit: int, cursor: Cursor | None = None
    ) -> Page[TaskRecord]:
        return _value(self._core.scan_tasks(query, limit, cursor))

    def create_conversation(self, ownership: object) -> ConversationRecord:
        return _value(self._core.create_conversation(ownership, self))

    def fork_conversation(
        self, parent: int, at: int, ownership: object
    ) -> ConversationRecord:
        return _value(self._core.fork_conversation(parent, at, ownership, self))

    def append_entry(self, conversation_id: int, draft: object) -> EntryRecord:
        return _value(self._core.append_entry(conversation_id, draft))

    def create_task(
        self,
        task: Task[Any, Any, Any],
        input: object,
        *,
        ownership: object,
        conversation_id: int | None = None,
        background: bool = False,
        abandon_on_restart: bool = False,
        trace: object = INHERIT_TRACE,
    ) -> int:
        return _value(
            self._core.create_task(
                task,
                input,
                ownership=ownership,
                conversation_id=conversation_id,
                background=background,
                abandon_on_restart=abandon_on_restart,
                trace=trace,
            )
        )

    def create_submission(self, create: object) -> SubmissionRecord:
        return _value(self._core.create_submission(create))

    def signal(
        self, task_id: int, token: SignalToken, key: str, value: object
    ) -> SignalResult:
        """Deliver a signal to a task (Pi ``tx.signal``; see ``signals``)."""
        return _value(self._core.signal(task_id, token, key, value))

    def doc(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
        seed: object = OMITTED,
    ) -> Draft:
        return _value(
            self._core.doc(
                raw,
                conversation_id=conversation_id,
                task_id=task_id,
                key=key,
                seed=seed,
            )
        )

    def retire_doc(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
    ) -> None:
        _value(
            self._core.retire_doc(
                raw, conversation_id=conversation_id, task_id=task_id, key=key
            )
        )


def _op(handle: _Handle[T]) -> TxOp[T]:
    assert isinstance(handle, TxOp), "async handles are TxOp"
    return cast(TxOp[T], handle)


@final
class AsyncTx(_Tx):
    """Transaction view of ``acommit()``: operations return ``TxOp`` handles.

    ``settle_submission``, ``place_submission``, ``set_task`` and the staged
    views stay synchronous, as in Pi.
    """

    __slots__ = ()

    def conversation(self, id: int) -> TxOp[ConversationRecord | None]:
        return _op(self._core.conversation(id))

    def entry(self, id: int) -> TxOp[EntryRecord | None]:
        return _op(self._core.entry(id))

    def task(self, id: int) -> TxOp[TaskRecord | None]:
        return _op(self._core.task(id))

    def submission(self, id: int) -> TxOp[SubmissionRecord | None]:
        return _op(self._core.submission(id))

    def submission_by_request(
        self, conversation_id: int, request_id: str
    ) -> TxOp[SubmissionRecord | None]:
        return _op(self._core.submission_by_request(conversation_id, request_id))

    def latest_head_marker(self, conversation_id: int) -> TxOp[EntryRecord | None]:
        return _op(self._core.latest_head_marker(conversation_id))

    def scan_conversations(
        self, query: ConversationQuery, limit: int, cursor: Cursor | None = None
    ) -> TxOp[Page[ConversationRecord]]:
        return _op(self._core.scan_conversations(query, limit, cursor))

    def scan_entries(
        self, query: EntryQuery, limit: int, cursor: Cursor | None = None
    ) -> TxOp[Page[EntryRecord]]:
        return _op(self._core.scan_entries(query, limit, cursor))

    def scan_tasks(
        self, query: TaskQuery, limit: int, cursor: Cursor | None = None
    ) -> TxOp[Page[TaskRecord]]:
        return _op(self._core.scan_tasks(query, limit, cursor))

    def create_conversation(self, ownership: object) -> TxOp[ConversationRecord]:
        return _op(self._core.create_conversation(ownership, self))

    def fork_conversation(
        self, parent: int, at: int, ownership: object
    ) -> TxOp[ConversationRecord]:
        return _op(self._core.fork_conversation(parent, at, ownership, self))

    def append_entry(self, conversation_id: int, draft: object) -> TxOp[EntryRecord]:
        return _op(self._core.append_entry(conversation_id, draft))

    def create_task(
        self,
        task: Task[Any, Any, Any],
        input: object,
        *,
        ownership: object,
        conversation_id: int | None = None,
        background: bool = False,
        abandon_on_restart: bool = False,
        trace: object = INHERIT_TRACE,
    ) -> TxOp[int]:
        return _op(
            self._core.create_task(
                task,
                input,
                ownership=ownership,
                conversation_id=conversation_id,
                background=background,
                abandon_on_restart=abandon_on_restart,
                trace=trace,
            )
        )

    def create_submission(self, create: object) -> TxOp[SubmissionRecord]:
        return _op(self._core.create_submission(create))

    def signal(
        self, task_id: int, token: SignalToken, key: str, value: object
    ) -> TxOp[SignalResult]:
        """Deliver a signal to a task (Pi ``tx.signal``; see ``signals``)."""
        return _op(self._core.signal(task_id, token, key, value))

    def doc(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
        seed: object = OMITTED,
    ) -> TxOp[Draft]:
        return _op(
            self._core.doc(
                raw,
                conversation_id=conversation_id,
                task_id=task_id,
                key=key,
                seed=seed,
            )
        )

    def retire_doc(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
    ) -> TxOp[None]:
        return _op(
            self._core.retire_doc(
                raw, conversation_id=conversation_id, task_id=task_id, key=key
            )
        )


# -- listeners ------------------------------------------------------------------------


@final
class _Listeners:
    """Insertion-ordered listener set by identity (Pi ``Set``); runs no caller hook."""

    __slots__ = ("_items",)

    def __init__(self) -> None:
        self._items: list[Callable[..., object]] = []

    def add(self, fn: Callable[..., object]) -> None:
        if not any(item is fn for item in self._items):
            self._items.append(fn)

    def discard(self, fn: Callable[..., object]) -> list[Callable[..., object]]:
        """Remove ``fn``; returns the old list for the caller to drop unlocked."""
        old = self._items
        self._items = [item for item in old if item is not fn]
        return old

    def copy(self) -> tuple[Callable[..., object], ...]:
        return tuple(self._items)

    def take(self) -> list[Callable[..., object]]:
        """Detach every listener; the caller drops them after unlocking.

        Dropping a last reference can run a caller ``__del__``, which must
        never run under the owner lock.
        """
        items, self._items = self._items, []
        return items


def _is_unstarted(value: object) -> bool:
    return (
        inspect.iscoroutine(value)
        and inspect.getcoroutinestate(value) == inspect.CORO_CREATED
    )


def _close_unstarted(value: object) -> None:
    if _is_unstarted(value):
        cast(Coroutine[Any, Any, Any], value).close()


def _refused_awaitable(result: object, message: str) -> TypeError:
    """A sync callback returned an awaitable: close it if it never started."""
    if _is_unstarted(result):
        cast(Coroutine[Any, Any, Any], result).close()
    return TypeError(message)


# -- the Session -------------------------------------------------------------------------


class _CommitWait(Generic[T]):
    """Select an outcome under the Session seal, deliver it on the caller's loop."""

    def __init__(
        self, owner: SessionLifecycle, select: Callable[[CommitPublication], T | None]
    ) -> None:
        self.owner = owner
        self.select = select
        self.loop = asyncio.get_running_loop()
        self.done: asyncio.Future[T] = self.loop.create_future()
        self._outcome: tuple[T | None, Exception | None] | None = None

    def _claim(
        self, value: T | None = None, error: Exception | None = None
    ) -> _CommitWait[T] | None:
        with self.owner._cond:
            if self._outcome is not None:
                return None
            if self.owner._line_sealed:
                cause = self.owner._failure
                error = SessionClosedError() if cause is None else SessionFailed(cause)
            if value is None and error is None:
                return None
            self._outcome = (value, error)
        return self

    def post_outcome(self) -> None:
        with self.owner._cond:
            outcome = self._outcome
        assert outcome is not None
        try:
            self.loop.call_soon_threadsafe(_deliver_wait, self.done, *outcome)
        except RuntimeError:
            if not self.loop.is_closed():
                raise

    def follow(self, publication: CommitPublication) -> _CommitWait[T] | None:
        try:
            value = self.select(publication)
        except Exception as error:  # noqa: BLE001 - reject just this observation
            return self._claim(error=error)
        # Own observers select on adoption. Host observers run before delivery
        # and may themselves start close without taking this receipt away.
        return self._claim(value)

    def closing(self) -> None:
        if self._claim() is not None:
            self.post_outcome()


@final
class Session(ConversationWatching):
    """Private first internal Session: one mutation line over one owner."""

    __slots__ = (
        "_cache",
        "_close_listeners",
        "_close_change",
        "_commit_listeners",
        "_holds",
        "_hold_timer",
        "_internal_listeners",
        "_now",
        "_owner",
        "_persist_within",
        "_reporter",
        "_telemetry",
        "_phase_loop",
        "_set_timer",
    )

    def __init__(
        self,
        storage: Storage,
        *,
        on_report: OnReport | None = None,
        telemetry: TelemetryContext | None = None,
        now: Callable[[], float] = _clock,
        set_timer: SetTimer | None = None,
        persist_within_ms: float | None = None,
        document_retention_ms: RetentionSource = None,
    ) -> None:
        if not callable(now):
            raise TypeError("Session now must be a millisecond clock")
        if set_timer is not None and not callable(set_timer):
            raise TypeError("Session set_timer must be callable")
        self._set_timer = set_timer
        self._persist_within = persist_within(persist_within_ms)
        # Held documents by incarnation; only line jobs read or write them.
        self._holds: dict[int, HeldDocument] = {}
        self._hold_timer: _HoldTimer | None = None
        self._telemetry = DurableTelemetry(telemetry, on_report)
        self._reporter = self._telemetry.report
        self._phase_loop: asyncio.AbstractEventLoop | None = None
        self._now = safe_now(now, self._report)
        self._owner = SessionLifecycle(storage, self._reporter)
        self._cache = _DocumentCache(
            DocumentRetention(self, self._now, document_retention_ms)
        )
        self._commit_listeners: dict[CommitObservation, None] = {}
        self._internal_listeners = _Listeners()
        self._close_listeners = _Listeners()
        self._close_change: Callable[[SyncTx], None] | None = None
        self._owner._bind_line(self._close_began, self._line_drained, _close_off_loop)
        # Finding held changes at the drain, close takes it off an event loop.
        self._owner._drain_off_loop = lambda: bool(self._holds)

    # -- lifecycle views -------------------------------------------------------

    @property
    def failure(self) -> BaseException | None:
        """The first failure, if the Session failed (internal)."""
        return self._owner.failure

    @property
    def end(self) -> SessionEnd | None:
        """The terminal outcome once Storage closed, else ``None``."""
        return self._owner.end

    def fail(self, error: BaseException) -> None:
        """Internal: fail with ``error``; the first wins and is reported once."""
        self._owner.fail(error)

    # -- commit ----------------------------------------------------------------

    def commit(
        self,
        change: Callable[[SyncTx], T],
        *,
        cancel: CancelView | None = None,
        telemetry: TelemetryContext | None = None,
        persistence: CommitPersistence | None = None,
    ) -> T:
        """Run one atomic transaction on the line from this thread (Pi ``commit``)."""
        return self._commit(
            change, cancel=cancel, persistence=persistence, telemetry=telemetry
        )

    def _commit(
        self,
        change: Callable[[SyncTx], T],
        *,
        cancel: CancelView | None = None,
        conversation_id: int | None = None,
        task_id: int | None = None,
        telemetry: TelemetryContext | None = None,
        persistence: CommitPersistence | None = None,
    ) -> T:
        """Internal sync counterpart of _acommit's existing scoped authority."""
        view = _view(cancel)
        within = deferral(persistence, self._persist_within)
        self._refuse_reentry("commit")
        _refuse_loop_thread("commit", "acommit")
        ticket = self._enter_sync()
        try:
            result = self._run_sync(
                change,
                view,
                conversation_id=conversation_id,
                task_id=task_id,
                within=within,
                telemetry=telemetry,
            )
        except BaseException:
            self._leave(ticket, raising=True)
            raise
        self._leave(ticket, raising=False)
        return result

    def _run_sync(
        self,
        change: Callable[[SyncTx], T],
        view: CancelView | None,
        *,
        publish: bool = True,
        telemetry: TelemetryContext | None = None,
        conversation_id: int | None = None,
        task_id: int | None = None,
        within: float | None = None,
    ) -> T:
        self._grant_checks(view)
        driver = _SyncDriver()
        core = self._core(driver, view, conversation_id, task_id, telemetry)
        try:
            result = change(SyncTx(core))
            if inspect.isawaitable(result):
                raise _refused_awaitable(
                    result, "commit() callback returned an awaitable; use acommit()"
                )
            # A callback that caught a failed read must not commit.
            self._assert_healthy()
        except BaseException:
            core.settle_failure()  # a SyncTx has no pending operations
            raise
        writes = driver.run(core.settle_success())
        if not writes:
            core.discard()
            return result
        if within is not None and self._hold(core, within):
            return result
        taken, writes = self._take_held(core, writes)
        try:
            # Once admitted, caller cancellation does not interrupt settlement.
            seq, rejected = self._store(writes, core)
        except BaseException:
            core.discard()  # _store failed the owner
            raise
        try:
            self._settle_stored(core, writes, seq, rejected, view, publish=publish)
        finally:
            self._release(taken)
        return result

    async def acommit(
        self,
        change: Callable[[AsyncTx], T | Awaitable[T]],
        *,
        cancel: CancelView | None = None,
        telemetry: TelemetryContext | None = None,
        persistence: CommitPersistence | None = None,
    ) -> T:
        """Run one atomic transaction on the line from this task (Pi ``commit``)."""
        return await self._acommit(
            change, cancel=cancel, persistence=persistence, telemetry=telemetry
        )

    async def _acommit(
        self,
        change: Callable[[AsyncTx], T | Awaitable[T]],
        *,
        cancel: CancelView | None = None,
        at_grant: Callable[[], None] | None = None,
        conversation_id: int | None = None,
        task_id: int | None = None,
        telemetry: TelemetryContext | None = None,
        persistence: CommitPersistence | None = None,
    ) -> T:
        """Internal scoped entry; the same line, driver and settlement owner."""
        view = _view(cancel)
        within = deferral(persistence, self._persist_within)
        loop = asyncio.get_running_loop()
        caller = asyncio.current_task()
        self._refuse_reentry("acommit")
        ticket = await self._enter_async(loop, caller)
        owned = False
        core: _TxCore | None = None
        driver: _AsyncDriver | None = None
        prepared: TxOp[tuple[StorageWrite, ...]] | None = None

        def handed_off() -> None:
            # An eager factory can run (and even finish) settlement before
            # create_task returns or raises. The body claims ownership first.
            nonlocal owned
            owned = True

        try:
            self._grant_checks(view)
            if at_grant is not None:
                at_grant()
            driver = _AsyncDriver(loop, partial(_driving, ticket))
            core = self._core(driver, view, conversation_id, task_id, telemetry)
            value: object = change(AsyncTx(core))
            while inspect.isawaitable(value):
                value = await value
            # A callback that caught a failed read must not commit.
            self._assert_healthy()
            # Seal, check pending work and prepare now (eagerly, to the first
            # backend call); the rest is owned, shielded settlement.
            prepared = driver.spawn(core.settle_success())
            settlement = self._settle_async(
                core, prepared, cast(T, value), ticket, handed_off, view, within
            )
            try:
                settle = loop.create_task(settlement)
            except BaseException:
                if not owned:
                    settlement.close()
                raise
            owned = True
            return await self._own(settle, ticket, core.submit_span)
        except BaseException:
            if not owned:
                if core is None or driver is None:
                    self._leave(ticket, raising=True)
                else:
                    pending = (*core.settle_failure(), *driver.pending())
                    if prepared is not None and not prepared.done():
                        pending = (*pending, prepared)
                    # Exceptional cleanup must work even when create_task's
                    # factory caused the failure. Bypass that hook only here;
                    # the owned drain retains the line through cancellation.
                    drain = asyncio.Task(self._drain_async(pending, ticket), loop=loop)
                    await self._own(drain, ticket)
            raise

    def _enter_sync(self) -> _LineTicket:
        ticket = _LineTicket()
        self._owner._line_enter(ticket)
        try:
            self._owner._line_wait(ticket)
        except BaseException:
            # An interrupted waiter never strands the line (a rejected one is
            # gone); a close error stays recorded, never replacing this one.
            self._owner._line_abandon(ticket)
            raise
        return ticket

    async def _enter_async(
        self, loop: asyncio.AbstractEventLoop, caller: object
    ) -> _LineTicket:
        granted: asyncio.Future[None] = loop.create_future()
        ticket = _LineTicket(partial(loop.call_soon_threadsafe, _resolve_wake, granted))
        ticket.tasks = (caller,)
        self._owner._line_enter(ticket)
        try:
            if not self._owner._line_granted(ticket):
                await granted
                if not self._owner._line_granted(ticket):
                    raise RuntimeError("Session line woke a ticket it did not grant")
        except asyncio.CancelledError:
            # Detach at once: unqueue, or pass an unused grant on.
            self._owner._line_abandon(ticket)
            raise
        return ticket

    async def _own(
        self,
        settle: asyncio.Task[T],
        ticket: _LineTicket,
        span: SubmitSpan | None = None,
    ) -> T:
        """Await owned settlement; a cancelled waiter never cuts it."""
        if span is not None:
            span.follow(settle)
        settle.add_done_callback(_retrieved)
        return await asyncio.shield(settle)

    def _settlement_actor(self, ticket: _LineTicket) -> None:
        # Run at the first instruction of the owned body, before caller hooks;
        # registering after create_task returns is too late for eager factories.
        current = _current_task()
        if not any(task is current for task in ticket.tasks):
            ticket.tasks = (*ticket.tasks, current)

    async def _drain_async(
        self, pending: tuple[_Handle[object], ...], ticket: _LineTicket
    ) -> None:
        """After a callback failure: drain pending operations, then leave.

        The callback's error is in flight, so a close error never replaces it.
        """
        self._settlement_actor(ticket)
        try:
            await _wait_all(pending)
        finally:
            self._leave(ticket, raising=True)

    async def _settle_async(
        self,
        core: _TxCore,
        prepared: TxOp[tuple[StorageWrite, ...]],
        result: T,
        ticket: _LineTicket,
        handed_off: Callable[[], None],
        view: CancelView | None,
        within: float | None = None,
    ) -> T:
        handed_off()
        self._settlement_actor(ticket)
        raising = True
        try:
            try:
                writes = await prepared
            except PendingTxOperations as pending:
                await _wait_all(pending.pending)
                raise
            if not writes:
                core.discard()
            elif within is None or not self._hold(core, within):
                taken, writes = self._take_held(core, writes)
                commit = partial(self._store, writes, core)
                try:
                    seq, rejected = await asyncio.get_running_loop().run_in_executor(
                        None, commit
                    )
                except BaseException:
                    core.discard()  # _store failed the owner
                    raise
                try:
                    self._settle_stored(core, writes, seq, rejected, view)
                finally:
                    self._release(taken)
            raising = False
        finally:
            try:
                self._leave(ticket, raising=raising)
            finally:
                core.settled()  # stored reports, also when leaving raises
        return result

    def _store(
        self, writes: tuple[StorageWrite, ...], core: _TxCore | None = None
    ) -> tuple[Seq, BaseException | None]:
        """Store ``writes`` as one batch (deviation D1), judged as Pi's writer does.

        Returns the batch's seq and, for a call that raised after its receipt,
        the call's error: that commit is durable, so it is published first and
        fails the Session after (``_settle_stored``, bridge U08). A Session that
        failed while the call ran raises ``SessionFailed`` with its first error
        and publishes nothing. Without a receipt the owner fails and this
        raises: the call's error, its refusal, or ``RuntimeError`` for a result
        that reports nothing stored and nothing refused. ``core`` notes the
        receipt as it arrives (DE39b), also when this raises.
        """
        receipts: dict[int, Seq] = {}
        receipt = receipts.__setitem__ if core is None else core.receiver(receipts)
        result: CommitResult | None = None
        rejected: BaseException | None = None
        try:
            result = self._owner.storage.commit((writes,), receipt)
        except BaseException as error:  # noqa: BLE001 - judged below, like Pi's writer
            rejected = error
        failed = self._owner.failure
        if failed is not None:
            if rejected is not None and not issubclass(type(rejected), Exception):
                raise rejected  # a process-control exception stays itself
            raise SessionFailed(failed) from failed
        seq = receipts.get(0)
        if seq is not None:
            return seq, rejected
        if type(rejected) is SessionClosedError:
            raise rejected  # refused before the backend; nothing failed
        cause: BaseException
        if rejected is not None:
            cause = rejected
        elif result is not None and result.stored == 0 and result.refused is not None:
            cause = result.refused
        else:
            cause = RuntimeError("Storage committed without adopting the batch")
        self._owner.fail(cause)
        raise cause

    def _settle_stored(
        self,
        core: _TxCore,
        writes: tuple[StorageWrite, ...],
        seq: Seq,
        rejected: BaseException | None,
        context: CancelView | None,
        *,
        publish: bool = True,
    ) -> None:
        """Adopt and publish a stored commit; then fail for its call's error.

        A commit whose storage call raised after its receipt is durable: it is
        published, its waits resolve, and then the Session fails with the call's
        error, which the commit raises (Pi 1.5 writer, bridge U08). Should its
        adoption or the publication scope fail too, the Session still fails
        with the call's error and the commit raises its own error, as Pi's
        writer settles such a part. An own observer's failure is reported
        separately when the storage call also failed (U16).
        """
        try:
            listener_error = self._settle_admitted(
                core, writes, seq, context, publish=publish, cause=rejected
            )
        except BaseException as error:
            if rejected is None:
                self._unknown_outcome(error)
            raise
        if rejected is not None:
            try:
                if listener_error is not None:
                    self._listener_error(listener_error)
            finally:
                self._owner.fail(rejected)
            raise rejected
        if listener_error is not None:
            self._owner.fail(listener_error)

    def _settle_admitted(
        self,
        core: _TxCore,
        writes: tuple[StorageWrite, ...],
        seq: Seq,
        context: CancelView | None,
        *,
        publish: bool = True,
        cause: BaseException | None = None,
    ) -> BaseException | None:
        """Adopt the durable commit, then publish it (Pi #runCommit 757–766).

        ``cause`` is the storage call's error of a stored commit (U08): a
        failure here then fails the Session with it, not with its own error.

        A backend with a publication scope (Pi 1.5 ``Storage.publishing``) runs
        the adoption and publication inside it; it must run them exactly once
        before it returns, since the Session line is held (deviation D1).
        """
        run = partial(
            self._adopt_and_publish, core, writes, seq, publish, cause, context
        )
        if not publish:
            return run()
        return self._scoped_publication(run, cause)

    def _scoped_publication(
        self, run: Callable[[], BaseException | None], cause: BaseException | None
    ) -> BaseException | None:
        """Run adoption and publication once, inside Storage's scope if any."""
        scope = self._owner.storage.publishing
        if scope is None:
            return run()
        ran: list[BaseException | None] = []
        listener_error = None

        def publication() -> None:
            nonlocal listener_error
            if ran:
                raise RuntimeError("Storage.publishing ran the publication twice")
            try:
                listener_error = run()
            except BaseException as error:  # noqa: BLE001 - raised to the committer below
                ran.append(error)
            else:
                ran.append(None)

        try:
            scope(publication)
        except BaseException as error:
            # A scope that raises is a Storage bug (Pi #abandon): fail the owner.
            self._owner.fail(error if cause is None else cause)
            raise
        if not ran:
            missing = RuntimeError(
                "Storage.publishing returned without the publication"
            )
            self._owner.fail(missing if cause is None else cause)
            raise missing
        if ran[0] is not None:
            raise ran[0]
        return listener_error

    def _adopt_and_publish(
        self,
        core: _TxCore,
        writes: tuple[StorageWrite, ...],
        seq: Seq,
        publish: bool,
        cause: BaseException | None,
        context: CancelView | None,
    ) -> BaseException | None:
        try:
            documents = core.adopt(seq)
            stored = core.stored_changes(documents)
        except BaseException as error:
            # Storage already committed; memory would stay behind it.
            self._owner.fail(error if cause is None else cause)
            raise
        if publish:
            return self._publish(
                seq,
                core.table_changes(writes),
                documents,
                context,
                stored,
                core.telemetry,
            )
        return None

    # -- deferred commits (Pi 1.5 #hold/#storeHolds/#armHoldTimer, bridge U20) --

    @property
    def held_documents(self) -> int:
        """How many incarnations have held changes (Pi ``documentCacheSizes.held``)."""
        return len(self._holds)

    def _hold(self, core: _TxCore, within: float) -> bool:
        """Hold a deferred commit: adopt it in memory and queue its changes."""
        plans = core.holdable(self._holds.get)
        if plans is None:
            return False
        try:
            # Before adoption: a failing clock fails only this commit, and a
            # Session that failed meanwhile refuses it.
            deadline = self._now() + within
            self._assert_healthy()
        except BaseException:
            core.discard()
            raise
        try:
            changes = core.adopt_held()
            self._record_holds(plans, deadline)
        except BaseException as error:
            # As for a stored commit: memory could not adopt it, or adopted
            # what no hold records; Storage would miss it.
            self._owner.fail(error)
            raise
        try:
            self._arm_hold_timer()
        except BaseException as error:
            # A process-control interrupt after adoption: the timer is armed,
            # but the commit's outcome is not what its caller sees.
            self._owner.fail(error)
            raise
        self._publish_held(changes)
        return True

    def _record_holds(self, plans: tuple[Any, ...], deadline: float) -> None:
        for plan in plans:
            loaded, prepared = plan.loaded, plan.prepared
            assert loaded is not None and prepared is not None
            hold = self._holds.get(loaded.record.id)
            if hold is None:
                hold = HeldDocument(
                    plan.key,
                    loaded.record,
                    plan.version,
                    plan.conversation_id,
                    deadline,
                )
                self._holds[loaded.record.id] = hold
                self._cache.pin(plan.key)
            hold.push(cast(list[Any], prepared.ops.thaw()))
            if plan.checkpoint:
                hold.base = True
            hold.deadline = min(hold.deadline, deadline)

    def _take_held(
        self, core: _TxCore, writes: tuple[StorageWrite, ...]
    ) -> tuple[tuple[HeldDocument, ...], tuple[StorageWrite, ...]]:
        if not self._holds:
            return (), writes
        taken, batch = core.take_held(self._holds.get)
        return (taken, batch) if taken else ((), writes)

    def _release(self, holds: tuple[HeldDocument, ...]) -> None:
        """After their store: forget ``holds``, unpin, move the timer on."""
        if not holds:
            return
        for hold in holds:
            if self._holds.get(hold.record.id) is hold:
                del self._holds[hold.record.id]
                self._cache.unpin(hold.key)
        self._arm_hold_timer()

    def _arm_hold_timer(self) -> None:
        """Keep one timer for the earliest deadline; once fired it stays.

        The clock is read after adoption, so an overdue hold stores as soon as
        the line is free. A clock that raises arms the timer at once: an
        ``Exception`` is reported, anything else re-raised after arming, so
        no hold is ever left without a timer.
        """
        if self._owner._line_sealed:
            return  # Close stores what is held itself.
        at = min((hold.deadline for hold in self._holds.values()), default=math.inf)
        armed = self._hold_timer
        if armed is not None and (armed.fired or armed.at == at):
            return
        interrupted: BaseException | None = None
        now = at
        if at != math.inf:
            try:
                now = self._now()  # safe_now: a raising host clock is reported
            except BaseException as error:  # noqa: BLE001 - re-raised once armed
                interrupted = error
        self._hold_timer = None
        try:
            if armed is not None:
                self._disarm(armed)
        finally:
            # An interrupted disarm still leaves the next hold its timer.
            if at != math.inf:
                self._install_hold_timer(at, max(0.0, at - now))
        if interrupted is not None:
            raise interrupted

    def _install_hold_timer(self, at: float, delay: float) -> None:
        timer = _HoldTimer(at)

        def due() -> None:
            if timer.fired:
                return
            timer.fired = True
            self._deadline_due(timer)

        # The job fences on identity; it runs on the line only after this.
        timer.disarm, interrupted = self._arm(due, delay)
        self._hold_timer = timer
        if interrupted is not None:
            raise interrupted

    def _disarm(self, timer: _HoldTimer) -> None:
        """Cancel ``timer``; a host disarm that raises is reported, not raised."""
        try:
            timer.disarm()
        except Exception as error:  # noqa: BLE001 - its job is fenced anyway
            self._report(Report("host_error", error, callback="setTimer"))

    def _arm(
        self, callback: Callable[[], None], delay: float
    ) -> tuple[Callable[[], None], BaseException | None]:
        """Arm ``callback``; also the interrupt of a host arm, to re-raise.

        A host arm that raises falls back to an own timer, so a held change
        always has one: an ``Exception`` is reported, anything else (such as
        ``CancelledError``) is returned for the caller to raise once the
        timer is installed, as is a reporter's interrupt while reporting.
        A duplicate delivery is harmless (``fired``).
        """
        interrupted: BaseException | None = None
        if self._set_timer is not None:
            try:
                disarm = self._set_timer(callback, delay)
            except Exception as error:  # noqa: BLE001 - fall back to an own timer
                try:
                    self._report(Report("host_error", error, callback="setTimer"))
                except BaseException as report:  # noqa: BLE001 - raised once armed
                    interrupted = report
            except BaseException as error:  # noqa: BLE001 - re-raised once armed
                interrupted = error
            else:
                if disarm is not None:
                    return disarm, None
        # A longer wait overflows the timer thread; firing early only stores
        # the held changes before their deadline.
        timer = threading.Timer(min(delay / 1000, threading.TIMEOUT_MAX), callback)
        timer.daemon = True
        timer.start()
        return timer.cancel, interrupted

    def _deadline_due(self, timer: _HoldTimer) -> None:
        """Store every held document as a line job, off any event loop."""

        def job() -> None:
            if self._hold_timer is not timer:
                return  # superseded or cleared: a stale delivery stores nothing
            self._hold_timer = None
            try:
                self._store_holds()
            except SessionClosedError as error:
                # Storage refused the batch before the backend while the
                # Session is open: nothing would store it again on time.
                self.fail(error)
                raise
            self._arm_hold_timer()

        def run() -> None:
            try:
                self._on_line_sync("store_held", job)
            except (SessionClosedError, SessionFailed):
                pass  # Close stores what is held; a failed Session stores nothing.
            except Exception as error:  # noqa: BLE001 - a timer has no caller
                self.fail(error)

        # Run inline only off any event loop and off the line: a host timer
        # may deliver at once from inside the commit that armed it.
        holder = self._owner._line_holder()
        on_line = holder is not None and holder.thread == threading.get_ident()
        if _running_loop() is None and not on_line:
            run()
        else:
            threading.Thread(target=run, name="pipy-durable-held", daemon=True).start()

    def _store_holds(self) -> None:
        """On the line: store every held document in one Storage commit.

        Memory has them already, so only host commit observers see the store.
        A failure fails the Session, as every Storage failure does.
        """
        prepared = self._prepare_held()
        if prepared is not None:
            seq, rejected = self._store(prepared[1])
            self._settle_held(prepared, seq, rejected)

    async def _store_holds_async(self) -> bool:
        """``_store_holds`` with the Storage call off the loop; True if any.

        The line stays owned through storage and settlement, even when the
        caller is cancelled; settlement and publication run on the loop.
        """
        prepared = self._prepare_held()
        if prepared is None:
            return False
        loop = asyncio.get_running_loop()
        store = loop.run_in_executor(None, self._store, prepared[1])
        cancelled = False
        while True:
            try:
                seq, rejected = await asyncio.shield(store)
                break
            except asyncio.CancelledError:
                cancelled = True
                if store.done():
                    seq, rejected = store.result()
                    break
        self._settle_held(prepared, seq, rejected)
        if cancelled:
            raise asyncio.CancelledError()
        return True

    def _prepare_held(self) -> _HeldBatch | None:
        holds = tuple(self._holds.values())
        if not holds or self._owner.failure is not None:
            return None
        writes, changes, values = [], [], []
        for hold in holds:
            cached = self._cache.get(hold.key)
            assert cached is not None and cached.record.id == hold.record.id
            content, ops = hold.take([], cached.value)
            writes.append(
                StorageWrite(
                    {
                        "type": "document.change",
                        "id": hold.record.id,
                        "content": content,
                    }
                )
            )
            changes.append(
                DocumentChanged(
                    hold.record, hold.conversation_id, hold.version, cached.value, ops
                )
            )
            values.append((cached, content["kind"] == "base"))
        return holds, tuple(writes), tuple(changes), tuple(values)

    def _settle_held(
        self, prepared: _HeldBatch, seq: Seq, rejected: BaseException | None
    ) -> None:
        holds, _, changes, values = prepared

        def adopt() -> BaseException | None:
            for hold, (cached, base) in zip(holds, values, strict=True):
                count = 0 if base else cached.deltas_since_base + 1
                self._cache.swap(
                    hold.key,
                    cached,
                    CommittedDocument(
                        cached.record, cached.version, cached.value, count
                    ),
                )
            self._release(holds)
            with self._owner._cond:
                has_hosts = bool(self._commit_listeners)
            if has_hosts:
                publication = CommitPublication(seq, changes)
                self._advance_commit_observers(publication, None)
            return None

        self._scoped_publication(adopt, rejected)
        if rejected is not None:
            self._owner.fail(rejected)
            raise rejected

    def _unknown_outcome(self, error: BaseException) -> None:
        # A process-control exception during settlement leaves the durable
        # outcome unknown (Python-only): fail the owner; the first cause wins.
        if not issubclass(type(error), Exception):
            self._owner.fail(error)

    def _core(
        self,
        driver: Any,
        view: CancelView | None,
        conversation_id: int | None = None,
        task_id: int | None = None,
        telemetry: TelemetryContext | None = None,
    ) -> _TxCore:
        storage = self._owner.storage
        return _TxCore(
            storage if view is None else storage.reading(view),
            self._cache,
            driver,
            now=self._now,
            healthy=self._assert_healthy,
            telemetry=telemetry,
            inject=self._telemetry.inject,
            conversation_id=conversation_id,
            task_id=task_id,
        )

    def _grant_checks(self, view: CancelView | None) -> None:
        """Pi ``#runCommit``: health first, then the caller's cancel view."""
        self._assert_healthy()
        if view is not None and view.cancelled:
            raise CommitCancelled()

    def owns_transaction(self, tx: object) -> bool:
        """Pi ``ownsTransaction``: an exact async transaction of this Session.

        A wrapper, a synchronous transaction or one of another Session is
        refused, so an in-commit admission joins only its caller's commit.
        """
        return type(tx) is AsyncTx and tx._core._cache is self._cache

    def _assert_healthy(self) -> None:
        failure = self._owner.failure
        if failure is not None:
            raise SessionFailed(failure) from failure

    def _leave(self, ticket: _LineTicket, *, raising: bool) -> None:
        try:
            self._cache.retention.sweep()  # DE27e: evict idle documents first
        finally:
            pending = self._owner._line_leave(ticket)
        if pending is not None and not raising:
            raise pending

    def _refuse_reentry(self, method: str) -> None:
        thread, current = threading.get_ident(), _current_task()
        holder = self._owner._line_holder()
        if holder is None:
            return
        # Async identities are loop-thread confined. No foreign thread reads
        # tasks/actor; no await or caller hook separates the snapshot and test.
        if holder.thread != thread:
            return
        if holder.wake is None:
            raise ReentrantSessionCall(method)
        if current is not None and (
            current is holder.actor or any(task is current for task in holder.tasks)
        ):
            raise ReentrantSessionCall(method)

    # -- read-only line jobs and snapshots ----------------------------------------

    def unload_documents(self) -> None:
        """Drop committed document residency on the line; retained snapshots live.

        Held changes are stored first, so a later access reloads them.
        """
        self._owner._assert_usable()
        self._on_line_sync("unload_documents", self._unload)

    async def aunload_documents(self) -> None:
        """Queue committed document unloading on the same line as acommit()."""
        self._owner._assert_usable()
        unloaded: bool = await self._on_line_async(
            "aunload_documents", self._unload_async
        )
        del unloaded

    def _unload(self) -> None:
        self._store_holds()
        self._cache.clear()

    async def _unload_async(self) -> bool:
        # The held batch's Storage call runs off the loop; the line stays ours.
        await self._store_holds_async()
        self._cache.clear()
        return True

    def read_on_line(self, job: Callable[[], T]) -> T:
        """Run a read-only job on the line (Pi ``readOnLine``)."""
        self._owner._assert_usable()
        return self._on_line_sync("read_on_line", job)

    async def aread_on_line(self, job: Callable[[], T | Awaitable[T]]) -> T:
        """Run a read-only job on the line from this task (Pi ``readOnLine``)."""
        self._owner._assert_usable()
        return await self._on_line_async("aread_on_line", job)

    def snapshot(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
    ) -> CommittedDocument | None:
        """The committed incarnation at ``raw``'s address (Pi raw ``snapshot``)."""
        self._owner._assert_usable()
        key, address = _resolve(raw, conversation_id, task_id, key)
        loaded = self._hit(raw, key)
        if loaded is None:
            storage, cache = self._owner.storage, self._cache
            loaded = self._on_line_sync(
                "snapshot",
                lambda: _drive(_load_document(storage, cache, raw, key, address)),
            )
        return checked(raw, loaded)

    async def asnapshot(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
    ) -> CommittedDocument | None:
        """``snapshot()`` from this task; a miss loads on the line."""
        self._owner._assert_usable()
        key, address = _resolve(raw, conversation_id, task_id, key)
        loaded = self._hit(raw, key)
        if loaded is None:
            storage, cache = self._owner.storage, self._cache
            driver = _AsyncDriver(asyncio.get_running_loop())
            loaded = await self._on_line_async(
                "asnapshot",
                lambda: driver.run(_load_document(storage, cache, raw, key, address)),
            )
        return checked(raw, loaded)

    def snapshot_as_of(
        self, raw: Token, *, conversation_id: int, at: int, key: object = OMITTED
    ) -> CommittedDocument | None:
        """Pi ``snapshotAsOf``: ``raw`` as of entry ``at``; never cached (DE27b)."""
        read = as_of_read(self._owner, raw, conversation_id, at, key)
        return self._on_line_sync("snapshot_as_of", lambda: _drive(read()))

    async def asnapshot_as_of(
        self, raw: Token, *, conversation_id: int, at: int, key: object = OMITTED
    ) -> CommittedDocument | None:
        """``snapshot_as_of()`` from this task; the read runs on the line."""
        read = as_of_read(self._owner, raw, conversation_id, at, key)
        run = _AsyncDriver(asyncio.get_running_loop()).run
        return await self._on_line_async("asnapshot_as_of", lambda: run(read()))

    def _hit(self, raw: Token, key: Any) -> CommittedDocument | None:
        cached = self._cache.get(key)
        return cached if cached is not None and cached.version == raw.version else None

    def _on_line_sync(self, method: str, job: Callable[[], T]) -> T:
        self._refuse_reentry(method)
        _refuse_loop_thread(method, "a" + method)
        ticket = self._enter_sync()
        try:
            self._assert_healthy()
            value = job()
            if inspect.isawaitable(value):
                raise _refused_awaitable(
                    value, f"{method}() job returned an awaitable; use a{method}()"
                )
        except BaseException:
            self._leave(ticket, raising=True)
            raise
        self._leave(ticket, raising=False)
        return value

    async def _on_line_async(
        self, method: str, job: Callable[[], T | Awaitable[T]]
    ) -> T:
        self._refuse_reentry(method)
        loop = asyncio.get_running_loop()
        ticket = await self._enter_async(loop, asyncio.current_task())
        try:
            self._assert_healthy()
            value: object = job()
            while inspect.isawaitable(value):
                value = await value
        except BaseException:
            self._leave(ticket, raising=True)
            raise
        self._leave(ticket, raising=False)
        return cast(T, value)

    # -- listeners and publication -----------------------------------------------

    async def _wait_for_commit(self, read: Callable[[], T | None]) -> T:
        """Sample on the line, then follow publications until the sample is ready.

        A non-None sample belongs to that publication even if the next commit
        changes it again. Only the delivery runs on the caller's event loop.
        """
        return await self._wait_on_line(read, lambda _: read())

    async def _wait_on_line(
        self,
        read: Callable[[], T | None | Awaitable[T | None]],
        select: Callable[[CommitPublication], T | None],
    ) -> T:
        waiter = _CommitWait(self._owner, select)
        with ExitStack() as subscriptions:

            async def acquire() -> T | None:
                # A queued read may finish at close, but a queued wait must
                # still check the seal even when its record is now terminal.
                self._owner._assert_usable()
                sample = read()
                value = await sample if inspect.isawaitable(sample) else sample
                if value is None:
                    subscriptions.callback(self._follow_commits(waiter.follow))
                    subscriptions.callback(self.subscribe_close(waiter.closing))
                else:
                    self._owner._assert_usable()
                return value

            try:
                value: T | None = await self.aread_on_line(acquire)
                return value if value is not None else await waiter.done
            finally:
                waiter.done.cancel()

    def observe_commits(self, observer: CommitObserver) -> CommitObservation:
        """Observe each stored commit until detached or ended by the Session."""
        if not callable(getattr(observer, "advance", None)) or not callable(
            getattr(observer, "end", None)
        ):
            raise TypeError("Expected a commit observer with advance and end")
        observation = CommitObservation(self, observer)
        with self._owner._cond:
            failure = self._owner._failure
            if failure is not None:
                raise SessionFailed(failure) from failure
            if self._owner._line_sealed:
                raise SessionClosedError()
            if observation._loop is self._phase_loop:
                observation._loop = None
            self._commit_listeners[observation] = None
        return observation

    def _follow_commits(
        self, listener: Callable[[CommitPublication], object]
    ) -> Callable[[], None]:
        """Follow adoption first. A returned continuation runs after all host observers."""
        return self._subscribe(self._internal_listeners, listener)

    def subscribe_close(self, listener: Callable[[], object]) -> Callable[[], None]:
        """Observe close synchronously when it begins, also on failure."""
        return self._subscribe(self._close_listeners, listener)

    def _subscribe(
        self, listeners: _Listeners, listener: Callable[..., object]
    ) -> Callable[[], None]:
        if not callable(listener):
            raise TypeError("Expected a listener callable")
        owner = self._owner
        with owner._cond:
            # Pi ``assertUsable`` and the add are one step under the owner lock.
            failure, sealed = owner._failure, owner._line_sealed
            if failure is None and not sealed:
                listeners.add(listener)
        if failure is not None:
            raise SessionFailed(failure) from failure
        if sealed:
            raise SessionClosedError()

        def unsubscribe() -> None:
            with owner._cond:
                dropped = listeners.discard(listener)
            del dropped  # released outside the owner lock

        return unsubscribe

    def _publish(
        self,
        seq: Seq,
        tables: tuple[StorageWrite, ...],
        documents: tuple[DocumentCommitChange, ...],
        context: CancelView | None,
        stored: tuple[DocumentCommitChange, ...] | None = None,
        telemetry: TelemetryContext | None = None,
    ) -> BaseException | None:
        self._telemetry.published(telemetry, tables)
        with self._owner._cond:
            internal = self._internal_listeners.copy()
            has_hosts = bool(self._commit_listeners)
        if not internal and not has_hosts:
            return None  # Pi: no listener, no publication
        publication = CommitPublication(seq, (*tables, *documents))
        # Host observers get what Storage got: held changes this commit
        # stored too (Pi 1.5 ``AdoptedDocuments.stored``).
        durable = (
            publication
            if stored is None or stored is documents
            else CommitPublication(seq, (*tables, *stored))
        )
        # The commit is durable: a failing listener neither fails the commit
        # nor skips the others (Pi #publish 806–816).
        selected: list[_CommitWait[Any]] = []
        after_hosts: list[Callable[[], object]] = []

        def follow(listener: Callable[..., object]) -> object:
            result = listener(publication)
            if isinstance(result, _CommitWait):
                selected.append(result)
                return None
            if callable(result):
                after_hosts.append(result)
                return None
            return result

        first_error = None
        try:
            for listener in internal:
                error = self._call_listener(partial(follow, listener), self._owner.fail)
                if first_error is None:
                    first_error = error
            self._advance_commit_observers(durable, context, telemetry)
        finally:
            # Even a process-control interrupt cannot strand a receipt already
            # selected by an own observer. These only post to waiter loops.
            for waiter in selected:
                waiter.post_outcome()
        for continuation in after_hosts:
            error = self._call_listener(continuation, self._owner.fail)
            if first_error is None:
                first_error = error
        return first_error

    def _advance_commit_observers(
        self,
        publication: CommitPublication,
        context: CancelView | None,
        telemetry: TelemetryContext | None = None,
    ) -> None:
        with self._owner._cond:
            hosts = tuple(self._commit_listeners)
        for observation in hosts:
            observation._advance(publication, context, telemetry)

    def _close_began(self) -> None:
        """Owner close-begin hook: run the close listeners once (Pi #notifyClose)."""
        with self._owner._cond:
            listeners = self._close_listeners.take()
        for listener in listeners:
            self._contained(listener, self._listener_error)

    def _line_drained(self) -> None:
        """Owner line-drained hook: Pi's close job clears listeners and documents."""
        with self._owner._cond:
            change, healthy = self._close_change, self._owner._failure is None
        try:
            if healthy:
                # After the commits admitted before close: store what is held.
                self._store_holds()
            if change is not None and healthy:
                self._run_sync(change, None, publish=False)
        except BaseException as error:
            self.fail(error)
            raise
        finally:
            self._clear_line_state()

    def _clear_line_state(self) -> None:
        """Release listener/cache state even when the final rewrite fails."""
        with self._owner._cond:
            observers = tuple(self._commit_listeners)
            failure = self._owner._failure
            dropped = (
                self._internal_listeners.take(),
                self._close_listeners.take(),
            )
        del dropped  # a listener's __del__ never runs under the owner lock
        timer, self._hold_timer = self._hold_timer, None
        if timer is not None:
            self._disarm(timer)
        self._holds.clear()
        self._cache.clear()
        end = CommitObserverEnd(
            "failed", RuntimeError("session closed") if failure is None else failure
        )
        first_interrupt = None
        for observer in observers:
            try:
                observer._release(end)
            except BaseException as error:  # noqa: BLE001 - finish ending every observer
                if first_interrupt is None:
                    first_interrupt = error
        if first_interrupt is not None:
            raise first_interrupt

    def _contained(
        self, run: Callable[[], object], on_error: Callable[[BaseException], None]
    ) -> None:
        error = self._call_listener(run, on_error)
        if error is not None:
            on_error(error)

    def _call_listener(
        self, run: Callable[[], object], on_rejection: Callable[[BaseException], None]
    ) -> BaseException | None:
        """Return a synchronous error. A future rejection is delivered separately."""
        try:
            result = run()
        except Exception as error:  # noqa: BLE001 - routed, never fails the runner
            return error
        except BaseException as error:
            # Memory may now be behind storage: fail, and let it propagate.
            self._owner.fail(error)
            raise
        if inspect.iscoroutine(result):
            if _is_unstarted(result):
                result.close()
            return TypeError("Session listeners are synchronous")
        elif asyncio.isfuture(result):
            result.add_done_callback(partial(_future_outcome, on_rejection))
        elif inspect.isawaitable(result):
            return TypeError("Session listeners are synchronous")

        return None

    def _listener_error(self, error: BaseException) -> None:
        _report_listener(self._reporter, error)

    def _report(
        self,
        report: Report,
        ctx: TelemetryContext | None = None,
        label: str | None = None,
    ) -> None:
        """Deliver one report to the Session's sink (Pi ``safeReport``), an
        event of ``ctx`` with the resolved extension ``label`` when given."""
        sink = self._reporter
        if ctx is not None:
            sink = partial(self._telemetry.report, ctx=ctx, extension=label)
        safe_report(sink, report)

    # -- close ---------------------------------------------------------------------

    def close(
        self, *, cancel: CancelView | None = None, timeout: float | None = None
    ) -> None:
        """Seal the line, settle accepted work, close Storage once, and wait.

        From inside a close listener (Pi's nested ``close()``) it requests close
        and returns without waiting.
        """
        if not self._owner._in_close_hook():
            self._refuse_reentry("close")
            _refuse_loop_thread("close", "aclose")
        self._owner.close(cancel, timeout)

    async def aclose(self) -> None:
        """``close()`` from this task; cancelling the wait keeps the seal and drain."""
        if self._owner._in_close_hook():
            self._owner.request_close()  # Pi's nested close: never waits on itself
            return
        self._refuse_reentry("aclose")
        self._owner.request_close()
        await self._closed()
        error = self._owner._close_error
        if error is not None:
            raise error

    def request_close(self) -> None:
        """Seal the line and start close without waiting; allowed anywhere."""
        self._owner.request_close()

    def wait_closed(
        self, *, cancel: CancelView | None = None, timeout: float | None = None
    ) -> SessionEnd:
        """Wait for the terminal outcome without requesting close."""
        self._refuse_close_hook("wait_closed")
        self._refuse_reentry("wait_closed")
        _refuse_loop_thread("wait_closed", "await_closed")
        return self._owner.wait_closed(cancel, timeout)

    async def await_closed(self) -> SessionEnd:
        """Wait from this task for the terminal outcome (Pi ``closed``)."""
        self._refuse_close_hook("await_closed")
        self._refuse_reentry("await_closed")
        await self._closed()
        end = self._owner.end
        assert end is not None
        return end

    def _refuse_close_hook(self, method: str) -> None:
        # No end exists while a close listener runs: a wait would wait for itself.
        if self._owner._in_close_hook():
            raise ReentrantSessionCall(method)

    async def _closed(self) -> None:
        loop = asyncio.get_running_loop()
        done: asyncio.Future[None] = loop.create_future()
        wake = partial(loop.call_soon_threadsafe, _resolve_wake, done)
        if self._owner._when_closed(wake):
            try:
                await done
            finally:
                self._owner._forget_closed(wake)


def _close_off_loop(run: Callable[[], object]) -> bool:
    """Owner close runner: never run a backend close on an event-loop thread.

    On a running loop the claimed close becomes owned work in the loop's
    default executor (joined by ``asyncio.run``), so a blocking backend close
    never blocks the loop and a close that waits for a loop task completes. Its
    outcome is shared through the owner (``_close_error``, the end); no line
    leave or commit waits for it. A process-control exception escaping it (a
    reporter's) is not delivered to any one closer: it goes to the loop's
    exception handler. Elsewhere, or once that executor is shut down, the
    claimer runs the close inline.
    """
    loop = _running_loop()
    if loop is None:
        return False
    try:
        future = loop.run_in_executor(None, partial(_background_close, loop, run))
    except RuntimeError:  # the default executor is already shut down
        return False
    future.add_done_callback(_retrieved)
    return True


def _background_close(
    loop: asyncio.AbstractEventLoop, run: Callable[[], object]
) -> None:
    """Run a claimed close on an executor thread; never drop what escapes it."""
    try:
        run()
    except BaseException as error:  # noqa: BLE001 - reported, never swallowed
        context = {
            "message": "Session background close raised; it reaches no closer",
            "exception": error,
        }
        try:
            loop.call_soon_threadsafe(loop.call_exception_handler, context)
        except RuntimeError:  # the loop is closed: no handler can run any more
            _report_unhandled(error)


def _report_unhandled(error: BaseException) -> None:
    """Last resort once the loop is closed; never raises.

    The thread excepthook (public, accepts ``threading.ExceptHookArgs``; the
    default one prints the traceback to stderr). If a custom hook fails, the
    traceback is printed to stderr directly.
    """
    try:
        threading.excepthook(
            threading.ExceptHookArgs(
                (type(error), error, error.__traceback__, threading.current_thread())
            )
        )
    except BaseException:  # noqa: BLE001 - a failing hook falls back to stderr
        try:
            traceback.print_exception(error, file=sys.stderr)
        except BaseException:  # noqa: BLE001, S110 - the fallback never raises
            pass


def _refuse_loop_thread(method: str, alternative: str) -> None:
    """Sync entries that may wait for the line never block an event loop."""
    if _running_loop() is not None:
        raise RuntimeError(
            f"Session.{method}() would block the event loop; use {alternative}()"
        )
