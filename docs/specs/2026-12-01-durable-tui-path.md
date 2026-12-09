# From a headless durable run to an opt-in TUI

The next interactive acceptance is a user returning after a tool call was
interrupted. The reopened transcript must place one result under the original
call, and the next typed prompt must start a distinct run in the same session.
The owner kept the TUI opt-in **after DE26 streaming**. This note was written
when only the headless single-run part could be exercised; since then
`pipy durable tui` (order 7, first slices) runs steps 1–4 of the
[process acceptance](#de42-process-acceptance). This proposal keeps
the Pi 1.5 pin and the milestone dependencies. [Owner decisions](../durable-plan.md#owner-decisions-and-scope) ·
[DE00–DE45 and milestones](2026-10-19-durable-execution-plan.md#milestone-d-native-adoption-migration-and-final-parity-gate)

## Where session state lives today

Paths below are relative to `src/pipy_harness/`.

| Path through the product | Reads, writes and recovery boundary |
| --- | --- |
| Ordinary terminal startup | `cli.py::_resolve_native_startup_session` calls `native/session_tree_commands.py::resolve_startup_session` for new, continue, resume picker, explicit ID/path and fork. `native/session_tree.py::NativeSessionTree.create` writes the header. The default file is `~/.local/state/pipy/native-sessions/--<encoded-cwd>--/<timestamp>_<id>.jsonl`. `--session-dir` or `PI_SESSION_DIR` can select another root. With persistence disabled the run can use an in-memory tree. |
| Ordinary turn and reopen | `native/coding/session.py::CodingSession.run` enters the REPL. `native/repl/wiring.py::_compose_product_session` connects `CodingProductSessionCoordinator` to the selected tree. Its callbacks load `tree.build_coding_context()`, record starting model/thinking settings and call `tree.append_message()`, or persist a compaction. `_append_entry` updates indices/leaf and `_write_entry` appends JSONL. `NativeSessionTree.open` rebuilds all branches, labels and name. The reopened leaf is the last stored entry, even if the user moved the in-memory cursor afterwards. Active history is a branch/compaction projection of that tree. |
| Other legacy writers | `native/repl/session_commands.py::SessionCommandEffects` switches, names, forks and clones trees. The startup and in-session pickers can rename/delete another session. RPC, synchronous SDK and extension writes must enter the same authority check. `product_api.py` opens under `CanonicalSessionLeaseRegistry.claim` with `strict=True`. The registry in `native/repl/session_transition.py` is process-local. Ordinary CLI open is permissive and can skip malformed records. |
| Durable admission and execution | `cli.py::main` dispatches the explicit `durable` family before ordinary tree resolution. `durable_cli.py::_execute` calls the factories in `durable_product_api.py`. Create commits a header bound to the exact store path and workspace with an ownerless conversation. `DurableProductSession.submit` commits one user entry, generation task and both initial pointers together. `resume` dispatches against that graph. Since DE18/DE19 an idle session admits the next input as a new run. `pipy durable tui` (`durable_tui.py`) drives the same factories from the terminal UI. |
| Durable store and readback | `native/durable/sqlite.py::open_sqlite_storage`, `ownership.py::PathOwner` and `session_core.py::Session` own storage, its lease and the commit line. Entries, tasks, documents, checkpoints and receipts persist in the caller's SQLite store. `open_durable_product_session` validates the existing store and `product_binding.header` without dispatch. `durable inspect` calls `durable_cli.inspect_metadata` for passive metadata. `observe_completed` returns the committed conversation view. `event_projection.py::CommittedEventProjection` adapts replacement snapshots to existing agent events and refuses ambiguous retry attribution; `native/ui/durable_transcript.py` feeds it to the TUI reducer and renderer (DE42). |

The summary-safe workflow archive (`pipy-session`, `PIPY_SESSION_DIR`) is
separate from both product stores. Raw tree content includes image blocks,
tool results and private prompts. Keep migration and its evidence local.
[Session tree](../session-tree.md) · [Archive policy](../session-storage.md) ·
[Durable product session](../durable-product-session.md) · [Headless CLI](../durable-headless.md)

## DE41 decision proposal

| Variant | Consequence for one migrated session |
| --- | --- |
| **Recommend an explicit copy, validate and activate into SQLite.** | Keep the stable logical session ID. A single routing record selects the active store and generation. SQLite owns subsequent history **and** execution. The original JSONL can be retained as a frozen pre-migration snapshot. This needs a writer fence shared by all entry points and a lossless representation for imported history. |
| Adopt the DE40 portable JSONL storage backend as the sole destination. | The same Session transactions, sidecars and commit markers must pass storage conformance and crash tests first. The ordinary append-only tree has a different format. This variant still needs historical import, identity mapping and an activation fence. |
| Mirror execution into SQLite and append the visible transcript to the old tree. | A kill between the two commits gives competing answers to whether an input or result exists. Replaying a second append can duplicate the result. A rebuildable, explicit export from the active authority is viable. Treating the mirror as a writable resume source violates DE41. |

**Fence before copy.** Route every writable open, create-by-ID, picker mutation,
resume, fork/import target and headless exact-path open through the ownership
decision. Hold a cross-process lease for the writer's lifetime. Migration
requires exclusive source and destination leases in a stable order and a
recheck of identity and routing under those leases. A cached picker result, a
second path spelling, or a stale handle cannot grant write authority. Until
legacy writers participate, require them to be stopped and exclude concurrent
incompatible binaries from migration. The existing per-tree RLock and
process-local SDK registry cannot enforce this protocol.

**Preserve the whole tree.** Strict-read the locked source. Retain the original
header/parentSession, every entry in append order, string IDs and parent links
on inactive branches, compaction cuts and system checkpoints, labels, custom
records, tool details/signatures and image bytes. Keep the legacy IDs addressable
beside durable numeric IDs. Imported tool exchanges are historical entries with
no runnable tasks, invented receipts, usage charges or pending effects.
Compare every branch and its projected context after a private round-trip
export, including header-only trees and older record shapes in version 1.
Retain the source fields that the typed reader omits, or refuse a lossy copy.
Unknown versions or an invalid tail refuse activation. The existing
`export_distribution.export_native_branch_to_jsonl` deliberately linearizes
and redacts the active branch. It cannot supply the migration copy.

**Activation and crash tests.** Stage at a private, versioned destination
whose *final path* is already the path bound in its header. Keep staged stores
ineligible for direct product open until selected. Flush the validated store,
then atomically replace and durably sync one routing record naming its
identity, path and source fingerprint. Publishing that record is the cut.
Resolve it under the same fences on each write admission.

| Kill/reopen cut | Expected winner and assertion |
| --- | --- |
| Before copy, during copy, or after validation before activation | The legacy tree is the sole writer. Staging is invisible to resume, picker and direct store opens. Retry can discard or reuse validated staging only after rechecking the source fingerprint. |
| During marker replacement or before its directory sync | After process death or power loss, recover the complete old or new record. Follow the selected writer only. A corrupt marker, missing selected target or identity mismatch refuses writes and reports recovery required. |
| After activation before acknowledgement or cleanup | Repeating migration returns the same binding. Opening the old identity resolves to the selected store or refuses; it cannot start a second tree. Kill after the first new commit and check its result survives repeated reopen. |
| Explicit rollback | Before any new commit, validate the frozen source, fence both sides and atomically reselect it. After new writes, rollback requires a validated reverse migration preserving those writes. Refuse when live tasks or state cannot be represented. Never reactivate a stale snapshot by deleting the marker. |

## Separately deliverable work

These are review boundaries. Preparation can proceed while DE16k–n and
DE17–DE19 are in flight. Shipping a parent slice still requires the
predecessors in the [execution plan](2026-10-19-durable-execution-plan.md).

| Order | Work and acceptance | Depends on |
| --- | --- | --- |
| 1 | **Pin the headless part of DE42.** At the real tool-effect cut, capture the committed conversation, owner generation, assistant entry, tool task and call ID. On active resume and a second profile-free reopen, match the single projected result in that round/slot to the stored receipt. Compare the independent effect count. | Existing DE12/DE13 process fixture only. Delivered with this note. |
| 2 | Build a strict, read-only DE41 import fixture with divergent branches, old compactions, custom records and images. Compare a staged round trip, including off-branch references. Inject truncation and version mismatch before testing any activation. | Legacy strict reader. Independent of 1 and scheduling. |
| 3 | Prepare DE22 replay cases against the ordinary turn kernel. Cover transformed success, error and interruption, thrown hook, replay before the consuming commit, and first-writer memo. Only run pure transforms in the fixture. Effectful callbacks need an explicit replay contract. | Existing `native/agent/turn.py::transform_tool_result` and generation kernel equivalence tests. Product hooks wait for DE20/DE21 and DE22. |
| 4 | Prepare DE25 admission vectors with zero/one remaining, multiple calls and reversed completion order. Compare shared call-order decisions with the ordinary kernel. For an unoffered call, pin Pi 1.5 U46: a flagged tool task retains its round slot and settles `tool_unavailable` without resolving the tool. Persist admission, policy/budget and slots atomically; reopen cannot spend twice. | Pure vectors are independent. Wiring needs DE18 submission policy, DE22–DE24 and migrations to `pi.tool` v3 and `pi.generation` v2. Controls, handoff and abort also need their scheduler/inbox contracts. |
| 5 | Prepare DE26 projection/reducer fixtures with a fake clock and replacement snapshots. Exercise coalesced partials, terminal replacement, slow readers, last stored progress on crash and exact usage settlement. A tentative paint cannot accept input or settle a tool. | Synthetic fixtures and existing S6 fact keys are available now. Real run/retry links require DE17–DE19; tool progress/flush requires DE25. Implement Pi 1.5 deferred-store boundaries at reader/deadline/close/unload; a crash may lose the unstored window. |
| 6 | Install and test the DE41 writer fence on every legacy path. Then add staging, validation, activation and guarded reverse migration in separate changes. Race an already-open writer, two migrators and a stale picker against every activation cut. | Fixture 2; activate only with the milestone C product capabilities and DE40 storage obligations met. Use the same Session authority for rendering, input and recovery. |
| 7 | Connect the DE42 opt-in startup/reopen to the existing session controller, reducer and terminal renderer. Build the transcript from a committed baseline and keyed updates, without feeding replay through `_persist_agent_message`. Project queue, retry, compaction and task state; disconnect releases the watcher and joins the owner. Pass the PTY exercise below. | DE26 committed streaming, DE41, durable submission/inbox and run links, cancellation and scoped recovery. |
| 8 | DE43 passes the same store between JSON/RPC, sync SDK, viewer and TUI. DE44 switches defaults after cross-mode acceptance. DE45 audits P01–P43 and measures group commit. | DE42 → DE43 → DE44 → DE45. The single tool-cut scenario covers one cell of DE42. |

**Order 3 prepared.** `tests/durable/test_transform_replay.py` runs the
ordinary transform over success, error and interruption receipts. Two memo
candidates contend in one task. Closing after evaluation and reopening SQLite
before the consuming commit makes the hook run again with the original
winner. A throwing pure hook propagates at the kernel boundary. Durable hook
composition and reporting remain DE22. An effectful hook needs an explicit
at-least-once contract or a separate task with its own replay policy.

**Order 4 prepared.** `tests/durable/test_round_admission_vectors.py` compares
zero and one remaining place and a mixed three-call round with the ordinary
kernel. Its fixture commits slots, pending tasks, the offer and the budget in
one SQLite Session transaction. It rolls back admission, reopens after a
successful admission and settles tasks in reverse order. The unoffered slot
and its task carry the flag through reopen. Only offered names reach the
fixture resolver. The U46 shapes follow Pi 1.5.0's
[round admission](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/src/harness/generation.ts#L1005-L1062)
and [tool dispatch](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/src/harness/tool.ts#L135-L158).
The budget is native policy. Production task migrations, controls and scheduling
remain DE25.

**Order 5 prepared.** `tests/durable/test_stream_projection_vectors.py` models
one existing `pi.live` document on an idle Session line with a manual clock.
A writing transaction that reads the document flushes its held value. A
watch read, an unrelated write or a transaction without writes leaves it held.
Deadline, close and unload also store it. Reopen loses the subsequent window.
Only a stored provider partial yields an aborted entry and usage on recovery.
Fast and slow fixture readers feed the ordinary UI reducer and S6 committed
fact projection. Terminal replacement removes tentative text and tool output.
Repeated delivery settles the two-turn usage once. Pi 1.5.0 pins these cuts in
[Session deferred commits](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/test/session-deferred-commits.test.ts)
and [Harness progress recovery](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/test/harness-deferred-progress.test.ts).
Product store batching, run/retry links and the opt-in TUI remain open.

**Order 5, Session part landed.** The native Session holds deferred commits
and stores them at the next reader, the deadline, unload and close; SQLite
SIGKILL cuts lose only the unstored window. Generation partials now stream
as throttled deferred commits, tested on real generation. Tool output
progress, U21 slot/attempt presentation and run links remain open. See
[deferred progress commits](../durable-deferred-progress.md). Coordinator
decisions (2026-12-01): a close whose scheduler executor a host cancels with
`cancel_futures` stays a documented limit, and a general "close never on the
loop" change is a separate later slice; U58 Tracker cost that grows with the
partial document is a separate later slice too.

**Order 7, transcript feed landed.** `native/ui/durable_transcript.py`
attaches a product session's `observe_completed` watch to the committed event
projection and feeds its events to the ordinary `RenderingAgentEventAdapter`
(reducer) and `TuiToolLoopRenderer`. The committed input entry draws the
prompt row; a failed run without a stopped answer adds its durable cause once.
A live run, a reopen of the same store and a following prompt each paint
every committed row once, on Memory and SQLite, and painting commits nothing
([tests](../../tests/durable/test_tui_transcript.py)). A refused projection
shape shows one notice and stops drawing. Tool rows still appear only with
their committed result (tool progress is DE25/DE26).

**Order 7, opt-in entry point landed.** `pipy durable tui` (`durable_tui.py`)
opens or creates one store, paints it through the transcript feed, resumes an
unfinished run once on reopen and runs each typed prompt as `submit` plus
`resume`; disconnect stops the watch and closes the product session. A
migrated store opens but keeps refusing input (`imported_history`): its
imported history is not a model context, and a first durable write would end
the guarded reverse migration. Coordinator decision (2026-12-02, owner
question from this slice): migrated stores keep refusing input; seeding the
imported history as model context and a reverse export of new durable
writes become their own later slices. **Seeding landed (2026-12-02):** the
first admission on a migrated store appends the imported branch as one
proven seed entry, so the TUI and the async/sync SDKs accept prompts there;
the request equals the ordinary loop's for the same tree, and a history
that cannot be seeded losslessly keeps refusing with its reason
([seeding](../durable-legacy-migration.md#seeding-the-imported-history)).
The reverse export after new writes stays open. Steps 1–4 of the process acceptance below pass on
macOS in `tests/durable/test_tui_process.py` (Linux not run yet); step 5
runs its stored-stream and retry-after-B cases (below); a subagent call's
running row is DE42t (below; the product does not install the extension),
abort, picker and tree/fork parts stay open, as do busy input, compaction and
queue projection, which the durable side does not provide yet.
[Opt-in durable TUI](../durable-tui.md)

**Order 7, step 5 where the durable side supports it.**
`tests/durable/test_tui_step5.py` adds two PTY cases. Retry after B (DE19c):
A fails, B answers, the operator authorizes A's retry; a reopened TUI names
the waiting retry's task for the headless selected resume and admits no
prompt; after that resume a reopen paints A's retry answer once, linked to
A's run, and runs nothing. Stored-stream boundary (DE26): SIGKILL after the
deferred partial was stored; the reopen converts it into one aborted answer
and paints the reissued answer once. Still open, each waiting for a durable
capability: abort (no product abort over DE16l/DE19d), a subagent tool call
(DE31), the picker (stores open by exact path, no durable catalog) and
tree/fork (DE28/DE30); Linux is not run yet.

**Order 7, DE42t: running tool rows (implemented).** The durable TUI
shows a running tool round as Pi's TUI does, built on DE43f2's derived
slots (`CompletedSnapshot.tools` / `nested_tools`); no new stored
document, no change to scheduler, session or tool commits.
Decisions (Pi reference: coding-agent `ToolExecutionComponent`, durable
`harness/live.ts` and example 21 at the pin):

1. **Live projection for both TUI feeds.** `attach_transcript` (writer)
   and `viewer_feed` (read-only TUI) build the committed event projection
   with `live=True`, as the RPC writer does. Starts (`tool:<task>`) and
   nested starts/ends stay keyed facts, so a reopen paints a call that was
   running exactly once from its stored slot; progress updates are not
   facts and show the current state once per change.
2. **Progress replaces.** Pi's partial result replaces the previous one;
   the durable update is the call's whole committed output so far, so the
   sink replaces the running row's output (`TranscriptComponent.replace_tool_output`)
   instead of the ordinary reducer's append (which stays unchanged for the
   ordinary loop). A replay-safe rerun after a reopen starts with empty
   progress and replaces the stored output in the same row. The row's
   renderer draws the output as for a live call (a `bash` output window,
   other tools' text); output shows at the throttled deferred progress
   commit, not per chunk.
3. **One live row.** The ordinary transcript has a single pending row and
   the projection settles results in call order, so in a parallel round
   the sink keeps later calls' starts, nested events and latest progress
   and makes the next call's row live when the earlier call's result is
   drawn (Pi shows all rows of a parallel round at once; the order of
   results under their calls is the same).
4. **Nested calls** are drawn by the ordinary reducer and renderer: under a
   running `codemode` row (unfinished, then ok/error/cancelled), kept with
   the result. Nested calls of other callers, and nested progress, have no
   place in the ordinary row and are not drawn (RPC and the SDK view carry
   them).
5. **Subagent call.** Pi example 21: a UI finds the child through the
   running call's details. A running row whose details carry an integer
   `conversationId` shows `Subagent conversation <id>` after its output.
   The child's own transcript under the call is not drawn: the product
   does not install the subagent extension (DE31e decision 53) and the
   product view has no child conversation.
6. **No `Elapsed`.** A running `bash` row has no ticking time: the slot
   carries no start time, and a reopen cannot know it. The result row's
   `Took` comes from the result as before.
7. **Defaults unchanged.** Plain `pipy`, the ordinary TUI's reducer and
   the other durable modes are untouched; the new transcript verb is used
   only by the durable sink.

Acceptance (`tests/durable/test_tui_running_tools.py`, Memory and SQLite
except the PTY case): a running call's pending row with its committed
output, unchanged on a repeated state, replaced by the next progress and
committed once with its result; a fresh feed over the running state (a
reopen's baseline) paints the row once and the result once; a parallel
round draws both rows in call order with their own results (today's
scheduler left the fixture's second call pending while the first ran, so
its running slot is synthetic; a sink case also feeds two running calls
directly: the waiting row becomes live with its latest output); a `codemode`
call's nested call (unfinished, ok, kept with the result); a subagent
call's row names its child; the writer feed's watch paints the row from
the progress commit alone; a finished round replays as before. PTY:
SIGKILL of `pipy durable tui` while a slow replay-safe tool runs (its
output on screen, no result), one reopen paints the stored running row,
reruns the call in the same row and ends with one row, one result and one
answer (two invocations, no JSONL tree). Without the change 14 of the 16
cases fail (the two finished-round cases pass).
Review (`claude-review-loop`, Opus 5.5, effort high, baseline `f986abd9`):
round 1 CLEAN, no findings; the loop converged.

**Order 7, DE42u: the open items cut into slices.** The
[follow-up spec](2026-12-09-durable-de42-followups.md) says for each "Not
yet" item whether its capability exists and cuts the doable ones into
DE42u1–u7. DE42u1 landed: `/fork` and `/clone`, and forked stores painted
with their inherited history as restored rows (PTY case in
`tests/durable/test_tui_forks.py`).

**Order 8, first slice landed.** The synchronous durable SDK (DE43a)
serves the same store as the async SDK and the TUI; a SIGKILL during an
unsafe tool call in one mode is finished in the other with one result.
RPC, viewer, host commit and the cross-mode process acceptance:
[DE43 work orders](2026-12-02-durable-de43-slices.md).

[Turn kernel and committed event projection](../durable-loop-integration-design.md) ·
[Release 1.5 bridge](2026-11-03-durable-release-1.5-bridge.md)

### Preparation delivered for orders 2 and 6

Order 2 exercises a private SQLite fixture over synthetic pipy v1 records.
It reopens the staged rows in append order, looks up an inactive extension
record by its string ID, compares the exported bytes and replays both native
context projections at every entry. The fixture also covers a header alone,
a label pointing across branches, a pre-checkpoint compaction, a system
checkpoint and a signed tool result with an image. Invalid ancestry, a
truncated tail, a missing final newline or a newer version refuses the stage.
Its two history tables have no product binding or execution state.
[Fixture and negative controls](../../tests/durable/test_legacy_import_fixture.py)

Order 6 has the legacy writer interlock. Compatible writers share a logical-ID
lease for the lifetime of their tree. An exclusive claimant must wait for all
of them to close or exit and excludes later writable opens, including aliases
and new destinations with that ID. A picker mutation checks the displayed ID.
Deletion and export replacement are refused while a writer has that exact
file open (a per-file `flock` next to the identity lease). An append checks the backing inode under the catalog
directory lock; a removed or replaced file fails it. A new session file is
written privately and published without replacing any name, so a failed
create never deletes another process's file. Filesystems with neither hard
links nor a no-replace rename create it in place and keep a narrow
foreign-rename race in that cleanup. A passive strict open
takes no writer lease. The lock directory lives under the account home, so
`HOME`/`TMPDIR` overrides and tmp cleaners cannot split the lease. Pi 1.5.0 describes one process per store
and an optional read-only harness. The cooperating JSONL fence is specific to
pipy. [Writer tests](../../tests/durable/test_legacy_writer_fence.py) ·
[Pi 1.5.0 storage contract](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/README.md#storage)

Staging has landed: under the exclusive fence the strict source bytes are
copied into a private store bound to its final path, which then gets that
name by a no-replace rename. Product open refuses it. An existing
destination is never opened, removed or replaced. Validation rereads the
fenced source and compares it byte for byte and entry by entry, then
every branch with both context projections.
[Native session migration](../durable-legacy-migration.md)
Activation publishes one routing record per session ID under the
exclusive fence while it owns the stage; every shared legacy lease checks
it, and the selected store opens without admission until DE42. An open
writer, a second migrator and a stale picker race every activation cut in
SIGKILL tests. Guarded reverse migration reselects the frozen tree with
the next record generation while the store has committed nothing since
activation, under the same races and cuts; a native route then admits only
its own file. Since 2026-12-02 the first admission seeds the imported history
as the model context; a reverse export of new durable writes remains
open; older binaries must be stopped by procedure. The
ordinary TUI continues to use the JSONL tree. Its opt-in waits for DE26.

## DE42 process acceptance

From the checkout, run the two existing legs separately. The first sends
SIGKILL to a real headless product process after an unsafe tool writes its
effect. The second supplies an in-memory `ResumeContext` and drives the
ordinary terminal through its resume banner, subsequent prompts and compaction
at two sizes. Only the headless leg reopens an on-disk session.

```sh
uv run pytest -q 'tests/durable/test_cli_process.py::test_actual_cli_hard_kill_reopen_recovery_and_reuse[effect]'
uv run pytest -q tests/test_native_resume_compact_pty.py
```

For the combined DE42 case, run the following sequence in a POSIX pytest
process test on Linux and macOS. The entry point is `pipy durable tui`
(`tests/durable/test_tui_process.py` runs steps 1–4).

1. Give each test its own workspace, HOME, config, theme, sessions root,
   SQLite store and effects database. Set `PIPY_NATIVE_SESSIONS_ROOT` to a
   private state root (the default tree location appends `native-sessions`).
   Use the real child/PTY pattern in
   `tests/test_native_project_trust_tui_pty.py`, or a private tmux pane as in
   `scripts/tmux_tui_input_verify.sh`. Bind the fake wire and counted tool
   from `tests/durable/tool_support.py` at the provider/tool boundary. Give
   the effect barrier a separate pipe so terminal input cannot release it.
2. Start the TUI. Wait for the prompt followed by bracketed-paste readiness
   using `tests/pty_sync.py::wait_for_fd_input_ready_after`. Type prompt A.
   Wait for the tool's barrier after its independent effect commits and before
   its receipt commits. Kill only the TUI child with SIGKILL and reap it.
   Before active resume, read A's *stored* submission/run link and the IDs
   in work item 1 from the stopped store. A timeout, an orderly exit or an
   unreached barrier fails the case.
3. Reopen the exact session in a fresh PTY/process with the original profile.
   Check its persisted conversation/run and the original tool task. Drive
   the supported resume action. For this interrupted unsafe tool expect one
   uncertain error receipt; the independent invocation and effect counts for
   its key must both stay at one. Use the assistant entry and its ordered call
   slot to locate the result. Verify one logical result row under A in the
   reconstructed transcript and rendered scrollback. Compare screen cells or
   final scrollback, since raw repaint bytes can repeat text.
4. After the recovered answer and a fresh input-ready acknowledgement, type a
   unique prompt B. Have the fake wire answer B with a distinct marker. Require
   one newly accepted submission and run linked to B in the same conversation,
   the visible answer and ready editor, and A's result still attached only to A.
   Verify no writable legacy tree for that identity. Repeat reopen, verify both
   rows and effect counts, then send EOF, wait for exit and verify terminal
   mode restoration on clean disconnect. Close PTYs and reap all children.
5. For full DE42 (stored-stream boundary and retry after B run in
   `tests/durable/test_tui_step5.py`), repeat at a stored-stream boundary and in a subagent tool
   call. Check retry of A after B against the durable run link, plus abort,
   picker and tree/fork behavior. Use timeouts only as failure bounds. Store
   synthetic screen/ID evidence under the test temp root.

### DE41 follow-ups after staging review (2026-12-02)

Decided: the JSONL tree stays frozen in place after activation; input on a
migrated store waits for DE42; reverse migration after new durable writes needs
a JSONL export and is a later slice. Seeding the imported history as the model
context landed (2026-12-02); reverse migration after new writes is still
refused ("new writes") until that export exists. The reverse export landed
(2026-12-02): rollback after new writes appends the store's plain message
entries to the frozen bytes, proves the ordinary request equal to the
durable one, replaces the tree in one rename and reselects it; live tasks,
queued input and entries without a native form refuse with a named reason
([reverse export](../durable-legacy-migration.md#reverse-export-after-new-writes)). The three review suggestions are done
(2026-12-02): listing the routes repairs an owner-inaccessible `routes/`
directory first, so ordinary durable create/open no longer refuse with
`recovery_required` for it; reverse migration always syncs the tree's own
directory and above it skips ancestors pipy cannot have created unsynced
(traversal-only ones it cannot write either), as activation does; and a
reverse-migrated tree can be deleted again through the normal delete path,
while a copy with the same ID still refuses with "another tree" and an
export never replaces the selected tree.
