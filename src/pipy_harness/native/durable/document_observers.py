"""Session document observers (DE28a, Pi 1.5 ``observeDoc``).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/session/session.ts``
(``observeDoc``, ``#observeDocument``, ``#attachDocument``, ``#hold``) and
spec §9.1 at f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025
Mario Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

An observer attaches to a document address atomically on the Session line:
its ``value`` includes every commit before it, and ``advance`` gets every
later change at that address as memory adopts it, a stored commit at its
publication and a deferred (held) one when memory adopts it, before it is
stored. It follows the address: a retirement is a call with ``retired`` set,
the last value it was given and no operations; a later incarnation (or a value
of another definition version) arrives whole as ``[["r", value]]``; a
migration-only base gives nothing. A task document's observer gets the
retirement of the commit that ends its task, then the end ``ended``. Close
ends every observer at its seal, ``failed`` with ``RuntimeError("session
closed")``, and a Session failure ``failed`` with its error. An observer that
raises (or whose returned awaitable raises) is reported as
``listener_error``, detached and ended ``listener_error``; the commit and the
other observers go on. The incarnation observed stays in the document cache
(the DE27e attach pin) until it retires or the observer detaches.

Python spelling, documented decisions (docs/specs/2026-12-07-durable-de28-slices.md):

* ``DocumentObserving`` is a slotted base of ``Session``; the registry is
  made on the line at the first attachment and follows the Session through
  one ``_follow_commits`` and one ``subscribe_close`` subscription, calling
  observers in attachment order, each over the commit's changes in order.
* ``context`` is always ``None``: native commit contexts carry only
  cancellation, which observers must not inherit (Pi §9.2). Attachment
  cancellation is the ``cancel`` view, checked at the grant and after the
  load (``WaitCancelled``), and, async, cancelling the awaiting task before
  the attachment, which runs without a suspension point.
* ``detach()`` may run on any thread; the registry lock guards membership and
  pins, and an observer is checked right before each call, so once it returns
  no call starts. A detached observer is referenced by nothing of the Session.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar, cast, final

from ..agent.json_values import OwnedJson
from .documents import Key, Token, address_key
from .documents import resolve as _resolve
from .history_reads import checked
from .records import OMITTED
from .session import CancelView, SessionClosedError, SessionFailed, WaitCancelled
from .session import _view as _cancel_view
from .storage import DocumentAddress, StorageWrite
from .tx import (
    CommittedDocument,
    DocumentChanged,
    DocumentCommitChange,
    DocumentRetired,
    _drive,
    _load_document,
)

if TYPE_CHECKING:
    from .session_core import CommitPublication, Session

_A = TypeVar("_A")

WatchEndKind = Literal["stopped", "aborted", "ended", "listener_error", "failed"]


@dataclass(frozen=True, slots=True)
class WatchValue:
    """Chord ``WatchCall`` of kind ``value`` (Durable sends no ``failed`` call).

    ``value`` is the newest immutable revision and ``ops`` turn the previous
    value given into it; ``retired`` tells a retirement since the previous call.
    """

    value: OwnedJson
    ops: OwnedJson
    retired: bool
    kind: Literal["value"] = field(default="value", init=False)


@dataclass(frozen=True, slots=True)
class WatchEnd:
    """Chord ``WatchEnd``: ``error`` is set for ``listener_error`` and ``failed``."""

    kind: WatchEndKind
    error: BaseException | None = None


class DocumentObserver(Protocol):
    def advance(self, call: WatchValue, context: CancelView | None, /) -> object: ...
    def end(self, end: WatchEnd, /) -> object: ...


NO_OPS = OwnedJson([])
_ENDED = WatchEnd("ended")
_Change = tuple[int, Key, DocumentChanged | DocumentRetired]


def deliver(
    session: Session,
    observer: Any,
    call: object,
    loop: asyncio.AbstractEventLoop | None,
    leave: Callable[[], Any],
) -> None:
    """Hand ``call`` to a host observer. A fault, also of what it returned to
    be awaited, is contained: it is reported ``listener_error`` and the
    observer, detached by ``leave``, ends so."""

    def fault(error: BaseException) -> None:
        try:
            session._listener_error(error)
        finally:
            detached = leave()
            if detached is not None:
                end_observer(session, detached, WatchEnd("listener_error", error), loop)

    _contained(lambda: observer.advance(call, None), loop, fault)


def end_observer(
    session: Session,
    observer: Any,
    end: WatchEnd,
    loop: asyncio.AbstractEventLoop | None,
) -> None:
    """End a detached observer; its fault cannot fail the Session."""
    _contained(lambda: observer.end(end), loop, session._listener_error)


def _contained(
    call: Callable[[], object],
    loop: asyncio.AbstractEventLoop | None,
    fault: Callable[[BaseException], None],
) -> None:
    try:
        result = call()
        if inspect.isawaitable(result):
            from .session_core import _observe_awaitable

            _observe_awaitable(result, loop, fault)
    except Exception as error:  # noqa: BLE001 - a host fault is contained
        fault(error)


def close_end(failure: BaseException | None, *, watch: bool) -> WatchEnd:
    """How an observer ends when the Session closes, on ``failure`` or
    cleanly: ``failed``, but a ``watch`` ends ``ended`` at a clean close (Pi
    ``closeEnds``)."""
    if failure is not None:
        return WatchEnd("failed", failure)
    if watch:
        return _ENDED
    return WatchEnd("failed", RuntimeError("session closed"))


class _Followed:
    """One observer's place: its address, incarnation, value and pin."""

    __slots__ = (
        "incarnation",
        "key",
        "lock",
        "loop",
        "observer",
        "owner_ended",
        "registry",
        "task_id",
        "unpin",
        "value",
        "version",
        "watch",
    )

    def __init__(
        self,
        registry: _Observers,
        observer: DocumentObserver,
        key: Key,
        task_id: int | None,
        loaded: CommittedDocument,
        loop: asyncio.AbstractEventLoop | None,
        watch: bool,
    ) -> None:
        self.registry: _Observers | None = registry
        self.lock = registry.lock
        self.observer: DocumentObserver | None = observer
        self.key = key
        self.task_id = task_id
        self.incarnation: int | None = _record_id(loaded)
        # None while the address is absent: the Session keeps no retired value.
        self.value: OwnedJson | None = loaded.value
        self.version = loaded.version
        self.unpin: Callable[[], None] | None = None
        self.loop = loop
        # A watch (DE28b) ends after delivering its task's end and at close
        # ``ended``; an observer ends at once and at close ``failed``.
        self.watch = watch
        self.owner_ended = False

    def pin(self, incarnation: int | None) -> None:
        """Move the attach pin to ``incarnation`` (none while absent or detached)."""
        with self.lock:
            old, self.unpin = self.unpin, None
            registry = self.registry
            if registry is not None and incarnation is not None:
                self.unpin = registry.retention().attach(self.key, incarnation)
        if old is not None:
            old()

    def leave(self) -> DocumentObserver | None:
        """Detach once: the observer to end, or None when already detached."""
        with self.lock:
            registry, observer = self.registry, self.observer
            if registry is None:
                return None
            self.registry = self.observer = None
            self.value = None
            unpin, self.unpin = self.unpin, None
            registry.forget(self)
        if unpin is not None:
            unpin()
        return observer

    def end_owner(self) -> DocumentObserver | None:
        """A watch's task ended: no commit follows, nothing stays pinned.

        It stays registered for the close until it ends (its detach drops it).
        """
        with self.lock:
            if self.registry is None:
                return None
            self.owner_ended = True
            self.incarnation = self.value = None
            unpin, self.unpin = self.unpin, None
            observer = self.observer
        if unpin is not None:
            unpin()
        return observer

    def step(
        self, record_id: int, change: DocumentChanged | DocumentRetired
    ) -> WatchValue | None:
        """The call one change gives (Pi ``#observeDocument``), on the line.

        The transition runs under the lock, so a ``detach()`` on another
        thread either precedes it (no call) or follows it.
        """
        old: Callable[[], None] | None = None
        with self.lock:
            registry = self.registry
            if registry is None:
                return None
            if type(change) is DocumentRetired:
                last = self.value
                if record_id != self.incarnation or last is None:
                    return None
                self.incarnation, self.value = None, None
                old, self.unpin = self.unpin, None
                call = WatchValue(last, NO_OPS, True)
            else:
                assert type(change) is DocumentChanged
                if record_id != self.incarnation or change.version != self.version:
                    if record_id != self.incarnation:
                        self.incarnation = record_id
                        old = self.unpin
                        self.unpin = registry.retention().attach(self.key, record_id)
                    ops = OwnedJson([["r", change.value.thaw()]])
                    self.version = change.version
                elif change.ops == NO_OPS:
                    return None  # a migration-only base changes nothing here
                else:
                    ops = change.ops
                self.value = change.value
                call = WatchValue(change.value, ops, False)
        if old is not None:
            old()
        return call


