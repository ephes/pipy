"""Private sequential task execution on the existing Session authority (DE05b).

Adapted from Pi durable scheduler.ts at 2ec55d808d455b1a64a2bf7888198207a096120a,
MIT Copyright (c) 2025 Mario Zechner; see UPSTREAM-LICENSE.txt.
All scheduler metadata uses SessionLifecycle._cond, also the close/start guard.
User phases run on one owned asyncio host, never from a publication callback.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import math
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from .codec import OwnedJson
from .definition_generation import (
    RESERVED,
    DefinitionBinding,
    DefinitionGeneration,
    publication_name,
)
from .documents import Doc, DocFamily, Token
from .ordinary_ownership import (
    _AsyncOwnedLive,
    _cancellation_intent,
    _capture_async,
    _Conversation,
    _conversation,
    _fail_fast_wait,
    _failed_outcome,
    ordinary_idle,
)
from .records import OMITTED, ConversationRecord, EntryRecord, TaskRecord, safe_integer
from .restart_policy import RestartPolicy
from .scheduler_timers import Disarm, ForegroundTimers, SetTimer
from .scheduler_tool_admission import new_tool_children, tool_inputs
from .scheduler_wake import Wake, project
from .session import SessionClosedError, SessionFailed
from .session_core import (
    AsyncTx,
    CommitPersistence,
    CommitPublication,
    Session,
    SyncTx,
    _observer_tasks,
)
from .storage import (
    ConversationQuery,
    Cursor,
    EntryQuery,
    Page,
    StorageWrite,
    TaskQuery,
)
from .task_values import identity, json_equal
from .tasks import Task, migrate

if TYPE_CHECKING:
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

    from .generation_agent import AgentSource
    from .inspection_values import TaskInspection
    from .orphan_control import OrphanResult
    from .registry import RegistrySnapshot
    from .resolution_values import ResolutionResult, ResolutionTarget


Tree = dict[str, Any]
T = TypeVar("T")
LIVE = ("pending", "running", "waiting", "sleeping", "completing")


def _observed(future: asyncio.Future[Any]) -> None:
    if not future.cancelled():
        future.exception()


class InvocationEnded(RuntimeError):
    """The runtime no longer owns a running invocation."""


class UnsupportedTaskExecution(RuntimeError):
    """This private sequential runtime preserves work owned by a later slice."""


class TaskOutdated(RuntimeError):
    """Reported when a running task keeps its old definition because the
    registry's replacement cannot take it (Pi ``task_outdated``)."""

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


class TaskSignal:
    """Thread-safe cooperative shutdown signal; a waiter cannot cancel it."""

    def __init__(self) -> None:
        self._future: concurrent.futures.Future[None] = concurrent.futures.Future()

    @property
    def cancelled(self) -> bool:
        return self._future.done()

    async def wait(self) -> None:
        await asyncio.shield(asyncio.wrap_future(self._future))

    def _signal(self) -> None:
        # Only the host signals; concurrent readers use Future's own guard.
        if not self._future.done():
            self._future.set_result(None)


@dataclass(frozen=True, slots=True)
class TaskContext:
    signal: TaskSignal


@dataclass(frozen=True, slots=True)
class _Execution:
    """Constructor-only captured code and mode; registry publication cannot edit it."""

    definition: Task[Any, Any, Any]
    phases: Mapping[bytes, Callable[..., Awaitable[None]]]
    mode: Literal["run", "abort"]


_UNREPORTED = object()


@dataclass(eq=False, slots=True)
class _Invocation:
    task_id: int
    conversation_id: int
    execution: _Execution
    context: TaskContext
    cancellation_changed: asyncio.Event = field(default_factory=asyncio.Event)
    owned_requests: set[int] = field(default_factory=set)
    owned_wake: asyncio.Event = field(default_factory=asyncio.Event)
    timers: set[Disarm] = field(default_factory=set)  # phase-loop owned
    ended: bool = False
    mark_published: bool = False
    # DE23: the extension that installed the running definition, and the
    # replacement already reported as unable to take the task.
    extension: str | None = None
    outdated: object = _UNREPORTED
    retired: concurrent.futures.Future[None] = field(
        default_factory=concurrent.futures.Future
    )


def _state(record: Tree, state: Tree, *, progress: bool = False) -> Tree:
    result = {**record, "state": state}
    if progress or state["status"] in ("terminal", "completing"):
        result.pop("restarts", None)
    if state["status"] in ("terminal", "completing"):
        result.pop("memos", None)
    return result


async def _tasks(tx: AsyncTx) -> list[Tree]:
    result: list[Tree] = []
    cursor = None
    while True:
        page = await tx.scan_tasks(TaskQuery({}), 128, cursor)
        result.extend(row.to_tree() for row in page.items)
        cursor = page.next
        if cursor is None:
            return result


async def _conversations(tx: AsyncTx) -> list[Tree]:
    result: list[Tree] = []
    cursor = None
    while True:
        page = await tx.scan_conversations(ConversationQuery({}), 128, cursor)
        result.extend(row.to_tree() for row in page.items)
        cursor = page.next
        if cursor is None:
            return result


def _cancellation_changed(
    record: TaskRecord, previous: TaskRecord | None, *, watch_ancestors: bool
) -> bool:
    row = cast(Tree, record.to_tree())
    old = None if previous is None else cast(Tree, previous.to_tree())
    if watch_ancestors and (
        _cancellation_intent(record)
        or old is not None
        and (old.get("owner"), old["background"])
        != (row.get("owner"), row["background"])
    ):
        return True
    # A mark alone preserves the wait and its outcome. Do not start a second
    # storage read behind the published fence for that already-signalled run.
    if _fail_fast_wait(row):
        return bool(
            old is None
            or old["state"].get("policy") != "failFast"
            or old["state"]["on"] != row["state"]["on"]
        )
    return (
        "owner" in row
        and _failed_outcome(row["state"])
        and (
            old is None
            or old.get("owner") != row["owner"]
            or not _failed_outcome(old["state"])
        )
    )


def _ordinary(record: Tree) -> bool:
    from .generation_tasks import GENERATION_NAME, TOOL_NAME, provider_phase

    # A directly marked provider leaf uses the ordinary terminal-only cleanup
    # protocol. Its unmarked run keeps every built-in generation graph fence.
    return record["kind"] not in (GENERATION_NAME, TOOL_NAME) or (
        record["abortRequested"] and "owner" not in record and provider_phase(record)
    )


async def _run_ending(tx: AsyncTx, row: Tree) -> Any:
    """The product run a faulting generation controls, read before writes."""
    from .generation_tasks import GENERATION_NAME
    from .submissions import prepare_failure

    if row["kind"] != GENERATION_NAME:
        return None
    return await prepare_failure(tx, row["conversationId"], row["id"])


async def _ordinary_capture(tx: AsyncTx, rows: list[Tree]) -> _AsyncOwnedLive | None:
    # Restart abandonment also needs ownership when only reserved tasks remain.
    if any(
        _ordinary(row) or row.get("abandonOnRestart") or row.get("abortReason")
        for row in rows
    ):
        return await _capture_async(tx)
    return None


def _ordinary_wait(
    current: Tree, state: Tree | None, ownership: _AsyncOwnedLive
) -> bool:
    if type(state) is not dict or state.get("status") != "waiting":
        return False
    # Preserve exact typed-state validation before inspecting graph semantics.
    TaskRecord(_state(current, state))
    refusal = ownership.wait_refusal(
        current["id"], tuple(state["on"]), fail_fast=state["policy"] == "failFast"
    )
    if refusal is not None:
        raise UnsupportedTaskExecution(refusal)
    return True


def _validate_deadline(state: Tree) -> None:
    if state["status"] == "sleeping":
        until = state.get("until")
        if (
            not isinstance(until, (int, float))
            or isinstance(until, bool)
            or not math.isfinite(until)
            or until < 0
        ):
            raise ValueError("Sleep deadline must be a nonnegative finite time")


def _due_rows(rows: list[Tree], now: float) -> tuple[list[Tree], float | None]:
    ready = []
    deadlines = []
    for row in rows:
        state = row["state"]
        if (
            state["status"] == "sleeping"
            and not row["abortRequested"]
            and state["until"] > now
        ):
            deadlines.append(state["until"])
        else:
            ready.append(row)
    return ready, min(deadlines, default=None)


def _execution_ready(row: Tree, ownership: _AsyncOwnedLive | None) -> bool:
    state = row["state"]
    if state["status"] in ("pending", "sleeping"):
        return True
    if state["status"] != "waiting" or not _ordinary(row):
        return False
    assert ownership is not None
    return ownership.waiting_ready(row["id"])


def _model_tool(record: Tree) -> bool:
    from .generation_tasks import TOOL_NAME

    return bool(record["kind"] == TOOL_NAME)


def _owned(record: Tree, tasks: Iterable[Tree], conversations: Iterable[Tree]) -> bool:
    """Conservative DE15 boundary, before a handler or terminal transition."""
    id = record["id"]
    if "owner" in record:
        return True
    if any(t.get("owner") == id and t["state"]["status"] in LIVE for t in tasks):
        return True
    return any(
        c.get("owner", {}).get("taskId") == id
        or (c["id"] == record["conversationId"] and "owner" in c)
        for c in conversations
    )


def _tool_wait(
    current: Tree,
    state: Tree | None,
    tasks: list[Tree],
    conversations: list[Tree],
    staged: list[Tree],
    staged_conversations: list[Tree],
    entries: tuple[EntryRecord, ...],
) -> bool:
    """Only DE07's new real children may cross the conservative DE15 fence."""
    if type(state) is not dict or state.get("status") != "waiting":
        return False
    from .checkpoint_codec import decode_checkpoint
    from .generation_tasks import GENERATION_NAME, GENERATION_VERSION

    if (
        (current["kind"], current["version"]) != (GENERATION_NAME, GENERATION_VERSION)
        or _owned(current, tasks, conversations)
        or staged_conversations
        or state.get("policy") != "allSettled"
    ):
        raise UnsupportedTaskExecution("Task ownership joins require DE15")
    previous = decode_checkpoint(
        current["state"]["checkpoint"],
        name=GENERATION_NAME,
        version=GENERATION_VERSION,
        phase="settle",
        role="provider_outcome",
    ).to_tree()
    candidate = decode_checkpoint(
        state.get("checkpoint"),
        name=GENERATION_NAME,
        version=GENERATION_VERSION,
        phase="tools",
        role="provider_outcome",
    ).to_tree()
    previous["phase"] = "tools"
    if OwnedJson(previous) != OwnedJson(candidate):
        raise UnsupportedTaskExecution("Tool wait must retain its response receipt")
    new_tool_children(current, staged, state.get("on"), tasks)
    tool_inputs(current, staged, entries)
    return True


