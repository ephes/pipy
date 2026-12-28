# Native durable execution implementation plan

Status: **execution authorized; DE01 and DE02 with all children landed;
DE03a/b/c/d1/d2 and cumulative DE03d/DE03 landed; DE04a, DE04b1a, DE04b1b2 and DE04b1b1 LANDED; DE04/DE04b/DE04b1b/DE04b1b3 LANDED, DE04b1b3a and DE04b1b3b LANDED (owner policy266 resolved: persisted value); DE32a LANDED, DE32 IN_PROGRESS, DE32b OPEN; DE06a/DE06b and cumulative DE06 LANDED; DE07/DE08/DE09/DE10/DE11/DE12 LANDED**,
2026-10-24; retargeted to literal Pi durable release 1.5.0 on 2026-11-03 and to the
current release, 1.12.0, on 2026-12-28 (section 7). Authored
by GPT-6.1 Sol at high effort. The owner authorized the DE00–DE45 campaign after
the planning handoff. The final plan review returned **ISSUES, Suggestions only**;
its two wording suggestions were applied before the frozen handoff. This is not
a CLEAN review. The [evidence ledger](2026-10-19-durable-execution-evidence.md)
records provenance and current gates. This work order does not enable a feature,
change a product default or claim that an acceptance row already passes. Each
implementation slice still requires its own independent CLEAN review.

## 1. Goal, reference and scope

Deliver **full useful Python execution parity with Pi durable release 1.5.0** at
`f9a26365568127461c47a07a37dcb42c140a3ac5`, through native pipy (owner decision 2026-11-03; since 2026-12-28 the target is release 1.12.0 and the [1.12 bridge](2026-12-28-durable-release-1.12-bridge.md) holds the difference). This is the literal release, not postrelease HEAD. The [1.5 bridge](2026-11-03-durable-release-1.5-bridge.md) classifies every change since release 1.4.0, orders the bridge slices and records deviation D1, a Session line held through storage. Earlier targets were 1.3.0 and then release 1.4.0 at `4a080252f06caf63a525d7873c5d94d3c23887e0` (owner decision 2026-10-29); the [1.4 release delta](2026-10-29-durable-release-1.4-bridge.md) preserves earlier 1.3 evidence, and its required checkpoint policies, open P16 ClientIdentity and future CodeMode Store64 obligations carry over. The original
[upstream audit](2026-10-19-durable-upstream-audit.md) inventories its published
surfaces, source locations and tests, including telemetry and host capabilities.
The target is the durable package and the provider/codemode/environment behavior
it needs, **not every feature of every pi-mono package**. Updates after this ref
need a separate delta audit and owner scope decision.

The owner's first priority remains controlled continuation of one native run
after terminal/process death. **Milestone A** delivers that first. It is not a
permanent deferral of queues, streaming, extensions, cancellation, compaction,
subagents, Python codemode or native product integration. The entire matrix in
section 4 is the finish condition. Earlier MCP/codemode exclusions do not silently
exclude a feature now published by the durable target: durable codemode model
catalog/classification/image globals are explicitly included below.

Execution parity means the same observable guarantees and useful operations for
Python callers and pipy users: admission, committed history/state, scheduling,
recovery, uncertainty, cancellation/ownership, queues, usage, configuration,
plugins/tools and observation. Names may follow Python conventions. A TypeScript
class or token does not require a Python class of the same name, but every
behavior must have a supported Python operation, conformance evidence and docs.
No TypeScript runtime, Pi CLI wrapper, alternate coding-agent CLI, or subprocess
bridge may become the product execution path.

### Explicit scope boundaries

| Boundary | Decision and rationale |
| --- | --- |
| TypeScript syntax/types | Python API and Python WASI codemode, not TS syntax, branded numbers, structural typing, `Promise` or Vitest compatibility. Port observable semantics and finite value fidelity, not language machinery. |
| Chord | Support atomic typed JSON documents, histories, forks, operations, convergent state/watch semantics and bounded caches. Chord wire encoding, its JS tracker implementation and general remote CRDT collaboration are not required. Python operation encoding is versioned and conformance-tested. |
| Cloudflare/Node adapters | Local memory, SQLite and portable JSONL semantics are included. Node bindings, Cloudflare Durable Objects/alarms/D1, Workers bundling and Photon loading APIs are excluded platform implementations. Portable wake/timer/env/storage/image interfaces remain included so those hosts can be added later. No distributed ownership or multi-machine lease claim. |
| Experimental durable TUI | Removed upstream at the pinned ref; historical `5609b0d6c` is integration evidence only. No pixel layout, keymap or resurrected server/client stack requirement. Native pipy TUI queue/progress/reopen/subagent/task inspection and existing tree workflows remain included. |
| Provider/model breadth | Preserve the existing native provider set and exact replay fields; test all canonical/wire families offline. Add deferred and codemode paid operations for capable providers with explicit unsupported capability results elsewhere. Do not rebuild all pi-ai providers/catalog operations unrelated to durable execution. |
| Operating systems | Product acceptance targets current supported Linux/macOS/Python versions. PowerShell is exposed where an executable/environment capability exists, with fake env conformance on every host; Windows process-host support remains separate from durable parity. No silent claim of Windows runtime recovery. |
| External effects | No universal exactly-once guarantee. Safe replay needs an actual tool contract. Unsafe interrupted work returns an explicitly uncertain interrupted result at full parity; remote billing/completion/cancellation and orphan processes may remain uncertain. |
| Compatibility | Existing native CLI/TUI/SDK/RPC and tree behavior are part of adoption. Byte-compatible Pi databases/JSONL, import of Pi raw transcripts, and compatibility/deprecation aliases for old pipy-only APIs are not required. Existing pipy data receives an explicit supported migration/export path. |

These are proposed scope decisions made explicit for review, not unexplained
missing matrix rows. If the owner requires Cloudflare deployment, TS guest
scripts, Windows process hosting or Pi binary storage compatibility, revise the
plan and effort before implementation; none can be labeled parity by implication.

## 2. Evidence and initial state

Before editing the plan, the entire uncommitted worktree was captured through a
**temporary Git index** in baseline commit
`16e65c41c25ed6b4495d5356a3ce8d3b30ba8a63`. It is protected from garbage
collection by the named **local, non-branch** ref
`refs/pipy/baselines/durable-2026-10-19`, which must resolve to that exact commit.
The real index and `main` ref were unchanged; the baseline ref is not pushed. It contains the existing changes in `CHANGELOG.md`, `docs/backlog.md`,
`docs/harness-spec.md`, the two prototype docs, `scripts/durable_prototype/`, and
the two prototype test modules. This preserves provenance; it is not a landed
commit or permission to stage unrelated work.

The [prototype](../durable-prototype.md) and
[real-loop spike](../durable-loop-integration.md) establish admission/result
atomicity, one owner, safe replay/unsafe blocking, rich finite canonical values,
usage reconstruction and commit-before-completed-message observation. The second
uses the real `AgentLoop` with existing product request/tool/session adapters.
It does **not** prove arbitrary callbacks replay safely. Its active resume reruns
preparation, control flow, policies, normalization and queue callbacks. Those are
pure/fixed in the experiment. It suppresses partials, live usage, lifecycle and
progress; source hashes refuse upgrades rather than migrate them.

The production `CodingProductSessionCoordinator` currently mutates live state
before synchronous persistence; JSONL trees are transcripts, not schedulers.
`session_controller.py` and the input queue own in-memory claims.
`ProviderTurnExecutor` has bounded in-call retries, not persisted sleep phases.
Python codemode has a pinned CPython-on-WASI runtime and branch store, but no
persisted deterministic recovery journal. Existing per-call `CustomEntry`
records alone cannot recover a partially executed script.

Summary-safe archive `list` and targeted `search durable` were inspected before
planning. They corroborate these bounded experiments and previous persistence
ownership work; no raw transcript bodies were used. A new intentional partial
planning record stores summary-safe decisions, roles, review and verification
outcomes outside git.

## 3. Architecture and invariants

### 3.1 One runtime owner and one store authority

Add a native package, provisionally `src/pipy_harness/native/durable/`, for
records/codecs, storage, session mutation, documents, task runtime, scheduler,
submissions and views. Names are proposed seams, not a demand for an oversized
framework. Reuse canonical message/request/tool values, provider transports,
argument validation, native capabilities, budgets and existing policy functions.

The durable scheduler owns **progress**, including the generation/tool tasks and
their phase checkpoints. The existing synchronous loop stays usable for the
current non-durable product while adoption proceeds. Extract shared pure
preparation/classification/round-policy functions as needed; do not maintain two
independent policy implementations. Replaying the whole synchronous loop remains
a useful reference fixture, not the mandated final scheduler. A hook, queue,
compaction or child lifetime must not be smuggled through a receipt adapter that
reruns untracked external effects.

For a durable session, one canonical local path has one process owner holding a
persistent OS lock through opening, execution, joining and closing. Protect
in-process readers/writers with the same mutation authority; a DB lock alone
does not guard Python object graphs. Resolve aliases before admission. Lock
content is diagnostic metadata, never the sole ownership proof. A crashed
process releases the lock; no age-only lease stealing while old code runs.
Migrations, compaction, registry reservations and operator resolutions share this
line. Unsupported shared filesystems fail explicitly; no distributed guarantee.

**SQLite is the sole product authority for the initial durable mode.** Entries,
control, documents, tasks, submissions, usage and publication sequence commit
there. JSONL transcript export is a derived, regenerable snapshot and is never
an independently appended product writer. Later portable JSONL is an alternative
complete backend selected once per session, not a mirror beside SQLite.
The metadata-only `pipy-session` archive remains a separate optional workflow
record and cannot drive product recovery.

Milestone A has an explicit capability allowlist: a new single-run session,
completed-message observation, inspect, controlled resume/resolution and close.
Until their owning slices land, durable sessions disable automatic/overflow
compaction and reject manual compaction, tree/fork/clone/reset/handoff, queued
steer/follow-up, extension message injection and any other unsupported product
operation with an actionable unsupported-capability error **before accepting
input or creating effects**. Overflow fails the bounded run visibly; it cannot
invoke the legacy compactor. No operation may fall back to JSONL persistence,
a volatile queue claim or the non-durable runtime. Later slices enable each
capability only when its durable admission/state transitions and tests exist.

### 3.2 Commit, ownership, publication and failure

1. A single session mutation line spans admission, detached candidate creation,
   validation/preparation, backend commit settlement, in-memory adoption and
   publication enqueue. Readers cannot see a candidate. Every field's reader and
   writer, including close, abort, registry-driven scheduling and observers,
   follows this authority; check-then-mutate outside it is invalid. Release 1.5 group commit is not adopted: the line stays held through storage (1.5 bridge deviation D1).
2. Entries/IDs are immutable and never reused; commit sequences strictly
   increase. One transaction atomically covers all table/document/control and
   usage changes. Drafts expire at callback settlement and inputs/outputs detach
   mutable containers. Table reads after the first table write reject; document
   read-your-writes remains available.
3. No provider/tool/process/network/human effect runs on the mutation line.
   Durable intent commits first, then the external effect executes off-line,
   then result/control/usage settle together. The runtime cannot atomically
   commit a filesystem or remote side effect with SQLite.
4. All **published** messages, partials, progress, queues, usage, graph and
   lifecycle facts come from committed state. Milestone A publishes only
   completed messages/outcomes and documents that limit. Full parity adds
   committed throttled streaming; release 1.5 shows that progress before Storage stores it, through deferred commits (spec §4.1, DE26). An observer may coalesce updates or receive
   a fact again on reconnect; stable sequence/entity keys permit dedupe.
   Exactly-once callbacks across external acknowledgement loss are not promised.
5. Backend errors and internal adoption/reconciliation errors seal the session,
   stop new work and publication, abort/join invocations and require reopen.
   A thrown acknowledgement may have committed. Request IDs reconcile that
   ambiguity. Invalid/cancelled read exceptions stay scoped as in the reference;
   preparation/hook validation failures before backend admission roll back.
   "Stop publication" means later publications: as in the reference
   (`session.ts` 806–817), a failure an internal commit listener raises still
   lets the current publication reach its remaining listeners, and the durable
   triggering commit resolves. Release 1.5 adds durability receipts: a commit stored before its storage call rejects is published and then rejects (R15-3).
6. Close seals reservation/admission, lets admitted commits settle and joins
   invocation work before backend/lock release. Close is resumable shutdown;
   durable abort is a separate state transition. A noncooperative child requires
   process containment or a truthful blocker, never premature owner release.

Python spellings recorded before the first Session code (2026-10-21):

- Asyncio cancellation of an `acommit` caller (DE02b2b) reaches the running
  callback, unlike the reference's abort signal. Before backend admission it is
  the callback's own failure and rolls the commit back; once the callback
  settles, settlement is owned work that caller cancellation cannot cut. Only an
  explicit cancel view is the reference abort signal.
- Raw-base no-op suppression (DE02b2a) compares the prepared value with the
  loaded one. The reference's op-based rule, under which a structural no-op such
  as shift then unshift still writes and publishes a delta
  (`session-documents.test.ts` 190), is a cumulative DE04/DE27 obligation, not a
  dropped DE02b requirement.

### 3.3 Versioning, identity and uncertain effects

Persist format/schema, document/task definitions and checkpoint codec versions.
Reject newer versions, migrate supported older versions atomically and preserve
unavailable definitions. Schema migration owns the same lock and is restartable;
read-only historical document migration does not rewrite history. Use semantic
compatibility/version rules, not a permanent hash of every source file. The
initial capability allowlist can conservatively pin adapter versions until
migrations exist. Terminal history/inspection stays readable without credentials
or execution compatibility; resuming active work checks compatibility first.

Pinned identity covers provider/API/model/thinking, provider conversation/cache
session identity, stable call/request/task IDs, workspace namespace and canonical
path, execution environment, task/tool/extension versions, request preparation,
pricing/budget interpretation and relevant configuration. Credentials are
resolved from the existing auth boundary at invocation time and never persisted;
secret headers and tokens do not enter checkpoints. Semantic request headers or
metadata need a redacted reconstructable representation or a refusal to resume,
not accidental credential storage. A workspace identity is not a file snapshot.

Tool intent stores **prepared final arguments**, schema/policy/implementation
identity and nested parent/key before execution. Recovery executes only when
stored policy **and** currently resolved policy both permit replay and the
version contract still accepts the call. Reads may observe changed files only
if they had no committed result; committed results are reused exactly.
Native general write/edit/bash/MCP/extension calls default unsafe absent a
specific documented replay or idempotency protocol.

