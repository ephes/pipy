# Conversation handles (DE31a–h)

A running task can reach another conversation through an
invocation-bound handle, as Pi 1.5's `runtime.conversation(id)`. This is
the first part of subagent support (DE31); the work orders are in the
[DE31 slice spec](specs/2026-12-08-durable-de31-slices.md). No product,
RPC or TUI default changes.

## Using a handle

```python
async def phase(task, runtime, context):
    handle = await runtime.conversation(child_id)  # None when absent
    submission = await handle.submit(
        {"type": "write", "entry": {"kind": "app.note", "data": {"n": 1}},
         "requestId": "note:1"}
    )
    status = await submission.status()  # the committed record

    async def change(tx, current):
        sid = await handle.submit_in(tx, {"type": "write", "entry": {...}})
        return {"status": "terminal",
                "outcome": {"status": "completed", "result": sid}}

    await runtime.commit(change)
```

- `submit(draft)` admits in its own commit; `submit_in(tx, draft)` admits
  inside the caller's commit (Pi `submit(tx, draft)`): the `TaskTx` of
  this invocation's `runtime.commit()` or an `acommit()` transaction of
  the same Session. The admission must come before that commit's first
  table write (`ReadAfterWrite` otherwise) and is stored or lost with it.
  Another task's `TaskTx`, a sync transaction or another Session's raises
  `ForeignTransaction`.
- Drafts are Pi's `SubmissionDraft` objects; a malformed draft refuses
  `invalid_request` before any commit, and a known request ID returns its
  submission before the rules below (a different type is `conflict`).
- In the store of a product session every submission to another conversation
  than the product's refuses `not_supported`, also one to a child the task
  created: entries or tasks there would make the product refuse the whole store
  (`foreign_live_task`). What follows about other conversations holds for
  stores without a product.
- `write` drafts (`entry`, optional `requestId`, DE31a) follow the inbox
  rules: an idle conversation appends at once, a busy one queues, a head
  behind a newer reset is `stale`.
- `input` drafts (`content` text, optional `entry` `{kind, data}` whose
  kind does not start with `pi.`, `whenBusy`, `whenIdle`, `onAbort`,
  `requestId`) and
  `continue` drafts (`requestId` only) follow Pi's `admitSubmission`
  (DE31b). Content parts other than text are `not_supported`.
