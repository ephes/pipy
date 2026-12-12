# DE39 — telemetry and host reports

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`).
Two packages. `packages/telemetry` (pi-telemetry 1.5.0, the contract
durable depends on): code `src/index.ts` (`TelemetryContext`,
`TelemetrySpan`, `SpanOptions`, `SpanStatus`, `SpanLink`,
`TelemetryCarrier`, `TelemetryPropagation`, `defineTelemetrySchema`),
`src/metrics.ts` (`TelemetryMetrics`, counters, up-down counters,
histograms, `createTypedMetrics`), `src/noop.ts`
(`NOOP_TELEMETRY_CONTEXT`, `NOOP_TELEMETRY_METRICS`,
`NOOP_TELEMETRY_PROPAGATION`), `src/memory.ts`
(`InMemoryTelemetryContext`), `src/testing/conformance.ts`
(`createTelemetryAdapterConformance`); tests `test/telemetry.test.ts`,
`metrics.test.ts`, `propagation.test.ts`, `conformance.test.ts`. And
`packages/durable`: code `src/harness/telemetry.ts`
(`DURABLE_TELEMETRY_SCHEMA` v1), `src/harness/harness.ts` (`safeReport`,
`safeNow`, `HarnessOptions.telemetry` and `onReport`),
`src/harness/submissions.ts` (`#traced`, the stored `trace` carrier and
run links), `src/harness/scheduler.ts` (`#phase`, `#resumed`,
`#countActive`, `#seal`, the duration and active-task metrics),
`src/harness/tool.ts` (tool attributes, `pi.durable.replay`),
`src/session/session.ts` (commit telemetry events at publication, the
`host_error`/`telemetry` report), the `Report`, `ReportInfo`,
`ReportTask`, `HostCallback` and `ReportFrom` types (`src/types.ts`,
spec §10.1); tests `test/harness-telemetry.test.ts` (22 cases),
`harness-telemetry-options.test.ts`, `harness-reports.test.ts` (4 cases).
Plan row
[DE39 / DE38](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity row P40 (content-free telemetry, reports and host error
vocabulary, trace relationships, replay events, metric lifetime), bridge
rows U03 (`task_interrupted`), U34 (tagged `Report`), U35 (`telemetry`
host callback) and U36 (tagged `ReportFrom`). DE39f's pinned comparison
closes P40 and U03, U34–U36. Docs: a new `docs/durable-telemetry.md`
(observability) and the report sections of
[durable reference](../durable-reference.md).

Paths below are relative to `src/pipy_harness/native/`.

## What Pi's durable telemetry and reports are

1. **A vendor-neutral contract, no exporter.** pi-telemetry defines a
   `TelemetryContext` whose `startSpan(options, callback)` runs the
   callback with a child `TelemetrySpan` (itself a context), keeps the
   span open until a returned promise settles, records `ok` or the throw
   as `error` unless a status was set, merges `setAttributes`, appends
   `addEvent`s and `addLink`s, and ignores calls after settlement. A
   context may carry `metrics` (counter, up-down counter, histogram) and
   `propagation` (`inject` a span into an opaque `Record<string, string>`
   carrier, `extract` a carrier into a parent). `NOOP_TELEMETRY_CONTEXT`
   does nothing; `InMemoryTelemetryContext` records spans, events, links
   and measurements for tests. There is no exporter and no ambient
   current span: parents travel explicitly. Adapters for OpenTelemetry or
   others are the host's.
2. **Durable's schema.** `DURABLE_TELEMETRY_SCHEMA` (version 1) has two
   spans: `pi.durable.submit` (start: `submission.type`,
   `conversation.id`; end: `submission.id`, `result`) and
   `pi.durable.phase` (start: `task.id`, `task.name`, `phase`, `kind`
   `run`/`abort`, `attempt`, `resumed`; end: `outcome`, `tool.name`,
   `tool.call_id`; natively both content-free, decision 10); events `pi.durable.entry` (`entry.id`,
   `entry.kind`), `pi.durable.submission` (`submission.id`, `status`,
   `answer.entry_id`), `pi.durable.report` (`type`, `reason`,
   `extension`, `task.id`), `pi.durable.checkpoint` (`phase`) and
   `pi.durable.replay` (`tool.name`); metrics `pi.durable.reports`
   (counter by `type`), `pi.durable.phase.duration` (histogram, ms, by
   `task`, `phase`, `outcome`) and `pi.durable.tasks.active` (up-down
   counter by `task`). Attributes are IDs and control values, never
   messages, arguments or results; metric attributes carry no IDs.
3. **Trace relations.** An input or continue admission is a root
   `pi.durable.submit` span linked to its caller's span; a write is a
   child of the caller. The admitted submission stores the span's
   carrier (`trace`); the task a run creates stores it too, queued inputs
   that join a run are linked to its first invocation, a steer is linked
   to the current run, an input submitted inside a turn is linked to the
   calling phase. Every `pi.durable.phase` span is a child of its task's
   stored `trace` (extracted) or of the root, so a phase after a reopen
   joins the original trace; the first invocation of a task loaded in
   this process is `resumed: true`. Background compaction is parented to
   the prepare phase that creates it. Entry and submission events are
   recorded only after their commit stored, on the span of the commit's
   caller (an internal admission records phase events, no submit span).
   A nested tool call answered from its stored result records
   `pi.durable.replay`. A phase's outcome is `next=<phase>`, `waiting`,
   `sleeping`, `done`, `faulted` or `aborted`; faulted, failed and
   orphaned outcomes set an error status named `task_<status>` with the
   diagnostic capped at 500 characters; aborted keeps `ok`.
4. **Gauge lifetime.** `pi.durable.tasks.active` counts a task in when it
   becomes live in this Harness (created, or loaded at open) and out at
   terminal settlement, and the close listener counts every live task out,
   so the sum is 0 after close; a reopen counts the still-live ones in
   again.
5. **One tagged report sink.** `HarnessOptions.onReport(report)` gets one
   `Report` per failure that does not fail its caller, and the Session's
   failure once: `kind` ∈ `storage_failed`, `task_faulted` (reason
   `threw` or `restart_limit`), `task_interrupted` (reason `restart_limit`
   or `interrupted`, with `restarts`), `migration_failed`, `task_outdated`
   (reason `missing_task`, `task_too_old`, `migration_failed`),
   `task_error` (`runtime.report(error, from)` with a tagged `ReportFrom`,
   or a failure running a task), `extension_error` (hooks, wrappers,
   sections, invalid structured output), `host_error` (callback `now`,
   `settings`, `registry`, `env`, `models`, `setTimer`, `onWake`,
   `telemetry`) and `listener_error`; with `task` (`id`, `kind`,
   `conversationId`), `extension` when known, and `error`. There is no
   `task_parked` (1.5). `safeReport` calls `onReport` (a throw is
   dropped), then adds 1 to `pi.durable.reports` and records a
   `pi.durable.report` event on the caller's span (a throw of either is
   dropped). A throwing `now()` is reported once and `Date.now` serves.
6. **Telemetry cannot change correctness.** Publication never throws: a
   telemetry adapter that throws on a commit's events or on the
   active-task metric is reported as `host_error` with callback
   `telemetry`, and the commit resolves; memory, views and host observers
   keep it.

## Baseline before DE39 (002bdd28)

- **Trace carriers in records.** `durable/records.py` validates the
  optional `trace` carrier of submissions and tasks and a task's `links`
  (`carrier`: a dict of strings); `durable/tx.py` `create_task(...,
  trace=)` stores one. Nothing writes or reads them yet.