Milestone A exposes unsafe uncertainty as durable blocked work. Its inspect
operation reports the phase and possible effect without fabricated success.
DE13 changes the default interrupted path for top-level **model-issued tool
calls** to a durable `interrupted` error result containing committed partial
output/details/diagnostics, then lets the model continue. DE24 adds equivalent
interrupted-error continuation for nested tool calls once keyed nested identity
and results exist. Provider generations follow P17's partial/reissue contract,
not this unsafe-tool path. Neither DE13 nor DE24 reexecutes the unsafe tool call.
The uncertainty marker and attempts remain inspectable. An explicit recovery command may record
abandon/interrupted, attach a verifiable tool-specific receipt, or authorize a
**new** invocation after an explicit duplicate-effect warning. It cannot silently
flip an old attempt to success, mutate history, or use a manual SQL edit as an
API. Decisions are immutable, deduplicated and serialized with completion/abort;
one owner cannot resolve an attempt while another still runs. No universal
receipt verifier is assumed.

### 3.4 Task and extension contracts

Tasks persist versioned input/checkpoint/memos/outcomes, not Python frames. Start
with sequential generation/tool phases for Milestone A, then add the complete
pending/running/waiting/sleeping/completing/terminal state machine. Reopen
reconciles without dispatch; missing definitions/migration failures block rather
than discard work, and release 1.5 restart limits end the task visibly instead of parking it (R15-2). Definition replacement hands over only
at a phase boundary; running work keeps its snapshot. Persisted progress resets
restart counts; document chatter alone does not.

History ancestry and lifetime ownership are separate immutable edges. Ordinary
owned work drains before terminal settlement; background tasks are traversal
boundaries. Cancellation marks commit before signalling, abort handlers run
bottom-up, held failure outcomes cascade and fail-fast joins respect their wait
policy. In-memory wait cancellation does not abort shared tasks. Admission and
terminal/abort checks must use the final candidate records in one transaction.

Pure policy/request transforms may be recomputed against their pinned inputs.
The durable extension API follows upstream composition and failure semantics:
`beforeRequest`, `afterResponse`, `onYield`, `beforeTool`, `afterTool`,
`afterTools`, `beforeCompact`, ordered tools/sections/wrappers and first-writer
memos. Such callbacks may rerun before the consuming commit; **a receipt around
an arbitrary hook does not make its side effects replay-safe**. Durable extension
docs require external work to become an explicit task/tool with its own policy
or accept at-least-once hook behavior. Existing unrestricted extension hooks are
not automatically enrolled: classify and adapt each boundary; fail closed for
unsupported recovery effects in Milestone A, then provide documented durable
semantics during registry/hook adoption. Reload pins an active invocation and
uses new code at the next valid boundary; it never serializes arbitrary objects.

### 3.5 Python codemode recovery

Keep Python on the established WASI runtime. Extend the guest/host protocol so
a run records source/module version, runtime/stdlib fingerprint, seed, clock,
deadline, discovery/tool schema snapshot, model/global catalog and initial store
**before** issuing effects. Reexecute from this start, then deliver journaled
results in their original delivery order with the recorded clock. Every result
has a call ID, stable nested key, name/args, issued-count acknowledgement and
recorded mapping from structured/error outputs. Commit the acknowledgement that
made a call possible before admitting its new effect. Hold unjournaled calls
until replay catches up and all prior issue counts/identities match.

The current WASI guest is not assumed deterministic merely because it is
sandboxed. Audit/restrict time, random, entropy, filesystem/import inputs,
threading, host globals and observable delivery scheduling; pin runtime contents.
Use differential replay probes to prove the supported language subset. If the
host cannot reproduce an acknowledgement/fingerprint/call ordering, commit a
visible divergence result **before any new effect**, stop the guest outside its
catchable error path and clean up owned work. A failed capability proof is an
implementation blocker for codemode parity, not grounds to claim it complete or
to switch the product to TypeScript.

Nested results already committed are reused; unsafe interrupted child calls
return interrupted errors. Journal/result and successful store writes share the
same authority; fork/as-of follows document semantics. Stable output directories
and file names make overwrite recovery deliberate. Deadline expiry and module
upgrade end with stored errors. Paid classify/image globals are internal nested
tools with their own replay policy, concurrency bound, usage and cancellation.

## 4. Traceable parity matrix

