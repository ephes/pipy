# Migrating a native session into a durable store (DE41)

DE41 moves one ordinary JSONL session tree into a durable SQLite store, so
that one store owns the session's history and later execution. This page
describes the parts that exist so far. They are an explicit, private Python
API in `pipy_harness.native.session_migration`. No command, TUI path or SDK
export reaches them; the ordinary TUI keeps writing JSONL trees.
`pipy durable tui` (DE42) opens a migrated store read-only: every prompt is
refused with a notice and nothing is committed.
[Work order](specs/2026-12-01-durable-tui-path.md#de41-decision-proposal) ·
[Writer fence](specs/2026-12-01-durable-tui-path.md#preparation-delivered-for-orders-2-and-6)

## Staging

`stage_legacy_session(source, destination, workspace=..., profile=...)`
copies one tree into a new store at `destination`. It is synchronous; an
async caller runs it in a worker thread, and cancelling the caller does not
stop the copy or release the fence early.

1. It resolves the source file (a symlink is followed and the target is
   recorded), reads the session ID and takes the exclusive writer fence for
   that ID. The fence is held until the store has its final name, so a
   completed stage matches the tree. A writer that has the tree open makes staging
   raise `LegacyWriterBusy`, and a writer that tries to open the tree during
   the copy gets the same error.
   Only pipy versions with the writer fence take part in it. As the work
   order requires, stop every older pipy process that may write the tree
   before staging; such a writer could change the file during the copy.
2. The bytes must pass the strict reader: UTF-8, version 1, valid ancestry,
   labels and compaction cuts, and a final newline. Every record must be one
   newline-terminated line. Anything else raises `LegacyMigrationError`
   before a store exists.
3. `workspace` must be the tree's recorded `cwd`.
4. One commit creates the store in a new owner-only directory next to the
   destination (`.pipy-stage-<random>/`) with its product header bound to
   `destination` (the final path) and the imported history: an import
   record (session ID, resolved source path, SHA-256 and size of the bytes,
   the raw header line), one document per entry in append order holding its
   legacy ID and raw line, and an index from each legacy ID to its position.
   Inactive branches, labels, compaction cuts, custom records, tool
   signatures and image bytes are kept as written, including fields the
   typed reader ignores.
5. After the store has closed cleanly, a no-replace rename gives it the
   final name and the directory is synced. The private directory is then
   removed. A filesystem without a no-replace rename refuses.

The imported rows are history only. They create no task, receipt, usage
charge or pending effect.

Staging never opens, removes or replaces anything at `destination`. Its
directory must already exist. A destination name that durable storage would
not create (an existing database, a leftover `-wal`, `-shm` or `-journal`,
or a sidecar-like name), a leftover `.lock` or `-wal-shm` of an earlier
store and a `.jsonl` name (native session discovery would list it) refuse
with `LegacyMigrationError`, before the copy and again right before the
rename. A repeated call after a lost acknowledgement therefore refuses
too; the stage it left is complete and is checked by validation. A tree
that changed after staging is staged to a new destination.

A failure or process death before the rename leaves nothing at
`destination`; a killed process can leave its private `.pipy-stage-*`
directory, which nothing else opens and which can be deleted. Death after
the rename leaves a complete stage.

Reading a stage checks the import record against the stored rows: every
position from 1 to the recorded count exists, each row's legacy ID matches
both its index entry and the `id` in its raw record, and the header line
carries the recorded session ID. A lookup by legacy ID applies the same
checks to the one row it returns.

A staged store is not a product session. Its product header names the
imported session in a `legacy_import` field: `open_durable_product_session`
refuses it with `DurableProductError("staged_import")`, and pipy versions
that predate the field refuse the header as `incompatible`, so an older
binary cannot start a run in it. The legacy tree is
unchanged and stays the only writer.

## Validation

`validate_staged_session(source, destination, workspace=...)` checks a
stage against its source. It is synchronous and changes no record on either
side. It opens the stage as its durable owner, so like `durable inspect` it
may create the store's `.lock` and `-wal-shm` files and checkpoints the
WAL into the database on close. Under the exclusive writer fence (an open
writer raises `LegacyWriterBusy`) it:

1. strict-reads the source again, with the same rules as staging;
2. requires the product header to bind exactly `destination` and
   `workspace`, to name the imported session in `legacy_import` and to carry
   no input or run;
3. reads every row with the checks above, requires the session documents to
   be exactly the header, the import record, one row per position and one
   index entry per legacy ID, each of the current document version and
   with no retired session document beside them, and
   requires the reproduced bytes to match the import record's size and
   SHA-256;
4. requires a store without execution state: its tables hold no
   submission, task or entry, no conversation besides the header's and no
   conversation or task document, whatever owner a row names;
5. requires the record's session ID and resolved source path to name this
   source, and the reproduced bytes to equal the current source exactly. A
   tree that changed after staging refuses with "source changed";
6. builds both trees and compares the header, leaf, labels, name, entry
   order and every entry, then the branch and both native context
   projections (`build_context` and `build_coding_context`) at every branch
   end (each entry without children, and the stored leaf) and on both sides
   of every compaction, since a compaction drops earlier entries from later
   projections. The branch of any other entry is a prefix of one of these.
   The cost grows with the number of branch ends and compactions times the
   history depth. Values compare as written, so an opaque payload holding
   `NaN` matches itself. A tree whose
   projection fails, such as a branch summary too long for one message,
   refuses with "cannot be replayed" and cannot be migrated yet.

It returns a `ValidatedStage` with the fingerprint and the number of
entries. Any mismatch raises `LegacyMigrationError`. This is also how to
check a stage that a lost acknowledgement left behind.

## Activation

`activate_staged_session(source, destination, workspace=...)` makes a
validated stage the only writable store of its session. It is synchronous.

One routing record per session ID names the selected writer: its store kind
(`jsonl` or `sqlite`), path, generation, source path and source SHA-256,
and for a durable store its commit sequence when it was selected. It
lives in a `routes/` directory inside the writer lock directory (see
`PIPY_NATIVE_WRITER_LOCK_DIR`), so every pipy process of the user finds it.
Without a record the native tree is the writer. A record is written to an
owner-only private file and synced; the `routes/` directory, the lock
directory and its parent are synced (the writer fence syncs every further
directory it creates, and refuses when it cannot), the file is renamed over the old record and the
directory is synced again, so a crash or power loss leaves the complete old
or new record. It is never deleted. Every reader that acts on a record
(writer admission, product open, a repeated activation) first syncs that
directory chain, so nothing acts on a rename a power loss could undo. A
record that is not a regular file, such as a FIFO, refuses without
blocking. A `routes/` directory left without owner access (a publisher
killed between creating it and fixing its mode under a restrictive umask)
is repaired by the next reader or publisher, including durable product
create and open, which list the records to reserve selected paths and
restore owner access before listing (also when names can be listed but
records not opened). A reader that finds the directory repaired by another
process meanwhile retries once.

Activation takes the exclusive writer fence, refuses a record that already
selects another durable store, owns the stage as a durable store (an open product session or
another owner refuses with "in use"), validates it again exactly as
validation does, syncs the stage's directory (staging may have died before
its own sync) and then publishes generation 1 (or the next generation)
selecting the stage. Publishing the record is the cut. Repeating the same
activation returns the record unchanged, but only after checking that the
selected store still holds this copy (same source path and SHA-256); a
missing or replaced store reports that the route needs recovery, and an
open one that it is in use. The record names the source path the stage
recorded, whatever alias (another spelling or a hard link) the caller
passed. Staging the session again refuses once it is
migrated. While a record selects a native tree, staging and activation
accept only that tree as the source.

From then on:

- every native writer of that session ID refuses with `SessionMigrated`:
  opening the tree, creating a tree with that ID, picker rename and delete,
  import and export replacement. They all take the shared identity lease,
  which now checks the record. A record that selects a native tree admits
  only a writer opening exactly that file. The frozen JSONL file stays in
  place;
- `open_durable_product_session` opens the selected store, but refuses
  every input, run, retry and adjudication with
  `DurableProductError("imported_history")`: the imported history is not
  yet a model context (DE42). Another store with the same session ID
  refuses with `staged_import`; a store at the selected path whose import
  names another source or SHA-256 refuses with `recovery_required`. A
  selected path stays reserved: opening it while the store is missing, or
  creating a product store there or at a case-only variant of its name,
  refuses with `recovery_required`. Staging publishes its store under the
  same directory claim that native export replacement holds, so neither can
  take a name the other has just checked;
- a damaged or foreign record refuses native writers with
  `RouteRecoveryRequired`, product open with `recovery_required` and
  activation with a recovery error.

Before the cut, a writer that has the tree open, a second migrator and a
stale picker are refused by the fence; after it they are refused by the
record. A process killed before the rename leaves the native tree as the
writer and, at worst, a leftover `.route-*.tmp` file; killed after it, the
stage is selected. Either way a repeated activation ends with the same
generation-1 record. These cuts run as SIGKILL tests in
`tests/durable/test_legacy_activation.py`.

Only pipy versions with this route check honour the record. Older
binaries, including those that take the writer fence but predate route
checks, must stay stopped for the migrated session: they would still append
to the frozen JSONL.

Nothing reaches activation by default: no command, TUI path or SDK export
calls it, and older pipy versions refuse the store's header.

## Reverse migration

`reverse_migration(source, destination, workspace=...)` selects the frozen
native tree again. It is synchronous and guarded:

- the session's record must select exactly this store, copied from this
  source; without a record it refuses with "not migrated". A record that
  already selects this tree is returned unchanged, after it is made durable;
- under the exclusive writer fence the tree must still strictly read with
  the SHA-256 the record names ("frozen native session changed" otherwise:
  only a writer outside the fence, such as an older binary, can change it);
- it owns the store (an open product session refuses with "in use"). The
  store's commit sequence must equal the one the record saved at activation,
  so no commit of any kind happened since (opening the store as a product
  session commits nothing); otherwise, or when the store holds execution
  state, it refuses with "new writes": preserving them needs a reverse
  export, which does not exist yet. A store that no longer validates as the
  imported stage (damaged rows, another binding) refuses with the same
  errors as validation. A record without a saved
  sequence (written before this check existed) refuses with "predates
  commit tracking", since nothing proves the store unchanged;
- the tree file must open for appending, and the file and every directory
  above it that pipy may have created are synced, since native appends and
  directory creation are not. The tree's own directory must always sync (a
  native writer opens it for its directory claim). Above it, a directory
  that cannot be opened is skipped when pipy cannot create entries in it
  either (traversal only; the access check honours ACLs), as pipy cannot
  have created the tree's path through it; any other directory that cannot
  be synced, such as a writable but unlistable one a restrictive umask left,
  refuses;
