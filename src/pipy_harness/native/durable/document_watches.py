"""Session document watches (DE28b, Pi 1.5 ``watchDoc``).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/session/session.ts``
(``watchDoc``, ``#attachDocument``, ``#observeDocument``, ``createWatch``,
``endWatch``, ``closeEnds``) and ``harness/scheduler.ts`` (``#watchDoc``,
``#end``) and spec §9.2 at f9a26365568127461c47a07a37dcb42c140a3ac5, MIT
Copyright (c) 2025 Mario Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

``watch_doc`` attaches a ``Watch`` to a document address the way
``observe_doc`` attaches an observer (DE28a, ``document_observers.py``):
atomically on the Session line, never creating the document, following its
address through stored commits at publication and held commits when memory
adopts them, pinning the incarnation it follows. The watch serializes and
folds what the observer is given (``watches.py``). A task document's watch
delivers the retirement of the commit that ends its task, then ends
``ended``; until then it stays subscribed to the close. A clean close ends a
watch ``ended``, a Session failure ``failed`` with its error.

``TaskRuntime.watch_doc`` (``TaskWatching``) gives a task's phase the same
watch, stopped when its invocation ends (Pi ``#watchDoc``, ``#end``).
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, cast

from .document_observers import (
    DocumentObservation,
    DocumentObserving,
    WatchEnd,
    WatchValue,
    _attach_loop,
)
from .documents import Key, Token
from .documents import resolve as _resolve
from .records import OMITTED
from .session import CancelView, WaitCancelled
from .session import _view as _cancel_view
from .watches import DocumentWatch

if TYPE_CHECKING:
    from .scheduler import TaskRuntime, _Invocation
    from .session_core import Session
    from .tx import CommittedDocument


class _WatchFeed:
    """The Session's observer of one watch: it hands each frame to the watch."""

    __slots__ = ("watch",)

    def __init__(self) -> None:
        self.watch: DocumentWatch | None = None

    def advance(self, call: WatchValue, _context: object, /) -> None:
        watch = self.watch
        if watch is not None:
            watch._advance(call)

    def end(self, end: WatchEnd, /) -> None:
        watch = self.watch
        if watch is not None:
            watch._terminate(end)

    def end_after_delivery(self) -> None:
        watch = self.watch
        if watch is not None:
            watch._end_after_delivery()


class DocumentWatching(DocumentObserving):
    """``Session`` base: ``watch_doc``/``awatch_doc`` (Pi ``watchDoc``)."""

    __slots__ = ()

    def watch_doc(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
        cancel: CancelView | None = None,
    ) -> DocumentWatch | None:
        """A watch of ``raw``'s address from its committed value; None when absent.

        Its listener runs on the private observer loop. Cancelling ``cancel``
        before the attachment attaches nothing (``WaitCancelled``); later, it
        ends the watch ``aborted``.
        """
        session = cast("Session", self)
        session._owner._assert_usable()
        found, address = _resolve(raw, conversation_id, task_id, key)
        view = _cancel_view(cancel)

        def attach(loaded: CommittedDocument | None) -> DocumentWatch | None:
            return self._attach_watch(raw, found, task_id, view, loaded)

        return self._acquire("watch_doc", raw, found, address, view, attach)

    async def awatch_doc(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
        cancel: CancelView | None = None,
    ) -> DocumentWatch | None:
        """``watch_doc()`` from this task; its listener runs on this loop."""
        session = cast("Session", self)
        session._owner._assert_usable()
        found, address = _resolve(raw, conversation_id, task_id, key)
        view = _cancel_view(cancel)

        def attach(loaded: CommittedDocument | None) -> DocumentWatch | None:
            return self._attach_watch(raw, found, task_id, view, loaded)

        return await self._aacquire("awatch_doc", raw, found, address, view, attach)

    def _attach_watch(
        self,
        raw: Token,
        found: Key,
        task_id: int | None,
        view: CancelView | None,
        loaded: CommittedDocument | None,
    ) -> DocumentWatch | None:
        """On the line, after the load: a watch over a DE28a follower."""
        session = cast("Session", self)
        feed = _WatchFeed()
        observation: DocumentObservation | None = self._attach(
            raw, found, task_id, feed, loaded, watch=True
        )
        if observation is None:
            return None
        watch = DocumentWatch(
            observation.value,
            observation.detach,
            session._listener_error,
            _attach_loop(session),
            WatchValue,
        )
        feed.watch = watch
        watch._observe_cancel(view)
        if view is not None and view.cancelled:
            raise WaitCancelled("document watch acquisition was cancelled")
        return watch


# -- invocation-scoped watches (Pi scheduler ``#watchDoc``) ---------------------

_lock = threading.Lock()
# The watches of each live invocation; an entry goes when the invocation ends.
_invocations: dict[_Invocation, dict[DocumentWatch, None]] = {}


class TaskWatching:
    """``TaskRuntime`` base: ``watch_doc`` for a task's phase (Pi ``TaskRuntime.watchDoc``)."""

    __slots__ = ()

    async def watch_doc(
        self,
        raw: Token,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
    ) -> DocumentWatch | None:
        """``Session.awatch_doc()``, stopped when this invocation ends.

        Raises ``InvocationEnded`` once the invocation has ended, also when it
        ends while the watch is acquired (the watch is stopped then).
        """
        runtime = cast("TaskRuntime", self)
        scheduler, invocation = runtime._scheduler, runtime._invocation
        scheduler._check(invocation)
        watch = await scheduler._session.awatch_doc(
            raw, conversation_id=conversation_id, task_id=task_id, key=key
        )
        if watch is None:
            return None
        try:
            with _lock:
                scheduler._check(invocation)
                _invocations.setdefault(invocation, {})[watch] = None
        except BaseException:
            watch.stop()
            raise

        def forget() -> None:
            with _lock:
                watches = _invocations.get(invocation)
                if watches is not None:
                    watches.pop(watch, None)
                    if not watches:
                        del _invocations[invocation]

        watch._on_end(forget)
        return watch


def end_invocation(guard: Any, invocation: _Invocation) -> None:
    """``TaskScheduler._end``: the invocation ends, and its watches stop."""
    with guard:
        invocation.ended = True
    with _lock:
        watches = _invocations.pop(invocation, None)
    for watch in watches or ():
        watch.stop()
