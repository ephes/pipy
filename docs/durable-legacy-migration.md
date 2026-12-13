# Migrating a native session into a durable store (DE41)

DE41 moves one ordinary JSONL session tree into a durable SQLite store, so
that one store owns the session's history and later execution. This page
describes the parts that exist so far. They are a Python API in
`pipy_harness.native.session_migration`, and the user runs them with
`pipy durable migrate` ([Command](#command), DE44b). No ordinary TUI, RPC,
SDK or headless path reaches them. Since DE44h new ordinary sessions are
durable stores by default, so migration concerns trees written before the
switch or under the rollback `PIPY_DURABLE_DEFAULT=0`; under the default a
JSONL latest makes `pipy -c` stop with a choice (open it with
`pipy --session <id>`, migrate it as below, or continue it under `0`), and an
activated or reversed session opens under every value as its route says
([sessions](sessions.md#durable-sessions-by-default)).
Once activated, the store's first admission seeds the imported history as
its model context ([Seeding](#seeding-the-imported-history)), so
`pipy durable tui` (DE42) and the async and sync SDKs run prompts on a
migrated session; a history that cannot be seeded losslessly is refused
with its reason.
[Work order](specs/2026-12-01-durable-tui-path.md#de41-decision-proposal) ·
[Writer fence](specs/2026-12-01-durable-tui-path.md#preparation-delivered-for-orders-2-and-6)

## Command

`pipy durable migrate` (DE44b) runs one of the operations below for one
session of one workspace. Stop every pipy process older than this one that
may write the session first: binaries that predate route checks do not
honour the route and would keep appending to the frozen tree.

```bash
pipy durable migrate stage --session 0b7c --workspace . \
  --provider openai-codex --model gpt-6.1-sol --thinking low
pipy durable migrate validate --session 0b7c --workspace .
pipy durable migrate activate --session 0b7c --workspace .
pipy durable migrate reverse --session 0b7c --workspace . --format json
```

- `--session` is resolved as the ordinary `--session` is (DE44a
  [selection](durable-session-selection.md)): a session ID, a unique
  prefix of one, or the path of the native tree, in the workspace's
  bucket under the default sessions root or `--session-dir`. A migrated
  session is found by its frozen tree and resolves to the store its route
  selects. The tree acted on is the one the route records (a link to it
  names the same session), and, with symbolic links resolved, it must lie
  in this workspace's bucket: a match only in another workspace, a tree
  given by path from another workspace and a tree outside the bucket
  (also through a symbolic link in it) refuse `foreign_workspace`. The
  command passes the resolved bucket path, so that is the source a stage
  records, and `validate` and `activate` require the stage (and a
  repeated `activate` the route) to have recorded exactly that path
  (`destination stages another source` otherwise, for example after the
  tree moved to another bucket or was renamed) and, under the fence, that
  path still to be the file's own path (`native session path is not the
  selected tree` when an entry on it became a symbolic link). The session ID found here is passed to the DE41
  call, which refuses `native session identity changed` when the tree at
  that path holds another session by the time it takes the fence. A
  born-durable store refuses `not_legacy` (it has
  no frozen tree; it opens under either value of `PIPY_DURABLE_DEFAULT`);
  a damaged route refuses `recovery_required`; the selector's other codes
  (`not_found`, `ambiguous`, `busy`, `unreadable`, `invalid`) pass through.
- The store is `--store`, else the store the route selects, else the
  tree's file name with the `.sqlite` suffix beside it in the bucket
  (`<timestamp>_<id>.sqlite`, the born-durable naming). A stage there is
  never listed as a session. Since the default does not change between
  calls, a repeated command after a lost acknowledgement acts on the same
  stage. A stage made with `--store` needs the same `--store` for
  `validate` and `activate`; once activated, the route names it.
- `stage` takes the execution profile `pipy durable start` takes
  (`--provider`, `--model`, `--thinking`, `--no-tools`) and binds the tool
  catalog the ordinary routes bind with their default flags (DE44l): the
  built-in tools and the workspace's extension and MCP tools, or none with
  `--no-tools` ([the ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)).
  An extension that registers hooks for an event other than `tool_call`,
  `tool_result` and `input` (DE44v) and `codemode` in the `defaultTools`
  setting or for a code-mode MCP server refuse the stage by name
  (`Durable migration refused: unsupported: …`). A branch that carries
  system messages (the prompt sections and tool declarations the ordinary
  loop records) stages with extension and MCP tools too (DE44r): the
  agent adopts them ([imported system state](#imported-system-state-de44r)).
  An imported declaration the bound catalog does not offer as declared,
  or an imported removal of a tool it does not offer (DE44x), refuses
  `unsupported: imported_tools (names)` before the stage exists, also
  with the built-in tools alone (the reopen binds the history agent,
  DE44x);
  `--no-tools` stages such a branch without tools. The other actions take no profile; a later writer
  (for example `pipy durable tui --store`) brings its own. The stage also
  stores the ordinary loop's tool stops (`pipy.tool-stops`, DE44k) in its
  creation commit, as the ordinary binding does, so after `activate` the
  ordinary routes run the session's tools under the same stops
  ([Ordinary tool stops](durable-tools.md#ordinary-tool-stops-de44i)).
  `reverse` of a session that ran with extension or MCP tools exports the
  agent's system rows as native system messages (DE44r), also on a branch
  written before system messages (DE44x: the agent's first row stays where
  its entry stands, as a native record holds it). A tool result is exported without its structured
  content, which the native session file never holds.
- Each action is the DE41 call below under its own fences, so repeating
  it after a lost acknowledgement gives DE41's answer: `stage` refuses
  (`destination already exists`; validate that stage), `validate` checks
  again, `activate` and `reverse` return the published route.
- Output (stdout, `--format text` or `json`) names the session ID, the
  store kind the route selects (`jsonl` or `sqlite`), the route
  generation (none before the first activation), the store path and, for
  `validate`, the number of entries. A `reverse` repeated after the route
  already selects the tree names no store (`null`, text `-`) unless
  `--store` is given: the route no longer records the store it left. No
  session content is printed.
- A refusal exits 1 with `Durable migration refused: <code>` on stderr,
  followed for a DE41 refusal by its fixed reason: `busy` (a writer has
  the tree or store open, or another migrator holds the fence),
  `recovery_required` (the route needs recovery), `unavailable` (the
  writer lock directory) or `refused` (any other DE41 reason, such as
  `session is already migrated`, `source changed since it was staged`,
  `durable store has new writes that cannot be exported: …`). The strict
  reader's detail, which can quote the tree, is dropped: that refusal reads
  `native session is not strictly valid`. An invalid request exits 2
  before anything is read.

After `activate`, the session opens as its store wherever the ordinary
selection runs, and its first input seeds the imported history
([Seeding](#seeding-the-imported-history)). The terminal (plain `pipy` and
`pipy durable tui`) shows the imported branch once as restored history
above the durable rows, read from the seed without writing (DE44f); RPC
`get_messages`, the ordinary SDK's snapshot and both read-only viewers list
it before the durable rows too (DE44j,
[Imported history on every view](#imported-history-on-every-view)). If the seed proof fails, the
store takes no input but `pipy durable inspect --store` reads it and
`reverse` selects the unchanged tree. Recovering a damaged route, deleting
a stage and removing a reversed store are manual (see the limits in the
[DE44 work orders](specs/2026-12-09-durable-de44-slices.md)).

## Writer fence

Staging, validation, activation and reverse migration take the exclusive
writer fence; every native JSONL writer holds it shared
([Native writer lifetime](session-tree.md#native-writer-lifetime)):

- The lock files live in one per-user directory,
  `~/.local/state/pipy/native-writer-locks/`, found through the account
  database rather than `HOME`, `TMPDIR` or `XDG_STATE_HOME`.
  `PIPY_NATIVE_WRITER_LOCK_DIR` (an absolute path every pipy process of the
  user must share) replaces it. There is no fixed shared path such as `/tmp`;
  a directory that cannot be used raises `WriterFenceUnavailable`.
- While a writer in this or another process has a session file open,
  deleting it or replacing it by an export is refused. When the fence makes
  that refusal, deletion reports "in use by a pipy session" and export
  raises `LegacyWriterBusy`; checks that run first keep their own errors
  (the current session refuses its own deletion as active, and an export
  onto its own source file raises `NativeExportError`). Refusing was chosen over letting the delete win: the writer would
  otherwise lose the file under its in-memory tree, and the fence already
  tells which files are open.
- A file removed outside the fence, for example by `rm` or a pipy version
  without the fence, makes the writer's next append raise `ValueError`
  ("native session file was removed"). The file is not recreated.

`tests/durable/test_legacy_writer_fence.py` runs the lock-root, delete and
removal cases across two processes; export replacement is tested within one.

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
   The same commit stores the ordinary loop's tool stops
   (`pipy.tool-stops`, `{"budget": 50, "malformed": 3}`, DE44k), as the
   ordinary binding does in a new store's creation commit.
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
   index entry per legacy ID, and the tool stops when present (DE44k; a
   stage written before has none, and an invalid stored value refuses as
   damage), each of the current document version and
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
tree at the source path still names the session and that the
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
- `open_durable_product_session` opens the selected store and proves its
  seed (below); its first admission seeds the imported history. A history
  that cannot be seeded refuses every input, run, retry and adjudication
  with `DurableProductError("imported_history")` and a fixed `reason`.
  Another store with the same session ID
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

Nothing reaches activation by default: only `pipy durable migrate
activate` calls it, and older pipy versions refuse the store's header.

## Seeding the imported history

The ordinary loop sends, after reopening a tree and taking a prompt, the
active branch as `build_coding_context` projects it (the stored leaf is the
last stored entry, as `NativeSessionTree.open` reads it), the transcript's
system messages at their anchors, the replayed system prompt and the latest
compaction summary appended to it (`"\n\n" + summary`). A migrated store
sends the same, from durable entries:

1. On open, an activated store that is not seeded yet rebuilds the tree from
   its staged rows (their bytes must match the import record's size and
   SHA-256) and builds one seed entry of kind `pipy.legacy.context`: the
   coding messages with every system message at its anchor, as canonical
   model messages, and in its data the import SHA-256, the legacy leaf ID and
   the compaction summary. Every message must decode back unchanged,
   including the turn metadata equality ignores (usage, provider, model,
   API), tool details, thinking, text and tool-call signatures and image
   bytes.
2. It then proves the seed: durable request preparation of the seed plus a
   new user message (`generation.context_request`, the derivation, checks
   and prompt state of a first-round prepare) must give the same prompt,
   messages and system anchors as the ordinary request builder for the same
   tree, after the provider projection both share (stopped assistants
   dropped, anchors remapped). The store's request template stands for the
   ordinary base prompt; its tools are the authorized tools.
3. The first admission (input or continue) appends the seed entry before
   its own writes and records its ID in the product header
   (`legacy_seed`), all in the admission's commit. Later admissions find
   the key and append nothing. Pipy versions that predate the key refuse
   the seeded store as `incompatible`, so an older binary cannot run on it
   without the summary.
4. Generation derives the context as for any conversation (the seed is
   an ordinary entry without head) and appends the summary of a seed entry
   that is active in the derived view. A later head marker past the seed
   ends both its messages and its summary, as a new compaction ends the old
   summary. The committed transcript view projects nothing for the seed:
   its events and keys are the rows committed after activation. The views
   read the imported branch beside it (below).

### Imported history on every view

`DurableProductSession.imported_history()` (DE44f) and
`DurableViewer.imported_history()` (DE44j) read the same messages through
one function: the seed entry once the first admission wrote it, before
that the proven seed draft. Neither seeds or writes anything. The viewer
reads the seed as visible from the conversation it bound at open, and
builds the draft itself, read-only, only while the session's route selects
the store's path (it reads the route without settling or repairing it).
Before the first admission, a store the route does not select (staged, or
reversed without writes) shows no imported rows; a seeded store keeps
showing its seed, also after `reverse`. A history the proof refuses and a
born store show none. Where they appear:

| View | Imported branch |
| --- | --- |
| Terminal (plain `pipy`, `pipy durable tui`, its `--read-only` viewer) | Painted once as restored history above the committed rows. |
| RPC (`--mode rpc`, `pipy durable rpc`, its `--read-only` viewer) | Leads `get_messages`, system messages included, as the ordinary `get_messages` lists a tree; counted in `get_state.messageCount`; read by `get_last_assistant_text`. `get_session_stats` and the replayed events stay the committed rows. |
| Ordinary SDK (`open_product_session`) | Its coding messages (no system messages) lead `snapshot().messages` and every `submit` result, as an ordinary reopen holds the tree's history; usage and counters count the committed rows only, as an ordinary reopen counts its own lifetime only. |
| `--mode json`, `-p` | None: JSON writes the session header and this run's events, print the answer, as Pi and the ordinary executor do on a resumed session. |

The summary of a compaction inside the imported branch is not listed (it
stays in the seed's data for the system prompt; the terminal does not
paint it either).

A history the proof refuses opens, but its store takes no input; the
refusal's `reason` names one of: unreadable staged history, a branch that
cannot be replayed, a message without a lossless durable form, a branch
ending with a tool call that has no result (the ordinary loop would send
the open call; durable preparation synthesizes a missing result), system
messages that declare other tools than the store offers (durable
preparation requires the replayed tools to equal the authorized ones, so
a legacy compaction checkpoint without tool declarations only fits a store
without tools), a branch durable preparation refuses, or any other
difference from the ordinary request (for example a system message after
only user messages, which durable derivation moves to the front). Nothing
is committed then, so reverse migration stays possible.

The first admission is the first durable write of an ordinary start: an
ordinary route's system prompt and tool budget (DE44m) wait for it and
commit with the seed. A `configure` of a model or of other settings
before it writes at once, and reverse migration then refuses the store
(`it has writes but no seeded history`) until it is seeded. From the
first admission on reverse migration exports the store's writes
([below](#reverse-export-after-new-writes)). The admission's commit is
atomic: a process killed before it adds no entry, task or submission (the
store keeps whatever committed earlier, so reverse migration applies
unless a model or settings change was committed before); killed after
it, the seed, the input and its generation exist together, a resume sends
the seeded request and repeated reopens append no second seed. These cuts run
as SIGKILL tests in `tests/durable/test_legacy_seed.py`, which also compares
the provider request with a real ordinary `CodingSession` on the same tree
through the same Chat Completions adapter, for the async and sync SDKs, and
`tests/durable/test_tui_process.py` does the same through `pipy durable tui`.

## Reverse migration

`reverse_migration(source, destination, workspace=...)` selects the frozen
native tree again. It is synchronous and guarded:

- the session's record must select exactly this store, copied from this
  source; without a record it refuses with "not migrated". A record that
  already selects this tree is returned unchanged, after it is made durable
  and the tree read under the fence still names the session;
- under the exclusive writer fence the tree must still strictly read with
  the SHA-256 the record names ("frozen native session changed" otherwise:
  only a writer outside the fence, such as an older binary, can change it);
- it owns the store (an open product session refuses with "in use"). The
  store's commit sequence must equal the one the record saved at activation,
  so no commit of any kind happened since (opening the store as a product
  session commits nothing); a store that committed since is exported
  instead ([below](#reverse-export-after-new-writes)). A store
  that no longer validates as the imported stage (damaged rows, another
  binding) refuses with the same errors as validation. A record without a saved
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

## Reverse export after new writes

When the selected store committed since its activation, `reverse_migration`
exports its writes into the native tree before it selects the tree. Under
the same exclusive writer fence and while it owns the store (an open
product session refuses with "in use"):

1. The product header must be valid and name the imported session, and the
   staged rows must reproduce the bytes the record names (SHA-256 and
   size); otherwise the route needs recovery.
2. The tree must hold exactly those frozen bytes, or those bytes followed
   by records an earlier, interrupted export wrote (see the cuts below).
   Anything else changed outside the fence and refuses with "frozen native
   session changed".
3. `legacy_export.export_store` builds the export: the frozen bytes
   followed by one native message record per durable entry after the seed,
   in entry order, the first chained to the frozen leaf (the parent the
   ordinary loop would use) and each later one to the record before it. A
   record's ID is `durable-<entry ID>`, so each durable entry stays
   addressable; a frozen entry with such an ID refuses.
4. It refuses, naming the reason after "durable store has new writes that
   cannot be exported:", when the store has a task that is not terminal or
   input that is queued or placed ("live tasks or input"), a conversation
   besides the session's, a `host.<name>` document of a host commit
   (application state the native format cannot hold), writes but no seed, a seed that the seed proof
   does not reproduce from the frozen tree, or an entry after the seed
   that is not one plain transcript message (`pi.user`, `pi.assistant`,
   `pi.tool-result`, `pi.system` with one model message of that type): a
   head marker, an edit, an application entry or `data` refuse. The one
   exception is the provenance a finished task writes beside its message
   (a generation's provider receipt and request, a tool's receipt or full
   output), which the native format has no place for; it stays in the
   store, which is kept. A terminal `!` line's record
   (`pipy.bash-execution`, DE44zl) exports as the user message the
   ordinary loop appends for it, and a display-only `bashExecution`
   record (a `!!` line or an RPC `bash`) exports nothing, as the ordinary
   loop records neither.
5. It proves the export: every record must strict-read back to its durable
   message unchanged (turn metadata, details, signatures and images
   included; the requested `thinkingLevel` a reasoning model's answer
   records is turn metadata the tree keeps since DE44g's live run), the branch must not end with a tool call without a result,
   and the request the ordinary loop sends after reopening the exported
   tree must equal durable preparation of the same entries plus a new
   user message, after the provider projection both share, as the seed
   proof requires for the imported history.
6. The export is written to a private `.pipy-export-*.tmp` file in the
   tree's directory with the tree's mode, synced, and renamed over the tree
   under the exclusive directory claim (native export replacement and
   deletion wait for it). The tree and its directories are then synced as
   for the unchanged case, and the next route generation selects the tree
   with the export's SHA-256.

Afterwards the tree is a native writer again; the store is refused by
product open (`staged_import`) and cannot be activated again (it holds
execution state). A hard link or copy of the frozen snapshot is another
tree: it keeps the frozen bytes and every native writer, the picker's
delete and another rollback refuse it, so a stale snapshot is never
selected. The memory and SQLite stores export alike; selecting the export
needs the SQLite store a route names.

Process death at each step, run as SIGKILL tests with a racing writer,
migrator, activation, picker delete and product open in
`tests/durable/test_legacy_reverse_export.py`:

| Cut | Result |
| --- | --- |
| Before the rename | The tree holds the frozen bytes and the store stays selected; a leftover `.pipy-export-*.tmp` can be deleted. |
| After the rename, before the record | The tree holds the export but the store stays selected, so no native writer is admitted. The store keeps taking writes; the next rollback recognizes the earlier records (same IDs, kept timestamps) and exports again, now including the later writes. |
| During or after the record replacement | The complete old or new record; a repeated rollback returns the new one or publishes it. |

## Imported system state (DE44r)

A native tree the ordinary loop wrote records its system prompt as named
sections (`preamble`, `tools`, `rules`, `docs`, `addendum`,
`project_context`, `skills`, `cwd`, `resume`, and a run's own sections
such as `mcp_servers`) and its tool declarations as system messages. A
session migrated with extension or MCP tools continues with the ordinary
catalog's agent (DE44l), which plans its sections and tools before each
request against what the transcript shows (Pi `planSystemEntries`). The
agent's sections are the ordinary loop's: the stored template's prompt
split into those names (`ordinary_catalog.ordinary_sections`; a prompt
the ordinary loop did not compose is one `preamble`, as the ordinary
loop records it) and the `<mcp_servers>` section. So the agent adopts the
imported state:

- With the configuration the branch was written with, the first durable
  request after migration is the ordinary loop's request on the same tree
  (prompt, messages, system messages and declarations) and the agent
  writes no `pi.system` row, as the ordinary loop declares nothing then.
- A changed section (for example new project instructions) is patched
  by name, as the ordinary loop patches it; tools the branch lacks are
  declared, as the ordinary loop declares them.
- The seed proof of such a store takes the imported declarations as the
  authority (`legacy_seed.adopted_authority`): each must be a tool the
  bound catalog offers with the same declaration. One it does not refuses
  the stage (`imported_tools`, naming it, quoted and escaped): the agent
  never removes an imported declaration it did not authorize. An
  imported removal of a tool the catalog does not offer refuses the same
  way (DE44x): the agent's request hides it, the ordinary loop keeps it. A tool the
  branch declared and removed again may be any the catalog offers, as for
  the run.
- An open whose selection binds no extension or MCP tool still continues
  with the agent when the history holds imported system messages (also
  after an adopting run that wrote no `pi.system` row, or before the
  seed), so the agent removes the declarations the workspace no longer
  offers, as the ordinary loop does. That holds for an imported system
  message without sections as well (a compaction checkpoint's saved
  prompt, as in the DE41 fixture): the agent's first request is the
  ordinary loop's on the same tree, the imported prompt followed by the
  ordinary sections and the imported compaction summary.
- A fork or clone of such a store binds the agent its parent binds: its
  copied system messages count as the parent's imported ones, and its
  proof uses the parent's adopted authority, so the child sends the
  parent's request before the seed is written and after
  ([children](durable-session-selection.md#children-and-picker-edits-de44a2)).

Reverse after extension or MCP use exports the agent's `pi.system` rows
as native system messages where their entries stand, and the export
proof is unchanged: the ordinary request on the exported tree must equal
durable preparation of the same entries, system message positions
included, and every tool a system message declares or removes must be
one the store's current catalog offers (as declared). The agent's request
hides the declarations and removals of a tool the catalog does not offer
(`generation_agent.project_history`), while the native tree keeps them
and a provider with native tool changes sends them. So once a run has
bound a catalog without a tool the history declares (dropping the tool
from the workspace alone changes nothing until the next run) reverse
refuses, and it completes again after a run with the tool back; an
imported removal of a tool the catalog does not offer refuses the same
way.
On a branch with the ordinary system state the agent's rows are patches
after the imported leading system message, so the positions agree. On a
branch written before system messages the agent's first row is its
baseline, which Pi durable moves ahead of the conversation
(`leadWithSystem`); a native record cannot stand before the imported
history. Since DE44x no system message moves while the seed is in the
context: the ordinary loop on such a branch keeps its system message
where it inserted it (a later system message, `resolve_request_transcript`),
so the store does the same, the first row stays after the turn's prompt
and the export places it there. A provider without mid-conversation
system messages is sent the ordinary loop's request; one with them is
sent the row on the other side of the turn's prompt (limit 2). The
exported rows carry the ordinary section names, so the
ordinary loop continues the tree with the store's last request and
declares nothing new when its configuration is the same.

Tests: `tests/durable/test_migrated_system_state.py` (the ordinary SDK on
a copy of the tree is the oracle; a branch the ordinary loop wrote, a
changed project instruction file, an unoffered imported declaration and
its escaped name, a tool the branch removed and the catalog offers
again, tools removed from the workspace before the seed and after an
adopting run; reverse after extension and MCP calls, then the ordinary
loop on the exported tree; the refused reverse after the store's catalog
dropped the tools and the completed one after they came back; the
refused stage of an imported removal the agent's request would hide
(DE44x); Memory
and SQLite exports alike; SIGKILL before and after the stage publish and
before the activation's route rename leaves the tree selected, after
that rename the store; SIGKILL after the export rename or before the
reverse route rename leaves the store selected and a repeated reverse
completes; a clone of a store whose branch lacks a declaration the agent
adds, before and after the seed),
`test_session_children_history.py` (the DE41 tree's sectionless system
message and compaction summary without extension or MCP tools: the first
request is the ordinary loop's, and a clone sends it too, before and
after the seed), `test_adoption_rehearsal.py` (its migrated branch was
written before system messages; with extension and MCP tools it reverses
too since DE44x) and `test_system_state_edges.py` (DE44x: the agent's first
row on such a branch stays after the turn's prompt, the ordinary loop's
request without mid-conversation system messages; reverse after a plain
answer and after extension and MCP calls, then the ordinary loop on the
exported tree sends the store's last request with its anchors; Memory and
SQLite exports alike; SIGKILL after the export rename or before the
reverse route rename leaves the store selected and a repeated reverse
completes).

Limits (DE44r):

1. Where the agent's patch differs from the ordinary loop's: Pi's
   planner re-sends every section in order when a section is added before
   existing ones (the ordinary loop appends it, so its prompt then lists
   it last), and re-declares every tool when the desired order differs.
2. Placement: the agent's row follows the turn's user message, the
   ordinary loop's precedes it. A model that takes system messages in
   mid-conversation (`supportsMidConvoSystemMessages`) sees the update on
   the other side of that message; every other provider sends the same
   request.
3. Reverse once a run bound a catalog without a tool the history
   declares or removes refuses (the agent's request hides those). A
   branch written before system messages no longer refuses (DE44x). The check does
   not depend on the writer: a store a writer without an agent continued
   (the explicit SDK, which hides nothing) refuses too, since the
   ordinary routes continue it with the agent.

## Not yet available

Durable generation replaces imported tool
result images with the ordinary loop's placeholders per request, for a
model without image input or with `images.blockImages` set
([images](durable-generation.md#images-in-requests)); the seed proof uses
a model that takes images. Excluding older pipy binaries, which do not take the fence, is an
operating procedure: stop them before staging, validating, activating or
reversing.
