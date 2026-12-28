# Portable JSONL storage

`durable/jsonl.py` is the native port of Pi durable 1.5.0's portable JSONL
storage (`packages/durable/src/storage/jsonl/`, pin `f9a26365`). It
implements the same synchronous `Storage` port as Memory and SQLite. The
product does not offer it: no CLI option, setting or product host opens a
JSONL store, and SQLite stays the only product backend
([DE40 decision 13](specs/2026-12-08-durable-de40-slices.md#design-decisions)).
Tests and tools open it with
`open_jsonl_storage(path, mode="create" | "open", fsync=False)`.

## Files and format

A store is one directory:

| File | Holds |
| --- | --- |
| `main.jsonl` | One commit marker per line: `{"format":1,"type":"commit","seq":n,"writes":[...]}` |
| `doc-<id>.jsonl` | The contents of one document incarnation (bases and deltas) |
| `task-<id>.jsonl` | The replacements of one live task |
| `<sidecar>.reclaim` | A replacement being written; removed on the next open |
| `lock` | Native's owner lock (Pi has none and never lists it) |

Conversation, entry and submission writes, retirements and terminal task
writes stay in the marker. A live task write becomes
`{"type":"task.sidecar","id","ordinal"}`, a document creation keeps its
record and becomes `{record, ordinal}`, a document change becomes
`{id, ordinal}`. Their payloads go to the sidecars as
`{"format":1,"type":"record","seq","ordinal","payload"}`. Ordinals count
from zero across one commit's sidecar records. A `document.copy` is resolved
to a creation before it is encoded.

On the values both implementations share, native writes exactly Pi's bytes
(`JSON.stringify` plus `\n`). Outside that subset native writes the exact
value, still valid JSON: an integral float as `1.0`, `-0.0`, an integer
beyond 2**53 − 1 with all its digits, an escaped surrogate pair as two
escapes, and keys in insertion order. Pi reads each of these as the nearest
JavaScript value ([decisions 2–3](specs/2026-12-08-durable-de40-slices.md#design-decisions)).

## Publication

A commit call applies its batches in turn to one candidate, a detached copy
of the published Memory state (maps and index lists copied, records
shared), and stops at the first refused batch, which is undone on the
candidate while the batches before it publish
([decision 4](specs/2026-12-08-durable-de40-slices.md#design-decisions),
[DE-memidx](specs/2026-12-09-durable-memidx.md)). It then appends each affected sidecar
once (the records of all batches for that file in one append), flushes the
sidecars when `fsync` is on, and appends all markers of the call in **one**
write of `main.jsonl` (release 1.5 bridge U07). Memory adopts the candidate (one
reference assignment) only after that write returned, so a reader blocked on the store's lock never
sees state that is not in the files. Any failure from the first append until
the adoption poisons the instance: every later call raises
`JsonlStoragePoisonedError` and the store must be reopened. A failure before
the first append (a refused batch, a failed path join) leaves the instance
usable. Receipts run after the lock is released.

## Reclamation

Under the same lock hold, before the receipts:

- a new base of a current-only document (scope not `conversation`, or
  `history: "latest"`) replaces its sidecar with that base and whatever later
  batches of the call appended to it;
- retiring a current-only document removes its sidecar;
- a task that the call leaves terminal loses its sidecar.

A replacement is written to `<sidecar>.reclaim` and renamed over the
sidecar; a removal unlinks it. With `fsync` the store first flushes
`main.jsonl` once (the marker that authorizes the change) and flushes each
replacement before its rename. Reclamation is best effort: a failure defers
the work, never poisons, and the next open redoes it. Rewindable
conversation history is never reclaimed, and `main.jsonl` is never
compacted.

## Recovery on open

Opening reads every file. A torn final line (no trailing newline) is
truncated in place. Complete lines must be valid UTF-8 and JSON of the right
shape; markers must have strictly increasing sequences and sidecar records
strictly increasing `(seq, ordinal)`. Leftover `.reclaim` files are removed.
Every marker is replayed into Memory with its own sequence, and each
sidecar record it references is confirmed exactly once. A missing confirmed
record refuses the open with `JsonlCorruptionError`, unless a later base or
retirement made it unnecessary, or a later terminal write of the same task
replaced it. Records no marker confirms are an unconfirmed tail and are
truncated; a confirmed record after an unconfirmed one is corruption. Then
reclamation runs as after a commit. A torn marker append keeps its complete
marker lines and loses only the commits of the torn suffix; the next commit
reuses their sequence numbers.

Corruption messages name the file and line and never quote stored data.
They are Pi's messages (`Invalid commit marker`, `Invalid document content`,
`Missing confirmed sidecar record task-2.jsonl at sequence 2`, ...);
`JsonlCorruptionError` is a `StorageCorruption` and
`JsonlStoragePoisonedError` a `StorageClosedError`
([decision 15](specs/2026-12-08-durable-de40-slices.md#design-decisions)).

## Durability

The claims are Pi's, as [decision 8](specs/2026-12-08-durable-de40-slices.md#design-decisions)
states them:

> Without `fsync`: every acknowledged commit survives the end of the process
> (SIGKILL, exception) because its bytes are in the page cache; nothing is
> claimed for power, kernel or filesystem failure. With `fsync=True`: Pi's
> flush order (sidecars before the marker, `main.jsonl` before destructive
> reclamation, a temporary replacement before its rename). The flush is
> `FileSystem.flush_file`, `os.fsync`, which on macOS does not flush the
> drive's cache (`F_FULLFSYNC`), the same as Node's `fsync` that Pi uses; no
> directory is flushed, so a new sidecar's name or a rename may be lost by a
> power failure. The docs say so; no test claims more than the flush order
> and process-crash survival. The product's SQLite store keeps its stronger
> `fullfsync` class.

Pi 1.12 closed the gap this left, and so does pipy: with `fsync=True` the
directory is flushed too (`FileSystem.flush_dir`). It is flushed on open, which
puts every listed sidecar's name on disk, and by a commit that appends to a
sidecar whose name is not known to be there (a new one, or one a reclamation
replaced), after the sidecars and before the marker. So a marker never survives
a power failure that lost the name of a sidecar it confirms, which made the
next open refuse the store. A flush that fails poisons the storage. The names
of the store directory, of missing parents and of `main.jsonl` are flushed when
a store is created, with or without `fsync`.

An acknowledged tail commit can still disappear after a power failure, because
`main.jsonl` is not flushed on publication. A rename or removal is authorized
by markers flushed before it.

## Ownership

Pi has no locking. Native applies the SQLite owner's rules to the directory
([decision 7](specs/2026-12-08-durable-de40-slices.md#design-decisions)):

- an exclusive `flock` on the never-deleted `lock` file; a second owner, in
  this or another process, is refused; owners in a forked child are
  poisoned; shared and network filesystems are refused;
- `create` accepts a missing or empty directory, or one holding only a valid
  `lock` (an interrupted `create`, which it resumes), and writes an empty
  `main.jsonl` first; `open` refuses a missing directory and one without
  `main.jsonl`;
- the directory may hold only the names in the table above; a symbolic or
  hard link, a non-regular file or any other name refuses the open before
  any file changes;
- the directory is kept `0700` and every store file `0600`, whatever the
  umask, including Pi's `0755`/`0644`. Only POSIX mode bits are enforced:
  ACLs (for example an inherited macOS `everyone` grant) are host
  configuration, neither inspected nor changed, as for the SQLite store.

Recovery writes (it truncates tails and finishes reclamation), so there is no
read-only open and no viewer for a JSONL store.

## Cost of reopening

Opening reads every file completely and replays every marker in place on
the Memory state, which nothing reads before the open ends: no marker copies
or rebuilds the state, but an index list insertion still shifts the IDs
after it, so replay is not linear in every history (before DE-memidx each
marker built a complete candidate, quadratic for a history that grows the
state by one record per commit). Reclamation bounds the sidecars, not
`main.jsonl`. No bound is claimed and nothing is measured here (DE45 owns
throughput; [decision 10](specs/2026-12-08-durable-de40-slices.md#design-decisions)).

## What Pi does not do

No cross-process locking or ownership, no explicit create/open distinction
(`open` creates the directory), no compaction of `main.jsonl` and no
read-only open. Pi reclaims after the receipts and relies on the Session's
single line; native reclaims before them under its lock, because a receipt
may commit again
([decision 6](specs/2026-12-08-durable-de40-slices.md#design-decisions)).

## Comparison with Pi (`storage-jsonl-v1`)

The phase runs Pi `jsonl-storage.test.ts`'s publication, recovery and batch
cases as scripted steps (`scripts/durable_reference/jsonl_storage_cases.py`),
plus decision 16's task histories, the values outside the shared subset and
one corrupt line per parser message. For each step it records the files'
bytes, the file operations in order (append, flush, truncate, write, rename,
remove, and flushes of the directory), each commit's outcome and receipts, and each read.
`tests/durable/test_jsonl_storage_comparison.py` compares three views with
Pi's own run: native running every case, native opening every directory Pi
left before an `open` (Pi-written torn and unconfirmed tails and
reclamations included) and Pi opening every directory native wrote. The
flush order, the single marker append and every recovery truncation,
removal and replacement are equal.

The declared differences
(`tests/fixtures/durable/storage-jsonl-v1.declared.json`, each pinned to the
exact value each side shows):

| Difference | Pi | Native |
| --- | --- | --- |
| Values outside the shared subset (decision 3) | writes and reads the nearest JavaScript value | writes the exact value; the comparison maps it to Pi's value |
| A path join fails after preparation | poisoned | refused, usable (decision 18) |
| First open of a new directory, without `fsync` | writes nothing until the first append | `create` writes an empty `main.jsonl` |
| Every open with `fsync` | appends nothing to `main.jsonl` before it flushes the directory, so the file exists | only flushes the directory; `create` has made the file and `open` requires it |
| A value the port refuses (Pi's `1n`) | the encoder throws `TypeError` | the write is refused when it is built; neither stores anything or touches a file |
| A task live, terminal and live again in one call (or terminal, then live) | replaces the sidecar with the final record, then refuses to reopen its own directory | keeps every live record and reopens to Memory's state; each implementation opens the other's directory |
| The same history in three calls | refuses to reopen | reopens to Memory's state |
| A document version that is not a positive safe integer | refuses the line | reads it back (decision 16) |

Not compared: native's `lock` file, the factory's modes and its lock and
`lstat` operations (decision 7), and Pi's concurrent reads during an append
(native's calls are synchronous; a reader blocks on the lock).

Rerun the Pi side over a verified
[current reference](durable-reference.md#the-current-reference-pi-1120) in the
pinned Node:

```sh
uv run python scripts/durable_storage_jsonl_comparison.py \
  --reference "$scratch/current" --output "$scratch/storage-jsonl"
uv run pytest -q tests/durable/test_jsonl_storage_comparison.py \
  tests/durable/test_storage_jsonl_phase.py
```

The script exits 0 when Pi's output equals the committed capture, 1 on a
mismatch and 2 on invalid input (a drifted runtime or closure, an
unverified reference, invalid Pi output) or any other error that kept the
comparison from completing; only a complete capture that differs exits 1. After a native change that moves
native's directories, `uv run python tests/durable/jsonl_storage_runner.py`
rewrites `storage-jsonl-v1.native.json`, and the capture has to be rerun
over the reference, because Pi opens those directories.
