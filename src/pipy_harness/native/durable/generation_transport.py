"""One off-line provider attempt whose real worker lifetime belongs to its phase."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import math
import random
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ParamSpec, Protocol, TypeVar

from pipy_harness.exit_signals import TerminationExit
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
from pipy_harness.native.http import RESPONSE_OPENED
from pipy_harness.native.models import ProviderRequest, ProviderResult
from pipy_harness.native.provider import ProviderPort
from pipy_harness.status import HarnessStatus

from .records import safe_integer
from .scheduler import TaskContext

if TYPE_CHECKING:
    from .provider_checkpoint import PreparedProviderSettings

P = ParamSpec("P")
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


# Called on the provider thread with each text or thinking delta; never waits.
PartialSink = Callable[[str, str], None]


class _PrivateEvents:
    def __init__(self, save: PartialSink | None, loop: asyncio.AbstractEventLoop):
        self.save, self.loop = save, loop

    def emit(self, event: AgentEvent) -> None:
        if self.save and isinstance(
            event, (AssistantTextDelta, AssistantReasoningDelta)
        ):
            kind = "text" if isinstance(event, AssistantTextDelta) else "thinking"
            # The throttle commits on the phase loop (DE26); a late delta goes
            # through the same invocation fence as the final receipt.
            self.save(kind, event.delta.value)


def _no_reissue() -> None:
    raise RuntimeError("Each durable dispatch has one transport allowance")


# The families whose pi-ai adapter wraps its request in ``retryProviderRequest``
# (``ai/src/utils/provider-retry.ts`` at the 1.5.0 pin ``f9a26365``): the
# OpenAI completions (Cloudflare Workers AI chat too), Responses, Azure,
# Anthropic and Google adapters. Mistral, Bedrock and the faux provider pass
# no ``maxRetries``; Codex has its own loop (a documented limit, DE45c-R5).
INNER_RETRY_FAMILIES = frozenset(
    {
        "openai-completions",
        "openai-responses",
        "azure-openai-responses",
        "anthropic-messages",
        "google-generative-ai",
        "google-vertex",
        "cloudflare-workers-ai",
    }
)
DEFAULT_MAX_RETRY_DELAY_MS = 60_000


def inner_retry_delay_ms(
    result: ProviderResult | None,
    retry_index: int,
    max_retry_delay_ms: float,
    draw: Callable[[], float] = random.random,
) -> float | None:
    """Pi ``retryProviderRequest``'s wait before retry ``retry_index`` (from
    0) of a failed request, or ``None`` when it is not retried.

    Retried are a response with status 408, 409, 429 or 5xx and a network
    failure without a status (pipy's ``retryable`` transport flag; Pi's SDK
    connection error) before the response opened; a failure after it is
    Pi's broken stream, which pi-ai does not retry. A server-requested wait (``retry_after_seconds``)
    above ``max_retry_delay_ms`` (``0``: no limit) is not waited for;
    otherwise ``min(0.5 * 2^i, 8)`` seconds less up to a quarter of jitter.
    """

    if result is None or result.status is not HarnessStatus.FAILED:
        return None
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    if (
        metadata.get(RESPONSE_OPENED) is True
        or metadata.get("provider_event_received") is True
    ):
        # The response had opened: pi-ai's request retry is over by then.
        return None
    status = metadata.get("http_status")
    if type(status) is int:
        if status not in (408, 409, 429) and status < 500:
            return None
    elif metadata.get("retryable") is not True:
        return None
    requested = metadata.get("retry_after_seconds")
    if isinstance(requested, int | float) and not isinstance(requested, bool):
        if math.isfinite(requested):
            delay = max(0.0, float(requested) * 1000)
            return None if 0 < max_retry_delay_ms < delay else delay
    # 0.5 * 2^4 already reaches the 8-second cap; a larger exponent only
    # risks a float overflow on a long budget.
    return float(min(0.5 * 2 ** min(retry_index, 4), 8) * 1000 * (1 - draw() * 0.25))


def _inner_retries(
    request: ProviderRequest, settings: PreparedProviderSettings | None
) -> tuple[int, float]:
    """The frozen ``stream.maxRetries`` and ``maxRetryDelayMs`` of a
    request whose family retries inside one attempt; ``(0, …)`` otherwise."""

    if settings is None or settings.to_tree()["api"] not in INNER_RETRY_FAMILIES:
        return 0, DEFAULT_MAX_RETRY_DELAY_MS
    stream: dict[str, Any] = settings.stream
    limit = stream.get("max_retry_delay_ms", DEFAULT_MAX_RETRY_DELAY_MS)
    return int(stream.get("max_retries", 0)), float(limit)


async def execute_provider(
    provider: ProviderPort,
    request: ProviderRequest,
    context: TaskContext,
    save: PartialSink | None = None,
    settings: PreparedProviderSettings | None = None,
) -> tuple[ProviderTurnOutcome, tuple[TextContent | ThinkingContent, ...]]:
    """One durable attempt: one transport call, then, for a family pi-ai
    retries inside the request, up to the frozen ``stream.maxRetries`` more
    while a call fails retryably before anything streamed (Pi
    ``retryProviderRequest``). The retries are not stored; an abort during
    the wait ends the attempt with the last result (DE45c-R5)."""

    retries, max_delay_ms = _inner_retries(request, settings)
    retry_index = 0
    while True:
        streamed = threading.Event()

        def sink(kind: str, delta: str, streamed: threading.Event = streamed) -> None:
            streamed.set()
            if save is not None:
                save(kind, delta)

        outcome, blocks = await _execute_once(provider, request, context, sink)
        result = outcome.result
        # pi-ai retries the request until its response arrives, never a
        # stream that has begun: anything received keeps the failure.
        if (
            retry_index >= retries
            or streamed.is_set()
            or blocks
            or (result is not None and (result.content_blocks or result.tool_calls))
        ):
            return outcome, blocks
        delay = inner_retry_delay_ms(result, retry_index, max_delay_ms)
        if delay is None or context.signal.cancelled:
            return outcome, blocks
        try:
            await asyncio.wait_for(context.signal.wait(), delay / 1000)
            return outcome, blocks
        except TimeoutError:
            # An abort racing the deadline still ends the attempt.
            if context.signal.cancelled:
                return outcome, blocks
            retry_index += 1


async def _execute_once(
    provider: ProviderPort,
    request: ProviderRequest,
    context: TaskContext,
    save: PartialSink | None,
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


EXIT_CHARACTERS = 1000


class WorkerExit(RuntimeError):
    """Code on a worker thread called ``sys.exit()``."""


def contained(run: Callable[P, T]) -> Callable[P, T]:
    """``run`` with a ``SystemExit`` (``argparse`` raises one) or
    ``KeyboardInterrupt`` as an ordinary error. asyncio lets both end the
    loop that awaits the worker, and everything on it then hangs."""

    @functools.wraps(run)
    def call(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return run(*args, **kwargs)
        except (SystemExit, KeyboardInterrupt) as error:
            raise WorkerExit(exit_text(error)) from error

    return call


def contained_hooks(
    hooks: Iterable[Callable[..., Any]],
) -> list[Callable[..., Any]]:
    """``hooks`` with a ``sys.exit()`` of each, also of a coroutine function,
    as that hook's error: their dispatch keeps what the others did and runs
    the rest. Ctrl+C and a termination signal still end the dispatch."""
    return [_contained_hook(hook) for hook in hooks]


def _contained_hook(hook: Callable[..., Any]) -> Callable[..., Any]:

    async def finish(result: Any) -> Any:
        try:
            return await result
        except TerminationExit:
            raise
        except SystemExit as error:
            raise WorkerExit(exit_text(error)) from error

    @functools.wraps(hook)
    def call(*args: Any, **kwargs: Any) -> Any:
        try:
            result = hook(*args, **kwargs)
        except TerminationExit:
            raise
        except SystemExit as error:
            raise WorkerExit(exit_text(error)) from error
        return finish(result) if inspect.isawaitable(result) else result

    return call


def exit_text(error: BaseException) -> str:
    return f"The code ended with {type(error).__name__}: {error}"[:EXIT_CHARACTERS]


async def host_thread(run: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """``asyncio.to_thread`` for extension code (:func:`contained`)."""
    return await asyncio.to_thread(contained(run), *args, **kwargs)


async def owned_call(run: Callable[[], T], *, own_thread: bool = False) -> T:
    """A phase cannot leave its real off-host work behind on cancellation.
    ``own_thread``: ``run`` gets a thread of its own instead of one of the
    loop's default executor, which the session's commits share; a tool
    that blocks until it is cancelled must not take the thread the commit
    publishing that cancel needs (DE38b5 review round 2)."""
    run = contained(run)
    work = asyncio.create_task(
        _on_own_thread(run) if own_thread else asyncio.to_thread(run)
    )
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


async def _on_own_thread(run: Callable[[], T]) -> T:
    """``run`` on a new thread, in a copy of the caller's context (as
    ``asyncio.to_thread``); its result or error settles on the loop."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[T] = loop.create_future()
    context = contextvars.copy_context()

    def settle(value: Any, error: BaseException | None) -> None:
        if done.done():
            return
        if error is not None:
            done.set_exception(error)
        else:
            done.set_result(value)

    def body() -> None:
        try:
            outcome: tuple[Any, BaseException | None] = (context.run(run), None)
        except BaseException as error:  # noqa: BLE001 - handed to the awaiting task
            outcome = (None, error)
        try:
            loop.call_soon_threadsafe(settle, *outcome)
        except RuntimeError:
            pass  # the loop is closed: nobody waits any more

    threading.Thread(target=body, name="pipy-tool", daemon=True).start()
    return await done
