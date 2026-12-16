# DE25 — tool rounds, round controls and the product agent source

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/{generation,tool}.ts` (`startToolRound`, the
`tools` phase, `finishToolRound`, the generation abort, `ToolTask` version 3
and `isUnoffered`) and the tests `harness-tools` and `harness-turn-limit`.
Plan row
[DE25 / DE24](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P22 and P23, which stay OPEN until the pinned comparison closes
them. Bridge rows U42, U44 and U46. Docs: [Tools](../durable-tools.md#tool-rounds-de25a),
[Hooks](../durable-hooks.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

| Slice | Scope | Status |
| --- | --- | --- |
| DE25a | `tool_rounds.py`: every call of a round gets a `pi.tool` task in call order; unoffered calls are flagged and settle `tool_unavailable` in their own task through `afterTool` (U46); sequential rounds (host `tool_execution`, or an offered call whose agent tool declares `execution_mode="sequential"`) start one call at a time; an abort writes results for calls never started. `pi.tool` version 3, migrating stored version 2 records; sequential tools no longer held. | Implemented |
| DE25b1 | `round_settlement.py`: round settlement in call order (`finishToolRound`) without new tool controls: only an all-terminate round ends the run (product run `done` at the round's answer and its final boundary; `afterRun` held with reason `terminate`); the retained-terminate hold is gone (later and unoffered calls run, no `blocked` generation phase); `maxTurns`/`turn_limit` under `afterFailedRun` (U44). | Implemented |
| DE25b2 | Native tool control surface (`add_tools`, `handoff` on a tool result, stored on the result entry), `addTools` applied in call order, the last handoff's `pi.reset` continuing the run (U42). | Implemented |
| DE25c | The product agent source for catalog runs: `hold_run` for product runs (inputs `done` at the answer, `pipy.run` held for `afterRun`, the final boundary in `drain`'s ending commit). Design below. | Implemented (DE25c1, DE25c2) |
| DE25d | Nested abandonment left by DE24: the `abandonOnRestart` flag on nested tasks, nested results of ended calls into the caller document, a caller aborted during a nested call, the per-call signal, read-only recovery and adjudication of a caller owning ended nested calls. | Implemented |
| DE25e | Concurrent execution of a parallel round's tasks (out-of-order completions): option B, a bounded round lane in the scheduler. Design [below](#de25e-design-a-bounded-round-lane). | Implemented |

## DE25a acceptance

`tests/durable/test_tool_rounds.py`, real generations and tool tasks with
an agent source over Memory and SQLite:

- **Unoffered call (U46).** A round of `bash` (not offered) and `read`:
  two version 3 tasks in call order, the first flagged `unoffered`; `bash`
  never runs, its result `Tool bash is not available` is written by its own
  task, `afterTool` sees both results in call order, and the next request
  sends both in call order.
- **Parallel round.** Both tasks exist before the first result (one ID
  namespace: the second task's ID is below the first result's).
- **Sequential round.** With `bash` declared sequential, and with the host
  setting `tool_execution="sequential"`: each later task is created after
  the previous call's result; the calls run in call order.
- **Unoffered sequential tool.** A sequential tool the request did not
  offer does not make the round sequential.
- **Abort.** A sequential round whose first result terminates holds the
  rest (until DE25b); the generation's abort closure on that stored round
  writes `Tool bash was aborted` (`aborted`) and `Tool edit is not
  available` (`tool_unavailable`, unoffered) without creating a task, and
  the transcript keeps call order. Native has no public abort of a
  generation waiting on its tools (DE22d2), so the case calls the closure
  in a commit.
- **Kill mid-round** (SQLite, SIGKILL in a child process, the hook blocks
  after the kill). Cut in the first call's effect: on reopen the first call
  runs again under its key (safe), the second once. Cut in the second
  call's effect: the first call's committed result is not run again.
- **Migration.** A round admitted as a version 2 Harness wrote it (version
  2 tool tasks): the scheduler migrates both tasks to version 3 (identity)
  and the run completes.

Without the change: the version case fails, the unoffered, sequential and
abort cases fail (no task for the unoffered call; a sequential tool is
held `incompatible`; no unstarted slots), and the migration case fails
(the token stays version 2 and nothing migrates). The kill and parallel
cases pass on the old code too: they pin behaviour the change must keep.

Updated: `test_agent_generation.py` (the unoffered result now comes from
its task, text `Tool bash is not available`, code in the diagnostics) and
the version pins of the round fixtures. The archived-source joins
(`test_c2_historical_joins.py`, `test_tool_interrupted_sdk.py`) now pin
that a pre-DE25 native refuses a store the current harness migrated
(`unavailable`, no writes) and that the current harness then settles the
saved receipt without applying the effect again; a decision audited on a
version 2 task survives its migration; and adjudication over a header that
recorded a sequential tool as unsupported refuses the changed catalog
`incompatible` instead of `not_supported`. A terminate result holds a later
unoffered call like any later call until DE25b.

Native differences: Pi waits on the newest task of a sequential round;
native waits on all its tasks so far (the earlier ones are terminal, so
the wait is the same), because round validation pins the wait to the
round's task list. Pi's generation hands its run to a new generation at
each round end; native continues the same generation (see
[Logical round](../durable-tools.md#logical-round-and-graph-boundary)).

## DE25c design: agent tools and the recovery catalog in product runs

Coordinator decision (2026-12-03): design first. Pi 1.5.0 (`f9a26365`)
has one Harness with one registry; every generation reads `pi.agent`
through it, and `generation.ts` `answer`/`finishToolRound` call `holdRun`
(settle `run.inputs` `done`, keep `pi.live.run` with `afterRun: {}`),
`finish` stores `afterRun.tasks`, and `endAnsweredRun` applies the final
boundary, `endRun` and `startRun` in one commit. `endAnsweredCutOff` and
the abort handler end the run without the boundary and without a run
failure (`endRun` skips `runFailure` while `afterRun` is set). Native
product sessions have no agent source today: their offer is the seed's,
narrowed by the [recovery catalog](../durable-product-session.md#noninvoking-recovered-tool-resume-de13c1),
and `hold_run` refuses a product run.

**Agent source.** `create_durable_product_session` and
`open_durable_product_session` take `agent: AgentSource | None`, captured
like the profile and never persisted. With one, the product's scheduler
runs with it (DE23b: its registry supplies the extension tasks, which
`afterRun` creates) and the bound `pi.generation` reads the agent
(`agent=True`). Without one, nothing changes. A store whose run is held
reopens without an agent: its `finish` then asks no hook and ends the run
(Pi resuming with an empty registry); a `drain` waits for its tasks,
which then need a scheduler whose registry installs them.

**Tools: the catalog bounds the agent.** Product tool execution stays the
catalog's `pi.tool` (the saved, receipt-backed registrations); registry
tools are model declarations only (DE21c `DurableTool`). So the offer is
the agent's resolved tools, in the agent's order, that the authority
authorizes with the same declaration (DE21c `_offered`). For a product
generation the authority is the task seed narrowed by the current
recovery catalog (`RecoveryCatalog.next_snapshot` applied to the seed):
on an unchanged catalog that is the seed; on a narrowed one the agent can
never re-offer a tool the current catalog withdrew. A registry tool
outside the catalog is never offered (native deviation: Pi offers every
registry tool; widening the product catalog through the registry would
need receipts for unbound tools and is not planned). `add_tools` and
handoff (DE25b2) apply unchanged; `add_tools` naming a non-catalog tool
offers nothing.

**maxTurns.** Read from the phase's agent at the round end (DE25b1); a
product run at the limit ends `turn_limit` through its run failure
(`afterFailedRun` applies). Nothing product-specific.

**Hold (`hold_run` for product runs).** A product generation holds only
the run it controls (Pi `run.taskId === runtime.taskId`): the active
`pipy.run` keyed by its own ID. A generation that controls no active run
answers without holding, as Pi's `holdRun` returns `undefined`. In the
answer's (or the terminating round's) commit, read before the first
write: the placed inputs settle `done` with the answer (the round's
tool-calling assistant for `terminate`), `pipy.run` stays `active` with
`afterRun: {}` and `end` = the summary's `last` (DE19c boundary), and no
inbox boundary is applied, so queued items stay queued and the
conversation stays busy. The generation moves to `finish` as today.
`finish` stores `afterRun.tasks` with the created tasks (Pi). The ending
commit of `finish` without tasks and of `drain` (`_end_answered`) reads
the held run, prepares the final boundary (only with the saved catalog
unchanged, as every product boundary), sets `active: False`, applies the
boundary and starts the successor for the selected users. The cut-off
ending and the abort handler in `finish`/`drain` set `active: False`
without a boundary and without `runFailure`; the inputs stay `done`.

**Readers of a held run.** `active_run` (placed inputs) is not used for
a held run; a separate reader checks `afterRun`, `taskId` and inputs
settled `done`. Busy checks see `active` and so stay busy until the end,
as in Pi. The stranded-run repair never sees a held run: its generation
is not terminal. The product preflight admits the `drain` generation's
run-end children (owned, listed in its checkpoint) as live tasks of the
run. A linked retry generation that was handed an active run
(Pi `handOver`) holds it (DE25c2).

**Slices.** DE25c1: the agent parameter, the catalog-narrowed authority,
the product hold for answers and terminate rounds, its ending, cut-off
and abort, and the preflight; product stores are SQLite only, so the
cases run on SQLite with a reopen and one SIGKILL cut in `finish`. DE25c2:
a handed-over retry's hold, `onYield` continuations on product runs, and
busy product admission during a hold. (Inspection support for the
registry's run-end task kinds landed in DE25c1.)

## DE25c1 acceptance

`tests/durable/test_product_after_run.py`, real product sessions over
their SQLite store (product stores have no Memory backend), with an agent
source:

- **Agent option.** Anything other than an `AgentSource` refuses before a
  store exists.
- **Offer.** The request offers the agent's tools in the agent's order;
  a registry tool outside the saved catalog is not offered.
- **Answer holds.** While the run-end task runs, the input is `done` with
  the answer, `pipy.run` is active with `afterRun: {tasks}` and `end`, the
  generation waits; a follow-up queued then stays queued until the task
  ends, is placed by the final boundary after the task's entry and starts
  the next run, which `resume()` follows (that run holds and ends too).
  The hook sees `{reason: "answer", first, answer, last}`.
- **Terminate holds.** An all-terminate round: one request, input `done`
  with the tool-calling answer, `{reason: "terminate", ..., last: newest
  result}`, the run ends after the task.
- **maxTurns** 1 and 2: the run ends `turn_limit` (`"1 turn"`, `"2
  turns"`) after that many requests.
