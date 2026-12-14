# DE31 — subagents on owned conversations and tasks

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
spec §§5.4–5.5 (ownership, background boundaries, waits) and §6
(submissions); code `harness/harness.ts` (`boundConversation`,
`Conversation.abort`/`waitForIdle`), `harness/types.ts`
(`ConversationHandle`, `TaskRuntime.conversation`,
`ToolExecutionApi.conversation`), `harness/scheduler.ts`
(`abortConversation`, `waitForIdle`, the idle scopes and the forgotten
task-chain index), `harness/submissions.ts` (`admit`, `submit`). Tests:
`harness-ownership` (the handle cases from "gives a tool an
invocation-bound handle…" on), `harness-submit-in-commit` (the four
handle cases, #11149), `harness-continue` (continue through a handle),
`harness-after-run` (an after-run task admitting through its own
conversation), `harness-storage-failure` (a handle submit on a failing
Storage), `harness-idle-scopes`, `harness-scheduler-retention`
(forgotten chains), `spec-usage`, and the examples
`21-subagent-foreground.ts`, `22-subagent-background.ts`,
`23-child-tasks.ts` and `28-sandbox-per-conversation.ts`.
Plan row
[DE31 / DE30](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P09, P21, P29 and P32 (and the subagent half of P19), which
stay OPEN until the pinned comparison closes them. Docs:
[Conversation handles](../durable-conversation-handles.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What Pi calls a subagent

Pi has no built-in subagent tool. A subagent is an application pattern on
three primitives, and the examples are the reference product code:

1. **A child conversation owned by a task.** A tool call (or a task)
   creates a conversation with `ownership: {kind: "task", taskId}`; the
   owner's abort reaches the child's work, and the owner's terminal
   transition waits (`completing`) until the child's foreground work ends.
   A background owner (an anchor task) makes a child that outlives the
   parent's turns.
2. **An invocation-bound conversation handle.** `api.conversation(id)` /
   `runtime.conversation(id)` returns `{id, submit, abort, waitForIdle}`.
   Every operation, and every operation of a submission it returns, checks
   the invocation first and runs under its signal; after the invocation
   ends they reject, while admitted work stays durable. `submit` takes any
   draft (input, write, continue) in its own commit or in the caller's
   commit (`submit(tx, draft)`).
3. **Request IDs and ownership for replay.** A replay-safe tool rerun finds
   its child through `scanConversations({ownerTaskId})` and gets its
   submission back through `requestId: "subagent:<taskId>"`, so a restart
   repeats neither the child nor its paid request.

DE31 ports these primitives, then a native `subagent` tool built on them
the way examples 21 and 22 build theirs.

## What main already has

- **Owned conversations in Storage and ownership.** `tx.create_conversation`
  with task or conversation ownership, `ConversationQuery` filters
  `ownerTaskId`/`ownerConversationId` (`storage.py`), ordinary owner holds,
  cascades and conversation abort (DE15, DE16e/j, DE19d,
  `ordinary_ownership.py`, `ordinary_abort.py`); idle waits over the
  ordinary scope (`TaskScheduler.await_idle`, `ordinary_idle`).
- **Conversation creation (DE30b).** The built-in creation hook gives every
  conversation `pi.inbox`, `pi.usage`, `pi.provider` and `pi.agent` (an
  owner copy for a task-owned one); the host `Conversation` handle has
  `commit`, `configure`, `context`, `entries`, `fork`, `reset`
  (`conversations.py`).
- **In-commit admission (DE18d, DE43e).** `submissions.admit_in` holds an
  admission inside the caller's own `acommit()` before its first table
  write; the product's `_submit_in_commit` and the host commit's `host_tx`
  admit product inputs through it.
- **Write submissions (DE19a/b, DE30a).** `inbox.admit` appends an idle
  write at once or queues it, with request IDs, stale heads and resets, in
  a synchronous transaction.
- **The invocation gate (DE16f, D1).** `TaskScheduler._gated` checks the
  invocation when a job starts and again at grant: an operation queued
  behind a published abort mark raises `InvocationEnded` before its
  callback. The held-mark case runs through the raw gated transaction
  (`test_ordinary_abort_active.py::test_held_mark_fences_queued_invocation_at_grant`).
- Not on main: any `conversation(id)` on a task runtime or a tool, a
  handle, task- or tool-created owned conversations from inside a phase
  (a tool task owns no conversation, `tool_graph._foreign_work`), dispatch
  of a conversation's work while an invocation that awaits it runs (the
  scheduler runs one main invocation; only abort cleanup and nested tool
  calls get an owned drain), a subagent tool, the scoped idle checks and
  the forgotten task-chain index.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE31a | Invocation-bound handle with write submissions: `TaskRuntime.conversation(id)` (a gated read; `None` when absent), `ConversationHandle.submit(draft)` in the invocation's gated commit and `submit_in(tx, draft)` in the task's own commit or a host commit of the same Session, for Pi `write` drafts (an async port of the DE19 write admission, pinned equal to `inbox.admit`); the returned submission's `status()`; rejection after the invocation ended or its mark was published; the literal held-mark handle-submit replay (D1). Input and continue drafts refuse `not_supported`. | main | Implemented |
| DE31b | Inputs and continues through the handle: one input admission for any conversation (the product conversation through DE18d's `_admission`, any other through a conversation admission seeded from its `pi.agent`), `whenBusy` steer/followUp queueing, `whenIdle: reject`, continue; the entries carry the task's `byTaskId`; the four `harness-submit-in-commit` handle cases, the `harness-continue` and `harness-after-run` handle cases, a handle submit on a failing Storage; the held-mark replay with an input draft. | DE31a | Implemented |
| DE31c | Awaited child work: while an invocation awaits work in a conversation it owns (handle `wait_for_idle`, a bound submission's `wait`), the scheduler dispatches that conversation's work on the invocation's owned drain (as DE24b does for nested calls); handle `abort(background=)` and a bound submission's `abort` (withdraw) from a phase; `TaskTx.create_conversation` owned by the task and `scan_conversations(owner_task_id)`; ordinary-task ports of `harness-ownership` "invocation-bound handle…", "aborts a subagent run with its parent's conversation…", "lets a running tool abort its owned child…", "lets a background supervisor resubmit after a restart…". | DE31b | Implemented (c1: drain, waits, child runs; c2: abort, owned creation) |
| DE31d | Tool-owned child conversations: a `pi.tool` task may own conversations its call creates (lift `_foreign_work` for them), the tool API's `conversation(id)`, `commit` and running `details`; the tool's terminal result holds (`completing`) until its owned children's foreground work ends; cleanup of the children of a tool call that throws or is interrupted while the run continues (P21); a replay-safe rerun with the same child and submission. | DE31c | Implemented |
| DE31e | Native foreground `subagent` tool (opt-in extension; defaults unchanged), Pi example 21: a task-owned child with the parent's agent minus the subagent extension, `requestId` `subagent:<taskId>`, the child's answer as the result, `details.conversationId`; child usage on the child's `pi.usage` only (P19); SIGKILL and reopen while the child's provider or a child tool runs. | DE31d | Implemented |
| DE31f | Background subagents, Pi example 22: anchor and reporter background tasks, spawn/send/stop/status, reports as follow-up inputs, survival of the parent's ordinary abort, `abort(background=True)` reaching them, completed children queryable and usable later; restart mid-answer. | DE31e | Implemented |
| DE31g | Scoped idle checks and the forgotten task-chain index (P29): Pi `harness-idle-scopes` and the forgotten-chain cases of `harness-scheduler-retention`; DE27f kept contexts switch to scoped checks; the DE28e graph shows subagent routes. | DE31c | Implemented |
| DE31i | Background work beside the main conversation, Pi example 22: a background invocation that starts an awaited wait parks (leaves the main slot for an owned slot), so the main conversation answers while a reporter waits and its `stop` reaches the work the reporter waits for; the main drain leaves the parked wait's scopes to its owned drain; host aborts of a parked task join its run; Memory, SQLite, reopen, SIGKILL while the reporter waits and while the main agent answers beside it. | DE31f | Implemented |
| DE31j | Waits of a parked background run on its own or an ownerless conversation (decisions 15, 56): the main drain runs that work beside it, so the wait need not refuse `not_supported`. j2: an owned drain's per-row rules (restart cut-off, generic migration, abort cleanup) ask the reserving owner's dispatch rule, so a pause no longer hangs on an awaited child (decisions 78–80). | DE31i | Implemented (j2: owned drains while paused) |
| DE31k | Several main invocations (Pi `#invocations`): foreground work of different conversations side by side, a foreground invocation that waits releasing the main slot; one fence and abort-join model for every slot (the main-run-only paths `_observe`, leaf abort admission, `apause`, definition publication). | DE31i | Implemented (decisions 81–87) |
| DE31h | Host conversation handle methods on DE30b's `Conversation`: `agent`, `submit`, `compact` (DE29b's `compact`), `abort`, `wait_for_idle`, `watch` (DE28d); conversation selection APIs (scan by owner, per-conversation agent and environment selection for DE32b, example 28). | DE31b, DE29b | Implemented |

Order: a → b → c → d → e → f → i. DE31g needs only DE31c and can run beside
d–f; DE31h needs only DE31b. DE31j and DE31k follow DE31i. Each slice is sized for about three hours;
DE31c may split its drain (c1) from abort and owned creation (c2) if
review grows it. Product, RPC and TUI surfaces stay with DE42/DE43.

### Items earlier slices deferred to DE31

| Deferred item | From | Slice |
| --- | --- | --- |
| The literal invocation-bound handle submit of the held-mark case (U14), the last DE16/P10 replay | DE16f, [acceptance checklist](2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01), [task runtime](../durable-task-runtime.md) | DE31a (write draft, native D1 schedule); DE31b repeats it with an input draft |
| The handle reuses DE18d's shared in-commit admission and the `host_tx` rules (one admission function) | DE18d, DE43e | DE31b (DE31a reuses `admit_in` for writes) |
| `harness-submit-in-commit` handle cases (#11149) not mapped by DE18d | DE18d | DE31b |
| Pi's scoped idle checks and the forgotten task-chain index | P29, DE27f ([document history](../durable-document-history.md)) | DE31g |
| Subagent routes in the task graph; completed children stay queryable | DE28 (P28/P29 rows) | DE31g (graph), DE31f (usable children) |
| Host handle methods `agent`, `submit`, `compact`, `abort`, `wait_for_idle`, `watch` | DE30b ([forks](../durable-forks.md#not-yet)) | DE31h (the invocation-bound `abort`/`wait_for_idle` in DE31c) |
| Conversation ownership across background boundaries; children usable after completion | P09 | DE31c, DE31f |
| Cleanup and terminal holds for owned children and missing tools | P21 | DE31d |
| Child usage outside the parent's ledger | P19 | DE31e |
| Per-conversation agents and environments | P32, DE32b's dependency | DE31h (selection); DE32b keeps the adapters |
| Subagent tool calls in RPC events and the SDK view | DE43f | Stays DE43f, after DE31e (`details.conversationId`) |
| Subagent tool calls in the TUI | DE42 ([TUI](../durable-tui.md)) | Stays DE42, after DE31e |
| A task's conversation handle in the host-commit docs | [product session](../durable-product-session.md) | DE31b updates the note |
| Subagent spans | `harness-telemetry` | DE39 |

### Overlaps

| Area | Other milestone | Who takes what |
| --- | --- | --- |
| Compaction | DE29 (in progress: DE29f1 blocking threshold) | DE29 owns every compaction module and rule. DE31 never touches `compaction*.py` or `generation_compaction.py`. A child conversation compacts by DE29's rules because it is an ordinary conversation; DE31h's `compact` handle method only calls DE29b's `compact()`. |
| Forks, context at an entry, reset, tree | DE30 (in progress: DE30c context at the fork point) | DE30 owns `forks.py`, `context.py`, `conversation_reset.py` and `conversations.py`' creation hook. DE31 creates children through the DE30b hook and never changes fork or context derivation; DE30e's tree lists task-owned children like any other. DE31h adds methods to DE30b's `Conversation` only after DE30c lands. |
| Inbox and boundaries | DE19 (done) | DE31a reads `inbox.py` helpers and does not change them; its async write admission is pinned equal to `inbox.admit`. |
| Views, watches, graph | DE28 (done) | DE31g extends the graph with routes; the watch for DE31h is DE28d's. |
| Product, RPC, TUI | DE42, DE43 | No DE31 slice changes a product default. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Own modules.** `scheduler.py` (2449 lines) and `session_core.py`
   (2451) stay strictly below 2452 lines. DE31a adds
   `conversation_handles.py`, a `TaskConversations` base of `TaskRuntime`
   like DE28b's `TaskWatching`; `scheduler.py` changes only in its base
   list and one import. Later slices add `conversation_drain.py` (DE31c)
   and `subagent_tool.py` (DE31e).
2. **A handle is invocation-bound by the D1 gate.** Every handle operation
   calls `_check` first and runs in `_gated`, so it is fenced at job start
   and again at grant, exactly as the raw held-mark transaction. After the
   invocation ended or its abort mark was published, an operation raises
   `InvocationEnded` and writes nothing. Pi lets a queued submit land before
   the mark's publication and then aborts its run (U14); native rejects it,
   as D1 already does for every invocation job.
3. **Drafts are Pi's `SubmissionDraft` objects.** A dict with `type` and
   that type's fields only (`write`: `entry`, `requestId`; `input`:
   `content`, `entry`, `whenBusy`, `whenIdle`, `requestId`; `continue`:
   `requestId`); anything else is `DurableProductError("invalid_request")`
   before the line, as the inbox refuses. Input content other than text is
   `not_supported` (DE31b).
4. **An async write admission, pinned to the sync one.** `inbox.admit` runs
   in a synchronous transaction; a handle commits on the phase loop.
   `conversation_handles.admit_write` ports the write branch to `AsyncTx`
   over the same helpers (`supported_write`, `head_target`, `request_key`,
   `same_type`, `INBOX`). A test runs both on the same states (idle,
   display-only behind a queued reset, busy, stale head, replay, conflict)
   and requires equal records. Changing `inbox.py` (DE19, read by DE30) to
   share one body would touch an area other workers own.
5. **Spelling of the two forms.** Pi overloads `submit(draft, ctx)` and
   `submit(tx, draft)`; native names them `submit(draft)` and
   `submit_in(tx, draft)`. `submit_in` takes the `TaskTx` of the
   invocation's own `runtime.commit()` or an `acommit()` transaction of
   the same Session (Pi accepts any transaction of the harness); another
   task's `TaskTx`, a sync transaction or another Session's raises
   `ForeignTransaction`. A task commit already passed the invocation's
   gate; on a host transaction the handle first runs the gate's
   in-transaction checks (`authorize`: running unmarked task, an owner's
   cancellation intent, model-tool authority), which are reads. It admits
   through `admit_in`, so it precedes the commit's first table write and
   refuses a second admission (review round 1).
6. **Submissions a handle returns.** `submit` returns a bound submission
   with `id` and `status()` (a gated read of the committed record, as a
   dict); `wait()` and `abort()` come with DE31c, where awaited work can
   run. `submit_in` returns the submission ID, as Pi.
7. **Lookup.** `conversation(id)` validates the ID like every Storage ID
   and reads the record in a gated transaction; any committed conversation
   is reachable (Pi does not restrict it to owned ones).
8. **Entries carry the task.** An admission inside a task commit appends
   with the task's `byTaskId`, as the transaction core already does for
   every append of a scoped commit.

### DE31b decisions (2026-12-08)

9. **One input admission, its own module.** `conversation_inputs.py`
   holds `admit_input`, Pi `admitSubmission` for input and continue
   drafts, run inside `admit_in` (reads before the first table write):
   request ID first; busy is a live generation of the conversation (as
   `inbox._busy`) or, for the product conversation, its latest run active
   (DE18d's rule, so a run held for `afterRun` tasks is busy); busy input
   queues as a steer or follow-up, `whenBusy: reject` input and any
   continue refuse `busy`; idle `whenIdle: reject` input refuses `idle`.
   Writes keep DE31a's `admit_write`. `inbox.py`, `submissions.py` and
   `durable_product_api._admission` are not changed.
10. **The product conversation delegates.** The product session registers
   itself for the scheduler it creates (`register_product`, a weak map; no
   `scheduler.py` change). For the conversation its binding header names,
   idle admission calls `_admission(..., in_commit=True)`: one admission
   function, with DE18d's in-commit rules. Because a handle's invocation
   runs inside the product's `resume()`, an idle product input refuses
   `already_admitted` and a continue `busy`, exactly as a host commit
   during a resume. A product conversation reached through a scheduler the
   product did not register, and an input `entry` (DE18d places `pi.user`
   only) refuse `not_supported`.
11. **Any other conversation's seed comes from its `pi.agent`.** The
   generation's provider request names the agent's model and `cwd`
   (default `.`), has no system prompt (the agent's sections render at
   prepare, DE21c) and advertises no tools, so a child run cannot widen
   any authority; DE31e decides what a subagent child is offered. Without
   a model the idle admission refuses `not_supported` before any write (Pi
   admits and fails the run `no_model`; native has no host model getter).
   The run is a `pipy.run` document keyed by the generation, as the
   product's; the session-scoped product header is never written for it.
   Queue modes are Pi's defaults (one at a time); per-conversation modes
   come with DE31h. As `submissions.start_continue` does for the product,
   a continue opens at `runFailure.first` only when the failure names the
   latest run (the conversation's newest generation), since a later run
   that answered keeps an older failure (DE19d; review round 1).
   The product registry holds both the scheduler and the product weakly
   (review round 1).
12. **Admission only.** DE31b admits; nothing dispatches a non-product
   conversation's generation until DE31c, so it stays pending and the
   child stays busy. In a product store a live generation of another
   conversation keeps the product's own admission refusing `incompatible`
   (DE18d's live-task gate). No default extension submits elsewhere.
13. **`authorize` and `_gated` stay duplicated.** Sharing them would grow
   `scheduler.py` past its pin; DE31b leaves both as DE31a landed them.

### DE31c1 decisions (2026-12-08)

14. **The awaited drain is the owner's owned drain.** A wait registers
   its conversation for the invocation (`conversation_drain._AWAITED`, a
   count per wait, phase host only) and starts the invocation's owned
   drain (DE16/DE24b); `nested_candidate` falls through to
   `awaited_candidate`, which reserves the live tasks of the registered
   conversations' ordinary scope (`conversation_targets`, no background
   crossing) through the main drain's `_candidate`, after the run-end
   reconciliation and owner finalization limited to that scope. The
   drain stays alive while a wait is registered (`owned_pending`). A
   sleeping task in scope arms a foreground timer that wakes the drain.
   `scheduler.py` changes only in an import and that pending line; the
   moved DE15 boundary (`_owned`) freed the lines.
15. **Only owned conversations are awaited.** A conversation is awaitable
   when walking up its owner edges reaches the waiting task. Native runs
   one invocation at a time, so nothing could run any other
   conversation's work while the invocation waits: such a wait (the
   task's own conversation included) refuses `not_supported` unless the
   submission is already settled or the conversation idle. Pi waits
   there, since its scheduler runs conversations side by side. DE31j
   lifts this for a background run that parks (decisions 70–76).
16. **Child runs.** A generation controls a run when the run document
   keyed by it is active, outside the product conversation
   (`conversation_inputs.child_run`); `_run_of` checks that first, so a
   child run settles `done` on its answer and a generation without a
   product catalog consumes the inbox of such a run.
   `start_successor` seeds a child's successor from its `pi.agent` and
   never writes the product header (`child_successor`). The DE15
   boundary no longer refuses a generation because its conversation is
   owned; owning live work or a conversation still refuses.
17. **Marks reach a child on the drain.** `_observe` fences and signals
   only the main run. A commit listener (`_marks`) does the same for a
   run an awaited drain reserved when its mark is published, and
   `ordinary_abort.handoff` accepts an owned slot, so the marked child is
   handed back `pending` and its abort runs under the owner's cascade
   authority. The native transport still joins its request thread.
18. **Child tools and run-end tasks.** The awaited scope gets the main
   drain's tool-graph reconciliation and graph entries, and the tool graph
   no longer refuses a model tool or a generation's round because the
   conversation is owned (owning a conversation still refuses), so a
   child's tool round runs on the drain. A catalog-less generation holds
   and ends a child run for its `afterRun` tasks as a product generation
   does (`hold_run`, `end_held`; review round 1).
19. **No product catalog for children yet.** A generation bound to the
   product's recovery catalog narrows authority by the catalog, which
   names the product conversation only, so a child run under the product
   scheduler faults at prepare and its wait returns `unanswered`
   (`faulted`). Giving a child its own catalog, or none, is DE31e's (what
   a subagent child is offered); c1 runs children under catalog-less
   generation definitions (review round 1).
20. **Restart.** A wait holds nothing durable: after a restart the phase
   reruns, its keyed submit returns the admitted submission and the wait
   drains the child again; an interrupted child request is retried under
   the generation's retry settings.

### DE31c2 decisions (2026-12-08)

21. **Own module.** `conversation_children.py` holds the handle abort,
   the async withdraw, the abort authority rule and `TaskConversationTx`,
   a base of `TaskTx`. `scheduler.py` changes in its base list, one import
   and one authority line in `_finalize_owned` (2440 lines);
   `ordinary_abort._drained` gets the same rule; `conversation_drain`
   registers awaited scopes with a background flag.
22. **Abort authority of a child's reserved work.** The c1 obstacle:
   `mark_conversation` refuses a reserved target without an ordinary
   owner's cascade, and `_drained` gives a directly marked generation no
   cleanup authority. The handle abort marks in its own gated commit
   (not through `mark_conversation`), and `owner_aborted` grants cleanup
   and finalization authority to a plainly marked task (no
   `abortReason`) whose conversation has a task owner. Nothing else marks
   reserved work there plainly (public and leaf marks need an ordinary or
   root-leaf target; nested and restart marks have their own authority),
   so the rule says "its owner's handle or a cascade marked it" and is
   derived from durable state after a restart. Tool tasks of a marked
   child generation are in the conversation's scope, so the same commit
   marks them and they have the same authority. The host
   `aabort_conversation` kept DE16j's refusal for reserved targets
   without a cascade; DE31h decided it (decision 44).
23. **Owned subtree only.** As with waits (decision 15), the abort refuses
   `not_supported` before any write when its scope has live work and the
   conversation is not in the task's owned subtree (its own conversation
   included); an idle scope only withdraws its queued inputs (Pi's
   commit) and returns.
24. **Waiting.** As Pi's `abortConversation`: with `background`, wait
   until every reached task is terminal, then for the conversation's
   foreground idle. Both waits run on the owned drain (DE31c1); an awaited
   scope now carries whether it crosses background tasks. A child run the
   drain reserved is signalled by c1's mark listener. A version mismatch
   refuses as the host's conversation abort does.
25. **Withdraw.** `submission.abort()` is `inbox.withdraw` ported to
   `AsyncTx` (pinned equal on the same states), in the invocation's gated
   commit; it returns `aborted`, `already_placed` or `settled` (a bound
   submission is never `not_found`).
26. **Owned creation.** `TaskTx.create_conversation()` takes no ownership
   argument: the task is the owner, as `TaskTx.create_task` fixes its
   owner. The DE30b creation hook runs when the Session is a harness
   (`Conversations`); a plain Session's child is bare. The ending commit
   is refused by the existing owner validation ("Conversation owner task
   N is terminal"), so the task faults as in Pi.
   `scan_conversations(owner_task_id=None)` returns every conversation a
   task owns (default: this task) as a tuple; Pi's tx scans any query,
   native reads by owner only.

### DE31g decisions (2026-12-08)

27. **A count index in its own module.** `idle_scopes.py` holds
   `IdleScopes`: per conversation the number of counted tasks (live, not
   background) below it, and how many counted tasks reach an ownerless
   conversation (the Session-wide scope). A query is a lookup. Pi walks
   down a `#below` index at each check; counting gives the same predicate
   (DE15's `ordinary_idle`, still the full recompute the diagnostics
   compare against) with constant-time checks. The brief named
   `conversation_drain.py`; the index serves every waiter and kept
   contexts, not only the drain, so it is its own module.
28. **Applied in the scheduler's own publication step.** `_observe`
   applies the publication's task rows to the index under the scheduler's
   guard, right after it installs them in its record mirror, so no reader
   sees the mirror and the index disagree; `_recover` builds it once over
   every record (`fullIdleChecks` counts that build and never grows after
   open, where Pi counts none). A task's owner, conversation and
   `background` and a conversation's owner never change, so a task changes
   the counts only when it starts or stops counting, and only above it.
   `scheduler.py` grows by seven lines (2447: the import, the field, the
   open build, the publication step and the once-per-wait expiry sample)
   and drops its per-commit graph rebuild in `_wait_idle`; the handle's
   `wait_for_idle` reads the index too.
29. **Paths, no recursion.** Each counted task keeps the conversations
   above it; a task owned by a counted task reuses its owner's path, so a
   chain created in one commit costs one step per task, and a walk up an
   ended chain is a loop (3,000 deep in the tests, three times Python's
   recursion limit). Pi's 20,000 links take about 145 s natively: the host
   commit that ends them grows quadratically in the transaction itself
   (8.8 s for 5,000 links, 34 s for 10,000, the same with the index
   disabled), which is outside this slice (a DE45 budget). The index then holds
   nothing for ended work (Pi's forgotten chains: `index_sizes` returns to
   its baseline after every subagent cycle and equals a fresh reopen).
30. **No chain loading.** Native's record mirror holds every task record
   (`inspect()`, `wake()`), and holds and cascades read the ownership graph
   inside each scheduler transaction (DE15), so a walk up a forgotten
   chain reads memory and no admission waits for a Storage read. Pi's
   "count work whose chain is not loaded as inside" and "loads the chain …
   before admitting it" hold trivially and are tested as their outcomes.
   Bounding the mirror itself is open (P29 stays OPEN): it changes
   `inspect()` and the wake projection, which read it, beyond this slice.
   Follow-up: DE45g2 bounded it (ended chains leave the mirror, new work
   below one loads its path back first; see the
   [DE45 work order](2026-12-09-durable-de45-slices.md#de45g2-scheduler-repair-of-f1-and-f2)).
31. **Kept contexts settle by flips.** The index records, per publication,
   the conversations whose idleness flipped; a task (or conversation)
   publication drops expired kept ranges first, oldest idle first from an
   ordered index (re-sorted when the clock goes back, Pi `#markIdle`), then
   starts or ends idle periods only for the flipped ones. An entry commit
   into a kept idle conversation drops it when its expiry, fixed when it
   went idle, passed (Pi); kept ranges still never advance from
   publications (DE27f), so Pi's "an entry commit cannot extend it" has no
   native counterpart. Pi's expiry at "a reconcile pass with nothing to
   do" is the sample of an idle wait (native's pass does not run while an
   invocation holds the slot).
32. **Graph routes need no new node field.** A subagent route is a tool
   (or any) task owning a child conversation whose tasks name it; DE28e's
   nodes already list owned conversations and drop ended tasks. DE31g pins
   that shape; completed children stay queryable through Storage (DE31f).
33. **Not ported.** Pi's spawner case (a task's terminal commit creating a
   task in another conversation) has no native `TaskTx` spelling; the
   rejected-commit case keeps its point with a rejected own child. The two
   queued-input withdrawals below a forgotten chain and the
   "no queued-submission scan when nothing cancels" count need a busy
   child conversation with queued inputs; native withdraws through the
   in-transaction graph (DE19d, `test_abort_queued_inbox.py`), and these
   ports are open. Pi's `wake()` "reads only sleeping tasks while work is
   active" is a cost bound; native ports its results, and the wake
   projection still reads every record (with the mirror above).

### DE31h decisions (2026-12-08)

41. **The scheduler is attached, the logic has its own module.**
   `Conversations.attach(scheduler)` binds the Session's `TaskScheduler`
   once (another Session's refuses); Pi's Harness owns its scheduler,
   native constructs the two separately. `conversation_host.py` holds the
   methods; `conversations.py` adds thin delegating methods and the
   `env` option. `scheduler.py` and `session_core.py` are unchanged.
   Methods that schedule work resume the scheduler first, as Pi's do, so
   without an attached, opened scheduler they raise before any write;
   `agent` only reads and needs an attached scheduler with an agent source
   (review round 1).
42. **Spellings.** Host methods that only exist as coroutines use the
   scheduler's host spellings: `asubmit`, `asubmit_in`, `aabort`,
   `await_idle`; a `HostSubmission` has `status()`/`astatus()`,
   `await_settled()` and `aabort()`. `agent`, `env`, `compact`, `watch`
   and `scan` have a sync form and an `a` form, like the DE30b methods.
   `acompact` runs DE29b's sync admission on a worker thread (DE31 does
   not change `compaction*.py`).
43. **One admission.** `asubmit` and `asubmit_in` run
   `conversation_handles._admission` inside `admit_in`, the function a
   phase's handle uses (DE31a/b), so the product conversation still
   admits through its registered product and a child through its
   `pi.agent`. `asubmit_in` takes only an `acommit()` transaction of the
   Session: a task's `TaskTx` refuses `ForeignTransaction`, since a phase
   uses its invocation-bound handle and its gate.
44. **The host abort reaches a child's reserved work (DE31c2's open
   point).** `mark_conversation` accepts a reserved target (generation,
   tool task) when an ordinary owner's cascade reaches it, as before, or
   when its conversation has a task owner: DE31c2's `owner_aborted` then
   grants its cleanup authority from the plain mark, derived from durable
   state after a restart (tested with a SIGKILL after the mark's
   `COMMIT`). Pi aborts a child conversation's runs from the host; a
   refusal would leave the host no way to stop a runaway subagent short
   of aborting its parent. An ownerless conversation's live generation
   keeps DE16j's refusal: the product aborts its own through its leaf
   abort, and giving every plainly marked generation authority would
   change that path's semantics (registry drift of a standalone leaf).
   (Superseded by DE43c4: the plain mark grants the authority in every
   conversation; the leaf path is `_ordinary` and unchanged.) The
   reserved work runs wherever it would have run: on the owner's awaited
   drain, or on the main drain while no invocation holds the slot.
45. **Selection seam only.** `agent()` resolves the committed `pi.agent`
   with the attached scheduler's `AgentSource` (Pi resolves with the
   Harness registry and settings); without one it raises. `env()` calls
   the host's `env` builder with an `EnvTarget` (`conversation_id`, the
   agent's `cwd`, `read`: the Session) at each call and returns its
   result, `None` without a builder; a sync `env()` refuses an awaitable
   result (`aenv()` awaits it). Nothing calls the builder yet: DE32b wires
   it into tool execution. `scan` is Pi's `scanConversations` over
   committed records, with `ownerTaskId`, `ownerConversationId` and
   `order` only; it returns records, not handles.
46. **Queue modes stay harness-wide.** Decision 11 deferred
   "per-conversation modes" here. Pi has none: `steeringMode` and
   `followUpMode` are Harness settings. Child runs keep Pi's defaults
   until a slice passes the settings to `conversation_inputs` (DE31e
   decides what a subagent child runs with).

### DE31f decisions (2026-12-08)

54. **Own module, opt-in.** `subagent_background.py` ports example 22:
   `background_subagent_extension()` is Pi's `subagent-tools` extension
   with the `subagent` tool (replay-unsafe registration
   `pipy.durable.subagent-background`, revision 1) and the
   `app.subagent-anchor` and `app.subagent-reporter` tasks, so a host's
   agent source installs the tasks with the tool and pending reporters
   resume after a restart. The `app.subagents` conversation document maps
   names to `{conversationId, reported}` and records `reporters` by the
   calling tool task's ID (a string key). Its tool shares the name
   `subagent` with DE31e's foreground extension (both examples call it
   so); a registry installs one of them. Nothing installs it by default;
   `scheduler.py` and `session_core.py` are unchanged.
55. **Background work from a task commit.** `TaskTx.create_conversation_task(
   task, input, *, background=False)` is Pi's `tx.createTask(def, input,
   {ownership: {kind: "conversation"}, background})`: the task's own
   conversation owns the new task, so it outlives the creating task (a
   tool call). `TaskTx.create_conversation(owner_task_id)` takes the
   calling task or a task the same commit created in its conversation
   (the anchor); Pi accepts any task, native refuses an older task so a
   commit cannot graft a conversation onto work it does not hold.
   `TaskTx.configure` reaches any conversation the commit created.
56. **Waiting below the task's own conversation.** Decision 15 let an
   invocation wait only on its owned subtree. A reporter waits on a
   sibling's child: the anchor, not the reporter, owns it.
   `conversation_drain.reaches` adds the conversations whose owner chain
   ends in the waiting task's own conversation through a task owner
   (both hang below the main conversation). `wait()`, `wait_for_idle()`,
   the handle's `abort()` and `TaskTx.entry` use it. The task's own
   conversation and ownerless conversations still refuse
   `not_supported`: while the invocation holds the slot only its owned
   drain runs anything, and a conversation below its own has no other
   runner; reservations stay transactional, so two drains never run one
   task.
57. **One invocation at a time.** While a reporter waits, its owned drain
   runs the subagent's work and the main conversation waits (Pi runs them
   side by side). The main agent still answers first: after a spawn or
   send call its generation precedes the new reporter. Work a reporter
   waits for holds the main conversation until it settles: a slow or
   retry-sleeping subagent blocks the main agent's next turn, so the main
   agent's `stop` reaches only subagent work no reporter waits for (from
   the tool alone, in practice none; the main conversation's ordinary
   abort stops at the background reporter and cannot free it either). The
   host frees it with its conversation abort of the subagent (DE31h),
   which also stops a request in flight and leaves the reporter nothing to
   report, or with `abort(background=True)` of the main conversation.
   Running the main conversation beside a waiting reporter needs several
   main invocations in the scheduler (open; review round 1). Superseded by
   DE31i (decisions 62–69): a waiting reporter parks beside the main
   conversation, whose `stop` then reaches the work it waits for.
58. **Aborts.** The host's ordinary abort of the main conversation stops
   at the background anchor and reporters (the background boundary), so
   a subagent's answer is still reported; `abort(background=True)` marks
   the reporter and the child's run (authority from DE31c2's
   `owner_aborted`, the child being task-owned), the reporter ends
   `aborted` and nothing is reported. The main run's own Esc stays DE16j's
   leaf abort, which refuses a run that had a tool round (unchanged).
59. **Reads the tool needs.** Native's tool API has no `snapshot`; the
   tool reads `app.subagents` in a commit of its call. `status` calls a
   subagent `working` while its conversation has a live generation
   (`conversation_handles._busy`; Pi reads `LiveDoc.run`).
60. **What a subagent is offered.** The child's owner is an ordinary task
   (the anchor), so decision 11 holds: its generations advertise no tools
   (Pi's child copy keeps the main agent's tools minus the extension).
   The host's inputs and the reports to an ownerless main conversation
   run without tools too; a host that wants the main agent to call
   `subagent` places its turns with a seed that authorizes it, as the
   tests do (the product's admission, decision 53). Both stay open with
   subagents in the product.
61. **Restart.** The reporter holds nothing in memory: it reruns its phase,
   gets its keyed submission back (`subagent:<reporterId>`), waits again
   and the child's interrupted request is retried; a decided report is in
   its checkpoint and its keyed follow-up (`subagent-report:<reporterId>`)
   admits once. The tool is replay-unsafe as in Pi: an interrupted call
   ends with an error result.

### DE31i decisions (2026-12-08)

62. **Park, its own module.** `background_lane.py`: a background
   invocation (a task with `background: true`, run mode) that holds the
   main slot and starts an awaited wait (`conversation_drain.awaiting`:
   a bound submission's `wait`, a handle's `wait_for_idle` or `abort`)
   parks. Under the scheduler's guard it moves from the main slot to an
   owned slot (`_owned_invocations`), and the main drain, which runs it
   through `background_lane.execute`, stops awaiting its execution and
   reserves the next work. The parked run keeps running on the phase host
   (its owned drain runs what it waits for; after the wait its phase goes
   on), never takes the main slot back and retires through the same
   `_execute` (handoff, retirement). `scheduler.py` changes in its
   `_drain` (the call, and staying alive while an owned slot is held), one
   line in the main candidate (`held`) and an import: 2439 lines.
   `session_core.py` is unchanged.
63. **Why parking and not an invocation map.** Pi keeps a map of running
   invocations. The native paths that fence, signal, join and pause are
   keyed on one main run (`_observe`'s fence, the leaf abort admission,
   `apause`'s barrier, definition publication's busy check), while owned
   slots already have their gate (`_holds`), mark fencing (DE31c1's
   `_marks`), close (`_stop`, `_stopped`) and retirement. Parking reuses
   the owned slots, so none of the main-run paths changes meaning. Only
   background runs park: a foreground run that waits keeps the main slot,
   because its conversation's turn waits for that work anyway (Pi's
   `completing` hold, DE31d/e); running foreground work of several
   conversations side by side is DE31k.
64. **Order and the single writer.** A background task is still reserved
   by the main drain in its turn and runs in the main slot until its first
   awaited wait, so the main agent still answers before a new reporter
   starts (decision 57) and a background task that never waits behaves as
   before. After parking, its phase runs beside the main slot's work on
   the same phase loop. Every commit stays a transaction on the Session
   line (each phase commit gated by `_gated`), and reservations stay
   transactional over `occupied`, so two drains never run one task.
65. **Held scopes.** While a parked run waits, the main drain does not
   reserve the live tasks of the scopes it awaits (`held`, the same
   `conversation_targets` the owned drain reserves from); they run on the
   parked run's owned drain. Otherwise the main drain could take a
   subagent's due generation into the main slot and hold the main
   conversation through its request. What is left when the wait ends is
   the main drain's again, as before (DE31c1).
66. **Marks and host aborts.** `park` subscribes the awaited drain's mark
   listener for the parked task before the move: a mark published before
   the move is fenced by `_observe` (the run then does not park), one
   published after it by `_marks`. A host's `aabort_task` or `aabort_leaf`
   of the parked task finds its run through `ordinary_abort.run_slot` and
   joins its retirement, as it joined the main run (without it the leaf
   abort refused `Running abort requires its actual run slot`). Ownership
   cascades never reach a background task, so only an abort of the task
   itself joins a parked run; `abort(background=True)` marks it as before.
67. **The main agent's `stop` reaches the awaited child (decision 57
   superseded).** The main conversation's next turn runs beside a waiting
   reporter. Its `stop` marks the subagent's work in the tool's commit
   (DE31c2): a run on the reporter's owned drain is fenced and signalled
   by `_marks` (a request in flight returns once the transport joins it),
   a run sleeping for a retry backoff is aborted when one of the drains
   reserves its cleanup. The reporter's wait settles `unanswered`
   (`aborted`) and nothing is reported.
68. **Crash, pause and close.** Parking writes nothing: a SIGKILL while a
   reporter waits, or while the main agent answers beside it, leaves the
   durable state as a crash of the old one-slot run would (the reporter
   `running` at `deliver`, the child's or the main agent's generation
   `running`), and recovery reruns both (decision 61). The main drain
   stays draining while a parked run lives, so `apause` and close wait for
   it as for any run; it was added to `_stopped` at its reservation, so a
   healthy close rewrites it to `pending`.
69. **Not changed.** A parked run's wait on its own or an ownerless
   conversation still refuses `not_supported` (decisions 15, 56; DE31j).
   Several reporters may park at once; reporters for one subagent each
   run that conversation's work on their own drain, whichever reserves a
   task first runs it. Defaults are unchanged: nothing parks without a
   background task that waits, and only the opt-in `subagent-tools`
   extension creates one. DE31j lifts the first sentence (decisions
   70–76).

### DE31j decisions (2026-12-08)

70. **The main drain serves the wait, in `background_lane`.** A wait
   (a bound submission's `wait`, a handle's `wait_for_idle` or `abort`)
   on a conversation the owned drain does not reach is routed
   (`conversation_drain.route`): to the main drain when the conversation
   is the task's own or ownerless (`background_lane.served`), to nothing
   otherwise. A main-drain wait parks the run (`background_lane.beside`)
   and registers nothing in `_AWAITED`, so `held` keeps nothing from the
   main drain, which runs that work as it runs any conversation's. No
   module is added; `session_core.py` (2451) is unchanged and
   `scheduler.py` stays at 2439 lines (decision 77).
71. **Only a run that can park.** `background_lane.parkable`: a
   background run the main drain executes in the main slot (DE31i's
   conditions), or one already parked. A foreground run's wait there
   still refuses `not_supported` (it holds the main slot, so nothing would
   run that work; several main invocations are DE31k), checked before any
   write and before parking. A satisfied wait (a settled submission, an
   idle conversation) returns without parking, as before.
72. **Other conversations still refuse.** A conversation another
   conversation's task owns is neither the task's own, nor ownerless,
   nor below its own: its work may be held by another parked run's awaited
   scope or by its owner's completing hold, and Pi's ownership examples
   never wait there. The wait refuses `not_supported` without parking.
73. **Aborts keep the host's authority rule.** A handle abort routed to
   the main drain marks the scope in the task's commit; the main drain
   then runs the marked tasks' abort handlers. Reserved work (a
   generation, a tool task) gets cleanup authority only from an ordinary
   owner's cascade or a task-owned conversation (DE16j, decision 44), so a
   main-drain abort that reaches reserved work without it refuses
   `not_supported` in the same commit, which then writes nothing, as
   `ordinary_abort.mark_conversation` refuses the host's abort of an
   ownerless conversation's live generation. Without the rule a pending
   generation stayed marked with no drain allowed to clean it up and the
   abort's idle wait never returned. Lifting it is the open host-abort
   question of decision 44, not DE31j's.
74. **`abort(background=True)` of the task's own conversation reaches the
   task.** The crossing walk reaches the calling background task itself,
   as in Pi (`abortConversation` marks every task the walk reaches): the
   mark is published, the invocation ends with `InvocationEnded` and the
   task's abort handler runs. The crossing wait for the reached tasks is
   served by the main drain too (`beside` instead of `awaiting`).
75. **Order and the single writer.** As decision 64: the run reaches its
   first main-drain wait in the main slot, so the work it waits for is
   reserved only after it parked. Commits stay gated transactions on the
   Session line and reservations stay transactional over `occupied`.
76. **Crash.** Parking writes nothing (decision 68): a SIGKILL inside the
   request the main drain runs beside the parked run leaves the task
   `running` at its phase, the input placed and its generation `running`;
   recovery reruns the phase, its keyed submit returns the admitted
   submission and the retried generation answers once. `TaskTx.entry` is
   unchanged (a read, not a wait: an ownerless conversation's entry still
   raises).
77. **A pause retains the work a beside wait needs (review round 1).**
   `apause()` disables dispatch and waits until the main drain stops, and
   the main drain keeps running while a parked run lives (decision 68).
   DE31i's parked runs need only their owned drains, which dispatch while
   paused, but a run parked beside the main drain needs the main drain:
   paused, it reserved nothing, the wait never settled and `apause` (which
   the product calls before every admission) never returned. As a pause
   already retains work an admitted owner needs (`_can_dispatch`), the
   main drain now reserves while paused if a live parked run waits beside
   it (`background_lane.retained`), and `held` then leaves it only the
   tasks of those scopes (`_BESIDE`, the scopes `beside` registers). Its
   sleep timer stays armed for them (`_arm_sleep` asks `_can_dispatch`,
   and `apause` disarms it only once the drain stopped). The pause returns
   after the parked run retired. The per-row rules of a reservation pass
   ask the same `_can_dispatch` (review round 2): a retained task at its
   restart limit is faulted (`_cut_off`) and an older-version task is
   migrated (`_fit`) while paused, as when enabled, so neither leaves the
   wait unsettled. `scheduler.py` changes in five lines (the dispatch rule,
   the sleep rule, the `held` call, `_cut_off`, `_fit`) and one moved line
   in `apause`. A host with an `on_wake` callback arms no sleep timer of its
   own; such a host must not pause while a retained run sleeps for a
   backoff (its `resume` would make the pause raise). The product passes
   no `on_wake`.

### DE31j2 decisions (2026-12-08)

78. **Per-row rules ask the reserving drain's rule.** A reservation pass
   asks `_can_dispatch(owner)` for its drain (the main drain `None`, an
   owned drain its invocation), and a pause retains an owned drain's work
   as long as its invocation lives (DE16/DE24b, DE31c1). The rules inside a
   pass asked the main drain's rule instead (`_enabled` before DE31j,
   `_can_dispatch(None)` since decision 77), so while paused an owned drain
   (`awaited_candidate`, `nested_candidate`) skipped a child at its restart
   limit (`_cut_off`), a child of an older version (`_fit`) and a marked
   child's abort cleanup (`ordinary_abort.candidate` through `_candidate`).
   The invocation's wait never returned, the invocation never ended and
   `apause()` waited for it forever, for a foreground invocation in the
   main slot and for a parked one (DE31i) alike. `_candidate` now takes the
   reserving owner and passes it to `_cut_off`, `_fit` and the abort
   candidate, as `_next_candidate` already did for owned rows
   (`abort_candidate(..., owner=owner)`). The main drain passes nothing, so
   its rules are unchanged.
79. **Room in `scheduler.py`.** The generic migration tail of `_fit` (the
   dispatch check, the once-per-definition failure memo, `migrate`) moves
   to `scheduler_registry.generic_migration`, beside `migration_failed`;
   no module is added. `scheduler.py` goes from 2439 to 2437 lines,
   `session_core.py` (2451) is unchanged.
80. **Not changed.** Which work an owned drain reaches (its owned rows,
   nested requests, the awaited scope) and when a pause stops it are
   unchanged; only its per-row decisions now follow the rule its pass
   was admitted under. DE31k's one fence and abort-join model for every
   slot is still open.

### DE31k decisions (2026-12-08)

81. **Foreground runs park too.** `background_lane.parkable` no longer
   asks for `background: true`: any run the main drain executes in the
   main slot parks at its first awaited wait (a bound submission's
   `wait`, a handle's `wait_for_idle` or `abort` that reaches work its
   owned drain or the main drain runs), as DE31i parks a reporter.
   Decision 63's "a foreground run that waits keeps the main slot" is
   superseded: the main drain goes on with other conversations' work
   while a foreground task waits for its subagent, which is Pi's
   `#invocations` behavior for different conversations. Nothing else
   about parking changes (decisions 62, 64, 66, 68): it writes nothing, the
   run retires through the same `_execute`, a crash leaves the durable
   state of the one-slot run.
82. **A parked foreground run keeps its conversation's order.** While a
   parked foreground run lives (until it retires, also after its mark),
   the main drain does not reserve the foreground tasks of its
   conversation's ordinary scope (`background_lane.held`, `_HOLDS`, read
   only for that scheduler's parked runs: conversation IDs of two Sessions
   in one process collide, review round 1), as
   if the run still held the main slot: a second tool call or an ordinary
   task of the same conversation runs after it, as before. Pi runs those
   side by side too; native keeps the one-conversation order, because the
   native tool rounds and the product's turn rules assume it and lifting
   it is a product decision (parallel tool execution), not this slice's.
   Background tasks of that conversation (reporters) are not held, as in
   DE31i.
83. **Foreground waits beside the main drain.** Decision 71's refusal of
   a foreground run's main-drain wait is lifted for ownerless
   conversations: the run parks and the main drain serves the wait
   (DE31j's `beside`, also while paused, decision 77). A foreground run's
   wait on its own conversation still refuses `not_supported`
   (`background_lane.served`): that scope holds the run itself and, by
   decision 82, its conversation's other foreground work, so the wait
   could never be served. Decisions 72 and 73 (foreign owned
   conversations, the authority rule of a main-drain abort) apply
   unchanged.
84. **One fence for every slot, its own module.** `run_slots.py`:
   `_observe` fences a marked run in every slot (main, parked, child runs
   and nested calls on owned drains) on the publishing line and the phase
   host signals it if it still holds that slot (`fence`, `signal`). This
   replaces DE31c1's separate mark listener (`conversation_drain._marks`,
   `_reserved`, `_CHILDREN`), which fenced only awaited children; a nested
   call (DE24b) whose mark is published is now fenced and signalled as a
   child run always was. A change of an owner's cancellation intent wakes
   the watcher of every main invocation (the main slot and the parked
   runs), not only the main slot's (`derive`).
85. **One abort join for every slot.** `run_slots.run_slot` (used by
   `ordinary_abort` and the provider-leaf abort): an abort joins the
   task's own run in any slot, else the run of one of its descendants
   (the main slot first), else the main run. A host's `aabort_task` of a
   child task running on an owned drain now joins that run, as Pi's
   `abort(id)` joins the task's invocation; before, it returned without
   the join (the child was fenced by the listener only).
86. **Busy checks.** `apause`, orphaning and adjudication ask
   `run_slots.busy` (a drain or any slot), definition publication asks
   every main invocation (`lanes`): replacing a definition while a run is
   held is allowed only when every main invocation is a fenced run of
   that definition, the rule the main slot had. Since the main drain stays
   draining while a parked run lives (decision 68), none of these answers
   changes for a state DE31i could reach; they no longer depend on that.
87. **Room.** `scheduler.py` goes from 2437 to 2405 lines (the fence, the
   derive and the signal move out); `session_core.py` (2451) is
   unchanged. Defaults are unchanged: a run parks only when a task waits
   through a handle, which only the opt-in subagent extensions and host
   tasks do.

## DE31k acceptance

`tests/durable/test_main_invocations.py` over Memory and SQLite (reopen
where state is read back):

- **Main slot released**: a foreground task waits for its owned child's
  held request; it parks, and the main drain runs an ordinary task of an
  ownerless conversation and that conversation's generation beside it,
  while a second foreground task of the waiter's own conversation stays
  pending until the waiter ended (order `waiter`, `beside`, `beside done`,
  `waiter done`, `next`); reopen reads both histories.
- **Foreground waits beside**: a foreground task aborts an ownerless
  conversation (a pending ordinary task there gets its abort handler, its
  phase never runs), submits a keyed input there and waits for the answer
  and for idle; its own conversation's idle refuses `not_supported`;
  reopen.
- **Abort join**: the host's `aabort_task` of a child conversation's
  ordinary task running on the waiter's owned drain fences and signals
  that run and returns only after it retired; the child ends `aborted`,
  the waiter's idle wait returns; reopen.
- **Pause**: `apause()` while a parked foreground task waits for its
  child's held request returns after the task completed; a task of
  another conversation created meanwhile stays pending until `resume`.
- **Per scheduler** (review round 1): a parked foreground run of one
  Session holds its conversation in its own scheduler only; a second
  Session's task in the conversation with the same ID completes while the
  first run waits.
- **SIGKILL** (SQLite, the hook blocks after the kill and asserts the
  waiter is parked) inside the other conversation's request while the
  child's request is held: two reopens agree (the waiter `running` at its
  phase, both inputs placed, both generations `running`); after the
  restart each conversation is answered once and the waiter's keyed
  submit returns the same submission.

