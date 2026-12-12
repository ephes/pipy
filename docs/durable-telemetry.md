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
records.

## Phase spans

Each task phase invocation, together with the decision commit that follows
it, is one `pi.durable.phase` span (DE39d). Its parent is the task's stored
`trace`, extracted through the Session adapter, or the Session's root when
the task stores none. A phase after a SQLite reopen or a crash therefore
joins the trace its task was created in. The first invocation of a task
that never ran (no `startedAt`) links every run link the task stored, so a
queued input that joined a run is linked to that run's first phases.

The span starts with `task.id`, `task.name` (the running definition's
name), `phase`, `kind` (`run` or `abort`), `attempt` and `resumed`. It ends
with `outcome`: `next=<phase>` when the invocation goes on to another
phase, `waiting`, `sleeping`, `done`, `aborted` (an interrupted or closed
invocation, and an abort handler that ended the task) or `faulted` (also
for `failed` and `orphaned`). A faulted, failed or orphaned task's phase
has an error status named `task_faulted`, `task_failed` or `task_orphaned`
with the fixed message `Task faulted`, `Task failed` or `Task orphaned`.
Every other phase, an aborted one included, is `ok`.

`resumed` is true only for the first invocation, in this process, of a task
the scheduler loaded at open. `attempt` is the scheduler's own count of the
task's invocations of that phase and kind in this process, starting at 1;
a stored checkpoint's `attempt` field is never read. A phase name is
emitted, in the definition's registered spelling, only when the running
definition has that phase, else `unresolved`; this also holds for
`next=<phase>` and for the `pi.durable.checkpoint` event a runtime commit
records, once it stored, when it moves the running phase.

While a phase runs, its span is the invocation's caller context: commits
made through the runtime, and the decision commit that follows the
handler (a fault ending its run, for example), record their entry and
settlement events on it,
tasks they create without an explicit `trace` store its carrier, reports
about the task (`runtime.report`, hook and section failures, faults,
interruptions, outdated definitions) are its `pi.durable.report` events,
and conversation handles, nested tool calls and tool APIs use it as their
caller. A background compaction created by a generation's prepare phase
therefore runs its phases as children of that prepare phase, and a
subagent's reporter task created in a tool's commit as children of the
tool's phase. An input a tool submits inside its turn (the foreground
subagent) is a root submit span linked to the tool's phase; the child's
run phases are children of that submit span. A clock failure is counted
but is not a phase event. Durable has no provider spans (`pi.ai.*`).

Every phase of a `pi.tool` task, its settle and abort phases included,
ends with `tool.name`, the registered tool the call or execute phase
resolved to in this process (`unresolved` when none did, such as a model
call of a tool it was not offered, or a task reopened straight into its
settle or abort phase), and `tool.call_id`, the tool task's own storage ID as a
decimal string, never the provider's or a caller's call ID. A nested call
answered from its stored result records `pi.durable.replay` with the tool's
name on the calling phase. A report event's `extension` is an extension
this process loaded (an agent-registry extension or a definition's
installer), in its registered spelling, else `unresolved`.

Durable brackets the work itself: the adapter starts and ends the span and
never sees the work's value or exception. `extract` gets a detached copy
of a stored carrier. A raising `start_span` or `extract` gives a NOOP span or the root and one `host_error` report with
callback `telemetry`; the phase runs either way. With the default NOOP
adapter no span is started and phases run as before.

Content-free means: no string other than a record ID's canonical decimal
spelling (`tool.call_id`), and no number other than a record ID, schema
value, count or duration, comes from stored or caller data. Propagation
carriers stored in tasks reach the adapter only as `extract`'s argument.

## Metrics and their lifetime

Each phase span records one `pi.durable.phase.duration` measurement (DE39e):
the milliseconds (`time.perf_counter()`) the phase and its decision took,
recorded before the span ends, with the
span as its exemplar context. Its labels are the span's `task.name`
(`task`), `phase` and `outcome`. A duration is never stored or compared.

`pi.durable.tasks.active` counts the scheduler's live tasks, labelled
`task` with the name of the definition registered for the task's kind (the
scheduler's definitions, or with an agent source its registry's current
snapshot), else `unresolved`. A task counts in once, when a publication
first shows it live in this scheduler (it was created) or when the
scheduler loads it at open, and counts out when a publication ends it. A
close listener counts every remaining live task out, and nothing counts
after it. A reopened store counts its live tasks in again, also after a
crash. A task counts out under the label it counted in with, so a definition
unregistered while its task is live does not split the series. Metric
labels never hold an ID. With the default NOOP adapter nothing is counted
or kept.

Each measurement is attempted at most once; an adapter call that raises
is one `host_error` report. Gauge updates reach the adapter in the order
they were decided, and a decrement is attempted only for a task whose
increment returned normally. The sum per label is the live task count, and
0 after `close` (also after a Session failure), when every increment and
decrement is recorded and returns normally. An update that raises (even
after recording) or is not sent (the root has no `metrics` at that time)
can leave the sum off.

## Containment

