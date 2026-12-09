# DE29 — durable compaction tasks

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
spec §8.7 (Compaction), §8.3 (generation thresholds and overflow), §8.2
(`pi.live` compaction status and failure), §6 (write submissions and stale
heads) and §5.4/§5.6 (restart limit, sleeps); code `harness/compaction.ts`,
the compaction parts of `harness/generation.ts`, `harness/live.ts` and
`harness/harness.ts` (`Conversation.compact`), and pi-ai
`utils/estimate.ts`. Tests: `test/harness-compaction.test.ts` (Memory and
SQLite), `test/examples/24-compaction.ts`. Plan row
[DE29 / DE28](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P30 (compaction), P18 (overflow compaction) and the compaction
part of P19 (compaction spend), which stay OPEN until the pinned comparison
closes them ([parity gap](2026-11-30-durable-parity-gap.md)). Release 1.5
bridge rows U01 (restart-limit failure into `compactionFailure`) and U51
(the `trigger` field and placement while a run waits for after-run tasks).
Docs: [Durable compaction](../durable-compaction.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What main already has

- Context derivation at a cutoff with head markers, edits (also those an
  older in-range marker carries), excluded stop reasons and call-order tool
  results (`context.py`, DE20). A compaction summary is already an ordinary
  head marker there: any entry whose `head` is an earlier entry ID.
- Raw history reads that compaction never changes (`entry_reads.py`, DE20d).
- `pi.compaction` is a reserved built-in task name (`registry.py`,
  `definition_generation.py`) and `beforeCompact` is the only hook a
  compaction may select (`hooks.py`); nothing executes the task.
- Resolved host settings carry `compaction` with Pi's defaults
  (`enabled`, `reserveTokens` 16384, `keepRecentTokens` 20000,
  `backgroundTokens` 32768) and pass `modelOverrides` through unchanged
  (`agent_settings.py`, DE21b). Nothing reads them.
- Write submissions with a `head`, placed at the `postTools` and `final`
  boundaries; a write whose head is older than the newest placed head
  settles `unanswered`/`stale` (`inbox.py`, DE19a/b). The inbox refuses
  `pi.*` kinds for host writes (`supported_write`).
- Generation retry and backoff on a stored deadline and the
  `pipy.usage` ledger (`generation.py`, `generation_backoff.py`, DE17).
- `pipy.live` with `runFailure` (`submissions.py`).
- The ordinary (non-durable) loop has its own mechanical compaction
  (`native/agent/history.py`: drop whole user groups by count and bytes,
  4 characters per token). It is not Pi 1.5 durable compaction: it writes
  no summary and estimates with an older pi-ai rule.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE29a | Pure compaction core: the per-model policy, the Pi 1.5 token estimate, range selection, the summarized messages, the serialized transcript and summarization prompt, the context estimate and the summary entry draft. No task, no request. | main | Implemented |
| DE29b | Manual compaction when idle: `pi.compaction` version 1 definition and checkpoint codec with the pinned `SummaryRequest`, `compact(instructions)` admission in one commit, `pipy.live` compaction status with `trigger`, `select` → `summarize` → place through a `compaction:<taskId>` write, usage in the classifying commit, provider session ID before the request, `no_model` and nothing-to-compact outcomes. | DE29a | Implemented |
| DE29c | Placement while busy and competing summaries: queued summary at the next `postTools`/`final` boundary and while a run waits for after-run tasks (U51), stale on a reset or a newer cut, furthest cut wins, two summaries in one boundary, follow-ups of a failed run, conversation abort vs. a queued summary, idle waits include the task, inbox ordering. | DE29b | Implemented |
| DE29d | Outcomes and recovery: `beforeCompact` decisions (first wins, decline, summary, a throw reported and skipped, work the hook created), retryable errors with the pinned request and a durable backoff, `model_error` variants, `compactionFailure` record and its removal, restart-limit failure (U01), faulted and orphaned cleanup, blocked compaction across reopen. | DE29b | Implemented |
| DE29e | Background threshold compaction: generation preparation estimates the context, starts a conversation-owned background compaction above `contextWindow - reserveTokens - backgroundTokens` when none is listed (checked in the preparation commit), background abort semantics, per-model overrides at the threshold. | DE29c, DE29d | Implemented |
| DE29f1 | Blocking threshold compaction: the generation owns and waits for its compaction, which appends directly; the request is sent once afterwards (also after a decline or nothing found under a changed policy); failure, direct abort and fault fail the run with `model_error`; Esc aborts both, the compaction first; a blocking summary wins over a background one. Generation checkpoint gains `compacted`/`threshold`. | DE29e | Implemented (Esc open, see notes) |
| DE29f2 | Overflow compaction: an overflow error starts a blocking compaction and retries the same attempt without the error entry; a second overflow, a disabled policy, a failed or aborted compaction fail the run with the overflow text; silent overflow and a `length` stop are ordinary answers; the retry budget is kept; estimates ignore usage measured before a summary placed mid-run. | DE29f1 | Implemented |
| DE29g | Observation (needs DE28): compaction status in document watches and windowed conversation views, a late joiner sees a summarizing compaction and its retry backoff, the summary appended to the conversation view in place, the preparation commit listing a background compaction; product/RPC/TUI surfacing of `/compact` on a durable store; P30 pinned comparison phase. | DE28, DE29f2 | Observation implemented; product wiring moved to DE29h |
| DE29h | Product wiring: the profile's `pi.compaction` definition registered by product schedulers and inspection, a `settings` policy option (default Pi's with `enabled: false`), the preflight admitting live compactions, `compact(instructions)` driving one to its outcome, sync SDK, RPC `compact`/`isCompacting`, TUI `/compact`, SIGKILL through the product. | DE29g, DE30d | Implemented |
| DE29i | P30 comparison phase: a pinned Pi 1.5.0 `harness-compaction` trace (manual, nothing to compact, retried, failed, second, overflow, blocking and background) compared with the native product's `compact()` on Memory, SQLite and reopen; P30/P18/P19 ledger updates; the summary and reset admissions share one write admission (parked DE30d follow-up). | DE29h, DE30d | Implemented |

Order: DE29a first (every later slice selects and serializes through it).
DE29b before DE29c and DE29d (both need the task). DE29e needs DE29c's busy
placement and DE29d's failure record. DE29f1/f2 change the generation and
come after the conversation-owned paths. Only DE29g depends on DE28
(views/watches, built in parallel); every earlier slice reads committed
documents through `Session.snapshot`, inspection or Storage, never through a
watch or view. Each slice is sized for about three hours; DE29c and DE29f1
may split again at their natural seams (busy placement / abort, threshold /
Esc) if the review finds them larger.

## Design decisions

Decided here, without an owner question, and to be revisited only with a
reason recorded in the slice that changes them.

1. **Own modules.** `scheduler.py` (2451 lines) and `session_core.py` (2450)
   stay strictly below 2452 lines and `generation.py` takes no compaction
   logic: DE29a adds `compaction.py` (pure functions only); the task
   (DE29b–d) goes into `compaction_task.py`, the generation hooks
   (DE29e/f) into `generation_compaction.py`. Each touches the existing
   modules only at a call site.
2. **The Pi 1.5 estimate, not the ordinary loop's.** Range selection and
   thresholds use pi-ai 1.5 `estimateMessageTokens` (3.5 characters per
   token, rounded up, UTF-16 code units as JavaScript counts `length`,
   4800 characters per image, tool calls as name plus compact
   `JSON.stringify` of their arguments, system messages as their text and
   sections joined by blank lines plus the JSON of added and removed
   tools). The ordinary loop's `history.estimate_message_tokens` (4
   characters per token) is unchanged: changing it would move the
   ordinary loop's defaults. Native system tool declarations stringify as
   `{name, description, parameters}`; native carries no other tool fields.
