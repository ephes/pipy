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
    page = viewer.inspect()                # passive task metadata
    while not done(snapshot):
        if viewer.wait_changed(1.0):       # another connection committed
            snapshot = viewer.completed()
```

## What it guarantees

- **No writes.** The viewer reads on one SQLite connection opened with
  `mode=ro` and `query_only`. It never creates, migrates, recovers or
  checkpoints the store. `submit`, `submit_continue`, `resume`,
  `authorize_retry`, `adjudicate_interrupted`, `commit` and the busy controls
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
- **Change detection.** `changed()` says whether another connection
  committed since the viewer's last read; `wait_changed(timeout)` polls it
  (every 50 ms). Across processes there is no in-process publication to wait
  for.

The binding is checked as by the product factories: the path and workspace
must be the ones the store was created with (`incompatible` otherwise). A
missing path refuses `not_found`; a file that is not a current durable store
refuses `incompatible`.

`inspect()` passes no task definitions, so a live task's compatibility is
`unknown`, as `pipy durable inspect` reports it.

## Not yet

The viewer is an SDK surface. A read-only mode of `pipy durable rpc` (events
from polled snapshots, every command that writes refused) and of the TUI
(painting a store another process drives) build on it and are open DE43d
follow-ups. The store must be the current schema; an older store needs one
writer open first.
