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

**Upstream.** The port follows Pi 1.12.0 (2026-12-25) since 2026-12-28. The
[1.12 bridge](specs/2026-12-28-durable-release-1.12-bridge.md) names the state
of each change since 1.5.0. The comparison runs against 1.12.0 since
2026-12-29. The table below still names the release a row was built from.

## What is on main

| Capability | Implementation and evidence |
| --- | --- |
| Portable JSONL storage (DE40) | DE40a covers Pi’s marker and sidecar bytes and unpublished Memory preparations. DE40b adds the owned directory, publication with poisoning and recovery on open; DE40b2 reclaims superseded sidecars and replays reclaimed histories. DE40c covers contract and reopen conformance, three-backend differential tests and local ownership. DE40d reopens the store after process death at every file operation and after byte cuts of each append, and runs the Session and scheduler restart cases on JSONL. DE40e pins phase `storage-jsonl-v1`: Pi’s JSONL cases on Pi and native and each implementation opening the other’s directories, with the declared differences. Accepted on branch evidence 2026-12-10 (P03 passes, U07 delivered). Not offered by the product. [JSONL storage](durable-storage-jsonl.md) · [Captured format](durable-reference.md#portable-jsonl-line-format-de40a) · [Crash evidence](durable-reference.md#portable-jsonl-process-crash-evidence-de40d) · [Comparison](durable-reference.md#portable-jsonl-comparison-with-pi-de40e) |
| Store and recover one run | DE00–DE12 cover Memory/SQLite storage, atomic Session checkpoints, task scheduling, saved requests and tool receipts, completed-message observation, inspection and the opt-in SDK and CLI. The CLI process tests cut a real child at admission, provider, tool and final-commit boundaries. [Headless CLI](durable-headless.md) |
| Recover interrupted tools | DE13a/b and c1/c2 preserve an uncertain result for an interrupted unsafe call and allow an operator to resolve eligible historical blocked attempts. DE13d–h add receipt and witness verification of historical blocked calls; DE13 was accepted on branch evidence on 2026-12-10. A crash before a provider receipt can still reissue a paid request. [Tool recovery](durable-tools.md) · [Historical adjudication](durable-adjudication.md) |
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
| Hook composition, tool and provider-request hooks (DE22a–c) | Hooks of the selected extensions run in extension order; a throw is reported with its extension, cancellation propagates, and hooks share first-writer memos and raw history reads with their task. Tool tasks run `beforeTool` and `afterTool` (on every result they write, before the receipt commit); the request phase runs `beforeProviderRequest` on every attempt. A tool task takes its hooks from the scheduler's agent source (DE23b), so a host may wrap the generation's phases. Generations are version 2 and migrate stored version 1 records unchanged (DE22d1); an answer whose agent selects `afterRun` keeps its generation busy until the tasks the hooks asked for end (DE22d2; terminate rounds DE25b1; product runs DE25c1); `onYield` continuations run (DE25c2); `afterTool` also runs on abort results (unoffered calls: DE25a; aborts: DE45c-R4). A hook native has not adapted refuses the phase; a generation refuses before any request. [Hooks](durable-hooks.md) · [Work orders](specs/2026-12-02-durable-de22-slices.md) |
| Registry reload and task handover (DE23a) | A scheduler built with an agent source runs the registry's extension tasks and wakes on every publication: a missing task runs once installed, a running phase keeps its code and the run hands over to a replacement after its progress commit (migrating a newer one), else keeps running, reported once. A failed migration is retried only for a new definition and reported once to the agent source (`MigrationFailed`, DE23d); old code is released after the run is joined. Tool tasks take their hooks from the scheduler's source and a host may wrap generation phases (DE23b). Document tokens with `migrate` read older stored versions lazily and store a base at the first write (DE23c). [Reload](durable-reload.md) · [Work orders](specs/2026-12-02-durable-de23-slices.md) |
| Tool checkpoints and nested calls (DE24a–e2d) | A model-issued call repairs its arguments and runs `beforeTool` in the `call` phase (again only if a crash precedes the intent); `execute` recovery runs from the stored final arguments. A Harness result keeps no structured output after `afterTool`. A running tool's nested calls are keyed `pi.tool` tasks owned by it, whose results go to the caller; a reused key with other arguments is refused before any effect, and an interrupted unsafe nested call gives its caller a stored `interrupted` error. A caller that ends without running again abandons its live nested calls, a settling caller ends the calls a rerun did not make again, and a crash counts the caller and its nested calls (DE24c). Structured output is checked against the tool's schema after the hooks (a model-issued call loses a broken value and the host is told, a nested call gets an error; also for a value nested too deeply) and text beyond the bound is stored as version 2 so the model sees it bounded (DE24d). With an agent source a tool task resolves the call through the phase agent (offered tools for the model, `callable` tools for nested calls), a registry tool can carry its own registration (`executable_tool`, for any native tool port), recovery resolves again, and nested hook calls carry `parent` (DE24e1). MCP and extension tool ports map onto registry tools by their exposure, with an implementation and declaration-digest revision, and a registration's output limits bound what the model and a calling tool read (DE24e2a); a product session with an agent source binds the registry's executable tools in its catalog, and the Pi comparison of callers, structured output and TypeBox-shaped arguments passes with declared differences (DE24e2b); the headless CLI, TUI and RPC bind the workspace's extension and MCP tools that way (DE24e2c); a Harness result (`tool_unavailable`, `invalid_arguments`, `blocked`, `aborted`) is an empty output with a coded diagnostic the model reads in a `<harness>` block and a nested caller gets with its code (DE24e2d); pi-schema coercion and error text (U49) follow Pi since DE45c-R3. [Tools](durable-tools.md#final-argument-checkpoint-de24a) · [Work orders](specs/2026-12-02-durable-de24-slices.md) |
| Registry reload and task handover (DE23a) | A scheduler built with an agent source runs the registry's extension tasks and wakes on every publication: a missing task runs once installed, a running phase keeps its code and the run hands over to a replacement after its progress commit (migrating a newer one), else keeps running, reported once. A failed migration is retried only for a new definition and reported once to the Session's `on_report` sink (`migration_failed` with the exception `migrate` raised, DE23d, DE39b); old code is released after the run is joined. Tool tasks take their hooks from the scheduler's source and a host may wrap generation phases (DE23b). Document tokens with `migrate` read older stored versions lazily and store a base at the first write (DE23c). [Reload](durable-reload.md) · [Work orders](specs/2026-12-02-durable-de23-slices.md) |
| Tool rounds (DE25a–e) | Every call of a round gets a `pi.tool` version 3 task in call order; an unoffered call settles `tool_unavailable` in its own task through `afterTool` (U46). A sequential round (host setting, or an offered sequential tool) starts one call at a time, and an abort writes results for calls never started. Stored version 2 tool tasks migrate unchanged; an older pipy then refuses the store (no downgrade). A round settles in call order (DE25b1): only an all-terminate round ends the run (no hold of later calls), and `maxTurns` ends it with `turn_limit`. A tool result's `add_tools` and `handoff` apply when the round settles; a handoff writes a `pi.reset` and continues the run there (DE25b2). Product sessions take an agent source (DE25c1): the agent offers the catalog's tools, `maxTurns` applies, and `afterRun` holds a product run with its inputs `done` until the final boundary after its tasks, also a retry the run was handed to; `onYield` continues a run with a user message and restarts its turn count; a held run is busy for admission and a marked task does not make `resume()` report `held` (DE25c2). Nested calls of a caller that cannot rerun are abandoned on restart, every ended nested call leaves its caller a result, and a marked caller ends its nested calls (DE25d). A parallel round's calls run at the same time, at most 8 at once, and complete in any order while the round reads them in call order (DE25e). [Tools](durable-tools.md#tool-rounds-de25a) · [Work orders](specs/2026-12-02-durable-de25-slices.md) |
| Document history, copy, as-of reads and forks (DE27a–f) | Memory and SQLite read documents at a commit seq: a rewindable conversation document replays its newest base at or below the point and the deltas up to it, also after retirement; session, task and latest documents refuse historical content, and records are found and scanned alive at a point. A `document.copy` write gives a conversation document a new incarnation with its source's stored value and version as the first base, resolved in its batch; an ambiguous or mismatched source refuses the batch. Session reads as of an entry (`snapshot_as_of`, DE27b), conversation forks with policy copies (`fork_conversation`, DE27c), Session-level history invariants (DE27d, tests only), the bounded document cache (`document_retention_ms`, DE27e), kept scheduler contexts (`context_retention_ms`, `TaskRuntime.context`) and read budgets (DE27f) are implemented; DE31g switched kept contexts to scoped idle checks. [Document history](durable-document-history.md) · [Work orders](specs/2026-12-03-durable-de27-slices.md) |
| Document observers (DE28a) | `Session.observe_doc` attaches a synchronous observer on the line. It follows its address through stored commits at publication and deferred commits when memory adopts them, gets a retirement with the last value and a recreation whole, ends `ended` with its task document's task, `failed` at close or failure, and `listener_error` for a fault. The observed incarnation stays cached. Conversation views, the client transcript and the task graph are DE28c–e. [Watches](durable-watches.md) · [Work orders](specs/2026-12-07-durable-de28-slices.md) |
| Document watches (DE28b) | `Session.watch_doc`/`awatch_doc` and `TaskRuntime.watch_doc` give a serialized watch over a document observer: the acquisition value until `start()`, one listener call at a time with what committed meanwhile folded (Chord `PendingOps`, one root replacement past 10,000 operations), ends `stopped`, `aborted`, `ended`, `failed` or `listener_error`; a task document's watch ends after delivering its task's end. [Watches](durable-watches.md#document-watches-de28b) |
| Conversation views (DE28c) | `Session.observe_conversation`/`aobserve_conversation` attach an observer to one shared mount per conversation: a window over the fork-aware transcript (`ConversationWindow` `from_`, `min`, `max`) and the built-in documents, one call per touching commit (held ones when memory adopts them) whose operations rebuild every revision. The conversation watch and transcript are DE28d. [Watches](durable-watches.md#conversation-views-de28c) |
| Conversation watches and client transcript (DE28d) | `Session.watch_conversation`/`awatch_conversation` give the view as a serialized watch (folded commits, past 10,000 operations one root replacement by the newest window); `ConversationTranscript` merges every view value into the client's whole transcript with `earlier` and gap items, `load_earlier`/`fill_gap` page through an entry loader, and `resume` reconnects after a drop or a reopen. [Watches](durable-watches.md#conversation-watches-and-the-client-transcript-de28d) |
| Compaction core, manual compaction, busy placement, recovery, the background and blocking thresholds and overflow (DE29a–i) | The pure core: the per-model `compaction` policy, the pi-ai 1.5 token estimate (3.5 UTF-16 units per token), range selection, the serialized summarization prompt, the context estimate and the `pi.compaction` summary entry. DE29b runs the `pi.compaction` task: `compact()` admits it with its `pipy.live` status in one commit; it pins the summarization request, sends it once, and in one commit records the spend and places the summary through the write `compaction:<taskId>` when idle, or fails (`no_model`, `model_error`); a SIGKILL before that commit resends the pinned request once, after it nothing. DE29c queues a summary while the conversation is busy and places it at the next `postTools`/`final` boundary (also the one ending a run held for after-run tasks), in ID order with other writes (stale behind a further head or a reset), and an idle summary drains items a failed run kept. DE29d asks `beforeCompact` (first decision wins, decline, summary, a throw reported), retries a retryable error with the pinned request after a durable backoff, fails `restart_limit` once cut off too often (U01) and records a faulted or orphaned compaction in `compactionFailure`. DE29e starts a background compaction in generation preparation above `contextWindow - reserveTokens - backgroundTokens` when a `pi.compaction` definition is registered and none is listed. DE29f1 makes the generation own and wait for a compaction above `contextWindow - reserveTokens`, which appends its summary before the one request; a failed or aborted one fails the run `model_error` (Esc while waiting waits for a conversation abort of generations). DE29f2 compacts on a context-overflow answer and retries the same attempt without the error entry; a second overflow or a compaction that does not summarize fails the run with the overflow text. DE29g mounts `pipy.live` in conversation views, so views and watches show the compaction status, its retry backoff and `compactionFailure` in the commits that change them. DE29h wires the product: sessions register their own `pi.compaction` (policy from a `settings` option, default Pi's with `enabled: false`), `compact()` drives one to its outcome, a reopen admits and resumes live compactions, and RPC `compact`/`isCompacting` and TUI `/compact` use it. DE29i compares the product with a pinned Pi 1.5.0 `harness-compaction` capture (eight scenarios, Memory, SQLite and reopen; P30 passes except Esc, P18 overflow, P19 compaction spend; P19u then stores `pi.usage` in Pi's spelling, version 2 with a lazy migration of version 1, [work order](specs/2026-12-08-durable-p19u.md)) and gives summaries and resets one write admission. [Compaction](durable-compaction.md) · [Work orders](specs/2026-12-07-durable-de29-slices.md) |
| Public conversation reset (DE30a) | `conversation_reset.reset(session, cid, handoff)` admits Pi's `pi.reset` write through the inbox: appended at once when idle, queued and placed at the next boundary when busy (ending the run `reset` after tools), retried by request ID; SQLite SIGKILL cuts at the admission and at the boundary leave one reset and send the follow-up once. Harness creation, fork context, races, tree and product surface are DE30b–f. [Forks and reset](durable-forks.md) · [Work orders](specs/2026-12-07-durable-de30-slices.md) |
| Task graph view (DE28e) | `TaskScheduler.observe_task_graph`/`watch_task_graph` (and async spellings) show every live task with Pi's states, owner edges, owned conversations and `blocked` (`missing_task`, `task_too_old`, `migration_failed`), one mount advancing with the conversation views at each stored commit; a registry change, a definition publication or a failed migration refreshes `blocked` on the line outside any commit. [Watches](durable-watches.md#the-task-graph-view-de28e) |
| Harness conversation creation (DE30b) | `conversations.Conversations(session)` installs Pi's built-in creation hook on a Session: every creating commit (`root()` at the reserved ID 1, `create_conversation`, a handle's `fork`, a raw `tx.create_conversation`) writes `pi.inbox`, `pi.usage`, `pi.provider` with a fresh session ID and `pi.agent` per `createAgent`, then the host hook, `agent` and `init`; the `Conversation` handle commits, reads context and entries, forks and resets, sync and async. [Forks and reset](durable-forks.md#conversation-creation-de30b) |
| Conversation handles for tasks (DE31a–c2, g) | `TaskRuntime.conversation(id)` returns an invocation-bound handle: `submit(draft)` in a gated commit and `submit_in(tx, draft)` in the caller's commit admit Pi `write`, `input` and `continue` drafts with request IDs, the inbox rules, Pi's busy queueing (steer/followUp) and idle runs (the product conversation through DE18d's admission, any other seeded from its `pi.agent` model); after the invocation ends or its mark publishes, every operation raises `InvocationEnded`. The held-mark handle submit is rejected at grant (D1) with a write and an input draft; SQLite SIGKILL cuts at a keyed submit leave one admission. A bound submission's `wait()` and the handle's `wait_for_idle()` run the awaited work of a conversation the task owns on the invocation's owned drain (DE31c1); child runs settle, start successors from their agent and are signalled by their owner's abort cascade. A task creates and finds conversations it owns (`TaskTx.create_conversation`, `scan_conversations`), aborts a child's work with `handle.abort(background=)` and withdraws a queued submission with `submission.abort()` (DE31c2). Idle waits and kept contexts read a scoped idle index that holds only live work (DE31g, P29). Tool-owned children and the subagent tool are DE31d–f, h. [Conversation handles](durable-conversation-handles.md) · [Work orders](specs/2026-12-08-durable-de31-slices.md) |
| Conversation handles for tasks and tools (DE31a–d) | `TaskRuntime.conversation(id)` returns an invocation-bound handle: `submit(draft)` in a gated commit and `submit_in(tx, draft)` in the caller's commit admit Pi `write`, `input` and `continue` drafts with request IDs, the inbox rules, Pi's busy queueing (steer/followUp) and idle runs (the product conversation through DE18d's admission, any other seeded from its `pi.agent` model); after the invocation ends or its mark publishes, every operation raises `InvocationEnded`. The held-mark handle submit is rejected at grant (D1) with a write and an input draft; SQLite SIGKILL cuts at a keyed submit leave one admission. A bound submission's `wait()` and the handle's `wait_for_idle()` run the awaited work of a conversation the task owns on the invocation's owned drain (DE31c1); child runs settle, start successors from their agent and are signalled by their owner's abort cascade. A task creates and finds conversations it owns (`TaskTx.create_conversation`, `scan_conversations`), aborts a child's work with `handle.abort(background=)` and withdraws a queued submission with `submission.abort()` (DE31c2). A running tool gets Pi's tool API (`context.api`: `commit`, `details`, `conversation`); its call owns the conversations it creates, its result holds `completing` until their foreground work ended, a throwing or interrupted call aborts that work while the run continues, and a replay-safe rerun gets the same child and submission back (DE31d). The subagent tool is DE31e–f. [Conversation handles](durable-conversation-handles.md) · [Work orders](specs/2026-12-08-durable-de31-slices.md) |
| Conversation handles (DE31a–c2, g, h) | `TaskRuntime.conversation(id)` returns an invocation-bound handle: `submit(draft)` in a gated commit and `submit_in(tx, draft)` in the caller's commit admit Pi `write`, `input` and `continue` drafts with request IDs, the inbox rules, Pi's busy queueing (steer/followUp) and idle runs (the product conversation through DE18d's admission, any other seeded from its `pi.agent` model); after the invocation ends or its mark publishes, every operation raises `InvocationEnded`. The held-mark handle submit is rejected at grant (D1) with a write and an input draft; SQLite SIGKILL cuts at a keyed submit leave one admission. A bound submission's `wait()` and the handle's `wait_for_idle()` run the awaited work of a conversation the task owns on the invocation's owned drain (DE31c1); child runs settle, start successors from their agent and are signalled by their owner's abort cascade. A task creates and finds conversations it owns (`TaskTx.create_conversation`, `scan_conversations`), aborts a child's work with `handle.abort(background=)` and withdraws a queued submission with `submission.abort()` (DE31c2). Idle waits and kept contexts read a scoped idle index that holds only live work (DE31g, P29). The host `Conversation` handle gets Pi's `agent`, `asubmit`, `compact`, `aabort`, `await_idle` and `watch` through an attached scheduler, plus owner scans and per-conversation agent and environment selection; the host abort now reaches a child conversation's generations (DE31h). Tool-owned children and the subagent tool are DE31d–f. [Conversation handles](durable-conversation-handles.md) · [Work orders](specs/2026-12-08-durable-de31-slices.md) |
| Conversation handles for tasks and tools (DE31a–f, i–k) | `TaskRuntime.conversation(id)` returns an invocation-bound handle: `submit(draft)` in a gated commit and `submit_in(tx, draft)` in the caller's commit admit Pi `write`, `input` and `continue` drafts with request IDs, the inbox rules, Pi's busy queueing (steer/followUp) and idle runs (the product conversation through DE18d's admission, any other seeded from its `pi.agent` model); after the invocation ends or its mark publishes, every operation raises `InvocationEnded`. The held-mark handle submit is rejected at grant (D1) with a write and an input draft; SQLite SIGKILL cuts at a keyed submit leave one admission. A bound submission's `wait()` and the handle's `wait_for_idle()` run the awaited work of a conversation the task owns on the invocation's owned drain (DE31c1); child runs settle, start successors from their agent and are signalled by their owner's abort cascade. A task creates and finds conversations it owns (`TaskTx.create_conversation`, `scan_conversations`), aborts a child's work with `handle.abort(background=)` and withdraws a queued submission with `submission.abort()` (DE31c2). A running tool gets Pi's tool API (`context.api`: `commit`, `details`, `conversation`); its call owns the conversations it creates, its result holds `completing` until their foreground work ended, a throwing or interrupted call aborts that work while the run continues, and a replay-safe rerun gets the same child and submission back (DE31d). An opt-in `subagent` extension ports example 21: a child the call owns runs with the parent's agent minus the extension within the calling request's tools, the result is the child's answer with `details.conversationId`, usage stays on the child, and a restart while the child or its tool runs gets the same child and submission back (DE31e). An opt-in `subagent-tools` extension ports example 22: background anchor and reporter tasks, spawn/send/stop/status, answers reported to the main conversation as keyed follow-up inputs, the main conversation's ordinary abort leaving them alone and `abort(background=True)` reaching them, a restart mid-answer reporting once (DE31f). A waiting reporter parks beside the main conversation, which answers meanwhile and whose `stop` reaches the subagent's work (DE31i); a background task also waits for and aborts work of its own or an ownerless conversation, which the main drain runs beside it (DE31j), and a pause no longer hangs on an awaited child at its restart limit, of an older version or marked (DE31j2); a waiting foreground task leaves the main slot too, so other conversations' work runs beside it while its own conversation keeps its order, and one fence and abort join cover every run slot (DE31k). [Conversation handles](durable-conversation-handles.md) · [Work orders](specs/2026-12-08-durable-de31-slices.md) |
| Watch evidence and budgets (DE28f) | The pinned Pi comparison of observer, watch, view and graph traces (Memory, SQLite, reopen; `pi.live` run cases wait for a native `pi.live`), the DE09 projection's ends checked against a DE28 watch, and publication budgets: filters read `StorageWrite.head`, so a watcher adds a constant to a publication, not a share of its size. [Watches](durable-watches.md#evidence-and-publication-budgets-de28f) |
| Incremental Memory indexes (DE-memidx) | `MemoryStorage` applies a batch in place with Pi's sorted index lists and undoes a refused one from a journal: a commit no longer rebuilds or copies the whole store; tests pin the indexes against a full rebuild and count calls and allocations at two store sizes. JSONL applies a call's batches to a detached copy of its published state and adopts it after the markers. [Spec](specs/2026-12-09-durable-memidx.md) |
| Context at a fork entry (DE30c) | A fork's first request is the parent's context at the fork entry plus its input; resets before the fork point carry over, resets after it stay in the parent, a fork's own reset cuts inherited entries for the fork only; forks of forks, fork-aware pages and a head write at an inherited input (`fork_context.visible_input`); SQLite SIGKILL cuts at a fork's creating commit send its first request once. [Forks and reset](durable-forks.md#context-at-a-fork-entry-de30c) |
| Reset races (DE30d) | The public reset admits as Pi's `admitSubmission` in an `acommit()`: busy while the latest run waits for after-run tasks or a retry, and idle with items a failed run kept it queues behind them and runs a final boundary that places the writes and starts the selected follow-up's run; Pi's continue, run-failure, after-run, onYield and compaction reset cases (stale while summarizing, in a fork, before and after a queued summary) and a fork's summary cut at an inherited entry; SQLite SIGKILL cuts at the new commit. [Forks and reset](durable-forks.md#reset-races-de30d) |
| Conversation tree (DE30e) | `conversation_tree.tree(session, cid, limit)` reads a conversation's path to its root, a page of its fork children with fork entries and ownership (`children` continues it by cursor), and each branch's active range (newest visible head marker, its start, newest visible entry), over Memory and SQLite, sync and async; a SQLite SIGKILL cut at a fork commit reads a whole tree. Native: Pi 1.5 has no tree read. [Forks and reset](durable-forks.md#conversation-tree-de30e) |
| Product fork, reset and tree (DE30f) | The opt-in durable product session and sync SDK reset (`reset`, `handoff`), fork (`fork(entry_id)`, `clone()`, rebinding the product to the fork in the creating commit) and read the tree (`tree`, `children`); the fork's completed view and first request inherit the parent's through the fork entry; busy (refused, never queued) and closed; the DE30b handle gains `tree`; SQLite SIGKILL cuts at a product fork. [Forks and reset](durable-forks.md#product-surface-de30f) |
| Durable coding tools: images (DE33a) | `durable.coding_tools` ports Pi durable's image rules for `read`: detection over a byte source, header dimensions, EXIF orientation, the no-processor pass-through and `unsupported_image` refusals, and an optional Pillow processor with Pi's algorithm (`images` extra, no new dependency). The image result keeps its block, structured value and `image` diagnostic through the receipt, a reopen and a SIGKILL after it commits. Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md) |
| Durable coding tools: edit core (DE33b) | `durable.coding_tools.edit` ports Pi durable's edit between read and write: argument repair as `JSON.parse` reads it, `validateEditInput`, BOM and line endings, the shared edit rules (pinned against captures of Pi's module), the jsdiff unified patch in `EditToolDetails`, the `write` text, and a failed edit as a `tool_error` diagnostic. Text and details keep through the receipt, a reopen and a SIGKILL after it commits. Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md#edit-core-de33b) |
| Durable coding tools: write and edit (DE33d) | `durable.coding_tools.file_tools` ports Pi durable's `write` and `edit` on the call's environment with Pi's file mutation queue (`coding_tools.mutation_queue`: file-system id and canonical path, process-local, an aborted call keeps its slot until it settles); failures are error results with a `tool_error` diagnostic. Both `unsafe`: a Session close or a SIGKILL around the write settles `interrupted` without a second write. Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md#write-and-edit-de33d) |
| Durable coding tools: bash and powershell (DE33e) | `durable.coding_tools.bash` ports Pi durable's `bash` and `powershell` on `env.exec`: command prefix, `prepare`, Pi's timeout rules, the PowerShell program fallback with the UTF-8 prelude, streaming to the retained output with the call's window and the environment's skips, the spill's `full_output` diagnostic, `exit_code` error results and structured output. On SQLite the DE16i launch guard reaches `env.exec`: a command that outlives a killed host keeps the store from reopening and is named. Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md#shell-tools-de33e) |
| Durable coding tools: read (DE33c) | `durable.coding_tools.read` is Pi durable's `read` on the call's environment: path variants, the text of one scan plus the head (equal to Pi's own `read` on all 1600 differential cases, captured), `truncated` and continuation diagnostics with details, the reread-once rule, the image branch with the agent's model, structured output (U53), `tool_error` results. Memory and SQLite, reopen, and a SIGKILL inside a read settling the `unsafe` call interrupted. Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md#read-de33c) |
| Durable coding tools: output windows (DE33f) | `durable.tool_output_window` ports Pi's chord `OutputBuffer`, `boundOutput` and `sanitizeOutput`. A registration with `OutputLimits(pi=True)` keeps its running output in a window of its own limits (the beginning by default, the end for `retain="tail"`), offers only a tail window to the environment, and reports a cut with Pi's `truncated` diagnostic instead of `[tool output truncated]`; the stored fact stays whole, a reopen and an interrupted call keep Pi's bound. `retained-tool-reporting-v1` drops its two DE33 raw differences (its manifest followed on 2026-12-09; `test_comparison_configurations.py` now checks every manifest against its script). Opt-in; defaults unchanged. [Coding tools](durable-coding-tools.md#output-windows-de33f) |
| Durable coding tools: extension and comparison (DE33g) | `durable.coding_tools.extension.create_coding_tools(images=None)` is Pi's `createCodingTools`: `read`, `write`, `edit`, `bash` as registry tools (`pi.coding.<tool>`, declaration-digest revisions, all `unsafe`, Pi's output limits); `coding_tool(create_powershell_tool())` adds `powershell`. Installed through an agent registry and captured by a product catalog; a call cut after its intent settles `interrupted`, also under a changed revision. Reference phase `coding-tools-v1`: Pi's tools and pipy's over 70 cases on the same fake environment and image fixtures, all equal under declared projections, the declarations byte for byte. P34, U53 and the P15 image cell pass. Opt-in; no product default. [Coding tools](durable-coding-tools.md#installing-the-coding-tools-de33g) |
| Execution environment: local files and shell (DE32b1–b3) | `durable.env` ports Pi durable's environment types (`Ok`/`Err` results, `FileError` codes, `FileInfo`, readers) and `LocalExecutionEnv`'s file system: Node's path resolution, text as Node decodes and encodes it, binary readers that keep the opened file after a rename and scan lines with DE32a's scanner, paging directory readers, truncate, flush, rename, temp files. Pi's conformance cases for readers run on it. DE32b2 gives every tool call (`DurableToolContext.env`, `require_env`) and prompt input (`PromptInput.env`) the environment of `Conversations(env=...)`, built from the conversation's `cwd` as the call runs. DE32b3 adds the local shell: `exec` of a string or an argv with Pi's shell lookup, timeouts, cancellation, a process group per command, `cleanup`, and the raw-byte spill; Pi's exec conformance cases run on it. The remote adapter, watches and listing are DE32b4–b7. [Environments](durable-env.md) · [Work order](specs/2026-12-08-durable-de32b-slices.md) |
| Tool search ranking (DE34a) | `durable.search` ports Pi durable 1.5.0's ranking for `tool_search` and `searchTools()` (U54): BM25 with the name and namespace as separate fields, exact names first, then coverage, then score, a whole-name bonus, and words of any script. Without ICU dictionaries, unspaced scripts (Han, Kana, Thai, Lao, Khmer, Myanmar) become character bigrams; pinned against a capture of Pi's module. Nothing uses it yet; defaults unchanged. [Tools](durable-tools.md#tool-search-ranking-de34a) |
| `tool_search` tool (DE34b) | `durable.tool_search` ports Pi durable 1.5.0's `tool-search` extension: a model-only, replay-safe `tool_search` ranks the agent's deferred tools and loads the matches with `add_tools` (appended to `modelTools`, declarations appended). Pi's `tool-search.test.ts` cases on Memory and SQLite, reopen and two SIGKILL cuts. `DurableToolApi.agent()` gives a tool its phase agent. Opt-in; DE34d installs it in the host. [Tools](durable-tools.md#the-tool_search-tool-de34b) |
| Code mode discovery values (DE34c) | `durable.codemode_discovery` ports Pi durable 1.5.0's `describe.ts` (namespaces by prefix, samples, the `codemode` section within its token budget) and the discovery of its codemode tool in Python spelling: a start record built once from the agent's callable tools, and `search_tools`/`describe_tool`/`describe_namespace` answered from it with DE34a's ranker. A record stored before a SIGKILL answers the rerun after the registry changed (Memory and SQLite); hidden internal tools never reach `ALL_TOOLS`, search or describe. Nothing uses it yet; defaults unchanged. [Tools](durable-tools.md#code-mode-discovery-values-de34c) |
| Host `tool_search` (DE34d) | The durable hosts (headless, TUI, RPC) install the `tool-search` extension last when they register at least one deferred MCP or extension tool, so the model can load and call it; a workspace tool or extension that already has the name keeps it. MCP `codemode` tools stay `callers=("tools",)` until DE35. Without deferred tools nothing changes. Memory and SQLite, headless start/resume, RPC reopen and a SIGKILL after the search result. [Tools](durable-tools.md#host-wiring-de24e2c) |
| Tool search comparison (DE34e) | Reference phase `tool-search-v1`: Pi durable 1.5.0's ranking cases and its `tool-search.test.ts` scenarios (plus the tool's errors and limits) captured in the pinned Node on Memory and SQLite, compared with native on Memory and SQLite with a reopen. Declared differences: unspaced-script tokenization, the form of a thrown error, the Python spelling of code mode discovery. P35 and U54 pass. [Tools](durable-tools.md#the-pinned-tool-search-comparison-de34e) |
| Deterministic codemode runs (DE35a) | `codemode.deterministic.start_script` runs a Python codemode script as Pi's `start()` does: a virtual clock (the start, then the clock value of each delivered result), randomness and hashing from a seed, results applied strictly in delivery order and handed over only once the script waits, the fingerprint before any call, idle counts and the position the script ended at. Nothing uses it yet; the session's codemode is unchanged. [Python codemode](codemode.md#deterministic-runs) |
| Durable codemode tool (DE35b) | `durable.codemode_tool` is the first attempt of Pi durable 1.5.0's model-only, replay-safe `codemode` tool: the start pinned in `pi.codemode.run` with the fingerprint before any admission, each tool call a nested call keyed `c<id>`, each result journaled in `pi.codemode.journal` before delivery with the acknowledged counts, a call launched only once its count is committed. A stored outcome returns without a worker; version and deadline refusals; until DE36 a rerun of an undecided call ends with a stored error. Memory, SQLite, reopen, four SIGKILL cuts. Opt-in; nothing installs it. [Tools](durable-tools.md#the-durable-codemode-tool-de35b) |
| Codemode evidence (DE35c) | The native trace fixture `codemode-journal-v1` pins one start's DE35a probes, six first attempts of the durable tool on Memory and SQLite and the four SIGKILL cuts; it passes unchanged under host Python 3.11–3.15 with the pinned guest. Its manifest pins the Pi sources, the native closure and 13 declared differences to Pi. P36 stays open for DE36. [Tools](durable-tools.md#codemode-recovery-guide-de36d) |
| Codemode replay (DE36a1) | A rerun of the durable `codemode` tool with journal entries replays them: worker from the pinned start with the pinned limits and deadline, the fingerprint checked or recorded before any delivery, journal-order delivery (globals from their outcome, tool calls reattached only to an existing key, recorded refusals answered again), the catch-up barrier, and divergence stored before the run is cancelled; nothing admitted. Past the journal: DE36b's release. [Tools](durable-tools.md#codemode-recovery-guide-de36d) |
| Codemode release (DE36b) | A rerun of the durable `codemode` tool releases the calls it holds once the replay caught up, or at the first run's acknowledgement without journal entries: one read checks every held call against the call an earlier attempt admitted under its key (`admitted_call`), the first mismatch diverges before any launch, and matching calls reattach by key; the call then goes on live. The interim refusals are gone and `codemode-journal-v1`'s cuts resume (its `rerun-interim` difference retired). [Tools](durable-tools.md#codemode-recovery-guide-de36d) |
| Codemode attempt end (DE36a2) | Every outcome of a durable `codemode` attempt, an unexpected error's fixed text included, is stored in one closing commit that waits for the attempt's admissions and journal commit and ends the call's live nested children; the stop is set under the admission lock, also by the run's I/O thread when the script ends. The scheduler signals a running task whose row another commit ended before the publication returns, and a tool enters its port only through `TaskSignal.claim()`. [Tools](durable-tools.md#codemode-recovery-guide-de36d) |
| Codemode divergence and cleanup (DE36c) | A rerun of the durable `codemode` tool that ends while it processes a replayed result an earlier attempt went on past diverges (Pi's `during` check; the fingerprint refusal first); a worker a foreign signal ended waits 2 s for the call's cancel event, stores nothing when the host is closing and otherwise stores the sandbox failure. Pi's divergence and cleanup cases are pinned on Memory and SQLite. [Tools](durable-tools.md#codemode-recovery-guide-de36d) |
| Codemode recovery evidence (DE36d) | Restart stress with the real guest (three scripts, 30 seeds of SIGKILLs each on SQLite with reruns until the call settles, in-process reruns on Memory) ends every run with the uninterrupted output; the native replay fixture `codemode-replay-v1` pins Pi's restart and divergence cases on Memory and SQLite with its declared differences; the recovery guide says what a rerun does, what diverges and what to do then. P36 and P37 pass at branch level. [Tools](durable-tools.md#codemode-recovery-guide-de36d) |
| Codemode store (DE37a) | The durable `codemode` tool's store is `pi.codemode.store`, per conversation, rewindable and as of a fork's entry, checkpointed after 64 deltas; the first commit pins its values in the start, a successful script's writes are stored with the result and applied with the call's receipt (`on_receipt`), values are their JSON text and `store()` refuses surrogate code points. Both codemode fixtures rewritten. [Tools](durable-tools.md#the-durable-codemode-store-de37a) |
| Codemode result (DE37c) | The durable `codemode` tool stores a script's outcome in Pi's `output.ts` layout as content blocks (header, text items, console block, error with the calls made, images), cut within the native 50 KiB/2000-line bound with the whole text in `output.txt` (`details.fullOutputPath`), images written to `image-<n>.<ext>` and labelled (16 shown), all in one `outputDir` recorded before the first file, so a rerun writes the same paths; failed or missing writes keep the result. Both codemode fixtures rewritten. [Tools](durable-tools.md#the-durable-codemode-result-de37c) |
| Codemode result mapping (DE37b) | A durable `codemode` script gets Pi's `outcomeOf`: structured values also from error results, a schema-less tool's bounded text without images, the Harness's reason first for an error it wrote (from `rejection`/`ended` and the ending stored with the nested output), `ToolError.structured_output` on the wire within `reply_bytes`, and `details.calls` on every stored outcome, rebuilt on a rerun; module version 2. Both codemode fixtures rewritten. [Tools](durable-tools.md#the-durable-codemode-result-mapping-de37b) |
| Codemode host globals (DE38a1) | The durable `codemode` tool takes declared host globals (`CodemodeToolOptions.globals`): ordered `{name, spread}` declarations checked before the guest starts and pinned in the start, a `global` guest message with positional arguments, blocking and `.submit()` calls in the tool calls' id sequence, name, arguments and outcome journaled before delivery, replay without any executor call, `Unknown global` for an executor the host no longer has; module version 3. Memory, SQLite, SIGKILL cuts between journal and delivery and inside an executor, reopened SQLite. [Tools](durable-tools.md#declared-host-globals-de38a1) |
| Codemode model catalog reads (DE38a2) | A typed model catalog (`catalog_types.py`: chat rows from the merged catalog, image and classifier rows as their own types, empty until DE38b2/b3) with exact provider/id reads, auth-filtered availability that stops when cancelled, and an explicit public projection without base URL, headers, compat or auth state. With `CodemodeToolOptions.models` the durable `codemode` tool declares `models.get_models_of_type`, `get_available_of_type` and `get_model_of_type` (spread, before the host's globals): pinned declarations, each answer a journaled snapshot, replay from the journal, a fresh read after the catch-up. Memory, SQLite, a cut and a SIGKILL between journal and delivery, reopened SQLite, planted credentials absent everywhere. [Tools](durable-tools.md#model-catalog-reads-de38a2) |
| Codemode model operations port (DE38b1) | `models.classify` and `models.generate_images` below their hidden children: the script's model resolved by provider and id against the trusted typed catalog (URL, headers and API on it ignored), Pi's classifier and image context checks and lookup errors before any request, an injected per-provider port (`model_operations.py`) that gets the trusted row, the checked context, cancellation and telemetry and never raises for an ordinary failure, and Pi's `modelResult` (whole detached result, summary, optional usage, error row for every non-`stop` result). Not callable from scripts until DE38b5. [Tools](durable-tools.md#model-operations-de38b1) |
| Codemode classifier transport (DE38b2) | `models.classify` reaches OpenRouter's TypeSafe System One endpoint through the host's port (`model_operation_hosts.host_model_operations`): the registered row `openrouter/~typesafe/jev-latest`, Pi's wire shapes (bool as `noul`, images as `image_url` parts), answers, usage and error texts, credentials from the host's auth at each call and never in a result, one request per call (no retry), redirects refused, cancellation closing the socket. [Tools](durable-tools.md#classifier-transport-de38b2) |
| Codemode image transport (DE38b3) | `models.generate_images` reaches OpenRouter's chat completions endpoint with image output through the host's port: four registered image rows kept apart from chat rows that accept images, Pi's request (one user message, input in order, modalities from the row) and output (text, then base64 data-URL images in reply order, response id, priced usage), and b2's shared credential, echo, redirect, single-dispatch and cancellation rules (`model_operation_replies.py`). [Tools](durable-tools.md#image-transport-de38b3) |
| Nested call usage (DE38b4) | A nested call's execution usage (after its `afterTool` hooks) is stored with its result in the caller's document and added to `pi.usage.tools` under the nested tool's name in the same commit, as Pi durable's `settle` does: once per call, at every depth, never in the caller's own entry or the chat bucket, a failed call's reported usage included; the caller gets it as `NestedToolResult.usage` and its live slot as `NestedToolSummary.usage`. Memory, SQLite, SIGKILLs after the child's receipt and after its settlement, reopened SQLite twice. [Tools](durable-tools.md#nested-call-usage-de38b4) |
| Codemode paid model calls (DE38b5) | With a catalog and a model operations port (`CodemodeToolOptions.operations`) the durable `codemode` tool declares `models.classify` and `models.generate_images` and the extension installs their hidden tools; each call becomes the call of its hidden tool with the same id (`{model, context}`, missing ones `None`, the model reduced to provider and id), keyed `c<id>`, with a row under the public name and its usage charged under the hidden name. At most four paid calls of one script run at once, the others wait in issue order and admit nothing once the script ended; their children run side by side (a script's other nested tools still one at a time); a paid call's admission commit after the script's end creates no child, and one admitted during the end is never started. Memory, SQLite, SIGKILL between admission and settlement and inside a slot wait, reopened SQLite. [Tools](durable-tools.md#paid-model-calls-de38b5) |
| Codemode paid call recovery and images (DE38b6) | Through the real guest: a paid call cut before its issued count, inside its unsafe child's request, after the child's receipt, after its journal entry and after the stored outcome resumes with one child per key, one request in all and its store write once, also after a second cut; a settled child is charged once, an interrupted unsafe child is never sent again and charged nothing; another operation, context or id at a historical key diverges with no new effect; declared failures resolve with error rows (Pi's `finishRow`: no hidden name), refusals reject; Pi's `countImages` and unshown-image note, counted once per call also when a rerun reattaches. Memory (state copies), SQLite, SIGKILLs and reopened SQLite. [Tools](durable-tools.md#paid-model-call-recovery-and-images-de38b6) |
| Durable code mode in the hosts (DE38c1) | The durable hosts install the `codemode` unit (tool, hidden model tools, section) with the host's model catalog and native transports: the ordinary routes where the ordinary session registers code mode (`--tools`, `defaultTools`, a `codemode` MCP server with `autoEnableCodemode`; the SDK with `CodemodeOptions`), the explicit hosts for a `codemode` MCP server. `models=False` leaves the `models` functions and their description out; a missing runtime or a workspace tool with one of the unit's names installs nothing; `codemode.mode: "only"` refused until DE44zb, which binds it (the direct tools scripts call are not offered to the model). Scripts through headless and RPC, SQLite reopened. [Tools](durable-tools.md#durable-code-mode-in-the-hosts-de38c1) |
| Codemode models comparison (DE38c2) | Phase `codemode-models-v1` runs Pi's seven `codemode-models.test.ts` cases and the generic-global restart trace in the pinned Node; native runs the same scripts in Python on Memory and SQLite and equals Pi's capture (results, rows, stopped waiters, request counts and the high-water mark of four, image note, structured errors, redaction, per-child spend) under five declared projections, with every other DE38 difference recorded one by one and three negative controls reported. A live probe calls each paid operation when OpenRouter auth is configured (skipped on studio: none). DE38 is closed; P39 closes with the integrated gates ([DE38c2](specs/2026-12-09-durable-de38-slices.md#de38c2-decisions-2026-12-12)). |
| Codemode output evidence (DE37d) | Phase `codemode-output-v1` runs Pi's `formatResult` over 31 layout cases with Pi's limits and the native bound; native `format_result` equals it under three declared projections (`error-label`, `cut-boundary`, `images-shown`). The native fixture `codemode-journal-v1` gains a script with a store write, a call row, an image and a cut output; the two codemode manifests replace `result-and-store` with five declared differences. P38 passes at branch level. [Tools](durable-tools.md#the-durable-codemode-result-de37c) · [Reference](durable-reference.md#codemode-output-comparison-de37d) |
| Execution environment: local files (DE32b1) | `durable.env` ports Pi durable's environment types (`Ok`/`Err` results, `FileError` codes, `FileInfo`, readers) and `LocalExecutionEnv`'s file system: Node's path resolution, text as Node decodes and encodes it, binary readers that keep the opened file after a rename and scan lines with DE32a's scanner, paging directory readers, truncate, flush, rename, temp files. Pi's conformance cases for readers run on it. DE32b2 gives every tool call (`DurableToolContext.env`, `require_env`) and prompt input (`PromptInput.env`) the environment of `Conversations(env=...)`, built from the conversation's `cwd` as the call runs. The shell, the remote adapter, watches and listing are DE32b3–b7. [Environments](durable-env.md) · [Work order](specs/2026-12-08-durable-de32b-slices.md) |
| Execution environment: local files and shell, fake remote, watches (DE32b1–b5) | `durable.env` ports Pi durable's environment types (`Ok`/`Err` results, `FileError` codes, `FileInfo`, readers) and `LocalExecutionEnv`'s file system: Node's path resolution, text as Node decodes and encodes it, binary readers that keep the opened file after a rename and scan lines with DE32a's scanner, paging directory readers, truncate, flush, rename, temp files. Pi's conformance cases for readers run on it. DE32b2 gives every tool call (`DurableToolContext.env`, `require_env`) and prompt input (`PromptInput.env`) the environment of `Conversations(env=...)`, built from the conversation's `cwd` as the call runs. DE32b3 adds the local shell: `exec` of a string or an argv with Pi's shell lookup, timeouts, cancellation, a process group per command, `cleanup`, and the raw-byte spill; Pi's exec conformance cases run on it. DE32b4 adds the fake remote: a child process serving files and commands over JSON lines under its own file-system id, with output windows (`skipped`) and `unknown` answers when it dies; every file and shell conformance case runs on it. DE32b5 adds `watch` on both adapters (polling, coverage established on return so a host watches before it loads, `overflow` and `failed` with Pi's directory limit) and the remote's `reconnect()`, after which every watch reports `overflow`; Pi's watch conformance cases run on both. The comparison is DE32b7. [Environments](durable-env.md) · [Work order](specs/2026-12-08-durable-de32b-slices.md) |
| Execution environment: bounded listing (DE32b6) | `env.list_files` on the local and the fake remote environment, as Pi's pi-env daemon lists: depth first in byte order, links listed not followed, `.git` and `exclude` names skipped, what git ignores inside work trees (parents' `.gitignore`, `info/exclude`, global excludes), `max_entries`/`max_bytes`/`timeout_ms` with `truncated`; Pi's listing conformance cases run on both adapters. [Environments](durable-env.md#bounded-listing-de32b6) · [Work order](specs/2026-12-08-durable-de32b-slices.md) |
| Execution environment: per-conversation environments and the comparison (DE32b7) | One environment per conversation (Pi example 28: a sandbox from a conversation document, a `fork: "initial"` fork without one until assigned), a task-owned child's calls on the child's environment, the host's `cwd` selection through DE31h; the pinned phase `env-conformance-suite-v1` compares Pi's `createEnvConformance` on `NodeExecutionEnv` with every native case on both adapters, case by case. No runtime change. [Environments](durable-env.md#one-environment-per-conversation-de32b7) · [Work order](specs/2026-12-08-durable-de32b-slices.md#de32b7-acceptance) |
| Telemetry contract (DE39a) | Explicit spans, propagation, metrics, adapter conformance and the captured Pi durable v1 schema. [Telemetry](durable-telemetry.md) |
| Tagged reports (DE39b) | `durable.reports` is Pi durable 1.5.0's report vocabulary: one `on_report` sink on the Session receives frozen `Report` values (`storage_failed`, `listener_error`, `task_faulted`, `task_interrupted` with `restarts`, `migration_failed`, `task_outdated`, `task_error`, `extension_error`, `host_error` with the callback), `TaskRuntime.report(error, from_=ReportFrom(...))` routes by source, `safe_report` and `safe_now` contain sink and clock failures. `SessionReport`, `Reporter` and `AgentSource.report` are gone. [Reports](durable-reports.md) · [Work order](specs/2026-12-08-durable-de39-slices.md#de39b-acceptance) |
| Submit spans and stored traces (DE39c) | Public conversation admissions record caller relations, commit events and listener reports. Submissions and generation tasks retain their propagation carriers across reopen. [Telemetry](durable-telemetry.md#conversation-admissions) |
| Phase spans (DE39d) | Every task phase is a `pi.durable.phase` span under its task's stored trace, `resumed` after reopen, with the scheduler's own `attempt`, an outcome and a fixed error status; tool phases name the resolved tool and the tool task's ID; checkpoint, replay and report events; compaction and subagent tasks join their creator's trace. [Telemetry](durable-telemetry.md#phase-spans) |
| Metrics and containment (DE39e) | Phase duration and the `tasks.active` gauge (created, loaded at open, ended, close, reopen; the label it counted in with); every adapter call contained as a `host_error`/`telemetry` report, a chaos adapter stores what NOOP stores. [Telemetry](durable-telemetry.md#metrics-and-their-lifetime) |
| Telemetry comparison and product reports (DE39f) | Phase `telemetry-v1` runs Pi’s telemetry and report tests on Pi and as native steps on Memory and SQLite; traces, events, measurements and reports match except the per-case declared differences. Headless (`--format text`) and TUI show each report as one content-free line. [Telemetry](durable-telemetry.md#differences-from-pi) · [Comparison](durable-reference.md#telemetry-comparison-de39f) |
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
on a shared host. Round 4 (2026-12-29) flushes test stores with
plain `fsync` instead of `F_FULLFSYNC`, shares one compiled code mode runtime
and removes waits that depended on the machine's load: a full run
with four workers took 32 instead of 39 minutes and 24 % less CPU time on a
busier machine.
[Measurements](specs/2026-11-30-test-speed.md#round-4)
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

The DE41 writer fence from `origin/wip/durable-de41-writer-fence-20261201`
(`b74e1cf9`, `9a88526f`) landed unchanged as `0d1b687c` and `c4fd4447`;
`33348b32` fixed both review findings. The lock root is the per-user
`~/.local/state/pipy/native-writer-locks/` (or `PIPY_NATIVE_WRITER_LOCK_DIR`),
not `/tmp`. Deleting a session open in another process is refused, and a
writer whose file is removed outside the fence fails with "native session
file was removed". The branch has nothing left to land.
[Writer fence](durable-legacy-migration.md#writer-fence)

The DE13 parent was accepted on branch evidence on 2026-12-10 (formal with the coordinator's integrated gate) and is no longer parked. Some historical blocked records lack enough
evidence to tell whether a tool acted. Automatic resume leaves them held
until a migration or verifier establishes what happened. DE13d landed the
shared read-only classifier of those records and its old-store matrix. DE13e
added `verify_blocked` / `pipy durable verify-blocked`, which moves a supported
stored receipt to its ordinary settlement unchanged, and one changed-catalog
frontier predicate for admission and resume. DE13f1 added the read-only
journal and effect-ledger readers with original attempt binding. DE13f2 settles the same child even if its parent aborts, and validates its
failed result through the scheduler, inspection and history readers. DE13g exposes
witness admission and nonce replay through the SDK and CLI. DE13h proves both
repair paths end to end through the CLI and SDK: interrupted adjudication on
actual DE12 and B stores, witness verification on current-producer journal and
effect-ledger exports. Actual B stores show the permanent hold. Whole P21
stays open for DE16, DE24 and DE31.
[Adjudication contract](durable-adjudication.md) ·
[Acceptance evidence](specs/2026-10-19-durable-execution-evidence.md#de13-parent-acceptance-2026-12-10)

## Next work packages

1. **DE16/P10: accepted on branch evidence (2026-12-10).** DE16a–n run on the
   ordinary scheduler on Memory and SQLite, and every checklist condition
   names passing tests, process tests included. DE31a/DE31b replay the
   literal invocation-bound handle submit (write and input draft); under D1
   it rejects at grant with no entry or submission. Queued and passive
   writes survive abort as in Pi, and DE19d withdraws queued inputs in
   scope. A writer that drops its guard and acts after host SIGKILL and
   takeover stays the explicit limit shared with Pi 1.5.0 (accepted
   2026-12-01). The acceptance and P10 become formal with the coordinator's
   `just test-full` and pinned reference chain on the integrated revision.
   [Acceptance checklist](specs/2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01) ·
   [Host-death evidence](durable-tools.md#closing-a-running-posix-bash-tool-de16i)
2. **DE17: accepted on branch evidence (2026-12-10).** Scheduler timers, sleeping
   reservations, host wake and provider recovery run on the DE16k–n
   scheduler. Reopen preserves the deadline, an interrupted request or poll
   is charged once (pinned Pi traces and SQLite SIGKILL), the restart limit
   bounds a charge that keeps being cut off, the poll handle is reused,
   cleanly closed work is resent within policy, and stale or early timers
   dispatch nothing. A saved poll that reaches dispatch without its
   deferred binding faults without a paid resend. A stored answer records
   the requested thinking level in its own field (U50), streamed and
   polled, beside the level used that replay reads. The acceptance and P08
   become formal with the same gate as item 1.
   [DE17 acceptance](specs/2026-11-30-durable-de16-remainder-slices.md#de17-acceptance-2026-12-09) ·
   [Acceptance evidence](specs/2026-10-19-durable-execution-evidence.md#de16-and-de17-parent-acceptance-2026-12-10)
3. **Connect submissions and runs (DE18/DE19).** Persist submission identity,
   inbox order and the input/run/generation link, including retries.
   **Accept** when two inputs survive reopen, a retry of the first after the
   second arrives projects onto its original run, and duplicate submission
   creates no second run. **Risk:** inferring ownership from arrival order
   can attach an answer to the wrong prompt. DE18a replays an initial admission by request ID. DE18b persists submission IDs and run membership, and settles every placed input with the ordinary answer. DE18c exposes committed status and cancellable waits after reopen. DE19a persists private inbox admission and withdrawal. DE19b places queued writes and selected users at the postTools and final boundaries, starts successor runs in the same commit and records a queued reset after tools as `runFailure`; busy product admission stayed gated there (DE43c3 opens it, below). DE19d ends failed, aborted and faulted runs with `runFailure`, applies `afterFailedRun` and withdraws queued inputs on abort. DE18d shares one admission between product submit and an internal in-commit admission (own transaction, before its first table write), adds `when_idle="reject"` and idle-only `submit_continue()`, which places kept items first; a context with nothing to answer ends `nothing_to_answer` through the failed-run path without a request. DE19c links each operator retry to its run in the audit commit, cuts its request at that run's boundary and records its outcome as an attempt. [Submission and inbox work orders](specs/2026-12-01-durable-de18-de19-slices.md)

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
DE45a froze the audit inventory: one worksheet classifies every pinned
export, registrar case and registration, P01–P43 and U01–U61, and fixes the
DE45 workloads, cuts and budgets before any sample is taken.
DE45b audited P01–P13 and P29 against the pin: every Pi phase passes after
a repair of the task-runtime harness, and the admission cuts recover the
same state on SQLite and portable JSONL.
DE45c audited P14–P26 and P30–P32: after DE45c-R1 repaired the headless,
details and reporting harnesses (their three Pi phases pass), six rows held
and ten stayed open with owned gaps at that point (U61, U49, afterTool on
abort results, overlapping parallel tools, the pending live path), and the
effect cuts after the intent and after the receipt recover on SQLite and
JSONL.
DE45c-R2 repaired P18/P19's behaviour gaps: pi-ai 1.5.0's U61 classifiers
(labelled at the HTTP edge), retries counted at the transport, provider-
reported cost totals and tool usage settled into `pi.usage.tools`.
DE45c-R3 closes P20: tool arguments are coerced and refused as pi-schema
does. DE45c-R4 closes P25: a tool task's abort settles its result through
`afterTool`, and `beforeProviderRequest` stays off compaction requests.
DE45c-R5 closes P18 and P19: `stream.maxRetries` is frozen with the request
and retried inside one attempt as pi-ai does (Codex and server wait headers
declared), and extension tools report usage.
Ten of the sixteen rows now hold; six stay open (overlapping parallel tools,
nested-call usage, the pending live path and DE45h's evidence). DE38b4
closes P23's nested-call usage gap, so eleven hold and five stay open.
DE45d audited P27, P28 and P33–P40 against the pin: nine Pi phases and
the environment trace pass, and all ten rows hold with declared
differences. The `wasi-journal` cuts recover in fresh writer and reader
processes with the real guest, each tool once, and record Pi's codemode
replay telemetry. Planted synthetic secret, prompt and output sentinels
stay out of reports, telemetry, workflow files, the store's credential
bytes and the committed evidence. The store, spill and staging files stay
owner-only.
DE45e audited P41 and P42 on the released default: every ordinary entry
point, killed mid-run in a child process without the variable, refuses a
second writer and resumes exactly once on the next writer; `--no-session`,
the `0` rollback and the legacy output comparison hold. DE45e2 closed
DE45e-F1: the six DE45c `progress-and-ownership` cut points and P27's
deferred kills now recover in a fresh writer process and reopen in a fresh
reader process, each with its exactly-once counts.
[DE45 work order](specs/2026-12-09-durable-de45-slices.md)
DE45a2 recorded same-host baselines on the pre-switch build for the budget
cells without an absolute ceiling (DE27f write tail, DE28f publication,
fanout reopen), counting only samples with a low load and no other
heavy-slot command beside them: all 16 cells are baselines (the SQLite
16 MiB publication cell since DE45q, 2026-12-15), and the WASI journal cells,
DE38 and DE44h are pending with their owners.
[Baselines](durable-reference.md#same-host-budget-baselines-de45a2)
DE45f added the D1 comparison: a conc probe on the pinned Pi source, the
same snapshot with a serial-admission control (`MAX_OUTSTANDING` 1) and
pipy's kernel run, with the fixed decision rule and correctness checks;
abort, observer failure and close during a held storage call hold under
D1. DE45q measured the decisive cells on atlas: grouping gains Pi 8.1%
(one tool) and 6.4% (three tools) over its serial control and pipy waits
for the storage line 0.06% and 0.03% of run time, so D1 is not replaced;
it is retained once DE45g's budgets pass (the two 16 MiB cells are open); 61 of 80 grid cells stay pending.
[Group commit](durable-reference.md#group-commit-comparison-and-d1-de45f)
DE45g added the budget acceptance audit: count and ceiling cells run on
any host with load recorded, 15 of 20 pass; U19 (DE45g-F1, F2) and
progress (F3 message cap, F4 SQLite generation CPU) fail, and the 16
baseline-relative cells wait for a quiet atlas window. The supported load
is 16 watchers and 16 MiB per conversation.
[Budgets](durable-reference.md#budgets-and-acceptance-de45g)
DE45g2 closed DE45g-F1 and F2: scheduler transactions read the scheduler's
record mirror instead of scanning tables, ended chains leave it, and U18,
U19 and fanout pass (98 reads per warm run, the same 7 rows amid 0 to
1,000 idle conversations).
[Scheduler repair](specs/2026-12-09-durable-de45-slices.md#de45g2-scheduler-repair-of-f1-and-f2)
DE45g3 closed DE45g-F3 (an answer of any length completes whole, as in Pi)
and narrowed F4: SQLite no longer replays a document's deltas per partial;
a shared per-partial document term keeps the 1,000/2,000-chunk generation
ratio above 2.5 (open, later document-values slice).
[Generation repair](specs/2026-12-09-durable-de45-slices.md#de45g3-generation-repair-of-f3-and-f4)
DE45g4 closed gap DE45g-G1: shell spill files and nested image results
are driven on Memory and SQLite, every cap holds, and finishing or closing
releases the spill. F4 is closed as an accepted limit: a documented
per-partial service envelope (about 4 container visits per 4 KiB block).
[Spill caps and F4 envelope](specs/2026-12-09-durable-de45-slices.md#de45g4-spill-and-nested-image-caps-and-the-f4-envelope)
DE45q measured the relative budget cells on atlas: 13 of 16 pass within
1.25x of the pre-switch baselines, the 32-task reopen to the first runnable
task fails at 1.3x (DE45g-F5, open, a reopen-path repair before DE45h) and
the two 16 MiB publication cells stay pending-quiet; on a quiet host the
SQLite progress cell passes and Memory fails F4's accepted CPU ratio.
[Quiet-window measurements](specs/2026-12-09-durable-de45-slices.md#de45q-quiet-window-measurements-on-atlas)
DE45g5 compared F5's reopen path with the pre-switch build by deterministic
counts: the candidate does less work (88,019 against 212,935 calls), and
the open's second scan of both tables is gone (50,520 calls). F5 and the
Memory 16 MiB publication cell stay open until the next quiet atlas
window measures the repaired build.
[F5 repair](specs/2026-12-09-durable-de45-slices.md#de45g5-reopen-repair-of-de45g-f5-and-the-16-mib-drift)
DE45g6 removed the 65,536-character cap of a tool's result (DE45g-F6,
closed): Pi has none, its durable harness bounds the output with the
tool's limits; a larger result now completes on both paths.
[Result cap](specs/2026-12-09-durable-de45-slices.md#de45g6-the-tool-result-value-cap-f6)
DE45q2 measured DE45g5's build on atlas: the 32-task reopen passes
(21.0 ms against 19.6 ms, 1.07x) and closes DE45g-F5; the two 16 MiB
publication cells stay pending-quiet (atlas rebooted and stayed loaded),
four more DE45f cells change nothing, and D1 is retained once they pass.
[Quiet window after DE45g5](specs/2026-12-09-durable-de45-slices.md#de45q2-quiet-window-measurements-after-de45g5)
DE45h reconciled the audit: every P ID once, every in-scope bridge row
evidenced, P16/P24/P26's evidence gaps closed and the post-abort-write
control repaired. DE45 is not complete: the live path, P22's overlapping
rounds (DE25e), the 16 MiB cells and the D1 record, the WASI
journal-delivery cell, the pinned reference chain, Linux PTY and the
integrated gates stay open.
[Final record](specs/2026-12-09-durable-de45-slices.md#de45h-status-and-final-record-2026-12-16)
DE25e then closed P22's overlapping rounds: a parallel round's calls run
concurrently (at most 8), so P22 holds with that declared bound, the
call-order live tool events and one-at-a-time rounds in awaited child
conversations as its declared differences.
DE45h3 closed Linux PTY (45 passed in a Linux container) and ran the
pinned reference chain on `c85357ce` with the official Node 26.13.0.
DE45b passes whole. The chain stays open for DE45h3-F1, the completed
phase's fresh-process attest after DE44zl's lazy imports, and for a
studio `fseventsd` blocker in Pi's own watch cases.
[DE45h3](specs/2026-12-09-durable-de45-slices.md#de45h3-pinned-reference-chain-and-linux-pty-on-the-integrated-sha)
DE45h4 repaired DE45h3-F1: the checkpoint, generation, tool and completed
attests share the lazy-import check of DE45b-F1/DE45c-R1. The DE45b/c/d
chains then passed whole on atlas (Pi's watch cases included), which
closes the pinned reference chain. The integrated gates must run again on
the revision that carries the repair.
[DE45h4](specs/2026-12-09-durable-de45-slices.md#de45h4-repair-of-de45h3-f1-and-the-chains-on-atlas)
DE45g7 added the WASI journal-delivery budget cells (100 and 1,000
deliveries after SIGKILL of the real pinned guest) as relative cells of
the fanout row; both are pending-quiet until a night run on atlas takes
the baseline on `ae866625` and five quiet candidate samples.
[WASI cells](specs/2026-12-09-durable-de45-slices.md#de45g7-the-wasi-journal-delivery-budget-cells)
DE45q6 measured a night window on atlas: both 16 MiB publication cells
pass (Memory by its paired repeat, 1.24x; SQLite 1.12x), so DE45g's
budgets pass and D1 is recorded as retained; the WASI 100-delivery cell
passes (1.66 s against 5.74 s), the 1,000-delivery cell has two of five
baseline samples (two hours each) and stays pending-quiet, and 30 of 80
DE45f cells are measured, none qualifying.
[DE45q6](specs/2026-12-09-durable-de45-slices.md#de45q6-night-quiet-window-on-atlas)
DE45q7's second night added one quiet 1,000-delivery baseline sample
(three of five; three more samples ended noisy) and 17 DE45f cells (47 of
80, none qualifying).
[DE45q7](specs/2026-12-09-durable-de45-slices.md#de45q7-second-night-quiet-window-on-atlas)
DE42 has started: `pipy durable tui` drives one store from the ordinary
terminal UI, painting committed facts through the existing reducer and
renderer. Killing it during a tool call and reopening shows one result on
the right run and a usable next prompt (PTY test, macOS). Step 5 covers a
retry of A after B and a kill at a stored stream partial; subagent,
picker and tree switching wait for durable capabilities. Migrated stores keep
refusing input (coordinator decision 2026-12-02). DE42t draws a running
tool round as the ordinary TUI does (pending rows with committed progress,
nested calls, a subagent call's child), live and once after a reopen.
DE42u1 adds `/fork` and `/clone` and paints forked stores (inherited
history as restored rows). DE42u2 adds the read-only `/tree` listing and
a prompt picker for bare `/fork`. Escape aborts the executing run through
the product's `abort()` (DE43c4). The remaining slices are DE42u3–u7
([follow-ups](specs/2026-12-09-durable-de42-followups.md)).
[Opt-in durable TUI](durable-tui.md)
DE43 has started: a synchronous durable SDK serves the same store, and a
store killed in one mode during a tool call finishes in the other.
`pipy durable rpc` (DE43b) serves the ordinary RPC framing from the store,
with events from committed facts keyed by `durableKey`; a killed RPC process
hands its run to the next one without a repeated effect.
[Durable JSON/RPC](durable-rpc.md) DE43c2 exposes keyed `steer` and `follow_up` on an active run in RPC and both SDKs.
DE43c3 adds busy `prompt`, SDK `submit` and host-commit admission. DE29h serves
manual compaction. DE43c4 adds `abort` on RPC and both SDKs (the host's conversation abort now reaches a bare generation root); retry abort keeps refusing `incompatible`. DE43c5 makes configuration durable on RPC and both SDKs (a settings document read at the inbox boundaries and at prepare; a model change rebinds the header selection while nothing is live). A read-only viewer (DE43d,
option A) reads a store beside its live writer without the lease.
[Read-only viewer](durable-viewer.md) The host commit (DE43e,
`commit(callback)` on both SDKs) admits with `host.` document writes and
display-only entries in one commit. DE43f: `pipy durable rpc` answers
`bash` as `--mode rpc` and records it as a display-only `bashExecution`
entry (also before the first prompt, as Pi allows), which RPC, the TUI, both
SDKs and the viewer show; a run's bounded tool output is the same committed
result in every mode. The DE43f crash test checks that no process survives
in its temporary workspace. DE43g: one store handed TUI → RPC → sync SDK → TUI
and SDK → RPC → TUI → SDK, with a SIGKILL in a tool call in every killed
mode, ends with every prompt, answer and record once and no repeated
effect. DE43d2: `pipy durable rpc --read-only` and `pipy durable tui
--read-only` serve and paint a store beside its writer through the viewer,
from polled committed states; every write command refuses `read_only`.
DE43f2: the running tool round (progress, nested calls, a subagent call's
child) is in the completed view (`tools`, `nested_tools`, Pi `pi.live`) and
in RPC's `tool_execution_start`/`update`/`end` events as it commits.
[DE43 work orders](specs/2026-12-02-durable-de43-slices.md)
DE44a: the `PIPY_DURABLE_DEFAULT` switch, an activity marker ranking SQLite
sessions, passive discovery of both kinds (routes resolved; a snapshot the writer
re-checks, with documented limits) and one selection table; ordinary entry points adopt it in DE44c–f, children in
DE44a2. Ordinary file forks publish a self-contained message prefix before opening the child. A child binds the same tools as its lifetime and a fork or clone copies its parent's tool stops (DE44i).
The terminal picker edits both file kinds and checks SQLite edits under the writer lease. [Ordinary session selection](durable-session-selection.md)
DE44b: `pipy durable migrate stage|validate|activate|reverse` runs the DE41
operations for one session resolved through the DE44a selector, with fixed
refusal codes and no session content in its output.
[Migration command](durable-legacy-migration.md#command)
DE44c: the ordinary SDK factories select through it; under `1` a session
without a tree is an ephemeral durable product on Memory (a
`DurableProviderProfile` as `provider`; model tools since DE44i), and an exact store path opens
durably under either value; unbound capabilities refuse by name
(`DurableOrdinaryUnsupported`). [Ordinary SDK](sdk.md#ordinary-sdk-under-the-durable-policy-de44c)
DE44d: ordinary `-p`, stdin and `--mode json` select through it too; under
`1` a new session is a born-durable SQLite store (Memory with
`--no-session`) on the DE44c binding, and unbound flags refuse by name.
[Headless](durable-headless.md#ordinary-print-and-json-under-the-durable-policy-de44d)
DE44e: ordinary `--mode rpc` selects the same way and serves a durable
selection (a new store under `1`, Memory for `--no-session`, any existing
store) with the DE43 RPC server; an explicit catalog model is required
(`--no-tools` too until DE44i), other unbound flags refuse by name.
[Ordinary `--mode rpc`](durable-rpc.md#ordinary-mode-rpc-under-the-durable-policy-de44e)
DE44f: interactive `pipy` selects the same way and drives a durable
selection with the DE42 terminal session; `-r` opens one picker
over both kinds, a migrated session paints its imported branch once, and
`-ne` is required (`--no-tools` too until DE44i; neither since DE44l).
[Plain `pipy`](durable-tui.md#plain-pipy-under-the-durable-policy-de44f)
DE44g: a cross-mode rehearsal hands a fresh store and a migrated session
between `pipy`, `-p`, `--mode json`, `--mode rpc` and the ordinary SDK as
separate processes under `1`, with a competing writer (now refused `busy`),
a passive viewer, kill-switch reopens and `migrate reverse`. Limit 8: the
same workflows ran once against `openai-codex` (`gpt-6-luna`, opt-in
`test_adoption_rehearsal_live.py`, content-free receipt
`de44g-live-receipt-v1.json`); every mode held live, and the one difference
(reverse export refused a reasoning answer's `thinkingLevel`) is fixed.
[Rehearsal](specs/2026-12-09-durable-de44-slices.md#work-orders-and-acceptance)
DE44j: a migrated session's imported branch also leads RPC `get_messages`,
the ordinary SDK's snapshot and both read-only viewers, read without
writing; JSON and print show no earlier history, as Pi.
[Imported history on every view](durable-legacy-migration.md#imported-history-on-every-view)
DE44i: the ordinary entry points bind the built-in tools (`--no-tools` none)
with the ordinary loop's stops stored in the session (50 invocations per
run, a failed run on the third malformed call in a row), a declared
difference from Pi; extensions and MCP stayed refused (`-ne`) until DE44l.
[Ordinary tool stops](durable-tools.md#ordinary-tool-stops-de44i)
DE44k: `pipy durable migrate stage` stores the same stops in the stage's
creation commit, so the ordinary routes run the built-in tools on a
migrated session; the rehearsal's migrated path runs one tool call per mode.
DE44l: the ordinary entry points bind the ordinary tool catalog (built-in,
extension and MCP tools under the ordinary tool flags and `defaultTools`)
through the explicit host's adapters, and `migrate stage` binds the same
catalog; extension hooks and commands still refuse (code mode binds since
DE38c1), and a session using them does not reverse yet (DE44h
blocker; children since DE44q).
[The ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)
DE44m: settings and resources resolve as on the ordinary routes: each
start's system prompt and tool budget are stored when the store opens
(Pi's `configure`), skill and template commands expand, `--api-key` is a
runtime key, RPC uses the settings' defaults, trust flags and `--models`,
the SDK takes `settings` and every resource option. `--input-runtime`
stayed a DE44h blocker until DE44w.
[DE44m](specs/2026-12-09-durable-de44-slices.md#work-orders-and-acceptance)
DE44n: RPC `prompt`/`steer`/`follow_up` admit `images` under the ordinary
image limits; the user message stores them as Pi does, also after a kill
between admission and the provider call. DE44o: as Pi, every request whose
history holds the message sends its images, on every provider wire, with
Pi's placeholders for blocked images and models without image input.
[Images on the durable RPC](durable-rpc.md#images-de44n)
DE44p: another tool selection, a missing or changed MCP server or a
changed extension declaration no longer refuses `tools` on the ordinary
routes; the catalog is taken at the next run boundary as Pi takes the
current tools, and a recovered run keeps its own.
[The ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)
DE44q: a fork, clone or startup `--fork` copies its parent's context at
the fork entry, as a Pi durable fork starts with it: tool calls with
their results (a cut call gets Pi's missing result), a compaction's
summary and kept entries, a migrated store's imported branch and summary,
an agent's prompt-section rows; labels are not copied. The child's next
request is proven equal to the parent's before it is published. The
ordinary RPC answers `get_tree` and `get_entries` in Pi's shape.
[Children](durable-session-selection.md#children-and-picker-edits-de44a2)
DE44s: the durable terminal takes busy input as Pi's interactive mode does
(Enter steers, Alt+Enter queues a follow-up, Alt+Up and Escape take the
queue back into the editor) through the product's busy admission, shows the
store's queue, and draws the run's held streamed partial until the
committed answer replaces it.
[Busy input and streaming](durable-tui.md#busy-input-and-streaming-de44s)
DE44r: a branch with the ordinary loop's prompt sections and tool
declarations stages with extension and MCP tools; the agent's sections
carry the ordinary names, so it adopts the imported state, and reverse
exports its system rows. A child of such a store binds the agent its
parent binds and sends the parent's request.
[Imported system state](durable-legacy-migration.md#imported-system-state-de44r)
DE44u: plain `pipy` under the durable policy resolves project trust as the
ordinary TUI does (the startup question, `project_trust` hooks with the
terminal's UI, the same saved decision, the untrusted warning and
`/trust`), and every ordinary durable route activates the global
extensions once, finalizing the `project_trust` decision's batch.
[Project trust](durable-tui.md#project-trust-de44u)
DE44t: `@path` and `@image:` references resolve on every ordinary route
as in the ordinary loop: the excerpt text is a private record of the
submission that every request of the input's run sends, also after a
kill, a retry or a reopen; later runs and every view see the typed text;
`@image:` images are stored user images.
[Input references](durable-generation.md#input-references-de44t)
DE44w: `--input-runtime` other than `auto`, or no terminal, runs a
line-mode REPL over the same durable session (the ordinary rule), with
the ordinary input adapters and line-mode renderer; Ctrl+C aborts a run.
[Line mode](durable-tui.md#line-mode-de44w)
DE44v: the ordinary durable routes run extensions' `tool_call`,
`tool_result` and `input` hooks (kept by the intent, the receipt and the
admission; rerun on recovery only before that commit, as Pi durable) and
their commands; hooks for other events refuse `extension_hooks` by name.
[Ordinary extension hooks](durable-hooks.md#ordinary-extension-hooks-and-commands-de44v)
DE44z: the ordinary durable routes also run the lifecycle observers and
the session gates; `before_agent_start`, the provider request and header
hooks and `mcp_servers_change` still refuse.
[The other events](durable-hooks.md#the-other-events-de44z)
DE44za: the durable terminal and its line mode draw extension tools'
calls with the extensions' renderers; a model of a provider an extension
registers refuses `extension_providers` by name; `/mcp`'s status and
usage run in print, JSON and line mode; the four remaining hook events
still refuse.
[Extension renderers, providers and messages](durable-hooks.md#extension-renderers-providers-and-messages-de44za)
DE44zd: a model of a provider an extension registers runs on the
extension's provider on every ordinary durable route (a checkpoint family
rebuilt per attempt from the factory the catalog binds; a committed answer
is never requested again); the provider request and header hooks and
`/mcp` in the editor, RPC and the SDK and its changing forms still refuse.
[Extension providers](durable-hooks.md#extension-providers-de44zd)
DE44x: a startup `--fork` whose child binds an agent adopts a branch's
system messages as a migrated store's seed does, and a migrated branch
written before system messages reverses after extension or MCP use (no
system message moves ahead of imported history).
[Imported system state](durable-legacy-migration.md#imported-system-state-de44r)
DE44y: the ordinary durable routes bind MCP resource tools (the ordinary
declarations and results), extension tools that declare `reaches_tools`
(each reached call a keyed nested call, never rerun once committed) and
deferred tools a selection names (declared from the start); a tool with
`prepare_loadout` still refuses `reaching_tools`.
[The ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)
DE44zb: an extension tool with `prepare_loadout` is presented as the
ordinary loop presents it (descriptions, hidden declarations callable by
tools only), `codemode.mode: "only"` and a `--tools` pattern bind code
mode, and an extension's code-mode tool `tool_search` could load is bound
deferred; a presenter beside `tool_search` with tools to load or beside
durable code mode still refuses `reaching_tools`.
[The ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)
DE44zc: the ordinary durable routes run `before_agent_start` hooks once per
prompt that starts a run; the prompt they leave is the run's system record,
stored by the admission (recovery never reruns them, a boundary's run keeps
it), and `mcp_servers_change` where the ordinary session fires it; both
refuse by name beside the built-in MCP. `generation_context.py` holds the
request context derivation moved out of `generation.py`. Extension
messages stay dropped.
[`before_agent_start` and `mcp_servers_change`](durable-hooks.md#before_agent_start-and-mcp_servers_change-de44zc)
DE44zf: a custom message an extension sends with `deliverAs: "nextTurn"`
is a durable record (`pipy.custom-message`, its model the user message the
ordinary conversion makes) that the admission of the next run places after
its prompt; every later request carries it, a committed one is never
placed again, its message renderer draws it. Other routings and
`send_user_message` still drop with a notice.
[Extension messages](durable-hooks.md#extension-messages-de44zf)
DE44ze: the ordinary durable routes run `before_provider_request` hooks
in the generation's prepare and save the request they leave (a committed
request never runs them again; withheld tools stay out of the answer's
calls and its nested calls), and `before_provider_headers` hooks per HTTP
request, the compaction's summary request included, never stored.
[Provider request and header hooks](durable-hooks.md#provider-request-and-header-hooks-de44ze)
DE44zg: steers, follow-ups, `triggerTurn` messages, `send_user_message`
prompts and a command's `ctx.send_message` run in the ordinary queue order,
steers through the product's steer admission, follow-ups continuing the
run they waited for, prompts as runs of their own; a custom input is a `pipy.custom-message` record that is its run's
input. A message without a routing still drops by name; request parity
of extension steers and follow-ups with the ordinary session is not
proven (DE44zg limit 4). An unpaired
surrogate no longer stops the RPC output.
[Extension inputs](durable-hooks.md#extension-inputs-de44zg)
DE44zh: `/mcp` and its changing forms run in the editor (the manager
view), RPC (the `extension_ui_request` dialogs), the SDK and line mode; a
changed server's tools are bound again within the lifetime and taken at
the next idle admission (a changing form refuses while a run is live or
queued). RPC `get_available_models`, `cycle_model` and
`set_model` list and switch to an extension provider's models the ordinary
RPC lists. A tool with `prepare_loadout` beside `tool_search` with tools to
load, beside durable code mode or as an SDK caller's own still refuses.
[`/mcp`](durable-hooks.md#mcp-de44za)
DE44zi: the extension inputs send the ordinary session's requests: each
is a run of its own once the conversation is idle, meets the `input`
hooks and references (its run sends the hooks' text, the history keeps
the text sent) and its run's `before_agent_start` hooks, and the ordinary
agent loop's retained handoff keeps its order; a test compares both
routes request by request. A command's `ctx.append_entry` is a
display-only `pipy.custom-entry` record that no request carries, its entry
renderer draws and RPC lists as Pi's `custom` entry. A custom message
without a routing keeps its named drop (the ordinary session sends it only
after a resume).
[Extension inputs](durable-hooks.md#extension-inputs-de44zg)
· [Custom entries](durable-hooks.md#custom-entries-de44zi)
DE44zj: a tool with `prepare_loadout` beside `tool_search` with tools to
load presents each round again (the saved request records it), beside
durable code mode merges with code mode's presentation (without its
`Codemode:` lines) and as an SDK caller's own tool runs as in the ordinary
SDK; beside both code mode and loadable tools, a presenter that changes
`codemode` and a caller's `reaches_tools` still refuse.
[The ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)
DE44zk: the editor's `/model`, `/login`, `/logout`, `/settings` and its
model and thinking hotkeys act as in the ordinary editor on the durable
terminal and line mode; each model or thinking change is the durable
model switch RPC `set_model` makes (stored, from the next run on). A first
start without a configured provider starts without a store until `/login`
and `/model` chose a model; a reopen runs on the stored model. `/reload`,
`/export` and `!` lines keep their named notice.
[Models, sign-in and settings](durable-tui.md#models-sign-in-and-settings-de44zk)
DE44zn: `/export` (HTML and JSONL from the store's messages, a migrated
store's from its reverse export), `/share` and `/reload` (settings,
keybindings, resources and models read again, the composed start stored
for the next run; extensions and MCP servers kept) act as in the ordinary
editor on the durable terminal and line mode; `/import` refuses by name.
[Export, share, import and reload](durable-tui.md#export-share-import-and-reload-de44zn)
DE44zm: `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
`/scoped-models` act as in the ordinary editor and line REPL on the durable
terminal: the last answer and the session block are read from the store,
a `/thinking` level is the durable switch (stored, from the next run on),
`/scoped-models next`/`prev` the DE44zk model cycle.
[Copy, session, hotkeys, changelog, thinking and scoped models](durable-tui.md#copy-session-hotkeys-changelog-thinking-and-scoped-models-de44zm)
DE44zl: `!` and `!!` lines run on the durable terminal and line mode as in
the ordinary editor (also a positional one); the result is committed
before it is shown, a `!` line as a `pipy.bash-execution` record whose
model is the ordinary user message (every later request, a clone and a
reverse migration carry it), a `!!` line as RPC `bash`'s display-only
`bashExecution` record.
[Shell lines](durable-tui.md#shell-lines-de44zl)
DE44h: the released default is the durable policy. With
`PIPY_DURABLE_DEFAULT` unset every ordinary entry point creates a durable
session; `0` is the operator rollback for new sessions, and existing
sessions follow their binding under every value. Every remaining named
refusal is listed with its owner and the reason it ships
([DE44h refusal table](specs/2026-12-09-durable-de44-slices.md#de44h-refusal-table));
none blocks. DE45 audits the switch on the integrated revision.
[Durable sessions by default](sessions.md#durable-sessions-by-default)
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
  TUI would need a new owner decision. Retain the historical checkpoints and a
  single persistence authority. Measure group commit at DE45.
- **Follow the current Pi release.** On 2026-12-28 the owner withdrew the
  earlier "retain the Pi 1.5 pin": pipy durable is to match the newest
  published release. The [1.12 bridge](specs/2026-12-28-durable-release-1.12-bridge.md)
  lists what is ported and what is missing. The comparison executes 1.12.0.
  `just durable-upstream` shows the distance.