- **Partial reports.** `durable/session.py` `SessionReport(kind, error)`
  with `storage_failed` and `listener_error` (R15-4), given to the
  Session's optional `reporter`; `generation_agent.AgentSource.report(
  error, extension)` receives wrapper, section and hook failures
  (`hooks.py`, `generation_agent.py`, `conversation_host.py`) and
  `TaskOutdated` (`scheduler_registry.report_outdated`, reasons
  `missing_task`, `task_too_old`, `migration_failed`) and
  `HostCallbackError("env")` (`call_env.py`); failing sinks are
  swallowed at each site. R15-2 records each ending's reason and restart
  count (`detail: {"reason": "restart_limit"}`, `restarts`) for these
  reports; `generation_run_end.py` ends interrupted runs. Faults, outdated
  definitions and orphan decisions are visible in the task graph and
  `inspection`.
- **Product hosts drop reports.** No product host (headless, RPC, TUI,
  `durable_product_api.py`) passes a reporter; `durable_host_agent.py`
  builds `AgentSource(registry)` with the default sink.
- **No telemetry.** No span, metric or adapter type exists in pipy; the
  word appears only for provider usage accounting (`agent/usage.py`) and
  the install-telemetry setting, which are unrelated. pipy has no
  OpenTelemetry or other telemetry dependency.
- Not on main: the telemetry contract, the durable schema, submit and
  phase spans, events, metrics, the tagged report vocabulary, one report
  sink, `runtime.report`, containment of telemetry failures.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE39a | The telemetry contract, no Session: package `telemetry/` (decision 1) with the protocols, Python spelling (decision 2), `NOOP_*`, `InMemoryTelemetryContext`, propagation and links, metrics and `create_typed_metrics`, schema values and a schema validator (decision 4), the adapter conformance suite; `durable/telemetry_schema.py` `DURABLE_TELEMETRY_SCHEMA` equal to Pi's (captured). pi-telemetry's tests and conformance ported. | main | Implemented; review CLEAN (gpt-6.2-sol high, round 6, 2026-12-09) |
| DE39b | Tagged reports and one sink: `durable/reports.py` (`Report`, `ReportTask`, the kinds, reasons and callbacks of item 5, `ReportFrom`), the Session's `on_report` replacing `reporter` and `SessionReport`, every report site of decision 7 routed through it (`AgentSource.report` removed), `TaskRuntime.report(error, from_=...)`, `safe_report` and `safe_now` containment; Pi `harness-reports.test.ts` and a kind-by-kind matrix on Memory and SQLite, `task_interrupted` with `restarts` after real SIGKILLs. | main | Done |
| DE39c | Submit spans and stored traces: the `telemetry` keyword of the public entry points (decision 3), `pi.durable.submit` for input, continue and write admissions with root/child/link relations, the carrier written to the submission and the run's task, queued, steer and in-turn links, entry and submission events after storage only, the report event and counter wired to DE39b's sink. | DE39a, DE39b | Implemented |
| DE39d | Phase spans: `pi.durable.phase` under the task's stored trace, `resumed` after reopen, attempt, outcome and status, tool name and call ID, checkpoint and replay events, compaction and subagent parenting, the phase span carried to nested calls and providers' call sites (decision 3); the sentinel test (decision 10). | DE39c | Implemented |
| DE39e | Metrics, lifetime and containment: phase duration, `tasks.active` counted at creation, load, terminal settlement, close and reopen; a throwing adapter at every call site reported as `host_error`/`telemetry` with the commit standing; a chaos adapter run that gives the same stored state as NOOP (decision 11); SIGKILL and reopen with the gauge and the resumed parents. | DE39d | Implemented |
| DE39f | The pinned comparison, product wiring and docs: reference phase `telemetry-v1` (Pi's three test files as scenarios on Pi and native over the faux provider, normalized traces, events, metrics and reports compared, decision 12), the product hosts' report line (decision 8), `docs/durable-telemetry.md`; closes P40, U03, U34–U36. | DE39e | Implemented |

Order: a and b in parallel (b needs no spans: the report event and
counter are wired in c); then c, d, e in order; f closes DE39. Each
slice is sized for about one worker run. DE39d is the largest (every
task kind's phase site); if it runs over, compaction and subagent
parenting move to a DE39d2 before e.

### Items earlier slices deferred to DE39

| Deferred item | From | Slice |
| --- | --- | --- |
| `task_interrupted` report with reason and `restarts` (U03) | R15-2, [1.5 bridge](2026-11-03-durable-release-1.5-bridge.md) | DE39b |
| `task_faulted` without a native task report channel | R15-2c evidence | DE39b |
| The full report vocabulary after the tagged Session reporter (U34) | R15-4 | DE39b |
| `HostCallback` `telemetry` (U35) | 1.5 bridge | DE39b (kind), DE39e (containment) |
| Tagged `ReportFrom` (U36) | 1.5 bridge, DE22 | DE39b |
| Stored entry after observer failure, telemetry half | [parity gap](2026-11-30-durable-parity-gap.md) (P01, P28, P40, P43) | DE39e |
| Subagent spans (`harness-telemetry`) | [DE31 slices](2026-12-08-durable-de31-slices.md) | DE39d |
| Report kinds compared with Pi (P40) | parity gap | DE39f |

### Overlaps

| Area | Other work | Who takes what |
| --- | --- | --- |
| Session, scheduler, submissions | — (pinned closures) | DE39b–e change `session.py`, `session_core.py`, `scheduler*.py`, `submissions.py` and the tool and generation phase sites; this raises the pin (decision 13). Coordinate merges with any slice open on those files at the time. |
| Codemode | DE36–DE38 (open) | The codemode journal case of `pi.durable.replay` ("emits replay for a codemode journal result without rerunning its nested tool") needs DE36's replay; DE39d emits the event for nested tool replay generally and DE36 (or DE39f, if DE36 landed) adds that case. DE38's model operations pass the phase span DE39d gives the tool API to their provider calls. |
| Provider telemetry (`pi.ai.*`) | ordinary provider layer | Not in DE39 (decision 9). |
| Storage backends | DE40 | A corrupt or poisoned JSONL store reports `storage_failed` like any Storage error; DE39 needs nothing from DE40. |
| Product persistence, product hosts, RPC | DE41–DE43 | DE39f adds the report line to the headless and TUI hosts' existing notice sinks; it adds no RPC event or SDK option (DE43 decides whether RPC carries reports or a telemetry adapter). Defaults otherwise unchanged. |
| Inspection, task graph | DE10–12, DE28 | Unchanged; reports complement them. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **A neutral package, as Pi's.** The contract is not durable-specific
   (pi-ai uses it too), so it lives in `native/telemetry/`
   (`types.py`, `noop.py`, `memory.py`, `metrics.py`, `schema.py`,
   `testing.py`); durable imports it, and only durable's schema values
   live under `durable/`. `TelemetryStore`, stored traces and
   `renderTrace` are not ported (durable does not use them); a test
   helper renders a trace tree for failure messages.
2. **Python spelling; explicit spans in the adapter protocol.** The
   adapter protocol is `start_span(options) -> TelemetrySpan` and
   `span.end()`, plus `set_attributes`, `add_event`, `set_status`,
   `add_link`, `metrics.counter(...)`, `up_down_counter`, `histogram`,
   `propagation.inject`/`extract`; options and statuses are frozen
   dataclasses; attribute values are `str`, `int`/`float`, `bool` or
   tuples of one of them. Pi's `startSpan(options, callback)` is not an
   adapter method but a helper of the package, `run_span(context,
   options, callback)`, built on `start_span` and `end`: it runs the
   callback with the span, keeps the span open until a returned
   awaitable settles, records `ok` or the exception as `error` unless a
   status was set, ends the span once, and passes the value or exception
   through unchanged (including `asyncio.CancelledError`). The span
   ignores calls after `end`. With the adapter never holding the work,
   durable's guard (decision 11) needs no callback or awaitable from it.
   Adapters must be thread-safe: durable calls them from host threads
   and the scheduler's loop thread; `InMemoryTelemetryContext` takes one
   lock.
3. **No ambient span; the parent is passed.** Pi's `Context.telemetry`
   becomes a keyword `telemetry: TelemetryContext | None = None` on the
   public entry points that take Pi's context for it (conversation
   `submit`/`asubmit`, `submit_in`, `commit`/`acommit` and the host
   conversation wrappers); inside the scheduler the phase span rides on
   the objects pipy already passes (`TaskRuntime`, `DurableToolApi`,
   nested conversation handles), so nested tool calls, owned
   conversations and DE38's model calls get it without a parameter. No
   `contextvars`: a context variable would be copied into every asyncio
   task the scheduler starts and give work a parent it did not ask for.
   The adapter itself is a Session option (`telemetry=`), never stored in
   a span argument.
4. **The schema as data, checked in tests.** Pi types attributes at
   compile time; native keeps `DURABLE_TELEMETRY_SCHEMA` as a plain value
   equal to Pi's JSON (DE39a's capture), and a test helper checks every
   recorded span, event and measurement against it (known names, required
   start attributes, allowed values, no unknown attribute, no `id` key in
   metric attributes). Every DE39c–e test runs that check over everything
   it recorded.
5. **One sink on the Session.** Pi's Harness owns `onReport`; pipy's
   Session is where Storage, the scheduler and the host's callbacks meet,
   so `Session(backend, *, on_report=None, telemetry=None)` holds both,
   and the `TaskScheduler` and agent resolution report through the
   Session's `safe_report`. `SessionReport`, `Reporter` and
   `AgentSource.report` are replaced, not kept beside it (pipy keeps no
   compatibility shims). A Session without `on_report` drops reports, as
   Pi's plain Session; telemetry is NOOP when not given.
6. **Python report values.** `Report` is a frozen dataclass with `kind`,
   `error` (the original exception), and `task: ReportTask | None`,
   `extension`, `reason`, `restarts`, `callback` and the top-level
   `conversation_id` per kind (an `extension_error` raised outside a
   task, such as a wrapper failure, carries the conversation there, as
   Pi's report test asserts), exactly Pi's fields in snake_case; the kinds, reasons and
   callbacks are Pi's strings (`set_timer` and `on_wake` keep Pi's
   `setTimer` and `onWake` values, since they name Pi options and appear
   in telemetry). `ReportFrom` is tagged by `kind` (U36).
7. **Every report site, mapped once.** DE39b's list: Session failure
   (`storage_failed`, also for the Session's own bookkeeping), listener
   throws (`listener_error`: commit, close, watch, view, document
   listeners), phase throws and restart-limit endings (`task_faulted`),
   R15-2's built-in restart-limit and interrupted endings
   (`task_interrupted` with `restarts`), migration throws
   (`migration_failed`), kept old definitions (`task_outdated`, today's
   `TaskOutdated`), failures running a task (`task_error`),
   `runtime.report(error, from_=...)` routed by its source as Pi's
   scheduler does (no `from_`: `task_error`; an extension source:
   `extension_error` with that extension; a host source: `host_error`
   with that callback; DE39b tests all three routes), hooks, wrappers, sections and invalid structured
   output (`extension_error`, with the extension rule of spec §10.1), and
   host callbacks (`host_error`: `now`, `settings`, `registry`, `env`,
   `models`, `setTimer`, `onWake`, `telemetry`). A site native lacks (for
   example a callback pipy has no option for) is listed in the slice's
   notes and in DE39f's declared differences, not invented.
8. **Products show reports, content-free.** DE39f's headless and TUI
   hosts pass an `on_report` that writes one line per report to the
   notice sink they already have: kind, reason, task ID and kind,
   extension and callback, each under decision 10's label rule (the
   task kind resolved against the registry and the extension name
   against the loaded extensions, else `unresolved`; `ReportFrom`'s
   extension string is caller-supplied and gets the same check), and
   nothing from the exception: no message (messages may
   quote prompts, tool output or paths) and no class name (decision 10:
   a class can be created with any name). The RPC host and SDK add
   nothing (DE43). Product telemetry stays NOOP. DE39f tests the line
   with an exception whose message and class name are sentinels.
9. **No provider spans.** Pi's phase spans contain `pi.ai.request` spans
   from pi-ai's own schema; pipy's provider layer is the ordinary loop's
   and has no telemetry. DE39 emits none and declares it; a provider
   telemetry item is outside the durable campaign.
10. **Content-free, tested with sentinels.** DE39d's test puts sentinel
    strings into the input, a provider API key and header, the system
    prompt, tool arguments, tool output, structured details, a thrown tool
    error, a document value, a submission request ID, the provider's tool
    call ID and a nested tool call's caller-supplied key, runs a turn with
    nested tools on Memory and SQLite, and asserts no sentinel appears in
    any recorded attribute, event, link carrier or measurement. Tool call
    IDs are not content-free (a provider chooses a model tool call's ID,
    a nested tool's ID embeds the caller's key), so `tool.call_id` holds
    the tool task's storage-minted task ID as a decimal string, never
    either of those; DE39f's normalization remaps it like every ID and
    declares the difference. A tool name is the provider's choice too: a
    model can call a tool that was never offered, and its `pi.tool` task
    still runs a phase, so `tool.name` (and `pi.durable.replay`'s) is
    the name of the registered tool the call resolved to, and the fixed
    value `unresolved` when it resolved to none. Entry kinds are not
    closed either (a Session commit may publish any string as an entry's
    kind), so `pi.durable.entry`'s `entry.kind` is the kind when it is one
    of durable's own entry kinds (the fixed set the slice lists from
    `records.py`) and the fixed value `custom` otherwise. The sentinel
    test adds a call of an unoffered tool whose name is a sentinel and a
    committed entry whose kind is a sentinel.

    **One rule for every label.** These cases are instances of one rule
    that DE39c–e apply to every string attribute value, event attribute
    and metric attribute durable emits: a value is either an ID minted
    by storage, one of the schema's fixed values, or a name resolved
    against a closed set the process defined in code (registered task
    definitions and their phases, registered tools, durable's own entry
    kinds); a value that does not resolve is the fixed fallback
    `unresolved` (`custom` for entry kinds). No string read from stored
    records, checkpoints, provider output or caller input is emitted as
    is. In particular `task.name` resolves against the registry, and a
    phase name (the span's `phase`, `pi.durable.checkpoint`'s `phase`,
    an outcome's `next=<phase>`) resolves against the task's
    definition before it is emitted, so a checkpoint that names an
    unknown phase (which `TaskRuntime.commit` stores before the
    scheduler refuses it) emits `unresolved`. The sentinel test adds a
    checkpoint whose phase is a sentinel and a stored task whose name is
    a sentinel. Record IDs are the one deliberate exception to the
    string rule, decided here: an ID attribute (`entry.id`,
    `submission.id`, `answer.entry_id`, `task.id`, `conversation.id`,
    and `tool.call_id`) is the stored record's ID, a safe integer the
    record validator already checked, unchanged: the five integer
    attributes carry it as an `int`, as Pi does, and `tool.call_id`,
    a string in Pi's schema, carries the tool task's ID as its
    canonical decimal string (`str(task_id)`), which the schema check
    accepts as a string. The storage port lets a
    caller choose an ID (`StorageWrite` without `mint_id`), so an ID is
    caller-influenced, but it is an identifier in a 53-bit integer
    space, not text, and telemetry exists to correlate exactly these
    IDs; durable does no store lookup to prove an ID's provenance
    (that would add reads, and their failures, to every publication
    for no closed guarantee). The content-free promise is therefore:
    no string other than a record ID's canonical decimal spelling
    (`tool.call_id`), and no number other than a record ID, schema
    value, count or duration, comes from stored or caller data; the
    docs say so in these words. Other numbers follow the string rule: `attempt` is not read from
    the checkpoint (Pi forwards the checkpoint's field, which native
    storage accepts as any JSON) but is the scheduler's own count of
    this task's invocations of the phase in this process, starting at 1
    (so the first invocation after a reopen is `attempt` 1 and
    `resumed`); the sentinel test stores a checkpoint whose attempt
    field is a sentinel number and string and asserts neither appears.
    The same rule covers decision 8's product notices. A
    label is resolved once per use: the `tasks.active` gauge records the
    label it counted a task under at the increment, and settlement,
    close and reopen accounting decrement that recorded label, so a
    registry change while a task is live cannot split the series. DE39e
    unregisters a definition while its task is live and asserts that the
    gauge balances to zero for every label separately after `close`, with
    no measurement under `unresolved` for that task. Pi puts
    a faulted, failed or orphaned phase's diagnostic (the fault's
    `str(error)`, capped at 500 characters) into the span's error status;
    a phase exception can quote a credential, prompt or tool result, so
    native records the status name (`task_faulted`, `task_failed`,
    `task_orphaned`) with a fixed literal message per status (`Task
    faulted`, `Task failed`, `Task orphaned`): no exception text, no class
    name (a class can be created with any name) and no orphan reason (the
    outcome validator accepts any string there). The sentinel test faults
    a phase with an exception whose message and class name are sentinels,
    orphans a task with a sentinel reason, and asserts that no status
    message differs from the three literals; DE39f declares the
    difference.
11. **Correctness independent of the adapter.** A chaos adapter that
    raises from every method at seeded points (start, attributes, events,
    links, status, metrics, inject, extract) runs the same scenario as
    NOOP; the stored state (every record and document, read back from
    SQLite) and the transcript are identical, and the only difference is
    `host_error`/`telemetry` reports. The guard is plain bracketing,
    because the adapter never holds the work (decision 2): durable calls
    `start_span(options)` (a raise gives a NOOP span and one report),
    runs the work itself, synchronously or awaited in its own coroutine,
    sets the span's attributes and status itself (`ok`, or `error` with
    decision 10's fixed literal or no message) and calls `span.end()`
    in a `finally`, each adapter call contained (a raise is one report
    and changes nothing else). The work therefore runs exactly once, in
    durable's own control flow, and its value or exception reaches the
    caller unchanged; the adapter never sees either and has no awaitable
    or callback that could delay, drop or repeat the work or hold up
    close. A synchronous commit's result attributes, publication events,
    listener report events and status are recorded on the open span
    before `end`. DE39e tests a raising and a misbehaving adapter around
    a phase and a submission whose commit stored.

    **Carriers are validated before they are stored.** An `inject` that
    returns normally can still return something the record validator
    refuses (a non-string value, a non-dict, keys that are distinct in
    Python but the same in UTF-16, such as an astral character and its
    escaped surrogate pair, which `OwnedJson` refuses). The guard
    detaches the result (a fresh `dict[str, str]`) and checks it by
    building exactly what the write will build (the record rule for
    carriers and `OwnedJson`) before it reaches a write. `None` (Pi's
    `undefined`) and an empty dict are the normal "no carrier" result,
    as NOOP's `inject` gives: the record is stored without a carrier and
    nothing is reported; anything else is a
    telemetry failure (one `host_error`/`telemetry` report) and the
    record is stored without a carrier or link, so telemetry can never
    refuse an admission. `extract` gets the stored, validated carrier.

    **Carriers are opaque propagation data, not content.** A carrier
    (a submission's or task's `trace`, a link's `carrier`) is the
    adapter's own propagation context: durable stores only carriers,
    never a context, and an admission never stores the caller's
    carrier. An admitted submission stores the validated `inject` result of its own new
    `pi.durable.submit` span, and the run task it creates stores that
    same carrier, so phases (also after a reopen) join the admission's
    trace (item 3); the caller's `telemetry` context (decision 3) only
    supplies the link of an input or continue admission and the parent
    of a write. A task created through `Tx.create_task` follows Pi's
    three cases with a Python spelling: `trace` omitted (the default
    sentinel `INHERIT_TRACE`, the default of the core and of both
    `SyncTx.create_task` and `AsyncTx.create_task`, which pass it
    through unchanged instead of today's `None`) stores the validated `inject` result of
    the commit caller's span (nothing when it has none or `inject`
    gives nothing); `trace=None` is an explicit root and stores no
    carrier; `trace=<carrier>` stores that string-to-string dict,
    checked with the same rule. DE39c's "inherits omitted or undefined
    task traces and stores no carrier for an explicit root" covers all
    three, each through `Session.commit` and `Session.acommit`. Durable
    hands a stored carrier back to `extract` unchanged. Durable never puts a value it
    composed from content into a carrier, and never copies a carrier
    into an attribute, event, status or measurement, so the content-free
    rule of decision 10 covers everything durable composes; what a
    caller deliberately places into its own propagation context is that
    caller's telemetry choice, as with any OpenTelemetry carrier.
    DE39d's sentinel test reopens a store whose tasks hold a `trace`
    and links with sentinel values and asserts the sentinels reach the
    adapter only as `extract`'s argument, exactly as stored, and appear
    in no attribute, event, status or measurement. The docs state this
    scope.

    **What "same stored state" means.** Successful propagation stores
    telemetry metadata that NOOP does not produce: the `trace` carrier of
    submissions and tasks and a task's `links` (DE39c). Comparisons with a
    NOOP run (the chaos run, the span guard cases, decision 13's pinned
    phases) compare every record and document with exactly these fields
    removed; the fields themselves are asserted separately: present and
    equal to what the adapter's `inject` returned where it succeeded, and
    absent (no carrier, no link) where `inject` raised before the
    record was stored. A failing `extract` changes nothing stored: the
    phase falls back to a root span (one report) and the carrier stored
    earlier, possibly by another process, stays as it was.
12. **Pi's values, captured, normalized.** As earlier phases: scenario
    scripts under `scripts/durable_reference/cases/` run Pi's test bodies
    over `InMemoryTelemetryContext` and the faux provider on MemoryStorage
    and Node SQLite (revised in DE39f: Pi's own test files on the storage
    they open; native on Memory and SQLite); the capture records spans (name, parent and link
    relations as relative positions, attributes with IDs remapped to
    first-seen order, events, status), measurements (sum per name and
    attributes) and reports (kind and fields, error class). Durations and
    span IDs are dropped, `pi.ai.*` spans are removed before comparison
    (decision 9) and listed.
13. **The pin is raised.** DE39 cannot instrument phases without
    changing `scheduler.py`, `session_core.py`, `session.py` and
    `submissions.py`. Each slice that does re-hashes the closures of the
    pinned phases that include them and reruns those phases (the
    coordinator's integration gate); no phase's values may change with
    NOOP telemetry and no `on_report`.
14. **Clock.** Phase duration is `time.perf_counter()` in milliseconds,
    as Pi's `performance.now()`; it is never stored and never compared.

15. **Adapter settlement (DE39a).** `end(default_status=ok)` applies its
    fallback and settles under the same lock, so a concurrent explicit
    status wins if set before settlement. `run_span` calls the callback
    immediately, returns synchronous values directly and joins asynchronous
    work on await. An asyncio Future also closes its span on completion
    when the consumer has yet to await it. Reviews 2026-12-09: every
    awaitable result, a Future included, is joined by one coroutine
    object of its own (not an `async def` wrapper and not a chained
    Future). Before its first step, a throw or close of a non-Future
    result closes it unrun and ends the span; for a Future result only
    a thrown `CancelledError` acts on the work: the Future is cancelled
    and the join then returns whatever the work does with that
    cancellation, as awaiting the Future directly would. A Future
    ends its span when it settles, read without marking a failure
    retrieved, so asyncio still reports an exception nobody awaits. The
    join is a coroutine, so a cancellation reaches a Future's work at the
    join's first step, as through any coroutine that awaits it, not at
    the instant the caller cancels (round 2's finding asked for the
    latter; only a Future proxy with its own cancel could give it, and
    the chained Future of round 1's repair broke exception identity and
    closed-loop awaits, so the coroutine semantics stand). Generator
    based coroutines are joined as `await` joins them; a `StopIteration`
    from `__await__()` itself is a `RuntimeError`, never a result. A
    Future's span follows the Future alone: neither a throw other than
    cancellation nor `close()` ends it early. An explicit `close()`
    never cancels a Future; for any other result it closes the result
    first, so a started coroutine's cleanup records its events and an
    explicit status, then ends the span (`GeneratorExit`, or the error
    the cleanup raised).
16. **Recording and validation (DE39a).** Keep start and end attribute
    maps in detached snapshots and expose their merged view. This lets
    validation catch a missing start field even if work supplies it later.
    The Python schema binders reject duplicate names and unknown names
    or instrument kinds at lookup. The recording validator checks field
    shapes in tests, in place of Pi's TypeScript inference; a subclass of
    a value's type (a `StrEnum` member, an `int` subclass) is that type,
    and a `bool` is never a number. The in-memory recorder reads caller
    attribute mappings and links outside its lock, since reading one may
    call back into the recorder, and only while the span is open: a
    settled span ignores a call without reading its arguments.

## No new dependency for exporters (coordinator decision, 2026-12-09)

Pi ships no exporter; DE39 does not either. DE39 has no OpenTelemetry
adapter or exporter and adds no dependency: its scope is the adapter
protocol, NOOP and the in-memory adapter, with `docs/durable-telemetry.md`
showing how a host writes an adapter (a page-long OpenTelemetry mapping
as prose and an untested snippet, importing nothing in pipy). An
OpenTelemetry adapter would need `opentelemetry-api` (and
`opentelemetry-sdk` plus an exporter package to send anything), which
pipy does not depend on. A later slice may add one at most as an
optional extra `pipy[otel]` (as `codemode` and `images`), imported
lazily only when a host passes it, with its tests skipped without the
extra, and only if the benefit clearly outweighs the supply-chain risk
of the new dependency; that slice records the weighing. A
dependency-free local file adapter (content-free spans as JSON lines)
is not part of DE39 either: it would add product surface.

## DE39a acceptance

`tests/test_native_telemetry.py` and `tests/test_native_telemetry_conformance.py`
(pure, no Session):

- **pi-telemetry's tests, in Python.** `telemetry.test.ts`,
  `metrics.test.ts`, `propagation.test.ts` (carriers through a JSON
  round trip; the worker-thread case becomes a second thread),
  `conformance.test.ts`: the conformance suite, over `run_span` on each
  adapter (callback once and synchronously, value and exception
  preserved, awaitables keep the span open, `ok`/`error` defaults,
  last-wins status, merged attributes with `None` ignored, links in
  order, calls after `end` ignored, capabilities on children and
  extracted parents) plus `start_span`/`end` directly (a span ends once;
  a second `end` is ignored), passes for NOOP and the in-memory adapter,
  and a deliberately broken adapter fails it.
- **The schema.** `scripts/durable_reference/telemetry_schema_capture.mts`
  prints Pi's `DURABLE_TELEMETRY_SCHEMA` as JSON; the fixture
  `tests/fixtures/durable/telemetry-schema-v1.expected.json` equals
  `durable/telemetry_schema.py`'s value; the validator accepts every
  shape the schema allows and rejects an unknown name, a missing required
  attribute, a value outside `values` and an ID-bearing metric attribute.

Without the change the files fail at import (no `native.telemetry`).
Defaults unchanged: nothing uses the package yet.

## DE39b acceptance

`tests/durable/test_durable_reports.py`, Memory and SQLite:

- **Pi `harness-reports.test.ts`.** Its four cases: which task reported
  a failure or faulted; the extension whose definition ran, also after
  another replaced it; the extension of a failing section or hook,
  distinct from a failing environment builder; extension, listener,
  wake and timer failures distinct from a failed Session.
- **Every kind.** One case per kind, reason and callback of decision 7,
  asserting the exact `Report` (kind, fields, the original exception);
  `task_interrupted` comes from a child process SIGKILLed during a
  built-in task until the restart limit (R15-2's harness), with
  `restarts` equal to the stored count, and from an interrupted
  generation run.
- **Containment.** A raising `on_report` is dropped and the next report
  still arrives; a raising `now()` is reported once (`host_error`,
  `now`) and wall time serves; a report from inside a commit's adoption
  reaches the sink after the Session is sealed for `storage_failed` (a
  sink that calls back finds it failed).
- **The old channels are gone.** No `SessionReport`, `Reporter` or
  `AgentSource.report` remains; the existing R15-4 and DE22 report tests
  assert the tagged values instead.

### DE39b decisions (worker, 2026-12-09)

- **Sites native lacks** (decision 7's notes; DE39f declares them):
  `registry` (native's registry is a value, not a callback),
  `telemetry` (no adapter until DE39c/e), `task_error` for a failing run
  (native's runs end through their own failure paths; `task_error`
  comes only from `runtime.report` without a source), and a failing
  progress commit (it fails the Session: `storage_failed`).
- **Pi's hook case uses `beforeProviderRequest`.** Native does not adapt
  `afterResponse`; the case asserts the same routing (the hook's
  extension, distinct from a failing environment builder).
- **`migration_failed.error` is what `migrate` raised**, or
  `MigrationFailed` when it returned no usable value, as Pi passes the
  migration's own exception.
- **Timer disarm failures are `setTimer`**, a deferred-cancel failure in
  a generation is `models`: the host callback that threw.
- **Clocks.** The Session and the scheduler each wrap the host's `now`
  with `safe_now`; each reports its first failure once and serves wall
  time after (they can be different callables).
- **`restarts` after SIGKILL.** Restart counts reset on progress ("in a
  row"), so the restart-limit case uses a limit of 1 and one kill; the
  interrupted case kills a generation with restarts off. Memory has no
  process to kill: its case restores the committed image as a crash
  would and runs the same assertions.
- **The scheduler drops a sink's `CancelledError`** as `safe_report`
  drops `Exception`, so a report never cancels the step that sent it.
- **A report about what a commit stores rides on that commit** (review
  rounds 1–7, simplified in round 7). The site registers the report on
  its own transaction inside the commit callback
  (`scheduler_reports.when_stored`, `_TxCore.on_stored`): reservation
  cut-offs, phase and abort faults, and the built-in `task_interrupted`
  endings. The Session runs it from that commit's own settlement, after it
  leaves the line (in a `finally`, so also when leaving raises; round
  8), only when the batch has a storage receipt
  (`_TxCore.stored`, set by the receive callback as the backend
  acknowledges it, also when the Session fails meanwhile). So a stored
  fault or ending is reported once even when the backend raised after
  acknowledging it, when the publication scope raised, or when the
  caller's waiter was cancelled while storage held the batch; a refused
  or rolled-back commit reports nothing; and no other commit of the task
  (one that ended it first, a read, a memo) can stand in for it. The
  task's current row is no proof of any of this. A held (deferred)
  commit runs nothing; no reporting commit is deferred.
- **`task_interrupted` comes from the built-in endings only** (review
  round 1): generation, compaction and answered-run endings report after
  their commit, a tool call from its recovery receipt when it settles
  (the row's count is cleared by then). The scheduler infers nothing from
  an outcome's `detail.reason`, so a host task that fails with such a
  reason reports nothing.
- **`restarts` is the stored number** (int or float, as the task record
  holds it), not truncated to an integer.
- **A raising settings getter while the agent resolves** (a phase's
  snapshot, `Conversation.agent()`) is reported (`host_error`, `settings`)
  and raises on (review round 2): the default settings would select every
  installed extension, also those the host's settings exclude, so no
  settings serve in its place. A phase then faults (`task_faulted`), as
  before DE39b; the context retention keeps Pi's 0. A `pi.compaction`
  definition's settings getter (read at select, at retry and by a
  generation's thresholds) is reported the same way through the reading
  task's runtime (review round 9). The Session's own
  `document_retention_ms` getter keeps Pi 1.5.0's silent fallback to the
  default (review round 11): Pi's Session catches `documentRetentionMs`
  without a report, so native reports nothing either.
- **A failed deferred-job cancellation reports what it raised** (review
  rounds 2 and 9): only the host provider's `cancel` is `models`; a
  refused binding, a checkpoint reconstruction refuses (a local
  `ProviderCheckpointError`, never a host callback) or a failed check
  commit stays a silent best effort.

## DE39c acceptance

`tests/durable/test_durable_telemetry_submit.py`, Memory and SQLite,
`InMemoryTelemetryContext`, every recording checked by decision 4's
validator. Pi `harness-telemetry.test.ts` cases, by title: "returns
admission results without re-reading records or probing root link
targets" (a counting Storage), "inherits omitted or undefined task
traces and stores no carrier for an explicit root", "starts each queued
input's run in its admission trace and links input roots to their
caller", "links the other queued inputs to the first invocation of their
shared run", "links a steer admission to the current run without moving
its work into the steer's trace", "keeps a public write admission open
through commit as a child of its caller", "links an input submitted
inside a turn to the calling phase without parenting it", "emits entry
and settlement events only after successful storage commits", "records
internal compaction admissions as phase events without a submit span",
"attaches synchronous commit-listener reports to the active submission
span", "counts an outside-span session failure without starting a span",
"counts reports raised with a NOOP span without creating a root". Cases
that need phase spans assert the submit side here and complete in DE39d.
An admission that fails records `error` without a message.

### DE39c decisions and evidence

- The Session's adapter is the default parent of a write with no caller.
  Public `reset` and `areset` use the write span because Pi implements reset
  through public submit. Internal compaction continues to use its transaction.
- A public submit's own commit transfers span settlement to the same owned
  task that publishes the commit. Cancelling its waiter leaves that task
  running. The in-transaction overload ends on its provisional result as
  the schema specifies.
- Generation trace binding happens during batch assembly, when placement
  has already resolved each submission in run membership order. This keeps
  the first member's carrier (or root) and the remaining carriers without
  a second storage read or injection.
- The entry-kind allowlist follows the native entry producers, since
  `records.py` accepts arbitrary strings. It contains `pi.user`,
  `pi.assistant`, `pi.tool-result`, `pi.system`, `pi.compaction`,
  `pi.reset` and `pipy.legacy.context`. All other kinds map to `custom`.
- `tests/durable/test_durable_telemetry_submit.py` checks Memory and SQLite
  recordings against the schema, including the queued group's stored
  relations after SQLite reopen, explicit in-turn callers, commit
  cancellation, rollback, private admission data and report counting.

## DE39d acceptance

`tests/durable/test_durable_telemetry_phase.py`, Memory and SQLite:

- Pi's first case ("records content-free submit and phase spans, nested
  parents, checkpoints, entry events, and metrics") without the
  `pi.ai.request` assertions (decision 9) and with decision 10's
  sentinels; "records checkpoints only when the running phase changes";
  "parents background compaction to the prepare phase that creates it";
  "marks only the first invocation after reopen resumed, retaining its
  stored parent" (SQLite reopen, and a child SIGKILLed mid-phase whose
  store the parent reopens with its own adapter: the first phase is
  `resumed`, its parent the carrier stored before the kill);
  "keeps both interrupted runs and explicit abort handlers at status ok";
  "mirrors runtime reports as fixed-field phase events and type-only
  counters"; "reports hook failures on the phase and clock failures
  without a phase context"; "preserves async listener error containment
  and report counting".
- Nested tool replay: a SIGKILL after a nested tool's stored result and
  before its parent's next commit; the rerun records `pi.durable.replay`
  with the tool name and does not run the nested tool again.
- Subagents: a subagent run's phases sit in the trace of the tool call
  that started it (DE31's tool), its reporter task's phases too.

### DE39d decisions (worker, 2026-12-10)

- **One span per phase and its decision** (Pi `#phase`): the span wraps a
  phase handler and the step that decides on its result, and an abort
  handler and its step (`phase_telemetry.PhaseTracer.run`). While it runs
  it is the invocation's `telemetry`, so runtime commits, task creation
  without `trace`, reports about the task, conversation handles and
  nested tool calls take it as their caller without a parameter. With the
  NOOP adapter no span starts and no bookkeeping is kept.
