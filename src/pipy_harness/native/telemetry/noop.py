"""Stateless capabilities; no inputs are inspected or retained."""

from __future__ import annotations

from dataclasses import dataclass

from .metrics import HistogramOptions, InstrumentOptions, TelemetryMetrics
from .types import (
    OK_STATUS,
    SpanAttributes,
    SpanLink,
    SpanOptions,
    SpanStatus,
    TelemetryCarrier,
    TelemetryContext,
    TelemetryPropagation,
)


class _NoopInstrument:
    __slots__ = ()

    def add(self, value: float, attributes: SpanAttributes | None = None) -> None:
        pass

    def record(
        self,
        value: float,
        attributes: SpanAttributes | None = None,
        context: TelemetryContext | None = None,
    ) -> None:
        pass


_INSTRUMENT = _NoopInstrument()


class _NoopMetrics:
    __slots__ = ()

    def counter(
        self, name: str, options: InstrumentOptions | None = None
    ) -> _NoopInstrument:
        return _INSTRUMENT

    def up_down_counter(
        self, name: str, options: InstrumentOptions | None = None
    ) -> _NoopInstrument:
        return _INSTRUMENT

    def histogram(
        self, name: str, options: HistogramOptions | None = None
    ) -> _NoopInstrument:
        return _INSTRUMENT


class _NoopPropagation:
    __slots__ = ()

    def inject(self, context: TelemetryContext) -> None:
        return None

    def extract(self, carrier: TelemetryCarrier | None) -> InertSpan:
        return NOOP_TELEMETRY_CONTEXT


@dataclass(frozen=True, slots=True)
class InertSpan:
    metrics: TelemetryMetrics
    propagation: TelemetryPropagation

    def start_span(self, options: SpanOptions) -> InertSpan:
        return self

    def set_attributes(self, attributes: SpanAttributes) -> None:
        pass

    def add_link(self, link: SpanLink) -> None:
        pass

    def add_event(self, name: str, attributes: SpanAttributes | None = None) -> None:
        pass

    def set_status(self, status: SpanStatus) -> None:
        pass

    def end(self, default_status: SpanStatus = OK_STATUS) -> None:
        pass


NOOP_TELEMETRY_METRICS = _NoopMetrics()
NOOP_TELEMETRY_PROPAGATION = _NoopPropagation()
NOOP_TELEMETRY_CONTEXT = InertSpan(NOOP_TELEMETRY_METRICS, NOOP_TELEMETRY_PROPAGATION)