class TaskRuntime:
    """Invocation-scoped async commits and first-writer memos."""

    def __init__(self, scheduler: TaskScheduler, invocation: _Invocation) -> None:
        self._scheduler = scheduler
        self._invocation = invocation

    @property
    def task_id(self) -> int:
        return self._invocation.task_id

    @property
    def conversation_id(self) -> int:
        return self._invocation.conversation_id

    @property
    def signal(self) -> TaskSignal:
        return self._invocation.context.signal

    async def entries(
        self, query: object, limit: int, cursor: Cursor | None = None
    ) -> Page[EntryRecord]:
        """Raw conversation history, as Pi ``TaskRuntime.entries`` (see entry_reads)."""
        from .entry_reads import task_entry_query

        scan = task_entry_query(self.conversation_id, query, limit, cursor)
        return await self._scheduler._gated(
            self._invocation, lambda tx, _: tx.scan_entries(scan, limit, cursor)
        )

    async def abort_owned(self, task_id: int) -> None:
        """Abort a direct child and wait for its terminal receipt."""
        from .ordinary_abort import public_mark

        target = safe_integer(task_id)
        scheduler, invocation = self._scheduler, self._invocation

        async def change(tx: AsyncTx, _current: Tree) -> str:
            result, _ = await public_mark(scheduler, tx, target, owner=invocation)
            if result == "marked":
                # Once this admitted FIFO job starts, caller cancellation cannot
                # split durable marking from the wake. Reservation follows on
                # the same line and requires the published mark in storage.
                scheduler._loop.call_soon_threadsafe(
                    scheduler._start_owned_drain, invocation, target
                )
            return result

        status: str = await scheduler._gated(invocation, change)
        if status == "terminal":
            return

        # A detached caller must lose its wait when the invocation ends. The
        # scheduler retains ownership of any cleanup that has already started.
        terminal = asyncio.create_task(scheduler._wait_terminal(target, invocation))
        ended = asyncio.create_task(self.signal.wait())
        try:
            done, _ = await asyncio.wait(
                (terminal, ended), return_when=asyncio.FIRST_COMPLETED
            )
            if terminal in done:
                await terminal
            else:
                scheduler._check(invocation)
                raise InvocationEnded("Task invocation has ended")
        finally:
            terminal.cancel()
            ended.cancel()
            await asyncio.gather(terminal, ended, return_exceptions=True)

    def now(self) -> float:
        self._scheduler._check(self._invocation)
        return self._scheduler._now()

    def set_timer(self, callback: Callable[[], None], delay_ms: float) -> Disarm:
        """Arm and cancel on the phase loop. Host delivery may use any thread.

        Like Pi durable 1.5 ``setTimer``, any live invocation can arm one,
        including owned cleanup started by ``abort_owned``. Its timers stop
        when that invocation ends or close signals it.
        """
        scheduler, invocation = self._scheduler, self._invocation

        def admitted() -> bool:
            with scheduler._guard:
                if (
                    invocation.ended
                    or invocation.mark_published
                    or not scheduler._holds(invocation)
                    or scheduler._owner._line_sealed
                ):
                    return False
                record = scheduler._index.get(invocation.task_id)
            return (
                record is not None
                and cast(Tree, record.to_tree()["state"])["status"] == "running"
            )

        if not admitted():
            return lambda: None
        if asyncio.get_running_loop() is not scheduler._loop:
            raise RuntimeError("Invocation timers belong to the phase loop")

        def fire() -> None:
            invocation.timers.discard(cancel)
            if admitted():
                callback()

        disarm = scheduler._timers.arm(fire, delay_ms)

        def cancel() -> None:
            invocation.timers.discard(cancel)
            disarm()

        invocation.timers.add(cancel)
        return cancel

    async def sleep_until(
        self, until: float, checkpoint: object, context: TaskContext | None = None
    ) -> None:
        state = OwnedJson(
            {"status": "sleeping", "until": until, "checkpoint": checkpoint}
        )
        await self.commit(lambda _tx, _row: state.thaw(), context)

    def cut_off_too_often(self, record: Tree) -> bool:
        """Whether a built-in phase must end its task at the current restart limit.

        The owner's current policy is read only for a task that was cut off at
        all, when the phase starts (Pi durable 1.5 ``cutOffTooOften``).
        """
        return self.restart_ending(record) is not None

    def restart_ending(self, record: Tree) -> Literal["salvage", "end"] | None:
        """Sample the limit once for ending and partial/deferred cleanup."""
        if "restarts" not in record:
            return None
        with self._scheduler._guard:
            policy = self._scheduler._restart_policy
        if not policy.reached(record):
            return None
        return "salvage" if record["restarts"] == policy.limit else "end"

    def _reporting_preflight(self) -> None:
        """Refuse a blocking reporter on its own Session line or ended token."""
        self._scheduler._session._refuse_reentry("report_details")
        self._scheduler._check(self._invocation)

    async def commit(
        self,
        change: Callable[[TaskTx, Tree], object | Awaitable[object]],
        context: TaskContext | None = None,
        *,
        persistence: CommitPersistence | None = None,
    ) -> None:
        """Commit on the task's line; ``persistence`` may defer progress (DE26).

        An abort invocation's commits are always immediate.
        """
        if self._invocation.execution.mode == "abort":
            from .ordinary_abort import commit

            await commit(self, change)
            return
        await self._commit_run(change, persistence)

    async def _commit_run(
        self,
        change: Callable[[TaskTx, Tree], object | Awaitable[object]],
        persistence: CommitPersistence | None = None,
    ) -> None:
        async def apply(tx: AsyncTx, current: Tree) -> None:
            tasks, conversations = await _tasks(tx), await _conversations(tx)
            ownership = await _ordinary_capture(tx, tasks)
            from .tool_graph import capture_entries

            graph_entries = await capture_entries(tx, tasks)
            value = change(
                TaskTx(tx, self.conversation_id, self.task_id),
                cast(Tree, OwnedJson(current).thaw()),
            )
            while inspect.isawaitable(value):
                value = await value
            staged_tasks = [r.to_tree() for r in tx.staged_tasks()]
            staged_conversations = [r.to_tree() for r in tx.staged_conversations()]
            state = None if value is None else cast(Tree, OwnedJson(value).thaw())
            waiting = (
                False
                if _ordinary(current)
                else _tool_wait(
                    current,
                    state,
                    tasks,
                    conversations,
                    staged_tasks,
                    staged_conversations,
                    tx.staged_entries(),
                )
            )
            from .tool_graph import model_call, overlay, reconcile

            supported_leaf = await model_call(
                tx,
                current,
                overlay(tasks, tx),
                list((*conversations, *staged_conversations)),
                graph_entries,
            )
            if _ordinary(current):
                assert ownership is not None
                if ownership.refuses(current["id"]):
                    raise InvocationEnded("Foreground owner cancellation intent")
                waiting = _ordinary_wait(current, state, ownership)
            elif (
                not waiting
                and supported_leaf is None
                and _owned(
                    current,
                    (*tasks, *staged_tasks),
                    (*conversations, *staged_conversations),
                )
            ):
                raise UnsupportedTaskExecution("Task ownership joins require DE15")
            if value is None:
                return
            assert state is not None
            from .tool_values import blocked_transition

            blocked = blocked_transition(current, state)
            if (
                type(state) is not dict
                or state.get("status")
                not in (
                    "running",
                    "terminal",
                    "sleeping",
                )
                and not waiting
                and not blocked
            ):
                raise UnsupportedTaskExecution("Unsupported task state transition")
            _validate_deadline(state)
            if (
                _ordinary(current)
                and ownership is not None
                and state["status"] == "terminal"
                and ownership.has(current["id"])
            ):
                # Validate the original terminal intent before translating it;
                # holding must not erase malformed/extra state fields.
                TaskRecord(_state(current, state))
                state = {"status": "completing", "outcome": state["outcome"]}
            tx.set_task(
                _state(current, state, progress=not json_equal(current["state"], state))
            )
            if self._scheduler._tool_execution_enabled():
                await reconcile(
                    tx,
                    tasks,
                    graph_entries,
                    list((*conversations, *staged_conversations)),
                )

        ignored: object = await self._scheduler._gated(
            self._invocation,
            cast(Callable[[AsyncTx, Tree], Awaitable[object]], apply),
            persistence=persistence,
        )
        del ignored

    async def outcomes(
        self, ids: Iterable[int], context: TaskContext | None = None
    ) -> list[Tree]:
        """Read detached terminal receipts on one invocation-bound Session turn."""
        requested = tuple(ids)

        async def read(tx: AsyncTx, _current: Tree) -> list[Tree]:
            result = []
            for id in requested:
                record = await tx.task(id)
                state = (
                    None if record is None else cast(Tree, record.to_tree())["state"]
                )
                if state is None or state["status"] != "terminal":
                    raise ValueError(f"Task {id} is not terminal")
                result.append(state["outcome"])
            return result

        return await self._scheduler._gated(self._invocation, read)

    async def memo(
        self, name: str, candidate: object = OMITTED, context: TaskContext | None = None
    ) -> object:
        key = identity(name)
        owned = None if candidate is OMITTED else OwnedJson(candidate)

        def apply(tx: AsyncTx, current: Tree) -> object:
            memos = current.get("memos", {})
            for existing, value in memos.items():
                if identity(existing) == key:
                    return OwnedJson(value).thaw()
            if owned is None:
                return OMITTED
            value = owned.thaw()
            tx.set_task({**current, "memos": {**memos, name: value}})
            return owned.thaw()

        return await self._scheduler._gated(self._invocation, apply)


