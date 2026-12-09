"""In-memory adapter. All mutable recorder state shares the recorder's lock."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import Lock
from uuid import uuid4

from .metrics import (
    HistogramOptions,
    InstrumentOptions,
    TelemetryCounter,
    TelemetryHistogram,
)
from .noop import InertSpan
from .types import (
    OK_STATUS,
    AttributeValue,
    SpanAttributes,
    SpanLink,
    SpanOptions,
    SpanStatus,
    TelemetryCarrier,
    TelemetryContext,
    TelemetrySpan,
)


def _attributes(attributes: SpanAttributes | None) -> dict[str, AttributeValue]:
    return {k: v for k, v in (attributes or {}).items() if v is not None}


@dataclass
class RecordedEvent:
    name: str
    attributes: dict[str, AttributeValue]


@dataclass
class RecordedLink:
    context: TelemetryCarrier
    attributes: dict[str, AttributeValue]


@dataclass
class RecordedSpan:
    id: int
    name: str
    context: TelemetryCarrier
    parent_id: int | None
    parent_context: TelemetryCarrier | None
    start_attributes: dict[str, AttributeValue]
    end_attributes: dict[str, AttributeValue]
    links: list[RecordedLink]
    events: list[RecordedEvent] = field(default_factory=list)
    status: SpanStatus = OK_STATUS
    settled: bool = False
    end_sequence: int | None = None

    @property
    def attributes(self) -> dict[str, AttributeValue]:
        return self.start_attributes | self.end_attributes


@dataclass
class RecordedMeasurement:
    kind: str
    name: str
    description: str | None
    unit: str | None
    boundaries: tuple[float, ...] | None
    value: float
    attributes: dict[str, AttributeValue]
    context: TelemetryCarrier | None


@dataclass(frozen=True)
class _Identity:
    scope: str
    span: str
    trace: str

    def carrier(self) -> TelemetryCarrier:
        return {
            "pi-memory-scope": self.scope,
            "pi-memory-span": self.span,
            "pi-memory-trace": self.trace,
        }


class _Parent:
    def __init__(self, owner: InMemoryTelemetryContext, identity: _Identity):
        self._owner = owner
        self._identity = identity

    @property
    def metrics(self) -> InMemoryTelemetryContext:
        return self._owner

    @property
    def propagation(self) -> InMemoryTelemetryContext:
        return self._owner

    def start_span(self, options: SpanOptions) -> TelemetrySpan:
        start = _Start.read(options)
        with self._owner._lock:
            return self._owner._start(start, self._identity)


class _Span(_Parent):
    def __init__(
        self, owner: InMemoryTelemetryContext, identity: _Identity, record: RecordedSpan
    ):
        super().__init__(owner, identity)
        self._record = record
        self._explicit_status = False

    # Caller mappings are read outside the lock, since reading one may call back
    # into the recorder and the lock is not re-entrant, and only while the span
    # is open: a settled span ignores the call without touching its arguments.
    # Settlement is checked again under the lock before anything is recorded.
    def _settled(self) -> bool:
        with self._owner._lock:
            return self._record.settled

    def start_span(self, options: SpanOptions) -> TelemetrySpan:
        if self._settled():
            return self._owner._inert
        start = _Start.read(options)
        with self._owner._lock:
            if self._record.settled:
                return self._owner._inert
            return self._owner._start(start, self._identity)

    def set_attributes(self, attributes: SpanAttributes) -> None:
        if self._settled():
            return
        values = _attributes(attributes)
        with self._owner._lock:
            if not self._record.settled:
                self._record.end_attributes.update(values)

    def add_link(self, link: SpanLink) -> None:
        if self._settled():
            return
        recorded = _link(link)
        with self._owner._lock:
            if not self._record.settled and recorded:
                self._record.links.append(recorded)

    def add_event(self, name: str, attributes: SpanAttributes | None = None) -> None:
        if self._settled():
            return
        event = RecordedEvent(name, _attributes(attributes))
        with self._owner._lock:
            if not self._record.settled:
                self._record.events.append(event)

    def set_status(self, status: SpanStatus) -> None:
        with self._owner._lock:
            if not self._record.settled:
                self._record.status = status
                self._explicit_status = True

    def end(self, default_status: SpanStatus = OK_STATUS) -> None:
        with self._owner._lock:
            if self._record.settled:
                return
            if not self._explicit_status:
                self._record.status = default_status
            self._record.settled = True
            self._owner._end_sequence += 1
            self._record.end_sequence = self._owner._end_sequence


def _carrier(context: TelemetryContext | None) -> TelemetryCarrier | None:
    return context._identity.carrier() if isinstance(context, _Parent) else None


def _link(link: SpanLink) -> RecordedLink | None:
    carrier = _carrier(link.context)
    return (
        RecordedLink(carrier, _attributes(link.attributes))
        if carrier is not None
        else None
    )


@dataclass(frozen=True)
class _Start:
    """A span's options, read from the caller's mappings outside the lock."""

    name: str
    attributes: dict[str, AttributeValue]
    links: list[RecordedLink]

    @classmethod
    def read(cls, options: SpanOptions) -> _Start:
        return cls(
            options.name,
            _attributes(options.attributes),
            [recorded for link in options.links if (recorded := _link(link))],
        )


@dataclass(frozen=True)
class _Instrument:
    owner: InMemoryTelemetryContext
    kind: str
    name: str
    options: InstrumentOptions

    def add(self, value: float, attributes: SpanAttributes | None = None) -> None:
        self.record(value, attributes)

    def record(
        self,
        value: float,
        attributes: SpanAttributes | None = None,
        context: TelemetryContext | None = None,
    ) -> None:
        sample = RecordedMeasurement(
            self.kind,
            self.name,
            self.options.description,
            self.options.unit,
            self.options.boundaries
            if self.kind == "histogram" and isinstance(self.options, HistogramOptions)
            else None,
            value,
            _attributes(attributes),
            _carrier(context),
        )
        with self.owner._lock:
            self.owner._measurements.append(sample)


class InMemoryTelemetryContext:
    def __init__(self) -> None:
        self._lock = Lock()
        self._scope = str(uuid4())
        self._spans: dict[str, RecordedSpan] = {}
        self._measurements: list[RecordedMeasurement] = []
        self._end_sequence = 0
        self._inert = InertSpan(self, self)

    @property
    def metrics(self) -> InMemoryTelemetryContext:
        return self

    @property
    def propagation(self) -> InMemoryTelemetryContext:
        return self

    def start_span(self, options: SpanOptions) -> TelemetrySpan:
        start = _Start.read(options)
        with self._lock:
            return self._start(start, None)

    def _start(self, start: _Start, parent: _Identity | None) -> _Span:
        serial = len(self._spans) + 1
        identity = _Identity(
            self._scope,
            str(serial),
            parent.trace if parent else f"{self._scope}:{serial}",
        )
        local = (
            self._spans.get(parent.span)
            if parent and parent.scope == self._scope
            else None
        )
        record = RecordedSpan(
            serial,
            start.name,
            identity.carrier(),
            local.id if local else None,
            parent.carrier() if parent else None,
            start.attributes,
            {},
            start.links,
        )
        self._spans[identity.span] = record
        return _Span(self, identity, record)

    def inject(self, context: TelemetryContext) -> TelemetryCarrier | None:
        return _carrier(context)

    def extract(self, carrier: TelemetryCarrier | None) -> TelemetryContext:
        if carrier is None:
            return self
        scope, span, trace = (
            carrier.get(key)
            for key in ("pi-memory-scope", "pi-memory-span", "pi-memory-trace")
        )
        if isinstance(scope, str) and isinstance(span, str) and isinstance(trace, str):
            return _Parent(self, _Identity(scope, span, trace))
        return self

    def counter(
        self, name: str, options: InstrumentOptions | None = None
    ) -> TelemetryCounter:
        return _Instrument(self, "counter", name, options or InstrumentOptions())

    def up_down_counter(
        self, name: str, options: InstrumentOptions | None = None
    ) -> TelemetryCounter:
        return _Instrument(self, "upDownCounter", name, options or InstrumentOptions())

    def histogram(
        self, name: str, options: HistogramOptions | None = None
    ) -> TelemetryHistogram:
        return _Instrument(self, "histogram", name, options or HistogramOptions())

    def get_spans(self) -> list[RecordedSpan]:
        """Detached snapshots in start order, including spans still open."""
        with self._lock:
            return deepcopy(list(self._spans.values()))

    def get_metrics(self) -> list[RecordedMeasurement]:
        with self._lock:
            return deepcopy(self._measurements)
