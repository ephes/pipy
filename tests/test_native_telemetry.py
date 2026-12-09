import asyncio
import gc
import json
import threading
import types
import warnings
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
from pathlib import Path

import pytest

from pipy_harness.native.durable.telemetry_schema import (
    DURABLE_TELEMETRY_SCHEMA as SCHEMA,
)
from pipy_harness.native.telemetry import (
    NOOP_TELEMETRY_CONTEXT,
    NOOP_TELEMETRY_METRICS,
    NOOP_TELEMETRY_PROPAGATION,
    InMemoryTelemetryContext,
    SpanLink,
    SpanOptions,
    SpanStatus,
    create_typed_metrics,
    run_span,
)
from pipy_harness.native.telemetry.schema import validate_recording


class _Kind(StrEnum):
    READ = "read"


class _Count(int):
    pass


def test_schema_matches_pinned_pi_capture():
    fixture = (
        Path(__file__).parent / "fixtures/durable/telemetry-schema-v1.expected.json"
    )
    assert SCHEMA == json.loads(fixture.read_text())


def test_noop_reuses_span_and_instruments():
    ctx = NOOP_TELEMETRY_CONTEXT
    child = ctx.start_span(SpanOptions("outer")).start_span(SpanOptions("inner"))
    assert child is ctx
    assert child.metrics is NOOP_TELEMETRY_METRICS
    assert child.propagation is NOOP_TELEMETRY_PROPAGATION
    assert child.propagation.inject(child) is None
    assert child.propagation.extract({"unknown": "carrier"}) is ctx
    for factory in (
        child.metrics.counter,
        child.metrics.up_down_counter,
        child.metrics.histogram,
    ):
        assert factory("first") is factory("second")


def test_cross_thread_propagation_and_linked_roots():
    sender = InMemoryTelemetryContext()
    receiver = InMemoryTelemetryContext()
    callers = [sender.start_span(SpanOptions(name)) for name in ("first", "later")]
    wires = [json.dumps(sender.inject(span)) for span in callers]
    for span in callers:
        span.end()

    def receive(wire):
        parent = receiver.extract(json.loads(wire))
        span = parent.start_span(SpanOptions("receiver"))
        span.end()
        return span

    with ThreadPoolExecutor(max_workers=2) as pool:
        received = list(pool.map(receive, wires))
    root = receiver.start_span(
        SpanOptions("activation", links=(SpanLink(received[0]),))
    )
    root.add_link(SpanLink(receiver.extract(json.loads(wires[1]))))
    root.end()
    for wire, span in zip(wires, received, strict=True):
        record = next(
            s for s in receiver.get_spans() if s.context == receiver.inject(span)
        )
        assert record.parent_context == json.loads(wire)
        assert record.parent_id is None
        assert (
            record.context["pi-memory-trace"]
            == record.parent_context["pi-memory-trace"]
        )
    activation = receiver.get_spans()[-1]
    assert activation.parent_context is None
    assert [link.context for link in activation.links] == [
        receiver.inject(received[0]),
        json.loads(wires[1]),
    ]


def test_extract_treats_identifiers_as_opaque_and_detaches():
    ctx = InMemoryTelemetryContext()
    for empty in (None, {}, {"unknown": "value"}):
        assert ctx.extract(empty) is ctx
    carrier = {
        "pi-memory-scope": "outside",
        "pi-memory-span": "opaque",
        "pi-memory-trace": "",
    }
    original = carrier.copy()
    parent = ctx.extract(carrier)
    carrier.clear()
    injected = ctx.inject(parent)
    assert injected == original
    injected.clear()
    span = parent.start_span(SpanOptions("child"))
    span.end()
    assert ctx.get_spans()[0].parent_context == original


def test_cancelled_work_preserves_exception_and_explicit_status():
    ctx = InMemoryTelemetryContext()
    error = asyncio.CancelledError("cancelled")

    async def cancel(span):
        span.set_status(SpanStatus("ok"))
        await asyncio.sleep(0)
        raise error

    async def exercise():
        with pytest.raises(asyncio.CancelledError) as caught:
            await run_span(ctx, SpanOptions("work"), cancel)
        assert caught.value is error

    asyncio.run(exercise())
    (record,) = ctx.get_spans()
    assert record.settled and record.status == SpanStatus("ok")