class TaskTx:
    """Scoped entry/document mutation; no raw task replacement or foreign IDs."""

    def __init__(self, tx: AsyncTx, conversation_id: int, task_id: int) -> None:
        self._tx = tx
        self._conversation_id = conversation_id
        self._task_id = task_id

    def append_entry(self, draft: object) -> Any:
        return self._tx.append_entry(self._conversation_id, draft)

    async def _append_run_answer(
        self, draft: Tree, modes: tuple[str, str], *, boundary: bool = True
    ) -> EntryRecord:
        from .submissions import append_answer

        return await append_answer(
            self._tx,
            self._conversation_id,
            self._task_id,
            draft,
            modes,
            boundary=boundary,
        )

    async def entry(self, id: int) -> EntryRecord | None:
        record = await self._tx.entry(id)
        if (
            record is not None
            and record.to_tree()["conversationId"] != self._conversation_id
        ):
            raise UnsupportedTaskExecution("Entry is outside the task conversation")
        return record

    async def entries(self) -> tuple[EntryRecord, ...]:
        result: list[EntryRecord] = []
        cursor = None
        while True:
            page = await self._tx.scan_entries(
                EntryQuery({"conversationId": self._conversation_id}), 128, cursor
            )
            result.extend(page.items)
            cursor = page.next
            if cursor is None:
                return tuple(result)

    async def model_tool_call(self) -> Any:
        from .tool_graph import model_call, overlay

        found = await self._tx.task(self._task_id)
        if found is None:
            raise UnsupportedTaskExecution("Model tool no longer exists")
        value = await model_call(
            self._tx,
            found.to_tree(),
            overlay(await _tasks(self._tx), self._tx),
            await _conversations(self._tx),
        )
        if value is None:
            raise UnsupportedTaskExecution("Model tool authority is incompatible")
        return value

    async def tool_round(self) -> Any:
        from .tool_graph import overlay, result, round_context

        found = await self._tx.task(self._task_id)
        if found is None:
            raise UnsupportedTaskExecution("Tool round no longer exists")
        parent = found.to_tree()
        value, assistant, snapshot = await round_context(self._tx, parent)
        rows = overlay(await _tasks(self._tx), self._tx)
        outputs = []
        for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
            outputs.append(
                await result(self._tx, parent, value["assistant"], call, slot, rows)
            )
        return value, assistant, snapshot, tuple(outputs)

    def create_task(self, task: Task[Any, Any, Any], input: object) -> Any:
        """Own before suspension; callers cannot select another owner or scope."""
        return self._tx.create_task(
            task,
            input,
            ownership={"kind": "task", "taskId": self._task_id},
            conversation_id=self._conversation_id,
        )

    def doc(self, raw: Token, *, key: object = OMITTED, seed: object = OMITTED) -> Any:
        conversation_id, task_id = self._document_ids(raw)
        return self._tx.doc(
            raw, conversation_id=conversation_id, task_id=task_id, key=key, seed=seed
        )

    def retire_doc(self, raw: Token, *, key: object = OMITTED) -> Any:
        conversation_id, task_id = self._document_ids(raw)
        return self._tx.retire_doc(
            raw, conversation_id=conversation_id, task_id=task_id, key=key
        )

    def _document_ids(self, raw: Token) -> tuple[int | None, int | None]:
        if type(raw) not in (Doc, DocFamily):
            raise TypeError("Expected a document token")
        if type(raw.scope) is not str:
            raise TypeError("Document scope must be an exact string")
        return (
            self._conversation_id if raw.scope == "conversation" else None,
            self._task_id if raw.scope == "task" else None,
        )