- Each draft may carry `notify` `{taskId, key}`: the commit that settles the
  submission [signals](durable-task-runtime.md#signals-and-waits-for-any-task-pi-16)
  that task. A replayed request keeps the one it was admitted with.
- Busy means a live generation of the conversation, or, for the product
  conversation, its active run (also one held for `afterRun` tasks). A
  busy conversation queues input in `pi.inbox` as a steer
  (`whenBusy: "steer"`) or a follow-up (the default) for the run's next
  boundary; `whenBusy: "reject"` input and every continue refuse `busy`.
  `onAbort: "keep"` (Pi 1.11) leaves a queued input queued when an abort or
  an abort cascade withdraws the others, as a failed run leaves its queue;
  the next input places it. It is meant for input its sender cannot take
  back. `submission.abort()` and `afterFailedRun: "withdraw"` withdraw it.
- An idle conversation refuses `whenIdle: "reject"` input (`idle`).
  Otherwise the product conversation admits through DE18d's shared
  `_admission` with its in-commit rules (a handle runs inside the
  product's `resume()`, so an idle product input refuses
  `already_admitted` and a continue `busy`; an input `entry` is
  `not_supported` there). Any other conversation starts a run: an input
  places its entry (`pi.user`, or its own `entry` kind and data) and a
  generation; behind items a failed run kept it queues as a follow-up and
  a final boundary places the kept items first; a continue places the
  kept items and itself, and its run opens at the failed run's first
  entry when that failure is the latest run's. Starting a run clears
  `runFailure`.
- That generation is seeded from the conversation's `pi.agent`: its model
  and `cwd`, no system prompt (the agent's sections render at prepare) and
  no advertised tools. A conversation whose agent names no model refuses
  idle admission `not_supported`. The child's queue modes are Pi's
  defaults (one at a time).
- Entries a handle appends in a task commit carry the task's `byTaskId`.
- A run in a conversation other than the product's is a child run
  (DE31c1). Its generation settles it as the product's does: an answer
  settles its inputs `done`, a failure `unanswered` with `runFailure`,
  and a follow-up its final boundary places starts the next run, seeded
  from the agent again; the product's binding header is never written.
  A generation in a conversation a task owns runs like any other (it is
  no longer refused as owned work); its owner task stays `completing`
  until it ends.
- Nothing dispatches a child run while the scheduler's one invocation
  runs, except an awaiting invocation's owned drain (below); otherwise it
  runs once the slot is free. No default extension submits to another
  conversation.

## Waiting for a child (DE31c1)

```python
async def phase(task, runtime, context):
    child = await runtime.conversation(child_id)  # a conversation this task owns
    submission = await child.submit({"type": "input", "content": "work",
                                     "requestId": "work:1"})
    settled = await submission.wait()  # {"status": "done", "answer": ...}
    await child.wait_for_idle()        # no live foreground work there
```

- `submission.wait()` (Pi `Submission.wait`) returns the settled record,
  `done` or `unanswered`; `handle.wait_for_idle()` (Pi `waitForIdle`)
  returns once ordinary traversal from the conversation reaches no live
  foreground task.
- The scheduler runs one main invocation at a time (a waiting background
  invocation parks beside it, DE31i; see Background subagents). While an
  invocation waits for a conversation its task owns (directly, or through
  owned tasks and conversations below it), its owned drain, the one that
  runs nested tool calls and abort cleanup, reserves the live tasks of that conversation's
  ordinary scope: the child's generations, their run-end work and the
  successor runs its boundaries start. A child sleeping for a retry
  backoff wakes the drain when due. When the wait ends the drain stops
  taking new child work; what is left runs on the main drain later.
  A pause (`apause()`) retains this work while the invocation lives: the
  drain still faults a child at its restart limit, migrates a child of an
  older version and runs a marked child's abort handler, so the wait and
  then the pause return (DE31j2).
- A child's tool rounds and its `afterRun` tasks run on the drain too.
  Children need a generation definition without the product's recovery
  catalog; a product session refuses to submit to them (above).
- A conversation outside the task's owned subtree (its own conversation
  included) could not run while the invocation holds the slot: a wait
  there refuses `not_supported`, unless the submission is already settled
  or the conversation idle. Since DE31f a task-owned conversation below
  the task's own conversation (a background subagent's) is awaitable too.
- Since DE31j a background task may also wait for its own conversation
  and for an ownerless one: the wait parks it (as DE31i parks a waiting
  reporter) and the main drain runs that work beside it, as it runs any
  conversation's work, also while the scheduler is paused (a pause
  retains that work and returns once the task retired). Since DE31k a
  foreground task parks the same way: its waits on an ownerless
  conversation are served beside it, while its wait on its own
  conversation still refuses `not_supported` (that scope holds the task
  itself), and so does a wait on a conversation another conversation's
  task owns.
- Several main invocations (DE31k): a foreground task that starts any of
  these waits leaves the main slot too, so the main drain runs other
  conversations' work while it waits for its subagent. Its own
  conversation's foreground work keeps its order: the main drain leaves
  it alone until the waiting task retired. A published abort mark fences
  and signals a run in whichever slot it runs (the main slot, a parked
  run, a child run or nested call on an owned drain), and a host's
  `aabort_task` joins the task's run there; pause, orphaning, adjudication
  and definition publication check every slot (`run_slots.py`).