Without the change 7 of the first 9 cases fail (the other conversation's work
never runs while the child's request is held, the foreground waits refuse
`not_supported`, the subprocess never reaches the other request); the
abort-join case passed before as well, since the child's run was fenced
by DE31c1's listener and ended quickly, and pins the join. Tests that
pinned decision 71's foreground refusal on an ownerless conversation
(`test_background_waits.py`, `test_conversation_drain.py`) now pin the
served wait and the remaining refusal (own conversation). Without the
round-1 repair the two per-scheduler cases time out.

### DE31k review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `c9847a5d`, `scheduler.py`, `ordinary_abort.py` and Pi's
`scheduler.ts` attached): round 1 ISSUES, one Warning (`held` read the
conversation holds of every scheduler in the process, so a parked run of
one Session held the same-numbered conversation of another and iterated a
dictionary another scheduler's guard changes), fixed with the per-scheduler
case, and one Suggestion (a test docstring misstated the old abort path),
fixed. Round 2 over the repair (baseline `ac262db2`): CLEAN with no
findings; the loop converged in round 2.

## DE31j acceptance

`tests/durable/test_background_waits.py` over Memory and SQLite (reopen
where state is read back):

- **Own conversation**: a background task submits a keyed input to its own
  conversation and waits for its answer, then for idle; while the request
  is held the task is parked and the generation holds the main slot; the
  wait settles `done`; reopen reads the same history. A submitted input
  without a wait: `wait_for_idle` returns after the answer.
- **Ownerless conversation**: an input and a queued follow-up settle
  `done` on the main drain beside the parked task, `wait_for_idle`
  returns; reopen.
- **Aborts**: the abort of its own and of an ownerless conversation marks
  a pending ordinary task, whose abort handler runs (its phase never
  does), and returns; reopen. The abort of an ownerless conversation's
  generation refuses `not_supported`, marks nothing, and the following
  wait is answered. `abort(background=True)` of its own conversation ends
  the task `aborted` through `InvocationEnded`.
- **Refusals kept**: a foreground task's waits and abort on an ownerless
  conversation; a background task's wait on a conversation another
  conversation's task owns, without parking.
- **SIGKILL** (SQLite, the hook blocks after the kill, asserting the task
  is parked) inside the request the main drain runs beside the parked
  task: two reopens read the same state; the restarted task's keyed
  submit is answered once.
- **Pause** (review round 1): `apause()` while the parked task waits for
  its own conversation's held request, and while that run sleeps for a
  retry backoff: the pause returns after the task completed, the wait
  settled `done`; after `resume` the conversation is idle. A pause that
  arrives before the task parks, with a task of its own conversation at
  its restart limit: the paused drain faults it (`restart_limit`), the
  wait returns and the pause too (review round 2).

Without the change 15 of the first 19 cases fail (the waits and aborts
refuse `not_supported`; the subprocess never reaches the request); the four
refusal cases pin behavior that holds before and after. Without decision
77 the two backoff pause cases hang (the held request was reserved before
the pause and passes either way); without the round-2 rule the cut-off
case hangs.

DE31j2: `tests/durable/test_owned_drain_pause.py` over Memory and SQLite,
for a foreground invocation (main slot) and a background one (parked): the
invocation owns a conversation whose ordinary task is at its restart limit,
of an older version with a `migrate`, or aborted by the invocation
(`handle.abort()`); `apause()` arrives before the wait. The owned drain
faults the child (`restart_limit`; its phase never runs), migrates and runs
it, or runs its abort handler; the wait returns, the invocation completes
and the pause returns; a reopen reads the child's settled record (faulted,
version 2 and done, aborted). Without the change all 12 cases hang until
their 10 s pause timeout; without the abort-candidate owner the four abort
cases still hang.

