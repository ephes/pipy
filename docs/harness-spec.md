# Coding-Agent Harness Spec

Current durable target (owner decision 2026-12-28): literal Pi release 1.12.0, `145f6b3a1f9239e82e587ad60a17290227ae1b55`; the [1.12 bridge](specs/2026-12-28-durable-release-1.12-bridge.md) lists every change since 1.5.0 and its state. The comparison runner executes that release since 2026-12-29. The previous target (owner decision 2026-11-03) was literal Pi release 1.5.0, `f9a26365568127461c47a07a37dcb42c140a3ac5`. The [1.5 bridge](specs/2026-11-03-durable-release-1.5-bridge.md) inventories every change since release 1.4.0 and records deviation D1: the native Session line stays held through storage instead of adopting upstream group commit. The target before that, literal release 1.4.0 (`4a080252f06caf63a525d7873c5d94d3c23887e0`, owner decision 2026-10-29), is recorded in the [1.4 bridge](specs/2026-10-29-durable-release-1.4-bridge.md), whose required-policy/profile migration and open ClientIdentity/CodeMode obligations carry over. Earlier dated 1.3 and 1.4 evidence below remains historical; no final release outcomes are inferred.

Status: stable design rationale and behavioral invariants for the pipy
harness. For current implementation state and parity status see
[architecture.md](architecture.md) and [pi-parity.md](pi-parity.md).
For forward planning and parity tracks see [backlog.md](backlog.md).

<style>
.mermaid,
.mermaid svg {
  background: transparent !important;
  background-color: transparent !important;
}
</style>

## Goal

Historical bootstrap goal, retained as design rationale (current-status review:
2026-10-18):

Build pipy's own coding-agent harness deliberately, starting with a small
local-first runner that can launch a coding agent, observe a conservative run
lifecycle, and write a durable pipy session record. The harness is intended to
serve both terminal users and headless Python programs that need in-process
agentic workflow support.

The first harness slice is not another session-capture feature by itself. It is
the foundation for pipy's own agent surface:

- a `pipy` CLI for running coding-agent tasks
- an embeddable Python SDK for driving `pipy-native` without the CLI/TUI
- a harness core that owns run lifecycle and status
- adapter boundaries for current external agents
- a native pipy agent runtime behind the same interface
- integration with `pipy-session` for durable, privacy-conscious records

That bootstrap used `pipy-session` for recorder and archive integration. The
shipped native runtime now owns a separate private, full-content
[product session tree](session-tree.md); `pipy-session` remains the optional
[metadata-only workflow archive](session-storage.md). Their formats and privacy
rules belong to those separate contracts. The shipped in-process
[Python SDK](sdk.md) and out-of-process [JSON/RPC automation](automation-rpc.md)
use the native runtime.

## Non-Goals

The capture exclusions below apply to the metadata-only workflow archive.
References to the first or bootstrap slice retain its historical scope; the
linked product-session, SDK and automation contracts govern the shipped runtime.

- Do not build a broad transcript database.
- Do not import raw native transcripts by default.
- Do not store prompts, assistant messages, tool payloads, stdout, stderr,
  secrets, tokens, credentials, private keys, or sensitive personal data by
  default.
- Do not replace Codex, Claude Code, Pi, Aider, Goose, or Continue in the first
  slice.
- Do not implement a full native model/tool loop in the bootstrap slice.
- Do not add multi-agent orchestration, repo maps, indexing, long-running
  daemons, or a web UI yet. (The Pi-style **native product session tree** has
  since shipped as the product session source of truth — a private append-only
  JSONL conversation tree with in-place `/tree` navigation, sibling branches,
  `/fork`/`/clone`, durable `/compact`, branch summaries, and Pi-style startup
  flags; see [session-tree.md](session-tree.md). The metadata-first
  `pipy-session` archive remains a separate summary-safe catalog and is not the
  product session source.)
- Python embedding may reopen one exact durable native product-session tree with
  an explicit workspace and provider. This uses strict durable-tree validation
  and a process-local canonical-path lifetime lease; it does not alter CLI
  recovery behavior, create a workflow-archive record, or provide a
  cross-process lock.
- Do not change the finalized session archive layout documented in
  `docs/session-storage.md`.
