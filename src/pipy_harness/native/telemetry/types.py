"""The vendor-neutral span and propagation contract. Parents are always explicit."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Coroutine, Generator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar, overload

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


def _end_with(span: TelemetrySpan, error: BaseException | None) -> None:
    span.end(_error_status(error) if error is not None else OK_STATUS)


def _close(awaitable: object) -> None:
    close = getattr(awaitable, "close", None)
    if callable(close):
        close()


class _SpanJoin(Coroutine[Any, Any, T]):
    """Awaits the callback's result and ends its span with the outcome.

    A coroutine object of its own, so a Task runs it directly: a throw or close
    that arrives before the first step closes the result without running it and
    still ends the span, where an ``async def`` wrapper would skip its body.
    """

    def __init__(self, span: TelemetrySpan, awaitable: Awaitable[T]) -> None:
        self._span = span
        self._awaitable = awaitable
        self._iterator: Generator[Any, Any, T] | None = None
        self._settled = False

    def __await__(self) -> Generator[Any, Any, T]:
        return self

    def __iter__(self) -> _SpanJoin[T]:
        return self

    def __next__(self) -> Any:
        return self.send(None)

    def _finish(self, error: BaseException | None) -> None:
        if not self._settled:
            self._settled = True
            _end_with(self._span, error)

    def _step(self, advance: Callable[[], Any]) -> Any:
        try:
            return advance()
        except StopIteration:
            self._finish(None)
            raise
        except BaseException as exc:
            self._finish(exc)
            raise

    def send(self, value: Any) -> Any:
        if self._settled:
            raise RuntimeError("cannot reuse already awaited coroutine")
        if self._iterator is None:
            self._iterator = self._awaitable.__await__()
        iterator = self._iterator
        if value is None:
            return self._step(lambda: next(iterator))
        return self._step(lambda: iterator.send(value))

    def throw(self, typ: Any, val: Any = None, tb: Any = None) -> Any:
        exc = typ if isinstance(typ, BaseException) else typ() if val is None else val
        if tb is not None:
            exc = exc.with_traceback(tb)
        iterator = self._iterator
        if iterator is None or self._settled:
            _close(self._awaitable)
            self._finish(exc)
            raise exc
        thrower = getattr(iterator, "throw", None)
        if thrower is None:
            self._finish(exc)
            raise exc
        return self._step(lambda: thrower(exc))

    def close(self) -> None:
        if self._settled:
            return
        if self._iterator is None:
            _close(self._awaitable)
        else:
            _close(self._iterator)
        self._finish(GeneratorExit())


def _observe_future(
    span: TelemetrySpan, pending: asyncio.Future[T]
) -> asyncio.Future[T]:
    """Chain pending into a new Future that settles after the span ends.

    The span ends when the work settles, awaited or not. Cancelling the returned
    Future cancels the work. An exception the consumer never retrieves stays
    unretrieved on the returned Future, so asyncio still reports it.
    """
    joined: asyncio.Future[T] = pending.get_loop().create_future()

    def settle(done: asyncio.Future[T]) -> None:
        if done.cancelled():
            # Reading a cancelled Task's exception can consume its cancellation.
            span.end(SpanStatus("error", "CancelledError"))
            joined.cancel()
            return
        error = done.exception()
        _end_with(span, error)
        if joined.done():
            return
        if error is not None:
            joined.set_exception(error)
        else:
            joined.set_result(done.result())

    def forward_cancel(done: asyncio.Future[T]) -> None:
        if done.cancelled():
            pending.cancel()

    joined.add_done_callback(forward_cancel)
    if pending.done():
        settle(pending)
    else:
        pending.add_done_callback(settle)
    return joined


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
        return _SpanJoin(span, value)
    span.end()
    return value