### DE31j review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `94010bb5`, `ordinary_abort.py`, `scheduler.py` and Pi's
`scheduler.ts` attached): round 1 ISSUES, one Critical (a pause while a
run waits beside the main drain never returned, since the paused main
drain reserved nothing), fixed by decision 77 with the pause cases.
Round 2 over the repair (baseline `df6cf38f`): ISSUES, one Warning (the
restart cut-off and the generic migration still read `_enabled`, so a
retained task at its limit or of an older version stalled the pause),
fixed with the cut-off case, and one Suggestion (an `on_wake` host arms
no timer for a retained sleeper), recorded in decision 77. Round 3 over
that repair (baseline `c572edb9`): ISSUES, one Warning, and the loop
stopped at its round limit. Open residual: `_cut_off` and `_fit` ask the
main drain's rule (`_can_dispatch(None)`) also when an owned drain
reserves (`awaited_candidate`, `nested_candidate`), so while paused an
owned drain still skips a child at its restart limit or of an older
version, and a pause can wait for that run indefinitely. Before DE31j
both read `_enabled`, which is just as false for owned drains, so the
stall predates this slice (DE31c, DE31i); the fix is to pass the reserving
owner to both and ask `_can_dispatch(owner)`, as
`ordinary_abort.candidate` does, with a pause case for a cut-off child of
an awaited owned conversation. Left for the coordinator (DE31k touches
the same per-slot rules); fixed by DE31j2 (decisions 78–80), which also
gives the abort cleanup of a marked awaited child the owner's rule.

