# Durable forks, reset and handoff

Status: DE30a (public conversation reset), DE30b (Harness conversation
creation and the conversation handle), DE30c (context at a fork entry),
DE30d (reset races), DE30e (the conversation tree) and DE30f (the product
surface) are implemented ([work orders](specs/2026-12-07-durable-de30-slices.md)). Forks of the
store itself (document copies, as-of reads) are DE27c:
[document history](durable-document-history.md#conversation-forks-de27c).
The durable code mode store `pi.codemode.store` is a conversation document
with fork policy `asOf`: a fork at an entry starts with the values scripts
had stored as of that entry, and later writes in the fork and in its
parent do not reach each other
([durable tools](durable-tools.md#the-durable-codemode-store-de37a)).
The opt-in durable product session and its sync SDK reset, hand off, fork,
clone and read the tree ([product surface](#product-surface-de30f)); the
ordinary (non-durable) `pipy` loop is unchanged. The durable TUI forks and
clones (`/fork`, `/clone`, DE42u1) but has no reset or tree yet; RPC still
refuses them on a durable store (DE43).

## Reset (DE30a)

`conversation_reset.reset(session, conversation_id, handoff=None, *,
request_id=None)` is Pi 1.5's `Conversation.reset(handoff)`. In one commit
it admits a write submission whose entry is

```json
{"kind": "pi.reset", "head": "self", "model": [<user message: handoff>]}
```

without `model` when there is no handoff. `head: "self"` makes the entry a
head marker: the conversation's context starts there, empty or with the
handoff text as its only user message (after the system baseline). The
earlier entries stay in history; a context read at one of them
(`read_context(storage, cid, at)`) still returns what the model saw then.

Admission follows Pi's `admitSubmission` and the inbox rules every write
follows ([inbox](durable-product-session.md)):

| Conversation | What happens |
| --- | --- |
| Idle, empty inbox | The reset is appended at once; the submission is `done` with its entry. |
| A run is working | The reset queues. At the next `postTools` boundary (after a tool round) it ends the run `unanswered` with reason `reset` and a `runFailure` record; at `final` it lands after the answer. User items queued with it run after it, in the new context. |
| A run waits for its after-run tasks, or for an operator retry | Busy as well (Pi `live.run`): the reset queues and the final boundary that ends the run places it after the tasks' entries (DE30d). |
| Idle, with items a failed run kept (DE30d) | The reset queues behind them and a `final` boundary runs in the same commit: the kept writes land in ID order, the reset last, and the follow-up (or steers) the boundary selects start one run in the reset's context. The reset's submission is `done`. A conversation without a product binding (no run template) keeps the reset queued, as a summary stays queued there (DE29c). |
| Behind a queued reset | A write whose head points before it settles `unanswered`/`stale`; a display-only write queues behind it and lands after it. |

A known `request_id` returns the stored submission and writes nothing, so a
caller that lost the answer to a crash can retry. A handoff must be `str`
(`TypeError` otherwise, before anything is written).

The inbox accepts exactly this `pi.reset` shape as a host write; every
other `pi.*` kind, and a `pi.reset` with `data`, `edits`, a numeric head, an empty model or
an assistant message, stays `not_supported`. A tool's `handoff` control
(DE25b2) writes the same entry with its text. The completed projection
reads a plain reset as a head without a message.

The admission is an `acommit()` transaction (`conversation_reset.admit_reset`,
DE30d, over the write admission a compaction summary also takes,
`write_admission.admit_write`, DE29i), because the boundary it may run and the run it may start are
async. `conversation_reset.areset(...)` awaits it; the synchronous `reset`
runs it on a private event loop of the calling thread and refuses a call
from a running loop (use `areset`). Both take `queue_modes` (Pi's
steering and follow-up modes, `one-at-a-time` each by default) for that
boundary. Cancelling the await does not cancel a commit already started
(retry with the request ID); a call from the transaction holding the
Session line raises `ReentrantSessionCall`. The conversation handle's
`reset`/`areset` call these two.

### Reset races (DE30d)

Ported from Pi's `harness-continue`, `harness-run-failure`,
`harness-after-run`, `harness-inbox` and `harness-compaction` reset cases:

- A reset a failed run kept (`afterFailedRun: keep`) lands at the next
  continue's boundary; the context it starts holds nothing to answer, so
  the continue ends `nothing_to_answer` without a request.
- A reset that cut a run at `postTools` records `runFailure` with reason
  `reset`; a follow-up queued behind it starts its run in the same commit,
  which keeps that failure until a later run starts.
- A reset queued while an answer's `onYield` hook runs makes the answer's
  commit decline the continuation; the run ends and the reset lands after
  the answer.
- Against compaction summaries: a reset that lands while a summary is
  being written (also in a fork) makes the summary settle `stale`; a reset
  queued after a summary lands after it, one queued before it makes it
  stale.
- A fork can be compacted with a cut on an inherited parent entry; a
  queued summary's head is checked for visibility from the conversation
  (`fork_context.avisible_entry`), so a head past the fork point stays
  unusable.

A SQLite SIGKILL cut before and after `COMMIT` of the idle reset that
places a kept follow-up: two reopens read the same state; before, the
follow-up is still queued and a retry with the request ID runs the
boundary; after, the retry returns the stored submission. Either way the
history holds one reset and the follow-up's request, sent once, carries
only the follow-up.

Tests: `tests/durable/test_reset_races.py`.

### Crash evidence

SQLite SIGKILL cuts in a child process, before and after `COMMIT`:

- An idle reset admission: before, no reset exists and a retry with the
  request ID writes one; after, the retry returns the stored submission.
  Either way the history holds exactly one reset and no provider request is
  sent.
- The final boundary placing a queued handoff reset and a follow-up: after
  resume, the history holds one reset and one follow-up run, and the
  follow-up's request, sent once, opens with the handoff message.

Tests: `tests/durable/test_conversation_reset.py` (Memory and SQLite, each
reopen with a fresh Session and owner).

## Conversation creation (DE30b)

`conversations.Conversations(session, *, conversation_created=None)` is
the creation half of Pi 1.5's `Harness` over a native Session. Native has
no Harness subclass of the Session, so constructing it installs Pi's
built-in creation hook on that Session (once; a second installation raises
`RuntimeError`). From then on every transaction of the Session that creates
or forks a conversation, also a raw `tx.create_conversation` or
`tx.fork_conversation` inside a tool or host commit, runs the hook in the
creating commit, right after the conversation is staged:

| Document | Written as |
| --- | --- |
| `pi.inbox` | empty (`{"items": []}`) |
| `pi.usage` | empty |
| `pi.provider` | a fresh `sessionId` (32 hex digits, the format generation mints; Pi mints a UUIDv7). A fork gets its own: the document's fork policy is `initial`. |
| `pi.agent` | Pi `createAgent`: empty for an ownerless conversation, a copy of the owner conversation's agent for a task-owned one, and a fork keeps its `asOf` copy |

Then the host's `conversation_created(tx, record)` runs. Native defines no
`pi.live`. The hook gets the commit's own view: a `SyncTx` in `commit()`
(an awaitable return raises `TypeError`) and an `AsyncTx` in `acommit()`
(an awaitable is awaited). A raise rejects the creating operation and,
unlike Pi, refuses the whole commit (`CreationInterrupted`) even when the
callback catches it, because the conversation is already staged without all
of its documents. The async hook runs as a task of the commit holding the
Session line, so a Session call from it (`acommit`, `aread_on_line`,
`areset`) raises `ReentrantSessionCall` instead of waiting for itself. A plain Session, such
as the durable product session's, still creates bare conversations, as
Pi's plain `Session` does.

The conveniences create in one commit, in Pi's order: the conversation and
its hook, then `agent` (an `AgentChange`, applied with `configure`), then
`init(tx, conversation_id)`. A raise anywhere stores nothing. Every method
has an `a`-prefixed async spelling.

- `root(agent=None, init=None)`: Pi's root conversation at the reserved
  ID 1 (`ROOT_CONVERSATION_ID`; Storage mints IDs from 2). The first call
  creates it; later calls, also after a reopen, return it without a commit
  and ignore `agent` and `init`.
- `create_conversation(ownership, agent=None, init=None)`: `ownership` is
  `{"kind": "ownerless"}` or `{"kind": "task", "taskId": n}`.
- `conversation(id)`: a handle when the conversation exists, else `None`.

A `Conversation` handle is stateless (two handles of one conversation are
interchangeable) and has:

- `commit(change)`/`acommit`: a Session commit whose `create_task`
  defaults to this conversation (Pi `Conversation.commit`).
- `configure(change)`: one agent change in its own commit.
- `context(at=None)`: `read_context` on the Session line.
- `entries(query, limit, cursor=None)`: one page of the fork-aware entries;
  `query` keeps `minEntryId`, `maxEntryId` and `order` and ignores other
  keys, as Pi's `conversationEntries` does.
- `fork(at, ownership, agent=None, init=None)`: a child at the visible
  entry `at`, created as above.
- `reset(handoff=None, request_id=None)`: DE30a's reset.

After the Session closed every call raises `SessionClosedError`.

### Crash evidence (DE30b)

A SQLite SIGKILL cut before and after `COMMIT` of a fork created with an
agent change: two reopens read the same state; before, only the root
exists; after, the fork has every built-in document, its `asOf` agent with
the change applied and its own provider session ID. A retry then creates a
whole fork.

Tests: `tests/durable/test_conversations.py` (Memory, SQLite and a
reopened SQLite Session).

## Context at a fork entry (DE30c)

A fork sees its parent's entries through the fork entry, and each ancestor's
through every earlier fork point. Everything that reads history follows that
visibility: entry pages, `read_context`, the newest head marker and a
generation's request. So:

- Before its own input, a fork's context equals the parent's
  `context(at=fork_entry)`; its first request is that context plus its
  input. Its answers stay in the fork.
- A fork at an assistant whose results came later gets Pi's synthesized
  error results for the cut calls.
- A parent reset before the fork point is the fork's head too. A parent
  reset after the point never reaches the fork. A reset in the fork cuts
  the inherited entries for the fork only; they stay in its history and in
  the parent's context. A fork made after a parent reset, at an entry before
  it, reads the cut history; the parent's own context stays reset.
- A fork of a fork runs through both fork points.
- A fork has its own inbox and runs: a reset or write in one conversation
  never queues behind the other's run.
- A numeric head write in a fork may start at an inherited `pi.user` input
  (`fork_context.visible_input`); an entry past the fork point is
  `invalid_request`. A compaction summary's head may be an inherited entry
  too (DE30d).
- The native tool-round index (`pi.tool.round-order`) is not copied into a
  fork; inherited rounds order their results by call order, as Pi does.

### Crash evidence (DE30c)

A SQLite SIGKILL cut before and after `COMMIT` of the commit that forks,
appends the fork's input and creates its generation: two reopens read the
same state; before, only the root exists and a retry sends the parent
context plus the input; after, the resumed generation sends that request
exactly once.

Tests: `tests/durable/test_fork_context.py` (Memory, SQLite and a reopened
SQLite Session).

## Conversation tree (DE30e)

Pi 1.5 stores a fork's `parent` (`{conversationId, at}`) and a task-owned
conversation's `owner` on the conversation record, but has no tree read:
its conversation query filters by owner only. `conversation_tree` derives
the tree from those records, for a `/tree` view or a fork picker:

```python
found = conversation_tree.tree(session, conversation_id, limit, order="ascending")
found.path        # Branch tuple: the root first, the conversation last
found.children    # Children(items, next): one page of its forks
page = conversation_tree.children(session, conversation_id, limit, found.children.next)
```

Each `Branch` has its `id`, its `parent` (`ForkPoint(conversation_id, at)`,
`None` for a root), its `owner` (`Owner(conversation_id, task_id)`, `None`
when ownerless) and its `active` range:

| Field | Meaning |
| --- | --- |
| `marker` | the newest head marker visible from the conversation: a reset, a head write or a compaction summary, its own or inherited through a fork point; `None` without one |
| `start` | the entry the marker's `head` names, where the model context starts (the marker itself for a reset); `None` without a marker, when the context runs from the first visible entry |
| `latest` | the newest visible entry, `None` when the conversation sees none |

So a parent reset before a fork point shows as the fork's inherited marker,
one after the point does not reach the fork, and a fork's own reset is its
marker.

- The children of a conversation are its forks, in ID (creation) order or
  `order="descending"`. A task-owned conversation without a parent is not a
  child: the tree follows history, not ownership (subagents are DE31's).
  An independent conversation is the root of its own tree.
- A page holds `1 <= limit <= 256` children; `next` is a `ChildCursor`
  bound to the conversation and the order, `None` on the last page. A
  cursor of another conversation, or an `order` that contradicts the
  cursor's, raises `ValueError`.
- The whole read runs in one `read_on_line` job, so the path, the page and
  every range come from one committed state. An unknown conversation reads
  `None`. `atree` and `achildren` read from a task; from the line holder
  they raise `ReentrantSessionCall`, after close `SessionClosedError`.
- The path is not paged: it is as deep as the fork chain, which every
  visible-history read already walks. A page scans the conversation records
  after the conversation's ID (a fork's ID is minted after its parent's) and
  reads two visibility lookups per child.
- It works over any Session, plain or with `Conversations` installed.

A SQLite SIGKILL cut before and after `COMMIT` of a fork: two reopens read
the same tree; before, the root lists only the earlier fork, after, both;
a retry's fork is listed after them.

Tests: `tests/durable/test_conversation_tree.py` (Memory, SQLite and a
reopened SQLite Session).

## Product surface (DE30f)

The opt-in durable product session (`DurableProductSession`) and the sync
SDK (`DurableSyncSession`) replace their `reset`, `handoff`, `fork`,
`clone` and `tree` refusals; the conversation handle gains `tree`:

```python
admission = await product.reset()                  # plain: an empty context
admission = await product.reset("carry on")        # opened by the handoff text
admission = await product.handoff("carry on")      # the same, text required
child_id = await product.fork(entry_id)            # fork and bind the fork
child_id = await product.clone()                   # fork at the newest entry
found = await product.tree(limit=128, order="ascending")
page = await product.children(conversation_id, cursor=found.children.next)
found = conversation.tree(limit)                   # the DE30b handle (atree too)
```

- **Reset and handoff** admit Pi's `pi.reset` write in the bound
  conversation with the DE30d rules: appended at once when idle; behind
  items a failed run kept, a final boundary places them and starts the
  selected follow-up's run, which `resume()` executes. The receipt is a
  `DurableAdmission` with the reset's entry and no generation; a known
  `request_id` returns it again. A reset may precede the first input (also
  in a fresh fork); the next input's request opens with it. A non-string
  handoff or request ID is `invalid_request` before any write.
- **Fork** creates, in one commit, an ownerless child at `entry_id` (an
  entry visible from the bound conversation, else `invalid_request`) with
  the DE30b built-in documents (an empty inbox and usage, a fresh provider
  session ID, the parent's `asOf` agent), and rebinds the product header
  to it. The fork has no inputs or runs of its own yet; its first request
  is the parent's context at the entry plus its input (DE30c). From then
  on admissions, `resume()`, `completed()`, `inspect()`, host commits and
  reopens use the fork; submissions of the parent are `not_found`. The
  parent keeps its history and stays readable through the tree. `fork`
  returns the child's conversation ID; `clone` forks at the newest visible
  entry (`invalid_request` on an empty conversation).
- **Busy and closed**: while `resume()` runs, while the
  latest run is active (held for after-run tasks or a retry, or started by
  a reset's boundary) a reset, fork or clone refuses `busy`; a fork also
  refuses `busy` while items a failed run kept are queued (they would stay
  behind in the parent: reset or continue first). Unlike `submit()`, which
  queues an input on an active run since DE43c3, these never queue on an
  active run or beside an executing `resume()` (an idle reset still queues
  behind kept items, as above). After `close()` every
  call refuses `closed`. A migrated store (DE41) whose imported history is
  not seeded yet refuses `imported_history` (checked before the entry, so
  `clone` of such a store, which has no entries yet, refuses it too).
- **Tree** reads the DE30e tree of the bound conversation (its path from
  the root, the first `limit` (1–256, default 128) fork children);
  `children(conversation_id=None, limit=..., cursor=..., order=...)`
  continues a page (`not_found` for an unknown conversation). Bad limits,
  orders or cursors are `invalid_request`.
- **The completed view of a fork** shows the parent's messages, displays
  and closed rounds through the fork entry (recursively through a fork of
  a fork), then the fork's own; outcomes, usage and run links are the
  fork's own. An inherited display keeps its place among the messages the
  fork keeps (a display recorded while a tool round ran stays before the
  fork's own messages even though the round's later results are cut). A watch observes the conversation it was opened on: after a
  fork an async host opens a new one, the sync SDK's `completed()`
  reattaches by itself.
- **Store compatibility.** The header check accepts a bound conversation
  that is an ownerless fork, and history (entries, tasks) only in it and
  its fork ancestors; any other conversation with history is still
  `foreign_live_task`. A pipy without DE30f refuses a forked store.

A SQLite SIGKILL cut before and after `COMMIT` of a product fork: two
reopens read the same binding and tree; before, the product is bound to
the parent and has no fork (a retry forks); after, it is bound to the
fork; either way the next input's request is sent once.

Tests: `tests/durable/test_product_forks.py` (Memory and SQLite through the
product's store, the sync SDK, SIGKILL cuts) and the handle case in
`tests/durable/test_conversation_tree.py`.

## Not yet

- The generic write path (`inbox.admit`, DE19) keeps its native idle rule:
  a write admitted while items are queued queues without a boundary. Only
  the reset (DE30d) and a compaction summary (DE29c) run Pi's immediate
  final boundary.
- The handle's other Pi methods (`agent`, `submit`, `compact`, `abort`,
  `wait_for_idle`, `watch`) landed with DE31h, see
  [conversation handles](durable-conversation-handles.md#host-handle-methods-and-selection-de31h).
- RPC fork/reset/tree (`fork`, `get_fork_messages`: DE43). `CommittedEventProjection` still
  refuses a snapshot with inherited messages (their runs and outcomes are
  the parent's), so RPC opens such a fork but shows a notice and draws
  no events (a fork that inherits no message is projected as usual). The durable TUI has `/fork` and `/clone` and draws a forked
  store (DE42u1): its feed paints the inherited messages as restored
  history and hands only the fork's own part to the projection. Its
  `/tree` lists the bound path and children, and bare `/fork` selects a prompt
  ([durable TUI](durable-tui.md#fork-and-clone-de42u1)).
- A product fork in a host commit, a fork with an agent change or `init`,
  and switching the product back to an earlier conversation of its tree.
- An indexed children lookup: the tree finds a conversation's forks by
  scanning the conversation records after its ID (neither Storage indexes
  the parent; Pi has no parent query).