3. **Reuse the native policy values.** The durable policy is the resolved
   host setting `compaction` (DE21b), whose names and defaults equal the
   ordinary `settings.json` `compaction` keys. `modelOverrides` keyed
   `provider/modelId` override field by field, as Pi `compactionPolicy`.
   Bridging a user's `settings.json` into the durable host settings belongs
   to the product surfaces (DE42/DE43), not to DE29.
4. **Selection is ported, not extracted.** The ordinary loop's selection
   (`compact_agent_history`) cuts at user-group boundaries by count and
   bytes and has a different contract; DE29 ports Pi `selectCut` as a pure
   function over the native `ContextView`, so both loops keep their
   behaviour. Extracting a shared kernel is left to the DE44 default switch.
5. **Summarized messages use Pi's ordering.** `summarized_messages` orders
   the contributions before the cut with `order_tool_results`, as Pi does,
   not with the native DE08 round index that generation may use; a round
   whose results moved is still summarized in call order.
6. **Serialization of native messages.** User text is the message text;
   assistant text is its ordered text blocks joined by newlines (an
   assistant with an empty default layout has no text block, as Pi); tool
   calls print `name(key=<JSON.stringify(value)>, …)` from the parsed
   argument object in JavaScript property order (array-index keys first,
   ascending, then insertion order). Arguments that do not parse as a JSON
   object, or nest deeper than Python's recursion limit, print and count
   their raw text (Pi arguments are always objects; native stores the
   text); a tool schema likewise. JSON follows `JSON.stringify`: compact
   separators, non-ASCII kept, numbers as JavaScript prints them (an
   integer literal too large for a double is `null`, as JavaScript's
   `Infinity`, also beyond Python's 4300-digit conversion limit),
   lone surrogates escaped. A tool result's text is its text blocks joined
   by newlines and is truncated to 2000 UTF-16 code units with Pi's
   `[... N more characters truncated]` note; where the 2000th unit would
   split a surrogate pair, native cuts before the pair (one unit shorter,
   `N` one larger), because a lone surrogate cannot reach a provider.
7. **Summary entry.** `pi.compaction`, `head` = the first kept entry,
   one user message with Pi's wrapper text and `data.reason`. Native user
   messages carry no timestamp. A summary longer than the native user
   message limit (256 KiB) cannot be a native message; the draft refuses it
   with `ValueError` and DE29d decides how a hook-supplied summary that long
   fails the task (a summarizer answer is bounded by `maxTokens`).
8. **Paid request accounting (DE29b).** As Pi: a summarization attempt cut
   off by a crash or abort has no committed response, so it adds no usage;
   recovery resends the pinned request once per cut until the restart
   limit. The SIGKILL cuts in DE29b–d pin exactly one resend per cut, never
   two, and no request after the classifying commit.
9. **Host writes stay refused.** The inbox keeps refusing `pi.*` kinds
   from hosts; DE29b admits the compaction's own write through an internal
   path that only `compaction_task.py` calls.

## DE29a acceptance

`tests/durable/test_compaction_core.py`, ported from Pi
`harness-compaction.test.ts` with native canonical messages:

- **Range selection** ("range selection", ten cases, pure, over views built
  as the Pi helper builds them, `order_tool_results` included): the §8.7
  example cuts at index 3; a cut at a user entry; an assistant in the middle
  of one long tool run, never a tool result; never at a display-only entry
  where the budget is reached (#10407), both budgets; a huge last tool result
  kept with its assistant; never at a system entry or an excluded error or
  aborted answer; edited contributions (an omitted entry adds nothing and is
  no candidate); not at a user entry that a result of the preceding call
  still follows; nothing when the budget is never reached or only the marker
  precedes the cut; an earlier summary marker summarized first.
- **Serialization** ("writes a transcript, truncates tool results, and omits
  system messages and thinking"), plus native: arguments in key order with
  `JSON.stringify` numbers and property order, unparseable, oversized and
  deeply nested arguments (never an exception), the surrogate-pair cut,
  the summarization prompt with and without instructions.
- **Estimate** (native, pi-ai 1.5 values): user, assistant with thinking and
  a tool call, tool result with an image, system message with sections and
  tools, UTF-16 counting; `estimate_context` uses the newest measured
  assistant after the head marker plus estimates after it, ignores usage
  measured before the marker, and adds the planned messages.
- **Policy**: defaults, harness-wide settings, a `modelOverrides` entry over
  them field by field, an override for another model ignored; `max_tokens`
  is `min(floor(0.8 * reserveTokens), model maxTokens)` with the model value
  only when positive ("caps maxTokens at the model's output limit").
- **Stored contexts** over Memory, SQLite and the reopened SQLite store:
  - "context contributions — apply edits carried by an older head marker in
    the range": the selection with `keepRecentTokens` 1 summarizes
    `[User]: H` and `[User]: a`, never the omitted entry;
  - a summary entry drafted from a selection and appended through a Session
    commit becomes the head marker, the next context starts with the
    wrapped summary followed by the kept entries from `firstKept` on, and
    raw history still holds every entry;
  - "summarizes the previous summary in a second compaction": a second
    selection over that context summarizes the wrapped first summary first;
  - the reopen leg derives every view again from the reopened store and
    selects and serializes the same cut and text.

No paid request exists in DE29a, so it has no SIGKILL cut; DE29b owns the
first one. Without the change every case fails at import (the module does
not exist). Defaults are unchanged: nothing calls the core yet.

## DE29b notes

Landed in `compaction_task.py` (generation, scheduler and Session modules
untouched); tests in `tests/durable/test_compaction_task.py` (Memory,
SQLite, in-process close and reopen) and
`tests/durable/test_compaction_task_sigkill.py` (SQLite child killed while
the summarizer answers, and before and after the classifying COMMIT).
Without the change both fail at import. Decided here:

1. **Definition.** `define_compaction(spec, ...)` takes the generation's
   construction inputs and a `settings` source for the policy. It
   summarizes with its `spec`: native has no per-conversation model getter
   (`generation_agent`), so the agent's model is not read. `spec=None`
   fails every compaction `no_model` ("No model is configured"); a pinned
   model that differs from the definition's after a reopen fails it with
   "Model provider/id is not available".
2. **The pinned request.** The `summarize` checkpoint holds Pi's
   `attempt`, `model`, `maxTokens`, `tail` and `firstKept`, and `provider`,
   the prepared provider settings of the generation (DE07). They carry
   what Pi's `thinkingLevel` and `streamOptions` carry and the credential
   material reference, whose ID a task memo fixes. The prompt is not
   stored: `summarize` derives it again at `tail`.
3. **Request shape.** The single-turn `system_prompt`/`user_prompt` form, so
   no 256 KiB message limit applies to the serialized transcript. Native
   adapters take no per-request output limit: `maxTokens` is pinned but not
   sent (the ordinary loop's summaries are the same). The provider session
   ID is created in its own commit before the request when absent.
4. **Classification.** No retry yet: every answer that is not a summary
   fails `model_error` with Pi's `summaryFailure` text; a summary longer than
   a native user message fails `model_error` too. `compactionFailure` is
   recorded and removed as in Pi. Usage goes to `pi.usage.models` only (no
   generation settlement key).
5. **Placement.** An internal admission mirrors Pi `admitSubmission` for
   the write: idle with an empty inbox it places or settles `stale`;
   otherwise it queues. DE29c owns queued summaries: until then
   `prepare_boundary` settles one `unanswered`/`not_supported`, and an idle
   admission does not drain an inbox with items.
6. **Restart limit.** `pi.compaction` is not in `LIMITS_RESTARTS` yet, so a
   compaction cut off `restartLimit` times faults through the generic rule
   and its status stays listed; DE29d adds U01 and the faulted/orphaned
   cleanup. Each cut before the limit resends the pinned request once.
7. **Hooks.** `beforeCompact` is not run (DE29d).

## DE29c notes

Landed in `compaction_placement.py` (the summary admission moved there from
`compaction_task.py`); `inbox.prepare_boundary` accepts a queued summary at
its call site, the completed projection skips a placed summary and the
product binding accepts a compaction as the placer of a run's first input.
Scheduler, Session and generation modules are untouched. Tests in
`tests/durable/test_compaction_busy.py` (product runs over Memory and
SQLite, dispatch-free reopen; abort and idle waits on a plain store) and
`tests/durable/test_compaction_busy_sigkill.py` (a busy and a draining
compaction killed while the summarizer answers and before and after the
classifying COMMIT, then the reopened product places the summary). Without
the change the product cases fail: the boundary settles each summary
`not_supported` and an idle summary stays behind kept items. Decided here:

1. **Busy.** As Pi `live.run`: a live generation, or (product conversation)
   the latest run document still `active`, which covers a run held for
   after-run tasks or an operator retry with no live generation.
2. **Idle drain.** Pi's idle admission with queued items runs a `final`
   boundary and starts a run with the users it selects. Native starts it
   through `start_successor`, which needs the product's run template, so
   the drain runs only in the product binding's conversation; elsewhere
   the summary queues as in DE29b. A started run clears `runFailure`, as a
   product admission behind kept items does. `define_compaction` takes the
   host's `queue_modes` (default one at a time each); the product passes its
   own once it registers compaction (DE29g/DE42).
3. **Boundary check.** A queued `pi.compaction` write is usable only with
   exactly the summary draft's shape and a head that is an entry of its
   conversation (any kept entry, not only `pi.user` as for host writes: a
   cut may fall on an assistant). Everything else about stale heads, ID
   order and a queued reset is the existing boundary.
4. **Sequential scheduler.** One phase runs at a time and one scheduler
   owns a Session, so a compaction cannot summarize during an in-flight
   request (Pi's tasks run concurrently). It summarizes between phases:
   before the tool calls or after-run tasks the phase created, while the run
   is still busy. Pi's "a submission during summarization starts its run at
   once" therefore means admission at once and the request after the
   summarize phase; ports that need a summary ready during an in-flight
   request ("places the summary at the next final boundary" of a tool-free
   answer, "summary left queued by a failed run") are covered through the
   tool-round, after-run and kept-item windows instead. Concurrent
   scheduling is not a DE29 slice.
5. **Completed projection.** A placed summary projects nothing (as
   `pi.system`), so a product run that places one keeps its completed watch;
   DE29g appends it to conversation views in place.
6. **Conversation abort** needs no change: the compaction is foreground
   conversation work, and withdrawal keeps queued writes. The product has no
   conversation abort yet, so the abort cases run on a plain store.
7. **SIGKILL.** The classifying commit now may queue or drain; a cut before
   it resends the pinned request once, after it nothing, and the drain's
   run exists once.

## DE29d notes

Landed in `compaction_task.py` (hooks, the `retry` phase, the restart limit)
and `compaction_recovery.py` (the cleanup of a faulted or orphaned
compaction). Session and generation modules are untouched; the scheduler
changes only at call sites (`_run_ending` takes the fault message, the abort
candidate is awaited). Tests in `tests/durable/test_compaction_outcomes.py`
(Memory and SQLite, in-process close and reopen) and
`tests/durable/test_compaction_outcomes_sigkill.py` (SQLite child killed
while the first or second attempt is answered and before and after the
commit that records a retryable error, and a cut at `restartLimit` 1).
Without the change 24 of the 30 in-process cases and every SIGKILL case
fail; the controls (a non-retryable error, retries disabled, a cut below
the limit) pass either way. Decided here:

1. **Hooks.** `beforeCompact` is adapted. The handlers come from the
   scheduler's agent source (`scheduler_source`, as for tool tasks) and are
   checked at the start of `select`, so an unadapted hook refuses before
   anything else. They are asked after the cut is selected, before the
   request is pinned, with a read-only mapping `{reason, entries,
   messages, firstKept, instructions?}` (the entries before the cut and
   their summarized messages), the `HookApi` and the context. The first
   decision wins; later hooks are not asked. A decision is `None` (no
   decision), `{"decline": True}` or `{"summary": str}`; any other value,
   and a summary longer than a native user message (DE29a decision 7), is
   reported like a throw and the next hook is asked. A hook summary is
   placed in its own commit without usage and removes `compactionFailure`;
   a decline completes `{}` and keeps it (Pi `complete`). Decisions are not
   memoized: a cut before the consuming commit runs `select` and its hooks
   again. A task a hook creates under the compaction holds it `completing`
   after the placing commit.
2. **Retries.** The policy is the host setting `retry`, read after the
   answer (Pi `runtime.settings.retry`). Retryable means native
   `is_managed_retry_eligible`, the generation's classification of Pi
   `isRetryableAssistantError` (it also never retries an overflow or a
   quota error). The delay is pi-ai `retryDelayMs`. The classifying commit
   records the attempt's usage, adds `retry: {at, error}` to the status and
   sleeps with the `retry` checkpoint (the pinned request plus `until`).
   The `retry` phase sleeps again before `until`; otherwise it advances the
   status `attempt`, removes `retry` and resends the same pinned request.
3. **`model_error` variants.** Errors after the last retry, non-retryable
   errors and errors with retries disabled fail `Summarization failed:
   <error>`. Pi's `length` text has no native case: native answers carry no
   `length` stop and the request sends no `maxTokens` (DE29b decision 3),
   so a cut-short answer is a summary.
4. **Restart limit (U01).** `pi.compaction` joins `LIMITS_RESTARTS`: each
   phase fails `restart_limit` (`Compaction was interrupted once` or `N
   times in a row`) with `compactionFailure` instead of running again. The
   wake and migration rules that only the generation's run graph needs use
   the new `RUN_GRAPH_KINDS`, so a compaction stays ordinary work there.
5. **Scheduler outcomes.** Every site that writes `faulted` or `orphaned`
   for a compaction removes its status and records `compactionFailure`
   (Pi `settleSchedulerOutcome`): a phase or abort handler fault, and an
   orphan on abort (public or at reservation). An abort handler faulted at
   the restart limit only removes the status. A phase fault records the
   payload-free `Durable compaction state is incompatible` that native
   faults carry, not the raw exception text.
6. **Blocked.** A compaction stored by a newer version stays pending across
   reopen (inspection `unsupported`, `stored_version_newer`); aborting it
   orphans it `task_too_old` with its status removed and the reason as the
   failure.
7. **SIGKILL.** Each attempt's paid request is resent once per cut before
   the commit that classifies it and never after; a retry's sleep is
   durable, and at the limit a cut compaction sends nothing.

## DE29e notes

Landed in `generation_compaction.py`; `generation.py` changes only at its
call site (the estimate before, and the creation inside, the commit that
moves preparation to `request`), and `compaction_task.py` exposes the
settings source of a definition it built (`compaction_settings`). Session
and scheduler modules are untouched. Tests in
`tests/durable/test_compaction_threshold.py` (product runs over Memory and
SQLite with dispatch-free reopens; the idle wait and the aborts on a plain
store) and `tests/durable/test_compaction_threshold_sigkill.py` (SQLite
child killed at the preparation commit, before and after COMMIT, and while
the background summarizer answers). Without the call site the ten
threshold cases and all three SIGKILL cuts fail; the controls (nothing
starts when disabled, for a definition without a model or of another model, at `backgroundTokens` 0, without a cut, below the
threshold or for another model's override, and the background abort
semantics of the scheduler) pass either way. Decided here:

1. **Which definition and policy.** A generation has no compaction input of
   its own: it looks up the `pi.compaction` definition registered on its
   scheduler and reads the policy from that definition's `settings` source
   (Pi has one `runtime.settings` for both), for the generation's
   `NativeModelSpec` (native has no per-conversation model getter, see
   DE29b decision 1). The threshold runs only when that definition
   summarizes with the generation's model (Pi uses one model for both): a
   definition without a model would fail `no_model` and one for another
   model would select under that model's policy, on every turn (review
   round 1). Without a registered definition, or with one
   `define_compaction` did not build, nothing is estimated: defaults are
   unchanged, and product sessions, which register none, behave as before.
2. **What is estimated.** `estimate_context` over `runtime.context(cid,
   at=cutoff)`, the committed context of the request. On an agent's
   generation the `pi.system` entries are already appended at that point
   (native appends them in their own commit), so the view holds what Pi
   adds as planned entries; a seed's fixed system prompt is not an entry
   and is not counted, as in Pi.
3. **The preparation commit.** Native ends preparation with the commit that
   moves the checkpoint to `request`; the listing check and the creation
   happen there. A compaction admitted between the estimate and that commit
   suppresses the background one.
4. **Above the blocking threshold.** Until DE29f1, a context above
   `contextWindow - reserveTokens` starts a background compaction too and
   the request is sent unchanged; DE29f1 replaced that branch with the
   blocking compaction (the background check now starts nothing above it).
5. **Sequential scheduler.** The run never waits for the compaction, but
   one phase runs at a time (DE29c decision 4): the generation's request is
   sent first and the compaction summarizes after it, before later phases.
   A product `resume()` drains the compaction before it returns.
6. **SIGKILL.** A cut before the preparation commit prepares again and
   creates exactly one compaction; a cut after it finds the compaction and
   creates none; a cut while the summarizer answers resends its pinned
   request once. The generation's request is sent once in total. The
   product refuses to reopen around a live compaction it does not own, so
   the reopen finishes the cut compaction in a plain scheduler first, as
   the DE29c cuts do (DE29g/DE42 register compaction in the product).

## DE29f1 notes

Landed in `generation_compaction.py` (threshold, wait admission, wake,
outcome text); `generation.py` changes at its call sites (`prepare` reads the
waited outcome and the policy at its start, the capture or system-entry
commit may wait instead), `generation_run_end.py` routes the new wait and
wake next to the after-run drain, `checkpoint_codec.py` admits the two
checkpoint fields, `generation_agent.py` exposes the planned system drafts
and `compaction_task.py` appends an owned compaction's summary directly.
Scheduler and Session modules are untouched. Tests in
`tests/durable/test_compaction_blocking.py` (product runs over Memory and
SQLite with dispatch-free reopens; direct abort, conversation abort, the
competing background compaction and an in-process close and reopen on a
plain store) and `tests/durable/test_compaction_blocking_sigkill.py` (SQLite
child killed before and after the waiting commit, while the summarizer
answers, and before and after the commit that appends the summary). Without
the change 24 of 26 in-process cases fail; the controls (an override for
another model) pass either way. Decided here:

1. **Where the threshold is checked.** Pi estimates the view plus the
   planned `pi.system` entries before appending them. Native appends them
   in their own commit (DE29e decision 2), so the blocking check runs in
   that commit, over the context read there plus the drafts, and waits
   instead of appending; without an agent it runs in the capture commit.
   The system entries therefore follow the summary, as in Pi, and the
   prepare after the wait renders against the compacted context (a section
   whose earlier entry was summarized is shown again in full). The policy
   is read once when `prepare` starts (Pi reads `runtime.settings` there),
   so a policy changed while sections render reaches only the compaction's
   selection ("finds nothing under a policy changed after preparation").
   The background check of DE29e is unchanged except that it starts
   nothing above the blocking threshold or after a blocking compaction.
2. **Checkpoint.** The `prepare` frame gains the optional top-level fields
   `compacted` (the task ID) and `threshold: true`, always together; the
   generation version stays 2 (no stored record had them, and an older
   pipy reading one fails closed on the strict envelope). The request
   frame does not carry `compacted` yet: native never returns from
   `request` to `prepare` within a generation (a retry resends the request),
   so only DE29f2's overflow needs it there and adds it then.
3. **Waiting.** The native scheduler admits a generation's wait only for its
   tool round and its after-run drain (`scheduler.py` is at its line
   limit). The blocking wait joins them in `generation_run_end.py`:
   `run_end_wait` admits `prepare` → `waiting` with exactly one new pending
   `pi.compaction`, owned by the generation, `{reason: "threshold"}`, not
   background, and `on` = `[it]`, `allSettled`; `reconcile_run_end` sets the
   generation `pending` at the same checkpoint once that compaction is
   terminal. The compaction is ordinary work otherwise (DE29d decision 4).
4. **Outcomes.** As Pi `compactionFailure`: `failed`/`faulted` →
   `Compaction failed: <error.message>` (a faulted phase carries the
   payload-free fault text, DE29d decision 5), `orphaned` → `Compaction
   failed: <reason>`, `aborted` → `Compaction was aborted`; each ends the
   run through the failed-run path with `model_error` and that detail
   before any request. A completed compaction, with or without an entry,
   lets the generation prepare and send once.
5. **Esc is open.** Pi aborts the blocking compaction and then its
   generation on `Conversation.abort()`. Native conversation abort refuses
   every generation root (DE16l, `test_unsupported_scope_rolls_back_siblings`;
   the product exposes no abort, DE43c), in `prepare` as in any other
   phase, so the refusal rolls back and the compaction is not marked. The
   test pins that. Admitting a generation root waiting on its compaction
   into the ordinary owner cascade (owned children first, then the
   generation's abort handler, which already ends a `prepare` run
   `aborted`) belongs to the slice that makes conversation abort accept
   generation roots, not to compaction.
6. **Competing background summary.** On the sequential scheduler a
   background compaction cannot be in flight while the blocking one
   summarizes; the port holds it in its retry backoff instead (Pi "keeps a
   background summary queued through a retry backoff while a blocking
   compaction wins"), its cut earlier than the blocking one's, and its
   write settles `stale` when admitted after the blocking summary.
7. **SIGKILL.** A cut before the waiting commit prepares again and creates
   the compaction once; after it the generation stays waiting and the
   compaction recovers; the summarizer request is resent once after a cut
   while it answers or before the appending commit, never after it, and
   the generation's request is sent once in total, after the summary. The
   reopen finishes a live cut compaction in a plain scheduler first, as the
   DE29e cuts do (the product refuses one it does not register).

## DE29f2 notes

Landed in `generation_overflow.py`; `generation.py` changes at its call
sites (`_receive` hands a failed answer to the overflow check before the
retry classification, `_thresholds` reads an overflow's outcome, the
preparation commit takes its request frame from `_prepared`),
`checkpoint_codec.py` admits the new fields (`_compacted`), and
`generation_compaction.blocking_wait` hands an overflow wait to
`overflow_wait`. Scheduler, Session and compaction task modules are
untouched. Tests in `tests/durable/test_compaction_overflow.py` (product
runs over Memory and SQLite with dispatch-free reopens; the retry budget,
the direct abort and an in-process close and reopen on a plain store) and
`tests/durable/test_compaction_overflow_sigkill.py` (SQLite child killed
before and after the overflow commit, while the summarizer answers, and
before and after the commit that appends the summary). Without the change
22 of the 36 in-process cases and all five SIGKILL cuts fail; the controls
(disabled, no cut, after a blocking threshold compaction, a `length` stop,
silent overflow, another model's override, usage measured before a
mid-run summary) pass either way. Decided here:

1. **Classification.** Pi `isContextOverflow` with no context window (Pi's
   generation passes none), so only its error-message case applies:
   native `is_context_overflow_error_text` over `retry_error_text`, the
   text the retry classification reads (the sanitized message plus the API
   error type and code the provider lifted from the error body; a native
   message carries no body). The test wire raises the provider's status
   error as the default HTTP client does (`from_http_error`), because the
   JSON-client transport keeps only the status. The run's overflow text is
   the answer's error message (Pi `errorMessage ?? "Context overflow"`).
2. **Where.** In `_receive`, before the retry classification and in place
   of the `received` commit, as the retry path's `_charge`: Pi classifies
   in the commit after the response, so a cut before it leaves the answer
   unclassified and the reopened generation charges a cut-off attempt and
   requests again (as for any answer). Doing it in `settle` would save that
   request but no other answer path works that way.
3. **The error entry.** Appended as an attempt entry (`intermediate`, usage
   under `<request>:attempt-entry:<id>`), as a retried error's: the request
   identity's settlement key stays free for the retried answer. Pi appends
   an ordinary assistant entry; the context and the request leave it out
   either way (an error answer is not replayed).
4. **Checkpoint.** The `prepare` frame of the wait carries `compacted`,
   `overflow` (the text) and `attempt` (the overflowed attempt's number)
   and the request's identity; the request frame prepared after any
   compaction this generation waited for carries `compacted` (also after a
   blocking threshold one, which DE29f1 note 2 deferred to here), and
   `execution` with that attempt when it is not 1 (or with a deferred
   binding). Retry and poll frames copy it. The generation version stays 2
   (DE29f1 note 2). The settle frame does not carry it: only the request
   phase classifies.
5. **Policy and definition.** As DE29e decision 1: the registered
   `pi.compaction` definition must summarize with the generation's model;
   otherwise, or without one, an overflow takes the ordinary path. The
   policy is read when the answer is classified, for that model's
   `modelOverrides` entry; `contextWindow` plays no part.
6. **Waiting.** `overflow_wait` admits `request`/`poll` → `prepare` waiting
   on exactly one new pending `pi.compaction` with `{reason: "overflow"}`
   the generation owns, and only the frame derived from the current one;
   DE29f1's `wake_blocked` wakes it. The `prepare` after it fails the run
   with the overflow text unless the compaction completed with an entry
   (Pi), else goes on without a threshold compaction.
7. **Mid-run usage.** `estimate_context` already ignores usage measured
   before the newest head marker (DE29a); the product case (a background
   summary placed at `postTools`, the tool call's measured usage above the
   blocking threshold) pins it and is a control.
8. **SIGKILL.** A cut before the overflow commit requests once more and
   compacts then; after it the generation keeps waiting, the summarizer
   request is resent once after a cut while it answers or before the
   appending commit, never after it, and the retry is sent once, after the
   summary. Cuts while the retry answers are ordinary request cuts (DE17).
9. **Esc** stays out of DE29f2 (coordinator 2026-12-08): solved where
   generation roots join the conversation abort (DE16l/DE43c).


## DE29g notes

### Observation

Landed in `conversation_views.py` (one mounted kind more); compaction,
generation, scheduler and Session modules are untouched. Tests in
`tests/durable/test_compaction_observation.py` (plain store over Memory
and SQLite with in-process reopens: the status from start to end with its
retry backoff for a late conversation watch and document watch, also
while sleeping across a reopen; a summarizing compaction for a late
joiner; the summary appended in the value that drops the status; the
failure recorded in the value that ends a failed compaction and removed by
the next summary; concurrent compactions in task ID order; the summary
appended in place to a started watch),
`tests/durable/test_compaction_observation_product.py` (product runs over
Memory and SQLite through the DE29c `Product` rig: the background
compaction listed in the preparation commit, a threshold failure, the
blocking status until its summary precedes the answer, each also read by a
view of the reopened store) and
`tests/durable/test_compaction_observation_sigkill.py` (SQLite child that
observes the view, killed while the summarizer answers and before and
after the classifying COMMIT). Without the change 16 of the 18 in-process
cases and two of the three SIGKILL cuts fail; the controls (the summary in
place in a started watch, and the cut after COMMIT, whose reopened view
shows no status either way) pass. Decided here:

1. **`pipy.live` is mounted.** Native keeps its live state in `pipy.live`
   (run failure, compaction status); a view mounts it under that kind in
   the place of Pi's `pi.live` (`pi.agent`, `pipy.live`, `pi.inbox`,
   `pi.provider`, `pi.usage`). Pi's tests read `docs["pi.live"]`; the ports
   read `docs["pipy.live"]`. Renaming the document to `pi.live` would change
   stored kinds and needs the `run` field of U33 to be honest; it stays
   with U33. The DE28f comparison is unaffected: its scenario's live
   stand-in is not a mounted kind.
2. **No compaction-specific observation code.** The status, the failure
   record and the summary already change in the commits Pi changes them
   in (DE29b–f2); mounting the document is the whole change, so the tests
   pin the commit boundaries a view sees rather than new behaviour.
3. **Preparation commit.** Pi's case appends the planned `pi.system`
   entries in the commit that lists a background compaction; native
   appends them in their own commit before (DE29e decision 2), so the
   listing value appends nothing. The product rig has no agent; the test
   pins that nothing is appended there and that the user entry comes
   earlier and the answer later.
4. **SIGKILL.** A view shows committed state only: the child's view never
   sees the value that ends the compaction (an `after` cut dies between
   COMMIT and its publication), and the reopened view starts with what
   Storage holds. The paid-request rule is DE29b's: one resend per cut
   before the classifying commit, none after it.
5. **Esc** stays out (coordinator 2026-12-08, DE29f2 note 9).

### Product wiring (moved to DE29h)

Landed as DE29h (see the DE29h notes); the design below was its starting
point. At the time of DE29g it was not landed: product sessions still register no `pi.compaction`, refuse
`compact()` (`UnsupportedDurableCapability`) and refuse to reopen around a
live compaction (`foreign_live_task`); durable RPC `compact` stays
`incompatible` and `get_state` reports `isCompacting: false`. It is a slice
of its own (about three hours with its SIGKILL cuts and review), and it
changes the product preflight next to DE30d's reset work, so it follows
observation instead of riding with it. The design, decided here for that
step:

1. **Definition.** `DurableProviderProfile` builds the compaction
   definition from its captured generation inputs (`_compaction_definition`
   in `product_values.py`, beside `_bound_definition`), with the product's
   queue modes; the product scheduler (`_scheduler_for_run`) and
   `_support()` (inspection) register it next to the generation and tool.
2. **Policy and defaults.** A product `settings` option (a
   `HarnessSettings` value or getter) is the policy source. Without one the
   policy is Pi's values with `enabled: false`: manual `compact()` works
   (it ignores `enabled`), and no threshold or overflow compaction starts,
   so default product runs do not change. Bridging `settings.json` and
   flipping the default to Pi's `enabled: true` belong to DE42/DE44
   (owner question below).
3. **Preflight.** `_preflight_ownership` admits live `pi.compaction` rows
   of the conversation: conversation-owned ones, and one the selected
   generation owns while it waits on it (`waiting` with `on` = `[it]`, a
   `prepare` checkpoint with `compacted`). Any other live compaction stays
   `foreign_live_task`. The DE29c/e/f1/f2 SIGKILL tests then reopen the
   product directly instead of finishing the cut compaction in a plain
   scheduler first.
4. **`compact(instructions=None)`.** Admits through
   `compaction_task.compact` in one commit on the product's line, opens
   the scheduler as `resume()` does (refused `incompatible` without a
   selected run, whose catalog the scheduler needs), drives it until the
   compaction is terminal and returns its outcome (Pi's RPC `compact`
   result shape is the RPC layer's). Busy admission follows DE29c: while a
   run is active the summary queues for its next boundary.
5. **Surfaces.** Sync facade, RPC `compact` (mapped through
   `_PRODUCT_CONTROLS`), `get_state.isCompacting` from the mounted
   `pipy.live` (`compactions` non-empty) and the durable TUI `/compact`.
6. **Tests.** Product `compact()` over Memory and SQLite with dispatch-free
   reopens; reopen around a summarizing, a sleeping and a blocking
   compaction; SIGKILL while the summarizer answers and before and after
   the classifying COMMIT through the product (one resend per cut before
   it, none after); default product runs start no compaction.

Owner question (recorded, not blocking): should durable product sessions
default to Pi's `compaction.enabled: true` once `settings.json` is bridged
(DE42/DE44)? Recommendation: yes at the DE44 default switch, together with
the ordinary loop's switch, not before.

### P30 comparison phase

Not part of DE29g; landed as DE29i (see the DE29i notes), after the product
wiring, whose `compact()` gives the scenario a native driver equal to Pi's
`Conversation.compact`.

### DE29g review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `75c88298`) over the observation commit: round 1 CLEAN, no items.

## DE29h notes

Landed in `product_compaction.py` (policy default, which live compactions
a product admits, the `DurableCompaction` value) and
`DurableProviderProfile._compaction_definition` (`product_values.py`); the
facade changes at its sites (`durable_product_api.py`: registration,
preflight, admission gates, `_run`/`_wait_result`, `compact()`), the sync
SDK, `durable_rpc.py` and `durable_tui.py`. Scheduler, Session, generation
and compaction task modules are untouched. Tests in
`tests/durable/test_compaction_product.py` (product over Memory and
SQLite with dispatch-free reopens: idle compaction and the next request,
instructions, the default policy, settings reaching the overflow check,
`compact()` during a `resume()`, refusals, a failed compaction, reopen
around a pending, a sleeping and a blocking compaction, the runs a drain
starts, a run a host admits meanwhile, a changed catalog, a resume
without a profile),
`tests/durable/test_compaction_product_sigkill.py` (a product child killed
while the summarizer answers and before and after the classifying
COMMIT; the reopened product's `resume()` finishes it),
`tests/durable/test_durable_tui_compact.py`, and additions to the RPC and
sync SDK tests. Without the change 20 of the first 22 in-process product
cases fail (the two controls, an overflow under the default policy, pass
either way); of the six cases review round 1 added, the four for the
admission preflight and the profile-less resume fail against the round-1
code, the host-run case fails with the follow gate removed and the drain
case (its second run holds a tool round) fails with the chain follow
removed; every SIGKILL cut fails (the product refuses the `settings`
option). Decided here:

1. **Definition and registration** as DE29g's design: built from the
   profile's captured generation inputs (it summarizes with the profile's
   model, so the generation's threshold and overflow find it, DE29e
   decision 1), registered by the product scheduler with the queue modes
   it captures and known to inspection. The DE29c rig replaces the
   product's definition with its own instead of adding a second one.
2. **Policy.** A `settings` option on the async and sync factories (a
   `HarnessSettings` value or getter, refused before any store otherwise);
   default Pi's values with `enabled: false` (coordinator 2026-12-08: the
   switch to `true` waits for DE44). The product reads `compaction` and,
   for the summarizer's retries, `retry`; it does not bridge
   `settings.json` (DE42/DE44). `HarnessSettings` and `DurableCompaction`
   are exported from `pipy_harness.sdk`.
3. **Preflight and gates.** `_preflight_ownership` admits live
   conversation-owned compactions and the one the selected generation
   waits for (`waiting` on exactly it with a `prepare` checkpoint carrying
   `compacted`), and reads no round for such a generation; any other live
   compaction stays `foreign_live_task`. The admission gates no longer
   refuse an input beside a live conversation compaction (Pi admits beside
   it); every other live task still refuses `incompatible`.
4. **`resume()` drives live compactions.** The conversation's live
   conversation-owned compactions found when `resume()` starts open the
   scheduler even for a terminal run, and `resume()` returns once they are
   terminal (a reopen after a cut; a compaction sleeping in its backoff).
   A `resume()` without a profile cannot run them and ignores them: a
   terminal run still returns its committed result (review round 1).
   Compactions a run creates while it executes keep DE29e's rule: the run
   does not wait for them.
5. **`compact()`.** Idle (no `resume()` executing), under the product
   control: the admission commit checks the selection, a run exists
   (`no_input`, `selection_required` as `resume()`) and that the latest
   run is not active (`busy`: a held or reopened run is `resume()`'s), and
   runs the preflight the drive makes (foreign live work
   `foreign_live_task`, a changed tool catalog `incompatible`), so every
   refusal comes before the write (review round 1); then `_run` drives the
   scheduler until the compaction is terminal, without the deferred
   boundary `resume()` commits first: a summary that drains kept items
   starts their run itself (DE29c) and the call follows that run and the
   runs its ending starts (first input entry placed by the compaction or by
   a followed run's generation), but no run another admission started
   meanwhile (a host `commit()`): once the compaction is terminal the call
   pauses the scheduler, so such a run keeps at most the phase already in
   flight and `resume()` executes the rest (review round 2). The wait reads
   its compactions before the run state: the drain commits the
   compaction's end and the run's start together, so a terminal compaction
   read first means the successor read sees the drained run (reading them
   the other way round lost that run now and then). While a `resume()`
   executes, the admission happens beside it (no busy refusal) and the call waits on
   commits; when that resume returns with the compaction still live it
   takes the control and drives it (a refusal of that drive's preflight
   comes after the write; the running resume preflighted the same store).
   The value is the terminal outcome
   (Pi's RPC `compact` awaits the result too); refusals are payload-free
   `DurableProductError`s, a closed store `closed`. Superseded in part by
   DE43c3 ([DE43 slices](2026-12-02-durable-de43-slices.md), DE43c3): a
   host `commit()` now refuses a fresh start while a `compact()` executes
   or is pending, so no host-admitted run starts meanwhile; the call
   follows the runs any compaction's summary starts and, after its pause,
   any newer run; and a `compact()` admitted during a `resume()` drives
   only when the latest run is inactive once that resume returns,
   otherwise it waits for the next explicit `resume()`.
6. **Surfaces.** RPC `compact` runs on the loop (other commands are served
   meanwhile, EOF waits for it as for a run) and answers Pi's
   `CompactionResult` fields or `compaction <status> (<reason>)`;
   `isCompacting` reads the committed `pipy.live` (not the view, which
   mounts the same document). No `compaction_start`/`compaction_end`
   events: the event projection shows committed rows, and a compaction
   event projection is not part of DE29h. The TUI's `/compact
   [instructions]` shows the outcome as one notice or error line.
7. **SIGKILL.** A product `compact()` cut while the summarizer answers or
   inside the classifying commit before COMMIT resends the pinned request
   once when the reopened product resumes; after COMMIT nothing is sent;
   one summary, its spend once, no generation request. The DE29c/e/f1/f2
   SIGKILL tests keep finishing the cut compaction in a plain scheduler
   (their assertions do not change); `test_compaction_product.py` pins the
   product reopen around pending, sleeping and blocking compactions.
8. **Esc** stays out (coordinator 2026-12-08, DE29f2 note 9).

Review (`claude-review-loop`, claude-opus-5-5, high): round 1 over
`66f8651b` found the admission refusals after the write, the profile-less
resume and the unconditional successor follow (fixed in `04d026d2`);
round 2 found the follow gate untested and the drained run's own
successors skipped (fixed in `fd221d9f`, with the read-order race the
stronger drain test exposed); round 3 (baseline `04d026d2`) CLEAN, no
items. Durable area and guards: 12179 passed, 23 skipped.

Open: the P30 comparison phase (landed in DE29i); bridging `settings.json` and the
`enabled: true` default (DE42/DE44); `set_auto_compaction` and
compaction events over RPC; a refusal of the busy-path drive's preflight
comes after the write.

## DE29i notes

### Comparison phase

The Pi case `scripts/durable_reference/cases/harness-compaction.mts`
drives Pi's Harness with the faux provider through `Conversation.compact()`
in eight scenarios of `harness-compaction.test.ts`: `manual` (three turns,
`compact("focus on files")`, the next turn starts with the summary),
`nothing` (one short turn), `retried` (an `overloaded` error, then the
summary, with the pinned request resent), `failed` (a non-retryable error
records `compactionFailure`, the next summary removes it), `second` (a
second compaction summarizes the wrapped first summary), `overflow` (an
overflow answer, the overflow compaction, the same attempt retried without
the error entry), `blocking` and `background` (threshold compactions). Each
runs on MemoryStorage, on Node SQLite, and on Node SQLite closed and
reopened before every step; the case refuses to write a capture when the
three differ. The capture is
`tests/fixtures/durable/harness-compaction.expected.json`.
`tests/durable/test_compaction_comparison.py` runs the same steps through
the product session (`submit()`/`resume()` per turn, `compact()` per
compaction, the `settings` getter for a policy change) on Memory and
SQLite, each with and without a product close and reopen before every
step (24 cases), and compares every entry (kind, head as a position,
`reason`, messages, error answers), every summarization request (the
system prompt and the whole serialized prompt), the non-system messages
of every generation request, each `compact()` outcome, and after every
step the live compaction triggers, `compactionFailure` and the usage
ledger. Negative controls: fixture edits (a summary's head, a removed
`compactionFailure`, a usage step) and product mutations (no summarizer
spend in `pi.usage`, a changed focus line, no overflow classification)
each fail.

Decided here:

1. **Usage is normalized at the wire.** Pi's faux provider estimates
   usage from the prompt; native's fixture wire reports fixed usage. The
   case gives every Pi answer the native wire's usage (20 input, 10
   output, an error answer none) by wrapping `models.streamSimple`, so the
   ledger compares counted answers: a summarizer answer is charged once;
   an error answer (a retried attempt, a failed summarization, an
   overflow) carries no usage on either wire and adds nothing.
2. **Background placement.** Pi summarizes beside the run; native's
   sequential scheduler summarizes after the run's request (DE29e decision
   5), so Pi's background summary would land before or after the answer
   depending on timing (Memory and SQLite differed). The case holds Pi's
   summary until the run's answer settled, the order native always has:
   the summary is then placed idle, at once, after the answer.
3. **Declared differences** (masked in the test, each with its owner):
   Pi's `pi.system` baseline entries (the product session runs without an
   agent, DE29g decision 3, DE42); the error text after `Summarization
   failed: ` (native's OpenAI adapter gives its sanitized HTTP status
   text, no response body, DE17); and the `pi.usage` field spelling.
4. **Divergence: `pi.usage` field names.** Native's ledger stores
   `cache_read`, `cache_write` and `total_tokens` (and `cost.cache_read`,
   `cost.cache_write`) where Pi's `UsageDoc` stores `cacheRead`,
   `cacheWrite` and `totalTokens`; values agree. Renaming changes stored
   documents and their readers (inspection, views), so it is not done
   here; it stays open under P19 for the slice that aligns stored usage
   (DE45 storage format or a U-row of its own).
5. **What the trace does not cover.** Busy placement and competing
   summaries, stale placement behind a reset, `beforeCompact`, aborts, the
   restart limit and SIGKILL cuts need concurrent faux timing or a killed
   process; their Pi cases are ported one by one in DE29c–f2/DE29h on
   Memory and SQLite with reopen, which this phase does not repeat. Esc
   (DE29f1 note 5) stays open with DE16l/DE43c.
6. **Ledger.** P30 passes for everything but Esc, P18 for overflow
   compaction, P19 for compaction spend (with decision 4 open). The
   closure rule also needs `just test-full` and the pinned chain on one
   delivered revision, which the coordinator's integration provides; the
   ledger names what this phase passed and what stays open.

Reproduce the capture from the pipy root, with `snapshot` the verified Pi
1.5.0 snapshot ([reference runner](../durable-reference.md#reproduction));
it ran on Node 26.14.0 (the pinned 26.13.0 is not installed on the worker
host), and the same snapshot reproduced `watches-views` byte for byte:

```sh
cp scripts/durable_reference/cases/harness-compaction.mts "$snapshot/"
(cd "$snapshot" && node --import ./packages/coding-agent/src/experimental/source-resolver.ts \
  harness-compaction.mts) > "$snapshot/harness-compaction.json"
diff -u tests/fixtures/durable/harness-compaction.expected.json \
  "$snapshot/harness-compaction.json"
uv run pytest -q tests/durable/test_compaction_comparison.py
```

### Shared write admission (parked DE30d follow-up)

`admit_reset` (DE30d) repeated the admission of `admit_summary` (DE29c).
Both now call `write_admission.admit_write` (new module; the busy check,
the product binding read and `_run_active` moved there from
`compaction_placement.py`): busy or idle with items but no binding, the
write queues; idle with items, it queues and a final boundary runs in the
same commit, starting the run of the users it selects; idle with an empty
inbox, it is placed at once. Decided here:

1. `check_head` is the one difference in the shared path: a summary
   settles `unanswered`/`stale` behind a newer placed head, a reset (head
   `self`) never does.
2. The callers keep what differs around it: the summary's mandatory
   `compaction:<taskId>` key and its returned ID; the reset's optional
   request ID, its queue modes checked before any read, and the `done`
   record it returns when the boundary placed it. `admit_write` returns
   the created submission and the boundary's result.
3. No behaviour change: every existing summary and reset test passes
   unchanged (one race test patches the moved `_generating` at its new
   module). `tests/durable/test_write_admission.py` pins that both take
   the one function, with the head check only for a summary (Memory and
   SQLite with a reopened file); without the change it fails at import.

### DE29i review

The Opus review harness (`claude-review-loop`, claude-opus-5-5, effort
high, baseline `df98a34e`) over `12898f6d` and `5fb1a5cc`: round 1 CLEAN,
no items. Checks: the new comparison (24 cases) and admission tests five
times; the durable area and the repo-wide guards pass (the first durable
run found the ledger status cell and the pinned closures, fixed before
the commits).