def test_measurement_metadata_exemplar_and_snapshots():
    ctx = InMemoryTelemetryContext()
    schemas = [
        {
            "metrics": {
                "bytes": {"kind": "counter", "description": "Bytes", "unit": "By"}
            }
        },
        {
            "metrics": {
                "latency": {
                    "kind": "histogram",
                    "description": "Time",
                    "boundaries": [1, 10],
                }
            }
        },
    ]
    instruments = create_typed_metrics(ctx.metrics, schemas)
    instruments.counter("bytes").add(12, {"direction": "out"})
    histogram = instruments.histogram("latency")
    span = ctx.start_span(SpanOptions("measured"))
    attrs = {"tags": ("original",)}
    histogram.record(5, attrs, span)
    attrs.clear()
    span.end()
    count, sample = ctx.get_metrics()
    assert (count.kind, count.description, count.unit, count.value) == (
        "counter",
        "Bytes",
        "By",
        12,
    )
    assert sample.boundaries == (1, 10)
    assert sample.attributes == {"tags": ("original",)}
    assert sample.context == ctx.inject(span)
    sample.attributes.clear()
    sample.context.clear()
    assert ctx.get_metrics()[1].context == ctx.inject(span)
    assert ctx.get_metrics()[1].attributes == {"tags": ("original",)}
    with pytest.raises(ValueError):
        instruments.histogram("bytes")
    with pytest.raises(ValueError):
        create_typed_metrics(ctx.metrics, [schemas[0], schemas[0]])


def example_attributes(definitions, include_optional):
    examples = {"string": "name", "number": 123, "boolean": False}
    return {
        key: spec.get("values", [examples[spec["type"]]])[-1]
        for key, spec in definitions.items()
        if include_optional or spec.get("required")
    }


@pytest.mark.parametrize("optional", [False, True])
def test_validator_accepts_durable_vocabulary(optional):
    ctx = InMemoryTelemetryContext()
    for name, definition in SCHEMA["spans"].items():
        span = ctx.start_span(
            SpanOptions(
                name, example_attributes(definition["startAttributes"], optional)
            )
        )
        span.set_attributes(example_attributes(definition["endAttributes"], optional))
        for event, body in definition["events"].items():
            span.add_event(event, example_attributes(body["attributes"], optional))
        span.end()
    metrics = create_typed_metrics(ctx.metrics, [SCHEMA])
    for name, definition in SCHEMA["metrics"].items():
        attrs = example_attributes(definition["attributes"], optional)
        if definition["kind"] == "histogram":
            metrics.histogram(name).record(12, attrs)
        elif definition["kind"] == "counter":
            metrics.counter(name).add(1, attrs)
        else:
            metrics.up_down_counter(name).add(-1, attrs)
    validate_recording(SCHEMA, ctx.get_spans(), ctx.get_metrics())


SUBMIT = {"conversation.id": 1, "submission.type": "input"}


@pytest.mark.parametrize(
    ("name", "attrs", "updates"),
    [
        ("sentinel", SUBMIT, {}),
        ("pi.durable.submit", {"conversation.id": 1}, {"submission.type": "input"}),
        ("pi.durable.submit", SUBMIT | {"prompt": "sentinel"}, {}),
        ("pi.durable.submit", SUBMIT | {"submission.type": "sentinel"}, {}),
        ("pi.durable.submit", SUBMIT | {"conversation.id": True}, {}),
        ("pi.durable.submit", SUBMIT | {"result": "placed"}, {}),
        ("pi.durable.submit", SUBMIT, {"prompt": "sentinel"}),
        ("pi.durable.submit", SUBMIT, {"result": "sentinel"}),
        ("pi.durable.submit", SUBMIT, {"conversation.id": 2}),
    ],
)
def test_validator_rejects_bad_span(name, attrs, updates):
    ctx = InMemoryTelemetryContext()
    span = ctx.start_span(SpanOptions(name, attrs))
    span.set_attributes(updates)
    span.end()
    with pytest.raises(ValueError):
        validate_recording(SCHEMA, ctx.get_spans(), [])


