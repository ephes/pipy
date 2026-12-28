# Durable task runtime (DE05b)

Implemented against delivered DE05a `47a81103`. The private native scheduler
runs ordinary phases sequentially on a dedicated asyncio host. A phase waiting
on its own child can also dispatch that child’s abort cleanup (DE16k). It does not activate
the product runtime, export a CLI bridge, or close a parity row.

## Ownership and ordering

The existing SessionLifecycle condition is the single explicit guard for both
lifecycle and scheduler metadata. Every reader and writer uses it: task index,
enabled/closing state, drain scheduling, tentative/active/ended invocations and
join ownership. No callback, backend call, future completion, loop wake, thread
join or final foreign reference disposal runs under that guard. The Session
line remains the only transaction authority.

Reservation rereads the task on the line, resolves an immutable definition and
registers its exact tentative invocation before staging running intent. A failed
reservation retires only that identity. Handler admission follows the completed,
acknowledged Session commit and line release; post-adoption observers only update
the index and request a kick. Phase-start admission and close sealing use the
same guard. A phase admitted before sealing remains owned through its finalizer.

Runtime writes check invocation validity before enqueue and again on the line,
including the latest running state and durable abort mark. Invocation eligibility
ends on the line. Its actual coroutine remains join-owned until it exits.
Cancellation of an API waiter does not cancel accepted scheduler or close work.

Lifecycle alone seals, drains and closes Storage. Its universal close predicate
requires completed close listeners, invocation join, ordinary line drain and the
exclusive terminal line stage, including a failed owner's already-REQUESTED
path. A lifecycle-owned join thread signals phases while their host loop stays
alive, joins their real finalizers and stops/joins that host. Only then can the
healthy terminal stage reread the latest admitted records and rewrite still
running tasks to pending without a restart increment or publication. Failed
owners skip the rewrite. Backend close and path-lock release are last. A phase
that ignores its signal leaves close pending; a timeout never releases ownership.

## Persisted task semantics

[DE09 completed observation](durable-completed-projection.md) is a private reader
of this authority. Its complete synchronous read/registration job owns a real
Session line ticket in an off-host `owned_call`; the caller checks Session
reentry before scheduling it. Cancellation can finish its API/asyncio wrapper
while that ticket still retains actual reads and SQLite ownership. Observer
callbacks are caller-owned and do not participate in the runtime invocation join.
The projection neither dispatches on open nor rewrites task state/usage.

Open changes interrupted running tasks to pending and increments their restart
count once; it dispatches nothing. Explicit resume is idempotent. Definition
names, phase names and memo names use UTF-16 identity, including equivalent
Python spellings after JSON normalization. Version compatibility is numeric.
Creation still accepts arbitrary finite JSON checkpoints without phase checks.

Task progress uses structural JSON equality: object order and numeric zero sign
do not matter, booleans differ from numbers, arrays remain ordered, and missing
differs from null. Document OwnedJson equality remains strict. A changed state
resets restarts; document or memo chatter does not. Memos are first-writer-wins,
including null. Deciding an outcome drops memos and restarts at completing or
terminal. Only actual terminal state retires task documents atomically with
entries; a held completing outcome keeps those documents available.

