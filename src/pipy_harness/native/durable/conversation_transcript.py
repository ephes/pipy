"""The client transcript over conversation views (DE28d, Pi 1.5 ``ConversationTranscript``).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/harness/transcript.ts``
(``ConversationTranscript``, ``TranscriptItem``, ``TranscriptView``,
``EntryLoader``) and spec §9.3 at f9a26365568127461c47a07a37dcb42c140a3ac5,
MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

What a client has of one conversation: every entry it got from a view or
fetched, and the gaps between. A layer over any ``ConversationView``, wherever
it comes from: ``merge()`` takes every value of the view and returns it with
the client's whole transcript as ``items`` instead of the window. Entries
never change once committed, so the transcript only grows; a window that
dropped its oldest entries keeps them here.

A window whose ``before`` lies past the newest entry the client has does not
continue it (after a stall, an overflow or a reconnect): the entries in
between become a gap. Nothing counts entries or computes ranges from entry
IDs, which have holes; only exclusive bounds become the inclusive bounds of an
entry query. After a drop, a new watch with ``resume`` as its window continues
the transcript.

A merge costs O(items) and never re-sorts or re-fetches; a merge,
``load_earlier()`` or ``fill_gap()`` that adds nothing returns the previous
``items``. Concurrent ``load_earlier()`` calls, or ``fill_gap()`` calls for one
gap, share one load, so a placeholder that stays visible does not fetch twice.

Python spelling, documented decisions (docs/specs/2026-12-07-durable-de28-slices.md):

* Pure: no Session, no lock, no thread. One event loop owns a transcript;
  ``merge()`` is synchronous, ``load_earlier()`` and ``fill_gap()`` return the
  shared ``asyncio.Future`` of their load (Pi's shared promise), so they need
  a running loop. A load that fails (also a loader raising before it returns
  an awaitable) fails that future and is retried by the next call.
* The loader is ``loader(query, limit, cancel)``: ``query`` a dict of
  ``minEntryId``/``maxEntryId``/``order`` (an ``EntryQuery`` tree without the
  conversation), ``cancel`` the caller's ``CancelView`` (Pi's ``Context``),
  passed through. It returns a page (``items`` in query order, ``next`` set
  when more follow) or an awaitable of one. ``entry_loader(session, id)``
  reads a Session's committed entries on its line.
* Items are frozen records with Pi's ``kind``: ``TranscriptEntry``,
  ``TranscriptGap`` (``after``, ``up_to``: entries strictly between are
  missing) and ``EARLIER``; ``items`` is a tuple.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, final

from ..agent.json_values import OwnedJson
from .conversation_views import ConversationView, ConversationWindow
from .records import ConversationRecord, EntryRecord
from .session import CancelView, WaitCancelled
from .storage import EntryQuery

if TYPE_CHECKING:
    from .session_core import Session

DEFAULT_PAGE_SIZE: Final = 50
_NONE: Final = float("-inf")


@dataclass(frozen=True, slots=True)
class TranscriptEntry:
    """One entry of the transcript."""

    entry: EntryRecord
    kind: Literal["entry"] = field(default="entry", init=False)


@dataclass(frozen=True, slots=True)
class TranscriptGap:
    """Entries strictly between ``after`` and ``up_to`` are missing: call ``fill_gap()``."""

    after: int
    up_to: int
    kind: Literal["gap"] = field(default="gap", init=False)


@dataclass(frozen=True, slots=True)
class TranscriptEarlier:
    """The transcript continues above: call ``load_earlier()``. Always the first item."""

    kind: Literal["earlier"] = field(default="earlier", init=False)


EARLIER: Final = TranscriptEarlier()

TranscriptItem = TranscriptEntry | TranscriptGap | TranscriptEarlier


@dataclass(frozen=True, slots=True, eq=False)
class TranscriptView:
    """The view as a renderer sees it: the client's whole transcript as ``items``."""

    conversation: ConversationRecord
    docs: Mapping[str, OwnedJson]
    items: tuple[TranscriptItem, ...]


