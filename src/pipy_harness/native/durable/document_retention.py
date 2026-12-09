"""Bounded Session document cache (DE27e, Pi 1.5 document retention).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/session/session.ts``
(``documentRetention``, ``#touchDocument``, ``#scheduleDocumentSweep``,
``#sweepDocuments``, ``#pinDocument``) at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

The Session cache is bounded by use: a cached document that is not pinned
leaves it once it was not used (read, loaded, adopted) for the retention
period, and the next access loads it from Storage again, migrating in memory
as a cold load does. Pinned documents never leave: those with held changes
(deferred commits) and incarnations an observer attached (``attach``, held
by every DE28a document observer). The Session's ``tx._DocumentCache`` reports each use
and removal to its ``DocumentRetention`` and drops what a sweep expires. Eviction runs only on the Session line, right before
a line job passes the line on, so no transaction ever loses a document it
holds. A timer for the oldest idle document queues an empty line job when
no other job comes; the job's own line exit sweeps.

Python spelling, documented decisions:

* The retention is a number of milliseconds, ``0`` or more (``math.inf``
  keeps documents), or a getter returning one, read at every use, so a host
  settings change applies at the next use. Anything else (``None``, a
  negative number, NaN, a bool, a non-number, a getter that raises) means
  the default, ten minutes. A clock that raises counts as the wall clock:
  cache bookkeeping never changes the outcome of the operation it follows.
* A hot document moves to the back of the idle order at most once per
  granule, a tenth of the retention up to 1 s (Pi): it may leave up to a
  granule early, which costs a reload.
* Timers go through the Session's ``_arm`` (host ``set_timer``, else a daemon
  timer thread). Pi keeps no timer where the host declines one; native falls
  back to its own, as for held changes. A use off the line (a snapshot hit)
  may arm the timer from the reading thread.
* ``unload_documents()`` and close clear the order and disarm the timer.
"""

from __future__ import annotations

import asyncio
import math
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from .documents import Key as _Key
from .reports import Report
from .session import SessionClosedError, SessionFailed
from .tx import _clock

if TYPE_CHECKING:
    from .session_core import Session
    from .tx import _DocumentCache

DEFAULT_DOCUMENT_RETENTION_MS: Final = 600_000.0
_default_retention = DEFAULT_DOCUMENT_RETENTION_MS

RetentionSource = float | Callable[[], object] | None


def set_default_document_retention(ms: float) -> None:
    """Internal, for tests: the retention of every Session keeping the default."""
    global _default_retention
    _default_retention = ms


def document_retention(ms: object) -> float:
    """A retention as given, when it is milliseconds, 0 or more; else the default."""
    if type(ms) in (int, float) and not math.isnan(ms) and ms >= 0:  # type: ignore[arg-type,operator]
        return float(ms)  # type: ignore[arg-type]
    return _default_retention


class _Sweep:
    """The pending eviction: a timer for the oldest idle document."""

    __slots__ = ("at", "disarm", "fired")

    def __init__(self, at: float) -> None:
        self.at = at
        self.disarm: Callable[[], None] | None = None
        self.fired = False