- **Outcome from the state after the decision.** The tracer reads the
  task's record from the scheduler's index once the step's commit
  published: `terminal`/`completing` give `done`, `aborted` or `faulted`
  (also for `failed` and `orphaned`), `waiting`/`sleeping` themselves,
  `next=<phase>` only when the step returned the still running task, and
  anything else (an ended or closing invocation) `aborted`, all `ok`
  except decision 10's three fixed error statuses.
- **`attempt` and `resumed` bookkeeping** is per scheduler: `attempt`
  counts invocations per task, kind and phase label; a task's counts and
  its `resumed` mark end when it is published terminal, and all of them at
  close (Pi `#seal`), so nothing grows with finished tasks.
- **Tool names come from the phase's own resolution.** The call and
  execute phases record the registration they already resolved (never a
  second `resolve`, which reads extension properties); the invocation
  holds that name, so a phase that faults after resolving keeps it, and
  the tracer remembers it per tool task for later invocations; it goes,
  with `tool.call_id`, on every phase of the task, settle and abort
  included. A task reopened straight into
  settle or abort resolves nothing in this process and is labelled
  `unresolved`: re-resolving only for a label would run fallible extension
  code the phase itself does not. Native's tool task settles in its own
  phase, so its call phase ends `next=settle` where Pi's ends `done` (DE39f
  declares it). A replay event names the tool when the caller's callable
  tools list it.