Telemetry cannot change what durable does or stores (DE39e). Every adapter
call durable makes (`start_span`, span attributes, events, links, status,
`end`, `inject`, `extract`, the counter, the gauge and the histogram) is
contained: a raise is reported once as `host_error` with callback
`telemetry`, and the work goes on. A raising `start_span` gives a NOOP span,
a raising `extract` the Session's root, and a raising `inject` no carrier.
A publication's events and gauge updates happen after the commit stored, so
the commit resolves, views and host observers advance, and the stored state
is the same as with NOOP except for the carriers a working `inject`
returned. A report's own counter or event that raises is dropped without
another report, after `on_report` got the report, so a failing adapter
cannot loop. An `inject` result that is not a string-to-string
object (a number value, a list, keys that are distinct in Python but equal
in UTF-16) is a telemetry failure: the record is stored without the carrier
or link. `None` and `{}` mean no carrier and report nothing.

An own commit observer that throws after a commit stored fails the Session,
but the commit's entry and submission events were already recorded on its
caller's span, and host observers still receive the publication.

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

## Reports and the product report line

Reports are the Session's one `on_report` sink with Pi durable 1.5.0's
vocabulary (`storage_failed`, `listener_error`, `task_faulted`,
`task_interrupted`, `migration_failed`, `task_outdated`, `task_error`,
`extension_error`, `host_error` with its callback); see
[Durable host reports](durable-reports.md). The telemetry adapter counts
every report in `pi.durable.reports` by kind and records a report about a
task as a `pi.durable.report` event on its phase.

`pipy durable start`/`resume` (in the default `--format text`) and
`pipy durable tui` show each report as one line with their other notices
(DE39f):

```text
pipy: Durable report: task_faulted reason=threw task=7 kind=app.job extension=tools
```

The line names the kind and, when the report has them, `reason`, the
task ID, the task kind and the extension, the last two resolved
against the host's registry (a kind or extension it does not have,
including a `ReportFrom` extension a caller supplied, is `unresolved`),
and the host callback. A kind, reason or callback outside Pi's fixed
vocabulary is `unresolved`, and a registered name's characters that are
not printable or are spaces are escaped (`\u000a`), so one report is one
line. It never shows the exception's message (messages
may quote prompts, tool output or paths) or class name (a class can be
created with any name). The TUI shows the same text as a transcript notice.
`--format json` writes nothing to stderr on success, as the headless
contract pins. The hosts open the product through
`create_reporting_product_session` and `open_reporting_product_session`
(`durable_product_api`, not re-exported by `pipy_harness.sdk`). Ordinary
`--mode rpc` under the durable policy (DE44e) writes the same line to
stderr, also for a Memory session; `pipy durable rpc` and the SDKs pass no
sink (DE43 decides theirs), and the
products' telemetry stays NOOP. Code: `durable/report_lines.py`.

## Differences from Pi

Phase `telemetry-v1` compares native with Pi's own `harness-telemetry`,
`harness-telemetry-options` and `harness-reports` tests over the faux
provider ([comparison](durable-reference.md#telemetry-comparison-de39f)).
Each difference is pinned per case, with both sides' values, in
`tests/fixtures/durable/telemetry-v1.declared.json`:

- A generation settles each reply in its own `settle` phase: `request`
  ends `next=settle` and `settle` ends `done` or `waiting`, where Pi's
  `request` ends there. A tool task settles in its own phase too: its
  `call` phase ends `next=settle` where Pi's ends `done`. A compaction runs
  `select` then `summarize`, where Pi's ends in `select`. Each adds phase
  spans and duration measurements.
- `attempt` is on every phase (the scheduler's count); Pi sets it only
  when the checkpoint has an `attempt` field.
- Labels follow the content-free rule: an entry kind outside durable's own
  set is `custom`, an extension the process did not load is `unresolved`,
  `tool.call_id` is the tool task's ID, and a faulted, failed or orphaned
  phase's status message is fixed instead of the fault's bounded
  diagnostic.
- Reports carry Python exceptions: their class names differ from Pi's
  JavaScript `Error`.
- A gauge decrement is sent only for an increment that returned normally,
  so a throwing counter gives one `host_error` report fewer than Pi; every
  adapter call is contained, also where Pi relies on a conforming adapter.
- No `pi.ai.*` provider spans or measurements, no `TelemetryStore` or
  `renderTrace`, the Python spelling of the contract and the explicit
  `telemetry` keyword.
- Some of Pi's steps run another way natively: tools through a directly
  admitted generation (an ownerless conversation offers no tools), a steer
  held at the provider instead of in a tool, an in-turn input submitted
  from a task phase into the host's conversation, the hook case on
  `beforeProviderRequest` with one scheduler per Session. Pi's codemode
  journal replay case has Pi's trace pinned in `telemetry-v1.expected.json`,
  but the paired comparison has no native step for it, since it needs the
  real WASI guest and a process cut; `tests/durable/test_de45d_wasi_journal_cuts.py`
  supplies the native observation instead: a reattached journaled result records
  `pi.durable.replay` with the tool's name, and the tool runs once (DE45d).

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