@final
class DocumentObservation:
    """Pi ``Observation``: the attachment's ``value`` and an idempotent ``detach``."""

    __slots__ = ("_followed", "value")

    def __init__(self, value: OwnedJson, followed: _Followed) -> None:
        self.value = value
        self._followed: _Followed | None = followed

    def detach(self) -> None:
        """Nothing follows, not even the rest of a commit underway; no end."""
        followed, self._followed = self._followed, None
        if followed is not None:
            followed.leave()


class _Observers:
    """The Session's document observers, in attachment order."""

    __slots__ = (
        "_closed",
        "_followed",
        "_following",
        "_session",
        "_subscribed",
        "_tasks",
        "lock",
    )

    def __init__(self, session: Session) -> None:
        self._session = session
        self.lock = threading.Lock()
        self._followed: dict[_Followed, None] = {}
        self._tasks = 0
        self._following = self._subscribed = False
        self._closed = False

    def retention(self) -> Any:
        return self._session._cache.retention

    def add(self, followed: _Followed) -> None:
        """On the line: register ``followed`` and pin its incarnation."""
        session = self._session
        # Each subscription once, also when the other was refused at a seal.
        if not self._following:
            session._follow_commits(self._stored)
            self._following = True
        if not self._subscribed:
            session.subscribe_close(self._closing)
            self._subscribed = True
        with self.lock:
            if self._closed:
                failure = session.failure
                if failure is not None:
                    raise SessionFailed(failure) from failure
                raise SessionClosedError()
            self._followed[followed] = None
            if followed.task_id is not None:
                self._tasks += 1
        followed.pin(followed.incarnation)

    def forget(self, followed: _Followed) -> None:
        """Under the lock: ``followed`` leaves the registry."""
        if followed in self._followed:
            del self._followed[followed]
            if followed.task_id is not None:
                self._tasks -= 1

    def _stored(self, publication: CommitPublication) -> None:
        with self.lock:
            if not self._followed:
                return
            followed, tasks = tuple(self._followed), self._tasks
        ended = _terminal_tasks(publication.changes) if tasks else frozenset()
        self._dispatch(followed, _documents(publication.changes), ended)

    def held(self, changes: tuple[DocumentCommitChange, ...]) -> None:
        """Memory adopted a held commit: its own changes, nothing stored."""
        with self.lock:
            if not self._followed:
                return
            followed = tuple(self._followed)
        self._dispatch(followed, _documents(changes), frozenset())

    def _dispatch(
        self,
        followed: tuple[_Followed, ...],
        changes: list[_Change],
        ended: frozenset[int],
    ) -> None:
        for one in followed:
            if one.owner_ended:
                continue
            for record_id, key, change in changes:
                if one.registry is None:
                    break  # detached, also by an earlier observer's call
                if record_id != one.incarnation and key != one.key:
                    continue
                call = one.step(record_id, change)
                if call is not None:
                    self._advance(one, call)
            if one.task_id in ended:
                self._owner_ended(one)

    def _owner_ended(self, followed: _Followed) -> None:
        """A task document's task ended (Pi ``ownerEnded``).

        An observer ends now; a watch delivers what is pending first.
        """
        if followed.watch:
            watch = followed.end_owner()
            if watch is not None:
                cast(Any, watch).end_after_delivery()
            return
        observer = followed.leave()
        if observer is not None:
            end_observer(self._session, observer, _ENDED, followed.loop)

    def _advance(self, followed: _Followed, call: WatchValue) -> None:
        with followed.lock:
            observer, loop = followed.observer, followed.loop
        if observer is not None:
            deliver(self._session, observer, call, loop, followed.leave)

    def _closing(self) -> None:
        """Close began (also on failure): end every observer once, at the seal."""
        failure = self._session.failure
        with self.lock:
            self._closed = True
            followed = tuple(self._followed)
        for one in followed:
            loop = one.loop
            observer = one.leave()
            if observer is not None:
                end = close_end(failure, watch=one.watch)
                end_observer(self._session, observer, end, loop)


