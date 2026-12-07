"""Chord watch handles: serialized delivery with folded operations (DE28b).

Semantics adapted from Pi durable 1.5.0 ``packages/chord/src/watch.ts``
(``WatchHandle``, ``WatchLifecycle``, ``Watch``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A watch holds its acquisition ``value`` until ``start(listener)``; then one
listener call runs at a time, never inline. Frames its source gives before
``start`` or while a call runs wait folded (``PendingOps``): the next call has
the newest value, the folded operations of every frame since the previous
call (``[["r", value]]`` past 10,000 pending operations), ``retired`` when any
of them was a retirement. A frame delivered alone is the source's own call. A
watch ends once (``WatchEnd``): ``stopped`` by ``stop()``, ``aborted`` when its
acquisition ``CancelView`` is cancelled, ``ended`` or ``failed`` by its source,
``listener_error`` when the listener raises. Termination drops what is pending
and every reference into the source; a call already running keeps running and
is not joined. ``value`` stays the last value delivered.

Python spelling, documented decisions (docs/specs/2026-12-07-durable-de28-slices.md):

* The listener is ``listener(call, context)``; ``context`` is always ``None``
  (native commit contexts carry only cancellation, which a watch must not
  inherit). It may be a coroutine function; its awaitable is awaited before
  the next call.
* Calls run on the loop the watch was acquired on while it runs, else on the
  private observer loop shared with Session observers
  (``session_core._observe_awaitable``). The source feeds the watch from the
  Session line thread; a lock guards the watch's state.
* Pi's ``closed`` promise is ``end`` (``None`` while open), ``wait_closed()``
  and ``await_closed()``; ``stop()`` returns the end at once, the first one if
  the watch had already ended.
* Durable sources never send a ``failed`` call, so the recoverable-failure
  half of Chord's ``Watch`` (``fail()``) is not ported.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import threading
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar, final

from ..agent.json_values import OwnedJson
from .document_observers import WatchEnd, WatchValue
from .pending_ops import REPLACE, PendingOps

if TYPE_CHECKING:
    from .session import CancelLatch, CancelView


class _Value(Protocol):
    def thaw(self) -> Any: ...


V = TypeVar("V", bound=_Value)
_V_co = TypeVar("_V_co", bound=_Value, covariant=True)


class _Call(Protocol[_V_co]):
    @property
    def value(self) -> _V_co: ...
    @property
    def ops(self) -> OwnedJson: ...
    @property
    def retired(self) -> bool: ...


C = TypeVar("C", bound=_Call[Any])

WatchListener = Callable[[C, None], Awaitable[object] | object]

_STOPPED = WatchEnd("stopped")
_ABORTED = WatchEnd("aborted")
_ENDED = WatchEnd("ended")


@final
class Watch(Generic[V, C]):
    """Pi ``WatchHandle`` of a value ``V`` given in calls ``C``.

    ``DocumentWatch`` watches an ``OwnedJson`` document with ``WatchValue``
    calls, ``ConversationWatch`` a ``ConversationView`` with ``ViewValue``
    calls; ``call`` builds a folded call, whose root replacement is the
    newest value's ``thaw()``.
    """

    __slots__ = (
        "__weakref__",
        "_cancel",
        "_closed",
        "_detach",
        "_end",
        "_ending",
        "_listener",
        "_lock",
        "_make_call",
        "_lone",
        "_loop",
        "_newest",
        "_ops",
        "_pending",
        "_report",
        "_retired",
        "_running",
        "_scheduled",
        "_started",
        "_value",
        "_when_ended",
    )

    def __init__(
        self,
        value: V,
        detach: Callable[[], None],
        report: Callable[[BaseException], None],
        loop: asyncio.AbstractEventLoop | None,
        call: Callable[[V, OwnedJson, bool], C],
    ) -> None:
        self._lock = threading.Lock()
        self._value = value
        self._make_call = call
        self._detach: Callable[[], None] | None = detach
        self._report: Callable[[BaseException], None] | None = report
        self._loop = loop
        self._closed: concurrent.futures.Future[WatchEnd] = concurrent.futures.Future()
        self._listener: WatchListener[C] | None = None
        self._started = self._scheduled = self._running = self._ending = False
        self._end: WatchEnd | None = None
        self._cancel: tuple[CancelLatch, Callable[[], None]] | None = None
        self._when_ended: list[Callable[[], None]] = []
        # Pending: one queue of operations, the source's call while it is the
        # only frame, the newest value, and whether a frame was a retirement.
        self._ops = PendingOps()
        self._lone: C | None = None
        self._newest: V | None = None
        self._pending = False
        self._retired = False

    # -- the handle ---------------------------------------------------------------

    @property
    def value(self) -> V:
        """The acquisition value before start, then the last value delivered."""
        return self._value

    @property
    def end(self) -> WatchEnd | None:
        """The watch's end once it ended, else ``None`` (Pi ``closed``)."""
        return self._end

    def start(self, listener: WatchListener[C]) -> None:
        """Install the sole listener; it is never called inline."""
        if not callable(listener):
            raise TypeError("Expected a watch listener")
        with self._lock:
            if self._started:
                raise RuntimeError("Watch is already started")
            if self._end is not None:
                raise RuntimeError("Watch is stopped")
            self._started = True
            self._listener = listener
            go = self._schedule()
        if go:
            self._spawn()

    def stop(self) -> WatchEnd:
        """Idempotently stop future calls; the watch's end (the first one)."""
        self._terminate(_STOPPED)
        return self._closed.result()

    def wait_closed(self, *, timeout: float | None = None) -> WatchEnd:
        """Block until the watch ends; ``TimeoutError`` after ``timeout`` seconds."""
        return self._closed.result(timeout)

    async def await_closed(self) -> WatchEnd:
        """Wait from this task until the watch ends; cancelling the wait ends nothing."""
        return await asyncio.shield(asyncio.wrap_future(self._closed))

    def __repr__(self) -> str:
        return f"Watch(end={self._end!r})"

    # -- the source side ----------------------------------------------------------

    def _advance(self, call: C) -> None:
        """Queue the source's frame ``call``; it runs on the Session line."""
        with self._lock:
            if self._end is not None or self._ending:
                return
            self._lone = None if self._pending else call
            self._ops.push(call.ops)
            self._newest = call.value
            self._pending = True
            if call.retired:
                self._retired = True
            go = self._started and self._schedule()
        if go:
            self._spawn()

    def _end_after_delivery(self) -> None:
        """The source sends nothing more: deliver what is pending, then end ``ended``.

        Until then the watch stays attached, so a close, ``stop()``, a
        cancellation or a raising listener still end it first; a watch never
        started keeps what is pending until one of them or ``start()``.
        """
        with self._lock:
            if self._end is not None or self._ending:
                return
            self._ending = True
            done = not self._running and not self._pending
        if done:
            self._terminate(_ENDED)

    def _observe_cancel(self, view: CancelView | None) -> None:
        """End the watch ``aborted`` once ``view`` is cancelled; installed once."""
        if view is None:
            return
        latch = view._latch
        callback = self._aborted
        with self._lock:
            if self._end is not None:
                return
            self._cancel = (latch, callback)
        if not latch._on_cancel(callback):
            self._terminate(_ABORTED)
        elif self._end is not None:
            latch._off_cancel(callback)  # it ended meanwhile

    def _on_end(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` once when the watch ends (now, if it has ended)."""
        with self._lock:
            if self._end is None:
                self._when_ended.append(callback)
                return
        callback()

    def _terminate(self, end: WatchEnd) -> None:
        """End once: detach, drop what is pending and every source reference."""
        with self._lock:
            if self._end is not None:
                return
            self._end = end
            detach, self._detach = self._detach, None
            self._report = self._listener = None
            self._ops.take()
            self._lone = self._newest = None
            self._pending = self._retired = False
            cancel, self._cancel = self._cancel, None
            hooks, self._when_ended = self._when_ended, []
        if cancel is not None:
            cancel[0]._off_cancel(cancel[1])
        if detach is not None:
            detach()
        self._closed.set_result(end)
        for hook in hooks:
            hook()

    # -- delivery -----------------------------------------------------------------

    def _aborted(self) -> None:
        self._terminate(_ABORTED)

    def _schedule(self) -> bool:
        """Under the lock: whether a delivery has to be spawned."""
        if self._scheduled or self._running or self._end is not None:
            return False
        self._scheduled = True
        return True

    def _spawn(self) -> None:
        from .session_core import _observe_awaitable

        try:
            _observe_awaitable(self._run(), self._loop, self._failed)
        except Exception as error:  # noqa: BLE001 - no loop to deliver on
            self._failed(error)

    async def _run(self) -> None:
        """Call the listener until nothing is pending; what arrives meanwhile folds."""
        with self._lock:
            self._scheduled = False
            if self._running or self._end is not None or not self._started:
                return
            self._running = running = True
        ending = False
        try:
            while True:
                with self._lock:
                    listener = self._listener
                    if self._end is not None or listener is None:
                        break
                    if not self._pending:
                        ending = self._ending
                        self._running = running = False
                        break
                    call = self._next()
                    self._value = call.value
                try:
                    result = listener(call, None)
                    del call
                    if inspect.isawaitable(result):
                        await result
                    del result
                except Exception as error:  # noqa: BLE001 - a listener fault ends only this watch
                    self._failed(error)
                    break
        finally:
            if running:
                with self._lock:
                    self._running = False
        if ending:
            self._terminate(_ENDED)

    def _next(self) -> C:
        """Under the lock, while something is pending: the next call."""
        lone, value, retired = self._lone, self._newest, self._retired
        batch = self._ops.take()
        self._lone = self._newest = None
        self._pending = self._retired = False
        if lone is not None:
            return lone  # one frame never folds or overflows
        assert value is not None
        ops = OwnedJson([["r", value.thaw()]]) if batch is REPLACE else batch
        assert type(ops) is OwnedJson
        return self._make_call(value, ops, retired)

    def _failed(self, error: BaseException) -> None:
        """The listener raised (or its delivery could not run): report, then end."""
        with self._lock:
            report = self._report if self._end is None else None
        if report is None:
            return
        try:
            report(error)
        finally:
            self._terminate(WatchEnd("listener_error", error))


DocumentWatch = Watch[OwnedJson, WatchValue]


class WatchFeed(Generic[V, C]):
    """A source's observer of one watch: it hands each frame to the watch.

    The source registers the feed before the watch exists (on the line), and
    a close may begin on another thread in between: an end that arrives
    before ``bind()`` is kept and ends the watch when it is bound (review
    round 1 of DE28d). Frames never arrive before ``bind()``: the
    acquisition holds the line.
    """

    __slots__ = ("_early", "_lock", "watch")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.watch: Watch[V, C] | None = None
        self._early: WatchEnd | None = None

    def bind(self, watch: Watch[V, C]) -> None:
        """Feed ``watch`` from now on; an end that came first ends it now."""
        with self._lock:
            self.watch = watch
            early, self._early = self._early, None
        if early is not None:
            watch._terminate(early)

    def advance(self, call: C, _context: object, /) -> None:
        watch = self.watch
        if watch is not None:
            watch._advance(call)

    def end(self, end: WatchEnd, /) -> None:
        with self._lock:
            watch = self.watch
            if watch is None:
                if self._early is None:
                    self._early = end
                return
        watch._terminate(end)