- **Registered spellings, stored events.** Phase labels map the
  checkpoint's phase to the definition's registered key by UTF-16
  identity, and report extensions use the registry's name. A commit
  moves the running phase only when the phase's identity changes, as
  dispatch compares it. The checkpoint event is registered on the runtime commit's storage receipt
  (`when_stored`), and the decision commit carries the phase span, so a
  fault's run settlement is an event of the phase that threw. Stored
  carriers reach `extract` only as detached copies.
- **Report extensions.** A report event's `extension` is an extension the
  process loaded (the agent registry's or a definition's installer), else
  `unresolved`; DE39c's events outside a phase keep `unresolved`.
- **Subagents follow item 3.** A foreground subagent's input is admitted
  inside the tool's turn: a root submit span linked to the tool's phase,
  the child's run phases its children. A background reporter, created in
  the tool's commit, inherits the tool phase's carrier and runs its phases
  as its children.
- **Evidence shape.** Pi's first case runs as two native tests (a
  submitted run, and nested tools through a directly admitted
  generation), because a submit to an ownerless native conversation
  offers no tools; its hook-and-clock case as two (one scheduler per
  Session). Reopen and SIGKILL cases run on SQLite (Memory has no
  process to kill). Phase duration and the gauge stay with DE39e.
- **Pinned files stay small.** `scheduler.py`'s pure state checks moved to
  `scheduler_states.py` and the listener Future helper to
  `reports.future_outcome`, so `scheduler.py` and `session_core.py` end
  below their pre-DE39d sizes.

