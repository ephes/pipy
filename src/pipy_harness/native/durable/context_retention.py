"""Kept scheduler contexts (DE27f, Pi 1.5 ``contextRetentionMs``).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/harness/``
``scheduler.ts`` (``#contexts``, ``#settleIdle``, ``#expireContexts``,
``#scheduleExpiry``, ``#contextRetentionMs``) and ``context.ts``
(``readContextFrom``) at f9a26365568127461c47a07a37dcb42c140a3ac5, MIT
Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

``TaskRuntime.context()`` keeps each conversation's last read range (its
bounds, the visible entries from the head marker through the tail, and the
derived view). A later read by any task with the same head marker scans only
the entries committed after the kept tail; a read at or below the tail scans
none. A conversation keeps its range while busy and, once idle (no live
ordinary foreground task below it, the ``await_idle`` predicate), for the
retention; ``0`` drops it once idle. Kept ranges are a cache: never
persisted, dropped at close, and every view equals a whole read.

Python spelling, documented decisions (see the DE27f work order):

* The bounds and the scan of newer entries both run on the Session line, so
  a kept range is never advanced from publications (Pi ``advanceRange``).
  Entries at or below a kept tail never change.
* The view is derived in full over the kept entries; only Storage scans are
  saved. A read at the kept tail returns the kept view (views are immutable).
* Idleness is the scheduler's scoped index (``idle_scopes.py``, DE31g): a
  publication that writes a task settles only the kept conversations whose
  idleness it flipped, after dropping the expired ones, oldest idle first
  (``_order``, kept sorted also when the clock goes back). The idle check
  and the store run under one lock (taken before the scheduler's guard,
  never after), so a settle cannot slip between a read's idle check and its
  store.
* An entry commit into a kept idle conversation whose expiry (fixed when it
  went idle) passed drops it there, as Pi; an idle wait's sample drops what
  is due (Pi: the reconcile pass a wait asks for), so a host that declines
  timers still drops expired ranges.
* The retention is the scheduler's ``context_retention_ms`` (milliseconds or
  a getter), else the agent source's settings, else ten minutes, read at
  every check. A value that is not milliseconds (``None``, NaN, a negative
  number, a bool, a non-number) means the default; a getter that raises
  means ``0`` and is reported (Pi). Expiry uses the retention of the check.
* The expiry timer goes through the scheduler's foreground timers (host
  ``set_timer``, else the phase loop, whose thread is a daemon). It is armed
  and disarmed only on the phase loop: a settle or close on another thread
  posts the re-arm there.
"""

from __future__ import annotations

import asyncio
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from .context import (
    EMPTY_VIEW,
    SCAN_PAGE_SIZE,
    ContextBounds,
    ContextView,
    _query,
    _range_query,
    _record_id,
    context_bounds,
    derive_context,
)
from .records import EntryRecord
from .session import SessionClosedError, SessionFailed
from .storage import EntryQuery, StorageWrite

if TYPE_CHECKING:
    from .generation_agent import AgentSource
    from .scheduler import TaskScheduler, _Invocation
    from .session_core import CommitPublication

__all__ = (
    "DEFAULT_CONTEXT_RETENTION_MS",
    "ContextRange",
    "ContextView",
    "KeptContexts",
    "context_retention",
    "read_range",
    "retention_getter",
)

DEFAULT_CONTEXT_RETENTION_MS: Final = 600_000.0


def context_retention(ms: object) -> float:
    """A retention as given, when it is milliseconds, 0 or more; else the default."""
    if type(ms) in (int, float) and not math.isnan(ms) and ms >= 0:  # type: ignore[arg-type,operator]
        return float(ms)  # type: ignore[arg-type]
    return DEFAULT_CONTEXT_RETENTION_MS


def retention_getter(given: object, agent: AgentSource | None) -> Callable[[], object]:
    """The scheduler's retention source: ``given``, else the agent's settings."""
    if given is not None:
        return given if callable(given) else lambda: given
    if agent is not None:
        from .agent_settings import current_settings

        settings = current_settings(agent.settings)
        return lambda: settings().context_retention_ms
    return lambda: DEFAULT_CONTEXT_RETENTION_MS


@dataclass(frozen=True, slots=True)
class ContextRange:
    """One kept read: bounds, visible entries oldest first, and their view."""

    bounds: ContextBounds
    entries: tuple[EntryRecord, ...]
    view: ContextView


def _head(bounds: ContextBounds) -> int | None:
    return None if bounds.head is None else bounds.head.id


def _scan(storage: Any, query: EntryQuery) -> tuple[EntryRecord, ...]:
    entries: list[EntryRecord] = []
    cursor = None
    while True:
        page = storage.scan_entries(query, SCAN_PAGE_SIZE, cursor)
        entries.extend(page.items)
        cursor = page.next
        if cursor is None:
            return tuple(entries)


