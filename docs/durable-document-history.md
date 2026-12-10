# Durable document history (DE27)

A durable document keeps one record per incarnation and its content as bases
and deltas. A conversation document defined with `history="rewindable"`
keeps every revision; session, task and `history="latest"` conversation
documents keep only their newest base and the deltas after it. This page
describes what the Storage backends serve at a point, how they copy a
document, how a Session reads a document as of an entry and how a
transaction forks a conversation, and how long a Session keeps a document in
memory, how long the scheduler keeps a conversation's context read
(DE27f) and the read budgets; see the
[work orders](specs/2026-12-03-durable-de27-slices.md).

Code: `src/pipy_harness/native/durable/{memory,sqlite,history_reads,forks,document_retention,context_retention}.py`.
Pi reference: durable 1.5.0, `storage/memory.ts`,
`storage/store/{documents,commit}.ts`, `session/session.ts`
(`snapshotAsOf`, the document cache and its sweep), `session/forks.ts` and
`session/transaction.ts` (`forkConversation`).

## Reads at a point (DE27a)

`document(id, at)`, `find_document(address, at)` and
`scan_documents(DocumentQuery({"scope": ..., "at": at}))` accept
`at="current"` or a commit seq.

- An incarnation is alive at `at` when `createdAt <= at < retiredAt`. A
  creation retired in the same commit is alive at no point.
  `find_document` and `scan_documents` return the records alive at `at`, for
  every kind of document; an address has at most one.
- `document(id, at)` with a seq returns the value a rewindable document had
  after that commit: the newest base at or below `at` and the deltas up to
  it, with that base's version and the count of those deltas. A retired
  rewindable document still answers for the points it was alive at, and its
  record carries `retiredAt`. A point outside its lifetime reads `None`.
- A current-only document (session, task, `latest`) refuses a seq with
  `StorageRequestError: Document <id> does not retain historical content`,
  also after its retirement. An unknown ID reads `None`.

Bases bound replay; they never remove addressable history. SQLite deletes
a current-only document's older revisions at each base and all of them at
its retirement; Memory keeps no revisions for those documents at all. Both
keep every revision of a rewindable one. SQLite's schema was already able
to hold them (version 2, no migration).

## Copies (DE27a)

A `document.copy` write (`{"record": <create record>, "source": {"id",
"at"}}`) creates a new incarnation whose first base is the source's stored
value and version at `at`, without any definition. Later changes of the
source or of the copy do not reach the other. Each copy is resolved in its
batch's checks, against the state the batches before it in the same
`commit` call left. The batch is refused, with nothing written, when:

- the same batch creates, changes or retires the source;
- the source is unknown, retired or not yet created at `at`;
- the source or the copy is not a conversation document, or their `kind`,
  `key`, `history` or `fork` differ;
- `at` is a seq and the source is current-only.

The refusal is `RuntimeError: Document copy <id> was rejected`, with the
failed check as its `__cause__`. After that, the copy is an ordinary
creation: its ID is claimed, it may be retired in the same batch (an empty
lifetime), and the address may hold only one current incarnation.