class TaskScheduler:
    """One private execution owner; open recovers, explicit resume dispatches."""

    def __init__(
        self,
        session: Session,
        definitions: Iterable[Task[Any, Any, Any]],
        *,
        restart_limit: object = 5,
        now: Callable[[], float] | None = None,
        set_timer: SetTimer | None = None,
        on_wake: Callable[[Wake], None] | None = None,
        agent: AgentSource | None = None,
    ) -> None:
        from .generation_agent import AgentSource

        if agent is not None and type(agent) is not AgentSource:
            raise TypeError("The scheduler's agent is an AgentSource")
        generation = DefinitionGeneration(
            DefinitionBinding.own(raw) for raw in definitions
        )
        if agent is not None and any(
            key not in RESERVED for key in generation.bindings
        ):
            raise ValueError(
                "With an agent source, extension task definitions come from "
                "its registry"
            )
        # DE23: with an agent source the registry's extension tasks are the
        # generic definitions, synced from its current snapshot on the line.
        self._agent = agent
        self._synced: RegistrySnapshot[Any] | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._restart_policy = RestartPolicy(restart_limit)
        self._session = session
        self._owner = session._owner
        self._guard = self._owner._cond
        self._definition_generation = generation
        self._migration_failures: dict[int, DefinitionBinding] = {}
        # Document-dependent round checks are learned on the Session line.
        # Any publication may change a receipt or a predecessor's authority.
        self._refused_rounds: set[int] = set()
        self._index: dict[int, TaskRecord] = {}
        self._conversation_scopes: dict[int, _Conversation] = {}
        self._invocation: _Invocation | None = None
        self._owned_drains: dict[
            _Invocation, asyncio.Task[None]
        ] = {}  # phase host only
        self._owned_invocations: dict[int, _Invocation] = {}
        self._stopped: set[int] = set()
        self._abandoned_at_open: frozenset[int] = frozenset()
        self._enabled = False
        self._draining = False
        self._opened = False
        self._opening = False
        self._host_done = False
        self._startup_failed = False
        self._loop = asyncio.new_event_loop()
        self._now = now if now is not None else lambda: time.time_ns() // 1_000_000
        self._timers = ForegroundTimers(self._loop, set_timer, session._listener_error)
        self._on_wake = on_wake
        self._resume_requested = False
        self._last_wake: Wake | None = None  # phase-loop owned
        self._delivering_wake = False  # phase-loop owned
        self._wake_changed = asyncio.Event()
        self._sleep_timer: tuple[float, Disarm] | None = None  # phase-loop owned
        self._wake = asyncio.Event()
        # Only the host operates this event. Activity itself uses the same
        # lifecycle guard as reservation/enable/close; event completion is
        # deliberately outside that guard.
        self._quiescent = asyncio.Event()
        self._quiescent.set()
        self._ready = threading.Event()
        self._service_task: asyncio.Task[None] | None = None
        self._thread = threading.Thread(
            target=self._host, name="pipy-durable-phases", daemon=True
        )
        # Bind all trusted hooks atomically before any close or observation.
        with self._guard:
            refused = self._owner._line_sealed or self._owner._join_close is not None
            if not refused:
                self._owner._join_close = self._join
                self._owner._join_done = False
                session._close_change = self._rewrite_stopped
                session._phase_loop = self._loop
                session._internal_listeners.add(self._observe)
        if refused:
            self._loop.close()
            raise RuntimeError("Session already has an invocation owner or is closing")
        try:
            self._thread.start()
        except BaseException as error:
            if not self._thread.is_alive():
                self._loop.close()
                with self._guard:
                    self._startup_failed = True
                    self._host_done = True
                self._ready.set()
            session.fail(error)
            raise
        self._ready.wait()
        if agent is not None:
            self._unsubscribe = agent.registry.subscribe(self._registry_changed)

    def _registry_changed(self) -> None:
        """A registry publication may unblock work or hand a task over (Pi
        ``#notifyBlocked`` and ``#kick``). Runs in the installer's thread,
        so it only posts the sync and the wake to the phase loop."""
        with self._guard:
            closed = self._owner._line_sealed or self._host_done
        if not closed:
            try:
                self._post(self._registry_published)
            except RuntimeError:
                return  # The phase loop closed meanwhile.

    def _registry_published(self) -> None:
        # Syncing now also releases a displaced snapshot while paused.
        try:
            self._sync_registry()
        except BaseException as error:  # noqa: BLE001 - the sync runs no extension code
            self._session.fail(error)
            return
        self._kick()

    def _sync_registry(self) -> None:
        """Bring the generic definitions in line with the agent source's
        current registry snapshot (DE23). Never call under the guard.

        Built-in definitions stay the constructor's. An extension task keeps
        the binding it had (by Task object identity, also through a
        remembered failed migration), so a reinstalled definition is the same
        definition and a new Task object is a changed one. A displaced
        binding stays referenced only by the invocations that still run it.
        A task whose declaration cannot be captured (changed by reflection
        after install) is left out, so its tasks block, and reported.
        """
        source = self._agent
        if source is None:
            return
        while True:
            # Read with the synced snapshot, so an older read can never
            # replace a newer sync.
            with self._guard:
                synced = self._synced
                snapshot = source.registry.snapshot()
                previous = self._definition_generation
                failures = tuple(self._migration_failures.values())
            if synced is snapshot:
                return
            candidate, refused = _registry_generation(snapshot, previous, failures)
            with self._guard:
                current = self._synced is synced
                if current:
                    self._synced = snapshot
                    self._definition_generation = candidate
                    self._refused_rounds.clear()
            # Displaced references are released outside the condition.
            del previous, failures
            if current:
                for error, name in refused:
                    # The traceback would keep the displaced definitions.
                    self._report(error.with_traceback(None), name)
                return

    def _report(self, error: BaseException, extension: str | None) -> None:
        source = self._agent
        assert source is not None
        try:
            source.report(error, extension)
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 - a failing report sink never fails the task
            return

    def _host(self) -> None:
        asyncio.set_event_loop(self._loop)
        service = self._service()
        try:
            self._service_task = self._loop.create_task(service)
        except BaseException as error:  # noqa: BLE001 - startup has no phase to abandon
            service.close()
            self._loop.close()
            with self._guard:
                self._startup_failed = True
                self._host_done = True
            self._ready.set()
            self._session.fail(error)
            return
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            self._loop.run_until_complete(self._loop.shutdown_default_executor())
            self._loop.close()
            with self._guard:
                self._host_done = True
                failures, self._migration_failures = self._migration_failures, {}
            del failures

    def _kick(self) -> None:
        self._wake_drains()
        if self._on_wake is not None:
            self._wake_changed.set()

    def _notify(self) -> None:
        self._post(self._kick)

    def _post(self, callback: Callable[[], None]) -> None:
        try:
            self._loop.call_soon_threadsafe(callback)
        except RuntimeError:
            with self._guard:
                closing = self._owner._line_sealed
            if not closing:
                raise

    def _wake_drains(self) -> None:
        self._wake.set()
        for owner in self._owned_drains:
            owner.owned_wake.set()

    async def aopen(self) -> None:
        """Recover atomically; cancelling this waiter does not cancel recovery."""
        with self._guard:
            if self._opening or self._opened:
                raise RuntimeError("Scheduler open may only be called once")
            if self._owner._line_sealed:
                raise SessionClosedError()
            self._opening = True
        recovery = self._recover()
        try:
            future = asyncio.run_coroutine_threadsafe(recovery, self._loop)
        except BaseException:
            recovery.close()
            raise
        await asyncio.shield(asyncio.wrap_future(future))

    def open(self) -> None:
        _off_loop("open", "aopen")
        asyncio.run(self.aopen())

    async def _recover(self) -> None:
        async def change(tx: AsyncTx) -> None:
            rows = await _tasks(tx)
            conversations = await _conversations(tx)
            ownership = await _ordinary_capture(tx, rows)
            from .tool_graph import capture_entries

            graph_entries = (
                await capture_entries(tx, rows)
                if self._tool_execution_enabled()
                else {}
            )
            # Commit observation installs replacements. Seed every unchanged row
            # on the line before publication; every value is already owned.
            captured = {r["id"]: TaskRecord(r) for r in rows}
            scopes = {
                r["id"]: _conversation(ConversationRecord(r)) for r in conversations
            }
            with self._guard:
                old, self._index = self._index, captured
                self._conversation_scopes = scopes
                self._abandoned_at_open = frozenset(
                    row["id"]
                    for row in rows
                    if row.get("abandonOnRestart")
                    and row["state"]["status"] != "terminal"
                )
            del old
            for row in rows:
                if row["state"]["status"] == "running":
                    pending = _state(
                        row,
                        {"status": "pending", "checkpoint": row["state"]["checkpoint"]},
                    )
                    pending["restarts"] = row.get("restarts", 0) + 1
                    tx.set_task(pending)
            if self._tool_execution_enabled():
                from .tool_graph import reconcile

                await reconcile(tx, rows, graph_entries, conversations)
            self._finalize_owned(tx, rows, ownership, opening=True)

        try:
            ignored: object = await self._session.acommit(
                cast(Callable[[AsyncTx], Awaitable[object]], change)
            )
            del ignored
        except BaseException as error:
            if type(error) is not SessionClosedError:
                self._session.fail(error)
            raise
        with self._guard:
            self._opened = True
        self._wake_changed.set()

    def resume(self) -> None:
        """Enable sequential scheduling. Idempotent; no caller owns its lifetime."""
        with self._guard:
            if not self._opened:
                raise RuntimeError("Open the scheduler before resume")
            if self._owner._line_sealed:
                return
            self._enabled = True
            # A resume inside on_wake has not consumed the alarm being offered.
            if (
                threading.current_thread() is not self._thread
                or not self._delivering_wake
            ):
                self._resume_requested = True
        self._notify()

    async def await_task(self, task_id: int) -> TaskRecord:
        """Resume scheduling and wait for this task's committed terminal receipt."""
        target = safe_integer(task_id)
        self.resume()
        return await self._wait_terminal(target)

    async def _wait_terminal(
        self, target: int, owner: _Invocation | None = None
    ) -> TaskRecord:
        def terminal() -> TaskRecord | None:
            if owner is not None:
                self._check(owner)
            with self._guard:
                record = self._index.get(target)
            if record is None:
                raise ValueError(f"Task {target} does not exist")
            row = cast(Tree, record.to_tree())
            if owner is not None and row.get("owner") != owner.task_id:
                raise ValueError(f"Task {target} is not owned by task {owner.task_id}")
            return record if row["state"]["status"] == "terminal" else None

        return await self._session._wait_for_commit(terminal)

    async def await_idle(self, conversation_id: int | None = None) -> None:
        """Resume and wait for ordinary foreground work in the requested scope."""
        scope = None if conversation_id is None else safe_integer(conversation_id)
        self.resume()
        await self._wait_idle(scope)

    async def _wait_idle(
        self, scope: int | None, *, wake_if_busy: bool = False
    ) -> None:
        def idle() -> bool | None:
            nonlocal wake_if_busy
            with self._guard:
                records = tuple(self._index.values())
                conversations = self._conversation_scopes.copy()
            if ordinary_idle(records, conversations, scope):
                return True
            if wake_if_busy:
                wake_if_busy = False
                self.resume()
            return None

        await self._session._wait_for_commit(idle)

    async def aabort_conversation(
        self, conversation_id: int, *, background: bool = False
    ) -> None:
        """Mark the admitted conversation scope, then wait for its work to drain."""
        from .ordinary_abort import mark_conversation

        self._session._refuse_reentry("aabort_conversation")
        if asyncio.get_running_loop() is self._loop:
            raise RuntimeError("Cannot abort a conversation from its phase host")
        scope = safe_integer(conversation_id)
        if type(background) is not bool:
            raise TypeError("background must be a bool")
        # Host the transaction on the long-lived loop. A caller can cancel a
        # queued mark or its own wait, even if its event loop immediately exits.
        with self._guard:
            if self._owner._failure is not None:
                raise SessionFailed(self._owner._failure) from self._owner._failure
            if self._owner._line_sealed:
                raise SessionClosedError()
            if not self._opened:
                raise RuntimeError("Open the scheduler before marking an abort")
            marking = asyncio.run_coroutine_threadsafe(
                mark_conversation(self, scope, background), self._loop
            )
        reached = await asyncio.wrap_future(marking)
        if background:
            for id in reached:
                await self.await_task(id)
        # Even an empty mark can be followed by new foreground admission.
        await self._wait_idle(scope, wake_if_busy=True)

    async def apause(self) -> None:
        """Disable dispatch and await real reservation/invocation retirement.

        Already-admitted work drains normally. Cancelling this waiter does not
        re-enable dispatch or cancel the host's barrier. Callers serialize any
        competing resume; a competing enable refuses this pause acknowledgement.
        """
        self._session._refuse_reentry("apause")
        if asyncio.get_running_loop() is self._loop:
            raise RuntimeError("Cannot pause the scheduler from its phase host")
        with self._guard:
            self._enabled = False
            closed = self._owner._line_sealed or self._host_done
        if closed:
            raise SessionClosedError()

        async def settled() -> None:
            while True:
                with self._guard:
                    closed = self._owner._line_sealed or self._host_done
                    enabled = self._enabled
                    busy = self._draining or self._invocation is not None
                if closed:
                    raise SessionClosedError()
                if enabled:
                    raise RuntimeError("Scheduler resumed during pause")
                self._arm_sleep(None)
                if not busy:
                    return
                await self._quiescent.wait()

        barrier = settled()
        try:
            future = asyncio.run_coroutine_threadsafe(barrier, self._loop)
        except BaseException:
            barrier.close()
            raise
        waiting = asyncio.wrap_future(future)
        waiting.add_done_callback(_observed)
        await asyncio.shield(waiting)

    async def aabort_leaf(self, task_id: int) -> Literal["marked", "terminal"]:
        """Mark an ordinary owner or eligible leaf and join the affected run."""
        return await self._abort_request(task_id, public=False)

    async def aabort_task(self, task_id: int) -> Literal["marked", "terminal"]:
        """Mark an explicit task and join the affected run through physical exit."""
        return await self._abort_request(task_id, public=True)

    async def _abort_request(
        self, task_id: int, *, public: bool
    ) -> Literal["marked", "terminal"]:
        from .generation_tasks import request_leaf_abort
        from .ordinary_abort import ready, request

        self._session._refuse_reentry("aabort_task" if public else "aabort_leaf")
        if asyncio.get_running_loop() is self._loop:
            raise RuntimeError("Cannot abort a leaf from its phase host")
        id = safe_integer(task_id)
        work = (
            request(self, id, public=True) if public else request_leaf_abort(self, id)
        )
        future = None
        submitted = False
        try:
            # Close seals under this same condition. Enqueue only schedules;
            # dispose an unsubmitted coroutine outside the condition.
            with self._guard:
                failure, closed, opened = ready(self)
                if failure is None and not closed and opened:
                    future = asyncio.run_coroutine_threadsafe(work, self._loop)
                    submitted = True
            if failure is not None:
                raise SessionFailed(failure) from failure
            if closed:
                raise SessionClosedError()
            if not opened:
                raise RuntimeError("Open the scheduler before marking an abort")
        finally:
            if not submitted:
                work.close()
        assert future is not None
        waiting = asyncio.wrap_future(future)
        waiting.add_done_callback(_observed)
        try:
            return await asyncio.shield(waiting)
        except asyncio.CancelledError:
            # A failed run may itself escape with CancelledError. Authoritative
            # native failure wins over the caller-cancellation interpretation.
            with self._guard:
                failure = self._owner._failure
            if failure is not None:
                raise SessionFailed(failure) from failure
            raise

    def _publish_restart_policy(self, policy: RestartPolicy) -> bool:
        def publish() -> bool:
            with self._guard:
                failure = self._owner._failure
                closed = self._owner._line_sealed or self._host_done
                # _opening is a sticky admission marker, including after success.
                opened = self._opened
                previous = self._restart_policy
                changed = (
                    failure is None
                    and not closed
                    and opened
                    and previous.limit != policy.limit
                )
                if changed:
                    self._restart_policy = policy
            # Neither exception construction nor displaced references belong
            # under the shared metadata condition.
            del previous
            if failure is not None:
                raise SessionFailed(failure) from failure
            if closed:
                raise SessionClosedError()
            if not opened:
                raise RuntimeError("Open the scheduler before setting restart limit")
            if changed and self._on_wake is not None:
                self._post(self._wake_changed.set)
            return changed

        # Host metadata publication is serialized with reads and transactions,
        # but is neither a read-only public job nor a durable commit.
        return self._session._on_line_sync("set_restart_limit", publish)

    def set_restart_limit(self, value: object) -> bool:
        """Publish host policy only; explicit resume requests another pass."""
        self._session._refuse_reentry("set_restart_limit")
        _off_loop("set_restart_limit", "aset_restart_limit")
        return self._publish_restart_policy(RestartPolicy(value))

    async def aset_restart_limit(self, value: object) -> bool:
        """Publish without waking work; cancellation joins the actual line job."""
        from .generation_transport import owned_call

        self._session._refuse_reentry("aset_restart_limit")
        policy = RestartPolicy(value)
        return await owned_call(lambda: self._publish_restart_policy(policy))

    def _refuse_registry_publication(self) -> None:
        if self._agent is not None:
            raise RuntimeError(
                "Task definitions of this scheduler come from its registry"
            )

    def install_definition(self, task: Task[Any, Any, Any]) -> bool:
        from .definition_publication import publish

        self._session._refuse_reentry("install_definition")
        self._refuse_registry_publication()
        _off_loop("install_definition", "ainstall_definition")
        binding = DefinitionBinding.own(task)
        key = publication_name(binding.captured.name)
        return publish(self, key, binding)

    async def ainstall_definition(self, task: Task[Any, Any, Any]) -> bool:
        from .definition_publication import publish
        from .generation_transport import owned_call

        self._session._refuse_reentry("ainstall_definition")
        self._refuse_registry_publication()
        binding = DefinitionBinding.own(task)
        key = publication_name(binding.captured.name)
        return await owned_call(lambda: publish(self, key, binding))

    def remove_definition(self, name: str) -> bool:
        from .definition_publication import publish

        self._session._refuse_reentry("remove_definition")
        self._refuse_registry_publication()
        _off_loop("remove_definition", "aremove_definition")
        return publish(self, publication_name(name), None)

    async def aremove_definition(self, name: str) -> bool:
        from .definition_publication import publish
        from .generation_transport import owned_call

        self._session._refuse_reentry("aremove_definition")
        self._refuse_registry_publication()
        key = publication_name(name)
        return await owned_call(lambda: publish(self, key, None))

    def orphan_missing_definition(self, task_id: int) -> OrphanResult:
        """Settle only an unmarked, missing-definition generic strict root leaf."""
        from .orphan_control import orphan

        self._session._refuse_reentry("orphan_missing_definition")
        _off_loop("orphan_missing_definition", "aorphan_missing_definition")
        return orphan(self, safe_integer(task_id), "missing_task")

    async def aorphan_missing_definition(self, task_id: int) -> OrphanResult:
        """Join the real settlement worker even if this API waiter is cancelled."""
        from .generation_transport import owned_call
        from .orphan_control import orphan

        self._session._refuse_reentry("aorphan_missing_definition")
        owned_id = safe_integer(task_id)
        return await owned_call(lambda: orphan(self, owned_id, "missing_task"))

    def orphan_task_too_old(self, task_id: int) -> OrphanResult:
        """Settle a generic strict root leaf only when captured code is older."""
        from .orphan_control import orphan

        self._session._refuse_reentry("orphan_task_too_old")
        _off_loop("orphan_task_too_old", "aorphan_task_too_old")
        return orphan(self, safe_integer(task_id), "task_too_old")

    async def aorphan_task_too_old(self, task_id: int) -> OrphanResult:
        """Join the real older-code settlement worker through cancellation."""
        from .generation_transport import owned_call
        from .orphan_control import orphan

        self._session._refuse_reentry("aorphan_task_too_old")
        owned_id = safe_integer(task_id)
        return await owned_call(lambda: orphan(self, owned_id, "task_too_old"))

    def orphan_failed_migration(self, task_id: int) -> OrphanResult:
        """Settle a strict root leaf with this owner's current migration failure."""
        from .orphan_control import orphan

        self._session._refuse_reentry("orphan_failed_migration")
        _off_loop("orphan_failed_migration", "aorphan_failed_migration")
        return orphan(self, safe_integer(task_id), "migration_failed")

    async def aorphan_failed_migration(self, task_id: int) -> OrphanResult:
        """Join the real observed-failure settlement worker through cancellation."""
        from .generation_transport import owned_call
        from .orphan_control import orphan

        self._session._refuse_reentry("aorphan_failed_migration")
        owned_id = safe_integer(task_id)
        return await owned_call(lambda: orphan(self, owned_id, "migration_failed"))

    def orphan_missing_migration(self, task_id: int) -> OrphanResult:
        """Settle a strict root leaf with newer code but no migration handler."""
        from .orphan_control import orphan

        self._session._refuse_reentry("orphan_missing_migration")
        _off_loop("orphan_missing_migration", "aorphan_missing_migration")
        return orphan(self, safe_integer(task_id), "missing_migration")

    async def aorphan_missing_migration(self, task_id: int) -> OrphanResult:
        """Join the real absent-migration settlement worker through cancellation."""
        from .generation_transport import owned_call
        from .orphan_control import orphan

        self._session._refuse_reentry("aorphan_missing_migration")
        owned_id = safe_integer(task_id)
        return await owned_call(lambda: orphan(self, owned_id, "missing_migration"))

    def inspect(self) -> tuple[TaskRecord, ...]:
        """One immutable committed revision; record trees detach on access."""
        with self._guard:
            return tuple(self._index[id] for id in sorted(self._index))

    def inspect_task(self, task_id: int) -> TaskInspection | None:
        """Read committed metadata with this owner's observed migration failures."""
        from .inspection import _inspect_owned_task

        return _inspect_owned_task(self, task_id)

    async def ainspect_task(self, task_id: int) -> TaskInspection | None:
        from .inspection import _Read

        self._session._refuse_reentry("ainspect_task")
        read = _Read(lambda: self.inspect_task(task_id))
        return cast("TaskInspection | None", await asyncio.shield(read.work))

    def resolution_target(self, task_id: int) -> ResolutionTarget:
        """Capture private expected state without recovering or dispatching work."""
        from .resolution import resolution_target

        return resolution_target(self, task_id)

    async def aresolution_target(self, task_id: int) -> ResolutionTarget:
        from .resolution import aresolution_target

        return await aresolution_target(self, task_id)

    def resolve(
        self,
        target: ResolutionTarget,
        *,
        nonce: str,
        new_request: AgentProviderRequestSnapshot | None = None,
    ) -> ResolutionResult:
        """Authorize one NEW native attempt, deduplicated by a durable nonce."""
        from .resolution import resolve

        return resolve(self, target, nonce=nonce, new_request=new_request)

    async def aresolve(
        self,
        target: ResolutionTarget,
        *,
        nonce: str,
        new_request: AgentProviderRequestSnapshot | None = None,
    ) -> ResolutionResult:
        from .resolution import aresolve

        return await aresolve(self, target, nonce=nonce, new_request=new_request)

    def _observe(self, publication: CommitPublication) -> Callable[[], None]:
        updates = []
        scopes = {}
        retired = []
        terminal = set()
        marks = set()
        for change in publication.changes:
            if type(change) is StorageWrite:
                tree = change.to_tree()
                if tree["type"] == "task":
                    value = cast(Tree, tree["value"])
                    updates.append(TaskRecord(value))
                    if value["state"]["status"] == "terminal":
                        terminal.add(value["id"])
                    elif value["abortRequested"]:
                        marks.add(value["id"])
                elif tree["type"] == "conversation":
                    conversation = ConversationRecord(tree["value"])
                    scopes[conversation.id] = _conversation(conversation)
        with self._guard:
            self._refused_rounds.clear()
            self._conversation_scopes.update(scopes)
            invocation = self._invocation
            signal = (
                invocation
                if invocation is not None
                and invocation.execution.mode == "run"
                and invocation.task_id in marks
                and not invocation.mark_published
                else None
            )
            if signal is not None:
                # Fence the captured run on the publishing line. Its cooperative
                # wake and physical retirement still belong to the phase host.
                signal.mark_published = True
            old = [self._index.get(r.id) for r in updates]
            for row in updates:
                self._index[row.id] = row
                if row.id in terminal:
                    retired.append(self._migration_failures.pop(row.id, None))
            watch_ancestors = (
                invocation is not None
                and invocation.execution.mode == "run"
                and not invocation.mark_published
            )
        # A failure or a new wait can publish while any phase holds the slot.
        # Reconcile marks independently of that phase's physical retirement.
        derive = (
            invocation
            if invocation is not None
            and any(
                _cancellation_changed(record, previous, watch_ancestors=watch_ancestors)
                for record, previous in zip(updates, old, strict=True)
            )
            else None
        )
        del old
        del retired
        return lambda: self._wake_after_publication(signal, derive)

    def _wake_after_publication(
        self, signal: _Invocation | None, derive: _Invocation | None
    ) -> None:
        try:
            if signal is not None:
                self._loop.call_soon_threadsafe(self._signal_mark, signal)
            if derive is not None:
                self._loop.call_soon_threadsafe(derive.cancellation_changed.set)
        except RuntimeError:
            with self._guard:
                closing = self._owner._line_sealed
            if not closing:
                raise
        self._notify()

    def _signal_mark(self, invocation: _Invocation) -> None:
        with self._guard:
            current = (
                self._invocation is invocation and invocation.execution.mode == "run"
            )
        if current:
            self._stop_timers(invocation)
            invocation.context.signal._signal()

    def wake(self) -> Wake:
        """Whether the host has work now and its earliest future sleep deadline."""
        self._sync_registry()
        with self._guard:
            records = self._index.copy()
            scopes = self._conversation_scopes.copy()
            generation = self._definition_generation
            failed = self._migration_failures.copy()
            active = self._invocation is not None or bool(self._owned_invocations)
            abandoned = bool(self._abandoned_at_open)
            refused = self._refused_rounds.copy()
            policy = self._restart_policy
        return project(
            records,
            scopes,
            generation,
            failed,
            refused,
            policy,
            now=self._now(),
            active=active,
            abandoned_at_open=abandoned,
            migrates_marks=self._agent is not None,
        )

    async def _report_wakes(self, on_wake: Callable[[Wake], None]) -> None:
        try:
            while True:
                await self._wake_changed.wait()
                self._wake_changed.clear()
                with self._guard:
                    if self._owner._line_sealed:
                        return
                    opened = self._opened
                if not opened:
                    continue
                # A kick can race another publication. Take the sample behind
                # its adoption and followers, then call the host off the line.
                wake = await self._session.aread_on_line(self.wake)
                with self._guard:
                    if self._owner._line_sealed:
                        return
                if wake != self._last_wake:
                    self._delivering_wake = True
                    try:
                        on_wake(wake.copy())
                        self._last_wake = wake
                    except Exception as error:  # noqa: BLE001 - retry next kick
                        self._session._listener_error(error)
                    finally:
                        self._delivering_wake = False
        except SessionClosedError:
            return
        except Exception as error:  # noqa: BLE001 - same host failure as the service
            self._session.fail(error)

    def _arm_sleep(self, at: float | None) -> None:
        if self._on_wake is not None:
            return
        with self._guard:
            if self._owner._line_sealed or not self._enabled:
                at = None
        if self._sleep_timer is not None:
            previous, disarm = self._sleep_timer
            if previous == at:
                return
            self._sleep_timer = None
            disarm()
        if at is not None:

            def fire() -> None:
                self._sleep_timer = None
                self._wake.set()

            self._sleep_timer = at, self._timers.arm(fire, at - self._now())

    async def _service(self) -> None:
        observer = (
            asyncio.create_task(self._report_wakes(self._on_wake))
            if self._on_wake is not None
            else None
        )
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                with self._guard:
                    closing = self._owner._line_sealed
                    enabled = self._enabled and self._opened
                    resumed = self._resume_requested
                    self._resume_requested = False
                    if enabled and not closing:
                        self._draining = True
                if closing:
                    return
                if enabled:
                    offered = self._last_wake
                    self._quiescent.clear()
                    try:
                        await self._drain()
                        # A host resume may have consumed this one-shot alarm.
                        # Keep a newer offer delivered during the pass intact.
                        if (
                            resumed
                            and offered is self._last_wake
                            and offered is not None
                            and "at" in offered
                        ):
                            self._last_wake = None
                    finally:
                        with self._guard:
                            self._draining = False
                        self._quiescent.set()
                        self._wake_changed.set()
                    # A scoped cleanup can consume the close wake while the
                    # main drain joins it. Observe the seal before sleeping.
                    with self._guard:
                        if self._owner._line_sealed:
                            return
        except BaseException as error:  # noqa: BLE001 - host failure seals its owner
            self._session.fail(error)
        finally:
            if observer is not None:
                self._wake_changed.set()
                await observer

    async def _drain(self) -> None:
        while True:
            invocation = await self._reserve()
            if invocation is None:
                if not self._owned_drains:
                    return
                await self._wake.wait()
                self._wake.clear()
            else:
                await self._execute(invocation)

    async def _execute(self, invocation: _Invocation) -> None:
        failure = None
        try:
            await self._run(invocation)
            from .ordinary_abort import handoff

            await handoff(self, invocation)
        except BaseException as error:  # noqa: BLE001 - retain physical run failure
            failure = error
            self._session.fail(error)
            raise
        finally:
            with self._guard:
                authoritative = self._owner._failure
            self._retire(
                invocation, authoritative if authoritative is not None else failure
            )

            # Public mark waiters join this run's physical retirement. The
            # service still owns any child cleanup through its own retirement.
            if invocation in self._owned_drains:
                invocation.owned_wake.set()

    def _start_owned_drain(self, owner: _Invocation, target: int) -> None:
        # Only the phase host creates drivers. Reservation checks the request
        # snapshot and current direct ownership again on the FIFO.
        with self._guard:
            if (
                owner.ended
                or owner.mark_published
                or not self._holds(owner)
                or self._owner._line_sealed
            ):
                return
            owner.owned_requests.add(target)
        if owner not in self._owned_drains:
            work = self._drive_owned(owner)
            try:
                driver = asyncio.create_task(work)
            except BaseException as error:  # noqa: BLE001 - an admitted mark has lost its driver
                work.close()
                self._session.fail(error)
                return
            if not driver.done():  # An eager factory may already have observed close.
                self._owned_drains[owner] = driver
        owner.owned_wake.set()

    async def _drive_owned(self, owner: _Invocation) -> None:
        try:
            while True:
                owner.owned_wake.clear()
                with self._guard:
                    if owner.ended or owner.mark_published or self._owner._line_sealed:
                        return
                child = await self._reserve(owner)
                if child is None:
                    with self._guard:
                        pending = bool(owner.owned_requests)
                    if not pending:
                        return
                    await owner.owned_wake.wait()
                else:
                    await self._execute(child)
        except SessionClosedError:
            return
        except BaseException as error:  # noqa: BLE001 - identical failure boundary to the main drain
            self._session.fail(error)
        finally:
            self._owned_drains.pop(owner, None)
            self._wake.set()

    def _owned_candidates(
        self,
        tx: AsyncTx,
        owner: _Invocation,
        rows: list[Tree],
        ownership: _AsyncOwnedLive | None,
        below: list[int],
    ) -> list[Tree]:
        """``below`` receives the conversations whose queued inputs the
        cascade withdraws, read before drained owners are finalized."""
        if ownership is None:
            return []
        with self._guard:
            requested = owner.owned_requests.copy()
        roots = [
            row["id"]
            for row in rows
            if row["id"] in requested
            and row.get("owner") == owner.task_id
            and row["abortRequested"]
            and row["state"]["status"] != "terminal"
        ]
        with self._guard:
            owner.owned_requests.difference_update(requested.difference(roots))
        from .ordinary_abort import reconcile

        scope = {*roots, *ownership.cascade_targets(roots)}
        scoped = [row for row in rows if row["id"] in scope]
        reconcile(tx, scoped, ownership)
        below.extend(ownership.conversations_below_cancelled())
        return [
            row
            for row in self._finalize_owned(tx, scoped, ownership)
            if row["abortRequested"]
        ]

    def _can_dispatch(self, owner: _Invocation | None) -> bool:
        """Under the guard, pause retains work needed by an admitted owner."""
        if self._owner._line_sealed:
            return False
        if owner is None:
            return self._enabled
        return not owner.ended and not owner.mark_published and self._holds(owner)

    def _claim_slot(self, invocation: _Invocation, owner: _Invocation | None) -> bool:
        with self._guard:
            if not self._can_dispatch(owner):
                return False
            if owner is not None:
                self._owned_invocations[invocation.task_id] = invocation
            elif self._invocation is not None:
                raise RuntimeError("Sequential reservation already owns an invocation")
            else:
                self._invocation = invocation
            self._stopped.add(invocation.task_id)
            return True

    async def _next_candidate(
        self,
        tx: AsyncTx,
        owner: _Invocation | None,
        deadline: list[float],
        used: list[DefinitionGeneration],
    ) -> tuple[Task[Any, Any, Any], Tree] | None:
        """Find the next reservation; the main drain records its next sleep
        deadline, and ``used`` receives the definitions it chose from."""
        self._sync_registry()
        with self._guard:
            if not self._can_dispatch(owner):
                return None
            occupied = set(self._owned_invocations)
            policy = self._restart_policy
            generation = self._definition_generation
        used.append(generation)
        rows = await _tasks(tx)
        ownership = await _ordinary_capture(tx, rows)
        if owner is not None:
            from .ordinary_abort import candidate as abort_candidate
            from .ordinary_abort import withdraw_inputs

            below: list[int] = []
            owned = self._owned_candidates(tx, owner, rows, ownership, below)
            await withdraw_inputs(tx, below)
            for row in owned:
                if row["id"] not in occupied:
                    selected = abort_candidate(
                        self, tx, row, ownership, policy, generation, owner=owner
                    )
                    if selected is not None:
                        return selected
            return None

        from .tool_graph import capture_entries

        conversations = await _conversations(tx)
        graph_entries = (
            await capture_entries(tx, rows)
            if self._tool_execution_enabled(generation)
            else {}
        )
        rows = await self._reconciled(
            tx, rows, graph_entries, conversations, generation, ownership
        )
        due, next_sleep = _due_rows(rows, self._now())
        if next_sleep is not None:
            deadline.append(next_sleep)
        for row in due:
            if row["id"] not in occupied:
                selected = await self._candidate(
                    tx,
                    row,
                    rows,
                    conversations,
                    graph_entries,
                    policy,
                    generation,
                    ownership,
                )
                if selected is not None:
                    return selected
        return None

    async def _reserve(self, owner: _Invocation | None = None) -> _Invocation | None:
        tentative: _Invocation | None = None
        deadline: list[float] = []

        async def change(tx: AsyncTx) -> None:
            nonlocal tentative
            deadline.clear()
            used: list[DefinitionGeneration] = []
            candidate = await self._next_candidate(tx, owner, deadline, used)
            if candidate is None:
                return
            definition, row = candidate
            invocation = _Invocation(
                row["id"],
                row["conversationId"],
                _Execution(
                    definition,
                    MappingProxyType(
                        {identity(k): v for k, v in definition.phases.items()}
                    ),
                    "abort" if row["abortRequested"] else "run",
                ),
                TaskContext(TaskSignal()),
                extension=used[0].installers.get(identity(row["kind"])),
            )
            if not self._claim_slot(invocation, owner):
                return
            tentative = invocation
            tx.set_task(
                _state(
                    row,
                    {"status": "running", "checkpoint": row["state"]["checkpoint"]},
                )
            )

        with self._guard:
            if self._owner._line_sealed:
                return None
        try:
            ignored: object = await self._session.acommit(
                cast(Callable[[AsyncTx], Awaitable[object]], change)
            )
            del ignored
            if owner is None:
                # The sequential slot cannot dispatch a sleeper during a phase.
                # Owned cleanup reservations take marked rows only.
                self._arm_sleep(deadline[0] if deadline and tentative is None else None)
            return tentative
        except BaseException as error:
            if tentative is not None:
                self._retire(tentative, error)
            if type(error) is SessionClosedError and self._session.failure is None:
                return None
            raise

    def _mark_reopened(self, tx: AsyncTx, rows: list[Tree]) -> bool:
        """Consume the open snapshot on the first enabled reservation's FIFO turn."""
        from .ordinary_abort import mark_abandoned

        with self._guard:
            captured = self._abandoned_at_open
            if not captured:
                return False
            if self._owner._line_sealed or not self._enabled:
                return True
            self._abandoned_at_open = frozenset()
        mark_abandoned(tx, rows, captured)
        # A failed reservation seals this Session. On success, the next turn
        # follows this commit even if all captured rows already had marks.
        self._notify()
        return True

    async def _reconciled(
        self,
        tx: AsyncTx,
        rows: list[Tree],
        graph_entries: dict[int, EntryRecord],
        conversations: list[Tree],
        generation: DefinitionGeneration,
        ownership: _AsyncOwnedLive | None,
    ) -> list[Tree]:
        from .ordinary_abort import withdraw_below_cancelled

        if self._mark_reopened(tx, rows):
            await withdraw_below_cancelled(tx, ownership)
            return []
        if ownership is not None:
            from .ordinary_abort import reconcile as reconcile_abort

            reconcile_abort(tx, rows, ownership)
        if self._tool_execution_enabled(generation):
            from .tool_graph import reconcile

            rows = await reconcile(tx, rows, graph_entries, conversations)
        # Before finalizing: a drained completing owner still cancels below.
        await withdraw_below_cancelled(tx, ownership)
        # Generic completing work does not depend on a pi.tool registration.
        return self._finalize_owned(tx, rows, ownership)

    @staticmethod
    def _finalize_owned(
        tx: AsyncTx,
        rows: list[Tree],
        ownership: _AsyncOwnedLive | None,
        *,
        opening: bool = False,
    ) -> list[Tree]:
        if ownership is None:
            return rows
        current = {row["id"]: row for row in rows}
        current.update((record.id, record.to_tree()) for record in tx.staged_tasks())
        while True:
            changed = False
            for id in sorted(current):
                row = current[id]
                if (
                    row["state"]["status"] == "completing"
                    and not (
                        opening
                        and (
                            row["abortRequested"]
                            or row.get("abandonOnRestart")
                            or ownership.refuses(id, cascade_only=True)
                        )
                    )
                    and (
                        _ordinary(row)
                        or row["abortRequested"]
                        and (
                            row.get("abandonOnRestart")
                            or row.get("abortReason") == "restart"
                            or ownership.refuses(id, cascade_only=True)
                        )
                    )
                    and not ownership.has(id)
                ):
                    tx.set_task(
                        _state(
                            row,
                            {"status": "terminal", "outcome": row["state"]["outcome"]},
                        )
                    )
                    current.update(
                        (record.id, cast(Tree, record.to_tree()))
                        for record in tx.staged_tasks()
                    )
                    changed = True
            if not changed:
                return [current[id] for id in sorted(current)]

    def _tool_execution_enabled(
        self, generation: DefinitionGeneration | None = None
    ) -> bool:
        from .generation_tasks import TOOL_NAME, TOOL_VERSION

        key = identity(TOOL_NAME)
        if generation is None:
            with self._guard:
                generation = self._definition_generation
        definition = generation.definitions.get(key)
        return (
            definition is not None
            and definition.version == TOOL_VERSION
            and {"call", "execute", "settle"} <= set(definition.phases)
        )

    async def _candidate(
        self,
        tx: AsyncTx,
        row: Tree,
        rows: list[Tree],
        conversations: list[Tree],
        graph_entries: dict[int, EntryRecord],
        policy: RestartPolicy,
        generation: DefinitionGeneration,
        ownership: _AsyncOwnedLive | None,
    ) -> tuple[Task[Any, Any, Any], Tree] | None:
        if row["abortRequested"]:
            from .ordinary_abort import candidate

            return candidate(self, tx, row, ownership, policy, generation)
        if not _ordinary(row) and row["state"]["status"] == "waiting":
            # Reconciliation has inspected this round on this revision.
            with self._guard:
                self._refused_rounds.add(row["id"])
            return None
        if not _execution_ready(row, ownership):
            return None
        if ownership is not None and ownership.refuses(row["id"]):
            return None
        if self._cut_off(tx, row, ownership, policy):
            return None
        from .tool_values import blocked_record

        if blocked_record(row):
            return None
        binding = self._fitting_definition(row, generation)
        if binding is None:
            return None
        if not _ordinary(row) and (
            _model_tool(row) or _owned(row, rows, conversations)
        ):
            from .tool_graph import model_call

            if await model_call(tx, row, rows, conversations, graph_entries) is None:
                with self._guard:
                    self._refused_rounds.add(row["id"])
                return None
        return self._fit(row, binding)

    def _cut_off(
        self,
        tx: AsyncTx,
        row: Tree,
        ownership: _AsyncOwnedLive | None,
        policy: RestartPolicy,
    ) -> bool:
        """Whether a generic task reached the restart limit; end it if admitted.

        Release 1.5: a task cut off the limit times in a row would run forever,
        so it ends instead of running again; the built-in kinds end themselves
        in their phases (bridge U01). The policy is the reservation pass's
        snapshot, so a limit raised before the reservation lets the task run.
        Only an admitted pass ends it, as upstream's reservation commit returns
        at once while scheduling is paused or closing: a pass that drains after
        a pause leaves it for the next enabled reservation.
        """
        from .generation_tasks import LIMITS_RESTARTS

        if row["kind"] in LIMITS_RESTARTS or not policy.reached(row):
            return False
        with self._guard:
            admitted = not self._owner._line_sealed and self._enabled
        if admitted:
            self._fault_cut_off(tx, row, ownership)
        return True

    @staticmethod
    def _fault_cut_off(
        tx: AsyncTx, row: Tree, ownership: _AsyncOwnedLive | None
    ) -> None:
        """Fault a generic task at the restart limit when it is reserved.

        Held ``completing`` while ordinary owned work is live, like any other
        fault (spec section 5.5).
        """
        from .restart_policy import number_text

        message = (
            f"Task {row['id']} ({row['kind']}) was cut off "
            f"{number_text(row['restarts'])} times without progress"
        )
        held = _ordinary(row) and ownership is not None and ownership.has(row["id"])
        tx.set_task(
            _state(
                row,
                {
                    "status": "completing" if held else "terminal",
                    "outcome": {
                        "status": "faulted",
                        "error": {
                            "message": message,
                            "detail": {"reason": "restart_limit"},
                        },
                    },
                },
            )
        )

    def _fitting_definition(
        self, row: Tree, generation: DefinitionGeneration
    ) -> DefinitionBinding | None:
        from .generation_tasks import GENERATION_NAME, TOOL_NAME

        key = identity(row["kind"])
        binding = generation.bindings.get(key)
        if binding is None:
            return None
        definition = binding.captured
        if definition.version < row["version"]:
            return None
        if definition.version != row["version"] and (
            row["kind"] in (GENERATION_NAME, TOOL_NAME) or definition.migrate is None
        ):
            # Preserve refusal before acquiring an irrelevant model graph.
            return None
        return binding

    def _fit(
        self, row: Tree, binding: DefinitionBinding
    ) -> tuple[Task[Any, Any, Any], Tree] | None:
        definition = binding.captured
        if definition.version == row["version"]:
            return definition, row
        from .generation_tasks import GENERATION_NAME, TOOL_NAME

        # Generic migration must never reinterpret a built-in authority frame.
        if row["kind"] in (GENERATION_NAME, TOOL_NAME) or definition.migrate is None:
            return None
        with self._guard:
            if self._owner._line_sealed or not self._enabled:
                return None
            failed = self._migration_failures.get(row["id"]) is binding
        if failed:
            return None
        try:
            migrated = cast(Tree, TaskRecord(migrate(definition, row)).to_tree())
        except Exception:  # noqa: BLE001 - trusted callback failure is finite metadata
            # The exception (and its traceback/payload) is released outside the
            # metadata condition. No failed candidate mutation has been staged.
            pass
        else:
            return definition, migrated
        with self._guard:
            previous = self._migration_failures.get(row["id"])
            self._migration_failures[row["id"]] = binding
        del previous
        # _reserve continues this same pass, preserving legitimate reconciliation
        # writes and allowing later eligible work without an external wake.
        return None

    def _retire(
        self, invocation: _Invocation, failure: BaseException | None = None
    ) -> None:
        self._end(invocation)
        self._stop_timers(invocation)
        invocation.context.signal._signal()
        with self._guard:
            old = self._invocation
            if old is invocation:
                self._invocation = None
            elif self._owned_invocations.get(invocation.task_id) is invocation:
                del self._owned_invocations[invocation.task_id]
        del old
        self._wake_changed.set()
        # Only the host's drain/reservation-failure owner reaches this point;
        # physical completion and its callbacks are outside the metadata lock.
        if failure is None:
            invocation.retired.set_result(None)
        else:
            invocation.retired.set_exception(failure)

    @staticmethod
    def _stop_timers(invocation: _Invocation) -> None:
        for cancel in tuple(invocation.timers):
            cancel()

    def _end(self, invocation: _Invocation) -> None:
        with self._guard:
            invocation.ended = True

    def _holds(self, invocation: _Invocation) -> bool:
        """Called under the lifecycle condition."""
        return (
            self._invocation is invocation
            or self._owned_invocations.get(invocation.task_id) is invocation
        )

    def _check(self, invocation: _Invocation) -> None:
        with self._guard:
            if (
                invocation.ended
                or invocation.mark_published
                or not self._holds(invocation)
            ):
                raise InvocationEnded("Task invocation has ended")
            if self._owner._line_sealed:
                raise SessionClosedError()

    async def _gated(
        self,
        invocation: _Invocation,
        change: Callable[[AsyncTx, Tree], T | Awaitable[T]],
        *,
        persistence: CommitPersistence | None = None,
    ) -> T:
        self._check(invocation)

        async def apply(tx: AsyncTx) -> T:
            record = await tx.task(invocation.task_id)
            self._check(invocation)
            if record is None:
                raise InvocationEnded("Task no longer exists")
            current = cast(Tree, record.to_tree())
            aborting = invocation.execution.mode == "abort"
            if current["state"]["status"] != "running" or (
                current["abortRequested"] and not aborting
            ):
                raise InvocationEnded("Task is not an unmarked running task")
            rows, conversations = await _tasks(tx), await _conversations(tx)
            ownership = await _ordinary_capture(tx, rows)
            await self._require_execution_authority(
                aborting, invocation, current, ownership, tx, rows, conversations
            )
            value = change(tx, current)
            while inspect.isawaitable(value):
                value = await value
            return value

        return await self._session._acommit(
            apply,
            at_grant=lambda: self._check(invocation),
            conversation_id=invocation.conversation_id,
            task_id=invocation.task_id,
            persistence=persistence,
        )

    async def _require_execution_authority(
        self,
        aborting: bool,
        invocation: _Invocation,
        current: Tree,
        ownership: _AsyncOwnedLive | None,
        tx: AsyncTx,
        rows: list[Tree],
        conversations: list[Tree],
    ) -> None:
        if aborting:
            from .ordinary_abort import running

            if not running(invocation, current, ownership):
                raise InvocationEnded("Abort invocation no longer owns drained work")
        elif ownership is not None and ownership.refuses(current["id"]):
            raise InvocationEnded("Foreground owner cancellation intent")
        elif not _ordinary(current) and (
            _model_tool(current) or _owned(current, rows, conversations)
        ):
            from .tool_graph import model_call

            if await model_call(tx, current, rows, conversations) is None:
                raise InvocationEnded("Model tool authority ended")

    async def _step(
        self,
        invocation: _Invocation,
        previous: object = OMITTED,
        error: BaseException | None = None,
    ) -> Tree | None:
        async def change(tx: AsyncTx) -> Tree | None:
            found = await tx.task(invocation.task_id)
            current = None if found is None else cast(Tree, found.to_tree())
            with self._guard:
                stopping = self._owner._line_sealed or invocation.ended
            if (
                stopping
                or current is None
                or current["state"]["status"] != "running"
                or current["abortRequested"]
            ):
                self._end(invocation)
                return None
            rows, conversations = await _tasks(tx), await _conversations(tx)
            ownership = await _ordinary_capture(tx, rows)
            from .tool_graph import model_call

            if (ownership is not None and ownership.refuses(current["id"])) or (
                not _ordinary(current)
                and (_model_tool(current) or _owned(current, rows, conversations))
                and await model_call(tx, current, rows, conversations) is None
            ):
                self._end(invocation)
                tx.set_task(
                    _state(
                        current,
                        {
                            "status": "pending",
                            "checkpoint": current["state"]["checkpoint"],
                        },
                    )
                )
                return None
            no_progress = previous is not OMITTED and json_equal(
                previous, current["state"]["checkpoint"]
            )
            if error is not None or no_progress:
                self._end(invocation)
                message = (
                    str(error)
                    if error is not None
                    else f"Task {current['kind']} phase {cast(Tree, previous).get('phase')} returned without durable progress"
                )
                ending = await _run_ending(tx, current)
                tx.set_task(
                    _state(
                        current,
                        {
                            "status": "completing"
                            if _ordinary(current)
                            and ownership is not None
                            and ownership.has(current["id"])
                            else "terminal",
                            "outcome": {
                                "status": "faulted",
                                "error": {"message": message},
                            },
                        },
                    )
                )
                if ending is not None:
                    from .submissions import end_failed_run

                    # Pi settleSchedulerOutcome: the run ends ``faulted``.
                    await end_failed_run(tx, ending, "faulted", detail=message)
                return None
            if previous is not OMITTED and not self._keeps_definition(
                invocation, current, outdated
            ):
                # Versioned handover (Pi rule 5): the next reservation runs
                # the next phase on the replacement, migrating a newer one.
                self._end(invocation)
                tx.set_task(
                    _state(
                        current,
                        {
                            "status": "pending",
                            "checkpoint": current["state"]["checkpoint"],
                        },
                    )
                )
                return None
            return current

        outdated: list[tuple[Tree, DefinitionBinding | None]] = []
        try:
            stepped: Tree | None = await self._session.acommit(change)
        except BaseException as error:  # noqa: BLE001 - failed decision cannot retry
            self._end(invocation)
            with self._guard:
                closing = self._owner._line_sealed
            if not closing:
                self._session.fail(error)
            return None
        # Reported outside the line, so a report sink cannot block it.
        for current, binding in outdated:
            self._report_outdated(invocation, current, binding)
        return stepped

    def _keeps_definition(
        self,
        invocation: _Invocation,
        current: Tree,
        outdated: list[tuple[Tree, DefinitionBinding | None]],
    ) -> bool:
        """After durable progress: whether the run keeps its definition.

        A run keeps the definition it was reserved with while that is still
        the current one. When the registry now holds a replacement that can
        take the task (the same version, or a newer one with a migration not
        known to fail), the run hands over. Otherwise it keeps running under
        the old definition, which is reported once per replacement (Pi
        ``task_outdated``) after the commit, into ``outdated``.
        """
        if self._agent is None:
            return True
        self._sync_registry()
        key = identity(current["kind"])
        with self._guard:
            binding = self._definition_generation.bindings.get(key)
            failed = self._migration_failures.get(current["id"])
        if binding is not None and binding.captured is invocation.execution.definition:
            return True
        if binding is not None and key not in RESERVED:
            version = binding.captured.version
            if version == current["version"] or (
                version > current["version"]
                and binding.captured.migrate is not None
                and failed is not binding
            ):
                return False
        if invocation.outdated is not binding:
            invocation.outdated = binding
            outdated.append((current, binding))
        return True

    def _report_outdated(
        self, invocation: _Invocation, current: Tree, binding: DefinitionBinding | None
    ) -> None:
        if binding is None:
            reason = "missing_task"
        elif binding.captured.version < current["version"]:
            reason = "task_too_old"
        else:
            reason = "migration_failed"
        error = TaskOutdated(
            f"Task {current['id']} keeps running under its old "
            f"{current['kind']} definition",
            reason,
        )
        self._report(error, invocation.extension)

    async def _run(self, invocation: _Invocation) -> None:
        watcher = asyncio.create_task(self._watch_cancellation(invocation))
        try:
            if invocation.execution.mode == "abort":
                from .ordinary_abort import run

                await run(self, invocation)
            else:
                await self._run_phases(invocation)
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def _watch_cancellation(self, invocation: _Invocation) -> None:
        from .ordinary_abort import reconcile

        async def change(tx: AsyncTx) -> None:
            records: dict[int, TaskRecord] = {}
            ownership = await _capture_async(tx, records=records)
            if ownership.fail_fast_targets() or (
                invocation.execution.mode == "run"
                and ownership.refuses(invocation.task_id)
            ):
                reconcile(
                    tx, [cast(Tree, r.to_tree()) for r in records.values()], ownership
                )

        try:
            while True:
                await invocation.cancellation_changed.wait()
                invocation.cancellation_changed.clear()
                settlement: Awaitable[None] = self._session.acommit(change)
                await settlement
        except SessionClosedError:
            return
        except Exception as error:  # noqa: BLE001 - a failed reconcile seals the Session
            self._session.fail(error)

    async def _run_phases(self, invocation: _Invocation) -> None:
        runtime = TaskRuntime(self, invocation)
        current = await self._step(invocation)
        while current is not None:
            with self._guard:
                admitted = not self._owner._line_sealed and not invocation.ended
            if not admitted:
                return
            checkpoint = current["state"]["checkpoint"]
            failure = None
            try:
                phase = checkpoint.get("phase") if type(checkpoint) is dict else None
                handler = (
                    invocation.execution.phases.get(identity(phase))
                    if type(phase) is str
                    else None
                )
                if handler is None:
                    raise UnsupportedTaskExecution(
                        "Task checkpoint has no phase handler"
                    )
                await handler(current, runtime, invocation.context)
            except Exception as error:  # noqa: BLE001 - phase faults commit on the line
                failure = error
            current = await self._step(invocation, checkpoint, failure)

    async def _stop(self) -> None:
        self._arm_sleep(None)
        self._wake_changed.set()
        with self._guard:
            active = (self._invocation, *self._owned_invocations.values())
        for invocation in active:
            if invocation is not None:
                self._stop_timers(invocation)
                invocation.context.signal._signal()
        self._wake_drains()
        service = self._service_task
        if service is not None:
            await service
        # Runtime calls spawned by a phase still belong to this host. Do not
        # cancel Session's shielded settlement tasks while closing the loop.
        while pending := [
            t for t in asyncio.all_tasks() if t is not asyncio.current_task()
        ]:
            _observer_tasks.stop_phase_tasks(pending)
            await asyncio.gather(*pending, return_exceptions=True)

    def _join(self) -> None:
        self._ready.wait()
        unsubscribe, self._unsubscribe = self._unsubscribe, None
        if unsubscribe is not None:
            unsubscribe()
        with self._guard:
            startup_failed = self._startup_failed
        if startup_failed:
            if self._thread.ident is not None:
                self._thread.join()
            return
        future = asyncio.run_coroutine_threadsafe(self._stop(), self._loop)
        future.result()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join()

    def _rewrite_stopped(self, tx: SyncTx) -> None:
        with self._guard:
            stopped = tuple(self._stopped)
        rows = [tx.task(id) for id in stopped]
        for record in rows:
            if record is not None:
                row = cast(Tree, record.to_tree())
                if row["state"]["status"] == "running":
                    tx.set_task(
                        _state(
                            row,
                            {
                                "status": "pending",
                                "checkpoint": row["state"]["checkpoint"],
                            },
                        )
                    )


