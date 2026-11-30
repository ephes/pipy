# Durable execution: status and next steps

As of 2026-11-30, `main` is at `fb33a2bf`. **One headless run can already
survive a process or terminal crash.** Start it with `pipy durable start` and
an explicit SQLite path. After a crash, inspect that store, then resume with
the same workspace and execution profile. A completed run can be reopened
without credentials. A normal interactive `pipy` session still uses the
synchronous agent loop and its JSONL tree. [CLI walkthrough](durable-headless.md) ·
[Async Python API](durable-product-session.md) · [Architecture](architecture.md)

## What is on main

| Capability | Implementation and evidence |
| --- | --- |
| Store and recover one run | DE00–DE12 went from a prototype and pinned comparisons to Memory/SQLite storage, atomic Session checkpoints, a task scheduler, saved requests and tool receipts, completed-message observation and inspection. The opt-in SDK landed in `src/pipy_harness/durable_product_api.py` (`f5ed4ad2`) and the CLI in `src/pipy_harness/durable_cli.py` (`df5c3137`). `tests/durable/test_cli_process.py` kills a real child at admission, provider, tool and final-commit boundaries and counts requests and tool effects after reopen. |
| Recover interrupted tools | DE13a/b and c1/c2 landed. An intact unsafe tool attempt interrupted during execution yields an uncertain result without invoking the tool again (`58973534`). An eligible historical blocked attempt needs an explicit operator decision (`06823adb`). A crash before a **provider** receipt can still reissue a paid request. Pi 1.5 charges that interrupted attempt to its retry policy. DE17 owns this difference. [Tool recovery](durable-tools.md) · [Historical adjudication](durable-adjudication.md) |
| Recover tasks and store batches | DE14b1–b7 cover bounded migration/orphan cases through `5a9bb487`. DE15a–c and DE16a–c cover owned tasks, ordinary waits and cancellation of eligible leaves through `d2919cc8`. DE32a is the standalone line scanner (`52ecc1fc`). R15-0–3 landed against Pi **1.5.0** (`f9a26365` upstream). Repeated restarts now end at the limit. R15-3 added batch commit and durability receipts for Memory and SQLite (`32fe8d2c`). [Task runtime](durable-task-runtime.md) · [Restart limits](durable-restart-parking.md) · [Release bridge](specs/2026-11-03-durable-release-1.5-bridge.md) |
| Share behaviour with the ordinary loop | All six slices of the [integration design](durable-loop-integration-design.md) landed. S1/S2 implement and compare omitted tool output (`9ab00cc5`, `58097880`). S3/S4 preserve and compare signed tool text (`0d3816d4`, `38d94ec7`). S5 extracts settlement, admission and result transformation into `native/agent/turn.py` (`cc9c5cd1`). S6 projects committed facts as agent events in `native/durable/event_projection.py` (`eec7aa55`). `5d0b618c` refuses attribution when a generation could be an earlier run's retry. The product does not yet consume this projection. |

The ledger still labels the two tool-output items “idea” and its integration
summary predates S5/S6. The commits above close those two specific gaps. The
43 whole parity criteria P01–P43 remain open in the [evidence ledger](specs/2026-10-19-durable-execution-evidence.md).
The [durable parity gap analysis](specs/2026-11-30-durable-parity-gap.md) maps each criterion to its remaining work and identifies seven independent evidence and test slices.
Paths beginning with `native/` here are under `src/pipy_harness/`.