- it then publishes the next generation of the record, selecting the tree.
  The record is never deleted, so a stale snapshot is never reactivated by
  removing it.

After it, product open refuses the store with `staged_import`, and native
writers are admitted again, but only for that file (another spelling of the
same file included): a copy with the same session ID elsewhere, a new tree
with that ID or an import of it refuses with `SessionMigrated`. The
selected tree can be deleted through the normal delete path (picker or
command). The record stays, so a new tree or an import with that session
ID still refuses. Only the session ID stays fenced, not the path: a file of
another session (for example an export) may take the deleted tree's name
later, and the record does not apply to it. Replacing the selected tree by an export of any
format refuses with "can be deleted but not replaced". Activating
the unchanged tree again publishes the next generation; a tree that changed
in between needs a new stage. The same racing writer, migrator and picker
and the same SIGKILL cuts as for activation run in
`tests/durable/test_legacy_reverse.py`.

## Not yet available

The imported history does not yet seed a model context, so a migrated store
admits no input, also through `pipy durable tui`, and the "first commit after
activation" cut cannot be exercised. Seeding it needs a lossless mapping of
the imported branch (compactions, custom and branch-summary messages, images,
tool signatures) into durable context entries, and the first durable write
makes the migration one-way until a reverse export exists. A reverse migration that preserves new
durable writes needs an export to the native format. Excluding older pipy
binaries, which do not take the fence, is an operating procedure: stop
them before staging, validating, activating or reversing.
