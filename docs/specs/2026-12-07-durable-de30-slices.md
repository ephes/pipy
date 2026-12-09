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
| DE30b | Harness conversation creation: built-in creation hook in every creating commit (`pi.inbox`, `pi.usage`, `pi.provider` with a fresh session ID, `pi.agent` per `createAgent`: empty when ownerless, an owner copy when task-owned, the fork's as-of copy kept), then the host `conversation_created` hook; `create_conversation`/`fork`/root conveniences with `agent` and `init` applied in the creating commit; a conversation handle (`commit`, `context`, `entries`, `fork`, `reset`, sync and async). | DE30a | Implemented |
| DE30c | Context and history at a fork entry: a fork's first generation sends the parent's context at the fork entry plus its own input, resets before and after the fork point (a parent reset after the point never reaches the child; a child reset cuts inherited entries; a fork at an entry before a parent reset reads the cut history without resurrecting it in the parent), fork-aware entry pages through deep ancestor caps and same-commit prefixes, a fork of a fork. | DE30b | Implemented |
| DE30d | Reset races: a reset an idle conversation with kept items admits (Pi queues it and runs a final boundary at once), a reset a failed run kept (`harness-continue`), a reset that cut the run kept by the run its queued input starts (`harness-run-failure`), a reset queued while after-run tasks run (when native has them), an `onYield` continuation dropped for a queued reset, and the public reset against compaction summaries (stale while summarizing, in a fork, queued before and after a summary). | DE30c, DE29d | Implemented |
| DE30e | Conversation tree: a read of a conversation's children with their fork entries and ownership, its ancestry chain to the root, and the active range of each branch (where its newest head marker cuts), over Memory and SQLite, page-bounded; the data a `/tree` view and a fork picker render. | DE30c | Implemented |
| DE30f | Product surface: the opt-in durable product session and the sync SDK replace the `reset`, `handoff`, `fork`, `clone` and `tree` refusals: `reset(handoff)` on the bound conversation, `fork(entry_id)` creating a DE30b fork and rebinding the session's conversation in the same commit, `tree()` from DE30e; busy and closed refusals as for `submit_continue` (`submit` refused busy input when DE30f landed; since DE43c3 it queues on an active run, while reset, handoff, fork and clone still refuse `busy`). | DE30e | Implemented |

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
   final boundary; DE30d ports Pi's rule with the `harness-continue` cases
   (for the reset; see decision 15).
7. **Product defaults unchanged until DE30f.** The durable product session,
   RPC and TUI keep refusing reset, fork and tree until DE30f; the ordinary
   (non-durable) loop is untouched.
8. **Pi's root conversation is in Storage (DE30b, decides DE30a's open
   question).** `root()` creates an ownerless conversation record at the
   reserved ID 1 (`ROOT_CONVERSATION_ID`) through the transaction core's
   `create_root_conversation`, as Pi's `createRootConversation` does; both
   native Storages already mint IDs from 2, so no other record takes it.
   The alternative, a host-side pointer to some minted conversation, would
   diverge from Pi's IDs and need its own durable record. The durable
   product session keeps creating its conversation with a minted ID until
   DE30f decides whether its bound conversation becomes the root.