- An abort mark that reaches the waiting task rejects the wait with
  `InvocationEnded`. When the mark's cascade reaches a child run on the
  drain, that run is signalled like the main run, its run is handed back
  marked, and its abort settles its inputs `unanswered` (`aborted`) with
  `runFailure` naming the abort. The native provider transport joins its
  request thread, so a signalled request returns before the abort
  finishes.

## Children, aborts and withdrawals (DE31c2)

```python
async def phase(task, runtime, context):
    created = []

    async def spawn(tx, current):
        # A replay finds the child it made before (Pi ``scanConversations``).
        found = await tx.scan_conversations()  # owned by this task
        created.append(found[0].id if found else (await tx.create_conversation()).id)

    await runtime.commit(spawn)
    child = await runtime.conversation(created[0])
    submission = await child.submit({"type": "input", "content": "work"})
    await submission.abort()          # "aborted" while queued, else
                                      # "already_placed" or "settled"
    await child.abort()               # abort its foreground work, then wait
    await child.abort(background=True)  # its background work too
```

- `TaskTx.create_conversation()` creates a conversation the task owns in
  the task's commit (Pi `tx.createConversation({ownership: {kind: "task",
  taskId}})`). On a harness Session (`Conversations`) the DE30b creation
  hook runs, so the child copies its owner conversation's `pi.agent` and
  can run with the owner's model; on a plain Session the child is bare
  and an idle input refuses `not_supported` until its agent names a
  model. The commit that ends the task refuses it (`Conversation owner
  task N is terminal`), so the task faults. `TaskTx.scan_conversations(
  owner_task_id=None)` lists the conversations a task (by default this
  one) owns, in ID order.
- `handle.abort(background=False)` (Pi `ConversationHandle.abort`, which
  is `abortConversation`) marks the live work of the conversation's scope
  in the invocation's gated commit and withdraws the queued inputs of
  every conversation in scope (queued writes stay); with `background=True`
  the scope crosses background tasks. It then runs the reached work's
  cleanup on the invocation's owned drain: it waits for the reached
  background tasks to end, then for the conversation's foreground idle. A
  child run on the drain is signalled at once; its inputs settle
  `unanswered` (`aborted`) and `runFailure` names the abort. The child
  stays usable: a later input starts a new run. It returns an
  `AbortResult` (Pi 1.6): `withdrawn` holds the queued inputs the mark's
  commit withdrew, each as its inbox item (`id`, `mode`, `content`,
  `entry`?) with its `conversationId`, so a host can hand them back. The
  host's `aabort` and the product's `abort()` return the same.
- Only a conversation in the task's owned subtree has work the drain can
  run: elsewhere (the task's own conversation included) an abort whose
  scope has live work refuses `not_supported` and marks nothing; an idle
  one returns after withdrawing its queued inputs. A background task may
  abort its own or an ownerless conversation (DE31j): it parks and the
  main drain runs the abort handlers of the marked tasks. A generation of
  an ownerless conversation (the product's run) still refuses
  `not_supported` there and marks nothing: the product owns its run's
  abort (`abort()`, DE43c4), and only the host's conversation abort
  reaches it besides. With `background=True` on its
  own conversation the abort reaches the calling task too: its invocation
  ends (`InvocationEnded`) and its abort handler runs, as in Pi.
- Generations and tool tasks get abort cleanup authority from an
  ordinary owner's cascade (DE16j) or a plain mark (DE43c4: no
  `abortReason`), in any conversation: only a handle, the host's
  conversation abort (DE31h), the product's `abort()` or a cascade mark
  them plainly, so the authority is derived from durable state and a mark
  that survives a restart is still cleaned up.
- `submission.abort()` (Pi `Submission.abort`) withdraws a queued
  submission (`aborted`; it settles `unanswered` and leaves the inbox); a
  placed one returns `already_placed`, a settled one `settled`. It is
  `inbox.withdraw` on the async transaction.

## Host handle methods and selection (DE31h)

The host's `Conversation` handle (DE30b, `conversations.py`) has Pi's
scheduling methods once its `Conversations` has the Session's scheduler:

```python
conversations = Conversations(session, env=build_env)  # env is optional
scheduler = TaskScheduler(session, definitions, agent=source)
scheduler.open()
conversations.attach(scheduler)

