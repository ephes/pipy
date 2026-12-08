# Conversation handles for tasks (DE31a)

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
- Drafts are Pi's `SubmissionDraft` objects. DE31a takes `write` drafts
  (`entry`, optional `requestId`) with the inbox rules: an idle
  conversation appends at once, a busy one queues, a head behind a newer
  reset is `stale`, a known request ID returns its submission. `input`
  and `continue` drafts refuse `not_supported` until DE31b; a malformed
  draft refuses `invalid_request` before any commit.
- Entries a handle appends in a task commit carry the task's `byTaskId`.

## Lifetime

Every handle operation, and `status()` of a submission it returned,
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

## Not yet

Inputs and continues (DE31b), waiting for and aborting a child's work
from a phase, and task-created owned conversations (DE31c), tool-owned
children (DE31d), the `subagent` tool (DE31e, DE31f), scoped idle checks
and the forgotten task-chain index (DE31g), and the host handle methods
(DE31h).
