# Durable execution: status and next steps

As of 2026-12-01, the ordinary cancellation slices include DE16d–n.
**One headless run can survive a process or terminal crash.** Start with
`pipy durable start` and an explicit SQLite store. After a crash, inspect
the store and resume with the original workspace and execution profile.
The new recovery exercise kills the CLI after a tool acts and before it
saves its receipt. It shows one invocation of that tool after resume and
unchanged counts on a second, credential-free reopen. Interactive `pipy`
still uses the synchronous loop and its JSONL tree.
[CLI recovery exercise](durable-headless.md#try-a-crash-after-one-tool-effect) ·
[Async Python API](durable-product-session.md) · [Architecture](architecture.md)

## What is on main

| Capability | Implementation and evidence |
| --- | --- |
| Store and recover one run | DE00–DE12 cover Memory/SQLite storage, atomic Session checkpoints, task scheduling, saved requests and tool receipts, completed-message observation, inspection and the opt-in SDK and CLI. The CLI process tests cut a real child at admission, provider, tool and final-commit boundaries. [Headless CLI](durable-headless.md) |
| Recover interrupted tools | DE13a/b and c1/c2 preserve an uncertain result for an interrupted unsafe call and allow an operator to resolve eligible historical blocked attempts. A crash before a provider receipt can still reissue a paid request. [Tool recovery](durable-tools.md) · [Historical adjudication](durable-adjudication.md) |
| Recover tasks and store batches | DE14b1–b7 cover bounded migration and orphan cases. DE15a–c and DE16a–c cover owned tasks, ordinary waits and leaf cancellation. R15-0–3 pin Pi 1.5.0 (`f9a26365`), enforce restart limits and add batch commit and durability receipts on Memory and SQLite. [Task runtime](durable-task-runtime.md) · [Release bridge](specs/2026-11-03-durable-release-1.5-bridge.md) |
| Observe stored commits (R15-4 complete) | The Session reports `storage_failed` once with the original error. Its own observers run first, then detachable host observers registered with `observe_commits`, then wait continuations and abort signals. Hosts receive the stored commit before an own observer's error fails the Session. Document publications carry `change` or `retire`. `SessionEnd` carries `closed` or `failed`. [Observer contract](specs/2026-11-03-durable-release-1.5-bridge.md#r15-4-watch-report-and-observer-shapes) |
| End a completed projection | Healthy close gives `ended`, observed Session failure gives `failed` and cancelled acquisition gives `aborted`. Explicit stop gives `stopped` and a failing consumer gives `listener_error`. The native projection also distinguishes `capture_error` and `loop_closed`. [Projection lifetime](durable-completed-projection.md#private-api) |
| Cancel an ordinary leaf (DE16d/f) | A retired waiting leaf runs its abort handler from the saved checkpoint while its wait targets can finish independently. After an active leaf's mark publishes, a queued invocation-bound transaction rejects at FIFO grant before its first read. Earlier writes survive. [Waiting leaf](durable-task-runtime.md#cancelling-a-retired-waiting-leaf-de16d) · [Transaction gate](durable-task-runtime.md#invocation-gate-at-job-start-de16f) |
| Cancel an ordinary owner's subtree (DE16e/j) | One commit marks every live foreground descendant, including generations and tools. Cleanup runs bottom-up and preserves a completing owner's outcome. SQLite process cuts cover both sides of the mark. [Cascade and Pi comparison](durable-task-runtime.md#draining-an-owned-subtree-de16j) |
| Wait on directly owned tasks (DE16m) | A held or terminal failure marks live siblings in the wait set. The waiting parent resumes with ordered receipts once they settle. SQLite can recover missing marks after a crash. [Fail-fast waits](durable-task-runtime.md#ordinary-failfast-waits-de16m) |
| Abort ordinary conversation work (DE16l) | The default abort waits for foreground idle. An inclusive abort also waits for background work selected at admission. [Scope and reopen evidence](durable-task-runtime.md#aborting-a-conversations-ordinary-tasks-de16l) |
| Abort an ordinary task by ID (DE16k) | A host can join the marked run, and a running owner can wait for a direct child’s terminal cleanup receipt. Blocked leaves retain their actual orphan reason across reopen. [Public task abort](durable-task-runtime.md#public-task-abort-and-owned-child-access-de16k) |
| Abandon flagged tasks on restart (DE16n) | The first enabled pass marks flagged work captured at open. A missing, too-old or unmigratable definition holds cleanup, as in Pi, until a usable definition or a stronger request; an owner waiting on it waits too. [Restart and reopen evidence](durable-task-runtime.md#abandoning-flagged-work-on-restart-de16n) |
| Cancel one wait or close during a commit (DE16g/h) | A task-terminal or foreground-idle waiter can cancel independently. At close, a receipt selected before the seal still reaches its waiter. Pending waits fail, an admitted commit publishes once, and close joins the active callback before releasing storage. [Wait cancellation](durable-task-runtime.md#cancelling-one-wait-de16g) · [Close ordering](durable-task-runtime.md#closing-with-an-admitted-commit-de16h) |
| Close a running POSIX bash tool (DE16i) | Live close stops the group and reaps the shell. After host death or clean close, SQLite refuses takeover while a descendant holds the inherited guard, including a detached background job. A writer that drops the guard can act after takeover, as in Pi. A call still running at host death stays interrupted and uncertain. [Diagnostics and process evidence](durable-tools.md#closing-a-running-posix-bash-tool-de16i) |
| Schedule durable sleeps (DE17) | The scheduler reserves due checkpoints, preserves deadlines across reopen and reports host wake changes after adoption. Generation charges an interrupted request or poll once, preserves its partial, and retries on a stored deadline. A deferred poll retains its original handle. [Clock, wake and backoff](durable-sleep-retry.md) |
| Derive context at a cutoff (DE20a–d) | Heads, resets, summaries, edits, excluded stop reasons, call-order tool results with missing-result synthesis and the leading baseline. Planned `pi.system` entries keep named sections and tools in order. Generation requests use the derived context and refuse malformed correlations before the provider (DE20c). Tasks page raw history unchanged by compaction (DE20d). Checked on Memory, SQLite and reopen and against the pinned `context-heads` capture. [Context](durable-context.md) |
| Registry and agent configuration (DE21a–b) | Seed system messages are checked against the authorized tools like transcript ones; product admission refuses a template that would fail. The extension registry, the `pi.agent` document and agent resolution follow Pi 1.5.0. With an agent source, generation writes the agent's sections and offered tools as `pi.system` entries and offers exactly those tools (DE21c); execute-time tool resolution landed with DE24e1; model selection is open. [Agent](durable-agent.md) · [Work orders](specs/2026-12-02-durable-de21-slices.md) |
| Hook composition, tool and provider-request hooks (DE22a–c) | Hooks of the selected extensions run in extension order; a throw is reported with its extension, cancellation propagates, and hooks share first-writer memos and raw history reads with their task. Tool tasks run `beforeTool` and `afterTool` (on every result they write, before the receipt commit); the request phase runs `beforeProviderRequest` on every attempt. A tool task takes its hooks from the scheduler's agent source (DE23b), so a host may wrap the generation's phases. Generations are version 2 and migrate stored version 1 records unchanged (DE22d1); an answer whose agent selects `afterRun` keeps its generation busy until the tasks the hooks asked for end (DE22d2; terminate rounds DE25b1; product runs DE25c1); `onYield` continuations run (DE25c2); `afterTool` on abort results is an open parity gap (unoffered calls: DE25a). A hook native has not adapted refuses the phase; a generation refuses before any request. [Hooks](durable-hooks.md) · [Work orders](specs/2026-12-02-durable-de22-slices.md) |
| Registry reload and task handover (DE23a) | A scheduler built with an agent source runs the registry's extension tasks and wakes on every publication: a missing task runs once installed, a running phase keeps its code and the run hands over to a replacement after its progress commit (migrating a newer one), else keeps running, reported once. A failed migration is retried only for a new definition and reported once to the agent source (`MigrationFailed`, DE23d); old code is released after the run is joined. Tool tasks take their hooks from the scheduler's source and a host may wrap generation phases (DE23b). Document tokens with `migrate` read older stored versions lazily and store a base at the first write (DE23c). [Reload](durable-reload.md) · [Work orders](specs/2026-12-02-durable-de23-slices.md) |
| Tool checkpoints and nested calls (DE24a–e2c) | A model-issued call repairs its arguments and runs `beforeTool` in the `call` phase (again only if a crash precedes the intent); `execute` recovery runs from the stored final arguments. A Harness result keeps no structured output after `afterTool`. A running tool's nested calls are keyed `pi.tool` tasks owned by it, whose results go to the caller; a reused key with other arguments is refused before any effect, and an interrupted unsafe nested call gives its caller a stored `interrupted` error. A caller that ends without running again abandons its live nested calls, a settling caller ends the calls a rerun did not make again, and a crash counts the caller and its nested calls (DE24c). Structured output is checked against the tool's schema after the hooks (a model-issued call loses a broken value and the host is told, a nested call gets an error; also for a value nested too deeply) and text beyond the bound is stored as version 2 so the model sees it bounded (DE24d). With an agent source a tool task resolves the call through the phase agent (offered tools for the model, `callable` tools for nested calls), a registry tool can carry its own registration (`executable_tool`, for any native tool port), recovery resolves again, and nested hook calls carry `parent` (DE24e1). MCP and extension tool ports map onto registry tools by their exposure, with an implementation and declaration-digest revision, and a registration's output limits bound what the model and a calling tool read (DE24e2a); a product session with an agent source binds the registry's executable tools in its catalog, and the Pi comparison of callers, structured output and TypeBox-shaped arguments passes with declared differences (DE24e2b); the headless CLI, TUI and RPC bind the workspace's extension and MCP tools that way (DE24e2c); Harness results as diagnostics (DE24e2d) and pi-schema coercion and error text (U49) are open. [Tools](durable-tools.md#final-argument-checkpoint-de24a) · [Work orders](specs/2026-12-02-durable-de24-slices.md) |
| Tool rounds (DE25a–d) | Every call of a round gets a `pi.tool` version 3 task in call order; an unoffered call settles `tool_unavailable` in its own task through `afterTool` (U46). A sequential round (host setting, or an offered sequential tool) starts one call at a time, and an abort writes results for calls never started. Stored version 2 tool tasks migrate unchanged; an older pipy then refuses the store (no downgrade). A round settles in call order (DE25b1): only an all-terminate round ends the run (no hold of later calls), and `maxTurns` ends it with `turn_limit`. A tool result's `add_tools` and `handoff` apply when the round settles; a handoff writes a `pi.reset` and continues the run there (DE25b2). Product sessions take an agent source (DE25c1): the agent offers the catalog's tools, `maxTurns` applies, and `afterRun` holds a product run with its inputs `done` until the final boundary after its tasks, also a retry the run was handed to; `onYield` continues a run with a user message and restarts its turn count; a held run is busy for admission and a marked task does not make `resume()` report `held` (DE25c2). Nested calls of a caller that cannot rerun are abandoned on restart, every ended nested call leaves its caller a result, and a marked caller ends its nested calls (DE25d). Tool tasks stay sequential until after DE26 (DE25e). [Tools](durable-tools.md#tool-rounds-de25a) · [Work orders](specs/2026-12-02-durable-de25-slices.md) |
| Document history, copy, as-of reads and forks (DE27a–f) | Memory and SQLite read documents at a commit seq: a rewindable conversation document replays its newest base at or below the point and the deltas up to it, also after retirement; session, task and latest documents refuse historical content, and records are found and scanned alive at a point. A `document.copy` write gives a conversation document a new incarnation with its source's stored value and version as the first base, resolved in its batch; an ambiguous or mismatched source refuses the batch. Session reads as of an entry (`snapshot_as_of`, DE27b), conversation forks with policy copies (`fork_conversation`, DE27c), Session-level history invariants (DE27d, tests only), the bounded document cache (`document_retention_ms`, DE27e), kept scheduler contexts (`context_retention_ms`, `TaskRuntime.context`) and read budgets (DE27f) are implemented; DE31g switched kept contexts to scoped idle checks. [Document history](durable-document-history.md) · [Work orders](specs/2026-12-03-durable-de27-slices.md) |
| Document observers (DE28a) | `Session.observe_doc` attaches a synchronous observer on the line. It follows its address through stored commits at publication and deferred commits when memory adopts them, gets a retirement with the last value and a recreation whole, ends `ended` with its task document's task, `failed` at close or failure, and `listener_error` for a fault. The observed incarnation stays cached. Conversation views, the client transcript and the task graph are DE28c–e. [Watches](durable-watches.md) · [Work orders](specs/2026-12-07-durable-de28-slices.md) |
| Document watches (DE28b) | `Session.watch_doc`/`awatch_doc` and `TaskRuntime.watch_doc` give a serialized watch over a document observer: the acquisition value until `start()`, one listener call at a time with what committed meanwhile folded (Chord `PendingOps`, one root replacement past 10,000 operations), ends `stopped`, `aborted`, `ended`, `failed` or `listener_error`; a task document's watch ends after delivering its task's end. [Watches](durable-watches.md#document-watches-de28b) |
| Conversation views (DE28c) | `Session.observe_conversation`/`aobserve_conversation` attach an observer to one shared mount per conversation: a window over the fork-aware transcript (`ConversationWindow` `from_`, `min`, `max`) and the built-in documents, one call per touching commit (held ones when memory adopts them) whose operations rebuild every revision. The conversation watch and transcript are DE28d. [Watches](durable-watches.md#conversation-views-de28c) |
| Conversation watches and client transcript (DE28d) | `Session.watch_conversation`/`awatch_conversation` give the view as a serialized watch (folded commits, past 10,000 operations one root replacement by the newest window); `ConversationTranscript` merges every view value into the client's whole transcript with `earlier` and gap items, `load_earlier`/`fill_gap` page through an entry loader, and `resume` reconnects after a drop or a reopen. [Watches](durable-watches.md#conversation-watches-and-the-client-transcript-de28d) |
| Compaction core, manual compaction, busy placement, recovery, the background and blocking thresholds and overflow (DE29a–i) | The pure core: the per-model `compaction` policy, the pi-ai 1.5 token estimate (3.5 UTF-16 units per token), range selection, the serialized summarization prompt, the context estimate and the `pi.compaction` summary entry. DE29b runs the `pi.compaction` task: `compact()` admits it with its `pipy.live` status in one commit; it pins the summarization request, sends it once, and in one commit records the spend and places the summary through the write `compaction:<taskId>` when idle, or fails (`no_model`, `model_error`); a SIGKILL before that commit resends the pinned request once, after it nothing. DE29c queues a summary while the conversation is busy and places it at the next `postTools`/`final` boundary (also the one ending a run held for after-run tasks), in ID order with other writes (stale behind a further head or a reset), and an idle summary drains items a failed run kept. DE29d asks `beforeCompact` (first decision wins, decline, summary, a throw reported), retries a retryable error with the pinned request after a durable backoff, fails `restart_limit` once cut off too often (U01) and records a faulted or orphaned compaction in `compactionFailure`. DE29e starts a background compaction in generation preparation above `contextWindow - reserveTokens - backgroundTokens` when a `pi.compaction` definition is registered and none is listed. DE29f1 makes the generation own and wait for a compaction above `contextWindow - reserveTokens`, which appends its summary before the one request; a failed or aborted one fails the run `model_error` (Esc while waiting waits for a conversation abort of generations). DE29f2 compacts on a context-overflow answer and retries the same attempt without the error entry; a second overflow or a compaction that does not summarize fails the run with the overflow text. DE29g mounts `pipy.live` in conversation views, so views and watches show the compaction status, its retry backoff and `compactionFailure` in the commits that change them. DE29h wires the product: sessions register their own `pi.compaction` (policy from a `settings` option, default Pi's with `enabled: false`), `compact()` drives one to its outcome, a reopen admits and resumes live compactions, and RPC `compact`/`isCompacting` and TUI `/compact` use it. DE29i compares the product with a pinned Pi 1.5.0 `harness-compaction` capture (eight scenarios, Memory, SQLite and reopen; P30 passes except Esc, P18 overflow, P19 compaction spend, with the `pi.usage` field spelling a recorded divergence) and gives summaries and resets one write admission. [Compaction](durable-compaction.md) · [Work orders](specs/2026-12-07-durable-de29-slices.md) |
| Public conversation reset (DE30a) | `conversation_reset.reset(session, cid, handoff)` admits Pi's `pi.reset` write through the inbox: appended at once when idle, queued and placed at the next boundary when busy (ending the run `reset` after tools), retried by request ID; SQLite SIGKILL cuts at the admission and at the boundary leave one reset and send the follow-up once. Harness creation, fork context, races, tree and product surface are DE30b–f. [Forks and reset](durable-forks.md) · [Work orders](specs/2026-12-07-durable-de30-slices.md) |
| Task graph view (DE28e) | `TaskScheduler.observe_task_graph`/`watch_task_graph` (and async spellings) show every live task with Pi's states, owner edges, owned conversations and `blocked` (`missing_task`, `task_too_old`, `migration_failed`), one mount advancing with the conversation views at each stored commit; a registry change, a definition publication or a failed migration refreshes `blocked` on the line outside any commit. [Watches](durable-watches.md#the-task-graph-view-de28e) |
| Harness conversation creation (DE30b) | `conversations.Conversations(session)` installs Pi's built-in creation hook on a Session: every creating commit (`root()` at the reserved ID 1, `create_conversation`, a handle's `fork`, a raw `tx.create_conversation`) writes `pi.inbox`, `pi.usage`, `pi.provider` with a fresh session ID and `pi.agent` per `createAgent`, then the host hook, `agent` and `init`; the `Conversation` handle commits, reads context and entries, forks and resets, sync and async. [Forks and reset](durable-forks.md#conversation-creation-de30b) |
| Conversation handles for tasks (DE31a–c2, g) | `TaskRuntime.conversation(id)` returns an invocation-bound handle: `submit(draft)` in a gated commit and `submit_in(tx, draft)` in the caller's commit admit Pi `write`, `input` and `continue` drafts with request IDs, the inbox rules, Pi's busy queueing (steer/followUp) and idle runs (the product conversation through DE18d's admission, any other seeded from its `pi.agent` model); after the invocation ends or its mark publishes, every operation raises `InvocationEnded`. The held-mark handle submit is rejected at grant (D1) with a write and an input draft; SQLite SIGKILL cuts at a keyed submit leave one admission. A bound submission's `wait()` and the handle's `wait_for_idle()` run the awaited work of a conversation the task owns on the invocation's owned drain (DE31c1); child runs settle, start successors from their agent and are signalled by their owner's abort cascade. A task creates and finds conversations it owns (`TaskTx.create_conversation`, `scan_conversations`), aborts a child's work with `handle.abort(background=)` and withdraws a queued submission with `submission.abort()` (DE31c2). Idle waits and kept contexts read a scoped idle index that holds only live work (DE31g, P29). Tool-owned children and the subagent tool are DE31d–f, h. [Conversation handles](durable-conversation-handles.md) · [Work orders](specs/2026-12-08-durable-de31-slices.md) |
| Conversation handles for tasks and tools (DE31a–d) | `TaskRuntime.conversation(id)` returns an invocation-bound handle: `submit(draft)` in a gated commit and `submit_in(tx, draft)` in the caller's commit admit Pi `write`, `input` and `continue` drafts with request IDs, the inbox rules, Pi's busy queueing (steer/followUp) and idle runs (the product conversation through DE18d's admission, any other seeded from its `pi.agent` model); after the invocation ends or its mark publishes, every operation raises `InvocationEnded`. The held-mark handle submit is rejected at grant (D1) with a write and an input draft; SQLite SIGKILL cuts at a keyed submit leave one admission. A bound submission's `wait()` and the handle's `wait_for_idle()` run the awaited work of a conversation the task owns on the invocation's owned drain (DE31c1); child runs settle, start successors from their agent and are signalled by their owner's abort cascade. A task creates and finds conversations it owns (`TaskTx.create_conversation`, `scan_conversations`), aborts a child's work with `handle.abort(background=)` and withdraws a queued submission with `submission.abort()` (DE31c2). A running tool gets Pi's tool API (`context.api`: `commit`, `details`, `conversation`); its call owns the conversations it creates, its result holds `completing` until their foreground work ended, a throwing or interrupted call aborts that work while the run continues, and a replay-safe rerun gets the same child and submission back (DE31d). The subagent tool is DE31e–f. [Conversation handles](durable-conversation-handles.md) · [Work orders](specs/2026-12-08-durable-de31-slices.md) |
| Conversation handles (DE31a–c2, g, h) | `TaskRuntime.conversation(id)` returns an invocation-bound handle: `submit(draft)` in a gated commit and `submit_in(tx, draft)` in the caller's commit admit Pi `write`, `input` and `continue` drafts with request IDs, the inbox rules, Pi's busy queueing (steer/followUp) and idle runs (the product conversation through DE18d's admission, any other seeded from its `pi.agent` model); after the invocation ends or its mark publishes, every operation raises `InvocationEnded`. The held-mark handle submit is rejected at grant (D1) with a write and an input draft; SQLite SIGKILL cuts at a keyed submit leave one admission. A bound submission's `wait()` and the handle's `wait_for_idle()` run the awaited work of a conversation the task owns on the invocation's owned drain (DE31c1); child runs settle, start successors from their agent and are signalled by their owner's abort cascade. A task creates and finds conversations it owns (`TaskTx.create_conversation`, `scan_conversations`), aborts a child's work with `handle.abort(background=)` and withdraws a queued submission with `submission.abort()` (DE31c2). Idle waits and kept contexts read a scoped idle index that holds only live work (DE31g, P29). The host `Conversation` handle gets Pi's `agent`, `asubmit`, `compact`, `aabort`, `await_idle` and `watch` through an attached scheduler, plus owner scans and per-conversation agent and environment selection; the host abort now reaches a child conversation's generations (DE31h). Tool-owned children and the subagent tool are DE31d–f. [Conversation handles](durable-conversation-handles.md) · [Work orders](specs/2026-12-08-durable-de31-slices.md) |
| Watch evidence and budgets (DE28f) | The pinned Pi comparison of observer, watch, view and graph traces (Memory, SQLite, reopen; `pi.live` run cases wait for a native `pi.live`), the DE09 projection's ends checked against a DE28 watch, and publication budgets: filters read `StorageWrite.head`, so a watcher adds a constant to a publication, not a share of its size. [Watches](durable-watches.md#evidence-and-publication-budgets-de28f) |
| Context at a fork entry (DE30c) | A fork's first request is the parent's context at the fork entry plus its input; resets before the fork point carry over, resets after it stay in the parent, a fork's own reset cuts inherited entries for the fork only; forks of forks, fork-aware pages and a head write at an inherited input (`fork_context.visible_input`); SQLite SIGKILL cuts at a fork's creating commit send its first request once. [Forks and reset](durable-forks.md#context-at-a-fork-entry-de30c) |
| Reset races (DE30d) | The public reset admits as Pi's `admitSubmission` in an `acommit()`: busy while the latest run waits for after-run tasks or a retry, and idle with items a failed run kept it queues behind them and runs a final boundary that places the writes and starts the selected follow-up's run; Pi's continue, run-failure, after-run, onYield and compaction reset cases (stale while summarizing, in a fork, before and after a queued summary) and a fork's summary cut at an inherited entry; SQLite SIGKILL cuts at the new commit. [Forks and reset](durable-forks.md#reset-races-de30d) |
| Conversation tree (DE30e) | `conversation_tree.tree(session, cid, limit)` reads a conversation's path to its root, a page of its fork children with fork entries and ownership (`children` continues it by cursor), and each branch's active range (newest visible head marker, its start, newest visible entry), over Memory and SQLite, sync and async; a SQLite SIGKILL cut at a fork commit reads a whole tree. Native: Pi 1.5 has no tree read. [Forks and reset](durable-forks.md#conversation-tree-de30e) |
| Product fork, reset and tree (DE30f) | The opt-in durable product session and sync SDK reset (`reset`, `handoff`), fork (`fork(entry_id)`, `clone()`, rebinding the product to the fork in the creating commit) and read the tree (`tree`, `children`); the fork's completed view and first request inherit the parent's through the fork entry; busy and closed as `submit`; the DE30b handle gains `tree`; SQLite SIGKILL cuts at a product fork. [Forks and reset](durable-forks.md#product-surface-de30f) |
| Durable coding tools: images (DE33a) | `durable.coding_tools` ports Pi durable's image rules for `read`: detection over a byte source, header dimensions, EXIF orientation, the no-processor pass-through and `unsupported_image` refusals, and an optional Pillow processor with Pi's algorithm (`images` extra, no new dependency). The image result keeps its block, structured value and `image` diagnostic through the receipt, a reopen and a SIGKILL after it commits. Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md) |
| Durable coding tools: edit core (DE33b) | `durable.coding_tools.edit` ports Pi durable's edit between read and write: argument repair as `JSON.parse` reads it, `validateEditInput`, BOM and line endings, the shared edit rules (pinned against captures of Pi's module), the jsdiff unified patch in `EditToolDetails`, the `write` text, and a failed edit as a `tool_error` diagnostic. Text and details keep through the receipt, a reopen and a SIGKILL after it commits. Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md#edit-core-de33b) |
| Execution environment: local files (DE32b1) | `durable.env` ports Pi durable's environment types (`Ok`/`Err` results, `FileError` codes, `FileInfo`, readers) and `LocalExecutionEnv`'s file system: Node's path resolution, text as Node decodes and encodes it, binary readers that keep the opened file after a rename and scan lines with DE32a's scanner, paging directory readers, truncate, flush, rename, temp files. Pi's conformance cases for readers run on it. Nothing uses it yet; the environment of a tool call, the shell, the remote adapter, watches and listing are DE32b2–b7. [Environments](durable-env.md) · [Work order](specs/2026-12-08-durable-de32b-slices.md) |
| Share behaviour with the ordinary loop | S1–S4 compare omitted output and signed tool text. S5 extracts the ordinary loop's turn kernel. S6 projects committed facts into events and refuses ambiguous retry attribution. Product consumption awaits a durable run link. Requests replace images with the loop's placeholders for a model without image input or with `block_images`, read per request and passed by the headless CLI ([images](durable-generation.md#images-in-requests)). [Integration design](durable-loop-integration-design.md) · [Reporting and projection evidence index](specs/2026-10-19-durable-execution-evidence.md#reporting-and-projection-evidence-index-2026-11-30) |

New Pi comparisons cover batch-copy receipts on Memory and SQLite (native
copy remains DE27) and byte ranges and DE32a line scans on an open reader after
path replacement (DE32b1 runs the vector through the production reader). Request traces
distinguish host death from clean close, check the requested thinking level
on stored streamed and polled answers, and compare model attribution at the
request boundary. Round 4 compares sleeping parents and sleeper aborts across
SQLite reopen, and shows that host death outside a request charges no
attempt. Round 5 pairs six cases for context cutoffs, registry changes, hook
memo replay, definition reinstall, reload handover and deferred progress.
**All parent criteria P01–P43 remain OPEN.**
[Batch copy](specs/2026-10-19-durable-execution-evidence.md#batch-copy-reference-2026-11-30) ·
[Open reader](specs/2026-10-19-durable-execution-evidence.md#open-reader-identity-2026-11-30) ·
[Request interruption, answer thinking and model identity](durable-reference.md#selected-model-request-cases) ·
[Parity gap analysis](specs/2026-11-30-durable-parity-gap.md)

Known test failures outside durable include `tests/test_native_tools_ignore_walk.py`
with ripgrep 16 instead of 15.2, and `tests/test_native_system_prompt_pi_pinned.py`
when the `~/src/pi-mono` checkout has moved.
Under heavy host load, two timing-sensitive tests failed once each and then passed
repeatedly: `tests/durable/test_tool_lifecycle.py::test_actual_tool_and_finalizer_hold_path_until_close_finishes`
(10 s wait) and `tests/test_native_tool_retained_output.py::test_the_window_holds_bounded_memory_however_much_output_passes`
(`tracemalloc` also counts allocations of other threads in the worker).

Test tiers are faster after two rounds: the durable tier dropped by about 23 %
and the full suite by about 14–20 % at equal load. Round 3 (2026-12-02) replaced fixed
PTY, RPC and comparison waits. Full took 547 → 458 s and durable 421 → 366 s
on a shared host. On macOS, `F_FULLFSYNC` dominates the remaining time; a
RAM-disk temp root is an open owner decision. [Measurements](specs/2026-11-30-test-speed.md#round-3)
Delta application resolves new object keys in linear time, which took the
six 4096-operation delta tests from about 26 to 1.4 worker-seconds.

## Parked work

Three remote branches preserve earlier checkpoints of the campaign paused
on 2026-10-31. The owner resumed the campaign on 2026-11-30.

| Branch under `origin/wip/` | Disposition |
| --- | --- |
| `durable-de04-checkpoint-20261023` (`3b1c395d`) | The checkpoint/unload implementation landed at `9ce014d1`. [Session checkpoints](durable-session-checkpoints.md) |
| `durable-paused-20261031` (`5b47b693` code, `35f23ee9` handoff) | The waiting-leaf port landed at `e58ae648`. The interrupted full run and earlier Linux pilot belong to the October candidate. DE16e is tracked above. [October handoff](https://github.com/ephes/pipy/blob/35f23ee9a8b9248ba0ee75b607a0de36a03d23eb/docs/handoffs/2026-10-31-durable-paused.md) |
| `durable-r15-3-20261104` (`1821eac4` code, `5b72bb18` handoff) | Unreviewed snapshot for a machine move. R15-3 landed at `32fe8d2c`. |

The DE41 writer fence for legacy JSONL sessions is parked on
`origin/wip/durable-de41-writer-fence-20261201` (`b74e1cf9`, `9a88526f`). Review found that its
lock root is fixed under `/tmp` and that deleting a session open in another
process fails that writer with a bare `FileNotFoundError`. Both need fixes before
the fence lands. The strict import fixture from the same branch is on main.

The DE13 parent remains parked. Some historical blocked records lack enough
evidence to tell whether a tool acted. Automatic resume leaves them held
until a migration or verifier establishes what happened.
[Adjudication contract](durable-adjudication.md)

## Next work packages

1. **DE16a–n are implemented for the ordinary scheduler. DE16/P10 acceptance
   remains open.** A writer that drops its guard and acts after host SIGKILL
   and takeover is an explicit limit shared with Pi 1.5.0, pinned by a test
   and accepted as a known limit on 2026-12-01. Queued and passive writes survive abort as in Pi, and DE19d withdraws queued inputs in scope. One replay remains:
   the literal invocation-bound handle submit (DE18d's in-commit admission
   has landed; a DE31 invocation-bound handle must run it in the
   invocation's gated commit, and under D1 it must reject before admission;
   DE31a replays it with a write draft, DE31b with an input draft).
   Run the integrated gates on a host that permits the process tests.
   [Acceptance checklist](specs/2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01) ·
   [Host-death evidence](durable-tools.md#closing-a-running-posix-bash-tool-de16i)
2. **Accept DE17 with DE16.** DE17 is on main and later slices build on it;
   its formal acceptance follows DE16/P10 acceptance. Scheduler timers, sleeping
   reservations, host wake and provider recovery run on the DE16k–n
   scheduler, including timers armed by owned cleanup invocations. Charge, partial retention and deferred poll/cancel are
   exercised against pinned Pi traces and SQLite process death. **Accept** when reopen preserves
   the deadline, charges an interrupted request or poll once, reuses the poll
   handle and resends cleanly closed work within policy. **Risk:** clock
   rollback or a stale timer can dispatch an extra paid attempt.
   [Integration cases](specs/2026-11-30-durable-de16-remainder-slices.md#de17-preparation-while-de16-is-open)
3. **Connect submissions and runs (DE18/DE19).** Persist submission identity,
   inbox order and the input/run/generation link, including retries.
   **Accept** when two inputs survive reopen, a retry of the first after the
   second arrives projects onto its original run, and duplicate submission
   creates no second run. **Risk:** inferring ownership from arrival order
   can attach an answer to the wrong prompt. DE18a replays an initial admission by request ID. DE18b persists submission IDs and run membership, and settles every placed input with the ordinary answer. DE18c exposes committed status and cancellable waits after reopen. DE19a persists private inbox admission and withdrawal. DE19b places queued writes and selected users at the postTools and final boundaries, starts successor runs in the same commit and records a queued reset after tools as `runFailure`; busy product admission stays gated. DE19d ends failed, aborted and faulted runs with `runFailure`, applies `afterFailedRun` and withdraws queued inputs on abort. DE18d shares one admission between product submit and an internal in-commit admission (own transaction, before its first table write), adds `when_idle="reject"` and idle-only `submit_continue()`, which places kept items first; a context with nothing to answer ends `nothing_to_answer` through the failed-run path without a request. DE19c links each operator retry to its run in the audit commit, cuts its request at that run's boundary and records its outcome as an attempt. [Submission and inbox work orders](specs/2026-12-01-durable-de18-de19-slices.md)

### From the bridge to an interactive session

The DE41 rehearsal now preserves every native v1 branch through a private
staged round trip. Legacy writers participate in a cross-process fence, and
new session files are published without replacing any name.
DE41 staging copies a tree into an unselected durable store, and
validation compares every branch with the fenced source. Opt-in
activation publishes one routing record that refuses native writers, and
guarded reverse migration reselects the unchanged tree before new writes
(the staging-review follow-ups are done). The first admission on an
activated store seeds the imported branch as its model context, proven
equal to the ordinary loop's request. Rollback after new writes exports
them to the native tree, proven to send the same request, and reselects it.
[Native session migration](durable-legacy-migration.md)

After DE18/DE19, the scheduler needs result transformation (DE22), tool
budgets at admission (DE25) and committed streaming (DE26). DE41 establishes
one persistence authority for a migrated session. DE42 can then connect the
opt-in TUI and DE43 the ordinary JSON/RPC and synchronous SDK. The TUI
acceptance is to kill it during a tool call, reopen the session and see one
result on the right run and a usable next prompt. The default switch and
final parity audit remain DE44/DE45.
DE42 has started: `pipy durable tui` drives one store from the ordinary
terminal UI, painting committed facts through the existing reducer and
renderer. Killing it during a tool call and reopening shows one result on
the right run and a usable next prompt (PTY test, macOS). Step 5 covers a
retry of A after B and a kill at a stored stream partial; abort, subagent,
picker and tree/fork wait for durable capabilities. Migrated stores keep
refusing input (coordinator decision 2026-12-02).
[Opt-in durable TUI](durable-tui.md)
DE43 has started: a synchronous durable SDK serves the same store, and a
store killed in one mode during a tool call finishes in the other.
`pipy durable rpc` (DE43b) serves the ordinary RPC framing from the store,
with events from committed facts keyed by `durableKey`; a killed RPC process
hands its run to the next one without a repeated effect.
[Durable JSON/RPC](durable-rpc.md) Busy controls (DE43c) route to the
shared product counterparts and refuse until DE19 inbox admission, DE16l/DE25
abort, a configuration document and DE27 land. A read-only viewer (DE43d,
option A) reads a store beside its live writer without the lease.
[Read-only viewer](durable-viewer.md) The host commit (DE43e,
`commit(callback)` on both SDKs) admits with `host.` document writes and
display-only entries in one commit. DE43f: `pipy durable rpc` answers
`bash` as `--mode rpc` and records it as a display-only `bashExecution`
entry (also before the first prompt, as Pi allows), which RPC, the TUI, both
SDKs and the viewer show; a run's bounded tool output is the same committed
result in every mode. DE43g: one store handed TUI → RPC → sync SDK → TUI
and SDK → RPC → TUI → SDK, with a SIGKILL in a tool call in every killed
mode, ends with every prompt, answer and record once and no repeated
effect. Viewer modes for RPC and the TUI are next.
[DE43 work orders](specs/2026-12-02-durable-de43-slices.md)
The DE22 fixture exercises pure result transforms across SQLite reopen.
DE25 has admission vectors for budget, call order and Pi 1.5 unoffered tasks.
DE26 has fake-clock vectors for deferred progress, crash recovery and terminal replacement.
The Session and generation partials now use [deferred progress commits](durable-deferred-progress.md) the way Pi 1.5 does; a deferred commit writing several documents stores at once (native rule).
[Persistence options, work orders and PTY acceptance](specs/2026-12-01-durable-tui-path.md)

## Owner decisions and scope

- **Continue the campaign.** The owner confirmed continuation on 2026-11-30.
- **Host-death limit.** On 2026-12-01 the guard-dropping writer limit, shared
  with Pi 1.5.0, was accepted for DE16. Do not build a process supervisor.
- **DE16e owner mark.** On 2026-11-30 the owner approved the reviewed design.
  Mixed-kind cancellation belongs to DE16j.
- **Keep the integration defaults.** R15-3 landed first. The ordinary
  executor retains its output window (about 150 KB measured per active call).
  Keep the TUI opt-in behind DE26 streaming. An earlier completed-messages-only
  TUI would need a new owner decision. Retain the Pi 1.5 pin, the historical
  checkpoints and a single persistence authority. Measure group commit at DE45.