class EntryPage(Protocol):
    """A loaded page: entries in query order; ``next`` is set when more follow."""

    @property
    def items(self) -> Sequence[EntryRecord]: ...
    @property
    def next(self) -> object: ...


EntryLoader = Callable[
    [dict[str, Any], int, CancelView | None], EntryPage | Awaitable[EntryPage]
]


def entry_loader(session: Session, conversation_id: int) -> EntryLoader:
    """A loader of the conversation's committed entries, read on ``session``'s line.

    Async: it pages through ``scan_entries`` (fork-aware, as the view reads
    them) from the awaiting task; a cancelled ``cancel`` raises ``WaitCancelled``.
    """
    if type(conversation_id) is not int:
        raise TypeError("Expected a conversation ID")

    async def load(
        query: dict[str, Any], limit: int, cancel: CancelView | None
    ) -> EntryPage:
        if cancel is not None and cancel.cancelled:
            raise WaitCancelled("entry load was cancelled")
        owned = EntryQuery({**query, "conversationId": conversation_id})
        storage = session._owner.storage
        return await session.aread_on_line(partial(storage.scan_entries, owned, limit))

    return load


@final
class ConversationTranscript:
    """Pi ``ConversationTranscript``: one client's transcript of one conversation."""

    __slots__ = (
        "_earlier",
        "_entries",
        "_filling",
        "_gaps",
        "_ids",
        "_items",
        "_last",
        "_load",
        "_low",
        "_page_size",
        "_started",
        "_tail",
        "_view",
    )

    def __init__(
        self, load: EntryLoader, *, page_size: int = DEFAULT_PAGE_SIZE
    ) -> None:
        if not callable(load):
            raise TypeError("Expected an entry loader")
        if type(page_size) is not int or not 1 <= page_size < 2**53:
            raise ValueError(f"Page size must be an integer >= 1, got {page_size!r}")
        self._load = load
        self._page_size = page_size
        # Every entry held, in ID order, as items, and their IDs.
        self._entries: list[TranscriptEntry] = []
        self._ids: set[int] = set()
        # Gaps in ID order; each is an immutable item, replaced when it shrinks.
        self._gaps: list[TranscriptGap] = []
        self._started = False
        # Exclusive lower bound of the known range: entries at or below it are
        # not loaded; ``-inf`` at the start.
        self._low: float = _NONE
        # Inclusive upper bound of the known range: the newest entry, or a
        # later empty window's ``before``.
        self._tail: float = _NONE
        self._items: tuple[TranscriptItem, ...] = ()
        self._last: ConversationView | None = None
        self._view: TranscriptView | None = None
        self._earlier: asyncio.Future[TranscriptView] | None = None
        self._filling: dict[tuple[int, int], asyncio.Future[TranscriptView]] = {}

    @property
    def newest(self) -> int | None:
        """The ID the transcript reaches: its newest entry, or a later empty window's ``before``.

        None before the first merge and for an empty transcript.
        """
        return None if self._tail == _NONE else int(self._tail)

    @property
    def resume(self) -> ConversationWindow | None:
        """The window that resumes this transcript after a drop.

        ``from_`` right after ``newest``, so a new watch returns only what was
        missed when it fits its window, otherwise its newest entries and a
        gap; an empty window for an empty transcript; None before the first
        merge. Combine it with bounds through ``dataclasses.replace``.
        """
        if not self._started:
            return None
        newest = self.newest
        return (
            ConversationWindow()
            if newest is None
            else ConversationWindow(from_=newest + 1)
        )

    def merge(self, view: ConversationView) -> TranscriptView:
        """Take one value of the view: its window's entries join the transcript."""
        if type(view) is not ConversationView:
            raise TypeError("Expected a ConversationView")
        self._last = view
        entries, before = view.entries, view.before
        low = _NONE if before is None else before
        high = entries[-1].id if entries else low
        self._cover(low, high, entries)
        return self._result()

    def load_earlier(
        self, cancel: CancelView | None = None
    ) -> asyncio.Future[TranscriptView]:
        """Load the page before the oldest entry held; without anything earlier, the view."""
        loop = asyncio.get_running_loop()
        if self._last is None:
            return _failed(
                loop, RuntimeError("ConversationTranscript: merge a view first")
            )
        if self._low == _NONE:
            return _done(loop, self._result())
        if self._earlier is not None:
            return self._earlier
        loading = loop.create_task(self._load_earlier(int(self._low), cancel))
        self._earlier = loading

        def settled(_: object) -> None:
            if self._earlier is loading:
                self._earlier = None

        loading.add_done_callback(settled)
        return loading

    async def _load_earlier(
        self, low: int, cancel: CancelView | None
    ) -> TranscriptView:
        query = {"maxEntryId": low, "order": "descending"}
        page = await self._page(query, cancel)
        items = list(reversed(page.items))
        # No next page, or an empty one: the transcript starts here.
        if page.next is None or not items:
            self._cover(_NONE, low, items)
        else:
            self._cover(items[0].id - 1, low, items)
        return self._result()

    def fill_gap(
        self, gap: TranscriptGap, cancel: CancelView | None = None
    ) -> asyncio.Future[TranscriptView]:
        """Load the next page of ``gap``, shrinking it from its start, or removing it.

        A gap that has shrunk since loads the gap it became; one that is no
        longer there gives the current view.
        """
        loop = asyncio.get_running_loop()
        if type(gap) is not TranscriptGap:
            raise TypeError("Expected a TranscriptGap")
        current = next(
            (g for g in self._gaps if g.after == gap.after and g.up_to == gap.up_to),
            None,
        ) or next(
            (g for g in self._gaps if g.after < gap.up_to and gap.after < g.up_to), None
        )
        if current is None:
            if self._last is None:
                return _failed(
                    loop, RuntimeError("ConversationTranscript: merge a view first")
                )
            return _done(loop, self._result())
        # Keyed by the gap the call resolved to, so a stale descriptor and the
        # current one share the load.
        key = (current.after, current.up_to)
        running = self._filling.get(key)
        if running is not None:
            return running
        filling = loop.create_task(self._fill(current, cancel))
        self._filling[key] = filling

        def settled(_: object) -> None:
            if self._filling.get(key) is filling:
                del self._filling[key]

        filling.add_done_callback(settled)
        return filling

    async def _fill(
        self, gap: TranscriptGap, cancel: CancelView | None
    ) -> TranscriptView:
        query = {
            "minEntryId": gap.after + 1,
            "maxEntryId": gap.up_to - 1,
            "order": "ascending",
        }
        page = await self._page(query, cancel)
        items = list(page.items)
        # No next page, or an empty one: nothing else is missing.
        if page.next is None or not items:
            self._cover(gap.after, gap.up_to - 1, items)
        else:
            self._cover(gap.after, items[-1].id, items)
        return self._result()

    async def _page(
        self, query: dict[str, Any], cancel: CancelView | None
    ) -> EntryPage:
        """One page; runs in the shared task, so even a raising loader fails the future."""
        result = self._load(query, self._page_size, cancel)
        page = await result if inspect.isawaitable(result) else result
        if any(type(entry) is not EntryRecord for entry in page.items):
            raise TypeError("An entry page holds EntryRecords")
        return page

    def _cover(self, lo: float, hi: float, added: Sequence[EntryRecord]) -> None:
        """Every entry with an ID in (``lo``, ``hi``] is known, ``added`` those in ID order.

        Hold the new ones, shrink the gaps they fill, extend the known range,
        and open a gap where the range does not continue it.
        """
        fresh = [entry for entry in added if entry.id not in self._ids]
        self._ids.update(entry.id for entry in fresh)
        held = self._entries
        # New entries past every held one: the items grow at their end.
        appended = not fresh or not held or fresh[0].id > held[-1].entry.id
        items = [TranscriptEntry(entry) for entry in fresh]
        if items:
            self._entries = held + items if appended else _merge_by_id(held, items)
        rebuild = False
        if not self._started or (not held and not self._gaps and lo >= self._tail):
            # The first range, or one after an empty transcript: it is all the
            # client knows.
            rebuild = not self._started or lo != self._low
            self._started = True
            self._low = lo
            self._tail = max(self._tail, hi)
        elif lo > self._tail:
            # Past the newest known ID: what lies between is missing.
            up_to = added[0].id if added else lo + 1
            self._gaps = [*self._gaps, _gap(self._tail, up_to)]
            self._tail = hi
            rebuild = True
        elif hi != _NONE and hi < self._low:
            # Below the oldest known ID: what lies between is missing.
            up_to = next(
                (item.entry.id for item in held if item.entry.id > hi), self._low + 1
            )
            self._gaps = [_gap(hi, up_to), *self._gaps]
            self._low = lo
            rebuild = True
        else:
            gaps = self._subtract(lo, hi)
            if gaps is not self._gaps:
                self._gaps = gaps
                rebuild = True
            if lo < self._low:
                self._low = lo
                rebuild = True
            if hi > self._tail:
                self._tail = hi
        if rebuild or not appended:
            self._items = self._build()
        elif items:
            self._items = self._items + tuple(items)

    def _subtract(self, lo: float, hi: float) -> list[TranscriptGap]:
        """The gaps without (``lo``, ``hi``]; the same list when none changes."""
        if hi <= lo:
            return self._gaps
        changed = False
        gaps: list[TranscriptGap] = []
        for gap in self._gaps:
            # Missing: IDs in (after, up_to); known now: IDs in (lo, hi].
            if hi <= gap.after or lo + 1 >= gap.up_to:
                gaps.append(gap)
                continue
            changed = True
            if lo > gap.after:
                first_known = next(
                    (i.entry.id for i in self._entries if i.entry.id > lo), lo + 1
                )
                gaps.append(_gap(gap.after, min(gap.up_to, first_known)))
            if hi + 1 < gap.up_to:
                gaps.append(_gap(hi, gap.up_to))
        return gaps if changed else self._gaps

    def _build(self) -> tuple[TranscriptItem, ...]:
        """Items in ID order: ``EARLIER`` until the start is known, then entries
        with each gap before the entry after it."""
        items: list[TranscriptItem] = [] if self._low == _NONE else [EARLIER]
        gaps, at = self._gaps, 0
        for item in self._entries:
            while at < len(gaps) and gaps[at].after < item.entry.id:
                items.append(gaps[at])
                at += 1
            items.append(item)
        items.extend(gaps[at:])
        return tuple(items)

    def _result(self) -> TranscriptView:
        """The view with the current items; the previous one when nothing changed."""
        last = self._last
        assert last is not None
        previous = self._view
        if (
            previous is not None
            and previous.items is self._items
            and previous.docs is last.docs
            and previous.conversation is last.conversation
        ):
            return previous
        self._view = TranscriptView(last.conversation, last.docs, self._items)
        return self._view


def _gap(after: float, up_to: float) -> TranscriptGap:
    return TranscriptGap(int(after), int(up_to))


def _merge_by_id(
    left: list[TranscriptEntry], right: list[TranscriptEntry]
) -> list[TranscriptEntry]:
    """Two ID-ordered item lists merged in one pass."""
    merged: list[TranscriptEntry] = []
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i].entry.id < right[j].entry.id:
            merged.append(left[i])
            i += 1
        else:
            merged.append(right[j])
            j += 1
    merged.extend(left[i:])
    merged.extend(right[j:])
    return merged


def _done(
    loop: asyncio.AbstractEventLoop, view: TranscriptView
) -> asyncio.Future[TranscriptView]:
    future: asyncio.Future[TranscriptView] = loop.create_future()
    future.set_result(view)
    return future


def _failed(
    loop: asyncio.AbstractEventLoop, error: BaseException
) -> asyncio.Future[TranscriptView]:
    future: asyncio.Future[TranscriptView] = loop.create_future()
    future.set_exception(error)
    return future