- **Reopen.** Closed while the run-end task runs, with a follow-up queued:
  the reopened product (same agent) runs the task again, never asks the
  first run's hooks again, then places the follow-up.
- **SIGKILL at the limit** (child process, killed inside the `afterRun`
  hook): reopened with restart limit 1, the `finish` cut-off ends the held
  run answered without asking the hooks: the input stays `done`, no
  `runFailure`, a follow-up queued before the resume stays queued, no
  second provider request.

Without the change seven of the eight cases fail (the agent option is
refused); the refusal case passes on the old code. With only the option
wired, the hold cases faulted (`hold_run` refused product runs, then a
fault ending read the settled inputs as invalid placed inputs).

Found while wiring: the completed projection refused the agent's
`pi.system` entries (now skipped like the DE41 seed); product inspection
reported the run-end task `unsupported`, so `resume()` returned `held`
(the registry's task kinds now join the support set); the product preflight
refused the run-end children as foreign live tasks; and a fault ending of
a held run must end it without a run failure (Pi `endRun` with
`afterRun`).

Not covered by a case in DE25c1: the narrowed-catalog authority (a fresh
run under a changed catalog is refused, so only the subprocess recovery
harness reaches it); the abort ending of a held run (native has no abort
of a generation waiting in `drain`, public or internal, as in DE22d2);
and the fault ending (`prepare_failure` on a held run), which no fixture
can provoke once the hold works. DE25c2 covers the first and the last
(below); the abort ending stays without a case.

## DE25c2 acceptance

`tests/durable/test_product_hold_cases.py`,
`tests/durable/test_yield_continuation.py` and
`tests/durable/test_product_agent_recovery.py` (Pi 1.5.0 `generation.ts`
`answer`, `takesContinuation`, `holdRun`, `handOver`, `finishToolRound`;
`live.ts` `endRun`; `types.ts` on busy input during `afterRun`):

- **Handed-over retry holds** (product, SQLite). A pre-DE18b store whose
  failed initial generation was retried; opening links the retry and hands
  it the active run. With an `afterRun` agent the retry's answer settles
  the input `done`, records its attempt, keeps the run active with
  `afterRun` and `end`; the run ends after the task, without
  `runFailure`. Also for an all-terminate round (reason `terminate`,
  `end` = newest result), and closed during the task and reopened: the
  task runs again, the hooks are not asked again, the run ends.
- **Fault ending.** The held run's ending commit raises once (injected):
  the generation faults; the run ends without `runFailure`, the input stays
  `done`, a queued follow-up stays queued. For the owner's run and for a
  retry's (whose attempt stays `done`).
- **Busy admission during a hold** (steer and follow-up): queued during
  the task, placed by the final boundary after the task's entry (with a
  queued write before it), starting the next run; a display-only write
  lands at once; `submit` refuses `already_admitted` (also with
  `when_idle="reject"`), `submit_continue` refuses `busy`. Superseded by
  DE43c3: `submit` now queues the input as a follow-up by default (`steer`
  with `when_busy="steer"`) and refuses `busy` only with
  `when_busy="reject"`; `submit_continue` still refuses `busy`.
