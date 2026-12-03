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
| DE27c | Conversation forks: `fork_conversation` at a visible entry, `document.copy` staged per fork policy, definition-free copies of unknown kinds and versions, the parent-write refusal, lazy typed access to a copy in the creating transaction and `document.copy` publications. | Open |
| DE27d | Session-level history invariants: as-of/base/delta equivalence at every commit through real Session commits under checkpoint policies and version transitions, a failed migration and a no-op migrated base, unknown definitions and versions preserved through retirement, migration and forks. | Open |
| DE27e | Bounded document cache: `document_retention_ms` eviction of idle documents on the Session line, pinned (held, attached, in-transaction) documents, reload after eviction with the same value, deltas and migrations. | Open |
| DE27f | Context retention and documents/performance: `context_retention_ms` for kept scheduler contexts, historical-read and long-tail budgets, and the document/version/performance docs the plan row names. | Open |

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