DE31j2 review: the Opus review harness (`claude-review-loop`, Opus 5.5,
effort high, baseline `83695571`, `scheduler.py`, `ordinary_abort.py` and
`conversation_drain.py` attached): round 1 CLEAN with no findings; the
loop converged in round 1.

## DE31i acceptance

`tests/durable/test_background_lane.py` over Memory and SQLite, with the
DE31f harness (example 22's faux script, the opt-in extension):

- **The main agent answers beside a waiting reporter**: the subagent's
  request is held, the reporter is parked, a new user turn of the main
  conversation is answered while the child's run is still in flight;
  released, the answer is reported once and the main agent reacts; a
  reopen reads the same transcripts.
- **`stop` reaches a sleeping awaited child**: the subagent sleeps for a
  retry backoff while its reporter waits; the main agent's `Stop reader.`
  turn runs, the child's run ends `aborted`, its input `unanswered`
  (`aborted`), the reporter completes without a report; a later `send`
  answers (replaces DE31f's `test_a_waiting_reporter_holds_the_main_conversation`).
- **`stop` reaches a child request in flight**: the run on the parked
  reporter's owned drain is marked and signalled, ends `aborted`, nothing
  is reported.
- **`abort(background=True)`** reaches a parked reporter and the child's
  run.
- **Host aborts of the parked reporter** (`aabort_task`, `aabort_leaf`)
  join its run and it ends `aborted`; the subagent's answer is not
  reported.
- **SIGKILL** (SQLite, the hook blocks after the kill) inside the
  subagent's request after the main agent answered beside the waiting
  reporter, and inside the main agent's request while the subagent's is
  held: two reopens read the same state; after the restart the child
  answers once, the main agent answers the turn once and gets one report.

Without the change every case fails (the main conversation's turn does
not run while the reporter waits; the leaf abort refuses the parked run's
slot without `run_slot`). The DE31f cases in
`tests/durable/test_subagent_background.py` pass unchanged.

### DE31i review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `c23d2885`, `scheduler.py` and Pi's example 22 attached): round 1
CLEAN with no findings; the loop converged in round 1.

## DE31f acceptance

`tests/durable/test_subagent_background.py` over Memory and SQLite, a
plain Session with the DE30b creation hook, an agent source with the
extension and example 22's faux script:

- **Opt-in**: the built-in registrations do not offer the tool; the
  extension carries the unsafe tool and the two tasks.
- **Spawn**: main, main, child, main requests; the main conversation reads
  the call, `Started reader.` with `details {name, conversationId}`, the
  main answer, the report as a user input and `Noted.`; anchor and
  reporter are background, conversation-owned and completed, the anchor
  owns the child, `app.subagents` records the reported answer and the
  reporter; one keyed child input and one keyed report; the child's agent
  is the main agent's copy without the extension, with its instructions,
  offered no tools; everything reads the same after reopen.
- **Send, status, later use**: a second message's request carries the
  first exchange; `status`, unknown names, missing name or message and a
  second spawn answer without new work; after reopen the anchor still
  owns the child and a new `send` answers.
- **Malformed arguments** fail the call with nothing created.
- **Stop**: while the subagent sleeps for a retry backoff with a message
  queued (host inputs, no reporter waiting), the main agent's `stop`
  aborts its run and withdraws the queued message (`unanswered`,
  `aborted`); a later `send` answers. While a reporter waits for a
  sleeping subagent, the main agent's `Stop reader.` turn does not run;
  the host's abort of the subagent frees it, nothing is reported and the
  turn's `stop` then finds the subagent idle (review round 1). DE31i
  replaced this case: the turn runs beside the waiting reporter and its
  `stop` reaches the subagent's work.
- **Aborts**: the main conversation's ordinary abort while the subagent
  answers marks nothing and the answer is reported;
  `abort(background=True)` aborts reporter and child run with nothing
  reported, and the child answers a later message; the host's abort of
  the child mid-answer completes the reporter without a report.
- **Task commit surface**: background and plain conversation-owned tasks,
  a child owned by a task the commit created, an older owner refused, a
  non-bool flag refused.
- **SIGKILL** (SQLite, the hook blocks after the kill) inside the
  subagent's request and inside the main agent's answer to the report:
  two reopens read the same state; after the restart the child answers
  once, the main conversation gets one report and answers it.

Without the change the file does not import; with the module but without
decision 56 (waits on the owned subtree only), 14 of the first 23 cases
fail.

### DE31f review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `9c3bad9a`, Pi's example 22 attached): round 1 ISSUES, one
Warning (decision 57 claimed the main agent's `stop` reaches a
retry-sleeping subagent; work a reporter waits for holds the main
conversation, so it cannot), fixed in the decision, the docs and a test
of the reporter-driven case. Round 2 over the repair delta: CLEAN; the
loop converged in round 2.

## DE31h acceptance

`tests/durable/test_conversation_host.py` over Memory and SQLite (reopen
where state is read back):

- **Attach**: without a scheduler, and with an unopened one, every
  scheduling method raises and nothing is written; a non-scheduler,
  another Session's scheduler and a second attach refuse.
- **Submit**: an input to an ownerless conversation with a model runs and
  `await_settled` returns `done` with the answer; the same request ID
  returns the known submission; a display-only write appends at once;
  after reopen the history is the same. While busy a follow-up queues and
  `whenBusy: reject` refuses `busy`; `aabort` withdraws the queued one,
  a placed one is `already_placed`, later `settled`. `asubmit_in` in a
  host `acommit()` stores nothing when the callback raises, refuses a
  second admission and a sync transaction.
- **Compact**: a manual compaction with instructions completes and places
  its summary (`acompact` too); without `pi.compaction`, and with
  non-text instructions, nothing is written.
- **Abort**: the host's abort of a child conversation while its owner
  waits on it ends the child generation `aborted`, the owner's wait
  returns `unanswered` (`aborted`) and the owner completes; an ownerless
  conversation's running generation refuses and stays unmarked, the
  queued input stays and the run answers. A host input to a child whose
  owner sleeps runs on the main drain and settles.
- **Selection**: `agent()` per conversation (model, cwd, instructions,
  offered tools) and again after `configure`; without an agent source it
  raises. `env()` returns each conversation's sandbox from a document its
  `init` set (example 28), `None` without one; the target carries the
  agent `cwd` and the Session; an async builder works through `aenv()`
  only. `scan` by owner task and owner conversation, in pages and in
  descending order, also after reopen; unknown keys raise.
- **Watch**: `watch()` delivers a later entry; `awatch()` starts with it.
- **SIGKILL** (SQLite, the hook blocks after the kill): cuts before and
  after `COMMIT` of a keyed host input leave nothing or the whole
  admission over two reopens, and a repeated `asubmit` admits once; cuts
  before and after `COMMIT` of the host's abort mark of a child whose
  request runs: unmarked, the restarted owner's retried child answers;
  marked, the child run is aborted without a request and the input
  settles `unanswered` (`aborted`); one submission either way.

Without the change the file does not import (`EnvTarget`,
`HostSubmission`); with the host module but without decision 44 the
child-abort case and both abort cuts fail (4 cases).

### DE31h review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `c029530a`, Pi's `ConversationImpl`, `Conversation` interface
and example 28 attached): round 1 ISSUES, one Warning (the new module
was missing from the pinned manifest closures, which list every
`src/**/*.py`; added and rehashed) and two Suggestions (the docs claimed
`agent` resumes the scheduler; a test leaked a Session), all fixed. Round 2
over the repair delta: CLEAN; the loop converged in round 2.

## DE31g acceptance

`tests/durable/test_idle_scopes.py` over Memory and SQLite (reopen where
Pi reopens), every case of Pi `harness-idle-scopes`: waiters through
owner chains, owned conversations and ended tasks, ignoring background
work; after reopen every chain counts before any task runs; a waiter on
an unrelated conversation; kept ranges settled without a full check,
expired when a task change makes them busy, at an idle wait, in idle
order after the clock goes back, at zero retention, at an entry commit,
with a changed retention, and dropped when going idle at zero retention;
random nested work (120 steps on Memory, 60 on SQLite; Pi 200) with no
mismatch against a full recompute after any step; the seven `wake()`
cases and the running invocation. `tests/durable/test_scheduler_retention.py`
(Memory and SQLite, reopen): ended subagent chains forgotten (40 cycles
back to the baseline), a live owner holding for work later created below
a forgotten chain, work created there below an abort-marked owner aborted
before it runs, new work after reopen keeping the Session scope busy, a
chain kept across a commit that ends its last task and creates new work,
a rejected commit changing no size, everything below the root gone after
reopen once the work ends, a 3,000-deep chain counted and forgotten, no
more kept after all work than a fresh reopen, a wait on a forgotten ended
owner, and the DE28e graph over a subagent route. Nothing in the index is
durable, so no SIGKILL cut is added; reopen rebuilds it.

Without `idle_scopes.py` both files fail at import; with the module but
DE27f's kept contexts as before, 16 cases fail (expiry at a task change,
an idle wait and an entry commit, idle order, a kept expiry on a new
read, a changed retention, the scoped settle, the random recompute). The
ownership, hold and graph cases pin behavior native already had.

