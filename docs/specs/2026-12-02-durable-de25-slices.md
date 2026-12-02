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
| DE25b | Round settlement in call order (`finishToolRound`): all-terminate ends the run through `generation_run_end.finish_checkpoint` (`afterRun`), `addTools`, the last handoff's reset continuing the run, `maxTurns`/`turn_limit` under `afterFailedRun` (U42, U44). Needs a native tool control surface (`addTools`, `handoff`) and replaces the retained-terminate hold. | Open |
| DE25c | The product agent source for catalog runs: `hold_run` for product runs (inputs `done` at the answer, `pipy.run` held for `afterRun`, the final boundary in `drain`'s ending commit). | Open |
| DE25d | Nested abandonment left by DE24: the `abandonOnRestart` flag on nested tasks, nested results of ended calls into the caller document, a caller aborted during a nested call, the per-call signal, read-only recovery and adjudication of a caller owning ended nested calls. | Open |
| DE25e | Concurrent execution of a parallel round's tasks (out-of-order completions). | Owner decision (below) |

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
