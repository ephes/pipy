# DE16 remainder at Pi 1.5.0

**Status.** The owner approved DE16e implementation on 2026-11-30 after three
independent design reviews. DE16a–n are implemented for ordinary tasks on Memory and SQLite.
DE16j supersedes DE16e’s initial built-in refusal. DE16k’s owner-bound abort
now joins DE16n restart cleanup, preserving the child’s reason. A writer
that drops its store guard and acts after takeover is an explicit,
Pi-equivalent limit with a pinning test, accepted on 2026-12-01 as a known limit.
**On 2026-12-09 every DE16/P10 condition holds** on branch evidence: DE31a
and DE31b replay the literal handle submit and DE19d withdraws queued inputs.
**Every DE17 criterion holds**; U50 (the requested thinking level on a
stored answer) followed on 2026-12-10. **DE16 and DE17 are accepted on
branch evidence (2026-12-10)**, formal with the coordinator's integrated gate (`just test-full` and the pinned reference chain on the integrated revision, run before the push): the evidence ledger and `coverage.json` record both as
`LANDED`; P08 and P10 pass and close with the same gate. See the [acceptance checklist](#de16p10-acceptance-checklist-2026-12-01),
the [DE17 acceptance](#de17-acceptance-2026-12-09) and the
[acceptance evidence](2026-10-19-durable-execution-evidence.md#de16-and-de17-parent-acceptance-2026-12-10).
[Owner-mark behavior and paired traces](../durable-task-runtime.md#marking-an-ordinary-owner-de16e) ·
[Delivery status](../durable-plan.md) ·
[October handoff](https://github.com/ephes/pipy/blob/35f23ee9a8b9248ba0ee75b607a0de36a03d23eb/docs/handoffs/2026-10-31-durable-paused.md)

Each slice below is one change of roughly two to four hands-on hours, excluding full-suite
and review time. DE16f–i can land independently of DE16e. DE16j–n need its
descendant-marking primitive. Paths in the work orders are relative to
`src/pipy_harness/native/durable/` and `tests/durable/`. Test filenames absent on main
are proposed additions.

**Comparison and delivery.** Each named phase is a proposed paired program in the existing
durable reference runner. Execute the upstream side at literal `v1.5.0`
(`f9a26365568127461c47a07a37dcb42c140a3ac5`). Use barriers to align causal events and keep
the two raw traces, including D1 schedule differences and native-only process evidence.
Exercise Memory and SQLite for transaction races and reopen SQLite for crash cuts. For
each implementation commit, follow §7 and the repo gates for focused tests, full
validation, independent review and evidence on the delivered revision. These phases
individually leave P10 and the other parent criteria open.
[Plan §§5–7](2026-10-19-durable-execution-plan.md) ·
[Bridge D1, U14–U17 and DE16](2026-11-03-durable-release-1.5-bridge.md)

## DE16/P10 acceptance checklist (2026-12-01)

Each condition comes from the DE16 row and P10 in
[plan §4/§5](2026-10-19-durable-execution-plan.md), the work orders below and
the [host-death design](2026-11-30-durable-host-death-containment.md).
Tests are in `tests/durable/`. "Evidence" means the named tests on main
exercise the condition on Memory and SQLite, or on SQLite with real processes
where the condition concerns process death.

| Condition | Evidence | Missing | Verdict (2026-12-09) |
| --- | --- | --- | --- |
| Abort mark commits before signal and join; no run write after the mark (DE16a–c) | `test_ordinary_abort.py::test_mark_ACK_is_real_intent_without_dispatch_and_repeat_is_silent`, `test_ordinary_abort_active.py::test_B1_real_mark_COMMIT_precedes_signal_and_late_write_admission`, `::test_B2_four_positive_SIGKILL_boundaries_have_distinct_cold_authority` | — | Holds |
| No runtime write after a normal invocation ends; close keeps resumable work unaborted | `test_task_runtime.py::test_runtime_queued_before_end_refuses_when_executed_after_end`, `::test_close_joins_finally_and_latest_checkpoint` | — | Holds |
| Foreground abort cleanup finishes before the lease is released | `test_ordinary_abort.py::test_close_joins_real_abort_finally_before_backend_and_opener` (an independent opener is refused until the abort finalizer exits) | — | Holds |
| Abort races a completing result, registry publication, a new child and close | `test_ordinary_abort_active_core.py::test_real_runtime_transaction_wins_fifo_before_mark` (the abort request is observed queued behind the held result commit), `test_ordinary_abort.py::test_definition_and_request_take_actual_FIFO_order`, `test_owned_abort_fairness.py::test_new_conversation_child_and_owner_mark_share_fifo`, `test_ordinary_abort.py::test_cancelled_mark_waiter_and_close_join_worker_before_lease_release` | — | Holds |
| A retired waiting leaf aborts from its checkpoint (DE16d) | `test_ordinary_abort_waiting.py::test_abort_retired_waiter_while_target_is_pending` | — | Holds |
| Owner mark in one commit, fair reservation (DE16e) | `test_owned_abort_fairness.py::test_first_free_reservation_selects_control`, `::test_new_conversation_child_and_owner_mark_share_fifo`, `::test_mixed_owner_marks_all_descendants_while_sibling_holds_slot` | — | Holds |
| Job-start gate under D1 (DE16f, U14) | `test_ordinary_abort_active.py::test_held_mark_fences_queued_invocation_at_grant` (invocation-bound transaction), `test_conversation_handles.py::test_held_mark_fences_a_queued_handle_submit` (DE31a, the literal `runtime.conversation(id).submit(draft)` with a write draft) and `test_conversation_inputs.py::test_held_mark_fences_a_queued_input_submit` (DE31b, an input draft through DE18d's admission): the queued submit raises `InvocationEnded` at grant; the destination has no entry and no submission (DE31b also checks no live generation task), and the earlier write survives. Pi admits it; its pinned trace (a `pi.user` input draft) settles the queued input `unanswered/aborted`, while queued writes survive abort as below (D1 schedule difference, [task runtime](../durable-task-runtime.md)). | — (the literal handle-submit replay landed with DE31a/DE31b) | Holds |
| Cancel one wait (DE16g) | `test_task_wait_cancellation.py::test_cancelling_one_wait_leaves_the_run_and_other_waiter`. DE18c reuses the pattern in `test_submission_wait.py`. | — | Holds |
| Close with an admitted commit (DE16h, U17) | `test_session_batch_writer.py::test_close_drains_admitted_commit_and_joins_running_callback`, `::test_wait_selected_by_publication_survives_a_host_observer_closing` | — | Holds |
| Live close stops the bash group and reaps the shell before lease release (DE16i) | `test_product_process.py::test_close_joins_bash_group_before_releasing_store`, `::test_bash_reopen_immediately_after_live_close` | — | Holds |
| After host death, takeover is refused while a descendant holds the guard (DE16i) | `test_product_process.py::test_host_death_leaves_live_bash_effect_and_uncertain_receipt`, `::test_detached_bash_writer_after_shell_exit_and_host_death[detached-hold]`, `::test_completed_bash_background_job_holds_guard_after_clean_close`, `test_guard_inspection_redaction.py::test_inspect_refuses_while_guard_is_held_with_damaged_record` | — | Holds |
| Kill the parent with a live subprocess; claim no absence of unowned mutations; isolate the noncooperative tool or name an explicit blocker | Explicit limit, shared with Pi (below). `test_product_process.py::test_bash_writer_dropping_guard_acts_after_takeover_and_stays_uncertain` and `::test_detached_bash_writer_after_shell_exit_and_host_death[detached-drop]` | Accepted on 2026-12-01 as the plan's "explicit blocker" alternative: the limit matches Pi 1.5.0, is documented and pinned. No process supervisor is planned. | Holds as the accepted limit |
| Bottom-up cascade with built-in descendants (DE16j) | `test_owned_abort_cascade.py::test_cleanup_reads_terminal_child_receipts_across_both_edges`, `::test_atomic_owner_mark_reopens_passively_then_drains_once`, `::test_failed_derived_mark_retries_from_held_owner_on_reopen`, `::test_builtin_run_is_fenced_and_signalled_by_atomic_owner_mark` | — | Holds |
| Public task abort (DE16k) | `test_public_task_abort.py::test_public_abort_joins_finally_but_not_abort_handler`, `::test_blocked_resolution_and_passive_reopen`, `::test_running_owner_waits_for_direct_child_receipt` | — | Holds |
| Conversation abort scope (DE16l) | `test_conversation_abort.py` (all cases) | — | Holds |
| Abort keeps queued and passive writes; withdraws queued inputs (DE16l/j with the DE19a inbox) | `test_abort_queued_inbox.py::test_abort_keeps_queued_writes_and_withdraws_queued_inputs` (public task abort of a waiting owner, and conversation abort): queued writes and a passive entry survive both scopes and two SQLite reopens, the owner's own queued input survives an owner abort, and the queued inputs in scope settle `unanswered/aborted` (below the owner for an owner abort, also the conversation's own for a conversation abort), as in Pi (DE19d) | — | Holds |
| failFast (DE16m) | `test_ordinary_waiting.py::test_fail_fast_held_failure_marks_only_the_wait_subset`, `::test_fail_fast_sequential_subsets`, `::test_fail_fast_reopens_between_failure_and_sibling_mark` | — | Holds |
| Restart abandonment (DE16n) | `test_restart_abandonment.py::test_first_pass_only_marks_work_captured_at_open`, `::test_upgrade_down_tree_holds_missing_child_across_reopen`, `::test_reopened_abort_cutoff_precedes_missing_definition` | — | Holds |
| Integrated validation | Per-slice focused tests, durable tier and reviews. On 2026-12-09 every file named in this table and the [DE17 table](#de17-acceptance-2026-12-09) ran together on studio with the process tests (616 passed, none skipped), and `tests/durable` passed on the same branch. | `just test-full` and the pinned reference chain on the integrated revision (coordinator) | Holds on branch evidence (2026-12-10): on main at `98e33888` all 33 files of this table and the DE17 table ran together (997 passed, none skipped). The integrated gate itself runs on the integrated revision before the push (coordinator) |

**Host-death limit shared with Pi.** Pi durable 1.5.0 has the same limit, without
pipy's guard. Its SQLite storage opens the database in WAL mode with no
exclusive owner lock (`packages/chord/src/sqlite/node.ts`), so a second
process can open the store at any time. Its bash executor spawns the command
`detached` and kills the process group on abort, timeout, output-callback
failure and environment cleanup (`packages/durable/src/env/node.ts`,
`killProcessTree`). Host SIGKILL bypasses all of these paths. An unsafe interrupted call settles as "interrupted and may have
partially run" and is not rerun (`packages/durable/src/harness/tool.ts`).
Native refuses takeover while any guard copy is held. Once the last copy is
closed, the old writer can act under the new owner. The receipt stays
interrupted and uncertain, and the tool still has one invocation. Closing the
gap needs a new execution boundary covering every writer (the mechanism table
in the host-death design). This goes beyond Pi parity. On 2026-12-01 the documented limit was accepted
for DE16, so no such boundary (for example a cgroup or kqueue supervisor) is
planned.

## DE16e decision proposal

1. Use the Session FIFO for marking, reconciliation, reservation and runtime writes. In
   `ordinary_abort.py`, let `_mark` admit an ordinary non-leaf owner. Relax `_admission`'s
   busy check for this request even when scheduling is enabled, a drain is active or a
   descendant holds the slot. Keep the Session health, seal and exact target definition
   checks. Capture only an affected run under the scheduler guard for `request` to join
   after commit.
2. Before writing, use `_capture_async` and walk `_view`'s final overlay with
   `_owned_targets`. Include staged edges, traverse owned conversations and terminal
   intermediates, and stop at background tasks. If any live descendant on that walk is
   `pi.generation` or `pi.tool`, `_mark` raises `UnsupportedTaskExecution` before marking
   any row. Otherwise mark the owner and **every live ordinary descendant in the same
   transaction**, including the slot holder. Preserve each checkpoint and held outcome.
   `_owned_targets` visits both built-in kinds and `_ordinary_capture` validates mixed
   graphs. The implemented `_observe` uses `_ordinary` to exclude built-ins from its
   signal set, and `_candidate`, `_gated` and `_step` check owned built-in authority through
   `model_call`. DE16j (cascade and bottom-up drain) owns mixed-kind cancellation.
3. In `scheduler.py`, `_observe` matches the published mark to the physical run by task
   ID, sets `mark_published`, then schedules `_signal_mark` in R15-4 order. The child's
   own row thus extends DE16f's grant-time fence to an explicit ancestor mark. Waiting for
   `_reserve` to mark the child would deadlock a phase awaiting its signal. `_drain`
   retains the slot through unwind and cleanup, then awaits `ordinary_abort.py`'s
   `handoff` from marked running to marked pending before retirement.
4. Keep all three normal-run checks of `ordinary_ownership.py`'s `_AsyncOwnedLive.refuses`
   in `scheduler.py`. Check ancestor intent in `_candidate` at reservation, in `_gated`
   via `_require_execution_authority` after reading storage and before the write callback,
   and in `_step` before the next phase. A fenced run's queued write rejects at FIFO grant
   before any storage read. Race child creation against the owner mark in both FIFO orders.
   An earlier child shares the mark commit. Ancestor intent blocks a later child's first
   normal reservation. Compare both with Pi's `harness-cancellation-barrier`.
5. In proposed `test_owned_abort_fairness.py`, keep scheduling enabled and an unrelated
   control ready for the first reservation after the mark. Run once with the slot free and
   once with the child's normal phase already waiting for its signal. In the latter case,
   queue a child write behind the held mark. Assert the signal arrives after publication
   and the write raises `InvocationEnded` at grant with zero reads and callback entries.
   Hold cleanup and verify the slot stays occupied through handoff.
6. Keep a publisher committing task rows and new task-owner and owned-conversation edges
   in an unrelated, ineligible subtree. For **each** reservation ticket, hold the preceding
   publisher commit on the FIFO, enqueue the ticket and a trailing publisher commit, then
   release the first commit. Record grant and commit order and keep publishing through
   control entry. Decide dispatch from the graph at the ticket's turn.
7. On Memory and SQLite, hold the cascade even after the slot is free. The marked pending
   child's abort handler is ineligible under `ordinary_abort.py`'s `candidate` and
   `ordinary_ownership.py`'s `root_leaf`. Require the **first free-slot reservation after
   publication** to select the control and its phase to enter once while the hold persists.
   Then reread the marked pending child and nonterminal marked owner, verify their
   checkpoint or held outcome, and count zero post-mark child normal-phase entries and
   invocation writes. Repeat with a private mutant in `_reserve` that skips every normal
   `_candidate` if any task or ownership row changed since the previous reservation
   ticket's turn or any reservation ticket is still queued. On the same FIFO schedule
   the preceding publisher commit must make the first-turn control assertion fail.
8. On Memory and SQLite, repeat the owner-mark request for each live built-in kind
   with an ordinary sibling holding the slot at a phase barrier and an unrelated control
   ready. Require `UnsupportedTaskExecution` and verify that the owner and all descendant
   rows match their pre-request values before releasing the barrier. The
   sibling keeps its slot without an abort signal, completes its normal phase, and the
   same next task runs as in a control run with the mark request omitted.

## Work orders

### DE16f — Invocation gate at job start (without DE16e)

After DE16d, use `scheduler.py`, `ordinary_abort.py` and the line grant in
`session_core.py`. In `test_ordinary_abort_active.py`, hold storage on the mark and
queue an invocation-bound operation behind it. Also put a successful write ahead of the
mark and replace the task definition while cleanup is held.

**Phase and acceptance.** Run Pi's held-mark handle-submit case in `harness-ownership`
(U14). Pi can admit the submit and then abort its run. Under D1, publish the mark, deliver
the invocation fence and check it at the next job's start. Require rejection before
callback entry, zero entries in the child conversation, zero submission records and
survival of the earlier write. Use an existing invocation-bound transaction for the native
gate until a DE31 invocation-bound conversation handle admits through DE18d's shared
in-commit admission, then replay the same case through that API. Record both schedules
explicitly.

### DE16g — Cancel one in-memory wait (without DE16e)

After R15-4 and DE16d, bind task-terminal and ordinary-idle waits to Session observation
in `session_core.py` and `scheduler.py`. Use the current record and commit subscription
on the line so a completion concurrent with registration cannot be lost. Remove a
cancelled caller's subscription even if cancellation races acquisition. DE18 will reuse
this rule for submission waits.

**Phase and acceptance.** In proposed `test_task_wait_cancellation.py`, attach two
waiters to one blocked task, cancel one before and after registration, then release the
task. Compare waiter errors, marks and the surviving waiter's receipt with the wait-only
case from Pi's `harness-ownership` and the cancelled acquisition in `harness-lifecycle`.
Require one run, no new mark, the same terminal record after reopen, and no remaining
listener from the cancelled wait.

### DE16h — Close with an admitted commit (without DE16e)

After DE16g, use the seal/drain in `session.py`, publication in `session_core.py` and the
physical join in `scheduler.py`. Extend `test_session_batch_writer.py` with an admitted
commit held inside storage, its outstanding wait, a later queued wait and a held callback
cleanup. Start close, cancel its first caller and join from a second caller.

**Phase and acceptance.** Compare the close-in-flight cases in Pi's `harness-group-commit`
and `harness-lifecycle` against bridge U17. Both waits observe the closed error. The drain
stores and publishes the admitted commit once in sequence before close finishes. New
writes reject at the seal. Close signals and joins the real callback before releasing the
storage lease. Reopen sees the committed value and no shutdown abort mark. Observe
publication separately from delivery to an already ended watch. Retain D1's single batch
per call. Apply the same drain to held changes when DE26 introduces deferred writes.

### DE16i — Process-group cleanup for one subprocess tool (without DE16e)

After DE16h, follow cancellation from `tool_execution.py` to the existing native bash
adapter in `../tools/bash.py`. Limit this slice to a real POSIX tool process with a
grandchild. In `test_product_process.py`, gate a synthetic effect with a pipe and observe
child exit and store reacquisition independently.

**Phase and acceptance.** Compare the logical signal, handler exit and storage-close order
with Pi's signal-ignoring tool in `harness-lifecycle`. Qualify process-group containment
separately on native. On close, require the owned group to stop and the direct child to be
reaped before lease release. Kill the harness parent in a second case with the grandchild
live, then check whether it can still write the marker. Reopen must preserve uncertainty
about an interrupted unsafe effect. If host death or a noncooperative executor defeats
containment, record that path as a DE16 blocker and demonstrate the surviving effect
boundary. A dead parent, a stored mark or a reused PID cannot certify cleanup.

**Resolution (2026-12-01).** A writer that drops its guard defeats containment
after host death. Pi 1.5.0 has the same path. The checklist records it as an
explicit, documented limit, not as a containment claim, and pins the surviving
effect boundary: an interrupted, uncertain receipt and a single invocation.

### DE16j — Cascade and bottom-up drain (requires DE16e)

**Implemented.** The [runtime contract and paired evidence](../durable-task-runtime.md#draining-an-owned-subtree-de16j)
cover three levels, owned conversations, live mixed-kind fencing, failed derived
marks and both SQLite process cuts. DE16k owns public task abort.

After DE16e and DE16f, use the same ownership walk in `ordinary_ownership.py`,
`ordinary_abort.py` and `scheduler.py` to drain marked tasks bottom-up. Reconcile work
admitted later below a marked owner or a held failed owner. Preserve a completing owner's
outcome. A waiting task under cancellation follows ordinary owned work even when its
durable wait names an unrelated task. DE16j also removes DE16e's refusal for live
built-in descendants: it marks or drains live `pi.generation` and `pi.tool` descendants
with the same fencing and publication-time signal as ordinary ones, including the
`_observe` signal path that excludes built-in kinds today.

**Phase and acceptance.** In proposed `test_owned_abort_cascade.py`, turn the DE16e
built-in refusal case into a positive case: the owner mark succeeds, the built-in
descendant is fenced and signalled, and no partial mark is stored. Use Pi's three-level
bottom-up and owned-conversation cases in `harness-structured` and the failed-cascade
reopen case in `harness-ownership`. Assert each parent's abort entry sees terminal child
receipts, the unrelated wait target and background subtree survive, and a child admitted
before the fence is reached. Cut SQLite immediately before and after the atomic owner
mark commit. On passive reopen, require the original rows before commit and all marks
together after commit. Resume the marked case and reopen again to check stable outcomes
and absence of late run commits.

### DE16k — Public task abort and owned-child access (requires DE16e)

**Implemented on Memory and SQLite.** The [runtime contract and paired
evidence](../durable-task-runtime.md#public-task-abort-and-owned-child-access-de16k)
cover physical run join, direct ownership, orphan reasons and SQLite reopen.

After DE16g and DE16j, expose task abort through the native harness boundary over
`ordinary_abort.py` and `scheduler.py`. Route invocation-bound `abortOwned` through the
same mark, verify ownership on the line, and wait for that child's terminal receipt.
Resolve blocked targets from the current registry and migration evidence using
`orphan_control.py`.

**Phase and acceptance.** Compare proposed `test_public_task_abort.py` with
`harness-tasks`, `harness-blocked` and the running owner that aborts its child in
`harness-ownership`. Unknown IDs reject, terminal IDs return `terminal`, and an explicit
ID can select a background root. Hold an active run's finally block, then hold the new
abort handler. Public `abortTask` returns `marked` after durable marking and physical run
join while terminal settlement may still be pending. A blocked leaf orphans with its
actual reason. A foreign child rejects and duplicate requests share cleanup.

### DE16l — Conversation abort scope (requires DE16e)

**Implemented for ordinary tasks on Memory and SQLite.** The [runtime contract and
paired evidence](../durable-task-runtime.md#aborting-a-conversations-ordinary-tasks-de16l)
cover cancellation during cleanup, the admitted background scope, idle replay and
both sides of the SQLite mark commit. DE18/DE19 own the submission replay.

After DE16h, DE16j and DE16k, select foreground roots and wait for the selected scope in
`ordinary_ownership.py` and `scheduler.py`. Implement the operation at the native
conversation boundary over ordinary tasks. The single-run SDK adapter in
`../../durable_product_api.py` also needs working reserved generation and tool abort
handlers (`generation.py`, `tool_execution.py`) before it can expose this operation.
Exercise the explicit background-inclusive form with the scope admitted on the line.

**Phase and acceptance.** In proposed `test_conversation_abort.py`, compare the default
and background-inclusive scopes from Pi's `harness-ownership` and `harness-structured`.
Hold a foreground cleanup open, cancel the caller after the mark and wait from a second
observer. Default abort leaves background work live, the surviving wait observes
foreground drain, and a later abort of an idle scope creates no new work. Use an ordinary
task in a real conversation for this phase. With the DE19a inbox,
`test_abort_queued_inbox.py` replays passive-write preservation and, since DE19d, the
withdrawal of queued inputs in scope.

### DE16m — Generic failFast and sibling abort (requires DE16e)

**Implemented on Memory and SQLite.** The [runtime contract and paired traces](../durable-task-runtime.md#ordinary-failfast-waits-de16m)
cover held failure, sequential subsets, active sibling cancellation and SQLite reopen
between the failure commit and its derived marks. Every DE16/P10 condition holds on 2026-12-09.

After DE16j, extend the existing ordinary wait validator and reconciler in
`ordinary_ownership.py` and `scheduler.py`. Admit `failFast` only on directly owned
tasks. Reuse cycle and missing-target checks on the final overlay and the common marking
path. Keep `allSettled` waits on foreign tasks available.

**Phase and acceptance.** Extend `test_ordinary_waiting.py` with Pi's held-failure, subset
and crash-left-siblings-unmarked cases from `harness-structured`. A held or terminal
non-completed outcome marks every other live member of the wait set, including before the
failing child drains. The waiting parent and children outside the set get no mark. After
all members are terminal, the parent resumes at its checkpoint and reads outcomes in
requested order. Reopen between the failure and reconcile, and require the same durable
marks and receipt order.

### DE16n — Abandon flagged work on restart (requires DE16e)

**Implemented on Memory and SQLite.** The [runtime contract and paired traces](../durable-task-runtime.md#abandoning-flagged-work-on-restart-de16n)
cover the first enabled pass, held outcomes, request precedence, missing or
drifted definitions, repeated reopen and abort-handler exhaustion. The owner-bound
cleanup case exercises the DE16k API in combination.

After DE16j, DE16k and DE16m, use `scheduler.py`, `ordinary_abort.py` and
`ordinary_ownership.py` to act on the existing `abandonOnRestart` field. The first enabled
reservation pass on reopened work marks eligible flagged tasks with
`abortReason: "restart"` and reserves nothing. Opening for inspection is passive.
Propagate the reason down ordinary ownership, retaining held outcomes. A later explicit
request or same-pass failFast supersedes restart intent. Owner cleanup through
`abortOwned` retains it.

**Phase and acceptance.** In proposed `test_restart_abandonment.py`, compare Pi's
reason-upgrade and held-outcome cases in `harness-cancellation-barrier` and
missing-definition case in `harness-blocked`. Record the rows before resume, after
marking, after a second reopen and after an explicit request. A missing definition holds a
restart-marked child for cleanup, then the stronger request orphans it. Check that no
abandoned normal phase ran and that the existing abort-handler restart limit still faults
at exhaustion (U02). DE19 owns the run-failure presentation.

## DE17 preparation while DE16 is open

The plan orders delivery **DE16 → DE17 → DE18 → DE19**. Three parts of DE17 can be
prepared and reviewed independently of DE16e. DE17 now runs on the implemented
DE16a–n scheduler on main, and DE18/DE19 implementation can build on it. The
formal dependencies were unchanged: DE17 and Milestone B are accepted only after
DE16/P10 acceptance. Every DE17 criterion holds (U50 since 2026-12-10,
below); DE16 and DE17 were accepted together on branch evidence on 2026-12-10, formal with the integrated gate. Milestone B (DE13–DE28)
stays open.

| Preparatory work | Evidence available before DE16 | Integration after DE16 |
| --- | --- | --- |
| Fake clock and timers | Build a test-only clock with explicit time advance, arm, disarm and late fire. Port early, due, late and backwards-clock programs from Pi's `harness-sleep` and `harness-restart-failure`. Check deadlines and invocation counts without wall-clock sleeps. | Exercise timer failure, stale fire after abort/close, and paused scheduling on the actual scheduler. |
| Sleeping and host wake port | Specify the `sleeping` checkpoint and absolute deadline round trip on Memory/SQLite. Derive the independent `active` flag and earliest `at` deadline from synthetic snapshots and capture Pi's `onWake` trace. Keep this host port distinct from the product's store-local notification in `product_wake.py`. | Connect reservation, disarming and post-adoption `onWake` (U15) to one scheduler. Reopen early or late without moving the deadline or busy looping. |
| Generation retry backoff | Table-test a pure attempt classifier and absolute due-time calculation with fixed settings. Prepare U04 traces for crash in request/poll, clean close, exhausted budget and a replacement clock behind the original. | Persist the charge and deadline together, preserve partials, poll the same handle after reopen and cancel it on run end. Verify retry limits, abort while sleeping/polling and the clean-close resend before DE18 admission work begins. |

**Integration branch status.** The timer and sleeping slices exercise the real
native scheduler on Memory and SQLite. Their tests replay the deadline and
post-adoption wake observations from Pi 1.5.0 (`f9a26365`, `harness-sleep`,
U15), including early and late SQLite reopen. They now run on the DE16k–n
scheduler; every DE17 criterion holds (U50 since 2026-12-10). The U04 implementation executes the pinned
`harness-restart-failure` request, poll, clean-close and exhaustion cases on
Memory and SQLite. A second SQLite SIGKILL before or after the recovery COMMIT
distinguishes a rolled-back charge from a saved attempt, partial and deadline.
Additional native cases abort the sleeping and polling provider and redeliver an
early timer after rollback. [Scheduler and retry status](../durable-sleep-retry.md)

### DE17 acceptance (2026-12-09)

The criteria come from the DE17 row in [plan §5](2026-10-19-durable-execution-plan.md)
(with its release 1.5 clauses, bridge U04 and U15) and item 2 of the
[delivery plan](../durable-plan.md). Tests are in `tests/durable/`. Every named
test that stores anything runs on Memory and SQLite (its fixture or parameter);
`test_de17_clock.py` and `test_de17_attempts.py` exercise the manual clock and
the pure classifier without storage, and process cuts use real SQLite owners.
Scheduler timers, sleeps, wake and provider recovery run on the DE16k–n
scheduler.

| Criterion | Evidence | Verdict |
| --- | --- | --- |
| Reopen preserves the deadline (early, late, repeated reopen, clock behind) | `test_de17_scheduler_sleep.py::test_reopen_before_and_after_deadline` (opens at 1000, 1499, 900 and 1550), `test_de17_sleeping.py::test_early_due_and_late_reads_preserve_the_absolute_deadline`, `test_de17_generation.py::test_native_recovery_matches_pi` (a retry deadline survives a reopen at 900) | Holds |
| No busy loop; a stale or early timer dispatches nothing | `test_reopen_before_and_after_deadline` (three timers for three early opens, none left armed), `test_de17_scheduler_sleep.py::test_early_host_alarm_reoffers_deadline_until_due`, `::test_sleep_alarm_disarmed_and_queued_fire_fenced`, `::test_replacing_earliest_alarm_fences_old_handle`, `test_de17_timers.py::test_disarm_and_late_fire`, `test_de17_clock.py` | Holds |
| Timer failure and owned cleanup timers | `test_de17_timers.py::test_foreground_timer_falls_back_and_reports_once`, `test_de17_owned_timers.py::test_owned_cleanup_timer_fires_and_ends_with_its_invocation` | Holds |
| Host `onWake` after adoption only (U15), paused scheduling | `test_de17_scheduler_sleep.py::test_paused_wake_matches_post_adoption_pi_trace`, `::test_host_wake_reoffers_failure_and_owns_the_alarm`, `test_de17_sleeping.py::test_leaf_snapshots_and_adopted_wake_notifications`, `test_sleep_parked_owners.py` | Holds, with the two declared wake differences ([sleep and retry](../durable-sleep-retry.md)) |
| An interrupted request or poll is charged once | `test_de17_generation.py::test_native_recovery_matches_pi[request-crash, poll-crash, exhausted]` against the pinned Pi traces; `test_de17_generation_sigkill.py::test_atomic_charge_across_two_process_deaths` (SIGKILL in a request or poll and on both sides of the charge COMMIT); `test_uncharged_sleep.py` (a sleeping retry or tool wait is not charged) | Holds |
| The poll handle is reused, also on a replacement clock behind the original | `test_native_recovery_matches_pi[poll-crash]` (reopens at 1000 and 900, behind the original poll at 1010, and polls the same job), `test_de17_generation.py::test_clean_close_preserves_original_poll`, `::test_late_retry_poll_with_zero_delay_advances_deadline`, the poll cases of `test_atomic_charge_across_two_process_deaths` | Holds |
| Cleanly closed work is resent within policy | `test_native_recovery_matches_pi[clean-close]`, `test_de17_attempts.py::test_due_poll_after_clean_close` | Holds |
| Partial retention: an aborted entry once, before the retry | `test_de17_generation.py::test_cut_converts_streamed_partial_once` | Holds |
| Fixed due times and bounded layered retries | `test_de17_attempts.py` (classifier, capped absolute due time); `test_de17_generation.py::test_retry_provider_error_until_budget` (the real OpenAI adapter over an injected HTTP client that answers 503: durable backoff and the retry budget); `test_generation_lifecycle.py::test_actual_codex_transient_sse_has_one_admitted_logical_attempt` (adapter retries suppressed: the same transient Codex SSE failure makes four transport calls standalone and one inside a durable attempt). The bound is one logical attempt allowance: an adapter's own transport fallback inside that attempt (the Codex WebSocket-to-SSE fallback) is not a reissue and is not counted here | Holds |
| Abort while sleeping or polling; a run that ends cancels the job | `test_de17_generation.py::test_abort_cancels_original_deferred_response`, `::test_abort_adopts_no_late_job`, `::test_abort_rechecks_route_after_task_replacement`, `::test_cut_poll_at_restart_limit_cancels_job`; without retries a poll cut off on an earlier replacement clock ends and cancels the original job: `test_native_recovery_matches_pi[poll-clock]`, `test_de17_attempts.py::test_no_budget_to_retry_a_cut_off_poll_on_an_earlier_clock` | Holds |
| The restart limit bounds a charge that keeps being cut off (U04) | `test_de17_generation.py::test_restart_limit_bounds_a_charge_that_keeps_being_cut` (added 2026-12-09): after a cut request or poll, a fault injected before the storage receives each recovery's charge batch fails two owners in turn (repeated pre-storage fault injection; `test_de17_generation_sigkill.py` stays the process-death evidence for the charge COMMIT); each reopen counts one restart, and at the limit the task ends `restart_limit` with one request, no second poll and the job cancelled. `test_native_recovery_matches_pi[exhausted]` covers the separate retry budget | Holds |
| The stored answer records the requested thinking level, also after a poll (U50) | `test_answer_thinking_level.py` (added 2026-12-10): `::test_streamed_and_polled_answers_match_pi_answer_thinking` builds the observation of Pi's `answer-thinking` capture from a streamed answer (reasoning and text deltas through the durable sinks, over the reconstructed completions adapter's requested effort) and a polled one (the job not ready on the first of two polls), read back after a reopen, and matches the checked-in fixture; the adapter reports no level, so `provider_thinking_level` stays unset. `::test_poll_after_reopen_records_the_requested_level` polls the same job after a clean close. `::test_receipt_recorded_without_the_level` settles a receipt written without the level after a cut (its `onYield` hook already sees the level) and refuses one naming another level; `::test_cancelled_provider_answer_settles_without_a_level` settles a cancelled provider's streamed partial with no level; `::test_no_requested_level_keeps_the_previous_arena` keeps old bytes. Codec cases in `test_canonical_codec.py` | Holds (decision below) |
| An unknown deferred model refuses a saved poll | `test_de17_generation.py::test_changed_binding_refuses_saved_poll[changed, missing]`: after a clean close, the poll dispatch on the new host faults the task with no poll, cancel or paid resend (the `missing` case was added on 2026-12-09; a mutant that falls back to a synchronous request fails it) | Holds |
| Retry, deferred and host settings documented | [Sleep and retry](../durable-sleep-retry.md) | Holds |

**Decision (2026-12-09).** The "layered SDK retry bound" of P18 is read as the
native durable transport's single logical attempt allowance
(`generation_transport.py`): the adapter's managed retry loop cannot reissue
inside a durable attempt, so the durable retry is the only retry layer. A
bounded transport fallback inside one attempt stays part of that attempt; for
Codex that is at most three adapter transport starts per logical attempt
(`test_native_openai_codex_provider.py::test_prepared_attempt_reports_three_bounded_transport_starts`). The parent
P rows keep the closure rule of the
[parity gap](2026-11-30-durable-parity-gap.md); they close on a delivered
revision that carries `just test-full` and the pinned chain.

**Decision (2026-12-09), U50 needs its own field.** Native had one field
for the level, `provider_thinking_level`, and transcript replay reads it as
the effort the provider actually used (Anthropic replays it as
`output_config`). Writing the requested level into it, as a fallback,
changes what a later request sends for that historical answer, and an
adapter that clamps the request (Anthropic's `minimal` to `low`) would
still store the clamped level. An attempt did exactly that and was reverted
after review.

**Decision (2026-12-10), U50 holds with a separate requested-level field.**

- *Field.* `AgentAssistantMessage.thinking_level` is the level the request
  asked for, Pi's `AssistantMessage.thinkingLevel` beside its
  `providerThinkingLevel`. `provider_thinking_level` keeps meaning the level
  used; no adapter or replay path reads the new field. Like the other turn
  metadata it takes no part in message equality.
- *Where it is set.* Durable generation sets it from the prepared request's
  saved `thinking` setting on every answer built from a provider result
  (success, failure, a charged retry attempt, an overflow), streamed or
  polled, as Pi's `classify` does. An aborted partial converted after a cut
  records none, like Pi's `convertPartial`, and compaction summaries record
  none (Pi's compaction does not set it). Native's ordinary loop is unchanged.
- *No level requested.* When the host passes no level (`thinking=None`)
  nothing is recorded. Pi's agent state defaults to `"off"` and records
  that; native `None` means "the provider's default", which is not
  necessarily off, so writing `"off"` would claim a level nobody asked for.
  A host that passes `"off"` records `"off"`.
- *Version.* Canonical codec version 4 adds the field to the assistant
  schema as a key present only when set. Encoding still picks the oldest
  lossless arena, so an answer without a level keeps its v1 bytes and only
  a leveled answer (or a request whose history holds one) is v4. Stored
  v1–v3 answers decode with no level: no migration rewrites them. A reader
  without v4 refuses a v4 arena instead of dropping the level.
- *Receipts written before the field.* A response receipt saved by the
  previous writer (arena v1–v3, no level) still settles after an upgrade:
  it gains the frame's requested level before validation, so the settled
  answer and the answer the `onYield` hooks see both carry it. A receipt
  with no provider result (a cancelled provider's partial) gains none,
  like the answer built from it. A receipt that names a different level, or
  a v4 receipt without one, is refused as before.
- *Projections.* Durable RPC messages carry `thinkingLevel` when set;
  `pipy durable` JSON output carries `thinking_level` beside
  `provider_thinking_level`.

**Decision (2026-12-10), DE16 and DE17 accepted together.** The plan
accepts DE17 only after DE16/P10, and every condition of both tables holds
on main, so one acceptance records both parents as `LANDED`. No runtime
change was needed. The acceptance is on branch evidence; it becomes formal
with the integrated gate the coordinator runs before the push, and a
failing gate withdraws it. P08 and P10 (each owned by one of the two) pass;
P18 keeps its DE29 owner. Every P row keeps the status `OPEN` in the
coverage index until the DE45 audit, as since DE01; the evidence ledger
marks P03, P08 and P10 "Passes on branch evidence" and closes them with
the integrated gate on the delivered revision.

DE18 owns submission identity, admission and settlement. DE19 owns inbox boundaries and
failed-run policy. Neither supplies a prerequisite for the ordinary task and Session races
above. [Milestone B and release amendments](2026-10-19-durable-execution-plan.md)