- **Marked task** (coordinator decision 2026-12-03): a run-end task marked
  for abort whose abort handler waits; `resume()` sees it
  `abort_requested` and keeps waiting, then reports the run `terminal`.
- **onYield** (Memory and SQLite generations with an agent source): a
  continue appends the user message after the answer and the next request
  ends with it; `None` ends the run; a broken return is reported with its
  extension and the next hook's continue is taken; `maxTurns` 2 counts
  from the continuation (three requests, two without the reset); a taken
  continuation asks `afterRun` only for the last answer, with `first` the
  input. SIGKILL (SQLite, child process) inside the hook or right after
  the continuation's commit: one continuation entry, the hook asked again
  only after the first cut.
- **onYield in product runs**: the run continues in its generation, holds
  once at the last answer (`first` = input, `answer` = `last` = the last
  answer), the input settles `done` with the last answer, and
  `completed()` shows the continuation. A follow-up queued by the hook
  declines the continuation: the answer ends the run and the follow-up
  starts the next run, which continues once.
- **Catalog-narrowed agent offer** (subprocess recovery harness): started
  with an agent offering `unused, keyed, later` and killed in `keyed`'s
  effect, resumed cold under a catalog without `keyed`: the recovered
  request offers `unused, later` in the agent's order.

Without the change 19 of the 22 product and `onYield` cases fail (the
retry's hold faulted; the marked task returned `held`; `onYield` was
refused as unadapted). The owner's fault ending and the two busy-admission
cases pass on the old code: they pin DE25c1 and DE19 behaviour. The
catalog case passes on the DE25c1 code and fails with the narrowing
removed (the withdrawn `keyed` is offered); the turn reset fails with
`turnBase` ignored.

