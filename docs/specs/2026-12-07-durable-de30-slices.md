# DE30 — conversation forks, context at entry, reset and handoff

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
spec §3.7 (forks), §6 (write submissions, queued resets and stale heads),
§7 (context at an entry) and §8.2 (`runFailure` with `reset`); code
`harness/harness.ts` (`Conversation.reset`, `Conversation.fork`,
`Harness.root`/`createConversation`, `#create`, the built-in
`conversationCreated`), `harness/agent.ts` (`createAgent`),
`harness/submissions.ts` (`admitSubmission`), `harness/inbox.ts`
(`applyBoundary`, `hasQueuedReset`), `harness/context.ts`,
`session/forks.ts` and `entries.ts` (`ResetEntry`). Tests:
`harness-inbox`, `harness-input-entries`, `harness-conversations`,
`harness-context`, `harness-continue`, `harness-run-failure`,
`harness-after-run`, `harness-compaction` (reset cases),
`session-forks`, `examples/02-forks.ts`, `examples/07-harness-conversations.ts`.
Plan row
[DE30 / DE29](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P05 and P31 (and the reset half of P12), which stay OPEN until
the pinned comparison closes them. Docs:
[Forks, reset and handoff](../durable-forks.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What main already has

- **Forks in Storage and the Session (DE27a–d).** `tx.fork_conversation(parent,
  at, ownership)` stages a child at a visible entry with one batch of
  definition-free `document.copy` writes per fork policy (`asOf` documents
  of the entry's owning conversation at the entry's commit, `current`
  documents of the immediate parent, `initial` absent); typed access to a
  copy in the creating transaction; the parent-write refusal; `snapshot_as_of`
  through ancestry (`forks.py`, `tx.py`, `history_reads.py`,
  [document history](../durable-document-history.md)).
- **Context at a cutoff (DE20).** `read_context(storage, cid, at)` derives the
  context at any entry visible from the conversation, through fork ancestry,
  with head markers, edits and the leading system baseline (`context.py`).
  A view at entry `e` equals the context a fork at `e` starts with.
- **Resets as writes (DE19a/b).** A write whose entry has `head: "self"` is a
  reset: appended at once when the conversation is idle and its inbox empty,
  queued otherwise; a queued reset ends the run `unanswered`/`reset` at the
  `postTools` boundary and lands after the answer at `final`; user items
  queued before it run in the new context; a head write behind it settles
  `stale`; a display-only write queues behind it (`inbox.py`,
  `submissions.py`). The inbox refuses every `pi.*` kind for host writes, so
  only application kinds (`{"kind": "reset", "head": "self"}`) can reset.
- **Handoff (DE25b2).** A tool's `handoff` control writes a `pi.reset` entry
  carrying the handoff text as a user message and continues the run there
  (`round_settlement.py`); the completed projection reads that shape.
- **Conversation views (DE28c).** The view shows head markers in place and
  the fork-aware entry window; it derives no active context.
- Not on main: Pi's public `Conversation.reset(handoff)` (a `pi.reset` write
  through the inbox), the plain (message-less) `pi.reset` entry, Harness
  conversation creation (the built-in creation hook, `pi.agent` owner and
  fork copies, `agent`/`init` overrides, the root conversation), a
  conversation tree read, and any product, RPC or TUI fork/reset/tree
  (the durable product session raises `UnsupportedDurableCapability`).

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE30a | Public conversation reset: `reset(session, conversation_id, handoff=None, *, request_id=None)` admits Pi's `pi.reset` write (`head: "self"`, the handoff as one user message, else no model) through the inbox in one commit; idle → appended and `done`, busy → queued and placed by the existing boundaries; the inbox accepts exactly that `pi.reset` shape; the completed projection reads a plain reset as nothing; request-ID replay. | main | Implemented |
| DE30b | Harness conversation creation: built-in creation hook in every creating commit (`pi.inbox`, `pi.usage`, `pi.provider` with a fresh session ID, `pi.agent` per `createAgent`: empty when ownerless, an owner copy when task-owned, the fork's as-of copy kept), then the host `conversation_created` hook; `create_conversation`/`fork`/root conveniences with `agent` and `init` applied in the creating commit; a conversation handle (`commit`, `context`, `entries`, `fork`, `reset`, sync and async). | DE30a | Open |
| DE30c | Context and history at a fork entry: a fork's first generation sends the parent's context at the fork entry plus its own input, resets before and after the fork point (a parent reset after the point never reaches the child; a child reset cuts inherited entries; a fork at an entry before a parent reset reads the cut history without resurrecting it in the parent), fork-aware entry pages through deep ancestor caps and same-commit prefixes, a fork of a fork. | DE30b | Open |
| DE30d | Reset races: a reset an idle conversation with kept items admits (Pi queues it and runs a final boundary at once), a reset a failed run kept (`harness-continue`), a reset that cut the run kept by the run its queued input starts (`harness-run-failure`), a reset queued while after-run tasks run (when native has them), an `onYield` continuation dropped for a queued reset, and the public reset against compaction summaries (stale while summarizing, in a fork, queued before and after a summary). | DE30c, DE29d | Open |
| DE30e | Conversation tree: a read of a conversation's children with their fork entries and ownership, its ancestry chain to the root, and the active range of each branch (where its newest head marker cuts), over Memory and SQLite, page-bounded; the data a `/tree` view and a fork picker render. | DE30c | Open |
| DE30f | Product surface: the opt-in durable product session and the sync SDK replace the `reset`, `handoff`, `fork`, `clone` and `tree` refusals: `reset(handoff)` on the bound conversation, `fork(entry_id)` creating a DE30b fork and rebinding the session's conversation in the same commit, `tree()` from DE30e; busy and closed refusals as for `submit`. | DE30e | Open |

Order: DE30a first (it only adds a public spelling over the DE19 inbox and
needs nothing new). DE30b before DE30c (a fork's first run needs the
built-in documents a Harness fork creates). DE30d after DE30c and after
DE29d has landed (it races the public reset against compaction outcomes).
DE30e reads what DE30b–c create; DE30f last. Each slice is sized for about
three hours; DE30b may split its hook (b1) from the handle (b2) if review
grows it.

### Overlaps

| Area | Other milestone | Who takes what |
| --- | --- | --- |
| Conversation views and watches | DE28 (in progress: DE28d watch and transcript) | DE28 owns the view, the conversation watch and the client `ConversationTranscript` (`merge`, `load_earlier`, `fill_gap`) over the fork-aware entry window. DE30 never touches `conversation_views.py`, `document_watches.py` or the transcript; DE30c's entry-page evidence reads Storage and `read_context`, which the view already uses. A reset is an appended entry in the view (DE28c "keeps head markers in place"); DE30 adds no view behaviour. |
| Compaction summaries | DE29 (in progress: DE29d outcomes) | DE29 owns `compaction_task.py`, `compaction_placement.py` and every summary placement and stale rule. DE30a changes neither; its reset is a write that the existing summary rules already treat as a head (`test_compaction_busy.py`). DE30d adds reset-side cases through the public reset after DE29d lands and changes compaction code only through a DE29 follow-up. |
| Task-owned conversations, subagents | DE31 | DE30b gives every creating commit its built-in documents, including the owner copy of `pi.agent` for a task-owned conversation (Pi `createAgent`), because every conversation needs them. DE31 takes the subagent tool, foreground and background routes, the invocation-bound `runtime.conversation(id)` handle and its gated in-commit admission, completed children that stay usable, parent cancellation and the scoped idle checks. |
| Product, RPC and TUI | DE42, DE43 | DE30f wires the opt-in product session and sync SDK. RPC commands (`fork`, `get_fork_messages`, `new_session`) are DE43's; the TUI `/tree`, `/fork` and picker rendering are DE42's, over DE30e. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Own modules.** `scheduler.py` and `session_core.py` (2451 lines each)
   stay strictly below 2452 lines and take no DE30 logic. DE30a adds
   `conversation_reset.py`; DE30b adds `conversations.py` (creation hook and
   handle); DE30e adds `conversation_tree.py`. Existing modules change only
   at a call site or a validation rule.
2. **Reset is Pi's `pi.reset` write, admitted like any write.** No new
   submission type, no new storage record: the reset is a `write` submission
   whose entry is `{"kind": "pi.reset", "head": "self"}` plus, with a
   handoff, `"model": [<user message>]`. It goes through `inbox.admit`, so
   idle/busy admission, request IDs, withdrawal, boundary placement, stale
   heads and display-only ordering are the DE19 rules unchanged.
3. **Only that `pi.reset` shape is a host write.** `supported_write` accepts
   a `pi.reset` entry with `head: "self"`, no `edits`/`data`, and no model or
   exactly one user message; every other `pi.*` kind stays refused. Pi lets a
   host write any entry; native keeps its narrower rule (the completed
   projection must read every placed entry) and widens it by exactly the
   entry Pi's own `reset()` writes.
4. **A plain reset projects nothing.** The completed projection reads a
   `pi.reset` without a model as a head marker with no message, as Pi's view
   does; the handoff form keeps its user message (DE25b2).
5. **Spelling.** `reset` is a module function over a `Session`, like
   `compact()` (DE29b), sync only: `inbox.admit` runs in a synchronous
   transaction. The async spelling and a conversation handle method come
   with the DE30b handle. A handoff is any `str` (Pi does not check it); any
   other type is a `TypeError` before the line. The handoff message's
   timestamp is the native user-message timestamp (Pi: `host.now()`).
6. **Idle admission with kept items stays native for DE30a.** Native queues
   any write when the inbox holds items, without running Pi's immediate
   final boundary; DE30d ports Pi's rule with the `harness-continue` cases.
7. **Product defaults unchanged until DE30f.** The durable product session,
   RPC and TUI keep refusing reset, fork and tree until DE30f; the ordinary
   (non-durable) loop is untouched.

## DE30a acceptance

`tests/durable/test_conversation_reset.py` over Memory and SQLite through the
opt-in product session's store (the `stores` fixture: every reopen gets a
fresh Session and owner over the same state), ported from Pi
`harness-inbox.test.ts` and `harness-input-entries.test.ts`:

- **Idle reset** ("resets an idle conversation at once, with or without
  handoff text"): after an answered run, `reset()` appends a `pi.reset`
  whose `head` is its own ID and settles `done` with its entry; the context
  head is the reset and the context holds no user or assistant message;
  `reset("carry on")` gives a context of exactly that user message. Context
  at an entry before the resets still reads the cut history, and a reopened
  store reads the same views (history preserved, never resurrected).
- **Queued after tools** ("ends the run at a queued reset after tools and
  runs earlier follow-ups in the new context"): a reset queued behind a
  follow-up while a tool round runs ends the run `unanswered`/`reset`; the
  transcript is `pi.user`, `pi.assistant`, `pi.tool-result`, `pi.reset`,
  `pi.user:f`, `pi.assistant`; the follow-up's request carries only `f`
  after the system baseline; two provider requests in all.
- **Queued after the answer** ("places a queued reset after the answer at
  the final boundary"): the input settles `done`, the reset lands after the
  answer and the context is the handoff message; the run's completed
  projection reads; a plain reset there projects nothing (decision 4).
- **Stale behind a reset** ("makes a head write stale behind a reset placed
  earlier in the same boundary") and **display-only after a reset**
  ("queues a data-only write behind a queued reset, so it lands after the
  reset and stays visible").
- **Request IDs**: a repeated request ID returns the known submission, idle
  or queued, and writes no second reset.
- **Refusals**: a non-string handoff (`TypeError`) and a malformed request ID
  store nothing; a `pi.reset` write with `data`, `edits`, a numeric head, an
  empty model or an assistant message, and any other `pi.*` write, stay `not_supported`.
- **SIGKILL** (SQLite, a product session in a child process, the hook blocks
  after the kill): a cut before and after `COMMIT` of an idle reset
  admission: two reopens read the same state; before, no reset entry exists
  and a retry with the request ID writes one; after, the retry returns the
  stored submission and the history holds one reset. A cut before and after
  `COMMIT` of the final boundary that places a queued handoff reset and a
  follow-up: after resume on a fresh wire the history holds one reset and
  one follow-up run, and the follow-up's request, sent once, opens with the
  handoff message.

Without the change every case fails (`conversation_reset` is missing).
