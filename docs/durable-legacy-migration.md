# Migrating a native session into a durable store (DE41)

DE41 moves one ordinary JSONL session tree into a durable SQLite store, so
that one store owns the session's history and later execution. This page
describes the parts that exist so far. They are an explicit, private Python
API in `pipy_harness.native.session_migration`. No command, TUI path or SDK
export reaches them; the ordinary TUI keeps writing JSONL trees. How a user
reaches a migrated session is decided by DE42.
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

## Not yet available

Validation of every branch against the staged store, activation through a
routing record under the cross-process fences, and reverse migration are the
next DE41 changes.