9. **The creation hook is installed on a Session (DE30b).** Native has no
   Harness subclass of the Session. `conversations.Conversations(session)`
   installs the built-in hook on that Session's document cache, which every
   transaction core of the Session reads; `SyncTx`/`AsyncTx`
   `create_conversation`/`fork_conversation` pass their own view to the
   core, which runs the hook after staging (sync inline, async as a tracked
   operation registered as a task of the line holder, so a Session call from
   it is refused as reentrant). A raising hook refuses the whole commit
   (`CreationInterrupted`), also when the callback catches it, as a failed
   in-commit admission does; Pi would commit the half-built conversation.
   An async callback that lets the hooked operation settle unawaited and
   returns once it is `done()` gets `CreationInterrupted` too: until
   2026-12-09 the operation left the core's pending set only in its done
   callback, one loop iteration later, and a callback polling every 10 ms
   that resumed in that gap (on a loaded machine) got
   `PendingTxOperations`; the test now wakes the callback from the hook,
   inside that gap. So a raw creation in any commit gets the documents, as in a
   Harness, and a plain Session (the product session's) creates bare
   conversations, as Pi's `Session`. `session_core.py` keeps its 2451
   lines: only four call sites gained an argument.
10. **Async reset on a worker thread (DE30b; superseded by DE30d,
    decision 16).** `inbox.admit` is synchronous, so `areset` ran `reset`
    through `asyncio.to_thread` after refusing a call from the line holder.
11. **DE30c is evidence over existing visibility.** Storage scans,
    `find_latest_head_marker`, `read_context` and a generation's
    `TaskTx.entries()` already follow fork ancestry (DE20, DE27), so a fork's
    first request, resets on either side of the fork point and fork-aware
    pages needed no new derivation. The first generation is a
    `pi.generation` task the test creates in the fork with its `pi.user`
    input in one commit, as Pi's `submit` would: a handle `submit` is DE31's
    and binding the product session to a fork is DE30f's.
12. **A head write in a fork may start at an inherited input (DE30c).** The
    native numeric-head rule (DE19b: the head names a committed `pi.user`,
    so the next request opens with a user message) required an input the
    conversation appended itself, which refused every head write in a fresh
    fork. `fork_context.visible_input` asks for an input *visible* from the
    conversation, at admission and at a boundary. It reads through the
    transaction core's new `visible_entry(id, conversation_id)` (Storage
    `entry(id, conversation_id=…)` behind the read-phase rule and, in an
    `acommit()`, the backend driver), so `session_core.py` is unchanged; an entry past a fork point stays `invalid_request`
    (`unusable` at a boundary). Pi checks no target. A compaction summary's
    head (then `compaction_placement.summary_head`) still needed an own
    entry; DE30d takes Pi's "compacts a fork whose cut falls on a parent
    entry" (decision 17).
13. **The round index stays `initial` in a fork (DE30c).** Native's DE08
    `pi.tool.round-order` index is not copied: inherited rounds order their
    results by Pi's call-order window, so a fork's first request equals the
    parent's `read_context` at the fork entry. An `asOf` copy could name a
    result committed after the fork entry in the same commit, which the
    index check refuses.
14. **A fork has its own inbox, runs and busy state.** `pi.inbox` is
    `initial` and the busy check reads the conversation's own generation
    tasks, so a parent's run or queue never queues the fork's writes, and
    the reverse.

