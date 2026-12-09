"""Runner-independent conformance checks for a host telemetry adapter.

Adapted from Pi telemetry 1.5.0 (MIT, tests/fixtures/durable/UPSTREAM-LICENSE.txt).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from .memory import RecordedEvent, RecordedMeasurement, RecordedSpan
from .metrics import HistogramOptions, InstrumentOptions
from .noop import NOOP_TELEMETRY_CONTEXT
from .types import (
    SpanLink,
    SpanOptions,
    SpanStatus,
    TelemetryContext,
    TelemetrySpan,
    run_span,
)


@dataclass(frozen=True)
class AdapterFixture:
    context: TelemetryContext
    get_spans: Callable[[], Sequence[RecordedSpan]] | None = None
    get_metrics: Callable[[], Sequence[RecordedMeasurement]] | None = None


def render_trace_tree(spans: Sequence[RecordedSpan]) -> str:
    """Trace names, local parentage and settlement order for assertion failures."""
    lines = []
    depths: dict[int, int] = {}
    for span in spans:
        depth = depths.get(span.parent_id, -1) + 1 if span.parent_id is not None else 0
        depths[span.id] = depth
        lines.append(f"{'  ' * depth}{span.name} [{span.id}, end={span.end_sequence}]")
    return "\n".join(lines)


def _capabilities(root: TelemetryContext, context: TelemetryContext) -> None:
    assert context.metrics is root.metrics
    assert context.propagation is root.propagation


async def _lifecycle(fixture: AdapterFixture) -> None:
    root = fixture.context
    result = object()
    calls = []
    gate = asyncio.get_running_loop().create_future()

    def work(span: TelemetrySpan) -> Awaitable[object]:
        calls.append(span)
        _capabilities(root, span)
        return gate

    parent = root.start_span(SpanOptions("parent"))
    pending = run_span(parent, SpanOptions("first"), work)
    try:
        assert len(calls) == 1
        assert run_span(parent, SpanOptions("second"), lambda _: result) is result
        if fixture.get_spans:
            records = fixture.get_spans()
            assert [r.name for r in records] == ["parent", "first", "second"], (
                render_trace_tree(records)
            )
            assert [r.settled for r in records] == [False, False, True]
            assert records[1].parent_id == records[2].parent_id == records[0].id
    finally:
        gate.set_result(result)
        assert await pending is result
    parent.end()
    if fixture.get_spans:
        records = fixture.get_spans()
        parent_end, first_end, second_end = (r.end_sequence for r in records)
        assert (
            parent_end is not None and first_end is not None and second_end is not None
        )
        assert second_end < first_end < parent_end, render_trace_tree(records)
        assert all(r.status == SpanStatus("ok") for r in records)
        assert len(calls) == 1


@contextmanager
def _raises_same(error: ValueError) -> Iterator[None]:
    try:
        yield
    except ValueError as caught:
        assert caught is error
    else:
        raise AssertionError("Lost callback exception")


async def _statuses(fixture: AdapterFixture) -> None:
    root = fixture.context
    error = ValueError("callback failed")
    explicit = SpanStatus("error", "Expected", "handled")

    def fail(_: TelemetrySpan) -> None:
        raise error

    async def reject(span: TelemetrySpan) -> None:
        await asyncio.sleep(0)
        fail(span)

    for name, status in (("default", None), ("override", SpanStatus("ok"))):

        def sync_failure(span: TelemetrySpan) -> None:
            if status is not None:
                span.set_status(explicit)
                span.set_status(status)
            fail(span)

        with _raises_same(error):
            run_span(root, SpanOptions("sync-" + name), sync_failure)

        def async_failure(span: TelemetrySpan) -> Awaitable[None]:
            if status is not None:
                span.set_status(explicit)
            return reject(span)

        with _raises_same(error):
            await run_span(root, SpanOptions("async-" + name), async_failure)

    run_span(root, SpanOptions("handled"), lambda span: span.set_status(explicit))
    if fixture.get_spans:
        default = SpanStatus("error", "ValueError", "callback failed")
        assert [s.status for s in fixture.get_spans()] == [
            default,
            default,
            SpanStatus("ok"),
            explicit,
            explicit,
        ]
        assert all(s.settled for s in fixture.get_spans())


def _recording(fixture: AdapterFixture) -> None:
    root = fixture.context
    target = run_span(root, SpanOptions("target"), lambda s: s)
    tags = {"reason": ("initial",)}
    span = root.start_span(
        SpanOptions(
            "linked", {"start": "value", "omit": None}, (SpanLink(target, tags),)
        )
    )
    tags.clear()
    span.set_attributes({"count": 1, "overwrite": "middle"})
    span.set_attributes({"count": None, "overwrite": "end"})
    span.add_event("first", {"index": 1, "omit": None})
    span.add_event("second")
    span.add_link(SpanLink(target, {"reason": "late"}))
    span.add_link(SpanLink(NOOP_TELEMETRY_CONTEXT))
    span.end()
    end = fixture.get_spans()[-1].end_sequence if fixture.get_spans else None
    span.end(SpanStatus("error"))
    span.set_attributes({"late": 1})
    span.set_status(SpanStatus("error"))
    span.add_event("late")
    span.add_link(SpanLink(span))
    child = run_span(span, SpanOptions("inert"), lambda s: s)
    _capabilities(root, child)
    _capabilities(root, child.start_span(SpanOptions("inert-grandchild")))
    if fixture.get_spans:
        records = fixture.get_spans()
        assert [r.name for r in records] == ["target", "linked"], render_trace_tree(
            records
        )
        first, linked = records
        assert linked.parent_context is None and linked.parent_id is None
        assert end is not None and linked.end_sequence == end
        assert linked.status == SpanStatus("ok")
        assert linked.attributes == {"start": "value", "count": 1, "overwrite": "end"}
        assert linked.events == [
            RecordedEvent("first", {"index": 1}),
            RecordedEvent("second", {}),
        ]
        assert [link.context for link in linked.links] == [first.context, first.context]
        assert [link.attributes for link in linked.links] == [
            {"reason": ("initial",)},
            {"reason": "late"},
        ]
        linked.events[0].attributes.clear()
        linked.links[0].context.clear()
        assert fixture.get_spans()[1].events[0].attributes == {"index": 1}
        assert fixture.get_spans()[1].links[0].context == first.context


def _propagation(factory: Callable[[], AdapterFixture]) -> None:
    sender = factory()
    root = sender.context
    prop = root.propagation
    if prop is None:
        return
    assert prop.inject(NOOP_TELEMETRY_CONTEXT) is None
    for carrier in (None, {}, {"unknown": "format"}):
        run_span(prop.extract(carrier), SpanOptions("fallback"), lambda _: None)
    if sender.get_spans:
        assert all(s.parent_context is None for s in sender.get_spans())

    span = run_span(root, SpanOptions("sender"), lambda s: s)
    wire = prop.inject(span)
    _capabilities(root, prop.extract(wire))
    if sender.get_spans is None:
        return
    sent = sender.get_spans()[-1]
    assert wire == sent.context
    # The same recorder: a JSON round trip keeps the local parent.
    local = prop.extract(json.loads(json.dumps(wire)))
    _capabilities(root, local)
    run_span(local, SpanOptions("local"), lambda _: None)
    record = sender.get_spans()[-1]
    assert record.name == "local" and record.parent_context == wire
    assert record.parent_id == sent.id, render_trace_tree(sender.get_spans())
    for name in ("receiver", "worker"):
        receiver = factory()
        context = receiver.context
        assert context.propagation is not None and receiver.get_spans is not None
        detached = json.loads(json.dumps(wire))
        parent = context.propagation.extract(detached)
        detached.clear()
        _capabilities(context, parent)
        child = run_span(parent, SpanOptions(name), lambda s: s)
        _capabilities(context, child)
        (record,) = receiver.get_spans()
        assert record.parent_context == wire and record.parent_id is None
        assert record.context != wire
        wire = context.propagation.inject(child)
        assert wire == record.context


def _metrics(fixture: AdapterFixture) -> None:
    metrics = fixture.context.metrics
    if metrics is None:
        return
    metrics.counter("bytes", InstrumentOptions("Encoded bytes", "By")).add(
        12, {"direction": "out"}
    )
    active = metrics.up_down_counter("active")
    active.add(1)
    active.add(-1)
    histogram = metrics.histogram("duration", HistogramOptions("Time", "ms", (1, 10)))
    run_span(
        fixture.context,
        SpanOptions("measured"),
        lambda s: histogram.record(5, {"method": "read"}, s),
    )
    histogram.record(6)
    if fixture.get_spans:
        assert fixture.get_metrics is not None, (
            "Recording metrics require a measurement reader"
        )
    if fixture.get_metrics:
        count, plus, minus, measured, plain = fixture.get_metrics()
        assert [
            (s.name, s.kind, s.value) for s in (count, plus, minus, measured, plain)
        ] == [
            ("bytes", "counter", 12),
            ("active", "upDownCounter", 1),
            ("active", "upDownCounter", -1),
            ("duration", "histogram", 5),
            ("duration", "histogram", 6),
        ]
        assert (count.description, count.unit, count.attributes) == (
            "Encoded bytes",
            "By",
            {"direction": "out"},
        )
        assert (measured.boundaries, measured.unit, measured.attributes) == (
            (1, 10),
            "ms",
            {"method": "read"},
        )
        assert fixture.get_spans and measured.context == fixture.get_spans()[0].context
        assert plain.context is None


async def check_adapter_conformance(factory: Callable[[], AdapterFixture]) -> None:
    """Each case gets an isolated adapter; omit readers for a non-recording adapter."""
    await _lifecycle(factory())
    await _statuses(factory())
    _recording(factory())
    _propagation(factory)
    _metrics(factory())