chat = conversations.create_conversation({"kind": "ownerless"}, agent=change)
submission = await chat.asubmit({"type": "input", "content": "hi"})
record = await submission.await_settled()   # done or unanswered
await chat.await_idle()                     # Pi waitForIdle
await chat.aabort(background=False)         # Pi abort
task_id = chat.compact("focus on tests")    # DE29b manual compaction
agent = chat.agent()                        # resolved pi.agent
env = chat.env()                            # the host's env for it
watch = chat.watch()                        # DE28d watch
page = conversations.scan({"ownerTaskId": task_id}, 50)
```

- `Conversations.attach(scheduler)` binds the Session's `TaskScheduler`
  once (Pi's Harness owns one). Without it, or before the scheduler is
  opened, `asubmit`, `asubmit_in`, `compact`, `aabort` and `await_idle`
  raise `RuntimeError` before anything is written; as in Pi, each of them
  resumes the scheduler. `agent` reads only and needs an attached
  scheduler with an `AgentSource`.
- `asubmit(draft)` admits a Pi `write`, `input` or `continue` draft in its
  own commit with the handle rules above (one admission function; the
  product conversation through its registered product) and returns a
  `HostSubmission`: `status()`/`astatus()` read the record,
  `await_settled()` waits until it is `done` or `unanswered`, `aabort()`
  withdraws it while queued (`aborted`, `already_placed`, `settled`).
  `asubmit_in(tx, draft)` admits inside the caller's `acommit()`
  transaction of the same Session, before its first table write; a sync
  transaction or a task's `TaskTx` raises `ForeignTransaction` (a task
  uses its invocation-bound handle).
- `compact(instructions=None)` (`acompact` from a task) admits DE29b's
  manual compaction with the scheduler's registered `pi.compaction`
  definition and returns its task ID; without that definition it raises.
- `aabort(background=False)` and `await_idle()` are the scheduler's
  `aabort_conversation` and `await_idle` for the conversation. A child
  conversation's generations and tool tasks are now aborted too: the
  plain mark in a task-owned conversation carries their cleanup
  authority, also after a restart. An ownerless conversation's live
  generation is not reached from a phase's handle (see above); the
  product aborts its own run with `abort()` (DE43c4).
- `agent()`/`aagent()` resolve the committed `pi.agent` with the
  scheduler's `AgentSource` (its registry's current snapshot and
  settings), per conversation (Pi `Conversation.agent`).
- `env()`/`aenv()` call the host's `env` builder with an `EnvTarget`
  (`conversation_id`, the agent's `cwd`, `read`: the Session for committed
  document reads) and return what it builds, `None` without a builder
  (Pi `buildEnv`, example 28: one sandbox per conversation). This is the
  selection seam. DE32b2 installs the same builder on the Session, so
  tool calls (`DurableToolContext.env`) and prompt inputs use it too
  ([environments](durable-env.md)).
- `Conversations.scan(query, limit, cursor)`/`ascan` page committed
  conversation records by `ownerTaskId` or `ownerConversationId` (Pi
  `scanConversations`) in ID order (`order` as Storage's).
- `watch()`/`awatch()` are DE28d's `watch_conversation` for the
  conversation.

## Idle scopes (DE31g)

Whether a conversation is idle (no live ordinary foreground task below it,
through owner chains, owned conversations and ended tasks between, never
across a background task) is kept incrementally by the scheduler
(`idle_scopes.py`, Pi's scoped idle checks and forgotten task chains, P29):

- Per conversation the index counts the live foreground tasks below it,
  and how many reach an ownerless conversation (`await_idle()` without a
  conversation). The scheduler applies each publication's task rows in its
  own publication step; a task that starts or stops counting changes only
  the conversations above it. Open builds the index once over every
  record.
- `await_idle`, a handle's `wait_for_idle` and the kept context ranges
  (DE27f) read the index; a kept range settles only when its
  conversation's idleness flipped.
- The index holds only counted tasks and the conversations with counted
  work below them, so an ended subagent route (tool task, child
  conversation, its work) leaves nothing behind; work created later below
  an ended chain walks up through it again. The walk reads the
  scheduler's graph edges: since DE45g2 an ended chain's records leave
  the scheduler's record mirror, and only a task that connects a
  conversation to its root stays as an edge (`inspect()` reads ended
  tasks from Storage; work created below an ended chain loads its path
  back first).
- The task graph (DE28e) shows a subagent route as it is: the tool task
  lists the child conversation, the child's tasks name it and no owner,
  and once the route's work ends only its background work stays.

## Tool-owned children (DE31d)

A running durable tool reaches the same handles through Pi's tool API,
`context.api` (Pi `ToolExecutionApi`, example `21-subagent-foreground.ts`).
A native tool runs on a worker thread, so every call blocks until its
work on the phase loop is done:

```python
def invoke(self, request, context):
    api = context.api

    async def spawn(tx):
        # A rerun finds the child it made before (Pi ``scanConversations``).
        found = await tx.scan_conversations()  # owned by this call's task
        return found[0].id if found else (await tx.create_conversation()).id

    child = api.commit(spawn)
    api.details({"conversationId": child})  # running details, committed
    handle = api.conversation(child)
    draft = {"type": "input", "content": "task", "requestId": f"subagent:{api.task_id}"}
    settled = handle.submit(draft).wait()  # the call's drain runs the child

    async def read(tx):
        return await tx.entry(settled["answer"])  # an entry of an owned child

    answer = api.commit(read)
    ...