### DE31g review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `db440540`, Pi's two test files attached): round 1
SUGGESTIONS_ONLY, one Suggestion (decision 28 named a stale
`scheduler.py` line count), fixed; the loop converged in round 1.

### DE31d decisions (2026-12-08)

34. **Own modules.** `tool_conversations.py` holds the tool API
   (`DurableToolApi`, Pi `ToolExecutionApi`) on a new
   `DurableToolContext.api` field; the scheduler-side rules live in
   `conversation_drain.py` (`tool_capture`, `tool_owners`,
   `hold_terminal`, `holds_outcome`). `scheduler.py` changes only in its
   imports, the hold line of `_commit_run`, the capture conditions and the
   finalize predicate, and `TaskTx.entry` moves to `TaskConversationTx`
   (2430 lines).
35. **A blocking API.** A native tool runs on a worker thread, so
   `api.commit(change)`, `api.details(value)`, `api.conversation(id)` and
   the handle and submission methods block while their work runs on the
   phase loop through the task's runtime (gated like the task's own
   commits). `commit`'s change gets a `TaskTx` and may be a coroutine
   function; it returns the change's value. `submit_in(tx, draft)` is only
   usable inside a change and returns its awaitable. A set call signal
   stops a blocked call with `ToolApiCancelled` (the operation itself
   finishes or is refused by the gate). After the tool returned or threw,
   every call raises `RuntimeError`; calls still under way end before the
   reporter's last flush, as nested calls do (DE24c). If that wait is
   cancelled, the reporter is still joined and the calls left running are
   not cancelled half-way: they end through the invocation's gate (review
   rounds 1 and 2).
   `api.details` is
   `report_details`: it returns once `pi.tool.progress` stored the value.