@pytest.mark.parametrize(
    ("name", "attrs"),
    [
        ("sentinel", {}),
        ("pi.durable.checkpoint", {"phase": "work"}),
        ("pi.durable.entry", {"entry.id": 123}),
        ("pi.durable.report", {"type": "sentinel"}),
    ],
)
def test_validator_rejects_bad_event(name, attrs):
    ctx = InMemoryTelemetryContext()
    span = ctx.start_span(SpanOptions("pi.durable.submit", SUBMIT))
    span.add_event(name, attrs)
    span.end()
    with pytest.raises(ValueError):
        validate_recording(SCHEMA, ctx.get_spans(), [])


@pytest.mark.parametrize(
    ("name", "kind", "tags"),
    [
        ("sentinel", "counter", {}),
        ("pi.durable.reports", "histogram", {"type": "host_error"}),
        (
            "pi.durable.reports",
            "counter",
            {"type": "host_error", "task.id": "sentinel"},
        ),
        ("pi.durable.reports", "counter", {"type": "sentinel"}),
        ("pi.durable.reports", "counter", {}),
    ],
)
def test_validator_rejects_bad_measurement(name, kind, tags):
    ctx = InMemoryTelemetryContext()
    if kind == "histogram":
        ctx.metrics.histogram(name).record(1, tags)
    else:
        ctx.metrics.counter(name).add(1, tags)
    with pytest.raises(ValueError):
        validate_recording(SCHEMA, [], ctx.get_metrics())


def test_validator_refuses_metric_id_even_if_declared():
    ctx = InMemoryTelemetryContext()
    ctx.metrics.counter("requests").add(1, {"call_id": 12})
    schema = {
        "metrics": {
            "requests": {
                "kind": "counter",
                "attributes": {"call_id": {"type": "number"}},
            }
        }
    }
    with pytest.raises(ValueError, match="call_id"):
        validate_recording(schema, [], ctx.get_metrics())


def test_future_settles_without_waiting_for_the_consumer():
    async def exercise():
        ctx = InMemoryTelemetryContext()
        gate = asyncio.get_running_loop().create_future()
        joined = run_span(ctx, SpanOptions("future"), lambda _: gate)
        gate.set_result(42)
        await asyncio.sleep(0)
        try:
            assert ctx.get_spans()[0].settled
        finally:
            assert await joined == 42

    asyncio.run(exercise())


def test_combined_schemas_bind_child_starter_to_the_parent():
    from pipy_harness.native.telemetry.schema import create_typed_span_starter

    ctx = InMemoryTelemetryContext()
    operation = {"spans": {"operation": {"startAttributes": {}}}}
    request = {"spans": {"request": {"startAttributes": {}}}}
    start = create_typed_span_starter(ctx, [operation, request])
    assert (
        start(
            "operation", {}, lambda parent, child: child("request", {}, lambda *_: 42)
        )
        == 42
    )
    first, second = ctx.get_spans()
    assert second.parent_id == first.id and first.parent_id is None
    with pytest.raises(ValueError):
        create_typed_span_starter(ctx, [request, request])
    with pytest.raises(ValueError):
        start("unknown", {}, lambda *_: None)


@pytest.mark.parametrize(
    ("kind", "value", "choices", "valid"),
    [
        ("string[]", ("read",), ["read", "write"], True),
        ("string[]", ("sentinel",), ["read", "write"], False),
        ("number[]", (3, 0.5), None, True),
        ("number[]", (True,), None, False),
        ("boolean[]", (), [False], True),
        ("boolean[]", (True,), [False], False),
        ("string[]", "read", None, False),
        ("string", ("read",), None, False),
        ("string", _Kind.READ, ["read"], True),
        ("string[]", (_Kind.READ,), ["read"], True),
        ("number", _Count(3), None, True),
        ("number", True, None, False),
        ("number[]", (_Count(3), 0.5), None, True),
        ("boolean", 1, None, False),
    ],
)
def test_schema_array_values(kind, value, choices, valid):
    attr = {"type": kind, "required": True}
    if choices is not None:
        attr["elementValues"] = choices
    schema = {
        "spans": {"operation": {"startAttributes": {"tags": attr}, "endAttributes": {}}}
    }
    recorder = InMemoryTelemetryContext()
    recorder.start_span(SpanOptions("operation", {"tags": value})).end()
    if valid:
        validate_recording(schema, recorder.get_spans(), [])
    else:
        with pytest.raises(ValueError):
            validate_recording(schema, recorder.get_spans(), [])