## DE39e acceptance

`tests/durable/test_durable_telemetry_lifetime.py`, Memory and SQLite:

- **Gauge lifetime.** `pi.durable.tasks.active` sums to the live task
  count after every publication, to 0 after `close`, and after a reopen
  (also after a SIGKILL) counts the live tasks again; phase duration has
  one measurement per phase span; no metric attribute holds an ID.
- **Containment (U35).** Pi's "reports telemetry adapters that throw while
  a commit is published, and the commit stands" and "drops a report's
  own metric that throws, after onReport got the report"; additionally a
  throwing `inject`, `extract`, `start_span`, `set_attributes`,
  `add_link` and histogram at their call sites: each gives exactly the
  `host_error`/`telemetry` reports Pi gives (or, where Pi has no such
  site, one per throw, declared), the commit resolves, views and host
  observers advance.
- **Chaos equals NOOP (decision 11).** Three seeds; stored state, with
  the telemetry fields removed as decision 11 defines, and transcript
  identical to the NOOP run; each stored `trace` carrier and link equals
  the adapter's successful `inject` result, none exists for a site whose
  `inject` raised, and a phase whose `extract` raised ran under a root
  span with its task's stored carrier unchanged. An adapter whose
  `inject` returns `{"traceparent": 42}`, a list or a dict with an
  astral key and its surrogate-pair spelling around an input, a write
  and a run's task: each admission stores, without a carrier or link,
  with one report each; an `inject` returning `None` or `{}` (and NOOP)
  stores no carrier and reports nothing.