36. **What a tool task owns.** `tool_graph._foreign_work` counts only live
   owned tasks other than the call's nested calls: the conversations a
   model call creates are its own. A nested call owns none yet: its caller
   ends it directly when it settles or ends after a restart
   (`end_nested`), which would leave a child's work under a terminal owner,
   so its commit that creates one is refused (review round 1). A
   generation still refuses owning a conversation (`_parent_leaf_round`).
37. **Holding the result.** As Pi's `#commitState`, a tool task's terminal
   state holds as `completing` while foreground work below it is live. A
   commit of a tool task that owns a conversation reads the ownership
   graph before its writes (`tool_capture`, one indexed conversation scan
   otherwise); `hold_terminal` serves ordinary and tool tasks. A
   `completing` tool task becomes terminal with its held outcome once that
   work ended (`holds_outcome` in `_finalize_owned`), and only then does
   its generation's round reconcile. The drains read the graph while a
   tool task holds, or is marked and owns a conversation (`tool_owners`),
   and the awaited drain reads it itself when no ordinary task asked.
38. **Cancellation intent (P21).** `_cancellation_intent` gives a tool
   task `cascade` instead of `hold` (`hold` fenced without marking, so a
   held child would never end): a `failed` held outcome (it threw, or was
   interrupted and is not replay-safe) or a mark cascades to the work of
   the conversations the call owns, which gets cleanup authority from the
   cascade and whose queued inputs are withdrawn; the nested-call cascade
   (`_mark_nested`) is unchanged. A generation keeps `hold`. A conversation
   abort that marks a tool already marks its children (they are in scope).