def read_range(
    storage: Any,
    conversation_id: int,
    at: int | None,
    previous: ContextRange | None,
) -> tuple[ContextView, ContextRange | None]:
    """Pi ``readContextFrom`` on one Storage view (run it on the line)."""
    bounds = context_bounds(storage, conversation_id, at)
    if bounds is None:
        return EMPTY_VIEW, None
    if previous is None or _head(previous.bounds) != _head(bounds):
        entries = _scan(storage, _range_query(conversation_id, bounds))
    elif bounds.tail == previous.bounds.tail:
        return previous.view, previous
    elif bounds.tail < previous.bounds.tail:
        entries = tuple(e for e in previous.entries if e.id <= bounds.tail)
    else:
        newer = _query(
            conversation_id,
            minEntryId=previous.bounds.tail + 1,
            maxEntryId=bounds.tail,
            order="ascending",
        )
        entries = previous.entries + _scan(storage, newer)
    kept = ContextRange(bounds, entries, derive_context(bounds, entries))
    return kept.view, kept


class _Kept:
    __slots__ = ("expires_at", "idle_since", "range")

    def __init__(self, range: ContextRange) -> None:
        self.range = range
        self.idle_since: float | None = None
        self.expires_at = math.inf


class KeptContexts:
    """The scheduler's kept context ranges, per conversation."""

    def __init__(self, scheduler: TaskScheduler, given: object) -> None:
        self._scheduler = scheduler
        self._source = retention_getter(given, scheduler._agent)
        self._lock = threading.Lock()
        self._kept: dict[int, _Kept] = {}
        # Idle kept conversations by idle start, oldest first (Pi #idleOrder).
        self._order: dict[int, float] = {}
        self._newest = -math.inf
        self._timer: tuple[float, Callable[[], None]] | None = None
        self._observer = self._observe
        self._subscribed = False
        self._closed = False
        self._rearm_posted = False

    def retention(self) -> float:
        """The current retention; a raising source means 0 (Pi), reported."""
        try:
            value = self._source()
        except Exception as error:  # noqa: BLE001 - kept contexts are only a cache
            from .reports import Report
            from .scheduler_reports import report

            report(self._scheduler, Report("host_error", error, callback="settings"))
            return 0.0
        return context_retention(value)

    def conversations(self) -> tuple[int, ...]:
        """The conversations with a kept range (a test diagnostic)."""
        with self._lock:
            return tuple(sorted(self._kept))

    async def read(
        self, invocation: _Invocation, conversation_id: object, at: object
    ) -> ContextView:
        scheduler = self._scheduler
        scheduler._check(invocation)
        cid = _record_id(conversation_id, "a conversation")
        point = None if at is None else _record_id(at, "an entry")
        storage = scheduler._session._owner.storage
        with self._lock:
            kept = self._kept.get(cid)
        previous = None if kept is None else kept.range
        view, range = await scheduler._session.aread_on_line(
            lambda: read_range(storage, cid, point, previous)
        )
        if range is not None:
            self._keep(invocation, cid, range)
        return view

    def _keep(self, invocation: _Invocation, cid: int, range: ContextRange) -> None:
        scheduler = self._scheduler
        with scheduler._guard:
            if invocation.ended or scheduler._owner._line_sealed:
                return
        if not self._subscribe():
            return
        retention, now = self.retention(), scheduler._now()
        with self._lock:
            kept = self._kept.get(cid)
            if self._closed or (
                kept is not None and kept.range.bounds.tail > range.bounds.tail
            ):
                return
            # Under the lock: a settle that lands between the idle check and
            # the store would otherwise miss this range (check-then-mutate).
            idle = self._idle(cid)
            if idle and retention <= 0:
                self._drop(cid)
            else:
                entry = _Kept(range)
                self._kept[cid] = entry
                if not idle:
                    self._order.pop(cid, None)
                elif kept is not None and kept.idle_since is not None:
                    entry.idle_since, entry.expires_at = (
                        kept.idle_since,
                        kept.expires_at,
                    )
                else:
                    self._mark_idle(cid, entry, now, retention)
            self._schedule(now, retention)

    def _subscribe(self) -> bool:
        with self._lock:
            if self._subscribed or self._closed:
                return not self._closed
            self._subscribed = True
        session = self._scheduler._session
        try:
            session._follow_commits(self._observer)
            session.subscribe_close(self._close)
        except (SessionClosedError, SessionFailed):
            self._close()
            return False
        return True

    def _idle(self, cid: int) -> bool:
        scheduler = self._scheduler
        with scheduler._guard:
            return scheduler._scopes.idle(cid)

    def _mark_idle(self, cid: int, kept: _Kept, now: float, retention: float) -> None:
        """Pi ``#markIdle``: append to the order, re-sorted when the clock went back."""
        kept.idle_since, kept.expires_at = now, now + retention
        self._order.pop(cid, None)
        self._order[cid] = now
        if len(self._order) == 1 or now >= self._newest:
            self._newest = now
            return
        self._order = dict(sorted(self._order.items(), key=lambda item: item[1]))

    def _drop(self, cid: int) -> None:
        self._kept.pop(cid, None)
        self._order.pop(cid, None)

    def _observe(self, publication: CommitPublication) -> Callable[[], None] | None:
        with self._lock:  # a read storing its first range races this check
            if not self._kept:
                return None
            entries = False
            for change in publication.changes:
                if type(change) is not StorageWrite:
                    continue
                head = change.head
                if head.type in ("task", "conversation"):
                    # After the scheduler's own observer applied the scopes;
                    # a conversation write flips nothing but expires and re-arms.
                    with self._scheduler._guard:
                        seq, flipped = self._scheduler._scopes.changed
                    if seq != publication.seq:
                        flipped = frozenset(self._kept)
                    return lambda: self._settle(flipped)
                if head.type == "entry" and head.conversation_id in self._kept:
                    entries = True
            if entries:
                self._expire_entries(publication)
        return None

    def _expire_entries(self, publication: CommitPublication) -> None:
        """Pi: an entry commit drops an idle range whose expiry passed
        (entry-only commits settle nothing; a host may decline the timer)."""
        now = self._scheduler._now()
        for change in publication.changes:
            if type(change) is StorageWrite and change.head.type == "entry":
                kept = self._kept.get(cast(int, change.head.conversation_id))
                if kept is not None and kept.expires_at <= now:
                    self._drop(cast(int, change.head.conversation_id))

    def _settle(self, flipped: frozenset[int]) -> None:
        """Pi ``#settleIdle``: expire first, then start or end the idle
        periods of the kept conversations whose idleness flipped."""
        now, retention = self._scheduler._now(), self.retention()
        with self._lock:
            self._expire(now, retention)
            for cid in flipped & self._kept.keys():
                kept = self._kept[cid]
                if not self._idle(cid):
                    kept.idle_since, kept.expires_at = None, math.inf
                    self._order.pop(cid, None)
                elif retention <= 0:
                    self._drop(cid)
                elif kept.idle_since is None:
                    self._mark_idle(cid, kept, now, retention)
            self._schedule(now, retention)

    def expire_due(self) -> None:
        """Drop what is due now (an idle wait's sample; Pi's reconcile pass)."""
        with self._lock:
            if not self._order:
                return
        now, retention = self._scheduler._now(), self.retention()
        with self._lock:
            self._expire(now, retention)
            self._schedule(now, retention)

    def _expire(self, now: float, retention: float) -> None:
        """Oldest idle first; zero retention drops every idle range."""
        for cid, since in list(self._order.items()):
            if retention > 0 and now - since < retention:
                break
            self._drop(cid)

    def _on_loop(self) -> bool:
        try:
            return asyncio.get_running_loop() is self._scheduler._loop
        except RuntimeError:
            return False

    def _schedule(self, now: float, retention: float) -> None:
        """Arm one timer for the earliest expiry (under the lock).

        Timers are armed and disarmed only on the phase loop (its fallback
        ``call_later`` is not thread-safe); a settle from a host-thread
        commit posts the re-arm there.
        """
        if not self._on_loop():
            if not self._rearm_posted:
                self._rearm_posted = True
                self._scheduler._post(self._rearm)
            return
        first = next(iter(self._order.values()), None)
        at = first + retention if first is not None and not self._closed else math.inf
        if self._timer is not None and self._timer[0] == at:
            return
        if self._timer is not None:
            self._timer[1]()
            self._timer = None
        if math.isfinite(at):
            disarm = self._scheduler._timers.arm(self._fire, at - now)
            self._timer = (at, disarm)

    def _rearm(self) -> None:
        now, retention = self._scheduler._now(), self.retention()
        with self._lock:
            self._rearm_posted = False
            self._schedule(now, retention)

    def _fire(self) -> None:
        now, retention = self._scheduler._now(), self.retention()
        with self._lock:
            self._timer = None
            self._expire(now, retention)
            self._schedule(now, retention)

    def _close(self) -> None:
        with self._lock:
            self._closed = True
            self._kept.clear()
            self._order.clear()
            on_loop = self._on_loop()
            timer = self._timer
            if on_loop:
                self._timer = None
        if timer is not None:
            if on_loop:
                timer[1]()
            else:
                self._post_rearm()

    def _post_rearm(self) -> None:
        """Disarm on the phase loop; a stopped loop has no timer left."""
        with self._lock:
            if self._rearm_posted:
                return
            self._rearm_posted = True
        self._scheduler._post(self._rearm)
