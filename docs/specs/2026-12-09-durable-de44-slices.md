# DE44 — make native sessions durable by default

**Work order, 2026-12-09, based on pipy `aa4faec2`.** After DE43, an
ordinary persistent start should create one SQLite product store. A later
TUI, RPC, SDK or headless open should resume the same identity and run.
The last slice changes the default. The earlier ones qualify the ordinary
entry points with the new policy selected. P41 and P42 need the actual
default run and the DE45 audit. [Campaign plan](2026-10-19-durable-execution-plan.md#milestone-d--native-adoption-migration-and-final-parity-gate)
· [Owner decisions](../durable-plan.md#owner-decisions-and-scope)

## Starting point

| Entry point | Available at this revision | Work blocking the switch |
| --- | --- | --- |
| Interactive `pipy` | Ordinary reducer, synchronous coding loop and native JSONL tree. Explicit `pipy durable tui --store` has committed rows, tool progress, partial recovery, manual compact and a read-only viewer. | Picker and ordinary session controls, displaying the imported branch and streamed answer updates, busy input, interrupt and config. DE30 provides product tree/fork/clone/reset already. Wiring the TUI and preserving native branch selection are separate obligations. An authorized historical retry currently directs the user to the headless nonce command. |
| `--mode rpc` | Ordinary server uses the tree. Explicit `durable rpc` implements framing, keyed committed events, bash records, compact and viewer access. | Prompt images, commands, queue admission, abort/retry, settings, session navigation and event compatibility. The durable busy methods still refuse, even where an internal scheduler operation exists. An RPC bash record is display-only and a disconnected shell is never automatically relaunched. |
| Python | `create_product_session` returns the synchronous coding lifetime with an injected provider, ephemeral without a tree. `open_product_session` strictly opens an exact tree. Explicit async durable and sync durable create/open factories take a store path. Host commit, tree, fork and manual compact already work there. | Preserve the ordinary facade's blocking result/snapshot, events, command dispatch, hook and settings contracts and injection paths. `steer`, `follow_up`, `abort`, `inject` and `configure` still refuse in `durable_product_api.py`. |
| Headless print, stdin and `--mode json` | Ordinary modes use the native loop. `durable start/resume/inspect` already separate explicit path creation, exact reopen and passive inspection. A profiled writer binds trusted extension and MCP tools. | Ordinary settings/profile and tool selection, CLI input validation and output/exit contracts. The explicit durable host does not install extensions' commands, providers, hooks and UI with their tools. Opt-in tool search, coding tools, subagents and the DE35 codemode foundation do not by themselves establish product compatibility. |

See the [TUI contract](../durable-tui.md), [RPC command table](../durable-rpc.md),
[headless recovery](../durable-headless.md), [ordinary SDK](../sdk.md) and
[DE43 work orders](2026-12-02-durable-de43-slices.md). Resolve dated status
notes against the product method and its call site. For example, DE41 already
seeds an admissible import on first input and can reverse-export after writes.
The imported rows still need a user-visible history. [Migration contract](../durable-legacy-migration.md)

## Design decisions

1. **One selector before host construction.** Reuse the ordinary argument,
   workspace, trust, settings and resource resolution. Resolve *new*, *open*,
   *fork*, *ephemeral* or *view* before constructing an executor. Bind exactly
   one product Session and scheduler per writer. Feed committed projections
   into existing sinks. Replaying a row must never call ordinary persistence.
   This keeps an old append callback or a second queue from claiming the run.
2. **SQLite for new disk sessions, Memory for ephemeral durable sessions.**
   Preserve the native workspace bucket and custom session root. Give new
   stores a safe, stable outer session ID and an exclusive SQLite filename
   there; a fork conversation ID inside one store cannot serve as its public
   file identity. Use the existing selector and directory/identity claims.
   Check both file kinds under the claim when reserving an ID. Older explicit
   path-bound durable stores remain openable by exact path. Discover by
   private header/metadata and validate again under the writer lease. Picker
   listings can be rebuilt; they confer no write authority. DE40 portable
   JSONL is a different durable backend from the legacy native tree.
3. **One operator switch.** Proposed environment setting
   `PIPY_DURABLE_DEFAULT=0|1`, read once at ordinary construction. With the
   variable absent use the released default (0 before slice h, 1 after).
   Refuse other values before opening files. Value 0 creates new ordinary
   sessions with the old executor, including newly created ephemeral ones.
   Explicit durable commands and existing durable identities still open
   durably. Existing JSONL identities open only by deliberate selection or
   the legacy policy. No hot transition of an open lifetime. This makes
   incident rollback possible without fabricating a compatible tree.
4. **Prefer an existing binding to any creation policy.** An exact path/ID,
   including a migrated source, follows its validated route. For a known
   frozen source, open the selected SQLite store. A route selecting JSONL
   requires the selected tree. A missing, foreign, corrupt, stale or busy
   target refuses and identifies the recovery action. Never recreate it,
   silently retry in the other executor or adopt a same-ID copy. A
   legacy-only latest match under the durable policy stops with a choice
   of explicit legacy reopen or migration. Do not silently skip that session
   to select an older one. An explicitly injected native tree requests the
   legacy writer and obeys the DE41 fence. These rules protect existing data.
5. **Compatibility is measured at the caller.** Keep CLI grammar, SDK
   provider injection, synchronous lifetimes, public results, settings,
   ordinary tool names and supported extension behavior. Bind requested
   extensions through the registry with their actual visibility, revision and
   replay policy. Refuse an unsupported capability before admission or
   effects with its name and a supported next action. An ordinary supported
   workflow with only a refusal blocks the flip. Keep explicit store commands
   for inspection, viewer and authorized recovery. Remove temporary duplicate
   dispatch when ordinary adapters are connected. No compatibility alias is
   needed for internal bridges.
6. **Pi differences.** Pi 1.5.0 supplies Session, Harness and the storage
   semantics. The pinned release has no native pipy TUI, RPC, Python facade
   or pipy legacy tree. Their public compatibility oracle is ordinary pipy
   on the same fixtures. There is one local writer, private full-content
   storage, a passive viewer and a separate metadata-first workflow archive.
   External tools and remote billing retain their documented uncertainty.
   Keep the ordinary executor's bounded output window for its actual users.
   [Bridge to the TUI](2026-12-01-durable-tui-path.md)

## Work orders and acceptance

Each letter is one worker run. If a capability named below is missing, its
owning DE slice delivers it and its crash tests first. The adapters here
must not grow private versions of those capabilities. Use Memory for fast
state comparisons and SQLite for fresh-process evidence. Every SIGKILL cut
uses a child that signals the exact boundary then blocks until the parent
kills and reaps it. Bound every wait. Reopen twice with independent owners,
compare store identity, run/submission/entry/call keys, final outcomes and
a separate fixture count of real provider calls, tool invocations and effects.

| Order | Output | Depends on |
| --- | --- | --- |
| DE44a | Shared selection and guarded new-store discovery | DE11/12 path owner, DE41 identity/route fences. Can prepare before DE36–40 close. |
| DE44b | User-invoked legacy migration and reversal | a, DE41 staging, validation, activation, seed and reverse export. DE40 required for the milestone gate, independent of the SQLite migration algorithm. |
| DE44c | Ordinary SDK construction and ephemeral execution | a, DE43a/e and product controls. Full extension/codemode acceptance waits for DE36 replay, DE37 store/output and DE38 models/installation. |
| DE44d | Print, pipe and ordinary JSON | a, product binding from c, DE12 and DE26; same DE36–38 gate for enabled profiles. |
| DE44e | Ordinary RPC dispatch | a, c, completed DE43b–g including busy controls and viewer, DE39 reports. |
| DE44f | Plain TUI and picker | a–c, completed DE42 PTY/controls and DE43 projection. Includes the DE41 imported-history presentation. |
| DE44g | Cross-mode adoption rehearsal | a–f, DE36–40 including privacy/telemetry and storage conformance, DE41–43 complete. |
| DE44h | Change the unset default and publish usage | g and green pre-switch campaign evidence. DE45 audits h on the integrated revision. |

**DE44a — selection.** Run the ordinary selector table with both values of
the switch and with it unset. Cover `-c` (new only if none), `-r` (TTY picker
or non-TTY latest), `--session` path or prefix, `--session-id` exact
open/create, `--fork`, `--name`, `--session-dir`, `--no-session`, option
conflicts and foreign-workspace confirmation. Both kinds participate in
latest/prefix lookup; reject ambiguity and preserve ordinary ordering.
Avoid opening a writer to list or preview a session. Race duplicate creates,
rename/delete, symlink/path aliases, a stale picker choice and a lost create
acknowledgement. Empty bound store after a cut is reopenable with zero inputs.
Never list a stage as a session or make another identity at a reserved path.

*Routed identities.* Discovery resolves DE41 route records before any
ambiguity check or latest choice: one migrated identity is one candidate,
listed in the frozen source's bucket, with the routed kind and target,
wherever the SQLite destination lives. The frozen JSONL and its store are
never two candidates, and an out-of-bucket destination is not listed on
its own. Decision (simplified after review rounds 5–7): SQLite recency
never comes from database or WAL file times, which checkpoints and
passive opens can move or leave unchanged. It comes from one private,
owner-only activity marker beside the store's writer lock state. The
marker holds the store identity, the route generation it was written
under (none for a born-durable store) and a wall-clock time, and is
replaced atomically by write and rename; the file and its directory entry
are synced before the writer admits its first input and before it
releases the lease. If the acquisition write, rename or sync fails, the
open refuses before any admission and releases ownership. If it fails at
close, the close reports it as a diagnostic and still performs its
existing cleanup and lease release. A failure before the rename leaves
the previous marker in force. A failure after the rename (directory sync)
leaves the new marker visible and it ranks the session; a later power
loss may revert it to the previous marker. Both are times of real use by
this identity, so either rank is accepted. Exactly three holders write it,
each while holding the store's exclusive writer lease or activation
fence: activation, after it publishes the route; the product writer,
after product validation at acquisition and before its first admission;
and the product writer at close, before the lease is released. Discovery
uses a marker only when its identity and generation match the current
binding and route. Otherwise a routed candidate ranks by its current route
record's modification time, which only activation and reverse write. An
unrouted store without a valid marker is either a create cut before its
first acquisition (zero inputs) or a copy restored without its marker. It
ranks oldest, stays listed and reopenable by ID, prefix, path and picker,
and its next writer open records a marker. Decision: a restore is a
deliberate operator action, so a restored store regaining its rank on
first resume is acceptable; DE44h's storage docs tell backups to copy the
marker with the database and WAL. A JSONL candidate ranks by its file modification time as
today. Discovery, preview, the viewer and `pipy durable inspect` never
write the marker or the route, so they cannot change the order. The marker
is never a candidate and confers no write authority. After `reverse` the JSONL is selected
again; the retained store is reachable by exact path only for passive
inspection and the viewer, and an exact-path writer open still refuses
with DE41's `staged_import`. A damaged route is one candidate that refuses
with the recovery action. Test activation and reversal with an in-bucket
and an out-of-bucket destination, by ID, prefix, `-c`, `-r` and the
picker, including another session whose last activity falls between
activation and a later SQLite write, and a migration activated before this
slice that already has writes (ranked by its route record until its
first writer open, then by its marker). Discover a new migration right
after route publication and before any product open, and a reactivation
after reverse cut between route publication and marker replacement (the
stale-generation marker is ignored). Give a competing session activity
between the tested session's acquisition and close, and verify that the
close moves the tested session ahead in `-c` and non-interactive `-r`.
Cut a writer after its acquisition marker, and after its release marker
but before unlock, and check which marker survived before a successor
writes its own; the earlier holder never replaces a successor's marker.
Cut a create before its first acquisition, then run `pipy durable
inspect`: the empty store stays oldest. With an injected recording
file-operations seam, assert the order write, file sync, rename,
directory sync happens before the first admission and before a normal
lease release, and inject a failure at each step at acquisition and at
close. Assert the surviving marker and the `-c` choice for each: the
previous marker for failures before the rename, the new one after it, and
no admission after any acquisition failure. Restore a populated store
without its marker: it is listed, ranks oldest, and ranks by its new
marker after one open and close. Run `pipy durable inspect` and
the viewer against an older routed session that still has committed WAL
frames, and verify the order is unchanged.

*New sessions from an existing one.* Every ordinary child creation keeps
its native contract: startup `--fork`, a confirmed foreign-workspace copy,
TUI `/fork` and `/clone`, RPC `fork` and `clone`, and the ordinary
synchronous `ProductSession.fork()`/`clone()`. Each of these creates a
fresh outer identity and file in the native child directory and moves the
lifetime to the child; the source's logical state stays unchanged (see the
cuts below). None of them uses the DE30 in-store `fork`/`clone`, which
rebinds the source store. DE44 adds no ordinary async facade; the explicit
`DurableProductSession` keeps that published in-store contract.
Decision: the child's kind follows the source. A JSONL source yields a
JSONL child under switch 0 and a born-durable SQLite child under switch 1.
A SQLite source always yields a SQLite child (no JSONL is fabricated).
DE41 staging is not reused for children: it needs the whole tree, an
exclusive source fence and activation. DE44a instead delivers one shared
child builder: it takes the selected root-to-leaf branch from the guarded
active writer (or, for an unopened source, a passive snapshot validated
like a DE41 stage), maps IDs as the native fork does, and publishes a new
store whose header binds its own identity and records the source only as
provenance, with no route. Cuts: before and after the child's publish and
after a lost acknowledgement. The child is either absent or a playable
store with zero inputs under its own identity. A JSONL source and any
route record stay byte-identical. A SQLite source may change bytes only
through checkpointing when its writer is released; its commit sequence,
binding, branch, head and run stay unchanged. Both identities reopen
independently in fresh processes. DE44c, e and f call this builder from their adapters.

**DE44b — migration controls.** Expose explicit `pipy durable migrate`
actions `stage`, `validate`, `activate` and `reverse` for one source,
workspace and destination. Use existing DE41 calls under their existing
locks. Stage takes the execution profile. Show the identity, selected store
kind, generation and fixed refusal reason. Keep private bytes out of output.
Stop binaries predating route checks before the operation. Validate branch
ends, labels, compactions, images, IDs, header and fingerprint, then
revalidate under the activation fence. Keep the frozen original. Prove the
first request against the ordinary one, and admit its seed and input once
in the same commit. A failed seed proof allows inspection and reverse.
Exercise concurrent native writer, stale picker and second migrator. Cut at
stage publish, both sides of route rename, both sides of first admission
and between reverse-export rename and reverse-route publish. Repeat each
command after lost ack using the existing DE41 idempotence/refusal contract.
Before writes, reverse selects the verified original. After writes it
requires DE41's verified export, including any writes since an interrupted
export; live work, an extra conversation, host state or unrepresentable
entries keep SQLite selected. Preserve the store and explain the refusal.
A born-durable store has no frozen source and stays reachable with switch 0.

**DE44c — SDK.** Route public factories through the selector. Preserve
`create_product_session(workspace=..., provider=...)` as disk-free,
and preserve the strict semantics of exact `open_product_session`. Exercise
tree injection, explicit disk reopen, injected tools/provider, settings,
resources, observer and diagnostic sinks, two submissions, immutable
snapshots, close/error and lease release. Compare provider request fields
and return/event types with ordinary contracts. With a disk-backed writer,
kill after admission before returning to the caller, then after an unsafe
effect before its receipt. Reopen via the other SDK style, recover by the
committed key and verify one uncertain result and one invocation. Memory
only guarantees the lifetime of the process.

**DE44d — headless.** Use the ordinary print/stdin parser and JSON event
writer on the shared product. Check UTF-8/multiline and image inputs,
empty/invalid input, final stdout versus diagnostic stderr, event order,
exit status, terminal credential-free reopen, active profile mismatch and
offline test injection. Run print and JSON as different processes. SIGKILL
before/after input admission, after a stored provider receipt and after the
final store commit before output. Before admission there is no accepted
input; after it, resume the original run. A receipt prevents another provider
call. Missing stdout after commit can be reconstructed from committed state.
A kill before the provider receipt uses DE17's retry policy and records any
second request and its possible billing.

**DE44e — RPC.** Use the DE43 adapter on ordinary `--mode rpc`. Preserve
all supported ordinary commands and framing, echo IDs and errors, and add
stable durable keys to committed events. Test busy steer/follow-up, abort,
abort-retry, model/thinking and queue settings, compaction, tree/fork,
prompt images, extension commands and recorded shell output. Check a viewer
beside a live writer refuses writes. Kill after prompt commit before reply,
during an active tool, and on both sides of a busy-control commit. Reconnect
and resend a keyed prompt; the same submission settles once, observed keys
deduplicate, and state reflects exactly the stored control. A transport ID
without a durable dedupe contract cannot imply exactly-once execution.

**DE44f — TUI.** Use the ordinary controller/reducer and DE42 committed
baseline plus updates. Verify interactive selection and name, prompt/queue,
Esc versus disconnect, config hotkeys, compact, fork/tree, reload, child
inspection and recovery notices against ordinary product behavior. A migrated
session shows its selected branch including the imported prefix once. Kill a
real PTY client on Linux and macOS at a stored partial, after an unsafe tool
effect and with a subagent active. Reopen on the same session and verify
the surviving partial, child ownership, one result under its call and a usable
next prompt. Test terminal restoration on graceful exit or interrupt and
a fresh terminal on restart. Isolate HOME, theme, config and store.

**DE44g — rehearsal.** With the ordinary policy explicitly set to 1, run
the DE43g handover both ways, adding print/JSON as a producer and consumer.
Start with a legacy migration and repeat with a fresh store. Include a
second competing writer, a simultaneous passive viewer, a delayed/held
run and a completed reopen. Check all modes see the same keys, messages,
usage, queue and branches. Exercise the kill switch in a fresh process
mid-recovery and after reverse; prove exact binding and real call counts.
Check private DB/WAL, attachments, spill, export and deletion with a
sentinel absent from workflow records and telemetry. Capture offline wire
evidence for each supported family and one supported live stream, kill,
resume, tool, retry and cancel before promotion. Preserve only summary-safe
receipts. Missing live evidence blocks h. [Required evidence](2026-10-19-durable-execution-plan.md#provider-privacy-and-operational-evidence)

**DE44h — switch.** Change the one unset policy value. Repeat the selector
matrix and g's public smoke/crash paths with the variable absent, plus a
switch-0 new session and exact reopen of a switch-1 session. Record the
tested revision, pinned comparison, ordinary compatibility and independent
review. Update README, quickstart, session storage/tree, migration, SDK,
CLI/TUI/JSON/RPC, architecture and Unreleased with concrete start, reopen
and rollback examples. Report any remaining required refusal to its owning
slice before enabling the default. The final audit consumes the released
entry-point evidence; this change alone closes no parity row.
