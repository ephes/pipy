# Durable forks, reset and handoff

Status: DE30a (public conversation reset), DE30b (Harness conversation
creation and the conversation handle) and DE30c (context at a fork entry)
are implemented. Reset races, the conversation tree and the product surface
follow in DE30d–f ([work orders](specs/2026-12-07-durable-de30-slices.md)). Forks of the
store itself (document copies, as-of reads) are DE27c:
[document history](durable-document-history.md#conversation-forks-de27c).
The ordinary (non-durable) `pipy` loop, the durable product session, RPC
and the TUI are unchanged: they still refuse reset, fork and tree on a
durable store.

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

Admission follows the inbox rules every write follows
([inbox](durable-product-session.md)):

| Conversation | What happens |
| --- | --- |
| Idle, empty inbox | The reset is appended at once; the submission is `done` with its entry. |
| A run is working | The reset queues. At the next `postTools` boundary (after a tool round) it ends the run `unanswered` with reason `reset` and a `runFailure` record; at `final` it lands after the answer. User items queued with it run after it, in the new context. |
| Behind a queued reset | A write whose head points before it settles `unanswered`/`stale`; a display-only write queues behind it and lands after it. |

A known `request_id` returns the stored submission and writes nothing, so a
caller that lost the answer to a crash can retry. A handoff must be `str`
(`TypeError` otherwise, before anything is written).

The inbox accepts exactly this `pi.reset` shape as a host write; every
other `pi.*` kind, and a `pi.reset` with `data`, `edits`, a numeric head, an empty model or
an assistant message, stays `not_supported`. A tool's `handoff` control
(DE25b2) writes the same entry with its text. The completed projection
reads a plain reset as a head without a message.

`reset` is a synchronous module function, like `compact()` (DE29b).
`conversation_reset.areset(...)` (DE30b) is the async spelling: the inbox
admits in a synchronous transaction, so it runs `reset` on a worker thread.
Cancelling its await does not cancel a commit already started (retry with
the request ID); a call from the transaction holding the Session line raises
`ReentrantSessionCall`. The conversation handle's `reset`/`areset` call
these two.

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
  `invalid_request`. A compaction summary's head still has to be an entry of
  the conversation itself (DE29, see DE30d).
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

## Not yet

- Pi's immediate final boundary when an idle conversation holds items a
  failed run kept (native queues the reset; DE30d).
- A compaction summary whose head is an inherited entry of a fork (DE30d,
  with a DE29 follow-up).
- The handle's other Pi methods (`agent`, `submit`, `compact`, `abort`,
  `wait_for_idle`, `watch`; DE31h). The invocation-bound handle has
  started: [conversation handles](durable-conversation-handles.md) (DE31a).
- The conversation tree (DE30e) and product, RPC and TUI fork/reset/tree
  (DE30f, DE42, DE43).
