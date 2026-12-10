# Durable parity gaps at Pi 1.5.0

Snapshot of `origin/main` at `59e8900e`, 2026-11-30. All 43 criteria remain **OPEN**. The rows below credit bounded deliveries on main, including work that landed after the ledger's original status table. Closure requires the native tests, pinned comparison, review and delivered revision for the whole criterion. The target is Pi `f9a26365568127461c47a07a37dcb42c140a3ac5`. [Acceptance ledger](2026-10-19-durable-execution-evidence.md#parity-status) · [Contracts and owners](2026-10-19-durable-execution-plan.md#4-traceable-parity-matrix) · [Release bridge](2026-11-03-durable-release-1.5-bridge.md)

The delivery order remains R15-4, the DE16 remainder, DE17 retries and wakeups, DE18 submissions, then DE19 inboxes. DE16d is a checkpoint candidate. The proposed DE16 remainder plan puts DE16f–i after their individual prerequisites while DE16e awaits its fairness decision. DE16j–n need its descendant-marking primitive. R15-4 and DE16g/h share the Session and scheduler files. D1 keeps the Session line held through storage and publication with one batch per call. [Delivery order](2026-10-19-durable-execution-plan.md#5-delivery-order-and-reviewable-slices) · [Checkpoint status](../durable-plan.md#parked-work)

“Now” names a 2–4 hour evidence or test slice specified below. “Wait” means the next identified behavior change needs its owner or would overlap the active writers. The estimates exclude review and full-suite time. An upstream-only capture can supply expected observations while the native half is still missing. No proposed slice advances a parent delivery gate.

## P01–P43 on main

| Criterion | Delivered on main | Missing observable behavior or evidence | Closure owner(s) | Now |
| --- | --- | --- | --- | --- |
| P01 Atomic commit and adoption | DE02–04 deliver guarded transactions, revoked drafts and atomic adoption. R15-3 (`32fe8d2c`) delivers stored prefixes, receipts and writer failure handling. | After a stored commit's own observer throws, host listeners must still receive it. Prove error precedence, report kind and tagged Session end under D1. | R15-4 over DE02–04, D1 throughput review at DE45 | Wait |
| P02 SQLite | DE03 (`2dba6008`) compares reopen, migration refusal, indexed scans and current bases. DE04 adds current deltas and checkpoints. | Reconstruct a document at each addressable sequence and retain its needed bases/tails across reclamation and reopen. | DE27 | Batch copy |
| P03 Alternative stores | DE02 Memory and R15-3 Memory/SQLite share batch conformance. Document copy still refuses on both. | Batch copies must see earlier changes. JSONL needs sidecars before the marker batch, recovery of torn tails, rejection of confirmed corruption, reclamation and fsync evidence. | DE27 for copy, DE40 for JSONL | Batch copy |
| P04 Typed documents | DE04a (`e6c1239d`) supplies scoped singletons/families and retirement. DE04b (`9ce014d1`) adds checkpoint/unload. The 1.4 bridge made checkpoint policy mandatory. | Compare rewindable incarnations, checkpoint tails and reads across retirement/recreation at historical points. | DE27 | Wait |
| P05 Migration, fork and cache | DE04 reads and unloads current documents. DE03 supplies storage sequences. | Access-driven migration, detached as-of reads, preservation of unknown definitions on fork, bounded retention and pinning only while a watched address exists. | DE27, DE28 for watches, DE30 for forks | Batch copy (historical read only) |
| P06 Task recovery | DE05 (`753802aa`) persists intent, phase and first-writer memo, recovers without dispatch on open. DE14b and R15-2 cover bounded migration, orphan and restart outcomes. | Complete the DE14 recovery cases across changed definitions and abort/orphan outcomes. Verify repeated reopen preserves effects, memos and terminal state across those cases. | DE14 over DE05 | Wait |
| P07 Definitions and restarts | DE14b1–b7 supply cold migration, idle publication and bounded root orphaning. R15-2 (`b5446172`, `c5ed6cf0`, `f267c4f0`) delivers visible built-in/generic restart-limit endings. | Active definition handover, removal/reinstall and blocked-to-runnable transitions with live work. Distinguish orphaning from running an abort handler on owned work. | DE14, DE16 for owned abort, DE23 | Wait |
| P08 Sleep and wake | DE05 can pause dispatch. DE11's store-local wake signals product waiters. | Persist an absolute deadline, rearm on reopen, handle early/late timers and publish host active/next-due changes after adoption (U15). | DE17 | Clock |
| P09 Ownership and waits | DE15a–c (`2da6ee7a`, `a3c56fc8`) cover ordinary ownership, completing holds, allSettled and cycle checks. | Generic failFast must mark siblings and drain the wait set. Conversation ownership must respect background boundaries and keep children usable after completion. | DE15, DE16m, DE31 | Wait |
| P10 Cancellation and close | DE16a–c through `d2919cc8` mark and join eligible ordinary leaves. DE05 drains invocations on close. | Qualify waiting-leaf abort, then job-start fencing, wait cancellation, close during admitted storage, process cleanup, descendant drain, public abort, failFast and restart abandonment. | R15-4 observer order, DE16d–n under D1, replay submission cases with DE18/19 | Wait |
| P11 Submissions | DE02 stores submission rows and indexes request IDs. DE11 (`f5ed4ad2`) atomically admits one product input. | Concurrent request-ID dedupe/type conflict, status/wait/withdraw, stable settlement, idle-only continue and admission inside the caller's commit. | DE18 | Wait |
| P12 Inbox | DE11/12 admit one input. S6 (`5d0b618c`) refuses ambiguous retry attribution. | Persist run/input identity and select queued inputs in ID order across postTools/final boundaries, handoff, after-run tasks, passive writes and reset. | DE18 foundation, DE19, DE30 | Wait |
| P13 Failed-run settlement | DE07/11 record a single run's outcome. R15-2 gives generation a visible restart-limit ending. | Persist a reason-bearing run failure, apply keep/continue/withdraw and settle each placed input once on abort while preserving passive writes. | DE19 over DE18 | Wait |
| P14 Historical context | DE01 has a pinned context-head fixture. DE06/07 freeze the prepared history. | Derive history at a cutoff through edits, resets and contributions. Rebuild named system/tool deltas and missing results. Expose stable raw-history reads to tasks/hooks. | DE20, DE30 | Wait |
| P15 Rich canonical fields | DE06–08 preserve ordered request/result DTOs and receipts. DE13a/b preserve details and diagnostics. S3/S4 (`0d3816d4`, `38d94ec7`) preserve and compare signed tool text. | Compare requested thinking on streamed and polled stored answers (U50), general structured/control results and recovered built-in images. | DE17, DE24, DE33 over DE06–08 | Answer thinking, evidence index |
| P16 Request identity | DE06/07/10/12 freeze targets, check compatibility and restore private material. `a3c56fc8` includes V3 request identity. S1/S2 (`9ab00cc5`, `58097880`) cover omitted tool output. | Exercise the 1.5 Models wrapper with a real model-method call, forwarded options/receiver and merged identity. Complete target/cache comparisons across supported wires and U50. | DE06/07/10/12 evidence and carried 1.4 bridge obligation, DE17 for U50 | Model identity, answer thinking, evidence index |
| P17 Provider interruption | DE07 (`9f6ef9cf`) reuses committed responses. DE12 counts real calls across process cuts. Before a receipt, native can resend after host death. | U04 charges an in-flight request/poll, retries the same deferred handle or cancels it on exhaustion. Clean close still resends. Preserve the last stored partial. | DE17, DE26 | Request interruption |
| P18 Retry and overflow | DE07 restores a saved request. R15-2 bounds repeated task restarts. Ordinary provider adapters have retry classifiers. | Persist the attempt charge and backoff, bound layered retries, cancel asleep/polling work and trigger overflow compaction with the correct error classification. | DE17, DE29 | Clock, request interruption |
| P19 Usage and cost | DE06/07 persist rich usage and saved pricing and settle completed generation spend once. DE09/12 expose bounded totals. | Provider-reported cost totals, failed/deferred partials including zero spend before first store, compaction/tool aggregation and zero child-fork spend. | DE26, DE29–31 over DE06/07 | Wait |
| P20 Tool authority and args | DE07/08 pin offered tools, prepared arguments and stored/current replay safety. Native writes an unavailable result directly for an unoffered call. | Registry callability, repair/validation around hooks, final-arg recovery, pi-schema coercion and a flagged unoffered task that writes its own result. | DE21, DE24, DE25 for U46 | Wait |
| P21 Unsafe interrupted tools | DE13c1/c2 (`58973534`, `06823adb`) continue intact top-level calls and adjudicate eligible historical holds. R15-2 supplies restart-limit tool errors. | Some old records lack intent/receipt authority. Retain refusal until verified. Prove nested continuation and owned-child/missing-tool cleanup without a second effect. | DE13 remainder, DE16, DE24, DE31 | Wait |
| P22 Tool rounds | DE08 runs sequential calls. S5 (`cc9c5cd1`) extracts turn policy. | Durable admission budget, declaration-controlled parallelism, ordered results/controls including unoffered calls, turn limit, handoff continuation and no late launch after abort. | DE25, DE30 | Wait |
| P23 Nested calls | DE08/13 establish top-level intent, receipt and interruption behavior. | Keyed nested identity/reuse, schema errors, progress/usage without leaking controls, cancellation and abandonment. Count caller and children at restart and expose the caller's limit result. | DE24, DE25 | Wait |
| P24 Registry and host | DE05 registers task definitions. DE14b3 (`ad21f13b`) publishes idle definitions. DE07 snapshots offered tools. | Ordered replacement/uninstall of tools, sections and wrappers, caller/deferred visibility and per-conversation configuration with correct live getter boundaries. | DE21, DE23 | Wait |
| P25 Hooks and memos | DE05 supplies first-writer task memos. S5 extracts the ordinary result transform. | Durable hook composition, crash-before-consuming-commit replay, per-hook failures, beforeProviderRequest, afterRun work and afterTool on task-written errors. | DE22, DE24 for tool integration | Wait |
| P26 Reload | DE06 captures request options. DE14b1–b3 cover cold migration and idle definition/policy updates. | Keep in-flight resources until joined, handle removal/reinstall and versioned handover, watch readiness and overflow during reload. | DE23, DE32b | Wait |
| P27 Live progress | DE09 observes completions. DE13b (`a069a8a8`) checkpoints bounded tool progress. S1 adds omitted output/reporting support. | Generation partials and live slots, deferred storage by next reader/deadline/close, flush, bounded per-partial cost and spill cleanup after reopen. | DE26, DE32b–33 | Wait |
| P28 Observation | DE09 (`48a742ae`) registers a completed baseline and listener atomically. S6 (`eec7aa55`) projects committed facts. | Tagged observer ends/order, address-following and folded document watches, synchronous graph/conversation observers, transcript windows and gap filling. Pi 1.5 removed watchEvents. | R15-4, DE28 over DE09 | Wait |
| P29 Graph and retention | DE05 indexes tasks, DE10 inspects stored state and DE15 tracks ordinary waits/holds. | Convergent graph across sleep, block, registry changes and owned conversations, plus bounded cached context/docs and per-commit work. | DE27–28, DE31, DE45 budgets | Wait |
| P30 Compaction | Ordinary native compaction exists. DE07 captures requests for generation only. | Durable manual/background/blocking compaction, pinned range/request, retry/usage, stale placement and cancellation, including trigger and restart-limit compactionFailure. | DE29 | Wait |
| P31 Fork, reset, handoff | DE02/03 implement ancestry-aware table reads. DE04 checkpoints current documents. | Fork at an entry with as-of/current/initial document policy, zero copied queue/tasks/spend, reset and handoff preserving history and queue order. | DE27, DE30 | Batch copy (storage only) |
| P32 Subagents | DE15 handles ordinary owned tasks. DE11 selects one product profile. | Foreground/background child conversations with agent/env selection, parent cancellation, drain and later independent use of completed children. | DE31 | Wait |
| P33 Environment | DE01b2 captures Node env examples. DE32a (`52ecc1fc`) compares a pure seven-field line scanner across chunk boundaries. | Stable opened-file identity for local/remote readers, bounded list/watch with overflow, per-command shell cancellation and spill lifetime. | DE32b after DE31 | Open reader |
| P34 Built-ins and images | DE08/13 adapt ordinary tools to durable execution and retain bounded output and rich details. | Built-in read/write/edit/shell conformance, mutation ordering, text-or-image read schema, orientation, damaged/oversized images and recovered attachment fidelity. | DE33 after DE32 | Wait |
| P35 Tool discovery | Ordinary native tool search and CodeMode discovery exist. DE07 snapshots advertised tools for one request. | Durable deferred activation, caller filtering, restart-stable schema snapshot and parity for Unicode tokens and separate name-field ranking. | DE34 | Wait |
| P36 Deterministic CodeMode | Ordinary Python WASI host exists. DE05/06 provide task and checkpoint primitives. | Pin module, seed, clock and deadline. Persist journal issue/delivery acknowledgements and gate new effects during catch-up. | DE35–36 | Wait |
| P37 Replay divergence | DE10 has active compatibility fences. DE13 fences unsafe top-level tools. | Compare real guest replay with prior issue order, args, globals and fingerprint. Refuse divergence before new effects and clean unfinished keyed children. | DE35–36 over DE24–25 | Wait |
| P38 CodeMode store and outputs | Ordinary CodeMode has a store. DE04 provides document checkpoints. | Capture globals/discovery/results, apply StoreDoc's prior delta count threshold of 64, commit successful store/result atomically, fork/as-of and preserve output/image paths and limits. | DE34, DE35–37 | Wait |
| P39 CodeMode models | DE06/10 provide private request material and redacted inspection. Native catalog exists. | Secret-free catalog snapshot, hidden classify/image tools, four-call bound, cancellation before slot entry, schema errors and once-only usage. | DE38 | Wait |
| P40 Telemetry | DE02 reports Session failure. R15-2 records terminal reason/restart count. | Tagged storage/task/telemetry host reports, content-free trace relationships across replay, gauge lifetime and isolation of failing exporters. | R15-4 for Session report, DE39 | Wait |
| P41 Native adoption | DE11/12 ship opt-in async SDK/headless recovery. S6 supplies a guarded projection. `59e8900e` documents a real CLI crash exercise. | Durable run attribution across retries/inputs, queues, streaming, abort and compaction for TUI/RPC/sync SDK on one authority, followed by default adoption. | DE18–19 and DE26 prerequisites, DE41–44 | Evidence index (projection boundary) |
| P42 Private lifecycle | DE03 owns the SQLite path. DE10–12 offer passive redacted inspection and credential-free terminal reopen. Workflow capture remains separate. | Portable backend, explicit crash-safe legacy import/export with single-writer activation, read-only viewer that rejects writes/resume and stays inactive, safe default adoption. | DE40–44, U56 at DE43 | Wait |
| P43 Conformance and budgets | DE01 supplies the pinned runner and negative controls. DE03d measures bounded SQLite work. R15-1 re-pins phases and R15-3 compares batches. | Per-row native/reference receipts on delivered revisions, cross-mode crash and real guest cases, cache/partial budgets and measured D1 throughput at final audit. | Every remaining slice, DE45 | Evidence index, batch copy, open reader |

## Independent slices available now

Each item uses the existing test or reference infrastructure. New filenames below are proposals. Reference cases use the pinned Pi sources and synthetic inputs. Keep both sides' observations when native behavior differs. The conflict column covers the three active files in `src/pipy_harness/native/durable/` — `session_core.py`, `scheduler.py` and `session.py`. All seven proposals work outside those files.

| Slice and files | Acceptance in 2–4 hours | Conflict with R15-4 / DE16g/h |
| --- | --- | --- |
| **Request interruption** (P17–18). Add a reference case beside `scripts/durable_reference/cases/headless.mts` and a fixture under `tests/fixtures/durable/`. | Run the two pinned `harness-restart-failure` cases with retries disabled. Record actual request counts and run end for host death versus clean close. The former ends interrupted after one call, the latter resends. Keep the existing native headless U04 divergence until DE17. | Low. Separate driver and fixture. Coordinate any shared manifest registration. |
| **Clock** (P08, P18). Add `tests/durable/clock_support.py` and `tests/durable/test_clock_support.py` for the DE17 timer cases. | With no wall-clock sleep, arm an absolute deadline, advance early, exactly to due, and late. Cancel/rearm and move the host clock backwards. Assert the stored deadline and exact fired callback IDs/counts in each case. Scheduler integration and post-adoption onWake stay at DE17. | Low. Test-only fixture, no scheduler hooks. |
| **Batch copy** (P02–03, P05, P31). Add a case beside `scripts/durable_reference/cases/storage-sqlite.mts` and a fixture under `tests/fixtures/durable/`. | Run Pi's exported “resolves a batched copy” case on Memory and SQLite. Record three ordered receipts, copy value 2 after the earlier delta, historical source value 1, and refusal of a same-batch source change/copy. Preserve native's existing unsupported-copy test until DE27. | Low. Direct Storage calls. Only shared reference manifests may overlap. |
| **Answer thinking** (P15–16). Add a case beside `scripts/durable_reference/cases/generation.mts` and its fixture under `tests/fixtures/durable/`. | Run the pinned generation test for requested thinking on streamed and polled answers. Read the stored answer in both cases and check its requested level. Removing the field from either observation fails the fixture check. Both answers must retain `high` after a request at that level. Native poll settlement stays at DE17. | Low. Reference-only generation case. |
| **Model identity** (P16). Use `scripts/durable_reference/cases/canonical-checkpoint.mts` as a driver example and `tests/durable/test_client_identity_capture.py` for the native request. | Run three synthetic requests through the pinned Pi wrapper and native request reconstruction. Compare the attribution received by the model for default, host override and explicit request-null clearing. Keep the received options and Pi receiver check explicit. Dropping the override must fail. The full Models wrapper and other wires remain open. | Low. Model-call boundary only. Use synthetic attribution and exclude auth headers. |
| **Open reader** (P33). Add a reader case beside `scripts/durable_reference/cases/env-conformance.mts` and `tests/durable/test_env_reader_vectors.py`, reusing DE32a's `env/line_scan.py`. | Open a fixture, rename it and replace the old path with different bytes. Capture Pi's open-reader range/scan and compare the seven scanner fields from the original open Python file in short reads. Reopening by pathname must change the result. Production reader identity and remote adapters stay at DE32b. | Low. Temporary files and scanner only. |
| **Evidence index** (P15–16, P41, P43). Add a dated cross-reference from the parity status table in `docs/specs/2026-10-19-durable-execution-evidence.md` to the S1–S4 reporting receipts, `tests/durable/test_generation_kernel_equivalence.py` and `tests/durable/test_event_projection.py`. | Link the landed omitted-output and signed-text comparisons to their phases and commits. Identify the actual consumer of the turn kernel and the ambiguous-retry refusal. A reader can distinguish the paired observations from native-only projection tests and find the outstanding DE18/19 run link. All parent rows stay OPEN. | No runtime conflict. Coordinate ledger edits and rehash affected manifest closures. |

## Round 2 (2026-12-01)

Baseline `08a676bb` includes all seven proposals above. The clock landed at
`735d32a9`, batch copy at `66354bc1`, open reader at `2d4508cb`, the evidence
index at `3911ae27`, interruption at `b4e078a0`, thinking at `ec5a4e8d` and
model identity at `0e25ef64`.

| Independent slice | What main now provides | New observation and remaining boundary |
| --- | --- | --- |
| Owner marks across reopen (P06, P09, P10) | DE16e (`4164d9d4`, `cb651fd9`) marks an ordinary foreground subtree in one commit. | Close a paused owner and reopen twice with the scheduler paused and read the complete task records from SQLite. Preserve the mark, checkpoints and memos of foreground work and the original rows of background and unrelated work. Handler dispatch, drain and failFast belong to the parallel slices. |
| Guard refusal during CLI inspection (P10, P42) | DE16i (`74823518`, `5cf829a2`, `dfc48467`) uses a kernel lock for admission and separate launch records for diagnostics. | Hold the guard with damaged launch metadata. Verify the CLI refuses, preserves the records and omits private bytes. Release the guard and inspect the same store. Writers that drop the guard and the future read-only viewer remain open. |
| Stored entry after observer failure (P01, P28, P40, P43) | R15-4 (`7cd697ba`, `04e7f0b7`, `e728ab84`) publishes a stored commit to hosts before an own observer error ends the Session. | Compare the host publication, failure report and tagged end with SQLite readback in both runtimes. After a lost acknowledgement the Pi host sees the entry after the listener-error report. Native delivers it before that report. DE28 views, DE39 telemetry and DE45 throughput still need their own evidence. |

DE16j (descendant drain), DE16m (failFast) and DE16k (public task abort)
are in progress on other branches. DE16k–n, DE17 and DE18/19 retain their
own acceptance cases. The guard and paused-open cases supply native evidence. The observer case also has a pinned Pi capture.
All 43 durable criteria remain OPEN under the closure rule above.
[Round 2 evidence](2026-10-19-durable-execution-evidence.md#round-2-native-evidence-2026-12-01)

## Round 3 (2026-12-01)

Round 2 is the branch tip `7dd90818` on `08a676bb`. Main at `98683a69`
also has DE16j's bottom-up drain and DE16m's sibling cancellation. DE16e
supplies persisted ownership edges and the guard fences SQLite takeover.
DE16k/l and DE18a are in integration. The following observations use
ordinary completion, typed documents and usage accounting. Each can run
on the Round 2 base without a public abort, a retry, or an inbox.

| Criteria | Independent slice and acceptance | Work still owned elsewhere |
| --- | --- | --- |
| P29, P32 | Compare the live task IDs before and after an ordinary owner completes. Reopen SQLite, append an entry to its owned conversation, and check its visibility in child and parent. | DE28 graph subscriptions and cache budgets, DE31 subagent selection and execution. |
| P02, P04, P05, P31 | Recreate one rewindable document at its old address. Compare current reads at the old, retired and recreated stages across SQLite reopen. In Pi, fork at each entry after reopen to identify the incarnation visible at that point. | DE27 native historical reads and document copies, DE30 product forks, reset and handoff. |
| P19, P31 | In Pi, charge model and tool usage to the parent, fork at an entry, and charge the child. Compare both conversations' buckets and the session total after reopen. | Native fork spend, partial provider usage and compaction accounting remain with DE26 and DE29–31. |

All 43 criteria remain OPEN. The independent evidence below does not exercise
DE16k–n, DE17 or DE18/19.
[Round 3 evidence](2026-10-19-durable-execution-evidence.md#round-3-evidence-2026-12-01)

## Round 4 (2026-12-01)

Main at `96d0f701` adds DE16a–n with the
[DE16/P10 checklist](2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01),
DE17, DE18a–c and DE19a/b. Other workers are changing DE18d and DE19c/d
(submissions and inbox), DE20 (context derivation), DE26 (live progress) and
the DE41 legacy writer fence. "Now" below means test-only evidence that does
not edit those writers' code. "Taken" marks the two slices in this round:
(A) sleep wake over parked owners and (B) host death outside a request.

| Criteria | New evidence possible without the active writers' code | Now |
| --- | --- | --- |
| P01 | The observer-failure order difference awaits its R15-4/D1 disposition. DE16h's close with an admitted commit already has its evidence. | No |
| P02–P05, P31 | Native copy, history and forks remain at DE27/DE30. Round 3 already holds the Pi observations. | No |
| P06, P07 | DE17 counts restarts only for interrupted running work. Pi's `harness-restart-failure` case for a generation asleep in a retry or waiting for its tools pairs with native host death on both stores. | Taken (B) |
| P08 | DE17 is on main. Pi's `harness-sleep` cases for a wait on a sleeper, a completing owner over one, a sleeper's abort and a task without a definition can run on SQLite with reopen. | Taken (A) |
| P09, P29 | The wake projection over waiting and completing owners of a sleeping child (A). DE31 subagents and DE28 graph views stay open. | Taken (A) |
| P10 | Slice A aborts a sleeper after reopen. The checklist still needs DE19d withdrawal and the DE31 handle submit. | Taken (A) |
| P11–P13 | DE18d and DE19c/d are being written. New evidence would touch their files or pre-empt their acceptance cases. | No |
| P14 | DE20 is being written. | No |
| P15, P16 | DE17 settles polled answers natively. The `answer-thinking` fixture could gain a native polled half (U50) through tests only. | Now, not taken |
| P17, P18 | Slice B shows that a sleeping retry and a tool wait are not charged. DE26 partial publication and DE29 overflow compaction remain. | Taken (B) |
| P19, P27 | Crash-before-first-store usage (U20) and deferred partials belong to DE26. | No |
| P20–P26, P30, P32–P39 | Their slices (DE21–DE25, DE29, DE31–DE38) have not started. The DE22 and DE25 fixtures on main (`2972cf00`, `146669ef`) stand. | No |
| P28 | DE28 views are unstarted. The R15-4 observer evidence stands. | No |
| P40 | DE17 ends interrupted runs. Pi reports `task_interrupted` for them. A comparison of report kinds is possible through tests but needs DE39's vocabulary to close. | Now, not taken |
| P41, P42 | The DE41 fence is parked with open review findings. | No |
| P43 | A and B add paired receipts. Integrated validation on one delivered revision remains with the coordinator. | Taken (A, B) |

**Closure check.** No criterion meets the closure rule above. The closest
are listed here with what is still missing.

- **P08** (owner DE17 only). Native tests now cover the `harness-sleep`
  programs for clock, wake, parked owners, sleeper abort and missing
  definitions. Still missing: the formal DE17 acceptance, which follows
  DE16/P10 acceptance. Two declared differences need a disposition. Pi emits
  a transient active wake during startup, and native may repeat an `onWake`
  value for the alarm handoff. `just test-full` and the pinned reference chain
  must also run on one delivered revision.
- **P10.** The DE19d withdrawal on abort and the DE31 handle-submit replay are
  missing, as is the same integrated validation.
- **P11.** DE18d's in-commit admission, idle-only continue and
  `whenIdle: reject` (U38–40) are missing.
- **P17/P18.** DE26 must publish the stored partial live. DE29 owns overflow
  compaction. The layered SDK retry bound is still unexercised.

All 43 criteria remain OPEN.
[Round 4 evidence](2026-10-19-durable-execution-evidence.md#round-4-evidence-2026-12-01)

## Round 5 (2026-12-02)

Main at `9082d604` adds DE19b–d, DE18d, DE20 (context), DE21
(registry and agent), DE22 (hooks), DE23a–c (reload, handover and
document-token migration), DE26 (deferred progress), the DE41 staging and
activation, and the first DE42 slices. Other workers are changing tools,
`afterRun` and RPC. The six pinned comparisons below are test-only and run
on Memory and SQLite with reopen. Each has a fixture edit and a product
mutation as negative controls.

| Criterion | New paired evidence | Declared difference | Still missing |
| --- | --- | --- | --- |
| P07 | Blocked to runnable on install, uninstall and reinstall, a newer stored version, failed-migration retry only for a new definition or process, orphan versus abort handler at mark and after reopen; the `migration_failed` report (DE23d) | None (the `migration_failed` report is native since DE23d) | DE14 changed definitions on interrupted or restart-marked work, DE28 graph |
| P14 | Current view per stage, the view at each of 15 entries and the raw history through edits, a reset, a second system entry, a summary and missing results | None | Baseline leading after a head, incremental task context reads (`readContextFrom`), DE30 |
| P24 | Replacement in place, a dropped renaming wrapper, uninstall and reinstall over two stored agents, with resolved tools, sections, sources and hook order | None | Live getter boundaries inside a phase, execute-time tool resolution, model selection, product sessions with an agent source |
| P25 | Hooks in extension order, per-hook failure reports, host death after a memo in `afterTool` with unsafe and safe replay | None (rig: failed Session as host death) | `afterRun` (DE22d), `afterTool` on `tool_unavailable` and abort results, unadapted hooks |
| P26 | Handover after a progress commit (same and newer version), refused older and unmigratable versions, a failing handover migration across reopen with its `migration_failed` report, memos across handover, lazy document migration and refusal of the old token | None (the `migration_failed` report is native since DE23d) | DE32b watch readiness and overflow |
| P27 | Deferred storage by a reading commit, a deadline and a clean close, loss of held changes when the Session fails | Two-document commit stored at once natively, held per document in Pi (2026-12-01 decision) | Live generation partials and slots, U21, DE28 views, U58 cost, DE32b–33 spill cleanup |

**Closure check.** No criterion meets the closure rule above. Each of the
six has observable behaviour still missing (last column). The declared
difference P07 and P26 carried, the missing `migration_failed` host report,
is resolved: DE23d reports it natively with Pi's shape and its place before
the commit that tried the migration, compared in a seventh paired case
([migration failure report](2026-10-19-durable-execution-evidence.md#migration-failure-report)).
None has
`just test-full` and the pinned reference chain on one delivered revision.

All 43 criteria remain OPEN.
[Round 5 evidence](2026-10-19-durable-execution-evidence.md#round-5-evidence-2026-12-02)

## DE29i (2026-12-08)

Branch `durable-de29i-1208` on top of `df98a34e` (DE29h) adds the pinned
compaction comparison: a Pi 1.5.0 `harness-compaction` capture in eight
scenarios (Memory, SQLite, reopen) against the durable product's
`compact()` on Memory and SQLite with and without reopen, with fixture
edits and product mutations as negative controls.

| Criterion | New paired evidence | Declared difference | Still missing |
| --- | --- | --- | --- |
| P30 | Manual, nothing to compact, retried, failed (`compactionFailure` and its removal), second, blocking and background compaction | `pi.system` baseline entries (product without agent); native error text after `Summarization failed: ` | Esc of a blocking compaction (DE16l/DE43c) |
| P18 | Overflow compaction and the same attempt retried without the error entry | None | DE17 retry/backoff remainder, layered SDK retry bound |
| P19 | Compaction spend per answered summarization attempt, none for errors | Stored `pi.usage` field spelling (`total_tokens` vs `totalTokens`), a divergence left open | DE26 partials, DE31 child spend, the spelling |

**Closure check.** P30 passes everything but Esc; the compaction parts of
P18 and P19 pass. None closes before a delivered revision carries
`just test-full` and the pinned chain.
[DE29i evidence](2026-10-19-durable-execution-evidence.md#de29i-compaction-comparison-2026-12-08)

## P19u (2026-12-09)

The `pi.usage` spelling slice the DE29i row left open
([work order](2026-12-08-durable-p19u.md)): native stores each ledger
entry with Pi's keys (`cacheRead`, `cacheWrite`, `totalTokens`,
`cacheWrite1h`; `cacheRead`/`cacheWrite` also in the cost) as `pi.usage` version 2; a version 1 store
migrates through the document token's `migrate` (DE23c), lazily on read
and as one version 2 base at the first write.

| Criterion | New paired evidence | Declared difference | Still missing |
| --- | --- | --- | --- |
| P19 | The pinned comparisons compare the stored ledger row as it is (generation, tool, completed, product, headless, inspection, DE29i compaction); old-spelling stores on Memory and SQLite with reopen and a SIGKILL at the migrating commit | Stored document version 2 (Pi 1), seen by no comparison; `settlements` (DE18) | DE26 partials, DE31 child spend, provider-reported cost totals |

**Closure check.** The spelling divergence is gone; P19 stays OPEN for its
other owners.
[P19u evidence](2026-10-19-durable-execution-evidence.md#p19u-usage-spelling-2026-12-09)

## DE16/P10 and DE17 acceptance (2026-12-09)

Branch `durable-p10acc-1209` on top of `aa4faec2` walks the
[DE16/P10 checklist](2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01)
and the [DE17 criteria](2026-11-30-durable-de16-remainder-slices.md#de17-acceptance-2026-12-09).
Every condition names passing tests on Memory and SQLite, with the process
tests. The Round 4 gaps of P10 are closed: DE19d withdraws queued inputs on
abort and DE31a/DE31b replay the literal handle submit. DE17 adds a saved
poll that reaches dispatch on a host without its deferred binding and a charge cut off
until the restart limit. U50 stayed open (a separate requested-level field);
it holds since 2026-12-10.

| Criterion | New evidence | Still missing |
| --- | --- | --- |
| P08 | DE17 criteria hold: deadline across reopen, no busy loop, post-adoption wake | Integrated validation (the two wake differences stay declared differences, decision below) |
| P10 | Every DE16/P10 checklist condition holds, the host-death writer limit shared with Pi | Integrated validation |
| P17 | Charge once, same handle, clean-close resend, cancel on run end; DE26 already publishes generation partials live and converts the stored prefix after a crash (`tests/durable/test_deferred_progress.py`) | DE26 acceptance (its gates are open in the [evidence ledger](2026-10-19-durable-execution-evidence.md)) and integrated validation |
| P18 | Retry, backoff, abort while sleeping or polling, one logical attempt allowance per durable attempt (the layered bound; an adapter's transport fallback, at most three Codex transport starts, stays inside it) | Integrated validation |
| P15, P16 | U50 (2026-12-10): the native streamed and polled answers match Pi's `answer-thinking` fixture | The other P15/P16 boundaries above |

**Closure check.** P08, P10 and P18 now lack only `just test-full` and the
pinned chain on one delivered revision, which the coordinator runs on the
integrated revision.

**Decision (2026-12-09).** The two P08 wake differences are dispositioned as
declared differences, not defects: Pi's transient active wake during startup
precedes adoption, which native samples after open, and native's repeated
`onWake` value hands an early alarm back to the host. Neither changes a
deadline or dispatches work ([sleep and retry](../durable-sleep-retry.md)).


## DE13, DE16/DE17 and DE40 acceptance (2026-12-10)

Branch `durable-accept3-1210` on top of `98e33888` accepts the DE13,
DE16, DE17 and DE40 parents on branch evidence; the acceptance becomes
formal with the coordinator's integrated gate before the push. Each criterion was checked against main and
its tests ran green. No runtime change was needed.

| Criterion | New evidence | Still missing |
| --- | --- | --- |
| P03 | DE40a–e: JSONL ports, contract and reopen conformance, the Memory/SQLite/JSONL differential, crash cuts and the pinned `storage-jsonl-v1` comparison; batch copy since DE27a, extended to JSONL by DE40c | Integrated validation |
| P08 | DE17 accepted | Integrated validation |
| P10 | DE16 accepted | Integrated validation |
| P21 | DE13 accepted (historical blocked calls: two repair paths and the permanent hold) | DE16, DE24 and DE31 nested-call and cleanup evidence |

**Closure check.** P03, P08 and P10 pass. They close with `just test-full`
and the pinned reference chain on the delivered revision (coordinator).
U07 (the JSONL batch append) and U50 (the requested thinking level) are
delivered. The coverage index keeps every P row `OPEN` until the DE45
audit, as since DE01.
[Acceptance evidence](2026-10-19-durable-execution-evidence.md#parent-acceptance-2026-12-10)
