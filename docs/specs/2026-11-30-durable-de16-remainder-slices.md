# DE16 remainder at Pi 1.5.0

**Status.** Proposed implementation order for the paused campaign. DE16a–c supply an
internal ordinary root-leaf abort. DE16d is a waiting-leaf candidate on the October
checkpoint. Finish R15-4, then port and qualify DE16d on the current tree before starting
this sequence. Its 1.4 review and interrupted full run belong to the saved candidate. The
owner decision on DE16e is still open. [Delivery status](../durable-plan.md) ·
[October handoff](https://github.com/ephes/pipy/blob/35f23ee9a8b9248ba0ee75b607a0de36a03d23eb/docs/handoffs/2026-10-31-durable-paused.md)

Each slice below is one change of roughly two to four hands-on hours, excluding full-suite
and review time. DE16f–i can land while DE16e is parked. DE16j–n need its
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

## DE16e decision proposal

1. Limit the first change to marking ordinary task-owned children and gating their next run phase.
2. Retain the Session FIFO as the sole admission authority for reconcile, reserve and runtime writes.
3. On the line, capture the current graph before writing and evaluate the transaction's final overlay, including new edges.
4. Apply the owner's cancellation intent to each affected current record, preserving its checkpoint and held outcome.
5. Check ancestor intent at both reservation and phase transition, including the interval before a child's own mark is stored.
6. Deliver a signal only after the mark publishes, in R15-4 observer order.
7. Keep the physical invocation slot through callback unwind, cleanup and the joined handoff.
8. Remove the proposed global dirty-metadata and outstanding-reservation veto on unrelated eligible dispatch.
9. A continuous stream of unrelated publications can keep that veto set forever despite a ready task and a free slot.
10. In `ordinary_ownership.py`, `ordinary_abort.py` and `scheduler.py`, make unrelated updates harmless to a decision made from the current on-line graph.
11. In proposed `test_owned_abort_fairness.py`, keep an unrelated publisher active across successive FIFO turns, with a marked owner/child and a separate control task as the only runnable normal phase.
12. Count eligible reservation turns, control-phase entries and forbidden child-phase entries with the slot free and scheduling enabled.
13. Once the earlier FIFO jobs and pending cascade settle, allow one reservation turn with the slot free. Require the control to enter before the publisher stops and count zero forbidden child entries or writes.
14. Race a new child against the mark in both FIFO orders and compare the child-phase barrier with Pi's `harness-cancellation-barrier`.
15. Reopen the stopped design only on the owner's decision for a targeted fairness review. Implementation and its code review follow acceptance of that design.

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
gate until DE18 supplies the literal handle submit, then replay the same case through that
API. Record both schedules explicitly.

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

### DE16j — Cascade and bottom-up drain (requires DE16e)

After DE16e and DE16f, extend the ordinary child primitive across task and conversation
edges in `ordinary_ownership.py`, `ordinary_abort.py` and `scheduler.py`. Walk through
terminal intermediates to live descendants, stop at ordinary background boundaries, and
revisit work admitted below a held failed owner. Preserve a completing owner's outcome. A
waiting task under cancellation follows ordinary owned work even when its durable wait
names an unrelated task.

**Phase and acceptance.** In proposed `test_owned_abort_cascade.py`, use Pi's three-level
bottom-up and owned-conversation cases in `harness-structured` and the failed-cascade
reopen case in `harness-ownership`. Assert each parent's abort entry sees terminal child
receipts, the unrelated wait target and background subtree survive, and a child admitted
before the fence is reached. Cut SQLite between owner and child marks. Reopen twice and
check stable outcomes and absence of late run commits.

### DE16k — Public task abort and owned-child access (requires DE16e)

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
task in a real conversation for this phase. Replay Pi's queued-input withdrawal and
passive-write preservation when DE18/DE19 supply those records, before claiming the full
public conversation contract.

### DE16m — Generic failFast and sibling abort (requires DE16e)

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
prepared and reviewed in isolation while DE16e is parked. Keep production scheduling and
provider behavior on the existing path until DE16 is accepted.

| Preparatory work | Evidence available before DE16 | Integration after DE16 |
| --- | --- | --- |
| Fake clock and timers | Build a test-only clock with explicit time advance, arm, disarm and late fire. Port early, due, late and backwards-clock programs from Pi's `harness-sleep` and `harness-restart-failure`. Check deadlines and invocation counts without wall-clock sleeps. | Exercise timer failure, stale fire after abort/close, and paused scheduling on the actual scheduler. |
| Sleeping and host wake port | Specify the `sleeping` checkpoint and absolute deadline round trip on Memory/SQLite. Derive the independent `active` flag and earliest `at` deadline from synthetic snapshots and capture Pi's `onWake` trace. Keep this host port distinct from the product's store-local notification in `product_wake.py`. | Connect reservation, disarming and post-adoption `onWake` (U15) to one scheduler. Reopen early or late without moving the deadline or busy looping. |
| Generation retry backoff | Table-test a pure attempt classifier and absolute due-time calculation with fixed settings. Prepare U04 traces for crash in request/poll, clean close, exhausted budget and a replacement clock behind the original. | Persist the charge and deadline together, preserve partials, poll the same handle after reopen and cancel it on run end. Verify retry limits, abort while sleeping/polling and the clean-close resend before DE18 admission work begins. |

DE18 owns submission identity, admission and settlement. DE19 owns inbox boundaries and
failed-run policy. Neither supplies a prerequisite for the ordinary task and Session races
above. [Milestone B and release amendments](2026-10-19-durable-execution-plan.md)
