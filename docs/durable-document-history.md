# Durable document history (DE27)

A durable document keeps one record per incarnation and its content as bases
and deltas. A conversation document defined with `history="rewindable"`
keeps every revision; session, task and `history="latest"` conversation
documents keep only their newest base and the deltas after it. This page
describes what the Storage backends serve at a point and how they copy a
document. The Session reads and forks that use them are later DE27 slices;
see the [work orders](specs/2026-12-03-durable-de27-slices.md).

Code: `src/pipy_harness/native/durable/{memory,sqlite}.py`. Pi reference:
durable 1.5.0, `storage/memory.ts` and `storage/store/{documents,commit}.ts`.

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
