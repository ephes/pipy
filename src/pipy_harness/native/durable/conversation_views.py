"""Conversation view mounts (DE28c, Pi 1.5 ``observeConversation``).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/harness/view.ts``
(``ConversationViews``, ``resolveWindow``, ``loadWindow``, ``advance``,
``prefixed``) and spec §9.3 at f9a26365568127461c47a07a37dcb42c140a3ac5, MIT
Copyright (c) 2025 Mario Zechner; notice: tests/fixtures/durable/UPSTREAM-LICENSE.txt.

A conversation view is a window over a conversation's fork-aware transcript
(``scan_entries``, entry ID order, head markers in place) and its built-in
documents. The Session keeps at most one mount per conversation, built on the
line by its first observer and dropped with its last; every observer has its
own window over it. A mount advances from the Session's commits as memory
adopts them: a stored commit at its publication, a deferred (held) one when
memory adopts it, before it is stored. Each commit that appends entries of
the conversation or changes a mounted document gives every observer one call
whose operations turn its previous revision into the next: the document
operations under ``["docs", kind]`` (a retirement deletes the kind, another
incarnation or definition version sets it whole), then the appended entries
as one splice, and, past the window's ``max``, one splice dropping its oldest
down to ``min`` and a set of ``before``. Unchanged parts are shared between
revisions. Close ends every observer once, ``failed`` with a fresh
``RuntimeError("session closed")``, a Session failure ``failed`` with its
error; an observer that raises is reported ``listener_error``, detached and
ended ``listener_error``.

Python spelling, documented decisions (docs/specs/2026-12-07-durable-de28-slices.md):

* ``ConversationViewing`` is a slotted base of ``Session`` (between
  ``DocumentWatching`` and ``Session``): ``observe_conversation`` and
  ``aobserve_conversation``. The mounts live in the Session (no scheduler).
* ``ConversationView`` is an immutable record (``conversation``, ``entries``,
  ``before``, ``docs``) whose ``thaw()`` is the plain JSON tree the operations
  apply to; ``ConversationWindow`` spells Pi's ``from`` as ``from_``.
* ``docs`` holds whichever of ``pi.agent``, ``pipy.live``, ``pi.inbox``,
  ``pi.provider`` and ``pi.usage`` exist, in Pi's order; ``pipy.live`` (run
  failure and compaction status) stands where Pi mounts ``pi.live`` (DE29g).
* Held commits reach the mounts after the document observers (DE28a order).
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast, final

from ..agent.json_values import OwnedJson
from .document_observers import WatchEnd, _attach_loop, _not_cancelled
from .document_watches import DocumentWatching
from .documents import Token
from .documents import resolve as _resolve
from .history_reads import checked
from .records import OMITTED, ConversationId, ConversationRecord, EntryRecord
from .session import CancelView, SessionClosedError, SessionFailed
from .session import _view as _cancel_view
from .storage import EntryQuery, StorageWrite
from .tx import (
    DocumentChanged,
    DocumentCommitChange,
    DocumentRetired,
    _drive,
    _Io,
    _load_document,
)

if TYPE_CHECKING:
    from .session_core import CommitPublication, Session

DEFAULT_WINDOW_MIN = 50
SCAN_PAGE_SIZE = 256
# Pi ``MOUNTED``, native ``pipy.live`` in the place of ``pi.live`` (DE29g).
MOUNTED_KINDS = ("pi.agent", "pipy.live", "pi.inbox", "pi.provider", "pi.usage")
_EMPTY_DOCS: Mapping[str, OwnedJson] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class ConversationWindow:
    """Pi ``ConversationWindow``: between ``min`` and ``max`` entries.

    The window starts with the newest ``min`` entries, takes appends and, once
    it would hold more than ``max``, drops its oldest in one splice down to
    ``min``. With ``from_`` it starts there instead when at most ``max``
    entries are at or after it; ``from_`` selects only the first value.
    """

    from_: int | None = None
    min: int | None = None  # default 50, an integer >= 1
    max: int | None = None  # default 2 * min, an integer >= min


@dataclass(frozen=True, slots=True, eq=False)
class ConversationView:
    """Pi ``ConversationView``: one immutable revision of an observer's window."""

    conversation: ConversationRecord
    entries: tuple[EntryRecord, ...]
    before: int | None
    docs: Mapping[str, OwnedJson]

    def thaw(self) -> dict[str, Any]:
        """The plain tree the operations apply to; ``before`` only when set."""
        tree: dict[str, Any] = {
            "conversation": self.conversation.to_tree(),
            "entries": [entry.to_tree() for entry in self.entries],
        }
        if self.before is not None:
            tree["before"] = self.before
        tree["docs"] = {kind: value.thaw() for kind, value in self.docs.items()}
        return tree


