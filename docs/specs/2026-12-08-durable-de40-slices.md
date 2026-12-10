# DE40 — portable JSONL storage

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
package `packages/durable`: code `src/storage/jsonl/storage.ts`
(`JsonlStorage`, `JsonlStorageOptions`, `JsonlCorruptionError`,
`JsonlStoragePoisonedError`), `src/storage/jsonl/node.ts`
(`openNodeJsonlStorage`), `src/storage/jsonl/index.ts`, and the seam it
uses in `src/storage/memory.ts` (`MemoryStorage.prepareCommit(writes,
seq)`, `PreparedMemoryCommit.apply`). Normative text: `docs/spec.md`
§10 (storage contract, §10.1 failures) and §11.3 (JSONL). Tests:
`test/jsonl-storage.test.ts` (the conformance suite twice, plain and
across reopen, then "Pico JsonlStorage publication and recovery" and
"JsonlStorage batches") and `src/testing/storage-conformance.ts`.
Plan row
[DE40 / DE39](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity row P03 (Memory and portable JSONL equivalent semantics) and the
portable-backend part of P42, bridge row U07 (the JSONL batch append:
all sidecars, then all markers in one write). DE40e's comparison closes
P03 (its batch-copy item has evidence since DE27a) and U07; P42 stays
OPEN for DE41–DE44. Docs: a new `docs/durable-storage-jsonl.md` and the
storage sections of [durable reference](../durable-reference.md).

**Status (2026-12-10): DE40 is accepted on branch evidence.** DE40a–e are on main and the
acceptance of every slice holds; P03 passes and U07 is delivered. The
acceptance is formal with the coordinator's integrated gate (`just test-full` and the pinned reference chain on the integrated revision, run before the push)
([acceptance evidence](2026-10-19-durable-execution-evidence.md#de40-parent-acceptance-2026-12-10)).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What Pi's JSONL storage is

1. **Memory plus files.** `JsonlStorage` keeps a private `MemoryStorage`
   as its state and writes every commit to files in one directory before
   it answers: `main.jsonl` (one commit marker per line), `doc-<id>.jsonl`
   (the contents of one document incarnation) and `task-<id>.jsonl` (the
   replacements of one live task). Reads are Memory's reads, so values
   are detached by Memory's copies (spec §11.1, §11.3: the backend may not
   alias its caches to commit arguments or read results). It depends on
   the portable `FileSystem` capability only (`absolutePath`,
   `createDir`, `joinPath`, `appendFile`, `flushFile`, `readBinaryFile`,
   `truncateFile`, `writeFile`, `renameFile`, `remove`, `listDir`), not on
   the whole `ExecutionEnv`; `openNodeJsonlStorage` passes
   `NodeExecutionEnv`.
2. **The line format (`FORMAT_VERSION = 1`).** A marker is
   `{"format":1,"type":"commit","seq":n,"writes":[...]}`. Conversation,
   entry, submission and `document.retire` writes and *terminal* task
   writes appear in the marker as they are; a live task write becomes
   `{"type":"task.sidecar","id","ordinal"}`; `document.create` keeps its
   record and becomes `{record, ordinal}`; `document.change` becomes
   `{id, ordinal}`. The payloads go to sidecars as
   `{"format":1,"type":"record","seq","ordinal","payload"}` with payload
   `{"type":"task","value"}` or `{"type":"document","id","content"}`.
   Ordinals count from 0 across the commit's sidecar records. A
   `document.copy` reaches the encoder already resolved by Memory's
   preparation. Lines are `JSON.stringify` plus `\n`.
3. **Publication.** `commit(batches, receive)` prepares each batch with
   `memory.prepareCommit` (the first refusal ends the call, as the 1.5
   contract), encodes it, plans reclamations and applies it to memory;
   then `append()` writes every affected sidecar once (one append per
   file, batches concatenated), flushes each sidecar when `fsync` is on,
   and appends all markers in **one** write of `main.jsonl` (U07). Reads
   wait while a call appends. Any failure once a batch applied poisons the
   instance (`JsonlStoragePoisonedError`, every later call throws it).
   After the markers: receipts, in order; then reclamation.
4. **Reclamation.** A *current-only* document (scope not `conversation`,
   or `history: "latest"`) whose commit writes a new base gets its
   sidecar replaced by that commit's records for it, plus whatever later
   batches of the same call append to that file (unless a later batch
   replaces it again: `commit()` extends a planned replacement with each
   later batch's records); a retired
   current-only document and a task that turned terminal lose their
   sidecar. Replacement writes `<file>.reclaim`, flushes it when `fsync`
   is on, and renames it over the sidecar; removal unlinks. With `fsync`
   the backend first flushes `main.jsonl` once, so the authorizing
   marker's bytes are flushed before the destructive rename or remove is
   issued; if that flush fails, reclamation is deferred. This is an
   ordering of file flushes only, with item 6's limits: no directory is
   flushed and the flush is plain `fsync`, so after a power failure a
   rename or removal may survive while the marker that authorized it
   does not. Reclamation is best-effort: its failures are
   ignored and recovery redoes it. Rewindable conversation history is
   never reclaimed. `main.jsonl` is never compacted.
5. **Recovery on open.** A torn final line (no trailing `\n`) of any file
   is truncated in place; complete lines must be valid UTF-8 and valid
   JSON of the right shape, markers must have strictly increasing
   `seq`, sidecar records strictly increasing `(seq, ordinal)`. Leftover
   `*.reclaim` files are removed. Every marker is replayed into memory
   with its own `seq` (`prepareCommit(writes, seq)`), each referenced
   sidecar record confirmed exactly once; a missing confirmed record is
   corruption (`JsonlCorruptionError`, opening fails), unless a later
   base or retirement proves it unnecessary (reclaimed document records,
   the live records of a task that ended). Sidecar records no marker
   confirms form an unconfirmed tail, which is truncated; a confirmed
   record after an unconfirmed one is corruption. Then reclamation runs
   as after a commit. A torn marker write therefore keeps the complete
   marker lines of that append and loses only the commits of the torn
   suffix, and the next commit reuses the sequence numbers of that
   discarded suffix only.
6. **Durability claims (spec §11.3).** `fsync` defaults to `false`:
   consistency across a process crash only, nothing about power, kernel
   or filesystem failure. With `fsync: true` every affected sidecar is
   flushed before the marker is appended; `main.jsonl` is not flushed on
   publication, so an acknowledged tail commit may still disappear, but a
   surviving marker should not overtake its sidecar data; it is flushed
   once before destructive reclamation; a temporary replacement is
   flushed before its rename. No directory is flushed.
7. **What Pi does not do.** No cross-process locking or ownership, no
   explicit create/open distinction (`open` creates the directory), no
   compaction of `main.jsonl`, no read-only open (recovery truncates
   files).

## What main already has

- **The Storage port (DE02, R15-3).** `storage.py`: the synchronous
  `Storage` protocol with Pi 1.5's batch `commit(batches, receive) ->
  CommitResult`, `commit_writes`, owned DTOs (`StorageWrite` with its
  `WriteHead`, `StoredDocument`, queries, `Cursor`, `Page`) and the
  request/closed/unsupported errors.
- **Memory (DE02, DE27a).** `memory.py`: detached tables and documents,
  document history at a point, `document.copy`; one lock; `_prepare`
  computes a complete candidate state without changing the current one
  (Pi's `prepareCommit` split differently: no explicit `seq`, no
  separate apply), `_resolve_copies` resolves copies inside it.
- **SQLite (DE03, R15-3, DE27a).** `sqlite.py`, `sqlite_connection.py`,
  `sqlite_schema.py`, `ownership.py`: one transaction per commit call,
  poisoning on an unknown `COMMIT` outcome, `StorageCorruption` whose
  messages never quote stored data, exact value round trips (signed zero,
  big integers, lone surrogates), path ownership (`flock` on a
  never-deleted lock sidecar, in-process registry, fork poisoning,
  owner-only modes, local filesystems only, explicit `create`/`open`:
  Root decisions D5, D8, D9), `durability="full"` with `fullfsync` on
  macOS for the product.
- **Conformance.** `tests/durable/storage_contract_cases.py` runs every
  Memory acceptance body over `memory`, `sqlite` and `reopen` (SQLite
  reopened after every commit), with backend hooks (`state`,
  `at_commit`, `set_next_seq`, `locked`, `replace_authority`); the batch
  cases port Pi 1.5's `storage-conformance.ts`; `test_document_history.py`
  ports its history cases; `storage-memory-v1` and `storage-sqlite-v1`
  are pinned reference phases.
- **The file system capability (DE32).** `env/types.py` `FileSystem`
  (synchronous, `Ok`/`Err[FileError]`) with Pi's methods, including
  `append_file`, `flush_file` (`os.fsync`), `truncate_file`,
  `rename_file`, `remove`, `list_dir`, `read_binary_file`;
  `env/local.py` `LocalExecutionEnv` opens a descriptor per call.
- **Unrelated JSONL.** The ordinary session trees
  ([session storage](../session-storage.md)) and DE41's legacy import
  ([legacy migration](../durable-legacy-migration.md)) are another
  format; DE40 does not read or write them.
- Not on main: a JSONL Storage, a Memory seam that replays with a given
  sequence, the JSONL conformance runs, crash-cut evidence for it.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE40a | The format and the Memory seam, no files: `jsonl_format.py` (encode markers and sidecar records as Pi on the shared subset and losslessly beyond it, decisions 2–3; parse and validate complete lines with Pi's shape checks; strict UTF-8; `JsonlCorruptionError`), and in `jsonl.py` a private Memory subclass that prepares a batch with a given sequence and adopts a candidate later, built on `memory.py`'s private helpers without changing `memory.py` (decision 4). Pi's encode and parse cases; a captured fixture of Pi's line text for a value corpus. | main | Implemented (review CLEAN, gpt-6.2-sol high) |
| DE40b | `jsonl.py` `JsonlStorage`: `open` (recovery of item 5 without the records reclamation lets be missing), `commit` (item 3, decision 5), reads, `mint_id`, `close`, poisoning (`JsonlStoragePoisonedError`), the `fsync` option, and the factory `open_jsonl_storage` with its lock, modes, marker-file rule and private file-system parameter (decision 7), which every test opens through; Pi `jsonl-storage.test.ts`'s publication and recovery cases that need no reclamation, ported with an instrumented `FileSystem` (failures before, after and short at each append and flush; decision 18). | DE40a | Implemented (review CLEAN, gpt-6.2-sol high) |
| DE40b2 | Reclamation (item 4, decision 6): replacement and removal after a new base, a retirement or a terminal task, under the lock before the receipts, `main.jsonl` flushed to authorize it with `fsync`, failures ignored; recovery's optional records (decision 16: reclaimed document records replayed with the placeholder, task records a later terminal write makes optional) and reclamation after recovery; Pi's reclaim cases (rename, remove, authorizing and temporary flush failures, later deltas in a replacement, rewindable history never reclaimed, retired task/session/latest sidecars, unconfirmed tails without resurrecting terminal tasks, the reclaim half of the flush-order case) and DE40b's acceptance items that name reclamation. | DE40b | Implemented |
| DE40c | Conformance and the local factory: `jsonl` and `jsonl-reopen` join `storage_contract_cases.py`'s backends (every case, with JSONL backend hooks), the history, batch and batch-copy cases; a seeded differential workload over Memory, SQLite and JSONL compares the whole stored state after every call and after reopen; the ownership matrix of the factory (aliases, fork, umask, filesystems, linked and non-regular store files; decision 7). | DE40b2 | Implemented |
| DE40d | Crash evidence: real SIGKILL of a child at every file operation of a commit and of a reclamation, with and without `fsync`; the byte-exact torn-tail matrix; stale descriptors after reclamation; a Session and a scheduler run on JSONL killed mid-run and reopened (the SQLite restart cases that use only the port, decision 11). | DE40c | Implemented |
| DE40e | The pinned comparison and docs: reference phase `storage-jsonl-v1` (Pi's JSONL cases on Pi and native, and directories written by one implementation opened by the other, decision 12), the declared differences, `docs/durable-storage-jsonl.md`; closes U07 and P03. | DE40d | Implemented |

Order: a, b, b2, c; d and e after c (d first if one worker runs both,
since e's declared differences cite d's cuts). Each slice is sized for
about one worker run. DE40b was the largest (Pi's 907-line backend and
about 40 of its tests); its reclamation half (item 4 and Pi's reclaim
cases) moved to DE40b2 before c (decision 18).

### Items earlier slices deferred to DE40

| Deferred item | From | Slice |
| --- | --- | --- |
| JSONL batch append: every batch's sidecars, then all markers in one write (U07) | [release 1.5 bridge](2026-11-03-durable-release-1.5-bridge.md), R15-3 | DE40b (append), DE40e (comparison) |
| JSONL sidecars before the marker batch, torn tails, confirmed corruption, reclamation, fsync evidence | [parity gap](2026-11-30-durable-parity-gap.md) P03 | DE40b, DE40b2 (reclamation), DE40c–d |
| Portable backend for private product data | parity gap P42 | DE40 provides it; product adoption is DE41–DE44 (decision 13) |
| Memory/SQLite/JSONL compared | plan row DE40 | DE40c |

### Overlaps

| Area | Other work | Who takes what |
| --- | --- | --- |
| Storage port, Memory, SQLite | DE02, DE03, R15-3, DE27 (done) | Not changed: `storage.py`, `memory.py` and `sqlite*.py` stay as they are, so none of the 27 pinned manifests that hash `memory.py` moves (decisions 4, 14). DE-memidx later changed `memory.py` (in-place batches) and re-hashed them; decision 4 records how the seam follows. |
| Telemetry and reports | DE39 | A poisoned or corrupt JSONL store fails the Session like any Storage error; DE39 reports it as `storage_failed`. DE40 adds no telemetry. |
| Codemode | DE35–DE38 (in progress) | Their run, journal and store documents are ordinary documents; JSONL stores them like any other. No codemode file is touched. |
| Product persistence, legacy import | DE41 (open) | DE41 migrates ordinary JSONL session trees into SQLite; it neither uses nor is used by DE40. The product keeps SQLite and does not offer JSONL (decision 13); the choice is revisited at DE41/DE44. |
| Read-only viewer | DE43 (U56) | Viewer opens stay SQLite. JSONL has no read-only open (recovery writes); decision 9. |
| Session and scheduler | — | Not changed (decision 14). |
| Throughput | DE45 | DE40 measures nothing and claims no performance; reopen reads every file and replays every marker, at a cost the docs describe and no bound claims (decision 10). |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Own modules, Pi's structure.** `jsonl_format.py` (lines, shapes,
   errors) and `jsonl.py` (`JsonlStorage`, `open_jsonl_storage`) are new;
   `JsonlStorage` owns a private `MemoryStorage` as Pi's does, so every
   read, scan, cursor, history point and copy is Memory's by
   construction, and Memory's detaching copies are the ownership boundary
   of spec §11.3 (the plan row's "detach").
2. **Pi's file format; Pi's bytes on the shared subset.** Same file
   names, field names and order, compact separators, one `\n` per line,
   `FORMAT_VERSION = 1`. Owned values distinguish more than JavaScript
   values do, so the encoder has two tiers. On the *shared subset* (no
   integral `float`, no integer beyond 2**53 − 1, no `-0.0`, no surrogate
   code point that is part of an adjacent high/low pair, and no object
   whose key order JavaScript would change, that is no array-index key
   after another key) native writes exactly `JSON.stringify`'s bytes:
   non-ASCII characters as UTF-8, `"`, `\\` and `\b \f \n \r \t` as short
   escapes, other controls as `\u00xx` in lower-case hex, a lone surrogate
   as `\udxxx`, finite floats in `Number.prototype.toString` spelling
   (exponent from `1e21` and below `1e-6`, `e+`/`e-`). Every file is valid
   UTF-8, which Pi's strict decoder and native's require.
3. **Beyond the shared subset, lossless and still valid JSON.** Native
   keeps every owned value exact across reopen, as its SQLite backend
   does (D1): an integral float is written with a fraction (`1.0`, so it
   reads back as `float`), an integer beyond 2**53 − 1 (owned integers
   are always exact binary64 values) as its exact digits
   (`1000000000000000128`),
   `-0.0` as `-0.0`, two surrogate code points that form a pair as two
   `\udxxx` escapes (raw UTF-8 is a single astral code point), and keys
   in insertion order. Native's reader decodes strings itself, one
   `\uXXXX` escape to one code point (it never joins an escaped pair, as
   `json.loads` would), and keeps `int`/`float` as written. An integer
   token that has no exact binary64 value can only come from Pi, which
   writes such a double in JavaScript's shortest spelling
   (`1000000000000000100` for the double `1000000000000000128`); the
   reader takes the nearest binary64 value's integer, which is the value
   Pi stored. Pi parses each
   of these to the nearest JavaScript value (`1`, a rounded number, `-0`,
   the astral character, its own key order), so a directory either
   implementation writes is a directory the other opens, as long as its
   document versions are positive safe integers and no task is written
   live again after a terminal write (decision 16: native writes
   versions Pi's parser refuses, and Pi acknowledges a live, terminal,
   live task history, in one call or several, and then refuses to
   reopen it, while native reopens it); the values outside the subset
   are DE40e's declared differences. DE40a's round trip
   and DE40b's reopen cover every distinction.
4. **The Memory seam lives in `jsonl.py`; `memory.py` is unchanged.**
   As `sqlite.py` reuses Memory's admission helpers, `jsonl.py` defines a
   private `MemoryStorage` subclass whose `prepare(batch, seq=None)` runs
   `memory._prepare` (copies resolved, claims, document actions, the
   complete candidate) on its state, with `next_seq` set to `seq` first
   when one is given (recovery replays markers with their own `seq`, gaps
   allowed, never lower, as Pi's `prepareCommit(writes, seq)`), and
   returns the resolved, detached writes and the candidate; `adopt(
   prepared)` installs the candidate under Memory's lock if the state is
   still the one it was prepared on, else raises. Changing `memory.py`
   would move the source digest of 27 pinned manifests
   (`storage-memory-v1`, `storage-sqlite-v1`, `session-documents-v1`, …);
   if a slice finds the subclass cannot work without a change there, it
   lists every manifest whose closure holds `memory.py`, re-hashes them
   and reruns their phases in that slice.

   **Since DE-memidx (2026-12-09)** Memory applies a batch to its one
   state in place and undoes a refused batch from a journal
   (`memory._store`; [the memidx spec](2026-12-09-durable-memidx.md)), so
   `memory._prepare`, which built a complete candidate, is gone. The seam
   keeps its contract: `prepare` applies the batch with `_store` to a
   *candidate* that is a detached copy of the published state
   (`_State.detached()`: every map and index list copied, records shared)
   for a call's first batch and the previous preparation's candidate after
   it; `adopt` swaps that candidate in as one reference assignment. The
   published state is therefore never changed before the markers are
   written: a call that raises before adoption drops the candidate and
   leaves it as it was, and a refused batch is undone on the candidate
   while the batches before it publish (Pi 1.5). `prepare` allocates its
   result before `_store` changes the candidate and `commit` keeps the
   preparations in slots allocated up front, so only an interrupt can
   follow a stored batch. A preparation is stale unless the published
   state is the same object with the same next seq. A refusal that
   `_store` could not fully undo leaves the shared candidate
   `unsettled`: after an earlier preparation of the call, the call raises
   and stores nothing (the earlier batches cannot be published from that
   candidate); as the call's first batch it is an ordinary refusal, the
   candidate dropped; process control always propagates. Either way the
   store stays usable, since neither files nor the published state
   changed. Only the preparation call is classified as a refusal; keeping
   its result is outside that handler. Only the last preparation of a chain can be
   adopted or extended, and `mint_id` replaces Memory's state object, so a
   candidate prepared before a mint is stale. Recovery replays each
   marker in place (`_JsonlMemory.replay`): nothing reads the store before
   its open ends, and a refused marker fails the open. Rejected: applying
   through Memory's journal on the published state and undoing it on a
   failed publication, which would change the published state before its
   markers are written and make a failed publication's undo (itself
   interruptible) part of the poisoning path. Cost: one copy of the maps
   and index lists per commit call (no record or document is copied, no
   index rebuilt), cheaper than the former `_prepare`, which rebuilt every
   index; Memory's own commits cost their writes plus the shifts in the
   index lists they change (the memidx spec's cost).
5. **Memory never runs ahead of the files.** Pi applies each batch to
   memory before it appends and poisons on failure, while reads wait on
   the append. Native prepares the call's batches on one candidate (since
   DE-memidx a detached copy of the published state that each batch is
   applied to in turn, decision 4; Memory's own `commit` applies to its
   live state), appends, and adopts the candidate only after the markers'
   write returned. Any failed
   *publication* operation (a sidecar append or flush, the markers'
   append) poisons the instance, as Pi: `append_file` reports no byte
   count, so a failed append may have left bytes that a later commit at
   the same sequence would contradict. The poisoning window runs from
   the first append to the successful adoption and covers every exit,
   not only `OSError`: any exception (including `KeyboardInterrupt` or
   another `BaseException`) raised after the first append started and
   before adoption completed poisons the instance before it
   propagates, so a caught interrupt can never leave the instance
   serving state older than its files or reusing a published sequence.
   Reclamation operations never
   poison (decision 6). Readers block on
   the backend's lock for the duration of an append, which is Pi's
   observable "reads wait".
6. **One lock; reclamation before the receipts.** The storage is
   synchronous like Memory and SQLite. `commit` holds the lock through
   preparation, append, adoption *and reclamation*, then runs the receipts
   outside it (the port's rule). Pi reclaims after the receipts and relies
   on the Session's single line; native cannot, because a receipt may
   commit again: a delta it adds to a current-only document whose base
   this call is about to reclaim would be lost when the replacement,
   planned before the receipt, renames over the sidecar. Reclaiming
   before the receipts, under the same lock hold, means every replacement
   is computed from, and written against, the state no other commit has
   moved. The replacement keeps the records later batches of the same
   call appended to that file, as Pi's `commit()` does (item 4). A
   reclamation failure is ignored and leaves the store usable (Pi:
   deferred to the next open) and does not delay the receipts beyond the
   attempt. A forked
   child is refused as SQLite refuses one.
7. **Ownership: one writer per directory, SQLite's rules.** Pi has no
   locking; the plan requires "never dual writer". `open_jsonl_storage(
   path, *, mode: "create" | "open", fsync=False)` applies the SQLite
   owner's rules (`ownership.py`, Root decisions D5, D8, D9) to a
   directory, reusing its classifier, registry, fork hook and mode
   helpers and adding a directory variant without changing the SQLite
   owner's behaviour:

   - **Lock.** An exclusive `flock` on a never-deleted `lock` file in
     the directory, opened with `O_NOFOLLOW` (created with `O_EXCL` when
     missing), its descriptor's `fstat` the inode the `lstat` checked; a
     second owner in this process is refused before `flock` (inode
     registry); descriptors are close-on-exec; owners in a forked child
     are poisoned. Shared and network filesystems are refused before
     any filesystem effect (D8).
   - **Modes, as SQLite's (D5).** Missing directories are created
     `0700`; every file the backend creates (`lock`, `main.jsonl`, a
     sidecar's first append, a `.reclaim` write) is created by
     `os.open(..., O_CREAT | O_NOFOLLOW, 0o600)` and `fchmod`ed to
     `0600` before its first byte, whatever the umask, and a created
     directory is `chmod`ed to `0700` right after its `mkdir`
     (`LocalExecutionEnv` would create `0666 & ~umask`). The store
     directory itself must be a directory (by `lstat`, not a symbolic
     link) owned by this user; directories have several links, so no
     link count is checked for it. It is set to `0700` when its mode
     differs, and this is the first step of an open, before the
     listing: a directory this user owns but cannot list (the `0000` a
     restrictive umask and a crash between `mkdir` and `chmod` leave)
     becomes listable, so this mode repair is the one change an open
     that is then refused can have made. An existing store file that
     is a regular file owned by this user with one link is set to
     `0600` when its mode differs, before it is opened; this covers Pi's `0755`/`0644`
     and the `0000` a restrictive umask and a crash between a creation
     and its `fchmod` can leave (the `lock` file included, which is
     fixed by name after the `lstat` check and before it is opened).
     Anything else (a symbolic link, also with a `.reclaim` name, a
     hard link, another owner, a FIFO, socket or device) refuses the
     open before any file is changed. Only POSIX mode bits are
     enforced, as for the SQLite store: ACLs (for example an inherited
     macOS `everyone` grant) are host configuration, neither inspected
     nor changed; `docs/durable-storage-jsonl.md` says so. Diverging
     from the SQLite store's guarantee here would give the product's
     two backends different privacy contracts; an ACL rule, if wanted,
     is one change for both owners.
   - **Only store files in the directory.** Instead of guessing which
     names a filesystem treats as aliases (case folding, Unicode
     normalization, HFS+ ignoring characters such as U+200C), the
     directory is exclusive: listed by a raw enumeration (`os.scandir`,
     every entry including FIFOs, sockets and devices;
     `LocalExecutionEnv.list_dir` omits some kinds), it may hold only
     names the backend generates: `main.jsonl`, `lock`,
     `doc-<id>.jsonl`, `task-<id>.jsonl` and `<sidecar>.reclaim` for
     those, `<id>` the canonical decimal spelling of a safe integer.
     Any other entry refuses the open, so an alias exists only under
     another name and recovery's removal of leftover `.reclaim` files
     never touches an unrelated file. Pi's directories hold only these
     names.
   - **Order of an open.** (1) Classify the path without writing:
     `lstat` of the directory (type, owner) and the filesystem class,
     which needs no read permission on the directory; a refusal here
     changes nothing. (2) Set the directory to `0700` if its mode
     differs. (3) List and check every entry and the explicit-mode
     rules below; a refusal here leaves at most step 2's mode change.
     (4) Set the `lock` file, already checked in step 3 as a regular
     file of this user with one link, to `0600` if its mode differs
     (so a `0000` lock a crash left can be opened), open it and take
     the `flock`. (5) Repeat steps 1–3 authoritatively under the lock,
     set the other store files' modes, and only then recover or
     create. The same
     order holds for `create` (also when it resumes a lock-only
     directory) and `open`; for a missing directory `create` makes it
     in step 2.
   - **Explicit modes (D9), checked twice.** `create` accepts a missing
     directory, an empty one, or one holding only a valid `lock` (a
     `create` killed before its marker), and writes an empty
     `main.jsonl` with `O_EXCL` before anything else; `open` refuses a
     missing directory and one without `main.jsonl`, so a directory of
     sidecars alone is never treated as unconfirmed and truncated (Pi
     treats a missing `main.jsonl` as empty; DE40e declares it). Every
     check runs once before the lock (invalid input changes nothing on
     disk but, at most, the directory's mode, by the order above) and
     again, authoritatively, after the `flock` is held, so of
     two creators that both passed the first check exactly one creates
     the store and the other is refused, possibly leaving only the
     `lock` it created, from which a later `create` resumes.
   - **One writable opener.** Pi's `JsonlStorage.open(directory, fs)`
     over any `FileSystem` would let two callers recover the same next
     sequence and both append a marker for it, so native keeps the
     `FileSystem`-generic constructor private; tests that inject
     failures pass an instrumented wrapper of the factory's file system
     through a private parameter, and the factory still takes the lock
     on the real directory. Pi's recovery lists only sidecar and
     `.reclaim` names, so the `lock` file does not disturb a Pi reader.
     During ownership, replacing or linking store files by another
     actor is outside the contract, as for SQLite's store files
     (`sqlite_connection.py`, "Contract boundary").

   DE40c covers the ownership matrix (below); DE40d adds the crash
   cuts: SIGKILL under umask `0777` between the creation and the
   `fchmod` of `lock` (on the first native open of a Pi store), of a
   sidecar and of a `.reclaim` file, and between `lock` and
   `main.jsonl` in a `create`; each reopen (or resumed `create`)
   succeeds and holds every acknowledged commit.
8. **Durability claims, exactly Pi's, written down.** Without `fsync`:
   every acknowledged commit survives the end of the process (SIGKILL,
   exception) because its bytes are in the page cache; nothing is
   claimed for power, kernel or filesystem failure. With `fsync=True`:
   Pi's flush order (sidecars before the marker, `main.jsonl` before
   destructive reclamation, a temporary replacement before its rename).
   The flush is `FileSystem.flush_file`, `os.fsync`, which on macOS does
   not flush the drive's cache (`F_FULLFSYNC`), the same as Node's
   `fsync` that Pi uses; no directory is flushed, so a new sidecar's name
   or a rename may be lost by a power failure. The docs say so; no test
   claims more than the flush order and process-crash survival. The
   product's SQLite store keeps its stronger `fullfsync` class.
9. **Recovery writes; no read-only open.** Opening truncates torn and
   unconfirmed tails and finishes reclamations, as Pi. That needs the
   owner's lock, so an `open` that cannot get it is refused before any
   file is read; there is no viewer for JSONL (DE43's viewer is SQLite).
10. **No compaction; reopen cost not bounded.** `main.jsonl` is never
    rewritten. Opening reads every file completely (a scan linear in the
    bytes) and then replays every marker in place (decision 4, since
    DE-memidx: no marker copies or rebuilds the state, but an index list
    insertion still shifts the IDs after it, so replay is not linear in
    every history; before it, each marker built a complete candidate
    state, quadratic for a history that grows the state by one record per
    commit). Reclamation bounds only the sidecars. DE40
    records this in the docs, claims no bound and measures nothing
    (DE45 owns throughput).
11. **No cached descriptors.** Every append, flush, truncation and rename
    goes through the `FileSystem` by path, and `LocalExecutionEnv` opens
    and closes a descriptor per call, so no append can reach an unlinked
    inode after a reclamation rename (spec §11.3's "invalidate cached
    file descriptors"). DE40d pins it by inode.
12. **Pi's values, captured.** As DE33b and DE34a: a case list under
    `scripts/durable_reference/` drives Pi's `JsonlStorage` over Node's
    file system on a pinned checkout; the captures under
    `tests/fixtures/durable/` record the commit and the Node version.
    Line-format captures come first (DE40a); DE40e adds the whole-case
    and cross-implementation captures and the phase manifest.
13. **No product exposure (coordinator decision, 2026-12-09).** DE40
    adds a backend and its factory; no CLI option, setting or product
    host opens it, and the product does not offer JSONL as a storage
    choice. SQLite stays the default and the only product backend. The
    choice is revisited at DE41 (product persistence) or DE44, not
    before; DE40 leaves no hook, flag or setting for it.
14. **No pin raised.** `scheduler.py`, `session_core.py`, `session.py`,
    `storage.py`, `memory.py` and the SQLite modules are not changed by
    DE40 (decision 4); its modules are new and join only the new phase's
    closure and the contract tests.
15. **Errors.** `JsonlCorruptionError` subclasses
    `sqlite_schema.StorageCorruption` (one class for a store that is
    damaged, whatever the backend), and its messages name the file and
    line, never stored values. `JsonlStoragePoisonedError` subclasses
    `StorageClosedError` and keeps the first failure as its cause, as
    SQLite's poisoning does. Pi's messages are kept where they quote no
    data.
16. **Replaying reclaimed document records.** A reclaimed sidecar
    record is one that item 5 lets be missing: a `document.create` or
    `document.change` of a current-only document whose content a base
    or retirement of the same document has superseded, where that base
    or retirement is confirmed by a later marker or, for a retirement,
    by the same marker (the contract accepts one create or change of a
    document together with its retirement in one batch, and the
    reclamation of that batch removes the sidecar). Memory's `_prepare` (since DE-memidx `_store`) cannot replay
    such a write without content, so recovery uses one rule and no
    replay-only path: it first scans every marker and sidecar, and each
    reclaimed write is replayed as the same write type with the
    placeholder content `{"kind": "base", "version": 0, "value": {}}`
    (an object, which a materialized document requires; a base, which
    needs no matching version). Every lifecycle check of `_prepare` (`_store`) runs
    as for any write (a change needs a live document, a retired one
    refuses, `createdAt` and `retiredAt` come from the marker's `seq`).
    Memory keeps no history for current-only documents and refuses a
    numeric point for them, and a retired one is not alive at
    `current`, so a placeholder is readable only if no real base
    followed it; after the replay every live document's current content
    must come from a sidecar record, else the open raises
    `JsonlCorruptionError`. DE40b2 covers it, each reopen equal to Memory
    after the same calls and no placeholder visible to any read or
    scan: a reclaimed create with a later base; a reclaimed create and
    deltas, then a retirement in a later call; two bases in separate
    calls with deltas after each (the first base and its deltas
    reclaimed); and same-marker retirements: one batch that creates and
    retires a current-only document, and one that changes an existing
    one and retires it, in both orders, each reopening with no sidecar.
    A batch that creates, changes and retires one document is refused
    as on Memory (two content commands for one ID) and changes nothing.

    **Task records a later terminal write makes optional.** A task write
    replaces the whole record, and Memory accepts a task written live,
    then terminal, then live again, in one call or across calls. A live
    task record is optional exactly when a marker after it (or a later
    write in the same marker) writes that task terminal; recovery skips
    such a write when its record is missing (the later write replaces
    the record either way, and the role and ID counters come out the
    same). Live records after the task's last terminal write stay
    required (in one call the sidecar is not removed at all, by the
    final-state rule below; Pi instead replaces the sidecar with only
    the final live record, so the one-call files and operations differ:
    DE40e pins both layouts, native's sidecar holding every live record
    of the call and no replacement, Pi's holding the final one after a
    `.reclaim` write and rename, as a declared difference). DE40b reopens a task written live, terminal
    and live in three calls, and in three batches of one call, each
    equal to Memory. Pi refuses to reopen both histories; DE40e pins
    that refusal and declares the difference.

    **Document versions.** Memory admits any number the storage port's
    content shape admits as a document version (`0`, `0.5`), while Pi's
    sidecar parser requires a positive safe integer. Native's reader
    checks content with the storage port's rule, so every acknowledged
    commit reopens; Pi's stricter rule is not applied. A version that is
    not a positive safe integer is outside the interoperable subset
    (Pi refuses such a directory) and is a declared difference; DE40b
    commits and reopens versions `0`, `0.5` and `2**53 - 1`, and DE40a's
    parse cases keep every other Pi content check.

    **Reclamation follows the call's final state.** A commit call may
    write a task terminal in one batch and live again in a later batch
    (Memory accepts it and leaves the task live). Native plans every
    removal from the call's last candidate: a task's sidecar is removed
    only if the task is terminal there, and a current-only document's
    only if it is retired there; a replacement keeps every record a
    later batch of the call appended (item 4). DE40b tests a terminal
    then a live write of one task in one call, and the reverse, across
    a reopen; if Pi's capture shows Pi removing the live sidecar, DE40e
    declares the difference (Pi's own reopen would then refuse the
    store).

17. **DE40a candidate chains and decoding.** A preparation may name an
    earlier unpublished preparation. The chain keeps the original published
    state as its adoption guard, so a group can publish once after its marker
    append. The codec reuses SQLite's iterative token grammar to handle the
    full nesting depth of owned values. JSONL supplies its own string and
    number decoding. Integral floats use a fraction even in exponent notation
    (`1.0e+21`) to retain their Python type. The older Memory/SQLite
    comparison phases inherit their common source inventory from the task
    runtime phase. That inventory omits the two private JSONL modules, so
    loading them accidentally in those phases still fails attestation
    (decision 14). Pi's safe-integer checks admit an integral number
    written as `1.0`; the parser accepts it the same way and returns the
    framing numbers it validated (`format`, `seq`, an `ordinal`, the `id`
    of a `task.sidecar`, `document.change` or `document.retire` operation
    or of a document payload) as `int`, so the sequence, ordinals and
    sidecar names replay directly; any other field of an operation is
    left as written. Every stored value (records, task values, contents)
    keeps the numeric type it was written with, so a record ID written
    as `1.0`, which neither implementation writes, passes the line parser
    and is refused by the storage port's exact-integer check when the
    write is rebuilt; DE40b's recovery reports that refusal as
    `JsonlCorruptionError`. The capture driver records the Node version
    it ran under next to the pin.

18. **DE40b decisions (2026-12-09).**

    - **Split.** The reclamation half moved to DE40b2 (the table): DE40b
      never replaces or removes a sidecar after publication, and its
      recovery has no optional records, so a directory Pi reclaimed is
      refused as missing confirmed data until DE40b2. Reason: one review
      loop per coherent half; reclamation and decision 16's replay rules
      depend on each other and land together.
    - **The owner lives in `jsonl.py`.** A new module under `src/` would
      join the task-runtime phase's `PRODUCT_SOURCES` (every source but
      the two JSONL modules) and move its pinned manifests, and
      `ownership.py` is in 26 manifests' closures. So the directory owner
      is private code in `jsonl.py` that reuses `ownership.py`'s
      resolver, classifier, mode helpers, lock diagnostic and registry
      without changing them. The lock is registered as a `_Held` with
      `guard_fd = -1` (no bash guard), so the existing fork hook closes it
      in a child and a second owner here is refused before `flock`; its
      own unlock removes it from the registry.
    - **The lock file is opened `O_CREAT | O_NOFOLLOW`, not `O_EXCL`.**
      Two creators that both passed the first check must meet on one
      inode and let `flock` decide; with `O_EXCL` the loser would fail on
      the name instead. `O_NOFOLLOW`, `fchmod` on the descriptor and the
      `lstat` identity check after the `flock` give the protection the
      exclusive creation was meant for.
    - **A mount point is classified by descriptor.** Step 1 classifies the
      existing ancestor; a store directory on another device is opened and
      classified too, and one that cannot be opened (a `0000` mount point)
      is refused as unclassifiable, still before any effect.
    - **Name rules first.** An entry that is not a store name, a link or a
      non-regular file refuses either mode (`UnsupportedStoragePath`)
      before the explicit-mode rule (`create` on any other store file:
      `StorageExistsError`; `open` without `main.jsonl`:
      `StorageNotFoundError`).
    - **Failures before the first append do not poison.** A path join
      that fails before any byte is appended raises and leaves the
      instance usable (Pi poisons there because its memory already
      applied the batch; native adopts later, decision 5). A failed
      publication raises `JsonlStoragePoisonedError` whose cause is the
      file failure (`RuntimeError("JSONL <action> failed: …")`, Pi's
      `errorFromFile`); a `BaseException` in the window poisons and
      propagates itself; every later call raises a new
      `JsonlStoragePoisonedError` caused by the first failure. No receipt
      is issued by a call that raised.
    - **Replay reads only what Pi's Memory reads.** A marker's main-only
      write is replayed as `{type, value}` (a retirement as `{type, id}`),
      so an extra field DE40a's parser admits does not refuse the open, as
      on Pi. A write the storage port or Memory refuses is
      `JsonlCorruptionError("Invalid committed state at sequence N")`
      with the refusal not chained, since its message may quote data.
    - **Leftover `.reclaim` removal is best-effort**, as Pi's: a failure
      leaves the file for the next open.

19. **DE40b2 implementation decisions (2026-12-09).** Recovery copies the
    retained complete sidecar lines byte for byte. The confirmed marker
    and matching base payload identify where to start, so rewriting a
    retained value or its number spelling is unnecessary. The sequence
    alone identifies a document's base within its file because Memory
    admits one content command per document per batch. For live task
    writes the marker's write index breaks sequence ties because a batch
    can write the same task repeatedly. Recovery confirms and checks the
    kind and ID of any superseded record still present. A missing task
    record is skipped only before that task's last terminal write.

20. **DE40c conformance and ownership (2026-12-09).** The JSONL
    candidate hook wraps entry to `_publish`: every accepted batch has
    been prepared and even a marker-only call has issued no append. The
    reopening test wrapper compares Memory tables, indices, history and
    sequence across every call. It compares a retired current-only
    document by its record because its payload can be reclaimed. The next
    mint after replay follows the largest stored ID because uncommitted
    mints have no marker. Both JSONL factories replay Pi's Memory batch-copy
    trace because JSONL resolves copies through Memory.
    The local factory writes the lock diagnostic after repeating the entry
    and mode checks under the lock. A losing creator can then acquire and
    release the lock without overwriting the winner's diagnostic.
    This slice uses DE40b as its worktree base. Its evidence exercises
    visible history and restart semantics; DE40b2 supplies physical
    reclamation and its crash-independent recovery cases.

21. **DE40d crash oracles (2026-12-09).** Both batches change the same
    document and live task. Each sidecar append therefore contains two
    records, so a cut can preserve just the first record. The seed includes
    a second current-only document so a single reclaiming commit exercises
    both removals and a replacement. Complete marker lines on disk select
    the Memory prefix. A separate uninterrupted call supplies the expected
    file bytes, including reclaimed files' absence. A probe commit checks
    the next sequence. SIGKILL covers process loss under decision 8.
22. **DE40d restart cases.** Run the same assertions on SQLite and JSONL
    for the mixed Session commit and continued IDs, loaded delta counts,
    and a mixed commit killed in its receipt before Session adoption.
    For the scheduler use all eight reservation, checkpoint and close
    cuts, keyed and uncertain effects, repeated kills at reservation and
    effect with restart limits 2 and 5, and healthy owner retirement.
    JSONL observes the task write at Storage entry and receipt so each
    phase runs its normal Session and scheduler path. SQLite keeps its
    transaction hooks for the existing before/after-COMMIT evidence.

23. **DE40e comparison (2026-12-10).**

    - **One step list, two drivers.** The cases are data
      (`jsonl_storage_cases.py`): the Pi driver and the native runner
      interpret the same steps and record the same fields per step
      (`before` and `files` bytes, the mutating file operations in order,
      the commit outcome with receipts, the read value). Reason: the
      comparison is then field by field without a hand-written port per
      case, and a new case lands on both sides at once. Pi's test file
      ports to steps with three adjustments: explicit IDs (Pi's `mintId`
      order) instead of mints, so a step list is static; Pi's
      concurrent reads during an append are left out (native calls are
      synchronous, a declared difference); Pi's `FailingJoin` is the
      `join` failure, which fails every later join.
    - **Read values as JSON text.** Both drivers keep a read value as its
      JSON text and the test parses it. Reason: Pi reads decision 3's big
      integer as `1000000000000000100`, which the repository's strict
      evidence loader refuses as a JSON number.
    - **The native closure is transitive.** The manifest pins every
      repository module `jsonl.py` and `jsonl_format.py` reach through
      their imports, relative or absolute (`codec.py`, `delta_ops.py`,
      `memory.py`, the SQLite modules and `agent/json_values.py`, which
      implements `OwnedJson`, among them); the phase test derives the set,
      so a new import joins the closure or fails. Ancestor package
      `__init__` modules are not followed: they are the product's facade,
      loaded by package path, and would pin the whole product.
    - **The capture's shape is checked.** Output that is not the driver's
      complete record of the scripted steps (every case, one record per
      step with the fields that step kind always has, one run per native
      directory over exactly its steps, the pinned Node version) is
      invalid (exit 2), not a mismatch. The script fails closed: exit 1 is
      reserved for a complete capture that differs, and any other error
      (a shape the checks did not foresee, nesting too deep to walk) is
      exit 2, because a caller reads 1 as evidence of a difference.
    - **Truncation is an operation.** The instrumented file systems record
      `truncate` besides Pi's append, flush, write, rename and remove, so
      recovery's tail truncations are compared in order.
    - **Native's directories are a fixture.** `storage-jsonl-v1.native.json`
      is native's own run; the test requires it to equal what native writes
      now, and the Pi capture opens its directories (`onNative`). Reason:
      the Pi side needs native's bytes as input without running Python in
      the reference runtime.
    - **Declared differences are pinned by value.** Every remaining field
      difference is listed in `storage-jsonl-v1.declared.json` with a
      reason and the SHA-256 of the exact value each side shows; an
      undeclared or vanished difference fails, as in the release 1.5
      declared divergences. Decision 3's mask (numbers as binary64, `-0`
      as `0`, surrogate pairs joined, JavaScript key order) applies only to
      the two value cases.
    - **Pi's messages.** The capture showed native's parser collapsing Pi's
      shape messages into `Invalid commit`, `Invalid writes` and `Invalid
      record`. Decision 15 keeps Pi's messages, so `jsonl_format.py` now
      raises Pi's message per branch (`Invalid commit marker`, `Invalid
      write`, `Invalid <type> write`, `Invalid terminal task write`,
      `Invalid document retirement`, `Invalid task sidecar write`,
      `Invalid document creation`, `Invalid document change`, `Unknown
      write type`, `Invalid sidecar record`, `Invalid live task record`,
      `Invalid document record`, `Invalid document content`, `Unknown
      sidecar record type`); a corrupt-line case per message pins them.
    - **What the capture showed for decision 16.** Pi replaces the sidecar
      after a live, terminal, live history in one call and also after a
      terminal, then live one (a `.reclaim` write and rename keeping the
      final record), and refuses to reopen both and the three-call
      history (`Missing confirmed sidecar record task-2.jsonl at sequence
      2`). Pi *opens* native's one-call directories (they keep every live
      record) and reads the final state; native opens Pi's. Pi also
      refuses its own directory with version `0.5` and a sidecar line with
      version `0`, which native reads (an unconfirmed `0` line is then
      truncated).
    - **P03 and U07.** The phase is their comparison evidence; their rows
      in `coverage.json` and the plan are closed by the coordinator with
      the delivered revision's gates, not by this branch.

24. **Parent acceptance (2026-12-10).** Every acceptance list below holds
    on main at `98e33888`: the DE40 test files ran together (455 passed).
    DE40 is `LANDED` in the evidence ledger and `coverage.json`, with
    bounded native evidence. P03 is recorded as passing in the ledger's
    parity table and the P03 row of `coverage.json`. Its status stays
    `OPEN` there: the coverage index has kept every P row `OPEN` since
    DE01, until the DE45 audit. U07 is recorded as delivered in the
    release 1.5 bridge. No runtime change was needed. All of this is
    acceptance on branch evidence; it becomes formal with the integrated
    gate the coordinator runs before the push.

## DE40a acceptance

`tests/durable/test_durable_jsonl_format.py`, pure functions (no files,
so no Memory/SQLite/JSONL or SIGKILL cases):

- **Pi's lines, captured.** `scripts/durable_reference/jsonl_format_cases.py`
  lists commits over every write type (conversation, entry, submission,
  live and terminal task, document create, change with base and delta,
  retire, a resolved copy) and a value corpus (ASCII and non-ASCII
  strings, every control character, lone and paired surrogates, ` `,
  integers up to 2**53 − 1, floats across the exponent boundaries,
  `-0`, nested empties); a Node script encodes them with Pi's
  `JsonlStorage` encoder (a test-only export through a driver copy, as
  earlier captures); the fixture is
  `tests/fixtures/durable/jsonl-format-v1.expected.json`. Native encodes
  every shared-subset case to Pi's bytes; for each value outside the
  subset (decision 3) the test pins native's bytes; DE40e checks Pi's
  parse of them.
- **Parsing.** Every shape check of Pi's `parseMainMarker`,
  `validateMainOperation`, `parseSidecarRecord` and
  `validateDocumentContent` (except its version rule, decision 16)
  (wrong format, type, `seq < 1`, negative
  ordinal, terminal task in a sidecar, live task in a marker, unknown
  write or payload type, bad content) raises `JsonlCorruptionError`;
  invalid UTF-8 in a complete line raises it with the line number; every
  encoded value decodes back exactly, `int`/`float`, signed zero, big
  integers, an escaped surrogate pair against the astral character and
  key order included (round trip over the corpus).
- **The Memory seam.** `prepare` changes nothing observable, refuses
  with the error Memory's `commit` gives, rejects a `seq` below the next
  one and accepts a gap; `adopt` of a stale preparation raises;
  `memory.py` is byte-identical to the base revision (until DE-memidx,
  decision 4).

Without the change the file fails at import (no `durable.jsonl_format`).

## DE40b acceptance

`tests/durable/test_durable_jsonl.py`, over a temporary directory and
`LocalExecutionEnv`, plus an instrumented `FileSystem` that records
operations and injects a failure before, after or short (half the bytes
written) at the n-th append, flush, truncate, rename or remove. Every item
below that names reclamation, a reclaim operation, decision 6 or decision
16's reclaimed records is DE40b2's acceptance (decision 18); DE40b covers the
rest, plus decision 16's task and version reopen cases, which need no
reclamation:

- **Pi `jsonl-storage.test.ts`, publication and recovery.** Every case
  of "Pico JsonlStorage publication and recovery" and "JsonlStorage
  batches" with Pi's values: publishing before reclaiming current-only
  document and terminal task sidecars; live task replacements ordered by
  ordinal; complete plus torn unconfirmed multi-record appends removed;
  poisoning when an append fails after its batches were prepared (a
  waiting reader gets the poison, not unstored state); preparation
  failures leave the store usable; poisoning and confirmed-only recovery
  after each append failure (calls 1–3, before, after, short); flush
  failures never write a marker; the exact flush order with and without
  `fsync` and `main.jsonl` flushed only to authorize reclamation; base,
  retirement and terminal task reclamation across each rename and remove
  failure and across a failed authorizing flush (deferred) and a failed
  temporary flush; later deltas appended to a replacement sidecar;
  rewindable history never reclaimed; retired task, session and latest
  conversation document sidecars reclaimed; torn UTF-8 tails truncated at
  exact byte offsets and the sequence reused; complete unconfirmed tails
  removed without resurrecting terminal tasks; missing confirmed data,
  a confirmed record after an unconfirmed one, non-increasing sequences,
  invalid confirmed content and malformed complete lines refused at open;
  a batch's markers in one write and a shorter prefix recovered from a
  torn one.
- **Native rules.** Decision 5: every failed publication operation poisons,
  and an exception raised between a successful marker append and
  adoption (an injected `KeyboardInterrupt` at that boundary, caught by
  the test) poisons too: the next read and commit raise
  `JsonlStoragePoisonedError`, and a reopen holds the batch;
  adoption only after the marker write (a reader blocked during the append
  never sees the batch before it is in `main.jsonl`). Decision 6: a
  receipt that commits a delta to the current-only document whose base
  the call reclaimed does not deadlock, and after a reopen the document
  holds that delta; the operation log shows the reclamation before the
  receipt. Decision 15: corruption messages contain no stored value
  (sentinel strings in the corrupted data never appear).
- **Same-call reclamation.** A call of two batches, a new base of a
  current-only document and then a delta to it: the replacement sidecar
  holds both records and a reopen reads the delta (Pi's rule).
- **Reclamation failures do not poison.** After an injected failure of
  each reclamation operation (authorizing flush, temporary write and
  flush, rename, remove), a read and a further commit succeed, and a
  reopen gives the same state.
- **The marker file.** `open` of a directory that has sidecars but no
  `main.jsonl` is refused and every sidecar is byte-identical afterwards.
- **Reclaimed records on replay (decision 16).** Decision 16's reopen
  cases, each equal to Memory after the same calls, with no placeholder
  value visible to any read, scan or history point.
- **Values across reopen.** DE40a's corpus committed in documents and
  entries reads back exactly after a reopen; a `main.jsonl` and sidecar
  holding Pi's spelling `1000000000000000100` open and read
  `1000000000000000128`.

Without the change the file fails at import (no `durable.jsonl`).

## DE40c acceptance

`tests/durable/test_sqlite_storage.py` collects the shared contract. The
additional evidence runs in `test_document_history.py`,
`test_storage_batch_copy_vectors.py`, `test_jsonl_differential.py` and
`test_jsonl_ownership.py` in the same directory.

- **Conformance.** `storage_contract_cases.py` gains the backends `jsonl`
  and `jsonl-reopen` (closed and reopened after every commit, Pi's
  "JsonlStorage across reopen"); every case runs on them with JSONL
  views for the hooks (`state` from the private Memory and a reopen's
  equality, `at_commit` after the call's candidates are prepared and
  before its first publication append of any kind, a sidecar's or,
  for a marker-only call (entry-only or empty batches), the markers'
  append to `main.jsonl`, so a failure raised there refuses the batch with
  nothing written and the backend usable, as the contract's late
  candidate failure case requires; the post-marker cut that poisons
  is a separate private hook used only by DE40b's decision 5 cases;
  a JSONL variant of the late candidate failure case uses a
  marker-only call (an entry-only batch, and an empty one) through
  `Storage.commit` directly, asserts that the call raises the injected
  error and issues no receipt, that the hook fired, `main.jsonl` and every sidecar are byte-identical,
  and the next commit succeeds at the expected sequence,
  `set_next_seq`, `locked`, `replace_authority`); one-instance cases
  exclude the reopening wrapper as for SQLite. `test_document_history.py`,
  the batch cases and `test_storage_batch_copy_vectors.py` (the pinned Pi
  batch-copy trace) run on JSONL too. No case is skipped or xfailed for
  JSONL; a case whose observation is backend-specific gets a JSONL variant
  with the same meaning, listed in the module docstring.
- **Three backends, one outcome.** A seeded workload (at least 200 calls
  of one to three batches over every write type, copies, retirements,
  refusals and scans with cursors) runs on Memory, SQLite and JSONL;
  after every call the receipts, `CommitResult`, every record, scan page
  and document at every retained point are equal; SQLite and JSONL are
  reopened at random points and still equal Memory.
- **The factory's ownership (decision 7).** A second owner in another
  process and in this process is refused; aliases of the path
  (symlinked parent, `..`, relative, case variant) meet the same lock;
  fork and exec leave no lock holder; umask 0 and `0777` still give
  `0700` and `0600`; an existing `0755` directory and `0644`/`0000`
  store files are set to `0700`/`0600` and open, and `create`, commit,
  close and `open` round-trip; a network or shared filesystem is
  refused; a symbolic link (an exact `.reclaim` name included), a hard
  link, a FIFO, a socket or a directory in place of `main.jsonl`,
  `lock` or any sidecar refuses the open and leaves the link and its
  target byte-identical (a sidecar link to a file outside the store
  with a torn tail is not truncated); a case variant, a normalization
  variant and a U+200C variant of a sidecar, of `main.jsonl` and of a
  `.reclaim` name, an unrelated `notes.reclaim` or `notes.txt`, and a
  FIFO named `doc-2.jsonl` each refuse the open with every file
  unchanged; `create` on an existing store, on a directory with any
  other entry, `open` on a missing one and invalid input change
  nothing on disk except, for refusals in step 3 of the order, the
  directory's mode where it was not `0700` (each step-3 refusal case
  runs once with a `0700` directory, asserting no change at all, and
  once with a `0000` one, asserting only the mode moved to `0700`;
  step-1 refusals and an `open` of a missing path change nothing at
  all, a `0000` directory's mode included); `create` resumes from a lock-only directory; a
  creator paused after its first check while another creates,
  commits and closes is refused on resuming, every file unchanged;
  the lock is free after close and after a SIGKILL of the owner.

## DE40d acceptance

`tests/durable/test_jsonl_crash.py`, child processes with bounded
deadlines (the `sqlite_child_support.py` pattern), the child blocked
after the kill as in earlier cut tests:

- **SIGKILL at every file operation.** For a call of two batches with
  two sidecars each, and for a reclaiming commit (base of a current-only
  document, retirement, terminal task), the child SIGKILLs itself right
  before and right after each `FileSystem` operation (each sidecar
  append, each flush, the marker append, the authorizing flush, the
  temporary write and flush, the rename, the remove), with `fsync` off
  and on. After the kill the parent reads the files as they are and
  derives the expected state from them: Memory after exactly the batches
  whose markers are complete lines in `main.jsonl`. The reopened store
  equals it, no unconfirmed record is applied, the files hold no torn or
  unconfirmed tail after the open, and a reclamation cut gives the same
  state with or without the reclaimed file. Independently, every receipt
  the child reported before the kill names a batch that survived (a kill
  right after the marker append may leave all batches confirmed and no
  receipt reported; that is allowed). A further cut kills the child
  inside `receive`, right after it reported the receipt of the first
  batch (and, separately, of the last): the reopened store holds every
  receipted batch.
- **Torn tails, byte by byte.** From a store after a known two-batch call,
  the test truncates the last-appended file at every byte offset of its
  last append (the markers' write, then each sidecar's records with the
  markers absent). Each cut reopens to Memory after the batches whose
  markers remain complete lines (none, or the first batch when the cut
  falls after its marker's newline, or both), never to an error; cutting
  a sidecar record that a complete marker confirms is the only refusal
  (`JsonlCorruptionError`, missing confirmed data).
- **Creation cuts (decision 7).** Under umask `0777`, SIGKILL between
  the `mkdir` and the `chmod` of the store directory in a `create`
  (the `create` resumes), and between the creation and the `fchmod`
  of `lock` on the first native open of
  a Pi store, of a sidecar and of a `.reclaim` file, and between `lock`
  and `main.jsonl` in a `create`: the reopen (or the resumed `create`)
  succeeds and holds every acknowledged commit.
- **Stale descriptors.** After a replacement rename, the next commit's
  append lands in the new sidecar's inode (checked by `os.stat` before
  and after) and the old inode's content is not extended.
- **A Session and a scheduler on JSONL.** The SQLite restart cases that
  use only the Storage port (`test_session_sqlite.py`,
  `test_task_runtime_sqlite.py`, `test_restart_limit_sqlite.py`: the
  cases this slice lists, at least one kill per phase kind) are
  parametrized over a JSONL factory: a child runs the Session on JSONL,
  is SIGKILLed mid-run, and the reopened store resumes to the same
  outcome as on SQLite.

## DE40e acceptance

Phase `storage-jsonl-v1`: the manifest
`tests/fixtures/durable/storage-jsonl-v1.manifest.json` pins Pi's
`storage/jsonl/*.ts`, `storage/memory.ts`, `testing/storage-conformance.ts`,
`test/jsonl-storage.test.ts` and the test support modules, and the native
closure; `scripts/durable_storage_jsonl_comparison.py` reruns the Pi
captures over a verified reference in the pinned runtime and compares them
with the committed fixtures (0 equal, 1 mismatch, 2 invalid):

- **Pi's cases, both sides.** Pi `jsonl-storage.test.ts`'s publication,
  recovery and batch cases as scripted steps; for each step the capture
  records the files' bytes, the operations in order and the reads; native
  runs the same steps and compares: file bytes equal except decision 3's
  values, operation order equal (decision 5 does not change the order),
  reads equal. The only other exceptions are decision 16's task cases,
  pinned with both expected layouts: for a live, terminal, live task in
  one call, Pi's sidecar holds the final record after a `.reclaim`
  write and rename and native's holds every live record with no
  replacement; for both that history and the three-call one, Pi's
  reopen refusal is pinned and native's reopen state is compared with
  Memory.
- **Cross-implementation directories.** Pi writes a directory per
  scenario (every write type, a reclaiming history, torn marker and
  sidecar tails, an unconfirmed tail) and native opens it, recovers it and
  reads Pi's state; native writes the same scenarios (document versions
  positive safe integers, decision 3's interoperable subset) and Pi
  opens them. Native's open sets Pi's default modes to `0700`/`0600`
  (decision 7), which the comparison excludes. Separately, Pi's open of a
  native directory holding a document version `0.5`, and of a
  directory (written by either side) where a task went live, terminal
  and live in one call and in three calls, are pinned refusals with
  Pi's error in the capture; native opens all of them. (The capture
  showed one exception: Pi opens native's one-call directories, which
  keep every live record; decision 23.)
  Both recoveries leave the same `main.jsonl` and sidecar files (bytes
  equal except decision 3's values) and perform the same truncations,
  `.reclaim` removals and reclamations in the same order; the comparison
  excludes only the declared differences below: native's `lock` file
  (created by the factory, never listed by Pi's recovery), the factory's
  mode bits, and the lock and `lstat` operations of decision 7.
- **Negative controls.** An edited capture (a marker byte, an operation
  order) fails; without the decision 3 mask the value case fails; a
  drifted runtime, an unverified reference or invalid Pi output exits 2.
- **Docs.** `docs/durable-storage-jsonl.md`: files and format, the
  publication protocol, recovery, reclamation, decision 8's durability
  claims word for word, ownership, the reopen cost, what Pi does not do.

U07 and P03 pass with this phase: P03's batch-copy item already has its
evidence on Memory and SQLite
([batch copy reference](2026-10-19-durable-execution-evidence.md#batch-copy-reference-2026-11-30),
`test_storage_batch_copy_vectors.py` since DE27a), which DE40c extends to
JSONL; they close with the delivered revision's gates (accepted
2026-12-10, decision 24). P42 stays OPEN (DE41–DE44).

## Evidence each slice brings

| Slice | Memory | SQLite | JSONL | Reopen | Torn tails | SIGKILL | fsync |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DE40a | seam unchanged (all Memory and contract cases) | unchanged | format only | — | parse rules | — | — |
| DE40b | equal after decision 16's task cases | — | Pi's publication and recovery cases | every recovery case | Pi's byte-exact and multi-record cases | — | publication flush order, failures |
| DE40b2 | equal after decision 16's reclaimed histories | — | Pi's reclaim cases | reclaimed records on replay | — | — | authorizing and temporary flushes, deferred reclamation |
| DE40c | differential reference | differential, reopened | every contract case, plain and reopened | `jsonl-reopen` backend | — | owner lock after SIGKILL | — |
| DE40d | replay of the confirmed prefix | same Session and scheduler restart cases | publication, reclamation, inode and creation cuts | state, file bytes and next sequence | each marker and sidecar byte, including confirmed-data refusals | before/after every publication and reclamation operation, first/last receipt, umask 0777 | same operation matrix with flushes enabled |
| DE40e | — | — | Pi vs native, both directions | Pi's and native's recovery of each other's files | Pi-written torn tails | — | Pi's flush order compared |

## Declared differences to Pi (final, DE40e)

Pinned by `tests/fixtures/durable/storage-jsonl-v1.declared.json` where a
case observes them; the others are outside what the comparison records.

- Values outside the shared subset: integral floats, `-0.0`, big
  integers, escaped surrogate pairs and key order are written losslessly
  by native and read by Pi as the nearest JavaScript value (decisions
  2–3); compared through decision 3's mask.
- Ownership: native's factory locks the directory, refuses a second
  owner, shared filesystems, linked or non-regular entries and names
  that are not store names, sets owner-only modes as the SQLite owner
  does, and distinguishes `create` from `open` (decision 7); Pi's `open`
  creates and does not lock. Observed: native's first `create` writes an
  empty `main.jsonl` (`create`); not recorded: the `lock` file, modes and
  the lock and `lstat` operations.
- Adoption timing: native adopts after the marker write (decision 5); Pi
  applies first and poisons on failure. Both poison on every failed
  publication operation; the files and the recovered state are the same.
  A path join that fails after preparation and before the first append
  poisons Pi and not native (decision 18; `join`).
- A value the storage port refuses: Pi's encoder throws `TypeError` on a
  bigint after preparation, native refuses the write when it is built;
  neither stores anything or issues a file operation (`invalid-value`).
- Reclamation runs before the receipts, under the backend's lock
  (decision 6); Pi reclaims after them and relies on the Session's line.
  The file operations are the same.
- Native refuses non-regular or linked store files (decision 7); Pi
  follows them.
- Document versions that are not positive safe integers are written and
  reopened by native and refused by Pi's parser (`version`); a live task
  record superseded by a later terminal write is optional on native's
  replay, and in one call native keeps every live record where Pi
  replaces the sidecar (decision 16; `task-layout`, `task-reopen`).
- No public `FileSystem`-generic writable open, `open` refuses a
  directory without `main.jsonl` or with any entry that is not a store
  name, and `create` needs a missing or empty directory or one holding
  only a valid `lock` (an interrupted `create`, which it resumes;
  decision 7).
- Synchronous calls: native readers block during an append; Pi's
  readers await it.
- Error classes: `JsonlCorruptionError` is a `StorageCorruption`,
  `JsonlStoragePoisonedError` a `StorageClosedError` (decision 15); the
  messages are Pi's.