Native differences: Pi SQLite reports a source the batch changes with that
check's own message (`Document copy <id> source is changed in the copy
batch`); native, like Pi Memory, wraps it. On SQLite, damage found while
reading a copy's source raises `StorageCorruption`, and a failed database
read raises its own error; neither is a refusal.

## Session reads as of an entry (DE27b)

`Session.snapshot_as_of(token, conversation_id=..., at=<entry ID>[,
key=...])` and `asnapshot_as_of()` (Pi `snapshotAsOf`) return the
committed document as of an entry, as a `CommittedDocument` like
`snapshot()`, or `None`.

- The token must be a conversation document (`TypeError` otherwise), and
  `at` an exact safe integer (`TypeError: ... requires an entry ID`). Both
  are checked before the read queues on the Session line; a read inside a
  transaction is refused as `ReentrantSessionCall`.
- The entry must be visible from the conversation, fork ancestry
  included; otherwise the read raises `RuntimeError: Entry <at> is not
  visible from conversation <id>`. A non-positive ID is no entry.
- The read finds the incarnation alive at the entry's commit seq in the
  conversation that owns the entry (an inherited entry reads the parent's
  document), then reads its value at that seq from Storage. A retired or
  not yet created document reads `None`; the record is the stored one, so
  it carries a later `retiredAt`.
- The token's scope, history and fork must match the record, and the
  stored version must not be newer; an older one migrates with the token's
  `migrate` (`version` is then the token's, `stored_version` the stored
  one). The read never initializes, mints, caches or stores anything, so
  the current cache and a later migration base are unaffected.
- A `latest` document fails the call with Storage's `StorageRequestError
  ... does not retain historical content`, as an unknown conversation does;
  neither fails the Session.

Native difference: Pi passes a non-positive ID to Storage, which finds no
entry; native refuses it as not visible without a Storage call, with the
same message.

The durable code mode store `pi.codemode.store` (DE37a) is such a
document: rewindable, forked `asOf` and checkpointed after 64 deltas, so
`snapshot_as_of` returns the values scripts had stored as of an entry, and
a checkpoint changes neither those reads nor a fork's copy
([durable tools](durable-tools.md#the-durable-codemode-store-de37a)).

## Conversation forks (DE27c)

`tx.fork_conversation(parent, at, ownership)` (Pi `forkConversation`) is
a table write like `create_conversation`. It stages the child record
`{"id", "parent": {"conversationId": parent, "at": at}[, "owner"]}` and one
definition-free copy per selected conversation document:

- `fork="asOf"`: every document alive at the entry's commit seq in the
  conversation that owns the entry (an inherited entry selects the
  ancestor's documents), copied at that seq;
- `fork="current"`: every current document of `parent`, copied at
  `current`;
- `fork="initial"`: nothing; the child creates its own on first access.

The selection reads only records (`scan_documents` in pages of 256), never
a value, and mints one ID per copy. Each copy has the source's kind, key,
history and fork in the child's scope, and is written as `document.copy`,
so Storage gives it the source's stored value and version as its first
base; unknown kinds and versions copy unchanged. The entry must be visible
from `parent` (`RuntimeError: Entry <at> is not visible from conversation
<parent>`; a non-positive ID is no entry, an unknown parent is Storage's
call-only `StorageRequestError`). Two sources for one child address refuse
the fork (`Fork selects multiple source documents for <kind>[/<key>]`).

In the same transaction:

- `tx.doc()` of a copied address reads the source once, checks it against
  the copied record, checks and migrates it with the token, and turns the
  copy into an ordinary creation (`document.create` base at the token's
  version with the transaction's edits, published as `DocumentChanged`); a
  token whose scope, history or fork differs raises `TypeError`, as
  `retire_doc()` of a copy does. `retire_doc()` of an untouched copy writes
  the copy and its retirement (an empty lifetime); a later `doc()` creates
  a fresh document.
- Writing a copied source, or any `current` document of the forked parent,
  refuses the commit before Storage (`Cannot change fork source document
  <id> in the fork transaction`, `Cannot fork conversation <id> while
  changing its current-policy documents`).

Commit observers get a `DocumentCopied` change per untouched copy (`kind`
`"copy"`, the committed record, the child's ID and the `{"id", "at"}`
source), as Pi publishes `document.copy`; it carries no value, so a
consumer reads the child's document. A refused fork stores and publishes
nothing; a Storage failure of the batch fails the Session, as any commit
does.

Conversation-level reset and the later fork slices (Harness creation,
context at a fork entry, tree) are DE30: [forks, reset and handoff](durable-forks.md).

## Session-level invariants (DE27d)

These hold through real Session commits; DE27d pins them without changing
behaviour.

- After every commit, Storage at the commit seq, `snapshot_as_of` at the
  commit's entry and the current `snapshot` show the same value, stored
  version and deltas since base, under any checkpoint policy and across
  root replacements, unloads and version transitions.
- A version transition stores a base at the token's version on the first
  transaction that touches the document, even when the migration changes
  no value, and never asks `checkpoint_when`; before a retirement in the
  same transaction, the base comes first. Earlier entries keep their
  stored version and migrate on each as-of read; an older token reads
  them and refuses entries after the transition.
- A raising migration fails only the call (a read, an as-of read at an
  entry whose value it cannot migrate, or the transaction, which stores
  nothing); the Session stays healthy and the history unchanged.
- The Session never rewrites a document it cannot read: an unknown kind or
  a newer stored version keeps its value and version at every point
  through other documents' migrations, through forks (copied unchanged)
  and through a retirement by an older token, which does not read it.
- A process killed around the `COMMIT` of a migration base leaves either
  the old history without the commit's entry or the base with it.

## Document cache retention (DE27e)

The Session keeps the documents it reads and writes in memory, bounded by
use, as Pi 1.5.0 does. `Session(storage, document_retention_ms=...)` takes
a number of milliseconds, `0` or more (`math.inf` keeps documents), or a
getter that returns one and is read at every use, so a host settings
change applies at the next use. Anything else, also a getter that raises,
means the default of ten minutes (`DEFAULT_DOCUMENT_RETENTION_MS`, the same
value `HarnessSettings.document_retention_ms` resolves to). The default is
unchanged for every Session that does not pass a retention.

- A cached document leaves the cache once it was not used for the
  retention: not read (also a snapshot hit), loaded or adopted after a
  commit. A hot document is moved to the back of the idle order at most
  once per granule, a tenth of the retention up to 1 s, so it may leave up
  to a granule early.
- The next access loads it from Storage with the same value: a write after
  the reload continues the stored deltas and bases (one incarnation, the
  same checkpoints as with the document kept), a document stored at an
  older version migrates again in memory, and history, as-of reads and
  forks read Storage as before. Eviction writes nothing.
- Pinned documents never leave: a document with held changes (a deferred
  commit) until they are stored, and an incarnation an observer or a watch
  attached (`observe_doc`, [DE28a](durable-watches.md#document-observers-de28a);
  `watch_doc`, [DE28b](durable-watches.md#document-watches-de28b); a new
  incarnation at the same address is pinned only once the observer follows
  it there).
- Eviction runs only on the Session line, right before a line job (a
  commit, also a failed one, a snapshot load, `read_on_line`) passes the
  line on, so a transaction never loses a document it holds. One timer for
  the oldest idle document queues an empty line job when no other job
  comes; with retention `0` documents leave at the end of the job that used
  them. The timer goes through `set_timer` and otherwise a daemon timer
  thread; a use off the line (a snapshot hit) may arm it from the reading
  thread. Pi keeps no timer where the host declines one; native falls back
  to its own, as for held changes.
- A clock that raises counts as the wall clock: cache bookkeeping never
  changes the outcome of the operation it follows.
  `unload_documents()` and close clear the cache and disarm the timer.

## Kept contexts (DE27f)

`TaskRuntime.context(conversation_id, at=None)` (Pi `runtime.context()`)
returns the committed context view of any conversation visible to the
task, at its newest entry or at `at`. The scheduler keeps the last range it
read per conversation (bounds, visible entries, view; `context_retention.py`):

- A later read, by any task, with the same head marker scans only the
  entries committed after the kept tail; a read at or below the tail scans
  none; a new head marker scans its range again. The bounds and the scan
  run on the Session line, so the kept range is not advanced from
  publications as in Pi (there, such a read scans nothing). The view is
  derived in full over the kept entries and equals a whole read.
- A busy conversation (a live ordinary foreground task below it, the
  `await_idle` predicate) keeps its range. Once idle it keeps it for
  `context_retention_ms`; `0` drops it once idle. Expiry is checked at
  every publication that writes a task or a conversation and by one timer
  for the earliest expiry (host `set_timer`, else the phase loop), armed
  only on the phase loop; a host-thread commit posts the re-arm there.
- The retention is `TaskScheduler(..., context_retention_ms=...)`,
  milliseconds or a getter read at every check, else the agent source's
  `HarnessSettings.context_retention_ms`, else ten minutes
  (`DEFAULT_CONTEXT_RETENTION_MS`). `None`, NaN, negative numbers, bools
  and non-numbers mean the default; a getter that raises means `0` and is
  reported, as in Pi. Expiry uses the retention of the check; after a clock
  goes back, an idle range stays until the clock passes its retention.
- Kept ranges are never persisted: close drops them and a reopened
  scheduler starts with none.
- Generation still derives its context inside its own transaction; moving
  it onto kept ranges is open.
- Scoped checks (DE31g, P29): idleness is the scheduler's scope index
  (`idle_scopes.py`), which counts live ordinary foreground work per
  conversation and changes only above a changed task. A task commit settles
  only the kept conversations whose idleness flipped, after dropping
  expired ranges oldest idle first (`_order`, re-sorted when the clock goes
  back). An entry commit into a kept idle conversation whose expiry (fixed
  when it went idle) passed drops it, and an idle wait's sample drops what
  is due, so a host that declines timers still loses expired ranges.

## Read budgets (DE27f)

`tests/durable/test_read_budgets.py` ports the read cases of Pi
`storage-benchmark.ts` as budgets over Memory and SQLite: a current read
over 0, 16, 128 and 1,024 deltas since the base (SQLite seeds 512), an
ancient historical read before a newer base and a recent one after it
(every point of both segments), a scan of 100 entries and a head lookup
eight forks deep, and a 2,000-entry context read once whole and then
incrementally (one row per new entry). Wall bounds are seconds, far above a
quiet run, so they hold on a loaded machine; rows are exact. Open: a SQLite
delta write replays the tail since its base, so long uncheckpointed tails
cost quadratic write time (seeding 1,024 single-delta commits takes about
16 s); checkpoint policies bound it in Sessions.

## Evidence

- `tests/durable/test_document_history.py`: Pi's storage conformance
  cases for history, current-only refusal, copies and batch order, a
  seeded equivalence of every commit point with the tracked value,
  reclamation, and SIGKILL cuts before and after `COMMIT` of a copy batch,
  over Memory, SQLite and SQLite reopened after every commit.
- `tests/durable/test_storage_batch_copy_vectors.py`: native Memory and
  SQLite replay Pi's captured `storage-batch-copy-v1` trace (receipts,
  copy, historical source read and the refused copy) with the one declared
  difference above.
- `tests/durable/test_session_history_reads.py`: Pi's Session historical
  snapshot cases (migration of current and historical values, fork
  ancestry, the incarnation alive at an entry across retirement and
  recreation) and the call-only Storage refusal, plus argument, version,
  re-entry and never-a-creation checks, over Memory, SQLite and SQLite
  reopened after every commit, sync and async; and a Session reopened over
  one SQLite file reading every entry through bases, a migration and a
  child conversation.
- `tests/durable/test_session_forks.py`: Pi's Session fork cases (policies,
  fork point and ancestry, definition-free and migrated copies, typed access
  in the fork transaction, refusals before admission, the Storage refusal,
  retirement and recreation, scope and scan pages) plus argument, unknown
  kind and version, typed-access and reopened-Session checks, over Memory,
  SQLite and SQLite reopened after every commit, sync and async.
- `tests/durable/test_session_history_invariants.py`: the Session-level
  invariants above over Memory, SQLite and SQLite reopened after every
  commit, sync and async: a seeded three-way equivalence at every commit
  per checkpoint policy, failed and no-op migrations, unreadable documents
  through retirement, migration and forks, a child's own and inherited
  history, and SIGKILL cuts before and after `COMMIT` of a migration base.
- `tests/durable/test_session_document_retention.py`: Pi's
  `session-document-retention` cases (eviction after the retention and at
  `0`, attached and in-transaction documents, reload continuing deltas and
  bases, history and forks after eviction, a bounded family and a
  long-lived Session, a raising clock, a failed settlement, a shortened
  retention, the own timer, migration after eviction, invalid and infinite
  retentions, a settings getter) plus held changes, unload, close, one
  sweep job per burst and a seeded workload whose values and stored writes
  are the same with documents evicted at once, after 1 s and kept, over
  Memory, SQLite and SQLite reopened after every commit, sync and async.
- `tests/durable/test_context_retention.py`: Pi's kept-context cases
  (reads extended with newer entries, a range kept across tasks and for the
  retention once idle, zero retention, the timer) plus a busy conversation
  past the retention, a clock going back, invalid, raising and agent-sourced
  retentions, close and reopen, and a seeded workload whose views equal
  whole reads with retention `0`, 1 s and `math.inf`, over Memory and
  SQLite.
- `tests/durable/test_read_budgets.py`: the read budgets above.
