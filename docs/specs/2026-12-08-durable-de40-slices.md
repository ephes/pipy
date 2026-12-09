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
all sidecars, then all markers in one write). P03 closes with DE40e when
DE27's batch copy has its own evidence (parity gap row P03); P42 stays
OPEN for DE41–DE44. Docs: a new `docs/durable-storage-jsonl.md` and the
storage sections of [durable reference](../durable-reference.md).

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
   sidecar replaced by that commit's records for it; a retired
   current-only document and a task that turned terminal lose their
   sidecar. Replacement writes `<file>.reclaim`, flushes it when `fsync`
   is on, and renames it over the sidecar; removal unlinks. With `fsync`
   the backend first flushes `main.jsonl` once, so the authorizing marker
   cannot be lost while its reclamation survives; if that flush fails,
   reclamation is deferred. Reclamation is best-effort: its failures are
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
   as after a commit. A torn marker therefore loses exactly the last
   append's commits, and the next commit reuses their sequence numbers.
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
| DE40a | The format and the Memory seam, no files: `jsonl_format.py` (encode markers and sidecar records exactly as Pi, decisions 2–3; parse and validate complete lines with Pi's shape checks; strict UTF-8; `JsonlCorruptionError`), `memory.py` gains `prepare(batch, seq=None) -> PreparedCommit` (resolved, detached writes; the candidate; `seq` at least the next one) and `adopt(prepared)`, with `commit` rewritten on them and no observable change (decision 4). Pi's encode and parse cases; a captured fixture of Pi's line text for a value corpus. | main | Open |
| DE40b | `jsonl.py` `JsonlStorage` over a `FileSystem`: `open` (recovery of item 5), `commit` (item 3, decisions 5–6), reads, `mint_id`, `close`, reclamation (item 4), poisoning (`JsonlStoragePoisonedError`), the `fsync` option; Pi `jsonl-storage.test.ts`'s publication and recovery cases ported with an instrumented `FileSystem` (failures before, after and short at each append, flush, rename and remove). | DE40a | Open |
| DE40c | Conformance and the local factory: `jsonl` and `jsonl-reopen` join `storage_contract_cases.py`'s backends (every case, with JSONL backend hooks), the history and batch cases; a seeded differential workload over Memory, SQLite and JSONL compares the whole stored state after every call and after reopen; `open_jsonl_storage(path, *, mode, fsync=False)` with directory ownership (decision 7). | DE40b | Open |
| DE40d | Crash evidence: real SIGKILL of a child at every file operation of a commit and of a reclamation, with and without `fsync`; the byte-exact torn-tail matrix; stale descriptors after reclamation; a Session and a scheduler run on JSONL killed mid-run and reopened (the SQLite restart cases that use only the port, decision 11). | DE40c | Open |
| DE40e | The pinned comparison and docs: reference phase `storage-jsonl-v1` (Pi's JSONL cases on Pi and native, and directories written by one implementation opened by the other, decision 12), the declared differences, `docs/durable-storage-jsonl.md`; closes U07 and, with DE27's copy evidence, P03. | DE40d | Open |

Order: a, b, c; d and e after c (d first if one worker runs both,
since e's declared differences cite d's cuts). Each slice is sized for
about one worker run. DE40b is the largest (Pi's 907-line backend and
about 40 of its tests); if it runs over, its reclamation half (item 4
and Pi's reclaim cases) moves to a DE40b2 before c.

### Items earlier slices deferred to DE40

| Deferred item | From | Slice |
| --- | --- | --- |
| JSONL batch append: every batch's sidecars, then all markers in one write (U07) | [release 1.5 bridge](2026-11-03-durable-release-1.5-bridge.md), R15-3 | DE40b (append), DE40e (comparison) |
| JSONL sidecars before the marker batch, torn tails, confirmed corruption, reclamation, fsync evidence | [parity gap](2026-11-30-durable-parity-gap.md) P03 | DE40b–d |
| Portable backend for private product data | parity gap P42 | DE40 provides it; product adoption is DE41–DE44 (decision 13) |
| Memory/SQLite/JSONL compared | plan row DE40 | DE40c |

### Overlaps

| Area | Other work | Who takes what |
| --- | --- | --- |
| Storage port, Memory, SQLite | DE02, DE03, R15-3, DE27 (done) | DE40a adds the Memory seam without changing Memory's behaviour or its pinned phase's values (the `storage-memory-v1` closure is re-hashed). `storage.py` and `sqlite*.py` are not changed. |
| Telemetry and reports | DE39 | A poisoned or corrupt JSONL store fails the Session like any Storage error; DE39 reports it as `storage_failed`. DE40 adds no telemetry. |
| Codemode | DE35–DE38 (in progress) | Their run, journal and store documents are ordinary documents; JSONL stores them like any other. No codemode file is touched. |
| Product persistence, legacy import | DE41 (open) | DE41 migrates ordinary JSONL session trees into SQLite; it neither uses nor is used by DE40. The product keeps SQLite (decision 13). A later choice of backend for products is DE41/DE44's. |
| Read-only viewer | DE43 (U56) | Viewer opens stay SQLite. JSONL has no read-only open (recovery writes); decision 9. |
| Session and scheduler | — | Not changed (decision 14). |
| Throughput | DE45 | DE40 measures nothing and claims no performance; reopen cost is linear in history (decision 10). |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Own modules, Pi's structure.** `jsonl_format.py` (lines, shapes,
   errors) and `jsonl.py` (`JsonlStorage`, `open_jsonl_storage`) are new;
   `JsonlStorage` owns a private `MemoryStorage` as Pi's does, so every
   read, scan, cursor, history point and copy is Memory's by
   construction, and Memory's detaching copies are the ownership boundary
   of spec §11.3 (the plan row's "detach").
2. **Pi's file format, byte for byte.** Same file names, field names and
   order, compact separators, one `\n` per line, `FORMAT_VERSION = 1`.
   Strings are written as `JSON.stringify` writes them: non-ASCII
   characters as UTF-8, `"`, `\\` and the control characters `\b \f \n
   \r \t` as short escapes, other controls as `\u00xx` in lower-case hex,
   and a lone surrogate as `\udxxx` (so every file is valid UTF-8, which
   Pi's strict decoder requires and pipy's reader requires too). Finite
   floats use JavaScript's `Number.prototype.toString` spelling (exponent
   from `1e21` and below `1e-6`, `e+`/`e-`), so a value both runtimes
   hold gives the same bytes. A directory one implementation writes is a
   directory the other opens (DE40e proves both directions).
3. **Values outside JavaScript's, kept exact.** Owned values may hold
   what a JavaScript number cannot: integers beyond 2**53 are written
   as their digits, and `-0.0` as `-0` (JavaScript's `JSON.parse` keeps
   that sign; `JSON.stringify` writes `0`). Native reads both back
   exactly, as the SQLite backend does (D1). Pi writes `-0` as `0` and
   rounds big integers when it reads them; DE40e declares both.
4. **Memory's seam: prepare with a sequence, adopt later.**
   `MemoryStorage.prepare(batch, seq=None)` runs everything `_prepare`
   runs today (copies resolved, claims, document actions, the complete
   candidate) and returns the resolved, detached writes and the
   candidate; `seq` defaults to the next one and must not be lower
   (recovery replays markers with their own `seq`, gaps allowed, as Pi).
   `adopt(prepared)` installs the candidate if the state is still the one
   it was prepared on, else raises. `MemoryStorage.commit` uses the two
   and keeps its behaviour; Memory's acceptance and pinned phase are
   unchanged.
5. **Memory never runs ahead of the files.** Pi applies each batch to
   memory before it appends and poisons on failure, while reads wait on
   the append. Native chains the candidates (each batch prepared on the
   previous candidate, as Memory's `commit` does), appends, and adopts the
   last candidate only after the markers' write returned. A failure
   before the marker write starts with nothing written (the first sidecar
   append fails before writing) leaves the store usable; any other
   failure from the first file operation on poisons it, because a
   sidecar or marker may be on disk. Readers block on the backend's lock
   for the duration of an append, which is Pi's observable "reads wait".
6. **One lock, receipts outside, reclamation under the lock.** The
   storage is synchronous like Memory and SQLite. `commit` holds the lock
   through preparation, append and adoption, runs the receipts outside it
   (the port's rule), then takes it again for reclamation, so a direct
   caller's next commit cannot interleave with a rename (Pi relies on the
   Session's single line for that). A forked child is refused as SQLite
   refuses one.
7. **Ownership: one writer per directory.** Pi has no locking; the plan
   requires "never dual writer". `open_jsonl_storage(path, *, mode:
   "create" | "open", fsync=False)` takes an exclusive `flock` on a
   never-deleted `lock` file in the directory, refuses a second owner in
   the process before `flock` (inode registry), closes its descriptors on
   exec and poisons owners in a forked child, refuses shared and network
   filesystems, creates the directory `0700` and new files `0600`
   whatever the umask, and keeps SQLite's explicit modes (D9: `create`
   refuses an existing `main.jsonl` or sidecar, `open` a missing
   directory, and neither touches the disk on invalid input). It reuses
   `ownership.py`'s classifier, registry and fork hook where they fit and
   adds a directory variant; it does not change the SQLite owner's
   behaviour. Pi's recovery lists only sidecar and `.reclaim` names, so
   the `lock` file does not disturb a Pi reader. `JsonlStorage.open(path,
   fs, *, fsync=False)` over a caller's `FileSystem` stays Pi's
   unguarded constructor for tests and other hosts.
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
10. **No compaction, linear reopen.** `main.jsonl` is never rewritten.
    Opening reads every file completely, so its cost is linear in the
    store's history; reclamation bounds only the sidecars. DE40 records
    this in the docs and claims no bound.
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
13. **No product exposure.** DE40 adds a backend and its factory; no
    CLI option, setting or product host opens it. Products keep SQLite
    until an owner decision (open question 1 of the final report).
14. **No pin raised.** `scheduler.py`, `session_core.py`, `session.py`,
    `storage.py` and the SQLite modules are not changed by DE40; the only
    change to an existing module is decision 4's seam in `memory.py`.
15. **Errors.** `JsonlCorruptionError` subclasses
    `sqlite_schema.StorageCorruption` (one class for a store that is
    damaged, whatever the backend), and its messages name the file and
    line, never stored values. `JsonlStoragePoisonedError` subclasses
    `StorageClosedError` and keeps the first failure as its cause, as
    SQLite's poisoning does. Pi's messages are kept where they quote no
    data.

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
  every case to the same bytes except the declared values of decision 3,
  which the test pins.
- **Parsing.** Every shape check of Pi's `parseMainMarker`,
  `validateMainOperation`, `parseSidecarRecord` and
  `validateDocumentContent` (wrong format, type, `seq < 1`, negative
  ordinal, terminal task in a sidecar, live task in a marker, unknown
  write or payload type, bad content) raises `JsonlCorruptionError`;
  invalid UTF-8 in a complete line raises it with the line number; every
  encoded value decodes back exactly (round trip over the corpus).
- **The Memory seam.** `prepare` changes nothing observable, refuses
  with the error Memory's `commit` gives, rejects a `seq` below the next
  one and accepts a gap; `adopt` of a stale preparation raises; every
  `test_memory_storage.py` and contract case still passes unchanged.

Without the change the file fails at import (no `durable.jsonl_format`).

## DE40b acceptance

`tests/durable/test_durable_jsonl.py`, over a temporary directory and
`LocalExecutionEnv`, plus an instrumented `FileSystem` that records
operations and injects a failure before, after or short (half the bytes
written) at the n-th append, flush, truncate, rename or remove:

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
- **Native rules.** Decision 5: a failing first sidecar append that wrote
  nothing leaves the store usable and unchanged; every other failure
  poisons; adoption only after the marker write. Decision 6: a receipt
  that commits again from inside `receive` does not deadlock and sees the
  batch stored. Decision 15: corruption messages contain no stored value
  (sentinel strings in the corrupted data never appear).

Without the change the file fails at import (no `durable.jsonl`).

## DE40c acceptance

- **Conformance.** `storage_contract_cases.py` gains the backends `jsonl`
  and `jsonl-reopen` (closed and reopened after every commit, Pi's
  "JsonlStorage across reopen"); every case runs on them with JSONL
  views for the hooks (`state` from the private Memory and a reopen's
  equality, `at_commit` after the marker write and before adoption,
  `set_next_seq`, `locked`, `replace_authority`); one-instance cases
  exclude the reopening wrapper as for SQLite. `test_document_history.py`
  and the batch cases run on JSONL too. No case is skipped or xfailed for
  JSONL; a case whose observation is backend-specific gets a JSONL variant
  with the same meaning, listed in the module docstring.
- **Three backends, one outcome.** A seeded workload (at least 200 calls
  of one to three batches over every write type, copies, retirements,
  refusals and scans with cursors) runs on Memory, SQLite and JSONL;
  after every call the receipts, `CommitResult`, every record, scan page
  and document at every retained point are equal; SQLite and JSONL are
  reopened at random points and still equal Memory.
- **The factory (decision 7).** A second owner in another process and in
  this process is refused; aliases (symlinked parent, `..`, relative,
  case variant) meet the same lock; fork and exec leave no lock holder;
  umask 0 still gives `0700` and `0600`; a network or shared filesystem
  and a symlinked `main.jsonl` are refused; `create` on an existing store,
  `open` on a missing one and invalid input change nothing on disk; the
  lock is free after close and after a SIGKILL of the owner.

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
  and on. The parent reopens: the state equals Memory's after the
  batches whose receipt the child reported (all of the call's batches
  once the marker append returned, none before), a receipted commit is
  never lost, no unconfirmed record is applied, the files hold no torn or
  unconfirmed tail after the open, and a reclamation cut leaves the same
  state with or without the reclaimed file.
- **Torn tails, byte by byte.** From a store after a known call, the test
  truncates the last-appended file at every byte offset of its last
  append (the marker line, then each sidecar's records with the marker
  absent): every cut reopens to the state before the call, never to an
  error; cutting a sidecar record that a complete marker confirms is the
  only refusal (`JsonlCorruptionError`, missing confirmed data).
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
  reads equal.
- **Cross-implementation directories.** Pi writes a directory per
  scenario (every write type, a reclaiming history, torn marker and
  sidecar tails, an unconfirmed tail) and native opens it, recovers it and
  reads Pi's state; native writes the same scenarios and Pi opens them.
  Both recoveries leave identical files.
- **Negative controls.** An edited capture (a marker byte, an operation
  order) fails; without the decision 3 mask the value case fails; a
  drifted runtime, an unverified reference or invalid Pi output exits 2.
- **Docs.** `docs/durable-storage-jsonl.md`: files and format, the
  publication protocol, recovery, reclamation, decision 8's durability
  claims word for word, ownership, the reopen cost, what Pi does not do.

U07 passes with this phase; P03 passes when DE27's batch-copy evidence
is recorded (the parity gap's remaining P03 item), else it stays OPEN
with only that item. P42 stays OPEN (DE41–DE44).

## Evidence each slice brings

| Slice | Memory | SQLite | JSONL | Reopen | Torn tails | SIGKILL | fsync |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DE40a | seam unchanged (all Memory and contract cases) | unchanged | format only | — | parse rules | — | — |
| DE40b | — | — | Pi's cases | every recovery case | Pi's byte-exact and multi-record cases | — | flush order, failures, deferred reclamation |
| DE40c | differential reference | differential, reopened | every contract case, plain and reopened | `jsonl-reopen` backend | — | owner lock after SIGKILL | — |
| DE40d | expected states | restart cases as baseline | crash cuts, Session on JSONL | after every cut | every byte of the last append | every file operation, fsync off and on | cuts with `fsync=True` |
| DE40e | — | — | Pi vs native, both directions | Pi's and native's recovery of each other's files | Pi-written torn tails | — | Pi's flush order compared |

## Declared differences to Pi (expected; DE40e declares the final list)

- Values outside JavaScript's numbers: native writes `-0` and big
  integers exactly (decision 3).
- Ownership: native's factory locks the directory, refuses a second
  owner, shared filesystems and wrong modes, and distinguishes `create`
  from `open` (decision 7); Pi's `open` creates and does not lock.
  `JsonlStorage.open` over a `FileSystem` behaves as Pi's.
- Poisoning timing: native adopts after the marker write and leaves the
  store usable when the first sidecar append failed before writing
  (decision 5); Pi poisons once a batch applied. The files and the
  recovered state are the same.
- Reclamation runs under the backend's lock after the receipts
  (decision 6); Pi relies on the Session's line.
- Synchronous calls: native readers block during an append; Pi's
  readers await it.
- Error classes: `JsonlCorruptionError` is a `StorageCorruption`,
  `JsonlStoragePoisonedError` a `StorageClosedError` (decision 15).