- **The span guard.** Adapters whose `start_span` raises, whose span's
  `set_attributes`, `add_event`, `set_status` or `end` raises, and whose
  `end` is called again later, each around a sync submission whose
  commit stored and an async phase: the work ran exactly once and to
  its end, the caller got the work's value or exception, the stored
  state equals NOOP's (decision 11's comparison), one report per
  adapter failure, and `close` completes. With the conforming in-memory
  adapter, a sync commit's span holds its result attributes, its
  publication and listener report events and its status, and ended
  after them. A recording adapter sees no value or exception of the
  work: a phase that faulted with a sentinel exception and a submission
  refused with one leave no sentinel in its records.

### DE39e decisions (worker, 2026-12-10)

- **The gauge keeps what it counted.** The phase tracer keeps, per
  scheduler, each task it counted into `pi.durable.tasks.active` with the
  label it counted it under (Pi's `#live`, as far as the gauge goes). A
  publication counts a task in when it first shows it live (created, or
  first seen) and out when it shows it terminal; the recovery commit's
  callback counts in every live task loaded at open (Pi `#track` runs
  there too); a close listener (Pi `#seal`) counts every kept task out and
  stops all counting, also when the Session fails. Keyed by task ID, a
  task is counted in at most once, whichever path sees it first. With the
  NOOP adapter nothing is kept. Measurements leave in the order this
  bookkeeping decided them, through one drainer at a time and never under
  its lock, so a close cannot send a task's decrement before the
  publication that counted it in sent the increment (review 1). A
  decrement is sent only for an increment that returned normally (Pi
  sends it regardless; review 1, and review 2 for a root without
  `metrics`). Each update is attempted at most once, so the sum per label
  is the live count and 0 after close when every increment and decrement
  is recorded and returns normally; an update that raises (even after
  recording) or is not sent can leave it off. The counter protocol leaves
  an adapter's failure atomicity open, and the docs state this condition
  (reviews 2–5).
- **Gauge labels resolve against the registry as well** (decision 10):
  the definition registered for the stored kind in the scheduler's
  definitions, or with an agent source in its registry's current snapshot,
  else `unresolved`. Reason: a registry change reaches the scheduler's
  definitions through a sync posted to its loop, so a task created right
  after an install, or loaded at open before the first sync, would
  otherwise count as `unresolved`; reading the snapshot runs no extension
  code. Pi labels with the stored kind; DE39f declares the difference.
- **Phase duration** is measured around the phase and its decision
  (decision 14), stopped when they finish, before the span's attributes
  and status are set (review 1), and recorded before the span ends, with the span as the
  histogram's context, labelled with the span's `task.name`, `phase` and
  `outcome` (Pi uses the stored kind and checkpoint phase; native's labels
  follow decision 10).
- **One report per raise at sites Pi does not contain.** Pi contains the
  publication events, the gauge and a report's own counter and event; it
  relies on a conforming adapter for `start_span`, attributes, links,
  status, `end`, `inject`, `extract` and the histogram. Native contains
  every one of them: each raise is one `host_error`/`telemetry` report
  (DE39f declares it). A report's own counter or event stays dropped
  without a report, as Pi. Instruments are created inside the guard per
  measurement, so a throwing instrument factory is a report, not a failed
  open (Pi creates them unguarded at construction).
- **The chaos adapter is test tooling** (`tests/durable/telemetry_faults.py`,
  not the package): a wrapper over the in-memory recorder that raises from
  any adapter method on a plan (one method, or seeded at a 30% rate for
  seeds 1–3) and logs the carriers `inject` returned or refused and the
  carriers `extract` refused. The shared scenario is an input with its
  generation run, a write, a refused write, a public `reset` (native's
  synchronous submission), a refused commit and a two-phase task, with a
  view and a host observer. Its stored state is compared with decision
  11's fields removed; random settlement nonces and receipts' wall-clock
  stamps, which differ between any two NOOP runs, compare as placeholders.
- **"`end` called again later"** is tested as: durable calls `end` once
  per span it started, and a later `end` on those spans changes no
  recording and reports nothing.
- **Observer failure, telemetry half.** The commit's events are recorded
  at publication before the own observers run (as Pi's `#publish`); when
  one throws, the Session fails with `storage_failed`, the commit's caller
  span holds its entry event, host observers get the publication and the
  stored entry reads back. No runtime change was needed.

## DE39f acceptance

Phase `telemetry-v1`: the manifest
`tests/fixtures/durable/telemetry-v1.manifest.json` pins Pi's
`harness/telemetry.ts`, `harness.ts`, `submissions.ts`, `scheduler.ts`,
`tool.ts`, `session/session.ts`, pi-telemetry's `src/`, the three test
files and their support modules, and the native closure;
`scripts/durable_telemetry_comparison.py` reruns the Pi capture over a
verified reference in the pinned runtime and compares it with the
committed fixture (0 equal, 1 mismatch, 2 invalid).

- **Scenarios.** Every case of `harness-telemetry.test.ts` (except the
  codemode journal case until DE36), `harness-telemetry-options.test.ts`
  and `harness-reports.test.ts` as Pi runs them (revised in DE39f, see
  its decisions: Pi's own test files on the storage they open,
  MemoryStorage, rather than rewritten scripts on MemoryStorage and Node
  SQLite); native runs the same steps through the durable host on
  Memory and SQLite; normalized traces, measurements and reports are
  equal except the declared differences, each pinned per case with
  both expected values (Pi's and native's), not masked: for example
  Pi's runtime-report scenario emits the unregistered extension name
  `reporting-extension` where native emits `unresolved` (decision 10),
  and `attempt` and `tool.call_id` follow decision 10 on native.
- **Negative controls.** An edited capture (a parent relation, a link, an
  event attribute, a report kind) fails; a drifted runtime or invalid Pi
  output exits 2.
- **Products (decision 8).** A headless `pipy durable start` with a
  failing extension section, whose exception's message and class name
  are sentinels, prints one report line with neither; a `task_faulted`
  report of a stored task whose unregistered kind is a sentinel and a
  `runtime.report` with `ReportFrom` extension set to a sentinel each
  print `unresolved` in its place; the TUI shows it
  as a notice with neither; RPC output is unchanged.
- **Docs.** `docs/durable-telemetry.md`: the schema, trace relations,
  gauge lifetime, the report vocabulary and sink, containment, how to
  write an adapter, what is content-free and the faulted-status
  exception, the declared differences.

P40, U03, U34, U35 and U36 pass with this phase; they close with the
delivered revision's gates.

### DE39f decisions (worker, 2026-12-10)

- **Pi's side runs Pi's own tests.** The phase script copies a Vitest setup
  file into the verified snapshot that wraps pi-telemetry's in-memory
  recorder and `Harness.open`'s `onReport` and appends each test's
  recorders and reports (`error` as its class name) as one JSON line;
  every test of the three files must pass, each matched to its line by
  file and title. The snapshot's inventories must list the pinned sources
  at the manifest's digests and the Vitest runner; the driver files are
  created exclusively and only the run's own are removed. Reason: the
  capture is Pi's behaviour under Pi's own assertions, with no
  hand-written Pi driver to drift.
- **Pi on its own storage, native on both** (review 1). Pi's three test
  files open their Harness on `MemoryStorage` (and its `reopen()`, and
  `ControlledStorage` holds); running them on Node SQLite would mean
  rewriting Pi's tests, the hand-written driver the point above avoids.
  So decision 12's "MemoryStorage and Node SQLite" holds for native, whose
  Memory and SQLite runs must equal the same capture; Pi's own Memory and
  SQLite storage agreement is the storage phases' evidence
  (`storage-memory-v1`, `storage-sqlite-v1`). The acceptance's scenario
  bullet and decision 12 are revised accordingly (review 2): Pi's SQLite
  telemetry is not captured.
- **A complete reference** (reviews 2 to 8), checked in this order.
  The evidence outside the snapshot (receipt, inventories, archive,
  per-case files) is walked first: only regular files and directories, no
  links, every directory listable. The snapshot must be a directory, not a
  link. The receipt and the two inventories are read once and held fixed:
  every later check and the parent's attestation use those values and
  their digests, whatever the files hold by then. Then the snapshot is
  walked: every directory listable, every symlink inside it,
  every file regular, and the source, dependency and adapter inventories
  list exactly those files. Content, before the parent reads
  any of it: the parent manifest's pinned sources (`package-lock.json`
  included) are listed at their digests and every inventoried file
  matches its digest. Run: each case's auxiliary files in the receipt must be exactly the
  runner's names (`database-evidence.json`, `raw-chunks.json`), then the
  parent's own `attest_reference` (identity,
  every case's result and evidence, archive, adapters, installed
  dependencies and their workspace links), the receipt's schema the
  integer 2, the inventories' digests in the receipt.
  Limit, named on purpose: the installed dependencies' files are bound to
  the run that installed them (`npm ci` from the pinned lockfile, which
  checks each package's integrity; the inventory's digest in the
  receipt), not to digests pinned in this repository, since the
  installation is platform-specific (darwin-arm64 binaries); the
  reference directory is trusted as the operator's own output of the
  pinned runner, as for every other phase, and as not changed while the
  phase runs: files other than the held receipt and inventories are
  read again by the parent. Vitest's
  results must name the three files under the snapshot's
  `packages/durable`.