def _registry_generation(
    snapshot: RegistrySnapshot[Any],
    previous: DefinitionGeneration,
    failures: tuple[DefinitionBinding, ...],
) -> tuple[DefinitionGeneration, list[tuple[BaseException, str]]]:
    """The constructor's built-ins plus the snapshot's extension tasks,
    reusing known bindings by Task identity; refused declarations with
    their extension."""
    known = (*previous.bindings.values(), *failures)
    bindings = [
        binding for key, binding in previous.bindings.items() if key in RESERVED
    ]
    installers: dict[bytes, str] = {}
    refused: list[tuple[BaseException, str]] = []
    # Bound to the names the snapshot recorded at publication: a declaration
    # whose name changed since (reflection) is refused, never run as a kind
    # it was not installed for.
    for name, task, extension in snapshot.extension_tasks():
        reused = next((b for b in known if b.source is task), None)
        if reused is None:
            try:
                reused = DefinitionBinding.own(task)
            except Exception as error:  # noqa: BLE001 - a broken declaration blocks its tasks
                refused.append((error, extension))
                continue
        if identity(reused.captured.name) != identity(name):
            refused.append(
                (ValueError(f"Task {name} changed its name after install"), extension)
            )
            continue
        bindings.append(reused)
        installers[identity(name)] = extension
    return DefinitionGeneration(bindings, installers), refused


def _off_loop(method: str, alternative: str) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(f"Use {alternative} instead of {method} on an event-loop thread")
