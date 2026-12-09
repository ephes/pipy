"""The vendor-neutral span and propagation contract. Parents are always explicit."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol, TypeVar, overload

if TYPE_CHECKING:
    from .metrics import TelemetryMetrics

AttributeValue = (
    str
    | int
    | float
    | bool
    | tuple[str, ...]
    | tuple[int | float, ...]
    | tuple[bool, ...]
)
SpanAttributes = Mapping[str, AttributeValue | None]
TelemetryCarrier = dict[str, str]


@dataclass(frozen=True)
class SpanStatus:
    status: Literal["ok", "error"]
    name: str | None = None
    message: str | None = None


OK_STATUS = SpanStatus("ok")


@dataclass(frozen=True)
class SpanLink:
    context: TelemetryContext
    attributes: SpanAttributes = field(default_factory=dict)


@dataclass(frozen=True)
class SpanOptions:
    name: str
    attributes: SpanAttributes = field(default_factory=dict)
    links: tuple[SpanLink, ...] = ()


class TelemetryPropagation(Protocol):
    def inject(self, context: TelemetryContext) -> TelemetryCarrier | None: ...
    def extract(self, carrier: TelemetryCarrier | None) -> TelemetryContext: ...


class TelemetryContext(Protocol):
    @property
    def metrics(self) -> TelemetryMetrics | None: ...
    @property
    def propagation(self) -> TelemetryPropagation | None: ...
    def start_span(self, options: SpanOptions) -> TelemetrySpan: ...


class TelemetrySpan(TelemetryContext, Protocol):
    def set_attributes(self, attributes: SpanAttributes) -> None: ...
    def add_link(self, link: SpanLink) -> None: ...
    def add_event(
        self, name: str, attributes: SpanAttributes | None = None
    ) -> None: ...
    def set_status(self, status: SpanStatus) -> None: ...
    def end(self, default_status: SpanStatus = OK_STATUS) -> None:
        """End once. Apply default_status only if no explicit status was set."""
        ...


T = TypeVar("T")


def _error_status(exc: BaseException) -> SpanStatus:
    try:
        message = str(exc)
    except BaseException:  # noqa: BLE001 - a broken exception formatter must preserve the work's exception
        message = None
    return SpanStatus("error", type(exc).__name__, message)


async def _await_span(span: TelemetrySpan, pending: Awaitable[T]) -> T:
    try:
        result = await pending
    except BaseException as exc:
        span.end(_error_status(exc))
        raise
    span.end()
    return result


def _observe_future(span: TelemetrySpan, pending: asyncio.Future[T]) -> Awaitable[T]:
    # Futures may settle independently, even before the consumer awaits the result.
    ended = False

    def finish(done: asyncio.Future[T]) -> None:
        nonlocal ended
        if ended:
            return
        ended = True
        if done.cancelled():
            # Reading a cancelled Task's exception can consume its cancellation.
            span.end(SpanStatus("error", "CancelledError"))
        else:
            error = done.exception()
            span.end(_error_status(error) if error is not None else OK_STATUS)

    if pending.done():
        finish(pending)
        return pending
    pending.add_done_callback(finish)

    async def join() -> T:
        try:
            return await pending
        finally:
            # Awaiting an already-done future can precede its scheduled callbacks.
            if pending.done():
                finish(pending)

    return join()


@overload
def run_span(
    context: TelemetryContext,
    options: SpanOptions,
    callback: Callable[[TelemetrySpan], Awaitable[T]],
) -> Awaitable[T]: ...
@overload
def run_span(
    context: TelemetryContext,
    options: SpanOptions,
    callback: Callable[[TelemetrySpan], T],
) -> T: ...


def run_span(
    context: TelemetryContext,
    options: SpanOptions,
    callback: Callable[[TelemetrySpan], T],
) -> T | Awaitable[object]:
    """Invoke callback immediately. Await an asynchronous result to join its span."""
    span = context.start_span(options)
    try:
        value = callback(span)
    except BaseException as exc:
        span.end(_error_status(exc))
        raise
    if isinstance(value, asyncio.Future):
        return _observe_future(span, value)
    if inspect.isawaitable(value):
        return _await_span(span, value)
    span.end()
    return value