39. **Reading a child's answer.** Pi's `tx.entry` reads any entry; native's
   `TaskTx.entry` stays scoped and now also reads entries of conversations
   in the task's owned subtree (`conversation_drain.owns`).
40. **Restart.** The call holds nothing in memory. A replay-safe rerun
   finds its child by owner and gets its keyed submission back; the child's
   interrupted request is retried by its generation. An unsafe call ends
   interrupted (`failed`), so its child's work is aborted before the
   parent's run continues.

### DE31e decisions (2026-12-08)

47. **Own module, opt-in.** `subagent_tool.py` ports example 21:
   `subagent_extension()` is the `subagent` extension with one registry
   tool that runs its own replay-safe registration
   (`pipy.durable.subagent`, revision 1; DE24e1), so a host's tool task
   needs no registration of the name. Nothing installs it: the built-in
   registrations, the product's host agent and every default stay as they
   were. `scheduler.py` and `session_core.py` are unchanged.
48. **What a child is offered.** Decision 11 seeded every non-product
   conversation without tools. A conversation a model tool call owns now
   seeds its generations with the calling generation's seed tools
   (available, hidden and undeclared names) and its `cwd` when the child's
   agent names none (`conversation_inputs._caller_authority`). The child's
   agent, a copy of the parent's (DE30b), then chooses among them at
   prepare, so a child never exceeds the request that called it. Ownerless
   and ordinary-owned conversations keep decision 11. A successor's seed
   is made after its commit's first table write, so the owner, kind and
   seed records (none of which ever change) are read from the latest
   committed state, as `doc_stored` reads documents, and a conversation
   the commit created from its staged records. A child whose agent keeps
   the extension (or a catalog-less generation, which reads no agent, as
   the DE31d fixture) is offered the caller's tools including the one
   that spawned it, as Pi's copy without `configure`.
49. **Removing the extension.** `TaskTx.configure(conversation_id, change)`
   is Pi's `configure(tx, id, change)` in a task commit, for the task's own
   conversation or one in its owned subtree; a child the same commit
   created is recognized from the staged records, since the ownership walk
   is a table read after the creation's write. The tool stores
   `extensions: {remove: ["subagent"]}` on the child in the commit that
   creates it; a rerun that finds the child does not configure it again.
50. **Arguments and failures.** The tool takes exactly `{task: string}`
   (schema `required`, no other properties); anything else fails the call
   before its first commit, so no child exists. A child input that does
   not settle `done` throws `Subagent failed: <status>`; native reports a
   tool exception as `invocation_exception` without its text (unchanged),
   and the `failed` ending aborts the child's remaining work (P21,
   decision 38).
51. **Usage (P19).** A generation records its spend into its own
   conversation's `pi.usage`, so the child's requests land on the child
   and the parent's ledger holds only the parent's. The tool adds nothing
   to either.
52. **Restart.** As decision 40. A child tool killed mid-call follows its
   own replay policy (safe reruns, unsafe ends interrupted with an error
   result for the child) and the child's run continues; the replay-safe
   subagent call gets its child and submission back.
53. **Not in the product yet.** The product's host agent does not install
   the extension, and a child under the product's recovery catalog still
   faults at prepare (decision 19). Offering subagents in the product
   needs a catalog for children (or none) and the RPC/TUI views of
   `details.conversationId` (DE43f, DE42); background subagents are
   DE31f.

## DE31e acceptance

`tests/durable/test_subagent_tool.py` over Memory and SQLite, a plain
Session with the DE30b creation hook, an agent source with the
`subagent` extension and a `coding` extension offering a fixture `probe`
tool, and example 21's faux script:

- **Opt-in**: the built-in registrations do not offer `subagent`; the
  extension is a value with one replay-safe tool taking `task`.
- **Example 21**: parent, child, parent requests; the parent is offered
  `subagent` and `probe`, the child only `probe`; the call's task owns the
  child, whose agent is the parent's copy with
  `extensions: {remove: ["subagent"]}` and whose generation's seed
  authorizes the parent's tools; the keyed input (`subagent:<taskId>`)
  settles `done`; the result is the child's answer with
  `details.conversationId`; the parent reports; each `pi.usage` holds its
  own conversation's requests only (P19); everything reads the same after
  reopen.
- **Child tools**: the child's `probe` round runs on the call's owned
  drain; its two requests are on the child's ledger.
- **Failures**: a child whose request fails settles `unanswered`, the call
  fails and the parent's run continues; malformed arguments (`{}`, a
  non-text task, an extra property) create no child; a host without the
  extension offers no `subagent` and a call to it is unavailable.
- **SIGKILL** (SQLite, the hook blocks after the kill) inside the child's
  provider request, and inside the child's `probe` call (replay-safe and
  unsafe): two reopens read the running call, one child, one input and
  one submission; the rerun finds the same child and submission, the
  child's request is retried or its tool reruns (safe) or ends with an
  error result (unsafe), the child answers once, and the parent reports
  the answer; the child's spend stays on the child.

Without `subagent_tool.py` the file does not import; with the module but
without the child authority (decision 48), 7 of the 18 cases fail (the
child is offered no tools, so it never calls `probe`).