@dataclass(frozen=True, slots=True)
class ViewValue:
    """Chord ``WatchCall`` of kind ``value`` for a view (never ``retired``)."""

    value: ConversationView
    ops: OwnedJson
    retired: bool = False
    kind: Literal["value"] = field(default="value", init=False)


class ViewObserver(Protocol):
    def advance(self, call: ViewValue, context: CancelView | None, /) -> object: ...
    def end(self, end: WatchEnd, /) -> object: ...


@dataclass(frozen=True, slots=True)
class _Bounds:
    from_: int | None
    min: int
    max: int


def _integer(value: object) -> bool:
    return type(value) is int and -(2**53) < value < 2**53


def resolve_window(window: ConversationWindow | None) -> _Bounds:
    """Pi ``resolveWindow``; bounds that are not integers raise ``ValueError``."""
    if window is not None and type(window) is not ConversationWindow:
        raise TypeError("Expected a ConversationWindow")
    min_ = DEFAULT_WINDOW_MIN if window is None or window.min is None else window.min
    if not _integer(min_) or min_ < 1:
        raise ValueError(f"Window min must be an integer >= 1, got {min_!r}")
    max_ = 2 * min_ if window is None or window.max is None else window.max
    if not _integer(max_) or max_ < min_:
        raise ValueError(f"Window max must be an integer >= min ({min_}), got {max_!r}")
    from_ = None if window is None else window.from_
    if from_ is not None and (not _integer(from_) or from_ < 1):
        raise ValueError(f"Window from must be an entry ID, got {from_!r}")
    return _Bounds(from_, min_, max_)


class _Mount:
    """One conversation's documents, shared by its observers (line only)."""

    __slots__ = ("conversation", "docs", "id", "incarnations", "observers")

    def __init__(
        self,
        id: int,
        conversation: ConversationRecord,
        docs: Mapping[str, OwnedJson],
        incarnations: dict[str, tuple[int, int | float]],
    ) -> None:
        self.id = id
        self.conversation = conversation
        self.docs = docs
        # Mounted incarnation and version per kind; another is set whole.
        self.incarnations = incarnations
        self.observers: dict[_Windowed, None] = {}


class _Windowed:
    """One observer of a mount: its bounds and the revision it was last given."""

    __slots__ = ("loop", "max", "min", "mount", "observer", "registry", "value")

    def __init__(
        self,
        registry: _Views,
        mount: _Mount,
        bounds: _Bounds,
        value: ConversationView,
        observer: ViewObserver,
        loop: asyncio.AbstractEventLoop | None,
    ) -> None:
        self.registry: _Views | None = registry
        self.mount = mount
        self.min, self.max = bounds.min, bounds.max
        self.value = value
        self.observer: ViewObserver | None = observer
        self.loop = loop

    def leave(self) -> ViewObserver | None:
        """Detach once: the observer to end, or None when already detached."""
        registry = self.registry
        if registry is None:
            return None
        with registry.lock:
            if self.registry is None:
                return None
            observer, self.registry, self.observer = self.observer, None, None
            registry.forget(self)
        return observer


@final
class ConversationObservation:
    """Pi ``Observation`` of a view: ``value`` and an idempotent ``detach``."""

    __slots__ = ("_windowed", "value")

    def __init__(self, value: ConversationView, windowed: _Windowed) -> None:
        self.value = value
        self._windowed: _Windowed | None = windowed

    def detach(self) -> None:
        """Nothing follows, not even the rest of a commit underway; no end."""
        windowed, self._windowed = self._windowed, None
        if windowed is not None:
            windowed.leave()


