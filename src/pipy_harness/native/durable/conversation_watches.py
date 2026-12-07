"""Conversation watches (DE28d, Pi 1.5 ``conversation.watch``).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/harness/view.ts``
(``ConversationViews.watch``) and ``harness/types.ts`` (``Conversation.watch``,
``ConversationWatch``) and spec §9.3 at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

``watch_conversation`` is the structural view of one conversation as a
serialized watch: a DE28b ``Watch`` over a DE28c view observer of the
conversation's mount, attached atomically on the Session line. Its listener
gets one call at a time; the commits made while one runs (or before
``start()``) arrive folded, and past 10,000 pending operations as one root
replacement by the newest revision of the window, so the replacement is as
large as the window (at most ``max`` entries), never the transcript. A clean
close ends the watch ``ended``, a Session failure ``failed`` with its error;
``stop()`` ends it ``stopped`` and drops the mount with its last observer;
cancelling the acquisition's ``CancelView`` later ends it ``aborted``.

Python spelling, documented decisions (docs/specs/2026-12-07-durable-de28-slices.md):

* ``ConversationWatching`` is a slotted base of ``Session`` (between
  ``ConversationViewing`` and ``Session``): ``watch_conversation`` and
  ``awatch_conversation``, with the arguments of ``observe_conversation``
  minus the observer.
* A ``ConversationWatch`` is ``Watch[ConversationView, ViewValue]``: calls are
  DE28c ``ViewValue``s; the listener's ``context`` is always ``None``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, ClassVar, cast

from .conversation_views import (
    ConversationObservation,
    ConversationView,
    ConversationViewing,
    ConversationWindow,
    ViewValue,
    _Bounds,
    _checked,
    _hydrate,
    _Mount,
)
from .document_observers import WatchEnd, _attach_loop, _not_cancelled
from .records import EntryRecord
from .session import CancelView, WaitCancelled
from .tx import _drive
from .watches import Watch

if TYPE_CHECKING:
    from .session_core import Session

ConversationWatch = Watch[ConversationView, ViewValue]


class _ViewFeed:
    """The mount's observer of one watch: it hands each revision to the watch."""

    __slots__ = ("watch",)
    # Read by the mount's close: a watch ends ``ended`` at a clean close
    # (Pi ``closeEnds``), an observer ``failed`` "session closed".
    ends_ended_at_close: ClassVar[bool] = True

    def __init__(self) -> None:
        self.watch: ConversationWatch | None = None

    def advance(self, call: ViewValue, _context: object, /) -> None:
        watch = self.watch
        if watch is not None:
            watch._advance(call)

    def end(self, end: WatchEnd, /) -> None:
        watch = self.watch
        if watch is not None:
            watch._terminate(end)


class ConversationWatching(ConversationViewing):
    """``Session`` base: ``watch_conversation`` (Pi ``Conversation.watch``)."""

    __slots__ = ()

    def watch_conversation(
        self,
        conversation_id: int,
        *,
        window: ConversationWindow | None = None,
        cancel: CancelView | None = None,
    ) -> ConversationWatch:
        """A watch of the conversation's view, from its window at attachment.

        Its listener runs on the private observer loop. A missing
        conversation raises ``ValueError`` on the line; a cancelled ``cancel``
        attaches nothing (``WaitCancelled``), a later cancellation ends the
        watch ``aborted``.
        """
        session = cast("Session", self)
        session._owner._assert_usable()
        feed = _ViewFeed()
        bounds, view = _checked(conversation_id, feed, window, cancel)

        def job() -> ConversationWatch:
            _not_cancelled(view)
            mount = self._views().mount(conversation_id)
            loaded = _drive(_hydrate(session, conversation_id, mount, bounds))
            return self._attach_view_watch(feed, bounds, view, loaded)

        return session._on_line_sync("watch_conversation", job)

    async def awatch_conversation(
        self,
        conversation_id: int,
        *,
        window: ConversationWindow | None = None,
        cancel: CancelView | None = None,
    ) -> ConversationWatch:
        """``watch_conversation()`` from this task; its listener runs on this loop."""
        from .session_core import _AsyncDriver

        session = cast("Session", self)
        session._owner._assert_usable()
        feed = _ViewFeed()
        bounds, view = _checked(conversation_id, feed, window, cancel)
        driver = _AsyncDriver(asyncio.get_running_loop())

        async def job() -> ConversationWatch:
            _not_cancelled(view)
            mount = self._views().mount(conversation_id)
            loaded = await driver.run(_hydrate(session, conversation_id, mount, bounds))
            return self._attach_view_watch(feed, bounds, view, loaded)

        return await session._on_line_async("awatch_conversation", job)

    def _attach_view_watch(
        self,
        feed: _ViewFeed,
        bounds: _Bounds,
        view: CancelView | None,
        loaded: tuple[_Mount, tuple[EntryRecord, ...], int | None],
    ) -> ConversationWatch:
        """On the line, after hydration: a watch over a view observer."""
        session = cast("Session", self)
        observation: ConversationObservation = self._attach_view(
            feed, bounds, view, loaded
        )
        watch = ConversationWatch(
            observation.value,
            observation.detach,
            session._listener_error,
            _attach_loop(session),
            ViewValue,
        )
        feed.watch = watch
        watch._observe_cancel(view)
        if view is not None and view.cancelled:
            raise WaitCancelled("conversation watch acquisition was cancelled")
        return watch
