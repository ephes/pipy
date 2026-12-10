# DE28 — convergent views, watches and the task graph

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
spec §9 (Document observation and Chord: §9.1 watches and observers, §9.2
`watchDoc`, §9.3 conversation view and `ConversationTranscript`, §9.4 task
graph view) and §4/§4.1 (publication of stored and held commits); code
`session/session.ts` (`watchDoc`, `observeDoc`, `#observeDocument`,
`#attachDocument`, `followCommits`, `#hold`, `#publish`),
`harness/{view,task-graph,transcript}.ts` and Chord's `WatchHandle` and
`PendingOps`. Tests: `session-observers`, `session-watches`,
`session-deferred-commits` ("publications"), `session-document-retention`
(watch pins), `harness-observers`, `harness-view`, `harness-view-run`,
`harness-task-graph`, `conversation-transcript`.
Plan row
[DE28 / DE27](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
bridge rows U25–U32, parity rows P28 and P29, which stay OPEN until the
pinned comparison closes them. Docs: [Watches and views](../durable-watches.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What main already has

- Every stored commit is published on the Session line after adoption
  (`session_core.py` `_publish`): internal followers (`_follow_commits`)
  first, then host commit observers (`observe_commits`, R15-4) with the
  tagged `listener_error`/`failed` ends. Document changes carry the adopted
  `OwnedJson` value shared with snapshots and their exact operations
  (`tx.py` `DocumentChanged`, `DocumentRetired`, `DocumentCopied`).
- Deferred commits (DE26, `CommitPersistence`) are adopted in memory and
  queued per incarnation; host commit observers see what Storage got, when it
  got it. Nothing follows a held commit in memory: "Watches and views, which
  would see it in Pi, belong to DE28" ([deferred
  progress](../durable-deferred-progress.md)).
- The bounded document cache (DE27e) has an attach pin per incarnation
  (`DocumentRetention.attach`), "an internal hook for the DE28 watches".
- The DE09 completed projection (`completed_projection.py`) is a bounded
  conversation follower with its own end reasons (`ended`, `failed`,
  `aborted`, `stopped`, `listener_error`, native `capture_error` and
  `loop_closed`). It is not the Pi conversation view and has no window,
  document mount or folding.
- Not on main before DE28: document observers and watches, Chord's
  pending-operation folding, the conversation view and its window, the
  conversation watch, the client transcript, the task graph view, and any
  publication of a held commit.

| Slice | Scope | Status |
| --- | --- | --- |
| DE28a | Session document observers: `observe_doc`/`aobserve_doc` attach a synchronous observer atomically on the line; it follows its address through stored commits at publication and held commits when memory adopts them; retirement, recreation, version replacement, the task-document `ended`, close/failure ends, contained observer faults; the observed incarnation is pinned through the DE27e attach hook. | Implemented |
| DE28b | Document watches: `watch_doc`/`awatch_doc` over a DE28a observer, `WatchHandle` (`value`, `start`, `stop`, `closed`), one serialized listener, Chord `PendingOps` folding with the 10,000-operation root replacement, retirement folding, the five tagged ends and the task-document last call; `TaskRuntime` access for tasks, hooks and tools (§9.2). | Implemented |
| DE28c | Conversation view mount and `observe_conversation`: one mount per conversation built on the line, `ConversationView` (`conversation`, `entries`, `before`, `docs`), `ConversationWindow` (`from`, `min`, `max`), per-observer entry splices, mounted document operations, held commits, the mount dropped with its last observer. | Implemented |
| DE28d | Conversation watch and `ConversationTranscript`: `watch_conversation` through the DE28b watch with the window-bounded overflow replacement; the pure client transcript (`merge`, `load_earlier`, `fill_gap`, `newest`, `resume`) over an entry loader. | Implemented |
| DE28e | Task graph view: `observe_task_graph`/`watch_task_graph`, nodes of every live task with Pi's states, owner edges and owned conversations, `blocked` derived from the registry and refreshed outside any commit on a registry change or failed migration, one mount advancing with the conversation views. | Implemented |
| DE28f | Evidence and budgets: the pinned Pi comparison phase for P28 (observer, watch, view and graph traces), DE09 projection lifecycle on the DE28 ends, publication cost budgets for W watches and H publication bytes (the DE09 cost debt), the `pi.live` run cases once a native `pi.live` exists. | Implemented (the `pi.live` run cases wait for a native `pi.live`, U33) |

Order: DE28a first (every watch, view and graph is built on an observer, and
DE28a carries the held-commit publication every later slice needs). DE28b
before DE28c/d (the conversation watch is the serialized watch over the
view). DE28c before DE28d. DE28e after DE28c (a commit that touches a view
and the graph advances both in one step). DE28f last.

Each slice fits about three hours; DE28c is the largest and may split its
window bounds (c1) from the document mount (c2) if review grows it.

### Items earlier slices deferred to DE28