### DE31e review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `9895d4c7`): round 1 CLEAN, no findings; the loop converged in
round 1.

## DE31d acceptance

`tests/durable/test_tool_conversations.py` over Memory and SQLite, with a
fixture `subagent` model tool on a plain Session with the DE30b creation
hook:

- **Example 21** (foreground subagent): the call creates its child in
  `api.commit`, `api.details` stores `{"conversationId": child}` while it
  runs, `api.conversation` returns `None` for an unknown ID, the keyed
  input (`subagent:<taskId>`) settles `done` and the result carries the
  child's answer and details; the parent's run continues
  (parent, child, parent requests); after the call every API call raises;
  the child stays owned and unchanged after reopen.
- **Hold**: a call that returns while its child's request runs is
  `completing` during that request; the parent's second request follows
  the child's answer and the call ends `completed`.
- **Throw** (P21): the call fails, its child's generation ends `aborted`
  without a request, the input settles `unanswered` (`aborted`), and the
  parent's run answers after the error result.
- **SIGKILL** (SQLite, the hook blocks after the kill) inside the child's
  provider request: two reopens read the running call, one child input
  and one submission. Replay-safe: the rerun gets the same submission, the
  child answers once and the result is the answer. Unsafe: the call ends
  interrupted (`failed`), the child is aborted without a request, and the
  parent's run continues with the error result.

- **Nested calls**: a nested call's commit that creates a conversation is
  refused; the nested result is an error, nothing is created and the
  parent's run continues (review round 1).

Without the change all 8 first-round cases fail (`context.api` is
missing); the two nested cases fail without the round-1 restriction.

## DE31c2 acceptance

`tests/durable/test_conversation_children.py` over Memory and SQLite
(reopen where state is read back):

- **Owned creation**: a task-created child copies the owner's agent, is
  found by `scan_conversations` (and by `ownerTaskId` after reopen) and
  answers while the task waits; a conversation created in the commit that
  ends the task faults the task (`Conversation owner task N is terminal`)
  and nothing is created.
- **Running child** ("lets a running tool abort its owned child and
  continue"): while the child's request runs on the drain, `abort()`
  settles the wait `unanswered` (`aborted`), the generation ends
  `aborted`, `runFailure` names the abort; a later input answers and the
  task completes.
- **Parent abort** ("aborts a subagent run with its parent's
  conversation…", with the child the task's commit created): the host's
  conversation abort rejects the wait; the child generation ends
  `aborted`, its input `unanswered`, no queued input remains.
- **Pending child**: a never-started generation and its queued follow-up
  are aborted and withdrawn; no request is sent.
- **Background**: `abort()` keeps a background task of the child;
  `abort(background=True)` runs its cleanup and returns after it ended.
- **Outside the owned subtree**: the task's own and a busy ownerless
  conversation refuse `not_supported` with nothing marked; an idle one
  returns; after the task ended `abort` and `submission.abort` raise
  `InvocationEnded`.
- **Withdraw**: `aborted`, `already_placed`, `settled`; equal to
  `inbox.withdraw` (also `incompatible` and `not_found`).
- **SIGKILL** (SQLite, the hook blocks after the kill): a background
  supervisor ("lets a background supervisor resubmit after a restart…")
  killed inside the child's request finds its child by owner after two
  reopens, resubmits once and completes; the root's idle wait does not
  wait for it. Cuts before and after `COMMIT` of the abort mark: the
  retried child answers, or the marked child is aborted after the restart
  and the input settles `unanswered`; one submission either way.

Without the wiring 18 of the 21 cases fail (the parent-abort case was
added after that run and needs `create_conversation`) and the
running-child case hangs; the withdraw pin compares the new module with the inbox and
passes. Without the module the file does not import.

## DE31c1 acceptance

`tests/durable/test_conversation_drain.py` over Memory and SQLite, with
children a host commit creates for the task (DE31c2 adds
`TaskTx.create_conversation`):

- **Durable after the invocation**: the task's keyed input to its child
  is answered while it waits; `wait()` returns `done` with the answer;
  after the task ended `wait`, `wait_for_idle` and `submit` raise
  `InvocationEnded`; one input, one answer, no live child task, no
  product header, also after reopen.
- **Successor run**: a follow-up queued behind the first run is placed by
  its final boundary and answered by a successor seeded from the agent
  while `wait_for_idle` runs.
- **Retry backoff**: a 503 sleeps the child for its backoff; the drain
  wakes when due and the retry answers.
- **Continue** (`harness-continue`, running half): the first run fails
  `unanswered`; a continue reruns the child and settles `done`; a second
  continue while that run is live refuses `busy`; `runFailure` cleared.
- **Outside the owned subtree**: waits on a pending submission and a busy
  ownerless conversation, and `wait_for_idle` on the task's own
  conversation refuse `not_supported`; a settled write and an idle
  conversation return; nothing is dispatched.
- **Parent abort** ("aborts a subagent run with its parent's
  conversation…"): a conversation abort while the child's request runs
  rejects the wait, ends the task `aborted` through its cleanup and the
  child generation `aborted`; the child input is `unanswered`
  (`aborted`), `runFailure` names the abort, no queued input remains.
- **Child tool round and run-end task** (agent-bound generation): a
  child's tool call (unavailable, as its seed offers none) and the next
  round run on the drain; an `afterRun` task holds the child's run, the
  input settles `done`, `wait_for_idle` runs the task and the run ends.
- **Faulting child**: a child generation that faults ends its run; the
  wait returns `unanswered` (`faulted`).
- **SIGKILL** (SQLite, the hook blocks after the kill) inside the child's
  provider request: two reopens read the admitted input and its
  generation; the rerun phase resubmits with the same request ID and
  waits; one input, one submission, one answer.

Without the change all 13 first-round cases fail (`wait` and
`wait_for_idle` are missing); the tool-round and run-end cases fail
without the review-round fixes (the drain hangs).

## DE31b acceptance

`tests/durable/test_conversation_inputs.py` over Memory and SQLite (with
reopen where state is read back):

- **Idle runs** ("admits atomically from a tool's commit…", "admits inside
  a task's terminal commit"): an idle input in either form places its
  `pi.user` entry with the task's `byTaskId`, a `placed` submission, an
  active run document and one pending generation whose seed names the
  agent's model and advertises no tools; a repeated request ID returns it
  (also with `whenIdle: reject`); a raise after the admission stores
  nothing.
- **Busy** : steer (with its entry) and follow-up queue in `pi.inbox`;
  `whenBusy: reject`, a continue and a keyed continue refuse `busy`; a
  known key returns before the busy refusal.
- **Idle refusals** ("rejects through a tool's conversation handle"):
  `whenIdle: reject` is `idle`; malformed drafts are `invalid_request`,
  content parts and an agent without a model `not_supported`; nothing is
  stored.
- **Kept items** (`harness-continue`, admission half): an idle continue
  places the kept follow-up and itself in one run opened at the failed
  run's first entry and clears `runFailure`, but at its own placed entry
  when a later run ended after the failure; an idle input behind kept
  items queues and the boundary places the kept one first.
- **Fix run** (`harness-after-run` "starts a fix run with a follow-up a
  task admits"): over a product session, a run-end task's handle queues a
  keyed follow-up in its terminal commit; the final boundary after the
  task places it and the same `resume()` answers it.
- **Lifetime**: after the abort mark and after the end, input and continue
  drafts raise `InvocationEnded` in both forms; the held-mark replay with
  an input draft leaves no entry, submission, run or generation (P10).
- **Failing Storage**: the Storage refuses the handle's commit; the submit
  raises, the handle rejects afterwards, a reopen shows nothing.
- **Product delegation**: the conversation the binding names admits
  through the registered product's `_admission(in_commit=True)`; without
  one, and with an input entry, `not_supported`; the registry keeps no
  dropped product alive.
- **SIGKILL** (SQLite, the hook blocks after the kill): cuts before and
  after `COMMIT` of a keyed input submit leave nothing or the whole
  admission over two reopens; the rerun phase submits again and the child
  holds one entry, one submission and one generation.

Without the change 28 of the 30 cases fail; the two lifetime cases already
passed because the invocation check precedes the draft.

The running half of the `harness-continue` handle case (the child answers
and a later continue settles `done`) landed with DE31c1.

## DE31a acceptance

`tests/durable/test_conversation_handles.py` over Memory and SQLite (a
Session and a `TaskScheduler` with an ordinary task; a reopen gets a
fresh Session over the same state), ported from Pi `harness-ownership`
and `harness-submit-in-commit` with write drafts:

- **Durable after the invocation** ("gives a tool an invocation-bound
  handle whose submissions stay durable after the call ends"): an unknown
  ID reads `None`; an idle write appends at once, settles `done` with its
  entry, and the entry carries the task's `byTaskId`; after the task ends,
  `submit`, `submit_in`, `conversation` and the submission's `status`
  raise `InvocationEnded`; the record stays `done` and the child holds one
  entry, also after reopen.
- **In the caller's commit** ("admits atomically from a tool's commit
  through its conversation handle", "admits inside a task's terminal
  commit"): `submit_in` in the task's terminal commit stores the write and
  the terminal state together; a raise after the admission stores neither;
  a second admission in one commit and an admission after a table write
  refuse; another task's `TaskTx` and a sync transaction raise
  `ForeignTransaction`; a host `acommit()` transaction of the same Session
  admits.
- **Request IDs**: a repeated `requestId` returns the known submission, in
  either form, without a second entry.
- **Refusals before the line**: a non-dict draft, an unknown `type`, an
  unknown field, a malformed `requestId` (`invalid_request`), an `input`
  or `continue` draft and an unsupported write entry (`not_supported`)
  store nothing.
- **Rejected once aborted** ("rejects through a handle once its invocation
  is aborted, and once it ended"): after the abort mark is published, both
  forms raise `InvocationEnded` and the destination holds nothing new.
- **Held mark** ("runs a handle operation queued behind the abort mark…",
  native D1 schedule): a handle submit queued behind the held mark's
  storage call raises `InvocationEnded` at grant; zero destination
  entries, zero submission records, the earlier write kept.
- **Pinned equal to the inbox**: the async write admission and
  `inbox.admit` give equal records on the same states.
- **SIGKILL** (SQLite, child process, the hook blocks after the kill): a
  cut before and after `COMMIT` of a keyed handle submit in its own
  commit. Two reopens read the same state; before, no entry and no
  submission; after, one of each. Resume reruns the phase, which submits
  again with the same request ID: one entry and one submission in the
  end, and the task completes.

Without the change every case fails (`TaskRuntime.conversation` is
missing).
