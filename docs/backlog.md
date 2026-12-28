# Pipy backlog

Status: sole active task index, rewritten 2026-09-29; upstream scope decision
updated 2026-10-04, 2026-10-12 (MCP1 selected), 2026-10-14 (MCP1 audited),
2026-10-15 (MCP1 goal-check tracks merged), 2026-10-16 (MCP1 done), and
2026-10-17 (main/history, docs, and Python compatibility audit).

## Status

- **Release 0.3.0** (2026-09-30) collects the post-0.2.0 parity slices; see
  `CHANGELOG.md`. Parity work is now in **maintenance mode** (owner decision
  2026-09-30): prefer gaps a user can see, and run `just catalog-drift` and the
  Pi comparison gates (`session_tree_pi_comparison.py`,
  `automation_pi_comparison.py`) weekly.
- **D0–D8 daily-use program: complete** (2026-09-09). It covered semantic
  compaction, product sessions, request budgets, retry, shared queue and RPC
  controls, RPC bash and cross-provider replay.
- **Pi realignment to `4df157433`: done** (2026-09-29). MC1, CTX1, PC1, PC2,
  UX1, MC5, COST1, PR1/PR2, the gate and symlink repair, and DH1 landed; see
  [Done](#done-2026-09-29).
- **MCP1 MCP and codemode tool reach: done (2026-10-16).** The final goal
  check found Pi parity reached; the owner approved the merge to `main`.
  The live evidence and the recorded differences stay open; see
  [MCP1](#mcp1-mcp-and-codemode-tool-reach-done-2026-10-16).
- **CM1 Python codemode: done (2026-10-09).**
  Public codemode remains opt-in. T4–T11 and A–K evidence are indexed in the
  [acceptance note](specs/2026-10-09-python-codemode-acceptance.md#acceptance-and-closeout-index).
  Per-slice and cumulative review/check outcomes and main/CI/worktree closeout
  are recorded in the coordinator campaign report. UP1
  completed its selected-surface audit; DF1 still lacks other-provider live evidence.
- **Python compatibility:** Python 3.11–3.15. Full-suite CI covers 3.11,
  3.14, and 3.15; real-PTY checks cover Linux/macOS on 3.14 and 3.15;
  runtime-required codemode probes cover Linux on both. Codemode's guest
  remains pinned to CPython 3.14.7. Use `uv run --frozen pytest --co -q`
  for the current test inventory; old release-branch counts are historical.
- **Not verified live.** openai-codex has live evidence for `gpt-6-sol` at
  off/medium/max and `gpt-6-luna` at low/max: effort values, footer, cache hits,
  a real repository task, steering, cancel, manual and automatic compaction
  (semantic summaries were accurate), retry, resume, fork and a switch between
  the two models (DF1). Anthropic 5.x, xAI, Copilot, Bedrock and Google have no
  credentials here. They and cross-provider answer quality are still covered by
  fake-transport tests only.
- **Pi comparison gates:** session-tree and automation comparisons passed again
  on 2026-10-17 against `c268154ca`. Freshly regenerated catalog data now shows
  17 unallowlisted differences across 97 shared rows, with no stale allowlist
  entries; see UP2 below. The earlier CLEAN result used September data.

This document owns direction, order and task IDs. A queue item is a bounded
work order. It does not override a current runtime contract (see
[Contract map](#contract-map)). The per-slice D0–D8 narrative, the contracts
and the review evidence are archived in
[archive/backlog-2026-09.md](archive/backlog-2026-09.md).

## Evidence baseline

The queue below was baselined against these checkouts on 2026-09-29:

| Repository | Commit | Notes |
| --- | --- | --- |
| pipy | `23fdc99b` | `main`, clean (re-baselined by DH1) |
| pi-mono | `4df157433` | `packages/coding-agent` 0.87.1 plus Unreleased |
| tau | `15ca794` | latest tag `v0.4.5` |

Pi paths below are relative to `~/src/pi-mono` and tau paths to `~/src/tau`.
Pipy paths are relative to `src/pipy_harness/native/` unless they start with
`docs/`, `tests/` or `scripts/`. Line numbers are as of the baseline.

## Working rules

- **`main` integrates; one writer per checkout.** Work lands on `main` in
  small committed chunks, with one writer per checkout. Independent slices may
  run in parallel in short-lived worktrees and merge to `main` in turn
  (`AGENTS.md`). Read-only investigators can run concurrently. They report
  findings and do not edit this index.
- **Checks.** Run focused tests plus `just check`, and run `prek` when
  `.pre-commit-config.yaml` exists. Add `just docs-build` for doc changes and
  the PTY smoke tests for terminal changes. Test fixtures isolate HOME, so do
  not wrap `uv` or `just check` in a temporary HOME.
- **Review.** Use a fresh read-only reviewer that is separate from the
  implementer. Default to a different model family through the installed
  review-loop skills: Codex/Pi implementations use Claude Opus 5.5 at medium
  effort; Claude implementations use Codex. Pi review gates use only
  `openai-codex/gpt-6.1-sol`. Honor an explicit owner-selected reviewer and
  never present a same-family review as different-family evidence. Cycles follow the **diminishing-returns rule** in `AGENTS.md` (Review
  budget, `eb851ce`), which has no fixed round cap:
  - Docs and plans can close on a clean first round.
  - Code continues only while rounds produce new, material findings.
  - Stop on self-inflicted churn.
  - Correctness defects in shared mutable state are exempt from every stopping
    rule.
  - Unresolved Critical/Warning findings block the commit.
  - Advisory findings are never reported as `CLEAN`.
  - The parity-loop workflow keeps its stricter different-family CLEAN gate.
- **Docs travel with behavior.** Each item updates its user docs, its topic
  spec and `CHANGELOG.md` in the same commit.
- **No deprecation shims.** Realign pipy-only surfaces to Pi directly.
- **Privacy is not a reason to diverge from Pi.** The metadata-only workflow
  archive stays separate from the full-content product session tree.

## Current queue

For the 2026-11-30 status, parked branches, owner decisions and the next
bounded packages, see the [durable execution plan](durable-plan.md).

The owner requested the full [native durable execution plan](specs/2026-10-19-durable-execution-plan.md)
on2026-10-19, initially against Pi durable1.3.0. On2026-10-29 the owner changed the target to literal release1.4.0 at
`4a080252f06caf63a525d7873c5d94d3c23887e0`; see the [release bridge](specs/2026-10-29-durable-release-1.4-bridge.md) and the
[published-surface audit](specs/2026-10-19-durable-upstream-audit.md). On 2026-11-03 the owner moved the target to literal
release 1.5.0 at `f9a26365568127461c47a07a37dcb42c140a3ac5`; the [1.5 bridge](specs/2026-11-03-durable-release-1.5-bridge.md)
orders the bridge slices R15-1 to R15-4 before the DE16 remainder (see [below](#release-15-bridge-2026-11-03)).
**Execution is authorized; DE01a, R1 and DE01b1–DE01b3b landed; DE02 landed (DE02a1, DE02a2a, DE02a2b, DE02b1a, DE02b1b, DE02b2a, DE02b2b and DE02b3); DE03 is split a→b→c→d, DE03a and DE03b landed, and DE03c is split c1→c2 with DE03c delivered and DE03d split d1→d2, d1+d2 and cumulative DE03d/DE03 landed at `2dba6008`. DE32a landed at `52ecc1fc`; DE32 is IN_PROGRESS and DE32b OPEN. DE04a landed at `e6c1239d`; DE04b1a landed at `6e3b838f`; S (DE04b1b2) landed at `8c8f30d7` with supplied current deltas/schema2 and verified gates; T (DE04b1b1) landed at `71cb8c91`; DE04b/DE04b1b/J are complete through the checkpoint/unload join. Owner policy266 selects the persisted value; default-delta DE04b1b3a landed at `33d39457` and checkpoint/unload DE04b1b3b completes cumulative DE04 acceptance. DE05 is complete through typed-creation DE05a and the DE05b runtime/recovery/lifecycle join. DE06a/DE06b and cumulative DE06 are complete; DE07 native generation supplies the bounded request/receipt/settlement and admission join; DE08 supplies private tool execution/receipt recovery, DE09 completed-message projection and DE10 private inspection/operator retry; DE11 supplies the opt-in async Python product session; DE12 supplies the opt-in headless CLI and bounded live acceptance; DE13a supplies the bounded normal-details ABI prerequisite; DE13b retained reporting and ordinary error continuation landed at `a069a8a`; DE13c1 recovered-execute interruption landed at `5897353`; bounded explicit historical adjudication landed at `06823ad`; DE14a bounded restart parking and same-task reset landed at `48fd187`; DE14b1 bounded generic cold migration landed at `2d3c7c0`; DE14b2 owner-local restart-policy publication landed at `be63fcd1`. DE14b3 private idle definition publication landed at `ad21f13`. DE14b4 explicit missing-definition orphaning landed at `3f5473d`. DE14b5 explicit older-definition orphaning landed at `facea5d1`. DE14b6 observed-failure orphaning landed at `8c01b35`; DE14b7 absent-handler orphaning landed at `5a9bb487`.**
DE01a landed at `97d623f`; its failed initial CI is historical. R1 landed at
`35142ec` with audited [CI 39255373624](https://github.com/ephes/pipy/actions/runs/39255373624)
successful in all ten jobs. DE01b1 landed at `7acf5f7`, independently reviewed
Opus5.5/high CLEAN0; [CI39270913622](https://github.com/ephes/pipy/actions/runs/39270913622)
succeeded10/10 (each full suite12,849 passed/208 skipped). Its first ISSUES
review remains historical in the evidence ledger. DE01b proceeds sequentially:
DE01b1 owns strict multi-case/provenance/projection plus H1/C1 and lost-field/
stale-head negatives; DE01b2 owns H2/H3/E1 and duplicate-effect/post-abort-write
negatives. DE01b2 landed at `28bc886`, actual Opus5.5/high CLEAN0 and
[CI39286240678](https://github.com/ephes/pipy/actions/runs/39286240678)10/10:
each full suite12,919 passed/208 skipped, durable229/0. Its pre-review outcome
repair and first ISSUES/S1/S2 remain historical. DE01b3a landed at `e3b2b391`,
actual Opus5.5/high CLEAN, with [CI39302403566](https://github.com/ephes/pipy/actions/runs/39302403566)
success10/10 (each full suite12,996 passed/208 skipped, durable306/0). Its first
ISSUES and accepted test-evidence repairs remain historical. DE01b3a owns fresh local acceptance,
exported hardware/workloads, four fresh mutants and exhaustive mapping; DE01b3b
owns mandatory actual pinned CI, selective artifacts and pushed-job proof.
DE01b3b landed at `13d061d2`, actual Opus5.5 HIGH CLEAN and
[CI39370449156](https://github.com/ephes/pipy/actions/runs/39370449156) success11/11,
with every uploaded artifact entry audited.

### DE02a2 internal table/document children and the DE02b split

DE02 is split before product edits:
DE02a1 values/records/Storage Protocol landed at `b1aa0562`, actual Opus5.5 HIGH
CLEAN0 and audited [CI39387254837](https://github.com/ephes/pipy/actions/runs/39387254837)
success11/11. DE02a2a landed at `85390e2b`, actual Opus5.5 HIGH CLEAN and audited
[CI39408774643](https://github.com/ephes/pipy/actions/runs/39408774643) success11/11.
It owns internal atomic tables and the bounded actual Node/Python
table comparison. DE02a2b landed at `72253352` with raw-base documents inside the
same authority/candidate and cumulative Storage acceptance: round 1 Claude Code
Opus5.5 HIGH ISSUES (one Suggestion, repaired), round 2 Codex gpt-6.1-sol HIGH
delta CLEAN. Its push started CI39545767044, which was not awaited; from
2026-10-21 GitHub CI is not a delivery gate (local `just check`, Codex CLEAN and a
`git ls-remote`-verified push are), and Claude Code Opus5.5 HIGH implements while
Codex gpt-6.1-sol HIGH reviews. DE02a2 and DE02a are therefore delivered.
DE02b is split b1a→b1b→b2→b3: b1a, the private guarded Storage and lifecycle
owner with deterministic native tests, landed at `992c2102` (Codex gpt-6.1-sol
HIGH ISSUES, one Critical and one Warning, repaired by Opus5.5 HIGH; delta CLEAN;
no CI claim); b1b, its actual pinned Node guard oracle with paired recipes, guard
mutants and two fresh chains, landed at `cb38caf3` (Codex gpt-6.1-sol HIGH ISSUES,
two Warnings, repaired by Opus5.5 HIGH; delta CLEAN; no CI claim); b2 the first
internal Session/Tx over that same owner, split again b2a→b2b: b2a, the private
Tx core and mutable raw-base drafts without a commit entrypoint, landed at
`be6ee84e` (Codex gpt-6.1-sol HIGH ISSUES, one Critical and one Warning, repaired
by Opus5.5 HIGH; delta CLEAN; a package-inventory name repair, delta CLEAN; no CI
claim); b2b, the first exposed internal Session (the owner line, sync and async
commit, the cancellation matrix, publication and close), landed at `eb1e3ba7`
(Codex gpt-6.1-sol HIGH, five rounds to CLEAN; no CI claim), so DE02b2 is
delivered; b3, the cumulative paired Session acceptance and the final gate
(closed recipes against the pinned Pi `SessionImpl` and the native Session in
sync and async modes, with a closed map of every original DE02/DE02b cell),
landed at `d2e62390` (Codex gpt-6.1-sol HIGH, one Warning repaired, then CLEAN;
no CI claim). DE02b and DE02 are therefore delivered. No cumulative acceptance
or P row is removed. This internal stage has no product/default/SDK
availability or empty document shims.

### DE03 SQLite store split

DE03 is split a→b→c→d before code, every original cell retained: **a** path
ownership, owner-only files, shared-filesystem refusal and a minimal verified
connection lifecycle (landed at `0d37f64a`: Codex gpt-6.1-sol HIGH, six rounds
to CLEAN, round 4 resolved by Root's explicit contract boundary; no CI claim;
the on-disk contract is in
[the storage document](session-storage.md#durable-sqlite-store-internal)); **b**
schema v1, the migration runner, the header identity gate and open-time
integrity (landed at `f6024e56`: Codex gpt-6.1-sol HIGH, round 1 one Warning
repaired with the shared `damage_as_corruption` guard, round 2 CLEAN; no CI
claim); **c** `SqliteStorage` with contract cases, real failures and crash cuts,
split again before code into **c1** the table operations with the
backend-agnostic contract cases over Memory, SQLite and SQLite reopened after
every commit (landed `1563bb68`: Codex HIGH review, two repair rounds then CLEAN;
local `just check` 15,184 passed, 2 skipped, 54 xfailed and the known docs-preview
flake, isolated rerun 16/16; no CI claim) and **c2** documents, write refusals,
acknowledgement loss and crash cuts (landed `a2c4c6d2`, exact-tree Opus5.5 HIGH
R4 CLEAN, remote confirmed; known docs-preview full-check exception recorded
honestly in the evidence ledger); **d** split before code into **d1** native
Session over real SQLite and a bounded current-base workload (landed `8ab38d20`), then
**d2** the paired pinned Pi SQLite oracle, valid D2(a)–(f) probes, two fresh
chains and final cumulative gate (landed `2dba6008`, exact Opus5.5 HIGH R3
CLEAN, two fresh chains and owner known-preview exception). DE03c/d and
cumulative DE03 are delivered. Each DE03 slice also runs its new tests on the Ubuntu macmini
(Root decision D10).

### General durable execution and other current work

All original DE01 acceptance remains
cumulative and all P rows OPEN. See [reference reproduction](durable-reference.md).
The [evidence ledger](specs/2026-10-19-durable-execution-evidence.md) tracks all
DE00–DE45 slices and P01–P43 requirements. The final plan review was
Suggestions-only **ISSUES**, with both wording suggestions applied before the
handoff; it is not a CLEAN implementation gate. Delivery uses one writer on
`main`, GPT-6.1 Sol HIGH implementation, independent Claude Code Opus 5.5 HIGH
review and commit/push per green slice; from 2026-10-21 Claude Code Opus 5.5 HIGH
implements and Codex gpt-6.1-sol HIGH reviews, and GitHub CI is not a delivery gate. No production durable feature, migration
or default change is implemented in DE00. All parity requirements remain OPEN.

The [first prototype](durable-prototype.md) and
[canonical-loop spike](durable-loop-integration.md) provide measured crash and
rich-content evidence. Controlled single-run recovery is the first milestone;
the full plan also covers scheduler/queues, streaming, extensions, compaction,
owned subagents, Python codemode recovery and native SDK/TUI/RPC integration.
The prototype's unsafe blocking is an initial safety boundary; full parity
requires Pi's explicit interrupted-error continuation without repeated effects.
The historical experimental durable TUI was removed upstream; native pipy
integration remains required. Existing product defaults/storage are unchanged.

Since 2026-12-28 the target is Pi 1.12.0; the
[1.12 bridge](specs/2026-12-28-durable-release-1.12-bridge.md) holds the open
packages.

The [durable refactoring plan](specs/2026-12-22-durable-refactoring-plan.md)
(2026-12-22) orders the behaviour-preserving steps that give the durable
code's responsibilities one owner each; its status table names what landed.

The [2026-10-18 quality audit and refactoring plan](specs/2026-10-18-refactoring-plan.md)
collects the current architecture, provider-streaming and documentation audit.
RF-C1 archive lifecycle/capture mapping ownership is complete (2026-10-18):
deterministic thread/process regressions, full checks and tracked documentation
validation passed, and independent high-effort review closed CLEAN.
RF-D1 documentation artifact exclusions are complete (2026-10-18): filtered
build/preview, artifact/search and interruption regressions, strict links,
full checks and independent high-effort re-review passed.
RF-S1 [provider capability/evidence matrix](provider-capabilities.md) is complete
(2026-10-18): real local SSE/WebSocket pre-terminal callbacks and buffered JSON
completion are pinned; dated DF1 live evidence remains scoped. Focused/full
checks, strict docs/links and independent high-effort review passed.
RF-D2a current-status corrections are complete (2026-10-18): public/native
runtime and hosted-doc claims now distinguish current contracts from historical
bootstrap rationale, preserving headings and anchors. Focused/full checks and
independent high-effort review passed. RF-D2b extension-runtime extraction is
complete (2026-10-18): the current component map links the controlling R0 contract
and R7 evidence, while the architecture retains its global overview and anchors.
Focused checks (34 tests), full `just check` (12,770 passed, two skipped), strict
docs/rendered links and all 105 original heading IDs passed; fresh independent
high-effort first review closed CLEAN. Other RF-D2 topic extractions remain
pending. RF-D3 onboarding/navigation is complete (2026-10-18): explicit
fake/real setup, compact concepts diagrams, grouped navigation, and mobile
keyboard access passed 34 focused checks, full `just check` (12,770 passed, two
skipped), strict docs/rendered links and actual 390/1440 browser QA. Fresh
independent high-effort review closed CLEAN with zero findings, including its
own browser/code-scroll verification. RF-P3 catalog triage is complete
(2026-10-18): 474 focused checks, catalog conformance, pinned Pi session-tree and
automation comparisons, full `just check` (12,790 passed, two skipped), and strict
docs/rendered links passed. Initial high-effort review and the targeted review
of stale historical test expectations both closed CLEAN. This closes the
selected campaign.
RF-P1 foreign-thinking request projection
is complete (2026-10-18): requests drop thinking unless provider/API/model all
match, while stored history and tool correlations remain unchanged. Focused
replay/SDK reopen tests, full checks and strict docs/links passed; independent
high-effort review closed CLEAN after synchronizing current source comments.
RF-S2 shared cancellable SSE payload ownership is complete (2026-10-18):
focused/full checks, strict docs/rendered links and independent high-effort
review passed. Codex retains its event/authentication/WebSocket/retry policy.
RF-CI1 product PTY process-exit synchronization is complete (2026-10-18):
focused Python 3.11/current checks, full checks, strict docs/rendered links and
independent high-effort first review passed. It retains the original deadline
and product/session assertions without runtime or CI policy changes. RF-S3a
ordinary Responses SSE adoption is complete (2026-10-18): default
OpenAI/xAI/Copilot/custom Responses construction streams, while explicit JSON
injection retains byte-identical buffered requests. Local wire, JSON/RPC and
real-PTY regressions cover incremental delivery, partial failure/cancellation and
fresh-attempt managed retries. Full `just check` passed (12,634 tests, two
skipped), with strict docs/rendered links; fresh independent high-effort review
closed CLEAN after fixing sink-error retry classification and cancellation
partial-history/status-body handling. RF-CI2 RPC signal-test stdout draining is
complete (2026-10-18): focused current/Python 3.11 PIPE/bounded-socket checks,
full checks, strict docs/rendered links and independent high-effort first review
passed. The old wait-before-read order fails under local backpressure; remote CI
pipe capacity remains an inferred trigger. RF-S3b Azure adoption is complete
(2026-10-18): default catalog construction streams through the shared consumer
with Azure-owned configuration, errors, usage and replay; explicit JSON injection
retains the original bytes. Local Azure wire, cancellation/retry and
JSON/RPC/real-PTY checks passed, together with full checks (12,659 passed, two
skipped) and a fresh independent high-effort first review CLEAN. No new
authenticated live evidence is claimed.
RF-C2 continuous Codemode input ownership is complete (2026-10-18): required-runtime
Codemode and terminal/nested checks passed, along with full `just check` (12,669
passed, two skipped), strict docs/rendered links and independent high-effort
review CLEAN. One changelog-order suggestion was applied. A single-Escape PTY barrier after a settled read
fails with the old binding and passes with the injected executable scope;
subsequent turns/replay preserve historical results. The remote CI output alone
did not identify the lost-byte cause; the separate local barrier proves it.
RF-P2a generic Chat reasoning fidelity is complete (2026-10-18): buffered
scalar/structured capture, canonical API provenance, exact-target continuation/
reopen and focused compatibility flags. Focused checks (427 tests), full
`just check` (12,747 passed, two skipped), strict docs/rendered links and fresh
independent high-effort first review CLEAN all passed.
RF-P2b Mistral native ordered thinking is complete (2026-10-18): focused checks
passed (357 tests), fresh independent high-effort first review closed CLEAN with
no findings, and full `just check` passed (12,770 tests, two skipped). Unsigned
native capture, canonical
`mistral-conversations` provenance, exact-target native replay and durable SDK
reopen retain existing tools/images/errors/usage. Routing and the Chat endpoint
remain unchanged; Chat streaming is not part of either final-content claim.
RF-CI3 is complete (2026-10-18): current and isolated Python 3.11 focus each
passed 122 tests; full `just check` passed (12,748 tests, two skipped), with
strict docs/rendered links and independent high-effort first review CLEAN.
Two pre-existing Python 3.11 test-contract failures from
[CI run 39128929802](https://github.com/ephes/pipy/actions/runs/39128929802)
are repaired with bounded event ordering: the tree-selector fixture distinguishes
its active watcher from the true final prompt, and the MCP callback test pins
attempt-thread self-refusal while exercising a delayed caller's current failed
state. Local scheduling probes reproduce both old assertions; the remote
schedule itself was not recorded. Runtime/flush/notification and CI policies
are unchanged. RF-CI3 preceded the subsequently completed RF-P2b slice.
MCP1, CM1 and UP2 retain their completed statuses; this plan does not reopen them.

**UP2 — CI stabilization and bounded upstream refresh (done 2026-10-17).**
The owner approved stabilizing CI, making catalog age explicit, then adopting
one relevant upstream correction. Implemented scope: the nested cancellation
test waits for the queue event and checks recorded settlement separately from
caller-thread completion order; the drift check rejects old or undated input
unless `--snapshot` is explicit; Azure comparisons use Pi's current `azure`
table; Codex GPT-6.1 Sol has Pi's 500K context (`5712b134e`). Validation:
212 focused tests, all 11 real-PTY smoke tests, both Pi comparison gates,
docs build and `just check` (12,527 passed, two skipped). Independent Opus 5.5
medium repair review returned CLEAN after fixing the initial stale row/meter
test expectations and two suggestions. Remote CI confirmation requires a new
push. At the UP2 closeout no further implementation slice was selected.

The UP2 baseline at Pi `c268154ca` reported 17 catalog findings. RF-P3 now
adopts only five existing-row metadata corrections (two cache-read rates and
three context windows), with review and full validation complete. The same generated
manifest dated `2026-10-17T19:08:42.111Z` leaves **12 intentional findings**
across 97 shared rows with `stale: []`; drift exit 1 remains expected. Each
remaining effort flag/map or missing row has an individual source/runtime/impact
gate in [the catalog triage](provider-catalog.md#bounded-catalog-refresh-rf-p3).
No new rows, allowlist entries or protocol flags are included. RF-P1's completed
foreign-thinking request projection remains separate; summary output limits
still need a provider request comparison before being called a gap.

Selected campaign status: RF-C1, RF-D1, RF-S1, RF-D2a, RF-P1, RF-S2,
RF-S3a/S3b, RF-P2a/P2b, RF-D2b and RF-D3 are complete, together with RF-C2
and RF-CI1/CI2/CI3 correctness/stabilization slices. RF-P3 is complete. RF-A1/A2/T1 and further RF-D2
topic extractions remain conditional on a concrete ownership or behavior need;
this does not promise every proposal or broader live-provider gap is complete.
MCP1 and CM1 remain completed work; live MCP evidence
still needs an authenticated provider and OAuth server account.

The 2026-10-17 audit compared `main` through `e67e759b` with the first-parent
history since release 0.3.0 and the merged MCP history. It found the main feature
status current, but stale test counts, pre-merge campaign wording, and older
follow-on claims. The owner confirmed that the repository is public;
`AGENTS.md` now reflects that, retaining the no-deprecation rule. The audit also found two Linux test failures in the MCP merge's
[CI run](https://github.com/ephes/pipy/actions/runs/38899409996): an oversized
fake-worker argv item and a duplicated teardown diagnostic. The test repairs
preserve payload/cleanup assertions; subsequent CI passed on `ad238ea3`,
`3ee2cf5d` and `0396b55d`. The [latest run](https://github.com/ephes/pipy/actions/runs/39052342303)
at `ae7b79c2` exposed the separate caller-thread ordering assumption addressed
by UP2. The source and user docs remain the behavior contracts.

## Recently completed campaigns

### MCP1 — MCP and codemode tool reach (done 2026-10-16)

Owner-requested 2026-10-12: the whole Pi MCP feature at functionality parity,
against Pi `a447ba11f`. The
[parity plan](specs/2026-10-12-mcp-parity-plan.md) holds the acceptance
checklist (292 rows with Pi sources), the deviations, the design, the
ordered slices S01–S40, X1, X2 and the goal-check slices G1–G9, L1–L4 and
N1–N4, and the test strategy. Scope: codemode reaching
extension and MCP tools with discovery, the MCP client (stdio and streamable
HTTP), `mcp.json` configuration and project overrides, exposure modes,
`tool_search`, the `mcp_servers` prompt section, resources, OAuth, result
truncation, `pipy mcp`, the `/mcp` manager, `--no-mcp` and `mcp__` tool
patterns, reload, and the extension and SDK hooks.

Fixed by the owner: the synchronous native core stays (no async runtime, no
`mcp` SDK dependency; the client is written in pipy), codemode stays Python
on WASI with Python names, and configuration uses Pi's `mcp.json` format at
pipy's locations under the existing project-trust rules. Nested calls run
concurrently since G3 (plan DEV-03). Decided
2026-10-12 (plan section 7): images in tool results and the extension
orchestration hooks are in scope, the client name is `pipy`, and slices land
on `feat/mcp-parity`, pushed per slice, as a campaign exception to the trunk
rule; the merge to `main` needed owner approval (given 2026-10-16). Decided 2026-10-14: no
default OAuth Client ID Metadata Document (dynamic client registration stays
the default, CIMD is opt-in through `oauth.clientMetadataBaseUrl`); stdio
servers on Windows, the Radius offer after a login and codemode `models.*`
are outside the parity goal; inline terminal images are in scope; Pillow is
the optional `images` extra.

State after the closing audit and the goal-check tracks (2026-10-16, plan
section 3.2 and the [acceptance note](acceptance/2026-10-13-mcp-parity.md)):
every slice is on `main` through merge `e67e759b`. Of the 292 rows, 165 are closed with a
test and 127 with a recorded limit or deviation; none is open. The official
MCP conformance suite gives the same result for pipy as for Pi
(`just mcp-conformance`, a manual recipe). Open:

- **Live evidence** (plan section 6.5): a stdio server through `uvx` or
  `npx` and an OAuth HTTP server, with a real model. Not recorded yet; it
  needs the owner's provider login and an account at an OAuth MCP server.
- **Owner decisions:** which of the recorded
  differences from Pi (plan section 3.1, DEV-15 to DEV-101) that plan
  section 7, Q11 to Q17, do not name are accepted. Q11 (2026-10-15)
  accepts the findings of the second goal check that its triage neither
  fixes nor refutes; Q12, Q13 and Q14 (2026-10-15) do the same for the
  third, fourth and fifth goal checks, Q15 (2026-10-16) records that
  the sixth goal check left nothing to accept, Q16 (2026-10-16)
  accepts DEV-95 and DEV-96 for the seventh, and Q17 (2026-10-16) accepts
  DEV-97 to DEV-101 and parts of DEV-36 and DEV-37 for the eighth. Q17
  also defined the final goal check, completed below. The detailed fix-slice
  and integration history lives in the parity plan and acceptance note.

Campaign done (2026-10-16): the final goal check Q17 describes ran at
`2f95587d` and found the goal reached in all six areas, each CLEAN with no
finding, so it added nothing to this backlog. The owner approved the merge
of `feat/mcp-parity` to `main` the same day. The follow-ons from the goal
checks stay listed under [Follow-ons](#follow-ons), and the live evidence
and the owner decisions above stay open.

### CM1 — Python codemode (done 2026-10-09)

Owner-requested 2026-10-04; bounded implementation and T11 user documentation
complete. Python is an intentional difference from Pi; pipy-native remains the
product runtime. Codemode is off by default. See [usage](codemode.md),
[light plan](specs/2026-10-04-python-codemode-plan.md),
[spike/contract](specs/2026-10-06-python-codemode-spike.md) and the
[T4–T11 / A–K evidence index](specs/2026-10-09-python-codemode-acceptance.md#acceptance-and-closeout-index).
[Developer capture/reproduction](specs/2026-10-09-python-codemode-developer.md#coordinator-terminal-capture)
preserves T9 instructions. Linux x86_64 runtime-required CI passed 315 tests;
that is historical CM1 evidence, separate from the current main CI status above.

The initial T10 live pair and separate interactive run passed exact facts and
expected calls. The repeat kept correct facts but first emitted bulk results,
then compacted with a second script: two parents/eight reads, 99,508 HTTP bytes,
10.542 s, strict pattern checker exit 1. Direct repeat passed: five requests,
four reads, 254,777 bytes, 13.659 s. Both fixed-order pairs are descriptive;
no third retry or relaxed checker hides the model-behavior limitation.

Per-slice full checks and independent reviews, the cumulative whole-campaign
review and final main/CI/worktree outcomes are recorded separately in the
coordinator campaign report. This product index does not assert a review verdict.

Extension-tool generalization and MCP/discovery/exposure are now MCP1 above.
Other follow-ons require separately selected slices: shared state (parallel
calls are MCP1 slice G3; `store()`/`load()` is MCP1 slice G4), images (the tool-result part is MCP1 slice S39), and `models.*`
(structured bash results and options lines are MCP1 slice G5; `models.*` is
outside the MCP parity goal by the owner's decision of 2026-10-14). Compact-script
model adherence needs further evidence; the T10 repeat is retained as a limitation.
**CM1-A1 — adherence guidance (review closed).** The owner-selected follow-on adds
direct string-processing guidance,
compact-output guidance and an executable advertised small-file example; see
the [adherence slice](specs/2026-10-09-codemode-adherence.md).
Fresh unchanged-instruction samples reproduced strict-pattern failure (one of
three passed); all three fixed modified-instruction samples passed the unchanged
strict checker. Focused required-runtime checks (186), full check (7,941 with
two skips), static checks, docs and PTY passed. Opus 5.5/high independent review
closed as advisory with one deferred Suggestion and no blocking findings; this
is not CLEAN. Historical failures remain evidence rather than being superseded.
A resident engine is an owner decision only after T10; retain fresh workers now.
Runtime provenance/mirroring/packaging and unverified platform support remain
open (Intel macOS, Windows, real Ubuntu host; outer-sandbox support qualified).
Crash durability needs an owner decision on per-call `CustomEntry`: current
parent-only evidence can be lost on a mid-script host crash. Canonical pipeline
exceptions preserve the original object through secondary parent evidence and
release-status failures, close the service and release the local reservation with
child counters retained. This bounded cumulative-review repair is implemented;
publication while unwinding is best-effort, without guaranteed saved history.

### UP1 — Refresh the established Pi agent comparison (completed 2026-10-02)

Inspected established-agent changes from `4df157433` through Pi 1.0.0
(`a13d35a74`), plus current upstream `b271b0a52`. The catalog, session-tree
and automation gates passed at the current checkout. The
[audit](pi-1.0-audit.md) records coverage, retained differences and deferred
candidates. Adopted header-only startup and capacity-error retry; MCP,
codemode and durable execution retain their existing scope boundaries.

Other implementation items remain unqueued. Promote a follow-on into a numbered
item when a user need makes it matter. Effort: S ≈ one focused slice,
M ≈ two or three slices.

## Upstream scope decision (2026-10-01)

The owner agreed to retain the **established Pi coding agent** as the reference
for selected daily-use parity and keep pipy-native as the Python product
runtime. Maintenance mode continues. Full coverage of every current Pi surface
would require a separately approved expansion of the program.

Source inspection of Pi `a4715ec9b` found the following; this is a planning
assessment, not a completed rebaseline or a fresh parity-gate result:

- Pi's release changed 0.87.1 directly to 0.99.0, but the September baseline
  already included unreleased features. The version jump is not a measure of
  newly outstanding work. GPT-6.1 Sol and OpenAI ChatGPT sign-in have already
  landed in pipy 0.3.0.
- **MCP / codemode / tool search** (Python-codemode planning split out as
  CM1 on 2026-10-04) was the next substantial feature-scope decision, separate
  from UP1. The owner selected it on 2026-10-12 as MCP1, with the bounded plan
  and the dependency decision (no `mcp` SDK, no async runtime) recorded in the
  [parity plan](specs/2026-10-12-mcp-parity-plan.md). OAuth, tool naming,
  discovery, exposure and reload behavior were still changing upstream until
  the plan's reference commit; later Pi changes are not in its checklist.
- **Virtual models and classifier operations** are separate coverage decisions;
  current realignment does not establish parity for them. Image generation
  remains deferred.
- **Pi durable execution** was a separate architecture watch track under the
  October scope decision. The owner expanded planning on 2026-10-19 to the full
  [durable execution program](specs/2026-10-19-durable-execution-plan.md).
  The former experimental SQLite TUI at `5609b0d6c` demonstrated recovery,
  subagents and task views, but was removed by `7472cda0d6e`; it is historical
  evidence, not the current package target. Pi durable 1.3.0 at the pinned ref
  owns the execution comparison. Pipy's existing JSONL tree is not a durable
  scheduler, and current production behavior stays unchanged in DE00.

UP1 should also triage smaller established-agent changes such as provider/model
CLI validation, provider retry and tool-schema handling, extension validation
and tool previews. Compare each with pipy's implementation before calling it a
gap. This decision did not authorize MCP implementation, parallel tools or a
durable-runtime migration; MCP was authorized separately on 2026-10-12 (MCP1).
The owner authorized the 2026-10-19 durable campaign, including parallel tool
rounds and native storage migration as later implementation slices. DE00
imports the experiments and work order; the later slices own those changes.

## Other work merged since 0.3.0

These entries supplement the historical September table. They are completed
changes or evidence, not another queue.

| Area | Evidence on main | State / remaining boundary |
| --- | --- | --- |
| Compaction accounting and loader | `368507f9` | DF2 landed; current `tokensBefore` and loader behavior are documented in [Compaction](compaction.md). |
| Summary pressure, stopped turns, ordinary/auxiliary retries, footer context | `3d15c7a2`, `0fc32de1`, `1802fac2`, `df63f902`, `e523b1b9` | F5b, F6b, and F4b implemented; the detailed evidence below retains advisory review outcomes and remaining differences. |
| Context elision evaluation | `83b1294b`, `12179ea2`, `04952279` | [Evaluation](specs/2026-10-11-context-elision-evaluation.md) completed; generic read-output elision was not adopted. Product compaction remains unchanged by that experiment. |
| Capture and transfer robustness | `bba19640`, `73d5c98e`, `7bc6d52b`, `1e08d86a`, `4b91b722` | Private export/import and token-count retention, single-state automatic-capture claims, scalar metadata validation, and terminal-safe archive output landed. See [Export](export-distribution.md) and [Session Storage](session-storage.md). |
| Reload and process/descriptor cleanup | `1e6d2768`, `c5a67e55`, `dc574acc`, `7c92a014`, `cc609926` | Reload refreshes instructions/prompt inputs; auth-command capture, attachment reads, clipboard helpers, and changelog decoding received bounded cleanup/fallback fixes. |

## Done (2026-09-29)

Each slice follows Pi `4df157433`. Plans are in `docs/specs/2026-09-29-*`, and
the per-slice notes (evidence, live checks, deviations) are archived verbatim
in [archive/backlog-2026-09-29-slices.md](archive/backlog-2026-09-29-slices.md).

| ID | Change | Merge |
| --- | --- | --- |
| MC1 | Current model rows, provider defaults and thinking maps | `60d9de59` |
| CTX1 | Pi context-file and skill discovery | `1235bedc` |
| Gates | Seven stale parity gates repaired; skills and context files follow symlinks; global resources under `~/.pipy` | `2c97afe5` |
| PC1 | OpenAI/Codex/Azure prompt-cache affinity, `PIPY_CACHE_RETENTION` | `c638b675` |
| PC2 | Anthropic/Bedrock `cache_control`, 1h retention | `f731231c` |
| UX1 | `/thinking` selector; footer shows the live level | `ca2de136` |
| MC5 | `just catalog-drift` against Pi's generated catalog | `208e5a47` |
| PR1/PR2 | `xai` and `github-copilot` providers, `/login github-copilot` | `ca883f31` |
| COST1 | Catalog-cost pricing for every model (Pi `calculateCost`) | `23fdc99b` |
| DH1 | Pi comparison gates run on `node` again and fail when Pi is missing; explicit `fake-native-bootstrap` REPL crash fixed; docs re-baselined | `chore/dh1-hygiene` |
| DF1 (partial) | Live smoke and dogfooding on openai-codex, recorded in [the acceptance note](acceptance/2026-09-29-df1-dogfooding.md). Five bugs were fixed: a model switch kept no history, edit/write diffs corrupted the TUI, Escape froze the frame for about 3 s on the WebSocket close, tool rows showed argument dumps, and a refused switch changed the footer's thinking level. Gaps: no live evidence for other families (no credentials), automatic compaction can stop a session (DF1-F5), and follow-ons below | `chore/df1-dogfooding` |
| READ1 | `read` follows Pi: `offset`/`limit`, 2000 lines / 50 KB, `[Showing lines …] Use offset=N to continue` notices; no size cap or content refusal. Follow-ons READ2, READ-IMG, TOOLS1 | `fix/read1-read-tool` |
| RL1 | Release 0.2.0: version bump, CHANGELOG `[0.2.0] - 2026-09-29` with highlights, the wheel ships `CHANGELOG.md`, README/quickstart checkout-install note (no PyPI package). The release tag is applied on `main` after the merge | `release/0.2.0` |
| TOOLS1 | `bash`, `grep`, `find` and `ls` follow Pi's output handling: `bash` keeps the last 2000 lines / 50 KB and names a full-output temp file; `grep` (regex, `glob`, `ignoreCase`, `literal`, `context`), `find` (fd glob rules) and `ls` take a `limit` and end cut output with Pi's `limit=2N` / `50.0KB limit reached` notices. `grep` uses `rg` or a Python fallback; `find` walks in Python. Follow-on TOOLS2 | `feat/tools1-tool-output-parity` |
| DF1-F5 | An oversized turn no longer wedges the session. Summary requests cut each tool result to 2000 characters (Pi `serializeConversation`), and a persistent session's automatic cut that keeps only the new prompt writes a compaction entry that keeps no earlier entry (Pi `firstKeptEntryId ?? id`). The oversized turn is still refused (as in Pi); the next prompt recovers. Follow-on F5b | `fix/f5-oversized-turn` |
| DF1-F2/F3 | Resume shows and restores the session ([plan](specs/2026-09-29-f2-f3-resume-restore-plan.md)). Startup `-r`/`--continue`/`--session`, `/resume`, `/tree` navigation, `/fork`, `/clone`, `/new` and `/import` redraw the transcript from `build_context_entries()` (Pi `renderInitialMessages`), clearing the scrollback like Pi; `[compaction]`/`[branch]` rows and plain tool results follow Ctrl+O. A new branch records `model_change` and `thinking_level_change` with its first message, every model switch records `model_change` (and a clamped level), and opening a session restores its model and thinking level unless the CLI pins them (Pi `core/sdk.ts:194-263`). Deviations: model restore needs a `model_change` (pipy assistant messages name no model); a runtime fallback keeps the live model; `/new` keeps the live model and level. Follow-on DF1-F2b | `fix/f2-f3-resume-restore` |
| SYS1a | Pi system messages in the transcript ([plan](specs/2026-09-29-sys1-system-messages-plan.md)). The first run records `role: "system"` with the prompt as the `preamble` section and every tool in `toolsAdded`; later runs and in-run tool changes record only changes. JSON/RPC events, `agent_end.messages`, `get_messages`, the session file and the compaction checkpoint (`systemMessage`) carry it; the TUI draws nothing, `/tree` shows `[system]`. Provider requests are unchanged (Pi's collapse path). `automation_pi_comparison.py` is green. Remainder: SYS1b | `feat/sys1-system-messages` |
| DF1-F6 | Aborted and failed turns are kept ([plan](specs/2026-09-30-f6-aborted-turn-plan.md)). The assistant message stores the streamed partial text and `stop_reason` `aborted`/`error` (with `error_message`), is persisted and shown on resume as `Operation aborted` / `Error: …`, and is skipped by every provider request (`materialize_provider_request`, Pi `transformMessages`) and by the summary request. JSON/RPC messages carry `stopReason`/`errorMessage`. Original F6 limitations are closed by DF1-F6b below | `fix/f6-aborted-turn` |
| USAGE1 | Usage stored on every assistant message ([plan](specs/2026-09-30-usage1-message-usage-plan.md)). The loop records Pi's `usage` (uncached `input`, `output`, `cacheRead`, `cacheWrite`, `totalTokens`, `cost` parts from `calculateCost`) and the answering `provider`/`model`; the session file and every JSON/RPC assistant message carry them. The footer, RPC `get_session_stats` and `/session` sum every stored assistant message on every branch (Pi `getSessionStats`), so totals survive resume and a model switch. The footer follows Pi's parts (uncached `↑`, latest-message `CH`, `formatTokens`); `/session` prints Pi's `Session Info` with `Messages`, `Tokens` and `Cost` (per-model breakdown, `Cache Re-billed`). Old sessions load unchanged. Follow-on USAGE1b | `feat/usage1-message-usage` |
| READ2 | `read`, `ls`, `grep`, `find`, `@file` and `@image:` resolve paths like Pi's `resolveToCwd`/`resolveReadPath` ([plan](specs/2026-09-30-read2-path-policy-plan.md)): cwd-relative or absolute, `~`, `@` prefix, unicode spaces, macOS screenshot/NFD/curly-quote variants, no deny list. `grep`/`find` leave out only what `rg --hidden`/`fd --hidden` do (measured rules in `tools/ignore_walk.py`, differential tests against the binaries). `--read-root`, `PIPY_READ_ROOTS` and the `Reference roots` prompt block are removed. No documented security boundary covers the read tools (`bash` is a real shell); the allowlisted command sandbox keeps its own policy. Follow-on READ2b | `feat/read2-path-policy` |
| TOOLS2 + READ2b | `write`, `edit` and `bash` follow Pi ([plan](specs/2026-09-30-tools2-write-edit-bash-plan.md)). `write`/`edit` resolve like `resolveToCwd` with no deny list or size cap; `write` makes parent directories and overwrites; `edit` takes `edits[]` with Pi's exact/fuzzy matching, BOM/CRLF handling, error texts and numbered diff (jsdiff `diffLines` ported); one file's mutations are serialized. `bash` ends a failure with `Command exited with code N` / `timed out` / `aborted` as an error. The `!` shortcut uses Pi's executor output (sanitized, 2000 lines / 50 KB, temp file), `bashExecutionToText` record and component rows. Pi's grep/find/ls/write/edit headers; `ls` sorts by a Node-measured ICU approximation; the global git excludes file applies to the Python walks. No documented boundary covers the mutation tools. Deviations: the no-terminal `!` keeps a 600 s bound; collation outside the measured table; follow-on TOOLS3 | `feat/tools2-write-edit-bash` |
| TOOLS3 + DF1-F2b (part) | Tool rows follow Pi's `ToolExecutionComponent` and per-tool renderers ([plan](specs/2026-09-30-tools3-tool-rows-plan.md)): one box per call (pending, then success/error background), read/grep/find/ls/write/edit/bash collapsed and expanded texts, compact `read` classification, edit's diff preview and word-level highlights (jsdiff `diffWords` ported), bash's last-5-lines preview, warning footer and `Took` (bash only), extension renderers and Pi's generic fallbacks. Tool results carry and store Pi's `details` (truncation, limits, edit diff, extension details; never sent to providers). Ctrl+O re-renders every row, extension rows included, live and restored, clearing the scrollback like Pi's full render; the render-details sink and the tools' side output are removed. Deviations: no syntax highlighting, links or ticking `Elapsed`; follow-on TOOLS3b | `feat/tools3-renderers` |
| DF1-F7 + DF1-F2b (TUI) | TUI polish ([plan](specs/2026-09-30-f7-tui-polish-plan.md)). `/compact` and automatic compaction redraw the chat like Pi's `compaction_end` (kept rows, then the `[compaction]` row; the prompt being sent is drawn after the kept rows), and summary rows are Pi's padded `customMessageBg` boxes. The `pi` theme is Pi's `dark` theme (truecolor and 256-colour codes from Pi's `theme.ts`), and the editor border follows the thinking level or `bashMode` (no ` ! bash ` label). A running `bash` row ticks `Elapsed Ns` every second. Status lines are Pi's dim `showStatus` rows without the `pipy  pipy:` prefix, with Pi's hotkey texts. Paints wait for startup (no stale editor frame), `quietStartup` hides the TUI header, and `--print`/`--mode json`/`--mode rpc` write no chrome to stderr. Deviations and the model-selection and compaction-prompt bullets: follow-on DF1-F7b | `feat/f7-tui-polish` |
| DF1-F7b (selectors) | Pi's `fuzzy.ts` port; `/model` exact-ref switch or fuzzy selector of available models (Tab scope toggle, Ctrl+S saves default); `/thinking` selector with search; slash menu fuzzy ranking and `/model`/`/thinking` argument completion; `/resume` search via Pi's `parseSearchQuery`; slash commands no longer drawn as user messages; `Error:` lines ([plan](specs/2026-09-30-f7b-selectors-plan.md)). Remainder in the F7b follow-on | `feat/f7b-selectors` |
| SYS1b | System messages reach providers ([plan](specs/2026-09-30-sys1b-provider-system-messages-plan.md)). Catalog compat flags from Pi's data (`supportsMidConvoSystemMessages`, `supportsAdditionalTools`, `supportsMidConvoToolChanges`, `supportsDeveloperRole`; `supportsMidConvoToolAdditions` via `models.json`); requests carry the session's anchored system messages for adapters that accept them: Responses/Azure/Codex developer messages with `additional_tools`/`tool_search` loads, Chat Completions/Mistral, Anthropic held `system` messages with `tool_addition`/`tool_removal`, placeholder and beta; Google/Bedrock collapse. Tagged prompt sections; `added_tool_names` and `supportsToolReferences` removed (Pi). Remainder: SYS1c | `feat/sys1b-provider-system-messages` |

## Follow-ons

Remaining deviations and closeout evidence collected from the done slices.
Items explicitly marked complete are historical closeouts, not work to repeat.
Open items are not yet queued. Take one when
a user need makes it matter. The DF1 items come first; their repro steps are in
[the DF1 acceptance note](acceptance/2026-09-29-df1-dogfooding.md).

- **READ-IMG, images from `read`:** `read` attaches JPEG, PNG, GIF and
  WebP files (MCP parity plan S39 and G5). Without Pillow (the `images`
  extra) `read` does not resize an image over 2000 x 2000 pixels or 4.5 MB
  of base64 or convert a BMP; such an image is omitted with Pi's text. With
  Pillow it does (goal check r3, D2). The `Current model does not support
  images` note is not added.
- **TOOLS3b, what TOOLS3 left of tool rows** (see the TOOLS3 Done row):
  - no syntax highlighting in `read`/`write` rows (Pi uses highlight.js), no
    OSC 8 file links (DF1-F7 added the ticking `Elapsed`);
  - JSON/RPC `toolResult` messages carry `details` only for the parents of
    nested calls (minus the record, which is the message's `nestedCalls`
    field since MCP1 goal check r8, B; `tool_execution_end.result` carries
    them for every tool since MCP1 goal check r2); Pi's thrown tool errors
    store `details: {}`, pipy stores none;
  - `edit` stores no `details.patch` (jsdiff `createTwoFilesPatch`);
  - a hallucinated tool name gets the generic `name key=value` row where Pi,
    knowing no definition, prints the arguments as JSON;
  - the RPC `bash` command still runs through the allowlisted sandbox
    instead of Pi's executor.
- **DF1-F2b, restored-history rendering gaps** (left by F2/F3; TOOLS3 closed
  the extension-row expansion and tool-result details, F7 the live compaction
  redraw):
  - Reasoning storage ([plan](specs/2026-09-30-reasoning-storage-plan.md),
    branch `feat/reasoning-storage`) stores Pi's ordered content with its
    signatures and `api`, replays it per adapter and shows thinking on
    resume. RF-P2a restored generic Chat scalar/details capture and focused
    compatibility flags; RF-P2b restored Mistral native thinking. Left: Pi's
    per-run mouse toggle of a thinking block.
    Durations are not stored in Pi either: a restored `bash` row has no
    `Took` line in both.
  - A resumed session shows no `Session compacted N times` status (Pi
    `renderInitialMessages`).
- **DF1-F4b complete, what F4 left of retries:** F4 is merged (plan:
  `docs/parity-loop/plans/f4-retry-visibility.md`; closeout contract:
  [F4b retry closeout](specs/2026-10-10-f4b-retry-closeout.md)). Every provider is retried
  with Pi's classifier, also after partial output. The TUI shows `Error: ...`
  and `Retrying (n/3) in Ns... (escape to cancel)`. Codex `error` /
  `response.failed` events carry Pi's text and are classified by it. A failed
  turn estimates trailing context from the last successful stored branch usage.
  Slice 1 now persists every ordinary failed attempt and emits message/turn/agent
  boundaries with attempt-local messages. Separate logical settlement preserves
  SDK/RPC ownership; backoff cancellation keeps the last error without an extra
  aborted message or row.
  Slice 2 restores the footer anchor from active branch history and adds each
  trailing message's independently rounded chars/4 estimate. Model changes use
  the selected window; stopped usage never supplies an anchor. Compacted contexts
  retain a conservative full estimate while their summary suffix remains.
  Slice 3 now retries plain and prepared auxiliary providers and projects bounded
  summarization retry statuses directly to JSON/RPC and TUI surfaces, preserving
  private content, archive exclusion and guarded state-first acceptance.
  All four F4b bullets are complete. Final auxiliary review closed with no
  Critical or Warning findings and one applied advisory assertion; full
  verification passed 8,185 tests with two expected skips.
- **DF1-F5b, oversized auxiliary-summary recovery (prepared 2026-10-09;
  advisory review closure):** reproduced huge pasted text, large tool arguments
  and aggregate pressure on `ca608ce`. Compaction now preflights bounded incomplete
  excerpts, executes one private summary operation and bounds accepted recovery
  text, retaining an explicit durable information-loss warning. Fitting later
  prompts recover without `/new`; intrinsically oversized new prompts still
  refuse. Safe cuts, append-only transcript, cancellation/currentness and
  state-first persistence stay intact. This extends Pi; branch summaries and
  token-based retention are unchanged. See the [slice note](specs/2026-10-09-df1-f5b-summary-recovery.md).
- **DF1-F6b stopped turns: complete.** Live stopped markers (`67e20315`),
  display-only partial-call rows (`2ad2a1fb`) and the
  [semantics closeout](specs/2026-10-10-f6b-stopped-turn-semantics.md) implement
  all remaining F6b gaps: recoverable stopped arguments, paired tool settlement
  followed by an empty aborted assistant, and labelled stopped text in private
  summaries. The [dependency ADR](decisions/2026-10-10-stopped-partial-json.md)
  has Opus 5.5/high design repair review CLEAN. Final code repair review closed
  advisory (not CLEAN): all three Warnings repaired; one explanatory Suggestion
  addressed. Full check: 8046 passed, two expected skips; focused contracts 686,
  required runtime 49, PTY smoke 8, docs/lint/format/types green. Real CLI verifies
  failure/interruption/compaction/tree/resume and original F5b pressure/refusal/
  later fitting continuation without `/new`; authenticated Codex CLI verifies
  codemode/nested read. Finite arguments match Pi; whole-value non-finite fallback
  is explicit. Existing entries, ordinary replay exclusion, bounded attempted-file
  metadata and private summary budget/currentness/persistence contracts remain.
- **DF1-F7b, what F7 left of TUI polish** (see the F7 Done row):
  - Selectors: the F7b selectors slice
    ([plan](specs/2026-09-30-f7b-selectors-plan.md), branch
    `feat/f7b-selectors`) ported Pi's `fuzzyFilter`, `/model <ref>` exact
    matching, the searchable model and thinking selectors, the fuzzy slash
    menu with `/model`/`/thinking` argument completion, the `/resume`
    search, no user message for commands, and `Error:` lines on those
    paths. It leaves:
    - `/login` argument completion (Pi's login provider options); extension
      commands have no `getArgumentCompletions`;
    - the model selector does not refresh catalogs (Pi's `Refreshing model
      catalogs…` / `Model catalogs refreshed.` line), and `/model <ref>`
      does not refresh before its second lookup;
    - the search input lacks Pi `Input`'s undo, yank, word motion and word
      deletion and forward Delete (pipy decodes no `Delete` key), and edits
      by code point, not grapheme cluster;
    - the `/resume` picker has no `relevance`/`threaded` sort and searches no
      message text (`allMessagesText`); `re:` uses Python's regex syntax;
    - a skill run draws its expanded text as a user message; Pi draws a
      `SkillInvocationMessageComponent`;
    - argument completion opens on any edit after `/<command> `; Pi's editor
      opens it only for letters, digits, `.`, `-` and `_`;
    - the plain REPL keeps pipy's `/model <ref>` resolver and its command
      bubbles; the settings dialog's provider/model list is still pipy's
      list; the default model is pipy's defaults store, not Pi's
      `defaultProvider`/`defaultModel` settings.
  - The compaction summary treats its own instruction as a user request:
    pipy sends the removed messages as structured history followed by the
    instruction. Pi serializes them into one `<conversation>` text
    (`serializeConversation`) with its structured `SUMMARIZATION_PROMPT` /
    `UPDATE_SUMMARIZATION_PROMPT`, split-turn prefix summaries and the
    read/modified file lists (a compaction request slice; see also F6b).
  - Notice texts stay pipy's; outside `/model` and `/thinking`, notices that
    Pi shows with `showWarning`/`showError` (`Warning: …` / `Error: …`) are
    still dim status lines, and back-to-back statuses are not merged into one
    line. An unhandled `/…` line gets pipy's notice; Pi sends it as a prompt.
  - The non-quiet TUI header lists every hint; Pi shows its logo and a
    condensed list that Ctrl+O expands.
  - `!` rows keep pipy's boxed style; Pi's `BashExecutionComponent` draws
    `bashMode` borders and a bold `$ command`.
  - The expanded compaction and branch summaries and the expanded `[skill]`
    box are not Markdown-rendered (Pi renders them with `Markdown`).
  - pipy compacts before sending a prompt, so an automatic `[compaction]` row
    comes before that prompt's answer; Pi compacts after the answer (or
    after an overflow error) and draws the row after it.
  - Pi draws its working loader inside the editor's top border
    (`── ⠏ Working ──`) while a tool runs; pipy shows no loader there.
  - Pi's default theme is `system` (colours generated from the terminal's);
    pipy's `pi` theme is Pi's `dark`, and other Pi theme tokens (Markdown,
    syntax, `border`/`borderAccent`, `selectedBg`) have no pipy field. The
    `pipy` title stays (bold `accent`) where Pi draws its logo.

- **Publishing:** choose and own a PyPI distribution name, then add a
  publish workflow with SHA-pinned actions. Until then
  `pipy update self` refuses, and the README documents the checkout install.
- **Documentation hosting: done (2026-10-17).** Zensical deployment uses
  `.readthedocs.yaml`, the locked `docs` group, and Python 3.14. The owner
  imported `pipy-agent`; the site is published at
  <https://pipy-agent.readthedocs.io/en/latest/>. The initial build's missing
  uv executable was fixed by invoking `python -m uv`; [build 35212674](https://app.readthedocs.org/projects/pipy-agent/builds/35212674/)
  passed on `0396b55d`. The homepage, MCP, and codemode pages returned HTTP 200.
  Pushes to `main` trigger rebuilds. See
  [contributor setup](https://github.com/ephes/pipy/blob/main/CONTRIBUTING.md#documentation-hosting).
- **USAGE1b, what USAGE1 left of Pi's usage** (see the USAGE1 Done row):
  - footer meter branch-anchor restoration is closed by DF1-F4b slice 2;
    RPC `contextUsage` remains deferred. Pi `getContextUsage` reports unknown
    after compaction until a valid new response; pipy's footer deliberately keeps
    a full estimated projection while its summary suffix remains;
  - compaction and branch summaries record no `usage` (Pi stores it on the
    entry and counts it); there are no `usage` entries (Pi cache warming);
  - assistant messages carry `api` since reasoning storage; they still have
    no `responseModel`, `responseId` or `timestamp`. The `/session` breakdown
    keys on the requested model;
  - the streamed partial keeps `stopReason: "stop"` where Pi now sends
    `pending`, and has no `provider`/`model`;
  - `/session` has no `Cache Warming` section and no styling; resume and
    `/model` restore still need a `model_change` although assistant messages
    now name their model.
- **SYS1c, system-message remainder:** SYS1c
  ([plan](specs/2026-09-30-sys1c-system-message-remainder-plan.md), branch
  `feat/sys1c`) ported the leading prompt's shape (Responses/Azure first
  input item, Chat Completions instruction role, empty prompt omitted, Codex's
  empty-prompt default), sessions without a leading system message (made
  before SYS1a), `_restoreToolsFromTranscript` on `/tree` navigation (Pi's
  CLI never restores at startup: it always passes the configured tools) and
  Anthropic mid-conversation effort (`supportsMidConvoEffort`,
  `providerThinkingLevel`, `output_config` system messages, `block_binding`,
  the two betas). Still to port from Pi:
  - tool `strict` fields; Anthropic's other betas (fine-grained tool
    streaming, interleaved thinking, server-side fallback) and temperature;
  - OpenRouter Claude rows over the native Messages API (`4e69b0c28`), which
    also carry `supportsMidConvoEffort`;
  - `providerThinkingLevel` on `message_start`: stopped (aborted or failed)
    messages carry it since reasoning storage, but pipy's non-streaming
    Anthropic adapter picks the effort inside its request, after the loop
    emitted `message_start`;
  - kept on purpose: Pi's Codex adapter on a model without
    `supportsMidConvoSystemMessages` sends only the initial system message
    as `instructions`, dropping later section updates; pipy sends the
    replayed prompt.
- **Thinking and model switches:** an extension `setThinkingLevel` does not
  rebuild the provider; `/model x:level` clamping; the 128k context fallback for
  a selection without a catalog row.
- **Prompt cache:** openai-completions `prompt_cache_key` and affinity
  headers; Codex WebSocket reuse and per-session SSE fallback; uuidv7 routing
  ids; Bedrock cache gate reads `model.name`;
  prompt-cache warming (`c596d09d9`).
- **Catalog and cost:** built-in rows carry no cost tiers (xAI and Copilot
  included); extension provider rows carry no cost; `models.json` rejects
  negative cost where Pi accepts it; Mistral rows are text-only and a reasoning
  Mistral row without a map sends the raw level; display names are not
  compared; legacy rows (Claude 3.5, gpt-5.1-codex, Gemini 2.x) can be pruned;
  OpenRouter Claude rows need Anthropic Messages over OpenRouter.
- **Providers:** xAI OAuth login; Copilot token persistence (Pi writes it back
  under a file lock) and `Retry-After` on 429.
- **OpenAI Sign in with ChatGPT (Pi `02eed88fd`, `72abf01ba`):** done
  2026-09-30 (`/login openai`, the global `deviceId`, persisted rotated
  refresh under the auth-file lock, the omitted cache fields, the usage-limit
  link and retry codes; plan `docs/plans/2026-09-30-openai-chatgpt-sign-in-plan.md`).
  Still open: pipy's line-based `/login` has no Pi auth-type selector
  ("Sign in with ChatGPT" / "Sign in with an API key") or API-key dialog, and
  Pi's `PI_OAUTH_CALLBACK_HOST` is honoured only by this flow, not by the
  Codex login.
- **Skills and prompt:** done 2026-09-30 on branch
  `feat/prompt-sections-skills`
  ([plan](specs/2026-09-30-prompt-sections-skills-plan.md)): Pi's default
  prompt with its `tools`/`rules`/`docs` sections (rebuilt for each run's
  active tools, pinned against Pi's output under Node),
  `disable-model-invocation`, the bash skill advertisement, `/skill:name`
  with Pi's skill block and its `[skill]` box, `.md` skill naming, Pi's
  package-first / CLI-last resource order and symlinked templates and
  commands. Left for later slices:
  - skill and prompt-template discovery still skips secret-shaped,
    generated and binary files and stops at pipy's 64 KiB per-file /
    256 KiB total caps; Pi's loaders have none of these screens. MCP1 ported
    Pi's minimatch/brace-expansion resource patterns (`7d2229e4`, `d4ad1d7a`,
    `9dd6e77d`); that pattern work is complete;
  - Pi's bash guideline names `PI_*` session environment variables that
    pipy's bash tool does not set (pipy acts as Pi with
    `exposeSessionEnvironment: false`);
  - the `systemPromptOptions` of `before_agent_start` has only `sections`
    (`event.system_prompt_options.sections`); extension tools have
    `prompt_snippet`/`prompt_guidelines` since the MCP parity slice G9;
  - Pi also refreshes the sections before each turn inside a run; pipy
    rebuilds them per run;
  - package extensions and themes still load at the lowest precedence (Pi
    resolves package resources before the auto roots for every kind);
  - settings `skills`/`prompts` path entries; the wheel does not ship the
    README and docs the `docs` section names; skill descriptions are cut at
    256 characters and `<location>` is the resolved path.
- **Timing display:** response time and tok/s (tau `7b96883`) and tau's
  reactive model/thinking preview stay pipy product decisions; Pi has neither.
- **Repo hygiene:** done 2026-09-29. The three merged remote branches were
  deleted; the four stashes are kept as local `archive/stash-*` branches.

## Deferred and watch list

Revisit these when an active item needs them or the Pi surface stabilizes.

- **Pi MCP / tool search:** no longer deferred. Selected on 2026-10-12 as
  [MCP1](#mcp1-mcp-and-codemode-tool-reach-done-2026-10-16),
  which is done (2026-10-16). What it does not port is listed in
  the plan's deviations tables (parallel nested calls, the non-reach
  codemode globals, Radius setup, Windows process handling, and the
  differences the slices recorded).
- **Pi durable execution:** promoted from watch to full feature planning on
  2026-10-19; see the [ordered program](specs/2026-10-19-durable-execution-plan.md).
  The removed experimental TUI is historical integration evidence; current
  durable package semantics and native pipy integration define completion.
- **Virtual models and classifier operations:** separate feature-scope
  decisions, not covered by the completed realignment.
- **Strict tool schemas** (Pi 0.86.0): only once a primary provider needs
  capability-gated constraints.
- **Per-model image input limits** (Pi `f5c946480`). Tool result images
  are resized with Pi's default limits since MCP1 G7; per-model
  `inputLimits` are not read.
- **Missing RPC commands:** `clear_queue` (`a79b37334`) and
  `get_tree`/`get_entries` (`7ba1b6bfe`).
- **Extension events** that Pi's `core/extensions/types.ts` has and pipy's
  `extensions/activation.py` lacks.
- **`before_agent_start` breadth** (MCP1 goal check r2, finding S24; plan
  DEV-35): the event has no `messageType`, `prompt`, `images` or custom
  `message`, and the result has only `append_system_prompt`. Pi's result can
  also replace the whole system prompt (`systemPrompt`, seen by later
  handlers) and add a custom message to the run (`message`). Anyone porting
  a Pi extension that does either meets this; it belongs to the
  extension-API track, not MCP.
- **`constrained_sampling` on extension tools** (MCP1 goal check r3,
  finding S6; plan DEV-85): Pi's `constrainedSampling` asks the provider for
  grammar-constrained argument generation (Pi's own codemode tool uses a
  Lark grammar for the raw script). pipy's tool adapter cannot carry it, and
  it needs provider-side grammar support. Extension-API track.
- **Render context content blocks** (MCP1 goal check r4, finding D1; plan
  DEV-86): pass the result's content blocks (text and images, in order) to
  custom renderers in the terminal and the HTML export, as Pi's
  `renderResult` gets `content`. Extension-API track.
- **Rich partial results** (MCP1 goal check r4, finding S3; plan DEV-88):
  carry image blocks, `structured_content` and `is_error` of an `on_update`
  partial result through `ToolPartialResult`, the TUI row, JSON/RPC
  `partialResult` and nested `on_update`. Extension-API track.
- **`input` event breadth** (MCP1 goal check r4, finding S4; plan DEV-89):
  `images`, `source` (interactive, rpc, extension) and `streamingBehavior`
  on `InputEvent`, and image replacement in `InputTransform`. Extension-API
  track.
- **`send_user_message` options** (MCP1 goal check r4, finding S5; plan
  DEV-90): `deliver_as` (steer, follow-up) and `expand_prompt_templates`
  (command and template expansion, opt-in as in Pi). Extension-API track.
- **Trailing newlines of a print or JSON prompt** (MCP1 goal check r4,
  finding S6; plan DEV-91, low): keep the prompt's own trailing newlines so
  `/name\n` is not a command, as in Pi.
- **Non-object `details`** (MCP1 goal check r4, finding S8; plan DEV-92):
  allow any JSON value as a tool result's `details` (types, session entries,
  renderers, hooks). Extension-API track.
- **Report extension hook errors** (MCP1 goal check r4, finding S9; plan
  DEV-93): emit an extension error (extension path, event, message) when an
  `input`, `before_agent_start`, `tool_result` or observer handler raises,
  as Pi's `emitError`, while keeping the fail-safe behaviour. Extension-API
  track.
- **Tool source metadata** (MCP1 goal check r5, finding U3; plan DEV-25):
  `source_info` on `ToolInfo` and in `ctx.get_all_tools()`, as Pi's
  `sourceInfo` (`path`, `source`, `scope`, `origin`, `base_dir`), so an
  extension can tell which built-in, extension path or SDK call registered a
  tool. Extension-API track.
- **Wrapped `edit` row diff** (MCP1 goal check r7, finding S1; plan
  DEV-95): build the diff preview of a wrapped `edit` row from the
  arguments and the result the wrapper supplies, as Pi's edit renderer does
  (`computeEditsDiff` for the arguments it is given, `setEditPreview` from
  the result's `details.diff`), so that a wrapper can change or redact it.
  Extension-API track.
- **Every nested call in the live codemode row** (MCP1 goal check r7,
  finding D1; plan DEV-96): keep a full renderer history of a script's
  nested calls beside the bounded record, as Pi's `details.calls`, if a
  script with more than 256 calls ever needs all of them inspectable. The
  durable record stays bounded at 256 calls, as Pi's. Codemode track.
- **Zero-padded SSE `retry` values: done (2026-12-09)** (MCP1 goal check
  r8, finding P4; plan DEV-97, low): a `retry` field is read by its value,
  as Pi's `Number(value)` does: leading zeros do not count, only zeros is
  0, and a field with more than 18 significant digits is still ignored, so
  the conversion stays bounded (the deviation DEV-97 keeps only that
  bound). MCP track.
- **Pending restorations past an excluded tool** (MCP1 goal check r8,
  finding U1; plan DEV-98): keep tools that `--exclude-tools` removes out of
  the internal active selection, as Pi never registers them, so that an
  exposure change of their server keeps the pending names of other servers'
  restored tools. MCP track.
- **Text blocks of a tool result** (MCP1 goal check r8, finding U2; plan
  DEV-99): keep a text-only result's blocks for `tool_result` hooks and the
  provider request, as Pi's `convertMcpResult` and `_afterToolCall` do,
  instead of only their joined text. Extension-API track.
- **Pi's MCP name and exposure timing** (MCP1 goal check r8, findings U3
  and U4; plan DEV-36, DEV-37, low): pipy gives a suffixed name that
  already belongs to another tool a further suffix, and applies an exposure
  change to a server that is not connected at once; Pi reuses the name
  (the second tool replaces the first) and waits for the reconnect. Both
  are kept as the safer behaviour; revisit only if exact Pi names or timing
  matter to someone. MCP track.
- **Empty `prepare_loadout` descriptions** (MCP1 goal check r8, finding
  S1; plan DEV-100, low): let a loadout blank a tool's description, as Pi
  does, which needs declared copies to allow an empty description.
  Extension-API track.
- **`api.on()` after loading** (MCP1 goal check r8, finding S2; plan
  DEV-101): let an active extension subscribe to events after it has
  loaded (for example from `session_start`) and return a function that
  removes the handler, as Pi's `on()` does. Extension-API track.
- **Proxy support, pipy-wide** (MCP1 goal check r3, finding F2; plan
  DEV-82): Pi's `httpProxy` setting (global only) applied as
  `HTTP_PROXY`/`HTTPS_PROXY`, honoured by the MCP HTTP transport and the
  OAuth fetch (CONNECT tunnelling in their cancellable connect), with
  `NO_PROXY`. Model providers already follow the environment proxies through
  urllib, so behind a proxy MCP HTTP servers fail while model requests work.
- **`auth.json` config values** (MCP1 goal check r3, finding Q1; plan
  DEV-83): Pi's `${VAR}` templates, `$$`/`$!` escapes and the credential's
  `env` map for stored API keys, pipy-wide (model requests and MCP
  `auth.provider`). This changes how a plain env-variable name is read.
- **Pi's shared OAuth callback server** (`4df157433`). This is a refactor only:
  pipy already has `AnthropicOAuthProvider` (`oauth_providers.py:117`).
- **Other deferred items:**
  - per-model compaction overrides (Pi `46bde88a1`)
  - live Codex model discovery
- **Standing deferrals:**
  - Parallel tools (MCP plan DEV-87) remain unchanged in the shipped runtime;
    the durable plan includes concurrent rounds and `executionMode` in DE25.
  - General image generation remains separate; durable codemode model/image
    globals are explicitly included in DE38 of the durable plan.
  - Distributed agents, durable lanes and server mode.
  - Full component/theme parity.
  - Measure startup/cancel latency and request size before setting performance
    gates.

## Minimum acceptance and constraints

Daily-use acceptance means:

- completing a real repository task and running its checks
- interrupting and steering work
- resuming after exit
- continuing after compaction without reconstructing the task by hand

A provider failure must leave a usable session, and an extension must be
addable through the documented APIs. Automated assertions cover lifecycle and
request content. Semantic summary quality and UX need live dogfooding. DF1
covered this on openai-codex; the other families still need it. Tests alone are
not a daily-usability claim.

The following stay as they are:

- the synchronous native core
- provider-neutral authority and event contracts
- full-content private product sessions
- the separate metadata-only learning archive
- project trust and extension publication boundaries

Preserve the existing behavioral and shared-state tests. Do not add a new async
runtime, DI framework, universal event bus, decomposition program or exact
file-size gate. Isolate tests from global settings, and leave both local theme
stores on `pi`.

## Contract map

Current behavior lives in these docs:

- [Architecture](architecture.md)
- [Harness Spec](harness-spec.md)
- [Session Tree](session-tree.md)
- [Compaction](compaction.md)
- [Python SDK](sdk.md)
- [Extension API](extension-api.md)
- [Extension runtime component map](extension-runtime.md)
- [Provider Catalog](provider-catalog.md)
- [Settings & Config](settings-config.md)
- [Automation & RPC](automation-rpc.md)
- [TUI Workflow](tui-workflow.md)
- [Export](export-distribution.md)
- [Session Storage](session-storage.md)
- the [transactional reload contract (R0)](specs/2026-07-25-transactional-extension-reload-rebuild.md#r0-current-reconciliation-2026-07-30)
  and [R7 evidence](specs/2026-07-25-transactional-extension-reload-rebuild.md#r7-closeout-reconciliation-2026-08-02)

A dated filename does not make a runtime contract obsolete.

The following are evidence, not alternative queues. Their next-step
instructions do not override this index.

- the [July assessment](2026-07-29-architecture-quality-assessment.md)
- the [Pi gap audit](pi-mono-gap-audit.md), pinned to Pi 0.82.0
- the [historical parity inventory](parity-plan.md)

## History

- **D0–D8 (2026-09-07 → 2026-09-09).** The task table, per-slice narrative,
  investigation basis, thread protocol and review record are in
  [archive/backlog-2026-09.md](archive/backlog-2026-09.md). Its key
  milestones:

  | Milestone | Commit |
  | --- | --- |
  | D0 baseline | `f1fa668` |
  | D1 semantic compaction | `527b846` |
  | D2 product sessions | `faffcd0` |
  | D3 budgets and within-run compaction | `68dddcf` |
  | D4 recovery | `8c34a9c` |
  | D5 shared controls | `112397a` → `0bfd48c` |
  | D6 reopen/transitions/SDK retirement | `6e38076`, `b370a8a`, `b275c82` |
  | D7 RPC bash | `66189ed` |
  | D8 replay | `73f4aef` |
  | MC1–COST1, PR1/PR2, DH1 | see [Done](#done-2026-09-29) |

- **Older programs.** The architecture migration, quality, transactional
  reload, comparative remediation and god-file decomposition programs are
  complete. Earlier backlogs and plans live in Git: use
  `git log --all -- <path>` and `git show <commit>:<path>`.

## Additive canonical DTO codec (DE06a)

The independent DE06a lane adds the private [canonical DTO codec](durable-canonical-codec.md)
without runtime hookup. DE06a depends on DE02a1 and existing canonical values;
DE06b builds on delivered DE05 and DE06a with actual checkpoint/phase integration.
The original DE06 acceptance remains cumulative and every P row remains OPEN.
Current owner assignment is Codex implementation/repair and Claude Code
`claude-opus-5-5` HIGH review via the installed harness; historical provenance
above is unchanged. The codec lane landed at
`caf4d34e`, with Opus5.5 HIGH R2 unscoped CLEAN, a green local full check,
two fresh reference chains and verified push. DE06b now supplies the
[canonical runtime integration](durable-canonical-codec.md#checkpoint-and-reconstruction-apis);
cumulative DE06 is complete and DE07 native generation supplies the bounded request/receipt/settlement and admission join; DE08 supplies private tool execution/receipt recovery, DE09 completed-message projection and DE10 private inspection/operator retry; DE11 supplies the opt-in async Python product session; DE12 supplies the opt-in headless CLI and bounded live acceptance; DE13a supplies the bounded normal-details ABI prerequisite; DE13b retained reporting and ordinary error continuation landed at `a069a8a`; DE13c1 recovered-execute interruption landed at `5897353`; bounded explicit historical adjudication landed at `06823ad`; DE14a bounded restart parking and same-task reset landed at `48fd187`; DE14b1 bounded generic cold migration landed at `2d3c7c0`; DE14b2 owner-local restart-policy publication landed at `be63fcd1`. DE14b3 private idle definition publication landed at `ad21f13`. DE14b4 explicit missing-definition orphaning landed at `3f5473d`. The [evidence ledger](specs/2026-10-19-durable-execution-evidence.md#de06a-delivery-and-de03d1-repaired-integration-2026-10-22)
records the completed gates and current D1 integration boundary.

## Additive streaming line scanner (DE32a)

[DE32a](durable-line-scan.md) is the pure bounded scanner prerequisite, dependent only on DE00. It owns exact raw offsets and replacement-decoded sizes without retaining file contents. DE32b depends on DE31 + DE32a and retains all filesystem/reader/list/watch/shell/cancellation/spill/cleanup acceptance, including scanner wiring. DE32 remains IN_PROGRESS until both children land; DE33 still waits for full DE32 and every P row remains OPEN. DE32a landed at `52ecc1fc`; see the [delivery evidence](specs/2026-10-19-durable-execution-evidence.md#de32a-delivery-and-de04a-repaired-main-integration) for completed gates.



## Typed current documents (DE04a)

DE04a replaces the private raw precursor with immutable singleton/family tokens
and one session/conversation/task address resolver. Family identity includes an
empty key; first seeds are copied before awaiting, after the same-Tx memo cutoff.
The existing Session line couples entries/tasks/docs and terminal retirement of
all task members, including unknown kinds and more than one scan page. The
current-base cache contains only committed revisions. Session remains private.
DE04a landed at `e6c1239d`; DE04b now completes real normalized operations, deltas
and checkpoint-policy rollback. Both children and cumulative DE04 are complete;
DE05 is next.
All43 P rows remain OPEN. See the [document contract](durable-reference.md#typed-current-documents-de04a).

## Pure decoded durable operations (DE04b1a)

DE04b1a is LANDED at `6e3b838f`. Independent S (`DE04b1b2`) supplies [current deltas and schema2](durable-current-deltas.md), delivered at `8c8f30d7`. T (`DE04b1b1`) supplies [pure draft provenance](durable-draft-tracker.md), delivered at `71cb8c91` with [verified final gates and owner-selected J admission](specs/2026-10-19-durable-execution-evidence.md#de04b1b1-verified-delivery-and-owner-selected-j-admission). The owner selected the persisted/replayed value for callbacks, cache and publications. J (`DE04b1b3`) is complete: DE04b1b3a delivered [default deltas, count adoption and linked ops publication](durable-session-deltas.md) at `33d39457` with [verified gates and successor admission](specs/2026-10-19-durable-execution-evidence.md#de04b1b3a-verified-delivery-and-de04b1b3b-admission); DE04b1b3b completes [checkpoint callbacks, actual unload and cumulative acceptance](specs/2026-10-19-durable-execution-evidence.md#de04b1b3b-cumulative-acceptance). DE04b1b/b/DE04 and DE05 are complete; DE07 native generation supplies the bounded execution join; DE27 retains history/as-of/fork/migrations; all43 P rows remain OPEN.

See [the pure decoded-operation contract](durable-delta-ops.md) for DE04b1a grammar, ownership and pinned comparison bounds.


## Typed task creation (DE05a)

[Typed task definitions and actual Session creation](durable-task-creation.md)
compose with the [private DE05b runtime](durable-task-runtime.md). Cumulative
DE05 is complete: scoped commits/memos, sequential acknowledged reservations,
explicit resume, recovery and lifecycle-owned invocation joins. All original
process-cut/atomicity/failure cells remain mapped in the acceptance ledger.
DE07 native generation supplies the bounded execution join; full definition/ownership/cancellation/reload semantics retain
DE14/15/16/23 ownership. All43 P rows remain OPEN.


## Durable generation (DE07)

The [native generation contract](durable-generation.md) joins delivered DE06b
`69812fa5` through saved request/receipt/settlement, one logical prepared attempt,
real provider joins and atomic assistant/usage/all-child admissions. Current
[evidence](specs/2026-10-19-durable-execution-evidence.md#de07-generation-acceptance)
keeps native process/lifetime/fake-wire proofs separate from the genuine pinned
Harness admission comparison. No product activation, durable partial streaming,
full parity closure follows from DE07 alone. [DE08](durable-tools.md) supplies
private owned execution/wake; full DE15 ownership and all43 P rows retain their original scope.


DE27/28 additionally own the [DE07 request-snapshot retention debt](durable-generation.md#request-snapshot-retention-debt-de2728):
terminal entries retain full request history and storage grows quadratically.
Resolve or bound it through a versioned format/retention migration, exact
cutoff/authorization/terminal-inspection preservation and multi-generation byte
budget/recovery tests before full-feature acceptance.


## Private durable tools (DE08)

[Tool execution](durable-tools.md) uses the existing Session/scheduler/lifecycle
owner for actual model-owned leaves, acknowledged intent and committed receipt
recovery. Unknown safety defaults unsafe; annotations are unverified hints.
Captured slots control both dispatch and next-request result order. An unsafe
interrupted call blocks later work in its round; unrelated conversations remain
independent. Actual tool/finalizer exit precedes backend and path-lock release.
[DE09 completed projection](durable-completed-projection.md) supplies bounded private observers; DE10 supplies private inspection/recovery resolution; DE11 supplies the opt-in async Python product session; DE12 supplies the opt-in headless CLI and bounded live acceptance; DE13a supplies the bounded normal-details ABI prerequisite; DE13b retained reporting and ordinary error continuation landed at `a069a8a`; DE13c1 recovered-execute interruption landed at `5897353`; bounded explicit historical adjudication landed at `06823ad`; DE14a bounded restart parking and same-task reset landed at `48fd187`; DE14b1 bounded generic cold migration landed at `2d3c7c0`; DE14b2 owner-local restart-policy publication landed at `be63fcd1`. DE14b3 private idle definition publication landed at `ad21f13`. DE14b4 explicit missing-definition orphaning landed at `3f5473d`. Full graph, unsafe continuation,
extensions/modes and history/retention retain DE13/15/24/25/27/28/30 ownership;
all43 P rows remain OPEN. The Pi successor-task/native same-parent distinction
is an explicit full-graph compatibility obligation, not whole-graph parity.

## Private committed completed observation (DE09)

[Completed projection](durable-completed-projection.md) supplies gapfree
baseline/notification attachment, immutable completed facts, saved slot-prefix
ordering and committed usage over the existing native Session. It has bounded
coalesced delivery, truthful drain, fresh-snapshot reconnect and isolated
listeners. Actual read-ticket ownership survives canceled acquisition/drain/
close waiters and consumer-loop teardown; independent-process SQLite refusal
ends only after real worker/ticket exit. Process-death/ack faults retain counted
effects and caller-owned deduplication. This is a private foundation; the [DE11 async factory](durable-product-session.md)
is opt-in and [CLI activation](durable-headless.md) is opt-in through DE12.

[DE10 inspection/recovery](durable-inspection.md) supplies pure metadata reads and
closed scheduler-owned new-attempt authorization. DE11 supplies the opt-in async Python product session; DE12 supplies the opt-in headless CLI and bounded live acceptance; DE13a supplies the bounded normal-details ABI prerequisite; DE13b retained reporting and ordinary error continuation landed at `a069a8a`; DE13c1 recovered-execute interruption landed at `5897353`; bounded explicit historical adjudication landed at `06823ad`; DE14a bounded restart parking and same-task reset landed at `48fd187`; DE14b1 bounded generic cold migration landed at `2d3c7c0`; DE14b2 owner-local restart-policy publication landed at `be63fcd1`. DE14b3 private idle definition publication landed at `ad21f13`. DE14b4 explicit missing-definition orphaning landed at `3f5473d`. Derive terminate-hold explanations from retained committed
control; do not call provider/tool/preparer/resolver merely to inspect. Full
DE28 watches/events, DE26 partials, DE20/27 context and DE15/28 exposed graph
compatibility remain open, as does DE27/28 quadratic saved request-history debt.
All original DE09 acceptance and all 43 whole OPEN P rows remain intact.

DE27/28/41 additionally own [DE09 publication cost](durable-completed-projection.md#publication-cost-debt-de272841):
the current per-watch deep thaw copies O(W×H) publication bytes on the mutation
line. Establish numeric allocation/latency budgets and measured history/watcher
workloads, then refactor immutable identity filtering if needed before a default
durable path/full-feature acceptance. Preserve rich payload and seq/ownership
fidelity. DE11/12 must stop watches before consumer-loop destruction; DE28 owns
stronger idle abandonment semantics beyond the current next-publication/Session
close fallback. These obligations do not remove original acceptance cells.


## Private inspection and operator recovery (DE10)

[Inspection and operator retry](durable-inspection.md) retain the single native
Session/Storage/scheduler/lifecycle authority. Reads are allowlisted and code-free,
terminal metadata needs no current handler/auth, and existing-store inspection
uses same-owner validate-current effective-WAL preflight without migration.
Current active provider/tool/codec drift still refuses through existing pre-effect
authorities; an opaque material reference is never reported executable.

A durable nonce and private exact expected state serialize explicit new-attempt
authorization with late writes/abort/close. ANY blocked receipt remains held for
later repair; no automatic settlement or uncertainty deletion. An eligible tool
retry keeps the old checkpoint only in private audit, records the exact bounded
old aborted outcome and atomically replaces its owned round slot/on. Native-only
physical lifetime/process/fault proof stays separate from genuine pinned
inspect/getTask metadata comparison. The [DE11 async product factory](durable-product-session.md) supplies Python activation; [CLI activation](durable-headless.md) is opt-in through DE12;
all43 P rows remain OPEN and full DE13/14/15/20/24/25/27/28/30/41 obligations remain.

## DE13a normal result ABI prerequisite

[Generic final details](tool-details.md) preserve scalar/array/null/absence and
old-v1 unspecified values through real normal producers/consumers, canonical
v2/old-v1 identity, saved next requests and headless output v2. Finite actual
nested-call evidence preserves the nonmapping branch without duplicating legacy
mapping records. This is a bounded prerequisite, not unsafe continuation.

Normal values retain the existing Python JSON snapshot domain; canonical ingress
keeps exact plain JSON/finite binary64 validation. Ordinary SDK acceptance of
tuple descendants and nonexact-binary64 integers within native stdlib encoding
support is separate from durable SDK refusal before result commit.
Old deeply nested v1 messages and exact string/key representations also survive
iterative normal value copies; JSONL text interpretation remains separate.
New ToolPort results retain separate stdlib encoding admission. Extension
final/partial forwarding and explicit replacement hooks retain the stronger
JSON text roundtrip and its key/value surrogate-pair normalization; unchanged
history keeps raw representations. This supersedes the added unrestricted
deep ToolPort production promise; historical canonical reads retain their
unchanged domain. General transport expansion remains outside this slice.

DE13 retains every original kill-before/after-unsafe-effect, interrupted-error,
next-provider, no-reexecute, explicit old-blocked upgrade and missing/current
implementation cell. DE13b implements retained output/details/diagnostics and ordinary raw-failed
tool-error continuation on existing Session authority. Its acceptance includes
real Bash live faults, failed/ambiguous flushes, closed/ended authority, callback
refusal, physical finalizers and store-lease ownership; code review and the
remaining slice gates are required before delivery. No unsafe
call is automatically retried by this child. Provisional progress resource policy
must resolve DE26/33 capacity/timing/domain and DE27/28 full graph/DB amplification
before default/full-feature acceptance. All43 whole parity rows stay OPEN.

## DE13b retained reporting and ordinary failure continuation (delivered)

[The implementation contract](durable-tools.md#retained-reporting-and-ordinary-tool-failures-de13b)
owns one host flusher, bounded admission at both actual wrapper entries, explicit
details-prefix ACKs, void diagnostic/output containment and raw failed-child
continuation through one actual saved receipt2 carrier. Normal outer v1 facts
remain unchanged. Physical, commit/ACK/adoption/crash, all-reader mutant and
public SDK/CLI tests are slice gates; this entry does not assert their completed
review/delivery status. Retry fixtures preserve genuine infrastructure uncertainty
after an applied effect; ordinary invalid results exercise handled failures.
DE13c retains unsafe recovery/old blocked upgrades,
missing ports and ceilings. DE26/33 timing/capacity and DE27/28 full storage/graph
budgets remain open. Since slice S3 native tool results accept and keep signed
text blocks, also through truncation, the canonical codec and the session tree,
and slice S4 pairs that with Pi in the reporting comparison, which closes
`pipy-durable-p15-tool-text-signatures`. Since slice S1 of the
[loop integration design](durable-loop-integration-design.md) a native tool may
omit its output (`RETAINED_OUTPUT`) and gets the retained output, in the
ordinary and the durable host. Slice S2 pairs the omitted-output cases in the
reporting comparison (a window truncation case), which closes
`pipy-durable-p16-omitted-tool-output`; the comparison still compares only
declared common observables, and Pi's beginning-keeping window against native's
end-keeping one stayed a declared raw difference until DE33f removed it. Slice S5 moves
the loop's provider settlement, tool admission and result transform into the
pure turn kernel `native/agent/turn.py`; the durable generation is not switched,
and a kernel-equivalence test names its missing budget, unauthorized-tool
result and transform for DE22/DE25. Slice S6 adds the committed event
projection skeleton (`native/durable/event_projection.py`) with its crash
cuts; it has no product wiring until DE42/DE43. All 43 P rows and parent DE13
remain OPEN.


## DE13c1 recovered-execute interrupted continuation (landed `5897353`)

The [finite C1 contract](specs/2026-10-27-de13c1-interrupted-continuation-plan.md)
adds noninvoking interruption only for validated execute and supported settlement.
All historical blocked states remain held; C2 owns explicit migration/adjudication.
Changed catalogs require a closed noninvoking public preflight before scheduler
writes, with saved-order offerings intersected only after the owned round closes.
Receipt-first-winner, exact required nullable counters, mixed-safe catalog refusal,
actual older-B receipt-parser round trips, cold public SDK/CLI cuts and all-reader
mutants are mandatory code-review targets. Standalone plan review is not proof
of those behaviors. Operational restart ceilings remain DE14; P15/P16 and all
whole DE13/P obligations stay open. Delivered validation includes 19,880 passing
full tests and 20 known skips, 2,198 focused cases across six runtimes, two fresh
24-phase comparison chains with 54 fresh API attestations, and independent CODE
review acceptance. Those receipts bind the delivered C1 epoch, not later C2 edits.


## DE13c2 explicit historical adjudication (landed `06823ad`)

The [bounded C2 contract](specs/2026-10-27-de13c2-explicit-historical-adjudication-plan.md)
and [public operation](durable-adjudication.md) landed at `06823ad`: one
noninvoking same-attempt decision, actual receipt first winner, separate audit
namespace and same-line revalidation. Actual old DE12/B public joins, post-ACK
fault/no-progress/reblock, revision-aware no-write controls, ordered controls and
original/coalesced public resume-close errors were tested and independently
reviewed. Delivered validation binds 19,958 full passes plus 20 known skips,
2,327 focused IDs across six runtimes, two fresh 24-phase chains and 54 fresh
API attestations. Earlier failed and partial epochs remain distinct evidence.
These are C2 delivery claims, not current DE14a checks or whole parity closure.

No-intent pre-intent restoration remains with DE13 plus DE21/22/23; opaque/newer
receipts require explicit migration/verifier authority. Supported nullable-intent
receipt in genuinely blocked history remains an unproved cell. Do not invent
intent or treat a new retry as old success. P15/P16, nested DE24 and broader
ownership/retention remain open.

## DE14a bounded restart parking

The implementation follows the [bounded restart contract](specs/2026-10-28-de14a-restart-parking-plan.md)
and [operator usage](durable-restart-parking.md): default-five derived parking,
an initially captured owner limit, same-task reset on the Session line and truthful
inspection. DE14a originally kept public reset separate from selected resume;
the later Product continuation slice now admits owned work after the reset ACK. Valid receipts have no
operational ceiling bypass; their winner bytes remain unchanged. Clearing the
current streak intentionally loses that observation for a later new receipt.
Existing C1/C2 authority and numeric record ABI remain unchanged. Delivered at
`48fd18796b9ec9b34b08c6e93e1d75bacfc37043` after source-bound whole-code,
full-suite, six-platform, reference and resource acceptance; the [evidence ledger](specs/2026-10-19-durable-execution-evidence.md#de14a-bounded-restart-parking)
keeps intermediate checks separate from final acceptance.
DE14b2 supplies private owner-local policy publication. Remaining DE14b owns
public live settings, registry handover and orphan/cleanup/abort budgets. Public Pi enable parity, all parent DE/P rows and whole DE13 remain open.
Release 1.5 removed same-task retry, and bridge slice R15-2a removed the reset
and its Product continuation; R15-2b and R15-2c replaced parking with
restart-limit endings.


## DE14b1 cold generic migration

The [bounded implementation](durable-task-migration.md) follows the
[adopted contract](specs/2026-10-28-de14b1-cold-task-migration-plan.md): immutable
cold-owner definitions, same-transaction migration/reservation, failure memory
and truthful ordinary versus owner inspection. Ordinary migration failure leaves
its task unchanged and continues later candidates without losing legitimate
reconciliation. It landed at `2d3c7c0cda15c19be9333eba500f1220ba3c4fd3` after
source-bound code/advisory verification and full, six-platform, reference and
resource acceptance. Earlier development checks remain distinct epochs.

DE14b3 supplies bounded private idle definition publication. Remaining DE14b owns
public registries and active handover, public live policy, full public Pi
retry-enable and broader fault/orphan/abort completion with DE15/16/23. Generic
migration grants no model/tool authority, opaque-format repair or parent closure.


## DE14b2 owner-local restart-policy publication

The [adopted contract](specs/2026-10-28-de14b2-live-restart-policy-plan.md) and
[private usage](durable-restart-parking.md#private-owner-local-publication-de14b2)
cover same-owner synchronous/asynchronous publication on the existing Session
line. Each reservation, retry and owner inspection captures one immutable policy.
Publication has no durable write, counter reset or scheduling wake; explicit
resume requests a pass. Actual open/health/close and physical cancellation joins
remain authoritative. Product/SDK/CLI live configuration is not exposed.

The [evidence](evidence/2026-10-28-de14b2-live-restart-policy.md) separates plan,
development and final acceptance. This bounded child landed at
`be63fcd142b754a400dc5e60a22d0725afff0e0f` after source-bound whole-code, full-suite,
six-runtime, reference and qualified resource acceptance. Active handover, public
settings/retry-enable parity and broader orphan/abort/ownership work remain open;
this child does not close DE14, DE14b, DE13 or any whole parity row.


## DE14b3 idle generic definition publication

The [bounded contract](specs/de14b3-definition-publication.md) adds private
synchronous/asynchronous install/remove controls on the actual Session line.
One immutable generation joins source/captured bindings, definitions and
callback-free inspection support. Publication refuses actual admitted activity;
retained source identity prevents unchanged reinstallation from retrying failed
migration. Enabled accepted installs request the existing wake; paused owners
stay paused, and absent removal does not wake. Publication itself writes no
durable state. Resolution reads support inside its committing change after the
saved-winner and metadata gates. The [evidence](evidence/de14b3-definition-publication.md)
keeps development and final acceptance separate.

Product live catalogs, extension registries/listeners, active checkpoint handover,
late-runtime fencing, public Pi retry enable and broader orphan/abort/ownership
work remain later DE14/DE15/DE16/DE23 obligations. No whole parent row closes.


## DE14b4 explicit missing-definition orphaning

The [bounded contract](specs/de14b4-orphan-missing-definition.md) adds private
sync/async controls for an unmarked pending generic root leaf whose definition
is absent. Complete transaction-local task/conversation scans reject ownership
edges and incoming waiting dependencies, including later pages. Actual globally
quiescent Session-line admission precedes one standard terminal transition and
atomic current task-document retirement. Existing Memory/SQLite history policies
remain unchanged; no target handler or migration runs. Stable generic terminal
repetition writes nothing. See the [evidence](evidence/de14b4-orphan-missing-definition.md)
for source-qualified development and final qualifications. B4 landed at
`3f5473d49b590bee891f4f04b635a643edd1f3c2` after independent final acceptance;
general abort, cascade, active
handover, public controls and all parent parity obligations remain open.

## DE14b5 explicit older-definition orphaning

The [adopted contract](specs/de14b5-orphan-task-too-old.md) extends the private
control with `orphan_task_too_old` and its async counterpart. One captured owner
generation must contain strictly older code; missing/equal/newer definitions
refuse. The existing strict graph, final quiescent admission, terminal-first
replay and atomic task-document retirement remain shared with B4. No fitting or
migration is invoked. The [evidence](evidence/de14b5-orphan-task-too-old.md) records
the actual core/consumer, isolated broad and integrated reference-development
checks. The complete new reference module and direct native/Pi comparison passed
on their retained source epoch. At the 2026-10-29 development checkpoint, CODE
review, final gates and delivery were still pending; later outcomes are recorded
in their actual receipts. Public abort, other blocked reasons,
active/cascade/completing work and all parent parity obligations remain open.

## DE14b6 observed failed-migration orphaning

B5 delivered at `facea5d1e40b2bca033237ddcff45de8303621f9`; its dated development
history remains in the [B5 evidence](evidence/de14b5-orphan-task-too-old.md).
The [B6 contract](specs/de14b6-orphan-failed-migration.md) adds private sync/async
settlement only for a real failure memo identifying the exact current captured
Binding, with a strictly newer version. The decision reads both authorities under
one guard on the Session line and retains shared graph, terminal, document and
owned-worker behavior. [Dated development evidence](evidence/de14b6-orphan-failed-migration.md)
keeps core, isolated broad and reference epochs separate from later independent
CODE/final/delivery receipts. Public/general abort, active work, wait settlement,
handover and all43 parent obligations remain open.

## DE14b7 absent-migration orphaning

B6 delivered at `8c01b35ed0f98726d6d50ce00877cbc273de13cf`; its
[dated evidence](evidence/de14b6-orphan-failed-migration.md) remains historical.
The [B7 contract](specs/de14b7-orphan-missing-migration.md) adds private
`orphan_missing_migration` and its async counterpart for a strictly newer captured
definition whose migration handler is absent. It does not broaden B6's exact
observed-memo predicate, and stores only the existing `migration_failed` reason.
Shared strict graph, final admission, document retirement and owned joins remain.
The [evidence](evidence/de14b7-orphan-missing-migration.md) records the 2026-10-29
core checkpoint separately from later broad/reference and independent acceptance.
General/public abort, active/cascade/completing work, wait settlement, handover and
all DE14/P07/43 parent obligations remain open.

B7 subsequently delivered at `5a9bb4874a158427fb5876670064ce2cc838789f`;
its dated development checkpoints remain historical, with final delivery recorded
separately in the [B7 evidence](evidence/de14b7-orphan-missing-migration.md).

## DE15a ordinary-owned-live prerequisite

The private [capture/has query](specs/de15a-ordinary-owned-live.md) supplies a
read-only ownership graph view on one genuine SyncTx. This bounded dependency
extraction leaves both the conservative scheduler fence and strict-root-leaf
admission unchanged. It does not supply dispatch, completing, wait/cascade,
public abort or handover behavior. The [matrix](specs/de15a-ordinary-owned-live-tests.md)
and [2026-10-29 core checkpoint](evidence/de15a-ordinary-owned-live.md) distinguish
executed core evidence from later broad/reference and integration requirements.
DE14/P07, DE15/P09 and all 43 parent criteria remain open.

At the 2026-10-29 isolated-overlay checkpoint, DE15a Broad2 passed 22 cases and
Reference7 passed 23 module cases plus three paired native/Pi schedules. The
[evidence](evidence/de15a-ordinary-owned-live.md) preserves their exact epochs and
fixture failures; canonical integration and subsequent gates require their own
receipts. This remains a read-only prerequisite, not owned execution or DE15 closure.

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
[Product run ownership and close errors](durable-product-session.md#run-ownership-and-close-errors);
[restart parking](durable-restart-parking.md) describes what remains of DE14a.
At the 2026-10-29 implementation checkpoint, private Core/affected checks and
ordinary whole quality are being established on exact source epochs; independent
Broad/reference, integrated CODE and final acceptance use separate receipts.
The accepted PLAN gate was terminal advisory, not CLEAN; its sole stale-header
suggestion was removed before implementation. This paragraph makes no runtime
PASS or full campaign closure claim.

## DE15b ordinary-owned execution and completing

The [bounded consumer](specs/de15b-owned-completing.md) implements ordinary
generic dispatch, commit/memo and healthy completing release on the existing
Session line and shared typed graph. Effective foreground ancestor cancellation
intent refuses further ordinary execution; it is not abort cascade. Joint 4b088
focused 709 and its metadata/docs checks were accepted; the later 3339 migration62
and 4456/b06 reserved-lineage27 checks retain separate epochs. Ordinary allSettled
and cycle validation are supplied by DE15c; generic failFast, wider cancellation
and full DE15/DE16 remain open. No parent criterion is closed.

## DE15c ordinary allSettled waits (private development, 2026-10-30)

### Historical source-only checkpoint

The [bounded waiting consumer](specs/de15c-ordinary-waiting.md) extends the private
DE15b source with real TaskRuntime.commit ingress, exact candidate wait/ownership
cycle checks, and terminal-target readiness. It preserves the original SyncTx
query and reserved tool authority. Core and independent Broad tests are authored;
this dated checkpoint claims no execution or QA outcome. The adopted design had
one independent CLEAN planning review. Code review, actual candidate checks,
integration and delivered/API refresh remain separate authorities.

### Current validated native checkpoint

On immutable tree `7ec9ca0c10bc16c303080d8ec6f5782f5ac00568`, Primary206 and
retained223 passed (429 distinct), alongside independent Broad18: 429+18 distinct
tests with no failures, errors or skips. Whole mypy1143, Ruff/format1275 and
configuration/recipe/coverage/strict-doc checks passed on that epoch. The current
docs-only sync preserves that source qualification and all older QA epochs.

Independent CODE R1 reported 0 Critical/0 Warning/1 Suggestion. Its stale Broad
wording was fixed without executable changes; Root accepted terminal advisory,
not CODE CLEAN. The private 473→581f integration is complete on the delivered
ac65 base and retains all nine separately corrected upstream test pins. Its
configuration checks do not establish new paired Pi execution or parent
acceptance; the 447 bodies remain evidence for 7ec9.
Generic failFast and sibling cancellation/settlement remain DE15/DE16 work; full
P09 is not closed. No new public wait/query API, timers, abort cascade or
parent-criterion closure is added. All 43 parent criteria stay open.

## P16 bounded native client identity (historical source checkpoint)

[Native identity](client-identity.md) owns exact immutable request/profile values,
fieldwise outbound defaults, provider headers and canonical V3 overrides. Its
private source slice retains all provider/material/C1/C2 and old V1/V2 byte
fences. Genuine fake-transport/capture/cold-retry tests are authored; ordinary
quality, independent CODE review and actual runtime qualification remain pending.
Historical release 1.4 checkpoint/no-model retry proofs are not P16 evidence.
Broader Models proxy parity and all43 Durable parent criteria remain OPEN.


## Combined DE15b/c, P16 and DE16a source boundary

The combined b06 source joins reviewed DE15b/c production, P16 identity and the
bounded DE16a abort implementation on delivered Main ac65/tree 581f. The private
473→581f release-pin reconciliation is complete; all nine corrected literal 4a08
upstream test pins, parent paths, labels and ordered memberships are retained.

Evidence remains source-qualified: DE15c 447/7ec9 and advisory CODE 3950 are
historical; P16 CODE R1 was CLEAN on 16835 production, with 2182 focused passes on
c406 and a separate 32-case identity-function pairing. The accepted standalone
e75 Full is not a combined-source Full. Joint 4b088 passed709 focused cases and
metadata/docs; 3339 passed the 62-case migration module. The production-neutral
reserved-lineage fixture/spec repair passed 27 on 4456 and received its own CLEAN
CODE gate. Combined b06 passed 27 with whole mypy 1151/Ruff/format 1283 and current 34
configuration/coverage/strict-doc checks. These scopes are not summed. Earlier
failed Full epochs remain failed and separately qualified. Broader Models, full
P09/P16/DE15/DE16 and all 43 parent criteria remain OPEN.

## DE16a terminal-only ordinary root-leaf abort

The bounded [abort prerequisite](specs/de16a-ordinary-leaf-abort.md) implements
real paused mark/resume/callback/fault/cleanup behavior after ordinary allSettled
and cycle validation. Native 0d3 finite 523 produced 522 PASS and one qualified
Memory cold-reopen skip; dfdb Broad33 and migration62 are separate successful
epochs. Advisory CODE R1 reported 0C/0W/2S; the 512a repairs received 114 PASS plus the
same Memory skip in 115 scoped cases, then independent CODE R2 CLEAN. Neither
review rewrites the plan's documentary ISSUES 0C/1W disposition or CODE 3950.

First mark removes the prior run budget; repeated mark rechecks exact code and
preserves abort attempts. The b06 DE16a missing/drift hold is refined only by
DE16b below: present version drift still holds without counter growth until
exact restoration, and finite exhaustion faults before definition resolution.
No generic failFast, active/cascading/public abort, blocked-abort migration,
sleeping/timers, full P09/DE16 or parent criterion closes. All nine corrected
literal release test pins remain held; all 43 parent criteria remain OPEN.

## DE16b already-marked missing-definition settlement

The [bounded DE16b contract](specs/de16b-marked-missing-definition.md) adds one
decision to the actual enabled reservation pass: an already-marked ordinary
pending strict root leaf below the finite cutoff becomes terminal
`orphaned/missing_task` if its captured current generation lacks a definition.
It uses normal atomic task/memo/document retirement without an invocation or
callback. Missing code still refuses a new or repeated nonterminal mark.
Present older/newer versions hold; exact restoration before the decision admits
the genuine abort, while restoration after terminal settlement cannot revive it.
Strict graph, state, Session FIFO/lifetime, enabled admission and cutoff-first
fences are unchanged, retaining the 512a shape guard/regressions and release pins.

Core's actual 94 cases on 74f0 produced 93 PASS and the existing qualified Memory
cold-reopen skip, with the SQLite counterpart passing. A later Broad-only repair
preserved all production/Core bytes. On 9cc, fresh whole Broad collection/start/
JUnit matched with 42 PASS; whole mypy 1151/Ruff/format 1283 and current34
configuration/coverage/strict docs passed. Independent implementation CODE R1 was
CLEAN on 9cc, accepted by Root; it is not the separate P1 fixture's CODE gate.
The earlier Broad revision-equality failure remains a failed epoch. These
results are not summed or relabeled as a current-source 136-case execution.

Root also accepted one public SQLite program per Native/Pi lane against literal
4a08: mark/remove/resume/terminal task-document retirement, with initial1,
docinitial1 and run0/abort0/migrate0 including Native's postclose check. This
bounded pair is not cold-crash evidence, an internal-hook/atomic-DB counter or a
durable Pi uninstall-ACK guarantee. The external fixture review is a separate
gate. These scoped receipts do not themselves establish a final-source Full or
Main integration/delivery. Broader DE14/DE15/DE16/P09/P10 criteria remain open;
no new canonical profile, phase, public abort or parent closure is added.


## DE16c active ordinary strict root-leaf cancellation

The private [DE16c source](specs/de16c-active-ordinary-leaf-abort.md) extends only
internal same-run strict-leaf marking. It signals from committed publication,
fences later runtime writes, and joins actual callback/finally plus the durable
pending handoff before releasing that physical slot. Same-slot ended and
pending-adoption repeats share one completion Future. Native failure/healthy
close authority and the backend lease join remain intact; no observer can cancel
the owned work. Source authoring is not QA, review, Full or delivery evidence.

The adopted plan remains R2 advisory 0C/0W/1S, not CLEAN. Root accepted focused
QA on immutable 1f50 (`a9fee928`): mypy 1155/Ruff/format 1287; exact Core
collection/start/JUnit 166 = 165 PASS plus the existing Memory cold
skip with SQLite counterpart PASS; Broad 51 PASS; current34/strict docs passed.
The actual finite C7 runtime cases are evidence, not a review-verdict upgrade.
Four new cuts plus eleven retained cuts and fourteen OPENER records are bounded
physical witnesses, not exhaustive, exactly-once, atomic-counter or all-platform
proof. Earlier DE16a/b receipts stay qualified to their original sources; this
docs successor holds all 1f50 executable/test/support bytes.

At this status checkpoint CODE, public Pi comparison, Full and Main delivery
remain open. This bounded prerequisite does not close DE16 or its DE17
dependency: owned cascade, public abort, failFast, abandonment and timers remain
deferred; all parent criteria remain open.

## Release 1.12 bridge (2026-12-28)

The owner moved the durable target to the current Pi release, 1.12.0. The
[1.12 bridge](specs/2026-12-28-durable-release-1.12-bridge.md) is the work list:
its table says what is ported, open or left out, and why. Data loss, recovery
and storage come first, then changed behaviour, then new features. Run
`just durable-upstream` before starting a durable package; when Pi has released
again, write the next bridge from this one's target.

## Release 1.5 bridge (2026-11-03)

The owner moved the durable target to literal Pi release 1.5.0, commit
`f9a26365568127461c47a07a37dcb42c140a3ac5`. The
[1.5 bridge](specs/2026-11-03-durable-release-1.5-bridge.md) assigns every
change since release 1.4.0 an owner. Work proceeds in this order, one reviewed
commit per slice:

1. R15-0: the bridge and its plan, ledger, backlog and topic-doc amendments
   (docs only).
2. R15-1: re-pin the reference runner, its Node runtime, the dependency closure,
   the manifests and the drivers to 1.5, with a recorded disposition for every
   comparison phase. It lands in two commits: R15-1a re-pins the Node runtime
   (v26.13.0, npm 11.20.0) on the 1.4 reference, and R15-1b pins release 1.5.0.
3. R15-2: remove restart parking and same-task retry (`retry_task`,
   `pipy durable retry-task`) and end restart-limited tasks visibly with
   `restart_limit`. It lands in four commits: R15-2a removes same-task retry,
   R15-2b ends the built-in `pi.tool` and `pi.generation` tasks at the limit,
   R15-2c faults generic tasks at the limit and removes parking, and R15-2d
   re-adds the withdrawn migration and orphan comparison cases.
4. R15-3: batch `Storage.commit` with refusals and durability receipts on
   Memory and SQLite.
5. R15-4: tagged watch, report and observer shapes for the delivered surfaces.
6. Then the DE16 remainder resumes: cascade, public abort, failFast, wait
   cancellation, close ordering, restart abandonment and process groups.

DE16a, DE16b and DE16c are delivered on main (latest `d2919cc8`). The native
Session line stays held through storage instead of adopting upstream group
commit (deviation D1, performance-only, revisited at DE45). DE17 now owns the
1.5 charge for a model request in flight at host death. A later upstream
release is adopted only by owner decision, at a slice boundary at the earliest
and preferably at a milestone or bridge boundary.
Earlier 1.3 and 1.4 receipts stay historical, and all 43 parent criteria remain
OPEN.

R15-1a moved the runtime pin from Node v26.12.0 to v26.13.0 (npm stays
11.20.0), so the complete 1.4 chain runs fresh on the development host again.
One `RUNTIME` constant in the reference contract now holds the pin for every
phase. The same slice stopped the restart family's native import attestation
from counting an interpreter environment inside the checkout (an in-repo
`.venv`) as producer source; its comparisons then refused on third-party
modules such as `idna`.

R15-1b pinned release 1.5.0 in the runner and every manifest, moved the drivers
to the 1.5 API and replaced every expected capture that 1.5 changes from an
actual 1.5 run. Every comparison phase has a recorded
[disposition](durable-reference.md#release-15-dispositions-r15-1b): the restart
parking and Product retry phases and the parked cases of four more phases are
withdrawn to R15-2, and the remaining differences are declared divergences owned
by R15-3, R15-4, DE17, DE25 and DE27/DE28/DE45.

R15-2a removed same-task retry: the Product and SDK `retry_task` with
`DurableTaskRetry`, the `continuation_failed` latch and error code, `pipy
durable retry-task` and the private scheduler retry. Resume keeps its run
ownership and close semantics, and the general run-ownership tests that used
retry as their entry point now start their runs with resume. Parking stays until
R15-2c; a fresh owner with a higher limit runs parked work again.

R15-2b ends the built-in tasks at the limit. A `pi.tool` call in its call or
execute phase, safe replay included, ends with a `restart_limit` error result
built from its retained progress and fails with that detail, and the run
continues; a `pi.generation` in its prepare, request or tools phase fails with
the same detail. The `settle` phases settle their committed receipt. Parking no
longer applies to these kinds, and the interrupted-tool comparison gains the
`safe_limit` case from an actual 1.5 run. Without native `pi.live`, the run
failure and the inputs' `unanswered` settlement stay with DE19; without a task
report channel, `task_interrupted` stays with DE39; native durable compaction
and its `compactionFailure` ending stay with DE29.

R15-2c removed parking. A generic task at the limit ends `faulted` with detail
`{"reason": "restart_limit"}` when the scheduler reserves it, before its
definition is resolved or migrated; the reservation's policy snapshot decides,
so a raised limit lets it run and an ended task stays ended, and an owner of
live ordinary work holds the fault as `completing`. Inspection drops
`restart_parked` and the `restart_limit` hold reason. `restart-policy-live-v1`
has its five cases again from actual 1.5 runs, `same-finite-faults` among them.
R15-2d re-added the remaining withdrawn comparison cases from actual 1.5 runs:
`limit-before-migration` in `task-migration-cold-v1`, the parked control of
`task-orphan-missing-definition-v1`, and `sqlite-limit-fault` in
`task-orphan-failed-migration-v1`, where the enabled owner faults the seeded
control before the explicit action. R15-2 is complete.

R15-3 moved the Storage port to the 1.5 batch commit: `commit(batches, receive)`
with `CommitResult(stored, refused)` on Memory and SQLite (one transaction per
call), the narrowed `mint_id` contract, the `commit_writes()` helper and the
ported conformance batch cases. The Session sends one batch per call (D1) and
judges the call as Pi's writer does: the guard leaves a commit unjudged (U07),
and a commit stored before its call raised is published before the Session
fails (U08). An optional `publishing` scope runs the publication when a backend
has one. R15-3 is complete.

R15-4 has delivered the tagged Session failure report (U34). The guard now
matches Pi 1.5 across its full comparison. Both native modes also deliver the stored commit to host
observers before an own observer error fails the Session (U16). The public observer API and ordering (U15/U22), tagged document
changes (U23) and the tagged Session end (U24) are delivered. Cache reads in
the commit comparison belong to DE27/DE28/DE45 (U18).