Unknown/incompatible definitions and unsupported abort-marked work remain inspectable and durable.
Sleeping tasks retain their checkpoint until a reservation observes the deadline or an eligible abort. The internal DE16a implementation adds
only the terminal-only ordinary root-leaf abort subset described below. Ordinary allSettled waits are resumable when every named
target is terminal. [DE16m](#ordinary-failfast-waits-de16m) also supports failFast on directly owned tasks. Ordinary generic ownership and completing
outcomes have the bounded [DE15b consumer](specs/de15b-owned-completing.md).
Reserved model/tool graphs keep their exact existing authority; other unsupported
joins refuse before a phase or terminal outcome. [Cold generic migration](durable-task-migration.md) is supplied by DE14b1;
private owner-local policy publication is supplied by DE14b2. Live definition
replacement and public live settings remain DE14b; full ownership/waits DE15;
cancellation DE16; hooks DE22; reload DE23 ([reload](durable-reload.md)); rich codecs DE06b. These retained
boundaries do not remove any original DE05 acceptance cell.

## Required acceptance

Actual SQLite child-process SIGKILL cuts cover before/during reservation, after
running-intent COMMIT before acknowledgement/phase, and before/after checkpoint
COMMIT/acknowledgement. Repeated open/resume preserves input, checkpoint, memos,
abort marks and correct restart counts. Process groups use bounded stdin/stdout
barriers and full reap, followed by independent reads, integrity checks and lock
reacquisition. ControlledStorage interleavings supplement these real cuts.

Keyed intent/effect/receipt fixtures count external calls and applications
independently. An unsafe effect without a receipt remains uncertain; a safe
fixture reuses its committed idempotency key. Neither proves arbitrary effects
exactly once. Tests also cover end barriers, atomic terminal cleanup, close versus
held reservation/phase/checkpoint, cancelled waiters, actual Storage errors,
acknowledgement loss, adoption failure and failing final rewrite. Failed owners
never dispatch or retry later work. Native Linux, supported Python, actual pinned
Pi comparison, full checks, docs and independent review remain delivery gates.

## Use and scope

Create a private `Session`, then `TaskScheduler(session, definitions)`. `open()`
(or `await aopen()`) reconciles stored records without dispatch. Call `resume()`
explicitly to enable execution; repeated calls do not create another invocation.
`inspect()` returns an immutable tuple of owned records; `to_tree()` detaches
values. Since DE45g2 the scheduler keeps only live task chains (and the
ended tasks that connect a conversation to one) in memory;
`inspect()` reads ended tasks from Storage while the Session is usable and,
after close, returns the live chains plus the 64 tasks that left memory last.
Scheduler transactions read that in-memory graph instead of scanning the
task and conversation tables, so idle conversations and ended work add no
reads to a run. Close the Session, which owns the scheduler lifetime. Sync waiting
methods refuse event-loop threads. A scheduler opens once; reopening storage
uses a fresh Session and scheduler.

To release the slot until a wall-clock deadline, call
`await runtime.sleep_until(until, checkpoint)` and return from the phase.
`until` is an absolute millisecond time on `runtime.now()`'s clock. An early
resume or reopen preserves it. A phase can also arm a one-shot callback with
`runtime.set_timer(callback, delay_ms)`. These callbacks end with the invocation,
including an owned cleanup invocation started by `abort_owned`.
See the [scheduler clock and host wake contract](durable-sleep-retry.md).

After open, private `set_restart_limit(value)` / `await aset_restart_limit(value)`
publish a policy without durable writes, counter reset, wake or enable. Each
reservation and owner inspection uses one snapshot on the Session line.
Explicit `resume()` requests a pass; see [publication and lifecycle semantics](durable-restart-parking.md#private-owner-local-publication-de14b2).

A phase receives `(current_task, runtime, context)`. `await runtime.commit(change)`
passes a scoped `TaskTx` and detached latest running record to `change`. Return
`None` for entry/document-only changes, a running checkpoint state for progress,
an ordinary waiting state, a sleeping state, or a terminal outcome. DE07 retains its
narrowly validated initial generation tool wait. `TaskTx.append_entry(draft)`, `doc(token, key=..., seed=...)`
and `retire_doc(token, key=...)` use the invocation scopes; there is no raw task
replacement or foreign-ID mutation through this facade. DE07 adds scoped
`entry(id)`/`entries()` reads and typed `create_task(task, input)` with the current
task forced as owner and its conversation forced as scope. A foreign entry read
refuses. Reserved generation waiting requires the actual generation receipt plus
all newly admitted model ToolTasks. Ordinary waits use the separate
[DE15c graph validation](specs/de15c-ordinary-waiting.md). A healthy ordinary
generic terminal intent holds as completing while ordinary descendants remain;
final creation under a terminal/completing owner still refuses. See [generation](durable-generation.md).
`await runtime.memo(name)` returns `OMITTED` when absent; a candidate argument establishes a durable first
winner. `await context.signal.wait()` cooperates with shutdown. A phase that
returns without checkpoint progress faults; a committed terminal outcome wins
against a later exception.

A failed host-thread startup fails and closes its Session. A failed join-worker
launch reports failure while retaining ownership; a later `close()` retries that
launch. No timeout or launch failure authorizes releasing a running phase.

The [acceptance ledger](specs/2026-10-19-durable-execution-evidence.md#de05b-runtime-reservation-recovery-acceptance)
maps the original DE05 cells to actual native process/race tests and the pinned
reference comparison. All43 parity rows remain OPEN. The bounded scheduler scans
all current tasks; live-graph indexing/retention and performance ownership remain
DE27/28. The original DE05b evidence made no migration, park/retry, full task ownership,
sleep, abort-handler, tool execution or product activation claim. Later
[restart limits](durable-restart-parking.md) and
[cold generic migration](durable-task-migration.md) have separate bounded contracts. DE07 supplies the bounded provider
phase lifetime and real tool admission described in the generation contract;
[DE08](durable-tools.md) supplies the direct owned model-tool leaf and exact
matching-parent allSettled wake. DE15c supplies bounded ordinary allSettled waits;
full waits/graphs remain DE15.


The direct model-tool exception is checked at candidate, phase-start and runtime
commit boundaries, with current token/abort/input/owner/conversation/round-slot
and prior-result checks. It distinguishes a leaf being owned from a task owning
live descendants. Its reserved-task authority remains separate from the DE15b
ordinary completion hold; neither path may publish an early terminal owner. Graph I/O runs
only on the Session line; the lifecycle condition guards scheduler metadata and
never wraps callbacks, backend reads, joins or foreign-reference disposal.

## Closed operator authority (DE10)

[Inspection/recovery](durable-inspection.md) does not call open/recover/resume or
use the scheduler's candidate path as an inspection probe. Session-only reads
report invocation ownership unknown. The actual owning scheduler additionally
supplies private expected-state capture and explicit nonce-deduplicated new-
attempt authorization through the same scoped Session commit. Its existing
condition guards only owned metadata; current records/rounds/receipts are checked
on the line. Still-owned invocation/finalizer returns busy even after a blocked
checkpoint commits. Late runtime writes remain fenced after retirement, and
close never releases backend/path ownership early. No new scheduler flag, guard,
observer writer, general retry/migration or graph engine is introduced.


The opt-in [DE11 async product session](durable-product-session.md) now composes
this existing native authority. It admits one input atomically, executes only
on explicit resume, and closes through actual Session ownership. Python
activation does not activate the CLI or change legacy defaults. Full private
target binding still occurs at first prepare; CLI/live and pre-prepare P16
acceptance remain DE12. Broader parity obligations remain OPEN.


## Restart limits (DE14a, R15-2)

The [restart limit](durable-restart-parking.md) is an immutable per-owner
default-five ceiling with allowlisted inspection metadata. Nothing parks: the
scheduler faults a generic task at the limit when it reserves it, with detail
`{"reason": "restart_limit"}`, and the built-in tool and generation phases end
their own task, a valid receipt settling unchanged
([built-in endings](durable-restart-parking.md#built-in-restart-limit-endings-r15-2b)).
Bridge slice R15-2a removed the public same-task reset (release 1.5 removed
`retryTask()`); new-attempt authorization remains separate.
Live settings and broader migration/ownership behavior remain deferred.

## Ordinary generic execution and held completion (DE15b)

The private scheduler dispatches compatible ordinary generic owned tasks and
permits their actual commit/memo calls through the same guarded invocation and
Session line. Existing TaskTx.create_task remains the typed creation API: a child
may be created in a legitimate earlier progress commit; creating owned work and
finishing its owner in the same final candidate still meets the existing strict
assembly refusal. No public SDK/CLI query or ownership mutation is added.

A completed terminal intent becomes completing while live ordinary descendants
remain. Traversal crosses ended ordinary intermediates and owned conversations,
but excludes background task subtrees. The one-active-phase scheduler retires
the phase normally so descendants can run. A Session-line fixed point finalizes
held outcomes bottom-up after children settle, also without any pi.tool definition
and during metadata-only cold recovery. Open still dispatches no handler.

Effective foreground ancestor cancellation intent blocks fresh ordinary dispatch
and gated mutation callbacks: nonterminal abortRequested or a held outcome other
than completed. Every reachable ancestor matters, with background cuts; a
background owner's own intent still governs its foreground children. No descendant
abort mark, abort handler, forced signal or fake terminal cleanup is manufactured.
Failed/marked owners remain held while ordinary descendants remain.

For an already admitted handler, previously admitted off-line work is still owned
and may finish; this is not a DE16 cancellation barrier. Later commit/memo refuses.
Before fault/no-progress handling, the phase-step decision preserves its checkpoint
and restart count in pending, including a propagated InvocationEnded or a swallowed
refusal followed by a no-progress return. Actual finalizers still join before
close releases backend/lease ownership. Ordinary allSettled waiting and cycle
rejection have the bounded DE15c consumer below. Later slices add failFast (DE16m)
and abort cascades (DE16j). DE14/DE15/P09 acceptance remains open; every DE16/P10 condition holds on 2026-12-09.

## Ordinary allSettled waiting (DE15c)

An ordinary handler may return a waiting RawTaskState from its existing
TaskRuntime.commit callback, retaining the exact durable checkpoint and naming
existing task IDs. The invocation ends normally. Explicit enabled scheduling
reserves it as running at that checkpoint only when every target is terminal,
regardless of outcome; completing remains live. Empty lists are ready, duplicate
IDs do not create additional authority, and a live target lacking code stays live.
Cold open is metadata-only and preserves waiting checkpoints and restart counts.

The same transaction's immutable capture and genuine staged create/replace
records determine target existence, readiness and combined wait/ownership cycles.
Validation performs no backend reads after callback writes. Terminal targets stop
wait traversal; terminal ownership intermediates still expose live descendants.
Background subtrees cut ownership, while an explicitly named background task
retains its own wait edges. Abort-marked historical waiters contribute ownership
edges without their on edges. Traversal is iterative and evaluates no task code.

Unknown targets and cycles raise UnsupportedTaskExecution before publication;
malformed states retain RecordError. DE16m adds the direct-ownership check for failFast. Intentional earlier ID allocation
is distinct from durable table rollback. Existing current-token, Session-line,
FIFO, close, restart and reserved generation/tool checks remain authoritative.
Private native development on immutable tree7ec9 passed Primary206 + retained223
(429 distinct) and independent Broad18, with whole mypy1143, Ruff/format1275 and
configuration/coverage/strict-doc checks. These results remain qualified to that
source epoch. Independent CODE R1 was accepted as advisory with 0 Critical,
0 Warning and 1 wording Suggestion fixed, not CODE CLEAN. The subsequent private
473→581f integration retained all nine separately corrected upstream test pins.
Joint 4b088 focused 709 and combined b06 finite 27/whole-quality checks remain
separate source epochs; they do not rebind 7ec9 or establish a new paired profile.
This historical checkpoint left P09, failFast, DE16 and all 43 parent criteria open. See the
[bounded specification](specs/de15c-ordinary-waiting.md) for the historical
checkpoint and integrated source boundary.

## Terminal-only ordinary leaf abort (DE16a)

[DE16a](specs/de16a-ordinary-leaf-abort.md) adds internal `aabort_leaf` marking
for a paused, retired ordinary pending root leaf. Mark ACK never enables work;
explicit resume captures immutable abort mode and calls the actual definition's
abort handler. Supported cleanup ends terminal, throws or returns without an
outcome; the latter two fault through a genuine transaction. Nonterminal
progress/wait/sleep/completing and newly owned work refuse before publication.
Current-token, failed-owner, candidate graph and actual close joins are retained.

First mark removes the previous run counter; repeat marking rechecks exact
current-definition eligibility and does not reset the abort counter. Actual
running recovery charges an interrupted attempt, while a pending mark alone
proves no callback entry. The finite abort cutoff faults before code resolution.
The private [DE16b successor](specs/de16b-marked-missing-definition.md) settles an
already-marked eligible pending leaf as `orphaned/missing_task` when the captured
current generation has no definition. This is a terminal transaction, not an
invocation: no initial/run/abort/migrate callback or attempt increment occurs.
Task memos and task-scoped documents retire normally in that transaction.
Present older/newer definitions still hold indefinitely until exact-version
restoration; missing code grants no new marking right. Mark admission, complete
candidate graph, lifecycle/enable gates and cutoff-first ordering remain intact.
No automatic retry, migration, cascade or public abort authority is added.

Native 0d3 Core/retained523 yielded 522 PASS and one qualified Memory cold-reopen
skip; dfdb Broad33/migration62 were separate successful runs. The 512a repair
passed 114 of 115 scoped cases with the same skip and received independent CODE
R2 CLEAN, preserving advisory R1 separately. Combined b06 finite27 and whole
quality1151/1283/configuration/docs checks retain their own epoch.

DE16b Core94 on 74f0 yielded 93 PASS and the same qualified Memory skip. Source
9cc retains those production/Core bytes; its separately executed Broad42, whole
quality and current34/strict-doc checks passed and implementation CODE R1 was
CLEAN. Root accepted one public SQLite mark/remove/resume/terminal-retirement
program per Native/Pi4a08 lane, with initial1/docinitial1/run0/abort0/migrate0
including Native postclose. It is not a cold-crash, internal-counter or durable
Pi uninstall-ACK proof. The external fixture review is a separate gate. These
scoped receipts do not themselves establish a final-source Full or delivery.
At that checkpoint generic failFast, full DE16 and all 43 parent criteria remained open; physical
interrupted-abort observations belong to actual Broad cuts, not typed controls.


## Active ordinary strict root-leaf cancellation (DE16c)

The private [DE16c extension](specs/de16c-active-ordinary-leaf-abort.md) adds only
the exact currently owned ordinary run-mode root leaf to internal `aabort_leaf`.
Committed mark publication signals the cooperative context; the request joins
real run/finally unwind and a drain-owned pending handoff before slot retirement.
Logical `ended` and physical completion are separate, including same-slot
pending-handoff repeats. All strict graph/code/version/restart gates and the
DE16a/b pending candidate remain authoritative. Cancellation does not cancel
owned settlement or cleanup; authoritative native failure wins, including an
escaping run CancelledError. Healthy close can end the request with
SessionClosedError while retaining the real cleanup/lease join.

Root accepted focused QA on immutable 1f50 (receipt `a9fee928`): whole mypy
1155/Ruff/format 1287, Core 166 collection/start/JUnit with 165 PASS and one
existing Memory cold skip (SQLite counterpart PASS), Broad 51 PASS,
and current34 configuration/recipe/coverage plus strict docs. Four new active
cuts, eleven retained cuts and fourteen real OPENER records preserve actual
barriers, process exits and separately captured SQL/callback observations.
These are bounded witnesses, not exhaustive, exactly-once, atomic-counter or
all-platform guarantees. Executable/test/support bytes are held by this docs
successor; the runtime receipts remain qualified to 1f50.

PLAN R2 remains advisory 0C/0W/1S, not CLEAN; actual C7 runtime cases do not
upgrade it or supply independent CODE. At this status checkpoint CODE, public
Pi comparison, Full and Main delivery remain open. Native's extra pending
transaction, running-versus-pending cut accounting and healthy-close request
outcome remain raw differences from Pi 4a08. Public abort, owned cascades,
generic failFast, timers and full DE16/P10/parent acceptance were open at that checkpoint.

## Cancelling a retired waiting leaf (DE16d)

An ordinary task can commit an `allSettled` wait while its phase is still
unwinding. Await `scheduler.apause()` to let that invocation retire. While
paused, `await scheduler.aabort_leaf(task_id)` marks the waiting task. It
must be a strict root leaf with an exact matching definition, just as for
a pending abort. Its saved checkpoint, wait policy and list of targets stay
in storage until the scheduler reserves the abort.

On `scheduler.resume()`, the eligible leaf's abort handler receives the saved
checkpoint even if a target is still pending. The leaf skips its ordinary
continuation. Tasks named in its wait retain their state and can finish
independently. The regression exercises this sequence on Memory and SQLite
in `tests/durable/test_ordinary_abort_waiting.py`.

## Marking an ordinary owner (DE16e)

The internal scheduler operation `await scheduler.aabort_leaf(owner_id)` also
accepts an ordinary non-leaf owner while dispatch is enabled. The target needs
its exact registered definition for the initial DE16e mark. DE16n also lets
a request upgrade an existing restart mark, including on an ordinary leaf
waiting for its missing definition. One Session FIFO transaction walks the final task and
conversation ownership graph. It marks the owner and every live foreground
descendant together, following owned conversations and terminal intermediates
and cutting traversal at background tasks. Each row keeps its current checkpoint
or held outcome. DE16j extends this mark to live `pi.generation` and `pi.tool` descendants.

If a descendant holds the normal run slot, its own mark fences queued runtime
transactions at FIFO grant. The host commit observers see the mark before the
phase receives its signal. The request joins that run through cleanup. If its
stored state is still running, the drain returns it to marked pending before
releasing the slot. A run outside the marked subtree can
keep its slot while the request returns. Once the slot is free, an unrelated
ready task can run on the first reservation while the marked child and
owner wait for a descendant. DE16k can settle a version-blocked descendant
as orphaned on that turn. A later reservation advances its ancestors.

| Order in an existing owned conversation | Native Memory and SQLite | Pi durable 1.5.0 |
| --- | --- | --- |
| Create the child before marking its owner | Both rows share the mark commit. The child drains on resume. | The owner mark and the child's cascade mark are separate. The child settles aborted. |
| Mark the owner before creating the child | The new child starts unmarked. Reconciliation marks it before its first reservation, which selects abort mode. | The cascade reaches the new child and settles it aborted. |

Only the independent control enters its normal phase in both orders.
Native also checks ancestor intent before a runtime write callback and before
the next phase. The literal Pi barrier holds the child's cascade mark in
storage and observes zero entries into its next phase. Under D1 the same FIFO
line covers storage, publication and the grant-time fence.
[Bridge D1 and U14–U17](specs/2026-11-03-durable-release-1.5-bridge.md#deviation-d1-the-session-line-stays-held-through-storage)

To reproduce the paired runs, use the pinned [reference snapshot](durable-reference.md#reproduction)
and set `package` to its `snapshot/packages/durable` directory.

```sh
cp scripts/durable_reference/owner_mark/owner-mark.test.ts "$package/test/"
cp scripts/durable_reference/waits/waits.config.mts "$package/"
(cd "$package" && ../../node_modules/.bin/vitest run --config waits.config.mts \
  --maxWorkers=1 test/harness-cancellation-barrier.test.ts test/owner-mark.test.ts)
uv run pytest tests/durable/test_owned_abort_fairness.py --basetemp="$scratch/native"
```

Pi writes `pi-owner-{child,mark}.json` beside the config. Native records
`native-barrier.json` and `fairness.json` in the relevant case directories.
The fairness cases put unrelated task and ownership publications on both sides
of each reservation. A private scheduler mutant vetoed normal candidates when
the graph changed since the previous turn or another reservation was queued.
It missed the first free turn in all four store and slot combinations.
Counting only the publisher commit immediately ahead of that ticket reproduced
all four misses. Ignoring that one commit let all four controls run.

## Draining an owned subtree (DE16j)

On an enabled reservation the scheduler derives any missing marks below an
explicitly marked ordinary owner or an ordinary owner holding a failed,
faulted or other non-completed outcome. The same foreground walk crosses a
terminal intermediary and an owned conversation, and stops at a background
root. This includes work admitted later into an existing conversation.
A running normal phase also watches for a newly committed ancestor intent or
changed ownership edge. Its mark can publish and wake the phase while it
still holds the physical slot.

An abort reservation and the phase-entry check on the Session line both
require all live foreground descendants to have settled. A durable wait on an
unrelated task contributes no hold to a cascade. Each parent's handler can
read its children's terminal receipts. If work arrives in an owned conversation
after the handler's entry grant, the next cleanup transaction checks the graph
again. While that child is live the parent cannot commit its outcome. It
returns to marked pending and its handler can be entered again after the
child drains. A completing owner retains its decided outcome through finalization.

Owned generations and tools use their own row marks for the grant-time fence,
post-publication signal and running-to-pending handoff. Their normal provider
and model-tool authority checks still apply. The mixed-run test admits a real
model round, attaches it to an ordinary owner via a Session task replacement
while its phase holds the slot, then marks the owner. Cleanup records a saved
tool receipt when present. An interrupted execution with no receipt retains
the `interrupted` reason. A generation closing its stored tools round records
one correlated result per call in assistant order.

| Witness | Pi durable 1.5.0 | Native Memory and SQLite |
| --- | --- | --- |
| Three levels and an owned conversation | Abort entries run leaf, child, owner. Each lower level has already settled. | The leaf receipt is committed at child entry, and the child receipt at owner entry. The background subtree and unrelated wait target keep their original rows. |
| Work under failed ownership | A refused cascade commit fails the harness. Reopen derives the missed mark. | A refused derived mark leaves both SQLite rows intact. Resume aborts the child once and finalizes the original failed outcome. |
| Explicit mark and recovery | The owner and the derived child marks can occupy separate commits. | D1 puts all live rows in the owner mark. A SQLite process killed immediately before COMMIT leaves the original rows. A kill immediately after COMMIT leaves every mark. Passive reopen preserves those rows. Resume runs only cleanup and the second reopen preserves every logical table. |

In the pinned reference snapshot, the following commands retain the upstream
MemoryStorage calls and the native publications and SQLite process evidence.
Every DE16/P10 condition holds on 2026-12-09
([checklist](specs/2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01)).

```sh
cp scripts/durable_reference/cascade/*.mts "$package/"
(cd "$package" && ../../node_modules/.bin/vitest run --config cascade.config.mts \
  --maxWorkers=1 test/harness-structured.test.ts:639 test/harness-structured.test.ts:870 \
  test/harness-structured.test.ts:961 test/harness-ownership.test.ts:675 \
  test/harness-ownership.test.ts:979)
uv run pytest tests/durable/test_owned_abort_cascade.py --basetemp="$scratch/cascade"
```

The Pi setup writes `pi-cascade-*.json` beside its config. The native case
directories contain `native-cascade.json`, `native-mixed.json`,
`native-mark-cut.json` or `native-failed-cascade.json`.

## Aborting a conversation's ordinary tasks (DE16l)

On an open native scheduler, `await scheduler.aabort_conversation(conversation_id)`
marks the live foreground tasks reachable from that conversation in one Session
transaction. The walk follows task ownership and owned conversations through
terminal intermediates. Each background task shields its subtree. Starting
at an owned conversation limits the walk to that conversation and its descendants.
The call resumes dispatch for a nonempty selection and waits for foreground idle.
A completing owner keeps its decided outcome while its children drain.

Pass `background=True` to cross background boundaries at admission. The call
waits for the selected IDs to settle and then for foreground idle. Background
work admitted later can remain live when the call returns. A newly admitted
foreground root can delay idle and complete normally, even after an empty mark.
Cancelling a caller after the mark releases its wait. Another observer can
await the same drain. An idle scope requires no storage writes or task creation.

| Witness | Pi durable 1.5.0 | Native Memory and SQLite |
| --- | --- | --- |
| Cancel the caller during cleanup | The caller's signal rejects the wait. Marked tasks subsequently settle aborted. | Cancelling the asyncio caller leaves the foreground handler running. A second idle observer sees the leaf's abort receipt and the parent's saved outcome. |
| Include background work | Both ownership edges are followed. A background root added after the mark survives. | The mark batch includes the admitted background root, its task child and the task in its owned conversation. A later background root stays pending. |
| Reopen at the mark | The upstream witnesses use MemoryStorage. | Refusing SQLite COMMIT preserves the original rows. Losing its acknowledgement preserves the whole mark. Reopening runs no phases until dispatch resumes. The drained receipts survive a second reopen. |

Only live foreground descendants hold ordinary cleanup. Even with an inbound
wait or a terminal ancestor, an explicitly marked task with missing code can
settle as `orphaned/missing_task`. Reserved generation and tool descendants
use DE16j's ordinary-owner cascade; since DE43c4 a plainly marked reserved
root (a conversation abort's mark) holds cleanup authority too, so a
conversation abort also reaches a bare generation root. An undecided task
with a mismatched definition version rejects the transaction. DE16k owns
blocked-task resolution. The product's `abort()` (DE43c4,
[product session](durable-product-session.md)) is this conversation abort.

With the private DE19a inbox, `test_abort_queued_inbox.py` replays Pi's
queued-input cases from `harness-ownership` (lines 609, 656 and 695) through an
owner abort and a conversation abort. Live generations make the owner's
conversation and its owned conversation busy. As in Pi, queued writes stay
queued, a display-only write keeps its entry and the aborted owner's own
queue survives the owner abort. Two SQLite reopens observe the same rows.
Since DE19d native also settles the queued inputs in scope
`unanswered/aborted` and removes their items, as Pi does: a conversation abort
in the commit of its mark, an owner abort in the scheduler's reconcile commit
below the cancelled owner, before drained owners are finalized. Cuts on either
side of those commits publish the marks or the cascade together with the
withdrawal.

To record the reference batches, use the v1.5.0 snapshot (`f9a26365`) and
`package` from the [reference runner](durable-reference.md#reproduction).
Vitest writes the actual MemoryStorage calls to `pi-cascade-*.json` in the
package. The native scope and SQLite reopen cases write
`native-conversation-abort.json` in their pytest directories. The inbox
replay writes `native-abort-queued-inbox.json` with the submission rows,
inbox items and entries before abort, after it and after each SQLite reopen.

```sh
cp scripts/durable_reference/cascade/*.mts "$package/"
(cd "$package" && ../../node_modules/.bin/vitest run --config cascade.config.mts \
  --maxWorkers=1 test/harness-ownership.test.ts:597 test/harness-ownership.test.ts:656 \
  test/harness-ownership.test.ts:871 test/harness-structured.test.ts:999 \
  test/harness-structured.test.ts:1575 test/harness-structured.test.ts:1588)
uv run pytest tests/durable/test_conversation_abort.py --basetemp="$scratch/conversation"
uv run pytest tests/durable/test_abort_queued_inbox.py --basetemp="$scratch/inbox"
```

## Public task abort and owned-child access (DE16k)

On an open native task scheduler, `await scheduler.aabort_task(id)` selects an
ordinary task by ID, including a background task. An unknown ID raises
`ValueError`. A terminal task returns `"terminal"` without a write. A live
target returns `"marked"` once the Session commits the decision and the affected
normal run exits its finalizer and hands off its checkpoint. Scheduling can
remain paused. To wait for the terminal record, use `await scheduler.await_task(id)`.
Repeating the request during an abort handler leaves that handler running.

When a selected leaf has no active invocation, the FIFO decision consults the
current definition and that binding’s migration evidence. Missing code settles
`orphaned/missing_task`. An older definition gives `task_too_old`. An absent
or failed migration gives `migration_failed`. A successful migration stores
the new input, version and checkpoint with the mark. A selected owner with
live children defers code resolution until the children drain. A blocked leaf
can settle in the request itself, including while dispatch is paused. SQLite
reopen preserves this receipt even if the original definition is available again.

Inside a phase, `await runtime.abort_owned(id)` checks the stored direct owner
and the calling invocation in the mark transaction. Unknown and foreign IDs
raise `ValueError`, including foreign terminal IDs. The call returns after the
child’s terminal receipt commits. While the owner holds the normal run slot,
its phase host can dispatch marked cleanup in the requested child’s foreground
subtree. Two callers can await the same cleanup. Cancelling one caller during
storage preserves the admitted decision. Pause joins the admitted owner and
its cleanup. Close signals and joins active callbacks before releasing storage.

Pi 1.5.0 (`f9a26365`) calls `abort` with `keepRestart=true` from
`abortOwned`, preserving a live child’s `abortReason: "restart"` while it
waits for the child’s terminal receipt. Native follows the same rule. The
owner’s cleanup driver drains the child's foreground subtree bottom-up with
the restart reason. Missing code holds the child and its waiter. While the
owner occupies the slot, the usual busy-definition publication rule applies.
A host can release that wait with an explicit `aabort_task`, which settles
a missing leaf as `orphaned/missing_task`. [Pi scheduler](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/src/harness/scheduler.ts#L2777-L2787)

| Observation | Pi durable 1.5.0 and native |
| --- | --- |
| Hold the background run’s finalizer, then its abort handler | The first hold delays the public acknowledgement. During the second hold a repeat returns `marked`. One abort handler settles the task. |
| Abort a direct child twice from a running owner | Foreign access rejects. The child settles once and the owner can commit its next state after the receipt. |
| Reopen a flagged child with a foreground leaf | The leaf and then the child run abort cleanup with the restart reason. The owner continues after the child’s terminal receipt. |
| Reopen blocked work under a changed registry | The request returns `marked` and the stored orphan receipt identifies the reason. Another reopen preserves it. |

For a successful migration Pi stores the original version with the mark and
records the new version on abort reservation. Native stores the migrated
checkpoint in the mark transaction. Both reach the new version’s abort receipt
after reopen. Pi may already have dispatched the child’s normal phase. Native keeps the
owner’s normal slot and dispatches the requested cleanup. A new public mark
targets an ordinary task. An owner may also join a generation or tool child
already marked for restart cleanup. DE16l covers ordinary conversation abort.
DE19d makes conversation abort submission-aware: it withdraws queued inputs
and keeps queued writes (`test_abort_queued_inbox.py`,
[product session](durable-product-session.md)). Since DE43c4 public
conversation abort marks a bare generation root too. Every DE16/P10
condition holds on 2026-12-09.

With `package` set to the pinned release snapshot’s `packages/durable`, run
the eight paired programs alongside the five upstream cases. The Pi programs
write `pi-public-*.json` beside the config. The native cases retain the
observed rows in `native-*.json` beneath the pytest base directory.

```sh
cp scripts/durable_reference/waits/waits.config.mts "$package/"
cp scripts/durable_reference/public_abort/public-abort.test.ts "$package/test/"
(cd "$package" && ../../node_modules/.bin/vitest run --config waits.config.mts \
  --maxWorkers=1 test/public-abort.test.ts test/harness-tasks.test.ts:842 \
  test/harness-tasks.test.ts:984 test/harness-tasks.test.ts:1041 \
  test/harness-blocked.test.ts:412 test/harness-ownership.test.ts:1204)
uv run pytest tests/durable/test_public_task_abort.py --basetemp="$scratch/public-abort"
```

## Abandoning flagged work on restart (DE16n)

Create a task with `tx.create_task(..., abandon_on_restart=True)` to run it
normally on the current scheduler and abandon its unfinished work on a later
scheduler. Opening captures the IDs of live flagged tasks. Inspection can
read their records before resume. The first enabled reservation checks the
current rows and marks surviving, unmarked tasks with `abortRequested: true`
and `abortReason: "restart"`. It takes no execution slot. Newly created tasks
are outside that snapshot. The next pass runs even when every captured task
had already settled or received an explicit mark.

A restart mark starts a fresh abort-handler restart budget. Reopening an
already marked task preserves that budget, including the recovery charge for
an interrupted handler. At the limit the scheduler faults the task with
`restart_limit` before it looks for the definition. Below the limit, a blocked
definition holds the task for cleanup instead of orphaning it, as in Pi durable
1.5.0. A definition is blocked when it is missing, older than the stored version
(`task_too_old`), or newer without a migration or with a migration that throws.
An owner waiting on a held task keeps waiting. Inspection reports the hold as
`definition_missing`, `stored_version_newer` or `migration_failed` instead of
`abort_requested`. The scheduler does not call a failed migration again for the
same installed definition.

Two actions release the hold. Installing the exact stored version lets the abort
handler use the saved checkpoint. For a task that owns work or has an owner, a
newer definition whose migration succeeds also works: the migrated checkpoint
reaches the abort handler. A strict root leaf still needs the exact stored
version, as for every mark since DE16b; Pi would migrate it. Alternatively, an
explicit request on that task or a foreground ancestor replaces the restart
reason. A blocked definition then settles the task as `orphaned` with
`missing_task`, `task_too_old` or `migration_failed`, and the owner continues.

| Case | Pi durable 1.5.0 | Native Memory and SQLite |
| --- | --- | --- |
| Flagged owner holding a completed outcome | The child settles aborted before the owner publishes its saved result. | The child receives the restart reason and the owner retains its result. A separate held-failure case gives the child the stronger request. |
| Missing definition two levels below an explicit request | The leaf waits under the restart mark. The top's request upgrades both lower marks in successive commits, and the leaf settles as `orphaned/missing_task`. | A second reopen preserves all three rows. One explicit mark commit upgrades the whole subtree under D1. The leaf orphans and both ancestors finish cleanup. |
| Restart and `failFast` reach one sibling in the same pass | The sibling's first published mark is a request. Missing code then orphans it. | The same request wins. A foreground child outside the wait set retains its restart reason. |
| Owner-bound cleanup | An abandoned task with missing code waits for installation. An explicit abort can instead orphan it. | DE16k's `abort_owned` keeps the child's restart reason and waits for its receipt. A separate explicit request orphans the child and releases the owner. |
| Owned child with a too-old, unmigratable or failing definition | `#reserve` orphans a blocked abort only without a reason, and `blockedReason` reports the drift for a restart mark (source at the pin; no paired trace). | The child keeps its restart mark across two reopens while its owner waits, with the drift reason in inspection. A request on the owner orphans it with Pi's reason. A migrating definition instead runs the restart cleanup. |

The native three-level case holds the top task in an ordinary wait. Pi's
dormant top enters its normal phase before the explicit request. The native
trace captures the rows before resume, after the cascade, on second open,
after the explicit mark and after settlement. SQLite reopens the same file.
The Memory test carries the published in-process snapshot into a fresh test
store. A real native model round also checks that a flagged generation
abandons its pending tools before they execute. DE19 owns the presentation of a run failure.

To reproduce the raw traces, use the [pinned reference snapshot](durable-reference.md#reproduction)
at `v1.5.0` (`f9a26365`) and its `snapshot/packages/durable` as `package`.

```sh
cp scripts/durable_reference/restart_abandonment/*.mts "$package/"
(cd "$package" && ../../node_modules/.bin/vitest run --config restart.config.mts \
  --maxWorkers=1 test/harness-cancellation-barrier.test.ts:109 \
  test/harness-cancellation-barrier.test.ts:162 test/harness-cancellation-barrier.test.ts:206 \
  test/harness-blocked.test.ts:233 test/harness-blocked.test.ts:454 \
  test/harness-nested-tools-restart.test.ts:222 test/harness-nested-tools-restart.test.ts:290 \
  test/harness-nested-tools-restart.test.ts:353)
uv run pytest tests/durable/test_restart_abandonment.py --basetemp="$scratch/restart"
```

Pi writes the observed MemoryStorage and SQLite batches to `pi-restart-*.json`
beside its config. The native case directories contain `native-first-pass.json`
and `native-upgrade.json`.

## Invocation gate at job start (DE16f)

When an ordinary running leaf's abort mark publishes, the scheduler fences
the captured run on the Session line. Each invocation-bound transaction checks
its authority when the FIFO grants its ticket, before reading storage or
entering its callback. A write that took its turn earlier survives. The run
retains its slot through physical cleanup and handoff. During that interval
the host can install a same-name, same-version replacement. The old callback
finishes its own cleanup and a fresh abort reservation captures the replacement.

| Held-mark case (bridge U14) | Pi durable 1.5.0 | Native (D1) |
| --- | --- | --- |
| Job start | The handle submit can start while the mark's storage call is held. | The queued transaction starts after storage and publication, and raises `InvocationEnded` at grant. |
| Child conversation | One `pi.user` entry. The submission settles `unanswered` with reason `aborted`; inspection shows no live child submission. | Zero callback entries, zero child history entries and zero submission records. The earlier entry remains in the original conversation. |

The native Memory and SQLite cases use the transaction behind `TaskRuntime`.
Their destination conversation belongs to a separate task so the marked run
satisfies the DE16d strict-leaf rule. DE31a replays the case through the
invocation-bound handle (`runtime.conversation(id).submit(draft)` with a
write draft, `test_conversation_handles.py`): the queued submit raises
`InvocationEnded` at grant with the same zero counts. DE31b repeats it with
an input draft (`test_conversation_inputs.py`): no entry, submission or live
generation task reaches the destination. DE16e/j extend the fence to marked foreground descendants. With these replays every DE16/P10 condition holds on 2026-12-09 ([checklist](specs/2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01)).

To reproduce both traces, start in the pipy checkout with the [reference
runner prerequisites](durable-reference.md#reproduction). The upstream checkout
used here had HEAD `11296003`. The runner archived tag `v1.5.0` at `f9a26365`
from it and installed the pinned lockfile in the snapshot. The Vitest config
resolves workspace packages from those sources. Its observer records the actual
MemoryStorage batches from the upstream held-mark test.

```sh
scratch=$(mktemp -d)
uv run python scripts/durable_pi_comparison.py reference \
  --pi-source "${PI_MONO_DIR:-$HOME/src/pi-mono}" --output "$scratch/pi"
package="$scratch/pi/snapshot/packages/durable"
cp scripts/durable_reference/held_mark/*.mts "$package/"
(cd "$package" && ../../node_modules/.bin/vitest run --config held-mark.config.mts \
  test/harness-ownership.test.ts:1068 --maxWorkers=1)
uv run pytest tests/durable/test_ordinary_abort_active.py -k held_mark \
  --basetemp="$scratch/native"
```

The Pi batches are in `$package/held-mark-batches.json`. The two pytest case
directories contain `held-mark-memory.json` and `held-mark-sqlite.json` with
task publications, callback observations and the final stored records.

## Cancelling one wait (DE16g)

On an open scheduler, `await scheduler.await_task(id)` resumes dispatch and
returns the immutable terminal `TaskRecord`. An unknown ID raises `ValueError`.
`await scheduler.await_idle(conversation_id)` resumes dispatch and returns
when the conversation's ordinary foreground subtree has no live tasks.
Omit the ID to cover every ownerless conversation. Traversal follows task
and conversation ownership through terminal ancestors and skips background subtrees.

The wait reads the current committed state and attaches its listeners during
one Session FIFO turn. A later commit delivers its result after host commit
observers. Cancelling the asyncio task while it is queued removes the ticket.
After attachment, cancellation removes both the commit and close listeners.
A surviving caller continues to wait for the same run. DE18 will reuse the
acquisition and cleanup rule for submission waits.

| Witness | Pi durable 1.5.0 | Native Memory and SQLite |
| --- | --- | --- |
| One caller gives up | The caller's abort signal rejects with its supplied error. | `Task.cancel("stop waiting")` raises `CancelledError("stop waiting")` before or after attachment. Listener counts return to baseline. |
| Shared run | One phase entry, no abort marks, survivor gets the completed record. Reopened MemoryStorage returns that record. | One phase entry, no abort marks, same completed record on immediate replay and after SQLite reopen. |

For the raw traces, export tag `v1.5.0` (`f9a26365`) using the reference
runner as in [DE16f](#invocation-gate-at-job-start-de16f). With `package` set
to its `snapshot/packages/durable`, run from this repository:

```sh
cp scripts/durable_reference/waits/waits.config.mts "$package/"
cp scripts/durable_reference/waits/cancel-one-wait.test.ts "$package/test/"
(cd "$package" && ../../node_modules/.bin/vitest run --config waits.config.mts \
  --maxWorkers=1 test/cancel-one-wait.test.ts test/harness-ownership.test.ts:871 \
  test/harness-lifecycle.test.ts:330)
uv run pytest tests/durable/test_task_wait_cancellation.py --basetemp="$scratch/waits"
```

Pi writes `pi-wait-{task,idle}.json` beside its config. The original ownership
test separately cancels a conversation abort after marking. The lifecycle
test counts subscriptions during cancelled watch acquisition. Native writes
`native-wait.json` in each parameterized case directory.

## Closing with an admitted commit (DE16h)

When the Session seals while a terminal task commit is still inside storage,
the attached wait raises `SessionClosedError`. A later wait queued on the
Session line also checks the seal at grant, even if it then sees the terminal
record. New writes reject at admission. The writer drains its admitted batch
and publishes its sequence once. The commit observer sees that publication.
The completed watch has already ended and keeps its last snapshot.

If publication selects a receipt first, a host observer can call
`request_close()` and the selected receipt still reaches its waiter after
host observation. Cancelling the first `aclose()` caller releases its wait.
A second caller joins the shared shutdown. The scheduler signals the active
phase, waits through its cleanup, and returns the stopped task to pending
before releasing storage. Shutdown adds no durable abort mark.

| Observation | Pi durable 1.5.0 | Native under D1 |
| --- | --- | --- |
| Attached and later wait | Both reject with “Harness is closed”. A new write rejects with “Session is closed”. | Both waits and the new write raise `SessionClosedError`. The later wait gets its turn after the single stored batch publishes. |
| Publication and watch | One terminal write and one publication. The task-graph watch ends with zero frames from that write. | One terminal write, published at the preceding sequence plus one. The ended completed watch gets zero new frames. |
| Join and reopen | A cancelled close rejects with “stop waiting”. The second close returns after callback exit. Reopened MemoryStorage shows the terminal value and the other task pending. | The first close raises `CancelledError`. A second in-process SQLite opener is refused during cleanup. Storage closes after the callback exits and the scheduler thread joins. Reopen returns both records unchanged. |

With the [DE16g reference snapshot](#cancelling-one-wait-de16g), copy the
close program and run the literal group-commit and lifecycle cases alongside it:

```sh
cp scripts/durable_reference/waits/close-admitted.test.ts "$package/test/"
(cd "$package" && ../../node_modules/.bin/vitest run --config waits.config.mts \
  --maxWorkers=1 test/close-admitted.test.ts test/harness-group-commit.test.ts:758 \
  test/harness-lifecycle.test.ts:235 test/harness-lifecycle.test.ts:280 \
  test/harness-lifecycle.test.ts:444)
uv run pytest tests/durable/test_session_batch_writer.py \
  -k 'close_drains_admitted or wait_selected or seal_wins' --basetemp="$scratch/close"
```

Pi writes `pi-close-admitted.json` in the durable package. The native Memory
and SQLite directories contain `native-close.json`. DE26 extends the
writer drain to deferred changes: a clean close stores everything held before
it releases the store (`test_deferred_progress.py::test_a_clean_close_stores_everything_held`). Every condition of DE16/P10, the wider
cancellation contract, holds on 2026-12-09.


## Ordinary failFast waits (DE16m)

An ordinary phase can commit a waiting state with `policy: "failFast"`. Each ID
in `on` must belong directly to the waiting task, including children created
in that commit. Missing and foreign IDs reject the transaction. Both policies
use the final staged ownership and wait graph for cycle checks. Use `allSettled`
to wait on foreign tasks.

A member with a held or terminal `failed`, `faulted`, `aborted` or `orphaned`
outcome triggers cancellation. Reconciliation preserves each decided failure and
marks the other live members of this wait set. Their foreground descendants
drain through the ordinary cascade. Native task creation makes task-owned
children foreground. If a stored row represents a directly owned background
member, its explicit wait-set mark survives cancellation of its waiting parent.
The waiting parent and its children outside
the set keep their own state. The parent resumes at its saved checkpoint once
every named member is terminal. An empty set is ready on the next pass.
A paused, retired root leaf with an empty wait can still be marked for abort.
On resume its abort handler receives the saved checkpoint, including after reopen.
`await runtime.outcomes(ids)` reads detached terminal outcomes in argument order,
including duplicates, on one invocation-bound Session turn. A missing or live ID
raises `ValueError`.

| Barrier | Pi durable 1.5.0 | Native Memory and SQLite |
| --- | --- | --- |
| A payment holds its failure while a grandchild drains | The sibling settles aborted while the grandchild's cleanup is held. The outside child can already be running. | The sibling's abort receipt and the failing child's held outcome are visible together at grandchild cleanup. With one slot and the outside definition withheld, the outside child stays pending. The resumed parent holds its own completion until that child settles. |
| Two successive wait sets | The second payment can finish during the first wait. The next checkpoint joins payments two and three. | A previously settled member releases its place in the second wait. The last member releases the checkpoint, which reads both outcomes in reverse ID order. |
| Failure committed before sibling mark | A seeded SQLite failure survives close and reopen. Only cleanup runs for the live sibling. | A SQLite writer exits immediately after the failure COMMIT. Passive reopen sees the failure and the unmarked sibling. Resume derives the mark, and a second reopen preserves every logical table. |

Under D1, a native reservation can publish sibling marks and the first abort
reservation in one batch. A failure published while a sibling is running also
wakes reconciliation before that slot retires. The sibling observes its own
published mark before its signal.

With the [reference runner snapshot](durable-reference.md#reproduction) at
`v1.5.0` (`f9a26365`), set `package` to its `snapshot/packages/durable`:

```sh
cp scripts/durable_reference/fail_fast/*.mts "$package/"
(cd "$package" && ../../node_modules/.bin/vitest run --config fail-fast.config.mts \
  --maxWorkers=1 test/harness-structured.test.ts:372 test/harness-structured.test.ts:386 \
  test/harness-structured.test.ts:707 test/harness-structured.test.ts:1106)
uv run pytest tests/durable/test_ordinary_waiting.py -k fail_fast --basetemp="$scratch/native"
```

Pi writes the MemoryStorage or SQLite batch calls to `pi-fail-fast-*.json` beside
the config. The native case directories retain `native-held.json`,
`native-subsets.json`, `native-active.json` and `native-reopen.json`.

## Raw-history entry reads (DE20d)

`await runtime.entries(query, limit, cursor=None)` pages the raw entries
visible from the task's conversation, including fork ancestry (Pi 1.5
`TaskRuntime.entries`, bridge U48). `query` is `None` or a dict with
`order` (`"ascending"` or `"descending"`, default descending), `minEntryId`
and `maxEntryId`. Any other key, including `conversationId`, raises
`TypeError`. `limit` must be an integer from 1 to 2⁵³ − 1, the page sizes
Storage takes (`ValueError`; SQLite clamps its internal row count), and
`cursor` a `Cursor` from an earlier read (`TypeError`). These checks run
before the guarded Storage read, because a Storage error inside it fails
the Session. The page's `next` cursor continues the scan. Reads run as
invocation-gated transactions, as `runtime.commit` does.

These reads return history, not context. Head markers and edits apply only
to the derived context ([Context](durable-context.md)). A compaction
summary or a reset appends its own entry, which later pages include. Every
existing entry stays visible and unchanged. `HookApi.entry()` and `entries()`,
the hook side of U48, read the same history ([hooks](durable-hooks.md#hookapi), DE22a).


## A run ended by another task's commit (DE36a2)

A commit can make the row of a running task terminal while the task's
phase still runs: `end_nested` in a caller's commit settles a nested child
`aborted`, as every abort settlement does. When such a commit is published
(its row is terminal and carries the abort mark), the scheduler signals the
task's run before the publication returns, also when an earlier mark
already fenced it, and its late commits meet the terminal row and change nothing. A task that
publishes its own terminal outcome is not signalled by it; its signal is
set when its phase retires, as before.

The signal (`TaskSignal`, `durable/task_signal.py`) orders the end against
a tool's start: a tool's worker enters its port only through `claim()`,
which fails once the signal is set and otherwise records the port's cancel
event, which the signal then sets in the same locked step. A child ended
before its port never runs its tool; one already in its port finds its
`ToolContext.cancel_event` set by the time the publication returns. See
[durable tools](durable-tools.md#codemode-recovery-guide-de36d).

## Signals and waits for any task (Pi 1.6)

A task can sleep until someone answers. `define_signal(name, version, schema)`
in `native/durable/signals.py` names the kind of answer; its JSON schema checks
every delivery. The phase commits a sleep on one or more keys and returns. The
task then holds no invocation, survives a restart, and keeps no process busy:

```python
APPROVED = define_signal("app.approved", 1, {"type": "boolean"})

async def ask(task, runtime, context):
    await runtime.commit(lambda tx, row: {
        "status": "sleeping",
        "checkpoint": {"phase": "answered"},
        "signals": [APPROVED.key("deploy")],
        "until": runtime.now() + 86_400_000,  # optional
    })

async def answered(task, runtime, context):
    state = await runtime.read_signal(APPROVED, "deploy")
    # state.kind is "value" (state.value) or "expired"
```

`scheduler.signal(task_id, APPROVED, "deploy", True)` (`asignal` on an event
loop) delivers from outside and resumes scheduling. `tx.signal(...)` does the
same inside a commit, before its first table write. The result is:

| Result | Meaning |
| --- | --- |
| `delivered` | Stored with the task, also before it sleeps on the key |
| `duplicate` | The key already holds a value |
| `invalid` | Not JSON, not matching the schema, or an empty key |
| `closed` | The task ended or is marked for abort, or the key expired |
| `not_found` | No such task |

- The first listed key that holds a value ends the sleep. Each key serves one
  wait. If `until` comes first, the listed keys that hold nothing expire, and a
  later delivery is `closed`. If a value came first, a later one for another
  listed key is kept for the next sleep, even past `until` (Pi expires it).
- A sleep that has neither `until` nor signals, or lists a key that served a
  wait, is refused.
- `task["state"]["wake"]` says why a task runs again: `time`, `expired`,
  `signal` with its key, or `tasks` with the ended ones. It stays until the
  task commits another checkpoint, also through a restart. The built-in
  generation and compaction tasks do not record it (Pi does).
- A wait with `"policy": "any"` ends once one of its tasks is terminal. The
  others keep running; `runtime.abort_owned(id)` ends an owned one.
- A submission draft may carry `"notify": {"taskId": ..., "key": ...}`. The
  commit that settles the submission delivers `SUBMISSION_SETTLED` with the
  settled record to that task. A task that is gone fails nothing.

Values live in the task's memos. The SQLite and JSONL formats did not change;
an older pipy refuses to open a store that holds such a task.