```

- `api.task_id`, `api.conversation_id` and `api.call_id` name the call.
  `api.commit(change)` runs `change(tx)` (a `TaskTx`; a coroutine function
  is awaited) in one commit of the call's task and returns its value.
  `api.details(value)` is `report_details`: it returns once a progress
  commit stored the value. `api.conversation(id)` returns a
  `ToolConversation` (`submit`, `submit_in` inside a commit's change,
  `wait_for_idle`, `abort(background=)`) whose submissions have
  `status`, `wait` and `abort`, or `None`. Each call is gated like the
  task's own commits; after the tool returned or threw it raises
  `RuntimeError`, and a call a thread of the tool still has under way
  ends before the result is stored.
- A model call's tool task may own the conversations its call creates;
  it still owns no tasks but its nested calls. A nested call owns no
  conversation yet: its commit that creates one is refused. `TaskTx.entry` reads an entry of the
  task's conversation or of a conversation in its owned subtree.
- The call's terminal result holds as `completing` while foreground work
  of its conversations is live (Pi `#commitState`), so the parent's run
  continues only after the child's run ended; the held result then
  becomes terminal.
- A tool task's `failed` ending (it threw, or it was interrupted and is
  not replay-safe) is cancellation intent, as Pi's: while the result
  holds, the work of the conversations the call owns is marked and
  aborted, their queued inputs are withdrawn (they settle `unanswered`,
  `aborted`), and then the error result reaches the parent's run (P21).
  A tool task's abort mark is cancellation intent the same way; a
  conversation abort that marks the call already marks that work, since
  it is in the marked scope.
- A replay-safe call killed while its child runs reruns after the
  restart, finds its child by owner and gets its keyed submission back:
  one child, one submission, one answer.

## The subagent tool (DE31e)

`pipy_harness.native.durable.subagent_tool` is example 21's foreground
subagent as an opt-in extension. A host that wants it installs it in the
registry of its agent source, and its requests must authorize the tool:

```python
from pipy_harness.native.durable.subagent_tool import SUBAGENT_TOOL, subagent_extension

registry.install(subagent_extension())  # the "subagent" extension
# The generation's seed authorizes SUBAGENT_TOOL like any registry tool.
```