- **Native runs each case's steps** (`telemetry_comparison_native.py`),
  where native has the mechanism, on Memory and SQLite; Memory and SQLite
  give the same normalized result. The reopen case runs on SQLite for both
  backends (Memory has nothing to reopen). Pi's codemode journal case is
  Pi-only until DE36.
- **Comparison as fact multisets** (decision 12): span facts (name,
  attributes with remapped IDs, parent and link descriptors, events,
  status; spans sharing a descriptor are numbered in start order, in
  their own facts and as targets),
  measurement sums and report facts. Reports compare kind, fields and the
  exception's class name (decision 12; Pi's are `Error`, native's Python
  classes, pinned as `error-class`), not its message.
  An `onWake` report counts once: how often a failing wake is retried
  depends on how publications coalesce, in both runtimes.
- **Declared differences are pinned by value per case**
  (`telemetry-v1.declared.json`): the facts only one side has, with an ID
  naming each reason. Reason: a mask would hide a regression inside a
  masked field; a pinned value fails on any change. One case is equal.
- **The product line is host-only.** The headless and TUI hosts open the
  product through `create_reporting_product_session` and
  `open_reporting_product_session` of `durable_product_api`, which
  `pipy_harness.sdk` does not re-export; the SDKs' create and open take no
  sink and refuse one as an unsupported option, RPC passes nothing (DE43).
  The line shows only Pi's fixed kinds, reasons and callbacks (anything
  else, a `str` subclass included, is `unresolved`) and escapes every
  character of a registered name that is not printable or is a space, so
  one report is one line (review 1). Headless writes the line only
  in `--format text`: `--format json` keeps stderr empty on success, which
  phase `headless-cli-v1` pins and Pi's CLI does.