class _Views:
    """The Session's view mounts, at most one per conversation."""

    __slots__ = ("_closed", "_following", "_mounts", "_session", "_subscribed", "lock")

    def __init__(self, session: Session) -> None:
        self._session = session
        self.lock = threading.Lock()
        self._mounts: dict[int, _Mount] = {}
        self._following = self._subscribed = False
        self._closed = False

    def mount(self, id: int) -> _Mount | None:
        with self.lock:
            return self._mounts.get(id)

    def add(self, windowed: _Windowed) -> None:
        """On the line: register ``windowed`` and its mount."""
        session = self._session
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
            mount = windowed.mount
            self._mounts[mount.id] = mount
            mount.observers[windowed] = None

    def forget(self, windowed: _Windowed) -> None:
        """Under the lock: ``windowed`` leaves; its mount goes with its last observer."""
        mount = windowed.mount
        mount.observers.pop(windowed, None)
        if not mount.observers and self._mounts.get(mount.id) is mount:
            del self._mounts[mount.id]

    def _stored(self, publication: CommitPublication) -> None:
        self.publish(publication.changes)

    def publish(self, changes: tuple[StorageWrite | DocumentCommitChange, ...]) -> None:
        """Advance each mount by one adopted commit (Pi ``advance``)."""
        with self.lock:
            if not self._mounts:
                return
            mounts = tuple(self._mounts.values())
        entries: dict[int, list[EntryRecord]] = {}
        mounted = {mount.id for mount in mounts}
        for change in changes:
            # Only entries of a mounted conversation are thawed (DE28f).
            if type(change) is StorageWrite:
                head = change.head
                if head.type == "entry" and head.conversation_id in mounted:
                    value = cast(dict[str, Any], change.to_tree())["value"]
                    entries.setdefault(value["conversationId"], []).append(
                        EntryRecord(value)
                    )
        for mount in mounts:
            self._advance(mount, changes, tuple(entries.get(mount.id, ())))

    def _advance(
        self,
        mount: _Mount,
        changes: tuple[StorageWrite | DocumentCommitChange, ...],
        appended: tuple[EntryRecord, ...],
    ) -> None:
        doc_ops = _document_ops(mount, changes)
        if not doc_ops and not appended:
            return
        with self.lock:
            observers = tuple(mount.observers)
        inserted = [entry.to_tree() for entry in appended] if appended else None
        for windowed in observers:
            call = self._step(windowed, mount, doc_ops, appended, inserted)
            if call is not None:
                self._call(windowed, call)

    def _step(
        self,
        windowed: _Windowed,
        mount: _Mount,
        doc_ops: list[Any],
        appended: tuple[EntryRecord, ...],
        inserted: list[Any] | None,
    ) -> ViewValue | None:
        """One window's next revision, under the lock against a detach."""
        with self.lock:
            if windowed.registry is None:
                return None
            previous = windowed.value
            entries, before, ops = previous.entries, previous.before, list(doc_ops)
            if appended:
                ops.append(["p", ["entries"], len(entries), 0, inserted])
                entries = entries + appended
                if len(entries) > windowed.max:
                    drop = len(entries) - windowed.min
                    before = entries[drop - 1].id
                    entries = entries[drop:]
                    ops.append(["p", ["entries"], 0, drop, []])
                    ops.append(["s", ["before"], before])
            value = ConversationView(mount.conversation, entries, before, mount.docs)
            windowed.value = value
        return ViewValue(value, OwnedJson(ops))

    def _call(self, windowed: _Windowed, call: ViewValue) -> None:
        with self.lock:
            observer, loop = windowed.observer, windowed.loop
        if observer is None:
            return  # detached, also by an earlier observer's call

        def fault(error: BaseException) -> None:
            try:
                self._session._listener_error(error)
            finally:
                detached = windowed.leave()
                if detached is not None:
                    self._end(detached, WatchEnd("listener_error", error), loop)

        try:
            result = observer.advance(call, None)
            if inspect.isawaitable(result):
                from .session_core import _observe_awaitable

                _observe_awaitable(result, loop, fault)
        except Exception as error:  # noqa: BLE001 - a host fault is contained
            fault(error)

    def _end(
        self,
        observer: ViewObserver,
        end: WatchEnd,
        loop: asyncio.AbstractEventLoop | None,
    ) -> None:
        report = self._session._listener_error
        try:
            result = observer.end(end)
            if inspect.isawaitable(result):
                from .session_core import _observe_awaitable

                _observe_awaitable(result, loop, report)
        except Exception as error:  # noqa: BLE001 - an end cannot fail the Session
            report(error)

    def _closing(self) -> None:
        """Close began (also on failure): end every observer once, at the seal."""
        failure = self._session.failure
        with self.lock:
            self._closed = True
            observers = [w for m in self._mounts.values() for w in m.observers]
        end = WatchEnd(
            "failed", failure if failure is not None else RuntimeError("session closed")
        )
        for windowed in observers:
            loop = windowed.loop
            observer = windowed.leave()
            if observer is not None:
                # A watch (DE28d) ends ``ended`` at a clean close (Pi ``closeEnds``).
                clean = failure is None and getattr(
                    observer, "ends_ended_at_close", False
                )
                self._end(observer, WatchEnd("ended") if clean else end, loop)


