"""The vendor-neutral span and propagation contract. Parents are always explicit."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Coroutine, Generator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar, cast, overload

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


_UNSET = object()


def _peek_exception(done: asyncio.Future[object]) -> BaseException | None:
    # Future.exception() marks a failure retrieved, which would silence asyncio's
    # report for work nobody awaits; read the stored exception where possible.
    error = getattr(done, "_exception", _UNSET)
    if error is _UNSET:
        return done.exception()
    return error if isinstance(error, BaseException) else None


def _close(awaitable: object) -> None:
    close = getattr(awaitable, "close", None)
    if callable(close):
        close()


class _SpanJoin(Coroutine[Any, Any, T]):
    """Awaits the callback's result and ends its span with the outcome.

    A coroutine object of its own, so a Task runs it directly: a throw or close
    that arrives before the first step still ends the span, where an
    ``async def`` wrapper would skip its body. An asyncio Future also ends the
    span when it settles, whether or not anyone awaits this join.
    """

    def __init__(self, span: TelemetrySpan, awaitable: Awaitable[T]) -> None:
        self._span = span
        self._awaitable = awaitable
        self._iterator: Generator[Any, Any, T] | None = None
        self._finished = False
        self._ended = False
        if isinstance(awaitable, asyncio.Future):
            if awaitable.done():
                self._observe(awaitable)
            else:
                awaitable.add_done_callback(self._observe)

    def __await__(self) -> Generator[Any, Any, T]:
        return self

    def __iter__(self) -> _SpanJoin[T]:
        return self

    def __next__(self) -> Any:
        return self.send(None)

    def _end(self, status: SpanStatus) -> None:
        if not self._ended:
            self._ended = True
            self._span.end(status)

    def _observe(self, done: asyncio.Future[T]) -> None:
        if done.cancelled():
            # Reading a cancelled Task's exception can consume its cancellation.
            self._end(SpanStatus("error", "CancelledError"))
        else:
            error = _peek_exception(cast("asyncio.Future[object]", done))
            self._end(_error_status(error) if error is not None else OK_STATUS)

    def _complete(self, error: BaseException | None) -> None:
        self._finished = True
        awaitable = self._awaitable
        if isinstance(awaitable, asyncio.Future):
            # A Future's span follows the Future. Settle it now if the join saw
            # the outcome before the done callback ran.
            if awaitable.done():
                self._observe(awaitable)
            return
        self._end(_error_status(error) if error is not None else OK_STATUS)

    def _step(self, advance: Callable[[], Any]) -> Any:
        try:
            return advance()
        except StopIteration:
            self._complete(None)
            raise
        except BaseException as exc:
            self._complete(exc)
            raise

    def _close_result(self) -> None:
        if isinstance(self._awaitable, asyncio.Future):
            return  # A Future result finishes on its own; the join never closes it.
        _close(self._awaitable if self._iterator is None else self._iterator)

    def _begin(self) -> Generator[Any, Any, T]:
        awaitable = self._awaitable
        if inspect.isgenerator(awaitable):
            # A generator-based coroutine (types.coroutine) is its own iterator.
            return cast("Generator[Any, Any, T]", awaitable)
        return awaitable.__await__()

    def send(self, value: Any) -> Any:
        if self._finished:
            raise RuntimeError("cannot reuse already awaited coroutine")
        iterator = self._iterator
        if iterator is None:
            try:
                iterator = self._iterator = self._begin()
            except StopIteration as stop:
                # Setup is not completion: await raises here, as for a generator.
                error = RuntimeError("__await__() raised StopIteration")
                self._complete(error)
                raise error from stop
            except BaseException as exc:
                self._complete(exc)
                raise
        if value is None:
            return self._step(lambda: next(iterator))
        return self._step(lambda: iterator.send(value))

    def throw(self, typ: Any, val: Any = None, tb: Any = None) -> Any:
        exc = typ if isinstance(typ, BaseException) else typ() if val is None else val
        if tb is not None:
            exc = exc.with_traceback(tb)
        if self._finished:
            raise exc
        awaitable = self._awaitable
        if self._iterator is None:
            if isinstance(awaitable, asyncio.Future) and isinstance(
                exc, asyncio.CancelledError
            ):
                # As awaiting the Future directly would: cancel it now and join
                # whatever the work does with that cancellation.
                awaitable.cancel(exc.args[0] if exc.args else None)
                return self.send(None)
            self._finished = True
            try:
                self._close_result()
            except BaseException:  # noqa: BLE001 - the thrown exception wins; cleanup's stays its context
                self._complete(exc)
                raise exc  # noqa: B904
            self._complete(exc)
            raise exc
        thrower = getattr(self._iterator, "throw", None)
        if thrower is None:
            self._complete(exc)
            raise exc
        return self._step(lambda: thrower(exc))

    def close(self) -> None:
        """Close the result (never cancelling a Future), then end the span.

        A started coroutine's cleanup runs first, so its events and an explicit
        status are recorded; the span ends even if that cleanup raises.
        """
        if self._finished:
            return
        self._finished = True
        try:
            self._close_result()
        except BaseException as exc:
            self._complete(exc)
            raise
        self._complete(GeneratorExit())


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
    if inspect.isawaitable(value):
        return _SpanJoin(span, value)
    span.end()
    return value
