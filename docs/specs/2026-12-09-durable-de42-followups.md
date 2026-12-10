# DE42u — the durable TUI's "Not yet" items

Target: the opt-in `pipy durable tui` ([durable TUI](../durable-tui.md),
`durable_tui.py`, `native/ui/durable_transcript.py`) against Pi coding
agent 1.5.0 (`f9a26365568127461c47a07a37dcb42c140a3ac5`): interactive mode
`/fork`, `/clone`, `/tree`, `!`/`!!`, the session selector and
`renderSessionItems` (restored history). Plan row
[DE42 / DE41](2026-10-19-durable-execution-plan.md#milestone-d-native-adoption-migration-and-final-parity-gate)
(evidence row DE42 stays IN_PROGRESS); work order
[DE42 order 7](2026-12-01-durable-tui-path.md#separately-deliverable-work).
The TUI stays opt-in: plain `pipy` and the other durable modes do not
change in any slice below (DE44 switches defaults).

Paths below are relative to `src/pipy_harness/`.

## Where each "Not yet" item stands (2026-12-09)

The table states the TUI as this spec found it; where a slice has landed
since, its row says so (today: DE42u1–u2 and the Escape abort).

| Item | Capability on this stack | Verdict |
| --- | --- | --- |
| Abort while a run executes | Since DE43c4 `DurableProductSession.abort()` (also the sync SDK and RPC `abort`) marks the conversation's live work, withdraws its queued inputs and returns once the run ended `aborted`. Before 2026-12-10 the TUI's Escape showed a notice. | **Done** (2026-12-10): Escape calls the product `abort()` ([Escape aborts](#escape-aborts-2026-12-10)). |
| Running an authorized retry | `resume(DurableRunSelection(task, resolution_nonce))` exists (DE19c) and is what headless `resume --task --resolution-nonce` calls. The TUI only lacks a way to take the nonce. | **Doable**: DE42u4. |
| Subagent calls | The running row names the child (DE42t). The product's host agent does not install the `subagent` extension and a child under the product's recovery catalog faults at prepare (DE31e decision 53). | **Waits** for subagents in the product (a catalog for children, DE31e decision 53 / DE31f). |
| Steering and follow-up input | `steer`/`follow_up` refuse (`UnsupportedDurableCapability`); busy product admission over the DE19 inbox is DE43c's open row; `reset` and `fork` refuse `busy` too (DE30f decisions 22, 24). | **Waits** for busy product admission (DE43c). |
| Tree and fork | DE30f: `fork(entry_id)`, `clone()`, `tree()`, `children()`, `reset()`, `handoff()` on the product session and both SDKs (`durable_product_api.py`, `native/durable/product_forks.py`, `conversation_tree.py`). The completed view of a fork is inherited plus own (DE30f decision 27), but `CommittedEventProjection.apply` refuses a snapshot with inherited messages (`native/durable/event_projection.py`), so before DE42u1 a forked store showed the "cannot show" notice and took no input in the TUI (RPC still refuses a snapshot with inherited messages, DE43). Since DE42u1 the TUI paints a fork (inherited history as restored rows, then its own) and takes input on it. Switching to another existing conversation of the store has no product call (a fork always creates a child). | **Done**: DE42u1 (fork, clone, forked-store view). **Done**: DE42u2 (`/tree` listing and the Pi fork selector). **Waits**: `/tree` branch switching (a product rebind to an existing conversation). |
| Session picker | Stores open by exact path; there is no catalog of durable stores. | **Done** for plain `pipy -r` under the durable policy (DE44f: one picker over both kinds through DE44a discovery); `pipy durable tui` keeps exact paths. |
| Slash commands | `/compact` (DE29h) and `/quit`/`/exit` work. `/fork`, `/clone`, `/tree` follow from DE30f (above). `/session` and `/copy` need only reads the product already has (`inspect`, `observe_completed`). `/model`, `/thinking`, `/settings`, `/scoped-models` and the model/thinking hotkeys need a durable configuration document (DE18 policy, the RPC "busy controls" table). `/new`, `/resume`, `/name`, `/import`, `/export`, `/share` need the store catalog. `/login`, `/logout`, `/trust`, `/reload`, `/mcp` act on the host, not the store. | **Done**: DE42u1 (`/fork`, `/clone`). **Done**: DE42u2 (`/tree`, the fork selector). **Doable**: DE42u6 (`/session`, `/copy`, `/hotkeys`). **Waits**: the rest, each on the named capability. |
| `!` shell lines | DE43f: the RPC `bash` runs a command through `run_command` with the workspace `CommandPolicy` and records a display-only `bashExecution` entry in one host commit (`product.commit`, DE43e); the TUI already draws such a record as a restored `!` row. | **Doable**: DE42u3. Model-visible `!` (Pi sends it as text) waits for a durable model-visible write and busy admission, as in RPC. |
| Streamed answer partials | The Session holds generation partials as deferred commits and publishes them to document observers and task document watches (DE26, DE28a–b). The product session exposes neither (only `observe_completed`, which reads committed entries), and RPC has no `message_update` either. | **Doable** with a product read: DE42u7 (a product watch of the running generation's held partial, shared with RPC). |
| Imported history of a migrated store | DE41 seeding builds the imported branch as canonical messages (`pipy.legacy.context`, `docs/durable-legacy-migration.md` step 1) and appends it at the first admission; the completed view projects nothing for it. | **Done** (2026-12-10, in DE44f): `imported_history()` and the painter ([DE44f](2026-12-09-durable-de44-slices.md)). |

`Elapsed` on a running `bash` row keeps waiting for a start time in the
stored progress (DE42t decision 6); Linux PTY runs of the DE42 cases are
the coordinator's gate, not a slice.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE42u1 | A forked store in the TUI: the transcript feed paints a fork's inherited history (the ancestors' messages and displays through the fork entry) once as restored history, the fork's own facts through the unchanged event projection; `/clone` and bare `/fork` fork at the newest visible entry, `/fork <entry-id>` at that entry; the TUI then rebinds its transcript to the fork (stop the watch, clear the conversation rows, paint the fork's view from a new watch). The read-only viewer paints forks through the same feed. | DE30f | Implemented |
| DE42u2 | `/tree`: a read-only listing of the bound conversation's path (root first, each fork entry) and its fork children with their active range (DE30e via `tree()`/`children()`); Pi's `/fork` selector over the bound view's committed prompts: forking before the chosen prompt and putting its text in the editor (a first prompt with nothing before it refuses). | DE42u1 | Implemented |
| DE42u3 | `!cmd` and `!!cmd`: run the command as the RPC `bash` does (same `run_command`, workspace `CommandPolicy`, output bounds), Escape cancels it, record one `bashExecution` display entry through `product.commit`, and let the feed draw the record (no second row from the live run). Both stay display-only (the model does not see them, as RPC `bash`). | DE43f | Open |
| DE42u4 | `/retry <nonce>` while a reopen found an authorized retry waiting: `resume(DurableRunSelection(task, nonce))` for the named task (`/retry <task> <nonce>` when the reopen named several live generations; a bare nonce then shows the usage line), painted as today's headless-resume reopen paints it; a wrong nonce shows the product's refusal and keeps the waiting notice; authorizing stays the headless operator command. | — | Open |
| DE42u5 | A migrated store paints its imported branch (the seed's messages before or after seeding) as restored history above the durable rows, once, through DE42u1's history painter; a product read of the seed messages (no write, no seeding on read). | DE42u1, DE41 seeding | Implemented by DE44f |
| DE42u6 | `/session` (store path, workspace, bound conversation, provider/model/thinking from the store's profile, entry and run counts from `inspect`), `/copy` (the last committed answer's text, as the ordinary `/copy`), `/hotkeys` (the keys the durable TUI honours). | — | Open |
| DE42u7 | Streamed partials: a product watch of the running generation's held partial (DE26/DE28a task document) drawn as the tentative answer row, replaced by the committed answer; a reopen draws no tentative text; RPC `message_update` can reuse the read (DE43's decision). | DE28a, DE26 | Open |

Order: DE42u1 first (its product capability exists, and every store a
fork touched is unusable in the TUI until it lands); DE42u2 builds on its
fork path and history painter; DE42u3 and DE42u4 are independent and may
run in parallel with u2; DE42u5 reuses u1's painter; DE42u6 is small and
independent; DE42u7 last (it adds a product read and touches the live
path). Each slice is sized for about one worker run.

### What still waits, and on what

| Item | Waits for |
| --- | --- |
| Steering and follow-up input, `/fork` or reset while busy | Busy product admission over the DE19 inbox (DE43c). |
| A subagent child's transcript under its call | Subagents in the product (DE31e decision 53, DE31f). |
| `/tree` branch switching | A product rebind to an existing conversation of the store (not scheduled; DE43's `new_session`/switch would share it). |
| `/new`, `/resume`, `/name`, `/import`, `/export`, `/share` (the plain `pipy -r` picker exists since DE44f) | A durable store catalog and the DE44a2 child builder. |
| `/model`, `/thinking`, `/settings`, `/scoped-models`, model/thinking hotkeys | A durable configuration document (DE18 submission policy; RPC busy-controls table). |
| Model-visible `!` | A durable model-visible write and busy admission (as RPC `bash`). |
| `Elapsed` on a running `bash` row | A start time in stored tool progress. |

### Overlaps

| Area | Other milestone | Who takes what |
| --- | --- | --- |
| Event projection of a fork for RPC | DE43 | DE42u1 does not change `CommittedEventProjection`: RPC's events and `prompt` admission keep refusing a snapshot with inherited messages until DE43 decides how the events show inherited history (`get_messages` already returns the inherited messages). The TUI feed splits the snapshot before the projection. |
| Fork, clone, tree on the product | DE30f | Used as is apart from decision 11's three fixes; no new product call in DE42u1–u2. |
| Bash record | DE43f | DE42u3 reuses the record shape and the host commit; the RPC runner stays RPC's. |
| Partials | DE26, DE28, DE43 | DE42u7 adds the product read; RPC's `message_update` is DE43's. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Inherited history is restored history.** A fork's snapshot carries
   its ancestors' messages through the fork entry, but their runs,
   outcomes and usage are the parent's and not in the fork's view (DE30f
   decision 27). Instead of inventing run events, the feed draws them as
   Pi draws a forked session file: `renderSessionItems`, pipy's
   `SessionHistoryRenderer` message rendering (prompts, answers with
   thinking, tool calls with their results, a stopped turn's error, an
   unanswered call left pending). The own messages go through the event
   projection as before. Consequence: an inherited answer has no run-level
   failure line and a tool result no `Took` (as a restored ordinary
   session).
2. **The split is by message conversation.** Inherited messages are the
   leading messages whose `conversation_id` is not the bound one; one after
   an own message is refused (`ValueError`, the existing notice).
   Inherited rounds are those of inherited answers. Displays with fewer
   preceding messages than the inherited count are inherited; the others,
   including a display between the last inherited and the first own
   message (whose place is the same either way), go to the projection with
   their `after` shifted. The inherited part is painted once, with the
   first snapshot that has it; later snapshots repeat the same prefix
   (entries through the fork entry never change) and are not painted
   again.
3. **The event projection is unchanged.** It keeps refusing inherited
   messages, so RPC and SDK consumers see no change (DE43 owns RPC's
   fork view).
4. **Pipy's `/fork` and `/clone` spelling.** Ordinary pipy forks bare
   `/fork` and `/clone` at the current leaf and `/fork <ref>` at a
   referenced entry (`docs/session-tree.md` D6c6). The durable TUI does
   the same: `/clone` and bare `/fork` call `clone()` (the newest visible
   entry), `/fork <entry-id>` calls `fork(entry_id)` with a decimal entry
   ID. Pi's message selector is DE42u2. Refusals are one line each:
   `nothing to fork yet` (`invalid_request` of a clone), `no visible entry
   N` (`invalid_request` of a fork), `imported_history` split on its
   `reason`: without one (a migrated store not seeded yet: `_rebind`
   checks `product_forks.seeded`; its first prompt seeds it) the line is
   `send a prompt first` and the session stays writable; with one (a
   history that cannot be seeded: the mutation gate refuses) the existing
   `_refused` path turns the session read-only with its reason, as a
   prompt would. The product code otherwise (`busy` with kept items,
   `closed`); the old binding and transcript stay.
5. **Rebinding the transcript.** After a fork commits, the TUI stops the
   old feed's watch, clears the conversation rows
   (`TranscriptComponent.replace_conversation(())`, Pi clears its chat
   container after a fork), attaches a new sink and feed to a watch of the
   fork (`observe_completed()` reads the rebound header) and adds one
   notice naming the fork. The editor is idle: the TUI takes no input
   while a run executes, so the product's `busy` is only the kept-items
   case.
6. **Defaults unchanged.** No new store record; a store that never
   forks paints exactly as before (the product fixes of decision 11 change
   only a fork's display offsets, an unseeded store's fork refusal code
   and watch bookkeeping).

## DE42u1 acceptance

`tests/durable/test_tui_forks.py`:

- **Feed** (Memory and SQLite, through the product session's store; a
  real `DurableTranscriptSink` on a scratch transcript): after prompt A
  answered (with a tool round) and a `clone()`, a fresh feed over the
  fork paints A, its tool call with its result and its answer once, in
  order; prompt B's run then paints B and its answer once below them,
  and a repeated snapshot paints nothing; a fork at A's input entry
  paints only A; a fork of a fork at an inherited entry paints the
  grandparent's prefix once; a display recorded before the fork
  (`bashExecution`) is drawn at its place and one recorded in the fork
  after it; reopen (a new product session on the same store, a fresh
  feed) paints the same rows. An inherited message after an own one is
  refused with the existing notice.
- **Commands**: the `_prompts` routing sends `/fork`, `/fork 12`,
  `/clone` to the session and keeps `/tree` and others on the notice;
  `/fork x` shows the usage line; refusals (`/fork` of an unknown entry,
  `/clone` of an empty store, `/clone` of a migrated store before its
  first prompt) show one line, keep the binding and leave the session
  writable; `/clone` of a migrated store whose history cannot be seeded
  turns the session read-only with the migrated-store notice.
- **PTY** (private HOME, config, theme, session root, store; the fake
  wire): prompt A answered, `/clone`, prompt B answered: the screen shows
  A's prompt and answer once and B below; the provider's request for B
  carries A, A's answer and B; EOF exits 0 with the terminal mode
  restored. A reopen of the store paints A, A's answer and B's answer
  once each, runs nothing (no request), and EOF exits cleanly.

Without the change the feed cases fail (the projection refuses the fork's
snapshot: the "cannot show" notice) and the command cases fail (`/fork`
and `/clone` show the commands notice).

### DE42u1 delivered (2026-12-09)

`tests/durable/test_tui_forks.py`: 42 cases (feed cases on Memory and
SQLite, an inherited prompt shaped like a shell record, a fork's inherited display offset, a migrated store's fork before
its first prompt, the replaced watch, routing, refusal lines, the session's `fork` with a stub product:
each refusal line, the unseedable store turning read-only, `busy`, a
stopped view, a failed redraw after the fork; one PTY case). Without the feed change the
seven feed and PTY cases that paint a fork fail (the projection refuses the
fork's snapshot, so the "cannot show" notice is drawn); the refusal case
passes either way (it pins the existing refusal); without the TUI change
the module does not import (`FORK_USAGE`, `fork_request`, `fork_refusal`).
Implementation: `native/ui/durable_transcript.py` (`DurableTranscriptFeed._own`,
`DurableTranscriptSink.history`), `native/ui/components/session_history.py`
(`render_restored_messages`, the ordinary branch renderer's message
drawing over plain messages), `durable_tui.py` (`fork_request`,
`fork_refusal`, `DurableTerminalSession.fork`), and the three small
product fixes of decision 11 (`completed_values._inherit`,
`DurableProductSession._rebind`, `observe_completed`); no event
projection or store change. Without them their new cases fail (7 of 40).

Decisions taken while implementing:

7. **The fork waits for the view.** `/fork` first drains the current
   watch (as a prompt does), so nothing of the parent is drawn after the
   conversation rows are cleared.
8. **A redraw failure after the fork committed** turns the TUI read-only
   with an error naming the fork: the binding already moved, so the
   transcript must not keep showing the parent; reopening paints the fork.
9. **A view that already stopped refuses the fork** (review round 1):
   `/fork` reports it as a prompt or `/compact` does and commits nothing.
10. **`/fork` takes positive decimal entry IDs only** (ASCII digits, at
   most 16, a safe integer's length; anything else shows the usage line
   and never reaches `int()`); `/clone` takes no argument (`/clone 3`
   shows the usage line), as the ordinary `/clone`.
11. **Three product fixes after all** (Codex review round 1; decision 6's
   "no product change" is amended, no store record or projection change):
   a fork's completed view (`completed_values._inherit`) recounts an
   inherited display's `after` over the messages the fork keeps (a display
   recorded while a tool round ran sits after the round's results in
   committed order; a fork at the display cuts those results, and the old
   offset drew the display after the fork's own first message); `fork` and
   `clone` check the seeded state before the entry (an unseeded migrated
   store has no entries, so `clone` refused `invalid_request` and the TUI
   showed "nothing to fork yet" instead of "send a prompt first", against
   `docs/durable-forks.md`); `observe_completed` drops watches that ended
   and run no callback (the TUI replaces its watch on every fork, and each
   old one kept its snapshot until close).
12. **Inherited prompts are prompts** (review round 2): the restored
   message drawing parses the ordinary session's `!` shell-record text
   from user messages; a durable store records `!` runs as typed
   `bashExecution` displays, so the fork painter draws every inherited
   user message as a prompt (a prompt that looks like a shell record, or
   whose exit code no `int()` takes, broke or misdrew the fork's view).
13. **An open read-only viewer stays on its conversation** (review round
   2): the viewer (`DurableViewer`, shared with the RPC viewer, DE43d2)
   binds the conversation once at open; after a writer's fork it keeps
   showing the parent and a reopen shows the fork. Following a rebind
   would change the shared viewer for RPC as well and is left to DE43
   (its fork view of the events); the TUI docs say so.
14. **RPC and forked stores** (review rounds 5–6): the RPC and viewer
   docs name the store the modes handle differently, in the projection's
   own terms: a fork whose view inherits model messages, which RPC's event
   projection refuses until DE43 and the TUI paints and continues.

The execution plan's DE42 row and the evidence row keep their text: both
cells are copied into the pinned coverage contract
(`tests/fixtures/durable/coverage.json`), which the comparison gates check
byte for byte; this spec is linked from the [durable TUI](../durable-tui.md),
the [plan](../durable-plan.md) and the
[TUI path](2026-12-01-durable-tui-path.md) instead.

## DE42u2 decisions and acceptance

15. Bare `/fork` now opens the prompt selector, superseding decision 4 for
    that spelling. `/clone` keeps the leaf shortcut and `/fork N` the
    inclusive entry shortcut. The existing terminal selector lists committed
    user messages newest first, including inherited ones. IDs distinguish
    repeated text. The one-line preview is bounded, and the editor receives
    the original text only after the selected fork has committed and redrawn.
    Escape, an empty list and a prompt with no predecessor keep the binding.
16. The cut is the immediately preceding *visible store entry*. Each
    completed message carries that ID from the storage scan. This retains
    displays, system entries, imported seeds and compactions even when the
    transcript has no corresponding row. The first own entry of a fork
    follows its inherited fork point. No additional product call or stored
    field is needed.
17. The writer's `/tree` reads the whole path and every page of direct
    children in ID order through `tree()` and `children(cursor=...)`.
    Transcript notices identify the current conversation, each parent and
    fork entry, and each active range (start, latest and marker). The
    command also works when the writer has refused further input. Branch
    switching and the separate viewer's input policy retain their scope.

`tests/durable/test_tui_tree.py` checks inherited and own prompt cuts on
Memory and SQLite, the imported seed before the first durable prompt,
and a tree with two child pages. In the PTY, listing, cancelling and
refusing an impossible cut cause no submission. Selecting an answered
prompt restores its text to the editor. The fake provider receives the
inherited prefix and the edited prompt on the next submit. EOF restores
the terminal. Command routing also covers `/clone`, `/fork N` and an
unsupported `/tree` argument in `tests/durable/test_tui_forks.py`.

## Escape aborts (2026-12-10)

The DE43c4 decision 9 follow-up: Escape in the durable TUI calls the
product's `abort()` instead of showing a notice. Pi coding agent 1.5.0
(`modes/interactive/interactive-mode.ts`, `setupKeyHandlers`): Escape
while the session streams restores the queued messages to the editor and
calls `session.abort()` without awaiting it; while a `!` command runs it
calls `abortBash()`; during a compaction `abortCompaction()` (a cancelled
manual compaction shows the error `Compaction cancelled`); during an
auto-retry `abortRetry()`; on an idle empty editor a second Escape within
500 ms opens the tree or fork selector (`doubleEscapeAction`, default
`tree`).

Decided in the slice:

18. **Escape while a run executes calls `abort()`.** It covers Pi's
    streaming case, a provider request and a tool round alike (Pi's
    `isStreaming` spans the run's tool execution), and the run a reopen
    resumes. The abort is scheduled on the TUI's loop thread beside the
    executing `resume()`; the active-turn watch keeps running, so the
    product's abort, which returns once the run ended, never blocks the
    terminal. The outcome needs no line of the TUI's own: it is the run's
    committed end. An abort during the provider request or a tool round
    commits no aborted answer, so the projection's `RunCancelled` had no
    row to mark; the transcript sink (`DurableTranscriptSink._run_end`,
    beside a failed run's cause) now draws Pi's `Operation aborted` for a
    cancelled run whose last message shows no stopped marker, once, live,
    after a reopen and in the read-only viewer (any aborted run, whoever
    aborted it). Escape stays armed until the work ends, also after an
    abort returned: an Escape while the prompt is still being admitted
    (the view settles before `submit`) finds no live work and marks
    nothing, and the run that then starts takes the next Escape, also one
    read by the same watch that the abort's return ended (review rounds
    1–2). No queued messages exist to restore (the TUI takes no input
    while a run executes). Limit: keys typed between `Operation aborted`
    and the editor's return are not taken, as at the end of every run of
    this TUI (the terminal watcher reads until the work ends); taking them
    is busy admission's input path, not this slice.
19. **One abort at a time.** Further Escapes while an abort waits start
    none (Pi's `abort()` is idempotent; the product's mark would be a
    second commit with nothing new to mark). After a refusal Escape tries
    again.
20. **Refusals as other controls.** A refused abort (`incompatible`,
    `profile_required`, `foreign_live_task`, `closed`) is the TUI's
    ordinary refusal line, `Error: durable session refused (<code>)`, as
    for `/compact` or a busy fork; the session stays writable and the run
    continues. A refusal that arrives after the run ended is still shown.
21. **Escape during `/compact`** calls the same `abort()`, which marks the
    live compaction (DE43c4); the aborted compaction's notice is Pi's
    `Compaction cancelled` error instead of `Error: compaction aborted`.
22. **Ctrl+C keeps disconnecting.** The ordinary pipy TUI treats an
    active-turn Ctrl+C as Escape; the durable TUI keeps Ctrl+C as its
    disconnect (exit code 130, the run stays resumable), so a run can be
    left to finish in a later process and Escape is the one abort key.
23. **No idle double Escape.** Pi's `doubleEscapeAction` needs the line
    editor to report an Escape on an empty editor; the shared editor
    swallows it, and the ordinary pipy TUI does not implement the setting
    either. The durable TUI offers bare `/fork` (Pi's fork selector) and
    `/tree` (a listing, no selector) instead; a double Escape for both TUIs
    is a later slice of the shared editor. `!` lines (and so `abortBash`)
    are DE42u3, retry abort waits for `abort_retry` (DE43c4 decision 7).

Acceptance: `tests/durable/test_tui_abort.py`. The sink on Memory and
SQLite: a run aborted while its provider request runs shows the prompt,
one `Operation aborted` and the next prompt's answer, live and in a
reopened view. Without a PTY, on a real
loop owner with a stub product: Escape calls `abort()` once and draws
nothing of its own; three Escapes while the abort waits call it once; an
Escape whose abort found no live work leaves Escape armed for the run
(also when the next Escape arrives with that abort's return); a
refused abort shows the refusal line, keeps the session writable, and a
second Escape calls it again; a refusal after the run ended is shown; an
aborted compaction's notice. In a PTY (private HOME, config, theme,
session root and store): Escape while the provider request runs (the
request's cancel token is cancelled, `Operation aborted` once between
prompt A and prompt B, generations `aborted` then `completed`, an idle
Escape in between does nothing), while a tool runs (its cancel event is
set, the tool task ran once, the next prompt answers) and while `/compact`
summarizes (`Compaction cancelled`, the compaction `aborted`, no summary);
each ends with a clean EOF and the terminal mode restored. The PTY cases
type only after the line editor reports reading keys (the active-turn
watcher sets the same terminal modes). The pinned
plan and evidence rows keep their text (coverage contract).