class DocumentObserving:
    """``Session`` base: ``observe_doc``/``aobserve_doc`` (Pi ``observeDoc``)."""

    __slots__ = ("_doc_observers",)
    _doc_observers: _Observers

    def observe_doc(
        self,
        raw: Token,
        observer: DocumentObserver,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
        cancel: CancelView | None = None,
    ) -> DocumentObservation | None:
        """Attach ``observer`` to ``raw``'s address on the line; None when absent."""
        session = cast("Session", self)
        session._owner._assert_usable()
        found, address = _resolve(raw, conversation_id, task_id, key)
        view = _checked_arguments(observer, cancel)

        def attach(loaded: CommittedDocument | None) -> DocumentObservation | None:
            return self._attach(raw, found, task_id, observer, loaded)

        return self._acquire("observe_doc", raw, found, address, view, attach)

    async def aobserve_doc(
        self,
        raw: Token,
        observer: DocumentObserver,
        *,
        conversation_id: int | None = None,
        task_id: int | None = None,
        key: object = OMITTED,
        cancel: CancelView | None = None,
    ) -> DocumentObservation | None:
        """``observe_doc()`` from this task; the attachment runs on the line."""
        session = cast("Session", self)
        session._owner._assert_usable()
        found, address = _resolve(raw, conversation_id, task_id, key)
        view = _checked_arguments(observer, cancel)

        def attach(loaded: CommittedDocument | None) -> DocumentObservation | None:
            return self._attach(raw, found, task_id, observer, loaded)

        return await self._aacquire("aobserve_doc", raw, found, address, view, attach)

    def _acquire(
        self,
        method: str,
        raw: Token,
        found: Key,
        address: DocumentAddress,
        view: CancelView | None,
        attach: Callable[[CommittedDocument | None], _A],
    ) -> _A:
        """On the line, as one job: load the document and ``attach`` to it."""
        session = cast("Session", self)
        storage, cache = session._owner.storage, session._cache

        def job() -> _A:
            _not_cancelled(view)
            loaded = _drive(_load_document(storage, cache, raw, found, address))
            _not_cancelled(view)
            return attach(loaded)

        return session._on_line_sync(method, job)

    async def _aacquire(
        self,
        method: str,
        raw: Token,
        found: Key,
        address: DocumentAddress,
        view: CancelView | None,
        attach: Callable[[CommittedDocument | None], _A],
    ) -> _A:
        """``_acquire()`` from this task: cancelling it before the attachment attaches nothing."""
        from .session_core import _AsyncDriver

        session = cast("Session", self)
        storage, cache = session._owner.storage, session._cache
        driver = _AsyncDriver(asyncio.get_running_loop())

        async def job() -> _A:
            _not_cancelled(view)
            loaded = await driver.run(
                _load_document(storage, cache, raw, found, address)
            )
            _not_cancelled(view)
            return attach(loaded)

        return await session._on_line_async(method, job)

    def _attach(
        self,
        raw: Token,
        found: Key,
        task_id: int | None,
        observer: DocumentObserver,
        loaded: CommittedDocument | None,
        *,
        watch: bool = False,
    ) -> DocumentObservation | None:
        """On the line, after the load: follow the incarnation found."""
        session = cast("Session", self)
        document = checked(raw, loaded)
        if document is None:
            return None
        registry = getattr(self, "_doc_observers", None)
        if registry is None:
            registry = self._doc_observers = _Observers(session)
        loop = _attach_loop(session)
        followed = _Followed(
            registry,
            observer,
            found,
            task_id if raw.scope == "task" else None,
            document,
            loop,
            watch,
        )
        registry.add(followed)
        return DocumentObservation(document.value, followed)

    def _publish_held(self, changes: tuple[DocumentCommitChange, ...]) -> None:
        """Memory adopted a held commit (Pi ``#hold`` ``{ kind: "memory" }``)."""
        registry = getattr(self, "_doc_observers", None)
        if registry is None:
            return
        try:
            registry.held(changes)
        except BaseException as error:
            cast("Session", self)._owner.fail(error)
            raise


