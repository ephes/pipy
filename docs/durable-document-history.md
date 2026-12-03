# Durable document history (DE27)

A durable document keeps one record per incarnation and its content as bases
and deltas. A conversation document defined with `history="rewindable"`
keeps every revision; session, task and `history="latest"` conversation
documents keep only their newest base and the deltas after it. This page
describes what the Storage backends serve at a point, how they copy a
document and how a Session reads a document as of an entry. Forks are a
later DE27 slice; see the [work orders](specs/2026-12-03-durable-de27-slices.md).

Code: `src/pipy_harness/native/durable/{memory,sqlite,history_reads}.py`.
Pi reference: durable 1.5.0, `storage/memory.ts`,
`storage/store/{documents,commit}.ts` and `session/session.ts`
(`snapshotAsOf`).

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
