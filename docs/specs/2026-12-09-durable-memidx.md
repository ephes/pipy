# DE-memidx: incremental indexes in MemoryStorage

Status: **implemented** (2026-12-09; first on branch `durable-memidx-1209`,
ported onto DE40b–c's portable JSONL store as `durable-memidx2-1209`,
rebased onto DE40d–e's JSONL comparison as `durable-memidx3-1210`).

## Problem

The watch-flake investigation (DE28d note in
[the DE28 work orders](2026-12-07-durable-de28-slices.md), the comment in
`tests/durable/test_conversation_watch.py`) found that `MemoryStorage` built a
complete replacement state for every batch: it copied every table and document
map, rebuilt every index (`_indexes`: one `to_tree()` per stored record) and
rebuilt the document scope index from all documents. A batch therefore cost
O(store), and n commits O(n²), with or without a watch.

## Pi

Pi durable 1.5.0 `storage/memory.ts` (pin `f9a26365`) splits a batch into
`prepareCommit` (checks only, no state change) and `applyPreparedCommit`,
which changes the `State` maps in place and keeps every index as a sorted ID
array (`insertSorted`/`removeSorted`, `insertMapId`): owner indexes per owner
conversation and task, entry and head IDs per conversation, task and
submission IDs per status, request bindings, document addresses (`ids` and
`currentId`) and document IDs per scope. A task or submission moves between
status arrays only when its status changes.

## Decision

- **In place, journaled.** A batch (`memory._store`) changes the one `_State`
  in place under the storage lock, like Pi's apply, and records the inverse of
  each change in a `_Journal`, before the change and in a form that tolerates
  the change not having happened, so no exception between the two can escape
  the undo. The guarded block of `_store` holds only calls and stores, no
  loop: CPython 3.12 to 3.14 placed the jump back of an inline table-write
  loop outside the handler's range, where a signal skipped the undo
  (`_write_tables` now holds that loop; a test checks the block's AST and
  the running interpreter's exception table). The batch's receipt seq is its last journaled change: a stored
  batch always has its receipt, an undone one never. Any exception, a refusal by Durable's own checks
  or a process-control exception such as `KeyboardInterrupt`, undoes the
  journal newest-first before it propagates, so a refused batch leaves the state
  exactly as it was. Pipy keeps one preparation pass whose checks interleave
  with the changes, instead of Pi's separate prepare and apply: every refusal,
  its message and its order of precedence stay as they were (also the late
  address-cardinality check at `_validate_document_candidate`, which the
  contract cases use as the commit seam), and Python can raise asynchronously
  between two changes, which an apply without an undo could not survive.
- **Whole, or the store refuses.** `_store` sets `_State.unsettled` before
  the batch's first change and clears it only once the batch is stored with
  its receipt or fully undone. Whatever ends a batch in between leaves it
  set, and every later call raises `StorageClosedError`: a store that
  equals no committed state is never read or written again.
- **An interrupted undo completes.** Every inverse is idempotent and leaves
  the journal only after it ran, so an undo can be rerun from wherever it
  stopped. A signal handler's exception (`KeyboardInterrupt`) is raised only
  where CPython checks for pending calls: at a function's entry, at a loop's
  jump back and after a call. `_store`'s handler reruns the undo in an
  inline `while` retry (up to eight attempts) with no such point between the
  refusal and its `try` (local stores only: no helper call, no `range`), so
  one interrupt anywhere in a batch, its undo included, leaves the store
  whole and usable when no inverse fails at the same time. Bound: a second
  interrupt on the retry loop's own jump back, an interrupt pending as an
  inverse fails (the retry handler's first call or the jump back raises it,
  outside the retry; covering it would need a handler without any signal
  check, which a Python loop cannot give), an inverse that keeps failing (an allocation for a restored request
  binding), or a trace function (a debugger, coverage: it lets a signal land
  at any line, also in front of the retry) can end the undo early; the
  store then refuses (above). The first process-control exception, the
  refusal's own or one from the undo, propagates; otherwise the refusal
  does, also when a transient fault needed a retry. Rejected: dropping a
  failing inverse and keeping the store open (inconsistent reads), and
  blocking signals with `pthread_sigmask` around the commit, since the mask
  is per thread and a process-directed SIGINT goes to another thread, whose
  handler still raises in the main thread. A signal after the store and
  before the receipt callback keeps the receipt from the caller, as on every
  backend (unchanged from before this slice). `commit` counts an exception
  as a batch's refusal only if the batch left no seq; one raised after the
  batch was stored propagates after its receipt. A batch left neither
  stored nor undone is checked first: `_State.unsettled` holds the seq of
  the batch in flight, and `_receive` stops at that seq right before
  delivering it, so a seq its undo could not take back is never a receipt
  (the Session never publishes that batch), however an interrupt cut the
  commit's own handlers (an interrupt can only drop receipts there, never
  add one). The failure is raised after the earlier batches' receipts, an
  ordinary exception as `StorageClosedError` (caused by it), a
  process-control one as itself: a backend failure, not a refusal. Every
  such classification is by `issubclass(type(error), Exception)`, as in the
  Session, so a `BaseException` whose `__class__` property claims an
  `Exception` stays process control.
- **Pi's index shapes.** Index values are sorted ascending `list[int]`
  (were tuples); an emptied list is removed, so the indexes equal a full
  rebuild key for key. A record moves between lists only where its index keys
  changed (`_index_keys`: owners, entries, heads, statuses). Scopes gain a
  document on creation (documents are never deleted). Incarnations at an
  address stay in creation order (now a list append instead of a tuple copy);
  at most one incarnation is alive at any seq, so the order is not observable.
- **Cost.** Per batch: proportional to its writes, plus per index change a
  binary search and a list insertion or deletion, which shifts the IDs after
  it in that one list (`memmove`, as Pi's `splice`): nothing for the usual
  append of a new, largest ID, at most that list's length for an early ID.
  No batch rebuilds or copies the store. Reads are
  unchanged. Readers hold the same lock, so none sees a half-applied batch.
- **JSONL prepares on a detached candidate (port onto DE40).** DE40's
  portable JSONL store (`jsonl.py`) keeps a private Memory and adopted a
  complete candidate from `memory._prepare` only after its markers were
  written. That helper is gone; `_store` takes the batch's `seq` (JSONL
  replays a marker's own) and returns the writes with copies resolved, and
  JSONL applies a call's batches with it to a candidate that is a detached
  copy of the published state (`_State.detached()`: every map and index
  list copied, records, documents and revisions shared), adopted by one
  reference assignment. So the published state never changes before the
  markers are written. A call that raises before adoption (a failed
  append, an interrupt) drops the candidate and leaves the published state
  as it was; a refused batch is undone on the candidate, and the call
  publishes the batches before it, as on every backend. A refusal `_store`
  could not fully undo leaves the candidate `unsettled`: for a call's first
  batch that is an ordinary refusal (`CommitResult(0, error)`, the
  candidate dropped); after an earlier preparation, which shares the
  damaged candidate, the ordinary exception is raised and the call stores
  nothing; a process-control exception always propagates. Either way no
  file or published state changed and the store stays usable. Only the
  preparation call is classified as a refusal; keeping its result is
  outside that handler, so an exception there propagates before anything
  is published. `prepare` allocates its
  result (copies resolved, writes, the preparation) before `_store`
  changes the candidate, and `commit` keeps each preparation in a slot
  and at an index it allocated before that batch, so only an interrupt can follow a
  stored batch, and it propagates. A preparation is stale unless the
  published state is the same object with the same next seq (Memory's
  own `commit` and recovery's `replay` change it in place); the seq is
  checked before the state is copied; and publication classifies an
  exception by its type, as preparation does. `mint_id` replaces the state object again (a shallow
  `dataclasses.replace` sharing every map), so a JSONL candidate prepared
  before a mint is stale. Recovery replays each marker in place on the
  state, which nothing reads before the open ends: no marker copies or
  rebuilds the state, so each costs its own writes plus the index list
  insertions (Memory's commit cost, above). Rejected: JSONL applying through the journal to
  the published state and undoing on a failed publication. It would
  change the published state before the markers are written, and the
  undo (interruptible, possibly incomplete) would join the poisoning path;
  the copy keeps DE40's adopt-or-drop as one assignment. Cost for JSONL:
  one copy of the maps and index lists per commit call, no record copy
  and no index rebuild (the former `_prepare` rebuilt every index); its
  publication writes files anyway. Details in
  [DE40 decision 4](2026-12-08-durable-de40-slices.md).
- **Not changed.** Ordering, page shapes, request-winner rules, document
  history, ID and seq counters, refusals and receipts. SQLite is untouched.

## Tests

- `tests/durable/test_memory_indexes.py`: mixed commits (owned conversations,
  out-of-order entry IDs and heads, task and submission status moves in and
  across batches, request rebinding, document create, replace, change, retire
  over three scopes) checked after each commit against a full rebuild from
  tables and documents; refusals (duplicate ID, address conflict, retired
  document, an injected `MemoryError` at the late seam, a `KeyboardInterrupt`
  during document preparation, a refused second batch of one call) leave a
  detached snapshot of the whole state unchanged.
- Scaling without wall-clock thresholds: one commit touching every index, at
  200 and 2,000 stored records. Profiled Python and C calls (the least of four
  like commits) must not exceed 1.25 times the small store's, and the
  `tracemalloc` peak not twice the small store's plus 4 KiB. Old code: 5,817 →
  25,873 calls and 51,431 → 273,465 bytes; new: 3,499 → 3,499 calls and
  20,919 → 20,761 bytes. The scaling case fails on the old code; the behaviour
  case is the guard that the incremental indexes stay equal to a rebuild.
- Tests that compared Memory's state by identity (`store._state is before`,
  `backend.state(store) == before`, a `tables` comparison in
  `test_session_tx_core.py`) now compare a detached snapshot
  (`test_memory_storage.snapshot`), since the state object no longer changes;
  tests that hooked the removed `_indexes` hook `_validate_document_candidate`.
- Interrupts: every journal inverse tolerates its change not having happened,
  a `KeyboardInterrupt` right after the receipt is recorded undoes the
  batch and delivers no receipt, and an interrupt during a
  commit leaves a whole state: every inverse failing once, before and after
  it ran, is rerun; an interrupt refusal stays an interrupt and a check
  refusal stays that refusal when a transient fault needed a rerun; an
  inverse that always fails (the request-binding restore) makes a two-batch
  call deliver the first receipt and raise `StorageClosedError`, and the
  store refuses every later read and commit; an interrupt raised at the
  retry handler's first call after a failing inverse (the bound above)
  leaves the store refusing, never open on a half-undone state; a seq whose undo always fails
  after a `TimeoutError` or `KeyboardInterrupt` past the receipt is never
  delivered (only the earlier batch's receipt is), also with an interrupt
  at any line under a trace function; a `BaseException` disguised as
  `RuntimeError` by a `__class__` property, raised from `_claims` or the
  late address check, propagates and refuses nothing; an interrupt at every line under a
  trace function leaves the store whole or refusing, never open on a state
  that equals no committed one (the trace probes run in a thread of their
  own, since a trace-raised exception can leave `sys.exception()` set); an
  exception after a stored batch propagates after its receipt instead of
  refusing it; and a `KeyboardInterrupt` at each point of
  `memory.py` where CPython raises a signal's exception during a refused and
  a stored commit (function entry, jump back, after a call, found by opcode
  tracing, re-armed at every line since CPython 3.15 can leave a frame
  without opcode events; a conditional jump back counts when taken, as on
  3.11) leaves a refused batch fully undone and a stored one whole and
  usable (`unsettled` clear, a public read works). The probe asserts that
  it reached opcode points and the jump back of the undo loop (refused) or
  of the table writes (stored). Both
  fail on the undo that dropped a step before running it; the second also on
  a retry set up with `range()` (a call before its `try`).
- Tests that kept `_state` as a crash image or as "nothing published"
  evidence (after-run, codemode discovery, owned-live, task migration and
  orphan rigs, the storage guard) keep `_State.detached()`, a copy of every
  map and index list that shares the immutable records; a live cut (tool
  live modes, initial submission identity, queued-inbox abort) hands a
  detached copy to the fresh store. A hand-over after the old Session
  closed stays as it was. The verification rigs that proved "wrote
  nothing" by the state object's identity (`verify_blocked_support.frozen`,
  `historical_evidence_support.classify_memory`) compare a detached copy
  instead; the marker-open probe keeps its identity check, since it runs
  an archived source whose Memory still replaces its state per commit. The storage contract cases' `state()` returns a
  detached copy for Memory and JSONL, so a "nothing changed" comparison
  also fails on a batch applied to the published state in place.
- JSONL (`tests/durable/test_durable_jsonl.py`, the DE-memidx section, and
  `test_durable_jsonl_format.py`): a publication leaves the published
  state object unchanged until adoption; a failed append and an interrupt
  after the markers leave it as it was; a late refusal whose undo cannot
  finish stores nothing (alone: refused; after an earlier batch: raised),
  writes no file and keeps the store usable; an interrupt while preparing
  a later batch stores nothing and does not poison; a disguised
  `BaseException` is no refusal; recovery copies no state; only a chain's
  last preparation is adopted or extended; an allocation failure while
  preparing a later batch refuses it and publishes the earlier one
  unpoisoned (fails when `prepare` allocates after `_store`); a batch
  applied in place by `replay` or Memory's `commit` makes a preparation
  stale, the seq is refused before a failing copy, and a disguised
  `BaseException` after the markers poisons and propagates as itself
  (each fails without its fix). Each other
  case fails when the candidate
  is the published state, and the unsettled, disguised, recovery and
  chain cases also each without their own check. The DE40c contract, differential and reopen wrappers run
  unchanged over Memory, SQLite and JSONL.

## Measured

`n` single-entry commits (a task status update every tenth) into one
`MemoryStorage`, on studio:

| n | before | after |
| --- | --- | --- |
| 1,500 | 1.02 s | 0.06 s |
| 3,000 | 3.97 s | 0.11 s |
| 6,000 | 16.64 s | 0.22 s |