15. **The reset admits as Pi's `admitSubmission` (DE30d).**
    `conversation_reset.admit_reset` is the compaction summary's admission
    (DE29c `admit_summary`) for the reset's draft: busy is a live
    generation or the product's latest run still active (Pi `live.run`: a
    run held for after-run tasks or an operator retry), so the reset
    queues; idle with queued items and a product binding, it queues behind
    them and a `final` boundary runs in the same commit (writes in ID
    order, the reset last; the users it selects start one run through
    `start_successor`, which clears `runFailure` as Pi's `startRun` does);
    idle with queued items and no product binding (no run template), it
    stays queued; idle with an empty inbox, it is appended. The reset's
    submission is `done` in every placed case (Pi reports a placed write
    `done`; `BoundaryResult.writes` names its entry). The generic write path
    `inbox.admit` (DE19) is unchanged: porting Pi's idle rule to every write
    needs an async write admission, which the product's write entry point
    (DE30f/DE43) would own. Alternative rejected: a synchronous copy of
    `prepare_boundary`/`apply_boundary`/`start_successor` (three async
    functions duplicated for one caller).
16. **`reset` runs the async admission on a private loop (DE30d).** The
    boundary and the run start are async, so `areset` awaits
    `Session.acommit` directly and the synchronous `reset` runs the same
    coroutine with `asyncio.run` on the calling thread; it refuses a call
    from a running loop (as `Session.commit` does) and from the line
    holder. Both take `queue_modes` (Pi's steering and follow-up modes,
    default `one-at-a-time`); DE30f passes the product session's.
17. **A queued summary's head may be inherited (DE30d).** The boundary
    reads a queued `pi.compaction` head through
    `fork_context.avisible_entry` (the DE30c `visible_entry` read), so a
    fork's summary may cut at a parent entry and one past the fork point
    stays `unusable`; `compaction_placement.summary_head` is gone. The idle
    placement never checked the head's conversation, so an idle fork
    already compacted at an inherited cut; DE30d pins it.

18. **The tree is a native read over the conversation records (DE30e).**
    Pi 1.5 has no tree read and its `ConversationQuery` filters by owner
    only. `conversation_tree.tree(session, cid, limit, order=...)` returns
    the path (root first, the conversation last), one page of fork
    children and each branch's active range from one `read_on_line` job,
    so every part reads one committed state; `children(...)` continues the
    page with a `ChildCursor` bound to the conversation and order. Module
    functions over a Session, like `reset` and `compact`: the handle is
    shared with DE31b's work, so a handle method waits for DE30f, which
    wires `tree()` into the product surface anyway. Sync and async
    (`atree`, `achildren`); an unknown conversation reads `None`.
19. **Children are forks, found by a scan (DE30e).** A child is a
    conversation whose `parent` names the conversation; a task-owned
    conversation without a parent is not one (ownership edges are DE31's
    subagent tree). Neither Storage indexes `parent` (the SQLite table has
    no column for it) and adding a Storage query would diverge from Pi's
    `ConversationQuery`, so a page scans the conversation records in pages
    of 128, after the conversation's ID in ascending order and down to it
    in descending order: a fork's ID is minted after its parent exists
    and the root's reserved ID 1 has no parent. A page is bounded by
    `1 <= limit <= 256` children (two visibility lookups each); the scan
    itself is bounded by the conversations created after the parent. An
    indexed lookup is a later Storage slice if a store grows large enough
    to need it.
20. **The active range is the newest visible head marker (DE30e).**
    `ActiveRange(start, marker, latest)`: `marker` is Storage's
    `find_latest_head_marker` (own or inherited through a fork point, a
    reset, head write or compaction summary), `start` the entry its stored
    `head` names, `latest` the newest visible entry; `start` and `marker`
    are `None` without a marker. It is the range `read_context` starts at;
    the tree derives no context itself.
21. **The path is not paged (DE30e).** It is as deep as the fork chain,
    which every visible-history read already walks; a broken ancestry
    (raw Storage writes only; a Session refuses an unknown parent) raises
    `RuntimeError` instead of looping.

22. **The product reset is the DE30d admission, busy as `submit_continue`
    (DE30f).** (Written when `submit` also refused busy input; since DE43c3
    `submit` queues on an active run, the reset still refuses `busy`.)
    `reset(handoff=None, *, request_id=None)` runs `admit_reset` in an
    `acommit()` under the product's control lock, after the same gates as
    `submit_continue` (`_admission_gates`): while `resume()` runs or the
    latest run is active it refuses `busy` (a known request ID still
    returns its submission), where Pi would queue the reset. Busy product
    admission (queued input and writes) is DE43's, so the reset waits for
    it instead of being the one write that queues. Idle with kept items it
    places them and starts their run (DE30d); the receipt is a
    `DurableAdmission` with the reset's entry and no generation.
    `handoff(text)` is `reset(text)` with the text required (a non-string is
    `invalid_request`).
23. **A product fork rebinds the header (DE30f; settles decision 8).** One
    commit forks the bound conversation ownerless at the entry, writes the
    DE30b built-in documents through `conversations._abuiltins` (the
    product Session stays plain: no creation hook is installed, so no other
    commit changes) and sets the header's `conversation` to the child,
    `initial_entry`/`initial_generation` to `None` and drops
    `latest_generation`: the fork's run documents, inbox and live state are
    `initial` copies, so it is a fresh binding whose context starts at the
    parent's. No new header key: the header check derives the lineage from
    the conversation records and accepts history only in the bound
    conversation and its ownerless fork ancestors; a pipy without DE30f
    refuses a forked store (`incompatible`). The product's
    conversation keeps its minted ID: moving it to the root ID 1 would
    change every existing store, and the product has no Harness root.
    Alternative rejected: a lineage list in the header (a second record of
    what the conversation records already say).
24. **A fork needs an idle, empty conversation (DE30f).** `busy` while
    `resume()` runs, the latest run is active or items a failed run kept
    are queued; those items would otherwise stay queued in a conversation
    nothing admits into again. Pi has no such rule because its host keeps
    every conversation reachable. A fork has no request ID (Pi's has none):
    a retry after a crash reads the tree first (the SIGKILL evidence).
25. **A public reset may precede the first input (DE30f).** The header
    check of a binding without inputs accepted only display-only entries;
    it now also accepts a `pi.reset` whose head is itself (plain or with a
    handoff message), which owns no task, so a fresh fork (or store) may
    start with a reset as Pi allows.
26. **The recovery catalog no longer pins the conversation (DE30f).** Its
    in-memory identity left out the admission pointers already; it now
    leaves out `conversation` too, and `validate` compares the live
    header's conversation with the generation's, so a scheduler opened
    before a fork runs the fork's generations and still never another
    conversation's.
27. **The completed view of a fork is inherited plus own (DE30f).** The
    completed projection refused a fork. It now projects the parent's
    snapshot (recursively) filtered to the entries through the fork entry
    (messages, displays, rounds closed by then) and the fork's own entries
    behind them; outcomes, usage and run links are the fork's own, since
    its tasks and documents start empty. The event projection (RPC, TUI)
    refuses a snapshot with inherited messages (a `ValueError`, as for
    other shapes it cannot attribute); projecting a fork is DE42/DE43's.
28. **Host commits read the binding on the line (DE30f).** A host commit
    reads the bound conversation from the committed header when its
    callback starts, not from the session's cached ID, so one racing a
    fork writes wholly to the parent or wholly to the fork.
29. **Spelling (DE30f).** `fork(entry_id)` and `clone()` return the fork's
    conversation ID; `clone()` forks at the newest visible entry, as the
    ordinary `ProductSession.clone()` forks at the current leaf.
    `tree(limit=128, order=...)` reads the bound conversation and
    `children(conversation_id=None, limit=..., cursor=..., order=...)`
    continues a page (the DE30e cursor needs a continuation); bad arguments
    are `invalid_request`, an unknown conversation `not_found`. The handle
    method is `Conversation.tree`/`atree`/`children`/`achildren` on the
    DE30b handle; DE31's invocation-bound handle stays DE31's.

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

## DE30b acceptance

`tests/durable/test_conversations.py` over Memory, SQLite and a reopened
SQLite Session (a fresh Session over the same file), ported from Pi
`harness-conversations.test.ts`:

- **Root** ("creates the root lazily with its agent change and init in one
  commit"): one commit with the conversation at ID 1, `pi.inbox`,
  `pi.usage`, `pi.provider` (a session ID), `pi.agent` (the change) and the
  init note, the change visible to `init`; a second `root()` returns ID 1
  without a commit or `init`.
- **Identity across reopen**: root, an independent conversation and a fork
  keep their IDs, agents, entries and three distinct provider session IDs
  (Pi #10424); a reopened `root()` runs no `init`; an unknown ID reads
  `None`.
- **Atomic creation**: `init` writes in the creating commit; a raising
  `init` (with an agent change) stores nothing; a non-`AgentChange` agent,
  a non-callable `init` and a wrong ownership raise `TypeError` before the
  line.
- **Fork**: the as-of agent, `agent` applied before `init`, the root's
  agent unchanged, an entry not visible from the conversation refused.
- **Handle**: fork-aware entry pages in both orders and a bounded query
  that ignores `conversationId`; a handle commit binds `create_task` to
  its conversation, a plain commit still requires `conversation_id`.
- **Hook** ("runs conversationCreated in every creating commit…"): order
  root hook, `init`, a raw `tx.create_conversation`, a fork (seeing its
  `asOf` agent); a raising hook fails the creating commit, also when the
  callback catches it or never awaits the async operation; an async hook's
  `acommit`, `areset` or `aread_on_line` raises `ReentrantSessionCall`; a
  sync commit refuses an async hook; a second installation is refused.
- **Through Tx** ("gives conversations created through Tx their
  documents…"): ownerless empty agent, task-owned owner copy overridable in
  the same callback and not following later owner changes, a task-owned
  fork with its parent's `asOf` copy, four distinct provider session IDs.
- **Plain Session**: a bare conversation (only its record) and no built-in
  documents; a later `Conversations` handle reads and configures it
  without adding them.
- **Reset and context**: the handle's idle reset and request-ID replay,
  handoff context and a context at an earlier entry, across reopen.
- **Async**: `aroot`, `acreate_conversation`, a raw `acommit` creation,
  `afork`, `aentries`, `aconversation`, `aconfigure`, `areset` (replay),
  `acontext`, with an async host hook and an async `init`; `areset` from the
  line holder is refused.
- **SIGKILL** (SQLite, child process, the hook blocks after the kill): a cut
  before and after `COMMIT` of a fork with an agent change; two reopens
  read the same state; before, only the root; after, the whole fork; a
  retry creates a whole fork.

Without the change every case fails (`conversations` and `areset` are
missing).

## DE30c acceptance

`tests/durable/test_fork_context.py` over Memory, SQLite and a reopened
SQLite Session (a fresh Session, `Conversations` and scheduler over the same
file), with a fixed wire that records every provider request; ported from
Pi `harness-context.test.ts` ("synthesizes missing tool results after a
fork…", "reads the context as of an earlier entry, as a fork at that entry
starts") and `harness-conversations.test.ts` ("paginates fork-aware history
through deep ancestor caps and same-commit prefixes"):

- **First request**: a fork at the parent's answer, made after the parent
  went on, reads `root.context(at)` before its input; its first request is
  the parent's context at the fork entry plus its input; its answer stays in
  the fork; its second request carries its own history.
- **A cut call**: a fork at an assistant with two calls sends synthesized
  error results for both, not the parent's later result.
- **Resets**: a parent reset before the fork point starts the fork's
  request at the handoff; parent resets after the point never reach the
  fork; a child reset (request-ID replay included) cuts the inherited
  entries for the child only, and the parent's next request still carries
  them; a fork made after a parent reset at an entry before it reads the
  cut history, and the parent's next request stays in its reset context.
- **Own inbox**: while the parent's generation runs and its reset queues,
  the fork's reset appends at once; while the fork's generation runs, the
  parent's reset appends at once.
- **Head writes**: an idle fork's head write at an inherited input is
  placed and starts the fork's context there; while the fork's own
  generation runs it queues and the idle parent's reset still appends at
  once; a head at a parent entry past the fork point is `invalid_request`.
  Placing a queued head at a fork's boundary needs a product run in the
  fork, so that evidence is DE30f's (the boundary calls the same
  `visible_input`).
- **Fork of a fork**: a grandchild's first request runs through both fork
  points and ignores the child's later reset.
- **Pages**: deep ancestor caps and a same-commit prefix in both orders, a
  bounded query that ignores `conversationId`, equal contexts at an
  inherited entry through every fork, and `not visible` past a fork point.
- **Context equals fork**: at a user, a call, its result, a note, a reset
  and the entry after it, a fork's context equals the parent's at the entry.
- **SIGKILL** (SQLite, child process, the hook blocks after the kill): a
  cut before and after `COMMIT` of the commit that forks, appends the
  fork's input and creates its generation; two reopens read the same state;
  before, only the root (a retry forks and sends parent context plus input);
  after, the resumed generation sends that request exactly once.

Only the two head-write cases fail without the change (`invalid_request` at
an inherited input); the other cases pin behaviour that storage visibility
already gave (decision 11).

## DE30d acceptance

`tests/durable/test_reset_races.py`, product cases over Memory and SQLite
through the `stores` fixture with dispatch-free reopens, compaction cases
over a plain Session (Memory and SQLite):

- **Idle with kept items** (Pi `admitSubmission`): after a failed run kept
  a follow-up, `reset()` (plain and with a handoff) places the reset and
  the follow-up in one commit; the follow-up's run opens at the reset,
  `runFailure` is gone, and its request carries only the handoff and the
  follow-up. Only a kept write queued: both writes land in ID order, no run
  starts, the request ID replays.
- **Continue** (`harness-continue` "places a reset a failed run kept"):
  the continue's boundary places the kept reset and the run ends
  `nothing_to_answer` with one provider request in all.
- **Run failure** (`harness-run-failure`): a reset at `postTools` ends the
  run `reset`; the follow-up queued after it runs in the same commit and
  `runFailure` names the first input until the next run starts.
- **After-run tasks** (`harness-after-run`): a reset during the tasks
  queues and lands after the tasks' entry.
- **onYield** (`harness-inbox` "drops an onYield continuation for a queued
  reset"): one provider request; the reset lands after the answer.
- **Summaries** (`harness-compaction`): a public reset while summarizing,
  in the root and in a fork, makes the summary `stale`; a reset queued
  after a queued summary lands last, one before it makes it stale; a fork
  compacts with a cut on a parent entry; a summary queued in a busy fork
  with an inherited head is usable at the boundary, one past the fork
  point is not.
- **SIGKILL** (SQLite, child process, the hook blocks after the kill): a
  cut before and after `COMMIT` of the idle reset that places a kept
  follow-up; two reopens read the same state; a retry with the request ID
  leaves one reset, and the follow-up's request is sent once.

Without the change the idle-with-kept-items, kept-write, queued fork
summary and SIGKILL cases fail (10 of 28); the others pin behaviour the
existing boundaries already gave.

## DE30e acceptance

`tests/durable/test_conversation_tree.py` over Memory, SQLite and a
reopened SQLite Session (a fresh plain Session over the same file):

- **Path and children**: the root, two forks (one ownerless, one
  task-owned) and a grandchild; the grandchild's path is root, child,
  grandchild with each fork point; the root's children carry their fork
  entries and owners; a task-owned conversation without a parent is a root
  of its own tree and nobody's child; an unknown conversation reads `None`.
- **Plain Session**: bare conversations read the same tree; an empty
  conversation has no active range, a fresh fork's `latest` is its fork
  entry.
- **Active ranges**: a root reset is the root's marker and start; a parent
  reset before the fork point is the fork's inherited marker; a fork made
  before the reset never sees it; a child reset is the child's own marker;
  a numeric head marker starts at its target.
- **Pages**: five forks interleaved with unrelated conversations and a
  grandchild, every limit from 1 to past the end, both orders, a cursor
  continuing a `tree()` page; refusals: a cursor of another conversation,
  an order contradicting the cursor, limits outside 1–256, non-integer
  limits and IDs, a foreign cursor object, an unknown order.
- **Async and line**: `atree`/`achildren` read and continue pages; from
  the line holder (sync and async) they raise `ReentrantSessionCall`;
  after close `SessionClosedError`.
- **SIGKILL** (SQLite, child process, the hook blocks after the kill): a
  cut before and after `COMMIT` of a second fork of the root; two reopens
  read the same tree with one or two children at the fork entry; a retry's
  fork is listed after them.

Without the change every case fails (`conversation_tree` is missing).

## DE30f acceptance

`tests/durable/test_product_forks.py` over Memory and SQLite through the
opt-in product session's store (the `stores` fixture), the sync SDK over
SQLite, and SIGKILL cuts:

- **Reset and handoff**: an idle plain reset (an empty context) and a
  handoff (a context of its text), request-ID replay, the next request
  opening with the handoff, the completed history, a reopen reading the
  same state; refusals (non-string handoff or request ID, unknown option,
  `busy` while a resume runs, `closed`) store nothing; behind items a
  failed run kept, the handoff places them and the follow-up's run sends
  the handoff and the follow-up, and a fork meanwhile is `busy`.
- **Before the first input**: a handoff in a fresh store and a reset in a
  fresh fork survive reopens and open the next request.
- **Fork**: the product rebinds to the child, its completed view and
  context are the parent's through the entry, its first request is the
  parent context plus its input, parent submissions are `not_found`, the
  tree lists root and fork, a reopen binds the fork; a fork of a fork at
  an inherited entry and a clone at the newest entry; refusals (invalid
  and invisible entries, an unknown option, an empty conversation's clone,
  `busy` during a resume and with kept items, `closed`); a host commit
  after a fork writes its document and display entry to the fork; the
  event projection projects the parent's snapshot and refuses the fork's.
- **Tree**: path, children pages, `invalid_request` for bad limits, orders
  and cursors, `not_found` for an unknown conversation; the handle's
  `tree`/`children`/`atree`/`achildren` equal the module reads (Memory,
  SQLite, reopen) in `test_conversation_tree.py`.
- **Sync SDK**: fork, clone, tree, children, reset and handoff; `completed()`
  follows the fork; a reopen reads the fork; `closed` after close.
- **SIGKILL** (SQLite, child process, the hook blocks after the kill): a
  cut before and after `COMMIT` of a product fork; two reopens read the
  same binding, tree and state; before, bound to the parent without a fork
  (a retry forks), after, bound to the fork; the next input's request is
  sent once.

Without the change every product case fails (`UnsupportedDurableCapability`)
and the handle case fails (no `tree` method).
