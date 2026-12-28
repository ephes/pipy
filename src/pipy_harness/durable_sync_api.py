"""Synchronous facade over the opt-in durable product session (DE43a).

``create_durable_sync_session`` and ``open_durable_sync_session`` build the
same async ``DurableProductSession`` the async SDK, ``pipy durable`` and
``pipy durable tui`` use, on the same SQLite store, and expose it as blocking
calls. One private event loop on its own thread owns the product session and
every call into it (the session is loop-affiliated); a calling thread only
waits for the result. The store's single owner, its Session line and its
lease stay the async session's: this facade adds no second writer, queue or
cache.

Blocking calls may come from any thread except the loop thread. A caller
interrupted while waiting (``KeyboardInterrupt``) detaches only its wait: the
accepted work stays owned by the session, as with a cancelled async waiter,
and ``close()`` joins it; an interrupt during ``close()`` itself is raised
after that join. ``close()`` (or leaving the ``with`` block) closes
the product session, which releases the store, then stops and joins the
loop thread; later calls refuse with ``DurableProductError("closed")``.

The ordinary ``create_product_session`` / ``open_product_session`` run on this
facade under the durable session policy (DE44c, ``product_durable``).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, TypeVar

from pipy_harness.durable_product_api import (
    DurableProductSession,
    create_durable_product_session,
    create_memory_product_session,
    open_durable_product_session,
    open_reporting_product_session,
)
from pipy_harness.durable_product_host import DurableHostTransaction
from pipy_harness.durable_product_store import ModelSwitch
from pipy_harness.native.agent.messages import (
    AgentTranscriptMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.durable.agent_settings import SettingsSource
from pipy_harness.native.durable.completed_projection import (
    CompletedWatch,
    ProjectionClosed,
)
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.conversation_tree import (
    ChildCursor,
    Children,
    ConversationTree,
)
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.inbox import AbortResult
from pipy_harness.native.durable.inspection_values import (
    InspectionPage,
    TaskInspection,
)
from pipy_harness.native.durable.product_compaction import DurableCompaction
from pipy_harness.native.durable.product_forks import DEFAULT_TREE_LIMIT
from pipy_harness.native.durable.product_values import (
    DurableAdjudication,
    DurableAdmission,
    DurableConfiguration,
    DurableProductError,
    DurableProviderProfile,
    DurableRunResult,
    DurableRunSelection,
    UnsupportedDurableCapability,
)
from pipy_harness.native.durable.records import SubmissionRecord
from pipy_harness.native.durable.reports import OnReport
from pipy_harness.native.durable.resolution_values import ResolutionResult
from pipy_harness.native.durable.storage import Cursor
from pipy_harness.native.durable.tool_execution import ToolRegistration

T = TypeVar("T")

LOOP_THREAD_NAME = "pipy-durable-sync-loop"


def _wait_through_interrupts(future: concurrent.futures.Future[T]) -> tuple[T, bool]:
    """Wait for ``future`` even across ``KeyboardInterrupt``; report whether
    one arrived, so the caller can raise it once the work is joined."""
    interrupted = False
    while True:
        try:
            return future.result(), interrupted
        except KeyboardInterrupt:
            interrupted = True


class _LoopOwner:
    """One private event loop on its own thread.

    ``schedule`` hands a coroutine to the loop and returns its future (the
    session's ``_call`` blocks on it). ``stop`` cancels
    what is still pending on the loop (only waiters remain once the product
    session has closed), stops it and joins the thread.
    """

    def __init__(self, name: str = LOOP_THREAD_NAME) -> None:
        self.loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()
        self._ready.wait()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.call_soon(self._ready.set)
        self.loop.run_forever()

    def on_loop_thread(self) -> bool:
        return threading.current_thread() is self._thread

    def schedule(
        self, body: Callable[[], Awaitable[T]]
    ) -> concurrent.futures.Future[T]:
        async def run() -> T:
            return await body()

        return asyncio.run_coroutine_threadsafe(run(), self.loop)

    def stop(self) -> None:
        async def drain() -> None:
            current = asyncio.current_task()
            pending = [t for t in asyncio.all_tasks() if t is not current]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            await self.loop.shutdown_asyncgens()

        try:
            _, interrupted = _wait_through_interrupts(
                asyncio.run_coroutine_threadsafe(drain(), self.loop)
            )
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self._thread.join()
            self.loop.close()
        if interrupted:
            raise KeyboardInterrupt


async def _ignore(_snapshot: CompletedSnapshot) -> None:
    return None


class DurableSyncSession:
    """Blocking access to one durable product store.

    Construct with ``create_durable_sync_session`` or
    ``open_durable_sync_session``; use it as a context manager or call
    ``close()``.
    """

    def __init__(self, owner: _LoopOwner, product: DurableProductSession) -> None:
        self._owner = owner
        self._product = product
        self._guard = threading.Lock()
        self._closed = False
        self._close_done = threading.Event()
        # Confined to the loop thread.
        self._watch: CompletedWatch | None = None
        self._watch_conversation: int | None = None
        self._watch_lock: asyncio.Lock | None = None

    def _call(self, body: Callable[[], Awaitable[T]]) -> T:
        if self._owner.on_loop_thread():
            raise DurableProductError("reentrant")
        with self._guard:
            # Scheduling under the guard orders every accepted call before
            # close's own work, so stopping the loop resolves it.
            if self._closed:
                raise DurableProductError("closed")
            future = self._owner.schedule(body)
        try:
            return future.result()
        except concurrent.futures.CancelledError:
            # Only close cancels a waiter that is still pending on the loop.
            raise DurableProductError("closed") from None

    # -- admission and execution ----------------------------------------------

    def submit(
        self,
        content: str | AgentUserMessage,
        *,
        request_id: str | None = None,
        when_idle: str | None = None,
        when_busy: str | None = None,
        on_abort: str | None = None,
        provider_text: str | None = None,
        held_mark: int | None = None,
        **unsupported: object,
    ) -> DurableAdmission:
        """Admit one input in its own commit (async ``submit``)."""
        return self._call(
            lambda: self._product.submit(
                content,
                request_id=request_id,
                when_idle=when_idle,
                when_busy=when_busy,
                on_abort=on_abort,
                provider_text=provider_text,
                held_mark=held_mark,
                **unsupported,
            )
        )

    def submit_continue(
        self, *, request_id: str | None = None, **unsupported: object
    ) -> DurableAdmission:
        """Start a run on the context as it is (async ``submit_continue``)."""
        return self._call(
            lambda: self._product.submit_continue(request_id=request_id, **unsupported)
        )

    def commit(
        self,
        callback: Callable[[DurableHostTransaction], T | Awaitable[T]],
        **unsupported: object,
    ) -> T:
        """Run ``callback(host_tx)`` in one commit (async ``commit``).

        The callback runs on the loop thread, so it is the same async
        callback the async SDK takes; a blocking call of this session from
        it refuses ``reentrant``. Its own exception is raised here unchanged.
        """
        return self._call(lambda: self._product.commit(callback, **unsupported))

    def resume(
        self, selection: DurableRunSelection | None = None, **unsupported: object
    ) -> DurableRunResult:
        """Execute the selected run until it ends or is held (async ``resume``)."""
        return self._call(lambda: self._product.resume(selection, **unsupported))

    def authorize_retry(
        self, task_id: int, *, nonce: str, **unsupported: object
    ) -> ResolutionResult:
        return self._call(
            lambda: self._product.authorize_retry(task_id, nonce=nonce, **unsupported)
        )

    def adjudicate_interrupted(
        self, task_id: int, *, nonce: str, **unsupported: object
    ) -> DurableAdjudication:
        return self._call(
            lambda: self._product.adjudicate_interrupted(
                task_id, nonce=nonce, **unsupported
            )
        )

    def verify_blocked(
        self,
        task_id: int,
        *,
        nonce: str,
        witness: str | Path | None = None,
        **unsupported: object,
    ) -> DurableAdjudication:
        return self._call(
            lambda: self._product.verify_blocked(
                task_id, nonce=nonce, witness=witness, **unsupported
            )
        )

    # -- committed reads ------------------------------------------------------

    def submission_status(self, submission_id: int) -> SubmissionRecord:
        return self._call(lambda: self._product.submission_status(submission_id))

    def wait_submission(self, submission_id: int) -> SubmissionRecord:
        """Block until the submission settles (``done`` or ``unanswered``)."""
        return self._call(lambda: self._product.wait_submission(submission_id))

    def inspect(
        self,
        task_id: int | None = None,
        *,
        limit: int = 128,
        cursor: Cursor | None = None,
    ) -> TaskInspection | InspectionPage | None:
        return self._call(
            lambda: self._product.inspect(task_id, limit=limit, cursor=cursor)
        )

    def imported_history(self) -> tuple[AgentTranscriptMessage, ...]:
        """A migrated store's imported native branch (DE44f/DE44j); reads
        only, empty for any other store."""
        return self._call(self._product.imported_history)

    def completed(self) -> CompletedSnapshot:
        """The committed conversation view as of this call.

        The first call attaches one completed watch for the session's
        lifetime; each call captures after it starts and returns that
        capture, so a commit acknowledged before the call is included.
        """

        async def attach() -> CompletedWatch:
            if self._watch_lock is None:
                self._watch_lock = asyncio.Lock()
            async with self._watch_lock:
                if self._watch is None:
                    self._watch_conversation = self._product._conversation_id
                    watch = await self._product.observe_completed()
                    try:
                        watch.start(_ignore)
                    except BaseException:
                        watch.stop()
                        raise
                    self._watch = watch
                return self._watch

        async def read() -> CompletedSnapshot:
            watch: CompletedWatch | None = None
            try:
                watch = await attach()
                return await watch.drain()
            except ProjectionClosed:
                # An ended watch is dropped so the next call reattaches;
                # the private reason never crosses the facade.
                if watch is not None and self._watch is watch:
                    self._watch = None
                with self._guard:
                    closing = self._closed
                raise DurableProductError(
                    "closed" if closing else "unavailable"
                ) from None

        return self._call(read)

    # -- fork, reset and tree (DE30f) -----------------------------------------

    def reset(
        self,
        handoff: str | None = None,
        *,
        request_id: str | None = None,
        **unsupported: object,
    ) -> DurableAdmission:
        """Start a new context (async ``reset``)."""
        return self._call(
            lambda: self._product.reset(handoff, request_id=request_id, **unsupported)
        )

    def handoff(
        self, text: str, *, request_id: str | None = None, **unsupported: object
    ) -> DurableAdmission:
        """``reset(text)`` (async ``handoff``)."""
        return self._call(
            lambda: self._product.handoff(text, request_id=request_id, **unsupported)
        )

    def fork(self, entry_id: int, **unsupported: object) -> int:
        """Fork at ``entry_id`` and bind the fork (async ``fork``).

        ``completed()`` follows the rebinding: its watch reattaches to the
        fork on the next call.
        """
        return self._call(
            lambda: self._rebound(lambda: self._product.fork(entry_id, **unsupported))
        )

    def clone(self, **unsupported: object) -> int:
        """Fork at the newest visible entry and bind it (async ``clone``)."""
        return self._call(
            lambda: self._rebound(lambda: self._product.clone(**unsupported))
        )

    async def _rebound(self, rebind: Callable[[], Awaitable[int]]) -> int:
        if self._watch_lock is None:
            self._watch_lock = asyncio.Lock()
        async with self._watch_lock:
            try:
                return await rebind()
            finally:
                # The completed watch observes one conversation; a fork may
                # have rebound the session even when the wait was cut short.
                if self._watch is not None and (
                    self._watch_conversation != self._product._conversation_id
                ):
                    self._watch.stop()
                    self._watch = None

    def tree(
        self,
        *,
        limit: int = DEFAULT_TREE_LIMIT,
        order: str = "ascending",
        **unsupported: object,
    ) -> ConversationTree:
        """The bound conversation's tree (async ``tree``)."""
        return self._call(
            lambda: self._product.tree(limit=limit, order=order, **unsupported)
        )

    def children(
        self,
        conversation_id: int | None = None,
        *,
        limit: int = DEFAULT_TREE_LIMIT,
        cursor: ChildCursor | None = None,
        order: str | None = None,
        **unsupported: object,
    ) -> Children:
        """One page of fork children (async ``children``)."""
        return self._call(
            lambda: self._product.children(
                conversation_id, limit=limit, cursor=cursor, order=order, **unsupported
            )
        )

    def compact(
        self, instructions: str | None = None, **unsupported: object
    ) -> DurableCompaction:
        """Compact the context and wait for the outcome (async ``compact``)."""
        return self._call(lambda: self._product.compact(instructions, **unsupported))

    def steer(self, content: str, *, request_id: str | None = None) -> DurableAdmission:
        return self._call(lambda: self._product.steer(content, request_id=request_id))

    def follow_up(
        self, content: str, *, request_id: str | None = None
    ) -> DurableAdmission:
        return self._call(
            lambda: self._product.follow_up(content, request_id=request_id)
        )

    def abort(self, **unsupported: object) -> AbortResult:
        """Abort the conversation's live work and wait for its cleanup
        (async ``abort``, DE43c4); the queued inputs it withdrew."""
        return self._call(lambda: self._product.abort(**unsupported))

    def request_abort(self) -> concurrent.futures.Future[AbortResult] | None:
        """Schedule ``abort`` without waiting for its cleanup (the ordinary
        ``cancel``, DE44c) and return its future: callable from any thread
        but the loop's; after close nothing is scheduled (``None``). A
        refusal stays in the future."""
        if self._owner.on_loop_thread():
            raise DurableProductError("reentrant")
        with self._guard:
            if self._closed:
                return None
            future = self._owner.schedule(lambda: self._product.abort())
        # The outcome is observed so a refusal is never reported as unhandled.
        future.add_done_callback(lambda done: done.cancelled() or done.exception())
        return future

    def configure(self, **options: Any) -> None:
        """Store configuration in one commit (async ``configure``, DE43c5)."""
        self._call(lambda: self._product.configure(**options))

    def configuration(self) -> DurableConfiguration:
        """The effective configuration (async ``configuration``, DE43c5)."""
        return self._call(self._product.configuration)

    # -- refused controls -----------------------------------------------------

    def inject(self, *args: object, **kwargs: object) -> None:
        raise UnsupportedDurableCapability

    def abort_retry(self, *args: object, **kwargs: object) -> None:
        raise UnsupportedDurableCapability

    # -- lifetime -------------------------------------------------------------

    def close(self) -> None:
        """Close the product session, release the store, join the loop thread.

        Idempotent; a second caller waits for the first close to finish.
        """
        if self._owner.on_loop_thread():
            raise DurableProductError("reentrant")
        with self._guard:
            first = not self._closed
            self._closed = True
        if not first:
            self._close_done.wait()
            return

        async def finish() -> None:
            if self._watch is not None:
                self._watch.stop()
            await self._product.close()

        # Close joins the product's real work even when the waiting thread
        # is interrupted (``KeyboardInterrupt`` is raised after the join); a
        # close failure propagates after the loop thread is joined.
        interrupted = False
        try:
            _, interrupted = _wait_through_interrupts(self._owner.schedule(finish))
        finally:
            try:
                self._owner.stop()
            finally:
                self._close_done.set()
        if interrupted:
            raise KeyboardInterrupt

    def __enter__(self) -> DurableSyncSession:
        with self._guard:
            if self._closed:
                raise DurableProductError("closed")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def _open(
    factory: Callable[[], Awaitable[DurableProductSession]],
) -> DurableSyncSession:
    owner = _LoopOwner()
    try:
        product = owner.schedule(factory).result()
    except BaseException:
        owner.stop()
        raise
    return DurableSyncSession(owner, product)


def create_durable_sync_session(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    request_template: AgentProviderRequestSnapshot | None = None,
    tools: Mapping[str, ToolRegistration] | None = None,
    restart_limit: object = 5,
    agent: AgentSource | None = None,
    settings: SettingsSource = None,
    **unsupported: object,
) -> DurableSyncSession:
    """Create a new durable store, as ``create_durable_product_session``."""
    return _open(
        lambda: create_durable_product_session(
            path,
            workspace=workspace,
            profile=profile,
            request_template=request_template,
            tools=tools,
            restart_limit=restart_limit,
            agent=agent,
            settings=settings,
            **unsupported,
        )
    )


def create_memory_sync_session(
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    tools: Mapping[str, ToolRegistration] | None = None,
    system_prompt: str = "",
    tool_stops: bool = False,
    agent: AgentSource | None = None,
    settings: SettingsSource = None,
    on_report: OnReport | None = None,
) -> DurableSyncSession:
    """An ephemeral product session on Memory (DE44c), as
    ``create_memory_product_session``; the ordinary SDK's durable policy
    uses it for a new session without a tree, with the ordinary tool stops
    (DE44i) and its extension and MCP tools (``agent``, DE44l)."""
    return _open(
        lambda: create_memory_product_session(
            workspace=workspace,
            profile=profile,
            tools=tools,
            system_prompt=system_prompt,
            tool_stops=tool_stops,
            agent=agent,
            settings=settings,
            on_report=on_report,
        )
    )


def open_durable_sync_session(
    path: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile | None = None,
    tools: Mapping[str, ToolRegistration] | None = None,
    selection: DurableRunSelection | None = None,
    restart_limit: object = 5,
    agent: AgentSource | None = None,
    settings: SettingsSource = None,
    expected_binding: tuple[str | None, int | None] | None = None,
    _require_bound_tools: bool = False,
    _require_projection: bool = False,
    _switch_model: ModelSwitch = "no",
    _history_agent: AgentSource | None = None,
    **unsupported: object,
) -> DurableSyncSession:
    """Open one exact existing store, as ``open_durable_product_session``.

    Opening never dispatches; the store may have been written by the async
    SDK, ``pipy durable`` or ``pipy durable tui``.
    """
    return _open(
        lambda: open_durable_product_session(
            path,
            workspace=workspace,
            profile=profile,
            tools=tools,
            selection=selection,
            restart_limit=restart_limit,
            agent=agent,
            settings=settings,
            expected_binding=expected_binding,
            _require_bound_tools=_require_bound_tools,
            _require_projection=_require_projection,
            _switch_model=_switch_model,
            _history_agent=_history_agent,
            **unsupported,
        )
    )


def open_reporting_sync_session(
    on_report: OnReport | None, path: Path, **options: Any
) -> DurableSyncSession:
    """``open_durable_sync_session`` whose Session reports to ``on_report``
    (host-only, as ``open_reporting_product_session``)."""
    return _open(lambda: open_reporting_product_session(on_report, path, **options))


__all__ = [
    "DurableSyncSession",
    "create_durable_sync_session",
    "create_memory_sync_session",
    "open_durable_sync_session",
    "open_reporting_sync_session",
]