- A product web UI remains outside the current runtime scope. Public static
  documentation, its CI build and Read the Docs publication are shipped; see
  [documentation hosting](https://github.com/ephes/pipy/blob/main/CONTRIBUTING.md#documentation-hosting).

An isolated [durable-run prototype](durable-prototype.md) (2026-10-19) explores
persisted admissions and sequential task recovery using native provider/tool
values and experimental SQLite state. It is opt-in through a standalone script,
with no production entry-point, session-store or default behavior change. Its
crash observations do not establish production durable-execution guarantees.
The subsequent [canonical-loop spike](durable-loop-integration.md) replays the
real `AgentLoop` through persisted provider/tool receipts and the existing
product-message projection, with an experimental completed-message observer.
It adds no production loop seam or terminal/UI recovery guarantee.

The owner subsequently authorized the full native durable execution campaign on
2026-10-19. The [implementation plan](specs/2026-10-19-durable-execution-plan.md),
[pinned upstream audit](specs/2026-10-19-durable-upstream-audit.md) and
[evidence ledger](specs/2026-10-19-durable-execution-evidence.md) own that
program: controlled single-run recovery first, then the full durable
scheduler, queues, committed streaming, extension contracts, compaction,
subagent lifetimes, deterministic Python codemode and native product adoption.
The existing JSONL product tree remains the shipped authority until an explicit
migration slice; a durable session will have one complete backend authority,
not JSONL and SQLite writers. Prototype whole-loop receipt replay is evidence
for pure/fixed adapters, not a contract for arbitrary side-effecting hooks.
DE00 landed the isolated evidence import; DE01a and its R1 test-isolation repair
landed the verification-only [pinned reference runner](durable-reference.md).
DE01b1 multi-case and DE01b2 recovery/abort/environment fixtures have landed.
DE01b3a landed with local fresh acceptance/workloads/mapping; DE01b3b landed
mandatory real reference CI and audited selective artifact/pushed-job proof.
DE02a1 landed owned finite values/versioned records and the Storage port.
DE02a2a landed an internal table engine and bounded actual Node/Python table
comparison: one authority, private preparation and one state adoption, including
indices, ancestry, cursors, ownership and deterministic contention proofs. It is
not integrated into the product. DE02a2b landed (`72253352`) current raw-base
create/change/retire, materialization and exact address/scope scans inside that
same candidate/authority, with cumulative bounded Storage acceptance (Opus5.5 HIGH
ISSUES one Suggestion, repaired; Codex gpt-6.1-sol HIGH delta CLEAN; no CI claim),
so DE02a2 and DE02a are delivered. S (DE04b1b2) now adds supplied current
deltas; copy/numeric history/fork materialization remain DE27. DE02b is split b1a→b1b→b2→b3. DE02b1a (landed `992c2102`) adds the private
`native/durable/session.py` owner: one lifecycle object governs the first failure,
report-once, guarded-call registration, the final-stage guard admission seal,
drain and backend-close-once, and a Storage-shaped guard delegates all sixteen
methods unchanged. Reads exempt only `StorageRequestError` or a cancelled caller
view; commit/mint are never exempt; a call underway when another fails ends with
`SessionFailed`; the last call to retire closes the backend. It is not exported and
has no Session/Tx. DE02b1b (landed `cb38caf3`) compares it with the pinned Pi
`SessionImpl` guard through a bounded driver subclass, over real Memory on both
sides, with paired recipes and schema-valid guard mutants; Pi's post-close
line-job seal window, report-versus-outcome order on a healthy close failure and
Python-only `BaseException` handling are explicitly not compared. b2 is split
b2a→b2b. DE02b2a (landed `be6ee84e`) adds the private `native/durable/tx.py` core with
no commit entrypoint and no `Session` name. Each Tx operation is a synchronous
prologue followed by an `async` body that suspends only on `_Io`, one guarded
backend call; an inline sync driver runs the bodies on the thread that created
it. The core enforces Pi's table read phase, final-owner checks and submission
resolution, and originally staged definition-free raw documents. DE04a replaces that
precursor with immutable singleton/family tokens and all three scopes on the
same authority; see [typed current documents](durable-reference.md#typed-current-documents-de04a). Mutable `Draft`/`DraftList` views copy
every placed value and are all revoked at prepare. Value-identical changes write
and publish nothing, and adoption swaps committed values in a cache that never
holds a candidate. DE02b2b (landed `eb1e3ba7`) adds the first exposed internal
`Session` in the private `native/durable/session_core.py`, not exported: the
FIFO mutation line lives inside the b1a owner (no second failure state), and a
sync `commit()` and an async `acommit()` drive the one b2a core. Settlement
follows Pi's `#runCommit` order: health then cancel view at the grant, the
callback, health again, then seal, pending check and drain, prepare, the guarded
commit, adoption (an adoption failure fails the Session and rejects the durable
commit) and synchronous publication, all before the line is left. Release 1.5
keeps this order as [deviation D1](specs/2026-11-03-durable-release-1.5-bridge.md#deviation-d1-the-session-line-stays-held-through-storage):
upstream group commit lets later jobs run while a commit is stored, and the
held line is the legal 1.5 interleaving in which each storage call settles and
publishes before the next job starts. Internal
commit listeners run first and a throw fails the Session while the durable
commit still resolves; host commit and close listeners are contained and
reported. Close seals the line, runs close listeners once, and seals the guard
and closes Storage only once accepted work has drained; a failure closes Storage
only after the line holder leaves. DE02b3 (landed `d2e62390`) is the final
cumulative gate: the [Session commit comparison](durable-reference.md#session-commit-comparison-de02b3)
runs closed recipes against the pinned Pi `SessionImpl` and this Session in both
modes, with a closed map of every original DE02/DE02b cell to paired scenarios or
native tests, so DE02b and DE02 are delivered. DE03 is split a→b→c→d before code.
DE03a (landed `0d37f64a`) adds the private `native/durable/ownership.py` (one owner per
canonical store path through a never-deleted lock sidecar, owner-only files,
shared-filesystem refusal and fork safety) and `native/durable/sqlite_connection.py`
(a minimal verified connection lifecycle); the on-disk contract is in
[Durable SQLite store](session-storage.md#durable-sqlite-store-internal). DE03b
(landed `f6024e56`) adds the private `native/durable/sqlite_schema.py`: schema v1
(Pi's version 2 shape and names plus the Python deltas), the append-only
migration runner, the header identity gate and open-time integrity with the D6
`quick_check` policy. DE03c is split c1→c2: DE03c1 (landed `1563bb68`) adds the private
`native/durable/sqlite.py`, `SqliteStorage` with MemoryStorage's table semantics,
proven by running Memory's own acceptance bodies over Memory, SQLite and SQLite
reopened after every commit; DE03c2 (landed `a2c4c6d`) extends the same authority
to raw-base
documents, revision retention, real write refusals and acknowledgement/process
death cuts (landed `a2c4c6d2`). DE03d is split d1→d2: d1 validates the existing
sync/async Session against real SQLite and a native current-base workload;
d2 owns the paired Pi SQLite oracle, all valid D2(a)–(f) probes and the final
cumulative DE03 gate. No product capability is added by d1.
All original acceptance remains cumulative. Product session formats/defaults stay
unchanged; all P rows remain OPEN.

Python spellings of the Tx core, with no Pi analogue or deliberately narrower:

- Prologues keep Pi's order: open, then the phase rule, then argument ingress.
  A write sets the table-write phase before its arguments are validated, so an
  invalid write still ends the read phase, as in Pi. Ingress is narrower than
  Pi's: an ill-typed ID raises `TypeError` synchronously, before any guarded
  backend call, where a raw Memory `RecordError` would otherwise fail the owner.
- A transaction and its drafts belong to the thread whose driver created them;
  other threads get `TxAffinityError`. A draft checks revocation first, so a
  settled draft read from any thread raises `DraftRevoked` (a `TypeError`, as a
  revoked Pi Proxy throws).
- No caller object reaches a live working tree or runs under the document
  cache lock. Draft equality and membership (`==`, `in`, `index`, `count`,
  `remove`, the `values()`/`items()` views) compare detached copies, so even a
  nested operand sees only copies. Object keys, list indices and slice bounds
  must be exact built-ins, and a value is treated as a draft view only when its
  type is exactly `Draft` or `DraftList`. Typed `Doc`/`DocFamily` tokens store
  canonical built-in policies; the resolver owns every UTF-16 kind/key and ID
  before cache lookup. User initializers execute outside cache/backend locks.
- Actual drafts route mapping/list mutations through one Tracker. Empty
  normalized operations retain the committed snapshot/count; structural
  shift/unshift with nonempty operations writes a delta even if values compare
  equal (Pi `session-documents.test.ts` 190). Loaded updates use the replayed
  owned value for Storage/cache/publication. Creation stores its final object
  as a base. [Checkpoint policy](durable-session-checkpoints.md) selects a base
  and resets the prior delta count on exact true; history remains DE27.
- Asyncio cancellation of an `acommit` caller (DE02b2b) reaches the running
  callback. Before backend admission it is the callback's failure and rolls
  back; after the callback settles, owned settlement cannot be cut. Only an
  explicit cancel view is Pi's abort signal.

Python spellings of the first Session (DE02b2b), with no Pi analogue:

- One core, two drivers. `commit()` runs the callback and settlement inline on
  the calling thread; `acommit()` binds the transaction to the running loop, runs
  each operation eagerly up to its first backend call (as a JS async function
  runs to its first await), sends each guarded backend call to the loop's
  default executor and continues on the loop. An in-flight memoized backend call
  is awaited, never run twice. The Session owns no thread or loop. A capped
  default executor only slows operations: a held call occupies one worker while
  the others continue.
- Transaction affinity. A `SyncTx` and its drafts belong to the committing
  thread, an `AsyncTx` and its drafts to the committing loop's thread; other
  threads get `TxAffinityError`.
- Sync waits never block an event loop. `commit()`, `read_on_line()`, a
  `snapshot()` cache miss, `close()` and `wait_closed()` raise `RuntimeError` on a
  thread with a running event loop; use the `a`-prefixed or `await_closed()`
  forms there.
- A sync callback that returns an awaitable is a callback failure: the commit
  rolls back and raises `TypeError` (a never-started coroutine is closed; a
  caller-owned Future or Task is left alone). `acommit()` awaits a returned
  awaitable until it is a value, as `await change(tx)` flattens promises.
- Handles. `AsyncTx` operations return `TxOp` awaitables whose `await` is
  shielded, so a cancelled awaiter never cancels the owned operation. Prologue
  errors (`TransactionSettled`, `ReadAfterWrite`, argument ingress) raise at call
  time instead of returning a rejected promise.
- Cancellation cuts. A cancel view is checked only when the ticket is granted
  (`CommitCancelled`; the callback never runs) and is ignored once the callback
  runs. `Task.cancel` of a queued `acommit` waiter unqueues it at once, and a
  granted ticket it never used passes the line on. After the callback settles,
  settlement is an owned shielded task: the commit stays durable, adopted and
  published, and only the waiter gets `CancelledError`. A process-control
  exception after backend admission fails the Session, since the outcome is
  unknown.
- Reentry. A Session entry that would queue behind the caller's own line hold
  (`commit`, `acommit`, `read_on_line`, a snapshot miss, `close`, `aclose`),
  called from the holder thread or the holder's caller or settlement task,
  raises `ReentrantSessionCall` before admission or sealing. A task the callback
  spawns queues normally; `request_close()` is allowed anywhere.
- Failure. The first failure rejects every queued ticket at once with
  `SessionFailed` (Pi runs each one into its health check), runs the close
  listeners before the report, and closes Storage only after the holder leaves.
  Close listeners run on the thread that begins close or latches the failure.
- Commit observers. The Session delivers its own listeners, host observers,
  then the scheduler continuations. A host observer receives a tagged document
  change or retirement alongside the table writes. A rejected `advance`
  awaitable reports the original error and ends the observer. Internal and
  close listeners require synchronous callbacks or an existing Future. A process-control exception from any listener fails the
  Session and propagates. The Session's `on_report` sink receives one tagged
  `Report` with the original exception in `error`: `storage_failed` for the
  first Session failure, `listener_error` for a contained listener error, and
  the task, extension and host-callback kinds of
  [durable reports](durable-reports.md) (DE39b). Sink exceptions are
  contained. Listener registries compare callables by identity only.
- Line hand-off and close. Leaving the line and granting the next ticket are
  one locked step whose waker owns the wake-up, so a new entrant never takes a
  queued ticket's turn or loses its wake-up. The line drains only after the
  close listeners started by the first closer have run. A backend close claimed
  on an event-loop thread (by `aclose()` or by a settlement leaving the line) runs
  as owned work in the loop's default executor; elsewhere the claimer runs it.
  No listener reference is released while the owner lock is held, so a
  callable's `__del__` never runs under it. `wait_closed()` and `await_closed()`
  from the line holder raise `ReentrantSessionCall`, like `close()`.
- Close listeners re-entering the Session. As Pi's nested `close()` returns the
  same pending closing promise, `close()` or `aclose()` from inside a close
  listener (on the thread running it) requests close and returns without
  waiting; `request_close()` is always allowed. `wait_closed()` and
  `await_closed()` there raise `ReentrantSessionCall`, since no end exists yet,
  and commits are refused like any commit after the seal.
- Background close work. A backend close claimed on an event-loop thread runs
  in the loop's default executor, and no commit, line leave or drain waits for
  it: a commit returns as soon as it is settled and published. Its outcome is
  shared: the close error and the end reach every `close()`, `aclose()` and
  closed-waiter. Background close work reports process-control exceptions
  (a reporter's) through the loop exception handler; once the loop is closed,
  through `threading.excepthook` (the default prints the traceback to stderr;
  it ignores `SystemExit`), falling back to a stderr traceback if that hook
  fails. The fallback never raises. The exception is not delivered to a
  specific closer. Without a
  running loop the claimer closes inline and a reporter's process-control
  exception propagates to it, as in b1a. So a failing sync `commit()` whose
  thread leaves the line returns only after it has run the claimed backend close:
  its outcome and the storage effect order match Pi, but Pi settles the commit
  before its close job runs, so only the moment the caller sees the rejection
  differs. A backend close must therefore never wait for the failing caller's
  post-commit work. A drain after a callback failure never lets a close error
  replace the callback's error.
- Waits. `aclose()` and `await_closed()` take no cancel view: cancelling the
  awaiting task gives the wait up and, like a cancelled or timed-out `close()`,
  never undoes the seal, the drain or the Storage close.

Python spellings of the durable SQLite ownership (DE03a). Pi durable has no path
lock, file modes or filesystem checks ("One process owns a storage at a time;
there is no cross-process locking"), so these rules are pipy's own:

- One owner per canonical path. `open_owned_database(path, mode=..., durability=...)`
  admits an exact `str` path only: a `PurePosixPath` can carry a `str` subclass
  whose hooks run while it is converted, so callers convert paths themselves.
  The owner holds a non-blocking exclusive `flock` on the never-deleted
  `<db>.lock` from opening until it closes. A second owner in another process,
  or in this process through any alias, is refused at once
  (`StorageOwnershipError`); an in-process registry of lock inodes and
  claimed database inodes refuses it before `flock` is asked, and before any
  descriptor opens the owned database. Lock contents are diagnostics only.
  DE16i also requires a second private flock on `<database>-wal-shm`. Bash
  descendants may hold it after the host exits. Writable openers report
  contention until the last holder closes it.
  [Guard lifetime and diagnostics](durable-tools.md#closing-a-running-posix-bash-tool-de16i)
- Explicit `create` and `open`, where Pi opens or creates and runs `mkdir -p`
  without modes. `create` refuses an existing database or stale SQLite sidecar
  and removes the database it made if a later step fails, including the flush
  of its directory entry. `open` checks the database header itself and refuses
  anything but a WAL database, and any rollback journal, before SQLite reads
  the file, so a refusal never lets SQLite roll a hot journal back. Refused
  input, a refused file or a missing path has no filesystem effect.
- Owner-only files; links, other users' files and shared filesystems are
  refused, as the [storage document](session-storage.md#durable-sqlite-store-internal)
  describes. Durability `full` (synchronous FULL, plus `fullfsync` on macOS) is
  the default; `normal` is Pi's class, for parity and benchmark runs.
- `secure_delete=ON` on every platform, read back like every other setting
  (Root decision; Ubuntu's SQLite enables it by default, the macOS development
  build does not), so deleted rows and freed pages are zeroed. In WAL mode the
  database file holds the earlier page images until a checkpoint copies the
  zeroed pages in, and write-ahead-log frames written before a deletion keep
  them until a checkpoint truncates the log, as every clean close does.
- Close order: Pi's TRUNCATE checkpoint, then the connection close, then the
  lock release, each in `finally`; a repeated close raises the first close's
  error again. Users of the raw connection (the DE03c Storage) serialize with
  `close()`.
- POSIX record locks, an invariant for every DE03 slice (DE03b's identity gate
  reads the header in the same gate; its read-only validation connection after
  an unclean shutdown closes before the owner connects): closing any
  descriptor of a file releases every
  POSIX record lock the process holds on it, SQLite's included, whichever
  descriptor took them. So pipy never opens a descriptor of a store file
  another owner in this process holds:
  - A second open whose lock inode or database inode (by `lstat`) is owned in
    this process is refused before any descriptor on a store file is opened.
  - Every owner claims its database inode in the registry before it connects,
    and a claim never moves to another inode. A created database is a new
    `O_EXCL` inode, claimed before it is written.
  - As belt and braces, every descriptor on an existing store file (database,
    sidecar or lock file) is opened under the registry lock and identified by
    `fstat` first. One that reached a database another owner here claimed is
    parked on that owner and closed only in the registry lock hold that drops
    that claim, after the owner's connection is closed.
  - Closing another descriptor of the lock file never releases its `flock`,
    which belongs to one open file description (natively on the allowed local
    filesystems; Linux emulates `flock` with POSIX locks on NFS, which is
    refused).
  - A second SQLite connection to an owned store from the owning process is
    outside the contract.
- Contract boundary. The store directory is private to the owning user (owned by
  that user, mode `0700`; missing directories are created that way, and keeping
  an existing one private is the caller's part). While any owner holds a store,
  from the moment an open or create of it starts until its close has completed,
  renaming, replacing, hard-linking or deleting any store file (the database,
  its `-wal`, `-shm` and `-journal`, and the lock file), by any actor, is
  outside the contract. pipy detects some of these cases on a best-effort basis
  (the identity checks under the lock, after connecting and after configuration;
  the parking of descriptors that reach a claimed database; the re-check before
  each unlink of a failed create) but guarantees nothing about them. SQLite's
  own guidance is the same: do not rename, unlink or replace an open database or
  its journal. With the store files left in place, the guarantees hold: one
  owner per store across processes and within the process, owner-only file
  modes, no descriptor of a store file held by another owner in this process is
  ever closed by pipy, and invalid input, an `open` of a missing path and a
  store refused before its lock is taken have no filesystem effect. Pi durable
  1.3.0 has no cross-process locking at all, so this remains strictly stronger
  than the reference. (Review rounds 2 to 5: the round-2 finding, a header read
  that opened the owned database before the registry check, needed no rename and
  is fixed; the later findings needed store files renamed or replaced while a
  store was held, which this boundary leaves to best-effort detection, so the
  round-3 descriptor scan was removed.)
- Fork. The registry lock is held across `fork()`. The child closes its copy of
  every lock (never `LOCK_UN`), every inherited owner raises
  `StorageForkedError` there (its `close()` does nothing), and inherited
  connections are pinned so the child never finalizes them: finalizing one
  after the owner's clean close deletes a later owner's WAL by name, losing its
  committed transactions (probed on macOS and Linux).

Python spellings of the durable SQLite schema (DE03b, `native/durable/sqlite_schema.py`).
Schema versions are pipy's own, so the migration and integrity tests are
native-only:

- The immutable schema-v1 layout is Pi durable 1.3.0's SQLite schema version 2 with Pi's names and no
  prefix, plus the Python deltas: `BLOB` payload columns (`record`, revision
  `content`) and revision `version` (lossless JSON, D1), an `INTEGER` `next_id`,
  the `submission_requests` last-writer table (D2) and the header identity
  (application ID `0x50495059`, `user_version` equal to the schema version). A
  test derives the v1 statements from Pi's pinned DDL plus exactly these deltas.
- `MIGRATIONS` is an immutable, append-only tuple of `Migration(version,
  statements)` with contiguous versions from 1, checked before any SQL with Pi
  chord's message. `apply_migrations` runs every pending version in one `BEGIN
  IMMEDIATE` transaction with the version bumps (and, at version 1, the
  application ID); an error rolls back and propagates unchanged, a failed
  rollback raises `SqliteRollbackError` carrying both errors, and a newer store
  raises `NewerStoreError` with Pi's message.
- No silent adoption: `open` refuses what an interrupted `create` left
  (`InterruptedCreateError`) and the storage document gives the manual
  procedure, where Pi opens or creates and would adopt the file.
- Open-time integrity is stricter than Pi's metadata-row check: the header gate
  refuses foreign, newer and interrupted files before SQLite opens them;
  `validate_store` requires the exact `sqlite_schema` objects (replayed in memory),
  equal versions and counters in range; `quick_check` runs only after an
  unclean shutdown (D6), on a read-only connection that never checkpoints, so a
  refusal leaves the database and `-wal` bytes unchanged. Damage raises
  `StorageCorruption`, a `RuntimeError` and never a request error; nothing is
  repaired. `damage_as_corruption` turns SQLite's own corruption errors
  (`SQLITE_CORRUPT` with its extended codes, `SQLITE_NOTADB`, read from
  `sqlite_errorcode`; an error without a code is never converted) into
  `StorageCorruption` around every step of opening, migrating, validating and
  closing a store, after the usual cleanup; the DE03c Storage wraps its own
  statements on the raw connection in it too.
- Semantic schema2 appends `Migration(2, ())`: stored delta meaning changes
  without changing v1 DDL or existing base bytes. The actual delivered older
  opener refuses both checkpointed and WAL-only version2 before writing.
  [Supplied current deltas](durable-current-deltas.md) are S (DE04b1b2);
  actual Draft/Tx/checkpoint/cache/publication integration remains J, and full
  history/as-of/fork/migrations remain DE27.

Python spellings of the durable SQLite Storage (DE03c, `native/durable/sqlite.py`):

- `open_sqlite_storage(path, mode=..., durability=...)` wraps an owned store in
  `SqliteStorage`, which has MemoryStorage's sixteen signatures (a test compares
  them) and its semantics for the four tables. `tests/durable/storage_contract_cases.py`
  runs Memory's own acceptance bodies over Memory, SQLite and SQLite reopened
  after every commit (Pi's `ReopeningStorage`); bodies that observe Memory
  internals have variants that observe the same through backend hooks. Memory
  applies a batch in place with sorted index lists and undoes a refused one
  from a journal, so a commit no longer rebuilds or copies the whole store
  ([DE-memidx](specs/2026-12-09-durable-memidx.md)). Document
  create/base-change/retire operations participate in mixed commits (DE03c2).
  S (DE04b1b2) adds supplied current delta batches with sequential detached
  object-root application, actual operation persistence and exact committed tail
  counts. A matching-version base is required; even empty supplied delta
  commands count, and a base resets the count. Required base/tail replay uses
  one read snapshot and checks every reached row. Current-only reset/retirement
  reclaim revisions; rewindable older rows remain retained. Cold reconstruction
  costs O(required tail), with possible quadratic cumulative repeated replay;
  there is no forced base or hidden cache. Copy/numeric history remain DE27.
- Where Pi's backends disagree, Memory wins (D2): the last writer of a request
  ID wins without fallback (`submission_requests`), descending scans include
  2^53−1, raw limits keep Memory's page shapes and errors (its own `_page`), and
  a dangling parent raises `KeyError` where Memory's walk reads it. Ingress
  reuses Memory's admission helpers. The paired probe against Pi SQLite stays
  open (DE03d).
- One non-reentrant lock per instance around every method; reads of several
  statements run in one read transaction. A forked child is refused before that
  lock, as DE03a's owners refuse it before theirs (`StorageForkedError`;
  `close` returns), so it never waits for a lock a parent thread held at
  `fork()`. A commit follows Pi's order inside
  `BEGIN IMMEDIATE`, rolls back only while a transaction is open, and adopts the
  in-memory ID counter only after `COMMIT` returned (a private after-COMMIT
  seam models acknowledgement loss after that adoption; as in Pi, IDs minted but
  never committed can be minted again after a reopen). An error from `COMMIT`
  (D4) or a failed rollback (`SqliteRollbackError`) poisons the instance: later
  calls raise `StorageClosedError` until it is closed and the store reopened.
- Payloads are compact JSON text in surrogatepass UTF-8 `BLOB`s, the text
  `json.dumps` writes but written and read without recursion; indexed strings
  are ASCII JSON (UTF-16 identity). Every read of a row re-validates the
  record, cross-checks its index columns and, for an entry, its commit
  sequence. Every column is read with its storage class
  (`sqlite_schema.typed_columns` and `typed_values`), which must be exactly
  one its declared type allows (`integer`, `text` or `blob`, `null` only where
  nullable) before anything is decoded; the request bindings, ID claims,
  SQLite's schema rows, the schema version and the counters are read the same
  way. No stored value goes through `sqlite3`'s own text decoding (whose error
  is not SQLite's and quotes the text): text is read as bytes and decoded
  strictly. Every statement runs inside `damage_as_corruption`: damage is
  `StorageCorruption`, never a request error.

The bounded Storage port admits document points by exact built-in type before
comparison/coercion/hash/repr. Foreign objects and str/int subclasses cannot run
callbacks under the single authority. Owned DTO admission precedes backend use;
closed refusal still linearizes under that authority. Numeric points remain
unsupported history; raw content versions remain a distinct finite-number domain.

## Design Principles

- Local first. Runs execute from a local workspace and local state remains under
  user control.
- Small core, explicit adapters. The harness owns lifecycle; adapters own how a
  native agent is invoked and observed.
- Conservative capture. Store metadata and summaries that help future work, not
  raw conversations or command output.
- Native stores stay native. When an agent already keeps its own transcript,
  pipy may reference that native record without copying its contents.
- One lifecycle vocabulary. Codex, Claude, Pi, and future pipy-native runs should
  normalize into the same small event vocabulary where possible.
- Testable first slice. The initial implementation should be runnable with fake
  subprocess adapters and temporary session roots.
- Standard library first. New dependencies need a clear near-term payoff.

## Core Concepts

### Task

A user-requested unit of work. In the first slice, a task is just metadata plus
the external command being run. Later it may include structured prompts,
permissions, workspace policy, expected outputs, or evaluation criteria.

`slug` is a human-facing label and filename component. It is not the stable
identity of a run.

Suggested fields:

- `slug`
- `goal` or short description
- `workspace`
- `agent`
- `created_at`

### Agent

The logical agent selected for the task, such as `codex`, `claude`, `pi`, or
future `pipy-native`.

An agent is not the same as an adapter. The agent is the product-facing choice;
the adapter is the implementation that knows how to run it.

### Agent Port

The protocol the Runner calls to execute an agent. The port is stable harness
surface; adapters are concrete implementations behind it.

Suggested methods:

- `prepare(task, command, cwd) -> PreparedRun`
- `run(prepared, event_sink) -> AdapterResult`

### Adapter

The concrete implementation behind the harness agent port, such as a
subprocess-backed adapter, Codex adapter, Claude adapter, or future pipy-native
runtime adapter.

Responsibilities:

- validate that the native command can be run
- construct the process invocation or hook behavior
- normalize observable lifecycle events into harness events
- optionally report a native session reference
- return exit status and timing

Non-responsibilities:

- storing pipy records directly
- importing raw transcripts by default
- deciding long-term product policy

Adapters report events; the Runner records them. No adapter may mutate a pipy
session record directly.

### Run

One execution of a task through one adapter.

`run_id` is the stable identity of the execution and should be generated by the
Runner before recording starts. `slug` remains a display label and filename
component. Multiple runs may share the same slug.

Aggregate boundary: one Run equals one durable pipy record file and one recorder
unit of work. Only the owning Runner mutates that record.

Suggested fields:

- `run_id`
- `task`
- `agent`
- `adapter`
- `workspace`
- `status`
- `started_at`
- `ended_at`
- `exit_code`
- `session_record`

`session_record` should be a small structured reference to the pipy-side record,
not the raw record body. Suggested fields: active path while running, finalized
JSONL path after finalize, optional Markdown summary path, and capture marker.

### Run Event

A privacy-safe event emitted by the harness or adapter. Run events are not raw
native transcript events. They should be stable enough to support later UI,
search, and analysis.

Every harness event should carry:

- `event_id`: stable unique identifier within the run record
- `run_id`: stable run identity
- `sequence`: monotonically increasing integer assigned by the Runner
- `timestamp`: ISO-8601 timestamp

The first recorded event should also include `harness_protocol_version`. Start
versioning records in the first slice so finalized JSONL files do not need
in-place migration later.

Initial event vocabulary:

- `harness.run.started`
- `harness.run.completed`
- `harness.run.adapter_failed`
- `harness.run.exception`
- `harness.run.aborted`
- `agent.process.started`
- `agent.process.exited`
- `agent.native_session.referenced`
- `workspace.files.changed`
- `verification.performed`
- `session.finalized`

`session.finalized` is a harness lifecycle event. It is appended by the Runner
after the recorder rename succeeds, as the final mutation before the finalized
archive is returned to callers.

Potential later events:

- `agent.turn.started`
- `agent.turn.completed`
- `agent.tool.observed`
- `agent.approval.requested`
- `agent.approval.resolved`
- `agent.idle`
- `artifact.created`

### Artifact

A durable output from the run. In the first slice this should mean only safe,
explicit artifacts such as a generated file path or final summary path. It
should not mean raw stdout/stderr, prompts, assistant messages, tool payloads,
or diffs.

### Native Session Reference

A metadata-only reference to an external agent's own session record.

Allowed by default:

- source filename
- source file size
- source mtime
- hash of resolved absolute path
- whether raw content was imported: always `false` by default

Disallowed by default:

- absolute source path
- raw native transcript body
- prompt text
- assistant text
- tool args/results

### Pipy Session Record

The durable pipy-side run record stored through `pipy-session`. It is a summary
and event trail for future review, not a complete transcript.

## Capture Policy

Capture policy is a value object passed to the Runner rather than a set
of scattered flags.

Suggested fields:

- `record_argv`: default `false`
- `record_stdout`: default `false`
- `record_stderr`: default `false`
- `record_file_paths`: default `false`, set by `--record-files`
- `import_raw_transcript`: default `false`
- `workspace_path_mode`: `basename_and_hash` by default

## Recorder Unit of Work

Treat the recorder integration as a unit of work:

```text
with recorder.session(run) as session:
    session.append(...)
```

The concrete API may differ, but the semantics should be the same: initialize an
active record, append lifecycle events while the run is active, and finalize the
record exactly once on success, failure, abort, or adapter exception. Finalize
failure should be explicit rather than silently returning a successful run.

## Adapter Boundary

This section describes the concrete data exchanged through the `AgentPort`
methods defined above.

`PreparedRun` should include:

- display-safe command label
- executable name
- resolved working directory
- redacted or omitted argv metadata

`AdapterResult` should include:

- status
- exit code
- start/end timestamps or duration
- optional native session reference
- safe changed-file paths if collected

The event sink is Runner-owned. It may assign `event_id` and `sequence` before
appending to the recorder. A concrete adapter should not expose full command
output to the recorder. It may stream the native process to the user's terminal.

Concrete adapter examples:

- `SubprocessAdapter`
- `CodexAdapter`
- `ClaudeAdapter`
- `PipyNativeAdapter`

### Native Runtime Bootstrap

The native bootstrap slice adds `PipyNativeAdapter` behind the same
`AgentPort`. It does not shell out to Codex, Claude, Pi, or another coding-agent
CLI. The adapter prepares one native turn and constructs the
`NativeHarnessCompatibilityRuntime` (the Slice 10 name for the former
`NativeAgentSession`). This path is explicitly the metadata-first `pipy run` /
narrow Python SDK compatibility contract, not another canonical coding-agent
loop. It delegates provider completion to the canonical
`ProviderTurnExecutor`, invokes deterministic no-op or bounded read-only tools
only through supported pipy-owned intent data, and can run injected supervised
patch apply plus allowlisted verification boundaries only when explicit
pipy-owned request and gate objects are supplied by control flow.

The deterministic `fake` provider remains the default for tests and smoke runs.
It is not a production AI provider and it does not require credentials. A smoke
run is:

```sh
uv run pipy run --agent pipy-native --slug native-smoke --goal "Native bootstrap smoke"
```

The first real provider is the OpenAI Responses API provider. It is selected
explicitly, reads credentials from `OPENAI_API_KEY`, requires `--native-model`,
sends pipy's internally built system prompt as the first `input` item in the
instruction role (Pi's shape, SYS1c) followed by the short native goal as a
user item, and requests `store: false`:

```sh
uv run pipy run --agent pipy-native --native-provider openai --native-model <model> --slug openai-smoke --goal "Say hello briefly"
```

The OpenAI provider uses a small injectable standard-library HTTP boundary so
tests can provide fake responses without live credentials or network access. It
does not enable built-in tools, function calling, web search, file search, code
interpreter, computer use, conversation state, background mode, model fallback,
or OAuth in this compatibility surface. Provider completion now uses the default
Responses SSE path; caller-managed retries retain their separate policy.

That transport boundary is owned by `pipy_harness.native.http`: it holds the
injectable `JsonHTTPClient`/`JsonResponse` contract, the cancellable
`open_url_cancellable`/`urlopen_read_cancellable` request execution that lets an
Escape/Ctrl-C during a turn shut the in-flight socket down, the JSON body
decoder, and the safe usage-field extractors. It also owns the shared
`UrllibJsonHTTPClient` that every plain-JSON adapter reuses (configured per
provider with a label plus its status/transport/parse error classes) and the
shared `ProviderHTTPError` base whose declarative `from_http_error` normalizes an
HTTP-status failure into each provider's error metadata. Each plain-JSON adapter
provides a `<provider>_http_client()` factory and reparents its named error
types as thin `ProviderHTTPError` subclasses; the remaining `_provider_helpers`
module owns result/tool serialization and the `HarnessStatus.FAILED` result
builder. The Anthropic Messages and Amazon Bedrock adapters share the same
`UrllibJsonHTTPClient`/`ProviderHTTPError` base (via `anthropic_http_client()` /
`bedrock_http_client()`) and the shared `extract_anthropic_usage` usage
extractor; Bedrock still computes AWS SigV4 signing in the adapter before the
shared client sends, and `BedrockHTTPStatusError` keeps its own `from_http_error`
because the Bedrock error envelope is a top-level `message`/`__type` shape rather
than the shared nested-`error` shape. The OpenAI Codex subscription adapter
(its own SSE/OAuth/WebSocket transports) reuses the same `ProviderHTTPError`
base plus shared streaming/retry primitives: `SsePayloadStream` owns response
closure and cancellation checks around the unchanged `iter_sse_event_payloads`
line-framer, which splits a streaming response into raw event-payload strings;
`transport_exception_retryable` classifies recognized network exceptions. The
payload stream closes on EOF, read failure, cancellation or explicit close,
including before its first read. Codex keeps JSON/event decoding and closes its
event iterator on every parser exit. Codex still owns its own
`OpenAICodexHTTPStatusError.from_http_error`, its domain retry classifier, and
its retry/fallback loop.

The `openai-responses` and `azure-openai-responses` adapters use
`SsePayloadStream`, with a Responses-family consumer in
`native/providers/responses_stream.py`. Catalog
construction selects SSE by default for OpenAI, xAI, Copilot Responses, Azure and
custom rows naming those APIs; explicitly injected `JsonHTTPClient` instances
retain buffered request bytes, without `stream: true`. Azure retains its own
URL/deployment/API-version, auth, cache and replay configuration. The consumer
forwards text/reasoning deltas, accepts the first terminal without waiting for
EOF, reconciles final content/signatures and
usage without re-emitting deltas, and rejects executable calls missing their
output-item completion. Failures and cancellation retain non-executable partial
history. Safe event-received/error metadata supports caller-managed fresh
attempts even after partial output; the consumer performs no internal retries.
Local sink failures retain their exception identity and never become retryable
provider failures. Status-error body decoding honors cancellation and closes its
response even when shutdown appears as EOF instead of a read exception.
Codex's event/authentication/WebSocket/retry policies remain separate. See the
[capability evidence](provider-capabilities.md#ordinary-responses-sse-evidence)
for deterministic wire/mode tests and the separate live-evidence boundary.

Native provider/model ids and coarse capability flags are registered in
`pipy_harness.native.provider_registry`. The registry owns default models,
credential/local availability checks, whether one-shot `pipy run` can omit
`--native-model`, auto-default eligibility, and the conservative
`supports_tool_calls` flag used by the REPL mode resolver and model selector.
Provider construction remains explicit in the CLI boundary so each concrete
adapter still decides how to call its upstream API.

Generic Chat reasoning capture/replay is owned by
`native/providers/chat_reasoning.py`: first nonempty scalar field, finite
structured detail validation, completed-array order and import-only legacy
encrypted fallback. `chat_completions_wire.py` assembles ordered final content
and supplies an exact `ReplayTarget`; `_provider_helpers.py` retains portable
tool/message serialization. OpenAI-compatible, OpenRouter and Cloudflare
results record `api="openai-completions"` and ordered blocks. Construction
resolves only the two focused reasoning transcript flags alongside existing
system-message compat. No new transport, event schema, storage migration or
agent-loop owner is introduced. Details are replay metadata, not synthetic
display text, and foreign provider/API/model projection strips them without
rewriting storage.

Mistral's `native/providers/mistral_wire.py` separately owns ordered native
thinking/text capture and assistant content arrays. Shared Chat composition
selects it explicitly for canonical `mistral-conversations` provenance, keeping
generic defaults and empty-assistant omission unchanged. Capture is unsigned;
exact-target nonblank thinking replays without opaque signatures and with
`prefix:false`. Catalog routing stays `mistral`, using the existing Chat
Completions endpoint, buffered JSON, auth, tools/images and usage/error owners.

The second real provider is the OpenRouter Chat Completions provider. It is
selected explicitly, reads credentials from `OPENROUTER_API_KEY`, requires
`--native-model`, sends pipy's internally built system prompt and short native
goal as `system` and `user` chat messages, and makes one non-streaming request
to `https://openrouter.ai/api/v1/chat/completions`:

```sh
uv run pipy run --agent pipy-native --native-provider openrouter --native-model <provider/model> --slug openrouter-smoke --goal "Say hello briefly"
```

The OpenRouter provider maps documented usage counters `prompt_tokens`,
`completion_tokens`, and `total_tokens` to pipy's normalized `input_tokens`,
`output_tokens`, and `total_tokens` metadata and omits unknown, unavailable,
negative, non-finite, or provider-native usage fields. It does not
send OpenRouter app-attribution headers, debug options, provider routing
preferences, plugins, tools, function calling, streaming, retries, fallback
routing, OAuth, or provider-side tool settings. It does not store raw request
bodies, raw provider responses, provider response ids, prompts, model output,
auth material, or provider-native payloads in JSONL or Markdown.

The local `ds4` provider is selected explicitly as `--native-provider ds4`.
It reuses the OpenAI-compatible Chat Completions provider machinery against
`antirez/ds4`'s `/v1/chat/completions` server. Defaults are base URL
`http://127.0.0.1:8000/v1` and model `deepseek-v4-flash`; users can override
the base URL with `PIPY_DS4_BASE_URL`, the model with `--native-model`, and an
optional bearer token with `PIPY_DS4_API_KEY`. The provider does not require an
API key and does not hide model download/build work inside tests or normal
commands. For a 128 GB Mac, ds4's documented target is the q2-imatrix model
path: clone/build ds4 outside the pipy repo, run
`./download_model.sh q2-imatrix` explicitly (about 81 GB on disk and resumable
via `curl -C -`), then start for example
`./ds4-server --ctx 100000 --kv-disk-dir /tmp/ds4-kv --kv-disk-space-mb 8192`.
The recommended context range for 128 GB machines is 100k-300k tokens. ds4's
README documents OpenAI-compatible `tools`; a live ds4 smoke verified
OpenAI-style `tool_calls`, so pipy registers ds4 with
`supports_tool_calls=True` for the bounded tool loop. The hermetic test path uses a local
OpenAI-compatible stub server to prove request shape, base URL/model handling,
response parsing, registry availability, and metadata-only archive behavior
without the real model.

The third real provider is the distinct OpenAI Codex subscription provider. It
is selected explicitly as `--native-provider openai-codex`, requires
`--native-model`, and uses pipy's own OAuth state under
`${PIPY_AUTH_DIR:-~/.local/state/pipy/auth}/openai-codex.json` rather than
Pi's `~/.pi/agent/auth.json` or any Codex/ChatGPT credential store:

```sh
uv run pipy auth openai-codex login
uv run pipy run --agent pipy-native --native-provider openai-codex --native-model <model> --slug codex-smoke --goal "Say hello briefly"
uv run pipy
```

The login boundary follows the local Pi reference shape: PKCE OAuth with client
id `app_EMoamEEZ73f0CkXaXp7hrann`, authorize/token URLs under
`https://auth.openai.com/oauth`, redirect
`http://localhost:1455/auth/callback`, scope
`openid profile email offline_access`, a local callback server, manual-paste
fallback, refresh-token support, and `chatgpt_account_id` extraction from the
access-token JWT. Provider calls use one SSE Responses request to
`https://chatgpt.com/backend-api/codex/responses` with `store: false`,
`stream: true`, Responses-style user input, `Authorization`,
`chatgpt-account-id`, `originator: pipy`,
`OpenAI-Beta: responses=experimental`, and `Accept: text/event-stream`. The
provider sends the same low default text verbosity as Pi's Codex Responses
path, maps streamed final text and normalized usage into the existing provider
result shape, and archives only safe metadata such as provider, model, status,
duration, storage booleans, response status, and normalized counters.

The SSE request uses a configurable 300,000 ms header/body idle timeout rather
than the former provider-local 60-second socket timeout. `httpIdleTimeoutMs`
sets the shared default, `retry.provider.timeoutMs` overrides it for this
provider, and `0` disables the timeout instead of passing a zero-second timeout
to `urllib`. Recognized connection, timeout, reset, and truncated-stream
failures become sanitized provider-domain errors. The retry boundary owns the
complete request plus stream attempt and retries bounded transient failures
only before the first parsed provider event, with cancellation-aware backoff
and capped `Retry-After` support. Once any event arrives, the provider never
replays the stream, preventing duplicate text, reasoning, assembled tool calls,
or tool effects. Escape/Ctrl-C cancellation remains distinct, immediate, and
non-retryable. OpenAI-Codex honors `transport: auto|sse|websocket`; WebSocket
and auto use Pi-shaped pre-event SSE fallback, while post-event failures do not
replay or fall back.

Auth material, authorization URLs, raw request bodies, raw provider responses,
headers with credentials, prompts, model output, provider-native payloads,
stdout, stderr, tool payloads, diffs, file contents, secrets, credentials,
tokens, refresh tokens, private keys, and sensitive personal data remain out of
JSONL, Markdown, and catalog/search/inspect surfaces.
The standalone `pipy auth openai-codex login` command remains supported, and
the native shell exposes the same auth boundary through `/login openai-codex`
plus `/logout openai-codex`. Shell login/logout diagnostics stay on stderr and
do not create provider turns or archive auth material.

### Native Interactive REPL

> **Current surface (2026-06-20 top-level CLI cleanup):** the no-tool REPL
> described in the rest of this section has been **retired**. There is now one
> product REPL — the model-visible tool-loop session — and bare `pipy` (and
> `pipy "<prompt>"`) launches it directly via the Pi-shape top-level router
> (`auth|run|repl|config|install|...` stay reachable as subcommands; a bare
> positional prompt seeds the interactive first message). The `--repl-mode`
> flag, `NativeNoToolReplSession`, and the no-tool commands `/read`,
> `/ask-file`, `/propose-file`, `/apply-proposal` (plus their archive-side
> observation/patch-proposal events) are gone. User-facing slash commands were
> realigned: the pipy-only `/clear`, `/status`, `/help`, and `/theme` commands
> are removed outright (no deprecation aliases or notices), matching Pi — use
> `/new`, `/session`, `/hotkeys`, and theme selection in the `/settings` dialog;
> the pipy-only `/template` wrapper is dropped (prompt templates are invokable as
> their own `/<template-name>` commands). Skills run as Pi's `/skill:<name>`
> commands, and pipy advertises discovered skills in the tool-loop system prompt
> (loaded on demand via the `read` tool, or `bash` without it); theme selection moved into `/settings` (see
> [parity-plan.md](parity-plan.md) §3). The historical prose below documents the
> now-removed no-tool shell and its decision trail; read it as a record, not the
> current product surface.

The current interactive product shell is available as:

```sh
uv run pipy
uv run pipy repl --agent pipy-native
```

It runs the bounded model-visible tool-loop session over the native
provider/session/turn core. Bare `pipy` defaults to this product REPL in the
current directory; `pipy "<prompt>"` launches the same shell with an initial
user message. Provider construction is late-bound: immediately before each
provider-visible turn, the REPL resolves the current provider/model selection
to a concrete `ProviderPort`, and the `NativeRunInput` metadata for that turn
reflects that selection.

Local slash commands such as `/hotkeys`, `/reload`, `/changelog`, `/model`,
`/scoped-models`, `/settings`, `/login`, `/logout`, `/copy`, `/compact`,
`/export`, `/import`, `/share`, `/session`, `/name`, `/new`, `/tree`, `/resume`,
`/fork`, and `/clone` are handled without invoking a provider unless
their command contract explicitly starts a model turn. Prompt templates and
custom commands register as their own `/<name>` commands, and each skill as
Pi's `/skill:<name>`. Unsupported slash
commands fail closed with a diagnostic that omits raw command text. `/help`,
`/clear`, `/status`, `/theme`, and `/template` are not supported commands; their
Pi-shaped replacements are `/hotkeys`, `/new`, `/session`, the `/settings`
theme picker, and template-specific `/<name>` commands.

`/login [openai-codex]` reuses `OpenAICodexAuthManager.login_interactive()` with
REPL stdin and stderr, `/logout [openai-codex]` removes pipy-owned OpenAI Codex
credentials through the same auth-manager boundary, and
`/model [<provider>/<model>|<model>]` prints or changes the current
provider/model selection. Local commands do not archive raw command text,
authorization URLs, prompts, provider responses, tokens, or auth material.
Successful `/model` selections are persisted as non-secret native defaults
under local pipy state with only provider and model identifiers.

Theme selection lives in the `/settings` dialog. The chosen theme persists as a
non-secret theme name and applies to later chrome renders through
`chrome_style_for`. Selecting a theme only changes *which* ANSI codes are
emitted: `chrome_style_for` decides color enablement first (NO_COLOR / non-TTY
→ plain text), so a theme never overrides the no-color contract.
`/exit` and `/quit` terminate the session.

#### Runtime resource loading (skills, prompt templates, custom commands)

The product REPL loads three bounded resource kinds at runtime through
`pipy_harness.native.resources`, a pipy-owned registry and pure dispatcher.
This is **not** a general extension API: only these three kinds load, and they
reuse the existing provider/session/tool/archive boundaries — no parallel
provider path and no new privacy policy.

Discovery (`pipy_harness.native._resource_files` + the `skills`,
`prompt_templates`, and `custom_commands` loaders) reads `*.md` files one level
deep from pipy-owned stores, in Pi's order: installed package directories,
then `<workspace>/.pipy/{skills,templates,commands}/`, then
`<config>/{skills,templates,commands}/`, then `--skill`/`--prompt-template`
paths, where `<config>` resolves through
`PIPY_CONFIG_HOME` → `${XDG_CONFIG_HOME}/pipy` → `~/.pipy` when present →
`~/.config/pipy` (the same resolver as `workspace_context`). Results dedupe by canonical path (first wins). Optional
`---`-delimited frontmatter declares `name` and `description`; the body is the
instruction/template text. The per-candidate safety policy skips, silently,
files whose name looks secret (`capture.looks_sensitive`), whose loaded head
bytes contain a NUL (binary), or whose bare filename is a generated/`.gitignore`-matched
artifact (`read_only_tool._is_ignored_or_generated`, applied to the filename so
the pipy-owned `.pipy/` parent is not itself treated as ignored). Per-file and
total byte caps bound the body with a deterministic truncation marker. Every
store follows symlinks like Pi (`collectSkillEntries`, `loadTemplatesFromDir`).
A skill without a frontmatter `name` is named after its directory, and
`disable-model-invocation: true` keeps it out of the system prompt.

`dispatch_resource_command` runs **after** the built-in command handlers, so a
custom command can never shadow a built-in (collisions are dropped from
discovery). Outcomes:

- `/skill:<name> [args]` reads the skill file again and sends Pi's
  `<skill name="…" location="…">` block (`References are relative to <dir>.`,
  the body without frontmatter) followed by the arguments
  (`_expandSkillCommand`). The TUI draws it as Pi's collapsible `[skill]` box,
  live and on resume. `enableSkillCommands: false` only hides the commands
  from the slash menu. Prompt templates are invokable as their
  own `/<template-name> [args]` commands — the pipy-only `/template` wrapper has
  been **removed** (Pi has no literal `/template`; it invokes templates as
  `/<name>` directly). A template `/<name> [args]` and a workspace/global custom
  `/<name> [args]` expand their body (`$ARGUMENTS` / `${ARGUMENTS}` → the full
  argument string; `$1..$9` / `${1}..${9}` → whitespace-split positional
  arguments; a placeholder-free body with arguments appends them as inserted
  prompt text). Each becomes one bounded provider-visible message through the
  same provider boundary as a genuine prompt.
- An unknown or unreadable skill is reported with a diagnostic and the line
  goes to the model as it stands, as Pi's `_expandSkillCommand` passes it
  through. Empty templates and commands fail closed: a diagnostic is printed
  and no provider turn is issued. A typed skill, template or command line
  meets the `input` hooks before either, as in Pi.

Privacy: the resource body, expanded prompt, and command text are never
archived. Resource lifecycle metadata is limited to safe fields
(`resource_kind`, `name`, `path_label`, `sha256`, `byte_length`, `truncated`,
`resource_label`); the product tool-loop path returns `resource_invocation_count`
in `CodingSessionResult`. Resource invocations are excluded from the local
prompt history. (The opt-in `--archive-transcript` transcript sidecar has since been
**removed**; the native session tree is the transcript — see
[session-tree.md](session-tree.md) and `/export`.) The `[Skills]`
startup-chrome section lists the loadable skill names from the same loader the
dispatcher uses.
The bounded tool-loop REPL uses a separate terminal UI boundary when stdin and
stderr are real TTY streams and the input runtime is `auto`. That boundary is
`pipy_harness.native.tui.TerminalUi`: it remains the product façade for
chat history, submitted user-message blocks, the active assistant-output buffer,
transient working text, overlays, and the two-row footer/status. The façade owns
no parallel editor fields: `pipy_harness.native.editor_state.EditorState` is its
single typed owner for the editable buffer/cursor, slash and completion
selection/anchors, prompt recall, undo/redo, paste hand-off, initial-text
rehydration, and steering/follow-up/local-command queue. Queue entries pair
content with a closed typed kind; only the TUI frame adapter adds the visible
`Steering`/`Follow-up` labels. The slotted façade rejects retired field names,
and its compatibility properties project directly to the owner. The state owner
is stdlib-only and terminal-independent; filesystem completion, clipboard/image
I/O, decoded-byte reads, extension/custom-editor calls, terminal writes, locks,
and painting stay in the TUI and its adapters, which translate effect results
into state transitions. No-op Backspace/Ctrl-U/undo/redo transitions do not run
extension completion lookup; slash/completion navigation paints only on a real
selection move, and path completion yields to an open slash menu before lookup.
Acceptance captures one immutable selection with the sole completion-span
invariant before an extension callback, and completion mode is the closed
`at`/`path` domain. `EditorState` is the sole pending-input restoration source-
precedence owner: the TUI injects a lazy custom-editor text callback, which is
not called for an empty queue or when staged initial text wins. Retired lane
names, including `_pending_steering`, are unprojected and fail loudly under
slots. Frame content/layout/style crosses a separate immutable boundary:
`pipy_harness.native.frame_renderer.FrameSnapshot` receives copied raw history
`(kind, lines)` values (not callback-bearing live rerender state), transient
strings, editor text/cursor, resolved overlay and extension-chrome rows, and
terminal geometry; frozen `PaintState` separately carries
prior physical paint metadata. Its pure renderer owns wrapping, clipping, row
selection and budgets, dynamic input
height, footer/input pinning, style mapping, cursor metadata/relative placement,
and deterministic logical paint plans. Repeated rendering of the same snapshot is
identical and does not mutate it. It performs no callback/component execution,
filesystem/git reads, stream/terminal inspection, locking, or writes.

`TerminalUi` remains the effectful snapshot adapter: live paint holds
its existing paint lock while it may call/invalidate/dispose trusted extension
components and resolve custom editor/overlay/chrome values before freezing them.
Custom-editor output crosses as detached `ResolvedCustomEditorLine` rows, an
immutable `FrameLine` subtype that retains resolved kind/cursor metadata and
explicitly marks the completed façade hand-off. The façade applies the pre-
extraction plain control/SGR sanitization and clipping once; the renderer
preserves those exact bytes, applies only the bounded tail window, and adds the
same full-frame right padding as before when requested. Empty overlays are valid, never expose the
hardware cursor, and remain safe in a paint that also commits history. Every
non-positive input-row budget is normalized to one row with cursor metadata.
It also owns
paint coalescing/re-entry, error handling, publication of attempted-frame
bookkeeping, resize clear/home, and restoration. `TerminalDriver` remains the
sole sink and serializes plans into physical ANSI erase/newline/relative-cursor
sequences. `TerminalUi` renders inline (no alternate screen): each
finalized block —
startup chrome, submitted prompts, settled assistant turns, settled reasoning,
tool call/result rows, and notices — is committed once into
the terminal's normal buffer, so the host terminal/multiplexer keeps it in
native scrollback. The user can scroll up to review prior output in both a
native terminal (e.g. Ghostty) and inside a multiplexer pane (e.g. zellij)
because the renderer no longer holds the alternate screen. Only a small live
region — the bounded in-progress stream tail, the separator/input/separator
frame, the optional slash menu, and the two footer rows — is redrawn in place
below the committed history, pinned at the bottom of the window. As a session
produces output the committed history fills the full window height with the
input/footer at the bottom rather than capping the frame to the upper half.
Typing `/` in the product TUI opens the same command-list/description
surface inside the frame for the commands this tool-loop dispatcher can execute
locally (`hotkeys`, `model`, `skill`, `settings`,
`login`, `logout`, `copy`, `exit`, `quit`, plus each discovered prompt template
as its own `/<template-name>` and any discovered workspace/global custom slash
commands); Up/Down moves the selected row, Tab or Enter accepts the selected
command, and Escape closes the menu without exiting the session. The menu is
honest — it advertises a command only once the dispatcher can execute it, so the
removed no-tool commands (`read`, `ask-file`, `propose-file`, `apply-proposal`,
`verify`) and the dropped `/template` wrapper never appear here — and windows to the `autocompleteMaxVisible`
setting (Pi default 5, clamped 3..20; honored in both the product tool-loop TUI
and the stdlib slash-menu line editor used for the non-TTY/captured-stream
fallback) with a scroll indicator when more match. `/copy` is a local-only command: it copies the
most recent assistant answer through a safe OS clipboard command (`pbcopy` on
macOS; `wl-copy`/`xclip`/`xsel` on Linux) or an OSC 52 terminal fallback,
reports a local status notice, and never invokes the provider, tools,
login/logout, or model switching. `/settings` opens an interactive in-frame
settings/control dialog (`TerminalUi.run_settings_dialog`) — a live
overlay drawn in the pinned live region (not a committed history block), like
the `/model` selector. It lists section headers, read-only status rows (the
active provider/model and per-provider local availability reasons, the same safe
information the `settings_overlay_lines` builder exposes for the captured-stream
fallback), and actionable rows. Up/Down move the highlight between actionable rows (skipping headers and
status rows, wrapping), Enter/Space activate the highlighted row, the list
windows with a scroll indicator when it overflows the height, and
Esc/Ctrl-C/Ctrl-D close the dialog and return to the input. A resize while the
dialog is open repaints it coherently through the same inline contract (no
alternate screen). The dialog runs **no** provider turn and **no** tool call.
Its actions are: change provider/model (reuses the `/model` selector and the
`NativeReplProviderState.select_model` boundary), openai-codex auth (reuses the
`/login`/`/logout` auth boundary, showing the current logged-in/out status), and
two prompt-history controls described below (toggle persistent prompt history,
clear persisted history). Provider/model and auth actions return to the dialog
afterward so the user can keep adjusting settings; the prompt-history toggles are
applied in place without leaving the dialog. The captured-stream (non-TTY)
fallback keeps printing the shared read-only `settings_overlay_lines` text.

`settings_overlay_lines` also appends a resolved layered-settings block from the
`pipy_harness.native.settings.SettingsManager` (theme, quietStartup,
hideThinkingBlock, promptHistory.enabled, transport/steering/followUp,
scopedModels, compaction/retry/branchSummary, the display settings, and
sessionDir) so `/settings` reports the effective configuration. The settings
system layers a global `<config>/settings.json` (the `PIPY_CONFIG_HOME` →
`${XDG_CONFIG_HOME}/pipy` → `~/.config/pipy` chain) and a project
`<cwd>/.pipy/settings.json`; a settings file drives provider/model
(`defaultProvider`/`defaultModel`), theme, quietStartup, prompt-history, and
`autocompleteMaxVisible` at startup, with CLI flags as a final override and the
legacy local-state stores kept as caches/fallbacks. See
[settings-config.md](settings-config.md) for the full surface.

`/model` is an executable interactive provider/model selector in the product
TUI. Bare `/model` opens Pi's searchable `ModelSelectorComponent` port
(`ui/components/search_selectors.py`, driven by
`TerminalModalDriver.run_search_selector`) over the available models
(`NativeReplProviderState.available_model_specs()`, Pi
`getAvailableSnapshot`), with Pi's fuzzy search, the scoped/all toggle and
the current/default markers; `/model <text>` switches directly when the text is
an exact reference (Pi `findExactModelReferenceMatch`) and otherwise opens the
selector with the text as the search (see `docs/tui-workflow.md`). Enter
switches for the session and the save key also persists the non-secret
default. The selector runs no provider turn while it is open. On a successful
choice the session switches through `ProviderMutationEffects.switch_model`
(the shared provider-state boundary), rebinds the live provider,
keeps the in-memory conversation context (Pi `setModel`), rebinds the usage meter, and refreshes
the footer/status model label; the next
provider turn is constructed with the new provider/model. The settings
dialog's "change provider/model" row still uses pipy's generic list
(`TerminalUi.run_model_selector` over `model_options()`, with availability
reasons). Construction and
catalog spec resolution behind that boundary are owned by `ModelRuntime`
(`native/repl_state.py`), which composes the merged provider catalog with the
`provider_construction` boundary; its `construct` is total (every selection —
catalog-wired families, `openai-codex`, the `fake` bootstrap, the bare
built-in `ds4`, and extension-registered providers (built through
`provider_construction.try_build_extension_provider_port`, Slice 6.3a) — yields a
provider through that boundary, threading the settings-derived
`ConstructionOptions`; there is no separate legacy provider factory), and the
`select_model`/`model_options`/auth surface and its behavior
are unchanged. In the captured-stream fallback, which has no Pi counterpart, a direct
`/model <provider>/<model>` (or `<model>`) keeps pipy's resolver and saves the
default. A
switch to a provider that does not advertise tool-call support is refused and
the previous selection restored. Unavailable providers stay visible with a
reason but cannot be chosen as if available. The selector reads and mutates only
the in-memory provider state and the non-secret defaults file (provider name and
model id); it adds no auth material, provider payloads, prompts, model output,
command text, or secrets to the metadata archive.

`/login [openai-codex]` and `/logout [openai-codex]` are executable in the
product TUI through the `NativeReplProviderState` auth boundary. Both run no
provider turn and no tool call. `/login` calls
`OpenAICodexAuthManager.login_interactive()` (the inline frame is suspended via
`TerminalUi.external_io_suspension()` so the OAuth URL/prompt prints to
and reads from the terminal in cooked mode, then the scope resumes and repaints
below it);
`/logout` removes the stored OpenAI Codex credentials and resets the selection to
the local default. After either, the session clears the in-memory conversation,
rebinds the live provider and usage meter, refreshes the footer/status label, and
the refreshed `model_options()` availability takes effect on the next `/model`
view or turn. Auth URLs, prompts, tokens, and credentials render only on the live
terminal and never reach the session archive; the `/settings` dialog surfaces
`/login`/`/logout` as actionable openai-codex auth rows (and the captured-stream
fallback footer points at them) instead of saying they are unavailable.

The TUI input editor provides daily-driver ergonomics built on the same
raw-mode read loop. Up/Down recall an in-memory, session-scoped prompt history
(submitted, non-blank, consecutively de-duplicated entries) with a preserved
in-progress draft restored when stepping past the newest entry; the menu takes
priority over history while it is open. Optional persistent cross-session prompt
history is available behind the `/settings` "persistent prompt history" toggle
(off by default). When enabled, submitted prompts are saved to a local-only
pipy state file (`PromptHistoryStore`, `~/.local/state/pipy/prompt-history.json`,
overridable via `PIPY_PROMPT_HISTORY_PATH`) — capped, blank/consecutive-duplicate
suppressed, written atomically with owner-only permissions — and a fresh session
seeds its Up/Down recall buffer from those saved prompts. The store is
independent of the metadata-first session archive: only genuine prompts (never
slash commands) are saved, and prompt bodies never enter the archive. When the
toggle is off, nothing is persisted and a fresh session does not seed from disk;
"clear persisted history" in `/settings` wipes the saved entries so a later fresh
session recalls nothing (it leaves the current session's in-memory recall buffer
intact). The in-memory per-session recall always works regardless of the toggle. ANSI bracketed
paste is enabled in raw mode (`ESC[?2004h`); a paste is read whole between the
`ESC[200~`/`ESC[201~` markers, normalized to `\n` line breaks, and inserted as a
single literal edit, so multi-line pastes never submit on an embedded newline and
a leading `/` with whitespace never opens the slash menu. The input buffer keeps
the literal text (so Enter submits the exact multi-line prompt), but the input
cell renders through a display-safe projection (`_display_input_text`) that maps
each embedded newline to a single-width `⏎` glyph (and any other control
character to a space), one display character per buffer character. Long editable
prompts soft-wrap inside the separator-framed input region through
`_input_frame_lines(...)`: the live-region budget reserves the dynamic input
height, footer/status rows stay pinned, and the hardware cursor parks on the
wrapped row/column matching the logical cursor index. If the input grows taller
than the available live region, the visible wrapped-input window follows the
cursor while the full buffer is still submitted. Ctrl-Z/Ctrl-Y provide
per-edit undo/redo over `(text, cursor)` snapshots (a whole paste is one step),
reset per line. Resize handling is poll-based: the read/selector/active-turn
loops compare the live output terminal's `winsize` (resolved by the terminal
driver's `size()`) against the last painted size every ~100 ms, with the
driver's best-effort SIGWINCH handler (which no-ops off the main thread) only
flagging a pending resize — drained by `take_resize_pending()` — to make idle
repaints snappier. The SIGWINCH lifecycle and terminal-size resolution live on
`TerminalDriver` (Slice 4.2c); the UI keeps only the layout-coupled repaint. On
a detected size change the renderer does a drift-independent repaint
(`_repaint_after_resize`): it clears the visible screen, homes the cursor, and
redraws the full frame (committed history + live region) fresh at the new size,
rather than trusting the cached physical live-height (which a width change can
invalidate when a full-width separator reflows). It stays inline — no alternate
screen, no `ESC[3J`, so committed history remains in native scrollback (and is
re-rendered above the frame at the new width). A resize while idle, while the
slash/model overlay is open, or while a turn streams therefore repaints into a
single coherent frame with no stale or overlapping rows. (Resizes are
infrequent, so the full redraw is an acceptable cost for that guarantee.)

Submitted
messages and settled assistant text are committed into native scrollback while
streamed assistant text and the loader live in the redrawn live region; the
input and footer remain stable frame rows pinned at the bottom. Streamed
reasoning is accumulated into one active reasoning block instead of one block
per token, and model-selected tool commands/results render as Pi-style shaded
rows with a bounded result preview. Model-selected `read` calls use Pi's compact
shaded `read <path>` row in the TUI and suppress the excerpt body from the
viewport while still passing the observation back to the model. Because finalized
output lives in scrollback rather than a fixed-height frame, long tool output
and answers scroll up out of the live viewport and stay reviewable; the live
input/footer frame keeps its shape regardless of how much history precedes it.
The same pure snapshot renderer exposes logical full-screen composition through
`TerminalUi.render_lines()` for unit tests. Its plain clipping uses the
shared label sanitizer, while the façade's clip/pad adapters delegate to the
renderer so there is one clipping and padding policy; this captured projection
intentionally excludes the session picker while live paint includes it. The real
paint path and its scroll/full-height behavior are verified through PTY captures
and the ANSI screen-cell model rather than `render_lines()` alone. Captured streams and explicit non-TTY input runtimes
continue to use the deterministic line-oriented fallback so stdout/stderr
automation contracts and tests remain stable. The TUI shell is a presentation
boundary only; provider calls, bounded tool-loop behavior, the immutable
full-content native product session tree, and the separate metadata-only
workflow archive/catalog stay behind the existing native
session/tool/provider ports. Prompts, reasoning, model output, tool arguments,
and tool results never cross from the product session into that metadata-only
archive.

The Pi-style interactive editor surfaces from
[tui-workflow.md](tui-workflow.md) have shipped on this shell, all stdlib-only
and inline (no alternate screen): the `@` file picker
(`pipy_harness.native.editor_completion`, exact/prefix/substring ranking
mirroring Pi's `scoreEntry`, not fuzzy) and general Tab path completion; `!`/`!!`
local shell shortcuts (`run_local_command`, reusing the model-visible `bash`
streaming substrate with cooperative Escape cancellation) recording into the
native session tree for `!` and live-only for `!!`; long-running or streaming
model-visible tools must observe `ToolContext.cancel_event` so active TUI
interrupts such as Escape or `/quit` can stop them without orphaned output;
`Shift+Tab` thinking-level
cycling (clamped to model reasoning support, recorded as a
`thinking_level_change` native-tree entry) and `Ctrl+P`/`Shift+Ctrl+P` model
cycling through the scoped/available set; `Ctrl+O` tool-output expansion and
`Ctrl+T` thinking-block fold as renderer view flags (the latter persisted to
`hideThinkingBlock`); queued steering/follow-up during active turns
(`Alt+Enter`/`Alt+Up`, a pending region, steering-then-follow-up drain order,
steering interruption via the per-turn `CancelToken`); `Ctrl+V` clipboard image
paste (owner-only temp file, attached by absolute path) and terminal
drag-drop file references; the `/scoped-models` multi-select overlay and
`/hotkeys` overlay plus new actionable `/settings` rows; and the
mouse-selection invariant (the renderer never enables xterm mouse-tracking
modes). The deterministic gate
`scripts/parity_checks/tui_workflow_conformance.py --json` drives the real
product PTY path and proves every one of these behaviors (plus non-TTY
fallbacks and that no prompt body, command output, image bytes, or provider
payload reaches the metadata archive).
TUI verification uses `pipy_harness.native.terminal_screen` as a small
stdlib ANSI screen-cell model, comparable in purpose to Pi's
`packages/tui/test/virtual-terminal.ts`: it can replay rendered terminal
output into visible rows, columns, cursor position, viewport/scroll state, and
SGR-backed cell attributes. Visible-string findings match text that wraps
across adjacent captured rows, and expected-output findings exclude cells that
belong to the submitted prompt so prompts such as `Reply exactly: ...` do not
mask missing assistant output. `scripts/tmux_transient_ui_verify.sh <out-dir>
[prompt] [expected-output]` exercises the real product command
`uv run pipy repl --native-provider openai-codex --native-model gpt-5.5` in a
controlled tmux pane and writes both text summaries and machine-readable
screen artifacts. The script samples active frames at 100 ms by default
(`SAMPLE_INTERVAL` and `MAX_SAMPLES` can override that) and requires an
expected output string unless it can derive one from a `Reply exactly: `
prompt. The pane geometry defaults to `PANE_COLUMNS=100` and `PANE_ROWS=30`;
set those environment variables before invoking either tmux verifier to cover
shorter or wider terminal layouts. Its settle checks use an approximate wrapped
visible-text count so sampling does not stop on the prompt copy alone. Treat
`screen-metrics.jsonl`,
`terminal-report.json`, and
`screen-anomalies.tsv` as the authoritative verification outputs; screenshots
are supporting evidence only. A longer product-path smoke under
`docs/audit/2026-05-28/tool-overflow-smoke-after-tui-fix/pipy/` exercises
model-selected `ls` tool rendering, prompt retention away from the top row,
final assistant output, footer rows, and cursor alignment through the same
script.
`scripts/tmux_tui_input_verify.sh <out-dir>` is the no-provider-call
product-path input-state gate. It launches the same real `pipy repl
--native-provider openai-codex --native-model gpt-5.5` command, samples
Escape-on-empty-input, slash-menu-open, slash-menu navigation, and
Escape-to-close frames, then fails from parsed `screen-metrics.jsonl` when the
slash-menu list, Pi-style arrow selection, typed slash preservation, input row,
cursor cell, footer/status rows, or named visual-region styles are missing.
Active provider-turn Escape parity is covered by tmux audit captures that submit
a long prompt, sample `Working...`, press Escape, and require the post-Escape
frame to show red `Operation aborted` with no resumed assistant stream.
`scripts/tmux_pi_comparison_verify.sh <out-dir> [prompt] [expected-output]`
wraps that product-path run and a Pi reference run in matching 100x30 tmux
panes, then feeds both `screen-metrics.jsonl` files to
`pipy_harness.native.terminal_compare`. The comparison writes
`comparison/row-column-deltas.{json,tsv}`,
`comparison/final-viewport-deltas.{json,tsv}`, `comparison-report.json`, and
`comparison-anomalies.tsv`; the final-frame deltas must show prompt,
expected output, status/footer, cwd, inferred input row, live cursor, and
drawn reverse cursor within zero row/column tolerance. Matching cell
attributes are also recorded for visible findings and the drawn reverse
cursor, and attribute mismatches fail the comparison. Screen metrics record
the prompt background-band rows and named visual-region rows for submitted
prompts, tool-call rows, tool-result rows, slash-menu rows and selection
highlights, separators, cursor cells, and footer/status rows; the comparison
fails on active or final visual-region deltas so color/background regressions
cannot pass through screenshots alone. The final viewport is also compared after
normalizing dynamic usage meters, including optional reasoning-token counters,
so ordinary prompts such as `hello world` fail when the visible answer or
retained startup chrome differs even if the selected expected-output marker is
present on both sides. The Pi command defaults to `pi --provider openai-codex
--model gpt-5.5` and can be overridden with `PI_COMMAND`. The parity gate
includes the default 100x30 pane and the short 100x24 pane so height-sensitive
prompt, answer, separator, input, footer, cursor placement, and shaded prompt
band regressions are caught by machine-readable comparison artifacts.
See `Read-Failure Recovery Boundary Direction`: two successful explicit file
excerpts per REPL session plus one bounded failed or skipped read-attempt
budget leaves the successful excerpt budget available.
`/read <workspace-relative-path>` is the display-only workspace command.
`/ask-file <workspace-relative-path> -- <question>` is the first explicit
provider-visible context command: it uses a whitespace-delimited `--` separator,
the same bounded explicit file excerpt path as `/read`, then sends exactly that
in-memory excerpt plus the question to one provider turn. EOF exits cleanly,
interrupt exits with code `130`, and the fixed in-memory turn bound stops
provider turns before they can become unbounded. The first provider request
uses the conversation-state turn index `0` and label `initial`; later no-tool
REPL provider requests use subsequent conversation-state turn indexes and the
closed label `no_tool_repl`. The `/ask-file` provider request uses the next
conversation-state turn index and the closed label `ask_file_repl`.
`/propose-file <workspace-relative-path> -- <change-request>` uses the same
bounded explicit-file-excerpt path as `/ask-file`, then sends one in-memory
excerpt plus one change request to one provider turn labeled
`propose_file_repl`. `/apply-proposal <workspace-relative-path>` performs no
provider turn; it consumes only one pending in-memory proposal draft from the
same REPL session and exact same normalized workspace-relative path.
These turn indexes and labels are pipy-owned; they are not copied from provider
metadata and are not derived from prompts, model output, filesystem paths,
stdout, stderr, secrets, or credentials. The former pipy-specific
`/verify just-check` command is no longer part of the user-facing REPL; Pi-style
verification-like workflows should use the model-visible `bash` tool or a
future explicitly specified project policy.

The REPL stdout/stderr convention is conservative: provider final text from
successful ordinary, `/ask-file`, or `/propose-file` turns and successful
`/read` excerpt text print to stdout, while prompts, help, auth/model status,
clear status, local status, malformed-command usage diagnostics,
unsupported slash-command diagnostics, finalization, errors, interrupt
handling, apply status, command-skip messages, and the turn-limit notice stay on
stderr. `/model` with no arguments prints the current selection and conservative
configured-model information to stderr only. `/ask-file` and `/propose-file`
never print their raw excerpts directly; `/apply-proposal` does not print raw
replacement text or diffs. The REPL does not add structured stdout, a
transcript stream, or conversation export. (The metadata-only one-shot
`--native-output json` flag this paragraph once contrasted against has since
been **removed**; automation uses `--mode json` — the full Pi-shaped session
event stream — or `--print`.)

The `/read`, `/ask-file`, and `/propose-file` commands share two successful
explicit file excerpts per REPL session plus one bounded failed or skipped
read-attempt budget. Each accepted command builds one pipy-owned
`NativeReadOnlyToolRequest` with request kind `explicit-file-excerpt`, a
pipy-owned `NativeExplicitFileExcerptTarget`, and the existing read-only
workspace sandbox policy. Explicit user-entered REPL read/context commands use
`not-required` approval policy data and do not render a visible approval prompt
before invoking `NativeExplicitFileExcerptTool`. Malformed `/read`, `/ask-file`,
and `/propose-file` commands and unsupported slash commands fail closed before
any read, tool event, provider visibility, or budget consumption. A failed or
skipped first read attempt, such as unsafe-target, ignored/generated,
secret-looking, oversized, binary, unreadable, unsupported-encoding, or
tool-skipped, leaves the successful excerpt budget available for later explicit
file commands. After two successful excerpts, later `/read`, `/ask-file`, and
`/propose-file` attempts fail closed before reading, before provider
visibility, and before proposal parsing. If the recovery attempt after a
failed/skipped read also fails, later read/context attempts fail closed before
another read. Static help and usage diagnostics are not archived and do not
consume either budget.

Provider metadata is intentionally omitted from REPL provider lifecycle payloads
so provider-returned tool intent markers cannot become archive content. The
provider-visible content added by ordinary REPL turns is the current input line
plus bounded in-memory ordinary no-tool history. Later ordinary no-tool turns
receive only prior successful ordinary non-command user prompts and provider
final text, translated into prior user/assistant messages for providers that
support message-shaped requests. This history is bounded by the REPL provider
turn limit and a 4 KiB provider-visible byte budget, drops oldest exchanges
before provider visibility, and clears on provider/model changes, login,
logout, successful `/clear`, provider failure, or ambiguous provider-carryover
paths. Successful `/read` excerpts are printed only to the interactive stdout
stream; they are not provider-forwarded, archived, included in Markdown, or
included in catalog/search surfaces. Successful `/ask-file` and `/propose-file`
excerpts are provider-forwarded only in memory to the single corresponding
provider turn and are not printed directly, archived, included in Markdown,
included in catalog/search surfaces, persisted as provider context, or reused by
later turns.

REPL archives reuse existing safe lifecycle event names:

- `native.session.started`
- `native.provider.started`
- `native.provider.completed` or `native.provider.failed`
- `native.tool.started`
- `native.tool.completed`, `native.tool.skipped`, or `native.tool.failed`
- `native.tool.observation.recorded` for successful `/ask-file` and
  `/propose-file` provider visibility only
- `native.patch.proposal.recorded` for the proposal-only `/propose-file`
  boundary only
- `native.patch.apply.recorded` for successful, skipped, or failed
  `/apply-proposal` attempts that reach the patch-apply tool
- `native.session.completed`

No conversation or turn export event is emitted. REPL lifecycle payloads remain
metadata-only and may include safe labels and counters such as provider, model,
mode `repl`, `tools_enabled=true`, `read_only_commands_enabled=true`,
`provider_visible_context_enabled=true`, provider-visible-context-used state,
provider turn index/label, status, exit code, duration, normalized usage, turn
count, read-command-used state, ask-file-command-used state, and an exit reason
label. Tool lifecycle payloads remain metadata-only and may include safe
read-tool status, reason labels, approval/sandbox labels, capability booleans,
counts, source labels, path hashes, and storage booleans. Patch-apply payloads
remain the existing metadata-only apply shape with safe status/reason labels,
operation counts and labels, approval/sandbox labels, capability booleans,
workspace mutation state, optional safe scope labels, and false storage
booleans. JSONL, Markdown, and catalog/search/inspect surfaces must still omit
raw prompts, model output, provider
responses, provider-native payloads, provider metadata, raw approval prompts,
raw tool arguments, raw tool results, stdout, stderr, diffs, patches, full file
contents, command output, auth material, secrets, credentials, tokens, private
keys, and sensitive personal data.

### Native Approval And Sandbox Enforcement Baseline

This historical baseline defines the visible approval prompt foundation and
sandbox enforcement for broad interactive tools, provider-visible context, and
sanitized fixtures that can drive one follow-up provider turn. Decisions use
`pending`, `allowed`, `denied`, `skipped`, and `failed`. Operations covered:
read-only workspace tools, provider-visible repo context production, write
tools, patch proposal apply, shell execution, network access, and verification
commands. Sandbox modes are `no-workspace-access`, `read-only-workspace`, and
`mutating-workspace`; capabilities are `workspace_read_allowed`,
`filesystem_mutation_allowed`, `shell_execution_allowed`, and
`network_access_allowed`.

Gate order: Policy validation; Request normalization and identity; Approval
gate; Sandbox capability gate; Path and context validation; Execution gate;
Observation and provider-context gate. Missing policy, unsupported approval
mode, unsupported sandbox mode, denied approval, unavailable approval UI,
sandbox mismatch, unsafe request data, model-selected paths, and attempted
capability escalation must not execute. Archive-safe fields are policy labels,
approval required/resolved booleans, decision labels, safe reason labels,
`tool_request_id`, `turn_index`, `duration_seconds`, and storage booleans. raw
prompts, model output, provider responses, provider-native payloads, raw tool
payloads, stdout, stderr, diffs, patches, full file contents, shell commands,
raw args, model-selected paths, secrets, credentials, API keys, tokens, private
keys, and sensitive personal data remain forbidden.

### OpenAI Subscription-Backed Native Auth Decision

Decision: reopened and implemented as a distinct `openai-codex` provider.
Decision date: 2026-05-07. Decision update: reopened for a distinct
`openai-codex` provider after checking /Users/jochen/src/pi-mono and these
sources: https://developers.openai.com/api/reference/overview,
https://help.openai.com/en/articles/6950777-what-is-chatgpt-plus,
https://help.openai.com/en/articles/9039756,
https://developers.openai.com/codex/auth,
https://developers.openai.com/codex/pricing, and
https://developers.openai.com/codex/sdk. Checked topics: ChatGPT subscription
versus OpenAI API billing, OpenAI API authentication, Codex CLI authentication
and device-code sign-in behavior, Codex pricing, and Codex SDK surface.

The API-key path for direct API calls and subscription-backed sign-in path for
Codex product clients are distinct. The docs do not document an official,
stable, locally usable OAuth or device-code flow for a third-party native
application call OpenAI models directly, so pipy must not turn the existing
`--native-provider openai` Responses API provider into subscription auth. The
OpenAI Platform API-key baseline uses `OPENAI_API_KEY` plus `--native-model`;
the existing `openai` provider remains the OpenAI Platform API-key provider
and must remain the OpenAI Platform API-key provider.
Rejected approaches: scraping or reusing ChatGPT, browser, Codex CLI, or IDE
extension credential stores; access tokens; refresh tokens; cookies;
authorization headers; cached `auth.json` values; reverse engineering private
product endpoints; wrapping Codex, ChatGPT, Claude Code, or another product
UI/CLI; and archiving raw provider response content. OpenRouter remains
implemented and usable for manual smoke tests, but the desired default
real-provider direction is the `openai-codex` provider. The Pi reference files
were packages/ai/src/utils/oauth/openai-codex.ts,
packages/coding-agent/src/core/auth-storage.ts, and
packages/ai/src/providers/openai-codex-responses.ts, including
https://chatgpt.com/backend-api/codex/responses. This provider must also
continue to reject credential-store scraping. Historical provider priority
after the original blocked decision: The first local model integration selected
for pipy-native is the `ds4` DeepSeek V4 Flash provider; live large-model smoke
and tool-loop smoke now gate its promotion. Anthropic subscription-backed
native provider support was not promoted. Required closeout was focused
tests for OAuth shape, credential storage, refresh, and manual smoke confirms
that live login, refresh, provider calls work.

### Native Provider-Visible Repo Context Policy

Provider-visible repo context is provider input, not archive content. It is
limited to exactly one follow-up provider turn and may include bounded explicit
file excerpts, bounded search-result excerpts, explicit per-turn workspace
summaries, short user-provided goal metadata, and sanitized tool-observation
summaries. Forbidden context includes broad repo maps, unbounded file contents,
persistent workspace summaries, raw diffs, patches, stdout, stderr, shell
command output, raw tool payloads, raw tool arguments, raw provider responses,
model-selected paths, secrets, credentials, API keys, tokens, private keys, and
sensitive personal data.

Limits: per excerpt: 4 KiB and 80 lines; per source file per provider turn:
8 KiB and 160 lines; total provider-visible repo context per provider turn:
24 KiB and 480 lines; maximum excerpts per provider turn: 12; maximum distinct
source files per provider turn: 6. Metadata uses normalized relative workspace
path plus source label plus a stable path hash or omit the path. Unsafe data
must fail closed. Unsafe data must be dropped or skipped in memory before
provider-visible context. JSONL, Markdown, and the metadata archive may
record only `tool_request_id`, `turn_index`, and
`native.tool.observation.recorded` metadata. No-fixture fake/OpenAI/OpenRouter
runs still perform no repo reads.

### Implemented REPL Boundary: Proposal-Only File Context

`/propose-file <workspace-relative-path> -- <change-request>` builds on the
fact that `/ask-file` already proved one bounded explicit-file-excerpt read.
The turn is labeled `propose_file_repl`, uses `pipy_native_patch_proposal`,
records `native.tool.observation.recorded`, the same metadata-only
`native.tool.observation.recorded` lifecycle event, and a
`native.patch.proposal.recorded` event. It accepts at most one proposal and
uses the existing metadata-only proposal payload allowlist. It hard-stops at
provider result and proposal parse boundaries. Required boundaries are
read-only sandbox policy, explicit-file-excerpt tool, workspace-relative target
validation, and shared successful-read budget. Deferred: workspace mutation,
verification, shell execution, broad search, multiple file context,
provider-side tools, general model/tool loop, network access, and another
provider turn. Allowed metadata: `tool_request_id`, `turn_index`, `status`,
`reason_label`, file and operation counts, closed operation labels, and false
storage booleans. Forbidden: raw patch text, raw diffs, replacement file
contents, model-selected paths, raw provider proposal objects, raw provider
metadata, raw prompts, model output, provider responses, provider-native
payloads, raw approval prompts, raw tool arguments, raw tool results, stdout,
stderr, command output, auth material, secrets, credentials, API keys, tokens,
private keys, and sensitive personal data.

### Proposal Trial Outcome And Write Boundary Direction

/apply-proposal <workspace-relative-path> is the first public write-capable
REPL boundary. It requires same-session `/propose-file`, the exact same
normalized workspace-relative path, a pending in-memory proposal draft,
`NativePatchApplyRequest`, and `NativePatchApplyTool`. The explicit slash
command is the human review signal and does not add a visible approval popup.
It records `native.patch.apply.recorded`. Verification is now exposed through
`/verify just-check` and must not run `just check` unless apply succeeded.
Review and smoke status covered propose/apply/verify success, a failing
`just check` path, and `pipy-session verify`, `list`, `search`, and `inspect`
remained compatible.

Checks: one pending proposal for one file and one operation,
request_source=pipy-owned-human-reviewed, `mutating-workspace` sandbox policy,
workspace read and filesystem mutation allowed, shell/network access forbidden,
expected SHA-256 hashes, provider-selected paths, multi-file plans, and
multiple operations. Allowed metadata: `tool_request_id`, `turn_index`, status
and reason labels, file and operation counts, closed operation labels,
approval/sandbox labels, `workspace_mutated`, and false storage booleans.
Forbidden: raw proposal text, raw patch text, raw diffs, replacement file
contents, target paths, raw prompts, model output, provider responses,
provider-native payloads, raw provider metadata, raw tool payloads, stdout,
stderr, command output, shell commands, auth material, secrets, credentials,
API keys, tokens, private keys, and sensitive personal data.

### Native Session Workflow Decision

The Pi-style **native product session tree** has since shipped and is the
product session source of truth (`pipy_harness.native.session_tree`); full
`/tree` navigation, sibling branches, `/fork`/`/clone`, durable `/compact`, and
Pi-style startup flags read and write it. See
[`session-tree.md`](session-tree.md) for the full behavior and the conformance
gate. The metadata-archive workflows described below remain accurate for the
**secondary `pipy-session` archive** (a summary-safe catalog/learning surface),
which is *not* the product session source:

- **Archive resume seeding** (the `--resume`/`--branch` archive lineage path)
  reuses the metadata-only reader. A fresh archive record is seeded with
  `compose_resume_system_block` (prior provider/model/turn labels only). The
  parent is read read-only and never mutated; no full-content native product
  session data is copied into the metadata-only workflow archive/catalog.
  Display uses a separate `compose_resume_status_line` banner carrying the same
  safe labels (and the branch label when forking) — never summary text.
- **Lineage** is a plain-data `SessionLineage` value object on `RunRequest`, so
  the runner (not the effectful adapter) writes the safe `resume` object onto
  `session.started` and emits `native.session.resumed`. Branch labels pass
  `validate_branch_label` (single-line, non-path, non-secret-shaped, bounded).
- **Compaction** delegates its pure canonical-message reduction to
  `native.agent.history`. Known-limit automatic selection first tries a canonical
  `AgentUserMessage` group boundary, then may remove older complete tool cycles
  after the exact latest user while retaining that user and the newest cycle.
  Manual and unknown-limit selection remain at whole-group boundaries.
  Both preserve protocol validity without repairing or synthesizing history.
  Semantic compaction summarizes the prior summary and exact removed content;
  the replacement summary is full product-session content and does not enter
  the summary-safe workflow archive. Triggers
  are an explicit `/compact` command and an automatic threshold. Accepted product
  compaction appends a durable
  `compaction` entry (with `firstKeptEntryId` and, for anchored cycle cuts,
  `retainedUserEntryId`) to the native product session
  tree so reload and `/tree` navigation rebuild an equivalent reduced context;
  see [`session-tree.md`](session-tree.md).
- **Archive metadata** stays counts/labels only. After a product adapter run
  that compacted at least once, the archive receives one aggregate
  `native.session.compacted` event carrying the adapter/mode labels, total
  compaction count, and cumulative dropped-group count. The detailed mechanical
  counters on `AgentHistoryCompaction` remain inside the product runtime and do
  not cross into the metadata archive.

Allowed metadata: parent session id (a bare record stem), relationship,
validated branch label, fork timestamp, prior provider/model/turn counters, and
compaction counts. Forbidden: prompts, model output, provider responses, tool
payloads, file contents, diffs, command output, raw Markdown summary text,
secrets, credentials, tokens, private keys, and sensitive personal data. A
documented safe-summary policy that surfaced prior model/user text would be a
separate, separately tested change; none ships today.

### First Native Self-Bootstrap Trial Outcome

On 2026-05-11, `openai-codex/gpt-5.2` proposed and applied a tiny
`pyproject.toml` change through `/apply-proposal pyproject.toml` and
`/verify just-check`. The observed state confirmed no runtime dependencies are
declared, `pipy-session verify` reported `ok`, and the session slug was
`native-self-bootstrap-trial`. The archive contained metadata-only lifecycle,
provider, tool, patch-apply, and verification event types plus partial
lifecycle metadata only. Deferred: provider auth changes, token storage
changes, provider routing changes, model default changes, arbitrary shell
execution, non-allowlisted verification commands, multi-file reads, multiple
tool requests, automatic write selection, provider follow-up turns, and
general model/tool loop.

### Read-Failure Recovery Boundary Direction

The selected boundary was bounded read-failure recovery for explicit REPL file
commands, based on `native-self-bootstrap-trial` metadata-only
propose/apply/verify run evidence. A secret-looking target failed closed as
intended, but the one-read session limit then blocked a second explicit target.
The boundary keeps one successful explicit file excerpt budget per REPL session
plus one narrowly bounded failed or skipped explicit-read attempt budget for
`/read`, `/ask-file`, and `/propose-file` before provider visibility and
outside both budgets for usage/help. It reuses existing metadata-only tool
lifecycle and observation events. Failed reasons include unsafe target,
ignored/generated target, binary or unreadable file, unsupported encoding,
secret-looking content, size or line limit failure, and tool-skipped status.
Deferred: broad context loading, provider-selected filesystem paths,
provider-side tools, provider follow-up turns, arbitrary shell execution,
non-allowlisted verification commands, automatic write selection, and general
model/tool loop. Forbidden archive content: raw prompts, excerpts, model
output, provider responses, proposal text, patch text, diffs, file contents,
command stdout, command stderr, auth material, secrets, credentials, API keys,
tokens, private keys, and sensitive personal data.

### No-Tool REPL Conversation Context

The retired no-tool REPL had bounded in-memory conversation context for
ordinary no-tool REPL turns, including ordinary non-command REPL turns, backed
by summary-safe archive evidence only. The
read-failure recovery review and smoke records show a clean closeout, including
fake-provider REPL smoke with finalized archive verification. Ordinary
non-command REPL turns could forward prior successful ordinary no-tool user
prompts and provider final text through `NativeNoToolReplConversationContext`
under that REPL's provider-turn limit and a 4 KiB provider-visible history byte
budget; the oldest no-tool exchanges were dropped before provider visibility.
It was cleared when provider/model selection changed, on login, on
logout, after provider failure, and by the then-supported `/clear`; `/read`,
`/ask-file`, `/propose-file`, `/apply-proposal`, and `/verify just-check` were
excluded. Archive metadata-only Provider lifecycle events could state whether
history exchanges were forwarded, history bytes were forwarded, terminal
session event labels, retained-at-end counters, and how many exchanges remained
retained.
Excluded history: file excerpts, `/ask-file` questions, `/propose-file` change
requests, visible proposal drafts, raw proposal text, patch text, diffs,
verification status or output, command output, provider metadata, tool
observations, auth material, and local slash-command text. Deferred:
persistent conversation history, transcript export, structured conversation
stdout, conversation archive events, provider auth changes, token storage
changes, provider routing changes, model default changes, arbitrary shell
execution, non-allowlisted verification commands, multi-file reads, second
successful read/context handoff, provider-selected filesystem paths, automatic
write selection, provider-side tools, and general model/tool loop. Forbidden
archive content: raw prompts, provider final text, model output, provider
responses, provider-native payloads, excerpts, proposal text, patch text,
diffs, file contents, command stdout, command stderr, auth material, secrets,
credentials, API keys, tokens, private keys, and sensitive personal data.

Final retirement (2026-07-23): the in-memory conversation-context types and all
of their dead plumbing are now deleted from the codebase. Phase 7 removed
`NativeNoToolReplConversationContext`, `NativeNoToolReplExchange`, the
`NATIVE_NO_TOOL_REPL_CONTEXT_*` constants/validators, the
`ProviderRequest.no_tool_repl_context` field and every provider wire branch that
read it, the `_call_provider_turn`/`native.session` field plumbing, and the
`native/agent/request.py` rejection guard. Production never populated the field,
so real provider wire output and finalized session/archive JSONL stay
byte-identical: the retained-context safe-metadata branch always serialized
empty metadata under the None path that shipped. This section is retained as the
historical record of the retired shell's behavior only.

### No-Tool REPL Conversation Context Review And Smoke

The bounded no-tool REPL conversation context implementation was reviewed and
smoke-tested before that shell was retired. The two-round independent review
cycle's first round reported one
warning and three suggestions; the second round reported zero findings. Smoke
used two ordinary fake-provider REPL turns, `pipy-session verify`, and
`just check` passed. It did not require implementation hardening.

The current product session does not expose `/clear`, `/status`, or `/help`.
Those pipy-only commands were removed outright with no compatibility aliases or
deprecation layer; use `/new`, `/session`, and `/hotkeys`, respectively.

### Native Local Clear REPL Command

The retired native no-tool shell exposed a local `/clear` command that cleared
retained no-tool history and discarded any pending same-session proposal draft.
Malformed `/clear <text>` remained local and did not clear retained no-tool
history, reset provider/model selection, auth state, read budgets, verification
availability, or provider turn indexes. It archived metadata only.

### Native Local Clear Review And Smoke

The `/clear` slice had a two-round independent review cycle with two
suggestion-level coverage items; the second review reported no findings,
`just check` passed, fake-provider REPL smoke passed, and the next native work
selected by the follow-up decision slice was a local `/status` command. The
implementation was present only in the no-tool shell that was later retired.

### Native Local Status REPL Command

The retired native no-tool shell exposed a local `/status` command with
summary-safe archive evidence only, clean second review, and a later closeout
audit also found no new issues. `/status` was listed by the then-supported
`/help`, used static supported-command usage diagnostics, and printed safe state
labels and counters to stderr: provider/model selection labels, provider turn
count and limit, retained no-tool history counts and byte counts, explicit-read
budget booleans, pending proposal availability, and verification availability.
It was required not to invoke providers, tools, reads, writes, patch apply,
verification commands, shell commands, network access, provider-visible context
handoff, provider-side tools, or another provider turn; consume provider turns
or explicit-read budgets; mutate retained conversation context; clear pending
proposals; change provider/model selection, auth state, or verification
availability; emit archive events; or store raw command text. Forbidden content
was raw prompts, provider final text, model output, provider responses,
provider-native payloads, excerpts, proposal text, patch text, diffs, file
contents, command stdout, command stderr, shell commands, auth material,
authorization URLs,
secrets, credentials, API keys, tokens, private keys, and sensitive personal
data.

### Native Explicit File Excerpt Tool

`NativeExplicitFileExcerptTool` uses `NativeReadOnlyGateDecision` and
`NativeExplicitFileExcerptTarget` with `workspace_read_allowed`. It was wired
into `NativeHarnessCompatibilityRuntime` only through the bounded fixture-gated provider turn
path. Oversized files fail closed, fuller ignore semantics remain deferred,
and the metadata helper excludes raw excerpt text.

### Pi Parity Direction

The broader slopfork direction is Pi parity through pipy-owned Python
boundaries.

### Native Pi-Like REPL Startup Chrome

The startup-chrome slice printed compact Pi-like native shell chrome.

### Native Terminal-Layer Direction Checkpoint

Prompt-toolkit is the best next candidate for the input-adapter boundary while
the plain captured-stream fallback remains required.

### Native Prompt-Toolkit Line-Editor Feasibility Boundary

The prompt-toolkit line-editor feasibility boundary kept the runtime optional.

### Native Prompt-Toolkit Slash-Command Completion Boundary

Slash-command completion is an input-editor feature, not provider context.

### Native Prompt-Toolkit File/Path Completion Boundary

Workspace path completion suggests labels; command handlers remain authority.

### Native Prompt-Toolkit Multiline Input Boundary

Enter submits the current buffer and Esc+Enter inserts a newline.

### Native Prompt-Toolkit Bottom-Toolbar Status Decision

The bottom-toolbar decision defers footer behavior.

### Native Prompt-Toolkit Real-TTY Input Hardening

Real-TTY hardening disables prompt-toolkit cursor-position requests and handles
CR and LF encodings.

### Native Prompt-Toolkit File Reference Completion Boundary

The prompt-toolkit completion itself is an input-editor feature: it inserts
safe workspace-relative `@file` labels into the editor buffer.

(Historical note: this completion originally shipped as completion-only with no
read/context behavior.) User-directed `@file` *context* now ships as a separate
boundary: see [Native User-Directed @file Context](#native-user-directed-file-context).

### Native User-Directed @file Context

A genuine user prompt (not a slash command) that names workspace files with
`@path` loads bounded UTF-8 excerpts for those files into the next provider
request. It ships in the product tool-loop REPL and applies to every input
runtime — including the product TUI and the captured-stream fallback — because
resolution happens on the submitted prompt after `read_line`, not in any
runtime-specific path.

Boundaries:

- References are parsed from the submitted prompt (anchored so `foo@bar`-style
  text and bare `@` are not treated as references), de-duplicated in first-seen
  order, and capped per turn (`MAX_FILE_REFERENCES_PER_TURN`) with a bounded
  total context budget.
- Each reference resolves through the `read` tool
  (`pipy_harness.native.file_references` calls `ReadTool`), reusing its
  path resolution (Pi's `resolveReadPath`: relative to the working directory
  or absolute, `~` expanded, macOS screenshot name variants, no deny list,
  READ2) and Pi's `read` output: the first 2000 lines or 50 KB, with a
  `[Showing lines …]` notice when the file is longer. Since READ1 there is no
  size cap and no binary, non-UTF-8 or secret-shaped refusal, as in Pi.
- Failures fail closed: missing, directory and image references, and
  references past the total context budget, load no content
  and produce a safe local diagnostic. One bad reference never blocks a good
  one.
- The user's literal prompt text is preserved verbatim; bounded excerpts are
  appended as a clearly labeled read-only context block.
- Only safe counters (`file_reference_count`, `file_reference_loaded_count`,
  `file_reference_failed_count`) cross the archive boundary. No raw paths, file
  contents, provider payloads, or secrets are recorded.

### Native User-Directed @image: Attachments

A genuine user prompt may attach a workspace image with `@image:<path>` (the
alias `@img:` is also accepted). Loaded images become *provider-visible image
content blocks* on the current user message — the multimodal counterpart to the
text-only `@file` context above. It ships in the product tool-loop REPL and
applies to every input runtime, because resolution happens on the submitted
prompt after `read_line`.

Boundaries (`pipy_harness.native.image_attachment`):

- References are parsed and anchored exactly like `@file` (so `me@image:host`
  prose and bare `@` are not references), de-duplicated, and capped per turn
  (`MAX_IMAGE_ATTACHMENTS_PER_TURN = 4`), per image
  (`MAX_IMAGE_ATTACHMENT_BYTES = 5 MiB`), and in aggregate
  (`MAX_TOTAL_IMAGE_ATTACHMENT_BYTES = 16 MiB`).
- Paths resolve like the `read` tool's (Pi `resolveReadPath`, READ2): any
  path, relative to the working directory or absolute, with no deny list.
- Type is validated by magic bytes (PNG/JPEG/GIF/WebP only). Arbitrary binary
  or non-image content fails closed, as do missing and oversized
  references — each with a safe local diagnostic. One bad
  attachment never blocks a good one.
- Loaded images travel on `ProviderRequest.attachments` (base64 + media type +
  byte count + sha256). The Anthropic (`image`), OpenAI-Responses
  (`input_image` data URL), and Google (`inlineData`) adapters render them as
  native image blocks attached to the latest user message; in the tool loop the
  attachment rides only the first provider call of the turn so later tool-result
  messages are never mis-tagged. Providers without multimodal support ignore
  the field.
- The user's literal prompt text is preserved verbatim. Only safe metadata —
  counts plus each loaded image's media type, byte count, and sha256 — crosses
  the archive boundary
  (`image_attachment_count`/`image_attachment_loaded_count`/`image_attachment_failed_count`
  on `CodingSessionResult`, forwarded into `AdapterResult.metadata` and thus
  the finalized record, in the tool loop — alongside the matching
  `file_reference_*` counters). The raw base64 image bytes live only on the
  in-memory provider request and are not written to the immutable full-content
  native product session tree. Only the allowlisted counters cross into the
  separate metadata-only workflow archive/catalog; raw image content never
  crosses that boundary.

Phase 3.1b preserves one characterized fatal-result exception: when three
malformed tool calls terminate a turn after an image was successfully attached
to its first provider request, `CodingSessionResult` retains zero-default image
counters. Correcting those public adapter/archive metadata values requires a
dedicated compatibility slice with JSON, adapter, and archive contract coverage;
the coding-session state extraction does not change them.

Image attachment limits apply during I/O: each opened descriptor is checked for
a regular file and read up to the remaining per-image/aggregate budget plus
one rejection byte. File growth cannot trigger an unbounded read. Explicit
outside-workspace image paths retain the read tool policy.

### Native Explicit Multi-File Context Budget

The boundary raises the successful explicit file-excerpt budget from one to two
and keeps file reads explicit.

### Local Documentation Preview Decision

Historical local-only decision, superseded by hosted documentation on
2026-10-17. The original recommendation was:

> Recommendation: yes, for local preview/build only.

It allowed a minimal Zensical setup with
`zensical.toml`, `docs/index.md` and local recipes. Current local preview,
filtered strict builds, CI and Read the Docs publication follow
[documentation hosting](https://github.com/ephes/pipy/blob/main/CONTRIBUTING.md#documentation-hosting).

## Native Tool Boundaries

### Reusable Model-Driven Tool Executor

`pipy_harness.native.agent.tools.ToolExecutor` is the UI-free synchronous
boundary for one model-selected tool call. It receives a canonical
`AgentToolCall`, a `ToolContext`, and a registry of `ToolPort` implementations;
it owns lookup, a tool's optional `prepare_arguments` (Pi's `prepareArguments`,
run on the parsed arguments before validation; `edit` uses it to accept Pi's
legacy argument shapes), JSON/schema validation (also on its own as
`validated_arguments`, which the agent loop runs before the `tool_call`
policy; the loop then passes the arguments the hooks left as
`execute(..., arguments=...)`, which validates them again without preparing
them again), pipy-owned request-id allocation,
invocation, live output propagation, exact malformed/error observations, and
normalization into `AgentToolResultMessage`. Unexpected exceptions and invalid
tool return types still propagate. A caller may inject a wait port for the
single worker used by interactive cancellation; its closed result distinguishes
settled execution, operator abort, and local command without importing terminal
code. Headless calls execute directly, and callers schedule one call at a time.
An uncooperative cancelled worker may outlive the bounded join; its invocation
output gate is closed before the caller receives the cancellation outcome.

The product tool-loop composition root keeps per-turn budgets, extension
preflight/result hooks, execution timing, canonical event ordering,
malformed-fatal-after-three policy, provider history, session-tree writes, and
run/turn termination. Budget exhaustion remains a nonterminal error tool result.
The TUI translates its existing wait outcome into the closed executor signal at
the composition seam. `ToolContext.output_sink` remains synchronous, so live
update backpressure and failures propagate before execution completes. Each
call receives an immutable correlation binding and a private output gate that
stops admitting callbacks before return, so an abandoned worker cannot emit as
a later call. Gate closure does not wait on an already admitted, backpressured
synchronous callback; if that callback finishes later, it retains the original
turn index and call identity. The executor orders the first cancellation signal against worker
completion: a result or exception completed after cancellation cannot replace
the balanced cancellation observation. The cancel event remains cooperative.
The `pipy_harness.native.tools` package initializer exports contracts only and
does not load concrete tools. This extraction changes no JSON/RPC/SDK,
extension, product-session, workflow-archive, or terminal representation.

### Reusable Provider-Turn Executor

`pipy_harness.native.agent.provider_turn.ProviderTurnExecutor` is the current
UI-free, synchronous boundary for one provider completion. It was introduced
at `pipy_harness.native.agent.loop.ProviderTurnExecutor` before the provider-turn
module received its ownership-specific name. The executor receives a
`ProviderPort`, `ProviderRequest`, canonical `AgentEventSink`, turn index, and
an optional caller-owned waiter. It publishes provider text and reasoning
chunks as canonical deltas and returns exactly one `ProviderResult` or typed
`AgentCancellationReason`. The interruptible path owns its worker,
`CancelToken`, exact first-cancellation versus completion ordering, bounded
cleanup, and a per-turn admission gate that rejects late deltas after
cancellation or return. An already admitted synchronous callback retains its
original turn binding and backpressure semantics.

The product composition root translates the TUI and RPC/external-abort wait
outcomes into the closed provider-turn interruption vocabulary. It continues to
own queued-message storage and promotion, provider-request construction,
extension policy and hooks, tool cycles and budgets, and the current zero-retry
and usage-accumulation policy. `ProviderTurnDeltaPolicy` keeps this executor
shared without changing caller contracts: the canonical loop uses text and
reasoning sinks, while the harness compatibility runtime requests its
established initial-turn-only text sink and passes `None` for reasoning or for
fully buffered follow-up turns. The compatibility composition derives one
required `stream_text_deltas` boolean beside `SdkAgentEventAdapter`; deltas then
travel only through the canonical event sink, and each follow-up explicitly
passes `False`. The serialized RPC boundary uses a callback-capable
accepted-abort latch; its executor callback is registered before the RPC provider
starts, preserving actual acceptance-before-completion order even if waiter
observation is delayed. Phase 2.2a did not itself extract the full provider/tool
cycle; the later completed Phase 2.2b moved that cycle into the canonical
`AgentLoop`, while product composition remains in `CodingSession` and
its typed collaborators. The old `_ProviderTurnCompletion`, delta
sink helpers, headless/TUI completion helpers, and active-turn cancellation
helper are removed rather than retained as a second implementation.

Slice 10 executes each harness/SDK compatibility turn under this executor's
delta-admission gate and typed outcome contract. A thin private compatibility
adapter makes the final injected `ProviderPort.complete(...)` call with the
established text-only or buffered sink shape. It rejects a non-`None` reasoning
sink or cancellation token because this synchronous, no-waiter compatibility
path supports neither channel. `ProviderTurnDeltaPolicy` construction, executor
collaborator validation, and these adapter channel violations escape through the
internal invariant contract rather than being mislabeled as provider failures.
`ProviderRequest` construction/validation failures and exceptions actually
raised by the injected provider — including `ValueError` and `TypeError` —
retain the compatibility failed-result and metadata-lifecycle projection. No
parallel provider-execution pipeline remains. Executable contracts drive
independently observable providers through real executor calls on both sides
and compare emitted text
deltas, final text, and all six normalized usage counters. They also prove the
intentional non-equivalence of metadata fixture intents versus canonical
provider tool calls and pin typed provider cancellation to the established
compatibility failure/archive projection without retaining private provider
detail. The old fixture `native.tool.ToolPort`, supervised patch apply, and
verification seams do not satisfy canonical model-driven tool contracts and
therefore remain owned only by `NativeHarnessCompatibilityRuntime` rather than
being wrapped as false equivalents.

The module imports provider/cancellation ports, native value objects, and
canonical agent contracts only. Its fresh-process import gate excludes UI/TUI,
automation, extensions, product-session and compaction modules, provider
construction and concrete transports, capture, and the metadata-only workflow
archive in either provider-port/executor import order. The canonical agent
package does not eagerly re-export the executor. This extraction changes no
JSON/RPC/SDK/session/extension format, queue ordering, retry policy, or privacy
classification.

### Bounded Request Retry Contract (D4a)

> **Superseded in part by DF1-F4 (Pi's agent-level auto-retry).** Eligibility
> is now Pi's `isRetryableAssistantError` text classifier (plus pipy's
> structured `retryable` flag) with a context-overflow veto, and has **no
> progress, payload, or usage condition**. Every provider is retried: one
> without the prepared capability is called again with the same request.
> `RetryCompleted` / `auto_retry_end` is published once per sequence, and
> the cancelled text is `Retry cancelled`. Ordinary turn retries use no jitter.
> The statements below about no-progress evidence, Codex-only support, and
> per-reissue end events describe the original D4a design. See
> [Retries](providers.md#retries).

This is the implemented request-retry contract. D4a1–D4a2 provide the prepared
provider and canonical executor seams, and D4a3 activates them for ordinary
product requests. The executor returns one final result and hands intermediate eligible failures
to the canonical loop on the caller thread before scheduling. The loop owns
failed-message assembly and the existing projection owns state-first persistence. Auxiliary summaries and compatibility calls do not opt
in merely because the event vocabulary exists.

The coding session owns enabled/limit/delay policy. Capture one immutable policy
for each accepted ordinary provider request, using the existing settings resolver:
provider retry-count override inherits the global count when absent, retry count
plus one is clamped to 1–10, and disabled means one attempt. Managed execution
uses that single logical-attempt allowance instead of nesting
the provider's standalone retry loop. Existing Codex WebSocket negotiation and
SSE fallback remain bounded to at most three physical requests per logical
attempt, hence at most `3 * max_attempts` overall. Do not spend another independent
retry allowance inside an attempt. Authentication setup remains non-retryable
by the canonical mechanism. Settings changes affect later requests.

D4a1 exposes a parsed finite nonnegative `retry_after_seconds` value in prepared
failure metadata, retaining the existing parser safety ceiling but without capping
it against the provider object's standalone retry policy. D4a2 owns exponential
backoff/jitter and the final cap: use the greater of that delay and a valid server
request, capped by the session-captured policy's maximum delay. Ignore malformed
server hints. `RetryScheduled.delay_ms` describes this chosen bounded delay.
The ordinary provider-owned path keeps its current delay and metadata caps.

A narrow optional provider capability supplies request-local prepared execution.
The provider prepares encoded input, generated tool identifiers and extension
headers once, after cancellation admission, and keeps them private for that
completion. It owns transport selection, protocol parsing and affirmative progress
reporting. The canonical owner supplies the logical attempt ordinal and fixed limit.
Each prepared attempt reports its actual bounded transport count and explicit
progress; it performs no same-level retry or exponential sleep. Fallback shares
the attempt's progress marker and stops after any accepted provider event.
Providers without that capability receive one existing `complete` call; diagnostic
metadata alone does not opt an injected provider into canonical reissue. Standalone
provider calls and the one-shot CLI runtime retain their existing defaults.
D4a initially enables the capability only for Codex; `openai`, `openrouter` and
non-capable injected providers still get one ordinary call when retry is enabled.
Product tests pin that initial support boundary.
Start-gated forwarding waits for abort registration and checks cancellation
before preparation. A wrapper around a provider without the capability returns
no prepared handle and keeps the ordinary single-call path. No mutable provider
policy, concrete-provider imports in the executor, or mandatory request field is
introduced.

D4a1 implements that provider seam and the start-gated capability forwarding.
The Codex handle keeps prepared authorization, body and extension headers for
sequential use, rejects a changed fixed attempt limit, and reports logical
attempt, exhaustion, progress and actual transport starts on every prepared
outcome. Its prepared path performs no provider-level backoff or logical retry;
ordinary `complete` and the compatibility runtime retain their established
behavior. The executor selects this capability only when explicitly supplied a managed
retry policy; default calls remain ordinary.
Attempt ordinals must advance by exactly one; skipped or repeated ordinals raise
`ValueError` without consuming the next valid attempt. Overlapping or reentrant
calls on the same request-local handle raise `RuntimeError` without starting
another transport.

The canonical provider-turn boundary owns reissue before returning the final
outcome to `AgentLoop`. Reuse the same frozen request, provider binding, accepted
iteration and tool authorization. Do not rerun request preparation, compaction,
request-policy hooks, renderer setup, accepted-input publication, or previous tool
effects. Eligibility follows the current shared Pi-compatible classifier without
progress, payload or usage vetoes (DF1-F4). Ordinary intermediate eligible failures
publish their real usage sample, stopped assistant, guarded history/tree append,
ProviderFailed and turn/agent attempt completion. They do not settle the logical
operation or queue claim. Private auxiliary summaries continue suppressing
assistant content, usage and ordinary lifecycle; only accepted final summary
publication changes context.


Cancellation and stale-context handling use existing owners. Backoff and in-flight
execution remain interruptible by the accepted operation's abort signal and TTY
waiter. A cancellation accepted before reissue prevents that request; final
completion/cancellation precedence retains the executor's ordered contract. Late
workers cannot start another attempt or publish new retry events after retirement.
The phase's published done marker establishes settlement: a worker thread may
still finish its epilogue afterward, while a premature settled wait without that
marker remains unsettled and receives bounded cancellation and join.
D4a2 introduces an injected `before_reissue` callable and immutable validated
managed retry policy at the canonical executor boundary. It invokes admission on
the calling control thread after interruptible backoff and immediately before
starting the reissued provider phase. DF1-F4/F4b apply captured managed policy to
all providers; preparation remains an optional frozen-handle capability. D4a3 supplies the product
closure over the originally captured `CodingRunContext`: revalidate its witness
under the existing state mutex, then release it before I/O. The canonical executor
must not import product state or resolve that witness itself. A mutation after
that admission is rejected
at the existing guarded publication boundary; do not hold a session/generation
lock over backoff, provider execution or callbacks. Stale-context exceptions
retain existing fatal lifecycle cleanup rather than becoming transient failures.

Retry lifecycle events are emitted only by the calling canonical control thread.
One executor operation owns cancellation across provider-attempt and delay phases;
workers emit only the existing gated deltas. Settle a worker phase before choosing
or scheduling another. An intermediate failed phase is not final completion and
cannot make a later accepted abort lose to an earlier failure. Re-arm callback-based
abort admission before each provider phase; the existing one-shot start gate is
not sufficient for reissue. No retry event callback may outlive operation retirement.
The executor may use private phase synchronization; no product event queue, new
session lifecycle owner or callbacks under shared locks are introduced.

Reuse `RetryScheduled`/`RetryCompleted` and `auto_retry_start`/`auto_retry_end`.
For each reissue, emit start before its delay; emit end once when the sequence
succeeds, exhausts, is cancelled or cannot continue (DF1-F4). The ordinal is 1-based and `maxAttempts`
is the configured maximum reissues (`max_attempts - 1`); both exclude the initial
logical attempt and transport fallback. Provider metadata instead counts total
logical attempts including the initial call; its `attempt`/`max_attempts` values
are not the retry-event ordinal/limit. Product documentation records both meanings.
On cancellation, the sequence end is unsuccessful with a fixed cancellation
failure. Backoff cancellation emits no RunCancelled or new aborted assistant;
AgentRunSettled carries CANCELLED with the original reason and existing status
routing. Active-attempt cancellation retains normal stopped-partial settlement.
If reissue admission raises after start was emitted, the caller emits one failed
end with a fixed admission-rejected failure before propagating the admission
exception through fatal lifecycle cleanup. This does not convert the exception
into a provider result or permit another attempt. If that end callback itself
raises, normal callback-exception propagation applies; delivery cannot be promised
to a failing sink. A later failed-message acceptance or durable append error remains
the primary exception if retry-end notification also raises; a bounded note records
only the secondary exception type, and no further provider attempt begins.
DF1-F4b slice 2 composes the footer from an immutable current coding-state
snapshot and current branch system anchors captured with the coding-effect/tree
coordinator lock first, then the distinct coding-state/generation lock. The
required session_tree_section port retains active tree pointer selection and tree
work in that outer section; the order is never reversed. It reuses agent.history.estimate_context_tokens: last positive successful
stored assistant usage plus independently rounded chars/4 trailing messages;
stopped usage does not anchor context. No anchor estimates all messages and the
replayed system state. Model switches change the selected window denominator;
resume, branching and compaction replace the estimated projection without using
run-lifetime usage. With a compaction suffix, full estimation remains conservative
until that suffix is removed, including after a later successful response; system
and suffix are counted once. This intentionally differs from Pi's unknown meter
until a new post-compaction usage sample and is not an acceptance guarantee.
All-branch session token/cost accounting remains unchanged; RPC contextUsage is
outside this slice.

DF1-F4b completes each failed attempt with ProviderFailed, MessageCompleted(error),
TurnCompleted and AgentRunCompleted(will_retry=true) before scheduling; actual
reissue admission starts fresh attempt visibility without repeating accepted input. Callback exceptions propagate through
existing cleanup; no next provider phase starts after a retry callback throws.
D4a2 pins these rules with thread-identity and event/cancellation traces. Failure
details remain private product content; workflow capture may keep only existing
safe counts and bounded classifications.

D4b1 opts semantic-compaction summaries into the same mechanism separately,
preserving their suppressed output channels, original generation/history/tree
witness and state-first publication. Branch summaries remain outside that opt-in.
D4a does not add RPC retry controls, queue migration, public session control
methods, a new provider family, or compatibility SDK behavior changes.

### RPC Retry Control Adoption Contract (D5d)

D5d exposes the implemented D4a ordinary-request retry policy and retry phase to
RPC without giving the transport retry ownership. `set_auto_retry` accepts only
an exact boolean and calls a narrow, precedence-aware `SettingsManager` mutation
for `retry.enabled`. An equal effective value is an idempotent success. Otherwise
the owner updates an explicit trusted-project value when that layer supplies the
key, or the global layer when no higher writable layer supplies it. A conflicting
CLI/environment override refuses before any write. File replacement, in-memory
publication, and the success postcondition remain atomic under the settings I/O
lock. The request-preparation capture point decides policy: a request that has
already captured its immutable policy keeps it, and the next capture observes a
successful change.

`abort_retry` reaches a private, once-bound control port installed by the product
composition root. That port has no queue, enabled flag, active-state projection,
or transport-owned latch. Only canonical execution of an eligible ordinary
product request activates an exact, short-lived cancellation capability. Semantic
compaction and branch-summary retries use dedicated bounded status projection and
never install that ordinary cancellation capability. Every auxiliary provider uses
the captured managed policy; generic abort retains its existing summary owner.

The canonical executor activates the capability before publishing
`RetryScheduled`. It covers the interruptible delay, caller-thread reissue
admission, and reissued provider phase through the existing ordered per-turn
cancellation path. Retirement and result fixation share one synchronization
boundary with an abort request: if abort wins, the executor emits exactly one
unsuccessful `RetryCompleted`, starts no later attempt, and lets normal canonical
cancellation settle the run; if result fixation and retirement win, a concurrent
or later `abort_retry` is a successful no-op and cannot cancel the ordinary
provider phase, a promoted input, or a later run. Retire the capability before
publishing its final retry-completion event. Never invoke a transport callback,
event sink, latch signal, or provider operation while holding product state,
settings, queue, or control locks.

RPC retains command correlation and event projection only. `abort_retry` succeeds
when there is no active ordinary retry phase. Its response has no guaranteed total
order relative to asynchronous retry events; the canonical start/end/terminal
ordering remains authoritative. `get_state` gains no retry-active field, matching
the protocol surface. The existing generic `abort` still targets the accepted
run, while `abort_retry` is deliberately narrower. D5d adds no retry for request
preparation failures, no independent attempt allowance, no event-ordinal change,
and no public `ProductSession` or one-shot CLI runtime behavior.

### Semantic Compaction Retry Contract (D4b1)

This is the implemented contract; semantic summaries opt into canonical retries.
`ProviderMutationEffects.compact_context` retains ownership
of manual and automatic generation, its existing `_CompactionWork` witness,
conditional acceptance, and state-first persistence. Branch-summary generation
and acceptance use the separately selected and D4b3a-implemented
[D4b2 ownership contract](session-tree.md#branch-summary-ownership-contract-d4b2).
D4b3b now supplies canonical private branch retry and cancellation while
retaining that acceptance boundary.

Capture one settings-derived immutable managed policy for the selected summary
request before provider work, under the existing mutation-I/O then shared
generation/settings/state guard order. Do not acquire mutation-I/O while holding
only the inner guard. Capture policy for every provider with zero jitter; use
optional preparation on the original binding before waiter wrapping, preserving
ordinary completion and cancellation delegation for non-prepared providers. Reuse the
canonical executor's prepared handle, retry eligibility, bounded delay and
cancellation rules. Capture the policy once; later settings changes affect later
requests. Never rerun cut selection, request preflight, extension hooks, header
capture or request freezing to retry an accepted summary request. The one summary operation
can contain multiple logical provider attempts, each retaining D4a's bounded
physical transport accounting in provider result metadata. Retry ordinals exclude
the initial attempt; physical transport fallback is not another logical retry.
No extra product usage sample or ordinary assistant event is introduced for a
private summary. Dedicated bounded `summarization_retry_*` statuses are public;
only the final executor result reaches existing summary validation. The frozen
request's budget preflight runs once, before completion, not again per reissue.

The caller-thread reissue admission closure checks the original full compaction
witness using the existing mutation-I/O then generation/session lock order:
coding snapshot, exact tree and mutation epoch, pointer epoch, generation identity
and id, publication epoch, and absence of terminal/pending publication. Release
those locks before delay, provider work or callbacks. Keep the final guarded
acceptance check after generation; admission is not permission to publish after
a later mutation. Manual stale work returns the existing bounded context-changed
refusal; automatic stale work retains `CodingContextChangedError` and its fatal
cleanup. Use a private stale signal to unwind reissue and select the outcome via
`_stale_compaction(trigger)` outside the provider-failure handler. Do not reuse
ordinary run-context admission's `CodingContextChangedError` for a manual
summary: the current generic compaction handler rethrows that exception.

Summary content remains private: both delta channels stay disabled. The dedicated bounded status translator suppresses ordinary assistant lifecycle
and exposes only private-safe `summarization_retry_*` statuses to JSON/RPC sinks.
Progress, payload and usage do not veto the shared retry classifier. Exhausted,
failed, cancelled or stale generation
publishes no compaction entry or accepted summary. Cancellation uses the existing
operation's waiter/abort and settlement boundary, including between attempts.
When neither a terminal waiter nor an external abort signal exists, synchronous
delays are bounded but have no cancellation source. Manual pending-input and automatic run settlement remain with their current owners.

Successful recovery conditionally accepts the original cut once and persists its
summary once. Generation failure must remain distinct from append failure after
acceptance: accepted in-memory state survives a persistence exception. No rollback,
new transaction, queue owner, retry control, public API or one-shot CLI runtime
change is introduced. Tests pin manual/automatic outcomes, cancellation and stale
ordering, private output/events, and acceptance/persistence counts with scripted
providers; live semantic-summary quality remains unverified.

### RPC Compaction Adoption Contract (D5c)

D5c reuses the semantic owner above through the private native control described
in [the SDK contract](sdk.md#d5c-rpc-compaction-control-adoption-contract). A
manual RPC request is a typed, idle-only operation in the existing queue-owned
active slot. The native worker claims its exact token, uses the same fresh abort
latch as provider and summary execution, and settles it once after success,
refusal, cancellation, stale work, or failure. Literal custom instructions reach
only `compaction_request` as additional summary focus. They do not become a user
message, durable instruction entry, workflow event, or ordinary provider hook.

The implementation must replace notice-text inference with a typed bounded
compaction result/status sufficient to project success, cancellation, ordinary
failure, and accepted-but-not-persisted failure. It must not weaken the existing
terminal behavior: terminal `/compact` still propagates a persistence exception
after state advances. RPC reports that state-first case with an end-event result
and an error response, never as an unaccepted cut and never by rolling back.
Private summary events, retry phases, deltas, and usage stay suppressed.

Automatic observation wraps the existing preparation call rather than moving
the call or creating a scheduler. A real selected attempt emits one start and
one end; unknown-window message/byte pressure uses `threshold`, while a known
window's estimated preflight pressure uses `overflow`. `willRetry` remains false
because the ordinary provider request has not yet run. The accepted cut still
changes that same prepared request, and stale automatic work retains its fatal
`CodingContextChangedError` cleanup. All compaction activity-state reads and
writes use one owner guard.

RPC persists an exact-boolean `set_auto_compaction` through a precedence-aware
settings-owner operation. It writes the trusted project layer only when that
layer explicitly supplies the effective key, otherwise the global layer; a
conflicting CLI/environment override refuses before any write. Equal effective
values are no-op successes. Settings capture, rather than command arrival time,
decides whether an in-progress preparation uses the old or new value. No
native-control gate spans the settings filesystem write. A successful persistent
compaction requires an exact retained entry ID; an explicitly non-persistent
session reports `firstKeptEntryId: null` and performs no durable append. The
transport retains only command correlation, Pi-shaped projection, and JSONL
serialization; it owns no compaction policy, summary, tree mutation, activity
flag, or enabled flag.

### Canonical Agent Usage Accounting

`pipy_harness.native.agent.usage.AgentUsageAccumulator` is the reusable owner
of provider-neutral usage telemetry. It accumulates input, output, reasoning,
cache-read, and cache-write tokens; keeps the last provider turn's context
total; preserves the existing subset-versus-separate cache-counter heuristic;
and projects immutable canonical `AgentUsage` snapshots. Missing usage resets
only the last-turn context count, preserving the cumulative counters.

Optional cost accounting receives an `AgentTokenPricing` value at construction.
That frozen value mirrors Pi `ModelCost`: it validates and normalizes four
finite, nonnegative per-million rates (input, output, cache read, cache write)
plus optional request-wide `AgentTokenPricingTier` tiers. Each turn is priced
with Pi `calculateCost`: uncached input (the prompt minus inclusive cache
counters), output including reasoning, cache reads, short cache writes, and 1h
writes at twice the tier's input rate, with the tier chosen by the whole prompt.
The accumulator also keeps the uncached-input total (Pi `Usage.input`). The
product composition root (`repl/turn_leaves.py` `pricing_for`) prices the
selection from its resolved catalog row, including `models.json` overrides,
and injects the value, so the reusable module has no dependency on a
pricing catalog, provider selection, terminal/UI, product session, capture,
workflow archive, or concrete provider. It remains a direct-submodule runtime
and is not eagerly re-exported from `native.agent`.

Phase 2.2b.1 changes no provider payload, usage event, footer/context-meter,
JSON/RPC/SDK/session/extension, retry, budget, or queue behavior. Later ordered
cuts move agent-history compaction (2.2b.2), add the tool-capability port
(2.2b.3), establish provider-request/run-effect/usage/active-input seams
(2.2b.4), and perform the full headless `AgentLoop` cutover (2.2b.5). Product
queue/lifecycle ownership remains Phase 3; persistence write relocation
completed in Phase 3.3.

### Canonical Agent Runtime Ports

Slice 2.2b.4c added three narrow synchronous contracts in
`native.agent.runtime_ports`, of which two remain. `AgentUsagePublisher`
accepts one normalized provider sample together with the cumulative run
snapshot and exact last-turn context total; and `AgentQueuedInputPort` takes at
most one product-selected steering or follow-up value. The queued value is
full-content `ProductContent` because it remains outside canonical conversation
history until the next run accepts it as an `AgentUserMessage`.

The third original contract — `AgentRunEffectSink` accepting the closed
`AppendAgentMessage` effect — was removed in Phase 3.3. Durable product-session
persistence is no longer a reusable-loop effect: it is a live projection inside
each mode's fixed agent-event composite. `ProductSessionEventProjection` turns
each canonical completion event into an `AppendProductMessage`, and the
`NativeProductSessionActionSink` (in `native.agent_adapters`) forwards it to
`product_session.append_message`. Accordingly `AgentRunEffectSink`,
`AgentRunEffect`, and `AppendAgentMessage` no longer exist in
`native.agent.runtime_ports`, and `NativeAgentRunEffectSink` was deleted from
`native.agent_runtime`.

The product adapters are callback-composed and late-bound so `/new`, resume,
model changes, and other session/usage resets cannot leave them pointing at a
stale accumulator. Publications are synchronous: session usage absorbs
before `UsageUpdated`, and callback failure propagates before later loop work.
Durable persistence is no longer one of these adapters — since Phase 3.3 the
append happens during a canonical completion event's dispatch, inside the
composite's `ProductSessionEventProjection`, rather than as a separate effect
between events.
Provider telemetry is normalized once into `AgentProviderUsageSample`, retaining
the established integer coercion, cache-counter classification, explicit-total
fallback, cumulative totals, and footer/context behavior.

These ports do not move product policy. Terminal and extension queues retain
their storage and priority; positional seeds retain precedence over extension
continuations. Native queue/control owns RPC reservation, idle transition,
abort, `agent_end` settlement, and `agent_settled` admission. The agent-facing queue contract
has no enqueue, peek, count, mode, clear, reserve, settle, or lifecycle method.
It can ask for one already eligible controller-selected item after a run
settles, and `None` hands control back to the product input lifecycle. Durable
session-tree writes still execute in the product callback (`append_message`),
but since Phase 3.3 the trigger is the persistence projection rather than a
reusable-loop effect.
The closed queued-input kind remains attached through terminal, extension, and
RPC delivery, so a queued value beginning with `/` or `!` bypasses local command
and shell dispatch and reaches the provider verbatim.
Public JSON/RPC/SDK/session/extension formats, extension hook order, and the
metadata-only archive allowlist are unchanged. Full provider/tool-cycle
ownership remains Slice 2.2b.5.

### D1b request-preparation cancellation contract

D1b implements this contract. Automatic semantic
compaction runs during request preparation, before the ordinary provider request.
Cancellation there must settle the accepted iteration rather than continue into
request hooks, renderer refresh, or provider execution.

`AgentLoopRequestPreparation` carries exact canonical history and exactly one
of a valid request snapshot or a typed `AgentCancellationReason`. Validate either
alternative, the accepted-message anchor, and request-overlay exclusion before
turn-start events. The canonical loop installs validated history and preserves
its existing turn-start ordering. For the cancellation alternative it delegates
directly to its existing provider-cancellation settlement with a cancellation-only
`ProviderTurnOutcome`; it never calls the provider-turn port.

This reuses the current cancellation events/status effects and post-run queued
input handoff. The accepted user message is recorded once; earlier completed
tool effects remain intact. No ordinary provider result, usage sample, or tool
execution follows cancelled preparation. Genuine preparation exceptions continue
to propagate. There is no mutable pending-cancellation field, synthetic request
snapshot, extra queue, or separate cleanup protocol.

The coding request-source adapter forwards the exact preparation value. After
summary cancellation, its producer returns immediately before ordinary request
construction, provider-request hooks and renderer refresh. Manual `/compact`
returns its cancellation notice without publishing a summary; existing input
owners retain steering and local commands. Tests pin invalid alternatives,
anchor/overlay rejection, first/later-iteration event and queue behavior, no
ordinary request after cancellation, and successful reuse on a subsequent run.

### Guarded coding-run publication contract

The D1b0 prerequisite is implemented. `CodingSessionState`
owns one scoped run witness: exact provider-binding identity plus a context-
replacement epoch. Advance that epoch on `begin_run`, explicit `clear_history`
and destination `rebuild_history`. Fresh bindings already invalidate provider
refresh/unavailable/rebind and model/reload publication; their assignment-only
publication methods remain unchanged. Ordinary canonical appends, mirrors and
accepted compaction stay within the same context. D1b's separate history epoch
still advances on those writes to detect changes during summary I/O.

`CodingAgentRunCoordinator.run_turn` atomically captures initial history and
installs the witness under the state mutex before constructing `AgentLoopRunInput`
or emitting `AgentRunStarted`. It uses that captured history without rereading it.
The capture also returns the exact binding; derive run pricing from those captured
provider/model labels outside the mutex through an injected lookup, not separately
read live labels. Initial tool-policy counters retain their accepted-input,
session-thread ownership; model rebind does not reset them.
The mutex is released for the run body; no effect lease or shared lock spans
provider I/O, callbacks or rendering. A `finally` clears only the exact witness
installed by that invocation. Overlapping accepted runs are refused, not supported
by another witness. Context-changing owners may still mutate while a run waits;
they invalidate its witness rather than being blocked by its lifetime.

Under the same state mutex, validate the active witness before preparation and
final `mirror_history`, canonical product `append_message`, `apply_compaction`,
and `absorb_usage`. With no active witness, existing session-thread-owned writes
remain admitted: `!` shell-context appends and manual `/compact` still work.
Only a present, mismatching witness raises. A mismatch raises one bounded coding-context exception before
that writer mutates the newer context. Include usage: provider settlement
publishes it before assistant message completion, and a model rebind replaces
the accumulator. Existing session-thread-owned counters retain their ownership.
Canonical appends/mirrors/compaction do not replace the witness's context; never
infer ownership by tuple equality or expected counts of message/epoch updates.
The first accepted message's temporary duplicate in live state remains normalized
by ordinary canonical mirrors without false staleness.

Run-dependent reads use the same guard. Request preparation first performs its
guarded mirror and any automatic compaction, then captures the coherent
post-compaction binding/history/summary-suffix value under the state mutex. It
builds the request and invokes hooks outside the mutex, then revalidates before
returning that exact post-compaction history. Thus an accepted automatic cut and
summary affect this same request and the canonical loop continuation. Do not use the unvalidated trailing `state.messages` read after hooks.
The provider-completion adapter validates and captures its provider from the run's
binding before execution, rather than rereading a possibly replaced live provider.
A context change before either guarded read raises the bounded exception; a
change after provider admission is caught before later mutable publication. The external-abort wrapper must also wrap this captured provider instead of
rereading live state. No lock spans provider/header hooks, pricing lookup or
provider execution.

Binding identity deliberately invalidates even history-preserving provider
refresh/unavailable transitions. Current reload invokes them outside accepted
runs; if they occur during a run they close it at its next guarded boundary.
Do not weaken identity to value equality to make such refreshes pass. Reload
usage fallback publication is paired with binding replacement under the same
shared mutex in the existing generation publisher; it is not an independent
in-run usage-replacement operation.

The composition-owned product-message append wrapper holds the outer coding-
effect/tree lock across guarded live-state append and the synchronous append to
the selected active tree. Release the inner state mutex before persistence.
This preserves state-first failure behavior while preventing a context mutation
between live acceptance and durable append. The pure product coordinator keeps
its existing injected persistence port. No concrete tree dependency enters state
or coding-run coordination.

Stale-write exceptions escape the coding run before further settlement or queued
input retention and follow existing controller exception cleanup, closing the
`CodingSession` lifetime. There is no live recovery, retry or new finalized-result
conversion. A subsequent separately started lifetime can use the newer context.
Already admitted observer/render callbacks retain existing semantics; the guard
protects mutable product history/tree/usage, not rollback of arbitrary callbacks.

Tests cover supported retained model mutation before first preparation, mutation
between the preparation mirror and guarded read-back, mutation between preparation/
turn-start and canonical append, later-iteration mutation
after completed tools, mutation before usage/final-history publication, explicit
clear and equal-content rebuild, coherent binding/pricing/provider reads, witness
cleanup, ordinary multi-iteration runs, out-of-run shell/manual compaction writes,
and tree/state lock ordering. Preserve assignment-only publisher and privacy
gates. Expected sources are existing coding state/run coordination, REPL wiring
and preparation; no event schema, second queue or lifecycle framework is needed.

D1b's separate summary snapshot additionally detects same-context history/tree/
generation changes during summary work. Automatic freshness loss raises the same
bounded exception before ordinary request construction or turn-start publication;
freshness loss wins when cancellation coincides. Unchanged-context cancellation
uses the typed preparation alternative, and manual stale compaction reports
refusal. See [the compaction contract](compaction.md#guarded-run-context-and-stale-automatic-summaries).

### Internal Persistent Coding Lifetime

`CodingSession._open_lifetime` composes the existing product once and exposes an
internal seed/drive/close handle composed by existing `repl/wiring.py`. Wiring
enters the shared startup-candidate scope and passes its candidate to the facade's
explicit wiring-input conversion callback. It keeps the same coding state, input queue,
controller, generation, effect coordinator, and mutex across explicit idle
yields. `CodingSession.run` and this internal path use the same controller-owned
lifecycle and loop; the stream path retains blocking input and EOF semantics.

A drive without a fresh-input reader drains outboxes and eligible inputs,
emits any pending settlement, then drains and polls again before yielding idle.
Observer-enqueued continuations therefore run before the caller regains control.
The persistent path emits no fresh-input separators into its diagnostic stream.
Idle does not finalize, close, or fire shutdown. Explicit close is idempotent;
fatal/exception exits retain the established once-only cleanup and exception
precedence. Driving after disposal refuses, including a failed-startup handle.
The startup-candidate scope surrounds the full context and preserves cleanup on
construction failure; `session_start` failure does not fabricate a shutdown
bookend for an unstarted session.

Run witnesses still belong to individual `CodingAgentRunCoordinator.run_turn`
invocations, including semantic preparation and cancellation, and are released
before idle. Stale context still closes the lifetime through the existing bounded
exception path. This seam adds no cross-thread control, alternate queue, public
SDK, or changed persistence guarantee; see [the D2 SDK contract](sdk.md#d2-implementation-contract).

### Public Product Session Embedding

`pipy_harness.sdk.create_product_session` exposes the persistent lifetime through
`product_api.py`. It requires an explicit tool-capable provider and validates the
workspace before reusing one adapter's shared preparation. Public submissions
are literal multiline provider content and drive the existing queue through
continuations to idle; they do not restart the session or create archive runs.
Fixed canonical observation is full-content. Immutable native snapshots,
submission and disposal are construction-thread operations with callback reentry
refusal; only cancellation is cross-thread.

`CodingInputQueue` owns each submission's atomic claim, fresh accepted-abort
latch and exact settlement through true idle. A stable native signal view binds
once after successful startup, captures the queue-owned claimed latch under the
queue guard, then observes, registers or signals only after guards are released.
Exact-token retirement prevents stale cancellation from affecting the next
submission. Provider and semantic preparation use canonical cancellation;
headless model tools select the same external signal through the existing tool
waiter/executor. Completed tool effects are not undone. RPC receives that model-
tool capability while retaining its legacy transport reservations/settlement
until D5a3b and its separate direct bash boundary. Headless runs with no abort
signal keep direct tool execution. Native lifecycle cleanup and snapshot/state
ownership are unchanged. See [SDK](sdk.md) for construction, diagnostics,
privacy and failure semantics; the one-shot CLI runtime remains separate.

### Cross-Provider Tool-Correlation Replay Contract (D8a)

Canonical `AgentAssistantMessage` tool calls and `AgentToolResultMessage`
results keep the provider-returned correlation ID unchanged. The native session
tree stores and reconstructs that raw identity so the Responses adapters can
split Pi's compound `call_id|item_id` value during replay (OpenAI, Azure and
Codex all store it, as Pi does).
Neither public reopen nor another session transition rewrites history for the
selected target provider.

Every other shared provider wire compiles the raw ID at outbound serialization.
One pure `portable_tool_correlation_id` helper passes values matching
`^[A-Za-z0-9_-]{1,64}$` through byte-for-byte. For any other value it returns
`tc_` followed by the unpadded URL-safe Base64 encoding of the full SHA-256
digest of the raw UTF-8 value. This makes the projection deterministic,
idempotent, target-safe and collision-resistant. It is stateless: applying it
independently to the assistant call and paired tool result yields the same wire
ID without adding another mutable identity owner.

The Anthropic Messages serializer uses the projection for `tool_use.id` and
`tool_result.tool_use_id`, covering direct Anthropic and Bedrock. The Google
generate-content serializer uses it for both `functionCall.id` and
`functionResponse.id`, covering Generative AI and Vertex; its parser preserves a
returned nonempty `functionCall.id` as the raw canonical correlation and keeps
the existing provider-prefix/index fallback when the field is absent. The
shared OpenAI Responses serializer (OpenAI, Azure and Codex) applies it to the
call part of the id for both `function_call.call_id` and
`function_call_output.call_id`, and sends the item part as `function_call.id`
the way Pi's `convertResponsesMessages` does: kept for the model that made
it, `fc_<shortHash>` for another provider's compound id on a target that
accepts them (Pi's `*_TOOL_CALL_PROVIDERS`), dropped otherwise and whenever it
is not an `fc_` id. The shared Chat Completions serializer uses it for
assistant `tool_calls[].id` and result `tool_call_id`, covering OpenAI Chat,
ds4, Mistral, OpenRouter and Cloudflare.

Executable acceptance proves safe passthrough; deterministic, distinct and
idempotent unsafe mappings within the portable alphabet and length; paired
projection through all four shared wire owners; Google returned-ID preservation
and fallback; and the Responses compound split. One strict durable-tree
reopen through a real Anthropic adapter with fake HTTP must prove that a stored
Codex-style tool pair reaches the target with matching portable IDs and that no
historical tool effect is executed again. Raw canonical messages, durable JSONL,
session ownership and in-place provider/model switching remain unchanged.
Provider provenance, rich ordered content, schema migration, history repair and
provider expansion are non-goals. Live provider acceptance and cross-provider
semantic answer quality remain unverified.

### Model-Aware Request Budget Contract

D3a1 implements the pure measurement and catalog-provenance foundation below;
D3a2 implements recoverable preparation refusal and its result projections.
D3a3 implements live ordinary/auxiliary admission and the initial whole-group
attempt; D3b4 extends known-limit automatic selection to safe within-run cuts.
Task state remains in the sole [backlog](backlog.md).
D1 semantic continuity and D2 persistent lifetime remain the foundation. Budgeting
is an estimate of the native request, not a guarantee of provider acceptance or an
exact tokenizer/wire-size calculation.

**Measurement and limits.** A pure bounded helper in
`native/coding/request_budget.py` returns immutable numeric components for system
text, effective messages, tool names/descriptions/schemas, tool calls/results,
images, framing and output reserve. It reads supplied values only: no callbacks,
filesystem/provider access, retained private request bodies or workflow capture.
When canonical messages exist, do not count `user_prompt` again as a second
message. Request-only overlays are counted where provider-visible but remain
absent from canonical history and semantic-summary input.

The implemented `estimate_request` consumes a frozen `ProviderRequest` plus an
explicit extracted image count and output reserve. Text fields each use
`ceil(UTF-8 bytes / 3)`. Tool schemas use compact JSON with literal Unicode before
that calculation. Tool-call names, correlation IDs and argument JSON are counted;
result content, names, IDs, error flags and added tool names are counted separately
from ordinary message content. Framing adds 32 per request plus 8 per message
(at least one), advertised tool, tool call and image. Each image adds 4,096,
independent of compressed bytes. Safety adds `ceil(input subtotal / 4)` across
those components, followed by the separate output reserve. Empty text costs zero;
empty requests still carry framing and safety. All arithmetic uses integers.
`RequestEstimate` retains only immutable numeric components and totals, never
private request bodies.

These deliberately cautious heuristics include every known assembled-request
component; unknown wire framing and image tokenization still prevent an absolute
no-underestimation guarantee. Image compressed bytes/base64 length are not visual
token counts. The helper neither loads nor inspects attachments and never invokes
header callbacks. The caller supplies an extracted image count; the helper does
not import `ProviderImageAttachment`, whose module imports a concrete read tool
outside the coding package dependency gate. Frozen tool-schema validation reuses the
canonical request boundary.

`NativeModelSpec.context_window_source` records `builtin`, `configured`,
`default`, `extension_placeholder`, `fallback` or `unspecified` provenance.
`declared_context_window` returns the existing numeric limit only for built-in
static declarations or explicitly configured custom/override limits. An omitted
custom limit retains its historical numeric default but is unknown for budgeting;
output-only overrides preserve the existing provenance. Extension placeholders,
raw rows with unspecified provenance and fallback rows cloned for another model
ID remain unknown, even when their retained number came from a declared base row.
Reloads preserve provenance alongside immutable model metadata. The static table
is a declaration, not a live-provider measurement; providers and catalog values
are unchanged. Existing override-loader numeric behavior is retained: invalid
declared values are rejected by budget resolution, not recast as unknown limits.

The pure `resolve_request_budget` takes a positive declared context window and/or
positive explicit ceiling and resolves their minimum, either supplied value, or
unknown when neither exists. `RequestBudget` accepts a nonnegative output reserve;
a reserve at or above a known limit raises a bounded `ValueError` instead of
clamping. Invalid numeric types (including booleans) are rejected. Its `allows`
comparison includes equality, requires the same reserve as the estimate, and
returns no verdict for an unknown limit. These primitives do not read settings or
select models; the existing product
request/compaction owners now compose them into live admission.

Resolve limits for the captured provider binding through the existing catalog
composition owner, outside the session mutex, then revalidate the run/context
witness before admission or publication. Do not put live catalog lookup or
mutable limit state inside coding state. Static injected providers with no
resolved declaration remain unknown unless an explicit deployment ceiling is set.
Capture the related budget settings coherently under their existing bound state
guard; release it before catalog lookup or other effects. That immutable policy
applies to this request attempt; later settings changes apply to later attempts.
Existing settings ownership may supply positive `compaction.contextWindow` as a
ceiling: use the smaller of it and a declared model window, or that ceiling when
no declaration exists. This setting applies to whichever model is selected; it
is an operator policy, not discovered provider capability. It needs no new
factory argument or session-facade growth. Layered trust and settings guards stay
unchanged. Invalid numeric budgets produce a bounded actionable refusal rather
than an unbounded request or lifetime exception.

Use existing `compaction.reserveTokens` as the estimated output allowance. It
is not an enforced provider output cap: current adapters have distinct output
limit behavior, and `ProviderRequest` has no common output-cap field. A reserve
that leaves no input allowance refuses with an actionable configuration reason;
do not silently clamp it or claim guaranteed fit. Unknown limits without an
explicit ceiling retain the existing message/byte trigger and fixed recent-group
policy, with no model-aware fit verdict. `compaction.enabled` controls automatic
summary generation, not permission to send a known oversized request.

**Recoverable refusal.** The canonical preparation result has an exact
three-way alternative: frozen request, cancellation, or typed preparation
failure. Preserve history/accepted-anchor/overlay validation for every branch.
Refusal fails that accepted run while keeping the product lifetime usable; it
is neither operator cancellation nor a synthetic provider response. No provider
call, usage sample, tool repeat or `ProviderFailed` event is fabricated. A refusal
retains turn-start and accepted-user publication, but starts or completes no
assistant message: no provider response exists. Existing
failed turn/run events carry the result, and the existing queue owner performs
exactly one normal handoff. Earlier accepted input, completed tools and usage
remain intact. Pending input becomes deliverable through ordinary settlement.
Cancellation and stale-witness checks retain D1 precedence; refusal cannot hide
an invalidated run or accept a stale summary.

The existing coding state owns a separate immutable preparation-failure
projection for SDK snapshots; do not relabel it as provider failure or build a
second history owner. Its reader/writer inventory includes initialization,
accepted-run reset, context replacement, refusal publication, idle snapshot and
final result projection. All live reads/writes use the existing state guard;
publication also validates the existing live run witness. No callbacks or I/O
occur under that mutex. Clear the last preparation failure when a new input is
accepted or context is replaced, preserving existing provider-failure semantics.
The status adapter publishes refusal under the state guard before pending-input
promotion, truthful diagnostics and footer refresh, which run outside the guard.
Publication requires an installed run witness as well as a current binding and
context. D3a2 pins this branch through the existing `native/ui/state.py` reducer
and JSON/RPC projections:
no assistant message lifecycle events and no empty assistant block rendered by
the reducer. `turn_end`/`agent_end` retain their existing failed-turn shape,
including the required empty assistant value in `turn_end.message`; this is not
permission to change the public automation format. Full-content
canonical events and SDK snapshots may carry the typed failure; bounded
compatibility/archive projections carry only summary-safe failure classification,
never private preparation text or arbitrary failure type strings. The bounded
`CodingSessionResult.preparation_failure_type` and adapter metadata use only
`request_preparation_refused`. Print mode returns its existing failure exit path
and suppresses any earlier assistant answer when the final accepted run refuses.
That current refusal takes precedence over a retained earlier provider failure;
a terminal driver failure retains precedence over both. JSON/RPC envelopes and
aggregate lifetime result semantics stay unchanged. No new event bus or RPC
queue owner is introduced. D3a3 uses this infrastructure for invalid budget policy
and estimated final-request
overflow. Auxiliary summary refusal alone does not publish preparation failure.

**Product admission and one summary attempt.** After guarded history mirroring,
capture coherent binding/history/suffix. Measure a callback-free baseline with
already accepted system/context additions, current tools, request overlays and
first-iteration images. Under known-limit pressure and enabled auto-compaction,
allow at most one semantic attempt per provider iteration. A known limit replaces
the legacy message/byte trigger: below estimated pressure, history length alone
does not trigger auto-compaction. Unknown limits retain the old trigger. The first
candidate preserves the latest complete user group and may drop older complete
groups. If that retained baseline still exceeds a known limit, D3b4 may also
remove older complete cycles after the accepted user while retaining the newest
cycle. A protected newest cycle, system/tools or attachment set can still refuse.
Manual compaction
and unknown-limit legacy retention stay unchanged. `keepRecentTokens` remains
reported but inactive for D3a; do not claim token-target retention is implemented.

D3a3 preserved D1's unresolved durable-origin refusal. On the first provider
iteration of a persistent session, the newly accepted user is not yet a tree entry:
canonical turn-start settlement follows preparation. DF1-F5 found that this
refusal wedges a session: after an oversized turn, every next prompt's cut keeps
only that prompt and refuses again. A latest-one-group cut that keeps exactly the
accepted user now follows Pi's `appendCompaction(summary, null)`: the durable
entry stores its own id as `firstKeptEntryId` and keeps no earlier entry, and
turn-start, refusal or cancellation settlement persists the user once, after it.
Final hooks may still make the ordinary request fit; otherwise recoverable refusal
settles. Other unresolved origins still refuse. Later iterations can use the real
origin. See [Compaction](compaction.md); within-run representation changes remain
D3b.

Preflight the exact auxiliary semantic request (prior summary, optional labelled
retained task orientation, removed messages with each tool result cut to 2000
characters as in Pi's `serializeConversation`, final instruction and output
reserve) before canonical provider execution.
DF1-F5b prepares a bounded incomplete excerpt request when normal summary
preflight overflows, without multi-pass summarization. It estimates at most ten
decreasing candidates with the same reserve, executes at most one admitted
summary operation, bounds accepted recovery text and persists an explicit
information-loss warning. If even recovery framing cannot fit, it refuses
without publication. See [oversized summary recovery](compaction.md#oversized-summary-recovery-df1-f5b). Keep D1 cancellation, generation/context freshness, canonical
execution and state-first accepted persistence. Summary failure is distinct from
persistence failure after acceptance. A valid accepted summary can still leave
the final request too large; refuse the ordinary request without rolling back
that accepted compaction or retrying summary generation in the same iteration.

After the optional attempt, capture coherent context, invoke ordinary request
hooks exactly once, and freeze the final snapshot. Revalidate context and check
that exact snapshot before renderer refresh and provider admission. A hook that
creates overflow causes recoverable refusal, not another hook or compaction
loop. Keep D1's cancelled-preparation early exit before ordinary hooks/rendering.
Invalid budget policy is sampled from `SettingsManager.capture_compaction_budget_settings`
under the shared state guard alongside the run context. Catalog lookup runs outside
it with captured binding labels; settings changes after capture apply next attempt.
Immediately before a budget refusal, revalidate context/work, sample only the
existing external accepted-abort signal outside the mutex, and revalidate after
that effect. Observed external abort returns canonical operator cancellation;
staleness wins. This is a refusal-boundary sample, not an atomic guarantee for later
arrivals. Terminal input remains owned by the existing active-turn waiter and
ordinary input loop; synchronous refusal does not invent a terminal polling latch.

The product wiring and mutation owners compose this policy; canonical agent
code receives typed outcomes and does not import catalog/settings/compaction.

D3a1 owns pure measurement and catalog/config provenance. D3a2 owns canonical
refusal, existing coding status/state/result projection and coupled consumers.
D3a3 owns composition in `repl/loop_step.py`, `loop_scope.py`, `wiring.py`,
`provider_selection.py`, shared preparation where needed, and existing settings
accessors. D3a1 implements pure min(declared limit, explicit ceiling) resolution;
D3a3 adds the `compaction.contextWindow` accessor, validation/reporting and runtime
use through `settings_report_lines`. This ceiling is an intentional pipy-only
setting alongside the Pi-shaped compaction keys. In the same D3a3 change update
`docs/settings.md`, `docs/settings-config.md`, `docs/compaction.md`,
`scripts/parity_checks/settings_config_conformance.py` (including check 10),
matching SDK/RPC/harness docs and release notes. Remove the inert classification
for the now-used reserve, retain it for `keepRecentTokens`, and describe the
changed known-limit trigger and manual `/compact` recovery if provider context
rejection still occurs below the estimate. SDK callers retain explicit close/new
session recovery until public compaction controls are implemented; no hidden
retry or loss of history is introduced here. Preserve the 399-line session facade
ratchet; use existing composition owners rather than adding configuration state
there. Every slice requires focused behavioral tests, full checks, docs and
independent code review. Small-context tests must cover each request component,
unknown/explicit limits, hooks once, blocked summary admission, first/later
iteration refusal, retained effects, queue settlement and successful next input.
D1 cancellation/staleness and durable reopen regressions remain mandatory.

### Within-Run Compaction Contract (D3b)

The canonical run-result prerequisite, pure mechanical cycle selector, guarded
actual-removal proof, durable anchored representation, and known-limit automatic
activation are implemented. The sole [backlog](backlog.md) tracks later expansion.
Automatic compaction can reduce one long accepted tool run by retaining its user
and newest complete cycle while keeping terminal run results independent of the
reduced provider context.

**Canonical run results (implemented in D3b1).** Before enabling such cuts, the synchronous
`agent.loop._RunState` owns one private list of the current run's appended messages.
The existing `_append_message` is its sole writer and adds the same immutable
object to that list and provider history, preserving existing callback/append
ordering. Initialization excludes prior history; prepared-history replacement
does not append to the list. Final results freeze that list, while
`AgentLoopOutcome.final_history` remains the reduced context mirrored by the
coding coordinator. Keep explicit exact-once accepted-anchor validation against
retained history at preparation and final result construction.

This preserves terminal enumeration of canonical appends, not every
message-shaped event. Include the accepted user, assembled assistants, validated
post-hook tool results, policy-error results and interrupted/skipped tool results
that the loop actually appends. Exclude request overlays, prompt rewrites,
preparation-injected context, auxiliary summaries, stream deltas and empty
failure/cancellation artifacts. All success, failure, refusal, cancellation and
malformed-fatal outcomes use the same projection; callback exceptions retain
their existing propagation without fabricated terminal events. Each queued run
starts a fresh list. AgentRunSettled and SDK results keep full logical-run
enumeration; attempt agent_end.messages and extension completion consumers expose
only the appends of that low-level run. Snapshots expose retained context. This adds no observer, event stream, product history, session or queue
owner. Current-run payloads remain in memory until settlement; context reduction
does not promise bounded total run-output memory.
The superseded `AgentActiveInput.result_messages` helper is removed; its
still-relevant anchor and result assertions live with the canonical loop tests.
Request-overlay and prompt-transformation helpers remain unchanged. Pure
mechanical within-run cycle selection, durable selection, and known-limit live
activation are implemented. Manual and unknown-limit selection remain unchanged.

**A safe cut is an explicit value.** Extend the immutable mechanical cut to carry
the exact retained and removed message tuples in original order, plus an optional
retained user anchor and suffix boundary. Use object identity, never matching
text. A changed cut proves nonempty removal; its counts agree with the actual
selection. Removing cycles inside a user group drops zero whole groups. Product
actions carry a positive dropped-message count to state acceptance. Under the
existing state guard, before mutation, verify the history length reduction and
that retained messages are an ordered identity-preserving subsequence of current
history, with no replacement or duplication. Canonical selection additionally
proves exchange safety and anchor survival. Do not replace the positive-group
guard with an unchecked positive scalar, invent a user group, or admit no-op cuts.
Compaction count advances once; dropped-group counters may advance by zero.

For the initial intra-group selector, require the exact accepted user once and
as the latest user in effective history. Everything after it must parse as complete
tool cycles: an assistant with one or more calls followed by its complete
contiguous ordered results. Match both correlation ID and tool name, require
unique IDs within each batch, and reject missing, extra or orphan results.
Malformed arguments with corresponding error results are settled exchanges.
Retain the newest complete cycle unchanged; remove only a nonempty prefix of
older complete cycles after the retained user. An incomplete cycle, intervening
user, plain assistant-only segment or ambiguous ordering permits no intra-group
cut. Do not repair stored history or synthesize missing results. Existing
whole-group selection remains available under its current contract.

**Durable selection (implemented in D3b3).** Compaction entries accept optional
`retainedUserEntryId`,
alongside `firstKeptEntryId` as the retained suffix start. Omit the new field for
ordinary whole-group cuts. When present, both fields must be exact nonempty
strings; explicit null is invalid. Resolve them before generation and acceptance
against the captured active effective projection. The anchor must be an actual
user `MessageEntry`, preceding a distinct suffix boundary; projected custom or
branch-summary users are not accepted anchors. Both references must lie on the
compaction's ancestor path and still be retained there. Validate the canonical
cycle cut as well as the references. Unresolved first-iteration user origin keeps
D3a3's refusal; no earlier publication or invented user entry is authorized.

Branches containing the new field reconstruct cuts chronologically against the
effective retained entry sequence. Each anchored cut selects its original user
once plus the retained suffix; later ordinary cuts select from that effective
sequence too. Selecting only the latest raw-path suffix would resurrect removed
cycles when a later whole-group cut retains the pinned user. Both ordinary and
coding reconstruction share the effective selector, retaining their existing
synthetic-versus-separate summary projections and only the latest summary.
Repeated cuts cannot reference previously removed content. Legacy-only paths
retain their existing reconstruction and malformed legacy-field behavior.
After an anchored cut, an invalid subsequent boundary fails reconstruction
rather than restoring removed content or silently discarding retained context.
Runtime settings remain independent of message retention: reconstruct model and
thinking level from the full ancestor path, including setting entries inside
removed spans. Only message/entry retention uses the effective cut sequence.
The durable slice must test setting changes between removed cycles and in older
removed groups across reopen and fork.

New-field validation also applies on load/reconstruction. Its bounded errors
must escape the generic legacy parser path that skips malformed entries: never
silently skip the anchored compaction or downgrade it to a whole-group record.
Forks must remap both anchored references successfully; no source-tree ID fallback
is allowed for these entries. Full historical records remain private in the tree
even when excluded from effective context. Shared export/extension serialization
must carry the optional field. Existing files remain readable; files with this
field require an anchor-aware reader. Do not claim older-reader compatibility or
introduce a general version gate: the current version header is not such a gate.

**One known-limit automatic attempt.** Keep D3a3's coherent attempt policy,
callback-free pressure estimate, extension veto and final admission. First form
the latest-one-group candidate and estimate its retained baseline with the
currently accepted suffix. If it still exceeds the budget, select the safe
anchor plus newest cycle when an older complete cycle prefix can be removed.
The same cut may remove older whole groups and those older current-run cycles;
choose it before the single auxiliary request. Never summarize whole groups and
then start a second summary in that iteration. The retained-baseline estimate is
only a selection heuristic: replacement summary size is not yet known, and even
the smallest safe suffix can remain too large.

Build the auxiliary request from the prior summary and exact removed tuple,
replacing prefix-by-count inference. Supply the retained user separately as
clearly labelled task orientation for anchored cuts; it remains retained and is
not counted as removed or appended as another group. Exclude request overlays.
Exact auxiliary preflight, canonical execution/cancellation and final post-hook
admission remain unchanged. Replace prior continuity once; do not concatenate
summaries, replay tools, reset usage/invocation counters or truncate protected
messages, tools or attachments to force admission.

All existing run, history, binding, tree, pointer and generation witnesses remain
authoritative. Preserve outer mutation ordering and state-first acceptance, with
persistence outside the generation-failure catch and no rollback. A failed append
can leave live coding state and the in-memory tree advanced while disk remains
behind; require reopen equivalence only after successful persistence. Refusal,
cancelled/stale generation and invalid origins accept nothing. Known-budget final
refusal remains recoverable and queued settlement remains unchanged.

Initial activation changes only known-limit automatic cuts. Manual two-group
retention and unknown-limit legacy triggering remain unchanged; no new controls,
retry policy, provider transport, lifecycle owner or one-shot CLI runtime semantics
are selected. Live summary quality remains unverified. Tests must cover exact
anchor/overlay identity, multi-call and error cycles, no-op/ambiguous refusal,
truthful zero-group removal, compound and repeated cuts followed by ordinary
compaction, fork/reopen, malformed new references, persistence failure, unchanged
terminal results and effects/usage, cancellation/staleness, one auxiliary call,
auxiliary overflow and an oversized protected suffix.

### Canonical Agent-History Compaction

`pipy_harness.native.agent.history` owns the mechanical reduction of canonical
provider-visible history. `compact_agent_history` receives a sequence of
`AgentMessage` values and a caller-selected retained-group count; it returns an
immutable `AgentHistoryCompaction` containing exact retained and removed tuples and exact
dropped group/message/user/assistant/tool-call/tool-result counts, retained
group/message counts, before/after byte counts, and optional exact retained-user
and suffix-boundary identities.
`should_compact_agent_history` applies caller-supplied message, byte, and
retained-group limits. Those existing operations cut only at `AgentUserMessage`
boundaries. `compact_agent_history_tool_cycles` is a separate pure selector: it
requires an exact unique latest user followed entirely by at least two complete
assistant tool-call batches and their contiguous, ordered results. It matches
correlation ID and tool name, rejects duplicate IDs and malformed exchange
grammar, and removes only the older settled cycles. It refuses candidates with
duplicate retained message identities or an identity shared by the removed and
retained selections. Malformed arguments paired with an error result remain a
settled exchange. Known-limit automatic policy calls this selector only when its
latest-group candidate remains oversized and begins at the exact accepted user;
manual and unknown-limit selection retain their whole-group behavior.

D3b2 also makes guarded product acceptance prove real removal: actions carry an
exact positive dropped-message count, retained objects must be a duplicate-free
ordered identity subsequence of current guarded history, and the length delta
must match. A valid intra-group cut may drop zero whole user groups while still
incrementing the compaction count once.

This module is mechanical rather than a product policy or persistence layer. It
does not choose threshold defaults, enable compaction, generate a semantic
summary, inject the summary into a provider request, invoke extension hooks,
emit diagnostics, aggregate run-result counters, or append a durable compaction
entry. The coding composition owns those responsibilities through the shared
summary request helper, current canonical provider executor and guarded compaction
acceptance. Its semantic summary replaces the prior suffix; D1a's exact
`firstKeptEntryId` and state-first persistence behavior remain intact. See the
[compaction snapshot inventory](compaction.md#guarded-snapshot-and-acceptance).
The canonical result has no archive serializer; metadata-only workflow fields
remain explicit allowlists outside `native.agent`. The canonical package does
not eagerly re-export the history runtime.

The old `native.session_compaction` module is deleted with the already-retired
no-tool compaction path. Static direct-import, recursive synthetic, and isolated
fresh-process gates keep the replacement free of UI/rendering/theme/terminal,
session/persistence/settings, provider/catalog, extension, capture, automation,
and workflow-archive dependencies, including dependencies laundered through an
allowed canonical-message intermediate.

Slice 2.2b.4b closes the prior index-based extension-cleanup hazard with a
canonical `AgentActiveInput`. Its detached `deliverAs=nextTurn` overlay is
inserted after the exact accepted-message identity on every provider iteration
and omitted from base history and canonical run results. Automatic compaction
therefore runs normally on durable history during that run, and the same
identity anchor still locates the accepted input after retained-history indexes
shift. D3b1 now derives terminal results from the canonical run-owned append list,
independently of retained context. Request-hook prompt transforms replace only that identity,
not an equal-text older or transient message. Manual compaction, summaries,
thresholds, the existing bounded full-content `CustomMessageEntry`, public
JSON/RPC/SDK/extension shapes, and archive privacy remain unchanged.

Phase 2.2b.2 did not add tool capabilities or move provider requests, run
effects, usage publication, queues, or the complete provider/tool loop. The
tool-capability, request-snapshot, and active-input seams now ship in ordered
Slices 2.2b.3–2.2b.4b; effect/usage/queue-facing ports and complete loop
ownership remain 2.2b.4c–2.2b.5.

Phase 2.2b.5a renames that already-shipped one-provider executor module to
`native.agent.provider_turn` and reserves `native.agent.loop` for the full
headless provider/tool-cycle owner. The cut is internal and behavior-preserving:
it adds no alias, public export, format change, queue transfer, or async path.

Phase 2.2b.5b adds canonical typed collaborators without moving the cycle. The
frozen `AgentToolPolicyState` and pure transitions own tool-budget precedence,
request-snapshot authorization, product-policy admission, session-wide
malformed accounting/fatal-after-three, settled invocation accounting, and
interruption precedence. Tool-budget exhaustion remains an ordinary error tool
result and never becomes a terminal run or turn outcome. Only the calls the
model makes count against the budget: nested calls (codemode scripts,
`ctx.execute_tool`) are admitted without it and consume no slot, as Pi has
no limit on the calls a tool makes. A tool batch whose
results all carry Pi's `terminate` hint (`AgentToolResultMessage.terminate`,
from an extension tool's result or a blocking `tool_call` hook) ends the run
after those results, without the automatic follow-up provider turn (Pi
`shouldTerminateToolBatch`). There is no separate
agent token-budget policy. The canonical named 200-call maximum is also the
product session/CLI maximum, preventing the two validation layers from drifting.
Provider status normalization preserves usage-before-
failure publication, the optional diagnostic response status, effective
provider naming, and zero retry.

`AgentProviderRequestPolicyInput` explicitly rebuilds the shallowly frozen
`ProviderRequest` with detached tuple-backed immutable tool-schema mappings and
sequences. Wrong scalar, canonical-value, nested-schema, and subclass
substitutions fail closed, including callback-returned snapshots before provider
execution. A distinct provider-bound request recursively materializes those
schemas back into ordinary JSON dictionaries and lists before every built-in or
extension `ProviderPort` invocation, preserving existing wire shapes without
retaining a mutable reference. The immutable snapshot remains separate and
authoritative for response-tool authorization.

`NativeAgentProviderRequestPolicy` and `NativeAgentToolPolicy` bind exact
synchronous product callbacks at the composition seam. Extension `tool_call`
preflight runs only after budget and authorization; `tool_result` postflight can
replace only canonical `ProductContent`, so identities, error status, and
added-tool metadata cannot be substituted. Callback failures propagate immediately.
Static, recursive, import-order, and fresh-process gates keep both the canonical
policy and product adapters free of terminal/UI, session/persistence,
extension-runtime, concrete provider/tool, automation, capture, and
metadata-archive dependencies. Queue/RPC lifecycle, persistence, rendering,
and compaction remain in `CodingSession`; the single-run cycle moved in
2.2b.5c and the queued-input handoff closed in 2.2b.5d.

Phase 2.2b.5c moves that actual single-run cycle into
`native.agent.loop.AgentLoop`. The loop accepts pre-existing canonical history,
the identity-safe active input, session-carried immutable tool-policy state,
optional product-injected pricing, and an optional already selected queued-input
classification. It synchronously owns per-attempt AgentRunStarted/Completed and
once-only internal AgentRunSettled, provider/tool iterations, assistant and tool-result
assembly, normalized run usage, budget/authorization/preflight/postflight
ordering, cancellation, malformed-fatal settlement, and the existing
`tool_budget + 2` success fallthrough. Its outcome returns the canonical run
result, final durable history projection, final tool counters, provider status,
and the existing malformed-fatal-only product-termination signal.

F6b tool interruption settles the active result and skipped sibling results
before completing the tool turn. It then emits a new assistant turn with empty
aborted content and zero usage, without another request preparation/provider call
or a provider-cancellation status callback. The single cancellation event belongs
to that terminal assistant lifecycle. Newly stopped call arguments use best-effort
finite JSON values; ordinary successful-call validation remains strict. Private
summaries quote stopped partial text rather than replaying its assistant/calls.
See the [F6b contract](specs/2026-10-10-f6b-stopped-turn-semantics.md).

Request preparation and compaction, immutable-to-ordinary provider projection,
fresh terminal/RPC provider wait binding, renderer refresh, diagnostics/footer,
prompt history, durable writes, and counter synchronization remain callback-
composed product responsibilities. Typed state callbacks preserve the historical
budget/unauthorized/blocked/settled/malformed counter-update points and publish
the final state before AgentRunSettled. Since Phase 3.3 the loop no longer
emits a run-effect append: durable product-session persistence is a live
projection inside each mode's fixed agent-event composite
(`ProductSessionEventProjection` forwarding each `AppendProductMessage` through
the `NativeProductSessionActionSink` to `product_session.append_message`), not a
reusable-loop effect. `CodingSession.run()` now invokes
the canonical loop instead of containing a second provider/tool cycle. The
canonical module imports no terminal/UI, extension runtime, automation/archive,
session/persistence, provider construction, concrete provider/tool, or product
adapter, and it is not eagerly exported. Queue storage, priority, reservation,
idle/settled lifecycle, and separate-run steering/follow-up selection remain at
the serialized product boundary.

Phase 2.2b.5d replaces the parallel delivery-content/delivery-kind fields with
one `AgentLoopRunInput.accepted_queued_input`. The loop emits the consumed event
from that original atomic DTO, so product input hooks may still transform the
accepted provider-visible message independently. After synchronous
`AgentRunSettled`, a non-terminating loop calls `AgentQueuedInputPort.take_next`
exactly once and returns the result as `AgentLoopOutcome.next_input`; the product
controller invokes a distinct next run. RPC carries the same full DTO through
both post-run reservation and idle blocking-input wake paths. Queue storage,
steering-first priority, reservation, idle transitions, abort clearing,
`queue_update`, and protocol `agent_settled` remain in the serialized RPC/product
owners. `_QueuedDeliverySource`, `_PromptChannel._last_delivery_kind`, and
`take_delivery_kind` are deleted without aliases or a second handoff path.

### Headless Coding-Session Input Policy

Phase 3.1a moves product queue storage and selection policy into the synchronous
`native.coding.input_queue.CodingInputQueue`. Its closed selection value records
whether the chosen content is a local command or a provider-visible prompt, and
retains the original `AgentQueuedInput` for typed steering/follow-up deliveries.
The stable `agent_loop_port` is the only queued-input surface offered to the
reusable loop.

Priority remains local command, retained fresh input from a blocking wake,
FIFO retained loop handoffs, injected RPC/input-stream then terminal queue,
positional seed, extension steering, extension follow-up, and ordinary
extension-triggered prompt. A higher-priority local resource command may run
before a retained handoff; any handoff returned by that command's run appends
behind the older value. A seed blocks extension continuations from the
active-loop port without overtaking injected queue sources. Local commands defer
post-run polling without discarding a retained value. Queue content is never
reconstructed from line framing, so trailing newlines and the closed delivery
kind survive; queued `/...` and `!...` values bypass local dispatch. A local
command discovered after a registered source wakes the blocking read also
remains first: the already-read ordinary line is retained for normal command
parsing ahead of any newer mismatching queued DTO, with both values delivered
exactly once. Request-only `deliverAs=nextTurn` values are consumed once when
any provider run is accepted, including fresh input and resource-expanded
commands.

Terminal and RPC mechanisms remain injected adapters. The native queue/control
owns reservation, active/idle transitions, abort clearing, and queue snapshots;
RPC projects those transitions as `queue_update` and `agent_settled` protocol
events while retaining framing, correlation, response/event writing, transport
wake/EOF, and direct-bash ownership. Extension activation, lifecycle, rendering,
provider construction, commands, and product-session writes remain in their
existing owners. The coding package imports none of those implementation layers
and is covered by static, recursive, and fresh-process dependency gates.

### Headless Coding-Session State

Phase 3.1b moves the active provider binding, live canonical history, usage and
result counters, compaction suffix/metrics, and unresolved provider-failure
metadata into `native.coding.state.CodingSessionState`. The provider port and
the explicit provider/model labels form one atomic binding: product selection
and construction stay outside, while footer, requests, extension completion,
and final result projections observe the same state. History snapshots are
immutable tuples and append/replace transitions retain the exact canonical
message objects. The `CodingSession(provider=...)` argument is consumed
once to seed the persistent coding state and is not retained as a parallel
field. Later runs reuse the state-owned port directly, including after a setup
exception; the read-only `provider_port` projection observes that same owner.

Model rebinds keep provider-visible history, as Pi `setModel` does, and install
a newly priced usage accumulator. Auth and reload-fallback rebinds clear
provider-visible history and install a newly priced usage accumulator. No rebind
clears the durable native session tree. A same-context extension-provider refresh replaces only the port.
Session/tree rebuilds replace live history and install the destination's separate
compaction summary suffix, or clear it for uncompacted/empty destinations. They
preserve run-lifetime counters and cumulative compaction metrics; startup can
restore a summary with zero new-run compactions. For behavioral compatibility, a provider-context rebind continues to
preserve the current in-memory compaction suffix; deciding whether that suffix
should also reset is a separately characterized behavior change, not part of
this ownership extraction.

Provider selection/catalog policy, pricing lookup, session-tree and compaction
writes, command dispatch, extension hooks, rendering, RPC settlement, and
`AgentLoop` invocation remain in the product composition layer. Static,
recursive, and fresh-process gates keep the state owner free of those
implementations and of terminal, automation/archive, concrete-provider, and
concrete-tool dependencies.

### Headless Product-Session Persistence Coordination

Phase 3.1c adds `native.coding.product_session` as a synchronous coordination
seam over the state owner. `CodingProductSessionContext` is an exact immutable
tuple of canonical full-content messages, optional prior compaction summary, and
optional parallel structural origin entry IDs. The concrete tree's coding
projection supplies real messages separately from its compaction summary; the
legacy tree projection retains its synthetic summary user message. The coordinator
retains only the immutable last-loaded context for projected custom/branch-message
origin lookup, guarded together with history by the state's existing mutex.
`CodingProductSessionCompaction`
contains the retained canonical history, the exact in-memory prompt suffix, the
durable private summary, the dropped-group count, and the pre-compaction
measure, plus the first retained entry ID resolved before acceptance (`None` only
for explicitly non-durable unmapped context, or with `keeps_no_prior_entries` when
an automatic cut keeps only the not-yet-persisted accepted prompt; the durable
entry then stores its own id, like Pi's `firstKeptEntryId ?? id`). These are product-session values by classification; they are never
metadata-safe archive DTOs and are not exposed through generic serializers or
the workflow projection.

The coordinator preserves the existing blocking order:

1. A canonical message is validated and appended to `CodingSessionState`, then
   the exact same object is passed to the durable callback.
2. A compaction action is validated completely, its live retained history,
   suffix, and counters are applied, then the exact action is passed to the
   durable callback. D1a holds the outer tree/effect lock then session mutex
   across snapshot, pure whole-group cut, structural boundary resolution and
   live acceptance. The narrow coordinator acceptance/persistence seam releases
   the session mutex before the callback while retaining outer tree ordering.
   An unresolved durable origin refuses before live mutation, except the
   `keeps_no_prior_entries` cut above. A second cut may
   retain an entry preceding the previous compaction; persistence consumes the
   pre-resolved ID rather than recounting users after that compaction.
3. A session command performs its concrete tree create/open/move/fork/import
   operation first. The load callback then returns one exact immutable active
   context, live history and destination summary rebuild only after validation,
   the immutable provenance changes under that same state guard, and composition
   clears extension-scoped pending input immediately afterward.

Callbacks are synchronous and backpressured. Their exceptions propagate before
the next event or lifecycle step. Append or compaction callback failure retains
the already-applied live transition, matching the characterized pre-extraction
partial-state behavior; there is no rollback, retry, or async conversion in
this slice. A callback or structural port returning an awaitable or any other
non-`None` value fails closed. Invalid load contexts are rejected before live
history changes.

The coordinator owns no `NativeSessionTree`, filesystem, compaction-summary
formatting, command policy, extension implementation, RPC lifecycle, rendering,
provider construction, concrete provider/tool, SDK, capture, or archive code.
The composition root supplies named callbacks closing over its active concrete
tree. Since Phase 3.3 relocated write ownership, the
`ProductSessionEventProjection` is the live durable writer inside each mode's
fixed composite, forwarding each projected append through the typed
`NativeProductSessionActionSink` to the tree callback without duplicate or
earlier writes. Static exact-allowlist, recursive, fresh-process, and
no-eager-export tests enforce the boundary.

### Headless Coding-Command Outcomes

Phase 3.1d moves the imperative product command families behind closed typed
outcomes in sequential monolith-touching cuts. It does not create the Phase 3.2
registry: command names, aliases, descriptions, availability, menu/help data,
and completion metadata remain in their existing owners until that atomic
replacement.

Slice 3.1d.1 introduces `native.coding.commands` with exact frozen/slotted
command outcomes and closed kind, composition-action, and footer-policy enums.
The headless kernel classifies only already-stripped, locally eligible product
input. It owns blank input, `/exit`, `/quit`, `/hotkeys`, `/changelog`, `/copy`,
and `/session`; all other input returns the exact unhandled outcome to the one
remaining imperative precedence skeleton. No migrated command retains a second
branch in `CodingSession.run()`.

The composition interpreter preserves the characterized presentation order.
An ordinary non-empty local command is rendered as the submitted user bubble
before classification. Exit terminates the loop without a command footer.
Continuing actions reuse the existing dynamic keybinding/changelog rendering,
clipboard adapter, or sanitized native-session formatter and then apply one
standard footer. Blank input applies only that footer. Private hotkey sentinels
and `!` shell commands remain in their earlier paths and do not gain a user
bubble.

Non-empty `AgentQueuedInput` or other content carrying the closed provider-
delivery classification bypasses the kernel: queued/RPC `/copy`, `/exit`, or
`!` text still reaches the provider verbatim. Empty or whitespace-only
classified content continues through the blank outcome and is consumed locally,
matching the unconditional pre-extraction blank branch. There is no agent event,
product-session write, prompt-history entry, or workflow event for a handled
state-free command.

Slice 3.1d.2a adds exact compact and session-name actions. `COMPACT` carries no
argument. `SESSION_NAME` carries one exact `ProductContent`: empty requests the
current name and non-empty requests a durable name append. The classifier
accepts the same already-stripped shapes as the old composition branches;
outer trimming still belongs to composition, and spaces inside a name remain
unchanged.

Manual compaction preserves the synchronous order: submitted user bubble,
classification, serial `session_before_compact` gate, pure reduction, live
`CodingSessionState` transition, durable private-tree callback, diagnostic,
then standard footer. A denial or unchanged reduction still returns its exact
diagnostic and footer without mutation. A durable callback failure propagates
after the live transition and before the success diagnostic/footer. Automatic
compaction continues to call the same composition adapter and is not routed
through command classification.

An empty session-name argument reads and sanitizes the current label for the
existing diagnostic. A non-empty argument appends `session_info` before the
legacy repr diagnostic. Write failure propagates before that diagnostic/footer;
there is no rollback or provider turn. Non-empty classified queued `/compact`
and `/name ...` content bypasses these local actions. Session names, compaction
summaries, and dropped transcript content stay in the private product session;
the workflow archive retains only its existing allowlisted aggregate counters.

Slice 3.1d.2b adds exact model, scoped-model, login, and logout actions. Every
action carries an exact `ProductContent` argument, including an empty value for
bare selector/status/default-provider behavior. Their closed `USAGE_AWARE`
footer policy preserves the existing usage snapshot refresh; earlier actions
retain `STANDARD`. The classifier accepts only an already-stripped bare name or
literal-space argument form, and the product layer retains outer stripping plus
the model selector/cycle hotkey translations.

The interpreter calls the existing provider-selection, selector, scoped
settings, auth, provider-reconstruction, pricing, live-state rebind, diagnostic,
and footer adapters in their characterized order. It does not move credentials,
OAuth prompts, settings writes, provider construction, or UI effects into the
headless kernel. Auth attempts that ordinarily fail still rebuild the current
provider/usage binding before their diagnostic; cancellation/process
termination still propagates first. Non-empty queued/RPC command-shaped content
continues to bypass local interpretation.

The extraction deletes the four superseded late branches but intentionally
adds neither a native-tree `model_change` write nor an extension `model_select`
dispatch, matching the characterized current path. It also adds no catalog
refresh or auth-message correction. Those are separate behavior changes, not
typed command ownership. (DF1-F3 later added the `model_change` write; see
`docs/session-tree.md`.)

Slice 3.1d.3a adds the exact payload-free `NEW_SESSION` action for `/new` with
the standard footer. The direct classifier accepts only already-stripped
lowercase `/new`; composition retains outer trimming, the submitted user
bubble, and queued/RPC bypass. The interpreter keeps the concrete effects in
their existing owners and order: `session_before_switch` for `switch`/`new`,
current-store and persistence-policy derivation, private tree creation and
selection, typed active-history rebuild, extension-only input clearing,
sanitized diagnostic, then standard footer.

Veto and ordinary hook-error fail-closed behavior, controlled-fatal
propagation, create/rebuild partial-state timing, persistent/ephemeral policy,
run-lifetime counters and usage, and the cleared compaction suffix remain
unchanged. Local `/new` runs no provider/tool turn; the next real prompt sees
only the fresh tree context. The extraction deletes the late branch but adds no
post-switch lifecycle or completed tree hook, registry metadata, persistence-
write relocation, serializer, SDK/RPC format, or workflow-archive content.

Slice 3.1d.3b adds `SESSION_TREE` with one exact full-content argument,
including empty, and the standard footer. The direct kernel recognizes bare
`/tree` or an already-edge-stripped literal-space argument form; composition
retains outer trimming and queued/RPC bypass. Bare live-TUI and `select`,
`label`, or `filter` forms retain the serial fail-closed
`session_before_tree` gate with the exact live target, while captured bare
rendering and unknown local forms remain ungated.

The unchanged product handler owns inline selection, captured rendering,
same-file leaf and label mutations, run-local filter results, next-iteration
prefill, optional no-tool provider summaries, private persistence, typed history
rebuild, extension-input clearing, sanitization, and diagnostics. Composition
applies filter then prefill before the standard footer. Veto, controlled-fatal,
current-leaf rebuild, and rebuild-failure partial-state timing remain exact.
The typed kernel adds no tree/UI/provider/persistence dependency or serializer.
Completed tree hooks, filter persistence, summary cancellation/accounting
settings, and empty custom-message behavior remain separate deferred changes.

Slice 3.1d.3c adds `SESSION_RESUME` with one exact full-content argument,
including empty, and the standard footer. The direct kernel recognizes bare
`/resume` or an already-edge-stripped literal-space argument form; composition
retains outer trimming, the submitted user bubble, and queued/RPC bypass.

Captured bare and `named` forms continue listing native product sessions, and
`rename`/confirmed `delete` continue mutating only that private store. Live bare
input uses the existing inline picker. Picker cancel/current selection and all
management forms remain ungated. D6c3 changes only resolved direct targets and
different picker targets: they use the D6b transition coordinator and one
terminal-lifetime canonical lease slot. Same-canonical-path selection becomes a
no-op before the switch hook or load. A different target retains
`session_before_switch`, then claims before strict load and fixed-workspace
validation, publishes through the guarded tree setter, hands off the lease,
rebuilds typed history, clears extension input, redraws custom entries, emits a
sanitized diagnostic, and applies one standard footer in that order.

Extension refusal, lease conflict, strict-load failure and workspace mismatch
retain the old tree/lease and are recoverable bounded terminal diagnostics with
one footer. Unexpected pointer-publication error remains fatal. After pointer
publication, rebuild or clear failure remains fatal and state-first: it emits no
redraw, success diagnostic or footer, and controller teardown releases the
adopted lease. The initial persistent tree is claimed after successful
composition and before `session_start`; existing controller retirement releases
the current slot after shutdown, extension close and chrome cleanup on every
exit. D6c3 implements this reviewed D6c2 contract without changing the kernel,
SDK, RPC, picker, or session-management surfaces.

The kernel gains no picker, terminal, provider, persistence, extension,
automation/RPC, SDK, capture, or archive implementation. Run-lifetime
provider/counter/filter state, ordinary scrollback, captured
active-rename staleness, explicit-path deletion policy, post-switch lifecycle
hooks, registry metadata, and write relocation remain deferred.

D6c4 selects terminal `/new` as the next transition-owner adoption. D6c5 keeps
the existing command and presentation surface but replaces its direct tree
creation/publication with one typed terminal-new operation. For a persistent
source the coordinator verifies the terminal slot holds the source, runs the
existing detailed switch gate once, creates beside the source, claims the
candidate, guarded-publishes the tree, publishes the slot and retires the old
claim, rebuilds history once, and clears extension input once. The command then
emits its sanitized success diagnostic and standard footer without a custom
entry redraw.

An extension veto precedes creation. Candidate lease conflict after creation is
recoverable and preserves the old usable state, though its fresh durable
artifact may remain. Create or unexpected pointer-publication failure stays
fatal. Rebuild or clear failure after publication is fatal and state-first;
terminal teardown releases the adopted claim once and no success/footer is
emitted. An ephemeral terminal source instead requires an empty slot, creates a
fresh nonpersistent tree, guarded-publishes and rebuilds/clears it with no lease
claim, and leaves the slot empty. This preserves terminal and Pi behavior while
the public/RPC operation continues to refuse ephemeral sources. D6c5 adds no
fork/clone, import, SDK/RPC, lifecycle, provider/workspace, archive or
cross-process-locking behavior.

Slice 3.1d.3d adds full-content `SESSION_FORK` and payload-free
`SESSION_CLONE`, both with the standard footer. The direct kernel accepts bare
or already-edge-stripped literal-space `/fork` and exact `/clone`; composition
retains outer trimming, the submitted user bubble, and queued/RPC bypass.

Composition rejects ephemeral trees before resolution or hooks. Explicit fork
references retain current-filter any-entry resolution; bare fork and clone use
the active leaf, including `None`. Both dispatch `session_before_fork` with
operation `fork`, then call the unchanged native `fork_from` path in the same
private store, assign the complete child with `parentSession` lineage, rebuild
typed history, clear extension input, emit the sanitized command-specific
diagnostic, and apply one standard footer. Veto/error/fatal and copy/write/
rebuild/clear failure timing remains exact. Neither command makes a provider or
tool call.

The typed kernel gains no tree, persistence, extension, UI, provider,
automation/RPC, SDK, capture, or archive implementation. Any-entry selection,
empty clone, copied names/labels/compaction records, absent custom/ordinary TUI
redraw, absent post-fork lifecycle hooks, write relocation, registry metadata,
aliases, and async behavior remain deliberately unchanged.

D6c7 adopts terminal `/fork` and `/clone` through the shared owner, superseding
the direct composition path above. The command adapter keeps explicit
reference resolution, command-specific diagnostics and footer presentation. A
typed terminal operation validates the persistent source and matching lifetime
slot, rejects a missing current leaf for bare fork or clone, runs the detailed
fork gate once, snapshots the guarded active in-memory tree through
`fork_from_snapshot`, claims the child, guarded-publishes it, hands off the slot,
rebuilds history once and clears extension input once. Empty clone no longer
creates a child, matching the public product contract and Pi.

Ephemeral source, unknown entry, missing leaf, gate veto and child lease conflict
are recoverable refusals that preserve the old usable state. The adapter keeps
the existing persistent-session and unmatched-reference diagnostics, emits the
operation-specific `pipy: nothing to fork yet.` or `pipy: nothing to clone
yet.` for a missing leaf, relies on the hook's detailed veto diagnostic, and
emits `pipy: new native session is already active.` for child lease conflict.
Every refusal receives one footer. Conflict occurs after creation and may leave
an artifact. Creation and unexpected pointer-
publication failures remain fatal; the latter aborts the prepared child claim.
Rebuild or clear failure after publication remains state-first and fatal, with
the adopted child released by terminal teardown. Success emits the existing
sanitized fork/clone diagnostic and one footer without custom redraw or a
provider/tool call. Import, SDK/RPC, lifecycle, workspace/provider selection,
capture and cross-process locking remain outside D6c7.

Slice 3.1d.3e keeps full-content `SESSION_IMPORT` and its standard footer while
D6c9 adopts replacement ownership. The adapter retains exact path parsing,
standalone case-sensitive `--yes`, both raw confirmation prompts, the expanded
but noncanonical source spelling used for display and the detailed switch hook,
permissive import validation, missing-cwd recovery, collision naming, sanitized
diagnostics. Native-store copy/open failures now remove the reserved import
file; failures after import adoption retain their existing live-state behavior. A veto occurs before source
validation or copying. No queue, lease or coding-effects lock spans confirmation,
the hook or file I/O.

The coordinator requires the persistent active path to match the terminal slot,
or an ephemeral source with an empty slot. After the gate a presentation-owned
callback stages a persistent copy in the active source directory or default
native store, rewrites only that copy when missing-cwd recovery is accepted,
permissively opens it and selects its last entry. The coordinator then claims
the candidate, guarded-publishes it, publishes the slot and releases the source
claim, rebuilds history once and clears extension input once. Success emits the
existing import diagnostic and footer without redraw, lifecycle restart or
provider/tool work.

A persistent source-slot mismatch or ephemeral source with a nonempty slot is
fatal before the hook, staging, candidate claim or any tree/history/input
mutation and emits no command diagnostic/footer. Focused tests instrument both
the hook and staging callback to prove the coding-effects and slot locks do not
span them; guarded pointer publication remains the only coding-effects critical
section that mutates the tree in this transition. Short guarded reads remain
allowed.

Usage, cancellation, veto and `NativeExportError` stay controlled. Candidate
lease conflict is a recoverable `pipy: imported native session is already
active.` after staging and may leave the copy. Unexpected staging or publication
errors remain fatal; publication failure aborts the candidate claim. Rebuild or
clear failure after publication remains state-first and fatal, and teardown
releases the adopted candidate. No fatal path synthesizes a success diagnostic
or command footer. Public/RPC, SDK compatibility, strict reopen, workspace or
provider selection, export/share, capture and cross-process locking remain
outside D6c9.

D6c10 fixes the final frontend compatibility boundary. D6c11 removes the
pipy-only `pipy_harness.sdk.run_native` and `make_native_run_request` helpers,
their constants and compatibility-only SDK re-exports outright. The retained
Python SDK is the persistent product-session factory/type/event/snapshot surface
with `ProviderPort` injection. There is no alias, warning, shim or semantic
conversion of the old one-shot names.

The production one-shot command remains independent: `pipy run --agent
pipy-native` directly composes `PipyNativeAdapter`, `HarnessRunner` and
`NativeHarnessCompatibilityRuntime`. D6c11 changes none of their request,
provider selection, metadata archive, `RunResult`, stream/stdout privacy,
failure or exit contracts. Exact SDK export/absence tests and unchanged direct
CLI/runtime/archive tests distinguish removal of the Python facade from removal
of the runtime.

Slice 3.1d.4a adds the exact payload-free `TRUST_PROJECT` action for `/trust` with the
standard footer. The direct kernel recognizes only the already-edge-stripped
exact command; composition retains outer trimming, the submitted user bubble,
and non-empty queued/RPC bypass.

Captured execution emits the sanitized interactive-product-TUI requirement and
does not construct/read the trust store or consume captured stdin. Live
execution reads the closest exact or inherited saved entry, passes it and the
immutable current-run `project_trusted` value to the existing selector, applies
the selected option's atomic updates, emits the fixed restart-required notice,
and refreshes one standard footer. Cancel skips the write and still refreshes
the footer. Handled store-read failures stop before selector/write; handled
store-write failures stop before the success notice. Both render through the
sanitizing notice path before the footer, while selector and uncontrolled
failures retain their pre-footer propagation cutoff.

The superseded late branch is deleted. The action does not change current-run
trust, hot-load/unload protected sources, call the provider/tools, serialize a
public format, or add session/archive content. `/settings`, export/import/share,
`/reload`, resource/custom-command and extension precedence, Phase 3.2 registry
metadata, and Phase 3.3 persistence ownership are explicit non-goals.

Slice 3.1d.4b adds the exact payload-free `SETTINGS` action for `/settings`
with the standard footer. The direct kernel accepts only the already-stripped
exact command; composition retains outer trimming, the submitted user bubble,
and non-empty queued/RPC bypass.

Live composition calls the existing `_drive_settings_dialog`; captured
composition prints the existing safe `_settings_overlay_lines` view. The live
surface preserves cancel and in-place prompt-history, folding, and thinking-
level actions. `cycle_thinking` rebuilds the rows in the current dialog and may
append one private `thinking_level_change` entry; it does not enter the outer
close/subflow/reopen loop. Model, login/logout auth, scoped-model, theme, and
default-project-trust actions retain their nested close/subflow/reopen behavior,
including dialog reopen after selector cancellation. Interactive OAuth keeps
its existing cooked-mode external-I/O suspension. Composition applies the
standard footer only after the surface finally closes. Already-applied local or
nested mutations are not rolled back if a later effect fails, and uncontrolled
or controlled-fatal failures retain their existing cutoff before the footer.
The local command starts no provider or tool turn.

The superseded late branch is deleted. `/settings` itself appends no native-
product entry, while the in-place thinking-level action remains allowed to append
its private `thinking_level_change` entry. Prompt-history bodies stay solely in
`PromptHistoryStore`, OAuth material stays in the live terminal/auth store, and
non-secret configuration stays in settings; no full content crosses into the
metadata-only archive. This slice only records the existing mismatch between
the documented `promptHistory.enabled` source-of-truth claim and the actual
dialog's direct `PromptHistoryStore` toggle plus startup's one-way settings
enable. It does not correct it or move UI ownership. Export/import/share,
`/reload`, resource/custom-command and extension precedence, the model-change/
tree and extension-hook gap, Phase 3.2, Phase 3.3, and Phase 4 remain deferred.

Slice 3.1d.4c adds exact full-content `SESSION_EXPORT` outcomes for bare and
literal-space `/export` forms with the standard footer. The direct kernel
carries the exact `ProductContent` argument, including empty, and remains an
already-stripped classifier. Composition retains outer trimming, the submitted
user bubble, and non-empty queued/RPC bypass at the existing serialized
boundary.

The composition interpreter retains Pi-shaped quoted/unquoted path parsing,
home and cwd resolution, default HTML naming, and case-insensitive `.jsonl`
routing. Bare `/export` remains a full-tree HTML export; explicit `.jsonl`
paths remain re-chained active-branch exports; every other path remains HTML.
The existing native export adapters own the filesystem side effect and
credential redaction. Composition maps only `NativeExportError` through the
sanitized diagnostic path, then applies the standard footer; successful writes
also precede one standard footer. Uncontrolled failures keep their pre-
diagnostic, pre-footer propagation cutoff. The superseded late branch is
deleted.

The action and argument are full-content product-control values, but no export
path or transcript body is projected into the metadata-only workflow archive.
This cut does not change HTML/JSONL or CLI formats, export redaction/defaults,
queue reservation, idle settlement, terminal behavior, or persistence
ownership. `/import`, `/share`, `/reload`, resource/custom-command and
extension precedence, Phase 3.2, Phase 3.3, and Phase 4 remain deferred.

Slice 3.1d.4d adds exact full-content `SESSION_IMPORT` outcomes for bare and
literal-space `/import` forms with the standard footer. The direct kernel
carries the exact `ProductContent` argument, including empty, and remains an
already-stripped classifier. Composition retains outer trimming, the submitted
user bubble, and non-empty queued/RPC bypass at the serialized boundary.

Composition continues to own quoted/unquoted path parsing, `--yes` detection,
home and cwd resolution, direct-stream confirmation, the
`session_before_switch` gate, collision-safe native-store import, missing-cwd
recovery, typed active-history rebuild, extension-input clearing, diagnostics,
and footer timing. Its preserved success order is parse/resolve, confirmation
unless `--yes`, switch
gate, import, optional second missing-cwd confirmation and retry, history
rebuild, extension-input clear, success diagnostic, then one standard footer.
Usage, cancellation, veto, and controlled `NativeExportError` paths retain
their existing diagnostic/footer cutoffs. Uncontrolled failures still propagate. Copy/open failure removes the newly
reserved native-store file; later adoption failures retain the completed copy
and existing live-state behavior.

The action/path and imported JSONL remain private full-content product data.
They are not serialized by the command kernel or projected into the metadata-
only workflow archive. If import raises through the harness adapter, its caller-
facing or in-memory result may retain detail, but durable
`harness.run.exception` JSONL and derived Markdown retain only the bounded
exception type and fixed lifecycle metadata—never raw exception text, paths, or
session content. This archive projection does not change direct exception
propagation from `CodingSession`. This ownership move intentionally
preserves the current gaps from the target interaction: confirmations use the direct input/output
streams in both live and captured mode, missing cwd uses a second yes/no prompt,
success emits no post-switch `session_start(reason=resume)` lifecycle event,
custom entries and ordinary inline scrollback are not redrawn, and confirmation
prints the raw resolved path without label sanitization.

The command extraction changes no product behavior or public product format.
The accepted review fix narrows the durable metadata-archive exception
projection and is release-noted. `/share`, `/reload`, resource/custom-command
and extension precedence, parser, native-store/format/confirmation-path
security/rollback semantics, lifecycle or redraw fixes, Phase 3.2, Phase 3.3,
Phase 4, and async conversion remain deferred.

Command/outcome values are full-content product-control data. They expose no
serializer, SDK shape, persistence projection, or workflow-archive adapter.
Exact direct-import allowlists plus recursive, fresh-process, and no-eager-
export gates keep the kernel free of UI/terminal, session persistence,
provider/tool, settings/resources, extensions, automation/RPC, SDK, capture,
and archive implementations.

### Pure UI State Reducer

Phase 4.1 introduces the `native.ui` package as the terminal-free UI boundary.
`native.ui.state` is a pure decision machine: the frozen `UiState`
(`assistant_active`, `assistant_streamed`, `assistant_completion_suppressed`) and
`reduce(state, event) -> (UiState, tuple[RenderDecision, ...])`. `reduce` owns the
assistant message lifecycle and performs no terminal I/O, using canonical
`native.agent` value types and the pure shared stopped-message marker helper.
Its decisions are deterministic:
`MessageStarted` for an assistant message starts a fresh message and resets all
three flags; each `AssistantTextDelta` streams its full-content value and records
non-empty accumulation; `AssistantReasoningDelta` is a stateless reasoning
passthrough; `ProviderFailed` and `RunCancelled` set completion suppression
always and emit a fail/cancel decision only while a message is active (cancel
carries the exact `AgentCancellationReason`); and a `MessageCompleted` for an
active assistant message deactivates it and, unless suppressed, renders the
buffered body only when there is non-streamed content, then completes exactly
once with the message's `has_tool_calls`. Canonical stopped completions still render non-streamed partial content despite
suppression. Without calls they draw one `RenderStoppedAssistant` marker; with
partial calls they complete the body, then draw each call and its failed display
result, matching restored history. These decisions do not execute tools or emit
canonical tool events/results; synthetic unstopped
completions stay silent after failure/cancellation. The marker text is shared
with restored history (DF1-F6b). Early fail/cancel callbacks settle working
chrome and content; the completed stopped message owns the error row or failed call rows. Retry
attempt notices retain their existing separate lifecycle. A second or inactive completion is
silent, so completion happens at most once per message. `assistant_streamed`
persists across completion and is reset only by the next `MessageStarted`.

Slice 4.1b folds the three remaining tool-event renders into the same `reduce`,
so it is the single owner of every agent-event-to-render-decision mapping:
`ToolCallStarted` emits a `RenderToolCall` carrying the call, `ToolCallUpdated`
emits a `StreamToolOutput` carrying the text the update added (a streaming
tool's `appended` text, or a replacing partial result as a line of its own),
and `ToolCallCompleted`
emits a `RenderToolResult` forwarding `output_text`/`is_error`/`duration_seconds`
and the result's Pi `details` (TOOLS3).
Tool events carry no display state, so they leave `UiState` untouched.

`native.ui.rendering` holds the `AgentEventRenderer` protocol and the
`RenderingAgentEventAdapter`. The adapter holds one `UiState` and is a pure
driver: `emit` calls `reduce(state, event)` for every event and applies the
returned ordered `RenderDecision` tuple to the renderer through one exhaustive
`_apply` dispatch, with zero residual inline event branching, so the renderer
sees the same calls in the same order as before. Footer/status and coding-state
projection remain deferred behind this boundary. Because a UI projection now lives in `native.ui`,
`native.agent_adapters` no longer defines the renderer protocol or rendering
adapter and is import-gated to forbid depending on `native.ui`; the `native.ui`
import boundary forbids depending on `coding.state`, `coding.session`, or
`coding.session`. No CLI/JSON/RPC/session/extension format, event ordering, or
terminal behavior changes; the terminal driver is Slice 4.2 (below) and
extension-UI relocation is Slice 6.4.

### Terminal Output and Restoration Driver

Slice 4.2 introduces `native.terminal_driver`, the terminal-I/O ownership
boundary for `TerminalUi`. After Slice 13 the shell resolves effectful
snapshot inputs, the pure `native.frame_renderer` decides *what* to draw, and
the `TerminalDriver` collaborator (built once in `__post_init__` from
the input/terminal streams) owns *how* bytes and mode/title transitions reach
the terminal. It holds the input/terminal streams plus the terminal-side
lifecycle state (saved termios attributes, bracketed-paste enabled flag, whether
a title was pushed onto the xterm title stack, the `_pending_input_bytes` UTF-8
over-read buffer, the transient decoded-paste hand-off, and the pending-resize
flag plus saved SIGWINCH disposition) and exposes:

- `write_frame(...) -> bool`: accepts logical committed/live rows as
  `(text, erase_tail)` tuples plus prior-live-region, relative-cursor, and cursor-
  visibility values from the pure paint plan. It serializes those values into
  the established ANSI hide/show-cursor, erase, newline, and relative-movement
  sequences, then sends the complete frame through one flushing `write` call.
  The hardware cursor remains hidden unless `cursor_visible` requests the final
  show sequence. It returns `False` when that single write/flush fails and
  `True` otherwise. Ordinary paint preserves its established attempted-frame
  contract by publishing the pure plan's committed-block count, live height/
  input row, and geometry before invoking `write_frame`, even when it returns
  `False`.
- `write(text) -> bool`: the error-swallowing write/flush sink. It
  writes then flushes, swallows `OSError`/`ValueError` (closed stream, invalid
  fd), and returns `True` only when both succeeded. Every current
  `terminal_stream.write`/`flush` — paint, close teardown,
  `external_io_suspension`, and the external-editor notice — routes through
  it; there is no second write path.
- `write_deferred(text) -> bool`: the write-without-flush variant used only by
  the two `\x1b[2J\x1b[H` screen-clear sites (the forced full redraw and the
  resize repaint). The pre-extraction code wrote those clears *unflushed* so
  they coalesced with the flush of the immediately-following
  `paint()`/`_paint_locked()`; routing them through the flushing `write` would
  have added a separate flush and could reintroduce a resize/full-redraw flash
  the buffered original avoided. `write_deferred` writes the bytes but leaves
  the flush to the following frame, swallowing the same errors and returning
  `True` only when the write succeeded, keeping the "no change to when bytes
  are written" invariant exact.
- `raw_mode()` over `enter_raw_mode`/`restore_terminal_mode`: scoped balanced
  termios raw ownership. The first acquisition saves the current attributes,
  calls `tty.setraw(fd)`, and enables bracketed paste; nested acquisitions share
  that transition. The scope installs its matching release only after entry
  succeeds, so a suspended nested attempt cannot consume an existing outer
  owner and a failed physical acquisition cannot fabricate one.
  `restore_terminal_mode` releases exactly one owner,
  disabling bracketed paste and restoring the saved attributes with `TCSADRAIN`
  only at depth zero. The custom-component lifecycle keeps equivalent explicit
  successful-acquisition tracking because its component disposal and repaint
  must remain ordered before raw release.
- `suspend_terminal_mode`/`resume_terminal_mode`: temporary physical handoff to
  a foreign TTY consumer without releasing logical raw owners, used through
  `TerminalUi.external_io_suspension()`. The first suspension
  immediately disables bracketed paste and restores the saved cooked attributes
  with `TCSADRAIN`, including at ownership depth greater than one; nested scopes
  are independently guarded. A scope is published even when no raw owner exists
  so raw acquisition cannot race the foreign consumer. The final matching
  resume calls `tty.setraw(fd)` with its default `TCSAFLUSH` policy and
  re-enables bracketed paste if any raw owners remain. Raw entry while suspended
  and unmatched resume fail loudly; failed cooked entry publishes no handoff,
  while failed raw resumption remains suspended for forced-close recovery. The
  configured external editor and blocking login/OAuth prompt flows use this
  scoped contract. Local
  shell/model-tool subprocesses keep detached stdin while pipy's interrupt
  watcher owns the TTY, so they are not foreign TTY consumers and do not use it.
- `force_restore_terminal_mode`: shutdown recovery, not release or temporary
  suspension. It is reserved for the actual `TerminalUi.close` boundary,
  clears abandoned raw and suspension depths, and restores the saved cooked
  attributes/bracketed-paste state whether the terminal was physically raw or
  already suspended. Repeated close is idempotent.
- `write_title`/`push_title`/`restore_title`: the xterm terminal-title OSC
  push/write/restore, with control-character sanitization and the
  `_TITLE_MAX_CHARS` cap applied before the OSC 0 write to block
  escape-sequence injection. `push_title` is idempotent (only the first push
  emits OSC 22), preserving the pre-extraction single-push guard.
- `read_key(fd)`/`read_key_if_available(fd, timeout)`: the fd-level read
  primitives and key decoder (Slice 4.2b), which the driver owns because it
  owns the input fd. `read_key` blocks for and decodes the next key into a
  named form (`enter`/`backspace`/`ctrl-c`/`up`/`shift-tab`/`shift-ctrl-p`/…),
  a length-1 printable scalar, `"paste"`, or `None` on EOF; the escape/CSI/
  kitty/bracketed-paste decode logic, the `_pending_input_bytes` UTF-8
  over-read buffer, and the `_BRACKETED_PASTE_START`/`_END` decode markers all
  live here. `read_key_if_available` polls `fd` for `timeout` seconds and
  decodes if input arrives (a buffered continuation byte decodes immediately,
  reported by `has_pending_input()`). A decoded bracketed paste is handed back
  rather than stored on the driver: the read returns `"paste"` and stashes the
  body, retrieved once via `consume_paste()`. The UI's
  `_read_key_polling_resize` keeps its footer-branch and resize-polling loop but
  delegates the read+decode to the driver, funnelling the result through the
  `_read_driver_key` seam that transfers the body once into `EditorState`'s
  paste hand-off.
- `size(*, width=None, height=None)`, `install_resize_handler()`,
  `remove_resize_handler()`, `take_resize_pending()`: the SIGWINCH resize
  lifecycle and live terminal-size resolution (Slice 4.2c), owned here because
  the driver already owns the fd it paints to. `size()` resolves the terminal
  geometry — an explicit `width`/`height` override, else the live size
  (`COLUMNS`/`LINES` env, else the real output `winsize`, else the `shutil`
  fallback; `None` for a non-TTY capture keeps the caller's defaults) — clamped
  to the `_MIN_WIDTH`/`_MIN_HEIGHT` floors with the `_DEFAULT_SIZE` fallback.
  `install_resize_handler`/`remove_resize_handler` (wired from the UI's
  `start`/`close`) register and restore the best-effort SIGWINCH handler
  (`_on_resize_signal` only flips a flag; installing off the main thread is
  caught and ignored — polling still covers it). `take_resize_pending()` returns
  and clears that flag. The UI keeps the layout-coupled `_poll_resize_repaint`
  and `_repaint_after_resize`, but queries `size()` and drains
  `take_resize_pending()` from the driver.

Raw-mode transition typeahead policy (preserved, not changed): `enter_raw_mode`
calls `tty.setraw(fd)` with no explicit `when`, relying on the standard-library
default `termios.TCSAFLUSH`, which discards input queued before the raw-mode
switch. Consumers therefore synchronize on a fresh prompt (prompt readiness)
rather than on bytes typed ahead of the transition. Real-PTY tests make that
contract observable: a paint is not readiness, so input after an outer transition —
including final Ctrl-D after a notice or completed turn — waits for the
bracketed-paste enable sequence that the driver emits only after the outer raw
transition succeeds. Tests chain the byte after the exact end offset of the
specific notice/answer/overlay or count fresh acknowledgements across
active-work and prompt owners; an old marker cannot satisfy a new handoff. The
audited set includes direct and settings-nested model selectors, settings
open/reopen/close, login/logout command continuations, thinking/model/folding
hotkeys, mid-turn local commands, scoped-model open/save, queued steering drain
completion, and every final Ctrl-D path changed in this slice.

The builtin Codemode runner owns one outer raw input scope from before script
launch through its executable cleanup, including nested read/computation
handoffs, result construction and nested-service close. Its existing
session-thread waiter remains the only reader. Inner activity waits nest under
that owner, so an Escape queued while the script continues is not flushed by
another depth-zero acquisition. This scope ends before canonical parent result
hooks/publication; it does not cover arbitrary extension composites or promise
callback preemption. Genuine outer transitions still flush and require fresh
readiness. Explicit foreign-I/O suspension/resumption retains its existing
flush policy and does not promise Escape capture while suspended.

Two-phase observations consume one monotonic timeout budget. Count waits inspect already captured
acknowledgements even with a zero or negative timeout, clamp their deadline, and
sleep only for the remaining budget. The typed project-trust fd handshake
preserves one aggregate plus the exact title/notice and readiness end offsets.
It searches captured/coalesced bytes before reading, accepts split reads, starts
the second phase at the first match end, and uses one absolute monotonic deadline
for both phases. A resize under one existing owner first observes a quiescent
frame and records a fresh pre-resize offset. Because a PTY master can split a
coalesced clear-plus-paint flush, seeing `ESC[2J` is not enough to parse a screen
snapshot. The snapshot contract observes that clear and then a unique visible
footer sentinel emitted after the asserted frame regions, in order under one
shared deadline. For repetitive long input, a separate unique final glyph
acknowledges that the complete byte burst was consumed before the geometry
change. A partial repeated suffix is not quiescence: in the split-PTY harness,
geometry can then change between the input poll and the next ordinary key paint,
which adopts the new geometry and consumes the size delta before the full-clear
poll. The harness does not own a foreground terminal that can supply the
product's normal SIGWINCH trigger, so this ordering is test-owned rather than a
product-runtime change. Poll intervals and process deadlines remain bounded
safety mechanisms and are not used to sequence input. This synchronization adds
no product API or wire byte.
The extraction deliberately keeps the flush unchanged rather than silently
altering terminal semantics in a control-plane move;
`tests/test_native_terminal_driver.py` characterizes it explicitly. The agent
and coding import-boundary gates forbid depending on `native.terminal_driver`.

### Canonical Agent Tool-Capability Port

Phase 2.2b.3 adds the runtime-checkable, synchronous
`native.agent.tools.AgentToolCapabilities` protocol. Its surface is limited to
provider-visible detached definition tuples, one canonical tool-call
execution, and canonical policy-error result construction. The existing
`ToolExecutor` remains the one-call implementation and callers remain
responsible for strictly sequential scheduling.

The product `native.tool_capabilities.NativeToolCapabilities` facade implements
that port structurally. It owns injected built-in/extension registry
composition, Pi-shaped allow/exclude/no-tools/no-builtins filters through the
frozen `ToolFilterOptions`, active-name replacement, extension-registry reload,
workspace `ToolContext`, and executor reconstruction. Concrete production-tool
construction remains at the product composition root; the facade never imports
concrete tools. `CodingSession` continues to own tool budgets,
malformed-call streaks, extension preflight/result hooks and their ordering,
canonical event publication, persistence, provider-request construction, and
terminal/RPC wait adaptation.

This is an ownership extraction, not a scheduling, public-format, or privacy
change. Execution and live callbacks stay synchronous and backpressured; calls
remain sequential. JSON/RPC/SDK/extension/session shapes, callback order,
dynamic-tool annotations, reload semantics, and the metadata-only archive
allowlist remain unchanged. The canonical port and product facade are direct
submodules, not eager package-root exports. Direct, recursive-synthetic, and
isolated fresh-process dependency gates exclude CLI/adapters, capture/archive,
automation, extensions, UI/render/theme/terminal, sessions/persistence,
providers/catalogs/fakes/deferred adapters, the legacy native tool port and
read-only tool, and every concrete model-driven tool.

Two characterized defects are preserved mechanically and are mandatory
correctness work in Slice 2.2b.4. A `before_provider_request` transform's
`available_tools` names are currently resolved against the registry instead of
intersected with the prior active/final request snapshot, so it can re-enable a
hidden registered tool. A provider-returned call outside the exact advertised
snapshot can likewise enter hooks and execution. Slice 2.2b.4 must intersect
request-hook names with the prior snapshot and convert any returned
out-of-snapshot call into the normal budget-consuming policy error before tool
hooks, execution, or invocation counting. The unrelated June
precedence/unknown-name conflict remains outside this extraction.

### Exact Provider-Request Snapshots and Tool Authorization

Phase 2.2b.4a pairs every product `ProviderRequest` with the exact ordered tool
names advertised on that request. The canonical request layer applies serial
tool transforms as monotonic intersections of the already-detached definition
tuple, preserving its order while dropping duplicates, unknown names, and any
attempt to re-enable a name removed by an earlier hook. The product adapter
owns provider/model/cwd, prompt/history, image attachments, the live header
callback, and extension dispatch. `ctx.set_active_tools(...)` remains a
session-level mutation for later provider iterations; only an explicit
`ProviderRequestTransform.available_tools` return narrows the current request.

The exact snapshot remains bound to the response even if executing an earlier
call activates another registered tool. Budget exhaustion is evaluated first.
Otherwise, a call outside the snapshot emits the normal balanced start/error
completion, consumes one per-turn budget slot, and enters canonical history and
the full-content product session exactly once. It never reaches `tool_call`,
execution/live output, extension custom rendering, `tool_result`, malformed-call
accounting, or global invocation accounting, and it does not reset the
consecutive malformed-call streak. The lower-level capability facade
deliberately remains able to resolve or execute registered names: final-request
authorization is a loop policy, not a second registry filter.

This correctness slice preserves synchronous sequential scheduling, public
JSON/RPC/SDK/extension/session shapes, callback ordering, provider correlation
and pipy request identity, and the metadata-only workflow archive allowlist.
Active-input cleanup/compaction closure remains 2.2b.4b; effect, usage, and
queue-facing ports remain 2.2b.4c; persistence relocation landed in Phase 3.3.

### Read-Only Tool Request Value Objects

The bounded read-only path needs stable native data contracts before it can
read files or run searches. The native model surface includes read-only
workspace inspection value objects. These value objects are consumed by the
direct explicit file excerpt tool described below. `NativeHarnessCompatibilityRuntime` creates
and executes one of these requests only through the supported fixture-gated
explicit-file-excerpt path; no-fixture runs do not create, archive, execute, or
provider-forward read-only requests.

Read-only request kind labels are limited to:

- `explicit-file-excerpt`: an approved, bounded explicit file excerpt request
- `search-excerpt`: a future approved, bounded search-result excerpt request

`NativeReadOnlyToolLimits` represents the same upper bounds as the
provider-visible repo context policy:

- per excerpt: 4 KiB and 80 lines
- per source file per provider turn: 8 KiB and 160 lines
- total provider-visible repo context per provider turn: 24 KiB and 480 lines
- maximum excerpts per provider turn: 12
- maximum distinct source files per provider turn: 6

The value object validates that the represented limits do not exceed those
policy caps. These limits remain metadata and do not authorize execution by
themselves.

`NativeReadOnlyToolRequest` carries only metadata-only contract fields:

- pipy-owned `tool_request_id` and `turn_index`
- safe request kind, tool name, and tool kind labels
- `NativeToolApprovalPolicy` with `required` as the read-only default
- `NativeToolSandboxPolicy` with `read-only-workspace`,
  `workspace_read_allowed=true`, and `filesystem_mutation_allowed=false`,
  `shell_execution_allowed=false`, and `network_access_allowed=false`
- bounded limit metadata
- optional `scope_label` placeholders that are labels, not path authority
- storage booleans that remain false for tool payloads, stdout, stderr, diffs,
  file contents, prompts, model output, provider responses, and raw transcript
  import

The inert read-only request shape must not include raw prompts, model output,
provider responses, provider-native payloads, raw tool payloads, stdout,
stderr, diffs, patches, full file contents, excerpt text, search result text,
shell commands, raw args, model-selected paths, provider-selected paths as
authority, secrets, credentials, API keys, tokens, private keys, or sensitive
personal data. `scope_label` is intentionally not a resolved filesystem path,
not a provider/model-selected path, and not authority to read anything.

### Explicit File Excerpt Tool

The first real bounded native read-only workspace tool is the direct
`NativeExplicitFileExcerptTool`. It can be exercised directly in tests and is
also wired into `NativeHarnessCompatibilityRuntime` only through the bounded fixture-gated
read-only provider-context path. Both entry points require explicit pipy-owned
data:

- `NativeReadOnlyToolRequest` with request kind `explicit-file-excerpt`,
  pipy-owned `tool_request_id="native-tool-0001"`, `turn_index=0`, required
  approval policy, read-only sandbox policy, `workspace_read_allowed=true`, and
  mutation, shell, and network booleans all false
- `NativeReadOnlyGateDecision` with pipy-owned decision authority and one of
  the safe labels `allowed`, `denied`, `skipped`, or `failed`
- `NativeExplicitFileExcerptTarget` with a pipy-owned normalized
  workspace-relative target; provider/model authority is rejected

The tool enforces this fixed order before reading:

1. request kind, identity, approval policy, sandbox mode, and capability
   posture are checked
2. approval gate data must be present and `allowed`
3. the target must be pipy-owned, normalized, relative to the workspace, not
   absolute, not `..` escaping, not shell-expanded, not Windows-drive based,
   not sensitive-looking, and still inside the workspace after symlink
   resolution
4. conservative ignored/generated-file checks run before reading, including
   obvious generated directories and suffixes plus simple root `.gitignore`
   patterns; fuller ignore semantics remain deferred
5. the source must exist, be regular, readable by mode bits, UTF-8 text, not
   binary/control-content, not secret-looking, and within the configured byte
   and line limits

Limits are enforced before an excerpt can become provider-visible in memory.
The direct implementation never raises the documented caps from
`NativeReadOnlyToolLimits`; if a configured limit is zero or the file exceeds
the effective per-excerpt, per-source-file, or total-context byte or line
limit, the result is skipped with a safe reason label. Oversized files fail
closed rather than being partially streamed.

Successful reads return `NativeExplicitFileExcerptResult` with a
`NativeInMemoryFileExcerpt` containing the sanitized excerpt text. That text may
be sent only as in-memory provider-visible context during the one bounded
read-only follow-up provider turn. It is not archived, not emitted as a native
lifecycle event, and not printed to stdout.

Archive/event-facing metadata for this direct tool is available only through
the result's metadata helper. That helper includes safe labels, status, reason,
`duration_seconds`, approval decision metadata, sandbox labels and capability
booleans including `workspace_read_allowed`, byte and line counts, excerpt and
distinct-source counts, a short source label, a path hash, `tool_request_id`,
`turn_index`, and false storage booleans. It excludes raw excerpt text, file
contents, search result text, stdout, stderr, diffs, patches, shell commands,
raw args, prompts, model output, provider responses, provider-native payloads,
secrets, credentials, tokens, private keys, and sensitive personal data.

The default no-fixture native runtime remains unchanged by this direct tool
boundary: no live approval prompts, no default repo reads, no default search
execution, no archive writes for live context, and no general model/tool loop.
The read-only runtime path is available only when the first provider result
carries a supported safe read-only intent and the supported pipy-owned explicit
file excerpt fixture.

### Provider-Visible Repo Context Policy

Provider-visible repo context is provider input, not archive content. The
boundary is narrow: after one safe supported read-only intent and one supported
pipy-owned explicit-file-excerpt fixture, `NativeHarnessCompatibilityRuntime` may read one
bounded UTF-8 text file, emit metadata-only tool and observation events,
forward the successful excerpt only in memory to exactly one follow-up provider
turn, and hard-stop. No-fixture fake/OpenAI/OpenRouter runs perform no repo
reads and complete without tool events.

Allowed source types are limited to explicitly bounded, sanitized context
produced after approval and sandbox checks exist:

- bounded explicit file excerpts from approved read-only file requests
- bounded search-result excerpts from approved read-only search requests
- explicit per-turn workspace summaries authored by pipy or the user, not broad
  repo maps or persistent workspace summaries
- short user-provided goal metadata that is already safe enough to send to the
  provider for the current run
- sanitized tool-observation summaries derived from
  `native.tool.observation.recorded` metadata and safe in-memory observation
  labels

Forbidden source types and content must never become provider-visible repo
context through this policy:

- broad repo maps, unbounded file contents, persistent workspace summaries, or
  arbitrary directory listings
- raw diffs, patches, stdout, stderr, shell command output, raw tool payloads,
  raw tool arguments, provider-native tool-call or tool-result payloads, raw
  provider responses, model output, or prompt fragments
- model-selected paths or provider-supplied paths as trusted read targets
- generated files, ignored files, binary or unreadable files, unsupported
  encodings, and large files unless a later bounded-read shape explicitly
  permits a sanitized summary
- secrets, credentials, API keys, tokens, private keys, and sensitive personal
  data

Limits no larger than these values must be encoded before any real read occurs
or any context is sent to a provider:

- per excerpt: 4 KiB and 80 lines
- per source file per provider turn: 8 KiB and 160 lines
- total provider-visible repo context per provider turn: 24 KiB and 480 lines
- maximum excerpts per provider turn: 12
- maximum distinct source files per provider turn: 6

These are upper bounds, not targets. Raising any limit requires an explicit
docs and test update before runtime wiring changes.

Provider-visible paths are labels, not authority. A read request must be
authorized from pipy-owned scope and approval data before any path is resolved.
When a path is included for provider context, prefer a normalized relative
workspace path only after it has been validated to stay inside the workspace and
outside ignored or generated areas. If a relative path is sensitive or unsafe to
show, use a source label plus a stable path hash or omit the path. Raw
model-selected paths, provider-supplied paths, absolute paths, shell-expanded
paths, and paths derived from raw tool arguments must not be trusted or
archived as context identity.

Redaction happens before provider visibility. Unsafe data must be dropped or
skipped in memory before provider-visible context is produced; it must not be
archived first and redacted later. Secret-looking keys or values, credentials,
tokens, private keys, sensitive personal data, unsupported encodings, binary
content, unreadable content, generated files, ignored files, oversized files,
and excerpts that cannot be proven within limit must fail closed. The safe
outcome is to skip the source, record summary-safe skip metadata, and continue
only if the remaining context is still useful and policy-compliant. Otherwise
the tool observation or post-tool turn should be skipped or failed with safe
reason labels.

When repo context is produced, the separate `pipy-session` workflow archive
remains metadata-only. Its recorder JSONL, derived Markdown, and catalog
`list`, `search`, `inspect`, `verify`, and `export` commands comprise the
metadata archive surfaces. JSONL, Markdown, and the metadata archive may record
only safe metadata such as source labels, counts, byte and line counts, excerpt
counts, distinct file counts, redaction and skipped booleans, safe skip reason
labels, `duration_seconds`, storage booleans, `tool_request_id`, `turn_index`,
and optional finalized-record references. They must not store raw excerpt text,
file contents, search result text, raw prompts, model output, provider
responses, raw tool payloads, stdout, stderr, diffs, patches, shell commands,
raw args, model-selected paths, secrets, credentials, tokens, private keys, or
sensitive personal data. Storage booleans must make the boundary explicit; raw
repo context storage remains false by default.

This restriction is specific to that metadata-only workflow archive and its
catalog projections. It does not make the private full-content native product
session JSONL or the full-content JSON, RPC, and SDK automation and embedding
boundaries metadata-only. Those surfaces keep their own content and privacy
contracts; only explicitly allowlisted metadata may cross from them into the
workflow archive.

### Patch Proposal Boundary

The native patch proposal boundary produces a metadata-only workflow-archive
projection before supervised write capability. After one successful bounded
read-only tool observation and one successful follow-up provider turn,
`NativeHarnessCompatibilityRuntime` may parse a single pipy-owned structured proposal from
provider result metadata and emit `native.patch.proposal.recorded`. Without an
injected human-reviewed patch apply request, the runtime hard-stops after this
event. It does not apply edits, run shell commands, run verification commands,
request network access, or create another provider turn.

The accepted provider metadata key is pipy-owned and bounded:
`pipy_native_patch_proposal`. Its value must be a mapping with only these
fields:

- `proposal_source`: `pipy_owned_patch_proposal`
- `tool_request_id`: the current pipy-owned `native-tool-0001`
- `turn_index`: `0`
- `status`: `proposed`
- `reason_label`: `structured_proposal_accepted`
- `file_count`: finite integer metadata, currently at most 50
- `operation_count`: finite integer metadata, currently at most 200
- `operation_labels`: at most 8 closed labels from `create`, `modify`,
  `delete`, and `rename`
- storage booleans that must remain false: `patch_text_stored`,
  `diffs_stored`, `file_contents_stored`, `prompt_stored`,
  `model_output_stored`, `provider_responses_stored`,
  `raw_transcript_imported`, and `workspace_mutated`

The proposal parser does not accept provider-native tool calls, raw model text,
raw diffs, patch text, file contents, filesystem paths, shell commands,
provider response ids, function arguments, or arbitrary provider payloads as
archiveable proposal content. Unknown fields, provider-owned ids, bad counts,
storage booleans set to true, unsupported source/status/reason labels, or
unsupported operation labels fail closed. When a proposal key is present but
unsafe or unsupported, the workflow archive may record a skipped proposal
event with `reason_label` set to `unsafe_proposal` or `unsupported_proposal`;
counts are zero, operation labels are empty, and all storage booleans remain
false.

The `native.patch.proposal.recorded` payload allowlist is exactly:

- `tool_request_id`
- `turn_index`
- `status`
- `reason_label`
- `file_count`
- `operation_count`
- `operation_labels`
- `patch_text_stored`
- `diffs_stored`
- `file_contents_stored`
- `prompt_stored`
- `model_output_stored`
- `provider_responses_stored`
- `raw_transcript_imported`
- `workspace_mutated`

The patch-proposal projection into the `pipy-session` workflow archive stays
metadata-only. Its recorder JSONL, derived Markdown, and catalog surfaces must
not include raw patch text, raw diffs, file contents, file paths proposed by
the model, raw prompts, model output, provider responses, provider-native
payloads, tool payloads, stdout, stderr, shell commands, auth material,
secrets, credentials, tokens, private keys, or sensitive personal data. Only
the allowlisted proposal metadata above may cross into finalized workflow-
archive events. The former pipy-only `--native-output json` structured-stdout
surface has been removed; there is no current JSON stdout schema for proposal
detail.

### Patch Apply Boundary

The native patch apply boundary is the first supervised workspace mutation path.
It is not provider tool calling. Non-interactive `NativeHarnessCompatibilityRuntime` consumes
only an injected in-memory `NativePatchApplyRequest` supplied by pipy-owned
control flow after human review, and only after a supported
`native.patch.proposal.recorded` event with `status=proposed`. The interactive
native REPL exposes the same boundary through `/apply-proposal
<workspace-relative-path>` after a successful same-session `/propose-file` for
the exact same normalized path. Ordinary provider turns and provider runs
without an explicit apply command remain proposal-only.

The request requires:

- the current pipy-owned `tool_request_id` and `turn_index`
- `request_source`: `pipy-owned-human-reviewed`
- explicit required approval and a human-reviewed
  `NativePatchApplyGateDecision`
- `mutating-workspace` sandbox policy with workspace read and filesystem
  mutation allowed, and shell/network access forbidden
- at least one and at most 10 operations across at most 5 distinct workspace
  paths
- normalized workspace-relative targets validated to stay inside the workspace
  and outside ignored or generated files
- expected SHA-256 hashes for existing files before modify, delete, or rename,
  after rejecting files above the apply byte cap
- bounded UTF-8 replacement text for create and modify operations
- non-overlapping operation source and target paths

The implementation supports conservative whole-file create, modify, delete, and
rename operations. It validates the full operation plan before any mutation,
requires existing-file hashes to match, rejects secret-looking new content,
rejects missing or generated targets, and does not create parent directories.
Verification command execution is a separate post-apply boundary. General shell
execution, network access, provider-side built-in tools, provider-native
function calls, streaming, retries, fallback, OAuth, provider routing, and
additional provider turns remain out of scope.

The terminal archive event is `native.patch.apply.recorded`. Its payload remains
metadata-only:

- `tool_request_id`
- `turn_index`
- `status`
- `reason_label`
- `duration_seconds`
- `file_count`
- `operation_count`
- `operation_labels`
- approval and sandbox labels/booleans
- `workspace_mutated`
- optional safe `scope_label`
- false storage booleans for patch text, diffs, file contents, prompts, model
  output, provider responses, and raw transcript import

JSONL, Markdown, and default stdout must not include raw
patch text, raw diffs, replacement file contents, target paths, raw prompts,
model output, provider responses, provider-native payloads, tool payloads,
stdout, stderr, shell commands, auth material, secrets, credentials, tokens,
private keys, or sensitive personal data. Unsafe or unsupported apply data fails
closed before mutation; skipped or failed apply attempts record only safe status
and reason labels. In one-shot injected sessions, a skipped or failed patch
apply result makes the native run fail with only safe error labels; in the
interactive REPL, the shell stays open and prints a safe stderr diagnostic.
Hash failures distinguish missing, malformed, and mismatched expected hashes.
If an unexpected write error happens after one or more operations have already
applied, the terminal result records `reason_label=write_partially_applied` and
`workspace_mutated=true` so archives do not claim a clean no-mutation failure.

### Verification Command Boundary

The native verification boundary is the first supervised command-execution path.
It is not arbitrary shell access and it is not provider-selected command
execution. It consumes only an in-memory `NativeVerificationRequest` supplied to
`NativeHarnessCompatibilityRuntime` by pipy-owned control flow after a successful supervised
patch apply. Normal CLI provider runs do not supply this request and remain
unchanged.

The request requires:

- the current pipy-owned `tool_request_id` and `turn_index`
- `request_source`: `pipy-owned-human-reviewed`
- command label `just-check`, which is the only supported command label
- explicit required approval and a human-reviewed
  `NativeVerificationGateDecision`
- `read-only-workspace` sandbox policy with workspace read allowed, filesystem
  mutation and network access forbidden, and shell execution allowed only for
  the internal `just check` argv mapping

The implementation maps the safe label `just-check` internally to the argv
`just check`, resolves the `just` executable before execution, runs from the
requested workspace, and redirects stdin/stdout/stderr to non-archive channels
so command output cannot become CLI stdout, JSON output, Markdown, or JSONL
event content. Unsupported labels, shell-looking labels, missing or denied
approval, unsafe policy, missing `just`, non-zero exit, and execution errors
fail closed with safe reason labels before any provider visibility.

The terminal archive event is `native.verification.recorded`. Its payload
remains metadata-only:

- `tool_request_id`
- `turn_index`
- `command_label`
- `status`
- `reason_label`
- optional safe `error_label`
- `exit_code`
- `duration_seconds`
- approval and sandbox labels/booleans
- optional safe `scope_label`
- false storage booleans for stdout, stderr, command output, prompts, model
  output, provider responses, and raw transcript import

JSONL, Markdown, and default stdout must not include raw
command stdout, command stderr, shell command text, raw prompts, model output,
provider responses, provider-native payloads, tool payloads, raw diffs, file
contents, auth material, secrets, credentials, tokens, private keys, or
sensitive personal data. A skipped or failed verification result makes the
native run fail only when a verification request was supplied and the boundary
was invoked. Runs without a verification request preserve the existing
provider behavior and stdout contracts.

### Tool Request Identity And Turn Index

The native runtime implements a tool request identity and turn-index contract.
The explicit identity value object prevents the loop from guessing whether ids
come from providers, archives, or pipy itself.

- the runtime makes one initial provider call
- the fake path allows at most one no-op tool invocation
- `turn_index` for the pipy-owned tool request remains `0`
- an optional synthetic-observation follow-up provider turn is recorded with
  `provider_turn_index=1`
- `request_id` remains an opaque pipy-owned id, deterministic in tests
- no real tool execution, approval prompt, sandbox enforcement, retry,
  streaming, fallback, provider registry, OAuth, or provider-side built-in tool
  is added by this boundary

`turn_index` identifies the provider turn that produced the sanitized internal
tool intent. It is assigned by pipy as a small non-negative integer. In the
bounded tool-request identity there is only one tool-producing provider turn,
so the only valid archived tool `turn_index` value is `0`. Provider call
lifecycle events use separate `provider_turn_index` metadata, where the bounded
synthetic-observation follow-up turn is `1`.

`request_id` identifies one pipy tool request within the native session. It is
generated by pipy after provider parsing, not copied from provider-native
tool-call ids or raw provider payloads. It may be deterministic in tests and
must be stable enough to connect `native.tool.intent.detected`,
`native.tool.started`, and the matching terminal tool event within one record.
It is not a durable cross-run identity and must not encode prompt text, model
output, provider response ids, raw tool arguments, shell commands, filesystem
paths selected by the model, stdout, stderr, diffs, file contents, secrets,
credentials, private keys, tokens, or sensitive personal data.

Allowed archive fields for this boundary are limited to the existing
metadata-only lifecycle surface: `tool_request_id`, `turn_index`, safe tool
name/kind labels, intent source label, approval and sandbox policy labels,
storage booleans, status, duration, sanitized error type/message, and optional
sanitized counters, booleans, enum labels, or short non-secret identifiers.
The internal native value object may name the same identity `request_id`, but
current archive lifecycle payloads expose it as `tool_request_id`. Archives and
structured stdout must still omit raw prompts, model output, provider
responses, provider-native tool-call objects, function arguments, tool
arguments, tool result payloads, stdout, stderr, diffs, patches, file contents,
secrets, credentials, private keys, tokens, and sensitive personal data.

## Run Lifecycle

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#eef2ff', 'secondaryColor': '#ecfdf5', 'tertiaryColor': '#fff7ed', 'primaryTextColor': '#111111', 'secondaryTextColor': '#111111', 'tertiaryTextColor': '#111111', 'textColor': '#111111', 'lineColor': '#334155', 'primaryBorderColor': '#1d4ed8', 'edgeLabelBackground': '#ffffff', 'actorBkg': '#f8fafc', 'actorBorder': '#334155', 'actorTextColor': '#111111', 'actorLineColor': '#334155', 'signalColor': '#334155', 'signalTextColor': '#111111', 'labelBoxBkgColor': '#ffffff', 'labelTextColor': '#111111', 'activationBkgColor': '#eef2ff', 'activationBorderColor': '#1d4ed8'}}}%%
sequenceDiagram
  participant CLI as pipy CLI
  participant Runner as Harness Runner
  participant Adapter as Adapter behind Agent Port
  participant Native as Native Agent
  participant Recorder as pipy-session
  participant Archive as Archive
  participant Terminal as Terminal

  CLI->>Runner: run task
  Runner->>Recorder: init partial session
  Runner->>Recorder: append harness.run.started
  Runner->>Adapter: prepare
  Adapter-->>Runner: prepared run
  Runner->>Adapter: run(prepared, event_sink)
  Adapter->>Native: spawn process
  Adapter-->>Runner: report agent.process.started
  Runner->>Recorder: append agent.process.started
  Native-->>Terminal: stream stdout/stderr
  Native-->>Adapter: exit
  Adapter-->>Runner: report agent.process.exited
  Runner->>Recorder: append agent.process.exited
  Adapter-->>Runner: result
  Runner->>Recorder: append summary events
  Runner->>Recorder: finalize with Markdown summary
  Recorder->>Archive: move JSONL + Markdown
  Runner->>Archive: append session.finalized
  Runner-->>CLI: exit with native status
```

The Runner should serialize recorder writes through a single async queue or
write lock. Child stdout/stderr streams and adapter lifecycle callbacks may
arrive concurrently; recorder event order must come from Runner-assigned
`sequence`, not thread scheduling.

`session.finalized` is the final JSONL event appended after the recorder closes
the unit of work and moves the JSONL and Markdown summary into the finalized
archive. `--no-session` uses the null recorder and skips this archive mutation.

The Runner returns the native exit status only after recorder finalization has
completed or a recording failure has been handled according to the capture
policy.

Status model:

- `pending`: run object created but process not started
- `running`: native process started
- `succeeded`: process exited 0
- `failed`: process exited non-zero or adapter failed
- `aborted`: interrupted by signal or cancellation

## Privacy and Capture Boundaries

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#ecfdf5', 'secondaryColor': '#eef2ff', 'tertiaryColor': '#fff7ed', 'primaryTextColor': '#111111', 'secondaryTextColor': '#111111', 'tertiaryTextColor': '#111111', 'textColor': '#111111', 'lineColor': '#334155', 'primaryBorderColor': '#047857', 'edgeLabelBackground': '#ffffff'}, 'flowchart': {'htmlLabels': true}}}%%
flowchart TB
  subgraph Stored["<span style='color:#111111'>Stored</span>"]
    direction TB
    StoredTitle["<span style='color:#111111'><b>Stored in pipy record<br/>by default</b></span>"]
    A["<span style='color:#111111'>agent name</span>"]
    B["<span style='color:#111111'>adapter name</span>"]
    C["<span style='color:#111111'>workspace basename or path hash</span>"]
    D["<span style='color:#111111'>start/end timestamps</span>"]
    E["<span style='color:#111111'>exit code and status</span>"]
    F["<span style='color:#111111'>safe event summaries</span>"]
    G["<span style='color:#111111'>optional changed file paths</span>"]
    H["<span style='color:#111111'>native session metadata reference</span>"]
    StoredTitle --> A --> B --> C --> D --> E --> F --> G --> H
  end

  subgraph NativeOnly["<span style='color:#111111'>Native store</span>"]
    direction TB
    NativeTitle["<span style='color:#111111'><b>Left in native agent<br/>store</b></span>"]
    I["<span style='color:#111111'>raw transcript</span>"]
    J["<span style='color:#111111'>assistant messages</span>"]
    K["<span style='color:#111111'>tool calls and tool results</span>"]
    L["<span style='color:#111111'>native event stream</span>"]
    NativeTitle --> I --> J --> K --> L
  end

  subgraph NotCaptured["<span style='color:#111111'>Not captured</span>"]
    direction TB
    NotCapturedTitle["<span style='color:#111111'><b>Not captured<br/>by default</b></span>"]
    M["<span style='color:#111111'>prompt text</span>"]
    N["<span style='color:#111111'>stdout and stderr</span>"]
    O["<span style='color:#111111'>full argv</span>"]
    P["<span style='color:#111111'>secrets and credentials</span>"]
    Q["<span style='color:#111111'>file diffs</span>"]
    NotCapturedTitle --> M --> N --> O --> P --> Q
  end

  classDef stored fill:#dcfce7,stroke:#047857,color:#111111,stroke-width:1.5px;
  classDef native fill:#dbeafe,stroke:#1d4ed8,color:#111111,stroke-width:1.5px;
  classDef blocked fill:#ffedd5,stroke:#c2410c,color:#111111,stroke-width:1.5px;
  classDef storedHeading fill:#f0fdf4,stroke:#f0fdf4,color:#111111,stroke-width:0px;
  classDef nativeHeading fill:#eff6ff,stroke:#eff6ff,color:#111111,stroke-width:0px;
  classDef blockedHeading fill:#fff7ed,stroke:#fff7ed,color:#111111,stroke-width:0px;
  class StoredTitle storedHeading;
  class NativeTitle nativeHeading;
  class NotCapturedTitle blockedHeading;
  class A,B,C,D,E,F,G,H stored;
  class I,J,K,L native;
  class M,N,O,P,Q blocked;
  style Stored fill:#f0fdf4,stroke:#047857,color:#111111
  style NativeOnly fill:#eff6ff,stroke:#1d4ed8,color:#111111
  style NotCaptured fill:#fff7ed,stroke:#c2410c,color:#111111
  linkStyle default stroke:#64748b,stroke-width:1px;
```

Default capture policy:

- Store enough lifecycle metadata to find and understand the run later.
- Prefer summaries authored by the harness over raw native content.
- Avoid storing text that came from the user prompt or model output.
- Redact secret-looking metadata keys and values.
- For argv, store only the executable and safe mode flags unless a user
  explicitly requests full command capture in a future opt-in feature.
- For workspace paths, prefer basename plus optional path hash. Full paths are
  sometimes useful locally but can leak private project structure.

## Session Recording Integration

The harness initializes a partial pipy session record at run start:

```text
session.started
capture.limitations
harness.run.started
agent.process.started
agent.process.exited
harness.run.completed | harness.run.adapter_failed | harness.run.exception | harness.run.aborted
session.finalized
```

Across the lifecycle, event payloads draw from these fields; not every event
carries every field. Completion-only fields such as `status`, `exit_code`, and
`duration_seconds` should appear on completion, failure, or abort events rather
than every event:

- `adapter`
- `run_id`
- `harness_protocol_version`
- `event_id`
- `sequence`
- `status`
- `exit_code`
- `duration_seconds`
- `cwd_name`
- `cwd_sha256`
- `command_executable`
- `argv_stored`: `false`
- `stdout_stored`: `false`
- `stderr_stored`: `false`
- `raw_transcript_imported`: `false`

`session.started` is a recorder marker. When created by the harness, it should
carry the run envelope fields (`run_id`, `event_id`, `sequence`, `timestamp`)
and `harness_protocol_version`, with `sequence` set to 0. Subsequent harness
events should carry the same envelope fields. `session.finalized` is a harness
event appended after recorder finalization as the final archive mutation.

The finalized Markdown summary should include:

- run status
- agent and adapter
- workspace display name
- start/end timestamps or duration
- exit code
- native session reference note, if any
- changed file paths, if enabled
- explicit note that raw transcript content was not imported

## CLI Shape

The product CLI:

```sh
uv run pipy run --agent codex --slug harness-smoke --cwd . -- codex exec "..."
uv run pipy run --agent pi --slug issue-123 --cwd . -- pi -p "..."
uv run pipy run --agent custom --slug smoke --cwd . -- echo "hello"
```

The lower-level recorder CLI:

```sh
uv run pipy-session init ...
uv run pipy-session append ...
uv run pipy-session finalize ...
uv run pipy-session list
uv run pipy-session verify
```

`pipy run` flags:

- `--agent <name>`: logical agent name
- `--slug <slug>`: human-facing run label and session filename component
- `--cwd <path>`: working directory for the native command, default current dir
- `--goal <text>`: optional short goal, but avoid storing full prompts by default
- `--record-files`: opt in to recording changed file paths
- `--root <path>`: optional session root override, matching `pipy-session`
- command after `--`: native command to execute

The Runner generates `run_id`; users do not need to provide it. Two invocations
may use the same `--slug`; the recorder may disambiguate filenames, but
`run_id` remains the stable identity.

CLI output convention:

- harness diagnostics, event summaries, and progress go to stderr
- child process output streams through according to adapter policy
- native provider final text prints to stdout only when `pipy-native` succeeds
- `pipy-native` session-finalization messages and errors go to stderr
- the pipy-only metadata-only `--native-output json` flag has been **removed**;
  automation callers use `pipy repl --mode json` (the full Pi-shaped session
  event stream) or `pipy repl --print`/`-p` for final-text output. `pipy run`
  keeps its default human/exit-code behavior and finalizes its metadata record
  without a metadata-only JSON object

The CLI does not have:

- `pipy dev`
- `pipy serve`
- `pipy import-transcript`
- `pipy replay`
- `pipy task spawn`
- `pipy approve`

## Testing Plan

Focused tests run alongside implementation:

- runner unit tests use an in-memory recorder fake
- runner success creates and finalizes a partial session record
- runner failure finalizes a record and returns non-zero exit code
- runner returns the native exit code only after recorder finalization completes
- interrupted or adapter error path records failure without mutating finalized
  records
- concurrent adapter event callbacks are serialized with stable `sequence`
- subprocess stdout/stderr are streamed or allowed through but not stored in the
  JSONL or Markdown record
- command prompt text after `--` is not stored by default
- secret-looking argv, metadata keys, and values are redacted or omitted
- `--record-files` records file paths only, not diffs
- without `--record-files`, changed file paths are not recorded
- CLI parser preserves command after `--`
- session archive remains compatible with existing `verify`, `list`,
  `search`, and `inspect`
- integration tests can use temporary real session roots through `--root`

## Deferred Work

For the current task-slice backlog and next-step ordering, see
[backlog.md](backlog.md). The list below records broader deferred design areas.

- Full native pipy agent runtime beyond the current scope.
- Codex JSONL event adapter.
- Claude hook integration beyond existing conservative `pipy-session auto`.
- Pi-native session inspection beyond metadata references.
- Raw transcript import with explicit opt-in and redaction policy.
- Indexed archive search.
- Repo maps or workspace summaries.
- Permission policy and sandbox profiles. A real process/filesystem
  sandbox is the prerequisite for production registration of any
  `bash`-style shell tool.
- Network/wire-protocol RPC **daemon**. The in-process Python SDK at
  `pipy_harness.sdk` is in place, and the Pi-style **stdin/stdout** JSONL
  automation protocol has shipped — `pipy repl --mode json`/`--mode rpc`/
  `--print` ([automation-rpc.md](automation-rpc.md)), gated by
  `scripts/parity_checks/automation_rpc_conformance.py --json`. Only a
  long-running **network** server / socket transport remains deferred; Pi's
  `--mode rpc` is itself a stdin/stdout protocol, not a network daemon.
- Multi-agent task delegation.
- Long-running dev server.

## DF1-F4b ordinary retry closeout

[The slice contract](specs/2026-10-10-f4b-retry-closeout.md) supersedes D4a's
intermediate-message privacy and once-per-logical-run visibility. Caller-thread
ProviderRetryObserver callbacks hand actual failed results to canonical assembly
before RetryScheduled and admit fresh attempt visibility before provider deltas.
Intermediate failed attempts are accepted/persisted through MessageCompleted and
excluded from ordinary replay; stopped thinking/text/partial intents and real usage
remain intact. The frozen provider request and prepared handle are reused, with
ordinary binding/context_epoch guards after lifecycle observers; own history
appends remain valid. Auxiliary summaries retain their stricter full witnesses.

AgentRunCompleted describes each attempt run with local appended messages;
AgentRunSettled describes one cumulative final logical result and owns SDK/RPC
ordinary settlement. Backoff cancellation has only auto_retry_end externally and
CANCELLED logical settlement with exact original reason internally. Existing
CodingAgentTurnStatusEffects routes pending input without RunCancelled or a new
aborted message. Active retry cancellation retains F6b stopped partial semantics.
Completed error messages own the Error row; retry scheduling owns countdown only.
F4b slice 2 supplies branch-anchored footer estimates with coordinator-then-state
capture. Slice 3 supplies dedicated private-summary statuses. Sources are closed
compaction/branchSummary values; outcomes succeeded/failed/cancelled/stale. Reissue
counts are exact integers in 1..9; delays are bounded 0..120000 milliseconds.
Status records use summarization_retry_scheduled/attempt_start/finished and fixed
generic failure text, with no raw provider data, usage or accepted summary.
A source-bound neutral executor observer suppresses ordinary events and failed
results, and emits actual-start status before the existing full-witness admission
check. Status callbacks run outside coordinator/generation guards. Pending stale
sequences close once as stale; a completed provider sequence is never rewritten
by later acceptance failure. Outer cleanup clears dedicated chrome on every path,
ends already-started automatic compaction lifecycle after observer failure, and
preserves primary exception identity with bounded secondary type notes.
Existing CodingSession automation observers and direct renderers receive these
records; AgentEvent, canonical SDK subscriptions, extension hooks, archives and
persistence do not. Ordinary RPC retry leases remain separate, so abort_retry is
an auxiliary no-op. Generic abort/Escape retains existing cancellation. Full
summary acceptance and append remain state first; append errors never retry.

## Additive canonical DTO codec (DE06a)

The private [canonical DTO codec](durable-canonical-codec.md) encodes canonical
messages, frozen requests and provider/tool outcomes. DE06a supplies the pure
arena; DE06b activates it on actual delivered TaskRuntime phases with saved
semantics, private material references and live auth reconstruction. Cumulative
DE06 retains every original field/privacy/recovery cell;
[DE07 generation](durable-generation.md) supplies the next private execution join. [The backlog](backlog.md#additive-canonical-dto-codec-de06a)
and [evidence ledger](specs/2026-10-19-durable-execution-evidence.md#next-delivery-gate)
own current status and delivery gates.


DE03d2's [closed SQLite oracle](durable-reference.md#closed-sqlite-oracle-and-lifetime-witness-de03d2)
attests Pi Memory/SQLite/reopen separately from native SQLite/reopen, with exact
observed divergence witnesses and a single already-approved unused-mint reopen
boundary. It supplies internal backend evidence; runtime integration and all
campaign parity closures remain separately gated.

## Additive streaming line scanner (DE32a)

[DE32a](durable-line-scan.md) is the pure bounded scanner prerequisite, dependent only on DE00. It owns exact raw offsets and replacement-decoded sizes without retaining file contents. DE32b depends on DE31 + DE32a and retains all filesystem/reader/list/watch/shell/cancellation/spill/cleanup acceptance, including scanner wiring. DE32 remains IN_PROGRESS until both children land; DE33 still waits for full DE32 and every P row remains OPEN. DE32a landed at `52ecc1fc`; completed gates are recorded in the [delivery evidence](specs/2026-10-19-durable-execution-evidence.md#de32a-delivery-and-de04a-repaired-main-integration).

The standalone DE32a reference boundary requires a checkout root with `.git`, resolves the source once before child execution and rejects output inside that root before creating artifacts. Duplicate Node response keys are invalid evidence; neither source-path normalization nor parsing changes product scanner semantics.



## Typed current-document lifetime (DE04a)

`define_doc` and `define_doc_family` create immutable typed tokens. Tx and Session
snapshot/retirement use explicit `conversation_id`, `task_id` and family `key`;
only family acquisition also receives `seed`. Same-address pending/completed
acquisition reuses its first handle/seed before validating a duplicate seed or
stored version. A fresh acquisition validates/copies its seed even for an
existing member. A staged terminal task rejects before this memo cutoff;
committed missing/terminal task checks apply only when no document was loaded.
The absent branch rereads the latest task after held load. Retirement has no
acquisition task-open/version/initializer requirement.

Final task candidates retire all staged members and, for existing tasks, every
current persisted member using pages of256 with ID deduplication; newly created
terminal tasks skip committed scans. Task publication ownership resolves from
the latest candidate/committed task before Storage admission. Adoption remains
synchronous; families use complete address keys and never install a newly
created-and-retired incarnation. The [reference contract](durable-reference.md#typed-current-documents-de04a)
records the actual pinned call-order boundary and Python-only ingress.
DE04b1b3a replaces the former full-base/value-equality interim with actual
normalized default deltas, committed count adoption and immutable linked ops
publication. See [the Session delta contract](durable-session-deltas.md).
[DE04b1b3b](durable-session-checkpoints.md) adds real checkpoint callbacks and
actual queued unload through the same mutation line. Product appends remain private with the existing
copied-at-admission timing caveat, unchanged by this slice.

DE04a landed at `e6c1239d`; exact reviewed-tree/full-check/push evidence is in
the [delivery successor](specs/2026-10-19-durable-execution-evidence.md#de04a-verified-delivery-and-de04b1a-integration-successor).

## Pure decoded durable operations (DE04b1a)

DE04b1a is LANDED at `6e3b838f`. Independent S (`DE04b1b2`) supplies [current deltas and schema2](durable-current-deltas.md), delivered at `8c8f30d7`. T (`DE04b1b1`) supplies [pure draft provenance](durable-draft-tracker.md), delivered at `71cb8c91` with [verified final gates and owner-selected J admission](specs/2026-10-19-durable-execution-evidence.md#de04b1b1-verified-delivery-and-owner-selected-j-admission). The owner selected the persisted/replayed value for callbacks, cache and publications. J (`DE04b1b3`) is complete: DE04b1b3a delivered [default deltas, count adoption and linked ops publication](durable-session-deltas.md) at `33d39457` with [verified gates and successor admission](specs/2026-10-19-durable-execution-evidence.md#de04b1b3a-verified-delivery-and-de04b1b3b-admission); DE04b1b3b completes [checkpoint callbacks, actual unload and cumulative acceptance](specs/2026-10-19-durable-execution-evidence.md#de04b1b3b-cumulative-acceptance). DE04b1b/b/DE04 and DE05 are complete; DE07 is next; DE27 retains history/as-of/fork/migrations; all43 P rows remain OPEN.

See [the pure decoded-operation contract](durable-delta-ops.md) for DE04b1a grammar, ownership and pinned comparison bounds.


## Typed task creation (DE05a)

[Typed task definitions and actual Session creation](durable-task-creation.md)
compose with the [private DE05b runtime](durable-task-runtime.md). Cumulative
DE05 is complete: scoped commits/memos, sequential acknowledged reservations,
explicit resume, recovery and lifecycle-owned invocation joins. All original
process-cut/atomicity/failure cells remain mapped in the acceptance ledger.
DE07 is next; full definition/ownership/cancellation/reload semantics retain
DE14/15/16/23 ownership. All43 P rows remain OPEN.


## Private durable tools (DE08)

[Tool execution](durable-tools.md) uses the existing Session/scheduler/lifecycle
owner for actual model-owned leaves, acknowledged intent and committed receipt
recovery. Unknown safety defaults unsafe; annotations are unverified hints.
Captured slots control both dispatch and next-request result order. An unsafe
interrupted call blocks later work in its round; unrelated conversations remain
independent. Actual tool/finalizer exit precedes backend and path-lock release.
[DE09 completed projection](durable-completed-projection.md) supplies bounded private observers; DE10 inspection/recovery resolution is next. Full graph, unsafe continuation,
extensions/modes and history/retention retain DE13/15/24/25/27/28/30 ownership;
all43 P rows remain OPEN. The Pi successor-task/native same-parent distinction
is an explicit full-graph compatibility obligation, not whole-graph parity.

## Private committed completed observation (DE09)

[Completed snapshots](durable-completed-projection.md) attach baseline and
notifications on the existing Session line. Canonical owned payloads preserve
message/result fidelity, actual commit sequences, saved tool-slot prefix and
closed-round order, retained terminal outcomes and committed usage. Observation
does not execute, reconstruct credentials, initialize documents or accumulate
usage. A waiting terminate hold is neither a closed round nor terminal parent;
DE10 retains the inspection explanation.

One capture/one caller-owned callback/one pending replacement bounds delivery.
Drain proves a new capture plus successful delivery, not runtime idle or durable
acknowledgement. Reconnect is a fresh snapshot with same-store entity dedupe;
there is no persistent replay cursor or exactly-once callback claim. Real read
tickets retain Session/SQLite lifetime after canceled API waiters and complete
consumer-loop teardown. Stopping a watch does not join arbitrary callbacks.
Actual Pi watch comparison covers only declared completed facts (release 1.5
removed `watchEvents`);
full views/events, partials and context remain DE20/26/27/28. The [DE11 async factory](durable-product-session.md) supplies Python activation; [CLI activation](durable-headless.md) is opt-in through DE12; all 43 whole parity rows remain OPEN.


## Opt-in durable Python product session (DE11)

The [opt-in durable headless CLI](durable-headless.md) composes this same SDK
authority through early raw dispatch and one physically drained caller loop.
Passive inspection/terminal reuse remain free of catalog/auth/resource setup;
signals/output failure retain workers and path ownership until actual close.

The [new async SDK facade](durable-product-session.md) composes one existing
SQLite PathOwner, Session line and TaskScheduler host. Its private modules own
closed captured profile values, exact header/retry binding, per-acquisition
unclaimed-resource cleanup and a bounded signal-only commit wake. The public
facade serializes control work on its caller loop; it adds no coordinator,
JSONL writer, accepted-input queue or alternate host/storage authority.

Create commits an empty product identity/conversation. Submit commits one user
entry, initialized generation and both initial pointers together; explicit
resume alone enables dispatch. The existing scheduler guard now owns a
minimum disable-and-quiesce barrier through reservation, actual invocation,
finalizer and retirement. All-store preflight and rooted nonce selectors keep
unselected work from executing. Reads/open remain passive; cancellation drops
waiters while accepted physical work retains the lease. Full private request
binding remains first prepare. CLI/live acceptance and the corresponding P16
boundary remain DE12; all43 whole parity rows remain OPEN.

## Normal tool details ABI prerequisite (DE13a)

[Normal details](tool-details.md) own generic finite JSON independently of
absence/null/legacy-unspecified and transform-unchanged markers. Canonical values
select v1 when lossless and v2 when richer presence or finite actual nested
records require it; recorded v1 bytes stay unchanged. Actual normal JSONL/SDK/UI/
HTML/headless consumers and saved next-request history preserve those values.
An absent final normal result never implicitly takes earlier partial details.

This DE13a prerequisite added no retained gate, unsafe error continuation,
new scheduling/storage authority, provider/auth policy or automatic retry. Parent
DE13 and all43 whole parity rows remain OPEN/incomplete. Later progress policy
must resolve DE26/33 capacity/timing/domain and DE27/28 graph/DB amplification
before default/full-feature acceptance; parent infrastructure void-path warning
requires actual physical-child regressions before implementation lands.

## Retained native tool reporting (DE13b)

[The retained tool contract](durable-tools.md#retained-reporting-and-ordinary-tool-failures-de13b)
adds bounded capture at the actual Bash/extension wrapper entries, one owned
Session flusher, explicit details-prefix ACKs and no-throw void reporting.
Ordinary invocation/result/progress failures retain a fixed raw failed-child
cause and continue the next provider through the same strict result predicate
as completed observation, inspection and resolution. New fact2 entries carry
only the actual saved receipt2 internally; normal fact1/receipt1 and old canonical
bytes remain unchanged. The following C1 slice adds noninvoking interrupted
continuation for intact recovered execute; historical blocked calls remain
held on automatic resume. Explicit C2 adjudication is described below. Provisional resource
accounting is not RSS/WAL/whole-history or Pi timing parity. Existing native
tool-result signature refusal remains; full P15 metadata parity is still open.


## Recovered tool interruption (DE13c1)

The [C1 contract](specs/2026-10-27-de13c1-interrupted-continuation-plan.md) adds a
closed interrupted fact2/cause and noninvoking continuation for intact execute
intents. `tool_recovery.py` owns the pure receipt/progress/current-capability
classification; `recovery_catalog.py` owns the immutable saved/current binding
and the single existing product HEADER declaration. Product construction captures
private native drivers before scheduler open; generation revalidates the actual
header and owned round before narrowing the next PREPARE_DOC. Normal saved
requests and fact1/B fact2 representations remain unchanged. This is no mutable
registry, new persisted authority or scheduler policy API. All historical blocked
origins remain held on automatic resume; the separate C2 operation below handles
its finite explicit evidence set. DE14 owns operational restart ceilings.


## Explicit historical adjudication (DE13c2)

The native [C2 operation](durable-adjudication.md) explicitly ends a validated
historical blocked attempt without invoking it. Its separate audit and same-task
receipt/settle transition share one Session transaction; existing settlement alone
publishes the model entry. Same-nonce replay validates actual state-specific
bindings and can acknowledge a decision after later fault/abort without claiming
completion. Retry remains a separate NEW-attempt operation. Unsupported historical
authority remains held; the canonical codec, fact formats, normal runtime and
whole parity obligations are unchanged.

## Restart limits (DE14a, R15-2)

An initially captured immutable [host restart policy](durable-restart-parking.md)
is shared by scheduler reservation, the built-in phases and product inspection. The
default ceiling is five, and it adds no stored state, header setting or audit.
Release 1.5 replaced parking with endings: the scheduler faults a generic task
at the limit when it reserves it (R15-2c), and the built-in tool and generation
tasks end themselves, a valid receipt settling unchanged (R15-2b). Changed task checkpoints reset the streak; acknowledged
document-only progress does not. The public same-task reset, its Product
continuation layer and the private scheduler retry were removed by bridge slice
R15-2a, because release 1.5 removed `retryTask()`. Generic cold migration is
supplied by DE14b1; public live settings and broader task parity remain DE14b
work.


## Cold task-definition migration (DE14b1)

Generic cold migration extends the private Task/scheduler boundary; it does not
introduce a product provider/CLI wrapper or generic public admission. One captured
catalog and existing Session/condition order own migration, failure observation
and reservation. Built-in authority and normal codecs remain unchanged. See the
[bounded contract](specs/2026-10-28-de14b1-cold-task-migration-plan.md); live handover,
registry subscriptions and broader ownership/reload remain later work.


## Owner-local restart-policy publication (DE14b2)

The private scheduler can publish a new immutable policy on the existing Session
line, then the existing metadata condition. Reservation, retry and same-owner
inspection capture one value for each decision. The setter neither writes durable
state nor notifies/enables work; explicit resume requests a pass. Actual completed
open, health and close ownership govern admission; accepted async work remains
joined through cancellation. No new lifecycle flag or settings registry exists.
Public Product/SDK/CLI policy remains immutable and has no setter. See the
[bounded contract](specs/2026-10-28-de14b2-live-restart-policy-plan.md); generic
private idle publication is supplied by DE14b3, while active handover and broader
ownership remain separate.


## Idle generic definition publication (DE14b3)

Private install/remove controls publish one immutable definition/support generation
on the existing Session line and owner condition. Captured source identity is
retained only by installed bindings and live migration-failure memos; replacing
unrelated definitions cannot retry a failed source. Actual drain/invocation
admission prevents publication during work. Readers capture one generation for
reservation, owner inspection and resolution's committing change; saved nonce
winners retain their early return. Publication does not mutate durable records or
enable a paused owner. See the [bounded contract](specs/de14b3-definition-publication.md)
for exact identity, health, wake and cancellation rules. Product catalogs,
listeners, active handover and broader ownership remain separate obligations.


## Explicit generic missing-definition orphaning (DE14b4)

The private scheduler controls `orphan_missing_definition` and
`aorphan_missing_definition` settle only an unmarked pending generic strict root
leaf with no current definition. One real Session transaction reads every task
and conversation page, validates ownership endpoints/cycles, and rejects any
owned edge or incoming waiter. Actual scheduler activity refuses admission;
paused owners stay paused. The standard terminal conversion removes live memos
and restart counts, while existing Tx assembly atomically retires current task
documents. SQLite current-only revision deletion and Memory current visibility
retain their existing semantics. No extra wake is added; normal commit publication
can wake unrelated work on an enabled owner. Generic terminal replay is a stable
no-op. See the [contract](specs/de14b4-orphan-missing-definition.md) for exact
health, validation, cancellation, rollback and ACK-loss rules. Product/SDK/CLI,
reserved `pi.` tasks, general abort and broader ownership remain deferred.


## Explicit older-definition orphaning (DE14b5)

Private `orphan_task_too_old` and `aorphan_task_too_old` reuse the B4 Session
transaction and strict unmarked root-leaf prerequisite. After lifecycle and
reserved-kind gates, generic terminal returns before graph or definition lookup.
For a pending target, a single immutable captured generation must contain a
strictly lower numeric version. Missing, equal and newer definitions refuse
without writes; fitting and migration are not eligibility oracles. Final actual
activity admission, standard terminal conversion, task-document retirement and
owned async joins remain unchanged. The neutral shared graph-refusal wording is
the only intended B4 diagnostic change. See the
[contract](specs/de14b5-orphan-task-too-old.md) and
[evidence](evidence/de14b5-orphan-task-too-old.md); public controls and broader
abort/ownership/handover obligations remain deferred.

## Observed failed-migration orphaning (DE14b6)

Private `orphan_failed_migration` / `aorphan_failed_migration` require a genuine
failure memo for the current owner's exact Binding and a strictly newer captured
version. Generation and memo are read together under the existing condition on
the Session line. The operation neither fits code nor invokes task callbacks;
inspection text/no-migrator support does not confer authority. Existing memo
lifetime, strict graph, final activity admission, terminal/document conversion and
owned async joining remain shared with B4/B5. Native-only paused controls and real
retired-enabled common success are distinct; pinned Pi has no pause API.
See the [contract](specs/de14b6-orphan-failed-migration.md) and
[dated evidence](evidence/de14b6-orphan-failed-migration.md). General/public abort,
active/cascade/completing work and parent parity are outside this bounded control.

## Absent migration-handler orphaning (DE14b7)

Private `orphan_missing_migration` / `aorphan_missing_migration` capture the current
immutable Binding under the existing condition on the Session commit line.
A strict generic pending root leaf requires captured version greater than the
stored version and captured `migrate is None`. No memo, inspection text or attempted
fit supplies that structural authority. The closed internal `missing_migration`
selector maps to existing persisted `migration_failed`; B6's exact observed-binding
predicate and refusal remain unchanged. Standard terminal publication removes any
stale memo under the guard and releases its reference outside it; the action never
manually clears it. Existing terminal-first/reserved ordering, graph, initial/final
activity admission, transaction retirement and async worker joins remain shared.
See the [contract](specs/de14b7-orphan-missing-migration.md) and
[source-qualified evidence](evidence/de14b7-orphan-missing-migration.md).

## Ordinary-owned-live read prerequisite (DE15a)

Private `OwnedLiveQuery.capture(tx: SyncTx)` captures complete committed ownership
projections before table writes. `has(task_id)` gates the same transaction's
lifecycle/thread, joins genuine staged write-kind authority and validates the
complete effective graph before answering. It traverses terminal ordinary tasks
and owned conversations, excludes background subtrees, and counts no root itself.
Only immutable graph fields are retained; typed-row decoding costs are separate
from the O(V+E) graph work, with no new RSS or payload-retention guarantee.

This classifies ownership, not transaction assembly readiness or execution
admission. Create candidates can produce a valid graph answer and still fail the
outer transaction's existing assembly checks. Neither `scheduler._owned` nor the
strict-root-leaf helper changes. No public SDK, AsyncTx query, completing/wait/
abort dispatch, persisted index or handover is introduced. See the
[contract](specs/de15a-ordinary-owned-live.md),
[matrix](specs/de15a-ordinary-owned-live-tests.md) and
[dated evidence](evidence/de15a-ordinary-owned-live.md).

The bounded `task-ordinary-owned-live-v1` reference profile retains native direct-Tx
versus Pi public-completion asymmetries. Its dated development evidence is separate
from the integrated source and final gates; the query grants no scheduler admission.

## Product same-task retry continuation

The private ordinary-owned-live prerequisite was delivered as DE15a at
`2da6ee7a5fa4b67e4693f4fd523bd7d47a7a6345`. It does not replace scheduler
ownership or strict orphan fences and does not close DE15 or any parent parity
criterion. Its dated development records remain historical.

The next bounded Product change admits owned selected-run continuation after a
real same-task reset/admission ACK. Public resume joins active same-selection
work, with an owned pre-ACK handoff that waits for actual cleanup before its
own-authority fallback. A new retry refuses active same-selection work rather
than queueing another reset. A healthy settled public resume performs fresh
preflight. C1/C2/nonce/receipt/catalog and conservative live-work fences remain
unchanged; no general owned-task execution, public abort, completing/cascade,
live restart-limit settings or persistent operation state is added.

Release 1.5 removed `retryTask()`, and bridge slice R15-2a removed this
Product retry, its post-ACK `continuation_failed` latch and the one-shot
`retry-task` command. Resume keeps the run ownership, physical close precedence
and body-error preservation described under
[Product run ownership and close errors](durable-product-session.md#run-ownership-and-close-errors);
[restart limits](durable-restart-parking.md) describes what remains of DE14a.
At the 2026-10-29 implementation checkpoint, private Core/affected checks and
ordinary whole quality are being established on exact source epochs; independent
Broad/reference, integrated CODE and final acceptance use separate receipts.
The accepted PLAN gate was terminal advisory, not CLEAN; its sole stale-header
suggestion was removed before implementation. This paragraph makes no runtime
PASS or full campaign closure claim.
