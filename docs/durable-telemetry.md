# Durable telemetry

DE39a supplies the adapter contract in `pipy_harness.native.telemetry`.
A host can use this contract directly or pass an adapter to a durable Session.

## Spans and carriers

Start a root on a context and start children on the span it returns. Use
`run_span` to invoke a callback immediately and end the span when its work
finishes. A synchronous callback returns its value directly. Await the
result of an asynchronous callback; the result is a coroutine that joins
the work. An asyncio Future result's span follows the Future: it ends
when the work settles, awaited or not, and a failure nobody retrieves is
still reported by asyncio. Cancelling the join before its first step still ends the span:
it closes a coroutine result without running it and cancels a Future
result, then returns what the work does with that cancellation. An
explicit `close()` never cancels a Future; it closes any other result,
running a started coroutine's cleanup before the span ends.
Exceptions, including cancellation, propagate to the caller unchanged. An explicit `set_status` takes precedence over
the default success or error status. For direct use, bracket work with
`start_span` and `end` and supply a fallback status on failure.

```python
from pipy_harness.native.telemetry import InMemoryTelemetryContext, SpanOptions, run_span

sender = InMemoryTelemetryContext()
carrier = run_span(sender, SpanOptions("send"), lambda span: sender.inject(span))

receiver = InMemoryTelemetryContext()
parent = receiver.extract(carrier)
run_span(parent, SpanOptions("receive"), lambda span: span.add_event("received"))
assert receiver.get_spans()[0].parent_context == carrier
```

A carrier is an adapter-owned JSON object with string keys and values.
Transfer it through JSON to preserve a parent across threads or recorders.
A `SpanLink` references another context independently of parentage.
A settled span still supplies its carrier. Recording through that span
after settlement is inert, including starting a child directly on it.
Extract its carrier to continue the trace later.

## Conversation admissions

Pass the root adapter as `Session(storage, telemetry=adapter)`. Pass the
calling span explicitly, for example
`await conversation.asubmit({"type": "input", "content": text}, telemetry=caller)`.
An input or continue starts a root `pi.durable.submit` linked to the caller.
A write, including a public reset, starts a child. Without a caller the
Session adapter supplies the root. The default Session adapter is NOOP.

The span records the conversation ID, submission type and, on success, the
submission ID and admission result (`placed`, `queued` or `done`). A refused
admission gets error status without a diagnostic. The submission stores its
own span's carrier. A duplicate request keeps the original stored carrier.
A new run uses its first input's carrier as its parent and stores the other
inputs' carriers as ordered links. A queued steer also links its admission
to the current generation. SQLite preserves these relations across reopen.

A standalone admission stays open through publication, even if its waiter
is cancelled after storage settlement takes ownership. In a caller-owned
transaction, `asubmit_in` (or an invocation handle's `submit_in`) ends
with the provisional result. It defaults to the transaction's caller
context. A subsequent rollback discards its submission. Entry and terminal
submission events go to the span passed to the successful commit. Internal
compaction writes use the same publication events. A synchronous commit
observer's failure adds a report event to the commit span. Every report
increments the Session's `pi.durable.reports` counter by kind, including
reports outside any span.

With `Session.commit(..., telemetry=caller)` or `acommit`, an omitted
`create_task` trace inherits the caller's carrier. Use `trace=None` for a
root task or pass an explicit string-to-string dictionary. Propagation
carriers are opaque host data and can contain whatever the host puts in
them. Durable copies them only to the propagation fields. Its own span,
event and measurement attributes contain validated record IDs and fixed
control labels. User-defined entry kinds appear as `custom`. Input text,
handoffs, request keys, results and exception messages stay out of those
records. Phase instrumentation follows in DE39d.

## Adapter contract

Implement `TelemetryContext.start_span(options)` and the recording methods
of `TelemetrySpan`. A span merges attributes, skipping `None`, appends
events and links in call order, and keeps the last explicit status.
`end(default_status=...)` settles the span once and applies the fallback
only when no explicit status exists. Adapters can receive calls from
multiple threads. The in-memory recorder returns detached snapshots and
orders spans by start and measurements by recording time. It reads
caller attribute mappings outside its lock, so a mapping may read the
recorder, and a settled span ignores calls without reading their
arguments.

Expose optional `metrics` and `propagation` capabilities on the root,
children, inert children and extracted parents. Counters and up-down
counters accept `add`. Histograms accept `record` with an optional span
as an exemplar. `create_typed_metrics` binds names, kinds, units and
bucket boundaries from one or more schemas. The shared
`NOOP_TELEMETRY_CONTEXT` supplies inert instruments and propagation.

Run `await check_adapter_conformance(factory)` from `telemetry.testing`
with a factory returning a fresh `AdapterFixture`. Provide normalized
span and measurement readers for a recording adapter. The checks exercise
synchronous and asynchronous work, status, settlement order, parentage,
links, propagation and measurements.

## Durable schema v1

The literal `DURABLE_TELEMETRY_SCHEMA` in `durable.telemetry_schema`
defines the two spans `pi.durable.submit` and `pi.durable.phase`, their
events and the report counter, phase-duration histogram and active-task
up-down counter. A test can call
`validate_recording(schema, recorder.get_spans(), recorder.get_metrics())`
from `telemetry.schema` to check a recording. The validator checks each
span's start, end and event fields separately, metric kinds and labels,
required fields, types and allowed values; a subclass such as a
`StrEnum` member counts as its base type, and a `bool` is never a number.
IDs are excluded from metric labels.

Reproduce the expected schema with Node v26.13.0 and a local Pi checkout
containing commit `f9a26365568127461c47a07a37dcb42c140a3ac5`.

```sh
node scripts/durable_reference/telemetry_schema_capture.mts /path/to/pi-mono \
  | diff - tests/fixtures/durable/telemetry-schema-v1.expected.json
```

The capture evaluates the schema and its telemetry package directly from
the pinned Git objects. [DE39 work order](specs/2026-12-08-durable-de39-slices.md)