- The model calls `subagent` with `{"task": "..."}`. The call's task
  creates a child conversation it owns (a rerun finds it by owner) and,
  in the same commit, removes the `subagent` extension from the child's
  agent, a copy of the parent's (`tx.configure(child, change)`, Pi
  `configure`). It names the child in its running details
  (`{"conversationId": child}`), submits the task as a keyed input
  (`subagent:<taskId>`), waits for it on its owned drain and returns the
  child's answer with the same details. A child input that does not
  settle `done` fails the call, which aborts the child's remaining work.
- A conversation a model tool call owns runs within the authority of the
  request that called it: its generations' seeds authorize the calling
  generation's seed tools, and take its `cwd` when the child's agent names
  none. The child's agent chooses among them, so the child is offered the
  parent's tools minus the extension's. Other conversations a task
  creates still advertise no tools.
- The child's requests record their usage on the child's `pi.usage`; the
  parent's ledger holds only the parent's requests (P19).
- The tool is replay-safe: after a restart while the child's request or
  one of its tools ran, the call reruns, finds the same child and gets the
  same submission back; the child's request is retried, and its tool
  follows that tool's own replay policy.
- Nothing installs the extension by default. The product does not offer
  it yet: it refuses submissions to a child, and RPC and TUI do not show
  child transcripts yet (DE43f, DE42).

## Background subagents (DE31f)

`pipy_harness.native.durable.subagent_background` is example 22's
background subagents as an opt-in extension:

```python
from pipy_harness.native.durable.subagent_background import (
    BACKGROUND_SUBAGENT_TOOL,
    background_subagent_extension,
)

registry.install(background_subagent_extension())  # "subagent-tools"
# The main agent's seed authorizes BACKGROUND_SUBAGENT_TOOL.
```

- The model calls `subagent` with `action` `spawn` (name, message),
  `send` (name, message, `followUp`), `stop` (name) or `status` (name, or
  all). `spawn` creates an anchor (a background task the main conversation
  owns, which ends at once) and a child conversation the anchor owns,
  copied from the main agent without the extension and with the
  instructions `You are the subagent "<name>"`; `spawn` and `send` start
  a reporter. The main conversation's `app.subagents` document maps names
  to conversations. The tool's result names the subagent in `details`
  (`{name, conversationId}`).
- A reporter (a background task of the main conversation) submits its
  message to the child as a keyed input (`subagent:<reporterId>`, a
  steer, or a follow-up with `followUp`), waits for the answer on its
  owned drain, records it as reported and posts
  `[subagent <name> answered, no reply needed] <answer>` to the main
  conversation as a keyed follow-up input. A failed answer is reported as
  `[subagent <name> failed: <reason>]`; a stopped one is not reported.