class DocumentRetention:
    """Idle order, pins and the sweep of one Session's document cache."""

    __slots__ = (
        "_attached",
        "_cache",
        "_idle",
        "_lock",
        "_now",
        "_retention",
        "_session",
        "_sweep",
        "sweeps",
    )

    def __init__(
        self, session: Session, now: Callable[[], float], retention: RetentionSource
    ) -> None:
        self._session = session
        self._now = now
        self._retention = retention
        self._cache: _DocumentCache | None = None
        self._lock = threading.Lock()
        # Cached, unpinned documents by address, oldest use first, with its time.
        self._idle: dict[_Key, float] = {}
        # Observers attached per incarnation (record ID); such one never leaves.
        self._attached: dict[int, int] = {}
        self._sweep: _Sweep | None = None
        # Line jobs queued by sweep timers so far (Pi ``documentCacheSizes.sweeps``).
        self.sweeps = 0

    def bind(self, cache: _DocumentCache) -> None:
        self._cache = cache

    # -- settings ------------------------------------------------------------------

    def retention_ms(self) -> float:
        source = self._retention
        try:
            return document_retention(source() if callable(source) else source)
        except Exception:  # noqa: BLE001 - bookkeeping never fails its operation
            return document_retention(None)

    def _time(self) -> float:
        try:
            now = self._now()
        except Exception:  # noqa: BLE001 - a raising clock counts as now
            return _clock()
        return now if type(now) in (int, float) and not math.isnan(now) else _clock()

    # -- cache hooks (outside the cache lock) ---------------------------------------

    def used(self, key: _Key, record_id: int, pinned: bool) -> None:
        """A use of the cached incarnation ``record_id`` at ``key``."""
        if pinned:
            return
        now, retention = self._time(), self.retention_ms()
        with self._lock:
            at = self._touch(key, record_id, now, retention)
        self._schedule(at, now)

    def forget(self, key: _Key) -> None:
        """``key`` left the cache or was pinned by held changes."""
        with self._lock:
            self._idle.pop(key, None)

    def reset(self) -> None:
        """The cache was cleared (unload, close): no order, no timer."""
        with self._lock:
            self._idle.clear()
            sweep, self._sweep = self._sweep, None
        self._disarm(sweep)

    def attach(self, key: _Key, record_id: int) -> Callable[[], None]:
        """Pin incarnation ``record_id`` for one observer; the release unpins once."""
        with self._lock:
            self._attached[record_id] = self._attached.get(record_id, 0) + 1
            if self._cached_id(key) == record_id:
                self._idle.pop(key, None)
        released = False

        def release() -> None:
            nonlocal released
            with self._lock:
                if released:
                    return
                released = True
                count = self._attached.get(record_id, 1) - 1
                if count > 0:
                    self._attached[record_id] = count
                    return
                self._attached.pop(record_id, None)
            cached = self._cached(key)
            if cached is not None and cached[0] == record_id:
                self.used(key, record_id, cached[1])

        return release

    def sizes(self) -> dict[str, int]:
        """Internal, for tests: cached, idle, attached and held counts, sweep jobs."""
        cache = self._cache
        assert cache is not None
        with cache._lock:
            cached, held = len(cache._documents), len(cache._pinned)
        with self._lock:
            return {
                "cached": cached,
                "idle": len(self._idle),
                "attached": len(self._attached),
                "held": held,
                "sweeps": self.sweeps,
            }

    def _cached(self, key: _Key) -> tuple[int, bool] | None:
        """The cached record ID at ``key`` and whether held changes pin it."""
        cache = self._cache
        if cache is None:
            return None
        with cache._lock:
            document = cache._documents.get(key)
            pinned = key in cache._pinned
        return None if document is None else (document.record.id, pinned)

    def _cached_id(self, key: _Key) -> int | None:
        cached = self._cached(key)
        return None if cached is None else cached[0]

    def _touch(
        self, key: _Key, record_id: int, now: float, retention: float
    ) -> float | None:
        """Under the lock: note a use; the time to arm a sweep for, if any."""
        if record_id in self._attached:
            # Also drop an order entry a use off the line left behind.
            self._idle.pop(key, None)
            return None
        since = self._idle.get(key)
        if since is not None and now - since < min(1_000.0, retention / 10):
            return None
        self._idle.pop(key, None)
        self._idle[key] = now
        # A pending sweep comes first unless the retention was shortened since.
        sweep = self._sweep
        if sweep is None or sweep.at > now + retention:
            return self._next(retention)
        return None

    def _next(self, retention: float) -> float | None:
        """Under the lock: when the oldest idle document expires, if earlier."""
        for since in self._idle.values():
            at = since + retention
            if math.isinf(at):
                return None
            sweep = self._sweep
            return at if sweep is None or sweep.at > at else None
        return None

    # -- eviction ----------------------------------------------------------------------

    def sweep(self) -> None:
        """On the line, before it passes on: evict expired idle documents."""
        now, retention = self._time(), self.retention_ms()
        expired = now - retention
        with self._lock:
            gone = []
            for key, since in self._idle.items():
                if since > expired:
                    break
                gone.append(key)
            for key in gone:
                del self._idle[key]
            if gone and self._cache is not None:
                # Under both locks (this order only): the incarnation cached
                # now decides, so a late use of an older one never evicts an
                # attached one.
                self._cache.expire(gone, self._attached.__contains__)
            at = self._next(retention)
        self._schedule(at, now)

    def _schedule(self, at: float | None, now: float) -> None:
        if at is None or self._session._owner._line_sealed:
            return  # Close clears the cache itself.
        sweep = _Sweep(at)
        with self._lock:
            current = self._sweep
            if current is not None and current.at <= at:
                return
            self._sweep = sweep
        self._disarm(current)
        disarm, interrupted = self._session._arm(
            lambda: self._due(sweep), max(0.0, at - now)
        )
        with self._lock:
            sweep.disarm = disarm
            stale = self._sweep is not sweep and not sweep.fired
        if stale:
            self._disarm(sweep)
        if interrupted is not None:
            raise interrupted

    def _disarm(self, sweep: _Sweep | None) -> None:
        if sweep is None or sweep.disarm is None:
            return
        try:
            sweep.disarm()
        except Exception as error:  # noqa: BLE001 - its job is fenced anyway
            self._session._report(Report("host_error", error, callback="setTimer"))

    def _due(self, sweep: _Sweep) -> None:
        """A sweep timer fired: queue one empty line job, whose exit sweeps."""
        with self._lock:
            if sweep.fired or self._sweep is not sweep:
                return
            sweep.fired = True
            self.sweeps += 1
        session = self._session

        def job() -> None:
            with self._lock:
                if self._sweep is sweep:
                    self._sweep = None

        def run() -> None:
            try:
                session._on_line_sync("sweep_documents", job)
            except (SessionClosedError, SessionFailed):
                pass  # Close clears the cache; a failed Session keeps nothing.
            except Exception as error:  # noqa: BLE001 - a timer has no caller
                job()  # the next use arms a new sweep
                session._listener_error(error)

        # Inline only off any event loop and off the line, as for held changes.
        holder = session._owner._line_holder()
        on_line = holder is not None and holder.thread == threading.get_ident()
        if _running_loop() is None and not on_line:
            run()
        else:
            threading.Thread(target=run, name="pipy-durable-sweep", daemon=True).start()


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None