def test_one_recorder_orders_threaded_updates_and_settlement():
    recorder = InMemoryTelemetryContext()
    parent = recorder.start_span(SpanOptions("parent"))
    instrument = recorder.metrics.up_down_counter("tasks")

    def record(index):
        child = parent.start_span(SpanOptions(str(index)))
        child.add_event("event", {"i": index})
        instrument.add(1)
        child.end()
        child.end()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(record, range(32)))
    parent.end()
    root, *children = recorder.get_spans()
    assert root.end_sequence == 33
    assert {s.id for s in children} == set(range(2, 34))
    assert {s.end_sequence for s in children} == set(range(1, 33))
    assert all(s.parent_id == root.id for s in children)
    assert sorted(s.events[0].attributes["i"] for s in children) == list(range(32))
    assert len(recorder.get_metrics()) == 32


def test_overlapping_remote_parents_link_one_shared_activation():
    caller = InMemoryTelemetryContext()
    provider = InMemoryTelemetryContext()
    first, later = [caller.start_span(SpanOptions(name)) for name in ("first", "later")]
    getters = [
        provider.extract(caller.inject(span)).start_span(SpanOptions("method"))
        for span in (first, later)
    ]
    shared = provider.start_span(
        SpanOptions("activation", links=(SpanLink(getters[0]),))
    )
    for getter in reversed(getters):
        getter.add_link(SpanLink(shared))
        getter.end()
    shared.end()
    first.end()
    later.end()
    one, two, activation = provider.get_spans()
    assert [one.parent_context, two.parent_context] == [
        caller.inject(first),
        caller.inject(later),
    ]
    assert activation.parent_context is None
    assert activation.links[0].context == one.context
    assert one.links[0].context == two.links[0].context == activation.context


def test_timeout_before_start_cancels_future_work_and_settles_the_span():
    async def exercise():
        ctx = InMemoryTelemetryContext()
        started = []

        async def work():
            started.append(True)
            await asyncio.sleep(10)

        task = asyncio.ensure_future(work())
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(
                run_span(ctx, SpanOptions("task"), lambda _: task), 0
            )
        await asyncio.sleep(0)
        # The join is a coroutine: the cancellation reaches the work at the
        # join's first step, as it would through any coroutine awaiting it.
        assert task.cancelled() and len(started) <= 1
        (record,) = ctx.get_spans()
        assert record.settled and record.status == SpanStatus("error", "CancelledError")

    asyncio.run(asyncio.wait_for(exercise(), 5))


def test_timeout_before_start_settles_a_coroutine_span_without_running_it():
    ran = []

    async def callback(span):
        ran.append(span)

    async def exercise():
        ctx = InMemoryTelemetryContext()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(run_span(ctx, SpanOptions("work"), callback), 0)
        return ctx

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        ctx = asyncio.run(asyncio.wait_for(exercise(), 5))
        gc.collect()
    assert ran == []
    assert not [w for w in caught if issubclass(w.category, RuntimeWarning)]
    (record,) = ctx.get_spans()
    assert record.settled and record.status.status == "error"
    assert record.status.name == "CancelledError"


def test_an_abandoned_failing_future_still_reaches_the_loop_handler():
    reported = []

    async def exercise():
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _, context: reported.append(context))
        ctx = InMemoryTelemetryContext()
        gate = loop.create_future()
        joined = run_span(ctx, SpanOptions("future"), lambda _: gate)
        error = ValueError("unobserved")
        gate.set_exception(error)
        await asyncio.sleep(0)
        assert ctx.get_spans()[0].status == SpanStatus(
            "error", "ValueError", "unobserved"
        )
        del joined
        gc.collect()
        return error

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        error = asyncio.run(exercise())
        gc.collect()
    assert [context.get("exception") for context in reported] == [error]


