"""Schema values use Pi's JSON keys. Validation runs on detached recordings."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Literal, NotRequired, TypedDict, TypeVar, overload

from .memory import RecordedMeasurement, RecordedSpan
from .types import (
    AttributeValue,
    SpanAttributes,
    SpanOptions,
    TelemetryContext,
    TelemetrySpan,
    run_span,
)


class AttributeDefinition(TypedDict):
    type: Literal["number", "string", "boolean", "number[]", "string[]", "boolean[]"]
    description: str
    required: NotRequired[bool]
    values: NotRequired[list[str | float | bool]]
    elementValues: NotRequired[list[str | float | bool]]
    examples: NotRequired[list[object]]
    sensitive: NotRequired[bool]
    cardinality: NotRequired[Literal["low", "high"]]


class EventDefinition(TypedDict):
    description: str
    attributes: dict[str, AttributeDefinition]


class SpanDefinition(TypedDict):
    description: str
    parents: dict[str, object]
    startAttributes: dict[str, AttributeDefinition]
    endAttributes: dict[str, AttributeDefinition]
    events: NotRequired[dict[str, EventDefinition]]
    status: dict[str, str]


class MetricDefinition(TypedDict):
    kind: Literal["counter", "upDownCounter", "histogram"]
    description: str
    attributes: dict[str, AttributeDefinition]
    unit: NotRequired[str]
    boundaries: NotRequired[list[float]]


class TelemetrySchema(TypedDict):
    version: int
    spans: dict[str, SpanDefinition]
    metrics: NotRequired[dict[str, MetricDefinition]]


def _matches(value: AttributeValue, spec: AttributeDefinition) -> bool:
    kind = spec["type"]
    items: tuple[object, ...]
    if kind.endswith("[]"):
        if not isinstance(value, tuple):
            return False
        items = value
        kind_name = kind[:-2]
        allowed = spec.get("elementValues")
    else:
        items = (value,)
        kind_name = kind
        allowed = spec.get("values")
    return all(
        _is_kind(item, kind_name) and (allowed is None or item in allowed)
        for item in items
    )


def _is_kind(item: object, kind: str) -> bool:
    # Subclasses such as StrEnum members are values of their base type; a bool
    # is an int subclass but never a number here.
    if kind == "boolean":
        return isinstance(item, bool)
    if kind == "number":
        return isinstance(item, int | float) and not isinstance(item, bool)
    return kind == "string" and isinstance(item, str)


def _check(
    attributes: Mapping[str, AttributeValue],
    definitions: Mapping[str, AttributeDefinition],
    site: str,
) -> None:
    for name, definition in definitions.items():
        if definition.get("required") and name not in attributes:
            raise ValueError(f"{site}: missing {name}")
    for name, value in attributes.items():
        if name not in definitions or not _matches(value, definitions[name]):
            raise ValueError(f"{site}: invalid attribute {name}")


def _check_span(schema: TelemetrySchema, span: RecordedSpan) -> None:
    spec = schema["spans"].get(span.name)
    if spec is None:
        raise ValueError(f"Unknown span {span.name}")
    _check(span.start_attributes, spec["startAttributes"], span.name)
    _check(span.end_attributes, spec["endAttributes"], span.name)
    for event in span.events:
        event_spec = spec.get("events", {}).get(event.name)
        if event_spec is None:
            raise ValueError(f"{span.name}: unknown event {event.name}")
        _check(event.attributes, event_spec["attributes"], event.name)


def validate_recording(
    schema: TelemetrySchema,
    spans: Sequence[RecordedSpan],
    measurements: Sequence[RecordedMeasurement],
) -> None:
    """Raise ValueError at the first unknown name, kind, missing or invalid attribute."""
    for span in spans:
        _check_span(schema, span)
    for sample in measurements:
        spec = schema.get("metrics", {}).get(sample.name)
        if spec is None or spec["kind"] != sample.kind:
            raise ValueError(f"Unknown {sample.kind} {sample.name}")
        for key in sample.attributes:
            if "id" in re.split(r"[._-]", key.casefold()):
                raise ValueError(f"{sample.name}: ID-bearing metric attribute {key}")
        _check(sample.attributes, spec["attributes"], sample.name)


T = TypeVar("T")


class TypedSpanStarter:
    def __init__(self, parent: TelemetryContext, names: frozenset[str]):
        self._parent = parent
        self._names = names

    @overload
    def __call__(
        self,
        name: str,
        attributes: SpanAttributes,
        callback: Callable[[TelemetrySpan, TypedSpanStarter], Awaitable[T]],
    ) -> Awaitable[T]: ...
    @overload
    def __call__(
        self,
        name: str,
        attributes: SpanAttributes,
        callback: Callable[[TelemetrySpan, TypedSpanStarter], T],
    ) -> T: ...

    def __call__(
        self,
        name: str,
        attributes: SpanAttributes,
        callback: Callable[[TelemetrySpan, TypedSpanStarter], T],
    ) -> T | Awaitable[object]:
        if name not in self._names:
            raise ValueError(f"Unknown span {name}")

        def invoke(span: TelemetrySpan) -> T:
            return callback(span, TypedSpanStarter(span, self._names))

        return run_span(self._parent, SpanOptions(name, attributes), invoke)


def create_typed_span_starter(
    context: TelemetryContext, schemas: Sequence[TelemetrySchema]
) -> TypedSpanStarter:
    names: set[str] = set()
    for schema in schemas:
        overlap = names.intersection(schema["spans"])
        if overlap:
            raise ValueError(f"Duplicate span names: {sorted(overlap)}")
        names.update(schema["spans"])
    return TypedSpanStarter(context, frozenset(names))
