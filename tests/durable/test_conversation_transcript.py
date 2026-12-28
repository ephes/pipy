"""DE28d: the pure client transcript (Pi ``ConversationTranscript``).

Ported from Pi durable 1.5.0 (f9a26365) ``conversation-transcript.test.ts``,
every case of the two pure ``describe`` blocks, and from Pi 1.12.0
(145f6b3a) the cases of one gap per run of missing entries. The walkthrough over a Harness
("follows the walkthrough") runs over a real Session in
``test_conversation_watch.py``, with the conversation watch it needs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import MappingProxyType
from typing import Any

import pytest

from pipy_harness.native.durable.conversation_transcript import (
    EARLIER,
    ConversationTranscript,
    TranscriptGap,
    TranscriptView,
)
from pipy_harness.native.durable.conversation_views import (
    ConversationView,
    ConversationWindow,
)
from pipy_harness.native.durable.records import ConversationRecord, EntryRecord

CONVERSATION = ConversationRecord({"id": 1})
NO_DOCS: Any = MappingProxyType({})


def transcript(count: int) -> list[EntryRecord]:
    """Entries with IDs that have holes: every third ID is missing."""
    entries: list[EntryRecord] = []
    id = 1
    while len(entries) < count:
        if id % 3 != 0:
            entries.append(EntryRecord({"id": id, "conversationId": 1, "kind": "note"}))
        id += 1
    return entries


class Page:
    """A loader page: items and an optional next cursor (any value)."""

    def __init__(self, items, next=None):
        self.items = tuple(items)
        self.next = next


class Loader:
    """A loader over ``entries`` with ``scan_entries`` semantics, counting calls."""

    def __init__(self, entries):
        self.entries = entries
        self.calls = 0
        self.cancels: list[Any] = []

    async def __call__(self, query, limit, cancel):
        self.calls += 1
        self.cancels.append(cancel)
        assert set(query) <= {"minEntryId", "maxEntryId", "order"}
        low, high = query.get("minEntryId"), query.get("maxEntryId")
        matching = [
            e
            for e in self.entries
            if (low is None or e.id >= low) and (high is None or e.id <= high)
        ]
        ordered = matching if query["order"] == "ascending" else matching[::-1]
        return Page(ordered[:limit], "more" if len(ordered) > limit else None)


def window_of(all, first, last, docs=NO_DOCS) -> ConversationView:
    """The view of a window: ``all[first..last]`` with the entry before them."""
    before = all[first - 1].id if first > 0 else None
    return ConversationView(CONVERSATION, tuple(all[first : last + 1]), before, docs)


def shape(view: TranscriptView) -> list[Any]:
    """Items as a compact list: entry IDs, ``gap after..upTo`` and ``earlier``."""
    out: list[Any] = []
    for item in view.items:
        if item.kind == "entry":
            out.append(item.entry.id)
        elif item.kind == "gap":
            out.append(f"gap {item.after}..{item.up_to}")
        else:
            out.append("earlier")
    return out


def ids(entries) -> list[int]:
    return [entry.id for entry in entries]


def gap_of(view: TranscriptView) -> TranscriptGap | None:
    return next((i for i in view.items if type(i) is TranscriptGap), None)


def run(body: Callable[[], Any]) -> Any:
    return asyncio.run(asyncio.wait_for(body(), 30))


# -- ConversationTranscript ------------------------------------------------------------


def test_shows_a_first_window_under_an_earlier_marker_or_alone_at_the_start():
    all = transcript(20)
    later = ConversationTranscript(Loader(all))
    assert shape(later.merge(window_of(all, 15, 19))) == ["earlier", *ids(all[15:])]
    assert later.newest == all[19].id
    whole = ConversationTranscript(Loader(all))
    assert shape(whole.merge(window_of(all, 0, 19))) == ids(all)


def test_appends_keeps_dropped_entries_and_returns_the_same_items_when_nothing_is_added():
    all = transcript(30)
    helper = ConversationTranscript(Loader(all))
    docs_a = MappingProxyType({"a": 1})
    first = helper.merge(window_of(all, 10, 19, docs_a))
    grown = helper.merge(window_of(all, 10, 21, docs_a))
    assert shape(grown) == ["earlier", *ids(all[10:22])]
    # The window dropped its oldest; the transcript keeps them.
    spliced = helper.merge(window_of(all, 18, 21, docs_a))
    assert spliced.items is grown.items
    assert spliced is grown
    # A docs-only change: a new view, the same items.
    docs = MappingProxyType({"a": 2})
    streamed = helper.merge(window_of(all, 18, 21, docs))
    assert streamed is not grown
    assert streamed.items is grown.items
    assert streamed.docs is docs
    assert first.items is not grown.items


def test_opens_a_gap_when_a_window_does_not_continue_and_fills_it_page_by_page():
    async def body():
        all = transcript(200)
        load = Loader(all)
        helper = ConversationTranscript(load, page_size=50)
        helper.merge(window_of(all, 150, 159))
        # A stall: the next window starts well past the newest entry held.
        stalled = helper.merge(window_of(all, 190, 199))
        gap = gap_of(stalled)
        assert gap == TranscriptGap(all[159].id, all[190].id)
        assert gap is not None and gap.kind == "gap"
        assert shape(stalled) == [
            "earlier",
            *ids(all[150:160]),
            f"gap {all[159].id}..{all[190].id}",
            *ids(all[190:]),
        ]
        # 30 entries are missing; one page loads them all and closes the gap.
        filled = await helper.fill_gap(gap)
        assert shape(filled) == ["earlier", *ids(all[150:])]
        assert load.calls == 1

    run(body)


def test_shrinks_a_gap_from_its_start_while_more_than_a_page_is_missing():
    async def body():
        all = transcript(200)
        helper = ConversationTranscript(Loader(all), page_size=10)
        helper.merge(window_of(all, 100, 109))
        view = helper.merge(window_of(all, 190, 199))
        gap = gap_of(view)
        assert gap is not None
        view = await helper.fill_gap(gap)
        assert gap_of(view) == TranscriptGap(all[119].id, all[190].id)
        while (gap := gap_of(view)) is not None:
            view = await helper.fill_gap(gap)
        assert shape(view) == ["earlier", *ids(all[100:])]

    run(body)


def test_loads_earlier_pages_until_the_start_then_drops_the_marker():
    async def body():
        all = transcript(45)
        load = Loader(all)
        helper = ConversationTranscript(load, page_size=20)
        helper.merge(window_of(all, 40, 44))
        view = await helper.load_earlier()
        assert shape(view) == ["earlier", *ids(all[20:])]
        # A page without a next cursor reaches the start.
        view = await helper.load_earlier()
        assert shape(view) == ids(all)
        calls = load.calls
        assert await helper.load_earlier() is view
        assert load.calls == calls

    run(body)


def test_shares_one_load_between_concurrent_load_earlier_and_fill_gap_calls():
    async def body():
        all = transcript(100)
        inner = Loader(all)
        gate = asyncio.Event()

        async def load(query, limit, cancel):
            await gate.wait()
            return await inner(query, limit, cancel)

        helper = ConversationTranscript(load)
        helper.merge(window_of(all, 40, 49))
        stalled = helper.merge(window_of(all, 90, 99))
        gap = gap_of(stalled)
        assert gap is not None
        earlier = [helper.load_earlier(), helper.load_earlier()]
        fills = [helper.fill_gap(gap), helper.fill_gap(gap)]
        assert earlier[0] is earlier[1]
        assert fills[0] is fills[1]
        gate.set()
        await asyncio.gather(*earlier, *fills)
        assert inner.calls == 2
        assert shape(await helper.load_earlier()) == ids(all)

    run(body)


def test_resumes_after_newest_an_empty_window_adds_nothing_one_past_opens_a_gap():
    all = transcript(30)
    helper = ConversationTranscript(Loader(all))
    view = helper.merge(window_of(all, 10, 19))
    assert helper.newest is not None
    resumed = ConversationView(CONVERSATION, (), helper.newest, NO_DOCS)
    assert helper.merge(resumed).items is view.items
    # A window that is empty but starts past ``newest``: the entries up to its
    # ``before`` are missing.
    past = helper.merge(ConversationView(CONVERSATION, (), all[25].id, NO_DOCS))
    assert shape(past)[-1] == f"gap {all[19].id}..{all[25].id + 1}"
    assert helper.newest == all[25].id
    # The next window continues it.
    assert shape(helper.merge(window_of(all, 26, 27)))[-3:] == [
        f"gap {all[19].id}..{all[25].id + 1}",
        all[26].id,
        all[27].id,
    ]


def test_fills_a_gap_from_a_window_that_covers_it():
    all = transcript(100)
    helper = ConversationTranscript(Loader(all))
    helper.merge(window_of(all, 40, 49))
    helper.merge(window_of(all, 90, 99))
    # A wider window, such as a new watch with a larger ``max``, covers the
    # second half of the gap.
    view = helper.merge(window_of(all, 70, 99))
    assert shape(view) == [
        "earlier",
        *ids(all[40:50]),
        f"gap {all[49].id}..{all[70].id}",
        *ids(all[70:]),
    ]


def test_rejects_load_earlier_before_a_merge_and_returns_the_view_for_a_gone_gap():
    async def body():
        all = transcript(10)
        helper = ConversationTranscript(Loader(all))
        with pytest.raises(RuntimeError, match="merge a view first"):
            await helper.load_earlier()
        with pytest.raises(RuntimeError, match="merge a view first"):
            await helper.fill_gap(TranscriptGap(1, 2))
        view = helper.merge(window_of(all, 0, 9))
        assert await helper.fill_gap(TranscriptGap(1, 2)) is view

    run(body)


# -- ConversationTranscript loads ------------------------------------------------------


def test_retries_a_load_whose_loader_raised_synchronously():
    async def body():
        all = transcript(100)
        inner = Loader(all)
        offline = True
        calls = 0

        def load(query, limit, cancel):
            nonlocal calls
            calls += 1
            # An adapter that checks its connection before it returns an awaitable.
            if offline:
                raise ConnectionError("temporarily offline")
            return inner(query, limit, cancel)

        helper = ConversationTranscript(load)
        helper.merge(window_of(all, 40, 49))
        stalled = helper.merge(window_of(all, 90, 99))
        gap = gap_of(stalled)
        assert gap is not None
        # The call itself never raises: the shared load carries the error.
        earlier = helper.load_earlier()
        with pytest.raises(ConnectionError, match="temporarily offline"):
            await earlier
        with pytest.raises(ConnectionError, match="temporarily offline"):
            await helper.fill_gap(gap)
        offline = False
        assert shape(await helper.load_earlier()) == [
            *ids(all[:50]),
            f"gap {all[49].id}..{all[90].id}",
            *ids(all[90:]),
        ]
        assert shape(await helper.fill_gap(gap)) == ids(all)
        assert calls == 4

    run(body)


def test_retries_a_load_that_failed():
    async def body():
        all = transcript(30)
        inner = Loader(all)
        fail = True

        async def load(query, limit, cancel):
            if fail:
                raise TimeoutError("timeout")
            return await inner(query, limit, cancel)

        helper = ConversationTranscript(load)
        helper.merge(window_of(all, 20, 29))
        with pytest.raises(TimeoutError, match="timeout"):
            await helper.load_earlier()
        fail = False
        assert shape(await helper.load_earlier()) == ids(all)

    run(body)


def test_keeps_one_gap_for_an_empty_window_whose_before_lies_inside_it():
    all = transcript(100)
    helper = ConversationTranscript(Loader(all))
    helper.merge(window_of(all, 40, 49))
    before = helper.merge(window_of(all, 90, 99))
    view = helper.merge(ConversationView(CONVERSATION, (), all[65].id, before.docs))
    assert view.items is before.items
    assert len([i for i in view.items if i.kind == "gap"]) == 1


def test_shares_one_load_between_a_stale_gap_and_the_gap_it_shrank_into():
    async def body():
        all = transcript(100)
        inner = Loader(all)
        gate = asyncio.Event()

        async def load(query, limit, cancel):
            await gate.wait()
            return await inner(query, limit, cancel)

        helper = ConversationTranscript(load, page_size=10)
        helper.merge(window_of(all, 10, 19))
        stale = gap_of(helper.merge(window_of(all, 90, 99)))
        assert stale is not None
        gate.set()
        current = gap_of(await helper.fill_gap(stale))
        assert current is not None and current != stale
        loads = inner.calls
        a, b = helper.fill_gap(stale), helper.fill_gap(current)
        assert a is b
        await a
        assert inner.calls == loads + 1

    run(body)


def test_treats_an_empty_page_with_a_next_cursor_as_the_end_of_the_range():
    async def body():
        all = transcript(60)
        # A remote loader that always returns a cursor.
        inner = Loader(all)

        async def load(query, limit, cancel):
            page = await inner(query, limit, cancel)
            return Page(page.items, "more")

        helper = ConversationTranscript(load, page_size=100)
        helper.merge(window_of(all, 10, 19))
        view = helper.merge(window_of(all, 40, 49))
        gap = gap_of(view)
        assert gap is not None
        view = await helper.fill_gap(gap)
        # The first page held every missing entry, up to the last one the
        # window's ``before`` showed missing (Pi 1.12).
        assert gap_of(view) is None
        await helper.load_earlier()
        view = await helper.load_earlier()
        assert shape(view) == ids(all[:50])

    run(body)


def test_resume_is_none_before_a_merge_empty_for_an_empty_transcript_then_from():
    all = transcript(30)
    helper = ConversationTranscript(Loader(all))
    assert helper.resume is None
    helper.merge(ConversationView(CONVERSATION, (), None, NO_DOCS))
    assert helper.resume == ConversationWindow()
    helper.merge(window_of(all, 0, 9))
    assert helper.resume == ConversationWindow(from_=all[9].id + 1)


# -- native spelling -------------------------------------------------------------------


def test_refuses_a_page_size_that_is_not_an_integer_of_at_least_one():
    for bad in (0, -1, 1.5, True, "2", 2**53):
        with pytest.raises(ValueError, match="Page size must be an integer >= 1"):
            ConversationTranscript(Loader([]), page_size=bad)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ConversationTranscript(None)  # type: ignore[arg-type]


def test_passes_the_cancel_view_to_the_loader_and_gives_immutable_items():
    async def body():
        all = transcript(30)
        load = Loader(all)
        helper = ConversationTranscript(load)
        view = helper.merge(window_of(all, 20, 29))
        assert type(view.items) is tuple and view.items[0] is EARLIER
        assert view.conversation is CONVERSATION
        marker = object()
        await helper.load_earlier(marker)  # type: ignore[arg-type]
        assert load.cancels == [marker]

    run(body)


def test_does_not_count_entries_a_window_repeats():
    all = transcript(10)
    helper = ConversationTranscript(Loader(all))
    helper.merge(window_of(all, 0, 5))
    # The same entries in other record objects (a reopened store) are known.
    copies = tuple(EntryRecord(entry.to_tree()) for entry in all[3:10])
    view = helper.merge(ConversationView(CONVERSATION, copies, all[2].id, NO_DOCS))
    assert shape(view) == ids(all)
    assert view.items[3].entry is all[3]  # type: ignore[union-attr]


def test_takes_a_loader_that_returns_its_page_directly():
    async def body():
        all = transcript(30)
        inner = Loader(all)

        def load(query, limit, cancel):
            # A synchronous loader, such as one over a local store.
            return _now(inner, query, limit, cancel)

        helper = ConversationTranscript(load)
        helper.merge(window_of(all, 20, 29))
        assert shape(await helper.load_earlier()) == ids(all)

    run(body)


def _now(inner, query, limit, cancel):
    coroutine = inner(query, limit, cancel)
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    raise AssertionError("the test loader never suspends")


# -- one gap per run of missing entries (Pi 1.12) --------------------------------------


def notes(*of: int) -> list[EntryRecord]:
    return [EntryRecord({"id": i, "conversationId": 1, "kind": "note"}) for i in of]


def at(before: int | None, *of: int) -> ConversationView:
    """The view of a window: entries of ``of`` after ``before``."""
    return ConversationView(CONVERSATION, tuple(notes(*of)), before, NO_DOCS)


class Gated(Loader):
    """A loader whose loads wait for ``gate`` and keep their queries."""

    def __init__(self, entries):
        super().__init__(entries)
        self.gate = asyncio.Event()
        self.queries: list[Any] = []

    async def __call__(self, query, limit, cancel):
        self.queries.append(query)
        await self.gate.wait()
        return await super().__call__(query, limit, cancel)


def test_an_empty_window_at_or_before_newest_is_nothing():
    """It may be an older value; no ``EARLIER`` marker is lost to it."""

    async def body():
        helper = ConversationTranscript(Loader(notes(7, 8, 9)), page_size=1)
        view = helper.merge(at(9))
        assert helper.merge(at(8)) is view
        assert shape(view) == ["earlier"]
        assert shape(await helper.load_earlier()) == ["earlier", 9]
        assert shape(await helper.load_earlier()) == ["earlier", 8, 9]
        assert shape(await helper.load_earlier()) == [7, 8, 9]
        other = ConversationTranscript(Loader(notes(1, 2, 3)))
        view = other.merge(at(2, 3))
        assert other.merge(at(None)) is view
        assert shape(await other.load_earlier()) == [1, 2, 3]

    run(body)


def test_a_window_past_a_gap_that_ends_at_newest_widens_it():
    helper = ConversationTranscript(Loader([]))
    helper.merge(at(4, 5, 6))
    helper.merge(at(10))
    assert shape(helper.merge(at(20))) == ["earlier", 5, 6, "gap 6..21"]
    assert shape(helper.merge(at(30, 31))) == ["earlier", 5, 6, "gap 6..31", 31]


def test_a_stale_descriptor_never_loads_a_neighbouring_gap():
    async def body():
        load = Gated(notes(*range(1, 10)))
        load.gate.set()
        helper = ConversationTranscript(load)
        helper.merge(at(None, 1))
        stale = gap_of(helper.merge(at(3)))
        assert stale is not None
        assert shape(helper.merge(at(5, 6))) == [1, "gap 1..6", 6]
        view = helper.merge(at(8, 9))
        assert shape(view) == [1, "gap 1..6", 6, "gap 6..9", 9]
        filled = await helper.fill_gap(stale)
        assert shape(filled) == [1, 2, 3, 4, 5, 6, "gap 6..9", 9]
        assert await helper.fill_gap(stale) is filled
        assert load.queries == [
            {"minEntryId": 2, "maxEntryId": 5, "order": "ascending"}
        ]

    run(body)


def test_a_window_showing_the_last_missing_entry_closes_a_gap_over_a_hole():
    helper = ConversationTranscript(Loader([]))
    helper.merge(at(None, 1))
    assert shape(helper.merge(at(2, 4))) == [1, "gap 1..4", 4]
    filled = helper.merge(at(1, 2))
    assert shape(filled) == [1, 2, 4]
    assert helper.merge(at(2, 4)).items is filled.items


def test_a_window_that_narrows_a_gap_keeps_its_item():
    async def body():
        load = Gated(notes(13, 14, 16, 17))
        load.gate.set()
        helper = ConversationTranscript(load, page_size=1)
        helper.merge(at(16, 17))
        assert shape(await helper.load_earlier()) == ["earlier", 16, 17]
        old = helper.merge(at(None, 13))
        assert shape(old) == [13, "gap 13..16", 16, 17]
        # 15 is no entry: nothing shown changes, and it is not asked for.
        refined = helper.merge(at(14, 16, 17))
        assert refined is old
        gap = gap_of(refined)
        assert gap is not None
        assert shape(await helper.fill_gap(gap)) == [13, 14, 16, 17]
        assert load.queries[-1] == {
            "minEntryId": 14,
            "maxEntryId": 14,
            "order": "ascending",
        }

    run(body)


def test_a_widened_gap_shares_the_load_under_way():
    """What its page leaves missing loads next."""

    async def body():
        load = Gated(notes(1, 2, 3, 4, 5))
        helper = ConversationTranscript(load, page_size=2)
        helper.merge(at(None, 1))
        first = gap_of(helper.merge(at(3)))
        assert first is not None
        loading = helper.fill_gap(first)
        widened = gap_of(helper.merge(at(5)))
        assert widened == TranscriptGap(1, 6)
        assert helper.fill_gap(widened) is loading
        load.gate.set()
        assert shape(await loading) == [1, 2, 3, "gap 3..6"]
        assert shape(await helper.fill_gap(widened)) == [1, 2, 3, 4, 5]
        assert [(q["minEntryId"], q["maxEntryId"]) for q in load.queries] == [
            (2, 3),
            (4, 5),
        ]

    run(body)


def test_no_gap_of_ids_a_window_showed_empty_after_a_late_page():
    async def body():
        load = Gated(notes(9, 10, 11, 19, 20))
        helper = ConversationTranscript(load, page_size=2)
        helper.merge(at(None, 9))
        gap = gap_of(helper.merge(at(19, 20)))
        assert gap is not None
        loading = helper.fill_gap(gap)
        assert shape(helper.merge(at(11, 19, 20))) == [9, "gap 9..19", 19, 20]
        load.gate.set()
        assert shape(await loading) == [9, 10, 11, 19, 20]

    run(body)
