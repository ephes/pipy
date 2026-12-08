# Conversation handles for tasks (DE31a–c1)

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
  submission before any other rule (a different type is `conflict`).
- `write` drafts (`entry`, optional `requestId`, DE31a) follow the inbox
  rules: an idle conversation appends at once, a busy one queues, a head
  behind a newer reset is `stale`.
- `input` drafts (`content` text, optional `entry` `{kind, data}` whose
  kind does not start with `pi.`, `whenBusy`, `whenIdle`, `requestId`) and
  `continue` drafts (`requestId` only) follow Pi's `admitSubmission`
  (DE31b). Content parts other than text are `not_supported`.
- Busy means a live generation of the conversation, or, for the product
  conversation, its active run (also one held for `afterRun` tasks). A
  busy conversation queues input in `pi.inbox` as a steer
  (`whenBusy: "steer"`) or a follow-up (the default) for the run's next
  boundary; `whenBusy: "reject"` input and every continue refuse `busy`.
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
  runs once the slot is free. In a product store a live generation of
  another conversation keeps the product's own admission refusing
  `incompatible` (DE18d's gate). No default extension submits to another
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
- The scheduler runs one invocation at a time. While an invocation waits
  for a conversation its task owns (directly, or through owned tasks and
  conversations below it), its owned drain, the one that runs nested tool
  calls and abort cleanup, reserves the live tasks of that conversation's
  ordinary scope: the child's generations, their run-end work and the
  successor runs its boundaries start. A child sleeping for a retry
  backoff wakes the drain when due. When the wait ends the drain stops
  taking new child work; what is left runs on the main drain later.
- A child's tool rounds and its `afterRun` tasks run on the drain too. A
  child run under a generation bound to the product's recovery catalog
  (the product scheduler) faults at prepare, so its wait returns
  `unanswered` (`faulted`): children need a catalog-less generation
  definition until DE31e.
- A conversation outside the task's owned subtree (its own conversation
  included) could not run while the invocation holds the slot: a wait
  there refuses `not_supported`, unless the submission is already settled
  or the conversation idle.
- An abort mark that reaches the waiting task rejects the wait with
  `InvocationEnded`. When the mark's cascade reaches a child run on the
  drain, that run is signalled like the main run, its run is handed back
  marked, and its abort settles its inputs `unanswered` (`aborted`) with
  `runFailure` naming the abort. The native provider transport joins its
  request thread, so a signalled request returns before the abort
  finishes.

## Lifetime

Every handle operation, and `status()` and `wait()` of a submission it returned,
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

## Not yet

Aborting a child's work (`handle.abort`) and withdrawing a queued
submission (`submission.abort`) from a phase, and task-created owned
conversations with `scan_conversations` (DE31c2), tool-owned
children (DE31d), the `subagent` tool (DE31e, DE31f), scoped idle checks
and the forgotten task-chain index (DE31g), and the host handle methods
(DE31h).