def _document_ops(
    mount: _Mount, changes: tuple[StorageWrite | DocumentCommitChange, ...]
) -> list[Any]:
    """The mount's document operations of one commit; advances ``mount.docs``."""
    ops: list[Any] = []
    docs: dict[str, OwnedJson] | None = None
    for change in changes:
        if type(change) is not DocumentChanged and type(change) is not DocumentRetired:
            continue
        if change.conversation_id != mount.id:
            continue
        tree = cast(dict[str, Any], change.record.to_tree())
        kind = tree["kind"]
        if kind not in MOUNTED_KINDS or "key" in tree:
            continue
        path = ["docs", kind]
        mounted = mount.incarnations.get(kind)
        if type(change) is DocumentRetired:
            if mounted is None or mounted[0] != tree["id"]:
                continue
            del mount.incarnations[kind]
            docs = dict(mount.docs) if docs is None else docs
            docs.pop(kind, None)
            ops.append(["d", path])
            continue
        assert type(change) is DocumentChanged
        if mounted == (tree["id"], change.version):
            own = cast(list[Any], change.ops.thaw())
            if not own:
                continue  # a migration-only base changes nothing here
            ops.extend(_prefixed(op, path) for op in own)
        else:
            mount.incarnations[kind] = (tree["id"], change.version)
            ops.append(["s", path, change.value.thaw()])
        docs = dict(mount.docs) if docs is None else docs
        docs[kind] = change.value
    if docs is not None:
        mount.docs = MappingProxyType(_ordered(docs))
    return ops


def _ordered(docs: dict[str, OwnedJson]) -> dict[str, OwnedJson]:
    return {kind: docs[kind] for kind in MOUNTED_KINDS if kind in docs}


def _prefixed(op: list[Any], prefix: list[str]) -> list[Any]:
    """Pi ``prefixed``: ``op`` under ``prefix``; a root replacement sets the prefix."""
    if op[0] == "r":
        return ["s", prefix, op[1]]
    return [op[0], [*prefix, *op[1]], *op[2:]]


def _tokens() -> tuple[Token, ...]:
    """The mounted built-in documents, imported late (they import the Session)."""
    from .agent import AGENT_DOC
    from .generation import PROVIDER_DOC, USAGE_DOC
    from .inbox import INBOX
    from .submissions import LIVE

    return cast(tuple[Token, ...], (AGENT_DOC, LIVE, INBOX, PROVIDER_DOC, USAGE_DOC))


async def _hydrate(
    session: Session, id: int, mount: _Mount | None, bounds: _Bounds
) -> tuple[_Mount, tuple[EntryRecord, ...], int | None]:
    """On the line: the mount (built when absent) and a new window over it."""
    storage, cache = session._owner.storage, session._cache
    if mount is None:
        conversation = await _Io(partial(storage.conversation, ConversationId(id)))
        if conversation is None:
            raise ValueError(f"Conversation {id} does not exist")
        docs: dict[str, OwnedJson] = {}
        incarnations: dict[str, tuple[int, int | float]] = {}
        for token in _tokens():
            found, address = _resolve(token, id, None, OMITTED)
            loaded = checked(
                token, await _load_document(storage, cache, token, found, address)
            )
            if loaded is None:
                continue
            kind = cast(dict[str, Any], loaded.record.to_tree())["kind"]
            docs[kind] = loaded.value
            record_id = cast(int, loaded.record.to_tree()["id"])
            incarnations[kind] = (record_id, loaded.version)
        mount = _Mount(id, conversation, MappingProxyType(docs), incarnations)
    entries, before = await _load_window(storage, id, bounds)
    return mount, entries, before


async def _load_window(
    storage: Any, id: int, bounds: _Bounds
) -> tuple[tuple[EntryRecord, ...], int | None]:
    """Pi ``loadWindow``: from ``from_`` when at most ``max`` are at or after it,
    otherwise the newest ``min``, and the entry before them."""
    if bounds.from_ is not None:
        query = {"conversationId": id, "minEntryId": bounds.from_, "order": "ascending"}
        since = await _scan_up_to(storage, query, bounds.max + 1)
        if len(since) <= bounds.max:
            before = None
            if bounds.from_ > 1:
                page = await _Io(
                    partial(
                        storage.scan_entries,
                        EntryQuery(
                            {"conversationId": id, "maxEntryId": bounds.from_ - 1}
                        ),
                        1,
                    )
                )
                before = page.items[0].id if page.items else None
            return tuple(since), before
    newest = await _scan_up_to(storage, {"conversationId": id}, bounds.min + 1)
    before = newest.pop().id if len(newest) > bounds.min else None
    newest.reverse()
    return tuple(newest), before


