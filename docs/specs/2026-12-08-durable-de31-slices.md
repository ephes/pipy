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
| DE31b | Inputs and continues through the handle: one input admission for any conversation (the product conversation through DE18d's `_admission`, any other through a conversation admission seeded from its `pi.agent`), `whenBusy` steer/followUp queueing, `whenIdle: reject`, continue; the entries carry the task's `byTaskId`; the four `harness-submit-in-commit` handle cases, the `harness-continue` and `harness-after-run` handle cases, a handle submit on a failing Storage; the held-mark replay with an input draft. | DE31a | Open |
| DE31c | Awaited child work: while an invocation awaits work in a conversation it owns (handle `wait_for_idle`, a bound submission's `wait`), the scheduler dispatches that conversation's work on the invocation's owned drain (as DE24b does for nested calls); handle `abort(background=)` and a bound submission's `abort` (withdraw) from a phase; `TaskTx.create_conversation` owned by the task and `scan_conversations(owner_task_id)`; ordinary-task ports of `harness-ownership` "invocation-bound handle…", "aborts a subagent run with its parent's conversation…", "lets a running tool abort its owned child…", "lets a background supervisor resubmit after a restart…". | DE31b | Open |
| DE31d | Tool-owned child conversations: a `pi.tool` task may own conversations its call creates (lift `_foreign_work` for them), the tool API's `conversation(id)`, `commit` and running `details`; the tool's terminal result holds (`completing`) until its owned children's foreground work ends; cleanup of the children of a tool call that throws or is interrupted while the run continues (P21); a replay-safe rerun with the same child and submission. | DE31c | Open |
| DE31e | Native foreground `subagent` tool (opt-in extension; defaults unchanged), Pi example 21: a task-owned child with the parent's agent minus the subagent extension, `requestId` `subagent:<taskId>`, the child's answer as the result, `details.conversationId`; child usage on the child's `pi.usage` only (P19); SIGKILL and reopen while the child's provider or a child tool runs. | DE31d | Open |
| DE31f | Background subagents, Pi example 22: anchor and reporter background tasks, spawn/send/stop/status, reports as follow-up inputs, survival of the parent's ordinary abort, `abort(background=True)` reaching them, completed children queryable and usable later; restart mid-answer. | DE31e | Open |
| DE31g | Scoped idle checks and the forgotten task-chain index (P29): Pi `harness-idle-scopes` and the forgotten-chain cases of `harness-scheduler-retention`; DE27f kept contexts switch to scoped checks; the DE28e graph shows subagent routes. | DE31c | Open |
| DE31h | Host conversation handle methods on DE30b's `Conversation`: `agent`, `submit`, `compact` (DE29b's `compact`), `abort`, `wait_for_idle`, `watch` (DE28d); conversation selection APIs (scan by owner, per-conversation agent and environment selection for DE32b, example 28). | DE31b, DE29b | Open |

Order: a → b → c → d → e → f. DE31g needs only DE31c and can run beside
d–f; DE31h needs only DE31b. Each slice is sized for about three hours;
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
   that type's fields only (`write`: `entry`, `requestId`); anything else
   is `DurableProductError("invalid_request")` before the line, as the
   inbox refuses. `input` and `continue` drafts are `not_supported` until
   DE31b.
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
