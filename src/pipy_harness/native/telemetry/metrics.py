"""Synchronous metric capabilities and instruments bound to a schema's metadata."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from .types import SpanAttributes, TelemetryContext

if TYPE_CHECKING:
    from .schema import MetricDefinition, TelemetrySchema


@dataclass(frozen=True)
class InstrumentOptions:
    description: str | None = None
    unit: str | None = None


@dataclass(frozen=True)
class HistogramOptions(InstrumentOptions):
    boundaries: tuple[float, ...] | None = None


class TelemetryCounter(Protocol):
    def add(self, value: float, attributes: SpanAttributes | None = None) -> None: ...


# Up-down counters additionally admit negative increments.
TelemetryUpDownCounter = TelemetryCounter


class TelemetryHistogram(Protocol):
    def record(
        self,
        value: float,
        attributes: SpanAttributes | None = None,
        context: TelemetryContext | None = None,
    ) -> None: ...


class TelemetryMetrics(Protocol):
    def counter(
        self, name: str, options: InstrumentOptions | None = None
    ) -> TelemetryCounter: ...
    def up_down_counter(
        self, name: str, options: InstrumentOptions | None = None
    ) -> TelemetryCounter: ...
    def histogram(
        self, name: str, options: HistogramOptions | None = None
    ) -> TelemetryHistogram: ...


class TypedMetrics:
    def __init__(self, metrics: TelemetryMetrics, schemas: Sequence[TelemetrySchema]):
        self._metrics = metrics
        self._definitions: dict[str, MetricDefinition] = {}
        for schema in schemas:
            for name, definition in schema.get("metrics", {}).items():
                if name in self._definitions:
                    raise ValueError(f"Duplicate metric {name}")
                self._definitions[name] = definition

    def _definition(self, name: str, kind: str) -> MetricDefinition:
        definition = self._definitions.get(name)
        if definition is None or definition["kind"] != kind:
            raise ValueError(f"No {kind} named {name}")
        return definition

    def counter(self, name: str) -> TelemetryCounter:
        spec = self._definition(name, "counter")
        return self._metrics.counter(
            name, InstrumentOptions(spec["description"], spec.get("unit"))
        )

    def up_down_counter(self, name: str) -> TelemetryUpDownCounter:
        spec = self._definition(name, "upDownCounter")
        return self._metrics.up_down_counter(
            name, InstrumentOptions(spec["description"], spec.get("unit"))
        )

    def histogram(self, name: str) -> TelemetryHistogram:
        spec = self._definition(name, "histogram")
        options = HistogramOptions(
            spec["description"],
            spec.get("unit"),
            tuple(spec["boundaries"]) if "boundaries" in spec else None,
        )
        return self._metrics.histogram(name, options)


def create_typed_metrics(
    metrics: TelemetryMetrics, schemas: Sequence[TelemetrySchema]
) -> TypedMetrics:
    return TypedMetrics(metrics, schemas)
