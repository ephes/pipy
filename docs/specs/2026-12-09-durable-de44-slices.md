# DE44 — make native sessions durable by default

**Work order, 2026-12-09, based on pipy `aa4faec2`.** After DE43, an
ordinary persistent start should create one SQLite product store. A later
TUI, RPC, SDK or headless open should resume the same identity and run.
The last slice changes the default. The earlier ones qualify the ordinary
entry points with the new policy selected. P41 and P42 need the actual
default run and the DE45 audit. [Campaign plan](2026-10-19-durable-execution-plan.md#milestone-d-native-adoption-migration-and-final-parity-gate)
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
| DE44i | Built-in model tools on the ordinary entry points, with the ordinary loop's tool budget and malformed-call stop stored per session | c–g. Lifts the "no model tools" blocker of h. |
| DE44j | Imported legacy history on every ordinary view | f (DE41 seed, `imported_history()`), g's rehearsal. Found by g (limit 2); blocks h. |
| DE44k | Migrated sessions get the ordinary tool stops | b (stage, activation, reverse), i (`pipy.tool-stops`), g's rehearsal. Found by i (limit 4); blocks h. |
| DE44l | Extension, MCP and tool selections on the ordinary entry points | i, k, DE24e2c host adapters, DE34d tool search, g's rehearsal. Lifts i limit 2 and k limit 2 (blockers of h). |
| DE44m | Settings and resources on the ordinary entry points: each start's system prompt and tool budget stored at the open boundary, commands, `--api-key`, RPC startup resolution | l, DE43c5 template bindings, g's rehearsal. Lifts DE44c limit 6 except file references and `input_runtime` (blockers of h). |
| DE44n | RPC image attachments on the ordinary durable route: stored as Pi stores them, sent as the ordinary loop sends a turn's images, recovered once, under the ordinary image limits | e, m, DE37 image blocks, DE39 privacy. Lifts DE44e limit 5 (a blocker of h). |
| DE44o | Stored user images in every request history, as Pi sends them, on every provider wire, with Pi's placeholders for blocked images and models without image input; replaces DE44n's run-input matching | n. Lifts DE44n limits 1, 2, 7, 8 and 9. |
| DE44p | Catalog drift on the ordinary durable routes: another tool selection, a missing or changed MCP server, a changed extension declaration and code mode or `tool_search` coming and going take effect at the next run boundary, as Pi durable takes the current tools at each prepare; a recovered run keeps its catalog | l, m, DE43c5 template bindings, DE13e changed-catalog recovery. Lifts DE44l limit 1 (a blocker of h). |
| DE44q | Children of every ordinary history (tool calls, compaction, labels, a migrated store, extension and MCP tools) and RPC `get_tree`/`get_entries` on the ordinary durable route | a2, e, l, DE41 seed. Lifts the DE44h blocker "children of sessions … and RPC `get_tree`" (DE44a2, DE44e limit 3, DE44l limit 2). |
| DE44r | Imported system state on the ordinary durable routes: a migrated branch with the ordinary loop's prompt sections and tool declarations stages with extension and MCP tools and the agent adopts them; reverse after extension or MCP use exports the agent's system rows | b, l, p, DE41 seed and reverse export. Lifts DE44l limits 3 and 7 (blockers of h). |
| DE44s | Busy input and streaming in the ordinary durable terminal: Enter and Alt+Enter queue a steer or follow-up through the product's busy admission (the ordinary RPC's), shown as the ordinary queue; Alt+Up and Escape take the queue back into the editor; the run's streamed partial is drawn live and replaced by the committed rows | e, f, DE43b–g busy controls, DE26 partials. Lifts DE44f limits 3–4 (a blocker of h). |
| DE44t | File references (`@path`, `@image:`) on every ordinary durable route: a stored, private per-submission provider text sent in every request of the input's run, recovered after SIGKILL, retries and reopen; images through the DE44n/o path | c, m, n, o, DE39 privacy. Lifts the DE44h blocker "file references" (DE44c refusal `file_references`, DE44m blocker item 1). |
| DE44u | Project trust on the ordinary durable terminal: the ordinary startup question, `project_trust` hooks with the terminal's UI, the same saved decision; the global extensions activated once on every ordinary durable route (the `project_trust` decision's batch finalized by the catalog) | f, l, m. Lifts DE44l limit 8 (trust part) with DE44f limit 5 (a blocker of h). |
| DE44v | Extension hooks and commands on the ordinary durable routes: `tool_call`, `tool_result` and `input` hooks with the ordinary meaning, kept by the intent, the receipt and the admission (rerun on recovery only before that commit, as Pi durable); extension commands dispatched as the ordinary prompt mode and terminal; every other hook event refused by name | l, m, u, DE22b tool hooks. Lifts DE44l limit 4 for hooks of those events and commands (a blocker of h) |
| DE44w | `--input-runtime` other than `auto` under the durable policy: the ordinary rule (the editor for `auto` on a terminal, else the line-mode REPL) selects a line-mode loop over the same durable session, with the ordinary input adapters and line-mode renderer, Ctrl+C aborting a run, resume after SIGKILL | f, s, t, u. Lifts the DE44h blocker "`input_runtime`" (DE44m blocker item 2) and the DE44f non-terminal refusal. |
| DE44x | The last system-state edges: a startup `--fork` whose child binds an agent adopts the branch's system messages as a migrated store's seed does and sends the ordinary loop's request for the same fork; reverse after extension or MCP use of a branch written before system messages | q, r. Lifts DE44q limit 6 and DE44r limit 5 (DE44h blocker item 1 after DE44w, system-state parts). |
| DE44y | MCP resource tools, reaching tools and named deferred tools on the ordinary durable routes: the resource tools bound where the ordinary session registers them, with its declarations and results; an extension tool with `reaches_tools` runs, each reached call kept by its intent, receipt and admission (a committed reach never reruns, as Pi durable); a deferred tool the selection names is declared from the start; a tool with `prepare_loadout` still refuses by name | l, p, v, DE24b nested calls, DE38c1. Lifts three parts of DE44l limit 4 (`mcp_resources`, `reaching_tools` narrowed to `prepare_loadout`, `deferred_tools`), a blocker of h. |
| DE44z | The remaining extension hook events on the ordinary durable routes (lifecycle observers, session gates) with the ordinary meaning; providers, renderers and messages; `/mcp` | v, x. Lifts DE44v limit 1 except `before_agent_start`, `before_provider_request`, `before_provider_headers` and `mcp_servers_change` (part of DE44h blocker item 1 after DE44x) |
| DE44za | Extension providers, renderers and messages, `before_agent_start` and `mcp_servers_change`, the provider request and header hooks, `/mcp` on the ordinary durable routes, each with the ordinary meaning or refused by name | z. Lifts or narrows DE44z limits 1–4 (part of DE44h blocker item 1 after DE44z) |
| DE44zb | Tools that present the loadout and code mode `only` on the ordinary durable routes: an extension tool's `prepare_loadout` presented at the binding as the ordinary loop presents it (descriptions, hidden declarations callable by tools only), kept in the run's catalog for recovery and drift; `codemode.mode: "only"`, a `--tools` pattern that keeps `codemode`, an extension's code-mode tool the built-in `tool_search` could load | y, p, DE38c1. Lifts DE38c1 limits 1–2 and narrows DE44y limit 5 (beside `tool_search` with tools to load or durable code mode, an SDK caller's tool), part of DE44h blocker item 1 |
| DE44zc | `before_agent_start` and `mcp_servers_change` on the ordinary durable routes with the ordinary meaning (the run's prompt a per-run system record the admission keeps; the registration changes where the ordinary session fires them), refused by name beside the built-in MCP; extension messages stay dropped; `generation.py`'s request context moved to `generation_context.py` | za, zb. Lifts DE44z limit 1 and DE44za item 2 (part of DE44h blocker item 1); DE44za limit 2 stays |
| DE44zd | Extension providers on the ordinary durable routes (a checkpoint family rebuilt per attempt from the factory the route's catalog binds), the provider request and header hooks and the remaining `/mcp` forms, each with the ordinary meaning or refused by name | za, zb. Lifts DE44za limits 1 and 4; keeps DE44za item 3 and limit 5 with the obligations named (part of DE44h blocker item 1) |
| DE44zf | Extension messages as durable records on the ordinary durable routes: a custom message record kind with the ordinary request conversion (user context), next-turn delivery placed by the admission of the next run, the message renderers on every route; the other routings keep the drop notice | za, zc. Narrows DE44za limit 2 and DE44zc limit 1 (part of DE44h blocker item 1) |
| DE44ze | `before_provider_request` and `before_provider_headers` on the ordinary durable routes: the ordinary dispatch in the generation's prepare, its result the saved request, withheld tools out of nested eligibility, a `user_prompt` rewrite in every request of the run, the header hooks per HTTP request (the compaction summary request included), never stored | zc, zd. Resolves DE44zd item 2's obligations 1–4 (3 and 4 narrowed) and lifts DE44za item 3 (part of DE44h blocker item 1) |
| DE44zg | The remaining extension message routings on the ordinary durable routes: steer through the product's steer admission, follow-up continuing the run it waited for, `triggerTurn` and `send_user_message` as admissions that start a run, `ctx.send_message`, in the ordinary queue order; an unpaired surrogate in a prompt no longer stops the RPC output | zf. Lifts DE44zf limits 1 (except a message without a routing), 2 (`ctx.send_message`) and 4 (part of DE44h blocker item 1) |
| DE44zh | `/mcp` and its changing forms in the editor (the manager view), RPC (the `extension_ui_request` dialogs), the SDK and line mode, a changed server's tools bound again within the lifetime and taken at the next run boundary; RPC `get_available_models`, `cycle_model` and `set_model` with an extension provider's models after the ordinary selectability checks; `prepare_loadout` beside `tool_search` with tools to load, beside durable code mode and in an SDK caller's tool kept refused by name | zd, ze, zf, p. Lifts DE44zd item 3 (DE44za limit 5, narrowed: print and JSON) and DE44zd limit 1 (DE44za limit 3); keeps DE44zb limits 1–3 (part of DE44h blocker item 1) |
| DE44zi | Request parity of extension steers, follow-ups and prompts with the ordinary session (each a run of its own, prepared as the ordinary loop prepares a taken input, the ordinary retained handoff), compared request by request; a custom message without a routing keeps its named drop (decided); `ctx.append_entry` | zg. Resolves DE44zg limits 2 and 4 (DE44h blocker item 2 after DE44ze and DE44zg, part of item 1); decides DE44zg limit 1 (the drop stays) |
| DE44zj | `prepare_loadout` beside `tool_search` with tools to load (each round presented again from the tools the run loaded, in the generation prepare, the saved request its record), beside durable code mode (the ordinary merge with the built-in `codemode`, without its `Codemode:` lines) and in an SDK caller's own tool, each with the ordinary meaning or refused by name | zb, zh, DE34d, DE38c1. Resolves DE44zb limits 1–3 (2 and 3 narrowed) and narrows limit 4 (part of DE44h blocker item 1) |
| DE44zk | The editor's `/model`, `/login`, `/logout`, `/settings` and model and thinking hotkeys on the ordinary durable terminal and line mode, each model or thinking change the durable model switch of RPC `set_model` (stored, effective at the next run); a first start without a configured provider starts without a store, which its first prompt creates once `/login` and `/model` chose a model; a reopen runs on the stored model; `/reload`, `/export` and `!` lines keep their named notice | f, w, zh (`CatalogModels`). Lifts DE44f limit 3 and DE44w difference 3 except `/reload`, `/export` and `!` lines, and the DE44d `provider` refusal of a new interactive session (part of the DE44h hold) |
| DE44zn | `/export` (the ordinary HTML and JSONL over a native tree built from the store: a born-durable store's committed projection, a migrated store's DE41 reverse export when it proves), `/share` over it, `/reload` (settings, keybindings, resources and models re-read, the composed start stored for the next run; extensions and MCP servers kept, named) on the ordinary durable terminal and line mode; `/import` refused by name | zk, zh, DE41, DE44q (`get_tree`'s records). Lifts DE44zk limit 1 for `/reload` and `/export` and the DE44h blocker item 3 for `/reload`, `/export` and `/share` (`/import`, and the extensions and MCP servers in a reload, kept by name) |
| DE44zm | `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and `/scoped-models` on the ordinary durable terminal and line mode with the ordinary meaning: the ordinary text and keybindings, the last answer and the session block read from the store's committed projection, a level change the DE44zk durable switch, the scope the ordinary settings' `enabledModels` | zk. Lifts the DE44zk limit 1 entries `/thinking` and `/scoped-models` and the list after DE44zj and DE44zk item 3, second entry (part of the DE44h hold) |
| DE44zl | `!` and `!!` lines on the ordinary durable terminal and line mode (also a positional one), run as the ordinary editor runs them and committed before shown: a `!` line as a `pipy.bash-execution` record whose model is the ordinary user message (context of every later request, a compaction cut point as Pi's, kept by a clone and the reverse export), a `!!` line as RPC `bash`'s display-only `bashExecution` record; SIGKILL before the commit leaves none, after it one | f, s, w, zk, DE41 seed and reverse export. Lifts the DE44h blocker "`!` and `!!` lines" (list after DE44zj and DE44zk, item 3) |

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

*Status (2026-12-09): DE44a implemented in part; the rest is DE44a2.*
DE44a landed the switch (`session_policy`), the activity marker with its
three holders (`session_activity`, `durable/product_activity`, activation),
passive two-kind discovery with route resolution and ranking
(`session_discovery`), the selection table (`session_selection`) and
guarded creation of new stores (`create_session_store`), with Memory/SQLite selection tests,
injected file-operation failures and SIGKILL cuts. After 41 review rounds
the slice was cut to its simplest sound core; its limits are listed
below.
[Ordinary session selection](../durable-session-selection.md)
**DE44a2 implemented (2026-12-10).** This status supersedes the earlier
DE44c–g refusals below for file children, names, picker edits and switches.
[Usage](../durable-session-selection.md#children-and-picker-edits-de44a2)

- Publish the header, provenance and copied messages together in the staged
  store. Fresh local entries supply both provider history and the displayed
  prefix. Copy no admissions, tasks, receipts or usage counters because those
  belong to the source. A SIGKILL before publication leaves no discoverable
  child. After publication or lost acknowledgement the complete zero-input
  child opens independently. A retry of a generated-ID fork can create another
  child; use the known ID to reopen an already published child.
- Accept standalone user/assistant messages and JSONL session names on the
  selected branch. The ordinary JSONL writer records model and thinking
  changes on startup. Skip these settings because the destination binds its
  own profile. Refuse label entries because their target IDs are local to the
  source and the SQLite child has no label representation. Refuse tool
  calls, compaction/reset, migrated stores,
  other application entries and unfinished work. Their context or external
  effects cannot be reproduced by copying message rows. A startup child uses
  today's destination profile and prompt. An in-session child uses its
  source's profile and request template. Fresh sessions start unnamed.
- A running SDK, RPC or terminal lifetime opens the replacement before
  releasing its source. A switch requires a named born store in the same
  workspace with a compatible profile. Memory has no sibling directory.
  The terminal accepts an exact path with `/resume <path>`; browsing and
  editing both kinds uses startup `-r`, when the process holds no database.
  RPC stdin remains a command stream and `-r` there selects the latest.
- Keep picker edits to SQLite files at the displayed original path. Under
  directory and identity claims and the writer lease, recheck the committed
  binding, file identity and displayed name. Delete after closing SQLite,
  before releasing the lease; refuse if WAL sidecars remain. The private
  activity marker and stable lock files may outlive deletion. They contain
  no transcript and discovery starts from existing session files. A rename
  away and back to the displayed name cannot be distinguished without
  versioning names. JSONL edits retain their native writer fences.
- Tests: `test_session_children.py` (Memory, SQLite, reopened writer and stale
  picker, SQLite and JSONL source SIGKILL cuts), `test_ordinary_{sdk,headless,rpc,tui}.py`
  and the native startup picker cancellation check.
- *Tools and stops with DE44i (decided when DE44a2 was rebased onto
  DE44i/DE44k).* A child binds the tools of the binding that creates it:
  the CLI's at startup (`--fork`, a new store), the lifetime's
  registrations for an in-session fork, clone, new sibling or switch (the
  SDK facade, the RPC server and the terminal binding keep them), and the
  replacement opens with them under the ordinary binding's check, so a
  switch to a store bound with other tools, or with tools but no stops,
  refuses `incompatible` before the source is released. Every child stores
  `pipy.tool-stops` in its creation transaction: a fork or clone copies its
  parent's committed value unchanged (`tool_stops.write_stops`), so parent
  and child stop alike even if the ordinary values change later; a parent
  without the document (only one binding no tools can be opened without
  it) and a new sibling get the ordinary value, as every store the ordinary
  binding creates. Copying, rather than always writing today's ordinary
  value, keeps the child's limits those its history ran under. A parent
  bound with tools no longer refuses `not_supported` for that reason; its
  tool calls and results still do (only standalone messages are copied).
  Tests: `test_children_bind_the_tools_and_copy_the_tool_stops` (ordinary,
  custom and absent stops), `test_a_switch_to_a_store_with_other_tools_refuses_before_release`,
  the RPC clone/switch test with the built-in tools, the headless `--fork`
  with tools, and the terminal binding and move tests.
- *Rebase review round 1 (cumulative, gpt-6.2-sol).* Four accepted
  findings in the DE44a2 code, repaired with regression tests: (1) a failed
  close of the source after the replacement was installed left the SDK view
  and the RPC connection on the source; the replacement now stays bound
  (SDK raises after rebuilding its view, RPC answers the error, the
  terminal shows a notice). (2) RPC replayed the target's committed facts
  as events after a transition, so `durableKey`s of two stores met on one
  connection and a switch back replayed delivered facts; the target's
  facts are now the transition's baseline (`CommittedEventWriter.skip`) and
  keys are documented as unique per session, a completed transition's
  response starting the new scope. A stable cross-session key was not
  chosen: it would change the DE43 key format every reconnecting client
  of `pipy durable rpc` relies on. (3) `get_fork_messages` refused a whole
  branch after a later tool call; it lists the eligible prefix. (4) The
  `-r` picker drew on stderr while the startup check tests stdin and
  stdout; it drew on stdout after round 1.
- *Rebase review round 2 (repair delta).* Three accepted findings, two
  caused by the round-1 repairs, fixed with a simpler design: a failed
  close of the source no longer fails the transition anywhere (the SDK
  raised, RPC answered the same error as a refusal, so a client could not
  tell that the key scope changed); it is one diagnostic (`CLOSE_FAILED`,
  `release_source`) and the transition reports completed, the terminal's
  notice after its redraw. The picker draws on stderr again and `-r` opens
  it only when stdin, stdout and stderr are terminals, so `--mode json -r`
  keeps stdout for the result.
- *Rebase review round 3 (repair delta).* Two accepted findings, both
  from the round-2 repair, fixed without another round (self-inflicted
  churn twice in a row): the close diagnostic is best-effort and written
  after the rebinding (RPC wrote it to stderr before binding the target,
  so a broken stderr pipe hid the completed transition; a raising SDK
  `diagnostic_sink` made the completed transition raise). Disputed: under
  `PIPY_DURABLE_DEFAULT=0` a JSONL `-r` with stderr redirected still goes
  to the ordinary resolver, whose picker checks stdin and stdout and draws
  on stdout; that is the ordinary CLI's unchanged behaviour, not this
  slice's.

Worker decisions (DE44a):

- *Library, not wiring.* DE44a adds no ordinary entry-point change; DE44c–f
  call `select_session` and the reservation. This keeps the released
  behaviour unchanged until an adapter is qualified.
- *Outer identity.* A born-durable header gains the optional `session_id`
  key (mutually exclusive with `legacy_import`); older openers refuse it as
  `incompatible`, which fails closed. Its file is `<timestamp>_<id>.sqlite`,
  the JSONL naming.
- *Creation (simplified after review round 2).* `create_session_store`
  is synchronous: it builds the store under a private name, then under the
  bucket's exclusive directory claim checks the identity and publishes it
  with a no-replace rename. No lock is held across an `await`, and a crash
  or cancellation leaves no store or a bound one. One identity rule (by
  committed headers) serves discovery, store creation and native tree
  creation, which checks it under the same claim.
- *Marker location (simplified after review round 2).* The marker lives in
  the per-user lock directory beside the route records, keyed by the
  store's canonical path, instead of beside the database: no store or user
  file can collide with it, and no store-name suffix needs reserving. A
  restored copy at another path ranks oldest until opened.
- *Diagnostics.* A failed close or activation marker write is a
  content-free `WARNING` on the `pipy_harness.native.session_activity`
  logger; activation keeps its published route. A failed acquisition write
  refuses the open with `unavailable`.
- *Foreign copies (rebase review round 1).* A `--session` match only in
  another workspace is forked here only after an affirmative
  `confirm_fork`; a caller without one gets `aborted`, so no adapter
  copies a session implicitly. Explicit `--fork` stays unconfirmed.
- *Deliberate selection.* Under the durable policy an explicit path, ID,
  unique prefix or picker choice is deliberate and opens a legacy tree;
  only `-c` and non-interactive `-r` stop with `legacy_choice_required`.
  An ambiguous reference refuses instead of reporting "no match".
- *Binding check (revised after review round 3).* Product open takes one
  optional `expected_binding=(session_id, route_generation)` from
  `Selection.binding` and refuses `stale` before any state change when the
  store no longer binds it. One tuple keeps "expect no identity"
  (`(None, None)`) apart from "check nothing" (omitted).
- *Rounds 3–41, then the cut (owner rule).* Rounds 3–40 hardened passive
  discovery against concurrent change: file signatures on every verdict,
  relisting buckets and the sessions root after the header reads, store
  headers read in a child process, route-directory snapshots, a second
  derivation of every routed row, route-steady decisions, and discovery
  predicting each writer refusal. Every round found a new race between two
  of those checks, and 41 rounds did not converge. *Decision (round 42):*
  the slice is cut to its simplest sound core. Discovery is a snapshot; it
  is never the last check. The writer validates the selected binding under
  its lease (`expected_binding`, `stale`), DE41's fences refuse a migrated
  tree's writer, and creation re-checks the identity under the bucket's
  exclusive claim and the identity's writer fence. Discovery therefore
  only has to refuse (`busy`, `unreadable`, `recovery_required`) whatever
  it cannot read or that is not plainly a state Pi has (a lock, a writer
  still committing, a permission error, extra hard links, a damaged
  route or a route whose store does not bind it), and skip what the native
  listing skips (damaged files).
- *What the core keeps.* One selector table for both kinds;
  `passive_reads()` (no read by name while this process holds a database;
  the identity check of a creation runs in a child process then); store
  headers read in-process through the viewer's read-only connection,
  retried across commits (`data_version`); session files recognised by
  suffix in listings and by content for exact paths; non-blocking reads
  of regular files only; one route rule (`follow_route`) for listings and
  exact tree paths (no route: the tree; reversed: the recorded tree; active:
  its store, once its header binds the route's identity and generation;
  a copy: not listed / `invalid`; unreadable: `recovery_required`); born
  stores whose ID a route names are not listed; links to one tree and
  bucket aliases are listed once; one global scan that lists this
  workspace's bucket first and opens its rows as local; a new ID a route
  names refuses `exists` (usable session listed) or `recovery_required`;
  guarded creation (bucket claim, identity fence, no-replace rename,
  leftover and route-reserved names refused, directory chain synced).
- *Limits (documented, not handled).*
  1. A session file created, renamed, replaced or deleted, or a route
     activated or reversed, while a scan runs may be missed or still
     listed. The open of a stale row refuses (`stale`, `not_found`,
     `staged_import`, `session_migrated`), and a `-c`/`-r` may pick the
     second newest session if the newest appeared during the scan.
  2. A file swapped between the regular-file check and SQLite's open by
     name (a FIFO, a link, another store) is read as what SQLite finds.
     A FIFO swapped in at that moment can block the read. Only another
     process of this user writing the private sessions directory can do
     that.
  3. Session files are recognised by suffix in listings: a tree renamed
     to `*.sqlite`, or a store renamed to `*.jsonl` or to another case of
     its suffix, is skipped as damaged and holds no identity for creation.
  4. Discovery does not predict every writer refusal. A store the writer
     refuses (a born store at a path a route selects, an imported store
     whose import record or recorded path does not match its route, a
     sidecar or mode the writer's preflight rejects, a store moved to a
     name its header does not bind) may be listed or ignored. Opening it
     refuses with the writer's code, and nothing is written.
  5. A native tree placed by hand at the path a durable route selects is
     listed as a tree. Its native writer opens it under its own identity,
     and the route stays damaged for its own ID (`recovery_required`).
  6. Discovery reads routes by identity only and never lists the routes
     directory. A damaged record blocks only its own identity; a route
     whose store path holds another session marks nothing there (see 4
     and 5). Creation lists the routes and fails closed.
  7. Hard links to one tree in different buckets are listed in each
     bucket's own scan; the global scan lists the file once.
  8. A born-durable store and a legacy tree may share a hand-chosen ID in
     two workspaces. Once the tree is migrated, the route names the ID: the
     writer refuses `stale` for a selection of the born store made before,
     and an exact path to the born store refuses `invalid` from then on
     (rebase review round 1). An activation between that check and the
     writer's first admission is not fenced.
  9. A damaged route record, or a routes directory that cannot be listed,
     makes creation of either kind refuse (it cannot tell which path the
     record reserves) until the record is repaired or removed.
- *Held stores.* Closing any descriptor of a database drops this process's
  record locks, so discovery and selection read nothing by name while this
  process holds a database (`ownership.passive_reads()`). Header
  reads use the viewer's read-only connection; SQLite may create its empty
  `-wal`/`-shm`, which carry no state and no ranking input.
- *Passive routes.* Listing and selection read routes without permission
  repair; an unreadable routes directory makes the candidate refuse
  `recovery_required` rather than guess. A routed identity is listed once,
  under the recorded name of its frozen tree in that tree's bucket.
- *Pipy durable inspect* refuses `busy` beside a live writer, so the WAL
  case is tested after a SIGKILLed writer left committed frames.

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

*Status (2026-12-10): DE44b implemented.* `pipy durable migrate
stage|validate|activate|reverse` (`durable_migrate.py`) resolves the
session with `session_selection.select_legacy_session` (the DE44a lookup)
and calls the DE41 operation of the same name, synchronously and under
DE41's own fences. Tests in `tests/durable/test_durable_migrate_cli.py`
drive the command in process and in SIGKILLed children at every cut
named above, with a racing native writer, second migrator and picker
delete, and repeat each command after the cut.
[Migration command](../durable-legacy-migration.md#command)
Worker decisions (DE44b):

- *One action per call, no wrapper flow.* The four actions map one to one
  to the DE41 calls, so idempotence and refusals are DE41's contract and
  no new recovery state exists. A `migrate` that stages, validates and
  activates in one call would need its own resume rules after a cut.
- *Source by selection, destination by name.* `--session` is resolved
  like the ordinary `--session` (ID, unique prefix, tree path) in the
  workspace's bucket (`--session-dir` for a custom root). The store
  defaults to the tree's name with `.sqlite` beside it in the bucket (the
  born-durable naming), else the routed store; `--store` overrides. A
  derived default keeps a repeat after a lost acknowledgement on the same
  stage; a new name per call would leave a second stage instead.
- *Stage binds the profile `pipy durable start` binds* (provider, model,
  thinking, built-in plus workspace agent tools, none with `--no-tools`),
  through a new optional `agent` argument of `stage_legacy_session` and
  `create_bound_store`. The other actions take no profile.
- *Identity under the fence (review round 1).* The selected ID is passed
  to the DE41 call (new optional `expected_identity`), which refuses when
  the tree read before taking the fence holds another session; DE41
  already checks the tree's identity again under the fence, and its
  repeated activation and repeated reverse (which read no snapshot) now
  re-read it there too (review round 2).
- *Fixed output.* Output names the session ID, the selected kind, the
  route generation, the store path and, for `validate`, the entry count.
  A refusal prints a code (`busy`, `recovery_required`, `refused`,
  `unavailable`, or the selector's code) and for DE41 refusals DE41's
  reason, which holds no path or content (the strict reader's detail,
  which can quote the tree, is dropped); the selector's messages, which
  may echo the reference, are not printed. A `reverse` repeated after the
  route already selects the tree names no store, since the route no
  longer records it.
- *Older binaries are an operating procedure.* A binary that predates
  route checks cannot be detected (one without the fence takes no lock),
  so the command documents the stop instead of asking for a flag that
  would prove nothing.
- *SQLite only.* The destination of a migration is a SQLite file; Memory
  has no frozen source, so the Memory/SQLite pairing does not apply here
  (DE41 already exports both alike).
- *Limits (documented, not handled).*
  1. A damaged route refuses every action with `recovery_required`; the
     command does not repair or replace route records.
  2. A stage is not listed and not removed: a stage left after `stage`
     without `activate`, or a store after `reverse`, stays on disk until
     the user deletes it. A tree that changed after staging needs a new
     stage at another `--store` (the default name is taken).
  3. A session is migrated only from its own workspace's bucket: a match
     only in another workspace, a tree given by path from another workspace
     and an unmigrated tree outside the bucket (a link or copy) refuse
     `foreign_workspace`, and an exact store path refuses (`invalid` for a
     migrated session's store, `not_legacy` for a born-durable or
     path-bound store). A tree a user moved out of its bucket, or reached
     through a symbolic link in it, is not migrated, and a stage whose
     recorded source is not exactly the selected bucket path is neither
     validated nor activated by the command (DE41's new `exact_source`);
     a tree moved after staging needs a new stage. *(Review rounds 1–3: a
     link made reverse export to the link, or activation publish a source
     outside the bucket; the routed tree is now the route's recorded
     source, checked resolved, and the command validates and activates
     only a stage of that exact path. A single-link rule tried in round 2
     was dropped in round 3: it broke repeated reverses and the exact
     source check covers what it guarded.)* Whether a reference names the
     tree or the store of a migrated session is decided by the route
     (`same_file` with its recorded source), not by path spelling.
  4. Discovery is DE44a's snapshot: a session changed during the lookup
     may resolve to a tree DE41 then refuses (`source changed`, `not
     migrated`, `selects another store`), and nothing is written then.
  5. Paths are checked, not held: under the fence the command's resolved
     tree path must still resolve to itself and equal the stage's (and a
     repeated activation's route's) recorded source, but a bucket entry
     replaced by a link or another file between that check and DE41's read
     is read as what the path then names. Only another process of this
     user writing its private sessions directory can do that (the class
     of DE44a limit 2); the identity checks still refuse another session.
     *(Review rounds 4–5: the path must equal its own resolution when the
     DE41 call resolves it, which is the one path it reads, compares and
     records, and again under the fence; the exact source also on the
     repeated activation; no descriptor-based reading was added.)*
  6. Only `select_legacy_session`, not the ordinary entry points, uses the
     new store; the ordinary TUI, RPC, SDK and headless adapters open it
     from DE44c–f on (today: `pipy durable tui --store` and the SDKs).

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

*Status (2026-12-10): DE44c implemented for what DE36–DE38 do not block;
the rest refuses by name.* [Ordinary SDK under the durable policy](../sdk.md#ordinary-sdk-under-the-durable-policy-de44c)
Both factories read `PIPY_DURABLE_DEFAULT` once (an invalid value refuses
before any file) and ask the selector: `create_product_session` without a
tree selects `--no-session` (Memory under `1`, none under `0`);
`open_product_session` selects its exact path (`--session <path>`). A
SQLite selection (a born-durable or path-bound store, or a migrated tree
whose route selects one) opens durably under either value with
`expected_binding`; a JSONL selection keeps the strict legacy open, and a
missing path still reaches it. The durable lifetime is
`product_durable.DurableBackedProductSession`, a `ProductSession` over the
sync facade (`DurableSyncSession`). Tests: `tests/durable/test_ordinary_sdk.py`
(Memory and SQLite; the ordinary writer SIGKILLed after admission and
after the run's terminal commit, recovered by the explicit SDK as another
owner and reopened again by the ordinary SDK). Worker decisions
(DE44c):

- *Provider.* Durable recovery reconstructs the provider from saved
  construction authority, so a live `ProviderPort` cannot drive a durable
  run. Under the durable policy `provider` takes a `DurableProviderProfile`
  (same keyword, so the ordinary call shape stays); a `ProviderPort`
  refuses `provider`. Under `0` a profile without a store is a `TypeError`.
- *One refusal type.* `DurableOrdinaryUnsupported(ValueError)` carries
  `capability` and a next action, raised before any provider call, tool
  effect or store write: `provider`, `tools` (anything but `tools={}`),
  `settings`, `resources`, `codemode`, `tool_search`, `mcp`, `commands` (a
  text starting with `/`), `file_references` (an `@path` or `@image:`
  reference the ordinary parser finds; *lifted by DE44t*). Refusing is simpler and safer than ignoring an
  argument whose ordinary meaning cannot be kept.
- *Same request.* A new Memory session's request template carries the
  system prompt the ordinary composition builds for the same workspace,
  no tools and `load_context_files` (`ordinary_system_prompt`, settings
  absent as in the ordinary session without settings); the test compares
  system prompt, cwd, provider/model, tools and messages with the
  ordinary session's request.
- *Stores with tools (review rounds 3–4).* `open_product_session` refuses
  `tools` for a store whose bound tool catalog differs from `{}`: the
  opener checks it in its validation transaction under the lease, before
  any repair, marker or admission write (private `_require_bound_tools`
  option, `ToolCatalogNotBound`), and releases the store; the durable SDK
  opens it with its registrations. The promise covers session writes:
  SQLite may still checkpoint an outstanding log when the refused
  connection closes (review round 5).
- *No model tools yet (review round 2).* The ordinary loop stops after 50
  tool invocations per submission and fails on the third malformed call;
  the durable product's loop (Pi's) has neither. Rather than run tools
  without those stops, the ordinary SDK binds `tools={}` only and refuses
  `tools` otherwise (also `None`, whose ordinary meaning is the default
  built-ins). Tools run through the explicit durable SDK. This replaces
  round 1's disputed limit. *(DE44i: the stops now exist; the ordinary
  SDK binds the built-ins for omitted `tools` and `ToolRegistration`
  mappings, and refuses plain tool ports only.)*
- *Submit.* Admits one input under a generated request key, then drives
  `resume()` until that submission is `done` or `unanswered` (a recovered
  earlier run may settle first; no progress refuses). A held run raises
  and closes the lifetime: resolving it is the durable SDK's job. Any error
  after validation closes the lifetime and releases the store, as the
  ordinary facade does. The result is a `CodingSessionResultSnapshot` of
  the committed view (settled messages, the loop's usage, user turns, tool
  results). A submission left without an answer (not by abort), or a run
  that ended `failed`/`faulted`, sets `provider_failure`
  (`DurableRunFailed`, the fixed reason code only); the lifetime stays
  open, as for an ordinary provider failure (review round 1).
- *Cancel (review rounds 1–5, simplified in round 5).* Acts while this
  facade drives a submission (idle it is inert) and never requests an
  abort before the admission commits: a cancel during the admission is
  remembered and becomes one `abort()` right after it; a cancel while the
  run is driven schedules it at once. At most one abort per submission,
  scheduled without waiting (any thread); the next submission first waits
  for it to settle, so it can never reach a later input. Requesting
  aborts before the admission (rounds 3–4) let an abort mark an earlier
  run and leave the new input queued; after the admission, Pi's abort
  withdraws it. Like Pi's abort it acts on the conversation's live work,
  including a recovered earlier run `submit` settles first. An input
  already placed in the conversation stays there after an abort, as in Pi;
  one still queued behind that earlier run is withdrawn and missing from
  the snapshot. Whether a submission failed is read from the
  committed outcome and reason only (`aborted` is no failure).
- *Observer.* After each submission the committed facts project through
  `CommittedEventProjection` once; history committed before the lifetime is
  not replayed, as an ordinary reopen emits nothing for restored history,
  except a run an earlier lifetime left open: it is projected again from
  its start, so its events stay balanced (DE44d review round 7).
  A committed shape the projection cannot show (a fork's inherited
  history) stops observer events with one notice to `diagnostic_sink`, as
  `pipy durable rpc` does; nothing is refused after the writer opened
  (review round 1). An error the observer raises itself propagates and
  closes the lifetime (review round 2).
- *Exact path (review rounds 1–2).* `~` is expanded and a relative
  `session_path` names the file from the process directory, as the legacy
  lease resolves it; it is made absolute before selection.
- *Memory.* `create_memory_product_session` is the product over
  `MemoryStorage`; its header binds the placeholder `/dev/null/…` path,
  which can never name a file. It holds no database, so selection beside
  it still reads by name.
- *Limits (documented, not handled).*
  1. Observer events arrive after the submission settles, not live while
     the run streams; `diagnostic_sink` receives only the projection notice.
  2. The snapshot's malformed-argument, file-reference, image and
     compaction fields stay at their defaults.
  3. An existing store keeps the request template its creator bound;
     `load_context_files` applies to new sessions only.
  4. While this process holds a durable database, `open_product_session`
     refuses `busy` for any existing path (DE44a: selection reads by name
     only without a held database); open it from another process.
  5. The ordinary SDK creates no disk store: create one with the explicit
     SDK or `create_session_store`, then open it with
     `open_product_session`. `tree=` keeps requesting the legacy writer.
  6. Everything refused above waits for its owner: settings and resources
     (extensions, skills, templates, commands) for DE36–DE38 and the
     adapters. File transitions landed in DE44a2. Each is a refusal
     that blocks DE44h for an ordinary workflow that uses it.
  7. The private request material of the profile lives in its auth store
     (`<auth_path>.request-material`) at first prepare, as for every
     durable session, and outlives the Memory session; the Memory session
     writes no session file (review rounds 1–3, disputed: the auth store
     is the caller's credential store named by the profile, which an
     ordinary OAuth session also writes; "disk-free" means no session
     file. A live `ProviderPort` under `1` refuses with the next action
     `PIPY_DURABLE_DEFAULT=0`, which keeps that call disk-free. An
     in-memory material store would have to reach the generation's prepare
     and reconstruction; it belongs with a material lifecycle for
     ephemeral sessions, not in this adapter).
  8. Model tools wait for durable counterparts of the ordinary tool
     budget and malformed-call stop (see *No model tools yet*); an
     ordinary workflow with tools blocks DE44h until then. *Resolved by
     DE44i.*
  9. *Pending acceptance (review round 3).* The SIGKILL cut after an
     unsafe tool effect before its receipt, recovered across SDK styles,
     is not reachable through the ordinary SDK while it binds no tools; it
     stays an open DE44c acceptance item until the ordinary SDK binds
     tools. The explicit SDK's process tests
     (`tests/durable/test_product_process.py`) cover the cut itself.
     *Resolved by DE44i:* `test_ordinary_tool_stops.py` kills the ordinary
     SDK after an unsafe tool effect before its receipt and recovers it
     with either SDK style (one invocation, one uncertain result).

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

*Status (2026-12-10): DE44d implemented for what DE36–DE38 do not block;
the rest refuses by name.* [Ordinary print and JSON](../durable-headless.md#ordinary-print-and-json-under-the-durable-policy-de44d)
`headless_durable.run_headless_durable` runs before the ordinary repl
composition for `-p` and `--mode json`: it reads `PIPY_DURABLE_DEFAULT`
once, maps the startup flags to `session_request` and calls
`select_session` (no writer, no write). A SQLite or Memory selection runs
on DE44c's `DurableBackedProductSession`; every other selection returns to
the ordinary executor untouched. Tests: `tests/durable/test_ordinary_headless.py`
(in process on Memory and SQLite; the print writer SIGKILLed in a child
before and after admission, with a request in flight, after the stored
provider receipt and after the final commit, then continued by JSON mode
in another process; the lost output printed again by a credential-free
`pipy durable resume`). Worker decisions (DE44d):

- *One selector call before the ordinary composition.* The route runs
  right after the ordinary flag-conflict check and before
  `_resolve_native_startup_session`, which would create a JSONL tree for a
  new session. Under `0`, a refusal the ordinary resolver reports itself
  (`not_found`, `ambiguous`, `aborted`, `invalid`) and a JSONL or no-tree
  selection fall through unchanged, so released behaviour stays; only an
  existing durable store changes executor (DE44a: an existing binding
  wins).
- *New stores are created here.* A new SQLite selection is published with
  `create_session_store` (its request template carries the ordinary
  system prompt) and opened like any store with `expected_binding`, so
  the writer checks the identity under its lease. A cut between them
  leaves an empty store, which the next `-c` continues (zero inputs).
- *Refuse rather than approximate.* Ordinary print loads extensions and
  binds the built-in tools; the durable binding has neither (DE44c), so a
  run without `--no-tools` refuses `tools` and one without `-ne` (or with
  `-e`/extension flags) refuses `extensions`. With no tools and no
  extensions the ordinary system prompt has no tools or skills section,
  so skills and prompt templates change nothing but `/` prompts, which
  refuse `commands`. `--api-key` refuses (a runtime key is not saved for
  recovery). DE44a2 binds `--name`, `--fork` and terminal `-r`.
- *Review round 1.* Continuing a store refuses `system_prompt`,
  `append_system_prompt` and `no_context_files` by name (the store keeps
  the template its creator bound; applying them would need a new
  template per input). JSON on a store whose committed history the event
  projection cannot show (a fork's inherited history) refuses
  `json_events` before admission; a later shape it refuses mid-run ends
  with status 1 and a stderr notice. *(Rounds 2–3, simplified in round 3: a
  passive pre-check through the viewer refused stores whose history only
  the writer's open-time repairs make projectable, and raced a concurrent
  fork. The check is now a private open option, `_require_projection`,
  like DE44c's `_require_bound_tools`: under the writer lease, after the
  open-time repairs (validation, the pre-DE19c retry relink) and before the
  activity marker, so a refusal (`HistoryNotProjectable`) ranks nothing.
  The repairs are the ones every writer open applies and may persist
  before the refusal; a capture failure keeps its status-1 store error
  (round 4).)* The ordinary
  resolved retry policy (`retry_policy_from_settings`: attempts, base
  delay, cap, `retry.provider.maxRetries` over `retry.maxRetries`) becomes
  the generation's `GenerationRetry`; the durable transport makes one
  attempt per request, so both make the same number of attempts (Pi's
  doubling without the ordinary jitter, round 2).
  `-r` opens the picker check only when it is the selected mode
  (`--session` wins, as in the ordinary CLI). A missing `--cwd` refuses
  as the ordinary adapter does (`cwd is not a directory`).
- *Profile from the ordinary startup inputs.* `--native-provider`/
  `--native-model`, else the settings' defaults; the stored `/model`
  default and the fake provider are not bound (`provider`): the stored
  default is per-user UI state, and fake has no durable construction.
  Thinking follows `_startup_thinking_level` and is clamped to the model;
  retry and transport options come from the settings. Tests replace
  `headless_profile` (offline injection), as `durable_cli.build_profile`.
- *Same prompt inputs.* `ordinary_system_prompt` gained the settings and
  the `--system-prompt`/`--append-system-prompt` sources, so the durable
  request carries what the ordinary run would send without tools; the
  CLI resolves trust as a headless ordinary run (nothing asks).
- *Output.* Print writes the last assistant text of the returned snapshot
  (committed state); a `provider_failure` goes to stderr as the ordinary
  `pipy: run failed with <type>: <message>`, status 1. JSON writes the
  ordinary header, the committed events through
  `AutomationAgentEventAdapter`, and `agent_settled` once a run started.
  A store or product refusal is `pipy: durable session unavailable:
  <code>` (status 1); a selector refusal or a refusal by name is status 2.
- *Cumulative review round 7.* A run an earlier lifetime left open (a
  kill after admission) is projected again from its start when
  `DurableBackedProductSession` opens with an observer: the baseline
  keeps every fact delivered except those of the last run it starts but
  does not settle. JSON recovery then shows the recovered run whole
  (`agent_start` … `agent_end`) before the new input's run; this applies
  to every DE44c observer, which otherwise saw an `agent_end` without its
  start. The thinking level stays the invocation's (`--thinking`, else the
  settings), as an ordinary `-c --thinking` changes it for the continued
  session; the writer binds provider, model and API only. An explicit `--input-runtime`
  is checked with the ordinary `validate_native_repl_input_runtime`
  against the selected workspace, before the prompt is read.
- *Prompt checks first.* `refuse_unbound_text` (moved out of DE44c's
  `submit`) runs before any store is created, so a refused prompt leaves
  no empty store.
- *Limits (documented, not handled).*
  1. JSON events are written after the submission settles, without the
     streamed `message_update` deltas (DE44c limit 1). The header's
     `timestamp` is the run's start, its `id` `null` for a path-bound
     store and a fresh ID on Memory.
  2. Default ordinary print (built-in tools, auto-loaded extensions) refuses
     under `1`; it blocks DE44h until the durable tool budget and
     malformed-call stop (DE44c limit 8) and extension hosting (DE36–DE38)
     exist. *DE44i binds the built-in tools; `-ne` stays required until
     extension hosting.*
  3. Only the CLI's provider/model or the settings' defaults select the
     model; a store keeps its bound provider, model and API, and another
     one refuses before admission instead of switching (the thinking level
     is the invocation's, see the round 7 decision).
  4. SIGINT is not mapped to the durable abort: the interrupt closes the
     lifetime (DE44c) and ends the process; the next `-c` run settles the
     interrupted work.
  5. A recovered earlier run that ends `faulted` (for example its request
     material is gone) can leave the new input admitted but not run:
     `submit` reports `durable submission did not settle` (status 1). This
     is DE44c's settle loop; the durable SDK and `pipy durable inspect`
     show the state.
  6. A kill before the provider receipt is recovered by DE17: the request
     is charged and resent after its stored backoff; the test proves the
     resent request and the backoff, not a billing record (terminal
     generation records keep no attempt number).
  7. `--offline`, `--models`, `--verbose`, `--theme` and the skill and
     prompt-template flags are accepted and change nothing here.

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

*Status (2026-12-10): DE44e implemented for what DE36–DE38 and DE44a2 do
not block; the rest refuses by name.* [Ordinary `--mode rpc` under the durable policy](../durable-rpc.md#ordinary-mode-rpc-under-the-durable-policy-de44e)
Prerequisites checked on main (`c0867c04`): DE43b–g are implemented
(DE43c4 keeps `abort_retry` refused `incompatible`, DE43c5 changes a model
only while idle) and DE39f's report line exists. `rpc_durable.py`
reads the switch once, maps the ordinary session flags to
`session_request` and asks `select_session` before any host, settings or
resources are built (the hook in `cli.py` runs right after the ordinary
flag validation). A durable selection (SQLite: new under `1`, or an
existing durable identity under either value; Memory: `--no-session`
under `1`) is served by the DE43 `DurableRpcServer`; a JSONL tree or no
session returns to the ordinary server unchanged. Tests:
`tests/durable/test_ordinary_rpc.py` (Memory and SQLite; SIGKILL in a child
on both sides of a prompt's admission commit and of a steer's commit,
reconnected under `0` with `-c` and a keyed resend). Worker decisions
(DE44e):

- *Reuse, not a second server.* The ordinary route constructs the DE43
  server with its own opener; the server gained only an optional outer
  `session_id` (for `get_state`/`get_session_stats`), an optional store
  (`None` for Memory: `sessionFile` is `null`) and an optional input check
  (`admit`). Every DE43 command, refusal, event key and recovery rule is
  therefore the explicit command's, and no adapter keeps its own queue.
- *Same refusals as DE44c.* `DurableOrdinaryUnsupported` names the
  capability before any store write: `tools` (`--no-tools` required, as
  DE44c binds `tools={}` only; a store created with tools refuses
  `Durable command unavailable: tools` before any session write),
  `provider` (explicit `--native-provider`/`--native-model` of a catalog
  model; the `defaultProvider`/`defaultModel` settings and the fake
  provider are not used: the route selects no model from settings),
  `api_key` (a runtime key is not part of the
  recovery profile), `system_prompt`, `context_files` (`--no-context-files`
  on an existing store, whose template is fixed; review round 1), `trust`
  (`--approve`/`--no-approve`: the profile reads project settings, such as
  `images.blockImages`, under the saved or default trust like
  `pipy durable rpc`; review round 1), `resources` (explicit resource and
  extension flags; checked before the positional prompt, because an
  extension flag's value parses as one, review round 1), `models` and
  `thinking` (an invalid level). A refusal is simpler and safer
  than ignoring a flag whose ordinary meaning cannot be kept.
- *Inputs.* `prompt`, `steer` and `follow_up` text that needs commands
  (leading `/`) or file references answers `unsupported: <capability>`
  (DE44c's check, shared as `product_durable.unbound_input`); images keep
  the DE43 `unsupported`. A string `id` a committed submission already
  holds skips the check (private `_request_known` read), so a client
  reconnecting to a store another surface wrote gets its acknowledgement
  back (review round 1).
- *Forks.* The selector is asked with a confirming callback so that a
  `--session` match in another workspace resolves to the fork the
  ordinary prompt would offer: a JSONL child stays with the ordinary server
  (which asks on stdin). DE44a2 asks before publishing a durable copy.
- *`-r`* is the selector's non-interactive latest (RPC's stdin is the
  protocol); a JSONL latest under `0` returns to the ordinary resolver.
- *`--session` without a match* returns to the ordinary resolver, as
  DE44c's exact open does: its behaviour is kept.
- *Reports (DE39f).* The route passes `report_sink` to the SQLite open and
  to the Memory create (new optional `on_report` of the internal
  `create_memory_product_session`): one content-free `pipy: Durable
  report: …` line on stderr, which is the ordinary RPC's diagnostic
  stream; stdout stays protocol only. `pipy durable rpc` keeps passing no
  sink (pinned by `test_report_lines.py`).
- *New stores.* `create_session_store` publishes the born-durable store
  with the ordinary system prompt (no tools, workspace context files unless
  `--no-context-files`) as its request template; the writer then opens it
  with `expected_binding=(id, None)`.
- *Limits (documented, not handled).*
  1. Model tools (*bound since DE44i*), workspace extensions, skills,
     prompt templates, MCP and extension commands are not bound
     (`get_commands` is empty); workspace
     extensions are not loaded even without flags. Settings are read only
     where `pipy durable rpc` reads them: the provider profile reads the
     workspace's layered settings (`images.blockImages`) under the saved or
     default project trust, as `durable_cli.build_profile` does; no model,
     theme, queue or compaction setting is taken from them. Each blocks
     DE44h for an ordinary workflow that uses it.
  2. *Pending acceptance.* The SIGKILL during an active tool is not
     reachable through the ordinary route while it binds no tools (as
     DE44c limit 9); `pipy durable rpc`'s process tests
     (`test_durable_rpc.py`) cover that cut on the same server.
     *Resolved by DE44i:*
     `test_a_kill_during_an_active_tool_settles_it_once_on_reconnect`.
  3. `get_tree`, `get_entries`, `get_available_models` and `export_html`
     retain the DE43 command table. DE44a2 supplies file transitions,
     `get_fork_messages` and `set_session_name` in the ordinary server.
     *`get_tree` and `get_entries` answered since DE44q.*
  4. A model change (`set_model`/`cycle_model`) rebinds the store's
     profile; the next start must name the new model with
     `--native-provider`/`--native-model` (DE43c5).
  5. The differences of `pipy durable rpc` from `--mode rpc` apply (no
     `message_update`, no system message events, images refused).
     *Images lifted by DE44n.*
  6. DE44a2 sets `sessionName` from the active header.
  7. An existing store keeps the request template its creator bound
     (system prompt and context files read then), as DE44c limit 3; a
     changed `AGENTS.md` reaches new sessions only.
  8. A Memory session writes no session file; the profile's auth store
     keeps the request material at the first request (DE44c limit 7).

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

*Status (2026-12-10): DE44f implemented for what DE36–DE38, DE42u and
DE44a2 do not block; the rest refuses by name.* [Plain `pipy` under the durable policy](../durable-tui.md#plain-pipy-under-the-durable-policy-de44f)
`tui_durable.run_if_durable` runs for the interactive app mode right after
the ordinary flag validation and before `_resolve_native_startup_session`:
it reads the switch once, maps the session flags to `session_request` and
calls `select_session`. A SQLite or Memory selection is driven by the DE42
`DurableTerminalSession` (`durable_tui.run_terminal`) on DE44c's binding;
every other selection returns to the ordinary TUI untouched. Tests:
`tests/durable/test_ordinary_tui.py` (in process on Memory and SQLite; a
PTY run of `pipy` SIGKILLed with a provider request in flight, continued
with `-c` under `0` in a fresh PTY, then picked with `-r` under `1`; a
migrated session's imported branch painted once in a PTY). Worker
decisions (DE44f):

- *One terminal session, two bindings.* `durable_tui` gained a
  `TerminalBinding` (name, workspace, store, an async opener, an optional
  prompt check and whether forks are taken); `pipy durable tui` builds one
  from its command (`command_binding`, unchanged behaviour), the ordinary
  route from the selection. No second TUI, queue or projection exists, so
  every DE42 behaviour (committed rows, resume, Escape, `/compact`,
  `/tree`, recovery notices, terminal restore) is the explicit command's.
- *Same binding and refusals as DE44d.* The profile is
  `headless_durable.headless_profile` (CLI provider/model, else the
  settings' defaults; thinking and retry from the ordinary startup
  inputs), the system prompt the ordinary one without tools, and the flag
  checks are DE44d's (`tools`, `extensions`, `api_key`,
  prompt flags on an existing store, the tool budget, `--input-runtime`).
  Shared code keeps the two routes from drifting; the refusals are the
  same because the binding is the same.
- *Terminal required.* The durable session has no line-mode REPL, so a
  non-terminal interactive start refuses `terminal` (pass `-p`) instead
  of reading piped prompts differently from the ordinary REPL. (Superseded
  by DE44w: a non-terminal start runs the durable line mode, as the
  ordinary route runs its line-mode REPL.)
- *Positional prompt.* Sent as the first typed line after the connect (the
  ordinary TUI seeds it as the first user message); a command or file
  reference in it refuses before any store is created.
- *Picker.* `-r` on a terminal under `1` shows the ordinary picker
  component over discovery candidates: the project tab is
  `discover_sessions` of this workspace's bucket (the bucket `-c` reads),
  the all tab `discover_all_sessions`; candidates that only refuse are left
  out, and rows carry their listed path. A path the two scans saw bound
  two ways (identity, kind or route generation) refuses `stale` before the
  picker is shown. The chosen row, of either kind, is asked again through
  the selector by its exact absolute path and displayed identity
  (`expected_id`) and is accepted only with the kind and route generation
  it was shown with (`stale` otherwise). A chosen store opens here; a
  chosen JSONL tree is then handed to the ordinary resolver as `--session`
  with `picked_native_session_id`, exactly as the ordinary picker hands it
  on. DE44a2 enables both policies and picker edits for unrouted stores.
- *Forks.* The ordinary terminal creates file children through DE44a2.
  `pipy durable tui` keeps its DE30 in-store forks.
- *Imported history (DE42u5's scope).* `DurableProductSession.imported_history()`
  reads the seed: the proven draft before the first admission, the seed
  entry (`legacy_seed`) after it, looked up as an entry visible from the
  bound conversation, so a clone made after seeding sees it too. It
  writes nothing and never seeds. The terminal session paints it once as
  restored history (with native `!` records as `!` rows) before the
  committed rows, at connect and after a fork's rebind.
- *Review round 1.* The positional prompt is refused by the terminal's own
  command rule (stripped `/` and `!` lines), since it is dispatched as a
  typed line. `--skill`, `--prompt-template`, `--theme` (`resources`) and
  an `--input-runtime` other than `auto` (the default, which is the
  terminal editor here) refuse by name instead of being accepted and
  ignored. A picked row is handed on as an absolute path (discovery
  reads a relative `--session-dir` from the process directory, the
  selector from `--cwd`), and a durable row is accepted only when the
  selection still has its kind and route generation (`stale` otherwise:
  a migration reversed while the picker was open). A busy or unreadable
  picker scan refuses with the selector's reason. The system prompt is
  composed only for a new store or Memory: an existing store keeps its
  template, so today's prompt sources cannot block its reopen.
- *Review rounds 2–5, simplified in rounds 4–5.* Rounds 2–4 tried to
  reconcile the two scans (keyed by path, then one global scan, then
  accepting the binding of either tab's row); each left a row whose
  meaning depended on which scan it came from, or a bucket alias. The
  final rule (above) refuses instead: one path bound two ways refuses the
  picker, every chosen row is checked against the binding it was shown
  with, and the project tab reads the same bucket as `-c` (an unreadable
  one refuses `unreadable` before any picker; discovery is called without
  directory checks of its own, so a missing one lists nothing).
  Round 6: the refusal names no path (a file name is not terminal-safe on
  stderr).
- *Limits (documented, not handled).*
  1. Model tools, extensions, skills, prompt templates, MCP, commands
     other than `/compact`, `/tree`, `/quit` and `/exit`, `!` lines and
     file references are not bound (DE44c/d limits); plain `pipy` without
     `--no-tools -ne` refuses under `1`, which blocks DE44h. The PTY kills
     after an unsafe tool effect and with a subagent active are therefore
     not reachable through this route; `test_tui_process.py` and
     `test_tui_running_tools.py` cover them on the same terminal session
     through `pipy durable tui`. *DE44i binds the built-in tools (only
     `-ne` is required) and adds the PTY kill after an unsafe tool effect
     (`test_kill_in_an_unsafe_tool_then_continue_settles_it_once`); the
     subagent kill stays unreachable (no subagent tool is bound).*
  2. File commands and picker edits follow the DE44a2 limits above.
  3. No busy input: the editor reads no prompt while a run executes
     (steer/follow-up, DE42u); model and thinking hotkeys and `/model`,
     `/settings`, `/reload` show a notice (a durable configuration document).
     *Busy input resolved by DE44s; the hotkeys and commands stay.*
     *Resolved by DE44zk on the ordinary route except `/reload`: the
     hotkeys, `/model`, `/settings`, `/login` and `/logout` act as in the
     ordinary editor through the durable model switch.*
  4. Answers appear when committed (no streamed partials, DE42u7); the
     kill at a stored partial is covered by `test_tui_step5.py` on the same
     session, not through this route. *Resolved by DE44s, including the
     kill at a stored partial through this route.*
  5. Trust is resolved as for a headless start: the saved decision or the
     default, without the ordinary startup question; the settings' theme is
     not applied. *Resolved: the theme applies since DE44m; trust is
     resolved as the ordinary TUI resolves it since DE44u (the startup
     question, hooks with the terminal's UI, the warning and `/trust`).*
  6. A non-terminal interactive start refuses `terminal` under `1` (the
     ordinary piped REPL is not offered for durable sessions).
  7. A migrated store whose history cannot be seeded paints no imported
     branch. (The read-only viewer paints a seedable one since DE44j.)
  8. An existing store keeps the request template its creator bound
     (DE44c limit 3) and its provider, model and API (DE44d limit 3).
  9. An all-tab row names the path the global scan listed, which may go
     through a bucket alias; an alias retargeted between the scan and the
     pick to a file with the same identity, kind and generation is opened
     (DE44a limits 1–2: only another process of this user rewriting the
     private sessions directory can do that). Project-tab rows use the
     bucket path `-c` uses.
  10. *Review round 6 (after round 5: a limit, not handled).* A migration
     activated and reversed again between a scan and the check of the
     chosen row is not seen: a reversed tree carries no route generation
     in discovery or selection, so the row still reads as the same JSONL
     session. The row then opens that identity's current binding (the
     tree again) under the ordinary writer's DE41 fences; telling the two
     apart needs a route generation on reversed trees, which DE44a does
     not record.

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

*Status (2026-12-11): DE44g rehearsed, offline and live (limit 8 closed,
below); limit 1 resolved by DE44i and DE44k, which run one tool call per
mode on the fresh store's and the migrated session's path; limit 2 is
closed by DE44j. Live evidence no longer blocks DE44h.* `tests/durable/test_adoption_rehearsal.py` runs every
ordinary entry point as its own process under an explicit
`PIPY_DURABLE_DEFAULT=1` (private HOME, config, theme, sessions root and
lock directory; plain `pipy` in the PTY harness of `test_tui_process`).
A fixture wire records every request it receives and can hold a prompt
in flight.

- *Fresh store, forward.* `pipy` creates the born-durable store and is
  SIGKILLed with A in flight; `pipy -p -c` sends A again once (DE17) and
  answers B; `pipy --mode rpc -c` holds C with a steered D queued, while a
  competing `pipy -p -c` and a second `--mode rpc -c` refuse `busy` before
  any admission and `pipy durable rpc --read-only` refuses a write and
  lists the same messages, queue count and durable keys; RPC is SIGKILLed
  there; `pipy --mode json -c` under `0` (the kill switch, a fresh process
  mid-recovery) shows the recovered run whole, then D and E; the ordinary
  SDK opens the exact store and answers F; `pipy -c` shows every row once
  and answers G; a later `--mode rpc --session <id>` runs nothing.
- *Migrated session, reverse order.* A native tree with an abandoned side
  branch is staged, validated and activated with `pipy durable migrate`
  (separate processes); the ordinary SDK opens the frozen tree's path,
  which follows the route (the first request carries the active imported
  branch only); `--mode rpc --session <id>` is SIGKILLed with B in flight;
  `--mode json -c` sends B again and answers C; `-p --session <prefix>`
  answers D; `pipy -c` paints the imported branch once above A–E. `migrate
  reverse` exports every durable turn to the tree. After it, under `1`,
  `-c` stops with the legacy choice, the retained store refuses a writer
  by path (`an import stage, not a session`) and `--session <id>` runs the
  ordinary executor on the tree; under `0`, `-c` continues the tree. The
  store stays byte-identical and no durable request is made.
- *Checked both ways.* The same messages in RPC, the viewer, the SDK
  snapshot, JSON events and the terminal; the same durable keys in the held
  writer, the viewer and a later reopen; one queued input in writer and
  viewer; usage from the same samples in every answer of RPC and JSON and
  in the totals of RPC's `get_session_stats` and the SDK snapshot (which
  counts prompt tokens with the cached ones, RPC apart, as Pi);
  real provider requests per prompt (one extra for each request cut in
  flight); the exact binding (`sessionId`/`sessionFile`, route generation
  1 then 2); no JSONL tree for the born store; owner-only store, bucket
  and export, and the WAL (and index) while a writer holds the store; a
  sentinel in a prompt and in the tree absent from the stderr of every
  process without a terminal, the migrate output, the lock directory
  (activity markers, route records, fences) and settings; no workflow
  archive record. The terminal's stderr shares the PTY with its screen,
  which shows the typed prompt itself, so it is not checked separately.

Worker decisions and findings (DE44g):

- *Defect fixed (small and local).* A writer opening a store another
  process owns was refused `unavailable`, the code of a private storage
  failure, while `pipy durable inspect` and the viewer say `busy`.
  The lock contention now raises `StoreOwnedElsewhere`, a subclass of
  `StorageOwnershipError`, and `_acquire` maps it to `busy`, so ordinary
  print and JSON print `pipy: durable session unavailable: busy`, RPC
  `Durable command unavailable: busy` and the SDKs raise
  `DurableProductError("busy")`. Other ownership failures keep their codes
  (review round 1): a lock file replaced while it was locked stays
  `unavailable`, the store guard `store_guard_held`, and a store already
  open in this process `unavailable` (selection refuses it `busy` first,
  DE44c limit 4). DE41's race tests now expect `busy` for a store a
  migrator holds.
- *Queue placement (observed, not changed).* An input admitted while a
  recovered run still has a steer queued joins the successor run that steer
  starts at the final boundary (DE19b placement): D and E share one request
  and one answer.
- *Processes, not threads.* Every mode is a separate process so that each
  handover crosses a real lease release, as an operator would run them; the
  in-process cases stay with DE44c–f.
- *Telemetry.* The ordinary entry points take no telemetry adapter (their
  durable sessions use the no-op context); their content-free channels are
  stderr (with DE39f's report lines on RPC) and the lock directory, which
  the sentinel check covers. Span content is DE39's evidence
  (`test_durable_telemetry_*.py`).
- *Provider evidence.* Workers run offline without provider credentials.
  Offline wire evidence per supported family is DE26's
  (`test_product_profiles.py`, `test_provider_checkpoint.py`); the
  rehearsal adds the ordinary entry points on the fixture wire. Live
  evidence (one supported provider: stream, kill, resume, tool, retry,
  cancel) is not captured here.
- *Limits (asserted or not reachable through the ordinary entry points).*
  1. No model tools: the routes require `--no-tools -ne` (DE44c limit 8,
     DE44d limit 2, DE44f limit 1), so cuts in a tool call, spill files and
     the tool part of the live evidence are not reachable here; DE43g covers
     the cuts on the explicit commands. Blocks DE44h. *Resolved by DE44i:
     the fresh store's path runs one built-in `ls` call in every mode
     (the TUI's and RPC's before the kill, print, JSON, the SDK and the
     final TUI), each settled once. Since DE44k the migrated path runs one
     too (SDK, RPC before the kill, JSON, print and TUI) and reverse
     exports the calls; the tool part of the live evidence is limit 8.*
  2. Imported history: RPC `get_messages`, the viewer, the SDK snapshot and
     JSON showed only rows committed after activation; only the terminal
     painted the imported branch (DE44f). *Closed by DE44j:* the migrated
     path now asserts the imported branch in the SDK snapshot, RPC
     `get_messages` (writer and read-only), the viewer and the terminal;
     JSON shows none, as Pi.
  3. Branches: RPC `get_tree` answers `unsupported` (DE44e limit 3); ordinary file forks are covered by DE44a2.
  4. Attachments: an RPC image prompt answers `unsupported` (DE44e limit
     5) and writes nothing; file references refuse by name (DE44c).
     *Since DE44n an image is admitted; the rehearsal's non-image bytes
     refuse `images: unsupported_or_non_image_type`.*
  5. DE44a2 covers picker deletion of born stores. A reversed store stays
     on disk (DE44b limit 2).
  6. Streaming: answers appear when committed (DE44c limit 1, DE44f limit
     4).
  7. Cancel across processes is not rehearsed: SDK cancel and RPC `abort`
     have their in-process cases in DE44c and DE44e.
  8. Live provider evidence is missing. Blocks DE44h, as the work order
     says. *Closed (2026-12-11), see "Live provider evidence (DE44g limit
     8)" below.*

**Live provider evidence (DE44g limit 8).** The rehearsal's workflows ran
once against `openai-codex` with `gpt-6-luna` (the owner's ChatGPT
account; `gpt-5.5` is refused for those) on base `9c483045`, under an
explicit `PIPY_DURABLE_DEFAULT=1`, each mode its own process.
`tests/durable/test_adoption_rehearsal_live.py` is opt-in (skipped unless
`PIPY_LIVE_PROVIDER=openai-codex`; credentials are read from the auth
store, never copied, printed or logged). The receipt is
`tests/fixtures/durable/de44g-live-receipt-v1.json`, checked offline by
`tests/durable/test_de44g_live_receipt.py`: provider, model, base, per path
and mode the outcome, the durable states seen, usage, tool results and
every provider call, failed runs included; no prompt, answer, credential,
account, request or session identifier.

- *Paths.* The fresh store forward: TUI creates it and is killed after
  A's live answer arrived but before it committed; print resends that
  request once and answers B; RPC holds C after its tool round with a
  steered D queued, a competing print writer refuses `busy`, the
  read-only viewer sees the same messages, queue and keys and refuses a
  write; RPC is killed; JSON under `0` recovers C (its answer request sent
  again once) and answers D and E in one run; the ordinary SDK answers F
  on the exact store; the TUI reopens, paints every row once in order and
  answers G; RPC aborts H mid-stream (the operator's abort reached the
  live transport's cancel token after the first delta); a completed
  reopen runs nothing and matches the viewer. The migrated session: stage,
  validate, activate; the SDK through the frozen tree's path (the first
  request carries the imported branch); RPC by ID killed after B's live
  answer; JSON resends it once and answers C; print by prefix; the TUI
  paints the imported branch once; RPC answers R after an injected HTTP
  503 (raised before the request was sent, so the generation's retry is
  the live request); completed reopen; reverse; afterwards `-c` asks for
  the legacy choice and the retained store refuses a writer. RPC clone and
  fork of a tool-free store, each child answering under its own identity,
  the parent reopened by ID in another process (print), and the ordinary
  SDK's ephemeral Memory session with one `ls` call.
  Every mode that sent a prompt ran one `ls` call (the steered D and E
  shared one run).
- *Transport.* No profile or HTTP client is injected: the ordinary Codex
  construction binds its real transport (`auto`, which used the websocket
  for every call). The live test wraps the two transport calls in the
  child process only to count them (tag letter, place, input length,
  transport, outcome) and for the three deterministic points: hold the
  answer request after the whole live answer arrived (then the test kills
  the process), stall a stream after its first delta until the turn is
  cancelled, and inject a 503 before sending. A held answer is charged by
  the provider and never committed, so resume sends that request again:
  each cut cost one extra call, as DE17 says.
- *Cache and session identity on the wire (run 7 only).* Each request
  of the clone, fork, reopen and Memory run carried a `prompt_cache_key`,
  and its session header the same value. One key per session: the
  parent's key is the same in the RPC process and in the later print
  process; the clone, the fork and the ephemeral session each get a new
  one. The fresh and migrated runs did not record keys. From the code, not
  measured: the key is the durable store's provider session ID
  (`_provider_session`, a random ID stored once in the provider document
  at the first prepare), not the public session ID, so a migrated
  session's first durable request cannot reuse the cache key the legacy
  executor used (the tree's ID). Recorded, not changed.
- *Finding DE44g-L1 (fixed here, small and local).* Every live answer of the
  reasoning model records the level its request asked for
  (`thinking_level`, U50); the native session record had no
  `thinkingLevel`, so the strict read-back of `migrate reverse` lost it
  and the export refused `a message has no lossless native session form`.
  The fixture wire's profile has no thinking level, so the offline
  rehearsal never saw it. `session_tree` now writes and reads Pi's
  `thinkingLevel` on assistant messages beside `providerThinkingLevel`
  (the ordinary loop does not set `thinking_level`, so the trees it
  writes are unchanged; replay never reads `thinkingLevel`, while Anthropic
  replay keeps reading `providerThinkingLevel`). Tests:
  `test_legacy_reverse_export.py::test_a_requested_thinking_level_is_exported_losslessly`
  (Memory and SQLite) and
  `test_native_session_tree_core.py::test_requested_thinking_level_round_trips_in_the_tree`,
  both failing without the fix.
- *Same as offline (recorded, not changed).* RPC writes the aborted run's
  `agent_end` before the `abort` response and the run keeps the prompt
  without an assistant row (DE43c4). Live answers vary: the receipt records
  structure (counts, keys, usage sums, bindings), not text.
- *Review round 1 (gpt-6.2-sol, five Warnings, all accepted).* The
  wrapper counted a request before its transport opened (now recorded
  once opened; a failed open is `not-opened`) and held an answer without
  checking that it completed (now only after `response.completed` or
  `response.done`, else the step fails); the receipt writer did not keep
  the run ledger the validator requires (it now appends every run, a
  failed one too, and keeps the hand-written findings); three checks could
  pass without the result (a terminal answer marker matching its own
  prompt line, a retry answered by a failed row, tool results counted in
  aggregate; each turn now needs a successful tool result and a final
  `stop` answer with text, which the retained stores of the fresh and
  migrated runs also pass); the wire-level cache and session identity was
  not evidenced (added with one more clone, fork and reopen run); and the
  docs said replay reads neither thinking field.
- *Review round 2 (eight Warnings, all accepted, harness only).* A
  websocket request now counts at its first read (when it is sent) and an
  SSE POST answered with an HTTP error counts as sent; a hold needs a
  terminal event whose response status is `completed`; each path's facts
  name the run that supplied them (`run`, the validator matches that run,
  so a failed rerun keeps the receipt valid); the print marker reads
  lines; the terminal must paint the committed answer below its prompt
  (G on the fresh path, E on the migrated one); the Memory turn's tool
  results must be successes; every request must carry the session header
  equal to its cache key; and the cache claims above are limited to what
  run 7 recorded. Rechecked on the retained artifacts where they exist
  (run 7's keys and headers, the turn checks on runs 5 and 6); the
  painted-answer and Memory tool-success checks were added after the
  runs and have not run live yet (run 4's terminal dump showed G's answer
  below its prompt).
- *Review round 3 (five Warnings, all accepted, harness only).* Two
  round-2 repairs were wrong: the SSE client turns an HTTP error into
  its own status error before the wrapper sees it, and a websocket's
  first read is not where it sends. The counting is now simpler: every
  request handed to the transport counts (`attempt`, an upper bound),
  and its first event or error status marks it `delivered`. A hold also
  needs a final answer, not a completed response that asks for another
  tool; the painted answer must be its own terminal line; and the
  receipt writer extends only a receipt whose runs are numbered and
  whose paths name their run. The receipt's runs were counted with the
  earlier rules (a request at or before its open), which match the new
  count when no open fails, and the paths record no failed open; these
  checks were added after the runs.
- *Review round 4 (one Critical, three Warnings accepted, one
  disputed).* The clone run's cache-key lookup still read the old
  outcome name and would have failed after its calls (now a helper,
  with an offline check of all the helpers against the wrapper's rows
  in `test_de44g_live_receipt.py`); a hold now also counts tool calls
  streamed before the terminal event and needs a message; the resend
  check counts deliveries, not attempts (a websocket that fails to open
  before an SSE fallback is one more attempt, not one more delivery);
  and the writer checks each path's run against the ledger (same path,
  same calls). Disputed: the painted-answer check is a supplement to
  the committed answer in the store, the answers are one short line,
  and a reasoning row equal to the whole answer line is not a case
  worth more matching code.
- *Review round 5 (three Warnings: one accepted, two disputed; the
  last round).* A path's run must be an integer ID (writer and
  validator). Disputed: the order checks count attempts, so a websocket
  that fails to open before an SSE fallback would fail the run, not pass
  it wrongly, and every live request went over the websocket; a hold
  on an empty message or on a tool call announced only by
  `response.output_item.added` would still fail the turn checks after
  resume (a final answer with text, a successful tool result).
- *Runs and budget.* 67 provider calls in seven runs, over the planned 40:
  29 went to four runs stopped by test defects (a hold that drained a
  websocket which stays open after its terminal event; an exact call list
  where a steered run made two tool rounds; a terminal wait for an answer
  text the model wrote differently; a wait for a second `agent_end` after
  `abort`), each fixed in the test. To stay near the budget, the fresh
  path's completed reopen and the migrated path's reverse (with its
  checks) ran afterwards on the retained stores of the last runs (no
  provider call); the receipt marks both as continuations. The seventh
  run (6 calls) replaced the first clone and fork run to add the reopen
  and the cache-key evidence.
- *Not live.* A provider failure that triggers the retry (injected);
  streamed text on screen (answers appear when committed, DE44f limit 4).
  Other providers' live paths stay an explicit limit (offline wire per
  family, DE26). Cancel across processes stays limit 7.

**DE44j — imported history on every view.** A migrated session shows
its imported (DE41) branch read-only wherever Pi shows prior messages:
RPC `get_messages`/`get_state` (as Pi's), the ordinary SDK's message view,
the passive viewer and, where Pi shows prior history, print and JSON. Read
it as DE44f does (`imported_history()`), write nothing. DE44g's migrated
path asserts it on every mode.

*Status (2026-12-10): DE44j implemented.*
[Imported history on every view](../durable-legacy-migration.md#imported-history-on-every-view)
One reader, `legacy_seed.imported_transcript(storage, header, conversation, draft)`,
serves the product's `imported_history()` (DE44f, now a thin call) and the
new `DurableViewer.imported_history()`; `DurableSyncSession` forwards it.
Tests: `tests/durable/test_imported_history_views.py` (SQLite, before and
after seeding, both DE41 fixture trees; a history that cannot be seeded;
a store reversed before any admission, which the viewer does not prove;
a viewer that keeps its conversation across another process's fork; an
unusable lock directory;
a born store and Memory without imported rows) and the migrated path of
`tests/durable/test_adoption_rehearsal.py`. Worker decisions (DE44j):

- *What each view lists.* RPC (`--mode rpc`, `pipy durable rpc`, its
  `--read-only` viewer): the transcript messages first, system messages
  included, because the ordinary `get_messages` lists `build_context` of
  the tree, which includes them; `get_state.messageCount` and
  `get_last_assistant_text` follow the listed messages, as Pi derives
  both from the same messages. Ordinary SDK: the coding messages only
  (no system messages), because an ordinary reopen's
  `CodingSessionResultSnapshot.messages` is the coding history and its
  type admits no system message. Terminals: painted once (DE44f; the
  read-only TUI viewer now too).
- *Committed-only counts.* `get_session_stats`, the SDK's usage and
  counters and the replayed events (`durableKey`s) stay the committed
  rows: the ordinary reopen counts its own lifetime only, DE44g's usage
  checks compare committed samples, and an imported row is no committed
  fact a client could skip by key.
- *JSON and print.* Unchanged: Pi's print and JSON modes show no earlier
  messages on a resumed session (JSON writes the session header and this
  run's events, `agent_end` lists the run's messages; print writes the
  final answer), and neither does the ordinary executor. The rehearsal
  asserts that no imported text reaches the JSON stream.
- *Read once per binding.* RPC and the SDK facade read the history at
  open: the ordinary route takes no fork or switch, so the bound
  conversation, and with it the history, cannot change while they hold it
  (`pipy durable rpc` serves no fork command either). Viewers read it per
  request; the viewer proves the draft once and reads the route each time.
- *Passive viewer draft.* Before the first admission the viewer proves
  the same draft the writer would (`legacy_seed`), read-only, only while
  the route (read with `repair=False`, without settling) selects this path
  and names this stage's source and hash; otherwise, and when the route,
  import record or proof cannot be read, it shows no imported rows instead
  of failing the view. Reason: the viewer must never write, and a store
  the route does not select is not the session.
- *Review round 1.* The viewer resolves the seed's visibility from the
  conversation it bound at open (as `completed()` does), not the header's
  current one: a writer in another process may rebind the store to a fork
  that does not see the seed. An unusable lock directory
  (`WriterFenceUnavailable`) shows no draft like an unreadable route. The
  RPC table and the migration doc now say what counts the imported rows
  and that a seeded store keeps showing them after `reverse`.
- *Review round 4 (cumulative, simplified).* Any failure reading the
  import record or route (also a malformed record revision) shows no draft
  instead of failing the viewer's reads; `_stable` still rereads a read a
  commit tore. The read-only terminal's late prefix is a limit (4).
- *Review round 5 (disputed, reverted).* Round 4 also asked for a copy of
  the imported messages per SDK result (a caller mutating a tool result's
  `details` would change later snapshots); the deep copy then failed on
  deeply nested details that migration accepts, and the closed path still
  shared its last result. Reverted, not repaired further: the ordinary
  facade's `result_snapshot()` returns the same message objects on every
  call too, so sharing the imported prefix keeps the ordinary contract.
  Round 6: the SDK guide says the message objects may be shared and tool
  `details` are read-only; the suggested deep-nesting regression test is
  not added (nothing copies the prefix any more).
- *Limits (documented, not handled).*
  1. A compaction summary inside the imported branch is not listed (the
     ordinary `get_messages` lists it as a user message after the
     compaction's system checkpoint): it stays in the seed's data for the
     system prompt, the seed does not record where its checkpoint is, and
     the terminal does not paint it either (DE44f).
  2. A route the viewer cannot read (damaged, a directory a killed
     publisher left unreadable, an unusable lock directory) shows no
     imported rows before the first admission; the writer's open repairs
     or refuses it.
  3. A store whose history cannot be seeded lists no imported rows in any
     view (DE44f limit 7, now for every view); its writer refuses input
     with the reason.
  4. The read-only terminal reads the imported branch once, at connect: a
     viewer opened on a store before its migration is activated does not
     paint the branch when another process activates and seeds it later
     (reopen the viewer). Reason: the terminal paints in order and cannot
     insert the prefix above rows it already painted; the RPC viewer reads
     it per request and is not affected.

**DE44h — switch.** Change the one unset policy value. Repeat the selector
matrix and g's public smoke/crash paths with the variable absent, plus a
switch-0 new session and exact reopen of a switch-1 session. Record the
tested revision, pinned comparison, ordinary compatibility and independent
review. Update README, quickstart, session storage/tree, migration, SDK,
CLI/TUI/JSON/RPC, architecture and Unreleased with concrete start, reopen
and rollback examples. Report any remaining required refusal to its owning
slice before enabling the default. The final audit consumes the released
entry-point evidence; this change alone closes no parity row.

*Status (2026-12-13): implemented. The released default is the durable
policy (`session_policy.RELEASED_DURABLE_DEFAULT = True`); no refusal in
the table below blocks.* [Durable sessions by default](../sessions.md#durable-sessions-by-default)
· [Selection](../durable-session-selection.md#the-switch)

- *Tested revision.* Base `cad842cd` (origin/main, the DE44zi batch) plus
  this change; `prepare_loadout` beside `tool_search` with tools to load,
  beside durable code mode and in an SDK caller's tool still refuses
  there (DE44zj lands before the integration and owns those rows). The
  integrated revision is the coordinator's; DE45 audits the switch there.
- *Pinned comparison.* Pi durable 1.5.0 at `f9a26365`, run by the
  reference runner (`docs/durable-reference.md`,
  `scripts/durable_reference/`). The switch changes one policy constant
  and no durable semantics, so the pinned comparisons, the coverage
  contract (`tests/fixtures/durable/coverage.json`) and the DE45d receipt
  stand unchanged; only the manifests' source digests were recomputed.
- *Ordinary compatibility.* Unchanged from the DE44a–zi evidence, now with
  the variable absent: `test_durable_default_switch.py` (print, JSON, RPC
  selection, the terminal binding and the SDK create durable sessions
  without the variable; `--no-session` runs on Memory; a switch-0 new
  session is a JSONL tree on the legacy executor; a switch-1 store reopens
  exactly with the variable absent and under `0`; with it absent the
  JSONL latest asks for a choice before any write and a deliberate
  `--session` of the tree keeps the legacy executor; a live `ProviderPort`
  refuses `provider` naming `PIPY_DURABLE_DEFAULT=0`), the selector matrix
  of `test_session_selection.py` under `0`, `1` and absent (`POLICIES`,
  each test given the policy an entry point reads), and DE44g's fresh and
  migrated rehearsals (`test_adoption_rehearsal.py`, every mode in its own
  process, the TUI in a PTY, the SIGKILL cuts, the competing writer, the
  viewer, migration and reverse) with the variable set and absent; the
  kill-switch steps keep `0`. The new tests fail on the base revision (the
  selector rows for `absent` adapt to the policy read, so the pinned
  switch test is the one that fails there).

#### DE44h refusal table

Every named refusal and documented limit left on the ordinary routes
before the switch, with its owner and why shipping the default with it is
acceptable (updated at the integration after DE44zj, DE44zk, DE44zm, DE44zn
and DE44zl, which lifted the editor's built-ins, `!` lines, a start
without a provider and most of `prepare_loadout`). *Before write* means the refusal names its capability and a
next action (a start's also `PIPY_DURABLE_DEFAULT=0`) before any session
file, store row, provider call or tool effect; a refusal at an existing
store's open says what it precedes.

| Item | Behaviour under the default | Owner | Verdict |
| --- | --- | --- | --- |
| `prepare_loadout` beside both durable code mode and tools to load whose presenter changes `codemode`, an SDK caller's own `reaches_tools` (DE44zj limits 1–3; the rest of DE44zb limits 1–3 runs since DE44zj) | `reaching_tools`, before write | a later DE44 slice | ships: named; `-ne`, another selection or `0` runs the workflow |
| A custom message without a routing, or `triggerTurn` while a run executes (DE44zg limit 1, decided by DE44zi) | dropped with its own notice, nothing stored | coordinator decision 2026-12-13 | ships: the ordinary session gives it two meanings; the drop is announced |
| `before_agent_start` beside listed MCP servers (DE44zc limit 2) | `extension_hooks` naming `--no-mcp`, before write | a later DE44 slice | ships: named |
| `mcp_servers_change` beside the built-in MCP (DE44zc limit 3) | `extension_hooks` naming `--no-mcp`, before write | a later DE44 slice | ships: named |
| `before_agent_start` with a model taking mid-conversation system messages (DE44zc limit 6) | `extension_hooks` at the start; RPC `set_model` answers it and changes nothing; a later prompt refuses before its admission | a later DE44 slice (generation request phase) | ships: refused before any admission |
| A tool a hook handler registers after the open (DE44zc limit 5) | `ExtensionCapabilityError` in the handler | DE44p successor (live tool registry) | ships: named at the call, nothing registered |
| A model of an extension provider the extension does not list, or a built-in row whose provider an extension registers (DE44zd limit 4, DE44za) | `extension_providers`, before write | DE38 models | ships: named |
| An extension provider's model on the explicit `pipy durable` commands (DE44zd limit 2) | `incompatible` | explicit commands, not an ordinary route | ships |
| `/mcp login`, `logout`, `reconnect` in print and JSON (DE44zh limit 1) | `commands`, before write | a later DE44 slice | ships: named |
| A changing `/mcp` form while a run or compaction is live or queued; an idle compaction while kept inputs and a change wait (DE44zh limit 7) | refused by name; `incompatible` before write | a later DE44 slice | ships: named |
| A rebinding the open's refusals refuse (DE44zh limit 2) | keeps the bound catalog, says so on stderr | a later DE44 slice | ships: announced |
| `ctx.append_entry` data no store keeps; an entry before a migrated store's seed; a hooked custom message referencing images (DE44zi) | refused or dropped by name | DE44zi (decided) | ships: named |
| A fork, clone or reverse export of a custom record or entry (DE44zf limit 3, DE44zg limit 3, DE44zi limit 3) | the child draws it as a user message or lacks the entry; reverse export `unrepresentable` | DE41 export | ships: the export refuses by name; a child sends the same requests |
| Order of an RPC client's lanes against extension lanes (DE44zi limit 1) | admitted as the route admits it | a later DE44 slice | ships: every input runs once; only the order of simultaneous queues can differ (documented) |
| Next-turn messages in every later request (DE44zf, DE44zi limit 2) | sent with every later request | — (decided) | ships: the meaning of Pi and of a resumed ordinary session |
| `ctx.append_entry` returns no ID, commits after an admitted run (DE44zi limit 3) | documented | a later DE44 slice | ships: no request carries an entry |
| Registration change timing, a transition keeping MCP registrations without a handler, the `preamble` section (DE44zc limits 4, 7, 8) | documented | a later DE44 slice | ships: tools change at run boundaries (DE44p); requests are the ordinary ones |
| Presentation within one open, a migrated hidden declaration, code mode `only` description, presentation change across a kill, a hidden `direct` tool, a shared script identifier (DE44zb limits 4–7, 9, 10) | at the next boundary; `imported_tools`/`codemode` refusals before write; Pi durable's code mode text and table | a later DE44 slice | ships: named where refused, Pi durable's meaning elsewhere |
| Provider request hooks' context, their queued messages, a withheld tool's error text, the accepted-message fallback (DE44ze limits 1–4) | no UI or model runtime (`has_ui` false); messages dropped with the notice; `tool_unavailable` text | a later DE44 slice | ships: the call still fails as a refused call; drops are announced |
| `/mcp` inline steps, `get_available_models` only on the ordinary route, `set_model` without the listing check, `set_thinking_level` on a model without reasoning, a second RPC lifetime in one process (DE44zh limits 3, 4, 6, 8) | documented | a later DE44 slice | ships: the first three change no stored history wrongly, the last is not reachable from the CLI (one process per lifetime) |
| The line mode's command echo on a non-terminal stdin (DE44za limit 6) | presentation | — | ships |

Earlier named refusals still in force (no blocker list names them; listed
so the table is complete for an ordinary user):

| Item | Behaviour under the default | Owner | Verdict |
| --- | --- | --- | --- |
| No configured provider on the interactive start: it starts without a store until `/login` and `/model` chose a model (DE44zk); there is no offline fake model, so a prompt waits with a notice (DE44zk difference 1); print, JSON, RPC and the SDK keep `provider` before write (DE44d, DE44zk limit 2) | a notice, nothing written; `provider` before write elsewhere | DE38 models (a durable fake construction) | ships: named with the flags and settings to set; the quickstart's offline smoke and the SDK examples select `0` |
| An SDK caller's live `ProviderPort`, plain tool ports, `tool_search=True` (DE44c) | `provider`, `tools`, `tool_search`, before write | by design (recovery reconstructs the provider); `tool_search` a later DE44 slice | ships: named with `DurableProviderProfile` and `0` as next actions |
| `/import` on the durable terminal and line mode (DE44zn) | a notice naming why, nothing written | a later slice (an import is a migration under the durable policy) | ships: named; `pipy durable migrate` or `0` imports |
| `/reload` keeps the bound extensions and MCP servers (DE44zn) | reloads settings, keybindings, resources and models; says what it kept | a later slice | ships: announced; `/mcp` rebinds MCP servers |
| `/export` without record times, compaction summaries, model or level changes and labels; a migrated store's JSONL export; an RPC `bash` record (DE44zn limits) | left out or refused by name | DE41 export | ships: named; HTML and `/share` work |
| A `!` line typed while a run executes starts after it; a `/clone` or `/fork` child draws a shell entry as prompt text (DE44zl differences and limit) | documented | a later slice | ships: the child sends the same requests |
| Built-ins other than those DE44zk, DE44zm, DE44zn and DE44zl run, and every built-in on the explicit `pipy durable tui`; a positional unclaimed `/name` (DE44m) | a notice, nothing sent; `commands` before write for a positional one | a later slice | ships: named |
| A store `pipy durable` created with tools; a JSON history the projection cannot show (DE44c, DE44d) | `tools`, `json_events` at the open: before admission, provider calls and the activity marker (the open's own recovery repairs may persist, as for every open) | — | ships: named; nothing of the refused request is written |
| `--goal`, `--slug`, `--root` on the interactive start (review round 1) | `workflow_record`, before write: a durable session writes no `pipy-session` workflow record (DE39, DE45d) | — (by design) | ships: named; the ordinary start wrote a record these options name |
| `--verbose` on the interactive start (review round 1) | runs, with one stderr line that no startup chrome is drawn | DE44f limit 5 | ships: announced |
| A JSONL latest under `-c` (DE44a) | `legacy_choice_required` before write | — (selection safety) | ships: `--session`, migration or `0` |

Worker decisions (DE44h):

- *The suite keeps the legacy executor explicitly.* `tests/conftest.py`
  sets `PIPY_DURABLE_DEFAULT=0` for every test (`_legacy_session_policy`,
  through `monkeypatch`): the ordinary suite injects live `ProviderPort`s,
  the fake provider and JSONL trees, which is the rollback executor's
  contract, and the pin also keeps a developer's exported value out.
  Tests of the durable policy set `1` or delete the variable themselves; a
  child process given a fresh environment (the rehearsal, `TuiChild`) runs
  under the released default unless it passes the variable.
- *Adapted tests, each deliberately.* The fixtures of the 20 ordinary-route
  files in `tests/durable` that deleted the variable to mean the legacy
  reference (`test_ordinary_*` and `test_durable_migrate_cli.py`) now set
  `0`: their comparisons need the legacy side, and tests that set `1` are
  unchanged. `test_legacy_policy_keeps_the_ordinary_print_run`,
  `…_ordinary_tui`, `…_ordinary_lifetime` and `…_ordinary_server` assert
  the legacy route under `0` only (absent is durable, covered by the new
  file); `test_an_existing_store_opens_durably_under_every_policy`
  (headless, SDK) now deletes the variable for its `None` case, so the
  absent case is really absent; the switch test pins
  `RELEASED_DURABLE_DEFAULT is True`. Without these, the switch failed 14
  tests in the first eleven of these files alone, each on the legacy side
  of a comparison or a legacy-policy assertion.
- *Fake provider stays legacy.* A durable fake would need a durable
  construction authority for a test double; the default refuses
  `provider` with the next action instead (decided; never a silent
  fallback to the other executor, design decision 4). The quickstart and
  README smoke test, the two SDK examples (`docs/examples/`) and the
  parity score (`scripts/parity_score.sh`) and the parity conformance
  scripts that drive ordinary routes (`scripts/parity_checks/*`, `main`;
  review round 1) select `0` unless the caller sets the variable, since
  they demonstrate or score the live-provider executor.
- *Options the durable terminal does not honour (review round 1).* The
  ordinary interactive start writes a `pipy-session` workflow record named
  by `--goal`, `--slug` and `--root`; durable code writes none, so given
  ones refuse `workflow_record` before any write
  (`tui_durable._check_workflow_record`) instead of being dropped.
  `--verbose` forces the ordinary startup chrome, which the durable
  terminal does not draw (DE44f limit 5): it runs and says so on stderr
  (refusing a display flag would block a start for nothing). Print, JSON
  and RPC write no workflow record on either route.
- *Review round 1 (`gpt-6.2-sol` high, from `cad842cd`): 9 Warnings, all
  accepted.* Behaviour: `--goal`, `--slug` and `--root` were dropped on the
  durable terminal (now `workflow_record`), `--verbose` was ignored
  silently (now announced), and the standalone parity conformance scripts
  refused `provider` (now `0` unless set); each repair has a test failing
  without it (the scripts were run standalone). Docs: the SDK lifecycle,
  `--no-session`'s request material, shell-safe placeholders, refusals at a
  store's open (`json_events`), legacy-only editor commands in the
  quickstart and the fake default in the provider guide and `--help`.
- *Review round 2 (repair delta): 4 Warnings.* Accepted: an explicit
  `--slug native-repl` passed the check (the parser default is now `None`,
  the record label still `native-repl`; regression test), the provider
  guide's no-write promise (a trust choice answered at startup is kept, as
  in a legacy start) and the SDK sentence (without an injected `tree`).
  Disputed: the `-r` picker's rename or delete before a `workflow_record`
  refusal is an edit the user asked the picker for, kept as in a legacy
  start whose later startup refusal follows the picker too; the refused
  start itself writes nothing.
- *Review round 3 (repair delta): 2 Warnings, both accepted, no further
  round (no Critical).* The round-2 `args.slug or "native-repl"` made an
  explicit empty `--slug` take the default label under `0` (it failed
  before); only an omitted one does now (regression test fails without
  it). The provider guide states that the `provider` refusal precedes
  prompt admission (print may already have read a piped prompt).
- *Limits (documented, not handled).*
  1. Everything the tables above list ships as documented; DE44zj lifts
     the three `prepare_loadout` rows before integration.
  2. A first start without a configured provider refuses `provider` where
     the legacy executor answered with the fake; the message names the
     flags, the settings and `0`.
  3. The ordinary non-durable test suite exercises the rollback executor;
     the durable default is exercised by `tests/durable` (explicit `1`,
     the absent variable in the files named above).

**DE44i — ordinary model tools.** Give the durable product loop the
ordinary loop's two tool stops (50 invocations per submission, a stop on
the third malformed call in a row) as a policy of the ordinary binding
only, stored durably so a reopened run counts the same way, and declare
them as a difference from Pi. Bind the default built-in tools on the
ordinary SDK (`tools=None` and registrations), print/JSON, RPC and TUI;
drop the `--no-tools` requirement, keep extensions and MCP refused.
Update DE44g's rehearsal to run one tool call per mode. Test Memory and
SQLite, reopen, and a SIGKILL inside a tool wherever a route reaches it.

*Status (2026-12-10): DE44i implemented.* [Ordinary tool stops](../durable-tools.md#ordinary-tool-stops-de44i)
Tests: `tests/durable/test_ordinary_tool_stops.py` (built-in tools,
budget, malformed stop and its reset on Memory and SQLite; the explicit
SDK keeping Pi's behaviour; a reopened store counting the same way in the
explicit SDK; a SIGKILL inside a tool keeping its budget place and one
between malformed calls keeping the streak), new cases in
`test_ordinary_sdk.py`, `test_ordinary_headless.py` (print and JSON with
tools; print SIGKILLed after a bash effect, recovered by JSON),
`test_ordinary_rpc.py` (Memory and SQLite with tools; SIGKILL during an
active bash call, reconnected under `0`), `test_ordinary_tui.py` (the
stops stored; a PTY kill after an unsafe bash effect, continued with
`-c` under `0`) and `test_adoption_rehearsal.py`. Worker decisions
(DE44i):

- *Stored policy, not a process flag.* The ordinary binding writes the
  session document `pipy.tool-stops` (`{"budget": 50, "malformed": 3}`)
  in the store's creation commit (`create_session_store(...,
  tool_stops=True)`, `create_memory_product_session(tool_stops=True)`).
  Every opener applies a stored document, the explicit SDK included, so
  a reopened run counts the same way whichever surface continues it; a
  store without it keeps Pi's behaviour. A flag per opener would let two
  surfaces count one run differently.
- *Budget in the call's first commit.* The budget is checked in the tool
  task's `call` phase read commit by counting the same generation's
  earlier model-issued tool tasks (IDs are in call order), so a call cut
  by a kill keeps its place and a reopen computes the same answer. A call
  past the budget settles as a Harness result `budget_exhausted`
  (`tool budget exhausted (limit <n>)`, the ordinary loop's text) before
  its arguments are checked, as the ordinary loop checks the budget
  first; the run continues so the model can answer.
- *Every model call takes a place.* Malformed and unoffered calls count
  too (the ordinary loop gives a malformed call no slot). Counting task
  rows is simpler and exactly reproducible; the difference only moves the
  limit for a model that keeps sending broken calls, which the malformed
  stop ends first.
- *Malformed stop at round settlement.* The streak is computed from the
  generation's model-issued tool tasks in call order when a round
  settles, each call checked in this order: an interrupted ending resets
  it; an unoffered call is neutral (the ordinary loop's unauthorized
  call); a call-phase Harness result (receipt without intent) with one
  error diagnostic `tool_unavailable`, `blocked` or `budget_exhausted` is
  neutral; otherwise the stored `malformed_arguments` decides (the
  Harness's validation or the tool's own `ToolArgumentError` add one, as
  the ordinary loop counts; every other result resets it). At the limit the
  run ends like `turn_limit` (DE25b1): inputs `unanswered` with reason
  `tool_malformed` (new in `POLICY_REASONS`) and detail `3 consecutive
  malformed tool calls`, under `afterFailedRun`. Terminate takes
  precedence, then the malformed stop, then the turn limit.
- *Per generation.* Both counts are per run (generation), as Pi's
  `maxTurns` (DE25b1): a linked retry counts from its first call. The
  ordinary session carries the malformed streak into its next submission;
  a durable store does not, because a per-run count is recomputable from
  that run's tasks alone.
- *Tool binding.* `tools=None` binds the seven built-ins
  (`builtin_registrations()`), a mapping of `ToolRegistration` values
  binds those, `{}` none; plain `ToolPort` values still refuse `tools`
  (no recovery identity). An existing store opens only with its catalog,
  and a store with tools but without the stops (the explicit SDK's, or
  `pipy durable start`'s) refuses `tools` (`ToolCatalogNotBound`) under
  the lease, before any write, so an ordinary surface never runs tools
  without its stops.
- *CLI selection.* The routes bind the built-ins by default and `{}` for
  `--no-tools`; `--tools`, `--exclude-tools`, `--no-builtin-tools` and a
  `defaultTools` setting other than the built-ins refuse `tools`, a
  `--tool-budget` other than 50 refuses `tool_budget` (the stored budget
  is the ordinary default; a per-store budget would need a stored value
  every opener honours, which no surface asks for yet). `-ne` stays
  required on print and TUI (extensions and MCP are not bound); RPC never
  loaded extensions.
- *Same request.* The system prompt is the ordinary composition with the
  same tools (`ordinary_system_prompt(..., tools=...)`), so a new store's
  template lists the tools and, with tools, the skills the read tool can
  load, as the ordinary run's does.
- *Defect fixed (small and local).* Live inspection treated a pending
  unoffered tool task as not executable, so `resume` stopped `held` and
  the ordinary `submit` raised `durable run is held` for a round with an
  unoffered call. `inspection_support.py` now treats an unoffered call as
  executable when the snapshot does not authorize its tool (the call
  phase settles it `tool_unavailable`).
- *Review round 1.* The stop applies when the streak reaches the limit
  at any call of the round, not only at its end (a valid call after the
  third malformed one in the same round ran, cleared the streak and let
  the model get another request). Malformed is read from the stored
  outcome's `malformed_arguments`, not from a diagnostic code, which a
  successful tool may report itself; a neutral Harness result is
  recognised by its shape (no output, its one coded diagnostic; replaced
  in round 2 by the receipt's missing intent).
  `--no-skills` reaches the composed prompt (it was dropped, so a global
  skill's description and path reached the provider) and refuses
  `no_skills` on an existing store, like `--no-context-files`. The tool
  flags refuse as given (`--tools ''`, `--exclude-tools ''`, `--no-tools
  --no-builtin-tools` normalized to a plain selection before). Tests: a
  valid call after the third malformed one, a tool's `ToolArgumentError`
  versus a reported `invalid_arguments` diagnostic, the explicit SDK with
  a valid call past the budget, the unsafe-effect kill recovered by both
  SDK styles, `--no-skills` with a global skill.
- *Review round 2.* A Harness result is recognised by its receipt: a call
  the Harness decided in the call phase has no intent, a call the tool ran
  has one, so a tool that returns no output and reports a `blocked` (or
  other neutral) diagnostic resets the streak instead of posing as a
  refusal. The tool flags are checked as given before any normalization
  (`--tools read,+write` raised a generic error before the `tools`
  refusal); `bound_tools` no longer normalizes at all. The recovery test
  also counts invocations, not only applications by key.
- *Review round 3.* An `afterTool` hook can turn the Harness's
  `invalid_arguments` refusal into a success, which drops the diagnostic
  but keeps the stored `malformed_arguments`; a call-phase result is
  therefore classified by that flag too: neutral when unoffered or when
  its one error diagnostic is `tool_unavailable`, `blocked` or
  `budget_exhausted`, else malformed by the flag. Test: an ordinary store
  reopened by the explicit SDK with such a hook (a result over the inline
  limit).
- *Review round 4 (simplified).* One order for every call: an interrupted
  ending resets (also an unoffered call cut off at the restart limit
  before it was refused), an unoffered call is neutral whatever a hook made
  of its result (a short hook result has no receipt), a call-phase result
  with one neutral error diagnostic is neutral, otherwise the stored flag
  decides. Tests: the hook case with a short and a long result and with an
  unoffered call between malformed ones; an unoffered call killed in its
  call phase and ended at the restart limit.
- *Rehearsal.* The fixture wire answers a request that offers tools with
  one `ls` call first and the prompt after its result; a held prompt is
  held at that second request, so the TUI and RPC kills happen after
  their tool ran. The migrated path stays on `--no-tools` (limit 4).
- *Limits (documented, not handled).*
  1. Differences from the ordinary loop: a malformed call takes a budget
     place; the calls after the third malformed one in the same round
     still run (a Pi round is atomic) before the run ends; the streak does
     not carry into the next submission, and a linked retry counts anew.
  2. Only the default built-in set or none: tool filters, another
     `defaultTools` setting, `--tool-budget` other than 50, extension and
     MCP tools, codemode, tool search and subagents refuse or stay
     unbound. Each blocks DE44h for a workflow that uses it. *Resolved
     by DE44l for extension and MCP tools and the tool flags, and by
     DE38c1 for codemode; extension hooks and commands, `--tool-budget`
     and the SDK's `tool_search=True` still refuse (DE44l limits).*
  3. A store the explicit SDK or `pipy durable start` created with tools
     has no stops and refuses on the ordinary routes (`tools`); continue
     it with `pipy durable`.
  4. `pipy durable migrate stage` binds the explicit SDK's tools (built-in
     plus extension and MCP tools, no stops): an ordinary route continues
     a migrated session only when it was staged with `--no-tools` and is
     opened with `--no-tools`. Blocks DE44h for migrated sessions that use
     tools; owner: the migration command (DE44b). *Resolved by DE44k for
     the built-in tools: a stage stores the stops; extension and MCP tools
     a stage binds still differ from the ordinary routes' catalog (limit
     2).*
  5. A recovered earlier run that fails (for example `tool_malformed`)
     leaves a newly admitted input unstarted: `submit` reports `durable
     submission did not settle` (DE44d limit 5).
  6. An offered tool that does not resolve settles `tool_unavailable`
     with the malformed flag set (pre-DE44i behaviour); when an
     `afterTool` hook turns that result into a success, the call counts
     as malformed (only the explicit SDK installs hooks; the ordinary
     routes bind none).
  7. The snapshot's malformed-argument fields stay at their defaults
     (DE44c limit 2), and the ordinary tool-result image normalizer's
     `images.autoResize` setting is not applied (the durable binding takes
     no settings).

*DE44h blockers after DE44i:* the imported history outside the terminal
(DE44g limit 2, closed by DE44j), live provider evidence (DE44g limit 8),
migrated sessions with tools (limit 4 above, resolved by DE44k), and every
refusal by name that an ordinary workflow uses: extensions, MCP and other
tool selections (limit 2), settings and resources (DE44c limit 6), forks,
names and session transitions (DE44a2), busy input and streaming in the
terminal (DE44f limits 3–4).

**DE44k — migrated sessions get the ordinary tool stops.** `pipy durable
migrate` (DE44b) stages a store without `pipy.tool-stops`, so an ordinary
route opens a migrated session only without tools (DE44i limit 4). Make
the migration write the same document the ordinary binding writes, with
the same values and in the commit that binds the session, so the ordinary
routes open a migrated store with tools; reversal leaves no stale binding
behind. Extend DE44g's rehearsal so the migrated path runs one tool call
per mode. Test Memory and SQLite, reopen, and a cut between activation and
the first tool call.

*Status (2026-12-10): DE44k implemented.* [Migrated sessions](../durable-tools.md#ordinary-tool-stops-de44i)
Tests: `tests/durable/test_migrated_tool_stops.py` (the stage's document
equals the ordinary SQLite and Memory bindings' and shares the import
record's commit; the ordinary SDK runs tools on a migrated session under
the stored budget and the explicit SDK reopening it counts the same way;
the malformed stop ends a migrated run; a SIGKILL right after activation,
then the first tool round under the stops; reverse of an unchanged store
and a second activation keep one document, reverse after a tool round
exports it and the tree continues natively; an invalid stored value
refuses validation) and `test_adoption_rehearsal.py` (the migrated path
staged with the built-in tools: one `ls` call in the SDK, RPC before its
kill, JSON, print and the TUI, five results exported by reverse).
Worker decisions (DE44k):

- *Written in the stage's creation commit, not at activation.* Activation
  commits nothing to the store: its cut is the route record, a separate
  file, published after the stage is validated byte for byte. The one
  store commit that binds a migrated session is the stage's creation
  (header, import record, rows), and the stops join it
  (`session_migration._write_stage`), as the ordinary binding writes them
  in a store's creation commit. Activation selects that commit
  unchanged, so no route ever selects a store of this version without the
  stops, and a cut between activation and the first tool call (or
  anywhere else) needs no repair. A store write at activation would add a
  commit between validation and the route, leave a stage with the stops
  but no route on a cut, and move the sequence reverse compares.
- *Always, with or without tools.* The ordinary binding stores the stops
  whatever it binds (`--no-tools` included); a stage does the same, so a
  migrated session is an ordinary session wherever it is opened. Every
  opener applies them, the explicit SDK and `pipy durable` included, as
  for an ordinary store (a migrated tree came from the ordinary loop,
  which had these stops).
- *Validation accepts the document, valid or refuses.* `check_exact_import`
  admits `pipy.tool-stops` beside the header and the import when its value
  is valid (`tool_stops.stored`), and refuses any other value as damage
  (`destination is not a valid staged store`). It does not require the
  document, so a stage written before DE44k still validates, activates
  and reverses; it keeps Pi's behaviour (limit 1).
- *Reversal.* Nothing to undo: the document belongs to the store's
  binding, never to the tree. Reverse exports only entries; the retained
  store keeps its one document; a second activation of an unchanged store
  selects it again with the same document and writes no second one.
- *Memory.* Migration is SQLite only (DE41 stages need SQLite); Memory is
  covered by the ordinary Memory binding writing the same document as
  the stage.
- *Limits (documented, not handled).*
  1. A stage written before DE44k has no stops: an ordinary route or the
     ordinary SDK opens it only when its stored and the requested tool
     catalogs are both empty (`--no-tools` or `tools={}` at stage and at
     open); a stage with tools refuses `tools` (DE44i limit 4).
     Reverse it (if activated), remove the stage and stage again.
  2. Extension and MCP tools: `stage` binds `pipy durable start`'s tools,
     the workspace's extension and MCP tools included; such a session's
     catalog differs from the ordinary routes' built-ins and refuses
     `tools` there (DE44i limit 2). *Resolved by DE44l: a stage binds the
     ordinary catalog; a stage written before DE44l keeps the explicit
     host's catalog and refuses `tools` on the ordinary routes when it
     holds extension or MCP tools.*

*DE44h blockers after DE44k:* ~~live provider evidence (DE44g limit 8)~~
(closed 2026-12-11 by the live rehearsal, receipt
`de44g-live-receipt-v1.json`; its one difference, finding DE44g-L1, is fixed),
and every refusal by name that an ordinary workflow uses: extensions, MCP and
other tool selections (DE44i limit 2, also for migrated sessions, DE44k
limit 2), settings and resources (DE44c limit 6), forks, names and
session transitions (DE44a2), busy input and streaming in the terminal
(DE44f limits 3–4).

**DE44l — extension, MCP and tool selections on the ordinary entry
points.** Lift the extension, MCP and `--tools`/`--exclude-tools`/
`--no-builtin-tools` refusals on print, JSON, RPC, the SDK and the
terminal under the durable policy. The routes bind the catalog the
non-durable ordinary routes bind, for fresh and migrated sessions, through
the explicit durable host's adapters (`durable/tool_adapters.py`,
`durable_host_agent.py`, DE34d), not new machinery. Tests: Memory and
SQLite, reopen, a cut between binding and the first extension or MCP call;
extend DE44g's rehearsal by one extension and one MCP tool call per mode.
A part that needs a larger design is recorded as a named DE44h blocker.

*DE44h blockers before DE44l (re-derived on main 39e1cd1e, 2026-12-11,
from the refusals the ordinary routes raise under
`PIPY_DURABLE_DEFAULT=1`):*

1. Extensions, MCP and tool selections (DE44i limit 2, DE44k limit 2):
   print, JSON and the terminal refused `extensions` without `-ne` and
   `tools` for `--tools`, `--exclude-tools`, `--no-builtin-tools` and a
   `defaultTools` setting other than the built-ins; RPC refused `tools`
   and `resources` for `-e` and extension flags; the SDK refused
   `resources`, `mcp`, `codemode` and `tool_search`; a migrated stage
   with extension or MCP tools refused `tools` on every ordinary route.
2. Settings and resources (DE44c limit 6): the SDK's `settings`;
   `resources` for skills, prompt templates and themes (SDK, RPC,
   terminal); RPC `provider` without explicit flags (settings defaults),
   `trust`, `models`, `system_prompt`; `api_key`; the prompt flags
   (`system_prompt`, `append_system_prompt`, `no_context_files`,
   `no_skills`) when continuing a store; the terminal's `input_runtime`;
   `tool_budget` other than 50; commands and file references in prompts.
3. Forks, names and transitions: DE44a2 is implemented; a child still
   refuses (`not_supported`) a history with tool calls, compaction,
   labels or a migrated store, and RPC `get_tree` answers `unsupported`
   (DE44e limit 3).
4. Busy input and streaming in the terminal (DE44f limits 3–4): no
   steer/follow-up while a run executes, answers shown when committed.
5. RPC image attachments are refused before admission (DE44e limit 5).

*Status (2026-12-11): DE44l implemented.* [The ordinary tool catalog](../durable-tools.md#the-ordinary-tool-catalog-de44l)
Tests: `tests/durable/test_ordinary_extension_catalog.py` (print on
Memory and SQLite offers the built-ins, the extension tool and the direct
MCP tool and runs each once, the store keeps the implementations and a
reopen offers the same set without new calls; JSON with ten flag sets
including `-ne`, `-ne -e builtin:mcp`, `--no-mcp`, `--no-tools` and
`--tools *` with `tool_search`; a `defaultTools` setting; an explicit
extension path with its flag and an unknown flag; refusals of
`codemode` and `extension_hooks` before any file; reopening with another
catalog refuses `tools` with the store unchanged; a SIGKILL at the submit
entry (`bound`) and at the first tool-call commit, recovered by JSON with
each tool run once; the SDK's catalog equals the ordinary SDK's request
declarations and system prompt, without MCP binds the extension only,
opens a print store only with the same MCP option, and still refuses
skill resources; RPC on Memory and SQLite), `test_durable_migrate_cli.py`
(the stage binds the ordinary catalog and closes it; an extension with
hooks refuses the stage), `test_legacy_reverse_export.py` (a tool result
with structured content exports without it on Memory and SQLite) and
`test_adoption_rehearsal.py` (one `ls`, one `greet` and one
`mcp__srv__echo` call per mode on the fresh path and the migrated path,
each counted once by the extension's log and the server's record across
the TUI and RPC kills; the migrated path also without extensions, which
reverses as before). Worker decisions (DE44l):

- *One binder over the explicit host.* `ordinary_catalog.bind_catalog`
  runs the ordinary selection (`NativeToolCapabilities` over the built-in,
  extension and MCP ports, the filter options, `defaultTools` through the
  production registry, built-in extension switches) as the `select`
  filter of `open_host_agent`, which gained `resources` (`-ne`, `-e`,
  extension flags), `mcp` (on/off), `select`, `builtins` and `sections`.
  Kept: a tool the model calls directly when the selection declares it;
  a deferred tool when the filters keep it registered and the selection
  declares `tool_search`; no code-mode tool. `tool_search` is bound
  exactly when the selection declares it (review round 1).
  The tool adapters, tool search installation and implementation
  revisions are the explicit host's (DE24e2a/c, DE34d).
- *Built-in tools as registry tools.* With an agent the generation offers
  only the registry's tools, so the selected built-ins are registry tools
  of a first `pipy.builtin` extension whenever any extension or MCP tool
  (or tool search) is bound. Without one no agent is bound and the store
  is exactly a DE44i store (construction built-ins, `tools=None` for all
  seven), so DE44i stores keep opening.
- *The ordinary system prompt as a prompt section.* With an agent the
  generation sends the agent's prompt only (it drops the request
  template's). `pipy.builtin` carries one untagged section that renders
  the stored template's system prompt, and the `mcp` extension adds the
  ordinary `<mcp_servers>` section when the manager lists one; the SDK
  parity test compares declarations and system prompt with the ordinary
  SDK. Adding the section only when a server is listed keeps sessions
  without MCP servers free of an agent (RPC clone and fork stay as
  before).
- *Refused by name, not dropped.* `codemode` (exact name in `--tools` or
  `defaultTools`; patterns bind the rest) waits for DE36. An activated
  extension that registers hooks refuses `extension_hooks`: running its
  tools without its hooks would change behaviour silently. An unknown
  extension flag fails as in the ordinary command (status 2).
- *SDK.* Without `settings` the ordinary SDK reads global extensions only
  (`project_trusted=False`) and starts MCP only with `mcp=McpOptions`;
  the durable SDK binds the same (`sdk_catalog`) and keeps
  `tool_search=False` (the ordinary SDK's default offers none). Extension
  options in `resources` are accepted; skill, template and theme options
  still refuse `resources`.
- *Migrated sessions.* `migrate stage` binds the ordinary catalog with the
  default flags instead of the explicit host's, so the ordinary routes
  continue a migrated session with its extension and MCP tools; the
  stage refuses what the binding refuses (`unsupported`).
- *Reverse export and structured content.* The rehearsal found that
  reverse refused every MCP result: its `structured_content` has no
  native field. Pi keeps `structuredContent` on the tool result and
  leaves it out of the message it stores, so the export writes the
  result without it and compares the requests without it (no provider is
  sent it).
- *Lifetime.* The catalog (extension runtime, MCP servers) is opened
  before any store write and closed after the product session; a refusal
  closes it. Terminal notices go to stderr until the terminal paints,
  then to the transcript.
- *Review round 1 (gpt-6.2-sol, base 39e1cd1e): 3 Critical, 8 Warning.*
  Accepted and repaired with regression tests in
  `test_ordinary_extension_catalog.py` and `test_durable_migrate_cli.py`:
  (1) the durable routes resolved project trust without a global
  extension's `project_trust` decision, so they could load project
  extensions the ordinary start denies; they now call the ordinary
  startup resolution (`headless_durable._settings`, also for RPC and the
  terminal); a cost: global extensions activate twice when an extension
  decides. (3, 4) an agent plans its own sections and tools against the
  replayed branch, so a migrated branch with system messages lost its
  imported prompt sections (and saved MCP declarations failed the seed
  proof after activation); the stage now refuses extension or MCP tools on
  such a branch before any store exists (limit 7). (5) the MCP group was
  named `mcp` like a possible workspace extension `mcp.py`, which
  replaced it; the ordinary routes use `pipy.mcp` and refuse an extension
  named `pipy.builtin` or `pipy.mcp`. (6) extension activation reserved
  only the production names; the SDK caller's `tools` names are reserved
  too, as in the ordinary SDK. (7) `tool_search` followed the explicit
  host's rule (installed for any deferred tool) where the ordinary
  selection left it off (`-ne -e builtin:mcp`, the SDK); it is bound
  exactly when declared. (8) MCP resource tools were dropped silently;
  they refuse `mcp_resources` when declared (no registry form, limit 4).
  (9) a configured server's section alone bound an agent; only a tool
  does now, and code-mode tools (unreachable without code mode) are not
  bound. (10, 11) docs: recovery of unsafe extension and MCP calls
  (`interrupted` with an uncertain result) and a consistent example.
  Disputed in part (2): the catalog check compares names, declarations
  and implementation revisions, as the explicit host's (DE24e2a); a
  changed handler or exposure with the same declaration is not detected.
  Hashing extension code or MCP routing into the revision would change
  the explicit stores' catalog identity; documented instead (limit 1).
- *Review round 2 (gpt-6.2-sol, base d9a2874c): 6 Critical, 4 Warning.*
  Accepted and repaired with regression tests (seven new tests, each
  failing on the round-1 commit): (1) the ordinary MCP discovery
  activates `tool_search` for a deferred server, which the selection
  skipped; `_ordinary_selection` runs `McpDiscovery` on its capability
  value (for `tool_search` only). The same discovery activates code mode
  for a `codemode` server when `autoEnableCodemode` is on, so such a
  server now refuses `codemode` (decided from the configuration and the
  filters, without the runtime probe: it refuses also where the ordinary
  session's probe would fail). (2) an SDK caller's or extension's
  `tool_search` counted as the built-in; the built-in is bound only when
  no other tool owns the name. (3) `migrate stage` resolved trust without
  the extension decision; it reads the settings of the ordinary print
  resolution (`headless_durable.resolved_settings`) for its catalog and
  profile. (4) the system-state check read the tree outside the fence and
  missed compaction checkpoints; `stage_legacy_session` checks the coding
  context of the snapshot it holds under the fence (`StageUnsupported`).
  (5) the RPC provider profile resolved trust apart from the catalog;
  `build_profile` takes the catalog's settings. (7) a resource tool name
  owned by another tool refused; only an unshadowed one refuses. (8) a
  resource tool `tool_search` could load (`--tools tool_search`, deferred
  server) was dropped silently; it refuses `mcp_resources`. (9) the
  pre-trust batch was dropped without disposal; it is disposed (the
  double activation stays, limit 8). (10) docs: the drift example.
  Disputed (6): the terminal runs `project_trust` hooks without a UI.
  DE44f limit 5 resolves the terminal's trust headlessly (no startup
  question); giving hooks a terminal UI before the durable terminal
  paints is the same open decision, recorded there (limit 8).
- *Review round 3 (gpt-6.2-sol, base ed5cc08a): 3 Critical, 4 Warning,
  all accepted; simpler design.* The selection now takes what the
  ordinary `tool_search` can load from the ordinary capability value
  (`loadable_tools`) instead of reconstructing it, and sees every
  extension tool name, `hidden` ones included. Repairs, each with a test
  failing on the round-2 commit: (1) code-mode tools the ordinary search
  can load (beside a deferred server, or with `--tools tool_search`) were
  dropped; they refuse `codemode` naming them. (2) an extension named
  `tool-search` suppressed the built-in search; the name is reserved on
  the ordinary routes. (3) a `hidden` extension `tool_search` owns the
  name in the ordinary registry; it keeps the built-in off. (4) a direct
  resource server under `--tools tool_search` refused although the search
  cannot load its tools; the check uses `loadable_tools`. (5) an extension
  or caller tool named `codemode` owns the name, so a code-mode server
  does not refuse. (6) offering `codemode` to the capability value probed
  the runtime for `--tools '*'`; code mode is no longer offered to it, its
  eligibility is decided from the built-in extension setting and the
  filters. (7) the route guides name the loadable resource case.
- *Review round 4 (gpt-6.2-sol, base 392c360d): 2 Critical, 2 Warning,
  all accepted; the last round (round 5+ only for a failed repair).*
  Repairs, each with a test failing on the round-3 commit: (1) a
  selection naming a deferred tool (`--tools +tool_search,+lazy`) is
  declared from the start by the ordinary session, while the durable
  binding offers it only after a search: refused by name
  (`deferred_tools`). (2) an extension tool with `reaches_tools` or
  `prepare_loadout` (an extension `codemode`), which ordinary discovery
  may activate and durable execution cannot run: refused by name
  (`reaching_tools`) while the filters keep it. (3) the reserved extension
  names are checked for every activated extension, also one without
  tools. (4) the route guides list the new `codemode` case and both new
  names. Each new refusal is a DE44h blocker under limit 4.
- *Limits (documented, not handled).*
  1. Catalog drift: a store opens only with its catalog, so continuing a
     session with other tool flags, without an MCP server it was created
     with, with a server that lists other tools, or after an extension
     tool's declaration changed refuses `tools`. A changed handler or an
     MCP exposure change with the same declaration is not detected (the
     next run uses what is configured then). Changing a catalog at a run boundary
     needs a design for stored offers and recovery. DE44h blocker; owner:
     the DE44i binding.
     *Resolved by DE44p: an ordinary store takes another catalog at the
     next run boundary; a store without ordinary stops still refuses.*
  2. Transitions of a session bound with extension or MCP tools: its
     prompt-section row (`pi.system`) is not a copyable message, so a
     fork or clone refuses `not_supported` (RPC `clone` answers it; the
     fork points stop before that row). DE44h blocker; owner: the DE44a2
     children. *Resolved by DE44q: the row is copied as prompt state.*
  3. Reverse of a migrated session that ran with extension or MCP tools:
     the durable request carries the agent's system row first, the
     exported tree would carry it after the imported history, so the
     export proof refuses (`the exported tree would send another
     request`) and the store stays selected. Exporting the row as the
     tree's system prompt, or dropping it with a proven equivalence, is a
     design decision. DE44h blocker; owner: the DE41 reverse export.
     *Partly resolved by DE44r, for branches with the ordinary system state:
     the export carries the agent's rows as native system messages where
     their entries stand, and the unchanged proof holds. A branch written
     before system messages still refuses (DE44r limit 5).*
  4. Not bound: codemode and code-mode MCP tools (DE36). *Resolved by
     DE38c1: durable code mode is installed where the ordinary session
     registers it, with the code-mode tools; still refused or unbound:
     `codemode.mode: "only"` and a `--tools` pattern that keeps
     `codemode` without naming it (DE38c1 limits 1–2).* Not bound:
     extension tools
     that reach other tools (`reaching_tools`), deferred tools a
     selection names (`deferred_tools`), extension hooks,
     commands (a `/` prompt refuses `commands`), providers, renderers and
     messages (DE36–DE38), MCP resource tools (`mcp_resources`), the SDK's
     `tool_search=True`. *Partly resolved by DE44v: `tool_call`,
     `tool_result` and `input` hooks run and an activated extension's
     commands are dispatched on every ordinary route; hooks for every
     other event still refuse `extension_hooks` (DE44v limit 1), `/mcp`
     still refuses `commands`.* *Narrowed by DE44z: hooks of every event
     run except `before_agent_start`, `before_provider_request`,
     `before_provider_headers` and `mcp_servers_change`; providers,
     renderers and messages and `/mcp` stay (DE44z limits 1–4).*
     *Partly resolved by DE44y: MCP resource
     tools, extension tools with `reaches_tools` and deferred tools a
     selection names are bound on every ordinary route; a tool with
     `prepare_loadout` still refuses `reaching_tools` (DE44y limit 5).*
     *Partly resolved by DE44zb: an extension tool with `prepare_loadout`
     is presented as the ordinary loop presents it, `codemode.mode:
     "only"` and a pattern that keeps `codemode` bind, and an extension's
     code-mode tool `tool_search` could load is bound deferred; a
     presenter beside `tool_search` with tools to load or beside durable
     code mode, and an SDK caller's presenting tool, still refuse
     `reaching_tools` (DE44zb limits 1–3).*
  5. Explicit host finding (not changed): `pipy durable start`, `tui` and
     `rpc` with extension tools offer only the registry's tools (the
     built-ins are hidden) and send no template system prompt. Changing
     it would change the catalog of existing explicit stores; recorded for
     the DE24e2c host.
  6. A stage written before DE44l with extension or MCP tools, and a
     store `pipy durable` created with them, keep the explicit catalog
     (and an extension tool with `default_active=False`, which the
     ordinary selection leaves out) and refuse `tools` on the ordinary
     routes.
  7. Migrating a branch with system messages (the ordinary loop's prompt
     sections and tool declarations) with extension or MCP tools: the
     bound agent would replace the imported sections and declarations, so
     the stage refuses `unsupported` (`--no-tools` stages it without
     tools). Keeping them needs the agent to adopt the imported system
     state. DE44h blocker; owner: the DE41 seed with the DE44l binding.
     *Resolved by DE44r: the agent's sections carry the ordinary loop's
     names, so it adopts the imported sections and declarations; an
     imported declaration the catalog does not offer refuses the stage
     (`imported_tools`).*
  8. Trust resolution: when the workspace has protected resources the
     global extensions activate twice (the `project_trust` decision's
     batch is disposed, the binding activates its own), and the terminal
     runs `project_trust` hooks without a UI (DE44f limit 5). A server
     with code-mode tools refuses `codemode` whether or not the code-mode
     runtime is available (no probe). *Trust part resolved by DE44u: the
     ordinary routes finalize the decision's batch (one activation) and
     the terminal gives the hooks its UI; `migrate stage` still activates
     twice (DE44u limit 2). The code-mode probe part stays.*

*DE44h blockers after DE44l:* settings and resources (DE44c limit 6:
the SDK's `settings`, skills, prompt templates and themes, RPC
`provider`/`trust`/`models`/`system_prompt`, `api_key`, the prompt flags
when continuing, `input_runtime`, `tool_budget`, commands and file
references); the unbound extension parts (limit 4: codemode, hooks,
commands, MCP resource tools, reaching tools, named deferred tools); catalog drift (limit 1); migrating a
branch with system messages with extension or MCP tools (limit 7); trust
hooks without a UI in the terminal (limit 8, with DE44f limit 5); children of sessions with tool calls,
compaction, labels, a migrated store or extension and MCP tools, and RPC
`get_tree` (DE44a2, DE44e limit 3, limit 2); reverse after extension or
MCP use (limit 3); busy input and streaming in the terminal (DE44f limits
3–4); RPC image attachments (DE44e limit 5).

**DE44m — settings and resources on the ordinary entry points.** Lift
the "settings and resources" refusals (DE44c limit 6) on print, JSON,
RPC, the SDK and the terminal, so they resolve exactly as the
non-durable ordinary routes do: the SDK's `settings`; skills, prompt
templates and themes; RPC `provider`/`trust`/`models`/`system_prompt`;
`api_key`; the prompt flags when continuing; `input_runtime`;
`tool_budget`; commands and file references. Reference: Pi durable 1.5.0
(f9a26365): harness settings (retry, compaction, stream, steering mode)
are read at each use; the per-conversation `pi.agent` state (model,
thinking level, instructions, tools, `maxTurns`) changes through
`configure` at run boundaries; sections are planned per generation.
Group by mechanism, reuse the ordinary startup resolution DE44l uses.
Tests: Memory and SQLite, reopen, fresh and migrated sessions, a cut
where a setting is captured; one rehearsal case per lifted group. A part
that needs a larger design stays a named DE44h blocker.

*Status (2026-12-11): DE44m implemented.* Lifted: the SDK's `settings`
and every `resources` option (skills, prompt templates, themes and their
switches); RPC `provider` (settings defaults),
`trust` (`--approve`/`--no-approve`), `models` and `system_prompt`;
`api_key`; the prompt flags when continuing a store (`system_prompt`,
`append_system_prompt`, `no_context_files`, `no_skills`);
`tool_budget`; skill commands, prompt templates and custom commands.
Kept as DE44h blockers: file references and `input_runtime` (below).
Tests: `tests/durable/test_ordinary_start.py` (continuing a store with
each prompt flag stores the start's prompt, equal to a Memory run's,
and keeps the earlier template under `bindings`; a reopen with the same
start writes nothing; the print route reads the project prompt under
its trust; `--tool-budget` on SQLite and Memory; skill and template
commands in print and JSON on SQLite and Memory, stored as the
expansion; an extension command refuses before any file; file
references still refuse; `--api-key` reaches the start and the profile
carries it as the runtime key; the SDK's `settings` and resources equal
the ordinary SDK's request; the SDK opens a store with its start; RPC
takes its start, provider defaults and trust from the ordinary
resolution, continues a store with its start's prompt and cycles the
`--models` scope; the terminal expands typed resource commands and
stores its start; a migrated store takes the start's prompt and reverses
as before; a SIGKILL after the start was stored and one after a run
seeded with the earlier prompt was admitted, each recovered by JSON in
another process with the run's seeded prompt) and
`test_adoption_rehearsal.py` (one case per lifted group, each mode its
own process: the prompt flags of print, JSON and RPC starts; the tool
budget of print, JSON and RPC starts with one built-in, extension and MCP
call per run; a prompt template in print and RPC; settings defaults,
`--api-key` and `--models` in RPC and print, with the key in no file and
no diagnostic). Worker decisions (DE44m):

- *One start per route, stored at the open boundary.* Every ordinary
  durable route composes an `OrdinaryStart` (`product_durable.ordinary_start`)
  from the ordinary resolution before any store write: the system prompt
  (`ordinary_system_prompt` over the prompt flags, context files and the
  resources `WorkspaceResources.discover` finds as `wiring.py` does), the
  tool budget, the skills and prompt templates a `/name` expands into,
  and the names of the extension commands. Its prompt and budget are
  stored through `DurableProductSession.configure(system_prompt=,
  tool_budget=)` (`native/durable/start_configuration.py`), Pi's
  `configure` with `instructions` and `maxTurns`: one plain commit when
  the store opens (no scheduler pause, which hung an RPC `-c`), together
  with any other configured field; an equal value writes nothing. A run
  seeded before keeps its template through the header's `bindings`
  (DE43c5), so recovery sends what it was seeded with; with an agent its
  system section renders that template in every round
  (`PromptInput.seed`). A prompt change commits under the product's
  control: an open scheduler is rebound to the new header (its recovery
  catalog), and a change while it runs work refuses `busy`. The ordinary session recomposes its prompt at every start; so
  does each durable start, also when continuing (the refusals of the
  prompt flags on an existing store are gone).
- *Tool budget per start.* `--tool-budget` writes the `pipy.tool-stops`
  budget, read at each call decision, so it holds from the next call on.
  A command-line start always names a budget (the flag, else the ordinary
  50, as the ordinary run uses 50). The SDK has no budget option and
  names none, so an SDK open keeps the store's budget (Pi's `configure`
  changes only what it is given; DE44i's stores with another budget keep
  it). A store without stops (no tools) is left alone.
- *Commands in the ordinary order.* Prompt mode (print, JSON, RPC
  `prompt`/`steer`/`follow_up`, the SDK, the terminal's initial
  prompt) follows `dispatch_prompt`: an extension command refuses
  `commands` (extension commands are not bound, DE44l limit 4), a skill,
  prompt template or custom command expands
  (`dispatch_resource_command(prompt=True)`) and the expansion is the
  admitted, stored input; other text is sent as it is. Typed terminal
  lines follow the ordinary order: built-in, resource
  (`dispatch_resource_command`), otherwise a notice; nothing is sent.
- *Startup resolution reused.* RPC resolves its profile with
  `headless_durable.headless_profile` under the catalog's settings, as
  print does: `defaultProvider`/`defaultModel`, the trust of
  `--approve`/`--no-approve` and the extension's decision, the clamped
  thinking level. `--models` becomes the settings' `enabledModels`
  (`_build_runtime_settings`) and scopes `cycle_model` (`isScoped`),
  and a model switch resolves through the same function. The SDK uses
  the caller's `SettingsManager` for its catalog, its start and
  `images.blockImages` (read at each request beside the profile's own
  policy).
- *`--api-key` as a runtime key.* As in the ordinary run it is the
  starting model's provider's key (`runtime_api_key_for`): the profile
  carries it in memory only and the store records only that a runtime
  key was used (the provider checkpoint's `runtime_override`); RPC's
  model list counts that provider's models as authenticated.
- *Themes.* The terminal applies the settings theme as the ordinary
  terminal does (`_apply_settings_theme_env`); print, JSON and RPC
  compose theme resources as the ordinary routes do, without a visible
  effect.
- *Transitions.* A session transition (RPC `new_session`,
  `switch_session`, `fork`, `clone`; the terminal's `/new`, `/resume`,
  `/fork`, `/clone`; the SDK's) stores the lifetime's start in its
  replacement, as an ordinary transition runs under the process's prompt
  and budget (review round 1).
- *Review round 1 (gpt-6.2-sol, base c62728bd): 5 Critical, 4 Warning,
  all accepted*, each repaired with a test in `test_ordinary_start.py`
  that fails on the round-1 commit: (1) with an agent the system section
  rendered the header's current template, so a run recovered after a
  later start sent the new prompt; `PromptInput` gained `seed` (native
  addition) and the section renders the run's seed. (2) the header is
  part of the recovery catalog, so after a prompt change an open
  scheduler refused the next run `incompatible`; it is rebound as after a
  model change, and a prompt change while it runs work refuses `busy`.
  (3) a refused model change had already stored the start; the start
  now commits with the settings or the rebind. (4) the SDK reopen dropped
  `load_context_files`. (5) the SDK's `images.blockImages` did not reach
  the provider; the profile reads it at each request
  (`settings_images`). (6) RPC's model list ignored `--api-key`. (7)
  transitions opened the replacement without the start (above). (8) a
  terminal line a skill cannot run passed through without the file
  reference check. (9) the extension command name ended at any
  whitespace; it ends at the first space, as the ordinary dispatcher's.
- *Review round 2 (gpt-6.2-sol, cumulative): 4 Critical, 1 Warning, all
  accepted*, each with a test that fails on the round-1 repair commit:
  (1) `PromptInput.seed` was the round's seed, which after a tool call
  holds the previous rendered prompt, so a section (the deferred MCP
  servers') was sent twice; it is the run's template (the generation's
  input) in every round. (2) the prompt commit and the scheduler's
  catalog were not serialized with run startup: a first `resume()` could
  capture the old header and install its scheduler after the change, and
  the next run refused `incompatible`; a prompt change now commits under
  the product's control (`_restart`), as a model change does, re-checking
  `busy` there. (3) a transition stored the start before the target's
  idle check, so a `busy` switch overwrote the target's prompt and
  budget; the start is stored once the target proved idle. (4) RPC's
  model list counted the runtime key for every provider; it counts it for
  the starting provider alone (`provider_configured`). (5) the session
  selection doc and the CHANGELOG distinguish a child's initial tool
  stops from the budget a transition then stores.
- *Review round 3 (gpt-6.2-sol): 3 Critical, 2 Warning, all accepted*,
  each Critical with a test that fails on the round-2 repair commit: (1)
  a prompt change with a profile, decided against a header a concurrent
  model change then replaced, dropped its profile; under the control it
  is decided again and becomes that model change (`_rebind_model`). (2)
  the control's imported-history gate closed an unseedable migrated
  store on the terminal's start; the start's path checks only `closed`,
  so such a store still refuses only input and execution. (3) RPC's
  model list compared the raw `--native-provider` spelling; it takes the
  catalog's name, as startup resolves it without regard to case. (4)
  docs: a refused switch stores no start (opening still touches the
  activity marker); a new sibling starts with the ordinary tool stops.
- *Review round 4 (gpt-6.2-sol): 2 Critical, 1 Warning, all accepted*,
  each Critical with a test that fails on the round-3 repair commit: (1)
  a start written to a migrated store before its first input moved the
  store's commit sequence, and reverse migration requires an imported
  store's writes to follow its seed. A start cannot seed the store
  itself (the header admits no seed entry without its admission), so
  the start configured before an import's first admission is held in
  memory and stored by that admission's commit together with the seed;
  an unseedable import (which refuses input and execution) stores no
  start, so the round-3 gate bypass is withdrawn. (2) RPC's key provider
  matched provider names without regard to case; it is the provider of
  the catalog row startup resolves (`find(provider, model)`), and a
  target gets the key only when its row is of that provider. (3) docs:
  the unseedable exception is for the start alone.
- *Review round 5 (gpt-6.2-sol): 4 Critical, 1 Warning; 3 Critical and
  the Warning accepted*, each accepted Critical with a test that fails on
  the round-4 repair commit: (1) a second start before the seeding
  admission replaced the pending one; each given field now replaces its
  pending value and a start equal to the committed one leaves nothing
  pending. (3) a scheduler opened before the seeding admission (a
  refused retry opens one) kept the old catalog; the next run, under the
  control with the scheduler paused, rebinds it first. (4) the RPC key
  owner came from a lazily loaded catalog and the target's row from
  another load; the owner is the startup profile's provider and
  `headless_profile` checks the exact row it builds the target from
  (`api_key_owner`). *Rejected (2):* the other configuration fields and a
  model change written before an import's first admission also make it
  unreversible, but that is DE43c5's `configure`, unchanged here; no
  ordinary route configures them at open (limit 4).
- *Review round 6 (gpt-6.2-sol): 2 Critical, 1 Warning, all accepted*,
  each Critical with a test that fails on the round-5 repair commit: (1)
  the seeding admission always changes the header (`legacy_seed`), so a
  scheduler opened before it is rebound at the next run whenever the
  store was seeded, not only after a prompt change. (2) a model change
  on an import not yet seeded wrote its own start and left the pending
  one for the seeding admission to restore; it writes at once (limit 4),
  so it takes the pending fields under its own and clears them. (3)
  docs: reversibility holds for an open with only a start.
- *Review round 7 (gpt-6.2-sol): 1 Critical, 2 Warning, all accepted*:
  (1) a model change cleared the pending start before its commit could
  still refuse (`incompatible`), losing it; it is cleared once the
  commit publishes, unless a later start replaced it (test fails on the
  round-6 repair commit). (2) docs: the product session, migration and
  RPC pages say which writes keep a migrated store reversible. (3) the
  model-change tests assert the committed start right after
  `configure(profile=…)`.
- *Review round 8 (gpt-6.2-sol, last round): 1 Critical, 2 Warning, all
  accepted*: (1) the pending start was cleared after the model change's
  commit released the Session line, so a settings-only change queued on
  the line could copy it and the seeding admission then overwrote the
  model change's start. Simpler design: the model change takes the
  pending start inside its own commit, on the line, and restores it only
  if that commit body refuses; no post-commit bookkeeping remains. A
  regression test drives that ordering and fails on the round-7 repair
  commit. (2), (3) docs: the admission's atomicity is distinct from
  reverse eligibility; only a `set_model` that changes the model takes
  the pending start. The loop escalated (3 findings in each of rounds
  6–8, all in the pending start of migrated stores); the review ends here
  with that repair.
- *Limits (documented, not handled).*
  1. A retry (`authorize_retry`) of a run seeded before a prompt change
     refuses `incompatible`, as after a model change (DE43c5): the
     rebound generation would send another request.
  2. A generation prepared with `--api-key` recovers only under a start
     that passes a runtime key again; without one the recovery refuses
     (the key is never stored). Pi stores no key either.
  3. Harness settings Pi reads at each use (retry, transport, compaction
     thresholds) are resolved at the start, as the earlier DE44 routes
     do; a settings change takes effect at the next start.
  4. A migrated store keeps its frozen tree reversible only while
     unwritten before its first admission: the start waits for that
     admission (above), but other configuration (`configure` with
     settings fields or a model, DE43c5; RPC `set_*` before the first
     prompt) still writes at once, so such a store then refuses reverse
     migration (`it has writes but no seeded history`) until it is
     seeded.

*DE44h blockers after DE44m:*

1. File references (`file_references`): the ordinary run sends an
   `@path`/`@image:` reference's content as a transient provider-only
   overlay for that turn and stores the typed text. A durable run must
   recover the same request, so the overlay needs a stored, private
   per-submission record with its recovery and export rules: larger than
   a slice. Owner: DE44c with the DE39 privacy rules.
2. `input_runtime`: a value other than `auto` selects the ordinary
   line-mode REPL; the durable terminal has only its editor. Owner:
   DE42.
3. Unchanged from DE44l: the unbound extension parts (limit 4: hooks,
   extension commands, MCP resource tools, reaching tools, named
   deferred tools; codemode since DE38c1 only under `codemode.mode:
   "only"` and for a `--tools` pattern that keeps it unnamed, DE38c1
   limits 1–2); catalog drift (limit 1); migrating a branch with
   system messages with extension or MCP tools (limit 7); trust hooks
   without a UI in the terminal (limit 8, DE44f limit 5); children of
   sessions with tool calls, compaction, labels, a migrated store or
   extension and MCP tools, and RPC `get_tree` (DE44a2, DE44e limit 3,
   DE44l limit 2); reverse after extension or MCP use (DE44l limit 3);
   busy input and streaming in the terminal (DE44f limits 3–4); RPC
   image attachments (DE44e limit 5).

**DE44n — RPC image attachments on the ordinary durable route.** Lift the
DE44h blocker "RPC image attachments" (DE44e limit 5). A `prompt`, `steer`
or `follow_up` with `images` is admitted, stored and replayed as Pi
durable does at `f9a26365` (`UserInput = UserMessage["content"]`: text
then image blocks, in the `pi.user` entry and in a queued inbox item); the
provider gets the request the ordinary route sends; a SIGKILL between
admission and the provider call resends the same images exactly once;
inspection and export follow DE39; the ordinary size/MIME limits refuse.
Memory, SQLite and reopened SQLite.

*Status (2026-12-11): DE44n implemented.* [Images on the durable RPC](../durable-rpc.md#images-de44n)
Tests: `tests/durable/test_ordinary_rpc_images.py` (Memory and SQLite: a
prompt with a PNG and a JPEG is shown in `message_end` and `get_messages`
as `[text, image, image]`, the Anthropic wire's user message carries both
after the text, a later turn sends none and a reopened store replays the
same keyed rows without a provider call; a tool round's request carries
none; a steer and a follow-up keep their images and, placed at one
boundary, both ride the run's latest user message, within the per-turn
budget; a retryable failure sends the images again with the retried
request, a prompt after a failed image run sends none; an overlong text
refuses `invalid_request` with or without images; twelve malformed or
over-limit values refuse on `prompt`, `steer` and `follow_up` before
admission and an empty list is no image; `images.blockImages` sends the
placeholder line and keeps the stored images; `pipy durable inspect`
(text and JSON) and the report lines carry no image data; a SIGKILL on
either side of an image prompt's admission commit, reconnected under `0`
with a keyed resend, sends the images in one provider call and a third
process runs nothing), `test_canonical_codec.py` (a message with images
needs codec version 6, one without stays version 1, an empty image list
is malformed), `test_legacy_reverse_export.py` (a user message with
images refuses reverse migration `a message has no lossless native
session form`), and the updated refusals in `test_ordinary_rpc.py` and
`test_adoption_rehearsal.py`. Worker decisions (DE44n):

- *Storage as Pi.* `AgentUserMessage` gained `images` (Pi `ImageContent`
  blocks after the text); canonical codec version 6 stores the key only
  for a message with images, so every existing value keeps its bytes. A
  queued input's inbox `content` is Pi's `UserInput`: the text, or a text
  block followed by the image blocks. Events and `get_messages` serialize
  Pi's `content: [text, ...images]`; the durable JSON output adds
  `images`. A user image counts 4800 characters in the token estimates
  (Pi `estimateMessageTokens`).
- *The wire is the ordinary loop's* (superseded by DE44o: every request's
  history now carries a user message's images, as Pi). pipy's adapters send a user's images
  only as the current turn's `attachments`, riding on the latest user
  message (the ordinary `@image:` route), and the ordinary loop sends them
  with the turn's first request only. Prepare now derives a request's
  attachments from the user messages that end the final request history
  and are inputs placed in the request's run (its run document's
  submissions, a retry's the retried run's), matched from the end, so an
  earlier run's input stops the match even when equal (a failed or aborted
  run may leave no answer in the context; review rounds 1–3, simplified in
  round 4 from walking the context entries), within the ordinary per-turn
  budget (4 images, 16 MiB; an
  image over it is skipped, as the `@image:` loader skips a reference;
  review round 1), and a next round's seed (tool round, continuation)
  carries none. So the frozen request
  holds the images, a recovered or retried prepare derives the same ones,
  and nothing is resent on a tool round or a later turn. Pi instead keeps
  user images in every later request's history; sending them there would
  need every adapter to render history images, a larger change than this
  slice. A seed's explicit attachments still take precedence (round one
  only now; no product route sets them).
- *Limits are the ordinary `@image:` ones* (`image_attachment.py`): at
  most 4 images, 5 MiB each and 16 MiB together decoded, PNG/JPEG/GIF/WebP
  by magic bytes, which must equal `mimeType`. Where the ordinary loader
  skips one bad reference, an RPC input is refused whole with the loader's
  label (`images: <label>`; a value that is no list of blocks, or not
  strict base64, `invalid_request`), so nothing is admitted that is not
  sent. The count and a base64 text too long for 5 MiB refuse before any
  decoding (review round 1). Pi resizes prompt images (`processImage`)
  and turns a failure into a hint; pipy's ordinary route has no such
  step, so none is added. `images: null` is no image, as in Pi.
- *Both durable RPC routes.* The check lives in the shared
  `DurableRpcServer`, so `pipy durable rpc` admits images too. A resend of
  a committed string `id` skips the check, as the other input checks.
- *Finding (not changed): the ordinary non-durable `--mode rpc` never
  reads `images`* (`automation/rpc.py` admits the text only), although
  its docs list the field. So "the same request as the ordinary
  non-durable RPC route" is taken as the ordinary loop's image request
  (the `@image:` turn's attachments after the text, Anthropic shape
  asserted on the wire). `automation-rpc.md` now says so; forwarding them
  on the non-durable server is ordinary-RPC work outside DE44.
- *`images.blockImages`* also leaves the user messages' image blocks out
  of the request the `beforeProviderRequest` hooks and a deferred provider
  see (review round 1), besides the turn's placeholder line.
- *Privacy (DE39).* Inspection stays metadata-only and report lines
  content-free (asserted for the image bytes, their base64 and its hex
  form); `get_messages`, events and the viewer carry the base64 as Pi's
  RPC does. The native session file keeps a user message's text only, so
  reverse export refuses such a store as lossy rather than dropping them.
- *Limits (documented, not handled).*
  1. ~~The images of several inputs that start one run all ride its
     latest user message~~ (lifted by DE44o: each message carries its
     own).
  2. ~~Adapters that render no user attachments send the text only; a
     model without image input still gets them~~ (lifted by DE44o: every
     wire renders them, and such a model gets Pi's placeholder).
  3. No resize or re-encoding (Pi `processImage`, `images.autoResize`).
  4. The Python SDKs accept an `AgentUserMessage` with images on
     `submit` (async also `steer`/`follow_up`) without the RPC's limits
     check; the terminal shows such a message's text only.
  5. A store holding a user image cannot be reverse migrated.
  6. A seed's explicit attachments (`define_generation` callers; no
     product route sets them) now ride the first round only, as the
     ordinary loop sends a turn's images, where they were resent on every
     round before (review round 1, kept: `durable-generation.md` already
     promised the ordinary loop's behaviour).
  7. ~~A generation without a run derives no user images~~ (lifted by
     DE44o: no derivation is left; the history carries them).
- *Review (gpt-6.2-sol, high).* Round 1 (base fb101435): 3 Critical,
  5 Warning; 6 accepted and repaired (a failed run's images resent, the
  blocked images in the hook request, the budget across several inputs,
  decoding before the count, overlong text answering `unavailable`, the
  codec doc), 2 disputed (limit 6; `images: null` is no image, as Pi). Round 2: 1 Critical accepted (equal
  inputs in one run), repaired with the entry boundary above and a
  regression test. Round 3: 4 Critical, all accepted (an abort before any
  content leaves no answer entry; a retry or an overflow compaction stops
  at its own failed answer entry; an application's assistant message; a
  history refreshed by agent rendering), repaired with the simpler rule
  above (the run's own inputs, matched against the final history) and
  regression tests. Round 4 (last): 2 Critical recorded as limits 8–9, not
  repaired (each needs an application write equal to a run input or an
  agent render editing it; the robust repair is the larger design named
  there); 1 Warning accepted (the abort test's fake provider now honours
  the cancel token instead of waiting out its timeout).

*DE44h blockers after DE44n:*

1. File references (`file_references`), owner DE44c with the DE39
   privacy rules (unchanged from DE44m).
2. `input_runtime` other than `auto`, owner DE42 (unchanged).
3. Unchanged from DE44l: the unbound extension parts (limit 4: codemode,
   hooks, extension commands, MCP resource tools, reaching tools, named
   deferred tools); catalog drift (limit 1); migrating a branch with
   system messages with extension or MCP tools (limit 7); trust hooks
   without a UI in the terminal (limit 8, DE44f limit 5); children of
   sessions with tool calls, compaction, labels, a migrated store or
   extension and MCP tools, and RPC `get_tree` (DE44a2, DE44e limit 3,
   DE44l limit 2); reverse after extension or MCP use (DE44l limit 3);
   busy input and streaming in the terminal (DE44f limits 3–4).
4. RPC image attachments are no longer a blocker (DE44n); the ordinary
   non-durable `--mode rpc` ignoring `images` is recorded above, not a
   blocker of the durable switch.

**DE44o — stored user images in every request history.** Lift DE44n
limits 8–9 with the clean fix DE44n names: a user message's stored image
blocks (DE37 codec V6) are part of that message in every request's
history, as Pi durable sends them at `f9a26365`, on every provider wire
pipy has, replacing DE44n's matching of a run's inputs. Recovery after
SIGKILL still sends one provider request per attempt; inspection and
reports stay free of image data (DE39). Memory, SQLite and reopened
SQLite.

*Status (2026-12-12): DE44o implemented.* [Images on the durable RPC](../durable-rpc.md#images-de44n)
Tests: `tests/test_native_user_image_wires.py` (each wire renders a
history user message as Pi: Anthropic and Bedrock `[text, image…]` with
base64 sources, a blank text left out; OpenAI Responses `input_text`
then `input_image` with `detail: "auto"`; Google `text` then
`inlineData`; Chat Completions and Mistral `text` then `image_url`
parts, a message without images keeping its string content and an empty
text part left out; a downgraded history carries one placeholder and no
image data on any wire; Copilot's vision header follows a user image in
the history), `tests/durable/test_ordinary_rpc_images.py` (Memory and
SQLite: a later turn's, a tool round's, the next run's after a failed or
an aborted image run, and a reopened store's request carry the earlier
message with its images; a steer and a follow-up placed together each
carry their own, four each; `images.blockImages` and a text-only model
send the placeholder line in every request and keep the stored images;
the SIGKILL cuts still send one request), and the renamed
`without_unsupported_images` in `test_native_tool_result_image_wires.py`
and `test_native_tool_result_text_signatures.py`. Worker decisions
(DE44o):

- *Pi per wire* (`packages/ai/src/api` at `f9a26365`). Every converter
  maps a user message's `content` blocks in order: Anthropic
  (`anthropic-messages.ts`, Bedrock the same blocks) text then `image`
  blocks with a base64 source, whitespace-only text blocks dropped;
  OpenAI Responses (`openai-responses-shared.ts`) `input_text` then
  `input_image` (`detail: "auto"`, a data URL); Google
  (`google-shared.ts`, Vertex the same) `text` then `inlineData` parts;
  Chat Completions (`openai-completions.ts`) `text` then `image_url`
  parts without empty text parts; Mistral (`mistral-conversations.ts`)
  the same, pipy's Mistral wire keeping its `image_url` object as for
  tool result images. pipy's four renderers now do the same; the ordinary
  `@image:` attachments (`attach_images`) are unchanged and still ride
  the latest user message of the turn's first request.
- *Models without image input.* Pi `transformMessages`
  (`downgradeUnsupportedImages`) replaces a user message's images with
  `(image omitted: model does not support images)`, keeping one of
  consecutive placeholders; `without_tool_result_images` became
  `without_unsupported_images` and does this for user messages too, so
  the durable `_for_model` sends the placeholder before and after the
  hooks. As for tool results, pipy joins the placeholder into the text as
  one line where Pi sends a second text block.
- *`images.blockImages`.* Pi `convertToLlmWithBlockImages` replaces user
  images with `Image reading is disabled.` (consecutive ones once);
  `without_blocked_images` now gives a user message with images that line
  after its text instead of dropping its images, in every request.
- *No per-request image limit.* Pi's chat wires cap nothing (only the
  System One and decisions operations count images); the ordinary limits
  (4 images, 5 MiB each, 16 MiB together) stay the admission check of each
  input, and DE44n's per-turn sending budget is gone with its matching.
  A long session can so exceed a provider's per-request image limit, as
  in Pi (limit 1).
- *Removed:* `turn_image_attachments`, `image_block_attachments`,
  `placed_users` and `run_input_entries`; prepare no longer reads the
  run's inputs. A seed's explicit `attachments` still ride its first
  round only (DE44n limit 6).
- *Copilot.* `copilot_dynamic_headers` sets `Copilot-Vision-Request` for
  a user image in the history, as Pi `hasCopilotVisionInput`.
- *The ordinary non-durable route differs from Pi (recorded, not
  changed).* Its `@image:` images are the turn's attachments, sent with
  the turn's first request only (`loop_step.py`: `turn_index == 0`) and
  never in a later request's history, and they go to a model without
  image input as well; Pi sends them in every history and replaces them
  with the placeholder for such a model. The non-durable session file
  keeps the text only. Aligning it is ordinary-route work outside DE44.
- *Limits (documented, not handled).*
  1. No per-request image budget (as Pi): a session with many image
     inputs sends them all in every request.
  2. No resize or re-encoding (DE44n limit 3 unchanged).
  3. The placeholder for blocked images or a text-only model is joined
     into the message's text as one line; Pi sends it as its own text
     block (same text, one block fewer). The joined text keeps the user
     message cap (256 Ki characters), so a prompt within about 50
     characters of the cap loses part or all of the placeholder line, as
     pipy's tool result and `@image:` placeholders already do (review
     round 1).
- *Review (gpt-6.2-sol, high).* Round 1 (base d98961a7): 2 Critical,
  2 Warning. Accepted: the opening of `durable-generation.md`'s images
  section (docs). Recorded as limit 3: the placeholder clipped at the
  message cap. Disputed: (a) a DE44n checkpoint recovered after this
  change would carry the image both in its history and as a derived
  attachment; DE44n was never released and pipy has no users, so no such
  checkpoint exists, and telling a derived attachment from a seed's would
  bring back the matching this slice removes. (b) Image blocking is not
  re-applied to what the `beforeProviderRequest` hooks return; Pi's
  `onPayload` also runs after `convertToLlmWithBlockImages`, so an image
  a hook adds is sent there too, and the hooks only ever see the blocked
  request. No behaviour finding was accepted, so no further round.

- *Checkpoint oracle fix (2026-12-12).* Since DE44n
  `tests/durable/test_checkpoint_comparison.py::test_actual_decoded_projection_matches_frozen_source_recipe`
  failed: the oracle's dataclass projection (`canonical_payloads.project`)
  listed every `AgentUserMessage` field and so showed an image-free
  message's empty `images`, which the codec never stores (V6 keeps the key
  only for a message with images). Stored bytes and the decoded
  checkpoint were unchanged, so the frozen recipe stays as it is and is
  not re-derived; the projection now leaves out an empty `images` as it
  already does for unset tool result controls and usage (DE25b2,
  DE45c-R2). Regression test:
  `test_projection_omits_a_user_message_s_absent_images_as_the_codec_does`.
  Missed because the DE44n and DE44o workers ran only affected tests.
  Review (gpt-6.2-sol, high, base 2d89a307): round 1 CLEAN.

*DE44h blockers after DE44o:*

1. File references (`file_references`), owner DE44c with the DE39
   privacy rules (unchanged).
2. `input_runtime` other than `auto`, owner DE42 (unchanged).
3. Unchanged from DE44m item 3 (the unbound extension parts, codemode
   only under DE38c1 limits 1–2, catalog drift, migrating a branch with
   system messages with extension or MCP tools, trust hooks without a UI
   in the terminal, children of sessions and RPC `get_tree` (DE44a2),
   reverse after extension or MCP use, busy input and streaming in the
   terminal).
4. RPC images are no blocker (DE44n, DE44o); the ordinary non-durable
   route's differences above are not blockers of the durable switch.

**DE44p — catalog drift on the ordinary durable routes.** Lift DE44l
limit 1: continuing a session with other tool flags, without an MCP
server it was created with, with a server that lists other tools or
after an extension tool's declaration changed refused `tools`. Take the
changed catalog at a run boundary the way Pi durable 1.5.0 (`f9a26365`)
takes the current tools on each prepare, cover the stored offers, a
recovered in-flight call, the next run's offers and removed tools in the
history, and keep the refusal where Pi has none to give. Tool flags, a
missing MCP server, a server listing other tools, a changed extension
declaration, code mode and `tool_search` deferred tools, and recovery
after SIGKILL across the boundary; Memory, SQLite and reopened SQLite;
headless, RPC and terminal where they open stores.

*Status (2026-12-12): DE44p implemented.* [The ordinary tool catalog](../durable-tools.md#the-ordinary-tool-catalog-de44l)
Tests: `tests/durable/test_ordinary_catalog_drift.py` (print on Memory
and reopened SQLite: `--tools`, `--no-mcp`, `-ne` and `--no-tools` after
a default run each offer what a fresh run with those flags offers, keep
the earlier calls in the history and store the earlier template in
`bindings` with its catalog; the same flags write no binding; extensions
and servers dropped and added back are offered and run again; a server
listing other tools and a changed extension declaration; code mode bound
and unbound at run boundaries; a server turning `deferred` brings
`tool_search` and back; SIGKILL before a run without an agent prepared
its first request, after the provider answered with calls, after a
call's intent and during a provider request, reopened with a wider or a
narrower catalog; a recovered call whose tool changed only its revision
does not run), the refusal tests turned around in
`test_ordinary_extension_catalog.py`, `test_ordinary_headless.py`,
`test_ordinary_rpc.py`, `test_ordinary_tui.py` and
`test_ordinary_tool_stops.py`, which also has a run behind items a
failed run kept taking the new catalog, also when a `compact()` summary
starts it, and a live compaction not holding the rebind back, `test_ordinary_start.py` (a migrated store takes
another catalog with its seed) and `test_context_generation.py` (a
removed declaration passes only as an earlier binding offered it).
Worker decisions (DE44p):

- *Pi reference.* Pi durable keeps no catalog of its own: each prepare
  plans `pi.system` entries from the agent's current tools
  (`harness/prompt.ts` `planSystemEntries`/`planTools`: a changed
  declaration is removed and added again, the history keeps the old
  one), a call is resolved against the current agent (`harness/tool.ts`
  `resolveTool`, a missing tool settles `tool_unavailable`), and a
  recovered execute phase reruns a call only when its stored and current
  replay are both `safe`, otherwise `interrupted and may have partially
  run`. A request cut by a restart is an interrupted attempt that the
  retry prepares again with the current tools.
- *The catalog is per run, like the model (DE43c5) and the prompt
  (DE44m).* An ordinary open (`require_bound_tools`) compares the
  selection's catalog with the store's. When it differs and no run is
  live (a compaction offers no tools and does not count) it rebinds in
  the open's validate commit: the header's `tools`
  and the template's offered tools become the current ones
  (`catalog_rebinding.py`), the earlier template stays in `bindings` with
  the catalog it ran with (an earlier row without `tools` gets the old
  catalog), and the runs before keep theirs. With a live run (a
  recovered one) the open keeps the stored catalog and the rebind waits
  for the next run boundary: the next admission (also one placed behind
  items a failed run kept) or the deferred boundary after the run, before
  the run's inbox is consumed, and before a `compact()` drive, whose
  summary may start the run of kept items itself (DE29c). An unseeded import
  (DE41) rebinds in its seeding admission's commit. An equal catalog
  writes nothing. `bindings` rows with `tools` are a forward-only format:
  an opener before DE44p refuses such a store.
- *A recovered run keeps the catalog it started with.* When the current
  catalog covers it (each stored tool unchanged; more tools are fine)
  recovery is unchanged; this widening holds on the ordinary binding only,
  an explicit session's catalog must stay the same (`RecoveryCatalog`
  `widening`). Otherwise the DE13e narrowing applies on the ordinary
  routes too: the next requests offer only the tools that are still the
  same, with or without an agent (a run without one narrows its round's
  seed, also before its first request), a call of a tool that was
  withdrawn or changed (declaration, implementation or revision) before
  its intent settles `tool_unavailable` as Pi `resolveTool`, an unsafe call after
  its intent settles `interrupted` (never run again), and inspection no
  longer holds such a run for a call that is only withdrawn. The next run
  then offers the current catalog.
- *Removed tools in the history.* Calls and results of a tool that is no
  longer offered stay in the history and are sent as they were. With an
  agent the next prepare writes the `pi.system` removals and additions as
  Pi `planTools`; the DE21 authorization check now accepts an earlier
  declaration that a later anchor removed, and only one that a template
  kept in `bindings` offered (`catalog_rebinding.under`). A store whose history has
  `pi.system` rows keeps an agent (the `pipy.builtin` sections) even when
  the new selection binds none (`-ne`, `--no-mcp`, `--tools read`,
  `--no-tools`), so its earlier rows stay valid.
- *Switching sessions.* A session switch to another ordinary store
  (DE44a2) opens it with the switching session's catalog, which that
  store takes from its next run on, as Pi `switchSession` keeps the
  agent's tools; before DE44p it refused `incompatible`
  (`test_session_children.py`, found by the full `tests/durable` run).
- *The refusal that stays.* A store without ordinary tool stops (one the
  explicit durable SDK or `pipy durable` created with tools) still
  refuses `tools`: it has no ordinary catalog to rebind and its explicit
  catalog is part of its identity. Open it with the durable SDK.
- *Limits (documented, not handled).*
  1. An in-flight provider request recovered after SIGKILL under a
     narrower catalog is sent again as it was prepared, with the run's
     offers; Pi prepares the retry with the current tools. A call it
     returns for a withdrawn tool settles `tool_unavailable`.
  2. A call with `safe` replay whose tool was withdrawn or changed still
     refuses recovery (`incompatible`), as before; pipy's built-in,
     extension and MCP tools are unsafe unless they declare otherwise.
  3. The explicit durable API's changed-catalog preflight is unchanged
     (DE13e).
  4. A live code-mode script recovered after code mode was unbound is
     not tested (the narrowing above is the only path it can take).
  5. A changed handler or an MCP exposure change with the same
     declaration is still not detected; the next run uses what is
     configured then (DE44l limit 1, unchanged).
  6. DE44l limit 6 is partly lifted: a stage written before DE44l with
     ordinary stops rebinds like any ordinary store; a store `pipy
     durable` created with tools still refuses.
  7. A recovered run under a narrower catalog still passes the DE13e
     changed-catalog frontier (`changed_frontier`): a pending terminating
     receipt or a sequential call slot not started yet refuses the run
     `incompatible`, as on the explicit API (review round 1).
  8. Only an admission, the deferred boundary after a run and a
     `compact()` drive rebind. A compaction pending beside a recovered run
     (a background one, or a manual one a reopen finds and `resume()`
     drives with the run) whose summary starts the run of the items the
     failed run kept starts it under the recovered run's catalog, narrowed
     to what is left: no withdrawn or changed tool is offered or run, and
     the new tools are offered from the run after it (review rounds 2–3).
     The clean fix is a recovery catalog per run (each run's identity
     from its `bindings` row, so an open can rebind at once); recorded,
     not done here.
- *Review (gpt-6.2-sol, high).* Round 1 (base 5ce1eb21): 7 Critical,
  2 Warning, all accepted. A debug traceback left in `generation.py` was
  removed. Repaired with regression tests: a recovered call whose tool
  changed only its revision ran it; a run without an agent was not
  narrowed before its first request; a run placed behind kept items and
  one beside a live compaction kept the old catalog; the superset
  shortcut reached explicit sessions (now `widening` on the ordinary
  binding only); the removed-declaration exemption accepted any
  declaration (now only one an earlier binding offered;
  `test_hidden_tools_pass_and_removed_unauthorized_tools_fail` was red).
  The `changed_frontier` gate became limit 7; stale route docs were
  fixed. Round 2 (base 44a78d20): 1 Critical (a `compact()` summary
  started kept items under the old catalog; repaired with a regression
  test), 1 Warning (the code mode catalog docs; fixed). Round 3 (base
  fcf18106): 1 Critical, disputed and recorded as limit 8. It is the same
  class as the round-2 path, reached through `resume()`. It never offers
  or runs a withdrawn tool, and repairing every path where a summary
  starts a run needs the per-run catalog above, a redesign beyond this
  slice. No further round.

*DE44h blockers after DE44p:*

1. File references (`file_references`), owner DE44c with the DE39
   privacy rules (unchanged).
2. `input_runtime` other than `auto`, owner DE42 (unchanged).
3. DE44m item 3 without catalog drift: the unbound extension parts,
   codemode only under DE38c1 limits 1–2, migrating a branch with system
   messages with extension or MCP tools, trust hooks without a UI in the
   terminal, children of sessions and RPC `get_tree` (DE44a2), reverse
   after extension or MCP use, busy input and streaming in the terminal.
4. Unchanged from DE44o item 4.


**DE44q — children of every ordinary history and RPC `get_tree`.** Lift
the DE44h blocker "children of sessions with tool calls, compaction,
labels, a migrated store or extension and MCP tools, and RPC `get_tree`"
(DE44a2, DE44e limit 3, DE44l limit 2): fork, clone and startup `--fork`
copy these histories as Pi durable 1.5.0 (`f9a26365`) forks a
conversation; RPC `get_tree` and `get_entries` answer Pi's shape on the
ordinary durable route. Memory, SQLite and reopened SQLite; a SIGKILL
during a child's creation leaves no child or a complete one.

*Status (2026-12-12): DE44q implemented.* [Children](../durable-session-selection.md#children-and-picker-edits-de44a2), [RPC](../durable-rpc.md#protocol)
This status supersedes the DE44a2 copying rules above (standalone
messages only; labels, tool calls, compaction, migrated stores refused).
Tests: `tests/durable/test_session_children_history.py` (SQLite clone and
fork of a tool round send the parent's request and run the tool once,
reopened twice; a clone after a compaction sends the summary and the kept
entries; clones of a migrated store before and after its seed send the
parent's request with the imported summary in the system prompt; a
startup `--fork` of the DE41 tree with a compaction, a custom message and
a label sends what the store migrated from it sends, without the label;
SIGKILL before and after publication and with a lost acknowledgement of a
tool-round child, verified in two fresh processes each),
`tests/durable/test_ordinary_rpc_tree.py` (Memory and SQLite `get_tree`
and `get_entries` in Pi's shape, `since` and its refusal; a fork at a
tool call starts with the missing result, sends it, and a clone of that
fork carries it), `test_the_ordinary_rpc_clones_a_session_bound_with_extension_and_mcp_tools`
in `test_ordinary_extension_catalog.py` (the child replays the copied
`pi.system` row, writes none of its own, sends the parent's request and
calls no tool again), `test_rpc_fork_points_list_every_user_message` and
the updated `get_tree` checks in `test_ordinary_rpc.py` and
`test_adoption_rehearsal.py`. Worker decisions (DE44q):

- *What a child copies: the parent's context at the fork entry.* Pi
  forks inside one store and shares the parent's entries up to `at`; its
  context then equals `context({at})` (`harness-context.test.ts`, "reads
  the context as of an earlier entry, as a fork at that entry starts").
  An ordinary child is a separate file, so it copies that context:
  `ContextView.messages` derived as generation derives it (the newest head
  marker, edits, the tool-round index, excluded stopped replies, results
  after their call, the system lead), each message as one `CHILD_KIND`
  row. Tool calls keep their results; a call whose result comes after
  the fork entry gets Pi's `missingResult` ("synthesizes missing tool
  results after a fork"), stored as a row; a compaction or reset gives
  its summary and the entries it keeps; an extension or MCP agent's
  `pi.system` rows are copied as system messages, so the child's agent
  replays them and writes no baseline of its own unless its sections
  differ. Copying raw entries was not chosen: their heads, edits and
  round index refer to the parent's IDs, and compaction and `pi.system`
  entries carry task and material state the child does not own.
- *Proof before publication.* In the creation transaction the child's
  request for one more input (`generation.context_request`, now with the
  round index) must equal the parent's under the child's template:
  SQLite over the parent's entries up to the fork entry, JSONL the
  ordinary loop's request (`legacy_seed.ordinary_request`, as DE41
  proves a seed). Otherwise `not_supported` and nothing is published.
- *Migrated stores.* A seeded store's context includes its seed; an
  unseeded one copies the proven draft its first admission would append
  (DE41), so a clone works before the first turn. The compaction summary
  the imported branch appends to the system prompt rides the child's
  first row (`data.summary`); `legacy_summary` reads it there under the
  seed's rule (it ends once a later head marker drops that row).
- *JSONL sources (startup `--fork`).* The active branch as the ordinary
  loop projects it (`legacy_seed.tree_context`, shared with the DE41
  seed): compaction, branch summaries and custom messages included;
  an open call or an unencodable value refuses `not_supported`.
- *Labels.* Not copied. They annotate entries of the source file, Pi
  durable has no label entries, and the child's rows are context
  messages, not those entries. A fork no longer refuses a labelled
  branch.
- *Not copied.* Tasks and live slots (an unsettled call stays one with
  a synthesized result, it is never run again), receipts, usage, queued
  input, the agent's private documents, display-only entries (recorded
  bash executions). Pi's fork starts empty `pi.live`, `pi.inbox`,
  `pi.usage` and `pi.provider` documents (`fork: "initial"`) as well.
  The source must be idle, as before (`busy`).
- *Listing.* A child's copied system rows are prompt state: views list
  its other rows (as its durable parent lists no `pi.system` entry);
  `imported_history()` and the RPC tree skip them. Fork points
  (`get_fork_messages`, the terminal chooser) are every user message that
  is its entry's only model message; a fork still includes its entry.
  `get_entries` `since` returns the rows committed after the cursor's
  entry, in list order: a tool result is listed after its call, so it can
  precede a shell record committed while the tool ran, and a positional
  slice would skip it (Pi's entries are appended, so its `since` means
  committed after). Its `leafId` is the newest committed row, the cursor
  `since` advances from, so polling from it returns nothing again;
  `get_tree`'s `leafId` stays the end of the listed branch, which parent
  links walk (both are the last listed row unless a tool result committed
  after a shell record).
- *Agent preparation.* The proof derives the child's request without
  agent preparation. A child created by its parent's binding binds the
  parent's agent, whose prompt-section rows it copies, so preparation
  plans the same entries in parent and child. *Corrected after the DE44r
  merge (see "DE44q with DE44r" below): without extension or MCP tools
  the parent's agent is the history agent, which the child binds because
  its copied system messages count for `_system_rows`; the proof uses the
  parent's adopted authority.* A startup `--fork` whose
  branch carries system messages (prompt sections, tool declarations;
  from a JSONL tree or from a store) and whose child would bind an agent
  (extension or MCP tools, `tool_search`, `codemode`) refuses `not_supported` before
  any store exists: the agent would replace the recorded sections, as
  DE44l limit 7 refuses a stage. This also refuses the startup `--fork`
  of a store bound with an agent; its RPC and terminal forks and clones
  work. *Superseded by DE44x: the child adopts them as a seed does.*
- *RPC `get_tree` and `get_entries` (ordinary route).* Pi
  `rpc-mode.ts` answers the session manager's tree. A durable session is
  one linear branch, so the tree is the records `get_messages` lists, in
  that order, as `message` entries; an entry's ID is the durable entry
  ID (the one `fork` takes), a later record of the same entry
  `<id>:<n>`, a migrated store's imported branch `imported-<n>`. Durable
  entries record no wall-clock time (Pi durable's `EntryRecord` neither),
  so `timestamp` is the Unix epoch. The line is encoded without recursion
  as the ordinary deep tree is. `pipy durable rpc` keeps the DE43 table.
- *Catalog and tool stops.* Unchanged from DE44a2/DE44l: the child binds
  the creating binding's tools and the parent's agent, and copies the
  parent's stops.
- *Limits (documented, not handled).*
  1. A child shows its parent's context, not its full history: entries a
     compaction dropped, stopped replies and recorded bash executions are
     not in the child (Pi's fork-aware views show the parent's entries).
  2. `get_tree` lists no compaction entries and no labels, as
     `get_messages` lists no summary; timestamps are the epoch.
  3. A child of a JSONL tree with system messages shows them as copied
     prompt state only (hidden), where the ordinary `get_messages` of the
     tree lists them.
  4. A summary without any copied message (an imported branch whose
     compaction kept nothing) refuses `not_supported`.
  5. A migrated store's imported prompts are no fork points: they share
     the seed entry (none before the first run), and a fork inside it
     would split the imported branch; a seed holding a single prompt is
     one. A clone copies them.
  6. ~~A startup `--fork` of a branch with system messages refuses when the
     child binds an agent (DE44l limit 7, see *Agent preparation*),
     including a store bound with an agent.~~ *Lifted by DE44x.*

*DE44h blockers after DE44q:*

1. File references (`file_references`), owner DE44c with the DE39
   privacy rules (unchanged). *Lifted by DE44t.*
2. `input_runtime` other than `auto`, owner DE42 (unchanged).
3. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2), migrating or a
   startup `--fork` of a branch with system messages with extension or
   MCP tools (DE44l limit 7, DE44q limit 6),
   trust hooks without a UI in the terminal (DE44l limit 8, DE44f limit
   5), reverse after extension or MCP use (DE44l limit 3), busy input and
   streaming in the terminal (DE44f limits 3–4).
4. Children of sessions and RPC `get_tree` are no longer a blocker
   (DE44q), nor is catalog drift (DE44p).

**DE44s — busy input and streaming in the ordinary durable terminal.** Lift
the DE44h blocker "busy input and streaming in the terminal" (DE44f limits
3–4): the durable terminal (`durable_tui`, plain `pipy` under the durable
policy and `pipy durable tui`) takes a steer (Enter) or follow-up
(Alt+Enter) while a run executes, through the durable busy controls the
ordinary RPC uses (DE43b–g), shown as Pi shows queued messages and
dequeued or restored as Pi does; the streamed answer text and thinking
appear while the provider streams and are replaced by the committed rows,
without duplicating or losing text across a SIGKILL, a recovery or a
retry. Streamed text is never stored as committed history. Memory, SQLite
and reopened SQLite.

*Status (2026-12-12): DE44s implemented.* [Busy input and streaming](../durable-tui.md#busy-input-and-streaming-de44s)
Tests: `tests/durable/test_tui_busy_stream.py` (plain `pipy` in a real
PTY on SQLite and on Memory with `--no-session`: thinking and text on
screen while the provider holds and nothing is committed; a steer and a
follow-up shown as `Steering:`/`Follow-up:`, placed together at the final
boundary, every row once, the stream's text only in the committed answer;
`-c` paints the same rows without a request. Alt+Up takes both back into
the editor steering first and sends them again as one prompt; Escape with
a queued steer restores it and aborts; withdrawn inputs never reach a
request. SIGKILL after a steer was queued and the partial stored: `-c`
paints the stored partial once as an aborted answer, answers A, places
the steer and answers it; a second reopen sends nothing). Worker decisions
(DE44s):

- *The queue is the store's.* Pi's interactive mode calls
  `session.prompt(text, {streamingBehavior})` and shows
  `getSteeringMessages()`/`getFollowUpMessages()`. The terminal admits a
  busy line as the ordinary RPC's `prompt` with a streaming behaviour
  (`submit(when_idle="reject", when_busy="steer" | "followUp")`), so it
  is committed before it is shown and survives a kill; the pending rows
  mirror the bound conversation's `pi.inbox` input items
  (`DurableProductSession.queued()`), read at connect, while work executes
  and after it. The ordinary editor queue only renders them. A line the
  run's final boundary refused (`idle`) runs as the next prompt, as Pi's
  `prompt` starts a run when nothing streams.
- *Dequeue is Pi durable's `Submission.abort`.* Alt+Up withdraws each
  queued input (`DurableProductSession.withdraw()`: `aborted` settles it
  `unanswered`, a placed one is `already_placed` and stays in the
  transcript) and puts the withdrawn ones into the editor ahead of the
  draft, steering first (the ordinary restore, Pi
  `restoreQueuedMessagesToEditor`). Escape during a run does the same
  before the product's `abort()`, which would withdraw them too; Escape
  during `/compact` only aborts (Pi `abortCompaction`). No local queue
  exists, so nothing can be sent twice.
- *Streaming reads the held partial.* The generation holds its streamed
  deltas as deferred commits of the task document `pi.generation.partial`
  (DE26), which the Session's memory view shows before they are stored.
  While work executes the terminal reads the latest generation's partial
  (`DurableProductSession.streamed()`) every 50 ms (Pi's partial interval
  is 100 ms) and draws it in the live region (`TranscriptComponent.streamed`):
  thinking as a visible thinking row (Ctrl+T, the fold, stays
  unavailable in this route), text as an answer row.
  It is never added to history: each committed fact the transcript paints
  clears it first, and a read made before a fact was painted is dropped
  (the sink's `painted` count), so the stream and its committed answer are
  never on screen together. An empty partial (the outcome cleared it in
  the commit before the answer's) keeps the text until the answer is
  painted, so the answer does not blink. The read is cheaper and simpler
  than attaching a document observer: the partial document of a new
  generation exists only from its request's first commit, which no
  committed snapshot announces.
- *Recovery and retries.* A reopen draws the stored partial of the run it
  resumes until the recovery converts it into the aborted answer it
  becomes (DE26), then the new attempt's stream; a retried attempt's
  stream replaces the failed one's, whose stopped answer is committed
  first. In each case exactly the committed rows remain.
- *Commands while busy.* A typed `/` or `!` line runs when the run ends
  (a notice says so), with Enter or Alt+Enter; the ordinary TUI interrupts
  its turn to run it, Pi runs most commands at once. Never sent to the
  model.
- *The editor across the run.* Text typed during the run and not submitted
  stays in the editor the next line opens; a submission consumes the
  staged copy a restore left, so a restored input sent again is not
  brought back. Withdrawals join the editor as each commits, so a later
  failed withdrawal or a refused abort loses none of them, and a second
  Alt+Up merges into the draft as it is then. A busy line is admitted only
  after the view painted what the run committed (as a prompt): a stopped
  or refusing view refuses it and is shown. Escape's abort would withdraw
  a line admitted while it withdraws the queue, so admissions and the
  abort take turns: a line typed while an abort is in flight runs as the
  next prompt.
- *Own mid-turn editor.* `durable_tui_input.watch_busy_input` uses the
  ordinary editor keys (`EditingMode.ACTIVE_QUEUE`) but hands Enter,
  Alt+Enter, Alt+Up and commands to the terminal instead of the editor's
  queue; `TerminalUi.wait_for_active_turn_interrupt` is unchanged (its
  module is size-pinned) and still serves `/compact`.
- *tmux comparison.* Sampled frames (`tmux-transient-ui-verify`, 110x40,
  100 ms) of the durable terminal, the ordinary non-durable TUI and Pi 1.9
  against one local fake server streaming thinking and text word by word
  (pipy through the Responses wire, Pi through chat completions): the
  durable terminal draws thinking and text in place under the prompt like
  the ordinary TUI, with the working row kept below the stream as Pi keeps
  its loader; a steer and a follow-up typed mid-stream show as
  `Steering:`/`Follow-up:` rows with the restore hint under the stream as
  in Pi; Alt+Up puts both into the editor ahead of a draft as Pi does;
  every committed row appears once and no frame repeats a transient row.
  The ordinary non-durable TUI aborted its stream on the mid-stream Enter
  and ran the line as a new prompt instead of queueing it, so Pi is the
  reference for the queue.
- *Limits (documented, not handled).*
  1. Busy input during `/compact` is not taken (Pi queues it locally for
     after the compaction); the editor watches for Escape only.
  2. Streamed tool-call arguments are not drawn (the generation holds text
     and thinking only); a call's row appears when the answer commits.
  3. The stream is drawn at most every 50 ms and only as committed to the
     Session's memory (at most every `partial_interval_ms`, 100 ms), not
     chunk by chunk as the ordinary loop draws it.
  4. The pending rows and the stream are read only while this terminal
     executes work; the read-only viewer shows neither (it reads committed
     snapshots of another process).
  5. The queued rows use the ordinary TUI's hint line (`alt+up to restore
     queued messages to the editor`), not Pi's `↳ alt+up to edit all
     queued messages`.
  6. A steer and a follow-up queued in one run reach the next generation
     together (the durable inbox places both at the final boundary, as in
     the ordinary RPC); Pi's interactive mode answers the steer and then
     the follow-up in two generations.
  7. Alt+Up shows no `Restored N queued messages` status (the ordinary TUI
     shows none either); the restored text is the same as Pi's.

*DE44h blockers after DE44s:*

1. File references (`file_references`), owner DE44c with the DE39
   privacy rules (unchanged).
2. `input_runtime` other than `auto`, owner DE42 (unchanged).
3. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2), migrating or a startup `--fork` of a branch with
   system messages with extension or MCP tools (DE44l limit 7, DE44q
   limit 6), trust hooks without a UI in the terminal (DE44l limit 8,
   DE44f limit 5), reverse after extension or MCP use (DE44l limit 3).
4. Busy input and streaming in the terminal are no longer a blocker
   (DE44s), nor are children of sessions and RPC `get_tree` (DE44q) or
   catalog drift (DE44p).



**DE44r — imported system state on the ordinary durable routes.** Lift
DE44l limits 3 and 7. (3) Reverse of a migrated session that ran with
extension or MCP tools refused: the durable request leads with the
agent's system row, the exported tree would carry it after the imported
history. (7) Staging a branch with system messages (the ordinary loop's
prompt sections and tool declarations) with extension or MCP tools
refused `unsupported`: the bound agent would replace them. Decide how the
export carries the row (as Pi durable 1.5.0 `f9a26365` would, or dropped
with a proven equivalence), make the seeded agent adopt the imported
system state so the first durable request after migration is the
ordinary loop's, refuse what cannot be adopted by name. Memory, SQLite
and reopened SQLite; SIGKILL during stage, activation and reverse leaves
the previous route selected.

*Status (2026-12-12): DE44r implemented; limit 3 lifted for branches with the ordinary system state only (limit 5).* [Imported system state](../durable-legacy-migration.md#imported-system-state-de44r)
Tests: `tests/durable/test_migrated_system_state.py` (the ordinary SDK
under the legacy policy on a copy of the tree is the oracle: a branch the
ordinary loop wrote with the extension and the MCP server stages, and the
first durable request is the ordinary one with no agent row; new project
instructions are patched by name with the ordinary loop's patch; an
imported declaration the catalog does not offer refuses `imported_tools`
before any store, its name quoted and escaped; a tool the branch removed
and the catalog offers again is declared again as the ordinary loop
does; tools removed from the workspace before the seed or after an
adopting run are removed by the agent; reverse after one extension and
one MCP call, then the ordinary loop continues the exported tree with
the store's last request and declares nothing; after the store's catalog
dropped the tools reverse refuses, with them back it completes, and an
imported removal the agent's request hides refuses; a branch without
system messages refuses reverse and keeps the store; Memory and SQLite export the agent's rows
alike; SIGKILL before and after the stage publish and before the
activation's route rename leaves the tree selected, after that rename
the store; SIGKILL after the export rename or before the reverse route
rename leaves the store selected and a repeated reverse completes; the
parser of the ordinary sections),
`test_durable_migrate_cli.py` (the stage of a branch with sections no
longer refuses) and `test_adoption_rehearsal.py` (its branch was
written before system messages: with extension and MCP tools reverse
still refuses, limit 5).
Worker decisions (DE44r):

- *Pi reference.* Pi durable 1.5.0 has no export to the coding agent's
  session file (`session-export.ts` serializes a session-manager branch);
  its context leads with the baseline system message
  (`harness/context.ts` `leadWithSystem`/`findBaseline`) and its prepare
  plans sections and tools against the replay (`harness/prompt.ts`
  `planSystemEntries`). Pi's agent (the ordinary loop) inserts its system
  message before the first pending message (`agent-loop.ts`
  `declareToolChanges`) and its session file never leads.
- *The agent's sections are the ordinary loop's (limit 7).* `pipy.builtin`
  renders the stored template's prompt split into the ordinary section
  names (`ordinary_catalog.ordinary_sections`: the untagged `preamble`,
  then the tagged sections in Pi `buildSystemPromptSections` order; a
  prompt that splits no such way is one `preamble`, as the ordinary loop
  records it) instead of one `pipy-system-prompt` section. Planned against
  an imported branch, nothing changes when the configuration is the same
  and a changed section is patched by name, as the ordinary loop does.
  Chosen over a per-store adoption rule: one representation for fresh and
  migrated stores, no generic durable change; a store written before
  replaces its `pipy-system-prompt` section once at its next request
  (same prompt text).
- *Imported declarations are adopted, not removed.* The seed proof of an
  agent-bound store (the product open passes the agent, the passive
  viewer always; the export reads the draft, which is the same either
  way) takes the
  imported declarations as the authority
  (`legacy_seed.adopted_authority`): the agent declares the tools they
  lack at its first prepare. The agent cannot remove an imported
  declaration its binding did not authorize (DE21), so `migrate stage`
  refuses `unsupported: imported_tools (names)` (quoted and escaped)
  before the stage is published (`unadoptable_tools`). A declaration the
  branch removed again may be any the template authorizes (the seed
  proof's `historical`), as the run's authority does.
- *The agent also without extension or MCP tools.* The open continues
  with the ordinary catalog's history agent when the history holds
  imported system messages, not only `pi.system` rows
  (`durable_product_api._system_rows`): an adopting run writes none, and
  without the agent nothing would remove the declarations the workspace
  dropped.
- *The export carries the rows (limit 3).* Dropping them would lose the
  `<mcp_servers>` section the stored template lacks. Each row is exported
  as a native system message where its entry stands, and the proof is
  DE41's: the ordinary request on the exported tree equals durable
  preparation, anchors included, every declaration authorized by the
  current catalog, and the seed read as its draft (`legacy_seed.seed_draft`; the full
  request proof covers it). On a branch with the ordinary system state
  the rows are patches after the imported leading message and the
  positions agree. Review round 1 rejected the first design, which proved
  only that Pi's lead moved the first row's anchor: a model with
  `supportsMidConvoSystemMessages` would be sent the reversed tree's row
  as a later update, and the reverse does not know the model, so a branch
  written before system messages still refuses. Round 1 also asked to
  authorize declarations of earlier bindings in the proof, as generation
  does; round 2 showed that unsound (the agent's request hides a dropped
  tool's declarations, `generation_agent.project_history`, the native
  tree keeps them for providers with native tool changes), so that
  reverse refuses from the run that bound the catalog without them until
  a run with the tools back. Round 3: the same holds for a removal of a
  tool the catalog does not offer, so every name a system message
  declares or removes must be offered. Round 4 asked to apply it only
  where durable preparation hides (a writer without an agent, the
  explicit SDK, keeps the removal): disputed and kept, because the
  export cannot know the next writer and the ordinary routes continue
  every store with imported system messages with the agent; a refusal
  keeps the store selected and loses nothing. Its sections are the
  ordinary names, so the ordinary loop on the exported tree declares
  nothing new.
- *Limits (documented, not handled).*
  1. Pi's planner re-sends every section when one is added before
     existing ones and re-declares every tool when the order differs; the
     ordinary loop appends a new section (its prompt then lists it last).
  2. The agent's row follows the turn's user message, the ordinary
     loop's precedes it: different only on a model that takes system
     messages mid-conversation.
  3. A prompt whose own text mimics the ordinary tags splits at the first
     reading that renders it back exactly; the prompt text is unchanged.
  4. The passive viewer proves the imported draft with the adopted
     authority (it does not know the writer's agent), so it can show an
     imported branch a writer without an agent refuses to seed.
  5. ~~Reverse after extension or MCP use of a branch written before
     system messages refuses `the exported tree would send another
     request`: Pi durable leads with the agent's first row, which a
     native record cannot.~~ *Lifted by DE44x* (no system message moves
     ahead of an active seed). Reverse after a run bound a catalog
     without a tool the history declares or removes still refuses, until
     a run with the tool back (the agent's request hides those).

*DE44q with DE44r (integration fix, 2026-12-12).* After the merge,
`test_children_of_a_migrated_store_carry_its_imported_history` failed:
the DE41 tree's imported system message (a compaction checkpoint's saved
prompt, no sections) makes `_system_rows` true, so the parent continues
with the ordinary history agent, while its clone, whose copied system
messages are `CHILD_KIND` rows, did not, and sent the imported prompt and
summary without the ordinary sections. The parent was right: the
ordinary loop on the same tree (the ordinary SDK on a copy, the DE44r
oracle) sends the imported prompt, its pending section patch (the
ordinary sections) and the compaction summary, which is the parent's
request (the summary is appended last in both; the failing assertion
only truncated it); Pi durable 1.5.0 plans sections against a fork's
context as against its parent's (`planSystemEntries`, the agent is always
bound). Decisions:

- *A child binds the agent its parent binds.* `_system_rows` also counts
  a `CHILD_KIND` row holding a system message, and a child whose parent's
  `_system_rows` held when it was created is marked in its header
  (`history_agent: true`, only with `parent_session`; openers that
  predate the key refuse the store as `incompatible`, as for every
  header key): it binds the history agent at every open as its parent
  does, also when its copied context has no system message (a reset or
  handoff drops the rows from the context, a fork can start before the
  first row). With extension or MCP tools both bind the running
  lifetime's agent, as before. Review round 1 rejected the first design,
  which inferred the binding from the copied rows alone: after a reset
  the clone sent no sections where the parent sent the agent's full row.
- *The child's proof uses the parent's authority.* `read_branch` proves
  an unseeded parent's draft with the parent's agent
  (`legacy_seed(agent=...)`), and both sides of the child's proof take
  the adopted authority over the copied system messages, with the
  template's declarations and those of the parent's earlier catalogs
  (`catalog_rebinding.earlier_declarations`, as the parent's run
  authorizes them) as historical (`legacy_seed.adopted`). Before, a clone
  of an unseeded agent store whose branch lacks a declaration the agent
  adds (a tool the branch removed and the catalog offers again), and a
  clone after a run bound a catalog without an imported tool, refused
  `not_supported`, though the parent continues. Like the agent's request
  (`generation_agent.project_history`), the proof also hides the names
  the copied system messages declare or remove that the template does
  not offer, so a child right after a rebind dropped an imported tool, a
  fork before the agent's removal row and a clone of such a child (whose
  own header has no earlier catalogs) are published (round 2); an
  offered tool whose imported declaration differs from the current one
  still needs the earlier catalog's declaration, which a grandchild no
  longer has, so it refuses `not_supported` there. A startup `--fork` of a
  SQLite store proves with the agent the ordinary routes bind there (the
  history agent when `_system_rows` holds), so an unseeded store whose
  imported system message declares fewer tools than the catalog forks as
  it clones (round 1).
- *What the seed proof covers on the agent path.* The proof
  (`legacy_seed`, `Branch._prove`) compares requests without agent
  preparation; it shows that the durable context (messages, anchors,
  summary, authorized declarations) equals the ordinary loop's or the
  parent's. The agent's own entries are planned on top by the same
  function of that system state (`plan_system_entries` against the
  replay, as the ordinary loop's `system_prompt_input` and
  `declare_tool_changes` against the transcript), so equal contexts with
  the same agent give equal first requests. The tests check the actual
  first request against the oracle where sections are added:
  `test_a_clone_of_an_agent_adopting_store_sends_the_ordinary_loop_s_request`
  (DE41 tree, history agent; parent equals the ordinary loop, clone
  equals parent, before and after the seed),
  `test_a_child_keeps_its_parent_s_agent_without_copied_system_messages`
  (after a reset and a handoff),
  `test_a_startup_fork_of_an_unseeded_store_proves_with_the_history_agent`,
  and `test_a_clone_adopts_what_its_parent_adopts` and
  `test_a_child_after_the_catalog_dropped_imported_tools` in
  `test_migrated_system_state.py` (extension and MCP agent: a branch that
  removed `greet`, before and after the seed; a store whose catalog
  dropped the imported tools: a clone after the removing run and right
  after the rebind, a clone of a clone, a fork before the removal).
- *Startup `--fork`.* A child published without an agent whose copied
  context carries system messages now binds the history agent at its
  open as well (the ordinary routes pass it), as a store holding those
  system messages does; before, it replayed them without the agent's
  sections. Not separately tested against the ordinary loop (the DE44q
  startup test compares the messages only, its prompts differ by the
  CLI prompt). DE44q limit 6
  (an agent-bound startup `--fork` refuses such a branch) is unchanged.

*DE44h blockers after DE44r:*

1. File references (`file_references`), owner DE44c with the DE39
   privacy rules (unchanged).
2. `input_runtime` other than `auto`, owner DE42 (unchanged).
3. DE44q item 3 without its system-state parts: the unbound extension
   parts, codemode only under DE38c1 limits 1–2, a startup `--fork` of a
   branch with system messages whose child binds an agent (DE44q limit
   6), trust hooks without a UI in the terminal; reverse after extension
   or MCP use only for a branch written before system messages (DE44r
   limit 5).
4. Busy input and streaming in the terminal (DE44s), children of
   sessions and RPC `get_tree` (DE44q) and catalog drift (DE44p) are no
   blockers; otherwise unchanged from DE44o item 4.


**DE44u — project trust on the ordinary durable terminal.** Lift the DE44h
blocker "trust hooks without a UI in the terminal" (DE44l limit 8, DE44f
limit 5): plain `pipy` under the durable policy resolves project trust as
the ordinary non-durable TUI does (the startup question, `project_trust`
hooks with the terminal's UI context, the same persisted decision) and the
global extensions activate once, their batch reused by the binding.
Headless routes keep their behaviour unless the ordinary route differs.
Refusals before any store write. Memory, SQLite and reopened SQLite.

*Status (2026-12-12): DE44u implemented.* [Project trust](../durable-tui.md#project-trust-de44u)
Tests: `tests/durable/test_tui_trust.py` (plain `pipy` in a real PTY: the
`Trust project folder?` question on a new SQLite store, `Trust` saved and
the project's `APPEND_SYSTEM.md` sent, `-c` reopening without asking and
sending it again; `Do not trust` on Memory saved, the ordinary warning
once, the project prompt not sent, `/trust` saving `Trust` for the next
start while the lifetime stays untrusted; a global extension's
`project_trust` hook drawing its `select` on the terminal, its remembered
decision saved and the extension activated once. In process, one
activation per start on the terminal (SQLite, reopened, Memory), print and
JSON (SQLite, Memory) and RPC, and after the binding refuses
`extension_hooks` with no store written). Each failed before the change (two
activations, no question, no hook dialog). Worker decisions (DE44u):

- *The ordinary resolution, not a copy.* The durable terminal calls the
  ordinary startup resolution (`cli._resolve_runtime_project_trust_startup`
  through `headless_durable._settings`) with `interactive_tty` from the
  startup's stdin check, as the ordinary TUI does: the override, the
  no-resources rung, the extensions' decision (`mode` `tui`, `has_ui`, the
  startup UI driver), the saved decision, `defaultProjectTrust`, then the
  question (`run_startup_project_trust_selector`). It runs after the
  session is selected (the `-r` picker first, as in the ordinary start)
  and before the provider profile, the catalog or any store write; the
  question and the hooks' dialogs use the same temporary terminal UI on
  stdout as in the ordinary start, closed before the durable terminal
  paints on stderr.
- *One activation: finalize, never re-activate.* `headless_durable._settings`
  returns the pending batch the `project_trust` hooks ran in;
  `cli_catalog(preloaded=...)` hands it through `bind_catalog` and
  `open_host_agent` to `_activate_workspace_extensions(preloaded=...)`,
  which finalizes it with `activate_extension_batch(preloaded=...)` in the
  discovered order and the binding's reserved names, as the ordinary start
  does (`_build_extension_activation_batch(preloaded=...)`): a global
  extension keeps its activation, a project extension trust admitted is
  activated then, and one no longer discovered is disposed. Ownership: the
  route calls `headless_durable.release(pending)` once the catalog is
  bound or the start failed; disposal is idempotent (a claimed activation
  is empty), so the finally needs no state. Print, JSON and RPC take the
  same path, which matches their ordinary forms (one activation each).
- *Pi's warning and `/trust`.* An untrusted project with protected
  resources shows the ordinary warning after the session's rows (Pi
  `renderProjectTrustWarningIfNeeded`); its advice names `/trust`, so the
  terminal takes `/trust` on an ordinary start (`handle_trust_command`, the
  ordinary selector on the terminal's UI), saved for the next start; the
  running session keeps its trust, as in the ordinary TUI and Pi.
  `pipy durable tui` keeps its explicit host (no question, no `/trust`).
- *Headless routes compared.* The ordinary print, JSON and RPC starts
  resolve trust with `interactive_tty` off: no question, hooks with
  `has_ui` false and their mode. The durable routes did and still do the
  same; only their double activation differed and is gone. The SDK
  resolves no trust (`project_trusted=False`, unchanged).
- *Pi and tmux comparison.* The pinned Pi durable 1.5.0 has no interactive
  mode (design decision 6), so Pi 1.9's interactive mode is the Pi
  reference. Sampled tmux frames (110x40, 100 ms) of the durable terminal,
  the ordinary TUI and Pi 1.9 in a workspace with protected resources: the
  durable and ordinary question frames are identical (title, path, two
  explanation rows, five choices, `→ Trust` first); after `Do not trust`
  both show the same warning once under the startup rows and saved
  `false`; `/trust` opens the same `Project trust` selector (saved and
  current decision rows, cursor on the saved choice) and shows the same
  `saved trust decision: trusted. Restart pipy ...` notice. Pi asks the
  same five choices and shows the same warning, `/trust` selector and
  notice in its own wording (an ordinary-pipy difference, not a durable
  one). No frame repeated a row or left the question on screen.
- *Review round 1 (gpt-6.2-sol, high): 1 Warning, 2 Suggestions.* (1)
  "the hooks get a UI with stdout redirected": accepted at first and
  repaired with a second stdout check, but round 2 showed the startup
  check the terminal is given (`cli._startup_stdin_is_tty`) already
  requires stdin and stdout to be terminals; the round-1 failure came
  from the in-process fixture replacing that check. The extra check was
  removed; `test_a_redirected_stdout_gives_the_hooks_no_ui` keeps the
  real check as a guard. (2) the unsupported-command notice names `/trust`
  on an ordinary start. (3) the docs say the hooks stop at the first
  decision.
- *Review round 2 (gpt-6.2-sol, high): 1 Warning, accepted* (the record
  and the test above); no behaviour change, so no further round.
- *Limits (documented, not handled).*
  1. As in the ordinary start, the question and the hooks' dialogs need
     stdout to be a terminal: `pipy > file` under the durable policy (stdin
     and stderr a terminal) asks nothing, runs the hooks without a UI
     and an undecided project stays untrusted for that lifetime, not
     saved.
  2. `pipy durable migrate stage` still resolves trust with the headless
     resolution and disposes the decision's batch, so its catalog
     activates the global extensions a second time (an explicit command;
     its code is DE44r's, changed in parallel).
  3. The hooks run, and the question is asked, before the durable terminal
     paints, as in the ordinary start; their notifications go to stderr
     there, not to the transcript.

*DE44h blockers after DE44u:*

1. File references (`file_references`), owner DE44c with the DE39
   privacy rules (unchanged).
2. `input_runtime` other than `auto`, owner DE42 (unchanged).
3. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2), a startup `--fork` of a branch with system
   messages whose child binds an agent (DE44q limit 6), reverse after
   extension or MCP use only for a branch written before system messages
   (DE44r limit 5).
4. Trust hooks without a UI in the terminal are no longer a blocker
   (DE44u), nor are busy input and streaming in the terminal (DE44s),
   imported system state on migration (DE44r), children of sessions and
   RPC `get_tree` (DE44q) or catalog drift (DE44p).

**DE44t — file references on the ordinary durable routes.** Lift the
DE44h blocker "file references" (DE44c refusal `file_references`, DE44m
blocker item 1). The ordinary run sends an `@path`/`@image:` reference's
content as a transient provider-only overlay for that turn and stores the
typed text; a durable run must recover the same request after SIGKILL,
retries and reopen. Design the stored, private per-submission record,
when it is read, how recovery resends it once per turn, what later turns
see (compared with Pi durable 1.5.0, `f9a26365`, and the ordinary loop),
and the DE39 privacy rules for telemetry, exports, the viewer,
`get_entries`/`get_tree`, reverse export and children. Images go through
the DE44n/o path and limits; a missing or unreadable file answers as the
ordinary route does. Memory, SQLite and reopened SQLite; SIGKILL before
and after admission.

*Status (2026-12-12): DE44t implemented.* [Input references](../durable-generation.md#input-references-de44t)
Tests: `tests/durable/test_ordinary_file_references.py` (RPC, Memory and
SQLite: the run's first request and its tool round send the excerpt text,
a later turn and a reopened store's turn the typed text, events,
`get_messages`, `get_entries` and `get_tree` carry no excerpt; a
follow-up's run sends its own excerpt and the earlier input typed; a
retried request sends it again; a missing file and an `@image:` reference
answer with the ordinary lines, the image stored and sent in every later
history; inspection, reports and a clone carry none, and only the parent
store's bytes hold it; SIGKILL before and after the admission commit,
the file changed after the kill: the committed admission recovers the
excerpt it stored, the uncommitted one is admitted again with the new
content, each sent once, a third process runs nothing),
`test_file_references_send_the_ordinary_sdk_requests` in
`test_ordinary_sdk.py` (the durable SDK's requests equal the ordinary
non-durable SDK's for the turn and the next one; Memory, SQLite and a
reopened SQLite store; the skipped-reference line on `diagnostic_sink`),
`test_file_references_resolve_as_in_the_ordinary_run` in
`test_ordinary_headless.py` (print and JSON, Memory and SQLite, then `-c`),
`test_a_typed_reference_resolves_as_in_the_ordinary_tui` and
`test_the_terminal_admits_the_provider_text` in `test_ordinary_tui.py`,
`test_an_input_s_reference_text_is_sent_and_never_exported` in
`test_legacy_reverse_export.py`, and the updated refusal tests in
`test_ordinary_start.py`, `test_ordinary_rpc.py` and
`test_durable_tui_compact.py`. Worker decisions (DE44t):

- *Resolution is the ordinary loop's.* Every ordinary route resolves an
  input's references with the ordinary preparer's two resolvers
  (`resolve_file_references`, then `resolve_image_attachments`, the same
  workspace, limits and diagnostic lines in the same order;
  `product_durable.resolve_references`). A resource expansion reads none,
  as the ordinary resource turn. A missing, unreadable, binary-image or
  over-budget reference is skipped with its line; the input is admitted
  (the ordinary route never refuses one). The lines go where the route
  shows diagnostics: stderr (print, JSON, RPC, the terminal before it
  paints, with the ordinary prefix only once), the terminal's notices,
  the SDK's `diagnostic_sink`.
- *What is stored.* The user message stores the typed text, as the
  ordinary session file does. When a file loaded, the text with its
  excerpts (the ordinary `augmented_prompt`) is a private `pipy.reference`
  document keyed by the submission, `{"input", "text"}`, written in the
  admission's commit (`provider_text` of the product's `submit`, `steer`
  and `follow_up` and of the sync `submit`), so it is stored or lost with
  the admission. The content is stored, not a hash plus bytes: it is
  bounded (64 KiB of excerpts, the user message cap) and a hash would need
  the file, which may change after admission. A known request's resend
  keeps what its admission stored and gains no record.
- *When it is read; recovery.* Only generation's prepare reads it
  (`input_references.run_references`): the records of the inputs placed
  in the run it serves (a retry generation's, the retried run's), applied
  to the user message their entry contributes while it stands as stored
  (an edit's replacement keeps its text). The request derived from it is
  frozen in the prepare checkpoint as every request is. A kill before the
  admission commit leaves nothing; after it, recovery prepares from the
  record, so the request carries the excerpt read at admission, once per
  attempt, whatever the file holds by then.
- *What later turns see: the typed text.* The ordinary loop rewrites its
  accepted message for every request of the turn
  (`transformed_request_messages` with `provider_user_input`) and later
  turns send the stored typed text. Pi has no prompt `@path` expansion
  (its editor `@` only completes a path, sent as typed in every request;
  its CLI `@file` arguments become the stored message text), so its later
  requests carry the typed text as well. The durable route therefore
  sends the excerpt in every request of the input's run (first request,
  tool rounds, retries, a recovered or reopened attempt) and the typed
  text afterwards. Sending it in every later history (as Pi sends stored
  images) was not chosen: it would change what the ordinary loop sends,
  and children and the reverse export would then have to carry it.
- *Images.* `@image:` images are stored user images (DE44n/o): the
  message carries them after its text, every later history sends them, a
  blocked or text-only model gets Pi's placeholder, reverse migration
  refuses a store holding them, views show them as RPC images. On the
  RPC route they follow the input's `images` under the same limits (a
  combined list over the limits refuses with the DE44n `images:` error).
  The ordinary non-durable route sends them with the turn's first request
  only (recorded under DE44o, not changed here).
- *Steering and follow-ups.* A `steer` or `follow_up` resolves its
  references at admission too; its record applies to the run it is placed
  in. The ordinary queue delivers queued steering and follow-ups without
  the accepted-input preparer, so their typed text goes unresolved there;
  one rule for every input keeps the record simple and gives the typed
  reference its meaning.
- *Privacy (DE39).* Only generation reads the record. Events,
  `get_messages`, `get_entries`, `get_tree` and completed views show the
  typed text, as the ordinary route shows it; inspection, reports and
  telemetry carry no content. Children copy the context, not the record
  (the family forks `initial`); the source is idle, so the run that used
  it is over and the child's next request equals the parent's. The
  reverse export writes the typed text, which is what the ordinary
  session file stores; the record is bookkeeping of a finished run and
  does not refuse the export (only `host.` documents do).
- *Surfaces.* `expand_prompt` returns an `OrdinaryInput` (text, images,
  provider text); `OrdinaryStart` carries its workspace;
  `DurableBackedProductSession.submit_input` admits an expanded input
  (print and JSON expand before the store exists); the terminal binding's
  `admit` check became `resolve`.
- *Known requests.* A known request ID answers with its submission before
  its provider text is checked, so a file that changed since cannot
  refuse a resend; a new input whose text with excerpts or images exceeds
  the input limit refuses `invalid_request` on every route, as the text
  alone does.
- *Limits (documented, not handled).*
  1. Queued steering and follow-ups resolve their references (above);
     the ordinary queue sends their typed text.
  2. A run that a later compaction cuts before the referenced message
     (an overflow compaction inside the same run) sends the summary, not
     the excerpt, as the stored message is gone from the context.
  3. The record stays in the store after its run, as the request
     checkpoint that froze it does; nothing reads it again.
  4. The blocking-compaction estimate counts the typed text of messages
     after the last reported usage, not the excerpt, as the ordinary
     loop's transcript estimate does.
- *Review (gpt-6.2-sol, high).* Round 1 (base 0a6834ad): 1 Critical,
  1 Warning, both accepted and repaired with regression tests: an RPC
  resend of a committed request ID refused `invalid_request` once its
  referenced file had grown past the input limit (the provider text is
  now checked after the known-key answer); a terminal prompt over the
  input limit with an `@image:` raised a raw `ValueError` (now
  `invalid_request`, as the text alone). Round 2 (recorded baseline of
  round 1): CLEAN.

*DE44h blockers after DE44t:*

1. `input_runtime` other than `auto`, owner DE42 (unchanged).
2. Unchanged from DE44u item 3: the unbound extension parts (DE44l
   limit 4, codemode only under DE38c1 limits 1–2), a startup `--fork` of
   a branch with system messages whose child binds an agent (DE44q limit
   6), reverse after extension or MCP use only for a branch written
   before system messages (DE44r limit 5).
3. File references are no longer a blocker (DE44t), nor are trust hooks
   (DE44u), busy input and streaming (DE44s), imported system state
   (DE44r), children, RPC `get_tree` and catalog drift (DE44p, DE44q).

**DE44v — extension hooks and commands on the ordinary durable routes.**
Lift the part of the DE44h blocker "unbound extension parts" (DE44l limit
4) that covers extension hooks and extension commands: a `/` prompt
naming an extension command refused `commands`, and an activated
extension that registered any hook refused `extension_hooks` on print,
JSON, RPC, the SDK and the terminal. Bind them as the ordinary loop and
Pi durable 1.5.0 (f9a26365) do: which hooks fire, when, with what
payload; which may change a request or tool call and how that change is
stored so recovery after SIGKILL replays the same request; commands
dispatched like the ordinary route. What cannot keep the ordinary meaning
refuses by name before any store write. MCP resource tools, reaching
tools and named deferred tools stay as they are. Memory, SQLite and
reopened SQLite; SIGKILL around a hook.

*Status (2026-12-12): DE44v implemented.* [Ordinary extension hooks](../durable-hooks.md#ordinary-extension-hooks-and-commands-de44v)
Tests: `tests/durable/test_ordinary_extension_hooks.py` (a global
extension `watch` logging each hook and command: print on SQLite and
Memory runs `tool_call` (greet's input changed in place, the tool runs
with it) and `tool_result` (greet's result transformed) once per call,
the next request carries the hooked result, the store's catalog holds no
`pipy.hooks` tool, and a reopen sends the stored result without running a
hook; JSON on SQLite and Memory with a `ToolBlock`: the MCP tool never
runs, its blocked result carries the reason and reaches no `tool_result`
hook; hooks without extension tools make the built-in tools registry
tools so `ls` reaches both hooks; `input` hooks on print and JSON
(SQLite, Memory): the stored input is the hooks' text, a handled prompt
admits nothing and calls no provider, JSON writes only the session
header, a reopen sends the stored text without asking the hooks;
extension commands on print and JSON (SQLite, Memory) run before the
`input` hooks, write nothing to stdout, report a failure as Pi's
`Extension error (command:broken): boom`; `/mcp` still refuses
`commands` before any file; the SDK returns the last result for a command
and a handled text and admits `swapped`; RPC on SQLite and Memory answers
`handled` for a command, a failed command (after Pi's `extension_error`
line) and a handled input, refuses a queued command with Pi's text and
runs the hooks' text; the terminal runs typed commands (a failure is the
ordinary notice), applies `input` hooks to typed prompts and accepts a
positional extension command; a hook for `session_start`, `turn_end`,
`before_agent_start` or `user_bash` refuses `extension_hooks` naming the
event on print and JSON before any file; `--no-tools` binds no agent and
still runs `input` hooks; a SIGKILL inside the `tool_call` hook before
the intent commits (the hook runs again on recovery, the tool once with
the hooked arguments) and after the receipt the `tool_result` hook shaped
(nothing runs again), each recovered by JSON in another process and
reopened twice by independent owners). 25 of its 26 tests fail on the
base commit (the `/mcp` refusal held before); review round 1 added three
(a resource before an extension command of the same name, text typed
during a run meeting the `input` hooks once, the hooks' context and
decisions: arguments `1` to `True`, no `tool_result` hook on an abort,
flags for `input` hooks) and extended the RPC test (`get_commands`, a
resend of a committed `id` runs no hook or command), each failing on the
round's commit; round 2 added `test_de45c_abort_hooks.py`'s
`started` case (Memory, SQLite) and a resend too large to admit, a
fallback whose hooked text reads `/quit` (round 3: each input meets the
hooks once). Updated:
`test_ordinary_start.py` (an extension command runs; a positional
`/nope` still refuses), `test_ordinary_extension_catalog.py`,
`test_tui_trust.py` and `test_durable_migrate_cli.py` (their refusal now
comes from a `session_start` or `turn_end` hook). Worker decisions
(DE44v):

- *Through the durable hooks, not beside them.* `tool_call` and
  `tool_result` hooks run as the DE22b `beforeTool` and `afterTool`
  handlers of one `pipy.hooks` registry extension
  (`ordinary_hooks.OrdinaryHooks`), which run the ordinary dispatchers
  (`dispatch_tool_call_hooks`, `dispatch_tool_result_hooks`) on a worker
  thread with the ordinary events and order across extensions. So the
  tool task stores what the hooks decided exactly as it stores a Pi
  durable hook's decision: the replaced arguments in the intent, a block
  as the blocked result, a transformed result in the receipt. One
  extension keeps the ordinary hook order (registration order across
  extensions) independent of the registry's extension order. The name is
  reserved like `pipy.builtin`. Hooks need an agent: when any tool can be
  called (extension tools or selected built-ins) the extension is
  installed and an agent bound (the built-ins become `pipy.builtin`
  registry tools as in DE44l); with `--no-tools` nothing is installed and
  the store stays a DE44i store.
- *Recorded by the consuming commit, rerun before it (Pi).* A hook result
  is not stored on its own. Pi durable's `HookRunner` keeps a hook's
  decision only in the commit that consumes it and reruns the phase's
  hooks after a crash before that commit; native does the same. A
  separate commit per hook result would add a write per call and still
  leave the window between the hook and its write; the ordinary hook API
  has no memo to make a rerun reproduce an earlier decision, so an effect
  outside the session in that window can repeat (documented for extension
  authors). After the commit the intent's arguments and the receipt's
  result are replayed, so the recovered request is the one the crashed
  writer would have sent (tested with SIGKILL at both points).
- *The ordinary result rules.* `tool_result` hooks run on a result the
  tool returned (`ToolHookCall.code` `None`), not on results the Harness
  writes instead (`blocked`, `invalid_arguments`, `tool_unavailable`,
  `interrupted`, `restart_limit`, `abandoned`): the ordinary loop runs
  them only for a call that reached its `tool_call` hooks and settled.
  An abort's `aborted` result runs them only when the call's intent had
  committed: the durable abort writes the same code for a call still in
  its `call` phase, so `ToolHookCall` gained `started` (native, `None`
  outside an abort's result), set from the aborted frame's intent (review
  rounds 1 and 2: skipping every abort left a sanitizing hook's output
  raw). The `beforeTool` handler always returns the hooks'
  arguments (`{"arguments": ...}`), so an edit Python equality cannot see
  (`1` to `True`) still reaches the validator and the intent.
- *`input` hooks and commands at the prompt boundary.* `expand_prompt`
  follows `dispatch_prompt`: an activated extension's command runs (no
  run, nothing stored), then the `input` hooks, then skill and template
  expansion of their text. It runs before the store is opened, so a
  handled prompt admits nothing and the admitted input is the hooks' text;
  recovery replays the stored input and never asks the hooks again. Each
  route keeps its ordinary answer (print: no stdout, exit 0; JSON: the
  session header only; RPC: `handled`, a failed command's
  `extension_error` line, `steer`/`follow_up` refusing a command with Pi's
  `_throwIfExtensionCommand` text, the command on its own thread joined
  before EOF closes the store; SDK: the last result; terminal: typed
  commands after its built-ins and after a skill, template or custom
  command of the same name (the ordinary `dispatch_command` order), typed
  prompts and resource lines meeting the `input` hooks first, as
  `_dispatch_resource_command` does, and text typed during a run meeting
  them before it is queued, not again when it falls back to the next
  prompt, which sends it as a prompt even when the hooks' text reads as
  a command). RPC `get_commands` lists the commands as `--mode rpc` does; a
  resend of a committed request `id` is answered with its submission
  before any command or hook runs, whatever its text (review rounds 1
  and 2; an empty `message` is still refused first, as the ordinary RPC
  refuses it, round 3). A `ToolResultTransform` on an abort's result keeps
  no `structured_content` (a Harness result never does, Pi
  `afterHarnessResult`).
- *Context.* Hooks and commands get the durable route's extension tool
  context (DE44l): workspace, extension flags, project trust, no UI,
  notices on the route's line. A command's session controls raise
  `ExtensionCapabilityError` (reported as its failure); messages waiting
  in the outboxes after a command or the `input` hooks are dropped with a
  notice instead of waiting unseen (integration review round 2: all of
  them, not attributed to one command).
- *Refused by name.* Every other event names itself in the
  `extension_hooks` refusal. Observers (`session_start`, `turn_end`, ...)
  fire in the ordinary loop from live agent events and session
  transitions; on a durable route they would need committed projections
  of every route and the transition reasons, and `before_agent_start`,
  `before_provider_request` and `before_provider_headers` change requests
  whose recovered form the slice would have to store; each is a later
  slice's design.
- *Limits (documented, not handled).*
  1. Hooks for any event other than `tool_call`, `tool_result` and
     `input` refuse `extension_hooks`: the lifecycle observers
     (`session_start`, `session_shutdown`, `agent_start`, `agent_end`,
     `agent_settled`, `turn_start`, `turn_end`, `mcp_servers_change`),
     `before_agent_start`, `before_provider_request`,
     `before_provider_headers`, `user_bash` and the `session_before_*`
     decisions. DE44h blocker; owner: a later DE44 slice.
     *Narrowed by DE44z: only `before_agent_start`,
     `before_provider_request`, `before_provider_headers` and
     `mcp_servers_change` still refuse (DE44z limits 1 and 2).*
  2. No UI for hooks and commands (`ctx.has_ui` false, also in the
     terminal and RPC): a dialog gets its no-UI answer where the ordinary
     TUI or RPC would ask. Notices go to stderr or the transcript, also
     in print and JSON, where the ordinary prompt mode drops them.
  3. A blocked call's result is Pi durable's `Tool call blocked: <reason>`
     (ordinary: `blocked by extension: <reason>`) and a `ToolBlock` with
     `terminate=True` does not end the run (no terminate hint on the
     durable block).
  4. A command's session controls (`append_entry`, `set_session_name`,
     `set_label`, `send_message`, `complete`, `set_model`,
     `set_thinking_level`, `set_active_tools`) are not available and
     messages it queues are dropped with a notice; `/mcp` still refuses
     `commands`.
  5. An effect a `tool_call` or `tool_result` hook causes outside the
     session repeats when the writer dies after the hook and before the
     intent or receipt commits (Pi durable's rule, without a memo for
     ordinary hooks).
  6. RPC runs `input` hooks on its command reader (the ordinary RPC runs
     a queued message's hooks on a worker): a slow hook delays the
     commands sent after it, `abort` included. A worker would let a later
     `abort` or control overtake the input it follows; kept on the reader
     for the ordering. RPC `get_commands` lists no prompt templates or
     skills yet.

**DE44w — the line-mode REPL under the durable policy.** Lift the DE44h
blocker "`input_runtime` other than `auto`" (DE44m blocker item 2, the
DE44f refusal `input_runtime`). On the ordinary route `--input-runtime`
(an internal, de-emphasized flag, `docs/parity-plan.md` decision 3)
selects the line-mode REPL's input adapter: `plain`, `readline`,
`slash-menu` or `prompt-toolkit`, and `auto` picks the terminal editor
when stdin and stderr are a terminal (`CodingSession._build_terminal_ui`)
and otherwise the best line adapter (`native_repl_input_for`, plain for
piped stdin). The durable terminal had only its editor and refused every
other value, and refused a start without a terminal (`terminal`).

- *Decision: the ordinary rule, one line loop.* The durable start applies
  the same rule: the editor for `auto` on a terminal, the line mode
  otherwise. Mapping `prompt-toolkit` to the editor and `plain` to a loop
  was not chosen: every explicit value means "no editor, this line
  adapter" on the ordinary route, and the adapters already exist
  (`native_repl_input_for`), so one loop serves them all with the
  ordinary meaning. The explicit runtime is checked first with the
  ordinary startup check (`validate_native_repl_input_runtime`, on the
  selected session's workspace), so an editor runtime without a terminal
  or a missing `prompt_toolkit` refuses with the ordinary status and
  message before any session write.
- *Non-terminal stdin.* The ordinary route differs from the former
  refusal: a non-TTY stdin stays interactive and its lines are prompts
  (`_select_repl_app_mode`). The durable line mode reads them the same
  way, so the `terminal` refusal is gone; `-p` keeps the print route.
- *Same session, another surface.* `durable_line.DurableLineSession`
  subclasses the terminal session (`DurableTerminalSession`): connect,
  the resume of an unfinished run, admission, `/compact`, `/tree`,
  children and transitions (`/fork <id>`, `/clone`, `/new`, `/name`,
  `/resume`), skill and template expansion, file references (DE44t),
  refusals and notices are the editor's code. Only the surface differs:
  notices and errors on stderr, committed facts through the ordinary
  line-mode renderer (`_ToolLoopRenderer`: answers on stdout, the rest on
  stderr) from the same committed watch (`attach_transcript` with
  `live=False`, so a call prints with its result), no queue and no busy
  input. A feed's baseline (history committed before this lifetime, a
  fork's inherited messages, a migrated session's imported branch) is not
  printed, as the ordinary line mode prints no restored history.
- *Ctrl+C.* While a run or `/compact` executes, Ctrl+C calls the
  product's `abort()` (the Escape of the editor); the committed end prints
  `Operation aborted` (`Compaction cancelled` for `/compact`) and the next
  line is read. One abort at a time: a
  Ctrl+C after an abort that found no live work yet (still admitting)
  aborts again; a Ctrl+C while an abort is pending disconnects (status
  130). The wait polls every 50 ms: a lock wait without a timeout is not
  interrupted by SIGINT on macOS. Ctrl+C at the prompt prints a newline
  and ends with status 0, as the ordinary line mode; EOF, `/quit` and
  `/exit` end with 0.
- *Comparison with the ordinary line-mode REPL* (same flags, `plain`,
  fake provider, piped and PTY): same input separator before each read,
  same input adapters, the prompt shown by the same user-message renderer,
  answers on stdout and diagnostics on stderr, same Ctrl+C at the prompt,
  no restored history on `-c`, bare `/fork` forks at the leaf, `/trust`
  answers with the ordinary line-mode notice. Differences (recorded, not
  handled):
  1. No startup header (version, key hints, resources) and no footer rows
     (working directory, context usage, model) before each prompt; the
     durable session's line (`Durable session <name> (new store)`) is
     printed instead, and no `session finalized` line at the end.
  2. An answer prints when it commits, not delta by delta, and no
     `Working...` line runs; a tool call prints with its result, without
     live output. The editor draws both live (DE42t, DE44s).
  3. Commands are the durable session's: other built-ins (`/model`,
     `/settings`, `/export`, `/login`, ...) and `!` lines show the durable
     notice and are never sent; `/compact` on a store without input
     refuses (`no_input`) where the ordinary line mode says `nothing to
     compact yet`; notices and refusals carry the durable wording.
     *Narrowed by DE44zk: `/model`, `/settings`, `/login` and `/logout`
     act as in the ordinary line mode; `/export`, `/reload`, the other
     built-ins and `!` lines keep the notice.*
  4. A second Ctrl+C during a pending abort disconnects; the ordinary
     line mode has no pending abort.
  5. A reopen resumes the unfinished run and prints it (the ordinary
     line mode has nothing to resume).
- *Limits (documented, not handled).*
  1. No streamed text, `Working...` line or live tool output (difference
     2).
  2. The `slash-menu`, `readline` and `prompt-toolkit` adapters complete
     the ordinary built-in commands, also those the durable session
     answers with a notice.
  3. Main-thread waits other than a run or `/compact` (connect, `/tree`,
     a transition) are not polled; Ctrl+C there takes effect when they
     return.
  4. A terminal on stdin with `ECHO` turned off counts as echoing: the
     prompt's rows replace two rows above (as in the ordinary line mode).
- *Tests* (`tests/durable/test_ordinary_line.py`, failing before the
  change): Memory with two prompts, a new SQLite store and the same store
  reopened with `-c` under `0` (B's request carries A's exchange, A is
  not printed again), piped prompts under `auto`, `auto` on a terminal
  keeps the editor, the startup refusal of `readline`, `slash-menu` and
  `prompt-toolkit` without a terminal equal to the ordinary route's
  (status, stdout, stderr; no session file), the commands, an initial
  prompt, Ctrl+C at the prompt (status 0, store released), Ctrl+C during
  a run (`Operation aborted`, then B runs); in a real PTY SIGKILL during
  prompt A's request with `plain`, then `-c` in line mode under `0`
  resumes A once, B answers, EOF exits 0 with the terminal mode
  untouched, three provider requests.

- *Review (gpt-6.2-sol, high).* Round 1 (base dff03275): 5 Warnings.
  Accepted and repaired with regression tests: stdout was not flushed
  before the next line was read (a caller on a pipe waiting for the answer
  deadlocked); the text of an answer that calls tools was dropped (the
  ordinary renderer hides it as an already streamed preamble; committed,
  it is now printed); the user-message redraw moved the cursor over rows
  the adapter never drew (an initial prompt, a skill or template
  expansion longer than the typed line): only a line the adapter just
  echoed with the same text is redrawn, the initial prompt is shown as a
  typed line. Docs: `/compact` aborted prints `Compaction cancelled`.
  Declined: the `readline` adapter writes its prompt to a redirected
  stdout; that is the ordinary route's adapter and behaviour unchanged.
  Round 2 (recorded baseline of round 1): 2 Warnings on that repair,
  accepted with regression tests: a line read from piped stdin was
  treated as echoed (only a terminal on stdin echoes it now), and the
  initial prompt's echo was written where the renderer cannot replace it
  (`TERM=dumb`; now only with cursor control). Round 3 (recorded
  baseline of round 2): 1 Warning, declined: a terminal on stdin with
  `ECHO` turned off still counts as echoing, so the prompt's rows replace
  two rows the adapter did not draw; the ordinary line mode redraws the
  same way after every read, and it is the second finding in a row made
  by the redraw repair, so the loop stopped (limit 4).

**DE44v with DE44t and DE44w (integration).** The two slices were built
in parallel; merged, they hold together on every ordinary durable route:

- *Order (decision, as the ordinary loop).* A prompt (print, JSON, the
  SDK, RPC `prompt`, `steer` and `follow_up`): an extension command first
  (`prompt` runs it and admits nothing; `steer` and `follow_up` refuse it,
  Pi `_throwIfExtensionCommand`), then the `input` hooks on the typed text, then a skill,
  template or custom command in their text is expanded (and reads no
  reference), otherwise the `@path` and `@image:` references resolve from
  the text the hooks leave (Pi's `prompt`, the ordinary
  `dispatch_prompt`, then `CodingAcceptedInputPreparer`: `_transform_input`
  and `_resolve_references` on its result). A typed terminal line follows
  the ordinary `dispatch_command`: a plain line meets the hooks and its
  references resolve from their text (a `/name` the hooks return is not
  expanded, as the ordinary accepted turn does not dispatch it again); a
  resource line is resolved first, then meets the hooks, and is resolved
  again only when they changed it (DE44v, the ordinary
  `_dispatch_resource_command`). Terminal busy steer and follow-up queue the hooks'
  text with its references (busy input expands no resource, DE44s). So a
  hook may add or remove a reference on every route.
- *Resends.* An RPC resend of a committed request `id` is answered with
  its submission before any command, hook or reference read, whatever its
  text: the stored reference record of its admission stays the one the
  run sends.
- *Line mode.* The DE44w line-mode loop drives the same terminal session
  and binding as the editor, so a typed line runs the same extension
  commands (after the terminal's own commands), `input` hooks and
  references; it reads no busy input, so the busy rules do not apply.
- *Tests.* `tests/durable/test_ordinary_hook_references.py`: an `input`
  hook that adds an `@path` reference on print, RPC `prompt` and
  `follow_up` and terminal busy input sends the excerpt; an RPC resend
  runs no hook and reads no file; line mode runs an extension command and
  an `input` hook; overlapping RPC commands run concurrently and every
  message waiting after a command or the `input` hooks is dropped with one
  notice counting what that boundary removed (also messages an `input`
  hook queued), taken without a lock (a finalizer may wait for another
  drop).
- *Review.* Round 1 (`gpt-6.2-sol` high, baseline 7ac09e75, cumulative):
  1 Critical, 2 Warnings. Accepted: overlapping RPC commands (each runs on
  its own thread) counted and cleared the shared outboxes, so one command's
  queued message could stay undelivered without a notice; commands now
  run one at a time (`OrdinaryHooks.run_command` lock), regression test.
  Declined: "a `/name` an `input` hook returns for a typed or busy line is
  not expanded" — the ordinary `dispatch_command` resolves a plain typed
  line's hooks in the accepted turn and dispatches no resource from their
  text, and busy input never expanded a resource (DE44s); "a resource line
  is expanded before its hooks and reused when they leave it unchanged" —
  the ordinary `_dispatch_resource_command` does the same.
  Round 2 (repair delta): 1 Critical, 3 Warnings, all accepted. The
  round-1 lock serialized commands, so a command waiting for another
  could block it (and RPC shutdown); and the outbox snapshot still
  counted messages an overlapping `input` hook queued. Redesigned without
  a handler lock: after every command and after the `input` hooks
  everything waiting in the outboxes is dropped with one notice (a short
  lock covers only counting and removing; nothing else reads the outboxes
  on a durable route, so no message is attributed or left unseen). The
  regression test synchronizes on the handlers explicitly (it fails on
  the lock and on the original snapshot); the order paragraph names the
  RPC `steer`/`follow_up` refusal and the resource-line resolution.
  Round 3 (repair delta): 1 Critical, 2 Warnings, accepted: removing the
  messages under the drop lock released them there, so a finalizer in a
  message's options (extension code) ran while the lock was held; they
  are now released after it (regression test). The tests paragraph and
  the CHANGELOG name the drop notice. Round 4 (first attempt stalled on
  model capacity, retried once): 1 Critical, accepted: a cyclic
  collection during the locked snapshot could still run such a finalizer
  under the lock. Simpler design: no lock at all; each message is taken
  with one atomic `list.pop(0)` and counted by the drop that took it, so
  no drop holds anything another waits for and none is counted twice
  (regression test: a finalizer during a drop waits for another drop;
  fails on the round-3 lock). No further round: the last three rounds
  narrowed to finalizer timing inside the drop notice; the repair carries
  its regression test.

*DE44h blockers after DE44v and DE44w:*

1. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2) without `tool_call`, `tool_result` and `input`
   hooks and extension commands: hooks for every other event (DE44v
   limit 1), providers, renderers and messages, MCP resource tools,
   reaching tools and named deferred tools; a startup `--fork` of a
   branch with system messages whose child binds an agent (DE44q limit
   6); reverse after extension or MCP use only for a branch written
   before system messages (DE44r limit 5).
2. `tool_call`, `tool_result` and `input` hooks and extension commands
   are no longer a blocker (DE44v), nor are `input_runtime` (DE44w),
   file references (DE44t), trust hooks (DE44u), busy input and
   streaming (DE44s), imported system state (DE44r), children, RPC
   `get_tree` and catalog drift (DE44p, DE44q).

**DE44x — the last system-state edges.** Lift DE44q limit 6 and DE44r
limit 5 (the system-state parts of DE44h blocker item 1 after DE44w):
(1) a startup `--fork` of a branch with system messages (a JSONL tree or
a store that copied one) whose child binds an agent (extension or MCP
tools, `tool_search`, `codemode`) refused `not_supported`; (2) reverse of
a migrated session that ran with extension or MCP tools refused when the
imported branch was written before system messages. Compare with the
ordinary loop and Pi durable 1.5.0 (`f9a26365`). Memory, SQLite and
reopened SQLite; SIGKILL during the fork's creation and during reverse
leaves the previous state.

*Status (2026-12-12): DE44x implemented; both limits lifted.*
[Imported system state](../durable-legacy-migration.md#imported-system-state-de44r)
· [Children](../durable-session-selection.md#children-and-picker-edits-de44a2)
Tests: `tests/durable/test_system_state_edges.py` (the ordinary SDK on a
copy of the tree is the oracle: `pipy -p --fork <tree>` under `1` with
the extension and the MCP server sends the ordinary loop's request with
the same configuration and writes no system row, and patches
`project_context` by name after the instructions changed, as the
ordinary loop does; the child is marked `history_agent` and keeps the
adopted state over two reopens; a startup `--fork` of an agent-bound
child of the tree and of the seeded migrated store sends the parent's
request; an imported declaration the child's catalog does not offer,
and an imported removal of a tool it does not offer, refuse
`imported_history` with no child file; a clone and a clone of the clone
of a migrated branch holding a single prompt keep the parent's order and
send its request; SIGKILL before the
child's rename leaves no session, after it a complete child that sends
the ordinary loop's request; on a branch written before system messages
the agent's first row stays after the turn's prompt (position 3 where
the ordinary loop, sent to a provider with mid-conversation system
messages, puts it at 2), the request without mid-conversation system
messages is the ordinary loop's; reverse after a plain answer and after
one extension and one MCP call, then the ordinary loop on the exported
tree sends the store's last request with the same anchors; Memory and
SQLite exports alike; SIGKILL after the export rename or before the
reverse route rename leaves the store selected and a repeated reverse
completes), `test_session_children_history.py` (a startup `--fork` of
the DE41 tree with the built-in tools sends what the store migrated from
it sends; the startup `--fork` with an agent of a tree's sections, from the tree and from a store that
copied it, forks and marks the child; without sections it forks
unmarked) and `test_adoption_rehearsal.py` (the migrated branch, written
before system messages, now reverses with extension and MCP tools and
runs the remaining hand-back steps) and `test_migrated_system_state.py`
(a stage refuses an imported removal of a tool the catalog does not
offer, by name; DE44r's `test_reverse_refuses_a_removal_the_agents_request_hides`,
whose branch staged such a removal and only reverse refused, became
`test_a_removal_the_agents_request_hides_refuses_the_stage`).
Worker decisions (DE44x):

- *Startup `--fork`: adopt, as a seed does.* The refusal guarded against
  an agent replacing the recorded sections; since DE44r the agent's
  sections carry the ordinary names and adopt imported ones, so the
  child's proof takes the same route as a migrated store's seed proof:
  the adopted authority over the copied system messages
  (`legacy_seed.adopted`), compared with the ordinary loop's request on
  the branch (JSONL, `legacy_seed.ordinary_request`) or the parent's
  (store, `read_branch(agent=True)`, with the parent's earlier catalogs as
  historical). As for a stage, the agent removes no imported declaration
  its binding does not authorize, so a JSONL branch declaring one the
  child's catalog does not offer as declared refuses before any store
  exists (`unadoptable_tools`, now over system messages; reported as the
  payload-free `imported_history` reason `IMPORTED_TOOLS`, since a
  product refusal carries no names; the stage keeps naming them). The
  child's header records `history_agent` whenever the copied branch
  carries system messages (also without an agent, as DE44r marks a
  store's child), so a reset in the child keeps the agent. Such a child
  binds an agent either way (without extension or MCP tools the history
  agent at its open, DE44r), so its proof adopts whenever the branch
  carries system messages; before, a startup `--fork` of the DE41 tree
  with the built-in tools (its imported system message declares none)
  refused `not_supported`, while the store migrated from it continues
  (found in self-review, regression test
  `test_a_startup_fork_of_a_tree_proves_with_the_history_agent`). Agent
  preparation on top of the proven context is DE44r's argument (same
  planner, same system state); the tests check the actual first request
  against the ordinary loop.
- *Reverse: no lead ahead of imported history (chosen over re-rooting
  and a model-aware proof).* Pi durable moves its baseline row ahead of
  the conversation (`harness/context.ts` `leadWithSystem`) because it
  writes it after the turn's user message of a history it owns. A
  migrated store's seed is the ordinary loop's history, and the ordinary
  loop on a branch written before system messages inserts its system
  message where the turn starts and keeps it there (a later system
  message; `providers/transcript.py` `resolve_request_transcript`, "as in
  Pi"). So `durable/context.derive_context` moves no system message while
  a seed entry is active: the agent's first row stays where its entry
  stands, a native record can hold it there, and DE41's export proof
  (unchanged: ordinary request on the exported tree equals durable
  preparation, anchors included) passes for every model. The first
  request is closer to the ordinary loop's than before (a provider without
  mid-conversation system messages is sent the same request; one with
  them gets the row after the turn's prompt instead of before it, DE44r
  limit 2, where it got it ahead of the whole history before). Rejected:
  re-rooting the export behind a leading system record, which copies the
  imported entries (compaction, branch summaries, labels and their IDs)
  and leaves a duplicate branch in the native file; and a proof per
  model, since the reverse does not know the next writer's model. A
  store written before DE44x that led its row keeps the led position in
  no entry (positions are derived), so its next request places the row
  in place; the export then proves.
- *Children keep the imported order (review round 1).* A child's rows
  are its parent's derived context in order, but Pi's user-only rule
  would move a system row that follows only prompts again: a clone of a
  migrated branch holding a single prompt refused `not_supported`. A
  child whose source context is imported native history (a native tree,
  or a context with an active seed or such a child row) marks its first
  copied row `data.imported`; `context.imported_order` treats that row
  as the seed, so a child, and its children, keep the order. A durable
  parent without imported history keeps Pi's lead in its children.
- *Unoffered removals (review round 1, Critical).* The agent's request
  hides every name a system message declares or removes that its catalog
  does not offer (`generation_agent.project_history`); the ordinary loop
  keeps an imported removal, and a provider with native tool changes is
  sent it. `legacy_seed.unadoptable_tools` now also names an imported
  removal of a tool the catalog does not offer, so a JSONL startup
  `--fork` refuses it (`imported_history`) and so does a stage
  (`imported_tools`, naming it; before, a removal-only system message
  staged and the store's request dropped the removal). Review round 2
  (Critical): a default stage with the built-in tools alone passed no
  agent and skipped the check, though the reopen binds the history agent
  for a branch with system messages; the stage now checks whenever the
  ordinary reopen binds an agent (`stage_legacy_session(adopt=...)`, from
  the catalog's `history_agent`), `--no-tools` staying the exception
  (regression test `test_a_built_in_stage_refuses_an_unoffered_removal`).
- *Limits (documented, not handled).*
  1. An imported branch with no messages at all, or only prompts before
     the agent's row: no lead (as the ordinary loop), so the row stays
     after the turn's prompt where the ordinary loop puts it before
     (DE44r limit 2). A child of an empty context has no row to mark and
     keeps Pi's lead.
  2. The JSONL fork refusal for an unoffered imported declaration names
     no tool (payload-free product error), where the stage names them.

*Review (Codex `gpt-6.2-sol`, high):* round 1 ISSUES (the unoffered
removal Critical, the children-order and the stale-spec Warnings; all
accepted and fixed with regression tests), round 2 ISSUES (the built-in
stage Critical, fixed with a regression test), round 3 CLEAN.

*DE44h blockers after DE44x:*

1. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2) without `tool_call`, `tool_result` and `input`
   hooks and extension commands: hooks for every other event (DE44v
   limit 1), providers, renderers and messages, MCP resource tools,
   reaching tools and named deferred tools.
2. A startup `--fork` of a branch with system messages whose child binds
   an agent (DE44q limit 6) and reverse after extension or MCP use of a
   branch written before system messages (DE44r limit 5) are no longer
   blockers (DE44x), nor is anything the lists after DE44v and DE44w name in item 2.

**DE44z — the remaining extension parts.** Lift the non-tool parts of the
DE44h blocker "unbound extension parts" (DE44l limit 4, item 1 of the list
after DE44x): (1) hooks for every event other than `tool_call`,
`tool_result` and `input` (DE44v limit 1) with the ordinary meaning on
every ordinary durable route, effects that change what is sent or stored
kept by the intent, receipt or admission so recovery never reruns a
committed effect; (2) extension providers, renderers and messages
(DE36–DE38 parts of limit 4); (3) `/mcp`, still refusing `commands`.
What cannot be proven equal to the ordinary loop refuses by name before
any store write. Memory, SQLite and reopened SQLite; SIGKILL mid-run.

*Status (2026-12-12): DE44z implemented for (1) except
`before_agent_start`, `before_provider_request`, `before_provider_headers`
and `mcp_servers_change`; (2) and (3) stay limits.*
[The other events](../durable-hooks.md#the-other-events-de44z)
Tests: `tests/durable/test_ordinary_extension_events.py` (a global
extension `events` logging each event): print and JSON on SQLite and
Memory run `session_start` (`startup`), `agent_start`, `turn_start` and
`turn_end` per turn, `agent_end`, `agent_settled` and `session_shutdown`
(`quit`) in the ordinary order, without UI; the tools run once; a reopen
fires no observer for restored history; a handled prompt still brackets
the lifetime with `session_start` and `session_shutdown`; the SDK runs
the observers; RPC on SQLite, with tools and under `--no-tools` (the
compaction gate binds an agent), runs the observers per run, refuses a
clone `session_before_fork` refuses (`extension_refusal`, no child),
declines a compaction `session_before_compact` refuses (no summary
request, the ordinary notice, `compact` answers `{}`) and on an allowed
clone runs `session_shutdown` and `session_start` (`fork`) naming the
next and the previous store; the terminal's line mode runs the observers
per run, refuses a clone at the leaf and on `/new` asks
`session_before_switch` (`new`) and runs the `new` transition; the
editor shows the notices a session change's hooks give through the
host's notice line after its redraw, also when a notice races the
redraw; a print writer SIGKILLed inside a run's second provider request
(after the tool's result committed), recovered by JSON in another
process: the tool did not run again, the killed writer ran no
`session_shutdown`, the recovering lifetime completes and settles both
runs (the recovered one and its own), and two independent SDK reopens
run no hook. All twelve fail on the base commit; `test_ordinary_extension_hooks.py`'s refusal test now covers
`before_agent_start`, `before_provider_request`, `before_provider_headers`
and `mcp_servers_change`; `test_ordinary_extension_catalog.py`,
`test_tui_trust.py` and `test_durable_migrate_cli.py` now take their
refusal from a `before_agent_start` hook. Worker decisions (DE44z):

- *Observers on the route's committed projection.* `agent_start`,
  `turn_start`, `turn_end`, `agent_end` and `agent_settled` run on the
  `AgentRunStarted`, `TurnStarted`, `TurnCompleted`, `AgentRunCompleted`
  and `AgentRunSettled` events each route already projects (the
  product facade's observer for print, JSON and the SDK, which now
  projects for the hooks alone in print; RPC's event writer; the
  terminal's transcript feed), after the route wrote the event, as the
  ordinary emitter runs them after its sink. They never see the first
  projection of a lifetime or a transition (restored history, which an
  ordinary reopen does not announce). Observers change nothing sent or
  stored; a projection that refuses a later shape stops them with the
  route's existing notice. Chosen over a live projection in print and
  JSON (a second watch on the facade's loop for a difference in timing
  only, which the JSON route's events already have).
- *Lifetime bounds.* `session_start` (`startup`) runs once per route
  lifetime before its first prompt's command and `input` hooks
  (`OrdinaryCatalog.start`: print and JSON before the store opens,
  where DE44v runs the command and hooks; the SDK after the facade is
  bound; RPC and the terminal after the store opened, before the first
  command or line); `session_shutdown` (`quit`) runs when the catalog
  closes, before the extensions are disposed, only after a start. A
  killed writer runs none.
- *Transitions.* `prepare_transition`, shared by the SDK, RPC and the
  terminal, asks `session_before_switch` (switch: the path; new: `new`)
  or `session_before_fork` (fork: the entry; clone: the leaf) after its
  own refusals and before a child or replacement exists (the ordinary
  coordinator's order); a refusal is `extension_refusal` with the
  ordinary notice and writes nothing. Once the replacement opened it runs
  `session_shutdown` naming the next store and `session_start` naming the
  previous one with the ordinary reasons (`new`, `resume`, `fork`), off
  the product's loop. The editor holds the notices a change gives (the
  replacement's `session_start` hooks run inside it; the host's notice
  line now goes through the editor's `notice`) and shows them after the
  redraw that clears the transcript (review round 2); a notice from
  another thread is held or shown under a lock, so one racing the redraw
  is not lost (review round 3).
- *Compaction gate as `beforeCompact`.* `session_before_compact` runs as
  the `pi.compaction` `beforeCompact` handler: a refusal returns Pi
  durable's `decline`, kept by the compaction task's commit (a crash
  before it asks again). Trigger `manual`, or `auto` for `threshold` and
  `overflow` (the ordinary triggers). With the built-in extension
  installed the hook binds an agent also under `--no-tools` (DE44l: the
  agent's section renders the stored prompt, so the request is the
  same).
- *Nothing to run.* `user_bash` and `session_before_tree` are no longer
  refused: no durable route runs a shell line or navigates the tree (the
  terminal refuses `!` lines and lists `/tree` only), so the ordinary
  loop never asks them where the durable route would not.
- *Provider hooks refused (review rounds 1–2, simpler design).* Round 1
  bound `before_provider_request` and `before_provider_headers` as an
  attempt-only `beforeProviderRequest` handler (Pi durable's rule: never
  stored, rerun on recovery). The reviews showed it is not provably the
  ordinary meaning: a tool the transform withholds must stay
  unauthorized for the answer's calls, but the durable answer's tool
  tasks, the scheduler's admission check and recovery authorize by the
  saved request (an in-memory block lost the narrowing after a crash and
  missed nested codemode calls); a `user_prompt` rewrite has no single
  accepted message once a steer is queued; the ordinary compaction runs
  the header hooks on its summary request, which the durable compaction
  task builds from the provider profile without an extension seam. Both
  events therefore refuse `extension_hooks` by name before any store
  write, as before DE44z, and DE22c's header-callback contract is
  unchanged.
- *Still refused by name.* `before_agent_start` changes the system prompt
  (appended text and prompt sections) of every request of a run; keeping
  it as the admission keeps an input would need a per-run system record
  that generation reads for each request, and `generation.py` is at the
  god-file ceiling: a later slice's design. `mcp_servers_change` means
  the extension connects the MCP servers extensions register itself,
  which the bound catalog cannot take at a run boundary.
- *Limits (documented, not handled).*
  1. `before_agent_start` and `mcp_servers_change` hooks refuse
     `extension_hooks` (above). DE44h blocker; owner: a later DE44 slice
     (a per-run system record with the admission). *Resolved by DE44zc
     (refused by name only beside the built-in MCP).*
  2. `before_provider_request` and `before_provider_headers` hooks refuse
     `extension_hooks` (above). DE44h blocker; owner: a later DE44 slice
     that stores the answer's effective tool authorization with its
     receipt (also for nested calls) and gives the compaction summary a
     header seam.
  3. Extension providers, renderers and messages (DE36–DE38 parts of
     DE44l limit 4) are not bound: a provider an extension registers is
     no catalog model (`provider` refusal), renderers draw nothing on a
     durable route (custom messages never reach a store, tool rows are
     the durable transcript's), messages a hook, command or activation
     queues are dropped (DE44v limit 4). DE44h blocker; owner: DE38
     models and installation with a durable record of custom messages.
  4. `/mcp` still refuses `commands`: the ordinary command reads and
     changes the live MCP manager (connect, disconnect, auth), which the
     bound catalog does not expose; not proven equal. Timing and the
     remaining differences are listed in
     [the other events](../durable-hooks.md#the-other-events-de44z): in
     print, JSON and the SDK the observers run when the run settles;
     `agent_settled` per settled run; a compaction with nothing to
     compact asks no gate, and a declined one answers RPC `compact` with
     `{}`.

*DE44h blockers after DE44z:*

1. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2): `before_agent_start`, `before_provider_request`,
   `before_provider_headers` and `mcp_servers_change` hooks (DE44z limits
   1–2), providers, renderers and messages (DE44z limit 3), `/mcp`
   (DE44z limit 4), MCP resource tools, reaching tools and named deferred
   tools.
2. Hooks of the lifecycle events and the session gates (`session_start`,
   `session_shutdown`, `agent_*`, `turn_*`, `session_before_switch`,
   `session_before_fork`, `session_before_compact`, `user_bash`,
   `session_before_tree`) are no longer a blocker (DE44z), nor is
   anything the list after DE44x names in item 2.

**DE44y — MCP resource tools, reaching tools and named deferred tools on
the ordinary durable routes.** Lift three parts of the DE44h blocker
"unbound extension parts" (DE44l limit 4): MCP resource tools
(`mcp_resources`), extension tools that reach other tools
(`reaching_tools`) and deferred tools a selection names
(`deferred_tools`, e.g. `--tools +tool_search,+lazy`) on print, JSON,
the SDK, RPC, the terminal and line mode, with the ordinary loop's
meaning and as Pi durable 1.5.0 (f9a26365) keeps tool calls. What cannot
be proven equal still refuses by name before any store write. Memory,
SQLite and reopened SQLite; SIGKILL mid-run recovers without a second
side effect.

*Status (2026-12-12): DE44y implemented; `reaching_tools` narrowed to
`prepare_loadout` (limit 5).* [The ordinary tool catalog](../durable-tools.md#the-ordinary-tool-catalog-de44l)
Tests: `tests/durable/test_ordinary_reach.py` (the durable SDK on Memory
declares the three resource tools last, as the ordinary SDK does, with
equal declarations and system prompt, and its `list_mcp_resources` and
`read_mcp_resource` results equal the ordinary ones in text, error flag
and details; print on SQLite and Memory offers them after the server's
tools, reads the resource once, stores `mcp-resources.<tool>` and a
reopen offers the same without reading again; JSON with a deferred
server under `--tools tool_search` offers them to the search, which
loads `read_mcp_resource`; RPC on SQLite and Memory calls both; the
terminal's and line mode's `cli_catalog` binds them in `pipy.mcp`; an
extension `reach` with `reaches_tools` calling `greet` and the code-mode
`mcp__srv__coded` through `ctx.execute_tool` returns the text the
ordinary SDK's returns, `ctx.tools` listing the same names, each reached
tool running once per session; print on SQLite and Memory stores both
reached calls as nested `pi.tool` tasks and a reopen runs nothing; a tool
with `prepare_loadout` refuses `reaching_tools` naming it before any
file; `--tools +tool_search,+lazy` declares `lazy` in the first request
and runs it once, and a reopen without naming it takes the other
selection at the run boundary (`tool_search` only); a SIGKILL after the
resource read's receipt, after a reached call's receipt while its caller
runs, and after the caller's receipt, each recovered by JSON in another
process and reopened twice by independent owners, with the read or the
reached tool's effect counted once). 14 of its 15 tests fail on the base
commit (the `prepare_loadout` refusal held before).
`test_durable_codemode_host.py`: a code-mode server with resources and
`autoEnableCodemode` lets a durable script list and read the resource
(it refused `mcp_resources` before). `test_ordinary_extension_catalog.py`:
the four refusal tests these parts replace are removed; an extension
`codemode` with `reaches_tools` binds with the code-mode tool it may
reach. Worker decisions (DE44y):

- *Resource tools as MCP registry tools.* The manager's resource ports
  carry the MCP exposure they were built with (`mcp_exposure`, the widest
  of the servers with resources, as Pi `syncResourceTools`), and
  `tool_adapters.mcp_resource_tool` maps them as `mcp_tool` maps a
  server's tool (`direct`, `codemode` for scripts, `deferred` for
  `tool_search`, `hidden` none), implementation `mcp-resources.<tool>`
  (apart from every `mcp.<server>.<tool>`), revision the declaration
  digest, replay `unsafe`. On the ordinary routes they join the MCP offer
  in the manager's order (each server's tools, then the resource tools),
  so the ordinary selection decides them as it decides every MCP tool and
  `McpOffer.resource_ports` with its refusals is gone. The explicit hosts
  bind none, so explicit stores keep their catalog.
- *Reaching tools run their calls as keyed nested calls.* An extension
  tool already gets the durable `ToolContext.nested_tools` (DE24b): each
  `ctx.execute_tool` call is a `pi.tool` task admitted under its key in
  the caller's `pi.tool.nested-call` family, with its own intent and
  receipt, as Pi durable's `executeTool`. What kept a tool with
  `reaches_tools` from running was the capture's `supported` rule. In the
  ordinary loop the reach is only the MCP readiness wait (which servers a
  call waits for while they connect) and the discovery's
  `hasReachingTool`; neither applies to a durable registry tool, whose
  host binds the servers that connected at its open. So
  `extension_tool(..., reaching=True)` leaves the reach out of the
  registry declaration on the ordinary routes (the explicit hosts keep
  such a tool bound but unsupported). Pi durable has no `reachesTools`.
  With a bound reaching tool the binding also binds the code-mode and
  deferred tools the filters keep (callable by tools, not offered), as
  with code mode, because the ordinary `ctx.tools` lists every registered
  code-mode or deferred tool; the test compares the lists. An extension
  tool is `unsafe` by default, so a recovered run settles an interrupted
  caller `interrupted` and never reruns it, and so never repeats a reach
  whose receipt committed (Pi: `abandonOnRestart` for the calls of a
  caller that cannot rerun, DE25d).
- *Named deferred tools declared.* The selection returns, by name, the
  tools it offers otherwise than their exposure (`Select`'s fourth value,
  a mapping to `deferred`): a deferred or code-mode tool the ordinary
  selection declares is bound callable by the model from the start, a
  code-mode MCP tool the ordinary `tool_search` can load is bound
  deferred (DE38c1), each with its own registration (`dataclasses.replace`
  of the registry tool; `_deferred` is gone). The ordinary selection does
  not declare a code-mode MCP tool a `+name` modifier names (it stays
  loadable), and neither does the binding. Another selection on a later
  open takes effect at the next run boundary (DE44p); the agent plans the
  transition.
- *A caller's tool owns its name.* A resource tool whose name an SDK
  caller's tool has is not bound, as the ordinary composition leaves it
  out (the selection drops every name a caller's tool owns from what it
  keeps).
- *Limits (documented, not handled).*
  1. A reaching tool's result has no ordinary `nestedCalls` details (the
     native nested-call evidence): the reached calls are stored as their
     own keyed calls (Pi durable's nested-call documents) and shown live
     as nested slots. The model-visible text is equal; JSON and RPC
     clients that read the result's details see none.
  2. No call waits for a server still connecting: the ordinary session
     waits, per call, for the servers a reaching tool's reach names, every
     server for a resource tool (Pi's `tool_call` readiness wait). The
     bound declarations are those of the servers that connected when the
     session was opened (a later server's tools are bound at the next
     open, DE44p); a resource tool call asks the servers with resources
     as they are at the call, so it reaches one that connected later, but
     the resource tools are bound only when a server with resources
     connected at the open.
  3. An extension tool's `ctx.get_all_tools()` is empty and
     `ctx.set_active_tools()` is not available on a durable route (any
     extension tool, since DE24e2c); an extension `tool_search` that
     activates what it found therefore declares nothing.
  4. An extension tool that calls `ctx.execute_tool` without declaring
     `reaches_tools` reaches only the tools the binding binds anyway (the
     declared ones, and the code-mode and deferred tools only beside code
     mode or a reaching tool); in the ordinary session it reaches every
     registered code-mode or deferred tool. Binding them for every
     extension tool would change the catalog of every session with an
     extension tool for a reach it does not declare.
  5. An extension tool with `prepare_loadout` (it changes what the model
     sees while it is declared, Pi `prepareLoadout`) still refuses
     `reaching_tools`, now naming it: the durable agent plans its
     declarations without the loadout. DE44h blocker; owner: a later DE44
     slice. An SDK caller's own tool (`tools=`) that declares
     `reaches_tools` or `prepare_loadout` refuses `reaching_tools` too
     when the selection declares it (review round 2): the durable route
     runs a reach only for extension tools, whose host adapter leaves it
     out of the registry declaration.
     *Narrowed by DE44zb: an extension tool with `prepare_loadout` is
     bound with the ordinary presentation; it still refuses beside
     `tool_search` with tools to load and beside durable code mode, and
     an SDK caller's tool as before (DE44zb limits 1–3).*

- *Review round 1 (`gpt-6.2-sol` high, base 1ebb6eeb): 3 Critical, 1
  Warning, all accepted.* Repairs, each with a test in
  `test_ordinary_reach.py` failing on the round-1 commit: (1) the
  reaching branch bound a code-mode MCP tool whose name a `hidden`
  extension tool owns (the ordinary composition registers the hidden
  one, so the call is refused); the selection now drops every name a
  hidden extension tool owns, as it drops a caller's. (2) The selection's
  discovery left out code-mode exposures, so an extension `codemode` that
  reaches tools and is inactive by default was not activated for a
  code-mode server with `autoEnableCodemode`, as the ordinary discovery
  activates it; it now runs with every exposure over a view that never
  registers the built-in `codemode` (no runtime probe). (3) `ctx.tools`
  listed the pinned model projection (exposure `direct`, no output schema
  or reach); it lists each registry tool's own port declaration
  (`_RegistryPort.source_definition` for the adapted ones), as the
  ordinary `ctx.tools` does, also on the explicit hosts (round 2: the
  declaration captured with the registration that runs). (4) Limit 2
  now says that a resource call asks the servers as they are at the
  call.
- *Review round 2 (`gpt-6.2-sol` high, base: round 1's recorded
  baseline): 3 Critical, 2 Warnings, all accepted.* Repairs, each with a
  test failing on the round-1 repair commit: (1) the discovery also
  activated an SDK caller's own `codemode` that reaches tools, whose
  calls the durable route would block `incompatible`; such a caller tool
  now refuses `reaching_tools` by name before anything is stored (limit
  5; `test_ordinary_reach.py`). (2) `ctx.tools` read `source_definition`
  from any port; only the host adapter's (`_RegistryPort`) counts, so a
  port that keeps another declaration under that attribute is listed
  under its own name. (3) With a product catalog a call runs the
  registration captured at the open, but `ctx.tools` listed the current
  registry tool's metadata (an annotations-only reinstall passes the
  catalog check); the capture now keeps the port's own declaration
  (`_Registration.shown`) and `ctx.tools` lists the registration that
  runs (both `test_tool_adapters.py`). (4) The user-facing limits in
  `docs/durable-tools.md` follow limit 2. (5) The release note says the
  explicit hosts keep their catalog and that their `ctx.tools` metadata
  changes too.
- *Review round 3 (`gpt-6.2-sol` high, base: round 2's recorded
  baseline): 1 Critical, accepted.* The captured declaration kept the
  port's schema mappings, so after an equivalent reinstall a change of
  the retired port's schemas showed in `ctx.tools` while the call still
  ran the captured registration; the capture now snapshots both schemas
  (`test_tool_adapters.py`, failing on the round-2 repair commit). The
  host adapter's port class (`_RegistryPort`) lives in `tool_execution`,
  so the capture recognizes it without importing `tool_adapters` (a
  producer's native module map stays the pure import's,
  `test_tool_comparison.py`, which failed in the final full run).
- *Review round 4 (`gpt-6.2-sol` high, base: round 3's recorded
  baseline): CLEAN.*

*DE44h blockers after DE44y:*

1. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2) without `tool_call`, `tool_result` and `input`
   hooks, extension commands, MCP resource tools, reaching tools and
   named deferred tools: hooks for every other event (DE44v limit 1),
   providers, renderers and messages, tools with `prepare_loadout`
   (DE44y limit 5); a startup `--fork` of a branch with system messages
   whose child binds an agent (DE44q limit 6); reverse after extension or
   MCP use only for a branch written before system messages (DE44r
   limit 5).
2. MCP resource tools, reaching tools and named deferred tools are no
   longer a blocker (DE44y), nor are `tool_call`, `tool_result` and
   `input` hooks and extension commands (DE44v), `input_runtime` (DE44w),
   file references (DE44t), trust hooks (DE44u), busy input and
   streaming (DE44s), imported system state (DE44r), children, RPC
   `get_tree` and catalog drift (DE44p, DE44q).

*DE44h blockers after DE44y and DE44z:*

1. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2): `before_agent_start`, `before_provider_request`,
   `before_provider_headers` and `mcp_servers_change` hooks (DE44z limits
   1–2), providers, renderers and messages (DE44z limit 3), `/mcp`
   (DE44z limit 4) and tools with `prepare_loadout` (DE44y limit 5).
2. MCP resource tools, extension tools with `reaches_tools` and named
   deferred tools are no longer a blocker (DE44y), nor is anything the
   lists after DE44x and DE44z name in item 2.

**DE44za — the last extension parts.** Lift the DE44z limits in order,
each in its own commit: (1) extension providers, renderers and messages
(DE44z limit 3) bound where the ordinary session binds them, a provider's
requests and extension messages kept as durable records with the ordinary
meaning, renderers on the terminal and line mode; (2) `before_agent_start`
and `mcp_servers_change` hooks (DE44z limit 1); (3)
`before_provider_request` and `before_provider_headers` (DE44z limit 2):
record the hook's effective decision so recovery replays it, or keep the
refusal by name with the reason; (4) `/mcp` (DE44z limit 4). What cannot
be proven equal still refuses by name before any store write. Memory,
SQLite and reopened SQLite; SIGKILL mid-run without duplicate effects.

*Status (2026-12-12): (1) implemented for renderers; providers narrowed to
a refusal by name; messages stay a limit. (2) and (3) refusals kept
(below). (4) implemented for the status and the usage in print, JSON and
line mode; the changing forms, the editor, RPC and the SDK keep the
refusal.*
[Extension renderers, providers and messages](../durable-hooks.md#extension-renderers-providers-and-messages-de44za)
Tests: `tests/durable/test_ordinary_extension_parts.py` (a global
extension `paint` with a `register_tool_renderer` resolver for `greet` and
its own tool `brush` with renderers; a global extension `models` that
registers a provider): line mode on SQLite and Memory draws both calls and
results with the extensions' renderers, each tool ran once; the editor's
renderer reopening that SQLite store draws the stored calls with them and
nothing runs again; print and JSON (`openai` and `OpenAI`), line mode, RPC
and the SDK refuse `extension_providers` before any file and before
`session_start` when an extension registers the model's provider; a
provider of another name, or one the extension unregisters again, runs;
RPC `set_model` to another such provider refuses and keeps the model. All
eleven fail on the base commit. Worker decisions (DE44za):

- *Renderers: the ordinary published lookup.* The durable terminal draws
  committed rows only, so it takes the lookup the ordinary session draws
  stored calls with (every extension tool, the resolvers, the MCP titles),
  not the per-turn advertised one; both draw the same rows for a call the
  turn advertised. The lookup is built once per route lifetime from the
  bound catalog (extensions and tools do not change during a durable
  lifetime, DE44p). Renderers store nothing, so there is nothing to keep
  or replay; a SIGKILL changes nothing they draw (the reopen test).
- *Providers refused, narrowly.* A durable generation reconstructs its
  provider from a stored checkpoint of a built-in wire family
  (`provider_checkpoint.reconstruct_provider`: settings, request material,
  credentials). An extension's provider is a live factory with no such
  material: binding it would mean a new checkpoint family whose recovery
  re-activates the extension and trusts its factory to build the same
  port, plus the `extension-provider` rows' placeholder limits in the
  request; not provable here. Before DE44za a model of a provider an
  extension registers was silently sent to the built-in wire (the durable
  route's catalog has no extension rows, the ordinary one hides the
  built-in ones): that now refuses `extension_providers` in
  `ordinary_start` (every route, before any store write; print and JSON
  compose the start before `session_start` now). Extension providers of
  other names stay unlisted, as before.
- *Messages stay unbound.* The ordinary delivery of `send_message`
  appends a custom message entry to the session tree that later requests
  carry, routed by `deliverAs`/`triggerTurn` (next-turn context, steer,
  follow-up or a prompt), and `send_user_message` queues an extension
  prompt in the ordinary input queue. A durable store has no record kind
  for a custom message and the generation no conversion of one
  (`generation.py` is at the god-file ceiling); delivering only the user
  messages would change the order against the custom ones the same
  extension queues. They are still dropped with one notice (DE44v).
- *Limits (documented, not handled).*
  1. Extension providers are not bound; a model of one refuses
     `extension_providers` (above). DE44h blocker; owner: DE38 models and
     installation (a durable checkpoint family for extension providers).
     *Resolved by DE44zd (the `extension-provider` checkpoint family).*
  2. Messages an extension queues are dropped with a notice; message and
     entry renderers have nothing to draw. DE44h blocker; owner: a durable
     record of custom messages with its request conversion (DE37/DE38).
     *Not lifted by DE44zc (reason there). Narrowed by DE44zf: a custom
     message with `deliverAs: "nextTurn"` is a durable record placed with
     the next run and drawn by its message renderer; the other routings,
     `send_user_message` and the entry renderers stay (DE44zf limits).*
  3. RPC `get_available_models` is still unsupported, so extension models
     are not listed there either. *Resolved by DE44zh (`get_available_models`
     on the ordinary route lists them as the ordinary RPC does).*
  4. A model only an extension provider has (no built-in row of the
     name) refuses `provider`, not `extension_providers`: the profile is
     resolved before the catalog binds. It still refuses by name before
     any store write, as before DE44za (review round 1, decided).
     *Resolved by DE44zd: the routes resolve the profile after the
     catalog binds, so the model runs on the extension's provider.*

*(2) `before_agent_start` and `mcp_servers_change`: refusal kept
(decision, 2026-12-12).* Both still refuse `extension_hooks` by name
before any store write (the DE44z test covers both events on print and
JSON). Reasons, against the ordinary loop and Pi durable 1.5.0:

- `before_agent_start` runs once per user prompt, before the agent run;
  the text it appends and the prompt sections it changes are the system
  prompt of every request of that run, also of the requests after a steer
  or follow-up the run takes in. A durable run's system prompt is its
  seed's template: `product_binding.bound_seed` rebuilds the seed from the
  binding's template and the admitted message and compares it with the
  generation's stored input, and a run a queued input starts at a boundary
  is seeded in the generation's commit (`generation.py`). Keeping the
  hook's result (never rerunning it after the admission) needs a
  per-admission system record that `bound_seed` applies, that the
  boundary runs of the same prompt inherit, and that a reverse export and
  a fork carry: a change to the seed validation and to the generation
  commit, and `generation.py` is at the god-file ceiling (2451 lines).
  Rerunning the hook on recovery instead is not the ordinary meaning (a
  recovered request could carry another prompt than the committed answer
  was made for).
- `mcp_servers_change` is fired by the ordinary session for every change
  of the extension-registered MCP servers, at its next turn start, and an
  extension that handles it connects those servers itself (the built-in
  MCP then reports none unhandled), typically registering their tools
  while the session runs. The durable host starts the registered servers
  once at the open and binds tools only at the open (a changed set is
  taken at the next open, DE44p); a bound handler would be told of servers
  whose tools the durable catalog does not offer when the ordinary session
  does.
- *Limit (documented, not handled):* DE44z limit 1 stays. DE44h blocker;
  owner: a later DE44 slice (a per-admission system record with the seed,
  after `generation.py` is split; live catalog changes for
  `mcp_servers_change`). *Resolved by DE44zc: the record is the run
  document's `system`, which `bound_seed` applies, so neither
  `generation.py` nor the generation commit changes; `mcp_servers_change`
  binds beside no built-in MCP, where only the handler connects.*

*(3) `before_provider_request` and `before_provider_headers`: refusal
kept (decision, 2026-12-12).* The seam the brief proposes was designed
and rejected: run the hooks once per new attempt and store their
effective request (and the header decision) with the attempt, so a
committed attempt replays it and recovery never reruns it, and let the
answer's tool tasks authorize by that stored request. Why it is not
provable in this slice:

- Pi durable 1.5.0 itself does not keep the decision: its
  `beforeProviderRequest` runs per attempt and the saved snapshot stays
  the authority (DE22c, `generation_hooks.py`: a tool the hook adds still
  settles `tool_unavailable`, one it withholds stays callable). The
  ordinary loop's meaning (a withheld tool refused for the answer's calls,
  nested codemode calls included) therefore differs from both Pi durable
  and pipy's current durable contract.
- Storing the effective request moves the tool authority from the saved
  snapshot to a per-attempt record that the generation's request phase
  writes, the answer's tool tasks read, the scheduler's admission check
  reads and recovery replays (and code mode's nested calls): changes in
  `generation.py`, `scheduler.py`, `tx.py`, `session_core.py`, all at or
  within 25 lines of the god-file ceiling, plus a codec migration of the
  attempt record.
- `before_provider_headers` also runs on the ordinary compaction's summary
  request; the durable compaction task builds that request from the
  provider profile with no extension seam and stores no attempt for it.
- *Limit (documented, not handled):* DE44z limit 2 stays: both events
  refuse `extension_hooks` before any store write. DE44h blocker; owner: a
  later DE44 slice after the generation, scheduler and transaction modules
  are split (the stored attempt authority and a compaction header seam).

*(4) `/mcp` (2026-12-12).* The ordinary `/mcp` is `McpCommand` over the
session's MCP manager; without a UI it shows the status (`format_status`)
or the usage as notices, and `login`, `logout` and `reconnect` change a
server. The durable host keeps that manager, so the route runs the same
`McpCommand` (no manager view, no browser, nothing to choose from;
`OrdinaryCatalog.run_mcp`) where the outcome is provably the ordinary one:
[`/mcp`](../durable-hooks.md#mcp-de44za). Tests (in
`test_ordinary_extension_parts.py`): print and JSON run `/mcp` and a
malformed `/mcp` with no run, no input and nothing on stdout but JSON's
session line, and refuse `/mcp reconnect srv`, `/mcp logout` and `/mcp
login x` before any file (the server started once); line mode shows the
status line the ordinary line mode shows for the same server (also for an
initial positional `/mcp`), runs a prompt template named `mcp` first and
refuses `/mcp reconnect srv` with the terminal's notice; RPC still
answers `commands`; the terminal's lookup keeps the title of an excluded
MCP tool. They fail on the
previous commit; `test_ordinary_extension_hooks.py`'s `/mcp` refusal now
covers the editor's initial `/mcp`. Worker decisions:

- *Print and JSON run the status and the usage only.* The ordinary prompt
  mode drops extension notices (`ExtensionReports`, no UI); the status
  and the usage change nothing. The prompt is expanded before the store
  opens and validates (a stale or foreign session refuses after it), so a
  `login`, `logout` or `reconnect` there would change a server or the
  credential store for a command the ordinary session would not have run:
  they refuse `commands` before any store write (review round 1,
  Critical). `ensure_discovery` is a no-op (nothing follows the command).
- *Line mode runs the status and the usage only.* A changing form would
  change the running lifetime's tools, which the bound catalog takes only
  at the next open (DE44p); it refuses with the terminal's notice before
  anything runs.
- *Editor, RPC, SDK refuse.* The ordinary editor opens the manager view
  (its actions change servers); the ordinary RPC sends the notices as
  `extension_ui_request` records, which the durable RPC does not write
  (DE44v: extension notices on stderr); the product session has no notice
  sink.
- *Limits (documented, not handled).*
  5. The editor's, RPC's and the SDK's `/mcp`, and `login`, `logout` and
     `reconnect` on every route, still refuse. DE44h blocker;
     owner: a later DE44 slice (live catalog changes and the RPC UI
     channel). *Resolved by DE44zh, narrowed: print and JSON keep refusing
     the changing forms (no run boundary follows them in the lifetime).*
  6. The line mode does not echo a typed command line on a non-terminal
     stdin, so the status starts on the input prompt's line (DE44w).

*Review (DE44za).* Round 1 (cumulative from the slice's base): one
Critical and three Warnings. Accepted: print and JSON ran `/mcp logout`
or `reconnect` before the store opened and validated (now refused, see
item 4); line mode ran `/mcp` before a prompt template or command of the
name (now after the resources, as the ordinary dispatch); the renderer
lookup took MCP titles from the filtered registry, so a stored call to an
excluded MCP tool lost its title (now from every published tool). Decided
against as a behaviour change: an extension-only model refuses `provider`
rather than `extension_providers` (limit 4: still by name, before any
write). Each repair has a test that fails without it. Round 2 (the
repair's delta): two Warnings, both accepted: the changing-form test now
covers print and JSON and asserts the MCP command never runs for them
(it fails on the round-1 base), and the changelog and
[Providers](../durable-hooks.md#extension-renderers-providers-and-messages-de44za)
name limit 4.

*DE44h blockers after DE44za:*

1. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2): `before_agent_start` and `mcp_servers_change`
   hooks (DE44za item 2), `before_provider_request` and
   `before_provider_headers` hooks (item 3), extension providers (a model
   of one refuses `extension_providers`, DE44za limit 1) and messages
   (DE44za limit 2), `/mcp` in the editor, RPC and the SDK and its
   changing forms (DE44za limit 5), MCP resource tools,
   reaching tools and named deferred tools.
2. Renderers (DE44z limit 3, renderer part), `/mcp`'s status and usage
   in print, JSON and line mode (DE44z limit 4, narrowed) and a model of an extension
   provider silently sent to the built-in wire are no longer blockers
   (DE44za), nor is anything the list after DE44z names in item 2.

*DE44h blockers after DE44y, DE44z and DE44za:*

1. The unbound extension parts (DE44l limit 4, codemode only under
   DE38c1 limits 1–2): `before_agent_start` and `mcp_servers_change`
   hooks (DE44za item 2), `before_provider_request` and
   `before_provider_headers` hooks (DE44za item 3), extension providers
   (a model of one refuses `extension_providers`, DE44za limit 1) and
   messages (DE44za limit 2), `/mcp` in the editor, RPC and the SDK and
   its changing forms (DE44za limit 5) and tools with `prepare_loadout`
   (DE44y limit 5).
2. MCP resource tools, extension tools with `reaches_tools` and named
   deferred tools (DE44y), renderers and `/mcp`'s status and usage in
   print, JSON and line mode (DE44za) are no longer blockers, nor is
   anything the lists after DE44x and DE44z name in item 2.

**DE44zb — tools that present the loadout and code mode `only` on the
ordinary durable routes.** Lift the tool-side remainder of the DE44h
blocker "unbound extension parts": extension tools with `prepare_loadout`
(DE44y limit 5) and code mode under DE38c1 limits 1–2 (`codemode.mode:
"only"`, a `--tools` pattern that keeps `codemode` without naming it, an
extension's code-mode tool the built-in `tool_search` could load) on
print, JSON, the SDK, RPC, the terminal and line mode, with the ordinary
loop's meaning and as Pi durable 1.5.0 (f9a26365) narrows what the model
is offered (`modelTools`). What cannot be proven equal still refuses by
name before any store write. Memory, SQLite and reopened SQLite; SIGKILL
mid-run recovers without a second side effect.

*Status (2026-12-12): DE44zb implemented; DE44y limit 5 narrowed (limits
1–3), DE38c1 limits 1–2 resolved.* [The ordinary tool catalog](../durable-tools.md#the-ordinary-tool-catalog-de44l)
Tests: `tests/durable/test_ordinary_loadout.py` (an extension `present`
whose `prepare_loadout` redescribes `read` and itself and hides `greet`
and `bash`: the durable SDK on Memory declares what the ordinary SDK
declares, names, descriptions and schemas, with the same system prompt
(the hidden tools out of the tool list and rules), and `present`'s call
of the hidden `greet` returns the ordinary text, `greet` running once
per session; print on SQLite and Memory offers the presented
declarations, stores the hidden tools in the catalog, a reopen sends the
same declarations and runs nothing again, and a changed presentation is
taken at the next run boundary (DE44p) in the same store; a failing
`prepare_loadout` changes nothing and shows the ordinary warning once; a
presenter beside `tool_search` with tools to load and beside durable
code mode refuses `reaching_tools` naming it before any file; a SIGKILL
after the hidden `greet`'s receipt while `present` runs, recovered by
JSON in another process and reopened twice by independent owners, with
`greet` counted once and every request of the recovered store declaring
the presented catalog; `codemode.mode: "only"` on print (SQLite and
Memory, the real guest) offers only `codemode`, a script calls the
hidden `greet` once, the store binds `read` and `greet` and a reopen
offers the same; the durable SDK under `CodemodeOptions(mode="only")`
declares what the ordinary SDK declares (`codemode` alone) with the same
`<tools>` and `<rules>` blocks; `--tools '*'` installs durable code mode
after the host's probe; an extension's code-mode tool `hid` under
`--tools +tool_search` is loaded by the durable `tool_search` and runs
once, on SQLite and Memory; review round 1 added six, round 2 four, round 3 two). All 13 tests of
the first commit fail on the base commit (the two code-mode refusal tests of `test_durable_codemode_host.py`
and DE44y's `test_a_presenting_tool_still_refuses_by_name` are removed;
`test_ordinary_extension_catalog.py`'s
`test_the_selection_never_probes_code_mode` now expects the host's one
probe for `*`). Worker decisions (DE44zb):

- *The loadout is presented at the binding.* The ordinary selection
  (`ordinary_catalog._ordinary_selection`) already builds the ordinary
  capability composition over the same ports; it now also reads the
  ordinary presentation from it (`NativeToolCapabilitySnapshot.definitions()`
  and `hidden_declarations()`: every declared extension tool's
  `prepare_loadout` with the ordinary `ToolLoadout`, merged in declaration
  order, a failure reported once with the ordinary warning and changing
  nothing). A declared tool whose presented description differs is bound
  with that description (`tool_adapters.presented_registration`: the same
  port, implementation and revision, the port's own declaration still
  what `ctx.tools` lists, as in the ordinary `ctx.tools`); the selected
  built-in registrations get the same, so the product catalog and the
  registry agree. The presented declarations are the store's catalog
  (the header's `advertised` declarations), so a recovered run keeps the
  catalog it was bound with and a presentation that changes between
  opens is a changed declaration taken at the next run boundary (DE44p).
  The ordinary loop presents once per capability value; the binding
  presents once per open, which is the same while the declared tools
  cannot change within the open (limits 1, 4). Pi durable has no
  `prepareLoadout`; what it changes maps onto a registry tool's
  declaration and Pi durable's `modelTools`.
- *A hidden declaration is a tool only tools call.* The ordinary request
  leaves a hidden declaration out while the tool stays active and
  callable from other tools, and a model call of it is answered as an
  unknown tool; the binding gives it `callers=("tools",)` (Pi durable's
  `modelTools` narrowing), so the model is not offered it and a tool's
  `ctx.execute_tool` (or a script) still calls it as a keyed nested call.
  A hidden tool only the model may call is unreachable in both and not
  bound. The ordinary system prompt lists the tools requests declare, so
  the catalog's prompt ports (`OrdinaryCatalog.declared`) leave the hidden
  ones out (`HostAgent.hidden`). The registry declaration of a presenting
  extension tool leaves `prepare_loadout` out, as it leaves the reach out
  (DE44y), so the tool runs; the explicit hosts keep such a tool bound
  but unsupported.
- *Code mode `only` is Pi durable's `modelTools: [codemode]`.* Pi durable
  has no mode; its README offers the model only `codemode` by narrowing
  `modelTools`, the other tools staying callable by scripts. The
  selection computes the ordinary `only` loadout's hidden declarations
  (`CodemodeLoadout(mode="only")` over the ordinary `ToolLoadout`: the
  declared `direct` tools scripts can call) and the host hides them once
  the `codemode` unit is installed (after the runtime probe; without it
  the ordinary session registers no code mode and hides nothing). The
  durable `codemode` tool keeps Pi durable's description and section,
  which lists every tool scripts can call in either mode (DE38c1).
- *Patterns.* A `--tools` allowlist keeps `codemode` when it matches it
  (`options.allows`), as the ordinary refresh decides; DE44l did not bind
  it because the selection runs no probe, and since DE38c1 the host
  probes before it installs the unit, so `*` installs code mode exactly
  where the ordinary session registers it after its probe.
- *An extension's code-mode tool `tool_search` could load* is bound
  deferred, as DE38c1 binds such an MCP tool (the same registration,
  callable by the model once loaded and by scripts), so the durable
  `tool_search` finds and loads it as the ordinary one does.
- *Limits (documented, not handled).*
  1. A presenter beside `tool_search` with tools to load refuses
     `reaching_tools` naming it: the ordinary loop presents the loadout
     again when a load changes the declared tools within a run, the
     binding presents once per open.
  2. A presenter beside durable code mode refuses `reaching_tools`: the
     ordinary loadout merges the built-in `codemode`'s presentation (in
     mode `on` every scriptable declared tool's description gains its
     `Codemode: ...` line), which durable code mode, Pi durable's, does
     not make.
  3. An SDK caller's own tool with `prepare_loadout` or `reaches_tools`
     still refuses `reaching_tools` when the selection declares it (DE44y
     limit 5): the caller's registration runs unchanged.
     *Limits 1–3 kept by DE44zh (reasons there). Resolved by DE44zj:
     limit 1 (each round presented again); limit 2 narrowed (a presenter
     beside durable code mode and `tool_search` with tools to load
     together, or one that changes `codemode`'s declaration, still
     refuses); limit 3 narrowed (a caller's `reaches_tools` still
     refuses).*
  4. Within one open the presentation does not change: the declared
     tools change only at the next open (no `ctx.set_active_tools()`,
     DE44y limit 3; a server's new tools at the next open, DE44y limit
     2), where the ordinary loop presents again. *Narrowed by DE44zh: a
     `/mcp` form that changes a server binds the catalog again, which
     presents the loadout again at the next run boundary. Narrowed by
     DE44zj: beside `tool_search` with tools to load each round is
     presented again from the tools the run loaded.*
  5. A migrated branch whose transcript declares a tool the presentation
     hides: the ordinary transcript records hidden declarations as
     declared, the binding offers the tool to tools only, so `migrate
     stage` treats that declaration as one the catalog does not offer
     (`imported_tools`, DE44r).
  6. Code mode `only`: the coding agent's `codemode` description lists
     the scriptable tools inline, the durable one in its `codemode`
     section (the DE38c1 description difference, unchanged).
  7. A presentation that changes between a kill and its recovery: the
     recovered run follows DE44p (a tool whose presented declaration
     changed is not offered for the rest of that run; a changed hidden
     set, like an exposure change, applies at once and is not detected);
     the next run takes the new presentation. The presentation is not
     stored apart from the catalog's declarations (review round 1,
     disputed: the same rule as any declaration or exposure change).
  8. A presented description over 4 KiB is declared as the ordinary
     loadout declares it, a foreign schema copy. *Resolved in review
     round 2: arguments are checked in the registered schema mode
     (`_PinnedPort.checked_mode`), as the ordinary loop checks them.*
  9. Under `codemode.mode: "only"` a hidden `direct` tool the installed
     durable script table does not reach refuses `codemode` (review
     round 3: read from the bound registry, as `codemode_journal._declared`
     keeps the first tool of each name and identifier and no internal
     `pi_codemode__` tool): a name with that prefix, and the later of two
     tools sharing a script identifier (`class_` and `class`; the
     ordinary scripts call both).
  10. Two callable tools that share a script identifier where the later
      one is not hidden (a deferred `class` after a direct `class_`): the
      durable script table keeps the first, the ordinary scripts reach
      both by name. That is durable code mode's table in mode `on` too
      (DE38c1, unchanged by this slice), so it is not refused (review
      round 4, disputed).

- *Review round 1 (`gpt-6.2-sol` high, base 12f4a3ed): 6 Critical, 2
  Warnings; 7 accepted, 1 disputed.* Repairs, each with a test in
  `test_ordinary_loadout.py` failing on the round-1 commit: (1) a
  presented description over 4 KiB exited with status 2; it is declared
  as the ordinary foreign copy (limit 8). (2) A deferred presenter
  `tool_search` could load bypassed the refusal; presenters among the
  loadable tools refuse too. (3) The built-in `tool_search` was installed
  without the presentation; it is presented (and, hidden, not bound).
  (4) A model-only presenter hiding itself and a built-in left no agent,
  so the hidden built-in was offered; a hidden tool binds the agent.
  (5) Under `only` a direct tool with the internal prefix became
  unreachable; it refuses `codemode` (limit 9). (6) An SDK caller's
  presenter ran inside the selection before its refusal; the selection
  sees caller ports without `prepare_loadout`. (7) The DE38c1 row of
  `durable-plan.md` said `only` refuses. Disputed: a presentation that
  changes between a kill and its recovery (limit 7).
- *Review round 2 (`gpt-6.2-sol` high, base: round 1's recorded
  baseline): 4 Critical, 2 Warnings, all accepted.* Repairs, each with a
  test in `test_ordinary_loadout.py` failing on the round-1 repair
  commit: (1) the oversized foreign copy also loosened the argument
  check of a strict tool; the pinned port keeps the registered mode for
  the check. (2) A falsy but callable caller `prepare_loadout` slipped
  past the strip; presence is checked with `is not None`. (3) Scripts'
  identifier collisions under `only` refuse `codemode` (limit 9). (4) A
  hidden SDK caller's `model-only` tool became callable by tools; it is
  left unbound, as unreachable as in the ordinary loop. (5, 6) The guide
  and release note describe recovery under a changed presentation and
  the `only` refusal.
- *Review round 3 (`gpt-6.2-sol` high, base: round 2's recorded
  baseline): 1 Critical, 2 Warnings, all accepted; simpler design.* (1)
  An SDK caller's `model-only` tool was bound callable by tools, so under
  `only` it could take a script identifier from the direct tool the
  ordinary scripts reach; the binding gives a `model-only` built-in or
  SDK registration `callers=("model",)`, as the ordinary loop never lets
  tools call it (test failing on the round-2 repair commit). (2) The
  collision check predicted durable reachability from the ordinary
  callable set and counted internal tools; it is replaced by an exact
  check over the bound registry (limit 9; the reviewer's scenario did not
  reproduce, `test_an_internal_tool_does_not_collide_with_a_scripted_one`
  covers it). (3) The guide and release note say a hidden `model-only`
  tool is unreachable.
- *Review round 4 (`gpt-6.2-sol` high, base: round 3's recorded
  baseline): 1 Critical disputed, 1 Warning accepted.* Disputed: a later
  non-hidden tool sharing a script identifier is dropped from the durable
  script table; that is DE38c1's table in either mode, not changed here
  (limit 10), and the finding follows from round 2's repair (the stop
  signal for self-inflicted churn). Accepted: the internal-collision test
  used a name extensions reject, so it registered neither tool; it now
  uses `pi_codemode_écustom` and checks both are bound. No behaviour
  finding remains: the review loop ends here.

*DE44h blockers after DE44zb:*

1. The unbound extension parts (DE44l limit 4): the hook events, providers,
   renderers, messages and `/mcp` the list after DE44y and DE44z names
   (DE44za's), and a tool with `prepare_loadout` beside `tool_search`
   with tools to load or beside durable code mode, or an SDK caller's
   own (DE44zb limits 1–3).
2. Code mode under `codemode.mode: "only"` and a `--tools` pattern that
   keeps `codemode` (DE38c1 limits 1–2), an extension's code-mode tool
   `tool_search` could load and extension tools with `prepare_loadout`
   are no longer a blocker (DE44zb), nor is anything the lists after
   DE44x, DE44y and DE44z name in item 2.

*DE44h blockers after DE44za and DE44zb:*

1. The unbound extension parts (DE44l limit 4): `before_agent_start` and
   `mcp_servers_change` hooks (DE44za item 2), `before_provider_request`
   and `before_provider_headers` hooks (DE44za item 3), extension
   providers (DE44za limit 1) and messages (DE44za limit 2), `/mcp` in
   the editor, RPC and the SDK and its changing forms (DE44za limit 5),
   and a tool with `prepare_loadout` beside `tool_search` with tools to
   load or beside durable code mode, or an SDK caller's own (DE44zb
   limits 1–3).
2. Everything the lists after DE44y, DE44z, DE44za and DE44zb name in
   item 2 is no longer a blocker.

**DE44zc — `before_agent_start`, `mcp_servers_change` and extension
messages on the ordinary durable routes.** Lift the DE44h blockers after
DE44za and DE44zb: (1) `before_agent_start` and `mcp_servers_change`
(DE44za item 2): first move a coherent part of `generation.py` into its
own module (a pure move, its own commit), then add a per-run system
record with the ordinary meaning, kept by the admission so recovery never
reruns a committed hook effect; (2) extension messages (DE44za limit 2)
as durable records with the ordinary meaning. What cannot be proven equal
refuses by name before any store write. Memory, SQLite and reopened
SQLite; SIGKILL mid-run without duplicate effects.

*Status (2026-12-12): (1) implemented; (2) not lifted (limit 1 below).*
[`before_agent_start` and `mcp_servers_change`](../durable-hooks.md#before_agent_start-and-mcp_servers_change-de44zc)
The move: `native/durable/generation_context.py` holds the request
context derivation (`GenerationError`, the seed decoding, `_history`, the
retry run cut, the anchor and tool authorization checks, `_with_system`,
`context_request`, `check_seed_anchors`, `_answerable`, the prepare's
context rows); `generation.py` re-exports every name and drops from 2451
to 2166 lines; the hash-pinned manifests list the new module. Tests:
`tests/durable/test_ordinary_agent_start.py` (a global extension `start`
whose hook replaces `rules`, sets an invalid section and appends a run
counter): print on SQLite and Memory sends the ordinary composition
(`rules` replaced where it stands, the text on a line of its own) and
reports the invalid section; a JSON reopen's prompt runs the hooks once
more over the same template; a prompt the `input` hooks handle runs none;
a SIGKILL after the admission committed (no request yet), recovered by
JSON in another process, sends the stored prompt, the prompt that meets
the recovered run is queued and runs no hook, two independent reopens run
nothing, and the next idle prompt runs the hooks again; a product
`follow_up` queued behind the admitted run gets a boundary run with the
same prompt and the store reopens (`bound_seed` validates both runs); the
SDK runs the hooks per prompt; `mcp_servers_change` fires once for the
change `session_start` made (the SDK at its creation, print before its
run) and once for a command's registration before the next run; both
hooks beside the built-in MCP refuse `extension_hooks` naming the event
and `--no-mcp` before any file. All ten fail on the base commit;
`test_ordinary_extension_hooks.py`, `test_ordinary_extension_catalog.py`,
`test_durable_migrate_cli.py` and `test_tui_trust.py` take
`before_provider_request` as their unbound event now. Worker decisions
(DE44zc):

- *The system record is the run's document, not the generation.* A run's
  prompt is its seed's (`product_binding.seed`), which the durable agent's
  sections render (`ordinary_catalog.system_prompt_sections`), so storing
  the run's prompt with the run (`pipy.run` field `system`) and seeding the
  generation with it needs no change of `generation.py` or the generation
  commit: `bound_seed` and a continue's validation read the record, a
  retry's request is the run's seed. A store without the field reads as
  before. The record is the whole prompt the hooks left, not their delta:
  a run keeps the prompt it was admitted with, also across a later model
  or prompt change (the ordinary loop keeps a run's prompt for the input
  it takes in).
- *Where the hooks run.* The ordinary loop runs them once per prompt that
  starts a run, after its `input` hooks and expansion. The ordinary routes
  bind them to the product session (`configure(before_run=...)`, not
  stored, from `OrdinaryStart.options()`); the product admission runs
  them for an idle input outside the commit and passes the result into
  the commit, which stores it with the run it starts (also a run behind
  kept items, `admit_product_queue`). A known request ID, a steer, a
  follow-up, `when_idle="reject"` and an input that meets an active run
  run no hook; if the commit queues the input after all, the result is
  dropped. A run a boundary starts for queued input, a continue and a
  boundary's successor keep the latest run's record (`latest_system`).
- *Sections.* The hooks are shown the template prompt and an empty
  section mapping: the ordinary run's mapping starts with its
  `mcp_servers` list, which the durable agent renders per request after
  the run's prompt; so `before_agent_start` refuses by name while the
  route lists MCP servers (limit 2). The run's prompt is
  `render(with_custom_sections(ordinary_sections(template), valid))` plus
  `"\n" + appended`, the ordinary `_RunSystemPrompt` composition.
- *`mcp_servers_change`.* Fired with the ordinary payload where the
  ordinary session takes registration changes: after `session_start` and
  before each prompt that starts a run (`OrdinaryEvents.servers_changed`).
  Beside the built-in MCP the ordinary manager connects each change as
  well, the durable one only what was registered at the open: refused by
  name there (limit 3).
- *Messages not lifted.* A custom message needs a durable record kind, its
  request conversion (the ordinary `convertToLlm` maps it to user
  context), the `deliverAs` routing (next-turn context, steer, follow-up)
  and `triggerTurn` admissions in the order the extension queued them,
  plus the message and entry renderers that draw it; none of that is
  provable within this slice beside item 1 (the brief's fallback: item 1
  clean, the rest a limit).
- *Limits (documented, not handled).*
  1. Extension messages are still dropped with a notice (DE44za limit 2,
     unchanged). DE44h blocker; owner: a later DE44 slice (a durable
     custom-message record with its request conversion and routing).
     *Narrowed by DE44zf (next-turn custom messages; the rest are DE44zf
     limits 1–3).*
  2. `before_agent_start` while the route lists MCP servers refuses
     `extension_hooks` naming it and `--no-mcp`.
  3. `mcp_servers_change` beside the built-in MCP refuses
     `extension_hooks` naming it and `--no-mcp`.
  4. A hook that adds a section the ordinary prompt does not name, or
     appends text, makes the run's `pi.system` row one `preamble` section
     (the request is the ordinary one): the durable agent's sections are
     the ordinary loop's fixed names; the ordinary transcript records the
     sections without the appended text.
  5. A tool a handler (of any bound hook) registers after the open raises
     `ExtensionCapabilityError` in it: the durable host keeps no live tool
     registry (DE44p binds tools at the open).
  6. `before_agent_start` with a model that takes mid-conversation system
     messages refuses `extension_hooks` (at the start before any store
     write; RPC `set_model`/`cycle_model` to such a model answers it and
     changes nothing; a session that still meets one refuses at the next
     prompt that starts a run, before its admission and before any hook,
     without the name): a hook's forced prompt
     makes the ordinary request send no transcript system message, while
     the durable generation sends the agent's `pi.system` rows (changing
     that is a change of `generation.py`'s request phase).
  7. A registration change a tool makes during a run fires before the
     next prompt that starts a run (the ordinary session: before its next
     provider turn).
  8. Without an `mcp_servers_change` handler a transition keeps the
     outgoing session's MCP registrations (as before DE44zc; the ordinary
     replacement loads the extensions again): beside the built-in MCP the
     registry is the manager's server list, which the durable route does
     not restart on a transition.

- *Review round 1 (`gpt-6.2-sol` high, cumulative from 84b2feb7): 2
  Critical, 4 Warnings, all accepted.* Repairs, each with a test in
  `test_ordinary_agent_start.py` failing on the round-1 commit: (1) a
  migrated store's first prompt showed the hooks the staged template's
  prompt and its result replaced the configured one; the hooks are shown
  the start the seeding admission stores. (2) A hooked run's appended text
  forces the ordinary prompt and drops the transcript's system messages,
  which a model with mid-conversation system messages would receive from
  the durable agent's rows; such a model refuses (limit 6). (3) A server
  `before_agent_start` registered fired only at the next prompt; changes
  fire again after the hooks and after a transition's `session_start`
  (limit 7 for tools during a run). (4) An extension that owns `/mcp`
  (no built-in manager) refused `mcp_servers_change`; the refusal checks
  the bound manager. (5) Messages an `mcp_servers_change` handler queued
  stayed without the drop notice. (6) The headless, RPC, terminal, tools
  and SDK guides still listed both events as refused.
- *Review round 2 (`gpt-6.2-sol` high, from round 1's recorded baseline):
  2 Critical, 2 Warnings, all accepted.* Repairs, the behaviour ones each
  with a test in `test_ordinary_agent_start.py` failing on the round-2
  commit: (1) the start pending for a migrated store's seeding admission
  stayed the template the hooks were shown after the seed, so a prompt
  configured later was ignored; it applies only while the store is
  unseeded. (2) A transition fired the outgoing session's pending
  registration changes with the replacement's; with a handler bound the
  registry goes back to the extensions' load-time registrations between
  `session_shutdown` and `session_start` (the ordinary
  `reset_live_registrations`). (3) After RPC `set_model` to a model with
  mid-conversation system messages the next prompt refused as
  `unavailable`; the model change now answers the named refusal and
  changes nothing (limit 6). (4) The hooks guide states that an
  extension-owned `/mcp` runs `mcp_servers_change` without `--no-mcp`.
- *Review round 3 (`gpt-6.2-sol` high, from round 2's recorded baseline):
  1 Warning (documentation), accepted.* The hooks guide and the changelog
  described the transition's reset of the registrations as unconditional;
  both now name its scope (an `mcp_servers_change` handler bound; limit
  8). No behaviour finding, so no further round.

*DE44h blockers after DE44zc:*

1. The unbound extension parts (DE44l limit 4): `before_provider_request`
   and `before_provider_headers` hooks (DE44za item 3), extension
   providers (DE44za limit 1) and messages (DE44za limit 2, DE44zc limit
   1), `/mcp` in the editor, RPC and the SDK and its changing forms
   (DE44za limit 5), and a tool with `prepare_loadout` beside
   `tool_search` with tools to load or beside durable code mode, or an
   SDK caller's own (DE44zb limits 1–3).
2. `before_agent_start` and `mcp_servers_change` (DE44zc, refused by name
   only beside the built-in MCP) are no longer blockers, nor is anything
   the lists after DE44y, DE44z, DE44za and DE44zb name in item 2.

**DE44zd — extension providers, the provider request and header hooks
and the remaining `/mcp` forms on the ordinary durable routes.** Lift
the DE44h blockers after DE44za and DE44zb in order: (1) extension
providers (DE44za limit 1): run the extension's provider as the ordinary
session does, its requests and answers kept by the intent and the
receipt, so recovery never resends a committed request; (2)
`before_provider_request` and `before_provider_headers` (DE44za item 3):
record the hook's effective request and header decision (and the
answer's tool authorization) with the intent and the receipt, add the
compaction summary's header seam, or keep the refusal by name with the
reason; (3) `/mcp` in the editor, RPC and the SDK and its changing forms
(DE44za limit 5), a changing form taking effect at the next run boundary
(DE44p), or `commands` by name. What cannot be proven equal still
refuses by name before any store write. Memory, SQLite and reopened
SQLite; SIGKILL mid-run without duplicate effects.

*Status (2026-12-12): (1) implemented; DE44za limits 1 and 4 resolved.
(2) and (3) refusals kept (decisions below).*
[Extension providers](../durable-hooks.md#extension-providers-de44zd)
Tests: `tests/durable/test_ordinary_extension_providers.py` (a global
extension `models` registering the provider `ext`, models `m` and `n`,
whose port logs each request it answers and calls the workspace's
`greet` once for a prompt naming it): print and JSON on SQLite and
Memory answer through the extension's port, `greet` runs once, and on
SQLite a continued session sends only the next run's request; an
extension's `openai` with model `m` replaces the built-in rows and runs;
a model only the hidden built-in rows have (`openai`/`gpt-4o`) still
refuses `extension_providers` before any file; line mode on SQLite and
Memory runs it; RPC started on `ext`/`m` answers through the port
(`set_model` to an extension model refuses since review round 4); the SDK
with a profile of the `extension-provider` row runs it on Memory and on a
SQLite store print created, reopened; an SDK profile of a provider no
activated extension registers refuses `extension_providers` before any
file, and the explicit durable SDK refuses such a profile `incompatible`
before any write; a print writer SIGKILLed inside the second request (after
`greet`'s result committed), recovered by JSON in another process: the
first request was not sent again, the second was (it was not committed),
`greet` ran once, and two independent SDK reopens request nothing. Twelve of
the thirteen fail on the base commit (print, JSON, line mode and RPC
refused `provider`, the SDK profile refused `incompatible` when it was
built); the unlisted-model refusal guards DE44za's behaviour.
`test_ordinary_extension_parts.py`'s refusals hold unchanged (a model the
extension does not list, RPC `set_model` to a hidden built-in row).
Worker decisions (DE44zd):

- *A checkpoint family for extension providers.* The prepared request's
  settings (`provider_checkpoint`) gain the family `extension-provider`:
  the provider, the model, the thinking level, the construction
  options, the pricing and the frozen stream options, no credential
  material and no construction semantics (the
  factory reads its own environment, as in the ordinary session, which
  gives it neither the auth store nor `--api-key`). Every attempt builds
  the port again (`extension_provider.reconstruct`) from the factory of
  the provider the route's catalog bound, with the ordinary
  `ProviderContext`; a failing factory gives the ordinary failing port
  (the attempt fails with its diagnostic). The generation's intent,
  attempts, receipt and retries are the built-in families' unchanged, so
  a committed answer is never requested again and an uncommitted one is
  sent again after a crash, as for a built-in provider (the SIGKILL
  test). `generation.py` changes only its answer check (review round 1,
  net zero lines): the dispatch is in `provider_checkpoint`, which the request phase and the compaction task
  already call, so a compaction summarizes with the extension's provider
  as the ordinary compaction does.
- *Bound for the route's lifetime.* A spec carries no live object (its
  `compat` is owned JSON), so the catalog binds the provider
  (`OrdinaryCatalog.extension_model`): the ordinary catalog's
  placeholder row (`ProviderCatalogState._rows_with_extension_providers`:
  128 000-token window, 16 384 output tokens, text input, no reasoning)
  with a binding token in `compat`, registered with the
  `RegisteredProvider` until the catalog closes. Recovery in another
  process takes the provider of that name its own catalog binds (review
  round 1: an owner check faulted a pending request when another
  extension registered the provider after a crash, where Pi durable and
  the ordinary session take the provider registered now); a model the
  provider no longer lists, or a spec no catalog binds, refuses. Chosen over re-activating the extension
  inside the generation (a second activation the ordinary session never
  makes) and over storing the factory (not storable).
- *Resolved as the ordinary catalog resolves the selection.* The routes
  build their profile after the catalog binds (`route_profile`: print,
  JSON, the terminal and its line mode, RPC startup)
  with the ordinary startup's resolver itself (`resolve_cli_selection`
  over a `ProviderCatalogState` carrying the runtime's extension
  providers, review round 2): a selection it resolves to an activated
  extension's row is that extension's provider (also when the
  extension's provider replaces a built-in of the same name, as the
  ordinary catalog's overlay); the custom model id it accepts for such a
  provider (a model the extension does not list) refuses
  `extension_providers`; every other selection is the built-in profile
  as before. The SDK caller names the row
  (`DurableProviderProfile(NativeModelSpec(provider, model, model,
  "extension-provider"), ...)`) and the SDK binds it to its catalog
  (`OrdinaryCatalog.provider_profile`, the row's exact id, else
  `extension_providers`); an unbound profile refuses
  `incompatible` on the explicit durable entry points before any write.
  This resolves DE44za limit 4 (an extension-only model refused
  `provider`): the profile is now resolved after the extensions bind.
- *Pi durable 1.5.0.* Pi durable resolves its model from the host's
  registry on every request (`runtime.models.getModel`), extension
  providers included, and stores only the reference; pipy durable stores
  the reference and rebuilds the port per attempt the same way.
- *RPC `set_model` to an extension model refuses.* The ordinary session
  switches only to a selectable row (`_rpc_available_models`: listed, of
  an available provider, its factory building a tool-capable port, the
  row `resolve_spec` finds); the durable route proves none of these
  before the switch, so `set_model` to a model of a provider an activated
  extension registers answers `unknown provider/model` and keeps the
  model, as before DE44zd (review round 4); the startup selection goes
  through the ordinary startup resolver.
- *Limits (documented, not handled).*
  1. RPC `cycle_model` and `get_available_models` do not list extension
     models (DE44za limit 3, unchanged), and `set_model` to one answers
     `unknown provider/model` (review round 4): the ordinary selectability
     checks (availability, a tool-capable port, a factory that builds)
     have no durable equivalent before the switch. *Resolved by DE44zh
     (the ordinary construction checks before the switch).*
  2. The explicit `pipy durable` commands (`run`, `rpc`, `tui`, `migrate
     stage`) bind no extensions and keep refusing an extension provider's
     model (`incompatible`).
  3. Extension OAuth (`ExtensionProvider.oauth`) is not used by the
     ordinary session's port construction either; nothing differs.
  4. A model of an extension provider the extension does not list: the
     ordinary `resolveCliModel` falls back to a custom model id of that
     provider with a warning (`_build_cli_custom_fallback`) and calls the
     factory with it; the durable route refuses `extension_providers`
     before any write (kept from DE44za: by name, nothing sent).

*Review (DE44zd).* Round 1 (`gpt-6.2-sol` high, cumulative from the
slice's base): 2 Critical, 3 Warnings, all accepted, one with a simpler
remedy than proposed. (1) An answer naming the adapter the port delegates
to (`api: "openai-completions"`) faulted after the provider answered
(`generation._outcome_api` compared it with the family); the
`extension-provider` family accepts the answer's own `api`, as the
ordinary result validation does (`generation.py`, net zero lines). (2)
The extension-owner check faulted a pending request when another
extension registered the provider after a crash; the reviewer proposed
carrying the owner across the run, which is stricter than both
references, so the owner is no longer stored: recovery takes the provider
of that name the catalog binds, as Pi durable (`getModel` per request) and
the ordinary session do. (3) `provider/model` without a provider, a
provider without a model and a model in another case refused; they
resolve as the ordinary `resolveCliModel` and `extension_default_model`.
(4) The SDK binding dropped the caller's `deferred` provider; it is kept,
and a key, a client or `models.json` auth on an extension profile now
refuses at construction (the factory takes none). (5) The RPC, headless,
terminal, SDK and tools guides described the DE44za refusal. Each
behaviour repair has a test in `test_ordinary_extension_providers.py`
failing on the round-1 commit (seven).
Round 2 (cumulative from round 1's recorded baseline): 2 Critical, 3
Warnings. The selection findings (ids differing only in case, the
declared default replaced by another spelling, a provider-only selection
of an extension named as a built-in picking the extension's default where
the ordinary startup picks the built-in default id, `--native-provider
ext --native-model ext/m` and a bare unique `m` refused) are accepted
with a simpler remedy: the hand-written matching is gone and the route
asks the ordinary startup's `resolve_cli_selection` over the ordinary
rows, so every form picks the ordinary model. Disputed in part: the
reviewer asked for exact ids first; the ordinary session does not prefer
the exact spelling (its resolver treats ids differing only in case as an
ambiguous exact match, Pi `tryMatchModel`), and equality with the
ordinary session decides (round 3 completes it). An empty key
or a falsy client on an extension profile was accepted (truthiness
check); each is now checked against `None`. The changelog still named
the owning extension as stored; fixed. Six new tests fail on the
round-1 repair commit (five cases of
`test_the_selection_resolves_as_the_ordinary_startup`, the key/client
refusal); `default-upper` guards a case the old code got right.
Round 3 (cumulative from round 2's recorded baseline): 2 Critical, both
accepted. (1) The route bound the resolver's id; the ordinary session
builds the port from the row `resolve_spec` finds for it
(`ProviderCatalogState.find`, case-insensitive, the default first), so
with `MODEL` and `model` listed the two factories received different
ids; the route now binds that row's id. (2) RPC `set_model` went through
the startup resolver (prefix stripping, fuzzy matching), so `ext/new`
picked `newer` and a partial id switched the model; the ordinary session
switches only to a listed row (`_rpc_available_models`), so `set_model`
binds the extension row of exactly that provider and id
(`OrdinaryCatalog.listed_model`) and answers `unknown provider/model`
otherwise. Three new tests fail on the round-2 repair commit.
Round 4 (cumulative from round 3's recorded baseline): 3 Critical, 1
Warning, all on `set_model`: the exact spelling bound where the ordinary
factory gets the row `find` returns (a reopen by the startup spelling
then faulted the header check), the startup defaults filled an empty
`provider` or `modelId` before the exact check, and the ordinary
selectability checks (availability, a tool-capable port, a factory that
builds) were missing, so a failing factory could replace a working
model; the docs still listed `set_model` with the startup resolver.
Accepted with the simpler design the fourth round asks for: `set_model`
to a model of an extension's provider refuses (limit 1), checked after
the defaults so an empty field naming the extension's provider refuses
too; `listed_model` is gone. The rewritten RPC test fails on the round-3
repair commit.
Round 5 (cumulative from round 4's recorded baseline): 2 Warnings, no
behaviour finding, so no further round: the RPC command reference did
not state the `set_model` exception, and the RPC test did not cover an
empty `provider` or `modelId` the settings' defaults fill with a listed
extension model; both added.

*(2) `before_provider_request` and `before_provider_headers`: refusal
kept (decision, 2026-12-12).* Both still refuse `extension_hooks` by name
before any store write (`test_ordinary_extension_hooks.py`). The seam the
brief asks for was designed against the ordinary loop and Pi durable
1.5.0 (f9a26365), and what was checked narrows the open proof to four
named obligations:

- *What would hold.* Running the ordinary dispatch
  (`agent_request.prepare_provider_request`: the hooks in order, the
  monotonic tool ceiling) in the generation's `prepare`, on the request
  `_with_system` builds, and saving its result as the request snapshot
  keeps the decision with the intent: the answer's tool tasks, the
  scheduler's admission and recovery already authorize by the saved
  request (`generation_agent._offered` reads its `hidden_tool_names`),
  and a pipy durable retry returns to the `request` phase with the same
  snapshot, so the hooks would run once per provider request, as the
  ordinary loop runs them once per provider turn. Pi durable keeps no
  decision at all: its `beforeRequest` (messages) and
  `beforeProviderRequest` (the body) both run per request in the
  `request` phase and are never stored; storing is the ordinary meaning,
  not Pi durable's.
- *Open obligation 1, the seam.* The transform belongs in `generation.py`
  `prepare` between `_with_system` and `prepare_provider_settings`; the
  module is at the ceiling (2451 lines) and DE44zc rewrites that region in
  parallel (it moves code out of `generation.py`). Not touched here.
- *Open obligation 2, nested calls.* The ordinary loop leaves a withheld
  tool out of every nested call's eligibility (`agent/loop.py`: the
  callable snapshot minus `hidden_tool_names`); durable nested calls
  (`tool_nested.py`, `codemode_journal.py`) take eligibility from the
  bound registry, not from the parent's saved request.
- *Open obligation 3, the accepted message.* A `user_prompt` rewrite
  replaces the run's accepted message in a request-local view
  (`ActiveInput.transformed_request_messages`), in every request of the
  run, steers and follow-ups included; a later round's durable request
  has no marker for the run's admitted message among its history.
- *Open obligation 4, headers.* The ordinary header hooks run once per
  HTTP request through the request's `provider_header_callback` (never
  stored: headers carry credentials, so storing them is not an option),
  also on the compaction summary request, with the session tree in their
  context. The durable request keeps the Harness's callback
  (`generation_hooks`, DE22c), the compaction task builds the summary
  request with none, and a durable route has no session tree to give the
  context.
- *Limit (documented, not handled):* DE44z limit 2 stays: both events
  refuse `extension_hooks` before any store write. DE44h blocker; owner:
  the DE44 slice after DE44zc's split of `generation.py` (obligations
  1–4). Resolved by DE44ze (below).

*(3) `/mcp` in the editor, RPC and the SDK and its changing forms:
refusal kept (decision, 2026-12-12).* Not started: the brief orders the
items, and (2) did not land. What a slice needs, from the ordinary
wiring (`repl/wiring._mcp_command`): the editor's `/mcp` opens the manager
view (`terminal_manager_view`), whose actions change servers; RPC asks the
client to choose a server and for a sign-in's redirect URL through the
`extension_ui_request` channel (`transport_ui.select`, `.input`), which the
durable RPC does not write (DE44v); `login`, `logout` and `reconnect`
change the live manager's tools within the lifetime, while the bound
catalog takes a changed server only at the next open (DE44p), so "at the
next run boundary" needs a catalog rebinding inside one lifetime. DE44za
limit 5 stays; owner: a later DE44 slice (the RPC UI channel and an
in-lifetime catalog rebinding). *Lifted by DE44zh.*

*DE44h blockers after DE44zd:*

1. The unbound extension parts (DE44l limit 4): `before_agent_start` and
   `mcp_servers_change` hooks (DE44za item 2, DE44zc's), the
   `before_provider_request` and `before_provider_headers` hooks (DE44zd
   item 2), messages (DE44za limit 2), `/mcp` in the editor, RPC and the
   SDK and its changing forms (DE44zd item 3), RPC `set_model` to an
   extension provider's model (DE44zd limit 1), and a tool with
   `prepare_loadout` beside `tool_search` with tools to load or beside
   durable code mode, or an SDK caller's own (DE44zb limits 1–3).
2. Extension providers (DE44za limits 1 and 4) are no longer a blocker
   (DE44zd), nor is anything the lists after DE44y, DE44z, DE44za and
   DE44zb name in item 2.

*DE44h blockers after DE44zc and DE44zd:*

1. The unbound extension parts (DE44l limit 4): the
   `before_provider_request` and `before_provider_headers` hooks (DE44zd
   item 2), messages (DE44za limit 2, DE44zc limit 1), `/mcp` in the
   editor, RPC and the SDK and its changing forms (DE44zd item 3), RPC
   `set_model` to an extension provider's model (DE44zd limit 1), and a
   tool with `prepare_loadout` beside `tool_search` with tools to load or
   beside durable code mode, or an SDK caller's own (DE44zb limits 1–3).
2. `before_agent_start` and `mcp_servers_change` (DE44zc, refused by name
   only beside the built-in MCP) and extension providers (DE44za limits 1
   and 4, DE44zd) are no longer blockers, nor is anything the lists after
   DE44y, DE44z, DE44za and DE44zb name in item 2.

**DE44zf — extension messages as durable records on the ordinary durable
routes.** Lift the DE44h blocker "extension messages" (DE44za limit 2,
DE44zc limit 1): a durable custom-message record kind, its request
conversion (the ordinary `convertToLlm` maps it to user context), the
`deliverAs` routing (next-turn context, steer, follow-up) and `triggerTurn`
admissions in the order the extension queued them, and the message and
entry renderers that draw it on every route. A message committed before a
crash is never delivered twice; one not committed is delivered once after
recovery or dropped by a named rule. What cannot be proven equal keeps the
drop notice or refuses by name before any store write. Memory, SQLite and
reopened SQLite; SIGKILL mid-run without duplicate effects. If too large,
the record and next-turn delivery first, the rest as limits.

*Status (2026-12-13): the record, next-turn delivery and the message
renderers implemented; DE44za limit 2 and DE44zc limit 1 narrowed to the
other routings (limits 1–3 below).*
[Extension messages](../durable-hooks.md#extension-messages-de44zf)
Code: `native/durable/custom_messages.py` (the record),
`ordinary_messages.py` (the route's held messages and the drop notice for
the rest), the admission in `durable_product_api.py` (`configure(next_turn=
...)`, `_place_custom`), the completed projection (`completed_values`: a
display, never an agent message), the editor's draw
(`durable_transcript.DurableTranscriptSink`), RPC `get_messages`,
`get_tree`/`get_entries` and `get_fork_messages`. `generation.py`,
`generation_context.py`, `tool_nested.py` and `codemode_journal.py` are
unchanged. Tests: `tests/durable/test_ordinary_extension_messages.py` (a
global extension `notes` whose `input` hook sends a next-turn note, whose
command `/note` sends a next-turn note, a steer and a prompt, with a message
renderer `[note] …`): print on SQLite and Memory sends the prompt's note
after the prompt in its run and shows it with the renderer on the notice
line, a JSON reopen sends it once in the next run's history and projects no
event for it; a print process that only runs `/note` ends with the held
note (the next process sends none) and drops the steer and the prompt with
the DE44v notice (`2 queued message(s)`); the SDK places a command's note
with the next prompt, once, and its completed view shows one display after
the prompt; a SIGKILL after the admission committed (no request yet),
recovered by JSON in another process, sends the note once in the recovered
request and once in the boundary's, two independent reopens place nothing
and the next prompt sends it once; line mode on SQLite and Memory shows and
sends a command's note; the editor reopening a line-mode store draws the
stored note with the renderer after its prompt; RPC sends a command's note
with the next prompt, lists it as a user message in `get_messages`, as a
`custom_message` entry in `get_entries`, and not in `get_fork_messages`; a
transition drops what the outgoing session holds (and what its
`session_shutdown` handlers queue); an admission places only the messages
it read, one sent meanwhile waits; a commit's placement is forgotten
without error after a transition cleared the held list; a compaction never
cuts at the record; a message with details no store keeps exactly is dropped
by name; a shown message is sanitized; a drain whose extension code waits
for another drain does not block it and the messages stay in the order
sent; a message whose values raise (also `CancelledError`,
`GeneratorExit`) drops only itself; a transition while a message is still
being taken neither holds it nor keeps the next session's messages back;
content that is no plain string is refused by its type before its record is
built; an unpaired surrogate is refused; a renderer whose signature raises
(also `CancelledError`, `GeneratorExit`) renders its error line and the
notices after it are shown, as when copying its payload fails. All
twenty-five fail on the base commit. Worker decisions
(DE44zf):

- *The record is an entry whose model is the user message.* Kind
  `pipy.custom-message` (Pi durable reserves `pi.` for its own kinds; pipy's
  own records use `pipy.`), `model` the one `AgentUserMessage` the ordinary
  `convertToLlm` (pipy: `session_tree._project_context_entry`) makes of the
  message's content, `data` what its renderer is given (`customType`,
  `display`, `details` bounded as the ordinary renderer payload,
  `safe_custom_entry_data`). The context derivation sends any entry's
  `model`, so every request carries it without a conversion in
  `generation.py` (Pi durable 1.5.0 has no custom messages; its
  `InputEntry` places an input under an application kind the same way).
- *A display, never an agent message.* The completed projection shows the
  record as a display at its place (its payload), not as a message: the
  ordinary next-turn context emits no agent event (its transient overlay,
  `test_native_agent_active_input_integration`), so JSON and RPC events show
  nothing for it and no run's input or turn changes. A malformed record
  refuses the projection (`custom_message_record`).
- *Next-turn delivery as Pi's `_startRun`.* Pi keeps a `nextTurn` message
  in `_pendingNextTurnMessages` from the moment it is sent and appends it
  after the starting message of the next run, after `before_agent_start`.
  The route holds it from where it takes the outboxes (after a command, the
  `input`, `before_agent_start` and `mcp_servers_change` hooks;
  `NextTurnMessages`), and the admission of the next idle input that starts
  a run (also behind kept items) reads what is held after its hooks ran and
  places it after the input's entry in the same commit; only then is it
  forgotten (`taken`: the messages read, those a transition already
  cleared are no error, as the commit stands). An input that is queued,
  handled by an `input` hook, a known request or a continue starts no run
  and leaves it held. RPC drains in several threads: a drain takes the
  outbox under a lock with plain `pop` calls and numbers each message, then
  classifies and converts each one after the lock (that may run extension
  code: a `deliverAs` value's comparison, details' conversion) and settles
  its number; a message whose values raise (anything but
  `KeyboardInterrupt` and `SystemExit`) drops only itself. A transition forgets the
  numbers still unsettled with the held records (their epoch ends). The held
  records stay in number order and `peek` returns only those before the
  first number still unsettled, so a later message never joins a run ahead
  of an earlier one and no drain waits for another's extension code. The
  messages are released and shown after the lock (a finalizer is extension
  code).
- *Stays with its prompt.* `select_cut` never cuts at a
  `pipy.custom-message` record: otherwise a blocking compaction of a run's
  first request could summarize the prompt and keep only its note.
- *Refused by name.* A record the ordinary payload keeps (after
  `safe_custom_entry_data`, which turns what JSON cannot write into text)
  but a store does not (`OwnedJson` of its entry: a number with no exact
  binary64 value such as 2^53 + 1, two keys alike in UTF-16, a string
  subclass the ordinary `send_message` keeps) or no text the strict UTF-8
  outputs (RPC replies, JSON lines) can write (any surrogate code point;
  SQLite and the store's JSONL keep them) drops its message when the
  route takes it, with its own notice: placing it would roll back every
  admission (`unavailable`) and keep it waiting.
- *Crash rule.* Held messages live in memory, as the ordinary queue's
  next-turn context does: one not committed when the process ends is
  dropped with it (named rule; the test's print process). A committed one
  is part of the store: a recovery and every reopen send it from the
  store, and no admission places it again.
- *Shown as the ordinary session shows it.* Print, JSON, RPC, the SDK and
  line mode show a displayed message when the route takes it, as the
  ordinary headless and line-mode session does (`<customType>:` and its
  renderer's lines, else its content), on the route's notice line; the
  editor draws the committed record where it stands with the extension's
  message renderer (`add_custom_entry_styled`, or the content under its
  label), also when a store is reopened.
- *RPC.* `get_messages` lists the record as the user message the ordinary
  tree's context lists for it; `get_tree` and `get_entries` show Pi's
  `custom_message` entry (`customType`, `content`, `display`, `details`);
  `get_fork_messages` leaves it out (Pi forks at user messages only).
- *A transition.* The outgoing session's messages stay with it: what its
  `session_shutdown` handlers queued is taken, then every held message is
  forgotten, as the ordinary transition delivers the outbox to the
  outgoing session and clears its queued next-turn context.
- *Differences, documented.* The ordinary loop drains the outboxes at its
  next intake, so a message the prompt's own `input` or
  `before_agent_start` hooks send joins the next prompt's run there; the
  durable route joins it to this prompt's run, as Pi does. The ordinary
  loop's in-process overlay carries a next-turn message only in its run
  and its tree appends it before the prompt (a resumed ordinary session
  sends it before the prompt in every later request); the durable record
  follows the prompt and every later request carries it, as Pi's session.
  The notice is one line with the route's prefix (`pipy: note: [note] …`)
  where the ordinary headless session prints the block raw on stderr; the
  editor draws it when the admission commits, after the prompt's row.
- *Limits (documented, not handled).*
  1. *Narrowed by DE44zg to a message without a routing (and a
     `triggerTurn` one sent during a run).* A custom message with
     `deliverAs: "steer"` or `"followUp"`, with
     `triggerTurn` and no routing, or with neither (appended without a
     run), and every `send_user_message` still drop with the DE44v notice.
     A message that starts a run would be the run's input entry, which the
     completed and event projections and `bound_seed` read as the run's
     user input (a display-only record has none); a steer or follow-up
     would be a boundary's additional input of the run, likewise; an
     unrouted message is appended at once in Pi and the ordinary loop
     (persisted without a run), and print and JSON take messages before
     the store opens; the ordinary order between prompts and custom
     messages is its queue priority (`take_next`), which a durable
     admission does not keep. DE44h blocker; owner: a later DE44 slice (a
     custom-message input the projections and the seed validation read).
  2. *Narrowed by DE44zg to `ctx.append_entry`; resolved by DE44zi.*
     `ctx.send_message` and
     `ctx.append_entry` of a command context still
     raise `ExtensionCapabilityError` (DE44v); only `api.send_message`
     queues, so entry renderers have nothing to draw.
  3. A fork or clone copies the record as context (a user message row of
     the child, `CHILD_KIND`): the child sends the same requests but draws
     it as a user message; a reverse export (DE41) of a store with a record
     refuses `unrepresentable` (nothing written).
  4. *Resolved by DE44zg.* Pre-existing, not specific to the record
     (which refuses one): an
     unpaired surrogate in a stored prompt stops the durable RPC writer
     (`UnicodeEncodeError`); owner: a later RPC slice.

*Review (DE44zf).* Round 1 (`gpt-6.2-sol`, high, baseline the FETCH_HEAD
commit): ISSUES, 4 Critical, 1 Warning, all accepted and repaired with
regression tests (a compaction cut at the record summarizing its prompt;
details a store rejects failing every admission; two concurrent drains
reversing the order; an unsanitized notice; `extension-api.md` describing
only the ordinary delivery). Round 2 (baseline round 1's): ISSUES, 2
Critical, 2 Warning, all accepted: the drain lock of round 1 held while a
`deliverAs` value's comparison ran extension code (a drain waiting for
another deadlocked), and a raising value lost the rest of the batch; the
lock now covers only the `pop` calls and numbering, each message settles
on its own (regression tests); the unstorable notice no longer names a
number and the docs' examples follow the ordinary coercion. Round 3:
ISSUES, 1 Critical, 1 Warning, both accepted with regression tests: an
extension's `CancelledError` escaped the per-message handler and dropped
the rest of the batch; a transition left the outgoing session's unsettled
numbers as the cutoff of the next session's `peek`. Round 4: ISSUES, 2
Critical, both accepted with regression tests and the simpler rule: every
exception but `KeyboardInterrupt` and `SystemExit` drops only its message
(`GeneratorExit` had lost the batch), and the storage check validates the
whole entry instead of the details (string-subclass content had passed it
and failed every admission). Round 5: ISSUES, 1 Critical, accepted with a
regression test: the whole-entry check ran outside the per-message
boundary (content raising from `__len__` lost the batch); one function now
classifies, converts and checks each message inside it. Round 6: ISSUES,
2 Critical, 1 Warning. Accepted with regression tests: a renderer whose
setup (its signature) raises ended the notices and the RPC command (the
notice now falls back to the content); a string subclass raising
`ValueError` while its record was built was misnamed (content and type are
now checked as plain strings first, so building the record runs no
extension code). Not repaired here, pre-existing: an unpaired surrogate in
a stored message breaks the durable RPC writer; a plain prompt with one
already stops the RPC events after `turn_start` on the base commit, so it
is no custom-message defect (a later RPC slice). Round 7: ISSUES, 3
Critical, and the loop's escalation (the count did not fall: 1, 3, 3);
answered by simplifying, all accepted with regression tests: the
signature check of a message renderer ran outside
`render_extension_message`'s fail-soft guard (the notice, the editor's
draw on a reopen and the ordinary terminal alike); it now runs inside it,
so a failing signature renders the error line as a failing call does, and
the notice's own fallback of round 6 is gone. An unpaired surrogate in a
record's details broke `get_entries` and `get_tree`; the storage check now
also requires UTF-8 text. Round 8: ISSUES, 1 Critical, 2 Warning, and the
escalation again (1, 3, 3, 3); the findings had become constructed edge
cases, so the loop ends here at diminishing returns. Accepted: copying the
payload for a renderer (deep details exhausting the recursion) ran outside
the guard and now runs inside it (regression test). Documented: a
signature that raises `TypeError` or `ValueError` keeps the ordinary
compatibility rule (no signature: the renderer is called with the data
alone); the refusal is described as the strict UTF-8 outputs' constraint.

*DE44h blockers after DE44zf:*

1. The unbound extension parts (DE44l limit 4): the
   `before_provider_request` and `before_provider_headers` hooks (DE44zd
   item 2), messages other than next-turn custom messages (DE44zf limits
   1–2), `/mcp` in the editor, RPC and the SDK and its changing forms
   (DE44zd item 3), RPC `set_model` to an extension provider's model
   (DE44zd limit 1), and a tool with `prepare_loadout` beside
   `tool_search` with tools to load or beside durable code mode, or an SDK
   caller's own (DE44zb limits 1–3).
2. Next-turn custom messages and their message renderers (DE44zf) are no
   longer blockers, nor is anything the lists after DE44zc and DE44zd name
   in item 2.

**DE44ze — `before_provider_request` and `before_provider_headers` on
the ordinary durable routes (2026-12-13).** Delivered. Under
`PIPY_DURABLE_DEFAULT=1` print, JSON, RPC, the SDK, the terminal and line
mode run both events with the ordinary meaning; DE44zd item 2's four
obligations are resolved (3 and 4 narrowed, below). Code:
`native/durable/generation_request.py` (new), `ordinary_hooks.py` (the
`pipy.hooks` extension's `prepareRequest` and `providerHeaders` hooks),
`generation.py`, `generation_agent.py`, `tool_execution.py`,
`tool_nested.py`, `codemode_tool.py`, `compaction_task.py`, `hooks.py`
(two native adapted names, not Pi's). Guide:
[provider request and header hooks](../durable-hooks.md#provider-request-and-header-hooks-de44ze).

- *Obligation 1, the seam: resolved.* `prepare` runs the ordinary
  dispatch (`agent_request.prepare_provider_request`, the hooks in order,
  the monotonic tool ceiling, `NativeProviderRequestHookContext`) between
  `_with_system` and `prepare_provider_settings`, and the prepared commit
  saves its result as the request snapshot. Each result is checked (same
  provider, model and cwd; tools only withheld, with equal declarations;
  only the accepted message changed and still a user message). A retry,
  a resend after SIGKILL and recovery send the saved request, so a
  committed request never runs the hooks again; a kill before the
  prepared commit runs them again (Pi durable's uncommitted boundary).
  The withheld names are stored in the same commit as the generation's
  `pipy.generation.withheld` document (task scope, keyed by the request
  identity). Decision: a document, not `hidden_tool_names`, because the
  durable snapshot also hides the authority's tools the agent does not
  offer (code-mode-only, hidden declarations), which stay callable by
  tools; no checkpoint or codec change.
- *Obligation 2, nested calls: resolved.* A tool task reads the withheld
  names of its model-issued ancestor's request (read-only, in its first
  commit); `ctx.tools`, the calls it may make and code mode's discovery
  record (`ALL_TOOLS`, `tools.*`) leave them out, and a nested call to one
  settles as a tool its caller may not call, as `agent/loop.py` leaves the
  request's hidden tools out of nested eligibility.
- *Obligation 3, the accepted message: resolved, narrowed.* The hooks
  are shown the run's first input (its `pipy.run` entry, a retry run's
  through its link) as stored, with its provider text as `user_prompt`;
  a rewrite replaces it in that request only, in every request of the
  run (steers and follow-ups included); the saved request keeps the
  rewritten `user_prompt` (a provider may read it), the stored history
  keeps the accepted text, and each request's seed takes the run's own
  `user_prompt` again, so rewrites never accumulate. Narrowed: a run
  without its own input in the context (a continue, a context a
  compaction cut) takes the latest user message.
- *Obligation 4, headers: resolved, narrowed.* The header hooks run once
  per HTTP request through the request's `provider_header_callback`, on
  every generation request and on the compaction summary request (only
  when an installed extension has a `pi.compaction` `providerHeaders`
  hook, so other compactions read nothing more); the canonical codec
  refuses to store a callback, so nothing is stored. Narrowed: their
  context has no session tree (the durable route has none, as DE44v's
  hook contexts).
- *Refusal kept.* A host that binds no agent refuses `extension_hooks`
  by name before any store write; the ordinary routes always bind one
  over the built-in prompt sections when either event has a hook (also
  with `--no-tools`), so none is such a host today.
- *Compared.* The ordinary loop (`loop_step`, `agent/loop.py` nested
  eligibility, `ActiveInput`) is the meaning; Pi durable 1.5.0 (f9a26365)
  runs `beforeProviderRequest` per request, stores nothing and leaves a
  withheld tool callable, so storing is the ordinary meaning, not Pi
  durable's.
- *Tests* (`tests/durable/test_ordinary_provider_request_hooks.py`, all
  failing on the base with the `extension_hooks` refusal): the hooks shape
  every request of a tool round (Memory, SQLite) and its reopen; the
  requests equal the ordinary SDK's (system prompt, user text, tools;
  with a withheld tool the call is an error in both); a nested
  `ctx.execute_tool` and a code mode script leave a withheld tool out; the
  header hooks run per HTTP request (Memory, SQLite, reopened SQLite) and
  the store holds none of their values; the compaction summary request
  runs them (with and without tools); a SIGKILL after the prepared commit
  and inside the send recovers without running the committed request's
  hooks again, and two SDK reopens run nothing. Updated:
  `test_ordinary_extension_hooks.py` (both events bind, also with
  `--no-tools`), `test_ordinary_extension_catalog.py`,
  `test_durable_migrate_cli.py` (`mcp_servers_change` beside the built-in
  MCP as the refused example), `test_tui_trust.py` (an unlisted
  extension-provider model as the refusal after trust).
- *Limits (documented, not handled):* (1) the hooks' context has no UI
  and no model runtime, the header hooks' no session tree; (2) messages
  the hooks queue drop with the DE44v notice (DE44za limit 2); (3) a model
  call to a withheld tool gets the durable `tool_unavailable` text, not
  `Tool <name> not found` (DE25); (4) the accepted-message fallback of
  obligation 3.

*Review.* Round 1 (GPT-6.2 Sol, high): 1 Critical, 1 Warning, both
accepted. (1) The saved request restored the seed's `user_prompt` after
the hooks rewrote it, so an extension provider reading the field got the
original text where the ordinary loop sends the rewrite; the saved request
now keeps it and the prepare takes the run's own `user_prompt` for each
later round's request. (2) The compaction summary's pre-check read the
agent settings and every installed extension's `pi.compaction` handlers,
so an unselected extension with handlers that are no mapping faulted the
summary; it now filters the phase's registry snapshot only and skips such
handlers, and `phase_hooks` selects and checks as before. Both regression
tests fail on the round-1 commit.
Round 2 (from round 1's recorded baseline): 1 Warning, accepted: the
pre-check still looked a key up in any installed `Mapping`, so an
unselected extension whose mapping raises on lookup faulted the summary;
it now scans only the containers `select_hooks` accepts (`dict`,
`MappingProxyType`) for an exact string key, running no extension code.
The extended regression test fails on the round-1 repair commit.
Round 3 (from round 2's recorded baseline): 1 Warning, accepted: the
container check (`type(handlers) in (dict, MappingProxyType)`) compares
with `==`, which a handler type's metaclass may define; it now tests
identity. A Warning in round 3, so no fourth round (the rule asks for one
only after an accepted Critical); the regression test (a metaclass that
raises on comparison after registration) fails on the round-2 repair
commit. Final verdict: no open finding after the repair; reviewer GPT-6.2
Sol (high), three rounds.

*DE44h blockers after DE44ze:*

1. The unbound extension parts (DE44l limit 4): messages (DE44za limit 2,
   DE44zc limit 1), `/mcp` in the editor, RPC and the SDK and its
   changing forms (DE44zd item 3), RPC `set_model` to an extension
   provider's model (DE44zd limit 1), and a tool with `prepare_loadout`
   beside `tool_search` with tools to load or beside durable code mode, or
   an SDK caller's own (DE44zb limits 1–3).
2. `before_provider_request` and `before_provider_headers` (DE44ze) are
   no longer blockers, nor is anything the list after DE44zc and DE44zd
   names in item 2.

*DE44h blockers after DE44zf and DE44ze:*

1. The unbound extension parts (DE44l limit 4): messages other than
   next-turn custom messages (DE44zf limits 1–2), `/mcp` in the editor,
   RPC and the SDK and its changing forms (DE44zd item 3), RPC
   `set_model` to an extension provider's model (DE44zd limit 1), and a
   tool with `prepare_loadout` beside `tool_search` with tools to load or
   beside durable code mode, or an SDK caller's own (DE44zb limits 1–3).
2. Next-turn custom messages (DE44zf) and `before_provider_request` and
   `before_provider_headers` (DE44ze) are no longer blockers, nor is
   anything the lists after DE44zc and DE44zd name in item 2.

**DE44zg — the remaining extension message routings on the ordinary
durable routes.** Lift the rest of the DE44h blocker "extension messages"
(DE44zf limits 1, 2 and 4): `deliverAs` steer and follow-up through the
existing product steer and follow-up admissions, `triggerTurn` as an
admission that starts a run, messages without routing, `send_user_message`
and `ctx.send_message`, each with the ordinary meaning in the order the
extension queued them, building on DE44zf's record, with its renderers. A
message committed before a crash is never delivered twice; one not
committed follows DE44zf's named rule. What cannot be proven equal keeps
the drop notice by name, with the reason. Second: the pre-existing bug
DE44zf found (an unpaired surrogate in an ordinary prompt stalls the
durable RPC output). Memory, SQLite and reopened SQLite; SIGKILL mid-run
without duplicate effects.

*Status (2026-12-13): implemented except a message without a routing
(limit 1); request parity of extension steers and follow-ups with the
ordinary session not proven (limit 4).*
[Extension inputs](../durable-hooks.md#extension-inputs-de44zg)
Code: `ordinary_messages.py` (`HeldInput`, the routing of
`_route_legacy_custom_message_input`, the inputs held in the ordinary
queue order), `DurableProductSession.admit_held_inputs` and the input
entry of an idle admission (`durable_product_api.py`), the routes' drives
(`product_durable.py` `run_queued`, `durable_tui.py` `_queued_runs`,
`durable_rpc.py` `_admit_held`), `ctx.send_message` (`ordinary_hooks.py`),
the record's `data.input` (`custom_messages.py`), the run's user message
in the completed and event projections (`completed_values.py`,
`event_projection.py`), the seed check of a first input that is a record
(`product_binding.bound_seed`), RPC `get_entries` (`durable_rpc.py`
`listed_records`) and the JSON line writer
(`native/automation/jsonl.py`). `generation.py`, `generation_context.py`,
`tool_nested.py` and `codemode_journal.py` are unchanged. Tests:
`tests/durable/test_ordinary_extension_inputs.py` (a global extension
`queue` whose `/queue x` sends a prompt, a follow-up and a displayed steer,
whose `/trigger y` sends a `triggerTurn` message and a next-turn one,
whose `/loose z` sends one without routing, whose `/ctx w` steers through
`ctx.send_message`, and whose `input` hook steers): print on SQLite and
Memory sends the steer's run, the follow-up at its final boundary and the
prompt as a run of its own (the ordinary order) and shows the steer with
its renderer, a JSON reopen sends all three once more and nothing twice;
the JSON events end each input as its run's user message; a `triggerTurn`
message starts a run with the next-turn message after it; a prompt's
`input` hook steers that prompt's run; `ctx.send_message` steers as
`api.send_message`; a message without a routing is dropped by name; the SDK
runs a command's inputs and its completed view marks the custom ones; a
SIGKILL after the steer's admission committed (no request yet), recovered
by JSON in another process, sends it once, two independent reopens place
nothing, the follow-up and the prompt (in memory) are gone; line mode on
SQLite and Memory runs `/queue` and `/trigger`; RPC runs a command's
inputs, lists the records as `custom_message` entries and leaves them out
of `get_fork_messages`; RPC writes a prompt with an unpaired surrogate and
keeps serving; the held inputs keep the ordinary order, a `triggerTurn`
message during a run is dropped by name, a transition forgets the inputs,
an input is forgotten only once admitted (each keeps one request key), a
prompt a store cannot keep is dropped by name, and the JSON line writer
escapes a surrogate; review round 1 added: three steers go before a
follow-up, a queued prompt meets the `input` hooks (changed, handled with
a steer queued instead) on SQLite and Memory, line mode and RPC run what
a handling hook queued, RPC admits a prompt's hook steer with the prompt,
a prompt with a lone surrogate is held, a prompt is prepared once, and
concurrent drains keep the prompts' order; review round 2 added: a queued
prompt's hooks run when it is taken (its steer joins its own run), a
follow-up taken while a run is admitted waits on the route, a
`triggerTurn` message is not prepared. All fail on the base commit (the
round-N tests on the commit before round N); review round 3 replaced the
round-2 follow-up test: a follow-up taken while a run is admitted joins it
in the inbox, a `before_agent_start` hook's follow-up is sent once, and an
input committed before its caller ended replays; round 4's simplification
replaced the follow-up tests: a follow-up taken while a run is admitted
waits on the route and a steer taken later goes first, and a
`before_agent_start` hook that queues a steer and a follow-up on every run
runs once and sends one of each, with the hook's system prompt kept;
round 5 added: an abort withdraws a waiting follow-up, a follow-up of a
failed run is kept (`afterFailedRun: keep`), and a follow-up taken during
a run is marked as its continuation. Worker decisions (DE44zg):

- *A custom input is a run's input entry.* Pi's durable `InputEntry`
  (`appendInput` under an application kind) places it: the record of
  DE44zf (`pipy.custom-message`, its model the ordinary `convertToLlm`
  user message) with `data.input` (`steer`, `followUp`, `prompt`), queued
  in `pi.inbox` with that entry for a boundary or placed by an idle
  admission. The completed projection reads it as the run's user message
  (`CompletedMessage.custom` keeps the record), so the event projection,
  `bound_seed` (a first input that is a record) and the run links read it
  as any input; RPC lists it as Pi's `custom_message` entry (Pi persists a
  delivered steer or follow-up custom message as one). A next-turn record
  (no `data.input`) stays a display, as in DE44zf. One record per message:
  the ordinary session appends the message to its tree and queues its
  content as the input (a resumed ordinary session would send it twice);
  the durable record is both, as Pi's.
- *The ordinary queue order.* The ordinary loop takes extension inputs by
  `CodingInputQueue.take_next` priority (steers, then follow-ups, then
  prompts, each first in, first out; its drain delivers the
  `send_user_message` prompts before the custom messages of the same
  batch), so the route holds them in that order. Within each kind it is
  the order the extension queued them. Pi acts on each call at once, which
  the ordinary loop does not; the ordinary loop is the reference here.
- *Admission points.* An input is admitted after the code that sent it
  (an extension command, a prompt's `input` and `before_agent_start`
  hooks: after the prompt's own admission, so a hook's steer joins that
  prompt's run as the ordinary seed-then-steering order does) and after
  each run the route drives. A steer goes through the product's steer
  admission (`when_busy="steer"`): busy, it waits in the inbox for the
  run's boundary; idle, it starts a run, as the ordinary `take_next` makes
  one of it. A follow-up never enters the inbox (Pi's durable final
  boundary takes a steer and a follow-up together in commit order, the
  ordinary loop every steer first): it waits on the route while a run is
  admitted or executes, and then continues that run
  (`InputDraft.continues`, `NextTurnMessages.waited`): the run it starts
  runs no `before_agent_start` hook and keeps the latest run's system
  record, as a boundary's successor does and as the ordinary loop
  continues a run with it; idle from the start, it starts a run as
  `take_next` does. (Rounds 1 to 3 tried the inbox with a wait behind
  queued steers, then a plain run of its own; both broke the order or ran
  the hooks again; round 4's not-converging step simplified to this.) An
  input whose request key a commit already holds replays before any wait
  (a caller that ended after the commit). A prompt (`send_user_message`, a
  `triggerTurn` message) is admitted only while the conversation is idle
  (`when_busy="reject"`; busy, it and the inputs after it wait for the next
  point), as the ordinary loop runs an extension prompt after the active
  run. A `triggerTurn` message is a prompt only when no run executes when
  it is taken (the ordinary `in_agent_turn`; the product binds
  `_resume_executing` to the route's held messages).
- *A prompt's text.* A `send_user_message` prompt meets the route's
  `input` hooks and then its `@path` and `@image:` references
  (`OrdinaryHooks._prepare_prompt`, `resolve_references`) once, when it is
  taken for the idle conversation (`NextTurnMessages.prepared` keeps the
  result should the admission still find a run), as the ordinary loop's
  `CodingAcceptedInputPreparer` treats a taken extension prompt. A custom
  message meets no hook (Pi's never does; its record is the request), a
  `triggerTurn` one included.
- *Crash rule.* Each input commits on its own, under a request key it
  keeps until it is forgotten: a committed input is in the store, sent by
  a recovery and every reopen, never admitted again (a repeated admission
  replays); one not committed when the process ends is dropped with it
  (DE44zf's rule; the test's print process).
- *`ctx.send_message`.* A command's context queues the message in the
  custom outbox as `api.send_message` does (coerced the same way); the
  drain after the command routes it. It returns no entry ID: the record
  commits with its admission.
- *The surrogate.* A probe of the ordinary RPC (`NativeRpcServer`) with
  the prompt `"A\ud800B"`: it answers `started`, writes `agent_start`,
  fails its event writes and ends the session (`the session has ended:
  UnicodeEncodeError` for the next prompt); the durable RPC stopped its
  events after `turn_start` and answered `unavailable`. Both write through
  `JsonlWriter`; the fix is there, as Pi's `JSON.stringify` writes a lone
  surrogate (`\ud800`): `serialize_json_line` and `write_raw_line` escape
  every surrogate code point (none can occur outside a JSON string), so
  both RPC routes and the JSON mode keep serving. DE44zf's refusal of a
  record with a surrogate stays (it keeps the record exact in every
  reader).
- *Differences, documented.* A message taken while a run executes (an
  `mcp_servers_change` handler) waits for the next admission point; the
  ordinary loop forwards it into the active run at once. A steer or
  follow-up placed at a final boundary starts Pi's successor run where the
  ordinary loop continues its run (the requests are the same). The editor
  draws a custom input as its run's user message and shows a displayed one
  on its notice line when it is taken; the ordinary terminal draws the
  message with its renderer.
- *Limits (documented, not handled).*
  1. *Decided by DE44zi: the named drop stays (the reason there).* A
     custom message without a routing, or with `triggerTurn` while a run
     executes, is dropped with its own notice (`…: N custom message(s)
     without a routing dropped (the ordinary session appends them outside
     any run; a durable session does not)`). The ordinary session appends
     it to its tree without a run (its live requests leave it out, a
     resumed session sends it), Pi steers it into a streaming run and
     otherwise appends it to the agent's context; neither is equal to the
     other, and a durable append of a model entry beside an open tool
     round is not proven safe. DE44h blocker; owner: a later DE44 slice
     (an append outside a run with the ordinary meaning).
  2. *Resolved by DE44zi.* `ctx.append_entry` of a command context still
     raises `ExtensionCapabilityError` (DE44v), so entry renderers have
     nothing to draw (DE44zf limit 2, unchanged).
  3. DE44zf limit 3 holds for the input records too: a fork or clone
     copies one as a user message row of the child, a reverse export
     refuses `unrepresentable`.
  4. *Resolved by DE44zi.* The requests are not proven equal to the
     ordinary session's: a steer
     joining at a final boundary or a follow-up continuing a run starts a
     run of its own (successor), where the ordinary loop continues its run
     and may run `before_agent_start` again for a steer it takes after the
     run ended (a changed system prompt) or split the inputs into other
     requests (review round 5 compared the ordinary SDK: five requests
     where the durable route sends three); under the steering mode `all`
     a boundary takes every queued steer into one request. DE44h blocker;
     owner: a later DE44 slice (request parity of extension steers and
     follow-ups).

*Review.* Round 1 (`gpt-6.2-sol`, high, baseline the integration commit):
ISSUES, 5 Critical and 2 Warning findings, all accepted and fixed with
tests: a follow-up overtook queued steers at a final boundary (it now
waits while a steer is queued); a queued prompt skipped the `input` hooks
and references (now prepared once by the route); RPC and the terminal did
not run what an `input` hook that handled its prompt queued (now admitted
there too); RPC admitted a prompt's hook steer in a separate loop call
after the run could pass its first boundary (now with the prompt, under
the same gate); concurrent RPC drains could number a later prompt first
(a drain that finds another taking now leaves its messages to that one,
which numbers them under the lock as it pops them); a prompt with a lone
surrogate was dropped although a store keeps a typed one (now held).
Also fixed on the way: an RPC transition right after a command's answer
could refuse `busy` while the answered command thread ended (the busy
check joins a thread whose command ran). Round 2 (re-review of the
round-1 delta): ISSUES, 3 Critical findings, all accepted and fixed with
tests: a `triggerTurn` custom message met the prompt hooks (now only a
`send_user_message` prompt does); a queued prompt's hooks ran while an
admitted run had not yet started executing (the idle check now reads the
store's latest run too); a follow-up committed to the inbox during a run
went ahead of steers queued later (a follow-up now waits on the route for
the idle conversation, as a prompt does). Round 3: ISSUES, 2 Critical
and 1 Warning finding, all accepted: holding a follow-up until idle ran
`before_agent_start` again for it (reverted to the inbox admission, the
residual order is limit 4); an input committed before its caller ended
was blocked by its own run on the retry (a known request key now replays
first); the module text still described the round-1 follow-ups (updated).
Round 4: ISSUES (exit 4, not converging: 3, 3, 3), 2 Critical and 1
Warning finding, accepted: a follow-up waiting behind a steer still ran
the hooks again, a follow-up committed to the inbox could still go ahead
of a later steer, and the docs overstated the boundary's equality. The
not-converging step replaced the mechanism instead of patching it:
follow-ups never enter the inbox; one that waited continues the run
(limit 4 narrowed to the steering mode `all`).
Round 5 (the last): ISSUES (exit 4), 3 Critical and 1 Warning finding;
the Criticals fixed with regression tests and not re-reviewed (the
brief's round limit): an abort did not withdraw a follow-up waiting on the
route (now withdrawn with the inbox); a follow-up waiting for a failed run
was sent at once against `afterFailedRun: keep` (now `keep` keeps it,
`withdraw` drops it); a follow-up taken during a live run was marked as
its continuation only when an admission saw the run (now marked when the
route takes it). The Warning (the docs claimed request parity with the
ordinary loop) is fixed in the docs: limit 4 now states that parity is
not proven. Final verdict: ISSUES after round 5, no open Critical known
to the worker; the extension steer/follow-up request parity stays a
DE44h blocker (limit 4).

*DE44h blockers after DE44zg:*

1. The unbound extension parts (DE44l limit 4): the
   `before_provider_request` and `before_provider_headers` hooks (DE44zd
   item 2), custom messages without a routing and `ctx.append_entry`
   (DE44zg limits 1–2), `/mcp` in the editor, RPC and the SDK and its
   changing forms (DE44zd item 3), RPC `set_model` to an extension
   provider's model (DE44zd limit 1), and a tool with `prepare_loadout`
   beside `tool_search` with tools to load or beside durable code mode, or
   an SDK caller's own (DE44zb limits 1–3).
2. The request parity of extension steers and follow-ups with the
   ordinary session (DE44zg limit 4).
3. Steer, follow-up, `triggerTurn` and `send_user_message` messages,
   `ctx.send_message` (DE44zg) and the RPC surrogate stall (DE44zf limit
   4) are no longer blockers, nor is anything the list after DE44zf names
   in item 2.

*DE44h blockers after DE44ze and DE44zg:*

1. The unbound extension parts (DE44l limit 4): custom messages without
   a routing and `ctx.append_entry` (DE44zg limits 1–2), `/mcp` in the
   editor, RPC and the SDK and its changing forms (DE44zd item 3), RPC
   `set_model` to an extension provider's model (DE44zd limit 1), and a
   tool with `prepare_loadout` beside `tool_search` with tools to load or
   beside durable code mode, or an SDK caller's own (DE44zb limits 1–3).
2. The request parity of extension steers and follow-ups with the
   ordinary session (DE44zg limit 4).
3. `before_provider_request` and `before_provider_headers` (DE44ze),
   steer, follow-up, `triggerTurn` and `send_user_message` messages,
   `ctx.send_message` (DE44zg) and the RPC surrogate stall are no longer
   blockers, nor is anything the lists after DE44zf and DE44ze name in
   item 2.

**DE44zh — `/mcp` forms, `set_model` to extension models and the
`prepare_loadout` corners on the ordinary durable routes.** Lift the
DE44h blockers after DE44zf and DE44ze in order: (1) `/mcp` in the editor
(the manager view), RPC (the `extension_ui_request` select and input
channel) and the SDK and its changing forms `login`, `logout` and
`reconnect` (DE44zd item 3, DE44za limit 5), a changing form taking effect
at the next run boundary through a catalog rebinding inside one lifetime;
(2) RPC `set_model` to an extension provider's model, `cycle_model` and
`get_available_models` listing extension models (DE44zd limit 1, DE44za
limit 3) after the ordinary selectability checks; (3) a tool with
`prepare_loadout` beside `tool_search` with tools to load, beside durable
code mode or as an SDK caller's own (DE44zb limits 1–3). What cannot be
proven equal keeps refusing by name before any store write. Memory, SQLite
and reopened SQLite; SIGKILL mid-run without duplicate effects.

*Status (2026-12-13): (1) and (2) implemented; DE44zd item 3 and DE44za
limit 5 resolved (narrowed: print and JSON), DE44zd limit 1 and DE44za
limit 3 resolved. (3) refusals kept (decision below).*
[`/mcp`](../durable-hooks.md#mcp-de44za),
[Extension providers](../durable-hooks.md#extension-providers-de44zd).
Tests: `tests/durable/test_ordinary_mcp_changes.py` (the workspace of
`test_ordinary_extension_hooks`; a reconnect restarts `srv`, which then
lists a tool `fresh`): line mode on SQLite and Memory takes the
reconnected server at the next run and a reopened store offers the same
without another binding; `logout` and `login` answer the ordinary notice;
the editor's manager view (its `_mcp_ui` over scripted modals) reconnects
in the background and the next run offers `fresh`; the SDK on Memory and
on a SQLite store print created offers what the ordinary SDK's next
request offers (names, declarations, system prompt), nothing admitted for
`/mcp`; RPC on SQLite and Memory answers `/mcp` with the ordinary
`notify` and `select` dialogs, an input while the dialog waits refuses by
name, as does a `compact`, and the next run offers `fresh`; a changing
form while a run is held refuses by name (a follow-up queued then keeps
the run's catalog) and runs once the run settled; an idle `compact` takes
no catalog, and refuses `incompatible` with kept inputs while a change
waits; the editor refuses a
changing form typed during a run (not deferred) where the built-in `/mcp`
would run; a closed session's busy check is not kept; a replayed request
ID writes no catalog; `steer` and `follow_up` refuse
queuing `/mcp`; an unknown extension flag starts no server; a SIGKILL right after the rebound tool's terminal commit,
recovered by JSON in another process, runs `fresh` once and two reopens
request nothing. `tests/durable/test_ordinary_extension_providers.py`
`test_rpc_switches_to_extension_models_as_the_ordinary_rpc` (an extension
`lim` whose `plain` port has no tools, whose `odd` capability raises and
whose `broken` factory fails, beside `ext`): `get_available_models`, ten
`set_model` selections and four `cycle_model` answer exactly as the
ordinary `--mode rpc` process answers them, on SQLite and Memory, the
switched model answers the next prompt, and print reopens the store on
it. All of them fail on the slice's base. Updated:
`test_ordinary_extension_parts.py` (line mode `reconnect` now runs; the
RPC refusal test removed), `test_ordinary_extension_hooks.py` (the
editor's initial `/mcp reconnect` refusal removed), the extension
providers' RPC refusal test (replaced by the comparison) and two fake
sessions (`_mcp` in place of `_MCP`). Worker decisions:

- *The catalog is bound again by the route, taken by the product.* The
  host keeps what binds its tools (`HostAgent.rebound`: the selection
  over the activated extensions and the tools the manager publishes now,
  the same hooks, no second activation); `OrdinaryCatalog.rebind` runs
  the open's refusals over it. A changing form marks the catalog; each
  product session asks its route's source at an idle run boundary
  (`DurableProductSession._take_catalog`: no live task, the scheduler not
  running) and takes a change as an open would (the tools, the agent, the
  start's system prompt stored, the header's catalog rebound by the
  admission, DE44p). An open scheduler gets the new agent source in place
  (`definition_publication.replace_agent`, on the line, refused while
  anything runs). A run in progress keeps its catalog, as the ordinary
  turn keeps the tools it started with.
- *Publications are followed after a change.* The manager view's
  reconnect and enable actions run in the background and may end after
  the view closed; once a form changed a server the route binds again at
  every later publication of the manager's tools. One background-action
  owner per lifetime, as the ordinary `servers.actions`.
- *RPC dialogs.* `RpcUi` writes the `extension_ui_request` records the
  ordinary RPC writes; `/mcp` runs on a thread, as the ordinary RPC runs
  it, so the read loop takes the `extension_ui_response`.
- *Print and JSON keep refusing a changing form.* They run `/mcp` before
  the store validates and no run boundary follows in their lifetime
  (DE44za's reason stands).
- *Selectable extension models.* `CatalogModels` lists a row of
  configured auth when the ordinary construction
  (`repl_state.ModelRuntime.construct`) builds a tool-capable port for
  it, an extension's provider in place of the built-in rows of its name,
  as `_rpc_selectable_models`; the port is built and dropped. `set_model`
  to an extension provider's model takes only that exact listed
  selection and binds the row the ordinary construction finds
  (`OrdinaryCatalog.switched_model`). Every row passes the construction
  check on the ordinary route, so the `fake` bootstrap row (no tools) is
  no longer cycled to, as in the ordinary list.
- *(3) `prepare_loadout` corners: refusals kept.* (a) Beside `tool_search`
  with tools to load, the ordinary loop presents the loadout again inside
  a run when a load changes the declared tools; the durable generation
  plans a round from the catalog its run bound and has no per-round
  presentation, so a load would leave the presentation of the run's
  start. (b) Beside durable code mode, the ordinary loadout merges the
  built-in `codemode`'s presentation (each scriptable tool's `Codemode:`
  line), which durable code mode (Pi durable's) does not make. (c) An SDK
  caller's own tool with `prepare_loadout` or `reaches_tools`: the
  durable route runs presentation and reach for extension tools it
  binds, a caller's registration runs unchanged, so its reached calls
  would be blocked. Pi durable 1.5.0 (f9a26365) has no `prepareLoadout`
  to compare. Each keeps refusing `reaching_tools` naming the tools
  before any file.
- *Compared.* The ordinary loop (`repl/wiring._mcp_command`,
  `McpCommand`, `provider_selection._rpc_selectable_models`) is the
  meaning; Pi durable 1.5.0 has no `/mcp` command and resolves its model
  from the host's registry per request.
- *Limits (documented, not handled).*
  1. Print and JSON refuse `login`, `logout` and `reconnect`
     (`commands`, above).
  2. A rebinding the open's refusals refuse (a reconnected server now
     lists a tool whose name another tool owns, say) keeps the bound
     catalog and says so on stderr; the ordinary session would offer the
     changed tools.
  3. The steps of a `/mcp` form run inline: the ordinary terminal lets
     Ctrl+C stop waiting for a server's startup (`interruptible_steps`),
     the durable one waits for the step to end.
  4. `get_available_models` exists on the ordinary route only; the
     explicit `pipy durable rpc` answers `unsupported`. `set_model` to a
     built-in model still builds its profile as before (DE43c5), without
     the listing check the ordinary RPC makes.
  5. The prepare_loadout corners (decision (3) above): DE44zb limits 1–3
     stay. DE44h blocker; owner: a later DE44 slice (a per-round
     presentation in the generation, durable code mode's presentation
     merge, caller tools on the reach path).
  6. Observed, not caused here: a second RPC lifetime in one process on
     an extension provider's store hangs at its first run (also on the
     slice's base; print and JSON reopen it, and a real RPC is a process
     per lifetime).
  7. A changing form refuses by name while a run or compaction of the
     session is live, executing or queued (RPC: in the store, a failed
     run's kept inputs included, so it runs once the run's settlement is
     committed; the editor, line mode and SDK: while the session's
     scheduler still runs, so a change passes while a failed run's kept
     inputs wait; the editor refuses it typed during a run instead of
     deferring it, where the idle dispatch would run the built-in
     `/mcp`), and on RPC an input or a `compact` refuses while such a
     form runs (its dialogs wait for the client). An idle compaction
     takes no catalog; while kept inputs wait and a change waits it
     refuses `incompatible` before any write (its summary would start
     their run with the catalog bound before); the next prompt takes the
     change and runs them.
     The ordinary session changes the servers at once and its next turn,
     also of the running loop, offers the change. A run that was admitted
     but never executed (an SDK `submit` without `resume`) is not counted
     and keeps the catalog it was admitted with.
  8. RPC `set_thinking_level` on a model without reasoning stores the
     level where the ordinary RPC answers `unsupported thinking level`
     (DE43c5, unchanged); a later model switch clamps it.

*Review.* Round 1 (GPT-6.2 Sol, high, cumulative from the slice's base):
1 Critical, 4 Warnings, all accepted. (1) A `follow_up` queued during a
run whose `/mcp reconnect` finished meanwhile started its run with the
old catalog: the generation's settlement seeded it at once. The round-1
repair (the generation leaving its queue to the product while a change
waited) drew four Criticals in round 2 (post-tool steering split off,
a lost deferral under a concurrent status read, compaction drains and
compaction-driven runs); round 2 replaced it with a refusal (limit 7):
a changing form refuses while the session is busy, an RPC input refuses
while such a form runs, and an idle `compact` takes the catalog before
its summary may drain kept items. The generation is unchanged. (2) A
replayed request ID took the catalog and stored a changed start prompt
without a run; the admission now takes it only for a request not yet
admitted, and a resume takes none (round 2: with kept inputs a resume
stored it before the keep policy refused the run). (3) A listed case variant (`ext/NEWER` beside
`ext/newer`) was refused on the switch; it now switches to the row the
ordinary construction finds, as the ordinary RPC. (4) A switch kept the
stored thinking level; it is clamped to the new model in the same
commit, as Pi `setModel`; round 2: also when the clamp keeps it, so the
new profile's own startup level does not replace it. (5) An unknown
extension flag started the MCP servers before refusing; the flags are
checked before they start, as before the split. Each repair has a test
that fails on the commit before it.
Round 3 (repair delta): 1 Critical, 4 Warnings, all accepted. An RPC
`compact` was admitted while a changing form's dialog waited; it refuses
now as an input does. The idle compaction's catalog take (round 2) could
store a changed start prompt before refusing `no_input`, and a `compact`
whose run's resume still finished skipped it; the take is removed (a
change already waits for kept inputs on RPC; limit 7). The editor
deferred a changing form typed during a run and ran it after the run; it
refuses now. The catalog held each product session's busy check for its
lifetime; it holds them weakly. Round 4 (repair delta, simplify): 1
Critical, 1 Warning, accepted. The editor, line mode and SDK let a
change pass while kept inputs wait, and the compaction without its take
then started their run with the old catalog: an idle compaction takes
it again, only when inputs are queued (so a refused `no_input` stores
nothing). The editor refused a busy `/mcp` with `--no-mcp` or with a
resource named `mcp` first; it refuses only where the idle dispatch
would run the built-in form. Round 5 (repair delta, last): 2 Criticals,
accepted. The round-4 take ran before the compaction's admission
validated it: a refused or no-op compaction left the new start prompt
stored (a later retry answered `incompatible`), and the preflight
compared the finished run with the successor's catalog. The take is
gone; the compaction refuses `incompatible` before any write while kept
inputs and a change both wait (`_Follower.pending`, read without taking
it). Regression tests fail on the round-5 commit.

*DE44h blockers after DE44zh:*

1. The unbound extension parts (DE44l limit 4): messages other than
   next-turn custom messages (DE44zf limits 1–2) and a tool with
   `prepare_loadout` beside `tool_search` with tools to load or beside
   durable code mode, or an SDK caller's own (DE44zb limits 1–3, kept by
   DE44zh).
2. `/mcp` in the editor, RPC and the SDK and its changing forms and RPC
   `set_model` to an extension provider's model (DE44zh) are no longer
   blockers, nor is anything the lists after DE44zf and DE44ze name in
   item 2.

*DE44h blockers after DE44zg and DE44zh:*

1. The unbound extension parts (DE44l limit 4): custom messages without
   a routing and `ctx.append_entry` (DE44zg limits 1–2), and a tool with
   `prepare_loadout` beside `tool_search` with tools to load or beside
   durable code mode, or an SDK caller's own (DE44zb limits 1–3, kept by
   DE44zh).
2. The request parity of extension steers and follow-ups with the
   ordinary session (DE44zg limit 4).
3. `/mcp` in the editor, RPC and the SDK and its changing forms, RPC
   `set_model` to an extension provider's model (DE44zh), steer,
   follow-up, `triggerTurn` and `send_user_message` messages and
   `ctx.send_message` (DE44zg) are no longer blockers, nor is anything the
   lists after DE44ze and DE44zg name in item 3.

**DE44zi — request parity of extension inputs, unrouted messages and
`ctx.append_entry`.** Lift the remaining message blockers (DE44zg limits
1, 2 and 4), in order: (1) the durable route sends the ordinary session's
request sequence and contents for the steers, follow-ups and prompts
extensions queue, with a test comparing both routes request by request;
(2) a custom message without a routing gets the ordinary meaning or keeps
its named drop with the reason; (3) `ctx.append_entry` gets a durable
entry record with the ordinary meaning and renderers or stays refused by
name with the reason. What cannot be proven equal to the ordinary loop
keeps the drop notice or refuses by name before any store write. Memory,
SQLite and reopened SQLite; SIGKILL mid-run without duplicate effects.

*Status (2026-12-13): implemented. Item 1 resolves DE44zg limit 4, item 2
is decided (the named drop stays), item 3 resolves DE44zg limit 2.*
[Extension inputs](../durable-hooks.md#extension-inputs-de44zg)
· [Custom entries](../durable-hooks.md#custom-entries-de44zi)
Code: `ordinary_messages.py` (`NextTurnMessages.prepared` for every held
input, `retain`, the order with the retained handoffs first),
`DurableProductSession.admit_held_inputs` (every input an idle admission
of its own; the `InputDraft.continues` path, the inbox steer and the
failed-run wait removed), `conversation_inputs.InputDraft`,
`ordinary_hooks.py` (`_prepare_prompt` for custom messages too) and the
RPC prompt path (`durable_rpc.py`: no admission of a prompt's hook inputs
before its run). Tests: `tests/durable/test_ordinary_input_parity.py`: the
ordinary SDK (legacy policy, a recording provider) and the SDK under the
durable policy answer the same prompts with the extensions `queue`,
`follows` (a `before_agent_start` hook that queues a follow-up and a
steer on its first two runs) and `inputs` (custom inputs the `input` hooks
rewrite, a `triggerTurn` one, `@path` references), compared request by
request (each message's type, text and images, the system prompt) for
nine scenarios; print on SQLite and Memory sends the ordinary five
requests with the hook's system prompt per run and a JSON reopen sends
them once; a hooked custom input keeps its text in the record and its run
sends the hooks' text; a follow-up queued for a failed run runs after it
on both routes; a fresh print process SIGKILLed after the second run's
admission committed (no request yet) is recovered by JSON in another
process, which sends that run once with its stored system prompt, and two
independent reopens see it once; a run retains the first steer or
follow-up held before its preparation; review round 1: what an
`agent_end` hook queued runs after the run (SDK, print, RPC), a typed
prompt's run retains a `session_start` follow-up ahead of its
`before_agent_start` steer (SDK, RPC), and the documented next-turn
timing of a steer's `input` hook; review round 2: a prompt keeps where it
was taken past a later handled input, a replayed prompt or held input
retains nothing, line mode runs what a recovered run's `agent_end` hook
queued, and an entry held while an input is prepared keeps that input
first; review round 3: a keyed submit keeps its call order, two submits of
one request retain once, and a busy line that becomes a prompt keeps its
mark; review round 4: a replay during a run leaves the outboxes, and the
busy line keeps its mark without an `input` hook; review round 5: the
outboxes taken idle are routed as idle although a run starts meanwhile,
and a mark taken before a session transition is replaced by the
replacement's (whose outboxes the intake takes). All but the last fail on the base
commit (`55fcc226`) or the commit before the fix. `test_ordinary_extension_inputs.py` follows the ordinary
loop where DE44zg followed the inbox (a steer taken while a run is
admitted waits for its end, an abort leaves the held inputs, a custom
input meets the hooks, the history keeps a hooked prompt's text, RPC runs
a prompt's hook steer after its run). Item 3: `ordinary_hooks.py`
(`_append_entry`), `ordinary_messages.py` (`hold_entry`,
`storable_entry`), `DurableProductSession._append_held_entries`,
`custom_messages.py` (`pipy.custom-entry`), `completed_values._display`,
`product_binding.display_only`, `durable_transcript.py` (the entry
renderer), `durable_rpc.listed_entries` and `durable_rpc_tree.py`; tests
`tests/durable/test_ordinary_custom_entries.py` (an extension `entries`
whose `/mark n` appends an entry and queues a prompt): the ordinary and
the durable SDK send the same requests around entries; print on SQLite
and Memory stores the entry before the command's run, a JSON reopen sends
no entry and the completed view lists it once (twice reopened); an entry
without data; data no store keeps refuses by name; the SDK and line mode;
the editor draws the stored entry with its entry renderer before the
run's rows; RPC `get_entries` lists Pi's `custom` entry and
`get_messages` leaves it out; a fresh print process SIGKILLed after the
entry's commit (no request yet) keeps it once in every reopen and sends
nothing for it; an entry taken while a run is admitted commits after that
run; an entry a concurrent command appends while one commits goes before
that command's prompt; a migrated store before its first prompt drops it
by name. All fail
on the commit before it. Worker decisions (DE44zi):

- *The exact difference.* The ordinary loop (`CodingSessionController.
  select_next_step`, `CodingInputQueue.take_next`, `AgentLoop.run`) takes
  every extension steer, follow-up and prompt as an accepted input of its
  own after the active run ended: its agent loop has no boundary that
  takes one into a running run (`take_next_for_agent_loop` runs only when
  the run ended), every taken input goes through
  `CodingAcceptedInputPreparer` (its `input` hooks unless an RPC client's
  queued message met them, its `@path`/`@image:` references, its run's
  `before_agent_start` hooks, the next-turn context), and the history
  keeps the selected content while the run's requests carry the hooks'
  text. The outboxes drain at each loop step, after the run's end took one
  steer or follow-up into the retained handoffs, so what a run's hooks
  sent waits behind it. DE44zg's route admitted a steer into the active
  run's inbox (Pi's boundary), continued a run with a follow-up without
  its `before_agent_start` hooks, sent custom inputs without the `input`
  hooks and stored a hooked prompt's text; with a hook that queues a
  follow-up and a steer on its first two runs the ordinary SDK sent five
  requests where the durable route sent three (DE44zg review round 5).
- *Each input a run of its own.* `admit_held_inputs` admits every held
  input only while the conversation is idle (`when_busy="reject"`), so it
  starts a run whose admission runs the `before_agent_start` hooks and
  places the next-turn messages waiting, as any idle admission (DE44zc,
  DE44zf). None enters the inbox; the `InputDraft.continues` path, the
  inbox steer and the follow-up's `afterFailedRun` wait are removed (a
  simpler mechanism than DE44zg's).
- *The retained handoff.* When the run an input starts is admitted
  (`retain`), the first steer or follow-up (steers first) held before that
  input's preparation began (a drain number recorded with the preparation)
  is retained and goes before every other input, so what the input's own
  hooks, its run's hooks and tools sent stays behind it, as at the
  ordinary agent loop's end. A typed prompt's run retains the same way
  (`DurableProductSession.submit`, `held_mark`): from where the route took
  the prompt before its `input` hooks (`NextTurnMessages.intake`; the
  prompt carries it in `OrdinaryInput.mark`, so another input meeting the
  hooks before the admission does not move it), else from its admission,
  so a `session_start` hook's follow-up goes before a steer its
  `before_agent_start` hook queued (review rounds 1 and 2); a line typed
  during a run that becomes the next prompt carries where it was taken
  too, with or without an `input` hook (rounds 3 and 4); a mark taken
  before a session transition is replaced by the replacement's, whose
  outboxes every intake takes (round 5). Only the commit that starts the
  run retains (`InputDraft.started`, called once it stands): a replayed
  request, a typed one or a held one, retains nothing, two calls with one
  key retain once, and a keyed call keeps its place in the admission
  order (review rounds 2 and 3). A taken input that waits for its admission keeps
  its place ahead of what its hooks queued (`inputs`), and an entry
  appended meanwhile commits before it without another selection.
- *The event hooks' inputs.* The ordinary loop drains the outboxes before
  it takes the next input, so what the `session_start`, `agent_end` and
  other event hooks queued runs as soon as the run ended. The route takes
  the outboxes (`NextTurnMessages.take_outboxes`) whenever it admits the
  held inputs and when a typed prompt is taken, only while no run executes
  (a message is routed by whether a run executes when it is taken, so a
  `triggerTurn` message sent before a run ended still starts its run after
  it; review round 4; the routing uses the decision that took them, also
  when a run starts meanwhile, round 5), and the SDK projects each
  run's events once its submission settled, before the next input is
  taken (DE44zg's SDK projected them after every queued run and left an
  `agent_end` hook's inputs in the outbox; review round 1). The editor and
  line mode run what a recovered run's event hooks queued after their
  startup resume (review round 2).
- *Entries before the inputs taken after them.* The held entries commit
  before each held input, also those a concurrent RPC command appended
  while an entry committed (review round 1: DE44zi's first version read
  them once, so such an entry could follow that command's prompt).
- *An input's text.* Every held input meets the route's `input` hooks and
  references once (`NextTurnMessages.prepared`), custom messages too (the
  ordinary loop is the reference, though Pi's custom messages meet no
  hook): the stored message keeps the text sent, the hooks' text with its
  excerpts is the run's provider text (DE44t's per-submission record, which
  the context matches against the stored text of a custom record as of a
  user message). A custom message whose hooks' text references images is
  dropped by name: the ordinary loop attaches them to the run's request, a
  record carries no images.
- *Abort and failed runs.* The held inputs are the route's ordinary queue,
  not the run's queued inputs: an abort leaves them (the ordinary abort
  clears only an RPC client's lanes) and they run after a failed run (the
  ordinary extension lanes outlive a failure; checked against the ordinary
  SDK).
- *Unrouted messages (item 2), decided: the named drop stays.* The ordinary
  session gives a custom message without a routing two meanings: it
  appends a `custom_message` entry to its tree outside any run, which its
  live requests leave out (its in-memory history is not appended) and a
  resumed session sends (the tree's context converts the entry); Pi
  appends it to the agent's context or steers a streaming run, so it is
  sent. A durable record has one meaning in every request and every
  reopen, so either choice differs from the ordinary session on one of its
  paths; nothing can be proven equal, and the notice names the reason.
- *`ctx.append_entry` (item 3).* The ordinary session appends Pi's
  `custom` entry to its tree (`extension_append_entry`), which no request
  carries (live or resumed) and the terminal draws with the extension's
  entry renderer; Pi's `appendEntry` likewise. That meaning can be proven
  equal for the requests (none carries it), so the entry is a durable
  record: one display-only entry of kind `pipy.custom-entry` (no model
  message; `data` its `customType` and `data` when given), which the
  completed view lists as a display (`completed_values._display`) and a
  store's structure check accepts before the first input as a host's
  display (`product_binding.display_only`). The command's context holds it
  on the route (as `ctx.send_message` queues) and the route commits it
  once the conversation is idle, before the held inputs
  (`admit_held_inputs`), each in its own commit; forgotten before the
  commit (at most once). Its data is made JSON-safe as the ordinary
  session makes it; data no store keeps exactly refuses by name at the
  call. A migrated store before its first admission drops it by name (the
  seed must be the conversation's first entry). The editor draws it with
  the entry renderer (Pi's `custom` entry payload with the durable entry
  ID), RPC `get_tree`/`get_entries` list Pi's `custom` entry, and
  `get_messages` leaves it out, as the ordinary RPC.
- *Limits (documented, not handled).*
  1. A user's own prompt (RPC, the editor's) that arrives while extension
     inputs wait is admitted as the route admits it (its run retains as a
     typed prompt's); the ordinary loop's queue priorities between an RPC
     client's lanes and the extension lanes are not modelled. Owner: a
     later DE44 slice if an RPC client and an extension queue at once in
     practice.
  2. DE44zf's next-turn differences stay, now on extension inputs too: the
     ordinary in-process overlay carries a next-turn message only in its
     own run, the durable record in every later request (as Pi and a
     resumed ordinary session); and a next-turn message an extension
     steer's (or follow-up's, prompt's) own `input` hook queues joins that
     input's run on the durable route (as Pi), where the ordinary loop
     drains it at its next intake and sends it with the following input
     (`test_a_steers_input_hook_context_joins_the_steers_run` states both).
  3. `ctx.append_entry` returns no entry ID (the ordinary session returns
     its tree entry's); one appended while a run is admitted or executes
     commits after the run (the ordinary tree appends it between the run's
     messages); a fork or clone child does not carry it and a reverse
     export refuses `unrepresentable` (as DE44zf limit 3); only a command's
     context appends (the hooks' contexts have no session controls, DE44v).

*DE44h blockers after DE44zi:*

1. The unbound extension parts (DE44l limit 4): a custom message without
   a routing (DE44zg limit 1, decided by DE44zi: the named drop stays,
   since the ordinary session gives it two meanings; an owner decision to
   accept the drop, or a chosen meaning, closes it), `/mcp` in the editor,
   RPC and the SDK and its changing forms (DE44zd item 3), RPC `set_model`
   to an extension provider's model (DE44zd limit 1), and a tool with
   `prepare_loadout` beside `tool_search` with tools to load or beside
   durable code mode, or an SDK caller's own (DE44zb limits 1–3).
2. The request parity of extension steers and follow-ups (DE44zg limit 4)
   and `ctx.append_entry` (DE44zg limit 2) are no longer blockers, nor is
   anything the lists after DE44zf, DE44ze and DE44zg name in item 3 or 2.

*DE44h blockers after DE44zh and DE44zi:*

1. A tool with `prepare_loadout` beside `tool_search` with tools to load
   or beside durable code mode, or an SDK caller's own (DE44zb limits 1–3,
   kept by DE44zh).
2. A custom message without a routing is no longer a blocker
   (coordinator decision, 2026-12-13): the named drop DE44zi kept ships
   with DE44h as a documented limit. The ordinary session gives such a
   message two meanings (not sent live, sent after a resume); the durable
   route picks neither and says so by name, which nothing in the ordinary
   meaning contradicts.
3. `/mcp` in the editor, RPC and the SDK and its changing forms, RPC
   `set_model` to an extension provider's model (DE44zh), the request
   parity of extension steers and follow-ups and `ctx.append_entry`
   (DE44zi) are no longer blockers, nor is anything the lists after DE44zg
   and DE44zh name in item 3.

**DE44zj — `prepare_loadout` beside `tool_search`, durable code mode and
SDK tools.** Lift the last tool part of the DE44h blocker item 1 after
DE44zg and DE44zh (DE44zb limits 1–3, kept by DE44zh): a tool with
`prepare_loadout` (1) beside `tool_search` with tools to load, (2) beside
durable code mode, (3) as an SDK caller's own tool, each with the ordinary
meaning (the ordinary loop's loadout preparation, `tool_search`'s deferred
loading, code mode's tool exposure; Pi durable 1.5.0 f9a26365 has no
`prepareLoadout` to compare) and what a recovery needs stored, so a
committed step is never prepared or executed twice. What cannot be proven
equal keeps refusing by name before any store write. Memory, SQLite and
reopened SQLite; SIGKILL mid-run without duplicate effects.

*Status (2026-12-13): implemented; DE44zb limit 1 resolved, limits 2 and 3
resolved narrowed, limit 4 narrowed.*
[The ordinary tool catalog](../durable-tools.md#the-ordinary-tool-catalog-de44l).
Tests: `tests/durable/test_ordinary_loadout_corners.py`. (1) An extension
`present` whose presentation depends on the declared tools (before the
load it hides `greet`; once `late`, a deferred tool, is loaded it hides
`bash`, shows `greet` and redescribes `late`): print on SQLite and Memory
declares in each of the three requests (search, call `late`, call `greet`)
exactly what the ordinary SDK with `tool_search` declares in the same
round, `late` and `greet` run once, and a reopened store offers the same;
a SIGKILL right after `late`'s terminal commit, recovered by JSON in
another process, runs `late` once and two reopens request nothing.
(2) A presenter beside durable code mode declares what the ordinary SDK
with code mode declares, the `Codemode:` lines aside; print with the real
guest on SQLite and Memory declares it, a script calls the hidden `greet`
once and a reopen offers the same; a presenter that redescribes or hides
`codemode` refuses by name before any file. (3) An SDK caller's tool with
`prepare_loadout` declares what the ordinary SDK declares (its own
description presented, an extension tool hidden), its call runs; on a
SQLite store print created the SDK's next requests and a reopen declare
the same; a caller's tool with `reaches_tools` still refuses. All but the
refusals fail on the slice's base. Updated: the five refusal tests of
`test_ordinary_loadout.py` (now binding: beside a deferred MCP server,
beside code mode, a deferred presenter, a caller's presenter and a falsy
one, which runs as the ordinary snapshot runs any presenter that is not
`None`) and `test_agent_generation`'s grant test (a description-only
change is within the grant, a schema change is not). Worker decisions:

- *Each round presented in the generation prepare.* The selection binds a
  `RoundPresentation` (`ordinary_loadout.py`) beside `tool_search` with
  tools to load: per round it runs the ordinary loadout
  (`NativeToolCapabilitySnapshot`, the same presenters, order and cache)
  over the declared tools the run offers and those its `tool_search` has
  loaded (the `pi.agent` document's `modelTools`; a presenter the run's
  catalog does not offer never runs), as the ordinary loop runs it
  again when a load changes the declared tools. `prepare_agent` applies it
  to the offered tools (`AgentSource.present`): a hidden tool is left out
  of the request, a changed description declared. The request is saved
  before it is sent, so a recovered round sends the saved one and a tool
  call's intent, receipt and replay decision stay those of DE24; nothing
  else is stored. In this mode every tool is bound with its own
  declaration, callable by the model (each round's request decides what
  is offered and how it is described), so the catalog does not change
  with a presentation and a run bound before a presenter was installed
  keeps its tools.
- *A presented description is the same tool.* A registration bound
  presentable (`_RegistryPort.presentable`, every tool of a per-round
  binding, built-ins in the product catalog included) is recorded in the
  tool task's support row as `"presented": true` (absent otherwise, so a
  catalog without per-round presenters is stored as before). For such a
  row the inspection, the recovery catalog's next seed, the replay
  decision (`tool_values.declares_alike`) and the tool task's own gate
  compare the declaration without its description (and accept an
  oversized description's foreign copy, `tool_values.oversized`, also in
  the receiptless recovery's mode check, `same_mode`, which reads the
  run's saved row as well); every other row keeps the exact declaration.
  The run's saved row or the live one being `presented` is enough (the
  generation presents a recovered run's next requests with the live
  presenters its catalog offers). A run bound before a per-round
  presenter was installed keeps its unchanged tools (a row that only
  widens to `presented`, `recovery_catalog._kept`). The grant (`scheduler_tool_admission._within`) compares
  the callable part (name, schemas, schema mode) for every tool: the
  description grants nothing.
- *Code mode: the ordinary merge without the `Codemode:` lines.*
  `codemode_presentation` runs the ordinary loadout with the built-in
  `CodemodeLoadout` beside the presenters (mode `on` or `only`), with its
  descriptions mapped back to the tools' own: durable code mode lists the
  scriptable tools in its section (the DE38c1 description difference),
  `only`'s hidden set stays. Beside durable code mode the presentation is
  made once per open (as DE44zb).
- *SDK caller's tools.* A caller's `prepare_loadout` runs in the
  selection as the ordinary SDK runs it (also a falsy callable); its
  registration is bound with the presented description and no
  `prepare_loadout` (`presented_registration`).
- *Compared.* The ordinary loop (`tool_capabilities`,
  `_compute_loadout_changes`, `tool_search.load_tools`,
  `CodemodeLoadout`) is the meaning; Pi durable 1.5.0 has no
  `prepareLoadout`, its `modelTools` only narrows the offer.
- *Limits (documented, not handled).*
  1. A presenter beside durable code mode and `tool_search` with tools to
     load together refuses `reaching_tools` naming it (code mode's merge
     is made once per open, not per round).
  2. A presenter that redescribes or hides `codemode` refuses
     `reaching_tools`: durable code mode's description and section are Pi
     durable's.
  3. An SDK caller's tool with `reaches_tools` still refuses (DE44y limit
     5): its reached calls would be blocked.
  4. Beside code mode the scriptable tools' descriptions carry no
     `Codemode:` line (DE38c1); durable code mode's section is built from
     the bound registry, so it shows the presented descriptions.
  5. Presented per round, the system prompt's tool list and rules follow
     the open's presentation, not a round's (a tool loaded mid-run is not
     listed there, as before).
  6. The durable SDK still refuses `tool_search=True` (DE44l); (1) is
     tested on print and JSON (one binding serves every ordinary route).
  7. A per-round presentation removed between a kill and its recovery
     while a presented call is uncertain (intent, no receipt) holds the
     run (`durable run is held`): the inspection reads the live catalog,
     where the presented declaration is a changed one, as for any changed
     declaration (DE44p).
  8. Switching a store between a presentation once per open and per
     round (a tool to load added or removed beside a presenter) while a
     run is unfinished is a catalog change: a tool whose bound declaration
     changed by the switch is not offered for the rest of that run, and
     the next run takes it (DE44p, DE44zb limit 7). A saved request that
     declares a description neither the run's nor the live catalog
     presents (a presenter added and removed across two kills) is not
     refused: the recovery seed leaves that declaration out, and the
     run's next requests declare the tool as both catalogs do.

*Review.* Round 1 (GPT-6.2 Sol, high, from the slice's base): 4
Critical, 1 Warning, all accepted. (1) The product catalog built its
built-ins from the start presentation, not the final one: a built-in
redescribed after a load lost the presentable flag and its calls were
blocked, and beside code mode a built-in whose merged description
differed left the request; the catalog now takes the host's final
presentation (`HostAgent.presented`, `per_round`). (2) The inspection and
the replay decision accepted a description drift for every tool (the
existing `test_schema_retry_changed_current_declaration_has_no_new_effect_or_nonce[description]`
failed); the relaxation now needs the support row's `presented`. (3) A
round ran presenters the run's catalog did not offer; it runs only those
offered. (4) The receiptless recovery refused a strict tool presented
past the cap (foreign request copy, strict intent); it accepts that pair.
The Warning (a stale refusal list in `durable-tools.md`) is fixed.
Regression tests fail on the round-1 commit.
Round 2 (repair delta): 3 Critical, all accepted. (1) A built-in
presented past the cap before code mode's merge and short after it kept
the foreign mode in the registry while the catalog declared it strict,
so its calls were blocked; presenting again now starts from the tool's
own description and mode (`presented_registration`). (2) Installing a
per-round presenter made every support row differ by `presented`, so a
recovered run lost its unchanged tools; a row that only widens to
`presented` is the same tool for a run bound before (`recovery_catalog._kept`),
a narrowing is a change. (3) The receiptless recovery accepted the
oversized foreign copy without the row's `presented`; it now requires it
(`tool_values.same_mode`). Regression tests fail on the round-2 commit.
Round 3 (repair delta): 2 Critical, accepted. (1) The recovery's mode
check read only the live row, so removing the presenter made the session
unavailable; it reads the run's saved row too (`RecoveryCatalog.row`,
the execution and the product preflight), and replay is decided by the
live row; the inspection still holds such a run (limit 7). (2) A tool of
an older run that gained `prepare_loadout` presents that run's next
requests, which the saved exact row refused; a presented live row is
enough. Doing so showed that per-round bindings baked the start
presentation into the catalog, so a run bound before the presenter lost
a redescribed tool; per-round bindings now bind each tool's own
declaration. Regression tests fail on the round-3 commit.
Round 4 (repair delta, simplify): 2 Critical, 1 Warning. (1) Disputed,
kept as limit 8: a switch from a presentation once per open to per round
while a run is unfinished drops a tool whose bound declaration changed
from that run, the documented DE44p rule for any catalog change (DE44zb
limit 7); no further mechanism. (2) Accepted: a request presenting a
description neither catalog presents (a presenter added, then removed
across two kills) made the session unavailable; the recovery seed now
refuses only a different callable part (`tool_values.same_tool`) and
leaves such a declaration out of the seed. (3) The Warning (the
catalog passage of `durable-tools.md`) is fixed. The regression test
fails on the round-4 commit.
Round 5 (repair delta, the last): 1 Critical, disputed in its remedy:
after the double kill the run's next requests offer `ls` with its own
description, which contradicted limit 8's wording ("left out of the rest
of the run"). The behaviour is kept: both catalogs declare `ls` that
way, as the ordinary loop would offer it, and only the gone presentation
is left out (the seed). Limit 8, `durable-tools.md` and the regression
test now state and pin that. Final verdict: ISSUES after round 5 (GPT-6.2
Sol, high), no open Critical known to the worker.

*DE44h blockers after DE44zj:*

1. The unbound extension parts (DE44l limit 4): custom messages without
   a routing and `ctx.append_entry` (DE44zg limits 1–2).
2. The request parity of extension steers and follow-ups with the
   ordinary session (DE44zg limit 4).
3. A tool with `prepare_loadout` beside `tool_search` with tools to load,
   beside durable code mode or as an SDK caller's own (DE44zj) is no
   longer a blocker, nor is anything the list after DE44zg and DE44zh
   names in item 3; DE44zj limits 1–3 refuse by name.

*DE44h blockers after DE44zi and DE44zj:*

1. None of the extension parts (DE44l limit 4) is a blocker any more:
   `prepare_loadout` beside `tool_search`, durable code mode and an SDK
   caller's tool (DE44zj; its limits 1–3 refuse by name), the request
   parity of extension steers and follow-ups and `ctx.append_entry`
   (DE44zi), and a custom message without a routing (the named drop
   ships as a documented limit, coordinator decision 2026-12-13).
2. The durable terminal's built-in commands (coordinator decision
   2026-12-13, after the DE44h switch was prepared): the editor's
   `/model`, `/settings`, `/login`, `/export`, `/reload`, the model and
   thinking hotkeys and `!` lines show a notice and do nothing (DE44f
   limit 3, DE44w limit 3, DE44m), and a first start without a configured
   provider refuses `provider` where the ordinary terminal starts and
   lets you `/login`. As the default this is an everyday regression, so
   it blocks the switch; owner: DE44zk.

**DE44zk — the editor's configuration commands and a first start without
a provider.** Lift what made the ordinary durable terminal worse than the
ordinary one for everyday use (the coordinator held DE44h on it): the
editor's `/model`, `/settings`, `/login` and `/logout`, the model and
thinking hotkeys (DE44f limit 3, DE44w difference 3) and the `provider`
refusal of a first start without a configured provider (DE44d), on the
editor and the line mode. `/reload`, `/export` and `!` lines (also a
positional one) keep their notice or refusal by name, with the reasons
below.

*Status (2026-12-13): implemented; `/reload`, `/export` and `!` lines keep
their named notice.* [Models, sign-in and settings](../durable-tui.md#models-sign-in-and-settings-de44zk)

- *Decision: the ordinary state, the durable switch.* The terminal keeps
  the ordinary editor's `NativeReplProviderState` over the route's
  catalog (`durable_tui_models.TerminalModels`, built by
  `startup_models`): it resolves a model reference
  (`_resolve_model_reference`, the ordinary messages), lists the models
  for the selector and the cycle, signs in and out and saves the `/model`
  default as the ordinary editor does. Every model or thinking change is
  then the durable model switch of RPC `set_model`: the profile
  `CatalogModels.profile` builds for the row under the route's checks
  (an extension provider's selectability, `refuse_agent_start`), the
  carried level clamped to it (`switched`), one `configure` commit,
  effective at the next run and stored with the store. Not chosen:
  driving the ordinary `ProviderMutationEffects`, which rebinds an
  in-process provider and appends to a native tree the durable session
  does not have.
- *Startup model.* As the ordinary interactive start
  (`_tool_repl_adapter_for`): `--native-provider`/`--native-model`, else
  the settings' defaults, else the saved `/model` default, else the
  default model of a provider the environment or a stored login makes
  available. A reopened store without a CLI model runs on the model
  stored with it, read without a writer (`DurableViewer.model`), as the
  ordinary resume restores the session's model; before, the settings'
  default was taken, so a switched store refused `incompatible` on its
  next start. A CLI model other than the stored one still refuses
  `incompatible` at the open (DE44d limit 3).
- *A first start without a provider.* When none is found and the
  selection creates a session (a new store, `--no-session`), the terminal
  starts without a store: connect says so (`NO_MODEL`), `/login` and
  `/model` configure, and the first prompt composes the start over the
  chosen profile, creates the store (`publish_startup`, open, start,
  name, a level chosen before) and runs. Until then a prompt is not sent
  (`NO_MODEL_PROMPT`), a command that reads or changes the store
  (`/compact`, `/tree`, `/fork`, `/clone`, `/new`, `/name`, `/resume`)
  answers `NOT_STARTED`, and what an extension command queues waits for
  the first prompt's run; nothing is written. A startup `--fork` and an
  existing store still need a model (`provider` before write): the fork
  writes its file at the start. So does `--api-key` without a model:
  the key is the starting model's, and a start without one gives it to
  no provider.
- *The commands.* `/model` in the editor: an exact reference switches for
  the session (`Model: <id>`), else the ordinary selector opens (its save
  key also saves the default: `Default model: <provider>/<id>`), a
  refusal is an `Error:` line; in line mode a reference switches and
  saves (the ordinary REPL's `apply_model_selection`), a bare `/model`
  prints the settings view. Ctrl+P and Shift+Ctrl+P are the ordinary
  `/scoped-models next` and `prev` (the available models in the
  `enabledModels` scope, saved), Shift+Tab cycles the thinking level
  (`Thinking level: <level>`, or the ordinary notice for a model without
  reasoning), Ctrl+L opens the selector, Ctrl+T and Ctrl+O fold thinking
  and tool output (Ctrl+T saves `hideThinkingBlock`). `/login` and
  `/logout` run the ordinary sign-in on the terminal (the editor
  suspended around it). `/settings` opens the ordinary dialog in the
  editor, whose model, sign-in and thinking actions are the ones above
  (prompt history, folds, theme, scoped models and the project trust
  default are the settings file's, as in the ordinary dialog), and prints
  the ordinary view in line mode. A command typed while a run executes
  runs after it (DE44s), so the switch takes the next run boundary.
- *Kept notices (decided).* `/reload`: the ordinary reload re-reads
  settings, resources, extensions, keybindings and models and rebinds the
  live session; the durable route binds its catalog, start and hooks at
  the open and only `/mcp` rebinds within a lifetime (DE44zh), so a
  reload would be a catalog and start rebinding at the next run boundary
  this slice does not prove equal. `/export`: the ordinary export writes
  the native tree (HTML or JSONL); a born-durable store has none, and the
  reverse export (DE41) needs a migrated store's seed. `!` lines: the
  ordinary loop appends the shell output as a user message that every
  later request carries; the durable store's `bashExecution` record (RPC
  `bash`) is display-only and no record kind carries a model message
  outside a run's admission (custom messages are placed at admission,
  DE44zf), so a durable `!` line would need one, with its context
  derivation, compaction placement, fork and reverse export. Each shows
  the ordinary route's notice naming them
  (`ORDINARY_COMMANDS_UNAVAILABLE`); a positional `!` line still refuses
  `commands` before any write. An extension shortcut shows its own notice.
- *Differences from the ordinary terminal (recorded, not handled).*
  1. Without a model the ordinary terminal starts on its offline fake
     model and answers a prompt with it; a durable session has no fake
     construction (DE44h decision), so the prompt waits for a model.
  2. A logout keeps the durable session's model (the next run fails at
     the provider until a sign-in or another model); the ordinary
     terminal falls back to its fake model. Before the store exists, a
     logout that resets the selection leaves no model.
  3. A model the ordinary resolver accepts that is no catalog row (a
     custom id), or the fake bootstrap a cycle reaches, is refused
     (`cannot run in a durable session`) and changes nothing.
  4. Hotkeys are not read while a run executes (the busy editor hands on
     only Enter, Alt+Enter, Alt+Up and commands, DE44s).
  5. `/name`, `/new` and `/resume` before the first prompt of a session
     without a model answer `NOT_STARTED`.
  6. The ordinary availability counts `--api-key` for every provider; the
     durable profile gives it to the starting provider only, so once
     the start chose that provider (with the ordinary availability) the
     terminal's provider state counts it for that provider alone
     (`provider_configured`): another provider without a stored login or
     environment key is unavailable in the resolver (the ordinary
     `<provider> is unavailable (auth-missing); selection unchanged.`),
     the selector, the cycle and the settings view and picker.
  7. A store the terminal opened read-only, or a migrated one whose
     imported history the product found unseedable at the open (DE41,
     `imported_refusal`), refuses every model and level change with its
     read-only reason before any write: an unseeded store's first write
     must be its seed.
  8. After `/resume` the selectors and the dialog read the replacement's
     model and level once it is bound; that read is display only, so a
     failed one keeps the previous display (a switch and the level cycle
     read the store's own configuration).
- *Limits (documented, not handled).*
  1. `/reload`, `/export` and `!` lines (above); `/thinking`,
     `/scoped-models` and the other built-ins keep the notice.
  2. Print, JSON and RPC keep their startup rule (the CLI's model or the
     settings' defaults, `provider` otherwise) and take it on a reopen
     too: a store switched in the terminal reopens there with
     `--native-provider`/`--native-model` naming its stored model, or in
     the terminal.
- *Tests* (`tests/durable/test_ordinary_configuration.py`, failing
  before the change: the first start refused `provider`, `/model`
  showed the notice): a first start without a provider on Memory and
  SQLite (connect notice, a prompt and two store commands answered, no
  request, no session file); `/login` and `/model` configuring it (the
  first prompt creates the store and runs on the chosen model, `-c`
  reopens on it without naming one, a new start takes the saved default);
  a `/model` switch between two prompts on Memory and SQLite (the next
  request is the new model's with the earlier exchange, a reopen keeps
  it); an unknown model changing nothing; `/settings` and a bare `/model`
  in line mode; `/reload`, `/export` and `!ls` named; in a real PTY
  Ctrl+P and Shift+Tab before prompt A, SIGKILL with A's request in
  flight, `-c` under `0` in a fresh PTY resuming A once and answering B:
  three requests, all on the switched model and level. Review round 1
  added five that fail without its repairs: `--api-key` without a model
  still refuses `provider`; the settings' `defaultProvider` is the
  start's provider; a model of a provider without credentials changes
  nothing; an `input` hook handling a prompt before a model keeps the
  session; a read-only store takes no model or level change. Review
  round 2 added six: an unseedable migration takes no change before its
  first prompt; an extension command before a model runs nothing (no busy
  input meets a queue without a store); after `/resume` the selectors and
  the dialog show the resumed store's level, which its next run takes;
  the recall keeps the typed line, not an `input` hook's rewrite; in a
  real PTY Ctrl+P passes over a scoped model of a provider without
  credentials. Review round 3 added five: `configure` on an unseedable
  migration refuses a model and a setting and the store stays reversible
  (`test_legacy_seed.py`); the settings view counts `--api-key` for its
  provider alone; a failed read after `/resume` keeps the resumed store;
  a prompt deferred past its run is recalled as typed; the switch to a
  provider without credentials has the ordinary unavailable message.
  Review round 4 added one: a saved default whose provider only
  `--api-key` makes available is still the start's model, ahead of a
  provider of the environment.
- *Review record.* Round 1 (GPT-6.2 Sol, high, against `main`): nine
  findings, all accepted and repaired. Critical: `--api-key` without a
  model handed the key to whichever model was chosen later (now refused
  `provider`); the settings' `defaultProvider`/`defaultModel` were
  skipped when no CLI model was named (now the ordinary order); a model
  or level change could commit to a store opened read-only (now
  refused, difference 7); an `input` hook handling a prompt before a
  model disconnected the session (now nothing is held). Warning: a
  provider without credentials passed the ordinary availability check
  (difference 6); the dialog showed the startup level after a reopen
  with a stored one (synced at the open); `hideThinkingBlock` and the
  prompt history were not applied (now loaded at start, each prompt
  recorded); a failed default save was dropped (its lines are shown).
  Round 2 (against round 1's recorded baseline): seven findings. Six
  accepted and repaired. Critical: a migrated store whose history cannot
  be seeded took a model or level change before its first prompt (the
  product now names the refusal at the open, `imported_refusal`, and the
  gate refuses on it). Warning: an extension command or a handling
  `input` hook before a model left the editor reading busy input for a
  store that does not exist (nothing runs now); the Ctrl+P cycle and the
  selector offered models of a provider the switch refuses (filtered by
  the same credential check); `/resume` kept the previous store's level
  in the selectors and the dialog (synced at the replacement); the recall
  stored an `input` hook's rewrite (now the typed line, no expansion);
  the release note did not name the `--api-key` refusal. Rejected: the
  shared prompt history file written back over another session's clear
  or append; the ordinary editor holds the same session-long
  `PromptHistoryStore` (`repl/wiring`), so the durable terminal is equal
  to it. Round 3: five findings, all accepted. Critical: the product's
  `configure` still let any caller (RPC `set_model`, the SDK) commit a
  model or a setting on an unseedable migration (now `imported_history`
  before any write; the route's start and callbacks still bind); the
  sync after `/resume` could fail after the replacement was published
  and skip the release (now after the release, display only). Warning:
  a prompt deferred past its run lost its recall when a hook passed it
  through (the typed line now travels with it); an exact reference and
  the `/settings` picker still used the unscoped availability (the
  provider state now counts `--api-key` for its provider alone, so the
  resolver, the selector, the cycle and the dialog agree, difference 6).
  Round 4: one Critical, accepted: the scoped availability also reached
  the startup selection, so a saved default of the key's provider fell
  back to a provider of the environment and that provider's profile got
  the key (now scoped only once the start chose its provider).
  Round 5 (against round 4's baseline): clean, no findings.

*DE44h blockers after DE44zk:*

1. A tool with `prepare_loadout` beside `tool_search` with tools to load
   or beside durable code mode, or an SDK caller's own (DE44zb limits 1–3;
   DE44zj owns them).
2. `/reload`, `/export` and `!` lines on the ordinary durable terminal
   and line mode keep their named notice (DE44zk limit 1, reasons
   above): each is named and never sent, nothing differs silently; the
   coordinator decides whether they still hold the switch.
3. The editor's `/model`, `/settings`, `/login` and `/logout`, the model
   and thinking hotkeys and a first start without a configured provider
   (DE44f limit 3, DE44w difference 3, the DE44d `provider` refusal of a
   new interactive session) are no longer blockers, nor is anything the
   lists after DE44zh and DE44zi name in item 3.

*DE44h blockers after DE44zj and DE44zk:*

1. No extension part and no tool part is a blocker any more (the list
   after DE44zi and DE44zj, item 1; DE44zj limits 1–3 refuse by name).
2. The editor's `/model`, `/settings`, `/login` and `/logout`, the model
   and thinking hotkeys and a first start without a configured provider
   are no longer blockers (DE44zk).
3. The built-ins the durable terminal and line mode still answer with
   the notice block the switch (coordinator decision 2026-12-13: as the
   default each would be an everyday regression against the ordinary
   terminal, and a named notice does not change that):
   - `!` and `!!` lines, also a positional one (the shell output as a
     model-visible user message needs a durable record kind with its
     context derivation, compaction placement, fork and reverse export);
     owner: DE44zl.
   - `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
     `/scoped-models`; owner: DE44zm.
   - `/reload`, `/export`, `/import` and `/share`; owner: DE44zn.

**DE44zn — `/export`, `/share`, `/import` and `/reload` on the ordinary
durable terminal.** The coordinator holds DE44h until the ordinary durable
terminal (editor and line mode under `PIPY_DURABLE_DEFAULT=1`) has no
everyday regression against the ordinary terminal; these four built-ins
still showed `ORDINARY_COMMANDS_UNAVAILABLE` (DE44zk limit 1, the list
after DE44zj and DE44zk, item 3).

*Status (2026-12-13): implemented; `/import` refuses by name, a reload
keeps the extensions and MCP servers by name.*
[Export, share, import and reload](../durable-tui.md#export-share-import-and-reload-de44zn)

- *Decision: a native tree in memory, the ordinary functions.* The
  commands (`durable_tui_transfer.Transfer`, classified by the ordinary
  `classify_coding_command`) build a `NativeSessionTree` backed by the
  store path and never written, and hand it to the ordinary
  `export_session` and `share_native_session_command`, so the file, its
  default name (`pipy-session-<store stem>.html`), the redaction, the
  backing-file refusal and every line are the ordinary ones. Not chosen: a
  second writer of the HTML payload or the JSONL lines.
- *Decision: which source.* A born-durable store (also a fork child)
  exports its committed projection: the records `get_messages` lists
  (DE44j) in that order, as `get_tree` lists them (DE44q), each a native
  `message` entry named `durable-<entry ID>` (the DE41 naming), a
  `ctx.append_entry` record a `custom` entry and a custom message a
  `custom_message` entry at their place, a child's copied rows first, the
  session name a final `session_info` entry. A migrated store exports the
  tree DE41's reverse migration would write (`legacy_export.export_store`,
  proven; before any write the frozen tree itself): the imported tree with
  its own records, branches, compaction and labels, then the new writes;
  it is what the ordinary export of the reversed tree writes, so it is the
  better source. When that export refuses (a compaction or a host document
  after the migration, an entry without a native form), the projection is
  exported with the imported branch first (`imported-<n>`).
- *Decision: `/import` refuses by name* (`IMPORT_REFUSED`). An imported
  JSONL is a native session (`import_native_session_jsonl` copies it into
  the bucket); a durable session takes one only through DE41's stage,
  validate and activate, whose interrupted states (a copied tree without
  a store, a staged store without a route) this terminal would have to
  recover, and the switch to the activated store would need the
  migration's catalog binding (`durable_migrate._stage`). The line names
  `PIPY_DURABLE_DEFAULT=0` for an import. Nothing is written.
- *Decision: `/reload` re-reads what the route composes from files and
  keeps the catalog.* `tui_durable.reloaded`: `settings.reload()` and its
  theme, the editor's `KeybindingsManager.reload()` (the durable editor
  now reads `keybindings.json` at the start as the ordinary editor does;
  it read none before), the resources a typed line resolves
  (`ordinary_resources`), the model list and sign-ins
  (`ProviderCatalogState.refresh`, the ordinary
  `refresh_provider_after_reload`'s refresh), and the start composed over
  them for the session's current profile (`start_composer`: the system
  prompt with the context files and skills, the tool budget), stored with
  the product's `configure` (one commit, taken by the next run, as DE44m
  stores a start); the binding takes the new start (a transition stores
  it) and resolver. The ordinary lines follow
  (`pipy: reloaded settings, keybindings, and resources.`) and
  `RELOAD_KEPT`: the extensions and MCP servers stay the ones bound at
  the start. Not chosen: a new catalog per reload (activating the
  extensions again, starting the MCP servers again, their lifecycle
  events and the follower of each product session rebound to it); the
  ordinary reload does that in a candidate generation swapped under its
  publication gate, which this slice does not prove equal. A reload typed
  during a run runs after it (DE44s); before a model it composes nothing
  and writes nothing (DE44zk). A SIGKILL after a reload reopens with the
  start composed from the files again (as the ordinary start), and a run
  admitted after the reload resumes on the stored one.
- *Differences from the ordinary terminal (recorded, not handled).*
  1. Durable entries record no wall-clock time (Pi durable neither): every
     projected record and the header carry the export's time.
  2. A durable store records no compaction summary entry in its view, no
     model or thinking-level change entry and no label: the projection
     exports the messages (the compacted ones included), not those
     entries; a migrated store's imported tree keeps its own.
  3. A `bash` record of RPC `bash` has no native form and is left out.
  4. The session name is the last record (the store keeps the name, not
     when it was given).
  5. A migrated store's JSONL export is refused with the DE41 fence's
     line (`native session was migrated to a durable store and is
     read-only`: a native file with the migrated identity is not published
     while the route selects the store), checked on the store before the
     export; its HTML export and `/share` work.
  6. A reload keeps the session's model when the reloaded list no longer
     has it (the ordinary reload rebinds to a fallback); a durable store's
     model is bound and stored. It does not save the implicit project
     trust the ordinary reload saves once, and the durable editor's
     autocomplete and image settings are not refreshed (it does not take
     them at the start either).
  7. Besides the session file, `/export` refuses every destination in the
     store's directory (the directory the writer reaches, by file
     identity) and an existing file that is the store or one of its SQLite
     and ownership sidecars (`-wal`, `-shm`, `-journal`, `.lock`,
     `-wal-shm`), with the ordinary line: a sidecar may not exist yet, and
     a file system may match its name in spellings a comparison of names
     cannot know. The ordinary export may write into its session
     directory; the durable one may not write into the sessions bucket.
- *Limits (documented, not handled).*
  1. `/import` (above).
  2. A reload does not reload extensions and MCP servers (above,
     `RELOAD_KEPT`); `/mcp reconnect` reconnects a server (DE44zh).
- *Tests* (`tests/durable/test_ordinary_transfer.py`, 12 of 13 failing
  before the change; the deferral case documents DE44s): a JSONL export
  after two prompts on Memory and SQLite (the ordinary JSONL shape, the
  strict reader, the ordinary export of the same messages equal but for
  IDs and times); the HTML page under the ordinary name with the system
  prompt (Memory: the ordinary refusal); nothing yet, a reopened store and
  the store's own path refused; a migrated store's page equal to the
  ordinary page of its reversed tree but for the new records' times, its
  JSONL refused on the store with the DE41 fence's line; a refused reverse export falling back to
  the projection; `/share` without a token and with one (the export's
  page, the ordinary file name and lines; Memory refused); `/import`
  named, nothing written; `/reload` on Memory and SQLite (a changed
  `AGENTS.md` and a new skill: unknown and the old rules before, the
  skill and the new rules after, a reopen on them); a reload before a
  model writing nothing; a reload typed during a run deferred; in a real
  PTY (line mode) `/reload` after an `AGENTS.md` change, SIGKILL with
  prompt B's request in flight, `-c` resuming B once and answering C, all
  three on the new rules. `test_ordinary_configuration` now expects only
  the `!` line's notice.

- *Review record.* Round 1 (GPT-6.2 Sol, high, against the batch
  commit): five findings, all accepted and repaired, each with a test that
  fails without the repair where it is a behaviour. Critical: an export to
  the store's `-wal` (or another SQLite or ownership sidecar) passed the
  ordinary backing-file check, which only knows the session file (now
  refused with the ordinary line before any read); the projection fallback
  of a migrated store named the conversation number instead of the
  migrated identity (now `legacy_import`, so its JSONL meets the DE41
  fence too). Warning: the new module was missing from the fixture
  manifests' runtime closure (added, rehashed); `/reload` kept the start's
  theme because the startup helper does not override `PIPY_THEME` (now the
  ordinary reload's rule: the settings' theme wins, and a settings scope
  that did not load is named); the page's system prompt was the binding's
  start, not the store's (now read with the tree: the header's template,
  or the start pending on an unseeded import).
  Round 2 (against round 1's recorded baseline): three findings, all
  accepted and repaired with tests that fail without them. Critical: the
  sidecar check compared resolved names, so another case of the name (one
  file on a case-insensitive file system) passed (now compared
  case-folded and by file identity); a migrated store's JSONL refusal
  depended on the DE41 fence looking up the file's ID, which the export's
  redaction can change (now refused on the store before the export, with
  the fence's line). Warning: the page kept the start that waited for the
  seed after the import was seeded (now only while unseeded).
  Round 3: two findings, both accepted. Critical: a sidecar that does not
  exist yet, named under another Unicode spelling of the store's
  directory, passed the check and an HTML export could create the
  store's `-journal` (now, simpler: the destination's directory compared
  by file identity with the store's and its name normalized and
  case-folded against the store's names, plus file identity for an
  existing one; test fails without it). Warning: the release note, the
  user doc and this test summary still credited the export's guard for
  the migrated JSONL refusal (reworded).
  Round 4 (simplified design, against round 3's baseline): one Critical,
  accepted, a regression of round 3's repair: a destination through a
  directory the writer would create and `..` back into the store's
  directory passed both identity checks (now the destination is resolved
  first, as the writer reaches it; test fails without it).
  Round 5 (the last): two findings. Critical, accepted: a case-insensitive
  HFS+ volume ignores characters the name comparison keeps, so an absent
  sidecar could still be named past it (repaired after the last round
  with a regression test that fails without it, by the simplest total
  rule: no destination in the store's directory at all, difference 7).
  Warning, resolved by the same rule: resolving the whole path followed
  a final link, which `os.replace` replaces itself (now only the parent
  is resolved; the name stays).

*DE44h blockers after DE44zN:*

1. No extension part and no tool part is a blocker (the list after DE44zj
   and DE44zk, item 1).
2. The editor's `/model`, `/settings`, `/login` and `/logout`, the model
   and thinking hotkeys and a first start without a configured provider
   are no longer blockers (DE44zk).
3. The built-ins the durable terminal and line mode still answer with a
   notice or a refusal:
   - `!` and `!!` lines, also a positional one; owner: DE44zl.
   - `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
     `/scoped-models`; owner: DE44zm.
   - `/import` refuses by name (DE44zn limit 1): an import under the
     durable policy is a DE41 migration; the coordinator decides whether
     it holds the switch (a rare command; `PIPY_DURABLE_DEFAULT=0`
     imports).
   - `/reload` keeps the extensions and MCP servers by name (DE44zn
     limit 2); the coordinator decides whether that holds the switch.
4. `/export`, `/share` and `/reload` (settings, keybindings, resources,
   models and the start) are no longer blockers (DE44zn), with the
   recorded differences 1–7.

**DE44zm — `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
`/scoped-models` on the ordinary durable terminal.** Lift the second entry
of item 3 of the list after DE44zj and DE44zk: these built-ins showed
`ORDINARY_COMMANDS_UNAVAILABLE` on the ordinary durable terminal and its
line mode, where the ordinary editor and line REPL run them
(`ProviderConfigurationCommandEffects`, the session commands' `/session`).

*Status (2026-12-13): implemented.*
[Copy, session, hotkeys, changelog, thinking and scoped models](../durable-tui.md#copy-session-hotkeys-changelog-thinking-and-scoped-models-de44zm)

- *Decision: one module beside DE44zk's.* `durable_tui_builtins.Builtins`
  runs the six commands after DE44zk's `Configuration` in the terminal's
  own-line dispatch (built-ins before resources, as the ordinary
  dispatch), on the ordinary route only (where the DE44zk provider state
  exists); `pipy durable tui` keeps `COMMANDS_UNAVAILABLE`. The commands
  without an argument (`/copy`, `/session`, `/hotkeys`, `/changelog`,
  the ordinary `NONE` contract) match only the exact literal; a line with
  an argument is no built-in there either and is handled as any other
  unknown line (the notice). The text is the ordinary one in both
  surfaces (notices in the editor, stderr lines in line mode, sanitized
  per line as the ordinary line REPL's `emit_diagnostic`; `/hotkeys` and
  `/changelog` too, which the ordinary one prints unsanitized: only
  control characters differ).
- *`/hotkeys`.* The ordinary `render_hotkeys` over the ordinary
  `KeybindingsManager.create()` (the user's `keybindings.json`). The
  editor is given the same manager (`TerminalUi.keybindings_manager`, as
  `repl/wiring` passes it), so the user-bindable keys it reads (external
  editor, the selectors' save keys, the MCP view's copy key) are the ones
  shown; before, the durable editor read only the defaults.
- *`/changelog`.* The ordinary `render_changelog(read_changelog_entries())`.
- *`/copy`.* The ordinary `copy_last_answer` (its messages, its clipboard
  path `copy_to_clipboard`) over the last non-empty assistant answer of
  the settled committed projection, after a migrated store's imported
  branch. Before the store exists there is no answer (the ordinary
  "nothing to copy yet").
- *`/session`.* The ordinary `format_session_info` over the store
  (`session_text`): the header's name, the session file (`In-memory` on
  Memory) and the ordinary route's session ID
  (`ordinary_session_transition.target`); a migrated store's staged native
  tree (`legacy_seed._imported_tree`) as the ordinary `/session` reads that
  file (every entry and branch, its name), a child's copied rows, then the
  committed messages as the ordinary tree's message entries
  (a custom message a run took as its input is the ordinary tree's custom
  message entry and is not counted), each stored answer's usage (the
  ordinary `getSessionStats` sums assistant usage, so the `pi.usage`
  ledger, which also holds compaction summaries' and retried attempts'
  spend, is not what it shows), the cost by `provider/model`, and the
  re-billed cache with a context reset at each `pi.compaction` entry,
  placed before the first message committed after it
  (`session_entries`); the selected model is the store's configured one,
  the cache-read rate the DE44zk provider state's price.
- *`/thinking`.* As the ordinary editor: `<level>` (case-insensitive, of
  the model's levels) sets it for the session (`Thinking level: <level>`),
  an unknown one is an `Error:` line naming the levels, a bare one opens
  the ordinary selector (its save key also saves `defaultThinkingLevel`:
  `Default thinking level: <level>`) or prints the level in line mode.
  The change is the RPC `set_thinking_level` switch behind DE44zk's gate:
  a store opened read-only or an unseedable migration refuses before any
  write (`thinking level unchanged (<reason>)`), a level the model's
  clamp does not keep is `unsupported thinking level`, the current level
  writes nothing, otherwise one `configure(thinking=...)` commit,
  effective from the next run and stored; before the store exists it is
  the level its first prompt opens with.
- *`/scoped-models`.* As the ordinary one over the DE44zk provider state:
  a bare one opens the ordinary scope overlay in the editor (prints the
  patterns and the cycle set in line mode), `clear` and new patterns
  write the ordinary settings' `enabledModels`, `next` and `prev` are
  DE44zk's model cycle (Ctrl+P and Shift+Ctrl+P: the durable model switch,
  saved as the default), its message sanitized in line mode.
- *Differences from the ordinary terminal (recorded, not handled).*
  1. `/session` before the store exists (a first start without a model)
     answers `NOT_STARTED`, as DE44zk's store commands; the ordinary one
     shows an empty session's block.
  2. A Memory store (`--no-session`) has no ordinary session ID; `/session`
     shows its conversation ID, as RPC `get_state` and `get_session_stats`
     do.
  3. A migrated store whose staged tree cannot be read (damaged) has no
     native entries for `/session` (it counts what the store committed),
     and one whose history cannot be seeded has no imported context for
     `/copy` (`imported_history` is empty); the ordinary terminal reads
     the native file.
  4. A compaction's reset of the re-billed cache is placed by entry order
     (the projection does not list compactions).
  5. A store whose committed history the view cannot show (`VIEW_REFUSED`)
     answers `/copy` and `/session` with that notice: rows it cannot show
     are rows these commands cannot read.
  6. While a run executes a typed command runs after it (DE44s), so
     `/copy` and `/session` read the store once the run ended.
- *Limits (documented, not handled).*
  1. `pipy durable tui --store` keeps `COMMANDS_UNAVAILABLE` for these
     commands (it has no ordinary provider state or settings).
  2. `!` lines (DE44zl) and `/reload`, `/export`, `/import` and `/share`
     (DE44zn) keep the notice; `ORDINARY_COMMANDS_UNAVAILABLE` names the
     DE44zm commands as available, and the coordinator merges the text
     with theirs.
  3. A `!` line's record, once DE44zl stores one, is not a message in the
     committed projection unless that slice makes it one; `/session`
     counts what the projection lists.
- *Tests* (`tests/durable/test_ordinary_builtins.py`, failing before the
  change: every command showed the notice): `/hotkeys` (a
  `keybindings.json` override shown) and `/changelog` print the ordinary
  text; `/hotkeys x` and `/session x` keep the notice; `/copy` before an
  answer, after two prompts and after a reopen, on Memory and SQLite, and
  before a model; `/session` on Memory and SQLite (file, ID, counts,
  tokens), after a reopen with `/name`, and before a model; the re-billed
  cache reset at a compaction (`session_entries`); `/thinking HIGH`,
  `bogus` and bare on Memory and SQLite, kept by a reopen; `/thinking`
  before a model after `/login` and `/model` (the first store opens with
  it); a read-only store refusing the level before any write;
  `/scoped-models` set, listed, `next`, `clear`, a reopen on the switched
  model; in a real PTY `/scoped-models next` and `/thinking low` before
  prompt A, SIGKILL with A's request in flight, `-c` under `0` in a fresh
  PTY resuming A once, B answered and `/session` counting both exchanges
  once: three requests, all on the switched model and level. Review
  round 1 added two that fail without its repairs: line mode sanitizes a
  stored scope pattern and a typed level; a migrated session's
  `/session` equals the ordinary block over its native file (name,
  counts, tokens; only `File:` differs) and adds the store's own exchange.
- *Review record.* Round 1 (GPT-6.2 Sol, high, against b21035ce): four
  findings. Accepted and repaired: Critical, line mode printed stored
  names and settings values verbatim (now sanitized as the ordinary
  `emit_diagnostic`); Critical, a migrated store's `/session` counted the
  flattened provider context (`imported_history`: compacted messages
  dropped, summaries as user messages) instead of the native tree (now
  the staged tree); Warning, a migrated store's native name was not shown
  (now the tree's name). Disputed: the editor dispatches Ctrl+P, Shift+Tab,
  Ctrl+O and Ctrl+T on fixed keys while `/hotkeys` shows a
  `keybindings.json` override of them; the ordinary editor shares that
  `input_editor` dispatch and renders `/hotkeys` from the same manager,
  so the durable terminal is equal to it (the test now overrides a key
  the editor reads, `app.editor.external`). Round 2 (against round 1's
  baseline): three findings, all accepted and repaired, each with a test
  that fails without it. Critical: `/scoped-models next`/`prev` printed
  DE44zk's cycle message unsanitized (the cycle now runs here through
  `Configuration.switch`, its message sanitized); Critical: `/hotkeys`
  printed `keybindings.json` values unsanitized (now sanitized, also
  `/changelog`); Warning: a migrated store whose staged tree cannot be
  read fell back to the flattened model context (now only the store's
  own messages; a child keeps its copied rows). Round 3 (against round
  2's baseline): one Critical, accepted and repaired with a test that
  fails without it: DE44zk's line-mode lines (`/settings`, a bare
  `/model`, the `/model <ref>` result) echoed stored scope patterns and
  references unsanitized; `Configuration._notice` now sanitizes line mode
  as `emit_diagnostic` (the ordinary `/settings` view prints them
  unsanitized; only control characters differ). Round 4 (against round
  3's baseline): clean, no findings.

*DE44h blockers after DE44zm:*

1. No extension part and no tool part is a blocker any more (the list
   after DE44zi and DE44zj, item 1; DE44zj limits 1–3 refuse by name).
2. The editor's `/model`, `/settings`, `/login` and `/logout`, the model
   and thinking hotkeys and a first start without a configured provider
   are no longer blockers (DE44zk).
3. `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
   `/scoped-models` are no longer blockers (DE44zm; its differences 1–6
   are recorded, each named, none silent).
4. The built-ins the durable terminal and line mode still answer with
   the notice block the switch (coordinator decision 2026-12-13):
   - `!` and `!!` lines, also a positional one; owner: DE44zl.
   - `/reload`, `/export`, `/import` and `/share`; owner: DE44zn.

*DE44h blockers after DE44zn and DE44zm:*

1. `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
   `/scoped-models` (DE44zm) and `/export`, `/share` and `/reload`
   (DE44zn) are no longer blockers. `/import` refused by name and
   `/reload` keeping the bound extensions and MCP servers (DE44zn
   decisions; `/mcp` rebinds MCP) ship as documented limits (coordinator
   decision 2026-12-13: neither is an everyday command).
2. `!` and `!!` lines, also a positional one, still block the switch;
   owner: DE44zl.


**DE44zl — `!` and `!!` lines on the ordinary durable terminal.** Lift the
DE44h blocker "`!` and `!!` lines" (the list after DE44zj and DE44zk, item
3): a durable record kind for a shell line's result that becomes a
model-visible user message for every later request (`!`) or is shown and
kept out of the context (`!!`), with its context derivation, compaction
placement, fork, clone and reverse export; the lines in the editor and
the line mode, also a positional one, run as the ordinary editor runs
them and committed before shown; SIGKILL during the command or before the
commit without a duplicate or half-visible record; RPC `bash` unchanged
unless the ordinary RPC records into context.

*Status (2026-12-13): implemented.*
[Shell lines](../durable-tui.md#shell-lines-de44zl)
Code: `native/local_shell_record.py` (the record: `shell_line_entry`,
`shell_line_record`, `execution_fields`), `durable_tui_shell.py` (the
line: hooks, run, live output, commit), `DurableProductSession.record_shell`
(`durable_product_api.py`), the completed projection
(`completed_values`: a display, never a run's message), the first-input
structure check (`product_binding._shell_or_seed`), fork points
(`session_children.fork_points`), the reverse export (`legacy_export`),
`OrdinaryHooks.user_bash`, RPC `get_messages`/`get_tree`
(`durable_rpc.display_message`), the line-mode display (`durable_line`)
and the positional line (`tui_durable._refuse_initial`). The context
derivation, `generation*.py` and the compaction are unchanged.

- *Decision: a new record kind for `!`, the existing one for `!!`.* A `!`
  line is an entry of kind `pipy.bash-execution` whose `model` is the one
  `AgentUserMessage` the ordinary loop appends (`format_local_shell_record`,
  Pi `bashExecutionToText`) and whose `data` are the `bashExecution`
  fields (`command`, `output`, `exitCode`, `cancelled`, `truncated`, and
  `fullOutputPath` when the output was cut). The context derivation sends
  any entry's `model`, so every later request carries it with no
  conversion (as `pipy.custom-message`, DE44zf). Not chosen: extending the
  `bashExecution` record. That kind is the host's own (no `pi.`/`pipy.`
  prefix), written through `commit()`'s `append_entry`, whose contract is
  a display-only entry; letting it carry a model message would let any
  host commit write model context and would change what every reader of
  an older store's RPC `bash` record assumes. A reader checks the record
  strictly: its model must be exactly the message its fields make
  (`shell_line_record`), so a projection never shows one thing and sends
  another. A `!!` line is the display-only `bashExecution` record RPC
  `bash` writes (Pi stores both as one `bashExecution` message with
  `excludeFromContext`; here the kind says it), now with the optional
  `fullOutputPath`.
- *Placement: between runs, committed before shown.* `record_shell` is
  idle only (`busy` while a run, a resume or a compaction is live, from a
  `compact()` call to its result and also a conversation compaction not
  driven yet, nothing written; checked at the call and in the commit), as Pi's `recordBashResult` appends outside streaming and
  defers the record until the run ends. A line typed while a run executes
  already runs after it (DE44s), so the command, too, runs then. The
  record may precede the first input (the first-input structure check
  takes it, as a public reset with its handoff); each run derives its
  history from the entries, so the first run's request carries it. On a
  migrated store not yet seeded (DE41) the record's commit writes the seed
  first (with the ordinary start configured before it, DE44m), as the
  first admission does: an unseeded store's first write must be its seed,
  so the store stays reversible. A store whose imported history cannot be
  seeded refuses (`imported_history`) before the command runs.
- *Display.* The completed projection shows a `!` record as a display at
  its place (its fields), never as a run's user message: it starts no run
  and no JSON or RPC event (the ordinary `append_agent_message` emits
  none either). The editor and a reopen draw it as the ordinary rows
  (`$ command`, output, `(exit N)`, `(cancelled)`, `Output truncated.
  Full output: …`); while the command runs its output streams into the
  editor's live region only. Line mode prints `$ command` and streams the
  output on stderr as the ordinary line mode, and the committed record
  then prints only its status lines. RPC `get_messages`, `get_tree` and
  `get_entries` list a `!` record as the user message the ordinary tree
  lists for it, a `!!` record as Pi's `bashExecution` message.
- *Compaction.* Pi's `isCutPointMessage` and `isTurnStartMessage` take a
  `bashExecution` message: a summary may keep the history from a `!`
  record on, so `select_cut` treats it as any user entry (unlike an
  extension's next-turn note, which stays with its prompt, DE44zf). The
  summary request carries it as the user message it is.
- *Fork, clone, tree.* An in-store fork's context at an entry includes
  the records before it (the derivation), and its inherited history draws
  them as shell rows (they are displays). Pi forks at user messages only,
  so neither the editor's fork selector (it lists the projection's user
  messages) nor `fork_points` (the ordinary outer `/fork`) offers a
  record. An ordinary outer clone or fork copies the context messages, so
  the child sends the record as the parent does (limit 1). `/tree` lists
  conversations, not entries: unchanged.
- *Reverse export (DE41).* A `!` record exports as the native user
  message the ordinary loop writes, so the ordinary loop on the exported
  tree sends the same request (the export's proof) and its restored
  history parses it back into shell rows; a display-only `bashExecution`
  record (a `!!` line, an RPC `bash`) exports nothing, as the ordinary
  loop records neither (before, an RPC `bash` record made the store
  unexportable, `UNREPRESENTABLE`).
- *Running the line.* As `repl/local_shell.py`: an empty command shows
  the ordinary diagnostic; the `user_bash` hooks run first (they may
  block, rewrite, flip `!`/`!!` or answer with a result; the durable
  route's hook context, no UI, as its other hooks, DE44v); then
  `run_local_command` in the workspace (the same shell, environment,
  process group, sanitizing and 2000-line/50 KB truncation with a temp
  file). In the editor Escape or Ctrl+C kills the process group (no
  deadline); in line mode Ctrl+C does, under the ordinary no-terminal
  deadline (600 s, recorded as cancelled). A command that did not start
  (also one whose process creation raised, such as a hook's command with a
  NUL) shows the ordinary error rows and records nothing; only a real
  cancellation records `(cancelled)`. On a migrated store whose imported
  history cannot be seeded (known at the open) the line shows the
  read-only notice and runs nothing. The record committed is the draft as
  checked (a copy). A positional `!` line
  runs as the first typed line (it refused `commands` before any write).
- *SIGKILL (decided).* The record commits in one transaction, so a reopen
  shows and sends it either once or not at all. Killed while the command
  runs or between its end and the commit: no record, nothing drawn on a
  reopen and nothing sent; the command may have had its effects (its
  process group is a session of its own, as in the ordinary terminal and
  Pi, and outlives the terminal), as an ordinary process killed then has
  appended nothing to its tree. Killed after the commit: the record is
  shown by every reopen once and sent once by every later request.
- *RPC `bash` (decided, item 4).* The ordinary RPC `bash` answers and
  records nothing in the conversation (`automation/rpc._cmd_bash`), so the
  durable RPC keeps its display-only record; Pi's RPC records into context
  (its `executeBash`), which pipy's ordinary RPC does not.
- *Differences from the ordinary terminal (recorded, not handled).*
  1. A `/` or `!` line submitted while a run executes interrupts the run
     in the ordinary editor and runs at once; here it runs after the run
     (DE44s; Pi defers the record to the run's end too).
  2. While the command runs the ordinary editor takes a typed `/` or `!`
     line and interrupts the command for it; here only Escape and Ctrl+C
     are read.
  3. The ordinary loop keeps a `!!` line out of its tree; here it is
     stored display-only (as Pi stores it), so a reopen draws it and RPC
     `get_messages` lists it as Pi's `bashExecution` (without
     `excludeFromContext`).
  4. Before a session without a model has its store (DE44zk) the line
     answers `NOT_STARTED` and does not run (the ordinary terminal runs it
     beside its offline fake model).
  5. A refused commit (`busy`, `closed`, `imported_history`) draws the
     result locally with `Error: the shell command ran, but its result was
     not recorded (<code>); the model does not see it.`
  6. Line mode cancels the command on Ctrl+C; the ordinary line mode has
     only its deadline.
- *Limits (documented, not handled).*
  1. An ordinary outer `/clone` or `/fork` child (and a startup `--fork`
     from a durable store) copies a `!` record as a plain user-message row
     (`pipy.child.message`): it sends the same request, but the child's
     terminal draws it as a prompt holding the ordinary `Ran …` text
     rather than the shell rows (the ordinary child's restored history parses the text).
  2. `pipy durable tui --store` (explicit) keeps its notice for shell
     lines.
- *Tests* (`tests/durable/test_ordinary_shell_lines.py`, 17, sixteen fail
  on the base commit: the line showed the notice, the positional line
  refused `commands`; the seventeenth was added after that run and needs a
  stored record): line mode on SQLite and Memory, `!ls` shown and its
  ordinary record (`run_local_shell_shortcut`'s text) sent before the
  prompt, a `-c` reopen sending it once more and printing no history, two
  independent reopens showing one record; `!!` shown, stored display-only
  and never sent (also after a reopen); `!exit 3` with `(exit 3)` and the
  ordinary text, empty `!` and `!!` with the ordinary diagnostic; a
  positional `!echo first`; a line before a model running nothing; RPC
  `get_messages` listing the user message and the `bashExecution`; a
  `/clone` sending the record; malformed drafts (a forged output, a
  partial `bashExecution`, a `pi.user` kind, a head) refused
  `invalid_request` with nothing written; `fork_points` leaving the
  record out; `select_cut` cutting at the record; a migrated store whose
  first write is a `!` record (seeded in its commit) sending the imported
  branch, the record and the prompt, reverse-exporting the user message
  (the `!!` record nothing) and the ordinary loop on the exported tree
  sending the same request; SIGKILL in a child process while the command
  streams, between its end and the commit, and right after the commit
  (`sqlite._after_commit`), each reopened by `-c`: no record and none sent,
  or one shown and sent once; in a real PTY, `!echo` drawn from its
  record, Escape cancelling `!sleep 30` (`(cancelled)`), and the next
  prompt's request carrying both records as the ordinary loop records
  them. Updated: `test_ordinary_configuration.py` (`!ls` runs),
  `test_ordinary_line.py::test_line_commands`,
  `test_ordinary_tui.py::test_unbound_options_refuse_by_name_before_any_file`
  (no positional `!` refusal).
- *Review record.* Round 1 (Codex `gpt-6.2-sol` high, baseline the
  slice's base): 3 Critical, 4 Warning, all accepted and fixed with
  regression tests (`test_ordinary_shell_lines.py`, review round 1): the
  draft committed as checked (a deep copy); no command on a store whose
  imported history cannot be seeded; a worker error is a command that did
  not start, not a cancellation; `busy` at the call during a resume and
  in the commit during an undriven compaction; `get_session_stats` counts
  a `!` record as a user message; the line-mode overview and the RPC
  `get_messages` row. Round 2 (re-review of that delta): 1 Critical, 1
  Warning, both accepted and fixed with regression tests (review round
  2): a record's model is compared as JSON text (Python equality took a
  codec version `1.0` or `True` for `1`, which the decoder refuses at the
  next run), and `record_shell` answers `busy` during a compaction's
  catalog rebind instead of writing after the summary. Round 3: 2
  Warning, both accepted and fixed with regression tests (review round
  3): `busy` at the call from a compaction's call to its result (the
  product's `_compaction_work`, which also covers round 2's rebind, so
  the drive counter is unchanged again), and a stored model nested past
  the recursion limit is a malformed record (`ValueError`, not
  `RecursionError` on Python 3.11). Round 4 (re-review of that delta):
  no findings, converged. Verdict: CLEAN (Codex `gpt-6.2-sol` high,
  round 4).

*DE44h blockers after DE44zL:*

1. No extension part and no tool part is a blocker any more (the list
   after DE44zi and DE44zj, item 1; DE44zj limits 1–3 refuse by name).
2. The editor's `/model`, `/settings`, `/login` and `/logout`, the model
   and thinking hotkeys and a first start without a configured provider
   are no longer blockers (DE44zk).
3. `!` and `!!` lines, also a positional one, are no longer blockers
   (DE44zl): they run, their result is stored and the model sees a `!`
   line's as in the ordinary loop. Its differences 1–6 and limits 1–2 are
   recorded; limit 1 is display only (the request is the ordinary one).
4. The built-ins the durable terminal and line mode still answer with
   the notice block the switch (coordinator decision 2026-12-13: as the
   default each would be an everyday regression against the ordinary
   terminal, and a named notice does not change that):
   - `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
     `/scoped-models`; owner: DE44zm.
   - `/reload`, `/export`, `/import` and `/share`; owner: DE44zn.

*DE44h blockers after DE44zn, DE44zm and DE44zl:*

None. `!` and `!!` lines (DE44zl) were the last item of the list after
DE44zn and DE44zm; what the slices since DE44zj leave refused or
different is named and recorded in their limits, and the coordinator
accepted each as a documented limit (2026-12-13). DE44h integrates the
prepared switch next.