class _ReentrantAttributes(Mapping):
    """A valid mapping whose reads consult the recorder it is recorded on."""

    def __init__(self, recorder):
        self._recorder = recorder

    def __getitem__(self, key):
        if key != "spans":
            raise KeyError(key)
        return len(self._recorder.get_spans())

    def __iter__(self):
        return iter(("spans",))

    def __len__(self):
        return 1


def test_reading_caller_attributes_never_holds_the_recorder_lock():
    ctx = InMemoryTelemetryContext()
    lazy = _ReentrantAttributes(ctx)

    def record():
        span = ctx.start_span(SpanOptions("lazy", lazy, (SpanLink(ctx, lazy),)))
        span.set_attributes(lazy)
        span.add_event("read", lazy)
        span.add_link(SpanLink(ctx, lazy))
        child = span.start_span(SpanOptions("child", lazy))
        child.end()
        ctx.extract(ctx.inject(span)).start_span(SpanOptions("remote", lazy)).end()
        span.end()

    worker = threading.Thread(target=record, daemon=True)
    worker.start()
    worker.join(5)
    assert not worker.is_alive(), "recorder deadlocked on a re-entrant mapping"
    first = ctx.get_spans()[0]
    assert first.start_attributes == {"spans": 0}
    assert first.end_attributes == {"spans": 1}


def test_timeout_joins_the_outcome_of_work_that_handles_its_cancellation():
    async def exercise():
        ctx = InMemoryTelemetryContext()
        running = asyncio.Event()

        async def work():
            running.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                await asyncio.sleep(0)
                return 7

        task = asyncio.ensure_future(work())
        await running.wait()
        joined = run_span(ctx, SpanOptions("handled"), lambda _: task)
        assert await asyncio.wait_for(joined, 0) == 7
        (record,) = ctx.get_spans()
        assert record.settled and record.status == SpanStatus("ok")

    asyncio.run(asyncio.wait_for(exercise(), 5))


def test_a_cancelled_task_keeps_its_own_cancellation():
    async def exercise():
        ctx = InMemoryTelemetryContext()
        error = asyncio.CancelledError("payload")

        async def work():
            await asyncio.sleep(0)
            raise error

        task = asyncio.ensure_future(work())
        with pytest.raises(asyncio.CancelledError) as caught:
            await run_span(ctx, SpanOptions("task"), lambda _: task)
        assert caught.value is error and caught.value.args == ("payload",)
        assert ctx.get_spans()[0].settled

    asyncio.run(asyncio.wait_for(exercise(), 5))


def test_generator_based_coroutines_and_failing_awaitables():
    @types.coroutine
    def legacy():
        yield
        return 5

    class Broken:
        def __await__(self):
            raise ValueError("no iterator")

    async def exercise():
        ctx = InMemoryTelemetryContext()
        assert await run_span(ctx, SpanOptions("legacy"), lambda _: legacy()) == 5
        with pytest.raises(ValueError, match="no iterator"):
            await run_span(ctx, SpanOptions("broken"), lambda _: Broken())
        return ctx

    ctx = asyncio.run(asyncio.wait_for(exercise(), 5))
    assert [(r.settled, r.status.status) for r in ctx.get_spans()] == [
        (True, "ok"),
        (True, "error"),
    ]


class _FailingClose:
    def __await__(self):
        yield
        return 1

    def close(self):
        raise RuntimeError("cleanup failed")


def test_a_failing_close_still_ends_the_span():
    async def exercise():
        ctx = InMemoryTelemetryContext()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(
                run_span(ctx, SpanOptions("timeout"), lambda _: _FailingClose()), 0
            )
        joined = run_span(ctx, SpanOptions("closed"), lambda _: _FailingClose())
        with pytest.raises(RuntimeError, match="cleanup failed"):
            joined.close()
        return ctx

    ctx = asyncio.run(asyncio.wait_for(exercise(), 5))
    assert [(r.settled, r.status.name) for r in ctx.get_spans()] == [
        (True, "CancelledError"),
        (True, "RuntimeError"),
    ]