- New task-commit surface: `TaskTx.create_conversation_task(task, input,
  background=)` (a task the task's conversation owns),
  `TaskTx.create_conversation(owner_task_id)` for a task the same commit
  created, and `configure` of a conversation the commit created.
- A phase may now wait for, abort and read entries of a conversation
  below its own conversation (one an anchor there owns), not only its
  owned subtree. Its own conversation and ownerless ones refused until
  DE31j, which lets a background task wait for them beside the main
  drain.
- A reporter runs beside the main conversation (DE31i). It starts in
  the scheduler's main slot after the main agent's answer; when it begins
  to wait for its subagent it parks: it leaves the main slot for an owned
  slot, its owned drain runs the subagent's work, and the main drain goes
  on with the main conversation. The main agent answers new turns while
  the subagent works, and its `stop` reaches the work a reporter waits for
  (a request in flight is signalled, a retry sleep aborted); the reporter
  then completes without a report. The main conversation's ordinary abort
  still stops at the background reporter; the host can also stop the
  subagent with `aabort(child)`, the reporter itself with
  `aabort_task`/`aabort_leaf`, or everything with
  `aabort(background=True)` of the main conversation.
- The main conversation's ordinary abort leaves reporters and subagents
  alone; `aabort(background=True)` aborts them and nothing is reported. A
  subagent stays usable after its answers and after reopening.
- A restart mid-answer reruns the reporter, which gets its submission
  back; the child's request is retried and the answer is reported once.
  The tool is replay-unsafe, as Pi's.
- The child is offered no tools (its owner is an ordinary task), and
  host inputs and reports to an ownerless main conversation run without
  tools, so a host places the main agent's turns with a seed that
  authorizes `subagent`. Nothing installs the extension by default.

## Lifetime

Every handle operation, and `status()`, `wait()` and `abort()` of a submission it returned,
checks the invocation first and runs in its gated transaction; `submit_in`
on a host transaction runs the same in-transaction checks (a running,
unmarked task and its execution authority, such as an owner's
cancellation intent) before it admits. Once the
invocation ended, or its abort mark was published, the operation raises
`InvocationEnded` and writes nothing; what it admitted before stays
durable.

Pi lets a submit queued behind an abort mark's storage call start before
the mark is published, and then aborts the run it started (bridge U14).
Native's D1 gate rejects it at grant instead: no entry and no submission
reach the destination (the literal handle-submit replay of the DE16
held-mark case).

## Evidence

`tests/durable/test_conversation_host.py` (Memory and SQLite, reopen):
the host methods (DE31h): attach and refusals, input runs, request-ID
replay, busy queueing and withdrawal, in-commit admission, manual
compaction, the host abort of a child conversation while its owner waits
and the refusal for an ownerless run, a host input to a sleeping owner's
child, per-conversation agents and environments, owner scans and the
watch; SQLite SIGKILL cuts before and after `COMMIT` of a keyed host
input and of the host's abort mark of a child (after it, the restarted
owner's child run is aborted without a request).

`tests/durable/test_conversation_handles.py` (Memory and SQLite): the
ports of Pi's handle cases with write drafts, the held-mark replay, an
equality check of the async write admission against `inbox.admit` on
the same states, and SQLite SIGKILL cuts before and after `COMMIT` of a
keyed handle submit, where the rerun phase submits once more and the
conversation ends with one entry and one submission.

`tests/durable/test_conversation_inputs.py` (Memory and SQLite, reopen):
the four `harness-submit-in-commit` handle cases with input drafts, the
admission half of the `harness-continue` handle case (an idle continue
after a failed run, a busy continue refused), the `harness-after-run`
fix run (a run-end task's handle queues a keyed follow-up that the final
boundary places after the task and the same `resume()` answers), busy
queueing and refusals, a handle submit on a failing Storage, the
held-mark replay with an input draft, the product delegation, and
SQLite SIGKILL cuts before and after `COMMIT` of a keyed input submit
(nothing, or the entry, submission, run and generation together; the
rerun admits once).

`tests/durable/test_conversation_drain.py` (Memory and SQLite, reopen;
DE31c1): the ordinary-task ports of Pi's "gives a tool an
invocation-bound handle whose submissions stay durable after the call
ends" and "aborts a subagent run with its parent's conversation,
rejecting the waiting tool", the running half of the `harness-continue`
handle case (the child's first run fails, a continue through the handle
settles `done`, a second continue while it runs refuses `busy`), a
follow-up run as a successor seeded from the agent, a retry backoff that
wakes the drain, a child's tool round and `afterRun` task, a faulting
child, waits outside the owned subtree, and a SQLite SIGKILL
inside the child's provider request (Pi "lets a background supervisor
resubmit after a restart without submitting twice"): two reopens read the
admitted input; the rerun phase submits again with the same request ID
and the child ends with one input, one submission and one answer.

`tests/durable/test_conversation_children.py` (Memory and SQLite, reopen;
DE31c2): a task-created child found by owner that answers while the task
waits; Pi's "rejects a conversation created in the commit that ends its
owner task"; "aborts a subagent run with its parent's conversation" with
a task-created child; "lets a running tool abort its owned child and continue"
(the child's request runs on the drain, the abort settles the wait
`unanswered`, a later input answers); an abort of a child that never
started, with its queued follow-up withdrawn; background work kept by
`abort()` and aborted by `abort(background=True)`; aborts outside the
owned subtree; `submission.abort` results and their equality with
`inbox.withdraw`; Pi "lets a background supervisor resubmit after a
restart without submitting twice" with a background supervisor that
finds its child by owner (a SQLite SIGKILL inside the child's request);
and SQLite SIGKILL cuts before and after `COMMIT` of the abort mark (the
retried child answers, or the marked child is aborted on restart and the
input settles `unanswered`).

`tests/durable/test_idle_scopes.py` (Memory and SQLite, reopen; DE31g):
every case of Pi `harness-idle-scopes` (waiters by scope, kept ranges,
the incremental state against a full recompute after random nested
work, `wake()`), and `tests/durable/test_scheduler_retention.py` the
forgotten-chain cases of `harness-scheduler-retention` and the task graph
over a subagent route.

`tests/durable/test_tool_conversations.py` (Memory and SQLite, reopen;
DE31d): example 21's foreground subagent tool (owned child, running
details, keyed input, the child's answer as the result, the API ended
with the call); a call that returns while its child runs holds
`completing` until the child answered; a throwing call aborts its child
and the run continues; a nested call cannot create a conversation; and
SQLite SIGKILL inside the child's provider
request: a replay-safe call reruns with the same child and submission, an
unsafe one ends interrupted and aborts the child.

`tests/durable/test_subagent_background.py` (Memory and SQLite, reopen;
DE31f): example 22 with the opt-in extension (spawn, send, status, stop,
reports as follow-up inputs), the main conversation's ordinary abort and
`abort(background=True)`, a host stop mid-answer, the task-commit surface,
and SQLite SIGKILL inside the subagent's request and inside the main
agent's answer to the report: the answer is reported once.

`tests/durable/test_background_lane.py` (Memory and SQLite, reopen;
DE31i): the main agent answers while a reporter waits for a held subagent
request; its `stop` reaches a sleeping and an in-flight subagent run;
`abort(background=True)` and the host's task and leaf aborts reach a
parked reporter; SQLite SIGKILL inside the subagent's request after the
main agent answered beside it and inside the main agent's request beside
the held subagent: one answer, one report.

`tests/durable/test_background_waits.py` (Memory and SQLite, reopen;
DE31j): a background task waits for an input's answer and for the idle of
its own conversation and of an ownerless one, parked while the main drain
runs the request; it aborts ordinary work of both (the marked task's
handler runs, its phase never does); its abort of an ownerless
generation, a foreground task's waits there and a wait on a foreign
task-owned conversation refuse `not_supported`; `abort(background=True)`
of its own conversation ends the task `aborted`; SQLite SIGKILL inside the
request the main drain runs beside the parked task: two reopens agree and
the restarted task's keyed submit is answered once.

`tests/durable/test_subagent_tool.py` (Memory and SQLite, reopen; DE31e):
example 21 with the opt-in extension (the child offered the parent's tools
minus `subagent`, its agent without the extension, the answer and
`details.conversationId` as the result, each `pi.usage` holding its own
requests), a child tool round, a failing child, malformed arguments, a
host without the extension, and SQLite SIGKILL inside the child's provider
request and inside a replay-safe and an unsafe child tool: one child, one
submission, one answer.

## Not yet

Foreground waits on the task's own conversation and foreground work of
one conversation side by side (native keeps a conversation's order, DE31k
decision 82), tools for background subagents, subagents in the product (a child catalog,
RPC and TUI views),
the host abort of an ownerless conversation's live generations (outside
the product, which aborts its own), per-conversation environments beyond
the call's (example 28 and task-owned children, DE32b7), and a host
`submit` from a sync caller (the host submission methods are async).
