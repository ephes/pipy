# Durable host reports (DE39b)

A durable Session reports every failure that must not fail its caller to
**one sink**, as Pi durable 1.5.0's `HarnessOptions.onReport` does:

```python
from pipy_harness.native.durable.reports import Report
from pipy_harness.native.durable.session_core import Session

def on_report(report: Report) -> None:
    print(report.kind, report.reason, report.task, report.extension, report.callback)

session = Session(storage, on_report=on_report)
```

The optional `telemetry` adapter counts reports even when the host omits `on_report`. The scheduler, agent
resolution, hooks, sections, tools and host callbacks all report through the
Session's sink; `SessionReport`, `Reporter`, `AgentSource.report` and
`HostCallbackError` are gone (no compatibility shims).

Code: `durable/reports.py` (values, `safe_report`, `safe_now`) and
`durable/scheduler_reports.py` (the scheduler's task reports). Work order:
[DE39 slices](specs/2026-12-08-durable-de39-slices.md#de39b-acceptance).

## The report value

`Report` is a frozen dataclass with Pi's fields in snake_case:

| Field | Meaning |
| --- | --- |
| `kind` | One of the kinds below. |
| `error` | The original exception (never wrapped). |
| `task` | `ReportTask(id, kind, conversation_id)`: the task the report is about. |
| `extension` | The extension whose code failed, when known; for a task's own code, the one that installed the definition the task ran. |
| `reason` | Per kind, Pi's strings. |
| `restarts` | `task_interrupted`: the stored restart count the ending decided on (a number as the task record holds it, fractions kept). |
| `callback` | `host_error`: the host callback, by Pi's option name. |
| `conversation_id` | `extension_error` outside a task (a wrapper failure while a conversation's agent is resolved). |

A `Report` checks its fields against its kind when built.

| Kind | Fields | When |
| --- | --- | --- |
| `storage_failed` | — | The error failed the Session (also its own bookkeeping); reported once, after the Session is sealed. |
| `task_faulted` | `task`, `extension`, `reason` `threw` or `restart_limit` | A phase or abort handler threw or returned without durable progress (`threw`); a generic task or an abort handler cut off the restart limit times (`restart_limit`). Reported once the fault is stored, from the commit's own settlement: also when the backend acknowledged the batch and then raised, or the caller's waiter was cancelled; a rolled-back fault reports nothing. |
| `task_interrupted` | `task`, `extension`, `reason` `restart_limit` or `interrupted`, `restarts` | A built-in task (generation, tool call, compaction) ended itself `failed` for crashes, or a generation's run ended because the host stopped while the model answered; also an answered generation whose `finish`/`drain` was cut off the limit times (it ends `completed`). Only the built-in endings report it, from the ending commit's own settlement once it stored (also when the commit raised after the backend acknowledged it); a tool call reports the reason and count its recovery receipt holds when it settles. A task of the host's own that fails with such a reason reports nothing. |
| `migration_failed` | `task`, `extension` | A task's stored state could not migrate; the error is what `migrate` raised (traceback detached), else a `MigrationFailed`. |
| `task_outdated` | `task`, `extension`, `reason` `missing_task`, `task_too_old`, `migration_failed` | A running task keeps its old definition. |
| `task_error` | `task`, `extension` | `runtime.report(error)`. |
| `extension_error` | `extension`, `task` or `conversation_id` | Hooks, sections, a tool's invalid structured output (with the task), wrappers (with the conversation), `runtime.report(error, from_=ReportFrom("extension", extension=...))`. |
| `host_error` | `callback`, `task` | A host callback raised: `now`, `settings`, `env`, `models`, `setTimer`, `onWake`, or `runtime.report(error, from_=ReportFrom("host", callback=...))`. |
| `listener_error` | — | A commit, close, watch, view, graph or document listener raised. |

There is no `task_parked` (Pi 1.5).

## `runtime.report`

`TaskRuntime.report(error, from_=None)` forwards a non-fatal failure with the
running task: without `from_` a `task_error` (the task's extension); with
`ReportFrom("extension", extension=...)` an `extension_error`; with
`ReportFrom("host", callback=...)` a `host_error` (U36). It raises once the
invocation ended, as every runtime call does.

## Containment

* `safe_report`: a sink's `Exception` is dropped and the next report still
  arrives; a process-control `BaseException` propagates as the Session
  documents. The scheduler also drops a sink's `CancelledError`.
* `safe_now` (Pi `safeNow`): a raising host clock (`Session(now=...)`,
  `TaskScheduler(now=...)`) is reported once (`host_error`, `now`) and wall
  time serves; later raises are not reported.
* A storage failure inside a commit reaches the sink after the Session is
  sealed, so a sink that calls back finds it failed.
* Settings that raise (context retention) are reported (`settings`) and the
  retention is 0, as in Pi. A settings getter that raises when a phase or
  `Conversation.agent()` resolves the agent is reported (`settings`, with
  the task in a phase) and raises on: the defaults would select extensions
  the host's settings exclude. The phase then faults. The same holds for a
  `pi.compaction` definition's settings getter, read when a compaction
  selects or retries and when a generation checks its thresholds.
* A deferred job whose provider cancellation raises reports `models` with
  the exception the provider raised. A saved checkpoint the provider
  cannot be rebuilt from is refused locally: nothing is cancelled and
  nothing is reported.
* The scheduler's clock and settings reports go through the scheduler's
  own delivery, which also drops a sink's `CancelledError`.
* A raising `Session(document_retention_ms=...)` getter falls back to the
  default silently, as Pi 1.5.0's Session does (its `documentRetentionMs`
  getter is caught without a report).

Adapter failures during admission, propagation or publication report
`host_error` with callback `telemetry`. Failures recording a report's
own event or counter are dropped to prevent recursion.
[Durable telemetry](durable-telemetry.md#conversation-admissions)

## Sites native does not have

Listed here and in DE39f's declared differences, not invented:

* `registry`: pipy's `Registry` is pipy's own class and does not run host
  code when snapshotted.
* `task_error` for a failure running a task (Pi `#start`): native's scheduler
  fails the Session on a failed step commit (`storage_failed`).
* A failed progress commit of a tool or generation (Pi reports `task_error`)
  is retained into the tool's outcome natively.
* Pi's `afterResponse` hook is not adapted natively; generation hook failures
  are reported for the adapted hooks.

The headless (`--format text`) and TUI product hosts show each report as
one content-free line (DE39f); see
[the product report line](durable-telemetry.md#reports-and-the-product-report-line).