- **Closures.** `telemetry-v1` pins the telemetry and report modules, the
  report line and the test files, not the whole durable package (its
  pytest comparison reruns natively on every change); the product phases
  whose computed closures reach `report_lines.py` pin it too.
- **Coverage rows unchanged.** P40, U03 and U34–U36 stay as they are in
  `coverage.json`; they close with the delivered revision's gates, as
  DE40e's rows did.

## Evidence each slice brings

| Slice | Memory | SQLite | Reopen | SIGKILL | Sentinels | Throwing adapter |
| --- | --- | --- | --- | --- | --- | --- |
| DE39a | — | — | — | — | schema validator | conformance's broken adapter |
| DE39b | every kind | every kind | — | restart-limit `task_interrupted` | report line has no message or class name (DE39f) | — |
| DE39c | submit cases | submit cases | stored carriers read back | — | admissions | — |
| DE39d | phase cases | phase cases | `resumed` and stored parent | mid-phase, nested replay | decision 10 | — |
| DE39e | lifetime | lifetime | gauge after reopen | gauge after kill | — | every call site, chaos = NOOP |
| DE39f | Pi vs native | Pi vs native | Pi's reopen case | — | Pi's sentinel case | Pi's two cases |

## Declared differences to Pi (final list, DE39f)

- Python spelling of the contract and the explicit `telemetry` keyword
  instead of Chord's `Context` (decisions 2, 3).
- No `pi.ai.*` provider spans (decision 9).
- No `TelemetryStore` or `renderTrace` (decision 1).
- Report values are Python exceptions in a dataclass; report sites pipy
  does not have are listed, not invented (decision 7).
- The span guard (decision 11): work runs exactly once under any
  adapter, where Pi's behaviour depends on the adapter's conformance.
  Durable brackets the work with `start_span`/`end` and sets the status
  itself, so an adapter never sees the work's value or exception; Pi's
  adapter sees both.
- Product report lines carry no exception class name (decision 8).
- `tool.call_id` is the tool task's storage-minted ID, not the provider's
  or the caller's tool call ID, and an unresolved tool's name is
  `unresolved`, `attempt` is the scheduler's in-process invocation count,
  and an unregistered report extension is `unresolved` (decision 10); an entry kind outside durable's own set is
  `custom` (decision 10).
- Malformed `inject` results are dropped with a report instead of
  reaching the record validator (decision 11).
- Every adapter call is contained, one `host_error`/`telemetry` report per
  raise, also at sites Pi leaves to a conforming adapter; the gauge's
  `task` label resolves against the registry (DE39e decisions).
- The adapter protocol has explicit `start_span`/`end`; Pi's callback
  form is the package helper `run_span` (decision 2).
- A faulted phase's error status carries a fixed message, not the fault's
  text (decision 10).
- A generation settles a reply in its own `settle` phase (`request` ends
  `next=settle`), a tool task's `call` phase ends `next=settle` where Pi's
  ends `done`, and a compaction runs `select` then `summarize` where Pi's
  ends in `select` (DE39d).
- A gauge decrement is sent only for an increment that returned normally:
  a throwing counter gives one `host_error` report fewer (DE39e).
- Scenario shapes: tools through a directly admitted generation (an
  ownerless conversation offers no tools), a steer held at the provider, an
  in-turn input from a task phase into the host's conversation, the hook
  case on `beforeProviderRequest` with one scheduler per Session.
- Product report lines appear in headless `--format text` and the TUI
  only (decision 8, DE39f decisions).
- The codemode journal replay case waits for DE36. (DE45d: Pi's trace
  stays pinned, the paired comparison excludes the case and
  `test_de45d_wasi_journal_cuts.py` supplies the native observation.)
