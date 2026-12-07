"""The task graph view (DE28e, Pi 1.5 ``observeTaskGraph``/``watchTaskGraph``).

Semantics adapted from Pi durable 1.5.0 ``packages/durable/src/harness/task-graph.ts``
(``TaskGraphView``, ``advance``, ``publish``, ``nodeOf``, ``stateOf``) and
``harness/scheduler.ts`` (``blockedSubject``, ``blockedReason``,
``subscribeBlocked``) and spec §9.4 at f9a26365568127461c47a07a37dcb42c140a3ac5,
MIT Copyright (c) 2025 Mario Zechner; notice:
tests/fixtures/durable/UPSTREAM-LICENSE.txt.

The graph shows every live task of the Session (``pending``, ``running``,
``waiting``, ``sleeping``, ``completing``) as a node keyed by its decimal ID:
kind, conversation, owner task, ``background``, ``abortRequested``, Pi's state
without checkpoint or outcome payloads, the conversations the task owns (ID
order) and, when no registered definition can take it, why (``blocked``:
``missing_task``, ``task_too_old``, ``migration_failed``). The scheduler keeps
at most one mount, built on the Session line by its first observer and
dropped with its last. The mount advances from stored commits at their
publication (a held commit changes documents only, which the graph does not
show); a commit that changes no node gives no call. ``blocked`` follows the
registry: a registry change or a newly failed migration re-derives every
node's reason on the line, outside any commit, and publishes the nodes that
changed. Close ends every observer once, ``failed`` with a fresh
``RuntimeError("session closed")``, a Session failure ``failed`` with its
error, a watch ``ended`` at a clean close; an observer that raises is
reported ``listener_error``, detached and ended ``listener_error``.

Python spelling, documented decisions (docs/specs/2026-12-07-durable-de28-slices.md):

* ``TaskGraphViewing`` is the ``TaskScheduler`` base (Pi's graph is the
  Harness's, which needs the registry): ``observe_task_graph``,
  ``aobserve_task_graph``, ``watch_task_graph`` and ``awatch_task_graph``.
* ``TaskGraph``, ``TaskGraphNode`` and ``TaskGraphState`` are frozen records
  whose ``thaw()`` is Pi's JSON shape; unchanged nodes are shared between
  revisions and observers.
* A blocked refresh runs as a Session line job on its own thread (as the held
  documents' deadline does), coalesced while one is queued.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Protocol, cast

from ..agent.json_values import OwnedJson
from .document_observers import WatchEnd, _attach_loop, _not_cancelled
from .session import CancelView, SessionClosedError, SessionFailed, WaitCancelled
from .session import _view as _cancel_view
from .storage import ConversationQuery, StorageWrite, TaskQuery
from .task_values import identity
from .tx import _drive, _Io
from .watches import Watch, WatchFeed

if TYPE_CHECKING:
    from .definition_generation import DefinitionBinding, DefinitionGeneration
    from .scheduler import TaskScheduler
    from .session_core import CommitPublication, Session

BlockedReason = Literal["missing_task", "task_too_old", "migration_failed"]
LIVE_STATUSES = ("pending", "running", "waiting", "sleeping", "completing")
SCAN_PAGE_SIZE = 256


@dataclass(frozen=True, slots=True)
class TaskGraphState:
    """Pi ``TaskGraphState``: a live task's status without payloads.

    ``phase`` is the checkpoint's ``phase`` (``None`` when the checkpoint
    names none, and for ``completing``); ``on`` and ``policy`` are set while
    ``waiting``, ``until`` while ``sleeping``, ``outcome`` (the held
    outcome's status) while ``completing``.
    """

    status: str
    phase: str | None = None
    on: tuple[int, ...] | None = None
    policy: str | None = None
    until: int | float | None = None
    outcome: str | None = None

    def thaw(self) -> dict[str, Any]:
        if self.status == "completing":
            return {"status": "completing", "outcome": self.outcome}
        tree: dict[str, Any] = {"status": self.status, "phase": self.phase}
        if self.status == "waiting":
            tree["on"] = list(self.on or ())
            tree["policy"] = self.policy
        elif self.status == "sleeping":
            tree["until"] = self.until
        return tree


@dataclass(frozen=True, slots=True)
class TaskGraphNode:
    """Pi ``TaskGraphNode``; ``owner`` and ``blocked`` are ``None`` when absent."""

    id: int
    kind: str
    conversation_id: int
    owner: int | None
    background: bool
    abort_requested: bool
    state: TaskGraphState
    conversations: tuple[int, ...]
    blocked: BlockedReason | None = None

    def thaw(self) -> dict[str, Any]:
        tree: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "conversationId": self.conversation_id,
        }
        if self.owner is not None:
            tree["owner"] = self.owner
        tree["background"] = self.background
        tree["abortRequested"] = self.abort_requested
        tree["state"] = self.state.thaw()
        tree["conversations"] = list(self.conversations)
        if self.blocked is not None:
            tree["blocked"] = self.blocked
        return tree


@dataclass(frozen=True, slots=True)
class TaskGraph:
    """Pi ``TaskGraph``: every live task, keyed by its decimal ID in ID order."""

    tasks: Mapping[str, TaskGraphNode]

    def thaw(self) -> dict[str, Any]:
        return {"tasks": {key: node.thaw() for key, node in self.tasks.items()}}


@dataclass(frozen=True, slots=True)
class TaskGraphValue:
    """Chord ``WatchCall`` of kind ``value`` for the graph (never ``retired``)."""

    value: TaskGraph
    ops: OwnedJson
    retired: bool = False
    kind: Literal["value"] = field(default="value", init=False)


class TaskGraphObserver(Protocol):
    def advance(
        self, call: TaskGraphValue, context: CancelView | None, /
    ) -> object: ...
    def end(self, end: WatchEnd, /) -> object: ...


TaskGraphWatch = Watch[TaskGraph, TaskGraphValue]


@dataclass(frozen=True, slots=True)
class _Subject:
    """Pi ``BlockedSubject``: what the blocked reason reads of a live task.

    ``builtin`` is whether a built-in kind's own migration takes the stored
    version (built-in definitions never change with the registry).
    """

    id: int
    kind: str
    version: int | float
    abort_requested: bool
    abort_reason: str | None
    status: str
    builtin: bool


def _subject(row: dict[str, Any], generation: DefinitionGeneration) -> _Subject:
    from .generation_tasks import GENERATION_NAME, TOOL_NAME, generation_migrates

    builtin = False
    if row["kind"] in (GENERATION_NAME, TOOL_NAME):
        binding = generation.bindings.get(identity(row["kind"]))
        builtin = binding is not None and generation_migrates(row, binding.captured)
    return _Subject(
        row["id"],
        row["kind"],
        row["version"],
        row["abortRequested"],
        row.get("abortReason"),
        row["state"]["status"],
        builtin,
    )


def blocked_reason(
    subject: _Subject,
    generation: DefinitionGeneration,
    failures: Mapping[int, DefinitionBinding],
) -> BlockedReason | None:
    """Pi ``blockedReason``: why no registered definition can take the task.

    A running task, one holding its outcome and an explicitly abort-marked one
    are never blocked (a ``restart`` mark waits for its definition). Native
    built-in kinds migrate only through their own handlers, as reservation
    decides (``TaskScheduler._fitting_definition``).
    """
    from .generation_tasks import GENERATION_NAME, TOOL_NAME

    if subject.status in ("running", "completing", "terminal"):
        return None
    if subject.abort_requested and subject.abort_reason is None:
        return None
    binding = generation.bindings.get(identity(subject.kind))
    if binding is None:
        return "missing_task"
    definition = binding.captured
    if definition.version == subject.version:
        return None
    if definition.version < subject.version:
        return "task_too_old"
    if subject.kind in (GENERATION_NAME, TOOL_NAME):
        return None if subject.builtin else "migration_failed"
    if failures.get(subject.id) is binding or definition.migrate is None:
        return "migration_failed"
    return None


def _state(row: dict[str, Any]) -> TaskGraphState:
    state = row["state"]
    status = state["status"]
    if status in ("completing", "terminal"):
        return TaskGraphState("completing", outcome=state["outcome"]["status"])
    checkpoint = state.get("checkpoint")
    phase = checkpoint.get("phase") if type(checkpoint) is dict else None
    phase = phase if type(phase) is str else None
    if status == "waiting":
        return TaskGraphState(
            status, phase, on=tuple(state["on"]), policy=state["policy"]
        )
    if status == "sleeping":
        return TaskGraphState(status, phase, until=state["until"])
    return TaskGraphState(status, phase)


def _node(
    row: dict[str, Any],
    conversations: tuple[int, ...],
    blocked: BlockedReason | None,
) -> TaskGraphNode:
    return TaskGraphNode(
        row["id"],
        row["kind"],
        row["conversationId"],
        row.get("owner"),
        row["background"],
        row["abortRequested"],
        _state(row),
        conversations,
        blocked,
    )


class _Mount:
    """The scheduler's graph, shared by its observers (changed on the line)."""

    __slots__ = ("changes", "observers", "records", "value")

    def __init__(
        self, value: TaskGraph, records: dict[str, _Subject], changes: int
    ) -> None:
        self.value = value
        # The graph's change count when the build read the registry.
        self.changes = changes
        # What the blocked reason reads of each live task, so a refresh can
        # derive it again without payloads.
        self.records = records
        self.observers: dict[_Attached, None] = {}


class _Attached:
    """One observer of the mount."""

    __slots__ = ("loop", "mount", "observer", "registry")

    def __init__(
        self,
        registry: _Graph,
        mount: _Mount,
        observer: TaskGraphObserver,
        loop: asyncio.AbstractEventLoop | None,
    ) -> None:
        self.registry: _Graph | None = registry
        self.mount = mount
        self.observer: TaskGraphObserver | None = observer
        self.loop = loop

    def leave(self) -> TaskGraphObserver | None:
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


class TaskGraphObservation:
    """Pi ``Observation`` of the graph: ``value`` and an idempotent ``detach``."""

    __slots__ = ("_attached", "value")

    def __init__(self, value: TaskGraph, attached: _Attached) -> None:
        self.value = value
        self._attached: _Attached | None = attached

    def detach(self) -> None:
        """Nothing follows, not even the rest of a commit underway; no end."""
        attached, self._attached = self._attached, None
        if attached is not None:
            attached.leave()


class _Graph:
    """The scheduler's task graph mount and its blocked refresh."""

    __slots__ = (
        "_changes",
        "_closed",
        "_following",
        "_mount",
        "_refresh_queued",
        "_scheduler",
        "_session",
        "lock",
    )

    def __init__(self, scheduler: TaskScheduler) -> None:
        self._scheduler = scheduler
        self._session: Session = scheduler._session
        self.lock = threading.Lock()
        self._mount: _Mount | None = None
        self._following = self._closed = self._refresh_queued = False
        # Counts every blocked change, also while no mount exists, so a mount
        # built across one refreshes when it is installed (review round 1).
        self._changes = 0

    @property
    def mount(self) -> _Mount | None:
        with self.lock:
            return self._mount

    def add(self, attached: _Attached) -> None:
        """On the line: register ``attached`` and its mount."""
        session = self._session
        if not self._following:
            session._follow_commits(self._stored)
            session.subscribe_close(self._closing)
            self._following = True
        with self.lock:
            if self._closed:
                failure = session.failure
                if failure is not None:
                    raise SessionFailed(failure) from failure
                raise SessionClosedError()
            mount = attached.mount
            installed = self._mount is not mount
            self._mount = mount
            mount.observers[attached] = None
            stale = installed and mount.changes != self._changes
        if stale:
            # A registry change or failed migration came after the build read
            # the registry, while no mount could hear it.
            self._queue_refresh()

    def forget(self, attached: _Attached) -> None:
        """Under the lock: ``attached`` leaves; the mount goes with its last observer."""
        mount = attached.mount
        mount.observers.pop(attached, None)
        if not mount.observers and self._mount is mount:
            self._mount = None

    # -- registry --------------------------------------------------------------------

    def _registry(
        self,
    ) -> tuple[DefinitionGeneration, dict[int, DefinitionBinding]]:
        """The current definitions and failed migrations (Pi reads the snapshot)."""
        scheduler = self._scheduler
        scheduler._sync_registry()
        with scheduler._guard:
            return scheduler._definition_generation, dict(scheduler._migration_failures)

    # -- publication -----------------------------------------------------------------

    def _stored(self, publication: CommitPublication) -> None:
        """Pi ``advance``: a stored commit's node operations, published once."""
        mount = self.mount
        if mount is None:
            return
        rows, owned = _changes(publication)
        if not rows and not owned:
            return
        ops: list[Any] = []
        tasks = dict(mount.value.tasks)
        if rows:
            generation, failures = self._registry()
            for row in rows:
                _advance_task(mount, tasks, ops, row, generation, failures)
        # After the tasks, so a conversation created with its owner in one
        # commit finds the owner's node; each owner's list is sorted again.
        created: dict[str, list[int]] = {}
        for owner, id in owned:
            if str(owner) in tasks:
                created.setdefault(str(owner), []).append(id)
        for key, ids in created.items():
            node = tasks[key]
            conversations = tuple(sorted({*node.conversations, *ids}))
            if conversations != node.conversations:
                tasks[key] = replace(node, conversations=conversations)
                ops.append(["s", ["tasks", key, "conversations"], list(conversations)])
        self._publish(mount, ops, tasks)

    def _publish(
        self, mount: _Mount, ops: list[Any], tasks: dict[str, TaskGraphNode]
    ) -> None:
        """Set the mount's next revision and hand it to every observer."""
        if not ops:
            return
        value = TaskGraph(MappingProxyType(_ordered(tasks)))
        call = TaskGraphValue(value, OwnedJson(ops))
        with self.lock:
            mount.value = value
            attached = tuple(mount.observers)
        for each in attached:
            self._call(each, call)

    def _call(self, attached: _Attached, call: TaskGraphValue) -> None:
        with self.lock:
            observer, loop = attached.observer, attached.loop
        if observer is None:
            return  # detached, also by an earlier observer's call

        def fault(error: BaseException) -> None:
            try:
                self._session._listener_error(error)
            finally:
                detached = attached.leave()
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
        observer: TaskGraphObserver,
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
            mount, self._mount = self._mount, None
            attached = () if mount is None else tuple(mount.observers)
        end = WatchEnd(
            "failed", failure if failure is not None else RuntimeError("session closed")
        )
        for each in attached:
            loop = each.loop
            observer = each.leave()
            if observer is not None:
                clean = failure is None and getattr(
                    observer, "ends_ended_at_close", False
                )
                self._end(observer, WatchEnd("ended") if clean else end, loop)

    # -- blocked refresh -------------------------------------------------------------

    def blocked_changed(self) -> None:
        """Blocked reasons may have changed without a commit (Pi
        ``subscribeBlocked``): re-derive them on the line, outside any commit.

        Runs as a line job on its own thread, so a caller on the line (a
        failed migration inside a reservation) or on the phase loop never
        waits; one refresh is queued at a time.
        """
        with self.lock:
            self._changes += 1
        self._queue_refresh()

    def _queue_refresh(self) -> None:
        with self.lock:
            if self._mount is None or self._closed or self._refresh_queued:
                return
            self._refresh_queued = True
        threading.Thread(
            target=self._refresh, name="pipy-durable-task-graph", daemon=True
        ).start()

    def _refresh(self) -> None:
        try:
            self._session._on_line_sync("refresh_task_graph", self._refresh_on_line)
        except (SessionClosedError, SessionFailed):
            # Pi: rejected only once the Session is closing or failed; the
            # close ends every observer, so nothing is left to refresh.
            pass
        except Exception as error:  # noqa: BLE001 - a refresh has no caller
            self._session.fail(error)

    def _refresh_on_line(self) -> None:
        # A change from here on queues another refresh, which reads it.
        with self.lock:
            self._refresh_queued = False
            mount = self._mount
        if mount is None:
            return
        generation, failures = self._registry()
        ops: list[Any] = []
        tasks = dict(mount.value.tasks)
        for key, subject in mount.records.items():
            blocked = blocked_reason(subject, generation, failures)
            node = tasks.get(key)
            if node is None or blocked == node.blocked:
                continue
            path = ["tasks", key, "blocked"]
            ops.append(["d", path] if blocked is None else ["s", path, blocked])
            tasks[key] = replace(node, blocked=blocked)
        self._publish(mount, ops, tasks)


def _changes(
    publication: CommitPublication,
) -> tuple[list[dict[str, Any]], list[tuple[int, int]]]:
    """The commit's task rows and its (owner task, conversation) creations."""
    rows: list[dict[str, Any]] = []
    owned: list[tuple[int, int]] = []
    for change in publication.changes:
        if type(change) is not StorageWrite:
            continue
        # Only task rows are thawed; an owned conversation is in the head.
        head = change.head
        if head.type == "task":
            rows.append(cast(dict[str, Any], change.to_tree())["value"])
        elif head.type == "conversation" and head.owner_task_id is not None:
            owned.append((head.owner_task_id, cast(int, head.id)))
    return rows, owned


def _advance_task(
    mount: _Mount,
    tasks: dict[str, TaskGraphNode],
    ops: list[Any],
    row: dict[str, Any],
    generation: DefinitionGeneration,
    failures: Mapping[int, DefinitionBinding],
) -> None:
    """One task row of a commit: its node set, deleted or unchanged."""
    key = str(row["id"])
    previous = tasks.get(key)
    if row["state"]["status"] == "terminal":
        mount.records.pop(key, None)
        if previous is not None:
            ops.append(["d", ["tasks", key]])
            del tasks[key]
        return
    subject = _subject(row, generation)
    mount.records[key] = subject
    conversations = () if previous is None else previous.conversations
    node = _node(row, conversations, blocked_reason(subject, generation, failures))
    if node != previous:
        ops.append(["s", ["tasks", key], node.thaw()])
        tasks[key] = node


def _ordered(tasks: dict[str, TaskGraphNode]) -> dict[str, TaskGraphNode]:
    """Decimal keys in ID order, as a JavaScript object orders integer keys."""
    return {key: tasks[key] for key in sorted(tasks, key=int)}


async def _scan(call: Any, query: Any) -> list[Any]:
    items: list[Any] = []
    cursor = None
    while True:
        page = await _Io(partial(call, query, SCAN_PAGE_SIZE, cursor))
        items.extend(page.items)
        cursor = page.next
        if cursor is None:
            return items


async def _build(graph: _Graph) -> _Mount:
    """On the line: read every live task and its owned conversations."""
    storage = graph._session._owner.storage
    rows: list[dict[str, Any]] = []
    for status in LIVE_STATUSES:
        found = await _scan(storage.scan_tasks, TaskQuery({"status": status}))
        rows.extend(cast(dict[str, Any], record.to_tree()) for record in found)
    rows.sort(key=lambda row: cast(int, row["id"]))
    with graph.lock:
        changes = graph._changes
    generation, failures = graph._registry()
    tasks: dict[str, TaskGraphNode] = {}
    subjects: dict[str, _Subject] = {}
    for row in rows:
        owned = await _scan(
            storage.scan_conversations,
            ConversationQuery({"ownerTaskId": row["id"]}),
        )
        conversations = tuple(sorted(cast(int, c.to_tree()["id"]) for c in owned))
        subject = _subject(row, generation)
        key = str(row["id"])
        tasks[key] = _node(
            row, conversations, blocked_reason(subject, generation, failures)
        )
        subjects[key] = subject
    # A fresh revision per mount, even when empty (Pi builds a new object).
    return _Mount(TaskGraph(MappingProxyType(tasks)), subjects, changes)


class _GraphFeed(WatchFeed[TaskGraph, TaskGraphValue]):
    """The mount's observer of one graph watch."""

    __slots__ = ()
    # A watch ends ``ended`` at a clean close (Pi ``closeEnds``).
    ends_ended_at_close: ClassVar[bool] = True


def blocked_changed(scheduler: TaskScheduler) -> None:
    """A registry change or a newly failed migration: refresh a mounted graph."""
    graph = getattr(scheduler, "_task_graph", None)
    if graph is not None:
        graph.blocked_changed()


class TaskGraphViewing:
    """``TaskScheduler`` base: the task graph view (Pi ``observeTaskGraph``,
    ``watchTaskGraph``)."""

    _session: Session
    _task_graph: _Graph | None = None

    def observe_task_graph(
        self, observer: TaskGraphObserver, *, cancel: CancelView | None = None
    ) -> TaskGraphObservation:
        """Attach ``observer`` to the task graph atomically on the line.

        Its ``value`` holds every commit before the attachment; ``advance``
        gets the next revision for each later commit that changes a node and
        each blocked refresh. A cancelled ``cancel`` raises ``WaitCancelled``
        and attaches nothing.
        """
        session = self._session
        session._owner._assert_usable()
        view = _checked(observer, cancel)

        def job() -> TaskGraphObservation:
            _not_cancelled(view)
            graph = self._graph()
            mount = graph.mount
            if mount is None:
                mount = _drive(_build(graph))
            return self._attach_graph(observer, view, mount)

        return session._on_line_sync("observe_task_graph", job)

    async def aobserve_task_graph(
        self, observer: TaskGraphObserver, *, cancel: CancelView | None = None
    ) -> TaskGraphObservation:
        """``observe_task_graph()`` from this task; the attachment runs on the line."""
        from .session_core import _AsyncDriver

        session = self._session
        session._owner._assert_usable()
        view = _checked(observer, cancel)
        driver = _AsyncDriver(asyncio.get_running_loop())

        async def job() -> TaskGraphObservation:
            _not_cancelled(view)
            graph = self._graph()
            mount = graph.mount
            if mount is None:
                mount = await driver.run(_build(graph))
            return self._attach_graph(observer, view, mount)

        return await session._on_line_async("aobserve_task_graph", job)

    def watch_task_graph(self, *, cancel: CancelView | None = None) -> TaskGraphWatch:
        """A serialized watch of the graph; its listener runs on the private
        observer loop. A later cancellation of ``cancel`` ends it ``aborted``."""
        session = self._session
        session._owner._assert_usable()
        feed = _GraphFeed()
        view = _checked(feed, cancel)

        def job() -> TaskGraphWatch:
            _not_cancelled(view)
            graph = self._graph()
            mount = graph.mount
            if mount is None:
                mount = _drive(_build(graph))
            return self._attach_graph_watch(feed, view, mount)

        return session._on_line_sync("watch_task_graph", job)

    async def awatch_task_graph(
        self, *, cancel: CancelView | None = None
    ) -> TaskGraphWatch:
        """``watch_task_graph()`` from this task; its listener runs on this loop."""
        from .session_core import _AsyncDriver

        session = self._session
        session._owner._assert_usable()
        feed = _GraphFeed()
        view = _checked(feed, cancel)
        driver = _AsyncDriver(asyncio.get_running_loop())

        async def job() -> TaskGraphWatch:
            _not_cancelled(view)
            graph = self._graph()
            mount = graph.mount
            if mount is None:
                mount = await driver.run(_build(graph))
            return self._attach_graph_watch(feed, view, mount)

        return await session._on_line_async("awatch_task_graph", job)

    def _graph(self) -> _Graph:
        graph = self._task_graph
        if graph is None:
            graph = self._task_graph = _Graph(cast("TaskScheduler", self))
        return graph

    def _attach_graph(
        self,
        observer: TaskGraphObserver,
        view: CancelView | None,
        mount: _Mount,
    ) -> TaskGraphObservation:
        """On the line, after the build: register without a suspension point."""
        _not_cancelled(view)
        graph = self._graph()
        attached = _Attached(graph, mount, observer, _attach_loop(self._session))
        graph.add(attached)
        return TaskGraphObservation(mount.value, attached)

    def _attach_graph_watch(
        self, feed: _GraphFeed, view: CancelView | None, mount: _Mount
    ) -> TaskGraphWatch:
        session = self._session
        observation = self._attach_graph(feed, view, mount)
        watch = TaskGraphWatch(
            observation.value,
            observation.detach,
            session._listener_error,
            _attach_loop(session),
            TaskGraphValue,
        )
        feed.bind(watch)
        watch._observe_cancel(view)
        if view is not None and view.cancelled:
            raise WaitCancelled("task graph watch acquisition was cancelled")
        return watch


def _checked(observer: object, cancel: object) -> CancelView | None:
    if not callable(getattr(observer, "advance", None)) or not callable(
        getattr(observer, "end", None)
    ):
        raise TypeError("Expected a task graph observer with advance and end")
    return _cancel_view(cast(CancelView | None, cancel))
