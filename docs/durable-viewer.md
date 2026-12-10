# Read-only durable viewer (DE43d)

`open_durable_viewer` opens an existing durable SQLite store read-only,
beside whatever process writes it: the TUI, `pipy durable rpc`, the async or
synchronous SDK, or a headless command. It is Pi's `readOnly` harness
(bridge row U56) for pipy's store, in the variant the coordinator chose on
2026-12-02 (option A of the
[DE43 work orders](specs/2026-12-02-durable-de43-slices.md)):
the viewer takes no store lease and reads committed WAL snapshots next to a
live writer.

```python
from pathlib import Path
from pipy_harness.sdk import open_durable_viewer

with open_durable_viewer(Path("run.sqlite"), workspace=Path(".")) as viewer:
    snapshot = viewer.completed()          # committed conversation view
    imported = viewer.imported_history()   # a migrated store's prefix (DE44j)
    page = viewer.inspect()                # passive task metadata
    while not done(snapshot):
        if viewer.wait_changed(1.0):       # another connection committed
            snapshot = viewer.completed()
```

## What it guarantees

- **No writes.** The viewer reads on one SQLite connection opened with
  `mode=ro` and `query_only`. It never creates, migrates, recovers or
  checkpoints the store. `submit`, `submit_continue`, `resume`,
  `authorize_retry`, `adjudicate_interrupted`, `verify_blocked`, `commit` and
  the busy controls
  refuse `DurableProductError("read_only")` before anything reaches storage.
- **No execution.** Opening never resumes or wakes a task: a store a killed
  writer left unfinished stays exactly as it was until a writer opens it,
  and that writer recovers it as if the viewer had never looked.
- **No lease.** A writer in another process can open, run and close the
  store while a viewer is open, and a viewer can open while a writer process
  holds the store.
- **Another process than the writer.** A second SQLite connection beside
  the owning one in the same process is outside the store's ownership
  contract: a viewer on a store this process owns refuses `busy`, and while
  a viewer of this process has the store open, opening it as a writer in the
  same process refuses too (the writer's open would drop the viewer's SQLite
  locks); it opens once the viewer is closed (or, if it was never closed,
  collected).
- **One committed state per read.** A `completed()` or `inspect()` read
  spans several tables. It is accepted only when SQLite's `data_version`
  did not change across it, so it shows one committed state; it is retried
  up to 16 times while the writer keeps committing, then refuses `busy`.
  A read that fails while `data_version` moved is read again too; one that
  fails on an unchanged state refuses with a fixed code (an inspection
  refusal keeps its own).
- **Imported history (DE44j).** `imported_history()` returns a migrated
  store's imported native branch as the writer's `imported_history()`
  reads it: the seed entry once the first admission wrote it, before that
  the proven seed draft, built here read-only while the session's route
  selects this path (the route is read without settling or repairing it).
  It is empty for any other store and for history that cannot be seeded,
  and it does not move the `changed()` mark.
  [Imported history on every view](durable-legacy-migration.md#imported-history-on-every-view)
- **Change detection.** `changed()` says whether another connection
  committed since the viewer's last read; `wait_changed(timeout)` polls it
  (every 50 ms). Across processes there is no in-process publication to wait
  for.

The binding is checked as by the product factories: the path and workspace
must be the ones the store was created with (`incompatible` otherwise). A
missing path refuses `not_found`; a file that is not a current durable store
refuses `incompatible`; a store another connection holds locked (SQLite
`BUSY`/`LOCKED`) while it is validated refuses `busy`. The bound conversation
is read once, at open: after a writer forks (DE30f), an open viewer keeps
reading the parent; a viewer opened later reads the fork.

`inspect()` passes no task definitions, so a live task's compatibility is
`unknown`, as `pipy durable inspect` reports it.

`viewer.model` is the store's committed provider and model selection, and
`viewer.compacting()` says whether the committed state lists a compaction
(Pi `isCompacting`); it does not count as a read for `changed()`, and
`completed_compacting()` returns both from one committed state. The
writer's thinking level is not recorded in the store.

## Read-only RPC and TUI (DE43d2)

The same viewer serves two command-line modes. Both take `--read-only`
with `--store` and `--workspace` and no profile (`--provider`, `--model`,
`--thinking`, `--no-tools` and `--restart-limit` are refused with it, since a
viewer runs nothing):

```bash
pipy durable rpc --read-only --store ./run.sqlite --workspace .
pipy durable tui --read-only --store ./run.sqlite --workspace .
```

- [`pipy durable rpc --read-only`](durable-rpc.md#read-only-mode-de43d2)
  writes the writer's events, under the same `durableKey`, from polled
  committed states and answers the reads from the committed view; every
  command that writes or executes answers `read_only`.
- [`pipy durable tui --read-only`](durable-tui.md#read-only-viewer-de43d2)
  paints the store as the writer TUI does and sends nothing typed.

A fork whose view inherits model messages (DE30f; `/fork` or `/clone` in
the TUI, DE42u1) is painted by the TUI viewer, inherited history included;
the RPC viewer, like writer RPC, refuses its event projection until DE43.

Both poll `changed()` every 50 ms on a private thread (`ViewerFollow`) and
read `completed()` on a change. A poll sees the committed state at that
moment, not every commit in between; the committed projections take such a
state as the commits that led to it, so the events and rows equal the
writer's. A store a killed writer left unfinished is shown as committed;
nothing is resumed until a writer opens it, and its recovery is shown when
it commits.

## Not yet

The store must be the current schema; an older store needs one writer open
first. Streamed partials and tool progress are not committed facts, so a
viewer shows rows when they commit, as the writer modes do.
