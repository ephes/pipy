# Durable watches and views (DE28)

A durable Session shows committed state to code that follows it: an
observer or a watch of one document, an observer or a watch of a
conversation view with a client transcript over it, and an observer or a
watch of the task graph. They show committed state only, including a
deferred commit once memory adopted it and before Storage has it. This page
describes what is implemented; see the
[work orders](specs/2026-12-07-durable-de28-slices.md).

Code: `src/pipy_harness/native/durable/document_observers.py` (observers),
`document_watches.py`, `watches.py` and `pending_ops.py` (watches),
`conversation_views.py` (conversation views), `conversation_watches.py`
(conversation watches), `conversation_transcript.py` (the client
transcript), `task_graph.py` (the task graph view) and `storage.py`
(`WriteHead`, the publication filters' write identity, DE28f).
Pi reference: durable 1.5.0, spec §9.1 to §9.4, `session/session.ts`
(`observeDoc`, `watchDoc`, `#observeDocument`, `#attachDocument`, `#hold`),
`harness/view.ts` (`ConversationViews`), `harness/transcript.ts`
(`ConversationTranscript`), `harness/task-graph.ts` (`TaskGraphView`), Chord `watch.ts` (`WatchHandle`,
`Watch`) and `delta/pending.ts` (`PendingOps`).

## Document observers (DE28a)

```python
class Progress:
    def advance(self, call, context):  # call: WatchValue
        render(call.value.thaw())

    def end(self, end):  # end: WatchEnd
        ...

observation = session.observe_doc(PROGRESS, Progress(), task_id=task_id)
if observation is not None:
    render(observation.value.thaw())
    ...
    observation.detach()
```

`Session.observe_doc(token, observer, *, conversation_id=None,
task_id=None, key=OMITTED, cancel=None)` and `aobserve_doc(...)` attach a
synchronous observer to the document at that address. They return a
`DocumentObservation` with the committed `value` (an `OwnedJson`) and
`detach()`, or `None` when no document is there; attaching never creates
one.

- **Atomic.** The attachment runs on the Session line: its value includes
  every commit before it, and every later change reaches `advance`.
- **When.** A stored commit reaches observers at its publication, before
  host commit observers (`observe_commits`). A deferred commit reaches them
  when memory adopts it, before it is stored; its later store gives them
  nothing, while host commit observers see what Storage got. A crash can
  lose a held value an observer was shown.
- **What.** Each call is `WatchValue(value, ops, retired)`: the newest value
  and the operations that turn the previous value into it. The observer
  follows its address: a retirement gives `retired=True` with the last value
  it was given and no operations, and a document created at the address later
  arrives whole as `[["r", value]]`. A commit that retires the document and
  creates it again gives both calls; a commit that changes it and retires it
  gives the retirement only. A value written by a token of another
  definition version arrives whole; a base that only migrates gives nothing.
  `context` is always `None`.
- **Ends.** `end` comes once, as `WatchEnd(kind, error)`: `failed` with
  `RuntimeError("session closed")` when the Session closes (at its seal; a
  commit that settles during close gives nothing), `failed` with the error
  that failed the Session, `ended` right after the retirement call of the
  commit that makes a task document's task terminal, and `listener_error`
  for a fault. `detach()` is idempotent, gives no end, and nothing follows
  it, not even the rest of a commit underway.
- **Faults.** `advance` runs inside the commit's publication: record the
  change and return, without awaiting or calling the Session (a Session call
  from there raises `ReentrantSessionCall`). An observer that raises, or
  whose returned awaitable raises, is reported as `listener_error`, detached
  and ended `listener_error`; the commit and the other observers go on. An
  `end` that raises is reported. A process-control exception fails the
  Session.
- **Cancellation.** A cancelled `cancel` view raises `WaitCancelled` when
  the line is granted or after the load; cancelling the task that awaits
  `aobserve_doc` before the attachment attaches nothing.
- **Memory.** The observed incarnation stays in the document cache
  ([retention](durable-document-history.md#document-cache-retention-de27e))
  until it retires or the observer detaches; a retired address pins
  nothing and keeps no value. A detached observer is referenced by nothing
  of the Session.
- **Reopen.** Observers do not survive the process. A Session over a
  reopened store starts its observers at the stored value.

Native differences: a `detach()` on another thread does not stop a call the
line thread already started (Pi is single-threaded); attachment
cancellation uses a `CancelView` instead of an aborted context.

## Document watches (DE28b)

```python
watch = await session.awatch_doc(PROGRESS, task_id=task_id)
if watch is not None:
    render(watch.value.thaw())

    async def listener(call, context):  # call: WatchValue, context: None
        render(call.value.thaw())

    watch.start(listener)
    ...
    watch.stop()
```

`Session.watch_doc(token, *, conversation_id=None, task_id=None,
key=OMITTED, cancel=None)` and `awatch_doc(...)` return a `Watch` (Pi
`DocumentWatch`) or `None` when no document is there; acquiring never
creates one. A watch is an observer of the address (above) with serialized,
folded delivery:

- **Value.** `value` is the committed value at acquisition until `start()`,
  then the last value delivered. Each value is an immutable `OwnedJson`.
- **Start.** `start(listener)` installs the only listener; it is never
  called inline, and a second or late `start()` raises `RuntimeError`.
  The listener is `listener(call, context)` (a coroutine function or a plain
  callable); `context` is always `None`. An async acquisition calls it on
  the acquiring event loop while that loop runs, a sync one (or one from a
  task's phase) on the private observer loop.
- **Serialized and folded.** One call runs at a time. What commits while a
  call runs, or before `start()`, waits and arrives folded in the next call:
  the newest value, the folded operations since the previous call and
  `retired=True` if any of them was a retirement. Sets of one field fold to
  the last set and appends join; past 10,000 pending operations the call is
  one root replacement `[["r", value]]`. A commit delivered alone arrives
  with the operations it published. Replaying every call's operations from
  the acquisition value gives every delivered value.
- **Following.** A watch follows its address as an observer does: a
  retirement folds in with the last value, a recreation arrives whole, a
  retirement and recreation in one commit are one call.
- **Ends.** `end` is `None` while the watch runs, then its `WatchEnd`;
  `wait_closed(timeout=None)` and `await await_closed()` wait for it.
  `stop()` ends it `stopped` (idempotent; it returns the first end). A
  cancelled `cancel` view ends it `aborted`; a cancellation before the
  attachment raises `WaitCancelled` and attaches nothing. A clean Session
  close ends it `ended` and a Session failure `failed` with the error,
  dropping what is pending. A listener that raises is reported as
  `listener_error` and ends that watch only. A call already running is
  never interrupted or joined.
- **Task documents.** The watch of a task document delivers the retirement
  of the commit that ends its task, then ends `ended` once that call
  returned. A watch never started keeps that retirement pending until the
  Session closes (`ended`) or fails (`failed`).
- **Memory.** A watch pins the incarnation it follows, like an observer. A
  stopped watch keeps only its last value: no Session, listener or pending
  operations.

`TaskRuntime.watch_doc(token, *, conversation_id=None, task_id=None,
key=OMITTED)` gives a task's phase the same watch, stopped when the
invocation ends; after that it raises `InvocationEnded`. Durable tools have
no tool execution API yet (open); hooks have no watch, as in Pi.

Native differences: Pi's `closed` promise is `end`, `wait_closed()` and
`await_closed()`; `stop()` returns the end instead of a promise. Durable
never sends a recoverable `failed` call, so Chord's `fail()` is not ported.

## Conversation views (DE28c)

```python
class Transcript:
    def advance(self, call, context):  # call: ViewValue, context: None
        render(call.value)

    def end(self, end):  # end: WatchEnd
        ...

observation = session.observe_conversation(
    conversation_id, Transcript(), window=ConversationWindow(min=20)
)
render(observation.value)
...
observation.detach()
```

`Session.observe_conversation(conversation_id, observer, *, window=None,
cancel=None)` and `aobserve_conversation(...)` attach a synchronous observer
to a conversation's view and return a `ConversationObservation` with the
first `value` and `detach()`. A conversation that does not exist raises
`ValueError`; bounds that are not integers, or a `max` below `min`, raise
`ValueError` before the line.

- **The view.** A `ConversationView` is an immutable revision:
  `conversation` (the record), `entries` (a window over the fork-aware
  transcript in entry ID order; a fork shows its inherited entries, and head
  markers such as summaries sit where they were written), `before` (the ID
  of the entry just before the window, `None` when the window starts the
  transcript) and `docs` (the built-in documents `pi.agent`, `pipy.live`,
  `pi.inbox`, `pi.provider` and `pi.usage` that exist, keyed by kind, as
  `OwnedJson`). `pipy.live` holds the run failure and the
  [compaction status](durable-compaction.md#observation-de29g) where Pi
  mounts `pi.live` (DE29g). `thaw()` gives the plain tree the operations
  apply to.
- **The window.** `ConversationWindow(from_=None, min=None, max=None)`:
  the window starts with the newest `min` entries (default 50), takes
  appends, and once it would hold more than `max` (default `2 * min`) drops
  its oldest in one splice down to `min`. With `from_` it starts at that
  entry ID instead when at most `max` entries are at or after it; a `from_`
  past the newest entry starts empty with `before` the newest entry.
  `from_` selects only the first value: every later append is taken.
- **One mount.** The Session keeps at most one mount per conversation,
  built on the line by its first observer and dropped with its last. Its
  documents are shared between observers and revisions; each observer has
  its own window.
- **When and what.** As for document observers: atomic on the line, a
  stored commit at its publication, a deferred one when memory adopts it.
  A commit that appends entries of the conversation or changes a mounted
  document gives every observer one call `ViewValue(value, ops, retired=False)`
  whose operations turn its previous revision into the next: the document's
  own operations under `["docs", kind]`, a retirement as a delete of the
  kind, another incarnation or definition version as a set of the whole
  value, then the appended entries as one splice at the end and, past `max`,
  a splice dropping the oldest and a set of `before`. A commit that touches
  nothing mounted gives nothing; unchanged parts keep their identity.
  Another conversation's entries, a parent's later entries and keyed or
  other documents are not shown.
- **Ends, faults, cancellation.** As for document observers: `failed`
  with `RuntimeError("session closed")` at close, `failed` with the error
  that failed the Session, `listener_error` for a fault (reported, detached,
  the others go on); a cancelled `cancel` view raises `WaitCancelled` and
  attaches nothing. `detach()` is idempotent and nothing follows it.
- **Reopen.** Views do not survive the process; a Session over a reopened
  store builds its mounts from the stored state.

Native differences: `pipy.live` stands where Pi mounts `pi.live`; it has
no `run` field, so Pi's `pi.live` run cases still wait (bridge U33); `from`
is spelled `from_`; Pi's `RangeError` is `ValueError`.

## Conversation watches and the client transcript (DE28d)

```python
transcript = ConversationTranscript(entry_loader(session, conversation_id))
watch = await session.awatch_conversation(
    conversation_id, window=ConversationWindow(min=20)
)
render(transcript.merge(watch.value))
watch.start(lambda call, context: render(transcript.merge(call.value)))
...
view = await transcript.fill_gap(gap)  # a gap item of view.items
view = await transcript.load_earlier()  # while items[0] is EARLIER
...
watch.stop()  # a drop; later, reconnect where the client left off:
resume = transcript.resume
watch = await session.awatch_conversation(
    conversation_id,
    window=dataclasses.replace(ConversationWindow(min=20), from_=resume.from_),
)
render(transcript.merge(watch.value))
```

`Session.watch_conversation(conversation_id, *, window=None, cancel=None)`
and `awatch_conversation(...)` return a `ConversationWatch`: the DE28b
`Watch` (`value`, `start`, `stop`, `end`, `wait_closed`, `await_closed`)
over a view observer of the conversation's mount. It is attached as an
observer is (atomic on the line, the same refusals), shares the mount with
the conversation's observers and other watches, and has its own window.

- **Delivery.** `value` is the window at acquisition until `start()`; then
  one listener call at a time, never inline, each a `ViewValue` whose
  operations turn the previous value given into the next. The commits made
  before `start()` or while a call runs arrive folded in the next call, and
  past 10,000 pending operations as one root replacement `[["r", value]]`
  by the newest window, so a replacement holds at most `max` entries, never
  the whole transcript. A deferred commit arrives when memory adopts it.
- **Ends.** `stopped` by `stop()`, `aborted` when the acquisition's
  `cancel` view is cancelled later, `ended` at a clean close, `failed` with
  the error that failed the Session, `listener_error` when the listener
  raises (reported; other watches and observers go on). The watch's end
  drops its observer, and the mount with its last one; a watch keeps no
  entry that left its window.

`ConversationTranscript(loader, *, page_size=50)` is what a client has of
one conversation: pure (no Session, no thread), owned by one event loop.

- **`merge(view)`** takes every value of a view (a watch's or an
  observer's) and returns a `TranscriptView` (`conversation`, `docs`,
  `items`). `items` is the whole transcript the client has, in entry ID
  order: `TranscriptEntry(entry)` items, a `TranscriptGap(after, up_to)`
  where a window did not continue the transcript (after a stall, an
  overflow or a reconnect: the entries strictly between are missing; one run
  of missing entries is one gap), and `EARLIER` first while older entries exist. Entries a window dropped stay;
  a merge that adds nothing returns the previous `items` (and the previous
  view when `docs` did not change either).
- **`load_earlier(cancel=None)`** and **`fill_gap(gap, cancel=None)`** load
  one page through the loader and return an `asyncio.Future` of the next
  view; concurrent calls (for one gap, also through a stale gap item that
  shrank since) share one load. A gap shrinks from its start while more
  than a page is missing. A failed load fails that future and the next
  call retries. Both need a running event loop; before the first merge they
  fail with `RuntimeError`.
- **`newest`** is the newest entry ID the transcript reaches; **`resume`**
  the window that continues it after a drop (`ConversationWindow(from_=
  newest + 1)`, an empty window for an empty transcript, `None` before a
  merge): a new watch with it returns only what was missed when that fits
  its `max`, otherwise its newest entries and a gap that `fill_gap` closes.
- **The loader** is `loader(query, limit, cancel)` with `query` a dict of
  `minEntryId`, `maxEntryId` and `order`; it returns a page (`items` in
  query order, `next` set when more follow) or an awaitable of one.
  `entry_loader(session, conversation_id)` reads a Session's committed
  entries on its line. A client keeps its transcript across a reconnect,
  also to a Session over the reopened store, and points its loader there.

Native differences: Pi's `Context` argument is the `CancelView` (passed to
the loader); Pi's promises are `asyncio.Future`s; `upTo` is spelled
`up_to`. The `pi.live` run cases wait for a native `pi.live` (bridge U33).

## The task graph view (DE28e)

```python
class Graph:
    def advance(self, call, context):  # call: TaskGraphValue, context: None
        render(call.value)

    def end(self, end):  # end: WatchEnd
        ...

observation = scheduler.observe_task_graph(Graph())
render(observation.value)
...
watch = await scheduler.awatch_task_graph()
watch.start(lambda call, context: render(call.value))
```

`TaskScheduler.observe_task_graph(observer, *, cancel=None)` and
`aobserve_task_graph(...)` attach a synchronous observer to the Session's
task graph and return a `TaskGraphObservation` (`value`, `detach()`);
`watch_task_graph(*, cancel=None)` and `awatch_task_graph(...)` return a
`TaskGraphWatch`, the DE28b `Watch` over a graph observer. The graph lives
on the scheduler because its `blocked` reasons follow the scheduler's
definitions (Pi's graph is the Harness's).

- **The graph.** A `TaskGraph` holds every live task (`pending`,
  `running`, `waiting`, `sleeping`, `completing`) in `tasks`, keyed by its
  decimal ID in ID order. A `TaskGraphNode` has `id`, `kind`,
  `conversation_id`, `owner` (the owner task, `None` for a
  conversation-owned task), `background`, `abort_requested`, `state` and
  `conversations` (the conversations the task owns, in ID order), and
  `blocked` when no definition can take the task: `missing_task`,
  `task_too_old` or `migration_failed`. A `TaskGraphState` is Pi's state
  without payloads: `status` and the checkpoint's `phase`, `on` and
  `policy` while `waiting`, `until` while `sleeping`, and only the held
  outcome's status (`outcome`) while `completing`. `thaw()` gives Pi's
  JSON shape (`conversationId`, `abortRequested`; `owner` and `blocked`
  only when set), which the operations apply to.
- **One mount.** The scheduler keeps at most one mount, built on the line by
  its first observer or watch from the stored live tasks and their owned
  conversations, and dropped with its last. Unchanged nodes are shared
  between revisions and observers.
- **When and what.** A stored commit at its publication, in the same
  publication as the conversation views (a held commit changes documents
  only, which the graph does not show). A commit that changes a node gives
  one call: `["s", ["tasks", id], node]` for a new or changed node,
  `["d", ["tasks", id]]` when the task ends, `["s", ["tasks", id,
  "conversations"], ids]` for conversations the commit created for a live
  owner. A commit that changes no node (a memo, an entry) gives nothing.
- **Blocked.** `blocked` is derived from the scheduler's definitions and
  its remembered failed migrations, as reservation decides: a running task,
  one holding its outcome and an explicitly abort-marked one are never
  blocked; a `restart` mark waits for its definition. A registry change,
  `install_definition`/`remove_definition` or a newly failed migration
  changes it without a commit: the graph derives every reason again on the
  line, outside any commit, and publishes the nodes that changed
  (`["s"|"d", ["tasks", id, "blocked"]]`).
- **Ends, faults, cancellation, reopen.** As for conversation views: an
  observer ends `failed` with `RuntimeError("session closed")` at close, a
  watch `ended`; both `failed` with the error that failed the Session;
  `listener_error` for a fault; a cancelled `cancel` view raises
  `WaitCancelled` and attaches nothing, a later one ends a watch `aborted`.
  A Session over a reopened store builds the graph from the stored tasks,
  after `open()` reconciled surviving `running` tasks to `pending`.

Native differences: the graph is the scheduler's, not a Harness's; a
checkpoint without a string `phase` shows `phase` `None`; native's built-in
kinds (`pi.generation`, `pi.tool`) migrate only through their own handlers,
so another stored version of one is `migration_failed`. Subagent routes
(DE31) add nothing here: a node lists the conversations its task owns,
whatever created them.

## Evidence and publication budgets (DE28f)

The pinned Pi 1.12.0 comparison phase for P28 is
`scripts/durable_reference/cases/watches-views.mts`, captured in
`tests/fixtures/durable/watches-views.expected.json` and compared by
`tests/durable/test_watches_views_comparison.py` on Memory, SQLite and a
reopened SQLite file: a document observer, a folded document watch, a
windowed conversation view and the task graph give Pi's calls and ends.
Declared differences: native mounts no `pi.live` (the scenario's stand-in
is not a mounted kind; native mounts `pipy.live` since DE29g, which the
scenario does not create) and its `pi.usage` carries a `settlements`
ledger. Pi's `pi.live` run cases wait for a native `run` status (U33).

The DE09 completed projection ends as a DE28 watch does for the reasons
they share (`stopped`, `ended`, `failed`, `aborted`, `listener_error`), with
payload-free ends; `capture_error` and `loop_closed` stay its own.

Publication filters read `StorageWrite.head` (table, record, conversation,
terminal task state, owner task), which a write derives once when it is
made, and thaw only the records they use. A watcher adds a constant to a
publication, not a share of its size: counted on the publishing thread, a
publication on another conversation costs each of 16 completed projections,
document observers and view observers at most 64 thawed tokens, and one on
the watched conversation costs the view mount its new entry once. The
supported load is DE45g's (below). Reproduce the Pi
capture from the pipy root, with `snapshot` the verified Pi 1.12.0 snapshot
([reference runner](durable-reference.md#reproduction)):

```sh
cp scripts/durable_reference/cases/watches-views.mts "$snapshot/"
(cd "$snapshot" && node --import ./packages/coding-agent/src/experimental/source-resolver.ts \
  watches-views.mts) > "$snapshot/watches-views.json"
diff -u tests/fixtures/durable/watches-views.expected.json "$snapshot/watches-views.json"
```

### Supported load (DE45g)

The default supported load is 16 watchers on one conversation (completed
projections, document observers and conversation views, plus a task-graph
observer) and 16 MiB of history per conversation. pipy enforces no limit
on watchers or stored history: beyond the supported load it keeps working,
but the budgets below are not promised. History is never dropped to stay
within a limit. A store write either lands whole or fails explicitly, and
a watch that cannot capture its snapshot ends with `capture_error`. An
answer has no length cap, as in Pi: a generation streaming more than
262,144 characters completes with the whole answer (DE45g3 closed
DE45g-F3, where it faulted).

DE45g measured the supported load on studio (M4 Max, Python 3.15.3,
SQLite 3.55.0) under a 1-minute load of 11 to 16 (the latest recording per
backend). The times
are single observations under that load, neither baselines nor bounds;
the timed publication is one entry on the watched conversation plus an
update of its observed document:

| Measure (16 watchers) | 1 MiB history | 16 MiB history |
| --- | --- | --- |
| history reads on the publishing thread | 1 line (`conversation`) | 1 line (`conversation`) |
| entries kept | 17 of 17 | 257 of 257 |
| watchers that received the publication, each kind | 16 of 16 | 16 of 16 |
| mounting all watchers, Memory / SQLite | 2.9 s / 5.1 s | 43.6 s / 75.0 s |
| the publication, Memory / SQLite | 0.001 s / 0.008 s | 0.001 s / 4.68 s |
| process peak RSS (both sizes), Memory / SQLite | | 3.57 GB / 4.05 GB |

Thawed tokens stay at DE28f's counts (at most 64 per watcher for a
publication on another conversation, the new entry once on the watched
one), and no watcher ended before it was stopped. Mounting grows with
the history because each watcher captures its own snapshot. The timed
publication starts after every mount has its first capture and spans the
commit and the store-line barrier after it. At 16 MiB on SQLite it
varied from 0.006 s to 9.19 s over three recordings; the cause was not
isolated.

On atlas (M5 Max; a quiet host, 1-minute load at most 0.9 to 1.2 at the
start), DE45q measured the same 16-watcher publication with eight timed
publications per sample: medians of five samples on build `4a9fc012`
(Python 3.15.3, SQLite 3.55.0) at 1 and 4 MiB. DE45q6 (2026-12-16/17,
build `b2e56443`, whose `src` main still carries; Python 3.15.2, SQLite
3.53.1, macOS 27.3) measured the 16 MiB cells: Memory is the deciding
repeat set of five, SQLite the first set of five:

| Measure (16 watchers, atlas) | 1 MiB | 4 MiB | 16 MiB |
| --- | --- | --- | --- |
| commit p95, Memory / SQLite | 3.5 ms / 10.3 ms | 3.9 ms / 9.5 ms | 4.8 ms / 12.4 ms |
| delivery to every watcher, Memory / SQLite | 2.1 s / 3.6 s | 8.6 s / 14.3 s | 34.4 s / 58.1 s |
| mounting all watchers, Memory / SQLite | 2.1 s / 3.7 s | 8.2 s / 13.9 s | 32.3 s / 55.0 s |
| process peak RSS, Memory / SQLite | 0.31 GB / 0.34 GB | 0.93 GB / 1.07 GB | 3.48 GB / 3.99 GB |

Delivery grows with the history because each completed projection
rescans the watched conversation's transcript for a publication. These
are the supported load's per-host values, not bounds. The 1.25x budget
against the pre-switch build holds at every size: at 16 MiB the commit
p95 is 1.24x on Memory (4.84 ms against 3.90 ms; the first set of five
was 1.29x, so the paired repeat decided) and 1.12x on SQLite (12.39 ms
against 11.02 ms), peak RSS 1.00x on both. The
[DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45g-budgets-and-acceptance)
has every cell, and the [reference](durable-reference.md#budgets-and-acceptance-de45g)
the commands.