| Deferred item | From | Taken by |
| --- | --- | --- |
| Publication of held commits to watches and views (Pi §4.1: "memory adopts it, before it is stored") | DE26, [deferred progress](../durable-deferred-progress.md) | DE28a for document observers, so every later watch and view inherits it; DE28c for the conversation mount. |
| The DE27e attach pin becoming real watches ("an internal hook for the DE28 watches") | DE27e | DE28a: every observer pins its incarnation through `DocumentRetention.attach` and moves the pin with its address. |
| Stronger abandoned-observer lifecycle for the completed projection | DE09, [completed projection](../durable-completed-projection.md) | DE28f maps the projection onto the DE28 ends where it can; the projection stays a bounded native adapter. |
| Publication cost debt (O(W×H) thaws per publication) | DE09/DE27 | DE28f measures W document watches and views against declared history-byte workloads; DE45 enforces defaults. |
| Exposed task ownership and graph semantics against the pinned reference | DE15, [tools](../durable-tools.md#logical-round-and-graph-boundary) | DE28e for the live graph; DE31 for subagent routes. |
| Tree and fork in the TUI, held partials on screen | DE42, [TUI](../durable-tui.md) | Not DE28: DE28c/d provide the view and transcript; DE42 renders them. |

### Overlaps with DE31 and DE43

- **DE31 (subagents, P29, P32).** DE28e builds the graph from the live
  tasks and the conversations their records own today (ordinary owned
  tasks and conversations). DE31 takes subagent routes (foreground and
  background owners of a child conversation, completed children that stay
  queryable), Pi's forgotten task-chain index and its scoped idle checks
  (already left to DE31 by DE27f). DE28e adds nothing DE31 must undo: a node
  lists the conversations its task record owns, whatever created them.
- **DE43 (ordinary JSON/RPC and the synchronous SDK).** DE28 delivers the
  Session and scheduler APIs, sync and async spellings. Exposing watches
  through the product SDKs, the RPC framing and the read-only viewer (a
  lease-free reader without a Session) is DE43's; RPC events stay
  projections of committed facts (DE43b) until DE43 switches them to the
  view. DE28 changes no product, RPC or TUI default.
- DE30 owns tree and fork semantics; the DE28c view shows head markers in
  place and derives no active transcript, so nothing there depends on DE30.

## DE28a — Session document observers

Pi `Session.observeDoc()` (§9.1 "Observers") and the observer half of
`#observeDocument`, `#attachDocument` and `#hold`. The registry lives in
`document_observers.py` (`DocumentObserving`, the Session's base, and
`_Observers`); `session_core.py` only names the base class and calls
`_publish_held` when memory adopts a held commit.

### Acceptance

`tests/durable/test_document_observers.py` over Memory, SQLite and the
reopening SQLite backend (closed and reopened after every commit), sync and
async, ported from Pi `session-observers.test.ts`,
`session-deferred-commits.test.ts` ("publications"),
`session-document-retention.test.ts` (watch pins) and
`harness-observers.test.ts` (task documents):

- **Absent** ("returns undefined for an absent address and attaches
  nothing"): `None`, no pin, no call after a later commit; acquisition never
  creates the document.
- **Stored commits** ("starts at the committed value and advances at the
  publication of each stored commit with its ops"): `value` is the committed
  revision (the cached `OwnedJson`); each later commit gives one call
  `WatchValue(value, ops, retired=False)` with the commit's exact operations,
  before host commit observers see the commit.
- **Held commits** ("advances when memory adopts a held commit, before
  anything is stored", "show every held commit to watches and the Session's
  own observers, once"): a deferred commit advances the observer with its
  own operations and stores nothing; the later store (a reading commit, the
  deadline, close) gives the observer nothing more; a storing commit that
  also stores held changes gives it the commit's own operations only, while
  host commit observers get what Storage got.
- **Address following** ("follows a conversation document's address: a
  retirement with the last value, then the new incarnation", "reports a
  change and a retirement in one commit as the retirement"): a retirement
  gives `retired=True` with the last value given (the same object) and no
  operations; a new incarnation at the address gives `[["r", value]]`; a
  retirement and a recreation in one commit give two calls; another
  conversation, family key or kind gives nothing. A new attachment to the
  retired address finds nothing.
- **Versions** (Pi `#observeDocument`): a change written by a token of
  another version replaces the value whole; a migration-only base (no
  operations) gives nothing.
- **Detach** ("gets nothing after detach, which is idempotent and unpins the
  document", "gets nothing more of the commit once it throws on the
  retirement / detaches in the retirement call / another observer's call
  detached it first, and pins nothing"): no call and no end after detach,
  nothing more of the commit underway, and no pin left for a recreation.
- **Ends** ("ends once when the Session closes", "ends each close's
  observers with an error of that close", "ends with the error that failed
  the Session"): close ends every observer once, at its seal, `failed` with a
  fresh `RuntimeError("session closed")`; a Session failure ends it `failed`
  with that error; no call follows.
- **Faults** ("reports a throwing observer, detaches it and ends it with the
  error; the commit and other observers go on", "reports an observer whose
  call returns a rejected promise"): reported as `listener_error`, detached,
  ended `listener_error` with the error, the Session healthy; an awaitable
  that raises does the same once it settles. An `end` that raises is
  reported. A process-control exception fails the Session and propagates.
- **Atomic attachment** ("attaches atomically on the line: a commit queued
  before the attachment is in its value", "rejects an attachment whose
  context is cancelled, and attaches nothing"): a commit holding the line
  when the attachment is requested is in its value and gives no call; a
  cancelled `CancelView` (and, async, a cancelled task) attaches nothing.
- **Refusals** ("rejects, never throws, on a closed Session or a missing
  scope ID"): a missing scope ID raises `TypeError` before the line; a closed
  Session raises `SessionClosedError`, a failed one `SessionFailed`.
- **Task documents** ("an observer gets the retirement, then its end, at the
  publication of the commit that ends the task"): the commit that makes the
  task terminal gives the retirement call, then the end `ended`, and nothing
  more; the address reads absent afterwards.
- **Pins** (DE27e "never evicts a document a watch observes", "pins only what
  is at the address a watch follows"): with retention `0` an observed
  document stays cached until its observer detaches; while the address is
  retired nothing is pinned; a recreation is pinned while observed.
- **No retention** ("keeps no detached observer alive", "keeps no value of a
  document retired for good, while still attached"): after detach the
  Session holds no reference to the observer; after a retirement and an
  unload the Session holds no reference to the last value.
- **Cross-thread detach** (native): a `detach()` on another thread between
  the dispatch's check and the change gives no call, no pin and no failure.
- **Reopen**: an observer attached to a Session over a reopened SQLite file
  starts at the stored value.
- **SIGKILL** (SQLite, a Session in a child process, the hook blocks after
  the kill): an observer saw a held commit, and the store at its deadline is
  cut before or after `COMMIT`; the reopened Session's observer starts at
  the stored value: without the held text before `COMMIT`, with it after.
  An immediate commit cut before or after `COMMIT` gives the observer no
  call: observers see a stored commit only at its publication.

Without the change every case fails (`observe_doc` is missing).

### Decisions (native, recorded here)

- **Spelling.** `Session.observe_doc(raw, observer, *, conversation_id=None,
  task_id=None, key=OMITTED, cancel=None)` and `aobserve_doc(...)` with the
  same arguments, returning a `DocumentObservation` (`value`, `detach()`) or
  `None`. The observer has `advance(call, context)` and `end(end)`. A call is
  `WatchValue(value, ops, retired)` with `kind == "value"` (Durable sends no
  `failed` call); an end is `WatchEnd(kind, error)` with Pi's five kinds,
  defined here for DE28b. `value` and `ops` are `OwnedJson`.
- **Context.** Native commit contexts carry only cancellation, which Pi
  says observers and watches must not inherit, so `context` is always
  `None`. Attachment cancellation is the `cancel` view (sync and async) and,
  async, cancelling the awaiting task: checked when the line is granted and
  after the load; a cancelled view raises `WaitCancelled` and attaches
  nothing. The attachment itself runs without a suspension point, so a task
  cancellation either precedes it or reaches the caller after it returned.
- **One follower per Session.** The registry subscribes once to
  `_follow_commits` and `subscribe_close` and calls observers in attachment
  order, each over the commit's changes in order (Pi's order: each observer
  is its own follower). A document change's record and address are read once
  per publication, not per observer; terminal task writes are read only when
  a task-document observer is attached.
- **Held commits.** `_hold` calls `_publish_held` with the commit's own
  `DocumentChanged` after adoption, the hold record and the timer, as Pi's
  `#hold` publishes `{ kind: "memory" }` after arming. Internal followers and
  host commit observers still see nothing of a held commit: native internal
  followers have no `memory` publication kind, and none of them needs one
  until DE28c.
- **Threads.** Publications run on the line; `detach()` may run on any
  thread. The registry lock guards membership, pins and each observer's
  state transition (incarnation, value, version), so a `detach()` on another
  thread either precedes a change (no call, no pin) or follows it; once it
  returns no call starts. A call already running on the line thread
  completes (review round 1: an unlocked transition could fail the Session).
- **Awaitables.** An `advance` or `end` that returns an awaitable is run as
  host observers' are (`session_core._observe_awaitable`: its own loop, the
  attaching loop, or the private observer loop); a rejection is a fault.
- **The DE27e pin.** Each observer holds `DocumentRetention.attach` for its
  incarnation, released at a retirement, at detach and at the task end, and
  taken for a recreation; a release counts once.
- **Line budget.** `session_core.py` and `scheduler.py` stay strictly below
  2,452 lines: the observer code is in `document_observers.py`, a slotted base
  class of `Session`.

## DE28b — document watches

Acceptance: `tests/durable/test_document_watches.py` over Memory, SQLite and
reopen, ported from Pi `session-watches.test.ts` and the watch cases of
`harness-observers.test.ts`: acquisition never creates; the acquisition
value until `start()`, then one call with the commits since; serialized
callbacks folding the commits made while one runs (never the in-flight
frame); 101 commits of one field fold to one set; past 10,000 pending
operations one root replacement; a retirement folded into the pending call
with the last value; structural no-op commits delivered; earlier revisions
stable; a change and a retirement in one commit reported as the retirement;
retirement and recreation in one commit in one call; close discards a
retirement buffered before start or behind an in-flight callback; idempotent
`stop`, a repeated or late `start` refused; cancelled acquisition registers
nothing; later cancellation stops future delivery without aborting an
in-flight callback; close stops without joining it; listener failure ends
only that watch; migration hydrated without writing; every delivered batch
replays from the acquisition value; delivery continues after
`unload_documents()`; a newer-version recreation; no earlier incarnation, no
Session and no listener kept after stop; a task document's watch delivers
the retirement of its task's terminal commit and then ends `ended`, ends with
the Session if never started, and fails with the Session before a pending
retirement call. SIGKILL: none beyond DE28a (a watch adds no persistence).

Implemented in `tests/durable/test_document_watches.py` (Memory, SQLite and
reopen, sync and async; pure `PendingOps` cases; `TaskRuntime.watch_doc`
over Memory and SQLite). Without the change the file fails at import
(`pending_ops`, `watch_doc` missing). Not ported: Pi's "preserves commit
Context values" (native commit contexts carry no values; the listener's
`context` is `None`, asserted on every call), the structural-sharing half of
"keeps earlier immutable revisions stable" (`OwnedJson` shares no subtrees)
and the GC check of "keeps no earlier incarnation alive" (`OwnedJson` takes
no weak reference; DE28a checks the follower keeps no retired value).

### Decisions (native, recorded here)

- **Modules.** `pending_ops.py` is Chord's `PendingOps`, pure, for DE28d's
  conversation watch too. `watches.py` is Chord's `Watch` lifecycle, generic
  over `OwnedJson` values, for the DE28c–e watches. `document_watches.py`
  holds `DocumentWatching` (the `Session` base that adds `watch_doc` and
  `awatch_doc`; `DocumentObserving` stays its base) and `TaskWatching` (the
  `TaskRuntime` base). `session_core.py` and `scheduler.py` keep 2,451 lines:
  each changed its base class, `scheduler.py` its `_end` body for one import.
- **Over DE28a.** A watch is a DE28a follower whose observer feeds the watch
  (`_WatchFeed`), so atomic attachment, held commits, address following,
  pins and cross-thread detach are DE28a's. A follower marked `watch` differs
  in two places, as in Pi `#observeDocument`: at its task's end it drops its
  pin and its commit following and calls `end_after_delivery()`, staying
  registered for the close; at close it ends `ended` (clean) or `failed`
  with the failure, where an observer ends `failed` "session closed".
- **Listener and loop.** `listener(call, context)` may return an awaitable,
  awaited before the next call; `context` is always `None`. Calls run on the
  acquiring event loop while it runs (`awatch_doc`), else on the private
  observer loop (`watch_doc`, or an acquisition from a task's phase loop,
  which close joins), through `session_core._observe_awaitable`. The source
  feeds the watch on the line thread; a lock guards the watch's state, and a
  delivery clears `running` in the same locked step that finds nothing
  pending, so a frame arriving then schedules the next delivery.
- **Pi `closed` and `stop()`.** `end` (`None` while open), `wait_closed()`
  and `await_closed()` (shielded: cancelling the wait ends nothing), as the
  Session spells `closed`. Termination is synchronous, so `stop()` returns
  the end at once (the first one if it had ended).
- **Cancellation.** The acquisition's `CancelView` is checked as DE28a's,
  and the watch subscribes to its latch (`CancelLatch._on_cancel`, a
  one-shot callback list) to end `aborted` later; termination unsubscribes.
- **No `failed` call.** Durable never sends one, so Chord's `fail()` and the
  recoverable-failure state are not ported; DE28c–e add them if a view
  needs them.
- **Task access.** `TaskRuntime.watch_doc` checks the invocation, acquires
  through `awatch_doc` and registers the watch under the invocation; the
  scheduler's `_end` (`end_invocation`) marks the invocation ended and stops
  its watches (Pi `#end`), and a watch acquired while the invocation ended
  is stopped and raises `InvocationEnded`. The registry is a module dict
  keyed by the invocation, emptied when the invocation ends or its watch
  stops. Pi's `HookApi` has no `watchDoc`, so hooks get none; durable tools
  have no tool execution API on main yet; `watch_doc` joins it with
  the rest of Pi's `ToolExecutionApi` (open, with the tool adapters).

## DE28c — conversation view mount

Acceptance: `tests/durable/test_conversation_view.py` over Memory, SQLite and
reopen, ported from Pi `harness-view.test.ts` and `harness-observers.test.ts`
(view half): the newest `min` entries and the built-in documents at
attachment; one call per touching commit whose operations rebuild every
revision; unchanged parts shared and untouched commits skipped; head markers
in place; a fork's inherited entries and only the fork's own commits; a
retired document unmounted and its recreation mounted whole; independent
observers sharing one mount, remounted after the last detaches; close and
cancelled acquisition; one call for a commit that appends entries and edits
a document; window bounds (`min`, `max`, `from`, `before`, a commit
appending more than `max`, a `from` past the newest entry, invalid bounds
refused with `ValueError`); each observer's own window over one mount; held
commits advance the mount. The `pi.live` run cases of
`harness-view-run.test.ts` wait for a native `pi.live` document (none exists,
bridge U33) and move to DE28f or the slice that adds it.

Implemented in `tests/durable/test_conversation_view.py` (Memory, SQLite and
reopen, sync and async; a reopened SQLite file; SIGKILL cuts in a child
process: a held `pi.inbox` change the view saw, with the store at its
deadline cut before or after `COMMIT`, and an immediate entry append cut
before or after `COMMIT`, which the view never saw; the reopened view starts
at what Storage has). Pi's cases go through `conversation.watch()`; the watch
is DE28d, so they run through the observer it is built on, one call per
touching commit, which is what a watch that keeps up delivers. Without the
change the file fails at import (`conversation_views` missing). Not ported
here: the folding cases ("folds undelivered commits", "bounds an overflow
replacement by `max`", "lets a long-lived watch drop the entries") and the
watch's own ends (`ended` at close, `stop()`), which are DE28d's; close,
failure and cancelled acquisition run here for the observer. The `pi.live`
cases wait as above.

### Decisions (native, recorded here)

- **Module and spelling.** `conversation_views.py` holds
  `ConversationViewing`, a slotted `Session` base between
  `DocumentWatching` and `Session`, so `session_core.py` keeps 2,451 lines
  (one import and the base class changed). `Session.observe_conversation(
  conversation_id, observer, *, window=None, cancel=None)` and
  `aobserve_conversation(...)` return a `ConversationObservation` (`value`,
  `detach()`); the observer has `advance(call, context)` and `end(end)` with
  DE28a's `WatchEnd`. The mounts are Session-level, keyed by conversation;
  no scheduler is needed.
- **Value type.** `ConversationView` is a frozen record (`conversation`: the
  `ConversationRecord` read at mount; `entries`: a tuple of `EntryRecord`;
  `before`: an entry ID or `None`; `docs`: a read-only mapping kind →
  `OwnedJson`) with `thaw()` giving the JSON tree the operations apply to
  (`before` only when set, as Pi). Records and document values are shared,
  not copied, so unchanged parts keep their identity across revisions and
  observers, which an `OwnedJson` view could not. A call is
  `ViewValue(value, ops, retired=False)`; `ops` is `OwnedJson`. DE28d's watch
  reaches the value through `thaw()` for its root replacement.
- **Window.** `ConversationWindow(from_, min, max)` (`from` is a Python
  keyword). Bounds are checked before the line; a bound that is not an
  integer (`bool` included), `min < 1`, `max < min` or `from_ < 1` raises
  `ValueError` (Pi `RangeError`); a window of another type raises
  `TypeError`. Entries are read on the line with bounded `scan_entries`
  pages (256), fork-aware as the backends scan them.
- **Documents.** `docs` holds whichever of `pi.agent`, `pi.inbox`,
  `pi.provider` and `pi.usage` exist, in Pi's order (native has no
  `pi.live`); keyed documents and other kinds are not mounted. The mount
  loads them through the document cache without creating them and keeps the
  values itself, so it takes no DE27e pin. Document operations are derived
  from the commit's `DocumentChanged`/`DocumentRetired` (not by applying
  them): the mounted value is the adopted `OwnedJson`.
- **Held commits.** `ConversationViewing._publish_held` calls DE28a's first
  (document observers), then advances the mounts with the held commit's
  own changes; a later store gives nothing (internal followers see only a
  commit's own changes). A fault there fails the Session, as DE28a's.
- **Threads.** Publications run on the line; `detach()` may run on any
  thread. The registry lock guards the mount table, each mount's observer
  set and each window's transition (its value), so a `detach()` on another
  thread either precedes a call (none is made) or follows the transition.
  A mount's documents and incarnations change only on the line. A mount
  dropped by a detach while an attachment holds the line is registered
  again by that attachment: no commit ran in between.
- **Conversation record.** `conversation` is the record read when the mount
  is built and stays that object, as in Pi; a missing conversation raises
  `ValueError("Conversation N does not exist")` on the line.

## DE28d — conversation watch and client transcript

Acceptance: `tests/durable/test_conversation_transcript.py` (pure, ported
from Pi `conversation-transcript.test.ts`, every case) and conversation watch
cases over Memory, SQLite and reopen (folded undelivered commits, an overflow
replacement bounded by `max`, a long-lived watch dropping entries that left
its window, reconnect with `resume` after a reopen showing a gap that
`fill_gap` closes).

Implemented in `tests/durable/test_conversation_transcript.py` (pure, every
case of Pi's two pure `describe` blocks, plus native spelling: page-size
refusal, the `CancelView` passed to the loader, a loader returning its page
directly, entries a window repeats in other record objects) and
`tests/durable/test_conversation_watch.py` (Memory, SQLite and reopen, sync
and async): 101 folded commits in one call that replays from the acquisition
value and equals the committed newest 50; serialized calls never folding the
frame in flight; past 10,000 pending operations one `[["r", value]]` with at
most `max` entries (101 entry commits, then three inbox commits of 4,000
object sets each, on every backend; until 2026-12-08 6,000 entry commits over
Memory only, which raced the 60 s async bound on a loaded machine, because
Memory then rebuilt its indexes every commit; [DE-memidx](2026-12-09-durable-memidx.md)
makes that incremental); a long-lived
watch keeps no entry that left its window (`gc.get_referrers`; `EntryRecord`
takes no weak reference); the mount shared with observers and other watches,
dropped with the last; held commits; refusals; ends `ended` at close (also
never started, and without joining a running call), `failed` with the
Session's failure, `listener_error` for its listener only, `aborted` by a
later cancellation, nothing registered by a cancelled acquisition; a stopped
watch keeps no Session or listener; Pi's transcript walkthrough over a
Session (keep-up, drop, `resume`, `fill_gap`, `load_earlier`, a short drop
without a gap); a client that falls behind its window gets a gap that
`fill_gap` closes; a reconnect to a Session over the reopened SQLite file
with a gap that `fill_gap` closes; SIGKILL before or after the `COMMIT` of an
entry append after the watch delivered a stored one: the watch saw nothing of
the cut commit, and the transcript resumed over the reopened file gets the
entry exactly when it was stored, with no gap. Without the change both files
fail at import (`conversation_transcript` missing).

### Decisions (native, recorded here)

- **Modules and spelling.** `conversation_watches.py` holds
  `ConversationWatching`, a slotted `Session` base between
  `ConversationViewing` and `Session` (`session_core.py` keeps 2,451 lines:
  one import and the base class changed). `Session.watch_conversation(
  conversation_id, *, window=None, cancel=None)` and `awatch_conversation`
  return a `ConversationWatch`; Pi's `Conversation.watch(context, window)`
  has no native `Conversation` handle, so the Session carries it, as
  `observe_conversation`. `conversation_transcript.py` holds the pure
  transcript and `entry_loader`.
- **The watch.** DE28b's `Watch` is now generic over its value and call
  (`Watch[V, C]`, built with a call factory): `DocumentWatch` is
  `Watch[OwnedJson, WatchValue]`, `ConversationWatch`
  `Watch[ConversationView, ViewValue]`. The root replacement is
  `[["r", value.thaw()]]` of the newest window, which is what bounds it by
  `max` (Pi's watch holds the newest value too); no separate bound exists.
  A view observer `_ViewFeed` feeds the watch, as DE28b's `_WatchFeed`.
- **Feeds and a close during acquisition** (review round 1). The watch's
  feed (`watches.WatchFeed`, also DE28b's document feed now) is registered
  on the line before the watch exists, and a close may begin on another
  thread in that gap; the feed keeps an end that arrives before `bind()` and
  ends the watch with it when bound, so the acquisition returns a watch
  ended `ended` (or `failed`) instead of one that never ends.
- **Close ends.** The mount's close ends an observer that declares
  `ends_ended_at_close` (the watch's feed) `ended` on a clean close, as Pi
  `closeEnds` gives a `Watch`; a failure ends both `failed` with its error.
- **Transcript async shape.** One event loop owns a transcript; `merge` is
  synchronous; `load_earlier(cancel=None)` and `fill_gap(gap, cancel=None)`
  return the shared `asyncio.Future` of their load (identity as Pi's shared
  promise) and need a running loop; before the first merge they return a
  failed future (`RuntimeError`, Pi's rejection). A loader that raises
  before returning an awaitable runs inside the shared task, so it fails
  the future and the next call retries (Pi: "even its synchronous throw
  settles a promise that is already shared").
- **Loader.** `loader(query, limit, cancel)`: `query` is the `EntryQuery`
  tree without `conversationId` (`minEntryId`, `maxEntryId`, `order`),
  `cancel` the caller's `CancelView` (Pi's `Context`); it returns a page
  (`items` of `EntryRecord`, `next` not `None` when more follow) or an awaitable
  of one; items of another type raise `TypeError`. `entry_loader(session,
  id)` reads committed entries with `scan_entries` through `aread_on_line`
  (async only; a sync caller drives it in its own loop).
- **Items.** Frozen records `TranscriptEntry`, `TranscriptGap(after,
  up_to)` and `EARLIER` (`TranscriptEarlier`) with Pi's `kind`; `items` is a
  tuple, kept by identity when nothing changes. Entries are known by ID, so
  a reopened store's other record objects for held IDs add nothing.
- **Not ported.** Pi's GC check uses `WeakRef`; `EntryRecord` takes no weak
  reference, so the native check is that nothing but the test refers to the
  entry. `resume` is a `ConversationWindow`; Pi spreads it into a window,
  native combines it with `dataclasses.replace`.

## DE28e — task graph view

Acceptance: `tests/durable/test_task_graph_view.py` over Memory, SQLite and
reopen, ported from Pi `harness-task-graph.test.ts` and the graph half of
`harness-observers.test.ts`: every live task through its statuses, owner
edges and owned conversations; built from committed tasks, surviving tasks
`pending` after reopen, aborts marked; owned conversations in ID order;
cancelled acquisition registers nothing; no revision for a commit that
changes no node, one mount shared; advancing with the conversation view in
one step; a blocked refresh (registry change, failed migration) outside any
commit. SIGKILL: a cut after a task's terminal `COMMIT` reopens with the
node gone, before it with the node `pending`.

Implemented in `tests/durable/test_task_graph_view.py` (Memory, SQLite and
reopen; every case of Pi's `harness-task-graph.test.ts` and the graph cases
of `harness-observers.test.ts`, sync and async spellings): Pi's parent and
child family through `pending`, `waiting` (`on`, `policy`), `running`,
`completing` with the held outcome and empty again, two owned conversations
in one commit, every revision equal to a fresh build once the last observer
left; a reopened SQLite file with both tasks `pending`, the owned
conversation and `background`, exact frames that replay from the
acquisition value, the abort mark as a node set and the end as a delete;
a fork and a fresh conversation in one commit listed in ID order; a
cancelled acquisition (all four spellings) registering nothing; a memo
commit giving no revision and two watches sharing one value; one commit
advancing the conversation view and the graph in its publication, after
Storage stored it; close (`failed` "session closed" for an observer,
`ended` for a watch), a Session failure, a throwing observer, closed
refusals, no detached observer kept; a registry install, a definition
publication and removal and a failed migration refreshing `blocked` on the
line with no commit; the pure blocked reasons and Pi shapes; SIGKILL in a
child process before or after the `COMMIT` of a task's terminal commit: the
graph saw only the reservation, and the reopened graph shows the node
`pending` (and `missing_task` without its definition) or no node.
`tests/durable/test_definition_reinstall.py` now reads `blocked` from a
graph observer, so the native graph matches the pinned Pi capture of
`definition-reinstall` (which came from Pi's task graph) and the inspection
reason agrees with it. Without the change the new file fails at import
(`task_graph` missing) and the reinstall cases fail
(`observe_task_graph` missing); with `blocked_changed` disabled the refresh
cases fail.

### Decisions (native, recorded here)

- **Owner and spelling.** Pi's graph is the Harness's, built with the
  scheduler's `blockedReason`; native's is the `TaskScheduler`'s:
  `task_graph.py` holds `TaskGraphViewing`, the scheduler's base, with
  `observe_task_graph(observer, *, cancel=None)`, `aobserve_task_graph`,
  `watch_task_graph(*, cancel=None)` and `awatch_task_graph`.
  `scheduler.py` keeps 2,451 lines (base class and one import, a comment
  shortened); `session_core.py` is untouched.
- **Values.** `TaskGraph` (`tasks`: a read-only mapping of decimal ID →
  node, in ID order as a JavaScript object orders integer keys),
  `TaskGraphNode` and `TaskGraphState` are frozen records with `thaw()` to
  Pi's JSON; nodes compare by value, so "no revision for an unchanged node"
  is record equality (Pi compares `JSON.stringify`). A call is
  `TaskGraphValue(value, ops, retired=False)`, a watch
  `Watch[TaskGraph, TaskGraphValue]`. A checkpoint without a string
  `phase` shows `None` (Pi assumes one).
- **Blocked.** `blocked_reason` is Pi's `blockedReason` over the
  scheduler's current `DefinitionGeneration` (synced from the agent
  source's registry first) and `_migration_failures`; the mount keeps Pi's
  `BlockedSubject` per node. Native's built-in kinds migrate only through
  their own handlers (`generation_migrates`), so another stored version of
  one is `migration_failed`, as reservation refuses it; built-in bindings
  never change with the registry, so that bit is taken when the node is
  recorded.
- **Refresh.** Pi's `subscribeBlocked` listeners are three native call
  sites outside `scheduler.py`: `scheduler_registry._registry_published`
  (after the registry sync on the phase loop), `migration_failed` (when a
  failure is newly remembered for that binding) and
  `definition_publication.publish` (a changed definition, after its line
  job). Each calls `task_graph.blocked_changed`, which queues one line job
  on its own thread (as the held documents' deadline does), so a caller on
  the line or on the phase loop never waits; one refresh is queued at a
  time, and a change after it started queues the next. A closed or failed
  Session drops it (Pi's `.catch`), any other error fails the Session.
  The graph counts every change, also while no mount exists; a build
  records the count before it reads the registry, and installing that
  mount queues a refresh when the count moved meanwhile (review round 1:
  a registry change between the build's registry read and the mount's
  installation was otherwise lost, as the phase loop syncs the registry
  without the line).
- **Publication.** The graph is an internal commit follower, as the
  conversation views, so one commit advances both in its publication
  (order unspecified, as in Pi). A held commit is not published to it
  (Pi: "a commit held in memory changes documents only"). Conversation
  writes count only for an owner task with a node; a conversation already
  listed is not added again.

## DE28f — evidence and budgets

A pinned comparison phase over the observer, watch, view and graph traces
(P28), the DE09 projection lifecycle on the DE28 ends, publication cost
budgets (W watches, H bytes) and the `pi.live` run cases if a native
`pi.live` exists by then. P28 and P29 stay OPEN until that phase passes.

Implemented:

- **Comparison phase.** `scripts/durable_reference/cases/watches-views.mts`
  runs four scenarios on Pi's MemoryStorage and Node SQLite and an observer
  and a view attached to a reopened SQLite file; the capture is
  `tests/fixtures/durable/watches-views.expected.json` (Memory and SQLite
  give the same trace). `tests/durable/test_watches_views_comparison.py`
  runs the same scenarios natively on Memory, SQLite and a reopened SQLite
  file and compares every call and end: a session document observer
  (absent address, change, two operations in one commit, an unrelated
  commit, retirement with the last value, recreation as `[["r", value]]`,
  detach, the close's `failed` "session closed"); a document watch whose
  listener is held while three commits, a retirement and a recreation land
  (one folded call `[["r", value]]` with `retired`, then `stopped`, and
  `ended` at the close); a conversation view with `min=2, max=3` (attach
  with `before`, an append, the drop to `min`, one call for an append and a
  document edit, nothing for an unmounted kind); the task graph through a
  missing definition, an owned conversation, the blocked refresh of an
  install outside any commit, and the close.
- **Projection lifecycle.** `tests/durable/test_projection_watch_ends.py`
  runs a DE09 completed projection and a DE28d conversation watch side by
  side on Memory and SQLite: `stop()`, a clean close, a Session failure, a
  cancelled acquisition and a raising listener end both with the same kind
  (`stopped`, `ended`, `failed`, `aborted`, `listener_error`); an abandoned
  projection still detaches at the next publication of another
  conversation, while the watch goes on delivering on the private observer
  loop.
- **Publication budgets.** `StorageWrite.head` (`storage.py` `WriteHead`) gives a
  write's table, record ID, conversation, terminal task state and owner
  task, derived once from the tree the write already thaws to validate
  itself. The completed projection, the document observers, the
  conversation views, the task graph, context retention and the submission
  line wait filter by it and thaw only the records they use.
  `tests/durable/test_publication_budgets.py` counts the tokens every
  `OwnedJson.thaw` rebuilds on the publishing thread for the declared
  workloads (W = 1 and 16 completed projections, document observers and
  view observers on one conversation, plus a graph observer; H = 1,024
  small objects, 6,146 tokens, about 24 KB of JSON per value): a
  publication on another conversation (a task with an H input and
  checkpoint, an H entry) costs no watcher more than 64 tokens; one on the
  watched conversation (an H entry, an H document change) costs the view
  mount its entry once and every further watcher at most 64 tokens; without
  watchers a publication thaws at most 24 times what it writes (about 15
  measured). Before the change one completed projection added about 20,000
  tokens to the foreign publication and 16 added about 320,000 (six of the
  eight cases fail on the old code). Memory, SQLite and a reopened SQLite
  file.

### Decisions (native, recorded here)

- **Comparison shape.** Pi's views and graph belong to its Harness, whose
  `createConversation` also creates the conversation's built-in documents;
  native's Session leaves that to the product (DE30b). The native scenario
  creates `pi.agent`, `pi.inbox`, `pi.provider`, `pi.usage` and a non-mounted
  stand-in for `pi.live` in the conversation's creating commit, so record IDs
  match Pi's. The random `pi.provider` `sessionId` is `"<uuid>"` on both
  sides. Declared differences, masked by path: `pi.live` is not mounted
  (native has none, U33) and `pi.usage` carries native's `settlements`
  ledger. The graph's task blocks until the close aborts it, so no
  run-timing frame enters the trace; the run cases of the graph are
  DE28e's.
- **Projection ends stay payload-free.** The projection keeps its own
  `EndReason` strings; the five shared reasons have the DE28 causes (tested
  above), and the DE28 watch's `error` is not added to the projection,
  whose ends are payload-free by DE09's privacy contract.
  `capture_error` and `loop_closed` stay native: a DE28 watch reads nothing
  off the line after its acquisition and delivers on the private observer
  loop once its own loop is gone. No timer, GC hook or second lifecycle
  owner is added for an abandoned projection: it is bounded by one
  subscription until the next publication or the close.
- **Budgets are counted work.** Thawed tokens on the publishing thread,
  not time or allocations: deterministic on a loaded host and independent
  of the backend's own encoding. Strings are one token, so H is declared in
  tokens. DE45 owns default limits (watcher counts, history bytes) and any
  latency budget.
- **What stays O(H) per publication.** Each internal follower that needs a
  record thaws it once per publication, whatever W is: the scheduler's own
  index (`scheduler.py`, which may not grow), the task graph's task rows,
  the view mount's appended entries. A busy watch folds its pending
  operations (`PendingOps`), which thaws them; a watch that keeps up keeps
  the published batch by reference.
- **`pi.live` run cases.** Native has no `pi.live` document (bridge U33),
  so Pi's `harness-view-run.test.ts` cases still wait for the slice that
  adds it. P28 stays OPEN for them; P29 stays OPEN for DE31's subagent
  routes.

### DE28f review

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `41a8b202`): round 1 was INVALID (a reviewer search outside the
review copy, no items); the rerun gave one Suggestion, the case file's header
claiming every SQLite scenario reattaches after a reopen, which only the
observer and view reopen case does. The comment is corrected; the capture is
unchanged.