Updated: `test_durable_hooks` (the unadapted-hook cases use `afterTools`
and `afterResponse` now that `onYield` is adapted) and
`test_submission_settlement` (a resume running while a generation is
marked for abort now waits for the abort and reports `terminal` with
`aborted` or `faulted`, instead of `held`). The settle phase of a final
answer resolves the agent once for both `onYield` and `afterRun`, so the
per-phase settings read count is unchanged.

Native differences: Pi hands a continued run to a new generation
(`handOver`); native continues it in the same generation, as at a round
end, and records the turn base in `pi.generation.next`. A retry's hold
ends without applying the final boundary, as every retry ending (DE19c).
Continuations are text. Found while testing (pre-existing, not changed):
a legacy retry whose agent does not offer the tool the model calls stays
`held` in its `tools` phase after the unoffered result.

## Coordinator decisions (2026-12-02)

1. **No downgrade path** for `pi.tool` version 3: an older pipy refuses a
   migrated store, as Pi does after its version bump. Stated in
   CHANGELOG ("Changed") and [Tools](../durable-tools.md#tool-rounds-de25a).
2. **Tool tasks stay sequential natively** (option A below); parallel
   execution is revisited after DE26.

## DE25b1 acceptance

`tests/durable/test_round_settlement.py`, real generations, tool tasks and
an agent source over Memory and SQLite (Pi `harness-tools` "terminates
only when every result of the round asks to", "does not terminate on
terminate: false", and `harness-turn-limit`):

- **All terminate**, parallel and sequential: one request, the generation
  completes with the round's answer, both calls ran.
- **No hold**: a terminate result followed by an ordinary call, and by an
  unoffered call (`tool_unavailable` from its task): every call settles and
  the run goes on to the next request.
- **terminate=False** is a no-op.
- **afterRun**: an all-terminate round runs the hooks with `{reason:
  "terminate", first, answer: <round answer>, last: <newest result>}` and
  the run-end tasks, then completes.
- **Stored hold** (SQLite, reopen): a round a pipy before DE25b held
  after its terminate result (generation waiting, later task pending in
  `call`) runs the later call once on resume, settles in call order and
  sends the next request.
- **maxTurns** 1 and 2: the round reaching the limit ends the run without
  another request; an answer below the limit answers; terminate at the
  limit runs `afterRun` as a terminate; a turn-limit end runs no
  `afterRun`.

Without the change every case fails except `terminate=False` and the
answer below the limit, which pin behaviour the change keeps.

Updated: the hold tests (`test_tool_boundaries`, `test_inspection_compatibility`,
`test_completed_projection_values`, `test_product_session`,
`test_product_lifecycle`, `test_tool_rounds` abort case) now pin the
settled round. Native differences: native counts a run's turns as the
rounds its generation closed (no `LiveRun.turns`); a product run reads no
agent until DE25c, so its `maxTurns` and `afterRun` wait for DE25c; a
`blocked` generation stored before DE25b stays held.

## DE25b2 acceptance

`tests/durable/test_round_controls.py`, over Memory and SQLite (Pi
`harness-tools` "applies addTools", `harness-inbox` "continues the run in
a new context when a tool requests a handoff", `harness-turn-limit`
"writes a handoff's reset before ending", `harness-after-run` "the run's
last entry ... its handoff's reset"):

- **add_tools** appends to the agent's stored tool list (skipping held
  names) and the next request offers the tool; the add_tools of every
  result apply in call order, also in a terminating round.
- **handoff** writes one `pi.reset` (its own head, the handoff text as
  user message) after the round's results; the next request sends only
  that message; the last handoff in call order wins; a terminating round
  ends at the reset (`afterRun` `last` is the reset); a round at the turn
  limit writes the reset before ending; a generation without an agent
  applies the handoff and writes no agent document.
- **Product run**: the completed projection reads the reset and the run
  settles `done`, continuing or terminating.
- **Codec**: a result without controls encodes without the keys; controls
  round-trip; an explicit empty control is refused. **Validation**: a list,
  an empty name or a non-string handoff is refused.
- **Bound**: a handoff is bounded as the user message it becomes (256 KiB);
  an oversized one fails its call (no reset) and the run goes on.
- **Kill before settle** (SQLite, SIGKILL in the tools phase): after the
  reopen the controls apply once, no call runs again.

Without the change every case fails (26 collected; 23 before the bound
cases were added, all shown failing). Open (recorded in
[Tools](../durable-tools.md#round-controls-de25b2)): controls set by an
`afterTool` hook and returned by extension tools.

## DE25d acceptance

`tests/durable/test_tool_nested_abandon.py` (Memory and SQLite; the
restart cases kill a real process with SIGKILL from a commit hook that
blocks after the kill), with the DE24c cases in
`test_tool_nested_restart.py` and `test_tool_nested.py` updated for the
stored results. Each case against the pinned Pi test it follows:

| Native case | Pi 1.5.0 (`f9a26365`) | Result |
| --- | --- | --- |
| `test_a_restart_abandons_an_unsafe_callers_calls_and_stores_their_results` (SQLite, cut at the nested call's admission or in its effect) | `harness-nested-tools-restart`: "abandons a replay-unsafe caller's unfinished nested calls before they run again" | Same: flag set at creation, `abortRequested` with `abortReason: "restart"`, outcome `aborted` with `result: {kind: "nested"}`, codes `abandoned` / `interrupted`, details `{step: 1}` kept, no output value, the safe nested tool not rerun, the caller's interrupted error. |
| `test_only_the_calls_of_a_caller_that_cannot_rerun_are_flagged` | same file, "lets a replay-safe caller's … reattaches" (`abandonOnRestart` absent) | Same. |
| `test_an_open_that_never_schedules_marks_nothing` (SQLite) | "marks nothing when the reopened Harness never starts scheduling" | Same. |
| `test_a_caller_marked_during_a_nested_call_ends_it_with_an_aborted_result` | `harness-nested-tools`: "aborts nested calls with their caller", "rejects a nested call of an aborted caller" | Nested call: same (`aborted`, result in the caller document, code `aborted`); a later call is refused and admits nothing. Caller: native holds a marked model-issued call until its generation's abort closes the round (DE22d2), Pi settles it `aborted` at once. |
| `test_a_cancelled_wait_leaves_the_call_running_and_its_key_returns_its_result`, `test_a_cancelled_signal_admits_nothing` | "stops only the wait when a caller cancels it; the call runs on and its key returns its result" | Same (`NestedWaitCancelled` for Pi's rejected promise). |
| `test_read_only_recovery_reads_a_caller_and_its_nested_call` (SQLite, after the nested call settled or after its intent; an unsafe caller's flagged call cut in its effect) | `harness.inspect()` over the same states | Caller and live nested call are read as recoverable instead of `incompatible`. |
| `test_a_held_caller_owning_an_ended_nested_call_is_resolved` (product session: adjudicate `interrupted`, operator retry) | none (native adjudication) | The held caller is decided; the retry makes its nested call again under the new caller. |

Fifteen of the seventeen cases fail without the change (the import of
`NestedWaitCancelled` aside); the two safe-caller flag cases pin the
unchanged default.

### How it runs

`DurableNestedCalls` gets `abandon` from the caller's stored intent policy
and creates each nested task with `abandon_on_restart`. The scheduler's
existing reopen mark (`_abandoned_at_open`, DE16) marks such calls on the
first reservation pass; a marked nested call's owner is a tool, so
`ordinary_abort._drained` and `scheduler._ordinary_capture`
(`scheduler_nested.marked_callers`) now admit a nested call under a caller
with cancellation intent, `ordinary_abort.reconcile` marks the nested calls
of a marked tool task (`_mark_nested`), and the wake projection counts
them as cascade work. `settle_aborted_tool` writes a nested call's result
into its caller's document also without a receipt (`_store_ended`).
`execute` polls the call's `signal` while it waits. `tool_recovery.committed`
accepts a caller's own nested calls and reads a nested call against its
caller (`_committed_nested`); `inspection_support.matches` accepts a
nested call in its `call` phase; `adjudication_policy.decide` accepts a
held caller whose owned work is only ended nested calls.

## DE25d review round 1

The Opus review harness found one Warning: inspection still refused a
live nested call of a caller that cannot rerun, because `classify` refuses
any `abandonOnRestart` row, so a product resume of such a store could
report the run held. `_committed_nested` now reads a flagged, unmarked call
as the call its abandonment will end (case `unsafe-effect`, fails without
the fix). A call a scheduler has marked is reported `abort_requested` until
its abort ends it, as any marked task; the docs say so.

## DE25d review round 2

The Opus review harness re-read the delta: CLEAN.

## Not adapted in DE25d

- The abort handler of an ended nested call runs no `afterTool` hooks; a
  caller that ends its calls in its own commit (restart limit, policy
  drift, settlement) builds their results without hooks.
- A caller whose wait was cancelled still waits for that call before it
  settles (Pi aborts left-running calls at settlement); native keeps the
  DE24c join.
- A marked model-issued caller is held until its generation's abort, as
  any marked model-issued call (no public abort of a waiting generation,
  DE22d2).
- A nested call marked directly while its caller runs unmarked (no public
  path: native's public abort takes ordinary leaves) is not drained.

## Owner decision: concurrent parallel rounds (DE25e)

The native scheduler (DE05b) runs one task at a time; a parallel round's
tasks run in call order, so "out-of-order completions keep the call-order
view" cannot happen natively. The round, its closure and the completed
projection already read results in call order whatever the completion
order.

- **A (recommended):** keep one slot for now and record the deviation;
  revisit with DE26 streaming, where concurrent tool output matters to the
  user. The scheduler module is at its size pin; a second dispatch slot
  touches reservation, fences and close ordering.
- **B:** a per-round worker pool in the scheduler now (bounded, call-order
  view), as its own reviewed slice with SIGKILL cases for every
  interleaving.

Option A held until DE26 landed; DE25e (2026-12-16) implements option B,
[below](#de25e-design-a-bounded-round-lane).

Coordinator decision (2026-12-03, owner question from DE25d): a marked task
reports `abort_requested` at inspection, so a product resume that checks
between the mark and the abort can briefly report `held`. This is settled
in the product API with DE25c, not in DE25d. Implemented in DE25c2:
`resume()` treats `abort_requested` as settling (inspection still reports
it).

## DE25e design: a bounded round lane

Pi 1.5.0 (`f9a26365`): `startToolRound` creates every task of a parallel
round in one commit and the scheduler starts every runnable task at once
(`scheduler.ts` `#invocations`, no bound). Each tool task settles by
appending its result entry, so the transcript holds a round's results in
completion order; `orderToolResults` (`context.ts`) puts them after their
assistant in call order for the next request, and `finishToolRound` reads
the slots in call order (controls, `afterTools`, terminate, the last
handoff). `afterTool` runs inside each call's task as it completes. An
abort marks every task of the round; a task that has not started runs its
`abort` handler (`aborted`, not run); calls a sequential round never
started get results without a task. Terminate, handoff and `maxTurns`
apply only at settlement, after every call ended.

Native (`round_lane.py`):

- **Lane.** When the main drain reserves a run of a model-issued `pi.tool`
  task, it runs a round lane instead of awaiting that run alone: the run
  moves from the main slot to an owned slot, and the lane reserves the
  round's other admitted calls (unmarked `pi.tool` tasks of the same
  generation that answer the same assistant entry) into owned slots, in
  call order, while fewer than the bound run. Each reservation is an
  ordinary reservation transaction on the Session line (`_next_candidate`
  with the lane's filter, every candidate check unchanged), so admission,
  authority, cut-off, migration and blocked checks are the same as for the
  main slot. The lane reserves again on every wake of the main drain (a
  run ending, a commit, a sleep timer) while fewer than the bound run and
  a call of its round outside every slot is `pending` or `sleeping` (an
  in-memory check of the scheduler's record mirror on each wake, so the
  round's own progress commits cost no reservation transaction and an
  operator's retry, a new task, is seen); a lane reservation arms the next
  sleep deadline as the main drain's does, and with a host-owned alarm
  (`on_wake`) a host resume before or during the round offers a consumed
  alarm again at the lane's start or next wake (`_reoffer_consumed_alarm`)
  instead of after the pass. A sibling that
  becomes runnable while others run therefore joins them. The lane ends when none of its
  runs is running; the main drain then goes on as before, so the
  generation settles its round only after every call ended. While a round
  runs, the main drain starts no other work of its conversation (only the
  round's own calls), and no other work at all while the lane occupies it.
- **Parking frees the main drain.** A lane run that starts an awaited wait
  parks (`background_lane.park`): it stays in its owned slot. While any
  parked run (of any lane or round) waits for work only the main drain
  runs (an ownerless conversation, DE31j, `background_lane.retained`), a
  lane stops awaiting its runs (they go on in their owned slots and retire
  on their own) and returns the main drain, so that work runs while a
  sibling waits for it. The main drain may then start further calls
  of the round itself (each in a new lane), within the bound across lanes,
  and other conversations' work, as beside any parked run; a nested call of
  a run in an owned slot stays with that run's owned drain.
- **Bound: 8** (`ROUND_CONCURRENCY`). Pi is unbounded; every running call
  holds a worker thread of its own (`owned_call(own_thread=True)`), so
  native bounds it. A round of more calls starts the ninth when one of the
  first eight ends. Declared deviation, recorded in
  [Tools](../durable-tools.md#concurrent-parallel-rounds-de25e).
- **Sequential rounds** are unchanged: their later calls have no task
  until the earlier one settled, so the lane never finds a sibling, and a
  sequential tool or host setting keeps every call one at a time.
- **Order.** Calls start in call order (the reservation reads tasks in ID
  order) and complete in any order. A live earlier call (`pending`,
  `running`, `waiting`, `sleeping`) no longer holds a later one
  (`tool_graph.beside`, used by `_ordered_call`, the read-only
  `tool_recovery.committed` and the operator retry's
  `resolution_policy._prefix`); an earlier call with an outcome
  (`completing`, `terminal`) still needs its valid result, so the DE13/DE24
  receipt checks of the earlier result stay whole. An ended earlier call
  without a valid result (a fault, a marked call's abort) therefore holds
  a later call that runs beside it at that call's next commit, which
  returns it to `pending` as before for a call that had not started. The
  operator retry no longer requires the later calls to be unstarted.
  A sequential round's order is proven by its admission
  (`next_tool_child`) and by the generation's `round_results` before it
  starts the next call. Results, `afterTools`,
  controls, the `ORDER_DOC` index, the completed projection and the next
  request read the slots in call order whatever the completion order
  (unchanged code; out-of-order completions are now tested).
- **Slots, fences and close.** The lane's runs are owned slots
  (`_owned_invocations`), so the publication fence, `_holds`/`_check`,
  `busy`, `wake()`, close (`_stop` signals every slot, `_rewrite_stopped`
  returns every stopped run to `pending`) and the restart accounting at
  open cover them as they cover parked runs. They are main invocations for
  `run_slots.lanes`, so an owner's cancellation intent wakes their
  watchers as it wakes the main run's. A parked foreground lane run holds
  its conversation (DE31k), so no further call of its round starts until
  it retires (as before, where a parked call held the rest).
- **Owned drains run rounds one call at a time.** A round in a child
  conversation an owner awaits (a subagent's tool round, DE31c) runs on
  the owner's owned drain, which keeps running one task at a time; only the
  main drain runs round lanes. Such a round behaves as every round did
  before DE25e (a call that waits for a sibling of its own round waits in
  vain there, as before). Recorded as a declared deviation; a later slice
  may give owned drains lanes.
- **Abort, terminate, handoff, maxTurns** are unchanged: a conversation
  abort marks every live task of the round, the fence signals every
  running call in any slot, a call not yet reserved runs its abort handler
  (`aborted`, not run), and the generation's abort closure writes results
  for calls never started. Terminate, handoff and `maxTurns` apply at
  settlement, after every call ended.
- **Pause** stops the lane's reservations (`_can_dispatch`); `apause`
  waits for every running call to retire.
- **Crash.** Each call's commits are its own; a SIGKILL leaves any subset
  of the round `running`, and recovery treats each as a cut run (a safe
  tool reruns under its key, an unsafe one settles interrupted), so every
  stored result stays and no committed effect runs again.
- **Size pin.** `scheduler.py` stays below its pin: `_finalize_owned` moved
  to `scheduler_finalize.py`, and the lane lives in `round_lane.py`.

## DE25e acceptance

`tests/durable/test_round_lane.py`, real generations and tool tasks with an
agent source over Memory and SQLite (Pi `harness-tools`). Most of its
32 cases fail on the code before DE25e (a barrier times out, the calls
complete in call order, a call not yet started at the kill runs after the
reopen, a held call's sibling never ran, or a sibling waits in vain); the
`all-committed` cuts, the two-call `one-committed` cut and the first
projection case (a later call's nested call shows) pass on it too and pin
behaviour the change keeps. Each review
repair below fails on the lane before it.

- **Overlap.** A parallel round's calls run at the same time: each call
  waits until every call of the round has entered its tool.
- **Out-of-order completion.** The last call ends first; the transcript
  holds the results in completion order, and `afterTools`, the next
  request and the completed projection read them in call order.
- **Bound.** A round of ten calls never runs more than eight at once, and
  every call runs once.
- **Sequential rounds** stay one at a time (the existing DE25a cases).
- **Abort and close** during concurrent calls: a conversation abort ends
  every running call `aborted` and the round closes in call order; a close
  returns every running call to `pending` and a reopen completes the round.
- **SIGKILL** (SQLite, the hook blocks after the kill) with two and three
  concurrent calls: before any call started, while all run, after one
  call's result committed and after every result committed. The reopen
  settles the same round; every committed result stays, a call that had
  not started runs once, and no committed effect runs again.
- **Holds.** A call held for an operator does not stop its siblings: they
  run beside it once and keep their results; the retried call closes the
  round, whose next request answers both calls in call order (product
  session, SQLite).
- **Review round 1 repairs**: a call that parks on an ownerless
  conversation frees the main drain for the sibling that waits for that
  conversation's request; a call that sleeps rejoins its running round
  when its deadline arrives (the lane armed the timer); a later call's
  nested call shows live while an earlier call runs (the projection case).
- **Review round 2 repairs**: an operator's retry while a sibling runs
  joins the round (the lane reads the round's calls on each wake); a
  second lane, started after the first one left the main drain, leaves it
  too when a call of the first lane parks on another ownerless
  conversation; a host alarm that fires early during a round is offered
  again during the round; a nested call finds its top-level call through
  the parent task links (a provider call ID with `/`), and a nested call
  that writes no start event (an explicit key that is not a positive
  integer) releases no later call.
- **Review round 3 repair**: a host alarm that fires early and whose
  resume itself starts the pass running the round (a reopened store whose
  first call sleeps while the second waits for it) is offered again at
  the lane's start: the service keeps the pass's resume for the lane.
- **Stabilisation (DE25f), decided:** a call's `blocked` row is committed
  by its run, which retires only after that commit; until then `resolve`
  refuses `busy` (fixed code, nothing written), as
  `test_resolution_races` pins for the run that still holds its slot. A
  round lane does not change that window, it only makes it visible while
  a sibling still runs (the old test waited for the row, not for the
  retirement, and failed about one run in ten). Releasing the slot before
  or with the `blocked` commit would let a run that is still inside its
  phase handler lose the ownership its late writes are checked against,
  so the product keeps the window and an operator retries on `busy` with
  the same nonce. The retry test holds the run after its `blocked` commit,
  meets `busy` deterministically, then retries until the run retired.

Two consequences outside the scheduler, decided with the slice:

- **A hold no longer leaves a parallel round's later calls unstarted.**
  A held call is unsettled, so its siblings run beside it (Pi has no
  hold; its siblings never wait for each other). An operator decision or
  retry then closes a round whose other calls already ran, and DE13e's
  changed-catalog predicate finds no unstarted slot in such a round: its
  refusal still guards a sequential round's next call and a store an older
  pipy wrote, where a later call never ran.
- **Live tool events keep call order** (`event_projection._follow`). The
  live projection shows a running call's start and progress only once
  every earlier call of its round has shown its result, as it already held
  results; a live stream then has the order a replay of the same facts
  has (`tool:<task id>` starts are facts, not timestamps). A call that runs
  a nested call shows with that nested call's start (nested calls end with
  their caller and a replay has none; the caller is found through the
  parent task links; a nested call that writes no start, made with an
  explicit key that is not a positive integer, releases nothing), and a
  shown call stays shown. Pi
  shows each call's start as it starts (declared difference). The RPC viewer and
  writer cases (`test_durable_viewer_modes`, `test_durable_rpc`) fail
  without it under concurrent rounds.

Updated tests: tests that pinned the old one-at-a-time order now read
results in call order (`test_tool_rounds.results`; `transcript` gives the
completion order) or compare the calls run as a set; the abort-winner and
changed-leaf boundary cases now pin that the marked or changed call never
runs while its sibling runs at most once; the completed-view case waits
for the siblings' results and checks they stay behind the held call.
Tests over a held call now count the sibling's run before the decision
(historical holds, resolution, adjudication, receipt authority, reporting
failures, DE13 acceptance, the historical evidence matrix, the native
operator proof's `_effects`), and the `InfrastructureFailureFirst` fixtures
fail the first call of `keyed` by its own count, not the global one. A
public-witness case that pinned an unstarted later call under a changed
catalog now pins that the decision and resume under it start no call
again. Fixtures that model a one-at-a-time world set `ROUND_CONCURRENCY`
to 1: the fact2 reader matrix's captured worlds, the fence test that
counts one run's storage reads, the interrupted-reader frontier, the
hook-reload case, and every child process killed at one call's frontier
(`sqlite_child_support.Child(sequential_rounds=True)`: product, CLI, RPC,
TUI, sync SDK, viewer, cross-mode and `test_tool_sqlite` cuts); the
concurrent cuts are `test_round_lane`'s.
