"""One off-line provider attempt whose real worker lifetime belongs to its phase."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from pipy_harness.native.agent.assistant_blocks import PartialAssistantContent
from pipy_harness.native.agent.content import TextContent, ThinkingContent
from pipy_harness.native.agent.events import (
    AgentEvent,
    AssistantReasoningDelta,
    AssistantTextDelta,
)
from pipy_harness.native.agent.provider_retry import ProviderManagedRetryPolicy
from pipy_harness.native.agent.provider_turn import (
    ProviderTurnExecutor,
    ProviderTurnInterruption,
    ProviderTurnOutcome,
)
from pipy_harness.native.models import ProviderRequest, ProviderResult
from pipy_harness.native.provider import ProviderPort

from .records import safe_integer
from .scheduler import TaskContext

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class DeferredResponse:
    handle: str
    poll_after_ms: int = 5000

    def __post_init__(self) -> None:
        if (
            type(self.handle) is not str
            or not self.handle
            or safe_integer(self.poll_after_ms, positive=False) < 0
        ):
            raise ValueError("Invalid deferred response")


class DeferredProvider(Protocol):
    """Host capability for one durable provider/endpoint and handle namespace."""

    @property
    def binding(self) -> str: ...

    async def start(
        self, provider: ProviderPort, request: ProviderRequest, context: TaskContext
    ) -> DeferredResponse | ProviderResult: ...

    async def poll(
        self,
        provider: ProviderPort,
        request: ProviderRequest,
        handle: str,
        context: TaskContext,
    ) -> DeferredResponse | ProviderResult: ...

    async def cancel(
        self, provider: ProviderPort, handle: str, context: TaskContext
    ) -> None: ...


PartialSink = Callable[[str, str], Coroutine[Any, Any, None]]


class _PrivateEvents:
    def __init__(self, save: PartialSink | None, loop: asyncio.AbstractEventLoop):
        self.save, self.loop = save, loop

    def emit(self, event: AgentEvent) -> None:
        if self.save and isinstance(
            event, (AssistantTextDelta, AssistantReasoningDelta)
        ):
            kind = "text" if isinstance(event, AssistantTextDelta) else "thinking"
            # Backpressure includes durable adoption. A late delta goes through
            # the same invocation fence as the final receipt.
            asyncio.run_coroutine_threadsafe(
                self.save(kind, event.delta.value), self.loop
            ).result()


def _no_reissue() -> None:
    raise RuntimeError("Each durable dispatch has one transport allowance")


async def execute_provider(
    provider: ProviderPort,
    request: ProviderRequest,
    context: TaskContext,
    save: PartialSink | None = None,
) -> tuple[ProviderTurnOutcome, tuple[TextContent | ThinkingContent, ...]]:
    loop = asyncio.get_running_loop()

    def run() -> tuple[ProviderTurnOutcome, tuple[TextContent | ThinkingContent, ...]]:
        # Only this wrapper thread reads/writes workers. Its completion is the
        # handoff after all actual provider threads and their finalizers exit.
        workers: list[threading.Thread] = []

        def retain(**kwargs: Any) -> threading.Thread:
            worker = threading.Thread(**kwargs)
            workers.append(worker)
            return worker

        def wait(
            done: threading.Event, cancelled: threading.Event
        ) -> ProviderTurnInterruption:
            while not done.wait(0.01):
                if context.signal.cancelled:
                    return ProviderTurnInterruption.OPERATOR_ABORT
            return ProviderTurnInterruption.SETTLED

        buffered = PartialAssistantContent(
            _PrivateEvents(save, loop), request.provider_turn_index
        )
        executor = ProviderTurnExecutor(provider_thread_factory=retain)
        try:
            outcome = executor.complete(
                provider,
                request,
                buffered,
                turn_index=request.provider_turn_index,
                waiter=wait,
                # None selects a prepared provider's standalone retry loop.
                # The existing managed seam supplies its real (1, 1) bound.
                retry_policy=ProviderManagedRetryPolicy(1, 0, 0),
                before_reissue=_no_reissue,
            )
        finally:
            for worker in workers:
                # A failed start has no running thread; every successful start
                # is joined, even after executor cancellation/error/timeout.
                if worker.ident is not None:
                    worker.join()
        return outcome, buffered.blocks()

    return await owned_call(run)


async def owned_call(run: Callable[[], T]) -> T:
    """A phase cannot leave its real off-host work behind on cancellation."""
    work = asyncio.create_task(asyncio.to_thread(run))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        # Keep the physical operation joined without replacing the caller's
        # cancellation with a late error from its worker thread.
        joined = asyncio.gather(work, return_exceptions=True)
        while not joined.done():
            try:
                await asyncio.shield(joined)
            except asyncio.CancelledError:
                continue
        raise
