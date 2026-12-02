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
| DE25c | The product agent source for catalog runs: `hold_run` for product runs (inputs `done` at the answer, `pipy.run` held for `afterRun`, the final boundary in `drain`'s ending commit). | Open |
| DE25d | Nested abandonment left by DE24: the `abandonOnRestart` flag on nested tasks, nested results of ended calls into the caller document, a caller aborted during a nested call, the per-call signal, read-only recovery and adjudication of a caller owning ended nested calls. | Open |
| DE25e | Concurrent execution of a parallel round's tasks (out-of-order completions). | Deferred: option A, revisit after DE26 |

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
