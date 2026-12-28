"""A running durable tool's task API: commits and conversations (DE31d).

Pi durable v1.5.0 (f9a26365) ``harness/tool.ts`` and ``harness/types.ts``
``ToolExecutionApi``: ``taskId``, ``conversationId``, ``callId``,
``commit``, ``details`` and ``conversation``. A native tool runs on a
worker thread, so ``DurableToolContext.api`` offers them as blocking calls:
each runs on the phase loop through the calling task's runtime and is gated
like the task's own commits (D1).

* ``commit(change)`` runs ``change(tx)`` (a ``TaskTx``; it may be a
  coroutine function) in one commit of the call's task and returns what it
  returned. ``tx.create_conversation()`` creates a conversation the call
  owns; ``tx.scan_conversations()`` finds the ones it owns, so a rerun finds
  its child instead of creating another (example 21).
* ``start_tool(name, arguments, key=...)`` starts a nested call without
  waiting for it; ``ToolPark(on=[call.task_id])`` waits for it asleep.
* ``details(value)`` replaces the call's running details and waits until a
  progress commit stored them (``report_details``).
* ``conversation(id)`` returns a blocking view of the invocation-bound
  ``ConversationHandle`` (DE31a–c2), or ``None``.
* ``wake`` and ``checkpoint`` say, after the tool slept (``ToolPark``), why it
  runs again and what it parked with; ``read_signal``, ``memo`` and ``now``
  are the task's own.
* ``agent()`` returns the calling conversation's agent as the tool task's
  phase resolved it (Pi ``api.agent``, DE34b), for example the deferred
  tools ``tool_search`` searches.

The calls end with the tool: after it returned or threw, every call raises
``RuntimeError``. A call a thread of the tool still has under way finishes
before the call's result is stored, as nested calls do (DE24c).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import threading
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypeVar, cast, final

from .codec import OwnedJson
from .records import OMITTED

if TYPE_CHECKING:
    from ..telemetry import TelemetryContext
    from .agent import Agent
    from .conversation_handles import BoundSubmission, ConversationHandle
    from .scheduler import TaskRuntime, TaskTx
    from .signals import SignalState, SignalToken
    from .tool_nested import DurableNestedCalls, StartedToolCall
    from .tool_parks import ToolPark

T = TypeVar("T")

# How often a blocked tool thread looks at its call's ``signal``.
_SIGNAL_POLL_SECONDS = 0.02


class ToolApiCancelled(RuntimeError):
    """The call's ``signal`` stopped the wait; the operation itself finishes
    (or is refused by the invocation's gate) before the call settles."""


@dataclass(eq=False)
class DurableToolApi:
    """Pi ``ToolExecutionApi`` of one durable tool invocation (DE31d)."""

    runtime: TaskRuntime
    loop: asyncio.AbstractEventLoop
    call_id: str
    _details: Callable[[object], None]
    signal: threading.Event | None = None
    # The phase's resolved agent; ``None`` without an agent source.
    _agent: Agent[Any] | None = field(default=None, repr=False)
    # Pi ``api.wake`` and ``api.checkpoint``: ``None`` on a fresh call.
    wake: dict[str, Any] | None = None
    checkpoint: Any = None
    # The park the tool returned (``tool_parks``), set by its port.
    _parked: ToolPark | None = field(default=None, repr=False)
    # The call's nested calls, for ``start_tool``.
    _nested: DurableNestedCalls | None = field(default=None, repr=False)
    _ended: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _pending: list[concurrent.futures.Future[Any]] = field(default_factory=list)

    @property
    def task_id(self) -> int:
        return self.runtime.task_id

    @property
    def conversation_id(self) -> int:
        return self.runtime.conversation_id

    def end(self) -> None:
        with self._lock:
            self._ended = True

    async def join(self) -> None:
        """Wait for the calls a thread of the tool still has under way."""
        self.end()
        with self._lock:
            pending = list(self._pending)
        if pending:
            # A cancelled join leaves the calls running: they end through
            # the invocation's gate, never half-cancelled.
            await asyncio.shield(
                asyncio.gather(
                    *(asyncio.wrap_future(future) for future in pending),
                    return_exceptions=True,
                )
            )

    def _live(self) -> None:
        with self._lock:
            if self._ended:
                raise RuntimeError(f"Tool call {self.call_id} has settled")

    def _run(self, work: Callable[[], Coroutine[Any, Any, T]]) -> T:
        with self._lock:
            if self._ended:
                raise RuntimeError(f"Tool call {self.call_id} has settled")
            if self.signal is not None and self.signal.is_set():
                raise ToolApiCancelled(f"Tool call {self.call_id} was stopped")
            future = asyncio.run_coroutine_threadsafe(work(), self.loop)
            self._pending.append(future)
        while True:
            try:
                return future.result(timeout=_SIGNAL_POLL_SECONDS)
            except concurrent.futures.TimeoutError:
                # The work's own ``TimeoutError`` is this one too (Python
                # 3.11+): a finished future returns or raises its own result
                # (DE36 decision 4).
                if future.done():
                    return future.result()
                if self.signal is not None and self.signal.is_set():
                    raise ToolApiCancelled(
                        f"Tool call {self.call_id} was stopped"
                    ) from None

    def commit(
        self,
        change: Callable[[TaskTx], object],
        *,
        telemetry: TelemetryContext | None = None,
    ) -> Any:
        """Pi ``api.commit``: ``change(tx)`` in one commit of the call's
        task; its return value (awaited when it is awaitable)."""
        if not callable(change):
            raise TypeError("change must be callable")
        runtime = self.runtime

        async def work() -> object:
            result: list[object] = []

            async def apply(tx: TaskTx, _current: dict[str, Any]) -> None:
                value = change(tx)
                while inspect.isawaitable(value):
                    value = await value
                result.append(value)

            await runtime.commit(apply, telemetry=telemetry)
            return result[0]

        return self._run(work)

    def start_tool(
        self, name: str, arguments: object, *, key: str | None = None
    ) -> StartedToolCall:
        """Pi ``api.executeTool`` with ``wait: false``: start a nested call, or
        find the one made under ``key``, without waiting for it. A park waits
        for its ``task_id`` (``ToolPark(on=[...])``); ``result()`` reads or
        awaits what it came to. After a wake every call needs a ``key``."""
        self._live()
        if self._nested is None:
            raise RuntimeError(f"Tool call {self.call_id} cannot call tools here")
        return self._nested.start(name, arguments, key=key)

    def read_signal(self, token: SignalToken, key: str) -> SignalState | None:
        """Pi ``api.readSignal``: a key's value, ``expired``, or ``None``."""
        return self._run(lambda: self.runtime.read_signal(token, key))

    def memo(self, name: str, candidate: object = OMITTED) -> Any:
        """Pi ``api.memo``: the value first stored under ``name`` in this
        call; ``candidate`` is stored when there is none, and ``None`` is
        returned without either."""
        runtime = self.runtime

        async def work() -> object:
            found = await runtime.memo(name, candidate)
            return None if found is OMITTED else found

        return self._run(work)

    def now(self) -> float:
        """Pi ``api.now``: the host's clock in milliseconds."""
        self._live()
        return self.runtime._scheduler._now()

    def details(self, value: object) -> None:
        """Pi ``api.details``: replace the running details; returns once a
        progress commit stored them."""
        self._live()
        self._details(value)

    def agent(self) -> Agent[Any]:
        """Pi ``api.agent``: the calling conversation's agent as the tool
        task's phase resolved it (its registry snapshot and settings)."""
        self._live()
        if self._agent is None:
            raise RuntimeError(f"Tool call {self.call_id} runs without an agent")
        return self._agent

    def conversation(self, conversation_id: int) -> ToolConversation | None:
        """Pi ``api.conversation``: an invocation-bound handle of a committed
        conversation, such as one this call created in ``commit``."""
        runtime = self.runtime

        async def work() -> ConversationHandle | None:
            return await runtime.conversation(conversation_id)

        handle = self._run(work)
        return None if handle is None else ToolConversation(self, handle)


@final
class ToolSubmission:
    """A tool's view of a ``BoundSubmission``."""

    __slots__ = ("_api", "_submission")

    def __init__(self, api: DurableToolApi, submission: BoundSubmission) -> None:
        self._api = api
        self._submission = submission

    @property
    def id(self) -> int:
        return self._submission.id

    def __repr__(self) -> str:
        return f"ToolSubmission({self.id})"

    def status(self) -> dict[str, Any]:
        return self._api._run(self._submission.status)

    def wait(self) -> dict[str, Any]:
        """The settled record; the call's owned drain runs the child's work
        while it waits (DE31c)."""
        return self._api._run(self._submission.wait)

    def abort(self) -> str:
        return self._api._run(self._submission.abort)


@final
class ToolConversation:
    """A tool's view of an invocation-bound ``ConversationHandle``."""

    __slots__ = ("_api", "_handle")

    def __init__(self, api: DurableToolApi, handle: ConversationHandle) -> None:
        self._api = api
        self._handle = handle

    @property
    def id(self) -> int:
        return self._handle.id

    def __repr__(self) -> str:
        return f"ToolConversation({self.id})"

    def submit(
        self, draft: object, *, telemetry: TelemetryContext | None = None
    ) -> ToolSubmission:
        handle = self._handle
        submission = self._api._run(lambda: handle.submit(draft, telemetry=telemetry))
        return ToolSubmission(self._api, submission)

    def submit_in(
        self, tx: object, draft: object, *, telemetry: TelemetryContext | None = None
    ) -> Any:
        """Pi ``submit(tx, draft)`` inside ``commit``'s change, which runs on
        the phase loop: an awaitable of the submission ID."""
        self._api._live()
        return self._handle.submit_in(tx, draft, telemetry=telemetry)

    def wait_for_idle(self) -> None:
        self._api._run(self._handle.wait_for_idle)

    def abort(self, *, background: bool = False) -> None:
        handle = self._handle
        self._api._run(lambda: handle.abort(background=background))


def tool_api(
    runtime: TaskRuntime,
    call_id: str,
    details: Callable[[object], None],
    signal: threading.Event | None,
    agent: Agent[Any] | None = None,
    frame: Mapping[str, Any] = MappingProxyType({}),
) -> DurableToolApi:
    """``frame``: the ``execute`` checkpoint a run after a wake starts from."""
    return DurableToolApi(
        runtime,
        runtime._scheduler._loop,
        call_id,
        details,
        signal,
        agent,
        cast("dict[str, Any]", OwnedJson(frame["wake"]).thaw())
        if "wake" in frame
        else None,
        OwnedJson(frame.get("saved")).thaw(),
    )
