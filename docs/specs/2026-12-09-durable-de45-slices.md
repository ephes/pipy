# DE45 — final durable parity audit

**Work order, 2026-12-09.** The audit compares the integrated DE44 default
with `@earendil-works/pi-durable` 1.5.0, commit
`f9a26365568127461c47a07a37dcb42c140a3ac5`, tree
`b7734e15f2c1a10846284f77034a2214746a4da6`. The reference runner pins
Node 26.13.0 and npm 11.20.0. The evidence listed below is a starting point
on pipy `aa4faec2`. No measurement or parent-row closure is claimed by this
spec. [Reference procedure](../durable-reference.md) ·
[Contracts P01–P43](2026-10-19-durable-execution-plan.md#4-traceable-parity-matrix)
· [Evidence ledger](2026-10-19-durable-execution-evidence.md#parity-status)
· [Gap inventory](2026-11-30-durable-parity-gap.md)

## Design decisions

1. **Audit by observable capability.** Use the 43 campaign IDs as the
   checklist. Within each, enumerate the pinned source/test cases and
   applicable release changes U01–U61. Each included export and public
   operation needs a Python entry point, fixture and documented outcome.
   A parent passes only when every required child passes. This catches an
   exported operation missing from a green broad scenario.
2. **Require paired evidence.** Each cell records pin/source/case,
   native entry point and test, backend/reopen/cut, expected and actual
   observation, artifact or manifest digest, reviewed implementation SHA and
   tested integration SHA. Preserve a reason and both observations for each
   exact difference. Use the existing coverage registry, manifests, dated
   ledger and source-derived fixtures. A changed fixture alone cannot turn
   a mismatch green. Retired 1.3/1.4 cases retain their historical receipts.
3. **Keep the audit independent.** Expected values come from the pin.
   Native product-only behavior uses its existing public contract and a
   process exercising it. Count external calls separately from persisted
   intents. Compare rich fields, error causes and causal ordering; opaque
   ID mapping and independent scheduling may vary. Record failures as
   scoped repair slices. Re-run the affected comparisons and the final
   integrated gates after the repair. Required behavior, missing evidence,
   unclassified exports and unresolved correctness findings block release.
4. **Decide D1 using matched workloads.** Keep the line held through storage
   during the audit. Measure the attributable cost of batching on Pi as well
   as end-to-end performance on pipy. Use the decision rule below to retain
   D1 or require a separately reviewed implementation. This avoids inferring
   a concurrency design from a Python/Node speed ratio.
5. **Scope differences follow the approved boundary.** Python names, finite
   JSON DTOs, local storage formats, Python WASI and local/fake-remote envs
   have native contracts. Preserve observable values, replay gates, wake
   semantics, portable conformance and output bounds. JS types/Chord wire
   encoding, IndexedDB, Chord StoreStorage/registryReader, Cloudflare host
   bindings, Node/Photon loading and Windows process hosting are excluded.
   PowerShell behavior remains covered with a capable environment. U56
   read-only access remains included. The removed experimental TUI and
   event stream do not supply a current Pi oracle. Document pipy's
   cross-mode operations against its product contract. A temporary declared
   fixture divergence remains open until its owner fixes it or the behavior
   satisfies a documented scope decision. [Scope](2026-10-19-durable-execution-plan.md#explicit-scope-boundaries)
   · [Release dispositions and D1](2026-11-03-durable-release-1.5-bridge.md)

## Worker order

Each letter produces one independently reviewable audit receipt. Preparation
of the inventory and workloads can start on current main. Execute b–h on
the actual DE44 candidate. Earlier green opt-in runs are baselines.

| Slice | Work and acceptance | Dependencies |
| --- | --- | --- |
| DE45a | Freeze the inventory and preregister workloads, cuts, projections and budgets below. Diff the pinned package exports, test registrars, plan P IDs and bridge U IDs against the worksheet. Fail on missing, duplicate or unclassified items. **Landed** ([status](#de45a-frozen-inventory-and-preregistration)). | Pin and DE01 registry now. Final inventory reads DE36–44 deliveries. |
| DE45a2 | Same-host baselines for the time/RSS cells of g without an absolute ceiling (below), on the last reviewed pre-switch build. Re-run `check --pi-source` and re-read the checklist evidence on the DE44 candidate after DE36–44. **Landed**: all 16 cells are baselines (SQLite 16 MiB measured by [DE45q](#de45q-quiet-window-measurements-on-atlas)); a cell is a baseline only once it has five quiet samples without another heavy-slot command beside them ([status](#de45a2-same-host-baselines-and-candidate-re-read)). | a, DE36–44 deliveries, an exclusive host. |
| DE45b | P01–P13, P29. Run the existing storage, document, task, abort and submission comparisons on Memory, SQLite and reopened SQLite. Add DE40 portable JSONL storage cases, including sidecars/markers, power-loss limits and reclamation. Check reduced retention and negative controls. **Landed** ([receipt](#de45b-storage-document-task-abort-and-submission-receipt)). | a, DE27–28, DE31, DE40; final product receipts after DE44. |
| DE45c | P14–P26, P30–P32. Compare provider/tool/agent behavior, rich request/response wires, ownership, forks and compaction through the pinned faux cases. Verify one supported live path from adoption on the audited build. Index actual wire attempts and possible charges. **Landed with open rows** ([receipt](#de45c-provider-tool-agent-wire-ownership-fork-and-compaction-receipt)). | a, DE13–31 and DE44 integration. |
| DE45d | P33–P40 plus P27–P28. Compare env/tool/search results, real WASI replay, views and content-free telemetry. Audit hidden inputs and privacy by planted synthetic sentinels. **Landed**: all ten rows hold with declared differences ([receipt](#de45d-environment-tool-search-code-mode-view-and-telemetry-receipt)). | a, DE32–35, DE36 catch-up, DE37 store/output, DE38 models/installation, DE39 reports. |
| DE45e | P41–P42 and cross-cutting SIGKILL table. Drive the ordinary entry points through the DE44 rehearsal with the default unset. Confirm single writer, rollback, output and repeat-open evidence. **Landed**: P41 and P42 hold with declared differences; the fresh-process protocol of the six DE45c `progress-and-ownership` points was finding DE45e-F1 ([receipt](#de45e-ordinary-entry-points-under-the-released-default)). | DE40, completed DE41 migration, DE42 PTY, DE43 and DE44h. |
| DE45e2 | DE45e-F1: the six `progress-and-ownership` cut points and P27's deferred kills in a cut child, a fresh writer and a fresh reader process. **Landed**: all six cells and the P27 item hold ([receipt](#de45e2-fresh-process-progress-and-ownership-cuts)). | DE45c cuts, DE45e. |
| DE45f | D1 comparison, measurements and retain/replace disposition. Deliver raw samples, aggregate and correctness receipts for the same workload. **D1 retained** (DE45q6): both decisive workloads measured on atlas (median gain 8.1% and 6.4%, no qualifying pair, pipy storage-line wait 0.06% and 0.03%) and DE45g's budgets pass (F5 closed by DE45q2, the two 16 MiB cells by DE45q6); 47 of 80 grid cells measured, none qualifying (17 by DE45q7), 33 stay `pending-quiet` ([status](#de45f-measure-group-commit-and-decide-d1), [DE45q](#de45q-quiet-window-measurements-on-atlas), [DE45q6](#de45q6-night-quiet-window-on-atlas), [DE45q7](#de45q7-second-night-quiet-window-on-atlas)). | a, R15-3/4, DE16 invocation/close cuts, DE44. |
| DE45g | P43 operational budgets, watcher/history limits and read/cache/partial scaling. Verify on supported Linux and macOS with fixed input sizes. **Driver, receipt and the host-independent cells landed (macOS, studio); all 16 relative time/RSS cells pass on atlas (DE45q, DE45q2; the two 16 MiB publication cells since DE45q6); of the two WASI cells (DE45g7) the 100 cell passes and the 1,000 cell is `pending-quiet` (three of five baseline samples since DE45q7)**; findings DE45g-F1 to F6, gap G1 (closed by DE45g4) ([status](#de45g-budgets-and-acceptance)). | a, DE45a2 baselines before any candidate sample of a relative cell; b–e workload manifests, DE36–40, DE41 long imports, DE42 views, DE44. Can run independently of f. |
| DE45g2 | DE45g-F1 and F2: a bounded scheduler record mirror and scheduler transactions without whole-table scans (P29, P43). **Landed**: both findings closed, U18 and U19 pass; ending many live tasks at once stays superlinear in the live tasks (measured remainder) ([receipt](#de45g2-scheduler-repair-of-f1-and-f2)). | DE45g, DE15, DE31g. |
| DE45g3 | DE45g-F3 and F4: answers of any length and SQLite partials without a tail replay (P43). **Landed**: F3 closed; F4 narrowed to a shared per-partial document term that keeps the generation's CPU ratio above 2.5 at 1,000/2,000 chunks (`retry-quiet` under load; closed as an accepted limit by DE45g4) ([receipt](#de45g3-generation-repair-of-f3-and-f4)). | DE45g, DE04b1b2 (current deltas). |
| DE45g4 | DE45g-G1 and the F4 remainder (P43). **Landed**: spill and nested-image caps driven on Memory and SQLite, every cap holds and finishing or closing releases the spill (no source change); F4 closed as an accepted limit with a documented service envelope ([receipt](#de45g4-spill-and-nested-image-caps-and-the-f4-envelope)). | DE45g, DE45g3, DE32b3/b4 (spill), DE33e (bash), DE24b (nested calls). |
| DE45q | Quiet-window measurements on atlas with the existing drivers: DE45a2's last cell, DE45f, DE45g's relative and `retry-quiet` cells. **Landed** (2026-12-14/15): DE45a2 complete, D1 not replaced (retention waits for DE45g's budgets), 13 of 16 relative cells pass, F5 named, progress re-runs decided ([receipt](#de45q-quiet-window-measurements-on-atlas)). | DE45a2, DE45f, DE45g–g4, a quiet atlas. |
| DE45g5 | DE45g-F5 and the `de28f-publication/memory/16mib` drift, by deterministic counts against the DE45a2 baseline build (P43). **Landed on branch evidence**: the candidate does less work than the baseline on F5's path; the open's second scan of both tables is removed (half the open's calls); DE45q2 measured the repaired build on atlas: `fanout-reopen/sqlite/32` passes (1.07x), F5 closed; the Memory 16 MiB cell stays `pending-quiet` ([receipt](#de45g5-reopen-repair-of-de45g-f5-and-the-16-mib-drift)). | DE45g2, DE45q, the DE45a2 baseline build. |
| DE45g6 | DE45g-F6: the 65,536-character value cap of a tool's result against Pi (P43). **Landed**: Pi has no such cap (its durable harness bounds the output with the tool's limits); the cap is gone from `ToolExecutionResult` and `AgentToolResultMessage`, a larger result completes on both paths with the whole result stored and the bound projection, F6 closed ([receipt](#de45g6-the-tool-result-value-cap-f6)). | DE45g4, DE13b, DE24e2. |
| DE45q2 | Quiet-window measurements on atlas of DE45g5's build with the existing drivers: F5's cell, the two 16 MiB publication cells, DE45f grid cells. **Landed** (2026-12-15/16): F5 closed (21.0 ms against 19.6 ms, 1.07x); the 16 MiB cells stay `pending-quiet` (one quiet Memory sample, atlas rebooted and stayed loaded); four more DE45f cells measured, D1 still retained once the 16 MiB cells pass ([receipt](#de45q2-quiet-window-measurements-after-de45g5)). | DE45q, DE45g5, a quiet atlas. |
| DE45g7 | The WASI journal-delivery budget cells (P36, P43): 100 and 1,000 journal deliveries after SIGKILL of the real pinned guest, as relative cells of the fanout row. **Cells landed**: driver, tests and fixtures; DE45q6: the 100 cell passes (1.66 s against 5.74 s), the 1,000 cell has three of five quiet baseline samples since DE45q7 and stays `pending-quiet` ([status](#de45g7-the-wasi-journal-delivery-budget-cells)). | DE45a2, DE45g, DE36, the DE45a2 baseline build. |
| DE45q6 | Night quiet window on atlas with the existing drivers: the 16 MiB cells, the WASI cells, more DE45f grid cells. **Landed** (2026-12-16/17): both 16 MiB cells pass (Memory by its paired repeat, 1.24x; SQLite 1.12x), D1 recorded as retained, `wasi-journal-reopen/sqlite/100` passes (0.29x), the 1,000 cell has two of five baseline samples, 11 more DE45f cells (30 of 80), none qualifying ([receipt](#de45q6-night-quiet-window-on-atlas)). | DE45q2, DE45g7, a quiet atlas. |
| DE45q7 | Second night quiet window on atlas with the existing drivers: the WASI 1,000 cell, then DE45f grid cells in shorter windows. **Landed** (2026-12-17/18): the 1,000 cell's baseline got one quiet and three noisy samples (three of five quiet, still `pending-quiet`, no candidate sample; the candidate is named `dd1809cb` because DE25e changed the replay path), 17 more DE45f cells (47 of 80), none qualifying ([receipt](#de45q7-second-night-quiet-window-on-atlas)). | DE45q6, DE25e, a quiet atlas. |
| DE45h | Reconcile every row against receipts and the bridge. Record local full gates, final independent Opus review, tested revision and coordinator confirmation of the delivered main ref. **Reconciled (2026-12-16), not complete**: all 43 P IDs once, every in-scope bridge row evidenced, P16/P24/P26's DE45h gaps closed, the post-abort-write control repaired (DE45h-F1); DE45h3 closed Linux PTY (45 passed) and ran the pinned chain on `c85357ce` (DE45b PASS; finding DE45h3-F1 in the completed phase's fresh-process attest, env-conformance host blocker); DE45h4 repaired F1 and the DE45b/c/d chains passed whole on atlas, so the reference chain is closed; DE45q6 passed the 16 MiB cells and recorded D1 as retained; open: the live path, the 1,000-delivery cell, the remaining DE45f grid cells and the integrated gates on the revision that carries the F1 repair ([record](#de45h-status-and-final-record-2026-12-16)). | b–g, including any D1/other corrective slice and reruns, on one delivered revision. |

## Capability checklist

Each row names the Pi behavior and a pipy evidence locator. Test stems below
are under `tests/durable/` with suffix `.py`. An arrow or named DE
dependency describes work or verification due. Inspect the full contract
in the plan row as well as the cases named here.

| ID | Pinned capability and decisive observation | Pipy evidence to verify or difference to resolve |
| --- | --- | --- |
| P01 | Session transaction, immutable IDs, detached reads/drafts, batch stored prefix and receipt, adoption, poisoning and publication order | `test_session_commit_comparison`, `test_session_guard_comparison`, `test_observer_failure_reopen`; R15-3/4, U07–09 and U13–17. Recheck lost-ack plus observer-failure precedence; D1 below. **DE45f:** `test_de45f_inflight_d1` (held storage call: cancel, observer failure, close); D1 not replaced (DE45q, DE45q2), retained once DE45g's two 16 MiB cells pass. |
| P02 | SQLite schema versions, cursor/index and as-of queries, retained bases/tails after reopen | `test_sqlite_comparison`, `test_document_history`, DE03d workload. Include migration interruption, newer refusal and historical reconstruction. |
| P03 | Memory and portable JSONL batch conformance, sidecars before markers, torn tail versus confirmed corruption | `test_memory_comparison` plus DE40's three-backend suite and marker/reclaim cuts. Legacy tree import does not exercise this backend. |
| P04 | Scoped typed singleton/family docs, strict JSON, retirement/recreation, checkpoints | `test_documents_comparison`, `test_document_incarnations`, `test_session_checkpoints_comparison`. Compare latest and rewindable policies including required checkpoint policy. |
| P05 | Lazy migration, detached historical values, unknown definitions on fork, observed cache pins | `test_document_migration`, `test_session_history_reads`, `test_session_document_retention`; compare zero and default retention through recreate/fork. |
| P06 | Task reserve, phase/checkpoint, first-writer memo, recovery without dispatch at open | `test_task_creation_comparison`, `test_task_runtime_comparison`; check pre-effect intent and post-effect receipt separately. |
| P07 | Changed/missing/newer definitions, handover, failed migration, restart-limit endings and abort/orphan choice | `test_definition_publication_comparison`, `test_orphan_failed_migration_comparison`, `test_restart_policy_live_comparison`; R15-2 replaces retry/park. |
| P08 | Absolute sleep, early/late alarms, paused scheduling and wake(active/at) on reopen | `test_de17_scheduler_sleep`, `test_sleep_parked_owners`; disposition of Pi startup transient/native repeated wake in gap inventory. |
| P09 | Task and conversation ownership, completing holds, background boundary, wait-cycle checks, allSettled/failFast | `test_ordinary_owned_live_comparison`, `test_background_waits`, DE16m and DE31; compare sibling marks and terminal drains. |
| P10 | Mark before signal, bottom-up handlers, wait cancellation and close with admitted commit | `test_owned_abort_cascade`, `test_abort_queued_inbox`, DE16 checklist. Under D1 the queued handle rejects before admission; verify the admitted-child cascade separately. Include host-death guard limit. **DE45e2:** `test_de45e2_progress_cuts` (abort mark in fresh processes). **DE45f:** `test_de45f_inflight_d1` (a queued job cancelled behind a held storage call never starts). |
| P11 | Input/write/idle-only continue, request-key conflict/dedupe, in-commit admission and settlement | `test_initial_submission_identity`, `test_submission_admission`, `test_host_commit`; caller commit and admission share the cut. |
| P12 | Inbox order, all/one steer/follow-up, postTools/final selection, passive writes, reset/handoff and after-run holds | `test_inbox_boundaries`, `test_product_after_run`, DE19/25/30. Compare selected IDs on reopen through a stale head. |
| P13 | Failed-run reason and keep/continue/withdraw policy, abort settles each placed input once | `test_continue_failed_run`, `test_abort_queued_inbox`; exercise passive writes and every run-failure reason. |
| P14 | Context at cutoff, system baseline/deltas, edits, missing tool results and raw entry reads | `test_context_cutoffs`, `test_context_entry_reads`, `test_fork_context`; compare exact request order and unchanged raw history. |
| P15 | Canonical ordered rich blocks, signatures, redaction, images, thinking on stream/poll, tool diagnostics, controls and timestamps | `test_checkpoint_comparison`, `test_details_comparison`, `test_generation_images`, DE33g. Compare full encoded values, including fields omitted by DTO equality. |
| P16 | Frozen target/options, credential reconstruction, client/session/cache identity and target projection | `test_provider_checkpoint`, `test_client_identity_capture`, DE12/S2/S4. Exercise an actual wrapped model method, exact and changed targets and every native wire family. |
| P17 | Saved response reuse, interrupted request versus clean close, same-handle deferred poll/cancel | `test_de17_generation_sigkill`, `test_cli_process`; compare stored partial and actual charged attempts before/after receipt. **DE45e2:** `test_de45e2_progress_cuts` (partial/flush and poll in fresh processes). |
| P18 | Durable attempts, backoff, layered retries, overflow compaction and cancellation | `test_compaction_comparison`, DE17 generation cuts. Count transport invocations including inner SDK retries and classify overflow/nonretryable errors. **DE45e2:** `test_de45e2_progress_cuts` (retry deadline in fresh processes). |
| P19 | Partial/model/tool/compaction cost and tokens, provider totals, bucket sums and zero fork spend | DE26 deferred progress, DE29i `test_compaction_comparison`, DE30/31 fork usage. Check zero before first store, cache duration, provider total and cost spelling disposition. |
| P20 | Offered/callable authority, schema coercion, before/after-hook validation, final arguments and replay intersection | `test_tool_comparison`, `test_tool_hooks`, DE24/25. Check U46 unoffered task plus U49 validation/error behavior, including registry drift. |
| P21 | Interrupted unsafe top-level and nested tool returns uncertainty, continued run, no second effect | `test_interrupted_comparison`, `test_tool_nested_restart`, DE13/16/31. Preserve explicit holds for old records lacking authority; compare restart-limit result. |
| P22 | Sequential/parallel round admission, bounded turns, ordered addTools/terminate/handoff and abort of unstarted slots | `test_round_admission_vectors`, `test_round_controls`, `test_tool_rounds`; require execution of overlapping calls for the parallel case. |
| P23 | Keyed nested calls, ordered receipts/usage, schema errors, progress, abandonment and cancellation | `test_tool_nested`, `test_tool_nested_abandon`, `test_tool_nested_restart`; compare caller limit, suppression of controls and actual child invocations. |
| P24 | Ordered registry/wrapper replacement, caller exposure, agent config and phase-bound host getters | `test_agent_registry`, `test_registry_agent_reopen`, `test_agent_generation`; compare model selection and tools through a changed registration. |
| P25 | Ordered hooks, contained errors, memo replay, beforeProviderRequest, afterRun, afterTool on all written results | `test_hook_memo_replay`, `test_after_run`, `test_tool_hooks`; require aborted and unavailable result paths as well as success. |
| P26 | Resource/code reload, in-flight generation handover, task/doc migration and watch overflow | `test_registry_reload`, `test_definition_publication_comparison`, `test_env_conformance_comparison`; capture old resources until join and new ones after handover. |
| P27 | Live slots, partial and output deltas, reader/deadline/close flush and terminal settlement | `test_deferred_progress_reopen`, DE26/32–33 output and DE42t/43f2. Multi-document deferred writes store immediately on pipy. Check exact recoverable window and U58 costs. **DE45e2:** `test_de45e2_progress_cuts` (partial and deferred-window kills in fresh processes). |
| P28 | Atomic baseline+subscription, folded deliveries, ended/failed/aborted and listener isolation, windowed views | `test_watches_views_comparison`, `test_completed_comparison`. Revisit live-run/usage projection differences; use 1.5 watches after removal of watchEvents. |
| P29 | Live graph of waits, blocks, sleeps and completing owners; bounded retained contexts/documents | `test_scheduler_retention`, `test_idle_scopes`, `test_scheduler_graph`, DE28e task graph. Check U18–19 budgets in g. |
| P30 | Manual/background/blocking compaction, range/trigger, stale placement, retry, failure, cancellation and usage | `test_compaction_comparison` (DE29i), plus DE42/43 Esc or abort during blocking work. Check next request after a crash. |
| P31 | Fork at concrete entry, asOf/current/initial doc policies, no inherited work/spend, reset/handoff | `test_fork_context`, `test_product_forks`; compare queue and context after a racing reset. **DE45e2:** `test_de45e2_progress_cuts` (boundary/fork in fresh processes). |
| P32 | Per-conversation agents/envs, foreground/background subagents, cleanup and reusable completed children | `test_subagent_tool`, `test_subagent_background`, DE31 and DE32b7. Parent kill while child tool is active leaves one effect. **DE45e2:** `test_de45e2_progress_cuts` (owner/child end in fresh processes). |
| P33 | Stable file namespace, reads/scan/list/watch, shell argv/string, cancellation, spills and overflow | `test_env_conformance_comparison`, `test_env_line_scan_comparison` on local and fake remote. Account for all registered and capability-conditioned Pi cases. |
| P34 | Built-in read/write/edit/bash and available PowerShell, mutation ordering, rich image/text output | `test_coding_tools_comparison`, DE33g. Pair image fixtures, supported processor modes, edit conflict and effect cuts. |
| P35 | Deferred discovery, BM25, name/namespace ranking, hidden tools and frozen schemas | `test_tool_search_comparison`, `test_durable_codemode_discovery`; DE34e records Unicode segmentation differences. |
| P36 | Codemode start/fingerprint/time/seed, journal delivery/issue acknowledgements and gate before new effects | `test_codemode_journal_fixture` (DE35c, first attempts); require DE36 replay through catch-up with the real pinned Python WASI guest. |
| P37 | Changed args/order/global/module or early finish diverges before new effect; reattach and clean owned calls | DE35b interim rerun refusal plus DE36 divergence/cancellation receipt. Refusal alone cannot demonstrate successful replay. |
| P38 | Codemode globals/result mapping, rewindable store and atomic outcome, fork/as-of, directories/images/limits | DE34c discovery and DE37 successful store/result and output receipts. Include Store64 checkpoint boundary and failed run with no store mutation. |
| P39 | Secret-free model catalog, hidden classify/image tools, four concurrent slots, cancellation and once-only usage | DE38c2 pinned comparison `test_codemode_models_comparison` (phase `codemode-models-v1`: Pi's seven `codemode-models.test.ts` cases and the generic-global restart trace, Memory/SQLite, three negative controls), with the DE38 matrix `test_durable_codemode_models`, `test_codemode_model_calls`, `test_de38b5_model_children` (four slots, waiters after the end, SIGKILL in admission and slot wait) and `test_de38b6_model_recovery` (five cuts after a paid effect, one request and one charge). |
| P40 | Submit-root/phase/entry/replay traces, tagged reports, gauges and failing exporter isolation | R15-4 `test_reporting_comparison` is partial. DE39 required for U03, U34–36, exporter failures, sentinel checks and gauges after terminal/close. |
| P41 | Ordinary native CLI/TUI/RPC/SDK recovery and queue/abort/compaction/config/tree workflows | `test_cross_mode_process` covers opt-in handovers. Require DE44c–h receipts from the same **ordinary** commands/factories. **DE45e: holds, declared differences** — `test_adoption_rehearsal` (absent), `test_default_entry_point_audit` (SIGKILL table, `--no-session`, legacy output); [receipt](#de45e-ordinary-entry-points-under-the-released-default). |
| P42 | Private storage lifecycle, viewer without recovery/writes, explicit migration/export, sole writer | `test_legacy_activation`, `test_legacy_reverse_export`, `test_durable_viewer_modes`, DE40/41/44. Include deletion, backup, startup with old data, switch-0 and damaged route. **DE45e: holds** — busy per entry point, viewer beside the writer, switch-0 rollback and reopen, damaged route and deletion fence; [receipt](#de45e-ordinary-entry-points-under-the-released-default). |
| P43 | Storage/env registrars, negative controls, performance bounds and reproducible integrated evidence | `test_pi_comparison_coverage`, native SQLite workload, DE27f/28f budgets, DE45f/g and h. Budgets cannot substitute for correct output. **DE45f:** `test_group_commit_probe` (driver, rule and receipt; D1 not replaced on the decisive cells by DE45q, retained once DE45g's budgets pass, 65 grid cells `pending-quiet`). **DE45g:** `test_budget_acceptance` (driver, status rules and receipt; relative cells `pending-quiet`, findings F1–F4, gap G1; F1 and F2 closed by DE45g2; F3 closed and F4 narrowed by DE45g3 with `test_generation` and `test_current_deltas`; G1 closed and F4 accepted as a documented limit by DE45g4, `output-spill` cells; DE45q on atlas: 13 relative cells pass, F5 open on the 32-task reopen, two 16 MiB cells `pending-quiet`, the progress cells decided on a quiet host; DE45q2: F5 closed on DE45g5's build, 14 relative cells pass, the 16 MiB cells still `pending-quiet`, 61 DE45f grid cells pending). |

**Export coverage for a.** Start at `packages/durable/package.json#exports`
and follow re-exports at the pin. The root Session/Harness/document/task,
submission/conversation, hook/registry, usage, view and report groups map
to P01–32/P40–42. Map `./env` and portable `./env/node` behavior to P33,
`./codemode` to P35–39, `./tool-search` to P35, `./tools` and
`./images` to P34. Map Memory/JSONL/SQLite and their portable host
operations to P01–05, testing registrars and workload exports to P43.
Account explicitly for `./images/node`, `./images/cloudflare`,
`./storage/jsonl/node`, `./storage/sqlite/node`,
`./storage/sqlite/cloudflare`, `./storage/indexeddb` and `./storage/store`
using decision 5. Treat `./package.json` as version/provenance evidence.
For every conditional platform binding check the portable operation under
the corresponding P ID. [Pinned package exports](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/package.json)

## DE45a — frozen inventory and preregistration

**Status: landed.** The worksheet
`tests/fixtures/durable/parity-inventory-v1.json` freezes the inventory and
`scripts/durable_parity_inventory.py` diffs it
([procedure](../durable-reference.md#frozen-parity-inventory-de45a)). The
current worksheet has 43 P rows, 61 U rows, 372 export items over 19 subpaths,
61 registrar cases (32 storage, 29 env, 7 of them capability-guarded) and 13
registrations. `check` compares the worksheet with the plan matrix, the bridge,
this checklist and worker order, the DE01 coverage registry and the digest
below. `check --pi-source <checkout>` also reads the exact pin and passes on
`f9a26365`. Missing, duplicate, stale, changed or unclassified items exit 1.
Each item is classified as `included`, `type`, `excluded` (with a reason) or
`provenance`. DE45a2 keeps the baselines and the re-read on the DE44 candidate.

Preregistration digest: `sha256:f0af362839db00781571ff471657f81c5278082ef802d61193be7207f8c4d0a9`

Decisions taken in DE45a:

1. **One item per named export.** Each item is one name per subpath, values
   and types, with named re-exports followed. `export *`, default exports and
   multi-declarator exports are refused rather than enumerated. Decision 1
   targets a name missing from a broad scenario, so the inventory works by name.
2. **Types are frozen but carry no Python name parity.** A type-only export
   is `type` and has the P IDs whose observable values it describes. Decision 5
   excludes JS types, but a pin change still surfaces.
3. **Excluded items keep their portable counterpart.** Node, Cloudflare,
   IndexedDB, Chord StoreStorage, `registryReader` and the SQLite executor
   types are `excluded`. They name the P ID of their portable operation where
   one exists (for example `./storage/sqlite/node` → P02).
4. **Test registrars cover cases and registrations.** The inventory has the
   case lists of `createStorageConformance` and `createEnvConformance` with
   their capability guards. It also has every registrar call under
   `packages/durable/test` and `test-workers`. Cases carry their semantic P
   IDs, and registrations carry the backend P ID plus P43. Calls of
   `registerEnvConformance` in `packages/env` are outside the audited package.
   DE45d keeps P33's local and fake-remote coverage.
5. **The bridge class is copied verbatim.** An X-only row is `excluded`, and a
   row with any R/A/V obligation is `included`. P IDs that the bridge names
   cannot be dropped; U01 (P07, P21) and U18/U19 (P29, P43) inherit theirs
   from the bridge text. U60 names other rows instead of P IDs, so its P IDs
   are exactly the union of the rows of U20, U40, U43 and U45, and the checker
   enforces that equality.
6. **The pin is read, never built.** The script reads `git show` of the exact
   commit and tree with replacement objects disabled. It records the sha256 of
   the raw bytes of each file read. A case counts as capability-guarded only
   inside braced `if` blocks; a case under `else`, an unbraced `if`, a loop,
   a callback or an operator is refused, as are names that are not one plain
   literal. Ordinary pytest
   checks the documents and a synthetic git pin. The real-pin diff is the
   recorded command and needs no Node.
7. **The D1 workloads are two interactions.** Both end in a streamed
   response: one with one tool, one with three parallel tools. The decision
   rule names only those two workloads.
8. **Baselines move to DE45a2.** They need an exclusive host and the
   identified last pre-switch build. The current shared-host CPU limit forbids
   load runs. Workload counts, thresholds and the baseline rule are frozen
   here.

## DE45a2 — same-host baselines and candidate re-read

**Status: the driver, the re-read and the recorded samples landed. A cell
is a baseline only with five quiet samples; the aggregate names each cell
that is still `pending-quiet`, and DE45g takes no candidate sample of such a
cell. After the evening re-measurement of 2026-12-10 (19:37–21:40 UTC, 57
samples, none overlapped) 11 of the 16 cells were baselines: all eight
write-tail cells, fanout with 32 tasks and both 1 MiB publication cells.
The night run of 2026-12-11/12 (23:48–03:48 UTC, 23 samples, none
overlapped) added fanout with 128 tasks, both 4 MiB publication cells and
the Memory 16 MiB publication cell, so 15 of the 16 cells were baselines.
DE45q's window of 2026-12-14/15 measured the SQLite 16 MiB publication
cell on Python 3.15.2 (five quiet samples, 01:49–05:02 UTC; five earlier
ones on Python 3.15.3 are `superseded`), so all 16 cells are baselines
([below](#de45a2-pending-quiet-cells),
[DE45q](#de45q-quiet-window-measurements-on-atlas)).**
`scripts/durable_budget_baselines.py` owns the workloads of g's relative
time/RSS cells and records their baselines
([procedure](../durable-reference.md#same-host-budget-baselines-de45a2)).
Build: pipy `ae866625` (origin/main, the pre-switch build: DE36, DE37,
DE39–DE44 except DE44h), measured as its `src` tree on atlas (macOS,
arm64). Raw samples:
`tests/fixtures/durable/budget-baselines-v1.samples.jsonl`; aggregate,
limits and pending items: `tests/fixtures/durable/budget-baselines-v1.json`.
`tests/durable/test_budget_baselines.py` checks that the aggregate is
exactly the aggregate of the samples under the driver's workload digests.

Decisions taken in DE45a2:

1. **Which cells are relative.** Every g quantity with a stated bound keeps
   it and gets no baseline: DE03d1 (seconds, MiB), DE27f reads (5 s), DE28f
   thawed tokens (64) and history reads (zero), U18/U19 (counts) and
   progress/output (2.5x for 2x chunks, a ratio within one run). The
   relative cells are the ones g names without a bound: DE27f's write-side
   tail and checkpoint cost (Memory 0/16/128/1,024 and SQLite
   0/16/128/512 deltas since the base), DE28f's baseline acquisition,
   delivery, p95 publish latency and peak RSS (Memory and SQLite at 1, 4
   and 16 MiB with the supported 16 watchers), and the fanout row's p95
   reopen-to-first-runnable, catch-up time and peak RSS (SQLite after
   SIGKILL with 32 and 128 tasks).
2. **Files.** The preregistration names no file, so the samples and the
   aggregate sit beside the worksheet. One JSON line per sample holds the
   cell, the build (commit and `src` tree), the cell's workload digest, the
   machine (host name, OS, CPU, Python, SQLite, timer), the host load right
   before and
   after (`uptime` and `vm_stat` free pages), the noisy flag, the
   heavy-slot pool beside the sample and the overlap flag, the exit,
   peak RSS (`wait4` of the sample process), CPU time and every raw latency
   with the workload's read-back counts.
3. **Statistic.** A sample is noisy when the 1-minute load was above 2
   before or after it; the aggregate recomputes the flag from both readings
   and refuses a sample whose flag contradicts them, and it refuses samples
   of more than one build or host. A sample is overlapped when another
   heavy-slot command shared the pool with it: another held slot in
   `heavy-slot --status` right before the sample, or an admission (`start`
   line of the pool's log) in another slot while it ran; a sample outside a
   slot counts as overlapped. The aggregate recomputes this flag too. A
   quiet sample is successful, not noisy and not overlapped. A cell's
   baseline is the median of the first five
   quiet samples in recorded order (no choice among quiet
   samples) of p95 latency and of peak RSS, plus the median of the
   workload's other times; DE45g's limit is 1.25x each. Noisy, overlapped
   and failed samples stay in the raw file. A cell with fewer than five
   quiet samples is `pending-quiet`: rerun `measure` for it on a quiet host
   (after 20:00 local time on atlas) and re-aggregate. The baseline is never
   raised after DE45g has taken a candidate sample.
   **Superseded daytime samples (coordinator, 2026-12-10).** Since
   agent-stuff `9c5497a` `heavy-slot --exclusive` takes the exclusive lock
   and one slot, and ordinary commands keep running beside it. Every sample
   taken before the overlap check (the daytime run of 12:35–14:42 UTC
   and four evening samples of 18:05–18:21 UTC on 2026-12-10) carries a
   `superseded` reason in the raw file; the aggregate counts it per cell
   and never uses it, and it is exempt from the digest check (several
   were taken under an earlier digest). The evening run measured twelve
   of the 16 cells again; the four 4 and 16 MiB publication cells got no
   sample in it. The night run of 2026-12-11/12 measured three of them
   and the 128-task fanout to five quiet samples; SQLite 16 MiB still has
   none ([pending cells](#de45a2-pending-quiet-cells)).
   **Evening procedure.** The recorded run started an attempt only while
   the pool had no holder or waiter. Its first longer samples showed that
   such a sample raises the load by itself: the first 32-task fanout
   sample started at 1.42 and ended at 2.28, the one 128-task sample went
   from 1.10 to 2.13 (both noisy, kept in the raw file). The load
   thresholds come from these samples: a later attempt also waits for a
   1-minute load of at most 1.5 (write tail), 1.2 (32-task fanout, 1 MiB),
   1.0 (128-task fanout, 4 MiB) or 0.9 (16 MiB). Every recorded write-tail,
   1 MiB and later 32-task sample started within its threshold; the one
   128-task sample (21:38 UTC) predates its threshold. Every sample of the
   night run of 2026-12-11/12 started within its threshold. Each cell runs
   until it has five quiet samples or three samples that do not count
   (noisy, overlapped or failed), and then stays `pending-quiet` until a
   later quiet window.
   **Proof of the slot (re-review, 2026-12-11).** Empty overlap lists
   only show that nobody was seen. Since this repair `measure` opens the
   log window before it reads the pool status, starts it at the whole
   second before (the log cuts its times to seconds), treats
   `HEAVY_SLOT_HELD=none` as no slot, and adds an `unproven` list: the
   sample's slot not held in the status, or no `start` line of that slot
   in the pool log at or before the window whose pid is the sample's
   process or one of its parents (heavy-slot logs the pid of the command
   it runs). After the sample it reads the status again (`held_at_end`)
   and reads the log until two reads one second apart agree (at most five
   reads; a log that keeps changing, or a missing or failed status, is unproven,
   and the measurement is kept). A sample with anything in `unproven` or
   `held_at_end` is overlapped. Limit: a command that starts and ends
   within the sample and whose log line heavy-slot's detached writer
   loses (it gives up on a hanging log) or writes later than those reads
   is not seen; the log has no completion signal, and the load check is
   the backstop (decision of re-review 3: marking every sample unproven
   for it would leave no baseline at all). The evening samples (all before 22:00 UTC on
   2026-12-10) were recorded before this check and carry neither list;
   they stay as recorded (decision: they were taken in exclusive slots
   on atlas under the procedure above, and re-measuring is DE45a2's next
   quiet window, not this repair), and `overlapped` judges them on the
   lists they carry. The aggregate refuses a sample from 22:00 UTC on
   that lacks them.
4. **One process and one exclusive slot per sample.** Each sample runs in
   a fresh process (peak RSS is the cell's own) under
   `heavy-slot --exclusive -- timeout N`. The sample process (and the
   fanout seeder) imports `pipy_harness` from this checkout's `src` and
   refuses any other copy, so the recorded build is the measured one. A warm-up precedes the timed
   operations in every sample (a warm-up document, publication or reopen).
5. **Frozen counts, one digest per cell.** A cell's digest covers the cell,
   its workload's numeric counts (not their prose) and the statistic: 32
   timed delta commits after a 16-delta warm-up document; 16 watchers of
   each kind, 64 KiB transcript entries (items of 6- and 54-digit fields,
   the encoded payload bytes recorded), 16 items per timed publication, one warm-up and
   eight timed publications; one warm-up and ten timed reopens of a fresh
   copy of the killed file. Adding a cell or workload (the WASI cells) keeps
   the samples of the others. DE45g samples the same cells with the same
   digests, on the candidate's `src`.
6. **Publication timing.** `p95_s` is the commit, which publishes on the
   Session line; `deliver_p95_s` runs until every completed projection
   delivered a capture of that publication (its `publication_seq`) and
   each of the 16 view observers advanced (counted per observer). The next publication starts only then, so
   no capture is coalesced into the next sample. **Eight timed
   publications.** On this build a completed projection
   rescans the watched conversation's whole transcript for every
   publication (the DE09 cost debt that DE28f bounded in thawed tokens on
   the publishing thread, not in time). In the quiet evening baselines at
   1 MiB the commit's p95 is 3.4 ms (Memory) and 8.7 ms (SQLite), while
   delivering one publication to the 16 watchers takes 2.2 s and 3.6 s
   (median delivery p95). At 4 MiB (night baselines of 2026-12-12) the
   commit's p95 is 3.7 ms and 9.5 ms and delivery takes 8.4 s and 14.1 s;
   at 16 MiB on Memory the commit's p95 is 3.9 ms, delivery takes 34.1 s
   and the peak RSS is about 3.2 GiB (3,482,550,272 bytes; a sample takes
   about 5.7 minutes). Two 16 MiB trial samples taken before the per-observer delivery
   barrier (not in the recorded file) delivered in about 54–61 s with a
   peak RSS of about 3.6–3.8 GiB. Eight timed
   publications keep a 16 MiB sample within its 40-minute slot; their p95
   is the slowest of the eight. Fanout catch-up grows faster than the task
   count (about 0.9 s for 32 tasks, 9.5 s for 128). This is the recorded
   behaviour of the pre-switch build, not a verdict: DE45g decides it
   against the supported load.
7. **The driver uses public native APIs only** (Storage, Session,
   scheduler, watches), so DE45g can add a missing workload and take its
   baseline on `ae866625`'s `src` before any candidate sample, which is the
   preregistration's "first qualifying build".

### DE45a2 pending-quiet cells

| Cell | Attempts | Why it has no baseline yet |
| --- | --- | --- |
| `de28f-publication/sqlite/16mib` (**baseline since DE45q**: five quiet samples on 2026-12-15, commit p95 11.0 ms, delivery 57.6 s, peak RSS 3,990,634,496 B) | 0 (evening of 2026-12-10, night of 2026-12-11/12, night of 2026-12-13/14) | A sample of several minutes keeps one core busy throughout, so it needs a start at a 1-minute load of 0.9 or below. The night run took the Memory 16 MiB cell first (same threshold, listed first) and used each window at or below 0.9 (00:09, 01:11, 02:44, 02:57 and 03:42 UTC) for its five quiet samples; the load did not fall to 0.9 again before the run's last start time (05:20 local). The DE45f window of 2026-12-13/14 (after the batch gate, about 21:35–04:20 UTC) took this cell first and never started it: the load stayed between 0.99 and about 3.6 while a scheduled host job held one core. |

Measured since the evening run (night of 2026-12-11/12, 23:48–03:48 UTC,
build `ae866625`, each sample in its own `heavy-slot --exclusive` slot with
no other admission in the pool; the overlap report shows 23 exclusive runs
and no ordinary command beside any of them):

| Cell | Samples (quiet, noisy) | Start load | Baseline p95 | Peak RSS |
| --- | --- | --- | --- | --- |
| `fanout-reopen/sqlite/128` | 6 (5, 1: 0.94 before, 3.79 after) | 0.94–0.99 | 58.7 ms (catch-up 9.5 s) | 63,733,760 B |
| `de28f-publication/memory/4mib` | 5 (5, 0) | 0.94–0.99 | 3.7 ms (delivery 8.4 s) | 930,660,352 B |
| `de28f-publication/sqlite/4mib` | 7 (5, 2: ended at 2.44 and 2.06) | 0.93–1.00 | 9.5 ms (delivery 14.1 s) | 1,068,171,264 B |
| `de28f-publication/memory/16mib` | 5 (5, 0) | 0.77–0.90 | 3.9 ms (delivery 34.1 s) | 3,482,550,272 B |

The noisy samples ended above a 1-minute load of 2 while nothing else held
the pool (load from outside heavy-slot); they stay in the raw file.

The owner of the remaining cell is DE45a2's measurement: rerun `measure` for
it in an exclusive slot on a quiet atlas (to five quiet samples
or three that do not count) and re-aggregate, before DE45g takes a
candidate sample of that cell. The load rule counts the sample's own
process; this is the coordinator's rule and stays as it is.

Pending, with owners (also in the aggregate's `pending`):

| Item | Owner | Reason |
| --- | --- | --- |
| WASI journal deliveries 100/1,000 after a killed real guest (fanout row) (**cells since [DE45g7](#de45g7-the-wasi-journal-delivery-budget-cells)**: `wasi-journal-reopen/sqlite/100` and `/1000`, `pending-quiet`; no longer a pending item) | DE45g | No native workload drives the durable codemode tool through a killed guest at those sizes on this build (DE36d's stress uses three short scripts). DE45g adds it to the driver and takes its baseline on `ae866625` first. |
| DE38 models and installation (P39; DE45d dependency) | DE45g | Delivered (DE38a1–DE38c2, closed by the `codemode-models-v1` comparison; DE45d audits P39). No relative cell of DE45g measures DE38's model children, so no baseline is due; DE45g adds the cell and its baseline on the pre-switch `src` first if it needs one. |
| DE44h default switch (P41, P42; DE45e dependency) | DE44h | Blocked by DE44g's limit 8. Nothing measured; DE45 audits h on the integrated revision. |

**Re-read on the candidate.** On `ae866625` `check` and
`check --pi-source` (pin `f9a26365`) both pass (again in the evening
re-run of 2026-12-10): the worksheet, plan, bridge,
checklist, worker order, coverage registry and preregistration digest
agree, and every evidence module of P01–P43 exists. Of the DE36–44
deliveries the checklist reads, DE36a1–d, DE37a–d, DE39a–f, DE40a–e, the
DE41 staging, activation and reverse migration, DE42 with its PTY kill test
and u1–u2, DE43a–g, and DE44a–g, i, j and k are on main; DE44h is
pending as above, and DE38 has landed since (DE38a1–c2, audited by
DE45d). DE42u3–u7 are open follow-ups the checklist does not
name.

## DE45b — storage, document, task, abort and submission receipt

**Status: landed on branch evidence (2026-12-10).** The receipt
`tests/fixtures/durable/de45b-receipt-v1.json` audits P01–P13 and P29 on
base `ae866625` plus this change; DE45h records the integrated SHA.
`tests/durable/test_de45b_receipt.py` binds it to the DE45a worksheet:
each DE45b row once, each checklist evidence module and each in-scope
bridge row named, each check and cut naming tests that exist, each claimed
backend visible in the module or in the comparison script or shared backend
fixture it uses, each pinned Pi case digest equal to the worksheet's, the
Pi phase of every evidence module that drives a comparison script, each
phase run on the base revision bound to that revision's manifest digest
through Git, and each preregistered DE45b cut point covered on SQLite and
JSONL
([reproduction](../durable-reference.md#de45b-audit-receipt)).

The Pi side ran on Node 26.13.0 (official tarball, SHA-256 as in DE40e) and
npm 11.20.0: a fresh acceptance and reference (`kernel-memory-v1` and
`durable-abort-v1` traces equal), then the storage, memory, session guard,
session commit, SQLite, documents, session checkpoints, task creation,
task runtime, definition publication, failed-migration orphan,
restart-policy, cold migration, ordinary-owned-live and `storage-jsonl-v1`
phases, and `durable_parity_inventory.py check --pi-source`. Every phase
reports `PASS` after the repair below. The native side ran the 44
evidence modules of the receipt once.

| ID | Verdict | Pi phases | Native backends | Left to |
| --- | --- | --- | --- | --- |
| **P01** | holds | storage, memory, guard, commit, `kernel-memory-v1` | Memory; SQLite, reopen and JSONL (Session restart cuts) | D1 decision (U13): DE45f |
| **P02** | holds | storage, SQLite | SQLite and reopen; contract cases on all five | DE03d1 budgets: DE45g |
| **P03** | holds | storage, memory, `storage-jsonl-v1` | Memory, SQLite, JSONL and their reopen | — |
| **P04** | holds | documents, checkpoints | Memory, SQLite, reopen | — |
| **P05** | holds | — (ported Pi cases) | all five, zero and default retention | DE27f budgets: DE45g |
| **P06** | holds after repair | task creation, task runtime | Memory, SQLite, reopen; kills on SQLite and JSONL | — |
| **P07** | holds | definition publication, orphan, restart policy, migration | SQLite; restart-limit kills on SQLite and JSONL | — |
| **P08** | holds, two declared differences | — (ported Pi cases) | Memory, SQLite, reopen | — |
| **P09** | holds | ordinary owned live | SQLite; Memory, SQLite, reopen | — |
| **P10** | holds | `durable-abort-v1` | Memory, SQLite, reopen; withdrawal kill on SQLite and JSONL | — |
| **P11** | holds | — (ported Pi cases) | Memory, SQLite, reopen; admission kills on SQLite and JSONL | — |
| **P12** | holds | — (ported Pi cases) | Memory, SQLite, reopen | — |
| **P13** | holds | — (ported Pi cases) | Memory, SQLite, reopen | — |
| **P29** | holds | — (ported Pi cases) | Memory, SQLite, reopen | — (U18/U19 pass since DE45g2) |

**Cuts.** `tests/durable/test_de45b_submission_cuts.py` runs the
preregistered submission cuts on SQLite and portable JSONL: before the
admission commit, after a busy steer and a busy follow-up admission, and
after the admission commit before the client's acknowledgement. A paused
writer child signals the cut from inside the storage call and blocks until
the parent's SIGKILL. The faux provider counts each external call in a file
outside the store. A fresh writer resends the request key and runs; a
fresh reader reopens, resends the key and writes nothing. Both report the
same identities, entry sequences, submissions, the inbox document, full
task rows, the completed view's usage, display keys, runs and outcomes, and
external call counts, and SQLite and JSONL recover the same state. The
resend returns the stored entry, run and submission; the recovered inbox
item keeps its steer or follow-up mode; each answer is the result entry of
the completed run its receipt names, and that run took the submission's
entry as input. A queued input is
placed exactly once, or withdrawn exactly once by an abort, and a resend
before admission is the first admission. The portable JSONL points
(sidecars, marker, unlink, failed read, commit and close) are DE40d's and
DE40b's tests, named in the receipt. The task-effect points of the
run-admission cut (committed intent, external effect, saved receipt) are
only partly covered. DE40d kills a task after its external effect and
before the receipt on SQLite and JSONL, with one recovery in the test
process and no fresh-reader second reopen; the receipt marks that cell
`partial`. No test kills right after the effect-intent commit or right
after the effect's receipt is stored. Those two cells name task-boundary
and storage-commit kills as related evidence only; the receipt marks them
`related` and the exact kills open. All three are left to DE45c's
provider and tool effect cuts. Negative
controls (a lost field, a repeated effect, a late write, a stale head)
must each make the recovery comparison fail; a mutant that drops JSONL's
request index fails every JSONL case and leaves SQLite green.

**Finding DE45b-F1 (P06, repaired).** The Pi-attested `task-runtime-b-v1`
phase exited 2 (`Task runtime native import drift`). The native run imports
eight closure modules lazily (for example `submissions.py` and
`inbox.py`), so the module sets before and after it differed. Ordinary
pytest never ran that check. `native_run` now records the modules after
the run. It and the fresh-process `attest()` share one check: the record
may add the run's lazy imports but must hold every loaded module, stay in
the closure and match the current bytes. The phase passes on a fresh
acceptance and its result attests in a fresh process. No behaviour difference was found.

Decisions taken in DE45b:

1. **Product cuts on JSONL go through the store factory seam.** The product
   route is SQLite only. The preregistration adds JSONL as a DE45b kill
   backend, so the cut test routes the product's store factory to
   `open_jsonl_storage`; the same Session, admission and inbox code runs.
2. **Run-admission effect points stay with the task runtime.** Committed
   intent, external effect and saved receipt are task effects; DE40d kills
   the external effect before its receipt on SQLite and JSONL. The kills
   after the intent commit and after a saved receipt, and the provider and
   tool effects, are DE45c's.
3. **Projections follow the preregistration.** Within one store the first
   recovery and the second reopen compare every stored field. Across
   backends, provider attempt identities and wall-clock values are opaque
   and left out.
4. **Backend claims are guarded, not proven, by the checker.** It looks
   for each claimed backend in the module, its comparison script or the
   shared backend fixture it imports. The receipt names the tests that
   exercise each claim.
5. **The receipt keeps the digests it was tested with.** The manifest
   digests are those the Pi phases attested. Phases run on the base
   revision are checked against its manifests through Git; the repaired
   phase ran on this change, whose digests later re-pins replace. DE45h
   reruns the chain on the integrated SHA.
6. **`coverage.json` is unchanged.** P rows stay `OPEN` until DE45h.

## DE45c — provider, tool, agent, wire, ownership, fork and compaction receipt

**Status: landed on branch evidence (2026-12-10), with open rows.** The
receipt `tests/fixtures/durable/de45c-receipt-v1.json` audits P14–P26 and
P30–P32 on base `fe0468d9` plus this change; DE45h records the integrated
SHA. `tests/durable/test_de45c_receipt.py` binds it to the DE45a worksheet
as DE45b's test does (each row once, checklist modules and bridge rows
named, named tests present, claimed backends visible, pinned case digests
equal to the worksheet's, every phase bound to its manifest on the base
revision through Git, or, for a phase rerun after its repair, on the clean
revision it ran on). In addition a row is `open` exactly when it lists a
gap with an owner, a phase that exited 2 keeps its row open through a gap
owned by the finding's repair, the wire inventory is bound to
`provider_checkpoint.FAMILIES` and to the preregistered compare list, and
the live path is pending with its owner on P16 and P17
([reproduction](../durable-reference.md#de45c-audit-receipt)).

The Pi side ran on Node 26.13.0 (official tarball, SHA-256 as in DE40e) and
npm 11.20.0 on the clean base tree: a fresh acceptance and reference with
six trace compares equal (`context-heads-v1`, `tool-recovery-v1`,
`harness-round-v1`, `env-conformance-v1`, `kernel-memory-v1`,
`durable-abort-v1`), then the checkpoint, generation, tool, interrupted,
definition publication and environment conformance phases (`PASS`) and
`durable_parity_inventory.py check --pi-source` (`OK`). The details,
headless and reporting phases exited 2 (finding DE45c-F1); after the
DE45c-R1 repair they pass ([below](#de45c-r1-lazy-imports-in-the-headless-details-and-reporting-phases)).
The native side ran the 68 modules the receipt names once.

| ID | Verdict | Pi phases and traces | Open (owner) |
| --- | --- | --- | --- |
| **P14** | holds | `context-heads-v1` | — |
| **P15** | holds after repair | checkpoint; details and reporting (rerun after DE45c-R1) | — |
| **P16** | open | generation | live path (owner, live evidence); cache e2e ports (offline parts closed by [DE45h](#de45h-status-and-final-record-2026-12-16), hit ratios join the live path) |
| **P17** | open | generation; headless (rerun after DE45c-R1) | live path (owner, live evidence) |
| **P18** | holds, declared difference | generation | — (U61 classifiers and counted retries repaired by DE45c-R2; inner SDK retries closed by DE45c-R5; Codex's own loop and server wait headers declared) |
| **P19** | holds | generation | — (`totalFromProvider` and tool usage settlement repaired by DE45c-R2; extension-tool usage closed by DE45c-R5) |
| **P20** | holds, declared projection | tool | — (U49 closed by DE45c-R3) |
| **P21** | holds | interrupted, `tool-recovery-v1` | — |
| **P22** | holds, declared differences (after DE25e) | `harness-round-v1` | — (overlapping parallel execution closed by DE25e, `test_round_lane`; at most 8 concurrent calls, call-order live tool events and one-at-a-time rounds in awaited child conversations declared) |
| **P23** | holds | — (ported Pi cases) | — (usage of nested calls closed by DE38b4, `test_de38b4_nested_usage`) |
| **P24** | open; holds after DE45h | — (ported Pi cases) | model selection through a changed registration (closed by [DE45h](#de45h-status-and-final-record-2026-12-16)) |
| **P25** | holds, declared difference | — (ported Pi cases) | — (U45 abort results and U47 closed by DE45c-R4; nested calls a caller ends in its own commit settle without afterTool, DE24c) |
| **P26** | open; holds after DE45h | definition publication, env conformance, `env-conformance-v1` | in-flight generation handover evidence (closed by [DE45h](#de45h-status-and-final-record-2026-12-16)) |
| **P30** | holds, declared projection | — (DE29i comparison in pytest) | — |
| **P31** | holds, documented contract | — (ported Pi cases) | — |
| **P32** | holds | — (ported Pi cases) | — |

**Wire inventory.** Each of the ten transport members of
`provider_checkpoint.FAMILIES` (eleven on this base) has an actual durable
prepare, wire and settlement through a synthetic wire
(`test_product_profiles.py`), and the provider checkpoint tests reconstruct
its headers from auth; the eleventh, `fake`, settles without transport or
auth. The receipt indexes the eight
preregistered comparisons with their tests; three name a gap (provider
totals, inner SDK retries, the LiteLLM overflow pattern). It also indexes
actual wire attempts and possible charges: one call for each of nine
families and none on resume after the receipt, one SSE request for Codex
(not resumed), no transport for the fake family; 1 + retries under the
retry budget, where every synthetic response is an error, so provider
billing of a failed attempt stays unobserved; two attempts
when a request is killed in flight, the first stored as an aborted partial
(paid uncertainty); one request and repeated polls of the same handle when
a deferred poll is killed; three provider calls for a CLI killed while the
call is in flight or before its receipt, two otherwise. The one supported
live path (start, stream, kill, reopen, tool, retry, cancel) needs provider
credentials, which the audit host does not hold; it is pending with owner
"owner, live evidence", and every family is recorded as offline-only.

**Cuts.** `tests/durable/test_de45c_effect_cuts.py` closes the two
run-admission cells DE45b left open and the second reopen of the third.
A paused writer child kills right after the effect-intent commit, right
after the external call or right after the effect's receipt is stored, on
SQLite and portable JSONL. A fresh writer resumes, a fresh reader reopens,
and both report every stored task field, the conversations and their
entries, the external call log and the applied keys. A keyed effect is applied again after a cut
before its receipt (a second call, one application); an unsafe effect ends
`failed` with the uncertainty and never invents success; a stored receipt
is never followed by a second call. SQLite and JSONL recover the same state
apart from wall-clock times. Ten negative controls fail the comparison: a
lost field, a repeated effect, a write after the cut and a stale head in the
second reading, and a lost field, a conversation or entry write, a lost
input, an abort flag or a lost start time in every reading after the cut;
each reading is checked against the state the cut child created and the
exact fields a created, reopened and settled task stores.
The six `progress-and-ownership` points are `partial`: existing SQLite
kills (DE17 generation, deferred progress, owned abort, subagents, forks)
compare two reopens in the test process, so the fresh writer and reader
processes of the protocol are left to DE45e. DE45e2 closed them: all six
are complete ([receipt](#de45e2-fresh-process-progress-and-ownership-cuts)).

**Finding DE45c-F1 (P15, P17; repaired by DE45c-R1).** Phases
`headless-cli-v1`, `normal-details-v1` and `retained-tool-reporting-v1`
exited 2 with "pure import scope differs": the native headless run imports
closure modules lazily (`durable_cli` opens the host agent with extensions,
MCP and the tool rows) that the comparing process's pure scope lacks. On
the base revision the recorded map held 433 modules against 370 in the pure
scope; each of the 63 extra modules is in the closure with its current
bytes, and no pure-scope module was missing. The phases also failed on
`17ce117e` and `e82e7970^` on this host, so this is not a regression of the
audited range, and no behaviour difference was observed.

Decisions taken in DE45c:

1. **A row with a gap is `open`, not `holds`.** The receipt adds the
   verdict `open` and a gap list (`behavior`, `evidence`,
   `invalid-evidence`, `pending-live`), each with an owner. Behaviour gaps
   are scoped repair slices DE45c-R1–R4 or an existing owner (DE38b4 for
   nested-call usage); missing tests that no behaviour finding backs are
   DE45h's; the overlapping parallel execution keeps the
   owner decision DE25e as its owner.
2. **Native fork spend is checked with Pi's numbers.** The new
   `tests/durable/test_de45c_fork_usage.py` replays Pi's `fork-usage.mts`
   observations on Memory, SQLite and reopened SQLite: the fork's buckets
   start empty and parent and child keep separate totals. No native writer
   records tool usage, so the test seeds the tools bucket directly, as Pi's
   case records synthetic charges; tool usage settlement is a P19 gap. It answers the
   "native fork accounting" note of the evidence ledger for P19/P31; DE45h
   updates the ledger when it reconciles the rows.
3. **The effect cuts use the task runtime.** The intent, effect and receipt
   points are task effects; the CLI's provider and tool cuts
   (`test_cli_process.py`) are named in the same cells as further evidence.
4. **The live path is recorded, not run.** No credentials were looked for.
5. **`coverage.json` is unchanged.** P rows stay `OPEN` until DE45h.

### DE45c-R1 — lazy imports in the headless, details and reporting phases

**Status: landed on branch evidence (2026-12-10).** The DE45b-F1 pattern
applied to the three phases. `check_native_modules` in
`scripts/durable_headless_comparison.py` is the one check of the three, at
run and in the fresh-process `attest()`: the recorded module map is a
non-empty mapping whose every entry is a `pipy_harness` or `pipy_session`
source module (the only modules the producer records) inside the phase
closure with its current bytes, and it holds every module the comparing process has loaded
with the same bytes; it may add the modules the native run imported lazily.
A module outside the closure, with changed bytes or missing from the
record still fails. The tests in `test_headless_comparison.py`,
`test_details_comparison.py` and `test_reporting_comparison.py` fail
without the change ("pure import scope differs") and cover each refusal.
On the clean repaired revision one fresh acceptance and the headless,
details, reporting and interrupted phases exit 0 on Node 26.13.0, and
`attest()` of each run passes in its own fresh process. The receipt
records the three repaired phases with that revision and its manifest
digests; P15 holds, P17 stays open only for the live path.

Decisions taken in DE45c-R1:

1. **The pure scope stays the lower bound.** The comparing processes keep
   their explicit lazy roots and their import of the native producer, so
   the record must still hold those modules; the check only stops
   requiring equality.
2. **One check in the root of the three phases.** Details and reporting
   inherit headless's closure, so the check lives in
   `durable_headless_comparison.py` and takes the phase closure and label.
   DE45b's task-runtime check is not merged with it: its closure and its
   before/after recording differ, and moving it would re-pin more phases
   for no behaviour.
3. **The interrupted phase is rerun but not re-recorded.** Its closure
   includes the three scripts and it passes on the repaired revision; its
   receipt entry keeps the base run, which stays valid.
4. **The receipt pins the branch revision the phases ran on.** As in
   DE45b, the coordinator refreshes `tested_revision` and the manifest
   digests after a rebase. The receipt test requires that revision to hold
   the repair (the phase script uses the shared check and the manifest
   differs from the failing base one), so the base run cannot pass as the
   rerun (review 1).
5. **Extra entries are source modules only.** Equality made extra entries
   impossible before; accepting the run's lazy imports must not accept
   other closure files (docs, scripts, tests) as imports, so an entry
   outside `src/pipy_harness/` and `src/pipy_session/` fails (review 1).

### DE45c-R2 — U61 classifiers, provider totals and tool usage (P18, P19)

The repair carries what U61 and Pi's tool usage settlement add at the pin;
both rows stay `open` through the remaining limit DE45c-R5, and
`coverage.json` keeps them `OPEN` until DE45h. The receipt marks DE45c-R2
`repaired` with its commits, adds DE45c-R5, and its wire compare list now
names one gap (inner SDK retries) instead of three.

- **Classifiers (P18).** `provider_retry.py` takes pi-ai 1.5.0's
  `retry.ts` and `overflow.ts` patterns: the non-retryable Zhipu usage limit
  (`"code": 1308`) and workplace limit, LiteLLM's "context window exceeded",
  "prompt exceeds max length", HTTP 413 and the current retryable list with
  its status lookarounds. `test_de45c_r2_classifiers.py` pins the cases;
  22 of them differed before the repair.
- **Counted SDK retries (P18).** The durable transport makes one attempt;
  every retry is a stored generation attempt. The new test counts transport
  calls against stored attempts under `retry.provider.maxRetries` on Memory
  and SQLite with reopen.
- **Provider totals (P19).** An OpenRouter answer with complete usage
  accounting stores the billed total and `totalFromProvider`, as
  `applyOpenRouterReportedCost` does, on the answer, in session JSON and in
  `pi.usage`.
- **Tool usage (P19).** A tool's `ToolExecutionResult.usage` is stored on
  its result and added to `pi.usage.tools` under the tool's name in the
  commit that appends the result (Pi `appendToolResult`, the pinned
  `harness-inbox.test.ts` cases, including `afterTool` replacing the usage),
  on Memory, SQLite and reopened SQLite.

Decisions:

1. **Classify at the HTTP edge, keep only a label.** Native error messages
   carry no provider prose, so the adapter classifies `"<status> <body>"`
   once and stores only `provider_error_class` (`context_overflow`,
   `usage_limit`, or `transient` for a retryable body behind a status Pi
   would not retry by itself). Readers on the retry and overflow paths use
   the label beside the sanitized message, and a structured status 413
   counts as overflow for adapters that build their own errors. This keeps
   the privacy rule and gives the same decision as Pi.
2. **Inner SDK retries are a limit (DE45c-R5).** Pi's
   `streamOptions.maxRetries` retries inside one durable attempt and is
   frozen in the request checkpoint. Native resolves `stream` settings but
   applies none of them. Honouring them needs the frozen options in the
   checkpoint shape, which is more than a slice, so this repair adds the
   attempt-count evidence and leaves the behaviour to DE45c-R5.
3. **The flag is stored only when true.** Pi writes `false` for an
   estimate and the comparisons already drop it; native writes the key only
   for a billed total, so every estimate keeps its bytes. Canonical codec V5
   adds `AgentUsageCost.total_from_provider` and
   `AgentToolResultMessage.usage`, each present only when set.
4. **`pi.usage` keeps a key's first flag.** Pi `recordUsage` copies the
   first record and `addUsage` sums `total` without touching the flag;
   native does the same.
5. **`afterTool` replaces usage with `AgentToolResultTransform.usage`.**
   Pi's hooks return `usage` beside the content; native hooks return the
   transform, whose new optional `usage` replaces the result's and whose
   absence keeps it (`afterResult.usage ?? result.usage`).
6. **Extension tools report no usage (DE45c-R5).** The extension tool
   result has no usage field; adding one is an extension API change.

### DE45c-R3 and R4 decisions

**DE45c-R3 (P20, U49): landed on branch evidence (2026-12-10).** The
durable `call` phase validates arguments as Pi's `validateToolArguments`
(`tools/pi_schema.py`, used by `HarnessExecutor`; see
[argument validation](../durable-tools.md#argument-validation-as-pi-de45c-r3)).
The expected values come from the pin: `pi_schema_arguments_capture.mts`
runs the pinned `validateToolArguments` and `structuredOutputError` source
(their types stripped, pi-schema imported from `packages/schema/src`) over
137 cases (`pi_schema_arguments_cases.py`: the pinned harness-tools,
tool-args-typebox and structured-output arguments, then every coercion rule
and every message of the keywords the native validator enforces), captured
on Node 26.15.0 (pi-schema is plain JavaScript; the reference chain's pinned
26.13.0 is not needed for it); the fixture records the digests of the eight
source files. `test_de45c_tool_arguments.py` compares them all and runs
coerced, re-coerced (after `beforeTool`) and refused calls through tool
tasks on Memory and SQLite with a reread after reopen. The
`test_tool_callers_structured.py` difference for the structured-output
wording is gone; P20 keeps the DE24e2d `[error (<code>)]` projection.
Decided by the worker:

1. **The durable Harness only.** The ordinary (non-durable) loop keeps
   `validate_foreign_arguments` and the strict validator: P20 is the
   durable Harness's contract, the product runs tools through it since
   DE44, and changing the ordinary loop's wording would touch its own
   tests without a Pi comparison that needs it.
2. **One validator for both schema modes.** Pi validates every tool's
   arguments with pi-schema, built-in tools too, so strict schemas are
   coerced as well; they stay closed where they leave out
   `additionalProperties` (pipy's strict rule, also pi-schema `obj()`'s
   default). Three existing tests used a number for a string or `true` for
   an integer as malformed arguments; Pi accepts those, so they now use
   values Pi refuses too.
3. **Draft 2020-12 always.** pi-ai compiles tool schemas without a draft
   option, so a `$schema` naming draft 7 does not make a `$ref`'s siblings
   inert (the captured draft-7 case shows it).
4. **A new module, not `foreign_schema.py`.** The port is 1,300 lines;
   added to the foreign validator it would reach the god-file limit. It
   reuses `_Validator`'s keyword checks through `_PiValidator` (draft,
   `multipleOf`, unresolved local references), so the check and the
   explanation cannot disagree about a keyword pipy enforces.
5. **Limits stay the native keyword set's** (`unevaluated*`,
   `$dynamicRef`, nested-`$id` and remote references, unchecked formats,
   Python `re`, code-point lengths); none occurs in a pinned tool case.
6. **Execution does not validate again.** The `execute` phase runs the
   committed intent arguments through `CommittedExecutor`, which skips the
   ordinary executor's check: Pi's `run` executes what `validate` returned,
   and a second check by other rules refused or changed values the `call`
   phase had accepted (review round 1).

**DE45c-R4 (P25, U45, U47): landed on branch evidence (2026-12-11).** The
tool task's abort handler (`abort_tool_task`) settles a call without a
receipt as Pi's tool `abort` handler does: `tool_unavailable` for an
unoffered call, `aborted` for an abort that is not a restart, else
`interrupted` (it may have run) or `abandoned`, built from what the call
reported (`fromSlot`), through `afterTool` unless the attempt is the last
the restart limit allows (`restarts < limit - 1`). A model-issued call
appends its result entry itself; the generation's abort keeps it and writes
results only for calls never started. `test_de45c_abort_hooks.py` aborts a
call before and while it runs, a caller while its nested call runs and an
attempt at the restart limit on Memory and SQLite (reread after reopen), and shows
that a `pi.generation` extension's `beforeProviderRequest` is not asked for
a compaction's summarizer request (U47: Pi's compaction task runs only
`beforeCompact`). Decided by the worker:

1. **Pi's codes and text for model-issued calls too.** An aborted
   model-issued call that may have run now reads `Tool <name> was aborted`
   with the output it reported, as in Pi, instead of native's generation
   text `Tool execution interrupted; result is uncertain.`; the outcome
   keeps `reason: "interrupted"` as before. Nested calls already used
   Pi's codes (DE25d).
2. **A receipt still wins.** A call whose receipt committed before the
   abort mark (its own result passed `afterTool` then) settles with it, as
   before: the receipt is native's first winner, where Pi's settling
   commit has already ended the task.
3. **Nested calls a caller ends in its own commit stay without hooks**
   (declared difference): `end_nested` ends the calls a settling or
   restarted caller leaves in the caller's commit (DE24c), where no hook
   can run; Pi aborts them through their abort handler. Running hooks
   there would need a phase before the caller's settling commit.
4. **The tool's output limits bound the result** after the hooks, as Pi's
   `afterHarnessResult` bounds it with `toolForLimits` (review round 1):
   the abort handler is bound to the tool task's registry for that. The
   agent resolves the tool also at the last attempt, a nested result is
   bounded too, and Pi's limits report their cut before any slot exists
   (review round 2). The last attempt checks no hook, since none runs, and
   a nested result reports no cut of the output it discards (round 3).
5. **The generation's results for calls without a task result stay**
   for stored rounds of an older pipy and for calls never started (Pi
   writes those without hooks too).

### DE45c-R5 — inner SDK retries and extension-tool usage (P18, P19)

**Status: repaired (2026-12-11).** The two limits DE45c-R2 left. The
receipt marks DE45c-R5 `repaired` with its four commits and evidence, P18
`holds-with-declared-differences` and P19 `holds`, and its wire compare list
names no gap; `coverage.json` keeps the rows `OPEN` until DE45h.

- **Inner SDK retries (P18).** Pi freezes `settings.stream` in the
  `request` checkpoint and pi-ai's adapters retry the request inside one
  attempt (`retryProviderRequest`). Native's prepared provider settings now
  carry `stream` (`max_retries`, `max_retry_delay_ms`, only when set) from
  the phase settings of a generation that reads an agent, and from the
  compaction task's settings; the durable transport
  (`generation_transport.execute_provider`) sends a failure with status
  408, 409, 429 or 5xx, or a network failure without a status, again up to
  `max_retries` times before the response opened, with pi-ai's waits and an
  abort ending the wait. `test_de45c_r5_inner_retries.py` runs it on
  Memory, SQLite and reopened SQLite: two retries inside one stored
  attempt, `(1 + stream.maxRetries)(1 + retry.maxRetries)` calls for a
  request that always fails, the statuses pi-ai retries, the options frozen
  while the host lowers them, a compaction request, the waits, a streamed
  failure and an abort; `tests/test_native_inner_retry_response_opened.py`
  shows the Responses and JSON transports marking a failure after the
  response opened.
- **Extension-tool usage (P19).** `ToolResult.usage` (an
  `AgentMessageUsage`, Pi `AgentToolResult.usage`) reaches the execution
  result through the extension tool port, so the DE45c-R2 settlement stores
  and charges it; `test_de45c_r5_extension_tool_usage.py` runs an extension
  tool through the durable tool task on Memory, SQLite and reopened SQLite.
  The ordinary loop's `tool_result` handlers see `ToolResultEvent.usage`
  and replace it with `ToolResultTransform.usage` (Pi
  `ToolResultEventResult.usage`; `tests/test_native_extension_tool_usage.py`).

Decided by the worker:

1. **Freeze only what a native transport applies.** Pi freezes the whole
   `ConversationStreamOptions`; native has no transport for `timeoutMs`,
   `headers`, `metadata`, `cacheRetention` or `transport` from these
   settings, so freezing them would only store values nothing reads. The
   entry is absent when neither applied field is set, so every request
   prepared without it keeps its bytes and earlier checkpoints decode
   unchanged.
2. **A value pi-ai would not read keeps the default.** `maxRetries` must be
   a non-negative safe integer and `maxRetryDelayMs` a non-negative safe
   integer or finite float, values the checkpoint codec stores; anything
   else is not frozen (no retries, a 60-second limit). pi-ai would loop on
   a fraction or `NaN`, which a durable task must not.
3. **pi-ai's retry policy, not the agent-level classifier.** The inner
   retries follow `retryProviderRequest`'s status rule; a body label
   (`provider_error_class`) does not decide here, as in pi-ai, where a 429
   with a usage-limit body is sent again inside the attempt and only the
   agent-level retry refuses it. A failure after the response opened is
   never sent again, because pi-ai retries only until the response arrives:
   the Responses stream and the shared JSON client mark such a failure
   (`provider_response_opened`), and one that received content (deltas,
   blocks, tool calls, a Responses event) counts too.
4. **Only the families pi-ai retries.** OpenAI completions (Cloudflare
   Workers AI chat goes through it in pi-ai), Responses, Azure, Anthropic,
   Google and Vertex. Mistral, Bedrock and the faux provider take no
   `maxRetries` in pi-ai, so one call per attempt is Pi's behaviour.
5. **Declared differences.** Codex keeps one call per attempt: pi-ai's
   Codex adapter has its own loop (its own status and body classifier, a
   1-second base, the WebSocket path), a policy of its own beyond this
   slice. The native adapters keep no `retry-after`, `retry-after-ms` or
   `x-should-retry` header, so the waits follow the exponential schedule
   and `maxRetryDelayMs` bounds only a wait an adapter reports; reading the
   headers would change seven adapters' error metadata. A stored retry
   resends the frozen request with its options (native's frozen request);
   Pi prepares the retry again. A host `DeferredProvider` owns its
   transport.
6. **The ordinary routes keep their mapping.** The print, JSON and TUI
   routes set no `stream` options and keep DE45c-R2's mapping of
   `retry.provider.maxRetries` onto stored attempts, which makes the same
   number of calls; moving them to inner retries would change what their
   session files store.
7. **The public extension façade is unchanged.** Extensions build usage
   from `pipy_harness.native.agent` (`AgentMessageUsage`,
   `AgentUsageCost`); `pipy_harness.extensions` keeps its guarded 122 names.
8. **A usage of another kind.** A tool result whose `usage` is not an
   `AgentMessageUsage`, or has a counter above `2**53 - 1` (Pi's
   `Number.MAX_SAFE_INTEGER`; beyond it integers are no longer guaranteed
   exact and the checkpoint codec may refuse them) or a cost component above `2**53`
   dollars (pipy's reported-cost bound), becomes the error `extension tool
   error: invalid result usage`, as invalid blocks do; a `tool_result`
   transform with one changes nothing, as a field of the wrong kind does.
   A sum in `pi.usage` stops at `2**53 - 1` per counter and at the largest
   finite float per cost component (an `afterTool` hook may report any
   finite cost), so results that each fit never fault the settlement; Pi's
   sum is no longer exact there either.
9. **The response-opened marker.** Telling a broken stream from a failed
   request needs the phase, which only the transport knows; the Responses
   stream and the shared JSON client add `provider_response_opened: true`
   to a transport failure after the headers arrived (a metadata key the
   session projection does not keep), rather than a new result field.

## DE45d — environment, tool, search, code mode, view and telemetry receipt

**Status: landed on branch evidence (2026-12-12).** The receipt
`tests/fixtures/durable/de45d-receipt-v1.json` audits P27, P28 and P33–P40
on base `6548526f` (main `49a6e94c`, the DE44n merge and DE38c2) plus this
change. DE45h records the integrated SHA. `tests/durable/test_de45d_receipt.py`
binds the receipt to the DE45a worksheet the way the DE45c test does:

- each row appears once, and its checklist modules and bridge rows are named;
- every named test exists, and every claimed backend is visible;
- the pinned case digests equal the worksheet's;
- every phase is bound through Git to the manifest it attested on the base revision.

It also enforces three rules:

- a row `fails` exactly when it names a limit with an owner;
- every preregistered `wasi-journal` cut point names its tests;
- every privacy inspection, and every sentinel/target pair, names its tests and what they observed.

See the [reproduction](../durable-reference.md#de45d-audit-receipt).

**Pi side.** The Pi side ran on the clean base tree, on Node 26.13.0 (the
official tarball, SHA-256 as in DE40e) and npm 11.20.0:

- a fresh acceptance and reference;
- the `env-conformance-v1` trace compare (`TRACE EQUAL`);
- nine phases, each `PASS`: `completed-projection-b-v1`,
  `retained-tool-reporting-v1`, `env-line-scan-v1`, `env-conformance-suite-v1`,
  `coding-tools-v1`, `tool-search-v1`, `codemode-output-v1`,
  `codemode-models-v1` and `telemetry-v1`;
- `durable_parity_inventory.py check --pi-source` (`OK`).

The completed and reporting runs also attest in fresh processes.

**Native side.** The native side ran the receipt's 78 modules once. No
behaviour finding came up and no product code changed.

| ID | Verdict | Pi phases and traces | Left to |
| --- | --- | --- | --- |
| **P27** | holds, declared differences | — (ported Pi cases, deferred-progress capture) | U58 cost: DE45g; fresh-process reopen of partial kills: closed by DE45e2 |
| **P28** | holds, declared differences | completed projection | 4/16 MiB publication cells: DE45g |
| **P33** | holds, declared differences | env conformance, env line scan, `env-conformance-v1` | — |
| **P34** | holds, declared differences | coding tools | — |
| **P35** | holds, declared differences | tool search | — |
| **P36** | holds, declared differences | — (native journal and replay fixtures) | 100/1,000 deliveries after a killed guest: DE45g |
| **P37** | holds, declared differences | — (ported Pi cases) | — |
| **P38** | holds, declared differences | codemode output | — |
| **P39** | holds, declared differences | codemode models | — |
| **P40** | holds, declared differences | telemetry, retained reporting | — |

**WASI journal cuts.** `tests/durable/test_de45d_wasi_journal_cuts.py` runs
the preregistered `wasi-journal` points on SQLite with the real pinned Python
WASI guest. It follows the process protocol: a child signals the cut and
blocks, the parent sends SIGKILL, and `echo.runs` counts tool runs outside the
store. The test then:

1. has two fresh readers read the cut state, which must agree;
2. has a fresh writer recover;
3. has a fresh reader reopen what that writer stored.

The points are:

| Point | Where the child is killed |
| --- | --- |
| issue | after the first key's admission |
| delivery | after the first result's journal commit |
| ack | after the delivery, before the count commit (a lost ack) |
| release | a lost ack, then the rerun at its first launch after the gate released it |
| successful store/result | after the stored outcome |

Every recovery equals an uninterrupted run in tasks, keys, entries, usage
(each message's and the usage ledger's totals and settlement links), display
keys (the code mode result's call list) and the result, and runs each tool
once. It keeps every entry, every settled task and every settlement
committed before the cut unchanged under its id, and settles each assistant
entry once. The writer records Pi's `pi.durable.replay` event with the tool's name for a
journaled result it reattaches. This is Pi's codemode journal telemetry case:
`telemetry-v1.expected.json` pins Pi's trace for it, and the paired comparison
excludes it because it has no native step; with the event removed, the three
replaying points fail.

A writer whose model would now send other code still finishes the committed
script, because the code is the committed call's argument. Changed inputs
after a kill are therefore the module-version, fingerprint and historical
mismatch refusals the receipt names as related tests.

Nested tool calls run in turn, so a reordered completion needs a global: a
held tool call issued first is journaled after a later `search_tools`
global. Killed once both are journaled, a fresh writer delivers id 2, then
id 1, in recorded journal order, runs no tool again and stores the
uninterrupted outcome.

**Privacy sentinels.** `tests/durable/test_de45d_privacy_sentinels.py`
plants three synthetic strings:

- `de45d-secret-sentinel` as the provider credential;
- `de45d-prompt-sentinel` as the user input;
- `de45d-output-sentinel` as the model's and a tool's output.

They run on two routes: a headless CLI run with a failing extension section
(one report), and a product turn whose tool returns the output beside an
image and whose failing prompt section raises an error carrying all three.
The results:

- **Store files.** The database, WAL, shared-memory file and lock are 0600
  in a 0700 directory. They are scanned while the store is open, with its
  WAL present, and again after close. No byte of them holds the credential,
  in raw, hex (the canonical string form) or base64 form. The prompt and output are
  there, which is the scan's positive control.
- **Image.** The image stays inside the store; no other file holds its
  payload in any stored form, while the session is open or after close.
- **Reports.** No report line holds a sentinel. The in-process report
  callback receives the error object itself, as Pi's `onReport` does.
- **Other files.** No file under the isolated home, state (the root of the
  workflow archive), config or workspace holds one.
- **Spill files.** A shell spill file lives in a fresh 0700 directory and is
  writable by its owner only.
- **Committed artifacts.** No committed receipt, manifest, inventory,
  coverage or baseline file holds any sentinel a durable test plants.

Telemetry (DE39's `test_no_sentinel_reaches_telemetry`), report lines and
staging are named from earlier slices.

Decisions taken in DE45d:

1. **Verdicts.** A row holds, holds with declared differences, or fails with
   a named limit and owner. No row fails. Budget cells and the
   fresh-process protocol of other cut families are listed as deferred to
   DE45g and DE45e, as in DE45b and DE45c.
2. **The codemode journal telemetry case is observed outside the paired
   `telemetry-v1` comparison.** Pi's trace stays pinned in
   `telemetry-v1.expected.json`; the paired comparison excludes the case
   because it needs the real guest and a process cut,
   which the telemetry driver's in-process native steps do not have. The
   case stays declared there, with its reason now pointing to the cut test,
   which observes the same thing: `pi.durable.replay {"tool.name": ...}`
   and one tool run.
3. **Two `codemode-describe.test.ts` cases are ported** in
   `tests/durable/test_de45d_codemode_describe.py`. They are the stable
   description and the section in the system prompt; DE34c had ported only
   the section function.
4. **No `constrainedSampling` grammar.** Pi's code mode declaration carries
   a grammar of its JavaScript source. The Python guest has none, so native
   declares no grammar (P35 difference).
5. **The privacy scan reads encodings.** Canonical strings are stored as
   hex of their UTF-8 bytes, so a raw byte scan alone would miss a stored
   value. The scan checks raw, hex and base64, and proves itself on the
   prompt and output.
6. **Evidence artifacts are scanned statically.** The comparison outputs
   are not committed. The committed receipts, manifests, inventory, coverage
   and baselines are the evidence a later reader sees.
7. **`coverage.json` is unchanged.** P rows stay `OPEN` until DE45h.

## Process, wire and privacy evidence (b–e)

Use a paused child signalling the exact cut and blocking until SIGKILL.
Use independent effects counters and fresh writer/reader processes. In each
case perform the first recovery and a second reopen; compare identities,
sequences, settled outcomes, usage, display keys and counts.

| Cut family | Observation required |
| --- | --- |
| Before admission commits | Zero accepted input, run, conversation writes and effects; a resend is a first admission. |
| After queued admission (busy steer/follow-up) | The same queued submission and request key; a resend with the same request ID returns it; later placement into a run or withdrawal happens exactly once. |
| After run admission: committed intent, external effect, saved receipt, commit before client ack | A stored prefix and one result owned by the original run; a resend deduplicates to it; no success invented for an unsafe uncertain effect. Report paid uncertainty before receipt. |
| Partial/flush, retry deadline, poll/cancel, abort mark, owner/child end, boundary/fork | Stored partial only survives a kill, wake resumes at its deadline, no post-mark run write, final queue selection and child outcome once. Recheck clean-close differences. |
| WASI issue/delivery/ack/release, successful store/result | With DE36–38, reorder nested completions, lose an ack, change code/inputs and compare divergence with successful catch-up. No new effect before the historical gate; one store/result. |
| Portable JSONL sidecars/marker/unlink; failed read, commit and close | Truncated unconfirmed tail versus confirmed corruption, stored prefix on lost ack, refusal and actual lease release. Compare to Memory and SQLite and document filesystem durability assumptions. |
| Native route, first seed, reverse export, ordinary cross-mode handover | Run the [DE44 cuts](2026-12-09-durable-de44-slices.md) on both sides of selection and refusal. Check metadata-only inspection and viewer beside the writer; no archive copy or second writer. |

Bind the offline wire inventory to `provider_checkpoint.FAMILIES` on the
audited SHA (completions, Responses, Azure, Anthropic, Google, Vertex,
Mistral, Cloudflare, Bedrock, Codex and fake on this base). Compare changed
and matching targets, headers reconstructed from auth, signed blocks,
provider-reported costs, retry limits, overflow, cache/session identity
and capability refusals. One supported live path must exercise
start/stream/kill/reopen/tool/retry/cancel. Missing credentials for others
are recorded per family. Preserve only redacted metadata and uncertainty,
including actual attempt counts. Inspect DB/WAL, attachments, spill and
staging permissions; check planted secret/prompt/output sentinels are absent
from reports, telemetry, workflow events and evidence artifacts.

## DE45e — ordinary entry points under the released default

**Status: landed on branch evidence (2026-12-13).** Tested revision: base
`63b174a0` (main, the DE44h integration: the variable absent selects the
durable policy) plus this change, which adds tests and repairs one parity
script; no product code changed. DE45h records the integrated SHA.

**Driver.** Every step runs the DE44 rehearsal driver
(`tests/durable/test_adoption_rehearsal.py`): each ordinary entry point is a
child process (`sys.executable -I`) with a fresh environment in which
`PIPY_DURABLE_DEFAULT` is absent, a private HOME, config, sessions root and
lock directory, the configured extension (`greet`) and MCP server (`srv`)
and the recording fixture wire. A prompt that offers tools runs one
built-in, one extension and one MCP tool call before its answer; a held
prompt blocks at its answer request until SIGKILL. The new
`tests/durable/test_default_entry_point_audit.py` adds two driver arms (a
new ordinary SDK session, and the fixture wire as the legacy executor's
transport so `0` runs against the same wire).

Commands (studio, macOS, Python 3.15.3, `PIPY_TEST_WORKERS=2`):

- `uv run pytest -q -p no:cacheprovider -n 2 tests/durable/test_adoption_rehearsal.py tests/durable/test_durable_default_switch.py tests/durable/test_session_selection.py`
  (through `heavy-slot`): 131 passed (12 + 14 + 105; the rehearsal's
  fresh and migrated cases with the variable set and absent, the selector
  matrix under `0`, `1` and absent).
- `uv run pytest -q -p no:cacheprovider -n 4 tests/durable/test_default_entry_point_audit.py`:
  16 passed, five consecutive runs. With `RELEASED_DURABLE_DEFAULT` set
  back to `False` the first 15 failed (negative control; the backup case
  came with review round 1).
- `uv run python scripts/parity_checks/session_tree_conformance.py --json`:
  23 of 23 checks pass after the repair below.

| Obligation | Evidence (absent unless named) | Verdict |
| --- | --- | --- |
| Ordinary entry points create durable sessions | Editor (PTY), line mode (`--input-runtime plain`), `-p`, `--mode json`, `--mode rpc` each create one owner-only SQLite store in the workspace bucket and no JSONL file; the SDK opens a store exactly (`open_product_session`) and a new SDK session is Memory | holds |
| Cross-cutting SIGKILL table | `test_each_entry_point_killed_mid_run_resumes_once_on_the_next_writer[editor,line,print,json,rpc,sdk]`: killed with K's answer request in flight after its tool round; the next writer (`-p -c`, a fresh process) resends the cut request once and runs no tool again (`greet` and `echo` counted outside the store), then answers N; a fresh `--mode rpc --session` reopen sends nothing, and it, its `get_tree` and the viewer read every prompt and answer once, 3 tool results per run. The rehearsal adds the TUI and RPC kills handed across modes and JSON recovery mid-recovery under `0` | holds |
| Single writer | While each entry point holds its run, a second start (`-p -c`) refuses `busy` before any admission (status 1, nothing sent); the rehearsal also refuses a competing RPC writer, and the read-only viewer beside the writer sees the same messages, queue and durable keys and refuses a prompt (`read_only`) | holds |
| Repeat open | `-c` (latest), `--session <id>` (RPC reopen), the SDK's exact path and the TUI's `-c` reopen the one store; keys are stable across processes (rehearsal) | holds |
| `--no-session` | Every entry point answers once on Memory: no store, no JSONL file | holds |
| Rollback (`0`) | A store the default created opens durably under `0` (`-c` picks it); a new session under `0` is a JSONL tree on the legacy executor and `-c` continues it there (the tree's branch keeps both turns); with the variable absent again the JSONL latest refuses `legacy_choice_required` before any write or request; the store reopens exactly | holds |
| Output against the legacy route | `-p` and `--mode json` over the same wire and catalog model under the default and under `0`: same exit status, same stdout (`-p`), the same `--mode json` event sequence (types, roles, tool names, header first, `agent_settled` last) and runs, and the same provider requests, each message whole (system prompt, texts, tool calls with IDs and arguments, tool results; the private root's path normalised); the durable side writes a store, the legacy side a JSONL tree. Declared: the legacy run's `role: "system"` `message_start`/`message_end` pair is absent on the durable route (DE44e limit 5: no system message events) | holds, declared differences |
| Migration, reverse export, first seed, damaged route, deletion | Rehearsal migrated case (absent): `pipy durable migrate`, the SDK, RPC killed with B in flight, JSON recovery, print, the TUI painting the imported branch once, `migrate reverse`, the retained store refusing a writer; `test_session_selection` damaged-route cases under absent; deletion refuses a tree with a live writer (`test_legacy_writer_fence`); backup: `test_a_backup_of_a_closed_store_restores_its_history` copies a closed store as [session storage](../session-storage.md) documents, writes on, restores the copy and reopens exactly its history, which then continues | holds |

Findings:

- **DE45e-F1 (closed by [DE45e2](#de45e2-fresh-process-progress-and-ownership-cuts);
  owner was a DE45e2 follow-up slice, scheduled by the coordinator before DE45h).** The six DE45c `progress-and-ownership`
  cut points (partial/flush, retry deadline, poll/cancel, abort mark,
  owner/child end, boundary/fork; `de45c-receipt-v1.json`, `partial`) and
  P27's fresh-process reopen of partial kills still compare their
  recovery and second reopen in the test process. The SIGKILL table above
  gives the fresh writer and reader processes for a run killed with a
  request in flight on every ordinary entry point, but not for those six
  points, each of which needs its own deterministic hook in a child.
  Decision: not repaired here (six separate cut harnesses are beyond this
  audit's scope); the rows they belong to keep `partial` until then.
- **DE45e-F2 (repaired here).** `scripts/parity_checks/session_tree_conformance.py`
  failed 2 of 23 checks under `0` (`resume_picker_controls`,
  `resume_picker_product_rows_and_actions`), already on `771fc7e7` before
  DE44h, so not caused by the switch. Both were stale script fixtures: the
  script deleted sessions it still held open as writers, which the legacy
  writer fence now refuses (`test_delete_refuses_a_tree_open_in_this_process`),
  and compared the picker's result with a path although it returns the
  chosen row. The script now closes those writers before the deletion and
  compares the row's path.

Review round 1 (`gpt-6.2-sol` high, Codex, from `63b174a0`): 3 Warnings,
all accepted and repaired. Each one strengthened the evidence, and none
reported a product behaviour: the request comparison now covers whole
messages, the rollback checks the legacy tree's branch, and the backup
obligation has its restore check. With no behaviour finding there was no
further round.

Declared differences (not findings): the line-mode renderer shows the
user's prompt on stderr, as the ordinary REPL does, so the private
sentinel there is display, not a diagnostic; the rehearsal's
settings-and-resources cases run with the variable set only (the policy
value does not reach those paths; the selection under absent is the
selector matrix); a new SDK session without a tree is Memory under the
default (DE44c), so the SDK's SIGKILL row is on an existing store.

### DE45e2 — fresh-process progress-and-ownership cuts

**Status: landed on branch evidence (2026-12-13).** Base `91bf25ca` (main
`63b174a0` plus DE45e) plus this change, which adds tests and moves no
product code; DE45h records the integrated SHA. It closes DE45e-F1.

**Protocol.** `tests/durable/test_de45e2_progress_cuts.py` runs each point
in three processes. The cut is the existing child of the point's test,
killed with SIGKILL by a hook that blocks after the kill (or, for the abort
mark, killed by the parent while the child waits inside the COMMIT hook),
so no cut depends on timing. A fresh writer process (`sys.executable -I`,
`PIPY_DURABLE_DEFAULT` absent, private HOME and config directories) opens
the store and runs the point's recovery: the same function the in-process
test calls, extracted unchanged, with every assertion of the row's claim.
It reports the external effects it counted (requests, polls, cancels, tool
runs, abort dispatches) and, after closing, a projection of every task,
conversation and entry plus a SHA-256 digest of every logical SQLite table,
read-only before it opens the store for the projection and again after it
closed it. A fresh reader process does the same and must report the same
projection; both post-open digests must equal the writer's pre-open
baseline, so a change made by either projection open is seen. The parent then checks each point's
exactly-once counts. Six negative controls (a second request, a lost
partial, a write after the recovery, a stale task head, a changed table
digest, a change during the writer's projection open) fail the
comparison.

| Point (DE45c cell) | Cut child (existing) | Fresh writer observes | Verdict |
| --- | --- | --- | --- |
| partial/flush (P17, P27) | `test_deferred_progress` held or stored partial | only the stored partial is converted to an aborted entry; the retry resumes at its deadline and sends one request | holds |
| deferred window (P27) | `test_session_deferred_commits` held, before and after the deadline COMMIT | exactly the stored window, nothing held | holds |
| retry deadline (P18) | `test_de17_generation_sigkill` request, killed in transport and then before or after the charge COMMIT | the committed deadline (1100) is kept, a rolled-back charge is rescheduled once (1050); one more request; the partial converts once | holds |
| poll/cancel (P17) | the same, deferred poll | the same handle is polled once more, no new request, no cancel; recovered at the restart limit (equal to the stored count of 2), the task ends `restart_limit` and cancels the original handle once, with no poll or request | holds |
| abort mark (P10) | `test_owned_abort_cascade` before and after the mark COMMIT | the mark only after its COMMIT; nothing runs at open; one resume drains leaf, child and parent once each, no work phase | holds |
| owner/child end (P32) | `test_subagent_tool` in the child's request, in a safe and an unsafe tool; `test_subagent_background` in the child's answer and in the report | the child's request is retried once, a safe tool reruns once and an unsafe one never, the parent answers once; one report | holds |
| boundary/fork (P31) | `test_fork_context` (a fork with its first input) and `test_product_forks` (a product fork) before and after the fork COMMIT | the session fork and its first input are both stored or both absent; the product fork is whole or absent and the next prompt sends one request | holds |

Commands (studio, macOS, Python 3.15.3, `PIPY_TEST_WORKERS=2`):
`uv run pytest -q -p no:cacheprovider -n 4 tests/durable/test_de45e2_progress_cuts.py`:
23 passed (21 cuts, the coverage check and the negative controls), five
consecutive runs; the eight in-process kill tests whose recovery moved
into functions still pass (20 cases), and the restart-limit cancel also
runs in process.

Decisions:

1. **Reuse the recovery, do not restate it.** Each point's in-process
   recovery became a module function its own test still calls; the fresh
   writer process imports and runs it, so the fresh-process claim is the
   reviewed one and the two cannot drift.
2. **The reader is the storage, not a scheduler.** As in DE45c's effect
   cuts, the second reopen opens the store without dispatch and compares
   the full projection, including raw table digests, with the writer's.
3. **SQLite only.** The family's kill backends are SQLite; Memory keeps its
   state in the process and takes no part in a SIGKILL recovery.
4. **The default is absent in every child.** The cut children that inherit
   the environment run with the variable removed; the writer and reader
   children assert its absence. These task-level paths do not read it.

The DE45c receipt marks the six cells complete and names the new test; the
P10, P17, P18, P27, P31 and P32 rows name the module as evidence, and the
DE45d P27 deferred item is now a check.

Review (`gpt-6.2-sol` high, Codex). Round 1 (from `91bf25ca`): 2 Warnings
and 1 Suggestion, all accepted. The writer took its baseline only after its
own write-capable projection open, so a change made by that open passed
the comparison; both projections now read the table digests before and
after their open. The poll cut did not count cancels; every recovery now
asserts none, and the new restart-limit case shows the one cancel of the
original handle in a fresh process. The P31 check credits fork-with-input
atomicity to the session case only. Round 2 (repair delta): 1 Warning,
accepted and repaired without another round (test evidence, no product
behaviour): the killed owners now log any cancel, and the restart-limit
recovery checks their exact effects first. No product code changed.

## DE45f — measure group commit and decide D1

**Status: D1 is retained ([DE45q](#de45q-quiet-window-measurements-on-atlas),
atlas, 2026-12-14: no workload qualifies; [DE45q6](#de45q6-night-quiet-window-on-atlas),
2026-12-17: DE45g's budgets pass).** Both decisive workloads (local SQLite, 32
conversations, no injected delay) were measured on their first quiet
sample with a valid control: the median gain of grouped Pi over its
serial control is 8.1% (one tool) and 6.4% (three tools), no pair reaches
25%, and pipy waits for the storage line while its holder is in storage
for 0.055% and 0.033% of run time. No workload qualifies, so D1 is not
replaced and no group-commit slice is due; the aggregate's verdict is
`retain-d1-if-budgets-pass`, and the retention completed when DE45g's budgets passed (DE45g-F5, closed by
[DE45q2](#de45q2-quiet-window-measurements-after-de45g5), and the two
16 MiB cells, passed by DE45q6; none a storage-line cost). 47 of the 80
cells are measured (four more by DE45q2, eleven 8-conversation cells by
DE45q6 and 17 cells by [DE45q7](#de45q7-second-night-quiet-window-on-atlas),
none qualifying); the other 33 (most 20 ms cells at 32 conversations and
the larger 64- and 128-conversation cells) stay `pending-quiet`. Before that, the
quiet window of the night of 2026-12-13/14 on atlas opened no start: after
the batch gate ended (about 21:35 UTC) the 1-minute load never fell to
0.9 before the last start time (04:20 UTC; the runner paused for a few
minutes three times while review repairs changed the probe sources); a
scheduled host job held one core at 100% from about 23:15 UTC (lowest
1-minute load seen 0.99, at about 23:14 UTC). No DE45f cell and no DE45a2
sample was taken. The 33 pending cells need later quiet windows of
several hours (DE45q decision 2); they report slow storage and cannot
change the decision.
[Reproduction](../durable-reference.md#group-commit-comparison-and-d1-de45f)
· raw samples `tests/fixtures/durable/group-commit-d1-v1.samples.jsonl` ·
result `tests/fixtures/durable/group-commit-d1-v1.json`

Decisions taken in DE45f:

1. **Pi side.** No conc probe file exists at the pin (§9 is a design), so
   `scripts/durable_reference/group_commit_probe.mts` builds it on the
   pinned source: one Harness, Pi's faux provider (16-character chunks),
   N conversations created with `createConversation` before the timed
   phase, each submitting one input at once, and a Storage proxy that
   sleeps the delay before every promise-returning Storage call except
   `close` and records each call's batch count. It runs in a private
   snapshot (`git archive` of `f9a26365`, tree checked, `npm ci --offline`
   from the local npm cache: no network install) on the host's Node 26.15.0;
   the reference chain's 26.13.0 is not on atlas and the probe uses no
   runtime-pinned output (recorded per sample). `snapshot` keeps the
   archived bytes of every file of the pinned tree (paths equal to the
   tree's, bytes equal to the pinned blobs except where the pin itself
   declares `eol=crlf`, its two Windows scripts; system, global and
   repository-local attributes are refused), and every `measure` checks
   both snapshots against them, outside `node_modules`.
2. **Serial-admission control.** The control is the same snapshot with
   `const MAX_OUTSTANDING = 1;` in `session/session.ts`, nothing else
   (`snapshot` and every `measure` check the one-line difference). Pi's
   line then admits a job only after the previous job's outcome is
   delivered, which for a writing job is after its commit is stored and
   published: D1's schedule. It gates operation submissions on the line,
   never whole runs, and adds no delay. The control is valid for a cell
   only when its batch histogram is all ones and its completed runs and
   tool results equal the oracle's. Trial runs on a loaded host
   (not recorded) showed both: one-batch calls throughout, the same
   interactions, and fewer commits per run than the oracle (deferred
   progress coalesces differently), which the result reports per engine.
3. **pipy side.** pipy's ordinary product binds one conversation per
   Session, so `scripts/durable_group_commit_native.py` drives the same
   interaction at the kernel level the product uses: one Session, one
   TaskScheduler, the ordinary generation and tool tasks, N ownerless
   conversations, each admitting its input entry and generation task in
   one commit, and the provider fake of `test_deferred_progress.py`
   streaming the same answer. Storage is unmodified (SQLite
   `durability="normal"`: WAL and `synchronous` NORMAL like Pi's; the
   product default is `full`). Delays wrap the same storage calls (commits
   and reads).
4. **pipy's storage-line wait.** The probe records, for every Session line
   ticket in the timed phase, its queue entry and grant and the run whose
   job it is (a context variable set around each scheduler invocation and
   in each admitting thread; a reservation pass's tickets go to the run it
   selects; a ticket is looked up by id only until its grant, so neither a
   reused id nor retained tickets distort the timings or the RSS). Per run, the waits are merged (parallel tool
   jobs waiting at once count once) and intersected with the union of
   storage-call intervals: the time that run waited for the line while the
   holder was in storage, the part group commit would remove. The decisive
   fraction is the sum over runs divided by the sum of run latencies; the
   whole line wait is reported beside it.
5. **Sample rules.** One cell sample is one warm-up run and five measured
   runs per engine, alternating (k odd: grouped, serial, pipy; k even:
   reversed), each a fresh process and private store, inside one
   `heavy-slot --exclusive` slot. DE45a2's rules apply per cell sample
   (load above 2 before or after: noisy; another heavy-slot command or an
   unproven slot: overlapped; a failed run: does not count), plus the
   start rule: the slot checks the 1-minute load again and leaves without a
   sample above 0.9. A cell is decided on its first quiet sample (the
   second when the repeat rule applies); a cell with none is
   `pending-quiet`. The start rule reads the load recorded right before the
   first child. A sample counts only with exactly one warm-up and five
   measured runs per engine; a decisive set (the first one before any
   repeat, too) whose control is not one batch
   per call with the oracle's completed runs and tool results is
   `invalid-control`, an open measurement. The workload digest covers the
   frozen counts and both probe sources.
6. **Order.** The two decisive cells (local SQLite, no injected delay, 32
   conversations) run first, then the grid by conversation count and
   delay, so an interrupted window leaves the most decisive cells
   measured.
7. **Correctness first.** Every run asserts that each interaction
   completed with one tool result per call and the streamed answer, that
   the received seqs are strictly increasing (separate sequences), that a
   run's last entry was stored before its wait ended (causal publication)
   and, on SQLite, that the reopened file holds every measured entry as the
   same full record at the same commit seq, each at most the seq its run
   had received when its wait ended (stored prefix).
   `tests/durable/test_de45f_inflight_d1.py` rechecks the bridge under D1
   on Memory and SQLite with a storage call held open: a job cancelled
   while queued behind it never starts and stores nothing (cancellation is
   checked at job start); a failing host observer is contained and the
   queued job still stores; a failing internal listener fails the Session,
   the queued job gets `SessionFailed` and the stored prefix is the first
   commit; close during the held call refuses new jobs and stores and
   publishes exactly the commits that resolved. The bridge's own cases
   stay with DE16 and ran again here:
   `test_conversation_handles.py::test_held_mark_fences_a_queued_handle_submit`
   (U14: an invocation-bound submit queued behind the held abort mark is
   rejected at grant, nothing reaches the destination) and
   `test_session_batch_writer.py::test_close_drains_admitted_commit_and_joins_running_callback`
   (U17: close drains the admitted commit and joins the running callback).
8. **What the result cannot show.** Pi's gates per run and fence delay
   are internal to the unmodified Session; measuring them would modify
   the oracle, so the result reports storage calls, batches and storage
   time instead and leaves gates and fence delay unmeasured for Pi. pipy
   has no gates (D1); its line tickets per run stand in for them.
9. **Budgets.** The rule's "if g's budgets pass" is DE45g's: when no
   workload qualifies, the result says `retain-d1-if-budgets-pass`, and
   DE45g's budgets complete the decision.

**Review (Codex `gpt-6.2-sol`, high).** Round 1 (ISSUES, 8) found ticket
records lost to reused ids, reservation waits left unattributed, decisions
on incomplete sets or invalid controls, unverified snapshots, a start load
checked too late, a retain verdict without DE45g, a stored-prefix check by
conversation count only and U14/U17 left to the Session-level cases; all
were repaired (U14/U17 by naming and running DE16's own cases). Round 2
(ISSUES, 5: an invalid first control could trigger a deciding repeat, the
start reading, archive attributes, record-level reopen comparison, retained
tickets) was repaired with a regression test for the repeat. Round 3
(ISSUES, 4) was repaired without another round: its two Criticals are
cases that do not occur here (replacement refs, of which the pinned
checkout has none, and two load readings milliseconds apart), its two
Warnings strict record equality and correctness reads outside the timed
workload.

Use the pinned conc probe design in
[Pi group commit §9](https://github.com/earendil-works/pi/blob/f9a26365568127461c47a07a37dcb42c140a3ac5/packages/durable/docs/group-commit.md).
Run two fixed faux workloads, each ending in a streamed response: one
interaction with one tool, and one with three parallel tools (DE45a decision
7). Run each on 1, 8, 32, 64 and 128 independent conversations in a
**single Session**. Exercise 0, 1, 4 and 20 ms **per storage call** on
Memory and local SQLite. Keep WAL/sync and transaction work equal. Report
cold setup separately from warm steady state. Compare (i) unmodified pinned
Pi, (ii) the same Pi fixture with each independent Session job admitted
only after the previous commit publishes (serial admission control, validate
one batch/call), and (iii) unmodified pipy D1. Gate operation submissions,
never serialize whole runs or add a delay to every batch within a call.
Keep Pi's unmodified results as the oracle. Publish the exact control
driver and batch histogram; if the control cannot reproduce D1's schedule
and useful work, its attribution is invalid.

Use the same number of completed interactions and bytes in each paired
cell, separate private stores, one warm-up and five measured runs in
alternating engine order. Run exclusively; record machine/OS, Python,
Node, SQLite, durability settings and timer implementation. Report median
runs/s and commits/s, p50/p95 end-to-end run latency, batch size histogram,
storage calls, gates/waits per run, publication/fence delay, CPU and peak
RSS. Include raw repetitions, dispersion and stalled/failed runs. Assert
separate sequences, causal publication, stored-prefix recovery and identical
tool/result counts first. Recheck abort, observer failure and close during
in-flight storage from the bridge under D1. Measure the reduction in
storage round trips and the fraction of total time spent inside storage.

**Decision rule, fixed before running.** The deployment case is local
SQLite at its measured native latency, recorded separately from injected
delay. *Gain* is a throughput ratio: for repeat k, g_k = (completed
runs/s of grouped Pi) / (runs/s of its serial control) − 1, pairing the
two engines' k-th measured runs; latency metrics are reported, not
decisive. Apply the rule to the one-tool and the parallel-tool workload
separately, each in local SQLite at 32 conversations. A workload
*qualifies* when the median of g_1..g_5 is at least 25%, g_k ≥ 25% in at
least four of the five pairs, and pipy spends at least 25% of elapsed run
time waiting for the serialized storage line in that workload (use
critical-path intervals, avoid counting overlapping waits twice). A
workload whose median reaches 25% but with three or fewer qualifying
pairs repeats one full set of five pairs; both sets are retained and the
second decides for that workload alone. Decision: if g's budgets pass and
no workload qualifies, retain D1 with the measured reason. If any one
workload qualifies, D1 is replaced: require a separate group-commit
design/implementation, including U13–17, and rerun f/g and the crash
suite before h. A pipy storage wait below 25% means that workload does
not qualify, whatever Pi's gain.
A failed budget always requires a scoped repair and rerun. A noisy or
incomplete comparison is an open measurement. Report the slow-storage
results even when the local case keeps D1. The bridge's historical ~30%
SQLite observation is neither the measurement nor a release target.

## DE45g — budgets and acceptance

**Status: the driver, the receipt and every cell that needs no same-host
baseline landed, measured on studio (macOS, arm64, M4 Max) on
2026-12-14 under a 1-minute load of about 3.7 to 16. The 16 relative
time/RSS cells are `pending-quiet`: atlas had no quiet window, and none
of them is measured on another host. Of the 20 count and ceiling cells 15
passed and 5 failed for real reasons (U19 idle on Memory and SQLite, U19
ended tasks, progress on Memory and SQLite; findings DE45g-F1 to F4
below); none is `retry-quiet`. [DE45g2](#de45g2-scheduler-repair-of-f1-and-f2)
closed F1 and F2 and revised the U18, U19 and fanout cells: 18 pass and
the two progress cells fail (F3, F4). [DE45g3](#de45g3-generation-repair-of-f3-and-f4)
closed F3, removed F4's SQLite term and revised the progress cells: both
are `retry-quiet` on the generation's CPU ratio (F4's remaining shared
term). [DE45g4](#de45g4-spill-and-nested-image-caps-and-the-f4-envelope)
drove the spill and nested-image caps (gap DE45g-G1, closed: every cap
holds) and closed F4 as an accepted limit with a documented service
envelope. [DE45q](#de45q-quiet-window-measurements-on-atlas) measured the
relative cells on atlas: 13 of 16 pass, `fanout-reopen/sqlite/32` fails
1.25x in both sets (finding DE45g-F5, open) and the two 16 MiB publication
cells are `pending-quiet`; on a quiet host `progress-linearity/sqlite`
passes and `progress-linearity/memory` fails F4's accepted CPU ratio.
[DE45q2](#de45q2-quiet-window-measurements-after-de45g5) measured DE45g5's
build: `fanout-reopen/sqlite/32` passes (21.0 ms against 19.6 ms, 1.07x)
and F5 is closed; the two 16 MiB cells stay `pending-quiet`.
[DE45q6](#de45q6-night-quiet-window-on-atlas) passed both 16 MiB cells
(Memory by its paired repeat, 1.24x; SQLite 1.12x) and the WASI 100 cell
(0.29x); the WASI 1,000 cell waits for its baseline (three of five quiet
samples since [DE45q7](#de45q7-second-night-quiet-window-on-atlas)). The receipt counts 38
passed, 1 failed (F4's accepted limit) and 1 `pending-quiet`. P43 stays
open.**
[Reproduction](../durable-reference.md#budgets-and-acceptance-de45g) ·
raw samples `tests/fixtures/durable/budget-acceptance-v1.samples.jsonl` ·
candidate samples of the relative cells
`tests/fixtures/durable/budget-acceptance-v1.candidate.samples.jsonl` · receipt `tests/fixtures/durable/budget-acceptance-v1.json`

Decisions taken in DE45g:

1. **One driver beside DE45a2's.** `scripts/durable_budget_acceptance.py`
   runs the count and ceiling cells and aggregates the receipt. The
   relative cells keep DE45a2's workloads, digests and sample rules: a
   candidate sample is `durable_budget_baselines.py measure` with
   `--build` naming the candidate and the candidate samples file, so a
   quiet window on atlas only runs `measure` and DE45g's `aggregate`.
   Candidate samples of another host than the baseline's are counted and
   never used, and only one candidate build decides: the build of the
   newest same-host sample (samples of other builds are counted, never
   pooled). A baseline whose recorded workload digest is not the cell's
   current digest counts as missing. The first five quiet samples decide
   (median p95 and peak RSS at most 1.25x the baseline); a failed set
   makes the cell `repeat-due` until a second full set of five, which
   decides, and both stay in the file.
2. **Cell kinds and statuses.** A count cell checks counts, reads,
   tokens, bytes and ratios within one run and is `passed` or `failed`. A
   ceiling cell (DE03d1, DE27f reads) passes under any load; one that
   fails only on time checks while the 1-minute load was above 2 is
   `retry-quiet`. The aggregate recomputes every check from the recorded
   raw values and the frozen limits; a failure of a count, or on a quiet
   host, stands, and a later pass does not hide it. A cell digest covers
   the cell's sizes, iterations and limits; the workload digest also
   covers the DE45a2 cell digests and the pending items. DE03d1's
   verifier stops at its first mismatch, so a run it stops only on a
   practical timing or write ceiling has not verified readback yet: that
   exit is a time failure (`retry-quiet` under load, failed on a quiet
   host), every other nonzero exit a count failure, and the recorded
   SQLite integrity check is a count check of its own. The aggregate
   recomputes every check from the recorded raw values, so a stricter
   check applies to the samples already in the file; a cell whose
   workload (what a sample runs or records) changes gets a new revision
   in its digest instead, and samples
   of the earlier digest stay in the file, marked `superseded` with a
   reason. A sample of the current digest can never be superseded, in
   the count and ceiling samples and in the relative candidate samples
   alike (DE45a2's own baseline file keeps its rules). A relative
   candidate sample counts only when it names its build (a non-empty
   commit, or a mapping of non-empty strings). DE03d1 needs both its
   clean and unclean results, and DE28f's recorded mounts must be the
   supported 16 of each kind.
3. **Builds.** A sample records the `src` tree it ran and the main commit
   the driver was written on (`103581bb`), never a worker commit. The
   samples of this slice ran on the unchanged `src` of `103581bb`.
4. **U18 accounting.** The warm run is DE45f's kernel interaction (one
   tool, then a streamed answer) after one warm-up run; every Storage read
   is attributed to the native call site that created the Session read
   (the `_Io` the transaction awaited) and classified by the storage
   method and the asking frame only. The cell passes when no read is
   unattributed or unclassified and the attributed and classified reads
   each equal the storage read total; the reads per run are
   recorded against Pi's zero and explained by class (finding F2).
5. **U19 visits** are Storage reads and rows (scanned items and point
   reads) of one task run plus one entry commit on a busy conversation
   amid 1, 100 and 1,000 idle ownerless conversations, 16 of them with a
   kept context, each compared with the same run amid none (so even a
   constant visit of one unrelated conversation fails). Retention expiry runs by the scheduler clock; after it
   and after close the cell checks kept and idle contexts, owned and
   running invocations, held documents and commit listeners. The ended
   task cache cell ends 256 tasks and compares the idle index (Pi's
   retention test) and the scheduler's record mirror.
6. **DE28f history reads** count Storage reads on the publishing thread
   during one publication with the supported 16 watchers of each kind,
   while only older history of the watched conversation grows from 1 to
   16 MiB; a paged scan afterwards must return every entry. The
   publication is relevant (an entry on the watched conversation and an
   update of its observed document); every completed projection must
   deliver a snapshot newer than its mount capture, every document and
   view observer must advance, and none may end before it is stopped. The
   timed publication starts after every mount has its first capture and
   spans the commit and the line barrier after it; its latency is
   recorded, not judged (DE45a2's publication cell is the latency
   measurement).
7. **Progress and output.** DE45a's preregistered workload: 1 KiB chunks
   of Pi's tool-output bench line with a numbered prefix, one warm-up and
   five measured runs, the median of the five 2x/1x ratios. Every run
   starts from an empty store (equal starting state for both sizes), and
   the producer CPU leaves out the audit's own byte counting (that
   thread's CPU while it encodes the stored writes). The native
   tool writer waits in real time (0.2 s period, 128 KiB/s), so instead of
   a fake clock each chunk waits for its own commit, with the writer's
   rate limit lifted in the sample process; the generation path uses a
   zero partial interval and a zero persistence window the same way. The
   tool path runs 1,000 and 2,000 chunks. The generation path cannot: an
   assistant message holds at most 262,144 characters, so it runs 100 and
   200 chunks and probes the preregistered 1,000 and 2,000 once each
   (finding F3; since DE45g3's revision 3 it runs 1,000 and 2,000 like
   the tool path). Encoded bytes are the canonical JSON of the stored
   document changes. A tool run's final bytes are its whole stored
   result, compared with Pi's tail window over every streamed chunk and
   its truncation notice. Output caps run 1 and 2 MiB of 64-byte lines
   (the 51,200-byte cap binds) and of 16-byte lines (the 2,000-line cap
   binds) through Pi's head and tail windows and the executor window.
   Shell spill files and nested images were not driven by this audit
   (gap DE45g-G1); DE45g4's `output-spill` cells drive them.
8. **Not re-measured here.** Long imported histories and fork replay at
   their owning fixtures' sizes stay with DE41 and DE45b's receipts; the
   WASI journal deliveries, DE38 and DE44h stay pending with the owners
   DE45a2 lists (DE45g7 added the journal deliveries as two relative
   cells of the fanout row).

Results on studio (raw values, checks and machine per cell in the
receipt):

| Row | Cells | Key numbers |
| --- | --- | --- |
| DE03d1 | passed | Seed 0.18 s, reads 0.02 s, clean/unclean open 0.001/0.009 s, slowest write sample 0.01 s, DB 0.7 MiB, WAL 1.7 MiB; clean and SIGKILL readback verified |
| DE27f | reads and retention passed on Memory and SQLite | Slowest read 0.05 s (5 s ceiling); 2,000 rows read once, then one row per appended entry; zero and default retention give the same three views (SQLite with a reopen), zero retention keeps no idle context |
| U18/U19 | DE45g: U18 accounting passed; U19 idle and ended-task cache failed. DE45g2: all pass (numbers [there](#de45g2-scheduler-repair-of-f1-and-f2)) | DE45g, before the repair: 206 reads per warm run (Pi 0): 108 scheduler full scans, 38 task point reads, 22 tool graph entry reads, 20 document reads past the Session cache, 7 conversation point reads, 5 drain scans, 4 context reads, 2 for the run's own submit; with four conversations 237–238 per run, tool graph entry reads growing to 214 (53.5 per run); rows of one run and commit 31 → 47 → 959 → 8,159 (Memory) and 37 → 57 → 1,197 → 10,197 (SQLite) at 0/1/100/1,000 idle, reads 25 → 81 and 29 → 99; after expiry and close nothing retained; 256 ended tasks leave 256 mirror records and an empty idle index |
| DE28f | passed | One relevant view: 3.0 H tokens (≤ 4); 0 tokens per further watcher; one Storage read (the conversation) on the publication line at both 1 and 16 MiB; all 257 entries kept; all 16 completed projections, document observers and views received the publication and none ended before stop; mounting 16 watchers of each kind 2.9/44 s (Memory) and 5.1/75 s (SQLite) at 1/16 MiB, peak RSS 3.6 and 4.1 GB; the 16 MiB SQLite publication took 0.006 to 9.2 s over three recordings (recorded, not judged) |
| Progress/output | output caps passed; progress failed on Memory and SQLite (F3, and F4 on SQLite) | Output: Pi's head and tail windows and the executor window stay at 51,200 bytes and 800 lines (64-byte lines) and at 32,000 bytes and 2,000 lines (16-byte lines) on every append of 1 and 2 MiB; the executor window's traced peak is 652 KB and 835 KB, flat with the stream. Progress, 2x/1x medians from an empty store per run (Memory / SQLite): tool path 1,000 → 2,000 chunks, bytes 2.02 / 2.02, CPU 2.01 / 2.01; generation 100 → 200 chunks, bytes 2.00 / 2.00, CPU 1.97 / 2.93; largest partial 1.0 everywhere; one progress commit per chunk (tool up to 4 more), the whole stored result as expected, usage settled once and nothing held after every run. Both cells fail the preregistered 1,000- and 2,000-chunk generations (F3); SQLite's generation CPU ratio fails too (F4, 2.94 and 2.93 in two recordings under loads of 3.7 to 14.3). |
| Fanout | counts passed | 32 and 128 tasks: each task runs once per reopen (three reopens), all complete, the idle index is empty and the phase thread stopped after close; since DE45g2 the record mirror is empty too, catch-up 0.36–0.38 s and 1.47–1.65 s |

Findings:

- **DE45g-F1: the record mirror keeps every ended task.** The idle index
  forgets ended chains as Pi's retention tests require, but the
  scheduler's record mirror (`inspect()`, `wake()`) holds every task
  record for the scheduler's lifetime: 256 ended tasks leave 256 records.
  DE31g decision 30 left bounding it open (P29). It changes `inspect()`
  and the wake projection, so it is larger than this slice; owner: a
  scheduler repair slice before DE45h. **Closed by DE45g2**: 256 ended
  tasks leave no record and no edge (the 64 most recent stay in a bounded
  cache).
- **DE45g-F2: scheduler transactions scan every task and conversation.**
  `scheduler._tasks` and `_conversations` page through the whole tables
  in each scheduler transaction (apply, change, candidate selection,
  drains, nested calls). A warm one-tool run makes 206 Storage reads, 108
  of them these scans (U18), and one run plus one commit reads 8,159 rows
  amid 1,000 idle conversations where it reads 31 amid none (U19); the
  tool graph's entry reads grow with the store's other conversations too
  (22 for one run, 214 for four); ending
  256 tasks takes 20 s and 1,000 took 310 s in a trial run, and the
  128-task fanout catch-up grows the same way. Replacing the scans with
  the scheduler's own indexes touches DE15's in-transaction ownership
  reads; owner: the same repair slice. **Closed by DE45g2**: no
  scheduler transaction pages a table, a warm run makes 98 reads, and a
  run and a commit make 9 reads of 7 rows amid 0 to 1,000 idle
  conversations; 256 tasks end in 0.88 s. Ending many live tasks at once
  still grows superlinearly in the live tasks (DE45g2 remainder).
- **DE45g-F3: an answer over 262,144 characters faults.** The
  preregistered 1,000-chunk (1 MiB) generation ends `faulted` with
  "Durable generation is incompatible" and no answer entry, because
  `AgentAssistantMessage.content` refuses more than 262,144 characters
  (Pi has no such cap). The failure is explicit, but its reason is
  hidden and the streamed text is not kept as an answer. Owner: a
  generation repair slice (raise or remove the cap, or end with a named
  reason). **Closed by DE45g3**: the cap is gone, as in Pi; the 1,000-
  and 2,000-chunk generations complete with the whole answer.
- **DE45g-F4: SQLite generation partials cost superlinear CPU.** From an
  empty store per run, a 200-chunk generation costs 2.29 to 2.43 s of
  producer CPU on SQLite against 0.80 to 0.90 s for 100 chunks (median
  ratio 2.93, limit 2.5; 2.94 in an earlier recording; Memory 1.97),
  while the stored progress bytes
  stay linear (2.00). The ratio is a time check measured under a load of
  3.7 to 14.3, so a quiet run confirms it first; owner: the generation
  repair slice of F3, which re-runs the cell. **Narrowed by DE45g3**: the
  SQLite term was a replay of every delta since the base per partial
  (removed, constant now); a term shared by both backends remains at
  1,000/2,000 chunks (numbers there). **Closed by DE45g4 as an accepted
  limit**: a documented service envelope, since a constant cost changes
  the Storage contract's materialized document or the publication's
  value.
- **DE45g-G1: spill and nested-image caps are not driven.** The output
  cell runs Pi's windows and the executor window; shell spill files and
  nested image outputs need a spill and an image tool in the driver.
  P43 keeps them open; owner: a DE45g follow-up. **Closed by DE45g4**:
  every cap holds on Memory and SQLite (numbers
  [there](#de45g4-spill-and-nested-image-caps-and-the-f4-envelope)).
- **DE45g-F5: reopen to the first runnable task is 1.3x slower with 32
  tasks.** On atlas the p95 from reopening a SIGKILLed 32-task SQLite
  store to its first runnable task is 25.6 ms and 25.2 ms in two sets of
  five quiet samples against the pre-switch baseline of 19.6 ms (limit
  24.5 ms); peak RSS passes (1.04x), the 128-task cell passes (44.6 ms
  against 58.7 ms) and catch-up halves. Diagnostic samples on swapped
  interpreters rule out the host and Python/SQLite. Owner: a reopen-path
  repair slice before DE45h (numbers
  [there](#de45q-quiet-window-measurements-on-atlas)). **DE45g5**: by
  deterministic counts the candidate does less work on this path than the
  baseline build, not more; the open's second scan of both tables is
  removed. The cell stays failed until the next quiet atlas window
  measures the repaired build
  ([counts](#de45g5-reopen-repair-of-de45g-f5-and-the-16-mib-drift)).
- **DE45g-F6: a tool result over 65,536 characters fails.** DE45g4
  noted that `ToolExecutionResult` refuses an `output_text` longer than
  65,536 characters, so a tool returning more ends as the generic
  `Tool failed (invocation_exception).` on the durable path (and as an
  error result on the ordinary one) and its output is lost; Pi probably
  has no such cap. No budget cell measures it, so the receipt has no
  F6 entry. **Closed by DE45g6**: Pi has none (references
  [there](#de45g6-the-tool-result-value-cap-f6)); the cap is gone.

Carry forward measured native budgets. The extra workload sizes and
decision thresholds below are proposed audit gates, not results measured
on this revision. Record workload, iterations, machine, cold/warm status,
raw latency/RSS, store reads, bytes and counts with each result. Exclude
fixture seeding from timed reads. Check both retention settings and repeat
reopen on file stores.

| Workload | Acceptance |
| --- | --- |
| DE03d1 current-base SQLite | Existing closed dataset of 1,000 entries, 300 tasks and 300 documents. Seed/read each ≤30 s, each open/write sample ≤15 s, DB ≤16 MiB, WAL ≤32 MiB, 120 s child watchdog. Require all returned rows, sequences, clean and SIGKILL readbacks. [Workload](../durable-reference.md#native-current-base-sqlite-workload-de03d1) |
| DE27f history/cache | Preserve <5 s per measured read; sample old/new bases, 0/16/128/1,024 deltas (SQLite fixture tops at 512), depth-eight fork/100-entry page. Read 2,000 entries once, then only each appended row. Measure write-side tail/checkpoint cost separately. Zero/default retention must give the same view. |
| U18/U19 scheduler and cache | Count reads on the warm ordinary agent program against Pi's zero-storage-read trace; account for every extra read. Repeat a one-conversation commit amid 1/100/1,000 idle conversations. Zero unrelated conversation/task visits; after retention expiry and close, zero retained idle contexts, active callbacks and waiting invocations. Verify bounded ended-task cache with Pi's retention tests. |
| DE28f watch publication and cold history | Preserve ≤64 additional thawed tokens per irrelevant watcher at W=1 and 16, H=6,146 tokens. A relevant view decodes a new entry once per shared mount. Qualify 16 concurrent watchers and 16 MiB of committed transcript per conversation as the default supported load. Measure baseline acquisition, off-line consumer work, p95 publish latency and peak RSS at 1/4/16 MiB. Increasing only irrelevant history from 1 to 16 MiB adds zero history reads on the publication line. For larger transcripts, page/window reads and report any resource refusal explicitly; prohibit silent history loss. |
| Progress and output (U20/U21/U58) | Double streamed chunks with fixed chunk size and window. Total encoded delta bytes and producer CPU should scale linearly (≤2.5× for 2× chunks after warm-up); no full prior transcript copy per partial. Retained window/spill sizes obey the configured caps on every call, including nested images. Check final bytes, flush and once-only usage. Measure the ordinary executor's existing window (~150 KB per active call observed) separately. |
| Fanout, reopen and WASI | Compare 32/128 tasks and 100/1,000 journal deliveries after a killed real guest. Record allocation/peak RSS, p95 reopen-to-first-runnable and catch-up time. Each recorded delivery is consumed once per replay; zero new effect before catch-up. Finishing/closing releases watch, task, spill and guest resources according to their lifetime. Check long imported histories and fork replay at the same sizes as the owning fixtures. |

For time/RSS cells without an existing absolute ceiling, DE45a2 sets a baseline
on the same hardware using the owning native workload on the last reviewed
pre-switch build that supports it (first qualifying build if newly added).
Freeze workload counts and the reference digest before collecting candidate
samples. Fail if median of five warm p95 latency or peak-RSS samples exceeds
1.25× that recorded baseline on the same host; repeat one full paired set
to distinguish host noise and retain both sets. No raising the baseline
after a failed run. Document per-host absolute values and sustained load
limits in the product docs, including watcher count/history bytes and
latency. These are service envelopes; the audit does not introduce an
arbitrary cap on stored user history.

## DE45g2 — scheduler repair of F1 and F2

**Status: landed on branch evidence (2026-12-14), measured on studio
(macOS, arm64, M4 Max) under a 1-minute load of 7.9 to 8.2. DE45g-F1 and
DE45g-F2 are closed; the U18, U19 and fanout cells pass on the revised
workloads. Ending many live tasks at once stays superlinear in the live
tasks (remainder below). P43 stays open for the relative cells, F3, F4
and G1.** Code: `scheduler_graph.py` (new) beside `scheduler.py`,
`ordinary_ownership.py` (DE15 capture), `idle_scopes.py` and
`scheduler_wake.py`; regression tests `tests/durable/test_scheduler_graph.py`.

Decisions (the follow-up DE31g decision 30 left open):

1. **The record mirror is the transactions' task graph.** Session commits
   are serialized and the scheduler's commit listener installs each
   publication before the next transaction starts; a held commit writes no
   table. So once the scheduler is open its mirror is the committed task
   table of every scheduler transaction. Apply, change, candidate
   selection, drains, nested calls and DE15's ownership capture read it
   (the transaction's read-phase check still applies) instead of paging
   tasks and conversations; conversations come from the scheduler's scope
   map, which already held every conversation's owner fields. Before open,
   and for a Session without an open scheduler, the scans stay. DE15's
   ownership rules are unchanged: the capture still sees every live task,
   every intermediate that connects one, and every conversation.
2. **Ended chains leave the mirror.** A chain is the tasks below one root
   (a task's owner, else its conversation's owner task). When every task
   of a chain is terminal and no live wait names one of them, its records
   leave the mirror. A task that owns a conversation, or that another
   kept edge hangs on, stays as a graph edge (conversation, owner,
   background, terminal) with its wait facts, so later work below it keeps
   DE15's shape; the records that left the mirror last (64) stay in a
   bounded cache for a waiter or a telemetry sample that just lost the
   race, in the order they ended (a record loaded back and dropped again
   does not move up). Projections of the retained records are kept between
   transactions, keyed by the record they came from, and leave with their
   record. Every task's chain is always the root its owner walk reaches:
   when `set_task` moves a task below another owner, the task and every
   task below it move to that owner's chain (a task the move leaves behind
   ends with its own chain), and the idle scopes count every live record
   again, since the cached paths below the task changed (any owner change,
   also one within a chain, and any change of a `background` flag). Reopen
   places each task once, owners first. An ownership cycle that `set_task`
   stores, also between tasks new in that commit, is refused by DE15's
   capture as on the base (the next scheduler transaction fails the
   Session); the mirror places it under its first task and the idle
   scopes count every task in or below it in no scope, so the publication
   step neither hangs nor fails.
3. **Loading back.** New work below an ended chain loads that chain's path
   from Storage by keyed reads before the publication installs it (Pi's
   "loads the chain before admitting it"); a wait that names a task of an
   ended chain loads that task's path and keeps its chain while the wait
   lives. A wait's validation reads a terminal target that left the mirror,
   and its ancestors, by keyed reads in the transaction (after the change's
   writes such a read goes to committed state, which for a terminal record
   is what a read before the writes returns); a target that is not a safe
   integer is left to the state check and never reaches Storage. An abort
   request for an ended task reads the task; if it left the mirror, its
   whole chain has ended, so it has no live descendants, and one read of
   its own conversation (a child task lives in its owner's conversation)
   tells a leaf from an owner for the admission check.
4. **`inspect()`, `await_task()` and `wake()`.** `inspect()` returns the
   retained records plus every terminal task of Storage up to the mirror's
   revision (one status query while the Session is usable); after close it
   returns the retained records and the bounded cache. `await_task()` and
   phase telemetry read an ended task by ID. The wake projection takes the
   edges with the retained records, so deadlines and blockers do not
   change. Reopen rebuilds the bounded mirror from the open scan (the one
   whole-table read left, once per open, as before).
5. **Past deadlines drain at once.** A drain that read a sleep deadline
   before its timer fired used to re-arm it afterwards; it now drains
   again instead. The faster drains exposed this in the DE17 retry tests.
6. **Test changes.** Four existing tests changed with the behaviour: the
   deep-cycle waiting test checks the refusal from the mirror (more than
   one scan page, no `scan_tasks`) instead of complete scan pages; the
   orphan-replay test reads `inspect()` after restoring Storage reads; the
   marked-target cycle case waits for the orphaned target to settle the
   root (it used to rely on the pause winning a race); the parked-pause
   test creates its other task after the pause began.
7. **Review round 1.** The first review found four graph defects, all
   fixed with regression tests in `test_scheduler_graph.py`: a wait that
   loaded back one connecting task dropped it when the wait ended (the
   edges below it lost their owner); a task moved below another owner kept
   its old chain; a wait target beyond the safe integers reached Storage
   and failed the Session; an abort request for a connecting edge without
   a record failed. It also bounded the cost of an abort request for an
   ended task (one conversation, not every conversation its subtree
   reaches), the projections cache and the recent order (decisions 2, 3).
8. **Review round 2.** Round 1's chain merge for a moved task was wrong in
   four ways, all fixed with regression tests: a move below an owner
   created in the same commit failed, a move that also ended the task kept
   its chain live, a stale chain key kept ended records, and merged chains
   grew with every move. Moves now carry the moved subtree to the new
   chain (decision 2); waits pin their target tasks, so a pin moves with
   its target. The idle scopes skipped a moved task whose flags stayed the
   same, so a child detached from a background owner left its
   conversation idle (pre-existing since DE31g, reachable by any
   `set_task`); a move now recounts them. Reopen no longer decodes the
   unresolved records once per pass, and the U19 idle cells check the
   mirror (records, edges, projections) after close.
9. **Review round 3.** A move within one chain (below a background owner
   in a task-owned conversation) did not recount the idle scopes, and a
   stored ownership cycle hung the publication in the new recount; both
   fixed with regression tests (decision 2). Reopen's placement checks its
   stack with a set.
10. **Review round 4.** A `set_task` that cleared an owner's `background`
    flag left the paths below it stale, a cycle among new tasks raised in
    the publication step (failing the Session there instead of in DE15's
    capture), and a cycle through an owned conversation counted that
    conversation; all fixed with regression tests (decision 2), and the
    cycle tests run the commit in a daemon thread, so a hang fails them.
11. **Review round 5.** A cycle through a background owner still counted
    the conversation below it: the idle walk now checks for a cycle above
    a background task before it stops there (regression test). The round
    left only this Warning, so the review ended here.

Results on studio (samples in
`tests/fixtures/durable/budget-acceptance-v1.samples.jsonl`; the DE45g
samples of the revised cells are kept, marked `superseded`, as are the
first DE45g2 samples of the U19 and fanout cells, whose checks the review
extended to the projections cache; those cells were recorded again on the
repaired source under a 1-minute load of 7.1 to 7.7. The checked-in
samples cover three builds: U18 the first DE45g2 source, the ended-task
and fanout cells the round-1 repair (2688f175), the U19 idle cells the
round-2 repair (224d70db, revision 5, load 18.0). The later repairs were
checked with the driver's unrecorded `sample` command on their source,
with the same counts and timings within noise (U18 98 and 517 reads,
ended tasks 0.85–0.88 s, catch-up 0.36–0.40 s and 1.49–1.69 s, U19 idle
9 reads of 7 rows; the last check on 173eccd8 under a load of 5.9 to
6.1); the table gives the checked-in samples):

| Cell | Before (DE45g) | After (DE45g2) |
| --- | --- | --- |
| U18 reads per warm run (Memory and SQLite) | 206, 108 of them scheduler full scans; 951 for four runs | 98, no full scan: 38 task point reads, 22 tool graph entry reads, 20 document reads, 7 conversation point reads, 5 drain scans, 4 context reads, 2 for the run's own submit; 517 for four runs |
| U19 idle, reads / rows at 0, 1, 100, 1,000 idle (Memory) | 25/31, 25/47, 25/959, 81/8,159 | 9/7 at every size, no whole-table scan |
| U19 idle (SQLite) | 29/37, 29/57, 29/1,197, 99/10,197 | 9/7 at every size, no whole-table scan |
| U19 ended tasks (256, Memory) | 256 mirror records, 20.4 s | 0 records, 0 edges, 0 projections, 64 cached; 0.88 s |
| Fanout 32 / 128 (SQLite, three reopens) | counts passed | counts passed, mirror and projections empty after idle, catch-up 0.36–0.38 s / 1.47–1.65 s |

Remainder (measured, not a failed cell): every scheduler transaction still
walks the live graph once (candidate rows, DE15's cycle and owner
checks), so ending N tasks that are all live at once costs about N
squared. A trial of the ended-task workload took 0.9 s for 256 and 8.1 s
for 1,024 tasks (DE45g: 20.4 s for 256, 310 s for 1,000); ended work no
longer adds to it. The four-run U18 total grows with the other live runs
through the tool graph's entry reads (214 for four runs), which reconcile
every live round. Both are owned by a later scheduler slice if a budget
needs them.

## DE45g3 — generation repair of F3 and F4

**Status: landed on branch evidence (2026-12-14), measured on studio
(macOS, arm64, M4 Max). DE45g-F3 is closed: an answer has no length cap.
DE45g-F4 is narrowed: its SQLite term (a replay of every delta since the
base per partial) is gone, and a term shared by Memory and SQLite remains
at the preregistered 1,000/2,000 chunks; both progress cells are
`retry-quiet` on the generation's CPU ratio only. P43 stays open.** Code:
`agent/messages.py`, `agent/assistant_blocks.py`, `coding/state.py`
(F3), `durable/sqlite.py` (F4); regression tests in
`tests/durable/test_generation.py` (Memory, SQLite and a reopen),
`tests/durable/test_current_deltas.py`, `tests/test_native_agent_loop.py`
and `tests/test_native_agent_messages.py`.

Decisions:

1. **No cap on an assistant message (F3).** Pi's `AssistantMessage` has
   none, and no storage or protocol limit sits at 262,144 characters: the
   stored entry is one JSON value in a SQLite `BLOB` (SQLite's own limit is
   1,000,000,000 bytes per value, beyond any model's output) or a Memory
   tree. The cap goes from `AgentAssistantMessage`, from the canonical
   transcript check of `coding/state.py`, and from the stopped-turn
   truncation of `assistant_blocks.py` (a stopped answer keeps all its
   streamed text, as in Pi). So the ordinary loop, the durable generation
   and a stopped turn keep an answer whole; the compaction summary already
   split a stopped answer into as many user-sized excerpts as it needs. A
   user message and a tool result keep their caps (inputs, not answers);
   `HANDOFF_MAX_LENGTH` and the RPC input limit derive from the user cap.
2. **The SQLite term of F4.** cProfile call counts (deterministic) of the
   DE45g generation workload from an empty SQLite store, 100 → 200 chunks,
   one run each: revision rows read 5,255 → 20,505 (3.90x), JSON container
   visits 147,964 → 670,039 (4.53x), while `_materialized` ran once per
   commit (104 → 204). Each partial is a delta of the partial document,
   and the SQLite store rebuilt the document's current value before
   applying it by replaying every delta since the base (the partial
   document never takes a base: Pi's `checkpointWhen` is false), so the
   k-th partial read k revisions. Memory holds the current value and did
   not. After the repair: 104 → 204 revision rows (one per commit), 42,122
   → 87,397 container visits (2.07x).
3. **The repair: the committed current state, kept.** `SqliteStorage`
   keeps the newest committed state of up to 16 documents it wrote, with
   the revision row it wrote last and the record. A current read and a
   delta use it when no other connection committed since (`PRAGMA
   data_version`, read before `COMMIT` under the write lock), the record is equal and the newest revision row is byte
   for byte that row; otherwise the tail is replayed as before. States are
   kept only after `COMMIT` returned (a rolled-back call or a refused batch
   keeps none; a reopen starts empty). Historical reads always replay. An
   in-place change of an older revision through the instance's own
   connection is not seen while a state is kept (a reopen finds it); a
   foreign writer's change is (`data_version`). This revises DE04b1b2's "no
   new cache" ([current deltas](../durable-current-deltas.md)); the stored
   rows, the replay and its corruption checks are unchanged.
4. **The progress cells take revision 3.** The generation path runs the
   preregistered 1,000 and 2,000 chunks (five pairs and a warm-up, like the
   tool path) and the probes go: every measured run checks its whole answer.
   The revision-2 samples stay, marked `superseded`. An open finding may now
   point at `retry-quiet` cells (a time failure under load) and a closed
   one at cells that pass or are `retry-quiet` on another finding's time
   check (`test_budget_acceptance`).
5. **What remains of F4 (open).** At 1,000/2,000 chunks the generation's
   CPU ratio stays above 2.5 on both backends while its bytes (2.00) and
   its largest commit (1.0) stay linear. cProfile on Memory, 1,000 → 2,000
   chunks: JSON container visits 805,405 → 2,604,155 (805 → 1,302 per
   partial) at a linear count of value constructions (16,468 → 32,468).
   Every partial materializes the whole partial document again (the
   Session's draft, the storage's thaw, apply and freeze, the scheduler's
   publication), and the document grows by one block per 4,096 characters
   (`PARTIAL_BLOCK_CHARS`, which keeps each append's text constant). The
   term is O(blocks) per partial, about one node per 4 KiB streamed, so it
   is invisible at 100/200 chunks and measurable at 1 to 2 MiB answers.
   Making it constant needs document values that share unchanged
   structure (or a partial document in bounded pages, which departs from
   Pi's layout); that is larger than this slice. Owner: a later
   document-values slice; P43 keeps it open. DE45g4 closed it as an
   accepted limit with a service envelope.

Results on studio (samples in
`tests/fixtures/durable/budget-acceptance-v1.samples.jsonl`, revision 3,
one recording per backend, medians of five runs from an empty store each):

| Cell | Memory | SQLite |
| --- | --- | --- |
| load (1-minute, before/after) | 9.15 / 9.64 | 12.01 / 18.27 |
| generation 1,000 → 2,000 chunks: whole answer, every run | yes | yes |
| generation: bytes ratio / largest commit ratio | 2.00 / 1.0 | 2.00 / 1.0 |
| generation: producer CPU 1,000 / 2,000 chunks | 2.91–3.03 s / 8.04–8.59 s | 4.27–4.84 s / 12.08–13.93 s |
| generation: CPU ratio (limit 2.5) | 2.81 | 2.75 |
| tool 1,000 → 2,000 chunks: bytes / CPU ratio | 2.02 / 2.00 | 2.02 / 1.99 |
| status | `retry-quiet` (generation CPU ratio only) | `retry-quiet` (generation CPU ratio only) |

DE45g's SQLite generation ratio at 100/200 chunks, 2.93, came from the
replay term: with the repair a single run of the same workload measured
2.01 under the profiler (3.68 before). The `retry-quiet` status is the
driver's rule for a time check under load; the profile above shows the
remaining term is real, so a quiet re-run is expected to confirm it, not
to pass.

Review (Codex `gpt-6.2-sol`, high). Round 1 found three issues, all fixed:
the data version was read after `COMMIT`, so another connection's commit
in that gap could be kept as this instance's state (now read before
`COMMIT`, under the write lock; regression test with a foreign writer);
a call that wrote many documents staged every state in first-write order
(now at most 16, the ones written last; regression test); and the
changelog claimed F4's CPU growth gone. Round 2 left one Warning, not
fixed: a call that writes more than 16 documents and then retires one of
the 16 written last keeps 15 states, so one survivor replays its tail on
reads until it is written again (a cost, never a wrong value); the review
ended there. The recorded samples ran on the round-1 source (`f1e80fe9`'s
`src`); the repairs change only which states are kept and when the data
version is read, not the measured work.

## DE45g4 — spill and nested-image caps and the F4 envelope

**Status: landed on branch evidence (2026-12-14), measured on studio
(macOS, arm64, M4 Max). DE45g-G1 is closed: shell spill files and nested
image results are driven on Memory and SQLite and every cap holds, so no
source change was needed. DE45g-F4 is closed as an accepted limit with a
documented service envelope. P43 stays open for the 16 relative cells.**
Driver: `scripts/durable_budget_acceptance.py` (`output-spill` cells);
test: `tests/durable/test_budget_acceptance.py`; envelope:
[deferred progress](../durable-deferred-progress.md).

Decisions:

1. **New cells, the output cell unchanged.** `output-caps/none` keeps its
   digest and samples; `output-spill/memory` and `output-spill/sqlite`
   are new count cells of the progress/output row (the workload digest
   changes for them). One model turn on a fresh store calls the durable
   `bash` tool (DE33e) on a `LocalExecutionEnv` nine times: 100 lines of
   64 bytes (below both thresholds); 800 lines of 64 bytes and 2,000 of 16
   bytes (exactly at the byte and the line threshold) and one line more
   each; and 1 and 2 MiB of 64-byte lines (past the 51,200-byte threshold
   first) and of 16-byte lines (past the 2,000-line threshold first). And
   a tool whose nested calls (DE24b)
   return text around two images: 100 and 960 lines of 64 bytes and 4,000
   lines of 16 bytes. A tool's own result text held at most 65,536
   characters (`ToolExecutionResult`; DE45g6 removed that cap, DE45g-F6),
   so the nested sizes stay below it and still pass the byte or the line
   window.
2. **What a shell call checks.** The call's retained output
   (`context.retained_output()`) after every streamed chunk and its stored
   result against 51,200 bytes and 2,000 lines (lines as the windows count
   them: newline-terminated, plus a last unterminated one); that it
   succeeds; that the stored result is exactly the tool's window over the
   whole output (`OutputTail`, Pi's tail) and, checked apart from that
   code, the whole output below both thresholds; that it spills
   exactly when its output passes a threshold; that the spill file holds
   the complete raw output (byte for byte); the spill's
   in-memory prefix (at most the byte threshold); one spill file per
   spilling call; and no spill file open when the call returns.
3. **What a nested image call checks.** The caller's text (without the
   Harness notices), the script text and the text blocks against the
   window, that it succeeds, that the caller's text and the script text are
   exactly the native bound over the whole result text (`bound_text`) and
   the whole text within the window, and that both image blocks stay
   (Pi passes images through; no image cap exists to check).
4. **Release.** After the Session closes: no spill file open, no spill
   object alive (after a collection), no command group running and no held
   document. A second phase closes the Session while a `bash` call has
   spilled and still runs (a POSIX shell loop that ends when signalled, or
   by itself after 300 one-second sleeps, longer than the close and the
   probe): the close kills its
   group (the recorded process group is gone within 10 s, probed with
   signal 0 only; the sample never signals a group after the close) and
   closes its spill. Spill files stay on disk, as in Pi (the caller
   owns them; the result names the path); the sample removes its own.
5. **F4 closed as an accepted limit.** A constant per-partial cost needs
   document values that share unchanged structure across the Session's
   draft, the storage's apply and its materialized document
   (`StoredDocument`, the Storage contract's read) and the scheduler's
   publication (the document value observers get). Each carries the whole
   value today, so a constant cost changes the Storage contract and the
   publication value, not only an implementation; committing only the
   new tail block would change the stored layout (Pi's `blocks`
   document). Neither is changed here. The count profile below is the
   envelope; the progress cells keep their preregistered 2.5 limit and
   stay `retry-quiet` under load (a quiet run is expected to fail it, the
   accepted limit covers that).

Count profile of the remaining term (JSON container visits, one partial
per 1 KiB chunk, from an empty store, one run each):

| Backend | 1,000 chunks: visits / per partial | 2,000 chunks: visits / per partial | Value constructions |
| --- | --- | --- | --- |
| Memory | 805,442 / 805 | 2,604,192 / 1,302 | 16,469 / 32,469 |
| SQLite | 809,634 / 810 | 2,612,384 / 1,306 | 18,484 / 36,484 |

Per partial that is about 308 fixed visits plus 4 per 4,096-character
block of the answer so far (four whole-value materializations), while the
stored bytes and the value constructions stay linear.

Results on studio: every check of both `output-spill` cells passes (147
each, revision 4; the revision 1 to 3 samples of the review rounds stay,
marked `superseded`): retained windows 51,199 bytes and 800 lines (64-byte lines) and
31,999 bytes and 2,000 lines (16-byte lines) after every chunk and in the
stored result once past a threshold; 6,400, 51,200 and 32,000 bytes kept
whole below or exactly at the thresholds, with no spill; six spill files
of 32,016 to 2,097,152 bytes, each byte for byte the complete output; the
largest in-memory prefix 51,200 bytes (the byte threshold); nested
results of 6,401 bytes / 101 lines (whole), 51,200 bytes / 801 lines and
31,999 bytes / 2,000 lines with both images; nothing open, alive, running
or held after either close.

The output and progress cells re-run on the same `src` (load recorded per
sample in `tests/fixtures/durable/budget-acceptance-v1.samples.jsonl`):

| Cell | Load (1-minute, before/after) | Status | Key numbers |
| --- | --- | --- | --- |
| `output-caps/none` | 15.97 / 15.82 | passed | unchanged windows |
| `output-spill/memory` | 15.75 / 15.21 | passed | 147 checks |
| `output-spill/sqlite` | 15.21 / 14.71 | passed | 147 checks |
| `progress-linearity/memory` | 16.87 / 30.18 | `retry-quiet` (generation CPU ratio only) | generation 1,000 / 2,000 chunks 2.98–5.48 s / 8.47–10.05 s, ratio 2.82, bytes 2.00; tool ratio 2.01, bytes 2.02 |
| `progress-linearity/sqlite` | 30.18 / 16.98 | `retry-quiet` (generation CPU ratio only) | generation 3.93–4.27 s / 10.21–10.38 s, ratio 2.54, bytes 2.00; tool ratio 2.01, bytes 2.02 |

The receipt counts 20 passed, 2 `retry-quiet` (the progress cells, F4's
accepted limit) and 16 `pending-quiet` relative cells.

Review (Codex `gpt-6.2-sol`, high). Every finding concerned the driver's
checks, not the product (`src` is unchanged), and all were fixed. Round 1
(one Critical, five Warnings): the spill was compared by size only (now
byte for byte), the thresholds were not pinned (calls exactly at and one
line past each), the interrupted command could end by itself, results
could be errors or empty, spill files stayed in the system temporary
directory, and the per-partial figure was an end-of-answer estimate (now
the run average). Round 2 (one Critical, five Warnings): the post-close
cleanup signalled a recorded process group whose ID the OS may reuse (no
signal after the close now, a bounded signal-0 probe), the fixture had no
deadline of its own, the tail checks stripped newlines (now exact window
texts), the earlier samples were deleted (restored, `superseded`), and
the result numbers were stale. Round 3 (two Warnings, no behaviour
finding, so the last round): the stored-window check reused the window's
own code (an independent whole-output check below the thresholds is
added) and the interrupted wait used Bash's `SECONDS` (now POSIX).

## DE45q — quiet-window measurements on atlas

**Status: measured on atlas (macOS 27.2.1, arm64, M5 Max, 18 cores) from
2026-12-14 15:44 UTC to 2026-12-15 06:30 UTC with the existing drivers;
no product code changed. DE45a2 is complete: the SQLite 16 MiB publication
cell is a baseline, so all 16 cells are. DE45f's two decisive cells are
measured and no workload qualifies: D1 is not replaced, and the rule
retains it once DE45g's budgets pass (the receipt's verdict
`retain-d1-if-budgets-pass`; DE45g-F5 and two 16 MiB cells are open); 15 of 80 cells are measured, 65 stay
`pending-quiet`. Of DE45g's 16 relative cells 13 pass, one fails for a
real reason (finding DE45g-F5) and two are `pending-quiet`; of the two
`retry-quiet` progress cells SQLite passes and Memory fails on F4's
accepted CPU ratio. P43 stays open.**
Raw samples: `budget-baselines-v1.samples.jsonl` (DE45a2),
`group-commit-d1-v1.samples.jsonl` (DE45f),
`budget-acceptance-v1.candidate.samples.jsonl` (relative candidates) and
`budget-acceptance-v1.samples.jsonl` (progress re-runs), all under
`tests/fixtures/durable/`, with their aggregates beside them.

Decisions:

1. **One scheduler, the drivers' own rules.** A private loop (not in the
   repository) started each sample only when `heavy-slot --status` showed
   no holder or waiter, no gate or pytest process ran, and the 1-minute
   load was at most the cell's start threshold, and it ran every sample as
   `heavy-slot --exclusive -- timeout N <driver> measure|run`. The
   thresholds are the recorded ones: DE45a2's 1.5 (write tail), 1.2
   (32-task fanout, 1 MiB), 1.0 (128-task fanout, 4 MiB) and 0.9 (16 MiB)
   for baselines and candidates alike; DE45f's 0.9 (its `measure` checks
   it again and leaves without a sample above it). For the progress
   re-runs, which have no start rule, the loop used 1.0. The threshold
   was read right before the slot; `load_before` is the driver's own
   reading a moment later and can be higher (one baseline sample started
   at 0.89 and recorded 1.06). DE45a2 and DE45g samples started only from
   19:00 UTC (20:00 local, DE45a2's quiet-host rule); DE45f, which has no
   such rule, started at 15:44 UTC. No sample started after 06:30 UTC. A
   cell stopped for the night after three samples that did not count;
   none reached three.
2. **Priority.** The brief's order (DE45a2, DE45f, DE45g, the progress
   re-runs) held for the decisive work, but the loop took the DE45f grid
   last: a pipy run takes 20 s at 32 conversations and about 160 s at 64
   (measured, `three-tools/sqlite/0ms/64`), and a storage delay adds about
   20·N² reads per run (an estimate from the measured 1, 8, 32 and 64
   conversation counts), so a 64-conversation cell at 4 ms or a
   128-conversation cell at 1 ms takes an hour or more and the full grid
   about a day of quiet windows. With the grid first, DE45g (which the D1
   rule also needs) would have had none. The decisive DE45f cells ran
   first. The loop took the highest-priority cell whose threshold the load
   allowed, so short lower-priority cells used the windows between 0.9
   and 1.5.
3. **Baselines keep their machine record.** `uv sync` on the clone now
   resolves Python 3.15.3 (SQLite 3.55.0); every baseline sample before
   tonight ran on 3.15.2 (SQLite 3.53.1), and DE45a2's aggregate refuses
   samples of more than one machine record. The first five SQLite 16 MiB
   samples (19:59–00:32 UTC, all quiet) ran on 3.15.3; they stay in the
   raw file, marked `superseded` with that reason, and the cell was
   measured again on 3.15.2 (a worktree holding `ae866625`'s `src` with
   the current drivers). The aggregate now checks one build and one
   machine record over the samples that are not superseded only (a
   superseded sample is never used); `test_budget_baselines` covers it.
4. **Candidates run on main's interpreter.** The candidate samples ran on
   the clone's Python 3.15.3 and SQLite 3.55.0, build `4a9fc012` (`src`
   tree `927e8c47`). DE45g compares host and build, not the interpreter,
   and a current candidate sample cannot be superseded, so the
   interpreter difference is recorded here, not removed. For the one cell
   that fails it was measured separately (decision 6).
5. **D1 not replaced; retained once the budgets pass.** Both decisive workloads were measured on their first
   quiet sample with a valid control (one batch per call, the oracle's
   completed runs and tool results), so neither needs the repeat set:

   | Workload, local SQLite, 32 conversations | g₁..g₅ | Median g | Pairs ≥ 25% | pipy storage-line wait | Pi commit calls saved |
   | --- | --- | --- | --- | --- | --- |
   | one tool | 7.5, 9.6, 8.1, 7.9, 8.9% | 8.1% | 0 of 5 | 0.055% of run time | 57% (3.5 against 8.1 per run) |
   | three parallel tools | 6.6, 6.4, 5.3, 7.6, 5.6% | 6.4% | 0 of 5 | 0.033% of run time | 40% (7.2 against 12.1 per run) |

   Grouping removes about half of Pi's commit calls but gains only 6–8%
   in runs/s (611 against 560 runs/s and 454 against 428), and pipy spends
   almost no time waiting for the line while its holder is in storage
   (0.18% and 0.12% for the whole line wait). Neither workload qualifies
   on either criterion, so D1 is not replaced and no group-commit slice
   is due. The rule's "if g's budgets pass" waits for DE45g-F5's repair
   and the two pending 16 MiB cells; none of them is a storage-line cost,
   so they can only end D1's decision as retained or leave it open.
   Slow storage (reported, not decisive): in the 13 measured 1-conversation
   cells the median gain is −4.0% to +8.3% and pipy's line wait 0.06% to
   3.1%, also at 20 ms per storage call (Memory, one tool; only that 20 ms
   cell is measured), where Pi spends 96% of its run time in storage and
   pipy 89%. The 8 to 128 conversation cells and every
   delay above 0 ms at 32 conversations are `pending-quiet`.
6. **DE45g-F5: reopen to the first runnable task, 32 tasks.** The
   p95 from reopening a SIGKILLed 32-task SQLite store to its first
   runnable task fails 1.25x twice: 25.6 ms and 25.2 ms (medians of two
   sets of five quiet samples, 24.7–26.6 ms each) against the baseline of
   19.6 ms (limit 24.5 ms); peak RSS stays at 1.04x. The 128-task cell
   passes (44.6 ms against 58.7 ms) and catch-up halves at 32 tasks
   (0.44 s against 0.86 s). Not the host or the interpreter: five
   diagnostic samples each (not in the fixtures) put `ae866625` at
   19.0–20.1 ms on 3.15.3/SQLite 3.55.0 and `4a9fc012` at 24.8–26.6 ms on
   3.15.2/SQLite 3.53.1. Owner: a reopen-path repair slice before DE45h
   that profiles what the candidate adds before the first task runs
   (DE45g2's mirror build is the first suspect, not verified).
7. **Progress re-runs on a quiet host.** `progress-linearity/memory`
   (load 0.98/1.42) fails the generation's CPU ratio: 2.23 s for 1,000
   chunks, 6.12 s for 2,000, ratio 2.74 (limit 2.5), bytes 2.00, tool path
   2.02/2.02. This is DE45g-F4's accepted limit, which DE45g4 expected a
   quiet run to show. `progress-linearity/sqlite` (0.97/1.30) passes:
   5.6 s and 11.3 s, ratio 2.02; SQLite's fixed per-commit cost hides the
   growing term at these sizes. The receipt test now lets a closed
   finding's cell (F3) fail on a quiet host when only time checks of an
   accepted limit fail.
8. **What stays pending, and why.** `de28f-publication/memory/16mib` has
   one quiet candidate sample (p95 5.08 ms against the 3.90 ms baseline,
   so the set may fail; peak RSS 1.00x) and `de28f-publication/sqlite/16mib`
   none: after DE45a2's re-run took the 0.9 windows (01:49–05:02 UTC)
   only one more came before 06:30. Each needs five starts at a load of
   0.9 or below, about 6 and 10 minutes each. The 65 DE45f grid cells
   need quiet windows of hours (decision 2).

DE45a2's SQLite 16 MiB baseline (five quiet samples, 01:49–05:02 UTC,
start 0.77–0.89, end 1.36–1.56, Python 3.15.2): commit p95 11.0 ms,
delivery to the 16 watchers 57.6 s, mounting 54.5 s, peak RSS
3,990,634,496 bytes (3.7 GiB). The superseded 3.15.3 samples measured the
same within noise (10.1–12.8 ms, about 58 s, 3.99 GB).

DE45g relative cells (candidate `4a9fc012`, 79 samples 19:31–05:52 UTC, 76
quiet, two noisy 4 MiB samples and one overlapped by a `go test` in
another slot; median of the first five quiet samples against the
baseline):

| Cell | Candidate p95 | Baseline p95 | p95 ratio | RSS ratio | Status |
| --- | --- | --- | --- | --- | --- |
| `de27f-write-tail/memory/0` | 0.062 ms | 0.050 ms | 1.24 | 1.03 | passed |
| `de27f-write-tail/memory/16` | 0.061 ms | 0.057 ms | 1.06 | 1.03 | passed |
| `de27f-write-tail/memory/128` | 0.051 ms | 0.050 ms | 1.03 | 1.03 | passed |
| `de27f-write-tail/memory/1024` | 0.052 ms | 0.052 ms | 1.01 | 1.03 | passed |
| `de27f-write-tail/sqlite/0` | 4.29 ms | 4.23 ms | 1.01 | 1.03 | passed |
| `de27f-write-tail/sqlite/16` | 4.18 ms | 6.13 ms | 0.68 | 1.03 | passed |
| `de27f-write-tail/sqlite/128` | 4.20 ms | 8.15 ms | 0.52 | 1.03 | passed |
| `de27f-write-tail/sqlite/512` | 4.29 ms | 15.19 ms | 0.28 | 1.03 | passed |
| `de28f-publication/memory/1mib` | 3.47 ms | 3.36 ms | 1.03 | 1.01 | passed |
| `de28f-publication/memory/4mib` | 3.91 ms | 3.72 ms | 1.05 | 1.00 | passed |
| `de28f-publication/memory/16mib` | (1 sample: 5.08 ms) | 3.90 ms | | | `pending-quiet` |
| `de28f-publication/sqlite/1mib` | 10.29 ms | 8.67 ms | 1.19 | 1.00 | passed |
| `de28f-publication/sqlite/4mib` | 9.49 ms | 9.49 ms | 1.00 | 1.01 | passed |
| `de28f-publication/sqlite/16mib` | (none) | 11.02 ms | | | `pending-quiet` |
| `fanout-reopen/sqlite/32` | 25.59 / 25.22 ms | 19.58 ms | 1.31 / 1.29 | 1.04 | failed (F5) |
| `fanout-reopen/sqlite/128` | 44.57 ms | 58.66 ms | 0.76 | 1.03 | passed |

The SQLite write tail no longer grows with the deltas since the base
(4.2–4.3 ms from 0 to 512), DE45g3's kept current state.

**Observation (not a D1 criterion, no budget).** pipy's kernel run is CPU
bound, not storage bound: at 32 conversations it completes 1.65 (one
tool) and 0.72 (three tools) runs/s against Pi's 611 and 454, with 442
and 770 storage calls per run against Pi's 4.5 and 8.2 and 19.8 s and
44.8 s of CPU for 32 runs; at one conversation 9.4 against 463 runs/s
(Memory) with 117 storage calls per run against 13. U18 already accounts
for the warm run's reads (98 against Pi's 0). No preregistered budget
covers throughput, so this is recorded for DE45h's reading of P43, not a
finding of this slice.

Review (Codex `gpt-6.2-sol`, high) of the driver and test changes and the
records. Round 1 (one Critical, three Warnings, all fixed): the baseline
aggregate named the first raw line's build and machine even when that line
was superseded (now the first sample in use, with a regression test); the
receipt test's exception for F4 accepted any time check (F4 now names its
`accepted_checks`); D1 was written as retained without the budget clause
(now conditional throughout); F5's detail had a stale median. Round 2 (one
Warning, fixed): the exception read only the sample the receipt shows, so
a later quiet sample failing a count check would pass (every failed
current sample is checked now, with a regression test). Round 3: CLEAN.

## DE45g5 — reopen repair of DE45g-F5 and the 16 MiB drift

**Status: landed on branch evidence (2026-12-15), analysed on studio
(macOS, arm64, M4 Max) under a 1-minute load of about 4 to 16. Studio is
not the baseline host, so no candidate sample was recorded:
`fanout-reopen/sqlite/32` stays failed (DE45g-F5 open) and
`de28f-publication/memory/16mib` stays `pending-quiet` until the next quiet
atlas window measures this build (the receipt is unchanged apart from F5's
detail). P43 stays open.** Code: `scheduler.py` (`_recover`),
`ordinary_ownership.py` (`scan_graph`, `_capture_async(scanned=)`);
regression test `test_open_scans_each_table_once` in
`tests/durable/test_scheduler_graph.py` (Memory, SQLite after a reopen).

Decisions:

1. **Counts, not wall time.** Both builds ran DE45a2's fanout workload
   (the driver's own SIGKILL child and reopen loop) with the pre-switch
   build `ae866625`'s `src` and the candidate's `src` side by side on the
   same interpreter (Python 3.15.3, SQLite 3.55.0). One reopen after two
   warm-ups was profiled from `open_sqlite_storage` to the first task's
   run phase (the window DE45a2 times): cProfile call counts across all
   threads (Python 3.12+ profiles every thread), Storage calls and their
   rows, and the SQL statements of the connection's trace callback. The
   scripts are not in the repository (diagnostic, like DE45q's).
2. **F5's window: the candidate does less work.**

   | 32 tasks, reopen → first runnable | Baseline `ae866625` | Candidate (before) | Repaired |
   | --- | --- | --- | --- |
   | Python calls, open (storage, Session, scheduler `open()`) | 77,439 | 78,003 | 40,504 |
   | Python calls, `resume()` → first run phase | 135,496 | 10,016 | 10,016 |
   | Python calls, whole window | 212,935 | 88,019 | 50,520 |
   | whole-table scans (tasks + conversations) | 6 + 6 | 2 + 2 | 1 + 1 |
   | scanned rows (tasks + conversations) | 192 + 6 | 64 + 2 | 32 + 1 |
   | point reads / commits | 2 / 1 | 2 / 1 | 2 / 1 |
   | SQL statements | 53 | 45 | 43 |

   With 128 tasks: 800,941, 315,731 and 169,752 calls; 768, 256 and 128
   scanned task rows. DE45g2's mirror build is the open's only addition
   (564 calls, 0.7% of the open; `ChainMirror.rebuild` and DE15's
   projections of 32 records). DE45g3's document-state cache is not on the
   path (the window reads no document). The pre-switch build spends its
   extra work after `resume()`: two full scans of both tables before and
   two after the first commit (DE45g-F2's scans); the candidate reaches the
   first commit 0.6 ms after `resume()`.
3. **Wall time on studio and atlas.** The driver's `sample` on studio
   (diagnostic, not recorded): first-runnable medians 23.5 ms (baseline),
   15.3 ms (candidate) and 12.4 ms (repaired), p95 24.4–25.4, 16.2–18.6
   and 15.8–16.9 ms. So studio does not reproduce F5. The window's only
   blocking step is the one commit with `fullfsync` (4 to 6 ms on studio,
   equal for both builds). The candidate's first-runnable time depends on
   the host's state before the window: with 50 ms of idle before each
   reopen it rose from about 14.7 ms to about 21 ms on studio while the
   commit stayed at 3.5–6.2 ms, so the CPU part ran slower after idle.
   On atlas the candidate's recorded latencies spread from 11.5 to 26.6 ms
   (the pre-switch build's from 18.2 to 19.8 ms), and its catch-up between
   reopens is bound by its fsyncs (0.44 s for 32 commits) where the
   pre-switch build's computes (0.86 s). Decision: F5 is not a count
   regression of the reopen path; the likely cause is the quiet host's CPU
   state after the candidate's fsync-bound catch-up. This is not verified on
   atlas, and the workload and baseline stay frozen (DE45a2: no raised
   baseline, no changed digest).
4. **The repair: one scan per table at open.** The open's recovery
   transaction scanned both tables, and DE15's ownership capture then
   paged both again in the same transaction, before any write (the mirror
   does not exist yet). `scan_graph` now reads both tables once, ascending,
   with the capture's strict paging, and `_capture_async(scanned=)`
   projects those records instead of scanning; the mirror takes the same
   records (no tree round trip). Only the open's recovery passes
   `scanned`; every later capture reads the mirror as before (DE45g2). A
   Storage whose pages break the ascending protocol is now refused at
   open even when no task needs the capture (before, only when one did).
   The repair halves the open's calls and changes only the open's
   recovery transaction, so DE45g2's and DE45g3's results stay. Checked
   with DE45g's unrecorded `sample` on the repaired source: U18 98 and 517
   reads (one and four warm runs), U19 idle 9 reads of 7 rows and no
   whole-table scan at 0, 1, 100 and 1,000 idle conversations (SQLite),
   256 ended tasks leave 0 records, 0 edges and 64 cached (0.84 s), and the
   32-task fanout counts pass (catch-up 0.34–0.36 s, mirror empty after
   idle). DE45g3's document-state cache is not touched. Regression test: 130 tasks (two scan
   pages) in two conversations; the open reads 130 task rows and 2
   conversation rows on Memory and on SQLite after a reopen (260 before
   the repair: both cells fail without it).
5. **Re-measurement.** The next quiet atlas window measures
   `fanout-reopen/sqlite/32` on the build that carries this repair with
   `durable_budget_baselines.py measure` and DE45g's aggregate, as DE45q
   did, together with the two 16 MiB publication cells (Memory needs five
   quiet samples, SQLite has none yet). The earlier candidate sets stay in
   the file; DE45g decides on the newest same-host build.

6. **`de28f-publication/memory/16mib`: counts match the baseline.** DE45q
   took one quiet candidate sample (commit p95 5.08 ms against the
   3.90 ms baseline, peak RSS 1.00x). The cell's p95 is the publishing
   commit, so both builds ran DE45a2's 16 MiB Memory workload with a
   per-thread call counter (`threading.setprofile_all_threads`) and the
   Storage reads enabled only while `session.commit(write)` of each
   publication ran (diagnostic, one run each, studio):

   | 16 MiB Memory, per timed publication commit | Baseline `ae866625` | Candidate |
   | --- | --- | --- |
   | Python calls on the committing thread (eight commits) | 20,409–23,410, median 20,579.5 | 20,415–23,416, median 20,585.5 |
   | calls on other threads during the commit | 0 (415–422 on the main thread's loop in three) | 0 |
   | Storage reads / rows | 1 / 1 (the conversation) | 1 / 1 (the conversation) |
   | delivery p95 to the 16 watchers | 43.1 s | 43.6 s |

   The candidate adds six calls per commit (DE45g2's mirror installation:
   `installed`, `apply`, `_place` and their sorts), and the counts are the
   same at 1 MiB (last commit 23,410 against 23,416), so the commit does
   not grow with the history. No count regression; the single sample's
   1.30x is not explained by work, and five quiet samples on atlas decide
   the cell. No repair, no test: nothing to remove.

Review (Codex `gpt-6.2-sol`, high) of the repair, the test, the receipt
and the records: round 1 CLEAN.

## DE45g6 — the tool result value cap (F6)

**Status: landed on branch evidence (2026-12-15), studio (macOS, arm64).
DE45g-F6 is closed: a tool's result has no length cap, as in Pi. No budget
cell or receipt changes (the cap was never a measured cell).** Code:
`tools/base.py`, `agent/messages.py`, `coding/state.py`,
`tool_result_images.py`, `coding/codemode_runner.py`; regression tests in
`tests/durable/test_tool_output_limits.py` (Memory, SQLite, a SQLite
reopen; native and Pi limits), `tests/test_native_tool_retained_output.py`
(the ordinary executor, both executors), `tests/test_native_tools_base.py`,
`tests/test_native_agent_messages.py` and
`tests/test_native_tool_result_image_normalize.py`.

Decisions:

1. **What Pi does (pin `f9a26365`).** No cap and no refusal. The
   ordinary loop stores a tool's content as it is
   (`packages/agent/src/agent-loop.ts:940-954`,
   `createToolResultMessage`: `content: finalized.result.content ?? []`);
   `AgentToolResult.content` has no length limit
   (`packages/agent/src/types.ts:424-446`). The durable harness bounds a
   settled result with the tool's own output limits, the defaults
   51,200 bytes and 2,000 lines kept from the head
   (`packages/durable/src/harness/tool.ts:346-353` `outputLimits`,
   `packages/durable/src/truncate.ts:12-13`), and adds a `warn`
   diagnostic `truncated` ("Output truncated to its beginning: N lines,
   M bytes dropped") when that cut something
   (`harness/tool.ts:700-701` in `finalResult`, `:764-765` for a
   Harness-written result, `boundContent` at `:1105-1119`, `truncated`
   at `:1031-1041`). So Pi's answer is a truncation with a marker, at the
   tool's limits, never at 65,536 characters.
2. **No storage or protocol limit sits at 65,536.** A durable result is
   one JSON value in a SQLite `BLOB` (1,000,000,000 bytes per value) or a
   Memory tree; the session file has no line limit; the model reads the
   projection, which the 50 KiB window and the diagnostic budget bound
   below 64 KiB whatever the stored result's size. That bound holds before
   a model without image input gets its placeholders: each image becomes
   placeholder text after the projection, as in Pi
   (`convertToLlmWithBlockImages`, the non-vision downgrade), so a result
   with many images may reach such a model as more than 64 KiB of text;
   the former cap used to cut that text. The cap only guarded
   that projection sum, which `tool_progress_values.DIAGNOSTIC_CHARACTERS`
   keeps on its own. So the cap goes, as DE45g3 removed the answer cap
   (F3): from `ToolExecutionResult` (`output_text`), from
   `AgentToolResultMessage` (`content`) and from the canonical transcript
   check of `coding/state.py`.
3. **What the paths do now.** Durable: the result completes; the whole
   text stays the stored fact (DE13b) and the model reads its bound as
   before: native's tail window with `[tool output truncated]`, or for a
   registration with Pi's limits (`OutputLimits(pi=True)`) exactly Pi's
   head window and `truncated` diagnostic; both survive a SQLite reopen.
   Ordinary: the result reaches the model whole, as in Pi's agent loop.
   Existing windows are unchanged (DE45g4 G1, the shell spill, the
   ordinary host's bound of an explicit output beside reported
   diagnostics).
4. **What followed the cap.** The image normalizer kept a hint out when
   it took a result past 64 KiB, and the non-vision and `blockImages`
   placeholders cut a result's text to 64 KiB; both cuts are gone (every
   hint is kept, as in Pi; parity-plan DEV-76 closed). Bounds that
   pipy's own producers keep with a named marker stay as their own
   bounds under `ToolExecutionResult.PRODUCER_TEXT_BOUND` (64 KiB): an
   extension tool's text and error message (DEV-73), an MCP result past
   it, the `tool_search` listing (DEV-77), the ordinary host's
   diagnostics; codemode keeps its 64 KiB text budget (DEV-80). They keep
   the output's beginning and name the cut; lifting them to Pi's
   unbounded text is outside this slice.

Review (Codex `gpt-6.2-sol`, high), one round: ISSUES with two Warnings
and a Suggestion, all wording or tests, fixed without another round (no
behaviour finding): the projection's 64 KiB bound holds before a
text-only model's image placeholders (decision 2); the MCP parity plan's
references to the former limit (DEV-20, DEV-29, section 4.2, the codemode
budget) follow the change; an agent-loop test keeps a result past the
former cap whole through the loop's transcript checks.

## DE45q2 — quiet-window measurements after DE45g5

**Status: measured on atlas (arm64, M5 Max, 18 cores; macOS 27.2.1 until
the reboot at about 22:30 UTC, 27.3 after it) from
2026-12-15 09:00 UTC to 2026-12-16 05:30 UTC with the existing drivers on
main's build `b2e56443` (DE45g5's single open scan, DE45g6's uncapped tool
results; `src` tree `04406ba6`) and the baselines' interpreter (Python
3.15.2, SQLite 3.53.1); no product code changed. DE45g-F5 is closed:
`fanout-reopen/sqlite/32` passes its first set of five quiet samples
(median p95 21.0 ms against the 19.6 ms baseline, 1.07x). The two 16 MiB
publication cells stay `pending-quiet` (Memory: one quiet sample of five;
SQLite: none). DE45f: four more grid cells are measured (19 of 80), none
qualifies, and the verdict stays `retain-d1-if-budgets-pass`: D1 is not
replaced and is retained once the two 16 MiB cells pass. The receipt counts
35 passed, 1 failed (`progress-linearity/memory`, F4's accepted limit) and
2 `pending-quiet`. P43 stays open.**
Raw samples: `budget-acceptance-v1.candidate.samples.jsonl` (DE45g
candidates) and `group-commit-d1-v1.samples.jsonl` (DE45f) under
`tests/fixtures/durable/`, with their aggregates beside them.

Decisions:

1. **DE45q's scheduler and rules, unchanged.** The same private loop
   ([DE45q](#de45q-quiet-window-measurements-on-atlas) decision 1) started
   each sample only with no heavy-slot holder or waiter, no pytest process
   and the 1-minute load at or below the cell's start threshold (1.2 for
   the 32-task fanout, 0.9 for 16 MiB and for DE45f), each one as
   `heavy-slot --exclusive -- timeout N <driver> measure`. DE45g samples
   started only from 19:00 UTC (DE45a2's quiet-host rule); DE45f cells
   started at any time when their estimated duration ended before the next
   boundary. Priority as the brief ordered it: `fanout-reopen/sqlite/32`,
   the Memory and then the SQLite 16 MiB publication cell, then DE45f's
   grid in the driver's order. A cell stopped for the night after three
   samples that did not count.
2. **The reboot.** Atlas rebooted at about 22:30 UTC on 2026-12-15 and
   ended the loop while it waited (no sample was running; the tree was
   clean). The loop restarted at 22:42 UTC with the same rules, its last
   start moved to 05:30 UTC, and it carried the night's samples that did
   not count across the restart, so the three-per-night limit stayed a
   limit per night and not per process. After the reboot the 1-minute load
   stayed between about 1.2 and 6 most of the night (macOS indexing and
   media analysis after the restart, other projects' test runs): the loop
   found a start at 0.9 once (23:47 UTC, the Memory 16 MiB cell, which
   ended noisy at 2.40); its ten-minute readings after the restart never
   went below 1.24. The reboot installed macOS 27.3 (every baseline and
   every earlier sample ran on 27.2.1). Only the 23:47 UTC sample ran on
   27.3, and it is noisy; F5's five samples and all DE45f samples of this
   window ran on 27.2.1. Decision for the next window, as DE45q decision 4
   did for the interpreter: DE45g compares host and build, so the Memory
   16 MiB set keeps pooling this build's quiet samples on atlas, and each
   sample's machine record names its OS. The set's first five may then
   mix 27.2.1 and 27.3; a failed first set is decided by the paired repeat,
   whose five samples all run on 27.3, so the OS mix alone cannot fail the
   cell. The OS change is recorded here, not removed, and no baseline is
   re-measured (DE45a2: no raised baseline).
3. **Candidates on the baselines' interpreter.** The clone's environment
   is Python 3.15.2 with SQLite 3.53.1, the machine record of every DE45a2
   baseline, so DE45q decision 4's interpreter difference does not apply
   to these samples (the earlier `4a9fc012` samples stay in the file as
   another build, counted and not used).
4. **DE45g-F5 closed.** The first five quiet samples of `b2e56443` decide
   the cell, and they pass, so no repeat set is due:

   | `fanout-reopen/sqlite/32`, atlas | Samples (start load) | Median p95 (range) | p95 ratio | Peak RSS ratio | Catch-up |
   | --- | --- | --- | --- | --- | --- |
   | baseline `ae866625` | 5 | 19.6 ms | 1.00 | 1.00 | 0.86 s |
   | candidate `4a9fc012` (DE45q, two sets) | 10 (1.01–1.17) | 25.6 / 25.2 ms (24.7–26.6) | 1.31 / 1.29 | 1.04 | 0.44 s |
   | candidate `b2e56443` (DE45g5) | 5 (0.86–1.19) | 21.0 ms (20.1–21.6) | 1.07 | 1.02 | 0.46 s |

   The limit is 24.5 ms. DE45g5 attributed F5 to the host's state rather
   than to work and removed the open's second scan; the repaired build is
   now within the budget on atlas, and the receipt records F5 as closed
   with these numbers. The 128-task cell (passed by DE45q) was not
   re-measured.
5. **`de28f-publication/memory/16mib`: one quiet sample.** Three starts at
   a load of 0.81–0.90: one quiet (commit p95 5.84 ms, end load 1.62) and
   two noisy (5.75 and 4.78 ms; the load ended at 5.22 and 2.40 from
   outside the slot). The quiet sample is 1.50x the 3.90 ms baseline
   (limit 4.87 ms), peak RSS 1.00x, so the set may fail; DE45g5 found the
   same work per commit on both builds. Five quiet samples decide, then
   the paired repeat if the first set fails.
6. **`de28f-publication/sqlite/16mib`: no start.** It waits behind the
   Memory cell at the same threshold (0.9), and no window opened for it.
7. **DE45f: four more cells, the rule unchanged.** Five samples, four
   quiet (one noisy `three-tools/sqlite/20ms/1` sample ended above a load
   of 2 and was measured again); every control is one batch per call:

   | Cell | g₁..g₅ | Median g | Pairs ≥ 25% | pipy storage-line wait | Pi / pipy time in storage |
   | --- | --- | --- | --- | --- | --- |
   | `three-tools/memory/20ms/1` | 6.4, 6.0, 6.3, 5.4, 5.5% | 6.0% | 0 | 1.40% | 96.5% / 89.2% |
   | `one-tool/sqlite/20ms/1` | 1.9, 0.3, 0.2, 0.7, −0.3% | 0.3% | 0 | 2.79% | 96.4% / 90.0% |
   | `three-tools/sqlite/20ms/1` | 7.0, 7.1, 6.3, 4.3, 5.7% | 6.3% | 0 | 1.35% | 96.4% / 88.7% |
   | `one-tool/memory/0ms/8` | 1.2, −0.1, −2.2, 4.8, −0.9% | −0.1% | 0 | 0.05% | 7.5% / 23.4% |

   These report slow storage and eight conversations; they are not the
   decisive cells and cannot change the decision. Re-applied over all 19
   measured cells, the rule keeps its outcome: neither decisive workload
   qualifies (8.1% and 6.4%, DE45q), no measured cell reaches a median of
   25% or a pipy storage-line wait of 25% (largest 8.3% and 3.1%, both 1-conversation cells of DE45q). The
   verdict stays `retain-d1-if-budgets-pass`: F5 is closed, the accepted
   F4 limit is a documented envelope, and the two 16 MiB cells are the
   budgets still open. 61 cells stay `pending-quiet`.
8. **What stays pending, and why.** `de28f-publication/memory/16mib` (four
   more quiet samples, about 6 minutes each, start at 0.9 or below) and
   `de28f-publication/sqlite/16mib` (five, about 10 minutes each); then D1's
   retention can be recorded. The 61 DE45f grid cells need quiet windows of
   hours (DE45q decision 2). The next quiet atlas window runs the 16 MiB
   cells first.

Review (Codex `gpt-6.2-sol`, high) of the F5 closure in the driver's
findings and the records, one round: ISSUES with one Warning, fixed without
another round (a record, no behaviour finding): the status named macOS
27.2.1 for the whole window, but the reboot installed 27.3 (decision 2 now
records it and how the next window pools the Memory 16 MiB set).

## DE45g7 — the WASI journal-delivery budget cells

**Status: the driver cells, their tests and fixtures landed.
[DE45q6](#de45q6-night-quiet-window-on-atlas) ran the night run:
`wasi-journal-reopen/sqlite/100` has its baseline (5.74 s) and passes
(1.66 s, 0.29x); `wasi-journal-reopen/sqlite/1000` has three of five quiet
baseline samples (about 401–408 s catch-up, two hours per sample; the
third by [DE45q7](#de45q7-second-night-quiet-window-on-atlas)) and stays
`pending-quiet`.** DE45a2 listed "WASI journal
deliveries 100/1,000 after a killed real guest" as pending with owner
DE45g, and DE45h (decision 4) carried it as an open item of P36 and P43.
DE45g7 adds the two relative cells `wasi-journal-reopen/sqlite/100` and
`wasi-journal-reopen/sqlite/1000` to DE45a2's driver
(`scripts/durable_budget_baselines.py`) and to the fanout row of DE45g's
receipt; no file under `src/` changed.
[Reproduction](../durable-reference.md#same-host-budget-baselines-de45a2)

Decisions:

1. **Relative cells beside the fanout cells.** The workload sits in DE45a2's
   driver like every relative cell, with its own workload digest (the
   reopen counts, the statistic and the script text). DE45g's driver maps
   it to the `fanout-wasi` row (`RELATIVE_ROWS`); the DE45a2 pending item
   `fanout-reopen-wasi/journal-deliveries` is gone, because the cells now
   carry its status. The 1.25x rule with the paired repeat, the quiet,
   noisy and overlap rules and the start load rules are DE45a2's and
   DE45g's unchanged. The DE45a2 aggregate gained two `pending-quiet`
   entries; no recorded baseline moved. DE45g's workload digest changed
   (it covers the relative digests and the pending items).
2. **The workload.** A child process runs one durable `codemode` call
   (generation on a fixed provider wire, the installed real pinned
   CPython 3.14.7 WASI guest, a private codemode root) on a new SQLite
   store. Its script makes N sequential `echo` calls, checks every reply
   against its call (`echo <i>`), and then makes one more.
   Right after the commit of the journal that holds the N-th result (the
   guest waits for that result's delivery), the child SIGKILLs the
   guest's process group, then itself, and blocks after the signal. Each
   reopen (one warm-up, ten timed, as the fanout cells) opens a fresh
   copy of the killed file and WAL: open, scheduler open and resume until
   the rerun's barrier passes (`p95_s`, reopen to catch-up: the `idle`
   that acknowledged the N-th replayed result), and until the call's
   outcome is stored (`outcome_s`, median). Peak RSS is `wait4` of the
   sample process, as for every cell. SQLite only: Memory has no reopen.
3. **Correctness of every reopen, or no sample.** Each reopen must deliver
   exactly N journaled results, each once, before the barrier; launch and
   admit nothing before it; launch exactly one call after it; run the
   `echo` tool exactly once (the call past the journal); store the
   uninterrupted output, in which no reply was given to the wrong call;
   and complete the generation. The killed host must
   have had exactly one guest. Any difference fails the sample (exit 1).
   The kill point and the rerun's steps are read through
   `codemode_journal._observe`, the module's seam since DE35b (the
   baseline build has it too).
4. **Baseline build: `ae866625` for both cells.** `ae866625` runs the
   workload unchanged (trials on atlas under a load of 2 to 5, not
   recorded, one timed reopen each): 100 deliveries catch up in 6.3 s
   (whole trial 45 s), 300 in 40.6 s (285 s). At 1,000 it is slow, not
   broken: the killed run took about 50 minutes and one reopen caught up
   in 414 s (outcome 423 s; the trial took 64 minutes with one timed
   reopen), so a full sample of eleven reopens takes about two hours
   and ten minutes under load. The cost is most
   likely DE45g-F2's (not profiled here): before DE45g2 every
   scheduler transaction scans every task, so each of the N nested
   calls (killed run) and each replayed delivery (reopen) pays for all
   earlier ones. No other pre-switch build avoids it (DE45g2 landed
   after the default switch, DE44h), so picking another pre-switch build
   would not help, and a post-switch baseline would not be the
   preregistered comparison. The baseline stays on `ae866625`'s `src`;
   the 1,000 cell's five quiet baseline samples need long exclusive
   slots and may span several quiet windows (the night run takes the
   100 cell first). This is the cost of the preregistered rule, recorded
   here instead of a cheaper workload.
5. **One host per file, one machine record per cell.** Atlas moved from
   macOS 27.2.1 to 27.3 after the 16 cells' baselines, and DE45a2's
   aggregate refused samples of more than one machine record in the file,
   so no new baseline sample could have been aggregated. The aggregate now
   requires one host over the samples in use and one machine record per
   cell; a cell whose record differs from the file's (the first sample in
   use) names its own `machine`. One build per file stays.
6. **Timeouts and start load.** A 100-delivery sample takes about 40 s
   on main and 45 s to a minute on `ae866625`; a 1,000-delivery sample
   about 11 minutes on main and hours on `ae866625` (all under load). The
   night run uses `timeout 900`/`--timeout 840` for the 100 cell,
   `timeout 3600`/`--timeout 3540` for the 1,000 cell on main and
   `timeout 14400`/`--timeout 14340` for it on `ae866625`, and the
   128-task fanout's start load of at most 1.0 for every sample (a
   single-core sample of minutes or hours).
7. **Observed, not judged.** On main the catch-up grows faster than the
   deliveries (trial under a load of 2 to 7: 1.7 s for 100, 35 s for
   1,000, 17 and 35 ms per delivery). The relative rule against the
   pre-switch build decides the cell; a quiet sample that fails it is a
   finding for the night run's report.

8. **A cut WASI sample leaves nothing running.** `measure`'s watchdog
   kills the sample process as before. The WASI killed run (the sample's
   child) watches its parent: once the sample is gone it SIGKILLs
   itself, and its guest, like a reopen's guest, leaves as soon as its
   host's pipes close (about 0.25 s in a probe); one still in its setup
   finishes the setup first (seconds: the killed run compiled and cached
   the module). Review round 2's first
   repair (a process group per sample, killed by the watchdog) was
   withdrawn: signalling a group after its leader is reaped can hit a
   reused id, and the outer `timeout` would no longer reach the sample.
   Round 3's remaining points are not this slice's: the watchdog's
   `kill` racing `wait4` on an exited sample and the fanout seed outliving
   a cut sample are as on main before DE45g7 (pre-existing, unchanged).

**Smoke sample (diagnostic, never counted).** One `measure` per cell on
atlas (2026-12-16, 07:55 and 07:56 UTC, build `c85357ce`, Python 3.15.3,
macOS 27.3), each in `heavy-slot --exclusive`, written to a scratch file
outside the repository: both exited 0 with every reopen's checks held (11
reopens, all deliveries once, no effect before catch-up, one new tool run
each, one killed guest). 100 deliveries: catch-up p95 1.82 s, outcome
1.95 s, peak RSS 133,971,968 B, about 40 s. 1,000 deliveries: catch-up p95
38.6 s, outcome 40.5 s, peak RSS 340,279,296 B, 11 minutes 22 s. Both are
noisy (1-minute load 2.6 to 4.3) and overlapped (a trial of this slice
held another slot), so neither could count, and neither is in a
recorded samples file. Both ran the script's first revision (it summed the
reply lengths); after review round 1 the script checks every reply, and a
third smoke sample of the 100 cell on that revision (08:54 UTC, same
build) held every check again: catch-up p95 1.80 s, outcome 1.92 s, peak
RSS 133,922,816 B (noisy and overlapped as well).

**Night run (baseline, then five quiet candidate samples).** In a quiet
window on atlas (start load at most 1.0, each sample alone in an exclusive
slot, DE45a2's rules), first the baseline in a worktree that holds
`ae866625`'s `src` with the current drivers, on the baselines' Python
3.15.2:

```sh
git -C ~/projects/pipy worktree add --detach /tmp/pipy-de45g7-base origin/main
cd /tmp/pipy-de45g7-base
rm -rf src && git checkout ae866625 -- src && git add -A src
git commit -qm "Measure ae866625's src"   # local only, never pushed
UV_PYTHON=3.15.2 uv sync
# five quiet samples per cell, or three that do not count; 100 first
heavy-slot --exclusive -- timeout 900 .venv/bin/python -I \
  scripts/durable_budget_baselines.py measure --cell wasi-journal-reopen/sqlite/100 \
  --build ae866625 \
  --samples ~/projects/pipy/tests/fixtures/durable/budget-baselines-v1.samples.jsonl \
  --timeout 840
heavy-slot --exclusive -- timeout 14400 .venv/bin/python -I \
  scripts/durable_budget_baselines.py measure --cell wasi-journal-reopen/sqlite/1000 \
  --build ae866625 \
  --samples ~/projects/pipy/tests/fixtures/durable/budget-baselines-v1.samples.jsonl \
  --timeout 14340
```

Then, in the main clone on the candidate (`<main>` is the integrated
commit; its `src` must be the checkout's):

```sh
heavy-slot --exclusive -- timeout 3600 .venv/bin/python -I \
  scripts/durable_budget_baselines.py measure --cell wasi-journal-reopen/sqlite/1000 \
  --build <main> \
  --samples tests/fixtures/durable/budget-acceptance-v1.candidate.samples.jsonl \
  --timeout 3540   # /100: timeout 900, --timeout 840; five quiet samples each
uv run python -I scripts/durable_budget_baselines.py aggregate \
  --samples tests/fixtures/durable/budget-baselines-v1.samples.jsonl \
  --out tests/fixtures/durable/budget-baselines-v1.json
uv run python -I scripts/durable_budget_acceptance.py aggregate
uv run python -I scripts/durable_budget_baselines.py check \
  --samples tests/fixtures/durable/budget-baselines-v1.samples.jsonl \
  --baselines tests/fixtures/durable/budget-baselines-v1.json
uv run python -I scripts/durable_budget_acceptance.py check
```

The baseline samples go into the clone's samples file (the worktree's
`measure` writes there by path), then `aggregate` runs once in the clone.
A failed first candidate set makes the cell `repeat-due` until a second
full set of five decides.

**Tests.** `test_budget_baselines` (the two cells, their digest, the
baseline statistic on synthetic samples, the per-cell machine record and
the workload at three deliveries with the real guest),
`test_budget_acceptance` (the relative rule with the paired repeat on
synthetic samples, the receipt's two `pending-quiet` cells, the new
workload digest) and `test_de45h_reconciliation` (P36's deferred cell names
both cells; the open item is `pending-quiet`). Without the driver change
the new tests fail (the acceptance module does not collect, five baseline
tests fail).


## DE45q6 — night quiet window on atlas

**Status: measured on atlas (arm64, M5 Max, 18 cores, macOS 27.3) from
2026-12-16 14:31 UTC to 2026-12-17 05:32 UTC with the existing drivers;
no product code changed. Both 16 MiB publication cells pass:
`de28f-publication/memory/16mib` by its paired repeat (median commit p95
4.84 ms against the 3.90 ms baseline, 1.24x; the first set was 5.03 ms,
1.29x) and `de28f-publication/sqlite/16mib` by its first set (12.39 ms
against 11.02 ms, 1.12x), peak RSS 1.00x on both. So DE45g's budgets
pass and D1 is recorded as retained (DE45q's verdict
`retain-d1-if-budgets-pass`). The WASI cell `wasi-journal-reopen/sqlite/100`
has its baseline on `ae866625` (5.74 s) and passes (1.66 s, 0.29x);
`wasi-journal-reopen/sqlite/1000` has two of five quiet baseline
samples (402.6 s catch-up p95, about two hours per sample) and stays
`pending-quiet`. DE45f: 11 more grid cells are measured
(30 of 80), none qualifies. The receipt counts 38 passed, 1
failed (`progress-linearity/memory`, F4's accepted limit) and 1
`pending-quiet`. P43 stays open.**
Raw samples: `budget-baselines-v1.samples.jsonl` (DE45a2 baselines),
`budget-acceptance-v1.candidate.samples.jsonl` (DE45g candidates) and
`group-commit-d1-v1.samples.jsonl` (DE45f) under `tests/fixtures/durable/`,
with their aggregates beside them.

Decisions:

1. **DE45q's scheduler and rules, unchanged.** A private loop (not in the
   repository) started each sample only with no heavy-slot holder or
   waiter, no pytest process and the 1-minute load at or below the
   cell's start threshold (0.9 for the 16 MiB cells and DE45f, 1.0 for
   the WASI cells, DE45g7 decision 6), each one as
   `heavy-slot --exclusive -- timeout N <driver> measure` with DE45g7's
   timeouts. DE45a2 and DE45g samples started only from 19:00 UTC;
   DE45f cells started before that only when their estimated duration
   ended before 19:00, and at night only when no cell of steps 1 to 4
   could start. Priority as the brief ordered it: Memory 16 MiB, SQLite
   16 MiB, the WASI 100 baseline and candidates, the WASI 1,000 baseline
   (a start only while its estimated end, the previous sample's
   duration, stayed before 06:30 UTC), then DE45f's grid in the driver's
   order. A WASI 100 sample (one to two minutes) could take a window
   between 0.9 and 1.0 ahead of a 16 MiB cell. A cell stopped for the
   night after three samples that did not count; none reached three. No
   sample started after 05:30 UTC.
2. **The candidate build is named `b2e56443`.** The branch base on main
   (`0c2ee263`, batch 83 with DE45h4) carries `src` tree `04406ba6`, the
   tree of DE45q2's build `b2e56443` (no `src` change since). `measure`
   checks that the named build's `src` tree is the checkout's, and the
   receipt pools only samples of one named build, so naming `b2e56443`
   keeps DE45q2's one quiet Memory 16 MiB sample in the set (the brief's
   four missing samples) and measures exactly the same product.
   Candidates and baselines ran on the baselines' interpreter (Python
   3.15.2, SQLite 3.53.1).
3. **Memory 16 MiB: decided by the paired repeat.** The first set of five
   (DE45q2's 2026-12-15 sample on macOS 27.2.1 and four of this window on
   27.3; 5.84, 4.75, 5.03, 4.93 and 5.11 ms) has a median of 5.03 ms,
   1.29x the 3.90 ms baseline (limit 4.87 ms), so the cell was
   `repeat-due`. The second set (all on macOS 27.3; 5.07, 4.81, 3.89,
   5.20 and 4.84 ms) decides: median 4.84 ms, 1.24x, passed. Peak RSS
   3.48 GB in both sets (1.00x). Both sets stay in the file. As DE45q2
   decision 2 set out, the repeat ran wholly on 27.3, so the OS change did
   not decide the cell. The margin is small (0.7%); DE45g5 found the same
   work per commit on both builds, and the first set's excess is within
   the spread of single samples (3.89 to 5.84 ms).
4. **SQLite 16 MiB: first set passes.** Five quiet samples (start load
   0.82–0.88, end 1.22–1.69): 12.39, 12.84, 12.55, 10.89 and 11.06 ms,
   median 12.39 ms against 11.02 ms (limit 13.77 ms), 1.12x; delivery to
   the 16 watchers 58.1 s (baseline 57.6 s), mounting 55.0 s, peak RSS
   3.99 GB (1.00x).
5. **D1 is retained.** DE45f's rule retains D1 when no workload qualifies
   and DE45g's budgets pass. Neither decisive workload qualifies (DE45q:
   8.1% and 6.4%), F5 is closed (DE45q2), F4 is an accepted limit with a
   documented envelope (DE45g4), and the two 16 MiB cells pass now; the
   driver's verdict stays `retain-d1-if-budgets-pass`, and this record
   turns it into retained. The WASI 1,000 cell is still pending; it was
   added to the fanout row after DE45q tied the retention to the 16 MiB
   cells (DE45g7), it measures journal replay and not the storage line,
   and so it cannot change D1: should it fail, it is a scoped repair of
   the replay path, not a group-commit design.
6. **WASI 100: baseline, then five candidate samples.** Baseline in a
   worktree holding `ae866625`'s `src` with the current drivers
   (DE45g7's procedure, in this slice's own clone): six samples,
   19:26–20:17 UTC, the first noisy and overlapped (the coordinator's
   batch gate started during it, end load 3.62), then five quiet (start
   0.95–1.00): catch-up p95 5.74 s, outcome 6.15 s, peak RSS 134,250,496 B.
   Candidate (`b2e56443`): five quiet samples (20:23–21:02 UTC, start
   0.95–1.00): catch-up p95 1.66 s (1.63–1.67), outcome 1.77 s, peak RSS
   134,529,024 B; 0.29x and 1.00x, passed. Every reopen of every sample
   held DE45g7's checks (each journaled result delivered once, nothing
   launched before the barrier, one new tool run).
7. **WASI 1,000: the baseline is the long pole.** Two quiet baseline samples on `ae866625`
   (00:54–02:59 and 03:04–05:08 UTC, start load 0.98 and 0.95, end 1.33
   and 1.27): catch-up p95 402.6 s and 400.8 s, outcome 409.9 s and
   407.5 s, peak RSS 454,328,320 and 456,589,312 B. Each sample ran 2 h
   5 min (the killed run with 1,000 nested calls, then eleven reopens),
   so the night's last start that could end by 06:30 UTC was at 04:25. The cell
   gets no candidate sample before its baseline exists (DE45a2), so it
   stays `pending-quiet`; at about two hours per baseline sample the
   remaining three need further quiet nights (DE45g7's commands
   unchanged).
8. **DE45f: more grid cells, the rule unchanged.** Eleven cells at eight
   conversations (0, 1 and 4 ms on Memory and SQLite; one noisy
   `three-tools/memory/1ms/8` sample ended at a load of 2.37 and was
   measured again), every control one batch per call with the oracle's
   useful work. At 0 ms the median gain is 1.4% to 19.6% with no
   qualifying pair and a pipy storage-line wait of 0.03–0.16%. With an
   injected 1 or 4 ms per storage call Pi's grouping pays: median gains
   of 87% to 121%, all five pairs above 25%, Pi in storage for 81–88% of
   its run time. pipy waits for the line while its holder is in storage
   for only 0.34–0.83% of run time (storage is 54–74% of its time, but
   its jobs barely queue behind each other), so none qualifies: the
   fixed rule needs both. These cells report slow storage and are not
   decisive; the decision rests on the local-SQLite 32-conversation
   cells. 30 of 80 cells are measured; 50 stay `pending-quiet` (the
   four 8-conversation cells at 20 ms and every cell with 32 or more
   conversations except the two decisive ones).
9. **Tests that read the record.** `test_budget_acceptance` and
   `test_budget_baselines` pinned the WASI cells as unmeasured; they now
   read the recorded state (the 100 cell a baseline that passes, the
   1,000 cell pending with fewer than five quiet baseline samples and no
   candidate sample). The DE45h reconciliation resolves P28's deferred
   cells as passed (P28 `holds-with-declared-differences` again) and keeps
   P01, P36 and P43 open on the remaining DE45f grid cells and the
   1,000-delivery cell.

**Checks.** On the recorded fixtures: `durable_budget_baselines.py check`
(`baselines: OK`), `durable_budget_acceptance.py check` (`receipt: OK`),
`durable_parity_inventory.py check --pi-source` (documents and pin OK);
the receipt, baseline, group-commit, reconciliation and inventory test
files 256 passed; `tests -k "manifest or inventory or abi or coverage or
receipt or reconciliation"` 1932 passed (`-n 2`); the four repo-wide
guards 176 passed; `just docs-build` clean. The two changed tests fail on
the fixtures before this slice and pass five times on these. Manifests
rehashed for the changed docs and CHANGELOG. No driver changed, so no
review ran (pure measurement record, as the brief ordered).


## DE45q7 — second night quiet window on atlas

**Status: measured on atlas (arm64, M5 Max, 18 cores, macOS 27.3, Python
3.15.2, SQLite 3.53.1) from 2026-12-17 06:13 UTC to 2026-12-18 05:14 UTC
with the existing drivers; no product code changed.
`wasi-journal-reopen/sqlite/1000` got four baseline samples on
`ae866625`: one quiet (catch-up p95 408.1 s) and three noisy (each ended
at a 1-minute load just above 2), so it has three of five quiet baseline
samples, no candidate sample, and stays `pending-quiet`. DE45f: 17 more
grid cells are measured (47 of 80), none qualifies; 33 stay
`pending-quiet`. The receipt still counts 38 passed, 1 failed
(`progress-linearity/memory`, F4's accepted limit) and 1
`pending-quiet`. P01, P36 and P43 stay open.**
Raw samples: `budget-baselines-v1.samples.jsonl` and
`group-commit-d1-v1.samples.jsonl` under `tests/fixtures/durable/`, with
their aggregates beside them.

Decisions:

1. **DE45q6's scheduler and rules, unchanged.** A private loop (not in the
   repository) started each sample only with no heavy-slot holder or
   waiter, no pytest process and a 1-minute load at or below the cell's
   start threshold (1.0 for the WASI cell, 0.9 for DE45f). The loop
   checked the load again inside the exclusive slot and left without a
   sample above the threshold. Each sample ran as
   `heavy-slot --exclusive -- timeout N <driver> measure` with DE45g7's
   timeouts (`timeout 14400`/`--timeout 14340` for the baseline,
   `3600`/`3540` for a candidate). WASI 1,000 samples started only from
   19:00 UTC (DE45a2's quiet-evening rule) and only while their
   estimated end (the previous sample's duration, about 2 h 5 min) stayed
   before 05:30 UTC. DE45f cells took only windows that were too short for
   a 1,000 sample: by day, when their estimate (times 1.6 for the
   three-tool runs' longer duration) ended before 19:00 UTC; at night,
   when no 1,000 sample could start. A cell stopped after three samples
   that did not count; the WASI baseline reached that with its third
   noisy sample, at the same time as the night's last start time. No
   sample started after 05:30 UTC.
2. **The candidate build would have been `dd1809cb`.** `src` changed since
   `0c2ee263`: DE25e (batch 84) changed the scheduler, `tool_recovery`
   and the round lane, which is the replay path the 1,000 cell measures.
   A candidate sample on DE45q6's `b2e56443` would judge a `src` that is
   no longer on main, and DE45h voids acceptance after a code change. So
   the candidate is the branch base on main, `dd1809cb` (batch 85, `src`
   tree `64a93b44`). The receipt pools candidates per cell, so the
   already decided cells keep their builds (`4a9fc012` or `b2e56443`).
   The 1,000 cell
   got no candidate sample before its baseline is complete (DE45a2), so
   the build is named, not yet measured. **Open point for the
   coordinator:** the 100 cell passed on `b2e56443` (0.29x), before
   DE25e. A five-sample re-run on main (about 10 minutes) would put both
   WASI cells on one build. This brief did not order that run, so it was
   not made.
3. **WASI 1,000 baseline: one quiet sample of four.** Samples on
   `ae866625` (2 h 4–5 min each, start load 0.76–0.90):
   19:21–21:25 UTC noisy (end 2.48, catch-up p95 395.5 s),
   22:27–00:32 quiet (end 1.24; catch-up p95 408.1 s, outcome 408.9 s,
   peak RSS 460,357,632 B), 00:54–02:59 noisy (end 2.05, 410.8 s),
   03:09–05:14 noisy (end 2.07, 403.2 s). Every sample held DE45g7's
   checks (exit 0). With DE45q6's two quiet samples (402.6 s and
   400.8 s) the cell has three of five. The sample adds one busy core.
   With the host's own night load at about 1.1–1.5, a two-hour sample
   that starts at 0.9 ends close to 2. Three of this night's four samples
   crossed that line by 0.05 to 0.48. The noisy samples stay in the raw
   file and do not count, and the rule is not relaxed. The remaining two
   quiet baseline samples, then five quiet candidate samples (about 10
   to 15 minutes each on main), need further nights. A night with
   DE45q6's background load (end loads of 1.27–1.33) takes two
   baseline samples and the candidate set.
4. **DE45f: 17 more grid cells, the rule unchanged.** Twenty samples, 17
   quiet; two noisy (`one-tool/sqlite/20ms/8` and
   `three-tools/memory/0ms/32`, measured again) and one overlapped
   (`one-tool/memory/4ms/32`, another heavy-slot command beside it,
   measured again). Measured: the four 8-conversation cells at 20 ms; at
   32 conversations every cell at 0 ms on Memory, at 1 and 4 ms on both
   backends, and `one-tool/memory/20ms/32`; at 64 conversations both
   Memory cells at 0 ms. Every control is one batch per call with the
   oracle's useful work. At 0 ms Pi's median gain is −0.1% to 1.4%, no
   pair qualifies, and Pi spends 9% of its run time in storage. With an
   injected 1, 4 or 20 ms per storage call, Pi's grouping pays: median
   gains of 91% to 658%, all five pairs above 25%, Pi in storage for
   63–96% of its run time. pipy's storage-line wait (waiting for the line
   while its holder is in storage) stays between 0.007% and 10.0% of run
   time. The highest is `three-tools/*/20ms/8`, at 9.9–10.0%. The
   one-tool cells stay at or below 1.1%. So none qualifies: the fixed
   rule needs both conditions. These cells ran on `dd1809cb`'s `src` (with
   DE25e: a parallel round's three tool calls now run concurrently, so
   more of pipy's jobs queue for the line at once). DE45q6's three-tool
   cells at 8 conversations and 1 or 4 ms showed 0.34–0.45% on the
   earlier `src`. The decisive cells keep their DE45q measurement on the
   earlier build. `three-tools/memory/0ms/32`, the nearest measured
   neighbour on the DE25e build, waits 0.7%, far from 25%, so D1 stays
   retained. 33 cells stay `pending-quiet`: the three 20 ms cells at 32
   conversations other than `one-tool/memory`, every 64-conversation
   cell except the two Memory 0 ms cells, and every 128-conversation
   cell. Several need quiet windows longer than one night (a 128-cell at
   4 or 20 ms is estimated at 5 to 17 hours).
5. **Tests unchanged.** `test_budget_baselines` and
   `test_budget_acceptance` read the 1,000 cell as pending with fewer than
   five quiet baseline samples and no candidate sample, and that still
   holds. The reconciliation keeps P01, P36 and P43 open with updated
   counts.

**Checks.** On the recorded fixtures: `durable_budget_baselines.py check`
(`baselines: OK`), `durable_budget_acceptance.py check` (`receipt: OK`),
`durable_parity_inventory.py check` (documents OK); the receipt,
baseline, budget, group-commit, reconciliation and inventory test files
503 passed; `tests -k "manifest or inventory or abi or coverage or
receipt or reconciliation"` 1932 passed (`-n 2`); the four repo-wide
guards 176 passed; ruff, mypy and `just docs-build` clean. Manifests
rehashed for the changed docs and CHANGELOG. No driver and no test
changed, so no review ran in the measuring run (pure measurement record,
as its brief ordered). The batch 86 integration review (2026-12-22)
corrected three statements in decisions 2 and 4; no measurement or result
changed.

## DE45h — close on the delivered revision

Reconcile the row-by-row receipts with `tests/fixtures/durable/coverage.json`,
the plan, evidence ledger, parity-gap dispositions and release notes.
Require all P IDs exactly once, every in-scope bridge obligation evidenced,
each difference scoped and every required negative control sensitive to
its mutation (lost field, repeated effect, post-abort write, stale head).
Run the full pinned reference chain in fresh private roots plus the full
native suite, architecture guards, docs and public compatibility gates on
the same integrated SHA. Include Linux/macOS PTY evidence, supported host
Pythons and the real pinned guest. A skip needs a scoped platform decision
and the portable counterpart; a missing required comparison remains OPEN.

The final record names the pin/tree, tested main SHA, manifests, actual
commands/platforms, results, timing tables, D1 decision and independent
Opus verdict. The coordinator confirms the delivered ref against that SHA
and records the integration gates locally. A subsequent code change
invalidates final acceptance until the affected cases and integrated gates
pass again. Only then record DE45 and P01–P43 complete.

### DE45h status and final record (2026-12-16)

**Status: reconciled on branch evidence; DE45 and P01–P43 are not
complete.** Every P ID is reconciled once and every in-scope bridge row is
evidenced. The three gaps DE45c left to DE45h are closed. A required
negative control that could not see its mutation was repaired (DE45h-F1).
What stays OPEN, and what closes it, is listed
[below](#what-stays-open). `coverage.json` is unchanged: every P row and
DE45 stay `OPEN`, and the reconciliation test refuses `LANDED` for any of
them while an open item remains.

**Tested revision.** Base `60f85073` (main, batch 80 with the DE45q2
results). This slice adds tests, one fixture and docs; no file under `src/`
changed. So the tested `src` tree is `04406ba6`, the tree of DE45q2's
measured build `b2e56443`. This record does not pin a branch commit,
because the coordinator cherry-picks. The coordinator records here the
integrated main SHA and the results of its atlas batch gate on that SHA
(full native suite, architecture guards, docs and public compatibility
gates): **integrated SHA `c85357ceab807d8df22c5c63752a546a3a6ed7d0`**
(batch 81, which carries DE45h2). The coordinator's atlas batch gate 81 on
that SHA: **32200 passed, 29 skipped**; `just docs-build` on the same tree
(studio, DE45h3): no issues. The pinned reference chain and the Linux PTY
modules ran on that SHA in [DE45h3](#de45h3-pinned-reference-chain-and-linux-pty-on-the-integrated-sha).
[DE45h4](#de45h4-repair-of-de45h3-f1-and-the-chains-on-atlas) repaired
DE45h3-F1 in `scripts/` on batch 82 (`6d0ba342`), and the DE45b/c/d chains
then passed whole on atlas on that revision. The coordinator's gate must
run on the integrated revision that carries the repair.
Pin: `@earendil-works/pi-durable` 1.5.0, commit
`f9a26365568127461c47a07a37dcb42c140a3ac5`, tree
`b7734e15f2c1a10846284f77034a2214746a4da6`; Node 26.13.0 / npm 11.20.0
(the reference runner's `RUNTIME`).

**Manifests and receipts (SHA-256 on the tested tree).** No hash-pinned
manifest changed (`rehash.py`: nothing to update).

| File | SHA-256 |
| --- | --- |
| `tests/fixtures/durable/de45h-reconciliation-v1.json` | `4a1a22692bd86fa47f3e04f632c62c4836c6df42923f2495a51c208c60567221` |
| `tests/fixtures/durable/de45b-receipt-v1.json` | `f3cb87fd191dc38852c8a3230a08305e83b672c6977d051c1102bafe867adb64` |
| `tests/fixtures/durable/de45c-receipt-v1.json` | `8ce74a0563831c91366d83870f46256c632ed40a20b558a7250b2cc4dd0b9c0a` |
| `tests/fixtures/durable/de45d-receipt-v1.json` | `e3b664a1af31b4a6cf6b607f8b2bccde0aadc2479f54afd7c3166844719ceba3` |
| `tests/fixtures/durable/budget-acceptance-v1.json` (DE45g) | `dbf8f91250325bc8d586d8a473bc48ce16eab0277711fd51634b9a9b3c3f78c9` |
| `tests/fixtures/durable/group-commit-d1-v1.json` (DE45f) | `f916bcf9d37c3dd3f28dca747b5ca5a5207f687fdfeab289692e6b53da58f282` |
| `tests/fixtures/durable/parity-inventory-v1.json` (DE45a) | `272323825c951b4a551da06bb3d7b69d1aa7bcfecfcb958e23b6a4d6859204de` |
| `tests/fixtures/durable/coverage.json` | `9f9b6c154d4ae001baf33b8fd4a39cdc11cbd07d0e73f8afbf0bc3e8ed07f7cd` |

**Reconciliation.** `tests/fixtures/durable/de45h-reconciliation-v1.json`
holds the rows that have no receipt of their own: P41 and P42 (DE45e) and
P43 (DE45f/g). It also holds the DE45h closures, the resolution of every
deferred budget cell and every DE45a2 pending item, the index of required
negative controls and the open items. `tests/durable/test_de45h_reconciliation.py`
enforces the following ([reproduction](../durable-reference.md#de45h-reconciliation-and-final-record)):

| Check | Result |
| --- | --- |
| P IDs | 43 rows, each exactly once (DE45b 14, DE45c 16, DE45d 10, DE45e 2, DE45g 1), equal to the worksheet, the plan matrix and `coverage.json`, each in the slice the worksheet assigns |
| Verdicts | One reconciled verdict per P ID. `open` for P01, P16, P17, P36 and P43 (P22 until DE25e closed its overlap gap, P28 until DE45q6 passed its 16 MiB cells, P41 until DE45h3 closed Linux PTY), because a remaining gap or an open item names each of them. P24 and P26 hold after their closures. Every other row keeps its receipt's verdict, and the test enforces both directions. No receipt row carries a `limits` entry |
| Bridge | Every included U row is named by a row it belongs to. U56 (read-only access, DE43) by P41 and P42; U18/U19 by P29 and P43. No row names an excluded U row or one that is not its own. The seven X rows stay excluded with their DE45a reasons |
| Differences | Each one names an existing source, a reason and an owner. DE45b's three pinned divergence files match their SHA-256 and give a reason for every item |
| Gaps | Each receipt gap is closed by a DE45h closure that names existing tests, or is carried by an open item of the same kind |
| Deferred cells | DE03d1 and DE27f budgets passed (DE45g). U58 progress: SQLite passes; Memory fails only F4's accepted CPU-ratio check, and F4 is `accepted` (DE45g4). The DE28f 4 and 16 MiB cells passed (16 MiB since DE45q6), and D1 is retained; P01's deferred item stays open on the remaining DE45f grid cells. P36's journal-delivery cell is open (the 100 cell passed, the 1,000 cell is `pending-quiet`) |
| DE45a2 pending | `fanout-reopen-wasi/journal-deliveries` is open (since DE45g7 the cells `wasi-journal-reopen/sqlite/100` and `/1000`, `pending-quiet`; P36's deferred cell names them). DE38: no cell is due, because the preregistered P43 workloads have no DE38 row and DE45d audits P39's model children. DE44h is resolved: the switch landed, DE45e audited P41/P42 under it, and the frozen baseline file names no cell for it |
| Negative controls | Each of the four required mutations has existing control tests whose module applies the mutation. Lost field: DE45b `lost-field`, DE45c `lost field` (also in every reading), DE45e2 `lost partial`. Repeated effect: DE45b `repeated-effect`, DE45c `repeated effect`, DE45e2 `second request`. Post-abort write: the four new DE45e2 abort-mark controls, plus DE45c `write after the cut`. Stale head: DE45b `stale-head`, DE45c `stale head`, DE45e2 `stale task head`. Each control test asserts that the unmutated reading passes and every mutated one fails |

Mutating the fixture makes the test fail: dropping a row, the U56 names, a
closure, a control's key or an open item each fails it.

**Closures of the DE45h-owned gaps.**

| Row | Gap | Decision and evidence |
| --- | --- | --- |
| **P16** | Pi's provider-session and system-order cache e2e cases | Both pinned cases are live-only (`skipIf` without credentials). Their offline observations are already ported: `test_de44g_live_receipt::test_cache_and_session_identity_on_the_wire` (one session key on every turn and in the session header, kept across processes, new per child) and `test_context_derivation::test_a_system_message_that_only_user_messages_precede_leads` (#10542: the system message leads). The cache-hit ratios need credentials and join the row's `pending-live` gap. |
| **P24** | Model selection through a changed registration | Pi's `resolveAgent` takes the model only from the stored `pi.agent` (`harness/agent.ts`); a registration never selects one. New: `test_registry_agent_reopen::test_model_selection_follows_the_stored_agent_through_registry_changes` installs, replaces, uninstalls and reinstalls extensions, with a model written, changed and cleared between those steps. It reads both agents from a fresh Session on Memory and SQLite: the model follows the store and the tools follow the registry. |
| **P26** | In-flight generation handover | Pi (`examples/09-registry-reload.ts`): a phase that already started keeps its snapshot, and the next phase uses the new code. New: `test_agent_generation::test_a_reload_during_a_request_hands_over_at_the_next_request` reloads the registry while the first request is in flight. That request keeps the old tools and sections, its tool call runs once, and the request after the tool round offers the replacement's (Memory and SQLite). Installing the replacement before the run makes it fail. |

**Finding DE45h-F1 (repaired here).** The abort-mark cut of DE45e2
compared the writer's final projection with the reader's, but did not
compare it with the state the mark allows. A write batch, a task write or
a run entry after the mark therefore passed the comparison whenever every
reading after the cut agreed on it. Only a work phase was seen, through
the dispatch count. The new control
`test_de45e2_progress_cuts::test_a_post_abort_write_fails_the_comparison`
failed on the unrepaired check (`write batch after the mark passed the
comparison`). The point now also checks the writer's final projection:

- before the mark's COMMIT, no batch was written and the tasks are the
  reopened ones;
- after it, exactly six one-write batches ran, a running record and an
  aborted record for leaf, child and parent;
- every other field of the tasks is the reopened one, the unregistered
  task is untouched, and no conversation has an entry.

All four mutations now fail the comparison, and every DE45e2 case passes.
This is a test fix only; no product behaviour was involved.

**Commands and platforms.** Atlas: macOS 27.3, arm64 (M5 Max), on the
tested tree.

| Step | Command | Result |
| --- | --- | --- |
| Inventory against the pin | `uv run python scripts/durable_parity_inventory.py check --pi-source /Users/jochen/src/pi-mono` | `documents: OK`, `pin f9a263655681: OK` (exit 0) |
| Pinned reference chain | `uv run python scripts/durable_pi_comparison.py acceptance --pi-source /Users/jochen/src/pi-mono --output <fresh private root>/runs/parent` | exit 2, `REFERENCE EVIDENCE INVALID: Runtime version drift: node`. Atlas has Node v26.15.0 / npm 11.21.3 (Homebrew), not the pinned v26.13.0 / 11.20.0, and this slice installs nothing from the network. The DE45b/c/d phases need this acceptance, so none ran. DE45h3 ran the chain on studio with the official Node v26.13.0 on `c85357ce`: DE45b all PASS; finding DE45h3-F1 and a host blocker kept it open ([DE45h3](#de45h3-pinned-reference-chain-and-linux-pty-on-the-integrated-sha)). DE45h4 repaired F1 and ran the three chains on atlas with the same verified Node: every step and all 18 fresh-process attests exit 0, so the chain is **closed** ([DE45h4](#de45h4-repair-of-de45h3-f1-and-the-chains-on-atlas)) |
| Docs | `just docs-build` | no issues |
| Host Pythons with the real pinned guest | `PIPY_PI_SOURCE=… UV_OFFLINE=1 uv run --isolated --python <v> pytest -q tests/durable/test_codemode_journal_fixture.py tests/durable/test_codemode_replay_fixture.py` | 53 passed on each of 3.11.15, 3.12.15, 3.13.12, 3.14.10 and 3.15.3 (pin checks included) |
| PTY (macOS) | `heavy-slot -- uv run pytest -q -n 2 tests/durable/test_tui_process.py tests/durable/test_cli_lifecycle.py tests/durable/test_cli_shared_io.py tests/durable/test_default_entry_point_audit.py` | 45 passed (90 s) |
| PTY (Linux) | DE45h3: the four PTY modules above on `c85357ce` in a Linux container (`python:3.14` pinned by digest, aarch64, kernel 6.8.0) | **45 passed, 0 skipped** (113 s), the same count as macOS: closed ([DE45h3](#de45h3-pinned-reference-chain-and-linux-pty-on-the-integrated-sha)) |
| Affected tests and guards | the four changed or new test modules, the DE45b/c/d receipt tests, `test_parity_inventory`, `test_pi_comparison_coverage`, the architecture, god-file, extension-generation and details guards (`-n 2`) | 834 passed |

**Timing tables (carried, not re-measured).** DE45g relative cells on
atlas ([DE45q](#de45q-quiet-window-measurements-on-atlas),
[DE45q2](#de45q2-quiet-window-measurements-after-de45g5),
[DE45q6](#de45q6-night-quiet-window-on-atlas),
[DE45q7](#de45q7-second-night-quiet-window-on-atlas)): the receipt counts 38
passed, 1 failed (`progress-linearity/memory`, F4's accepted limit) and 1
`pending-quiet`.

| Cell (atlas) | Baseline | Candidate | Ratio (limit 1.25) | State |
| --- | --- | --- | --- | --- |
| `fanout-reopen/sqlite/32` (p95, five quiet samples) | 19.6 ms | 21.0 ms (`b2e56443`) | 1.07 | passed, F5 closed |
| `de28f-publication/memory/16mib` (commit p95) | 3.90 ms | 5.03 ms (first set), 4.84 ms (paired repeat, deciding) | 1.29, 1.24 | passed (DE45q6) |
| `de28f-publication/sqlite/16mib` (commit p95) | 11.02 ms | 12.39 ms | 1.12 | passed (DE45q6) |
| `wasi-journal-reopen/sqlite/100` (catch-up p95) | 5.74 s | 1.66 s | 0.29 | passed (DE45q6) |
| `wasi-journal-reopen/sqlite/1000` (catch-up p95) | 3 of 5 baseline samples (402.6 s, 400.8 s, 408.1 s; DE45q7 added one quiet and three noisy) | none (no baseline yet; build `dd1809cb` named, DE45q7 decision 2) | — | `pending-quiet` |

DE45f (D1): the decisive cells give a median gain of 8.1% (one tool) and
6.4% (three tools), with no qualifying pair. pipy waits on the storage
line for 0.06% and 0.03% of run time. 47 of 80 grid cells are measured
and none qualifies (pipy's storage-line wait at most 10.0%, DE45q7); 33
are `pending-quiet`.

**D1 decision: retained** (DE45q6). The driver's verdict
`retain-d1-if-budgets-pass` holds, and DE45g's budgets pass since the two
16 MiB cells passed ([DE45q6](#de45q6-night-quiet-window-on-atlas)
decision 5). Accepted envelope
and deviations carried as declared differences of P43: F4's per-partial
document term, the extension, MCP, `tool_search` and codemode producers'
own 64 KiB text bounds (DE45g6), and the superlinear remainder of ending
many live tasks at once (DE45g2).

**Decisions taken in DE45h.**

1. **The reconciliation is a fixture plus a test**, as the DE45b–d
   receipts are. The rows that have receipts are not copied, so a later
   receipt change is reconciled without editing two files.
2. **P16's e2e cases are live evidence.** Their offline parts already
   have native tests, so the evidence gap closes. Their cache-hit ratios
   join the live path, which needs credentials.
3. **P24's "model selection" is the stored agent's model.** A Pi
   registration has no model field, so the observable is that registry
   changes never move the model.
4. **The journal-delivery budget cell is an open evidence item (DE45g7).**
   DE45a2 listed it as pending with owner DE45g, but no driver cell or
   baseline was ever added. Without it, P36's deferred cell and P43 cannot
   pass.
5. **The reference chain is not run on another runtime.** The runner's
   strict `RUNTIME` check refuses Node v26.15.0, and relaxing it is not
   allowed. It stays OPEN until the pinned Node is available. DE45h3 ran
   it with the official tarball on studio; F1 and a host blocker kept it
   open. DE45h4 repaired F1 and ran it whole on atlas with the same
   verified tarball, which closed it.
6. **The evidence ledger is not edited.** DE45c decision 2 asked DE45h to
   answer the ledger's "native fork accounting" note for P19/P31. That
   ledger section belongs to pinned coverage rows, so the answer lives
   here instead: `test_de45c_fork_usage` replays Pi's `fork-usage`
   observations (empty fork buckets, separate totals) on Memory, SQLite
   and reopened SQLite, and DE45c-R2/R5 settle tool usage.

#### What stays OPEN

| Item | Rows | Kind | Closes by |
| --- | --- | --- | --- |
| One supported live path (start, stream, kill, reopen, tool, retry, cancel) and the two live cache e2e hit ratios | P16, P17 | pending-live | The owner runs it with provider credentials on the delivered revision and records it |
| The remaining 33 of 80 DE45f grid cells (reported slow storage, not decisive; DE45q7 measured 17 more, none qualifying). DE45q6 passed both 16 MiB cells and recorded D1 as retained, so P28 is no longer named | P01, P43 | pending-quiet | Quiet atlas windows of hours (start load ≤ 0.9) measure them |
| WASI journal deliveries 1,000 after a killed real guest (`wasi-journal-reopen/sqlite/1000`, [DE45g7](#de45g7-the-wasi-journal-delivery-budget-cells)); the 100 cell passed in [DE45q6](#de45q6-night-quiet-window-on-atlas) | P36, P43 | pending-quiet | Two more quiet baseline samples on `ae866625`'s `src` (three of five taken, about two hours each; DE45q7's night gave one quiet and three noisy), then five quiet candidate samples on main (`dd1809cb` or a later build with the same `src`; the paired repeat if a first set fails) |
| Integrated gates | all | evidence | Recorded for `c85357ce` (gate 81: 32200 passed, 29 skipped; docs build clean), for `0c2ee263`, the integrated revision carrying DE45h4's F1 repair (gate 83: 32211 passed), and for `ba7b905e` with DE25e (gate 84: 32243 passed, 29 skipped). The coordinator's gate on the delivered revision that closes the last open item is recorded here |

Overlapping execution of a parallel round's calls (P22) is no longer
listed: DE25e runs a parallel round's calls concurrently (bound 8,
declared) and `test_round_lane` shows the overlap, out-of-order
completions in the call-order view, a held call's siblings running beside
it and every SIGKILL interleaving; the DE45c receipt's P22 row now holds
with the bound, the call-order live tool events and the one-at-a-time
rounds of awaited child conversations as its declared differences. The full
pinned reference chain is no longer listed: DE45h4 repaired
DE45h3-F1 and the DE45b/c/d chains passed whole on atlas
([DE45h4](#de45h4-repair-of-de45h3-f1-and-the-chains-on-atlas)).
A later code change invalidates acceptance until the affected cases and
the integrated gates pass again. DE45 and P01–P43 are recorded complete
only after every item above is closed.

**Independent verdict (Opus).** One fresh-context review, Claude review
harness, `claude-opus-5-5` at high effort, account katharina, 2026-12-16.
It reviewed the whole DE45 delivery from base `60f85073`: this slice's
diff and final record, with the DE45 spec, the DE45b–d receipts and the
DE45a worksheet as context. It is a same-family review: the worker is
Claude too. **Verdict: ISSUES**, with one Warning and one Suggestion and
no behaviour finding. Both were accepted and repaired without another
round, because neither says the product does something wrong:

- **Warning.** The reconciliation recorded no verdict a row has after
  DE45h. P24 and P26 kept the DE45c receipt's `open`, and P41 was
  `holds-with-declared-differences` although the Linux PTY item names it.
  Repaired: one reconciled verdict per P ID in the fixture, checked in
  both directions, and the DE45c table points at the closures.
- **Suggestion.** The accepted-limit branch only checked that the
  `accepted` key exists, and DE45d's `limits` lists were not read.
  Repaired: F4 must be `accepted: true`, and a failed cell may fail only
  `accepted_checks`. Every receipt's `limits` list must be empty.

### DE45h3 — pinned reference chain and Linux PTY on the integrated SHA

**Status: evidence recorded (2026-12-16).** Linux PTY is closed. The
pinned reference chain ran whole on the integrated SHA and stayed open for
one finding (DE45h3-F1) and one host blocker. Both are closed by
[DE45h4](#de45h4-repair-of-de45h3-f1-and-the-chains-on-atlas): F1 is
repaired, and on atlas the chains pass whole, including Pi's `fs.watch`
cases. No file under `src/` or
`scripts/` changed, and no check was relaxed; the runner's strict
`RUNTIME` check passed on the pinned Node.

**Revision and runtime.** Main `c85357ceab807d8df22c5c63752a546a3a6ed7d0`
(batch 81, gate 81 on atlas: 32200 passed, 29 skipped), clean tree. Host
studio: macOS (Darwin 27.2.0), arm64. Node is the official
`node-v26.13.0-darwin-arm64.tar.gz`, extracted fresh from the archived
copy. Its SHA-256
`d38bd5e5a2ddce6bbb5ce45e46e208337da4d51fffe611e567fd32073d6439f6`
matches nodejs.org's `SHASUMS256.txt` for v26.13.0. With its `bin` first
on `PATH`: `node --version` v26.13.0, `npm --version` 11.20.0. Pin
`f9a26365`. Each acceptance ran `npm ci --ignore-scripts` from the pinned
lockfile against the registry, into an empty private npm cache
(286 packages).

**Commands.** The DE45b, DE45c and DE45d recipes of
[durable-reference.md](../durable-reference.md#de45b-audit-receipt) as
written, each chain under its own fresh parent from
`mktemp -d /tmp/pipy-de45<x>.XXXXXX`, plus each phase's `attest()` in its
own fresh Python process. Every root was resolved with `pwd -P` first
(`/private/tmp/...`): `attest()` compares the run's recorded paths
exactly, so a root given as `/tmp/...` fails its identity check
("Acceptance invocation identity drift"). The table is the second, resolved run
(08:15–08:26 UTC). The first run under `/tmp` gave the same phase
results.

| Chain | Steps | Result | Time |
| --- | --- | --- | --- |
| DE45b | acceptance, reference, `kernel-memory-v1` and `durable-abort-v1` traces, storage, memory (+compare), session guard (+compare), session commit (+compare), SQLite, documents, session checkpoints, task creation, task runtime, definition publication, failed-migration orphan, restart policy, ordinary owned live, migration, `storage-jsonl-v1`, inventory; `attest()` of the eight `run` phases that have one | **all 31 exit 0**; traces `TRACE EQUAL`; inventory `documents: OK`, `pin f9a263655681: OK` | 293 s |
| DE45c | acceptance, reference, six traces, checkpoint, generation, tool, interrupted, details, headless, reporting, definition publication, env conformance, inventory; `attest()` of the eight phases | 23 of 26 exit 0. The headless, details, reporting and interrupted attests DE45c-R1 recorded pass. **`env-conformance-suite-v1` exits 1** (host blocker below). The checkpoint and generation attests fail with "native producer drift" (F1's pattern; DE45c never attested them in a fresh process) | 229 s |
| DE45d | acceptance, reference, `env-conformance-v1` trace, completed, reporting, env line scan, env conformance, coding tools, tool search, codemode output, codemode models, telemetry, inventory; `attest()` of completed and reporting | 13 of 15 exit 0. The reporting attest passes. **The completed attest fails (DE45h3-F1)**, and **`env-conformance-suite-v1` exits 1** (host blocker) | 132 s |

**Finding DE45h3-F1 (harness; no product behaviour; repaired in [DE45h4](#de45h4-repair-of-de45h3-f1-and-the-chains-on-atlas)).** The completed
phase (`completed-projection-b-v1`) runs and exits 0, but its
`attest(output, acceptance)` in a fresh process, which DE45d recorded as
passing, now fails:

```text
durable_reference_contract.EvidenceError: Completed native producer drift
```

The run records 187 `pipy_harness` modules and the fresh process loads
186. The missing one is `src/pipy_harness/native/local_shell_record.py`,
with the same bytes on both sides. DE44zl (`cc78b4a8`, 2026-12-13, after
DE45d's base `6548526f`) imports it lazily in
`durable_product_api.py`, `native/durable/product_binding.py` and
`native/session_children.py`. `durable_completed_comparison.attest` still
demands that the recorded map equal the loaded modules exactly. It lacks
the shared rule of DE45b-F1 and DE45c-R1: the record may add the run's
lazy imports, and must hold every loaded module, stay in the closure and
match the current bytes. The checkpoint (7 modules, among them `inbox.py`
and `fork_context.py`) and generation (`inspection_read.py`) attests fail
the same way. DE45c recorded neither as a fresh-process attest, so
neither is part of a recorded chain, but the repair should cover all
three. As the brief requires, nothing is fixed here; DE45h4 repaired
all four phases that compared for equality (with the tool phase).

**Host blocker: `env-conformance-suite-v1` on studio.** This Pi-side-only
phase runs Pi's own env conformance suite on the pinned snapshot and
compares it with `env-conformance-suite-v1.expected.json`. All
`node-polling` cases pass. One to three of the native `fs.watch` cases
fail, a different set on each run:

- 8: "watch reports a missing file's creation, changes, replacement and
  removal"
- 10: "watch follows directories created together with their contents"
- 11: "watch keeps watching a path whose parent is renamed and recreated"
- 14: "watch follows a directory replaced at the same path"

Each failure has the form `No change reported <path>; got []`. Seven runs
all failed, with roots under `/tmp`, `/private/tmp` and the workspace
folder, so the failure does not depend on the path. Each phase took
30–97 s, where DE45c/d's archived studio runs took 6 s and passed.
Studio's `fseventsd` was at about 100% CPU (up 12 days) with load 8–10,
so FSEvents delivery was late and the watch cases timed out. This is not
a pipy behaviour, and the phase's native side is unchanged since DE45d.
It was not retried elsewhere, because atlas has no pinned Node. The
verified tarball can be copied there.

**Fixture and manifests.** `de45h-reconciliation-v1.json` drops the
`linux-pty` open item, gives P41 its receipt verdict
(`holds-with-declared-differences`), and rewrites the reference-chain and
integrated-gates items with their blockers. Its SHA-256 is now
`059b63af55d34bba8c6bd312f07d0524a340af33a728a83c3e7925250a7238dc`.
`coverage.json` is unchanged (`9f9b6c15…`), so every P row and DE45 stay
`OPEN`. The 18 manifests that pin `CHANGELOG.md` and
`docs/durable-reference.md` were rehashed.

**Linux PTY (P41), closed.** The repository tree `git archive c85357ce`
was mounted read-only into a container and extracted to a tmpfs. The
image is `python:3.14`, pinned as
`python@sha256:6e0ded1be251c2867fe9707635a10ba2ea53a32b34f54a5dbb5abfd173309803`
(Debian 13.8, Python 3.14.11, the gates' 3.14 line). It ran on colima
0.10.3 / Docker 29.2.1: Linux 6.8.0-100-generic aarch64. `uv 0.11.16`,
the version CI pins, was installed with `pip install uv==0.11.16`, then
`uv sync --locked --all-groups` with `UV_PYTHON_DOWNLOADS=never`. Then:

```sh
PIPY_TEST_WORKERS=2 uv run pytest -q -p no:cacheprovider -n 2 -rs \
  tests/durable/test_tui_process.py tests/durable/test_cli_lifecycle.py \
  tests/durable/test_cli_shared_io.py tests/durable/test_default_entry_point_audit.py
```

**45 passed, 0 skipped** in 113 s, the same 45 cases as the macOS run.
The modules' only skip condition is Windows. A first attempt on
`python:3.14-slim` ran against the container's overlay root and failed
for two reasons, both environmental. The store refuses `overlay` ("Unsupported
filesystem for a durable store: overlay is not a supported local
filesystem"), which is the documented allowlist. And the slim image has no
`ps`. Running from a tmpfs (an allowed filesystem) on the full image
removed both. The reproduction is in
[durable-reference.md](../durable-reference.md#de45h-reconciliation-and-final-record).

Decisions taken in DE45h3:

1. **The chain ran on studio, not atlas.** Only studio has the pinned
   Node, from the archived official tarball, which was checked again
   against nodejs.org. The runner's `RUNTIME` check needs it.
2. **Every attestable phase was attested in a fresh process.** The
   recorded chains require only some of these attests: DE45b-F1's task
   runtime, DE45c-R1's four and DE45d's two. Attesting every phase that
   has an `attest()` costs seconds and found F1's siblings.
3. **The env-conformance failures are a host blocker, not a finding.**
   Only Pi's own native-watcher cases fail, nondeterministically, while
   `fseventsd` is saturated, and every polling case passes. The chain
   stays OPEN until it passes whole on one host.
4. **Linux PTY runs from tmpfs.** The durable store's filesystem allowlist
   is product behaviour, and overlay is not on it. tmpfs is, and a CI
   runner's ext4 checkout would be too.
5. **Integrated gates stay OPEN.** Gate 81 is recorded for `c85357ce`. The
   F1 repair changes `scripts/`, so the delivered revision is a later one
   and needs its own gate.

### DE45h4 — repair of DE45h3-F1 and the chains on atlas

**Status: landed on branch evidence (2026-12-16).** DE45h3-F1 is
repaired, and the DE45b, DE45c and DE45d chains pass whole on atlas on
the repaired revision, each phase's `attest()` in its own fresh process
included. The pinned reference chain is closed. The integrated gates stay
open until the coordinator's gate runs on the integrated revision that
carries this repair. No file under `src/` changed, and no check was
relaxed.

**Cause.** The completed run records its loaded `pipy_harness` modules
after the native run. DE44zl imports
`src/pipy_harness/native/local_shell_record.py` lazily, so the run records
187 modules, while a fresh attest process imports only the phase script
and loads 186. `attest()` demanded that the two maps be equal. The
checkpoint (7 lazily imported modules, among them `inbox.py` and
`fork_context.py`) and generation (`inspection_read.py`) phases compared
the same way. The tool phase has no lazy import today but compared the
same way too.

**Repair.** The rule of DE45b-F1 and DE45c-R1, as one shared check
`check_native_modules(recorded, loaded, closure, label)` in
`scripts/durable_checkpoint_comparison.py`. That script is the root of the
checkpoint → generation → tool → completed load chain, and the four phases
call the check at run and in `attest()`:

- each recorded module is a `src/pipy_harness/*.py` module inside the
  phase closure, with its current bytes;
- the record holds every module the attesting process loaded, with the
  same bytes;
- it may add the modules the run imported lazily. At run, `loaded` is the
  map taken before the native run.

A module outside the closure, one with changed bytes, a closure file that
is not a source module, and a loaded module missing from the record still
fail. There is no allow-list. The lazily imported producer modules are part
of the attested set, and their bytes are checked like every other module's.

**Regression tests (fail without the repair).**

| Test | Without the repair |
| --- | --- |
| `test_completed_comparison::test_fresh_attest_accepts_the_runs_lazy_local_shell_record`: a producer process runs `native()`, a fresh process only imports the script; `local_shell_record.py` is in the first map only. `attest()` itself (the steps before the module check stubbed) passes with the fresh map, and refuses a missing, a drifted and an outside entry | `EvidenceError: Completed native producer drift`, the error of DE45h3-F1 |
| `test_completed_comparison::test_shared_producer_check_refuses_what_the_run_cannot_have_imported`: every refusal of the shared check, among them a module the attester loaded that the record lacks | the shared check does not exist |
| `test_checkpoint_comparison` and `test_generation_comparison::test_fresh_attest_accepts_the_runs_lazy_producer_imports`: the same producer/fresh pair, with `inbox.py`/`fork_context.py` and `inspection_read.py` lazy | the shared check does not exist |
| `test_tool_comparison::test_actual_producer_record_holds_the_fresh_pure_import_native_map` (was `…_have_identical_native_maps`): the shared rule instead of equality, plus a missing entry | the shared check does not exist |

**Chains on atlas.** Host atlas, macOS 27.3 (26C62), arm64 (Apple M5
Max). `fseventsd` was idle (0.0% CPU) and the load average was below 3.
Revision: this slice's repair commit on main `6d0ba342` (batch 82, DE45h3
and DE45g7), clean tree. Node is the official
`node-v26.13.0-darwin-arm64.tar.gz`, copied from studio's archive. Its
SHA-256 `d38bd5e5a2ddce6bbb5ce45e46e208337da4d51fffe611e567fd32073d6439f6`
matches nodejs.org's `SHASUMS256.txt` for v26.13.0. It was extracted into
the worker folder with its `bin` first on `PATH`: `node --version`
v26.13.0, `npm --version` 11.20.0. Pin `f9a26365`. Each acceptance ran
`npm ci --ignore-scripts` from the pinned lockfile into an empty private
npm cache (286 packages). The DE45b, DE45c and DE45d recipes of
[durable-reference.md](../durable-reference.md#de45b-audit-receipt) ran
as written, each under its own fresh parent from
`mktemp -d /tmp/pipy-de45<x>.XXXXXX`, resolved with `pwd -P`. Every phase
that has an `attest()` was then attested in its own fresh Python process
(13:43–13:51 UTC, through `heavy-slot`).

| Chain | Steps | Result | Time |
| --- | --- | --- | --- |
| DE45b | acceptance, reference, 2 traces, storage, memory (+compare), guard (+compare), commit (+compare), SQLite, documents, session checkpoints, the seven task phases, `storage-jsonl-v1`, inventory; 8 attests | **31 of 31 exit 0**; `TRACE EQUAL`; inventory `documents: OK`, `pin f9a263655681: OK` | 229 s |
| DE45c | acceptance, reference, 6 traces, checkpoint, generation, tool, interrupted, details, headless, reporting, definition publication, env conformance, inventory; 8 attests | **26 of 26 exit 0**. The checkpoint and generation attests that failed in DE45h3 pass. `env-conformance-suite-v1`: `equal: true` in 5 s | 162 s |
| DE45d | acceptance, reference, `env-conformance-v1` trace, completed, reporting, env line scan, env conformance, coding tools, tool search, codemode output, codemode models, telemetry, inventory; attests of completed and reporting | **15 of 15 exit 0**. **The completed attest passes** (DE45h3-F1 closed). `env-conformance-suite-v1`: `equal: true` | 68 s |

No step wrote to stderr. Pi's `fs.watch` cases pass on atlas. This
confirms that the DE45h3 failures were studio's saturated `fseventsd`,
not a pipy behaviour.

**Fixture and manifests.** `de45h-reconciliation-v1.json` drops the
`reference-chain` open item. Its `integrated-gates` item now names the
revision that carries this repair. Its SHA-256 is now
`518f320c513d610909cc864b5ba76c762a3dbc4340365635f8b87afcdb700e71`.
`coverage.json` is unchanged, so every P row and DE45 stay `OPEN`. The
manifests whose closures hold the four phase scripts, their tests,
`CHANGELOG.md` or the changed docs were rehashed. No receipt changed: the
DE45b–d receipts pin the revisions their phases ran on, and those runs
stay valid.

Decisions taken in DE45h4:

1. **The shared check lives in the checkpoint script.** That script is the
   root of the four phases, as `durable_headless_comparison.py` is for
   DE45c-R1. The DE45b task-runtime check stays separate (DE45c-R1
   decision 2), so the DE45b task-runtime manifest and receipt keep their
   phase script.
2. **The tool phase is repaired too.** It has no lazy import today, but
   it compared for equality. The next lazy import would have broken its
   attest the same way.
3. **Each phase passes its own `require`.** Each phase script loads its
   parents as separate module instances. An error raised with the
   checkpoint's `EvidenceError` would escape the completed phase's
   `main()`, which catches only its own, and end with a traceback
   instead of exit 2. The tests assert the phase's own class.
4. **The chain ran on atlas.** The verified tarball was copied from
   studio, and atlas's `fseventsd` was idle. The recipes were not
   changed.

**Review.** Codex `gpt-6.2-sol`, effort high, round 1 against base
`6d0ba342`: **ISSUES**, one Warning and no behaviour finding. The plan
and the status table still named DE45h3-F1 as an open blocker. That is
the record update of this slice, made without another round.