def _checked_arguments(observer: object, cancel: object) -> CancelView | None:
    if not callable(getattr(observer, "advance", None)) or not callable(
        getattr(observer, "end", None)
    ):
        raise TypeError("Expected a document observer with advance and end")
    return _cancel_view(cast(CancelView | None, cancel))


def _not_cancelled(view: CancelView | None) -> None:
    if view is not None and view.cancelled:
        raise WaitCancelled("document observer attachment was cancelled")


def _attach_loop(session: Session) -> asyncio.AbstractEventLoop | None:
    """The loop an observer's awaitables run on; never the private phase loop."""
    try:
        loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
    except RuntimeError:
        return None
    return None if loop is session._phase_loop else loop


def _record_id(document: CommittedDocument) -> int:
    return cast(int, document.record.to_tree()["id"])


def _documents(
    changes: tuple[StorageWrite | DocumentCommitChange, ...],
) -> list[_Change]:
    """Each document change once, with its record ID and address."""
    found: list[_Change] = []
    for change in changes:
        if type(change) is DocumentChanged or type(change) is DocumentRetired:
            tree = cast(dict[str, Any], change.record.to_tree())
            found.append((tree["id"], address_key(tree), change))
    return found


def _terminal_tasks(
    changes: tuple[StorageWrite | DocumentCommitChange, ...],
) -> frozenset[int]:
    """The tasks a commit makes terminal (Pi: a task document's owner ends)."""
    ended = set()
    for change in changes:
        if type(change) is StorageWrite:
            head = change.head
            if head.type == "task" and head.terminal:
                ended.add(cast(int, head.id))
    return frozenset(ended)