async def _scan_up_to(
    storage: Any, query: dict[str, Any], limit: int
) -> list[EntryRecord]:
    """Up to ``limit`` entries of ``query``, following cursors past short pages."""
    entries: list[EntryRecord] = []
    owned, cursor = EntryQuery(query), None
    while True:
        size = min(SCAN_PAGE_SIZE, limit - len(entries))
        page = await _Io(partial(storage.scan_entries, owned, size, cursor))
        entries.extend(page.items)
        cursor = page.next
        if cursor is None or len(entries) >= limit:
            return entries


class ConversationViewing(DocumentWatching):
    """``Session`` base: ``observe_conversation`` (Pi ``observeConversation``)."""

    __slots__ = ("_conversation_views",)
    _conversation_views: _Views

    def observe_conversation(
        self,
        conversation_id: int,
        observer: ViewObserver,
        *,
        window: ConversationWindow | None = None,
        cancel: CancelView | None = None,
    ) -> ConversationObservation:
        """Attach ``observer`` to the conversation's view atomically on the line.

        Its ``value`` holds every commit before the attachment; ``advance``
        gets the next revision of its window for each later touching commit.
        A missing conversation raises ``ValueError`` on the line, a cancelled
        ``cancel`` ``WaitCancelled``, attaching nothing.
        """
        session = cast("Session", self)
        session._owner._assert_usable()
        bounds, view = _checked(conversation_id, observer, window, cancel)

        def job() -> ConversationObservation:
            _not_cancelled(view)
            mount = self._views().mount(conversation_id)
            loaded = _drive(_hydrate(session, conversation_id, mount, bounds))
            return self._attach_view(observer, bounds, view, loaded)

        return session._on_line_sync("observe_conversation", job)

    async def aobserve_conversation(
        self,
        conversation_id: int,
        observer: ViewObserver,
        *,
        window: ConversationWindow | None = None,
        cancel: CancelView | None = None,
    ) -> ConversationObservation:
        """``observe_conversation()`` from this task; the attachment runs on the line."""
        from .session_core import _AsyncDriver

        session = cast("Session", self)
        session._owner._assert_usable()
        bounds, view = _checked(conversation_id, observer, window, cancel)
        driver = _AsyncDriver(asyncio.get_running_loop())

        async def job() -> ConversationObservation:
            _not_cancelled(view)
            mount = self._views().mount(conversation_id)
            loaded = await driver.run(_hydrate(session, conversation_id, mount, bounds))
            return self._attach_view(observer, bounds, view, loaded)

        return await session._on_line_async("aobserve_conversation", job)

    def _views(self) -> _Views:
        views = getattr(self, "_conversation_views", None)
        if views is None:
            views = self._conversation_views = _Views(cast("Session", self))
        return views

    def _attach_view(
        self,
        observer: ViewObserver,
        bounds: _Bounds,
        view: CancelView | None,
        loaded: tuple[_Mount, tuple[EntryRecord, ...], int | None],
    ) -> ConversationObservation:
        """On the line, after hydration: register without a suspension point."""
        mount, entries, before = loaded
        _not_cancelled(view)
        registry = self._views()
        value = ConversationView(mount.conversation, entries, before, mount.docs)
        windowed = _Windowed(
            registry,
            mount,
            bounds,
            value,
            observer,
            _attach_loop(cast("Session", self)),
        )
        registry.add(windowed)
        return ConversationObservation(value, windowed)

    def _publish_held(self, changes: tuple[DocumentCommitChange, ...]) -> None:
        """Memory adopted a held commit: document observers, then the mounts."""
        super()._publish_held(changes)
        views = getattr(self, "_conversation_views", None)
        if views is None:
            return
        try:
            views.publish(changes)
        except BaseException as error:
            cast("Session", self)._owner.fail(error)
            raise


def _checked(
    conversation_id: object,
    observer: object,
    window: ConversationWindow | None,
    cancel: object,
) -> tuple[_Bounds, CancelView | None]:
    if type(conversation_id) is not int:
        raise TypeError("Expected a conversation ID")
    if not callable(getattr(observer, "advance", None)) or not callable(
        getattr(observer, "end", None)
    ):
        raise TypeError("Expected a view observer with advance and end")
    return resolve_window(window), _cancel_view(cast(CancelView | None, cancel))