DE16i covers close of a running POSIX bash command and one in-group grandchild.
Host death can leave that grandchild able to write after another process
acquires the SQLite lease. P10 remains open.
[Process evidence and Pi comparison](durable-tools.md#closing-a-running-posix-bash-tool-de16i)

DE17 preparation has a [manual clock and pinned sleep programs](durable-sleep-retry.md).
DE17 preparation has a [manual clock, sleeping records and host wake traces](durable-sleep-retry.md).
[DE17 preparation](durable-sleep-retry.md) covers the manual clock, host wake
and generation backoff.
Production scheduling and provider integration follow DE16 acceptance.

## Parked work

The owner paused the DE00–DE45 campaign on 2026-10-31 because of the weekly
quota. Later integration commits landed separately. Three remote branches
preserve earlier work:

| Branch under `origin/wip/` | Disposition |
| --- | --- |
| `durable-de04-checkpoint-20261023` (`3b1c395d`) | Preservation checkpoint before review and integration. The checkpoint/unload implementation subsequently landed on main at `9ce014d1`. [Session checkpoints](durable-session-checkpoints.md) |
| `durable-paused-20261031` (`5b47b693` code, `35f23ee9` handoff) | DE16d can cancel a waiting ordinary leaf whose invocation has retired. Focused checks and review exist for the saved candidate. The owner interrupted the full run after 3,327 passes and one qualified skip. The earlier Linux pilot failed, and the final candidate lacks exact-head Linux evidence. It needs porting from the old release and fresh acceptance. DE16e, cancellation of owned descendants, stopped **in design** because continuous publications could starve dispatch. [Checkpoint handoff](https://github.com/ephes/pipy/blob/35f23ee9a8b9248ba0ee75b607a0de36a03d23eb/docs/handoffs/2026-10-31-durable-paused.md) |
| `durable-r15-3-20261104` (`1821eac4` code, `5b72bb18` handoff) | Unreviewed snapshot for a machine move. Use the delivered R15-3 commit `32fe8d2c`. The recovery work after R15-3 is tracked under the packages below. |

The DE13 parent is also parked. Some old blocked records lack enough evidence
to tell whether a tool acted, including the unproved nullable-intent/receipt
case. Keep the existing refusal until a migration or verifier establishes what
happened. The [adjudication contract](durable-adjudication.md) names the
records an operator can resolve today.

## Next work packages

I would start with the CLI recovery exercise. It gives the owner a usable
result immediately. If the owner resumes implementation, continue the release
bridge on current main. Estimates are hands-on time per package. The full
suite and independent review run separately.

1. **Prove the owner's single-run workflow (30–45 min).** Use the existing
   process tests and add a short reproducible recovery exercise to
   `docs/durable-headless.md`. **Accept** when a fresh checkout can run
   `uv run pytest tests/durable/test_cli_process.py -k effect`, see the
   interrupted tool effect counted once, and reopen the completed run a
   second time with unchanged counts. Show where a real user supplies the
   store, workspace and model on active resume. **Risk:** an arbitrary kill
   during a live request is nondeterministic and may incur a second charge.
   Use the test's controlled cut for the demonstration.
2. **Delivered the first R15-4 change, the failure report.** The Session
   reporter takes one `SessionReport(kind, error)`. The injected storage fault
   in `tests/durable/test_session_storage_guard.py` seals the Session and
   reports the original exception once, even when the callback re-enters
   `close()`. The guard and commit comparisons match Pi 1.5's `storage_failed`
   kind. The remaining commit differences cover cache reads. [Comparison details](durable-reference.md#release-15-dispositions-r15-1b)
3. **Delivered the stored commit before Session failure.** The sync and async
   commit traces deliver the stored commit once to the host before the Session
   reports the own observer's error. A negative control drops that host event.
   The detachable public observer API and ordered scheduler wakes are delivered.
   The commit comparison also verifies tagged document changes and Session ends in the [bridge](specs/2026-11-03-durable-release-1.5-bridge.md).
   The completed projection distinguishes healthy close (`ended`), observed
   Session failure (`failed`) and cancelled acquisition (`aborted`).
4. **Recover the useful DE16d change (60–90 min, after R15-4).** Diff
   `5b47b693` against its base and current `native/durable/ordinary_abort.py`,
   `native/durable/scheduler.py` and the checkpoint's
   `tests/durable/test_ordinary_abort_waiting.py`. Isolate one
   regression for a retired waiting leaf. **Accept** when it demonstrates
   the missing cancellation on current main and passes with the minimal
   port, without rerunning the retired invocation or aborting unrelated
   work. **Risk:** the checkpoint also contains obsolete CI and tuning
   changes. Keep qualification separate. DE16d delivery still needs a fresh
   full run and the checkpoint's Linux check on the actual candidate.
   The [ported cancellation](durable-task-runtime.md#cancelling-a-retired-waiting-leaf-de16d)
   has a focused regression. Run
   `uv run pytest tests/durable/test_ordinary_abort_waiting.py` to exercise
   retirement, cancellation and later target completion on Memory and SQLite.
   The checkpoint's waiting-specific process-kill, close and lease tests
   still belong to its historical qualification.

DE16f fences invocation-bound transactions at FIFO grant after an ordinary
leaf's abort mark publishes. Memory and SQLite exercise the held-mark race.
The Pi 1.5.0 comparison records the D1 schedule difference. DE18 owns the
handle-submit replay. [Transaction gate and traces](durable-task-runtime.md#invocation-gate-at-job-start-de16f)

DE16g adds cancellable task-terminal and ordinary-idle waits. The surviving caller
gets the stored receipt. [Wait semantics and Pi traces](durable-task-runtime.md#cancelling-one-wait-de16g)

DE16h covers the admitted commit at close (U17), including cancelled close callers,
wait errors, publication and physical join. DE26 owns held changes.
[Close ordering and Pi comparison](durable-task-runtime.md#closing-with-an-admitted-commit-de16h)

### From the bridge to an interactive session

The next **product** dependency identified by S6 is a persistent link between
an input, its run and every generation, including retries. The [full plan](specs/2026-10-19-durable-execution-plan.md)
orders DE16 cancellation before DE17 retry/backoff, then DE18 submission and
DE19 inbox/run records. The first integration test once those prerequisites
are ready is two inputs with a retry of the first after the second arrived.
On reopen, `tests/durable/test_event_projection.py` must show each outcome on
its recorded run and a duplicate submission must create no second run.

The [DE16 remainder slices](specs/2026-11-30-durable-de16-remainder-slices.md) identify which cancellation work can proceed while DE16e is parked and which DE17 fixtures can be prepared in parallel.

The durable scheduler also needs the result transform (DE22) and must apply
the tool budget at admission (DE25). DE26 supplies committed streaming.
DE41 establishes one persistence authority for a migrated session. Then
DE42 can connect the TUI and DE43 the ordinary JSON/RPC and synchronous SDK.
The owner-facing acceptance is to kill the TUI during a tool call, reopen
the same session and see one result, the right run and a usable next prompt.
The default switch and final parity audit remain DE44/DE45.

## Owner decisions and scope

- **Resume the parked campaign?** The recommendation is to try the headless
  exercise first, then release the next small bridge package if that workflow
  is worth extending. The pause remains in force until the owner resumes it.
- **Reopen DE16e design review?** When descendant cancellation becomes the
  blocker, authorize the simplified design for one targeted fairness review,
  or keep DE16e parked. Resuming DE16d alone does not settle this decision.
- **Keep the existing integration defaults.** R15-3 already landed first.
  The ordinary executor already retains a window of output (about 150 KB
  measured per active call). Keep the TUI opt-in behind DE26 streaming.
  Only an earlier completed-messages-only TUI would need a new owner decision.

For the first exercise, skip queueing, extensions, fork/compaction, migration
and default-mode changes. Reuse the existing CLI, SQLite store and crash
fixture. A second runner, replaying the entire synchronous loop, or a second
writable JSONL copy would introduce another owner of progress. Keep the Pi
1.5 pin and the historical checkpoints. Measure any group-commit change at
DE45, where the bridge already assigns that decision.