Every row starts **OPEN**, tracked in the
[evidence ledger](2026-10-19-durable-execution-evidence.md#parity-status).
The implementing slice must append Python test IDs,
reference fixture IDs, review result and main commit; do not replace OPEN with a
prose assertion. A source file alone is not a passing comparison. Upstream paths
below are within `packages/durable/`; `spec` means its normative spec. Exact
reference exports and host options are indexed in the linked audit.

| ID | Required observable contract | Upstream source / representative tests | Slices |
| --- | --- | --- | --- |
| P01 | Atomic commit/adoption, immutable IDs/entries, detached values, revoked drafts, read-after-write and storage-error poisoning; release 1.5: batch `Storage.commit` outcomes, refusals and durability receipts, under the line-held deviation D1 (bridge U07, U08, U13) | spec §§1,4,10; `session/transaction.ts`; `session-tables`, `session-states` (removed at 1.5), `session-adoption`, `harness-storage-failure` | DE02–04 |
| P02 | SQLite schema/reopen/migration/newer refusal, indexed scans/cursors, bases/tails and retention | `storage/sqlite/*`; `sqlite-storage`, `sqlite-migrations`, `sqlite-facade` | DE03, DE27 |
| P03 | Memory and portable JSONL equivalent semantics; torn/unconfirmed tails, confirmed corruption, marker-before-publication/reclamation, explicit fsync limits; release 1.5: batch commit calls, with JSONL appending all sidecars and then all markers in one write (bridge U07) | `storage/{memory,jsonl}/*`; `memory-storage`, `jsonl-storage`, testing conformance | DE02, DE40 |
| P04 | Typed singleton/family docs, scopes, latest/rewindable, create/retire/incarnations, strict JSON and checkpoints | spec §3; `documents.ts`; `session-documents`, `session-definitions` | DE04, DE27 |
| P05 | Access-driven document migration, detached historical reads and forks, preserve unknown definitions/versions, bounded cache and observed pinning | spec §§3.5–4; `session-checkpoints-migrations`, `session-document-retention`, `session-forks` | DE27, DE30 |
| P06 | Task phase/checkpoint/memo and effect sandwich, pending/running/terminal recovery, no dispatch on open | `tasks.ts`, `harness/scheduler.ts`; `harness-tasks`, `harness-tasks-recovery` | DE05, DE14 |
| P07 | Definition migrations/reload, blocked missing/newer/failed, restart counting/park/retry (release 1.5: visible restart-limit endings replace park/retry, bridge U01–U03), abort orphan vs abort result | spec §5.4; `harness-blocked`, `harness-registry`, `harness-inspect`, `harness-restart-failure` | DE14, DE23 |
| P08 | Durable sleep deadlines, clock/timers/host wake active/at, early/late wake, paused scheduling | spec §5.6; `harness-sleep`, `harness-host-inputs` | DE17 |
| P09 | Owned task/conversation graph, completing holds, background boundaries, allSettled/failFast and wait-cycle rejection | spec §§5.4–5.5; `harness-structured`, `harness-ownership` | DE15, DE31 |
| P10 | Abort mark before signal/join; bottom-up handlers, close distinct from abort, no post-end runtime writes or post-abort run commit; release 1.5: invocation gates, job-start cancellation and close with a commit in flight under deviation D1 (bridge U14, U17) | `harness-cancellation-barrier`, `harness-lifecycle`, `harness-structured` | DE16 |
| P11 | Submission input/write admission, request-ID dedupe/type conflict, status/wait/withdraw and stable answer/unanswered settlement; release 1.5: continue submissions, `whenIdle: reject` and admission inside the caller's commit (bridge U38–U40) | `harness/submissions.ts`; `harness-submissions`, `harness-input-entries`, `harness-continue`, `harness-submit-in-commit` | DE18 |
| P12 | Inbox deterministic ID order, reject/steer/follow-up, all/one modes, postTools/final selection, passive writes/reset/stale heads; release 1.5: a handoff applies the postTools boundary in the new context, and after-run tasks defer the final boundary (bridge U43, U44) | spec §6; `harness-inbox`, `harness-input-entries` | DE19, DE30 |
| P13 | Failed-run keep/continue/withdraw; abort preserves writes, settles each placed input exactly once; release 1.5: the run-failure record and its new reasons, with `afterFailedRun` for them (bridge U33, U41) | `harness-failed-run-inbox`, `harness-submissions`, `harness-run-failure` | DE19 |
| P14 | Entry/context at point, heads/edits/contributions, tool ordering/missing result synthesis, named system baseline/deltas and tool visibility; release 1.5: raw-history entry reads for tasks and hooks (bridge U48) | `harness/{context,prompt}.ts`; `harness-context`, `harness-prompt`, `harness-hook-reads` | DE20, DE30 |
| P15 | Exact canonical ordered rich blocks: text/thinking/redaction/signatures/images/raw args, correlation IDs, details/structured result/diagnostics/controls and timestamps; release 1.5: the requested thinking level on stored answers (bridge U50) | `entries.ts`, `harness/{generation,tool}.ts`; `harness-generation`, `harness-structured-output` | DE06–08, DE24, DE33 |
| P16 | Request cutoff, provider/API/model/thinking/options, provider session/cache identity and matching-target projection; credentials reconstructed privately | `harness/{generation,provider}.ts`; `provider-session-cache-e2e`, `system-order-cache-e2e` | DE06, DE07, DE10, DE12 |
| P17 | Completed provider result reuse; interrupted partial -> aborted entry before reissue (release 1.5: after host death the in-flight request or poll is charged as a failed attempt instead, ending `interrupted` without a retry left, while a close still reissues; bridge U04); deferred handle poll/cancel and no silent duplicate paid claim | `harness-generation-recovery`, `harness-generation`, `harness-restart-failure` | DE07, DE17, DE26 |
| P18 | Durable attempt retry/error classification/backoff, layered SDK retry bounds, overflow compaction and cancellation while sleeping/polling | spec §§8.3,8.7; `harness-generation`, `harness-compaction` | DE17, DE29 |
| P19 | Usage/cache read/write/1h/reasoning/cost fidelity; failed/partial/compaction/tool spend committed once, per-model/tools/session sums and zero child-fork ledger; release 1.5: no usage for an attempt whose stream crashed before its first deferred store, and provider-reported totals (bridge U20, U61) | `harness/usage.ts`; generation/compaction/tools tests | DE06, DE07, DE26, DE29–31 |
| P20 | Tool offered-at-request and currently callable checks, repair + schema before/after hook, stored final args, stored/current replay intersection; release 1.5: calls to tools not offered become flagged `pi.tool` tasks that settle `tool_unavailable`, with pi-schema validation (bridge U46, U49) | `harness/tool.ts`; `harness-callers`, `harness-tools-recovery` | DE08, DE21, DE24 |
| P21 | Unsafe interrupted model-issued tool -> uncertain error result and **continued run**, no reexecution; nested equivalent once keyed calls exist; cleanup/terminal holds for owned children and missing tools; release 1.5: a `restart_limit` error result at the restart limit (bridge U01) | spec §8.4; `harness-tools-recovery`, `harness-ownership` | DE13, DE16, DE24, DE31 |
| P22 | Sequential/parallel rounds, declaration execution mode, call-order result view, addTools, all-terminate/any-handoff and no unstarted call after abort; release 1.5: a handoff continues the run in the new context, `maxTurns` ends a run `turn_limit`, and controls apply in call order, unoffered calls included (bridge U42, U44, U46) | spec §§8.4–8.5; `harness-tools`, `harness-turn-limit` | DE25, DE30 |
| P23 | Nested keyed identity/result reuse, schema/error mapping and interrupted-error continuation without reexecution, output suppression/control exclusion, progress, usage, cancellation and abandonment on restart; release 1.5: a crash counts the caller and its nested calls, and the caller's `restart_limit` result is what the model sees (bridge U06) | spec §7.3; `harness-nested-tools`, `harness-nested-tools-restart` | DE24, DE25 |
| P24 | Registry ordered replacement/uninstall, tools/sections/wrappers, caller/deferred exposure, agent configure and host getters at documented boundaries | `harness/{registry,agent}.ts`; `harness-registry`, `harness-callers`, `harness-host-inputs` | DE21, DE23 |
| P25 | Hook composition, per-hook failures, replay-before-commit and first-writer memo decisions; no implicit exactly-once side effects; release 1.5: `beforeProviderRequest`, `afterRun` run-end tasks and `afterTool` on every result a tool task writes (bridge U43, U45, U47) | spec §7.2; generation/tools/compaction tests; `harness-after-run`, `harness-tool-hooks` | DE22 |
| P26 | Resource/config/code reload with in-flight snapshots and supported task/doc version transitions | spec §7.5; `harness-registry`, examples/31 (30 at 1.5) | DE23, DE32 |
| P27 | Committed partial/tool-output/details/diagnostics/usage progress, throttle/flush settlement, bounded output/spills; release 1.5: deferred progress commits, stored with the next `pi.live` reader or at the `persistWithinMs` deadline (bridge U20, U21) | `harness/live.ts`; `harness-live-deltas`, `harness-tools`, `tools.test.ts`, `harness-deferred-progress`, `session-deferred-commits` | DE26, DE32–33 |
| P28 | Atomic baseline+subscription, convergent document/conversation views, listener isolation/end reasons, experimental event stream snapshot/change semantics (removed at 1.5); release 1.5: tagged watch calls and ends, address-following document watches, folded delivery, synchronous observers and windowed conversation views with a client transcript (bridge U25–U32) | spec §9; `session-watches`, `harness-view`, `harness-events` (removed at 1.5), `harness-observers`, `conversation-transcript` | DE09, DE28 |
| P29 | Live task graph ownership/waits/sleep/block/completing states and retained context/document cache bounds | `harness/task-graph.ts`; `harness-task-graph`, `harness-scheduler-{indexes,retention}` | DE27–28, DE31 |
| P30 | Manual/background/blocking compaction; immutable selected request, retry/usage, range invariants, stale summary placement, failure/cancellation; release 1.5: restart-limit failure into `compactionFailure` and the `trigger` field (bridge U01, U51) | `harness/compaction.ts`; `harness-compaction` | DE29 |
| P31 | Fork at concrete entry, doc asOf/current/initial, zero queue/task/spend copy; reset/handoff cut context, preserve history and queue ordering | `session/forks.ts`; `session-forks`, `harness-conversations`, `harness-context` | DE27, DE30 |
| P32 | Per-conversation agents/environments and foreground/background subagent interaction, parent cancellation, completed child conversations remain usable | examples/22–24,29 (21–23,28 at 1.5); `harness-ownership`, `harness-conversations` | DE31 |
| P33 | Env filesystem identity/reader/list/watch-ready/overflow and isolated shell cancellation/cleanup/output-window/spill capability semantics | `env/*`, testing env conformance; `env-node*`, `env-line-scan` | DE32 |
| P34 | Read/write/edit/bash/PowerShell results, mutation queue, image validation/orientation/limits and structured output; release 1.5: `read` declares text-or-image structured output (bridge U53) | `tools/*`, `images/*`; `tools*`, `images-wasm-module` | DE33 |
| P35 | Deferred tool search and activation, BM25/namespaces, caller filtering and stable discovery schema snapshot; release 1.5: ranking with a separate name field and Unicode tokenization (bridge U54) | `tool-search/*`, `codemode/describe.ts`; `tool-search`, `codemode-describe`, `search` | DE34 |
| P36 | Python codemode deterministic start/fingerprint/seed/time/deadline, journal delivery/issue acknowledgement and new-effect gate | spec §7.6; `codemode/codemode.ts`, `codemode.test.ts` | DE35–36 |
| P37 | Codemode divergence/module change refusal before new effects; replay existing nested calls and clean unfinished/abandoned children | `codemode.test.ts`, `harness-nested-tools-restart` | DE35–36 |
| P38 | Codemode globals/discovery/result mapping, rewindable fork/as-of store, atomic successful store/result, stable output/image paths and limits | `codemode/{codemode,output,describe}.ts`; `codemode.test.ts` | DE34, DE37 |
| P39 | Catalog snapshots without secret headers; classify/image internal tools, schema errors/usage, max four model calls, hidden tools and cancellation | `codemode/models.ts`; `codemode-models.test.ts` | DE38 |
| P40 | Content-free submit/phase telemetry, reports and host error vocabulary, trace relationships, replay events and metric lifetime; release 1.5: the tagged `Report` vocabulary with `storage_failed`, `task_interrupted` and `telemetry` host errors, without `task_parked` (bridge U03, U34–U36) | `harness/telemetry.ts`; `harness-telemetry`, `harness-telemetry-options`, `harness-reports` | DE39 |
| P41 | Native SDK/headless/TUI/RPC recovery, queued input/stream/abort/retry/compaction/tree behavior uses same authority | current pipy SDK/RPC/tree contracts; historical experimental integration, not a current Pi package | DE11–12, DE41–44 |
| P42 | Private product data lifecycle, safe inspection, immutable workflow archive, explicit export/import/migration/default adoption; no dual writers; release 1.5: a read-only viewer open (bridge U56) | current `session-storage.md`, `session-tree.md`; spec storage failures; `harness-read-only` | DE10–12, DE40–44 |
| P43 | Conformance runner/fixtures and useful performance bounds; no test skip or deviation substitutes for required behavior | upstream `src/testing/*`, storage/env suites and benchmarks | DE01, every slice, DE45 |

## 5. Delivery order and reviewable slices

Each ID is an independently green implementation increment. Do not implement
multiple rows in one uncontrolled change. If a row cannot be reviewed as one
small slice (normally a few engineering days), split it into suffixed work
orders **before editing** while preserving its acceptance and dependencies.
Update this index, docs and evidence ledger; splitting is not permission to drop
requirements. Paths under `native/` mean `src/pipy_harness/native/`; proposed
`durable/` modules are created only as needed. New tests conventionally live in
`tests/durable/`, with comparison code under `scripts/` and sanitized fixtures
under `tests/fixtures/durable/`.

Every implementation slice includes focused meaningful tests, updated topic
contracts/user docs and `CHANGELOG.md` when behavior changes, `just check`,
`prek run --all-files` **if** `.pre-commit-config.yaml` exists (it does not at
plan time), and `just docs-build` plus rendered-link checks for doc edits.
Terminal changes also require isolated real-PTY checks. It then receives
independent **Claude Code Opus 5.5 (`claude-opus-5-5`) HIGH** review through the
installed review harness, scoped fixes and value-driven re-review. Only then
commit and push that slice on `main`; confirm the pushed ref and checks before
starting its dependent writer. See section 7 for ownership and failure rules.

### Milestone A — first useful controlled single-run recovery

All DE00–DE12 are dependencies of the first advertised opt-in feature. There is
no public claim of full parity at this milestone.

| ID / dependencies | Concrete change and seams | Acceptance / crash cuts and documents |
| --- | --- | --- |
| DE00 / reviewed plan | Safely land the existing isolated prototypes, tests, docs and reviewed plan from the recorded uncommitted baseline; reconcile accumulated backlog/harness/changelog hunks. Production never imports prototype scripts. Inventory all unrelated changes first; stage only owned paths/hunks, verify and retain local `refs/pipy/baselines/durable-2026-10-19` at `16e65c41c25ed6b4495d5356a3ce8d3b30ba8a63`. | Reproduce both focused prototype test modules and evidence assertions, docs/link build and full checks; preserve unrelated files/index choices. Record prototype limits and review provenance. This is the first future commit, not a commit in this planning session. |
| DE01a / DE00 | Versioned pinned reference bootstrap and trace contract: private exact-commit archive, locked scratch installation, checked dependency/module provenance, strict finite JSON schema and comparison mechanism, sanitized fixture manifest and actual minimal Session/MemoryStorage reference execution. | Known trace mutation fails; missing Node/deps/ref/fixture or drift fails closed. Explicit versioned JSON/ID/clock representation only; preserve errors, calls, histories, usage and causal order. Reproduction, source hashes and MIT provenance. No Python durable adapter yet; all P rows stay OPEN. |
| DE01b1 / DE01a + R1 | Strict versioned multi-case registry and closed hashed adapter provenance; auditable bounded ID/clock/duration projection retaining raw observations; actual H1 Harness/tool and C1 context-head fixtures, with old kernel fixture retained byte-for-byte. | Complete pinned real runs, repeat projected equality; schema-valid lost-field and stale-head mutants mismatch; invalid/missing/drifted evidence fails closed. Python adapter and all P rows OPEN. |
| DE01b2 / DE01b1 | Real H2 SQLite tool recovery across all stored/current safety intersections, H3 durable abort/late-write refusal, and E1 Node execution-env byte/argv fixtures. | Add schema-valid duplicate-effect and post-abort-write mutants; rerun all prior cases and all four required negatives. Optional E2 cannot replace E1. |
| DE01b3a / DE01b2 | Executable fresh local acceptance; exported storage workload correctness/readback before bounded timing, hardware/count evidence, four fresh semantic mutants and exhaustive DE/P current-versus-future index. | One fresh six-family bootstrap per acceptance, H2x4/E1x2, twelve reads/three writes with fresh measured write seeds, four valid CLI1 mutants; exact provenance and all P/Python adapter OPEN. No timing golden or performance parity. |
| DE01b3b / DE01b3a | Mandatory real pinned reference CI and selective synthetic artifact collector. | Actual successful exact-pushed-commit required job executes fresh acceptance plus standalone Nodecodec, all six families/submatrices/workloads/four mutants; retained selective artifacts and full log/hash audit. All original b3 requirements remain cumulative. |
| DE02 / DE01b3b | Add records, strict finite JSON codec, storage port, detached memory reference and session commit/adoption core in `native/durable/{records,storage,session}.py`. | Cross-record atomicity, no alias/draft escape, immutable IDs, cancelled queued vs admitted commit, read-after-write and publication after storage only; inject failure before/after commit acknowledgement. Kernel/storage spec. |
| DE02a / DE01b3b | Cumulative owned finite JSON, complete versioned records, Storage port and detached atomic Memory boundary, delivered by DE02a1 then DE02a2. | All original DE02a obligations remain cumulative: a1 value/record/port proof plus a2 Memory/raw-base/ancestry/index/concurrency and full native storage comparison. No Session adoption or P closure. |
| DE02a1 / DE01b3b | Owned full-finite-binary64 values and versioned record-tree codec; complete record, query, cursor and write DTOs with Storage Protocol. | No caller mutable alias; omission/null, signed zero, above-safe payload values, nesting beyond256 and lone-surrogate identities. Two fresh pinned copyJson/record-consuming Pi versus Python codec probes and valid field/ID/number/alias mutants. No native Memory/Session or storage-parity claim. |
| DE02a2 / DE02a1 | Detached atomic MemoryStorage: one ID namespace/root1/mint2/seq1, complete replacements, fork-visible reads/cursors/indices, current raw-base create/change/retire atomic with tables. | Full DE02a backend acceptance: invalid-last-write rollback, retained/read ownership, deterministic concurrency barriers, real raw-base draft seam for b, two fresh native storage comparisons and schema-valid index/sequence/cursor/alias mutants. Request IDs, task kinds and document kind/key identities compare by exact UTF-16 code units across equivalent Python spellings. Unsupported delta/copy/as-of/fork document commands reject whole batches; cumulative DE04/DE27 requirements retained. |
| DE02a2a / DE02a1 | Internal atomic table Memory stage with one authority/candidate/adoption, global IDs/Seq, complete replacement indexes, ancestry/cursors/close and deterministic concurrency. | Real current Node/Python table operations, two fresh pinned paired chains, field/ID/Seq/request/status/cursor/alias mutants and failure/barrier proofs. No document support, product factory/default or full Storage claim; a2b remains mandatory. |
| DE02a2b / DE02a2a | Current raw-base documents and address/scope indexes inside the same table candidate/authority, with full cumulative bounded Storage Protocol acceptance. | Supported late-document failure rolls back tables/indexes/documents/counters; mixed concurrency/ownership plus two fresh cumulative native storage comparisons and document/index mutants. Original a2 requirements retained; a2 and a wait both children, b waits a2b, DE03 waits b; all P OPEN. |
| DE02b / DE02a2b | Session/Tx admission, revocable candidates, seal/prepare/guard, uncancellable admitted settlement, adoption/publication and close. | Retain original DE02 commit/adoption acceptance: queued cancellation cutoff versus running callback, read-after-write, final-owner checks, no late initializer/draft escape, first-failure poisoning and late-read discard, before/after-ack storage failure, commit-before-adopt/publication, listener/reentry and close/drain barriers. DE02 parent completes only after a1+a2+b; DE02b itself completes only after its b1a+b1b+b2+b3 children. |
| DE02b1a / DE02a2b | Private native guarded Storage and lifecycle owner: first failure, admission seal, call registration, drain, backend-close-once and report-once over the real Memory backend. | Deterministic permanent native tests: all16 delegates, 13 read-role exemptions versus never-exempt commit/mint, underway-call failure, paged-read seal, first-cause and close-failure, concurrent and cancelled closers, reporter and BaseException decisions, plus reached-guard private negative controls. No public Session, Tx, reference oracle or P closure. |
| DE02b1b / DE02b1a | Actual pinned Node guard oracle through a bounded driver subclass of the exported SessionImpl exposing its protected guarded storage, with paired Node/Python guard recipes. | Paired recipes, schema-valid guard mutants, a closed manifest and two fresh pinned chains over the same b1a owner. No Session/Tx surface or P closure. |
| DE02b2 / DE02b1b | First bounded internal Session and Tx over the same owner: FIFO line admission, sync and suspending callbacks, table phase/final owners, nested-revocable raw-base drafts, pending-operation seal/drain, prepare/discard/adopt, acknowledgement cuts, publication and close draining accepted work. | Callback API decision recorded before code; no-op suppression and late-initializer/mint gates; adopt failure rejects while an internal-listener failure poisons a durable commit that still resolves. The first exposed commit carries all coupled lifecycle/failure/publication behavior; may split again before code. Split 2026-10-21 into b2a+b2b; DE02b2 completes only after both. |
| DE02b2a / DE02b1b | Private sans-IO Tx core and mutable raw-base drafts over the same owner, with an inline sync driver and no commit entrypoint: table phase rules, internal current/committed task resolution, final-owner validation, replace and submission resolution, value no-op suppression, prepare/abort/adopt against a committed-only document cache, nested-revocable drafts. | Deterministic native tests composing guard, core, guard commit and adopt only inside the test module: Pi tables 82/104/121/132/188/213/303/330/354 and documents 78/158/174/207/228/363/380/405/479/519, escaped/nested/returned/cross-thread draft revocation and no late initializer/mint after a backend call; ten private negative controls, including Pi's phase-before-ingress order and no caller hook reaching live drafts or cache keys. No public Session, line, async driver, publication or P closure. |
| DE02b2b / DE02b2a | First exposed internal Session over the same owner and core: owner line and close-predicate amendments, sync and async commit with handles and pending seal/drain, cancellation matrix, reentry, acknowledgement cuts, adopt-reject, publication and listeners, close and snapshot. | The first commit surface carries every coupled lifecycle/failure/publication behavior and none moves to b3; negative controls cover the line hold during drain, pending check, shield, queued-cancel cut, post-callback health check, adopt-fail→fail, internal-versus-host routing, line-drain close predicate and close-listener ordering. |
| DE02b3 / DE02b2 | Cumulative actual paired Session acceptance and the final DE02b delivery gate. | Every original DE02b cell proven cumulatively; DE02b waits b1a+b1b+b2+b3, DE02 waits a1+a2+b and DE03 waits b; all P OPEN. |
| DE03 / DE02b | Implement local SQLite backend/schema and persistent path lock, owner-only creation, query cursors and initial migration discipline. | Two processes/aliases cannot own one DB; SIGKILL owner then reopen; transactional schema failure/newer refusal, acknowledgement loss and integrity checks; no world-readable DB/journal/lock. Storage/private lifecycle docs. Split 2026-10-21 into DE03a–DE03d; DE03 completes only after its a+b+c+d children. |
| DE03a / DE02b | Private path ownership in `native/durable/ownership.py`: canonical path, never-deleted `<db>.lock` sidecar flock, in-process lock-inode registry, fork cleanup, explicit create/open modes, owner-only files and shared-filesystem refusal; minimal verified SQLite connection open/close in `native/durable/sqlite_connection.py`. No schema or Storage semantics. | Real child processes with bounded deadlines: a second process and an in-process second open are refused; symlink, relative, `..` and case-variant aliases meet the same lock and hardlinks are refused even unowned; fork and CLOEXEC leave no inherited lock holder; umask 0 and permissive umasks still give 0600 database, -wal, -shm, -journal and lock; existing group/other bits per D5; SIGKILL at idle with committed WAL then reopen, modes intact, lock free; filesystem classifier; stale lock diagnostics never decide; invalid input and `open` of a missing path leave no files. Linux evidence on the macmini (D10). Storage docs: files, modes, lock, aliases, unsupported filesystems, durability class. |
| DE03b / DE03a | Schema v1 (Pi v2 shape and names plus the Python deltas) in `native/durable/sqlite_schema.py`: append-only contiguous migration runner under the path lock, application_id, newer refusal, open-time integrity and the D6 quick_check policy. | Repeatable apply; contiguous and newer refusal; a failing synthetic migration rolls back version, probe table and data, then retries; a synthetic table rebuild keeps rows and indexes; SIGKILL mid-migration leaves the old version, then migrates; foreign, corrupt and missing-metadata refusals leave bytes unchanged. Migration discipline, integrity policy and the early DE04b cumulative format-bump obligation (implemented by DE04b1b2 within DE04b1b) documented before current deltas; DE27 retains full histories/as-of/fork/migrations. |
| DE03c / DE03b | `SqliteStorage` in `native/durable/sqlite.py` with MemoryStorage's sixteen exact signatures, exact-type ingress, lossless BLOB payloads and ASCII-JSON identity columns, one authority lock and D4 COMMIT poisoning; backend-agnostic contract cases plus SQLite-only tests. | Contract cases over Memory, SQLite and SQLite across reopen; lossless values across reopen; retention rows; EXPLAIN index use; WAL truncate, page reuse and bounded size; real write refusals; acknowledgement loss (after-COMMIT cut, COMMIT raise per D4); SIGKILL before and after COMMIT; contended threads linearize; snapshot reads; integrity_check after every cut. Codec/identity, Memory-versus-Pi-SQLite and durability-class docs. Split 2026-10-22 into DE03c1 and DE03c2; DE03c completes only after its c1+c2 children. |
| DE03c1 / DE03b | `SqliteStorage` and `open_sqlite_storage` in `native/durable/sqlite.py` for table operations: commit of table writes, `mint_id`, conversation, entry (both forms), latest head marker, task and submission reads and scans, and `submission_by_request` through the `submission_requests` last-writer table (D2 (a)); exact-type ingress through MemoryStorage's admission helpers, lossless BLOB payloads and ASCII-JSON identity columns, one authority lock and Pi's commit order with D4 COMMIT poisoning. Document methods and document writes refuse with `UnsupportedStorageOperation` as an explicit interim owned by DE03c2. New backend-agnostic `tests/durable/storage_contract_cases.py`. | Contract cases over Memory, SQLite and SQLite reopened after every commit, every document-related case marked as owned by DE03c2 on the SQLite backends; the table differences D2 (a), (c), (d) and (f) follow Memory, each pinned by a contract case (the paired Pi SQLite probe stays an open obligation); lossless values across reopen; keyset cursors; EXPLAIN index use for table scans; contended threads linearize under one authority; snapshot reads; every statement inside `damage_as_corruption`; `integrity_check` after each test's writes. Linux evidence on the macmini (D10). Codec/identity and table Memory-versus-Pi-SQLite docs. |
| DE03c2 / DE03c1 | Documents in `SqliteStorage`: create, change and retire, current reads and scans and Pi's retention rows; the remaining failure and crash cuts. | Document contract cases over all three backends with DE03c1's DE03c2 markers removed; D2 (b) signed zero and (e) raw numeric versions pinned by native contract cases; actual paired Pi SQLite probes of D2 (a)–(f) remain DE03d acceptance; real write refusals (`query_only`, `max_page_count`, a foreign write lock); acknowledgement loss (an after-COMMIT seam; a raising COMMIT poisons per D4); SIGKILL before and after COMMIT; WAL truncate, page reuse and bounded size; integrity_check after every cut. Document codec, retention and durability-class docs. |
| DE03d / DE03c | Paired pinned Pi SQLite oracle and Session over SQLite: Node driver, comparison script, inputs and closed manifests, P43 workload and acceptance/coverage registration. | Closed recipes against pinned `openNodeSqliteStorage` with and without a driver-local reconstruction of Pi's pinned test reopen wrapper (call-time delegation; finally after every commit) plus Pi Memory, a closed list of actually observed divergences including paired D2 (a)–(f) probes, mutants and two fresh chains; Session over SQLite commit/reopen, acknowledgement cut, poisoning by real errors and close releasing the lock; a reviewed practical P43 budget; durable-reference SQLite section; DE03 completes only after a+b+c+d; all P OPEN. Split into DE03d1 and DE03d2; DE03d completes only after its d1+d2 children. Every original DE03d acceptance cell remains cumulative. |
| DE03d1 / DE03c | Session over the real SQLite backend in sync and async mode, with a bounded native current-base SQLite workload; no product integration or new Storage capability. | Commit/adopt/publish and fresh Session reopen; acknowledgement loss after real COMMIT; real SQLite errors poison Session; close and failing close release ownership to a bounded fresh process; inline close bounded and deadlock-free. Deterministic native workload with clean/unclean reopen, exact/page/current-base reads and all three upstream write shapes with persisted readbacks, measured practical budgets and explicit DE27 exclusions. All P OPEN; no paired oracle claim. |
| DE03d2 / DE03d1 | Closed pinned Pi SQLite/SQLite-reopen/Memory oracle, native SQLite/reopen comparison, D2(a)–(f) probes, mutants, manifest and final DE03d gate. | Existing bounded Memory recipes/exported conformance on both Pi SQLite variants plus valid paired D2(a)–(f) probes, exact observed divergence inventory, native==Memory where SQLite differs, stale/missing divergence rejection and designated mutants; native d1 Session/workload artifacts bound into the closure; two fresh cumulative reference chains. DE03d and DE03 complete only with all original cumulative acceptance; every P remains OPEN. |
| DE04 / DE03 | Add minimal typed document singleton/family/scopes, initial/base/update/retire and one mutation authority. | Atomic entries/tasks/docs; copied inputs/reads, invalid JSON, init/checkpoint exceptions rollback, terminal task doc retirement; shared mutable readers/writers race barriers. Document contract.  Split into DE04a and DE04b; parent completes only after both children and all original acceptance. |
| DE04a / DE03 | Typed singleton/family current-base documents across session/conversation/task scopes on the existing Session authority. | Copied definition/seed/address admission, memo cutoffs, atomic entries/tasks/docs, initialization/JSON/assembly rollback, task-terminal all-page retirement including unknown kinds, committed cache/publication identity and deterministic lifecycle/race proofs across Memory/SQLite/reopen. Current full bases and value-based suppression are interim; no checkpoint predicate claim. |
| DE04b / DE04a | Bounded early operation/delta/checkpoint prerequisite for the retained DE04 checkpoint acceptance. | Real normalized operation provenance, current delta support on Memory/SQLite with semantic format bump, checkpoint policy after validation with actual ops/counts, and second-predicate exception rolling back all coupled candidates. Full histories/as-of/fork/migrations remain DE27; no always-base callback substitute. DE04b completes only after DE04b1a and DE04b1b join end to end. |
| DE04b1a / DE02a1 | Additive private pure decoded operation validation, ownership and application over owned finite JSON; independent of typed runtime definitions. | Exact decoded r/s/d/a/t/p/m grammar, path and array safety, UTF-16 prefix removal, detached atomic batch application, pinned actual Node comparison and controls. No tracker, draft, Tx, Storage, schema or checkpoint integration. |
| DE04b1b / DE04a + DE04b1a | All remaining normalized operation tracking, current Memory/SQLite deltas and semantic schema2 persistence, real checkpoint callbacks and linked publication. | Empty versus structural no-op normalization, current tail replay/count/reset, callback and backend atomic rollback, immutable policy/publication batches, unload/reopen and paired proofs. Further subdivision only immediately before code; full history/as-of/fork/migration remains DE27. Cumulative pre-code split: completes only after DE04b1b1 + DE04b1b2 + DE04b1b3 and every original acceptance cell; no planning-only delivery. |
| DE04b1b1 / DE04a + DE04b1a | T: private pure mutation provenance and immutable normalized decoded operations for the existing Python mapping/list surface; no Session activation or authoritative candidate choice. | Exact pinned operation order/normalization, placement/movement/detachment, reserved-key folding, UTF-16 strings, dense/operation limits, guarded owned preparation/revocation and bounded/deep behavior. Paired exact ops and replay profiles; record Chord prepared value separately and preserve signed-zero candidate/replay witnesses. |
| DE04b1b2 / DE03d + DE04b1a | S: independent current Memory/SQLite delta materialization/persistence and semantic schema2 over supplied owned batches; no dependency on T. | Matching-version object-root application, base/tail/count/reset, v1 upgrade/older-opener refusal, corruption checks, atomic mixed rollback and current snapshot/reopen/ack cuts, signed-zero/UTF-16 fidelity and measured tail costs. No tracker/Tx/token/checkpoint imports; copy/numeric-history refusals remain. |
| DE04b1b3 / DE04b1b1 + DE04b1b2 + DE04a + owner policy266 | J: actual Draft/Tx preparation, checkpoint callbacks, committed cache/count and linked publication using T+S on the existing Session authority. | Owner policy266 was answered BEFORE authoritative candidate/operation selection: use the persisted/replayed value for callbacks, cache and publications; creation keeps its actual final object. Split before code into DE04b1b3a then DE04b1b3b; this parent completes only after both and every original acceptance cell. Preserve every original DE04b1b/b/DE04 cell: all-view revocation, empty versus structural no-ops, exact immutable ops/value/count, policy after validation, second-predicate rollback, atomic backend/ack/retirement/cache/publication agreement and paired proofs. No silent signed-zero choice, always-base substitute or cache/storage discrepancy. |
| DE04b1b3a / DE04b1b1 + DE04b1b2 + DE04a | J default-policy join: actual Tracker-backed Draft adapters, normalized immutable ops, persisted/replayed candidate, current delta writes and committed value/count/publication adoption on the existing authority. | All existing mapping/list routes and revocation/affinity behavior; loaded empty ops suppress writes, structural nonempty ops commit even with equal values, creation stores its final object as a base, root replacement fallback remains a delta. Coupled tables/retirement/backend/ack/adoption failures retain atomicity. Actual default-policy Pi comparison, signed-zero witnesses, Memory/SQLite/reopen and immutable linked publication proofs. Checkpoint callbacks and actual unload remain DE04b1b3b; no full J/DE04 or P closure. |
| DE04b1b3b / DE04b1b3a | Remaining J join: real checkpoint definitions/callbacks after complete validation, post-I/O same-holder callback authority, actual queued unload lifecycle and final cumulative DE04 gates. | Exact immutable ops/value/prior-count policy arguments; all views revoked before callbacks; true base/reset and false delta/increment; exact synchronous bool boundary; second-predicate exception rolls back all tables/documents/retirements; callback/reentry/cancellation/backend/ack/adoption/publication agreement. Actual unload/reopen preserves values/versions/counts and old snapshots. Paired Pi policy/backend proofs, signed-zero deviation recorded separately, mutants and fresh cumulative chains. DE04b1b3/b1b/b/DE04 complete only after every original acceptance cell; DE05 waits full DE04 and all P remain OPEN. |
| DE05 / DE04 | Add minimal versioned task definition/runtime and sequential reservation/checkpoint/recovery scheduler, no dispatch on open. Delivered cumulatively by DE05a + DE05b. | Kill before reservation, after running intent, before/after checkpoint; repeated resume stable; invocation cannot write after completion; storage error seals all later work. Task/effect contract. |
| DE05a / DE04 | Immutable typed task definitions and actual typed Session Tx creation on the existing mutation authority. | Copied definitions/input, captured initial/phase/abort callables, finite numeric versions; initializer after owner/conversation validation and before mint, persisted detached-input mutations, invalid/awaitable result rollback; real pinned typed-creation pairing and predecessor recipe preservation. No dispatch or P closure. |
| DE05b / DE05a | Coupled scoped runtime commits/memos, sequential durable reservation, invocation end, open/recovery and actual lifecycle join. | Every original DE05 acceptance remains cumulative: real SQLite SIGKILL before/during reservation, after running-intent/before handler, before checkpoint and after checkpoint/before ack; no dispatch on open, repeated resume/reopen stability, keyed intent/effect/receipt uncertainty, pre/post-end write gates and atomic terminal cleanup; close seal/join/latest-checkpoint healthy running-to-pending rewrite before backend release, and fatal errors/ack loss seal the same owner. No mocked fence, close join or pre-ack dispatch. |
| DE06 / DE05 | Production checkpoint/request/outcome codecs using canonical `agent/messages.py`, `agent/request.py`, provider and tool outcome DTOs; extract audited finite encoding rather than importing scripts. | Field-level serialized equality including compare=False fields, raw whitespace, absent/null, thinking/redaction/signatures, images, IDs, structured/details/control/terminate and all usage/cache/cost units; reject malformed/newer data. Codec/provider privacy docs. |
| DE06a / DE02a1 | Additive versioned finite canonical message/request/provider and tool result/outcome codec over existing native DTOs in `native/durable/canonical_codec.py`, with no runtime hookup. | Explicit field fidelity including compare=False, ordered rich blocks, raw arguments, sentinels, IDs, timestamps, usage/cache/cost and frozen request catalogs; exact safe ingress, detached output, malformed/newer/unknown-field refusal and live credential/callback refusal. Native field tests and codec privacy docs; no cumulative DE06 or P closure. |
| DE06b / DE05 + DE06a | Integrate the canonical codec with actual versioned task checkpoints and prepare/request/outcome envelopes after the task runtime exists. | Retain every original DE06/P15/P16/P19 acceptance cell cumulatively; checkpoint phase/version validation, actual runtime recovery and provider privacy evidence. |
| DE07 / DE06 | Add durable generation prepare/request/settlement phases using native request snapshot and `ProviderTurnExecutor` transport seams, fixed/pure adapters only; share loop policy rather than run entire product loop on resume. | Assistant+tool admissions atomic; response committed before publication, stable request cutoff/provider identity, no duplicate committed usage; crash during provider/after response/before & after commit. No claim of durable partials yet. Generation contract. |
| DE08 / DE07 | Add sequential native tool intent/result state with stored prepared args and safety intersection; controlled blocked uncertainty for this milestone. | Pending runs once; safe explicit fixture retries; unsafe intent/effect cuts block even if effect absent; result-commit loss reuses receipt; no next provider call on block; current/stored policy drift fails closed. Tool safety docs. |
| DE09 / DE08 | Add committed completed-message/outcome projection and reconnect/drain sequence to Python observers, replacing state-first mutation for this mode. | Independent reader proves commit-before-callback; kill after commit/before callback and ambiguous callback ack produce no repeated effect; listener failure isolated. Document coalescing/dedupe and completed-only limit. |
| DE10 / DE09 | Add active-execution compatibility and redacted inspect/recovery resolution operations, supported version rules and terminal read-only access. | Changed model/env/workspace/tool/codec refuses before effect; terminal inspect works without credentials; resolution vs late result/abort race serialized; retry is a new authorized attempt, never old success forgery. Operations/privacy docs. |
| DE11 / DE10 | Expose opt-in new durable Python product-session factory plus explicit reopen/close, with one path authority; adapt existing `coding/product_session.py` seams. Existing defaults stay until DE44. | New session + one request + hard kill + reopen finish; executable tests reject unsupported compaction/tree/fork/reset/queued input/extension injection before admission, with no JSONL file or volatile queue claim; no accepted unpersisted input or workflow archive payloads; errors/close leave all locks/workers correct; legacy SDK behavior stays green. `sdk.md`, `session-storage.md`. |
| DE12 / DE11 | Expose opt-in headless native start/resume/inspect via existing CLI composition, graceful disconnect/exit and documented state locations; real-provider acceptance probe when auth available. | Real subprocess SIGKILL at assistant/tool/final cuts, read-only/missing path no accidental creation, terminal exit/resume and counted uncertain paid request; fake SSE/transport wire cases always required. CLI probes assert the same Milestone A unsupported-capability errors, disabled auto/overflow compaction and absence of competing stores/volatile queue claims or accepted unpersisted input. Record live credential blockers without a false live claim. CLI help/guide/changelog. |

### Milestone B — complete scheduling, queues, policies and observation

DE13–DE28 close deliberate Milestone A limits. They are required for full parity.

| ID / dependencies | Concrete change and seams | Acceptance / crash cuts and documents |
| --- | --- | --- |
| DE13 / DE12 | Implement **Pi interrupted-error continuation** for unsafe recovered top-level model-issued tool calls, retaining uncertainty diagnostics; replace initial blocking default for supported tasks. | Comparative fixture: kill before invocation and after unsafe append; zero/one actual effect respectively, exactly one interrupted error, next provider sees it and completes, repeat resume never appends; old milestone blocked records upgrade explicitly. Missing/unsafe-current implementation never reruns. Interruption/recovery docs. |
| DE13a / DE12 | Preserve generic final tool details presence/value and finite actual nested evidence through normal DTOs/consumers, canonical oldest-lossless v2 with recorded v1 identity and next-request history. | Actual old-API discriminators; scalar/array/null/absent/false/zero normal pipelines, public SQLite/CLI/reopen and next provider history; v1 bytes unchanged, native finite nested evidence and genuine pinned normal-details fixture; no retained progress/unsafe recovery changes; CODE CLEAN/full/platform/docs/two fresh22phase chains. |
| DE13b / DE13a | Retain bounded tool output/details/diagnostics with owned callback/flush lifetime and ordinary raw-failed child continuation through one actual receipt2 carrier. | Physical Bash faults/lease joins, prefix ACK and crash/adoption cuts, strict all-reader mutants and privacy, legal content/presence/deep history, public next-provider continuation and actual pinned four-case reporting comparison; unchanged normal v1 facts; unsafe interrupted recovery, P15 signature metadata and P16 omitted-output API remain open. CODE/full/platform/docs/two fresh23phase chains gate delivery. |
| DE13c1 / DE13b | Noninvoking interrupted continuation for intact recovered execute and supported settlement; all historical blocked origins stay held for C2. | Closed public preflight before scheduler writes, immutable saved/current next-catalog intersection, receipt-first-winner, exact required nullable counters, actual SDK/CLI crash cuts and older-B parser round trip, all-reader cause/owner/privacy mutants. Mixed-safe catalog refusal and invalid-source versus missing-receipt-counter distinctions are mandatory whole-code review targets. DE13/P21 closure and DE14 restart policy remain open. |
| DE13c2 / DE13c1 | Explicit noninvoking adjudication of supported historical blocked model-tool attempts, preserving actual receipt first winners and separate private nonce audit. | Genuine DE12/B public-store joins, exact absent/default-empty/valid/opaque evidence, atomic target/receipt/audit and operator races, fixed SDK/CLI errors, auth-free decision replay across settlement/abort/fault/reblock, full revision no-write oracles and privacy. Existing24 comparison phases remain cumulative with no invented Pi adjudication API. Whole-code/full/platform/resource gates and unsupported-authority DE13/P21 ownership remain explicit. |
| DE14 / DE13 | Complete task migration/definition absence/newer refusal, progress-based restart limits, parked retry (release 1.5: restart-limit endings replace parked retry, bridge R15-2), task fault/orphan cleanup and inspection. | Reference recovery cases and upgrade fixtures; close does not increment, repeated crash does, document chatter does not reset; abort blocked becomes orphaned, missing code alone never settles. State-machine/migration docs. |
| DE14a / DE13c2 | Immutable host restart ceiling, derived parking and same-task counter reset on the existing Session line, with truthful inspection and noninvoking public ACK. | Actual default5/explicitlimit crash cuts, healthy close, structural progress versus retained-doc chatter, valid-receipt parking and reset-null new cause, private enable versus public explicit selected resume, numeric API/CLI distinction, cold-running refusal, serialized reset/close/cancel/commit faults and full unchanged authority/privacy controls. Pinned generic reference comparison plus final focused/full/platform/resource/CODE gates; live policy and full public Pi retry parity remain open. Release 1.5: parking and reset are superseded; R15-2 replaces them with restart-limit endings, and these receipts stay historical. |
| DE14a1 / delivered DE15a; DE14a authority retained | Public selected Product retry reset/admission ACK with owned continuation and physical close. | Active same-selection resume join, pre-ACK owned handoff, continuation_failed close precedence and retry-task result after cleanup; genuine parked/live-noop reference with raw lane asymmetries. Existing recovery/receipt/catalog/C1/C2 and conservative fences remain; no general owned executor or parent parity closure. Release 1.5 removed `retryTask`; R15-2 removes this Product retry, and these receipts stay historical. |
| DE14b1 / DE14a | Generic cold-owner definition compatibility and atomic reservation-time migration; callback-free and same-owner inspection. | Real Memory/SQLite migration, failure-once and same-pass later-task/reconciliation liveness; no-write isolated failure, deep/Unicode/alias and numeric versions, real rollback/ACK-loss/close/cancel/lease controls; updated inspection-v1 semantics and bounded task-migration-cold-v1 reference. Built-in migration, live registry/handover and parent recovery obligations stay open. |
| DE14b2 / DE14b1 | Owner-local immutable restart-policy publication on the existing Session line and condition; one policy snapshot per reservation, retry and owner inspection. | Memory/SQLite no-write and revision oracles, ordered line admission, actual open-publication window, cancellation/close/lease joins and no-wake explicit resume; unchanged Product/SDK/DTO, receipts, numeric ABI and migration cache. Bounded restart-policy-live-v1 comparison; public settings, registry/handover and parent parity remain open. |
| DE14b3 / DE14b2 | Idle private generic definition publication with retained source/captured identity and one immutable definition/support generation on the Session line. | Memory/SQLite revision-sensitive no-write controls, real idle/busy and queued publication/resolution tickets, successful enabled identity-cache preservation, callback release, cancellation/close joins and saved-winner priority. Bounded task-definition-publication-idle-v1 comparison; Product catalogs, listeners, active handover and all parent parity remain open. |
| DE14b4 / DE14b3 | Private explicit missing-definition orphan settlement for a quiescent generic pending root leaf, with complete typed ownership and incoming-waiter refusal. | Real Memory/SQLite all-page graph and task-document retirement, revision-sensitive refusal/repeat, current-only retention, rollback/ACK-loss, FIFO definition publication and cancellation/close lease controls. Bounded task-orphan-missing-definition-v1 comparison; public abort, active/cascade/completing work, general wait settlement and DE15/16/23 and parent parity remain open. |
| DE14b5 / DE14b4 | Private explicit task_too_old settlement for a generic pending strict root leaf whose captured definition is present and strictly older than the stored task. | Preserve strict graph/final admission/terminal-first replay and atomic retirement; prove captured-generation ordering, no fitting/migration, warm/cold Memory/SQLite, rollback/ACK-loss and owned cancellation joins. Bounded task-orphan-task-too-old-v1 profile; public abort, other blocked reasons, active/cascade/completing work and all parent parity remain open. |
| DE14b6 / DE14b5 | Private explicit migration_failed settlement for a generic pending strict root leaf with a present strictly newer captured definition and an observed failure memo for its exact current Binding. | Preserve shared graph/final admission/terminal and atomic retirement; prove same-owner memo/generation authority, no fitting/callback during action, real paused and retired-enabled lanes, cold reobservation, rollback/ACK-loss and owned joins. Bounded task-orphan-failed-migration-v1 profile; public/general abort, unobserved failure, active/cascade/completing work and all parent parity remain open. |
| DE14b7 / DE14b6 | Private explicit migration_failed settlement for a generic pending strict root leaf with strictly newer captured code and no migration handler. | Preserve observed-failure authority separately, captured numeric semantics, strict graph/final admission/terminal retirement and owned joins; genuine absent-callback Native/Pi profile. Public/general abort and all parent parity remain open. |
| DE14b / DE14a | Complete remaining task-definition migration/reload, live policy reconfiguration, missing/newer handling and fault/orphan/abort cleanup. | Explicit current definition/version authority, upgrade and missing-code fixtures, abort-budget and orphan rules, live higher/lower-limit wake ownership, public Pi retry-enable parity (removed at release 1.5: a limit raised before the next reservation lets a task run, and R15-2 owns the endings) and remaining DE14/P06/P07 acceptance; no unproved authority or parent closure inferred from DE14a. |
| DE15a / delivered DE14b7; bounded DE15 prerequisite | Private coherent SyncTx ordinary-owned-live capture/has query. | Genuine staged authority, complete validated topology and lifecycle gates; graph answers separate from assembly. Existing fences and full DE15 obligations remain unchanged. |
| DE15 / DE14 | Add immutable task/conversation ownership, durable waiting/completing, candidate-state child admission, allSettled/failFast and wait-cycle detection. | Crash held completion/cascade/final commit; no owner terminal before ordinary work drains; child created in finishing candidate holds/rejects as appropriate; wait cycles reject atomically; background boundaries. Ownership spec. |
| DE16 / DE15 | Complete durable cancellation/abort handlers, invocation gates, bottom-up cleanup, wait cancellation, close/admitted commit ordering, restart abandonment and process groups. | Barrier races abort vs result/new child/close/registry; no post-mark run writes; foreground cleanup joins before lock release; noncooperative tool isolated or explicit blocker. Kill parent while subprocess alive and verify no unowned mutation claim. Cancellation docs. Release 1.5: invocation gates, job-start cancellation and close with a commit in flight follow deviation D1; the group-commit schedule test is declared, and its line-held counterpart asserts that the queued handle operation rejects with nothing admitted (bridge D1). |
| DE17 / DE16 | Add sleeping/wake host port, persisted generation retry backoff, deferred poll/cancel and timer failures (parked work wake behavior dropped: release 1.5 removed parking). Charge a request or deferred poll in flight at host death as a failed attempt instead of resending it (release 1.5). Integrate native retry/overflow classifiers. | Fake clock early/late/multiple reopen, no busy loop, bounded layered retries, fixed due times, abort asleep/polling, unknown deferred model; host onWake after commit only. Retry/deferred/host settings docs. Release 1.5 in-flight charge: aborted partial, retry backoff, an `interrupted` run end without a retry left, a close still resends, a charged poll polls the same response even when the replacement clock is behind, a run that ends cancels it, and restartLimit bounds a charge that keeps being cut off (bridge U04). |
| DE18 / DE17 | Durable input/write submissions, request-ID scope/dedupe, settlement objects and withdraw/status/wait APIs. Adapt `coding/session_controller.py` admission boundary without dual queue ownership. | Competing duplicate submit plus commit-ack loss yields one record/run; type conflict rejects; exactly one done/unanswered settlement, cancelled waiter leaves shared work. Submission API/docs. Release 1.5: continue submissions (idle only, `nothing_to_answer`), `whenIdle: reject` and admission inside the caller's commit before its first table write (bridge U38–U40). |
| DE19 / DE18 | Durable inbox, steer/follow-up modes, deterministic postTools/final boundaries, passive writes, failed-run policy and abort queue behavior. | Reference ordered traces for all/one, failure keep/continue/withdraw, new input after failure, queued reset/display-only write, crash boundary and concurrent queue/cancel. Queue settings/CLI semantics docs. Release 1.5: the run-failure record and its reasons under `afterFailedRun`, continue after a failure, the handoff postTools boundary and the after-run final boundary (bridge U33, U41, U43, U44). |
| DE20 / DE19 | Complete entry/context head/edit/contribution derivation, system named sections/tool deltas, missing-tool-result synthesis and historical cutoff reads. | Context fixtures with interleaved user/tool entries, resets and edits; system/tool baseline matches reference; malformed correlations fail before provider. Reuse existing cross-provider projection tests. Transcript/system docs. Release 1.5: raw-history entry reads for tasks and hooks, stable across compaction (bridge U48). |
| DE21 / DE20 | Durable extension registry/agent configuration, selected tools/modelTools/deferred/callers, ordered wrappers/sections, per-conversation model/env and host settings resolution. | Snapshot vs live getter boundaries, duplicate/reserved definitions, offered-at-request vs enabled-at-execute, unavailable tool error; model/tool changes cannot escalate prepared request. Extension/settings docs. |
| DE22 / DE21 | Implement explicit durable hook composition and first-writer memos; adapt supported native extension hooks, classify unsupported effects. | Crash hook before consuming commit, first-writer race, throw/report/block composition, cancel propagates; side-effect fixture demonstrates documented replay rather than fake exactly-once; unadapted hook never silently runs in durable recovery. Extension replay guide. Release 1.5: `beforeProviderRequest`, `afterRun` run-end tasks (busy after the answer) and `afterTool` on every result a tool task writes (bridge U43, U45, U47). |
| DE23 / DE22 | Registry/resource reload and versioned task handover, in-flight snapshot retention, extension removal/reinstall and document-token compatibility. | Reload during long tool/phase, replacement maintains order; missing task blocks then unblocks; failed migration retried only for changed definition; old resources released after joined use. Reload/version docs. |
| DE24 / DE23 | General tool repair/schema/final-arg checkpoints, nested keyed admissions/results and structured output/diagnostics/control mapping, native extension/MCP adapters. | BeforeTool not rerun on execute recovery; key name/args divergence before effect; stored/current safe intersection; replay result/error schema; unsafe nested intent/effect interruption yields a stored interrupted error to the caller with no reexecution, repeated resume preserves effect counts and continuation; nested controls do not affect parent, nested usage once. Tool extension/MCP docs. Release 1.5: pi-schema validation and coercion, hook-converted Harness results and nested restart counting (bridge U06, U45, U49). |
| DE25 / DE24 | Complete concurrent/sequential tool-round scheduler and executionMode override, nested abandonment, addTools/terminate/handoff controls and round settlement. | Out-of-order completions retain call-order view; any sequential declaration serializes; abort prevents pending launch; kill mid-round never repeats committed effects, fail/return-error ownership differs. Tool-round docs. Release 1.5: unoffered calls as flagged `pi.tool` tasks (`pi.tool` version 3 and `pi.generation` version 2, migrating stored native version 2 and 1 records), `maxTurns`/`turn_limit`, a handoff that continues the run and controls in call order (bridge U42, U44, U46). |
| DE26 / DE25 | Committed streaming partials and tool output/details/diagnostics/usage throttling, flush and bounded live slots. Integrate canonical event/partial adapters behind commit projection. | Kill each throttle/flush/terminal boundary; aborted partial retained before provider reissue; no stale partial after result; slow observer/backpressure and callback failure; exact cache/usage counts. Streaming/output docs. Release 1.5: deferred progress commits (`persistWithinMs`; stored by the next `pi.live` reader, at the deadline, at close or at unload; a crash loses up to the window plus the line and I/O delay, which the held line of D1 can lengthen), deferred slot `running` and attempt presentation, and bounded per-partial cost (bridge U20, U21, U58). |
| DE27 / DE26 | Complete document histories/families/checkpoint policies/access-driven migrations, definition-free copy/retirement and bounded document/context retention. | As-of/base/delta equivalence at every commit, zero-retention vs cache, unknown versions/families preserved, failed migration/no-op migrated base, reclamation never deletes addressable history. Document/version/performance docs. |
| DE28 / DE27 | Document/conversation views, watch baseline+subscription, event streams (removed at release 1.5) and live task graph as convergent adapters to committed state. | Atomic aggregate baseline under concurrent commit, reconnect/coalescing/end reasons, listener isolation, blocked/sleeping/completing graph, no missed committed baseline or mixed revisions. Python observation/task inspection docs. Release 1.5: tagged watch calls and ends, address-following document watches, folded delivery, synchronous observers, windowed conversation views and the client transcript, without the removed state getters (bridge U25–U32). |

### Milestone C — full workflows, Python codemode and host facilities

| ID / dependencies | Concrete change and seams | Acceptance / crash cuts and documents |
| --- | --- | --- |
| DE29 / DE28 | Durable manual/background/blocking compaction tasks, pinned summarizer request, retry/usage/failure and stale summary submissions; reuse native compaction policy/extract pure selection. | Compare range fixtures including system/thinking/large tool messages; crash summary before/after placement, competing newer cut makes old summary stale; threshold/overflow/decline/cancel and ownership behavior. `compaction.md`, settings. Release 1.5: restart-limit failure into `compactionFailure`, the `trigger` field and summary placement while a run waits for after-run tasks (bridge U01, U51). |
| DE30 / DE29 | Conversation fork/context-at-entry and per-doc fork policies; reset/handoff and transcript/tree semantics. | Child copies through concrete entry and final commit doc point, no tasks/inbox/spend duplication; unknown definitions/versions survive; reset vs queued summaries/user input races cannot resurrect cut history. Tree/fork/reset docs. |
| DE31 / DE30 | Native subagent tool on owned conversations/tasks, foreground/background routes and conversation selection APIs, completing tool-result and owned-child cleanup. | Parent kill/reopen/abort while child provider/tool runs; unsafe child interrupted then continuation, no duplicate child effect; owner waits drain; background survives ordinary abort; completed child can be queried. Subagent/task graph docs. |
| DE32 / DE31 | Portable execution env and host capability conformance adapters: stable fs namespace, bounded readers/listing/watch readiness/overflow, shell argv/string, cancellation, windows/spill and cleanup. Reuse native tool filesystem/process seams. | Local temp env + fake remote env conformance; watch-before-load race, symlink/path replacement limits documented, per-command kill leaves siblings, spill/recovery lifecycle. Env/resource reload docs. DE32 completes only after both DE32a and DE32b. |
| DE32a / DE00 | Pure bounded streaming line-range scanner and immutable seven-field LineScan; strict exact built-in ingress and pinned replacement UTF-8 byte counts, with no filesystem or runtime integration. | Pinned Node paired 5000-seed corpus across arbitrary chunking, all seven offsets/counts, file-leading BOM only, decoder flush, lifecycle and generator memory bounds; designated source mutants. Scanner contract docs; no P closure. |
| DE32b / DE31 + DE32a | All remaining DE32 environment adapters: stable filesystem identity/path and local/fake-remote readers wired to DE32a, bounded listing, watch readiness/overflow, shell argv/string, isolated cancellation, windows/spill and recovery cleanup. | Local temp env + fake remote env conformance; watch-before-load race, symlink/path replacement limits documented, per-command kill leaves siblings, spill/recovery lifecycle. Env/resource reload docs. Retain every original DE32 acceptance including stable-file scanner integration. Cut into DE32b1–b7 ([slice spec](2026-12-08-durable-de32b-slices.md)): b1 types and local files, b2 the environment of a call, b3 the local shell (DE33c/d need b1–b2, DE33e b3), b4 fake remote, b5 watches, b6 listing; only b7 (per-conversation environments, comparison) needs DE31d/DE31h. |
| DE33 / DE32 | Close built-in read/write/edit/bash/available PowerShell semantics, per-file mutation ordering, bounded rich results and optional Python image processor parity. | Upstream read differential fixtures, edit conflicts and file queue crash; damaged/EXIF/oversized images, MIME/byte limits, decode and recovered attachment fidelity; no general write marked safe. Tool/image docs. Release 1.5: `read` structured output for text and images (bridge U53). Cut into DE33a–g ([slice spec](2026-12-08-durable-de33-slices.md)): DE33a/b need no environment, DE33c–e need DE32b; DE33 completes only after DE33g. |
| DE34 / DE33 | Tool-search extension/activation and codemode discovery/namespace/schema snapshots; adapt existing `coding/codemode_discovery.py` and extension/MCP exposure. | BM25/filter/limit/deferred activation reference fixtures; discovery resumes from start snapshot after registry drift; hidden internal tools never leak to search. Discovery/codemode docs. Release 1.5 ranking and Unicode tokenization fixtures (bridge U54). Cut into DE34a–e ([slice spec](2026-12-08-durable-de34-slices.md)): DE34a ranking first, then DE34b (tool) and DE34c (discovery values), DE34d host exposure; DE34 completes only after DE34e. |
| DE35 / DE34 | Python WASI deterministic recovery capability and journal protocol foundation in `codemode/{host,worker,prelude}.py` plus durable task docs: start pin, clock/seed/fingerprint/deadline and issue acknowledgements. | Determinism probes for clock/random/import/iteration/input globals, all supported Python versions/guest pin; kill before first admission/after journal commit/before delivery and replay exact issue trace. Fail before effect on unsupported nondeterminism. Codemode recovery spec. Cut into DE35a–c ([slice spec](2026-12-08-durable-de35-slices.md)): DE35a the deterministic run of the sandbox (no Storage), DE35b the durable tool's start pin, journal and new-effect gate (after DE34c), DE35c evidence across host Pythons and docs; replay stays DE36. |
| DE36 / DE35 | Deliver/replay journal in order, catch-up barrier and keyed nested-call reattachment; divergence/noncatchable guest stop and owned-call cleanup. | Interleaved out-of-order completions, journal ack lost, call issued but not delivered, changed name/args/count/fingerprint/global, end-too-early; assert no new effect before every historical gate matches. Restart stress uses real guest. Codemode recovery guide. |
| DE37 / DE36 | Atomic successful store/result and rewindable/fork/as-of store; stable output/spill/image directories, recorded globals/result mapping and timeout/module upgrade outcomes. | Kill store/result transaction, repeated resume writes once, failed script no store change, fork isolation, output file overwrite/reuse/error and expiry without new calls. Replace custom-entry-only durable path. Codemode/storage docs. |
| DE38 / DE37 | Durable codemode models catalog, classify/image internal nested tools, secret stripping, max-four concurrency, structured errors/usage/image notes and cancellation. | Fake provider model operation matrix, paid-effect kill/interrupted uncertainty, catalog header redaction, slot-wait not launched after guest end, usage once; live provider capability probe if auth available. Model/codemode capability docs. |
| DE39 / DE38 | Content-free telemetry schema/report/trace/metric adapters and host callback error containment, optional exporter integration using current telemetry architecture. | Compare submit-root/phase/entry/replay/report traces and active task gauges at terminal/close/reopen; secret/prompt/tool-output sentinel absence; throwing exporter cannot alter correctness. Observability docs. Release 1.5: tagged reports with `storage_failed`, `task_interrupted` and `telemetry` host errors, without `task_parked`, and contained telemetry adapter failures (bridge U03, U34–U36). |
| DE40 / DE39 | Portable JSONL storage alternative with main markers, sidecars, torn-tail recovery, detach, reclamation and explicit fsync guarantees; same storage port, never dual writer. | Run entire storage conformance plus sidecar/marker/flush/rename/unlink crash cuts, missing confirmed data corruption, failed reclamation and stale descriptors. Compare memory/SQLite/JSONL outcomes. Storage backend docs. Release 1.5: a batch commit call appends all sidecars, then all markers in one write (bridge U07). |

### Milestone D — native adoption, migration and final parity gate

| ID / dependencies | Concrete change and seams | Acceptance / crash cuts and documents |
| --- | --- | --- |
| DE41 / DE40 | Unified native product persistence adapter and explicit legacy JSONL-tree migration/export/import; preserve existing IDs/branches/compactions/custom entries/images without inventing past task execution. | Copy to private staging, validate, atomic activation marker/pointer under source+destination locks; SIGKILL every migration cut leaves old authoritative or new authoritative, never both writable; repeat idempotent; rollback selects one authority. Existing strict tree reopen/export fixtures. `session-tree.md`, `session-storage.md`, migration guide. |
| DE42 / DE41 | Terminal integration via existing reducer/projection/session controller: durable queue/progress/retry/compaction, reopen picker, subagent conversation/task inspection, recovery notices and clean disconnect. | Linux/macOS real PTY: kill streaming/tool/subagent, reopen renders committed state; no duplicate visible results, safe abort/EOF/terminal restoration, tree/fork workflow compatibility; isolate theme/HOME/state and restore pi theme. TUI/help docs. |
| DE43 / DE42 | Native JSON/RPC and public SDK parity for submission/status/watch/recovery/task/queue/tree controls with existing protocol compatibility. | RPC disconnect/reconnect under active work, stable sequence keys, abort/retry/compaction/config while running, bash and nested output, SDK same store then TUI reopen; standard automation comparison gate stays green. SDK/RPC docs. Release 1.5: a read-only viewer open (bridge U56). |
| DE44 / DE43 | Stable integration: make durable execution the supported native default after campaign gate evidence; remove temporary opt-in restriction/duplicate execution ownership and migrate old entry points directly. | Exercise every supported start/continue/resume/in-memory/test injection path; legacy files stay explicit until migrated, default never auto-imports private raw data into workflow archive; unsupported extensions/capabilities show actionable error. Update all architecture/onboarding/default/storage/release docs. No deprecation aliases. |
| DE45 / DE44 | Independent end-to-end acceptance audit, final comparison matrix/evidence and release readiness. Fix discoveries only in scoped follow-up slices with their own checks/review/commit/push. | Every P row has passing comparison/test/review/commit evidence; compare all included exported surface groups, subprocess crash matrix, provider wire families, real WASI, cross-mode migration and bounded performance; no open correctness or required-parity rows. Final independent Opus review and main CI/ref confirmation. Revisit deviation D1, the line-held Session instead of group commit, with measured throughput (1.5 bridge). |

DE44's default switch is one small final adoption change, **not** permission to
postpone regression testing until it. Every earlier integration slice must keep
the existing native path releasable and test its affected boundaries. The
comparison ledger can become complete before DE44, then DE44/DE45 rerun the
whole goal gate on the actual default. Full parity is not declared at DE12,
DE28 or DE40.

## 6. Verification and measurable completion

### Reference comparison, not self-grading

DE01 generates finite, sanitized traces from pinned Pi with fake models/envs and
from Python against equivalent scripts. Canonicalize only declared representation
differences: ID remapping, clocks, async scheduling of independent events and
Python field names. Preserve causal ordering, entry content/identity, effect
counts, settled outcomes, partials, snapshots, queue selection, usage, waits and
ownership. Keep rich JSON field assertions; dataclass equality omits important
compare=False fields. Include negative fixtures proving the oracle detects a
lost field, repeated effect, post-abort write and stale head. Reference tools
are verification only; product code never imports/runs them.

Storage/env conformance cases are ported from upstream testing exports, with
source names and fixture provenance. Each matrix row points to concrete Python
tests and source-derived reference cases. A different-family reviewer checks
whether the reference adaptation actually tests the contract. A mismatching
required row blocks parity; an approved platform/language exclusion must point
to section 1 rather than a broad catch-all allowlist. Future upstream changes
are reported separately, not mixed into the frozen gate.

### Crash and race cuts

Use actual subprocess death (`SIGKILL` as well as deterministic hard exits),
barriers and independently opened readers. For each important transition test:
queued admission; intent committed before invocation; effect before result;
result before commit/ack; commit before publish/observer ack; partial throttle
and terminal flush; abort mark before signal; child completion/owner hold;
retry/sleep/poll deadline; queue boundary; fork/migration activation; codemode
journal commit/delivery/ack/new-call gate; JSONL marker/reclamation. Reopen and
resume twice, verify stable final states and actual effect counts. Do not equate
an admitted attempt counter with a network/effect invocation counter.

Inject real write refusals plus before/after-COMMIT exceptions, failed reads,
failed ID allocation/close, interrupted schema migration and malformed/corrupt
confirmed records. Acknowledgement loss must yield either recovered committed
state or a safe no-result state, never duplicate successful side effects. Every
unsafe uncertainty case asserts no invented success. Concurrent barriers cover
all readers/writers of session state, not just the scheduler. If two reviews find
the same shared-mutable-state defect class, stop implementation and correct the
written contract before more code.

### Provider, privacy and operational evidence

Offline native wire tests cover exact-target vs changed provider/API/model
projection, all canonical rich fields, cache identity, usage normalization,
compaction/retry/deferred/error paths and credentials reconstructed from auth.
One supported live provider exercises start/stream/kill/reopen/tool/retry/cancel
and cache/session identity before stable default adoption. Record real attempts,
provider request IDs and cost uncertainty without secrets or raw payloads.
Unavailable other-provider credentials remain an explicit live-evidence limit;
they are not a reason to skip their deterministic wire/conformance tests. A
missing capability needed for the one supported live path blocks that acceptance
item; the coordinator reports it instead of fabricating a pass.

Product SQLite/JSONL, attachments, spill files, task checkpoints and migration
staging contain private full content; directory/file/journal permissions and
backup/export/delete/retention behavior must be explicit. Existing global
workflow archives keep their immutable metadata-first lifecycle; never sync a
live execution DB through finalized-record recipes. No auth headers, credentials,
raw tool errors or full transcripts in telemetry, summary-safe workflow events,
review status or committed fixtures. Raw product state may be read only where
the user explicitly selected that session. Read-only inspection does not create
stores or force unavailable code migrations.

Benchmarks compare useful semantics: long histories, high-fanout/parallel tasks,
document cache at retention zero/default, base-plus-tail reads, event coalescing,
large output and codemode replay. DE01 records hardware/reference workloads;
each owning slice sets and reviews a practical memory/latency/recovery budget
from those baselines. Avoid arbitrary claims of equal TS throughput. An
unbounded scan/replay tail on each provider turn or retained terminal task graph
is a correctness/maintainability issue to fix before final acceptance.

### Historical plan-only validation

The original planning change ran whitespace, documentation build/rendered link
checks and focused documentation checks that covered changed contracts. It did
not repeat the approximately 16-minute full implementation check solely for new
prose. The future DE00 implementation/evidence import and **every subsequent
implementation slice** still run the required full checks. Validation logs use
one unique scratch directory per run; retain command, exit status, full output,
base/head and review verdict, then record only summary-safe outcomes in archive.

## 7. Fresh-session execution protocol

The coordinator's fresh-session handoff must carry the reviewed plan/audit paths,
exact upstream ref, baseline commit and its local
`refs/pipy/baselines/durable-2026-10-19` locator, current dirty inventory and
plan-review log. Verify the locator resolves to
`16e65c41c25ed6b4495d5356a3ce8d3b30ba8a63` before using it.
It uses the `multi-agent-coordination` skill and any work-ledger requirements
applicable to the future session; this planning writer starts no campaign or
work-app mutation. Implementation workers are **GPT-6.1 Sol HIGH**, as selected
by the owner. Assign one writer for one bounded DE slice at a time on `main`;
parallel workers may investigate or review read-only, with file ownership and
explicit dependency barriers. A planning/implementation worker cannot grade its
own slice or final parity. Do not silently switch model/provider/effort.

Before the first commit, preserve and classify all dirty state, confirm reviewed
plan changes, and stage only the slice. DE00 imports the existing experiments
rather than losing them in a fresh checkout. No branch/worktree policy exception
is implied. Never discard someone else's staged changes or include unrelated
changes as a convenience. If pre-existing unrelated work prevents a meaningful
green baseline, document the exact failure and scoped remedy instead of folding
it into a durable slice unnoticed.

For each slice: read its dependencies and source contracts, write the concrete
small work order, implement/tests/docs, run focused and full gates, obtain fresh
read-only **Opus 5.5 HIGH** review via `claude-review-loop` and
`cross-agent-review-cycle`, address material correctness findings, then commit
and **push main**. Record pushed SHA, tests and review in the acceptance ledger
before advancing. No ad hoc dollar budget cap or write-capable reviewer bypass.
If the approved reviewer/model/auth is unavailable, **fail closed**, preserve the
work, report the blocker and stop dependent delivery. Tool/operator failure is
not an operator override pass or permission to substitute another reviewer.

There is no fixed review/retry round count. Follow value-driven cycles: continue
while findings materially improve correctness, maintainability, tests or durable
docs; record why another round is valuable. Stop on clean evidence or the
canonical diminishing-return signals. Precision questions in a plan belong to
the owning slice; unresolved implementation correctness remains blocking. Shared
mutable state defects are never deferred. The campaign's mandatory
**different-family CLEAN** gate is retained: if material findings or a non-clean
verdict remain when value diminishes, report a blocked slice; do not relabel an
advisory result CLEAN. No redundant pass after a clean reviewed artifact without
changed scope/risk. The plan review itself may close on a clean first pass.

After each slice, update docs/changelog/evidence, append summary-safe role,
review-outcome and validation events to the active archive, commit and push only
when gates pass. After final DE45, require the entire matrix and actual native
default path to pass, confirm main/remote CI and report exclusions/live limits
separately. Do not substitute a generic parity score or existing MCP goal-check
for this durable feature's acceptance.

**Owner decisions of 2026-10-21 (appended; earlier history unchanged).** From
DE02b1a onward, Claude Code `claude-opus-5-5` HIGH implements and repairs, and
Codex `gpt-6.1-sol` HIGH reviews through `codex-review-loop`. This supersedes the
GPT-implements/Opus-reviews assignment above for later slices only; earlier
slices remain recorded as GPT-implemented and Opus-reviewed. GitHub CI is no
longer a delivery gate (Actions quota): delivery requires local `just check`, a
Codex CLEAN review and the pushed SHA verified with `git ls-remote`. Docs for
DE02a2b and later slices claim no CI result. The "no branch/worktree policy
exception" rule above is withdrawn: `AGENTS.md` now allows short-lived branches
and worktrees, so independent slices may run in parallel and merge to `main` in
turn. Dependent slices still wait for their dependency to land on `main`.

**Owner decisions of 2026-10-21, later the same day (appended; earlier history
unchanged).** New implementation dispatches run Claude Code `claude-opus-5-5`
at **MAX** effort instead of HIGH; repairs and review continue as above. Review
and repair cycles still run per slice under the value-driven rules; the owner is
asked only when a slice would exceed 12 review rounds.

**Owner decision of 2026-11-03 (appended; earlier history unchanged).** The
durable target moves from literal release 1.4.0 to literal release 1.5.0,
commit `f9a26365568127461c47a07a37dcb42c140a3ac5` (tag `v1.5.0`), not
postrelease HEAD. The [1.5 bridge](2026-11-03-durable-release-1.5-bridge.md)
classifies every change since release 1.4.0 and orders the bridge slices: R15-1
reference re-pin, R15-2 restart parking and retry removal with restart-limit
endings, R15-3 batch Storage commit and R15-4 watch, report and observer shape
renames. The DE16 remainder resumes after them. pipy keeps its Session line held
through storage instead of adopting upstream group commit (deviation D1): it is a
legal 1.5 schedule with a performance-only cost, revisited at DE45. DE17 drops
parked-work wake behavior and takes the 1.5 charge for a request in flight at
host death. The section 4 and section 5 rows whose acceptance changes carry
release 1.5 clauses dated by this note; their earlier text stays. Release adoption rule: pin literal
release tags only, and adopt a later release only by owner decision, never in
the middle of a slice and preferably at a milestone or bridge boundary. Earlier
1.3 and 1.4 receipts stay historical, no PASS is rebound, and all 43 P rows
remain OPEN.

**Owner decision of 2026-12-28 (appended; earlier history unchanged).** pipy
durable follows the current Pi release. The target moves to literal release
1.12.0, commit `145f6b3a1f9239e82e587ad60a17290227ae1b55`; the
[1.12 bridge](2026-12-28-durable-release-1.12-bridge.md) classifies the changes
and orders the packages. This replaces the release adoption rule above: a new
release no longer needs its own owner decision or a milestone. It is still a
literal tag, and never adopted in the middle of a package. The receipts of the
43 P rows stay 1.5.0 evidence until the reference chain runs against the new
target.

## 8. Effort, decision points and stop conditions

The earlier **2–4 engineering-week** quote sized only the bounded opt-in
completed-message headless feature. It is historical experimental guidance, not
an estimate for this plan. Adding a production task kernel and review gates may
make even Milestone A **4–7 engineering weeks** at current low-to-medium
confidence. The full campaign is approximately **22–38 engineering weeks** of
implementation/integration/verification, plus contingency for WASI determinism,
extension migration and native mode adoption. A single writer/reviewer delivery
lane suggests roughly **6–10 calendar months**; read-only investigation can
reduce waiting, but shared mutable runtime work and serial gates do not scale
linearly with more agents. These are planning ranges, not delivery promises.
Re-estimate after DE12 and DE36 from measured slice throughput and defects.

The main architectural decisions are made here: Python-native scheduler and
semantic parity, SQLite authority first, complete alternative backends later,
conservative first milestone followed by Pi interrupted-error continuation,
versioned explicit extension contracts, deterministic Python replay and a final
native default/migration step. No unresolved owner preference is necessary to
begin DE00 after the reviewed plan is approved for future execution. Review may
identify a genuine scope decision; record it explicitly rather than making up
an answer or stopping for routine file/API naming.

Stop and report a concrete blocker for: unavailable mandated reviewer/auth;
unresolved correctness or shared-mutable-state findings; inability to reproduce
required reference behavior; an unsupported deterministic guest path that would
admit duplicate effects; unpreservable existing private data; or a live acceptance
requirement lacking the needed authorized provider/capability. Preserve work and
logs. Routine implementation uncertainty calls for a smaller slice/probe, not a
silent scope cut or an unattended endless review loop.


### Python Storage ingress and authority

Every public document-point ingress admits only exact built-in `str` value
`current` or exact built-in positive safe `int` Seq before any value comparison,
coercion, hashing or diagnostic representation. Subclasses and foreign Python
objects are invalid input, not alternate JSON/Point representations. No arbitrary
caller hook may run under the Storage authority. Owned query/address/write DTOs
admit their values before backend use. The same close linearization and every
method's closed refusal remain; no reentrant lock or calling foreign hooks outside
the lock substitutes for admission. Valid numeric document points remain the
declared unsupported historical boundary in a2b. Raw document content.version is
a separate finite-number role:0/-1/1.5 are retained by raw Storage, independent of
later positive-safe defineDoc definition validation. Original future rows and
cumulative Session/document requirements are unchanged.


### 2026-10-22 implementation ownership and DE03c1 delivery

DE03c1 landed on `main` and origin at
`1563bb6871f869abfb93d704b01c637b2b2ef7c1`. Claude Opus 5.5 implemented;
Codex `gpt-6.1-sol` HIGH reviewed: round 1 three Warnings, round 2 one Warning
caused by that repair, both repaired, then round 3 CLEAN. Local `just check`
reported 15,184 passed, 2 skipped, 54 xfailed and the known docs-preview
load flake; isolated `tests/test_docs_build.py` passed 16/16. No CI result is
claimed. The 54 strict xfails and seven pending document ports belong to c2.

From DE03c2 onward the owner's current instruction is Codex implementation and
repairs, with independent Claude Code `claude-opus-5-5` HIGH review solely
through `claude-review-loop`. Earlier roles remain historical: GPT implemented
DE00–DE02a2b; Claude Opus 5.5 implemented DE02b1a–DE03c1 with Codex
`gpt-6.1-sol` HIGH review. Work proceeds on `main`, with independent parallel
slices allowed in their own temporary worktrees. Local `just check`, strict
docs build and rendered link checks for changed documentation, independent
CLEAN of the exact tree, push and `git ls-remote` confirmation are the delivery
gates; GitHub CI is not a gate. The owner permits up to twelve review rounds
per slice before asking again, with the value-driven stopping rule still binding.

The DE03c2 work order reconciles its earlier acceptance wording: c2 pins D2
(b) and (e) through native Memory/SQLite/reopen contract cases; actual paired
Pi SQLite probes of all D2 (a)–(f) belong to DE03d. Nothing removes cumulative
DE03 acceptance or closes a P row.

### DE06 pre-runtime codec split (2026-10-22)

DE06a depends only on delivered DE02a1 and the existing canonical DTOs; it is
an additive codec without scheduler or Session integration. DE06b depends on
DE05 and DE06a and owns the actual task checkpoint/envelope integration. DE06
remains cumulatively incomplete until both children and every original
acceptance cell pass; all 43 P rows stay OPEN. Current owner assignment: Codex implements and repairs;
Claude Code `claude-opus-5-5` HIGH reviews through the installed harness. Earlier
GPT and Claude implementation/review provenance above remains historical.

DE03c2 subsequently landed at `a2c4c6d2595e7c782d139b0380f918ac24887efd`.
DE03c is delivered. DE03d1 subsequently landed at `8ab38d20`; DE03d2 landed at `2dba6008`
and cumulative DE03d/DE03 are delivered. DE06a landed at `caf4d34e`;
DE06b remains OPEN and cumulative DE06 remains IN_PROGRESS. All43 P rows stay OPEN.


### DE04 coupled current-document split (2026-10-22)

DE03 completed with DE03d2 delivery `2dba6008`. DE04a implements typed current
document behavior and task lifetime on the existing authority; DE04b retains
all checkpoint rollback acceptance through a bounded early real operation/delta
prerequisite, without reassigning it to DE27. DE04 completes only after both
children; DE05 still depends on complete DE04. All43 P rows remain OPEN.

DE32a subsequently landed at `52ecc1fc`; DE32 remains IN_PROGRESS and DE32b
OPEN. DE04a subsequently landed at `e6c1239d`, with its exact reviewed tree,
green full check and push/remote confirmation. DE04b1a subsequently landed at `6e3b838f`; DE04/DE04b/DE04b1b remain
IN_PROGRESS. S delivered supplied current deltas/schema2 at `8c8f30d7` with
verified final gates and push/remote confirmation. T adds an independent pure
provenance/ops prerequisite delivered at `71cb8c91` with verified final gates.
The owner selected the persisted value for J. J is IN_PROGRESS, split before code
into default-policy integration DE04b1b3a and checkpoint/unload DE04b1b3b. See the [S contract](../durable-current-deltas.md)
and [T contract](../durable-draft-tracker.md).
DE05 still waits complete DE04.


2026-10-23 completion: the progress narrative above records earlier admissions.
DE04b1b3b now completes the retained J/b1b/b/DE04 acceptance; DE05 is next.
See [cumulative acceptance](2026-10-19-durable-execution-evidence.md#de04b1b3b-cumulative-acceptance).
All43 P rows remain OPEN.

### DE05 typed-creation admission (2026-10-23)

Recorded before code against delivered `9ce014d1`: DE05 splits into DE05a
(typed definitions and real typed creation) and DE05b (the coupled runtime,
reservation, scoped writes/memos, recovery, real process cuts and lifecycle join).
DE05 remains IN_PROGRESS and completes only after both children retain every
original acceptance cell. All43 P rows remain OPEN. The execution successor will
use one owner event loop/thread, consistently guarded scheduling state, and the
existing Session lifecycle as the sole sealing/backend-close authority. This
choice admits no fake invocation fence or callback-only join. DE14/15/16/23 and
other later requirements retain their original ownership.


### DE06b canonical checkpoint integration

DE06b joins the delivered DE05b runtime and DE06a arena through opt-in canonical
phase wrappers, prepared request semantics and provider/tool outcome envelopes.
All original DE06 acceptance is mapped in the
[evidence ledger](2026-10-19-durable-execution-evidence.md#de06b-canonical-checkpoint-acceptance).
Provider reconstruction uses shared native construction/auth policy, private
immutable material references and live credential rotation. Current catalog
families include explicit IAM target binding and Codex static headers. Actual
pinned task/SQLite serialization comparison has a declared persisted-number
projection; native field/type/privacy/wire evidence remains separate. No DE07
execution or P closure follows. DE07 is next; all43 P rows stay OPEN.


### DE07 generation admission (2026-10-24)

[Private native generation](../durable-generation.md) adds actual
prepare/request/receipt/settlement on delivered DE06b `69812fa5`, retaining the
original DE07/P15/P16/P17/P19 cells. Default rounds atomically admit all offered
real generation-owned pi.tool version2 children; DE08's sequential execution is
a separate boundary. Explicit upstream sequential-round staged admission remains
unsupported until its policy owner. A narrow allSettled admission is pulled
forward; DE08 retains direct owned-leaf execution/wake and DE15 general graphs.
The existing prepared-provider allowance pins one logical attempt; actual Codex
fake-SSE counts distinguish this from its standalone retry loop. No durable
partials or complete tool continuation is claimed. All43 P rows remain OPEN.


### DE08 owned sequential tool execution

[Private tool execution](../durable-tools.md) joins actual generation-owned
pi.tool version2 leaves through acknowledged intent, trusted stored/current
replay intersection, committed rich receipts and matching-parent allSettled
reconciliation on the existing Session line. Default rounds still admit all
children atomically; execution follows saved call slots and blocks later calls
when an earlier result is uncertain. Pending unsafe uncertainty remains a
validated nondispatchable pending checkpoint. DE09 supplies private completed projection; full interrupted-error
continuation remains DE13 and full graph/mode/extension ownership remains with
DE15/24/25/28/30. The actual paired profile compares a logical closed round,
not whole graph identity: Pi creates a successor generation task, while the
bounded native adapter advances its same parent with fresh request identity.
All original DE08/P20/P21/P22 cells and all43 whole OPEN parity rows remain.

### DE09 committed completed projection

[Private completed observation](../durable-completed-projection.md) reads actual
settled messages/outcomes, committed usage and saved tool-round ordering from
delivered DE08 `8571f88b`. Baseline capture and listener registration share one
real guarded synchronous Session line ticket; caller reentry is checked before
off-host scheduling. Cancellation abandons attachment immediately while actual
read/ticket lifetime remains owned through close and consumer-loop teardown.
One capture, one callback and one pending replacement bound observation.

Automatic notification and independent readers prove commit-before-callback.
Real SQLite SIGKILL cuts before callback and after ambiguous caller acknowledgement
reopen without reissuing old provider/tool effects; caller-owned keyed dedupe is
separate from watch state. Drain is a new capture plus successful delivery, not
runtime idle, persistent replay or exactly-once callback. Retained canonical
payloads preserve fidelity without exposing request/settings/material authority.
Pi public watch/watchEvents comparison covers declared logical completed facts,
with raw exact observations retained. Full DE28 watch/event semantics, DE26
partials, DE20/27 context, DE15/28 graph compatibility and DE27/28 quadratic
request-history debt remain. DE10 supplies private active compatibility/inspection/resolution;
DE11/12 own product activation. Original DE09 acceptance and all43 whole
OPEN P rows remain intact; final independent and delivery gates still apply.


### DE10 inspection and operator resolution

[Private inspection](../durable-inspection.md) reads committed allowlisted
metadata on the existing Session line without starting/recovering a scheduler,
executing task or port code, preparing requests, reading private material or
refreshing auth. Captured finite support is distinct from proven executability;
terminal reads need no current handler or credential and newer payload formats
remain outer metadata. Nonfinal/final terminate holds derive from committed
round slots/results rather than a fabricated status.

The same SQLite PathOwner performs a WAL-aware RO effective-schema preflight,
then current-only RW validation without migration. RO sidecar creation and RW
close/checkpoint maintenance are measured separately from logical record writes.
A closed scheduler-owned operation compares private expected state and actual
receipt presence/value on the Session line, checks real invocation retirement
and records a durable nonce winner. ANY receipt on pending blocked is held for
later repair, never retried or settled through this operation. An eligible retry
atomically preserves old uncertainty in private conversation audit, exposes only
aborted/operator_retry for the old tool and replaces its exact round slot/on with
a NEW authorized owned child. Explicit terminal ownerless generation retry uses
a new canonical seed/identity. Effects belong to subsequent acknowledged normal
scheduling; lost ACK/reopen returns the same winner.

Genuine pinned Harness.inspect/getTask compares declared logical metadata;
redaction, operator policy, OS ownership and native relational controls are
separate native proof. Full migration/automatic unsafe continuation/general
graphs/nested tools/control semantics remain DE13/14/15/24/25/30, product factory
and CLI DE11/12, and retention/publication budgets DE27/28/41. Original DE10 and
all43 whole OPEN P cells remain. Independent CODE CLEAN and final full/platform/
docs/two genuinely fresh19phase-chain receipts still gate commit and delivery.


### DE11 opt-in Python product session

[The async product facade](../durable-product-session.md) exposes create, exact
open, one admission-only submit, explicit resume, inspect/completed observation,
explicit new-attempt retry and actual close. It composes the existing native
SQLite/Session/scheduler authority, with a minimum guarded disable-and-quiesce
barrier and caller-loop control ownership. There is no legacy coordinator,
JSONL/volatile queue, second host, latest-row selector or second pointer commit.

The initial header/conversation is atomic and can reopen before input. The
accepted user entry, initialized generation and both initial identities commit
together. Derived generation retry preserves that seed and validates every
private audit edge; same-nonce winners recover and fresh siblings refuse.
Store-wide live preflight fences explicit resume. Unsupported Milestone A
capabilities refuse before effects. Physical acquisition/provider/tool/read/
finalizer lifetime survives canceled wrappers and retains SQLite ownership.

First prepare remains the private target/options/default/material binding
boundary. Unprepared reopen requires explicit current profile authorization;
after prepare drift refuses before effects. Before receipt a provider request
can be reissued and paid twice; unsafe tool uncertainty remains held and only
explicit new authorization creates another attempt. No exactly-once claim.

Actual public SQLite/fake-wire/SIGKILL and genuine pinned public
Harness/Conversation comparisons retain raw observations and declared common
completion/admission facts. Native-only product/lifetime policy is not Pi API
parity. Original DE11 acceptance and every whole P cell remain intact. DE12
retains CLI/live acceptance and the full P16 boundary comparison, DE13 unsafe
continuation, DE15/28 graph shape, DE18/19 queues, DE20/26/27/28 views/streams,
DE27/28/41 publication/retention budgets and DE41–44 broader/default adoption.
Independent CODE CLEAN/full/platform/docs/two fresh20phase chains gate delivery.

### DE12 opt-in headless CLI

The [explicit command family](../durable-headless.md) composes the delivered
async factory, selection, admission, inspection, completed output and close APIs.
It routes before legacy parsing/signals/settings. One manual caller loop owns
non-raising finite-domain signals and accepted acquisition/control/output/close
through physical join; ignored signals remain ignored and arbitrary handlers/
off-main execution refuse before effects. Pipe/FIFO/regular-file stdin is bounded;
TTY stdin refuses. Explicit credential flags are absent; existing auth authority
is used only on execution paths. Passive inspect/unprofiled terminal reuse do
not instantiate a catalog, auth, providers or tools.

Original DE12/Milestone A cells remain: real subprocess assistant/tool/final
SIGKILL and reopen, same-owner read-only/missing/busy/version refusal, unsupported
capabilities before effects, actual rich/absence/saved-usage output, fake family/
SSE wires, signal/output/physical lease and live-when-available acceptance.
A bounded actual synthetic Codex probe completed and terminal-reused without an
HTTP/paid-attempt count claim. Full supported live lifecycle stays later work.
The genuine headless-cli-v1 oracle compares only declared Harness logical
completed facts and P16 retention relations. Pi resolves current model at request;
native refuses prepared-target drift before transport. Exact raw differences
remain, not a whole-P16 or CLI/API parity claim. Unsafe continuation is DE13;
all43 whole P rows and every later owner remain OPEN.

### DE13a normal details ABI prerequisite

[Normal tool details](../tool-details.md) are detached finite JSON with separate
absence, explicit null and old-v1 unspecified states. Transform omission has a
separate unchanged marker. Normal executor/AgentLoop/JSONL paths never replace
an absent final result with a prior partial; that policy belongs only to a later
durable retained gate. The generic final domain gains no progress size/depth cap.

Normal iterative snapshots preserve native JSON values: tuple descendants
normalize to arrays and arbitrary finite integers retain their value. Old deep
message/v1 data and exact strings/keys have no new recursion/text-copy gate.
Canonical/durable ingress remains exact plain JSON and finite binary64;
nonexact integers refuse before a result commits, without rounding. Ordinary
SDK compatibility and strict durable SDK refusal are separate acceptance cases.

New arenas select the oldest lossless codec. Known v1 arenas preserve original
fieldsets, declarations and encoded bytes, including retained next-request
history; rich value/presence and optional finite NestedCallEvidence select v2.
Receipt/output outer v1 composes its independently versioned arena. The headless
run output is v2, with explicit details_state. Mapping/absent nested outputs keep
the legacy channel; nonmapping details keep their original value plus one typed
finite actual-call record, propagated through real normal consumers.

Actual DTO/serializer/executor old-source failures, real Memory and public
SQLite/terminal CLI/reopen, normal hooks/UI/render/export/SDK and genuine pinned
Harness normal final values/next history provide the bounded prerequisite.
Canonical v1 identity, deep finite JSON, scalar/array/null/absent/false/zero,
mutations, exact native arenas and native-only nested evidence are separate
controls. Parent DE13 unsafe interruption, failed-with-result validation,
retained progress, current-callability/upgrade and next-seed fencing remain
unimplemented here. Parent PLAN R3 remains ISSUES with a void-sink infrastructure
warning; no known child-escape implementation may land in the retained-gate slice.

The future retained progress policy is explicitly provisional, not full finite
Pi parity: DE26/33 must resolve progress capacity/timing/domain and DE27/28 must
resolve full graph/DB amplification before default/full-feature acceptance.
Physical invocation/callback/finalizer ownership and no-throw void streaming
remain mandatory later tests. This prerequisite does not close P15/P20/P21 or
any other whole P row. Independent CODE CLEAN and current source-bound full,
platform, docs and two fresh complete22phase chains still gate delivery.

## DE14b5 bounded older-definition continuation

B4 delivered at `3f5473d49b590bee891f4f04b635a643edd1f3c2`. The
[B5 contract](de14b5-orphan-task-too-old.md) supplies private explicit orphaning
only when the captured definition is present and strictly older than the stored
generic task. It preserves B4 strict graph/final admission, terminal retirement
and worker joins; fitting and migration are never eligibility oracles. Actual
core development is source-qualified in the [evidence](../evidence/de14b5-orphan-task-too-old.md).
Broad/reference sources are integrated and direct development is source-qualified.
At the 2026-10-29 development checkpoint, CODE and final gates were still pending;
later acceptance is recorded in separate receipts. Parent criteria remain open; public abort and other
blocked reasons are deferred.

## DE14b6 observed failed-migration continuation

B5 delivered at `facea5d1e40b2bca033237ddcff45de8303621f9`. The
[B6 contract](de14b6-orphan-failed-migration.md) implements private settlement only
for an actually observed failure of the current owner's strictly newer captured
Binding. Generation and memo identity are read together under the condition on
the Session commit line; inspection text or absent migration support is not
sufficient. Existing cache writers, strict graph, transaction retirement and
owned lifetime remain unchanged. The [matrix](de14b6-orphan-failed-migration-tests.md)
and [dated development evidence](../evidence/de14b6-orphan-failed-migration.md)
separate paused native controls from the actual retired-enabled/Pi enabled-quiescent
common lane. Later independent CODE and final acceptance use their own receipts.
Public/general abort, active/cascade/completing work and all parent criteria stay open.

## DE14b7 absent-migration continuation

B6 delivered at `8c01b35ed0f98726d6d50ce00877cbc273de13cf`. The
[B7 contract](de14b7-orphan-missing-migration.md) supplies structural settlement for
strictly newer captured code with no migration handler. A separate closed internal
eligibility selector maps to existing `migration_failed`; B6's genuine observed
current-binding authority is unchanged. No fitting, task callback or manual cache
change occurs in the action. The shared strict graph, terminal publication,
backend retention and lifetime rules remain authoritative. The
[matrix](de14b7-orphan-missing-migration-tests.md) and
[dated evidence](../evidence/de14b7-orphan-missing-migration.md) separate actual core
results from later integrated, independent and final validation. Parent criteria
remain open; general abort and active/cascade/completing work are deferred.

B7 subsequently delivered at `5a9bb4874a158427fb5876670064ce2cc838789f`;
its historical development and final delivery are separated in the
[B7 evidence](../evidence/de14b7-orphan-missing-migration.md).

## DE15a bounded read prerequisite

The [ordinary-owned-live contract](de15a-ordinary-owned-live.md) extracts only a
private transaction-local graph query from DE15. Capture precedes table writes;
subsequent queries use the same actual SyncTx lifecycle and staged write-kind
authority. Global graph refusal does not replace outer commit validation or the
two existing execution/admission fences. The [matrix](de15a-ordinary-owned-live-tests.md)
and [dated core evidence](../evidence/de15a-ordinary-owned-live.md) govern its
remaining integration. Full DE15 ownership mutation, waiting/completing, DE14/P07,
DE15/P09 and all 43 parent criteria remain open.

The 2026-10-29 isolated Broad22 and Reference23/three paired-schedule outcomes
are recorded separately in [DE15a evidence](../evidence/de15a-ordinary-owned-live.md).
The additive ordinary-owned-live profile does not expand the work order to
execution admission, completing, public retry or any parent closure.

## Product same-task retry continuation

The private ordinary-owned-live prerequisite was delivered as DE15a at
`2da6ee7a5fa4b67e4693f4fd523bd7d47a7a6345`. It does not replace scheduler
ownership or strict orphan fences and does not close DE15 or any parent parity
criterion. Its dated development records remain historical.

The next bounded Product change admits owned selected-run continuation after a
real same-task reset/admission ACK. Public resume joins active same-selection
work, with an owned pre-ACK handoff that waits for actual cleanup before its
own-authority fallback. A new retry refuses active same-selection work rather
than queueing another reset. A healthy settled public resume performs fresh
preflight. C1/C2/nonce/receipt/catalog and conservative live-work fences remain
unchanged; no general owned-task execution, public abort, completing/cascade,
live restart-limit settings or persistent operation state is added.

Release 1.5 removed `retryTask()`, and bridge slice R15-2a removed this
Product retry, its post-ACK `continuation_failed` latch and the one-shot
`retry-task` command. Resume keeps the run ownership, physical close precedence
and body-error preservation described under
[Product run ownership and close errors](../durable-product-session.md#run-ownership-and-close-errors);
[restart parking](../durable-restart-parking.md) describes what remains of DE14a.
At the 2026-10-29 implementation checkpoint, private Core/affected checks and
ordinary whole quality are being established on exact source epochs; independent
Broad/reference, integrated CODE and final acceptance use separate receipts.
The accepted PLAN gate was terminal advisory, not CLEAN; its sole stale-header
suggestion was removed before implementation. This paragraph makes no runtime
PASS or full campaign closure claim.