def test_a_settled_future_from_a_closed_loop_is_still_awaitable():
    async def settled():
        future = asyncio.get_running_loop().create_future()
        future.set_result(3)
        return future

    future = asyncio.run(settled())
    ctx = InMemoryTelemetryContext()

    async def exercise():
        return await run_span(ctx, SpanOptions("done"), lambda _: future)

    assert asyncio.run(exercise()) == 3
    assert ctx.get_spans()[0].status == SpanStatus("ok")


class _Untouchable(Mapping):
    def __getitem__(self, key):
        raise AssertionError("settled span read its arguments")

    def __iter__(self):
        raise AssertionError("settled span read its arguments")

    def __len__(self):
        raise AssertionError("settled span read its arguments")


def test_a_settled_span_ignores_calls_without_reading_their_arguments():
    ctx = InMemoryTelemetryContext()
    target = ctx.start_span(SpanOptions("target"))
    target.end()
    span = ctx.start_span(SpanOptions("done"))
    span.end()
    bad = _Untouchable()
    span.set_attributes(bad)
    span.add_event("late", bad)
    span.add_link(SpanLink(target, bad))
    child = span.start_span(SpanOptions("late", bad, (SpanLink(target, bad),)))
    child.end()
    assert [r.name for r in ctx.get_spans()] == ["target", "done"]
    assert ctx.get_spans()[1].links == []


def test_stop_iteration_from_await_setup_is_an_error():
    class Stops:
        def __await__(self):
            raise StopIteration(42)

    async def exercise():
        ctx = InMemoryTelemetryContext()
        with pytest.raises(RuntimeError, match="StopIteration"):
            await run_span(ctx, SpanOptions("stops"), lambda _: Stops())
        return ctx

    ctx = asyncio.run(asyncio.wait_for(exercise(), 5))
    (record,) = ctx.get_spans()
    assert record.settled and record.status.name == "RuntimeError"


def test_closing_a_started_join_records_cleanup_before_the_span_ends():
    @types.coroutine
    def pause():
        yield

    async def callback(span):
        try:
            await pause()
        finally:
            span.add_event("cleanup")
            span.set_status(SpanStatus("ok"))

    ctx = InMemoryTelemetryContext()
    joined = run_span(ctx, SpanOptions("closed"), callback)
    joined.send(None)
    joined.close()
    (record,) = ctx.get_spans()
    assert record.settled and record.status == SpanStatus("ok")
    assert [event.name for event in record.events] == ["cleanup"]


class _ClosableFuture(asyncio.Future):
    def close(self):
        self.cancel()


def test_closing_or_throwing_into_a_future_join_leaves_the_span_to_the_future():
    async def exercise():
        ctx = InMemoryTelemetryContext()
        gates = [_ClosableFuture(), _ClosableFuture()]
        closed = run_span(ctx, SpanOptions("closed"), lambda _: gates[0])
        thrown = run_span(ctx, SpanOptions("thrown"), lambda _: gates[1])
        closed.close()
        with pytest.raises(ValueError):
            thrown.throw(ValueError("caller"))
        assert not any(gate.cancelled() for gate in gates)
        assert not any(record.settled for record in ctx.get_spans())
        for gate in gates:
            gate.set_result(1)
        await asyncio.sleep(0)
        return ctx

    ctx = asyncio.run(asyncio.wait_for(exercise(), 5))
    assert [(r.settled, r.status) for r in ctx.get_spans()] == [
        (True, SpanStatus("ok")),
        (True, SpanStatus("ok")),
    ]


def test_closing_a_started_awaitable_closes_its_iterator_even_if_it_is_a_future():
    closed = []

    class Iterator(asyncio.Future):
        def __next__(self):
            return None

        def send(self, value):
            return None

        def throw(self, *args):
            raise args[0]

        def close(self):
            closed.append(True)

    class Wrapped:
        def __init__(self):
            self.iterator = None

        def __await__(self):
            loop = asyncio.new_event_loop()
            try:
                self.iterator = Iterator(loop=loop)
            finally:
                loop.close()
            return self.iterator

    ctx = InMemoryTelemetryContext()
    joined = run_span(ctx, SpanOptions("wrapped"), lambda _: Wrapped())
    joined.send(None)
    joined.close()
    assert closed == [True]
    assert ctx.get_spans()[0].settled
