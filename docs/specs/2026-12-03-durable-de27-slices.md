# DE27 — document histories, forks and bounded document retention

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
spec §§3.2–3.7 (records and lifetimes, access, bases and checkpoints,
versions and migrations, forks), §10 (Storage contract) and §11; code
`storage/memory.ts` (`materializeDocument`, `resolveDocumentCopies`,
`findDocument`, `scanDocuments`), `storage/store/{documents,commit}.ts`
(`readAt`, `#resolveCopies`), `session/{session,forks}.ts` (`snapshotAsOf`,
fork staging, the document cache and its sweep) and `harness/scheduler.ts`
(kept contexts). Tests: `testing/storage-conformance.ts`,
`session-documents`, `session-checkpoints-migrations`, `session-forks`,
`session-document-retention`, `harness-scheduler-retention`.
Plan row
[DE27 / DE26](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P02, P04, P05, P29 and P31, which stay OPEN until the pinned
comparison closes them. Docs: [Document history](../durable-document-history.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What main already has

- Typed singleton and family tokens with scope, `history` (`latest`,
  `rewindable`) and `fork` (`current`, `initial`, `asOf`) persisted on the
  record (`documents.py`, `records.py`), get-or-create `tx.doc()` and
  `retire_doc()` (`tx.py`).
- Current bases and deltas with `checkpoint_when` and the stored count
  (DE04b1b, [current deltas](../durable-current-deltas.md),
  [checkpoints](../durable-session-checkpoints.md)).
- Lazy access-driven migration through `migrate` with a required base at the
  first write (DE23c, [reload](../durable-reload.md#documents-migrate-lazily-de23c)).
- Terminal settlement retires a task's documents by scanning its scope,
  without definitions (`tx.py` `_retire_terminal_documents`).
- SQLite keeps every revision of a rewindable document and drops older
  revisions of a current-only document at a base or retirement
  (`sqlite.py` `_write_documents`); schema version 2 needs no change.
- R15-3 batch commit: each batch is checked against the batches before it
  in the call, and a refused batch stores nothing.
- Not on main: numeric document points (Memory and SQLite refuse
  `at=<seq>` as unsupported), `document.copy` (refused for the whole call),
  Memory history, Session historical reads, forks, document cache
  retention and context retention (`agent_settings.py` only parses the two
  retention settings).

| Slice | Scope | Status |
| --- | --- | --- |
| DE27a | Storage history and copy on Memory and SQLite: numeric points for `document`, `find_document` and `scan_documents`; current-only documents refuse historical content; Memory keeps rewindable revisions; `document.copy` resolved inside its batch. | Implemented |
| DE27b | Session typed reads: `snapshot` and `snapshot_as_of` (rewindable conversation documents, entry visible through ancestry, incarnation alive at the entry's commit, migration after replay and in memory only, never a creation). | Implemented |
| DE27c | Conversation forks: `fork_conversation` at a visible entry, `document.copy` staged per fork policy, definition-free copies of unknown kinds and versions, the parent-write refusal, lazy typed access to a copy in the creating transaction and `document.copy` publications. | Implemented |
| DE27d | Session-level history invariants: as-of/base/delta equivalence at every commit through real Session commits under checkpoint policies and version transitions, a failed migration and a no-op migrated base, unknown definitions and versions preserved through retirement, migration and forks. | Implemented |
| DE27e | Bounded document cache: `document_retention_ms` eviction of idle documents on the Session line, pinned (held, attached, in-transaction) documents, reload after eviction with the same value, deltas and migrations. | Implemented |
| DE27f | Context retention and documents/performance: `context_retention_ms` for kept scheduler contexts, historical-read and long-tail budgets, and the document/version/performance docs the plan row names. | Implemented |

Order: DE27a first (every later slice reads history or copies through
Storage). DE27b before DE27c (a fork's inherited entries read the parent's
history). DE27d and DE27e after DE27c; DE27f last. DE27f's scheduler half
overlaps P29/DE31 (forgotten task chains in `harness-scheduler-retention`);
it takes only the kept contexts and leaves the task-chain index to DE31.

## DE27a acceptance

`tests/durable/test_document_history.py` over Memory, SQLite and the
reopening SQLite backend (closed and reopened after every commit), ported
from Pi `storage-conformance.ts`:

- **Rewindable reconstruction** ("reconstructs rewindable documents and
  preserves half-open incarnations"): a read at the creation seq, after a
  delta, at a later base of a new version and after a root-replacement
  delta returns that point's value, version and `deltasSinceBase`; caller
  and reader mutation never reaches the store; `find_document` and
  `scan_documents` at a point select the incarnation alive then
  (`createdAt <= at < retiredAt`); a retired incarnation reads `None` at
  its retirement seq.
- **Long tail** ("streams long document tails across root replacement
  deltas"): 24 deltas, a root replacement and 24 more on 512 rows read
  back at each named point.
- **Current-only** ("uses bases for version transitions and rejects
  historical reads of current-only documents", "indexes logical
  addresses"): a session, task and latest conversation document refuse a
  numeric `document` read with `does not retain historical content`
  (`StorageRequestError`); their records stay addressable at a point.
- **Copy** ("copies stored document bases independently and rejects
  ambiguous sources"): copies at a historical point and at `current` get
  the source's stored value and version as an independent base; a copy
  created and retired in one batch has an empty lifetime; later source
  changes and the source's retirement leave the copy unchanged; a latest
  document copies at `current`; a copy whose source the same batch
  retires or changes, a mismatched record, an unreadable source and a
  historical point on a current-only source are refused, nothing written.
- **Batch order** ("checks a batch against the batches before it in the
  call: a copy reads their state"): a copy in the third batch reads the
  value the second left; a refused copy batch stores nothing and keeps
  the earlier batches.
- **Equivalence at every commit** (native): a seeded sequence of deltas,
  bases, version transitions and root replacements on a rewindable
  document; every commit seq reads back the value tracked at that commit,
  also after a reopen.
- **Reclamation never deletes addressable history** (native): a
  rewindable document keeps its history through bases and retirement; a
  current-only document keeps only its newest base and tail.
- **SIGKILL** (SQLite, child process, the hook blocks after the kill): a
  cut before `COMMIT` of a copy batch leaves neither the copy nor the
  batch's conversation, and a later copy succeeds; a cut after `COMMIT`
  leaves the copy with its base. The source's history is intact in both.

Without the change every case fails except the current-only refusals of
`latest`/session/task documents' current reads, which pin behaviour the
change keeps. Updated: the tests that pinned numeric points and copies as
unsupported (`storage_contract_cases.py`, `test_memory_storage.py`,
`test_session_storage_guard.py`) now pin the Pi behaviour.

Native differences: Pi Memory wraps every copy failure as `Document copy
<id> was rejected`, Pi SQLite raises the same-batch source change
unwrapped; native wraps all of them as Pi Memory does. The Session sends
no copies until DE27c.

## DE27b acceptance

`tests/durable/test_session_history_reads.py` over Memory, SQLite and the
reopening SQLite backend, sync and async, ported from Pi
`session-checkpoints-migrations.test.ts` ("Session historical document
snapshots") and `harness-storage-failure.test.ts`:

- **Migration and ancestry** ("migrates current and historical rewindable
  values independently and follows fork ancestry"): a current read migrates
  once and stores nothing; after the migration base, reads at the first,
  second and third entry return the migrated values, migrating the stored
  version 1 revisions each time; a family member reads its seed; a child
  conversation (staged in Storage until DE27c) reads inherited entries
  from the parent's documents and refuses an entry after its fork point as
  not visible. The current cache and the stored commits are unchanged.
- **Incarnation** ("selects the incarnation alive at the entry commit
  across retirement and recreation"): before creation and at the
  retirement read `None`; the old and new incarnations read at their own
  entries; a closed Session refuses.
- **Call-only refusals** ("fails only the call for an invalid request"): a
  `latest` document and an unknown conversation raise
  `StorageRequestError`; the Session stays healthy and unreported.
- Native: argument errors before the line, a non-positive or unrelated
  entry refused as not visible, newer and unmigratable versions, a raising
  migration, a mismatched record, re-entry from a transaction, and an
  absent document that never initializes, mints or caches.
- Reopen: a Session reopened over one SQLite file reads every entry of a
  history with bases, a migrated token and a child conversation; the
  stored document keeps version 1.

Without the change every case fails (`snapshot_as_of` is missing). No SIGKILL
cut: the read writes nothing.

## DE27c acceptance

`tests/durable/test_session_forks.py` over Memory, SQLite and the
reopening SQLite backend, sync and async, ported from Pi
`session-forks.test.ts`:

- **Policies** ("copies as-of and current singleton and family bases while
  leaving initial documents absent"): the fork commit reads no document
  value; the child holds the `asOf` values at the fork entry and the
  `current` values when copied, singletons and family members; `initial`
  documents are absent until the child creates them. Every copy is a
  `document.copy` write in the child's scope and publishes a
  `DocumentCopied` change (`createdAt` = the commit seq, the child's ID, the
  write's source). Child and parent change independently.
- **Fork point** ("uses final document state from the fork entry commit
  while excluding later same-commit entries", "selects the entry-owning
  ancestor for as-of copies and the immediate parent for current copies",
  "copies the incarnation alive at the fork point across retirement and
  recreation").
- **Definition-free copies** ("copies the stored value and version without
  consulting migration definitions or migrated caches"): the copy keeps the
  stored version 1 while the parent's cache holds a migrated value; native
  adds an unknown kind and versions newer than any token.
- **Typed access in the creating transaction** ("coalesces a typed
  migration and override into the copied creation base"): one source read,
  one `document.create` base at the token's version with the edit, no
  checkpoint call, a `DocumentChanged` publication; native adds the
  memoized draft, an unchanged read and a token whose policy differs
  (`TypeError` from `doc()` and `retire_doc()`).
- **Refusals before admission** ("rejects invisible fork points",
  "rejects duplicate as-of and current selections for one child address",
  "rejects current and as-of source writes in the fork transaction", "rolls
  every copied base back when later pre-admission assembly fails"): nothing
  is stored or published and the Session stays usable; native adds a write
  of a new `current` document of the parent.
- **Storage refusal** ("fails the Session on a rejected fork commit, which
  leaves no effect").
- **Batch shape** ("retires a copied document and can recreate the address
  in the fork transaction", "copies only conversation documents",
  "copies every family member across storage scan pages", 260 members).
- Native: argument errors, the table-write phase, task ownership, an
  unknown parent as a call-only Storage refusal, and a Session over one
  SQLite file reading the child, current and as of inherited entries, after
  a reopen.

Without the change every case fails (`fork_conversation` is missing). No
SIGKILL cut: a fork is one Storage batch, and DE27a's cuts before and
after `COMMIT` of a copy batch cover it.

## DE27d acceptance

`tests/durable/test_session_history_invariants.py` over Memory, SQLite and
the reopening SQLite backend, sync and async, through real Session commits
that each append an entry, so every commit point reads back three ways:
Storage at the entry's commit seq, `snapshot_as_of` at the entry and,
right after the commit, `snapshot`. Native; Pi pins the pieces in
`session-checkpoints-migrations.test.ts` and `session-forks.test.ts`.

- **Equivalence at every commit**: a seeded run per checkpoint policy
  (never, always, every third delta, by value) of edits, root
  replacements, untouched entries, unloads and two version transitions
  (migration only and with an edit). After every commit the three reads
  agree with the tracked value, stored version and deltas since base; the
  predicate is asked once per ordinary edit and never for a version
  transition. At the end every entry reads back again with each token that
  can read it. An older token reads the entries before a transition and
  refuses later ones (`newer version`).
- **Failed migration**: a migration raising for some stored values fails
  the current read and every transaction touching it, with nothing stored
  (also another document's edit in the same transaction), and fails as-of
  reads exactly at the entries whose value it cannot migrate. The Session
  stays healthy and unreported, the stored history is unchanged, and a
  working migration later writes its base.
- **No-op migrated base**: a migration that returns the same value still
  writes a base at the new version on the first transaction that touches
  the document, without asking the predicate; it reads back with zero
  deltas, earlier entries keep version 1, and a later untouched
  transaction writes nothing. Retired in the same transaction, the base
  precedes the retirement and the entry reads `None`.
- **Unreadable documents**: a document of an unknown kind and one stored
  at a version newer than every token keep their stored value and version
  at every point while the Session migrates another document, forks (the
  child copies both unchanged) and retires the newer one through an older
  token, which never reads it. Reads through the older token refuse it.
- **Forks**: the child's own entries read its copy at the parent's version,
  inherited entries read the parent, a version transition in the child
  writes the child's base only, and a migration failing inside the fork
  transaction refuses the fork with nothing stored.
- **SIGKILL** (SQLite, a Session in a child process, the hook blocks after
  the kill): a cut before `COMMIT` of a migration base leaves the version 1
  history and no entry, and the next Session writes the base; a cut after
  it leaves the base and its entry. Every earlier entry reads back
  unchanged through both tokens.

The invariants already held on the DE27c base: DE27d adds evidence, no
product change. Each test was shown to catch a mutant: an as-of read that
skips its migration (44 of 62 cases fail), a version base that asks the
predicate (36), a retirement that checks the stored version (6), and
SQLite reclaiming a rewindable document's revisions at a base (42).

## DE27e acceptance

`tests/durable/test_session_document_retention.py` over Memory, SQLite and
the reopening SQLite backend, sync and async, ported from Pi
`session-document-retention.test.ts`, with a test clock and host timers.
The cache lives in `document_retention.py` (`DocumentRetention`, the hook of the Session's `tx._DocumentCache`); the Session
takes `document_retention_ms` (milliseconds or a getter) and sweeps when a
line job leaves the line.

- **Eviction and reload** ("evicts an unattached document once its
  retention passed", "evicts with retention 0 right after use, on the
  line"): inside the retention the document stays; past it the next line
  exit evicts it and a snapshot reads the same value from Storage.
- **Pins** ("never evicts a document a watch observes", "pins only what is
  at the address", "never takes a tracker from a transaction that holds
  it"): an attached incarnation stays until its last release (a release
  counts once) and a new incarnation at the address is not pinned; a sweep
  timer firing while a commit holds the line waits behind it. Native adds
  held changes of a deferred commit, pinned until stored, and a use
  reported late off the line (after an eviction, or of an older
  incarnation), which never evicts an attached incarnation: the sweep
  checks the incarnation cached at eviction.
- **Reload continues storage** ("writes after a reload continue the stored
  deltas and bases", "keeps history and forks of rewindable documents
  after eviction", "migrates a document again after its eviction"): the
  stored writes with retention `0` equal those with documents kept (one
  creation, the same bases); as-of reads and a fork after eviction; a cold
  load migrates again and stores nothing.
- **Bounds** ("bounds a third-party family", "keeps the cache of a
  long-lived Session bounded", "queues one sweep job"): a family member per
  commit leaves nothing cached at `0`; a 10 s retention keeps about the
  last ten uses.
- **Never changes an outcome** ("never changes the outcome of a commit when
  the clock throws", "evicts after a commit whose settlement fails").
- **Settings** ("evicts promptly once the retention is shortened", "treats a
  retention that is not a number of milliseconds as the default, and
  Infinity as never", "follows a Harness settings change at the next use",
  "evicts on its timer without a commit"): a getter is read at every use;
  `None`, NaN, negative numbers, bools and non-numbers mean ten minutes; a
  raising getter means the default; `math.inf` arms no timer.
- Native: `unload_documents()` and close clear the order and disarm the
  timer; a seeded workload of edits, family members, snapshots, as-of
  reads and clock jumps gives the same values and the same stored writes
  with retention `0`, 1 s and `math.inf` (Pi: "gives the same views with
  documents evicted right after use as with documents kept").

Without the change every case fails (the module and the Session argument
are missing; 186 cases). The two late-use cases fail without their review fixes.
No SIGKILL cut: eviction writes nothing.
Existing hold-timer tests pass `document_retention_ms=math.inf`: they
count host timers, and sweep timers use the same `set_timer`, as in Pi.
Native differences: no document watches existed before DE28, so the attached
pin was an internal hook (`DocumentRetention.attach`; since DE28a every
document observer holds it); where the host declines
a timer, native falls back to its own daemon timer (Pi then evicts only at
commits); a use off the line may arm the timer from the reading thread.

## DE27f acceptance

Pi keeps, per conversation, the last context range a task read through
`runtime.context()` (`harness/scheduler.ts` `#contexts`, `#settleIdle`,
`#expireContexts`, `#scheduleExpiry`; `harness/context.ts`
`readContextFrom`), and pins its read budgets in
`testing/storage-benchmark.ts`. Native had neither `runtime.context()` nor
kept ranges ([context](../durable-context.md#reading): "native derives each
read in full"). The kept contexts live in `context_retention.py`
(`KeptContexts`); the scheduler only constructs it and delegates
`TaskRuntime.context()`.

`tests/durable/test_context_retention.py` over Memory and SQLite, ported from
Pi `harness-context.test.ts` (retention cases), with a test clock, a counting
`scan_entries` and host timers:

- **Reuse** (Pi "reads only entries committed since"): a second read with the
  same head marker scans only the entries after the kept tail, a read at the
  kept tail scans none, a read at an earlier entry scans none, and a new head
  marker scans its range again. Every view equals `read_session_context`.
- **Retention** ("drops a conversation's context read once idle with zero
  retention", "drops an idle conversation's context read on a timer when
  nothing else runs"): with `0` an idle conversation keeps nothing; with
  1 s one timer is armed, and once it fires the next read scans in full. A
  busy conversation keeps its range past the retention; a task change after
  the retention expires an idle range without a timer.
- **Ended reads** ("does not keep a read that finishes after its task
  ended"): a range is kept only while its invocation runs. Native reads on
  the line, so the task's terminal commit waits behind the read and Pi's
  race cannot be built; the check stays for aborts and is not separately
  tested.
- **Settings**: a getter is read at every use; `None`, NaN, a negative
  number, a bool or a non-number mean ten minutes; a raising getter means
  `0` and is reported (Pi `#contextRetentionMs`); without the argument the
  agent source's `context_retention_ms` applies.
- **Close and reopen**: close drops every kept range; a scheduler over the
  reopened SQLite file starts with none and reads the same view.
- **Clock**: a clock that goes back keeps an idle range until the clock
  passes its retention (the timer re-arms for the rest).
- **Equivalence**: a seeded workload of appends, resets, edits and `at`
  reads gives the same views with retention `0`, 1 s and `math.inf`, then
  reads from separate tasks with clock steps between them, so ranges are
  kept, expire or are dropped (review round 2).

Without the change every scheduler case fails (`TaskScheduler` takes no
`context_retention_ms`, `TaskRuntime.context` is missing; 17 cases).

`tests/durable/test_read_budgets.py` over Memory and SQLite ports the read
cases of Pi `storage-benchmark.ts` as budgets: document replay tails of 0, 16,
128 and 1024 deltas (SQLite seeds 512, see below), an ancient historical
read before a newer base and a recent one after it, a fork-depth entry scan
and head lookup, plus a native long-tail context read (2,000 entries read
once and then incrementally). Each case checks its value and stays under a
generous wall bound (5 s per read, against well under 0.1 s quiet), so a
loaded machine passes; the incremental context read is pinned by rows
scanned, which is deterministic. The document budgets pin behaviour main
already has; the context case needs `read_range`.

Decisions (native, recorded here):

- `TaskRuntime.context(conversation_id, *, at=None)` reads any visible
  conversation, as Pi. Generation keeps deriving its context inside its own
  transaction; moving it onto the kept ranges changes no view and is left
  open.
- The bounds and the incremental scan both run on the Session line, so a
  kept range is never advanced from publications (Pi `advanceRange`): the
  next read scans what was committed after its tail. Entries at or below a
  kept tail never change.
- The view is derived in full over the kept entries (the same pure
  derivation); only Storage scans are saved. A read at the kept tail reuses
  the kept view. Views are immutable tuples of immutable records, so no
  copy is needed.
- Idle means no live ordinary foreground task below the conversation, the
  `await_idle` predicate. Every publication that writes a task or a
  conversation checks all kept conversations with one task graph; Pi's
  scoped checks and the forgotten task-chain index stay with DE31 (P29).
  A read's idle check and its store run under the kept contexts' lock, as
  does a publication's settle (lock order: that lock, then the scheduler
  guard; close and publications call in without the guard), so a task that
  ends between a read's idle check and its store cannot leave the range
  marked busy.
- Retention: the scheduler argument `context_retention_ms` (milliseconds or
  a getter), else the agent source's settings, else ten minutes. Expiry uses
  the retention at the time of the check; a clock that goes back keeps an
  idle range until the clock passes its retention (with `0` it is dropped).
- The expiry timer goes through the scheduler's foreground timers (host
  `set_timer`, else the phase loop); the phase thread is a daemon, so it
  keeps no process alive. Pi keeps no timer where the host declines one.
  The timer is armed and disarmed only on the phase loop (its fallback
  `call_later` is not thread-safe): a settle from a host-thread commit, or a
  close off the loop, posts the re-arm there (review round 1; tested with
  a debug phase loop and no host timers).
- No SIGKILL cut: kept ranges are never persisted.
- Open (named rest): a SQLite delta write materializes the document by
  replaying the tail since its base (`sqlite.py` `_document_candidate`),
  so a long uncheckpointed tail costs quadratic write time (1,024
  single-delta commits seed in about 16 s). Sessions bound tails with
  checkpoint policies; a write-side budget, generation reading through kept
  ranges, and Pi's scoped idle checks (DE31) remain.
